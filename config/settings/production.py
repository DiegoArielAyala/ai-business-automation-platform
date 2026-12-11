"""Production settings."""

from .base import *  # noqa: F403

DEBUG = False
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = False
STORAGES = {"staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"}}

# Fail closed: production/demo never delivers to arbitrary hosts. Configure
# OUTBOUND_ALLOWED_HOSTS (e.g. hooks.slack.com) before enabling deliveries.
OUTBOUND_REQUIRE_ALLOWLIST = True
