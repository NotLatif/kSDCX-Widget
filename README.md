# Keypad Profiles for KDE Plasma 6

> **Use at your own risk.** This is an unofficial hobby project, not affiliated
> with or endorsed by SDCX, Koolertron or any device maker. It talks to your
> device with the same configuration commands as the vendor's web configurator,
> but **only the HCY-K012 (`0816:2473`) has been tested on real hardware**. Every
> other device is supported only on paper. It comes with no warranty, and the
> authors aren't liable for anything that happens to your device, your settings
> or your computer (see [License](#license)). If something doesn't work, please
> [open an issue](https://github.com/NotLatif/kSDCX-Widget/issues/new?template=device.md).
> I work on this in my spare time, so I may not get to issues quickly, or at all.

A panel widget and background service for devices with a layout in the SDCX web
configurator. It adds profile management, lighting and a native key editor.

## Contents

- [Features](#features)
- [Supported devices](#supported-devices)
- [Install](#install)
  - [Requirements](#requirements)
  - [Install the widget](#install-the-widget)
  - [If the keypad isn't detected](#if-the-keypad-isnt-detected)
  - [Update](#update)
  - [Uninstall](#uninstall)
- [Use](#use)
  - [Apps](#apps)
  - [Command line](#command-line)
  - [Instant switching from a keypad key](#instant-switching-from-a-keypad-key)
  - [Macros](#macros)
  - [Backup and restore](#backup-and-restore)
- [Limits](#limits)
- [Files](#files)
  - [Settings and migration](#settings-and-migration)
  - [Regenerating layouts](#regenerating-layouts)
  - [Protocol notes](#protocol-notes-measured-on-firmware-v106)
  - [Verification](#verification)
- [License](#license)

## Features

- **Profile number** in the panel. Scroll over it or middle-click to change profile.
  The ring takes the profile's lighting colour.
- **Rotate 90°** turns the key colour grid clockwise in 90° steps to match how the pad sits on your desk.
- **Lighting per profile:** effect, brightness, speed, effect colour, and the device’s
  **key colours** are saved per profile and applied when that profile becomes active,
  whether you switch from the widget or with the keypad's own profile key.
- **Profile cycle limit:** untick profiles to take them out of the cycle. If the
  keypad's profile key lands on an unticked profile, the service skips past it
  within about 0.3 s. Next/Previous and scrolling skip them too.
- **Window-aware apps:** add any window (Add current window / Detect…) as an app
  rule with its own keymap and lighting. While it has focus, its keymap is loaded
  into one profile (the **app slot**, default: the last profile) and the panel badge shows the app's
  icon instead of the number. With no match the pad returns to the profile you last
  picked. Rules match the window's app id, optionally a title pattern and a program
  running inside it (e.g. `claude` in a terminal). Unlimited apps.
- **Write counter:** how many keymap, lighting, key-colour and profile writes the
  service has sent to the pad (Configure → **Write Counter**), including single-key
  edits. Writes made by other programs or the pad itself aren't counted.
- **Native key editor:** click **Edit keys…** or open **Keypad Editor** from the app
  menu. Edit keys, shortcuts, media controls, mouse buttons/wheel, system actions
  and profile-switch bindings for profiles and app rules. Copy whole keymaps, give
  app rules your own icons, and back up or restore everything from **File → Export
  All / Import**. Create shared macros, record key sequences, and assign them to
  keys or dial targets. Unknown bindings and actions are preserved.
- **Window-aware in the widget:** a **Window-aware** switch, and profile buttons
  that turn it off when you pick a profile. The app slot's button (window icon)
  turns it back on.

The service uses Python 3's standard library. The separate editor requires
PySide6 and Kirigami; a crash there does not affect plasmashell. The firmware is
not modified. Only configuration commands are used, never bootloader, firmware
update or factory-reset commands.

## Supported devices

**Tested: HCY-K012 (`0816:2473`, 12 keys + 2 dials).** Every other device the
SDCX web configurator supports should work, untested. See
[`package/contents/layouts/index.json`](package/contents/layouts/index.json) for the list.
Only the HCY-K012 has been tested on real hardware. Other layouts and dial
directions are best effort; the widget and editor label them as untested.

The extractor currently produces 204 layouts. `342d_e451` and `342d_e453` have
no key indices in the vendor data, so no key assignments are exposed for them;
we do not guess protocol addresses from display coordinates. Layout entries
without an index are ignored. Devices with no lighting modes have no lighting
controls. Only layer 0 is edited; other layers are untouched.

If multiple supported devices are connected, one is controlled at a time.
Choose it in **Configure → General → Device** or with `sdcx-keypad use vvvv_pppp`.
The selection is saved globally; otherwise the first supported interface found
is used. After disconnecting, the service scans again every two seconds.
Two identical pads share settings (identity is the USB VID:PID).

## Install

### Requirements

- KDE Plasma 6 with a `systemd --user` session (standard on Plasma 6 distributions).
- Python 3. The background service only uses the standard library.
- For the key editor: PySide6 and KDE's Kirigami, KDeclarative and KWindowSystem
  QML modules. Plasma usually brings the KDE modules already.
  - Fedora: `sudo dnf install python3-pyside6 kf6-kirigami kf6-kdeclarative kf6-kwindowsystem`
  - Arch: `sudo pacman -S pyside6`
  - Other distributions: install your distribution's PySide6 package.

### Install the widget

```bash
git clone https://github.com/NotLatif/kSDCX-Widget.git
cd kSDCX-Widget
bash scripts/install.sh
```

Everything goes into your home folder, without `sudo`:

- the **Keypad Profiles** widget,
- the background service (`sdcx-keypad.service`, a `systemd --user` unit that
  starts with your session),
- the `sdcx-keypad` and `sdcx-keypad-editor` commands in `~/.local/bin`,
- **Keypad Editor** in the application menu.

Then right-click your panel → **Add Widgets…**, search for **Keypad Profiles** and
drag it onto the panel.

### If the keypad isn't detected

The service needs read/write access to the pad's vendor hidraw interface. If the
vendor's web configurator already worked in your browser, you may have a rule for
it. If the widget says the keypad isn't connected while it's plugged in, install
the included udev rules (they cover every supported layout):

```bash
bash scripts/install.sh --install-udev
```

This uses `sudo` only to copy `udev/70-sdcx-keypad.rules` to `/etc/udev/rules.d/`
and reload udev. To do it by hand instead:

```bash
sudo install -m 0644 udev/70-sdcx-keypad.rules /etc/udev/rules.d/70-sdcx-keypad.rules
sudo udevadm control --reload-rules
```

Then unplug the keypad and plug it back in.

### Update

```bash
cd kSDCX-Widget
git pull
bash scripts/install.sh
```

The service restarts by itself. Log out and back in (or restart plasmashell) to
reload the widget, and close and reopen the Keypad Editor if it's open.

### Uninstall

```bash
bash scripts/uninstall.sh
bash scripts/shortcuts.sh remove   # only if you set up profile shortcuts
```

This removes the widget, service, commands and editor. Your settings stay in
`~/.config/sdcx-keypad/`; delete that folder to start fresh. If you installed the
udev rules, remove `/etc/udev/rules.d/70-sdcx-keypad.rules` too.

## Use

**Open editor…** uses Plasma’s native task activation to reach the existing
editor across desktops and activities. The application launcher uses standard
D-Bus application activation, forwarding the Wayland activation token or X11
startup information to KDE’s window system API. Both preserve the current target
and unapplied edits.


1. Click **Open editor…**, select a profile and use **Switch to lighting** to set
   its effect and key colours. **Save keypad’s current lighting** copies what the
   pad currently shows to the selected target. **Read and Copy here** copies the
   current mode’s bindings or lighting from another target; the target is read
   before writing and checked afterwards.
2. Untick the profiles you don't want in the cycle.
3. Switch to key bindings. Select a profile, a key or a dial target, choose a binding,
   then **Apply**. **Revert** restores the selected key's saved binding. Selecting
   another key or target discards an unapplied edit. Applying activates that
   profile, including profiles outside your normal cycle.
4. Profiles are cached when active. For an unread profile, use **Activate and read
   profile** in the editor. Selecting a cached profile only views it. The editor
   uses the widget's current rotation; its own Rotate button changes the view for
   that window. Keys follow the vendor layout's coordinates; dial targets come from its recognised
   turn/press/turn groups. Full keyboards may be cramped.
5. The warning below a binding editor indicates that no ProfileSwitch binding or
   configured next-profile shortcut remains. Keep an exit key in each profile if
   you want to switch without the widget.

### Apps

1. Edit a profile's keys in the native editor (or reuse an existing profile).
2. With that profile active, focus the app’s window, open the editor and click
   **Add current window** (or **Detect…**, then click the window). The rule starts with the
   active profile's keymap and lighting.
3. Optional: in the rule's editor, narrow it with **Title contains** (a regular
   expression) or **Running program** (suggestions come from the processes seen in
   that window, so a terminal running `claude` can get its own rule). The first
   matching rule from the top wins.
4. Click **Edit…** beside any app, then **Switch to lighting** to edit its own
   effect and key colours. Inactive apps can be edited without activating them,
   including while the pad is disconnected.

To change an app's keys later, click **Edit…** beside its rule in the editor. An inactive app's edit only updates its stored keymap, even when the pad
is disconnected. If it is loaded in the app slot, an edit writes just that key
and verifies it. **Read and Copy here** copies any cached profile or app's whole
keymap to the selected target. Picking a profile with the pad's key, scrolling or
Next/Previous pauses app rules until another window gets focus. Picking a profile
button in the widget turns window-aware off until you turn it on again (the switch,
or the app slot's button).

To test an app while editing, click the lock icon beside the editor's lighting/key
bindings toggle, or beside the active app in the widget. Its bindings and lighting
stay active regardless of window focus until you deselect the lock in either
place. Both controls show the same lock. Closing the editor or restarting the
service keeps the lock; unlock before switching profiles or deleting that app.

Click an app's icon, or the pencil → **Icon: Choose…**, to pick any theme icon or
an image file with KDE's icon picker. **Reset** goes back to the app's own icon.

The editor contains the rule editor for name, title pattern, process,
enabled state, order and deletion. **Detect…** minimizes the editor and adds the
next different window you focus. Keep the Plasma widget running: it supplies
focused-window information to the service.

Click **Add default** in the editor to create a fallback configuration, initially
copied from the current bindings and lighting. It is selected whenever no enabled
app rule matches, regardless of its position in the list. Edit its keys and
lighting just like another app. Disable or delete it to return to physical-profile
fallback. Default and apps
reuse the same app slot: changing between them does not switch firmware profiles
or trigger the firmware’s profile indicator flashing. Entering the app slot from
a physical profile still triggers that indicator once. Physical profiles remain
accessible in the editor; selecting one manually pauses app rules for that window.

While window-aware is on, the app slot is ticked and part of the cycle: landing
on it (pad key, Next/Previous, scrolling) loads the app that matches the focused
window, or Default. If nothing matches, it is skipped. With an enabled Default you
can untick every other profile, so the pad always stays in the app slot. The app
slot's own keymap is overwritten. The keymap it had before the first app was loaded is backed up;
**Restore slot keymap** in the editor
writes it back. Restore a slot before editing or replacing its own profile keys;
this protects its backup from transient app mappings. Switching between apps writes the keymap
only when it differs, and only after the window kept focus for 0.7 s
(`sdcx-keypad option appDebounceMs`).

### Command line

The `sdcx-keypad` command does everything the widget does. Useful for KDE custom
shortcuts (System Settings → Shortcuts → Add Command):

```bash
sdcx-keypad devices --json  # connected and previously seen devices
sdcx-keypad use 0816_2473   # choose a connected device
sdcx-keypad next            # or: prev, profile 3
sdcx-keypad profile 3 --leave-apps   # and turn window-aware off
sdcx-keypad apps-enter      # window-aware on, load the matching app now
sdcx-keypad export-all backup.tar.gz # everything for the active device
sdcx-keypad import-all backup.tar.gz # replaces it (previous data → temp/)
sdcx-keypad allow 1,2,3     # or: allow all
sdcx-keypad light --mode 1 --brightness 3 --color '#00aaff'
sdcx-keypad keys --all '#ff8800'          # or: --key 5 --color '#00ff00'
sdcx-keypad capture         # save the pad's current lighting to the active profile
sdcx-keypad app set --id ID --process claude   # app add/set/delete/up/down/keymap
sdcx-keypad app set --id ID --icon ~/icons/game.png  # '' = the app's own icon
sdcx-keypad light --app ID --mode 2            # lighting for an app rule
sdcx-keypad reset-writes    # or: slot-restore
sdcx-keypad key --profile 2 --slot 5 --shortcut Ctrl+C
sdcx-keypad key --app ID --slot 17 --media Mute
sdcx-keypad key --profile 2 --slot 4 --profile-switch
sdcx-keypad keymap read --profile 3       # activate and cache
sdcx-keypad keymap get --profile 3        # cached bytes; no profile switch
sdcx-keypad keymap copy --from-profile 3 --app ID
sdcx-keypad keymap export --file backup.json
sdcx-keypad keymap import --file backup.json
sdcx-keypad-editor
sdcx-keypad --json          # status as JSON
```

### Instant switching from a keypad key

Set the shortcuts in the widget's **Configure → Profile Shortcuts** page (or with
`sdcx-keypad shortcut next 'Ctrl+Alt+Shift+F12'`). `scripts/shortcuts.sh` registers the defaults: **Ctrl+Alt+Shift+F12 → next profile** and
**Ctrl+Alt+Shift+F11 → previous profile** (`scripts/shortcuts.sh remove` undoes it). In the
key editor, choose **Macro → Next profile** (or **Previous profile**) for a key, in
**every profile you use**. These two entries come after M15. They aren't pad macros
and don't appear in the Macros page: the key sends the shortcut set in the widget.
If you change that shortcut later, apply those keys again. Key mappings are stored per profile,
so a profile without it has no way to switch. Pressing it then switches the profile
and applies its lighting in about 70 ms, skipping unticked profiles. There's no
polling delay and no out-of-range profile flashing by.

CLI profiles and slots are **1-based**; the socket and backup profile keys are
**0-based**. Limits come from the active device. For the HCY-K012, keys K1–K12 use CLI slots 1–12. Dial 1 uses slots 19/17/18 for
counterclockwise/press/clockwise; dial 2 uses 22/20/21. Slots 13–16 and 23 are
reserved by the vendor layout and are preserved by editing other keys.

Shortcuts accept an unshifted USB HID key name plus modifiers, e.g. `Ctrl+C`,
`Alt+Tab`, `Shift+1`, `RightCtrl+F1`. The editor records shortcuts with the same KDE button as System Settings (no conflict check: a pad key may send a global shortcut on purpose). Combinations that type a shifted symbol, like Shift+7, must be typed in the field below it.
Keyboard layouts determine the character produced by each HID key.

### Macros

Open **Macros** in the editor to read M0–M15, edit names and action delays,
add key taps (including modifiers), mouse buttons or wheel actions, and reorder
or remove rows. **Record** captures key presses, releases and timing while the
recording area has focus; select **Fixed delay** to use a constant wait instead.
Desktop shortcuts may intercept events. **Apply to pad** saves the edits;
**Revert / Read pad** discards them. The capacity indicator includes all stored
actions (1008 maximum). Macros are **shared by every profile**, including apps.
Names live in this device's configuration, not on the pad.

Choose **Macro** in a key or dial binding to select M0–M15 and play N times
(1–255, default once), repeat while held, until any key, or until pressed again.
**Next profile** and **Previous profile**, after M15, switch profiles (see
[Instant switching](#instant-switching-from-a-keypad-key)).
The CLI uses **zero-based macro slots**, unlike its profile and key numbers:

```bash
sdcx-keypad macro list --json
sdcx-keypad macro show 0
sdcx-keypad macro set 0 actions.json
sdcx-keypad macro rename 0 "Copy"
sdcx-keypad macro clear 0
```

The JSON file is an action list, for example a C tap:
`[{"delay":50,"kind":2,"down":true,"code":6},{"delay":0,"kind":2,"down":false,"code":6}]`.
Delay is milliseconds **after** the action (0–65535). Kinds are 2 keyboard
(HID usages, modifiers 224–231), 3 mouse buttons, 4 vertical wheel and 5 horizontal
wheel. Horizontal wheel names follow the vendor: 255 is Scroll Left, 1 Scroll Right.
Unknown kinds/codes read from the pad survive edits. Every changed macro save
backs up the previous raw area in `devices/vvvv_pppp/backups/macros-*.bin`, writes
all 4096 bytes, reads them back and verifies them, and increments the macro write
counter. There is no factory-reset operation. Use at your own risk: macro writes
and the reply format have only been exercised with the in-memory test pad.

### Backup and restore

**File → Export All** saves everything for the active device in one `.tar.gz`
(`manifest.json`, `config.json`, `device.json`): every profile's keymap and
lighting, all apps and Default with their keymaps, lighting and icons, the cycle
and the app slot, plus the shared raw macro area and names. Connected exports
read the current macro area; offline exports carry the last cached area, if any.
Profiles that were never read are read first (the pad switches
to each one and comes back). Write counters stay with the pad and aren't exported.

**File → Import** reads such a file and, after a warning, **replaces** all of that
device's data. Before anything changes, the current data is saved to
`devices/vvvv_pppp/temp/before-import.tar.gz`; every import replaces that copy.
Each profile's keymap and the included macro area are written to the pad and
checked, so the pad must be connected. The pre-import copy includes the current
pad macro area. Older archives without a macro area leave pad macros and their
names alone. Exports carry the device ID; importing one for another device is refused.
The archive is read without extracting anything to disk.

Older JSON keymap backups (**File → Export Keymaps Only**, `keymap export`)
still work: their import validates the whole document first, writes matching
profiles to the pad, and merges app rules by id. Backups carry the device ID; importing one for a different device is refused.
Legacy backups without an ID are accepted only for the HCY-K012. Unknown
bindings and every slot are preserved (23 slots on the HCY-K012). If a
write fails, earlier verified writes remain applied; import is not transactional.
Restore the app slot before importing a backup containing that profile. The
shared macro area is not included in these older JSON keymap backups, so their
macro references need the pad's existing definitions. Use Export All for macros. Profile lighting and per-device options remain in that device’s `config.json`.

## Limits

- Close other programs using the pad before editing. The editor refuses keymap
  writes when another holder is detected. The service doesn't start or manage the
  vendor website.
- Everything depends on the service running in your session. On another computer,
  or before you log in, the pad behaves as stock: one shared lighting setup, and
  the profile key cycles through all profiles.
- A profile outside the allowed set is active for one poll interval (about 0.3 s)
  before being skipped. A key pressed in that moment uses that profile's mapping.
- Each profile change that needs different lighting writes one lighting packet and
  one key-colour packet to the pad. It's unknown whether the pad stores these in
  flash each time. That's harmless at normal use, but avoid scripts that switch
  profiles constantly.
- On the HCY-K012, after every profile switch the firmware blinks key 1 once per profile number
  (about 1 s for profile 1, 3.6 s for profile 6) and then leaves it dark. This
  can't be turned off. The service re-sends the lighting once the blinking should
  be over (0.6 s + 0.55 s per blink). If key 1 still
  ends up dark, lengthen the timing with
  `sdcx-keypad option indicatorPerBlink 0.65` (or `indicatorBase`). Other devices
  use the same timing defaults; these options are saved separately for each device.
- Each single-key edit sends one four-byte binding and reads it back; unchanged
  bindings do not write. Whole-keymap copy/import and app switching use the
  chunked writer. Every app switch that changes keys writes `4 × slots` bytes
  (92 bytes on the HCY-K012). It's
  unknown whether that wears flash; the write counter shows how many happened. To
  keep writes down, give apps that share keys the same keymap (no write between
  them).
- A key pressed in the 0.7 s after focusing a window (plus about 70 ms) still uses
  the previous keymap.
- Brightness and speed use the vendor’s values 0–4. Modes and the available
  controls come from each layout. The HCY-K012 offers Off, Static, Breath, Trigger
  (keys light when pressed), Spectrum and User light (key colours).

## Files

- `package/contents/code/sdcx_keypad.py`: service and command-line client.
- `package/contents/code/sdcx_keypad_editor.py` and `ui/Editor.qml`: native editor.
  Socket: `$XDG_RUNTIME_DIR/sdcx-keypad.sock`. Settings paths are below.
- `package/contents/ui/`: widget QML. `systemd/`: service unit. `scripts/`: install,
  uninstall and `.plasmoid` packaging.
- `package/contents/layouts/`: generated device layouts. `tools/`: the layout
  extractor. `udev/`: optional access rules.

### Settings and migration

```text
~/.config/sdcx-keypad/
  settings.json                       global shortcuts, preferredDevice, pollMs, appsEnabled
  devices/vvvv_pppp/
    device.json                       name, first/last seen, profile count
    config.json                       cycle, lighting, keymaps, apps, slot backups, write counts
    backups/                          default editor export location
    temp/before-import.tar.gz         data replaced by the last import
```

On the first start after upgrading, the old `config.json` is split into global
settings and `devices/0816_2473/config.json`. The original bytes are retained in
`config.json.v1-backup`. **Open settings folder** opens the selected device’s
folder. All paths respect `XDG_CONFIG_HOME`.

### Regenerating layouts

The vendor's web configurator is **not** part of this repository, and you don't
need it to use the widget. To regenerate the layouts you need your own saved copy
of it (the folder containing `_next/static/chunks/`):

```bash
python3 -I tools/extract_layouts.py /path/to/saved-configurator
```

The extractor reads inert JSON modules and English strings from the vendor bundle
without executing JavaScript. It writes the trimmed layouts, device index and
udev rules in this repository; it never changes the source archive or accesses
hardware. Parse failures are reported and skipped. The current JS string decoder
also handles `36ae_fea3`, which the initial survey could not parse.
The generated files keep only what the widget needs: key positions, slot
numbers, dial groups, profile and lighting-mode names. No vendor code, images or
firmware are included.

Device problems: [open an issue](https://github.com/NotLatif/kSDCX-Widget/issues/new?template=device.md)
(template in `.github/ISSUE_TEMPLATE/device.md`). The widget's and editor's
untested-device notice links there.

### Protocol notes (measured on firmware v106)

Vendor interface: the hidraw node whose report descriptor starts `06 00 FF`.
Requests are 64-byte output reports `06 <cmd> ...`; replies are `AA <cmd> <len> ...`.

| cmd | request | reply / meaning |
|---|---|---|
| `05` | `06 05` | bytes 9–10 firmware (LE), 15 profile count, 16 active profile (0-based) |
| `0A` | `06 0A` | bytes 5–15 lighting: type, 0, mode, brightness, speed, direction, mono, colour index, H, S, V |
| `0B` | `06 0B 0B 00 00 <11 bytes>` | set lighting (global, not per profile) |
| `13` | `06 13 3A 00 00` | bytes 8–43: RGB for keys 0–11 |
| `14` | `06 14 24 00 00 00 00 00 <36 bytes>` | set key colours (bulk write verified). Stored at once, but the LEDs only redraw after a `0B` lighting write, so the service always sends one after changing colours |
| `FB` | `06 FB <profile>` | set active profile |
| `08` | `06 08 3A <off LE> 00 <layer>` | reply `AA 07`, bytes 8–63: keymap chunk (offsets 0 and 56; 92 bytes = 23 slots × type, code1–3) |
| `10` | `06 10 07 <4*slot LE> 00 00 00 <type c1 c2 c3>` | single binding on the active profile, layer 0; reply `AA 10`, followed by keymap readback |
| `09` | `06 09 3B 00 00 00 <layer> 00 <56>`, then `06 09 <n+3> 38 00 00 <layer> 00 <n>` | write keymap; reply `AA 09` |

Keymaps belong to the **active** profile. Byte 5 of `08`/`09` is a layer, not a
profile: layer 0 is the active profile's keymap, and layers 1–5 all address one
shared extra layer this pad doesn't use. The service only touches layer 0.

### Verification

```bash
python3 -m unittest discover -s tests -v
```

The tests use in-memory pads for every generated layout and check packet sizes,
56-byte chunking, profile selection, settings migration and isolation, device
detection/switching, cross-device backup rejection,
read-before-write, no-op edits, verification failures, app-slot backups, imports,
and inactive-app edits without a device. They never open hidraw. The editor can
also be loaded headlessly with Qt's `offscreen` platform.

The vendor source confirms the slot mapping, four-byte encodings and `10` packet,
but physical phase-0 verification remains: on a spare profile, back up its map,
change one key, check the key/dial output and readback, then restore it. Flash
persistence of `10` writes is still unknown. See `docs/keymap-editor-plan.md`.

## License

[MIT](LICENSE). In plain words:

- You can use, copy, change, fork and share this project, including in your own
  projects, free or paid. Keep the copyright and license notice in copies.
- It's provided **as is, with no warranty of any kind**. The authors aren't
  liable for any damage or loss, including to your device, its settings or
  firmware, or your computer. You use it at your own risk.
- Only the HCY-K012 has been tested. Support for other devices is best effort.

SDCX, Koolertron and other product names belong to their owners. This project
isn't affiliated with them. It doesn't include the vendor's configurator,
firmware or images.
