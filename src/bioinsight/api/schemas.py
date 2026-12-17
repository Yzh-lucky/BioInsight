from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bioinsight.agent.answers import AnswerCitation
from bioinsight.agent.state import EvidenceItem
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import PlanStep, SequenceArtifact, TaskState


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HealthResponse(APIModel):
    status: Literal["ok"] = "ok"
    environment: str = Field(min_length=1)


class SessionCreateResponse(APIModel):
    session_id: str = Field(min_length=1)


class SessionSummary(APIModel):
    session_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    preview: str | None = None
    created_at: datetime
    updated_at: datetime
    message_count: int = Field(ge=0)
    task_count: int = Field(ge=0)
    latest_task_id: str | None = None
    latest_task_status: TaskStatus | None = None


class SessionListResponse(APIModel):
    sessions: list[SessionSummary] = Field(default_factory=list)
    next_cursor: str | None = None


class SessionRenameRequest(APIModel):
    title: str = Field(min_length=1, max_length=120)


class SessionHistoryMessage(APIModel):
    message_id: int
    role: str = Field(min_length=1)
    content: str = Field(min_length=1)
    task_id: str | None = None
    created_at: datetime


class SessionDetailResponse(APIModel):
    session_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    preview: str | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[SessionHistoryMessage] = Field(default_factory=list)
    tasks: list[TaskState] = Field(default_factory=list)


class MessageRequest(APIModel):
    message: str = Field(min_length=1)
    client_message_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_.:-]+$",
    )


class APIErrorDetail(APIModel):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)
    suggestions: list[str] = Field(default_factory=list)


class TurnAccepted(APIModel):
    """Submit result; the answer itself arrives on the task event stream."""

    session_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    status: TaskStatus
    client_message_id: str | None = None


class TurnCancelResponse(APIModel):
    task_id: str = Field(min_length=1)
    status: TaskStatus


class ErrorResponse(APIModel):
    error: APIErrorDetail


class MessageResponse(APIModel):
    session_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    status: TaskStatus
    answer: str | None = None
    answer_status: Literal["complete", "partial", "failed", "no_evidence"] | None = None
    citations: list[AnswerCitation] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    artifacts: list[SequenceArtifact] = Field(default_factory=list)
    errors: list[APIErrorDetail] = Field(default_factory=list)
    clarification_needed: str | None = None


class ToolCallTrace(APIModel):
    tool_call_id: int
    trace_id: str
    tool_name: str
    tool_input: dict[str, Any]
    tool_output_summary: dict[str, Any] | None = None
    status: str
    error_code: str | None = None
    latency_ms: float | None = None
    retry_count: int = 0
    created_at: datetime


class LLMUsageTrace(APIModel):
    usage_id: int
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: float
    request_id: str | None = None
    created_at: datetime


class MessageTrace(APIModel):
    message_id: int
    role: str
    content: str
    created_at: datetime


class TaskTraceResponse(APIModel):
    task_id: str = Field(min_length=1)
    status: TaskStatus
    steps: list[PlanStep] = Field(default_factory=list)
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
    llm_usage: list[LLMUsageTrace] = Field(default_factory=list)
    messages: list[MessageTrace] = Field(default_factory=list)


class LLMSettingsView(APIModel):
    """Model endpoint shown to the settings drawer, never with the raw key."""

    base_url: str
    model: str
    api_key_masked: str | None = None
    has_api_key: bool = False


class NCBISettingsView(APIModel):
    email: str
    api_key_masked: str | None = None
    has_api_key: bool = False


class SettingsView(APIModel):
    llm: LLMSettingsView
    ncbi: NCBISettingsView
    env_file: str
    restart_required: bool = False


class LLMSettingsUpdate(APIModel):
    """Missing or empty secret means "keep the stored value"."""

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class NCBISettingsUpdate(APIModel):
    email: str | None = None
    api_key: str | None = None


class SettingsUpdate(APIModel):
    llm: LLMSettingsUpdate | None = None
    ncbi: NCBISettingsUpdate | None = None
    verify: bool = True
