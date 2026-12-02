from collections.abc import Iterator, Sequence
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.runtime import AgentRuntime
from bioinsight.config import Settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.enums import StepStatus, TaskStatus
from bioinsight.domain.models import TaskState, ToolResult
from bioinsight.llm.gateway import LLMGateway
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import (
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
    UsageRepository,
)
from bioinsight.tools.base import ToolContext
from bioinsight.tools.executor import ToolExecutor
from bioinsight.tools.ncbi_gene import NCBIGeneTool
from bioinsight.tools.pubmed import PubMedSearchTool
from bioinsight.tools.registry import ToolRegistry


class IntentPayload(BaseModel):
    intent: str
    query: str


class EchoInput(BaseModel):
    query: str


class FakeGateway:
    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self.payloads = list(payloads)

    async def generate_json(
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        response_model: type[BaseModel],
        temperature: float = 0.0,
    ) -> LLMResult[Any]:
        del task_id, messages, temperature
        return LLMResult[Any](
            content=response_model.model_validate(self.payloads.pop(0)),
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


class EchoTool:
    name = "echo"
    description = "Echo a query for failure-injection tests."
    input_model = EchoInput

    def __init__(self) -> None:
        self.calls = 0

    async def run(
        self,
        arguments: EchoInput,
        context: ToolContext,
    ) -> ToolResult[dict[str, str]]:
        del context
        self.calls += 1
        return ToolResult[dict[str, str]](
            ok=True,
            data={"query": arguments.query},
            source="Test",
        )


@pytest.fixture
def db_session() -> Iterator[Session]:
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
                user_intent="Failure injection task",
            )
        )
        yield session
    engine.dispose()


def configured_settings(
    *,
    tool_retries: int = 1,
    llm_retries: int = 1,
    agent_max_steps: int = 5,
) -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="secret-api-key",
        ncbi_email="developer@example.com",
        llm_max_retries=llm_retries,
        tool_max_retries=tool_retries,
        agent_max_steps=agent_max_steps,
    )


def executor_for(
    settings: Settings,
    db_session: Session,
    tool: Any,
) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(tool)
    return ToolExecutor(
        settings,
        registry=registry,
        tool_call_repository=ToolCallRepository(db_session),
        retry_backoff_seconds=0,
    )


@pytest.mark.asyncio
async def test_pubmed_timeout_is_retried_and_traced(
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("simulated PubMed timeout", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = PubMedSearchTool(configured_settings(), client=client)
    executor = executor_for(configured_settings(), db_session, tool)

    result = await executor.execute(
        tool.name,
        {"query": "TP53"},
        ToolContext(trace_id="trace-pubmed-timeout", task_id="task-1"),
    )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.TIMEOUT
    assert attempts == 2
    call = ToolCallRepository(db_session).list_for_task("task-1")[0]
    assert call.error_code == ErrorCode.TIMEOUT.value
    assert call.retry_count == 1
    assert "tool_execution_retry" in caplog.text
    await client.aclose()


@pytest.mark.asyncio
async def test_ncbi_429_is_retried_and_traced(db_session: Session) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(429, request=request, json={"error": "rate limited"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = NCBIGeneTool(configured_settings(), client=client)
    executor = executor_for(configured_settings(), db_session, tool)

    result = await executor.execute(
        tool.name,
        {"gene_symbol": "TP53", "species": "human"},
        ToolContext(trace_id="trace-ncbi-429", task_id="task-1"),
    )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.RATE_LIMITED
    assert attempts == 2
    call = ToolCallRepository(db_session).list_for_task("task-1")[0]
    assert call.error_code == ErrorCode.RATE_LIMITED.value
    assert call.retry_count == 1
    await client.aclose()


def llm_response(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        id="chatcmpl-failure",
        model="deepseek-v4-flash",
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=5, total_tokens=25),
    )


@pytest.mark.asyncio
async def test_deepseek_invalid_json_is_retried_then_reported(
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    create = AsyncMock(side_effect=[llm_response("not-json"), llm_response("still-not-json")])
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
    )
    gateway = LLMGateway(
        configured_settings(llm_retries=1),
        usage_repository=UsageRepository(db_session),
        client=client,
        retry_backoff_seconds=0,
    )

    with pytest.raises(BioInsightError) as exc_info:
        await gateway.generate_json(
            task_id="task-1",
            messages=[LLMMessage(role="user", content="Return JSON")],
            response_model=IntentPayload,
        )

    assert exc_info.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert create.await_count == 2
    assert len(UsageRepository(db_session).list_for_task("task-1")) == 2
    assert "llm_output_retry" in caplog.text
    assert "secret-api-key" not in caplog.text


@pytest.mark.asyncio
async def test_empty_pubmed_search_returns_no_fabricated_pmids(db_session: Session) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json={"esearchresult": {"count": "0", "idlist": []}},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = PubMedSearchTool(configured_settings(), client=client)
    executor = executor_for(configured_settings(), db_session, tool)

    result = await executor.execute(
        tool.name,
        {"query": "no matching biomedical term"},
        ToolContext(trace_id="trace-empty-search", task_id="task-1"),
    )

    assert result.ok is True
    assert result.data is not None
    assert result.data.pmids == []
    assert result.data.count == 0
    call = ToolCallRepository(db_session).list_for_task("task-1")[0]
    assert call.status == "success"
    await client.aclose()


@pytest.mark.asyncio
async def test_agent_max_steps_stops_bounded_execution(db_session: Session) -> None:
    gateway = FakeGateway(
        [
            {
                "user_intent": "literature_search",
                "entities": {
                    "gene_symbol": "TP53",
                    "species": "human",
                    "literature_query": "TP53",
                },
                "assumptions": [],
                "clarification_needed": None,
            },
            {
                "steps": [
                    {
                        "step_id": "step-1",
                        "tool_name": "echo",
                        "args": {"query": "one"},
                        "depends_on": [],
                        "purpose": "First step.",
                    },
                    {
                        "step_id": "step-2",
                        "tool_name": "echo",
                        "args": {"query": "two"},
                        "depends_on": [],
                        "purpose": "Second step.",
                    },
                ]
            },
        ]
    )
    tool = EchoTool()
    registry = ToolRegistry()
    registry.register(tool)
    runtime = AgentRuntime(
        configured_settings(agent_max_steps=1, tool_retries=0),
        gateway=gateway,  # type: ignore[arg-type]
        registry=registry,
        task_repository=TaskRepository(db_session),
        tool_call_repository=ToolCallRepository(db_session),
        session_repository=SessionRepository(db_session),
        retry_backoff_seconds=0,
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-max-steps",
        user_message="Run two steps.",
        trace_id="trace-max-steps",
    )

    assert result.status is TaskStatus.FAILED
    assert result.errors[0].code is ErrorCode.MAX_STEPS_EXCEEDED
    assert result.steps_executed == 1
    assert tool.calls == 1
    state = TaskRepository(db_session).get_state("task-max-steps")
    assert state is not None
    assert [step.status for step in state.steps] == [
        StepStatus.COMPLETED,
        StepStatus.SKIPPED,
    ]
