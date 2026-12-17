from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.context import ContextResolver
from bioinsight.agent.planner import ExecutionPlan, PlannedStep
from bioinsight.agent.runtime import AgentRuntime
from bioinsight.agent.state import TaskRunResult
from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import StepStatus, TaskStatus
from bioinsight.domain.models import (
    GeneRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
    ToolError,
    ToolResult,
)
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import (
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
)
from bioinsight.tools.base import ToolContext
from bioinsight.tools.pubmed import SearchResult
from bioinsight.tools.registry import ToolRegistry


class SearchInput(BaseModel):
    query: str
    retstart: int = 0
    max_results: int = 5


class DetailsInput(BaseModel):
    pmids: list[str]


class GeneInput(BaseModel):
    gene_symbol: str
    species: str = "human"


class SequenceInput(BaseModel):
    gene_id: str
    species: str = "human"
    sequence_type: str = "cdna"
    format: str = "fasta"


class FakeGateway:
    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self.payloads = list(payloads)
        self.calls = 0

    async def generate_json(
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        response_model: type[BaseModel],
        temperature: float = 0.0,
    ) -> LLMResult[Any]:
        del task_id, messages, temperature
        self.calls += 1
        content = response_model.model_validate(self.payloads.pop(0))
        return LLMResult[Any](
            content=content,
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


class ScriptedTool:
    def __init__(
        self,
        *,
        name: str,
        input_model: type[BaseModel],
        results: list[ToolResult[Any]],
    ) -> None:
        self.name = name
        self.description = f"Scripted test tool {name}."
        self.input_model = input_model
        self.results = list(results)
        self.calls = 0
        self.received_arguments: list[BaseModel] = []

    async def run(
        self,
        arguments: BaseModel,
        context: ToolContext,
    ) -> ToolResult[Any]:
        del context
        self.calls += 1
        self.received_arguments.append(arguments)
        return self.results.pop(0)


@pytest.fixture
def db_session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as session:
        SessionRepository(session).create("session-1")
        yield session
    engine.dispose()


def settings(*, max_steps: int = 5, tool_retries: int = 1) -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="secret-api-key",
        ncbi_email="developer@example.com",
        agent_max_steps=max_steps,
        tool_max_retries=tool_retries,
    )


def intent_payload(*, user_intent: str = "literature_search") -> dict[str, Any]:
    return {
        "user_intent": user_intent,
        "entities": {
            "gene_symbol": "TP53",
            "gene_id": "7157",
            "species": "human",
            "literature_query": "TP53 cancer",
            "sequence_type": "cdna",
        },
        "assumptions": [],
        "clarification_needed": None,
    }


def success(data: Any, *, source: str = "TestTool") -> ToolResult[Any]:
    return ToolResult[Any](ok=True, data=data, source=source)


def failure(code: ErrorCode) -> ToolResult[Any]:
    return ToolResult[Any](
        ok=False,
        error=ToolError(code=code, message="scripted tool failure"),
        source="TestTool",
    )


def runtime_for(
    db_session: Session,
    configured: Settings,
    gateway: FakeGateway,
    tools: list[ScriptedTool],
    *,
    context_resolver: ContextResolver | None = None,
) -> AgentRuntime:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return AgentRuntime(
        configured,
        gateway=gateway,  # type: ignore[arg-type]
        registry=registry,
        task_repository=TaskRepository(db_session),
        tool_call_repository=ToolCallRepository(db_session),
        context_resolver=context_resolver,
        retry_backoff_seconds=0,
    )


