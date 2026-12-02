from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from bioinsight.agent.answers import AnswerComposer, AnswerDraft
from bioinsight.agent.state import RuntimeIssue
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import EvidenceRecord, LiteratureArticle, SequenceArtifact
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage

RETRIEVED_AT = datetime(2026, 11, 30, 8, 30, tzinfo=UTC)


class FakeGateway:
    def __init__(self, body: str, citation_keys: list[str] | None = None) -> None:
        self.body = body
        self.citation_keys = citation_keys or []
        self.calls = 0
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
        del task_id, temperature
        self.calls += 1
        self.messages = messages
        self.response_model = response_model
        draft = AnswerDraft(body=self.body, citation_keys=self.citation_keys)
        return LLMResult[Any](
            content=draft,
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
        )


class FailingGateway:
    async def generate_json(self, **kwargs: Any) -> LLMResult[Any]:
        del kwargs
        raise AssertionError("LLM must not be called")


def article_record(
    *,
    pmid: str = "12345678",
    doi: str | None = "10.1000/tp53.2026",
    abstract: str | None = "TP53 activates cell-cycle arrest and apoptosis.",
) -> EvidenceRecord:
    article = LiteratureArticle(
        pmid=pmid,
        title="TP53 suppresses tumor growth",
        journal="Cancer Research",
        doi=doi,
        abstract=abstract,
        source_url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
    )
    return EvidenceRecord(
        step_id="article-step",
        tool_name="get_article_details",
        source="PubMed",
        data=article.model_dump(mode="json"),
        retrieved_at=RETRIEVED_AT,
    )


@pytest.mark.asyncio
async def test_compose_literature_summary_with_real_citations() -> None:
    gateway = FakeGateway(
        "TP53 通过细胞周期阻滞和凋亡抑制肿瘤生长。[E1]",
        ["E1"],
    )
    composer = AnswerComposer(gateway)  # type: ignore[arg-type]

    answer = await composer.compose(
        task_id="task-1",
        user_request="总结 TP53 文献。",
        evidence=[article_record()],
        artifacts=[],
    )

    assert answer.status == "complete"
    assert "TP53 通过细胞周期阻滞" in answer.text
    assert "PMID 12345678" in answer.text
    assert "10.1000/tp53.2026" in answer.text
    assert RETRIEVED_AT.isoformat() in answer.text
    assert answer.citations[0].identifier == "12345678"
    assert gateway.response_model is AnswerDraft


@pytest.mark.asyncio
async def test_compose_abstract_translation_uses_saved_abstract_only() -> None:
    gateway = FakeGateway("TP53 激活细胞周期阻滞和凋亡。[E1]", ["E1"])
    composer = AnswerComposer(gateway)  # type: ignore[arg-type]

    answer = await composer.compose(
        task_id="task-translate",
        user_request="把第一篇文献的摘要翻译成中文。",
        evidence=[article_record()],
        artifacts=[],
    )

    assert answer.status == "complete"
    assert "TP53 激活细胞周期阻滞和凋亡" in answer.text
    assert "PMID 12345678" in answer.text
    assert gateway.messages is not None
    prompt = "\n".join(message.content for message in gateway.messages)
    assert "TP53 activates cell-cycle arrest and apoptosis." in prompt


@pytest.mark.asyncio
async def test_compose_sequence_explanation_with_artifact_metadata(tmp_path: Path) -> None:
    artifact = SequenceArtifact(
        accession="NM_000546.6",
        species="human",
        length=2512,
        artifact_path=tmp_path / "NM_000546.6.fasta",
        source_url="https://example.test/NM_000546.6",
        checksum="sha256:" + "a" * 64,
        retrieved_at=RETRIEVED_AT,
    )
    gateway = FakeGateway(
        "这是 TP53 的规范 cDNA 转录本，共 2512 bp。[A1]",
        ["A1"],
    )
    composer = AnswerComposer(gateway)  # type: ignore[arg-type]

    answer = await composer.compose(
        task_id="task-sequence",
        user_request="说明上一轮的序列。",
        evidence=[],
        artifacts=[artifact],
    )

    assert answer.status == "complete"
    assert "NM_000546.6" in answer.text
    assert "2512" in answer.text
    assert "https://example.test/NM_000546.6" in answer.text
    assert RETRIEVED_AT.isoformat() in answer.text
    assert answer.citations[0].kind == "artifact"


@pytest.mark.asyncio
async def test_compose_without_evidence_or_artifacts_is_explicit() -> None:
    composer = AnswerComposer(FailingGateway())  # type: ignore[arg-type]

    answer = await composer.compose(
        task_id="task-empty",
        user_request="总结结果。",
        evidence=[],
        artifacts=[],
    )

    assert answer.status == "no_evidence"
    assert "没有可用证据" in answer.text
    assert answer.citations == []


@pytest.mark.asyncio
async def test_missing_abstract_is_reported_in_partial_answer() -> None:
    gateway = FakeGateway("该文献未提供摘要。[E1]", ["E1"])
    composer = AnswerComposer(gateway)  # type: ignore[arg-type]

    answer = await composer.compose(
        task_id="task-no-abstract",
        user_request="总结这篇文献。",
        evidence=[article_record(abstract=None)],
        artifacts=[],
    )

    assert answer.status == "partial"
    assert "摘要不可用" in answer.text
    assert "PMID 12345678" in answer.text


@pytest.mark.asyncio
async def test_tool_failure_is_not_wrapped_as_success() -> None:
    composer = AnswerComposer(FailingGateway())  # type: ignore[arg-type]

    answer = await composer.compose(
        task_id="task-failed",
        user_request="获取序列。",
        evidence=[],
        artifacts=[],
        errors=[
            RuntimeIssue(
                code=ErrorCode.TIMEOUT,
                message="NCBI sequence request timed out",
                retryable=True,
            )
        ],
    )

    assert answer.status == "failed"
    assert "TIMEOUT" in answer.text
    assert "NCBI sequence request timed out" in answer.text


@pytest.mark.asyncio
async def test_model_cannot_invent_pmid() -> None:
    gateway = FakeGateway("依据 PMID 99999999 可以得出结论。[E1]", ["E1"])
    composer = AnswerComposer(gateway)  # type: ignore[arg-type]

    with pytest.raises(BioInsightError) as exc_info:
        await composer.compose(
            task_id="task-invented-id",
            user_request="总结文献。",
            evidence=[article_record()],
            artifacts=[],
        )

    assert exc_info.value.code is ErrorCode.INVALID_MODEL_OUTPUT