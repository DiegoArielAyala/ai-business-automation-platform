import json
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory, UserFactory
from apps.executions.models import WorkflowRun
from apps.executions.services import (
    MANUAL_RUNS_PER_MINUTE,
    MAX_MANUAL_INPUT_BYTES,
    get_run,
    list_runs,
    start_run,
    validate_manual_run_input,
)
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


def test_validate_manual_run_input_accepts_object_and_rejects_invalid_shapes():
    assert validate_manual_run_input("") == {}
    assert validate_manual_run_input('{"name": "Ada"}') == {"name": "Ada"}

    for raw in ["[]", '"text"', "1", "true", "null"]:
        with pytest.raises(ValidationError):
            validate_manual_run_input(raw)

    with pytest.raises(ValidationError):
        validate_manual_run_input("{")


def test_validate_manual_run_input_enforces_max_size():
    oversized = json.dumps({"data": "x" * (MAX_MANUAL_INPUT_BYTES + 10)})
    with pytest.raises(ValidationError):
        validate_manual_run_input(oversized)


def test_start_run_rejects_inactive_workflow():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization, is_active=False)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )

    with pytest.raises(ValidationError):
        start_run(organization=organization, workflow_id=workflow.id)

    assert WorkflowRun.objects.count() == 0


def test_start_run_stores_created_by():
    organization = OrganizationFactory()
    user = UserFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )

    run = start_run(organization=organization, workflow_id=workflow.id, created_by=user)

    assert run.created_by == user


def test_manual_rate_limit_is_per_workflow():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    other = WorkflowFactory(organization=organization)
    for wf in (workflow, other):
        create_workflow_version(
            organization=organization, workflow_id=wf.id, definition=sample_definition()
        )

    for _ in range(MANUAL_RUNS_PER_MINUTE):
        start_run(organization=organization, workflow_id=workflow.id)

    with pytest.raises(ValidationError):
        start_run(organization=organization, workflow_id=workflow.id)

    # other workflow in same org is unaffected
    run = start_run(organization=organization, workflow_id=other.id)
    assert run is not None


def test_manual_rate_limit_ignores_old_runs():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=sample_definition()
    )

    for _ in range(MANUAL_RUNS_PER_MINUTE):
        run = start_run(organization=organization, workflow_id=workflow.id)
    WorkflowRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(minutes=2))

    run = start_run(organization=organization, workflow_id=workflow.id)
    assert run is not None


def test_org_wide_rate_limit_applies_across_workflows(settings):
    organization = OrganizationFactory()
    first = WorkflowFactory(organization=organization)
    second = WorkflowFactory(organization=organization)
    for wf in (first, second):
        create_workflow_version(
            organization=organization, workflow_id=wf.id, definition=sample_definition()
        )
    settings.ORG_RUNS_PER_MINUTE = 2

    start_run(organization=organization, workflow_id=first.id)
    start_run(organization=organization, workflow_id=second.id)

    with pytest.raises(ValidationError) as exc:
        start_run(organization=organization, workflow_id=first.id)
    assert "organization" in str(exc.value)
    assert WorkflowRun.objects.filter(organization=organization).count() == 2


def test_org_wide_rate_limit_does_not_leak_across_organizations(settings):
    settings.ORG_RUNS_PER_MINUTE = 1
    org_a = OrganizationFactory()
    org_b = OrganizationFactory()
    runs = []
    for org in (org_a, org_b):
        workflow = WorkflowFactory(organization=org)
        create_workflow_version(
            organization=org, workflow_id=workflow.id, definition=sample_definition()
        )
        runs.append(start_run(organization=org, workflow_id=workflow.id))

    assert all(run is not None for run in runs)


def test_system_rate_limit_caps_runs_across_organizations(settings):
    settings.ORG_RUNS_PER_MINUTE = 1000
    settings.SYSTEM_RUNS_PER_MINUTE = 2
    runs = []
    for _ in range(2):
        organization = OrganizationFactory()
        workflow = WorkflowFactory(organization=organization)
        create_workflow_version(
            organization=organization, workflow_id=workflow.id, definition=sample_definition()
        )
        runs.append(start_run(organization=organization, workflow_id=workflow.id))

    assert all(run is not None for run in runs)

    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=sample_definition()
    )
    with pytest.raises(ValidationError) as exc:
        start_run(organization=organization, workflow_id=workflow.id)

    assert "whole system" in str(exc.value)
    assert WorkflowRun.objects.count() == 2


def test_system_rate_limit_can_be_disabled(settings):
    settings.SYSTEM_RUNS_PER_MINUTE = 0
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=sample_definition()
    )

    run = start_run(organization=organization, workflow_id=workflow.id)

    assert run is not None


def test_system_rate_limit_ignores_old_runs(settings):
    settings.SYSTEM_RUNS_PER_MINUTE = 1
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=sample_definition()
    )
    run = start_run(organization=organization, workflow_id=workflow.id)
    WorkflowRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(minutes=2))

    second = start_run(organization=organization, workflow_id=workflow.id)

    assert second is not None
