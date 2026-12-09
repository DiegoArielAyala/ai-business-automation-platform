import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.ai.providers import AIRequest, get_ai_provider
from apps.workflows.models import Workflow
from apps.workflows.schema import StepType

from .models import StepRun, WorkflowRun

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3


def get_run(*, organization, run_id):
    """Return a run only when it belongs to the active organization."""
    return (
        WorkflowRun.objects.for_organization(organization)
        .select_related("workflow", "workflow_version")
        .filter(pk=run_id)
        .first()
    )


def list_runs(*, organization, workflow_id=None):
    """List runs for the active organization, optionally filtered by workflow."""
    runs = WorkflowRun.objects.for_organization(organization).select_related(
        "workflow", "workflow_version"
    )
    if workflow_id is not None:
        runs = runs.filter(workflow_id=workflow_id)
    return runs


@transaction.atomic
def start_run(*, organization, workflow_id, trigger=WorkflowRun.Trigger.MANUAL, input_data=None):
    """Create a run pinned to the workflow's latest version and its step rows.

    Returns ``None`` when the workflow does not belong to the active
    organization, so callers cannot start runs for foreign data.
    """
    workflow = Workflow.objects.for_organization(organization).filter(pk=workflow_id).first()
    if workflow is None:
        return None

    version = workflow.versions.first()
    if version is None:
        raise ValidationError("A workflow needs at least one version before it can run.")

    run = WorkflowRun(
        organization=organization,
        workflow=workflow,
        workflow_version=version,
        trigger=trigger,
        input=input_data or {},
    )
    run.full_clean()
    run.save()

    for index, step in enumerate(version.definition.get("steps", [])):
        StepRun.objects.create(
            organization=organization,
            run=run,
            step_index=index,
            step_type=step["type"],
            step_name=step["name"],
        )

    return run


def _eligible_steps(now):
    """Pending steps whose previous steps are already terminal.

    A step can only run when every earlier step succeeded or was intentionally
    skipped. This keeps a linear workflow ordered even with several workers.
    """
    unfinished_previous = StepRun.objects.filter(
        run=OuterRef("run"),
        step_index__lt=OuterRef("step_index"),
    ).exclude(status__in=[StepRun.Status.SUCCEEDED, StepRun.Status.SKIPPED])

    return (
        StepRun.objects.filter(status=StepRun.Status.PENDING)
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .annotate(has_unfinished_previous=Exists(unfinished_previous))
        .filter(has_unfinished_previous=False)
    )


@transaction.atomic
def claim_step(*, now=None):
    """Reserve one eligible step for a worker.

    ``select_for_update(skip_locked=True)`` lets several workers poll the same
    table without blocking each other. The row lock is released when this short
    transaction commits; execution happens outside it.
    """
    now = now or timezone.now()
    step = (
        _eligible_steps(now)
        .select_for_update(skip_locked=True)
        .order_by("created_at", "step_index", "id")
        .first()
    )
    if step is None:
        return None

    step.status = StepRun.Status.RUNNING
    step.attempts += 1
    step.started_at = now
    step.finished_at = None
    step.error = ""
    step.save(
        update_fields=[
            "status",
            "attempts",
            "started_at",
            "finished_at",
            "error",
            "updated_at",
        ]
    )

    run = step.run
    if run.status == WorkflowRun.Status.PENDING:
        run.status = WorkflowRun.Status.RUNNING
        run.started_at = run.started_at or now
        run.save(update_fields=["status", "started_at", "updated_at"])

    return step


def _execute_ai_step(step, provider):
    definition = step.run.workflow_version.definition
    step_definition = definition["steps"][step.step_index]
    response = provider.run(
        AIRequest(
            prompt=step_definition["prompt"],
            input=step.run.input,
        )
    )
    step.output = response.model_dump(mode="json")


def _skip_step(step):
    """Temporary handler for integrations delivered in the next stage."""
    step.output = {
        "skipped": True,
        "reason": "Delivery handlers are implemented in the next stage.",
    }


def _retry_or_fail(step, exc, now):
    step.error = str(exc)
    step.finished_at = None

    if step.attempts >= MAX_ATTEMPTS:
        step.status = StepRun.Status.FAILED
        step.finished_at = now
        step.next_attempt_at = None
    else:
        step.status = StepRun.Status.PENDING
        step.next_attempt_at = now + timedelta(seconds=2**step.attempts)

    with transaction.atomic():
        step.save(
            update_fields=[
                "status",
                "error",
                "finished_at",
                "next_attempt_at",
                "updated_at",
            ]
        )
        _finalize_run(step.run, now)
    return step


def _finalize_run(run, now):
    steps = list(run.steps.all())

    if any(step.status == StepRun.Status.FAILED for step in steps):
        run.status = WorkflowRun.Status.FAILED
        run.error = "One or more steps failed."
        run.finished_at = now
    elif all(step.status in {StepRun.Status.SUCCEEDED, StepRun.Status.SKIPPED} for step in steps):
        run.status = (
            WorkflowRun.Status.PARTIAL
            if any(step.status == StepRun.Status.SKIPPED for step in steps)
            else WorkflowRun.Status.SUCCEEDED
        )
        run.error = ""
        run.finished_at = now
    else:
        run.status = WorkflowRun.Status.RUNNING
        run.finished_at = None

    ai_outputs = [
        step.output.get("output")
        for step in steps
        if step.step_type == StepType.AI
        and step.status == StepRun.Status.SUCCEEDED
        and step.output.get("output") is not None
    ]
    if ai_outputs:
        run.output = ai_outputs[-1]

    run.save(update_fields=["status", "output", "error", "finished_at", "updated_at"])


def execute_step(step, *, provider=None, now=None):
    """Execute an already-claimed step and update the run state."""
    now = now or timezone.now()

    try:
        if step.step_type == StepType.AI:
            _execute_ai_step(step, provider or get_ai_provider())
            step.status = StepRun.Status.SUCCEEDED
        else:
            _skip_step(step)
            step.status = StepRun.Status.SKIPPED
    except Exception as exc:  # noqa: BLE001 - worker boundary records any failure
        logger.warning("Step %s failed: %s", step.pk, exc)
        return _retry_or_fail(step, exc, now)

    step.error = ""
    step.finished_at = now
    step.next_attempt_at = None
    with transaction.atomic():
        step.save(
            update_fields=[
                "status",
                "output",
                "error",
                "finished_at",
                "next_attempt_at",
                "updated_at",
            ]
        )
        _finalize_run(step.run, now)
    return step


def process_one_step(*, provider=None, now=None):
    """Claim and execute one step. Returns ``None`` when there is no work."""
    step = claim_step(now=now)
    if step is None:
        return None
    return execute_step(step, provider=provider, now=now)
