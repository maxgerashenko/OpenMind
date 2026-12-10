"""Selection presets built from analytical criteria, plus scoring & selection engine."""

from openmind.criteria import ANALYTICAL_CRITERIA, CRITERIA_BY_ID
from openmind.models import (
    BusinessIdea,
    CriterionScore,
    PresetEvaluation,
    SelectionPreset,
    SelectionVerdict,
)

# Hypotheses whose score is not measured from crawled data today: the heuristic gives the same
# value to every idea (competition 5.8, distribution 7.5, build 7.4 in the 2026-12-10 audit) and
# no source collects competitor, channel or build data. Remove an id here once an input feeds it.
UNMEASURED_CRITERIA: frozenset[str] = frozenset(
    {"competition_moat", "distribution_access", "build_feasibility"}
)

# TODO(custom hypotheses): once custom hypotheses exist, add a minimum on "Real user voice" to the
# boards so posts where a seller promotes their own product cannot be selected. Boards can only
# reference the 8 built-in criteria today, so the minimum cannot be expressed yet. Ideas scored
# before that hypothesis exists will have no score for it: evaluate_idea_with_preset reports that
# as an unscored minimum (cannot be Selected) instead of a failed one, see below.

BUILTIN_PRESETS: list[SelectionPreset] = [
    SelectionPreset(
        id="bootstrapped_micro_saas",
        name="Bootstrapped Micro-SaaS",
        description=(
            "Optimized for solo founders or tiny teams: prioritizes fast MVP build, "
            "easy ICP reachability, clear willingness to pay, and fast time to first dollar."
        ),
        target_builder="Solo founder / indie hacker",
        weights={
            "pain_urgency": 0.16,
            "market_demand": 0.08,
            "willingness_to_pay": 0.20,
            "competition_moat": 0.10,
            "distribution_access": 0.16,
            "build_feasibility": 0.14,
            "time_to_revenue": 0.10,
            "retention_potential": 0.06,
        },
        min_criterion_scores={
            "pain_urgency": 6.0,
            "willingness_to_pay": 6.0,
            "build_feasibility": 6.0,
        },
        min_selected_score=70.0,
        min_validate_score=62.0,
        is_builtin=True,
    ),
    SelectionPreset(
        id="b2b_high_ticket",
        name="B2B High-Ticket Painkiller",
        description=(
            "Targets expensive business bottlenecks with strong budgets, high urgency, "
            "and sticky recurring workflows."
        ),
        target_builder="B2B SaaS / founder-led sales",
        weights={
            "pain_urgency": 0.22,
            "market_demand": 0.12,
            "willingness_to_pay": 0.26,
            "competition_moat": 0.12,
            "distribution_access": 0.08,
            "build_feasibility": 0.05,
            "time_to_revenue": 0.05,
            "retention_potential": 0.10,
        },
        min_criterion_scores={
            "pain_urgency": 6.5,
            "willingness_to_pay": 7.0,
            "retention_potential": 6.0,
        },
        min_selected_score=72.0,
        min_validate_score=58.0,
        is_builtin=True,
    ),
    SelectionPreset(
        id="quick_cashflow",
        name="48-Hour MVP / Quick Cashflow",
        description=(
            "Filters ruthlessly for ideas that can be built in days, pre-sold directly "
            "in accessible communities, and generate immediate cashflow."
        ),
        target_builder="Rapid experimenter / productized builder",
        weights={
            "pain_urgency": 0.14,
            "market_demand": 0.06,
            "willingness_to_pay": 0.18,
            "competition_moat": 0.04,
            "distribution_access": 0.20,
            "build_feasibility": 0.20,
            "time_to_revenue": 0.14,
            "retention_potential": 0.04,
        },
        # Minimums on build feasibility (7.0) and time to revenue (6.5) were dropped on
        # 2026-12-10: neither is measured yet, so they passed every idea. Restore them once
        # those hypotheses read real data.
        min_criterion_scores={
            "distribution_access": 6.0,
        },
        min_selected_score=70.0,
        min_validate_score=62.0,
        is_builtin=True,
    ),
    SelectionPreset(
        id="venture_scale",
        name="Venture-Scale / Defensible Platform",
        description=(
            "Prioritizes large growing markets, durable competitive moats, and high "
            "long-term retention over short-term build simplicity."
        ),
        target_builder="VC-backed or ambitious multi-founder team",
        weights={
            "pain_urgency": 0.16,
            "market_demand": 0.24,
            "willingness_to_pay": 0.16,
            "competition_moat": 0.20,
            "distribution_access": 0.08,
            "build_feasibility": 0.02,
            "time_to_revenue": 0.02,
            "retention_potential": 0.12,
        },
        min_criterion_scores={
            "market_demand": 7.0,
            "competition_moat": 6.5,
            "pain_urgency": 6.5,
        },
        min_selected_score=74.0,
        min_validate_score=60.0,
        # The competition minimum stays, but competition has no data behind it, so this board
        # gives no verdict ("not assessable") until competition leaves UNMEASURED_CRITERIA.
        requires_measured=["competition_moat"],
        is_builtin=True,
    ),
    SelectionPreset(
        id="measured_only",
        name="Measured Only",
        description=(
            "Uses only the three hypotheses that respond to crawled data today: pain, "
            "willingness to pay and demand. Nothing rests on the hypotheses that are "
            "constants, so this is the honest view until the others are measured."
        ),
        target_builder="Anyone reading today's data at face value",
        weights={
            "pain_urgency": 0.40,
            "market_demand": 0.25,
            "willingness_to_pay": 0.35,
            "competition_moat": 0.0,
            "distribution_access": 0.0,
            "build_feasibility": 0.0,
            "time_to_revenue": 0.0,
            "retention_potential": 0.0,
        },
        min_criterion_scores={},
        min_selected_score=70.0,
        min_validate_score=60.0,
        is_builtin=True,
    ),
    SelectionPreset(
        id="balanced_default",
        name="Balanced Analytical Default",
        description=(
            "Uses the baseline analytical criteria weights evenly across market, "
            "economics, defensibility, and execution."
        ),
        target_builder="Generalist product team",
        weights={c.id: c.default_weight for c in ANALYTICAL_CRITERIA},
        min_criterion_scores={
            "pain_urgency": 5.5,
            "willingness_to_pay": 5.5,
        },
        min_selected_score=70.0,
        min_validate_score=62.0,
        is_builtin=True,
    ),
]

