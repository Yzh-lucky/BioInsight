import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from bioinsight.config import Settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.domain.models import ToolResult
from bioinsight.observability.logging import get_logger, log_context
from bioinsight.storage.repositories import ToolCallRepository
from bioinsight.tools.base import ToolContext
from bioinsight.tools.registry import ToolRegistration, ToolRegistry

logger = get_logger(__name__)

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


class _InvalidArguments(Exception):
    def __init__(self, message: str, *, suggestions: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.suggestions = suggestions or []


class ToolExecutor:
    """Validated, bounded and traceable tool execution boundary."""

    def __init__(
        self,
        settings: Settings,
        *,
        registry: ToolRegistry,
        tool_call_repository: ToolCallRepository,
        retry_backoff_seconds: float = 0.1,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.tool_call_repository = tool_call_repository
        self.retry_backoff_seconds = retry_backoff_seconds
        self._sleep = sleep

    async def execute(
        self,
        tool_name: str,
        arguments: BaseModel | Mapping[str, Any],
        context: ToolContext,
    ) -> ToolResult[Any]:
        with log_context(
            trace_id=context.trace_id,
            session_id=context.session_id,
            task_id=context.task_id,
        ):
            started_at = time.perf_counter()
            input_summary: dict[str, Any] = {"arguments": self._summarize(arguments)}
            retry_count = 0

            try:
                raw_arguments = self._raw_arguments(arguments)
                input_summary = self._input_summary(raw_arguments)
                registration = self.registry.get(tool_name)
                validated = self._validate_arguments(registration, raw_arguments)
                result, retry_count = await self._run_with_retries(
                    registration,
                    validated,
                    context,
                )
            except KeyError as exc:
                result = self._failure(ErrorCode.INVALID_ARGUMENT, str(exc))
            except _InvalidArguments as exc:
                result = self._failure(
                    ErrorCode.INVALID_ARGUMENT,
                    exc.message,
                    suggestions=exc.suggestions,
                )
            except Exception as exc:
                result = self._exception_result(exc)

            latency_ms = (time.perf_counter() - started_at) * 1000
            output_summary = self._output_summary(result)
            error_code = result.error.code.value if result.error is not None else None
            self._record_call(
                tool_name=tool_name,
                input_summary=input_summary,
                output_summary=output_summary,
                latency_ms=latency_ms,
                retry_count=retry_count,
                error_code=error_code,
                context=context,
            )
            logger.info(
                "tool_execution_completed",
                extra={
                    "tool_name": tool_name,
                    "tool_input": input_summary,
                    "tool_output_summary": output_summary,
                    "latency_ms": latency_ms,
                    "error_code": error_code,
                    "retry_count": retry_count,
                    "status": "success" if result.ok else "failed",
                },
            )
            return result

    async def _run_with_retries(
        self,
        registration: ToolRegistration,
        arguments: BaseModel,
        context: ToolContext,
    ) -> tuple[ToolResult[Any], int]:
        max_retries = self.settings.tool_max_retries
        max_attempts = max_retries + 1
        last_result: ToolResult[Any] | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                result = await registration.tool.run(arguments, context)
            except Exception as exc:
                result = self._exception_result(exc)

            if result.ok:
                return result, attempt - 1
            last_result = result
            if result.error is None or not result.error.retryable or attempt >= max_attempts:
                return result, attempt - 1

            logger.warning(
                "tool_execution_retry",
                extra={
                    "tool_name": registration.name,
                    "error_code": result.error.code.value,
                    "retry_count": attempt,
                },
            )
            await self._sleep(self.retry_backoff_seconds * (2 ** (attempt - 1)))

        if last_result is not None:
            return last_result, max_retries
        return self._failure(ErrorCode.INTERNAL_ERROR, "tool execution produced no result"), 0

    def _validate_arguments(
        self,
        registration: ToolRegistration,
        raw_arguments: dict[str, Any],
    ) -> BaseModel:
        allowed_fields = set(registration.input_model.model_fields)
        unknown_fields = sorted(set(raw_arguments) - allowed_fields)
        if unknown_fields:
            raise _InvalidArguments(
                f"unknown arguments for tool {registration.name}",
                suggestions=[f"unknown field: {field}" for field in unknown_fields],
            )
        try:
            return registration.input_model.model_validate(raw_arguments)
        except ValidationError as exc:
            suggestions = [
                f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                for error in exc.errors()[:5]
            ]
            raise _InvalidArguments(
                f"invalid arguments for tool {registration.name}",
                suggestions=suggestions,
            ) from exc

    @staticmethod
    def _raw_arguments(arguments: BaseModel | Mapping[str, Any]) -> dict[str, Any]:
        if isinstance(arguments, BaseModel):
            return arguments.model_dump(mode="python")
        if isinstance(arguments, Mapping):
            return dict(arguments)
        raise _InvalidArguments("tool arguments must be an object")

    @staticmethod
    def _exception_result(exc: Exception) -> ToolResult[Any]:
        if isinstance(exc, BioInsightError):
            code = exc.code
            message = exc.message
        elif isinstance(exc, TimeoutError):
            code = ErrorCode.TIMEOUT
            message = "tool execution timed out"
        else:
            code = ErrorCode.INTERNAL_ERROR
            message = "tool execution failed unexpectedly"
        return ToolResult[Any](
            ok=False,
            error=ToolErrorPayload(code=code, message=message),
            source="ToolExecutor",
        )

    @staticmethod
    def _failure(
        code: ErrorCode,
        message: str,
        *,
        suggestions: list[str] | None = None,
    ) -> ToolResult[Any]:
        return ToolResult[Any](
            ok=False,
            error=ToolErrorPayload(
                code=code,
                message=message,
                suggestions=suggestions or [],
            ),
            source="ToolExecutor",
        )

    def _record_call(
        self,
        *,
        tool_name: str,
        input_summary: dict[str, Any],
        output_summary: dict[str, Any] | None,
        latency_ms: float,
        retry_count: int,
        error_code: str | None,
        context: ToolContext,
    ) -> None:
        if context.task_id is None:
            return
        try:
            self.tool_call_repository.create(
                task_id=context.task_id,
                trace_id=context.trace_id,
                tool_name=tool_name,
                tool_input=input_summary,
                tool_output_summary=output_summary,
                status="failed" if error_code else "success",
                error_code=error_code,
                latency_ms=latency_ms,
                retry_count=retry_count,
            )
        except Exception:
            logger.exception("tool_call_record_failed", extra={"tool_name": tool_name})

    def _input_summary(self, arguments: dict[str, Any]) -> dict[str, Any]:
        summary = self._summarize(arguments)
        return summary if isinstance(summary, dict) else {"arguments": summary}

    def _output_summary(self, result: ToolResult[Any]) -> dict[str, Any] | None:
        if result.data is None:
            return None
        summary = self._summarize(result.data)
        return summary if isinstance(summary, dict) else {"data": summary}

    @classmethod
    def _summarize(cls, value: Any) -> Any:
        if isinstance(value, BaseModel):
            return cls._summarize(value.model_dump(mode="json"))
        if isinstance(value, Mapping):
            return {
                str(key): "[REDACTED]"
                if str(key).lower().replace("-", "_") in _SENSITIVE_KEYS
                else cls._summarize(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple, set, frozenset)):
            return [cls._summarize(item) for item in list(value)[:10]]
        if isinstance(value, str):
            return value if len(value) <= 200 else f"{value[:200]}..."
        return value
