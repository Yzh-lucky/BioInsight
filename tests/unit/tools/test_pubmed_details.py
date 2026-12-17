import json
from datetime import UTC, date
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from bioinsight.config import Settings
from bioinsight.tools.base import BaseTool, ToolContext
from bioinsight.tools.pubmed import PubMedDetailsInput, PubMedDetailsTool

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


def build_handler(captured_requests: list[httpx.Request]) -> httpx.MockTransport:
    esummary = json.loads((FIXTURES / "pubmed_esummary.json").read_text(encoding="utf-8"))
    efetch = (FIXTURES / "pubmed_efetch.xml").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=esummary)
        if request.url.path.endswith("/efetch.fcgi"):
            return httpx.Response(200, text=efetch)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def build_tool(
    settings: Settings,
    transport: httpx.MockTransport,
) -> tuple[PubMedDetailsTool, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=transport)
    return PubMedDetailsTool(settings, client=client), client


@pytest.mark.asyncio
async def test_get_single_article_details(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []
    tool, client = build_tool(settings, build_handler(captured_requests))

    async with client:
        result = await tool.get_article_details(
            PubMedDetailsInput(pmids=["12345678"]),
            ToolContext(trace_id="trace-single"),
        )

    assert isinstance(tool, BaseTool)
    assert result.ok is True
    assert result.source == "PubMed"
    assert result.retrieved_at.tzinfo is UTC
    assert result.data is not None
    assert len(result.data) == 1

    article = result.data[0]
    assert article.pmid == "12345678"
    assert article.title == "TP53 in cancer"
    assert article.journal == "Nature"
    assert article.publication_date == date(2026, 11, 20)
    assert article.doi == "10.1000/test"
    assert article.abstract_available is True
    assert article.abstract is not None
    assert "TP53 is a tumor suppressor." in article.abstract
    assert "Loss of TP53 function promotes cancer." in article.abstract
    assert article.source_url == "https://pubmed.ncbi.nlm.nih.gov/12345678/"
    # 「Journal Article」是泛类型，只保留有信息量的证据类型
    assert article.publication_types == ["Randomized Controlled Trial"]

    esummary_request = next(
        request for request in captured_requests if request.url.path.endswith("/esummary.fcgi")
    )
    efetch_request = next(
        request for request in captured_requests if request.url.path.endswith("/efetch.fcgi")
    )
    assert esummary_request.url.params["id"] == "12345678"
    assert esummary_request.url.params["retmode"] == "json"
    assert efetch_request.url.params["id"] == "12345678"
    assert efetch_request.url.params["retmode"] == "xml"
    assert efetch_request.url.params["rettype"] == "abstract"
    for request in (esummary_request, efetch_request):
        assert request.url.params["tool"] == "bioinsight-test"
        assert request.url.params["email"] == "developer@example.com"
        assert request.url.params["api_key"] == "ncbi-secret"


@pytest.mark.asyncio
async def test_get_multiple_articles_preserves_order_and_missing_abstract(
    settings: Settings,
) -> None:
    captured_requests: list[httpx.Request] = []
    tool, client = build_tool(settings, build_handler(captured_requests))

    async with client:
        result = await tool.get_article_details(
            PubMedDetailsInput(pmids=["23456789", "12345678"]),
            ToolContext(trace_id="trace-multi"),
        )

    assert result.ok is True
    assert result.data is not None
    assert [article.pmid for article in result.data] == ["23456789", "12345678"]

    missing_abstract = result.data[0]
    assert missing_abstract.journal == "Journal of Cancer Research"
    assert missing_abstract.publication_date == date(2025, 1, 1)
    assert missing_abstract.doi == "10.1000/second"
    assert missing_abstract.abstract is None
    assert missing_abstract.abstract_available is False

    assert result.data[1].abstract_available is True
    efetch_request = next(
        request for request in captured_requests if request.url.path.endswith("/efetch.fcgi")
    )
    assert efetch_request.url.params["id"] == "23456789,12345678"


@pytest.mark.asyncio
async def test_invalid_pmid_is_rejected_before_request(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []
    tool, client = build_tool(settings, build_handler(captured_requests))

    with pytest.raises(ValidationError):
        PubMedDetailsInput(pmids=["not-a-pmid"])

    async with client:
        assert captured_requests == []

    assert tool.name == "get_article_details"


@pytest.mark.asyncio
async def test_unknown_pmid_is_not_returned(settings: Settings) -> None:
    captured_requests: list[httpx.Request] = []
    tool, client = build_tool(settings, build_handler(captured_requests))

    async with client:
        result = await tool.get_article_details(
            PubMedDetailsInput(pmids=["12345678", "99999999"]),
            ToolContext(trace_id="trace-unknown"),
        )

    assert result.ok is True
    assert result.data is not None
    assert [article.pmid for article in result.data] == ["12345678"]

_PMC_XML = """<?xml version="1.0" ?>
<pmc-articleset>
  <article>
    <front>
      <article-meta>
        <article-id pub-id-type="pmc">PMC10088355</article-id>
      </article-meta>
    </front>
    <body>
      <sec><title>Methods</title><p>We enrolled 40 patients with cholangiocarcinoma.</p></sec>
      <sec><title>Results</title><p>TP53 was mutated in 22 samples.</p></sec>
    </body>
  </article>
</pmc-articleset>
"""


def build_full_text_handler(captured: list[httpx.Request]) -> httpx.MockTransport:
    esummary = json.loads((FIXTURES / "pubmed_esummary.json").read_text(encoding="utf-8"))
    efetch = (FIXTURES / "pubmed_efetch.xml").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if "idconv" in request.url.path:
            return httpx.Response(
                200,
                json={"records": [{"pmid": "12345678", "pmcid": "PMC10088355"}]},
            )
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(200, json=esummary)
        if request.url.path.endswith("/efetch.fcgi"):
            if request.url.params.get("db") == "pmc":
                return httpx.Response(200, text=_PMC_XML)
            return httpx.Response(200, text=efetch)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_full_text_is_skipped_by_default(settings: Settings) -> None:
    captured: list[httpx.Request] = []
    tool, client = build_tool(settings, build_full_text_handler(captured))

    async with client:
        result = await tool.get_article_details(
            PubMedDetailsInput(pmids=["12345678"]),
            ToolContext(trace_id="trace-no-full-text"),
        )

    assert result.ok is True
    assert result.data is not None
    assert result.data[0].full_text_sections == []
    assert not any("idconv" in request.url.path for request in captured)


@pytest.mark.asyncio
async def test_full_text_sections_are_attached_when_requested(settings: Settings) -> None:
    captured: list[httpx.Request] = []
    tool, client = build_tool(settings, build_full_text_handler(captured))

    async with client:
        result = await tool.get_article_details(
            PubMedDetailsInput(pmids=["12345678"], include_full_text=True),
            ToolContext(trace_id="trace-full-text"),
        )

    assert result.ok is True
    assert result.data is not None
    article = result.data[0]
    assert article.pmcid == "PMC10088355"
    assert [section.title for section in article.full_text_sections] == ["Methods", "Results"]
    assert "40 patients" in article.full_text_sections[0].text
    pmc_request = next(
        request
        for request in captured
        if request.url.path.endswith("/efetch.fcgi") and request.url.params.get("db") == "pmc"
    )
    assert pmc_request.url.params["id"] == "PMC10088355"
