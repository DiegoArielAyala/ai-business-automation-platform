"""Validated schema for workflow definitions.

The definition is stored as JSONB, but it is never accepted blindly. Pydantic
validates the envelope and each step type before the version is saved.

Schema evolution rule: adding an optional field with a default (such as
``when``) is backward compatible — old definitions keep validating and
``SCHEMA_VERSION`` stays unchanged. When a change breaks old definitions, bump
``SCHEMA_VERSION`` and add a pure migrator that upcasts old definitions in
memory. Published versions are never rewritten (see ADR 0004).
"""

from enum import StrEnum
from operator import gt as _op_gt
from operator import lt as _op_lt
from typing import Annotated, Any, Literal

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

# Conditional execution (phase 6). A step may declare ``when``: a bounded
# comparison the worker evaluates before running it. This is deliberately not
# an expression language — paths are plain dot notation, operators are a
# closed set and values are bounded scalars — so validation stays declarative
# and evaluation is side-effect free (no eval, no parser, no new dependency).
CONDITION_OPS = ("eq", "ne", "in", "not_in", "contains", "exists", "gt", "lt")
MAX_CONDITIONS_PER_STEP = 5
MAX_CONDITION_PATH_CHARS = 200
MAX_CONDITION_PATH_DEPTH = 6
MAX_CONDITION_VALUE_CHARS = 500
MAX_CONDITION_VALUE_ITEMS = 20


def match_step_name(remainder: str, step_names) -> str | None:
    """Return the longest known step name that prefixes ``remainder``.

    Step names may contain spaces and dots, so ``steps.<name>.<key>`` cannot be
    split on dots blindly. Validation and the worker both bind the name by
    trying known names longest-first, which keeps the interpretation
    deterministic for every definition that passes validation.
    """
    best = None
    for name in step_names:
        if remainder == name or remainder.startswith(f"{name}."):
            if best is None or len(name) > len(best):
                best = name
    return best


class Condition(BaseModel):
    """One bounded comparison: ``<path> <op> <value>``.

    Paths resolve against the run context built by the worker: ``input.*``
    walks the run input and ``steps.<name>...`` walks the stored output of a
    previous step (bound with :func:`match_step_name`).
    """

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=MAX_CONDITION_PATH_CHARS)
    op: Literal["eq", "ne", "in", "not_in", "contains", "exists", "gt", "lt"]
    value: str | int | float | bool | None | list[str | int | float | bool] = None

    @field_validator("path")
    @classmethod
    def path_is_well_formed(cls, value: str) -> str:
        segments = value.split(".")
        if any(not segment for segment in segments):
            raise ValueError("Condition path must not contain empty segments.")
        if len(segments) > MAX_CONDITION_PATH_DEPTH:
            raise ValueError(
                f"Condition path must have at most {MAX_CONDITION_PATH_DEPTH} segments."
            )
        if segments[0] not in ("input", "steps"):
            raise ValueError("Condition path must start with 'input' or 'steps'.")
        if segments[0] == "steps" and len(segments) < 2:
            raise ValueError("A 'steps' condition path must include a step name.")
        if any(segment.startswith("__") for segment in segments):
            raise ValueError("Condition path segments must not start with '__'.")
        return value

    @model_validator(mode="after")
    def value_fits_operator(self):
        if self.op == "exists":
            if self.value is not None:
                raise ValueError("'exists' does not take a value.")
            return self

        if self.op in ("in", "not_in"):
            if not isinstance(self.value, list) or not self.value:
                raise ValueError(f"'{self.op}' requires a non-empty list value.")
            if len(self.value) > MAX_CONDITION_VALUE_ITEMS:
                raise ValueError(f"'{self.op}' accepts at most {MAX_CONDITION_VALUE_ITEMS} values.")
            candidates = self.value
        elif self.op in ("gt", "lt"):
            if isinstance(self.value, bool) or not isinstance(self.value, (int, float, str)):
                raise ValueError(f"'{self.op}' requires a number or string value.")
            candidates = [self.value]
        else:  # eq, ne, contains
            if isinstance(self.value, list):
                raise ValueError(f"'{self.op}' requires a scalar value.")
            if self.op == "contains" and self.value is None:
                raise ValueError("'contains' requires a value.")
            candidates = [self.value]

        for candidate in candidates:
            if isinstance(candidate, str) and len(candidate) > MAX_CONDITION_VALUE_CHARS:
                raise ValueError(
                    f"Condition values must be at most {MAX_CONDITION_VALUE_CHARS} characters."
                )
        return self


