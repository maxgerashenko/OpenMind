"""SQLite persistence layer for runs, crawled signals, pain points, ideas, and presets."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
from pathlib import Path
import sqlite3
import logging
from typing import Any, Iterator

from openmind.matching import MATCH_SCHEMA_SQL, MATCH_VERSION, matches_json, match_idea
from openmind.models import (
    is_pain_signal,
    BusinessIdea,
    CriterionScore,
    DiscoveryRun,
    PainPoint,
    RawSignal,
    SelectionPreset,
    SourceType,
)
from openmind.sources import (
    CRAWL_QUERY_KEY,
    DEFAULT_CRAWL_QUERY,
    INACTIVE_REASON_SEED_SQL,
    INACTIVE_REASONS,
    SEED_ROWS,
    SEED_SQL,
    SETTINGS_SEED_ROWS,
    SETTINGS_SEED_SQL,
    Source,
)
from openmind.niche import MATCH_VERSION, CompanyIndex, compute_company_inputs, idea_niche_text

YC_VERSION_KEY = "yc_inputs_version"  # which matching rule the stored idea values were computed with
from openmind.flow import (
    FLOW_EDGE_SEED_SQL,
    FLOW_SCHEMA_SQL,
    compute_idea_inputs,
    compute_signal_inputs,
    connections_from_edges,
    flow_edge_seed_rows,
)
from openmind.storage.d1 import D1Connection, D1Error
from openmind.presets import BUILTIN_PRESETS, BUILTIN_PRESETS_BY_ID, evaluate_idea_with_preset


logger = logging.getLogger(__name__)

BASE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    query TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    preset_id TEXT NOT NULL,
    status TEXT NOT NULL,
    llm_provider TEXT NOT NULL,
    signal_count INTEGER NOT NULL DEFAULT 0,
    pain_point_count INTEGER NOT NULL DEFAULT 0,
    idea_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    url TEXT NOT NULL,
    author TEXT NOT NULL,
    community TEXT NOT NULL,
    engagement_score INTEGER NOT NULL,
    comment_count INTEGER NOT NULL,
    published_at TEXT,
    crawled_at TEXT NOT NULL,
    query TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    UNIQUE(run_id, source, external_id)
);

-- Database-level rule against repeats across runs. Partial: only rows crawled from this date on,
-- because older rows hold repeats that are kept until Max decides to clean them up.
CREATE UNIQUE INDEX IF NOT EXISTS idx_signals_source_ext_new
    ON signals(source, external_id) WHERE crawled_at >= '2026-12-13T12:00:00';

CREATE TABLE IF NOT EXISTS pain_points (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    target_persona TEXT NOT NULL,
    severity REAL NOT NULL,
    frequency_signal TEXT NOT NULL,
    existing_workarounds_json TEXT NOT NULL,
    evidence_quotes_json TEXT NOT NULL,
    signal_ids_json TEXT NOT NULL,
    source_urls_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    pain_point_id TEXT NOT NULL,
    title TEXT NOT NULL,
    one_liner TEXT NOT NULL,
    problem_statement TEXT NOT NULL,
    target_icp TEXT NOT NULL,
    solution_concept TEXT NOT NULL,
    monetization_model TEXT NOT NULL,
    distribution_wedge TEXT NOT NULL,
    mvp_scope TEXT NOT NULL,
    assumptions_json TEXT NOT NULL,
    experiments_json TEXT NOT NULL,
    kill_criteria_json TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    criterion_scores_json TEXT NOT NULL,
    source_urls_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    target_builder TEXT NOT NULL,
    weights_json TEXT NOT NULL,
    min_criterion_scores_json TEXT NOT NULL,
    min_selected_score REAL NOT NULL,
    min_validate_score REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    inactive_reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def idea_key(title: str) -> str:
    """Identity of an idea's underlying problem: the title without the per-run '#n:' counter."""
    t = re.sub(r"#\d+\s*:", ":", title or "")
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


