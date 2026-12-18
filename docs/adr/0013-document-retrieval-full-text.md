# ADR 0013: Document retrieval with PostgreSQL full-text search (no embeddings)

- Status: Accepted
- Date: 2026-12-18
- Deciders: Diego Ayala

## Context

The last Phase 6 extension was "RAG/documentos". Nothing existed for it: the platform had no file upload at all (no `MEDIA_*`, no `FileField`, no `media/` directory), the `AIProvider` interface is text-generation only (`run(AIRequest) -> AIResponse`, no embeddings), and the database is stock `postgres:16-alpine` with no pgvector and no ML dependencies in `pyproject.toml`.

Product-approved scope: **PostgreSQL full-text search without embeddings**, **plain-text uploads only** (`.txt`, `.md`, `.csv`, `.json`), and an explicit **`retrieve` step** in the workflow schema. Embeddings, pgvector, PDF and OCR were explicitly not selected: they need an infrastructure change (new Postgres image), a new provider capability, real per-token cost and their own ADR.

## Decision

**Documents are rows, not files.**

- New app `apps.documents` with `Document` and `DocumentChunk` (both `TenantModel`). The uploaded text is validated (extension allowlist, size, strict UTF-8, no NUL bytes) and stored in PostgreSQL; `basename` is the stored name, so a client-supplied path is never used. Nothing is written to disk: no `media/`, no `MEDIA_ROOT`, no file serving.
- Chunking is a pure function (`apps/documents/chunking.py`): paragraphs are kept together, long lines are packed and hard-cut only when necessary, bounded by `DOC_CHUNK_MAX_CHARS` (1500) and `DOC_MAX_CHUNKS` (200).

**Search is SQL, not a provider call.**

- `search_chunks()` ranks with `SearchVector`/`SearchRank` (`simple` config, language-independent) plus an `icontains` fallback for partial words; `match_any` ORs the query's terms when the query is built from the whole run payload. The query is always bound through `SearchQuery`/ORM — never string-built SQL.
- Per execution the payload is bounded by `top_k` ≤ 10 and `RETRIEVE_MAX_CHARS` (2000) of joined text, resolved through `get_limit()` so a plan can raise it.
- Retrieval never calls `AIProvider`: zero tokens, zero `AIUsageRecord`, zero external cost.

**The `retrieve` step is an ordinary step.**

- New `StepType.RETRIEVE` with `query_template` (`$placeholder`, same renderer as HTTP/Slack) and `top_k`. Adding a variant to the discriminated union is additive, so `SCHEMA_VERSION` stays `1` — the same rule that applied to `when`.
- Its output (`query`, `count`, `chunks`, `text`) is stored like any other step: visible in the run detail, the canvas and the API, and readable by conditions as `steps.<name>.count`.
- The next AI step receives previous step outputs under `input.steps`, so retrieved text counts towards `AI_MAX_INPUT_CHARS`. The payload only gains the `steps` key when previous steps exist, so existing AI-first workflows are byte-for-byte unchanged.

## Alternatives considered

- **Embeddings + pgvector.** Rejected for this delivery: a new Postgres image (infrastructure change), a second provider capability behind `AIProvider`, real embedding cost, and a data migration. The chunk/search layer is deliberately isolated so it can be swapped later without touching the UI or the schema.
- **Files on disk / `FileField` + `media/`.** Rejected: it introduces path handling, serving, and disk-growth concerns for content that is small (512 KB cap) and only ever searched as text.
- **PDF with `pypdf`.** Rejected: a third-party parser is a new dependency and an attack surface (malicious files exploiting the parser) for content V1 does not need.
- **Automatic context injection into the AI step.** Rejected: it hides which context was sent to the model. An explicit step keeps retrieval observable in the run history and testable on its own.
- **An agent framework (LangChain) for retrieval.** Rejected, consistent with ADR 0006: one structured step does not justify the indirection.

## Consequences

- **Any new limit must be read with `get_limit()`** (ADR 0012), or a plan cannot raise it.
- Documents are organization content entering the prompt: they have the same trust level as the user-written prompt, and the model output is still validated as JSON and never executed.
- There is no automatic document retention: `purge_old_runs` does not touch documents. Deletion is manual from the Documents page; a future retention rule needs its own decision.
- Search quality is lexical. Synonyms and cross-language matches will not be found until embeddings exist; `search_chunks()` is the single place to change.
- `RETRIEVE_MAX_CHARS` plus the prompt and the run input must stay below `AI_MAX_INPUT_CHARS`, otherwise the AI step is blocked by the existing quota preflight (a visible, bounded failure rather than a truncated prompt).
