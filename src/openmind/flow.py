"""The scoring flow behind the Canvas view: Sources -> Raw signals -> Inputs -> Hypotheses -> Boards.

What lives where
- Sources: the `sources` table (switch = `enabled`).
- Raw signals: the `signals` table, saved before anything else runs.
- Inputs: defined here (they need code to compute); values per signal in `signal_inputs`,
  aggregated per idea in `idea_inputs`.
- Hypotheses: the 8 criteria in `openmind.criteria`; heuristic formulas in
  `openmind.agents.analyzer`. Which inputs a formula may read is the `flow_edges` table.
- Boards: built-in presets (code, immutable) plus custom rows in the `presets` table.

Nothing here invents data: an input no source can deliver is marked `not_collected` and gets
no values.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

from openmind.agents.analyzer import (
    B2B_BUDGET_KEYWORDS,
    PAIN_KEYWORDS,
    money_mentions,
)
from openmind.criteria import ANALYTICAL_CRITERIA
from openmind.models import PainPoint, RawSignal, SignalKind

DATASET_ID = "signals"

COLLECTED = "collected"
NOT_COLLECTED = "not_collected"


class InputDef(BaseModel):
    """One information point taken from the raw signals."""

    id: str
    label: str
    description: str
    read_from: str
    unit: str
    status: str = COLLECTED  # collected | not_collected
    # Listing facts describe businesses for sale, not the posts ideas are built from, so they
    # cannot feed a per-idea hypothesis score yet.
    per_idea: bool = True
    note: str = ""


INPUTS: list[InputDef] = [
    InputDef(
        id="pain_words", label="Pain words", unit="distinct keywords",
        description="How many of the pain keywords (frustrated, manual, wasting, ...) a post uses.",
        read_from="post title and text",
    ),
    InputDef(
        id="budget_words", label="Budget words", unit="distinct keywords",
        description="Signs that a business already spends on this: invoice, subscription, team, client, ...",
        read_from="post title and text",
    ),
    InputDef(
        id="upvotes", label="Upvotes", unit="points",
        description="How many people agreed with the post.",
        read_from="post score (Hacker News points, Reddit score)",
    ),
    InputDef(
        id="comments", label="Comments", unit="comments",
        description="How much discussion the post started.",
        read_from="comment count",
    ),
    InputDef(
        id="community", label="Community", unit="name",
        description="Where the people with the problem gather (subreddit, forum, site).",
        read_from="subreddit, forum or site of the post",
    ),
    InputDef(
        id="money_mentioned", label="$ mentioned", unit="dollar amounts",
        description="Dollar amounts people write in the post: what they pay today or would pay.",
        read_from="post title and text",
        note="Collected for every post. Its two formula terms are off until you connect them.",
    ),
    InputDef(
        id="revenue", label="Revenue", unit="USD per month",
        description="Monthly revenue of small software businesses listed for sale.",
        read_from="marketplace listings (trailing-12-month revenue is divided by 12)",
        per_idea=False,
        note="Market context from listings. Listings are not linked to ideas, so no hypothesis reads it yet.",
    ),
    InputDef(
        id="capital", label="Capital", unit="USD asking price",
        description="What it costs to buy an existing business in the space (asking price).",
        read_from="marketplace listings",
        per_idea=False,
        note="Asking prices only. Funding raised by competitors is not collected. "
             "Listings are not linked to ideas, so no hypothesis reads it yet.",
    ),
    InputDef(
        id="reviews", label="Reviews", unit="rating and review count",
        description="Ratings and review counts of the tools people use today.",
        read_from="no source yet",
        status=NOT_COLLECTED,
        per_idea=False,
        note="Not yet collected: no current source exposes ratings or review counts.",
    ),
]
INPUTS_BY_ID: dict[str, InputDef] = {i.id: i for i in INPUTS}

# What each crawler can deliver. A source added in the UI without a crawler provides nothing.
_POST = ["pain_words", "budget_words", "money_mentioned"]
SOURCE_PROVIDES: dict[str, list[str]] = {
    "hackernews": _POST + ["upvotes", "comments", "community"],
    "reddit": _POST + ["upvotes", "comments", "community"],
    "web": _POST + ["community"],
    "rss": _POST + ["community"],
    "podcast": ["money_mentioned"],
    "empireflippers": ["revenue", "capital"],
    "businessesforsale": [],  # the page exposes titles only (profit sometimes, never revenue/price)
    "microns": ["revenue", "capital"],
    "buymicrostartups": ["revenue", "capital"],
}

# Heuristic formula of each hypothesis and the inputs it has a term for. `default` says whether
# the connection is on out of the box; the default set reproduces the scorer exactly as it was
# before connections existed.
HYPOTHESIS_FORMULAS: dict[str, dict[str, Any]] = {
    "pain_urgency": {
        "formula": "max(pain severity, 5.0 + 0.5 × pain words)",
        "detail": "Pain severity = 4.5 + 0.65 × pain words (max +2.5) + 0.03 × upvotes + 0.05 × comments (max +3.5), capped at 9.8.",
        "terms": [
            {"input": "pain_words", "effect": "+0.5 per pain word; also raises severity", "default": True},
            {"input": "upvotes", "effect": "+0.03 per upvote inside severity", "default": True},
            {"input": "comments", "effect": "+0.05 per comment inside severity", "default": True},
        ],
    },
    "market_demand": {
        "formula": "5.2 + 0.04 × (avg upvotes + avg comments), max +4",
        "detail": "Average over the posts linked to the idea.",
        "terms": [
            {"input": "upvotes", "effect": "+0.04 per average upvote", "default": True},
            {"input": "comments", "effect": "+0.04 per average comment", "default": True},
        ],
    },
    "willingness_to_pay": {
        "formula": "4.8 + 0.75 × budget words (max +4.2)",
        "detail": "Optional: +0.5 when a linked post mentions a dollar amount.",
        "terms": [
            {"input": "budget_words", "effect": "+0.75 per budget word, max +4.2", "default": True},
            {"input": "money_mentioned", "effect": "+0.5 if any dollar amount is mentioned", "default": False},
        ],
    },
    "competition_moat": {
        "formula": "5.5 + 1.2 if “legacy” or “overpriced” appears, else +0.3",
        "detail": "",
        "terms": [
            {"input": "pain_words", "effect": "+1.2 for “legacy” / “overpriced”, otherwise +0.3", "default": True},
        ],
    },
    "distribution_access": {
        "formula": "6.0 + 1.5 if the posts come from a community",
        "detail": "",
        "terms": [
            {"input": "community", "effect": "+1.5 when a community is known", "default": True},
        ],
    },
    "build_feasibility": {
        "formula": "7.4 − 0.6 if “enterprise” appears",
        "detail": "Mostly a fixed estimate; not measured from the data.",
        "terms": [
            {"input": "budget_words", "effect": "−0.6 for “enterprise”", "default": True},
        ],
    },
    "time_to_revenue": {
        "formula": "6.6 + 0.8 if 2 or more budget words",
        "detail": "Optional: +0.3 when a linked post mentions a dollar amount.",
        "terms": [
            {"input": "budget_words", "effect": "+0.8 at 2 or more budget words", "default": True},
            {"input": "money_mentioned", "effect": "+0.3 if any dollar amount is mentioned", "default": False},
        ],
    },
    "retention_potential": {
        "formula": "6.2 + 1.2 if “workflow” or “reporting” appears, else +0.2",
        "detail": "",
        "terms": [
            {"input": "budget_words", "effect": "+1.2 for “workflow”", "default": True},
            {"input": "pain_words", "effect": "+1.2 for “reporting”", "default": True},
        ],
    },
}

CONSTANTS: list[dict[str, Any]] = [
    {"id": "crawl_query", "label": "Crawl query", "editable": False,
     "note": "Every active source is searched for this phrase. Stored in the settings table (crawl_query)."},
    {"id": "pain_keywords", "label": "Pain keywords", "list": sorted(PAIN_KEYWORDS),
     "note": "Counted in post titles and text. They make the Pain words input."},
    {"id": "budget_keywords", "label": "Budget keywords", "list": sorted(B2B_BUDGET_KEYWORDS),
     "note": "Signs that someone pays for a fix. They make the Budget words input."},
    {"id": "missing_score", "label": "Missing score", "value": "counts as 5",
     "note": "A missing hypothesis score counts as 5 in the weighted score. A minimum on it is not "
             "checked (it is not failed), but the idea cannot be Selected until it is scored."},
    {"id": "scoring_mode", "label": "Scoring mode",
     "note": "Heuristic uses the formulas on each hypothesis. With an LLM configured, the rubric "
             "anchors are used instead and input connections do not change scores."},
    {"id": "schedule", "label": "Schedule", "value": "Daily, 1:00 AM New York time",
     "note": "The crawl runs every night (GitHub Actions) and scores the new signals."},
]

FLOW_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS flow_edges (
    from_type TEXT NOT NULL,
    from_id TEXT NOT NULL,
    to_type TEXT NOT NULL,
    to_id TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    origin TEXT NOT NULL DEFAULT 'seed',
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (from_type, from_id, to_type, to_id)
);

CREATE TABLE IF NOT EXISTS signal_inputs (
    signal_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    input_id TEXT NOT NULL,
    value_num REAL,
    value_text TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (signal_id, input_id)
);
CREATE INDEX IF NOT EXISTS idx_signal_inputs_run ON signal_inputs(run_id, input_id);
CREATE INDEX IF NOT EXISTS idx_signal_inputs_input ON signal_inputs(input_id, source);

CREATE TABLE IF NOT EXISTS idea_inputs (
    idea_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    input_id TEXT NOT NULL,
    value_num REAL,
    value_text TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (idea_id, input_id)
);
CREATE INDEX IF NOT EXISTS idx_idea_inputs_run ON idea_inputs(run_id);

CREATE TABLE IF NOT EXISTS run_sources (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    status TEXT NOT NULL,
    signal_count INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, source_id)
);

CREATE TABLE IF NOT EXISTS run_flow (
    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    scoring_mode TEXT NOT NULL,
    connections_json TEXT NOT NULL
);
"""

