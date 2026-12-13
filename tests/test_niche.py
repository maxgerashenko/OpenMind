"""Y Combinator inputs: funded companies in an idea's niche, their survival, momentum and team size."""

from datetime import datetime, timedelta, timezone

from openmind.flow import INPUTS_BY_ID, SOURCE_PROVIDES, compute_signal_inputs
from openmind.models import BusinessIdea, PainPoint, RawSignal, SourceType
from openmind.niche import COMPANY_INPUT_IDS, CompanyIndex, compute_company_inputs
from openmind.storage.db import Database

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def _co(i, one_liner, status="Active", years_ago=1.0, team=5, tags=(), desc=""):
    return RawSignal(
        id=f"sig_{i}", source=SourceType.Y_COMBINATOR, external_id=str(i), title=f"Co{i}: {one_liner}",
        body=desc or one_liner, url=f"https://yc.test/{i}",
        metadata={"signal_kind": "company", "status": status, "team_size": team, "tags": list(tags),
                  "launched_at": (NOW - timedelta(days=365 * years_ago)).isoformat()},
    )


def _filler(n):
    # unrelated companies so that the niche words are rare, as in the real directory
    words = ["rocket", "genome", "satellite", "payroll", "tutoring", "freight", "insurance", "biotech"]
    return [_co(1000 + i, f"{words[i % 8]} {words[(i + 3) % 8]} platform number{i}") for i in range(n)]


LAWN = [
    _co(1, "On-demand lawn care with instant quote", status="Active", years_ago=1, team=4, tags=["Landscaping"]),
    _co(2, "Landscaping crews scheduling and lawn quote", status="Inactive", years_ago=6, team=0),
    _co(3, "Lawn mowing marketplace for landscaping owners", status="Acquired", years_ago=8, team=30),
    _co(4, "Robot lawn mowers for landscaping owners", status="Active", years_ago=2, team=10),
]
IDEA_TEXT = "Labor-hour pricing for lawn care and landscaping owners: a per-job quote from lawn size"


def _inputs(text, companies, **kw):
    return {i: (num, detail) for i, num, detail in compute_company_inputs(text, CompanyIndex(companies), now=NOW, **kw)}


def test_counts_matching_companies_and_ignores_unrelated_ones():
    got = _inputs(IDEA_TEXT, LAWN + _filler(200))
    assert got["yc_companies"][0] == 4.0
    assert "Co1" in got["yc_companies"][1]


def test_survival_is_share_not_inactive():
    got = _inputs(IDEA_TEXT, LAWN + _filler(200))
    assert got["yc_survival"][0] == 75.0 and "3 of 4" in got["yc_survival"][1]


def test_recent_is_share_launched_in_last_three_years():
    got = _inputs(IDEA_TEXT, LAWN + _filler(200))
    assert got["yc_recent"][0] == 50.0 and "2 of 4" in got["yc_recent"][1]


def test_team_size_is_median_of_active_companies_with_a_known_size():
    got = _inputs(IDEA_TEXT, LAWN + _filler(200))
    assert got["yc_team_size"][0] == 7.0  # active: 4 and 10; the acquired 30 and unknown 0 are left out


def test_no_match_is_a_measured_zero_without_rates():
    got = _inputs("quantum cheese fermentation monitor", LAWN + _filler(200))
    assert got["yc_companies"][0] == 0.0
    assert not {"yc_survival", "yc_recent", "yc_team_size"} & set(got)


def test_rates_need_at_least_three_matches():
    got = _inputs(IDEA_TEXT, LAWN[:2] + _filler(200))
    assert got["yc_companies"][0] == 2.0 and "yc_survival" not in got


def test_without_a_directory_nothing_is_recorded():
    assert compute_company_inputs(IDEA_TEXT, CompanyIndex([]), now=NOW) == []
    assert compute_company_inputs(IDEA_TEXT, None, now=NOW) == []


def test_one_shared_word_is_not_a_match():
    got = _inputs("lawn", LAWN + _filler(200))
    assert got["yc_companies"][0] == 0.0


