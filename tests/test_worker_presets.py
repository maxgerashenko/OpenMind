import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_worker_presets_json_is_in_sync():
    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "gen_worker_presets.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    on_disk = json.loads((ROOT / "worker" / "src" / "presets.json").read_text())
    assert on_disk == json.loads(json.dumps(gen.build())), (
        "Run `uv run python scripts/gen_worker_presets.py` to refresh worker/src/presets.json"
    )


def test_methodology_json_is_in_sync():
    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "gen_worker_presets.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    expected = json.loads(json.dumps(gen.build_methodology()))
    for path in gen.METHODOLOGY_OUTS:
        assert json.loads(path.read_text()) == expected, (
            "Run `uv run python scripts/gen_worker_presets.py` to refresh " + str(path)
        )


def test_heuristic_inputs_cover_every_criterion():
    from openmind.criteria import ANALYTICAL_CRITERIA

    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "gen_worker_presets.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert set(gen.HEURISTIC_INPUTS) == {c.id for c in ANALYTICAL_CRITERIA}


def test_flow_outputs_are_in_sync():
    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "gen_worker_presets.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    hint = "Run `uv run python scripts/gen_worker_presets.py` to refresh "
    assert json.loads(gen.FLOW_OUT.read_text()) == json.loads(json.dumps(gen.build_flow())), hint + str(gen.FLOW_OUT)
    for path, builder in gen.TEXT_OUTS.items():
        assert path.read_text() == builder(), hint + str(path)
