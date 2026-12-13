"""Pain-point extraction, business idea synthesis, and criteria scoring agents."""

import json
import logging
import re

from openmind.criteria import ANALYTICAL_CRITERIA, CRITERIA_BY_ID
from openmind.llm import LLMClient
from openmind.models import (
    BusinessIdea,
    CriterionScore,
    PainPoint,
    RawSignal,
    SignalKind,
)

logger = logging.getLogger(__name__)

PAIN_KEYWORDS = {
    "frustrated",
    "frustrating",
    "manual",
    "manually",
    "spreadsheet",
    "excel",
    "broken",
    "hate",
    "expensive",
    "overpriced",
    "slow",
    "pain",
    "painful",
    "alternative",
    "wish",
    "automate",
    "automation",
    "hours",
    "wasting",
    "clunky",
    "compliance",
    "invoice",
    "billing",
    "onboarding",
    "reporting",
}

# Extra complaint words, used ONLY for app/plugin reviews (never for HN/Reddit, so the scores
# of those sources do not move). Reviews rarely use "frustrated"/"manual"; they say "crashes".
REVIEW_PAIN_KEYWORDS = {
    "crash", "crashes", "crashed", "crashing", "bug", "bugs", "buggy", "glitch", "error", "errors",
    "fails", "failed", "failing", "freezes", "freeze", "useless", "worthless", "terrible", "awful",
    "horrible", "worst", "garbage", "scam", "refund", "unusable", "disappointing", "disappointed",
    "annoying", "confusing", "misleading", "lost", "support", "ignored", "stopped", "unresponsive",
    "cancel", "subscription", "ads", "unreliable", "laggy", "lag", "waste", "regret", "uninstall",
    "uninstalled", "deleted", "doesn", "didn", "won", "can", "cannot", "impossible", "missing",
}

# Star rating is the pain signal for a review; words only add detail on top.
_STAR_PAIN_BONUS = {1: 3.5, 2: 2.8, 3: 1.6}


def is_review_signal(sig: RawSignal) -> bool:
    return sig.source.value in ("applereviews", "wordpressreviews")


def review_stars(sig: RawSignal) -> int | None:
    """Star rating (1-5) of a review signal, None when the source did not provide one."""
    value = (sig.metadata or {}).get("review_rating")
    return int(value) if isinstance(value, (int, float)) and 1 <= int(value) <= 5 else None


def star_pain_bonus(sig: RawSignal) -> float:
    stars = review_stars(sig) if is_review_signal(sig) else None
    return _STAR_PAIN_BONUS.get(stars, 0.0) if stars else 0.0


def pain_keywords_for(sig: RawSignal) -> set[str]:
    return PAIN_KEYWORDS | REVIEW_PAIN_KEYWORDS if is_review_signal(sig) else PAIN_KEYWORDS


B2B_BUDGET_KEYWORDS = {
    "b2b",
    "saas",
    "agency",
    "team",
    "enterprise",
    "client",
    "clients",
    "invoice",
    "compliance",
    "workflow",
    "crm",
    "erp",
    "revenue",
    "pay",
    "paying",
    "subscription",
    "accounting",
    "shopify",
    "hubspot",
    "slack",
}


_MONEY_RE = re.compile(
    r"(?:(?<![\w$])\$\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:[kKmM]|bn)\b)?"
    r"|(?<![\w$.,])\d[\d,]*(?:\.\d+)?\s?(?:dollars|bucks|usd)\b)"
    r"(?:\s?(?:/|per|a)\s?(?:mo|month|yr|year|user|seat|hr|hour|week|day)\b)?",
    re.IGNORECASE,
)


def money_mentions(text: str) -> list[str]:
    """Price mentions written in the text, in order, e.g. ['$40/mo', '$1,200', '40 dollars']."""
    return [re.sub(r"\s+", " ", m.group(0)).strip() for m in _MONEY_RE.finditer(text or "")]


