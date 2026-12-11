import pytest
from django.urls import reverse

from apps.accounts.tests.factories import OrganizationFactory
from apps.executions.models import WorkflowRun
from apps.executions.services import WEBHOOK_RUNS_PER_MINUTE
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def _make_workflow(*, active=True, token="secret-token-123"):
    workflow = WorkflowFactory(is_active=active, webhook_token=token)
    create_workflow_version(
        organization=workflow.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    return workflow


def _post_webhook(
    client, workflow_id, payload='{"email": "lead@example.com"}', token="secret-token-123"
):
    return client.post(
        reverse("workflows:webhook", args=[workflow_id]),
        data=payload,
        content_type="application/json",
        HTTP_X_WEBHOOK_TOKEN=token,
    )


def test_webhook_creates_run_for_valid_request(client):
    workflow = _make_workflow()

    response = _post_webhook(client, workflow.id)

    assert response.status_code == 202
    run = WorkflowRun.objects.get(workflow=workflow)
    assert run.trigger == WorkflowRun.Trigger.WEBHOOK
    assert run.created_by is None
    assert run.input == {"email": "lead@example.com"}
    assert response.json()["run_id"] == run.id


def test_webhook_rejects_missing_or_invalid_token(client):
    workflow = _make_workflow()

    missing = client.post(
        reverse("workflows:webhook", args=[workflow.id]),
        data='{"email": "lead@example.com"}',
        content_type="application/json",
    )
    invalid = _post_webhook(client, workflow.id, token="wrong")

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert WorkflowRun.objects.count() == 0


def test_webhook_rejects_token_for_other_workflow(client):
    workflow = _make_workflow(token="token-a")
    other = _make_workflow(token="token-b")

    response = _post_webhook(client, workflow.id, token="token-b")

    assert response.status_code == 401
    assert WorkflowRun.objects.count() == 0
    assert other.runs.count() == 0


def test_webhook_returns_404_for_unknown_or_inactive_workflow(client):
    unknown = _post_webhook(client, 999999)
    inactive = _make_workflow(active=False)
    inactive_response = _post_webhook(client, inactive.id)

    assert unknown.status_code == 404
    assert inactive_response.status_code == 404
    assert WorkflowRun.objects.count() == 0


def test_webhook_rejects_invalid_payload_shapes(client):
    workflow = _make_workflow()
    bad_payloads = ["{", "[]", '"text"', "1", "true", "null"]

    for payload in bad_payloads:
        response = _post_webhook(client, workflow.id, payload=payload)
        assert response.status_code == 400
        assert WorkflowRun.objects.count() == 0


def test_webhook_rejects_oversized_payload(client):
    workflow = _make_workflow()
    payload = '{"data": "%s"}' % ("x" * 12000)

    response = _post_webhook(client, workflow.id, payload=payload)

    assert response.status_code == 400
    assert WorkflowRun.objects.count() == 0


def test_webhook_enforces_rate_limit_per_workflow(client):
    workflow = _make_workflow()
    other = _make_workflow(token="other-token")

    for _ in range(WEBHOOK_RUNS_PER_MINUTE):
        ok = _post_webhook(client, workflow.id)
        assert ok.status_code == 202

    limited = _post_webhook(client, workflow.id)
    other_response = _post_webhook(client, other.id, token="other-token")

    assert limited.status_code == 429
    assert other_response.status_code == 202
    assert WorkflowRun.objects.filter(workflow=workflow).count() == WEBHOOK_RUNS_PER_MINUTE


def test_webhook_rejects_non_post_methods(client):
    workflow = _make_workflow()

    response = client.get(
        reverse("workflows:webhook", args=[workflow.id]),
        HTTP_X_WEBHOOK_TOKEN="secret-token-123",
    )

    assert response.status_code == 405
    assert WorkflowRun.objects.count() == 0


def test_webhook_does_not_expose_cross_org_data(client):
    org = OrganizationFactory()
    workflow = _make_workflow(token="token-a")
    foreign = WorkflowFactory(organization=org, is_active=True)
    create_workflow_version(
        organization=org, workflow_id=foreign.id, definition=sample_definition()
    )

    response = _post_webhook(client, foreign.id, token=foreign.webhook_token)
    wrong_token = _post_webhook(client, workflow.id, token="token-b")

    assert response.status_code == 202
    assert wrong_token.status_code == 401
    assert WorkflowRun.objects.get(pk=response.json()["run_id"]).organization == org
