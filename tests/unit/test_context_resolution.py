from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from bioinsight.agent.context import ContextResolver
from bioinsight.agent.intent import IntentEntities, ParsedIntent
from bioinsight.domain.enums import TaskStatus
from bioinsight.domain.models import (
    EvidenceRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
)
from bioinsight.storage.db import init_db
from bioinsight.storage.models import TaskRecord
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
    status: TaskStatus = TaskStatus.CREATED,
    pending_slot: str | None = None,
    last_literature_query: str | None = None,
    literature_next_offset: int = 0,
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
        status=status,
        pending_slot=pending_slot,  # type: ignore[arg-type]
        last_literature_query=last_literature_query,
        literature_next_offset=literature_next_offset,
    )
    TaskRepository(db_session).save(state)
    return state


def stamp_task(db_session: Session, task_id: str, updated_at: datetime) -> None:
    """固定任务时间戳，让「最近一任务」的排序在测试里可预期。"""

    db_session.execute(
        update(TaskRecord).where(TaskRecord.task_id == task_id).values(updated_at=updated_at)
    )
    db_session.commit()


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


def test_explicit_pmid_beats_inherited_selection(db_session: Session) -> None:
    """句子里写明的 PMID 不能被上一轮 selected_pmid 的兜底覆盖。"""

    save_state(
        db_session,
        task_id="turn-done",
        pmids=["41126324", "41272918"],
        selected_pmid="41126324",
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="PMID 41272918的文献摘要是什么",
    )

    assert resolution.selected_pmid == "41272918"
    assert "pmid=41272918" in resolution.rewritten_message

    intent = ParsedIntent(
        user_intent="literature_search",
        entities=IntentEntities(literature_query="文献摘要"),
        assumptions=[],
        clarification_needed=None,
    )
    merged = ContextResolver.merge_intent(intent, resolution)

    assert merged.entities.pmid == "41272918"


def test_translation_of_unfetched_pmid_falls_through_to_fetch(db_session: Session) -> None:
    """「翻译PMID为X的摘要」且该文献没取过时，应去取详情而不是反问用户。"""

    save_state(db_session, task_id="turn-done", pmids=["41126324"], selected_pmid="41126324")

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="把PMID为42196600的文献的摘要翻译成中文。",
    )

    assert resolution.mode == "normal"
    assert resolution.selected_pmid == "42196600"
    assert resolution.clarification_needed is None


def test_translation_of_bare_pmid_falls_through_to_fetch(db_session: Session) -> None:
    """没有 PMID 前缀但只要提到文献，也应按显式 PMID 处理。"""

    save_state(db_session, task_id="turn-done", pmids=["41126324"], selected_pmid="41126324")

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="42196600 这篇文献的摘要翻译成中文。",
    )

    assert resolution.mode == "normal"
    assert resolution.selected_pmid == "42196600"


def test_gene_slot_prefers_gene_symbol_shape(db_session: Session) -> None:
    """「TP53，人类」这类回答要能取出 TP53，而不是被修饰词带走。"""

    save_state(db_session, task_id="turn-clarify", pending_slot="gene_symbol")

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="TP53，人类",
    )

    assert resolution.gene_symbol == "TP53"


def test_pmid_slot_accepts_prefixed_answer(db_session: Session) -> None:
    save_state(db_session, task_id="turn-clarify", pending_slot="pmid")

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="PMID为42196600",
    )

    assert resolution.selected_pmid == "42196600"


def test_two_digit_chinese_ordinal_resolves(db_session: Session) -> None:
    """第十一篇等价于第 11 篇。"""

    pmids = [str(42000000 + index) for index in range(12)]
    save_state(db_session, task_id="turn-done", pmids=pmids)

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="第十一篇的摘要翻译成中文",
    )

    assert resolution.selected_pmid == pmids[10]


def test_last_article_reference_resolves(db_session: Session) -> None:
    pmids = ["41126324", "41272918", "42196600"]
    save_state(db_session, task_id="turn-done", pmids=pmids)

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="最后一篇的摘要是什么",
    )

    assert resolution.selected_pmid == "42196600"


