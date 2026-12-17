import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.task_manager import (
    CANCELLED_MESSAGE,
    INTERRUPTED_MESSAGE,
    TaskJob,
    TaskManager,
)
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import TaskState
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import SessionRepository, TaskRepository


class RecordingRunner:
    """可控 runner：记录并发窗口，也可以卡在闸门上等待取消。"""

    def __init__(
        self,
        *,
        session_repository: SessionRepository | None = None,
        delay: float = 0.0,
    ) -> None:
        self.session_repository = session_repository
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.order: list[str] = []
        self.windows: dict[str, tuple[float, float]] = {}
        self.gate: asyncio.Event | None = None

    async def __call__(self, job: TaskJob, emit: Any) -> dict[str, Any]:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.order.append(job.task_id)
        loop = asyncio.get_running_loop()
        start = loop.time()
        if self.session_repository is not None:
            self.session_repository.add_message(
                session_id=job.session_id,
                role="user",
                content=job.message,
                task_id=job.task_id,
            )
        try:
            await emit({"type": "step_started", "step_id": "step-1"})
            if self.gate is not None:
                await self.gate.wait()
            elif self.delay:
                await asyncio.sleep(self.delay)
        finally:
            self.windows[job.task_id] = (start, loop.time())
            self.active -= 1
        return {
            "task_id": job.task_id,
            "session_id": job.session_id,
            "status": TaskStatus.COMPLETED.value,
            "answer": f"回答：{job.message}",
        }


@pytest.fixture
def repositories() -> Iterator[tuple[SessionRepository, TaskRepository]]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield SessionRepository(factory), TaskRepository(factory)
    engine.dispose()


def build_manager(
    repositories: tuple[SessionRepository, TaskRepository],
    *,
    max_concurrency: int = 3,
) -> tuple[TaskManager, SessionRepository, TaskRepository]:
    session_repository, task_repository = repositories
    manager = TaskManager(
        task_repository=task_repository,
        session_repository=session_repository,
        max_concurrency=max_concurrency,
    )
    return manager, session_repository, task_repository


