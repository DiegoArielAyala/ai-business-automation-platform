"""Tests for the API key management page (session-authenticated, org-scoped)."""

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Membership
from apps.accounts.tests.factories import MembershipFactory, UserFactory
from apps.api.models import APIKey

pytestmark = pytest.mark.django_db

KEYS_URL = reverse("api:keys")


def _create(client, name="CRM"):
    return client.post(KEYS_URL, {"action": "create", "name": name})


def _revoke(client, key_id):
    return client.post(KEYS_URL, {"action": "revoke", "key_id": str(key_id)})


def _extract_plaintext(content: str):
    """Pull the one-time key out of the highlighted ``<code>`` block."""
    for line in content.splitlines():
        if "aap_" in line and "<code" in line:
            start = line.index("aap_")
            end = line.index("</code>")
            return line[start:end].strip()
    return None


def test_page_requires_authentication(client):
    response = client.get(KEYS_URL)

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_page_redirects_without_an_active_organization(client):
    client.force_login(UserFactory())

    response = client.get(KEYS_URL)

    assert response.status_code == 302
    assert response.url == reverse("core:dashboard")


def test_page_lists_only_the_active_organizations_keys(client):
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = MembershipFactory(role=Membership.Role.OWNER)
    APIKey.create_key(organization=own.organization, name="Mine")
    APIKey.create_key(organization=foreign.organization, name="Foreign")
    client.force_login(own.user)

    response = client.get(KEYS_URL)

    content = response.content.decode()
    assert response.status_code == 200
    assert "Mine" in content
    assert "Foreign" not in content


def test_creating_a_key_shows_the_secret_exactly_once(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)

    response = _create(client, name="CRM")

    content = response.content.decode()
    plaintext = _extract_plaintext(content)
    key = APIKey.objects.get()

    assert response.status_code == 200
    assert plaintext and plaintext.startswith("aap_")
    assert content.count(plaintext) == 1
    assert "Copy your API key now" in content
    assert key.key_hash not in content
    assert key.name == "CRM"
    assert key.created_by == membership.user
    assert key.organization == membership.organization

    # A follow-up page load never shows the secret again.
    assert plaintext not in client.get(KEYS_URL).content.decode()


def test_the_plaintext_key_is_not_stored_anywhere(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)

    response = _create(client)
    plaintext = _extract_plaintext(response.content.decode())
    assert plaintext

    # Not in the session store: the key is rendered in this response only.
    assert plaintext not in str(client.session.items())
    # Not in the database row (only the hash and the public prefix).
    row = APIKey.objects.get()
    assert row.key_hash != plaintext
    assert row.prefix != plaintext
    assert row.key_hash == APIKey.hash_key(plaintext)


def test_creating_a_key_requires_a_name(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)

    response = client.post(KEYS_URL, {"action": "create", "name": ""})

    assert response.status_code == 200
    assert APIKey.objects.count() == 0
    assert "required" in response.content.decode().lower()


def test_revoking_a_key_deactivates_it_immediately(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)
    _, plaintext = APIKey.create_key(organization=membership.organization, name="CRM")

    response = _revoke(client, APIKey.objects.get().pk)
    follow_up = client.get(KEYS_URL).content.decode()

    key = APIKey.objects.get()
    assert response.status_code == 302
    assert not key.is_active
    assert key.revoked_at is not None
    assert APIKey.authenticate(plaintext) is None
    assert "revoked" in follow_up.lower()


def test_revoking_twice_is_rejected_without_changing_state(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)
    key, _ = APIKey.create_key(organization=membership.organization, name="CRM")
    _revoke(client, key.pk)
    first_revoked_at = APIKey.objects.get().revoked_at

    response = _revoke(client, key.pk)

    key.refresh_from_db()
    assert response.status_code == 302
    assert key.revoked_at == first_revoked_at


def test_a_key_from_another_organization_cannot_be_revoked(client):
    own = MembershipFactory(role=Membership.Role.OWNER)
    foreign = MembershipFactory(role=Membership.Role.OWNER)
    foreign_key, plaintext = APIKey.create_key(organization=foreign.organization, name="Foreign")
    client.force_login(own.user)

    response = _revoke(client, foreign_key.pk)

    foreign_key.refresh_from_db()
    assert response.status_code == 302
    assert foreign_key.is_active
    assert APIKey.authenticate(plaintext) is not None


def test_a_malformed_key_id_does_not_crash(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)
    key, _ = APIKey.create_key(organization=membership.organization, name="CRM")

    response = client.post(KEYS_URL, {"action": "revoke", "key_id": "abc; DROP"})

    key.refresh_from_db()
    assert response.status_code == 302
    assert key.is_active


def test_post_requires_csrf_token():
    membership = MembershipFactory(role=Membership.Role.OWNER)
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(membership.user)

    response = _create(strict, name="CRM")

    assert response.status_code == 403
    assert APIKey.objects.count() == 0


def test_unknown_actions_are_ignored(client):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)

    response = client.post(KEYS_URL, {"action": "delete-everything"})

    assert response.status_code == 200
    assert APIKey.objects.count() == 0


def test_page_warns_when_the_api_is_disabled(client, settings):
    membership = MembershipFactory(role=Membership.Role.OWNER)
    client.force_login(membership.user)
    settings.API_ENABLED = False

    response = client.get(KEYS_URL)

    content = response.content.decode()
    assert response.status_code == 200
    assert "The API is disabled" in content

    settings.API_ENABLED = True
    assert "The API is disabled" not in client.get(KEYS_URL).content.decode()
