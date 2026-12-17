from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import BaseModel

from bioinsight.agent.intent import IntentParser, ParsedIntent
from bioinsight.domain.enums import SequenceType
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage


class FakeGateway:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.task_id: str | None = None
        self.messages: Sequence[LLMMessage] | None = None
        self.response_model: type[BaseModel] | None = None

    async def generate_json(
        self,
        *,
        task_id: str,
        messages: Sequence[LLMMessage],
        response_model: type[BaseModel],
        temperature: float = 0.0,
    ) -> LLMResult[Any]:
        del temperature
        self.task_id = task_id
        self.messages = messages
        self.response_model = response_model
        content = response_model.model_validate(self.payload)
        return LLMResult[Any](
            content=content,
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


def payload(
    *,
    user_intent: str,
    entities: dict[str, Any],
    assumptions: list[str] | None = None,
    clarification_needed: str | None = None,
) -> dict[str, Any]:
    return {
        "user_intent": user_intent,
        "entities": entities,
        "assumptions": assumptions or [],
        "clarification_needed": clarification_needed,
    }


@pytest.mark.asyncio
async def test_parse_literature_search_intent() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="literature_search",
            entities={
                "gene_symbol": "TP53",
                "species": "human",
                "literature_query": "TP53 cancer immunotherapy",
            },
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-1",
        user_message="Find recent literature on TP53 cancer immunotherapy in humans.",
    )

    assert intent.user_intent == "literature_search"
    assert intent.entities.gene_symbol == "TP53"
    assert intent.entities.species == "human"
    assert intent.entities.literature_query == "TP53 cancer immunotherapy"
    assert intent.clarification_needed is None
    assert gateway.task_id == "task-1"
    assert gateway.response_model is ParsedIntent
    assert gateway.messages is not None
    assert gateway.messages[0].role == "system"
    assert "TP53 cancer immunotherapy" in gateway.messages[-1].content


@pytest.mark.asyncio
async def test_parse_sequence_retrieval_intent_with_explicit_species() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="sequence_retrieval",
            entities={
                "gene_symbol": "Trp53",
                "species": "mouse",
                "sequence_type": "cdna",
            },
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-2",
        user_message="Get the mouse Trp53 cDNA sequence.",
    )

    assert intent.user_intent == "sequence_retrieval"
    assert intent.entities.gene_symbol == "Trp53"
    assert intent.entities.species == "mouse"
    assert intent.entities.sequence_type == "cdna"
    assert intent.assumptions == []


@pytest.mark.asyncio
async def test_missing_species_uses_human_default_and_records_assumption() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="sequence_retrieval",
            entities={
                "gene_symbol": "TP53",
                "species": None,
                "sequence_type": "cdna",
            },
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-3",
        user_message="Fetch the TP53 cDNA sequence.",
    )

    assert intent.entities.species == "human"
    assert "未指定物种，默认使用 human" in intent.assumptions
    assert intent.clarification_needed is None


@pytest.mark.asyncio
async def test_standard_transcript_request_does_not_require_clarification() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="combined",
            entities={
                "gene_symbol": "TP53",
                "species": "human",
                "literature_query": "TP53 latest literature",
                "sequence_type": None,
            },
            clarification_needed="请确认标准转录本是否指 TP53 的 cDNA 序列。",
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-standard-transcript",
        user_message="查询人类 TP53 最新文献，并获取标准转录本序列。",
    )

    assert intent.entities.sequence_type == "cdna"
    assert intent.clarification_needed is None
    assert "标准转录本按 cdna 处理" in intent.assumptions


@pytest.mark.asyncio
async def test_vague_gene_reference_requires_clarification() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="sequence_retrieval",
            entities={
                "species": "human",
                "sequence_type": "cdna",
                "unresolved_reference": "这个基因",
            },
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-4",
        user_message="Fetch the cDNA sequence for this gene.",
    )

    assert intent.entities.gene_symbol is None
    assert intent.entities.unresolved_reference == "这个基因"
    assert intent.clarification_needed is not None
    assert "哪个基因" in intent.clarification_needed


@pytest.mark.asyncio
async def test_explicit_pmid_is_extracted_even_when_model_omits_it() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="literature_search",
            entities={"literature_query": "PMID 41272918的文献摘要是什么"},
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-pmid",
        user_message="PMID 41272918的文献摘要是什么",
    )

    assert intent.entities.pmid == "41272918"


@pytest.mark.asyncio
async def test_explicit_pmid_supports_full_width_colon() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="literature_search",
            entities={"literature_query": "这篇文献的摘要"},
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-pmid-cjk",
        user_message="PMID：41272918 的文献摘要是什么",
    )

    assert intent.entities.pmid == "41272918"


@pytest.mark.asyncio
async def test_genomic_wording_overrides_model_sequence_type() -> None:
    """原文明确写了"基因组"，即使模型给了 cdna 也要纠正。"""

    gateway = FakeGateway(
        payload(
            user_intent="sequence_retrieval",
            entities={
                "gene_symbol": "TP53",
                "species": "human",
                "sequence_type": "cdna",
            },
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-genomic",
        user_message="获取人类 TP53 的基因组序列",
    )

    assert intent.entities.sequence_type is SequenceType.GENOMIC


@pytest.mark.asyncio
async def test_protein_wording_fills_missing_sequence_type() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="sequence_retrieval",
            entities={"gene_symbol": "TP53", "species": "human"},
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-protein",
        user_message="给我 TP53 的氨基酸序列",
    )

    assert intent.entities.sequence_type is SequenceType.PROTEIN


@pytest.mark.asyncio
async def test_explicit_pmid_supports_chinese_connector() -> None:
    """「PMID为X」「PMID是X」与「PMID X」等价。"""

    gateway = FakeGateway(
        payload(
            user_intent="literature_search",
            entities={"literature_query": "翻译摘要"},
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-pmid-connector",
        user_message="把PMID为42196600的文献的摘要翻译成中文。",
    )

    assert intent.entities.pmid == "42196600"


@pytest.mark.asyncio
async def test_model_provided_pmid_is_kept() -> None:
    gateway = FakeGateway(
        payload(
            user_intent="literature_search",
            entities={"pmid": "11111111"},
        )
    )
    parser = IntentParser(gateway)  # type: ignore[arg-type]

    intent = await parser.parse(
        task_id="task-pmid-keep",
        user_message="PMID 41272918的文献摘要是什么",
    )

    assert intent.entities.pmid == "11111111"