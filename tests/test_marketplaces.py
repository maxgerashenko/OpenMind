import pytest

from openmind.discovery.marketplaces import (
    BusinessesForSaleCrawler,
    BuyMicroStartupsCrawler,
    EmpireFlippersCrawler,
    MicronsCrawler,
    parse_money,
)
from openmind.models import RawSignal, SourceType, is_pain_signal

EF_HTML = """<div class="listing-details"><div class="listing-number">#97290</div>
<div class="niches">News &amp; Education</div><div class="monetization"><div class="label">Monetization</div>
<div class="value">Application, Subscription</div></div>
<a href="/listing/97290/">View Listing</a>
<div>Price $1,065,110 Net Profit $287,868 Revenue $365,208 Multiple 3.7x First Made Money 2023
This thriving subscription app... Read more</div></div>"""

BFS_HTML = """<script type="application/ld+json">{"@type":"SearchResultsPage","mainEntity":{"itemListElement":[
{"name":"Copy-trading Platform \\u2013 $10,800 Monthly Profit","url":"https://x.test/a"}]}}</script>"""

MIC_HTML = """<a href="/startup-listings/foo"><div class="listing-card">Micro-SaaS Foo Tool Does foo things
$12,483 TTM Revenue $7,500 Asking Price</div></a>"""

BMS_HTML = """<a href="/marketplace/memo-1">MemoSpark Unverified A study SaaS Revenue $0 /mo Profit $0 /mo Asking $1.5K Open</a>"""


def test_parse_money():
    assert parse_money("$1,065,110") == 1065110
    assert parse_money("Asking $2.5K") == 2500
    assert parse_money("none") is None


@pytest.mark.parametrize(
    "crawler,html,expected",
    [
        (EmpireFlippersCrawler, EF_HTML, {"asking_price": 1065110.0, "net_profit": 287868.0}),
        (BusinessesForSaleCrawler, BFS_HTML, {"monthly_profit": 10800.0}),
        (MicronsCrawler, MIC_HTML, {"ttm_revenue": 12483.0, "asking_price": 7500.0}),
        (BuyMicroStartupsCrawler, BMS_HTML, {"asking_price": 1500.0, "verified": False}),
    ],
)
def test_listing_parsers_tag_listings_not_pain(crawler, html, expected):
    signals = crawler("ua").parse(html, "q")
    assert len(signals) == 1
    sig = signals[0]
    assert sig.metadata["signal_kind"] == "listing"
    assert not is_pain_signal(sig)
    for key, value in expected.items():
        assert sig.metadata[key] == value


def test_untagged_signal_counts_as_pain():
    sig = RawSignal(source=SourceType.HACKER_NEWS, external_id="1", title="t", url="u")
    assert is_pain_signal(sig)


# --- pagination, price and revenue parsing -------------------------------------------------

import asyncio
import json as _json

import httpx

BFS_CARD = """<article class="result"><div class="result-header"><h2><a href="https://x.test/{n}.aspx">{title}</a></h2></div>
<div class="result-table">Location: Toronto, Canada Details: Asking Price: $32,790 (CAD) Revenue: $67,500 (CAD) Cash Flow: $70,800 (CAD)
Asking Price: $32,790 USD. Average Monthly Net Profit: $5,900+ USD.</div></article>"""
BFS_OPP = """<article class="result"><h2><a href="https://x.test/opp.aspx">App Franchise</a></h2>
Details: License Fee: $25,000 Total Investment: $25,000+</article>"""
BFS_GBP = """<article class="result"><h2><a href="https://x.test/uk.aspx">UK App</a></h2>
Details: Asking Price: £25,000 Revenue: £2,500</article>"""


def _bfs_page(n, nxt):
    link = f'<link rel="next" href="https://x.test/p{nxt}">' if nxt else ""
    return f"<html><head>{link}</head><body>{BFS_CARD.format(n=n, title=f'App {n}')}{BFS_OPP}</body></html>"


