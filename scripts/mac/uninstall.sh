#!/bin/bash
for j in nightly backfill server tunnel runner; do
  launchctl bootout "gui/$(id -u)/com.openmind.$j" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/com.openmind.$j.plist"
done
echo "Stopped. Keychain items (openmind-*) and ~/.config/openmind/env were left in place."
