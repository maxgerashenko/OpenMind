import csv
import io

from openmind.cli import main
from openmind.export import export_history_csv
from openmind.models import BusinessIdea, CriterionScore, DiscoveryRun, SourceType
from openmind.storage.db import Database


def _seed(db: Database, run_id: str, query: str) -> None:
    db.save_run(
        DiscoveryRun(
            id=run_id, query=query, sources=[SourceType.HACKER_NEWS],
            preset_id="bootstrapped_micro_saas", status="completed", llm_provider="heuristic",
        )
    )
    db.save_ideas(
        run_id,
        [
            BusinessIdea(
                run_id=run_id, title=f"Idea, \"{run_id}\"", one_liner="line\nbreak",
                problem_statement="p", target_icp="i", solution_concept="s",
                monetization_model="m", distribution_wedge="d", mvp_scope="x",
                criterion_scores=[CriterionScore(criterion_id="pain_urgency", score=8, rationale="r")],
            )
        ],
    )


def test_export_keeps_old_and_new_runs(tmp_path):
    db = Database(tmp_path / "t.db")
    _seed(db, "run_old", "q1")
    _seed(db, "run_new", "q2")
    text, count = export_history_csv(db)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert count == 2 and {r["run_id"] for r in rows} == {"run_old", "run_new"}
    assert rows[0]["c_pain_urgency"] == "8.0" and "\n" in rows[0]["one_liner"]


def test_cli_refuses_empty_and_non_d1(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENMIND_DB_PATH", str(tmp_path / "e.db"))
    out = tmp_path / "ideas.csv"
    assert main(["export-csv", "--out", str(out)]) == 1 and not out.exists()
    assert main(["export-csv", "--out", str(out), "--require-d1"]) == 1
