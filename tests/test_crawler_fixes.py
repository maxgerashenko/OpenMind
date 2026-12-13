"""Regression tests for the five crawler defects found in the 2026-12-10 audit."""

import asyncio

import httpx

from openmind.agents.analyzer import _heuristic_extract_pain_points, _heuristic_synthesize_ideas
from openmind.config import Settings
from openmind.discovery.base import BaseCrawler
from openmind.discovery.hackernews import HackerNewsCrawler
from openmind.discovery.marketplaces import EmpireFlippersCrawler
from openmind.flow import compute_idea_inputs, compute_signal_inputs, _listing_revenue
from openmind.models import CrawlRequest, RawSignal, SignalKind, SourceType, is_pain_signal
from openmind.pipeline import run_discovery_pipeline
from openmind.storage.db import Database


# --- 1. Hacker News batching -------------------------------------------------------------


class _Resp:
    def __init__(self, hits):
        self._hits = hits

    def raise_for_status(self):
        pass

    def json(self):
        return {"hits": self._hits}


class _FakeHN:
    """Returns as many hits as asked for (hitsPerPage), tagged by the requested tag."""

    def __init__(self):
        self.calls: list[dict] = []

    async def get(self, url, params=None, **kwargs):
        self.calls.append(dict(params))
        tag = params["tags"]
        hits = [
            {
                "objectID": f"{tag}-{i}",
                "title": f"{tag} post {i}",
                "comment_text": f"{tag} comment {i}" if tag == "comment" else None,
                "_tags": [tag],
                "points": 1,
                "num_comments": 1,
            }
            for i in range(params["hitsPerPage"])
        ]
        return _Resp(hits)


def test_hn_story_batch_does_not_starve_ask_and_comment_batches():
    client = _FakeHN()
    signals = asyncio.run(HackerNewsCrawler("ua").crawl(client, "invoicing", limit=15))
    assert [c["tags"] for c in client.calls] == ["story", "ask_hn", "comment"]
    by_tag = {t: [s for s in signals if s.external_id.startswith(t)] for t in ("story", "ask_hn", "comment")}
    assert all(by_tag[t] for t in by_tag), {t: len(v) for t, v in by_tag.items()}
    assert len(signals) <= 15


# --- 2. No repeated posts across crawls --------------------------------------------------


class _OnePost(BaseCrawler):
    source_type = SourceType.HACKER_NEWS

    def __init__(self, ids):
        super().__init__("ua")
        self.ids = ids

    async def crawl(self, client: httpx.AsyncClient, query: str, limit: int = 15, **kwargs):
        return [
            RawSignal(
                source=SourceType.HACKER_NEWS,
                external_id=i,
                title=f"Frustrated with manual spreadsheets {i}",
                body="We hate this manual work",
                url=f"https://news.ycombinator.com/item?id={i}",
                community="hackernews",
                query=query,
            )
            for i in self.ids
        ]


def _run(db, ids):
    db.set_setting("last_crawl:hackernews", "2019-01-01T00:00:00+00:00")  # not a first-time backfill
    req = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS])
    crawler = _OnePost(ids)
    return asyncio.run(
        run_discovery_pipeline(req, db, Settings(), llm_client=None, crawlers={SourceType.HACKER_NEWS: crawler})
    )


def test_second_crawl_does_not_store_posts_it_already_has(tmp_path):
    db = Database(tmp_path / "t.db")
    first = _run(db, ["a", "b"])
    second = _run(db, ["a", "b", "c"])
    assert len(db.get_signals(first.id)) == 2
    assert [s.external_id for s in db.get_signals(second.id)] == ["c"]
    assert second.signal_count == 1
    report = {r["source_id"]: r for r in db.get_run_sources(second.id)}
    assert report["hackernews"]["signal_count"] == 1


def test_crawl_with_only_old_posts_completes_with_no_signals(tmp_path):
    db = Database(tmp_path / "t.db")
    _run(db, ["a"])
    again = _run(db, ["a"])
    assert again.status == "completed"
    assert again.signal_count == 0


# --- 3. Self-promotion is not user voice -------------------------------------------------


def _sig(title, **kw):
    return RawSignal(
        source=SourceType.HACKER_NEWS, external_id=title, title=title, url="https://x.test/" + title, **kw
    )


def test_promo_posts_are_tagged_and_kept_out_of_pain_signals(tmp_path):
    db = Database(tmp_path / "t.db")

    class Mixed(_OnePost):
        async def crawl(self, client, query, limit=15, **kwargs):
            return [
                RawSignal(source=SourceType.HACKER_NEWS, external_id="s", title="Show HN: Invoicer, billing for freelancers",
                          body="manual billing is painful", url="https://x.test/s", query=query),
                RawSignal(source=SourceType.HACKER_NEWS, external_id="u", title="Ask HN: how do you handle manual invoicing?",
                          body="so frustrated", url="https://x.test/u", query=query),
            ]

    req = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS])
    run = asyncio.run(
        run_discovery_pipeline(req, db, Settings(), llm_client=None, crawlers={SourceType.HACKER_NEWS: Mixed([])})
    )
    saved = {s.external_id: s for s in db.get_signals(run.id)}
    assert saved["s"].metadata["signal_kind"] == SignalKind.PROMO  # still saved, raw
    assert not is_pain_signal(saved["s"])
    assert is_pain_signal(saved["u"])
    pps = db.get_pain_points(run.id)
    assert [pp.signal_ids for pp in pps] == [[saved["u"].id]]


# --- 4. The query word must not count as a pain word -------------------------------------


def test_query_word_pain_does_not_leak_into_pain_hits():
    sig = _sig("Notes app for teams", body="We use a notes app for meetings.")
    pps = _heuristic_extract_pain_points([sig], "pain", max_pain_points=1)
    inputs = dict((k, (v, t)) for k, v, t in compute_idea_inputs(pps[0], [sig]))
    assert inputs["pain_words"][0] == 0.0, inputs["pain_words"]
    ideas = _heuristic_synthesize_ideas(pps, [sig], "pain", max_ideas=1)
    assert "pain" not in ideas[0].problem_statement.lower().replace("pain point", "")


# --- 5. Empire Flippers revenue is trailing 12 months ------------------------------------

EF_HTML = """<div class="listing-details"><div class="listing-number">#97290</div>
<div class="niches">News</div><a href="/listing/97290/">View</a>
<div>Price $1,065,110 Net Profit $287,868 Revenue $365,208 Multiple 3.7x First Made Money 2023
subscription app... Read more</div></div>"""


def test_empire_flippers_revenue_is_stored_as_ttm_and_shown_monthly():
    sig = EmpireFlippersCrawler("ua").parse(EF_HTML, "q")[0]
    assert sig.metadata["ttm_revenue"] == 365208.0
    assert "revenue" not in sig.metadata
    monthly, label = _listing_revenue(sig.metadata)
    assert monthly == round(365208 / 12, 2)
    rev = [v for k, v, _ in compute_signal_inputs(sig) if k == "revenue"]
    assert rev == [round(365208 / 12, 2)]