@pytest.mark.asyncio
async def test_run_turn_completes_plan_and_persists_steps_evidence_and_artifact(
    db_session: Session,
    tmp_path: Path,
) -> None:
    artifact = SequenceArtifact(
        accession="NM_000546.6",
        species="human",
        length=2512,
        artifact_path=tmp_path / "NM_000546.6.fasta",
        source_url="https://example.test/NM_000546.6",
        checksum="sha256:" + "a" * 64,
    )
    search_tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[success(SearchResult(pmids=["12345678"], count=1), source="PubMed")],
    )
    sequence_tool = ScriptedTool(
        name="get_sequence",
        input_model=SequenceInput,
        results=[success(artifact, source="NCBI")],
    )
    gateway = FakeGateway(
        [
            intent_payload(user_intent="combined"),
            {
                "steps": [
                    {
                        "step_id": "search-step",
                        "tool_name": "search_literature",
                        "args": {"query": "TP53 cancer"},
                        "depends_on": [],
                        "purpose": "Find literature.",
                    },
                    {
                        "step_id": "sequence-step",
                        "tool_name": "get_sequence",
                        "args": {"gene_id": "7157"},
                        "depends_on": [],
                        "purpose": "Fetch the transcript.",
                    },
                ]
            },
        ]
    )
    runtime = runtime_for(db_session, settings(), gateway, [search_tool, sequence_tool])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-1",
        user_message="Find TP53 literature and its sequence.",
        trace_id="trace-1",
    )

    assert isinstance(result, TaskRunResult)
    assert result.status is TaskStatus.COMPLETED
    assert result.errors == []
    assert len(result.evidence) == 1
    assert result.evidence[0].step_id == "search-step"
    assert result.evidence[0].data == SearchResult(pmids=["12345678"], count=1)
    assert result.artifacts == [artifact]
    assert result.steps_executed == 2

    state = TaskRepository(db_session).get_state("task-1")
    assert state is not None
    assert state.status is TaskStatus.COMPLETED
    assert state.evidence[0].origin_task_id == "task-1"
    assert state.step_count == 2
    assert [step.status for step in state.steps] == [
        StepStatus.COMPLETED,
        StepStatus.COMPLETED,
    ]
    assert state.pmids == ["12345678"]
    assert state.sequence_accession == "NM_000546.6"
    assert state.artifacts == [artifact]
    calls = ToolCallRepository(db_session).list_for_task("task-1")
    assert [record.tool_name for record in calls] == ["search_literature", "get_sequence"]
    assert all(record.status == "success" for record in calls)


@pytest.mark.asyncio
async def test_run_turn_retries_retryable_tool_failure(db_session: Session) -> None:
    tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[
            failure(ErrorCode.TIMEOUT),
            success(SearchResult(pmids=["12345678"], count=1)),
        ],
    )
    gateway = FakeGateway(
        [
            intent_payload(),
            {
                "steps": [
                    {
                        "step_id": "search-step",
                        "tool_name": "search_literature",
                        "args": {"query": "TP53 cancer"},
                        "depends_on": [],
                        "purpose": "Find literature.",
                    }
                ]
            },
        ]
    )
    runtime = runtime_for(
        db_session,
        settings(tool_retries=1),
        gateway,
        [tool],
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-retry",
        user_message="Find TP53 literature.",
        trace_id="trace-retry",
    )

    assert result.status is TaskStatus.COMPLETED
    assert tool.calls == 2
    call = ToolCallRepository(db_session).list_for_task("task-retry")[0]
    assert call.status == "success"
    assert call.retry_count == 1


