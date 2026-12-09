# ADR 0006: Provider-agnostic AI layer with cost controls

- Status: Accepted
- Date: 2026-12-06
- Deciders: Diego Ayala

## Context

AI is a core capability, but providers, models, and prices change quickly. Development must cost close to zero, while a public demo needs a real model. Some free tiers have quotas, rate limits, and data-usage terms that may change.

Calling a provider SDK directly from views or step handlers would couple the domain to one vendor and make testing expensive and non-deterministic.

## Decision

Define a small `AIProvider` interface and keep provider-specific code behind it.

- `FakeAIProvider` is the default for tests and local UI work.
- `GeminiProvider` is the first candidate for the public demo because of its free tier.
- The provider is selected through environment configuration.
- AI responses use structured output validated with Pydantic; invalid output is retried once with a repair prompt, then fails the step.
- Every call records usage (tokens, latency, estimated cost) per run and organization.
- Hard limits: input size, output tokens, timeout, retries, and a daily quota per organization.
- Demo data is synthetic. No real personal data is sent to a free-tier provider.
- No LangChain or agent framework in V1.

The Gemini integration is evaluated in phase 4 with a small spike, not assumed.

## Alternatives considered

- **Direct SDK calls in handlers.** Rejected: vendor coupling, duplicated logic, and hard-to-test code.
- **LangChain or LangGraph.** Rejected for V1: indirection and fast-moving APIs for a single structured-output step.
- **One paid provider from day one.** Rejected: unnecessary cost and no flexibility.
- **Local models by default.** Rejected: extra machine setup and inconsistent performance for a portfolio demo. The default is a fake provider; real providers stay behind the same interface.

## Consequences

- Switching providers is configuration plus one adapter, not a rewrite.
- Tests are deterministic and free.
- We must map provider differences (schemas, errors, token accounting).
- Free tiers can change; the architecture does not depend on them.
- Cost visibility is built in from the first AI call.
