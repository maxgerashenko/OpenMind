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
- The 8 standardized analytical criteria in `src/openmind/criteria.py` are the built-in hypotheses. They are read-only: never change, remove or re-score them, and never change a built-in preset/board.
- Extra hypotheses are allowed only as **custom hypotheses** (D1 table `custom_hypotheses`, created in the app or by the seeded migration). They must always be marked Custom, are defined as data in the safe formula model (`worker/src/custom.js`: start + terms over named inputs, no code), and are used only by custom boards. They must never alter the 8 built-in scores or built-in board results.
- Apply selection thresholds and weights through `SelectionPreset` (`src/openmind/presets.py`)—never modify built-in presets; create custom presets in SQLite instead.
- Never fabricate crawl engagement numbers, URLs, or LLM results; report failed sources (such as HTTP 403) and heuristic vs. LLM mode transparently.

## Shared Team Workflows (Skills)
- To generate a standardized Business Ideas Validation Report artifact from crawled or saved data, follow `.agents/skills/business-idea-report/SKILL.md`.
- To configure a personal daily scheduled crawl and report automation in Antigravity, follow `.agents/skills/setup-daily-idea-automation/SKILL.md`.
