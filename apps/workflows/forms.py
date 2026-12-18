import json

from django import forms
from django.core.exceptions import ValidationError
from pydantic import ValidationError as PydanticValidationError

from .models import MAX_SCHEDULE_INTERVAL_MINUTES, MIN_SCHEDULE_INTERVAL_MINUTES
from .schema import (
    CONDITION_OPS,
    format_validation_errors,
    validate_workflow_definition,
)


class ManualRunForm(forms.Form):
    """Manual run input. Accepts a JSON object (or empty for {})."""

    input_json = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 8, "placeholder": '{"email": "lead@example.com"}'}),
        label="Input JSON",
        help_text="JSON object passed to the workflow. Leave empty for {}.",
    )

    def clean_input_json(self):
        from apps.executions.services import validate_manual_run_input

        raw = self.cleaned_data.get("input_json") or ""
        try:
            return validate_manual_run_input(raw)
        except ValidationError as exc:
            raise forms.ValidationError(exc.messages[0] if exc.messages else str(exc)) from exc


class ScheduleForm(forms.Form):
    """Interval schedule configuration for a workflow."""

    enabled = forms.BooleanField(
        required=False,
        label="Enable schedule",
        widget=forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-slate-300"}),
    )
    interval_minutes = forms.IntegerField(
        min_value=MIN_SCHEDULE_INTERVAL_MINUTES,
        max_value=MAX_SCHEDULE_INTERVAL_MINUTES,
        initial=60,
        label="Interval (minutes)",
        help_text=(
            f"Minutes between runs (between {MIN_SCHEDULE_INTERVAL_MINUTES} and "
            f"{MAX_SCHEDULE_INTERVAL_MINUTES})."
        ),
        widget=forms.NumberInput(
            attrs={"min": MIN_SCHEDULE_INTERVAL_MINUTES, "max": MAX_SCHEDULE_INTERVAL_MINUTES}
        ),
        error_messages={
            "min_value": (
                f"Schedule interval must be at least {MIN_SCHEDULE_INTERVAL_MINUTES} minutes."
            ),
            "max_value": (
                f"Schedule interval must be at most {MAX_SCHEDULE_INTERVAL_MINUTES} minutes."
            ),
        },
    )


