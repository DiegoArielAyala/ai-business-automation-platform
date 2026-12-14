"""Runtime evaluation of condition paths and operators (pure functions)."""

from apps.workflows.schema import evaluate_conditions, resolve_condition_path


def _evaluate(conditions, *, input_data=None, steps=None, step_names=None):
    context = {"input": input_data or {}, "steps": steps or {}}
    return evaluate_conditions(
        conditions, context=context, step_names=step_names if step_names is not None else []
    )


def _eq(path, value):
    return [{"path": path, "op": "eq", "value": value}]


def test_no_conditions_always_hold():
    assert _evaluate([]) is True


def test_eq_matches_and_mismatches():
    assert _evaluate(_eq("input.email", "a@b.c"), input_data={"email": "a@b.c"}) is True
    assert _evaluate(_eq("input.email", "a@b.c"), input_data={"email": "other@b.c"}) is False


def test_missing_path_resolves_to_null():
    # Documented semantics: a missing value behaves like JSON null.
    assert _evaluate(_eq("input.missing", "x"), input_data={}) is False
    assert _evaluate([{"path": "input.missing", "op": "ne", "value": "x"}], input_data={}) is True


def test_exists_distinguishes_presence_from_absence():
    present = [{"path": "input.email", "op": "exists"}]
    assert _evaluate(present, input_data={"email": "a@b.c"}) is True
    assert _evaluate(present, input_data={"email": None}) is False
    assert _evaluate(present, input_data={}) is False


def test_in_and_not_in_check_membership():
    condition = [{"path": "input.category", "op": "in", "value": ["hot", "warm"]}]
    assert _evaluate(condition, input_data={"category": "hot"}) is True
    assert _evaluate(condition, input_data={"category": "cold"}) is False
    assert _evaluate(condition, input_data={}) is False

    negated = [{"path": "input.category", "op": "not_in", "value": ["cold"]}]
    assert _evaluate(negated, input_data={"category": "hot"}) is True
    assert _evaluate(negated, input_data={"category": "cold"}) is False


def test_membership_does_not_confuse_booleans_with_numbers():
    condition = [{"path": "input.flag", "op": "in", "value": [1]}]
    assert _evaluate(condition, input_data={"flag": True}) is False
    assert _evaluate(condition, input_data={"flag": 1}) is True


def test_contains_works_on_strings_lists_and_objects():
    string_case = [{"path": "input.email", "op": "contains", "value": "@example.com"}]
    assert _evaluate(string_case, input_data={"email": "a@example.com"}) is True
    assert _evaluate(string_case, input_data={"email": "a@other.com"}) is False

    list_case = [{"path": "input.tags", "op": "contains", "value": "vip"}]
    assert _evaluate(list_case, input_data={"tags": ["vip", "new"]}) is True
    assert _evaluate(list_case, input_data={"tags": ["new"]}) is False

    object_case = [{"path": "input.meta", "op": "contains", "value": "source"}]
    assert _evaluate(object_case, input_data={"meta": {"source": "web"}}) is True
    assert _evaluate(object_case, input_data={"meta": {"other": 1}}) is False


def test_ordering_compares_only_comparable_types():
    numbers = [{"path": "input.score", "op": "gt", "value": 5}]
    assert _evaluate(numbers, input_data={"score": 10}) is True
    assert _evaluate(numbers, input_data={"score": 3}) is False
    assert _evaluate(numbers, input_data={"score": "10"}) is False  # mixed types
    assert _evaluate(numbers, input_data={"score": True}) is False  # bool is not a score
    assert _evaluate(numbers, input_data={}) is False  # missing data never orders

    strings = [{"path": "input.date", "op": "lt", "value": "2026-01-01"}]
    assert _evaluate(strings, input_data={"date": "2025-12-31"}) is True
    assert _evaluate(strings, input_data={"date": "2026-01-02"}) is False


def test_nested_input_paths_resolve():
    condition = [{"path": "input.company.size", "op": "eq", "value": "large"}]
    assert _evaluate(condition, input_data={"company": {"size": "large"}}) is True
    assert _evaluate(condition, input_data={"company": "large"}) is False  # not a mapping
    assert _evaluate(condition, input_data={"company": {"size": {"n": 1}}}) is False


def test_all_conditions_must_hold():
    conditions = [
        {"path": "input.email", "op": "exists"},
        {"path": "input.source", "op": "eq", "value": "web"},
    ]
    assert _evaluate(conditions, input_data={"email": "a@b.c", "source": "web"}) is True
    assert _evaluate(conditions, input_data={"email": "a@b.c", "source": "ads"}) is False


def test_step_paths_resolve_previous_step_outputs():
    steps = {"Classify lead": {"output": {"category": "hot"}}}
    condition = [{"path": "steps.Classify lead.output.category", "op": "eq", "value": "hot"}]

    assert _evaluate(condition, steps=steps, step_names=["Classify lead"]) is True
    # The step exists by name but produced no usable output (e.g. it was skipped).
    assert _evaluate(condition, steps={}, step_names=["Classify lead"]) is False
    # Unknown step names resolve to null instead of raising.
    assert _evaluate(condition, steps={}, step_names=[]) is False


def test_longest_step_name_prefix_binds_at_runtime():
    # Steps "a" and "a.b" both exist: the path must bind to the longer name,
    # exactly as validation did when the version was published.
    steps = {
        "a": {"output": {"x": "short"}},
        "a.b": {"output": {"x": "long"}},
    }
    resolved = resolve_condition_path(
        "steps.a.b.output.x",
        {"input": {}, "steps": steps},
        ["a", "a.b"],
    )
    assert resolved == "long"


def test_resolve_returns_null_for_unknown_roots():
    assert resolve_condition_path("secrets.x", {"input": {}, "steps": {}}, []) is None
