"""Per-key request rate limiting for the public API.

DB-backed like every other limit in this project (ADR 0002: PostgreSQL only,
no Redis). Each authenticated request writes one ``APIRequest`` row for its
key; the count inside the last minute is compared against
``API_REQUESTS_PER_MINUTE``.

Rows are pruned per key when recording, so a key's table stays bounded by its
own traffic (roughly ten windows) without a cleanup job. Reads that never
authenticate never reach this code.
"""

from datetime import timedelta

from django.utils import timezone

from apps.accounts.plans import get_limit
from apps.accounts.ratelimit import RateLimited

from .models import APIRequest

REQUEST_WINDOW = timedelta(seconds=60)
# Keep this a multiple of the window so pruning never races the count.
PRUNE_AFTER = REQUEST_WINDOW * 10


def check_api_request_rate_limit(*, key) -> None:
    """Raise ``RateLimited`` when the key exceeded its per-minute budget."""
    limit = get_limit("API_REQUESTS_PER_MINUTE", key.organization)
    if limit <= 0:
        return
    recent = APIRequest.objects.filter(
        key=key, created_at__gte=timezone.now() - REQUEST_WINDOW
    ).count()
    if recent >= limit:
        raise RateLimited(int(REQUEST_WINDOW.total_seconds()))


def record_api_request(*, key) -> None:
    APIRequest.objects.create(key=key)
    APIRequest.objects.filter(key=key, created_at__lt=timezone.now() - PRUNE_AFTER).delete()
