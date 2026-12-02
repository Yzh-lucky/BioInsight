from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.context import ContextResolver
from bioinsight.agent.intent import IntentEntities, ParsedIntent
from bioinsight.domain.models import (
    EvidenceRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
)
from bioinsight.storage.db import init_db
from bioinsight.storage.repositories import SessionRepository, TaskRepository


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


def save_state(
    db_session: Session,
    *,
    task_id: str = "task-1",
    pmids: list[str] | None = None,
    selected_pmid: str | None = None,
    active_gene: str | None = None,
    species: str = "human",
    artifacts: list[SequenceArtifact] | None = None,
    evidence: list[EvidenceRecord] | None = None,
) -> TaskState:
    state = TaskState(
        session_id="session-1",
        task_id=task_id,
        user_intent="Previous turn",
        pmids=pmids or [],
        selected_pmid=selected_pmid,
        active_gene=active_gene,
        species=species,
        artifacts=artifacts or [],
        evidence=evidence or [],
    )
    TaskRepository(db_session).save(state)
    return state


def article_record(article: LiteratureArticle) -> EvidenceRecord:
    return EvidenceRecord(
        step_id="details-step",
        tool_name="get_article_details",
        source="PubMed",
        data=article.model_dump(mode="json"),
        retrieved_at=datetime(2026, 11, 30, tzinfo=UTC),
    )


def resolver(db_session: Session) -> ContextResolver:
    return ContextResolver(
        TaskRepository(db_session),
        SessionRepository(db_session),
    )


def test_vague_article_reference_prefers_selected_pmid(db_session: Session) -> None:
    first = LiteratureArticle(pmid="111", title="First paper", abstract="Alpha")
    second = LiteratureArticle(pmid="222", title="Second paper", abstract="Beta")
    save_state(
        db_session,
        pmids=["111", "222"],
        selected_pmid="222",
        evidence=[article_record(first), article_record(second)],
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-2",
        user_message="把刚才那篇文献的摘要翻译成中文。",
    )

    assert resolution.mode == "reuse_evidence"
    assert resolution.selected_pmid == "222"
    assert resolution.selected_article is not None
    assert resolution.selected_article.pmid == "222"
    assert resolution.selected_article.abstract == "Beta"


@pytest.mark.parametrize(
    ("message", "expected_pmid"),
    [
        ("翻译第一篇文献的摘要。", "111"),
        ("翻译第二篇文献的摘要。", "222"),
    ],
)
def test_ordinal_article_reference_selects_pmid_by_position(
    db_session: Session,
    message: str,
    expected_pmid: str,
) -> None:
    save_state(db_session, pmids=["111", "222"])

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message=message,
    )

    assert resolution.selected_pmid == expected_pmid


def test_vague_article_reference_with_multiple_candidates_requires_clarification(
    db_session: Session,
) -> None:
    save_state(db_session, pmids=["111", "222"], selected_pmid=None)

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message="刚才那篇讲了什么？",
    )

    assert resolution.mode == "clarification"
    assert resolution.clarification_needed is not None
    assert "哪一篇" in resolution.clarification_needed


def test_previous_sequence_reference_reuses_stored_artifact(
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
    save_state(db_session, artifacts=[artifact])

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message="上一轮的序列是什么？",
    )

    assert resolution.mode == "reuse_evidence"
    assert resolution.selected_sequence == artifact


def test_species_switch_preserves_previous_gene_symbol(db_session: Session) -> None:
    save_state(db_session, active_gene="TP53", species="human")

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message="换成小鼠的同源基因再查一下。",
    )

    assert resolution.mode == "normal"
    assert resolution.gene_symbol == "TP53"
    assert resolution.species == "mouse"
    assert "TP53" in resolution.rewritten_message
    assert "mouse" in resolution.rewritten_message
def test_species_switch_merges_as_sequence_retrieval(db_session: Session) -> None:
    save_state(db_session, active_gene="TP53", species="human")
    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message="换成小鼠的同源基因再查一下。",
    )
    intent = ParsedIntent(
        user_intent="literature_search",
        entities=IntentEntities(species="mouse", literature_query="TP53 mouse"),
        assumptions=[],
        clarification_needed=None,
    )

    merged = ContextResolver.merge_intent(intent, resolution)

    assert merged.user_intent == "sequence_retrieval"
    assert merged.entities.gene_symbol == "TP53"
    assert merged.entities.species == "mouse"