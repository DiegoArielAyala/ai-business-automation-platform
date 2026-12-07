import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import RequestFactory

from apps.accounts.models import Membership
from apps.accounts.services import deactivate_membership, get_membership
from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory, UserFactory
from apps.core.middleware import SESSION_ORGANIZATION_KEY, CurrentOrganizationMiddleware
from apps.core.models import TenantModel

User = get_user_model()
pytestmark = pytest.mark.django_db


def _middleware_request(user, session=None):
    request = RequestFactory().get("/")
    request.user = user
    request.session = session or {}
    middleware = CurrentOrganizationMiddleware(lambda req: req)
    middleware(request)
    return request


def test_middleware_uses_membership_when_session_is_missing():
    membership = MembershipFactory(role=Membership.Role.OWNER)

    request = _middleware_request(membership.user)

    assert request.organization == membership.organization
    assert request.session[SESSION_ORGANIZATION_KEY] == membership.organization_id


def test_middleware_rejects_tampered_session_organization_id():
    own_membership = MembershipFactory(role=Membership.Role.OWNER)
    foreign_org = OrganizationFactory(name="Foreign")

    request = _middleware_request(
        own_membership.user,
        session={SESSION_ORGANIZATION_KEY: foreign_org.id},
    )

    assert request.organization == own_membership.organization
    assert request.session[SESSION_ORGANIZATION_KEY] == own_membership.organization_id


def test_middleware_replaces_inactive_membership_from_session():
    user = UserFactory()
    old_org = OrganizationFactory(name="Old")
    current_org = OrganizationFactory(name="Current")
    MembershipFactory(user=user, organization=old_org, role=Membership.Role.OWNER, is_active=False)
    current = MembershipFactory(
        user=user, organization=current_org, role=Membership.Role.OWNER, is_active=True
    )

    request = _middleware_request(user, session={SESSION_ORGANIZATION_KEY: old_org.id})

    assert request.organization == current.organization
    assert request.session[SESSION_ORGANIZATION_KEY] == current.organization_id


def test_middleware_clears_stale_session_when_user_has_no_memberships():
    user = UserFactory()
    foreign_org = OrganizationFactory()

    request = _middleware_request(user, session={SESSION_ORGANIZATION_KEY: foreign_org.id})

    assert request.organization is None
    assert SESSION_ORGANIZATION_KEY not in request.session


def test_tenant_queryset_filters_by_organization():
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = MembershipFactory(role=Membership.Role.OWNER)

    own_rows = Membership.objects.filter(organization=own.organization)
    foreign_rows = Membership.objects.filter(organization=foreign.organization)

    assert list(own_rows) == [own]
    assert list(foreign_rows) == [foreign]
    assert foreign not in own_rows


def test_every_tenant_model_declares_an_organization_foreign_key():
    tenant_models = [
        model
        for model in apps.get_models()
        if issubclass(model, TenantModel) and not model._meta.abstract
    ]
    # Phase 1 has no concrete tenant models yet; this guard prevents future models
    # from inheriting TenantModel without a real organization relation.
    for model in tenant_models:
        field = model._meta.get_field("organization")
        assert field.many_to_one
        assert field.remote_field.model.__name__ == "Organization"


def test_dashboard_does_not_expose_foreign_organization_even_if_session_is_tampered(client):
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = OrganizationFactory(name="Foreign Org")

    client.force_login(own.user)
    session = client.session
    session[SESSION_ORGANIZATION_KEY] = foreign.id
    session.save()

    response = client.get("/")

    assert response.status_code == 200
    content = response.content.decode()
    assert own.organization.name in content
    assert "Foreign Org" not in content
    assert client.session[SESSION_ORGANIZATION_KEY] == own.organization_id


def test_service_read_is_scoped_to_active_organization():
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = MembershipFactory(role=Membership.Role.OWNER)

    assert get_membership(organization=own.organization, membership_id=own.id) == own
    assert get_membership(organization=own.organization, membership_id=foreign.id) is None


def test_service_write_cannot_modify_foreign_organization_data():
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = MembershipFactory(role=Membership.Role.OWNER)

    result = deactivate_membership(organization=own.organization, membership_id=foreign.id)

    foreign.refresh_from_db()
    assert result is None
    assert foreign.is_active is True


def test_dashboard_requires_authentication(client):
    response = client.get("/")

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_middleware_ignores_malformed_session_organization_id():
    membership = MembershipFactory(role=Membership.Role.OWNER)

    request = _middleware_request(
        membership.user,
        session={SESSION_ORGANIZATION_KEY: "not-a-number"},
    )

    assert request.organization == membership.organization
    assert request.session[SESSION_ORGANIZATION_KEY] == membership.organization_id
