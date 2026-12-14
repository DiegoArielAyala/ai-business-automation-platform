from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy

from .forms import EmailAuthenticationForm, SignUpForm
from .ratelimit import (
    RateLimited,
    check_login_rate_limit,
    check_signup_rate_limit,
    clear_login_attempts,
    get_client_ip,
    record_login_failure,
    record_signup_attempt,
)
from .services import register_user_with_organization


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