def test_bfs_card_parses_price_revenue_and_skips_opportunities():
    sigs = BusinessesForSaleCrawler("ua").parse(_bfs_page(1, None) + BFS_GBP, "q")
    assert [s.title for s in sigs] == ["App 1", "UK App"]
    m = sigs[0].metadata
    assert m["asking_price"] == 32790.0  # seller's USD restatement
    assert m["asking_price_local"] == 32790.0 and m["ttm_revenue_local"] == 67500.0 and m["currency"] == "CAD"
    assert "ttm_revenue" not in m  # CAD is never passed off as USD
    assert m["monthly_profit"] == 5900.0
    uk = sigs[1].metadata
    assert uk["asking_price_local"] == 25000.0 and uk["currency"] == "GBP" and "asking_price" not in uk


def _client(handler):
    from openmind.discovery.base import PoliteClient
    return PoliteClient(transport=httpx.MockTransport(handler), delay=0, retries=0)


def test_bfs_follows_next_links_and_stops_at_last_page():
    pages = {"/search/apps-for-sale": _bfs_page(1, 2), "/p2": _bfs_page(2, 3), "/p3": _bfs_page(3, None)}
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200, text=pages[req.url.path])

    out = asyncio.run(_run(BusinessesForSaleCrawler("ua"), handler))
    assert len(out) == 3 and len(calls) == 3


def test_pagination_stops_on_403_and_keeps_earlier_pages():
    def handler(req):
        if req.url.path == "/p2":
            return httpx.Response(403, text="challenge")
        return httpx.Response(200, text=_bfs_page(1, 2))

    crawler = BusinessesForSaleCrawler("ua")
    out = asyncio.run(_run(crawler, handler))
    assert len(out) == 1 and "403" in crawler.errors[0]


async def _run(crawler, handler):
    async with _client(handler) as client:
        return await crawler.crawl(client, "q")


def test_bms_uses_embedded_json_numbers():
    rec = {"id": "01041bf0-47ea-4182-8ef6-371355659b3b", "name": "Modern Tutor", "asking_price": 2500,
           "ttm_revenue": 12000, "monthly_revenue": 1000, "monthly_profit": 400, "ttm_profit": 4800,
           "currency": "USD", "revenue_verified": True, "business_type": "saas", "description_short": "Tutoring"}
    chunk = _json.dumps("x:" + _json.dumps({"listings": [rec]}))
    html = (f'<script>self.__next_f.push([1,{chunk}])</script>'
            '<a href="/marketplace/modern-tutor-01041bf0">Modern Tutor Unverified Revenue $0 /mo Profit $0 /mo Asking $2.5K</a>')
    sig = BuyMicroStartupsCrawler("ua").parse(html, "q")[0]
    assert sig.metadata["ttm_revenue"] == 12000.0 and sig.metadata["monthly_revenue"] == 1000.0
    assert sig.metadata["asking_price"] == 2500.0 and sig.metadata["verified"] is True


def test_empire_flippers_api_paginates_and_falls_back():
    def row(i, mon="Application"):
        # Real API shape: numbers are strings, monetizations/niches are lists of dicts.
        return {"listing_number": str(i), "listing_status": "For Sale", "niches": [{"niche": "Education"}],
                "monetizations": [{"monetization": mon}], "listing_price": "100000",
                "average_annual_net_profit": "60000", "average_monthly_gross_revenue": "9000",
                "average_annual_gross_revenue": "108000", "annual_listing_multiple": "3.1", "summary": "an app"}

    def handler(req):
        if req.url.host == "api.empireflippers.com":
            page = int(req.url.params["page"])
            rows = [row(1), row(2, "Amazon FBA")] if page == 1 else [row(3, "Subscription")]
            return httpx.Response(200, json={"data": {"listings": rows, "pages": 2, "page": page}})
        return httpx.Response(200, text=EF_HTML)

    out = asyncio.run(_run(EmpireFlippersCrawler("ua"), handler))
    assert [s.metadata["niche"] for s in out] == ["Education", "Education"]  # Amazon FBA dropped
    m = out[0].metadata
    assert m["ttm_revenue"] == 108000.0 and m["asking_price"] == 100000.0 and m["multiple"] == "3.1x"

    def broken(req):
        if req.url.host == "api.empireflippers.com":
            return httpx.Response(403, text="no")
        return httpx.Response(200, text=EF_HTML)

    crawler = EmpireFlippersCrawler("ua")
    assert len(asyncio.run(_run(crawler, broken))) == 1 and crawler.errors


