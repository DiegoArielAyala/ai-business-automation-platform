# ADR 0007: Local-first development with a portable deployment path

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

The project must be developed at zero cost, with 7 hours per week, and without committing to a cloud provider before the product is worth showing. At the same time, a public demo is a portfolio goal, and redesigning for deployment later would be expensive.

The machine has an end-of-life system Python (3.10). Using it would contradict the goal of professional practices.

## Decision

Develop locally first, while keeping the application deployable without architectural changes.

- Python 3.12 is provisioned with uv at user level; the system Python is untouched.
- PostgreSQL runs in Docker Compose; Django and the worker run from the project virtualenv for fast feedback.
- Configuration is 12-factor: environment variables, with separate settings for base, local, test, and production.
- The same codebase runs as web and worker, with different commands.
- The production image will use the same Dockerfile for both processes.
- Static files are served by WhiteNoise; no CDN is required.
- A `/health/` endpoint exists for platform checks.
- No user data is stored on the local filesystem.
- The deployment target is decided in phase 5: a free tier with cold starts, or roughly EUR 5 per month for a stable demo.

## Alternatives considered

- **Deploy to the cloud from day one.** Rejected: cost and DevOps time before product value.
- **Full Docker Compose for the app during development.** Useful for parity, but slower feedback; it can be added later for a deployment rehearsal.
- **Use the system Python 3.10.** Rejected: end of life and not representative of a professional setup.
- **Serverless.** Rejected: awkward for workers and durable execution; vendor coupling.

## Consequences

- Zero cost during development and fast local feedback.
- A small amount of discipline is needed to keep local and production behavior aligned.
- Deployment is a later, bounded task rather than a redesign.
- A stable public demo will likely cost a few euros per month; free tiers remain an option with limitations.
