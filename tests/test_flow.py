"""Canvas flow: inputs are computed from real signal fields, connections gate the heuristic
formulas, and the default wiring leaves scores exactly as they were."""

import httpx
import pytest

from openmind.agents.analyzer import (
    _heuristic_extract_pain_points,
    _heuristic_synthesize_ideas,
    money_mentions,
)
from openmind.config import Settings
from openmind.criteria import ANALYTICAL_CRITERIA
from openmind.discovery import crawl_sources_with_report
from openmind.discovery.base import BaseCrawler
from openmind.flow import (
    HYPOTHESIS_FORMULAS,
    INPUTS,
    INPUTS_BY_ID,
    NOT_COLLECTED,
    SOURCE_PROVIDES,
    classify_post,
    compute_idea_inputs,
    compute_signal_inputs,
    connections_from_edges,
    default_connections,
    flow_edge_seed_rows,
)
from datetime import datetime, timedelta, timezone

from openmind.models import CrawlRequest, RawSignal, SignalKind, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.storage.db import Database


def _post(**over) -> RawSignal:
    base = dict(
        source=SourceType.HACKER_NEWS,
        external_id="p1",
        title="Frustrated with manual compliance reporting spreadsheets",
        body="Our B2B agency team wastes 8 hours weekly and pays $40/mo plus $1,200 per year for a legacy tool.",
        url="https://news.ycombinator.com/item?id=1",
        community="ask_hn",
        engagement_score=110,
        comment_count=34,
    )
    return RawSignal(**{**base, **over})


def _scores(signals, connections=None):
    pps = _heuristic_extract_pain_points(signals, "q")
    ideas = _heuristic_synthesize_ideas(pps, signals, "q", connections=connections)
    return {cs.criterion_id: cs.score for cs in ideas[0].criterion_scores}


def test_flow_only_uses_the_eight_criteria_and_known_inputs():
    assert set(HYPOTHESIS_FORMULAS) == {c.id for c in ANALYTICAL_CRITERIA}
    for spec in HYPOTHESIS_FORMULAS.values():
        assert {t["input"] for t in spec["terms"]} <= set(INPUTS_BY_ID)
    for source_id, inputs in SOURCE_PROVIDES.items():
        assert source_id in {s.value for s in SourceType}
        assert set(inputs) <= set(INPUTS_BY_ID)
    # nothing provides an input that is marked as not collected
    for inp in INPUTS:
        if inp.status == NOT_COLLECTED:
            assert not any(inp.id in ids for ids in SOURCE_PROVIDES.values())


def test_money_mentions():
    assert money_mentions("I pay $40/mo today, would pay $1,200 per year or $2.5k. In 2024 we shipped.") == [
        "$40/mo", "$1,200 per year", "$2.5k",
    ]
    assert money_mentions("no prices here, just $ signs and a$b") == []
    assert money_mentions("we pay 40 dollars a month, maybe 15 bucks or 20 USD") == [
        "40 dollars a month", "15 bucks", "20 USD",
    ]


def test_signal_inputs_for_a_post():
    got = {i: (num, text) for i, num, text in compute_signal_inputs(_post())}
    assert got["pain_words"] == (5.0, "compliance, frustrated, hours, manual, reporting")
    assert got["budget_words"][0] == 4.0  # agency, b2b, compliance, team
    assert got["upvotes"] == (110.0, "")
    assert got["comments"] == (34.0, "")
    assert got["community"] == (1.0, "ask_hn")
    assert got["money_mentioned"] == (2.0, "$40/mo, $1,200 per year")
    assert "revenue" not in got and "capital" not in got and "reviews" not in got


def test_signal_inputs_do_not_invent_what_a_source_lacks():
    # RSS has no votes or comments: those inputs are absent, not zero.
    rss = {i for i, _, _ in compute_signal_inputs(_post(source=SourceType.RSS))}
    assert "upvotes" not in rss and "comments" not in rss and "pain_words" in rss
    # Prices are read from user posts only: not from interviews, and not from promo posts.
    pod = _post(source=SourceType.PODCAST, metadata={"signal_kind": SignalKind.INTERVIEW})
    assert compute_signal_inputs(pod) == []
    promo = _post(title="Show HN: my tool, $20/mo")
    assert "money_mentioned" not in {i for i, _, _ in compute_signal_inputs(promo)}


