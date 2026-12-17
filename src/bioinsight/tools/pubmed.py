import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.models import FullTextSection, LiteratureArticle, ToolResult
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.tools.base import ToolContext
from bioinsight.tools.ncbi_http import NcbiFetcher

_SORT_PARAMETERS = {
    "pub_date_desc": "pub date",
    "relevance": "relevance",
}
_PMID_PATTERN = re.compile(r"^\d+$")
# 全文只作为证据增强：段落数与总字数都要设上限，避免把整篇文章塞进模型上下文
_MAX_FULL_TEXT_SECTIONS = 6
_MAX_FULL_TEXT_CHARS = 6000


class PubMedSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1)
    date_from: date | None = None
    date_to: date | None = None
    max_results: int = Field(default=5, ge=1, le=100)
    retstart: int = Field(default=0, ge=0, le=9999)
    sort: Literal["pub_date_desc", "relevance"] = "pub_date_desc"

    @model_validator(mode="after")
    def validate_date_range(self) -> "PubMedSearchInput":
        if self.date_from is not None and self.date_to is not None:
            if self.date_from > self.date_to:
                raise ValueError("date_from must not be after date_to")
        return self


class SearchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pmids: list[str] = Field(default_factory=list)
    count: int = Field(ge=0)

    @field_validator("pmids")
    @classmethod
    def validate_pmids(cls, value: list[str]) -> list[str]:
        if any(_PMID_PATTERN.fullmatch(pmid) is None for pmid in value):
            raise ValueError("all PubMed IDs must be numeric PMIDs")
        return value


