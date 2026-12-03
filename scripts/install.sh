#!/usr/bin/env bash
# Install or upgrade the widget, the background service and the `sdcx-keypad` command.
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
id=org.kde.plasma.sdcxkeypad
for tool in kpackagetool6 python3 systemctl kstart; do
    command -v "$tool" >/dev/null || { echo "$tool is required." >&2; exit 1; }
done
if kpackagetool6 --type Plasma/Applet --show "$id" >/dev/null 2>&1; then
    kpackagetool6 --type Plasma/Applet --upgrade "$project_dir/package"
else
    kpackagetool6 --type Plasma/Applet --install "$project_dir/package"
fi
code="$HOME/.local/share/plasma/plasmoids/$id/contents/code/sdcx_keypad.py"
chmod +x "$code"
mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user" "$HOME/.local/share/applications"
ln -sfn "$code" "$HOME/.local/bin/sdcx-keypad"
editor="$(dirname -- "$code")/sdcx_keypad_editor.py"
chmod +x "$editor"
ln -sfn "$editor" "$HOME/.local/bin/sdcx-keypad-editor"
python3 - "$project_dir" <<'PYTHON'
from pathlib import Path
import sys
source = Path(sys.argv[1]) / "package/contents/code/sdcx-keypad-editor.desktop"
target = Path.home() / ".local/share/applications/org.kde.sdcx-keypad-editor.desktop"
# Desktop Exec quoting is not shell quoting. Quote the absolute path for desktops
# whose session PATH does not include ~/.local/bin.
executable = str(Path.home() / ".local/bin/sdcx-keypad-editor")
executable = executable.replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%')
target.write_text(source.read_text().replace("Exec=sdcx-keypad-editor", 'Exec="' + executable + '"'))
# A standard D-Bus service lets KDE activate or start the application directly.
bus_dir = Path.home() / ".local/share/dbus-1/services"
bus_dir.mkdir(parents=True, exist_ok=True)
bus_dir.joinpath("org.kde.sdcx-keypad-editor.service").write_text(
    '[D-BUS Service]\nName=org.kde.sdcx-keypad-editor\nExec="' + executable + '"\n')
PYTHON
if command -v kbuildsycoca6 >/dev/null; then
    kbuildsycoca6 --noincremental >/dev/null 2>&1
fi
if ! python3 -c 'import PySide6' >/dev/null 2>&1; then
    echo "Install PySide6 and Kirigami to use the native key editor (the service does not need them)." >&2
fi
install -m 0644 "$project_dir/systemd/sdcx-keypad.service" "$HOME/.config/systemd/user/sdcx-keypad.service"
systemctl --user daemon-reload
systemctl --user enable sdcx-keypad.service >/dev/null
systemctl --user restart sdcx-keypad.service
echo "Installed. Service: $(systemctl --user is-active sdcx-keypad.service). Command: sdcx-keypad"
echo "Right-click your panel → Add Widgets → Keypad Profiles."
echo "If upgrading an existing widget, log out and back in (or restart plasmashell) to reload its QML."
