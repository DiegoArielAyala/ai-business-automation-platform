import json
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import AIProviderError, FakeAIProvider
from apps.executions.delivery import FakeHttpClient, OutboundResponse
from apps.executions.models import StepRun, WorkflowRun
from apps.executions.services import claim_step, execute_step, process_one_step, start_run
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

AI_AND_SLACK_DEFINITION = {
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
            "message_template": "New $category lead for $email",
        },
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
            "headers": {"X-API-Key": "secret"},
            "body_template": '{"email": "$email", "category": "$category"}',
        },
    ],
}


class FailingProvider:
    name = "failing"
    model = "failing-model"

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


def test_claim_step_marks_the_earliest_step_running():
    run = make_run(definition=AI_AND_SLACK_DEFINITION)
    now = timezone.now()

    step = claim_step(now=now)

    assert step.step_index == 0
    assert step.status == StepRun.Status.RUNNING
    assert step.attempts == 1
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.RUNNING
    assert run.started_at is not None


def test_claim_step_blocks_later_steps_until_the_previous_one_succeeds():
    make_run(definition=AI_AND_SLACK_DEFINITION)

    first = claim_step()
    assert claim_step() is None

    execute_step(first)
    second = claim_step()

    assert second.step_index == 1


def test_execute_ai_step_records_output_and_completes_the_run():
    run = make_run()
    step = claim_step()
    provider = FakeAIProvider(output={"category": "hot", "score": 0.9})

    execute_step(step, provider=provider)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    assert step.output["output"] == {"category": "hot", "score": 0.9}
    assert step.output["provider"] == "fake"
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert run.output == {"category": "hot", "score": 0.9}
    assert run.finished_at is not None


def test_slack_step_posts_a_rendered_message():
    run = make_run(definition=AI_AND_SLACK_DEFINITION)
    provider = FakeAIProvider(output={"category": "hot"})
    execute_step(claim_step(), provider=provider)
    client = FakeHttpClient()

    slack_step = claim_step()
    execute_step(slack_step, client=client)

    request = client.requests[0]
    slack_step.refresh_from_db()
    run.refresh_from_db()
    assert request.method == "POST"
    assert request.url == "https://hooks.slack.com/services/T000/B000/XXXX"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.body) == {"text": "New hot lead for lead@example.com"}
    assert slack_step.status == StepRun.Status.SUCCEEDED
    assert slack_step.output["status_code"] == 200
    assert run.status == WorkflowRun.Status.SUCCEEDED


def test_http_step_sends_a_rendered_body_and_headers():
    run = make_run(definition=AI_AND_HTTP_DEFINITION)
    provider = FakeAIProvider(output={"category": "hot"})
    execute_step(claim_step(), provider=provider)
    client = FakeHttpClient()

    http_step = claim_step()
    execute_step(http_step, client=client)

    request = client.requests[0]
    http_step.refresh_from_db()
    run.refresh_from_db()
    assert request.method == "POST"
    assert request.url == "https://example.test/leads"
    assert request.headers["X-API-Key"] == "secret"
    assert request.headers["Idempotency-Key"] == f"step-run-{http_step.pk}"
    assert json.loads(request.body) == {
        "email": "lead@example.com",
        "category": "hot",
    }
    assert http_step.status == StepRun.Status.SUCCEEDED
    assert http_step.output["status_code"] == 200
    assert run.status == WorkflowRun.Status.SUCCEEDED


def test_http_step_defaults_to_a_json_envelope():
    definition = {
        "schema_version": 1,
        "steps": [
            AI_ONLY_DEFINITION["steps"][0],
            {
                "type": "http",
                "name": "Send to CRM",
                "url": "https://example.test/leads",
                "method": "POST",
            },
        ],
    }
    run = make_run(definition=definition)
    execute_step(claim_step(), provider=FakeAIProvider(output={"category": "hot"}))
    client = FakeHttpClient()

    execute_step(claim_step(), client=client)

    request = client.requests[0]
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.body) == {
        "run_id": run.pk,
        "input": {"email": "lead@example.com"},
        "output": {"category": "hot"},
    }


def test_http_delivery_failure_is_retried():
    run = make_run(definition=AI_AND_HTTP_DEFINITION)
    provider = FakeAIProvider(output={"category": "hot"})
    execute_step(claim_step(), provider=provider)
    client = FakeHttpClient(OutboundResponse(status_code=500, body="delivery failed"))
    start = timezone.now()

    http_step = claim_step(now=start)
    execute_step(http_step, client=client, now=start)

    http_step.refresh_from_db()
    run.refresh_from_db()
    assert http_step.status == StepRun.Status.PENDING
    assert http_step.attempts == 1
    assert http_step.next_attempt_at == start + timedelta(seconds=2)
    assert "HTTP 500" in http_step.error
    assert run.status == WorkflowRun.Status.RUNNING


def test_failed_step_is_retried_with_backoff():
    run = make_run()
    start = timezone.now()

    step = claim_step(now=start)
    execute_step(step, provider=FailingProvider(), now=start)

    step.refresh_from_db()
    run.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert step.attempts == 1
    assert step.next_attempt_at == start + timedelta(seconds=2)
    assert run.status == WorkflowRun.Status.RUNNING
    assert claim_step(now=start + timedelta(seconds=1)) is None


def test_failed_step_fails_after_the_maximum_attempts():
    run = make_run()
    start = timezone.now()

    first_attempt = claim_step(now=start)
    execute_step(first_attempt, provider=FailingProvider(), now=start)

    second_attempt = claim_step(now=start + timedelta(seconds=3))
    execute_step(second_attempt, provider=FailingProvider(), now=start + timedelta(seconds=3))

    third_attempt = claim_step(now=start + timedelta(seconds=10))
    execute_step(third_attempt, provider=FailingProvider(), now=start + timedelta(seconds=10))

    third_attempt.refresh_from_db()
    run.refresh_from_db()
    assert third_attempt.attempts == 3
    assert third_attempt.status == StepRun.Status.FAILED
    assert run.status == WorkflowRun.Status.FAILED
    assert run.error == "One or more steps failed."


def test_process_one_step_returns_none_when_there_is_no_work():
    assert process_one_step() is None


def test_worker_command_processes_one_step():
    run = make_run()

    call_command("run_worker", "--once")

    step = run.steps.get()
    run.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    assert run.status == WorkflowRun.Status.SUCCEEDED
