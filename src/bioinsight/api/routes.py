from typing import TYPE_CHECKING
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from bioinsight.api.schemas import (
    APIErrorDetail,
    HealthResponse,
    LLMUsageTrace,
    MessageRequest,
    MessageResponse,
    MessageTrace,
    SessionCreateResponse,
    TaskTraceResponse,
    ToolCallTrace,
)
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import TaskState
from bioinsight.storage.artifacts import ArtifactPathError

if TYPE_CHECKING:
    from bioinsight.api.app import AppServices

router = APIRouter()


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

    answer = None
    answer_status = None
    citations = []
    if result.status is not TaskStatus.WAITING_FOR_CLARIFICATION:
        composed = await services.answer_composer.compose(
            task_id=task_id,
            user_request=body.message,
            evidence=task.evidence,
            artifacts=task.artifacts,
            errors=result.errors,
        )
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