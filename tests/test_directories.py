import asyncio

import httpx
import pytest

from openmind.discovery import build_crawlers
from openmind.discovery.directories import BuildInPublicCrawler, YCombinatorCrawler
from openmind.flow import SOURCE_PROVIDES
from openmind.models import SourceType, is_pain_signal
from openmind.sources import SEED_ROWS


async def _run(crawler, handler, **config):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await crawler.crawl(client, "q", config=config)


# --- Y Combinator (yc-oss JSON) ---------------------------------------------------------------

_YC = {
    "id": 5, "name": "CircuitHub", "slug": "circuithub", "website": "https://circuithub.com",
    "all_locations": "London, England, United Kingdom",
    "long_description": "CircuitHub offers on-demand electronics manufacturing.",
    "one_liner": "On-Demand Electronics Manufacturing", "team_size": 58, "industry": "Industrials",
    "subindustry": "Industrials -> Manufacturing and Robotics", "launched_at": 1322045523,
    "tags": ["Hard Tech", "Hardware"], "top_company": False, "isHiring": True, "nonprofit": False,
    "batch": "Winter 2012", "status": "Active", "stage": "Early",
    "url": "https://www.ycombinator.com/companies/circuithub",
}


def test_yc_maps_company_fields():
    (s,) = YCombinatorCrawler("ua").parse_companies([_YC], "q")
    assert s.source == SourceType.Y_COMBINATOR and s.external_id == "5"
    assert s.title == "CircuitHub: On-Demand Electronics Manufacturing"
    assert s.url == "https://www.ycombinator.com/companies/circuithub"
    assert "on-demand electronics manufacturing." in s.body
    m = s.metadata
    assert m["signal_kind"] == "company" and not is_pain_signal(s)
    assert m["batch"] == "Winter 2012" and m["status"] == "Active" and m["industry"] == "Industrials"
    assert m["tags"] == ["Hard Tech", "Hardware"] and m["team_size"] == 58
    assert m["website"] == "https://circuithub.com" and m["launched_at"].startswith("2011-11-23")


def test_yc_has_no_publish_date_so_late_arrivals_are_not_cut_off():
    # The mirror can list a company a day after its launch date. A publish date would let the
    # since-last-run cutoff drop it for good, so "new" is decided by (source, id) only.
    (s,) = YCombinatorCrawler("ua").parse_companies([_YC], "q")
    assert s.published_at is None


def test_yc_skips_broken_records_and_repeats():
    data = [_YC, dict(_YC), {"id": 9, "name": ""}, {"name": "No id"}, "junk", {**_YC, "id": 6, "slug": "b", "name": "B", "url": ""}]
    out = YCombinatorCrawler("ua").parse_companies(data, "q")
    assert [s.external_id for s in out] == ["5", "6"]
    assert out[1].url == "https://www.ycombinator.com/companies/b"


def test_yc_unexpected_payload_returns_nothing():
    assert YCombinatorCrawler("ua").parse_companies({"message": "Not Found"}, "q") == []


def test_yc_crawl_is_one_request_to_the_mirror():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, json=[_YC])

    c = YCombinatorCrawler("ua")
    out = asyncio.run(_run(c, handler))
    assert len(out) == 1 and not c.errors
    assert calls == ["https://raw.githubusercontent.com/yc-oss/api/main/companies/all.json"]


@pytest.mark.parametrize("status", [429, 403, 404])
def test_yc_failure_is_reported_not_retried(status):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(status)

    c = YCombinatorCrawler("ua")
    assert asyncio.run(_run(c, handler)) == []
    assert len(calls) == 1 and c.errors


def test_yc_never_requests_ycombinator_com():
    def handler(req):
        assert "ycombinator.com" not in req.url.host
        return httpx.Response(200, json=[_YC])

    asyncio.run(_run(YCombinatorCrawler("ua"), handler))


# --- Build in Public --------------------------------------------------------------------------

def _card(handle, slug, name, pitch="A pitch.", site="https://example.com/?via=buildinpublic", maker="Maker", verified=True):
    badge = '<span title="Verified: example.com names @x as a creator"><span class="sr-only">Verified</span></span>' if verified else ""
    return f"""
    <div class="group relative flex flex-col"><div class="flex flex-1 flex-col p-5">
      <div><a class="block" href="/x/{handle}/{slug}"><span><span class="truncate">{name}</span>{badge}</span></a>
      <a rel="nofollow ugc noopener" href="{site}">example.com</a></div>
      <p class="mt-3 line-clamp-2">{pitch}</p>
      <div><a data-hovercard-url="/x/{handle}/hovercard" href="/x/{handle}"><span class="truncate">{maker}</span></a></div>
    </div></div>"""


