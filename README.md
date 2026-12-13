# OpenMind

Python AI workflow pipeline to **crawl business pain points**, **save structured research data**, and **evaluate & select business ideas** using standardized **analytical criteria** and **selection presets**.

## Features

- **Multi-Source Idea Crawlers (`openmind.discovery`)**:
  - **Hacker News** (Algolia HN Search API — stories, Ask HN, and pain-point comments)
  - **Reddit** (public JSON search across target subreddits)
  - **Web Search** (DuckDuckGo HTML pain/alternative queries)
  - **RSS / Atom Feeds** (custom niche feeds)
- **Persistent Data Storage (`openmind.storage`)**:
  - Saves runs, deduplicated raw signals, extracted pain points, evaluated business ideas, and custom selection presets in SQLite (`data/openmind.db`).
  - Export runs as Markdown validation briefs, JSON, or CSV.
- **8-Dimension Analytical Criteria (`openmind.criteria`)**:
  - `pain_urgency`, `market_demand`, `willingness_to_pay`, `competition_moat`, `distribution_access`, `build_feasibility`, `time_to_revenue`, `retention_potential` — each with concrete evidence signals and 1–10 scoring anchors.
- **Selection Presets from Criteria (`openmind.presets`)**:
  - Built-in presets (`bootstrapped_micro_saas`, `b2b_high_ticket`, `quick_cashflow`, `venture_scale`, `balanced_default`) with custom weights, minimum criterion floor rules, and `SELECTED` / `VALIDATE_FIRST` / `REJECTED` verdicts (`NOT_ASSESSABLE` when a preset depends on a criterion that has no data yet).
  - Create and save your own custom selection presets via Streamlit UI or FastAPI.
- **LLM + Offline Heuristic Mode (`openmind.llm`)**:
  - Works out of the box in `heuristic` mode with zero API keys, or configure `gemini`, `openai`, or `ollama` in `.env`.

## Quick Start

```bash
uv sync --extra dev
cp .env.example .env

# Run a crawl & validation pipeline from the CLI
uv run openmind crawl "invoice automation" --preset bootstrapped_micro_saas

# Launch the Streamlit dashboard
uv run openmind ui

# Launch the FastAPI server
uv run openmind api
```

## Collaboration

`.gitignore` already excludes `.venv/`, `.env`, `data/`, and `*.db` files so API keys and local databases are never committed.

### Code Collaboration (GitHub)

1. On GitHub, go to **Settings → Collaborators** and invite your friend (or have them fork the repository and open Pull Requests).
2. Commit and push your changes to `main`.
3. Have your friend clone the repo and set up their local environment:
   ```bash
   git clone https://github.com/maxgerashenko/OpenMind.git
   cd OpenMind
   cp .env.example .env
   uv sync --extra dev
   ```
4. Work on separate feature branches and merge via Pull Requests.

### Sharing Idea Data & Presets

- **Local-only by default:** Each collaborator has their own local SQLite database at `data/openmind.db`. You can share results by exporting Markdown validation briefs, JSON, or CSV from the UI or CLI.
- **Cloudflare D1 (shared, persistent):** Set `OPENMIND_D1_ACCOUNT_ID`, `OPENMIND_D1_DATABASE_ID` and `OPENMIND_D1_API_TOKEN` (token needs *D1 Edit*) and every run, raw signal, pain point, idea and custom preset is stored in D1 instead of the local file, so scheduled cloud crawls keep history. If those are unset, or D1 is unreachable at startup, OpenMind falls back to local SQLite at `OPENMIND_DB_PATH`. The schema is created automatically on first use.
- **Shared workspace:** To collaborate on the same live runs, crawled signals, and custom selection presets, host the Streamlit/FastAPI app on a shared server (or over Tailscale) or swap the SQLite backend in `src/openmind/storage/db.py` for a shared Postgres database.

### Collaborating in Antigravity

Antigravity accounts and chat sessions are single-user (you cannot invite another person directly into your Antigravity session or share account entitlements). Instead, collaborate through the repository:

1. **Shared Rules & Workflows via Git:** Commit [AGENTS.md](AGENTS.md) and the `.agents/skills/` folder to Git. Whenever your collaborator pulls the repo and opens the `OpenMind` root folder in Antigravity (App, IDE, CLI, or Remote Agents), Antigravity automatically discovers and applies the exact same project rules and skills.
2. **Real-Time Pair Coding (Optional):** If using Antigravity IDE / VS Code, you can use **Live Share** to edit and debug the same workspace together while each person runs their own Antigravity session.
3. **Personal Automations Stay Local:** Scheduled automations live in each person's own `~/.gemini/config/sidecars/` folder, so each teammate runs the shared `setup-daily-idea-automation` skill once to bind the daily schedule to their own local clone and timezone.

## Antigravity Skills & How to Call Them

This repository ships two project-scoped skills in `.agents/skills/`:

| Skill | Path | Purpose |
| :--- | :--- | :--- |
| `business-idea-report` | `.agents/skills/business-idea-report/SKILL.md` | Crawls pain points (or reads saved runs in `data/openmind.db`), evaluates ideas across all 8 criteria & selection presets, and generates a standardized **Business Ideas Validation Report** artifact. |
| `setup-daily-idea-automation` | `.agents/skills/setup-daily-idea-automation/SKILL.md` | Creates a personal daily scheduled automation (`~/.gemini/config/sidecars/openmind-daily-ideas/sidecar.json`) in your own Antigravity instance to run the crawl + report loop automatically every day. |

