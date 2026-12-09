import pytest
from django.core.exceptions import ValidationError

from apps.accounts.tests.factories import OrganizationFactory
from apps.executions.models import StepRun, WorkflowRun
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import (
    WorkflowFactory,
    WorkflowVersionFactory,
    sample_definition,
)

pytestmark = pytest.mark.django_db


def test_run_accepts_a_version_from_its_own_workflow():
    workflow = WorkflowFactory()
    version = WorkflowVersionFactory(workflow=workflow)

    run = WorkflowRun.objects.create(
        organization=workflow.organization,
        workflow=workflow,
        workflow_version=version,
    )

    assert run.status == WorkflowRun.Status.PENDING
    assert run.trigger == WorkflowRun.Trigger.MANUAL


def test_run_rejects_a_version_from_another_workflow():
    first = WorkflowFactory()
    second = WorkflowFactory(organization=first.organization)
    foreign_version = WorkflowVersionFactory(workflow=second)

    with pytest.raises(ValidationError):
        WorkflowRun.objects.create(
            organization=first.organization,
            workflow=first,
            workflow_version=foreign_version,
        )


def test_run_rejects_a_workflow_from_another_organization():
    workflow = WorkflowFactory()
    foreign_organization = OrganizationFactory()
    version = WorkflowVersionFactory(workflow=workflow)

    with pytest.raises(ValidationError):
        WorkflowRun.objects.create(
            organization=foreign_organization,
            workflow=workflow,
            workflow_version=version,
        )


def test_run_rejects_a_version_from_another_organization():
    workflow = WorkflowFactory()
    foreign_workflow = WorkflowFactory()
    foreign_version = WorkflowVersionFactory(workflow=foreign_workflow)

    with pytest.raises(ValidationError):
        WorkflowRun.objects.create(
            organization=workflow.organization,
            workflow=workflow,
            workflow_version=foreign_version,
        )


def test_step_run_rejects_a_run_from_another_organization():
    workflow = WorkflowFactory()
    version = create_workflow_version(
        organization=workflow.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    run = WorkflowRun.objects.create(
        organization=workflow.organization,
        workflow=workflow,
        workflow_version=version,
    )
    foreign_organization = OrganizationFactory()

    with pytest.raises(ValidationError):
        StepRun.objects.create(
            organization=foreign_organization,
            run=run,
            step_index=0,
            step_type="ai",
            step_name="Classify",
        )