BUILTIN_PRESETS_BY_ID: dict[str, SelectionPreset] = {p.id: p for p in BUILTIN_PRESETS}


def normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    """Normalize positive criterion weights to sum to 1.0."""
    positive = {k: float(v) for k, v in weights.items() if v > 0 and k in CRITERIA_BY_ID}
    total = sum(positive.values())
    if total <= 0:
        equal = 1.0 / len(ANALYTICAL_CRITERIA)
        return {c.id: equal for c in ANALYTICAL_CRITERIA}
    return {k: v / total for k, v in positive.items()}


def evaluate_idea_with_preset(
    idea: BusinessIdea,
    preset: SelectionPreset,
) -> PresetEvaluation:
    """Apply a selection preset to an idea's criterion scores and produce a verdict."""
    score_map: dict[str, CriterionScore] = {
        cs.criterion_id: cs for cs in idea.criterion_scores
    }
    norm_weights = normalize_weights(preset.weights)

    weighted_sum_10 = 0.0
    breakdown: dict[str, float] = {}
    for criterion_id, weight in norm_weights.items():
        cs = score_map.get(criterion_id)
        raw_score = cs.score if cs is not None else 5.0
        contribution_100 = round(raw_score * 10.0 * weight, 2)
        breakdown[criterion_id] = contribution_100
        weighted_sum_10 += raw_score * weight

    weighted_score = round(min(100.0, max(0.0, weighted_sum_10 * 10.0)), 1)

    # A minimum on a hypothesis the idea has no score for (for example one added after the idea
    # was scored) is "unscored", not failed: the weighted score treats the same gap as a neutral
    # 5, so counting it as 0 here would reject old ideas for a missing measurement.
    failed_thresholds: list[str] = []
    unscored_minimums: list[str] = []
    for criterion_id, minimum in preset.min_criterion_scores.items():
        cs = score_map.get(criterion_id)
        criterion_name = (
            CRITERIA_BY_ID[criterion_id].name
            if criterion_id in CRITERIA_BY_ID
            else criterion_id
        )
        if cs is None:
            unscored_minimums.append(f"{criterion_name}: not scored (min {minimum:.1f})")
        elif cs.score < minimum:
            failed_thresholds.append(
                f"{criterion_name}: {cs.score:.1f} < min {minimum:.1f}"
            )

    not_assessable = [c for c in preset.requires_measured if c in UNMEASURED_CRITERIA]

    if not_assessable:
        verdict = SelectionVerdict.NOT_ASSESSABLE
    elif (
        weighted_score >= preset.min_selected_score
        and not failed_thresholds
        and not unscored_minimums
    ):
        verdict = SelectionVerdict.SELECTED
    elif weighted_score >= preset.min_validate_score and len(failed_thresholds) <= 1:
        verdict = SelectionVerdict.VALIDATE_FIRST
    else:
        verdict = SelectionVerdict.REJECTED

    return PresetEvaluation(
        preset_id=preset.id,
        preset_name=preset.name,
        weighted_score=weighted_score,
        verdict=verdict,
        failed_thresholds=failed_thresholds,
        unscored_minimums=unscored_minimums,
        not_assessable=not_assessable,
        breakdown=breakdown,
    )
