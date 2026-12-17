# ADR 0011: Public API authenticated with hashed API keys

- Status: Accepted
- Date: 2026-12-15
- Deciders: Diego Ayala

## Context

Phase 6 adds a public HTTP API so external systems can trigger workflows and read run status. ADR 0005 restricts the product to session auth ("no JWT in V1") and ADR 0003 requires organization scoping resolved on the server. The webhook endpoint already authenticates per workflow with a token, but that token is stored in plaintext and grants exactly one action; a general API needs credentials that resolve an organization, can be revoked, and can be limited.

Constraints: PostgreSQL only (ADR 0002), no Redis, no new framework, and the API must be off until someone explicitly wants it.

## Decision

Add an `apps/api` app with:

- **`APIKey`**: organization-owned credential. The plaintext (`aap_` + 256 bits from `secrets.token_urlsafe`) exists only in the creation response; the row stores a SHA-256 hash plus a short public `prefix` for display. SHA-256 without a KDF is deliberate: the secret has full entropy, so there is nothing to slow down.
- **Authentication**: `Authorization: Bearer <key>` or `X-API-Key: <key>`, compared by hash lookup. The organization comes from the key (`request.organization = key.organization`), never from a session, header or body, so the middleware's session organization cannot move a request across tenants. Revocation is checked on every request.
- **Endpoints** (JSON only, including 404/405): list workflows, get a workflow definition (with `?version=`), create a run, get a run with its steps.
- **`WorkflowRun.Trigger.API`**: a distinct trigger so API runs are visible in history, and so they are *included* in the existing rate limits — a new trigger would otherwise bypass `rate_limited_triggers` and be unlimited. Per-workflow top `API_RUNS_PER_MINUTE` (0 disables only that top; organization and system caps still apply).
- **Layered limits**: failed authentications per IP (`AuthAttempt` kind `api`), authenticated requests per key (`APIRequest` rows counted in a 60-second window), runs per workflow/organization/system through `start_run`, and AI quotas unchanged (they already run in the worker regardless of trigger).
- **Feature flag**: `API_ENABLED` (default `False`) gates the whole surface with 403, so deployments are inert until enabled.
- **Key management UI** at `/api/keys/`: session-authenticated, org-scoped, renders the new secret once in the same response (never in a session message), revocation via POST+CSRF.

## Alternatives considered

- **JWT/session tokens for machines.** Revocation and key listing become custom work; ADR 0005 explicitly avoided JWT in V1.
- **Reuse the webhook token.** Plaintext, one action, no revocation history, and it lives on `Workflow` rather than the organization.
- **Django REST Framework.** Serializer/auth machinery for four endpoints; adds a dependency the project has deliberately avoided.
- **Plaintext key storage (like `webhook_token`).** Simpler, but every read of the table (admin, backups, logs) becomes a credential leak. Hashing costs one SHA-256.
- **Read/write scopes per key.** Deferred: roles are unused anywhere in the product today, and scopes would be the first authorization layer with no second consumer yet.
- **Rate limits in memory.** Rejected with the rest of the project: no Redis, and restarts would reset budgets.

## Consequences

- One place (`require_api_key`) owns authentication, and it runs the failure limit before hashing and the per-key budget before the view.
- A lost key cannot be recovered — only revoked and re-created; that is the intended trade-off of showing the secret once.
- The admin hides `key_hash`; the response never echoes the secret, and a test asserts it appears in neither responses nor logs.
- Adding scopes, key rotation or per-endpoint permissions means extending `APIKey` (and probably `Membership.Role`, still unused) in a later ADR.
