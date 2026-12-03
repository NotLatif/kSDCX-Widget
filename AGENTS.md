# Notes for coding agents

## When you're done with a change

1. Run the tests: `python3 -m unittest discover -s tests`
2. Install it, without asking first:

   ```bash
   bash scripts/install.sh
   ```

   This installs or upgrades the widget, the editor and the `sdcx-keypad` command,
   and restarts the `sdcx-keypad` user service. It needs no `sudo`. Don't add
   `--install-udev` unless the user asks: that flag uses `sudo` to change USB
   permissions.
3. Tell the user that the widget's QML only reloads after restarting plasmashell
   (or logging out and in), and that an open Keypad Editor window must be closed
   and reopened. Don't restart plasmashell yourself.

## Safety

- Never send firmware-update, bootloader or factory-reset commands to a device,
  and never flash firmware.
- Only the HCY-K012 (`0816:2473`) is tested on hardware. Tests use an in-memory
  pad and never open hidraw; keep it that way.
- Don't publish or commit the vendor web configurator (`sdcx-offline`).
