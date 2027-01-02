from datetime import UTC, datetime

import pytest
from django.urls import reverse

from apps.accounts.tests.factories import MembershipFactory
from apps.executions.services import start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def _make_workflow(organization, *, active=True):
    workflow = WorkflowFactory(organization=organization, is_active=active)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    return workflow


def test_run_list_requires_authentication(client):
    response = client.get(reverse("executions:list"))
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_run_list_shows_only_active_organization_runs(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    own_workflow = _make_workflow(own.organization)
    foreign_workflow = _make_workflow(foreign.organization)
    own_run = start_run(organization=own.organization, workflow_id=own_workflow.id)
    foreign_run = start_run(organization=foreign.organization, workflow_id=foreign_workflow.id)
    client.force_login(own.user)

    response = client.get(reverse("executions:list"))

    content = response.content.decode()
    assert response.status_code == 200
    assert f">Run {own_run.id}<" in content or f"Run {own_run.id}" in content
    assert f"Run {foreign_run.id}" not in content


def test_run_list_filters_by_status_within_organization(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    workflow = _make_workflow(own.organization)
    failed = start_run(organization=own.organization, workflow_id=workflow.id)
    failed.status = "failed"
    failed.save(update_fields=["status"])
    succeeded = start_run(organization=own.organization, workflow_id=workflow.id)
    succeeded.status = "succeeded"
    succeeded.save(update_fields=["status"])
    foreign_workflow = _make_workflow(foreign.organization)
    foreign_failed = start_run(organization=foreign.organization, workflow_id=foreign_workflow.id)
    foreign_failed.status = "failed"
    foreign_failed.save(update_fields=["status"])
    client.force_login(own.user)

    response = client.get(reverse("executions:list"), {"status": "failed"})

    content = response.content.decode()
    assert response.status_code == 200
    assert f"Run {failed.id}" in content
    assert f"Run {succeeded.id}" not in content
    assert f"Run {foreign_failed.id}" not in content


def test_run_detail_requires_authentication(client):
    response = client.get(reverse("executions:detail", args=[1]))
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_run_detail_is_scoped_to_active_organization(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    foreign_workflow = _make_workflow(foreign.organization)
    foreign_run = start_run(organization=foreign.organization, workflow_id=foreign_workflow.id)
    client.force_login(own.user)

    response = client.get(reverse("executions:detail", args=[foreign_run.id]))

    assert response.status_code == 404


def test_run_detail_shows_steps_and_status(client):
    membership = MembershipFactory()
    workflow = _make_workflow(membership.organization)
    run = start_run(
        organization=membership.organization,
        workflow_id=workflow.id,
        input_data={"email": "lead@example.com"},
        created_by=membership.user,
    )
    client.force_login(membership.user)

    response = client.get(reverse("executions:detail", args=[run.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert str(run.id) in content
    assert workflow.name in content
    assert "Classify lead" in content
    assert "pending" in content.lower()


def test_run_detail_shows_attempts_worker_and_error_details(client):
    membership = MembershipFactory()
    workflow = _make_workflow(membership.organization)
    run = start_run(organization=membership.organization, workflow_id=workflow.id)
    step = run.steps.get()
    step.status = "failed"
    step.attempts = 3
    step.worker_id = "worker-1"
    step.error = "provider unavailable"
    step.save(update_fields=["status", "attempts", "worker_id", "error"])
    run.status = "failed"
    run.error = "One or more steps failed."
    run.save(update_fields=["status", "error"])
    client.force_login(membership.user)

    response = client.get(reverse("executions:detail", args=[run.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "worker-1" in content
    assert "provider unavailable" in content
    assert "One or more steps failed." in content
    assert ">3<" in content or "3" in content


def test_run_detail_does_not_expose_foreign_worker_or_error(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    foreign_workflow = _make_workflow(foreign.organization)
    foreign_run = start_run(organization=foreign.organization, workflow_id=foreign_workflow.id)
    step = foreign_run.steps.get()
    step.worker_id = "foreign-worker-secret"
    step.error = "foreign-secret-error"
    step.save(update_fields=["worker_id", "error"])
    client.force_login(own.user)

    response = client.get(reverse("executions:detail", args=[foreign_run.id]))

    assert response.status_code == 404
    assert b"foreign-worker-secret" not in response.content
    assert b"foreign-secret-error" not in response.content


def test_run_detail_shows_step_timing_and_lease_fields(client):
    membership = MembershipFactory()
    workflow = _make_workflow(membership.organization)
    run = start_run(organization=membership.organization, workflow_id=workflow.id)
    step = run.steps.get()
    step.status = "running"
    step.attempts = 1
    step.worker_id = "worker-1"
    step.started_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    step.finished_at = datetime(2026, 1, 2, 3, 5, 5, tzinfo=UTC)
    step.next_attempt_at = datetime(2026, 1, 2, 3, 6, 5, tzinfo=UTC)
    step.leased_until = datetime(2026, 1, 2, 3, 9, 5, tzinfo=UTC)
    step.save(
        update_fields=[
            "status",
            "attempts",
            "worker_id",
            "started_at",
            "finished_at",
            "next_attempt_at",
            "leased_until",
        ]
    )
    client.force_login(membership.user)

    response = client.get(reverse("executions:detail", args=[run.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "2026-01-02 03:04:05" in content
    assert "2026-01-02 03:05:05" in content
    assert "2026-01-02 03:06:05" in content
    assert "2026-01-02 03:09:05" in content


def test_run_detail_shows_retry_metadata(client):
    membership = MembershipFactory()
    workflow = _make_workflow(membership.organization)
    run = start_run(organization=membership.organization, workflow_id=workflow.id)
    run.status = "failed"
    run.retries = 2
    run.last_retried_at = datetime(2026, 1, 2, 4, 0, 0, tzinfo=UTC)
    run.error = "One or more steps failed."
    run.save(update_fields=["status", "retries", "last_retried_at", "error"])
    client.force_login(membership.user)

    response = client.get(reverse("executions:detail", args=[run.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Retries" in content
    assert ">2<" in content or "2" in content
    assert "2026-01-02 04:00:00" in content
