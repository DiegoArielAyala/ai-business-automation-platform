import threading
import time
from datetime import timedelta

import pytest
from django.conf import settings
from django.db import connections, transaction
from django.test import override_settings
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import AIProviderError, FakeAIProvider
from apps.executions.delivery import FakeHttpClient, OutboundResponse
from apps.executions.models import StepRun, WorkflowRun
from apps.executions.services import (
    MAX_ATTEMPTS,
    claim_step,
    execute_step,
    process_one_step,
    recover_expired_steps,
    renew_step_lease,
    start_run,
)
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

AI_AND_HTTP_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "ai",
            "name": "Classify lead",
            "prompt": "Classify the lead as hot, warm or cold.",
        },
        {
            "type": "http",
            "name": "Send to CRM",
            "url": "https://example.test/leads",
            "method": "POST",
        },
    ],
}


class FailingProvider:
    def run(self, request):
        raise AIProviderError("provider unavailable")


def make_run(definition=AI_ONLY_DEFINITION):
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=definition,
    )
    return start_run(
        organization=organization,
        workflow_id=workflow.id,
        input_data={"email": "lead@example.com"},
    )


def test_steps_from_a_failed_run_are_not_claimed():
    run = make_run()
    run.status = WorkflowRun.Status.FAILED
    run.save(update_fields=["status"])

    assert claim_step() is None


def test_claim_step_sets_a_lease():
    make_run()
    now = timezone.now()

    step = claim_step(now=now, worker_id="worker-a")

    step.refresh_from_db()
    assert step.lease_id is not None
    assert step.leased_until == now + timedelta(seconds=settings.WORKER_LEASE_SECONDS)
    assert step.worker_id == "worker-a"


def test_expired_lease_is_requeued_and_can_be_retried():
    run = make_run()
    start = timezone.now()
    step = claim_step(now=start, worker_id="dead-worker")
    expired_at = start + timedelta(seconds=settings.WORKER_LEASE_SECONDS + 1)

    recovered = recover_expired_steps(now=expired_at)

    assert [item.pk for item in recovered] == [step.pk]
    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert step.lease_id is None
    assert step.leased_until is None
    assert step.worker_id == ""
    assert step.attempts == 1
    assert step.next_attempt_at == expired_at + timedelta(seconds=2)
    assert run.status == WorkflowRun.Status.RUNNING

    retry = claim_step(now=step.next_attempt_at)
    execute_step(retry, provider=FakeAIProvider(output={"category": "hot"}))

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED


def test_live_lease_is_not_recovered():
    make_run()
    start = timezone.now()
    step = claim_step(now=start)

    recovered = recover_expired_steps(
        now=start + timedelta(seconds=settings.WORKER_LEASE_SECONDS - 1)
    )

    step.refresh_from_db()
    assert recovered == []
    assert step.status == StepRun.Status.RUNNING


def test_expired_lease_fails_the_run_after_the_last_attempt():
    run = make_run()
    start = timezone.now()
    step = claim_step(now=start)
    step.attempts = MAX_ATTEMPTS
    step.save(update_fields=["attempts"])
    expired_at = start + timedelta(seconds=settings.WORKER_LEASE_SECONDS + 1)

    recover_expired_steps(now=expired_at)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.FAILED
    assert step.error == "Worker lease expired after the last attempt."
    assert step.lease_id is None
    assert step.finished_at == expired_at
    assert run.status == WorkflowRun.Status.FAILED


