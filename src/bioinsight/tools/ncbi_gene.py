import re
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.models import GeneRecord, ToolResult
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.tools.base import ToolContext

type SupportedSpecies = Literal["human", "mouse"]

SPECIES_ORGANISMS: dict[SupportedSpecies, str] = {
    "human": "Homo sapiens",
    "mouse": "Mus musculus",
}
_GENE_ID_PATTERN = re.compile(r"^\d+$")


class NCBIGeneInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gene_symbol: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    species: SupportedSpecies = "human"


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
    description = "Resolve a gene symbol and species to an NCBI Gene record."
    input_model = NCBIGeneInput

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        esearch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        esummary_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.settings = settings
        self.esearch_url = esearch_url
        self.esummary_url = esummary_url
        self.client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None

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
            search_payload = await self._get_json(
                self.esearch_url,
                {
                    **self._base_params(),
                    "term": (
                        f"{arguments.gene_symbol}[Gene Name] AND "
                        f"{SPECIES_ORGANISMS[arguments.species]}[Organism]"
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
            record = self._parse_gene_record(summary_payload, gene_id, arguments.species)
            if record is None:
                return self._failure(ErrorCode.NOT_FOUND, "No matching gene was found")
            return ToolResult[GeneRecord](ok=True, data=record, source="NCBI")
        except _RequestFailure as exc:
            return self._failure(
                exc.code,
                exc.message,
                suggestions=exc.suggestions,
            )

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
        try:
            response = await self.client.get(url, params=params)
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
            await self.client.aclose()


def _parse_aliases(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    aliases = [alias.strip() for alias in value.split(",")]
    return list(dict.fromkeys(alias for alias in aliases if alias))
