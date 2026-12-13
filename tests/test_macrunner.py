import asyncio
from datetime import datetime, timezone
import json
import stat

import pytest

from openmind.llm import ClaudeCodeLLMClient
from openmind.macrunner import (
    NIGHTLY_KEY, REQUEST_KEY, RUNNER_KEY, in_backfill_window, latest_nightly_slot, run_backfill_slice, run_once,
)
from openmind.storage.db import Database


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def test_nightly_slot_follows_new_york_dst():
    # Winter (EST, UTC-5): 1:00 AM NY = 06:00 UTC. Summer (EDT, UTC-4): 05:00 UTC.
    assert latest_nightly_slot(utc(2026, 12, 10, 16, 0)) == utc(2026, 12, 10, 6, 0)
    assert latest_nightly_slot(utc(2026, 12, 10, 5, 59)) == utc(2026, 12, 9, 6, 0)
    assert latest_nightly_slot(utc(2026, 7, 10, 5, 0)) == utc(2026, 7, 10, 5, 0)


def test_idle_run_does_nothing_after_the_slot_ran(db):
    now = utc(2026, 12, 10, 16, 0)
    db.set_setting(NIGHTLY_KEY, "2026-12-10T06:00:00Z")
    calls = []
    assert run_once(db, lambda q: calls.append(q), now) == "Nothing to do."
    assert calls == []


def test_missed_nightly_runs_once_when_the_mac_wakes(db):
    db.set_setting(NIGHTLY_KEY, "2026-12-09T06:00:00Z")  # slept through last night
    calls = []
    out = run_once(db, lambda q: calls.append(q) or "run1", utc(2026, 12, 10, 14, 0))
    assert calls == [None] and "nightly" in out and "finished" in out
    assert db.get_setting(NIGHTLY_KEY) == "2026-12-10T06:00:00Z"
    assert json.loads(db.get_setting(RUNNER_KEY))["state"] == "finished"
    assert run_once(db, lambda q: calls.append(q), utc(2026, 12, 10, 14, 5)) == "Nothing to do."


def test_requested_crawl_uses_its_query_and_clears_the_flag(db):
    db.set_setting(NIGHTLY_KEY, "2026-12-10T06:00:00Z")
    db.set_setting(REQUEST_KEY, json.dumps({"requested_at": "2026-12-10T15:00:00Z", "query": " invoicing "}))
    seen = []
    run_once(db, lambda q: seen.append(q) or "r2", utc(2026, 12, 10, 15, 2))
    assert seen == ["invoicing"] and db.get_setting(REQUEST_KEY) == ""
    st = json.loads(db.get_setting(RUNNER_KEY))
    assert (st["state"], st["trigger"], st["run_id"]) == ("finished", "requested", "r2")


def test_failure_is_recorded_and_not_retried_forever(db):
    db.set_setting(NIGHTLY_KEY, "2026-12-10T06:00:00Z")
    db.set_setting(REQUEST_KEY, json.dumps({"requested_at": "2026-12-10T15:00:00Z"}))

    def boom(q):
        raise RuntimeError("source down")

    assert "failed" in run_once(db, boom, utc(2026, 12, 10, 15, 2))
    st = json.loads(db.get_setting(RUNNER_KEY))
    assert st["state"] == "failed" and "source down" in st["error"]
    assert run_once(db, boom, utc(2026, 12, 10, 15, 7)) == "Nothing to do."


def test_does_not_start_while_another_run_is_marked_running(db):
    db.set_setting(RUNNER_KEY, json.dumps({"state": "running", "updated_at": "2026-12-10T15:00:00Z"}))
    db.set_setting(REQUEST_KEY, json.dumps({"requested_at": "2026-12-10T15:01:00Z"}))
    assert "skipping" in run_once(db, lambda q: "x", utc(2026, 12, 10, 15, 5))
    # A run stuck for over 3 hours (Mac crashed) no longer blocks.
    assert "finished" in run_once(db, lambda q: "x", utc(2026, 12, 10, 19, 0))


