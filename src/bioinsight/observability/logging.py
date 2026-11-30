import json
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, TextIO

from pydantic import SecretStr

_TRACE_ID: ContextVar[str | None] = ContextVar("trace_id", default=None)
_SESSION_ID: ContextVar[str | None] = ContextVar("session_id", default=None)
_TASK_ID: ContextVar[str | None] = ContextVar("task_id", default=None)

_CONTEXT_FIELDS = frozenset({"trace_id", "session_id", "task_id"})
_STANDARD_RECORD_FIELDS = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "taskName",
        "message",
        "asctime",
    }
)
_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "password",
        "secret",
        "access_token",
        "refresh_token",
        "token",
    }
)


@contextmanager
def log_context(
    *,
    trace_id: str | None = None,
    session_id: str | None = None,
    task_id: str | None = None,
) -> Iterator[None]:
    """Attach request/task identifiers to logs emitted in the current context."""

    tokens = []
    if trace_id is not None:
        tokens.append((_TRACE_ID, _TRACE_ID.set(trace_id)))
    if session_id is not None:
        tokens.append((_SESSION_ID, _SESSION_ID.set(session_id)))
    if task_id is not None:
        tokens.append((_TASK_ID, _TASK_ID.set(task_id)))

    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)


def _sanitize_value(value: Any, key: str | None = None) -> Any:
    if key is not None and key.lower().replace("-", "_") in _SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, SecretStr):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {
            str(item_key): _sanitize_value(item_value, str(item_key))
            for item_key, item_value in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_sanitize_value(item) for item in value]
    return value


class StructuredFormatter(logging.Formatter):
    """Serialize log records as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        for field_name, variable in (
            ("trace_id", _TRACE_ID),
            ("session_id", _SESSION_ID),
            ("task_id", _TASK_ID),
        ):
            value = variable.get()
            if value is not None:
                payload[field_name] = value

        for field_name, value in record.__dict__.items():
            if field_name in _STANDARD_RECORD_FIELDS or field_name in _CONTEXT_FIELDS:
                continue
            payload[field_name] = _sanitize_value(value, field_name)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO", *, stream: TextIO | None = None) -> None:
    """Configure the root logger to emit structured JSON logs."""

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(level.upper())
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredFormatter())
    root_logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