def _page(*cards, next_page=None):
    more = f'<a aria-label="Loading more projects" href="/projects?page={next_page}">more</a>' if next_page else ""
    return f"<html><body><main>{''.join(cards)}{more}</main></body></html>"


def test_bip_parses_project_card():
    html = _page(_card("irene", "bookma", "Bookmash", pitch="The bookmark manager."), _card("bob", "x", "X", verified=False))
    a, b = BuildInPublicCrawler("ua").parse(html, "q")
    assert a.source == SourceType.BUILD_IN_PUBLIC and a.external_id == "irene/bookma"
    assert a.title == "Bookmash" and a.body == "The bookmark manager."
    assert a.url == "https://buildinpublic.com/x/irene/bookma" and a.author == "irene"
    assert a.metadata["signal_kind"] == "promo" and not is_pain_signal(a)
    assert a.metadata["website"] == "https://example.com/" and a.metadata["maker_name"] == "Maker"
    assert a.metadata["verified"] is True and b.metadata["verified"] is False
    assert a.published_at is None  # the list shows no dates


def test_bip_changed_page_returns_nothing():
    assert BuildInPublicCrawler("ua").parse("<html>challenge</html>", "q") == []


def _site(pages, calls):
    def handler(req):
        page = int(req.url.params.get("page", 1))
        calls.append(page)
        cards = pages.get(page, [])
        return httpx.Response(200, text=_page(*cards, next_page=page + 1 if page + 1 in pages else None))
    return handler


def test_bip_reads_newest_page_then_continues_from_cursor():
    pages = {n: [_card("u", f"p{n}", f"P{n}")] for n in range(1, 9)}
    calls = []
    c = BuildInPublicCrawler("ua")
    out = asyncio.run(_run(c, _site(pages, calls), pages_per_run=3, cursor=5))
    assert calls == [1, 5, 6]
    assert [s.external_id for s in out] == ["u/p1", "u/p5", "u/p6"]
    assert c.next_cursor == 7


def test_bip_first_run_starts_older_pages_at_two():
    pages = {n: [_card("u", f"p{n}", f"P{n}")] for n in range(1, 9)}
    calls = []
    c = BuildInPublicCrawler("ua")
    asyncio.run(_run(c, _site(pages, calls)))
    assert calls == [1, 2, 3] and c.next_cursor == 4


def test_bip_cursor_wraps_after_the_last_page():
    pages = {n: [_card("u", f"p{n}", f"P{n}")] for n in range(1, 4)}
    calls = []
    c = BuildInPublicCrawler("ua")
    out = asyncio.run(_run(c, _site(pages, calls), pages_per_run=4, cursor=3))
    assert calls == [1, 3, 4]  # page 4 is empty: stop there
    assert len(out) == 2 and c.next_cursor == 2 and not c.errors


def test_bip_pages_per_run_is_capped():
    pages = {n: [_card("u", f"p{n}", f"P{n}")] for n in range(1, 60)}
    calls = []
    asyncio.run(_run(BuildInPublicCrawler("ua"), _site(pages, calls), pages_per_run=500))
    assert len(calls) == BuildInPublicCrawler.MAX_PAGES_PER_RUN


@pytest.mark.parametrize("status", [429, 403])
def test_bip_stops_on_rate_limit_and_keeps_cursor(status):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(status)

    c = BuildInPublicCrawler("ua")
    assert asyncio.run(_run(c, handler, cursor=9)) == []
    assert len(calls) == 1 and c.errors and c.next_cursor is None


def test_bip_block_mid_run_keeps_cursor_at_the_failed_page():
    def handler(req):
        page = int(req.url.params.get("page", 1))
        return httpx.Response(429) if page == 6 else httpx.Response(200, text=_page(_card("u", f"p{page}", "P"), next_page=page + 1))

    c = BuildInPublicCrawler("ua")
    out = asyncio.run(_run(c, handler, pages_per_run=4, cursor=5))
    assert len(out) == 2 and c.errors and c.next_cursor == 6


# --- wiring ---------------------------------------------------------------------------------

@pytest.mark.parametrize("sid,stype,total", [("ycombinator", "Y_COMBINATOR", "6416"), ("buildinpublic", "BUILD_IN_PUBLIC", "916")])
def test_registered_seeded_and_migrated(sid, stype, total):
    from pathlib import Path

    assert getattr(SourceType, stype) in build_crawlers("ua")
    row = next(r for r in SEED_ROWS if r[0] == sid)
    assert row[4] == 1 and "Disabled" not in row[2]
    assert SOURCE_PROVIDES[sid] == []
    sql = (Path(__file__).parent.parent / "migrations" / "0013_ycombinator_buildinpublic_sources.sql").read_text()
    assert f"('estimated_total:{sid}', '{total}')" in sql and f"WHERE id = '{sid}'" in sql


