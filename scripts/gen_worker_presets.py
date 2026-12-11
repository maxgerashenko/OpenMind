"""Regenerate worker/src/presets.json and the methodology JSON (Worker only; nothing is published as static data) from Python (single source of truth)."""

import json
from pathlib import Path

from openmind.agents.analyzer import B2B_BUDGET_KEYWORDS, PAIN_KEYWORDS
from openmind.criteria import ANALYTICAL_CRITERIA
from openmind.matching import MATCH_SCHEMA_SQL
from openmind.flow import (
    FLOW_EDGE_SEED_SQL,
    CUSTOM_SCHEMA_SQL,
    FLOW_SCHEMA_SQL,
    custom_hypothesis_seed_sql,
    flow_definition,
    flow_edge_seed_rows,
)
from openmind.presets import BUILTIN_PRESETS, UNMEASURED_CRITERIA
from openmind.storage.db import BASE_SCHEMA_SQL

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "worker" / "src" / "presets.json"
FLOW_OUT = ROOT / "worker" / "src" / "flow.json"
# Applied to Cloudflare D1 (new tables and seed rows only; safe to run more than once).
MIGRATION_OUT = ROOT / "migrations" / "0002_flow_canvas.sql"
CUSTOM_MIGRATION_OUT = ROOT / "migrations" / "0003_custom_hypotheses.sql"
MATCH_MIGRATION_OUT = ROOT / "migrations" / "0004_idea_matches.sql"
SAVED_MIGRATION_OUT = ROOT / "migrations" / "0005_saved_ideas.sql"
# Full schema for the Worker's tests (node:sqlite stands in for D1).
TEST_SCHEMA_OUT = ROOT / "worker" / "test" / "schema.sql"
METHODOLOGY_OUTS = [
    ROOT / "worker" / "src" / "methodology.json",
]


# Inputs behind each criterion in the heuristic (no-LLM) scorer in
# openmind/agents/analyzer.py. A test requires one entry per criterion.
HEURISTIC_INPUTS = {
    "pain_urgency": "Pain-keyword hits in the linked posts, plus the extracted pain point's severity (itself driven by keyword hits, upvotes and comments). Base 5.0 + 0.5 per keyword.",
    "market_demand": "Average upvotes + comments of the linked posts. Base 5.2, +0.04 per point of average engagement (max +4).",
    "willingness_to_pay": "Budget/B2B keyword hits (team, agency, invoice, subscription, ...) in the linked posts. Base 4.8, +0.75 per hit (max +4.2).",
    "competition_moat": "Words like 'legacy' or 'overpriced' in the posts. Base 5.5, +1.2 if present, otherwise +0.3.",
    "distribution_access": "Whether the linked posts come from an identifiable community (subreddit, forum). Base 6.0, +1.5 if any do.",
    "build_feasibility": "Fixed 7.4, -0.6 if the posts mention 'enterprise'. Not measured from the data.",
    "time_to_revenue": "Budget/B2B keyword hits. Base 6.6, +0.8 if at least 2 hits.",
    "retention_potential": "Words like 'workflow' or 'reporting' in the posts. Base 6.2, +1.2 if present, otherwise +0.2.",
}

SIGNAL_FIELDS = [
    ["source", "Where the post came from (Hacker News, Reddit, web, ...). Only enabled sources on the Sources tab are crawled."],
    ["community", "Subreddit or forum name. Feeds distribution_access."],
    ["title", "Post title. Read for pain and budget keywords."],
    ["body", "Post text (first 400 characters are sent to the LLM). Read for keywords."],
    ["engagement_score", "Upvotes/points. Feeds pain severity and market_demand."],
    ["comment_count", "Number of comments. Feeds pain severity and market_demand."],
    ["url", "Link back to the post, kept as the idea's evidence."],
]

PIPELINE = [
    "Crawl: the sources on the Sources tab are searched for the crawl query. Each hit is saved as a raw signal before anything else runs.",
    "Pain points: the most painful, most-engaged signals are grouped into pain points (by an LLM, or by the keyword heuristic if no LLM is available).",
    "Ideas: each pain point becomes a business idea that stays linked to the signals that support it (their URLs show as Sources on each idea).",
    "Criterion scores: each idea gets 1-10 on all 8 criteria, from the linked signals (by an LLM using the rubric, or by the heuristic below).",
    "Preset: the weights and minimums of the run's preset turn those 8 scores into the 0-100 score and the verdict you see on the Ideas tab.",
]


def build_methodology() -> dict:
    """Everything the site's Hypotheses tab shows: criteria, presets, scoring rules."""
    return {
        "criteria": [
            {
                "id": c.id,
                "name": c.name,
                "category": c.category,
                "description": c.description,
                "evidence_signals": c.evidence_signals,
                "scoring_anchors": c.scoring_anchors,
                "default_weight": c.default_weight,
                "is_killer_risk": c.is_killer_risk,
                "heuristic_input": HEURISTIC_INPUTS[c.id],
            }
            for c in ANALYTICAL_CRITERIA
        ],
        "presets": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "target_builder": p.target_builder,
                "weights": p.weights,
                "min_criterion_scores": p.min_criterion_scores,
                "min_selected_score": p.min_selected_score,
                "min_validate_score": p.min_validate_score,
                "requires_measured": p.requires_measured,
            }
            for p in BUILTIN_PRESETS
        ],
        "unmeasured_criteria": sorted(UNMEASURED_CRITERIA),
        "pipeline": PIPELINE,
        "signal_fields": SIGNAL_FIELDS,
        "pain_keywords": sorted(PAIN_KEYWORDS),
        "budget_keywords": sorted(B2B_BUDGET_KEYWORDS),
        "scoring": [
            "Each idea gets a 1-10 score per criterion (anchors below). A missing score counts as 5 for the weighted score.",
            "Preset weights are normalized to sum to 1. Weighted score = sum(criterion score x weight) x 10, so it ranges 0-100.",
            "A criterion fails when its score is below the preset's minimum for it. A minimum on a criterion with no score is not checked: it is reported as unscored, not failed.",
            "Not assessable: the preset depends on a criterion that has no data behind it yet (today: Venture-Scale and competition). The score is still shown.",
            "Selected: weighted score >= the selected threshold, no failed minimums and no unscored minimums.",
            "Validate first: weighted score >= the validate threshold and at most one failed minimum.",
            "Rejected: everything else.",
        ],
    }


