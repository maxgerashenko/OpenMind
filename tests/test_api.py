"""Tests for FastAPI endpoints."""

from fastapi.testclient import TestClient
import httpx
import respx

from openmind.api.main import create_app
from openmind.config import Settings
from openmind.discovery.hackernews import HN_SEARCH_URL
from openmind.storage.db import Database


def test_api_criteria_presets_and_runs(tmp_path):
    db = Database(tmp_path / "api.db")
    db.set_setting("last_crawl:hackernews", "2019-01-01T00:00:00+00:00")  # skip the slow first-time backfill
    settings = Settings(db_path=tmp_path / "api.db", llm_provider="heuristic")
    app = create_app(settings=settings, db=db)
    client = TestClient(app)

    assert client.get("/health").status_code == 200

    criteria_resp = client.get("/criteria")
    assert criteria_resp.status_code == 200
    assert len(criteria_resp.json()) == 8

    presets_resp = client.get("/presets")
    assert presets_resp.status_code == 200
    assert len(presets_resp.json()) >= 5

    # Create a custom selection preset
    create_preset = client.post(
        "/presets",
        json={
            "id": "my_solo_filter",
            "name": "My Solo Filter",
            "description": "Custom solo preset",
            "target_builder": "Solo",
            "weights": {"pain_urgency": 0.4, "build_feasibility": 0.6},
            "min_criterion_scores": {"build_feasibility": 6.5},
            "min_selected_score": 70.0,
            "min_validate_score": 55.0,
        },
    )
    assert create_preset.status_code == 201
    assert create_preset.json()["id"] == "my_solo_filter"

    # Cannot delete built-in preset
    del_builtin = client.delete("/presets/bootstrapped_micro_saas")
    assert del_builtin.status_code == 400

    # Mock HN crawl and trigger POST /runs
    with respx.mock:
        respx.get(HN_SEARCH_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "objectID": "501",
                            "title": "Manual payroll CSV imports are broken",
                            "story_text": "Spending hours every week fixing spreadsheets.",
                            "points": 90,
                            "num_comments": 25,
                            "_tags": ["story"],
                        }
                    ]
                },
            )
        )
        run_resp = client.post(
            "/runs",
            json={
                "query": "payroll csv",
                "sources": ["hackernews"],
                "preset_id": "my_solo_filter",
                "limit_per_source": 5,
                "max_ideas": 2,
            },
        )
    assert run_resp.status_code == 201
    run_data = run_resp.json()
    run_id = run_data["run"]["id"]
    assert len(run_data["signals"]) == 1
    assert len(run_data["ideas"]) == 1

    # Re-evaluate same run under a different built-in preset
    recheck = client.get(f"/runs/{run_id}?preset_id=venture_scale")
    assert recheck.status_code == 200
    assert recheck.json()["preset"]["id"] == "venture_scale"

    export_resp = client.get(f"/runs/{run_id}/export")
    assert export_resp.status_code == 200
    assert "OpenMind Validation Report" in export_resp.text

    ideas_resp = client.get("/ideas?preset_id=my_solo_filter")
    assert ideas_resp.status_code == 200
    assert len(ideas_resp.json()) == 1

    del_custom = client.delete("/presets/my_solo_filter")
    assert del_custom.status_code == 200
