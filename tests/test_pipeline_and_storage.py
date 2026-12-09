"""Tests for end-to-end discovery pipeline and SQLite storage."""

from typing import Any

import httpx
import pytest

from openmind.config import Settings
from openmind.discovery.base import BaseCrawler
from openmind.llm import LLMClient
from openmind.models import CrawlRequest, RawSignal, SelectionPreset, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.storage.db import Database


class FakeCrawler(BaseCrawler):
    source_type = SourceType.HACKER_NEWS

    async def crawl(
        self, client: httpx.AsyncClient, query: str, limit: int = 15, **kwargs: object
    ) -> list[RawSignal]:
        return [
            RawSignal(
                source=SourceType.HACKER_NEWS,
                external_id="sig_1",
                title="Frustrated with manual compliance reporting spreadsheets",
                body="Our B2B agency team wastes 8 hours weekly copying client CSVs and would pay for automation.",
                url="https://news.ycombinator.com/item?id=1",
                community="ask_hn",
                engagement_score=110,
                comment_count=34,
                query=query,
            ),
            RawSignal(
                source=SourceType.HACKER_NEWS,
                external_id="sig_2",
                title="Alternative to overpriced legacy onboarding software",
                body="Existing SaaS tools charge enterprise pricing for basic workflow checklists.",
                url="https://news.ycombinator.com/item?id=2",
                community="hackernews",
                engagement_score=65,
                comment_count=18,
                query=query,
            ),
        ]


class FakeLLMClient(LLMClient):
    provider_name = "fake_llm"

    async def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if "pain_points" in user_prompt:
            return {
                "pain_points": [
                    {
                        "title": "Manual compliance CSV reporting",
                        "summary": "Agencies lose 8 hours/week compiling manual spreadsheets.",
                        "target_persona": "B2B Agency Operations Leads",
                        "severity": 8.4,
                        "frequency_signal": "Weekly recurring pain",
                        "existing_workarounds": ["Manual spreadsheets"],
                        "evidence_quotes": ["wastes 8 hours weekly copying client CSVs"],
                        "signal_ids": [],
                        "source_urls": ["https://news.ycombinator.com/item?id=1"],
                    }
                ]
            }
        return {
            "ideas": [
                {
                    "pain_point_id": "",
                    "title": "ComplianceFlow",
                    "one_liner": "Automated weekly compliance reporting for B2B agencies.",
                    "problem_statement": "Agencies copy CSVs manually every week.",
                    "target_icp": "B2B Agency Operations Leads",
                    "solution_concept": "Connect data sources and auto-generate audit-ready reports.",
                    "monetization_model": "$99/mo per agency workspace",
                    "distribution_wedge": "Agency operations communities and Xero/HubSpot directories",
                    "mvp_scope": "CSV/API ingestion + scheduled PDF/Slack report",
                    "assumptions_to_test": ["Agencies pay $99/mo to save 8 hrs/wk"],
                    "validation_experiments": ["Pre-sell 5 agencies via Loom walkthrough"],
                    "kill_criteria": ["Fewer than 2 paid pilots in 14 days"],
                    "tags": ["b2b", "automation"],
                    "criterion_scores": [
                        {"criterion_id": "pain_urgency", "score": 8.5, "confidence": 0.8, "rationale": "Weekly pain"},
                        {"criterion_id": "market_demand", "score": 7.5, "confidence": 0.7, "rationale": "Strong HN engagement"},
                        {"criterion_id": "willingness_to_pay", "score": 8.2, "confidence": 0.8, "rationale": "Clear payroll ROI"},
                        {"criterion_id": "competition_moat", "score": 7.0, "confidence": 0.6, "rationale": "Agency focus"},
                        {"criterion_id": "distribution_access", "score": 7.8, "confidence": 0.7, "rationale": "Reachable ICP"},
                        {"criterion_id": "build_feasibility", "score": 8.0, "confidence": 0.8, "rationale": "2-week MVP"},
                        {"criterion_id": "time_to_revenue", "score": 7.5, "confidence": 0.7, "rationale": "Fast pilot"},
                        {"criterion_id": "retention_potential", "score": 8.0, "confidence": 0.7, "rationale": "Weekly workflow"},
                    ],
                }
            ]
        }


@pytest.mark.asyncio
async def test_pipeline_heuristic_and_persistence(tmp_path):
    db = Database(tmp_path / "openmind.db")
    settings = Settings(db_path=tmp_path / "openmind.db", llm_provider="heuristic")
    req = CrawlRequest(
        query="compliance reporting",
        sources=[SourceType.HACKER_NEWS],
        preset_id="bootstrapped_micro_saas",
        max_ideas=3,
    )

    run = await run_discovery_pipeline(
        request=req,
        db=db,
        settings=settings,
        crawlers={SourceType.HACKER_NEWS: FakeCrawler("TestBot")},
    )
    assert run.status == "completed"
    assert run.signal_count == 2
    assert run.pain_point_count == 2
    assert run.idea_count == 2

    loaded_run = db.get_run(run.id)
    assert loaded_run is not None
    assert len(db.get_signals(run.id)) == 2
    assert len(db.get_pain_points(run.id)) == 2
    assert len(db.get_ideas(run.id)) == 2

    md = db.export_run_markdown(run.id)
    assert "OpenMind Validation Report: compliance reporting" in md


@pytest.mark.asyncio
async def test_pipeline_with_llm_and_custom_preset_storage(tmp_path):
    db = Database(tmp_path / "openmind_llm.db")
    custom = SelectionPreset(
        id="agency_focus",
        name="Agency Focus",
        description="Targets high-WTP agency tools",
        weights={"willingness_to_pay": 0.5, "pain_urgency": 0.5},
        min_criterion_scores={"willingness_to_pay": 7.5},
    )
    db.save_preset(custom)
    assert db.get_preset("agency_focus") is not None

    req = CrawlRequest(
        query="compliance reporting",
        sources=[SourceType.HACKER_NEWS],
        preset_id="agency_focus",
        max_ideas=2,
    )
    run = await run_discovery_pipeline(
        request=req,
        db=db,
        settings=Settings(db_path=tmp_path / "openmind_llm.db"),
        llm_client=FakeLLMClient(),
        crawlers={SourceType.HACKER_NEWS: FakeCrawler("TestBot")},
    )
    assert run.llm_provider == "fake_llm"
    ideas = db.get_ideas(run.id)
    assert len(ideas) == 1
    assert ideas[0].title == "ComplianceFlow"
    assert len(ideas[0].criterion_scores) == 8
