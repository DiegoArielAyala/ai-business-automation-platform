"""Rate limits that apply to runs created through the public API.

Run limits live in ``start_run`` and are caller-agnostic; the API must not be
the trigger that escapes them (a new trigger value would otherwise be
unlimited).
"""

import json

import pytest
from django.urls import reverse

from apps.accounts.tests.factories import OrganizationFactory
from apps.api.models import APIKey
from apps.executions.models import WorkflowRun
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


def _workflow(organization, name="Workflow"):
    workflow = WorkflowFactory(organization=organization, name=name)
    WorkflowVersionFactory(workflow=workflow, definition=sample_definition())
    return workflow


def _post_run(client, plaintext, workflow_id, data=None):
    return client.post(
        reverse("api:run_create", args=[workflow_id]),
        data=json.dumps(data if data is not None else {}),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {plaintext}",
    )


def test_api_runs_are_limited_per_workflow(client, settings):
    settings.API_RUNS_PER_MINUTE = 2
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    assert _post_run(client, plaintext, workflow.id).status_code == 202
    assert _post_run(client, plaintext, workflow.id).status_code == 202

    blocked = _post_run(client, plaintext, workflow.id)

    assert blocked.status_code == 429
    assert blocked.json()["error"]
    assert WorkflowRun.objects.filter(workflow=workflow).count() == 2

    # The limit is per workflow: another one still accepts runs.
    other = _workflow(org, name="Other")
    assert _post_run(client, plaintext, other.id).status_code == 202


def test_api_runs_count_toward_the_organization_limit(client, settings):
    settings.API_RUNS_PER_MINUTE = 0  # disable the per-workflow top
    settings.ORG_RUNS_PER_MINUTE = 2
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    first = _workflow(org, name="First")
    second = _workflow(org, name="Second")

    assert _post_run(client, plaintext, first.id).status_code == 202
    assert _post_run(client, plaintext, second.id).status_code == 202

    blocked = _post_run(client, plaintext, first.id)

    assert blocked.status_code == 429
    assert "organization" in blocked.json()["error"]


def test_api_runs_count_toward_the_system_limit(client, settings):
    settings.API_RUNS_PER_MINUTE = 0
    settings.ORG_RUNS_PER_MINUTE = 1000  # org cap disabled for this test
    settings.SYSTEM_RUNS_PER_MINUTE = 2
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    assert _post_run(client, plaintext, workflow.id).status_code == 202
    assert _post_run(client, plaintext, workflow.id).status_code == 202

    blocked = _post_run(client, plaintext, workflow.id)

    assert blocked.status_code == 429
    assert "system" in blocked.json()["error"]


def test_the_org_limit_shares_the_window_with_other_triggers(client, settings):
    settings.API_RUNS_PER_MINUTE = 0
    settings.ORG_RUNS_PER_MINUTE = 1
    org = OrganizationFactory()
    _, plaintext = make_key(organization=org)
    workflow = _workflow(org)

    # A manual run already consumed the organization's budget.
    from apps.executions.services import start_run

    start_run(organization=org, workflow_id=workflow.id)

    response = _post_run(client, plaintext, workflow.id)

    assert response.status_code == 429
    assert WorkflowRun.objects.filter(organization=org).count() == 1
