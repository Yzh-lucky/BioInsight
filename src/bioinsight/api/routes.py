from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from bioinsight.api.schemas import (
    APIErrorDetail,
    HealthResponse,
    LLMUsageTrace,
    MessageRequest,
    MessageResponse,
    MessageTrace,
    SessionCreateResponse,
    SessionDetailResponse,
    SessionHistoryMessage,
    SessionListResponse,
    SessionRenameRequest,
    SessionSummary,
    TaskTraceResponse,
    ToolCallTrace,
)
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import TaskState
from bioinsight.observability.logging import get_logger
from bioinsight.storage.artifacts import ArtifactPathError
from bioinsight.storage.models import MessageRecord, SessionRecord, TaskRecord

if TYPE_CHECKING:
    from bioinsight.api.app import AppServices

router = APIRouter()
logger = get_logger(__name__)


def _services(request: Request) -> "AppServices":
    return request.app.state.services


def _api_error(
    *,
    code: str,
    message: str,
    retryable: bool = False,
    details: dict[str, object] | None = None,
    suggestions: list[str] | None = None,
) -> APIErrorDetail:
    return APIErrorDetail(
        code=code,
        message=message,
        retryable=retryable,
        details=details or {},
        suggestions=suggestions or [],
    )


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _compact_text(value: str, limit: int) -> str:
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1]}…"


def _session_title(session: SessionRecord, messages: list[MessageRecord]) -> str:
    if session.title:
        return session.title
    first_user_message = next(
        (message for message in messages if message.role == "user"),
        None,
    )
    if first_user_message is None:
        return "新的研究问题"
    return _compact_text(first_user_message.content, 42) or "新的研究问题"


def _session_summary(
    session: SessionRecord,
    messages: list[MessageRecord],
    tasks: list[TaskRecord],
) -> SessionSummary:
    timestamps = [
        _as_utc(session.created_at),
        *(_as_utc(message.created_at) for message in messages),
        *(_as_utc(task.updated_at) for task in tasks),
        *(_as_utc(task.created_at) for task in tasks),
    ]
    latest_task = max(tasks, key=lambda task: _as_utc(task.updated_at), default=None)
    last_message = messages[-1] if messages else None
    return SessionSummary(
        session_id=session.session_id,
        title=_session_title(session, messages),
        preview=_compact_text(last_message.content, 120) if last_message else None,
        created_at=_as_utc(session.created_at),
        updated_at=max(timestamps),
        message_count=len(messages),
        task_count=len(tasks),
        latest_task_id=latest_task.task_id if latest_task else None,
        latest_task_status=(TaskStatus(latest_task.status) if latest_task is not None else None),
    )


def _session_detail(
    session: SessionRecord,
    messages: list[MessageRecord],
    tasks: list[TaskRecord],
) -> SessionDetailResponse:
    summary = _session_summary(session, messages, tasks)
    return SessionDetailResponse(
        session_id=summary.session_id,
        title=summary.title,
        preview=summary.preview,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
        messages=[
            SessionHistoryMessage(
                message_id=message.message_id,
                role=message.role,
                content=message.content,
                task_id=message.task_id,
                created_at=_as_utc(message.created_at),
            )
            for message in messages
        ],
        tasks=[TaskState.model_validate(task.state_json) for task in tasks],
    )


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(request: Request) -> HealthResponse:
    return HealthResponse(environment=_services(request).settings.environment)


@router.post(
    "/sessions",
    response_model=SessionCreateResponse,
    status_code=201,
    tags=["sessions"],
)
def create_session(request: Request) -> SessionCreateResponse:
    session_id = uuid4().hex
    _services(request).session_repository.create(session_id)
    return SessionCreateResponse(session_id=session_id)


