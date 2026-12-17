from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import openai
import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.config import Settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import TaskState
from bioinsight.llm.gateway import LLMGateway
from bioinsight.llm.schemas import LLMMessage
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import SessionRepository, TaskRepository, UsageRepository


class IntentPayload(BaseModel):
    intent: str
    query: str


def make_response(
    content: str,
    *,
    prompt_tokens: int = 12,
    completion_tokens: int = 4,
    request_id: str = "req-123",
) -> SimpleNamespace:
    return SimpleNamespace(
        id="chatcmpl-123",
        model="deepseek-v4-flash",
        _request_id=request_id,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


def make_client(*results: object) -> SimpleNamespace:
    create = AsyncMock(side_effect=list(results))
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="secret-api-key",
        ncbi_email="developer@example.com",
        llm_max_retries=1,
    )


@pytest.fixture
def usage_repository() -> Iterator[UsageRepository]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as session:
        SessionRepository(session).create("session-1")
        TaskRepository(session).save(
            TaskState(
                session_id="session-1",
                task_id="task-1",
                user_intent="Find TP53 literature",
            )
        )
        yield UsageRepository(session)
    engine.dispose()


@pytest.mark.asyncio
async def test_generate_text_returns_content_and_records_usage(
    settings: Settings,
    usage_repository: UsageRepository,
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = make_response("TP53 is a tumor suppressor.")
    client = make_client(response)
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    result = await gateway.generate_text(
        task_id="task-1",
        messages=[LLMMessage(role="user", content="Summarize TP53")],
    )

    assert result.content == "TP53 is a tumor suppressor."
    assert result.model == "deepseek-v4-flash"
    assert result.request_id == "req-123"
    assert result.usage.prompt_tokens == 12
    assert result.usage.completion_tokens == 4
    assert result.usage.total_tokens == 16
    assert result.latency_ms >= 0

    records = usage_repository.list_for_task("task-1")
    assert len(records) == 1
    assert records[0].model_name == "deepseek-v4-flash"
    assert records[0].prompt_tokens == 12
    assert records[0].completion_tokens == 4
    assert records[0].total_tokens == 16
    assert records[0].request_id == "req-123"
    assert records[0].latency_ms == result.latency_ms
    assert "secret-api-key" not in caplog.text


@pytest.mark.asyncio
async def test_generate_json_returns_validated_model(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    response = make_response('{"intent": "search_literature", "query": "TP53 cancer"}')
    client = make_client(response)
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    result = await gateway.generate_json(
        task_id="task-1",
        messages=[LLMMessage(role="user", content="Parse the request")],
        response_model=IntentPayload,
    )

    assert result.content == IntentPayload(intent="search_literature", query="TP53 cancer")
    request_kwargs = client.chat.completions.create.await_args.kwargs
    assert request_kwargs["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_timeout_is_retried(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    request = httpx2.Request("POST", "https://api.example.test/v1/chat/completions")
    timeout_error = openai.APITimeoutError(request=request)
    client = make_client(timeout_error, make_response("recovered"))
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    result = await gateway.generate_text(
        task_id="task-1",
        messages=[LLMMessage(role="user", content="Retry timeout")],
    )

    assert result.content == "recovered"
    assert client.chat.completions.create.await_count == 2


@pytest.mark.asyncio
async def test_rate_limit_is_retried(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    request = httpx2.Request("POST", "https://api.example.test/v1/chat/completions")
    response = httpx2.Response(429, request=request)
    rate_limit_error = openai.RateLimitError("rate limited", response=response, body=None)
    client = make_client(rate_limit_error, make_response("recovered"))
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    result = await gateway.generate_text(
        task_id="task-1",
        messages=[LLMMessage(role="user", content="Retry rate limit")],
    )

    assert result.content == "recovered"
    assert client.chat.completions.create.await_count == 2


@pytest.mark.asyncio
async def test_server_error_is_retried(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    request = httpx2.Request("POST", "https://api.example.test/v1/chat/completions")
    response = httpx2.Response(503, request=request)
    server_error = openai.InternalServerError("server error", response=response, body=None)
    client = make_client(server_error, make_response("recovered"))
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    result = await gateway.generate_text(
        task_id="task-1",
        messages=[LLMMessage(role="user", content="Retry server error")],
    )

    assert result.content == "recovered"
    assert client.chat.completions.create.await_count == 2


@pytest.mark.asyncio
async def test_invalid_json_is_retried_and_then_reported(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    client = make_client(make_response("not-json"), make_response("still-not-json"))
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    with pytest.raises(BioInsightError) as exc_info:
        await gateway.generate_json(
            task_id="task-1",
            messages=[LLMMessage(role="user", content="Return JSON")],
            response_model=IntentPayload,
        )

    assert exc_info.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert client.chat.completions.create.await_count == 2
    assert len(usage_repository.list_for_task("task-1")) == 2


def test_gateway_constructs_client_from_settings(
    settings: Settings,
    usage_repository: UsageRepository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setattr("bioinsight.llm.gateway.AsyncOpenAI", FakeAsyncOpenAI)

    gateway = LLMGateway(settings, usage_repository=usage_repository)

    assert isinstance(gateway.client, FakeAsyncOpenAI)
    assert captured["api_key"] == "secret-api-key"
    assert captured["base_url"] == "https://api.example.test/v1"
    assert captured["timeout"] == 60.0
    assert captured["max_retries"] == 0


@pytest.mark.asyncio
async def test_authentication_error_is_not_retried(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    request = httpx2.Request("POST", "https://api.example.test/v1/chat/completions")
    response = httpx2.Response(401, request=request)
    auth_error = openai.AuthenticationError("denied", response=response, body=None)
    client = make_client(auth_error)
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    with pytest.raises(BioInsightError) as exc_info:
        await gateway.generate_text(
            task_id="task-1",
            messages=[LLMMessage(role="user", content="No retry")],
        )

    assert exc_info.value.code is ErrorCode.PERMISSION_DENIED
    assert client.chat.completions.create.await_count == 1


@pytest.mark.asyncio
async def test_insufficient_balance_is_reported_without_retry(
    settings: Settings,
    usage_repository: UsageRepository,
) -> None:
    """余额不足重试只会继续失败，必须直接给出可操作提示。"""

    request = httpx2.Request("POST", "https://api.example.test/v1/chat/completions")
    response = httpx2.Response(402, request=request)
    payment_error = openai.APIStatusError("insufficient balance", response=response, body=None)
    client = make_client(payment_error)
    gateway = LLMGateway(settings, usage_repository=usage_repository, client=client)

    with pytest.raises(BioInsightError) as exc_info:
        await gateway.generate_text(
            task_id="task-1",
            messages=[LLMMessage(role="user", content="No balance")],
        )

    assert exc_info.value.code is ErrorCode.LLM_INSUFFICIENT_BALANCE
    assert "余额不足" in exc_info.value.message
    assert exc_info.value.retryable is False
    assert client.chat.completions.create.await_count == 1

@pytest.mark.asyncio
async def test_generate_without_model_configuration_fails_fast(
    usage_repository: UsageRepository,
) -> None:
    unconfigured = Settings(
        _env_file=None,
        llm_base_url="",
        llm_model="",
        llm_api_key="",
        ncbi_email="",
    )
    gateway = LLMGateway(unconfigured, usage_repository=usage_repository)

    with pytest.raises(BioInsightError) as exc_info:
        await gateway.generate_text(
            task_id="task-1",
            messages=[LLMMessage(role="user", content="Hello")],
        )

    assert exc_info.value.code is ErrorCode.LLM_NOT_CONFIGURED
    assert exc_info.value.retryable is False
    await gateway.aclose()
