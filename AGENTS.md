# OpenMind Shared Agent Rules

These rules apply to all collaborators working in the OpenMind repository.

## Environment & Commands
- Manage Python dependencies and run commands with `uv` (`uv sync --extra dev`, `uv run pytest`, `uv run openmind ...`).
- Never commit `.env`, API keys, or local SQLite databases (`data/*.db`).

## Git Branch & PR Workflow (Per Chat / Thread)
- Never commit directly to `main` during task work.
- For each new chat or thread, pull the latest `main` and create a separate branch (for example `feat/<topic>`, `fix/<topic>`, or `thread/<topic>`).
- Keep all edits, commits, and test checks (`uv run pytest`) isolated to that thread's branch.
- Once verified, push the branch, open a Pull Request to `main`, and merge the PR into `main` (deleting the merged branch afterwards).

## Data, Criteria & Presets Integrity
- Always persist crawled raw signals to the configured store (Cloudflare D1 when `OPENMIND_D1_*` is set, else local SQLite `data/openmind.db`) before running extraction or scoring.
- Evaluate ideas only against the 8 standardized analytical criteria defined in `src/openmind/criteria.py`.
- Apply selection thresholds and weights through `SelectionPreset` (`src/openmind/presets.py`)—never modify built-in presets; create custom presets in SQLite instead.
- Never fabricate crawl engagement numbers, URLs, or LLM results; report failed sources (such as HTTP 403) and heuristic vs. LLM mode transparently.

## Shared Team Workflows (Skills)
- To generate a standardized Business Ideas Validation Report artifact from crawled or saved data, follow `.agents/skills/business-idea-report/SKILL.md`.
- To configure a personal daily scheduled crawl and report automation in Antigravity, follow `.agents/skills/setup-daily-idea-automation/SKILL.md`.
