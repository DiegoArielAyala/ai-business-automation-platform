"""Validated schema for workflow definitions.

The definition is stored as JSONB, but it is never accepted blindly. Pydantic
validates the envelope and each step type before the version is saved.

Schema evolution rule: when this schema changes, bump ``SCHEMA_VERSION`` and add
a pure migrator that upcasts old definitions in memory. Published versions are
never rewritten (see ADR 0004).
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    ValidationError,
    field_validator,
    model_validator,
)

from apps.core.url_validation import UnsafeURLError, validate_outbound_url

SCHEMA_VERSION = 1
MAX_STEPS = 25


class StepType(StrEnum):
    AI = "ai"
    HTTP = "http"
    SLACK = "slack"


class _StepBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)


class AiStep(_StepBase):
    """Call the configured AI provider with a prompt."""

    type: Literal["ai"] = "ai"
    prompt: str = Field(min_length=1, max_length=8000)


class HttpStep(_StepBase):
    """Send the run payload to an external HTTP endpoint."""

    type: Literal["http"] = "http"
    url: HttpUrl
    method: Literal["GET", "POST", "PUT", "PATCH"] = "POST"
    headers: dict[str, str] = Field(default_factory=dict)
    body_template: str = Field(default="", max_length=8000)

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        try:
            return HttpUrl(validate_outbound_url(str(value), resolve_dns=False))
        except UnsafeURLError as exc:
            raise ValueError(str(exc)) from exc


class SlackStep(_StepBase):
    """Post a message through a Slack incoming webhook."""

    type: Literal["slack"] = "slack"
    webhook_url: HttpUrl
    message_template: str = Field(min_length=1, max_length=4000)

    @field_validator("webhook_url")
    @classmethod
    def validate_webhook_url(cls, value):
        try:
            return HttpUrl(validate_outbound_url(str(value), resolve_dns=False))
        except UnsafeURLError as exc:
            raise ValueError(str(exc)) from exc


StepDefinition = Annotated[AiStep | HttpStep | SlackStep, Field(discriminator="type")]


class WorkflowDefinition(BaseModel):
    """Root object persisted in ``WorkflowVersion.definition``."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = SCHEMA_VERSION
    steps: list[StepDefinition] = Field(min_length=1, max_length=MAX_STEPS)

    @model_validator(mode="after")
    def step_names_are_unique(self):
        names = [step.name for step in self.steps]
        if len(names) != len(set(names)):
            raise ValueError("Step names must be unique within a workflow.")
        return self


def validate_workflow_definition(data) -> WorkflowDefinition:
    """Validate and normalize a raw workflow definition."""
    return WorkflowDefinition.model_validate(data)


def format_validation_errors(exc: ValidationError) -> list[str]:
    """Turn Pydantic errors into short, UI-friendly messages."""
    messages = []
    for error in exc.errors(include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        message = error["msg"]
        messages.append(f"{location}: {message}" if location else message)
    return messages
