import re
from typing import Any, Literal

from pydantic import Field

from bioinsight.agent.identifiers import (
    extract_pmid,
    is_retry_request,
    is_translation_request,
    parse_article_index,
)
from bioinsight.agent.intent import ParsedIntent, UserIntent
from bioinsight.domain.models import (
    DomainModel,
    EvidenceRecord,
    LiteratureArticle,
    SequenceArtifact,
    TaskState,
)
from bioinsight.storage.repositories import SessionRepository, TaskRepository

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
_SLOT_TOKEN_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,14}|\d{1,9}")
_GENE_SYMBOL_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,14}")
_SLOT_STOPWORDS = frozenset({"human", "mouse", "gene", "symbol", "pmid", "id", "the", "and"})
# 「再来一次」属于重试，不算翻页，所以用负向断言把它排除掉
_MORE_RESULTS_PATTERN = re.compile(
    r"(更多|还有(?:更多|别的|其他|吗)|继续(?:找|检索|看)|接着找|下一页|翻页|"
    r"再来(?!一次|一遍|试)|more results?)",
    re.IGNORECASE,
)
_MORE_RESULTS_COUNT_PATTERN = re.compile(
    r"(\d{1,3})\s*(?:篇|条|个|results?|papers?)",
    re.IGNORECASE,
)
_DEFAULT_MORE_RESULTS = 10


class ContextResolution(DomainModel):
    """Resolved references and reusable state for one follow-up turn."""

    mode: Literal["normal", "reuse_evidence", "clarification", "more_literature"] = "normal"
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
    clarification_slot: Literal["gene_symbol", "pmid"] | None = None
    # 翻页追检索时带上的原检索式、起点与条数
    literature_query: str | None = None
    literature_offset: int = Field(default=0, ge=0)
    literature_limit: int = Field(default=0, ge=0)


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
        if self.session_repository.get(session_id) is None:
            raise ValueError(f"unknown session: {session_id}")

        retrying = is_retry_request(user_message)
        previous = self.task_repository.get_follow_up_context(
            session_id,
            include_failed=retrying,
            # 当前任务自己那条行不能充当上一轮
            exclude_task_id=task_id,
        )
        if previous is None:
            return ContextResolution(
                rewritten_message=user_message,
                previous_state=None,
            )

        if previous.pending_slot is not None:
            answered = self._slot_answer(previous.pending_slot, user_message)
            if answered is not None:
                # 上一轮在等这个槽位，用户的回答直接补齐，不再让它走一遍歧义判定
                return ContextResolution(
                    rewritten_message=(
                        f"{user_message}\n\n"
                        f"Resolved context: {previous.pending_slot}={answered}"
                    ),
                    previous_state=previous,
                    gene_symbol=answered if previous.pending_slot == "gene_symbol" else None,
                    selected_pmid=answered if previous.pending_slot == "pmid" else None,
                )

        explicit_pmid = extract_pmid(user_message)
        if explicit_pmid is not None:
            return ContextResolution(
                rewritten_message=(
                    f"{user_message}\n\nResolved context: pmid={explicit_pmid}"
                ),
                previous_state=previous,
                selected_pmid=explicit_pmid,
            )

        if _MORE_RESULTS_PATTERN.search(user_message):
            if previous.last_literature_query is None:
                return ContextResolution(
                    mode="clarification",
                    rewritten_message=user_message,
                    previous_state=previous,
                    clarification_needed="上一轮没有可继续的文献检索，请先给出检索主题。",
                )
            return ContextResolution(
                mode="more_literature",
                rewritten_message=user_message,
                previous_state=previous,
                literature_query=previous.last_literature_query,
                literature_offset=previous.literature_next_offset,
                literature_limit=_requested_result_count(user_message),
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
                    clarification_slot="gene_symbol",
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
                clarification_slot="pmid",
            )

        translating = is_translation_request(user_message)
        if translating and selected_pmid is None:
            # 「翻译摘要」没有指明哪一篇时，默认就是上一轮正在看的那篇
            selected_pmid = previous.selected_pmid or (
                candidate_pmids[0] if len(candidate_pmids) == 1 else None
            )
        if translating:
            if selected_pmid is None:
                return ContextResolution(
                    mode="clarification",
                    rewritten_message=user_message,
                    previous_state=previous,
                    clarification_needed="请明确要翻译哪一篇文献的摘要。",
                    clarification_slot="pmid",
                )
            match = next(
                (
                    (article, record)
                    for article, record in articles
                    if article.pmid == selected_pmid
                ),
                None,
            )
            if match is None:
                # 该 PMID 还没取过详情：交给正常流程去 fetch，而不是反问用户
                return ContextResolution(
                    rewritten_message=(
                        f"{user_message}\n\nResolved context: pmid={selected_pmid}"
                    ),
                    previous_state=previous,
                    selected_pmid=selected_pmid,
                )
            if not match[0].abstract_available:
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
    def _slot_answer(slot: Literal["gene_symbol", "pmid"], message: str) -> str | None:
        """从用户的简短回答里取出槽位值；取不到就不接管，交给常规流程。"""

        if slot == "pmid":
            explicit = extract_pmid(message)
            if explicit is not None:
                return explicit
            tokens = [
                token
                for token in _SLOT_TOKEN_PATTERN.findall(message)
                if token.lower() not in _SLOT_STOPWORDS
            ]
            return next((token for token in tokens if token.isdigit() and len(token) >= 4), None)

        tokens = [
            token
            for token in _SLOT_TOKEN_PATTERN.findall(message)
            if token.lower() not in _SLOT_STOPWORDS
        ]
        # 优先取基因符号形态的 token，避免把「和 human 一起」这类修饰词当成基因
        for token in tokens:
            if _GENE_SYMBOL_PATTERN.fullmatch(token) and any(
                char.isupper() for char in token
            ):
                return token
        return tokens[0] if tokens else None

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
        ordinal_index = parse_article_index(message)
        if ordinal_index is not None:
            index = ordinal_index if ordinal_index >= 0 else len(pmids) + ordinal_index
            if index < 0 or index >= len(pmids):
                return None, "指定的文献序号超出上一轮候选范围，请明确 PMID。"
            return pmids[index], None

        if _VAGUE_ARTICLE_PATTERN.search(message):
            if selected_pmid is not None:
                return selected_pmid, None
            if len(pmids) == 1:
                return pmids[0], None
            if len(pmids) > 1:
                return None, "上一轮有多个候选文献，请明确是哪一篇或提供 PMID。"

        # 没有指向任何文献时不要再兜底沿用上一轮的 PMID：
        # 新话题若被塞进旧 PMID，会被当成「只看这一篇」，整轮检索都被跳过
        return None, None


__all__ = ["ContextResolution", "ContextResolver"]


def _requested_result_count(message: str) -> int:
    """从「再来 10 篇」这类句子取条数，取不到按默认 10 篇。"""

    match = _MORE_RESULTS_COUNT_PATTERN.search(message)
    if match is None:
        return _DEFAULT_MORE_RESULTS
    count = int(match.group(1))
    return max(1, min(count, 25))
