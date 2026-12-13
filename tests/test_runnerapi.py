"""The Mac uploads through the Worker API only: raw signals before scoring, results after."""

import asyncio
import json

import httpx

from openmind.config import Settings
from openmind.models import CrawlRequest, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.runnerapi import RAW_TABLES, RESULT_TABLES, RunnerAPIError, RunnerClient, seed_local, upload
from openmind.storage.db import Database
from test_pipeline_and_storage import FakeCrawler


def fake_worker(log):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer secret-key"
        body = json.loads(request.content) if request.content else None
        log.append((request.method, request.url.path, body))
        if request.url.path.endswith("/config"):
            return httpx.Response(200, json={"crawl_query": "cloud query", "sources": [], "flow_edges": [], "presets": []})
        if request.url.path.endswith("/settings/bad"):
            return httpx.Response(404, json={"error": "unknown setting"})
        return httpx.Response(200, json={"ok": True, "value": "v"})
    return handler


def client(log):
    return RunnerClient("https://w.example", "secret-key", httpx.Client(transport=httpx.MockTransport(fake_worker(log))))


def test_settings_config_and_errors_never_leak_the_key():
    log = []
    c = client(log)
    assert c.get_setting("mac_runner") == "v"
    c.set_setting("mac_heartbeat", "t")
    assert c.config()["crawl_query"] == "cloud query"
    try:
        c.get_setting("bad")
    except RunnerAPIError as exc:
        assert "404" in str(exc) and "secret-key" not in str(exc)
    else:
        raise AssertionError("expected an error")


def test_raw_signals_upload_before_scoring_and_results_after(tmp_path):
    log = []
    c = client(log)
    path = tmp_path / "run.db"
    local = Database(path)
    seed_local(local, c.config())
    assert local.get_crawl_query() == "cloud query"
    order = []

    def raw_saved(run_id):
        # At this moment nothing has been extracted or scored yet.
        assert local.get_ideas(run_id) == []
        upload(c, path, run_id, RAW_TABLES)
        order.append("raw")

    req = CrawlRequest(query="pain points", sources=[SourceType.HACKER_NEWS], max_ideas=2)
    run = asyncio.run(run_discovery_pipeline(
        req, db=local, settings=Settings(llm_provider="heuristic", db_path=path),
        crawlers={SourceType.HACKER_NEWS: FakeCrawler("TestBot")}, after_raw_saved=raw_saved))
    upload(c, path, run.id, RESULT_TABLES)
    posts = [b for m, p, b in log if p.endswith("/ingest")]
    tables = [t for b in posts for t in b["tables"]]
    assert tables.index("signals") < tables.index("ideas")
    assert order == ["raw"] and all(b["run_id"] == run.id for b in posts)
    final = [r for b in posts for r in b["tables"].get("runs", [])][-1]
    assert final["status"] == "completed" and final["idea_count"] >= 1


def test_crawl_state_round_trips_between_worker_and_the_local_crawl(tmp_path):
    from openmind.runnerapi import push_crawl_state

    log = []
    c = RunnerClient("https://w", "secret-key", client=httpx.Client(transport=httpx.MockTransport(fake_worker(log))))
    local = Database(tmp_path / "run.db")
    seed_local(local, {"crawl_state": [{"key": "backfill_to:hackernews", "value": "A"}]})
    assert local.get_setting("backfill_to:hackernews") == "A"
    local.set_setting("backfill_to:hackernews", "B")       # changed by the crawl
    local.set_setting("last_crawl:reddit", "C")            # new
    local.set_setting("crawl_query", "not state")
    assert push_crawl_state(c, local, {"backfill_to:hackernews": "A"}) == 2
    puts = {p: b for m, p, b in log if m == "PUT"}
    assert puts == {
        "/api/runner/settings/backfill_to:hackernews": {"value": "B"},
        "/api/runner/settings/last_crawl:reddit": {"value": "C"},
    }
    assert push_crawl_state(c, local, {"backfill_to:hackernews": "B", "last_crawl:reddit": "C"}) == 0