@pytest.mark.asyncio
async def test_run_turn_stops_at_agent_max_steps(db_session: Session) -> None:
    tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[
            success(SearchResult(pmids=["1"], count=1)),
            success(SearchResult(pmids=["2"], count=1)),
        ],
    )
    gateway = FakeGateway(
        [
            intent_payload(),
            {
                "steps": [
                    {
                        "step_id": "step-1",
                        "tool_name": "search_literature",
                        "args": {"query": "TP53"},
                        "depends_on": [],
                        "purpose": "First lookup.",
                    },
                    {
                        "step_id": "step-2",
                        "tool_name": "search_literature",
                        "args": {"query": "MDM2"},
                        "depends_on": [],
                        "purpose": "Second lookup.",
                    },
                ]
            },
        ]
    )
    runtime = runtime_for(
        db_session,
        settings(max_steps=1),
        gateway,
        [tool],
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-max",
        user_message="Run two literature searches.",
        trace_id="trace-max",
    )

    assert result.status is TaskStatus.FAILED
    assert result.steps_executed == 1
    assert len(result.errors) == 1
    assert result.errors[0].code is ErrorCode.MAX_STEPS_EXCEEDED
    assert result.errors[0].step_id == "step-2"
    assert tool.calls == 1
    state = TaskRepository(db_session).get_state("task-max")
    assert state is not None
    assert state.step_count == 1
    assert [step.status for step in state.steps] == [
        StepStatus.COMPLETED,
        StepStatus.SKIPPED,
    ]


@pytest.mark.asyncio
async def test_run_turn_rejects_plan_with_unregistered_tool(db_session: Session) -> None:
    gateway = FakeGateway(
        [
            intent_payload(),
            {
                "steps": [
                    {
                        "step_id": "invalid-step",
                        "tool_name": "invented_tool",
                        "args": {"query": "TP53"},
                        "depends_on": [],
                        "purpose": "Use an invalid tool.",
                    }
                ]
            },
        ]
    )
    runtime = runtime_for(
        db_session,
        settings(),
        gateway,
        [
            ScriptedTool(
                name="search_literature",
                input_model=SearchInput,
                results=[],
            )
        ],
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-invalid-plan",
        user_message="Find TP53 literature.",
        trace_id="trace-invalid-plan",
    )

    assert result.status is TaskStatus.FAILED
    assert result.errors[0].code is ErrorCode.INVALID_MODEL_OUTPUT
    assert result.steps_executed == 0
    assert ToolCallRepository(db_session).list_for_task("task-invalid-plan") == []
    state = TaskRepository(db_session).get_state("task-invalid-plan")
    assert state is not None
    assert state.status is TaskStatus.FAILED
    assert state.steps == []


@pytest.mark.asyncio
async def test_runtime_resolves_dependency_output_placeholders(db_session: Session) -> None:
    gateway = FakeGateway(
        [
            intent_payload(user_intent="sequence_retrieval"),
            {
                "steps": [
                    {
                        "step_id": "lookup",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "human"},
                        "depends_on": [],
                        "purpose": "Resolve TP53.",
                    },
                    {
                        "step_id": "fetch",
                        "tool_name": "get_sequence",
                        "args": {
                            "gene_id": "$lookup.gene_id",
                            "species": "human",
                            "sequence_type": "cdna",
                            "format": "fasta",
                        },
                        "depends_on": ["lookup"],
                        "purpose": "Fetch the resolved gene sequence.",
                    },
                ]
            },
        ]
    )
    gene_tool = ScriptedTool(
        name="resolve_gene",
        input_model=GeneInput,
        results=[
            success(
                GeneRecord(
                    gene_id="7157",
                    official_symbol="TP53",
                    species="human",
                    source_url="https://example.test/gene/7157",
                ),
                source="NCBI",
            )
        ],
    )
    sequence_tool = ScriptedTool(
        name="get_sequence",
        input_model=SequenceInput,
        results=[success({"fetched": True}, source="NCBI")],
    )
    runtime = runtime_for(
        db_session,
        settings(),
        gateway,
        [gene_tool, sequence_tool],
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-placeholder",
        user_message="Fetch TP53 sequence.",
        trace_id="trace-placeholder",
    )

    assert result.status is TaskStatus.COMPLETED
    assert len(sequence_tool.received_arguments) == 1
    sequence_arguments = sequence_tool.received_arguments[0]
    assert isinstance(sequence_arguments, SequenceInput)
    assert sequence_arguments.gene_id == "7157"