@router.get("/sessions", response_model=SessionListResponse, tags=["sessions"])
def list_sessions(request: Request) -> SessionListResponse:
    services = _services(request)
    summaries = []
    for session in services.session_repository.list_all():
        messages = services.session_repository.list_messages(session.session_id)
        tasks = services.task_repository.list_records_for_session(session.session_id)
        summaries.append(_session_summary(session, messages, tasks))
    summaries.sort(key=lambda item: _as_utc(item.updated_at), reverse=True)
    return SessionListResponse(sessions=summaries)


@router.get(
    "/sessions/{session_id}",
    response_model=SessionDetailResponse,
    tags=["sessions"],
)
def get_session(session_id: str, request: Request) -> SessionDetailResponse:
    services = _services(request)
    session = services.session_repository.get(session_id)
    if session is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"session not found: {session_id}",
            },
        )
    messages = services.session_repository.list_messages(session_id)
    tasks = services.task_repository.list_records_for_session(session_id)
    return _session_detail(session, messages, tasks)


@router.patch(
    "/sessions/{session_id}",
    response_model=SessionSummary,
    tags=["sessions"],
)
def rename_session(
    session_id: str,
    body: SessionRenameRequest,
    request: Request,
) -> SessionSummary:
    services = _services(request)
    title = body.title.strip()
    if not title:
        raise HTTPException(
            status_code=422,
            detail={
                "code": ErrorCode.VALIDATION_ERROR.value,
                "message": "title must not be blank",
            },
        )
    session = services.session_repository.rename(session_id, title)
    if session is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"session not found: {session_id}",
            },
        )
    messages = services.session_repository.list_messages(session_id)
    tasks = services.task_repository.list_records_for_session(session_id)
    return _session_summary(session, messages, tasks)


@router.delete("/sessions/{session_id}", status_code=204, tags=["sessions"])
def delete_session(session_id: str, request: Request) -> Response:
    services = _services(request)
    artifact_paths = services.artifact_repository.list_paths(session_id)
    if not services.session_repository.delete(session_id):
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"session not found: {session_id}",
            },
        )
    _delete_orphan_artifacts(services, artifact_paths)
    return Response(status_code=204)


def _register_session_artifacts(
    services: "AppServices",
    *,
    session_id: str,
    task: TaskState,
) -> None:
    """Remember which session owns each artifact file so deletes can clean up."""

    for artifact in task.artifacts:
        try:
            relative_path = services.artifact_store.relative_path(artifact.artifact_path)
            services.artifact_repository.register(
                session_id=session_id,
                relative_path=relative_path,
                checksum=artifact.checksum,
            )
        except Exception:  # noqa: BLE001 - 归属记录失败不应打断本轮回答
            logger.exception(
                "artifact_registration_failed",
                extra={"session_id": session_id, "artifact": str(artifact.artifact_path)},
            )


def _delete_orphan_artifacts(services: "AppServices", paths: list[str]) -> None:
    """Delete files only when no other session still references them."""

    for path in paths:
        try:
            if services.artifact_repository.is_referenced(path):
                continue
            services.artifact_store.delete(path)
        except Exception:  # noqa: BLE001 - 文件清理失败不能影响删除结果
            logger.exception("artifact_cleanup_failed", extra={"artifact": path})


