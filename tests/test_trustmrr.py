import asyncio
from datetime import date

import httpx

from openmind.discovery.trustmrr import TrustMRRCrawler
from openmind.models import SourceType, is_pain_signal


def _row(i, **kw):
    return {"name": f"App {i}", "slug": f"app-{i}", "description": "A tool", "category": "saas",
            "xHandle": "foo", "revenue": {"last30Days": 500000, "mrr": 400000, "total": 9000000},
            "customers": 12, "askingPrice": 6000000, "profitMarginLast30Days": 50,
            "foundedDate": "2024-01-01T00:00:00.000Z", "onSale": True, **kw}


def _crawler(key="tmrr_x"):
    c = TrustMRRCrawler("ua", api_key=key)

    async def nosleep(_):
        pass

    c.sleep = nosleep
    return c


async def _run(crawler, handler, **config):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await crawler.crawl(client, "q", config={"pages_per_run": 3, "start_page": 1, **config})


def test_maps_listing_fields_and_dedupe_key():
    def handler(req):
        assert req.headers["Authorization"] == "Bearer tmrr_x" and req.url.params["limit"] == "10"
        return httpx.Response(200, json={"data": [_row(1), _row(1)], "meta": {"total": 2, "hasMore": False}})

    c = _crawler()
    out = asyncio.run(_run(c, handler))
    assert len(out) == 1 and not c.errors
    s = out[0]
    assert s.source == SourceType.TRUSTMRR and s.external_id == "app-1"
    assert s.url == "https://trustmrr.com/startup/app-1" and s.published_at is None
    m = s.metadata
    assert m["signal_kind"] == "listing" and not is_pain_signal(s)
    assert m["monthly_revenue"] == 5000.0 and m["asking_price"] == 60000.0 and m["monthly_profit"] == 2500.0
    assert m["founded"].startswith("2024")


def test_no_key_reports_not_connected_and_makes_no_request():
    def handler(req):
        raise AssertionError("no request without a key")

    c = _crawler(key="")
    assert asyncio.run(_run(c, handler)) == [] and "not connected" in c.errors[0]


def test_stops_on_429_keeps_earlier_pages_and_reports():
    pages = []

    def handler(req):
        pages.append(int(req.url.params["page"]))
        if len(pages) == 2:
            return httpx.Response(429, text="slow down")
        return httpx.Response(200, json={"data": [_row(len(pages))], "meta": {"total": 99, "hasMore": True}})

    c = _crawler()
    out = asyncio.run(_run(c, handler, pages_per_run=5))
    assert len(out) == 1 and pages == [1, 2] and "429" in c.errors[0]


def test_rejected_key_stops():
    c = _crawler()
    out = asyncio.run(_run(c, lambda r: httpx.Response(401, json={})))
    assert out == [] and "401" in c.errors[0] and "key" in c.errors[0]


def test_paces_requests_and_wraps_at_end_of_directory():
    pages, sleeps = [], []

    def handler(req):
        pages.append(int(req.url.params["page"]))
        more = pages[-1] < 2
        return httpx.Response(200, json={"data": [_row(pages[-1])], "meta": {"total": 20, "hasMore": more}})

    c = TrustMRRCrawler("ua", api_key="k")

    async def rec(seconds):
        sleeps.append(seconds)

    c.sleep = rec
    asyncio.run(_run(c, handler, pages_per_run=4, start_page=2))
    assert pages == [2, 1]  # page 2 is the last: wrap to 1, then stop (already visited 2 next)
    assert len(sleeps) == 1 and sleeps[0] >= TrustMRRCrawler.MIN_INTERVAL  # under 10 requests a minute


def test_start_page_rotates_by_date():
    c = _crawler()
    a = c._start_page(60, 14030, date(2026, 12, 13))
    b = c._start_page(60, 14030, date(2026, 12, 14))
    assert 1 <= a <= 1403 and (b - a) % 1403 == 60


def test_excluded_categories_are_dropped():
    rows = [_row(1, category="fintech"), _row(2, category="crypto-web3"), _row(3, category="saas")]

    def handler(req):
        return httpx.Response(200, json={"data": rows, "meta": {"total": 3, "hasMore": False}})

    out = asyncio.run(_run(_crawler(), handler, exclude_categories=["Fintech", "crypto-web3"]))
    assert [s.external_id for s in out] == ["app-3"]


def test_start_page_moves_on_within_a_day():
    c = _crawler()
    a = c._start_page(10, 14030, date(2026, 12, 13), hour=9)
    b = c._start_page(10, 14030, date(2026, 12, 13), hour=12)
    assert a != b and (b - a) % 1403 == 30


def test_cursor_continues_and_next_cursor_skips_two_to_ten_pages():
    pages = []

    def handler(req):
        pages.append(int(req.url.params["page"]))
        return httpx.Response(200, json={"data": [_row(pages[-1])], "meta": {"total": 14000, "hasMore": True}})

    c = _crawler()
    asyncio.run(_run(c, handler, pages_per_run=3, start_page=None, cursor=50))
    assert pages == [50, 51, 52]
    assert 52 + 2 + 1 <= c.next_cursor <= 52 + 10 + 1  # last read 52, next unread 53, plus a 2 to 10 page gap


def test_next_cursor_wraps_at_end_of_directory():
    def handler(req):
        return httpx.Response(200, json={"data": [_row(1)], "meta": {"total": 20, "hasMore": False}})

    c = _crawler()
    asyncio.run(_run(c, handler, pages_per_run=2, cursor=2))
    assert 1 <= c.next_cursor <= 10


def test_no_cursor_when_nothing_was_read():
    c = _crawler()
    asyncio.run(_run(c, lambda r: httpx.Response(429, text="x")))
    assert c.next_cursor is None


def test_report_carries_next_cursor_for_the_pipeline():
    from openmind.discovery import crawl_sources_with_report
    from openmind.models import CrawlRequest

    def handler(req):
        return httpx.Response(200, json={"data": [_row(1)], "meta": {"total": 14000, "hasMore": True}})

    crawler = _crawler()

    async def go():
        import httpx as hx
        real = hx.AsyncClient
        # PoliteClient subclasses AsyncClient; route it through the mock transport
        from openmind.discovery import base
        orig = base.PoliteClient.__init__

        def init(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            orig(self, *a, **kw)

        base.PoliteClient.__init__ = init
        try:
            req = CrawlRequest(query="qq", sources=[SourceType.TRUSTMRR],
                               source_config={"trustmrr": {"pages_per_run": 1, "cursor": 7}})
            return await crawl_sources_with_report(req, "ua", crawlers={SourceType.TRUSTMRR: crawler}, request_delay=0)
        finally:
            base.PoliteClient.__init__ = orig

    _, report = asyncio.run(go())
    assert report[0]["next_cursor"] and 10 <= report[0]["next_cursor"] <= 18
