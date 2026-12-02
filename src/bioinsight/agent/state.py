from typing import Any

from pydantic import Field

from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import DomainModel, SequenceArtifact


class RuntimeIssue(DomainModel):
    """A serializable error observed during one agent turn."""

    code: ErrorCode
    message: str = Field(min_length=1)
    step_id: str | None = None
    retryable: bool = False
    suggestions: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class EvidenceItem(DomainModel):
    """Tool output retained as traceable evidence for answer composition."""

    step_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    data: Any


class TaskRunResult(DomainModel):
    """Outcome of one bounded Agent turn."""

    task_id: str = Field(min_length=1)
    status: TaskStatus
    evidence: list[EvidenceItem] = Field(default_factory=list)
    artifacts: list[SequenceArtifact] = Field(default_factory=list)
    errors: list[RuntimeIssue] = Field(default_factory=list)
    clarification_needed: str | None = None
    steps_executed: int = Field(default=0, ge=0)