# Input -> hypothesis connections that reproduce the heuristic scorer with everything wired
# the default way. `openmind.flow` stores the editable version in the `flow_edges` table.
def _on(connections: dict[str, set[str]] | None, criterion_id: str, input_id: str, default: bool = True) -> bool:
    """Whether the hypothesis formula may read this input."""
    if connections is None:
        return default
    return input_id in connections.get(criterion_id, set())


def _clamp_score(value: float, low: float = 1.0, high: float = 10.0) -> float:
    return round(max(low, min(high, float(value))), 1)


def _format_criteria_rubric() -> str:
    sections = []
    for c in ANALYTICAL_CRITERIA:
        anchors = "; ".join(f"{k}: {v}" for k, v in c.scoring_anchors.items())
        sections.append(
            f"- {c.id} ({c.name}, category={c.category}): {c.description} Anchors: {anchors}"
        )
    return "\n".join(sections)


def _summarize_signals_for_prompt(signals: list[RawSignal], max_items: int = 30) -> str:
    items = []
    for sig in signals[:max_items]:
        items.append(
            {
                "id": sig.id,
                "source": sig.source.value,
                "community": sig.community,
                "title": sig.title,
                "snippet": sig.body[:400],
                "engagement_score": sig.engagement_score,
                "comment_count": sig.comment_count,
                "url": sig.url,
            }
        )
    return json.dumps(items, ensure_ascii=False)


async def extract_pain_points(
    signals: list[RawSignal],
    query: str,
    llm_client: LLMClient | None = None,
    max_pain_points: int = 5,
) -> list[PainPoint]:
    """Cluster raw crawled signals into structured pain points."""
    if not signals:
        return []

    if llm_client is not None:
        system_prompt = (
            "You are a rigorous product discovery analyst. Extract distinct, concrete "
            "user pain points from the crawled community signals. Return ONLY valid JSON."
        )
        user_prompt = (
            f"Topic query: {query}\n"
            f"Extract up to {max_pain_points} distinct pain points.\n"
            'Return JSON object: {"pain_points": [{"title": str, "summary": str, '
            '"target_persona": str, "severity": float(1..10), "frequency_signal": str, '
            '"existing_workarounds": [str], "evidence_quotes": [str], '
            '"signal_ids": [str], "source_urls": [str]}]}.\n'
            f"Signals:\n{_summarize_signals_for_prompt(signals)}"
        )
        try:
            data = await llm_client.complete_json(system_prompt, user_prompt)
            raw_items = data.get("pain_points") or []
            parsed: list[PainPoint] = []
            valid_ids = {s.id for s in signals}
            url_by_id = {s.id: s.url for s in signals}
            for item in raw_items[:max_pain_points]:
                sig_ids = [sid for sid in item.get("signal_ids", []) if sid in valid_ids]
                urls = item.get("source_urls") or [
                    url_by_id[sid] for sid in sig_ids if sid in url_by_id
                ]
                parsed.append(
                    PainPoint(
                        title=str(item.get("title", "Extracted Pain Point")).strip(),
                        summary=str(item.get("summary", "")).strip(),
                        target_persona=str(
                            item.get("target_persona", "Operators & small teams")
                        ).strip(),
                        severity=_clamp_score(item.get("severity", 6.5)),
                        frequency_signal=str(item.get("frequency_signal", "")).strip(),
                        existing_workarounds=[
                            str(w) for w in item.get("existing_workarounds", []) if w
                        ],
                        evidence_quotes=[
                            str(q) for q in item.get("evidence_quotes", []) if q
                        ],
                        signal_ids=sig_ids,
                        source_urls=[str(u) for u in urls if u],
                    )
                )
            if parsed:
                return parsed
        except Exception as exc:
            logger.warning("LLM pain-point extraction failed, falling back to heuristic: %s", exc)

    return _heuristic_extract_pain_points(signals, query, max_pain_points=max_pain_points)


