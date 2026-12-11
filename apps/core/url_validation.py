"""URL validation helpers for outbound requests (SSRF defense).

Policy, in order of application:

- Allows only ``http``/``https`` without embedded credentials.
- Blocks local hostnames (``localhost``, ``*.local``, ``metadata*``).
- Blocks link-local/metadata, multicast and unspecified addresses always.
- Blocks private/loopback/reserved addresses unless
  ``OUTBOUND_ALLOW_PRIVATE_NETWORKS`` is enabled (local development only).
- Optionally resolves hostnames and blocks when any resolved IP is unsafe.
  Resolution happens again at delivery time, right before connecting.
- Enforces the per-environment allowlist ``OUTBOUND_ALLOWED_HOSTS``: when it is
  non-empty only those hosts (or their subdomains) are allowed; when
  ``OUTBOUND_REQUIRE_ALLOWLIST`` is true an empty allowlist denies everything.
  Production enables the requirement by default (fail closed).

Delivery must revalidate and must not follow redirects.

Known residual risks:

- DNS rebinding (TOCTOU between validation and connection): we re-resolve at
  delivery, but a malicious DNS server could still answer differently for the
  connection itself. Pinning the resolved IP would be needed to close this.
- A hostname that fails DNS resolution at validation time cannot be classified;
  it is classified again at delivery, where a failure to resolve fails the
  request anyway.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from django.conf import settings

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata"}


class UnsafeURLError(ValueError):
    """Raised when a URL is not safe for outbound delivery."""


def _policy() -> tuple[list[str], bool, bool]:
    """Read the outbound policy from settings (checked at call time)."""
    hosts = [
        str(host).strip().lower().rstrip(".")
        for host in getattr(settings, "OUTBOUND_ALLOWED_HOSTS", [])
        if str(host).strip()
    ]
    require_allowlist = bool(getattr(settings, "OUTBOUND_REQUIRE_ALLOWLIST", False))
    allow_private = bool(getattr(settings, "OUTBOUND_ALLOW_PRIVATE_NETWORKS", False))
    return hosts, require_allowlist, allow_private


def _host_matches(hostname: str, entry: str) -> bool:
    return hostname == entry or hostname.endswith(f".{entry}")


def _check_allowlist(hostname: str) -> None:
    allowed_hosts, require_allowlist, _ = _policy()
    if not allowed_hosts:
        if require_allowlist:
            raise UnsafeURLError("Outbound deliveries require an allowlist, and none is set.")
        return
    if not any(_host_matches(hostname, entry) for entry in allowed_hosts):
        raise UnsafeURLError("This host is not in the outbound allowlist.")


def _is_blocked_ip(ip: ipaddress._BaseAddress, *, allow_private: bool) -> bool:
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped:
        return _is_blocked_ip(mapped, allow_private=allow_private)
    # Link-local covers cloud metadata (169.254.169.254, fe80::/10); always blocked.
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return True
    if allow_private:
        return False
    if ip.is_private or ip.is_loopback or ip.is_reserved:
        return True
    return not getattr(ip, "is_global", True)


def validate_outbound_url(value: str, *, resolve_dns: bool = True) -> str:
    """Validate a user-supplied outbound URL. Returns the cleaned URL string."""
    raw = (value or "").strip()
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise UnsafeURLError(f"Invalid URL: {exc}") from exc

    scheme = (parts.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("Only http and https URLs are allowed.")
    if not parts.netloc or not parts.hostname:
        raise UnsafeURLError("A valid host is required.")
    if parts.username or parts.password:
        raise UnsafeURLError("URLs with embedded credentials are not allowed.")

    hostname = parts.hostname.lower().rstrip(".")
    if (
        hostname in BLOCKED_HOSTNAMES
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
    ):
        raise UnsafeURLError("This host is not allowed.")

    _check_allowlist(hostname)

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ips = _resolve_hostname(hostname) if resolve_dns else []
    else:
        ips = [ip]

    _, _, allow_private = _policy()
    for ip in ips:
        if _is_blocked_ip(ip, allow_private=allow_private):
            raise UnsafeURLError(
                "URLs targeting private or local network addresses are not allowed."
            )

    return raw


def redact_url(value: str) -> str:
    """Reduce a URL to ``scheme://host[:port]`` for logs and stored errors.

    Outbound URLs can carry credentials: Slack incoming webhooks keep the token
    in the path, and API keys often travel in the query string. Only the origin
    is kept so errors stay useful for debugging without leaking secrets.
    """
    raw = (value or "").strip()
    try:
        parts = urlsplit(raw)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return "<redacted-url>"
    if not parts.scheme or not hostname:
        return "<redacted-url>"
    origin = f"{parts.scheme}://{hostname}"
    if port is not None:
        origin += f":{port}"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        origin += "/<redacted>"
    return origin


def _resolve_hostname(hostname: str) -> list[ipaddress._BaseAddress]:
    try:
        results = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # DNS unavailable: cannot classify here. Delivery re-resolves; if the
        # host still does not resolve, the request fails before connecting.
        return []

    ips: list[ipaddress._BaseAddress] = []
    seen: set[str] = set()
    for result in results:
        ip_text = result[4][0]
        if ip_text in seen:
            continue
        seen.add(ip_text)
        try:
            ips.append(ipaddress.ip_address(ip_text))
        except ValueError as exc:
            raise UnsafeURLError("Resolved to an invalid IP address.") from exc
    return ips
