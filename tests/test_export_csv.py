import csv
import io

from openmind.cli import main
from openmind.export import export_history_csv
from openmind.models import BusinessIdea, CriterionScore, DiscoveryRun, SourceType
from openmind.sources import MARKETPLACE_SEED_ROWS, REVIEWS_SEED_ROWS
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


def test_sources_table_seeded_and_exported(tmp_path):
    from openmind.export import sources_payload
    from openmind.models import RawSignal

    db = Database(tmp_path / "s.db")
    Database(tmp_path / "s.db")  # re-init must be idempotent
    assert {s.id for s in db.list_sources()} == {"hackernews", "reddit", "web", "rss"} | {r[0] for r in MARKETPLACE_SEED_ROWS} | {r[0] for r in REVIEWS_SEED_ROWS}
    assert {s.id for s in db.list_sources(enabled_only=True)} == {
        "hackernews", "reddit", "empireflippers", "businessesforsale", "microns",
        "buymicrostartups", "trustmrr", "appacquire", "podcast", "applereviews", "wordpressreviews",
        "ycombinator", "buildinpublic",
    }
    _seed(db, "r1", "my query")  # latest run's query no longer drives the payload
    db.save_signals("r1", [RawSignal(source=SourceType.HACKER_NEWS, external_id="1", title="t", url="https://x")])
    payload = sources_payload(db)
    assert payload["query"] == "small business pain points"
    db.set_setting("crawl_query", "invoice pain")
    assert sources_payload(db)["query"] == "invoice pain"
    hn = next(s for s in payload["sources"] if s["id"] == "hackernews")
    assert hn["signals"] == 1 and hn["enabled"] is True


def test_crawl_uses_enabled_sources_from_table(tmp_path, monkeypatch):
    import openmind.cli as cli

    monkeypatch.setenv("OPENMIND_DB_PATH", str(tmp_path / "c.db"))
    seen = {}

    async def fake_pipeline(req, db, settings=None, **kw):
        seen["sources"] = [s.value for s in req.sources]
        return DiscoveryRun(query=req.query, sources=req.sources, preset_id=req.preset_id)

    monkeypatch.setattr(cli, "run_discovery_pipeline", fake_pipeline)
    assert main(["crawl", "some query"]) == 0
    assert {"hackernews", "reddit", "empireflippers", "podcast"} <= set(seen["sources"])


def test_settings_seeded_idempotent_and_not_overwritten(tmp_path):
    db = Database(tmp_path / "q.db")
    assert db.get_crawl_query() == "small business pain points"
    db.set_setting("crawl_query", "edited")
    Database(tmp_path / "q.db")  # re-init must not overwrite an edited value
    assert db.get_crawl_query() == "edited"


def test_crawl_query_default_and_override(tmp_path, monkeypatch):
    import openmind.cli as cli

    monkeypatch.setenv("OPENMIND_DB_PATH", str(tmp_path / "d.db"))
    Database(tmp_path / "d.db").set_setting("crawl_query", "stored query")
    seen = []

    async def fake_pipeline(req, db, settings=None, **kw):
        seen.append(req.query)
        return DiscoveryRun(query=req.query, sources=req.sources, preset_id=req.preset_id)

    monkeypatch.setattr(cli, "run_discovery_pipeline", fake_pipeline)
    assert main(["crawl"]) == 0
    assert main(["crawl", "explicit"]) == 0
    assert seen == ["stored query", "explicit"]
