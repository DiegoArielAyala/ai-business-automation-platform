"""Public JSON API (v1) and API key management (phase 6).

Authentication is an API key in ``Authorization: Bearer <key>`` (or
``X-API-Key``). The key alone determines the organization, so a session, a
header or a body field can never move a request across tenants.

Every response is JSON: errors use the same ``{"error": "<message>"}`` shape
as the webhook endpoint, including 404s, so API clients never receive an HTML
error page.
"""

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.accounts.ratelimit import (
    RateLimited,
    check_api_auth_rate_limit,
    get_client_ip,
    record_api_auth_failure,
)
from apps.core.permissions import owner_required
from apps.executions.models import WorkflowRun
from apps.executions.services import (
    MAX_MANUAL_INPUT_BYTES,
    get_run,
    start_run,
    validate_manual_run_input,
)
from apps.workflows.models import Workflow
from apps.workflows.services import get_workflow

from .forms import APIKeyForm
from .models import APIKey
from .ratelimit import check_api_request_rate_limit, record_api_request


def _error(message: str, status: int, **headers) -> JsonResponse:
    response = JsonResponse({"error": message}, status=status)
    for name, value in headers.items():
        response[name] = value
    return response


def _rate_limited(exc: RateLimited) -> JsonResponse:
    return _error("Too many requests.", 429, **{"Retry-After": str(exc.retry_after_seconds)})


def _require_organization(request):
    """Mirror of the helper used by the HTML views in each app."""
    if request.organization is None:
        messages.error(request, "No active organization is available for this account.")
    return request.organization


