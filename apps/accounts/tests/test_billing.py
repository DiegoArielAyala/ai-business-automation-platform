"""Billing foundation: plan display, usage and plan-based limits.

There is no payment provider: the plan is assigned by an operator and only
selects which limits apply. These tests pin the owner-only page, the limit
resolution layer and one end-to-end proof that a plan actually changes an
enforcement point.
"""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Membership, Organization
from apps.accounts.plans import effective_limits, get_limit
from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory
from apps.executions.services import start_run
from apps.workflows.tests.factories import (
    WorkflowFactory,
    WorkflowVersionFactory,
    sample_definition,
)

pytestmark = pytest.mark.django_db


def _workflow(organization):
    workflow = WorkflowFactory(organization=organization)
    WorkflowVersionFactory(workflow=workflow, definition=sample_definition())
    return workflow


# --- the billing page ---------------------------------------------------------


def test_owner_sees_the_billing_page(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)

    response = client.get(reverse("accounts:billing"))

    assert response.status_code == 200
    content = response.content.decode()
    assert membership.organization.get_plan_display() in content
    assert "Runs per minute" in content


def test_a_member_cannot_open_the_billing_page(client):
    membership = MembershipFactory(role=Membership.Role.MEMBER)
    client.force_login(membership.user)

    response = client.get(reverse("accounts:billing"))

    assert response.status_code == 403


def test_anonymous_users_are_redirected_to_login(client):
    response = client.get(reverse("accounts:billing"))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_the_page_shows_this_month_usage(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    workflow = _workflow(membership.organization)
    start_run(organization=membership.organization, workflow_id=workflow.id)
    client.force_login(membership.user)

    content = client.get(reverse("accounts:billing")).content.decode()

    assert "1 run this month" in content
    assert "0 AI tokens this month" in content


def test_the_page_is_scoped_to_the_active_organization(client):
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(own.user)

    content = client.get(reverse("accounts:billing")).content.decode()

    assert foreign.organization.name not in content


# --- limit resolution ---------------------------------------------------------


def test_free_plan_follows_the_settings(settings):
    settings.ORG_RUNS_PER_MINUTE = 7
    organization = OrganizationFactory(plan=Organization.Plan.FREE)

    assert get_limit("ORG_RUNS_PER_MINUTE", organization) == 7


def test_pro_plan_overrides_the_settings(settings):
    settings.ORG_RUNS_PER_MINUTE = 7
    organization = OrganizationFactory(plan=Organization.Plan.PRO)

    assert get_limit("ORG_RUNS_PER_MINUTE", organization) == 90


def test_an_unknown_setting_falls_back_to_the_default():
    assert get_limit("NOT_A_SETTING", None, default=3) == 3


def test_effective_limits_resolve_every_displayed_name():
    organization = OrganizationFactory(plan=Organization.Plan.PRO)
    limits = effective_limits(organization)

    assert {item["name"] for item in limits} >= {
        "ORG_RUNS_PER_MINUTE",
        "AI_ORG_DAILY_TOKEN_LIMIT",
        "RUN_RETENTION_DAYS",
    }
    assert all(isinstance(item["value"], int) for item in limits)


# --- enforcement --------------------------------------------------------------


def test_a_plan_change_actually_changes_the_run_rate_limit(settings):
    settings.ORG_RUNS_PER_MINUTE = 1
    free_org = OrganizationFactory(plan=Organization.Plan.FREE)
    pro_org = OrganizationFactory(plan=Organization.Plan.PRO)
    free_workflow = _workflow(free_org)
    pro_workflow = _workflow(pro_org)

    start_run(organization=free_org, workflow_id=free_workflow.id)
    with pytest.raises(ValidationError):
        start_run(organization=free_org, workflow_id=free_workflow.id)

    # The same settings do not throttle the pro plan.
    start_run(organization=pro_org, workflow_id=pro_workflow.id)
    start_run(organization=pro_org, workflow_id=pro_workflow.id)


def test_the_free_plan_still_uses_the_configured_settings(settings):
    settings.ORG_RUNS_PER_MINUTE = 1
    organization = OrganizationFactory(plan=Organization.Plan.FREE)
    workflow = _workflow(organization)

    start_run(organization=organization, workflow_id=workflow.id)
    with pytest.raises(ValidationError):
        start_run(organization=organization, workflow_id=workflow.id)


def test_runs_counted_for_usage_are_from_this_month(client, settings):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    workflow = _workflow(membership.organization)
    run = start_run(organization=membership.organization, workflow_id=workflow.id)
    # An old run must not count towards this month's usage.
    type(run).objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(days=400))
    client.force_login(membership.user)

    content = client.get(reverse("accounts:billing")).content.decode()

    assert "0 runs this month" in content
