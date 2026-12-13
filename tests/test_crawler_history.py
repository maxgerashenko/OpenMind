"""Podcast dates + archive, Empire Flippers sold history, Apple pacing."""

import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from openmind.config import Settings
from openmind.discovery import base
from openmind.discovery.base import HOST_MIN_DELAY, PoliteClient
from openmind.discovery.marketplaces import EmpireFlippersCrawler
from openmind.discovery.reviews import AppleReviewsCrawler
from openmind.discovery.web import PodcastCrawler, RSSFeedCrawler
from openmind.models import CrawlRequest, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.storage.db import Database, idea_key

NOW = datetime.now(timezone.utc)
FEED = "https://pod.test/rss"


def _feed(days_ago: list[float | None]) -> str:
    items = ""
    for i, d in enumerate(days_ago):
        date = f"<pubDate>{format_datetime(NOW - timedelta(days=d))}</pubDate>" if d is not None else ""
        items += (f"<item><title>Episode {i}</title><link>https://pod.test/e{i}</link>{date}"
                  f"<description>&lt;p&gt;Founder talk {i}&lt;/p&gt;</description></item>")
    return f'<?xml version="1.0" encoding="UTF-8"?><rss><channel><title>Pod</title>{items}</channel></rss>'


def _client(handler):
    return PoliteClient(transport=httpx.MockTransport(handler), delay=0, retries=0)


def _crawl(crawler, handler, **kwargs):
    async def go():
        async with _client(handler) as client:
            return await crawler.crawl(client, "q", **kwargs)
    return asyncio.run(go())


def _pod_handler(days):
    return lambda req: httpx.Response(200, text=_feed(days))


# --- podcast --------------------------------------------------------------------------------

def test_rss_reads_pubdate_and_atom_dates():
    atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Post</title>'
            '<link href="https://a.test/1"/><updated>2026-11-02T10:00:00Z</updated></entry></feed>')
    out = _crawl(RSSFeedCrawler("ua"), lambda r: httpx.Response(200, text=atom), rss_urls=[FEED])
    assert out[0].published_at == datetime(2026, 11, 2, 10, tzinfo=timezone.utc)
    out = _crawl(RSSFeedCrawler("ua"), _pod_handler([2]), rss_urls=[FEED])
    assert abs((NOW - out[0].published_at).days - 2) <= 1


def test_podcast_first_read_keeps_three_years_not_fifteen():
    days = list(range(1, 41)) + [1200, 3000, None]  # 40 recent, 2 older than 3 years, 1 undated
    crawler = PodcastCrawler("ua")
    out = _crawl(crawler, _pod_handler(days), config={"rss_urls": [FEED], "since": NOW.isoformat()})
    assert len(out) == 41  # more than the old 15; the two old episodes are left out
    assert all(s.source == SourceType.PODCAST and s.metadata["signal_kind"] == "interview" for s in out)
    assert sum(1 for s in out if s.published_at) == 40
    assert crawler.next_cursor == 1  # archive read: the pipeline stores this


def test_podcast_later_runs_take_only_new_episodes():
    since = (NOW - timedelta(days=5)).isoformat()
    crawler = PodcastCrawler("ua")
    out = _crawl(crawler, _pod_handler([1, 3, 6, 30]), config={"rss_urls": [FEED], "since": since, "cursor": 1})
    assert [s.title for s in out] == ["Episode 0", "Episode 1"]


def test_podcast_cap_and_failed_feed():
    crawler = PodcastCrawler("ua")
    out = _crawl(crawler, _pod_handler(list(range(1, 11))), config={"rss_urls": [FEED], "max_episodes": 4})
    assert [s.title for s in out] == [f"Episode {i}" for i in range(4)] and "left out" in crawler.errors[0]
    failed = PodcastCrawler("ua")
    assert _crawl(failed, lambda r: httpx.Response(503), config={"rss_urls": [FEED]}) == []
    assert failed.next_cursor is None and failed.errors  # a failed read does not mark the archive as read


def test_pipeline_stores_archive_once_then_only_new(tmp_path):
    db = Database(tmp_path / "t.db")
    db.set_setting("last_crawl:podcast", (NOW - timedelta(days=1)).isoformat())  # crawled before this change
    state = {"days": [2, 9, 16, 400]}

    def run():
        # A fresh client per run; the crawler is the real one.
        crawler = PodcastCrawler("ua")
        real = crawler.crawl

        async def crawl(client, query, limit=15, **kwargs):
            async with _client(_pod_handler(state["days"])) as mock:
                return await real(mock, query, limit, **kwargs)

        crawler.crawl = crawl
        req = CrawlRequest(query="invoicing", sources=[SourceType.PODCAST],
                           source_config={"podcast": {"rss_urls": [FEED]}})
        r = asyncio.run(run_discovery_pipeline(req, db, Settings(), llm_client=None,
                                               crawlers={SourceType.PODCAST: crawler}))
        return {x["source_id"]: x for x in db.get_run_sources(r.id)}["podcast"]

    first = run()
    assert first["signal_count"] == 4 and first["dated"] == 4  # older than the last crawl, still stored
    assert db.get_setting("page_cursor:podcast") == "1"
    second = run()
    assert second["signal_count"] == 0 and second["status"] != "silent"


# --- Empire Flippers ------------------------------------------------------------------------

