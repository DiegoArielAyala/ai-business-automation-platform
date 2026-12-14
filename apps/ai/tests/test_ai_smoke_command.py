"""Tests for the manual Gemini smoke command. No real network calls."""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.ai.management.commands import ai_smoke
from apps.ai.providers import AIProviderError, AIResponse

SECRET = "super-secret-key-value"


class StubGeminiProvider:
    def __init__(self, *, model=None, response=None, error=None):
        self.model = model or "stub-model"
        self.response = response
        self.error = error
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.response or AIResponse(
            output={"category": "warm", "summary": "Synthetic lead."},
            raw_text='{"category": "warm"}',
            provider="gemini",
            model=self.model,
            input_tokens=42,
            output_tokens=17,
            latency_ms=5,
        )


def run_command(monkeypatch, settings, *args, **kwargs):
    settings.GEMINI_API_KEY = SECRET
    stub = StubGeminiProvider()
    monkeypatch.setattr(ai_smoke, "GeminiAIProvider", lambda model=None: stub)
    out, err = StringIO(), StringIO()
    call_command("ai_smoke", *args, stdout=out, stderr=err, **kwargs)
    return stub, out.getvalue(), err.getvalue()


def test_ai_smoke_requires_an_api_key(settings):
    settings.GEMINI_API_KEY = ""

    with pytest.raises(CommandError) as exc:
        call_command("ai_smoke", stdout=StringIO(), stderr=StringIO())

    assert "GEMINI_API_KEY" in str(exc.value)


def test_ai_smoke_prints_the_output_and_usage(monkeypatch, settings):
    stub, out, err = run_command(monkeypatch, settings)

    result, _ = json.JSONDecoder().raw_decode(out)
    assert result["provider"] == "gemini"
    assert result["model"] == "stub-model"
    assert result["input_tokens"] == 42
    assert result["output_tokens"] == 17
    assert result["output"]["category"] == "warm"
    assert "smoke test OK" in out
    assert SECRET not in out
    assert SECRET not in err


def test_ai_smoke_sends_synthetic_data_with_small_limits(monkeypatch, settings):
    stub, _, _ = run_command(monkeypatch, settings, "--max-output-tokens", "120", "--timeout", "15")

    request = stub.requests[0]
    assert request.max_output_tokens == 120
    assert request.timeout_seconds == 15.0
    assert request.input == ai_smoke.SYNTHETIC_LEAD
    assert "JSON object" in request.prompt
    assert "synthetic.lead@example.com" in json.dumps(request.input)


def test_ai_smoke_caps_the_limits_regardless_of_the_flags(monkeypatch, settings):
    stub, _, _ = run_command(
        monkeypatch, settings, "--max-output-tokens", "999999", "--timeout", "9999"
    )

    request = stub.requests[0]
    assert request.max_output_tokens == ai_smoke.MAX_SMOKE_OUTPUT_TOKENS
    assert request.timeout_seconds == 60.0


def test_ai_smoke_reports_provider_errors_safely(monkeypatch, settings):
    settings.GEMINI_API_KEY = SECRET
    stub = StubGeminiProvider(error=AIProviderError(f"quota exceeded for {SECRET}"))
    monkeypatch.setattr(ai_smoke, "GeminiAIProvider", lambda model=None: stub)

    with pytest.raises(CommandError) as exc:
        call_command("ai_smoke", stdout=StringIO(), stderr=StringIO())

    message = str(exc.value)
    assert "quota exceeded" in message
    assert SECRET not in message
