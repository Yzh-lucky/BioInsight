import io
import json
import logging

from bioinsight.observability.logging import StructuredFormatter, configure_logging, log_context


def test_log_context_and_structured_fields_are_emitted() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredFormatter())
    logger = logging.getLogger("bioinsight.test.structured")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False

    with log_context(trace_id="trace-1", session_id="session-1", task_id="task-1"):
        logger.info(
            "tool completed",
            extra={"tool_name": "search_literature", "latency_ms": 12.5},
        )
    logger.info("outside task context")

    first, second = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert first["message"] == "tool completed"
    assert first["level"] == "INFO"
    assert first["trace_id"] == "trace-1"
    assert first["session_id"] == "session-1"
    assert first["task_id"] == "task-1"
    assert first["tool_name"] == "search_literature"
    assert first["latency_ms"] == 12.5
    assert "trace_id" not in second
    assert "session_id" not in second
    assert "task_id" not in second


def test_sensitive_extra_fields_are_redacted() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredFormatter())
    logger = logging.getLogger("bioinsight.test.redaction")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False

    logger.info(
        "provider call",
        extra={
            "api_key": "do-not-log",
            "nested": {"authorization": "Bearer secret", "token_usage": 42},
        },
    )

    payload = json.loads(stream.getvalue())
    assert payload["api_key"] == "[REDACTED]"
    assert payload["nested"]["authorization"] == "[REDACTED]"
    assert payload["nested"]["token_usage"] == 42
    assert "do-not-log" not in stream.getvalue()
    assert "Bearer secret" not in stream.getvalue()


def test_configure_logging_sets_root_handler_and_level() -> None:
    root_logger = logging.getLogger()
    original_handlers = root_logger.handlers[:]
    original_level = root_logger.level
    stream = io.StringIO()

    try:
        configure_logging("DEBUG", stream=stream)
        assert root_logger.level == logging.DEBUG
        assert len(root_logger.handlers) == 1
        assert isinstance(root_logger.handlers[0].formatter, StructuredFormatter)

        logging.getLogger("bioinsight.test.configure").debug("configured")
        payload = json.loads(stream.getvalue())
        assert payload["message"] == "configured"
        assert payload["level"] == "DEBUG"
    finally:
        root_logger.handlers = original_handlers
        root_logger.setLevel(original_level)
