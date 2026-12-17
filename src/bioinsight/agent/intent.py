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
            and clarification is None
        ):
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