# --- AppAcquire -----------------------------------------------------------------------------

import json as _json
from openmind.discovery import build_crawlers
from openmind.discovery.marketplaces import AppAcquireCrawler

_AA_REC = {
    "id": "lMONMUTQh8rVCoQHe0ck", "href": "/apps/productivity/ai-image-generator-yume",
    "title": "AI Image Generator Yume", "category": "Productivity", "platform": "iOS",
    "appStoreLink": "https://apps.apple.com/app/id6502190809", "listingType": "single",
    "monetization": ["subscription"], "isVerified": True, "price": 35000,
    "monthlyRevenue": {"value": 2829.2, "source": "verified"}, "downloads": "6.64K+",
    "createdAt": "2026-10-04T12:23:46.618Z", "searchText": "ai image generator yume productivity", "blurb": "Turns prompts into images.",
}


def _aa_html(*records):
    chunk = '3:[{"apps":' + _json.dumps(list(records)) + ',"totalCount":2}]'
    return f"<html><script>self.__next_f.push([1,{_json.dumps(chunk)}])</script></html>"


def test_appacquire_parses_listing_record():
    other = {**_AA_REC, "id": "zzz", "href": "/apps/games/foo", "title": "Foo", "monthlyRevenue": {"value": 0.1, "source": "reported"}}
    sigs = AppAcquireCrawler("ua").parse(_aa_html(_AA_REC, other, {"id": "x", "title": "not a listing"}), "q")
    assert [s.title for s in sigs] == ["AI Image Generator Yume", "Foo"]
    s = sigs[0]
    assert s.source == SourceType.APP_ACQUIRE and s.external_id == "lMONMUTQh8rVCoQHe0ck"
    assert s.url == "https://appacquire.com/apps/productivity/ai-image-generator-yume"
    assert s.published_at is not None and s.published_at.year == 2026 and s.published_at.tzinfo is not None
    assert s.metadata["signal_kind"] == "listing" and not is_pain_signal(s)
    assert s.metadata["asking_price"] == 35000 and s.metadata["monthly_revenue"] == 2829.2
    assert s.metadata["revenue_source"] == "verified" and s.metadata["platform"] == "iOS"
    assert s.body == "Turns prompts into images."


def test_appacquire_empty_or_changed_page_returns_nothing():
    assert AppAcquireCrawler("ua").parse("<html>challenge</html>", "q") == []


@pytest.mark.parametrize("status", [429, 403])
def test_appacquire_stops_on_rate_limit(status):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(status)

    crawler = AppAcquireCrawler("ua")
    assert asyncio.run(_run(crawler, handler)) == []
    assert calls == ["/apps"]  # no retry, no second page
    assert crawler.errors


def test_appacquire_crawl_end_to_end():
    out = asyncio.run(_run(AppAcquireCrawler("ua"), lambda req: httpx.Response(200, text=_aa_html(_AA_REC))))
    assert len(out) == 1 and out[0].external_id == "lMONMUTQh8rVCoQHe0ck"


def test_appacquire_registered_and_seeded():
    from openmind.sources import SEED_ROWS

    assert SourceType.APP_ACQUIRE in build_crawlers("ua")
    row = next(r for r in SEED_ROWS if r[0] == "appacquire")
    assert row[4] == 1 and row[3] == "https://appacquire.com/apps"
