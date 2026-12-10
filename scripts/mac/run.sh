#!/bin/bash
# Called by launchd every 5 minutes. Pulls the latest code, loads secrets from the macOS
# Keychain (never from the repo), and runs one `openmind mac-run` poll.
set -u
REPO="${OPENMIND_REPO:-$HOME/Documents/GitHub/OpenMind}"
CONF="$HOME/.config/openmind/env"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

kc() { security find-generic-password -a "$USER" -s "openmind-$1" -w 2>/dev/null; }

# Non-secret settings (account/database ids, provider, model) live in $CONF.
[ -f "$CONF" ] && set -a && . "$CONF" && set +a
export OPENMIND_D1_API_TOKEN="$(kc d1-token)"
v="$(kc reddit-client-secret)"; [ -n "$v" ] && export OPENMIND_REDDIT_CLIENT_SECRET="$v"
v="$(kc claude-oauth-token)"; [ -n "$v" ] && export CLAUDE_CODE_OAUTH_TOKEN="$v"

cd "$REPO" || exit 1
git pull --ff-only --quiet origin main 2>/dev/null || true
exec uv run openmind mac-run "$@"
