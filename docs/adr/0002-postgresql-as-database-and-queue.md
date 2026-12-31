# ADR 0002: PostgreSQL as the database and the job queue

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

Workflow steps call external services and LLMs. They can be slow, fail, and need retries. Executing them inside an HTTP request would produce timeouts, no durability, and a poor user experience.

The project must run locally at zero cost and avoid infrastructure that is not yet justified. Redis and a separate broker would add another service to install, operate, and explain.

## Decision

Use PostgreSQL as the source of truth and as the initial job queue.

- Execution state lives in `workflow_runs` and `step_runs`.
- A worker claims pending steps with `SELECT ... FOR UPDATE SKIP LOCKED`.
- Enqueueing happens in the same transaction as the state change, avoiding dual writes.
- Steps have attempts, backoff, a lease, and a terminal failed state.
- Expired leases are recovered automatically, and a fencing token prevents a stalled worker from overwriting a newer claim.
- A heartbeat thread renews active leases while a step executes, so long-running steps are not mistaken for dead workers.
- Side effects must be idempotent because delivery is at-least-once.

The worker is the same codebase, started with a management command. It is not a paid service.

V1 implementation status: claiming with `SKIP LOCKED`, ordered steps, lease-based crash recovery, fenced lease heartbeats, fencing tokens, AI execution, Slack/HTTP delivery, request timeouts, attempt counting, exponential backoff, and terminal failure are implemented. Expired leases are recovered automatically and requeued or failed; a stale worker cannot overwrite or extend a newer claim. HTTP requests carry a stable idempotency key for receivers that deduplicate. Jitter and worker-side deduplication are still planned; delivery remains at-least-once.

## Alternatives considered

- **Celery + Redis.** Rejected for V1: extra broker and operational surface for a workload that PostgreSQL can handle. Revisit if schedules, priorities, rate limiting, or high throughput demand it.
- **Cloud queue (SQS, Cloud Tasks).** Rejected: cost and vendor coupling; unnecessary locally.
- **Synchronous execution in the request.** Rejected: no retries, timeouts, or durability.
- **Temporal.** Rejected for now: excellent for complex durable workflows, but too heavy for the first version.

## Consequences

- One fewer service and a fully local development stack.
- Transactional enqueue and simple debugging with SQL.
- We own the worker logic and must test claiming, retries, and crash recovery.
- PostgreSQL polling is adequate for the expected volume; it is not a high-throughput message bus.
- The queue can be replaced behind a small interface if scale requires it.
