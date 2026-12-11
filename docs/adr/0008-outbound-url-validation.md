# ADR 0008: Outbound URL validation with per-environment allowlist

- Status: Accepted
- Date: 2026-12-10
- Deciders: Diego Ayala

## Context

HTTP and Slack steps send requests to URLs chosen by workflow users. Those URLs are untrusted input: without controls they can target loopback, private networks, link-local/cloud metadata, or arbitrary internal services (SSRF). The delivery URL is also re-evaluated at run time, so a definition saved safely must be checked again before connecting.

Local development needs to call fake/local services, while a public demo must not allow arbitrary egress.

## Decision

Validate every outbound URL in one shared module (`apps.core.url_validation`), twice: at workflow definition validation and again immediately before the request is sent.

Rules:

- Only `http`/`https`; no embedded credentials; redirects are never followed.
- Blocked hostnames: `localhost`, `*.localhost`, `*.local`, `metadata*`.
- Link-local/metadata, multicast and unspecified addresses are always blocked (covers `169.254.169.254` and `fe80::/10`).
- Private/loopback/reserved addresses are blocked by default. `OUTBOUND_ALLOW_PRIVATE_NETWORKS=True` relaxes this for local development only; metadata stays blocked.
- `OUTBOUND_ALLOWED_HOSTS` is an allowlist of public hosts (exact host or subdomain match). A non-empty list rejects every other host.
- `OUTBOUND_REQUIRE_ALLOWLIST=True` makes an empty allowlist deny everything. Production settings hardcode it to `True` (fail closed); base/local/test default to `False`.
- Hostnames are resolved with DNS during validation; delivery re-resolves before connecting.

## Alternatives considered

- **Trust URLs that passed schema validation.** Rejected: definitions outlive configuration, and DNS answers can change between save and run.
- **Infrastructure-only egress filtering (proxy/firewall).** Rejected for V1 as the only control: it is not portable to local dev and is invisible to users. It can still be added later on top.
- **Allowlist only, no private-IP blocking.** Rejected: an empty allowlist would otherwise permit `127.0.0.1`.
- **Always allow private networks (they are only "our" machines).** Rejected: the worker runs with the app's privileges; SSRF to metadata or internal services is the main risk.

## Consequences

- Any new outbound integration must go through `validate_outbound_url`.
- Demo/prod deployments must set `OUTBOUND_ALLOWED_HOSTS` (e.g. `hooks.slack.com`) or every delivery fails by design.
- Local development keeps working without configuration; private targets need an explicit opt-in.
- Residual risk: DNS rebinding (TOCTOU between validation and connection) is reduced by re-resolving at delivery but not eliminated; IP pinning would be needed to close it.
- Tests cover scheme/host/IP rules, allowlist behavior, fail-closed production settings, and delivery-time enforcement.