def overlaps(first: tuple[float, float], second: tuple[float, float]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


def test_different_sessions_run_concurrently(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, _ = build_manager(repositories, max_concurrency=2)
    session_repository.create("session-a")
    session_repository.create("session-b")
    runner = RecordingRunner(delay=0.08)
    manager.bind_runner(runner)

    async def main() -> None:
        first = await manager.submit(TaskJob("session-a", "task-a", "查询 TP53"))
        second = await manager.submit(TaskJob("session-b", "task-b", "查询 EGFR"))
        await asyncio.wait_for(
            asyncio.gather(first.finished.wait(), second.finished.wait()),
            timeout=5,
        )

    asyncio.run(main())

    assert runner.max_active == 2
    assert overlaps(runner.windows["task-a"], runner.windows["task-b"])


def test_same_session_runs_turns_one_after_another(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, _ = build_manager(repositories)
    session_repository.create("session-a")
    runner = RecordingRunner(delay=0.05)
    manager.bind_runner(runner)

    async def main() -> None:
        first = await manager.submit(TaskJob("session-a", "task-a", "第一轮"))
        second = await manager.submit(TaskJob("session-a", "task-b", "第二轮"))
        await asyncio.wait_for(
            asyncio.gather(first.finished.wait(), second.finished.wait()),
            timeout=5,
        )

    asyncio.run(main())

    assert runner.order == ["task-a", "task-b"]
    assert runner.max_active == 1
    assert runner.windows["task-a"][1] <= runner.windows["task-b"][0]


def test_global_concurrency_limit_is_enforced(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, _ = build_manager(repositories, max_concurrency=1)
    session_repository.create("session-a")
    session_repository.create("session-b")
    runner = RecordingRunner(delay=0.05)
    manager.bind_runner(runner)

    async def main() -> None:
        first = await manager.submit(TaskJob("session-a", "task-a", "A"))
        second = await manager.submit(TaskJob("session-b", "task-b", "B"))
        await asyncio.wait_for(
            asyncio.gather(first.finished.wait(), second.finished.wait()),
            timeout=5,
        )

    asyncio.run(main())

    assert runner.max_active == 1
    assert not overlaps(runner.windows["task-a"], runner.windows["task-b"])


def test_cancel_marks_task_cancelled_and_records_notice(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, task_repository = build_manager(repositories)
    session_repository.create("session-a")
    runner = RecordingRunner(session_repository=session_repository)
    manager.bind_runner(runner)

    async def main() -> None:
        runner.gate = asyncio.Event()
        handle = await manager.submit(TaskJob("session-a", "task-a", "查询 TP53"))
        while not runner.order:
            await asyncio.sleep(0.01)
        assert handle.status is TaskStatus.RUNNING
        status = await manager.cancel("task-a")
        assert status is TaskStatus.CANCELLED
        assert handle.closed
        assert (await manager.cancel("task-a")) is TaskStatus.CANCELLED

    asyncio.run(main())

    state = task_repository.get_state("task-a")
    assert state is not None
    assert state.status is TaskStatus.CANCELLED
    messages = session_repository.list_messages("session-a")
    assert [message.role for message in messages] == ["user", "assistant"]
    assert messages[-1].content == CANCELLED_MESSAGE


def test_cancel_unknown_task_returns_none(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, _, _ = build_manager(repositories)

    assert asyncio.run(manager.cancel("missing-task")) is None


def test_startup_marks_interrupted_tasks_as_failed(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, task_repository = build_manager(repositories)
    session_repository.create("session-a")
    task_repository.save(
        TaskState(
            session_id="session-a",
            task_id="task-running",
            user_intent="查询 TP53",
            status=TaskStatus.RUNNING,
        )
    )
    task_repository.save(
        TaskState(
            session_id="session-a",
            task_id="task-queued",
            user_intent="查询 EGFR",
            status=TaskStatus.QUEUED,
        )
    )
    task_repository.save(
        TaskState(
            session_id="session-a",
            task_id="task-done",
            user_intent="查询 KRAS",
            status=TaskStatus.COMPLETED,
        )
    )

    recovered = asyncio.run(manager.startup())

    assert recovered == 2
    assert task_repository.get_state("task-running").status is TaskStatus.FAILED
    assert task_repository.get_state("task-queued").status is TaskStatus.FAILED
    assert task_repository.get_state("task-done").status is TaskStatus.COMPLETED
    notices = [
        message.content
        for message in session_repository.list_messages("session-a")
        if message.role == "assistant"
    ]
    assert notices == [INTERRUPTED_MESSAGE, INTERRUPTED_MESSAGE]


def test_stream_replays_buffered_events_and_supports_resume(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, _ = build_manager(repositories)
    session_repository.create("session-a")
    manager.bind_runner(RecordingRunner())

    async def main() -> tuple[list[tuple[int, dict[str, Any]]], list[str]]:
        handle = await manager.submit(TaskJob("session-a", "task-a", "查询 TP53"))
        await asyncio.wait_for(handle.finished.wait(), timeout=5)
        replay = [item async for item in manager.stream("task-a") if item is not None]
        resumed = [
            item[1]["type"]
            async for item in manager.stream("task-a", after_id=replay[1][0])
            if item is not None
        ]
        return replay, resumed

    replay, resumed = asyncio.run(main())

    types = [event["type"] for _, event in replay]
    assert types == ["status", "status", "step_started", "answer", "done"]
    assert [event["status"] for _, event in replay[:2]] == ["queued", "running"]
    assert [sequence for sequence, _ in replay] == sorted(sequence for sequence, _ in replay)
    assert resumed == ["step_started", "answer", "done"]


def test_stream_of_unknown_task_returns_nothing(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, _, task_repository = build_manager(repositories)
    task_repository.save(
        TaskState(
            session_id="session-a",
            task_id="task-old",
            user_intent="查询 TP53",
            status=TaskStatus.COMPLETED,
        )
    )

    async def main() -> tuple[list[str], list[str]]:
        recorded = [item async for item in manager.stream("task-old") if item is not None]
        missing = [item async for item in manager.stream("task-missing") if item is not None]
        return [event["type"] for _, event in recorded], [event["type"] for _, event in missing]

    recorded, missing = asyncio.run(main())

    assert recorded == ["status", "done"]
    assert missing == []


def test_shutdown_cancels_running_tasks(
    repositories: tuple[SessionRepository, TaskRepository],
) -> None:
    manager, session_repository, task_repository = build_manager(repositories)
    session_repository.create("session-a")
    runner = RecordingRunner(session_repository=session_repository)
    manager.bind_runner(runner)

    async def main() -> None:
        runner.gate = asyncio.Event()
        handle = await manager.submit(TaskJob("session-a", "task-a", "查询 TP53"))
        while not runner.order:
            await asyncio.sleep(0.01)
        await manager.shutdown()
        assert handle.closed

    asyncio.run(main())

    state = task_repository.get_state("task-a")
    assert state is not None
    assert state.status is TaskStatus.CANCELLED
    messages = session_repository.list_messages("session-a")
    assert messages[-1].content == INTERRUPTED_MESSAGE
