"""Membership management: roles, deactivation and link invitations.

Only owners may touch membership, an invitation is a single-use expiring link,
and an organization can never lose its last active owner.
"""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Membership, MembershipInvitation
from apps.accounts.tests.factories import MembershipFactory, UserFactory

pytestmark = pytest.mark.django_db


def _login(client, membership):
    client.force_login(membership.user)
    return membership


def _post(client, action, **extra):
    return client.post(reverse("accounts:member_action"), {"action": action, **extra})


def _accept(client, token):
    """Open the invitation page, then submit the acceptance form."""
    url = reverse("accounts:invite_accept", args=[token])
    page = client.get(url)
    return page, client.post(url)


# --- page access --------------------------------------------------------------


def test_owner_sees_the_member_list(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    member = MembershipFactory(organization=owner.organization, role=Membership.Role.MEMBER)
    _login(client, owner)

    response = client.get(reverse("accounts:members"))

    assert response.status_code == 200
    assert owner.user.email in response.content.decode()
    assert member.user.email in response.content.decode()


def test_member_cannot_open_the_members_page(client):
    membership = MembershipFactory(role=Membership.Role.MEMBER)
    _login(client, membership)

    response = client.get(reverse("accounts:members"))

    assert response.status_code == 403


def test_anonymous_users_are_redirected_to_login(client):
    response = client.get(reverse("accounts:members"))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_the_members_link_is_hidden_from_members(client):
    membership = MembershipFactory(role=Membership.Role.MEMBER)
    _login(client, membership)

    content = client.get(reverse("core:dashboard")).content.decode()

    assert reverse("accounts:members") not in content


# --- role changes -------------------------------------------------------------


def test_owner_promotes_a_member(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    member = MembershipFactory(organization=owner.organization, role=Membership.Role.MEMBER)
    _login(client, owner)

    response = _post(client, "set_role", membership_id=member.pk, role="owner")

    assert response.status_code == 302
    member.refresh_from_db()
    assert member.role == Membership.Role.OWNER


def test_owner_demotes_an_owner_when_another_owner_remains(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    second = MembershipFactory(organization=owner.organization, role=Membership.Role.OWNER)
    _login(client, owner)

    _post(client, "set_role", membership_id=second.pk, role="member")

    second.refresh_from_db()
    assert second.role == Membership.Role.MEMBER


def test_the_last_owner_cannot_be_demoted(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)

    response = _post(client, "set_role", membership_id=owner.pk, role="member")

    owner.refresh_from_db()
    assert owner.role == Membership.Role.OWNER
    assert response.status_code == 302
    messages = [m.message for m in response.wsgi_request._messages]
    assert messages


def test_an_owner_cannot_change_their_own_role(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    other = MembershipFactory(organization=owner.organization, role=Membership.Role.OWNER)
    _login(client, owner)

    _post(client, "set_role", membership_id=owner.pk, role="member")

    owner.refresh_from_db()
    assert owner.role == Membership.Role.OWNER
    assert other.role == Membership.Role.OWNER


def test_a_member_cannot_change_roles(client):
    member = MembershipFactory(role=Membership.Role.MEMBER)
    target = MembershipFactory(organization=member.organization, role=Membership.Role.OWNER)
    _login(client, member)

    response = _post(client, "set_role", membership_id=target.pk, role="member")

    assert response.status_code == 403
    target.refresh_from_db()
    assert target.role == Membership.Role.OWNER


def test_role_changes_are_scoped_to_the_active_organization(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    foreign_owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)

    response = _post(client, "set_role", membership_id=foreign_owner.pk, role="member")

    assert response.status_code == 404
    foreign_owner.refresh_from_db()
    assert foreign_owner.role == Membership.Role.OWNER


# --- deactivation -------------------------------------------------------------


def test_owner_deactivates_a_member(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    member = MembershipFactory(organization=owner.organization, role=Membership.Role.MEMBER)
    _login(client, owner)

    _post(client, "deactivate", membership_id=member.pk)

    member.refresh_from_db()
    assert member.is_active is False


def test_an_owner_cannot_deactivate_themselves(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)

    _post(client, "deactivate", membership_id=owner.pk)

    owner.refresh_from_db()
    assert owner.is_active is True


def test_the_last_owner_cannot_be_deactivated(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)

    _post(client, "deactivate", membership_id=owner.pk)

    owner.refresh_from_db()
    assert owner.is_active is True


def test_a_member_cannot_deactivate_anyone(client):
    member = MembershipFactory(role=Membership.Role.MEMBER)
    target = MembershipFactory(organization=member.organization, role=Membership.Role.MEMBER)
    _login(client, member)

    response = _post(client, "deactivate", membership_id=target.pk)

    assert response.status_code == 403
    target.refresh_from_db()
    assert target.is_active is True


def test_deactivation_is_scoped_to_the_active_organization(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    foreign_member = MembershipFactory(role=Membership.Role.MEMBER)
    _login(client, owner)

    response = _post(client, "deactivate", membership_id=foreign_member.pk)

    assert response.status_code == 404
    foreign_member.refresh_from_db()
    assert foreign_member.is_active is True


def test_an_owner_can_reactivate_a_member(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    member = MembershipFactory(
        organization=owner.organization, role=Membership.Role.MEMBER, is_active=False
    )
    _login(client, owner)

    _post(client, "reactivate", membership_id=member.pk)

    member.refresh_from_db()
    assert member.is_active is True


# --- invitations --------------------------------------------------------------


def test_owner_creates_an_invitation_and_sees_the_link_once(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)

    response = _post(client, "invite", email="new@example.com")

    assert response.status_code == 200
    invitation = MembershipInvitation.objects.get()
    assert invitation.organization == owner.organization
    assert invitation.invited_by == owner.user
    assert invitation.token in response.content.decode()

    # A second visit must not show the link again.
    later = client.get(reverse("accounts:members")).content.decode()
    assert invitation.token not in later


def test_a_member_cannot_invite(client):
    member = MembershipFactory(role=Membership.Role.MEMBER)
    _login(client, member)

    response = _post(client, "invite", email="new@example.com")

    assert response.status_code == 403
    assert not MembershipInvitation.objects.exists()


def test_invitation_requires_a_valid_email(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)

    _post(client, "invite", email="not-an-email")

    assert not MembershipInvitation.objects.exists()


def test_an_owner_can_revoke_an_invitation(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)
    _post(client, "invite", email="new@example.com")
    invitation = MembershipInvitation.objects.get()

    _post(client, "revoke_invite", invitation_id=invitation.pk)

    invitation.refresh_from_db()
    assert invitation.revoked_at is not None


def test_revocation_is_scoped_to_the_active_organization(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    _login(client, owner)
    foreign_owner = MembershipFactory(role=Membership.Role.OWNER)
    invitation = MembershipInvitation.objects.create(
        organization=foreign_owner.organization,
        email="x@example.com",
        token="foreign-token",
        expires_at=timezone.now() + timedelta(days=7),
    )

    response = _post(client, "revoke_invite", invitation_id=invitation.pk)

    assert response.status_code == 404
    invitation.refresh_from_db()
    assert invitation.revoked_at is None


def test_anonymous_visitors_are_sent_to_login(client):
    invitation = MembershipInvitation.objects.create(
        organization=MembershipFactory().organization,
        email="new@example.com",
        token="invite-token",
        expires_at=timezone.now() + timedelta(days=7),
    )

    response = client.get(reverse("accounts:invite_accept", args=[invitation.token]))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")
    assert invitation.token in response.url


def test_the_invited_user_accepts_and_joins_the_organization(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    invitation = MembershipInvitation.objects.create(
        organization=owner.organization,
        email="guest@example.com",
        token="guest-token",
        expires_at=timezone.now() + timedelta(days=7),
    )
    guest = UserFactory(email="guest@example.com")
    client.force_login(guest)

    page, response = _accept(client, invitation.token)

    assert page.status_code == 200
    assert owner.organization.name in page.content.decode()
    assert response.status_code == 302
    assert response.url == reverse("core:dashboard")
    membership = Membership.objects.get(user=guest, organization=owner.organization)
    assert membership.role == Membership.Role.MEMBER
    assert membership.is_active is True
    invitation.refresh_from_db()
    assert invitation.accepted_at is not None
    assert client.session["active_organization_id"] == owner.organization_id


def test_an_invitation_can_only_be_accepted_by_its_recipient(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    invitation = MembershipInvitation.objects.create(
        organization=owner.organization,
        email="guest@example.com",
        token="guest-token",
        expires_at=timezone.now() + timedelta(days=7),
    )
    stranger = UserFactory(email="stranger@example.com")
    client.force_login(stranger)

    page, response = _accept(client, invitation.token)

    assert "another email address" in page.content.decode()
    assert response.status_code == 302
    assert not Membership.objects.filter(user=stranger).exists()
    invitation.refresh_from_db()
    assert invitation.accepted_at is None


def test_an_expired_invitation_is_rejected(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    invitation = MembershipInvitation.objects.create(
        organization=owner.organization,
        email="guest@example.com",
        token="guest-token",
        expires_at=timezone.now() - timedelta(minutes=1),
    )
    guest = UserFactory(email="guest@example.com")
    client.force_login(guest)

    page, response = _accept(client, invitation.token)

    assert "expired" in page.content.decode()
    assert response.status_code == 302
    assert not Membership.objects.filter(user=guest).exists()
    invitation.refresh_from_db()
    assert invitation.accepted_at is None


def test_a_revoked_invitation_is_rejected(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    invitation = MembershipInvitation.objects.create(
        organization=owner.organization,
        email="guest@example.com",
        token="guest-token",
        expires_at=timezone.now() + timedelta(days=7),
        revoked_at=timezone.now(),
    )
    guest = UserFactory(email="guest@example.com")
    client.force_login(guest)

    _accept(client, invitation.token)

    assert not Membership.objects.filter(user=guest).exists()


def test_an_unknown_token_is_a_404(client):
    guest = UserFactory()
    client.force_login(guest)

    response = client.get(reverse("accounts:invite_accept", args=["nope"]))

    assert response.status_code == 404


def test_accepting_twice_does_not_duplicate_the_membership(client):
    owner = MembershipFactory(role=Membership.Role.OWNER)
    invitation = MembershipInvitation.objects.create(
        organization=owner.organization,
        email="guest@example.com",
        token="guest-token",
        expires_at=timezone.now() + timedelta(days=7),
    )
    guest = UserFactory(email="guest@example.com")
    client.force_login(guest)

    _accept(client, invitation.token)
    _accept(client, invitation.token)

    assert Membership.objects.filter(user=guest, organization=owner.organization).count() == 1
