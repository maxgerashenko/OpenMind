"""The Worker's list of date-searchable sources must match the Python crawler's."""
import re
from pathlib import Path

from openmind.pipeline import BACKFILL_SOURCES


def test_worker_backfill_sources_match_python():
    js = (Path(__file__).parent.parent / "worker/src/flow.js").read_text()
    m = re.search(r"const BACKFILL_SOURCES = new Set\(\[(.*?)\]\)", js)
    assert m, "BACKFILL_SOURCES not found in flow.js"
    assert set(re.findall(r'"([^"]+)"', m.group(1))) == set(BACKFILL_SOURCES)
