"""Timeout guardrail for AI provider calls."""

import time

import pytest
from pydantic import ValidationError

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import AIRequest, AIResponse
from apps.executions.models import AIUsageRecord, StepRun
from apps.executions.services import claim_step, execute_step, start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory

pytestmark = pytest.mark.django_db

AI_ONLY_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {"type": "ai", "name": "Classify lead", "prompt": "Classify the lead."},
    ],
}


class SlowProvider:
    name = "slow"
    model = "slow-model"

    def run(self, request):
        time.sleep(0.5)
        return AIResponse(
            output={"category": "hot"},
            raw_text='{"category": "hot"}',
            provider=self.name,
            model=self.model,
            input_tokens=1,
            output_tokens=1,
        )


def make_run():
    organization = OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=AI_ONLY_DEFINITION,
    )
    return start_run(
        organization=organization,
        workflow_id=workflow.id,
        input_data={"email": "lead@example.com"},
    )


def test_ai_request_rejects_non_positive_or_absurd_timeouts():
    with pytest.raises(ValidationError):
        AIRequest(prompt="Classify.", timeout_seconds=0)
    with pytest.raises(ValidationError):
        AIRequest(prompt="Classify.", timeout_seconds=9999)


def test_slow_provider_times_out_and_the_step_is_retried(settings):
    settings.AI_TIMEOUT_SECONDS = 0.1
    make_run()
    step = claim_step()

    execute_step(step, provider=SlowProvider())

    step.refresh_from_db()
    assert step.status == StepRun.Status.PENDING
    assert "timed out" in step.error.lower()
    assert step.attempts == 1

    record = AIUsageRecord.objects.get()
    assert record.status == AIUsageRecord.Status.FAILED
    assert "timed out" in record.error.lower()


def test_provider_within_the_timeout_is_unaffected(settings):
    settings.AI_TIMEOUT_SECONDS = 5
    from apps.ai.providers import FakeAIProvider

    make_run()
    step = claim_step()

    execute_step(step, provider=FakeAIProvider())

    step.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    assert AIUsageRecord.objects.get().status == AIUsageRecord.Status.SUCCEEDED
