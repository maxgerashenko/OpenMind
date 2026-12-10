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
    respx.post("https://www.reddit.com/api/v1/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 86400})
    )
    respx.get("https://oauth.reddit.com/r/SaaS/search").mock(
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
    signals = await crawl_sources(
        req, user_agent="TestBot/1.0", reddit_client_id="cid", reddit_client_secret="sec"
    )
    sources_found = {s.source for s in signals}
    assert sources_found == {SourceType.REDDIT, SourceType.WEB_SEARCH, SourceType.RSS}
    assert len(signals) == 3

    # Verify individual classes are exported cleanly
    assert RedditCrawler.source_type == SourceType.REDDIT
    assert WebSearchCrawler.source_type == SourceType.WEB_SEARCH
    assert RSSFeedCrawler.source_type == SourceType.RSS


def _reddit_req():
    return CrawlRequest(
        query="onboarding", sources=[SourceType.REDDIT], subreddits=["SaaS"], limit_per_source=5
    )


@pytest.mark.asyncio
@respx.mock
async def test_reddit_without_credentials_reports_not_connected():
    from openmind.discovery import crawl_sources_with_report

    token = respx.post("https://www.reddit.com/api/v1/access_token")
    signals, report = await crawl_sources_with_report(_reddit_req(), user_agent="T/1")
    assert signals == [] and not token.called
    assert report[0]["status"] == "failed"
    assert "not connected" in report[0]["error"]


@pytest.mark.asyncio
@respx.mock
async def test_reddit_oauth_sends_bearer_and_basic_auth():
    from openmind.discovery import crawl_sources_with_report

    token = respx.post("https://www.reddit.com/api/v1/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok"})
    )
    search = respx.get("https://oauth.reddit.com/r/SaaS/search").mock(
        return_value=httpx.Response(
            200,
            headers={"x-ratelimit-remaining": "90"},
            json={"data": {"children": [{"data": {"id": "a1", "title": "t", "permalink": "/r/SaaS/comments/a1/t/", "subreddit": "SaaS", "score": 3}}]}},
        )
    )
    signals, report = await crawl_sources_with_report(
        _reddit_req(), user_agent="T/1", reddit_client_id="cid", reddit_client_secret="sec",
        reddit_user_agent="script:openmind-discovery:0.1 (by /u/x)",
    )
    assert [s.external_id for s in signals] == ["a1"]
    assert report[0]["status"] == "ok"
    assert token.calls[0].request.headers["authorization"].startswith("Basic ")
    req = search.calls[0].request
    assert req.headers["authorization"] == "bearer tok"
    assert req.headers["user-agent"].startswith("script:openmind-discovery")


@pytest.mark.asyncio
@respx.mock
async def test_reddit_bad_credentials_and_rate_limit_are_reported():
    from openmind.discovery import crawl_sources_with_report

    respx.post("https://www.reddit.com/api/v1/access_token").mock(return_value=httpx.Response(401))
    _, report = await crawl_sources_with_report(
        _reddit_req(), user_agent="T/1", reddit_client_id="cid", reddit_client_secret="bad"
    )
    assert report[0]["status"] == "failed" and "sign-in failed" in report[0]["error"]

    respx.post("https://www.reddit.com/api/v1/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok"})
    )
    respx.get("https://oauth.reddit.com/r/SaaS/search").mock(return_value=httpx.Response(429))
    _, report = await crawl_sources_with_report(
        _reddit_req(), user_agent="T/1", reddit_client_id="cid", reddit_client_secret="sec"
    )
    assert report[0]["status"] == "failed" and "429" in report[0]["error"]
