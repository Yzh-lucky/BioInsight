from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.runtime import AgentRuntime
from bioinsight.config import Settings
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import GeneRecord, LiteratureArticle, ToolResult
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import (
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
)
from bioinsight.tools.base import ToolContext
from bioinsight.tools.registry import ToolRegistry


class ArticlesInput(BaseModel):
    pmids: list[str]


class GeneInput(BaseModel):
    gene_symbol: str
    species: str = "human"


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
        return LLMResult[Any](
            content=response_model.model_validate(self.payloads.pop(0)),
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


class ArticleTool:
    name = "get_article_details"
    description = "Return one saved PubMed article for a multi-turn test."
    input_model = ArticlesInput

    def __init__(self) -> None:
        self.calls = 0
        self.returned_pmids: list[str] = []

    async def run(
        self,
        arguments: ArticlesInput,
        context: ToolContext,
    ) -> ToolResult[list[LiteratureArticle]]:
        del context
        self.calls += 1
        self.returned_pmids.append(arguments.pmids[0])
        article = LiteratureArticle(
            pmid=arguments.pmids[0],
            title="TP53 suppresses tumor growth",
            journal="Cancer Research",
            doi="10.1000/example",
            abstract="TP53 activates cell-cycle arrest and apoptosis.",
            source_url=f"https://pubmed.ncbi.nlm.nih.gov/{arguments.pmids[0]}/",
        )
        return ToolResult[list[LiteratureArticle]](
            ok=True,
            data=[article],
            source="PubMed",
        )


class GeneTool:
    name = "resolve_gene"
    description = "Resolve a gene symbol for a multi-turn test."
    input_model = GeneInput

    def __init__(self) -> None:
        self.calls: list[GeneInput] = []

    async def run(
        self,
        arguments: GeneInput,
        context: ToolContext,
    ) -> ToolResult[GeneRecord]:
        del context
        self.calls.append(arguments)
        gene_id = "7157" if arguments.species == "human" else "22059"
        return ToolResult[GeneRecord](
            ok=True,
            data=GeneRecord(
                gene_id=gene_id,
                official_symbol=arguments.gene_symbol,
                species=arguments.species,
                source_url=f"https://example.test/gene/{gene_id}",
            ),
            source="NCBI",
        )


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


def configured_settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="secret-api-key",
        ncbi_email="developer@example.com",
        agent_max_steps=4,
        tool_max_retries=0,
    )


def build_runtime(
    db_session: Session,
    gateway: FakeGateway,
    tools: list[Any],
) -> AgentRuntime:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return AgentRuntime(
        configured_settings(),
        gateway=gateway,  # type: ignore[arg-type]
        registry=registry,
        task_repository=TaskRepository(db_session),
        tool_call_repository=ToolCallRepository(db_session),
        session_repository=SessionRepository(db_session),
        retry_backoff_seconds=0,
    )


@pytest.mark.asyncio
async def test_translation_follow_up_reuses_saved_abstract_without_tools(
    db_session: Session,
) -> None:
    gateway = FakeGateway(
        [
            {
                "user_intent": "literature_search",
                "entities": {
                    "gene_symbol": "TP53",
                    "species": "human",
                    "literature_query": "TP53 cancer",
                },
                "assumptions": [],
                "clarification_needed": None,
            },
            {
                "steps": [
                    {
                        "step_id": "details-step",
                        "tool_name": "get_article_details",
                        "args": {"pmids": ["12345678"]},
                        "depends_on": [],
                        "purpose": "Load the selected article.",
                    }
                ]
            },
        ]
    )
    article_tool = ArticleTool()
    runtime = build_runtime(db_session, gateway, [article_tool])

    first = await runtime.run_turn(
        session_id="session-1",
        task_id="task-details",
        user_message="Find the TP53 paper.",
        trace_id="trace-details",
    )
    second = await runtime.run_turn(
        session_id="session-1",
        task_id="task-translate",
        user_message="把刚才那篇文献的摘要翻译成中文。",
        trace_id="trace-translate",
    )

    assert first.status is TaskStatus.COMPLETED
    assert second.status is TaskStatus.COMPLETED
    assert gateway.calls == 2
    assert article_tool.calls == 1
    assert len(second.evidence) == 1
    article = second.evidence[0].data
    assert isinstance(article, LiteratureArticle)
    assert article.pmid == "12345678"
    assert article.pmid in article_tool.returned_pmids
    assert article.abstract == "TP53 activates cell-cycle arrest and apoptosis."
    second_state = TaskRepository(db_session).get_state("task-translate")
    assert second_state is not None
    assert second_state.selected_pmid == "12345678"
    assert set(second_state.pmids) <= set(article_tool.returned_pmids)
    assert len(second_state.evidence) == 1
    messages = SessionRepository(db_session).list_messages("session-1")
    assert [message.content for message in messages] == [
        "Find the TP53 paper.",
        "把刚才那篇文献的摘要翻译成中文。",
    ]


@pytest.mark.asyncio
async def test_species_switch_reuses_gene_and_re_resolves_it(db_session: Session) -> None:
    gateway = FakeGateway(
        [
            {
                "user_intent": "sequence_retrieval",
                "entities": {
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
                        "step_id": "resolve-human",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "human"},
                        "depends_on": [],
                        "purpose": "Resolve human TP53.",
                    }
                ]
            },
            {
                "user_intent": "sequence_retrieval",
                "entities": {
                    "gene_symbol": None,
                    "species": "mouse",
                    "sequence_type": "cdna",
                },
                "assumptions": [],
                "clarification_needed": None,
            },
            {
                "steps": [
                    {
                        "step_id": "resolve-mouse",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "mouse"},
                        "depends_on": [],
                        "purpose": "Resolve the mouse homolog.",
                    }
                ]
            },
        ]
    )
    gene_tool = GeneTool()
    runtime = build_runtime(db_session, gateway, [gene_tool])

    first = await runtime.run_turn(
        session_id="session-1",
        task_id="task-human",
        user_message="Resolve human TP53.",
        trace_id="trace-human",
    )
    second = await runtime.run_turn(
        session_id="session-1",
        task_id="task-mouse",
        user_message="换成小鼠的同源基因再查一下。",
        trace_id="trace-mouse",
    )

    assert first.status is TaskStatus.COMPLETED
    assert second.status is TaskStatus.COMPLETED
    assert gateway.calls == 4
    assert [call.species for call in gene_tool.calls] == ["human", "mouse"]
    assert [call.gene_symbol for call in gene_tool.calls] == ["TP53", "TP53"]
    mouse_state = TaskRepository(db_session).get_state("task-mouse")
    assert mouse_state is not None
    assert mouse_state.active_gene == "TP53"
    assert mouse_state.species == "mouse"
    assert mouse_state.step_count == 1
    calls = ToolCallRepository(db_session).list_for_task("task-mouse")
    assert len(calls) == 1
    assert calls[0].tool_input == {"gene_symbol": "TP53", "species": "mouse"}