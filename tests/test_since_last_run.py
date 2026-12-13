"""Since-last-run cutoff and duplicate-idea protection."""

import asyncio
from datetime import datetime, timedelta, timezone

from openmind.config import Settings
from openmind.discovery.base import BaseCrawler
from openmind.discovery.hackernews import HackerNewsCrawler
from openmind.models import CrawlRequest, RawSignal, SourceType
from openmind.pipeline import BACKFILL_DAYS, run_discovery_pipeline
from openmind.storage.db import Database, idea_key


class _Posts(BaseCrawler):
    source_type = SourceType.HACKER_NEWS

    def __init__(self, posts):
        super().__init__("t")
        self.posts = posts
        self.config_seen = None

    async def crawl(self, client, query, limit=15, **kwargs):
        self.config_seen = kwargs.get("config")
        return [
            RawSignal(source=SourceType.HACKER_NEWS, external_id=i, title=f"Ask HN: manual {i} is painful",
                      body="so frustrated", url=f"https://x.test/{i}", query=query, published_at=pub)
            for i, pub in self.posts
        ]


def _run(db, posts, **req):
    crawler = _Posts(posts)
    r = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS], **req)
    run = asyncio.run(run_discovery_pipeline(r, db, Settings(), llm_client=None, crawlers={SourceType.HACKER_NEWS: crawler}))
    return run, crawler


def test_first_run_backfills_a_year_in_slices(tmp_path):
    db = Database(tmp_path / "t.db")
    _, c = _run(db, [])
    cfg = c.config_seen
    span = datetime.fromisoformat(cfg["until"]) - datetime.fromisoformat(cfg["since"])
    assert span == timedelta(days=7)  # one week per slice
    assert db.get_setting("last_crawl:hackernews") is None  # still backfilling
    assert db.get_setting("backfill_to:hackernews") == cfg["since"]  # newest slice first
    # a second try inside the hourly gap is skipped: the crawler is not called at all
    _, skipped = _run(db, [])
    assert skipped.config_seen is None
    db.set_setting("backfill_at:hackernews", (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat())
    _, c2 = _run(db, [])
    assert c2.config_seen["until"] == cfg["since"]  # next attempt continues further back


def test_backfill_finishes_then_goes_incremental(tmp_path):
    db = Database(tmp_path / "t.db")
    db.set_setting("backfill_to:hackernews", (datetime.now(timezone.utc) - timedelta(days=BACKFILL_DAYS - 3)).isoformat())
    _run(db, [])
    assert db.get_setting("last_crawl:hackernews")
    _, c = _run(db, [])
    assert "until" not in c.config_seen


def test_first_run_is_full_then_only_newer(tmp_path):
    db = Database(tmp_path / "t.db")
    old = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db.set_setting("last_crawl:hackernews", datetime(2019, 1, 1, tzinfo=timezone.utc).isoformat())
    first, c1 = _run(db, [("a", old)])
    future = datetime.now(timezone.utc) + timedelta(days=1)
    second, c2 = _run(db, [("a", old), ("b", old), ("c", future)])
    assert c2.config_seen["since"]
    assert [s.external_id for s in db.get_signals(second.id)] == ["c"]


def test_full_crawl_ignores_cutoff(tmp_path):
    db = Database(tmp_path / "t.db")
    old = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db.set_setting("last_crawl:hackernews", datetime(2019, 1, 1, tzinfo=timezone.utc).isoformat())
    _run(db, [("a", old)])
    _, c = _run(db, [("b", old)], full_crawl=True)
    assert "since" not in (c.config_seen or {})


def test_idea_key_ignores_counter():
    assert idea_key("X Copilot #1: Ask HN: foo") == idea_key("X Copilot #4: Ask HN: foo")


def test_same_problem_not_stored_as_new_idea(tmp_path):
    db = Database(tmp_path / "t.db")
    first, _ = _run(db, [("a", None)])
    second, _ = _run(db, [("a", None)], full_crawl=True)  # same post again (listing-style repeat)
    assert first.idea_count >= 1
    assert second.idea_count == 0


def test_hn_sends_cutoff():
    sent = []

    class C:
        async def get(self, url, params=None, **kw):
            sent.append(dict(params))
            class R:
                def raise_for_status(self): pass
                def json(self): return {"hits": []}
            return R()

    asyncio.run(HackerNewsCrawler("t").crawl(C(), "q", 8, config={"since": "2026-12-01T00:00:00+00:00"}))
    assert all(p["numericFilters"].startswith("created_at_i>") for p in sent)


def test_rate_limit_slows_the_backfill(tmp_path):
    class Limited(_Posts):
        async def crawl(self, client, query, limit=15, **kwargs):
            self.config_seen = kwargs.get("config")
            self.note_error("Client error '429 Too Many Requests'")
            return []

    db = Database(tmp_path / "t.db")
    r = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS])
    asyncio.run(run_discovery_pipeline(r, db, Settings(), llm_client=None,
                                       crawlers={SourceType.HACKER_NEWS: Limited([])}))
    assert db.get_setting("backfill_slow:hackernews") == "1"
    assert db.get_setting("backfill_to:hackernews") is None  # same slice is retried
    db.set_setting("backfill_at:hackernews", (datetime.now(timezone.utc) - timedelta(minutes=60)).isoformat())
    _, c = _run(db, [])
    assert c is not None and c.config_seen is None  # 60 min is inside the doubled 110 min gap
    db.set_setting("backfill_at:hackernews", (datetime.now(timezone.utc) - timedelta(minutes=150)).isoformat())
    _, c = _run(db, [])
    span = datetime.fromisoformat(c.config_seen["until"]) - datetime.fromisoformat(c.config_seen["since"])
    assert span == timedelta(days=3)