def test_backfill_window_is_1_to_8_am_new_york_in_winter_and_summer():
    assert not in_backfill_window(utc(2026, 12, 13, 5, 59))   # 0:59 EST
    assert in_backfill_window(utc(2026, 12, 13, 6, 5))        # 1:05 EST
    assert in_backfill_window(utc(2026, 12, 13, 12, 5))       # 7:05 EST
    assert not in_backfill_window(utc(2026, 12, 13, 13, 5))   # 8:05 EST
    assert in_backfill_window(utc(2026, 7, 13, 5, 5))         # 1:05 EDT
    assert not in_backfill_window(utc(2026, 7, 13, 12, 5))    # 8:05 EDT


def test_backfill_slice_runs_one_source_inside_the_window_only(db):
    calls = []
    crawl = lambda sources: calls.append(sources) or "run1"
    assert "window" in run_backfill_slice(db, crawl, utc(2026, 12, 13, 14, 5))
    assert calls == []
    assert "finished" in run_backfill_slice(db, crawl, utc(2026, 12, 13, 7, 5))
    assert calls == [["hackernews"]]
    # the crawl records its start; the next tick inside the hour gap does nothing
    db.set_setting("backfill_at:hackernews", "2026-12-13T07:05:00+00:00")
    assert "due" in run_backfill_slice(db, crawl, utc(2026, 12, 13, 7, 40))
    db.set_setting(RUNNER_KEY, json.dumps({"state": "finished"}))
    assert "finished" in run_backfill_slice(db, crawl, utc(2026, 12, 13, 8, 6))
    assert len(calls) == 2


def test_backfill_slice_waits_for_a_running_crawl_and_stops_when_done(db):
    db.set_setting(RUNNER_KEY, json.dumps({"state": "running", "updated_at": "2026-12-13T07:00:00Z"}))
    assert "running" in run_backfill_slice(db, lambda s: "x", utc(2026, 12, 13, 7, 5))
    db.set_setting(RUNNER_KEY, "")
    db.set_setting("last_crawl:hackernews", "2026-12-13T06:00:00+00:00")  # backfill finished
    assert "due" in run_backfill_slice(db, lambda s: "x", utc(2026, 12, 13, 8, 5))


def test_claude_code_client_runs_headless_without_api_key(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    (tmp_path / "reply.json").write_text(
        json.dumps({"type": "result", "is_error": False, "result": '```json\n{"ok": 1}\n```'})
    )
    fake.write_text(
        "#!/bin/sh\n"
        'echo "$@" > "$OUT/args"; echo "key=${ANTHROPIC_API_KEY:-unset}" > "$OUT/env"; cat > "$OUT/stdin"\n'
        'cat "$OUT/reply.json"\n'
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("OUT", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    client = ClaudeCodeLLMClient(binary=str(fake), model="sonnet", timeout=20)
    assert asyncio.run(client.complete_json("SYS", "USER")) == {"ok": 1}
    args = (tmp_path / "args").read_text()
    assert "-p" in args and "--no-session-persistence" in args and "--model sonnet" in args
    assert (tmp_path / "env").read_text().strip() == "key=unset"
    assert (tmp_path / "stdin").read_text() == "USER"


def test_claude_code_client_reports_cli_errors(tmp_path):
    fake = tmp_path / "claude"
    fake.write_text('#!/bin/sh\necho \'{"is_error":true,"result":"Not logged in"}\'\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    with pytest.raises(RuntimeError, match="Not logged in"):
        asyncio.run(ClaudeCodeLLMClient(binary=str(fake)).complete_json("s", "u"))


def test_sources_run_only_those_sources_and_keep_the_pending_request(db):
    now = utc(2026, 12, 10, 16, 0)
    db.set_setting(NIGHTLY_KEY, "2026-12-10T06:00:00Z")
    db.set_setting(REQUEST_KEY, json.dumps({"requested_by": "site"}))
    calls = []
    out = run_once(db, lambda q: calls.append(q) or "run-1", now, sources=["trustmrr"])
    assert calls == [["trustmrr"]] and "finished" in out
    assert db.get_setting(REQUEST_KEY)  # the site's pending request is untouched
