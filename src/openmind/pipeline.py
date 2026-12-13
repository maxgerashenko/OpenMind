"""End-to-end orchestration pipeline: crawl -> save -> extract -> evaluate -> persist."""

import json
from datetime import datetime, timedelta, timezone
from typing import Callable

from openmind.agents.analyzer import (
    extract_pain_points,
    synthesize_and_evaluate_ideas,
)
from openmind.config import Settings, get_settings
from openmind.discovery import build_crawlers, crawl_sources_with_report
from openmind.niche import CompanyIndex
from openmind.discovery.base import BaseCrawler
from openmind.flow import classify_post
from openmind.llm import LLMClient, build_llm_client
from openmind.models import CrawlRequest, DiscoveryRun, RawSignal, SignalKind, SourceType, is_pain_signal
from openmind.storage.db import Database, idea_key


FETCHED_PREFIX = "fetched_history:"  # JSON list: items each source returned in its last runs
HISTORY_RUNS = 3


def _flag_silent_sources(report: list[dict], db: Database, skip: set[str] = frozenset()) -> list[dict]:
    """Compare what each source returned (before any filtering) with its last few runs. A drop to
    zero, or to under a quarter of the usual, is flagged: status "silent" plus a note. A source
    that returned nothing because it failed already has its own status. Sources whose search is limited by date on the server
    items newer than a cutoff (`skip`) are not compared: a small or empty answer is normal there."""
    out = []
    for r in report:
        if r["source_id"] in skip:
            out.append(r)
            continue
        sid, fetched = r["source_id"], int(r.get("signal_count", 0))
        try:
            hist = [int(x) for x in json.loads(db.get_setting(FETCHED_PREFIX + sid) or "[]")]
        except (ValueError, TypeError):
            hist = []
        recent = hist[-HISTORY_RUNS:]
        row = {**r, "fetched": fetched}
        if len(recent) >= 2 and r.get("status") in ("ok", "partial", "empty"):
            usual = sum(recent) / len(recent)
            if usual > 0 and (fetched == 0 or (usual >= 8 and fetched < usual / 4)):
                row["status"] = "silent"
                note = f"returned {fetched} items; the last {len(recent)} runs averaged {usual:.0f}"
                row["error"] = "; ".join(x for x in (r.get("error"), note) if x)
        out.append(row)
        if r.get("status") != "failed":
            db.set_setting(FETCHED_PREFIX + sid, json.dumps((hist + [fetched])[-10:]))
    return out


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
PAGE_CURSOR_PREFIX = "page_cursor:"  # next start page of a paged source (TrustMRR), shared by every run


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


# First-time backfill: sources whose search can be limited by date reach back a year, but only
# one slice per run, so no site sees a year of requests at once.
BACKFILL_PREFIX = "backfill_to:"  # backfill runs newest to oldest: this is the oldest moment covered so far
BACKFILL_DAYS = 183  # about 6 months
# Recency limit: a dated post older than this is not stored (old threads say little about demand now).
# Raw-layer rule only; the built-in criteria and boards are untouched. The "Fresh demand" custom
# hypothesis still discounts by post_age_years inside the limit.
MAX_POST_AGE_YEARS = 3
BACKFILL_SLICE_DAYS = 7  # one week per slice
BACKFILL_SOURCES = {"hackernews"}
# Sources that return only items newer than their last crawl. A small or empty answer is normal for
# them, so the "Went quiet" check does not compare their counts. The podcast reads its archive once
# and then only new episodes (about one a week).
# Y Combinator returns the whole directory once, then only recent launches.
DATE_LIMITED_SOURCES = BACKFILL_SOURCES | {"podcast", "ycombinator"}
BACKFILL_MIN_GAP = timedelta(minutes=55)  # between two slices of a source: one per hour, with slack for the run time (doubles per back-off level)
BACKFILL_DELAY = 3.0  # seconds between requests to one host while backfilling ...
BACKFILL_JITTER = 42.0  # ... plus up to this much random: 3 to 45 s (both double per back-off level)
BACKFILL_AT_PREFIX = "backfill_at:"
BACKFILL_SLOW_PREFIX = "backfill_slow:"  # back-off level after rate limiting: 0 = normal
BACKFILL_MAX_SLOW = 4
RATE_LIMIT_MARKERS = ("429", "403", "too many", "rate limit")


def _slow_level(db: Database, sid: str) -> int:
    try:
        return max(0, min(BACKFILL_MAX_SLOW, int(db.get_setting(BACKFILL_SLOW_PREFIX + sid) or 0)))
    except ValueError:
        return 0


