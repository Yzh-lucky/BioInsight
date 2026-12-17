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
FIXED_NOW = datetime(2026, 12, 1, tzinfo=UTC)


def build_composer(
    gateway: Any,
    *,
    now: datetime = FIXED_NOW,
    **kwargs: Any,
) -> AnswerComposer:
    """固定时钟，避免证据时效判定随真实时间漂移。"""

    return AnswerComposer(
        gateway,
        clock=lambda: now,
        **kwargs,
    )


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
    composer = build_composer(gateway)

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
    composer = build_composer(gateway)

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
    composer = build_composer(gateway)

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
    composer = build_composer(FailingGateway())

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
    composer = build_composer(gateway)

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
    composer = build_composer(FailingGateway())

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
    assert "上游请求超时" in answer.text


@pytest.mark.asyncio
async def test_insufficient_balance_uses_actionable_wording() -> None:
    composer = build_composer(FailingGateway())

    answer = await composer.compose(
        task_id="task-balance",
        user_request="查一下 TP53 最新文献。",
        evidence=[],
        artifacts=[],
        errors=[
            RuntimeIssue(
                code=ErrorCode.LLM_INSUFFICIENT_BALANCE,
                message="模型账户余额不足，请充值或更换 API Key 后重试",
            )
        ],
    )

    assert answer.status == "failed"
    assert "余额不足" in answer.text
    assert "LLM_INSUFFICIENT_BALANCE" in answer.text


@pytest.mark.asyncio
async def test_model_cannot_invent_pmid() -> None:
    gateway = FakeGateway("依据 PMID 99999999 可以得出结论。[E1]", ["E1"])
    composer = build_composer(gateway)

    with pytest.raises(BioInsightError) as exc_info:
        await composer.compose(
            task_id="task-invented-id",
            user_request="总结文献。",
            evidence=[article_record()],
            artifacts=[],
        )

    assert exc_info.value.code is ErrorCode.INVALID_MODEL_OUTPUT


@pytest.mark.asyncio
async def test_full_width_punctuation_around_doi_is_not_flagged() -> None:
    """中文标点紧贴 DOI 时不能被当成编造标识符。"""

    gateway = FakeGateway(
        "该文献发表于 Cancer Research（DOI 10.1000/tp53.2026）。[E1]",
        ["E1"],
    )
    composer = build_composer(gateway)

    answer = await composer.compose(
        task_id="task-cjk-punctuation",
        user_request="PMID为12345678的文献是什么",
        evidence=[article_record()],
        artifacts=[],
    )

    assert answer.status == "complete"
    assert "10.1000/tp53.2026" in answer.text


@pytest.mark.asyncio
async def test_full_width_colon_pmid_is_recognised() -> None:
    gateway = FakeGateway("PMID：12345678 报道了 TP53 的抑癌作用。[E1]", ["E1"])
    composer = build_composer(gateway)

    answer = await composer.compose(
        task_id="task-cjk-pmid",
        user_request="这篇文献讲什么",
        evidence=[article_record()],
        artifacts=[],
    )

    assert answer.status == "complete"


@pytest.mark.asyncio
async def test_invented_doi_is_named_in_the_error_message() -> None:
    gateway = FakeGateway("参考 DOI 10.9999/fake.2026。[E1]", ["E1"])
    composer = build_composer(gateway)

    with pytest.raises(BioInsightError) as exc_info:
        await composer.compose(
            task_id="task-fake-doi",
            user_request="这篇文献讲什么",
            evidence=[article_record()],
            artifacts=[],
        )

    assert exc_info.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert "10.9999/fake.2026" in exc_info.value.message


@pytest.mark.asyncio
async def test_stale_evidence_is_flagged_as_a_limitation() -> None:
    gateway = FakeGateway("TP53 抑制肿瘤生长。[E1]", ["E1"])
    composer = build_composer(
        gateway,
        now=datetime(2027, 2, 15, tzinfo=UTC),
        evidence_max_age_days=30,
    )

    answer = await composer.compose(
        task_id="task-stale",
        user_request="继续用上次的文献回答。",
        evidence=[article_record()],
        artifacts=[],
    )

    assert answer.status == "partial"
    assert any("检索结果已超过 30 天" in note for note in answer.notes)
    assert "限制说明" in answer.text


@pytest.mark.asyncio
async def test_fresh_evidence_has_no_staleness_note() -> None:
    gateway = FakeGateway("TP53 抑制肿瘤生长。[E1]", ["E1"])
    composer = build_composer(gateway, evidence_max_age_days=30)

    answer = await composer.compose(
        task_id="task-fresh",
        user_request="总结文献。",
        evidence=[article_record()],
        artifacts=[],
    )

    assert answer.status == "complete"
    assert answer.notes == []