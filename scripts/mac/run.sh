#!/bin/bash
# Called by launchd (`run.sh mac-run` at 1:00 AM New York and at login, `run.sh mac-serve` kept alive). Pulls the latest code, loads secrets from the macOS
# Keychain (never from the repo), and runs the given `openmind` command (default mac-run).
set -u
REPO="${OPENMIND_REPO:-$(cd "$(dirname "$0")/../.." && pwd)}"
CONF="$HOME/.config/openmind/env"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

kc() { security find-generic-password -a "$USER" -s "openmind-$1" -w 2>/dev/null; }

# Non-secret settings (Worker URL, provider, model) live in $CONF.
[ -f "$CONF" ] && set -a && . "$CONF" && set +a
export OPENMIND_RUNNER_KEY="$(kc runner-key)"
export OPENMIND_TRIGGER_KEY="$(kc trigger-key)"
v="$(kc reddit-client-secret)"; [ -n "$v" ] && export OPENMIND_REDDIT_CLIENT_SECRET="$v"
v="$(kc trustmrr-api-key)"; [ -n "$v" ] && export OPENMIND_TRUSTMRR_API_KEY="$v"
v="$(kc claude-oauth-token)"; [ -n "$v" ] && export CLAUDE_CODE_OAUTH_TOKEN="$v"

cd "$REPO" || exit 1
git pull --ff-only --quiet origin main 2>/dev/null || true
exec uv run openmind "${1:-mac-run}" "${@:2}"