def _presented_key(request) -> str:
    authorization = request.headers.get("Authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    return request.headers.get("X-API-Key", "").strip()


def require_api_key(view):
    """Authenticate an API request and set ``request.organization`` from the key.

    Order matters: the per-IP failure limit runs before any hashing so a flood
    of bad keys is shed without work, and the per-key request budget runs
    before the view so reads cannot be used to exhaust the database.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not settings.API_ENABLED:
            return _error("The API is disabled.", 403)

        ip = get_client_ip(request)
        try:
            check_api_auth_rate_limit(ip=ip)
        except RateLimited as exc:
            return _rate_limited(exc)

        key = APIKey.authenticate(_presented_key(request))
        if key is None:
            record_api_auth_failure(ip=ip)
            return _error("Unauthorized.", 401, **{"WWW-Authenticate": 'Bearer realm="api"'})

        try:
            check_api_request_rate_limit(key=key)
        except RateLimited as exc:
            return _rate_limited(exc)

        record_api_request(key=key)
        key.touch()
        request.api_key = key
        request.organization = key.organization
        return view(request, *args, **kwargs)

    # Marked exempt here so the whole public surface is sessionless; CSRF does
    # not apply to key-authenticated requests (there is no cookie to ride).
    return csrf_exempt(wrapper)


def _iso(value):
    return value.isoformat() if value else None


def _require_methods(*methods):
    """Like ``require_http_methods``, but answers in JSON (API surface only)."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                response = _error("Method not allowed.", 405)
                response["Allow"] = ", ".join(methods)
                return response
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


# --- public endpoints ---------------------------------------------------------


@require_api_key
@_require_methods("GET")
def workflow_list(request):
    workflows = (
        Workflow.objects.for_organization(request.organization)
        .prefetch_related("versions")
        .order_by("name")
    )
    items = [
        {
            "id": workflow.id,
            "name": workflow.name,
            "description": workflow.description,
            "is_active": workflow.is_active,
            "latest_version": workflow.versions.first().version_number
            if workflow.versions.first()
            else None,
        }
        for workflow in workflows
    ]
    return JsonResponse({"workflows": items})


@require_api_key
@_require_methods("GET")
def workflow_detail(request, workflow_id):
    workflow = get_workflow(organization=request.organization, workflow_id=workflow_id)
    if workflow is None:
        return _error("Workflow not found.", 404)

    versions = workflow.versions.all()
    requested = request.GET.get("version") or None
    if requested is None:
        version = versions.first()  # ordering: -version_number (latest)
    elif not requested.isdigit():
        return _error("Workflow version not found.", 404)
    else:
        version = versions.filter(version_number=int(requested)).first()
        if version is None:
            return _error("Workflow version not found.", 404)

    return JsonResponse(
        {
            "id": workflow.id,
            "name": workflow.name,
            "description": workflow.description,
            "is_active": workflow.is_active,
            "version": {
                "version_number": version.version_number,
                "schema_version": version.schema_version,
                "checksum": version.checksum,
                "created_at": _iso(version.created_at),
                "definition": version.definition,
            },
        }
    )


@require_api_key
@_require_methods("POST")
def run_create(request, workflow_id):
    raw_body = request.body or b""
    if len(raw_body) > MAX_MANUAL_INPUT_BYTES:
        return _error(f"Input must be at most {MAX_MANUAL_INPUT_BYTES} bytes.", 400)

    try:
        raw_text = raw_body.decode("utf-8")
    except UnicodeDecodeError:
        return _error("Input must be valid JSON.", 400)

    try:
        input_data = validate_manual_run_input(raw_text)
    except ValidationError as exc:
        return _error(exc.messages[0] if exc.messages else "Invalid input.", 400)

    try:
        run = start_run(
            organization=request.organization,
            workflow_id=workflow_id,
            trigger=WorkflowRun.Trigger.API,
            input_data=input_data,
        )
    except ValidationError as exc:
        message = exc.messages[0] if exc.messages else "Invalid request."
        status = 429 if "Rate limit" in message else 400
        return _error(message, status)

    if run is None:
        return _error("Workflow not found.", 404)

    return JsonResponse(
        {"run_id": run.id, "status": run.status, "trigger": run.trigger}, status=202
    )


@require_api_key
@_require_methods("GET")
def run_detail(request, run_id):
    run = get_run(organization=request.organization, run_id=run_id)
    if run is None:
        return _error("Run not found.", 404)

    return JsonResponse(
        {
            "id": run.id,
            "workflow_id": run.workflow_id,
            "workflow_version": run.workflow_version_id,
            "status": run.status,
            "trigger": run.trigger,
            "created_at": _iso(run.created_at),
            "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at),
            "input": run.input,
            "output": run.output,
            "error": run.error,
            "steps": [
                {
                    "step_index": step.step_index,
                    "step_type": step.step_type,
                    "step_name": step.step_name,
                    "status": step.status,
                    "attempts": step.attempts,
                    "error": step.error,
                    "output": step.output,
                    "started_at": _iso(step.started_at),
                    "finished_at": _iso(step.finished_at),
                }
                for step in run.steps.all()
            ],
        }
    )


# --- key management (session, HTML) -------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
@owner_required
def api_keys(request):
    """Create and revoke API keys for the active organization.

    A freshly created key is rendered in the same response instead of being
    stored in a session message, so the secret is never written to the session
    store or shown twice.
    """
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    created_key = None
    form = APIKeyForm()

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create":
            form = APIKeyForm(request.POST)
            if form.is_valid():
                _, plaintext = APIKey.create_key(
                    organization=organization,
                    name=form.cleaned_data["name"],
                    created_by=request.user,
                )
                created_key = plaintext
                form = APIKeyForm()
        elif action == "revoke":
            key_id = request.POST.get("key_id", "")
            key = None
            if key_id.isdigit():
                key = APIKey.objects.for_organization(organization).filter(pk=int(key_id)).first()
            if key is None:
                messages.error(request, "API key not found.")
            elif not key.is_active:
                messages.error(request, "That API key is already revoked.")
            else:
                key.revoke()
                messages.success(request, "API key revoked.")
            return redirect("api:keys")

    return render(
        request,
        "api/keys.html",
        {
            "organization": organization,
            "keys": APIKey.objects.for_organization(organization),
            "form": form,
            "created_key": created_key,
            "api_enabled": settings.API_ENABLED,
        },
    )
