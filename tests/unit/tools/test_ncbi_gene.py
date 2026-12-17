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


_ARTICLE_XML = """<?xml version="1.0" ?>
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation>
      <Article>
        <ArticleTitle>TP53 and BRCA1 mutations in cholangiocarcinoma</ArticleTitle>
        <Abstract>
          <AbstractText Label="BACKGROUND">DNA was extracted from 40 tumours.</AbstractText>
          <AbstractText Label="RESULTS">TP53 mutations were frequent.</AbstractText>
        </Abstract>
      </Article>
    </MedlineCitation>
  </PubmedArticle>
</PubmedArticleSet>
"""


def build_article_handler(
    captured: list[httpx.Request],
    *,
    gene_ids: list[str],
    summaries: dict[str, str],
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path.endswith("/efetch.fcgi"):
            return httpx.Response(200, text=_ARTICLE_XML)
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(
                200,
                json={"esearchresult": {"count": str(len(gene_ids)), "idlist": gene_ids}},
            )
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        gene_id: {"name": name}
                        for gene_id, name in summaries.items()
                    }
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_resolve_gene_from_article_picks_first_matching_symbol(
    settings: Settings,
) -> None:
    captured: list[httpx.Request] = []
    handler = build_article_handler(
        captured,
        gene_ids=["7157", "672"],
        summaries={"7157": "TP53", "672": "BRCA1"},
    )

    tool, client = build_tool(settings, handler)
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(from_pmid="12345678", species="human"),
            ToolContext(trace_id="trace-article"),
        )

    assert result.ok is True
    assert result.data is not None
    assert result.data.gene_id == "7157"
    assert result.data.official_symbol == "TP53"

    esearch_request = next(
        request for request in captured if request.url.path.endswith("/esearch.fcgi")
    )
    term = esearch_request.url.params["term"]
    assert "TP53[Gene Name]" in term
    assert "BRCA1[Gene Name]" in term
    assert "Homo sapiens[Organism]" in term
    assert "DNA[Gene Name]" not in term


@pytest.mark.asyncio
async def test_resolve_gene_from_article_reports_ambiguity(settings: Settings) -> None:
    captured: list[httpx.Request] = []
    handler = build_article_handler(
        captured,
        gene_ids=["111", "222"],
        summaries={"111": "NOT_A_CANDIDATE", "222": "ALSO_NOT"},
    )

    tool, client = build_tool(settings, handler)
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(from_pmid="12345678", species="human"),
            ToolContext(trace_id="trace-article-ambiguous"),
        )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.AMBIGUOUS_ENTITY


@pytest.mark.asyncio
async def test_resolve_gene_from_article_without_symbols_returns_not_found(
    settings: Settings,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=(
                "<PubmedArticleSet><PubmedArticle><MedlineCitation><Article>"
                "<ArticleTitle>DNA and RNA quality control</ArticleTitle>"
                "<Abstract><AbstractText>PCR was repeated three times.</AbstractText></Abstract>"
                "</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
            ),
        )

    tool, client = build_tool(settings, httpx.MockTransport(handler))
    async with client:
        result = await tool.resolve_gene(
            NCBIGeneInput(from_pmid="12345678", species="mouse"),
            ToolContext(trace_id="trace-article-empty"),
        )

    assert result.ok is False
    assert result.error is not None
    assert result.error.code is ErrorCode.NOT_FOUND
    assert "没有出现可识别的基因符号" in result.error.message


def test_gene_input_requires_exactly_one_source() -> None:
    with pytest.raises(ValueError):
        NCBIGeneInput(species="human")
    with pytest.raises(ValueError):
        NCBIGeneInput(gene_symbol="TP53", from_pmid="12345678", species="human")