class Database:
    """Store for OpenMind artifacts: local SQLite by default, Cloudflare D1 when configured."""

    def __init__(
        self,
        db_path: Path | str,
        d1: tuple[str, str, str] | None = None,
    ) -> None:
        """`d1` is (account_id, database_id, api_token); omit for local SQLite."""
        self.db_path = Path(db_path)
        self._d1 = d1
        if not d1 and str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @classmethod
    def from_settings(cls, settings: Any) -> "Database":
        """Use D1 when fully configured and reachable; otherwise fall back to local SQLite."""
        creds = (settings.d1_account_id, settings.d1_database_id, settings.d1_api_token)
        if all(creds):
            try:
                return cls(settings.db_path, d1=creds)
            except D1Error as exc:
                logger.warning("Cloudflare D1 unavailable (%s); using local SQLite.", exc)
        return cls(settings.db_path)

    @property
    def backend(self) -> str:
        return "d1" if self._d1 else "sqlite"

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self._d1:
            conn = D1Connection(*self._d1)
            try:
                yield conn
            finally:
                conn.close()
            return
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(BASE_SCHEMA_SQL)
            # Canvas flow tables (additive: new tables only, existing ones are untouched).
            conn.executescript(FLOW_SCHEMA_SQL)
            conn.executescript(MATCH_SCHEMA_SQL)
            for row in SETTINGS_SEED_ROWS:
                conn.execute(SETTINGS_SEED_SQL, row)
            # Idempotent seed: never overwrites rows that were edited in the table.
            for row in SEED_ROWS:
                conn.execute(SEED_SQL, row)
            # sources gained the "why it is not collecting" label after it first shipped (migration 0015).
            try:
                conn.execute("ALTER TABLE sources ADD COLUMN inactive_reason TEXT NOT NULL DEFAULT ''")
            except Exception as e:  # column already there
                if "duplicate column" not in str(e).lower():
                    raise
            conn.executemany(INACTIVE_REASON_SEED_SQL, [(reason, sid) for sid, reason in INACTIVE_REASONS.items()])
            # One batch (one round trip on D1); OR IGNORE keeps connections edited in the app.
            conn.executemany(FLOW_EDGE_SEED_SQL, flow_edge_seed_rows())
            # run_sources gained health columns after it first shipped (migration 0008).
            for col in ("returned", "dated", "engaged"):
                try:
                    conn.execute(f"ALTER TABLE run_sources ADD COLUMN {col} INTEGER")
                except Exception as e:  # column already there
                    if "duplicate column" not in str(e).lower():
                        raise

    def list_sources(self, enabled_only: bool = False) -> list[Source]:
        sql = "SELECT * FROM sources"
        if enabled_only:
            sql += " WHERE enabled = 1"
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY created_at, id").fetchall()
        return [Source.from_row(r) for r in rows]

    def source_stats(self) -> dict[str, dict[str, Any]]:
        """Per-source signal counts and last crawl time, straight from the signals table."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source, COUNT(*) AS n, MAX(crawled_at) AS last FROM signals GROUP BY source"
            ).fetchall()
        return {r["source"]: {"signals": int(r["n"]), "last_crawled_at": r["last"]} for r in rows}

    def get_setting(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_crawl_query(self) -> str:
        """The stored crawl query (settings table); falls back to the seed default."""
        return (self.get_setting(CRAWL_QUERY_KEY) or "").strip() or DEFAULT_CRAWL_QUERY

    # ---- Canvas flow: connections, input values, per-source crawl outcome ----

    def list_flow_edges(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT from_type, from_id, to_type, to_id, active, origin, updated_at, updated_by "
                "FROM flow_edges ORDER BY from_type, from_id, to_type, to_id"
            ).fetchall()
        return [{**dict(r), "active": bool(r["active"])} for r in rows]

    def set_flow_edge(
        self, from_type: str, from_id: str, to_type: str, to_id: str,
        active: bool, updated_by: str = "",
    ) -> None:
        """Connect (active) or disconnect an edge. Rows are never deleted, so the seed cannot
        bring a removed connection back."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at, updated_by) "
                "VALUES (?, ?, ?, ?, ?, 'user', ?, ?) "
                "ON CONFLICT(from_type, from_id, to_type, to_id) DO UPDATE SET "
                "active = excluded.active, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                (from_type, from_id, to_type, to_id, 1 if active else 0,
                 datetime.now(timezone.utc).isoformat(), updated_by),
            )

    def get_hypothesis_connections(self) -> dict[str, set[str]]:
        """Hypothesis id -> inputs its heuristic formula may read right now."""
        return connections_from_edges(self.list_flow_edges())

    def _insert_many(self, sql: str, rows: list[tuple[Any, ...]]) -> int:
        if not rows:
            return 0
        with self._connect() as conn:
            if self._d1:
                return conn.executemany(sql, rows)
            return sum(conn.execute(sql, row).rowcount for row in rows)

    def save_signal_inputs(self, run_id: str, signals: list[RawSignal]) -> int:
        """Compute and store every input each signal carries. Safe to repeat."""
        rows = [
            (sig.id, run_id, sig.source.value, input_id, num, text)
            for sig in signals
            for input_id, num, text in compute_signal_inputs(sig)
        ]
        return self._insert_many(
            "INSERT OR REPLACE INTO signal_inputs (signal_id, run_id, source, input_id, value_num, value_text) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )

    def save_idea_inputs(
        self, run_id: str, ideas: list[BusinessIdea],
        pain_points: list[PainPoint], signals: list[RawSignal],
        companies: CompanyIndex | None = None, query: str = "",
    ) -> int:
        """Store the input values behind each idea (its pain point plus linked posts, and the
        funded companies in its niche when a company directory is given)."""
        pp_by_id = {pp.id: pp for pp in pain_points}
        sig_by_id = {s.id: s for s in signals}
        rows: list[tuple[Any, ...]] = []
        for idea in ideas:
            pp = pp_by_id.get(idea.pain_point_id)
            if pp is None:
                continue
            linked = [sig_by_id[sid] for sid in pp.signal_ids if sid in sig_by_id]
            rows += [(idea.id, run_id, input_id, num, text) for input_id, num, text in compute_idea_inputs(pp, linked)]
            rows += [
                (idea.id, run_id, input_id, num, text)
                for input_id, num, text in compute_company_inputs(idea_niche_text(idea, pp), companies, query)
            ]
        return self._insert_many(
            "INSERT OR REPLACE INTO idea_inputs (idea_id, run_id, input_id, value_num, value_text) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )

    def get_signal_inputs(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM signal_inputs WHERE run_id = ? ORDER BY signal_id, input_id", (run_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_idea_inputs(self, idea_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM idea_inputs WHERE idea_id = ? ORDER BY input_id", (idea_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def save_run_sources(self, run_id: str, report: list[dict[str, Any]]) -> None:
        self._insert_many(
            "INSERT OR REPLACE INTO run_sources "
            "(run_id, source_id, status, signal_count, error, returned, dated, engaged) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(run_id, r["source_id"], r["status"], r["signal_count"], r["error"],
              r.get("returned"), r.get("dated"), r.get("engaged")) for r in report],
        )

    def get_run_sources(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM run_sources WHERE run_id = ? ORDER BY source_id", (run_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def save_run_flow(self, run_id: str, scoring_mode: str, connections: dict[str, set[str]]) -> None:
        """Snapshot of the wiring a run was scored with."""
        payload = json.dumps({k: sorted(v) for k, v in sorted(connections.items())})
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO run_flow (run_id, scoring_mode, connections_json) VALUES (?, ?, ?)",
                (run_id, scoring_mode, payload),
            )

    def backfill_inputs(self) -> dict[str, int]:
        """Compute inputs for runs saved before an input existed (flow tables, post type, age, threads). Idempotent."""
        with self._connect() as conn:
            run_ids = [
                r["id"] for r in conn.execute(
                    "SELECT id FROM runs WHERE id NOT IN "
                    "(SELECT DISTINCT run_id FROM signal_inputs WHERE input_id = 'threads') "
                    "AND id IN (SELECT DISTINCT run_id FROM signals "
                    "WHERE source IN ('hackernews', 'reddit', 'web', 'rss'))"
                ).fetchall()
            ]
        done = {"runs": 0, "signal_inputs": 0, "idea_inputs": 0}
        for run_id in run_ids:
            signals = self.get_signals(run_id)
            done["signal_inputs"] += self.save_signal_inputs(run_id, signals)
            done["idea_inputs"] += self.save_idea_inputs(
                run_id, self.get_ideas(run_id), self.get_pain_points(run_id), signals
            )
            done["runs"] += 1
        return done

    def company_index(self) -> CompanyIndex:
        """Every stored Y Combinator company, prepared for matching ideas to their niche."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, run_id, external_id, title, body, url, metadata_json FROM signals WHERE source = ?",
                (SourceType.Y_COMBINATOR.value,),
            ).fetchall()
        return CompanyIndex([
            RawSignal(
                id=r["id"], run_id=r["run_id"], source=SourceType.Y_COMBINATOR, external_id=r["external_id"],
                title=r["title"], body=r["body"] or "", url=r["url"], metadata=json.loads(r["metadata_json"] or "{}"),
            )
            for r in rows
        ])

    def backfill_company_inputs(self) -> dict[str, int]:
        """Fill the Y Combinator inputs for ideas and company records stored before they existed. Idempotent."""
        done = {"ideas": 0, "company_signals": 0}
        with self._connect() as conn:
            todo_signals = conn.execute(
                "SELECT COUNT(*) AS n FROM signals WHERE source = ? AND id NOT IN "
                "(SELECT signal_id FROM signal_inputs WHERE input_id = 'yc_companies')",
                (SourceType.Y_COMBINATOR.value,),
            ).fetchone()["n"]
            # A changed matching rule makes every stored idea value stale: recompute them all.
            stale = self.get_setting(YC_VERSION_KEY) != MATCH_VERSION
            todo_ideas = [
                r["id"] for r in conn.execute(
                    "SELECT id FROM ideas" if stale else
                    "SELECT id FROM ideas WHERE id NOT IN "
                    "(SELECT idea_id FROM idea_inputs WHERE input_id = 'yc_companies')"
                ).fetchall()
            ]
        if not todo_signals and not todo_ideas:
            return done
        index = self.company_index()
        if not len(index):
            return done
        if todo_signals:
            with self._connect() as conn:
                have = {
                    r["signal_id"] for r in conn.execute(
                        "SELECT signal_id FROM signal_inputs WHERE input_id = 'yc_companies'"
                    ).fetchall()
                }
            by_run: dict[str, list[RawSignal]] = {}
            for company, _, _ in index.rows:
                if company.id not in have:
                    by_run.setdefault(company.run_id, []).append(company)
            for run_id, companies in by_run.items():
                self.save_signal_inputs(run_id, companies)
                done["company_signals"] += len(companies)
        if todo_ideas:
            wanted = set(todo_ideas)
            queries = {r.id: r.query for r in self.list_runs(limit=100_000)}
            pps: dict[str, dict[str, PainPoint]] = {}
            rows: list[tuple[Any, ...]] = []
            for idea in self.get_ideas():
                if idea.id not in wanted:
                    continue
                if idea.run_id not in pps:
                    pps[idea.run_id] = {p.id: p for p in self.get_pain_points(idea.run_id)}
                found = compute_company_inputs(
                    idea_niche_text(idea, pps[idea.run_id].get(idea.pain_point_id)), index, queries.get(idea.run_id, "")
                )
                rows += [(idea.id, idea.run_id, input_id, num, text) for input_id, num, text in found]
                done["ideas"] += 1
            if stale:
                with self._connect() as conn:
                    conn.execute("DELETE FROM idea_inputs WHERE input_id LIKE 'yc\\_%' ESCAPE '\\'")
            self._insert_many(
                "INSERT OR REPLACE INTO idea_inputs (idea_id, run_id, input_id, value_num, value_text) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
        self.set_setting(YC_VERSION_KEY, MATCH_VERSION)
        return done

    def save_idea_matches(
        self, run_id: str, ideas: list[BusinessIdea], pain_points: list[PainPoint],
        pain_signals: list[RawSignal], listings: list[RawSignal], query: str = "",
        promo_signals: list[RawSignal] | None = None,
    ) -> dict[str, int]:
        """Link each idea to real apps (launch posts, for-sale listings) and record that it was checked."""
        pp_by_id = {pp.id: pp for pp in pain_points}
        sig_by_id = {s.id: s for s in pain_signals}
        now = datetime.now(timezone.utc).isoformat()
        match_rows: list[tuple[Any, ...]] = []
        check_rows: list[tuple[Any, ...]] = []
        for idea in ideas:
            pp = pp_by_id.get(idea.pain_point_id)
            linked = [sig_by_id[sid] for sid in (pp.signal_ids if pp else []) if sid in sig_by_id]
            found = match_idea(idea, pp, linked, listings, query, promo_signals or [])
            check_rows.append((idea.id, run_id, MATCH_VERSION, len(listings), len(found), now))
            match_rows += [
                (idea.id, run_id, m["signal_id"], m["kind"], m["app_name"], m["app_url"], m["source"],
                 m["method"], m["confidence"], m["reason"], m["matched_terms"], matches_json(m["details"]), now)
                for m in found
            ]
        with self._connect() as conn:
            if ideas:
                ids = [i.id for i in ideas]
                marks = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM idea_matches WHERE idea_id IN ({marks})", tuple(ids))
        n = self._insert_many(
            "INSERT OR REPLACE INTO idea_matches (idea_id, run_id, signal_id, kind, app_name, app_url, source, "
            "method, confidence, reason, matched_terms, details_json, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            match_rows,
        )
        self._insert_many(
            "INSERT OR REPLACE INTO idea_match_checks (idea_id, run_id, version, listings_considered, matches, checked_at) "
            "VALUES (?,?,?,?,?,?)",
            check_rows,
        )
        return {"ideas": len(check_rows), "matches": n}

    def get_idea_matches(self, idea_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM idea_matches WHERE idea_id = ? ORDER BY confidence DESC, app_name", (idea_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def backfill_matches(self) -> dict[str, int]:
        """Link ideas saved before matching existed (or under older rules). Idempotent."""
        with self._connect() as conn:
            run_ids = [
                r["id"] for r in conn.execute(
                    "SELECT DISTINCT i.run_id AS id FROM ideas i LEFT JOIN idea_match_checks c "
                    "ON c.idea_id = i.id AND c.version = ? WHERE c.idea_id IS NULL",
                    (MATCH_VERSION,),
                ).fetchall()
            ]
        done = {"runs": 0, "ideas": 0, "matches": 0}
        for run_id in run_ids:
            run = self.get_run(run_id)
            signals = self.get_signals(run_id)
            res = self.save_idea_matches(
                run_id, self.get_ideas(run_id), self.get_pain_points(run_id),
                [s for s in signals if is_pain_signal(s)], [s for s in signals if not is_pain_signal(s) and s.metadata.get("signal_kind") == "listing"],
                run.query if run else "",
                promo_signals=[s for s in signals if s.metadata.get("signal_kind") == "promo"],
            )
            done["runs"] += 1
            done["ideas"] += res["ideas"]
            done["matches"] += res["matches"]
        return done

    def save_run(self, run: DiscoveryRun) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, query, sources_json, preset_id, status, llm_provider,
                    signal_count, pain_point_count, idea_count, error, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    llm_provider = excluded.llm_provider,
                    signal_count = excluded.signal_count,
                    pain_point_count = excluded.pain_point_count,
                    idea_count = excluded.idea_count,
                    error = excluded.error,
                    completed_at = excluded.completed_at
                """,
                (
                    run.id,
                    run.query,
                    json.dumps([s.value for s in run.sources]),
                    run.preset_id,
                    run.status,
                    run.llm_provider,
                    run.signal_count,
                    run.pain_point_count,
                    run.idea_count,
                    run.error,
                    run.created_at.isoformat(),
                    run.completed_at.isoformat() if run.completed_at else None,
                ),
            )

    def get_run(self, run_id: str) -> DiscoveryRun | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return self._row_to_run(row) if row else None

    def list_runs(self, limit: int = 50) -> list[DiscoveryRun]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    def seen_post_keys(self, exclude_run_id: str = "") -> set[tuple[str, str]]:
        """(source, external_id) of every item (post, listing, review, episode) saved by an earlier run."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT source, external_id FROM signals WHERE run_id != ?",
                (exclude_run_id,),
            ).fetchall()
        return {(r["source"], r["external_id"]) for r in rows}

    def existing_idea_keys(self) -> set[str]:
        """Normalized problem keys of every idea already stored (see idea_key)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT title FROM ideas").fetchall()
        return {idea_key(r["title"]) for r in rows}

    def save_signals(self, run_id: str, signals: list[RawSignal]) -> int:
        if not signals:
            return 0
        rows = [
            (
                sig.id,
                run_id,
                sig.source.value,
                sig.external_id,
                sig.title,
                sig.body,
                sig.url,
                sig.author,
                sig.community,
                sig.engagement_score,
                sig.comment_count,
                sig.published_at.isoformat() if sig.published_at else None,
                sig.crawled_at.isoformat(),
                sig.query,
                json.dumps(sig.metadata),
            )
            for sig in signals
        ]
        # Insert only if no earlier run already stored this (source, external_id): a second,
        # overlapping crawl (Mac and GitHub, say) cannot add repeats.
        sql = """
            INSERT OR IGNORE INTO signals (
                id, run_id, source, external_id, title, body, url, author,
                community, engagement_score, comment_count, published_at,
                crawled_at, query, metadata_json
            ) SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            WHERE NOT EXISTS (
                SELECT 1 FROM signals WHERE source = ? AND external_id = ? AND run_id != ?
            )
            """
        rows = [r + (r[2], r[3], r[1]) for r in rows]
        with self._connect() as conn:
            if self._d1:
                return conn.executemany(sql, rows)
            saved = 0
            for row in rows:
                saved += conn.execute(sql, row).rowcount
            return saved

    def get_signals(self, run_id: str) -> list[RawSignal]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM signals WHERE run_id = ? ORDER BY engagement_score DESC",
                (run_id,),
            ).fetchall()
        return [
            RawSignal(
                id=r["id"],
                run_id=r["run_id"],
                source=SourceType(r["source"]),
                external_id=r["external_id"],
                title=r["title"],
                body=r["body"],
                url=r["url"],
                author=r["author"],
                community=r["community"],
                engagement_score=r["engagement_score"],
                comment_count=r["comment_count"],
                published_at=(
                    datetime.fromisoformat(r["published_at"])
                    if r["published_at"]
                    else None
                ),
                crawled_at=datetime.fromisoformat(r["crawled_at"]),
                query=r["query"],
                metadata=json.loads(r["metadata_json"]),
            )
            for r in rows
        ]

    def save_pain_points(self, run_id: str, pain_points: list[PainPoint]) -> None:
        with self._connect() as conn:
            for pp in pain_points:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO pain_points (
                        id, run_id, title, summary, target_persona, severity,
                        frequency_signal, existing_workarounds_json, evidence_quotes_json,
                        signal_ids_json, source_urls_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pp.id,
                        run_id,
                        pp.title,
                        pp.summary,
                        pp.target_persona,
                        pp.severity,
                        pp.frequency_signal,
                        json.dumps(pp.existing_workarounds),
                        json.dumps(pp.evidence_quotes),
                        json.dumps(pp.signal_ids),
                        json.dumps(pp.source_urls),
                    ),
                )

    def get_pain_points(self, run_id: str) -> list[PainPoint]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pain_points WHERE run_id = ? ORDER BY severity DESC",
                (run_id,),
            ).fetchall()
        return [
            PainPoint(
                id=r["id"],
                run_id=r["run_id"],
                title=r["title"],
                summary=r["summary"],
                target_persona=r["target_persona"],
                severity=r["severity"],
                frequency_signal=r["frequency_signal"],
                existing_workarounds=json.loads(r["existing_workarounds_json"]),
                evidence_quotes=json.loads(r["evidence_quotes_json"]),
                signal_ids=json.loads(r["signal_ids_json"]),
                source_urls=json.loads(r["source_urls_json"]),
            )
            for r in rows
        ]

    def save_ideas(self, run_id: str, ideas: list[BusinessIdea]) -> None:
        with self._connect() as conn:
            for idea in ideas:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO ideas (
                        id, run_id, pain_point_id, title, one_liner, problem_statement,
                        target_icp, solution_concept, monetization_model, distribution_wedge,
                        mvp_scope, assumptions_json, experiments_json, kill_criteria_json,
                        tags_json, criterion_scores_json, source_urls_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        idea.id,
                        run_id,
                        idea.pain_point_id,
                        idea.title,
                        idea.one_liner,
                        idea.problem_statement,
                        idea.target_icp,
                        idea.solution_concept,
                        idea.monetization_model,
                        idea.distribution_wedge,
                        idea.mvp_scope,
                        json.dumps(idea.assumptions_to_test),
                        json.dumps(idea.validation_experiments),
                        json.dumps(idea.kill_criteria),
                        json.dumps(idea.tags),
                        json.dumps([cs.model_dump() for cs in idea.criterion_scores]),
                        json.dumps(idea.source_urls),
                        idea.created_at.isoformat(),
                    ),
                )

    def get_ideas(self, run_id: str | None = None) -> list[BusinessIdea]:
        with self._connect() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM ideas WHERE run_id = ? ORDER BY created_at DESC",
                    (run_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ideas ORDER BY created_at DESC"
                ).fetchall()
        return [self._row_to_idea(r) for r in rows]

    def get_idea(self, idea_id: str) -> BusinessIdea | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM ideas WHERE id = ?", (idea_id,)).fetchone()
        return self._row_to_idea(row) if row else None

    def save_preset(self, preset: SelectionPreset) -> SelectionPreset:
        if preset.id in BUILTIN_PRESETS_BY_ID:
            raise ValueError(f"Cannot overwrite built-in preset '{preset.id}'.")
        stored = preset.model_copy(update={"is_builtin": False})
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO presets (
                    id, name, description, target_builder, weights_json,
                    min_criterion_scores_json, min_selected_score, min_validate_score, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    target_builder = excluded.target_builder,
                    weights_json = excluded.weights_json,
                    min_criterion_scores_json = excluded.min_criterion_scores_json,
                    min_selected_score = excluded.min_selected_score,
                    min_validate_score = excluded.min_validate_score
                """,
                (
                    stored.id,
                    stored.name,
                    stored.description,
                    stored.target_builder,
                    json.dumps(stored.weights),
                    json.dumps(stored.min_criterion_scores),
                    stored.min_selected_score,
                    stored.min_validate_score,
                    stored.created_at.isoformat(),
                ),
            )
        return stored

    def delete_preset(self, preset_id: str) -> bool:
        if preset_id in BUILTIN_PRESETS_BY_ID:
            raise ValueError(f"Cannot delete built-in preset '{preset_id}'.")
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM presets WHERE id = ?", (preset_id,))
            return cur.rowcount > 0

    def list_presets(self) -> list[SelectionPreset]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM presets ORDER BY created_at DESC").fetchall()
        custom = [self._row_to_preset(r) for r in rows]
        return list(BUILTIN_PRESETS) + custom

    def get_preset(self, preset_id: str) -> SelectionPreset | None:
        if preset_id in BUILTIN_PRESETS_BY_ID:
            return BUILTIN_PRESETS_BY_ID[preset_id]
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM presets WHERE id = ?", (preset_id,)
            ).fetchone()
        return self._row_to_preset(row) if row else None

    def export_run_markdown(self, run_id: str, preset_id: str | None = None) -> str:
        """Render a complete saved run as a structured Markdown report."""
        run = self.get_run(run_id)
        if not run:
            raise ValueError(f"Run '{run_id}' not found.")
        preset = self.get_preset(preset_id or run.preset_id) or BUILTIN_PRESETS[0]
        signals = self.get_signals(run_id)
        pain_points = self.get_pain_points(run_id)
        ideas = self.get_ideas(run_id)

        evaluated = [
            (idea, evaluate_idea_with_preset(idea, preset)) for idea in ideas
        ]
        evaluated.sort(key=lambda pair: pair[1].weighted_score, reverse=True)

        lines = [
            f"# OpenMind Validation Report: {run.query}",
            "",
            f"- **Run ID:** `{run.id}`",
            f"- **Status:** {run.status}",
            f"- **Selection Preset:** {preset.name} (`{preset.id}`)",
            f"- **Signals Crawled:** {len(signals)} | **Pain Points:** {len(pain_points)} | **Ideas:** {len(ideas)}",
            "",
            "## Ranked Business Ideas",
            "",
        ]
        for idx, (idea, ev) in enumerate(evaluated, start=1):
            lines.extend(
                [
                    f"### {idx}. {idea.title} — {ev.weighted_score:.1f}/100 ({ev.verdict.value.upper()})",
                    f"*{idea.one_liner}*",
                    "",
                    f"- **Target ICP:** {idea.target_icp}",
                    f"- **Problem:** {idea.problem_statement}",
                    f"- **Solution:** {idea.solution_concept}",
                    f"- **Monetization:** {idea.monetization_model}",
                    f"- **Distribution Wedge:** {idea.distribution_wedge}",
                    f"- **MVP Scope:** {idea.mvp_scope}",
                ]
            )
            if ev.failed_thresholds:
                lines.append(f"- **Failed Preset Floors:** {', '.join(ev.failed_thresholds)}")
            if ev.unscored_minimums:
                lines.append(f"- **Minimums Not Checked (no score):** {', '.join(ev.unscored_minimums)}")
            if ev.not_assessable:
                lines.append(f"- **Not Assessable:** no data yet for {', '.join(ev.not_assessable)}")
            lines.append("- **Criterion Scores:**")
            for cs in idea.criterion_scores:
                lines.append(f"  - `{cs.criterion_id}`: {cs.score:.1f}/10 — {cs.rationale}")
            if idea.validation_experiments:
                lines.append("- **48-Hour Validation Experiments:**")
                for exp in idea.validation_experiments:
                    lines.append(f"  - {exp}")
            lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _row_to_run(row: Any) -> DiscoveryRun:
        return DiscoveryRun(
            id=row["id"],
            query=row["query"],
            sources=[SourceType(s) for s in json.loads(row["sources_json"])],
            preset_id=row["preset_id"],
            status=row["status"],
            llm_provider=row["llm_provider"],
            signal_count=row["signal_count"],
            pain_point_count=row["pain_point_count"],
            idea_count=row["idea_count"],
            error=row["error"],
            created_at=datetime.fromisoformat(row["created_at"]),
            completed_at=(
                datetime.fromisoformat(row["completed_at"])
                if row["completed_at"]
                else None
            ),
        )

    @staticmethod
    def _row_to_idea(row: Any) -> BusinessIdea:
        return BusinessIdea(
            id=row["id"],
            run_id=row["run_id"],
            pain_point_id=row["pain_point_id"],
            title=row["title"],
            one_liner=row["one_liner"],
            problem_statement=row["problem_statement"],
            target_icp=row["target_icp"],
            solution_concept=row["solution_concept"],
            monetization_model=row["monetization_model"],
            distribution_wedge=row["distribution_wedge"],
            mvp_scope=row["mvp_scope"],
            assumptions_to_test=json.loads(row["assumptions_json"]),
            validation_experiments=json.loads(row["experiments_json"]),
            kill_criteria=json.loads(row["kill_criteria_json"]),
            tags=json.loads(row["tags_json"]),
            criterion_scores=[
                CriterionScore(**item)
                for item in json.loads(row["criterion_scores_json"])
            ],
            source_urls=json.loads(row["source_urls_json"]),
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    @staticmethod
    def _row_to_preset(row: Any) -> SelectionPreset:
        return SelectionPreset(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            target_builder=row["target_builder"],
            weights=json.loads(row["weights_json"]),
            min_criterion_scores=json.loads(row["min_criterion_scores_json"]),
            min_selected_score=row["min_selected_score"],
            min_validate_score=row["min_validate_score"],
            is_builtin=False,
            created_at=datetime.fromisoformat(row["created_at"]),
        )
