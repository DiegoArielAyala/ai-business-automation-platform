"""End-to-end: API key → run → worker → status readable back through the API.

Same acceptance flow as the webhook/manual E2E, but the trigger is the public
API, so it also proves the API-triggered run consumes the real execution path
(worker, AI quota, delivery) rather than a shortcut.
"""

import pytest
from django.core.management import call_command

from apps.accounts.tests.factories import OrganizationFactory
from apps.api.models import APIKey
from apps.executions.delivery import FakeHttpClient, OutboundResponse
from apps.executions.models import StepRun, WorkflowRun
from apps.workflows.tests.factories import WorkflowFactory, WorkflowVersionFactory

pytestmark = pytest.mark.django_db

TERMINAL = {
    WorkflowRun.Status.SUCCEEDED,
    WorkflowRun.Status.PARTIAL,
    WorkflowRun.Status.FAILED,
}


def _workflow(organization):
    definition = {
        "schema_version": 1,
        "steps": [
            {"type": "ai", "name": "Classify lead", "prompt": "Classify the lead."},
            {
                "type": "http",
                "name": "Send to CRM",
                "url": "https://example.test/leads",
                "method": "POST",
                "body_template": '{"email": "$email", "category": "$category"}',
            },
        ],
    }
    workflow = WorkflowFactory(organization=organization, name="Lead triage")
    WorkflowVersionFactory(workflow=workflow, definition=definition)
    return workflow


def _run_worker_until_terminal(run, monkeypatch, max_calls=10):
    fake = FakeHttpClient(OutboundResponse(status_code=200, body='{"ok": true}'))
    monkeypatch.setattr("apps.executions.services.get_http_client", lambda: fake)
    for _ in range(max_calls):
        run.refresh_from_db()
        if run.status in TERMINAL:
            return fake
        call_command("run_worker", "--once")
    raise AssertionError(f"Run {run.pk} did not finish: {run.status}")


def test_e2e_api_run_with_a_retrieve_step_reads_documents(client, monkeypatch):
    """A retrieve step through the public API: search, then AI with context."""
    from apps.documents.models import DocumentChunk
    from apps.documents.tests.factories import DocumentFactory

    organization = OrganizationFactory()
    _, plaintext = APIKey.create_key(organization=organization, name="CRM")
    document = DocumentFactory(organization=organization, name="faq.md")
    DocumentChunk.objects.create(
        organization=organization,
        document=document,
        chunk_index=0,
        content="The lead@example.com asked about refunds.",
    )
    definition = {
        "schema_version": 1,
        "steps": [
            {
                "type": "retrieve",
                "name": "Search documents",
                "query_template": "$email",
                "top_k": 3,
            },
            {"type": "ai", "name": "Classify lead", "prompt": "Classify the lead."},
        ],
    }
    workflow = WorkflowFactory(organization=organization, name="Document triage")
    WorkflowVersionFactory(workflow=workflow, definition=definition)
    headers = {"HTTP_AUTHORIZATION": f"Bearer {plaintext}"}

    created = client.post(
        f"/api/v1/workflows/{workflow.id}/runs/",
        data='{"email": "lead@example.com"}',
        content_type="application/json",
        **headers,
    )
    assert created.status_code == 202
    run = WorkflowRun.objects.get(pk=created.json()["run_id"])

    _run_worker_until_terminal(run, monkeypatch)

    detail = client.get(f"/api/v1/runs/{run.id}/", **headers)
    body = detail.json()
    assert detail.status_code == 200
    assert body["status"] == WorkflowRun.Status.SUCCEEDED
    retrieve_output = body["steps"][0]["output"]
    assert retrieve_output["count"] == 1
    assert retrieve_output["chunks"][0]["document"] == "faq.md"


def test_e2e_api_run_executes_and_is_readable_back(client, monkeypatch):
    organization = OrganizationFactory()
    _, plaintext = APIKey.create_key(organization=organization, name="CRM")
    workflow = _workflow(organization)
    headers = {"HTTP_AUTHORIZATION": f"Bearer {plaintext}"}

    # 1. Start a run through the public API.
    created = client.post(
        f"/api/v1/workflows/{workflow.id}/runs/",
        data='{"email": "lead@example.com"}',
        content_type="application/json",
        **headers,
    )
    assert created.status_code == 202
    run = WorkflowRun.objects.get(pk=created.json()["run_id"])
    assert run.trigger == WorkflowRun.Trigger.API

    # 2. The worker executes it with the real (faked) AI and delivery path.
    fake = _run_worker_until_terminal(run, monkeypatch)
    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert [step.status for step in run.steps.all()] == [
        StepRun.Status.SUCCEEDED,
        StepRun.Status.SUCCEEDED,
    ]
    assert len(fake.requests) == 1

    # 3. Read the result back through the same API key.
    detail = client.get(f"/api/v1/runs/{run.id}/", **headers)
    body = detail.json()
    assert detail.status_code == 200
    assert body["status"] == WorkflowRun.Status.SUCCEEDED
    assert body["trigger"] == "api"
    assert [step["status"] for step in body["steps"]] == ["succeeded", "succeeded"]
    assert body["output"]["category"]
