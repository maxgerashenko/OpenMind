"""Streamlit dashboard for OpenMind idea crawling, data storage, criteria, and selection presets."""

import asyncio
import json
import re

import pandas as pd
import streamlit as st

from openmind.config import get_settings
from openmind.criteria import CRITERIA_BY_ID, list_criteria
from openmind.models import CrawlRequest, SelectionPreset, SelectionVerdict, SourceType
from openmind.pipeline import run_discovery_pipeline
from openmind.presets import evaluate_idea_with_preset
from openmind.storage.db import Database


def _get_db() -> Database:
    settings = get_settings()
    return Database.from_settings(settings)


def main() -> None:
    st.set_page_config(
        page_title="OpenMind — Idea Crawler & Validator",
        page_icon="🧠",
        layout="wide",
    )
    settings = get_settings()
    db = _get_db()
    presets = db.list_presets()
    preset_map = {p.id: p for p in presets}

    st.title("OpenMind — Business Idea Discovery & Validation")
    st.caption(
        f"LLM Mode: `{settings.llm_provider}` | Storage: `{'Cloudflare D1' if db.backend == 'd1' else settings.db_path}`"
    )

    with st.sidebar:
        st.header("1. Active Selection Preset")
        preset_ids = [p.id for p in presets]
        default_idx = (
            preset_ids.index("bootstrapped_micro_saas")
            if "bootstrapped_micro_saas" in preset_ids
            else 0
        )
        active_preset_id = st.selectbox(
            "Score & filter ideas using:",
            options=preset_ids,
            index=default_idx,
            format_func=lambda pid: preset_map[pid].name,
        )
        active_preset = preset_map[active_preset_id]
        st.info(
            f"**{active_preset.name}**\n\n{active_preset.description}\n\n"
            f"Pass: >= {active_preset.min_selected_score:.0f}/100 | "
            f"Validate: >= {active_preset.min_validate_score:.0f}/100"
        )

        st.divider()
        st.header("2. Crawl New Ideas")
        with st.form("crawl_form"):
            query = st.text_input("Topic / Niche / Pain Query", placeholder="e.g. invoice automation")
            sources = st.multiselect(
                "Sources to crawl",
                options=[s.value for s in SourceType],
                default=[SourceType.HACKER_NEWS.value, SourceType.REDDIT.value],
            )
            subreddits_raw = st.text_input(
                "Subreddits (comma-separated)",
                value="SaaS, Entrepreneur, smallbusiness",
            )
            rss_raw = st.text_area(
                "Optional RSS/Atom feed URLs (one per line)",
                height=68,
            )
            limit_per_source = st.slider("Signals per source", 5, 30, 12)
            max_ideas = st.slider("Max ideas to synthesize", 1, 10, 5)
            submitted = st.form_submit_button("Crawl, Save & Validate", type="primary")

        if submitted:
            if not query.strip():
                st.error("Enter a topic or pain query before crawling.")
            elif not sources:
                st.error("Select at least one crawl source.")
            else:
                req = CrawlRequest(
                    query=query.strip(),
                    sources=[SourceType(s) for s in sources],
                    subreddits=[s.strip() for s in subreddits_raw.split(",") if s.strip()],
                    rss_urls=[u.strip() for u in rss_raw.splitlines() if u.strip()],
                    limit_per_source=limit_per_source,
                    preset_id=active_preset.id,
                    max_ideas=max_ideas,
                )
                with st.spinner("Crawling communities, saving signals, and evaluating ideas..."):
                    run = asyncio.run(run_discovery_pipeline(req, db=db, settings=settings))
                st.success(
                    f"Saved run `{run.id}`: {run.signal_count} signals, "
                    f"{run.pain_point_count} pain points, {run.idea_count} ideas."
                )
                st.session_state["selected_run_id"] = run.id

    runs = db.list_runs(limit=50)
    selected_run_id: str | None = None
    if runs:
        run_options = [r.id for r in runs]
        default_run = st.session_state.get("selected_run_id")
        run_idx = run_options.index(default_run) if default_run in run_options else 0
        run_labels = {
            r.id: f"{r.query} ({r.signal_count} signals, {r.idea_count} ideas) — {r.created_at.strftime('%Y-%m-%d %H:%M')}"
            for r in runs
        }
        selected_run_id = st.selectbox(
            "Saved Discovery Run",
            options=run_options,
            index=run_idx,
            format_func=lambda rid: run_labels[rid],
        )

    tab_ideas, tab_data, tab_criteria, tab_presets = st.tabs(
        [
            "Validated Ideas",
            "Saved Crawled Data",
            "Analytical Criteria",
            "Selection Presets",
        ]
    )

    with tab_ideas:
        _render_ideas_tab(db, selected_run_id, active_preset)

    with tab_data:
        _render_crawled_data_tab(db, selected_run_id)

    with tab_criteria:
        _render_criteria_tab()

    with tab_presets:
        _render_presets_tab(db, presets)


