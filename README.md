# Keypad Profiles for KDE Plasma 6

A panel widget and background service for the SDCX / Koolertron HCY-K012 macro pad
(USB `0816:2473`, 12 keys + 2 dials). It adds what the pad's firmware can't do:

- **Profile number** in the panel. Scroll over it or middle-click to change profile.
  The ring takes the profile's lighting colour.
- **Rotate 90°** turns the key colour grid clockwise in 90° steps to match how the pad sits on your desk.
- **Lighting per profile:** effect, brightness, speed, effect colour, and all 12
  **key colours** are saved per profile and applied when that profile becomes active,
  whether you switch from the widget or with the keypad's own profile key.
- **Profile cycle limit:** untick profiles to take them out of the cycle. If the
  keypad's profile key lands on an unticked profile, the service skips past it
  within about 0.3 s. Next/Previous and scrolling skip them too.
- **Web configurator:** start and stop the local vendor configurator
  (`sdcx-offline/`, link in this folder) and open it in Chrome. While it runs, the
  service releases the keypad so only the browser talks to it.

Python 3 standard library only. The firmware is not modified. The service uses the
same configuration commands as the vendor configurator (read config, lighting and
key colours; set lighting, key colours and active profile), never update or reset
commands.

## Install

Requires Plasma 6, `kpackagetool6`, Python 3, and the udev rule that gives your
user access to the keypad (`sdcx-offline/linux-webhid-access.sh install`).

```bash
bash scripts/install.sh
```

This installs the widget, a `systemd --user` service (`sdcx-keypad.service`, started
with your graphical session) and the `sdcx-keypad` command (`~/.local/bin`). Then
right-click the panel → **Add Widgets** → **Keypad Profiles**. After an upgrade,
restart plasmashell or log out and in to reload the QML. `scripts/uninstall.sh`
removes everything except your saved lighting.

## Use

1. Switch the keypad to a profile, then set its lighting in the widget, or click
   **Save keypad's lighting** to store what the pad currently shows. Repeat for each
   profile. **Copy to all profiles** is a quick starting point.
2. Untick the profiles you don't want in the cycle.
3. For key mappings and macros, click **Start and open in Chrome**, use the
   configurator, then click **Stop**. Lighting you changed there is saved to the
   active profile, if "Save lighting changed on the keypad or in the web configurator" is on.

The `sdcx-keypad` command does everything the widget does. Useful for KDE custom
shortcuts (System Settings → Shortcuts → Add Command):

```bash
sdcx-keypad next            # or: prev, profile 3
sdcx-keypad allow 1,2,3     # or: allow all
sdcx-keypad light --mode 1 --brightness 3 --color '#00aaff'
sdcx-keypad keys --all '#ff8800'          # or: --key 5 --color '#00ff00'
sdcx-keypad capture         # save the pad's current lighting to the active profile
sdcx-keypad web start --chrome            # web stop
sdcx-keypad --json          # status as JSON
```

### Instant switching from a keypad key

Set the shortcuts in the widget's **Configure → Profile Shortcuts** page (or with
`sdcx-keypad shortcut next 'Ctrl+Alt+Shift+F12'`). `scripts/shortcuts.sh` registers the defaults: **Ctrl+Alt+Shift+F12 → next profile** and
**Ctrl+Alt+Shift+F11 → previous profile** (`scripts/shortcuts.sh remove` undoes it). In the
web configurator, map a key (e.g. K4, currently ProfileSwitch on profile 1) to
Ctrl+Alt+Shift+F12 in **every profile you use**. Key mappings are stored per profile,
so a profile without it has no way to switch. Pressing it then switches the profile
and applies its lighting in about 70 ms, skipping unticked profiles. There's no
polling delay and no out-of-range profile flashing by.

Settings (port, configurator folder, Chrome command, refresh rate) are in the
widget's **Configure** dialog. The default port is **8767**. Chrome stores WebHID
permission per origin, so it asks for the pad once for each new port.

## Limits

- **Close the vendor configurator tab when you're done with it.** Chrome keeps the
  keypad open as long as the page is loaded, even after the web server stops, and
  its traffic and writes can overwrite profile lighting. The widget shows a warning
  naming the program while this is happening. Lighting is re-checked 0.5 s after
  each switch, and the service doesn't save "keypad changes" while another
  program is active.
- Everything depends on the service running in your session. On another computer,
  or before you log in, the pad behaves as stock: one shared lighting setup, and
  the profile key cycles through all profiles.
- A profile outside the allowed set is active for one poll interval (about 0.3 s)
  before being skipped. A key pressed in that moment uses that profile's mapping.
- Each profile change that needs different lighting writes one lighting packet and
  one key-colour packet to the pad. It's unknown whether the pad stores these in
  flash each time. That's harmless at normal use, but avoid scripts that switch
  profiles constantly.
- After every profile switch the firmware blinks key 1 once per profile number
  (about 1 s for profile 1, 3.6 s for profile 6) and then leaves it dark. This
  can't be turned off. The service re-sends the lighting once the blinking should
  be over (0.6 s + 0.55 s per blink, then once more 1 s later). If key 1 still
  ends up dark, lengthen the timing with
  `sdcx-keypad option indicatorPerBlink 0.65` (or `indicatorBase`).
- Lighting values are the vendor's: brightness and speed 0–4. Effects are Off,
  Static, Breath, Trigger (keys light when pressed), Spectrum and User light (key
  colours).

## Files

- `package/contents/code/sdcx_keypad.py`: service and command-line client in one file.
  State: `~/.config/sdcx-keypad/config.json`. Socket: `$XDG_RUNTIME_DIR/sdcx-keypad.sock`.
- `package/contents/ui/`: widget QML. `systemd/`: service unit. `scripts/`: install,
  uninstall and `.plasmoid` packaging.
- `sdcx-offline`: link to the web configurator project
  (`/home/latif/Development/Websites/SDCX_OFFLINE/sdcx-offline`), which links back here.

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
