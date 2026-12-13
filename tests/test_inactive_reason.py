"""The stored "why this source is not collecting" label (sources.inactive_reason, migration 0015)."""

import sqlite3
from pathlib import Path

from openmind.sources import INACTIVE_REASONS, SEED_ROWS, SEED_SQL
from openmind.storage.db import Database

MIGRATION = Path(__file__).parent.parent / "migrations" / "0015_source_inactive_reason.sql"


def test_every_seeded_disabled_source_has_a_reason():
    disabled = {r[0] for r in SEED_ROWS if not r[4]}
    assert disabled <= set(INACTIVE_REASONS)
    assert all(0 < len(text) <= 60 for text in INACTIVE_REASONS.values())


def test_new_database_seeds_reasons_and_keeps_edits(tmp_path):
    path = tmp_path / "t.db"
    db = Database(path)
    by_id = {s.id: s for s in db.list_sources()}
    assert by_id["flippa"].inactive_reason == INACTIVE_REASONS["flippa"]
    assert by_id["hackernews"].inactive_reason == ""
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE sources SET inactive_reason = 'My own note' WHERE id = 'flippa'")
    assert {s.id: s for s in Database(path).list_sources()}["flippa"].inactive_reason == "My own note"


def test_old_database_gains_the_column(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, config_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)")
        conn.execute(SEED_SQL, ("reddit", "Reddit", "", "", 1, "{}", "2026-12-10T00:00:00+00:00"))
    by_id = {s.id: s for s in Database(path).list_sources()}
    assert by_id["reddit"].inactive_reason == INACTIVE_REASONS["reddit"]


def test_migration_matches_the_seed(tmp_path):
    conn = sqlite3.connect(tmp_path / "m.db")
    conn.execute("CREATE TABLE sources (id TEXT PRIMARY KEY, name TEXT, description TEXT, url TEXT, enabled INTEGER, config_json TEXT, created_at TEXT)")
    for row in SEED_ROWS:
        conn.execute(SEED_SQL, row)
    conn.executescript(MIGRATION.read_text())
    stored = {r[0]: r[1] for r in conn.execute("SELECT id, inactive_reason FROM sources WHERE inactive_reason != ''")}
    assert stored == INACTIVE_REASONS
    seeds = {r[0]: r for r in SEED_ROWS}
    assert conn.execute("SELECT description FROM sources WHERE id = 'flippa'").fetchone()[0] == seeds["flippa"][2]
