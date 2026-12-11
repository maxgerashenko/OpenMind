"""Run the crawl on a Mac, pulling work through the Worker API (no tunnel, nothing listens on the Mac).

A launchd job calls `openmind mac-run` every few minutes. Each call:
  1. writes a heartbeat through the Worker API (so the site can say whether the Mac is online),
  2. looks for work: a "crawl requested" flag set by the Worker's Run crawl button, or the
     nightly 1:00 AM New York slot that has not been run yet (catches up after sleep),
  3. runs the crawl and records running / finished / failed through the Worker API for the site.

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
) -> str:
    """One poll. `crawl(query)` runs the pipeline and returns the new run id (or raises).

    Returns a short human line for the launchd log.
    """
    now = now or _now()
    db.set_setting(HEARTBEAT_KEY, _iso(now))
    state = _load(db, RUNNER_KEY)
    if state.get("state") == "running":
        started = state.get("updated_at") or ""
        fresh = started and now - datetime.fromisoformat(started.replace("Z", "+00:00")) < timedelta(hours=3)
        if fresh and not force:
            return "Another crawl is marked running by the Worker; skipping."
    job = Job("requested", None, None) if force else find_job(db, now)
    if job is None:
        return "Nothing to do."
    # Claim the job before crawling: clear the request, remember the slot, mark running.
    if job.trigger == "requested":
        db.set_setting(REQUEST_KEY, "")
    if job.slot:
        db.set_setting(NIGHTLY_KEY, _iso(job.slot))
    db.set_setting(RUNNER_KEY, json.dumps({
        "state": "running", "trigger": job.trigger, "started_at": _iso(now),
        "updated_at": _iso(now), "run_id": None, "error": "",
    }))
    try:
        run_id = crawl(job.query)
    except Exception as exc:  # the pipeline already saved the run as failed
        _set_state(db, _now(), state="failed", error=str(exc)[:300])
        return f"Crawl ({job.trigger}) failed: {str(exc)[:200]}"
    _set_state(db, _now(), state="finished", run_id=run_id, error="")
    return f"Crawl ({job.trigger}) finished: run {run_id}."
