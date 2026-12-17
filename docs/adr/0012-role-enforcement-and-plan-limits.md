# ADR 0012: Role enforcement and plan-based limits without a payment provider

- Status: Accepted
- Date: 2026-12-17
- Deciders: Diego Ayala

## Context

`Membership.Role` (`owner`/`member`) has existed since ADR 0003, but nothing ever read it: every private view only checked `@login_required` plus organization scoping, so any active member could revoke API keys, change schedules, or manage members. There was also no billing at all — every quota was a global Django setting read at ~15 enforcement sites, and `Organization` had no plan field.

Phase 6 scope approved by the product owner: **billing foundation without a payment provider**, **role enforcement plus a Members page**, and **invitations by link** (no SMTP). A real payment integration (Stripe or similar) was explicitly not selected: it needs a new dependency, an external service with real cost, secrets per environment, and its own ADR.

## Decision

**Roles — one authorization layer.**

- `CurrentOrganizationMiddleware` now resolves the *membership* (not just the organization) and exposes it as `request.membership`; `request.organization` is unchanged for existing views.
- `apps/core/permissions.py` owns the only role check in the product: `is_owner(request)` and the `owner_required` decorator (403 for members, redirect to the dashboard without an active membership; anonymous users still hit `@login_required` first and are redirected to login).
- Owner-only: API key management, schedule changes, the Members page and the Billing page. Members keep every capability they had before (create/run workflows, retry runs). The navigation renders owner-only links only for owners.

**Membership management and invitations.**

- `/accounts/members/` (owner-only) lists members and pending invitations; all writes go through a single `POST /accounts/members/action/` with CSRF, dispatched by an `action` field (same shape as the API keys page).
- Every write is scoped by the organization in the query itself; an id from another organization answers 404, so membership ids cannot be probed across tenants.
- Business rules: nobody changes their own role, nobody deactivates themselves, and an organization always keeps at least one active owner.
- `MembershipInvitation` is a single-use, expiring (7 days) link: `secrets.token_urlsafe(32)`, shown exactly once in the response that creates it (the API key pattern), capped at 25 pending invitations per organization. Acceptance requires an authenticated user whose email matches the invitation, and is a **POST** — a GET only renders the confirmation page, so an embedded image or link cannot silently add a signed-in user to an attacker's organization. `select_for_update` on the invitation row prevents a double accept.

**Plans — one limit-resolution layer.**

- `Organization.plan` (`free`/`pro`, default `free`) plus `apps/accounts/plans.py`: `PLAN_LIMITS` holds per-tier overrides, `get_limit(name, organization)` returns the plan override when the tier defines the name and otherwise falls back to the Django setting.
- All per-organization limits now resolve through `get_limit` (run rate limits, AI daily runs/tokens/concurrency, API requests per minute, retries per minute, retention). Global limits (system run rate, global AI token budget, provider model/timeouts) stay as settings because they are not per-tenant.
- The free tier has no entry in `PLAN_LIMITS`, so it *is* the settings: deployments keep configuring it with env vars and existing tests that override a setting keep working.
- `/accounts/billing/` (owner-only) shows the plan, this month's usage (runs, AI tokens, active members) and the effective limits. The plan itself is editable **only in the Django admin**: with no payment provider, a self-serve switch would be a free way to raise one's own AI budget.

## Alternatives considered

- **Stripe (or any payment provider).** Rejected for this delivery: new dependency, external service, real money, secrets and webhooks, plus an ADR of its own. It becomes a later ADR that replaces the "assigned by an admin" rule.
- **Self-serve plan switching in the UI.** Rejected: `PRO` raises AI quotas, so it would be a free cost escalation with no payment behind it.
- **Plan overrides as a ceiling (`min(setting, plan)`).** Rejected: `PRO` values are intentionally higher than the settings, so a ceiling would make every upgrade a no-op.
- **Django's permission framework / per-object permissions.** Rejected: one boolean distinction (owner vs member) does not justify `Permission`, `Group` and migrations for every model.
- **Invitations by email.** Rejected for V1: there is no SMTP or email provider, and adding one is an external service. The owner copies the link.
- **Hashed invitation tokens (as with API keys).** Deferred: the token is displayed once, but it is stored like the existing `webhook_token` so an owner can still recover a pending invitation. If invitation links ever become long-lived or high-privilege, hash them.
- **Checking roles inside each view.** Rejected in favor of one decorator: scattered `if membership.role == ...` checks are exactly how the role field ended up unenforced.

## Consequences

- Every new owner-only view must be decorated with `@owner_required`; the role lives in the middleware, so no extra query is needed.
- **A limit read directly from `settings` bypasses plans.** Any new enforcement site must call `get_limit(name, organization)`, or a `PRO` organization silently keeps the free value. The billing page is the single place where effective values are displayed.
- Changing a plan changes real AI spend; until payments exist, only staff can do it, and the AI quotas themselves remain the hard stop.
- The last-owner guard is mostly unreachable today (an owner cannot act on themselves, and the actor is always an owner), but it protects future flows such as an admin demoting users.
- Invitation links are bearer secrets shown once: losing one means revoking and re-creating it, because there is no email to resend.
