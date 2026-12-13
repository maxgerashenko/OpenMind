"""Base crawler interface and text cleaning utilities."""

import asyncio
from abc import ABC, abstractmethod
import html
import random
import re
import time

from bs4 import BeautifulSoup
import httpx

from openmind.models import RawSignal, SourceType


def clean_html_text(raw_html: str) -> str:
    """Strip HTML tags and normalize whitespace."""
    if not raw_html:
        return ""
    text = BeautifulSoup(raw_html, "html.parser").get_text(separator=" ")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# Hosts whose published limit is slower than the default pace. Apple's iTunes Search / reviews
# endpoints allow about 20 calls a minute, so leave at least 3.5 s between calls (17 a minute at
# most, fewer with the random extra wait). This only ever slows requests down.
HOST_MIN_DELAY: dict[str, float] = {"itunes.apple.com": 3.5}


class PoliteClient(httpx.AsyncClient):
    """HTTP client that spaces out requests to the same host.

    Each request to a host waits until at least `delay` seconds (plus up to `jitter` random
    seconds) have passed since the previous request to that host. Different hosts do not wait
    for each other. Hosts in `host_delays` (default HOST_MIN_DELAY) wait at least that long even
    when `delay` is shorter. delay=0 turns all waiting off (tests).
    """

    def __init__(
        self, *args: object, delay: float = 1.0, jitter: float = 2.0,
        retries: int = 1, retry_wait: float = 5.0, host_delays: dict[str, float] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._retries = max(0, retries)
        self._retry_wait = max(0.0, retry_wait)
        self._delay = max(0.0, delay)
        self._jitter = max(0.0, jitter)
        self._host_delays = dict(HOST_MIN_DELAY if host_delays is None else host_delays)
        self._next_ok: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def send(self, request: httpx.Request, **kwargs: object) -> httpx.Response:
        if self._delay > 0:
            host = request.url.host
            # Reserve the next slot under the lock, then sleep outside it so other hosts go on.
            async with self._lock:
                now = time.monotonic()
                start = max(now, self._next_ok.get(host, 0.0))
                gap = max(self._delay, self._host_delays.get(host, 0.0))
                self._next_ok[host] = start + gap + random.uniform(0, self._jitter)
            wait = start - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
        # One retry with backoff for a dropped connection, a timeout or a 502/503/504. A 429/403
        # is NOT retried here: the pace logic in the pipeline slows that source down instead.
        for attempt in range(self._retries + 1):
            try:
                resp = await super().send(request, **kwargs)
            except (httpx.TransportError, httpx.TimeoutException):
                if attempt >= self._retries:
                    raise
            else:
                if resp.status_code not in (502, 503, 504) or attempt >= self._retries:
                    return resp
            await asyncio.sleep(self._retry_wait * (2 ** attempt) + random.uniform(0, 1))
        raise RuntimeError("unreachable")


class BaseCrawler(ABC):
    """Abstract base class for pain-point and trend crawlers."""

    source_type: SourceType

    def __init__(self, user_agent: str, timeout: float = 20.0) -> None:
        self.user_agent = user_agent
        self.timeout = timeout
        # Fetch problems from the latest crawl (HTTP 403, timeouts, ...). Crawlers keep going
        # after a failure, so this is how a failed source gets reported instead of hidden.
        self.errors: list[str] = []

    def note_error(self, exc: object) -> None:
        self.errors.append(str(exc)[:300] or exc.__class__.__name__)

    def _headers(self) -> dict[str, str]:
        return {"User-Agent": self.user_agent, "Accept": "application/json, text/html"}

    @abstractmethod
    async def crawl(
        self,
        client: httpx.AsyncClient,
        query: str,
        limit: int = 15,
        **kwargs: object,
    ) -> list[RawSignal]:
        """Fetch raw signals matching query from this source."""
