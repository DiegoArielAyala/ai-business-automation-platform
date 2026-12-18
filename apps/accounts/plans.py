"""Plan-based limits (phase 6 billing foundation, no payment provider).

Every quota in this project used to be a global Django setting read at the
enforcement site. With plans, an organization needs its own value for the same
name, so all per-organization limits are resolved here instead:

* a plan override (``PLAN_LIMITS``) wins when the tier defines the name;
* otherwise the Django setting applies, which is how the free tier and every
  existing test that overrides a setting keep working.

Global limits (system-wide run rate, global AI token budget, provider model and
timeouts) are deliberately absent: they are not per-organization.

Changing a plan changes real AI spend, so plans are only editable by staff in
the Django admin until a payment provider exists.
"""

from django.conf import settings

from .models import Organization

# Per-tier overrides. Only values that differ from the deployment settings are
# listed; the free tier has no entry, so it always follows the settings.
PLAN_LIMITS: dict[str, dict[str, int]] = {
    Organization.Plan.PRO: {
        "MANUAL_RUNS_PER_MINUTE": 30,
        "WEBHOOK_RUNS_PER_MINUTE": 30,
        "API_RUNS_PER_MINUTE": 30,
        "ORG_RUNS_PER_MINUTE": 90,
        "AI_ORG_DAILY_RUN_LIMIT": 500,
        "AI_ORG_DAILY_TOKEN_LIMIT": 200_000,
        "AI_ORG_CONCURRENCY_LIMIT": 4,
        "API_REQUESTS_PER_MINUTE": 300,
        "RUN_RETENTION_DAYS": 90,
        "DOC_ORG_MAX_COUNT": 200,
    },
}

# Limits shown on the billing page, in display order: (setting, label).
PLAN_SETTINGS: list[tuple[str, str]] = [
    ("ORG_RUNS_PER_MINUTE", "Runs per minute (organization)"),
    ("MANUAL_RUNS_PER_MINUTE", "Manual runs per minute (workflow)"),
    ("WEBHOOK_RUNS_PER_MINUTE", "Webhook runs per minute (workflow)"),
    ("API_RUNS_PER_MINUTE", "API runs per minute (workflow)"),
    ("API_REQUESTS_PER_MINUTE", "API requests per minute"),
    ("AI_ORG_DAILY_RUN_LIMIT", "AI runs per day"),
    ("AI_ORG_DAILY_TOKEN_LIMIT", "AI tokens per day"),
    ("AI_ORG_CONCURRENCY_LIMIT", "Concurrent AI steps"),
    ("RUN_RETENTION_DAYS", "Run history retention (days)"),
]


def get_limit(name: str, organization=None, default: int = 0) -> int:
    """Return the effective value of ``name`` for ``organization``.

    ``default`` mirrors ``getattr(settings, name, default)`` so call sites keep
    their previous fallback when a setting is not defined.
    """
    if organization is not None:
        overrides = PLAN_LIMITS.get(getattr(organization, "plan", Organization.Plan.FREE), {})
        if name in overrides:
            return int(overrides[name])
    return int(getattr(settings, name, default))


def effective_limits(organization) -> list[dict]:
    """Resolve ``PLAN_SETTINGS`` for the billing page."""
    return [
        {"name": name, "label": label, "value": get_limit(name, organization)}
        for name, label in PLAN_SETTINGS
    ]
