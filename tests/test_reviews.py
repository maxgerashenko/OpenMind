import httpx
import pytest

from openmind.discovery.reviews import AppleReviewsCrawler, WordPressReviewsCrawler, parse_wp_reviews_feed
from openmind.models import SourceType, is_pain_signal

APPLE_SEARCH = {"results": [{"trackId": 111, "trackName": "InvoiceApp", "trackViewUrl": "https://apps.apple.com/app/id111",
                             "userRatingCount": 900, "averageUserRating": 3.1, "primaryGenreName": "Business"}]}


def _entry(rid, rating, content, title="t"):
    return {
        "id": {"label": rid}, "im:rating": {"label": str(rating)}, "title": {"label": title},
        "content": {"label": content}, "author": {"name": {"label": "sam"}},
        "updated": {"label": "2026-12-01T10:00:00-07:00"}, "im:version": {"label": "2.1"},
        "link": {"attributes": {"href": f"https://apps.apple.com/review/{rid}"}},
    }


APPLE_REVIEWS = {"feed": {"entry": [
    {"im:name": {"label": "InvoiceApp"}},  # app info entry, no rating
    _entry("r1", 1, "Exporting invoices to PDF is broken and support never answers me", "Broken export"),
    _entry("r2", 5, "Love it, works perfectly for my small shop every single day"),
    _entry("r3", 2, "bad"),  # too short
    _entry("r4", 3, "Wish it could send reminders automatically instead of me doing it by hand"),
]}}

WP_FEED = """<?xml version="1.0"?><rss xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0"><channel>
<item><title>Stopped working after update</title><link>https://wordpress.org/support/topic/a/</link>
<guid>https://wordpress.org/support/topic/a/</guid><dc:creator>joe</dc:creator>
<pubDate>Mon, 30 Nov 2026 10:00:00 +0000</pubDate><description>&lt;p&gt;Checkout broke after the latest update and I lost orders.&lt;/p&gt;</description></item>
<item><title>Great</title><link>https://wordpress.org/support/topic/b/</link><guid>https://wordpress.org/support/topic/b/</guid>
<description>ok</description></item></channel></rss>"""


def _transport(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        for needle, payload in routes.items():
            if needle in str(request.url):
                return httpx.Response(200, json=payload) if isinstance(payload, dict) else httpx.Response(200, text=payload)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_apple_keeps_only_low_star_real_reviews():
    transport = _transport({"itunes.apple.com/search": APPLE_SEARCH, "customerreviews": APPLE_REVIEWS})
    async with httpx.AsyncClient(transport=transport) as client:
        crawler = AppleReviewsCrawler("ua")
        sigs = await crawler.crawl(client, "q", limit=10, config={"search_terms": ["invoicing"]})
    assert [s.metadata["review_rating"] for s in sigs] == [1, 3]
    s = sigs[0]
    assert s.source == SourceType.APPLE_REVIEWS and is_pain_signal(s)
    assert s.external_id == "111-r1" and s.community == "InvoiceApp"
    assert s.metadata["app_rating_count"] == 900 and s.published_at is not None
    assert crawler.errors == []


@pytest.mark.asyncio
async def test_apple_failure_is_reported_not_raised():
    async with httpx.AsyncClient(transport=_transport({})) as client:
        crawler = AppleReviewsCrawler("ua")
        sigs = await crawler.crawl(client, "q", config={"search_terms": ["x"]})
    assert sigs == [] and crawler.errors


@pytest.mark.asyncio
async def test_wordpress_reviews_from_feed():
    search = {"plugins": [{"slug": "shop-x", "name": "Shop X", "rating": 62, "num_ratings": 40, "active_installs": 1000}]}
    transport = _transport({"api.wordpress.org": search, "reviews/feed": WP_FEED})
    async with httpx.AsyncClient(transport=transport) as client:
        sigs = await WordPressReviewsCrawler("ua").crawl(client, "q", config={"search_terms": ["shop"]})
    assert len(sigs) == 1  # the one-word "ok" review is dropped
    s = sigs[0]
    assert s.source == SourceType.WORDPRESS_REVIEWS and is_pain_signal(s)
    assert s.title == "Shop X: Stopped working after update" and "lost orders" in s.body
    assert s.metadata["plugin_slug"] == "shop-x" and s.author == "joe"


def test_parse_wp_feed():
    items = parse_wp_reviews_feed(WP_FEED)
    assert [i["author"] for i in items] == ["joe", ""]


def test_reviews_migration_matches_seed_rows():
    from pathlib import Path
    from openmind.sources import REVIEWS_SEED_ROWS

    sql = (Path(__file__).resolve().parent.parent / "migrations" / "0006_reviews_sources.sql").read_text()
    for row in REVIEWS_SEED_ROWS:
        assert f"VALUES ('{row[0]}'," in sql


def test_star_rating_drives_review_pain():
    from datetime import datetime, timezone
    from openmind.agents.analyzer import _heuristic_extract_pain_points
    from openmind.models import RawSignal, SourceType

    def rev(i, stars, body):
        return RawSignal(source=SourceType.WORDPRESS_REVIEWS, external_id=str(i), url="http://x/"+str(i), title="Plugin: ok",
                         body=body, community="Plugin", published_at=datetime.now(timezone.utc),
                         metadata={"review_rating": stars} if stars else {})

    one = rev(1, 1, "It stopped working after the update and nobody answers.")  # 0 old pain words
    three = rev(2, 3, "It stopped working after the update and nobody answers.")
    none = rev(3, None, "It stopped working after the update and nobody answers.")
    pts = {p.signal_ids[0]: p for p in _heuristic_extract_pain_points([one, three, none], "q", 5)}
    assert pts[one.id].severity > pts[three.id].severity > pts[none.id].severity
    assert pts[one.id].severity >= 8.0
    assert "1-star review" in pts[one.id].frequency_signal
