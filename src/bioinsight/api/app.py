from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from bioinsight.agent.answers import AnswerComposer
from bioinsight.agent.runtime import AgentRuntime
from bioinsight.agent.task_manager import TaskJob, TaskManager
from bioinsight.api.routes import router, run_turn_task
from bioinsight.api.schemas import APIErrorDetail, ErrorResponse
from bioinsight.api.settings_routes import router as settings_router
from bioinsight.config import Settings, get_settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.llm.gateway import LLMGateway
from bioinsight.observability.logging import get_logger
from bioinsight.storage.artifacts import ArtifactStore
from bioinsight.storage.db import get_engine, get_session_factory, init_db
from bioinsight.storage.repositories import (
    SessionArtifactRepository,
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
    UsageRepository,
)
from bioinsight.tools.ncbi_gene import NCBIGeneTool
from bioinsight.tools.ncbi_http import NcbiFetcher, NcbiRateLimiter, NcbiResponseCache
from bioinsight.tools.ncbi_sequence import NCBISequenceTool
from bioinsight.tools.pubmed import PubMedDetailsTool, PubMedSearchTool
from bioinsight.tools.registry import ToolRegistry

logger = get_logger(__name__)


@dataclass
class AppServices:
    settings: Settings
    runtime: AgentRuntime
    answer_composer: AnswerComposer
    session_repository: SessionRepository
    task_repository: TaskRepository
    tool_call_repository: ToolCallRepository
    usage_repository: UsageRepository
    artifact_repository: SessionArtifactRepository
    artifact_store: ArtifactStore
    session_factory: sessionmaker[Session]
    task_manager: TaskManager | None = None


def _build_agent_stack(
    settings: Settings,
    *,
    usage_repository: UsageRepository,
    artifact_store: ArtifactStore,
    task_repository: TaskRepository,
    tool_call_repository: ToolCallRepository,
    session_repository: SessionRepository,
) -> tuple[AgentRuntime, AnswerComposer]:
    """Build everything that depends on the configuration snapshot."""

    gateway = LLMGateway(settings, usage_repository=usage_repository)
    registry = ToolRegistry()
    # 四个 NCBI 工具共享同一个 client、缓存与限流器，跨会话重复查询不会重复打上游
    ncbi_client = httpx.AsyncClient(timeout=30.0)
    ncbi_fetcher = NcbiFetcher(
        ncbi_client,
        limiter=NcbiRateLimiter(settings.ncbi_requests_per_second),
        cache=NcbiResponseCache(settings.ncbi_cache_ttl_seconds),
    )
    registry.add_closable(ncbi_fetcher)
    registry.register(PubMedSearchTool(settings, fetcher=ncbi_fetcher))
    registry.register(PubMedDetailsTool(settings, fetcher=ncbi_fetcher))
    registry.register(NCBIGeneTool(settings, fetcher=ncbi_fetcher))
    registry.register(
        NCBISequenceTool(settings, artifact_store=artifact_store, fetcher=ncbi_fetcher)
    )
    runtime = AgentRuntime(
        settings,
        gateway=gateway,
        registry=registry,
        task_repository=task_repository,
        tool_call_repository=tool_call_repository,
        session_repository=session_repository,
    )
    return runtime, AnswerComposer(
        gateway,
        evidence_max_age_days=settings.evidence_max_age_days,
    )


def build_app_services(settings: Settings | None = None) -> AppServices:
    configured = settings or get_settings()
    engine = get_engine(configured.database_url)
    init_db(engine)
    session_factory = get_session_factory(engine)
    artifact_store = ArtifactStore(configured.artifact_dir)
    session_repository = SessionRepository(session_factory)
    task_repository = TaskRepository(session_factory)
    tool_call_repository = ToolCallRepository(session_factory)
    usage_repository = UsageRepository(session_factory)
    artifact_repository = SessionArtifactRepository(session_factory)
    runtime, answer_composer = _build_agent_stack(
        configured,
        usage_repository=usage_repository,
        artifact_store=artifact_store,
        task_repository=task_repository,
        tool_call_repository=tool_call_repository,
        session_repository=session_repository,
    )
    return AppServices(
        settings=configured,
        runtime=runtime,
        answer_composer=answer_composer,
        session_repository=session_repository,
        task_repository=task_repository,
        tool_call_repository=tool_call_repository,
        usage_repository=usage_repository,
        artifact_repository=artifact_repository,
        artifact_store=artifact_store,
        session_factory=session_factory,
        task_manager=TaskManager(
            task_repository=task_repository,
            session_repository=session_repository,
            max_concurrency=configured.agent_max_concurrent_tasks,
        ),
    )


def reload_app_services(services: AppServices) -> AppServices:
    """Rebuild the configuration-bound stack without touching the process state.

    Database engine, repositories, artifact store and the open session are reused;
    in-flight requests keep the runtime object they already captured and finish on the
    previous configuration, while everything dispatched after the swap uses the new one.
    """

    get_settings.cache_clear()
    settings = get_settings()
    runtime, answer_composer = _build_agent_stack(
        settings,
        usage_repository=services.usage_repository,
        artifact_store=services.artifact_store,
        task_repository=services.task_repository,
        tool_call_repository=services.tool_call_repository,
        session_repository=services.session_repository,
    )
    return replace(
        services,
        settings=settings,
        runtime=runtime,
        answer_composer=answer_composer,
    )


