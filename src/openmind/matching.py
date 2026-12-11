"""Link each idea to real, existing apps and products, with the method and confidence stored.

Two methods, both deterministic and both recorded on every link (nothing is guessed silently):

- ``launch_post``: one of the posts the idea was built from is a "Show HN" / "Launch HN" /
  "I built ..." announcement. The announced product is a real app that already exists, and the
  link points at the post. Confidence 0.9 for Show/Launch HN, 0.6 for "I built".
- ``listing_keywords``: a marketplace listing crawled in the same run (a business or app for
  sale) shares distinctive words with the idea. This is a weak hint, so confidence is capped
  at 0.7 and the matched words are stored so a person can judge it. Needs >= 2 shared words.

Listing facts (asking price, revenue, profit) are copied as context only. They never feed an
idea's hypothesis scores or any board. Built-in scoring is untouched.
"""

from __future__ import annotations

import json
import re
from typing import Any

from openmind.models import BusinessIdea, PainPoint, RawSignal, SignalKind

METHOD_LAUNCH_POST = "launch_post"
METHOD_LISTING_KEYWORDS = "listing_keywords"
# Bump when the rules change so old checks can be recomputed.
MATCH_VERSION = 2

MAX_LISTING_MATCHES = 3
MIN_SHARED_WORDS = 2
MAX_KEYWORD_CONFIDENCE = 0.7

MATCH_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS idea_matches (
    idea_id TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    signal_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    app_name TEXT NOT NULL,
    app_url TEXT NOT NULL,
    source TEXT NOT NULL,
    method TEXT NOT NULL,
    confidence REAL NOT NULL,
    reason TEXT NOT NULL,
    matched_terms TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (idea_id, signal_id, method)
);
CREATE INDEX IF NOT EXISTS idx_idea_matches_run ON idea_matches(run_id);

CREATE TABLE IF NOT EXISTS idea_match_checks (
    idea_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    listings_considered INTEGER NOT NULL DEFAULT 0,
    matches INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT NOT NULL
);
"""

_STOP = frozenset(
    """a an and are as at be but by can for from has have how i if in into is it its just more most
    my no not of on one or our out so that the their them then there these they this to up us was
    we what when where which who why will with you your about after all also any been being both
    do does done each even get got had her his out over she some such than too very were while
    would should could using use used need needs want wants like make makes made new best top
    ask show launch hn tell how why anyone someone people thing things way ways
    software app apps tool tools platform business businesses startup startups saas micro online
    website web service services company product products pain point points small copilot idea
    tips free paid pay money users user customer customers market""".split()
)

_HN_NAME = re.compile(r"^\s*(?:show|launch)\s+hn\s*:\s*(.+)$", re.IGNORECASE)
_BUILT = re.compile(r"\bi\s+(?:built|made|created|launched)\b\s*(.*)$", re.IGNORECASE)
_NAME_END = re.compile(r"\s+[–—-]\s+|\s*:\s+|\s*,|\s+\(")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9]{3,}", (text or "").lower()) if w not in _STOP}


def _product_name(title: str) -> tuple[str, float, str] | None:
    """(name, confidence, reason) when the post announces a product it built, else None."""
    m = _HN_NAME.match(title)
    if m:
        name = _NAME_END.split(m.group(1).strip(), maxsplit=1)[0].strip(" \"'")
        if name:
            prefix = "Launch HN" if title.lstrip().lower().startswith("launch") else "Show HN"
            return name[:120], 0.9, f"A post this idea was built from is a {prefix} announcement of this product."
    m = _BUILT.search(title)
    if m:
        return title.strip()[:120], 0.6, 'A post this idea was built from says "I built ..."; the product name is not stated, so the post title is used.'
    return None


def _is_listing(signal: RawSignal) -> bool:
    return signal.metadata.get("signal_kind") == SignalKind.LISTING


def _confidence(shared: int) -> float:
    return round(min(MAX_KEYWORD_CONFIDENCE, 0.15 + 0.15 * shared), 2)


def match_idea(
    idea: BusinessIdea,
    pain_point: PainPoint | None,
    linked_signals: list[RawSignal],
    listings: list[RawSignal],
    query: str = "",
    promo_signals: list[RawSignal] | None = None,
) -> list[dict[str, Any]]:
    """Real apps this idea relates to. Each row is stored as-is in `idea_matches`."""
    rows: list[dict[str, Any]] = []

    for sig in linked_signals:
        found = _product_name(sig.title)
        if not found:
            continue
        name, conf, reason = found
        rows.append({
            "signal_id": sig.id, "kind": "existing_app", "app_name": name, "app_url": sig.url,
            "source": sig.source.value, "method": METHOD_LAUNCH_POST, "confidence": conf,
            "reason": reason, "matched_terms": "", "details": {"post_title": sig.title},
        })

    idea_words = _words(" ".join([
        pain_point.title if pain_point else "", pain_point.summary if pain_point else "",
        idea.problem_statement, idea.solution_concept, idea.target_icp,
    ])) - _words(query)
    # Launch posts are kept out of the posts an idea is built from (they are not user voice),
    # so they are linked by shared words instead, with confidence capped like listings.
    promo_rows: list[tuple[int, dict[str, Any]]] = []
    for sig in promo_signals or []:
        found = _product_name(sig.title)
        shared = sorted(idea_words & _words(f"{sig.title} {sig.body}"))
        if not found or len(shared) < MIN_SHARED_WORDS:
            continue
        name, _, _ = found
        promo_rows.append((len(shared), {
            "signal_id": sig.id, "kind": "existing_app", "app_name": name, "app_url": sig.url,
            "source": sig.source.value, "method": METHOD_LAUNCH_POST, "confidence": _confidence(len(shared)),
            "reason": f"A launch post announces this product and shares {len(shared)} distinctive words with the idea. Weak hint: check it by hand.",
            "matched_terms": ", ".join(shared[:12]), "details": {"post_title": sig.title},
        }))
    promo_rows.sort(key=lambda t: (-t[0], t[1]["app_url"]))
    rows += [r for _, r in promo_rows[:MAX_LISTING_MATCHES]]

    scored: list[tuple[int, float, dict[str, Any]]] = []
    for lst in listings:
        meta = lst.metadata
        shared = sorted(idea_words & _words(f"{lst.title} {meta.get('niche', '')} {lst.body}"))
        if len(shared) < MIN_SHARED_WORDS:
            continue
        details = {k: meta[k] for k in ("niche", "monetization", "asking_price", "net_profit", "revenue", "ttm_revenue", "multiple") if meta.get(k) is not None}
        scored.append((len(shared), lst.engagement_score, {
            "signal_id": lst.id, "kind": "for_sale_listing", "app_name": lst.title, "app_url": lst.url,
            "source": lst.source.value, "method": METHOD_LISTING_KEYWORDS, "confidence": _confidence(len(shared)),
            "reason": f"The idea and this for-sale listing share {len(shared)} distinctive words. Weak hint: check it by hand.",
            "matched_terms": ", ".join(shared[:12]), "details": details,
        }))
    scored.sort(key=lambda t: (-t[0], t[2]["app_url"]))
    rows += [r for _, _, r in scored[:MAX_LISTING_MATCHES]]
    return rows


def matches_json(details: dict[str, Any]) -> str:
    return json.dumps(details, sort_keys=True, ensure_ascii=False)
