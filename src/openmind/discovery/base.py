"""Base crawler interface and text cleaning utilities."""

from abc import ABC, abstractmethod
import asyncio
import html
import os
import random
import re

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


class BaseCrawler(ABC):
    """Abstract base class for pain-point and trend crawlers."""

    source_type: SourceType

    def __init__(self, user_agent: str, timeout: float = 20.0) -> None:
        self.user_agent = user_agent
        self.timeout = timeout
        # Fetch problems from the latest crawl (HTTP 403, timeouts, ...). Crawlers keep going
        # after a failure, so this is how a failed source gets reported instead of hidden.
        self.errors: list[str] = []

    async def polite_delay(self) -> None:
        """Pause between repeated requests to the same site (seconds from OPENMIND_REQUEST_DELAY, default 2)."""
        try:
            base = float(os.environ.get("OPENMIND_REQUEST_DELAY", "2"))
        except ValueError:
            base = 2.0
        if base > 0:
            await asyncio.sleep(base + random.uniform(0, base / 2))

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
