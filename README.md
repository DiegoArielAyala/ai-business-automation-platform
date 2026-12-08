# AI Business Automation Platform

A SaaS platform to automate business processes with integrations, workflows, and AI.

> Status: Phase 2 in progress (workflow modeling and management). The first vertical will be lead triage. The application is not deployed and is not production-ready.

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
- Health endpoint at `/health/`.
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
```

Open `http://127.0.0.1:8000/accounts/signup/` to create the first user and organization.

### Common commands

```bash
make test       # run the test suite
make lint       # ruff check + format check
make format     # auto-fix style
make css        # download Tailwind CLI if needed and rebuild static/css/app.css
make shell      # Django shell
```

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
- When the definition schema changes, a pure, tested migrator upcasts old versions in memory. Published versions are never rewritten.
- Old runs remain reproducible even after the runtime schema evolves.

## Project layout

```
apps/
  accounts/      User, Organization, Membership, auth
  core/          Base models, tenancy helpers, middleware, health
config/          Django settings and entry points
docs/adr/        Architecture Decision Records
templates/       Server-rendered templates
assets/          Tailwind input
static/          Generated CSS
```

## Architecture decisions

See [docs/adr](docs/adr/). Start with ADR 0003 for tenancy and ADR 0004 for workflow versioning.

## Cost

Development is designed to cost EUR 0: local PostgreSQL, a local worker in later phases, a fake AI provider for tests, and no paid services. A public demo will be evaluated later with free tiers or a small monthly budget.

## License

MIT
