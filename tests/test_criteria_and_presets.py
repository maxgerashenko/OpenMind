"""Tests for analytical criteria and selection preset evaluation."""

from openmind.criteria import ANALYTICAL_CRITERIA, CRITERIA_BY_ID, list_criteria
from openmind.models import (
    BusinessIdea,
    CriterionScore,
    SelectionPreset,
    SelectionVerdict,
)
from openmind.presets import (
    BUILTIN_PRESETS_BY_ID,
    evaluate_idea_with_preset,
    normalize_weights,
)


def _sample_idea(overrides: dict[str, float] | None = None) -> BusinessIdea:
    scores_by_id = {c.id: 7.5 for c in ANALYTICAL_CRITERIA}
    if overrides:
        scores_by_id.update(overrides)
    return BusinessIdea(
        title="Automated Invoice Chaser",
        one_liner="Follow up on overdue B2B invoices automatically.",
        problem_statement="Agencies spend hours chasing late client invoices manually.",
        target_icp="Boutique B2B agencies (5-25 staff)",
        solution_concept="Connects to Stripe/Xero and sends escalated reminders.",
        monetization_model="$79/mo B2B SaaS",
        distribution_wedge="Xero & QuickBooks app marketplaces",
        mvp_scope="Read-only invoice sync + email sequences",
        criterion_scores=[
            CriterionScore(
                criterion_id=cid,
                score=val,
                rationale=f"Score {val} for {cid}",
            )
            for cid, val in scores_by_id.items()
        ],
    )


def test_analytical_criteria_defined_properly():
    criteria = list_criteria()
    assert len(criteria) == 8
    assert sum(c.default_weight for c in criteria) == 1.0
    for c in criteria:
        assert c.id in CRITERIA_BY_ID
        assert len(c.evidence_signals) >= 2
        assert {"1-3", "4-6", "7-8", "9-10"}.issubset(c.scoring_anchors.keys())


def test_normalize_weights_sums_to_one():
    norm = normalize_weights({"pain_urgency": 2.0, "willingness_to_pay": 2.0, "unknown": 5.0})
    assert set(norm.keys()) == {"pain_urgency", "willingness_to_pay"}
    assert abs(sum(norm.values()) - 1.0) < 1e-9


def test_preset_selection_selected_and_floor_enforcement():
    preset = BUILTIN_PRESETS_BY_ID["bootstrapped_micro_saas"]
    strong_idea = _sample_idea({"willingness_to_pay": 8.5, "build_feasibility": 8.0})
    ev_strong = evaluate_idea_with_preset(strong_idea, preset)
    assert ev_strong.verdict == SelectionVerdict.SELECTED
    assert ev_strong.weighted_score >= 70.0
    assert ev_strong.failed_thresholds == []

    # High average overall, but fails willingness_to_pay floor (< 6.0)
    low_wtp_idea = _sample_idea(
        {
            "pain_urgency": 9.0,
            "market_demand": 9.0,
            "build_feasibility": 9.0,
            "distribution_access": 9.0,
            "willingness_to_pay": 4.0,
        }
    )
    ev_low_wtp = evaluate_idea_with_preset(low_wtp_idea, preset)
    assert ev_low_wtp.verdict == SelectionVerdict.VALIDATE_FIRST
    assert len(ev_low_wtp.failed_thresholds) == 1
    assert "Willingness to Pay" in ev_low_wtp.failed_thresholds[0]


def test_custom_preset_changes_ranking():
    idea_quick = _sample_idea(
        {"build_feasibility": 9.5, "time_to_revenue": 9.0, "market_demand": 4.0, "competition_moat": 4.0}
    )
    idea_venture = _sample_idea(
        {"build_feasibility": 4.0, "time_to_revenue": 3.5, "market_demand": 9.5, "competition_moat": 9.0}
    )

    quick_preset = BUILTIN_PRESETS_BY_ID["quick_cashflow"]
    venture_preset = BUILTIN_PRESETS_BY_ID["venture_scale"]

    assert (
        evaluate_idea_with_preset(idea_quick, quick_preset).weighted_score
        > evaluate_idea_with_preset(idea_venture, quick_preset).weighted_score
    )
    assert (
        evaluate_idea_with_preset(idea_venture, venture_preset).weighted_score
        > evaluate_idea_with_preset(idea_quick, venture_preset).weighted_score
    )

    strict_custom = SelectionPreset(
        id="ultra_strict",
        name="Ultra Strict",
        description="Needs 9+ on urgency",
        weights={"pain_urgency": 1.0},
        min_criterion_scores={"pain_urgency": 9.0, "willingness_to_pay": 9.0},
        min_selected_score=80.0,
        min_validate_score=60.0,
    )
    ev_strict = evaluate_idea_with_preset(idea_quick, strict_custom)
    assert ev_strict.verdict == SelectionVerdict.REJECTED
    assert len(ev_strict.failed_thresholds) == 2
