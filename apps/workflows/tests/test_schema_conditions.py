"""Schema validation for conditional steps (phase 6: branching/conditions)."""

import pytest
from pydantic import ValidationError

from apps.workflows.schema import validate_workflow_definition


def _definition(*steps):
    return {"schema_version": 1, "steps": list(steps)}


def _ai(name="Classify lead", **extra):
    step = {"type": "ai", "name": name, "prompt": "Classify the lead."}
    step.update(extra)
    return step


def _http(name="Send to CRM", **extra):
    step = {"type": "http", "name": name, "url": "https://example.test/hook"}
    step.update(extra)
    return step


def _slack(name="Notify sales", **extra):
    step = {
        "type": "slack",
        "name": name,
        "webhook_url": "https://hooks.slack.com/services/T000/B000/XXXX",
        "message_template": "New lead",
    }
    step.update(extra)
    return step


_MISSING = object()


def _condition(path="input.email", op="eq", value=_MISSING, **extra):
    condition = {"path": path, "op": op}
    if value is not _MISSING:
        condition["value"] = value
    elif op != "exists":
        condition["value"] = "a@b.c"
    condition.update(extra)
    return condition


def test_condition_is_accepted_on_every_step_type():
    definition = validate_workflow_definition(
        _definition(
            _ai(when=[_condition(path="input.source", op="eq", value="web")]),
            _http(when=[_condition(path="input.email", op="exists")]),
            _slack(when=[_condition(path="input.email", op="exists")]),
        )
    )

    dumped = definition.model_dump(mode="json")
    assert dumped["steps"][0]["when"][0]["op"] == "eq"
    assert dumped["steps"][1]["when"][0]["path"] == "input.email"
    assert dumped["steps"][2]["when"][0]["op"] == "exists"


def test_definition_without_conditions_still_validates():
    dumped = validate_workflow_definition(_definition(_ai(), _http())).model_dump(mode="json")
    assert "when" not in dumped["steps"][0] or dumped["steps"][0]["when"] is None


def test_condition_accepts_reference_to_an_earlier_step():
    validate_workflow_definition(
        _definition(
            _ai(),
            _http(
                when=[
                    _condition(
                        path="steps.Classify lead.output.category",
                        op="in",
                        value=["hot", "warm"],
                    )
                ]
            ),
        )
    )


def test_condition_rejects_reference_to_a_later_step():
    with pytest.raises(ValidationError, match="previous step"):
        validate_workflow_definition(
            _definition(
                _ai(
                    when=[
                        _condition(path="steps.Send to CRM.output.status_code", op="eq", value=200)
                    ]
                ),
                _http(),
            )
        )


def test_condition_rejects_reference_to_an_unknown_step():
    with pytest.raises(ValidationError, match="previous step"):
        validate_workflow_definition(
            _definition(
                _ai(),
                _http(when=[_condition(path="steps.Missing.output.x", op="exists")]),
            )
        )


def test_condition_rejects_an_unknown_root():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="secrets.token", op="exists")]))
        )


def test_condition_rejects_an_unknown_operator():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="input.email", op="matches")]))
        )


def test_condition_rejects_a_non_list_value_for_in():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="input.x", op="in", value="hot")]))
        )


def test_condition_rejects_an_empty_list_for_in():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="input.x", op="in", value=[])]))
        )


def test_condition_exists_rejects_a_value():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="input.x", op="exists", value=1)]))
        )


def test_ordering_operators_reject_values_that_are_not_ordered():
    for bad_value in ([1, 2], None, True):
        with pytest.raises(ValidationError):
            validate_workflow_definition(
                _definition(
                    _ai(),
                    _http(when=[_condition(path="input.x", op="gt", value=bad_value)]),
                )
            )


def test_condition_rejects_an_object_value():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="input.x", op="eq", value={"a": 1})]))
        )


def test_condition_rejects_an_empty_list():
    with pytest.raises(ValidationError):
        validate_workflow_definition(_definition(_ai(), _http(when=[])))


def test_condition_rejects_more_than_five_conditions_per_step():
    conditions = [_condition(path=f"input.k{i}", op="exists") for i in range(6)]
    with pytest.raises(ValidationError):
        validate_workflow_definition(_definition(_ai(), _http(when=conditions)))


def test_condition_path_rejects_empty_segments():
    for bad_path in ("input..x", ".email", "input.", "steps."):
        with pytest.raises(ValidationError):
            validate_workflow_definition(
                _definition(_ai(), _http(when=[_condition(path=bad_path, op="exists")]))
            )


def test_condition_path_rejects_excessive_depth():
    deep = "input.a.b.c.d.e.f"  # 7 segments
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path=deep, op="exists")]))
        )


def test_condition_path_rejects_dunder_segments():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(
                _ai(),
                _http(when=[_condition(path="input.__class__", op="exists")]),
            )
        )


def test_condition_path_rejects_oversized_paths():
    long_path = "input." + "x" * 300
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path=long_path, op="exists")]))
        )


def test_condition_value_rejects_oversized_strings_and_lists():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(
                _ai(),
                _http(when=[_condition(path="input.x", op="eq", value="y" * 501)]),
            )
        )

    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(
                _ai(),
                _http(when=[_condition(path="input.x", op="in", value=list(range(21)))]),
            )
        )


def test_condition_steps_root_requires_a_step_name():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(_ai(), _http(when=[_condition(path="steps", op="exists")]))
        )


def test_condition_can_reference_the_input_root_alone():
    validate_workflow_definition(
        _definition(_ai(), _http(when=[_condition(path="input", op="exists")]))
    )


def test_condition_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        validate_workflow_definition(
            _definition(
                _ai(),
                _http(when=[_condition(path="input.x", op="exists", case_sensitive=True)]),
            )
        )


def test_step_names_with_spaces_can_be_referenced():
    validate_workflow_definition(
        _definition(
            _ai(name="Classify lead"),
            _http(
                when=[_condition(path="steps.Classify lead.output.category", op="eq", value="hot")]
            ),
        )
    )


def test_operator_choices_match_the_validated_literal():
    # The editor builds its dropdown from CONDITION_OPS; it must never drift
    # from what the schema actually accepts.
    from apps.workflows.schema import CONDITION_OPS, Condition

    literal_args = Condition.model_fields["op"].annotation.__args__
    assert set(CONDITION_OPS) == set(literal_args)


def test_longest_step_name_prefix_wins_when_names_share_a_prefix():
    # "a" and "a.b" both exist; the condition must bind to the longer name.
    validate_workflow_definition(
        _definition(
            _ai(name="a"),
            _ai(name="a.b", prompt="Second."),
            _http(when=[_condition(path="steps.a.b.output.x", op="exists")]),
        )
    )
