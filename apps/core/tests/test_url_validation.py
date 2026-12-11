"""Outbound URL policy: scheme, private networks, and per-environment allowlist."""

import pytest
from django.test import override_settings

from apps.core.url_validation import UnsafeURLError, redact_url, validate_outbound_url


def test_allows_public_https_url():
    assert validate_outbound_url("https://example.com/hook") == "https://example.com/hook"


def test_allows_public_http_url():
    validate_outbound_url("http://example.com/hook")


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "gopher://example.com/",
        "javascript:alert(1)",
        "not-a-url",
        "",
    ],
)
def test_rejects_non_http_schemes_and_invalid_values(url):
    with pytest.raises(UnsafeURLError):
        validate_outbound_url(url)


def test_rejects_embedded_credentials():
    with pytest.raises(UnsafeURLError):
        validate_outbound_url("https://user:pass@example.com/hook")


@pytest.mark.parametrize(
    "hostname",
    ["localhost", "app.localhost", "printer.local", "metadata.google.internal", "metadata"],
)
def test_rejects_local_and_metadata_hostnames(hostname):
    with pytest.raises(UnsafeURLError):
        validate_outbound_url(f"https://{hostname}/hook")


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "0.0.0.0",
        "[::1]",
        "[fc00::1]",
        "[fe80::1]",
    ],
)
def test_rejects_private_link_local_and_metadata_ip_literals(host):
    with pytest.raises(UnsafeURLError):
        validate_outbound_url(f"http://{host}/hook")


def test_rejects_hostname_that_resolves_to_private_ip(monkeypatch):
    def fake_getaddrinfo(hostname, port, *args, **kwargs):
        return [(2, 1, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)

    with pytest.raises(UnsafeURLError):
        validate_outbound_url("http://internal.example.com/hook")


def test_schema_time_validation_does_not_require_dns():
    # resolve_dns=False is used when saving a workflow definition; the hostname
    # is checked again (with DNS) at delivery time.
    validate_outbound_url("http://unresolvable.example.com/hook", resolve_dns=False)


def test_allowlist_rejects_host_outside_the_list():
    with override_settings(OUTBOUND_ALLOWED_HOSTS=["hooks.slack.com"]):
        with pytest.raises(UnsafeURLError):
            validate_outbound_url("https://example.com/hook")


def test_allowlist_allows_exact_host_and_subdomains():
    with override_settings(OUTBOUND_ALLOWED_HOSTS=["slack.com"]):
        validate_outbound_url("https://hooks.slack.com/services/x")
        validate_outbound_url("https://slack.com/hook")


def test_allowlist_still_blocks_private_addresses():
    # The allowlist can never be used to reach private networks: the private
    # block wins unless OUTBOUND_ALLOW_PRIVATE_NETWORKS is explicitly enabled.
    with override_settings(OUTBOUND_ALLOWED_HOSTS=["10.0.0.5"]):
        with pytest.raises(UnsafeURLError):
            validate_outbound_url("http://10.0.0.5/hook")


def test_required_allowlist_with_no_entries_denies_everything():
    with override_settings(OUTBOUND_ALLOWED_HOSTS=[], OUTBOUND_REQUIRE_ALLOWLIST=True):
        with pytest.raises(UnsafeURLError):
            validate_outbound_url("https://example.com/hook")


def test_private_networks_are_allowed_only_when_explicitly_enabled():
    with override_settings(OUTBOUND_ALLOW_PRIVATE_NETWORKS=True):
        validate_outbound_url("http://127.0.0.1:9000/hook")
        # Cloud metadata stays blocked even in local mode.
        with pytest.raises(UnsafeURLError):
            validate_outbound_url("http://169.254.169.254/latest/meta-data")


def test_production_settings_fail_closed_on_the_allowlist():
    from config.settings import production

    assert production.OUTBOUND_REQUIRE_ALLOWLIST is True


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # Slack webhooks carry the credential in the path: only the host survives.
        (
            "https://hooks.slack.com/services/T000/B000/SECRET",
            "https://hooks.slack.com/<redacted>",
        ),
        # Userinfo and query tokens are dropped too.
        (
            "https://user:pass@example.com:8443/leads?token=xyz#frag",
            "https://example.com:8443/<redacted>",
        ),
        ("https://example.com", "https://example.com"),
        ("https://example.com/", "https://example.com"),
        ("not a url", "<redacted-url>"),
        ("", "<redacted-url>"),
    ],
)
def test_redact_url_keeps_only_scheme_and_host(url, expected):
    assert redact_url(url) == expected
