import re
from datetime import date
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.domain.models import ToolResult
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
