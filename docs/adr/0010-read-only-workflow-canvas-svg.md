# ADR 0010: Read-only workflow canvas rendered as server-side SVG

- Status: Accepted
- Date: 2026-12-15
- Deciders: Diego Ayala

## Context

Phase 6 adds extensions beyond V1. The first is a visual canvas so operators can see a workflow (steps, types, details and `when` conditions) instead of reading raw JSON in the detail page.

ADR 0005 keeps the UI server-rendered and explicitly allows introducing React *for the canvas screen only*. The open question was whether the canvas justifies a frontend stack: the current scope is **visualization only** (editing stays in the linear form), there is no build pipeline for JavaScript, and every page today works without JavaScript.

## Decision

Render the canvas as SVG **on the server**, in Python, as a pure function of the stored definition (`apps/workflows/canvas.py`), and serve it from a read-only view (`workflows/<id>/canvas/`).

- The renderer takes the raw definition dict and returns a self-contained `<svg>` string: one node per step, connector arrows, type/label colors, step detail, and condition lines; conditional connectors are dashed and labelled.
- All user-controlled strings are HTML-escaped inside the renderer; the result is the only markup marked safe, so there is exactly one place responsible for injection safety.
- Fields are read defensively (`.get`) so a malformed stored row degrades to a partial graph instead of a 500.
- No new dependency, no JavaScript, no Node build, no client-side state. The SVG uses inline attributes (not Tailwind classes) because compiled CSS is not scanned for markup built at runtime.
- Version selection uses `?version=N`; the default is the latest published version, and an unknown or non-numeric value is a 404.

## Alternatives considered

- **React screen (allowed by ADR 0005).** Best fit once the canvas becomes an interactive editor with drag-and-drop; costs a Node build, a second dependency ecosystem and a second auth story for one screen.
- **Client-side JS drawing the SVG.** More flexible for pan/zoom, but the rendered graph would no longer be covered by Django tests.
- **A graph library (mermaid, dagre, cytoscape).** Adds a runtime dependency and CDN/vendoring concerns for a layout that is a simple linear chain today.
- **Editing in the canvas.** Deferred: it needs a new producer that publishes immutable versions (`create_workflow_version`), richer validation UX and its own risk review (see PLAN phase 6).

## Consequences

- The canvas costs no extra infrastructure and is fully covered by the Django test client and unit tests (escaping, well-formed XML, layout growth, version selection, tenancy).
- Layout is intentionally simple: a vertical linear chain with conditional markers. Branching is currently expressed as conditions on a linear sequence, so a DAG layout is not needed yet.
- When a visual **editor** is scoped, this ADR's renderer can be reused for preview, but the editing surface is the point where a React screen should be reconsidered.
