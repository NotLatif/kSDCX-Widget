#!/usr/bin/env bash
# Register (or with "remove", unregister) KDE global shortcuts that run
# `sdcx-keypad next` / `sdcx-keypad prev`, like System Settings → Shortcuts → Command.
# Map a keypad key to the same combo in the web configurator (in every profile you use)
# to switch profiles instantly instead of with the keypad's own ProfileSwitch key.
set -euo pipefail
apps="$HOME/.local/share/applications"
bus() { gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method "org.kde.KGlobalAccel.$1" "${@:2}" >/dev/null; }
# Qt key codes: Ctrl|Alt|Shift = 0x0E000000; F11 = 0x0100003A; F12 = 0x0100003B
declare -A keys=([next]=$((0x0E000000 | 0x0100003B)) [prev]=$((0x0E000000 | 0x0100003A)))
declare -A names=([next]="Keypad: next profile" [prev]="Keypad: previous profile")
for d in next prev; do
    file="net.local.sdcx-keypad-$d.desktop"
    id="['$file','_launch','${names[$d]}','${names[$d]}']"
    if [[ ${1:-install} == remove ]]; then
        bus unregister "'$file'" "'_launch'" || true
        rm -f "$apps/$file"
        continue
    fi
    mkdir -p "$apps"
    printf '%s\n' '[Desktop Entry]' "Exec=$HOME/.local/bin/sdcx-keypad $d" "Name=${names[$d]}" \
        'NoDisplay=true' 'StartupNotify=false' 'Type=Application' 'X-KDE-GlobalAccel-CommandShortcut=true' > "$apps/$file"
    bus doRegister "$id"
    bus setForeignShortcut "$id" "[${keys[$d]}]"
done
[[ ${1:-install} == remove ]] && echo "Shortcuts removed." || echo "Ctrl+Alt+Shift+F12 = next profile, Ctrl+Alt+Shift+F11 = previous profile (change them in System Settings → Shortcuts)."