def _backfill_gap(level: int) -> timedelta:
    """55 min normally (one slice an hour); doubles per back-off level (110 min, 3.7 h, 7.3 h, 14.7 h)."""
    return BACKFILL_MIN_GAP * (2 ** level)


def _backfill_slice(level: int) -> timedelta:
    """7 days normally; halves per back-off level (3, 1, 1, 1 days)."""
    return timedelta(days=max(1, BACKFILL_SLICE_DAYS // (2 ** level)))


def backfill_pending(db: Database, source_ids: list[str]) -> list[str]:
    """Backfill sources that still have slices to crawl."""
    return [i for i in source_ids if i in BACKFILL_SOURCES and not db.get_setting(LAST_CRAWL_PREFIX + i)]


def backfill_wait_seconds(db: Database, source_ids: list[str]) -> float:
    """How long to wait before the next slice: the longest per-source gap."""
    return max(
        (_backfill_gap(_slow_level(db, i)).total_seconds() for i in source_ids if i in BACKFILL_SOURCES),
        default=BACKFILL_MIN_GAP.total_seconds(),
    )


def _in_gap(db: Database, sid: str, now: datetime) -> bool:
    last = db.get_setting(BACKFILL_AT_PREFIX + sid)
    if not last:
        return False
    try:
        return now - datetime.fromisoformat(last) < _backfill_gap(_slow_level(db, sid))
    except ValueError:
        return False


def _was_rate_limited(report_row: dict) -> bool:
    err = str(report_row.get("error") or "").lower()
    return any(m in err for m in RATE_LIMIT_MARKERS)


def _backfill_windows(
    request: CrawlRequest, db: Database, since: dict[str, datetime], now: datetime
) -> dict[str, tuple[datetime, datetime]]:
    """(from, to) slice to crawl this run for each backfill source never crawled normally."""
    if request.full_crawl:
        return {}
    out: dict[str, tuple[datetime, datetime]] = {}
    for src in request.sources:
        sid = src.value
        if sid not in BACKFILL_SOURCES or sid in since:
            continue
        last = db.get_setting(BACKFILL_AT_PREFIX + sid)
        if last:
            try:
                if now - datetime.fromisoformat(last) < _backfill_gap(_slow_level(db, sid)):
                    continue  # too soon after the previous slice: skip this source this run
            except ValueError:
                pass
        end = now
        raw = db.get_setting(BACKFILL_PREFIX + sid)
        if raw:
            try:
                end = datetime.fromisoformat(raw)
            except ValueError:
                pass
        # newest slice first, so the most recent months are covered first
        out[sid] = (max(end - _backfill_slice(_slow_level(db, sid)), now - timedelta(days=BACKFILL_DAYS)), end)
    return out


def _drop_older_than_cutoff(
    signals: list[RawSignal], report: list[dict], since: dict[str, datetime],
    until: dict[str, datetime] | None = None,
) -> tuple[list[RawSignal], list[dict]]:
    """Keep only items published after the source's last crawl. Items with no publish date stay
    (the already-seen check handles them). Listings and interviews stay too: their date says when
    the business was listed or the episode aired, and their crawlers read history in steps (sold
    listings page by page, the episode archive once), so "new" for them means "not stored yet"."""
    until = until or {}

    def old(s: RawSignal) -> bool:
        cut = since.get(s.source.value)
        if not cut or not s.published_at:
            return False
        if s.metadata.get("signal_kind") in (SignalKind.LISTING, SignalKind.INTERVIEW):
            return False
        pub = s.published_at if s.published_at.tzinfo else s.published_at.replace(tzinfo=timezone.utc)
        return pub <= cut or (s.source.value in until and pub > until[s.source.value])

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


def _drop_too_old(
    signals: list[RawSignal], report: list[dict], now: datetime
) -> tuple[list[RawSignal], list[dict]]:
    """Drop dated posts older than MAX_POST_AGE_YEARS; the count shows in the source report."""
    floor = now - timedelta(days=365.25 * MAX_POST_AGE_YEARS)

    def too_old(s: RawSignal) -> bool:
        if not s.published_at or s.metadata.get("signal_kind") == SignalKind.LISTING:
            return False
        pub = s.published_at if s.published_at.tzinfo else s.published_at.replace(tzinfo=timezone.utc)
        return pub < floor

    skipped: dict[str, int] = {}
    for s in signals:
        if too_old(s):
            skipped[s.source.value] = skipped.get(s.source.value, 0) + 1
    kept = [s for s in signals if not too_old(s)]
    fixed = [
        {**r, "signal_count": r["signal_count"] - skipped.get(r["source_id"], 0),
         "skipped_too_old": skipped.get(r["source_id"], 0)}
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
        windows = _backfill_windows(request, db, since, started_at)
        # A source still inside its wait (3 h between backfill slices, or the longer wait after it
        # rate-limited us) sits this run out. Each source has its own pace.
        waiting = {
            src.value for src in request.sources
            if src.value not in windows and not request.full_crawl
            and _in_gap(db, src.value, started_at)
        }
        if waiting:
            request = request.model_copy(update={"sources": [x for x in request.sources if x.value not in waiting]})
        extra = {k: {"since": v.isoformat()} for k, v in since.items()}
        for src in request.sources:
            cursor = db.get_setting(PAGE_CURSOR_PREFIX + src.value)
            if cursor and cursor.isdigit() and not request.full_crawl:
                extra[src.value] = {**extra.get(src.value, {}), "cursor": int(cursor)}
        for k, (a, b) in windows.items():
            extra[k] = {"since": a.isoformat(), "until": b.isoformat()}
        request = request.model_copy(update={
            "source_config": {
                **request.source_config,
                **{k: {**request.source_config.get(k, {}), **v} for k, v in extra.items()},
            }
        })
        # While backfilling, the cutoff for the generic filter is the slice start.
        since = {**since, **{k: a for k, (a, _) in windows.items()}}
        if crawlers is None:
            crawlers = build_crawlers(
                user_agent=cfg.user_agent, timeout=cfg.request_timeout,
                reddit_client_id=cfg.reddit_client_id, reddit_client_secret=cfg.reddit_client_secret,
                reddit_user_agent=cfg.reddit_user_agent, trustmrr_api_key=cfg.trustmrr_api_key,
            )
        signals, source_report = await crawl_sources_with_report(
            request=request,
            user_agent=cfg.user_agent,
            timeout=cfg.request_timeout,
            request_delay=max(
                [cfg.request_delay] + [BACKFILL_DELAY * 2 ** _slow_level(db, k) for k in windows]
            ),
            request_jitter=(
                max(BACKFILL_JITTER * 2 ** _slow_level(db, k) for k in windows) if windows else None
            ),
            crawlers=crawlers,
            reddit_client_id=cfg.reddit_client_id,
            reddit_client_secret=cfg.reddit_client_secret,
            reddit_user_agent=cfg.reddit_user_agent,
            trustmrr_api_key=cfg.trustmrr_api_key,
        )
        source_report = _flag_silent_sources(source_report, db, DATE_LIMITED_SOURCES)
        signals, source_report = _drop_older_than_cutoff(signals, source_report, since, {k: b for k, (_, b) in windows.items()})
        signals, source_report = _drop_too_old(signals, source_report, started_at)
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
            sid = r["source_id"]
            if _was_rate_limited(r):
                # slow down this source: longer wait (and a smaller slice if backfilling); the same
                # slice / the same "since" is retried, so nothing is skipped
                db.set_setting(BACKFILL_SLOW_PREFIX + sid, str(min(BACKFILL_MAX_SLOW, _slow_level(db, sid) + 1)))
                db.set_setting(BACKFILL_AT_PREFIX + sid, started_at.isoformat())
                continue
            if r.get("status") == "failed":
                continue
            if r.get("next_cursor"):
                db.set_setting(PAGE_CURSOR_PREFIX + sid, str(r["next_cursor"]))
            if _slow_level(db, sid) > 0:
                db.set_setting(BACKFILL_SLOW_PREFIX + sid, str(_slow_level(db, sid) - 1))  # recovered a step
            if sid in windows and windows[sid][0] > started_at - timedelta(days=BACKFILL_DAYS):
                # more slices to go: next run continues further back from where this one stopped
                db.set_setting(BACKFILL_PREFIX + sid, windows[sid][0].isoformat())
                db.set_setting(BACKFILL_AT_PREFIX + sid, started_at.isoformat())
            else:
                db.set_setting(LAST_CRAWL_PREFIX + sid, started_at.isoformat())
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
        # Funded companies in each idea's niche: from the Y Combinator directory read in this run,
        # else from the companies already stored (empty on a machine that keeps no history).
        companies = None
        if ideas:
            directory = getattr(crawlers.get(SourceType.Y_COMBINATOR), "directory", None)
            companies = CompanyIndex(directory) if directory else db.company_index()
        db.save_idea_inputs(run.id, ideas, pain_points, pain_signals, companies=companies, query=request.query)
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
