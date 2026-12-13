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

import json
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from openmind.agents.analyzer import (
    is_review_signal,
    pain_keywords_for,
    review_stars,
    B2B_BUDGET_KEYWORDS,
    PAIN_KEYWORDS,
    money_mentions,
)
from openmind.criteria import ANALYTICAL_CRITERIA
from openmind.models import PainPoint, RawSignal, SignalKind
from openmind.niche import COMPANY_INPUT_IDS, compute_company_signal_inputs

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


_YC_NOTE = ("A rough keyword match, not a judgement. Y Combinator leans toward venture-funded B2B companies. "
            "No built-in hypothesis reads it; use it in a custom hypothesis.")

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
        id="money_mentioned", label="Price mentions", unit="price mentions",
        description="How many prices or dollar amounts real users write in their posts: what they pay "
                    "today or would pay. Posts from sellers promoting their own product are not counted.",
        read_from="title and text of user posts (Hacker News, Reddit); promo posts skipped",
        note="Its two formula terms are off until you connect them. Most posts name no price, so zero is normal.",
    ),
    InputDef(
        id="post_type", label="Post type", unit="-1 promo, 0 unclear, +1 user",
        description="Whether a post reads like a real user asking or complaining (+1), a seller promoting "
                    "their own product (-1), or neither (0). Averaged over the posts behind an idea.",
        read_from="post title only (Show HN, Launch HN, \"I built\" = promo; a question or a pain word = user)",
        note="A rough title check, not a judgement of the whole post.",
    ),
    InputDef(
        id="post_age_years", label="Post age", unit="years",
        description="How old the newest post behind an idea is.",
        read_from="the date the post was published (Hacker News, Reddit)",
        note="Only posts with a publish date count; web and RSS hits often have none.",
    ),
    InputDef(
        id="threads", label="Threads", unit="distinct posts",
        description="How many separate posts (threads) back the same idea.",
        read_from="distinct post links behind an idea",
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
        description="Average star rating and number of ratings of the apps and plugins people review today.",
        read_from="App Store (iTunes Search) and WordPress.org plugin directory, saved with each low-star review",
        per_idea=False,
        note="Value is the app's average stars (0-5); the rating count and the review's own stars are in the "
             "text. Market context: reviews are not linked to ideas, so no hypothesis reads it yet. "
             "Only apps with at least one kept low-star review are covered.",
    ),
    InputDef(
        id="yc_companies", label="Funded companies in niche", unit="companies",
        description="How many Y Combinator companies work on the same thing as the idea. "
                    "None means unproven or overlooked; many means validated but crowded.",
        read_from="Y Combinator company directory, matched to the idea by shared rare words",
        note=_YC_NOTE,
    ),
    InputDef(
        id="yc_survival", label="Niche survival rate", unit="% still alive",
        description="Share of the matching Y Combinator companies that are still active, acquired or public "
                    "(not inactive). The whole directory is at about 82%.",
        read_from="company status in the Y Combinator directory",
        note="Recorded only when at least 3 companies match. " + _YC_NOTE,
    ),
    InputDef(
        id="yc_recent", label="Niche momentum", unit="% launched in 3 years",
        description="Share of the matching Y Combinator companies launched in the last three years. "
                    "High means founders and investors are moving into the niche now.",
        read_from="company launch date in the Y Combinator directory",
        note="Recorded only when at least 3 companies match. " + _YC_NOTE,
    ),
    InputDef(
        id="yc_team_size", label="Niche team size", unit="people (median)",
        description="Median team size of the matching companies that are still active. "
                    "Small teams suggest one person can build it; large teams suggest it needs funding.",
        read_from="team size in the Y Combinator directory",
        note="Recorded only when at least 3 companies match. " + _YC_NOTE,
    ),
]
INPUTS_BY_ID: dict[str, InputDef] = {i.id: i for i in INPUTS}

