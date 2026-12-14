import pytest
from django.core.exceptions import ValidationError

from apps.accounts.tests.factories import OrganizationFactory
from apps.workflows.models import Workflow, WorkflowVersion
from apps.workflows.services import create_workflow, create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def test_version_stores_canonical_definition_and_schema_version():
    workflow = WorkflowFactory()
    version = create_workflow_version(
        organization=workflow.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )

    version.refresh_from_db()
    assert version.schema_version == 1
    assert version.definition["steps"][0]["type"] == "ai"
    assert len(version.checksum) == 64


def test_checksum_is_deterministic_for_equal_definitions():
    first = WorkflowFactory()
    second = WorkflowFactory()

    first_version = create_workflow_version(
        organization=first.organization,
        workflow_id=first.id,
        definition=sample_definition(),
    )
    second_version = create_workflow_version(
        organization=second.organization,
        workflow_id=second.id,
        definition=sample_definition(),
    )

    assert first_version.checksum == second_version.checksum


def test_version_rejects_invalid_definition_without_writing():
    workflow = WorkflowFactory()

    with pytest.raises(ValidationError):
        WorkflowVersion.objects.create(
            organization=workflow.organization,
            workflow=workflow,
            version_number=1,
            definition={"schema_version": 1, "steps": []},
        )

    assert WorkflowVersion.objects.count() == 0


def test_version_is_immutable_after_creation():
    workflow = WorkflowFactory()
    version = create_workflow_version(
        organization=workflow.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    original_number = version.version_number

    version.version_number = original_number + 100
    with pytest.raises(ValidationError):
        version.save()

    version.refresh_from_db()
    assert version.version_number == original_number


def test_version_rejects_a_workflow_from_another_organization():
    workflow = WorkflowFactory()
    foreign_organization = OrganizationFactory()

    with pytest.raises(ValidationError):
        WorkflowVersion.objects.create(
            organization=foreign_organization,
            workflow=workflow,
            version_number=1,
            definition=sample_definition(),
        )

    assert WorkflowVersion.objects.count() == 0


def test_version_stores_definitions_without_null_condition_noise():
    workflow = WorkflowFactory()
    definition = {
        "schema_version": 1,
        "steps": [
            {"type": "ai", "name": "Classify lead", "prompt": "Classify."},
            {
                "type": "http",
                "name": "Send",
                "url": "https://example.test/hook",
                "when": [
                    {"path": "steps.Classify lead.output.category", "op": "eq", "value": "hot"},
                    {"path": "input.email", "op": "exists"},
                ],
            },
        ],
    }

    version = create_workflow_version(
        organization=workflow.organization,
        workflow_id=workflow.id,
        definition=definition,
    )

    stored = version.definition["steps"]
    assert "when" not in stored[0]
    assert stored[1]["when"][0]["value"] == "hot"
    # ``exists`` carries no value: nulls are not persisted.
    assert "value" not in stored[1]["when"][1]


def test_workflow_name_is_unique_per_organization():
    workflow = WorkflowFactory(name="Lead triage")

    with pytest.raises(ValidationError):
        create_workflow(organization=workflow.organization, name="Lead triage")


def test_same_workflow_name_is_allowed_in_another_organization():
    first = WorkflowFactory(name="Lead triage")
    foreign_organization = OrganizationFactory()

    duplicate = Workflow.objects.create(organization=foreign_organization, name="Lead triage")

    assert duplicate.pk is not None
    assert duplicate.organization != first.organization
