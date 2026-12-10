"""Regenerate worker/src/presets.json from the Python built-in presets (single source of truth)."""

import json
from pathlib import Path

from openmind.criteria import ANALYTICAL_CRITERIA
from openmind.presets import BUILTIN_PRESETS

OUT = Path(__file__).resolve().parent.parent / "worker" / "src" / "presets.json"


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