def test_a_long_idea_text_does_not_pull_in_unrelated_companies():
    # Found on the live data: long idea texts matched 60 companies on average, because every extra
    # sentence added words that some unrelated company also used.
    others = [
        _co(3000 + i, f"alpha{i} beta{i} systems", desc=" ".join(f"word{i}x{j}" for j in range(12)))
        for i in range(30)
    ]
    padding = " ".join(f"alpha{i} beta{i}" for i in range(30))  # two words of each unrelated company
    got = _inputs(IDEA_TEXT + " " + padding, LAWN + others + _filler(200))
    assert got["yc_companies"][0] == 4.0


def test_query_words_do_not_count():
    got = _inputs(IDEA_TEXT, LAWN + _filler(200), query="lawn landscaping quote care mowing owners")
    assert got["yc_companies"][0] == 0.0


def test_inputs_are_defined_per_idea_and_provided_by_ycombinator():
    assert COMPANY_INPUT_IDS == ["yc_companies", "yc_survival", "yc_recent", "yc_team_size"]
    for i in COMPANY_INPUT_IDS:
        assert INPUTS_BY_ID[i].per_idea and INPUTS_BY_ID[i].status == "collected"
    assert SOURCE_PROVIDES["ycombinator"] == COMPANY_INPUT_IDS


def test_each_company_signal_carries_its_own_values():
    got = {i: num for i, num, _ in compute_signal_inputs(LAWN[1])}
    assert got == {"yc_companies": 1.0, "yc_survival": 0.0, "yc_recent": 0.0}  # inactive, old, team unknown
    got = {i: num for i, num, _ in compute_signal_inputs(_co(9, "x y", team=12, years_ago=0.5))}
    assert got["yc_survival"] == 100.0 and got["yc_recent"] == 100.0 and got["yc_team_size"] == 12.0


def _idea_and_pp(run_id):
    pp = PainPoint(id="pain_1", run_id=run_id, title="Lawn care owners underprice", summary="lawn landscaping quote pricing",
                   target_persona="owners", severity=6)
    idea = BusinessIdea(
        id="idea_1", run_id=run_id, pain_point_id="pain_1", title="HourTrue", one_liner="x",
        problem_statement="Owners of lawn care businesses underprice", target_icp="landscaping crews",
        solution_concept="per-job quote from lawn size", monetization_model="m", distribution_wedge="d", mvp_scope="s",
    )
    return idea, pp


def test_save_idea_inputs_stores_company_inputs_next_to_the_others(tmp_path):
    db = Database(tmp_path / "t.db")
    from openmind.models import DiscoveryRun
    run = DiscoveryRun(query="apps", sources=[SourceType.HACKER_NEWS], preset_id="bootstrapped_micro_saas")
    db.save_run(run)
    idea, pp = _idea_and_pp(run.id)
    db.save_idea_inputs(run.id, [idea], [pp], [], companies=CompanyIndex(LAWN + _filler(200)))
    got = {r["input_id"]: r["value_num"] for r in db.get_idea_inputs("idea_1")}
    assert got["yc_companies"] == 4.0 and "pain_words" in got


def test_backfill_fills_stored_ideas_and_company_signals_once(tmp_path):
    from openmind.models import DiscoveryRun
    db = Database(tmp_path / "t.db")
    run = DiscoveryRun(query="apps", sources=[SourceType.Y_COMBINATOR], preset_id="bootstrapped_micro_saas")
    db.save_run(run)
    companies = LAWN + _filler(200)
    for c in companies:
        c.run_id = run.id
    db.save_signals(run.id, companies)
    idea, pp = _idea_and_pp(run.id)
    db.save_pain_points(run.id, [pp])
    db.save_ideas(run.id, [idea])
    done = db.backfill_company_inputs()
    assert done["ideas"] == 1 and done["company_signals"] == len(companies)
    assert {r["input_id"]: r["value_num"] for r in db.get_idea_inputs("idea_1")}["yc_companies"] == 4.0
    assert db.backfill_company_inputs() == {"ideas": 0, "company_signals": 0}


# --- wiring: the crawler keeps the whole directory, the pipeline uses it for new ideas ---------

