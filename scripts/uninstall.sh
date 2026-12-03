#!/usr/bin/env bash
set -euo pipefail
systemctl --user disable --now sdcx-keypad.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/sdcx-keypad.service" "$HOME/.local/bin/sdcx-keypad"
systemctl --user daemon-reload
kpackagetool6 --type Plasma/Applet --remove org.kde.plasma.sdcxkeypad || true
echo "Removed. Saved lighting is kept in ~/.config/sdcx-keypad/ (delete it to start fresh)."