def build() -> dict:
    return {
        "criteria": [c.id for c in ANALYTICAL_CRITERIA],
        "unmeasured_criteria": sorted(UNMEASURED_CRITERIA),
        "presets": {
            p.id: {
                "name": p.name,
                "weights": p.weights,
                "min_criterion_scores": p.min_criterion_scores,
                "min_selected_score": p.min_selected_score,
                "min_validate_score": p.min_validate_score,
                "requires_measured": p.requires_measured,
            }
            for p in BUILTIN_PRESETS
        },
    }


def _sql_literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def build_flow_migration() -> str:
    """Additive migration: CREATE TABLE IF NOT EXISTS + INSERT OR IGNORE seeds, nothing else."""
    lines = [
        "-- Canvas flow tables. Generated by scripts/gen_worker_presets.py from openmind/flow.py.",
        "-- Additive and idempotent: only creates new tables and seeds rows that do not exist yet.",
        FLOW_SCHEMA_SQL.strip(),
        "",
    ]
    for row in flow_edge_seed_rows():
        sql = FLOW_EDGE_SEED_SQL
        for value in row:
            sql = sql.replace("?", _sql_literal(value), 1)
        lines.append(sql + ";")
    return "\n".join(lines) + "\n"


def build_custom_migration() -> str:
    """Additive migration: the custom_hypotheses table and the three seeded hypotheses."""
    return (
        "-- Custom hypotheses. Generated by scripts/gen_worker_presets.py from openmind/flow.py.\n"
        "-- Additive and idempotent: creates one table and seeds rows that do not exist yet.\n"
        + CUSTOM_SCHEMA_SQL.strip()
        + "\n\n"
        + custom_hypothesis_seed_sql()
        + "\n"
    )


def build_match_migration() -> str:
    """Additive migration: idea_matches and idea_match_checks."""
    return (
        "-- Links from ideas to real apps. Generated by scripts/gen_worker_presets.py from openmind/matching.py.\n"
        "-- Additive and idempotent: creates two new tables only.\n"
        + MATCH_SCHEMA_SQL.strip()
        + "\n"
    )


SAVED_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS idea_bookmarks (
    idea_id TEXT NOT NULL,
    user_email TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    labels_json TEXT NOT NULL DEFAULT '[]',
    links_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (idea_id, user_email)
);
CREATE INDEX IF NOT EXISTS idx_idea_bookmarks_user ON idea_bookmarks(user_email);

CREATE TABLE IF NOT EXISTS idea_likes (
    idea_id TEXT NOT NULL,
    user_email TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (idea_id, user_email)
);

CREATE TABLE IF NOT EXISTS user_profiles (
    user_email TEXT PRIMARY KEY,
    display_name TEXT NOT NULL
);
"""


def build_saved_migration() -> str:
    """Additive migration: per-user bookmarks and likes, plus display names."""
    return (
        "-- Saved ideas and likes. Generated by scripts/gen_worker_presets.py.\n"
        "-- One row per user and idea, so removing one user's bookmark never touches another's.\n"
        "-- No foreign key to ideas on purpose: un-saving or a re-crawl never deletes an idea or another user's row.\n"
        "-- Additive and idempotent: creates new tables only.\n"
        + SAVED_SCHEMA_SQL.strip()
        + "\n"
    )


def build_test_schema() -> str:
    return (
        "-- Generated by scripts/gen_worker_presets.py. Base tables + Canvas flow + custom hypotheses migrations.\n"
        + BASE_SCHEMA_SQL.strip()
        + "\n\n"
        + build_flow_migration()
        + "\n"
        + build_custom_migration()
        + "\n"
        + build_match_migration()
        + "\n"
        + build_saved_migration()
    )


def build_flow() -> dict:
    return flow_definition()


TEXT_OUTS = {
    MIGRATION_OUT: build_flow_migration,
    CUSTOM_MIGRATION_OUT: build_custom_migration,
    MATCH_MIGRATION_OUT: build_match_migration,
    SAVED_MIGRATION_OUT: build_saved_migration,
    TEST_SCHEMA_OUT: build_test_schema,
}


if __name__ == "__main__":
    FLOW_OUT.write_text(json.dumps(build_flow(), indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"wrote {FLOW_OUT}")
    for path, builder in TEXT_OUTS.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(builder())
        print(f"wrote {path}")
    OUT.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
    print(f"wrote {OUT}")
    for path in METHODOLOGY_OUTS:
        path.write_text(json.dumps(build_methodology(), indent=2, sort_keys=True) + "\n")
        print(f"wrote {path}")
