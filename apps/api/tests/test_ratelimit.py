"""Per-key request rate limiting tests for the public API."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.ratelimit import RateLimited
from apps.api.models import APIRequest
from apps.api.ratelimit import check_api_request_rate_limit, record_api_request
from apps.api.tests.factories import APIKeyFactory

pytestmark = pytest.mark.django_db


def test_requests_are_limited_per_key(settings):
    settings.API_REQUESTS_PER_MINUTE = 3
    key = APIKeyFactory()

    for _ in range(3):
        record_api_request(key=key)

    with pytest.raises(RateLimited) as exc:
        check_api_request_rate_limit(key=key)
    assert exc.value.retry_after_seconds == 60

    # Another key keeps its own budget.
    check_api_request_rate_limit(key=APIKeyFactory())


def test_one_request_over_the_limit_is_enough_to_block(settings):
    settings.API_REQUESTS_PER_MINUTE = 1
    key = APIKeyFactory()

    check_api_request_rate_limit(key=key)  # empty window: allowed
    record_api_request(key=key)

    with pytest.raises(RateLimited):
        check_api_request_rate_limit(key=key)


def test_requests_outside_the_window_do_not_count(settings):
    settings.API_REQUESTS_PER_MINUTE = 2
    key = APIKeyFactory()

    for _ in range(2):
        record_api_request(key=key)
    APIRequest.objects.filter(key=key).update(created_at=timezone.now() - timedelta(seconds=61))

    check_api_request_rate_limit(key=key)


def test_zero_disables_the_limit(settings):
    settings.API_REQUESTS_PER_MINUTE = 0
    key = APIKeyFactory()

    for _ in range(50):
        record_api_request(key=key)

    check_api_request_rate_limit(key=key)


def test_old_rows_are_pruned_per_key(settings):
    key = APIKeyFactory()
    stale = APIRequest.objects.create(key=key)
    APIRequest.objects.filter(pk=stale.pk).update(created_at=timezone.now() - timedelta(minutes=30))

    record_api_request(key=key)

    assert not APIRequest.objects.filter(pk=stale.pk).exists()
    assert APIRequest.objects.filter(key=key).count() == 1


def test_pruning_keeps_other_keys_rows(settings):
    key = APIKeyFactory()
    other = APIKeyFactory()
    other_row = APIRequest.objects.create(key=other)

    record_api_request(key=key)

    assert APIRequest.objects.filter(pk=other_row.pk).exists()