def test_migration_turns_on_old_disabled_rows(tmp_path):
    import sqlite3
    from pathlib import Path

    from openmind.sources import SEED_SQL

    conn = sqlite3.connect(tmp_path / "t.db")
    conn.execute("CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT, description TEXT, url TEXT, enabled INTEGER, config_json TEXT, created_at TEXT)")
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    for sid in ("ycombinator", "buildinpublic"):
        conn.execute(SEED_SQL, (sid, "old", "Disabled: old text", "https://old", 0, "{}", "2026-12-10T10:30:00+00:00"))
    sql = (Path(__file__).parent.parent / "migrations" / "0013_ycombinator_buildinpublic_sources.sql").read_text()
    conn.executescript(sql)
    conn.executescript(sql)  # safe to apply twice
    rows = {r[0]: r for r in conn.execute("SELECT id, enabled, description, url, config_json FROM sources")}
    seeds = {r[0]: r for r in SEED_ROWS}
    for sid in ("ycombinator", "buildinpublic"):
        assert rows[sid][1] == 1 and rows[sid][2] == seeds[sid][2] and rows[sid][3] == seeds[sid][3] and rows[sid][4] == seeds[sid][5]
    assert dict(conn.execute("SELECT key, value FROM settings")) == {"estimated_total:ycombinator": "6416", "estimated_total:buildinpublic": "916"}


# --- pipeline: a second run stores nothing new ------------------------------------------------

def test_second_run_adds_nothing_and_page_cursor_is_saved(tmp_path):
    from openmind.config import Settings
    from openmind.models import CrawlRequest
    from openmind.pipeline import run_discovery_pipeline
    from openmind.storage.db import Database

    pages = {n: [_card("u", f"p{n}", f"P{n}")] for n in range(1, 9)}
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json=[_YC]) if "yc-oss" in str(req.url) else _site(pages, [])(req)
    )

    yc, bip = YCombinatorCrawler("ua"), BuildInPublicCrawler("ua")
    # route both crawlers through the mock transport, whatever client the pipeline hands them
    for c in (yc, bip):
        real = c.crawl

        async def crawl(client, query, limit=15, _real=real, **kw):
            async with httpx.AsyncClient(transport=transport) as mock:
                return await _real(mock, query, limit, **kw)
        c.crawl = crawl

    db = Database(tmp_path / "t.db")
    req = CrawlRequest(query="apps", sources=[SourceType.Y_COMBINATOR, SourceType.BUILD_IN_PUBLIC])
    crawlers = {SourceType.Y_COMBINATOR: yc, SourceType.BUILD_IN_PUBLIC: bip}
    first = asyncio.run(run_discovery_pipeline(req, db, Settings(), llm_client=None, crawlers=crawlers))
    assert first.signal_count == 4  # 1 company + pages 1, 2, 3
    assert db.get_setting("page_cursor:buildinpublic") == "4"
    second = asyncio.run(run_discovery_pipeline(req, db, Settings(), llm_client=None, crawlers=crawlers))
    assert second.signal_count == 2  # only pages 4 and 5 are new; the company and page 1 are known
    assert db.get_setting("page_cursor:buildinpublic") == "6"


# --- Y Combinator: after the first load, only recent launches are returned ---------------------

def test_yc_after_first_load_returns_only_recent_launches_with_overlap():
    from datetime import datetime, timedelta, timezone

    since = datetime(2026, 12, 13, tzinfo=timezone.utc)

    def rec(i, days_before_since):
        return {**_YC, "id": i, "slug": f"c{i}", "name": f"C{i}", "launched_at": int((since - timedelta(days=days_before_since)).timestamp())}

    data = [rec(1, 400), rec(2, 20), rec(3, 5), rec(4, -1), {**_YC, "id": 5, "launched_at": None}]
    out = asyncio.run(_run(YCombinatorCrawler("ua"), lambda req: httpx.Response(200, json=data), since=since.isoformat()))
    # 14 days of overlap: the mirror can list a company days after its launch date
    assert [s.external_id for s in out] == ["3", "4", "5"]


def test_yc_without_cutoff_returns_everything():
    data = [{**_YC, "id": i, "launched_at": 1000000000 + i} for i in range(3)]
    out = asyncio.run(_run(YCombinatorCrawler("ua"), lambda req: httpx.Response(200, json=data)))
    assert len(out) == 3


def test_yc_small_answers_are_not_flagged_as_gone_quiet():
    from openmind.pipeline import DATE_LIMITED_SOURCES

    assert "ycombinator" in DATE_LIMITED_SOURCES