_SEED_AT = "2026-12-10T13:00:00+00:00"

FLOW_EDGE_SEED_SQL = (
    "INSERT OR IGNORE INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at) "
    "VALUES (?, ?, ?, ?, ?, 'seed', ?)"
)


def flow_edge_seed_rows() -> list[tuple[Any, ...]]:
    """Dataset -> input switches and input -> hypothesis connections. Seeded once, never overwritten."""
    rows: list[tuple[Any, ...]] = []
    for inp in INPUTS:
        rows.append(("dataset", DATASET_ID, "input", inp.id, 1 if inp.status == COLLECTED else 0, _SEED_AT))
    for criterion in ANALYTICAL_CRITERIA:
        for term in HYPOTHESIS_FORMULAS[criterion.id]["terms"]:
            rows.append(("input", term["input"], "hypothesis", criterion.id, 1 if term["default"] else 0, _SEED_AT))
    return rows


def supported_inputs(criterion_id: str) -> list[str]:
    return [t["input"] for t in HYPOTHESIS_FORMULAS[criterion_id]["terms"]]


def default_connections() -> dict[str, set[str]]:
    """Hypothesis id -> inputs its formula reads out of the box."""
    return {
        cid: {t["input"] for t in spec["terms"] if t["default"]}
        for cid, spec in HYPOTHESIS_FORMULAS.items()
    }


