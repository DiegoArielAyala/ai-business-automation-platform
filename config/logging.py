"""Logging formatters.

Local/dev gets a compact human-readable line; production gets one JSON object
per line so the platform log viewer (Render/Fly/VPS journald/Loki) can parse
and filter without a custom pipeline.

Only standard library — no extra dependency (AGENTS.md: justify dependencies).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    """Format a log record as a single JSON line.

    Extra fields attached via ``logger.info("msg", extra={...})`` are included.
    ``exc_info`` is rendered as the exception text so stack traces survive but
    stay inside the JSON payload.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        # Contextual extras (request id, run id, ...) without clobbering core keys.
        for key, value in record.__dict__.items():
            if key not in _RESERVED and key not in payload and not key.startswith("_"):
                try:
                    json.dumps(value)
                except (TypeError, ValueError):
                    payload[key] = str(value)
                else:
                    payload[key] = value
        return json.dumps(payload, ensure_ascii=False)


_RESERVED = {
    "args",
    "asctime",
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "thread",
    "threadName",
    "taskName",
}


def build_logging_config(*, json_output: bool, level: str = "INFO") -> dict:
    """Return a Django LOGGING dict for the current environment.

    One handler on the root logger; app loggers only tune their level and
    propagate. That keeps output single-line and lets pytest's caplog (which
    hooks the root) observe application records.
    """
    formatter = {
        "()": "config.logging.JsonFormatter" if json_output else "logging.Formatter",
    }
    if not json_output:
        formatter["format"] = "%(asctime)s %(levelname)s %(name)s %(message)s"

    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json" if json_output else "plain": formatter},
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "json" if json_output else "plain",
            },
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            "django": {"level": level},
            "django.server": {"level": "INFO"},
            "apps": {"level": level},
        },
    }
