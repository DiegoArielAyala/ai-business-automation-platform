"""Provider-agnostic AI layer.

Callers depend on the small ``AIProvider`` interface, never on a vendor SDK.
The fake provider keeps tests deterministic and free; the Gemini provider is a
thin adapter behind the same interface, so the execution code never imports the
vendor SDK.
"""

import json
import re
import time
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


_MAX_ERROR_CHARS = 500
# Defensive patterns for credentials that could show up inside a vendor error.
_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{10,}"),
    re.compile(r"AQ\.[0-9A-Za-z\-_\.]{10,}"),
)
_genai_clients: dict[str, Any] = {}


def redact_secrets(text: str, key: str | None = None) -> str:
    """Bound a vendor error message and strip anything that looks like a key."""
    for secret in (key, getattr(settings, "GEMINI_API_KEY", "") or ""):
        if secret:
            text = text.replace(secret, "***")
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("***", text)
    return text[:_MAX_ERROR_CHARS]


def _get_genai_client(api_key: str):
    """Build the SDK client once per key and reuse it across AI steps."""
    client = _genai_clients.get(api_key)
    if client is None:
        from google.genai import Client

        client = Client(api_key=api_key)
        _genai_clients[api_key] = client
    return client


def _prompt_text(request: AIRequest) -> str:
    text = request.prompt.strip()
    if request.input:
        text += "\n\nInput payload (JSON):\n" + json.dumps(
            request.input, ensure_ascii=False, sort_keys=True
        )
    return text + "\n\nRespond with a single JSON object only."


def _parse_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AIProviderError(f"Gemini returned a non-JSON response: {cleaned[:200]}") from exc
    if not isinstance(data, dict):
        raise AIProviderError("Gemini response must be a JSON object.")
    return data


def _usage_counts(response) -> tuple[int, int]:
    """(input, output) tokens reported by the SDK, including thinking tokens."""
    usage = getattr(response, "usage_metadata", None)
    input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0) or int(
        getattr(usage, "response_token_count", 0) or 0
    )
    output_tokens += int(getattr(usage, "thoughts_token_count", 0) or 0)
    return input_tokens, output_tokens


def _response_text(response, key: str | None = None) -> str:
    feedback = getattr(response, "prompt_feedback", None)
    block_reason = getattr(feedback, "block_reason", None) if feedback else None
    if block_reason:
        raise AIProviderError(f"Gemini blocked the request: {block_reason}")

    try:
        text = response.text
    except Exception as exc:  # noqa: BLE001 - SDK raises on empty/multi-part replies
        raise AIProviderError(
            redact_secrets(f"Gemini returned no usable text: {exc}", key)
        ) from exc
    if not text or not text.strip():
        raise AIProviderError("Gemini returned an empty response.")
    return text


class GeminiAIProvider(AIProvider):
    """Gemini behind the shared ``AIProvider`` interface (phase 4).

    Enabled only through explicit configuration (``AI_PROVIDER=gemini`` plus
    ``GEMINI_API_KEY``); the default remains ``fake``. The vendor SDK is
    imported lazily so processes that never call Gemini do not pay for it.
    """

    name = "gemini"
    DEFAULT_MODEL = "gemini-3.5-flash-lite"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        client: Any = None,
    ):
        key = settings.GEMINI_API_KEY if api_key is None else api_key
        if not key:
            raise ImproperlyConfigured(
                "GEMINI_API_KEY must be set to use the 'gemini' AI provider."
            )
        self._api_key = key
        self.model = model or settings.GEMINI_MODEL or self.DEFAULT_MODEL
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = _get_genai_client(self._api_key)
        return self._client

    def _generate(self, request: AIRequest, config, *, repair_of: str | None = None):
        """One bounded API call; vendor errors become ``AIProviderError``."""
        from google.genai import errors

        contents = _prompt_text(request)
        if repair_of is not None:
            contents += (
                "\n\nYour previous reply could not be parsed as a JSON object:\n"
                + repair_of[:1000]
                + "\nReply again with only the JSON object."
            )

        try:
            return self.client.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
        except errors.APIError as exc:
            raise AIProviderError(
                redact_secrets(f"Gemini API error {exc.code}: {exc}", self._api_key)
            ) from exc
        except Exception as exc:  # noqa: BLE001 - network/timeout boundary
            raise AIProviderError(
                redact_secrets(f"Gemini request failed: {exc}", self._api_key)
            ) from exc

    def run(self, request: AIRequest) -> AIResponse:
        from google.genai import types

        # Per-request bounds come from the shared AIRequest: token cap, output
        # cap and timeout are enforced here and again by the worker watchdog.
        config = types.GenerateContentConfig(
            temperature=request.temperature,
            max_output_tokens=request.max_output_tokens,
            response_mime_type="application/json",
            http_options=types.HttpOptions(timeout=int(request.timeout_seconds * 1000)),
        )

        started = time.monotonic()
        response = self._generate(request, config)
        text = _response_text(response, self._api_key)
        input_tokens, output_tokens = _usage_counts(response)

        try:
            output = _parse_json_object(text)
        except AIProviderError:
            # ADR 0006: exactly one repair attempt with a bounded prompt. If it
            # also fails, the error propagates and the worker retry policy
            # (MAX_ATTEMPTS with backoff) applies.
            response = self._generate(request, config, repair_of=text)
            text = _response_text(response, self._api_key)
            output = _parse_json_object(text)
            repair_in, repair_out = _usage_counts(response)
            input_tokens += repair_in
            output_tokens += repair_out

        return AIResponse(
            output=output,
            raw_text=text,
            provider=self.name,
            model=str(getattr(response, "model_version", "") or self.model),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=int((time.monotonic() - started) * 1000),
        )


_PROVIDERS = {
    FakeAIProvider.name: FakeAIProvider,
    GeminiAIProvider.name: GeminiAIProvider,
}


def get_ai_provider(name: str | None = None) -> AIProvider:
    """Return the configured provider, or ``fake`` by default."""
    provider_name = name or settings.AI_PROVIDER
    provider_class = _PROVIDERS.get(provider_name)
    if provider_class is None:
        raise ImproperlyConfigured(f"Unknown AI provider: {provider_name!r}.")
    return provider_class()
