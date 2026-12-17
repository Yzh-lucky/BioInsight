import json
from datetime import UTC, date
from pathlib import Path

import httpx
import pytest

from bioinsight.config import Settings
from bioinsight.core.errors import ErrorCode
from bioinsight.tools.base import BaseTool, ToolContext
from bioinsight.tools.pubmed import PubMedSearchInput, PubMedSearchTool

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "pubmed_esearch.json"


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


def load_esearch_fixture() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def build_tool(
    settings: Settings,
    handler: httpx.MockTransport,
) -> tuple[PubMedSearchTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=handler)
    return PubMedSearchTool(settings, client=client), client


@pytest.mark.asyncio
async def test_search_literature_parses_pmids_and_sends_expected_request(
    settings: Settings,
) -> None:
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json=load_esearch_fixture())

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.search_literature(
            PubMedSearchInput(
                query="TP53 cancer",
                date_from=date(2026, 9, 1),
                date_to=date(2026, 11, 30),
                max_results=7,
                sort="pub_date_desc",
            ),
            ToolContext(trace_id="trace-1"),
        )

    assert isinstance(tool, BaseTool)
    assert result.ok is True
    assert result.source == "PubMed"
    assert result.data is not None
    assert result.data.pmids == ["12345678", "23456789"]
    assert result.data.count == 2
    assert result.retrieved_at.tzinfo is UTC

    assert len(captured_requests) == 1
    request = captured_requests[0]
    assert request.url.params["db"] == "pubmed"
    assert request.url.params["term"] == "TP53 cancer"
    assert request.url.params["retmax"] == "7"
    assert request.url.params["retmode"] == "json"
    assert request.url.params["sort"] == "pub date"
    assert request.url.params["datetype"] == "pdat"
    assert request.url.params["mindate"] == "2026/09/01"
    assert request.url.params["maxdate"] == "2026/11/30"
    assert request.url.params["tool"] == "bioinsight-test"
    assert request.url.params["email"] == "developer@example.com"
    assert request.url.params["api_key"] == "ncbi-secret"


@pytest.mark.asyncio
async def test_search_literature_sends_retstart_only_when_paging(settings: Settings) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={"esearchresult": {"count": "42", "idlist": ["12345678"]}},
        )

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        await tool.search_literature(
            PubMedSearchInput(query="TP53", max_results=10),
            ToolContext(trace_id="trace-page-1"),
        )
        await tool.search_literature(
            PubMedSearchInput(query="TP53", max_results=10, retstart=10),
            ToolContext(trace_id="trace-page-2"),
        )

    assert "retstart" not in captured[0].url.params
    assert captured[1].url.params["retstart"] == "10"
    assert captured[1].url.params["retmax"] == "10"


@pytest.mark.asyncio
async def test_search_literature_returns_empty_result(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"esearchresult": {"count": "0", "retmax": "0", "idlist": []}},
        )

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.search_literature(
            PubMedSearchInput(query="no such biomedical term"),
            ToolContext(trace_id="trace-empty"),
        )

    assert result.ok is True
    assert result.data is not None
    assert result.data.pmids == []
    assert result.data.count == 0


@pytest.mark.asyncio
async def test_search_literature_maps_429_to_rate_limited_error(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.search_literature(
            PubMedSearchInput(query="TP53"),
            ToolContext(trace_id="trace-429"),
        )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.code is ErrorCode.RATE_LIMITED
    assert result.error.retryable is True
    assert result.source == "PubMed"


@pytest.mark.asyncio
async def test_invalid_upstream_pmid_is_rejected(settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"esearchresult": {"count": "1", "retmax": "1", "idlist": ["not-a-pmid"]}},
        )

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.search_literature(
            PubMedSearchInput(query="TP53"),
            ToolContext(trace_id="trace-invalid-pmid"),
        )

    assert result.ok is False
    assert result.data is None
    assert result.error is not None
    assert result.error.code is ErrorCode.UPSTREAM_UNAVAILABLE
