from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.answers import AnswerComposer, AnswerDraft
from bioinsight.domain.models import (
    EvidenceRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
)
from bioinsight.llm.schemas import LLMMessage, LLMResult, TokenUsage
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import SessionRepository, TaskRepository

RETRIEVED_AT = datetime(2026, 11, 30, 9, 45, tzinfo=UTC)


class FakeGateway:
    def __init__(self) -> None:
        self.calls = 0
        self.prompt = ""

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
        self.prompt = "\n".join(message.content for message in messages)
        draft = AnswerDraft(
            body=(
                "文献显示 TP53 可抑制肿瘤生长。[E1]\n"
                "规范转录本为 NM_000546.6，长度 2512 bp。[A1]"
            ),
            citation_keys=["E1", "A1"],
        )
        assert response_model is AnswerDraft
        return LLMResult[Any](
            content=draft,
            model="mock-model",
            usage=TokenUsage(),
            latency_ms=1.0,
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
async def test_answer_citations_come_from_persisted_evidence_and_artifact(
    db_session: Session,
    tmp_path: Path,
) -> None:
    article = LiteratureArticle(
        pmid="12345678",
        title="TP53 suppresses tumor growth",
        journal="Cancer Research",
        doi="10.1000/tp53.2026",
        abstract="TP53 activates cell-cycle arrest and apoptosis.",
        source_url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
    )
    artifact = SequenceArtifact(
        accession="NM_000546.6",
        species="human",
        length=2512,
        artifact_path=tmp_path / "NM_000546.6.fasta",
        source_url="https://example.test/NM_000546.6",
        checksum="sha256:" + "a" * 64,
        retrieved_at=RETRIEVED_AT,
    )
    task = TaskState(
        session_id="session-1",
        task_id="task-citations",
        user_intent="Summarize the TP53 results.",
        evidence=[
            EvidenceRecord(
                step_id="article-step",
                tool_name="get_article_details",
                source="PubMed",
                data=article.model_dump(mode="json"),
                retrieved_at=RETRIEVED_AT,
            )
        ],
        artifacts=[artifact],
    )
    TaskRepository(db_session).save(task)
    stored = TaskRepository(db_session).get_state("task-citations")
    assert stored is not None

    gateway = FakeGateway()
    composer = AnswerComposer(gateway)  # type: ignore[arg-type]
    answer = await composer.compose(
        task_id=stored.task_id,
        user_request="总结结果并说明序列。",
        evidence=stored.evidence,
        artifacts=stored.artifacts,
    )

    assert answer.status == "complete"
    assert gateway.calls == 1
    assert "12345678" in answer.text
    assert "10.1000/tp53.2026" in answer.text
    assert "NM_000546.6" in answer.text
    assert "2512" in answer.text
    assert RETRIEVED_AT.isoformat() in answer.text
    assert "https://pubmed.ncbi.nlm.nih.gov/12345678/" in answer.text
    assert "https://example.test/NM_000546.6" in answer.text
    assert [citation.key for citation in answer.citations] == ["E1", "A1"]
    assert "TP53 activates cell-cycle arrest and apoptosis." in gateway.prompt