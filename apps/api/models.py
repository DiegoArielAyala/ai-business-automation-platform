"""API keys and per-key request counters for the public API (phase 6).

Security model:

- The plaintext key exists only in the response that creates it. What is stored
  is a SHA-256 hash plus a short public ``prefix`` for display, so a database
  dump or an admin list never contains usable credentials.
- Keys are high-entropy (256 bits from ``secrets.token_urlsafe``), so a plain
  SHA-256 is enough: brute force is infeasible and there is nothing to slow
  down with a password KDF.
- Authentication resolves the organization **from the key**, never from a
  client-supplied header or session, which keeps tenant isolation server-side.
- Revocation is immediate: ``revoked_at`` is checked on every request.
"""

import hashlib
import secrets

from django.db import models
from django.utils import timezone

from apps.core.models import TenantModel, TimeStampedModel

API_KEY_PREFIX = "aap_"
# Public fragment shown in the UI: prefix plus enough characters to identify a
# key. It is not a secret and is never used to authenticate.
API_KEY_DISPLAY_CHARS = 12


class APIKey(TenantModel):
    """One organization-scoped credential for the public API."""

    name = models.CharField(max_length=100)
    prefix = models.CharField(max_length=20)
    key_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="api_keys",
    )
    # Best-effort audit fields, updated at most once per minute per key.
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.prefix})"

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    @staticmethod
    def hash_key(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @classmethod
    def create_key(cls, *, organization, name, created_by=None):
        """Create a key and return ``(row, plaintext)``.

        The plaintext is returned once and must only be shown to the user in
        the response that created it — never stored, logged or re-rendered.
        """
        plaintext = API_KEY_PREFIX + secrets.token_urlsafe(32)
        key = cls(
            organization=organization,
            name=name,
            prefix=plaintext[:API_KEY_DISPLAY_CHARS],
            key_hash=cls.hash_key(plaintext),
            created_by=created_by,
        )
        key.full_clean()
        key.save()
        return key, plaintext

    @classmethod
    def authenticate(cls, presented: str | None):
        """Resolve an active key from the presented secret, or ``None``.

        The lookup is by hash, so the secret never leaves the request path and
        a wrong key cannot match through a partial comparison.
        """
        if not presented:
            return None
        return (
            cls.objects.select_related("organization")
            .filter(key_hash=cls.hash_key(presented), revoked_at__isnull=True)
            .first()
        )

    def revoke(self) -> None:
        self.revoked_at = timezone.now()
        self.save(update_fields=["revoked_at"])

    def touch(self) -> None:
        """Record usage, at most once a minute, to avoid a write per request."""
        now = timezone.now()
        if self.last_used_at is None or (now - self.last_used_at).total_seconds() >= 60:
            type(self).objects.filter(pk=self.pk).update(last_used_at=now)
            self.last_used_at = now


class APIRequest(TimeStampedModel):
    """One authenticated API request, counted for the per-key rate limit.

    Not tenant-owned: rows hang off the key, which already belongs to exactly
    one organization, and every query filters by ``key``. Rows are pruned
    opportunistically when recording (same approach as ``AuthAttempt``).
    """

    key = models.ForeignKey(APIKey, on_delete=models.CASCADE, related_name="requests")

    class Meta:
        indexes = [models.Index(fields=["key", "created_at"], name="apikeyrequest_key_idx")]
        ordering = ["-created_at"]

    def __str__(self):
        return f"request for key {self.key_id}"
