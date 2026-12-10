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
    UNMEASURED_CRITERIA,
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


def _idea_with_scores(scores: dict[str, float]) -> BusinessIdea:
    idea = _sample_idea()
    idea.criterion_scores = [
        CriterionScore(criterion_id=cid, score=val, rationale="test") for cid, val in scores.items()
    ]
    return idea


def test_measured_only_board_ignores_unmeasured_hypotheses():
    preset = BUILTIN_PRESETS_BY_ID["measured_only"]
    assert normalize_weights(preset.weights) == {
        "pain_urgency": 0.40,
        "market_demand": 0.25,
        "willingness_to_pay": 0.35,
    }
    assert not set(normalize_weights(preset.weights)) & UNMEASURED_CRITERIA
    base = {"pain_urgency": 8.0, "market_demand": 6.0, "willingness_to_pay": 7.0}
    low = evaluate_idea_with_preset(_idea_with_scores({**base, "competition_moat": 1.0, "build_feasibility": 1.0}), preset)
    high = evaluate_idea_with_preset(_idea_with_scores({**base, "competition_moat": 10.0, "build_feasibility": 10.0}), preset)
    assert low.weighted_score == high.weighted_score == 71.5
    assert low.verdict == SelectionVerdict.SELECTED


def test_validate_bars_sit_above_the_heuristic_floor():
    # Lowest score the heuristic can give each hypothesis (2026-12-10 audit).
    floor = {
        "pain_urgency": 5.0, "market_demand": 5.2, "willingness_to_pay": 4.8,
        "competition_moat": 5.8, "distribution_access": 6.0, "build_feasibility": 6.8,
        "time_to_revenue": 6.6, "retention_potential": 6.4,
    }
    for pid in ("bootstrapped_micro_saas", "quick_cashflow", "balanced_default"):
        preset = BUILTIN_PRESETS_BY_ID[pid]
        assert preset.min_validate_score == 62.0
        ev = evaluate_idea_with_preset(_idea_with_scores(floor), preset)
        assert ev.weighted_score < preset.min_validate_score
        assert ev.verdict == SelectionVerdict.REJECTED


def test_quick_cashflow_has_no_minimum_on_unmeasured_build_and_speed():
    assert BUILTIN_PRESETS_BY_ID["quick_cashflow"].min_criterion_scores == {"distribution_access": 6.0}


def test_venture_scale_is_not_assessable_while_competition_is_unmeasured(monkeypatch):
    preset = BUILTIN_PRESETS_BY_ID["venture_scale"]
    assert preset.min_criterion_scores["competition_moat"] == 6.5
    strong = _sample_idea({c.id: 9.5 for c in ANALYTICAL_CRITERIA})
    ev = evaluate_idea_with_preset(strong, preset)
    assert ev.verdict == SelectionVerdict.NOT_ASSESSABLE
    assert ev.not_assessable == ["competition_moat"]
    assert ev.weighted_score == 95.0

    # Once competition is measured the ordinary verdicts return.
    import openmind.presets as presets_module

    monkeypatch.setattr(presets_module, "UNMEASURED_CRITERIA", frozenset())
    assert evaluate_idea_with_preset(strong, preset).verdict == SelectionVerdict.SELECTED


def test_missing_score_is_unscored_not_failed_against_a_minimum():
    preset = SelectionPreset(
        id="needs_new",
        name="Needs a hypothesis added later",
        description="",
        weights={"pain_urgency": 1.0},
        min_criterion_scores={"willingness_to_pay": 6.0},
        min_selected_score=70.0,
        min_validate_score=55.0,
    )
    ev = evaluate_idea_with_preset(_idea_with_scores({"pain_urgency": 9.0}), preset)
    assert ev.failed_thresholds == []
    assert len(ev.unscored_minimums) == 1 and "not scored" in ev.unscored_minimums[0]
    # Good enough to select on score, but an unchecked minimum caps it at validate first.
    assert ev.weighted_score == 90.0
    assert ev.verdict == SelectionVerdict.VALIDATE_FIRST

    scored_low = evaluate_idea_with_preset(
        _idea_with_scores({"pain_urgency": 9.0, "willingness_to_pay": 4.0}), preset
    )
    assert len(scored_low.failed_thresholds) == 1 and scored_low.unscored_minimums == []
