import re
import xml.etree.ElementTree as ET
from typing import Any, Literal, Self

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.models import GeneRecord, ToolResult
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.tools.base import ToolContext
from bioinsight.tools.ncbi_http import NcbiFetcher

type SupportedSpecies = Literal["human", "mouse"]

SPECIES_ORGANISMS: dict[SupportedSpecies, str] = {
    "human": "Homo sapiens",
    "mouse": "Mus musculus",
}
_GENE_ID_PATTERN = re.compile(r"^\d+$")
# 文献里出现的基因符号形态：大写字母开头、可带数字与短横线，例如 TP53 / BRCA1 / IL-6
_GENE_TOKEN_PATTERN = re.compile(r"\b[A-Z][A-Z0-9]{1,9}(?:-[A-Z0-9]{1,4})?\b")
# 纯技术缩写同样符合上面的形态，但不该拿去查 Gene 库
_GENE_TOKEN_STOPWORDS = frozenset(
    {
        "DNA", "RNA", "MRNA", "CDNA", "PCR", "QPCR", "WBC", "ELISA", "IHC",
        "FISH", "MRI", "CT", "PET", "CI", "HR", "OR", "RR", "OS", "PFS",
        "DFS", "AUC", "ROC", "TMB", "MSI", "FDA", "EMA", "WHO", "USA", "UK",
        "EU", "COVID", "SARS", "HIV", "HBV", "HCV", "HPV", "ATP", "ADP", "AMP",
        "NAD", "FBS", "WT", "KO", "SD", "SEM", "IQR", "ICU", "BMI", "TNM",
        "RECIST", "NCCN", "ASCO", "ESMO",
    }
)
_MAX_GENE_CANDIDATES = 6


class NCBIGeneInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gene_symbol: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]+$")
    from_pmid: str | None = Field(default=None, pattern=r"^\d+$")
    species: SupportedSpecies = "human"

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if (self.gene_symbol is None) == (self.from_pmid is None):
            raise ValueError("provide exactly one of gene_symbol or from_pmid")
        return self


