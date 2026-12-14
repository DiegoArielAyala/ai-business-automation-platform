"""Manual smoke test for the real Gemini provider (phase 4).

Makes exactly one real API call with synthetic data and small limits. It is
run by hand, never by the test suite or CI, and it spends a tiny amount of the
free-tier quota:

    python manage.py ai_smoke
    python manage.py ai_smoke --model gemini-3.5-flash-lite --max-output-tokens 120
"""

import json
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ai.providers import AIProviderError, AIRequest, GeminiAIProvider, redact_secrets

# Synthetic lead: no real personal data is sent to the provider.
SYNTHETIC_LEAD = {
    "email": "synthetic.lead@example.com",
    "name": "Synthetic Lead",
    "company": "ACME Sandbox",
    "message": "We want to automate lead triage for a 10-person sales team.",
}

CLASSIFY_PROMPT = (
    "Classify this inbound B2B lead for a sales team. "
    "Return a JSON object with exactly these keys: "
    'category (one of "hot", "warm", "cold") and '
    "summary (a sentence of at most 20 words)."
)

# Hard ceiling regardless of the flags passed on the command line.
MAX_SMOKE_OUTPUT_TOKENS = 500


class Command(BaseCommand):
    help = "Run one real Gemini call with synthetic data (manual provider smoke test)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--model", default=None, help="Gemini model id (defaults to GEMINI_MODEL)."
        )
        parser.add_argument(
            "--max-output-tokens",
            type=int,
            default=200,
            help="Output token cap for this call (max 500).",
        )
        parser.add_argument(
            "--timeout",
            type=float,
            default=30.0,
            help="Timeout in seconds for this call (max 60).",
        )

    def handle(self, *args, **options):
        if not settings.GEMINI_API_KEY:
            raise CommandError(
                "GEMINI_API_KEY is not set. Add it to .env (never to the repo) "
                "and run the command again."
            )

        max_output_tokens = max(1, min(int(options["max_output_tokens"]), MAX_SMOKE_OUTPUT_TOKENS))
        timeout = min(max(float(options["timeout"]), 1.0), 60.0)

        try:
            provider = GeminiAIProvider(model=options["model"])
        except Exception as exc:  # noqa: BLE001 - configuration boundary
            raise CommandError(redact_secrets(str(exc), settings.GEMINI_API_KEY)) from None

        request = AIRequest(
            prompt=CLASSIFY_PROMPT,
            input=SYNTHETIC_LEAD,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout,
            temperature=0.0,
        )

        self.stderr.write(
            self.style.WARNING(
                f"Calling Gemini model '{provider.model}' once with synthetic data "
                f"(max {max_output_tokens} output tokens). This consumes real quota."
            )
        )

        started = time.monotonic()
        try:
            response = provider.run(request)
        except AIProviderError as exc:
            raise CommandError(
                f"Gemini smoke test failed: {redact_secrets(str(exc), settings.GEMINI_API_KEY)}"
            ) from None
        elapsed_ms = int((time.monotonic() - started) * 1000)

        if not response.output:
            raise CommandError("Gemini returned an empty JSON object.")

        result = {
            "provider": response.provider,
            "model": response.model,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "latency_ms": elapsed_ms,
            "output": response.output,
        }
        self.stdout.write(json.dumps(result, indent=2, ensure_ascii=False))

        if "category" not in response.output:
            self.stderr.write(
                self.style.WARNING(
                    "Warning: the response JSON does not include the expected 'category' key."
                )
            )
        self.stdout.write(self.style.SUCCESS("Gemini smoke test OK."))
