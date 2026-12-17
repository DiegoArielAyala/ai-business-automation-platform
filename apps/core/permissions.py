"""Role-based view helpers.

Roles are resolved once per request by ``CurrentOrganizationMiddleware`` and
exposed as ``request.membership``. This module turns that into the only
authorization layer in the product: owners manage credentials, schedules,
billing and membership; members keep working with workflows and runs.
"""

from functools import wraps

from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from apps.accounts.models import Membership


def is_owner(request) -> bool:
    """True when the active membership grants owner privileges."""
    membership = getattr(request, "membership", None)
    return membership is not None and membership.role == Membership.Role.OWNER


def owner_required(view):
    """Gate a view to owners of the active organization.

    Anonymous users never reach this decorator because ``@login_required`` runs
    first, so they are redirected to the login page instead of getting a 403.
    A caller without an active membership is sent to the dashboard, matching
    what every other view does with ``_require_organization``.
    """

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        membership = getattr(request, "membership", None)
        if membership is None:
            return redirect("core:dashboard")
        if membership.role != Membership.Role.OWNER:
            return HttpResponseForbidden("Owner privileges required.")
        return view(request, *args, **kwargs)

    return wrapper
