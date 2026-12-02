import re
from typing import Any, Literal

from pydantic import Field

from bioinsight.agent.intent import ParsedIntent, UserIntent
from bioinsight.domain.models import (
    DomainModel,
    EvidenceRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
)
from bioinsight.storage.repositories import SessionRepository, TaskRepository

_ORDINAL_WORDS = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "七": 6,
    "八": 7,
    "九": 8,
    "十": 9,
}
_ORDINAL_PATTERN = re.compile(r"第\s*([一二三四五六七八九十]|\d+)\s*(?:篇|条|个)")
_TRANSLATION_PATTERN = re.compile(
    r"(?:翻译|translate).{0,30}(?:摘要|abstract)|"
    r"(?:摘要|abstract).{0,30}(?:翻译|translate)",
    re.IGNORECASE,
)
_VAGUE_ARTICLE_PATTERN = re.compile(
    r"(?:刚才|上一轮|上次).{0,12}(?:那篇|这篇|文献|文章)|那篇|这篇"
)
_SEQUENCE_REFERENCE_PATTERN = re.compile(
    r"(?:上一轮|刚才|上一条|这个|该|那段).{0,8}(?:序列|sequence)|"
    r"(?:序列|sequence).{0,8}(?:是什么|详情|artifact)",
    re.IGNORECASE,
)
_SPECIES_SWITCH_PATTERN = re.compile(
    r"(?:换成|改为|切换成|换到|in)\s*(小鼠|mouse|人类|human)",
    re.IGNORECASE,
)


class ContextResolution(DomainModel):
    """Resolved references and reusable state for one follow-up turn."""

    mode: Literal["normal", "reuse_evidence", "clarification"] = "normal"
    rewritten_message: str = Field(min_length=1)
    previous_state: TaskState | None = None
    selected_pmid: str | None = None
    selected_article: LiteratureArticle | None = None
    selected_sequence: SequenceArtifact | None = None
    reused_evidence: list[EvidenceRecord] = Field(default_factory=list)
    gene_symbol: str | None = None
    species: Literal["human", "mouse"] | None = None
    intent_override: UserIntent | None = None
    clarification_needed: str | None = None


