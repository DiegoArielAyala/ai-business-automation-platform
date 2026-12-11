"""Delivery-time enforcement of the outbound URL policy."""

import pytest
from django.test import override_settings

from apps.executions.delivery import (
    DeliveryError,
    OutboundRequest,
    UrllibHttpClient,
    _NoRedirectHandler,
)


def _client():
    return UrllibHttpClient()


def _request(url: str) -> OutboundRequest:
    return OutboundRequest(method="POST", url=url, headers={}, body="{}")


def test_delivery_rejects_private_url_before_opening_a_connection():
    with pytest.raises(DeliveryError):
        _client().send(_request("http://127.0.0.1:9000/"))


def test_delivery_rejects_url_outside_the_allowlist():
    with override_settings(OUTBOUND_ALLOWED_HOSTS=["hooks.slack.com"]):
        with pytest.raises(DeliveryError):
            _client().send(_request("https://example.com/hook"))


def test_delivery_denies_all_urls_when_the_allowlist_is_required_but_empty():
    with override_settings(OUTBOUND_ALLOWED_HOSTS=[], OUTBOUND_REQUIRE_ALLOWLIST=True):
        with pytest.raises(DeliveryError):
            _client().send(_request("https://example.com/hook"))


def test_delivery_handler_refuses_to_follow_redirects():
    handler = _NoRedirectHandler()
    assert handler.redirect_request(None, None, 301, "Moved", {}, "http://example.com") is None