def _ef_row(i, status, mon="SaaS"):
    return {"listing_number": i, "listing_status": status, "niches": [{"niche": "Business"}],
            "monetizations": [{"monetization": mon}], "listing_price": 250000,
            "average_annual_net_profit": 80000, "average_monthly_gross_revenue": 12000,
            "average_annual_gross_revenue": 144000, "annual_listing_multiple": None, "summary": "a tool",
            "first_listed_at": "2022-06-13T13:45:01.104Z", "created_at": "2022-04-25T14:52:46.790Z",
            "days_on_marketplace": 159}


def _ef_handler(calls, sold_pages=3, fail_sold_page=None):
    def handler(req):
        status, page = req.url.params["listing_status"], int(req.url.params["page"])
        calls.append((status, page))
        if status == "For Sale":
            return httpx.Response(200, json={"data": {"listings": [_ef_row(1, "For Sale")], "pages": 1}})
        if page == fail_sold_page:
            return httpx.Response(429)
        rows = [_ef_row(100 + page, "Sold"), _ef_row(200 + page, "Sold", "Amazon FBA")]
        return httpx.Response(200, json={"data": {"listings": rows, "pages": sold_pages}})
    return handler


def test_empire_flippers_sold_history_with_dates():
    calls: list = []
    crawler = EmpireFlippersCrawler("ua")
    out = _crawl(crawler, _ef_handler(calls), config={"sold_pages_per_run": 2})
    assert calls == [("For Sale", 1), ("Sold", 1), ("Sold", 2)]
    assert [s.metadata["listing_status"] for s in out] == ["for_sale", "sold", "sold"]  # Amazon FBA dropped
    sold = out[1]
    assert "(sold)" in sold.title and sold.metadata["asking_price"] == 250000.0
    assert sold.published_at == datetime(2022, 6, 13, 13, 45, 1, 104000, tzinfo=timezone.utc)
    assert sold.metadata["days_on_marketplace"] == 159 and sold.metadata["signal_kind"] == "listing"
    assert crawler.next_cursor == 3


def test_empire_flippers_sold_continues_wraps_and_keeps_cursor_on_failure():
    calls: list = []
    crawler = EmpireFlippersCrawler("ua")
    _crawl(crawler, _ef_handler(calls), config={"sold_pages_per_run": 2, "cursor": 3})
    assert calls[1:] == [("Sold", 3)] and crawler.next_cursor == 1  # last page: start over next time

    calls = []
    blocked = EmpireFlippersCrawler("ua")
    out = _crawl(blocked, _ef_handler(calls, fail_sold_page=2), config={"cursor": 2})
    assert calls[1:] == [("Sold", 2)]  # stops at the refused page, no retry, no pushing on
    assert blocked.next_cursor is None and "429" in blocked.errors[0] and len(out) == 1

    calls = []
    off = EmpireFlippersCrawler("ua")
    _crawl(off, _ef_handler(calls), config={"sold_pages_per_run": 0})
    assert calls == [("For Sale", 1)]


def test_a_listing_that_sells_is_stored_again_as_sold():
    c = EmpireFlippersCrawler("ua")
    live = c.parse_api({"data": {"listings": [_ef_row(7, "For Sale")]}}, "q")[0]
    sold = c.parse_api({"data": {"listings": [_ef_row(7, "Sold")]}}, "q", status="Sold")[0]
    assert live.url == sold.url and live.external_id != sold.external_id


def test_pipeline_keeps_old_dated_listings_and_stores_the_cursor(tmp_path):
    db = Database(tmp_path / "t.db")
    db.set_setting("last_crawl:empireflippers", NOW.isoformat())
    crawler = EmpireFlippersCrawler("ua")
    real = crawler.crawl

    async def crawl(client, query, limit=15, **kwargs):
        async with _client(_ef_handler([])) as mock:
            return await real(mock, query, limit, **kwargs)

    crawler.crawl = crawl
    req = CrawlRequest(query="invoicing", sources=[SourceType.EMPIRE_FLIPPERS],
                       source_config={"empireflippers": {"sold_pages_per_run": 1}})
    run = asyncio.run(run_discovery_pipeline(req, db, Settings(), llm_client=None,
                                             crawlers={SourceType.EMPIRE_FLIPPERS: crawler}))
    row = {x["source_id"]: x for x in db.get_run_sources(run.id)}["empireflippers"]
    assert row["signal_count"] == 2 and row["dated"] == 2  # listed in 2022, before the last crawl
    assert db.get_setting("page_cursor:empireflippers") == "2"


# --- Apple pacing ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_apple_host_waits_at_least_its_limit(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(base.asyncio, "sleep", fake_sleep)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    async with PoliteClient(transport=transport, delay=1.0, jitter=0.0) as client:
        await client.get("https://itunes.apple.com/search")
        await client.get("https://itunes.apple.com/lookup")
        await client.get("https://other.example/1")
        await client.get("https://other.example/2")
    assert HOST_MIN_DELAY["itunes.apple.com"] >= 3.0  # 20 calls a minute = one every 3 s
    assert 3.4 < waits[0] <= 3.5  # Apple: slower than the 1 s default
    assert 0.9 < waits[1] <= 1.0  # other hosts keep the default pace


def test_apple_stops_for_the_run_when_rate_limited():
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if "/search" in req.url.path:
            return httpx.Response(200, json={"results": [{"trackId": 1, "trackName": "A"}, {"trackId": 2, "trackName": "B"}]})
        return httpx.Response(429)

    crawler = AppleReviewsCrawler("ua")
    out = _crawl(crawler, handler, config={"search_terms": ["invoicing"]})
    assert out == [] and len([c for c in calls if "customerreviews" in c]) == 1  # app 2 is not asked
    assert "429" in crawler.errors[0]