async def close_app_services(services: AppServices) -> None:
    """Release HTTP clients held by the configuration-bound agent stack."""

    aclose = getattr(services.runtime, "aclose", None)
    if aclose is None:
        return
    try:
        await aclose()
    except Exception:  # noqa: BLE001 - 关闭失败不能影响进程退出或热更新
        logger.exception("app_services_close_failed")


def create_app(services: AppServices | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        manager = _install_task_manager(application)
        await manager.startup()
        try:
            yield
        finally:
            await manager.shutdown()
            await close_app_services(application.state.services)

    app = FastAPI(
        title="BioInsight API",
        version="0.1.0",
        description="Biomedical literature and sequence retrieval Agent API.",
        lifespan=lifespan,
    )
    app.state.services = services or build_app_services()
    app.include_router(router)
    app.include_router(settings_router)

    desktop_ui_dir = Path(__file__).resolve().parents[1] / "ui" / "desktop"
    if desktop_ui_dir.is_dir():
        @app.get("/", include_in_schema=False)
        async def desktop_ui_redirect() -> RedirectResponse:
            return RedirectResponse(url="/app/")

        app.mount("/app", StaticFiles(directory=desktop_ui_dir, html=True), name="desktop-ui")

    @app.exception_handler(BioInsightError)
    async def bioinsight_error_handler(
        request: Request,
        exc: BioInsightError,
    ) -> JSONResponse:
        del request
        return _error_response(
            status_code=_status_for_error(exc.code),
            error=APIErrorDetail(
                code=exc.code.value,
                message=exc.message,
                retryable=exc.retryable,
                details=dict(exc.details),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        del request
        detail = exc.detail
        if isinstance(detail, dict):
            code = str(detail.get("code", _code_for_status(exc.status_code)))
            message = str(detail.get("message", detail))
            raw_details = detail.get("details")
            raw_suggestions = detail.get("suggestions")
            return _error_response(
                status_code=exc.status_code,
                error=APIErrorDetail(
                    code=code,
                    message=message,
                    retryable=bool(detail.get("retryable", False)),
                    details=raw_details if isinstance(raw_details, dict) else {},
                    suggestions=(
                        [str(item) for item in raw_suggestions]
                        if isinstance(raw_suggestions, list)
                        else []
                    ),
                ),
            )
        code = _code_for_status(exc.status_code)
        message = str(detail)
        return _error_response(
            status_code=exc.status_code,
            error=APIErrorDetail(code=code, message=message),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        del request
        errors = [
            {
                "location": [str(part) for part in error["loc"]],
                "message": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return _error_response(
            status_code=422,
            error=APIErrorDetail(
                code=ErrorCode.INVALID_ARGUMENT.value,
                message="request validation failed",
                details={"errors": errors},
            ),
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("api_unexpected_error", extra={"path": request.url.path})
        return _error_response(
            status_code=500,
            error=APIErrorDetail(
                code=ErrorCode.INTERNAL_ERROR.value,
                message="internal server error",
            ),
        )

    return app


def _install_task_manager(app: FastAPI) -> TaskManager:
    """Attach the turn runner to the singleton task manager of this process."""

    services = app.state.services
    manager = services.task_manager
    if manager is None:
        manager = TaskManager(
            task_repository=services.task_repository,
            session_repository=services.session_repository,
            max_concurrency=services.settings.agent_max_concurrent_tasks,
        )
        services.task_manager = manager

    async def runner(
        job: TaskJob,
        emit: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        # 每次执行都读当前的 services，热更新后排队中的任务自动用上新配置
        return await run_turn_task(app.state.services, job, emit)

    manager.bind_runner(runner)
    return manager


def _error_response(*, status_code: int, error: APIErrorDetail) -> JSONResponse:
    payload = ErrorResponse(error=error)
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
    )


def _status_for_error(code: ErrorCode) -> int:
    return {
        ErrorCode.INVALID_ARGUMENT: 400,
        ErrorCode.INVALID_MODEL_OUTPUT: 502,
        ErrorCode.NOT_FOUND: 404,
        ErrorCode.AMBIGUOUS_ENTITY: 409,
        ErrorCode.PERMISSION_DENIED: 403,
        ErrorCode.LLM_INSUFFICIENT_BALANCE: 402,
        ErrorCode.LLM_NOT_CONFIGURED: 400,
        ErrorCode.TIMEOUT: 504,
        ErrorCode.RATE_LIMITED: 429,
        ErrorCode.UPSTREAM_UNAVAILABLE: 503,
        ErrorCode.MAX_STEPS_EXCEEDED: 422,
        ErrorCode.INTERNAL_ERROR: 500,
    }.get(code, 500)


def _code_for_status(status_code: int) -> str:
    return {
        400: ErrorCode.INVALID_ARGUMENT.value,
        403: ErrorCode.PERMISSION_DENIED.value,
        404: ErrorCode.NOT_FOUND.value,
        409: ErrorCode.AMBIGUOUS_ENTITY.value,
        422: ErrorCode.INVALID_ARGUMENT.value,
        429: ErrorCode.RATE_LIMITED.value,
        503: ErrorCode.UPSTREAM_UNAVAILABLE.value,
        504: ErrorCode.TIMEOUT.value,
    }.get(status_code, ErrorCode.INTERNAL_ERROR.value)


__all__ = [
    "AppServices",
    "build_app_services",
    "close_app_services",
    "create_app",
    "reload_app_services",
]