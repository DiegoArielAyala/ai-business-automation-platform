# Architecture Decision Records

Short, immutable records of the decisions that shape the platform. Each ADR explains the context, the decision, the alternatives considered, and the consequences.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-modular-monolith.md) | Modular monolith with domain-oriented apps | Accepted |
| [0002](0002-postgresql-as-database-and-queue.md) | PostgreSQL as the database and the job queue | Accepted |
| [0003](0003-multi-tenancy-by-organization-id.md) | Multi-tenancy by `organization_id` with explicit scoping | Accepted |
| [0004](0004-immutable-workflow-versions.md) | Immutable workflow versions stored as validated JSONB | Accepted |
| [0005](0005-server-rendered-ui.md) | Server-rendered UI with Django templates, HTMX, and Tailwind | Accepted |
| [0006](0006-ai-provider-abstraction.md) | Provider-agnostic AI layer with cost controls | Accepted |
| [0007](0007-local-first-deployment.md) | Local-first development with a portable deployment path | Accepted |
| [0008](0008-outbound-url-validation.md) | Outbound URL validation with per-environment allowlist | Accepted |
| [0009](0009-deployment-target.md) | Deployment target for the public demo (Oracle Cloud Always Free) | Accepted |
| [0010](0010-read-only-workflow-canvas-svg.md) | Read-only workflow canvas rendered as server-side SVG | Accepted |
| [0011](0011-public-api-hashed-api-keys.md) | Public API authenticated with hashed API keys | Accepted |
| [0012](0012-role-enforcement-and-plan-limits.md) | Role enforcement and plan-based limits without a payment provider | Accepted |
| [0013](0013-document-retrieval-full-text.md) | Document retrieval with PostgreSQL full-text search (no embeddings) | Accepted |

## Conventions

- ADRs are numbered sequentially and are not edited after acceptance.
- A later decision can supersede an earlier one with a new ADR.
- Keep each record short enough to read in a few minutes.
