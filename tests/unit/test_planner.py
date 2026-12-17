from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import BaseModel

from bioinsight.agent.intent import IntentEntities, ParsedIntent
from bioinsight.agent.planner import ExecutionPlan, Planner
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import ToolResult
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.tools.base import ToolContext
from bioinsight.tools.registry import ToolRegistry


class SearchInput(BaseModel):
    query: str


class GeneInput(BaseModel):
    gene_symbol: str
    species: str = "human"


class SequenceInput(BaseModel):
    gene_id: str
    species: str = "human"


class DetailsInput(BaseModel):
    pmids: list[str]


class DummyTool:
    def __init__(self, name: str, description: str, input_model: type[BaseModel]) -> None:
        self.name = name
        self.description = description
        self.input_model = input_model

    async def run(
        self,
        arguments: BaseModel,
        context: ToolContext,
    ) -> ToolResult[Any]:
        del arguments, context
        raise NotImplementedError


class FakeGateway:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls = 0
        self.messages: Sequence[LLMMessage] | None = None

    async def generate_json(
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        response_model: type[BaseModel],
        temperature: float = 0.0,
    ) -> LLMResult[Any]:
        del task_id, temperature
        self.calls += 1
        self.messages = messages
        content = response_model.model_validate(self.payload)
        return LLMResult[Any](
            content=content,
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


def registry() -> ToolRegistry:
    result = ToolRegistry()
    result.register(
        DummyTool(
            "search_literature",
            "Search PubMed for biomedical literature.",
            SearchInput,
        )
    )
    result.register(
        DummyTool(
            "get_article_details",
            "Fetch PubMed article titles and abstracts.",
            DetailsInput,
        )
    )
    result.register(
        DummyTool(
            "resolve_gene",
            "Resolve a gene symbol to an NCBI Gene ID.",
            GeneInput,
        )
    )
    result.register(
        DummyTool(
            "get_sequence",
            "Fetch a RefSeq transcript and store it as an artifact.",
            SequenceInput,
        )
    )
    return result


def combined_intent() -> ParsedIntent:
    return ParsedIntent(
        user_intent="combined",
        entities=IntentEntities(
            gene_symbol="TP53",
            species="human",
            literature_query="TP53 cancer immunotherapy",
            sequence_type="cdna",
        ),
        assumptions=[],
        clarification_needed=None,
    )


@pytest.mark.asyncio
async def test_planner_creates_combined_plan_with_registered_tool_fields() -> None:
    gateway = FakeGateway(
        {
            "steps": [
                {
                    "step_id": "search-literature",
                    "tool_name": "search_literature",
                    "args": {
                        "query": "TP53 cancer immunotherapy",
                        "max_results": 5,
                    },
                    "depends_on": [],
                    "purpose": "Retrieve supporting literature.",
                },
                {
                    "step_id": "resolve-gene",
                    "tool_name": "resolve_gene",
                    "args": {"gene_symbol": "TP53", "species": "human"},
                    "depends_on": [],
                    "purpose": "Resolve the canonical NCBI gene ID.",
                },
                {
                    "step_id": "fetch-sequence",
                    "tool_name": "get_sequence",
                    "args": {
                        "gene_id": "7157",
                        "species": "human",
                        "sequence_type": "cdna",
                        "format": "fasta",
                    },
                    "depends_on": ["resolve-gene"],
                    "purpose": "Retrieve the canonical RefSeq transcript.",
                },
            ]
        }
    )
    tool_registry = registry()
    planner = Planner(gateway, tool_registry)  # type: ignore[arg-type]

    plan = await planner.create_plan(task_id="task-1", intent=combined_intent())

    assert len(plan.steps) == 3
    assert plan.steps[0].tool_name == "search_literature"
    assert plan.steps[2].tool_name == "get_sequence"
    assert plan.steps[2].depends_on == ["resolve-gene"]
    assert "search-literature" not in plan.steps[2].depends_on
    assert plan.steps[0].purpose == "Retrieve supporting literature."
    for step in plan.steps:
        assert set(type(step).model_fields) >= {
            "step_id",
            "tool_name",
            "args",
            "depends_on",
            "purpose",
        }

    assert gateway.messages is not None
    prompt = "\n".join(message.content for message in gateway.messages)
    for name in tool_registry.names():
        assert name in prompt
    assert "$search_step_id.pmids" in prompt
    assert "$<search_step_id>" not in prompt


@pytest.mark.asyncio
async def test_planner_rejects_tool_outside_registry() -> None:
    gateway = FakeGateway(
        {
            "steps": [
                {
                    "step_id": "invented-step",
                    "tool_name": "invent_sequence",
                    "args": {"gene": "TP53"},
                    "depends_on": [],
                    "purpose": "Use a tool that does not exist.",
                }
            ]
        }
    )
    planner = Planner(gateway, registry())  # type: ignore[arg-type]

    with pytest.raises(BioInsightError) as exc_info:
        await planner.create_plan(task_id="task-2", intent=combined_intent())

    assert exc_info.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert exc_info.value.details["unknown_tools"] == ["invent_sequence"]


@pytest.mark.asyncio
async def test_planner_returns_clarification_without_calling_llm() -> None:
    gateway = FakeGateway({"steps": []})
    planner = Planner(gateway, registry())  # type: ignore[arg-type]
    intent = ParsedIntent(
        user_intent="sequence_retrieval",
        entities=IntentEntities(unresolved_reference="这个基因"),
        assumptions=[],
        clarification_needed="请明确你指的是哪个基因。",
    )

    plan = await planner.create_plan(task_id="task-3", intent=intent)

    assert plan.steps == []
    assert plan.clarification_needed == "请明确你指的是哪个基因。"
    assert gateway.calls == 0


def test_plan_step_requires_agent_plan_fields() -> None:
    with pytest.raises(ValueError):
        ExecutionPlan.model_validate(
            {
                "steps": [
                    {
                        "step_id": "partial",
                        "tool_name": "search_literature",
                        "args": {"query": "TP53"},
                        "depends_on": [],
                    }
                ]
            }
        )