def test_crawler_keeps_whole_directory_even_when_it_returns_only_recent_launches():
    import asyncio
    import httpx
    from openmind.discovery.directories import YCombinatorCrawler

    old = {"id": 1, "name": "Old", "one_liner": "lawn care", "launched_at": 1000000000, "status": "Active"}
    new = {"id": 2, "name": "New", "one_liner": "lawn quote", "launched_at": int(NOW.timestamp()), "status": "Active"}

    async def go():
        c = YCombinatorCrawler("ua")
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[old, new]))) as client:
            out = await c.crawl(client, "q", config={"since": NOW.isoformat()})
        return c, out

    c, out = asyncio.run(go())
    assert [s.external_id for s in out] == ["2"] and [s.external_id for s in c.directory] == ["1", "2"]


def test_pipeline_records_company_inputs_for_new_ideas(tmp_path):
    import asyncio
    from openmind.config import Settings
    from openmind.discovery.base import BaseCrawler
    from openmind.models import CrawlRequest
    from openmind.pipeline import run_discovery_pipeline

    class _HN(BaseCrawler):
        source_type = SourceType.HACKER_NEWS

        async def crawl(self, client, query, limit=15, **kw):
            return [RawSignal(source=SourceType.HACKER_NEWS, external_id=str(i),
                              title="Ask HN: lawn care landscaping quote pricing is painful and manual",
                              body="so frustrated with lawn landscaping quote work", url=f"https://x.test/{i}",
                              query=query, published_at=NOW, engagement_score=50, comment_count=20) for i in range(3)]

    class _YC(BaseCrawler):
        source_type = SourceType.Y_COMBINATOR

        def __init__(self):
            super().__init__("t")
            self.directory = LAWN + _filler(200)

        async def crawl(self, client, query, limit=15, **kw):
            return []  # nothing new tonight; the directory is still known

    db = Database(tmp_path / "t.db")
    req = CrawlRequest(query="invoicing", sources=[SourceType.HACKER_NEWS, SourceType.Y_COMBINATOR], full_crawl=True)
    run = asyncio.run(run_discovery_pipeline(
        req, db, Settings(), llm_client=None, crawlers={SourceType.HACKER_NEWS: _HN("t"), SourceType.Y_COMBINATOR: _YC()}))
    ideas = db.get_ideas(run.id)
    assert ideas
    got = {r["input_id"]: r["value_num"] for r in db.get_idea_inputs(ideas[0].id)}
    assert got["yc_companies"] >= 1  # wiring only; the matching itself is tested above


def test_backfill_recomputes_ideas_when_the_matching_rule_changed(tmp_path):
    from openmind.models import DiscoveryRun
    from openmind.niche import MATCH_VERSION
    db = Database(tmp_path / "t.db")
    run = DiscoveryRun(query="apps", sources=[SourceType.Y_COMBINATOR], preset_id="bootstrapped_micro_saas")
    db.save_run(run)
    companies = LAWN + _filler(200)
    for c in companies:
        c.run_id = run.id
    db.save_signals(run.id, companies)
    idea, pp = _idea_and_pp(run.id)
    db.save_pain_points(run.id, [pp])
    db.save_ideas(run.id, [idea])
    db.backfill_company_inputs()
    # values written by an older rule, including one the new rule would not record
    with db._connect() as conn:
        conn.execute("UPDATE idea_inputs SET value_num = 999 WHERE input_id = 'yc_companies'")
        conn.execute("INSERT OR REPLACE INTO idea_inputs (idea_id, run_id, input_id, value_num, value_text) VALUES ('idea_1', ?, 'yc_team_size', 999, 'old')", (run.id,))
    db.set_setting("yc_inputs_version", "1")
    assert db.backfill_company_inputs()["ideas"] == 1
    got = {r["input_id"]: r["value_num"] for r in db.get_idea_inputs("idea_1")}
    assert got["yc_companies"] == 4.0 and got.get("yc_team_size") != 999
    assert db.get_setting("yc_inputs_version") == MATCH_VERSION
    assert db.backfill_company_inputs()["ideas"] == 0
