# Plan: native key editor (replaces the web configurator)

Status: phases 1–4 implemented (2026-12-03); phase 0 hardware verification
pending, phase 5 deferred.

Implementation notes:

- The editor now also has a lighting mode for the selected profile/app, including
  effects, sliders and per-key colours. Apps and Default keep independent records.
- Optional Default is the last fallback after app matching and shares the app slot,
  avoiding firmware profile changes between app/default contexts. The widget shows
  only the active app and opens the editor for app management and lighting.

- Vendor module `6883.980bec0cf2899b76.js` (`0816_2473.json`) confirms keys 0–11
  and dial targets 18/16/17 and 21/19/20 (turn/press/turn). Slots 12–15 and 22
  are reserved and preserved. The key table encodes ProfileSwitch as `1F 13 00 00`.
- `key_set` uses command `10` on layer 0 with read-before-write and readback.
  A separate `key` counter records single-key writes. Unknown and macro bindings
  remain intact through copies/backups; editing them requires choosing a supported
  replacement type.
- The editor reuses `AppRow.qml`, uses a socket worker thread, and gets window
  detection from the Plasma widget. Its rotation starts from the widget's setting.
- Backups contain cached profile keymaps, original slot keymaps and app rules.
  Import applies profiles and merges apps by id; it validates before writing but
  cannot roll back verified device writes if interrupted. An occupied app-slot
  profile must be restored before its own keymap can be edited/imported.
- The website controls, settings, server lifecycle and CLI were removed. The
  vendor archive is unchanged. Macros remain optional future work.
- Automated protocol/service checks use a fake pad. The populated QML window was
  loaded and rendered offscreen. No physical pad writes were performed during
  implementation; the phase-0 checks below are still required.

## Goal

A small desktop window, opened from the widget, that edits what each key and dial
does, for each profile and each app rule, and manages the app slot. After it
works, the widget drops the web configurator (start/stop, Chrome) entirely.

Kept simple on purpose:

- **In:** single keys and shortcuts, media keys, mouse buttons and wheel, system
  keys, disabling a key, the profile-switch key, app rules and the app slot.
- **Later:** macros (phase 5).
- **Never:** firmware update, factory reset, the IAP/bootloader commands.

## What the pad needs (from the vendor bundle)

Found in `sdcx-offline/_next/static/chunks/app/page-*.js`. Each one still has to be
checked on the pad (phase 0).

| Request | Meaning |
|---|---|
| `06 08 3A <off LE> 00 <layer>` | Read the keymap, 56 bytes per chunk. Already used by the service. |
| `06 09 3B …` | Write the whole keymap (92 bytes = 23 slots × 4). Already used by the service. |
| `06 10 07 <4*slot LE> 00 <layer> 00 <type c1 c2 c3>` | **Write one key** (4 bytes). The editor should use this, so an edit writes one key instead of 92 bytes. |
| `06 0C <len> <off LE>` / `06 0D <len> <off LE> <data>` | Read and write the 4096-byte macro area (phase 5). |
| `06 0F …`, `06 5A A0` | Factory reset and bootloader. **Never send these.** |

Each binding is four bytes: `type, code1, code2, code3`. These are the types in the
vendor's key table:

| type | kind | codes |
|---|---|---|
| `0x20` | keyboard | code1 = modifier mask, code2 = HID usage (e.g. Esc 41, F1 58) |
| `0x30` | media / consumer | 16-bit usage, little-endian (Volume+ 233, Mute 226, Play 205) |
| `0x40` | system | 1 power, 2 sleep, 4 wake |
| `0x10` | mouse button | bit mask: 1 left, 2 right, 4 middle, 8 back, 16 forward |
| `0x70` | wheel | code1: 1 up, 255 down |
| `0x60` | macro | code1 = macro number, code2 = 1 |
| `0x1F` | pad functions | lighting controls, profile switch, etc. |
| `0x13` | disabled | – |

**Keymaps belong to the active profile**: byte 5 is a layer, not a profile, and
layer 0 is the active profile. So editing profile N means switching the pad to N,
which the service already does for the app slot.

## Architecture

- **Service (`sdcx_keypad.py`)** owns all pad access, the same as today.
  - New ops: `keymap_get`, `key_set`, `keymap_import` / `keymap_export`.
  - Keymap cache: every time a profile is active, the service reads its keymap
    (92 bytes, read only) and stores it in `config["keymaps"][profile]`. The editor
    can then show any profile without switching the pad.
  - A key edit on a profile:
    1. Switch to that profile.
    2. Read the key back; if it already matches, stop.
    3. Write that one key with `10`.
    4. Read it back to check, and update the cache.
    5. Count it as a new `key` write (shown on the Write Counter page).
  - A key edit on an app changes only the app's stored keymap. The pad is written
    only if that app is loaded in the slot right now, and then only that one key.
