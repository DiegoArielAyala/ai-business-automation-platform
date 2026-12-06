# ADR 0001: Modular monolith with domain-oriented apps

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

The platform is a SaaS with several concerns: accounts and tenancy, workflow definitions, execution, integrations, and AI. The initial team is one developer working part-time, and the project must remain easy to run locally at zero cost. At the same time, the architecture should not make future growth painful.

A microservice architecture would introduce network boundaries, distributed transactions, independent deployments, and operational overhead before there is any scale to justify them. A single flat Django app would be quick to start but would mix unrelated responsibilities and become hard to navigate.

## Decision

Build a modular monolith: one Django project, one deployable codebase, and Django apps organized by business domain.

- Each app owns its models and exposes use cases through a service layer.
- Views and API endpoints stay thin and delegate to services.
- Cross-app reads go through selectors or service functions, not by importing and mutating another app's models directly.
- The web process and the worker process run the same codebase with different entry points.
- Modules have explicit boundaries so that, if scaling ever requires it, the execution engine can be extracted into a separate service.

## Alternatives considered

- **Microservices from day one.** Rejected: distributed complexity without a scaling need.
- **Single flat Django app.** Rejected: becomes a ball of mud as the domain grows.
- **Serverless functions per step.** Rejected: harder local development, cold starts, and vendor coupling; also a poor fit for durable workflow state.

## Consequences

- Simple deployment, one database, and real ACID transactions.
- Fast local feedback and low operational cost.
- Requires discipline: app boundaries are conventions, not enforced by the network.
- Scaling is initially vertical and by adding worker processes, not by splitting services.
- If the execution engine needs independent scaling later, its boundaries are already identified.