def test_signal_inputs_for_listings():
    listing = _post(
        source=SourceType.MICRONS, title="Niche CRM", body="$30K TTM Revenue $45K Asking Price",
        metadata={"signal_kind": SignalKind.LISTING, "ttm_revenue": 30000.0, "asking_price": 45000.0},
    )
    got = {i: (num, text) for i, num, text in compute_signal_inputs(listing)}
    assert got == {
        "revenue": (2500.0, "$2,500/mo (trailing-12-month revenue / 12)"),
        "capital": (45000.0, "$45,000 asking price"),
    }
    # BusinessesForSale exposes titles only: nothing is made up for it.
    bfs = _post(source=SourceType.BUSINESSES_FOR_SALE, metadata={"signal_kind": SignalKind.LISTING, "monthly_profit": 900.0})
    assert compute_signal_inputs(bfs) == []
    # A listing without numbers yields nothing.
    bare = _post(source=SourceType.MICRONS, metadata={"signal_kind": SignalKind.LISTING})
    assert compute_signal_inputs(bare) == []


def test_default_wiring_keeps_scores_unchanged():
    sigs = [_post(), _post(external_id="p2", title="Overpriced enterprise workflow tool", body="clients hate it", engagement_score=20, comment_count=3)]
    baseline = _scores(sigs)
    assert baseline == _scores(sigs, default_connections())
    # exact values of the scorer before connections existed
    assert baseline == {
        "pain_urgency": 9.8, "market_demand": 9.2, "willingness_to_pay": 7.8,
        "competition_moat": 6.7, "distribution_access": 7.5, "build_feasibility": 7.4,
        "time_to_revenue": 7.4, "retention_potential": 7.4,
    }


def test_disconnecting_inputs_changes_only_that_hypothesis():
    sigs = [_post()]
    base = _scores(sigs)
    conn = default_connections()
    conn["willingness_to_pay"] = set()
    cut = _scores(sigs, conn)
    assert cut["willingness_to_pay"] == 4.8
    assert {k: v for k, v in cut.items() if k != "willingness_to_pay"} == {
        k: v for k, v in base.items() if k != "willingness_to_pay"
    }

    conn = default_connections()
    conn["pain_urgency"] = {"pain_words"}  # no upvotes or comments
    assert _scores(sigs, conn)["pain_urgency"] == 7.5  # max(4.5 + 2.5, 5.0 + 5 * 0.5)
    conn["pain_urgency"] = set()
    assert _scores(sigs, conn)["pain_urgency"] == 5.0
    conn = default_connections()
    conn["market_demand"] = {"comments"}
    assert _scores(sigs, conn)["market_demand"] == 6.6  # 5.2 + 34 * 0.04
    conn["distribution_access"] = set()
    assert _scores(sigs, conn)["distribution_access"] == 6.0


def test_optional_money_terms_are_off_until_connected():
    sigs = [_post()]
    base = _scores(sigs)
    conn = default_connections()
    conn["willingness_to_pay"].add("money_mentioned")
    conn["time_to_revenue"].add("money_mentioned")
    on = _scores(sigs, conn)
    assert on["willingness_to_pay"] == round(base["willingness_to_pay"] + 0.5, 1)
    assert on["time_to_revenue"] == round(base["time_to_revenue"] + 0.3, 1)
    # no dollar amount in the post -> the term adds nothing
    plain = [_post(body="Our B2B agency team wastes hours weekly.")]
    assert _scores(plain, conn) == _scores(plain)


def test_connections_from_edges():
    edges = [
        {"from_type": f, "from_id": fi, "to_type": t, "to_id": ti, "active": bool(a)}
        for f, fi, t, ti, a, _ in flow_edge_seed_rows()
    ]
    assert connections_from_edges(edges) == default_connections()

    def flip(fi, ti, active):
        for e in edges:
            if e["from_id"] == fi and e["to_id"] == ti:
                e["active"] = active

    flip("signals", "budget_words", False)  # input switched off at the dataset
    conn = connections_from_edges(edges)
    assert all("budget_words" not in v for v in conn.values())
    # an edge the formula has no term for, or to a not-collected input, never counts
    edges.append({"from_type": "input", "from_id": "community", "to_type": "hypothesis", "to_id": "pain_urgency", "active": True})
    edges.append({"from_type": "input", "from_id": "reviews", "to_type": "hypothesis", "to_id": "market_demand", "active": True})
    conn = connections_from_edges(edges)
    assert "community" not in conn["pain_urgency"] and "reviews" not in conn["market_demand"]


class _Posts(BaseCrawler):
    source_type = SourceType.HACKER_NEWS
    id_prefix = ""

    async def crawl(self, client: httpx.AsyncClient, query: str, limit: int = 15, **kwargs: object):
        p = self.id_prefix
        return [
            _post(external_id=f"{p}p1", url=f"https://news.ycombinator.com/item?id={p}1", **({"title": f"{p} Ask HN: billing pain"} if p else {})),
            _post(external_id=f"{p}p2", url=f"https://news.ycombinator.com/item?id={p}2", title=f"{p} Wish billing was automated"),
        ]


