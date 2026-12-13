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
from openmind.flow import classify_post
from openmind.llm import LLMClient, build_llm_client
from openmind.models import CrawlRequest, DiscoveryRun, RawSignal, SignalKind, SourceType, is_pain_signal
from openmind.storage.db import Database, idea_key


def _drop_already_seen(
    signals: list[RawSignal], report: list[dict], seen: set[tuple[str, str]]
) -> tuple[list[RawSignal], list[dict]]:
    """Remove community posts stored by earlier runs; fix the per-source counts to match."""
    kept = [s for s in signals if (s.source.value, s.external_id) not in seen]
    skipped: dict[str, int] = {}
    for s in signals:
        if (s.source.value, s.external_id) in seen:
            skipped[s.source.value] = skipped.get(s.source.value, 0) + 1
    fixed = [
        {**r, "signal_count": r["signal_count"] - skipped.get(r["source_id"], 0),
         "skipped_seen": skipped.get(r["source_id"], 0)}
        for r in report
    ]
    return kept, fixed


LAST_CRAWL_PREFIX = "last_crawl:"


def _since_map(request: CrawlRequest, db: Database) -> dict[str, datetime]:
    """When each source was last crawled successfully. Empty (= crawl everything) for a full crawl
    or a source never crawled before."""
    if request.full_crawl:
        return {}
    out: dict[str, datetime] = {}
    for src in request.sources:
        raw = db.get_setting(LAST_CRAWL_PREFIX + src.value)
        if raw:
            try:
                out[src.value] = datetime.fromisoformat(raw)
            except ValueError:
                pass
    return out


def _drop_older_than_cutoff(
    signals: list[RawSignal], report: list[dict], since: dict[str, datetime]
) -> tuple[list[RawSignal], list[dict]]:
    """Keep only items published after the source's last crawl. Items with no publish date stay
    (the already-seen check handles them)."""
    def old(s: RawSignal) -> bool:
        cut = since.get(s.source.value)
        if not cut or not s.published_at:
            return False
        pub = s.published_at if s.published_at.tzinfo else s.published_at.replace(tzinfo=timezone.utc)
        return pub <= cut

    skipped: dict[str, int] = {}
    for s in signals:
        if old(s):
            skipped[s.source.value] = skipped.get(s.source.value, 0) + 1
    kept = [s for s in signals if not old(s)]
    fixed = [
        {**r, "signal_count": r["signal_count"] - skipped.get(r["source_id"], 0),
         "skipped_old": skipped.get(r["source_id"], 0),
         "since": since[r["source_id"]].isoformat() if r["source_id"] in since else None}
        for r in report
    ]
    return kept, fixed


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

    started_at = datetime.now(timezone.utc)
    try:
        since = _since_map(request, db)
        request = request.model_copy(update={
            "source_config": {
                **request.source_config,
                **{k: {**request.source_config.get(k, {}), "since": v.isoformat()} for k, v in since.items()},
            }
        })
        signals, source_report = await crawl_sources_with_report(
            request=request,
            user_agent=cfg.user_agent,
            timeout=cfg.request_timeout,
            request_delay=cfg.request_delay,
            crawlers=crawlers,
            reddit_client_id=cfg.reddit_client_id,
            reddit_client_secret=cfg.reddit_client_secret,
            reddit_user_agent=cfg.reddit_user_agent,
        )
        signals, source_report = _drop_older_than_cutoff(signals, source_report, since)
        # Posts an earlier crawl already stored are not saved again: the nightly crawl would
        # otherwise re-count the same posts and inflate every score built on them.
        signals, source_report = _drop_already_seen(signals, source_report, db.seen_post_keys(run.id))
        # A maker promoting their own product is not user voice. The post is still saved
        # (raw), but tagged so it cannot feed pain points or idea scores.
        for sig in signals:
            sig.run_id = run.id
            if is_pain_signal(sig) and classify_post(sig.title)[1] == "promo":
                sig.metadata["signal_kind"] = SignalKind.PROMO
        db.save_signals(run.id, signals)
        run.signal_count = len(signals)
        db.save_run(run)
        # Raw signals are stored; now record how each source did and the inputs each signal
        # carries (pain words, upvotes, $ mentioned, listing revenue, ...).
        db.save_run_sources(run.id, source_report)
        # Remember the cutoff for next time, only for sources that did not fail outright.
        for r in source_report:
            if r.get("status") != "failed":
                db.set_setting(LAST_CRAWL_PREFIX + r["source_id"], started_at.isoformat())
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
        # An idea about a problem already stored (same title apart from the "#n" counter) is not
        # added again; the stored one is kept as is.
        known = db.existing_idea_keys()
        fresh = []
        for idea in ideas:
            k = idea_key(idea.title)
            if k in known:
                continue
            known.add(k)
            fresh.append(idea)
        ideas = fresh
        for idea in ideas:
            idea.run_id = run.id
        db.save_ideas(run.id, ideas)
        db.save_idea_inputs(run.id, ideas, pain_points, pain_signals)
        # Link each idea to real apps (launch posts it came from, matching for-sale listings).
        listings = [s for s in signals if s.metadata.get("signal_kind") == SignalKind.LISTING]
        promos = [s for s in signals if s.metadata.get("signal_kind") == SignalKind.PROMO]
        db.save_idea_matches(
            run.id, ideas, pain_points, pain_signals, listings, request.query, promo_signals=promos
        )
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
