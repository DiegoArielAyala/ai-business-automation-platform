"""Outbound delivery for ``http`` and ``slack`` workflow steps.

The execution engine depends on a tiny ``HttpClient`` interface instead of a
vendor library. Production uses the standard library (zero extra dependencies);
tests inject a fake client, so the suite never touches the network.
"""

import json
from dataclasses import dataclass
from string import Template
from typing import Protocol
from urllib import error
from urllib import request as urllib_request

from apps.core.url_validation import UnsafeURLError, redact_url, validate_outbound_url
from apps.workflows.schema import StepType

DELIVERY_TIMEOUT_SECONDS = 10
MAX_RESPONSE_BODY = 2000
MAX_REDIRECTS = 0


class DeliveryError(Exception):
    """Raised when an outbound request cannot be delivered successfully."""


@dataclass(frozen=True)
class OutboundRequest:
    method: str
    url: str
    headers: dict[str, str]
    body: str | None
    timeout: float = DELIVERY_TIMEOUT_SECONDS


@dataclass(frozen=True)
class OutboundResponse:
    status_code: int
    body: str


class HttpClient(Protocol):
    def send(self, request: OutboundRequest) -> OutboundResponse:
        """Send one request and return the response."""
        raise NotImplementedError


class _NoRedirectHandler(urllib_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UrllibHttpClient:
    """Minimal production client built on the Python standard library."""

    def __init__(self):
        self._opener = urllib_request.build_opener(_NoRedirectHandler())

    def send(self, request: OutboundRequest) -> OutboundResponse:
        try:
            validate_outbound_url(request.url)
        except UnsafeURLError as exc:
            raise DeliveryError(str(exc)) from exc
        data = request.body.encode("utf-8") if request.body is not None else None
        outbound = urllib_request.Request(
            request.url,
            data=data,
            headers=request.headers,
            method=request.method,
        )
        try:
            with self._opener.open(outbound, timeout=request.timeout) as response:
                return OutboundResponse(
                    status_code=response.status,
                    body=response.read(MAX_RESPONSE_BODY).decode("utf-8", "replace"),
                )
        except error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise DeliveryError(
                    f"Request to {redact_url(request.url)} was redirected, which is not allowed."
                ) from exc
            return OutboundResponse(
                status_code=exc.code,
                body=exc.read(MAX_RESPONSE_BODY).decode("utf-8", "replace"),
            )
        except error.URLError as exc:
            raise DeliveryError(
                f"Request to {redact_url(request.url)} failed: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise DeliveryError(f"Request to {redact_url(request.url)} timed out.") from exc


class FakeHttpClient:
    """Deterministic client for tests; records every outbound request."""

    def __init__(self, response: OutboundResponse | None = None):
        self.response = response or OutboundResponse(status_code=200, body="ok")
        self.requests: list[OutboundRequest] = []

    def send(self, request: OutboundRequest) -> OutboundResponse:
        self.requests.append(request)
        return self.response


def get_http_client() -> HttpClient:
    """Return the production client; tests inject their own."""
    return UrllibHttpClient()


def build_context(run) -> dict:
    """Expose the run payload to templates as flat and nested values."""
    input_data = run.input if isinstance(run.input, dict) else {}
    output_data = run.output if isinstance(run.output, dict) else {}
    return {
        "run_id": run.pk,
        "input": input_data,
        "output": output_data,
        **input_data,
        **output_data,
    }


def render_template(template: str, context: dict) -> str:
    """Render a ``$placeholder`` template.

    ``string.Template`` is used instead of ``str.format`` because JSON bodies
    contain braces; only ``$name`` is substituted, so JSON stays readable.
    """
    try:
        return Template(template).substitute(context)
    except KeyError as exc:
        raise DeliveryError(f"Template references missing value ${exc.args[0]}.") from exc
    except ValueError as exc:
        raise DeliveryError(f"Invalid template: {exc}") from exc


def _step_definition(step) -> dict:
    return step.run.workflow_version.definition["steps"][step.step_index]


def _default_headers() -> dict[str, str]:
    return {"User-Agent": "ai-business-automation-platform/0.1"}


def _check_response(response: OutboundResponse, url: str) -> None:
    if not 200 <= response.status_code < 300:
        raise DeliveryError(
            f"HTTP {response.status_code} from {redact_url(url)}: {response.body[:500]}"
        )


def _record_response(step, response: OutboundResponse) -> None:
    step.output = {
        "status_code": response.status_code,
        "response_body": response.body[:MAX_RESPONSE_BODY],
    }


def deliver_http(step, client: HttpClient) -> None:
    """POST/PUT/PATCH the run payload (or a rendered template) to a URL."""
    definition = _step_definition(step)
    method = definition.get("method", "POST")
    url = str(definition["url"])
    context = build_context(step.run)
    headers = _default_headers()
    headers.update(definition.get("headers") or {})

    if method == "GET":
        body = None
        headers.setdefault("Content-Type", "application/json")
    elif definition.get("body_template"):
        body = render_template(definition["body_template"], context)
        headers.setdefault("Content-Type", "text/plain; charset=utf-8")
    else:
        body = json.dumps(
            {"run_id": step.run_id, "input": context["input"], "output": context["output"]},
            sort_keys=True,
        )
        headers.setdefault("Content-Type", "application/json")

    headers.setdefault("Idempotency-Key", f"step-run-{step.pk}")

    response = client.send(OutboundRequest(method=method, url=url, headers=headers, body=body))
    _check_response(response, url)
    _record_response(step, response)


def deliver_slack(step, client: HttpClient) -> None:
    """Post a rendered message to a Slack incoming webhook."""
    definition = _step_definition(step)
    url = str(definition["webhook_url"])
    message = render_template(definition["message_template"], build_context(step.run))
    headers = _default_headers()
    headers["Content-Type"] = "application/json"

    response = client.send(
        OutboundRequest(
            method="POST",
            url=url,
            headers=headers,
            body=json.dumps({"text": message}),
        )
    )
    _check_response(response, url)
    _record_response(step, response)


def deliver_step(step, client: HttpClient) -> None:
    """Dispatch a non-AI step to its delivery handler."""
    if step.step_type == StepType.HTTP:
        deliver_http(step, client)
    elif step.step_type == StepType.SLACK:
        deliver_slack(step, client)
    else:
        raise DeliveryError(f"Unsupported step type: {step.step_type!r}.")
