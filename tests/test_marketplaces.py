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