class _Listings(BaseCrawler):
    source_type = SourceType.MICRONS

    async def crawl(self, client, query, limit=15, **kwargs):
        return [RawSignal(
            source=SourceType.MICRONS, external_id="l1", title="Niche CRM", url="https://www.microns.io/l1",
            community="microns",
            metadata={"signal_kind": SignalKind.LISTING, "ttm_revenue": 24000.0, "asking_price": 30000.0},
        )]


class _Blocked(BaseCrawler):
    source_type = SourceType.REDDIT

    async def crawl(self, client, query, limit=15, **kwargs):
        self.note_error("HTTP 403 Forbidden")
        return []


class _Crashes(BaseCrawler):
    source_type = SourceType.WEB_SEARCH

    async def crawl(self, client, query, limit=15, **kwargs):
        raise RuntimeError("boom")


def _crawlers(id_prefix=""):
    posts = _Posts("T")
    posts.id_prefix = id_prefix  # a later crawl sees new posts (already-stored ones are skipped)
    return {
        SourceType.HACKER_NEWS: posts, SourceType.MICRONS: _Listings("T"),
        SourceType.REDDIT: _Blocked("T"), SourceType.WEB_SEARCH: _Crashes("T"),
        SourceType.RSS: _Empty("T"),
    }


class _Empty(BaseCrawler):
    source_type = SourceType.RSS

    async def crawl(self, client, query, limit=15, **kwargs):
        return []


_ALL = [SourceType.HACKER_NEWS, SourceType.MICRONS, SourceType.REDDIT, SourceType.WEB_SEARCH, SourceType.RSS]


@pytest.mark.asyncio
async def test_crawl_report_says_which_sources_failed():
    _, report = await crawl_sources_with_report(CrawlRequest(query="pain", sources=_ALL), "T", crawlers=_crawlers())
    assert {r["source_id"]: (r["status"], r["signal_count"], r["error"]) for r in report} == {
        "hackernews": ("ok", 2, ""),
        "microns": ("ok", 1, ""),
        "reddit": ("failed", 0, "HTTP 403 Forbidden"),
        "web": ("failed", 0, "boom"),
        "rss": ("empty", 0, ""),
    }


@pytest.mark.asyncio
async def test_pipeline_stores_inputs_outcomes_and_wiring(tmp_path):
    db = Database(tmp_path / "flow.db")
    assert db.get_hypothesis_connections() == default_connections()
    run = await run_discovery_pipeline(
        CrawlRequest(query="billing", sources=_ALL), db=db,
        settings=Settings(db_path=tmp_path / "flow.db", llm_provider="heuristic"), crawlers=_crawlers(),
    )
    assert run.status == "completed" and run.signal_count == 3

    rows = db.get_signal_inputs(run.id)
    by_input: dict[str, list] = {}
    for r in rows:
        by_input.setdefault(r["input_id"], []).append(r)
    assert len(by_input["pain_words"]) == 2 and len(by_input["upvotes"]) == 2
    assert [(r["source"], r["value_num"]) for r in by_input["revenue"]] == [("microns", 2000.0)]
    assert [r["value_num"] for r in by_input["capital"]] == [30000.0]
    assert "reviews" not in by_input

    assert {r["source_id"]: r["status"] for r in db.get_run_sources(run.id)} == {
        "hackernews": "ok", "microns": "ok", "reddit": "failed", "web": "failed", "rss": "empty",
    }
    ideas = db.get_ideas(run.id)
    assert ideas and all(len(i.criterion_scores) == 8 for i in ideas)
    idea_inputs = {r["input_id"]: r for r in db.get_idea_inputs(ideas[0].id)}
    assert {"pain_words", "budget_words", "upvotes", "comments", "community", "money_mentioned",
            "post_type", "threads"} <= set(idea_inputs)
    assert idea_inputs["threads"]["value_num"] >= 1
    # listings never reach an idea
    assert all("microns" not in u for i in ideas for u in i.source_urls)


@pytest.mark.asyncio
async def test_a_disconnected_input_changes_the_next_run_and_survives_reseeding(tmp_path):
    path = tmp_path / "flow.db"
    settings = Settings(db_path=path, llm_provider="heuristic")
    req = CrawlRequest(query="billing", sources=[SourceType.HACKER_NEWS], max_ideas=1)
    db = Database(path)
    db.set_setting("last_crawl:hackernews", "2019-01-01T00:00:00+00:00")  # not a first-time backfill
    before = await run_discovery_pipeline(req, db=db, settings=settings, crawlers=_crawlers())
    db.set_flow_edge("input", "budget_words", "hypothesis", "willingness_to_pay", False, "me@example.com")

    db = Database(path)  # schema init + seed run again; the removed connection must stay removed
    assert "budget_words" not in db.get_hypothesis_connections()["willingness_to_pay"]
    after = await run_discovery_pipeline(req, db=db, settings=settings, crawlers=_crawlers('n'))

    def wtp(run):
        return {cs.criterion_id: cs.score for cs in db.get_ideas(run.id)[0].criterion_scores}["willingness_to_pay"]

    assert wtp(before) > 4.8 and wtp(after) == 4.8
    db.set_flow_edge("input", "budget_words", "hypothesis", "willingness_to_pay", True)
    assert db.get_hypothesis_connections() == default_connections()


