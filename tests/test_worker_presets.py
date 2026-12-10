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
