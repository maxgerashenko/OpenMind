"""Client for the Worker's runner API (worker/src/runner.js): the only way the Mac reaches the cloud.

The crawl itself runs against a throwaway local SQLite file. Raw signals are uploaded as soon as they
are saved (before anything is extracted or scored); the results are uploaded when the run ends.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any

import httpx

from openmind.storage.db import Database

RAW_TABLES = ["runs", "signals", "run_sources", "signal_inputs", "run_flow"]
RESULT_TABLES = ["runs", "pain_points", "ideas", "idea_inputs", "idea_matches", "idea_match_checks"]
CHUNK = 400


class RunnerAPIError(RuntimeError):
    pass


class RunnerClient:
    """get_setting / set_setting match Database, so macrunner works on either."""

    def __init__(self, base_url: str, key: str, client: httpx.Client | None = None) -> None:
        self.base = base_url.rstrip("/")
        self._c = client or httpx.Client(timeout=60.0)
        self._h = {"Authorization": f"Bearer {key}"}

    def _call(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        try:
            resp = self._c.request(method, self.base + path, headers=self._h, json=body)
        except httpx.HTTPError as exc:
            raise RunnerAPIError(f"Worker unreachable: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            try:
                msg = resp.json().get("error", "")
            except ValueError:
                msg = ""
            raise RunnerAPIError(f"Worker API {resp.status_code} on {path}: {msg}"[:300])
        return resp.json()

    def get_setting(self, key: str) -> str | None:
        return self._call("GET", f"/api/runner/settings/{key}").get("value")

    def set_setting(self, key: str, value: str) -> None:
        self._call("PUT", f"/api/runner/settings/{key}", {"value": value})

    def config(self) -> dict[str, Any]:
        return self._call("GET", "/api/runner/config")

    def ingest(self, run_id: str, tables: dict[str, list[dict[str, Any]]]) -> None:
        self._call("POST", "/api/runner/ingest", {"run_id": run_id, "tables": tables})


def _insert(conn: sqlite3.Connection, table: str, rows: list[dict[str, Any]], replace_all: bool = False) -> None:
    if replace_all:
        conn.execute(f"DELETE FROM {table}")
    for row in rows:
        keys = list(row)
        conn.execute(
            f"INSERT OR REPLACE INTO {table} ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
            [row[k] for k in keys],
        )


def seed_local(db: Database, cfg: dict[str, Any]) -> None:
    """Make the local crawl DB read the same sources, connections, boards and query as the cloud."""
    with db._connect() as conn:
        _insert(conn, "sources", cfg.get("sources") or [], replace_all=True)
        _insert(conn, "flow_edges", cfg.get("flow_edges") or [], replace_all=True)
        _insert(conn, "presets", cfg.get("presets") or [])
        if cfg.get("crawl_query"):
            _insert(conn, "settings", [{"key": "crawl_query", "value": cfg["crawl_query"]}])
        _insert(conn, "settings", cfg.get("crawl_state") or [])


CRAWL_STATE_PREFIXES = ("last_crawl:", "backfill_to:", "backfill_at:", "backfill_slow:", "fetched_history:", "page_cursor:")


def push_crawl_state(client: "RunnerClient", db: Database, before: dict[str, str]) -> int:
    """Write per-source crawl state that changed during a local crawl back to the Worker."""
    with db._connect() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    n = 0
    for key, value in rows:
        if key.startswith(CRAWL_STATE_PREFIXES) and before.get(key) != value:
            client.set_setting(key, value)
            n += 1
    return n


def _rows(path: Path, table: str, run_id: str) -> list[dict[str, Any]]:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        col = "id" if table == "runs" else "run_id"
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE {col} = ?", (run_id,))]
    finally:
        conn.close()


def upload(client: RunnerClient, path: Path, run_id: str, tables: list[str]) -> None:
    for table in tables:
        rows = _rows(path, table, run_id)
        for i in range(0, max(len(rows), 1), CHUNK):
            if rows[i : i + CHUNK]:
                client.ingest(run_id, {table: rows[i : i + CHUNK]})
