import asyncio
import base64
import binascii
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from bioinsight.agent.export import render_bibtex, render_markdown
from bioinsight.agent.task_manager import TaskJob, TaskManager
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
    TurnAccepted,
    TurnCancelResponse,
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


def _session_title(
    session: SessionRecord,
    first_user_message: MessageRecord | None,
) -> str:
    if session.title:
        return session.title
    if first_user_message is None:
        return "新的研究问题"
    return _compact_text(first_user_message.content, 42) or "新的研究问题"


def _session_summary(
    session: SessionRecord,
    *,
    message_count: int,
    first_user_message: MessageRecord | None,
    last_message: MessageRecord | None,
    tasks: Sequence[Any],
) -> SessionSummary:
    timestamps = [
        _as_utc(session.created_at),
        _as_utc(session.updated_at or session.created_at),
        *(_as_utc(task.updated_at) for task in tasks),
        *(_as_utc(task.created_at) for task in tasks),
    ]
    if last_message is not None:
        timestamps.append(_as_utc(last_message.created_at))
    latest_task = max(tasks, key=lambda task: _as_utc(task.updated_at), default=None)
    return SessionSummary(
        session_id=session.session_id,
        title=_session_title(session, first_user_message),
        preview=_compact_text(last_message.content, 120) if last_message else None,
        created_at=_as_utc(session.created_at),
        updated_at=max(timestamps),
        message_count=message_count,
        task_count=len(tasks),
        latest_task_id=latest_task.task_id if latest_task else None,
        latest_task_status=(TaskStatus(latest_task.status) if latest_task is not None else None),
    )


def _session_detail(
    session: SessionRecord,
    messages: list[MessageRecord],
    tasks: list[TaskRecord],
) -> SessionDetailResponse:
    summary = _session_summary(
        session,
        message_count=len(messages),
        first_user_message=next(
            (message for message in messages if message.role == "user"),
            None,
        ),
        last_message=messages[-1] if messages else None,
        tasks=tasks,
    )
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
def list_sessions(
    request: Request,
    limit: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> SessionListResponse:
    services = _services(request)
    before = _decode_cursor(cursor) if cursor else None
    query = q.strip() if q and q.strip() else None
    fetch_limit = limit + 1 if limit is not None else None
    sessions = services.session_repository.list_page(
        limit=fetch_limit,
        before=before,
        query=query,
    )
    next_cursor = None
    if limit is not None and len(sessions) > limit:
        sessions = sessions[:limit]
        last = sessions[-1]
        next_cursor = _encode_cursor(
            _as_utc(last.updated_at or last.created_at),
            last.session_id,
        )

    summaries = []
    for session in sessions:
        tasks = services.task_repository.list_summaries_for_session(session.session_id)
        summaries.append(
            _session_summary(
                session,
                message_count=services.session_repository.count_messages(session.session_id),
                first_user_message=services.session_repository.first_user_message(
                    session.session_id
                ),
                last_message=services.session_repository.last_message(session.session_id),
                tasks=tasks,
            )
        )
    return SessionListResponse(sessions=summaries, next_cursor=next_cursor)


def _encode_cursor(timestamp: datetime, session_id: str) -> str:
    raw = f"{timestamp.isoformat()}|{session_id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        timestamp_raw, session_id = raw.rsplit("|", 1)
        return datetime.fromisoformat(timestamp_raw), session_id
    except (ValueError, UnicodeDecodeError, binascii.Error) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": ErrorCode.INVALID_ARGUMENT.value,
                "message": "invalid session cursor",
            },
        ) from exc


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
                "code": ErrorCode.INVALID_ARGUMENT.value,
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
    return _session_summary(
        session,
        message_count=len(messages),
        first_user_message=next(
            (message for message in messages if message.role == "user"),
            None,
        ),
        last_message=messages[-1] if messages else None,
        tasks=tasks,
    )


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
    _require_session(services, session_id)
    if body.client_message_id is not None:
        stored = services.session_repository.get_turn_response(
            session_id, body.client_message_id
        )
        if stored is not None:
            return MessageResponse.model_validate(stored)

    task_id = uuid4().hex
    response = await _run_turn_and_compose(
        services,
        session_id=session_id,
        task_id=task_id,
        message=body.message,
    )
    if body.client_message_id is not None:
        services.session_repository.save_turn_response(
            session_id=session_id,
            client_message_id=body.client_message_id,
            task_id=task_id,
            response=response.model_dump(mode="json"),
        )
    return response


@router.post("/sessions/{session_id}/turns", status_code=202, tags=["sessions"])
async def create_turn(
    session_id: str,
    body: MessageRequest,
    request: Request,
) -> JSONResponse:
    """Submit a turn and return at once; the answer arrives on the task event stream.

    重复提交同一个 ``client_message_id`` 时直接返回上一轮已生成的结果（200），
    调用方可以据此跳过流式订阅。
    """

    services = _services(request)
    _require_session(services, session_id)
    manager = _task_manager(services)
    if body.client_message_id is not None:
        stored = services.session_repository.get_turn_response(
            session_id, body.client_message_id
        )
        if stored is not None:
            return JSONResponse(content=stored, status_code=200)

    handle = await manager.submit(
        TaskJob(
            session_id=session_id,
            task_id=uuid4().hex,
            message=body.message,
            client_message_id=body.client_message_id,
        )
    )
    accepted = TurnAccepted(
        session_id=session_id,
        task_id=handle.task_id,
        status=handle.status,
        client_message_id=body.client_message_id,
    )
    return JSONResponse(content=accepted.model_dump(mode="json"), status_code=202)


