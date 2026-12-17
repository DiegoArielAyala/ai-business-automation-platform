"""Endpoint tests for the public API v1 (org scoping, payloads, shapes)."""

import json

import pytest
from django.urls import reverse

from apps.accounts.tests.factories import OrganizationFactory
from apps.api.models import APIKey
from apps.executions.models import StepRun, WorkflowRun
from apps.workflows.tests.factories import (
    WorkflowFactory,
    WorkflowVersionFactory,
    sample_definition,
)

pytestmark = pytest.mark.django_db


def make_key(organization=None):
    organization = organization or OrganizationFactory()
    key, plaintext = APIKey.create_key(organization=organization, name="CI")
    return key, plaintext


def _headers(plaintext):
    return {"HTTP_AUTHORIZATION": f"Bearer {plaintext}"}


def _workflow(organization, name="Lead triage", definition=None, active=True, versions=1):
    workflow = WorkflowFactory(organization=organization, name=name, is_active=active)
    for index in range(versions):
        WorkflowVersionFactory(
            workflow=workflow,
            version_number=index + 1,
            definition=definition or sample_definition(),
        )
    return workflow


# --- GET /api/v1/workflows/ ---------------------------------------------------


def test_list_workflows_returns_the_shape(client):
    _, plaintext = make_key()

    response = client.get(reverse("api:workflows"), **_headers(plaintext))

    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/json")
    assert response.json() == {"workflows": []}


