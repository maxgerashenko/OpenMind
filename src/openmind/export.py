"""Export the full idea history (old + new runs) to a flat CSV for the static site."""

from __future__ import annotations

import csv
import io
import json

from openmind.presets import evaluate_idea_with_preset
from openmind.storage.db import Database

BASE_COLUMNS = [
    "run_id",
    "run_created_at",
    "query",
    "sources",
    "preset_id",
    "idea_id",
    "title",
    "one_liner",
    "target_icp",
    "problem",
    "solution",
    "monetization",
    "distribution_wedge",
    "mvp_scope",
    "tags",
    "source_urls",
    "score",
    "verdict",
    "failed_thresholds",
]


def history_rows(db: Database) -> tuple[list[str], list[dict[str, str]]]:
    """One row per idea across every completed run, scored with that run's own preset."""
    runs = {r.id: r for r in db.list_runs(limit=100_000)}
    criterion_ids: list[str] = []
    rows: list[dict[str, str]] = []
    for idea in db.get_ideas():
        run = runs.get(idea.run_id)
        if run is None:
            continue
        preset = db.get_preset(run.preset_id) or db.get_preset("bootstrapped_micro_saas")
        ev = evaluate_idea_with_preset(idea, preset)
        row = {
            "run_id": run.id,
            "run_created_at": run.created_at.isoformat(),
            "query": run.query,
            "sources": "|".join(s.value for s in run.sources),
            "preset_id": run.preset_id,
            "idea_id": idea.id,
            "title": idea.title,
            "one_liner": idea.one_liner,
            "target_icp": idea.target_icp,
            "problem": idea.problem_statement,
            "solution": idea.solution_concept,
            "monetization": idea.monetization_model,
            "distribution_wedge": idea.distribution_wedge,
            "mvp_scope": idea.mvp_scope,
            "tags": "|".join(idea.tags),
            "source_urls": "|".join(idea.source_urls),
            "score": f"{ev.weighted_score:.1f}",
            "verdict": ev.verdict.value,
            "failed_thresholds": json.dumps(ev.failed_thresholds) if ev.failed_thresholds else "",
        }
        for cs in idea.criterion_scores:
            col = f"c_{cs.criterion_id}"
            if col not in criterion_ids:
                criterion_ids.append(col)
            row[col] = f"{cs.score:.1f}"
        rows.append(row)
    rows.sort(key=lambda r: (r["run_created_at"], float(r["score"])), reverse=True)
    return BASE_COLUMNS + sorted(criterion_ids), rows


def export_history_csv(db: Database) -> tuple[str, int]:
    """Return (csv_text, row_count). Only public research output; no keys or raw signals."""
    columns, rows = history_rows(db)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n", restval="")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue(), len(rows)


def sources_payload(db: Database) -> dict:
    """Sources table plus per-source signal counts and the stored crawl query (public info only)."""
    stats = db.source_stats()
    return {
        "query": db.get_crawl_query(),
        "sources": [
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "url": s.url,
                "enabled": s.enabled,
                "signals": stats.get(s.id, {}).get("signals", 0),
                "last_crawled_at": stats.get(s.id, {}).get("last_crawled_at"),
            }
            for s in db.list_sources()
        ],
    }


def export_sources_json(db: Database) -> str:
    return json.dumps(sources_payload(db), indent=2) + "\n"
