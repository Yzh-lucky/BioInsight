import json
from pathlib import Path

import httpx
import pytest

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.tools.base import BaseTool, ToolContext
from bioinsight.tools.ncbi_gene import NCBIGeneInput, NCBIGeneTool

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


def load_search_fixture() -> dict[str, object]:
    return json.loads((FIXTURES / "ncbi_gene_search.json").read_text(encoding="utf-8"))


def load_summary_fixture() -> dict[str, object]:
    return json.loads((FIXTURES / "ncbi_gene_summary.json").read_text(encoding="utf-8"))


def build_tool(
    settings: Settings,
    handler: httpx.MockTransport,
) -> tuple[NCBIGeneTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=handler)
    return NCBIGeneTool(settings, client=client), client


@pytest.mark.asyncio
async def test_resolve_human_tp53(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json=load_search_fixture())
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=load_summary_fixture())
        return httpx.Response(404)

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(gene_symbol="TP53", species="human"),
            ToolContext(trace_id="trace-human"),
        )

    assert isinstance(tool, BaseTool)
    assert result.ok is True
    assert result.source == "NCBI"
    assert result.data is not None
    assert result.data.gene_id == "7157"
    assert result.data.official_symbol == "TP53"
    assert result.data.species == "human"
    assert result.data.aliases == ["P53", "BCC7", "LFS1", "TRP53"]
    assert result.data.source_url == "https://www.ncbi.nlm.nih.gov/gene/7157"

    esearch_request = next(
        request for request in captured_requests if request.url.path.endswith("/esearch.fcgi")
    )
    esummary_request = next(
        request for request in captured_requests if request.url.path.endswith("/esummary.fcgi")
    )
    assert esearch_request.url.params["db"] == "gene"
    assert esearch_request.url.params["term"] == "TP53[Gene Name] AND Homo sapiens[Organism]"
    assert esearch_request.url.params["retmax"] == "10"
    assert esummary_request.url.params["id"] == "7157"
    for request in (esearch_request, esummary_request):
        assert request.url.params["tool"] == "bioinsight-test"
        assert request.url.params["email"] == "developer@example.com"
        assert request.url.params["api_key"] == "ncbi-secret"


@pytest.mark.asyncio
async def test_resolve_mouse_trp53(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []
    search_payload = {"esearchresult": {"count": "1", "retmax": "1", "idlist": ["22059"]}}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json=search_payload)
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=load_summary_fixture())
        return httpx.Response(404)

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(gene_symbol="Trp53", species="mouse"),
            ToolContext(trace_id="trace-mouse"),
        )

    assert result.ok is True
    assert result.data is not None
    assert result.data.gene_id == "22059"
    assert result.data.official_symbol == "Trp53"
    assert result.data.species == "mouse"
    assert result.data.aliases == ["P53", "Tp53", "bbl", "bfy"]
    esearch_request = next(
        request for request in captured_requests if request.url.path.endswith("/esearch.fcgi")
    )
    esummary_request = next(
        request for request in captured_requests if request.url.path.endswith("/esummary.fcgi")
    )
    assert esearch_request.url.params["term"] == "Trp53[Gene Name] AND Mus musculus[Organism]"
    assert esummary_request.url.params["id"] == "22059"


@pytest.mark.asyncio
async def test_unknown_gene_returns_not_found(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(
            200,
            json={"esearchresult": {"count": "0", "retmax": "0", "idlist": []}},
        )

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(gene_symbol="TP5X", species="human"),
            ToolContext(trace_id="trace-missing"),
        )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.code is ErrorCode.NOT_FOUND
    assert len(captured_requests) == 1


@pytest.mark.asyncio
async def test_multiple_candidates_return_ambiguous_entity(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []
    search_payload = {"esearchresult": {"count": "2", "retmax": "2", "idlist": ["7157", "22059"]}}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json=search_payload)
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=load_summary_fixture())
        return httpx.Response(404)

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(gene_symbol="P53", species="human"),
            ToolContext(trace_id="trace-ambiguous"),
        )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.code is ErrorCode.AMBIGUOUS_ENTITY
    assert result.error.retryable is False
    assert "7157: TP53" in result.error.suggestions
    assert "22059: Trp53" in result.error.suggestions


@pytest.mark.asyncio
async def test_empty_search_results_return_not_found(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "esearchresult": {
                    "count": "0",
                    "retmax": "0",
                    "idlist": [],
                    "warninglist": {"QuotedPhraseNotFound": ["unknown"]},
                }
            },
        )

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(gene_symbol="UNKNOWN_GENE", species="human"),
            ToolContext(trace_id="trace-empty"),
        )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.NOT_FOUND
