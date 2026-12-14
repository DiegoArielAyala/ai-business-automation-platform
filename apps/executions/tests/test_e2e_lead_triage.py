"""End-to-end lead triage flow with fake AI and fake delivery (no network).

Covers the phase 4 acceptance flow: webhook/manual trigger → run → AI →
HTTP delivery → visible history, plus the controlled failure cases.
"""

import json
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.factories import MembershipFactory
from apps.executions.delivery import FakeHttpClient, OutboundResponse
from apps.executions.models import StepRun, WorkflowRun
from apps.workflows.models import Workflow

pytestmark = pytest.mark.django_db

TERMINAL_STATUSES = {
    WorkflowRun.Status.SUCCEEDED,
    WorkflowRun.Status.PARTIAL,
    WorkflowRun.Status.FAILED,
}


def _create_workflow_via_ui(client, membership):
    client.force_login(membership.user)
    response = client.post(
        reverse("workflows:create"),
        {
            "name": "Lead triage",
            "description": "Classify inbound leads.",
            "ai_prompt": "Classify the lead as hot, warm or cold.",
            "action_type": "http",
            "http_url": "https://example.test/leads",
            "http_method": "POST",
            "http_body_template": '{"email": "$email", "category": "$category"}',
            "slack_webhook_url": "",
            "slack_message_template": "",
        },
    )
    assert response.status_code == 302, response.content.decode()
    return Workflow.objects.get(name="Lead triage")


def _post_webhook(client, workflow, payload):
    return client.post(
        reverse("workflows:webhook", args=[workflow.id]),
        data=payload,
        content_type="application/json",
        HTTP_X_WEBHOOK_TOKEN=workflow.webhook_token,
    )


def _run_worker_until_terminal(run, fake_client, monkeypatch, max_calls=10):
    """Drive the real worker command until the run reaches a final state."""
    monkeypatch.setattr("apps.executions.services.get_http_client", lambda: fake_client)
    for _ in range(max_calls):
        run.refresh_from_db()
        if run.status in TERMINAL_STATUSES:
            return
        call_command("run_worker", "--once")
    raise AssertionError(f"Run {run.pk} did not finish: {run.status}")


def test_e2e_webhook_runs_ai_then_delivers_then_shows_history(client, monkeypatch):
    membership = MembershipFactory()
    workflow = _create_workflow_via_ui(client, membership)

    response = _post_webhook(client, workflow, '{"email": "lead@example.com", "name": "Ada"}')
    assert response.status_code == 202
    run = WorkflowRun.objects.get(pk=response.json()["run_id"])
    assert run.trigger == WorkflowRun.Trigger.WEBHOOK
    assert run.input == {"email": "lead@example.com", "name": "Ada"}

    fake = FakeHttpClient(OutboundResponse(status_code=200, body='{"ok": true}'))
    _run_worker_until_terminal(run, fake, monkeypatch)

    # States, structured AI output, and the delivered payload.
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED
    steps = list(run.steps.order_by("step_index"))
    assert [step.status for step in steps] == [
        StepRun.Status.SUCCEEDED,
        StepRun.Status.SUCCEEDED,
    ]
    ai_output = steps[0].output["output"]
    assert isinstance(ai_output, dict)
    assert "category" in ai_output
    assert run.output == ai_output

    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert request.url == "https://example.test/leads"
    body = json.loads(request.body)
    assert body["email"] == "lead@example.com"
    assert body["category"] == ai_output["category"]
    assert request.headers["Idempotency-Key"] == f"step-run-{steps[1].pk}"

    # History is visible to the owning organization...
    detail = client.get(reverse("executions:detail", args=[run.pk]))
    content = detail.content.decode()
    assert detail.status_code == 200
    assert "succeeded" in content
    assert "lead@example.com" in content
    assert "category" in content

    # ...and invisible to another organization.
    other = MembershipFactory()
    client.force_login(other.user)
    assert client.get(reverse("executions:detail", args=[run.pk])).status_code == 404


