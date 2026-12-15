from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from bioinsight.domain.models import TaskState
from bioinsight.storage.models import (
    LLMUsageRecord,
    MessageRecord,
    SessionRecord,
    TaskRecord,
    ToolCallRecord,
    utc_now,
)


class SessionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, session_id: str) -> SessionRecord:
        record = SessionRecord(session_id=session_id)
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def get(self, session_id: str) -> SessionRecord | None:
        return self.session.get(SessionRecord, session_id)

    def rename(self, session_id: str, title: str) -> SessionRecord | None:
        record = self.get(session_id)
        if record is None:
            return None
        record.title = title
        self.session.commit()
        self.session.refresh(record)
        return record

    def list_all(self) -> list[SessionRecord]:
        statement = select(SessionRecord).order_by(
            SessionRecord.created_at.desc(),
            SessionRecord.session_id.desc(),
        )
        return list(self.session.scalars(statement))

    def delete(self, session_id: str) -> bool:
        if self.get(session_id) is None:
            return False
        task_ids = select(TaskRecord.task_id).where(TaskRecord.session_id == session_id)
        self.session.execute(delete(LLMUsageRecord).where(LLMUsageRecord.task_id.in_(task_ids)))
        self.session.execute(delete(ToolCallRecord).where(ToolCallRecord.task_id.in_(task_ids)))
        self.session.execute(delete(TaskRecord).where(TaskRecord.session_id == session_id))
        self.session.execute(delete(MessageRecord).where(MessageRecord.session_id == session_id))
        self.session.execute(delete(SessionRecord).where(SessionRecord.session_id == session_id))
        self.session.commit()
        return True


    def add_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        task_id: str | None = None,
    ) -> MessageRecord:
        record = MessageRecord(
            session_id=session_id,
            task_id=task_id,
            role=role,
            content=content,
        )
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def list_messages(self, session_id: str) -> list[MessageRecord]:
        statement = (
            select(MessageRecord)
            .where(MessageRecord.session_id == session_id)
            .order_by(MessageRecord.created_at, MessageRecord.message_id)
        )
        return list(self.session.scalars(statement))


class TaskRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save(self, state: TaskState) -> TaskRecord:
        payload = state.model_dump(mode="json")
        record = self.session.get(TaskRecord, state.task_id)
        if record is None:
            record = TaskRecord(
                task_id=state.task_id,
                session_id=state.session_id,
                user_intent=state.user_intent,
                status=state.status.value,
                state_json=payload,
            )
            self.session.add(record)
        else:
            record.session_id = state.session_id
            record.user_intent = state.user_intent
            record.status = state.status.value
            record.state_json = payload
            record.updated_at = utc_now()

        self.session.commit()
        self.session.refresh(record)
        return record

    def create(self, state: TaskState) -> TaskRecord:
        return self.save(state)

    def get(self, task_id: str) -> TaskRecord | None:
        return self.session.get(TaskRecord, task_id)

    def get_state(self, task_id: str) -> TaskState | None:
        record = self.get(task_id)
        if record is None:
            return None
        return TaskState.model_validate(record.state_json)

    def get_latest_for_session(self, session_id: str) -> TaskState | None:
        statement = (
            select(TaskRecord)
            .where(TaskRecord.session_id == session_id)
            .order_by(TaskRecord.updated_at.desc(), TaskRecord.created_at.desc())
            .limit(1)
        )
        record = self.session.scalar(statement)
        if record is None:
            return None
        return TaskState.model_validate(record.state_json)

    def list_records_for_session(self, session_id: str) -> list[TaskRecord]:
        statement = (
            select(TaskRecord)
            .where(TaskRecord.session_id == session_id)
            .order_by(TaskRecord.created_at, TaskRecord.task_id)
        )
        return list(self.session.scalars(statement))


class ToolCallRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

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
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def list_for_task(self, task_id: str) -> list[ToolCallRecord]:
        statement = (
            select(ToolCallRecord)
            .where(ToolCallRecord.task_id == task_id)
            .order_by(ToolCallRecord.created_at, ToolCallRecord.tool_call_id)
        )
        return list(self.session.scalars(statement))


class UsageRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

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
        record = LLMUsageRecord(
            task_id=task_id,
            model_name=model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=latency_ms,
            request_id=request_id,
        )
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return record

    def list_for_task(self, task_id: str) -> list[LLMUsageRecord]:
        statement = (
            select(LLMUsageRecord)
            .where(LLMUsageRecord.task_id == task_id)
            .order_by(LLMUsageRecord.created_at, LLMUsageRecord.usage_id)
        )
        return list(self.session.scalars(statement))
