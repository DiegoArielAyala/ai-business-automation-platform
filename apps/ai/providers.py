"""Provider-agnostic AI layer.

Callers depend on the small ``AIProvider`` interface, never on a vendor SDK.
The fake provider keeps tests deterministic and free; a real provider (Gemini)
can be added behind the same interface without touching the execution code.
"""

import json
from abc import ABC, abstractmethod
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from pydantic import BaseModel, ConfigDict, Field


class AIRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=8000)
    input: dict[str, Any] = Field(default_factory=dict)
    max_output_tokens: int = Field(default=500, ge=1, le=8000)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    # Providers must honor this for their network call; the execution layer
    # additionally enforces it as a watchdog so a hung provider cannot block
    # the worker forever.
    timeout_seconds: float = Field(default=20.0, gt=0.0, le=300.0)


class AIResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output: dict[str, Any]
    raw_text: str = ""
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


class AIProviderError(Exception):
    """Raised when a provider cannot produce a valid response."""


class AIProvider(ABC):
    name: str
    model: str

    @abstractmethod
    def run(self, request: AIRequest) -> AIResponse:
        """Execute one structured AI request."""
        raise NotImplementedError


class FakeAIProvider(AIProvider):
    """Deterministic provider for tests and local UI work."""

    name = "fake"
    model = "fake-model-v1"

    def __init__(self, output: dict[str, Any] | None = None):
        self._output = output or {
            "category": "unknown",
            "summary": "Fake AI response.",
        }

    def run(self, request: AIRequest) -> AIResponse:
        output = dict(self._output)
        raw_text = json.dumps(output, sort_keys=True)
        input_size = len(request.prompt.split()) + len(json.dumps(request.input).split())
        return AIResponse(
            output=output,
            raw_text=raw_text,
            provider=self.name,
            model=self.model,
            input_tokens=input_size,
            output_tokens=len(raw_text.split()),
            latency_ms=0,
        )


_PROVIDERS = {
    FakeAIProvider.name: FakeAIProvider,
}


def get_ai_provider(name: str | None = None) -> AIProvider:
    """Return the configured provider, or ``fake`` by default."""
    provider_name = name or settings.AI_PROVIDER
    provider_class = _PROVIDERS.get(provider_name)
    if provider_class is None:
        raise ImproperlyConfigured(f"Unknown AI provider: {provider_name!r}.")
    return provider_class()
