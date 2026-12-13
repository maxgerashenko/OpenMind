"""Hacker News empty slices (AND-matching of the whole query) and the post-age limit."""

import asyncio
from datetime import datetime, timedelta, timezone

from openmind.config import Settings
from openmind.discovery.hackernews import HackerNewsCrawler
from openmind.models import CrawlRequest, SourceType
from openmind.pipeline import MAX_POST_AGE_YEARS, run_discovery_pipeline
from openmind.storage.db import Database
from test_crawler_fixes import _FakeHN
from test_since_last_run import _Posts


def test_hn_query_words_are_optional_so_a_week_is_not_empty():
    client = _FakeHN()
    asyncio.run(HackerNewsCrawler("ua").crawl(client, "small business pain points", limit=15))
    # Algolia needs every word of the query unless the words are optional
    assert all(c["optionalWords"].startswith("small business pain points") for c in client.calls)


def test_hn_slice_asks_for_a_bigger_sample_than_the_nightly_limit():
    now = datetime.now(timezone.utc)
    cfg = {"since": (now - timedelta(days=7)).isoformat(), "until": now.isoformat()}
    client = _FakeHN()
    signals = asyncio.run(HackerNewsCrawler("ua").crawl(client, "invoicing", limit=15, config=cfg))
    assert len(signals) > 15


def test_posts_older_than_the_age_limit_are_dropped(tmp_path):
    db = Database(tmp_path / "t.db")
    db.set_setting("last_crawl:hackernews", "2000-01-01T00:00:00+00:00")  # incremental, no backfill
    now = datetime.now(timezone.utc)
    old = now - timedelta(days=365.25 * (MAX_POST_AGE_YEARS + 1))
    r = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS])
    run = asyncio.run(run_discovery_pipeline(
        r, db, Settings(), llm_client=None,
        crawlers={SourceType.HACKER_NEWS: _Posts([("new", now - timedelta(days=2)), ("old", old)])},
    ))
    assert run.signal_count == 1
