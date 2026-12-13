"""Command-line interface for OpenMind."""

import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys

import uvicorn

from openmind.config import get_settings
from openmind.criteria import list_criteria
from openmind.export import export_history_csv, export_sources_json
from openmind.models import CrawlRequest, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.presets import evaluate_idea_with_preset
from openmind.storage.db import Database


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openmind",
        description="Crawl pain points, save research data, and validate business ideas.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser(
        "backfill",
        help="Crawl the 6-month history of new sources, one 7-day slice an hour, slowing down if rate-limited",
    )
    crawl_p = sub.add_parser("crawl", help="Crawl sources, save data, and validate ideas")
    crawl_p.add_argument(
        "query",
        nargs="?",
        default=None,
        help="Topic, niche, or pain-point query (default: the crawl_query stored in the database)",
    )
    crawl_p.add_argument(
        "--sources",
        nargs="+",
        default=None,
        help="Override the enabled sources from the `sources` table",
        choices=[s.value for s in SourceType],
    )
    crawl_p.add_argument(
        "--subreddits",
        nargs="*",
        default=None,
        help="Override subreddits from the reddit source config",
    )
    crawl_p.add_argument("--rss-urls", nargs="*", default=None)
    crawl_p.add_argument("--limit", type=int, default=15)
    crawl_p.add_argument("--max-ideas", type=int, default=5)
    crawl_p.add_argument("--full", action="store_true", help="ignore the since-last-run cutoff")
    crawl_p.add_argument("--preset", default="bootstrapped_micro_saas")
    crawl_p.add_argument("--export-md", type=Path, default=None)

    runs_p = sub.add_parser("runs", help="List saved discovery runs")
    runs_p.add_argument("--limit", type=int, default=20)

    exp_p = sub.add_parser(
        "export-csv", help="Export all saved ideas (full run history) to a CSV for the static site"
    )
    exp_p.add_argument("--out", type=Path, default=Path("docs/data/ideas.csv"))
    exp_p.add_argument(
        "--require-d1",
        action="store_true",
        help="Fail instead of exporting from the local SQLite fallback (use in CI)",
    )

    mac_p = sub.add_parser(
        "mac-run",
        help="Run a requested or due crawl once (launchd on a Mac: 1:00 AM New York and at login)",
    )
    mac_p.add_argument("--force", action="store_true", help="Run a crawl now, ignoring the schedule")
    mac_p.add_argument(
        "--sources", nargs="+", default=None, metavar="SOURCE",
        help="Crawl only these source ids (e.g. trustmrr) instead of every enabled source",
    )
    bf_p = sub.add_parser(
        "mac-backfill",
        help="One backfill slice (7 days) if it is 1-8 AM New York (launchd on a Mac, every hour)",
    )
    bf_p.add_argument("--force", action="store_true", help="Ignore the 1-8 AM window")
    serve_p = sub.add_parser(
        "mac-serve",
        help="Listen on localhost for the Worker's start-now call (reached through a Cloudflare Tunnel)",
    )
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8787)

    sub.add_parser("sources", help="List crawl sources stored in the database")
    sub.add_parser(
        "backfill-inputs",
        help="Compute input values for runs saved before the Canvas flow tables existed",
    )

    sub.add_parser("criteria", help="Print all analytical criteria definitions")
    sub.add_parser("presets", help="List built-in and saved selection presets")

    api_p = sub.add_parser("api", help="Start the FastAPI server")
    api_p.add_argument("--host", default="127.0.0.1")
    api_p.add_argument("--port", type=int, default=8000)

    ui_p = sub.add_parser("ui", help="Start the Streamlit dashboard")
    ui_p.add_argument("--port", type=int, default=8501)

    return parser


