"""Role enforcement tests: owner-only actions and member capabilities.

Roles existed but were never enforced before this extension; these tests pin
the boundary: members keep working with workflows/runs, owners alone manage
credentials, schedules and membership.
"""

import pytest
from django.urls import reverse

from apps.accounts.models import Membership
from apps.accounts.tests.factories import MembershipFactory
from apps.workflows.models import Workflow
from apps.workflows.tests.factories import (
    WorkflowFactory,
    WorkflowVersionFactory,
    sample_definition,
)

pytestmark = pytest.mark.django_db


def _workflow(organization, **kwargs):
    workflow = WorkflowFactory(organization=organization, **kwargs)
    WorkflowVersionFactory(workflow=workflow, definition=sample_definition())
    return workflow


def _membership(role):
    return MembershipFactory(role=role)


# --- API keys (owner only) ----------------------------------------------------


def test_member_cannot_open_the_api_keys_page(client):
    membership = _membership(Membership.Role.MEMBER)
    client.force_login(membership.user)

    response = client.get(reverse("api:keys"))

    assert response.status_code == 403


def test_member_cannot_create_or_revoke_api_keys(client):
    from apps.api.models import APIKey

    membership = _membership(Membership.Role.MEMBER)
    _, plaintext = APIKey.create_key(organization=membership.organization, name="Owner key")
    client.force_login(membership.user)

    create = client.post(reverse("api:keys"), {"action": "create", "name": "Sneaky"})
    revoke = client.post(
        reverse("api:keys"),
        {"action": "revoke", "key_id": str(APIKey.objects.get().pk)},
    )

    assert create.status_code == 403
    assert revoke.status_code == 403
    assert APIKey.objects.count() == 1
    assert APIKey.authenticate(plaintext) is not None


def test_owner_keeps_the_api_keys_page(client):
    membership = _membership(Membership.Role.OWNER)
    client.force_login(membership.user)

    response = client.get(reverse("api:keys"))

    assert response.status_code == 200


def test_anonymous_users_are_redirected_to_login_not_403(client):
    response = client.get(reverse("api:keys"))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_users_without_an_organization_are_redirected(client):
    from apps.accounts.tests.factories import UserFactory

    user = UserFactory()
    client.force_login(user)

    response = client.get(reverse("api:keys"))

    assert response.status_code == 302
    assert response.url == reverse("core:dashboard")


# --- Schedules (owner only) ---------------------------------------------------


def test_member_cannot_change_a_schedule(client):
    membership = _membership(Membership.Role.MEMBER)
    workflow = _workflow(membership.organization, is_active=True)
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:schedule", args=[workflow.id]),
        {"enabled": "on", "interval_minutes": "60"},
    )

    assert response.status_code == 403
    from apps.workflows.models import WorkflowSchedule

    assert not WorkflowSchedule.objects.filter(workflow=workflow).exists()


def test_owner_can_change_a_schedule(client):
    membership = _membership(Membership.Role.OWNER)
    workflow = _workflow(membership.organization, is_active=True)
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:schedule", args=[workflow.id]),
        {"enabled": "on", "interval_minutes": "60"},
    )

    assert response.status_code == 302
    from apps.workflows.models import WorkflowSchedule

    assert WorkflowSchedule.objects.filter(workflow=workflow, enabled=True).exists()


# --- Members keep their current capabilities ----------------------------------


def test_member_can_still_create_and_run_workflows(client):
    membership = _membership(Membership.Role.MEMBER)
    client.force_login(membership.user)

    created = client.post(
        reverse("workflows:create"),
        {
            "name": "Member workflow",
            "description": "",
            "ai_prompt": "Classify the lead.",
            "action_type": "slack",
            "slack_webhook_url": "https://hooks.slack.com/services/T000/B000/XXXX",
            "slack_message_template": "New lead",
            "http_url": "",
            "http_method": "POST",
            "http_body_template": "",
        },
    )

    assert created.status_code == 302

    workflow = Workflow.objects.get(name="Member workflow")
    ran = client.post(
        reverse("workflows:run", args=[workflow.id]), {"input_json": '{"email": "a@b.co"}'}
    )

    assert ran.status_code == 302
    from apps.executions.models import WorkflowRun

    assert WorkflowRun.objects.filter(workflow=workflow).exists()


def test_member_can_still_retry_a_failed_run(client):
    from apps.executions.models import StepRun, WorkflowRun

    membership = _membership(Membership.Role.MEMBER)
    workflow = _workflow(membership.organization)
    run = WorkflowRun.objects.create(
        organization=membership.organization,
        workflow=workflow,
        workflow_version=workflow.versions.first(),
        status=WorkflowRun.Status.FAILED,
    )
    StepRun.objects.create(
        organization=membership.organization,
        run=run,
        step_index=0,
        step_type="ai",
        step_name="Classify lead",
        status=StepRun.Status.FAILED,
    )
    client.force_login(membership.user)

    response = client.post(reverse("executions:retry", args=[run.id]))

    assert response.status_code == 302
    run.refresh_from_db()
    assert run.retries == 1
    assert run.status != WorkflowRun.Status.FAILED


# --- Navigation reflects the role ---------------------------------------------


def test_the_api_keys_link_is_hidden_from_members(client):
    membership = _membership(Membership.Role.MEMBER)
    client.force_login(membership.user)

    content = client.get(reverse("core:dashboard")).content.decode()

    assert reverse("api:keys") not in content


def test_the_api_keys_link_is_visible_to_owners(client):
    membership = _membership(Membership.Role.OWNER)
    client.force_login(membership.user)

    content = client.get(reverse("core:dashboard")).content.decode()

    assert reverse("api:keys") in content