### How to Call a Skill Properly in Antigravity

Make sure you open the **repository root** (`OpenMind/`) as your workspace (and pull the latest `main` branch). You can confirm the skills are loaded in the Antigravity sidebar under **Skills & Customizations**.

There are three ways to trigger a skill:

1. **Slash command (`/<skill-name>`) — most explicit**
   Type `/` in the Antigravity chat box and select the skill name:
   ```text
   /business-idea-report crawl "invoice automation" and "client onboarding manual" using hackernews and web, and generate a validation report artifact
   ```
   ```text
   /setup-daily-idea-automation run every day at 1:00 AM for "invoice automation" and "client onboarding manual" using preset bootstrapped_micro_saas
   ```

2. **Name the skill directly in your prompt**
   ```text
   Use the business-idea-report skill on my recent saved runs and generate an updated Business Ideas Validation Report artifact.
   ```
   ```text
   Use the setup-daily-idea-automation skill to set up my daily OpenMind crawl and report automation.
   ```

3. **Natural-language auto-activation**
   Antigravity inspects every skill's YAML `description` on each turn and automatically loads the matching `SKILL.md` when your request matches (for example: *"Generate a business ideas validation report artifact from OpenMind"* or *"Schedule a daily OpenMind idea crawl in Antigravity"*).

### Tips for Reliable Skill Runs

- **Be specific about fresh crawl vs. saved runs:** Say whether you want to crawl new queries (`--queries "..." "..."`) or reuse existing saved runs (`--recent-runs 3`) in `data/openmind.db`.
- **Enable your automation manually after setup:** For security, `setup-daily-idea-automation` creates the schedule config but **does not enable it automatically**—open the **Automations** dashboard in Antigravity and toggle **OpenMind Daily Ideas Report** on (and accept the optional test run so required `uv` / network permissions are recorded).
- **Direct CLI fallback (without Antigravity):** Either collaborator can also run the report context script directly in any terminal:
  ```bash
  uv run python .agents/skills/business-idea-report/scripts/build_report_context.py \
    --queries "invoice automation" "client onboarding manual" \
    --sources hackernews web \
    --preset bootstrapped_micro_saas
  ```


## Static results site (GitHub Pages)

`docs/` is a static site built around the scoring flow as a node canvas (Sources -> Raw signals -> Inputs -> Hypotheses -> Boards), with Board results, Statistics and Hypotheses pages. The approved design it follows is kept in `design/canvas-demo/`; the API it reads is described in `worker/FLOW_API.md`. It publishes **no data files**: after Google sign-in it fetches everything from the Cloudflare Worker (`worker/`), which verifies the Google token and an email allowlist (Worker secrets). Repo history before this change still contains the old CSV/JSON exports.

- `uv run openmind export-csv [--out PATH] [--require-d1]` is a local-only utility that dumps every idea with its score and verdict. Do not commit its output.
- `.github/workflows/daily-crawl.yml` runs daily at 1:00 AM New York time (two UTC crons plus a time-zone gate): crawl and save to D1. Nothing is committed back to `main`.
- `.github/workflows/pages.yml` deploys `docs/` on any push to `main` that changes it.

**Reddit (official API).** Reddit is read through its OAuth API (app-only, read-only; no scraping). Register an app of type `script` at reddit.com/prefs/apps, then add repo secrets `REDDIT_CLIENT_ID` (the string under the app name) and `REDDIT_CLIENT_SECRET`, and optionally the repo variable `REDDIT_USERNAME` (used in the User-Agent Reddit asks for). Until both secrets exist, the Reddit source shows "Reddit is not connected" in its last-run status instead of failing silently.

**TrustMRR (official API).** TrustMRR's terms forbid scraping its pages, so OpenMind reads it only through its API (`GET /api/v1/startups`, internal research use, never re-published): add the repo secret `TRUSTMRR_API_KEY` (key starting `tmrr_`; locally `OPENMIND_TRUSTMRR_API_KEY`, on the Mac the Keychain item `openmind-trustmrr-api-key`). Small volume by design: each night it reads 100 for-sale startups (10 pages, one request every 7-15 s, under the standard key's 10 a minute), rotating by date, and stops on the first 401/403/429. Without a key the source shows "TrustMRR is not connected".

One-time setup: enable Pages (Settings > Pages > Source: GitHub Actions); add secrets `OPENMIND_D1_ACCOUNT_ID`, `OPENMIND_D1_DATABASE_ID`, `OPENMIND_D1_API_TOKEN`; optionally set the repo variable `OPENMIND_LLM_PROVIDER` (plus a Gemini/OpenAI key secret if not using `heuristic`). If `main` is branch-protected, allow GitHub Actions to push to it.

**Nightly crawl on a Mac (no tunnel):** see `scripts/mac/README.md`. A launchd job runs it at 1:00 AM New York and at login, and the site starts it through a Cloudflare Tunnel, and can use Claude Code (`OPENMIND_LLM_PROVIDER=claude_code`) or a local Ollama model.
