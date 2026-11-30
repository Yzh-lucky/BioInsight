import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import SequenceType
from bioinsight.domain.models import SequenceArtifact, ToolResult
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.storage.artifacts import ArtifactStore
from bioinsight.tools.base import ToolContext
from bioinsight.tools.ncbi_gene import SupportedSpecies

_ACCESSION_PATTERN = re.compile(r"^[A-Z]{2}_\d+\.\d+$")
_VARIANT_1_PATTERN = re.compile(r"\btranscript variant 1\b", re.IGNORECASE)
_FASTA_SEQUENCE_PATTERN = re.compile(r"^[A-Za-z*.-]+$")


class NCBISequenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gene_id: str = Field(min_length=1, pattern=r"^\d+$")
    species: SupportedSpecies = "human"
    sequence_type: SequenceType = SequenceType.CDNA
    format: Literal["fasta"] = "fasta"

    @field_validator("sequence_type")
    @classmethod
    def validate_sequence_type(cls, value: SequenceType) -> SequenceType:
        if value is not SequenceType.CDNA:
            raise ValueError("only cDNA RefSeq transcripts are supported")
        return value


@dataclass(frozen=True)
class _TranscriptCandidate:
    nuccore_id: str
    accession: str
    title: str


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


class NCBISequenceTool:
    name = "get_sequence"
    description = "Fetch a RefSeq transcript FASTA and store it as an artifact."
    input_model = NCBISequenceInput

    def __init__(
        self,
        settings: Settings,
        *,
        artifact_store: ArtifactStore | None = None,
        client: httpx.AsyncClient | None = None,
        elink_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
        esummary_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
        efetch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        timeout_seconds: float = 30.0,
    ) -> None:
        self.settings = settings
        self.artifact_store = artifact_store or ArtifactStore(settings.artifact_dir)
        self.elink_url = elink_url
        self.esummary_url = esummary_url
        self.efetch_url = efetch_url
        self.client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None

    async def run(
        self,
        arguments: NCBISequenceInput,
        context: ToolContext,
    ) -> ToolResult[SequenceArtifact]:
        return await self.get_sequence(arguments, context)

    async def get_sequence(
        self,
        arguments: NCBISequenceInput,
        context: ToolContext,
    ) -> ToolResult[SequenceArtifact]:
        del context
        try:
            link_payload = await self._get_json(
                self.elink_url,
                {
                    "dbfrom": "gene",
                    "db": "nuccore",
                    "id": arguments.gene_id,
                    "linkname": "gene_nuccore_refseqrna",
                    "retmode": "json",
                    **self._credentials(),
                },
            )
            nuccore_ids = self._parse_link_ids(link_payload)
            if not nuccore_ids:
                return self._failure(
                    ErrorCode.NOT_FOUND,
                    "No RefSeq transcript links were found for the gene",
                )

            summary_payload = await self._get_json(
                self.esummary_url,
                {
                    "db": "nuccore",
                    "id": ",".join(nuccore_ids),
                    "retmode": "json",
                    **self._credentials(),
                },
            )
            candidates = self._parse_candidates(summary_payload, nuccore_ids)
            selected = self._select_transcript(candidates)

            fasta_text = await self._get_text(
                self.efetch_url,
                {
                    "db": "nuccore",
                    "id": selected.accession,
                    "rettype": "fasta",
                    "retmode": "text",
                    **self._credentials(),
                },
            )
            sequence_length = self._sequence_length(fasta_text)
            metadata = self.artifact_store.save_bytes(
                f"sequences/{selected.accession}.fasta",
                fasta_text.encode("utf-8"),
            )
            artifact = SequenceArtifact(
                accession=selected.accession,
                sequence_type=SequenceType.CDNA,
                species=arguments.species,
                length=sequence_length,
                artifact_path=metadata.path,
                source_url=f"https://www.ncbi.nlm.nih.gov/nuccore/{selected.accession}",
                checksum=metadata.checksum,
                retrieved_at=metadata.modified_at,
            )
            return ToolResult[SequenceArtifact](ok=True, data=artifact, source="NCBI")
        except _RequestFailure as exc:
            return self._failure(
                exc.code,
                exc.message,
                suggestions=exc.suggestions,
            )

    def _credentials(self) -> dict[str, str]:
        params = {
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
                "NCBI sequence service returned invalid JSON",
            ) from exc
        if not isinstance(payload, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence service returned an invalid response",
            )
        return payload

    async def _get_text(self, url: str, params: dict[str, str]) -> str:
        response = await self._get_response(url, params)
        if not response.text.strip():
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence service returned an empty FASTA response",
            )
        return response.text

    async def _get_response(self, url: str, params: dict[str, str]) -> httpx.Response:
        try:
            response = await self.client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise _RequestFailure(ErrorCode.TIMEOUT, "NCBI sequence request timed out") from exc
        except httpx.RequestError as exc:
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence request failed",
            ) from exc

        if response.status_code == 429:
            raise _RequestFailure(
                ErrorCode.RATE_LIMITED,
                "NCBI rate limit exceeded",
                suggestions=["Retry after a short delay"],
            )
        if response.status_code >= 500:
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence service is unavailable",
            )
        if response.status_code == 404:
            raise _RequestFailure(ErrorCode.NOT_FOUND, "NCBI sequence endpoint was not found")
        if response.status_code >= 400:
            raise _RequestFailure(ErrorCode.INVALID_ARGUMENT, "NCBI rejected the sequence request")
        return response

    @staticmethod
    def _parse_link_ids(payload: dict[str, Any]) -> list[str]:
        linksets = payload.get("linksets")
        if not isinstance(linksets, list):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI ELink response is missing linksets",
            )
        ids: list[str] = []
        for linkset in linksets:
            if not isinstance(linkset, dict):
                continue
            linksetdbs = linkset.get("linksetdbs")
            if not isinstance(linksetdbs, list):
                continue
            for linkdb in linksetdbs:
                if not isinstance(linkdb, dict):
                    continue
                if linkdb.get("linkname") != "gene_nuccore_refseqrna":
                    continue
                raw_links = linkdb.get("links", [])
                if not isinstance(raw_links, list):
                    continue
                ids.extend(str(link_id) for link_id in raw_links)
        if any(value.isdigit() is False for value in ids):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI ELink response contains invalid nuccore IDs",
            )
        return list(dict.fromkeys(ids))

    @staticmethod
    def _parse_candidates(
        payload: dict[str, Any],
        nuccore_ids: list[str],
    ) -> list[_TranscriptCandidate]:
        result = payload.get("result")
        if not isinstance(result, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI nuccore summary is missing result",
            )
        candidates: list[_TranscriptCandidate] = []
        for nuccore_id in nuccore_ids:
            entry = result.get(nuccore_id)
            if not isinstance(entry, dict):
                continue
            accession = entry.get("accessionversion")
            title = entry.get("title")
            if not isinstance(accession, str) or not isinstance(title, str):
                continue
            if _ACCESSION_PATTERN.fullmatch(accession) is None:
                continue
            candidates.append(
                _TranscriptCandidate(
                    nuccore_id=nuccore_id,
                    accession=accession,
                    title=title.strip(),
                )
            )
        return candidates

    @staticmethod
    def _select_transcript(candidates: list[_TranscriptCandidate]) -> _TranscriptCandidate:
        mrna_candidates = [
            candidate for candidate in candidates if candidate.accession.startswith("NM_")
        ]
        if not mrna_candidates:
            raise _RequestFailure(
                ErrorCode.NOT_FOUND,
                "No curated RefSeq mRNA transcript was found",
            )

        variant_1_candidates = [
            candidate for candidate in mrna_candidates if _VARIANT_1_PATTERN.search(candidate.title)
        ]
        if variant_1_candidates:
            return min(variant_1_candidates, key=_accession_sort_key)
        if len(mrna_candidates) == 1:
            return mrna_candidates[0]

        suggestions = [f"{candidate.accession}: {candidate.title}" for candidate in mrna_candidates]
        raise _RequestFailure(
            ErrorCode.AMBIGUOUS_ENTITY,
            "Canonical RefSeq transcript could not be determined",
            suggestions=suggestions,
        )

    @staticmethod
    def _sequence_length(fasta_text: str) -> int:
        lines = [line.strip() for line in fasta_text.splitlines()]
        if not lines or not lines[0].startswith(">") or not lines[0][1:].strip():
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence response is not valid FASTA",
            )
        if any(line.startswith(">") for line in lines[1:]):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence response contains multiple FASTA records",
            )
        sequence = "".join(line for line in lines[1:] if line)
        if _FASTA_SEQUENCE_PATTERN.fullmatch(sequence) is None:
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence response contains invalid residues",
            )
        return len(sequence)

    @staticmethod
    def _failure(
        code: ErrorCode,
        message: str,
        *,
        suggestions: list[str] | None = None,
    ) -> ToolResult[SequenceArtifact]:
        return ToolResult[SequenceArtifact](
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


def _accession_sort_key(candidate: _TranscriptCandidate) -> tuple[int, int]:
    match = re.fullmatch(r"[A-Z]{2}_(\d+)\.(\d+)", candidate.accession)
    if match is None:
        return (10**12, 10**12)
    return (int(match.group(1)), int(match.group(2)))
