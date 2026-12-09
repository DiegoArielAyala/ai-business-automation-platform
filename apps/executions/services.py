from django.core.exceptions import ValidationError
from django.db import transaction

from apps.workflows.models import Workflow

from .models import StepRun, WorkflowRun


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
