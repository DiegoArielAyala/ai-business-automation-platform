import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.ai.providers import AIRequest, FakeAIProvider, get_ai_provider


def test_fake_provider_returns_deterministic_output():
    provider = FakeAIProvider()
    request = AIRequest(prompt="Classify this lead.", input={"email": "lead@example.com"})

    first = provider.run(request)
    second = provider.run(request)

    assert first.output == second.output == {"category": "unknown", "summary": "Fake AI response."}
    assert first.provider == "fake"
    assert first.model == "fake-model-v1"
    assert first.input_tokens > 0
    assert first.output_tokens > 0


def test_fake_provider_accepts_custom_output():
    provider = FakeAIProvider(output={"category": "hot", "score": 0.9})

    response = provider.run(AIRequest(prompt="Classify."))

    assert response.output == {"category": "hot", "score": 0.9}


def test_registry_returns_the_fake_provider_by_default():
    assert isinstance(get_ai_provider(), FakeAIProvider)


def test_registry_accepts_an_explicit_provider_name():
    assert isinstance(get_ai_provider("fake"), FakeAIProvider)


def test_registry_rejects_an_unknown_provider(settings):
    settings.AI_PROVIDER = "unknown"

    with pytest.raises(ImproperlyConfigured):
        get_ai_provider()
