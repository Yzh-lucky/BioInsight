from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from bioinsight.domain.models import TaskState
from bioinsight.storage.models import (
    LLMUsageRecord,
    MessageRecord,
    SessionArtifactRecord,
    SessionRecord,
    TaskRecord,
    ToolCallRecord,
    utc_now,
)

type SessionSource = Session | sessionmaker[Session]


class _Repository:
    """Binds either to one shared Session (test fixtures) or to a session factory.

    生产环境传入进程级的 ``sessionmaker``，每个方法自开事务，避免多线程/多请求
    共用一个 Session；测试里的内存库仍可传单个 Session，方便在同一条连接上断言。
    """

    def __init__(self, session_source: SessionSource) -> None:
        if isinstance(session_source, Session):
            self._bound_session: Session | None = session_source
            self._session_factory: sessionmaker[Session] | None = None
        else:
            self._bound_session = None
            self._session_factory = session_source

    @contextmanager
    def _session_scope(self) -> Iterator[Session]:
        if self._bound_session is not None:
            yield self._bound_session
            return
        factory = self._session_factory
        if factory is None:
            raise RuntimeError("repository is not bound to a session source")
        session = factory()
        try:
            yield session
        finally:
            session.close()


class SessionRepository(_Repository):
    def create(self, session_id: str) -> SessionRecord:
        with self._session_scope() as session:
            record = SessionRecord(session_id=session_id)
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def get(self, session_id: str) -> SessionRecord | None:
        with self._session_scope() as session:
            return session.get(SessionRecord, session_id)

    def rename(self, session_id: str, title: str) -> SessionRecord | None:
        with self._session_scope() as session:
            record = session.get(SessionRecord, session_id)
            if record is None:
                return None
            record.title = title
            session.commit()
            session.refresh(record)
            return record

    def list_all(self) -> list[SessionRecord]:
        with self._session_scope() as session:
            statement = select(SessionRecord).order_by(
                SessionRecord.created_at.desc(),
                SessionRecord.session_id.desc(),
            )
            return list(session.scalars(statement))

    def delete(self, session_id: str) -> bool:
        with self._session_scope() as session:
            if session.get(SessionRecord, session_id) is None:
                return False
            task_ids = select(TaskRecord.task_id).where(TaskRecord.session_id == session_id)
            session.execute(
                delete(LLMUsageRecord).where(LLMUsageRecord.task_id.in_(task_ids))
            )
            session.execute(
                delete(ToolCallRecord).where(ToolCallRecord.task_id.in_(task_ids))
            )
            session.execute(delete(TaskRecord).where(TaskRecord.session_id == session_id))
            session.execute(
                delete(MessageRecord).where(MessageRecord.session_id == session_id)
            )
            session.execute(
                delete(SessionArtifactRecord).where(
                    SessionArtifactRecord.session_id == session_id
                )
            )
            session.execute(
                delete(SessionRecord).where(SessionRecord.session_id == session_id)
            )
            session.commit()
            return True

    def add_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        task_id: str | None = None,
    ) -> MessageRecord:
        with self._session_scope() as session:
            record = MessageRecord(
                session_id=session_id,
                task_id=task_id,
                role=role,
                content=content,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def list_messages(self, session_id: str) -> list[MessageRecord]:
        with self._session_scope() as session:
            statement = (
                select(MessageRecord)
                .where(MessageRecord.session_id == session_id)
                .order_by(MessageRecord.created_at, MessageRecord.message_id)
            )
            return list(session.scalars(statement))


class TaskRepository(_Repository):
    def save(self, state: TaskState) -> TaskRecord:
        payload = state.model_dump(mode="json")
        with self._session_scope() as session:
            record = session.get(TaskRecord, state.task_id)
            if record is None:
                record = TaskRecord(
                    task_id=state.task_id,
                    session_id=state.session_id,
                    user_intent=state.user_intent,
                    status=state.status.value,
                    state_json=payload,
                )
                session.add(record)
            else:
                record.session_id = state.session_id
                record.user_intent = state.user_intent
                record.status = state.status.value
                record.state_json = payload
                record.updated_at = utc_now()

            session.commit()
            session.refresh(record)
            return record

    def create(self, state: TaskState) -> TaskRecord:
        return self.save(state)

    def get(self, task_id: str) -> TaskRecord | None:
        with self._session_scope() as session:
            return session.get(TaskRecord, task_id)

    def get_state(self, task_id: str) -> TaskState | None:
        record = self.get(task_id)
        if record is None:
            return None
        return TaskState.model_validate(record.state_json)

    def get_latest_for_session(self, session_id: str) -> TaskState | None:
        with self._session_scope() as session:
            statement = (
                select(TaskRecord)
                .where(TaskRecord.session_id == session_id)
                .order_by(TaskRecord.updated_at.desc(), TaskRecord.created_at.desc())
                .limit(1)
            )
            record = session.scalar(statement)
        if record is None:
            return None
        return TaskState.model_validate(record.state_json)

    def list_records_for_session(self, session_id: str) -> list[TaskRecord]:
        with self._session_scope() as session:
            statement = (
                select(TaskRecord)
                .where(TaskRecord.session_id == session_id)
                .order_by(TaskRecord.created_at, TaskRecord.task_id)
            )
            return list(session.scalars(statement))


class ToolCallRepository(_Repository):
    def create(
        self,
        *,
        task_id: str,
        trace_id: str,
        tool_name: str,
        tool_input: dict[str, Any],
        status: str,
        tool_output_summary: dict[str, Any] | None = None,
        error_code: str | None = None,
        latency_ms: float | None = None,
        retry_count: int = 0,
    ) -> ToolCallRecord:
        with self._session_scope() as session:
            record = ToolCallRecord(
                task_id=task_id,
                trace_id=trace_id,
                tool_name=tool_name,
                tool_input=tool_input,
                tool_output_summary=tool_output_summary,
                status=status,
                error_code=error_code,
                latency_ms=latency_ms,
                retry_count=retry_count,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def list_for_task(self, task_id: str) -> list[ToolCallRecord]:
        with self._session_scope() as session:
            statement = (
                select(ToolCallRecord)
                .where(ToolCallRecord.task_id == task_id)
                .order_by(ToolCallRecord.created_at, ToolCallRecord.tool_call_id)
            )
            return list(session.scalars(statement))


class UsageRepository(_Repository):
    def create(
        self,
        *,
        task_id: str,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: float = 0.0,
        request_id: str | None = None,
    ) -> LLMUsageRecord:
        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("token counts must be non-negative")
        with self._session_scope() as session:
            record = LLMUsageRecord(
                task_id=task_id,
                model_name=model_name,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                latency_ms=latency_ms,
                request_id=request_id,
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def list_for_task(self, task_id: str) -> list[LLMUsageRecord]:
        with self._session_scope() as session:
            statement = (
                select(LLMUsageRecord)
                .where(LLMUsageRecord.task_id == task_id)
                .order_by(LLMUsageRecord.created_at, LLMUsageRecord.usage_id)
            )
            return list(session.scalars(statement))


class SessionArtifactRepository(_Repository):
    """Tracks which session owns an artifact file inside the artifact root."""

    def register(
        self,
        *,
        session_id: str,
        relative_path: str,
        checksum: str,
    ) -> SessionArtifactRecord:
        with self._session_scope() as session:
            record = session.get(SessionArtifactRecord, (session_id, relative_path))
            if record is None:
                record = SessionArtifactRecord(
                    session_id=session_id,
                    relative_path=relative_path,
                    checksum=checksum,
                )
                session.add(record)
            else:
                record.checksum = checksum
            session.commit()
            session.refresh(record)
            return record

    def list_paths(self, session_id: str) -> list[str]:
        with self._session_scope() as session:
            statement = select(SessionArtifactRecord.relative_path).where(
                SessionArtifactRecord.session_id == session_id
            )
            return list(session.scalars(statement))

    def is_referenced(self, relative_path: str) -> bool:
        with self._session_scope() as session:
            statement = (
                select(func.count())
                .select_from(SessionArtifactRecord)
                .where(SessionArtifactRecord.relative_path == relative_path)
            )
            return bool(session.scalar(statement))
