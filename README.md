# AI Business Automation Platform

A SaaS platform to automate business processes with integrations, workflows, and AI.

> Status: Phase 1 (foundation) in progress. The application is not deployed and is not production-ready.

## What it does (V1)

The first vertical is **lead triage**:

1. A lead arrives through a webhook or a manual run.
2. An AI step classifies it and extracts structured fields.
3. The result is sent to Slack or a generic HTTP endpoint.
4. Every run and step is recorded for debugging and audit.

## Stack

- Python 3.12, Django 5.2 LTS
- PostgreSQL 16
- Django templates, HTMX, Tailwind CSS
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
make db         # start PostgreSQL
make migrate    # apply migrations
make run        # http://localhost:8000
```

Run the test suite:

```bash
make test
```

> Phase 1 is delivered in small steps. Some commands become available as the foundation is completed.

## Project layout

```
apps/            Domain apps (accounts, core, and later workflows, executions, ai)
config/          Django settings and entry points
docs/adr/        Architecture Decision Records
templates/       Server-rendered templates
assets/          Tailwind input files
static/          Collected and generated static files
```

## Architecture decisions

See [docs/adr](docs/adr/).

## Cost

Development is designed to cost EUR 0: local PostgreSQL, a local worker, a fake AI provider for tests, and no paid services. A public demo will be evaluated later with free tiers or a small monthly budget.

## License

MIT
