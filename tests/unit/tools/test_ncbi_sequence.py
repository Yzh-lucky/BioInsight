import hashlib
import json
from datetime import UTC
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
from pydantic import ValidationError

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.domain.enums import SequenceType
from bioinsight.domain.models import SequenceArtifact
from bioinsight.storage.artifacts import ArtifactStore
from bioinsight.tools.base import BaseTool, ToolContext
from bioinsight.tools.ncbi_sequence import NCBISequenceInput, NCBISequenceTool

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="llm-secret",
        ncbi_api_key="ncbi-secret",
        ncbi_email="developer@example.com",
        ncbi_tool="bioinsight-test",
    )


@pytest.fixture
def artifact_store() -> ArtifactStore:
    project_root = Path(__file__).resolve().parents[3]
    with TemporaryDirectory(dir=project_root) as temp_dir:
        yield ArtifactStore(Path(temp_dir) / "artifacts")


def load_search_fixture() -> dict[str, object]:
    return json.loads((FIXTURES / "ncbi_nuccore_esearch.json").read_text(encoding="utf-8"))


def load_fasta_fixture() -> str:
    return (FIXTURES / "ncbi_sequence.fasta").read_text(encoding="utf-8")


def transcript_summary(variant_1: bool = True) -> dict[str, object]:
    return {
        "result": {
            "uids": ["1808862652", "1889514023", "2246031143"],
            "1808862652": {
                "uid": "1808862652",
                "accessionversion": "NM_000546.6",
                "title": (
                    "Homo sapiens tumor protein p53 (TP53), transcript variant 1, mRNA"
                    if variant_1
                    else "Homo sapiens tumor protein p53 (TP53), transcript variant 2, mRNA"
                ),
                "slen": 24,
            },
            "1889514023": {
                "uid": "1889514023",
                "accessionversion": "NM_001276760.3",
                "title": (
                    "Homo sapiens tumor protein p53 (TP53), transcript variant 1, mRNA"
                    if variant_1
                    else "Homo sapiens tumor protein p53 (TP53), transcript variant 2, mRNA"
                ),
                "slen": 24,
            },
            "2246031143": {
                "uid": "2246031143",
                "accessionversion": "NM_001407264.1",
                "title": "Homo sapiens tumor protein p53 (TP53), transcript variant 10, mRNA",
                "slen": 24,
            },
        }
    }


def build_tool(
    settings: Settings,
    artifact_store: ArtifactStore,
    handler: httpx.MockTransport,
) -> tuple[NCBISequenceTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=handler)
    return (
        NCBISequenceTool(settings, artifact_store=artifact_store, client=client),
        client,
    )


@pytest.mark.asyncio
async def test_get_sequence_selects_variant_1_and_saves_artifact(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    captured_requests: list[httpx.Request] = []
    fasta = load_fasta_fixture()

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json=load_search_fixture())
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=transcript_summary())
        if request.url.path.endswith("/efetch.fcgi"):
            return httpx.Response(200, text=fasta)
        return httpx.Response(404)

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human"),
            ToolContext(trace_id="trace-sequence"),
        )

    assert isinstance(tool, BaseTool)
    assert result.ok is True
    assert result.source == "NCBI"
    assert result.data is not None
    article = result.data
    assert isinstance(article, SequenceArtifact)
    assert article.accession == "NM_000546.6"
    assert article.sequence_type is SequenceType.CDNA
    assert article.species == "human"
    expected_sequence = "".join(fasta.splitlines()[1:])
    assert article.length == len(expected_sequence)
    assert article.source_url == "https://www.ncbi.nlm.nih.gov/nuccore/NM_000546.6"
    assert article.retrieved_at.tzinfo is UTC
    assert article.artifact_path.read_text(encoding="utf-8") == fasta
    assert article.checksum == f"sha256:{hashlib.sha256(fasta.encode()).hexdigest()}"
    assert "sequence" not in SequenceArtifact.model_fields
    assert "sequence_text" not in SequenceArtifact.model_fields

    search_request = next(
        request for request in captured_requests if request.url.path.endswith("/esearch.fcgi")
    )
    esummary_request = next(
        request for request in captured_requests if request.url.path.endswith("/esummary.fcgi")
    )
    efetch_request = next(
        request for request in captured_requests if request.url.path.endswith("/efetch.fcgi")
    )
    assert search_request.url.params["db"] == "nuccore"
    assert search_request.url.params["term"] == (
        "7157[gene] AND srcdb_refseq[prop] AND biomol_mrna[prop]"
    )
    assert search_request.url.params["retmax"] == "100"
    assert esummary_request.url.params["id"] == "1808862652,1889514023,2246031143"
    assert efetch_request.url.params["id"] == "NM_000546.6"
    assert efetch_request.url.params["rettype"] == "fasta"
    assert efetch_request.url.params["retmode"] == "text"
    for request in (search_request, esummary_request, efetch_request):
        assert request.url.params["tool"] == "bioinsight-test"
        assert request.url.params["email"] == "developer@example.com"
        assert request.url.params["api_key"] == "ncbi-secret"


