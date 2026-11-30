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
from bioinsight.domain.models import LiteratureArticle, ToolResult
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.tools.base import ToolContext

_SORT_PARAMETERS = {
    "pub_date_desc": "pub date",
    "relevance": "relevance",
}
_PMID_PATTERN = re.compile(r"^\d+$")


class PubMedSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1)
    date_from: date | None = None
    date_to: date | None = None
    max_results: int = Field(default=5, ge=1, le=100)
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
        base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.base_url = base_url
        self.client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None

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
            response = await self.client.get(self.base_url, params=self._build_params(arguments))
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
            await self.client.aclose()


@dataclass(frozen=True)
class _ArticleMetadata:
    pmid: str
    title: str
    journal: str | None = None
    publication_date: date | None = None
    doi: str | None = None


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


class PubMedDetailsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    pmids: list[str] = Field(min_length=1, max_length=50)

    @field_validator("pmids")
    @classmethod
    def validate_pmids(cls, value: list[str]) -> list[str]:
        if any(_PMID_PATTERN.fullmatch(pmid) is None for pmid in value):
            raise ValueError("all PubMed IDs must be numeric PMIDs")
        return list(dict.fromkeys(value))


class PubMedDetailsTool:
    name = "get_article_details"
    description = "Fetch PubMed article metadata and abstracts by PMID."
    input_model = PubMedDetailsInput

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        esummary_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
        efetch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.esummary_url = esummary_url
        self.efetch_url = efetch_url
        self.client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None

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
            summary_response = await self.client.get(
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
            abstract_response = await self.client.get(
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
            )
            for item in metadata
        ]
        return ToolResult[list[LiteratureArticle]](ok=True, data=articles, source="PubMed")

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
            await self.client.aclose()
