# ADR 0009: Deployment target for the public demo

- Status: Accepted
- Date: 2026-12-12
- Deciders: Diego Ayala

## Context

ADR 0007 deferred the deployment target decision to phase 5, with the
constraints: ~0 EUR budget, portable (no cloud lock-in), and a public demo
that must be secure and operable. Phase 5 requires a concrete decision to
build the deploy artifacts (Dockerfile, runbook, compose stack).

The candidates were Oracle Cloud Always Free, Render/Fly/Railway, and a
traditional VPS.

## Decision

**Oracle Cloud Always Free** as the primary target, with the stack kept
portable so Render or any Docker host remains a drop-in alternative.

- One `Dockerfile` runs both processes (web via gunicorn, worker via
  `run_worker`), as promised by ADR 0007.
- `docker-compose.deploy.yml` wires db + web + worker + Caddy (automatic
  Let's Encrypt TLS) behind a single VM.
- Configuration stays 12-factor: every environment difference is an env var;
  no platform-specific services (managed DB, platform queues) are introduced.
- The runbook (`docs/deploy.md`) documents Oracle Cloud setup and notes the
  Render path.

## Alternatives considered

- **Render/Fly/Railway.** Simpler ops, but paid after the free tier (or cold
  starts on the free plan) and adds vendor coupling for a demo that must run
  for months. Kept as the documented fallback.
- **Traditional VPS (Hetzner/OVH).** Equivalent technically but costs ~EUR
  4-5/month; Always Free covers the same shape at zero cost.
- **Serverless.** Rejected again (ADR 0007): workers and long leases fit
  poorly.

## Consequences

- Zero recurring cost for the demo; requires ~30 minutes of initial VM setup
  (documented).
- Oracle's Always Free tier can reclaim idle instances (7-day idle policy);
  an external health check ping keeps the VM active.
- ARM (A1.Flex) gives enough headroom for web + worker + PostgreSQL in one
  VM; the AMD micro instance is too small for the full stack.
- Because nothing platform-specific is used, migrating to Render/Fly later is
  a matter of pointing the platform at the same image and env vars.