@router.post(
    "/sessions/{session_id}/messages",
    response_model=MessageResponse,
    tags=["sessions"],
)
async def create_message(
    session_id: str,
    body: MessageRequest,
    request: Request,
) -> MessageResponse:
    services = _services(request)
    if services.session_repository.get(session_id) is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"session not found: {session_id}",
            },
        )

    task_id = uuid4().hex
    result = await services.runtime.run_turn(
        session_id=session_id,
        task_id=task_id,
        user_message=body.message,
    )
    task = services.task_repository.get_state(task_id)
    if task is None:
        raise BioInsightError(
            ErrorCode.INTERNAL_ERROR,
            f"task state was not persisted: {task_id}",
        )
    _register_session_artifacts(services, session_id=session_id, task=task)

    answer = None
    answer_status = None
    citations = []
    if result.status is not TaskStatus.WAITING_FOR_CLARIFICATION:
        try:
            composed = await services.answer_composer.compose(
                task_id=task_id,
                user_request=body.message,
                evidence=task.evidence,
                artifacts=task.artifacts,
                errors=result.errors,
            )
        except BioInsightError as exc:
            # 回答合成失败时仍落一条消息，保证下次打开历史能看到这一轮发生过什么
            services.session_repository.add_message(
                session_id=session_id,
                role="assistant",
                content=f"本轮未能生成回答：{exc.message}",
                task_id=task_id,
            )
            raise
        answer = composed.text
        answer_status = composed.status
        citations = composed.citations
        services.session_repository.add_message(
            session_id=session_id,
            role="assistant",
            content=composed.text,
            task_id=task_id,
        )

    return MessageResponse(
        session_id=session_id,
        task_id=task_id,
        status=result.status,
        answer=answer,
        answer_status=answer_status,
        citations=citations,
        evidence=result.evidence,
        artifacts=result.artifacts,
        errors=[
            _api_error(
                code=error.code.value,
                message=error.message,
                retryable=error.retryable,
                details=error.details,
                suggestions=error.suggestions,
            )
            for error in result.errors
        ],
        clarification_needed=result.clarification_needed,
    )


@router.get("/tasks/{task_id}", response_model=TaskState, tags=["tasks"])
def get_task(task_id: str, request: Request) -> TaskState:
    task = _services(request).task_repository.get_state(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"task not found: {task_id}",
            },
        )
    return task


@router.get(
    "/tasks/{task_id}/trace",
    response_model=TaskTraceResponse,
    tags=["tasks"],
)
def get_task_trace(task_id: str, request: Request) -> TaskTraceResponse:
    services = _services(request)
    task = services.task_repository.get_state(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"task not found: {task_id}",
            },
        )

    tool_calls = services.tool_call_repository.list_for_task(task_id)
    usage_records = services.usage_repository.list_for_task(task_id)
    messages = [
        message
        for message in services.session_repository.list_messages(task.session_id)
        if message.task_id == task_id
    ]
    return TaskTraceResponse(
        task_id=task.task_id,
        status=task.status,
        steps=task.steps,
        tool_calls=[
            ToolCallTrace(
                tool_call_id=record.tool_call_id,
                trace_id=record.trace_id,
                tool_name=record.tool_name,
                tool_input=record.tool_input,
                tool_output_summary=record.tool_output_summary,
                status=record.status,
                error_code=record.error_code,
                latency_ms=record.latency_ms,
                retry_count=record.retry_count,
                created_at=record.created_at,
            )
            for record in tool_calls
        ],
        llm_usage=[
            LLMUsageTrace(
                usage_id=record.usage_id,
                model_name=record.model_name,
                prompt_tokens=record.prompt_tokens,
                completion_tokens=record.completion_tokens,
                total_tokens=record.total_tokens,
                latency_ms=record.latency_ms,
                request_id=record.request_id,
                created_at=record.created_at,
            )
            for record in usage_records
        ],
        messages=[
            MessageTrace(
                message_id=message.message_id,
                role=message.role,
                content=message.content,
                created_at=message.created_at,
            )
            for message in messages
        ],
    )


@router.get("/artifacts/{artifact_id:path}", tags=["artifacts"])
def download_artifact(artifact_id: str, request: Request) -> FileResponse:
    services = _services(request)
    try:
        metadata = services.artifact_store.read_metadata(artifact_id)
    except ArtifactPathError as exc:
        raise HTTPException(
            status_code=403,
            detail={"code": ErrorCode.PERMISSION_DENIED.value, "message": exc.message},
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"artifact not found: {artifact_id}",
            },
        ) from exc
    return FileResponse(
        path=metadata.path,
        media_type="application/octet-stream",
        filename=metadata.path.name,
    )


__all__ = ["router"]
