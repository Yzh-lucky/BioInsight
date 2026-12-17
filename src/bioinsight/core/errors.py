from collections.abc import Mapping
from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    """Stable machine-readable error categories."""

    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"
    NOT_FOUND = "NOT_FOUND"
    AMBIGUOUS_ENTITY = "AMBIGUOUS_ENTITY"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    LLM_INSUFFICIENT_BALANCE = "LLM_INSUFFICIENT_BALANCE"
    LLM_NOT_CONFIGURED = "LLM_NOT_CONFIGURED"
    MAX_STEPS_EXCEEDED = "MAX_STEPS_EXCEEDED"
    INTERNAL_ERROR = "INTERNAL_ERROR"

    @property
    def retryable(self) -> bool:
        return self.value in _RETRYABLE_ERROR_CODES


_RETRYABLE_ERROR_CODES = frozenset(
    {
        ErrorCode.TIMEOUT.value,
        ErrorCode.RATE_LIMITED.value,
        ErrorCode.UPSTREAM_UNAVAILABLE.value,
        ErrorCode.INVALID_MODEL_OUTPUT.value,
    }
)


class BioInsightError(Exception):
    """Base exception with a stable code and serializable error payload."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})

    @property
    def retryable(self) -> bool:
        return self.code.retryable

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
            "details": self.details,
        }


class ToolError(BioInsightError):
    """Error raised at a tool execution boundary."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        tool_name: str,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(code, message, details=details)
        self.tool_name = tool_name

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        payload["tool_name"] = self.tool_name
        return payload
