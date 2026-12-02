from collections.abc import Iterator

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.models import TaskState, ToolError, ToolResult
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import SessionRepository, TaskRepository, ToolCallRepository
from bioinsight.tools.base import ToolContext
from bioinsight.tools.executor import ToolExecutor
from bioinsight.tools.registry import ToolRegistry


class EchoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str


class EchoOutput(BaseModel):
    echoed: str


def success(value: str) -> ToolResult[EchoOutput]:
    return ToolResult[EchoOutput](
        ok=True,
        data=EchoOutput(echoed=value),
        source="fake",
    )


def failure(code: ErrorCode) -> ToolResult[EchoOutput]:
    return ToolResult[EchoOutput](
        ok=False,
        error=ToolError(code=code, message=code.value),
        source="fake",
    )


class FakeTool:
    name = "echo"
    description = "Echo arguments"
    input_model = EchoInput

    def __init__(self, outcomes: list[ToolResult[EchoOutput] | Exception]) -> None:
        self.outcomes = outcomes
        self.calls: list[EchoInput] = []

    async def run(
        self,
        arguments: EchoInput,
        context: ToolContext,
    ) -> ToolResult[EchoOutput]:
        del context
        self.calls.append(arguments)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="llm-secret",
        ncbi_email="developer@example.com",
        tool_max_retries=2,
    )


@pytest.fixture
def tool_call_repository() -> Iterator[ToolCallRepository]:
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
                user_intent="Execute a tool",
            )
        )
        yield ToolCallRepository(session)
    engine.dispose()


def context() -> ToolContext:
    return ToolContext(
        trace_id="trace-1",
        session_id="session-1",
        task_id="task-1",
        step=1,
    )


def executor(
    settings: Settings,
    tool: FakeTool,
    repository: ToolCallRepository,
) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(tool)
    return ToolExecutor(
        settings,
        registry=registry,
        tool_call_repository=repository,
        retry_backoff_seconds=0,
    )


@pytest.mark.asyncio
async def test_execute_valid_arguments_and_record_trace(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    tool = FakeTool([success("TP53")])
    result = await executor(settings, tool, tool_call_repository).execute(
        "echo",
        {"value": "TP53"},
        context(),
    )

    assert result.ok is True
    assert result.data == EchoOutput(echoed="TP53")
    assert len(tool.calls) == 1
    records = tool_call_repository.list_for_task("task-1")
    assert len(records) == 1
    record = records[0]
    assert record.trace_id == "trace-1"
    assert record.tool_name == "echo"
    assert record.tool_input == {"value": "TP53"}
    assert record.tool_output_summary == {"echoed": "TP53"}
    assert record.status == "success"
    assert record.retry_count == 0
    assert record.error_code is None
    assert record.latency_ms is not None and record.latency_ms >= 0


@pytest.mark.asyncio
async def test_invalid_arguments_are_converted_to_tool_result(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    tool = FakeTool([success("unused")])
    result = await executor(settings, tool, tool_call_repository).execute(
        "echo",
        {"unexpected": "field"},
        context(),
    )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.INVALID_ARGUMENT
    assert tool.calls == []
    records = tool_call_repository.list_for_task("task-1")
    assert len(records) == 1
    assert records[0].status == "failed"
    assert records[0].error_code == ErrorCode.INVALID_ARGUMENT.value


@pytest.mark.asyncio
async def test_unknown_tool_is_converted_to_tool_result(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    registry = ToolRegistry()
    executor_instance = ToolExecutor(
        settings,
        registry=registry,
        tool_call_repository=tool_call_repository,
        retry_backoff_seconds=0,
    )

    result = await executor_instance.execute("missing-tool", {}, context())

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.INVALID_ARGUMENT


@pytest.mark.asyncio
async def test_non_retryable_error_is_not_retried(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    tool = FakeTool([failure(ErrorCode.NOT_FOUND), success("unused")])
    result = await executor(settings, tool, tool_call_repository).execute(
        "echo",
        {"value": "missing"},
        context(),
    )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.NOT_FOUND
    assert len(tool.calls) == 1
    record = tool_call_repository.list_for_task("task-1")[0]
    assert record.retry_count == 0
    assert record.error_code == ErrorCode.NOT_FOUND.value


@pytest.mark.asyncio
async def test_timeout_is_retried_until_limit(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    tool = FakeTool([failure(ErrorCode.TIMEOUT) for _ in range(3)])
    result = await executor(settings, tool, tool_call_repository).execute(
        "echo",
        {"value": "slow"},
        context(),
    )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.TIMEOUT
    assert len(tool.calls) == 3
    record = tool_call_repository.list_for_task("task-1")[0]
    assert record.retry_count == 2
    assert record.error_code == ErrorCode.TIMEOUT.value


@pytest.mark.asyncio
async def test_rate_limited_error_retries_and_succeeds(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    tool = FakeTool([failure(ErrorCode.RATE_LIMITED), success("recovered")])
    result = await executor(settings, tool, tool_call_repository).execute(
        "echo",
        {"value": "retry"},
        context(),
    )

    assert result.ok is True
    assert result.data == EchoOutput(echoed="recovered")
    assert len(tool.calls) == 2
    record = tool_call_repository.list_for_task("task-1")[0]
    assert record.status == "success"
    assert record.retry_count == 1
    assert record.error_code is None


@pytest.mark.asyncio
async def test_unexpected_exception_does_not_escape_executor(
    settings: Settings,
    tool_call_repository: ToolCallRepository,
) -> None:
    tool = FakeTool([RuntimeError("boom")])
    result = await executor(settings, tool, tool_call_repository).execute(
        "echo",
        {"value": "crash"},
        context(),
    )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.INTERNAL_ERROR
    assert result.error.retryable is False
    record = tool_call_repository.list_for_task("task-1")[0]
    assert record.error_code == ErrorCode.INTERNAL_ERROR.value