def test_empty_clarification_task_does_not_erase_session_context(db_session: Session) -> None:
    """历史脏数据：空状态的澄清任务不能把整段会话记忆冲掉。"""

    article = LiteratureArticle(
        pmid="42805448",
        title="TP53 review",
        abstract="TP53 guards the genome.",
    )
    save_state(
        db_session,
        task_id="turn-done",
        pmids=["42805448"],
        evidence=[article_record(article)],
    )
    stamp_task(db_session, "turn-done", datetime(2026, 12, 17, 4, 49, tzinfo=UTC))
    save_state(
        db_session,
        task_id="turn-empty-clarification",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
    )
    stamp_task(db_session, "turn-empty-clarification", datetime(2026, 12, 17, 4, 50, tzinfo=UTC))

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="把第一篇文献的摘要翻译成中文。",
    )

    assert resolution.mode == "reuse_evidence"
    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "turn-done"
    assert resolution.selected_article is not None
    assert resolution.selected_article.pmid == "42805448"


def test_pending_slot_survives_backfilled_anchor(db_session: Session) -> None:
    """回溯拿到旧任务的记忆时，槽位仍要来自最新那条澄清任务。"""

    save_state(db_session, task_id="turn-done", pmids=["42805448"], active_gene="TP53")
    stamp_task(db_session, "turn-done", datetime(2026, 12, 17, 4, 49, tzinfo=UTC))
    save_state(
        db_session,
        task_id="turn-empty-clarification",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
        pending_slot="gene_symbol",
    )
    stamp_task(db_session, "turn-empty-clarification", datetime(2026, 12, 17, 4, 50, tzinfo=UTC))

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="TP53",
    )

    assert resolution.gene_symbol == "TP53"
    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "turn-done"


def test_clarification_without_any_memory_still_keeps_its_slot(db_session: Session) -> None:
    """全新会话首轮就澄清时，没有记忆可回溯，但槽位必须还能用。"""

    save_state(
        db_session,
        task_id="first-clarification",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
        pending_slot="gene_symbol",
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-next",
        user_message="TP53",
    )

    assert resolution.gene_symbol == "TP53"
    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "first-clarification"


def test_running_tasks_are_never_used_as_the_follow_up_anchor(db_session: Session) -> None:
    """TaskManager 会先写一条空状态并标为 running，它不能成为追问的「上一轮」。"""

    save_state(db_session, task_id="turn-done", pmids=["42805448"], active_gene="TP53")
    stamp_task(db_session, "turn-done", datetime(2026, 12, 17, 3, 50, tzinfo=UTC))
    save_state(db_session, task_id="turn-stuck", status=TaskStatus.RUNNING)
    stamp_task(db_session, "turn-stuck", datetime(2026, 12, 17, 4, 40, tzinfo=UTC))
    save_state(db_session, task_id="turn-self", status=TaskStatus.RUNNING)
    stamp_task(db_session, "turn-self", datetime(2026, 12, 17, 4, 49, tzinfo=UTC))

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="turn-self",
        user_message="把第一篇文献的摘要翻译成中文。",
    )

    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "turn-done"
    assert resolution.selected_pmid == "42805448"


def test_failed_turn_is_skipped_for_follow_up_context(db_session: Session) -> None:
    save_state(db_session, task_id="task-good", pmids=["42805448"], active_gene="TP53")
    stamp_task(db_session, "task-good", datetime(2026, 12, 10, tzinfo=UTC))
    save_state(
        db_session,
        task_id="task-failed",
        status=TaskStatus.FAILED,
        active_gene="BRCA1",
    )
    stamp_task(db_session, "task-failed", datetime(2026, 12, 11, tzinfo=UTC))

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message="刚才那篇的结论再讲一遍。",
    )

    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "task-good"
    assert resolution.selected_pmid == "42805448"


