"""Gemini provider tests. No real network calls: the SDK client is stubbed."""

import pytest
from django.core.exceptions import ImproperlyConfigured
from google.genai import errors, types

from apps.ai.providers import (
    AIProviderError,
    AIRequest,
    FakeAIProvider,
    GeminiAIProvider,
    get_ai_provider,
)

API_KEY = "test-key-123"


def make_response(
    text, *, prompt_tokens=10, response_tokens=5, thoughts_tokens=0, model="gemini-x"
):
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=prompt_tokens,
        candidates_token_count=response_tokens,
        thoughts_token_count=thoughts_tokens,
        total_token_count=prompt_tokens + response_tokens + thoughts_tokens,
    )
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text=text)]),
                finish_reason=types.FinishReason.STOP,
            )
        ],
        model_version=model,
        usage_metadata=usage,
    )


class StubModels:
    def __init__(self, *, response=None, responses=None, error=None):
        self.response = response
        self.responses = list(responses) if responses else None
        self.error = error
        self.calls = []

    def generate_content(self, *, model, contents, config=None):
        self.calls.append({"model": model, "contents": contents, "config": config})
        if self.error is not None:
            raise self.error
        if self.responses is not None:
            return self.responses.pop(0)
        return self.response


class StubClient:
    def __init__(self, *, response=None, responses=None, error=None):
        self.models = StubModels(response=response, responses=responses, error=error)


def make_provider(**kwargs):
    kwargs.setdefault("api_key", API_KEY)
    kwargs.setdefault("client", StubClient(response=make_response('{"category": "hot"}')))
    return GeminiAIProvider(**kwargs)


def request(**overrides):
    payload = {
        "prompt": "Classify this lead.",
        "input": {"email": "lead@example.com"},
        "max_output_tokens": 120,
        "temperature": 0.2,
        "timeout_seconds": 15.0,
    }
    payload.update(overrides)
    return AIRequest(**payload)


# --- Configuration --------------------------------------------------------


def test_registry_returns_the_gemini_provider_when_configured(settings):
    settings.AI_PROVIDER = "gemini"
    settings.GEMINI_API_KEY = API_KEY

    provider = get_ai_provider()

    assert isinstance(provider, GeminiAIProvider)
    assert provider.name == "gemini"
    assert provider.model  # a model is always set


def test_registry_rejects_gemini_without_an_api_key(settings):
    settings.AI_PROVIDER = "gemini"
    settings.GEMINI_API_KEY = ""

    with pytest.raises(ImproperlyConfigured) as exc:
        get_ai_provider()

    assert "GEMINI_API_KEY" in str(exc.value)


def test_the_real_provider_is_never_used_by_default(settings):
    settings.AI_PROVIDER = "fake"
    settings.GEMINI_API_KEY = API_KEY

    assert isinstance(get_ai_provider(), FakeAIProvider)


def test_provider_construction_without_a_key_is_rejected(settings):
    settings.GEMINI_API_KEY = ""

    with pytest.raises(ImproperlyConfigured):
        GeminiAIProvider()


# --- Request mapping ------------------------------------------------------


def test_gemini_sends_the_prompt_payload_and_limits(settings):
    settings.GEMINI_API_KEY = API_KEY
    client = StubClient(response=make_response('{"category": "hot"}'))
    provider = GeminiAIProvider(api_key=API_KEY, client=client, model="gemini-test")

    provider.run(request())

    call = client.models.calls[0]
    assert call["model"] == "gemini-test"
    assert "Classify this lead." in call["contents"]
    assert "lead@example.com" in call["contents"]
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.max_output_tokens == 120
    assert config.temperature == 0.2
    assert config.http_options.timeout == 15000  # milliseconds


def test_gemini_omits_the_payload_section_when_there_is_no_input():
    client = StubClient(response=make_response('{"category": "warm"}'))
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    provider.run(AIRequest(prompt="Classify."))

    assert "Input payload" not in client.models.calls[0]["contents"]


# --- Response handling ----------------------------------------------------


def test_gemini_parses_json_output_and_usage():
    client = StubClient(response=make_response('{"category": "hot", "score": 0.9}'))
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    response = provider.run(request())

    assert response.output == {"category": "hot", "score": 0.9}
    assert response.provider == "gemini"
    assert response.model == "gemini-x"
    assert response.input_tokens == 10
    assert response.output_tokens == 5
    assert response.latency_ms >= 0


def test_gemini_counts_thought_tokens_as_output_tokens():
    client = StubClient(
        response=make_response('{"category": "cold"}', response_tokens=4, thoughts_tokens=6)
    )
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    response = provider.run(request())

    assert response.output_tokens == 10


def test_gemini_parses_json_wrapped_in_markdown_fences():
    client = StubClient(response=make_response('```json\n{"category": "hot"}\n```'))
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    response = provider.run(request())

    assert response.output == {"category": "hot"}


@pytest.mark.parametrize("text", ["", "   ", "not json at all", '["a", "b"]', '"just a string"'])
def test_gemini_rejects_responses_that_are_not_json_objects(text):
    client = StubClient(response=make_response(text))
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError):
        provider.run(request())


def test_gemini_surfaces_api_errors_without_leaking_the_key():
    error = errors.APIError(
        429,
        {"error": {"message": f"Quota exceeded for key {API_KEY}", "status": "RESOURCE_EXHAUSTED"}},
    )
    client = StubClient(error=error)
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError) as exc:
        provider.run(request())

    message = str(exc.value)
    assert "429" in message
    assert API_KEY not in message
    assert "Quota exceeded" in message


def test_gemini_redacts_the_key_from_unexpected_errors():
    client = StubClient(
        error=RuntimeError(f"connection failed while authenticating with {API_KEY}")
    )
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError) as exc:
        provider.run(request())

    assert API_KEY not in str(exc.value)


def test_gemini_bounds_error_messages():
    client = StubClient(error=RuntimeError("x" * 5000))
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError) as exc:
        provider.run(request())

    assert len(str(exc.value)) < 1000


def test_gemini_handles_a_response_without_text():
    response = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=3, candidates_token_count=0
        ),
    )
    client = StubClient(response=response)
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError):
        provider.run(request())


# --- Repair attempt (ADR 0006) -------------------------------------------


def test_gemini_repairs_a_malformed_reply_once():
    client = StubClient(
        responses=[make_response("definitely not json"), make_response('{"category": "hot"}')]
    )
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    response = provider.run(request())

    assert response.output == {"category": "hot"}
    assert len(client.models.calls) == 2
    assert "could not be parsed" in client.models.calls[1]["contents"]
    # Usage from both calls is reported.
    assert response.input_tokens == 20
    assert response.output_tokens == 10


def test_gemini_fails_when_the_repair_also_returns_invalid_json():
    client = StubClient(responses=[make_response("nope"), make_response("still nope")])
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError):
        provider.run(request())

    assert len(client.models.calls) == 2  # exactly one repair, then failure


def test_gemini_does_not_repair_a_blocked_or_empty_reply():
    client = StubClient(response=make_response(""))
    provider = GeminiAIProvider(api_key=API_KEY, client=client)

    with pytest.raises(AIProviderError):
        provider.run(request())

    assert len(client.models.calls) == 1