@pytest.mark.asyncio
async def test_runtime_resolves_angle_bracket_placeholder_notation(db_session: Session) -> None:
    """规划器把元变量写进字面量（$<step>.field）时仍要解析成上游输出。"""

    gateway = FakeGateway(
        [
            intent_payload(user_intent="sequence_retrieval"),
            {
                "steps": [
                    {
                        "step_id": "lookup",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "human"},
                        "depends_on": [],
                        "purpose": "Resolve TP53.",
                    },
                    {
                        "step_id": "fetch",
                        "tool_name": "get_sequence",
                        "args": {
                            "gene_id": "$<lookup>.gene_id",
                            "species": "human",
                            "sequence_type": "cdna",
                            "format": "fasta",
                        },
                        "depends_on": ["lookup"],
                        "purpose": "Fetch the resolved gene sequence.",
                    },
                ]
            },
        ]
    )
    gene_tool = ScriptedTool(
        name="resolve_gene",
        input_model=GeneInput,
        results=[
            success(
                GeneRecord(
                    gene_id="7157",
                    official_symbol="TP53",
                    species="human",
                    source_url="https://example.test/gene/7157",
                ),
                source="NCBI",
            )
        ],
    )
    sequence_tool = ScriptedTool(
        name="get_sequence",
        input_model=SequenceInput,
        results=[success({"fetched": True}, source="NCBI")],
    )
    runtime = runtime_for(db_session, settings(), gateway, [gene_tool, sequence_tool])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-bracket-placeholder",
        user_message="Fetch TP53 sequence.",
        trace_id="trace-bracket-placeholder",
    )

    assert result.status is TaskStatus.COMPLETED
    assert len(sequence_tool.received_arguments) == 1
    sequence_arguments = sequence_tool.received_arguments[0]
    assert isinstance(sequence_arguments, SequenceInput)
    assert sequence_arguments.gene_id == "7157"


@pytest.mark.asyncio
async def test_runtime_rejects_malformed_placeholder_before_calling_tool(
    db_session: Session,
) -> None:
    """残缺的占位符要报模型输出异常，而不是把字面量当参数喂给工具。"""

    gateway = FakeGateway(
        [
            intent_payload(user_intent="sequence_retrieval"),
            {
                "steps": [
                    {
                        "step_id": "lookup",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "human"},
                        "depends_on": [],
                        "purpose": "Resolve TP53.",
                    },
                    {
                        "step_id": "fetch",
                        "tool_name": "get_sequence",
                        "args": {
                            "gene_id": "$lookup",
                            "species": "human",
                            "sequence_type": "cdna",
                            "format": "fasta",
                        },
                        "depends_on": ["lookup"],
                        "purpose": "Fetch the resolved gene sequence.",
                    },
                ]
            },
        ]
    )
    gene_tool = ScriptedTool(
        name="resolve_gene",
        input_model=GeneInput,
        results=[
            success(
                GeneRecord(
                    gene_id="7157",
                    official_symbol="TP53",
                    species="human",
                    source_url="https://example.test/gene/7157",
                ),
                source="NCBI",
            )
        ],
    )
    sequence_tool = ScriptedTool(
        name="get_sequence",
        input_model=SequenceInput,
        results=[success({"fetched": True}, source="NCBI")],
    )
    runtime = runtime_for(db_session, settings(), gateway, [gene_tool, sequence_tool])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-malformed-placeholder",
        user_message="Fetch TP53 sequence.",
        trace_id="trace-malformed-placeholder",
    )

    assert result.status is TaskStatus.FAILED
    assert result.errors[0].code is ErrorCode.INVALID_MODEL_OUTPUT
    assert "malformed output reference" in result.errors[0].message
    assert sequence_tool.received_arguments == []


