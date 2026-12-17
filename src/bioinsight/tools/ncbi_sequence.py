import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import SequenceType
from bioinsight.domain.models import SequenceArtifact, ToolResult
from bioinsight.domain.models import ToolError as ToolErrorPayload
from bioinsight.storage.artifacts import ArtifactStore
from bioinsight.tools.base import ToolContext
from bioinsight.tools.ncbi_gene import SupportedSpecies
from bioinsight.tools.ncbi_http import NcbiFetcher

_ACCESSION_PATTERN = re.compile(r"^[A-Z]{2}_\d+\.\d+$")
_VARIANT_1_PATTERN = re.compile(r"\btranscript variant 1\b", re.IGNORECASE)
_FASTA_SEQUENCE_PATTERN = re.compile(r"^[A-Za-z*.-]+$")
# 发现步骤的检索式：基因 ID + RefSeq 来源 + 分子类型，一次限定到候选记录
_SEARCH_TERMS: dict[SequenceType, str] = {
    SequenceType.CDNA: "{gene_id}[gene] AND srcdb_refseq[prop] AND biomol_mrna[prop]",
    SequenceType.GENOMIC: "{gene_id}[gene] AND srcdb_refseq[prop] AND biomol_genomic[prop]",
    SequenceType.PROTEIN: "{gene_id}[gene] AND srcdb_refseq[prop]",
}
_SUMMARY_DB: dict[SequenceType, str] = {
    SequenceType.CDNA: "nuccore",
    SequenceType.GENOMIC: "nuccore",
    SequenceType.PROTEIN: "protein",
}
_ACCESSION_PREFIXES: dict[SequenceType, tuple[str, ...]] = {
    SequenceType.CDNA: ("NM_",),
    SequenceType.GENOMIC: ("NG_",),
    SequenceType.PROTEIN: ("NP_",),
}
_SOURCE_URL_TEMPLATE: dict[SequenceType, str] = {
    SequenceType.CDNA: "https://www.ncbi.nlm.nih.gov/nuccore/{accession}",
    SequenceType.GENOMIC: "https://www.ncbi.nlm.nih.gov/nuccore/{accession}",
    SequenceType.PROTEIN: "https://www.ncbi.nlm.nih.gov/protein/{accession}",
}
_MAX_TRANSCRIPT_CANDIDATES = 100


class NCBISequenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gene_id: str = Field(min_length=1, pattern=r"^\d+$")
    species: SupportedSpecies = "human"
    sequence_type: SequenceType = SequenceType.CDNA
    format: Literal["fasta"] = "fasta"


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
    description = (
        "Fetch a RefSeq FASTA for a gene as cdna (NM_), genomic (NG_) or protein (NP_) "
        "and store it as an artifact."
    )
    input_model = NCBISequenceInput

    def __init__(
        self,
        settings: Settings,
        *,
        artifact_store: ArtifactStore | None = None,
        client: httpx.AsyncClient | None = None,
        fetcher: NcbiFetcher | None = None,
        esearch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        esummary_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
        efetch_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        timeout_seconds: float = 30.0,
    ) -> None:
        self.settings = settings
        self.artifact_store = artifact_store or ArtifactStore(settings.artifact_dir)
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
        sequence_type = arguments.sequence_type
        summary_db = _SUMMARY_DB[sequence_type]
        try:
            # ELink 的 gene→nuccore 链接接口已不再返回 linksetdbs，发现步骤改用 ESearch
            search_payload = await self._get_json(
                self.esearch_url,
                {
                    "db": summary_db,
                    "term": _SEARCH_TERMS[sequence_type].format(gene_id=arguments.gene_id),
                    "retmax": str(_MAX_TRANSCRIPT_CANDIDATES),
                    "retmode": "json",
                    **self._credentials(),
                },
            )
            record_ids = self._parse_search_ids(search_payload)
            if not record_ids:
                return self._failure(
                    ErrorCode.NOT_FOUND,
                    self._not_found_message(sequence_type),
                    suggestions=[
                        "确认 Gene ID 是否正确",
                        "用 resolve_gene 重新解析基因后再取序列",
                        "可以改用 cdna / genomic / protein 中的其他类型重试",
                    ],
                )

            summary_payload = await self._get_json(
                self.esummary_url,
                {
                    "db": summary_db,
                    "id": ",".join(record_ids),
                    "retmode": "json",
                    **self._credentials(),
                },
            )
            candidates = self._parse_candidates(
                summary_payload,
                record_ids,
                _ACCESSION_PREFIXES[sequence_type],
            )
            selected = self._select_candidate(candidates, sequence_type)

            fasta_text = await self._get_text(
                self.efetch_url,
                {
                    "db": summary_db,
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
                sequence_type=sequence_type,
                species=arguments.species,
                length=sequence_length,
                artifact_path=metadata.path,
                source_url=_SOURCE_URL_TEMPLATE[sequence_type].format(
                    accession=selected.accession
                ),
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

    @staticmethod
    def _not_found_message(sequence_type: SequenceType) -> str:
        return {
            SequenceType.CDNA: "No RefSeq mRNA transcript was found for the gene",
            SequenceType.GENOMIC: "No RefSeq gene-region (NG_) record was found for the gene",
            SequenceType.PROTEIN: "No RefSeq protein (NP_) record was found for the gene",
        }[sequence_type]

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
            response = await self.fetcher.get(url, params=params)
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
    def _parse_search_ids(payload: dict[str, Any]) -> list[str]:
        """读取 ESearch 返回的 nuccore UID 列表。

        检索式已经限定 RefSeq mRNA，所以 idlist 就是候选转录本；结构缺失或 id
        非数字属于上游响应异常，直接报 UPSTREAM_UNAVAILABLE 而不是「没有转录本」。
        """

        result = payload.get("esearchresult")
        if not isinstance(result, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI ESearch response is missing esearchresult",
            )
        raw_ids = result.get("idlist")
        if not isinstance(raw_ids, list):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI ESearch response contains an invalid id list",
            )
        ids = [str(value) for value in raw_ids]
        if any(value.isdigit() is False for value in ids):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI ESearch response contains invalid nuccore IDs",
            )
        return list(dict.fromkeys(ids))

    @staticmethod
    def _parse_candidates(
        payload: dict[str, Any],
        record_ids: list[str],
        prefixes: tuple[str, ...],
    ) -> list[_TranscriptCandidate]:
        result = payload.get("result")
        if not isinstance(result, dict):
            raise _RequestFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "NCBI sequence summary is missing result",
            )
        candidates: list[_TranscriptCandidate] = []
        for record_id in record_ids:
            entry = result.get(record_id)
            if not isinstance(entry, dict):
                continue
            accession = entry.get("accessionversion")
            title = entry.get("title")
            if not isinstance(accession, str) or not isinstance(title, str):
                continue
            if _ACCESSION_PATTERN.fullmatch(accession) is None:
                continue
            if not accession.startswith(prefixes):
                continue
            candidates.append(
                _TranscriptCandidate(
                    nuccore_id=record_id,
                    accession=accession,
                    title=title.strip(),
                )
            )
        return candidates

    @staticmethod
    def _select_candidate(
        candidates: list[_TranscriptCandidate],
        sequence_type: SequenceType,
    ) -> _TranscriptCandidate:
        if not candidates:
            raise _RequestFailure(
                ErrorCode.NOT_FOUND,
                f"No curated RefSeq {sequence_type.value} record was found",
            )

        if sequence_type is not SequenceType.CDNA:
            # 基因组/蛋白按 ESearch 的相关性顺序取第一条，避免在无明确版本号时反复澄清
            return candidates[0]

        variant_1_candidates = [
            candidate for candidate in candidates if _VARIANT_1_PATTERN.search(candidate.title)
        ]
        if variant_1_candidates:
            return min(variant_1_candidates, key=_accession_sort_key)
        if len(candidates) == 1:
            return candidates[0]

        suggestions = [f"{candidate.accession}: {candidate.title}" for candidate in candidates]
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
            await self.fetcher.aclose()


def _accession_sort_key(candidate: _TranscriptCandidate) -> tuple[int, int]:
    match = re.fullmatch(r"[A-Z]{2}_(\d+)\.(\d+)", candidate.accession)
    if match is None:
        return (10**12, 10**12)
    return (int(match.group(1)), int(match.group(2)))