def resolve_condition_path(path: str, context: dict, step_names) -> Any:
    """Walk ``path`` over the run context; missing data resolves to ``None``.

    ``None`` means "no value" and each operator decides what to do with it
    (``exists`` is false, ``eq`` compares against null). The walker never
    raises: it only steps into dictionaries and stops at the first missing or
    non-mapping segment.
    """
    segments = path.split(".")
    root = segments[0]
    if root == "input":
        node = context.get("input")
        segments = segments[1:]
    elif root == "steps":
        remainder = ".".join(segments[1:])
        name = match_step_name(remainder, step_names)
        if name is None:
            return None
        steps = context.get("steps")
        node = steps.get(name) if isinstance(steps, dict) else None
        segments = [] if remainder == name else remainder[len(name) + 1 :].split(".")
    else:
        return None

    for segment in segments:
        if isinstance(node, dict) and segment in node:
            node = node[segment]
        else:
            return None
    return node


def _values_equal(left, right) -> bool:
    """JSON-ish equality that never confuses ``true`` with ``1``."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return type(left) is type(right) and left == right


def _contains(left, right) -> bool:
    if isinstance(left, str):
        return isinstance(right, str) and right in left
    if isinstance(left, list):
        return any(_values_equal(item, right) for item in left)
    if isinstance(left, dict):
        return any(_values_equal(key, right) for key in left)
    return False


def _ordered(left, right, compare) -> bool:
    # Order only within one kind of value: mixed types (and booleans, which
    # Python treats as integers) never compare — the condition is just false.
    if isinstance(left, bool) or isinstance(right, bool):
        return False
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return compare(left, right)
    if isinstance(left, str) and isinstance(right, str):
        return compare(left, right)
    return False


def evaluate_condition(condition: dict, *, context: dict, step_names) -> bool:
    """Evaluate one stored condition against the run context.

    Definitions are validated at publish time, but evaluation still never
    raises: unknown operators and unexpected data simply evaluate to false so
    a bad stored value cannot crash the worker loop.
    """
    left = resolve_condition_path(condition.get("path", ""), context, step_names)
    op = condition.get("op")
    right = condition.get("value")

    if op == "exists":
        return left is not None
    if op == "eq":
        return _values_equal(left, right)
    if op == "ne":
        return not _values_equal(left, right)
    if op == "in":
        return isinstance(right, list) and any(_values_equal(left, item) for item in right)
    if op == "not_in":
        return isinstance(right, list) and not any(_values_equal(left, item) for item in right)
    if op == "contains":
        return _contains(left, right)
    if op == "gt":
        return _ordered(left, right, _op_gt)
    if op == "lt":
        return _ordered(left, right, _op_lt)
    return False


def evaluate_conditions(conditions, *, context: dict, step_names) -> bool:
    """Evaluate a step's ``when`` list as AND. No conditions always hold."""
    if not conditions:
        return True
    return all(evaluate_condition(c, context=context, step_names=step_names) for c in conditions)


class StepType(StrEnum):
    AI = "ai"
    HTTP = "http"
    SLACK = "slack"
    RETRIEVE = "retrieve"


MAX_RETRIEVE_TOP_K = 10
DEFAULT_RETRIEVE_TOP_K = 3


class _StepBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    # Optional gate: the worker skips the step when this evaluates to false.
    when: list[Condition] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CONDITIONS_PER_STEP,
    )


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


class RetrieveStep(_StepBase):
    """Search this organization's documents and expose the matches.

    Pure PostgreSQL full-text search: no provider call, no token cost. The
    matches are stored in the step output like any other step, so conditions
    and a later AI step can read ``steps.<name>.text``.
    """

    type: Literal["retrieve"] = "retrieve"
    # ``$placeholder`` template rendered against the run input. Empty means
    # "search with the whole input payload".
    query_template: str = Field(default="", max_length=2000)
    top_k: int = Field(default=DEFAULT_RETRIEVE_TOP_K, ge=1, le=MAX_RETRIEVE_TOP_K)


StepDefinition = Annotated[
    AiStep | HttpStep | SlackStep | RetrieveStep, Field(discriminator="type")
]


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

    @model_validator(mode="after")
    def conditions_reference_previous_steps(self):
        """Bind ``steps.<name>`` to a step that already ran before this one.

        Requiring a previous step makes forward references (and therefore
        cycles) impossible, and guarantees the referenced output exists by the
        time the worker evaluates the condition.
        """
        for index, step in enumerate(self.steps):
            previous_names = [previous.name for previous in self.steps[:index]]
            for condition in step.when or []:
                if not condition.path.startswith("steps."):
                    continue
                remainder = condition.path.split(".", 1)[1]
                if match_step_name(remainder, previous_names) is None:
                    raise ValueError(
                        f"Condition path '{condition.path}' in step '{step.name}' "
                        "must reference a previous step."
                    )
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