@pytest.mark.asyncio
async def test_multiple_transcripts_without_variant_1_are_ambiguous(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json=load_search_fixture())
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=transcript_summary(variant_1=False))
        return httpx.Response(404)

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human"),
            ToolContext(trace_id="trace-ambiguous"),
        )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.code is ErrorCode.AMBIGUOUS_ENTITY
    assert result.error.retryable is False
    assert any("NM_000546.6" in suggestion for suggestion in result.error.suggestions)
    assert any("NM_001276760.3" in suggestion for suggestion in result.error.suggestions)


@pytest.mark.asyncio
async def test_sequence_download_failure_returns_error_without_artifact(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json=load_search_fixture())
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=transcript_summary())
        if request.url.path.endswith("/efetch.fcgi"):
            return httpx.Response(503, text="service unavailable")
        return httpx.Response(404)

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human"),
            ToolContext(trace_id="trace-download-failure"),
        )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.code is ErrorCode.UPSTREAM_UNAVAILABLE
    assert list(artifact_store.root.rglob("*")) == []


@pytest.mark.asyncio
async def test_empty_search_result_returns_not_found(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200,
            json={"esearchresult": {"count": "0", "idlist": []}},
        )

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human"),
            ToolContext(trace_id="trace-no-transcript"),
        )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.NOT_FOUND
    assert result.error.retryable is False
    assert "RefSeq mRNA" in result.error.message
    assert result.error.suggestions
    assert [request.url.path for request in captured_requests] == ["/entrez/eutils/esearch.fcgi"]
    assert list(artifact_store.root.rglob("*")) == []


@pytest.mark.asyncio
async def test_malformed_search_response_is_upstream_unavailable(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"header": {"type": "esearch"}})

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human"),
            ToolContext(trace_id="trace-bad-search"),
        )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.UPSTREAM_UNAVAILABLE
    assert result.error.retryable is True


def test_invalid_gene_id_is_rejected() -> None:
    with pytest.raises(ValidationError):
        NCBISequenceInput(gene_id="not-a-gene-id")


def genomic_summary() -> dict[str, object]:
    return {
        "result": {
            "uids": ["12345"],
            "12345": {
                "uid": "12345",
                "accessionversion": "NG_017013.2",
                "title": "Homo sapiens tumor protein p53 (TP53), RefSeqGene on chromosome 17",
                "slen": 32772,
            },
        }
    }


def protein_summary() -> dict[str, object]:
    return {
        "result": {
            "uids": ["999"],
            "999": {
                "uid": "999",
                "accessionversion": "NP_000537.3",
                "title": "cellular tumor antigen p53 isoform a [Homo sapiens]",
                "slen": 393,
            },
        }
    }


@pytest.mark.asyncio
async def test_genomic_sequence_uses_ng_records(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["12345"]}})
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=genomic_summary())
        return httpx.Response(200, text=">NG_017013.2 Homo sapiens TP53\nACGTACGT\n")

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human", sequence_type="genomic"),
            ToolContext(trace_id="trace-genomic"),
        )

    assert result.ok is True
    assert result.data is not None
    assert result.data.accession == "NG_017013.2"
    assert result.data.sequence_type is SequenceType.GENOMIC
    assert result.data.length == 8
    assert result.data.source_url == "https://www.ncbi.nlm.nih.gov/nuccore/NG_017013.2"
    search_request = next(
        request for request in captured if request.url.path.endswith("/esearch.fcgi")
    )
    assert search_request.url.params["db"] == "nuccore"
    assert search_request.url.params["term"] == (
        "7157[gene] AND srcdb_refseq[prop] AND biomol_genomic[prop]"
    )


@pytest.mark.asyncio
async def test_protein_sequence_queries_protein_database(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["999"]}})
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=protein_summary())
        return httpx.Response(200, text=">NP_000537.3 cellular tumor antigen p53\nMEEPQSDPSV\n")

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human", sequence_type="protein"),
            ToolContext(trace_id="trace-protein"),
        )

    assert result.ok is True
    assert result.data is not None
    assert result.data.accession == "NP_000537.3"
    assert result.data.sequence_type is SequenceType.PROTEIN
    assert result.data.source_url == "https://www.ncbi.nlm.nih.gov/protein/NP_000537.3"
    search_request = next(
        request for request in captured if request.url.path.endswith("/esearch.fcgi")
    )
    assert search_request.url.params["db"] == "protein"


@pytest.mark.asyncio
async def test_genomic_without_gene_region_record_reports_not_found(
    settings: Settings,
    artifact_store: ArtifactStore,
) -> None:
    """只有染色体级 NC_ 记录时不拉整条染色体，直接给出可行动的失败说明。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["777"]}})
        return httpx.Response(
            200,
            json={
                "result": {
                    "uids": ["777"],
                    "777": {
                        "uid": "777",
                        "accessionversion": "NC_000017.11",
                        "title": "Homo sapiens chromosome 17, GRCh38.p14 Primary Assembly",
                    },
                }
            },
        )

    tool, client = build_tool(settings, artifact_store, httpx.MockTransport(handler))
    async with client:
        result = await tool.get_sequence(
            NCBISequenceInput(gene_id="7157", species="human", sequence_type="genomic"),
            ToolContext(trace_id="trace-genomic-missing"),
        )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.NOT_FOUND
    assert "genomic" in result.error.message
