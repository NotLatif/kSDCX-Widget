# Spec: support every device the vendor configurator supports

Status: implemented (2026-12-03); hardware validation remains HCY-K012 only.

Implementation notes:
- The extractor decodes JavaScript string literals before parsing JSON, so the
  current bundle yields 204 layouts, including `36ae_fea3`.
- `342d_e451` and `342d_e453` contain no indexed keys. Their generated key lists
  are empty; addresses are never inferred from display metadata. Other keys
  without indices are omitted.
- The HCY-K012 retains its verified command-20 colour writer and upright editor
  orientation. Other layouts use the vendor’s chunked command-18 colour writer.
- The issue template is included. The widget and editor notices link to
  https://github.com/NotLatif/kSDCX-Widget/issues/new?template=device.md.
- Generated files are included locally; redistribution terms still need a decision
  before public publication.

## Goal and stance

Make the service, widget and editor work with every device that the SDCX web
configurator has a layout for, not only the HCY-K012 (`0816:2473`). This is
best effort, done so the project is useful to more people once it's shared:

- Only the HCY-K012 has been tested on real hardware. The README, the editor and
  the widget's device info say so plainly.
- Other devices are supported "by layout file": the code follows the vendor's
  layout data and protocol, but nobody has checked them. Users who hit problems
  open a GitHub issue (there's an issue template, see below).
- When a choice is between "works for the tested pad exactly as today" and
  "generic", the tested pad wins: its current behaviour must not change.
- Firmware is still never touched: no bootloader, firmware-update or
  factory-reset commands, for any device.

## What the website does (findings)

From `sdcx-offline/_next/static/chunks/app/page-d9d5d77b708a6b59.js` and its
layout chunks:

- **Detection:** `navigator.hid.requestDevice` with about 205 filters, all
  `usagePage 0xFF00, usage 2`. After a device is picked, its layout is loaded by
  USB ID: `"./" + vid.padStart(4) + "_" + pid.padStart(4) + ".json"`.
- **204 layout files**, by vendor ID: `36ae` 111, `0816` 27, `35ae` 12, `7dfa` 9,
  `05ac` 5, and 1 to 3 each for about 30 others. They include macro pads (3 keys
  + 1 dial up to 16 keys + 4 dials, hubs) and full keyboards (up to 6×21
  matrices). All 203 that parse were extracted for this survey; `36ae_fea3` has a
  bad escape in the vendor bundle and doesn't parse as-is.
- **One protocol for all of them.** The driver class has no per-device branches
  for configuration: same commands (5 config, 7/8 keymap read, 0x10 key write,
  10/11 lighting, 18/19/20 key colours, 251 set profile), same 63-byte reports
  and 56-byte chunks. Only the sizes come from the layout:
  - keymap length = `4 × key_index_max` bytes (the website builds an array of
    `key_index_max` slots and fills in the layout's keys by `index`);
  - key colour offset = `3 × index`.
- **Profiles and layers come from the device**, not the layout: config reply
  (command 5) payload byte 10 = `profileCnt`, 11 = active profile, 12 =
  `layerCnt`, 13 = active layer.
- `mcu_type` (`951`, `9520`, `9800`, or absent) is only used for firmware
  updates. `customkey` (`v1`…`v9`, `HL_KB84`, `W817`, …) only picks which
  key-assignment menu the website shows. `matrix` is display metadata.
- Layout fields that matter here: `light[]` (effect modes: `value`, `lang`
  string id, flags `brightness/speed/direction/color/palette`), `layouts.keys[]`
  (`index`, `x/y/w/h`, `row/col`, default `name`, `type`, `code`),
  `layouts.key_index_max`, `layouts.width/height`, `layouts.device_file`
  (background picture), top-level `name` (often empty).
- **Dials** aren't marked as dials. They appear as triples of keys whose default
  names are `静音` (mute, = press), `音量-` and `音量+`, at consecutive indices
  starting at 16 (16–18, 19–21, 22–24, 25–27). The HCY-K012's verified mapping
  is `[18, 16, 17]` = counterclockwise, press, clockwise.
- **English names** for effect modes are in the website's locale chunks, keyed
  by the layout's `lang` id (e.g. `"2023": "TrigSpreadReverse"`).

## Supported device list

A device is supported if a layout file exists for its `VID:PID`. That is the
whole list: no per-device code. Unknown IDs aren't opened.

The layouts are generated, not hand-written:

- `tools/extract_layouts.py <path-to-sdcx-offline>` reads the vendor bundle,
  pulls out every `vvvv_pppp.json` module and the English locale strings, and
  writes `package/contents/layouts/vvvv_pppp.json` plus
  `package/contents/layouts/index.json`. Run with `python3 -I`; it only reads.
- Each output file is trimmed to what the widget uses and adds derived fields:

  ```json
  {
    "id": "0816_2473",
    "name": "HCY-K012",
    "tested": true,
    "slots": 23,
    "keys":  [{"index": 0, "x": 0.91, "y": 0.57, "w": 0.8, "h": 0.92, "label": "1"}, ...],
    "dials": [{"ccw": 18, "press": 16, "cw": 17}, {"ccw": 21, "press": 19, "cw": 20}],
    "ledSlots": 12,
    "modes": [{"value": 0, "name": "Off", "brightness": false, "speed": false, "color": false}, ...],
    "size": {"width": 10.6, "height": 5},
    "image": "keyboard12n2.png"
  }
  ```

- Derivation rules:
  - `slots` = `max(key_index_max, highest index + 1)`; `0816_2473` keeps 23
    (today's verified read length).
  - `dials` = name triples as above, with the HCY-K012's offsets (base + 2 =
    ccw, base = press, base + 1 = cw). A triple that doesn't match exactly is
    left as three plain keys.
  - `keys` = every layout key not used by a dial.
  - `ledSlots` = highest key index + 1 (12 for the HCY-K012, matching today's
    `RGB_LEN = 36`).
  - `name` = the layout's `name` if set, else a small hand-kept map for the pads
    we can name (`0816_2473` → HCY-K012), else `"SDCX device vvvv:pppp"`.
  - `tested` = true only for `0816_2473`.
  - Failed parses (like `36ae_fea3`) are reported and skipped.
- Device pictures from `device/` are optional and not needed: the editor draws
  keys from coordinates.

## Detection

- On start, and every 2 s while no device is open, scan
  `/sys/class/hidraw/*/device/uevent` for `HID_ID=0003:0000VVVV:0000PPPP` that
  has a layout, and take the interface whose report descriptor starts with usage
  page `06 00 FF` (as today).
- Several supported devices at once: open one. Use the global
  `preferredDevice` if it's present, otherwise the first found. The widget lists
  connected devices and can switch (the service closes one and opens the other).
  Driving several at once is out of scope.
- On disconnect: close, keep settings, go back to scanning. The widget shows
  "No device".
- Device identity = `vvvv_pppp`. Two identical pads share one settings folder
  (known limitation; the config serial at payload bytes 16–37 could separate
  them later).

## Per-device settings

Every device gets its own folder, created on first connect:

```
~/.config/sdcx-keypad/
  settings.json                 global: shortcuts, preferredDevice, pollMs, appsEnabled
  devices/
    0816_2473/
      device.json               name, layout id, firstSeen, lastSeen, profileCnt seen
      config.json               everything per device (below)
      backups/                  editor exports for this device
```

Per device (in `config.json`): `allowed`, `autoApply`, `followPad`, `profiles`
(lighting + key colours), `keymaps`, `apps` (their keymaps and lighting depend on
the slot layout), `appSlot`, `appDebounceMs`, `lastProfile`, `slotBackups`,
`writes`, `writesSince`, `indicatorBase`, `indicatorPerBlink`, `lastCount`.

Global (in `settings.json`): `nextShortcut`, `prevShortcut`, `preferredDevice`,
`pollMs`, `appsEnabled`, schema version.

Migration (schema 1 → 2), once, on first start of the new service:
`~/.config/sdcx-keypad/config.json` is split into `settings.json` and
`devices/0816_2473/config.json`, the old file is renamed to
`config.json.v1-backup`. It isn't deleted.

The editor's export/import carries the device id. Importing a backup made for a
different device is refused with a clear message (slot layouts differ).

## Service changes (`sdcx_keypad.py`)

- Replace the module constants `VENDOR_ID`, `PRODUCT_ID`, `KEYS`, `RGB_LEN`,
  `KEYMAP_LEN`, `MODES`, `DIAL_SLOTS` with a `Device` object built from the layout
  and the config reply: `slots`, `ledSlots`, `dials`, `modes`, `profileCnt`,
  `layerCnt`.
- Keymap read/write length = `4 × slots`; key colour length = `3 × ledSlots`,
  chunked at 56 bytes as the website does.
- Profile count: from config payload byte 10. If it's 0 or out of range (1–16),
  fall back to 6 and log it. `appSlot` defaults to the last profile.
- Read-modify-write for everything (as today): slots the layout doesn't name are
  preserved, never zeroed.
- The firmware's "profile indicator blink" timing is only known for the HCY-K012;
  the same defaults are used for everything and can be changed in that device's
  `config.json`.
- Effect modes come from the layout: setting a mode the layout doesn't list is
  rejected. Flags decide which sliders the UI shows.
- Devices whose layout has no `light` entries get no lighting features (the
  widget hides them).
- `ProfileSwitch` binding (`1F 13 00 00`) is assumed to be the same for all.
- Layers: only layer 0 is used, as today. Devices with `layerCnt > 1` keep their
  other layers untouched.

## Socket / CLI

- `status --json` gains a `device` object: `id`, `name`, `tested`, `slots`,
  `ledSlots`, `dials`, `modes`, `profileCnt`, `layout` (keys with coordinates).
- New `devices [--json]`: connected and known devices (from `devices/` folders).
- New `use <vvvv_pppp>`: switch the active device and save it as
  `preferredDevice`.
- `--key` ranges and `--colors` counts are checked against the active device,
  not 12.

## Widget and editor

- Key grid: draw keys from layout `x/y/w/h`, scaled to fit, instead of the fixed
  3×4 `GridLayout` (`Editor.qml:290-293`). Rotation still works (rotate the
  coordinates). Full keyboards will be cramped; that's acceptable.
- Dials: one control per entry in `dials` (0 to 4), not the fixed two.
- Profile badges/cycle checkboxes: `profileCnt` of them (already dynamic in
  `FullRepresentation.qml`).
- Every hardcoded 12 (`Editor.qml:35`, `Editor.qml:411`,
  `sdcx_keypad_editor.py:295`, …) uses `ledSlots`/`keys` instead.
- Effect list and sliders from `modes`.
- The header shows the device name. For `tested: false` show a small note:
  "Untested device: report problems on GitHub" with a link to the issue
  template.
- Configure page: a device picker (connected devices) and "Open settings
  folder" pointing at that device's folder.

## Install / permissions

- `scripts/install.sh` currently relies on the vendor configurator's udev rule
  for `0816:2473`. Ship `udev/70-sdcx-keypad.rules` generated from
  `index.json`: one `uaccess` line per supported `VID:PID` on `hidraw`. Installing
  it needs `sudo` and is optional; the README explains it.
- `linux-webhid-access.sh` in `sdcx-offline` is unchanged.

## Testing

- Extend `tests/test_keymaps.py`'s fake pad so it's built from a layout file, and
  run the protocol tests for every layout in `index.json` (sizes, chunking,
  dial mapping, read-modify-write preserving unknown slots, migration).
- A test pins the `0816_2473` derived values to today's constants (`slots` 23,
  `ledSlots` 12, dials `[18,16,17]` / `[21,19,20]`, 6 modes) so the tested pad
  can't regress.
- Hardware: only the HCY-K012. Nothing else is claimed.

## README and GitHub

- README "Supported devices": "Tested: HCY-K012 (`0816:2473`). Every other
  device the SDCX web configurator supports should work, untested. See
  `package/contents/layouts/index.json` for the list." No other claims.
- `.github/ISSUE_TEMPLATE/device.md` asks for: device name, `VID:PID`
  (`sdcx-keypad devices --json`), what failed, `journalctl --user -u
  sdcx-keypad` excerpt, and whether the vendor website works with the device.

## Out of scope

- Firmware updates, bootloader, factory reset (never).
- Macros (still deferred for every device).
- Wireless/battery specifics (`workMode`, `linkStatus`, `battery` in the config
  reply): shown if non-zero, otherwise ignored.
- Per-device extras in a few layouts (`lightingConfig` in 8, `lighting` in 5,
  `specialFuncKeyOptions` in 1): ignored for now.
- Driving several devices at the same time.

## Open questions

- **Redistributing vendor layout data.** The layouts come from the vendor's web
  bundle. Either ship the generated files (simplest) or ship only the extractor
  and have users point it at a copy of the configurator. Decide before
  publishing.
- Two layouts (`342d_e451`, `342d_e453`) have no `key_index_max`; the
  `slots` rule covers them, but they're keyboards from another vendor ID and the
  least likely to behave.
- Dial direction (`ccw`/`cw`) for other pads is assumed from the HCY-K012. If
  it's reversed somewhere, that's a one-line fix per layout from an issue.

## Phases

1. Extractor + generated layouts + `index.json`, with the `0816_2473` pin test.
2. Settings split, per-device folders, migration.
3. `Device` object in the service; detection of all IDs; socket/CLI fields.
4. Widget/editor drawn from layout; device picker; untested note.
5. udev rules file, README, issue template.
