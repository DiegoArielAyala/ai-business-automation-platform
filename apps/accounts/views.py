from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.middleware import SESSION_ORGANIZATION_KEY
from apps.core.permissions import owner_required

from .forms import EmailAuthenticationForm, SignUpForm
from .models import MembershipInvitation
from .ratelimit import (
    RateLimited,
    check_login_rate_limit,
    check_signup_rate_limit,
    clear_login_attempts,
    get_client_ip,
    record_login_failure,
    record_signup_attempt,
)
from .services import (
    MembershipError,
    accept_invitation,
    change_member_role,
    create_invitation,
    invitation_error,
    register_user_with_organization,
    revoke_invitation,
    set_member_active,
)


def _rate_limited_response(exc: RateLimited) -> HttpResponse:
    response = HttpResponse("Too many attempts. Please try again later.", status=429)
    response["Retry-After"] = str(exc.retry_after_seconds)
    return response


class EmailLoginView(LoginView):
    authentication_form = EmailAuthenticationForm
    template_name = "accounts/login.html"
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        ip = get_client_ip(request)
        email = str(request.POST.get("username", "")).strip().lower()
        try:
            check_login_rate_limit(ip=ip, email=email)
        except RateLimited as exc:
            return _rate_limited_response(exc)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        email = str(self.request.POST.get("username", "")).strip().lower()
        if email:
            clear_login_attempts(ip=get_client_ip(self.request), email=email)
        return super().form_valid(form)

    def form_invalid(self, form):
        email = str(self.request.POST.get("username", "")).strip().lower()
        if email:
            record_login_failure(ip=get_client_ip(self.request), email=email)
        return super().form_invalid(form)


class SignOutView(LogoutView):
    next_page = reverse_lazy("accounts:login")


def signup(request):
    if request.user.is_authenticated:
        return redirect("core:dashboard")

    if request.method == "POST":
        ip = get_client_ip(request)
        try:
            check_signup_rate_limit(ip=ip)
        except RateLimited as exc:
            return _rate_limited_response(exc)
        # Every attempt counts: the abuse case is mass account creation from
        # one IP, regardless of whether the form validates.
        record_signup_attempt(ip=ip)

        form = SignUpForm(request.POST)
        if form.is_valid():
            user, _organization = register_user_with_organization(form=form)
            login(request, user)
            return redirect("core:dashboard")
        return render(request, "accounts/signup.html", {"form": form})

    return render(request, "accounts/signup.html", {"form": SignUpForm()})


# --- membership management (owners only) --------------------------------------


def _members_context(organization, *, created_invitation=None, created_token=None):
    return {
        "memberships": organization.memberships.select_related("user").order_by(
            "-role", "user__email"
        ),
        "invitations": organization.invitations.order_by("-created_at"),
        "created_invitation": created_invitation,
        "created_token": created_token,
    }


@login_required
@owner_required
def members(request):
    """List the members and pending invitations of the active organization."""
    return render(request, "accounts/members.html", _members_context(request.organization))


@login_required
@require_POST
@owner_required
def member_action(request):
    """Apply a membership action; every write is scoped to the active org."""
    organization = request.organization
    action = request.POST.get("action")

    try:
        if action in {"set_role", "deactivate", "reactivate"}:
            raw_id = request.POST.get("membership_id", "")
            if not raw_id.isdigit():
                raise Http404("Membership not found.")
            membership_id = int(raw_id)

            if action == "set_role":
                target = change_member_role(
                    organization=organization,
                    membership_id=membership_id,
                    role=request.POST.get("role", ""),
                    actor=request.user,
                )
                success = "Role updated."
            else:
                target = set_member_active(
                    organization=organization,
                    membership_id=membership_id,
                    active=action == "reactivate",
                    actor=request.user,
                )
                success = "Member deactivated." if action == "deactivate" else "Member reactivated."
            # A target in another organization returns None and must look like
            # a 404, so callers cannot probe foreign membership ids.
            if target is None:
                raise Http404("Membership not found.")
            messages.success(request, success)

        elif action == "invite":
            invitation = create_invitation(
                organization=organization,
                email=request.POST.get("email", ""),
                invited_by=request.user,
            )
            # The link is rendered exactly once, in this response.
            return render(
                request,
                "accounts/members.html",
                _members_context(
                    organization,
                    created_invitation=invitation,
                    created_token=invitation.token,
                ),
            )

        elif action == "revoke_invite":
            raw_id = request.POST.get("invitation_id", "")
            if not raw_id.isdigit():
                raise Http404("Invitation not found.")
            if revoke_invitation(organization=organization, invitation_id=int(raw_id)) is None:
                raise Http404("Invitation not found.")
            messages.success(request, "Invitation revoked.")

        else:
            raise MembershipError("Unknown action.")
    except MembershipError as exc:
        messages.error(request, str(exc))
        return redirect("accounts:members")

    return redirect("accounts:members")


@login_required
def invite_accept(request, token):
    """Show the invitation and accept it on POST (never on GET).

    The token itself is the credential, but accepting still requires a
    CSRF-protected POST so a third party cannot add a signed-in user to an
    organization from an embedded image or link.
    """
    invitation = (
        MembershipInvitation.objects.filter(token=token).select_related("organization").first()
    )
    if invitation is None:
        raise Http404("Invitation not found.")

    if request.method == "POST":
        _invitation, error = accept_invitation(user=request.user, token=token)
        if error is None:
            request.session[SESSION_ORGANIZATION_KEY] = invitation.organization_id
            messages.success(request, f"You have joined {invitation.organization.name}.")
            return redirect("core:dashboard")
        messages.error(request, error)
        return redirect("core:dashboard")

    return render(
        request,
        "accounts/invite.html",
        {
            "invitation": invitation,
            "error": invitation_error(user=request.user, invitation=invitation),
        },
    )


# --- billing (owners only, no payment provider yet) ---------------------------


@login_required
@owner_required
def billing(request):
    """Show the plan, this month's usage and the effective limits.

    The plan itself is only editable by staff in the Django admin: without a
    payment provider, letting users switch tiers would be a way to raise their
    own AI budget for free.
    """
    from apps.executions.models import AIUsageRecord, WorkflowRun

    from .plans import effective_limits

    organization = request.organization
    month_start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    runs_this_month = WorkflowRun.objects.filter(
        organization=organization, created_at__gte=month_start
    ).count()
    tokens_this_month = sum(
        AIUsageRecord.objects.filter(
            organization=organization, created_at__gte=month_start
        ).values_list("total_tokens", flat=True)
    )

    return render(
        request,
        "accounts/billing.html",
        {
            "organization": organization,
            "plan_label": organization.get_plan_display(),
            "limits": effective_limits(organization),
            "runs_this_month": runs_this_month,
            "tokens_this_month": tokens_this_month,
            "member_count": organization.memberships.filter(is_active=True).count(),
        },
    )