def _heuristic_extract_pain_points(
    signals: list[RawSignal],
    query: str,
    max_pain_points: int = 5,
) -> list[PainPoint]:
    """Deterministic fallback extractor that ranks high-pain, high-engagement signals."""
    scored_signals: list[tuple[float, RawSignal, set[str]]] = []
    for sig in signals:
        tokens = set(re.findall(r"[a-z0-9]+", f"{sig.title} {sig.body}".lower()))
        pain_hits = tokens & pain_keywords_for(sig)
        engagement_bonus = min(3.5, (sig.engagement_score * 0.03) + (sig.comment_count * 0.05))
        # Reviews: the star rating carries the pain, words add detail (smaller word weight).
        star_bonus = star_pain_bonus(sig)
        word_weight = 0.3 if star_bonus else 0.65
        pain_score = 4.5 + star_bonus + min(2.5, len(pain_hits) * word_weight) + engagement_bonus
        scored_signals.append((min(9.8, pain_score), sig, pain_hits))

    scored_signals.sort(key=lambda item: item[0], reverse=True)
    top = scored_signals[:max_pain_points]

    pain_points: list[PainPoint] = []
    for score, sig, pain_hits in top:
        snippet = sig.body[:240].strip() if sig.body else sig.title
        workarounds = []
        if "spreadsheet" in pain_hits or "excel" in pain_hits:
            workarounds.append("Manual spreadsheets and copy-paste workflows")
        if "manual" in pain_hits or "manually" in pain_hits:
            workarounds.append("Time-consuming manual processing")
        if "expensive" in pain_hits or "overpriced" in pain_hits:
            workarounds.append("Overpriced or bloated legacy tools")
        if not workarounds:
            workarounds.append("Ad-hoc manual tools and fragmented scripts")

        pain_points.append(
            PainPoint(
                title=sig.title[:120],
                summary=(
                    # The query is left out on purpose: the idea scorer counts pain words in
                    # this text, and a query like "pain" would count as pain evidence.
                    f"Recurring bottleneck surfaced in {sig.community or sig.source.value}: {snippet}"
                ),
                target_persona=f"Practitioners in {sig.community or sig.source.value}",
                severity=_clamp_score(score),
                frequency_signal=(
                    f"Engagement {sig.engagement_score} pts / {sig.comment_count} comments; "
                    + (f"{review_stars(sig)}-star review; " if star_pain_bonus(sig) else "")
                    + f"pain cues: {', '.join(sorted(pain_hits)) or 'discussion demand'}"
                ),
                existing_workarounds=workarounds,
                evidence_quotes=[snippet] if snippet else [],
                signal_ids=[sig.id],
                source_urls=[sig.url] if sig.url else [],
            )
        )
    return pain_points


