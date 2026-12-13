"""Run the crawl on a Mac, pulling work through the Worker API (no tunnel, nothing listens on the Mac).

A launchd job calls `openmind mac-run` every few minutes. Each call:
  1. looks for work: a "crawl requested" flag set by the Worker's Run crawl button, or the
     nightly 1:00 AM New York slot that has not been run yet (catches up after sleep),
  2. runs the crawl and records running / finished / failed through the Worker API for the site.

State lives in the Worker's `settings` table (JSON values) and is reached only through /api/runner/settings/:key.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from typing import Callable
from zoneinfo import ZoneInfo

from openmind.storage.db import Database

REQUEST_KEY = "crawl_request"      # {requested_at, requested_by, query}; empty when none pending
RUNNER_KEY = "mac_runner"          # {state, trigger, started_at, updated_at, run_id, error}
HEARTBEAT_KEY = "mac_heartbeat"    # ISO time of the last poll
NIGHTLY_KEY = "mac_last_nightly"   # ISO time of the nightly slot that was last started
NY = ZoneInfo("America/New_York")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def latest_nightly_slot(now: datetime) -> datetime:
    """The most recent 1:00 AM New York at or before `now` (DST-correct), in UTC."""
    local = now.astimezone(NY)
    slot = local.replace(hour=1, minute=0, second=0, microsecond=0)
    if slot > local:
        slot -= timedelta(days=1)
        slot = slot.replace(hour=1, minute=0, second=0, microsecond=0)
    return slot.astimezone(timezone.utc)


@dataclass
class Job:
    trigger: str           # "requested" | "nightly"
    query: str | None
    slot: datetime | None  # nightly slot this job covers


def _load(db: Database, key: str) -> dict:
    raw = db.get_setting(key)
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def find_job(db: Database, now: datetime) -> Job | None:
    """A requested crawl wins over the nightly one; nightly runs once per slot."""
    req = _load(db, REQUEST_KEY)
    if req.get("requested_at"):
        query = req.get("query")
        return Job("requested", query.strip() if isinstance(query, str) and query.strip() else None, None)
    slot = latest_nightly_slot(now)
    last = db.get_setting(NIGHTLY_KEY) or ""
    if not last or datetime.fromisoformat(last.replace("Z", "+00:00")) < slot:
        return Job("nightly", None, slot)
    return None


def _set_state(db: Database, now: datetime, **fields) -> None:
    state = _load(db, RUNNER_KEY)
    state.update(fields, updated_at=_iso(now))
    db.set_setting(RUNNER_KEY, json.dumps(state))


def run_once(
    db: Database,
    crawl: Callable[[str | None], str | None],
    now: datetime | None = None,
    force: bool = False,
    sources: list[str] | None = None,
) -> str:
    """One poll. `crawl(query)` runs the pipeline and returns the new run id (or raises).

    `sources` runs a one-off crawl of only those sources, now: it ignores the schedule and leaves any
    pending "crawl requested" flag and the nightly slot alone.

    Returns a short human line for the launchd log.
    """
    now = now or _now()
    state = _load(db, RUNNER_KEY)
    if state.get("state") == "running":
        started = state.get("updated_at") or ""
        fresh = started and now - datetime.fromisoformat(started.replace("Z", "+00:00")) < timedelta(hours=3)
        if fresh and not (force or sources):
            return "Another crawl is marked running by the Worker; skipping."
    job = Job("requested", None, None) if (force or sources) else find_job(db, now)
    if job is None:
        return "Nothing to do."
    # Claim the job before crawling: clear the request, remember the slot, mark running.
    if job.trigger == "requested" and not sources:
        db.set_setting(REQUEST_KEY, "")
    if job.slot:
        db.set_setting(NIGHTLY_KEY, _iso(job.slot))
    db.set_setting(RUNNER_KEY, json.dumps({
        "state": "running", "trigger": job.trigger, "started_at": _iso(now),
        "updated_at": _iso(now), "run_id": None, "error": "",
    }))
    try:
        run_id = crawl(list(sources) if sources else job.query)
    except Exception as exc:  # the pipeline already saved the run as failed
        _set_state(db, _now(), state="failed", error=str(exc)[:300])
        return f"Crawl ({job.trigger}) failed: {str(exc)[:200]}"
    _set_state(db, _now(), state="finished", run_id=run_id, error="")
    return f"Crawl ({job.trigger}) finished: run {run_id}."


# Overnight backfill: one 7-day slice an hour while it is 1:00-8:00 AM in New York. A launchd job
# calls this every hour; outside the window, or inside a source's gap, it does nothing.
BACKFILL_FIRST_HOUR = 1
BACKFILL_LAST_HOUR = 7  # last slice starts in the 7:xx hour, so the window closes by 8:00


def in_backfill_window(now: datetime) -> bool:
    return BACKFILL_FIRST_HOUR <= now.astimezone(NY).hour <= BACKFILL_LAST_HOUR


def run_backfill_slice(
    db: Database,
    crawl: Callable[[list[str]], str | None],
    now: datetime | None = None,
    force: bool = False,
) -> str:
    """One hourly tick: crawl one backfill slice for the sources that still have history to fetch.

    `force` ignores the 1-8 AM window (never the per-source gap or the busy check).
    """
    from openmind.pipeline import BACKFILL_AT_PREFIX, BACKFILL_SOURCES, _in_gap, backfill_pending

    now = now or _now()
    if not force and not in_backfill_window(now):
        return "Outside the 1-8 AM New York backfill window."
    state = _load(db, RUNNER_KEY)
    if state.get("state") == "running":
        updated = state.get("updated_at") or ""
        if updated and now - datetime.fromisoformat(updated.replace("Z", "+00:00")) < timedelta(hours=3):
            return "Another crawl is running; skipping this slice."
    pending = [s for s in backfill_pending(db, sorted(BACKFILL_SOURCES)) if not _in_gap(db, s, now)]
    if not pending:
        return "No backfill slice due."
    db.set_setting(RUNNER_KEY, json.dumps({
        "state": "running", "trigger": "backfill", "started_at": _iso(now),
        "updated_at": _iso(now), "run_id": None, "error": "",
    }))
    try:
        run_id = crawl(pending)
    except Exception as exc:
        _set_state(db, _now(), state="failed", error=str(exc)[:300])
        return f"Backfill slice failed: {str(exc)[:200]}"
    _set_state(db, _now(), state="finished", run_id=run_id, error="")
    return f"Backfill slice ({', '.join(pending)}) finished: run {run_id}."
