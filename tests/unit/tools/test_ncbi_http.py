import httpx
import pytest

from bioinsight.config import Settings
from bioinsight.tools.base import ToolContext
from bioinsight.tools.ncbi_http import NcbiFetcher, NcbiRateLimiter, NcbiResponseCache
from bioinsight.tools.pubmed import PubMedSearchInput, PubMedSearchTool

_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://api.example.test/v1",
        llm_model="deepseek-v4-flash",
        llm_api_key="llm-secret",
        ncbi_email="developer@example.com",
    )


@pytest.mark.asyncio
async def test_rate_limiter_spaces_consecutive_requests() -> None:
    clock = FakeClock()
    limiter = NcbiRateLimiter(2.0, clock=clock, sleep=clock.sleep)

    await limiter.acquire()
    assert clock.now == pytest.approx(0.0)

    await limiter.acquire()
    assert clock.now == pytest.approx(0.5)

    await limiter.acquire()
    assert clock.now == pytest.approx(1.0)


def test_rate_limiter_rejects_non_positive_rate() -> None:
    with pytest.raises(ValueError):
        NcbiRateLimiter(0)


@pytest.mark.asyncio
async def test_cache_hit_skips_the_second_network_call() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"esearchresult": {"idlist": ["1"]}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fetcher = NcbiFetcher(client, cache=NcbiResponseCache(60))
    params = {"term": "TP53", "retmode": "json"}

    first = await fetcher.get(_ESEARCH_URL, params=params)
    second = await fetcher.get(_ESEARCH_URL, params=params)

    assert len(calls) == 1
    assert first.json() == second.json() == {"esearchresult": {"idlist": ["1"]}}
    assert second.status_code == 200
    await client.aclose()


@pytest.mark.asyncio
async def test_cache_expires_after_ttl() -> None:
    clock = FakeClock()
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"value": len(calls)})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fetcher = NcbiFetcher(client, cache=NcbiResponseCache(60, clock=clock))
    params = {"term": "TP53"}

    await fetcher.get(_ESEARCH_URL, params=params)
    clock.now = 61.0
    refreshed = await fetcher.get(_ESEARCH_URL, params=params)

    assert len(calls) == 2
    assert refreshed.json() == {"value": 2}
    await client.aclose()


@pytest.mark.asyncio
async def test_failed_responses_are_not_cached() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(503, text="unavailable")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fetcher = NcbiFetcher(client, cache=NcbiResponseCache(60))

    await fetcher.get(_ESEARCH_URL, params={"term": "TP53"})
    await fetcher.get(_ESEARCH_URL, params={"term": "TP53"})

    assert len(calls) == 2
    await client.aclose()


def test_cache_key_ignores_api_key_and_param_order() -> None:
    left = NcbiResponseCache.key(_ESEARCH_URL, {"term": "TP53", "api_key": "a"})
    right = NcbiResponseCache.key(_ESEARCH_URL, {"api_key": "b", "term": "TP53"})

    assert left == right
    assert "api_key" not in left


@pytest.mark.asyncio
async def test_fetcher_without_cache_or_limiter_still_works() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fetcher = NcbiFetcher(client)

    await fetcher.get(_ESEARCH_URL, params={"term": "TP53"})
    await fetcher.get(_ESEARCH_URL, params={"term": "TP53"})

    assert len(calls) == 2
    await client.aclose()


@pytest.mark.asyncio
async def test_pubmed_search_reuses_cached_payload(settings: Settings) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "esearchresult": {
                    "count": "1",
                    "idlist": ["12345678"],
                }
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tool = PubMedSearchTool(
        settings,
        fetcher=NcbiFetcher(client, cache=NcbiResponseCache(600)),
    )
    context = ToolContext(trace_id="trace-cache")

    first = await tool.search_literature(PubMedSearchInput(query="TP53 cancer"), context)
    second = await tool.search_literature(PubMedSearchInput(query="TP53 cancer"), context)

    assert first.ok is True
    assert second.ok is True
    assert second.data is not None
    assert second.data.pmids == ["12345678"]
    assert len(calls) == 1
    await client.aclose()