async def synthesize_and_evaluate_ideas(
    pain_points: list[PainPoint],
    signals: list[RawSignal],
    query: str,
    llm_client: LLMClient | None = None,
    max_ideas: int = 5,
    connections: dict[str, set[str]] | None = None,
) -> list[BusinessIdea]:
    """Generate concrete business ideas from pain points and score on all criteria.

    `connections` (hypothesis id -> input ids) limits which inputs each heuristic formula may
    read; None means the default wiring. It has no effect on LLM scoring.
    """
    if not pain_points:
        return []

    if llm_client is not None:
        system_prompt = (
            "You are a venture analyst and bootstrapped SaaS strategist. Propose concrete, "
            "differentiated business ideas grounded in the pain points and score each idea "
            "honestly against the analytical criteria rubric. Return ONLY valid JSON."
        )
        pp_payload = [pp.model_dump() for pp in pain_points[:max_ideas]]
        user_prompt = (
            f"Niche/query: {query}\n"
            f"Generate up to {max_ideas} business ideas.\n"
            f"Analytical Criteria Rubric (score each criterion_id 1.0 to 10.0):\n"
            f"{_format_criteria_rubric()}\n\n"
            "Return JSON object:\n"
            '{"ideas": [{"pain_point_id": str, "title": str, "one_liner": str, '
            '"problem_statement": str, "target_icp": str, "solution_concept": str, '
            '"monetization_model": str, "distribution_wedge": str, "mvp_scope": str, '
            '"assumptions_to_test": [str], "validation_experiments": [str], '
            '"kill_criteria": [str], "tags": [str], '
            '"criterion_scores": [{"criterion_id": str, "score": float, "confidence": float, '
            '"rationale": str, "evidence": [str]}]}]}.\n'
            f"Pain points:\n{json.dumps(pp_payload, ensure_ascii=False)}"
        )
        try:
            data = await llm_client.complete_json(system_prompt, user_prompt)
            raw_ideas = data.get("ideas") or []
            pp_by_id = {pp.id: pp for pp in pain_points}
            ideas: list[BusinessIdea] = []
            for item in raw_ideas[:max_ideas]:
                pp_id = str(item.get("pain_point_id", ""))
                linked_pp = pp_by_id.get(pp_id) or pain_points[0]
                scores = _normalize_criterion_scores(item.get("criterion_scores") or [])
                ideas.append(
                    BusinessIdea(
                        pain_point_id=linked_pp.id,
                        title=str(item.get("title", "Untitled Business Idea")).strip(),
                        one_liner=str(item.get("one_liner", "")).strip(),
                        problem_statement=str(
                            item.get("problem_statement", linked_pp.summary)
                        ).strip(),
                        target_icp=str(
                            item.get("target_icp", linked_pp.target_persona)
                        ).strip(),
                        solution_concept=str(item.get("solution_concept", "")).strip(),
                        monetization_model=str(item.get("monetization_model", "")).strip(),
                        distribution_wedge=str(item.get("distribution_wedge", "")).strip(),
                        mvp_scope=str(item.get("mvp_scope", "")).strip(),
                        assumptions_to_test=[
                            str(x) for x in item.get("assumptions_to_test", []) if x
                        ],
                        validation_experiments=[
                            str(x) for x in item.get("validation_experiments", []) if x
                        ],
                        kill_criteria=[
                            str(x) for x in item.get("kill_criteria", []) if x
                        ],
                        tags=[str(t) for t in item.get("tags", []) if t],
                        criterion_scores=scores,
                        source_urls=linked_pp.source_urls,
                    )
                )
            if ideas:
                return ideas
        except Exception as exc:
            logger.warning("LLM idea synthesis failed, falling back to heuristic: %s", exc)

    return _heuristic_synthesize_ideas(
        pain_points=pain_points,
        signals=signals,
        query=query,
        max_ideas=max_ideas,
        connections=connections,
    )


def _normalize_criterion_scores(raw_scores: list[dict]) -> list[CriterionScore]:
    """Ensure every defined analytical criterion has a valid CriterionScore."""
    by_id: dict[str, CriterionScore] = {}
    for entry in raw_scores:
        cid = str(entry.get("criterion_id", "")).strip()
        if cid not in CRITERIA_BY_ID:
            continue
        by_id[cid] = CriterionScore(
            criterion_id=cid,
            score=_clamp_score(entry.get("score", 5.5)),
            confidence=min(1.0, max(0.0, float(entry.get("confidence", 0.7)))),
            rationale=str(entry.get("rationale", "Evaluated from crawled signals.")).strip(),
            evidence=[str(e) for e in entry.get("evidence", []) if e],
        )

    complete: list[CriterionScore] = []
    for criterion in ANALYTICAL_CRITERIA:
        if criterion.id in by_id:
            complete.append(by_id[criterion.id])
        else:
            complete.append(
                CriterionScore(
                    criterion_id=criterion.id,
                    score=5.5,
                    confidence=0.4,
                    rationale=f"Default baseline estimate for {criterion.name}.",
                    evidence=[],
                )
            )
    return complete