class PubMedSearchTool:
    name = "search_literature"
    description = "Search PubMed and return PMIDs for a biomedical query."
    input_model = PubMedSearchInput

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        fetcher: NcbiFetcher | None = None,
        base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.base_url = base_url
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
        arguments: PubMedSearchInput,
        context: ToolContext,
    ) -> ToolResult[SearchResult]:
        return await self.search_literature(arguments, context)

    async def search_literature(
        self,
        arguments: PubMedSearchInput,
        context: ToolContext,
    ) -> ToolResult[SearchResult]:
        del context
        try:
            response = await self.fetcher.get(
                self.base_url, params=self._build_params(arguments)
            )
        except httpx.TimeoutException:
            return self._failure(ErrorCode.TIMEOUT, "PubMed request timed out")
        except httpx.RequestError:
            return self._failure(ErrorCode.UPSTREAM_UNAVAILABLE, "PubMed request failed")

        if response.status_code == 429:
            return self._failure(
                ErrorCode.RATE_LIMITED,
                "PubMed rate limit exceeded",
                suggestions=["Retry after a short delay"],
            )
        if response.status_code >= 500:
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed service is unavailable",
            )
        if response.status_code == 404:
            return self._failure(ErrorCode.NOT_FOUND, "PubMed search endpoint was not found")
        if response.status_code >= 400:
            return self._failure(ErrorCode.INVALID_ARGUMENT, "PubMed rejected the search request")

        try:
            payload = response.json()
        except ValueError:
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed returned invalid JSON",
            )

        return self._parse_search_payload(payload)

    def _build_params(self, arguments: PubMedSearchInput) -> dict[str, str]:
        params = {
            "db": "pubmed",
            "term": arguments.query,
            "retmax": str(arguments.max_results),
            "retmode": "json",
            "sort": _SORT_PARAMETERS[arguments.sort],
            "tool": self.settings.ncbi_tool,
            "email": self.settings.ncbi_email,
        }
        if arguments.retstart > 0:
            params["retstart"] = str(arguments.retstart)
        if arguments.date_from is not None or arguments.date_to is not None:
            params["datetype"] = "pdat"
            if arguments.date_from is not None:
                params["mindate"] = arguments.date_from.strftime("%Y/%m/%d")
            if arguments.date_to is not None:
                params["maxdate"] = arguments.date_to.strftime("%Y/%m/%d")
        if self.settings.ncbi_api_key is not None:
            params["api_key"] = self.settings.ncbi_api_key.get_secret_value()
        return params

    def _parse_search_payload(self, payload: object) -> ToolResult[SearchResult]:
        if not isinstance(payload, dict):
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed returned an invalid response",
            )
        esearch_result = payload.get("esearchresult")
        if not isinstance(esearch_result, dict):
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed response is missing esearchresult",
            )

        raw_pmids = esearch_result.get("idlist", [])
        if not isinstance(raw_pmids, list):
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed response has an invalid PMID list",
            )

        pmids = [str(pmid) for pmid in raw_pmids]
        try:
            count = int(esearch_result.get("count", len(pmids)))
            result = SearchResult(pmids=pmids, count=count)
        except (TypeError, ValueError):
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed response contains invalid search metadata",
            )

        return ToolResult[SearchResult](ok=True, data=result, source="PubMed")

    @staticmethod
    def _failure(
        code: ErrorCode,
        message: str,
        *,
        suggestions: list[str] | None = None,
    ) -> ToolResult[SearchResult]:
        return ToolResult[SearchResult](
            ok=False,
            error=ToolErrorPayload(
                code=code,
                message=message,
                suggestions=suggestions or [],
            ),
            source="PubMed",
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self.fetcher.aclose()


@dataclass(frozen=True)
class _ArticleMetadata:
    pmid: str
    title: str
    journal: str | None = None
    publication_date: date | None = None
    doi: str | None = None
    publication_types: tuple[str, ...] = ()


_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"<[^>]+>", " ", html.unescape(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None


def _parse_publication_date(value: object) -> date | None:
    cleaned = _clean_text(value)
    if cleaned is None:
        return None
    match = re.match(
        r"^(?P<year>\d{4})(?:\s+(?P<month>[A-Za-z]{3}))?(?:\s+(?P<day>\d{1,2}))?",
        cleaned,
    )
    if match is None:
        return None
    month = _MONTHS.get((match.group("month") or "jan").lower(), 1)
    day = int(match.group("day") or 1)
    try:
        return date(int(match.group("year")), month, day)
    except ValueError:
        return None


def _extract_doi(entry: dict[str, object]) -> str | None:
    article_ids = entry.get("articleids")
    if isinstance(article_ids, list):
        for article_id in article_ids:
            if not isinstance(article_id, dict):
                continue
            id_type = article_id.get("idtype")
            id_value = _clean_text(article_id.get("value"))
            if id_type == "doi" and id_value is not None:
                return id_value
    location_id = _clean_text(entry.get("elocationid"))
    if location_id is not None:
        return re.sub(r"^doi:\s*", "", location_id, flags=re.IGNORECASE)
    return None


def _local_name(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


# 「Journal Article」是几乎所有记录都带的泛类型，留着会淹没有信息量的标签
_GENERIC_PUBLICATION_TYPES = frozenset({"Journal Article"})


def _publication_types(entry: dict[str, object]) -> tuple[str, ...]:
    """取证据类型标签，用于在结果里区分综述、RCT、Meta 分析等。"""

    raw = entry.get("pubtype")
    if not isinstance(raw, list):
        return ()
    types: list[str] = []
    for value in raw:
        cleaned = _clean_text(value)
        if cleaned is None or cleaned in _GENERIC_PUBLICATION_TYPES:
            continue
        if cleaned not in types:
            types.append(cleaned)
        if len(types) >= 3:
            break
    return tuple(types)


class PubMedDetailsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    pmids: list[str] = Field(min_length=1, max_length=50)
    include_full_text: bool = False

    @field_validator("pmids")
    @classmethod
    def validate_pmids(cls, value: list[str]) -> list[str]:
        if any(_PMID_PATTERN.fullmatch(pmid) is None for pmid in value):
            raise ValueError("all PubMed IDs must be numeric PMIDs")
        return list(dict.fromkeys(value))


class PubMedDetailsTool:
    name = "get_article_details"
    description = (
        "Fetch PubMed article metadata and abstracts by PMID; set include_full_text to "
        "also pull PMC full-text section excerpts when the reader asks about methods, "
        "dosages, sample sizes or statistics."
    )
    input_model = PubMedDetailsInput

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        fetcher: NcbiFetcher | None = None,
        esummary_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
        efetch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        idconv_url: str = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.esummary_url = esummary_url
        self.efetch_url = efetch_url
        self.idconv_url = idconv_url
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
        arguments: PubMedDetailsInput,
        context: ToolContext,
    ) -> ToolResult[list[LiteratureArticle]]:
        return await self.get_article_details(arguments, context)

    async def get_article_details(
        self,
        arguments: PubMedDetailsInput,
        context: ToolContext,
    ) -> ToolResult[list[LiteratureArticle]]:
        del context
        params = self._build_params(arguments.pmids)

        try:
            summary_response = await self.fetcher.get(
                self.esummary_url,
                params={**params, "retmode": "json"},
            )
        except httpx.TimeoutException:
            return self._failure(ErrorCode.TIMEOUT, "PubMed details request timed out")
        except httpx.RequestError:
            return self._failure(ErrorCode.UPSTREAM_UNAVAILABLE, "PubMed details request failed")

        summary_error = self._status_error(summary_response)
        if summary_error is not None:
            return summary_error

        try:
            summary_payload = summary_response.json()
            metadata = self._parse_esummary(summary_payload, arguments.pmids)
        except (TypeError, ValueError):
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed returned invalid article metadata",
            )

        if not metadata:
            return self._failure(ErrorCode.NOT_FOUND, "No matching PubMed articles were found")

        found_pmids = [item.pmid for item in metadata]
        try:
            abstract_response = await self.fetcher.get(
                self.efetch_url,
                params={
                    **self._build_params(found_pmids),
                    "retmode": "xml",
                    "rettype": "abstract",
                },
            )
        except httpx.TimeoutException:
            return self._failure(ErrorCode.TIMEOUT, "PubMed abstract request timed out")
        except httpx.RequestError:
            return self._failure(ErrorCode.UPSTREAM_UNAVAILABLE, "PubMed abstract request failed")

        abstract_error = self._status_error(abstract_response)
        if abstract_error is not None:
            return abstract_error

        try:
            abstracts = self._parse_abstracts(abstract_response.text)
        except ET.ParseError:
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed returned invalid abstract XML",
            )

        articles = [
            LiteratureArticle(
                pmid=item.pmid,
                title=item.title,
                journal=item.journal,
                publication_date=item.publication_date,
                doi=item.doi,
                abstract=abstracts.get(item.pmid),
                source_url=f"https://pubmed.ncbi.nlm.nih.gov/{item.pmid}/",
                publication_types=list(item.publication_types),
            )
            for item in metadata
        ]
        if arguments.include_full_text:
            articles = await self._attach_full_text(articles)
        return ToolResult[list[LiteratureArticle]](ok=True, data=articles, source="PubMed")

    async def _attach_full_text(
        self,
        articles: list[LiteratureArticle],
    ) -> list[LiteratureArticle]:
        """给每篇文章补 PMC 全文段落；任何一步失败都保持摘要级结果。"""

        pmcids = await self._resolve_pmcids([article.pmid for article in articles])
        if not pmcids:
            return articles

        params = {
            "db": "pmc",
            "id": ",".join(sorted(set(pmcids.values()))),
            "retmode": "xml",
            "tool": self.settings.ncbi_tool,
            "email": self.settings.ncbi_email,
        }
        if self.settings.ncbi_api_key is not None:
            params["api_key"] = self.settings.ncbi_api_key.get_secret_value()
        try:
            response = await self.fetcher.get(self.efetch_url, params=params)
        except (httpx.TimeoutException, httpx.RequestError):
            return articles
        if response.status_code >= 400:
            return articles

        sections_by_pmcid = _parse_full_text_sections(response.text)
        if not sections_by_pmcid:
            return articles
        return [
            article.model_copy(
                update={
                    "pmcid": pmcids.get(article.pmid),
                    "full_text_sections": sections_by_pmcid.get(
                        pmcids.get(article.pmid, ""), []
                    ),
                }
            )
            for article in articles
        ]

    async def _resolve_pmcids(self, pmids: list[str]) -> dict[str, str]:
        if not pmids:
            return {}
        params = {
            "ids": ",".join(pmids),
            "format": "json",
            "tool": self.settings.ncbi_tool,
            "email": self.settings.ncbi_email,
        }
        try:
            response = await self.fetcher.get(self.idconv_url, params=params)
        except (httpx.TimeoutException, httpx.RequestError):
            return {}
        if response.status_code >= 400:
            return {}
        try:
            payload = response.json()
        except ValueError:
            return {}
        if not isinstance(payload, dict):
            return {}
        records = payload.get("records")
        if not isinstance(records, list):
            return {}
        resolved: dict[str, str] = {}
        for record in records:
            if not isinstance(record, dict):
                continue
            pmid = record.get("pmid")
            pmcid = record.get("pmcid")
            if isinstance(pmid, str) and isinstance(pmcid, str) and pmcid.startswith("PMC"):
                resolved[pmid] = pmcid
        return resolved

    def _build_params(self, pmids: list[str]) -> dict[str, str]:
        params = {
            "db": "pubmed",
            "id": ",".join(pmids),
            "tool": self.settings.ncbi_tool,
            "email": self.settings.ncbi_email,
        }
        if self.settings.ncbi_api_key is not None:
            params["api_key"] = self.settings.ncbi_api_key.get_secret_value()
        return params

    def _parse_esummary(
        self,
        payload: object,
        requested_pmids: list[str],
    ) -> list[_ArticleMetadata]:
        if not isinstance(payload, dict):
            raise ValueError("esummary payload must be an object")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise ValueError("esummary payload is missing result")

        metadata: list[_ArticleMetadata] = []
        for pmid in requested_pmids:
            entry = result.get(pmid)
            if not isinstance(entry, dict):
                continue
            title = _clean_text(entry.get("title"))
            if title is None:
                continue
            metadata.append(
                _ArticleMetadata(
                    pmid=pmid,
                    title=title,
                    journal=_clean_text(entry.get("fulljournalname"))
                    or _clean_text(entry.get("source")),
                    publication_date=_parse_publication_date(entry.get("pubdate")),
                    doi=_extract_doi(entry),
                    publication_types=_publication_types(entry),
                )
            )
        return metadata

    @staticmethod
    def _parse_abstracts(xml_text: str) -> dict[str, str]:
        root = ET.fromstring(xml_text)
        abstracts: dict[str, str] = {}
        for article in root.iter():
            if _local_name(article.tag) != "PubmedArticle":
                continue
            pmid_element = next(
                (element for element in article.iter() if _local_name(element.tag) == "PMID"),
                None,
            )
            if pmid_element is None or not pmid_element.text:
                continue
            pmid = pmid_element.text.strip()
            sections = [
                _clean_text("".join(element.itertext()))
                for element in article.iter()
                if _local_name(element.tag) == "AbstractText"
            ]
            abstract = " ".join(section for section in sections if section)
            if abstract:
                abstracts[pmid] = abstract
        return abstracts

    def _status_error(
        self,
        response: httpx.Response,
    ) -> ToolResult[list[LiteratureArticle]] | None:
        if response.status_code == 429:
            return self._failure(
                ErrorCode.RATE_LIMITED,
                "PubMed rate limit exceeded",
                suggestions=["Retry after a short delay"],
            )
        if response.status_code >= 500:
            return self._failure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "PubMed service is unavailable",
            )
        if response.status_code == 404:
            return self._failure(ErrorCode.NOT_FOUND, "PubMed details endpoint was not found")
        if response.status_code >= 400:
            return self._failure(ErrorCode.INVALID_ARGUMENT, "PubMed rejected the request")
        return None

    @staticmethod
    def _failure(
        code: ErrorCode,
        message: str,
        *,
        suggestions: list[str] | None = None,
    ) -> ToolResult[list[LiteratureArticle]]:
        return ToolResult[list[LiteratureArticle]](
            ok=False,
            error=ToolErrorPayload(
                code=code,
                message=message,
                suggestions=suggestions or [],
            ),
            source="PubMed",
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self.fetcher.aclose()

def _parse_full_text_sections(xml_text: str) -> dict[str, list[FullTextSection]]:
    """按 PMCID 归集 PMC 正文段落，并把章节数与总字数控制在预算内。"""

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}

    sections: dict[str, list[FullTextSection]] = {}
    for article in root.iter():
        if _local_name(article.tag) != "article":
            continue
        pmcid = ""
        for element in article.iter():
            if (
                _local_name(element.tag) == "article-id"
                and element.get("pub-id-type") == "pmc"
            ):
                pmcid = (element.text or "").strip()
                break
        if not pmcid:
            continue
        body = next(
            (element for element in article.iter() if _local_name(element.tag) == "body"),
            None,
        )
        if body is None:
            continue

        collected: list[FullTextSection] = []
        total = 0
        for section in body:
            if _local_name(section.tag) != "sec":
                continue
            title = ""
            paragraphs: list[str] = []
            for element in section:
                name = _local_name(element.tag)
                if name == "title":
                    title = " ".join("".join(element.itertext()).split())
                elif name == "p":
                    text = " ".join("".join(element.itertext()).split())
                    if text:
                        paragraphs.append(text)
            if not paragraphs:
                paragraphs = [
                    " ".join("".join(element.itertext()).split())
                    for element in section.iter()
                    if _local_name(element.tag) == "p"
                ]
                paragraphs = [item for item in paragraphs if item]
            text = " ".join(paragraphs)
            if not text:
                continue
            remaining = _MAX_FULL_TEXT_CHARS - total
            if remaining <= 0:
                break
            if len(text) > remaining:
                text = text[:remaining]
            collected.append(FullTextSection(title=title, text=text))
            total += len(text)
            if len(collected) >= _MAX_FULL_TEXT_SECTIONS:
                break
        if collected:
            sections[pmcid] = collected
    return sections
