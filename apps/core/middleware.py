from apps.accounts.models import Membership

SESSION_ORGANIZATION_KEY = "active_organization_id"


class CurrentOrganizationMiddleware:
    """Resolve the active organization from a valid membership.

    The session value is treated as a hint, not as authority. On every request we
    verify that the authenticated user still has an active membership in that
    organization. This prevents stale sessions and blocks tampered session values.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.membership = None
        request.organization = None
        if request.user.is_authenticated:
            request.membership = self._resolve_membership(request)
            if request.membership is not None:
                request.organization = request.membership.organization
        return self.get_response(request)

    def _resolve_membership(self, request):
        """Return the active membership (role included) or None."""
        requested_id = self._parse_organization_id(request.session.get(SESSION_ORGANIZATION_KEY))
        memberships = Membership.objects.filter(user=request.user, is_active=True).select_related(
            "organization"
        )

        membership = None
        if requested_id is not None:
            membership = memberships.filter(organization_id=requested_id).first()

        if membership is None:
            membership = memberships.order_by("created_at", "id").first()

        if membership is None:
            request.session.pop(SESSION_ORGANIZATION_KEY, None)
            return None

        if request.session.get(SESSION_ORGANIZATION_KEY) != membership.organization_id:
            request.session[SESSION_ORGANIZATION_KEY] = membership.organization_id
        return membership

    @staticmethod
    def _parse_organization_id(value):
        """Reject malformed session values instead of letting them reach the ORM."""
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
