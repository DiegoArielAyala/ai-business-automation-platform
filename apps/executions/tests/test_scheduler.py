from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import FakeAIProvider
from apps.executions.models import StepRun, WorkflowRun
from apps.executions.services import process_one_step, start_run, trigger_due_schedules
from apps.workflows.models import WorkflowSchedule
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory

pytestmark = pytest.mark.django_db

AI_ONLY_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "ai",
            "name": "Classify lead",
            "prompt": "Classify the lead as hot, warm or cold.",
        }
    ],
}


def _make_scheduled_workflow(organization, *, interval_minutes=30, enabled=True, active=True):
    workflow = WorkflowFactory(organization=organization, is_active=active)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=AI_ONLY_DEFINITION
    )
    now = timezone.now()
    schedule = WorkflowSchedule.objects.create(
        organization=organization,
        workflow=workflow,
        enabled=enabled,
        interval_minutes=interval_minutes,
        next_run_at=now - timedelta(minutes=1) if enabled else None,
    )
    return workflow, schedule


def test_due_schedule_creates_a_scheduled_run():
    organization = OrganizationFactory()
    _, schedule = _make_scheduled_workflow(organization)
    now = timezone.now()

    runs = trigger_due_schedules(now=now)

    assert len(runs) == 1
    run = runs[0]
    assert run.trigger == WorkflowRun.Trigger.SCHEDULE
    assert run.status == WorkflowRun.Status.PENDING
    assert run.workflow_id == schedule.workflow_id
    schedule.refresh_from_db()
    assert schedule.last_run_at == now
    assert schedule.next_run_at == now + timedelta(minutes=schedule.interval_minutes)


def test_schedule_that_is_not_due_is_ignored():
    organization = OrganizationFactory()
    _, schedule = _make_scheduled_workflow(organization)
    WorkflowSchedule.objects.filter(pk=schedule.pk).update(
        next_run_at=timezone.now() + timedelta(minutes=10)
    )

    assert trigger_due_schedules() == []
    assert WorkflowRun.objects.count() == 0


def test_disabled_schedule_is_ignored():
    organization = OrganizationFactory()
    _make_scheduled_workflow(organization, enabled=False)

    assert trigger_due_schedules() == []
    assert WorkflowRun.objects.count() == 0


def test_inactive_workflow_disables_the_schedule_instead_of_running():
    organization = OrganizationFactory()
    _, schedule = _make_scheduled_workflow(organization, active=False)

    runs = trigger_due_schedules()

    assert runs == []
    assert WorkflowRun.objects.count() == 0
    schedule.refresh_from_db()
    assert schedule.enabled is False
    assert schedule.next_run_at is None


def test_one_tick_processes_every_due_schedule():
    organization = OrganizationFactory()
    _make_scheduled_workflow(organization)
    _make_scheduled_workflow(organization)

    runs = trigger_due_schedules()

    assert len(runs) == 2
    assert WorkflowRun.objects.count() == 2


def test_org_run_rate_limit_keeps_the_schedule_enabled():
    organization = OrganizationFactory()
    _, schedule = _make_scheduled_workflow(organization)
    WorkflowSchedule.objects.filter(pk=schedule.pk).update(
        next_run_at=timezone.now() - timedelta(minutes=1)
    )
    other = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization, workflow_id=other.id, definition=AI_ONLY_DEFINITION
    )
    # Consume the whole organizational budget with manual runs.
    from django.test import override_settings

    with override_settings(ORG_RUNS_PER_MINUTE=1):
        start_run(organization=organization, workflow_id=other.id)
        runs = trigger_due_schedules()

    assert runs == []
    assert WorkflowRun.objects.count() == 1
    schedule.refresh_from_db()
    assert schedule.enabled is True
    # The tick backs off instead of failing, so the worker loop keeps running.
    assert schedule.next_run_at > timezone.now() - timedelta(minutes=1)


def test_worker_tick_triggers_a_due_schedule_and_processes_it():
    organization = OrganizationFactory()
    _make_scheduled_workflow(organization)

    step = process_one_step(provider=FakeAIProvider(output={"category": "hot"}))

    assert step is not None
    assert step.status == StepRun.Status.SUCCEEDED
    run = WorkflowRun.objects.get(trigger=WorkflowRun.Trigger.SCHEDULE)
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert run.output == {"category": "hot"}


def test_scheduled_runs_count_towards_the_organization_run_limit(settings):
    settings.ORG_RUNS_PER_MINUTE = 1
    organization = OrganizationFactory()
    _make_scheduled_workflow(organization, interval_minutes=5)

    first = trigger_due_schedules()
    assert len(first) == 1

    with pytest.raises(ValidationError) as exc:
        start_run(
            organization=organization,
            workflow_id=first[0].workflow_id,
            trigger=WorkflowRun.Trigger.MANUAL,
        )
    assert "organization" in str(exc.value)