class _RequestFailure(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        suggestions: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.suggestions = suggestions or []


class NCBIGeneTool:
    name = "resolve_gene"
    description = (
        "Resolve a gene to an NCBI Gene record, either by gene_symbol or by the gene "
        "symbols mentioned in a PubMed article given as from_pmid."
    )
    input_model = NCBIGeneInput

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        fetcher: NcbiFetcher | None = None,
        esearch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        esummary_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
        efetch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.esearch_url = esearch_url
        self.esummary_url = esummary_url
        self.efetch_url = efetch_url
        if fetcher is not None:
            self.fetcher = fetcher
            self.client = None
            self._owns_client = False
        else:
            self.client = client or httpx.AsyncClient(timeout=timeout_seconds)
            self._owns_client = client is None
            self.fetcher = NcbiFetcher(self.client)

    async def run(
        self,
        arguments: NCBIGeneInput,
        context: ToolContext,
    ) -> ToolResult[GeneRecord]:
        return await self.resolve_gene(arguments, context)

    async def resolve_gene(
        self,
        arguments: NCBIGeneInput,
        context: ToolContext,
    ) -> ToolResult[GeneRecord]:
        del context
        try:
            if arguments.from_pmid is not None:
                return await self._resolve_from_article(arguments.from_pmid, arguments.species)
            return await self._resolve_symbol(arguments.gene_symbol or "", arguments.species)
        except _RequestFailure as exc:
            return self._failure(
                exc.code,
                exc.message,
                suggestions=exc.suggestions,
            )

    async def _resolve_symbol(
        self,
        gene_symbol: str,
        species: SupportedSpecies,
    ) -> ToolResult[GeneRecord]:
        search_payload = await self._get_json(
            self.esearch_url,
            {
                **self._base_params(),
                "term": (
                    f"{gene_symbol}[Gene Name] AND "
                    f"{SPECIES_ORGANISMS[species]}[Organism]"
                ),
                "retmax": "10",
            },
        )
        gene_ids = self._parse_gene_ids(search_payload)
        if not gene_ids:
            return self._failure(ErrorCode.NOT_FOUND, "No matching gene was found")

        if len(gene_ids) > 1:
            try:
                summary_payload = await self._get_json(
                    self.esummary_url,
                    {**self._base_params(), "id": ",".join(gene_ids)},
                )
                suggestions = self._candidate_suggestions(summary_payload, gene_ids)
            except _RequestFailure:
                suggestions = gene_ids
            return self._failure(
                ErrorCode.AMBIGUOUS_ENTITY,
                "Multiple genes matched the requested symbol",
                suggestions=suggestions,
            )

        gene_id = gene_ids[0]
        summary_payload = await self._get_json(
            self.esummary_url,
            {**self._base_params(), "id": gene_id},
        )
        record = self._parse_gene_record(summary_payload, gene_id, species)
        if record is None:
            return self._failure(ErrorCode.NOT_FOUND, "No matching gene was found")
        return ToolResult[GeneRecord](ok=True, data=record, source="NCBI")

    async def _resolve_from_article(
        self,
        pmid: str,
        species: SupportedSpecies,
    ) -> ToolResult[GeneRecord]:
        """从文献题录与摘要里提取候选基因符号，再回 Gene 库逐个确认。

        ELink 的 pubmed→gene 链接接口已经不再返回 linksetdbs，因此改为：
        先从文本里取大写符号形态的候选词，再一次 ESearch 批量确认，最后按候选出现
        顺序取第一个能唯一命中的符号。
        """

        text = await self._article_text(pmid)
        candidates = _gene_symbol_candidates(text)
        if not candidates:
            return self._failure(
                ErrorCode.NOT_FOUND,
                f"PMID {pmid} 的标题与摘要里没有出现可识别的基因符号",
            )

        term = (
            "("
            + " OR ".join(f"{symbol}[Gene Name]" for symbol in candidates)
            + f") AND {SPECIES_ORGANISMS[species]}[Organism]"
        )
        search_payload = await self._get_json(
            self.esearch_url,
            {**self._base_params(), "term": term, "retmax": "20"},
        )
        gene_ids = self._parse_gene_ids(search_payload)
        if not gene_ids:
            return self._failure(
                ErrorCode.NOT_FOUND,
                f"PMID {pmid} 中的候选符号在 Gene 库里没有对应记录",
                suggestions=candidates,
            )

        summary_payload = await self._get_json(
            self.esummary_url,
            {**self._base_params(), "id": ",".join(gene_ids)},
        )
        matched = _match_candidate_gene(summary_payload, gene_ids, candidates)
        if matched is None:
            suggestions = self._candidate_suggestions(summary_payload, gene_ids)
            return self._failure(
                ErrorCode.AMBIGUOUS_ENTITY,
                f"PMID {pmid} 里有多个候选基因，无法唯一确定，请直接指定基因名",
                suggestions=suggestions or candidates,
            )

        gene_id = matched
        record = self._parse_gene_record(summary_payload, gene_id, species)
        if record is None:
            return self._failure(ErrorCode.NOT_FOUND, "No matching gene was found")
        return ToolResult[GeneRecord](ok=True, data=record, source="NCBI")

    async def _article_text(self, pmid: str) -> str:
        params = {
            "db": "pubmed",
            "id": pmid,
            "retmode": "xml",
            "rettype": "abstract",
            "tool": self.settings.ncbi_tool,
            "email": self.settings.ncbi_email,
        }
        if self.settings.ncbi_api_key is not None:
            params["api_key"] = self.settings.ncbi_api_key.get_secret_value()
        response = await self._get_response(self.efetch_url, params)
        text = _article_text_from_xml(response.text)
        if not text.strip():
            raise _RequestFailure(
                ErrorCode.NOT_FOUND,
                f"PMID {pmid} 没有可读取的标题或摘要",
            )
        return text

    def _base_params(self) -> dict[str, str]:
        params = {
            "db": "gene",
            "retmode": "json",
            "tool": self.settings.ncbi_tool,
            "email": self.settings.ncbi_email,
        }
        if self.settings.ncbi_api_key is not None:
            params["api_key"] = self.settings.ncbi_api_key.get_secret_value()
        return params

    async def _get_json(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        response = await self._get_response(url, params)
        try:
            payload = response.json()
        except ValueError as exc:
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene returned invalid JSON",
            ) from exc
        if not isinstance(payload, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene returned an invalid response",
            )
        return payload

    async def _get_response(
        self,
        url: str,
        params: dict[str, str],
    ) -> httpx.Response:
        try:
            response = await self.fetcher.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise _RequestFailure(ErrorCode.TIMEOUT, "NCBI Gene request timed out") from exc
        except httpx.RequestError as exc:
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene request failed",
            ) from exc

        if response.status_code == 429:
            raise _RequestFailure(
                ErrorCode.RATE_LIMITED,
                "NCBI Gene rate limit exceeded",
                suggestions=["Retry after a short delay"],
            )
        if response.status_code >= 500:
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene service is unavailable",
            )
        if response.status_code == 404:
            raise _RequestFailure(ErrorCode.NOT_FOUND, "NCBI Gene endpoint was not found")
        if response.status_code >= 400:
            raise _RequestFailure(ErrorCode.INVALID_ARGUMENT, "NCBI Gene rejected the request")
        return response

    @staticmethod
    def _parse_gene_ids(search_payload: dict[str, Any]) -> list[str]:
        esearch_result = search_payload.get("esearchresult")
        if not isinstance(esearch_result, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene search response is missing esearchresult",
            )
        raw_ids = esearch_result.get("idlist", [])
        if not isinstance(raw_ids, list):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene search response has an invalid ID list",
            )
        gene_ids = [str(gene_id) for gene_id in raw_ids]
        if any(_GENE_ID_PATTERN.fullmatch(gene_id) is None for gene_id in gene_ids):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene search response contains invalid Gene IDs",
            )
        return list(dict.fromkeys(gene_ids))

    @staticmethod
    def _candidate_suggestions(
        summary_payload: dict[str, Any],
        gene_ids: list[str],
    ) -> list[str]:
        result = summary_payload.get("result")
        if not isinstance(result, dict):
            return gene_ids
        suggestions: list[str] = []
        for gene_id in gene_ids:
            entry = result.get(gene_id)
            symbol = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(symbol, str) and symbol.strip():
                suggestions.append(f"{gene_id}: {symbol.strip()}")
            else:
                suggestions.append(gene_id)
        return suggestions

    @staticmethod
    def _parse_gene_record(
        summary_payload: dict[str, Any],
        gene_id: str,
        species: str,
    ) -> GeneRecord | None:
        result = summary_payload.get("result")
        if not isinstance(result, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI Gene summary response is missing result",
            )
        entry = result.get(gene_id)
        if not isinstance(entry, dict):
            return None
        official_symbol = entry.get("name")
        if not isinstance(official_symbol, str) or not official_symbol.strip():
            return None
        return GeneRecord(
            gene_id=gene_id,
            official_symbol=official_symbol.strip(),
            species=species,
            aliases=_parse_aliases(entry.get("otheraliases")),
            source_url=f"https://www.ncbi.nlm.nih.gov/gene/{gene_id}",
        )

    @staticmethod
    def _failure(
        code: ErrorCode,
        message: str,
        *,
        suggestions: list[str] | None = None,
    ) -> ToolResult[GeneRecord]:
        return ToolResult[GeneRecord](
            ok=False,
            error=ToolErrorPayload(
                code=code,
                message=message,
                suggestions=suggestions or [],
            ),
            source="NCBI",
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self.fetcher.aclose()


def _parse_aliases(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    aliases = [alias.strip() for alias in value.split(",")]
    return list(dict.fromkeys(alias for alias in aliases if alias))


def _local_name(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _article_text_from_xml(xml_text: str) -> str:
    """只取标题与摘要，避免把作者单位里的缩写当成基因符号。"""

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise _RequestFailure(
            ErrorCode.UPSTREAM_UNAVAILABLE,
            "NCBI Gene returned invalid article XML",
        ) from exc
    chunks = [
        "".join(element.itertext())
        for element in root.iter()
        if _local_name(element.tag) in {"ArticleTitle", "AbstractText"}
    ]
    return " ".join(chunk.strip() for chunk in chunks if chunk.strip())


def _gene_symbol_candidates(text: str, *, limit: int = _MAX_GENE_CANDIDATES) -> list[str]:
    candidates: list[str] = []
    for token in _GENE_TOKEN_PATTERN.findall(text):
        if token in _GENE_TOKEN_STOPWORDS:
            continue
        if token not in candidates:
            candidates.append(token)
        if len(candidates) >= limit:
            break
    return candidates


def _match_candidate_gene(
    summary_payload: dict[str, Any],
    gene_ids: list[str],
    candidates: list[str],
) -> str | None:
    """按候选出现顺序挑第一个官方符号完全一致的 Gene ID。

    若 Gene 库只回来一条记录，即使官方符号是别名也接受，避免因为命名差异直接失败。
    """

    result = summary_payload.get("result")
    if not isinstance(result, dict):
        raise _RequestFailure(
            ErrorCode.UPSTREAM_UNAVAILABLE,
            "NCBI Gene summary response is missing result",
        )
    symbol_by_id: dict[str, str] = {}
    for gene_id in gene_ids:
        entry = result.get(gene_id)
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if isinstance(name, str) and name.strip():
            symbol_by_id[gene_id] = name.strip().upper()

    for candidate in candidates:
        for gene_id, symbol in symbol_by_id.items():
            if symbol == candidate.upper():
                return gene_id
    if len(symbol_by_id) == 1:
        return next(iter(symbol_by_id))
    return None
