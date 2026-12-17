import hmac

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils.safestring import mark_safe
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.core.permissions import owner_required
from apps.executions.models import WorkflowRun
from apps.executions.services import MAX_MANUAL_INPUT_BYTES, start_run, validate_manual_run_input

from .canvas import render_workflow_canvas
from .forms import ManualRunForm, ScheduleForm, WorkflowCreateForm
from .models import Workflow, WorkflowSchedule
from .services import create_workflow_with_version, get_workflow, set_schedule


def _require_organization(request):
    if request.organization is None:
        messages.error(request, "No active organization is available for this account.")
    return request.organization


@login_required
def workflow_list(request):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflows = Workflow.objects.for_organization(organization).prefetch_related("versions")
    return render(
        request,
        "workflows/list.html",
        {"organization": organization, "workflows": workflows},
    )


@login_required
def workflow_create(request):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    if request.method == "POST":
        form = WorkflowCreateForm(request.POST)
        if form.is_valid():
            try:
                workflow = create_workflow_with_version(
                    organization=organization,
                    name=form.cleaned_data["name"],
                    description=form.cleaned_data["description"],
                    definition=form.cleaned_data["definition"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Workflow created.")
                return redirect("workflows:detail", workflow_id=workflow.id)
    else:
        form = WorkflowCreateForm()

    return render(
        request,
        "workflows/form.html",
        {"organization": organization, "form": form},
    )


def _detail_context(organization, workflow):
    """Shared context for the workflow detail template."""
    schedule = WorkflowSchedule.objects.filter(workflow=workflow).first()
    return {
        "organization": organization,
        "workflow": workflow,
        "version": workflow.versions.first(),
        "run_form": ManualRunForm(),
        "schedule": schedule,
        "schedule_form": ScheduleForm(
            initial={
                "enabled": bool(schedule and schedule.enabled),
                "interval_minutes": schedule.interval_minutes if schedule else 60,
            }
        ),
    }


@login_required
def workflow_detail(request, workflow_id):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow = get_workflow(organization=organization, workflow_id=workflow_id)
    if workflow is None:
        raise Http404("Workflow not found.")

    return render(request, "workflows/detail.html", _detail_context(organization, workflow))


@login_required
def workflow_canvas(request, workflow_id):
    """Read-only visual graph of one workflow version.

    The definition is rendered to SVG on the server: every user-controlled
    string is escaped inside the renderer, so the markup can be handed to the
    template as trusted. Version lookup stays inside the organization, and an
    unknown or non-numeric ``?version=`` is a 404 rather than a silent fallback.
    """
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow = get_workflow(organization=organization, workflow_id=workflow_id)
    if workflow is None:
        raise Http404("Workflow not found.")

    versions = workflow.versions.all()
    # An empty ``?version=`` means "latest"; only a real but unknown value 404s.
    requested = request.GET.get("version") or None

    version = None
    if requested is None:
        version = versions.first()  # ordering: -version_number (latest)
    else:
        if not requested.isdigit():
            raise Http404("Workflow version not found.")
        version = versions.filter(version_number=int(requested)).first()
        if version is None:
            raise Http404("Workflow version not found.")

    svg = render_workflow_canvas(version.definition) if version is not None else ""

    return render(
        request,
        "workflows/canvas.html",
        {
            "organization": organization,
            "workflow": workflow,
            "version": version,
            "versions": versions,
            "selected_version": version.version_number if version else None,
            "svg": mark_safe(svg),  # safe: renderer escapes all user input
        },
    )


@login_required
@require_POST
@owner_required
def workflow_schedule(request, workflow_id):
    """Enable, update or disable the interval schedule of an active workflow."""
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow = get_workflow(organization=organization, workflow_id=workflow_id)
    if workflow is None or not workflow.is_active:
        raise Http404("Workflow not found.")

    form = ScheduleForm(request.POST)
    if not form.is_valid():
        errors = "; ".join(
            message for field_errors in form.errors.values() for message in field_errors
        )
        messages.error(request, errors or "Invalid schedule.")
        return redirect("workflows:detail", workflow_id=workflow.id)

    schedule = set_schedule(
        organization=organization,
        workflow_id=workflow.id,
        enabled=form.cleaned_data["enabled"],
        interval_minutes=form.cleaned_data["interval_minutes"],
    )
    if schedule is None:
        raise Http404("Workflow not found.")

    messages.success(
        request,
        "Schedule enabled." if schedule.enabled else "Schedule disabled.",
    )
    return redirect("workflows:detail", workflow_id=workflow.id)


@login_required
@require_POST
def workflow_run(request, workflow_id):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow = get_workflow(organization=organization, workflow_id=workflow_id)
    if workflow is None or not workflow.is_active:
        raise Http404("Workflow not found.")

    form = ManualRunForm(request.POST)
    if not form.is_valid():
        context = _detail_context(organization, workflow)
        context["run_form"] = form
        return render(request, "workflows/detail.html", context, status=200)

    try:
        run = start_run(
            organization=organization,
            workflow_id=workflow.id,
            input_data=form.cleaned_data["input_json"],
            created_by=request.user,
        )
    except ValidationError as exc:
        form.add_error(None, exc)
        context = _detail_context(organization, workflow)
        context["run_form"] = form
        return render(request, "workflows/detail.html", context, status=200)

    if run is None:
        raise Http404("Workflow not found.")

    messages.success(request, f"Run {run.id} created. The worker will process it.")
    return redirect("executions:detail", run_id=run.id)


@csrf_exempt
@require_POST
def workflow_webhook(request, workflow_id):
    workflow = Workflow.objects.filter(pk=workflow_id, is_active=True).first()
    if workflow is None:
        raise Http404("Workflow not found.")

    token = request.headers.get("X-Webhook-Token", "")
    if not token or not hmac.compare_digest(token, workflow.webhook_token):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    raw_body = request.body or b""
    if len(raw_body) > MAX_MANUAL_INPUT_BYTES:
        return JsonResponse({"error": "Payload too large."}, status=400)

    try:
        input_data = validate_manual_run_input(raw_body.decode("utf-8"))
    except ValidationError as exc:
        return JsonResponse(
            {"error": exc.messages[0] if exc.messages else "Invalid payload."}, status=400
        )

    try:
        run = start_run(
            organization=workflow.organization,
            workflow_id=workflow.id,
            trigger=WorkflowRun.Trigger.WEBHOOK,
            input_data=input_data,
        )
    except ValidationError as exc:
        message = exc.messages[0] if exc.messages else "Invalid request."
        status = 429 if "Rate limit" in message else 400
        return JsonResponse({"error": message}, status=status)

    if run is None:
        raise Http404("Workflow not found.")

    return JsonResponse({"run_id": run.id, "status": run.status}, status=202)