# What each crawler can deliver. A source added in the UI without a crawler provides nothing.
_POST = ["pain_words", "budget_words", "post_type", "threads"]
SOURCE_PROVIDES: dict[str, list[str]] = {
    # Price mentions are read only where people write as users (HN and Reddit), never from
    # podcasts, feeds or reviews.
    "hackernews": _POST + ["money_mentioned", "upvotes", "comments", "community", "post_age_years"],
    "reddit": _POST + ["money_mentioned", "upvotes", "comments", "community", "post_age_years"],
    "web": _POST + ["community"],
    "rss": _POST + ["community"],
    "podcast": [],
    # Low-star app/plugin reviews: real user voice. "$ mentioned" is deliberately not listed.
    "applereviews": ["pain_words", "budget_words", "community", "post_age_years", "reviews"],
    "wordpressreviews": ["pain_words", "budget_words", "community", "post_age_years", "reviews"],
    "empireflippers": ["revenue", "capital"],
    "businessesforsale": [],  # the page exposes titles only (profit sometimes, never revenue/price)
    "microns": ["revenue", "capital"],
    "buymicrostartups": ["revenue", "capital"],
    "appacquire": ["revenue", "capital"],
    "trustmrr": ["revenue", "capital"],
    # Directories (what founders are building). Build in Public is stored raw; no input reads it yet.
    "ycombinator": COMPANY_INPUT_IDS,
    "buildinpublic": [],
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
        "detail": "Optional: +0.5 when a linked user post mentions a price.",
        "terms": [
            {"input": "budget_words", "effect": "+0.75 per budget word, max +4.2", "default": True},
            {"input": "money_mentioned", "effect": "+0.5 if a user post mentions a price", "default": False},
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
        "detail": "Optional: +0.3 when a linked user post mentions a price.",
        "terms": [
            {"input": "budget_words", "effect": "+0.8 at 2 or more budget words", "default": True},
            {"input": "money_mentioned", "effect": "+0.3 if a user post mentions a price", "default": False},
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
    returned INTEGER,
    dated INTEGER,
    engaged INTEGER,
    PRIMARY KEY (run_id, source_id)
);

CREATE TABLE IF NOT EXISTS run_flow (
    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    scoring_mode TEXT NOT NULL,
    connections_json TEXT NOT NULL
);
"""

CUSTOM_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS custom_hypotheses (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    anchors_json TEXT NOT NULL DEFAULT '{}',
    spec_json TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'user',
    deleted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT ''
);
"""

# Custom hypotheses are extra 1-10 scores kept in D1 and computed by the Worker from the values
# saved per idea (`idea_inputs`). They never replace or change the 8 criteria above. The three
# below are the first ones (from the audit); they can be edited or deleted in the app.
# Formula model: score = clamp(base + sum(terms), 1, 10); see worker/src/custom.js.
CUSTOM_HYPOTHESIS_SEEDS: list[dict[str, Any]] = [
    {
        "id": "custom_real_user_voice",
        "name": "Real user voice",
        "description": "Is the pain written by people who have it, or by someone promoting their own product?",
        "anchors": {
            "1-3": "seller promoting their own product",
            "4-6": "unclear",
            "7-8": "a user asks or complains",
            "9-10": "several users confirm in comments",
        },
        # post type: +1 user question/complaint, 0 unclear, -1 promo  ->  8 / 5 / 2
        "spec": {"base": 5, "terms": [{"inputs": ["post_type"], "fn": "linear", "coef": 3}]},
    },
    {
        "id": "custom_fresh_demand",
        "name": "Fresh demand",
        "description": "Is the demand recent and active, not an old thread nobody reads?",
        "anchors": {
            "1-3": "old and ignored",
            "4-6": "recent but quiet, or old and busy",
            "7-8": "recent with 30+ engagement",
            "9-10": "recent with 300+",
        },
        "spec": {
            "base": 2,
            "terms": [
                {"inputs": ["upvotes", "comments"], "fn": "log", "coef": 2},
                {"inputs": ["post_age_years"], "fn": "tiers", "tiers": [{"lt": 1, "add": 3}, {"lt": 3, "add": 1.5}]},
            ],
        },
    },
    {
        "id": "custom_repeat_pain",
        "name": "Repeat pain",
        "description": "Do several separate threads and communities describe the same problem?",
        "anchors": {
            "1-3": "one post",
            "4-6": "two or three threads",
            "7-8": "four or more threads or two communities",
            "9-10": "five or more threads across three communities",
        },
        "spec": {
            "base": 2,
            "terms": [
                {"inputs": ["threads"], "fn": "linear", "coef": 1.5, "offset": -1, "input_min": 0},
                {"inputs": ["community"], "fn": "linear", "coef": 1, "offset": -1, "input_min": 0},
            ],
        },
    },
]


def custom_hypothesis_seed_sql() -> str:
    """Idempotent seed: a row deleted in the app stays deleted (soft delete, INSERT OR IGNORE)."""
    lines = []
    for h in CUSTOM_HYPOTHESIS_SEEDS:
        values = [
            h["id"], h["name"], h["description"], json.dumps(h["anchors"]), json.dumps(h["spec"]),
        ]
        quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
        lines.append(
            "INSERT OR IGNORE INTO custom_hypotheses "
            "(id, name, description, anchors_json, spec_json, origin, deleted, created_at, updated_at, updated_by) "
            f"VALUES ({quoted}, 'seed', 0, '{_SEED_AT}', '{_SEED_AT}', '');"
        )
    return "\n".join(lines)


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


_PROMO_TITLE = re.compile(
    r"^\s*(show|launch)\s+hn\b"
    r"|\bi\s+(built|made|created|launched|developed|just\s+(built|made|launched|shipped))\b"
    r"|\b(introducing|we(?:'| ha)ve launched|just\s+launched|now\s+live)\b"
    r"|\b(validate|validating|roast|rate|review)\s+(my|our)\s+(\w+\s+)?(idea|startup|app|product|landing\s+page|saas|mvp|site|website)\b"
    r"|\b(feedback|thoughts|opinions?)\s+(wanted|needed|appreciated|welcome|please)\b"
    r"|\b(looking|seeking|asking)\s+for\s+(early\s+)?(feedback|beta\s+(testers|users)|testers)\b"
    r"|\b(beta|early\s+access)\s+(testers?|users?)\s+(wanted|needed)\b"
    r"|\bwould\s+you\s+(use|pay\s+for)\s+(this|my|our)\b",
    re.IGNORECASE,
)
_ASK_TITLE = re.compile(r"^\s*ask\s+hn\b|\?", re.IGNORECASE)


def classify_post(title: str) -> tuple[int, str]:
    """+1 user question/complaint, -1 seller promoting their own product, 0 unclear. Title only."""
    if _PROMO_TITLE.search(title):
        return -1, "promo"
    if _ASK_TITLE.search(title) or (_tokens(title) & PAIN_KEYWORDS):
        return 1, "user"
    return 0, "unclear"


def _is_promo(signal: RawSignal) -> bool:
    """A maker promoting their own product: not user voice, so its prices are not demand."""
    return signal.metadata.get("signal_kind") == SignalKind.PROMO or classify_post(signal.title)[1] == "promo"


def _age_years(signal: RawSignal) -> float | None:
    if signal.published_at is None:
        return None
    published, crawled = signal.published_at, signal.crawled_at
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    if crawled.tzinfo is None:
        crawled = crawled.replace(tzinfo=timezone.utc)
    return round(max(0.0, (crawled - published).total_seconds() / (365.25 * 86400)), 2)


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


def _review_rating(meta: dict[str, Any]) -> tuple[float, str] | None:
    """(average stars of the app/plugin, readable text) from a review signal's metadata."""
    avg = meta.get("app_average_rating")
    if not isinstance(avg, (int, float)) or isinstance(avg, bool) or not 0 < avg <= 5:
        return None
    name = meta.get("app_name") or meta.get("plugin_name") or "app"
    count = meta.get("app_rating_count")
    parts = [f"{name}: {float(avg):.1f} stars average"]
    if isinstance(count, (int, float)) and not isinstance(count, bool) and count > 0:
        parts.append(f"{int(count):,} ratings")
    if isinstance(meta.get("review_rating"), int):
        parts.append(f"this review {meta['review_rating']} stars")
    return round(float(avg), 2), ", ".join(parts)


def compute_signal_inputs(signal: RawSignal) -> list[tuple[str, float | None, str]]:
    """(input_id, number, text) for every input this signal really carries.

    Only what the source can deliver is returned (see SOURCE_PROVIDES): a missing input means
    "not provided", which is different from a measured zero.
    """
    provides = set(SOURCE_PROVIDES.get(signal.source.value, []))
    kind = signal.metadata.get("signal_kind", SignalKind.PAIN)
    text = f"{signal.title} {signal.body}"
    out: list[tuple[str, float | None, str]] = []

    if kind == SignalKind.COMPANY:
        return [row for row in compute_company_signal_inputs(signal) if row[0] in provides]
    if kind == SignalKind.LISTING:
        revenue = _listing_revenue(signal.metadata)
        if revenue and "revenue" in provides:
            out.append(("revenue", revenue[0], f"{_fmt_money(revenue[0])}/mo ({revenue[1]})"))
        ask = signal.metadata.get("asking_price")
        if isinstance(ask, (int, float)) and ask > 0 and "capital" in provides:
            out.append(("capital", float(ask), f"{_fmt_money(float(ask))} asking price"))
        return out

    if "reviews" in provides:
        review = _review_rating(signal.metadata)
        if review:
            out.append(("reviews", review[0], review[1]))
    if "pain_words" in provides:
        hits = sorted(_tokens(text) & pain_keywords_for(signal))
        detail = ", ".join(hits)
        stars = review_stars(signal) if is_review_signal(signal) else None
        if stars:  # the star rating is what scores review pain; words are detail
            detail = f"{stars}-star review" + (f"; {detail}" if detail else "")
        out.append(("pain_words", float(len(hits)), detail))
    if "budget_words" in provides:
        hits = sorted(_tokens(text) & B2B_BUDGET_KEYWORDS)
        out.append(("budget_words", float(len(hits)), ", ".join(hits)))
    if "upvotes" in provides:
        out.append(("upvotes", float(signal.engagement_score), ""))
    if "comments" in provides:
        out.append(("comments", float(signal.comment_count), ""))
    if "community" in provides and signal.community:
        out.append(("community", 1.0, signal.community))
    if "money_mentioned" in provides and not _is_promo(signal):
        amounts = money_mentions(text)
        out.append(("money_mentioned", float(len(amounts)), ", ".join(amounts[:10])))
    if "post_type" in provides:
        value, label = classify_post(signal.title)
        out.append(("post_type", float(value), label))
    if "post_age_years" in provides:
        age = _age_years(signal)
        if age is not None:
            out.append(("post_age_years", age, f"published {signal.published_at:%Y-%m-%d}"))
    if "threads" in provides:
        out.append(("threads", 1.0, signal.url))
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
    amounts = money_mentions(" ".join(f"{s.title} {s.body}" for s in linked_signals if not _is_promo(s)))
    out.append(("money_mentioned", float(len(amounts)), ", ".join(amounts[:10])))
    if linked_signals:
        kinds = [classify_post(s.title) for s in linked_signals]
        counts = {k: sum(1 for _, label in kinds if label == k) for k in ("user", "promo", "unclear")}
        out.append((
            "post_type", round(sum(v for v, _ in kinds) / len(kinds), 2),
            f"{counts['user']} user, {counts['promo']} promo, {counts['unclear']} unclear",
        ))
        ages = [a for a in (_age_years(s) for s in linked_signals) if a is not None]
        if ages:
            out.append(("post_age_years", min(ages), f"newest of {len(ages)} dated post(s)"))
        urls = {s.url for s in linked_signals if s.url}
        out.append(("threads", float(len(urls)), f"{len(urls)} distinct post link(s)"))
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
