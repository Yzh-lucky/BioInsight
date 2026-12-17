import re
from typing import Literal

from pydantic import Field

from bioinsight.agent.identifiers import extract_pmid, extract_sequence_type
from bioinsight.agent.prompts import build_intent_messages
from bioinsight.domain.enums import SequenceType
from bioinsight.domain.models import DomainModel
from bioinsight.llm.gateway import LLMGateway

type UserIntent = Literal[
    "literature_search",
    "sequence_retrieval",
    "combined",
    "other",
]
type SupportedSpecies = Literal["human", "mouse"]

_BIOMEDICAL_INTENTS = frozenset(
    {"literature_search", "sequence_retrieval", "combined"}
)
_SEQUENCE_INTENTS = frozenset({"sequence_retrieval", "combined"})
_LITERATURE_INTENTS = frozenset({"literature_search", "combined"})
_LATIN_LETTER_PATTERN = re.compile(r"[A-Za-z]")


class IntentEntities(DomainModel):
    """Normalized entities extracted from one user request."""

    gene_symbol: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]+$")
    gene_id: str | None = Field(default=None, pattern=r"^\d+$")
    species: SupportedSpecies | None = None
    literature_query: str | None = Field(default=None, min_length=1)
    sequence_type: SequenceType | None = None
    pmid: str | None = Field(default=None, pattern=r"^\d+$")
    unresolved_reference: str | None = Field(default=None, min_length=1)


class ParsedIntent(DomainModel):
    """Validated intent plus assumptions and clarification state."""

    user_intent: UserIntent
    entities: IntentEntities = Field(default_factory=IntentEntities)
    assumptions: list[str] = Field(default_factory=list)
    clarification_needed: str | None = None


class IntentParser:
    """Converts a natural-language request into the shared intent contract."""

    def __init__(self, gateway: LLMGateway) -> None:
        self.gateway = gateway

    async def parse(self, *, task_id: str, user_message: str) -> ParsedIntent:
        messages = build_intent_messages(user_message)
        result = await self.gateway.generate_json(
            task_id=task_id,
            messages=messages,
            response_model=ParsedIntent,
        )
        return self._apply_defaults(result.content, user_message=user_message)

    @staticmethod
    def _apply_defaults(intent: ParsedIntent, *, user_message: str) -> ParsedIntent:
        assumptions = list(intent.assumptions)
        entity_updates: dict[str, object] = {}
        clarification = intent.clarification_needed

        if intent.entities.pmid is None:
            explicit_pmid = extract_pmid(user_message)
            if explicit_pmid is not None:
                entity_updates["pmid"] = explicit_pmid

        if intent.user_intent in _BIOMEDICAL_INTENTS and intent.entities.species is None:
            entity_updates["species"] = "human"
            _append_unique(assumptions, "未指定物种，默认使用 human")

        if intent.user_intent in _SEQUENCE_INTENTS:
            text_sequence_type = extract_sequence_type(user_message)
            if text_sequence_type is not None:
                if text_sequence_type != intent.entities.sequence_type:
                    entity_updates["sequence_type"] = text_sequence_type
                    _append_unique(
                        assumptions,
                        f"序列类型按原文判定为 {text_sequence_type.value}",
                    )
            elif intent.entities.sequence_type is None:
                entity_updates["sequence_type"] = SequenceType.CDNA
                _append_unique(assumptions, "未指定序列类型，默认使用 cdna")

        if (
            intent.user_intent in _SEQUENCE_INTENTS
            and intent.entities.gene_symbol is None
            and intent.entities.gene_id is None
        ):
            effective_pmid = entity_updates.get("pmid", intent.entities.pmid)
            if effective_pmid is not None:
                # 文献已经确定时不再要求用户报基因名，交给工具从文献内容里解析
                _append_unique(assumptions, "未指定基因，将从文献 PMID 内容中解析")
            elif clarification is None:
                clarification = "请明确你指的是哪个基因；当前请求缺少可解析的基因名称或 ID。"

        standard_transcript = any(
            phrase in user_message.lower()
            for phrase in ("标准转录本", "canonical transcript", "standard transcript")
        )
        if (
            standard_transcript
            and intent.user_intent in _SEQUENCE_INTENTS
            and (intent.entities.gene_symbol is not None or intent.entities.gene_id is not None)
        ):
            clarification = None
            _append_unique(assumptions, "标准转录本按 cdna 处理")

        if intent.user_intent in _LITERATURE_INTENTS:
            normalized_query = _normalize_literature_query(
                entity_updates.get("literature_query", intent.entities.literature_query),
                gene_symbol=entity_updates.get(
                    "gene_symbol", intent.entities.gene_symbol
                ),
                assumptions=assumptions,
            )
            if normalized_query is not None:
                entity_updates["literature_query"] = normalized_query

        entities = intent.entities.model_copy(update=entity_updates)
        return intent.model_copy(
            update={
                "entities": entities,
                "assumptions": assumptions,
                "clarification_needed": clarification,
            }
        )


def _append_unique(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)


def _normalize_literature_query(
    query: str | None,
    *,
    gene_symbol: str | None,
    assumptions: list[str],
) -> str | None:
    """兜底保证检索式里至少有一个 PubMed 能索引的英文词。

    模型偶尔会把中文主题原样写进 literature_query，PubMed 对纯中文 term 基本零命中。
    有基因符号时退化为基因符号检索并记录假设，避免整轮任务直接空手而归。
    """

    if query is not None and _LATIN_LETTER_PATTERN.search(query):
        return None
    if gene_symbol:
        _append_unique(assumptions, "检索式缺少英文关键词，已退化为基因符号检索")
        return f"{gene_symbol}[Title/Abstract]"
    if query is not None:
        _append_unique(assumptions, "检索式缺少英文关键词，PubMed 可能返回 0 条")
    return None