@pytest.mark.asyncio
async def test_backfill_inputs_for_older_runs(tmp_path):
    db = Database(tmp_path / "flow.db")
    run = await run_discovery_pipeline(
        CrawlRequest(query="billing", sources=[SourceType.HACKER_NEWS]), db=db,
        settings=Settings(db_path=tmp_path / "flow.db", llm_provider="heuristic"), crawlers=_crawlers(),
    )
    expected = db.get_signal_inputs(run.id)
    with db._connect() as conn:  # simulate a run saved before the flow tables existed
        conn.execute("DELETE FROM signal_inputs")
        conn.execute("DELETE FROM idea_inputs")
    done = db.backfill_inputs()
    assert done["runs"] == 1 and done["signal_inputs"] == len(expected)
    assert db.get_signal_inputs(run.id) == expected
    assert db.get_idea_inputs(db.get_ideas(run.id)[0].id)
    assert db.backfill_inputs()["runs"] == 0

    # a run saved before post type / age / threads existed gets just those added (it already had the rest)
    with db._connect() as conn:
        conn.execute("DELETE FROM signal_inputs WHERE input_id IN ('post_type', 'post_age_years', 'threads')")
        conn.execute("DELETE FROM idea_inputs WHERE input_id IN ('post_type', 'post_age_years', 'threads')")
    assert db.backfill_inputs()["runs"] == 1
    assert db.get_signal_inputs(run.id) == expected
    assert {r["input_id"] for r in db.get_idea_inputs(db.get_ideas(run.id)[0].id)} >= {"post_type", "threads"}
    assert db.backfill_inputs()["runs"] == 0


def test_classify_post_is_a_title_check():
    assert classify_post("Show HN: I built an invoice chaser") == (-1, "promo")
    assert classify_post("Launch HN: Acme (YC S24)") == (-1, "promo")
    assert classify_post("How do you handle client invoices?") == (1, "user")
    assert classify_post("Frustrated with manual reporting") == (1, "user")
    for t in ("Validate my idea: invoicing for vets", "Feedback wanted on my SaaS landing page",
              "Looking for feedback on our new app", "I just launched a CRM", "Roast my startup",
              "Would you use this? a tool for plumbers"):
        assert classify_post(t) == (-1, "promo"), t
    assert classify_post("Ask HN: how do you validate ideas?") == (1, "user")
    assert classify_post("Quarterly update on the market") == (0, "unclear")
    # a seller who also asks a question is still a seller
    assert classify_post("I built a tool, would you use it?") == (-1, "promo")


def test_new_signal_inputs_post_type_age_and_threads():
    published = datetime(2025, 6, 1, tzinfo=timezone.utc)
    sig = _post(published_at=published, crawled_at=published + timedelta(days=365))
    got = {i: (num, text) for i, num, text in compute_signal_inputs(sig)}
    assert got["post_type"][0] == 1.0
    assert got["post_age_years"][0] == 1.0
    assert got["threads"] == (1.0, "https://news.ycombinator.com/item?id=1")
    # no publish date = no age (never a made-up zero)
    assert "post_age_years" not in {i for i, _, _ in compute_signal_inputs(_post())}
    # web hits carry no age
    web = {i for i, _, _ in compute_signal_inputs(_post(source=SourceType.WEB_SEARCH, published_at=published))}
    assert "post_age_years" not in web and "threads" in web


def test_idea_inputs_count_threads_communities_and_newest_age():
    from openmind.agents.analyzer import _heuristic_extract_pain_points

    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    posts = [
        _post(external_id="a", url="https://x/1", community="r/a", published_at=now - timedelta(days=100), crawled_at=now),
        _post(external_id="b", url="https://x/2", community="r/b", published_at=now - timedelta(days=800), crawled_at=now,
              title="Show HN: I built a reporting tool"),
        _post(external_id="c", url="https://x/2", community="r/b", crawled_at=now),
    ]
    pp = _heuristic_extract_pain_points(posts, "q")[0]
    got = {i: (num, text) for i, num, text in compute_idea_inputs(pp, posts)}
    assert got["threads"][0] == 2.0  # two distinct links
    assert got["community"][0] == 2.0
    assert got["post_age_years"][0] == round(100 / 365.25, 2)  # newest dated post
    assert got["post_type"][0] == round((1 - 1 + 1) / 3, 2)
