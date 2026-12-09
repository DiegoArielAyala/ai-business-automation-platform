import logging
import os
import socket
from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.ai.providers import AIRequest, get_ai_provider
from apps.workflows.models import Workflow
from apps.workflows.schema import StepType

from .delivery import deliver_step, get_http_client
from .models import StepRun, WorkflowRun

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
_WORKER_ID: str | None = None


def get_worker_id() -> str:
    """Return a stable identity for this worker process."""
    global _WORKER_ID
    if _WORKER_ID is None:
        _WORKER_ID = settings.WORKER_ID or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
        )
    return _WORKER_ID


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
        StepRun.objects.filter(
            status=StepRun.Status.PENDING,
            run__status__in=[WorkflowRun.Status.PENDING, WorkflowRun.Status.RUNNING],
        )
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .annotate(has_unfinished_previous=Exists(unfinished_previous))
        .filter(has_unfinished_previous=False)
    )


@transaction.atomic
def claim_step(*, now=None, worker_id=None):
    """Reserve one eligible step for a worker and give it a lease.

    ``select_for_update(skip_locked=True)`` lets several workers poll the same
    table without blocking each other. The row lock is released when this short
    transaction commits; execution happens outside it.

    The lease is the crash-detection mechanism: if the worker dies, another
    worker can reclaim the step after ``WORKER_LEASE_SECONDS``. ``lease_id`` is
    a fencing token, so a stalled worker cannot overwrite a newer claim.
    """
    now = now or timezone.now()
    step = (
        _eligible_steps(now)
        .select_for_update(skip_locked=True, of=("self",))
        .order_by("created_at", "step_index", "id")
        .first()
    )
    if step is None:
        return None

    step.status = StepRun.Status.RUNNING
    step.attempts += 1
    step.started_at = now
    step.finished_at = None
    step.next_attempt_at = None
    step.error = ""
    step.lease_id = uuid4()
    step.leased_until = now + timedelta(seconds=settings.WORKER_LEASE_SECONDS)
    step.worker_id = worker_id or get_worker_id()
    step.save(
        update_fields=[
            "status",
            "attempts",
            "started_at",
            "finished_at",
            "next_attempt_at",
            "error",
            "lease_id",
            "leased_until",
            "worker_id",
            "updated_at",
        ]
    )

    run = step.run
    if run.status == WorkflowRun.Status.PENDING:
        run.status = WorkflowRun.Status.RUNNING
        run.started_at = run.started_at or now
        run.save(update_fields=["status", "started_at", "updated_at"])

    return step


def _owned_step(step):
    """The current row for a step, only while this worker still holds the lease."""
    return StepRun.objects.filter(
        pk=step.pk,
        status=StepRun.Status.RUNNING,
        lease_id=step.lease_id,
    )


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


def _complete_step(step, now):
    """Mark a step succeeded, but only if this worker still owns the lease."""
    fields = {
        "status": StepRun.Status.SUCCEEDED,
        "output": step.output,
        "error": "",
        "finished_at": now,
        "next_attempt_at": None,
        "lease_id": None,
        "leased_until": None,
        "worker_id": "",
        "updated_at": now,
    }
    with transaction.atomic():
        updated = _owned_step(step).update(**fields)
        if not updated:
            logger.warning("Discarding result for step %s: lease was lost.", step.pk)
            step.refresh_from_db()
            return False
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)
    return True


def _retry_or_fail(step, exc, now):
    """Requeue or fail a step, but only if this worker still owns the lease."""
    terminal = step.attempts >= MAX_ATTEMPTS
    fields = {
        "status": StepRun.Status.FAILED if terminal else StepRun.Status.PENDING,
        "error": str(exc),
        "finished_at": now if terminal else None,
        "next_attempt_at": None if terminal else now + timedelta(seconds=2**step.attempts),
        "lease_id": None,
        "leased_until": None,
        "worker_id": "",
        "updated_at": now,
    }
    with transaction.atomic():
        updated = _owned_step(step).update(**fields)
        if not updated:
            logger.warning("Discarding failure for step %s: lease was lost.", step.pk)
            step.refresh_from_db()
            return False
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)
    return True


def _finalize_run(run, now):
    if run.status == WorkflowRun.Status.FAILED:
        return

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


@transaction.atomic
def recover_expired_steps(*, now=None):
    """Return steps whose worker died to the queue, or fail their last attempt.

    Rows are locked with ``SKIP LOCKED`` so several workers can recover in
    parallel. Rows without a lease are included for steps claimed before leases
    existed. A step that already used its last attempt is marked ``FAILED``.
    """
    now = now or timezone.now()
    expired = list(
        StepRun.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("run")
        .filter(
            Q(leased_until__isnull=True) | Q(leased_until__lt=now),
            status=StepRun.Status.RUNNING,
        )
        .order_by("leased_until", "id")
    )

    for step in expired:
        terminal = step.attempts >= MAX_ATTEMPTS
        fields = {
            "status": StepRun.Status.FAILED if terminal else StepRun.Status.PENDING,
            "error": (
                "Worker lease expired after the last attempt."
                if terminal
                else "Worker lease expired; step returned to the queue."
            ),
            "finished_at": now if terminal else None,
            "next_attempt_at": None if terminal else now + timedelta(seconds=2**step.attempts),
            "lease_id": None,
            "leased_until": None,
            "worker_id": "",
            "updated_at": now,
        }
        updated = StepRun.objects.filter(
            pk=step.pk,
            status=StepRun.Status.RUNNING,
        ).update(**fields)
        if not updated:
            continue
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)

    if expired:
        logger.info("Recovered %s expired step lease(s).", len(expired))
    return expired


def execute_step(step, *, provider=None, client=None, now=None):
    """Execute an already-claimed step and update the run state."""
    now = now or timezone.now()
    if step.lease_id is None:
        raise ValueError("Step must be claimed before it can be executed.")

    try:
        if step.step_type == StepType.AI:
            _execute_ai_step(step, provider or get_ai_provider())
        else:
            deliver_step(step, client or get_http_client())
    except Exception as exc:  # noqa: BLE001 - worker boundary records any failure
        logger.warning("Step %s failed: %s", step.pk, exc)
        _retry_or_fail(step, exc, now)
        return step

    _complete_step(step, now)
    return step


def process_one_step(*, provider=None, client=None, now=None):
    """Recover dead leases, then claim and execute one step.

    Returns ``None`` when there is no work.
    """
    recover_expired_steps(now=now)
    step = claim_step(now=now)
    if step is None:
        return None
    return execute_step(step, provider=provider, client=client, now=now)
