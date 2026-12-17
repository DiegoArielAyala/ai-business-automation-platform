import secrets
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from .models import Membership, MembershipInvitation, Organization

INVITATION_EXPIRY_DAYS = 7
MAX_PENDING_INVITATIONS = 25


class MembershipError(Exception):
    """Membership business rule violation; safe to render as a message."""


@transaction.atomic
def register_user_with_organization(*, form):
    """Create a user, their organization, and the owner membership.

    The organization is created server-side. The client never provides an
    organization identifier during signup.
    """
    user = form.save()
    organization = Organization.objects.create(name=form.cleaned_data["organization_name"])
    Membership.objects.create(user=user, organization=organization, role=Membership.Role.OWNER)
    return user, organization


def get_membership(*, organization, membership_id):
    """Return a membership only when it belongs to the active organization."""
    return Membership.objects.filter(organization=organization, pk=membership_id).first()


@transaction.atomic
def deactivate_membership(*, organization, membership_id):
    """Deactivate a membership scoped to the active organization.

    The organization filter is part of the write query itself, so a caller cannot
    affect another organization even if they guess a foreign membership id.
    """
    membership = get_membership(organization=organization, membership_id=membership_id)
    if membership is None:
        return None
    membership.is_active = False
    membership.save(update_fields=["is_active", "updated_at"])
    return membership


def _active_owner_count(*, organization, exclude=None):
    owners = Membership.objects.filter(
        organization=organization,
        role=Membership.Role.OWNER,
        is_active=True,
    )
    if exclude is not None:
        owners = owners.exclude(pk=exclude.pk)
    return owners.count()


def change_member_role(*, organization, membership_id, role, actor):
    """Change a member's role inside the active organization.

    Returns the updated membership, ``None`` when the id belongs to another
    organization, or raises :class:`MembershipError` when the change would
    break a rule (self-demotion, last owner).
    """
    if role not in Membership.Role.values:
        raise MembershipError("Unknown role.")
    membership = get_membership(organization=organization, membership_id=membership_id)
    if membership is None:
        return None
    if membership.user_id == actor.id:
        raise MembershipError("You cannot change your own role.")
    if membership.role == role:
        return membership
    if (
        membership.role == Membership.Role.OWNER
        and _active_owner_count(organization=organization, exclude=membership) == 0
    ):
        raise MembershipError("An organization must keep at least one active owner.")
    membership.role = role
    membership.save(update_fields=["role", "updated_at"])
    return membership


def set_member_active(*, organization, membership_id, active, actor):
    """Activate or deactivate a membership inside the active organization."""
    membership = get_membership(organization=organization, membership_id=membership_id)
    if membership is None:
        return None
    if membership.user_id == actor.id and not active:
        raise MembershipError("You cannot deactivate yourself.")
    if (
        not active
        and membership.role == Membership.Role.OWNER
        and _active_owner_count(organization=organization, exclude=membership) == 0
    ):
        raise MembershipError("An organization must keep at least one active owner.")
    membership.is_active = active
    membership.save(update_fields=["is_active", "updated_at"])
    return membership


@transaction.atomic
def create_invitation(*, organization, email, invited_by):
    """Create an expiring, single-use invitation link for ``email``.

    Returns the invitation; the plaintext token must be shown exactly once by
    the caller, because V1 has no email provider to deliver it.
    """
    email = str(email or "").strip().lower()
    try:
        validate_email(email)
    except ValidationError as exc:
        raise MembershipError("Enter a valid email address.") from exc

    already_member = Membership.objects.filter(
        organization=organization,
        user__email__iexact=email,
        is_active=True,
    ).exists()
    if already_member:
        raise MembershipError("That person is already a member.")

    pending = MembershipInvitation.objects.filter(
        organization=organization,
        accepted_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=timezone.now(),
    ).count()
    if pending >= MAX_PENDING_INVITATIONS:
        raise MembershipError("Too many pending invitations. Revoke some first.")

    return MembershipInvitation.objects.create(
        organization=organization,
        email=email,
        token=secrets.token_urlsafe(32),
        invited_by=invited_by,
        expires_at=timezone.now() + timedelta(days=INVITATION_EXPIRY_DAYS),
    )


def revoke_invitation(*, organization, invitation_id):
    """Revoke a pending invitation scoped to the active organization."""
    invitation = MembershipInvitation.objects.filter(
        organization=organization, pk=invitation_id
    ).first()
    if invitation is None:
        return None
    if invitation.accepted_at is None and invitation.revoked_at is None:
        invitation.revoked_at = timezone.now()
        invitation.save(update_fields=["revoked_at", "updated_at"])
    return invitation


def invitation_error(*, user, invitation):
    """Explain why ``user`` cannot accept ``invitation`` yet, or ``None``."""
    status = invitation.status
    if status != "pending":
        return {
            "accepted": "This invitation has already been used.",
            "revoked": "This invitation was revoked.",
            "expired": "This invitation has expired.",
        }[status]
    if user.email.lower() != invitation.email.lower():
        return "This invitation was sent to another email address."
    return None


def accept_invitation(*, user, token):
    """Accept an invitation for ``user``.

    Returns ``(invitation, error)``. ``invitation`` is ``None`` only when the
    token does not exist; otherwise the caller can render its organization.
    """
    invitation = (
        MembershipInvitation.objects.filter(token=token).select_related("organization").first()
    )
    if invitation is None:
        return None, "This invitation link is not valid."

    error = invitation_error(user=user, invitation=invitation)
    if error is not None:
        return invitation, error

    with transaction.atomic():
        # Lock the row so two concurrent requests cannot create two memberships.
        locked = MembershipInvitation.objects.select_for_update().get(pk=invitation.pk)
        if locked.accepted_at is not None:
            return locked, "This invitation has already been used."

        membership = Membership.objects.filter(organization=locked.organization, user=user).first()
        if membership is not None and membership.is_active:
            return locked, "You are already a member of this organization."
        if membership is not None:
            membership.is_active = True
            membership.save(update_fields=["is_active", "updated_at"])
        else:
            Membership.objects.create(
                user=user,
                organization=locked.organization,
                role=Membership.Role.MEMBER,
            )
        locked.accepted_at = timezone.now()
        locked.save(update_fields=["accepted_at", "updated_at"])

    return invitation, None
