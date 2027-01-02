import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from .models import WorkflowRun
from .services import get_run, list_runs, retry_run


def _require_organization(request):
    if request.organization is None:
        messages.error(request, "No active organization is available for this account.")
    return request.organization


@login_required
def run_list(request):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow_id = request.GET.get("workflow_id")
    workflow_id_int = None
    if workflow_id:
        try:
            workflow_id_int = int(workflow_id)
        except (TypeError, ValueError):
            workflow_id_int = None
    status = request.GET.get("status") or None
    runs = list_runs(organization=organization, workflow_id=workflow_id_int, status=status)
    return render(
        request,
        "executions/list.html",
        {
            "organization": organization,
            "runs": runs,
            "workflow_id": workflow_id_int,
            "status": status,
            "status_choices": WorkflowRun.Status.choices,
        },
    )


def _preview(value, limit=1000):
    if value in (None, "", {}, []):
        return "", ""
    text = json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)
    if len(text) <= limit:
        return text, ""
    return text[:limit] + "\n... (truncated)", text


@login_required
def run_detail(request, run_id):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    run = get_run(organization=organization, run_id=run_id)
    if run is None:
        raise Http404("Run not found.")

    input_preview, input_full = _preview(run.input)
    output_preview, output_full = _preview(run.output)
    steps = []
    for step in run.steps.all():
        output_p, output_f = _preview(step.output)
        steps.append(
            {
                "obj": step,
                "output_preview": output_p,
                "output_full": output_f,
            }
        )

    return render(
        request,
        "executions/detail.html",
        {
            "organization": organization,
            "run": run,
            "input_preview": input_preview,
            "input_full": input_full,
            "output_preview": output_preview,
            "output_full": output_full,
            "steps": steps,
        },
    )


@login_required
@require_POST
def run_retry(request, run_id):
    """Requeue the failed steps of a run owned by the active organization."""
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    try:
        run = retry_run(organization=organization, run_id=run_id)
    except ValidationError as exc:
        messages.error(request, exc.messages[0] if exc.messages else "Retry is not allowed.")
        return redirect("executions:detail", run_id=run_id)

    if run is None:
        raise Http404("Run not found.")

    messages.success(request, f"Run {run.id} queued for retry.")
    return redirect("executions:detail", run_id=run_id)
