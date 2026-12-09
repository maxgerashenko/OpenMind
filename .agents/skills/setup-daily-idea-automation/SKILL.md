---
name: setup-daily-idea-automation
description: >-
  Set up a recurring daily Antigravity scheduled automation in the user's own ~/.gemini/config/sidecars/ folder to run OpenMind's idea discovery and Business Ideas Report artifact workflow automatically. Use when the user or a collaborator asks to schedule or automate daily OpenMind idea crawling and report generation in Antigravity.
---

# Setup Daily OpenMind Idea Automation

Use this skill to configure a personal daily scheduled automation (`"builtin": "schedule"`) in **your own** Antigravity instance (`~/.gemini/config/sidecars/`) for the OpenMind repository you currently have open. Because each teammate keeps their own `~/.gemini/config/` locally, this skill lets every collaborator create an identical daily loop pointing at their own local clone.

> Follow the built-in `automation` skill safety rules: never enable the automation in `user_config.json` directly, never use wildcard permission grants (`command(*)`, `read_file(*)`), and always detect the current user's workspace path and IANA timezone dynamically.

## Step 1: Confirm Preferences (Interactive)

Collect any missing settings from the user (skip items they already specified):

1. **Schedule time & timezone**:
   - Default suggestion: **Daily at 1:00 AM** (`0 1 * * *`) or **9:00 AM** (`0 9 * * *`).
   - Detect the host's IANA timezone via `readlink /etc/localtime` (on macOS, strip `/var/db/timezone/zoneinfo/`) or `timedatectl` (on Linux). If unknown, ask the user.
2. **Queries & sources to loop**:
   - Which topics/niches should each run crawl (e.g., `"invoice automation"`, `"client onboarding manual"`, `"small business compliance"`)?
   - Sources: default to `hackernews web` (plus optional `--rss-urls`).
3. **Selection preset**:
   - Default to `bootstrapped_micro_saas` (or `b2b_high_ticket`, `quick_cashflow`, `venture_scale`, `balanced_default`, or any custom preset saved in `data/openmind.db`).
4. **Conversation continuity**:
   - Ask whether each daily run should start a **fresh conversation** or use `--reuse-conversation` so the agent remembers yesterday's runs and highlights only **newly surfaced** `SELECTED` ideas.

## Step 2: Resolve Local Paths & Author `sidecar.json`

1. Determine the user's current OpenMind repository root (`WORKSPACE_ROOT`, e.g. from `git rev-parse --show-toplevel`) and config directory (`~/.gemini/config`).
2. Announce to the user that you are creating the **`OpenMind Daily Ideas Report`** automation.
3. Write `~/.gemini/config/sidecars/openmind-daily-ideas/sidecar.json` with snake_case keys:

```json
{
  "builtin": "schedule",
  "args": [
    "CRON_TZ=<IANA_TIMEZONE> <MINUTE> <HOUR> * * *",
    "--reuse-conversation",
    "agentapi",
    "new-conversation",
    "--",
    "In workspace <WORKSPACE_ROOT>, read .agents/skills/business-idea-report/SKILL.md and run build_report_context.py for queries [<QUERIES>] using sources [<SOURCES>] and preset <PRESET_ID>. Save crawled data to data/openmind.db, generate a Business Ideas Validation Report artifact highlighting new SELECTED ideas compared to previous runs, and summarize the top findings."
  ],
  "restart_policy": "always",
  "display_name": "OpenMind Daily Ideas Report",
  "description": "Daily OpenMind crawl, criteria scoring, preset selection, and validation report artifact.",
  "agent_permissions": {
    "workspace_uris": [
      "file://<WORKSPACE_ROOT>"
    ],
    "access_grants": [
      "command(uv run python)",
      "command(uv run openmind)"
    ]
  }
}
```

- Omit `"--reuse-conversation"` from `args` if the user preferred a fresh conversation every day.
- Replace `<IANA_TIMEZONE>`, `<MINUTE>`, `<HOUR>`, `<WORKSPACE_ROOT>`, `<QUERIES>`, `<SOURCES>`, and `<PRESET_ID>` with the concrete resolved values.

## Step 3: Instruct User to Enable & Offer a Test Run

1. Tell the user that **`OpenMind Daily Ideas Report`** (`openmind-daily-ideas`) has been created and instruct them to enable it in the Automations dashboard: `[Open Automations Dashboard](sidecar://dashboard)`.
2. Offer to execute a single test run right now (using `ask_question`) so any required command/network permissions are verified and added to `agent_permissions` before the first unattended run.
3. If the user accepts the test run:
   - Run the exact `build_report_context.py` crawl command once and generate the report artifact.
   - Update `sidecar.json` `agent_permissions` with the exact verified grants needed (`workspace_uris`, `command(...)`, `read_url(...)` if needed) and remind them to enable **`OpenMind Daily Ideas Report`** in `[Open Automations Dashboard](sidecar://dashboard)`.
