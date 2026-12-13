#!/bin/bash
# One-time setup on the Mac. Asks for secrets in macOS dialogs (hidden input), stores them in the
# login Keychain, and installs the launchd job. Safe to run again.
set -eu
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
CONF="$HOME/.config/openmind/env"
mkdir -p "$HOME/.config/openmind" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

ask() { # ask <prompt> -> hidden answer on stdout (empty if cancelled/blank)
  osascript -e "text returned of (display dialog \"$1\" default answer \"\" with hidden answer buttons {\"Skip\",\"Save\"} default button \"Save\")" 2>/dev/null || true
}
save() { # save <service> <value>
  # An empty answer (Skip) is fine: return 0 so `set -e` does not abort the installer.
  if [ -n "$2" ]; then security add-generic-password -U -a "$USER" -s "openmind-$1" -w "$2"; fi
  return 0
}
case "$REPO" in
  "$HOME/Documents"/*|"$HOME/Desktop"/*|"$HOME/Downloads"/*)
    echo "Warning: macOS blocks background jobs from reading $REPO. Clone the repo outside Documents, Desktop and Downloads (for example ~/openmind) and run install.sh from there." >&2 ;;
esac

if ! security find-generic-password -a "$USER" -s openmind-runner-key >/dev/null 2>&1; then
  save runner-key "$(ask 'OpenMind: runner key for the Worker API. It is stored in your Keychain only.')"
fi
if ! security find-generic-password -a "$USER" -s openmind-trigger-key >/dev/null 2>&1; then
  save trigger-key "$(ask 'OpenMind: trigger key the Worker uses to start a crawl on this Mac.')"
fi
if ! security find-generic-password -a "$USER" -s openmind-tunnel-token >/dev/null 2>&1; then
  save tunnel-token "$(ask 'OpenMind: Cloudflare Tunnel token for openmind-mac.')"
fi
if ! security find-generic-password -a "$USER" -s openmind-reddit-client-secret >/dev/null 2>&1; then
  save reddit-client-secret "$(ask 'OpenMind (optional): Reddit app client secret. Skip to leave Reddit off.')"
fi
if ! security find-generic-password -a "$USER" -s openmind-trustmrr-api-key >/dev/null 2>&1; then
  save trustmrr-api-key "$(ask 'OpenMind (optional): TrustMRR API key (starts with tmrr_). Skip to leave TrustMRR off.')"
fi
if ! security find-generic-password -a "$USER" -s openmind-claude-oauth-token >/dev/null 2>&1; then
  save claude-oauth-token "$(ask 'OpenMind (optional): Claude Code token from `claude setup-token`. Skip to use your normal Claude login.')"
fi

if [ ! -f "$CONF" ]; then
  cat > "$CONF" <<CONFEOF
# Non-secret settings. Secrets are in the macOS Keychain (items named openmind-*).
# The Mac talks to the Worker API only: no Cloudflare token, no direct database access.
OPENMIND_RUNNER_URL=https://openmind-api.m-gerashchenko.workers.dev
# claude_code = Claude Code on your subscription; ollama = local model; heuristic = no LLM.
OPENMIND_LLM_PROVIDER=claude_code
OPENMIND_REDDIT_CLIENT_ID=
OPENMIND_REDDIT_USERNAME=
CONFEOF
  chmod 600 "$CONF"
  echo "Wrote $CONF."
fi

# 1:00 AM New York expressed in this Mac's own clock (launchd only knows local time).
read HOUR MINUTE < <(python3 -c "
from datetime import datetime
from zoneinfo import ZoneInfo
t = datetime.now(ZoneInfo('America/New_York')).replace(hour=1, minute=0, second=0, microsecond=0).astimezone()
print(t.hour, t.minute)")

install_job() { # install_job <name>
  local plist="$HOME/Library/LaunchAgents/com.openmind.$1.plist"
  sed -e "s|__REPO__|$REPO|g" -e "s|__HOME__|$HOME|g" -e "s|__HOUR__|$HOUR|g" -e "s|__MINUTE__|$MINUTE|g" \
    "$REPO/scripts/mac/com.openmind.$1.plist.template" > "$plist"
  launchctl bootout "gui/$(id -u)/com.openmind.$1" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$plist"
}
# Old versions of this job polled every 5 minutes; remove it.
launchctl bootout "gui/$(id -u)/com.openmind.runner" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.openmind.runner.plist"

install_job nightly
install_job backfill
install_job server
if command -v cloudflared >/dev/null 2>&1 && security find-generic-password -a "$USER" -s openmind-tunnel-token >/dev/null 2>&1; then
  install_job tunnel
else
  echo "Tunnel not started: install cloudflared (brew install cloudflared) and store the tunnel token, then run this again."
fi
echo "Installed. Nightly 1:00 AM New York = $HOUR:$(printf %02d "$MINUTE") on this Mac. Logs: ~/Library/Logs/openmind-*.log"
