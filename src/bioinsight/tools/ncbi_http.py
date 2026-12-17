"""NCBI E-utilities 的共享缓存与限流层。

四个工具都会打 eutils 接口，同一会话里重复查询同一个基因或 accession 很常见，
而不加节流时并发任务会一起把请求打到 NCBI 的每秒上限上。这里把两件事收敛到一处：
命中缓存不再发请求，未命中时先过全局限流器。
"""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

_DEFAULT_REQUEST_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


class NcbiRateLimiter:
    """保证两次请求之间至少间隔 1 / requests_per_second 秒。"""

    def __init__(
        self,
        requests_per_second: float,
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], object] | None = None,
    ) -> None:
        if requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        self._interval = 1.0 / requests_per_second
        self._lock = asyncio.Lock()
        self._next_at = 0.0
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep

    async def acquire(self) -> None:
        async with self._lock:
            now = self._clock()
            wait = self._next_at - now
            if wait > 0:
                await self._sleep(wait)
                now = self._clock()
            self._next_at = now + self._interval


@dataclass(frozen=True)
class _CachedResponse:
    status_code: int
    content: bytes
    content_type: str | None
    url: str
    stored_at: float


class NcbiResponseCache:
    """按 URL + 查询参数缓存成功的 GET 响应；ttl 为 0 时整体关闭。"""

    def __init__(
        self,
        ttl_seconds: float,
        *,
        max_entries: int = 256,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock or time.monotonic
        self._entries: OrderedDict[str, _CachedResponse] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.ttl_seconds > 0 and self.max_entries > 0

    def get(self, key: str) -> httpx.Response | None:
        if not self.enabled:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self._clock() - entry.stored_at > self.ttl_seconds:
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return self._build_response(entry)

    def put(self, key: str, response: httpx.Response) -> None:
        if not self.enabled:
            return
        self._entries[key] = _CachedResponse(
            status_code=response.status_code,
            content=response.content,
            content_type=response.headers.get("content-type"),
            url=str(response.request.url) if response.request is not None else _DEFAULT_REQUEST_URL,
            stored_at=self._clock(),
        )
        self._entries.move_to_end(key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    @staticmethod
    def _build_response(entry: _CachedResponse) -> httpx.Response:
        headers = {"content-type": entry.content_type} if entry.content_type else {}
        return httpx.Response(
            entry.status_code,
            content=entry.content,
            headers=headers,
            request=httpx.Request("GET", entry.url),
        )

    @staticmethod
    def key(url: str, params: Mapping[str, str] | None) -> str:
        """api_key 只影响配额，不影响结果，因此不进入缓存键。"""

        if not params:
            return url
        parts = [
            f"{name}={value}"
            for name, value in sorted(params.items())
            if name != "api_key"
        ]
        return f"{url}?{'&'.join(parts)}"


class NcbiFetcher:
    """工具统一走这里的 get：先查缓存，再限流，最后才真正发请求。"""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        limiter: NcbiRateLimiter | None = None,
        cache: NcbiResponseCache | None = None,
    ) -> None:
        self.client = client
        self.limiter = limiter
        self.cache = cache

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        key = NcbiResponseCache.key(url, params)
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                return cached

        if self.limiter is not None:
            await self.limiter.acquire()

        response = await self.client.get(url, params=params)
        if self.cache is not None and 200 <= response.status_code < 300:
            self.cache.put(key, response)
        return response

    async def aclose(self) -> None:
        await self.client.aclose()


__all__ = ["NcbiFetcher", "NcbiRateLimiter", "NcbiResponseCache"]
