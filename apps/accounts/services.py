from django.db import transaction

from .models import Membership, Organization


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
