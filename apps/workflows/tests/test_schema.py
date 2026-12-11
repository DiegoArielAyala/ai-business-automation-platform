import pytest
from django.test import override_settings
from pydantic import ValidationError

from apps.workflows.schema import MAX_STEPS, validate_workflow_definition


def _definition(**overrides):
    data = {
        "schema_version": 1,
        "steps": [
            {
                "type": "ai",
                "name": "Classify lead",
                "prompt": "Classify the lead as hot, warm, or cold.",
            },
        ],
    }
    data.update(overrides)
    return data


def test_valid_definition_is_normalized():
    definition = validate_workflow_definition(_definition())

    dumped = definition.model_dump(mode="json")
    assert dumped["schema_version"] == 1
    assert dumped["steps"][0]["type"] == "ai"
    assert dumped["steps"][0]["name"] == "Classify lead"


def test_http_step_normalizes_url_to_string():
    definition = validate_workflow_definition(
        {
            "steps": [
                {"type": "http", "name": "Send", "url": "https://example.com"},
            ]
        }
    )

    step = definition.model_dump(mode="json")["steps"][0]
    assert step["url"] == "https://example.com/"
    assert step["method"] == "POST"


def test_definition_requires_at_least_one_step():
    with pytest.raises(ValidationError):
        validate_workflow_definition({"steps": []})


def test_definition_rejects_more_than_the_maximum_number_of_steps():
    steps = [
        {"type": "ai", "name": f"Step {index}", "prompt": "Do something."}
        for index in range(MAX_STEPS + 1)
    ]

    with pytest.raises(ValidationError):
        validate_workflow_definition({"steps": steps})


def test_definition_rejects_duplicate_step_names():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            {
                "steps": [
                    {"type": "ai", "name": "Same", "prompt": "First."},
                    {"type": "ai", "name": "Same", "prompt": "Second."},
                ]
            }
        )


def test_definition_rejects_unknown_step_type():
    with pytest.raises(ValidationError):
        validate_workflow_definition({"steps": [{"type": "email", "name": "Send email"}]})


def test_definition_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        validate_workflow_definition(_definition(unknown_field="not allowed"))


def test_definition_rejects_unsupported_schema_version():
    with pytest.raises(ValidationError):
        validate_workflow_definition(_definition(schema_version=2))


def test_ai_step_requires_a_prompt():
    with pytest.raises(ValidationError):
        validate_workflow_definition({"steps": [{"type": "ai", "name": "Empty", "prompt": ""}]})


def test_http_step_requires_a_valid_url():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            {"steps": [{"type": "http", "name": "Send", "url": "not-a-url"}]}
        )


def test_http_step_rejects_private_url():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            {"steps": [{"type": "http", "name": "Send", "url": "http://127.0.0.1:9000/hook"}]}
        )


def test_http_step_rejects_url_outside_the_allowlist():
    with override_settings(OUTBOUND_ALLOWED_HOSTS=["hooks.slack.com"]):
        with pytest.raises(ValidationError):
            validate_workflow_definition(
                {"steps": [{"type": "http", "name": "Send", "url": "https://example.com/hook"}]}
            )


def test_slack_step_requires_a_message():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            {
                "steps": [
                    {
                        "type": "slack",
                        "name": "Notify",
                        "webhook_url": "https://hooks.slack.com/services/x",
                        "message_template": "",
                    }
                ]
            }
        )
