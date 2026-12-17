"""Abuse protection for login and signup (no Redis: DB-backed attempt log)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import AuthAttempt, User

pytestmark = pytest.mark.django_db

LOGIN_URL = "/accounts/login/"
SIGNUP_URL = "/accounts/signup/"


def _signup_payload(**overrides):
    payload = {
        "email": "new@example.com",
        "full_name": "New User",
        "organization_name": "New Organization",
        "password1": "StrongPass123!",
        "password2": "StrongPass123!",
    }
    payload.update(overrides)
    return payload


def test_login_is_locked_out_after_repeated_failures(client, settings):
    settings.AUTH_LOGIN_MAX_ATTEMPTS = 3
    User.objects.create_user(email="victim@example.com", password="StrongPass123!")

    for _ in range(3):
        response = client.post(
            LOGIN_URL, {"username": "victim@example.com", "password": "wrong-password"}
        )
        assert response.status_code == 200  # form error, still allowed

    # The lockout applies even to the correct password.
    response = client.post(
        LOGIN_URL, {"username": "victim@example.com", "password": "StrongPass123!"}
    )

    assert response.status_code == 429
    assert not client.session.get("_auth_user_id")


def test_successful_login_clears_previous_failures(client, settings):
    settings.AUTH_LOGIN_MAX_ATTEMPTS = 3
    User.objects.create_user(email="real@example.com", password="StrongPass123!")

    for _ in range(2):
        client.post(LOGIN_URL, {"username": "real@example.com", "password": "wrong"})
    assert AuthAttempt.objects.filter(kind=AuthAttempt.Kind.LOGIN).count() == 2

    response = client.post(
        LOGIN_URL, {"username": "real@example.com", "password": "StrongPass123!"}
    )

    assert response.status_code == 302
    assert not AuthAttempt.objects.filter(kind=AuthAttempt.Kind.LOGIN).exists()


def test_login_failures_for_one_email_do_not_lock_another(client, settings):
    settings.AUTH_LOGIN_MAX_ATTEMPTS = 2
    User.objects.create_user(email="a@example.com", password="StrongPass123!")
    User.objects.create_user(email="b@example.com", password="StrongPass123!")

    for _ in range(2):
        client.post(LOGIN_URL, {"username": "a@example.com", "password": "wrong"})

    response = client.post(LOGIN_URL, {"username": "b@example.com", "password": "StrongPass123!"})

    assert response.status_code == 302


def test_expired_attempts_outside_the_window_do_not_count(client, settings):
    settings.AUTH_LOGIN_MAX_ATTEMPTS = 2
    settings.AUTH_RATE_LIMIT_WINDOW_SECONDS = 600
    User.objects.create_user(email="old@example.com", password="StrongPass123!")

    for _ in range(2):
        client.post(LOGIN_URL, {"username": "old@example.com", "password": "wrong"})
    AuthAttempt.objects.filter(kind=AuthAttempt.Kind.LOGIN).update(
        created_at=timezone.now() - timedelta(seconds=601)
    )

    response = client.post(LOGIN_URL, {"username": "old@example.com", "password": "StrongPass123!"})

    assert response.status_code == 302


def test_signup_is_rate_limited_per_ip(client, settings):
    settings.AUTH_SIGNUP_MAX_ATTEMPTS = 2

    for index in range(2):
        response = client.post(SIGNUP_URL, _signup_payload(email=f"user{index}@example.com"))
        assert response.status_code == 302
        client.logout()  # each signup must reach the view unauthenticated

    response = client.post(SIGNUP_URL, _signup_payload(email="blocked@example.com"))

    assert response.status_code == 429
    assert not User.objects.filter(email="blocked@example.com").exists()


def test_api_auth_failures_are_rate_limited_per_ip(settings):
    from apps.accounts.ratelimit import (
        RateLimited,
        check_api_auth_rate_limit,
        record_api_auth_failure,
    )

    settings.API_AUTH_MAX_ATTEMPTS = 2

    for _ in range(2):
        check_api_auth_rate_limit(ip="198.51.100.7")
        record_api_auth_failure(ip="198.51.100.7")

    with pytest.raises(RateLimited):
        check_api_auth_rate_limit(ip="198.51.100.7")

    # A different address is unaffected.
    check_api_auth_rate_limit(ip="198.51.100.8")


def test_api_auth_failures_expire_with_the_window(settings):
    from apps.accounts.ratelimit import (
        check_api_auth_rate_limit,
        record_api_auth_failure,
    )

    settings.API_AUTH_MAX_ATTEMPTS = 2
    settings.AUTH_RATE_LIMIT_WINDOW_SECONDS = 600

    for _ in range(2):
        record_api_auth_failure(ip="198.51.100.9")
    AuthAttempt.objects.filter(kind=AuthAttempt.Kind.API).update(
        created_at=timezone.now() - timedelta(seconds=601)
    )

    check_api_auth_rate_limit(ip="198.51.100.9")


def test_xff_is_only_trusted_when_configured(client, settings):
    from apps.accounts.ratelimit import get_client_ip

    class DummyRequest:
        META = {"REMOTE_ADDR": "10.0.0.1", "HTTP_X_FORWARDED_FOR": "203.0.113.9, 10.0.0.1"}

    settings.TRUST_X_FORWARDED_FOR = False
    assert get_client_ip(DummyRequest()) == "10.0.0.1"

    settings.TRUST_X_FORWARDED_FOR = True
    assert get_client_ip(DummyRequest()) == "203.0.113.9"


def test_get_client_ip_handles_missing_headers():
    from apps.accounts.ratelimit import get_client_ip

    class DummyRequest:
        META = {}

    assert get_client_ip(DummyRequest()) == "unknown"