def test_stale_worker_cannot_overwrite_a_new_lease():
    run = make_run()
    start = timezone.now()
    stale_step = claim_step(now=start, worker_id="worker-a")
    stale_lease = stale_step.lease_id
    expired_at = start + timedelta(seconds=settings.WORKER_LEASE_SECONDS + 1)
    recover_expired_steps(now=expired_at)
    fresh_at = expired_at + timedelta(seconds=2)
    fresh_step = claim_step(now=fresh_at, worker_id="worker-b")
    assert fresh_step.lease_id != stale_lease

    execute_step(
        stale_step,
        provider=FakeAIProvider(output={"category": "stale"}),
        now=fresh_at,
    )

    current = StepRun.objects.get(pk=run.steps.get().pk)
    assert current.status == StepRun.Status.RUNNING
    assert current.lease_id == fresh_step.lease_id
    assert current.output == {}

    execute_step(
        fresh_step,
        provider=FakeAIProvider(output={"category": "fresh"}),
        now=fresh_at,
    )

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert run.output == {"category": "fresh"}


def test_stale_worker_cannot_requeue_a_new_lease():
    make_run()
    start = timezone.now()
    stale_step = claim_step(now=start, worker_id="worker-a")
    expired_at = start + timedelta(seconds=settings.WORKER_LEASE_SECONDS + 1)
    recover_expired_steps(now=expired_at)
    fresh_at = expired_at + timedelta(seconds=2)
    fresh_step = claim_step(now=fresh_at, worker_id="worker-b")

    execute_step(stale_step, provider=FailingProvider(), now=fresh_at)

    current = StepRun.objects.get(pk=fresh_step.pk)
    assert current.status == StepRun.Status.RUNNING
    assert current.lease_id == fresh_step.lease_id
    assert current.next_attempt_at is None


def test_idempotency_key_is_stable_across_retries():
    make_run(definition=AI_AND_HTTP_DEFINITION)
    start = timezone.now()
    execute_step(
        claim_step(now=start),
        provider=FakeAIProvider(output={"category": "hot"}),
        now=start,
    )
    first_client = FakeHttpClient(OutboundResponse(status_code=500, body="boom"))
    first_step = claim_step(now=start)
    execute_step(first_step, client=first_client, now=start)
    first_step.refresh_from_db()

    second_client = FakeHttpClient()
    second_step = claim_step(now=first_step.next_attempt_at)
    execute_step(second_step, client=second_client, now=first_step.next_attempt_at)

    first_key = first_client.requests[0].headers["Idempotency-Key"]
    second_key = second_client.requests[0].headers["Idempotency-Key"]
    assert first_key == second_key == f"step-run-{first_step.pk}"


def test_process_one_step_recovers_before_claiming():
    make_run()
    start = timezone.now()
    step = claim_step(now=start)
    expired_at = start + timedelta(seconds=settings.WORKER_LEASE_SECONDS + 1)

    assert process_one_step(now=expired_at) is None

    step.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert step.next_attempt_at == expired_at + timedelta(seconds=2)


@pytest.mark.django_db(transaction=True)
def test_claim_step_skips_a_row_locked_by_another_worker():
    first_run = make_run()
    second_run = make_run()
    first_step = first_run.steps.get()
    second_step = second_run.steps.get()
    locked = threading.Event()
    release = threading.Event()

    def hold_first_step_lock():
        try:
            with transaction.atomic():
                with connections["default"].cursor() as cursor:
                    cursor.execute(
                        "SELECT id FROM executions_steprun WHERE id = %s FOR UPDATE",
                        [first_step.pk],
                    )
                    locked.set()
                    release.wait(timeout=10)
        finally:
            connections.close_all()

    thread = threading.Thread(target=hold_first_step_lock, daemon=True)
    thread.start()
    assert locked.wait(timeout=10)
    try:
        claimed = claim_step()
        assert claimed is not None
        assert claimed.pk != first_step.pk
        assert claimed.pk == second_step.pk
    finally:
        release.set()
        thread.join(timeout=10)

    assert not thread.is_alive()


def test_renew_step_lease_extends_owned_lease():
    make_run()
    start = timezone.now()
    step = claim_step(now=start, worker_id="worker-a")
    renewed_at = start + timedelta(seconds=10)

    renewed = renew_step_lease(step, now=renewed_at)

    step.refresh_from_db()
    assert renewed is True
    assert step.leased_until == renewed_at + timedelta(seconds=settings.WORKER_LEASE_SECONDS)
    assert step.worker_id == "worker-a"
    assert step.status == StepRun.Status.RUNNING


