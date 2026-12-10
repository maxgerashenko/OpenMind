"""Regenerate worker/src/presets.json and the methodology JSON (Worker + docs/data) from Python (single source of truth)."""

import json
from pathlib import Path

from openmind.criteria import ANALYTICAL_CRITERIA
from openmind.presets import BUILTIN_PRESETS

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "worker" / "src" / "presets.json"
METHODOLOGY_OUTS = [
    ROOT / "worker" / "src" / "methodology.json",
    ROOT / "docs" / "data" / "methodology.json",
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
            }
            for p in BUILTIN_PRESETS
        ],
        "scoring": [
            "Each idea gets a 1-10 score per criterion (anchors below). A missing score counts as 5 for the weighted score and 0 for minimum checks.",
            "Preset weights are normalized to sum to 1. Weighted score = sum(criterion score x weight) x 10, so it ranges 0-100.",
            "A criterion fails when its score is below the preset's minimum for it.",
            "Selected: weighted score >= the selected threshold and no failed minimums.",
            "Validate first: weighted score >= the validate threshold and at most one failed minimum.",
            "Rejected: everything else.",
        ],
    }


def build() -> dict:
    return {
        "criteria": [c.id for c in ANALYTICAL_CRITERIA],
        "presets": {
            p.id: {
                "name": p.name,
                "weights": p.weights,
                "min_criterion_scores": p.min_criterion_scores,
                "min_selected_score": p.min_selected_score,
                "min_validate_score": p.min_validate_score,
            }
            for p in BUILTIN_PRESETS
        },
    }


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), indent=2, sort_keys=True) + "\n")
    print(f"wrote {OUT}")
    for path in METHODOLOGY_OUTS:
        path.write_text(json.dumps(build_methodology(), indent=2, sort_keys=True) + "\n")
        print(f"wrote {path}")
