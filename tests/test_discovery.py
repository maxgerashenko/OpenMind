"""Tests for pain-point crawlers using mocked HTTP responses."""

import httpx
import pytest
import respx

from openmind.discovery import crawl_sources
from openmind.discovery.hackernews import HN_SEARCH_URL, HackerNewsCrawler
from openmind.discovery.reddit import RedditCrawler
from openmind.discovery.web import DDG_HTML_URL, RSSFeedCrawler, WebSearchCrawler
from openmind.models import CrawlRequest, SourceType


@pytest.mark.asyncio
@respx.mock
async def test_hackernews_crawler_parses_and_deduplicates():
    respx.get(HN_SEARCH_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "objectID": "101",
                        "title": "Ask HN: Why is B2B invoice reconciliation still manual?",
                        "story_text": "<p>We waste 6 hours/week in Excel.</p>",
                        "author": "founder1",
                        "points": 85,
                        "num_comments": 42,
                        "created_at_i": 1735689600,
                        "_tags": ["story", "ask_hn"],
                    },
                    {
                        "objectID": "101",
                        "title": "Duplicate entry",
                        "points": 85,
                        "_tags": ["story"],
                    },
                ]
            },
        )
    )
    crawler = HackerNewsCrawler(user_agent="TestBot/1.0")
    async with httpx.AsyncClient() as client:
        signals = await crawler.crawl(client, query="invoice reconciliation", limit=10)

    assert len(signals) == 1
    assert signals[0].source == SourceType.HACKER_NEWS
    assert signals[0].engagement_score == 85
    assert "6 hours/week in Excel" in signals[0].body


@pytest.mark.asyncio
@respx.mock
async def test_reddit_and_rss_and_web_crawlers():
    respx.get("https://www.reddit.com/r/SaaS/search.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "children": [
                        {
                            "data": {
                                "id": "rd1",
                                "title": "Frustrated with agency client onboarding tools",
                                "selftext": "We would happily pay $99/mo for a simpler portal.",
                                "permalink": "/r/SaaS/comments/rd1/frustrated/",
                                "subreddit": "SaaS",
                                "author": "agency_owner",
                                "score": 44,
                                "num_comments": 19,
                                "created_utc": 1735689600,
                            }
                        }
                    ]
                }
            },
        )
    )
    respx.post(DDG_HTML_URL).mock(
        return_value=httpx.Response(
            200,
            text="""
            <div class="result">
              <a class="result__a" href="https://example.com/onboarding-pain">Onboarding Pain Thread</a>
              <div class="result__snippet">Teams hate clunky client portals.</div>
            </div>
            """,
        )
    )
    respx.get("https://example.com/feed.xml").mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel>
              <item>
                <title>Client onboarding bottlenecks in 2026</title>
                <link>https://example.com/post-1</link>
                <description>Manual spreadsheet checklists slow down agencies.</description>
              </item>
            </channel></rss>""",
        )
    )

    req = CrawlRequest(
        query="client onboarding",
        sources=[SourceType.REDDIT, SourceType.WEB_SEARCH, SourceType.RSS],
        subreddits=["SaaS"],
        rss_urls=["https://example.com/feed.xml"],
        limit_per_source=5,
    )
    signals = await crawl_sources(req, user_agent="TestBot/1.0")
    sources_found = {s.source for s in signals}
    assert sources_found == {SourceType.REDDIT, SourceType.WEB_SEARCH, SourceType.RSS}
    assert len(signals) == 3

    # Verify individual classes are exported cleanly
    assert RedditCrawler.source_type == SourceType.REDDIT
    assert WebSearchCrawler.source_type == SourceType.WEB_SEARCH
    assert RSSFeedCrawler.source_type == SourceType.RSS
