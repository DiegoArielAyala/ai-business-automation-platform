from django.db import transaction
from django.db.models import Max

from .models import Workflow, WorkflowVersion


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
