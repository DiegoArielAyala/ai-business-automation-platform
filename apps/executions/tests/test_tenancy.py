import pytest

from apps.accounts.tests.factories import OrganizationFactory
from apps.executions.models import StepRun, WorkflowRun
from apps.executions.services import start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def test_workflow_run_queryset_filters_by_organization():
    own_organization = OrganizationFactory()
    foreign_organization = OrganizationFactory()
    own_workflow = WorkflowFactory(organization=own_organization)
    foreign_workflow = WorkflowFactory(organization=foreign_organization)
    create_workflow_version(
        organization=own_organization,
        workflow_id=own_workflow.id,
        definition=sample_definition(),
    )
    create_workflow_version(
        organization=foreign_organization,
        workflow_id=foreign_workflow.id,
        definition=sample_definition(),
    )
    own_run = start_run(organization=own_organization, workflow_id=own_workflow.id)
    foreign_run = start_run(organization=foreign_organization, workflow_id=foreign_workflow.id)

    assert list(WorkflowRun.objects.for_organization(own_organization)) == [own_run]
    assert foreign_run not in WorkflowRun.objects.for_organization(own_organization)


def test_step_run_queryset_filters_by_organization():
    own_organization = OrganizationFactory()
    foreign_organization = OrganizationFactory()
    own_workflow = WorkflowFactory(organization=own_organization)
    foreign_workflow = WorkflowFactory(organization=foreign_organization)
    create_workflow_version(
        organization=own_organization,
        workflow_id=own_workflow.id,
        definition=sample_definition(),
    )
    create_workflow_version(
        organization=foreign_organization,
        workflow_id=foreign_workflow.id,
        definition=sample_definition(),
    )
    own_run = start_run(organization=own_organization, workflow_id=own_workflow.id)
    foreign_run = start_run(organization=foreign_organization, workflow_id=foreign_workflow.id)

    own_steps = list(StepRun.objects.for_organization(own_organization))
    assert own_steps == list(own_run.steps.all())
    assert not set(own_steps) & set(foreign_run.steps.all())