def test_list_workflows_shows_only_the_keys_organization(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    own = _workflow(org, name="Mine", versions=2)
    _workflow(OrganizationFactory(), name="Foreign")

    response = client.get(reverse("api:workflows"), **_headers(plaintext))

    items = response.json()["workflows"]
    assert [item["name"] for item in items] == ["Mine"]
    assert items[0]["id"] == own.id
    assert items[0]["latest_version"] == 2
    assert items[0]["is_active"] is True


# --- GET /api/v1/workflows/<id>/ ----------------------------------------------


def test_workflow_detail_returns_the_latest_definition(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org, definition=sample_definition(), versions=2)

    response = client.get(reverse("api:workflow_detail", args=[workflow.id]), **_headers(plaintext))

    body = response.json()
    assert response.status_code == 200
    assert body["id"] == workflow.id
    assert body["version"]["version_number"] == 2
    assert body["version"]["definition"]["steps"][0]["type"] == "ai"
    assert body["version"]["schema_version"] == 1


def test_workflow_detail_selects_an_explicit_version(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    first = {"schema_version": 1, "steps": [{"type": "ai", "name": "One", "prompt": "p"}]}
    second = {"schema_version": 1, "steps": [{"type": "ai", "name": "Two", "prompt": "p"}]}
    workflow = WorkflowFactory(organization=org)
    WorkflowVersionFactory(workflow=workflow, version_number=1, definition=first)
    WorkflowVersionFactory(workflow=workflow, version_number=2, definition=second)

    response = client.get(
        reverse("api:workflow_detail", args=[workflow.id]) + "?version=1",
        **_headers(plaintext),
    )

    assert response.json()["version"]["definition"]["steps"][0]["name"] == "One"


@pytest.mark.parametrize("query", ["?version=99", "?version=abc", "?version="])
def test_workflow_detail_rejects_unknown_versions(client, query):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    response = client.get(
        reverse("api:workflow_detail", args=[workflow.id]) + query, **_headers(plaintext)
    )

    # An empty or malformed selector falls back to the latest version; only a
    # version that does not exist is a hard 404.
    if query == "?version=":
        assert response.status_code == 200
    else:
        assert response.status_code == 404
        assert response.json()["error"]


def test_workflow_detail_is_scoped_to_the_key(client):
    _, plaintext = make_key()
    foreign = _workflow(OrganizationFactory(), name="Foreign")

    response = client.get(reverse("api:workflow_detail", args=[foreign.id]), **_headers(plaintext))

    assert response.status_code == 404
    assert response.json()["error"]


def test_workflow_detail_unknown_id_is_json_404(client):
    _, plaintext = make_key()

    response = client.get(reverse("api:workflow_detail", args=[999999]), **_headers(plaintext))

    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")


# --- POST /api/v1/workflows/<id>/runs/ ----------------------------------------


def _post_run(client, plaintext, workflow_id, data=None, raw=None):
    body = raw if raw is not None else json.dumps(data if data is not None else {})
    return client.post(
        reverse("api:run_create", args=[workflow_id]),
        data=body,
        content_type="application/json",
        **_headers(plaintext),
    )


def test_create_run_returns_202_with_the_api_trigger(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    response = _post_run(client, plaintext, workflow.id, {"email": "a@b.co"})

    assert response.status_code == 202
    body = response.json()
    assert body["trigger"] == "api"
    assert body["status"] == WorkflowRun.Status.PENDING

    run = WorkflowRun.objects.get(pk=body["run_id"])
    assert run.organization_id == org.id
    assert run.workflow_id == workflow.id
    assert run.trigger == WorkflowRun.Trigger.API
    assert run.input == {"email": "a@b.co"}
    # The run is pinned to a version and gets one step row per definition step.
    assert run.workflow_version_id == workflow.versions.first().id
    assert StepRun.objects.filter(run=run).count() == 1


def test_create_run_accepts_an_empty_body(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    response = _post_run(client, plaintext, workflow.id, raw="")

    assert response.status_code == 202
    assert WorkflowRun.objects.get().input == {}


@pytest.mark.parametrize("raw", ["[]", '"text"', "12", "{invalid", '{"a":'])
def test_create_run_rejects_malformed_input(client, raw):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    response = _post_run(client, plaintext, workflow.id, raw=raw)

    assert response.status_code == 400
    assert response.json()["error"]
    assert not WorkflowRun.objects.exists()


def test_create_run_rejects_oversized_input(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)
    oversized = json.dumps({"blob": "x" * (11 * 1024)})

    response = _post_run(client, plaintext, workflow.id, raw=oversized)

    assert response.status_code == 400
    assert not WorkflowRun.objects.exists()


def test_create_run_rejects_an_inactive_workflow(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org, active=False)

    response = _post_run(client, plaintext, workflow.id, {"a": 1})

    assert response.status_code == 400
    assert not WorkflowRun.objects.exists()


def test_create_run_for_a_foreign_workflow_is_404(client):
    _, plaintext = make_key()
    foreign = _workflow(OrganizationFactory())

    response = _post_run(client, plaintext, foreign.id, {"a": 1})

    assert response.status_code == 404
    assert not WorkflowRun.objects.exists()


def test_create_run_rejects_unknown_methods(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    response = client.get(reverse("api:run_create", args=[workflow.id]), **_headers(plaintext))

    assert response.status_code == 405
    assert response.json()["error"]


# --- GET /api/v1/runs/<id>/ ---------------------------------------------------


def test_run_detail_returns_status_and_steps(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)
    run = WorkflowRun.objects.create(
        organization=org, workflow=workflow, workflow_version=workflow.versions.first()
    )
    StepRun.objects.create(
        organization=org,
        run=run,
        step_index=0,
        step_type="ai",
        step_name="Classify lead",
        status=StepRun.Status.SUCCEEDED,
        output={"category": "warm"},
    )

    response = client.get(reverse("api:run_detail", args=[run.id]), **_headers(plaintext))

    body = response.json()
    assert response.status_code == 200
    assert body["id"] == run.id
    assert body["workflow_id"] == workflow.id
    assert body["status"] == WorkflowRun.Status.PENDING
    assert body["steps"][0]["step_name"] == "Classify lead"
    assert body["steps"][0]["status"] == "succeeded"
    assert body["steps"][0]["output"] == {"category": "warm"}


def test_run_detail_is_scoped_to_the_key(client):
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(OrganizationFactory())
    foreign_run = WorkflowRun.objects.create(
        organization=workflow.organization,
        workflow=workflow,
        workflow_version=workflow.versions.first(),
    )

    response = client.get(reverse("api:run_detail", args=[foreign_run.id]), **_headers(plaintext))

    assert response.status_code == 404


def test_run_detail_unknown_id_is_json_404(client):
    _, plaintext = make_key()

    response = client.get(reverse("api:run_detail", args=[424242]), **_headers(plaintext))

    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")