def _render_ideas_tab(
    db: Database, run_id: str | None, active_preset: SelectionPreset
) -> None:
    ideas = db.get_ideas(run_id=run_id) if run_id else db.get_ideas()
    if not ideas:
        st.info("No saved ideas yet. Use the sidebar to crawl a topic and generate validated ideas.")
        return

    verdict_filter = st.multiselect(
        "Filter by Selection Verdict",
        options=[v.value for v in SelectionVerdict],
        default=[v.value for v in SelectionVerdict],
    )

    evaluated = [(idea, evaluate_idea_with_preset(idea, active_preset)) for idea in ideas]
    evaluated.sort(key=lambda pair: pair[1].weighted_score, reverse=True)
    filtered = [
        (idea, ev) for idea, ev in evaluated if ev.verdict.value in verdict_filter
    ]

    if run_id:
        col_dl1, col_dl2 = st.columns(2)
        with col_dl1:
            st.download_button(
                "Export Run Report (Markdown)",
                data=db.export_run_markdown(run_id, preset_id=active_preset.id),
                file_name=f"{run_id}_{active_preset.id}.md",
                mime="text/markdown",
            )
        with col_dl2:
            export_json = json.dumps(
                [
                    {"idea": i.model_dump(mode="json"), "evaluation": e.model_dump(mode="json")}
                    for i, e in evaluated
                ],
                indent=2,
            )
            st.download_button(
                "Export Evaluated Ideas (JSON)",
                data=export_json,
                file_name=f"{run_id}_{active_preset.id}.json",
                mime="application/json",
            )

    for idea, ev in filtered:
        badge = {
            SelectionVerdict.SELECTED: "🟢 SELECTED",
            SelectionVerdict.VALIDATE_FIRST: "🟡 VALIDATE FIRST",
            SelectionVerdict.REJECTED: "🔴 REJECTED",
            SelectionVerdict.NOT_ASSESSABLE: "⚪ NOT ASSESSABLE",
        }[ev.verdict]
        with st.expander(
            f"{badge} | {ev.weighted_score:.1f}/100 — {idea.title}",
            expanded=(ev.verdict == SelectionVerdict.SELECTED),
        ):
            st.markdown(f"**One-liner:** {idea.one_liner}")
            c1, c2 = st.columns(2)
            with c1:
                st.markdown(f"**Target ICP:** {idea.target_icp}")
                st.markdown(f"**Problem:** {idea.problem_statement}")
                st.markdown(f"**Solution:** {idea.solution_concept}")
            with c2:
                st.markdown(f"**Monetization:** {idea.monetization_model}")
                st.markdown(f"**Distribution Wedge:** {idea.distribution_wedge}")
                st.markdown(f"**MVP Scope:** {idea.mvp_scope}")

            if ev.failed_thresholds:
                st.warning(
                    "Failed preset floor rules: " + "; ".join(ev.failed_thresholds)
                )

            score_rows = [
                {
                    "Criterion": CRITERIA_BY_ID[cs.criterion_id].name
                    if cs.criterion_id in CRITERIA_BY_ID
                    else cs.criterion_id,
                    "Score (1-10)": cs.score,
                    "Weighted Pts": ev.breakdown.get(cs.criterion_id, 0.0),
                    "Rationale": cs.rationale,
                }
                for cs in idea.criterion_scores
            ]
            st.dataframe(pd.DataFrame(score_rows), use_container_width=True, hide_index=True)

            if idea.validation_experiments:
                st.markdown("**48-Hour Validation Experiments:**")
                for exp in idea.validation_experiments:
                    st.markdown(f"- {exp}")
            if idea.kill_criteria:
                st.markdown("**Kill Criteria:**")
                for kc in idea.kill_criteria:
                    st.markdown(f"- {kc}")
            if idea.source_urls:
                st.markdown("**Source Evidence:** " + " | ".join(idea.source_urls))


