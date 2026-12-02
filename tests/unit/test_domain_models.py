from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import SequenceType, StepStatus, TaskStatus
from bioinsight.domain.models import (
    GeneRecord,
    LiteratureArticle,
    PlanStep,
    SequenceArtifact,
    TaskState,
    ToolError,
    ToolResult,
)
from bioinsight.tools.base import BaseTool, ToolContext
from bioinsight.tools.base import ToolResult as BaseToolResult


@pytest.mark.parametrize(
    ("model_type", "payload"),
    [
        (TaskState, {"task_id": "task-1", "user_intent": "find TP53"}),
        (PlanStep, {"step_id": "step-1", "arguments": {}}),
        (ToolError, {"code": ErrorCode.TIMEOUT}),
        (ToolResult, {"data": {}}),
        (LiteratureArticle, {"title": "TP53 study"}),
        (GeneRecord, {"official_symbol": "TP53"}),
        (
            SequenceArtifact,
            {
                "length": 100,
                "artifact_path": "data/artifacts/sequence.fasta",
                "source_url": "https://example.test/sequence",
                "checksum": "sha256:abc",
            },
        ),
    ],
)
def test_required_model_fields_are_enforced(
    model_type: type[BaseModel], payload: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model_type.model_validate(payload)


def test_task_state_defaults_follow_architecture_contract() -> None:
    state = TaskState(
        session_id="session-1",
        task_id="task-1",
        user_intent="Find TP53 literature",
    )

    assert state.active_gene is None
    assert state.species == "human"
    assert state.pmids == []
    assert state.selected_pmid is None
    assert state.sequence_accession is None
    assert state.artifacts == []
    assert state.pending_clarification is None
    assert state.step_count == 0
    assert state.status is TaskStatus.CREATED


def test_plan_step_defaults_to_pending() -> None:
    step = PlanStep(
        step_id="step-1",
        tool_name="search_literature",
        arguments={"query": "TP53 cancer"},
    )

    assert step.description is None
    assert step.depends_on == []
    assert step.status is StepStatus.PENDING


def test_tool_error_derives_retryability_from_error_code() -> None:
    retryable_error = ToolError(code=ErrorCode.TIMEOUT, message="Request timed out")
    terminal_error = ToolError(code=ErrorCode.NOT_FOUND, message="No match")

    assert retryable_error.retryable is True
    assert retryable_error.suggestions == []
    assert terminal_error.retryable is False


def test_tool_result_success_and_failure_contracts() -> None:
    success = ToolResult[dict[str, str]](
        ok=True,
        data={"pmid": "12345678"},
        source="PubMed",
    )
    failure = ToolResult[dict[str, str]](
        ok=False,
        error=ToolError(code=ErrorCode.NOT_FOUND, message="No match"),
        source="NCBI",
    )

    assert success.error is None
    assert success.data == {"pmid": "12345678"}
    assert success.retrieved_at.tzinfo is UTC
    assert failure.data is None
    assert failure.error is not None
    assert failure.error.code is ErrorCode.NOT_FOUND
    assert BaseToolResult is ToolResult


def test_tool_result_rejects_inconsistent_ok_and_error() -> None:
    with pytest.raises(ValidationError, match="successful tool result"):
        ToolResult[dict[str, str]](
            ok=True,
            data={},
            error=ToolError(code=ErrorCode.NOT_FOUND, message="No match"),
            source="PubMed",
        )

    with pytest.raises(ValidationError, match="failed tool result"):
        ToolResult[dict[str, str]](ok=False, source="PubMed")


def test_literature_article_required_and_optional_fields() -> None:
    article = LiteratureArticle(pmid="12345678", title="TP53 study")

    assert article.journal is None
    assert article.publication_date is None
    assert article.doi is None
    assert article.abstract is None
    assert article.source_url is None


def test_gene_record_defaults() -> None:
    record = GeneRecord(gene_id="7157", official_symbol="TP53")

    assert record.species == "human"
    assert record.aliases == []
    assert record.source_url is None


def test_sequence_artifact_contains_metadata_but_no_sequence_body() -> None:
    artifact = SequenceArtifact(
        accession="NM_000546.6",
        length=2521,
        artifact_path=Path("data/artifacts/NM_000546.6.fasta"),
        source_url="https://example.test/NM_000546.6",
        checksum="sha256:abc123",
    )

    assert artifact.sequence_type is SequenceType.CDNA
    assert artifact.species == "human"
    assert artifact.retrieved_at.tzinfo is UTC
    assert "sequence" not in SequenceArtifact.model_fields
    assert "sequence_text" not in SequenceArtifact.model_fields

    with pytest.raises(ValidationError):
        SequenceArtifact(
            accession="NM_000546.6",
            length=2521,
            artifact_path=Path("data/artifacts/NM_000546.6.fasta"),
            source_url="https://example.test/NM_000546.6",
            checksum="sha256:abc123",
            sequence_text="ATGC",
        )


class DummyInput(BaseModel):
    query: str


class DummyTool:
    name = "dummy_tool"
    description = "Test tool"
    input_model = DummyInput

    async def run(self, arguments: DummyInput, context: ToolContext) -> ToolResult[dict[str, str]]:
        return ToolResult[dict[str, str]](
            ok=True,
            data={"query": arguments.query, "trace_id": context.trace_id},
            source="test",
            retrieved_at=datetime(2026, 11, 30, tzinfo=UTC),
        )


@pytest.mark.asyncio
async def test_base_tool_protocol_and_context() -> None:
    context = ToolContext(trace_id="trace-1", session_id="session-1", task_id="task-1")
    tool = DummyTool()

    assert isinstance(tool, BaseTool)
    assert context.step == 0
    result = await tool.run(DummyInput(query="TP53"), context)

    assert result.ok is True
    assert result.data == {"query": "TP53", "trace_id": "trace-1"}
    assert result.retrieved_at == datetime(2026, 11, 30, tzinfo=UTC)


def test_literature_article_accepts_dates() -> None:
    article = LiteratureArticle(
        pmid="12345678",
        title="TP53 study",
        publication_date=date(2026, 11, 30),
    )

    assert article.publication_date == date(2026, 11, 30)