def test_rate_limit_on_a_normal_update_is_remembered_per_source(tmp_path):
    class Limited(_Posts):
        async def crawl(self, client, query, limit=15, **kwargs):
            self.note_error("429 Too Many Requests")
            return []

    db = Database(tmp_path / "t.db")
    t0 = "2026-01-01T00:00:00+00:00"
    db.set_setting("last_crawl:hackernews", t0)
    r = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS])
    asyncio.run(run_discovery_pipeline(r, db, Settings(), llm_client=None,
                                       crawlers={SourceType.HACKER_NEWS: Limited([])}))
    assert db.get_setting("backfill_slow:hackernews") == "1"
    assert db.get_setting("last_crawl:hackernews") == t0  # same "since" is retried
    _, c = _run(db, [])
    assert c.config_seen is None  # still waiting (30 min)


def test_backfill_pace_helpers(tmp_path):
    from openmind.pipeline import backfill_pending, backfill_wait_seconds

    db = Database(tmp_path / "t.db")
    assert backfill_pending(db, ["hackernews", "reddit"]) == ["hackernews"]
    assert backfill_wait_seconds(db, ["hackernews"]) == 55 * 60
    db.set_setting("backfill_slow:hackernews", "2")
    assert backfill_wait_seconds(db, ["hackernews"]) == 220 * 60
    db.set_setting("last_crawl:hackernews", "2026-01-01T00:00:00+00:00")
    assert backfill_pending(db, ["hackernews"]) == []


class _Fixed(BaseCrawler):
    source_type = SourceType.MICRONS

    def __init__(self, n):
        super().__init__("t")
        self.n = n

    async def crawl(self, client, query, limit=15, **kwargs):
        return [RawSignal(source=SourceType.MICRONS, external_id=f"e{i}-{self.n}", title=f"ep {i}",
                          url=f"https://x.test/{i}-{self.n}", query=query) for i in range(self.n)]


def _pod(db, n):
    r = CrawlRequest(query="invoicing", sources=[SourceType.MICRONS])
    run = asyncio.run(run_discovery_pipeline(r, db, Settings(), llm_client=None, crawlers={SourceType.MICRONS: _Fixed(n)}))
    return {x["source_id"]: x for x in db.get_run_sources(run.id)}["microns"]


def test_silent_source_is_flagged(tmp_path):
    db = Database(tmp_path / "t.db")
    for n in (10, 11, 12):
        assert _pod(db, n)["status"] == "ok"
    quiet = _pod(db, 0)
    assert quiet["status"] == "silent" and "averaged" in quiet["error"]
    assert _pod(db, 11)["status"] == "ok"


def test_a_big_fall_is_flagged_too(tmp_path):
    db = Database(tmp_path / "t.db")
    for n in (20, 22, 21):
        _pod(db, n)
    assert _pod(db, 2)["status"] == "silent"


def test_database_refuses_a_second_copy_from_another_run(tmp_path):
    db = Database(tmp_path / "t.db")
    from openmind.models import DiscoveryRun
    for rid in ("r1", "r2"):
        db.save_run(DiscoveryRun(id=rid, query="q", sources=[SourceType.PODCAST], preset_id="p"))
    sig = lambda: RawSignal(source=SourceType.PODCAST, external_id="same", title="t", url="https://x.test/s", query="q")
    assert db.save_signals("r1", [sig()]) == 1
    assert db.save_signals("r2", [sig()]) == 0  # a parallel crawl cannot add the repeat
    assert db.save_signals("r1", [sig()]) == 0


def test_retry_once_on_a_dropped_connection():
    import httpx
    from openmind.discovery.base import PoliteClient

    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={})

    async def go():
        async with PoliteClient(delay=0, retry_wait=0, transport=httpx.MockTransport(handler)) as c:
            return await c.get("https://x.test/")

    assert asyncio.run(go()).status_code == 200 and len(calls) == 2


def test_429_is_not_retried():
    import httpx
    from openmind.discovery.base import PoliteClient

    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429)

    async def go():
        async with PoliteClient(delay=0, retry_wait=0, transport=httpx.MockTransport(handler)) as c:
            return await c.get("https://x.test/")

    assert asyncio.run(go()).status_code == 429 and len(calls) == 1


def test_health_flags_are_stored(tmp_path):
    from datetime import datetime, timezone

    class Mixed(_Fixed):
        async def crawl(self, client, query, limit=15, **kwargs):
            now = datetime.now(timezone.utc)
            return [RawSignal(source=SourceType.PODCAST, external_id=f"h{i}", title=f"ep {i}", url=f"https://x.test/h{i}",
                              published_at=now if i < 3 else None, engagement_score=5 if i < 1 else 0) for i in range(4)]

    db = Database(tmp_path / "t.db")
    r = CrawlRequest(query="invoicing", sources=[SourceType.PODCAST])
    run = asyncio.run(run_discovery_pipeline(r, db, Settings(), llm_client=None, crawlers={SourceType.PODCAST: Mixed(0)}))
    row = {x["source_id"]: x for x in db.get_run_sources(run.id)}["podcast"]
    assert (row["returned"], row["dated"], row["engaged"]) == (4, 3, 1)