@pytest.mark.asyncio
async def test_model_clarification_is_ignored_when_pmid_is_known(db_session: Session) -> None:
    """模型反问不代表真的缺信息：PMID 已确定时照样执行。"""

    gateway = FakeGateway(
        [
            {
                "user_intent": "literature_search",
                "entities": {"pmid": "41272918"},
                "assumptions": [],
                "clarification_needed": "Which article do you mean?",
            },
        ]
    )
    details_tool = ScriptedTool(
        name="get_article_details",
        input_model=DetailsInput,
        results=[success({"pmid": "41272918"}, source="PubMed")],
    )
    runtime = runtime_for(db_session, settings(), gateway, [details_tool])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-clarify-suppressed",
        user_message="PMID 41272918的摘要",
        trace_id="trace-clarify-suppressed",
    )

    assert result.status is TaskStatus.COMPLETED
    assert len(details_tool.received_arguments) == 1


@pytest.mark.asyncio
async def test_model_clarification_is_kept_when_nothing_is_known(db_session: Session) -> None:
    gateway = FakeGateway(
        [
            {
                "user_intent": "other",
                "entities": {},
                "assumptions": [],
                "clarification_needed": "请明确你要查询的基因或文献主题。",
            },
        ]
    )
    runtime = runtime_for(db_session, settings(), gateway, [])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-clarify-kept",
        user_message="帮我看看那个",
        trace_id="trace-clarify-kept",
    )

    assert result.status is TaskStatus.WAITING_FOR_CLARIFICATION


@pytest.mark.asyncio
async def test_known_pmid_fetches_details_without_searching(db_session: Session) -> None:
    """PMID 已明确时直接取详情，不能把 PMID 丢给 PubMed 做自由文本检索。"""

    gateway = FakeGateway(
        [
            {
                "user_intent": "literature_search",
                "entities": {"pmid": "41272918"},
                "assumptions": [],
                "clarification_needed": None,
            },
        ]
    )
    search_tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[success(SearchResult(pmids=["111"], count=1), source="PubMed")],
    )
    details_tool = ScriptedTool(
        name="get_article_details",
        input_model=DetailsInput,
        results=[success({"pmid": "41272918"}, source="PubMed")],
    )
    runtime = runtime_for(db_session, settings(), gateway, [search_tool, details_tool])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-known-pmid",
        user_message="PMID 41272918的文献摘要是什么",
        trace_id="trace-known-pmid",
    )

    assert result.status is TaskStatus.COMPLETED
    assert gateway.calls == 1, "规划器不应被调用"
    assert search_tool.received_arguments == []
    assert len(details_tool.received_arguments) == 1
    assert details_tool.received_arguments[0].pmids == ["41272918"]


@pytest.mark.asyncio
async def test_known_pmid_still_plans_when_sequence_is_requested(db_session: Session) -> None:
    """带序列诉求时不能短路成只取文献详情。"""

    gateway = FakeGateway(
        [
            {
                "user_intent": "combined",
                "entities": {
                    "pmid": "41272918",
                    "gene_symbol": "TP53",
                    "species": "human",
                    "sequence_type": "cdna",
                },
                "assumptions": [],
                "clarification_needed": None,
            },
            {
                "steps": [
                    {
                        "step_id": "lookup",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "human"},
                        "depends_on": [],
                        "purpose": "Resolve TP53.",
                    }
                ]
            },
        ]
    )
    gene_tool = ScriptedTool(
        name="resolve_gene",
        input_model=GeneInput,
        results=[
            success(
                GeneRecord(
                    gene_id="7157",
                    official_symbol="TP53",
                    species="human",
                    source_url="https://example.test/gene/7157",
                ),
                source="NCBI",
            )
        ],
    )
    runtime = runtime_for(db_session, settings(), gateway, [gene_tool])

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-pmid-combined",
        user_message="PMID 41272918 这篇文献里的 TP53 序列是什么",
        trace_id="trace-pmid-combined",
    )

    assert result.status is TaskStatus.COMPLETED
    assert gateway.calls == 2, "combined 意图仍应交给规划器"
    assert len(gene_tool.received_arguments) == 1


