#!/bin/bash
launchctl bootout "gui/$(id -u)/com.openmind.runner" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.openmind.runner.plist"
echo "Stopped. Keychain items (openmind-*) and ~/.config/openmind/env were left in place."
