"""Authentication tests for the public API (API keys, no sessions)."""

import logging

import pytest
from django.urls import reverse

from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory
from apps.api.models import APIKey
from apps.workflows.tests.factories import WorkflowFactory

pytestmark = pytest.mark.django_db

WORKFLOWS_URL = reverse("api:workflows")


def make_key(organization=None, *, name="CI"):
    organization = organization or OrganizationFactory()
    key, plaintext = APIKey.create_key(organization=organization, name=name)
    return key, plaintext


def _get(client, url, plaintext=None, **extra):
    headers = {}
    if plaintext:
        headers["HTTP_AUTHORIZATION"] = f"Bearer {plaintext}"
    headers.update(extra)
    return client.get(url, **headers)


def test_missing_credentials_return_401(client):
    response = client.get(WORKFLOWS_URL)

    assert response.status_code == 401
    assert response.json() == {"error": "Unauthorized."}
    assert response["WWW-Authenticate"].startswith("Bearer")


def test_invalid_key_returns_401(client):
    make_key()

    response = _get(client, WORKFLOWS_URL, "aap_not_a_real_key")

    assert response.status_code == 401
    assert response.json()["error"] == "Unauthorized."


def test_revoked_key_returns_401(client):
    key, plaintext = make_key()
    key.revoke()

    response = _get(client, WORKFLOWS_URL, plaintext)

    assert response.status_code == 401


def test_bearer_header_authenticates(client):
    _, plaintext = make_key()

    response = _get(client, WORKFLOWS_URL, plaintext)

    assert response.status_code == 200
    assert response.json() == {"workflows": []}


def test_api_key_header_authenticates(client):
    _, plaintext = make_key()

    response = client.get(WORKFLOWS_URL, HTTP_X_API_KEY=plaintext)

    assert response.status_code == 200


def test_other_authorization_schemes_are_rejected(client):
    _, plaintext = make_key()

    response = client.get(WORKFLOWS_URL, HTTP_AUTHORIZATION=f"Token {plaintext}")

    assert response.status_code == 401


def test_blank_credentials_are_rejected(client):
    make_key()

    assert client.get(WORKFLOWS_URL, HTTP_AUTHORIZATION="Bearer ").status_code == 401
    assert client.get(WORKFLOWS_URL, HTTP_AUTHORIZATION="Bearer").status_code == 401


def test_failed_authentications_are_rate_limited_per_ip(client, settings):
    settings.API_AUTH_MAX_ATTEMPTS = 2
    make_key()

    for _ in range(2):
        assert _get(client, WORKFLOWS_URL, "aap_wrong").status_code == 401

    response = _get(client, WORKFLOWS_URL, "aap_wrong")

    assert response.status_code == 429
    assert "Retry-After" in response


def test_the_secret_never_appears_in_responses_or_logs(client, caplog):
    _, plaintext = make_key()
    caplog.set_level(logging.DEBUG)

    response = _get(client, WORKFLOWS_URL, plaintext)

    assert response.status_code == 200
    assert plaintext not in response.content.decode()
    assert plaintext not in caplog.text
    # Not even the hash is exposed.
    assert APIKey.objects.get().key_hash not in response.content.decode()


def test_authentication_uses_the_key_organization_not_the_session(client):
    key, plaintext = make_key(name="API org key")
    WorkflowFactory(organization=key.organization, name="Visible via API")
    # A signed-in user from another organization must not change the scope.
    other_membership = MembershipFactory()
    WorkflowFactory(organization=other_membership.organization, name="Session org workflow")
    client.force_login(other_membership.user)

    response = _get(client, WORKFLOWS_URL, plaintext)

    names = [item["name"] for item in response.json()["workflows"]]
    assert "Visible via API" in names
    assert "Session org workflow" not in names


def test_successful_requests_are_counted_and_touch_last_used(client):
    key, plaintext = make_key()

    _get(client, WORKFLOWS_URL, plaintext)
    _get(client, WORKFLOWS_URL, plaintext)

    key.refresh_from_db()
    assert key.requests.count() == 2
    assert key.last_used_at is not None


def test_per_key_request_limit_returns_429_with_retry_after(client, settings):
    settings.API_REQUESTS_PER_MINUTE = 2
    _, plaintext = make_key()

    assert _get(client, WORKFLOWS_URL, plaintext).status_code == 200
    assert _get(client, WORKFLOWS_URL, plaintext).status_code == 200

    response = _get(client, WORKFLOWS_URL, plaintext)

    assert response.status_code == 429
    assert response["Retry-After"] == "60"
    assert response.json()["error"]


def test_api_disabled_returns_403(client, settings):
    _, plaintext = make_key()
    settings.API_ENABLED = False

    response = _get(client, WORKFLOWS_URL, plaintext)

    assert response.status_code == 403
    assert "disabled" in response.json()["error"].lower()