@pytest.mark.asyncio
async def test_runtime_converts_empty_upstream_output_to_not_found(db_session: Session) -> None:
    gateway = FakeGateway(
        [
            intent_payload(),
            {
                "steps": [
                    {
                        "step_id": "search",
                        "tool_name": "search_literature",
                        "args": {"query": "TP5X"},
                        "depends_on": [],
                        "purpose": "Search PubMed.",
                    },
                    {
                        "step_id": "details",
                        "tool_name": "get_article_details",
                        "args": {"pmids": "$search.pmids"},
                        "depends_on": ["search"],
                        "purpose": "Load article details.",
                    },
                ]
            },
        ]
    )
    search_tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[success(SearchResult(pmids=[], count=0), source="PubMed")],
    )
    details_tool = ScriptedTool(
        name="get_article_details",
        input_model=DetailsInput,
        results=[success({"unused": True}, source="PubMed")],
    )
    runtime = runtime_for(
        db_session,
        settings(),
        gateway,
        [search_tool, details_tool],
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-empty-upstream",
        user_message="Find TP5X literature.",
        trace_id="trace-empty-upstream",
    )

    assert result.status is TaskStatus.FAILED
    assert result.errors[0].code is ErrorCode.NOT_FOUND
    assert "没有可展示的结果" in result.errors[0].message
    assert details_tool.received_arguments == []
    state = TaskRepository(db_session).get_state("task-empty-upstream")
    assert state is not None
    assert [step.status for step in state.steps] == [
        StepStatus.COMPLETED,
        StepStatus.SKIPPED,
    ]


@pytest.mark.asyncio
async def test_runtime_checks_step_dependencies_before_execution(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[success(SearchResult(pmids=["1"], count=1))],
    )
    gateway = FakeGateway([intent_payload()])
    runtime = runtime_for(db_session, settings(), gateway, [tool])
    invalid_plan = ExecutionPlan.model_construct(
        steps=[
            PlannedStep(
                step_id="step-1",
                tool_name="search_literature",
                args={"query": "TP53"},
                depends_on=[],
                purpose="First lookup.",
            ),
            PlannedStep(
                step_id="step-2",
                tool_name="search_literature",
                args={"query": "MDM2"},
                depends_on=["missing-step"],
                purpose="Dependent lookup.",
            ),
        ]
    )

    async def fake_create_plan(*args: Any, **kwargs: Any) -> ExecutionPlan:
        del args, kwargs
        return invalid_plan

    monkeypatch.setattr(runtime.planner, "create_plan", fake_create_plan)

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-dependency",
        user_message="Run dependent searches.",
        trace_id="trace-dependency",
    )

    assert result.status is TaskStatus.FAILED
    assert result.errors[0].code is ErrorCode.INVALID_MODEL_OUTPUT
    assert "dependency" in result.errors[0].message
    assert tool.calls == 0
    state = TaskRepository(db_session).get_state("task-dependency")
    assert state is not None
    assert state.steps[0].status is StepStatus.SKIPPED

@pytest.mark.asyncio
async def test_more_results_reuses_saved_query_and_offset(db_session: Session) -> None:
    repository = TaskRepository(db_session)
    repository.save(
        TaskState(
            session_id="session-1",
            task_id="task-previous",
            user_intent="previous search",
            last_literature_query="TP53 cancer",
            literature_next_offset=5,
            status=TaskStatus.COMPLETED,
        )
    )

    search_tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[success(SearchResult(pmids=["99999999"], count=42), source="PubMed")],
    )
    details_tool = ScriptedTool(
        name="get_article_details",
        input_model=DetailsInput,
        results=[
            success(
                [LiteratureArticle(pmid="99999999", title="Follow-up article")],
                source="PubMed",
            )
        ],
    )
    gateway = FakeGateway([])
    resolver = ContextResolver(repository, SessionRepository(db_session))
    runtime = runtime_for(
        db_session,
        settings(),
        gateway,
        [search_tool, details_tool],
        context_resolver=resolver,
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-more",
        user_message="再来 10 篇",
    )

    assert result.status is TaskStatus.COMPLETED
    assert gateway.calls == 0
    search_arguments = search_tool.received_arguments[0]
    assert search_arguments.query == "TP53 cancer"
    assert search_arguments.retstart == 5
    assert search_arguments.max_results == 10
    state = repository.get_state("task-more")
    assert state is not None
    assert state.literature_next_offset == 6

