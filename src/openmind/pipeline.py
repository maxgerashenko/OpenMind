"""End-to-end orchestration pipeline: crawl -> save -> extract -> evaluate -> persist."""

from datetime import datetime, timezone
from typing import Callable

from openmind.agents.analyzer import (
    extract_pain_points,
    synthesize_and_evaluate_ideas,
)
from openmind.config import Settings, get_settings
from openmind.discovery import crawl_sources_with_report
from openmind.discovery.base import BaseCrawler
from openmind.llm import LLMClient, build_llm_client
from openmind.models import CrawlRequest, DiscoveryRun, SignalKind, SourceType, is_pain_signal
from openmind.storage.db import Database


async def run_discovery_pipeline(
    request: CrawlRequest,
    db: Database,
    settings: Settings | None = None,
    llm_client: LLMClient | None = None,
    crawlers: dict[SourceType, BaseCrawler] | None = None,
    after_raw_saved: Callable[[str], None] | None = None,
) -> DiscoveryRun:
    """Execute crawl, persist raw signals, extract pain points, and score business ideas."""
    cfg = settings or get_settings()
    active_llm = llm_client if llm_client is not None else build_llm_client(cfg)
    provider_label = active_llm.provider_name if active_llm else "heuristic"

    run = DiscoveryRun(
        query=request.query,
        sources=request.sources,
        preset_id=request.preset_id,
        status="running",
        llm_provider=provider_label,
    )
    db.save_run(run)

    try:
        signals, source_report = await crawl_sources_with_report(
            request=request,
            user_agent=cfg.user_agent,
            timeout=cfg.request_timeout,
            crawlers=crawlers,
            reddit_client_id=cfg.reddit_client_id,
            reddit_client_secret=cfg.reddit_client_secret,
            reddit_user_agent=cfg.reddit_user_agent,
        )
        for sig in signals:
            sig.run_id = run.id
        db.save_signals(run.id, signals)
        run.signal_count = len(signals)
        db.save_run(run)
        # Raw signals are stored; now record how each source did and the inputs each signal
        # carries (pain words, upvotes, $ mentioned, listing revenue, ...).
        db.save_run_sources(run.id, source_report)
        db.save_signal_inputs(run.id, signals)
        connections = db.get_hypothesis_connections()
        db.save_run_flow(run.id, provider_label, connections)
        if after_raw_saved is not None:
            after_raw_saved(run.id)  # e.g. upload the raw signals before anything is extracted or scored

        # Marketplace listings and interviews are saved above but must not be mistaken for
        # user pain: only community posts are clustered into pain points.
        pain_signals = [s for s in signals if is_pain_signal(s)]
        pain_points = await extract_pain_points(
            signals=pain_signals,
            query=request.query,
            llm_client=active_llm,
            max_pain_points=request.max_ideas,
        )
        for pp in pain_points:
            pp.run_id = run.id
        db.save_pain_points(run.id, pain_points)
        run.pain_point_count = len(pain_points)

        ideas = await synthesize_and_evaluate_ideas(
            pain_points=pain_points,
            signals=pain_signals,
            query=request.query,
            llm_client=active_llm,
            max_ideas=request.max_ideas,
            connections=connections,
        )
        for idea in ideas:
            idea.run_id = run.id
        db.save_ideas(run.id, ideas)
        db.save_idea_inputs(run.id, ideas, pain_points, pain_signals)
        # Link each idea to real apps (launch posts it came from, matching for-sale listings).
        listings = [s for s in signals if s.metadata.get("signal_kind") == SignalKind.LISTING]
        db.save_idea_matches(run.id, ideas, pain_points, pain_signals, listings, request.query)
        run.idea_count = len(ideas)

        run.status = "completed"
        run.completed_at = datetime.now(timezone.utc)
        db.save_run(run)
        return run
    except Exception as exc:
        run.status = "failed"
        run.error = str(exc)
        run.completed_at = datetime.now(timezone.utc)
        db.save_run(run)
        raise
