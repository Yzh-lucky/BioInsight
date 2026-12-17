"""把一次对话回合从 HTTP 请求里解耦出来的进程内任务调度器。

- 会话内串行：同一个 session 的任务按提交顺序执行，避免追问上下文互相覆盖。
- 会话间并行：不同 session 的任务互不等待，各自独立跑完。
- 全局限流：并发上限由信号量控制，避免同时打爆模型与外部工具。
- 状态真相仍在数据库：进程重启时 startup() 把没跑完的任务标记为中断。
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import TaskState
from bioinsight.observability.logging import get_logger
from bioinsight.storage.repositories import SessionRepository, TaskRepository

logger = get_logger(__name__)

TERMINAL_STATUSES = frozenset(
    {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.WAITING_FOR_CLARIFICATION,
    }
)
ACTIVE_STATUSES = frozenset({TaskStatus.QUEUED, TaskStatus.RUNNING})
_INTERRUPTED_STATUSES = (TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.CREATED)

CANCELLED_MESSAGE = "任务已取消，本轮未生成回答。"
INTERRUPTED_MESSAGE = "服务重启，本轮任务被中断，请重新发送。"

EventPayload = dict[str, Any]
EmitCallback = Callable[[EventPayload], Awaitable[None]]
TurnRunner = Callable[["TaskJob", EmitCallback], Awaitable[EventPayload]]


@dataclass(frozen=True)
class TaskJob:
    """One queued turn: everything the runner needs and nothing request-bound."""

    session_id: str
    task_id: str
    message: str
    client_message_id: str | None = None


class TaskHandle:
    """Runtime view of one submitted turn: status, replayable events, subscribers."""

    def __init__(self, job: TaskJob, *, buffer_size: int) -> None:
        self.job = job
        self.task_id = job.task_id
        self.session_id = job.session_id
        self.status = TaskStatus.QUEUED
        self.task: asyncio.Task[None] | None = None
        self.finished = asyncio.Event()
        self._buffer_size = buffer_size
        self._events: list[tuple[int, EventPayload]] = []
        self._subscribers: set[asyncio.Queue[tuple[int, EventPayload]]] = set()
        self._sequence = 0
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def replay(self, after_id: int) -> list[tuple[int, EventPayload]]:
        return [(sequence, event) for sequence, event in self._events if sequence > after_id]

    def subscribe(self) -> asyncio.Queue[tuple[int, EventPayload]]:
        queue: asyncio.Queue[tuple[int, EventPayload]] = asyncio.Queue()
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[tuple[int, EventPayload]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: EventPayload) -> None:
        """Buffer one event and fan it out; safe to call from a cancelled task."""

        self._sequence += 1
        payload = {"task_id": self.task_id, "session_id": self.session_id, **event}
        self._events.append((self._sequence, payload))
        if len(self._events) > self._buffer_size:
            del self._events[: len(self._events) - self._buffer_size]
        for queue in tuple(self._subscribers):
            queue.put_nowait((self._sequence, payload))

    def set_status(self, status: TaskStatus) -> None:
        self.status = status
        self.publish({"type": "status", "status": status.value})

    def close(self, status: TaskStatus) -> None:
        """Finish the handle exactly once, then release every waiter."""

        if self._closed:
            return
        self._closed = True
        self.status = status
        self.publish({"type": "done", "status": status.value})
        self.finished.set()


class TaskManager:
    def __init__(
        self,
        *,
        task_repository: TaskRepository,
        session_repository: SessionRepository,
        max_concurrency: int = 3,
        event_buffer_size: int = 200,
    ) -> None:
        self._task_repository = task_repository
        self._session_repository = session_repository
        self._max_concurrency = max_concurrency
        self._event_buffer_size = event_buffer_size
        self._handles: dict[str, TaskHandle] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._runner: TurnRunner | None = None
        self._semaphore: asyncio.Semaphore | None = None
        self._closing = False

    # ---------------------------------------------------------------- 生命周期

    def bind_runner(self, runner: TurnRunner) -> None:
        """Runner always reads the current AppServices, so hot reload stays safe."""

        self._runner = runner

    async def startup(self) -> int:
        """Mark turns left behind by the previous process as interrupted."""

        self._closing = False
        recovered = self._recover_interrupted()
        if recovered:
            logger.warning("task_manager_recovered_interrupted", extra={"count": recovered})
        return recovered

    async def shutdown(self) -> None:
        self._closing = True
        pending = [
            handle.task
            for handle in self._handles.values()
            if handle.task is not None and not handle.task.done()
        ]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._handles.clear()

    # ------------------------------------------------------------------ 提交/查询

    async def submit(self, job: TaskJob) -> TaskHandle:
        if self._closing:
            raise RuntimeError("task manager is shutting down")
        self._prune_finished()
        handle = TaskHandle(job, buffer_size=self._event_buffer_size)
        self._handles[job.task_id] = handle
        self._record_queued(job)
        handle.publish({"type": "status", "status": TaskStatus.QUEUED.value})
        handle.task = asyncio.create_task(self._run(handle), name=f"turn:{job.task_id}")
        return handle

    def get(self, task_id: str) -> TaskHandle | None:
        return self._handles.get(task_id)

    async def cancel(self, task_id: str) -> TaskStatus | None:
        """Cancel is idempotent: a finished or unknown task just reports its status."""

        handle = self._handles.get(task_id)
        if handle is None:
            record = self._task_repository.get(task_id)
            return TaskStatus(record.status) if record is not None else None
        if handle.finished.is_set():
            return handle.status
        if handle.task is not None:
            handle.task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(handle.finished.wait()), timeout=5.0)
            except (TimeoutError, asyncio.CancelledError):
                return TaskStatus.CANCELLED if handle.status in ACTIVE_STATUSES else handle.status
        return handle.status

    async def stream(
        self,
        task_id: str,
        *,
        after_id: int = 0,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[tuple[int, EventPayload] | None]:
        """Replay buffered events, then follow live ones. Yields None for a ping."""

        handle = self._handles.get(task_id)
        if handle is None:
            for item in self._recorded_events(task_id):
                yield item
            return

        queue = handle.subscribe()
        try:
            delivered = after_id
            for sequence, event in handle.replay(after_id):
                delivered = sequence
                yield sequence, event
                if event.get("type") == "done":
                    return
            if handle.finished.is_set():
                return
            while True:
                try:
                    sequence, event = await asyncio.wait_for(
                        queue.get(),
                        timeout=heartbeat_seconds,
                    )
                except TimeoutError:
                    yield None
                    continue
                # 订阅和快照之间的事件会被回放一遍，用序号去重
                if sequence <= delivered:
                    continue
                delivered = sequence
                yield sequence, event
                if event.get("type") == "done":
                    return
        finally:
            handle.unsubscribe(queue)

    # ------------------------------------------------------------------ 内部实现

    async def _run(self, handle: TaskHandle) -> None:
        try:
            async with self._get_semaphore():
                async with self._session_lock(handle.session_id):
                    if handle.closed or self._closing:
                        return
                    await self._execute(handle)
        except asyncio.CancelledError:
            self._persist_cancelled(handle)
            handle.close(TaskStatus.CANCELLED)
            raise
        except Exception:  # noqa: BLE001 - 调度器自身异常也要收尾，否则前端一直等待
            logger.exception("turn_task_crashed", extra={"task_id": handle.task_id})
            handle.publish(
                {
                    "type": "error",
                    "code": ErrorCode.INTERNAL_ERROR.value,
                    "message": "task runner failed",
                    "retryable": False,
                }
            )
            handle.close(TaskStatus.FAILED)
        finally:
            handle.finished.set()

    async def _execute(self, handle: TaskHandle) -> None:
        runner = self._runner
        self._mark_running(handle)
        if runner is None:
            logger.error("turn_runner_missing", extra={"task_id": handle.task_id})
            handle.publish(
                {
                    "type": "error",
                    "code": ErrorCode.INTERNAL_ERROR.value,
                    "message": "task runner is not configured",
                    "retryable": False,
                }
            )
            handle.close(TaskStatus.FAILED)
            return

        async def emit(event: EventPayload) -> None:
            handle.publish(event)

        try:
            payload = await runner(handle.job, emit)
        except asyncio.CancelledError:
            raise
        except BioInsightError as exc:
            logger.warning(
                "turn_task_failed",
                extra={"task_id": handle.task_id, "code": exc.code.value},
            )
            handle.publish(
                {
                    "type": "error",
                    "code": exc.code.value,
                    "message": exc.message,
                    "retryable": exc.retryable,
                }
            )
            self._mark_failed(handle)
            handle.close(TaskStatus.FAILED)
            return
        except Exception:  # noqa: BLE001 - 回合失败不能拖垮调度器
            logger.exception("turn_task_failed_unexpectedly", extra={"task_id": handle.task_id})
            handle.publish(
                {
                    "type": "error",
                    "code": ErrorCode.INTERNAL_ERROR.value,
                    "message": "internal server error",
                    "retryable": False,
                }
            )
            self._mark_failed(handle)
            handle.close(TaskStatus.FAILED)
            return

        handle.publish({"type": "answer", "data": payload})
        handle.close(_status_from_payload(payload))

    def _get_semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self._max_concurrency)
        return self._semaphore

    def _session_lock(self, session_id: str) -> asyncio.Lock:
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
        return lock

    def _prune_finished(self) -> None:
        """Drop the oldest finished handles so a long-lived process stays bounded."""

        limit = max(32, self._max_concurrency * 8)
        finished = [
            handle for handle in self._handles.values() if handle.finished.is_set()
        ]
        if len(finished) <= limit:
            return
        for handle in finished[: len(finished) - limit]:
            self._handles.pop(handle.task_id, None)
            # 会话锁只有在该会话没有在途任务时才能回收，否则会破坏同会话串行
            still_active = any(
                other.session_id == handle.session_id and not other.finished.is_set()
                for other in self._handles.values()
            )
            if not still_active:
                self._session_locks.pop(handle.session_id, None)

    # -------------------------------------------------------------------- 落库

    def _record_queued(self, job: TaskJob) -> None:
        try:
            self._task_repository.save(
                TaskState(
                    session_id=job.session_id,
                    task_id=job.task_id,
                    user_intent=job.message,
                    status=TaskStatus.QUEUED,
                )
            )
        except Exception:  # noqa: BLE001 - 落库失败不应阻止任务执行
            logger.exception("task_record_queue_failed", extra={"task_id": job.task_id})

    def _mark_running(self, handle: TaskHandle) -> None:
        handle.set_status(TaskStatus.RUNNING)
        try:
            self._task_repository.mark_status(handle.task_id, TaskStatus.RUNNING)
        except Exception:  # noqa: BLE001
            logger.exception("task_record_running_failed", extra={"task_id": handle.task_id})

    def _mark_failed(self, handle: TaskHandle) -> None:
        try:
            self._task_repository.mark_status(handle.task_id, TaskStatus.FAILED)
        except Exception:  # noqa: BLE001
            logger.exception("task_record_failed", extra={"task_id": handle.task_id})

    def _persist_cancelled(self, handle: TaskHandle) -> None:
        message = INTERRUPTED_MESSAGE if self._closing else CANCELLED_MESSAGE
        try:
            self._task_repository.mark_status(handle.task_id, TaskStatus.CANCELLED)
            self._append_notice(handle, message)
        except Exception:  # noqa: BLE001 - 取消写库失败不能影响事件收尾
            logger.exception("task_cancel_persist_failed", extra={"task_id": handle.task_id})

    def _append_notice(self, handle: TaskHandle, content: str) -> None:
        """Only add a closing message when the turn already started and left no answer."""

        messages = self._session_repository.list_messages(handle.session_id)
        started = any(
            message.role == "user" and message.task_id == handle.task_id
            for message in messages
        )
        answered = any(
            message.role == "assistant" and message.task_id == handle.task_id
            for message in messages
        )
        if started and not answered:
            self._session_repository.add_message(
                session_id=handle.session_id,
                role="assistant",
                content=content,
                task_id=handle.task_id,
            )

    def _recover_interrupted(self) -> int:
        recovered = 0
        for state in self._task_repository.list_states_by_status(_INTERRUPTED_STATUSES):
            state.status = TaskStatus.FAILED
            try:
                self._task_repository.save(state)
                self._session_repository.add_message(
                    session_id=state.session_id,
                    role="assistant",
                    content=INTERRUPTED_MESSAGE,
                    task_id=state.task_id,
                )
            except Exception:  # noqa: BLE001 - 单条恢复失败不能挡住启动
                logger.exception("task_recovery_failed", extra={"task_id": state.task_id})
                continue
            recovered += 1
        return recovered

    def _recorded_events(self, task_id: str) -> list[tuple[int, EventPayload]]:
        """A task that is no longer in memory only needs its persisted status."""

        record = self._task_repository.get(task_id)
        if record is None:
            return []
        status = TaskStatus(record.status)
        base = {"task_id": record.task_id, "session_id": record.session_id}
        return [
            (1, {**base, "type": "status", "status": status.value}),
            (2, {**base, "type": "done", "status": status.value}),
        ]


def _status_from_payload(payload: EventPayload) -> TaskStatus:
    raw = payload.get("status")
    try:
        status = TaskStatus(str(raw))
    except ValueError:
        return TaskStatus.COMPLETED
    return status if status in TERMINAL_STATUSES else TaskStatus.COMPLETED


__all__ = [
    "ACTIVE_STATUSES",
    "TERMINAL_STATUSES",
    "TaskHandle",
    "TaskJob",
    "TaskManager",
]
