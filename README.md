# AI Business Automation Platform

A SaaS platform to automate business processes with integrations, workflows, and AI.

> Status: Phases 1-5 complete in code (foundation, workflows, execution engine, AI controls, hardening/deploy) and committed. Phase 4 closed (Gemini behind `AIProvider` + manual smoke test) and phase 6 in progress (manual retries, interval schedules, conditional branching). Not deployed yet. The first vertical will be lead triage.

## What it does (V1)

1. A lead arrives through a webhook or a manual run.
2. An AI step classifies it and extracts structured fields.
3. The result is sent to Slack or a generic HTTP endpoint.
4. Every run and step is recorded for debugging and audit.

## Current capabilities

- Email/password authentication with a custom user model.
- Organization created at signup; the first user is the owner.
- Row-level tenancy with explicit organization scoping.
- Session-based active organization resolved against a valid membership on every request.
- Linear workflow creation (AI step followed by Slack or HTTP) with immutable, validated versions.
- Workflow list and read-only detail views showing the stored definition.
- Execution records pinned to the exact workflow version, with one row per step.
- PostgreSQL-backed step worker: ordered step claiming with `FOR UPDATE SKIP LOCKED`, leases with heartbeat, crash recovery, fencing tokens, AI execution, Slack/HTTP delivery, and exponential-backoff retries.
- Provider-agnostic AI layer with a deterministic `FakeAIProvider`; `GeminiAIProvider` behind the same interface, off by default and enabled only with `AI_PROVIDER=gemini` plus `GEMINI_API_KEY`.
- Health endpoint at `/health/`, structured JSON logs in production.
- Data retention (`purge_old_runs`) and auth rate limiting (login/signup).
- Manual retry of failed runs (requeues only the failed steps, org-scoped with per-run and per-minute limits).
- Interval schedules per workflow, created by the worker loop with `SKIP LOCKED` claim and rate-limit backoff.
- Conditional steps: any step can declare a bounded `when` condition (dot path over run input or previous step outputs, fixed operators); the worker skips the step when it does not hold, and a skipped AI step never calls the provider or consumes quota.
- Read-only visual canvas (`workflows/<id>/canvas/`) that renders a published version as server-side SVG: one node per step with type, detail and conditions, plus a version selector.
- Public JSON API (`/api/v1/`) authenticated with hashed, revocable API keys managed at `/api/keys/`; disabled until `API_ENABLED=True`, org-scoped by the key itself, and rate limited per IP, per key and per workflow.
- Owner/member role enforcement with a Members page (change role, deactivate, expiring single-use invitation links) and plan-based limits behind a Billing page — no payment provider.
- Document uploads (`.txt`, `.md`, `.csv`, `.json`) stored as text in PostgreSQL, chunked and searched with full-text search; a `retrieve` workflow step feeds the matches to the next AI step.
- Post-deploy smoke test (`manage.py smoke_test`) with synthetic data.
- Portable Docker deploy (web + worker + Postgres + Caddy/TLS); runbook in `docs/deploy.md`.
- Minimal responsive UI with Tailwind CSS.
- Test suite and GitHub Actions CI.

## Stack

- Python 3.12, Django 5.2 LTS
- PostgreSQL 16
- Django templates, Tailwind CSS (standalone CLI, no Node)
- Pytest, Ruff, GitHub Actions
- Docker Compose for local PostgreSQL only
- uv for the Python environment and lockfile

## Requirements

- Docker and Docker Compose
- `make`
- `uv` (installed at user level; it does not modify the system Python)

## Quickstart

```bash
make setup      # create .venv, install dependencies, copy .env
make db         # start PostgreSQL on localhost:5433
make migrate    # apply migrations
make run        # http://127.0.0.1:8000
make worker     # in a second terminal: execute pending workflow steps
```

Open `http://127.0.0.1:8000/accounts/signup/` to create the first user and organization.

### Common commands

```bash
make test       # run the test suite
make lint       # ruff check + format check
make format     # auto-fix style
make css        # download Tailwind CLI if needed and rebuild static/css/app.css
make worker     # run the background step worker
make shell      # Django shell
```

Run a single worker tick with `.venv/bin/python manage.py run_worker --once`; this is useful for debugging and is what the command test exercises.

The Tailwind binary lives in `bin/` and is not committed. The generated `static/css/app.css` is committed so the UI works after a clone; run `make css` after changing templates or styles.

## Tenancy and security model

Isolation is a security boundary, not a UI concern.

