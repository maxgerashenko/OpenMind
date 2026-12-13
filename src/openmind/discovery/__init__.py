"""Discovery coordinator that fans out across selected crawlers and deduplicates."""

import asyncio
from collections.abc import Iterable

import httpx

from openmind.discovery.base import BaseCrawler, PoliteClient
from openmind.discovery.directories import BuildInPublicCrawler, YCombinatorCrawler
from openmind.discovery.hackernews import HackerNewsCrawler
from openmind.discovery.marketplaces import (
    AppAcquireCrawler,
    BusinessesForSaleCrawler,
    BuyMicroStartupsCrawler,
    EmpireFlippersCrawler,
    MicronsCrawler,
)
from openmind.discovery.trustmrr import TrustMRRCrawler
from openmind.discovery.reddit import RedditCrawler
from openmind.discovery.reviews import AppleReviewsCrawler, WordPressReviewsCrawler
from openmind.discovery.web import PodcastCrawler, RSSFeedCrawler, WebSearchCrawler
from openmind.models import CrawlRequest, RawSignal, SourceType


def build_crawlers(
    user_agent: str,
    timeout: float = 20.0,
    reddit_client_id: str = "",
    reddit_client_secret: str = "",
    reddit_user_agent: str = "",
    trustmrr_api_key: str = "",
) -> dict[SourceType, BaseCrawler]:
    """Instantiate default crawler implementations keyed by SourceType."""
    return {
        SourceType.HACKER_NEWS: HackerNewsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.REDDIT: RedditCrawler(
            user_agent=reddit_user_agent or user_agent,
            timeout=timeout,
            client_id=reddit_client_id,
            client_secret=reddit_client_secret,
        ),
        SourceType.WEB_SEARCH: WebSearchCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.RSS: RSSFeedCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.PODCAST: PodcastCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.APPLE_REVIEWS: AppleReviewsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.WORDPRESS_REVIEWS: WordPressReviewsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.EMPIRE_FLIPPERS: EmpireFlippersCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.BUSINESSES_FOR_SALE: BusinessesForSaleCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.TRUSTMRR: TrustMRRCrawler(user_agent=user_agent, timeout=timeout, api_key=trustmrr_api_key),
        SourceType.MICRONS: MicronsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.BUY_MICRO_STARTUPS: BuyMicroStartupsCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.APP_ACQUIRE: AppAcquireCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.Y_COMBINATOR: YCombinatorCrawler(user_agent=user_agent, timeout=timeout),
        SourceType.BUILD_IN_PUBLIC: BuildInPublicCrawler(user_agent=user_agent, timeout=timeout),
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


async def crawl_sources_with_report(
    request: CrawlRequest,
    user_agent: str,
    timeout: float = 20.0,
    crawlers: dict[SourceType, BaseCrawler] | None = None,
    reddit_client_id: str = "",
    reddit_client_secret: str = "",
    reddit_user_agent: str = "",
    trustmrr_api_key: str = "",
    request_delay: float = 1.0,
    request_jitter: float | None = None,
) -> tuple[list[RawSignal], list[dict[str, object]]]:
    """Crawl all requested sources; return deduplicated signals plus a per-source outcome.

    Outcome rows: {source_id, status, signal_count, error, returned, dated, engaged}. Status is `ok`, `partial` (signals
    came back but some requests failed), `empty` (no error, no signals) or `failed`.
    """
    active_crawlers = crawlers or build_crawlers(
        user_agent=user_agent,
        timeout=timeout,
        reddit_client_id=reddit_client_id,
        reddit_client_secret=reddit_client_secret,
        reddit_user_agent=reddit_user_agent,
        trustmrr_api_key=trustmrr_api_key,
    )

    used: list[tuple[SourceType, BaseCrawler]] = []
    async with PoliteClient(delay=request_delay, **({} if request_jitter is None else {"jitter": request_jitter})) as client:
        tasks = []
        for source in request.sources:
            crawler = active_crawlers.get(source)
            if crawler is None:
                continue
            if hasattr(crawler, "errors"):
                crawler.errors = []
            used.append((source, crawler))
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
    raised: dict[SourceType, str] = {}
    for (source, _), batch in zip(used, batches):
        if isinstance(batch, list):
            collected.extend(batch)
        else:
            raised[source] = str(batch)[:300] or batch.__class__.__name__
    signals = deduplicate_signals(collected)

    counts: dict[str, int] = {}
    dated: dict[str, int] = {}
    engaged: dict[str, int] = {}
    for sig in signals:
        k = sig.source.value
        counts[k] = counts.get(k, 0) + 1
        dated[k] = dated.get(k, 0) + (1 if sig.published_at else 0)
        engaged[k] = engaged.get(k, 0) + (1 if (sig.engagement_score or sig.comment_count) else 0)
    report: list[dict[str, object]] = []
    for source, crawler in used:
        errors = list(getattr(crawler, "errors", []) or [])
        if source in raised:
            errors.append(raised[source])
        n = counts.get(source.value, 0)
        if n and errors:
            status = "partial"
        elif n:
            status = "ok"
        elif errors:
            status = "failed"
        else:
            status = "empty"
        report.append(
            {"source_id": source.value, "status": status, "signal_count": n, "error": "; ".join(errors)[:500],
             # health flags, measured on what the source returned before any filtering
             "returned": n, "dated": dated.get(source.value, 0), "engaged": engaged.get(source.value, 0),
             # where a paged source should start next time (None for sources without a page cursor)
             "next_cursor": getattr(crawler, "next_cursor", None)}
        )
    return signals, report


async def crawl_sources(
    request: CrawlRequest,
    user_agent: str,
    timeout: float = 20.0,
    crawlers: dict[SourceType, BaseCrawler] | None = None,
    **reddit_options: str,
) -> list[RawSignal]:
    """Run all requested source crawlers concurrently and return deduplicated signals."""
    signals, _ = await crawl_sources_with_report(request, user_agent, timeout, crawlers, **reddit_options)
    return signals
