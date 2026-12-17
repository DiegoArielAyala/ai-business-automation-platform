"""DB-backed rate limiting for authentication endpoints (login/signup).

No Redis in V1 (ADR 0002): attempts are rows in ``auth_attempts`` counted
inside the request. That matches the existing run-rate-limit approach and
keeps the deployment to PostgreSQL only.

Keys:

- login: ``ip|email`` so one attacker cannot lock out every account behind a
  shared NAT address, while still throttling credential stuffing per account.
- signup: ``ip`` to slow mass account creation from a single client.

Old rows are pruned opportunistically when recording, so the table stays
small without a separate cleanup job (``purge_old_runs``-style cron is not
required for this table).
"""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import AuthAttempt


class RateLimited(Exception):
    """Raised when a client exceeded an auth rate limit."""

    def __init__(self, retry_after_seconds: int):
        self.retry_after_seconds = retry_after_seconds
        super().__init__("Too many attempts. Please try again later.")


def get_client_ip(request) -> str:
    """Best-effort client IP.

    ``X-Forwarded-For`` is only trusted when ``TRUST_X_FORWARDED_FOR`` is set
    (behind a trusted reverse proxy); otherwise any client could spoof it.
    """
    if getattr(settings, "TRUST_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR") or "unknown"


def _window() -> timedelta:
    return timedelta(seconds=int(settings.AUTH_RATE_LIMIT_WINDOW_SECONDS))


def _count(kind: str, key: str) -> int:
    return AuthAttempt.objects.filter(
        kind=kind, key=key, created_at__gte=timezone.now() - _window()
    ).count()


def _prune(kind: str) -> None:
    # Opportunistic cleanup bounded by the indexed (kind, key, created_at).
    AuthAttempt.objects.filter(kind=kind, created_at__lt=timezone.now() - _window()).delete()


def check_login_rate_limit(*, ip: str, email: str) -> None:
    limit = int(settings.AUTH_LOGIN_MAX_ATTEMPTS)
    if _count(AuthAttempt.Kind.LOGIN, f"{ip}|{email}") >= limit:
        raise RateLimited(int(settings.AUTH_RATE_LIMIT_WINDOW_SECONDS))


def record_login_failure(*, ip: str, email: str) -> None:
    AuthAttempt.objects.create(kind=AuthAttempt.Kind.LOGIN, key=f"{ip}|{email}")
    _prune(AuthAttempt.Kind.LOGIN)


def clear_login_attempts(*, ip: str, email: str) -> None:
    AuthAttempt.objects.filter(kind=AuthAttempt.Kind.LOGIN, key=f"{ip}|{email}").delete()


def check_signup_rate_limit(*, ip: str) -> None:
    limit = int(settings.AUTH_SIGNUP_MAX_ATTEMPTS)
    if _count(AuthAttempt.Kind.SIGNUP, ip) >= limit:
        raise RateLimited(int(settings.AUTH_RATE_LIMIT_WINDOW_SECONDS))


def record_signup_attempt(*, ip: str) -> None:
    AuthAttempt.objects.create(kind=AuthAttempt.Kind.SIGNUP, key=ip)
    _prune(AuthAttempt.Kind.SIGNUP)


def check_api_auth_rate_limit(*, ip: str) -> None:
    """Throttle failed API key authentications per client IP.

    Keys are 256-bit secrets, so guessing one is hopeless; the real risk is
    using the 401 path as a load generator. Checked before hashing so a flood
    is shed without doing any work.
    """
    limit = int(settings.API_AUTH_MAX_ATTEMPTS)
    if _count(AuthAttempt.Kind.API, ip) >= limit:
        raise RateLimited(int(settings.AUTH_RATE_LIMIT_WINDOW_SECONDS))


def record_api_auth_failure(*, ip: str) -> None:
    AuthAttempt.objects.create(kind=AuthAttempt.Kind.API, key=ip)
    _prune(AuthAttempt.Kind.API)