def connections_from_edges(edges: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Effective input -> hypothesis connections from `flow_edges` rows.

    A connection counts when its own row is active, the input is switched on at the dataset,
    the input is collected, and the formula has a term for it.
    """
    switched_off = {
        e["to_id"] for e in edges
        if e["from_type"] == "dataset" and e["to_type"] == "input" and not e["active"]
    }
    result: dict[str, set[str]] = {cid: set() for cid in HYPOTHESIS_FORMULAS}
    for e in edges:
        if e["from_type"] != "input" or e["to_type"] != "hypothesis" or not e["active"]:
            continue
        inp, hyp = e["from_id"], e["to_id"]
        if hyp not in result or inp in switched_off or inp not in supported_inputs(hyp):
            continue
        if INPUTS_BY_ID.get(inp) is None or INPUTS_BY_ID[inp].status != COLLECTED:
            continue
        result[hyp].add(inp)
    return result


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _fmt_money(value: float) -> str:
    return f"${value:,.0f}"


def _listing_revenue(meta: dict[str, Any]) -> tuple[float, str] | None:
    """Monthly revenue from listing metadata, with where it came from."""
    for key, divisor, label in (
        ("monthly_revenue", 1, "monthly revenue"),
        ("revenue", 1, "monthly revenue"),
        ("ttm_revenue", 12, "trailing-12-month revenue / 12"),
    ):
        raw = meta.get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            return round(float(raw) / divisor, 2), label
    return None


def compute_signal_inputs(signal: RawSignal) -> list[tuple[str, float | None, str]]:
    """(input_id, number, text) for every input this signal really carries.

    Only what the source can deliver is returned (see SOURCE_PROVIDES): a missing input means
    "not provided", which is different from a measured zero.
    """
    provides = set(SOURCE_PROVIDES.get(signal.source.value, []))
    kind = signal.metadata.get("signal_kind", SignalKind.PAIN)
    text = f"{signal.title} {signal.body}"
    out: list[tuple[str, float | None, str]] = []

    if kind == SignalKind.LISTING:
        revenue = _listing_revenue(signal.metadata)
        if revenue and "revenue" in provides:
            out.append(("revenue", revenue[0], f"{_fmt_money(revenue[0])}/mo ({revenue[1]})"))
        ask = signal.metadata.get("asking_price")
        if isinstance(ask, (int, float)) and ask > 0 and "capital" in provides:
            out.append(("capital", float(ask), f"{_fmt_money(float(ask))} asking price"))
        return out

    if "pain_words" in provides:
        hits = sorted(_tokens(text) & PAIN_KEYWORDS)
        out.append(("pain_words", float(len(hits)), ", ".join(hits)))
    if "budget_words" in provides:
        hits = sorted(_tokens(text) & B2B_BUDGET_KEYWORDS)
        out.append(("budget_words", float(len(hits)), ", ".join(hits)))
    if "upvotes" in provides:
        out.append(("upvotes", float(signal.engagement_score), ""))
    if "comments" in provides:
        out.append(("comments", float(signal.comment_count), ""))
    if "community" in provides and signal.community:
        out.append(("community", 1.0, signal.community))
    if "money_mentioned" in provides:
        amounts = money_mentions(text)
        out.append(("money_mentioned", float(len(amounts)), ", ".join(amounts[:10])))
    return out


def compute_idea_inputs(
    pain_point: PainPoint, linked_signals: list[RawSignal]
) -> list[tuple[str, float | None, str]]:
    """The input values the heuristic formulas see for one idea (its pain point + linked posts)."""
    combined = " ".join(
        [pain_point.title, pain_point.summary] + [f"{s.title} {s.body}" for s in linked_signals]
    )
    tokens = _tokens(combined)
    pain = sorted(tokens & PAIN_KEYWORDS)
    budget = sorted(tokens & B2B_BUDGET_KEYWORDS)
    out: list[tuple[str, float | None, str]] = [
        ("pain_words", float(len(pain)), ", ".join(pain)),
        ("budget_words", float(len(budget)), ", ".join(budget)),
    ]
    if linked_signals:
        n = len(linked_signals)
        out.append(("upvotes", round(sum(s.engagement_score for s in linked_signals) / n, 2), f"average of {n} post(s)"))
        out.append(("comments", round(sum(s.comment_count for s in linked_signals) / n, 2), f"average of {n} post(s)"))
    communities = sorted({s.community for s in linked_signals if s.community})
    out.append(("community", float(len(communities)), ", ".join(communities)))
    amounts = money_mentions(" ".join(f"{s.title} {s.body}" for s in linked_signals))
    out.append(("money_mentioned", float(len(amounts)), ", ".join(amounts[:10])))
    return out


def flow_definition() -> dict[str, Any]:
    """Static part of the flow, exported to the Worker as worker/src/flow.json."""
    return {
        "dataset": {"id": DATASET_ID, "label": "Raw signals"},
        "inputs": [
            {
                **inp.model_dump(),
                "provided_by": [sid for sid, ids in SOURCE_PROVIDES.items() if inp.id in ids],
            }
            for inp in INPUTS
        ],
        "source_provides": SOURCE_PROVIDES,
        "hypotheses": [
            {
                "id": c.id,
                "name": c.name,
                "formula": HYPOTHESIS_FORMULAS[c.id]["formula"],
                "formula_detail": HYPOTHESIS_FORMULAS[c.id]["detail"],
                "terms": HYPOTHESIS_FORMULAS[c.id]["terms"],
            }
            for c in ANALYTICAL_CRITERIA
        ],
        "constants": CONSTANTS,
    }