- The client never chooses an `organization_id`. Signup creates the organization server-side.
- `session["active_organization_id"]` is only a hint.
- On every request, the middleware verifies that the authenticated user still has an active `Membership` in that organization.
- If the session is stale or tampered with, the middleware falls back to another active membership or clears the session.
- Reads and writes go through services that receive the resolved organization and filter by it explicitly.
- Cross-organization access is covered by tests at the middleware, view, and service levels.

The deliberate trade-off is explicitness over hidden ORM magic. A missing filter is a bug; tests and code review are the safety net. PostgreSQL Row-Level Security can be added later as defense in depth without changing the data model.

## Workflow schema versioning

Workflows are stored as immutable, validated versions (ADR 0004):

- `Workflow` holds identity.
- `WorkflowVersion` holds an immutable JSONB definition with a `schema_version`.
- A `WorkflowRun` references the exact version it executed.
- Adding an optional field with a default (like `when`) keeps `schema_version` valid for old definitions; a breaking change bumps it and adds a pure, tested migrator that upcasts old versions in memory. Published versions are never rewritten.
- Old runs remain reproducible even after the runtime schema evolves.

## Step execution and retries

A small worker process runs in the same codebase; there is no Redis or Celery in V1.

- The queue is the `step_runs` table. Workers claim one eligible step at a time with `SELECT ... FOR UPDATE SKIP LOCKED`, so several workers can poll without blocking each other.
- Steps run in order: a step is claimable only after every earlier step in its run is `SUCCEEDED` or `SKIPPED`.
- AI steps call the configured provider. Slack steps post a JSON `{"text": ...}` message to an incoming webhook. HTTP steps send a request to the configured URL.
- A failed step is retried up to 3 attempts with exponential backoff (`2s`, `4s`). After the last attempt it becomes `FAILED` and the run fails.
- Before executing a step, the worker evaluates its `when` conditions (AND). If any fails, the step is marked `SKIPPED` without executing — no provider call, no delivery, no attempt consumed. A run with skipped steps finishes as `partial`.
- Run and step state (`attempts`, `next_attempt_at`, timestamps, output, error) is persisted for debugging and audit.

### Leases, crash recovery, and concurrency

- Claiming a step sets `lease_id`, `leased_until`, and `worker_id`. The lease is a crash detector; `lease_id` is a fencing token.
- Before claiming new work, the worker recovers `RUNNING` steps whose lease expired. It requeues them with backoff, or marks them `FAILED` if the last attempt was already used.
- Completion and failure updates are conditional on `status=RUNNING` and the current `lease_id`. A stalled worker that wakes up after its lease was reclaimed cannot overwrite the new worker's result.
- A heartbeat thread renews `leased_until` every `WORKER_HEARTBEAT_SECONDS` (default 60, capped at a third of the lease) while the step runs, and stops before the step is finalized. Renewal is fenced by `lease_id`, so a worker that lost its lease cannot extend it.
- `WORKER_LEASE_SECONDS` defaults to 300; `WORKER_HEARTBEAT_SECONDS` defaults to 60. Set `WORKER_ID` to name a worker; otherwise it uses hostname, PID, and a random suffix. Start several `make worker` processes to scale horizontally; they coordinate through the database.
- Idempotency is at-least-once: the HTTP idempotency key stays stable across retries, but receivers must deduplicate. Slack incoming webhooks do not offer a deduplication key.

### Delivery contract

- Templates use `$name` placeholders, not Python `{}` formatting, so JSON bodies stay readable. Available values are the run input and the latest AI output flattened, plus `$run_id`, `$input`, and `$output`. Use `$$` for a literal dollar sign.
- Slack: `message_template` is rendered and sent as `{"text": "<message>"}`.
- HTTP: if `body_template` is set it is rendered and sent as the request body with a text content type. If it is empty, the body is the JSON envelope `{"run_id": ..., "input": ..., "output": ...}`. `headers` from the workflow definition override defaults.
- HTTP requests include `Idempotency-Key: step-run-<id>` if the workflow did not set one. Receivers should deduplicate on it.
- Outbound requests time out after 10 seconds. The response status and a truncated body are stored on the step.

### Storage limits and log hygiene

- Webhook payloads and manual run input are capped at 10 KB (`MAX_MANUAL_INPUT_BYTES`).
- Stored HTTP response bodies are truncated to 2000 chars (`MAX_RESPONSE_BODY`).
- Stored/logged step errors are truncated to 2000 chars (`MAX_STEP_ERROR_CHARS`); AI usage errors to 500.
- Serialized AI output is rejected above `AI_MAX_OUTPUT_CHARS` (default 16000) instead of being stored.
- Error messages and worker logs only keep the URL origin (`redact_url`): path, query, and fragments — where Slack tokens and API keys live — are replaced with `<redacted>`.

