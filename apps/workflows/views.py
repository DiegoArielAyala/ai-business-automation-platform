import hmac

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.executions.models import WorkflowRun
from apps.executions.services import MAX_MANUAL_INPUT_BYTES, start_run, validate_manual_run_input

from .forms import ManualRunForm, WorkflowCreateForm
from .models import Workflow
from .services import create_workflow_with_version, get_workflow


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


@login_required
def workflow_detail(request, workflow_id):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow = get_workflow(organization=organization, workflow_id=workflow_id)
    if workflow is None:
        raise Http404("Workflow not found.")

    version = workflow.versions.first()
    run_form = ManualRunForm()
    return render(
        request,
        "workflows/detail.html",
        {
            "organization": organization,
            "workflow": workflow,
            "version": version,
            "run_form": run_form,
        },
    )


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
        version = workflow.versions.first()
        return render(
            request,
            "workflows/detail.html",
            {
                "organization": organization,
                "workflow": workflow,
                "version": version,
                "run_form": form,
            },
            status=200,
        )

    try:
        run = start_run(
            organization=organization,
            workflow_id=workflow.id,
            input_data=form.cleaned_data["input_json"],
            created_by=request.user,
        )
    except ValidationError as exc:
        form.add_error(None, exc)
        version = workflow.versions.first()
        return render(
            request,
            "workflows/detail.html",
            {
                "organization": organization,
                "workflow": workflow,
                "version": version,
                "run_form": form,
            },
            status=200,
        )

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