def _render_crawled_data_tab(db: Database, run_id: str | None) -> None:
    if not run_id:
        st.info("Select or run a crawl in the sidebar to inspect saved signals and pain points.")
        return

    signals = db.get_signals(run_id)
    pain_points = db.get_pain_points(run_id)

    st.subheader(f"Extracted Pain Points ({len(pain_points)})")
    for pp in pain_points:
        with st.container(border=True):
            st.markdown(f"**{pp.title}** — Severity `{pp.severity:.1f}/10`")
            st.write(pp.summary)
            st.caption(f"Persona: {pp.target_persona} | {pp.frequency_signal}")
            if pp.existing_workarounds:
                st.markdown("Workarounds: " + ", ".join(pp.existing_workarounds))

    st.subheader(f"Raw Saved Signals ({len(signals)})")
    if signals:
        df = pd.DataFrame(
            [
                {
                    "Source": s.source.value,
                    "Community": s.community,
                    "Title": s.title,
                    "Score": s.engagement_score,
                    "Comments": s.comment_count,
                    "URL": s.url,
                    "Snippet": s.body[:220],
                }
                for s in signals
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
        st.download_button(
            "Download Crawled Signals (CSV)",
            data=df.to_csv(index=False),
            file_name=f"{run_id}_signals.csv",
            mime="text/csv",
        )


def _render_criteria_tab() -> None:
    st.subheader("Analytical Criteria & Scoring Rubric")
    st.write(
        "Every crawled pain point and synthesized business idea is evaluated across "
        "these 8 standardized analytical criteria (1.0–10.0)."
    )
    for c in list_criteria():
        with st.container(border=True):
            killer = " · ⚠️ Killer Risk" if c.is_killer_risk else ""
            st.markdown(
                f"### {c.name} (`{c.id}`)\n"
                f"**Category:** {c.category.title()} · **Default Weight:** {c.default_weight:.0%}{killer}"
            )
            st.write(c.description)
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**Evidence Signals:**")
                for sig in c.evidence_signals:
                    st.markdown(f"- {sig}")
            with c2:
                st.markdown("**Scoring Anchors (1–10):**")
                for band, desc in c.scoring_anchors.items():
                    st.markdown(f"- **{band}:** {desc}")


def _render_presets_tab(db: Database, presets: list[SelectionPreset]) -> None:
    st.subheader("Built-in & Custom Selection Presets")
    for p in presets:
        with st.expander(
            f"{p.name} (`{p.id}`) — {'Built-in' if p.is_builtin else 'Custom'}",
            expanded=False,
        ):
            st.write(p.description)
            st.markdown(
                f"**Builder Profile:** {p.target_builder or 'General'} | "
                f"**Pass:** >= {p.min_selected_score:.0f} | "
                f"**Validate First:** >= {p.min_validate_score:.0f}"
            )
            weight_df = pd.DataFrame(
                [
                    {
                        "Criterion": CRITERIA_BY_ID[cid].name
                        if cid in CRITERIA_BY_ID
                        else cid,
                        "Weight": w,
                        "Min Score Floor": p.min_criterion_scores.get(cid, 0.0),
                    }
                    for cid, w in p.weights.items()
                ]
            )
            st.dataframe(weight_df, use_container_width=True, hide_index=True)
            if not p.is_builtin:
                if st.button(f"Delete Preset '{p.id}'", key=f"del_{p.id}"):
                    db.delete_preset(p.id)
                    st.rerun()

    st.divider()
    st.subheader("Create Custom Selection Preset from Criteria")
    with st.form("custom_preset_form"):
        preset_name = st.text_input("Preset Name", placeholder="e.g. Niche Compliance SaaS")
        preset_desc = st.text_area("Description", placeholder="What kind of ideas should this select?")
        target_builder = st.text_input("Target Builder", placeholder="e.g. 2-person B2B team")
        col_t1, col_t2 = st.columns(2)
        with col_t1:
            min_selected = st.slider("Minimum Score for SELECTED", 50.0, 95.0, 72.0, 1.0)
        with col_t2:
            min_validate = st.slider("Minimum Score for VALIDATE FIRST", 30.0, 85.0, 56.0, 1.0)

        weights: dict[str, float] = {}
        floors: dict[str, float] = {}
        for c in list_criteria():
            wc1, wc2 = st.columns([2, 1])
            with wc1:
                weights[c.id] = st.slider(
                    f"Weight: {c.name}",
                    min_value=0.0,
                    max_value=0.40,
                    value=float(c.default_weight),
                    step=0.02,
                    key=f"w_{c.id}",
                )
            with wc2:
                floor_val = st.number_input(
                    f"Min Floor (0=none)",
                    min_value=0.0,
                    max_value=9.5,
                    value=0.0,
                    step=0.5,
                    key=f"f_{c.id}",
                )
                if floor_val > 0:
                    floors[c.id] = float(floor_val)

        save_btn = st.form_submit_button("Save Selection Preset", type="primary")

    if save_btn:
        slug = re.sub(r"[^a-z0-9]+", "_", preset_name.lower()).strip("_")
        if not slug:
            st.error("Provide a valid preset name.")
        elif sum(weights.values()) <= 0:
            st.error("At least one criterion must have a positive weight.")
        else:
            new_preset = SelectionPreset(
                id=slug,
                name=preset_name.strip(),
                description=preset_desc.strip(),
                target_builder=target_builder.strip(),
                weights=weights,
                min_criterion_scores=floors,
                min_selected_score=min_selected,
                min_validate_score=min_validate,
                is_builtin=False,
            )
            try:
                db.save_preset(new_preset)
                st.success(f"Saved custom selection preset `{slug}`!")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


if __name__ == "__main__":
    main()
