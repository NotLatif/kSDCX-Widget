#!/usr/bin/env bash
# Install or upgrade the widget, the background service and the `sdcx-keypad` command.
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
id=org.kde.plasma.sdcxkeypad
for tool in kpackagetool6 python3 systemctl; do
    command -v "$tool" >/dev/null || { echo "$tool is required." >&2; exit 1; }
done
if kpackagetool6 --type Plasma/Applet --show "$id" >/dev/null 2>&1; then
    kpackagetool6 --type Plasma/Applet --upgrade "$project_dir/package"
else
    kpackagetool6 --type Plasma/Applet --install "$project_dir/package"
fi
code="$HOME/.local/share/plasma/plasmoids/$id/contents/code/sdcx_keypad.py"
chmod +x "$code"
mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user"
ln -sfn "$code" "$HOME/.local/bin/sdcx-keypad"
install -m 0644 "$project_dir/systemd/sdcx-keypad.service" "$HOME/.config/systemd/user/sdcx-keypad.service"
systemctl --user daemon-reload
systemctl --user enable sdcx-keypad.service >/dev/null
systemctl --user restart sdcx-keypad.service
echo "Installed. Service: $(systemctl --user is-active sdcx-keypad.service). Command: sdcx-keypad"
echo "Right-click your panel → Add Widgets → Keypad Profiles."
echo "If upgrading an existing widget, log out and back in (or restart plasmashell) to reload its QML."
