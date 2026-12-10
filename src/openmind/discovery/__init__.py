"""Discovery coordinator that fans out across selected crawlers and deduplicates."""

import asyncio
from collections.abc import Iterable

import httpx

from openmind.discovery.base import BaseCrawler
from openmind.discovery.hackernews import HackerNewsCrawler
from openmind.discovery.marketplaces import (
    BusinessesForSaleCrawler,
    BuyMicroStartupsCrawler,
    EmpireFlippersCrawler,
    MicronsCrawler,
)
from openmind.discovery.reddit import RedditCrawler
from openmind.discovery.web import PodcastCrawler, RSSFeedCrawler, WebSearchCrawler
from openmind.models import CrawlRequest, RawSignal, SourceType


def build_crawlers(user_agent: str, timeout: float = 20.0) -> dict[SourceType, BaseCrawler]:
    """Instantiate default crawler implementations keyed by SourceType."""
    return {
        SourceType.HACKER_NEWS: HackerNewsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.REDDIT: RedditCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.WEB_SEARCH: WebSearchCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.RSS: RSSFeedCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.PODCAST: PodcastCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.EMPIRE_FLIPPERS: EmpireFlippersCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.BUSINESSES_FOR_SALE: BusinessesForSaleCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.MICRONS: MicronsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.BUY_MICRO_STARTUPS: BuyMicroStartupsCrawler(user_agent=user_agent, timeout=timeout),
    }


def deduplicate_signals(signals: Iterable[RawSignal]) -> list[RawSignal]:
    """Deduplicate signals by (source, external_id) and normalized URL."""
    seen_keys: set[tuple[str, str]] = set()
    seen_urls: set[str] = set()
    unique: list[RawSignal] = []

    for sig in signals:
        key = (sig.source.value, sig.external_id)
        norm_url = sig.url.rstrip("/").lower()
        if key in seen_keys or (norm_url and norm_url in seen_urls):
            continue
        seen_keys.add(key)
        if norm_url:
            seen_urls.add(norm_url)
        unique.append(sig)

    unique.sort(key=lambda s: (s.engagement_score, s.comment_count), reverse=True)
    return unique


async def crawl_sources(
    request: CrawlRequest,
    user_agent: str,
    timeout: float = 20.0,
    crawlers: dict[SourceType, BaseCrawler] | None = None,
) -> list[RawSignal]:
    """Run all requested source crawlers concurrently and return deduplicated signals."""
    active_crawlers = crawlers or build_crawlers(user_agent=user_agent, timeout=timeout)

    async with httpx.AsyncClient() as client:
        tasks = []
        for source in request.sources:
            crawler = active_crawlers.get(source)
            if crawler is None:
                continue
            tasks.append(
                crawler.crawl(
                    client=client,
                    query=request.query,
                    limit=request.limit_per_source,
                    subreddits=request.subreddits,
                    rss_urls=request.rss_urls,
                    config=request.source_config.get(source.value, {}),
                )
            )
        batches = await asyncio.gather(*tasks, return_exceptions=True)

    collected: list[RawSignal] = []
    for batch in batches:
        if isinstance(batch, list):
            collected.extend(batch)
    return deduplicate_signals(collected)