class ContextResolver:
    """Resolves common follow-up references from the latest session task."""

    def __init__(
        self,
        task_repository: TaskRepository,
        session_repository: SessionRepository,
    ) -> None:
        self.task_repository = task_repository
        self.session_repository = session_repository

    def resolve(
        self,
        *,
        session_id: str,
        task_id: str,
        user_message: str,
    ) -> ContextResolution:
        del task_id
        if self.session_repository.get(session_id) is None:
            raise ValueError(f"unknown session: {session_id}")

        previous = self.task_repository.get_latest_for_session(session_id)
        if previous is None:
            return ContextResolution(
                rewritten_message=user_message,
                previous_state=None,
            )

        switched_species = self._switched_species(user_message)
        if switched_species is not None:
            if previous.active_gene is None:
                return ContextResolution(
                    mode="clarification",
                    rewritten_message=user_message,
                    previous_state=previous,
                    species=switched_species,
                    clarification_needed="没有可沿用的基因，请明确要查询哪个基因。",
                )
            rewritten = (
                f"{user_message}\n\n"
                f"Resolved context: gene_symbol={previous.active_gene}; "
                f"species={switched_species}"
            )
            return ContextResolution(
                rewritten_message=rewritten,
                previous_state=previous,
                gene_symbol=previous.active_gene,
                species=switched_species,
                intent_override="sequence_retrieval",
            )

        if _SEQUENCE_REFERENCE_PATTERN.search(user_message):
            if not previous.artifacts:
                return ContextResolution(
                    mode="clarification",
                    rewritten_message=user_message,
                    previous_state=previous,
                    clarification_needed="上一轮没有可复用的序列 artifact，请先获取序列。",
                )
            artifact = previous.artifacts[-1]
            return ContextResolution(
                mode="reuse_evidence",
                rewritten_message=user_message,
                previous_state=previous,
                selected_sequence=artifact,
            )

        candidate_pmids, articles = self._article_candidates(previous)
        selected_pmid, clarification = self._resolve_pmid(
            user_message,
            candidate_pmids,
            previous.selected_pmid,
        )
        if clarification is not None:
            return ContextResolution(
                mode="clarification",
                rewritten_message=user_message,
                previous_state=previous,
                selected_pmid=selected_pmid,
                clarification_needed=clarification,
            )

        translating = _TRANSLATION_PATTERN.search(user_message) is not None
        if translating:
            if selected_pmid is None:
                return ContextResolution(
                    mode="clarification",
                    rewritten_message=user_message,
                    previous_state=previous,
                    clarification_needed="请明确要翻译哪一篇文献的摘要。",
                )
            match = next(
                (
                    (article, record)
                    for article, record in articles
                    if article.pmid == selected_pmid
                ),
                None,
            )
            if match is None or not match[0].abstract_available:
                return ContextResolution(
                    mode="clarification",
                    rewritten_message=user_message,
                    previous_state=previous,
                    selected_pmid=selected_pmid,
                    clarification_needed="未找到已保存的摘要，请先获取该文献详情。",
                )
            article, record = match
            return ContextResolution(
                mode="reuse_evidence",
                rewritten_message=user_message,
                previous_state=previous,
                selected_pmid=selected_pmid,
                selected_article=article,
                reused_evidence=[record],
            )

        return ContextResolution(
            rewritten_message=user_message,
            previous_state=previous,
            selected_pmid=selected_pmid,
        )

    @staticmethod
    def merge_intent(
        intent: ParsedIntent,
        resolution: ContextResolution,
    ) -> ParsedIntent:
        entity_updates: dict[str, object] = {}
        assumptions = list(intent.assumptions)
        if resolution.gene_symbol is not None:
            entity_updates["gene_symbol"] = resolution.gene_symbol
            assumption = f"沿用上一轮基因 {resolution.gene_symbol}"
            if assumption not in assumptions:
                assumptions.append(assumption)
        if resolution.species is not None:
            entity_updates["species"] = resolution.species
            assumptions.append(f"使用追问指定的物种 {resolution.species}")
        if resolution.selected_pmid is not None:
            entity_updates["pmid"] = resolution.selected_pmid

        clarification = intent.clarification_needed
        if (
            "gene_symbol" in entity_updates
            and clarification is not None
            and "基因" in clarification
        ):
            clarification = None

        user_intent = resolution.intent_override or intent.user_intent
        entities = intent.entities.model_copy(update=entity_updates)
        return intent.model_copy(
            update={
                "user_intent": user_intent,
                "entities": entities,
                "assumptions": assumptions,
                "clarification_needed": clarification,
            }
        )

    @staticmethod
    def _switched_species(message: str) -> Literal["human", "mouse"] | None:
        match = _SPECIES_SWITCH_PATTERN.search(message)
        if match is None:
            return None
        return "mouse" if match.group(1).lower() in {"小鼠", "mouse"} else "human"

    def _article_candidates(
        self,
        state: TaskState,
    ) -> tuple[list[str], list[tuple[LiteratureArticle, EvidenceRecord]]]:
        articles: list[tuple[LiteratureArticle, EvidenceRecord]] = []
        for record in state.evidence:
            for article in self._articles_from_data(record.data):
                articles.append((article, record))

        pmids = list(state.pmids)
        for article, _ in articles:
            if article.pmid not in pmids:
                pmids.append(article.pmid)
        return pmids, articles

    @staticmethod
    def _articles_from_data(data: Any) -> list[LiteratureArticle]:
        values = data if isinstance(data, list) else [data]
        articles: list[LiteratureArticle] = []
        for value in values:
            if isinstance(value, LiteratureArticle):
                articles.append(value)
                continue
            if isinstance(value, dict):
                try:
                    articles.append(LiteratureArticle.model_validate(value))
                except ValueError:
                    continue
        return articles

    @staticmethod
    def _resolve_pmid(
        message: str,
        pmids: list[str],
        selected_pmid: str | None,
    ) -> tuple[str | None, str | None]:
        ordinal_match = _ORDINAL_PATTERN.search(message)
        if ordinal_match is not None:
            token = ordinal_match.group(1)
            index = int(token) - 1 if token.isdigit() else _ORDINAL_WORDS.get(token)
            if index is None or index < 0 or index >= len(pmids):
                return None, "指定的文献序号超出上一轮候选范围，请明确 PMID。"
            return pmids[index], None

        if _VAGUE_ARTICLE_PATTERN.search(message):
            if selected_pmid is not None:
                return selected_pmid, None
            if len(pmids) == 1:
                return pmids[0], None
            if len(pmids) > 1:
                return None, "上一轮有多个候选文献，请明确是哪一篇或提供 PMID。"

        if selected_pmid is not None:
            return selected_pmid, None
        if len(pmids) == 1:
            return pmids[0], None
        return None, None


__all__ = ["ContextResolution", "ContextResolver"]
