from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Membership
from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory
from apps.workflows.models import WorkflowSchedule
from apps.workflows.services import create_workflow_version, set_schedule
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def _make_workflow(organization, *, active=True):
    workflow = WorkflowFactory(organization=organization, is_active=active)
    create_workflow_version(
        organization=organization, workflow_id=workflow.id, definition=sample_definition()
    )
    return workflow


# --- Service --------------------------------------------------------------


def test_set_schedule_enables_a_periodic_trigger():
    organization = OrganizationFactory()
    workflow = _make_workflow(organization)
    now = timezone.now()

    schedule = set_schedule(
        organization=organization, workflow_id=workflow.id, enabled=True, interval_minutes=30
    )

    assert schedule.enabled is True
    assert schedule.interval_minutes == 30
    assert schedule.last_run_at is None
    assert schedule.next_run_at is not None
    assert schedule.next_run_at > now + timedelta(minutes=29)
    assert schedule.organization == organization
    assert schedule.workflow == workflow


def test_set_schedule_updates_an_existing_one():
    organization = OrganizationFactory()
    workflow = _make_workflow(organization)
    set_schedule(
        organization=organization, workflow_id=workflow.id, enabled=True, interval_minutes=30
    )

    schedule = set_schedule(
        organization=organization, workflow_id=workflow.id, enabled=True, interval_minutes=120
    )

    assert WorkflowSchedule.objects.count() == 1
    assert schedule.interval_minutes == 120


def test_set_schedule_can_be_disabled():
    organization = OrganizationFactory()
    workflow = _make_workflow(organization)
    set_schedule(
        organization=organization, workflow_id=workflow.id, enabled=True, interval_minutes=30
    )

    schedule = set_schedule(
        organization=organization, workflow_id=workflow.id, enabled=False, interval_minutes=30
    )

    assert schedule.enabled is False
    assert schedule.next_run_at is None


def test_set_schedule_rejects_intervals_outside_the_allowed_range():
    organization = OrganizationFactory()
    workflow = _make_workflow(organization)

    with pytest.raises(Exception) as low:
        set_schedule(
            organization=organization, workflow_id=workflow.id, enabled=True, interval_minutes=1
        )
    with pytest.raises(Exception) as high:
        set_schedule(
            organization=organization,
            workflow_id=workflow.id,
            enabled=True,
            interval_minutes=525600,
        )

    assert "interval" in str(low.value).lower()
    assert "interval" in str(high.value).lower()
    assert WorkflowSchedule.objects.count() == 0


def test_set_schedule_returns_none_for_a_foreign_workflow():
    foreign = MembershipFactory(role=Membership.Role.OWNER)
    foreign_workflow = _make_workflow(foreign.organization)
    own = MembershipFactory(role=Membership.Role.OWNER)

    result = set_schedule(
        organization=own.organization,
        workflow_id=foreign_workflow.id,
        enabled=True,
        interval_minutes=30,
    )

    assert result is None
    assert WorkflowSchedule.objects.count() == 0


# --- View -----------------------------------------------------------------


def _client_with_workflow(*, active=True):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    workflow = _make_workflow(membership.organization, active=active)
    client = Client()
    client.force_login(membership.user)
    return client, workflow, membership


def test_schedule_view_requires_authentication():
    response = Client().post(reverse("workflows:schedule", args=[1]), {"enabled": "on"})
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_schedule_view_rejects_get_requests():
    client, workflow, _ = _client_with_workflow()

    response = client.get(reverse("workflows:schedule", args=[workflow.id]))

    assert response.status_code == 405
    assert WorkflowSchedule.objects.count() == 0


def test_schedule_view_is_scoped_to_the_active_organization():
    foreign = MembershipFactory(role=Membership.Role.OWNER)
    foreign_workflow = _make_workflow(foreign.organization)
    own = MembershipFactory(role=Membership.Role.OWNER)
    client = Client()
    client.force_login(own.user)

    response = client.post(
        reverse("workflows:schedule", args=[foreign_workflow.id]),
        {"enabled": "on", "interval_minutes": "30"},
    )

    assert response.status_code == 404
    assert WorkflowSchedule.objects.count() == 0


def test_schedule_view_requires_an_active_workflow():
    client, workflow, _ = _client_with_workflow(active=False)

    response = client.post(
        reverse("workflows:schedule", args=[workflow.id]),
        {"enabled": "on", "interval_minutes": "30"},
    )

    assert response.status_code == 404
    assert WorkflowSchedule.objects.count() == 0


def test_schedule_view_enables_and_shows_the_schedule():
    client, workflow, _ = _client_with_workflow()

    response = client.post(
        reverse("workflows:schedule", args=[workflow.id]),
        {"enabled": "on", "interval_minutes": "30"},
        follow=True,
    )

    assert response.status_code == 200
    content = response.content.decode()
    assert "Schedule enabled" in content
    schedule = WorkflowSchedule.objects.get(workflow=workflow)
    assert schedule.enabled is True
    assert schedule.interval_minutes == 30


def test_schedule_view_shows_validation_errors_without_changing_state():
    client, workflow, _ = _client_with_workflow()

    response = client.post(
        reverse("workflows:schedule", args=[workflow.id]),
        {"enabled": "on", "interval_minutes": "2"},
        follow=True,
    )

    content = response.content.decode()
    assert "interval" in content.lower()
    assert WorkflowSchedule.objects.count() == 0