def _run_crawl(args, db: Database, settings, after_raw_saved=None) -> tuple[int, str | None]:
    """Run one crawl against `db`. Returns (exit code, run id)."""
    preset = db.get_preset(args.preset)
    if preset is None:
        print(f"Unknown preset '{args.preset}'.", file=sys.stderr)
        return 1, None
    query = (args.query or "").strip() or db.get_crawl_query()
    print(f"Crawl query: {query}")
    db_sources = db.list_sources()
    by_id = {s.id: s for s in db_sources}
    source_ids = args.sources or [s.id for s in db_sources if s.enabled]
    known = {t.value for t in SourceType}
    for sid in [i for i in source_ids if i not in known]:
        print(f"Skipping source '{sid}': no crawler implemented for it yet.", file=sys.stderr)
    source_ids = [i for i in source_ids if i in known]
    if not source_ids:
        print("No enabled sources in the `sources` table.", file=sys.stderr)
        return 1, None
    subreddits = args.subreddits
    if subreddits is None:
        subreddits = by_id["reddit"].config.get("subreddits") if "reddit" in by_id else None
    rss_urls = args.rss_urls
    if rss_urls is None:
        rss_urls = by_id["rss"].config.get("rss_urls") if "rss" in by_id else None
    req = CrawlRequest(
        query=query,
        sources=[SourceType(s) for s in source_ids],
        subreddits=subreddits or ["SaaS", "Entrepreneur", "smallbusiness"],
        rss_urls=rss_urls or [],
        source_config={s.id: s.config for s in db_sources},
        limit_per_source=args.limit,
        preset_id=args.preset,
        max_ideas=args.max_ideas,
        full_crawl=getattr(args, "full", False),
    )
    run = asyncio.run(
        run_discovery_pipeline(req, db=db, settings=settings, after_raw_saved=after_raw_saved)
    )
    ideas = db.get_ideas(run.id)
    evaluated = sorted(
        [(i, evaluate_idea_with_preset(i, preset)) for i in ideas],
        key=lambda pair: pair[1].weighted_score,
        reverse=True,
    )
    print(
        f"Run {run.id} completed: {run.signal_count} signals, "
        f"{run.pain_point_count} pain points, {run.idea_count} ideas."
    )
    for idx, (idea, ev) in enumerate(evaluated, start=1):
        print(
            f"  {idx}. [{ev.verdict.value.upper()}] {ev.weighted_score:.1f}/100 — {idea.title}"
        )
        if ev.failed_thresholds:
            print(f"     Failed floors: {json.dumps(ev.failed_thresholds)}")
    if args.export_md:
        args.export_md.write_text(
            db.export_run_markdown(run.id, preset_id=args.preset),
            encoding="utf-8",
        )
        print(f"Exported Markdown report to {args.export_md}")
    return 0, run.id


