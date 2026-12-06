# ADR 0003: Multi-tenancy by organization_id with explicit scoping

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

The product is a SaaS: multiple organizations share the same application and database. Data isolation is a security requirement, not a feature. The first version must be simple enough for one developer to build and reason about.

Schema-per-tenant and database-per-tenant provide strong isolation but complicate migrations, connections, and local development. A complex tenancy framework would hide behavior that we need to understand.

## Decision

Use row-level multi-tenancy with an explicit `organization_id` on every tenant-owned table.

- `Organization` represents the tenant and `Membership` links users to organizations with a role.
- Tenant-owned models inherit from a thin `TenantModel` base with a non-null foreign key to `Organization`.
- A small `TenantQuerySet` exposes `for_organization(org)`; services and selectors apply it explicitly.
- Middleware resolves the active organization from the authenticated user's membership and stores it on the request.
- Never accept an organization id from the client as the source of truth; derive it from the session and membership.
- Tests must prove that a user from organization A cannot read or mutate data from organization B.

We deliberately avoid schema switching, context variables, thread-local magic, and a custom ORM layer in V1. Explicit filters are preferred over hidden behavior.

## Alternatives considered

- **Schema per tenant (`django-tenants`).** Rejected: operational complexity and migration overhead without a current need.
- **Database per tenant.** Rejected: too expensive and complex for the target scale.
- **PostgreSQL Row-Level Security now.** Deferred: a strong defense-in-depth layer, but it adds session-variable and policy complexity. It can be added later without changing the data model.
- **A third-party tenancy framework.** Rejected: too much hidden behavior for a learning project.

## Consequences

- One database, one migration path, and simple local setup.
- Isolation depends on disciplined filtering; tests and code review are mandatory.
- The explicit approach is easy to teach, debug, and audit.
- RLS can be introduced later as an additional safety net.
