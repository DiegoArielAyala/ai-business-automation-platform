"""Structured logging: JSON formatter and per-environment LOGGING config."""

import json
import logging

from config.logging import JsonFormatter, build_logging_config


def _record(**extra):
    record = logging.LogRecord(
        name="apps.executions.services",
        level=logging.INFO,
        pathname="/app/apps/executions/services.py",
        lineno=42,
        msg="processed run %s",
        args=(7,),
        exc_info=None,
    )
    # Logger.makeRecord() copies ``extra`` onto the record; replicate that here.
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_emits_one_object_with_core_fields():
    line = JsonFormatter().format(_record())

    payload = json.loads(line)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "apps.executions.services"
    assert payload["message"] == "processed run 7"
    assert payload["timestamp"].endswith("+00:00")


def test_json_formatter_includes_extra_context():
    line = JsonFormatter().format(_record(run_id=42, organization="acme"))

    payload = json.loads(line)
    assert payload["run_id"] == 42
    assert payload["organization"] == "acme"


def test_json_formatter_keeps_exceptions_inside_the_json():
    try:
        raise ValueError("boom with 'quotes'")
    except ValueError:
        import sys

        record = _record()
        record.exc_info = sys.exc_info()

    payload = json.loads(JsonFormatter().format(record))

    assert "boom with 'quotes'" in payload["exception"]
    assert "ValueError" in payload["exception"]


def test_json_formatter_serializes_non_jsonable_extras_as_strings():
    from datetime import datetime

    line = JsonFormatter().format(_record(when=datetime(2026, 1, 1)))

    payload = json.loads(line)
    assert payload["when"] == "2026-01-01 00:00:00"


def test_local_config_uses_plain_text_and_production_uses_json():
    local = build_logging_config(json_output=False)
    production = build_logging_config(json_output=True)

    assert local["formatters"]["plain"]["format"].startswith("%(asctime)s")
    assert "json" in production["formatters"]
    assert production["formatters"]["json"]["()"] == "config.logging.JsonFormatter"


def test_config_does_not_disable_existing_loggers():
    config = build_logging_config(json_output=True)
    assert config["disable_existing_loggers"] is False
