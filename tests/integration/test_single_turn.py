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
from bioinsight.domain.models import GeneRecord, ToolResult
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import (
    SessionRepository,
    TaskRepository,
    ToolCallRepository,
)
from bioinsight.tools.base import ToolContext
from bioinsight.tools.registry import ToolRegistry


class GeneInput(BaseModel):
    gene_symbol: str
    species: str = "human"


class FakeGateway:
    def __init__(self) -> None:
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
        if self.calls == 1:
            payload = {
                "user_intent": "sequence_retrieval",
                "entities": {
                    "gene_symbol": "TP53",
                    "species": "human",
                    "sequence_type": "cdna",
                },
                "assumptions": [],
                "clarification_needed": None,
            }
        else:
            payload = {
                "steps": [
                    {
                        "step_id": "resolve-tp53",
                        "tool_name": "resolve_gene",
                        "args": {"gene_symbol": "TP53", "species": "human"},
                        "depends_on": [],
                        "purpose": "Resolve the canonical TP53 gene.",
                    }
                ]
            }
        return LLMResult[Any](
            content=response_model.model_validate(payload),
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


class FakeGeneTool:
    name = "resolve_gene"
    description = "Resolve a gene symbol for the integration test."
    input_model = GeneInput

    async def run(
        self,
        arguments: GeneInput,
        context: ToolContext,
    ) -> ToolResult[GeneRecord]:
        del context
        return ToolResult[GeneRecord](
            ok=True,
            data=GeneRecord(
                gene_id="7157",
                official_symbol=arguments.gene_symbol,
                species=arguments.species,
                source_url="https://example.test/gene/7157",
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


@pytest.mark.asyncio
async def test_single_turn_runs_through_real_parser_planner_executor_and_repository(
    db_session: Session,
) -> None:
    configured = Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="secret-api-key",
        ncbi_email="developer@example.com",
        agent_max_steps=4,
        tool_max_retries=0,
    )
    registry = ToolRegistry()
    registry.register(FakeGeneTool())
    runtime = AgentRuntime(
        configured,
        gateway=FakeGateway(),  # type: ignore[arg-type]
        registry=registry,
        task_repository=TaskRepository(db_session),
        tool_call_repository=ToolCallRepository(db_session),
        retry_backoff_seconds=0,
    )

    result = await runtime.run_turn(
        session_id="session-1",
        task_id="task-integration",
        user_message="Resolve TP53 in humans.",
        trace_id="trace-integration",
    )

    assert result.status is TaskStatus.COMPLETED
    assert len(result.evidence) == 1
    assert result.evidence[0].tool_name == "resolve_gene"
    assert result.evidence[0].data == GeneRecord(
        gene_id="7157",
        official_symbol="TP53",
        species="human",
        source_url="https://example.test/gene/7157",
    )

    state = TaskRepository(db_session).get_state("task-integration")
    assert state is not None
    assert state.status is TaskStatus.COMPLETED
    assert state.active_gene == "TP53"
    assert state.step_count == 1
    calls = ToolCallRepository(db_session).list_for_task("task-integration")
    assert len(calls) == 1
    assert calls[0].trace_id == "trace-integration"
    assert calls[0].tool_name == "resolve_gene"
    assert calls[0].status == "success"