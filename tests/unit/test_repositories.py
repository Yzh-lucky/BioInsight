from collections.abc import Iterator
from datetime import UTC
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import TaskState
from bioinsight.storage.db import get_engine, init_db
from bioinsight.storage.repositories import (
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
    UsageRepository,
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
        yield session
    engine.dispose()


def test_development_engine_initializes_sqlite_file() -> None:
    project_root = Path(__file__).resolve().parents[2]
    with TemporaryDirectory(dir=project_root) as temp_dir:
        db_path = Path(temp_dir) / "bioinsight.db"
        engine = get_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
        init_db(engine)

        assert {
            "sessions",
            "messages",
            "tasks",
            "tool_calls",
            "llm_usage",
            "session_artifacts",
        }.issubset(inspect(engine).get_table_names())
        engine.dispose()


def test_session_and_message_create_and_read(db_session: Session) -> None:
    repository = SessionRepository(db_session)

    session_record = repository.create("session-1")
    message = repository.add_message(
        session_id="session-1",
        role="user",
        content="Find TP53 literature",
        task_id="task-1",
    )

    assert session_record.session_id == "session-1"
    assert repository.get("session-1") is not None
    assert message.message_id is not None
    assert message.role == "user"
    assert message.content == "Find TP53 literature"
    assert repository.list_messages("session-1") == [message]


def test_task_repository_saves_and_reads_domain_state(db_session: Session) -> None:
    SessionRepository(db_session).create("session-1")
    repository = TaskRepository(db_session)
    state = TaskState(
        session_id="session-1",
        task_id="task-1",
        user_intent="Find TP53 literature",
    )

    record = repository.save(state)
    loaded = repository.get_state("task-1")

    assert record.task_id == "task-1"
    assert record.status == TaskStatus.CREATED.value
    assert loaded == state

    state.status = TaskStatus.COMPLETED
    state.step_count = 2
    repository.save(state)
    updated = repository.get_state("task-1")

    assert updated is not None
    assert updated.status is TaskStatus.COMPLETED
    assert updated.step_count == 2


def test_tool_call_repository_creates_and_lists_records(db_session: Session) -> None:
    SessionRepository(db_session).create("session-1")
    TaskRepository(db_session).save(
        TaskState(
            session_id="session-1",
            task_id="task-1",
            user_intent="Find TP53 literature",
        )
    )
    repository = ToolCallRepository(db_session)

    record = repository.create(
        task_id="task-1",
        trace_id="trace-1",
        tool_name="search_literature",
        tool_input={"query": "TP53 cancer"},
        tool_output_summary={"count": 1},
        status="success",
        latency_ms=42.5,
        retry_count=1,
    )

    assert record.tool_call_id is not None
    assert record.tool_name == "search_literature"
    assert record.tool_input == {"query": "TP53 cancer"}
    assert record.tool_output_summary == {"count": 1}
    assert record.retry_count == 1
    assert record.latency_ms == 42.5
    assert repository.list_for_task("task-1") == [record]


def test_usage_repository_records_token_usage(db_session: Session) -> None:
    SessionRepository(db_session).create("session-1")
    TaskRepository(db_session).save(
        TaskState(
            session_id="session-1",
            task_id="task-1",
            user_intent="Find TP53 literature",
        )
    )
    repository = UsageRepository(db_session)

    record = repository.create(
        task_id="task-1",
        model_name="deepseek-v4-flash",
        prompt_tokens=120,
        completion_tokens=30,
    )

    assert record.prompt_tokens == 120
    assert record.completion_tokens == 30
    assert record.total_tokens == 150
    assert record.created_at.tzinfo in (None, UTC)
    assert repository.list_for_task("task-1") == [record]
