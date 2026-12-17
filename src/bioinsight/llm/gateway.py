import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from inspect import isawaitable
from typing import Any

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from bioinsight.config import Settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.observability.logging import get_logger
from bioinsight.storage.repositories import UsageRepository

logger = get_logger(__name__)


class _InvalidModelOutput(Exception):
    pass


class LLMGateway:
    """Async OpenAI-compatible gateway with bounded retries and usage tracking."""

    def __init__(
        self,
        settings: Settings,
        *,
        usage_repository: UsageRepository,
        client: Any | None = None,
        retry_backoff_seconds: float = 0.25,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self.usage_repository = usage_repository
        self.retry_backoff_seconds = retry_backoff_seconds
        self._sleep = sleep
        self._configured = client is not None or bool(
            settings.llm_base_url.strip() and settings.llm_api_key.get_secret_value().strip()
        )
        if client is not None:
            self._owns_client = False
            self.client = client
        elif self._configured:
            self._owns_client = True
            self.client = AsyncOpenAI(
                api_key=settings.llm_api_key.get_secret_value(),
                base_url=settings.llm_base_url,
                timeout=settings.llm_timeout_seconds,
                max_retries=0,
            )
        else:
            # 首启允许没有模型配置：把错误推迟到真正调用时，而不是启动时崩掉
            self._owns_client = False
            self.client = None

    async def generate_text(
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        temperature: float = 0.0,
    ) -> LLMResult[str]:
        return await self._generate(
            task_id=task_id,
            messages=messages,
            temperature=temperature,
            json_mode=False,
            parser=lambda content: content,
        )

    async def generate_json[ContentT: BaseModel](
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        response_model: type[ContentT],
        temperature: float = 0.0,
    ) -> LLMResult[ContentT]:
        return await self._generate(
            task_id=task_id,
            messages=messages,
            temperature=temperature,
            json_mode=True,
            parser=response_model.model_validate_json,
        )

    async def _generate[OutputT](
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        temperature: float,
        json_mode: bool,
        parser: Callable[[str], OutputT],
    ) -> LLMResult[OutputT]:
        if not self._configured:
            raise BioInsightError(
                ErrorCode.LLM_NOT_CONFIGURED,
                "模型服务尚未配置，请先填写模型地址、模型名称与 API Key",
            )
        request_payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": [message.model_dump() for message in messages],
            "temperature": temperature,
        }
        if json_mode:
            request_payload["response_format"] = {"type": "json_object"}

        max_attempts = self.settings.llm_max_retries + 1
        for attempt in range(1, max_attempts + 1):
            started_at = time.perf_counter()
            try:
                response = await self.client.chat.completions.create(**request_payload)
            except Exception as exc:
                error = self._translate_exception(exc)
                if error is None:
                    raise
                if not error.retryable or attempt >= max_attempts:
                    raise self._with_attempts(error, attempt) from exc
                logger.warning(
                    "llm_call_retry",
                    extra={
                        "model_name": self.settings.llm_model,
                        "error_code": error.code.value,
                        "retry_count": attempt,
                    },
                )
                await self._sleep(self.retry_backoff_seconds * (2 ** (attempt - 1)))
                continue

            latency_ms = (time.perf_counter() - started_at) * 1000
            usage = self._extract_usage(response)
            request_id = getattr(response, "_request_id", None) or getattr(response, "id", None)
            model_name = getattr(response, "model", None) or self.settings.llm_model
            self.usage_repository.create(
                task_id=task_id,
                model_name=model_name,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                latency_ms=latency_ms,
                request_id=request_id,
            )

            try:
                content = self._extract_content(response)
                parsed = parser(content)
            except (ValidationError, json.JSONDecodeError, _InvalidModelOutput) as exc:
                error = BioInsightError(
                    ErrorCode.INVALID_MODEL_OUTPUT,
                    "model returned invalid structured output",
                )
                if attempt >= max_attempts:
                    raise self._with_attempts(error, attempt) from exc
                logger.warning(
                    "llm_output_retry",
                    extra={
                        "model_name": model_name,
                        "error_code": error.code.value,
                        "retry_count": attempt,
                    },
                )
                await self._sleep(self.retry_backoff_seconds * (2 ** (attempt - 1)))
                continue

            logger.info(
                "llm_call_completed",
                extra={
                    "model_name": model_name,
                    "request_id": request_id,
                    "prompt_tokens": usage.prompt_tokens,
                    "completion_tokens": usage.completion_tokens,
                    "token_usage": usage.total_tokens,
                    "latency_ms": latency_ms,
                    "retry_count": attempt - 1,
                },
            )
            return LLMResult[OutputT](
                content=parsed,
                model=model_name,
                request_id=request_id,
                usage=usage,
                latency_ms=latency_ms,
            )

        raise AssertionError("unreachable retry state")

    async def aclose(self) -> None:
        """Close the underlying OpenAI client when this gateway created it."""

        if not self._owns_client:
            return
        close = getattr(self.client, "close", None)
        if close is None:
            return
        result: Any = close()
        if isawaitable(result):
            await result

    @staticmethod
    def _extract_content(response: Any) -> str:
        try:
            content = response.choices[0].message.content
        except (AttributeError, IndexError, TypeError) as exc:
            raise _InvalidModelOutput("response has no assistant content") from exc
        if not isinstance(content, str) or not content.strip():
            raise _InvalidModelOutput("response has no assistant content")
        return content

    @staticmethod
    def _extract_usage(response: Any) -> TokenUsage:
        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(
            getattr(usage, "total_tokens", prompt_tokens + completion_tokens)
            or prompt_tokens + completion_tokens
        )
        return TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    @staticmethod
    def _translate_exception(exc: Exception) -> BioInsightError | None:
        # 余额不足是账号状态问题，重试只会继续失败，直接给出可操作提示
        if isinstance(exc, openai.APIStatusError) and exc.status_code == 402:
            return BioInsightError(
                ErrorCode.LLM_INSUFFICIENT_BALANCE,
                "模型账户余额不足，请充值或更换 API Key 后重试",
                details={"status": 402},
            )
        if isinstance(exc, openai.APITimeoutError):
            return BioInsightError(ErrorCode.TIMEOUT, "LLM request timed out")
        if isinstance(exc, openai.RateLimitError):
            return BioInsightError(ErrorCode.RATE_LIMITED, "LLM rate limit exceeded")
        if isinstance(exc, openai.InternalServerError):
            return BioInsightError(ErrorCode.UPSTREAM_UNAVAILABLE, "LLM upstream failed")
        if isinstance(exc, openai.APIConnectionError):
            return BioInsightError(ErrorCode.UPSTREAM_UNAVAILABLE, "LLM connection failed")
        if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
            return BioInsightError(ErrorCode.PERMISSION_DENIED, "LLM access was denied")
        if isinstance(exc, (openai.BadRequestError, openai.UnprocessableEntityError)):
            return BioInsightError(ErrorCode.INVALID_ARGUMENT, "LLM request was rejected")
        return None

    @staticmethod
    def _with_attempts(error: BioInsightError, attempts: int) -> BioInsightError:
        details = dict(error.details)
        details["attempts"] = attempts
        return BioInsightError(error.code, error.message, details=details)
