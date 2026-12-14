"""Conditional steps in the worker: evaluation, skip semantics, and quotas."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import FakeAIProvider
from apps.executions.delivery import FakeHttpClient, OutboundResponse
from apps.executions.models import AIUsageRecord, StepRun, WorkflowRun
from apps.executions.services import (
    claim_step,
    execute_step,
    process_one_step,
    recover_expired_steps,
    retry_run,
    start_run,
)
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory

pytestmark = pytest.mark.django_db

SLACK_HOOK = "https://hooks.slack.com/services/T000/B000/XXXX"

CONDITIONAL_HTTP_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "http",
            "name": "Send to CRM",
            "url": "https://example.test/leads",
            "body_template": "{}",
            "when": [{"path": "input.email", "op": "exists"}],
        }
    ],
}

CONDITIONAL_AI_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "ai",
            "name": "Classify lead",
            "prompt": "Classify the lead.",
            "when": [{"path": "input.email", "op": "exists"}],
        }
    ],
}

BRANCHING_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {"type": "ai", "name": "Classify lead", "prompt": "Classify the lead."},
        {
            "type": "slack",
            "name": "Notify hot",
            "webhook_url": SLACK_HOOK,
            "message_template": "hot lead",
            "when": [{"path": "steps.Classify lead.output.category", "op": "eq", "value": "hot"}],
        },
        {
            "type": "slack",
            "name": "Notify cold",
            "webhook_url": SLACK_HOOK,
            "message_template": "cold lead",
            "when": [
                {
                    "path": "steps.Classify lead.output.category",
                    "op": "in",
                    "value": ["cold", "warm"],
                }
            ],
        },
    ],
}


class CountingFakeAIProvider(FakeAIProvider):
    """Fake provider that records how many times it was actually called."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.calls = 0

    def run(self, request):
        self.calls += 1
        return super().run(request)


def make_run(definition, input_data=None):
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
        input_data={"email": "lead@example.com"} if input_data is None else input_data,
    )


def _fake_client(status_code=200, body="ok"):
    return FakeHttpClient(OutboundResponse(status_code=status_code, body=body))


def test_step_with_a_false_condition_is_skipped_without_delivering():
    run = make_run(CONDITIONAL_HTTP_DEFINITION, input_data={"name": "Ada"})
    fake = _fake_client()

    step = process_one_step(client=fake)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SKIPPED
    assert step.attempts == 0  # a skip is not an execution attempt
    assert step.output == {"skipped": "condition not met"}
    assert fake.requests == []
    assert run.status == WorkflowRun.Status.PARTIAL


def test_step_with_a_true_condition_executes_normally():
    run = make_run(CONDITIONAL_HTTP_DEFINITION)
    fake = _fake_client()

    step = process_one_step(client=fake)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    assert step.attempts == 1
    assert len(fake.requests) == 1
    assert run.status == WorkflowRun.Status.SUCCEEDED


def test_skipped_ai_step_never_calls_the_provider_or_records_usage():
    run = make_run(CONDITIONAL_AI_DEFINITION, input_data={"name": "Ada"})
    provider = CountingFakeAIProvider()

    step = process_one_step(provider=provider)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SKIPPED
    assert provider.calls == 0
    assert AIUsageRecord.objects.count() == 0
    assert run.status == WorkflowRun.Status.PARTIAL


def test_branching_on_ai_output_runs_only_the_matching_action():
    run = make_run(BRANCHING_DEFINITION)
    provider = FakeAIProvider(output={"category": "cold"})
    fake = _fake_client()

    for _ in range(3):
        process_one_step(provider=provider, client=fake)

    run.refresh_from_db()
    steps = list(run.steps.order_by("step_index"))
    assert [step.status for step in steps] == [
        StepRun.Status.SUCCEEDED,
        StepRun.Status.SKIPPED,
        StepRun.Status.SUCCEEDED,
    ]
    assert run.status == WorkflowRun.Status.PARTIAL
    assert len(fake.requests) == 1
    assert "cold lead" in fake.requests[0].body
    # The AI step really ran, so its usage is still recorded for the quotas.
    assert AIUsageRecord.objects.count() == 1


