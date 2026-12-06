# ADR 0004: Immutable workflow versions stored as validated JSONB

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

A workflow changes over time. If a run executes a workflow that is edited halfway through, the result becomes irreproducible and debugging is misleading. Step types will also evolve (AI, HTTP, Slack, and later conditions and schedules), so the definition must be flexible without becoming an unvalidated JSON blob.

The first editor is a linear form, but a visual canvas may come later. Both can produce the same underlying definition.

## Decision

Separate workflow identity from its versions.

- `Workflow` holds identity, name, status, and ownership.
- `WorkflowVersion` is immutable and stores the full definition in JSONB.
- The definition is validated with Pydantic before saving.
- Publishing creates a new version; it never mutates a published one.
- A `WorkflowRun` references the exact `WorkflowVersion` it executed.
- The definition includes a schema version so it can evolve.

## Alternatives considered

- **Normalized step tables.** Easier to query with SQL, but rigid, migration-heavy, and awkward to version as a whole.
- **A single mutable workflow row.** Simplest, but breaks reproducibility and auditability.
- **YAML files in the repository.** Good for developers, poor for a multi-tenant UI and runtime edits.

## Consequences

- Runs are reproducible and auditable.
- Adding a new step type is mostly a schema and handler change.
- Querying individual steps in SQL is less direct; validation and derived fields can compensate.
- Definition migrations need explicit versioning and tests.