def test_e2e_transient_delivery_failure_is_retried_and_recovers(client, monkeypatch):
    membership = MembershipFactory()
    workflow = _create_workflow_via_ui(client, membership)
    _post_webhook(client, workflow, '{"email": "lead@example.com"}')
    run = WorkflowRun.objects.get(workflow=workflow)

    fake = FakeHttpClient(OutboundResponse(status_code=500, body="temporarily down"))
    monkeypatch.setattr("apps.executions.services.get_http_client", lambda: fake)

    # First call executes the AI step, second call attempts delivery and fails.
    call_command("run_worker", "--once")
    call_command("run_worker", "--once")

    http_step = run.steps.get(step_index=1)
    assert http_step.status == StepRun.Status.PENDING
    assert http_step.attempts == 1
    assert "HTTP 500" in http_step.error
    assert "https://example.test" in http_step.error

    # The backoff window passes, the endpoint recovers, the retry succeeds.
    StepRun.objects.filter(pk=http_step.pk).update(
        next_attempt_at=timezone.now() - timedelta(seconds=1)
    )
    fake.response = OutboundResponse(status_code=200, body="ok")
    call_command("run_worker", "--once")

    run.refresh_from_db()
    http_step.refresh_from_db()
    assert http_step.status == StepRun.Status.SUCCEEDED
    assert http_step.attempts == 2
    assert run.status == WorkflowRun.Status.SUCCEEDED


def test_e2e_conditional_action_is_skipped_when_the_condition_does_not_hold(client, monkeypatch):
    membership = MembershipFactory()
    client.force_login(membership.user)
    response = client.post(
        reverse("workflows:create"),
        {
            "name": "Conditional triage",
            "description": "",
            "ai_prompt": "Classify the lead as hot, warm or cold.",
            "action_type": "http",
            "http_url": "https://example.test/leads",
            "http_method": "POST",
            "http_body_template": "{}",
            "slack_webhook_url": "",
            "slack_message_template": "",
            # The fake provider answers category "unknown", so this never holds.
            "action_condition_path": "steps.Classify lead.output.category",
            "action_condition_op": "eq",
            "action_condition_value": "hot",
        },
    )
    assert response.status_code == 302, response.content.decode()
    workflow = Workflow.objects.get(name="Conditional triage")

    response = _post_webhook(client, workflow, '{"email": "lead@example.com"}')
    assert response.status_code == 202
    run = WorkflowRun.objects.get(pk=response.json()["run_id"])

    fake = FakeHttpClient(OutboundResponse(status_code=200, body="ok"))
    _run_worker_until_terminal(run, fake, monkeypatch)

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.PARTIAL
    steps = list(run.steps.order_by("step_index"))
    assert [step.status for step in steps] == [
        StepRun.Status.SUCCEEDED,
        StepRun.Status.SKIPPED,
    ]
    assert fake.requests == []  # the condition failed, so nothing was delivered

    # The skip is visible in the run history for the owning organization.
    detail = client.get(reverse("executions:detail", args=[run.pk]))
    assert detail.status_code == 200
    assert "skipped" in detail.content.decode()


def test_e2e_oversized_webhook_payload_is_rejected_without_creating_a_run(client):
    membership = MembershipFactory()
    workflow = _create_workflow_via_ui(client, membership)

    response = _post_webhook(client, workflow, json.dumps({"data": "x" * 20000}))

    assert response.status_code == 400
    assert response.json()["error"] == "Payload too large."
    assert not WorkflowRun.objects.filter(workflow=workflow).exists()


def test_e2e_manual_run_now_completes_and_records_the_author(client, monkeypatch):
    membership = MembershipFactory()
    workflow = _create_workflow_via_ui(client, membership)

    response = client.post(
        reverse("workflows:run", args=[workflow.id]),
        {"input_json": '{"email": "manual@example.com"}'},
    )
    assert response.status_code == 302
    run = WorkflowRun.objects.get(workflow=workflow)
    assert run.trigger == WorkflowRun.Trigger.MANUAL
    assert run.created_by == membership.user

    fake = FakeHttpClient(OutboundResponse(status_code=200, body="ok"))
    _run_worker_until_terminal(run, fake, monkeypatch)

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert len(fake.requests) == 1
