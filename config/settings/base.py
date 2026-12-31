"""Base settings shared by all environments."""

from pathlib import Path

import environ

from config.logging import build_logging_config

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    DJANGO_SECRET_KEY=(str, "dev-only-change-me"),
)

# Local `.env` support (copied from `.env.example` by `make setup`). Values are
# only read when the variable is not already set, so real environment variables
# used in deploy/CI always take precedence. The file itself is gitignored.
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    env.read_env(_env_file)

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

LOCAL_APPS = [
    "apps.core",
    "apps.accounts",
    "apps.workflows",
    "apps.executions",
    "apps.ai",
    "apps.api",
    "apps.documents",
]

INSTALLED_APPS = DJANGO_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.CurrentOrganizationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")

DATABASES = {"default": env.db("DATABASE_URL", default="postgres://app:app@localhost:5433/app")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

# AI. "fake" keeps tests and local development deterministic and free.
AI_PROVIDER = env("AI_PROVIDER", default="fake")
# Real provider (phase 4). Used only when AI_PROVIDER=gemini, and the key must
# be present in the environment (never in the repo).
GEMINI_API_KEY = env("GEMINI_API_KEY", default="")
GEMINI_MODEL = env("GEMINI_MODEL", default="gemini-3.5-flash-lite")
AI_MAX_INPUT_CHARS = env.int("AI_MAX_INPUT_CHARS", default=4000)
AI_MAX_OUTPUT_TOKENS = env.int("AI_MAX_OUTPUT_TOKENS", default=500)
AI_ORG_DAILY_RUN_LIMIT = env.int("AI_ORG_DAILY_RUN_LIMIT", default=100)
AI_ORG_DAILY_TOKEN_LIMIT = env.int("AI_ORG_DAILY_TOKEN_LIMIT", default=50000)
AI_GLOBAL_DAILY_TOKEN_LIMIT = env.int("AI_GLOBAL_DAILY_TOKEN_LIMIT", default=200000)
AI_ORG_CONCURRENCY_LIMIT = env.int("AI_ORG_CONCURRENCY_LIMIT", default=2)
# Hard cap on the serialized AI response stored per step (bytes of JSON text).
AI_MAX_OUTPUT_CHARS = env.int("AI_MAX_OUTPUT_CHARS", default=16000)
# Wall-clock limit for one provider call; the worker watchdog enforces it.
AI_TIMEOUT_SECONDS = env.float("AI_TIMEOUT_SECONDS", default=20.0)

# Run creation rate limits (best-effort, enforced atomically per workflow lock).
MANUAL_RUNS_PER_MINUTE = env.int("MANUAL_RUNS_PER_MINUTE", default=10)
WEBHOOK_RUNS_PER_MINUTE = env.int("WEBHOOK_RUNS_PER_MINUTE", default=10)
ORG_RUNS_PER_MINUTE = env.int("ORG_RUNS_PER_MINUTE", default=30)
# System-wide hard cap across all organizations (0 disables it).
SYSTEM_RUNS_PER_MINUTE = env.int("SYSTEM_RUNS_PER_MINUTE", default=120)
# Manual retry of failed runs (per organization, per minute).
RUN_RETRIES_PER_MINUTE = env.int("RUN_RETRIES_PER_MINUTE", default=5)

# Retention: runs (and their steps/usage records) older than this are purged by
# the ``purge_old_runs`` command. 0 disables purging.
RUN_RETENTION_DAYS = env.int("RUN_RETENTION_DAYS", default=30)

# Worker. A lease must outlive the slowest step; otherwise a live worker can be
# mistaken for a dead one and the step can be executed twice.
WORKER_LEASE_SECONDS = env.int("WORKER_LEASE_SECONDS", default=300)
# How often a worker extends the lease of the step it is executing. Keep this
# well below WORKER_LEASE_SECONDS (0 disables the heartbeat).
WORKER_HEARTBEAT_SECONDS = env.float("WORKER_HEARTBEAT_SECONDS", default=60)
WORKER_ID = env("WORKER_ID", default="")

# Outbound URL policy (SSRF). Private/local targets are always blocked except
# link-local/metadata. The allowlist limits which public hosts may be called;
# OUTBOUND_REQUIRE_ALLOWLIST makes an empty allowlist deny everything (enabled
# in production). Private networks are only reachable when explicitly allowed
# (local development against fake local services).
OUTBOUND_ALLOWED_HOSTS = env.list("OUTBOUND_ALLOWED_HOSTS", default=[])
OUTBOUND_REQUIRE_ALLOWLIST = env.bool("OUTBOUND_REQUIRE_ALLOWLIST", default=False)
OUTBOUND_ALLOW_PRIVATE_NETWORKS = env.bool("OUTBOUND_ALLOW_PRIVATE_NETWORKS", default=False)

# Auth abuse protection (DB-backed; see apps/accounts/ratelimit.py).
AUTH_LOGIN_MAX_ATTEMPTS = env.int("AUTH_LOGIN_MAX_ATTEMPTS", default=5)
AUTH_SIGNUP_MAX_ATTEMPTS = env.int("AUTH_SIGNUP_MAX_ATTEMPTS", default=10)
AUTH_RATE_LIMIT_WINDOW_SECONDS = env.int("AUTH_RATE_LIMIT_WINDOW_SECONDS", default=900)
# Only enable behind a trusted reverse proxy that sets X-Forwarded-For.
TRUST_X_FORWARDED_FOR = env.bool("TRUST_X_FORWARDED_FOR", default=False)

# Public API with API keys (phase 6). Off by default: enabling it is an
# explicit deployment decision (see docs/adr/0011).
API_ENABLED = env.bool("API_ENABLED", default=False)
# Authenticated requests per key per minute (reads and run creation).
API_REQUESTS_PER_MINUTE = env.int("API_REQUESTS_PER_MINUTE", default=60)
# Failed API authentications per client IP inside AUTH_RATE_LIMIT_WINDOW_SECONDS.
API_AUTH_MAX_ATTEMPTS = env.int("API_AUTH_MAX_ATTEMPTS", default=30)
# Runs created through the API, per workflow per minute.
API_RUNS_PER_MINUTE = env.int("API_RUNS_PER_MINUTE", default=10)

# Documents and retrieval (phase 6 RAG, ADR 0013). Text is stored in
# PostgreSQL — there is no media/ directory and no embedding provider.
DOC_MAX_FILE_BYTES = env.int("DOC_MAX_FILE_BYTES", default=512_000)
# Documents per organization (resolved through apps.accounts.plans.get_limit,
# so a plan can raise it).
DOC_ORG_MAX_COUNT = env.int("DOC_ORG_MAX_COUNT", default=50)
DOC_MAX_CHUNKS = env.int("DOC_MAX_CHUNKS", default=200)
DOC_CHUNK_MAX_CHARS = env.int("DOC_CHUNK_MAX_CHARS", default=1500)
# Characters one retrieve step may return. Keep RETRIEVE_MAX_CHARS plus the
# prompt and the run input below AI_MAX_INPUT_CHARS, or the AI step is blocked.
RETRIEVE_MAX_CHARS = env.int("RETRIEVE_MAX_CHARS", default=2000)

LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"
LOGIN_URL = "accounts:login"

SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

# Logging: plain text locally, one JSON object per line in production/demo.
# LOG_FORMAT is normally set by local.py/production.py; LOG_LEVEL tunes noise.
LOG_LEVEL = env("LOG_LEVEL", default="INFO")
LOGGING = build_logging_config(json_output=False, level=LOG_LEVEL)
