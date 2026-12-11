#!/bin/bash
# Keeps the Cloudflare Tunnel up. The tunnel token comes from the macOS Keychain and goes to
# cloudflared through the environment, never on the command line.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
TUNNEL_TOKEN="$(security find-generic-password -a "$USER" -s openmind-tunnel-token -w 2>/dev/null)"
[ -n "$TUNNEL_TOKEN" ] || { echo "No tunnel token in the Keychain" >&2; exit 1; }
export TUNNEL_TOKEN
exec cloudflared tunnel --no-autoupdate run