def test_retry_message_can_reuse_failed_turn(db_session: Session) -> None:
    save_state(db_session, task_id="task-good", active_gene="TP53")
    stamp_task(db_session, "task-good", datetime(2026, 12, 10, tzinfo=UTC))
    save_state(
        db_session,
        task_id="task-failed",
        status=TaskStatus.FAILED,
        active_gene="BRCA1",
    )
    stamp_task(db_session, "task-failed", datetime(2026, 12, 11, tzinfo=UTC))

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-next",
        user_message="刚才失败了，再试一次。",
    )

    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "task-failed"


def test_pending_gene_slot_is_filled_by_short_answer(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-clarify",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
        pending_slot="gene_symbol",
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-answer",
        user_message="TP53",
    )

    assert resolution.mode == "normal"
    assert resolution.gene_symbol == "TP53"
    assert resolution.selected_pmid is None
    assert "gene_symbol=TP53" in resolution.rewritten_message
    assert resolution.previous_state is not None
    assert resolution.previous_state.task_id == "task-clarify"


def test_pending_pmid_slot_accepts_bare_pmid(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-clarify",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
        pending_slot="pmid",
        pmids=["42805448", "42805449"],
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-answer",
        user_message="42805449",
    )

    assert resolution.selected_pmid == "42805449"
    assert resolution.gene_symbol is None
    assert "pmid=42805449" in resolution.rewritten_message


def test_pending_slot_falls_through_when_answer_has_no_value(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-clarify",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
        pending_slot="gene_symbol",
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-answer",
        user_message="算了，先换个话题。",
    )

    assert resolution.mode == "normal"
    assert resolution.gene_symbol is None
    assert resolution.clarification_slot is None


def test_gene_clarification_records_pending_slot(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-clarify",
        status=TaskStatus.WAITING_FOR_CLARIFICATION,
        pending_slot="gene_symbol",
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-answer",
        user_message="换成小鼠再看一下。",
    )

    assert resolution.mode == "clarification"
    assert resolution.clarification_slot == "gene_symbol"


def test_more_results_continues_saved_literature_search(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-search",
        last_literature_query="TP53[Title/Abstract]",
        literature_next_offset=5,
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-more",
        user_message="再来 10 篇",
    )

    assert resolution.mode == "more_literature"
    assert resolution.literature_query == "TP53[Title/Abstract]"
    assert resolution.literature_offset == 5
    assert resolution.literature_limit == 10


def test_more_results_without_saved_query_asks_for_topic(db_session: Session) -> None:
    save_state(db_session, task_id="task-empty")

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-more",
        user_message="还有更多吗",
    )

    assert resolution.mode == "clarification"
    assert "没有可继续的文献检索" in (resolution.clarification_needed or "")


def test_retry_wording_is_not_treated_as_pagination(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-search",
        last_literature_query="TP53[Title/Abstract]",
        literature_next_offset=5,
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-retry",
        user_message="再来一次",
    )

    assert resolution.mode != "more_literature"


def test_new_topic_does_not_inherit_previous_pmid(db_session: Session) -> None:
    """换话题时必须重新检索，不能把上一轮选中的 PMID 带进来。"""

    save_state(
        db_session,
        task_id="task-translated",
        pmids=["43135302"],
        selected_pmid="43135302",
        evidence=[
            EvidenceRecord(
                step_id="details",
                tool_name="get_article_details",
                source="PubMed",
                data=[{"pmid": "43135302", "title": "Previous article"}],
            )
        ],
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-new-topic",
        user_message="胆管癌手术治疗进展",
    )

    assert resolution.selected_pmid is None


def test_translation_without_reference_uses_current_article(db_session: Session) -> None:
    save_state(
        db_session,
        task_id="task-current",
        pmids=["43135302"],
        selected_pmid="43135302",
    )

    resolution = resolver(db_session).resolve(
        session_id="session-1",
        task_id="task-translate",
        user_message="把摘要翻译成中文",
    )

    assert resolution.selected_pmid == "43135302"