- **Editor window**: a standalone PySide6 program with a Kirigami QML interface,
  `sdcx-keypad-editor`.
  - PySide6 and Kirigami are already installed; I checked that the widget's QML
    loads under PySide6 here.
  - Opened from a widget button and from the app menu (`.desktop` file).
  - It talks to the service through the existing socket (JSON), like the CLI.
  - A crash in the editor can't take plasmashell down with it. That's why it's a
    separate program and not a window inside the widget.
  - Cost: it adds PySide6 as a dependency of the editor only. The service stays
    standard-library-only.

## Window layout

```
┌──────────────┬────────────────────────────┬──────────────────────┐
│ Profiles     │   pad picture (12 keys +   │ Key 5                │
│  1 ✓ ●       │   2 dials, rotated like    │ ( ) Shortcut [Ctrl+C]│
│  2 ✓         │   the widget's grid)       │ ( ) Media   [Mute ▾] │
│  …           │   each key shows its label │ ( ) Mouse   [Left ▾] │
│ Apps         │                            │ ( ) System  [Sleep▾] │
│  Zen         │   dials: ◀ turn, press,    │ ( ) Profile switch   │
│  Minecraft   │   turn ▶ as three targets  │ ( ) Nothing          │
│  + Add / Detect                           │ [Apply]  [Revert]    │
│ App slot: 6  ▾                            │                      │
└──────────────┴────────────────────────────┴──────────────────────┘
```

- **Left column**:
  - Profiles: the cycle checkbox and a dot for the active one.
  - Apps: the same rows and editor as the widget's `AppRow.qml`, reused.
  - The app slot picker, the window-aware switch and **Restore slot keymap**.
- **Middle**:
  - A picture of the pad, using the same rotation as the widget.
  - Click a key or dial direction to select it.
  - The labels are short names ("Ctrl+C", "Vol+", "M3").
- **Right**: the binding editor.
  - **Shortcut** has a "press keys" capture field, KDE's `KeySequenceItem` or a
    plain key catcher, converted to a modifier mask plus a HID usage with a
    Qt-key → HID table.
  - Media, mouse and system are short lists.
- **Copy**: whole-keymap copy (profile → app, app → app, profile → profile).
  This replaces "Copy from profile N", which needs the pad switched first.
- **Profile-switch warning**: shown when a profile has neither a profile-switch
  key nor the next-profile shortcut. Saving such a profile would leave no way out
  of it on the pad.
- **Export / import**: all keymaps to one JSON file, for backups.

## Phases

0. **Check on the pad** (read only, except one key on a spare profile, then put back):
   - Which of the 23 slots is which key and dial direction. Read the slot, press
     the key and watch the output, or use the vendor's 12-key layout file.
   - That `10` writes one key on layer 0 of the active profile.
   - That the media/combo encodings match the table above.
   - Which `0x1F` code is ProfileSwitch.
1. **Service**:
   - The keymap cache and the `keymap_get`, `key_set` and export/import ops.
   - CLI: `sdcx-keypad key --profile 2 --slot 5 --shortcut Ctrl+C`, and so on.
   - Counter field for single-key writes.
2. **Editor**: profiles only. Pad picture, binding editor, apply, revert,
   profile-switch warning.
3. **Apps in the editor**: app list, add/detect, per-app keymaps, copy between
   targets, the app slot picker and restore. The widget popup keeps the
   window-aware switch and the app list, and gets an **Edit keys…** button.
4. **Drop the website**: remove the web start/stop section, the port, Chrome and
   folder settings and the `web` CLI command, and rewrite the README. The
   `sdcx-offline` folder stays as an untouched archive and as the record of the
   protocol.
5. **Macros (optional)**:
   - Decode the 4096-byte macro area format first.
   - A simple list editor: key down/up, delay, repeat.
   - It's one area shared by every profile, so it has its own backup.

## Open questions

- Does the pad keep a single-key `10` write in flash at once, the same as `09`?
  The write counter will show how many happen either way.
- Do dial bindings use the same 4-byte format? (They seem to, since they sit in
  the same 23 slots.)
- What should the editor do while the vendor configurator is open in Chrome?
  Refuse, the same as the service's "another program is using the pad" warning.