@router.post("/tasks/{task_id}/cancel", response_model=TurnCancelResponse, tags=["tasks"])
async def cancel_task(task_id: str, request: Request) -> TurnCancelResponse:
    services = _services(request)
    status = await _task_manager(services).cancel(task_id)
    if status is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"task not found: {task_id}",
            },
        )
    return TurnCancelResponse(task_id=task_id, status=status)


@router.get("/tasks/{task_id}/events", tags=["tasks"])
async def stream_task_events(
    task_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    after: int | None = Query(default=None, ge=0),
) -> StreamingResponse:
    """SSE 流：先回放已发生的事件，再实时推送；支持 Last-Event-ID 断点续传。"""

    services = _services(request)
    manager = _task_manager(services)
    if manager.get(task_id) is None and services.task_repository.get(task_id) is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"task not found: {task_id}",
            },
        )
    start = after if after is not None else _parse_event_id(last_event_id)

    async def event_generator() -> AsyncIterator[str]:
        async for item in manager.stream(task_id, after_id=start):
            if item is None:
                yield ": ping\n\n"
                continue
            event_id, event = item
            yield (
                f"id: {event_id}\n"
                f"event: {event['type']}\n"
                f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _parse_event_id(value: str | None) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _task_manager(services: "AppServices") -> TaskManager:
    manager = services.task_manager
    if manager is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": ErrorCode.INTERNAL_ERROR.value,
                "message": "task manager is not available",
            },
        )
    return manager


async def run_turn_task(
    services: "AppServices",
    job: TaskJob,
    emit: Callable[[dict[str, Any]], Awaitable[None]],
) -> dict[str, Any]:
    """Execute one queued turn on behalf of the task manager."""

    response = await _run_turn_and_compose(
        services,
        session_id=job.session_id,
        task_id=job.task_id,
        message=job.message,
        on_event=emit,
    )
    payload = response.model_dump(mode="json")
    if job.client_message_id is not None:
        services.session_repository.save_turn_response(
            session_id=job.session_id,
            client_message_id=job.client_message_id,
            task_id=job.task_id,
            response=payload,
        )
    return payload


@router.post("/sessions/{session_id}/messages/stream", tags=["sessions"])
async def stream_message(
    session_id: str,
    body: MessageRequest,
    request: Request,
) -> StreamingResponse:
    services = _services(request)
    _require_session(services, session_id)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def emit(event: dict[str, Any]) -> None:
        await queue.put(event)

    async def runner() -> None:
        try:
            if body.client_message_id is not None:
                stored = services.session_repository.get_turn_response(
                    session_id, body.client_message_id
                )
                if stored is not None:
                    await queue.put({"type": "answer", "data": stored})
                    return
            task_id = uuid4().hex
            response = await _run_turn_and_compose(
                services,
                session_id=session_id,
                task_id=task_id,
                message=body.message,
                on_event=emit,
            )
            if body.client_message_id is not None:
                services.session_repository.save_turn_response(
                    session_id=session_id,
                    client_message_id=body.client_message_id,
                    task_id=task_id,
                    response=response.model_dump(mode="json"),
                )
            await queue.put({"type": "answer", "data": response.model_dump(mode="json")})
        except BioInsightError as exc:
            await queue.put(
                {
                    "type": "error",
                    "code": exc.code.value,
                    "message": exc.message,
                    "retryable": exc.retryable,
                }
            )
        except Exception:  # noqa: BLE001 - 流式响应必须自己收尾，否则前端会一直等待
            logger.exception("stream_turn_failed", extra={"session_id": session_id})
            await queue.put(
                {
                    "type": "error",
                    "code": ErrorCode.INTERNAL_ERROR.value,
                    "message": "internal server error",
                    "retryable": False,
                }
            )
        finally:
            await queue.put({"type": "done"})
            await queue.put(None)

    background = asyncio.create_task(runner())
    stream_tasks: set[asyncio.Task[None]] = getattr(
        request.app.state, "stream_tasks", set()
    )
    request.app.state.stream_tasks = stream_tasks
    stream_tasks.add(background)
    background.add_done_callback(stream_tasks.discard)

    async def event_generator() -> AsyncIterator[str]:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15.0)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            if item is None:
                break
            yield f"event: {item['type']}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _require_session(services: "AppServices", session_id: str) -> None:
    if services.session_repository.get(session_id) is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"session not found: {session_id}",
            },
        )


async def _run_turn_and_compose(
    services: "AppServices",
    *,
    session_id: str,
    task_id: str,
    message: str,
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> MessageResponse:
    result = await services.runtime.run_turn(
        session_id=session_id,
        task_id=task_id,
        user_message=message,
        on_event=on_event,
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
                user_request=message,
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


@router.get("/tasks/{task_id}/export", tags=["tasks"])
def export_task(
    task_id: str,
    request: Request,
    format: Literal["markdown", "bibtex"] = "markdown",
) -> Response:
    """把该轮任务的文献证据导出为文件，内容完全取自落库证据。"""

    task = _services(request).task_repository.get_state(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": ErrorCode.NOT_FOUND.value,
                "message": f"task not found: {task_id}",
            },
        )
    if format == "bibtex":
        content = render_bibtex(task)
        media_type = "application/x-bibtex; charset=utf-8"
        filename = f"bioinsight-{task_id}.bib"
    else:
        content = render_markdown(task)
        media_type = "text/markdown; charset=utf-8"
        filename = f"bioinsight-{task_id}.md"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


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