def _mac_parts(settings):
    """The Worker API client and the crawl function the Mac uses (local temp DB, then upload)."""
    import tempfile

    from openmind.runnerapi import (
        RAW_TABLES, RESULT_TABLES, RunnerClient, push_crawl_state, seed_local, upload,
    )

    client = RunnerClient(settings.runner_url, settings.runner_key)

    def crawl(query: str | list[str] | None) -> str | None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.db"
            local = Database(path)
            cfg = client.config()
            seed_local(local, cfg)
            before = {r["key"]: r["value"] for r in cfg.get("crawl_state") or []}
            if isinstance(query, list):  # backfill: only these sources
                crawl_args = build_parser().parse_args(["crawl", "--sources", *query])
            else:
                crawl_args = build_parser().parse_args(["crawl", *([query] if query else [])])
            state: dict[str, str] = {}

            def raw_saved(run_id: str) -> None:
                state["run_id"] = run_id
                upload(client, path, run_id, RAW_TABLES)  # raw signals are stored before scoring

            try:
                code, run_id = _run_crawl(crawl_args, local, settings, after_raw_saved=raw_saved)
            finally:
                # Also on failure: the run row says failed, plus whatever finished.
                rid = state.get("run_id") or (local.list_runs(limit=1) or [None])[0]
                rid = getattr(rid, "id", rid)
                if rid:
                    upload(client, path, rid, ["runs"] if "run_id" not in state else RESULT_TABLES)
                push_crawl_state(client, local, before)  # last crawl time, backfill position and pace
            if code:
                raise RuntimeError(f"crawl exited with code {code}")
            return run_id

    return client, crawl


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database.from_settings(settings)

    if args.command == "backfill":
        import time

        from openmind.pipeline import backfill_pending, backfill_wait_seconds

        ids = [s.id for s in db.list_sources() if s.enabled]
        for n in range(1, 41):  # hard stop: 40 slices
            pending = backfill_pending(db, ids)
            if not pending:
                print("Backfill done: every source is on daily updates.")
                return 0
            print(f"Backfill slice {n}: {', '.join(pending)}")
            crawl_args = build_parser().parse_args(["crawl", "--sources", *pending])
            code, _ = _run_crawl(crawl_args, db, settings)
            if code:
                return code
            wait = backfill_wait_seconds(db, pending)
            if backfill_pending(db, ids):
                print(f"Waiting {wait / 60:.0f} min before the next slice.")
                time.sleep(wait)
        return 0

    if args.command == "criteria":
        for c in list_criteria():
            print(f"[{c.id}] {c.name} (category={c.category}, weight={c.default_weight:.0%})")
            print(f"  {c.description}")
        return 0

    if args.command == "presets":
        for p in db.list_presets():
            kind = "built-in" if p.is_builtin else "custom"
            print(
                f"[{p.id}] {p.name} ({kind}) — pass>={p.min_selected_score:.0f}, "
                f"validate>={p.min_validate_score:.0f}"
            )
            print(f"  {p.description}")
        return 0

    if args.command == "sources":
        stats = db.source_stats()
        for src in db.list_sources():
            n = stats.get(src.id, {}).get("signals", 0)
            print(f"[{src.id}] {src.name} ({'enabled' if src.enabled else 'disabled'}) signals={n}")
        return 0

    if args.command == "backfill-inputs":
        done = db.backfill_inputs()
        print(
            f"Backfilled {done['runs']} run(s): {done['signal_inputs']} signal inputs, "
            f"{done['idea_inputs']} idea inputs ({db.backend})."
        )
        yc = db.backfill_company_inputs()
        print(
            f"Y Combinator inputs: filled {yc['ideas']} idea(s) and {yc['company_signals']} company record(s)."
        )
        links = db.backfill_matches()
        print(
            f"Linked {links['ideas']} idea(s) in {links['runs']} run(s) to real apps: "
            f"{links['matches']} link(s) ({db.backend})."
        )
        return 0

    if args.command in ("mac-run", "mac-serve", "mac-backfill"):
        from openmind.macrunner import run_once

        if not (settings.runner_url and settings.runner_key):
            print("OPENMIND_RUNNER_URL and OPENMIND_RUNNER_KEY must be set.", file=sys.stderr)
            return 1
        client, crawl = _mac_parts(settings)
        if args.command == "mac-run":
            only = args.sources
            run_crawl = (lambda _query: crawl(only)) if only else crawl
            print(run_once(client, run_crawl, force=args.force))
            return 0
        if args.command == "mac-backfill":
            from openmind.macrunner import run_backfill_slice

            print(run_backfill_slice(client, crawl, force=args.force))
            return 0
        from openmind.macserve import serve

        if not settings.trigger_key:
            print("OPENMIND_TRIGGER_KEY must be set.", file=sys.stderr)
            return 1
        serve(lambda: run_once(client, crawl), settings.trigger_key, args.host, args.port)
        return 0

    if args.command == "export-csv":
        if args.require_d1 and db.backend != "d1":
            print("Cloudflare D1 is not configured or unreachable; refusing to export.", file=sys.stderr)
            return 1
        text, count = export_history_csv(db)
        if count == 0:
            print("No ideas found; refusing to overwrite the CSV with an empty export.", file=sys.stderr)
            return 1
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        sources_out = args.out.with_name("sources.json")
        sources_out.write_text(export_sources_json(db), encoding="utf-8")
        print(f"Exported {count} ideas from {db.backend} to {args.out}")
        return 0

    if args.command == "runs":
        for run in db.list_runs(limit=args.limit):
            print(
                f"{run.id} | {run.status} | {run.query} | "
                f"signals={run.signal_count} ideas={run.idea_count} preset={run.preset_id}"
            )
        return 0

    if args.command == "crawl":
        code, _ = _run_crawl(args, db, settings)
        return code

    if args.command == "api":
        uvicorn.run("openmind.api.main:app", host=args.host, port=args.port, reload=False)
        return 0

    if args.command == "ui":
        app_path = Path(__file__).resolve().parent / "ui" / "app.py"
        return subprocess.call(
            [sys.executable, "-m", "streamlit", "run", str(app_path), "--server.port", str(args.port)]
        )

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
