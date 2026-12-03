---
name: Device problem
about: Report a configuration or compatibility problem with an SDCX device
labels: device
---

Only the HCY-K012 (0816:2473) has been tested on real hardware. Other
layouts and dial directions are best effort.

- Device name / model:
- VID:PID (from `sdcx-keypad devices --json`):
- What failed, what you expected, and steps to reproduce:
- Does the vendor web configurator work with this device?
- Service log excerpt (`journalctl --user -u sdcx-keypad`):

Please include the active device's layout ID and firmware from
`sdcx-keypad status --json`. Remove personal window titles or app rules
before sharing output.