@pytest.mark.asyncio
async def test_empty_search_result_is_broadened_once(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search_tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[
            success(SearchResult(pmids=[], count=0), source="PubMed"),
            success(SearchResult(pmids=["12345678"], count=1), source="PubMed"),
        ],
    )
    details_tool = ScriptedTool(
        name="get_article_details",
        input_model=DetailsInput,
        results=[
            success(
                [LiteratureArticle(pmid="12345678", title="TP53 study")],
                source="PubMed",
            )
        ],
    )
    gateway = FakeGateway(
        [
            intent_payload(),
            {
                "steps": [
                    {
                        "step_id": "search-step",
                        "tool_name": "search_literature",
                        "args": {"query": "very narrow query"},
                        "depends_on": [],
                        "purpose": "Find literature.",
                    },
                    {
                        "step_id": "details-step",
                        "tool_name": "get_article_details",
                        "args": {"pmids": "$search-step.pmids"},
                        "depends_on": ["search-step"],
                        "purpose": "Load abstracts.",
                    },
                ],
                "clarification_needed": None,
            },
        ]
    )
    runtime = runtime_for(db_session, settings(), gateway, [search_tool, details_tool])

    async def fake_broaden(*, task_id: str, query: str) -> str:
        del task_id, query
        return "TP53"

    monkeypatch.setattr(runtime.planner, "broaden_query", fake_broaden)

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-broaden",
        user_message="Find recent TP53 papers.",
    )

    assert result.status is TaskStatus.COMPLETED
    assert search_tool.calls == 2
    assert search_tool.received_arguments[0].query == "very narrow query"
    assert search_tool.received_arguments[1].query == "TP53"


@pytest.mark.asyncio
async def test_empty_search_fails_after_single_repair_attempt(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search_tool = ScriptedTool(
        name="search_literature",
        input_model=SearchInput,
        results=[
            success(SearchResult(pmids=[], count=0), source="PubMed"),
            success(SearchResult(pmids=[], count=0), source="PubMed"),
        ],
    )
    details_tool = ScriptedTool(
        name="get_article_details",
        input_model=DetailsInput,
        results=[success({"unused": True}, source="PubMed")],
    )
    gateway = FakeGateway(
        [
            intent_payload(),
            {
                "steps": [
                    {
                        "step_id": "search-step",
                        "tool_name": "search_literature",
                        "args": {"query": "very narrow query"},
                        "depends_on": [],
                        "purpose": "Find literature.",
                    },
                    {
                        "step_id": "details-step",
                        "tool_name": "get_article_details",
                        "args": {"pmids": "$search-step.pmids"},
                        "depends_on": ["search-step"],
                        "purpose": "Load abstracts.",
                    },
                ],
                "clarification_needed": None,
            },
        ]
    )
    runtime = runtime_for(db_session, settings(), gateway, [search_tool, details_tool])

    async def fake_broaden(*, task_id: str, query: str) -> str:
        del task_id, query
        return "TP53"

    monkeypatch.setattr(runtime.planner, "broaden_query", fake_broaden)

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-broaden-fail",
        user_message="Find recent TP53 papers.",
    )

    assert result.status is TaskStatus.FAILED
    assert search_tool.calls == 2
    assert result.errors[0].code is ErrorCode.NOT_FOUND
