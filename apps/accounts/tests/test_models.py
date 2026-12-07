import pytest
from django.db import IntegrityError

from apps.accounts.models import Membership, Organization, User

from .factories import MembershipFactory, OrganizationFactory, UserFactory

pytestmark = pytest.mark.django_db


def test_signup_form_creates_user_organization_and_owner_membership(client):
    response = client.post(
        "/accounts/signup/",
        {
            "email": "owner@example.com",
            "full_name": "Owner User",
            "organization_name": "Acme",
            "password1": "StrongPass123!",
            "password2": "StrongPass123!",
        },
    )

    assert response.status_code == 302
    assert response.url == "/"

    user = User.objects.get(email="owner@example.com")
    organization = Organization.objects.get(name="Acme")
    membership = Membership.objects.get(user=user, organization=organization)

    assert membership.role == Membership.Role.OWNER
    assert membership.is_active is True

    # The active organization is resolved on the next authenticated request.
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "Acme" in dashboard.content.decode()
    assert client.session["active_organization_id"] == organization.id


def test_organization_slug_is_unique_when_name_is_reused():
    first = OrganizationFactory(name="Acme")
    second = OrganizationFactory(name="Acme")

    assert first.slug == "acme"
    assert second.slug == "acme-2"


def test_membership_is_unique_per_user_and_organization():
    membership = MembershipFactory()

    with pytest.raises(IntegrityError):
        MembershipFactory(user=membership.user, organization=membership.organization)


def test_user_string_representation_uses_email():
    user = UserFactory(email="person@example.com")
    assert str(user) == "person@example.com"
