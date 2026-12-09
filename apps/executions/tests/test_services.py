import pytest
from django.core.exceptions import ValidationError

from apps.accounts.tests.factories import OrganizationFactory
from apps.executions.models import WorkflowRun
from apps.executions.services import get_run, list_runs, start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db

TWO_STEP_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "ai",
            "name": "Classify lead",
            "prompt": "Classify the lead as hot, warm or cold.",
        },
        {
            "type": "slack",
            "name": "Notify sales",
            "webhook_url": "https://hooks.slack.com/services/T000/B000/XXXX",
            "message_template": "New lead",
        },
    ],
}


def test_start_run_creates_a_run_and_its_steps():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    version = create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=TWO_STEP_DEFINITION,
    )

    run = start_run(
        organization=organization,
        workflow_id=workflow.id,
        input_data={"email": "lead@example.com"},
    )

    assert run.workflow_version == version
    assert run.status == WorkflowRun.Status.PENDING
    assert run.trigger == WorkflowRun.Trigger.MANUAL
    assert run.input == {"email": "lead@example.com"}
    assert list(run.steps.values_list("step_index", "step_type")) == [
        (0, "ai"),
        (1, "slack"),
    ]


def test_start_run_pins_the_latest_version_at_creation_time():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    first_version = create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    first_run = start_run(organization=organization, workflow_id=workflow.id)

    second_version = create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=TWO_STEP_DEFINITION,
    )
    second_run = start_run(organization=organization, workflow_id=workflow.id)

    assert first_run.workflow_version == first_version
    assert second_run.workflow_version == second_version
    first_run.refresh_from_db()
    assert first_run.workflow_version == first_version


def test_start_run_returns_none_for_a_foreign_workflow():
    owner_organization = OrganizationFactory()
    foreign_organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=owner_organization)
    create_workflow_version(
        organization=owner_organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )

    run = start_run(organization=foreign_organization, workflow_id=workflow.id)

    assert run is None
    assert WorkflowRun.objects.count() == 0


def test_start_run_requires_a_version():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)

    with pytest.raises(ValidationError):
        start_run(organization=organization, workflow_id=workflow.id)

    assert WorkflowRun.objects.count() == 0


def test_get_run_is_scoped_to_the_active_organization():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    run = start_run(organization=organization, workflow_id=workflow.id)
    foreign_organization = OrganizationFactory()

    assert get_run(organization=organization, run_id=run.id) == run
    assert get_run(organization=foreign_organization, run_id=run.id) is None


def test_list_runs_filters_by_organization_and_workflow():
    organization = OrganizationFactory()
    first_workflow = WorkflowFactory(organization=organization)
    second_workflow = WorkflowFactory(organization=organization)
    for workflow in (first_workflow, second_workflow):
        create_workflow_version(
            organization=organization,
            workflow_id=workflow.id,
            definition=sample_definition(),
        )
    first_run = start_run(organization=organization, workflow_id=first_workflow.id)
    second_run = start_run(organization=organization, workflow_id=second_workflow.id)
    foreign_workflow = WorkflowFactory()
    create_workflow_version(
        organization=foreign_workflow.organization,
        workflow_id=foreign_workflow.id,
        definition=sample_definition(),
    )
    foreign_run = start_run(
        organization=foreign_workflow.organization,
        workflow_id=foreign_workflow.id,
    )

    all_runs = list(list_runs(organization=organization))
    filtered_runs = list(list_runs(organization=organization, workflow_id=first_workflow.id))

    assert set(all_runs) == {first_run, second_run}
    assert foreign_run not in all_runs
    assert filtered_runs == [first_run]