def test_renew_step_lease_does_not_touch_a_lost_lease():
    make_run()
    start = timezone.now()
    stale_step = claim_step(now=start, worker_id="worker-a")
    expired_at = start + timedelta(seconds=settings.WORKER_LEASE_SECONDS + 1)
    recover_expired_steps(now=expired_at)
    fresh_at = expired_at + timedelta(seconds=2)
    fresh_step = claim_step(now=fresh_at, worker_id="worker-b")

    renewed = renew_step_lease(stale_step, now=fresh_at)

    fresh_step.refresh_from_db()
    assert renewed is False
    assert fresh_step.lease_id != stale_step.lease_id
    assert fresh_step.leased_until == fresh_at + timedelta(seconds=settings.WORKER_LEASE_SECONDS)


@override_settings(WORKER_LEASE_SECONDS=1, WORKER_HEARTBEAT_SECONDS=0.1)
@pytest.mark.django_db(transaction=True)
def test_execute_step_renews_lease_while_work_is_running():
    run = make_run()
    step = claim_step()
    claimed_lease = StepRun.objects.get(pk=step.pk).leased_until

    class SlowProvider:
        name = "slow"
        model = "slow-model"

        def run(self, request):
            time.sleep(0.35)
            current = StepRun.objects.get(pk=step.pk)
            self.leased_until_during_run = current.leased_until
            return FakeAIProvider(output={"category": "hot"}).run(request)

    provider = SlowProvider()
    execute_step(step, provider=provider)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert provider.leased_until_during_run > claimed_lease
    # The heartbeat stops before completion, so it cannot write to a finished step.
    assert step.lease_id is None
    assert step.leased_until is None
    assert step.worker_id == ""


@override_settings(WORKER_LEASE_SECONDS=1, WORKER_HEARTBEAT_SECONDS=100)
@pytest.mark.django_db(transaction=True)
def test_heartbeat_interval_is_capped_below_the_lease():
    make_run()
    step = claim_step()
    claimed_lease = StepRun.objects.get(pk=step.pk).leased_until

    class SlowProvider:
        name = "slow"
        model = "slow-model"

        def run(self, request):
            time.sleep(0.8)
            self.leased_until_during_run = StepRun.objects.get(pk=step.pk).leased_until
            return FakeAIProvider(output={"category": "hot"}).run(request)

    provider = SlowProvider()
    execute_step(step, provider=provider)

    assert provider.leased_until_during_run > claimed_lease
    assert recover_expired_steps(now=timezone.now()) == []


@override_settings(WORKER_LEASE_SECONDS=1, WORKER_HEARTBEAT_SECONDS=0.1)
@pytest.mark.django_db(transaction=True)
def test_long_running_step_is_not_recovered_while_heartbeat_is_active():
    run = make_run()
    step = claim_step()
    step_id = step.pk
    observed = {}

    class SlowProvider:
        name = "slow"
        model = "slow-model"

        def run(self, request):
            time.sleep(1.4)
            return FakeAIProvider(output={"category": "hot"}).run(request)

    def run_step():
        try:
            execute_step(step, provider=SlowProvider())
        finally:
            connections.close_all()

    worker = threading.Thread(target=run_step)
    worker.start()
    time.sleep(1.1)
    observed["recovered"] = recover_expired_steps(now=timezone.now())
    observed["mid_status"] = StepRun.objects.get(pk=step_id).status
    worker.join(timeout=10)

    final = StepRun.objects.get(pk=step_id)
    run.refresh_from_db()
    assert not worker.is_alive()
    assert observed["recovered"] == []
    assert observed["mid_status"] == StepRun.Status.RUNNING
    assert final.status == StepRun.Status.SUCCEEDED
    assert run.status == WorkflowRun.Status.SUCCEEDED