class WorkflowCreateForm(forms.Form):
    """Linear V1 editor: one AI step followed by a Slack or HTTP action."""

    ACTION_SLACK = "slack"
    ACTION_HTTP = "http"
    ACTION_CHOICES = [
        (ACTION_SLACK, "Slack webhook"),
        (ACTION_HTTP, "HTTP request"),
    ]
    HTTP_METHOD_CHOICES = [
        ("POST", "POST"),
        ("PUT", "PUT"),
        ("PATCH", "PATCH"),
        ("GET", "GET"),
    ]

    name = forms.CharField(max_length=255, label="Workflow name")
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Description",
    )
    ai_prompt = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 4}),
        label="AI classification prompt",
        help_text="Instructions for the AI step. It receives the incoming lead payload.",
    )
    use_documents = forms.BooleanField(
        required=False,
        label="Search my documents first",
        help_text=(
            "Adds a retrieve step before the AI step. The matching document text is "
            "delivered to the prompt in the input payload as "
            'steps."Search documents".text.'
        ),
    )
    retrieve_query = forms.CharField(
        required=False,
        max_length=2000,
        label="Document search query",
        help_text=(
            "Uses $placeholders from the payload, for example: $email $message. "
            "Leave empty to search with the whole payload."
        ),
    )
    action_type = forms.ChoiceField(
        choices=ACTION_CHOICES,
        initial=ACTION_SLACK,
        label="Action type",
    )
    slack_webhook_url = forms.URLField(
        required=False,
        assume_scheme="https",
        label="Slack webhook URL",
    )
    slack_message_template = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Slack message template",
    )
    http_url = forms.URLField(
        required=False,
        assume_scheme="https",
        label="HTTP endpoint",
    )
    http_method = forms.ChoiceField(
        choices=HTTP_METHOD_CHOICES,
        required=False,
        initial="POST",
        label="HTTP method",
    )
    http_body_template = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="HTTP body template",
    )
    action_condition_path = forms.CharField(
        required=False,
        max_length=200,
        label="Condition path",
        help_text=(
            "Optional: run this action only when the condition holds. Example: "
            "steps.Classify lead.output.category or input.email. Leave empty to "
            "always run the action."
        ),
    )
    action_condition_op = forms.ChoiceField(
        required=False,
        choices=[("", "—")] + [(op, op) for op in CONDITION_OPS],
        label="Condition operator",
    )
    action_condition_value = forms.CharField(
        required=False,
        label="Condition value",
        help_text=(
            'JSON value: "hot", 42, true or ["hot", "warm"]. Plain text is kept '
            'as text. Ignored for the "exists" operator.'
        ),
    )

    def _build_condition(self, cleaned):
        """Build the optional ``when`` list for the action step, or ``None``.

        Cross-field errors are attached to the form; the definition itself is
        still validated by Pydantic afterwards, which catches unknown paths,
        operators and forward references.
        """
        path = (cleaned.get("action_condition_path") or "").strip()
        op = cleaned.get("action_condition_op") or ""
        raw_value = (cleaned.get("action_condition_value") or "").strip()

        if not path and not op and not raw_value:
            return None
        if not path:
            self.add_error(
                "action_condition_path",
                "Enter a path for the condition, or clear the operator and value.",
            )
            return None
        if not op:
            self.add_error("action_condition_op", "Select an operator for the condition.")
            return None
        if op == "exists":
            return {"path": path, "op": op}
        if not raw_value:
            self.add_error("action_condition_value", "Enter a value for the condition.")
            return None
        try:
            value = json.loads(raw_value)
        except json.JSONDecodeError:
            value = raw_value
        if isinstance(value, dict):
            self.add_error(
                "action_condition_value",
                "The condition value must be a scalar or a list, not an object.",
            )
            return None
        return {"path": path, "op": op, "value": value}

    def clean(self):
        cleaned = super().clean()
        action = cleaned.get("action_type")

        if action == self.ACTION_SLACK:
            if not cleaned.get("slack_webhook_url"):
                self.add_error("slack_webhook_url", "A Slack webhook URL is required.")
            if not cleaned.get("slack_message_template"):
                self.add_error("slack_message_template", "A Slack message is required.")
        elif action == self.ACTION_HTTP:
            if not cleaned.get("http_url"):
                self.add_error("http_url", "An HTTP endpoint is required.")

        if self.errors:
            return cleaned

        condition = self._build_condition(cleaned)
        if self.errors:
            return cleaned

        steps = []
        if cleaned.get("use_documents"):
            steps.append(
                {
                    "type": "retrieve",
                    "name": "Search documents",
                    "query_template": (cleaned.get("retrieve_query") or "").strip(),
                    "top_k": 3,
                }
            )
        steps.append(
            {
                "type": "ai",
                "name": "Classify lead",
                "prompt": cleaned["ai_prompt"],
            }
        )
        if action == self.ACTION_SLACK:
            action_step = {
                "type": "slack",
                "name": "Notify Slack",
                "webhook_url": cleaned["slack_webhook_url"],
                "message_template": cleaned["slack_message_template"],
            }
        else:
            action_step = {
                "type": "http",
                "name": "Send HTTP request",
                "url": cleaned["http_url"],
                "method": cleaned.get("http_method") or "POST",
                "body_template": cleaned.get("http_body_template") or "",
            }
        if condition:
            action_step["when"] = [condition]
        steps.append(action_step)

        try:
            definition = validate_workflow_definition({"schema_version": 1, "steps": steps})
        except PydanticValidationError as exc:
            for message in format_validation_errors(exc):
                self.add_error(None, message)
            return cleaned

        cleaned["definition"] = definition.model_dump(mode="json")
        return cleaned