def test_run_ends_partial_when_every_step_is_skipped():
    definition = {
        "schema_version": 1,
        "steps": [
            {
                "type": "http",
                "name": "Send",
                "url": "https://example.test/leads",
                "body_template": "{}",
                "when": [{"path": "input.never", "op": "exists"}],
            }
        ],
    }
    run = make_run(definition, input_data={})

    step = process_one_step(client=_fake_client())

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SKIPPED
    assert run.status == WorkflowRun.Status.PARTIAL
    assert run.error == ""


def test_condition_referencing_a_skipped_step_skips_downstream():
    definition = {
        "schema_version": 1,
        "steps": [
            {
                "type": "http",
                "name": "Gate",
                "url": "https://example.test/gate",
                "body_template": "{}",
                "when": [{"path": "input.trigger", "op": "exists"}],
            },
            {
                "type": "http",
                "name": "Follow up",
                "url": "https://example.test/follow",
                "body_template": "{}",
                "when": [{"path": "steps.Gate.output.status_code", "op": "eq", "value": 200}],
            },
        ],
    }
    run = make_run(definition, input_data={})
    fake = _fake_client()

    process_one_step(client=fake)
    process_one_step(client=fake)

    run.refresh_from_db()
    steps = list(run.steps.order_by("step_index"))
    assert [step.status for step in steps] == [
        StepRun.Status.SKIPPED,
        StepRun.Status.SKIPPED,
    ]
    assert fake.requests == []
    assert run.status == WorkflowRun.Status.PARTIAL


def test_lease_lost_discards_the_skip():
    make_run(CONDITIONAL_HTTP_DEFINITION, input_data={"name": "Ada"})
    step = claim_step()
    # Another worker took over the lease while this one was evaluating.
    StepRun.objects.filter(pk=step.pk).update(lease_id=uuid4(), worker_id="other")

    execute_step(step, client=_fake_client())

    step.refresh_from_db()
    assert step.status == StepRun.Status.RUNNING
    assert step.attempts == 1  # the discarded skip did not consume an attempt


def test_evaluation_failure_retries_the_step_instead_of_skipping(monkeypatch):
    make_run(CONDITIONAL_HTTP_DEFINITION, input_data={"name": "Ada"})
    step = claim_step()

    def boom(*args, **kwargs):
        raise RuntimeError("condition exploded")

    monkeypatch.setattr("apps.executions.services.evaluate_conditions", boom)
    execute_step(step, client=_fake_client())

    step.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert "condition exploded" in step.error
    assert step.attempts == 1


def test_expired_lease_re_evaluates_the_condition_after_recovery():
    make_run(CONDITIONAL_HTTP_DEFINITION, input_data={"name": "Ada"})
    claim_step()  # the worker dies before executing

    StepRun.objects.filter(status=StepRun.Status.RUNNING).update(
        leased_until=timezone.now() - timedelta(seconds=5)
    )
    recover_expired_steps()
    StepRun.objects.update(next_attempt_at=None)

    fake = _fake_client()
    step = process_one_step(client=fake)

    step.refresh_from_db()
    assert step.status == StepRun.Status.SKIPPED
    assert step.attempts == 1  # the recovered claim is reused by the skip
    assert fake.requests == []  # nothing was delivered


def test_retry_run_requeues_failures_but_keeps_skipped_steps():
    definition = {
        "schema_version": 1,
        "steps": [
            {
                "type": "http",
                "name": "Gate",
                "url": "https://example.test/gate",
                "body_template": "{}",
                "when": [{"path": "input.trigger", "op": "exists"}],
            },
            {
                "type": "http",
                "name": "Send",
                "url": "https://example.test/leads",
                "body_template": "{}",
            },
        ],
    }
    run = make_run(definition, input_data={})
    failing = _fake_client(status_code=500, body="down")

    process_one_step(client=failing)  # Gate: condition false -> skipped
    for _ in range(3):  # Send: delivery fails until attempts are exhausted
        StepRun.objects.filter(status=StepRun.Status.PENDING).update(next_attempt_at=None)
        process_one_step(client=failing)

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.FAILED

    retry_run(organization=run.organization, run_id=run.pk)

    run.refresh_from_db()
    gate = run.steps.get(step_name="Gate")
    send = run.steps.get(step_name="Send")
    assert gate.status == StepRun.Status.SKIPPED
    assert send.status == StepRun.Status.PENDING
    assert send.attempts == 0
    assert run.status == WorkflowRun.Status.RUNNING
    assert run.retries == 1