Known limitations: the heartbeat relies on a live DB connection and the worker process; a pause longer than `WORKER_LEASE_SECONDS` (e.g. process frozen or network partition) can still let the step be reclaimed and executed twice. Delivery is at-least-once: a crash after the external call but before the step is marked `SUCCEEDED` can resend it.

### Outbound URL policy (SSRF)

Every HTTP/Slack URL is validated twice: when the workflow version is saved and again right before the request is sent (see ADR 0008).

- Only `http`/`https`, no embedded credentials, redirects are not followed.
- `localhost`, `*.local`, `metadata*` hostnames and link-local/metadata IPs are always blocked.
- Private/loopback/reserved addresses are blocked by default; `OUTBOUND_ALLOW_PRIVATE_NETWORKS=True` re-enables them for local development only (metadata stays blocked).
- `OUTBOUND_ALLOWED_HOSTS` is an allowlist of public hosts (exact host or subdomain). When non-empty, any other host is rejected.
- Production settings force `OUTBOUND_REQUIRE_ALLOWLIST=True`: with an empty allowlist every delivery is denied (fail closed). Configure `OUTBOUND_ALLOWED_HOSTS=hooks.slack.com,...` before demo/prod.
- Residual risk: DNS rebinding (TOCTOU between validation and connection) is mitigated by re-resolving at delivery but not fully eliminated.

## AI provider

The execution code depends on a small provider interface, not on a vendor SDK.

- `FakeAIProvider` is the default for tests and local development. It is deterministic, free, and requires no key.
- `GeminiAIProvider` is the real adapter (Google Gen AI SDK, `google-genai`). It is registered in the same registry and never reachable unless `AI_PROVIDER=gemini` **and** `GEMINI_API_KEY` are set; without a key it raises `ImproperlyConfigured`.
- Configuration lives in `.env` (loaded by settings; real environment variables always win): `AI_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-3.5-flash-lite`).
- Requests use JSON response mode, the shared input/output/timeout limits, and one repair attempt when a reply is not a valid JSON object (ADR 0006).
- Vendor errors are bounded and redacted: the API key never appears in logs, responses, or usage records.
- No local model runtime is required.

### Manual smoke test (real provider)

One real call with synthetic data and small limits, run by hand (never by CI):

```bash
python manage.py ai_smoke                          # defaults: GEMINI_MODEL, 200 output tokens
python manage.py ai_smoke --max-output-tokens 120  # stricter cap
```

It prints the parsed output plus provider/model/tokens/latency, exits non-zero on failure, and never prints the key. Local development keeps `AI_PROVIDER=fake`, so normal `make test` and `make run` never spend quota.

### AI consumption controls

Every AI call passes through preflight checks before the provider is contacted, and each call is recorded in `AIUsageRecord` (organization, run, provider, model, tokens, status):

- Input size (`AI_MAX_INPUT_CHARS`) and output size (`AI_MAX_OUTPUT_TOKENS`, `AI_MAX_OUTPUT_CHARS` for the stored response).
- Daily quotas per organization (`AI_ORG_DAILY_RUN_LIMIT`, `AI_ORG_DAILY_TOKEN_LIMIT`) and globally (`AI_GLOBAL_DAILY_TOKEN_LIMIT`).
- Concurrency per organization (`AI_ORG_CONCURRENCY_LIMIT`).
- Wall-clock timeout per call (`AI_TIMEOUT_SECONDS`, default 20): the worker stops waiting and fails the step; providers should also honor `AIRequest.timeout_seconds` in their own network call.
- Over-quota or oversized requests are rejected with a `BLOCKED`/`FAILED` usage record; real providers stay disabled unless `AI_PROVIDER` says otherwise.

## Public API (phase 6)

A JSON API for triggering workflows from another system. It is **disabled by default**: set `API_ENABLED=True` to expose it.

**Authentication.** Create a key at `/api/keys/` (shown once, stored as a SHA-256 hash, revocable at any time) and send it on every request:

```
Authorization: Bearer <key>      # or: X-API-Key: <key>
```

