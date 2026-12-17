"""Unit tests for the API key model."""

import hashlib

import pytest
from django.db import IntegrityError

from apps.accounts.tests.factories import OrganizationFactory
from apps.api.models import API_KEY_PREFIX, APIKey, APIRequest

pytestmark = pytest.mark.django_db


def test_create_key_returns_the_plaintext_once():
    organization = OrganizationFactory()

    key, plaintext = APIKey.create_key(organization=organization, name="CI")

    assert plaintext.startswith(API_KEY_PREFIX)
    assert len(plaintext) > 40
    assert key.prefix == plaintext[:12]
    assert key.is_active
    assert key.last_used_at is None


def test_create_key_stores_only_the_hash():
    organization = OrganizationFactory()

    key, plaintext = APIKey.create_key(organization=organization, name="CI")

    stored = APIKey.objects.get(pk=key.pk)
    assert stored.key_hash == hashlib.sha256(plaintext.encode()).hexdigest()
    # The usable secret is nowhere in the row.
    for field in stored.__dict__.values():
        assert plaintext not in str(field)


def test_authenticate_resolves_the_right_key_and_rejects_the_rest():
    organization = OrganizationFactory()
    key, plaintext = APIKey.create_key(organization=organization, name="CI")

    assert APIKey.authenticate(plaintext).pk == key.pk
    assert APIKey.authenticate(plaintext + "x") is None
    assert APIKey.authenticate("") is None
    assert APIKey.authenticate(None) is None


def test_authenticate_returns_the_keys_own_organization():
    org = OrganizationFactory()
    other = OrganizationFactory()
    key, plaintext = APIKey.create_key(organization=org, name="CI")
    # A key from another organization must not resolve to this org's data.
    APIKey.create_key(organization=other, name="Other")

    resolved = APIKey.authenticate(plaintext)

    assert resolved.organization_id == org.pk


def test_revoked_keys_stop_authenticating():
    organization = OrganizationFactory()
    key, plaintext = APIKey.create_key(organization=organization, name="CI")

    key.revoke()

    assert not key.is_active
    assert key.revoked_at is not None
    assert APIKey.authenticate(plaintext) is None


def test_two_keys_with_the_same_name_are_allowed():
    organization = OrganizationFactory()

    first, _ = APIKey.create_key(organization=organization, name="CI")
    second, _ = APIKey.create_key(organization=organization, name="CI")

    assert first.pk != second.pk


def test_duplicate_hashes_are_rejected_by_the_database():
    organization = OrganizationFactory()
    key, _ = APIKey.create_key(organization=organization, name="CI")

    with pytest.raises(IntegrityError):
        APIKey(
            organization=organization, name="Clone", prefix="aap_x", key_hash=key.key_hash
        ).save()


def test_touch_updates_last_used_at_at_most_once_a_minute():
    organization = OrganizationFactory()
    key, _ = APIKey.create_key(organization=organization, name="CI")

    key.touch()
    first = APIKey.objects.get(pk=key.pk).last_used_at
    assert first is not None

    key.touch()
    second = APIKey.objects.get(pk=key.pk).last_used_at
    assert second == first


def test_api_requests_are_counted_per_key():
    organization = OrganizationFactory()
    key, _ = APIKey.create_key(organization=organization, name="CI")
    other, _ = APIKey.create_key(organization=organization, name="Other")

    APIRequest.objects.create(key=key)
    APIRequest.objects.create(key=key)
    APIRequest.objects.create(key=other)

    assert APIRequest.objects.filter(key=key).count() == 2


def test_keys_are_scoped_to_their_organization_manager():
    org = OrganizationFactory()
    APIKey.create_key(organization=org, name="Mine")

    assert APIKey.objects.for_organization(org).count() == 1
    assert APIKey.objects.for_organization(OrganizationFactory()).count() == 0
