"""Retention: old runs are purged in batches, recent runs are kept."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory
from apps.executions.models import AIUsageRecord, StepRun, WorkflowRun
from apps.executions.services import start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def _make_run(*, age: timedelta) -> WorkflowRun:
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    run = start_run(organization=organization, workflow_id=workflow.id)
    WorkflowRun.objects.filter(pk=run.pk).update(created_at=timezone.now() - age)
    return run


def test_purge_deletes_runs_older_than_retention_and_their_children():
    old_run = _make_run(age=timedelta(days=31))
    old_step = old_run.steps.first()
    AIUsageRecord.objects.create(
        organization=old_run.organization,
        run=old_run,
        step_run=old_step,
        provider="fake",
        status=AIUsageRecord.Status.SUCCEEDED,
    )
    recent_run = _make_run(age=timedelta(days=10))

    call_command("purge_old_runs")

    assert not WorkflowRun.objects.filter(pk=old_run.pk).exists()
    assert not StepRun.objects.filter(pk=old_step.pk).exists()
    assert not AIUsageRecord.objects.filter(run=old_run).exists()
    assert WorkflowRun.objects.filter(pk=recent_run.pk).exists()


def test_purge_respects_the_retention_setting(settings):
    # 10 days old: kept with the default 30-day retention, purged with 5.
    run = _make_run(age=timedelta(days=10))

    call_command("purge_old_runs")
    assert WorkflowRun.objects.filter(pk=run.pk).exists()

    settings.RUN_RETENTION_DAYS = 5
    call_command("purge_old_runs")

    assert not WorkflowRun.objects.filter(pk=run.pk).exists()


def test_purge_is_disabled_when_retention_is_zero(settings):
    run = _make_run(age=timedelta(days=3650))

    settings.RUN_RETENTION_DAYS = 0
    call_command("purge_old_runs")

    assert WorkflowRun.objects.filter(pk=run.pk).exists()


def test_purge_dry_run_reports_without_deleting():
    old_run = _make_run(age=timedelta(days=90))

    call_command("purge_old_runs", "--dry-run")

    assert WorkflowRun.objects.filter(pk=old_run.pk).exists()


def test_purge_deletes_in_batches_until_nothing_old_remains():
    runs = [_make_run(age=timedelta(days=60)) for _ in range(5)]

    call_command("purge_old_runs", "--batch-size", "2")

    assert not WorkflowRun.objects.filter(pk__in=[run.pk for run in runs]).exists()
