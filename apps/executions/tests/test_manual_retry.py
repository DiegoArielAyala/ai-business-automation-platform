from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory
from apps.ai.providers import FakeAIProvider
from apps.executions.delivery import FakeHttpClient
from apps.executions.models import StepRun, WorkflowRun
from apps.executions.services import MAX_RUN_RETRIES, claim_step, execute_step, retry_run, start_run
from apps.workflows.models import Workflow
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory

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


def _make_run(organization, *, definition=TWO_STEP_DEFINITION, active=True):
    workflow = WorkflowFactory(organization=organization, is_active=active)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=definition
    )
    return start_run(organization=organization, workflow_id=workflow.id)


def _fail_first_step(run, *, attempts=3):
    """Drive a run into the FAILED state without going through the worker."""
    now = timezone.now()
    StepRun.objects.filter(run=run, step_index=0).update(
        status=StepRun.Status.FAILED,
        attempts=attempts,
        error="delivery failed",
        finished_at=now,
    )
    WorkflowRun.objects.filter(pk=run.pk).update(
        status=WorkflowRun.Status.FAILED,
        error="One or more steps failed.",
        finished_at=now,
    )
    run.refresh_from_db()
    return run


def test_retry_requeues_failed_steps_and_resets_their_attempts():
    organization = OrganizationFactory()
    run = _fail_first_step(_make_run(organization))

    retried = retry_run(organization=organization, run_id=run.id)

    step = retried.steps.get(step_index=0)
    assert step.status == StepRun.Status.PENDING
    assert step.attempts == 0
    assert step.error == ""
    assert step.next_attempt_at is None
    assert step.finished_at is None
    assert step.lease_id is None
    assert step.leased_until is None


def test_retry_keeps_successful_steps_and_reopens_the_run():
    organization = OrganizationFactory()
    run = _make_run(organization)
    StepRun.objects.filter(run=run, step_index=1).update(
        status=StepRun.Status.SUCCEEDED, output={"ok": True}
    )
    _fail_first_step(run)

    retried = retry_run(organization=organization, run_id=run.id)
    retried.refresh_from_db()

    assert retried.steps.get(step_index=1).status == StepRun.Status.SUCCEEDED
    assert retried.steps.get(step_index=1).output == {"ok": True}
    assert retried.status == WorkflowRun.Status.RUNNING
    assert retried.error == ""
    assert retried.finished_at is None
    assert retried.retries == 1
    assert retried.last_retried_at is not None


def test_retry_is_rejected_when_the_run_did_not_fail():
    organization = OrganizationFactory()
    run = _make_run(organization)

    with pytest.raises(ValidationError) as exc:
        retry_run(organization=organization, run_id=run.id)

    assert "failed" in str(exc.value).lower()
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.PENDING
    assert run.retries == 0


def test_retry_is_rejected_for_an_inactive_workflow():
    organization = OrganizationFactory()
    run = _fail_first_step(_make_run(organization))
    Workflow.objects.filter(pk=run.workflow_id).update(is_active=False)

    with pytest.raises(ValidationError):
        retry_run(organization=organization, run_id=run.id)

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.FAILED


def test_retry_returns_none_for_another_organization():
    foreign = MembershipFactory()
    run = _fail_first_step(_make_run(foreign.organization))
    other = MembershipFactory()

    assert retry_run(organization=other.organization, run_id=run.id) is None
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.FAILED
    assert run.retries == 0


def test_retry_enforces_the_per_run_limit():
    organization = OrganizationFactory()
    run = _fail_first_step(_make_run(organization))
    WorkflowRun.objects.filter(pk=run.pk).update(retries=MAX_RUN_RETRIES)

    with pytest.raises(ValidationError) as exc:
        retry_run(organization=organization, run_id=run.id)

    assert "retry limit" in str(exc.value).lower()


def test_retry_enforces_the_organization_rate_limit(settings):
    settings.RUN_RETRIES_PER_MINUTE = 1
    organization = OrganizationFactory()
    first = _fail_first_step(_make_run(organization))
    second = _fail_first_step(_make_run(organization))

    retry_run(organization=organization, run_id=first.id)

    with pytest.raises(ValidationError) as exc:
        retry_run(organization=organization, run_id=second.id)

    assert "Rate limit" in str(exc.value)
    second.refresh_from_db()
    assert second.retries == 0


def test_retry_rate_limit_does_not_leak_across_organizations(settings):
    settings.RUN_RETRIES_PER_MINUTE = 1
    org_a = OrganizationFactory()
    org_b = OrganizationFactory()
    run_a = _fail_first_step(_make_run(org_a))
    run_b = _fail_first_step(_make_run(org_b))

    retry_run(organization=org_a, run_id=run_a.id)
    retry_run(organization=org_b, run_id=run_b.id)

    run_a.refresh_from_db()
    run_b.refresh_from_db()
    assert run_a.retries == 1
    assert run_b.retries == 1


def test_retry_rate_limit_window_expires():
    organization = OrganizationFactory()
    first = _fail_first_step(_make_run(organization))
    second = _fail_first_step(_make_run(organization))

    retry_run(organization=organization, run_id=first.id)
    WorkflowRun.objects.filter(pk=first.pk).update(
        last_retried_at=timezone.now() - timedelta(minutes=2)
    )

    retry_run(organization=organization, run_id=second.id)
    second.refresh_from_db()
    assert second.retries == 1


def test_retried_run_can_finish_successfully():
    organization = OrganizationFactory()
    run = _fail_first_step(_make_run(organization))

    retry_run(organization=organization, run_id=run.id)

    first = claim_step()
    execute_step(first, provider=FakeAIProvider(output={"category": "hot"}))
    second = claim_step()
    execute_step(second, client=FakeHttpClient())

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert run.retries == 1
    assert run.finished_at is not None


# --- View layer -----------------------------------------------------------


def _client_with_failed_run():
    membership = MembershipFactory()
    run = _fail_first_step(_make_run(membership.organization))
    client = Client()
    client.force_login(membership.user)
    return client, run, membership


def test_retry_view_requires_authentication():
    response = Client().post(reverse("executions:retry", args=[1]))
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_retry_view_rejects_get_requests():
    client, run, _ = _client_with_failed_run()

    response = client.get(reverse("executions:retry", args=[run.id]))

    assert response.status_code == 405
    run.refresh_from_db()
    assert run.retries == 0


def test_retry_view_is_scoped_to_the_active_organization():
    foreign = MembershipFactory()
    foreign_run = _fail_first_step(_make_run(foreign.organization))
    own = MembershipFactory()
    client = Client()
    client.force_login(own.user)

    response = client.post(reverse("executions:retry", args=[foreign_run.id]))

    assert response.status_code == 404
    foreign_run.refresh_from_db()
    assert foreign_run.retries == 0


def test_retry_view_requeues_and_redirects_with_a_message():
    client, run, _ = _client_with_failed_run()

    response = client.post(reverse("executions:retry", args=[run.id]))

    assert response.status_code == 302
    assert response.url == reverse("executions:detail", args=[run.id])
    follow = client.get(response.url)
    content = follow.content.decode()
    assert "queued for retry" in content
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.RUNNING
    assert run.retries == 1


def test_retry_view_shows_validation_errors_without_changing_state():
    client, run, _ = _client_with_failed_run()
    WorkflowRun.objects.filter(pk=run.pk).update(
        status=WorkflowRun.Status.PENDING, error="", finished_at=None
    )

    response = client.post(reverse("executions:retry", args=[run.id]), follow=True)

    content = response.content.decode()
    assert "Only failed runs" in content
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.PENDING
    assert run.retries == 0
