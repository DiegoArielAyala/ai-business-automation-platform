import pytest
from django.utils import timezone

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import FakeAIProvider
from apps.executions.models import AIUsageRecord, StepRun
from apps.executions.services import claim_step, execute_step, start_run
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


class CountingProvider(FakeAIProvider):
    def __init__(self):
        super().__init__(output={"category": "hot", "summary": "ok"})
        self.calls = 0

    def run(self, request):
        self.calls += 1
        return super().run(request)


def _make_ai_run(org=None):
    org = org or OrganizationFactory()
    workflow = WorkflowFactory(organization=org)
    create_workflow_version(
        organization=org, workflow_id=workflow.id, definition=sample_definition()
    )
    return start_run(organization=org, workflow_id=workflow.id, input_data={"email": "a@b.com"})


def _claim_one_step(run):
    """Claim one eligible step and assert it belongs to ``run``."""
    step = claim_step()
    assert step is not None, "Expected an eligible step."
    assert step.run_id == run.id, "Claimed a step from a different run."
    return step


def test_ai_step_records_usage_on_success(settings):
    settings.AI_ORG_DAILY_TOKEN_LIMIT = 100000
    settings.AI_GLOBAL_DAILY_TOKEN_LIMIT = 100000
    run = _make_ai_run()
    step = _claim_one_step(run)
    provider = CountingProvider()

    execute_step(step, provider=provider, now=timezone.now())

    step.refresh_from_db()
    assert step.status == StepRun.Status.SUCCEEDED
    record = AIUsageRecord.objects.get(step_run=step)
    assert record.organization_id == run.organization_id
    assert record.provider == "fake"
    assert record.total_tokens > 0
    assert record.status == AIUsageRecord.Status.SUCCEEDED
    assert provider.calls == 1


def test_ai_step_rejects_input_over_limit(settings):
    settings.AI_MAX_INPUT_CHARS = 10
    run = _make_ai_run()
    step = _claim_one_step(run)
    provider = CountingProvider()

    execute_step(step, provider=provider, now=timezone.now())

    step.refresh_from_db()
    assert provider.calls == 0
    record = AIUsageRecord.objects.get(step_run=step)
    assert record.status == AIUsageRecord.Status.BLOCKED
    assert record.total_tokens == 0


def test_ai_step_enforces_org_daily_token_quota(settings):
    settings.AI_ORG_DAILY_TOKEN_LIMIT = 1
    settings.AI_GLOBAL_DAILY_TOKEN_LIMIT = 100000
    run = _make_ai_run()
    step = _claim_one_step(run)
    provider = CountingProvider()

    execute_step(step, provider=provider, now=timezone.now())

    assert provider.calls == 0
    assert AIUsageRecord.objects.get(step_run=step).status == AIUsageRecord.Status.BLOCKED


def test_ai_step_enforces_global_daily_token_quota(settings):
    settings.AI_ORG_DAILY_TOKEN_LIMIT = 100000
    settings.AI_GLOBAL_DAILY_TOKEN_LIMIT = 1
    run = _make_ai_run()
    step = _claim_one_step(run)
    provider = CountingProvider()

    execute_step(step, provider=provider, now=timezone.now())

    assert provider.calls == 0
    assert AIUsageRecord.objects.get(step_run=step).status == AIUsageRecord.Status.BLOCKED


def test_ai_step_enforces_org_concurrency_limit(settings):
    settings.AI_ORG_CONCURRENCY_LIMIT = 1
    settings.AI_ORG_DAILY_TOKEN_LIMIT = 100000
    settings.AI_GLOBAL_DAILY_TOKEN_LIMIT = 100000
    org = OrganizationFactory()
    run1 = _make_ai_run(org=org)
    run2 = _make_ai_run(org=org)
    _claim_one_step(run1)  # stays RUNNING: another AI step in flight
    step2 = _claim_one_step(run2)

    provider = CountingProvider()
    execute_step(step2, provider=provider, now=timezone.now())

    assert provider.calls == 0
    assert AIUsageRecord.objects.get(step_run=step2).status == AIUsageRecord.Status.BLOCKED


def test_ai_step_enforces_org_daily_run_quota(settings):
    settings.AI_ORG_DAILY_RUN_LIMIT = 1
    settings.AI_ORG_DAILY_TOKEN_LIMIT = 100000
    settings.AI_GLOBAL_DAILY_TOKEN_LIMIT = 100000
    org = OrganizationFactory()
    first = _make_ai_run(org=org)
    step1 = _claim_one_step(first)
    execute_step(step1, provider=CountingProvider(), now=timezone.now())

    second = _make_ai_run(org=org)
    step2 = _claim_one_step(second)
    execute_step(step2, provider=CountingProvider(), now=timezone.now())

    assert AIUsageRecord.objects.get(step_run=step2).status == AIUsageRecord.Status.BLOCKED
