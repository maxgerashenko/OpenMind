"""Helper to crawl (optional) and assemble multi-preset report context from OpenMind DB."""

import argparse
import asyncio
import json
from pathlib import Path

from openmind.config import get_settings
from openmind.models import CrawlRequest, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.presets import evaluate_idea_with_preset
from openmind.storage.db import Database


def build_report_payload(
    db: Database,
    run_ids: list[str] | None = None,
    recent_limit: int = 3,
) -> dict:
    """Collect runs, raw signals, pain points, and multi-preset idea matrices."""
    if run_ids:
        runs = [r for rid in run_ids if (r := db.get_run(rid)) is not None]
    else:
        runs = db.list_runs(limit=recent_limit)

    presets = db.list_presets()
    run_summaries = []
    idea_rows = []

    for run in runs:
        signals = db.get_signals(run.id)
        pain_points = db.get_pain_points(run.id)
        ideas = db.get_ideas(run.id)

        run_summaries.append(
            {
                "run_id": run.id,
                "query": run.query,
                "status": run.status,
                "llm_provider": run.llm_provider,
                "sources": [s.value for s in run.sources],
                "signal_count": len(signals),
                "pain_point_count": len(pain_points),
                "idea_count": len(ideas),
                "created_at": run.created_at.isoformat(),
                "top_signals": [
                    {
                        "title": s.title,
                        "url": s.url,
                        "source": s.source.value,
                        "community": s.community,
                        "engagement_score": s.engagement_score,
                        "comment_count": s.comment_count,
                        "snippet": s.body[:280],
                    }
                    for s in signals[:10]
                ],
            }
        )

        for idea in ideas:
            preset_evals = {}
            for preset in presets:
                ev = evaluate_idea_with_preset(idea, preset)
                preset_evals[preset.id] = {
                    "preset_name": preset.name,
                    "weighted_score": ev.weighted_score,
                    "verdict": ev.verdict.value,
                    "failed_thresholds": ev.failed_thresholds,
                }
            idea_rows.append(
                {
                    "run_id": run.id,
                    "query": run.query,
                    "idea": idea.model_dump(mode="json"),
                    "preset_evaluations": preset_evals,
                }
            )

    return {
        "runs": run_summaries,
        "presets": [
            {
                "id": p.id,
                "name": p.name,
                "min_selected_score": p.min_selected_score,
                "min_validate_score": p.min_validate_score,
                "min_criterion_scores": p.min_criterion_scores,
            }
            for p in presets
        ],
        "ideas": idea_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Crawl optional queries and output multi-preset JSON context for report artifacts."
    )
    parser.add_argument(
        "--queries",
        nargs="*",
        default=[],
        help="Optional queries to crawl before assembling the report.",
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        default=["hackernews", "web"],
        choices=[s.value for s in SourceType],
    )
    parser.add_argument("--rss-urls", nargs="*", default=[])
    parser.add_argument("--preset", default="bootstrapped_micro_saas")
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--max-ideas", type=int, default=5)
    parser.add_argument("--recent-runs", type=int, default=3)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.db_path)

    run_ids: list[str] = []
    for query in args.queries:
        req = CrawlRequest(
            query=query,
            sources=[SourceType(s) for s in args.sources],
            rss_urls=args.rss_urls,
            limit_per_source=args.limit,
            preset_id=args.preset,
            max_ideas=args.max_ideas,
        )
        run = asyncio.run(run_discovery_pipeline(req, db=db, settings=settings))
        run_ids.append(run.id)

    payload = build_report_payload(
        db=db,
        run_ids=run_ids or None,
        recent_limit=args.recent_runs,
    )
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
        print(f"Wrote report context to {args.out}")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
