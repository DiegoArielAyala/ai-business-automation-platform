"""Production settings."""

from .base import *  # noqa: F403

DEBUG = False
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = False
STORAGES = {"staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"}}

# Structured logs for the platform's log viewer.
LOGGING = build_logging_config(json_output=True, level=LOG_LEVEL)  # noqa: F405

# Behind the reverse proxy (Caddy/nginx) the client IP arrives in
# X-Forwarded-For; needed for auth rate limiting to key on real clients.
TRUST_X_FORWARDED_FOR = True  # noqa: F405

# Fail closed: production/demo never delivers to arbitrary hosts. Configure
# OUTBOUND_ALLOWED_HOSTS (e.g. hooks.slack.com) before enabling deliveries.
OUTBOUND_REQUIRE_ALLOWLIST = True
