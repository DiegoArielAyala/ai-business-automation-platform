import pytest
from django.core.exceptions import ValidationError

from apps.accounts.tests.factories import OrganizationFactory
from apps.workflows.models import Workflow, WorkflowVersion
from apps.workflows.services import (
    create_workflow,
    create_workflow_version,
    create_workflow_with_version,
    get_workflow,
    get_workflow_version,
)
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def test_create_workflow_assigns_the_active_organization():
    organization = OrganizationFactory()

    workflow = create_workflow(
        organization=organization,
        name="Lead triage",
        description="Classify inbound leads.",
    )

    assert workflow.organization == organization
    assert workflow.is_active is True


def test_create_workflow_version_assigns_sequential_numbers():
    organization = OrganizationFactory()
    workflow = create_workflow(organization=organization, name="Lead triage")

    first = create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    second = create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )

    assert (first.version_number, second.version_number) == (1, 2)


def test_invalid_definition_does_not_create_a_version():
    organization = OrganizationFactory()
    workflow = create_workflow(organization=organization, name="Lead triage")

    with pytest.raises(ValidationError):
        create_workflow_version(
            organization=organization,
            workflow_id=workflow.id,
            definition={"schema_version": 1, "steps": []},
        )

    assert WorkflowVersion.objects.count() == 0


def test_create_workflow_with_version_rolls_back_when_the_version_is_invalid():
    organization = OrganizationFactory()

    with pytest.raises(ValidationError):
        create_workflow_with_version(
            organization=organization,
            name="Broken workflow",
            description="",
            definition={"schema_version": 1, "steps": []},
        )

    assert Workflow.objects.count() == 0
    assert WorkflowVersion.objects.count() == 0


def test_create_workflow_version_returns_none_for_a_foreign_workflow():
    owner_organization = OrganizationFactory()
    foreign_organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=owner_organization)

    result = create_workflow_version(
        organization=foreign_organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )

    assert result is None
    assert WorkflowVersion.objects.count() == 0


def test_get_workflow_is_scoped_to_the_active_organization():
    owner_organization = OrganizationFactory()
    foreign_organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=owner_organization)

    assert get_workflow(organization=owner_organization, workflow_id=workflow.id) == workflow
    assert get_workflow(organization=foreign_organization, workflow_id=workflow.id) is None


def test_get_workflow_version_is_scoped_to_the_active_organization():
    organization = OrganizationFactory()
    workflow = create_workflow(organization=organization, name="Lead triage")
    version = create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    foreign_organization = OrganizationFactory()

    assert get_workflow_version(organization=organization, version_id=version.id) == version
    assert get_workflow_version(organization=foreign_organization, version_id=version.id) is None
