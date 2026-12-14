from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import (
    MAX_SCHEDULE_INTERVAL_MINUTES,
    MIN_SCHEDULE_INTERVAL_MINUTES,
    Workflow,
    WorkflowSchedule,
    WorkflowVersion,
)


def get_workflow(*, organization, workflow_id):
    """Return a workflow only when it belongs to the active organization."""
    return Workflow.objects.for_organization(organization).filter(pk=workflow_id).first()


def get_workflow_version(*, organization, version_id):
    """Return a version only when it belongs to the active organization."""
    return WorkflowVersion.objects.for_organization(organization).filter(pk=version_id).first()


@transaction.atomic
def create_workflow(*, organization, name, description=""):
    workflow = Workflow(organization=organization, name=name, description=description)
    workflow.full_clean()
    workflow.save()
    return workflow


@transaction.atomic
def create_workflow_with_version(*, organization, name, description, definition):
    """Create a workflow and its first version as one atomic operation."""
    workflow = create_workflow(organization=organization, name=name, description=description)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=definition,
    )
    return workflow


@transaction.atomic
def create_workflow_version(*, organization, workflow_id, definition):
    """Create the next immutable version of a workflow.

    The organization is part of the lookup, so a caller cannot create a version
    for a foreign workflow even by guessing its id. Locking the workflow row
    serializes concurrent version creation and keeps version numbers unique.
    """
    workflow = (
        Workflow.objects.for_organization(organization)
        .select_for_update()
        .filter(pk=workflow_id)
        .first()
    )
    if workflow is None:
        return None

    max_number = workflow.versions.aggregate(value=Max("version_number"))["value"] or 0
    version = WorkflowVersion(
        organization=organization,
        workflow=workflow,
        version_number=max_number + 1,
        definition=definition,
    )
    version.save()
    return version


@transaction.atomic
def set_schedule(*, organization, workflow_id, enabled, interval_minutes):
    """Enable, update or disable the interval schedule of a workflow.

    Returns ``None`` when the workflow belongs to another organization, so a
    caller cannot configure foreign data. The workflow row is locked with the
    same organization → workflow order used everywhere else.
    """
    workflow = (
        Workflow.objects.for_organization(organization)
        .select_for_update()
        .filter(pk=workflow_id)
        .first()
    )
    if workflow is None:
        return None

    interval = int(interval_minutes)
    if not MIN_SCHEDULE_INTERVAL_MINUTES <= interval <= MAX_SCHEDULE_INTERVAL_MINUTES:
        raise ValidationError(
            f"Schedule interval must be between {MIN_SCHEDULE_INTERVAL_MINUTES} "
            f"and {MAX_SCHEDULE_INTERVAL_MINUTES} minutes."
        )

    schedule = WorkflowSchedule.objects.select_for_update().filter(workflow=workflow).first()
    if schedule is None:
        schedule = WorkflowSchedule(
            organization=organization, workflow=workflow, interval_minutes=interval
        )
    else:
        schedule.interval_minutes = interval

    schedule.enabled = bool(enabled)
    if schedule.enabled:
        # First execution happens one interval from now, so enabling a schedule
        # never fires an unexpected run immediately.
        schedule.next_run_at = timezone.now() + timedelta(minutes=interval)
    schedule.save()
    return schedule