def _heuristic_synthesize_ideas(
    pain_points: list[PainPoint],
    signals: list[RawSignal],
    query: str,
    max_ideas: int = 5,
    connections: dict[str, set[str]] | None = None,
) -> list[BusinessIdea]:
    """Deterministic fallback idea generator + evidence-grounded criteria scorer.

    Every formula reads only the inputs connected to its hypothesis. A disconnected input
    counts as absent (zero hits, no engagement, no community). With `connections=None` the
    formulas are exactly the original ones.
    """
    signals_by_id = {s.id: s for s in signals}
    ideas: list[BusinessIdea] = []

    for idx, pp in enumerate(pain_points[:max_ideas], start=1):
        linked_sigs = [signals_by_id[sid] for sid in pp.signal_ids if sid in signals_by_id]
        combined_text = " ".join(
            [pp.title, pp.summary] + [f"{s.title} {s.body}" for s in linked_sigs]
        ).lower()
        tokens = set(re.findall(r"[a-z0-9]+", combined_text))

        b2b_hits = len(tokens & B2B_BUDGET_KEYWORDS)
        pain_hits = len(tokens & PAIN_KEYWORDS)

        def on(criterion_id: str, input_id: str, default: bool = True) -> bool:
            return _on(connections, criterion_id, input_id, default)

        # Pain: the pain point's severity already blends pain words, upvotes and comments. When
        # one of those is disconnected, severity is rebuilt from the connected ones only.
        pain_inputs_on = [on("pain_urgency", i) for i in ("pain_words", "upvotes", "comments")]
        if all(pain_inputs_on):
            severity = pp.severity
        else:
            severity = 4.5
            for s in linked_sigs:
                sig_hits = len(set(re.findall(r"[a-z0-9]+", f"{s.title} {s.body}".lower())) & pain_keywords_for(s))
                bonus = star_pain_bonus(s) + min(
                    3.5,
                    (s.engagement_score * 0.03 if pain_inputs_on[1] else 0.0)
                    + (s.comment_count * 0.05 if pain_inputs_on[2] else 0.0),
                )
                severity = max(
                    severity,
                    min(9.8, 4.5 + (min(2.5, sig_hits * 0.65) if pain_inputs_on[0] else 0.0) + bonus),
                )
        pain_term_hits = pain_hits if pain_inputs_on[0] else 0

        demand_up = on("market_demand", "upvotes")
        demand_com = on("market_demand", "comments")
        avg_engagement = (
            sum(
                (s.engagement_score if demand_up else 0) + (s.comment_count if demand_com else 0)
                for s in linked_sigs
            )
            / max(1, len(linked_sigs))
            if linked_sigs
            else 5.0
        )
        has_money = bool(
            money_mentions(
                " ".join(
                    f"{s.title} {s.body}" for s in linked_sigs if s.metadata.get("signal_kind") != SignalKind.PROMO
                )
            )
        )

        wtp_hits = b2b_hits if on("willingness_to_pay", "budget_words") else 0
        ttr_hits = b2b_hits if on("time_to_revenue", "budget_words") else 0
        incumbent_cue = on("competition_moat", "pain_words") and (
            "legacy" in tokens or "overpriced" in tokens
        )
        has_community = on("distribution_access", "community") and any(
            s.community for s in linked_sigs
        )
        enterprise_cue = on("build_feasibility", "budget_words") and "enterprise" in tokens
        recurring_cue = (on("retention_potential", "budget_words") and "workflow" in tokens) or (
            on("retention_potential", "pain_words") and "reporting" in tokens
        )

        pain_score = _clamp_score(max(severity, 5.0 + pain_term_hits * 0.5))
        demand_score = _clamp_score(5.2 + min(4.0, avg_engagement * 0.04))
        wtp_score = _clamp_score(
            4.8
            + min(4.2, wtp_hits * 0.75)
            + (0.5 if has_money and on("willingness_to_pay", "money_mentioned", False) else 0.0)
        )
        moat_score = _clamp_score(5.5 + (1.2 if incumbent_cue else 0.3))
        dist_score = _clamp_score(6.0 + (1.5 if has_community else 0.0))
        feasibility_score = _clamp_score(7.4 - (0.6 if enterprise_cue else 0.0))
        ttr_score = _clamp_score(
            6.6
            + (0.8 if ttr_hits >= 2 else 0.0)
            + (0.3 if has_money and on("time_to_revenue", "money_mentioned", False) else 0.0)
        )
        retention_score = _clamp_score(6.2 + (1.2 if recurring_cue else 0.2))

        scores = [
            CriterionScore(
                criterion_id="pain_urgency",
                score=pain_score,
                confidence=0.65,
                rationale=f"Pain severity estimated at {pain_score}/10 from {pain_term_hits} urgency cues.",
                evidence=pp.evidence_quotes[:2],
            ),
            CriterionScore(
                criterion_id="market_demand",
                score=demand_score,
                confidence=0.6,
                rationale=f"Derived from average thread engagement ({avg_engagement:.0f} pts/comments).",
                evidence=pp.source_urls[:2],
            ),
            CriterionScore(
                criterion_id="willingness_to_pay",
                score=wtp_score,
                confidence=0.6,
                rationale=f"Detected {wtp_hits} commercial/budget signals in source text.",
                evidence=pp.existing_workarounds[:2],
            ),
            CriterionScore(
                criterion_id="competition_moat",
                score=moat_score,
                confidence=0.5,
                rationale="Focused vertical workflow wedge avoids competing head-on with horizontal suites.",
                evidence=pp.existing_workarounds[:1],
            ),
            CriterionScore(
                criterion_id="distribution_access",
                score=dist_score,
                confidence=0.65,
                rationale="Target users already gather in crawled source communities.",
                evidence=[s.community for s in linked_sigs if s.community][:2],
            ),
            CriterionScore(
                criterion_id="build_feasibility",
                score=feasibility_score,
                confidence=0.7,
                rationale="Narrow workflow automation MVP can be built with standard APIs.",
                evidence=[],
            ),
            CriterionScore(
                criterion_id="time_to_revenue",
                score=ttr_score,
                confidence=0.6,
                rationale="Can be pre-sold as a concierge pilot or self-serve micro-SaaS.",
                evidence=[],
            ),
            CriterionScore(
                criterion_id="retention_potential",
                score=retention_score,
                confidence=0.55,
                rationale="Recurring operational workflow supports monthly subscription retention.",
                evidence=[],
            ),
        ]

        community_hint = linked_sigs[0].community if linked_sigs and linked_sigs[0].community else "niche communities"
        short_topic = query.strip().title()
        ideas.append(
            BusinessIdea(
                pain_point_id=pp.id,
                title=f"{short_topic} Copilot #{idx}: {pp.title[:52]}",
                one_liner=(
                    f"Focused automation tool eliminating manual workarounds for {pp.target_persona}."
                ),
                problem_statement=pp.summary,
                target_icp=pp.target_persona,
                solution_concept=(
                    f"Lightweight SaaS workflow tailored to '{query}' that replaces "
                    f"{pp.existing_workarounds[0].lower() if pp.existing_workarounds else 'manual workarounds'} "
                    "with an opinionated 1-click pipeline and audit trail."
                ),
                monetization_model=(
                    "$49-$149/mo B2B subscription (or $19/mo prosumer tier) based on volume."
                    if b2b_hits >= 2
                    else "$19-$49/mo tiered SaaS subscription with 14-day trial."
                ),
                distribution_wedge=(
                    f"Direct problem-led outreach and helpful teardown posts inside {community_hint}, "
                    "plus comparison landing pages targeting frustrated incumbent users."
                ),
                mvp_scope=(
                    "Single core input -> automated processing -> clean export/dashboard, "
                    "ignoring team permissions and custom integrations for v1."
                ),
                assumptions_to_test=[
                    "Target users experience this bottleneck at least weekly.",
                    "Buyers will pay $49+/mo instead of continuing with spreadsheets.",
                ],
                validation_experiments=[
                    f"Message 15 commenters from {community_hint} with a 3-question discovery script.",
                    "Launch a 1-page interactive prototype with a paid early-access deposit ($29).",
                    "Run a 5-customer concierge pilot using scripts before building full UI.",
                ],
                kill_criteria=[
                    "Fewer than 3 of 15 interviewed ICPs confirm active weekly pain.",
                    "Zero pre-orders or paid pilot commitments after 20 targeted pitches.",
                ],
                tags=[query.lower(), "micro-saas" if b2b_hits < 3 else "b2b"],
                criterion_scores=scores,
                source_urls=pp.source_urls,
            )
        )

    return ideas
