"""Stored errors and logs stay bounded and free of secrets."""

import logging

import pytest
from django.test import override_settings

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import AIProviderError, AIResponse
from apps.executions.delivery import FakeHttpClient, OutboundResponse
from apps.executions.models import AIUsageRecord, StepRun
from apps.executions.services import claim_step, execute_step, start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory

pytestmark = pytest.mark.django_db

# Mirrors apps.executions.services.MAX_STEP_ERROR_CHARS.
MAX_ERROR_CHARS = 2000

AI_ONLY_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {"type": "ai", "name": "Classify lead", "prompt": "Classify the lead."},
    ],
}

SLACK_ONLY_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "slack",
            "name": "Notify sales",
            "webhook_url": "https://hooks.slack.com/services/T000/B000/SECRET",
            "message_template": "New lead",
        },
    ],
}

HTTP_ONLY_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {"type": "http", "name": "Send", "url": "https://example.test/leads", "method": "POST"},
    ],
}


class HugeErrorProvider:
    name = "huge"
    model = "huge-model"

    def run(self, request):
        raise AIProviderError("boom " + "x" * 50000)


class BigOutputProvider:
    name = "big"
    model = "big-model"

    def run(self, request):
        return AIResponse(
            output={"blob": "x" * 500},
            raw_text="x" * 500,
            provider=self.name,
            model=self.model,
            input_tokens=1,
            output_tokens=1,
        )


def make_run(definition):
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


def test_step_error_is_truncated_to_a_maximum_size():
    make_run(AI_ONLY_DEFINITION)
    step = claim_step()

    execute_step(step, provider=HugeErrorProvider())

    step.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert step.error.startswith("boom")
    assert len(step.error) <= MAX_ERROR_CHARS


def test_delivery_error_does_not_expose_the_webhook_secret():
    make_run(SLACK_ONLY_DEFINITION)
    step = claim_step()

    execute_step(step, client=FakeHttpClient(OutboundResponse(status_code=500, body="nope")))

    step.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert "SECRET" not in step.error
    assert "hooks.slack.com" in step.error


def test_logs_do_not_contain_url_secrets(caplog):
    make_run(SLACK_ONLY_DEFINITION)
    step = claim_step()

    with caplog.at_level(logging.WARNING):
        execute_step(step, client=FakeHttpClient(OutboundResponse(status_code=500, body="nope")))

    assert "SECRET" not in caplog.text
    assert "hooks.slack.com" in caplog.text


def test_http_response_body_is_truncated_before_storage():
    make_run(HTTP_ONLY_DEFINITION)
    step = claim_step()

    execute_step(step, client=FakeHttpClient(OutboundResponse(status_code=200, body="y" * 10000)))

    step.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    assert len(step.output["response_body"]) <= 2000


def test_oversized_ai_output_is_rejected_before_storage():
    make_run(AI_ONLY_DEFINITION)
    step = claim_step()

    with override_settings(AI_MAX_OUTPUT_CHARS=100):
        execute_step(step, provider=BigOutputProvider())

    step.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert step.output == {}
    assert "AI output exceeds" in step.error


def test_ai_usage_error_is_truncated():
    make_run(AI_ONLY_DEFINITION)
    step = claim_step()

    execute_step(step, provider=HugeErrorProvider())

    record = AIUsageRecord.objects.get()
    assert record.status == AIUsageRecord.Status.FAILED
    assert len(record.error) <= 500