The organization is resolved from the key alone, so a request can never cross tenants regardless of sessions or headers.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/workflows/` | List workflows (latest version number) |
| `GET` | `/api/v1/workflows/<id>/?version=N` | Workflow definition of one version (latest by default) |
| `POST` | `/api/v1/workflows/<id>/runs/` | Start a run (`202` + `run_id`), JSON object body ≤ 10 KB |
| `GET` | `/api/v1/runs/<id>/` | Run status, input/output and per-step state |

Errors are always `{"error": "..."}` (401/403/404/405/400/429 with `Retry-After` on 429).

**Limits:** failed authentications per IP (`API_AUTH_MAX_ATTEMPTS`), requests per key per minute (`API_REQUESTS_PER_MINUTE`), runs per workflow (`API_RUNS_PER_MINUTE`) plus the shared organization (`ORG_RUNS_PER_MINUTE`) and system (`SYSTEM_RUNS_PER_MINUTE`) caps — API runs count as `trigger=api` in all of them. AI quotas apply unchanged because they are enforced by the worker. See ADR 0011.

## Members, roles and billing (phase 6)

**Roles.** Every membership is `owner` or `member`, and the role is enforced on the server in `apps/core/permissions.py` (never in the template alone):

- Owners manage API keys, schedules, members and billing. Those navigation links are rendered only for owners, and the views return 403 to members.
- Members keep everything they had before: create, run and retry workflows.
- `/accounts/members/` lists people, changes roles, and deactivates/reactivates memberships. Nobody can change their own role or deactivate themselves, and an organization always keeps at least one active owner. Ids from another organization answer 404.

**Invitations.** An owner creates a single-use link that expires after 7 days (maximum 25 pending per organization). The link is shown exactly once because V1 has no email provider; accepting requires signing in with the invited address and confirming with a `POST`, so an embedded image or link can never add a signed-in user to an organization.

**Billing.** There is no payment provider. `Organization.plan` (`free`/`pro`) selects which limits apply, and `apps/accounts/plans.py` resolves every per-organization limit through `get_limit()`: a plan override wins when the tier defines the name, otherwise the Django setting applies — the settings *are* the free tier. `/accounts/billing/` shows the plan, this month's usage (runs, AI tokens, members) and the effective limits. Only staff can change a plan, in the Django admin, because a self-serve switch would raise the AI budget without any payment behind it. Any new limit must be read with `get_limit()`, or it silently ignores plans. See ADR 0012.

## Documents and retrieval (phase 6)

**Uploads.** `/documents/` accepts plain text only — `.txt`, `.md`, `.csv`, `.json` (extension allowlist, `DOC_MAX_FILE_BYTES` = 512 KB, strict UTF-8, NUL bytes rejected, `DOC_ORG_MAX_COUNT` per organization through `get_limit()`). The stored name is the basename, never a client-supplied path, and **nothing is written to disk**: the text lives in `Document`/`DocumentChunk` rows in PostgreSQL. Every read is organization-scoped (foreign ids answer 404).

**Search.** `search_chunks()` ranks with PostgreSQL full-text search (`simple` config) plus an `icontains` fallback for partial words; queries are always bound through the ORM. It is capped by `top_k` ≤ 10 and `RETRIEVE_MAX_CHARS` per execution. Retrieval **never calls the AI provider**: no tokens, no `AIUsageRecord`, no external cost.

**The `retrieve` step.** An additive step type (`SCHEMA_VERSION` stays `1`) with a `$placeholder` `query_template` — or the whole run payload when empty — and `top_k`. Its matches are stored in the step output like any other step (visible in the run detail, the canvas and the API), so conditions can read `steps.<name>.count`. The next AI step receives previous outputs under `input.steps`, which also counts towards `AI_MAX_INPUT_CHARS`; AI-first workflows without previous steps keep their exact existing payload. The editor exposes it as "Search my documents first".

Trade-off: search is lexical, so synonyms and cross-language matches are not found until embeddings exist — `search_chunks()` is the single place to replace. See ADR 0013.

## Project layout

```
apps/
  accounts/      User, Organization, Membership, invitations, plan limits, auth
  ai/            Provider interface and FakeAIProvider
  api/           Public JSON API and API keys
  core/          Base models, tenancy helpers, middleware, health
  documents/     Document upload, chunking, full-text search
  executions/    WorkflowRun/StepRun records, leases, worker, delivery, retries
  workflows/     Workflow identity, immutable versions, editor
config/          Django settings and entry points
docs/adr/        Architecture Decision Records
templates/       Server-rendered templates
assets/          Tailwind input
static/          Generated CSS
```

## Architecture decisions

See [docs/adr](docs/adr/). Start with ADR 0003 for tenancy and ADR 0004 for workflow versioning. ADR 0009 documents the deployment target (Oracle Cloud Always Free, portable to Render).

## Operations

Deployment, migration/rollback, retention cron, logs, and the post-deploy smoke test are documented in [docs/deploy.md](docs/deploy.md).

```bash
python manage.py smoke_test     # synthetic E2E check, always cleans up
python manage.py purge_old_runs # retention (RUN_RETENTION_DAYS, default 30)
```

## Cost

Development is designed to cost EUR 0: local PostgreSQL, a local worker in later phases, a deterministic fake AI provider for tests, and no paid services. A public demo will be evaluated later with the Gemini free tier or a small monthly budget.

## License

MIT
