# ADR 0005: Server-rendered UI with Django templates, HTMX, and Tailwind

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

The product needs a clean, modern, responsive UI. The developer is focused on backend, architecture, and AI, works part-time, and wants to avoid maintaining two applications in the first version.

A separate SPA would add API authentication, client state, CORS, a second deployment, and a second dependency ecosystem. The first version has mostly forms, lists, and detail pages, which server rendering handles well.

## Decision

Use Django templates with HTMX for partial updates and Tailwind CSS for styling.

- Authentication uses Django sessions; no JWT in V1.
- HTMX will be vendored locally, not loaded from a CDN, when the first interactive partial is introduced.
- Tailwind is compiled with its standalone CLI, so Node is not required.
- Pages work without JavaScript where practical; HTMX enhances them.
- A visual workflow canvas is out of scope. If it is added later, React can be introduced for that screen only.

## Alternatives considered

- **React or Next.js SPA.** More frontend portfolio value, but doubles the surface area and delays the backend learning goals.
- **Django + Bootstrap.** Faster to start, but harder to achieve a distinctive, modern design.
- **Plain CSS.** Full control, but slower and less consistent.

## Consequences

- One deployable, one auth model, and fast iteration.
- Less rich interactivity than a SPA; acceptable for forms and run history.
- The UI remains simple to test with Django's test client.
- The workflow canvas can justify a targeted frontend upgrade later.
