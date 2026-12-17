from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import SequenceType, StepStatus, TaskStatus


class DomainModel(BaseModel):
    """Base model with strict domain input defaults."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolError(DomainModel):
    """Error payload embedded in a tool result."""

    code: ErrorCode
    message: str = Field(min_length=1)
    retryable: bool = False
    suggestions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def derive_retryable(self) -> "ToolError":
        self.retryable = self.code.retryable
        return self


class ToolResult[DataT](DomainModel):
    """Generic success/failure envelope shared by all tools."""

    ok: bool
    data: DataT | None = None
    error: ToolError | None = None
    source: str = Field(min_length=1)
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def validate_status_payload(self) -> Self:
        if self.ok and self.error is not None:
            raise ValueError("successful tool result must not include an error")
        if not self.ok and self.error is None:
            raise ValueError("failed tool result must include an error")
        return self


class PlanStep(DomainModel):
    """One bounded action in an execution plan."""

    step_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    arguments: dict[str, Any]
    description: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    status: StepStatus = StepStatus.PENDING


class EvidenceRecord(DomainModel):
    """Persisted evidence emitted by one executed plan step."""

    step_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    data: Any
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # 该记录最初由哪一轮任务产生；继承到后续轮次时保持不变，用于区分「本轮新增 / 历史继承」
    origin_task_id: str | None = Field(default=None, min_length=1)


class FullTextSection(DomainModel):
    """One titled section taken from a PMC full text."""

    title: str = ""
    text: str = Field(min_length=1)


class LiteratureArticle(DomainModel):
    """Metadata and abstract for one PubMed article."""

    pmid: str = Field(min_length=1, pattern=r"^\d+$")
    title: str = Field(min_length=1)
    journal: str | None = None
    publication_date: date | None = None
    doi: str | None = None
    abstract: str | None = None
    abstract_available: bool = False
    source_url: str | None = None
    publication_types: list[str] = Field(default_factory=list)
    pmcid: str | None = None
    full_text_sections: list[FullTextSection] = Field(default_factory=list)

    @model_validator(mode="after")
    def derive_abstract_available(self) -> Self:
        self.abstract_available = bool(self.abstract and self.abstract.strip())
        return self


class GeneRecord(DomainModel):
    """Canonical gene identity resolved from an external source."""

    gene_id: str = Field(min_length=1)
    official_symbol: str = Field(min_length=1)
    species: str = Field(default="human", min_length=1)
    aliases: list[str] = Field(default_factory=list)
    source_url: str | None = None


class SequenceArtifact(DomainModel):
    """Metadata for a sequence stored outside the LLM context."""

    accession: str = Field(min_length=1)
    sequence_type: SequenceType = SequenceType.CDNA
    species: str = Field(default="human", min_length=1)
    length: int = Field(gt=0)
    artifact_path: Path
    source_url: str = Field(min_length=1)
    checksum: str = Field(min_length=1)
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TaskState(DomainModel):
    """Persisted state for one bounded agent task."""

    session_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    user_intent: str = Field(min_length=1)
    active_gene: str | None = None
    species: str = Field(default="human", min_length=1)
    pmids: list[str] = Field(default_factory=list)
    selected_pmid: str | None = None
    sequence_accession: str | None = None
    artifacts: list[SequenceArtifact] = Field(default_factory=list)
    steps: list[PlanStep] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    pending_clarification: str | None = None
    pending_slot: Literal["gene_symbol", "pmid"] | None = None
    # 上一次文献检索的检索式与下一页起点，用于「再来 N 篇」翻页
    last_literature_query: str | None = None
    literature_next_offset: int = Field(default=0, ge=0)
    step_count: int = Field(default=0, ge=0)
    status: TaskStatus = TaskStatus.CREATED
