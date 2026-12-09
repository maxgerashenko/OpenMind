---
name: business-idea-report
description: >-
  Crawl pain points (or use saved OpenMind runs), evaluate ideas across all analytical criteria and selection presets, and generate a standardized Business Ideas Validation Report as an Antigravity artifact. Use when the user asks to generate a business ideas report, validation artifact, or run a discovery-to-artifact workflow in OpenMind.
---

# Business Idea Report (Artifact Generator)

Use this skill to produce a consistent, evidence-backed **Business Ideas Validation Report** artifact from OpenMind's crawler and SQLite store (`data/openmind.db`), so any collaborator in this repository gets the exact same format and scoring breakdown.

## Prerequisites

1. Ensure dependencies are installed in the repository root:
   ```bash
   uv sync --extra dev
   ```
2. Optional: configure `OPENMIND_LLM_PROVIDER` (`gemini`, `openai`, or `ollama`) and API key in `.env` (never commit `.env`). Without an API key, OpenMind uses its offline `heuristic` engine.

## Procedure

### Step 1: Gather Crawled Data & Multi-Preset Scores

Decide whether the user wants to **crawl fresh queries** or **report on already-saved runs** in `data/openmind.db`:

- **Fresh crawl + report context** (default sources `hackernews` and `web`, since Reddit public `.json` endpoints often return `403 Blocked`; add `--rss-urls` if the user provides feeds):
  ```bash
  uv run python .agents/skills/business-idea-report/scripts/build_report_context.py \
    --queries "invoice automation" "client onboarding manual" \
    --sources hackernews web \
    --preset bootstrapped_micro_saas \
    --limit 12 \
    --max-ideas 5
  ```
- **Use recent saved runs without crawling**:
  ```bash
  uv run python .agents/skills/business-idea-report/scripts/build_report_context.py \
    --recent-runs 3
  ```

> Note: If network access is restricted in the sandbox when crawling live sources, retry the crawl command with network permission enabled (`BypassSandbox: true` on the same command) and record the exact signal counts returned.

### Step 2: Write the Artifact

Using the JSON output from `build_report_context.py`, write an Antigravity artifact (e.g. `business_ideas_report.md` in the conversation's artifact directory) with the following standardized sections:

1. **Executive Summary & Run Coverage**
   - State total crawled signals, saved runs (`run_id`, `query`, `sources`, `llm_provider`), and any source failures transparently.
   - Include a table of runs and a `mermaid` `flowchart LR` summarizing signals → pain points → scored ideas → preset verdicts.
2. **Multi-Preset Selection Matrix**
   - Compare every idea across the active presets (`bootstrapped_micro_saas`, `b2b_high_ticket`, `quick_cashflow`, `venture_scale`, `balanced_default`, plus any custom presets in `presets`).
   - Show `weighted_score` (0–100), `verdict` (`selected`, `validate_first`, `rejected`), and any `failed_thresholds` (preset floor rules that were missed).
3. **Top Business Idea Opportunities (Evidence-Backed)**
   - Highlight the top 3–5 concrete opportunities grounded in `top_signals` (cite exact thread titles, engagement counts, and source URLs).
   - For each opportunity include: Preset Scores, Ground Evidence, Target ICP, Sharp Wedge, Monetization, and Key Criterion Scores.
4. **48-Hour Validation Experiments & Kill Criteria**
   - List concrete discovery questions, smoke tests / concierge pilots, and explicit kill criteria from the saved ideas.
5. **Next Improvements / Open Decisions**
   - Mention if `heuristic` mode was used and suggest enabling an LLM key in `.env` or adding niche RSS feeds if deeper synthesis is needed.

### Step 3: Reply to the User

- Link directly to the generated artifact file.
- Do not re-summarize the entire artifact in chat; highlight only the top `SELECTED` opportunity and any open decisions.
