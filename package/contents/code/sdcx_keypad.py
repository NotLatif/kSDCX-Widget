#!/usr/bin/env python3
"""SDCX keypad manager, using vendor layouts (HCY-K012 hardware tested).

One file, Python standard library only:

* ``daemon``  - background service (systemd --user). Owns the keypad's vendor
  HID interface, watches the active profile, keeps a lighting record and a
  per-key colour palette for every profile, enforces the allowed-profile cycle,
  and edits profile and app keymaps.
* every other sub-command is a small client that talks to the daemon over a
  Unix socket; ``--json`` output is what the Plasma widget reads.

It only uses the configuration commands of the vendor configurator
(read config/lighting/key colours, set lighting/key colours/active profile).
It never sends bootloader, firmware-update or factory-reset commands.
"""
from __future__ import annotations

import argparse
import colorsys
import glob
import io
import json
import os
from pathlib import Path
import re
import select
import selectors
import signal
import socket
import subprocess
import sys
import tarfile
import time

SCHEMA = 2
LAYOUT_DIR = Path(__file__).resolve().parent.parent / "layouts"
DEFAULT_DEVICE = "0816_2473"
LAYOUT_INDEX = json.loads((LAYOUT_DIR / "index.json").read_text())


class Device:
    """Layout data and runtime capabilities for one USB product; layer 0 only."""
    def __init__(self, identity=DEFAULT_DEVICE):
        if identity not in LAYOUT_INDEX:
            raise ValueError("No layout for device %r." % identity)
        self.layout = json.loads((LAYOUT_DIR / (identity + ".json")).read_text())
        self.id = identity
        self.slots = self.layout["slots"]
        self.led_slots = self.layout["ledSlots"]
        self.keymap_len = 4 * self.slots
        self.rgb_len = 3 * self.led_slots
        self.modes = self.layout["modes"]
        self.profile_count = 6
        self.layer_count = 1
        self.connection = {}

    def status(self):
        return dict(self.layout, profileCnt=self.profile_count, layerCnt=self.layer_count,
                    layout=self.layout["keys"], **self.connection)

    def decode_light(self, record):
        result = decode_light(record)
        result["modeName"] = next((m["name"] for m in self.modes if m["value"] == record[2]), "Mode %d" % record[2])
        return result

CMD_CONFIG, CMD_LIGHT_GET, CMD_LIGHT_SET = 5, 10, 11
CMD_RGB_GET, CMD_RGB_SET, CMD_PROFILE_SET = 19, 20, 251
CMD_KEYMAP_GET, CMD_KEYMAP_SET = 8, 9    # keymap reads are answered as AA 07
LIGHT_NOTIFY = 250             # unsolicited "AA FA" report: lighting changed on the pad

RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
SOCKET_PATH = os.path.join(RUNTIME_DIR, "sdcx-keypad.sock")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "sdcx-keypad")
DEFAULTS = {
    "version": SCHEMA,
    "allowed": [],             # zero-based profiles in the cycle; empty = all
    "autoApply": True,         # apply a profile's saved lighting when it becomes active
    "followPad": True,         # lighting changed on the pad itself is saved to the active profile
    "pollMs": 300,
    "nextShortcut": "Ctrl+Alt+Shift+F12",
    "prevShortcut": "Ctrl+Alt+Shift+F11",
    "lastCount": 6,
    # The firmware blinks key 1 once per profile number after a switch and leaves it
    # black afterwards; lighting is re-sent once the blinking should be over.
    "indicatorBase": 0.6,      # seconds
    "indicatorPerBlink": 0.55,  # seconds per blink
    "profiles": {},            # "0": {"light": [11 bytes], "rgb": [36 bytes]}
    # Window-aware switching: rules matched against the focused window. A matching
    # app's keymap is written into the "app slot" profile and its lighting applied.
    "apps": [],
    "appsEnabled": True,
    "lockedApp": None,         # explicit editor lock, independent of window focus
    "appSlot": None,           # None = last profile; otherwise zero-based
    "appDebounceMs": 700,      # window must keep focus this long before switching
    "lastProfile": None,       # last profile picked by the user (fallback)
    "keymaps": {},            # verified profile keymaps, never transient app maps
    "writes": {"key": 0, "keymap": 0, "light": 0, "rgb": 0, "profile": 0, "macro": 0},
    "writesSince": "",
    "macroArea": None,
    "macros": None,
    "macroNames": ["M%d" % i for i in range(16)],
    "slotBackups": {},         # "5": keymap the slot profile had before app keymaps replaced it
}
GLOBAL_FIELDS = {"nextShortcut", "prevShortcut", "preferredDevice", "pollMs", "appsEnabled", "version"}
DEFAULTS["preferredDevice"] = ""


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=1) + "\n")
    temporary.replace(path)


def migrate_config():
    """Idempotent split; preserve legacy file, and never replace an existing v2 file."""
    legacy = Path(CONFIG_DIR) / "config.json"
    if not legacy.exists():
        return
    stored = json.loads(legacy.read_text())
    if not isinstance(stored, dict) or stored.get("version", 1) != 1:
        raise ValueError("Unsupported legacy settings schema")
    backup = legacy.with_name("config.json.v1-backup")
    if backup.exists():
        raise ValueError("Legacy migration backup already exists; refusing to overwrite it")
    settings = Path(CONFIG_DIR) / "settings.json"
    device = Path(CONFIG_DIR) / "devices" / DEFAULT_DEVICE / "config.json"
    if not device.exists():
        write_json(device, {k: v for k, v in stored.items() if k not in GLOBAL_FIELDS})
    if not settings.exists():
        write_json(settings, dict({k: v for k, v in stored.items() if k in GLOBAL_FIELDS}, version=SCHEMA))
    legacy.rename(backup)


APP_FIELDS = ("name", "appId", "title", "process", "icon", "enabled")
EXPORT_FORMAT = "sdcx-keypad-export"
# Per-device settings an export carries; write counters stay with the physical pad.
EXPORT_SKIP = {"writes", "writesSince", "lastCount", "lockedApp"}


class DeviceError(Exception):
    pass


# Macros are shared by every firmware profile. Keep all 32 offsets when editing
# the 16 vendor-visible slots, including unknown action kinds and usages.
MACRO_SIZE = 4096
MACRO_CAPACITY = 1008


def decode_macros(area) -> list:
    if not isinstance(area, (bytes, bytearray)) or len(area) != MACRO_SIZE:
        raise ValueError("A macro area must contain 4096 bytes.")
    macros = []
    for slot in range(32):
        offset = int.from_bytes(area[2 * slot:2 * slot + 2], "little")
        actions = []
        if 64 <= offset <= MACRO_SIZE - 4:
            for at in range(offset, MACRO_SIZE - 3, 4):
                lo, hi, flags, code = area[at:at + 4]
                if flags == 0:
                    break
                actions.append({"delay": lo | hi << 8, "kind": flags & 63,
                                "down": bool(flags & 64), "code": code})
                if flags & 128:
                    break
        macros.append(actions)
    return macros


def encode_macros(macros) -> bytes:
    if not isinstance(macros, list) or len(macros) not in (16, 32):
        raise ValueError("Give 16 or 32 macro action lists.")
    area = bytearray([255] * 64 + [0] * 4032)
    offset = 64
    for slot, actions in enumerate(macros):
        if not isinstance(actions, list):
            raise ValueError("A macro must be an action list.")
        if offset + 4 * len(actions) > MACRO_SIZE:
            raise ValueError("Macro capacity exceeded (1008 actions).")
        if actions:
            area[slot * 2:slot * 2 + 2] = offset.to_bytes(2, "little")
        for index, action in enumerate(actions):
            if not isinstance(action, dict):
                raise ValueError("An action must be an object.")
            for field, maximum in (("delay", 65535), ("kind", 63), ("code", 255)):
                value = action.get(field)
                if type(value) is not int or not 0 <= value <= maximum:
                    raise ValueError("Invalid action %s (0-%d)." % (field, maximum))
            if type(action.get("down")) is not bool:
                raise ValueError("Action down must be true or false.")
            flags = action["kind"] | (64 if action["down"] else 0) | (128 if index == len(actions) - 1 else 0)
            if flags == 0:
                raise ValueError("An intermediate action cannot have zero flags.")
            area[offset:offset + 4] = bytes([action["delay"] & 255, action["delay"] >> 8, flags, action["code"]])
            offset += 4
    return bytes(area)


def macro_area(config) -> bytes | None:
    raw = config.get("macroArea")
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("macroArea must be hexadecimal text.")
    try:
        area = bytes.fromhex(raw)
    except ValueError:
        raise ValueError("Invalid macroArea hexadecimal text.")
    decode_macros(area)
    return area


def macro_names(config) -> list:
    names = config.get("macroNames", ["M%d" % i for i in range(16)])
    if not isinstance(names, list) or len(names) != 16 or any(not isinstance(n, str) or not n.strip() or len(n) > 100 for n in names):
        raise ValueError("Give 16 non-empty macro names (up to 100 characters).")
    return list(names)


def validate_archive_macros(document):
    config = document.get("config")
    if not isinstance(config, dict):
        raise ValueError("The export has no settings.")
    macro_area(config)
    macro_names(config)


# --------------------------------------------------------------------------- export archives

ARCHIVE_LIMIT = 8 * 1024 * 1024


def write_archive(document: dict) -> bytes:
    """A .tar.gz with manifest.json, config.json and device.json."""
    validate_archive_macros(document)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        members = {"manifest.json": {k: v for k, v in document.items() if k not in ("config", "deviceInfo")},
                   "config.json": document["config"], "device.json": document.get("deviceInfo") or {}}
        for name, value in members.items():
            data = (json.dumps(value, indent=1) + "\n").encode()
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode = len(data), int(time.time()), 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def read_archive(data: bytes) -> dict:
    """Read an export without extracting anything to disk."""
    if len(data) > ARCHIVE_LIMIT:
        raise ValueError("The file is too large to be a keypad export.")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            def load(name, required=True):
                try:
                    member = tar.getmember(name)
                except KeyError:
                    if required:
                        raise ValueError("The archive has no %s; it is not a keypad export." % name)
                    return {}
                if not member.isfile() or member.size > ARCHIVE_LIMIT:
                    raise ValueError("Unexpected %s in the archive." % name)
                return json.loads(tar.extractfile(member).read())
            manifest, config, info = load("manifest.json"), load("config.json"), load("device.json", False)
    except (tarfile.TarError, OSError, EOFError, UnicodeDecodeError) as error:
        raise ValueError("Not a keypad export archive: %s" % error)
    if not isinstance(manifest, dict):
        raise ValueError("The archive's manifest is not valid.")
    document = dict(manifest, config=config, deviceInfo=info)
    validate_archive_macros(document)
    return document


# --------------------------------------------------------------------------- device

def find_devices() -> list[dict]:
    """Only known USB IDs on the vendor usage-page interface are eligible."""
    result = []
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            uevent = Path(path, "device/uevent").read_text()
            descriptor = Path(path, "device/report_descriptor").read_bytes()
        except OSError:
            continue
        match = re.search(r"^HID_ID=0003:([0-9A-Fa-f]{8}):([0-9A-Fa-f]{8})$", uevent, re.M)
        if not match or not descriptor.startswith(b"\x06\x00\xff"):
            continue
        identity = "%04x_%04x" % (int(match[1], 16), int(match[2], 16))
        if identity in LAYOUT_INDEX:
            result.append(dict(id=identity, node="/dev/" + os.path.basename(path), **LAYOUT_INDEX[identity]))
    return result


def holders(node: str) -> str:
    """Names of other processes that have the keypad's hidraw node open."""
    names = set()
    me = os.getpid()
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == me:
            continue
        try:
            for fd in os.listdir("/proc/%s/fd" % pid):
                if os.readlink("/proc/%s/fd/%s" % (pid, fd)) == node:
                    with open("/proc/%s/comm" % pid) as f:
                        names.add(f.read().strip())
                    break
        except OSError:
            continue
    return ", ".join(sorted(names))


class Keypad:
    """Request/response access to the vendor interface: 64-byte reports, request
    ``06 <cmd> ...``, reply ``AA <cmd> <len> ...``."""

    def __init__(self, path: str, device: Device | None = None):
        self.device = device or Device()
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.notified = False
        self.foreign_at = 0.0     # last time we saw a reply we did not ask for
        self.writes = {"key": 0, "keymap": 0, "light": 0, "rgb": 0, "profile": 0, "macro": 0}   # since last collected

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def _read(self, timeout: float) -> bytes | None:
        if not select.select([self.fd], [], [], max(0.0, timeout))[0]:
            return None
        return os.read(self.fd, 64)

    def _note(self, report: bytes) -> None:
        if len(report) > 1 and report[0] == 0xAA and report[1] == LIGHT_NOTIFY:
            self.notified = True
        else:
            # Replies to someone else's requests: another program (usually a
            # configurator tab in Chrome) is using the keypad at the same time.
            self.foreign_at = time.monotonic()

    def drain(self) -> None:
        while True:
            report = self._read(0)
            if report is None:
                return
            self._note(report)

    def command(self, *data: int, timeout: float = 1.0, reply: int | None = None) -> bytes:
        expected = data[0] if reply is None else reply
        self.drain()
        packet = bytes([0, 6, *data])
        os.write(self.fd, packet + bytes(65 - len(packet)))
        deadline = time.monotonic() + timeout
        while True:
            report = self._read(deadline - time.monotonic())
            if report is None:
                raise DeviceError("The keypad did not answer command %d." % data[0])
            if len(report) > 1 and report[0] == 0xAA and report[1] == expected:
                return report
            self._note(report)

    def config(self) -> dict:
        r = self.command(CMD_CONFIG)
        if len(r) < 19:
            raise DeviceError("Incomplete configuration reply.")
        count, profile = r[15], r[16]
        if not 1 <= count <= 16:
            print("Invalid profile count %d; falling back to 6." % count, file=sys.stderr)
            count = 6
        if profile >= count:
            raise DeviceError("Invalid profile status from keypad (%d of %d)." % (profile, count))
        self.device.profile_count = count
        self.device.layer_count = r[17]
        self.device.connection = {key: r[offset] for key, offset in (("workMode", 11), ("linkStatus", 12), ("battery", 13)) if r[offset]}
        info = {"firmware": r[9] | r[10] << 8, "count": count, "profile": profile,
                "layerCnt": r[17]}
        return info

    def light(self) -> list[int]:
        if not self.device.modes:
            return []
        record = list(self.command(CMD_LIGHT_GET)[5:16])
        if len(record) != 11:
            raise DeviceError("Incomplete lighting reply.")
        return record

    def set_light(self, record: list[int]) -> None:
        if not self.device.modes:
            raise ValueError("This device has no lighting modes.")
        if not valid_bytes(record, 11) or record[2] not in [m["value"] for m in self.device.modes]:
            raise ValueError("Invalid lighting record or unsupported mode.")
        self.writes["light"] += 1
        self.command(CMD_LIGHT_SET, 11, 0, 0, *record)

    def rgb(self) -> list[int]:
        if not self.device.modes:
            return []
        data = []
        for offset in range(0, self.device.rgb_len, 56):
            reply = self.command(CMD_RGB_GET, 58, offset & 255, offset >> 8)
            length = min(56, self.device.rgb_len - offset)
            if len(reply) < 8 + length:
                raise DeviceError("Incomplete key colour reply.")
            data.extend(reply[8:8 + length])
        return data

    def set_rgb(self, rgb: list[int]) -> None:
        if not self.device.modes or not valid_bytes(rgb, self.device.rgb_len):
            raise ValueError("Invalid key colours or device has no lighting.")
        for offset in range(0, len(rgb), 56):
            chunk = rgb[offset:offset + 56]
            self.writes["rgb"] += 1
            # The tested pad verifies bulk command 20; other layouts use the
            # vendor's command 18 with length including its three metadata bytes.
            tested = self.device.layout["tested"]
            self.command(CMD_RGB_SET if tested else 18, len(chunk) if tested else len(chunk) + 3,
                         offset & 255, offset >> 8, 0, 0, 0, *chunk)
        if self.rgb() == rgb:
            return
        # Preserve the verified pad's fallback to individual key writes.
        for offset in range(0, len(rgb), 3):
            self.writes["rgb"] += 1
            self.command(CMD_RGB_SET, 3, offset & 255, offset >> 8, 0, 0, 0, *rgb[offset:offset + 3])
        if self.rgb() != rgb:
            raise DeviceError("Key colours did not verify after writing.")

    def set_profile(self, profile: int) -> None:
        self.writes["profile"] += 1
        self.command(CMD_PROFILE_SET, profile)

    # Keymaps belong to the ACTIVE profile. Byte 5 is a layer, not a profile:
    # layer 0 is the active profile's keymap; layers 1-5 all address one shared
    # extra layer this pad does not use. Only layer 0 is ever read or written.
    def keymap(self) -> list[int]:
        data: list[int] = []
        for offset in range(0, self.device.keymap_len, 56):
            r = self.command(CMD_KEYMAP_GET, 58, offset & 255, offset >> 8, 0, 0, reply=CMD_KEYMAP_GET - 1)
            if len(r) < 8 + min(56, self.device.keymap_len - offset):
                raise DeviceError("Incomplete keymap reply; cache not updated.")
            data += list(r[8:64])
        return data[:self.device.keymap_len]

    def macro_area(self) -> bytes:
        area = bytearray()
        for offset in range(0, MACRO_SIZE, 56):
            length = min(56, MACRO_SIZE - offset)
            reply = self.command(0x0C, length, offset & 255, offset >> 8)
            # Same report prefix as keymap(): vendor reply.slice(8).
            if len(reply) < 8 + length:
                raise DeviceError("Incomplete macro reply; cache not updated.")
            area.extend(reply[8:8 + length])
        return bytes(area)

    def set_macro_area(self, area: bytes) -> None:
        decode_macros(area)
        self.writes["macro"] += 1
        for offset in range(0, MACRO_SIZE, 59):
            chunk = area[offset:offset + 59]
            self.command(0x0D, len(chunk), offset & 255, offset >> 8, *chunk)
        if self.macro_area() != area:
            raise DeviceError("Macros did not verify after writing; read them again before retrying.")

    def set_key(self, slot: int, binding: list[int]) -> None:
        slot = clamp(slot, 0, self.device.slots - 1)
        if not valid_bytes(binding, 4):
            raise ValueError("A binding must contain four bytes.")
        offset = slot * 4
        self.writes["key"] += 1
        self.command(0x10, 7, offset & 255, offset >> 8, 0, 0, 0, *binding)

    def set_keymap(self, data: list[int]) -> None:
        if not valid_bytes(data, self.device.keymap_len):
            raise ValueError("A keymap must contain %d bytes." % self.device.keymap_len)
        if not data:
            raise ValueError("The layout contains no addressable key slots.")
        self.writes["keymap"] += 1
        for offset in range(0, len(data), 56):
            chunk = data[offset:offset + 56]
            self.command(CMD_KEYMAP_SET, len(chunk) + 3, offset & 255, offset >> 8, 0, 0, 0, *chunk)
        if self.keymap() != data:
            raise DeviceError("Keymap did not verify after writing.")


# --------------------------------------------------------------------------- helpers

def valid_bytes(value, length: int) -> bool:
    return isinstance(value, list) and len(value) == length and all(type(b) is int and 0 <= b <= 255 for b in value)


# USB HID usages. Keep this table Qt-free so the service needs only Python.
HID_KEYS = {chr(65 + n): 4 + n for n in range(26)}
HID_KEYS.update({str(n): 29 + n for n in range(1, 10)})
HID_KEYS.update({"0": 39, "Return": 40, "Escape": 41, "Backspace": 42, "Tab": 43,
                 "Space": 44, "-": 45, "=": 46, "[": 47, "]": 48, "\\": 49,
                 ";": 51, "'": 52, "`": 53, ",": 54, ".": 55, "/": 56,
                 "CapsLock": 57, "Print": 70, "ScrollLock": 71, "Pause": 72,
                 "Insert": 73, "Home": 74, "PgUp": 75, "Delete": 76,
                 "End": 77, "PgDown": 78, "Right": 79, "Left": 80, "Down": 81,
                 "Up": 82, "NumLock": 83, "Menu": 101})
HID_KEYS.update({"F%d" % n: 57 + n if n <= 12 else 91 + n for n in range(1, 25)})
HID_KEYS.update({"Num/": 84, "Num*": 85, "Num-": 86, "Num+": 87, "Enter": 88,
                 **{"Num%d" % n: 88 + n for n in range(1, 10)}, "Num0": 98, "Num.": 99})
HID_NAMES = {v: k for k, v in HID_KEYS.items()}
HID_MODS = {"Ctrl": 1, "Shift": 2, "Alt": 4, "Meta": 8,
            "RightCtrl": 16, "RightShift": 32, "RightAlt": 64, "RightMeta": 128}
MEDIA = {"Volume up": 233, "Volume down": 234, "Mute": 226, "Play/Pause": 205,
         "Stop": 183, "Next track": 181, "Previous track": 182, "Play": 176,
         "Pause": 177, "Eject": 184, "Calculator": 402, "Browser home": 547}
MOUSE = {"Left": 1, "Right": 2, "Middle": 4, "Back": 8, "Forward": 16}
SYSTEM = {"Power": 1, "Sleep": 2, "Wake": 4}
PROFILE_SWITCH = [0x1f, 19, 0, 0]


def shortcut_binding(sequence: str) -> list[int]:
    sequence = sequence.strip()
    if not sequence or ", " in sequence:
        raise ValueError("Use one key or one simultaneous shortcut.")
    parts = sequence.split("+")
    if sequence.endswith("++"):
        parts = parts[:-2] + ["+"]
    mods = 0
    keypad = False
    for part in parts[:-1]:
        if part.strip().lower() == "num":
            keypad = True
            continue
        match = next((v for k, v in HID_MODS.items() if k.lower() == part.strip().lower()), None)
        if match is None:
            raise ValueError("Unsupported modifier: %s." % part)
        mods |= match
    name = parts[-1].strip()
    aliases = {"esc": "Escape", "space": "Space", "del": "Delete", "ins": "Insert",
               "pgup": "PgUp", "pgdown": "PgDown"}
    name = aliases.get(name.lower(), name)
    if keypad:
        name = "Enter" if name in ("Return", "Enter") else "Num" + name
    usage = next((v for k, v in HID_KEYS.items() if k.lower() == name.lower()), None)
    if usage is None:
        raise ValueError("Unsupported HID key: %s. Use an unshifted key name and explicit modifiers." % name)
    return [0x20, mods, usage, 0]


def encode_binding(kind: str, value=None) -> list[int]:
    if kind == "macro":
        try:
            choice = json.loads(value) if isinstance(value, str) else value
            binding = [0x60, choice["index"], choice.get("count", 1), choice.get("mode", 0)]
            validate_binding(binding)
            return binding
        except (TypeError, KeyError, ValueError):
            raise ValueError("Choose a macro (0-15), loop mode (0-3), and count (1-255).")
    if kind == "shortcut":
        return shortcut_binding(str(value))
    if kind == "profile_switch":
        return list(PROFILE_SWITCH)
    if kind == "disabled":
        return [0x13, 0, 0, 0]
    if kind == "wheel":
        if value not in ("up", "down"):
            raise ValueError("Wheel must be up or down.")
        return [0x70, 1 if value == "up" else 255, 0, 0]
    tables = {"media": (0x30, MEDIA), "mouse": (0x10, MOUSE), "system": (0x40, SYSTEM)}
    if kind not in tables or value not in tables[kind][1]:
        raise ValueError("Unknown binding choice.")
    typ, table = tables[kind]
    usage = table[value]
    return [typ, usage & 255, usage >> 8, 0]


def validate_binding(data) -> None:
    if not valid_bytes(data, 4):
        raise ValueError("A binding must contain four bytes.")
    typ, a, b, c = data
    valid = (typ == 0x60 and 0 <= a < 16 and c in (0, 1, 2, 3) and (c != 0 or 1 <= b <= 255)
             or typ == 0x20 and b in HID_NAMES and c == 0
             or typ == 0x30 and (a | b << 8) in MEDIA.values() and c == 0
             or typ == 0x10 and a in MOUSE.values() and b == c == 0
             or typ == 0x40 and a in SYSTEM.values() and b == c == 0
             or typ == 0x70 and a in (1, 255) and b == c == 0
             or data == PROFILE_SWITCH or data == [0x13, 0, 0, 0])
    if not valid:
        raise ValueError("Unsupported binding; existing unknown bindings can be copied or backed up unchanged.")


def binding_label(data: list[int], names=None) -> str:
    typ, a, b, c = data
    if typ == 0x20 and b in HID_NAMES and c == 0:
        return "+".join([k for k, v in HID_MODS.items() if a & v] + [HID_NAMES[b]])
    if data == PROFILE_SWITCH:
        return "Profile switch"
    if typ == 0x13:
        return "Nothing"
    if typ == 0x60:
        name = names[a] if names and a < len(names) else "M%d" % a
        prefix = "M%d" % a
        if name != prefix:
            prefix += " · " + name
        return prefix + ({0: " ×%d" % b, 1: " (while held)", 2: " (until any key)",
                          3: " (until pressed again)"}.get(c, " (mode %d)" % c))
    if typ == 0x70 and a in (1, 255):
        return "Wheel " + ("up" if a == 1 else "down")
    for tag, table in ((0x30, MEDIA), (0x10, MOUSE), (0x40, SYSTEM)):
        if typ == tag:
            return next((k for k, v in table.items() if v == a | b << 8), "Unknown")
    return "Unknown (%s)" % " ".join("%02X" % n for n in data)


def decode_light(record: list[int]) -> dict:
    r, g, b = colorsys.hsv_to_rgb(record[8] / 255, record[9] / 255, record[10] / 255)
    return {
        "mode": record[2], "modeName": "Mode %d" % record[2],
        "brightness": record[3], "speed": record[4], "direction": record[5], "mono": bool(record[6]),
        "color": "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255)),
    }


def keys_hex(rgb: list[int]) -> list[str]:
    return ["#%02x%02x%02x" % tuple(rgb[i:i + 3]) for i in range(0, len(rgb), 3)]


def parse_hex(color: str) -> list[int]:
    text = str(color).strip().lstrip("#")
    if len(text) != 6:
        raise ValueError("Colour must be #RRGGBB: %r" % color)
    return [int(text[i:i + 2], 16) for i in (0, 2, 4)]


def clamp(value, low: int, high: int) -> int:
    value = int(value)
    if not low <= value <= high:
        raise ValueError("Value %d is outside %d-%d." % (value, low, high))
    return value


# --------------------------------------------------------------------------- windows

SHELLS = {"bash", "sh", "zsh", "fish", "dash", "nu", "tmux", "screen", "login", "sudo"}


def process_tree() -> dict[int, list[int]]:
    children: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % entry) as f:
                stat = f.read()
        except OSError:
            continue
        ppid = int(stat[stat.rindex(")") + 2:].split()[1])
        children.setdefault(ppid, []).append(int(entry))
    return children


def descendant_names(pid: int) -> list[str]:
    """Program names running below a window's process (e.g. alacritty -> fish -> claude)."""
    if not pid or pid <= 1:
        return []
    children = process_tree()
    names: list[str] = []
    queue = list(children.get(pid, []))
    while queue:
        child = queue.pop(0)
        try:
            with open("/proc/%d/comm" % child) as f:
                name = f.read().strip()
            with open("/proc/%d/cmdline" % child, "rb") as f:
                argv0 = os.path.basename(f.read().split(b"\0")[0].decode(errors="replace"))
        except OSError:
            continue
        for n in (name, argv0):
            if n and n not in names:
                names.append(n)
        queue.extend(children.get(child, []))
    return names


def desktop_icon(app_id: str, launcher: str = "") -> str:
    """Icon name for a window, from its .desktop file."""
    dirs = [os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "applications")]
    dirs += [os.path.join(d, "applications") for d in
             (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]
    dirs += ["/var/lib/flatpak/exports/share/applications",
             os.path.expanduser("~/.local/share/flatpak/exports/share/applications")]
    wanted = {app_id.lower(), app_id.lower() + ".desktop"}
    if launcher:
        wanted.add(os.path.basename(launcher.split(":", 1)[-1]).lower())
    fallback = ""
    for folder in dirs:
        try:
            files = os.listdir(folder)
        except OSError:
            continue
        for name in files:
            if not name.endswith(".desktop"):
                continue
            try:
                with open(os.path.join(folder, name), errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            icon = re.search(r"^Icon=(.+)$", text, re.M)
            wm = re.search(r"^StartupWMClass=(.+)$", text, re.M)
            if not icon:
                continue
            if name.lower() in wanted or (wm and wm.group(1).strip().lower() == app_id.lower()):
                return icon.group(1).strip()
            if not fallback and app_id and app_id.lower().split(".")[-1] in name.lower():
                fallback = icon.group(1).strip()
    return fallback or app_id.lower() or "application-x-executable"


def rule_matches(rule: dict, window: dict, names_cache: dict) -> bool:
    if rule.get("default") or not rule.get("enabled", True) or not window:
        return False
    if rule.get("appId") and rule["appId"].lower() != str(window.get("appId", "")).lower():
        return False
    if rule.get("title"):
        try:
            if not re.search(rule["title"], str(window.get("title", "")), re.I):
                return False
        except re.error:
            return False
    if rule.get("process"):
        if "names" not in names_cache:
            names_cache["names"] = [n.lower() for n in descendant_names(int(window.get("pid") or 0))]
        if rule["process"].lower() not in names_cache["names"]:
            return False
    return True


# --------------------------------------------------------------------------- daemon

class Daemon:
    def __init__(self):
        self.device = Device()
        self.config = self.load_config()
        self.pad: Keypad | None = None
        self.profile: int | None = None
        self.count: int = self.config["lastCount"]
        self.device.profile_count = self.count
        self.firmware: int | None = None
        self.device_light: list[int] | None = None
        self.device_rgb: list[int] | None = None
        self.manual_pause = False
        self.error = ""
        self.event = ""
        self.next_poll = 0.0
        self.next_connect = 0.0
        self.ignore_notify_until = 0.0
        self.failures = 0
        self.refresh_times: list[float] = []   # when to re-send lighting after a switch
        self.foreign = ""          # who else is using the keypad, if anyone
        self.warning = ""
        self.foreign_checked = 0.0
        self.app: dict | None = None           # active app rule
        self.window: dict = {}                 # focused window reported by the widget
        self.window_key = None
        self.suspended_key = None              # window for which rules are paused (manual switch)
        self.pending = None                    # (rule id or "", since) waiting for debounce
        self.slot_keymap: list[int] | None = None
        self.names_cache: dict = {}            # pid -> (time, descendant names)
        self.writes_saved_at = 0.0
        self.running = True

    # config ------------------------------------------------------------------
    def load_config(self, identity=None) -> dict:
        migrate_config()
        settings_path = Path(CONFIG_DIR) / "settings.json"
        settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
        if settings.get("version", SCHEMA) != SCHEMA:
            raise ValueError("Unsupported global settings schema")
        selected = identity or settings.get("preferredDevice") or DEFAULT_DEVICE
        device = Device(selected if selected in LAYOUT_INDEX else DEFAULT_DEVICE)
        path = Path(CONFIG_DIR) / "devices" / device.id / "config.json"
        stored = json.loads(path.read_text()) if path.exists() else {}
        config = self.clean_config(stored, device)
        config.update({k: v for k, v in settings.items() if k in GLOBAL_FIELDS})
        self.device = device
        return config

    @staticmethod
    def clean_config(stored, device: Device) -> dict:
        """Per-device settings from a file or an export, with defaults and invalid
        entries dropped. Global settings are not taken from it."""
        if not isinstance(stored, dict):
            raise ValueError("Device configuration must be an object")
        config = json.loads(json.dumps(DEFAULTS))
        config.update({k: v for k, v in stored.items() if k in DEFAULTS and k not in GLOBAL_FIELDS})
        profiles = {}
        for key, record in (config.get("profiles") or {}).items():
            if str(key).isdigit() and isinstance(record, dict):
                clean = {}
                if valid_bytes(record.get("light"), 11):
                    clean["light"] = record["light"]
                if valid_bytes(record.get("rgb"), device.rgb_len):
                    clean["rgb"] = record["rgb"]
                if clean:
                    profiles[str(int(key))] = clean
        config["profiles"] = profiles
        config["allowed"] = sorted({int(p) for p in config.get("allowed") or [] if isinstance(p, int) and 0 <= p < 16})
        apps = []
        for rule in config.get("apps") or []:
            if not isinstance(rule, dict) or not rule.get("id"):
                continue
            clean = {k: rule.get(k, "") for k in ("id", "name", "icon", "appId", "title", "process", "seenTitle")}
            clean["enabled"] = bool(rule.get("enabled", True))
            clean["default"] = bool(rule.get("default", False))
            clean["seenProcesses"] = [str(n) for n in rule.get("seenProcesses") or []][:8]
            for key, length in (("keymap", device.keymap_len), ("light", 11), ("rgb", device.rgb_len)):
                if valid_bytes(rule.get(key), length):
                    clean[key] = rule[key]
            apps.append(clean)
        config["apps"] = apps
        if config.get("lockedApp") not in [r["id"] for r in apps]:
            config["lockedApp"] = None
        maps = config.get("keymaps")
        config["keymaps"] = {str(k): v for k, v in (maps.items() if isinstance(maps, dict) else [])
                             if str(k).isdigit() and 0 <= int(k) < 16 and valid_bytes(v, device.keymap_len)}
        writes = config.get("writes") if isinstance(config.get("writes"), dict) else {}
        config["writes"] = {k: int(writes.get(k, 0) or 0) for k in DEFAULTS["writes"]}
        backups = config.get("slotBackups") if isinstance(config.get("slotBackups"), dict) else {}
        config["slotBackups"] = {str(k): v for k, v in backups.items() if str(k).isdigit() and valid_bytes(v, device.keymap_len)}
        config["lastCount"] = clamp(config["lastCount"], 1, 16)
        if not config.get("writesSince"):
            config["writesSince"] = time.strftime("%Y-%m-%d")
        area = macro_area(config)
        config["macros"] = decode_macros(area) if area is not None else None
        config["macroNames"] = macro_names(config)
        return config

    @property
    def device_folder(self):
        return Path(CONFIG_DIR) / "devices" / self.device.id

    def save_config(self) -> None:
        write_json(Path(CONFIG_DIR) / "settings.json", {k: v for k, v in self.config.items() if k in GLOBAL_FIELDS})
        write_json(self.device_folder / "config.json", {k: v for k, v in self.config.items() if k not in GLOBAL_FIELDS})

    def devices(self):
        connected = find_devices()
        known = {p.name for p in (Path(CONFIG_DIR) / "devices").glob("*") if p.is_dir() and p.name in LAYOUT_INDEX}
        known.update(d["id"] for d in connected)
        return [dict(id=identity, **LAYOUT_INDEX[identity], connected=any(d["id"] == identity for d in connected),
                     active=self.pad is not None and self.device.id == identity)
                for identity in sorted(known)]

    def use_device(self, identity):
        if identity not in LAYOUT_INDEX:
            raise ValueError("No layout for device %r." % identity)
        if not any(d["id"] == identity for d in find_devices()):
            raise ValueError("Device %s is not connected." % identity)
        self.disconnect()
        self.suspended_key = None
        self.config["preferredDevice"] = identity
        self.save_config()
        if self.paused:
            self.config = self.load_config(identity)
            self.count = self.config["lastCount"]
            self.device.profile_count = self.count
        else:
            self.connect()

    def record(self, profile: int, create: bool = False) -> dict | None:
        records = self.config["profiles"]
        if create and str(profile) not in records:
            records[str(profile)] = {}
        return records.get(str(profile))

    # state -------------------------------------------------------------------
    @property
    def paused(self) -> bool:
        return self.manual_pause

    @property
    def slot(self) -> int:
        return self.count - 1 if self.config["appSlot"] is None else min(int(self.config["appSlot"]), self.count - 1)

    @property
    def apps_active(self) -> bool:
        return bool(self.config["appsEnabled"]) and any(r.get("enabled", True) for r in self.config["apps"])

    @property
    def slot_in_use(self) -> bool:
        """The app slot belongs to window-aware switching, not to the normal cycle."""
        return self.apps_active and self.count > 1

    def normal_allowed(self) -> list[int]:
        """Ticked profiles other than the app slot. Empty only when the slot is the
        sole choice, which needs an enabled Default (something always matches)."""
        everything = [p for p in range(self.count) if not (self.slot_in_use and p == self.slot)]
        chosen = [p for p in self.config["allowed"] if p in everything]
        if not chosen and self.slot_in_use and self.slot in self.config["allowed"] and self.default_app() is not None:
            return []
        return chosen or everything or [0]

    def allowed(self) -> list[int]:
        """The cycle. While window-aware is on, the app slot is part of it: landing on
        it resumes window-aware switching (see on_profile)."""
        normal = self.normal_allowed()
        return sorted(normal + [self.slot]) if self.slot_in_use else normal

    def slot_usable(self) -> bool:
        """Landing on the app slot means something only if a rule (or Default) matches."""
        return self.slot_in_use and self.match_window() is not None

    def find_app(self, rule_id) -> dict:
        for rule in self.config["apps"]:
            if rule["id"] == rule_id:
                return rule
        raise ValueError("No app rule %r." % rule_id)

    def context_record(self, create: bool = False) -> dict | None:
        """Lighting record of what is active now: the app rule, else the profile."""
        if self.app is not None:
            return self.app
        if self.profile is None:
            return None
        return self.record(self.profile, create)

    def collect_writes(self, force: bool = False) -> None:
        if self.pad:
            for key, value in self.pad.writes.items():
                self.config["writes"][key] += value
                self.pad.writes[key] = 0
        if force or time.monotonic() - self.writes_saved_at > 20:
            self.writes_saved_at = time.monotonic()
            self.save_config()

    def disconnect(self, message: str = "") -> None:
        pad, self.pad = self.pad, None
        if pad:
            for key, value in pad.writes.items():
                self.config["writes"][key] += value
                pad.writes[key] = 0
            pad.close()
        self.profile = None
        self.app = None
        self.slot_keymap = None
        self.pending = None
        self.device_light = self.device_rgb = None
        self.refresh_times = []
        self.foreign = self.warning = ""
        self.suspended_key = None
        self.firmware = None
        self.device.connection = {}
        if message:
            self.error = message
        if pad:
            self.save_config()

    def require_pad(self) -> Keypad:
        if self.paused:
            raise DeviceError("Paused.")
        if not self.pad:
            raise DeviceError("Keypad not connected.")
        return self.pad

    def connect(self) -> None:
        devices = find_devices()
        preferred = self.config.get("preferredDevice")
        found = next((d for d in devices if d["id"] == preferred), devices[0] if devices else None)
        if not found:
            self.error = "Keypad not connected."
            return
        node = found["node"]
        if found["id"] != self.device.id:
            self.save_config()
            self.config = self.load_config(found["id"])
            self.count = self.config["lastCount"]
        try:
            self.pad = Keypad(node, self.device)
            info = self.pad.config()
        except (OSError, DeviceError) as error:
            self.disconnect("Cannot open %s: %s" % (node, error))
            return
        self.firmware, self.count = info["firmware"], info["count"]
        try:
            self.device_light, self.device_rgb = self.pad.light(), self.pad.rgb()
        except (OSError, DeviceError) as error:
            self.disconnect("Cannot read lighting: %s" % error)
            return
        self.config["lastCount"] = self.count
        self.device.profile_count = self.count
        folder = self.device_folder
        metadata_path = folder / "device.json"
        metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        metadata.update(name=self.device.layout["name"], layout=self.device.id,
                        firstSeen=metadata.get("firstSeen", now), lastSeen=now, profileCnt=self.count)
        write_json(metadata_path, metadata)
        (folder / "backups").mkdir(exist_ok=True)
        self.save_config()
        self.error = ""
        self.event = "Connected (%s)." % node
        self.profile = None
        if self.apps_active and info["profile"] == self.slot:
            self.profile = self.slot
            self.pending = None
            self.evaluate()
            return
        self.on_profile(info["profile"], None, apply=True)

    def poll(self) -> None:
        if self.paused:
            return
        now = time.monotonic()
        if not self.pad:
            if now >= self.next_connect:
                self.next_connect = now + 2
                try:
                    self.connect()
                except (OSError, DeviceError) as error:
                    self.disconnect("Keypad setup failed: %s" % error)
            return
        try:
            info = self.pad.config()
            if info["profile"] != self.profile:
                self.on_profile(info["profile"], self.profile)
            self.check_foreign()
            if self.pad and self.pad.notified:
                self.pad.notified = False
                if time.monotonic() >= self.ignore_notify_until and self.config["followPad"] and not self.foreign:
                    self.capture(source="keypad")
            if self.pad and self.refresh_times and time.monotonic() >= self.refresh_times[0]:
                self.refresh_times.pop(0)
                self.refresh_leds()
            if self.pad:
                self.evaluate()
                self.collect_writes()
            self.failures = 0
        except DeviceError as error:
            # A single missed reply (e.g. another program talking to the pad) is not a disconnect.
            self.warning = str(error)
            self.failures += 1
            if self.failures >= 3:
                self.failures = 0
                self.disconnect("Keypad stopped answering: %s" % error)
        except OSError as error:
            self.disconnect("Keypad disconnected: %s" % error)

    def check_foreign(self) -> None:
        """Name the other program using the keypad while its replies keep showing up."""
        now = time.monotonic()
        if not self.pad or now - self.pad.foreign_at > 5:
            self.foreign = ""
            return
        if self.foreign and now - self.foreign_checked < 10:
            return
        self.foreign_checked = now
        self.foreign = holders(self.pad.path) or "another program"

    def on_profile(self, profile: int, previous: int | None, apply: bool | None = None) -> None:
        """A profile the user picked (widget, shortcut, the pad's key) became active."""
        pad = self.require_pad()
        if self.config.get("lockedApp"):
            self.profile = profile
            self.slot_keymap = None
            self.switch_context(self.find_app(self.config["lockedApp"]))
            return
        # A manual pick overrides app rules until another window gets focus.
        self.app = None
        self.pending = None
        if self.window_key is not None:
            self.suspended_key = self.window_key
        allowed = self.allowed()
        # Landing on the app slot resumes window-aware switching for this window;
        # with nothing to load there, the slot is skipped like an unticked profile.
        slot_ok = self.slot_usable()

        def usable(p):
            return slot_ok if self.slot_in_use and p == self.slot else p in allowed

        if not usable(profile):
            step = -1 if previous is not None and profile == (previous - 1) % self.count else 1
            target = profile
            for _ in range(self.count):
                target = (target + step) % self.count
                if usable(target):
                    break
            pad.set_profile(target)
            profile = pad.config()["profile"]
            self.event = "Skipped to profile %d (outside the allowed set)." % (profile + 1)
        else:
            self.event = "Profile %d active." % (profile + 1)
        if self.slot_in_use and profile == self.slot and slot_ok:
            self.enter_apps(already_on_slot=True)
            return
        self.profile = profile
        self.cache_keymap()
        if profile in self.normal_allowed() and self.config["lastProfile"] != profile:
            self.config["lastProfile"] = profile
            self.save_config()
        if self.config["autoApply"] if apply is None else apply:
            self.apply()
        self.schedule_refresh(profile)

    def enter_apps(self, already_on_slot: bool = False) -> None:
        """Resume window-aware switching now: load the matching app (or Default)."""
        self.suspended_key = None
        self.pending = None
        if already_on_slot:
            self.profile = self.slot
            self.slot_keymap = None
            self.schedule_refresh(self.slot)
        rule = self.match_window() if self.apps_active else None
        if rule is None:
            self.event = "Window-aware: no app rule matches this window."
            if already_on_slot:
                self.switch_context(None)
            return
        self.switch_context(rule)

    def schedule_refresh(self, profile: int) -> None:
        # After the profile indicator (key 1 blinking profile+1 times) re-send the
        # lighting once; a second re-send makes the LEDs flicker.
        self.refresh_times = [time.monotonic() + self.config["indicatorBase"]
                              + self.config["indicatorPerBlink"] * (profile + 1)]

    # window-aware switching --------------------------------------------------
    def fallback_profile(self) -> int:
        allowed = self.normal_allowed()
        if not allowed:     # only the app slot is ticked (Default always matches there)
            return self.slot
        last = self.config["lastProfile"]
        return last if isinstance(last, int) and last in allowed else allowed[0]

    def default_app(self) -> dict | None:
        return next((r for r in self.config["apps"] if r.get("default") and r.get("enabled", True)), None)

    def match_window(self) -> dict | None:
        if not self.window:
            return self.default_app()
        cache = {}
        pid = int(self.window.get("pid") or 0)
        cached = self.names_cache.get(pid)
        needs_names = any(r.get("process") and r.get("enabled", True) for r in self.config["apps"])
        if needs_names:
            if cached and time.monotonic() - cached[0] < 2:
                cache["names"] = cached[1]
            else:
                cache["names"] = [n.lower() for n in descendant_names(pid)]
                self.names_cache = {pid: (time.monotonic(), cache["names"])}
        for rule in self.config["apps"]:
            if rule_matches(rule, self.window, cache):
                return rule
        return self.default_app()

    def evaluate(self) -> None:
        """Pick the context for the focused window; switch once it has been stable."""
        if self.paused or not self.pad or self.profile is None:
            return
        if self.config.get("lockedApp"):
            rule = self.find_app(self.config["lockedApp"])
            if self.app is not rule or self.profile != self.slot:
                self.switch_context(rule)
            self.pending = None
            return
        if not self.apps_active:
            if self.app is not None:
                self.switch_context(None)
            return
        if (self.window_key is None and self.default_app() is None) or (self.window_key is not None and self.window_key == self.suspended_key):
            self.pending = None
            return
        rule = self.match_window()
        wanted = rule["id"] if rule else ""
        current = self.app["id"] if self.app else ""
        stale_slot = not rule and self.app is None and self.profile == self.slot
        if wanted == current and not stale_slot:
            self.pending = None
            return
        now = time.monotonic()
        if not self.pending or self.pending[0] != wanted:
            self.pending = (wanted, now)
        if now - self.pending[1] >= self.config["appDebounceMs"] / 1000:
            self.switch_context(rule)

    def switch_context(self, rule: dict | None) -> None:
        if self.config.get("lockedApp"):
            rule = self.find_app(self.config["lockedApp"])
        pad = self.require_pad()
        self.pending = None
        if rule is not None:
            slot = self.slot
            if self.profile != slot:
                pad.set_profile(slot)
                self.profile = slot
                self.slot_keymap = None
                self.schedule_refresh(slot)
            if rule.get("keymap"):
                # Keymap writes go to the active profile: make sure that is the slot.
                actual = pad.config()["profile"]
                if actual != slot:
                    self.profile = actual
                    raise DeviceError("Expected the app slot (profile %d) to be active, found %d; keymap not written."
                                      % (slot + 1, actual + 1))
                if self.slot_keymap is None:
                    self.slot_keymap = pad.keymap()
                if str(slot) not in self.config["slotBackups"]:
                    # First use of this profile as the slot: keep its own keymap.
                    self.config["slotBackups"][str(slot)] = list(self.slot_keymap)
                    self.save_config()
                if self.slot_keymap != rule["keymap"]:
                    pad.set_keymap(rule["keymap"])
                    self.slot_keymap = list(rule["keymap"])
            self.app = rule
            self.event = "App: %s." % rule["name"]
        else:
            self.app = None
            target = self.fallback_profile()
            if self.profile != target:
                pad.set_profile(target)
                self.profile = target
                self.schedule_refresh(target)
            self.event = "Profile %d active (no app rule matches)." % (target + 1)
        if rule is None:
            self.cache_keymap()
        if self.config["autoApply"] or self.config.get("lockedApp"):
            self.apply()

    def context_name(self) -> str:
        return self.app["name"] if self.app else "profile %d" % ((self.profile or 0) + 1)

    # lighting ----------------------------------------------------------------
    def merge_rgb(self, current, saved):
        """Only named LED slots can be changed; keep gaps from the live pad."""
        result = list(current)
        for key in self.device.layout["keys"]:
            offset = 3 * key["index"]
            result[offset:offset + 3] = saved[offset:offset + 3]
        return result

    def apply(self) -> bool:
        pad = self.require_pad()
        if not self.device.modes:
            return False
        record = self.context_record()
        if not record or not ("light" in record or "rgb" in record):
            return False
        self.ignore_notify_until = time.monotonic() + 1.5
        for _attempt in range(2):
            # Key colours first: the pad stores them but only redraws the LEDs when
            # it receives a lighting-settings write, so send that afterwards whenever
            # the colours changed, even if the settings themselves are identical.
            colours_written = False
            wanted_rgb = self.device_rgb
            if "rgb" in record:
                self.device_rgb = pad.rgb()
                wanted_rgb = self.merge_rgb(self.device_rgb, record["rgb"])
                if self.device_rgb != wanted_rgb:
                    pad.set_rgb(wanted_rgb)
                    self.device_rgb = pad.rgb()
                    colours_written = True
            self.device_light = pad.light()
            wanted = record.get("light", self.device_light)
            if self.device_light != wanted or colours_written:
                pad.set_light(wanted)
                self.device_light = pad.light()
            if self.device_light == record.get("light", self.device_light) and self.device_rgb == wanted_rgb:
                break
        else:
            raise DeviceError("The keypad did not keep %s's lighting (is another program using it?)." % self.context_name())
        self.ignore_notify_until = time.monotonic() + 1.5
        self.warning = ""
        return True

    def refresh_leds(self) -> None:
        """Re-send key colours and lighting even if they read back unchanged: the
        pad only redraws on a lighting write, and its profile indicator leaves key 1
        dark."""
        pad = self.require_pad()
        if self.profile is None or not self.device.modes:
            return
        record = (self.context_record() or {}) if self.config["autoApply"] else {}
        current = pad.rgb()
        rgb = self.merge_rgb(current, record["rgb"]) if "rgb" in record else current
        light = record.get("light") or pad.light()
        self.ignore_notify_until = time.monotonic() + 1.5
        pad.set_rgb(rgb)
        pad.set_light(light)
        self.device_rgb, self.device_light = list(rgb), list(light)
        self.ignore_notify_until = time.monotonic() + 1.5

    def capture(self, source: str = "widget") -> None:
        """Save what the keypad shows now to the active app or profile."""
        pad = self.require_pad()
        if self.profile is None:
            raise DeviceError("No active profile.")
        profile = self.profile
        self.device_light, self.device_rgb = pad.light(), pad.rgb()
        if pad.config()["profile"] != profile:
            raise DeviceError("The profile changed while reading; try again.")
        if not self.device.modes:
            raise ValueError("This device has no lighting modes.")
        record = self.context_record(create=True)
        record["light"], record["rgb"] = list(self.device_light), list(self.device_rgb)
        self.save_config()
        origin = {"keypad": "lighting changed on the keypad"}
        self.event = "Saved %s to %s." % (origin.get(source, "the current lighting"), self.context_name())

    def target(self, request: dict) -> tuple[dict, bool]:
        """Lighting record a request edits, and whether it is the active one."""
        if request.get("app"):
            rule = self.find_app(request["app"])
            return rule, rule is self.app
        if "profile" in request:
            profile = clamp(request["profile"], 0, max(self.count - 1, 0))
            return self.record(profile, create=True), self.app is None and profile == self.profile
        if self.app is not None:
            return self.app, True
        if self.profile is None:
            raise DeviceError("Keypad not connected.")
        return self.record(self.profile, create=True), True

    def fill_record(self, record: dict) -> dict:
        """Start an unsaved record from the keypad's current lighting."""
        if not self.device.modes:
            return record
        if "light" not in record or "rgb" not in record:
            record.setdefault("light", list(self.device_light or (self.pad.light() if self.pad and not self.paused else [1, 0, 0, 4, 2, 0, 0, 0, 0, 0, 255])))
            record.setdefault("rgb", list(self.device_rgb or (self.pad.rgb() if self.pad and not self.paused else [255] * self.device.rgb_len)))
        return record

    # keymaps -----------------------------------------------------------------
    def editable_pad(self) -> Keypad:
        pad = self.require_pad()
        other = holders(pad.path)
        if other:
            raise DeviceError("Another program is using the keypad: %s. Close it before editing." % other)
        self.check_foreign()
        if self.foreign:
            raise DeviceError("Another program is using the keypad: %s." % self.foreign)
        return pad

    def read_macros(self) -> None:
        area = self.editable_pad().macro_area()
        self.config.update(macroArea=area.hex(), macros=decode_macros(area))
        self.save_config()

    def write_macros(self, area: bytes, names=None) -> None:
        decode_macros(area)
        names = macro_names({"macroNames": names}) if names is not None else macro_names(self.config)
        pad = self.editable_pad()
        old = pad.macro_area()
        if old != area:
            folder = self.device_folder / "backups"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / ("macros-%d.bin" % time.time_ns())
            path.write_bytes(old)
            # A failed verification must not leave the previous cached area looking current.
            self.config.update(macroArea=None, macros=None)
            self.save_config()
            try:
                pad.set_macro_area(area)
            finally:
                self.collect_writes(force=True)
        self.config.update(macroArea=area.hex(), macros=decode_macros(area), macroNames=names)
        self.save_config()
        self.event = "Saved shared macros."

    def cache_keymap(self) -> None:
        if self.pad and self.profile is not None and self.app is None:
            # The app slot may still contain the last app after leaving it.
            key = str(self.profile)
            data = self.config["slotBackups"].get(key)
            if data is None:
                if self.pad.config()["profile"] != self.profile:
                    return
                data = self.pad.keymap()
                if self.pad.config()["profile"] != self.profile:
                    return
            if self.config["keymaps"].get(key) != data:
                self.config["keymaps"][key] = list(data)
                self.save_config()

    def keymap_get(self, target: dict) -> list[int] | None:
        if target.get("app"):
            return self.find_app(target["app"]).get("keymap")
        profile = clamp(target.get("profile", self.profile), 0, self.count - 1)
        if profile == self.profile and self.app is None:
            self.cache_keymap()
        return self.config["slotBackups"].get(str(profile)) or self.config["keymaps"].get(str(profile))

    def select_for_edit(self, profile: int) -> Keypad:
        self.require_unlocked()
        pad = self.editable_pad()
        self.app = None
        self.pending = None
        self.suspended_key = self.window_key
        if pad.config()["profile"] != profile:
            pad.set_profile(profile)
        actual = pad.config()["profile"]
        self.profile = actual
        if actual != profile:
            raise DeviceError("Could not activate profile %d; keymap not written." % (profile + 1))
        self.schedule_refresh(profile)
        if self.config["autoApply"]:
            self.apply()
        return pad

    def write_binding(self, pad: Keypad, slot: int, binding: list[int], profile: int) -> list[int]:
        data = pad.keymap()
        if pad.config()["profile"] != profile:
            raise DeviceError("The active profile changed while reading; key not written.")
        if data[slot * 4:slot * 4 + 4] != binding:
            pad.set_key(slot, binding)
            data = pad.keymap()
            if pad.config()["profile"] != profile or data[slot * 4:slot * 4 + 4] != binding:
                raise DeviceError("Key did not verify after writing; read it again before retrying.")
        return data

    def key_set(self, request: dict) -> None:
        slot = clamp(request["slot"], 0, self.device.slots - 1)
        binding = request["binding"]
        validate_binding(binding)
        if request.get("app"):
            rule = self.find_app(request["app"])
            if not valid_bytes(rule.get("keymap"), self.device.keymap_len):
                raise ValueError("Copy a keymap to this app first.")
            data = list(rule["keymap"])
            data[slot * 4:slot * 4 + 4] = binding
            if rule is self.app:
                pad = self.editable_pad()
                if pad.config()["profile"] != self.slot:
                    raise DeviceError("The app slot is no longer active; key not written.")
                self.slot_keymap = self.write_binding(pad, slot, binding, self.slot)
            rule["keymap"] = data
        else:
            profile = clamp(request.get("profile", self.profile), 0, self.count - 1)
            if str(profile) in self.config["slotBackups"]:
                raise ValueError("Restore this profile's slot keymap before editing it, or edit the app instead.")
            pad = self.select_for_edit(profile)
            self.config["keymaps"].pop(str(profile), None)
            self.config["keymaps"][str(profile)] = self.write_binding(pad, slot, binding, profile)
        self.collect_writes(force=True)
        self.event = "Saved key %d." % (slot + 1)

    def replace_keymap(self, target: dict, data: list[int]) -> None:
        if not valid_bytes(data, self.device.keymap_len):
            raise ValueError("A keymap must contain %d bytes." % self.device.keymap_len)
        if target.get("app"):
            rule = self.find_app(target["app"])
            if rule is self.app:
                pad = self.editable_pad()
                if pad.config()["profile"] != self.slot:
                    raise DeviceError("The app slot is no longer active.")
                current = pad.keymap()
                if pad.config()["profile"] != self.slot:
                    raise DeviceError("The app slot changed while reading; keymap not written.")
                if current != data:
                    pad.set_keymap(data)
                if pad.config()["profile"] != self.slot:
                    raise DeviceError("The profile changed during keymap verification.")
                self.slot_keymap = list(data)
            rule["keymap"] = list(data)
        else:
            profile = clamp(target["profile"], 0, self.count - 1)
            if str(profile) in self.config["slotBackups"]:
                raise ValueError("Restore the app slot's keymap before replacing it.")
            pad = self.select_for_edit(profile)
            self.config["keymaps"].pop(str(profile), None)
            current = pad.keymap()
            if pad.config()["profile"] != profile:
                raise DeviceError("The profile changed while reading; keymap not written.")
            if current != data:
                pad.set_keymap(data)
            if pad.config()["profile"] != profile:
                raise DeviceError("The profile changed during keymap verification.")
            self.config["keymaps"][str(profile)] = list(data)
        self.collect_writes(force=True)

    def read_missing_keymaps(self) -> None:
        """Read profiles whose keymap was never cached, then return to where the pad was."""
        if not self.pad or self.paused or self.profile is None:
            return
        missing = [p for p in range(self.count)
                   if str(p) not in self.config["keymaps"] and str(p) not in self.config["slotBackups"]]
        if not missing:
            return
        pad = self.editable_pad()
        start = self.profile
        try:
            for profile in missing:
                pad.set_profile(profile)
                if pad.config()["profile"] != profile:
                    raise DeviceError("Could not activate profile %d to read it." % (profile + 1))
                data = pad.keymap()
                if pad.config()["profile"] != profile:
                    raise DeviceError("The profile changed while reading profile %d." % (profile + 1))
                self.config["keymaps"][str(profile)] = list(data)
        finally:
            pad.set_profile(start)
            self.profile = pad.config()["profile"]
            self.schedule_refresh(self.profile)
            self.save_config()
            if self.config["autoApply"]:
                self.apply()

    def export_document(self, read_pad: bool = True) -> dict:
        """Everything this device has: keymaps, lighting, shared macros, apps and cycle."""
        if read_pad:
            self.read_missing_keymaps()
            if self.pad and not self.paused:
                self.read_macros()
        metadata_path = self.device_folder / "device.json"
        try:
            metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
        except (OSError, ValueError):
            metadata = {}
        config = {k: json.loads(json.dumps(v)) for k, v in self.config.items()
                  if k not in GLOBAL_FIELDS and k not in EXPORT_SKIP}
        return {"format": EXPORT_FORMAT, "version": 1, "device": self.device.id,
                "deviceName": self.device.layout["name"], "profileCount": self.count,
                "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "config": config, "deviceInfo": metadata}

    def backup_before_import(self) -> Path:
        """Keep the data an import replaces in temp/, replaced by every import."""
        folder = self.device_folder / "temp"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            if old.is_file() or old.is_symlink():
                old.unlink()
        path = folder / "before-import.tar.gz"
        path.write_bytes(write_archive(self.export_document(read_pad=False)))
        return path

    def import_all(self, document: dict) -> None:
        """Replace this device's data with an export, writing keymaps and included macros."""
        if not isinstance(document, dict) or document.get("format") != EXPORT_FORMAT or document.get("version") != 1:
            raise ValueError("Not a supported keypad export.")
        if document.get("device") != self.device.id:
            raise ValueError("This export belongs to %s; the active device is %s." % (document.get("device"), self.device.id))
        stored = document.get("config")
        if not isinstance(stored, dict):
            raise ValueError("The export has no settings.")
        for field in ("keymaps", "slotBackups", "profiles"):
            entries = stored.get(field) or {}
            if not isinstance(entries, dict):
                raise ValueError("Invalid %s in the export." % field)
            for key in entries:
                if not str(key).isdigit() or int(key) >= self.count:
                    raise ValueError("The export has profile %s; this pad has %d profiles." % (key, self.count))
        validate_archive_macros(document)
        cleaned = self.clean_config(stored, self.device)
        imported_area = macro_area(stored)
        # Each profile gets its own keymap back (a slot backup is the profile's own map).
        targets = {}
        for profile in range(self.count):
            data = (cleaned["slotBackups"].get(str(profile)) or cleaned["keymaps"].get(str(profile))
                    or self.config["slotBackups"].get(str(profile)))
            if data:
                targets[profile] = list(data)
        pad = None
        if targets or imported_area is not None:
            if not self.pad or self.paused:
                raise DeviceError("Connect the keypad (and resume the service) to import keymaps and macros.")
            pad = self.editable_pad()
        if self.pad and not self.paused:
            self.read_macros()
        if imported_area is None:
            for field in ("macroArea", "macros", "macroNames"):
                cleaned[field] = self.config.get(field)
        self.backup_before_import()
        if imported_area is not None:
            self.write_macros(imported_area, cleaned["macroNames"])
        self.app, self.pending, self.suspended_key, self.slot_keymap = None, None, None, None
        for profile, data in targets.items():
            pad.set_profile(profile)
            if pad.config()["profile"] != profile:
                raise DeviceError("Could not activate profile %d; import stopped (see temp/)." % (profile + 1))
            self.profile = profile
            if pad.keymap() != data:
                pad.set_keymap(data)
            self.config["keymaps"][str(profile)] = list(data)
            self.config["slotBackups"].pop(str(profile), None)
        kept = {k: self.config[k] for k in GLOBAL_FIELDS | EXPORT_SKIP if k in self.config}
        cleaned.update(kept)
        cleaned["keymaps"] = dict(self.config["keymaps"])
        cleaned["slotBackups"] = {}
        self.config = cleaned
        self.save_config()
        self.event = "Imported the export. The previous data is in temp/before-import.tar.gz."
        if pad is None:
            return
        target = self.fallback_profile()
        pad.set_profile(target)
        self.profile = pad.config()["profile"]
        self.schedule_refresh(self.profile)
        if self.apps_active:
            self.enter_apps(already_on_slot=self.profile == self.slot)
        if self.app is None and self.config["autoApply"]:
            self.apply()
        self.collect_writes(force=True)

    def export_keymaps(self) -> dict:
        return {"format": "sdcx-keymaps", "version": 1, "device": self.device.id,
                "profiles": dict(self.config["keymaps"], **self.config["slotBackups"]),
                "apps": [dict(r) for r in self.config["apps"]]}

    def import_keymaps(self, document: dict) -> None:
        # Validate the entire document before any hardware or config mutation.
        if not isinstance(document, dict) or document.get("format") != "sdcx-keymaps" or document.get("version") != 1:
            raise ValueError("Not a supported SDCX keymap backup.")
        # Version-1 backups without an id were exclusively for the tested pad.
        if document.get("device", DEFAULT_DEVICE) != self.device.id:
            raise ValueError("Backup belongs to a different device (%s); slot layouts differ." % document.get("device", DEFAULT_DEVICE))
        profiles, apps = document.get("profiles"), document.get("apps")
        if not isinstance(profiles, dict) or not isinstance(apps, list):
            raise ValueError("Backup needs profiles and apps.")
        for key, data in profiles.items():
            if not str(key).isdigit() or str(int(key)) != key or not 0 <= int(key) < self.count or not valid_bytes(data, self.device.keymap_len):
                raise ValueError("Invalid profile keymap in backup: %s." % key)
            if key in self.config["slotBackups"]:
                raise ValueError("Restore the app slot before importing profile %d." % (int(key) + 1))
        ids = set()
        default_ids = {r["id"] for r in self.config["apps"] if r.get("default")}
        for rule in apps:
            if not isinstance(rule, dict) or not isinstance(rule.get("id"), str) or not rule["id"] or rule["id"] in ids:
                raise ValueError("Invalid or duplicate app id in backup.")
            ids.add(rule["id"])
            default_ids.discard(rule["id"])
            if rule.get("default"):
                default_ids.add(rule["id"])
            if len(default_ids) > 1:
                raise ValueError("Only one default app configuration is allowed.")
            for field in ("name", "appId", "title", "process", "icon"):
                if not isinstance(rule.get(field, ""), str):
                    raise ValueError("Invalid app field: %s." % field)
            if rule.get("title"):
                try:
                    re.compile(rule["title"])
                except re.error as error:
                    raise ValueError("Invalid title pattern: %s" % error)
            for field, length in (("keymap", self.device.keymap_len), ("light", 11), ("rgb", self.device.rgb_len)):
                if field in rule and not valid_bytes(rule[field], length):
                    raise ValueError("Invalid app %s." % field)
            if "light" in rule and rule["light"][2] not in [m["value"] for m in self.device.modes]:
                raise ValueError("Backup lighting mode is not listed by this device layout.")
        if profiles:
            self.editable_pad()
        for key, data in profiles.items():
            self.replace_keymap({"profile": int(key)}, data)
        # Merge by id, preserving rules absent from the backup.
        for rule in apps:
            clean = {k: rule.get(k, "") for k in ("id", "name", "appId", "title", "process", "icon")}
            clean["enabled"] = bool(rule.get("enabled", True))
            clean["default"] = bool(rule.get("default", False))
            clean.update({k: list(rule[k]) for k in ("keymap", "light", "rgb") if k in rule})
            existing = next((r for r in self.config["apps"] if r["id"] == rule["id"]), None)
            if existing is not None:
                if existing is self.app and "keymap" in clean:
                    self.replace_keymap({"app": existing["id"]}, clean["keymap"])
                existing.update(clean)
            else:
                self.config["apps"].append(clean)
        self.save_config()
        self.event = "Imported keymaps."

    # status ------------------------------------------------------------------
    def writes_total(self) -> dict:
        totals = dict(self.config["writes"])
        if self.pad:
            for key, value in self.pad.writes.items():
                totals[key] += value
        return totals

    def status(self) -> dict:
        profiles = []
        for index in range(self.count):
            record = self.record(index) or {}
            profiles.append({
                "index": index,
                "allowed": index in self.allowed(),
                "slot": self.apps_active and index == self.slot,
                # The app slot is reserved for window-aware use once any app rule exists.
                "slotReserved": bool(self.config["apps"]) and self.count > 1 and index == self.slot,
                "hasLight": "light" in record, "hasKeys": "rgb" in record,
                "hasKeymap": str(index) in self.config["keymaps"] or str(index) in self.config["slotBackups"],
                "light": self.device.decode_light(record["light"]) if "light" in record else None,
                "keys": keys_hex(record["rgb"]) if "rgb" in record else None,
            })
        return {
            "version": SCHEMA, "service": True,
            "connected": self.pad is not None, "paused": self.paused,
            "pauseReason": "manual" if self.manual_pause else "",
            "profile": self.profile, "count": self.count, "firmware": self.firmware,
            "allowed": self.config["allowed"], "autoApply": self.config["autoApply"],
            "followPad": self.config["followPad"],
            "nextShortcut": self.config["nextShortcut"], "prevShortcut": self.config["prevShortcut"],
            "device": {
                **self.device.status(),
                "settingsFolder": str(self.device_folder),
                "light": self.device.decode_light(self.device_light) if self.device_light else None,
                "keys": keys_hex(self.device_rgb) if self.device_rgb else None,
            },
            "profiles": profiles,
            "modes": self.device.modes,
            "devices": self.devices(),
            "apps": [{
                "id": r["id"], "name": r["name"], "icon": r.get("icon", ""), "appId": r.get("appId", ""),
                "title": r.get("title", ""), "process": r.get("process", ""), "enabled": r.get("enabled", True),
                "seenTitle": r.get("seenTitle", ""), "seenProcesses": r.get("seenProcesses", []),
                "hasKeymap": "keymap" in r, "hasLight": "light" in r, "hasKeys": "rgb" in r,
                "light": self.device.decode_light(r["light"]) if "light" in r else None,
                "keys": keys_hex(r["rgb"]) if "rgb" in r else None,
                "active": r is self.app, "default": bool(r.get("default")),
            } for r in self.config["apps"]],
            "activeApp": self.app["id"] if self.app else None,
            "lockedApp": self.config.get("lockedApp"),
            "appsEnabled": self.config["appsEnabled"], "appSlot": self.slot,
            "defaultActive": self.default_app() is not None,
            "appDebounceMs": self.config["appDebounceMs"],
            "lastProfile": self.config["lastProfile"],
            "window": self.window, "rulesPaused": self.window_key is not None and self.window_key == self.suspended_key,
            "macroNames": macro_names(self.config),
            "writes": self.writes_total(), "writesSince": self.config["writesSince"],
            "slotBackups": sorted(int(k) for k in self.config["slotBackups"]),
            "foreign": self.foreign, "warning": self.warning,
            "error": self.error, "event": self.event,
        }

    # requests ----------------------------------------------------------------
    def require_unlocked(self) -> None:
        if self.config.get("lockedApp"):
            raise ValueError("Unlock the app in the editor or widget first.")

    def handle(self, request: dict) -> dict:
        op = request.get("op")
        profile = request.get("profile", self.profile)
        if profile is not None:
            profile = clamp(profile, 0, max(self.count - 1, 0))

        if op == "devices":
            pass
        elif op == "use":
            self.use_device(request["id"])
        elif op == "status":
            pass
        elif op in ("macro_get", "macro_read"):
            if op == "macro_read" or self.config.get("macros") is None:
                self.read_macros()
            result = self.status()
            result.update(macros=self.config["macros"], macroArea=self.config["macroArea"])
            return result
        elif op == "macro_write":
            self.write_macros(encode_macros(request["macros"]), request.get("names"))
            return self.handle({"op": "macro_get"})
        elif op in ("macro_set", "macro_clear", "macro_rename"):
            index = clamp(request["index"], 0, 15)
            if op == "macro_rename":
                names = macro_names(self.config)
                names[index] = request["name"]
                self.config["macroNames"] = macro_names({"macroNames": names})
                self.save_config()
                result = self.status()
                result["macros"] = self.config.get("macros")
                return result
            else:
                self.read_macros()
                macros = json.loads(json.dumps(self.config["macros"]))
                macros[index] = [] if op == "macro_clear" else request["actions"]
                self.write_macros(encode_macros(macros))
            return self.handle({"op": "macro_get"})
        elif op == "keymap_get":
            data = self.keymap_get(request)
            result = self.status()
            result["keymap"] = data
            return result
        elif op == "key_set":
            self.key_set(request)
        elif op == "keymap_copy":
            data = self.keymap_get(request["source"])
            if data is None:
                raise ValueError("Source profile has not been read yet; activate it first.")
            self.replace_keymap(request["target"], data)
        elif op == "keymap_export":
            result = self.status()
            result["backup"] = self.export_keymaps()
            return result
        elif op == "keymap_import":
            self.import_keymaps(request["backup"])
        elif op == "export_all":
            result = self.status()
            result["export"] = self.export_document()
            return result
        elif op == "import_all":
            self.require_unlocked()
            self.import_all(request["export"])
            result = self.status()
            result["macros"] = self.config.get("macros")
            return result
        elif op == "keymap_read":
            # Explicitly read any profile, including profiles outside the cycle.
            chosen = clamp(request["profile"], 0, self.count - 1)
            if str(chosen) in self.config["slotBackups"]:
                raise ValueError("Restore the slot keymap first, or select an app.")
            self.select_for_edit(chosen)
            self.cache_keymap()
        elif op == "set_profile":
            self.require_unlocked()
            pad = self.require_pad()
            if request.get("leaveApps") and self.config["appsEnabled"]:
                # Picking a profile from the widget turns window-aware switching off.
                self.config["appsEnabled"] = False
                self.pending = None
                self.save_config()
            if profile not in self.allowed():
                raise ValueError("Profile %d is not in the allowed set." % (profile + 1))
            pad.set_profile(profile)
            self.on_profile(pad.config()["profile"], self.profile)
        elif op == "step":
            self.require_unlocked()
            pad = self.require_pad()
            allowed = self.allowed()
            delta = 1 if int(request.get("delta", 1)) >= 0 else -1
            current = self.profile if self.profile is not None else 0
            target = current
            for _ in range(self.count):
                target = (target + delta) % self.count
                if target in allowed:
                    break
            if target != current:
                pad.set_profile(target)
                self.on_profile(pad.config()["profile"], current)
        elif op == "set_allowed":
            chosen = sorted({clamp(p, 0, self.count - 1) for p in request.get("profiles") or []})
            if chosen == [self.slot] and self.slot_in_use and self.default_app() is None:
                raise ValueError("Only the app slot can stay in the cycle when an enabled Default exists.")
            self.config["allowed"] = chosen
            self.save_config()
            if self.pad and not self.paused and self.profile is not None and self.profile not in self.allowed():
                self.on_profile(self.profile, None)
        elif op == "capture":
            record, _active = self.target(request)
            pad = self.editable_pad()
            actual = pad.config()["profile"]
            light, rgb = pad.light(), pad.rgb()
            if pad.config()["profile"] != actual:
                raise DeviceError("Profile changed while reading lighting; try again.")
            if not self.device.modes:
                raise ValueError("This device has no lighting modes.")
            record.update(light=list(light), rgb=list(rgb))
            self.save_config()
        elif op == "lighting_copy":
            source, _ = self.target(request["source"])
            if not ("light" in source or "rgb" in source):
                raise ValueError("Source has no saved lighting.")
            record, active = self.target(request["target"])
            # Fill both fields so this target never inherits another app's colours.
            lighting = dict(source)
            self.fill_record(lighting)
            record.update({k: list(lighting[k]) for k in ("light", "rgb")})
            self.save_config()
            if active and self.pad and not self.paused:
                self.apply()
        elif op == "set_light":
            if not self.device.modes:
                raise ValueError("This device has no lighting modes.")
            record, active = self.target(request)
            light = list(self.fill_record(dict(record))["light"])
            if "mode" in request:
                mode = int(request["mode"])
                if mode not in [m["value"] for m in self.device.modes]:
                    raise ValueError("Lighting mode is not listed by this device layout.")
                light[2] = mode
            if "brightness" in request:
                light[3] = clamp(request["brightness"], 0, 4)
            if "speed" in request:
                light[4] = clamp(request["speed"], 0, 4)
            if "direction" in request:
                light[5] = clamp(request["direction"], 0, 255)
            if "mono" in request:
                light[6] = 1 if request["mono"] else 0
            if "color" in request:
                h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in parse_hex(request["color"])))
                light[8], light[9], light[10] = round(h * 255), round(s * 255), round(v * 255)
            light[0] = light[0] or 1
            if light[2] == 0:
                light[6] = 0
            self.fill_record(record)
            record["light"] = light
            self.save_config()
            if active and self.pad and not self.paused:
                self.apply()
        elif op == "set_keys":
            if not self.device.modes:
                raise ValueError("This device has no lighting modes.")
            record, active = self.target(request)
            rgb = list(self.fill_record(dict(record))["rgb"])
            if "all" in request:
                request["colors"] = [request["all"]] * self.device.led_slots
            if "colors" in request:
                colors = request["colors"]
                if len(colors) != self.device.led_slots:
                    raise ValueError("Give exactly %d key colours." % self.device.led_slots)
                parsed = [parse_hex(c) for c in colors]
                for key in self.device.layout["keys"]:
                    index = key["index"]
                    rgb[3 * index:3 * index + 3] = parsed[index]
            else:
                key = clamp(request["key"], 0, self.device.led_slots - 1)
                if key not in {k["index"] for k in self.device.layout["keys"]}:
                    raise ValueError("LED slot is not named by this layout.")
                rgb[key * 3:key * 3 + 3] = parse_hex(request["color"])
            self.fill_record(record)
            record["rgb"] = rgb
            self.save_config()
            if active and self.pad and not self.paused:
                self.apply()
        elif op == "apply":
            record, active = self.target(request)
            if not active:
                raise ValueError("Only the active profile or app can be applied.")
            if not self.apply():
                raise ValueError("Nothing saved to apply.")
        elif op == "copy_to_all":
            source, _active = self.target(request)
            if not ("light" in source or "rgb" in source):
                raise ValueError("Nothing saved to copy.")
            lighting = {k: list(source[k]) for k in ("light", "rgb") if k in source}
            for index in range(self.count):
                self.config["profiles"][str(index)] = json.loads(json.dumps(lighting))
            for rule in self.config["apps"]:
                rule.update(json.loads(json.dumps(lighting)))
            self.save_config()
        elif op == "forget":
            record, _active = self.target(request)
            record.pop("light", None)
            record.pop("rgb", None)
            if not request.get("app") and "profile" not in request and self.app is None:
                self.config["profiles"].pop(str(self.profile), None)
            elif "profile" in request:
                self.config["profiles"].pop(str(request["profile"]), None)
            self.save_config()
        # ---- window-aware switching
        elif op == "app_lock":
            app_id = request.get("app")
            if app_id:
                self.require_unlocked()
                rule = self.find_app(app_id)
                self.editable_pad()
                self.switch_context(rule)
                # Testing must apply the app's lighting even when auto-apply is off.
                if not self.config["autoApply"]:
                    self.apply()
                self.config["lockedApp"] = app_id
            else:
                self.config["lockedApp"] = None
                self.pending = None
                self.suspended_key = None
            self.save_config()
            if not app_id and self.pad and not self.paused:
                self.switch_context(self.match_window() if self.apps_active else None)
        elif op == "context":
            window = request.get("window") or {}
            self.window = {k: window.get(k, "") for k in ("appId", "name", "title", "pid", "launcher")}
            key = (str(self.window["appId"]), int(self.window["pid"] or 0))
            if key != self.window_key:
                self.window_key = key
                if self.suspended_key is not None and key != self.suspended_key:
                    self.suspended_key = None
            self.evaluate()
        elif op == "apps_enter":
            # Turn window-aware switching on and load the matching app right away.
            if not any(r.get("enabled", True) for r in self.config["apps"]):
                raise ValueError("Add an app rule (or Default) in the editor first.")
            if not self.config["appsEnabled"]:
                self.config["appsEnabled"] = True
                self.save_config()
            self.editable_pad()
            self.enter_apps()
        elif op == "app_activate_default":
            rule = self.default_app()
            if rule is None or not self.config["appsEnabled"]:
                raise ValueError("No enabled default app configuration.")
            self.editable_pad()
            self.switch_context(rule)
            self.suspended_key = self.window_key
        elif op in ("app_add", "app_add_default"):
            is_default = op == "app_add_default"
            if is_default and any(r.get("default") for r in self.config["apps"]):
                raise ValueError("A default app configuration already exists.")
            window = request.get("window") or self.window
            if is_default:
                window = {"appId": "", "name": "Default"}
            if not is_default and (not window or not window.get("appId")):
                raise ValueError("No window to add.")
            pid = int(window.get("pid") or 0)
            rule = {
                "id": os.urandom(4).hex(), "name": window.get("name") or window["appId"],
                "icon": desktop_icon(window["appId"], window.get("launcher", "")),
                "appId": window["appId"], "title": "", "process": "", "enabled": True, "default": is_default,
                "seenTitle": window.get("title", ""),
                "seenProcesses": [n for n in descendant_names(pid) if n.lower() not in SHELLS][:8],
            }
            # Start as a copy of what is active now: same keymap and lighting.
            if self.pad and not self.paused and self.profile is not None:
                rule["keymap"] = self.pad.keymap()
            if "keymap" not in rule:
                cached = self.keymap_get({"app": self.app["id"]}) if self.app else self.config["keymaps"].get(str(self.profile if self.profile is not None else self.fallback_profile()))
                if cached:
                    rule["keymap"] = list(cached)
                elif is_default:
                    raise ValueError("Read a profile from the connected pad before adding Default.")
            lighting = dict(self.context_record() or {})
            self.fill_record(lighting)
            for key in ("light", "rgb"):
                if key in lighting:
                    rule[key] = list(lighting[key])
            source = self.context_name()
            self.config["apps"].append(rule)
            self.save_config()
            self.event = "Added %s (keymap and lighting copied from %s)." % (rule["name"], source)
            self.evaluate()
        elif op == "app_update":
            rule = self.find_app(request.get("id"))
            for key in APP_FIELDS:
                if key in (request.get("fields") or {}):
                    value = request["fields"][key]
                    if key == "enabled":
                        value = bool(value)
                    else:
                        value = str(value).strip()
                    if key == "icon" and not value:
                        # Empty resets to the icon of the app's .desktop file.
                        value = desktop_icon(rule["appId"]) if rule.get("appId") else "application-x-executable"
                    if key == "title" and value:
                        try:
                            re.compile(value)
                        except re.error as error:
                            raise ValueError("Title pattern is not a valid regular expression: %s" % error)
                    rule[key] = value
            self.save_config()
            self.pending = None
            self.evaluate()
        elif op == "app_delete":
            rule = self.find_app(request.get("id"))
            if rule["id"] == self.config.get("lockedApp"):
                self.require_unlocked()
            self.config["apps"].remove(rule)
            self.save_config()
            self.pending = None
            self.evaluate()
        elif op == "app_move":
            rule = self.find_app(request.get("id"))
            apps = self.config["apps"]
            index = apps.index(rule)
            target = max(0, min(len(apps) - 1, index + (1 if int(request.get("delta", 1)) > 0 else -1)))
            apps.insert(target, apps.pop(index))
            self.save_config()
            self.evaluate()
        elif op == "app_keymap":
            # Copy the keymap of the profile that is active now (switch to it first).
            rule = self.find_app(request.get("id"))
            pad = self.require_pad()
            if self.profile is None:
                raise DeviceError("No active profile.")
            if self.app is not None and rule is not self.app:
                raise ValueError("Switch to the profile you want to copy first (an app keymap is loaded now).")
            rule["keymap"] = pad.keymap()
            self.save_config()
            self.event = "Copied profile %d's keymap to %s." % (self.profile + 1, rule["name"])
        elif op == "slot_restore":
            self.require_unlocked()
            # Put the slot profile's original keymap back and stay on that profile.
            slot = clamp(request.get("profile", self.slot), 0, self.count - 1)
            backup = self.config["slotBackups"].get(str(slot))
            if not backup:
                raise ValueError("No saved keymap for profile %d." % (slot + 1))
            pad = self.editable_pad()
            self.app = None
            if self.window_key is not None:
                self.suspended_key = self.window_key
            if self.profile != slot:
                pad.set_profile(slot)
                self.profile = slot
                self.schedule_refresh(slot)
            if pad.config()["profile"] != slot:
                raise DeviceError("Could not switch to profile %d." % (slot + 1))
            if pad.keymap() != backup:
                pad.set_keymap(backup)
            self.slot_keymap = None
            self.config["keymaps"][str(slot)] = list(backup)
            del self.config["slotBackups"][str(slot)]
            self.save_config()
            self.event = "Restored profile %d's own keymap." % (slot + 1)
        elif op == "reset_writes":
            self.collect_writes()
            self.config["writes"] = {k: 0 for k in DEFAULTS["writes"]}
            self.config["writesSince"] = time.strftime("%Y-%m-%d")
            self.save_config()
        elif op == "set_option":
            for key, value in (request.get("options") or {}).items():
                if key in ("autoApply", "followPad", "appsEnabled"):
                    self.config[key] = bool(value)
                    if key == "appsEnabled":
                        self.pending = None
                        if value:
                            self.suspended_key = None   # switching it on means "use the rules now"
                elif key == "appSlot":
                    self.config[key] = clamp(value, 0, max(self.count - 1, 0))
                    self.slot_keymap = None
                    if self.app is not None:
                        self.app = None
                        self.pending = None
                elif key == "appDebounceMs":
                    self.config[key] = clamp(value, 0, 5000)
                elif key in ("nextShortcut", "prevShortcut"):
                    self.config[key] = str(value)
                elif key == "pollMs":
                    self.config[key] = clamp(value, 100, 5000)
                elif key in ("indicatorBase", "indicatorPerBlink"):
                    value = float(value)
                    if not 0 <= value <= 5:
                        raise ValueError("%s must be between 0 and 5 seconds." % key)
                    self.config[key] = value
                else:
                    raise ValueError("Unknown option %r." % key)
            self.save_config()
        elif op == "pause":
            self.manual_pause = bool(request.get("paused", True))
            if self.manual_pause:
                self.disconnect()
                self.event = "Paused."
            else:
                self.next_connect = 0
                self.event = "Resumed."
        else:
            raise ValueError("Unknown request %r." % op)
        return self.status()

    # main loop ---------------------------------------------------------------
    def serve(self) -> None:
        try:
            os.unlink(SOCKET_PATH)
        except FileNotFoundError:
            pass
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(SOCKET_PATH)
        os.chmod(SOCKET_PATH, 0o600)
        server.listen(8)
        server.setblocking(False)
        selector = selectors.DefaultSelector()
        selector.register(server, selectors.EVENT_READ)
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "running", False))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "running", False))
        try:
            while self.running:
                timeout = max(0.0, self.next_poll - time.monotonic())
                for _key, _mask in selector.select(timeout):
                    try:
                        client, _ = server.accept()
                    except BlockingIOError:
                        continue
                    with client:
                        self.answer(client)
                if time.monotonic() >= self.next_poll:
                    self.next_poll = time.monotonic() + self.config["pollMs"] / 1000
                    try:
                        self.poll()
                    except Exception as error:  # never let one bad poll stop the service
                        self.disconnect("Unexpected error: %s" % error)
                        print("poll failed: %r" % error, file=sys.stderr)
        finally:
            self.disconnect()
            self.save_config()
            selector.close()
            server.close()
            try:
                os.unlink(SOCKET_PATH)
            except FileNotFoundError:
                pass

    def answer(self, client: socket.socket) -> None:
        client.settimeout(2)
        data = b""
        try:
            while not data.endswith(b"\n") and len(data) < 4 * 1024 * 1024:
                chunk = client.recv(4096)
                if not chunk:
                    break
                data += chunk
            request = json.loads(data or b"{}")
            try:
                reply = {"ok": True, "status": self.handle(request)}
            except (DeviceError, OSError) as error:
                if isinstance(error, OSError) and self.pad:
                    self.disconnect("Keypad disconnected: %s" % error)
                reply = {"ok": False, "error": str(error), "status": self.status()}
            except (ValueError, KeyError, TypeError) as error:
                reply = {"ok": False, "error": str(error), "status": self.status()}
            client.sendall(json.dumps(reply).encode() + b"\n")
        except (OSError, ValueError) as error:
            print("Bad client request: %s" % error, file=sys.stderr)


# --------------------------------------------------------------------------- client

def call(request: dict) -> dict:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(15)
    try:
        client.connect(SOCKET_PATH)
        client.sendall(json.dumps(request).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = client.recv(65536)
            if not chunk:
                break
            data += chunk
    finally:
        client.close()
    return json.loads(data)


# KDE global shortcuts ------------------------------------------------------------

QT_MODIFIERS = {"shift": 0x02000000, "ctrl": 0x04000000, "alt": 0x08000000, "meta": 0x10000000, "num": 0x20000000}
QT_KEYS = {
    "esc": 0x01000000, "escape": 0x01000000, "tab": 0x01000001, "backspace": 0x01000003,
    "return": 0x01000004, "enter": 0x01000005, "ins": 0x01000006, "insert": 0x01000006,
    "del": 0x01000007, "delete": 0x01000007, "pause": 0x01000008, "print": 0x01000009,
    "home": 0x01000010, "end": 0x01000011, "left": 0x01000012, "up": 0x01000013,
    "right": 0x01000014, "down": 0x01000015, "pgup": 0x01000016, "pgdown": 0x01000017,
    "space": 0x20, "volume down": 0x01000070, "volume mute": 0x01000071, "volume up": 0x01000072,
    "media play": 0x01000080, "media stop": 0x01000081, "media previous": 0x01000082,
    "media next": 0x01000083, "media play/pause": 0x01000080,
}
SHORTCUTS = {"next": "Keypad: next profile", "prev": "Keypad: previous profile"}


def qt_key(text: str) -> int:
    """Qt key code for a portable key sequence such as 'Ctrl+Alt+Shift+F12'."""
    chord = text.split(",")[0].strip()
    parts = chord.split("+")
    if chord.endswith("++"):           # the "+" key itself
        parts = parts[:-2] + ["+"]
    code = 0
    for name in parts[:-1]:
        if name.strip().lower() not in QT_MODIFIERS:
            raise ValueError("Unsupported modifier %r in %r." % (name, text))
        code |= QT_MODIFIERS[name.strip().lower()]
    key = parts[-1].strip()
    lower = key.lower()
    if lower in QT_KEYS:
        return code | QT_KEYS[lower]
    if lower.startswith("f") and lower[1:].isdigit() and 1 <= int(lower[1:]) <= 35:
        return code | (0x01000030 + int(lower[1:]) - 1)
    if len(key) == 1:
        return code | ord(key.upper())
    raise ValueError("Unsupported key %r in %r." % (key, text))


def set_shortcut(action: str, sequence: str) -> None:
    """Register `sdcx-keypad <action>` as a KDE command shortcut (empty sequence clears it)."""
    name = SHORTCUTS[action]
    desktop = "net.local.sdcx-keypad-%s.desktop" % action
    apps = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "applications")
    os.makedirs(apps, exist_ok=True)
    with open(os.path.join(apps, desktop), "w") as f:
        f.write("[Desktop Entry]\nExec=%s %s\nName=%s\nNoDisplay=true\nStartupNotify=false\n"
                "Type=Application\nX-KDE-GlobalAccel-CommandShortcut=true\n"
                % (os.path.expanduser("~/.local/bin/sdcx-keypad"), action, name))
    keys = "[%d]" % qt_key(sequence) if sequence.strip() else "@ai []"
    action_id = "['%s', '_launch', '%s', '%s']" % (desktop, name, name)
    for method, args in (("doRegister", [action_id]), ("setForeignShortcut", [action_id, keys])):
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.kde.kglobalaccel", "--object-path",
                        "/kglobalaccel", "--method", "org.kde.KGlobalAccel." + method, *args],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=10)


def profile_list(text: str) -> list[int]:
    if text.strip().lower() in ("", "all"):
        return []
    return [int(part) - 1 for part in text.replace(" ", "").split(",") if part]


def human(status: dict) -> str:
    if not status.get("service"):
        return "Service not running: %s" % status.get("error", "")
    lines = []
    if status["connected"] and status["profile"] is not None:
        lines.append("Profile %d of %d (firmware %s)" % (status["profile"] + 1, status["count"], status["firmware"]))
    else:
        lines.append("Keypad: %s" % ("paused" if status["paused"] else status["error"] or "not connected"))
    allowed = [p["index"] + 1 for p in status["profiles"] if p["allowed"]]
    lines.append("Cycle: profiles %s" % ", ".join(map(str, allowed)))
    for p in status["profiles"]:
        light = p["light"]
        desc = ("%s, brightness %d, speed %d, %s" % (light["modeName"], light["brightness"], light["speed"], light["color"])
                if light else "not saved")
        lines.append("  %d: %s%s" % (p["index"] + 1, desc, " + key colours" if p["hasKeys"] else ""))
    if status.get("apps"):
        lines.append("Apps (window-aware %s, slot = profile %d):" % ("on" if status["appsEnabled"] else "off", status["appSlot"] + 1))
        for a in status["apps"]:
            cond = [a["appId"]] + (["title ~ %s" % a["title"]] if a["title"] else []) + (["running %s" % a["process"]] if a["process"] else [])
            lines.append("  %s%s [%s] %s%s" % ("* " if a["active"] else "  ", a["name"], a["id"], " + ".join(cond),
                                              "" if a["enabled"] else " (disabled)"))
    w = status.get("writes") or {}
    lines.append("Writes since %s: key %d, keymap %d, lighting %d, key colours %d, profile %d, macros %d" % (
        status.get("writesSince", "?"), w.get("key", 0), w.get("keymap", 0), w.get("light", 0), w.get("rgb", 0), w.get("profile", 0), w.get("macro", 0)))
    if status["event"]:
        lines.append(status["event"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sdcx-keypad", description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", action="store_true", help="print the daemon status as JSON")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("daemon", help="run the background service")
    for command in ("status", "devices"):
        p = sub.add_parser(command)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p = sub.add_parser("use", help="select a connected device by vvvv_pppp")
    p.add_argument("id")
    p = sub.add_parser("profile", help="switch to profile N (1-based)")
    p.add_argument("number", type=int)
    p.add_argument("--leave-apps", action="store_true", help="also turn window-aware switching off")
    sub.add_parser("apps-enter", help="turn window-aware switching on and load the matching app now")
    p = sub.add_parser("app-lock", help="lock to an app; omit --id to unlock")
    p.add_argument("--id")
    p = sub.add_parser("export-all", help="export everything for the active device to a .tar.gz")
    p.add_argument("file")
    p = sub.add_parser("import-all", help="replace the active device's data with an export (.tar.gz)")
    p.add_argument("file")
    sub.add_parser("next")
    sub.add_parser("prev")
    sub.add_parser("default", help="activate the default app configuration")
    p = sub.add_parser("allow", help="profiles in the cycle, e.g. 1,2,3 or 'all'")
    p.add_argument("profiles")
    p = sub.add_parser("capture", help="save the keypad's current lighting to the active profile")
    p = sub.add_parser("light", help="edit a profile's or app's lighting")
    p.add_argument("--profile", type=int, help="1-based; default: active")
    p.add_argument("--app", help="app rule id")
    p.add_argument("--mode", type=int, help="mode value from status.device.modes")
    p.add_argument("--brightness", type=int)
    p.add_argument("--speed", type=int)
    p.add_argument("--direction", type=int)
    p.add_argument("--mono", type=int, choices=(0, 1))
    p.add_argument("--color")
    p = sub.add_parser("keys", help="set key colours: --all #RRGGBB, or --key N --color #RRGGBB")
    p.add_argument("--profile", type=int)
    p.add_argument("--app")
    p.add_argument("--all")
    p.add_argument("--colors", help="one comma-separated #RRGGBB value per LED slot")
    p.add_argument("--key", type=int, help="1-based LED slot")
    p.add_argument("--color")
    p = sub.add_parser("apply")
    p.add_argument("--profile", type=int)
    p.add_argument("--app")
    p = sub.add_parser("copy-to-all", help="copy saved lighting to every profile and app")
    p.add_argument("--profile", type=int)
    p.add_argument("--app")
    p = sub.add_parser("forget", help="delete saved lighting")
    p.add_argument("--profile", type=int)
    p.add_argument("--app")
    p = sub.add_parser("context", help="(widget) report the focused window as JSON")
    p.add_argument("window")
    p = sub.add_parser("app", help="app rules: add, set, delete, up, down, keymap")
    p.add_argument("action", choices=("add", "set", "delete", "up", "down", "keymap"))
    p.add_argument("--id")
    p.add_argument("--window", help="(add) window JSON; default: the focused window")
    p.add_argument("--name")
    p.add_argument("--app-id")
    p.add_argument("--title", help="regular expression the window title must contain ('' = any)")
    p.add_argument("--process", help="program that must run in the window, e.g. claude ('' = any)")
    p.add_argument("--icon", help="icon name or image path ('' = the app's own icon)")
    p.add_argument("--enabled", type=int, choices=(0, 1))
    # "app keymap --id X" copies the keymap of the profile that is active now.
    sub.add_parser("reset-writes", help="zero the write counters")
    p = sub.add_parser("slot-restore", help="write back the app slot profile's original keymap")
    p.add_argument("--profile", type=int, help="1-based; default: the current app slot")
    p = sub.add_parser("option")
    p.add_argument("name", choices=("autoApply", "followPad", "pollMs", "nextShortcut", "prevShortcut",
                                    "indicatorBase", "indicatorPerBlink", "appsEnabled", "appSlot", "appDebounceMs"))
    p.add_argument("value")
    sub.add_parser("pause")
    sub.add_parser("resume")
    p = sub.add_parser("shortcut", help="set the KDE shortcut for next/prev, e.g. 'Ctrl+Alt+Shift+F12' ('' clears)")
    p.add_argument("action", choices=("next", "prev"))
    p.add_argument("sequence")
    p = sub.add_parser("key", help="edit one binding (1-based slot)")
    p.add_argument("--profile", type=int)
    p.add_argument("--app")
    p.add_argument("--slot", type=int, required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--shortcut")
    group.add_argument("--media", choices=list(MEDIA))
    group.add_argument("--mouse", choices=list(MOUSE))
    group.add_argument("--system", choices=list(SYSTEM))
    group.add_argument("--wheel", choices=("up", "down"))
    group.add_argument("--disabled", action="store_true")
    group.add_argument("--profile-switch", action="store_true")
    p = sub.add_parser("macro", help="edit shared macros (zero-based slots M0-M15)")
    p.add_argument("action", choices=("list", "show", "set", "clear", "rename"))
    p.add_argument("index", type=int, nargs="?")
    p.add_argument("value", nargs="?", help="JSON action-list file for set; name for rename")
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p = sub.add_parser("keymap", help="read, copy, export or import keymaps")
    p.add_argument("action", choices=("get", "read", "copy", "export", "import"))
    p.add_argument("--profile", type=int)
    p.add_argument("--app")
    p.add_argument("--from-profile", type=int)
    p.add_argument("--from-app")
    p.add_argument("--file")
    args = parser.parse_args(argv)
    if getattr(args, "profile", None) is not None and getattr(args, "app", None):
        parser.error("choose --profile or --app")
    if getattr(args, "from_profile", None) is not None and getattr(args, "from_app", None):
        parser.error("choose --from-profile or --from-app")
    if args.cmd == "keymap" and args.action == "read" and (args.profile is None or args.app):
        parser.error("keymap read needs --profile")

    if args.cmd == "daemon":
        Daemon().serve()
        return 0

    def zero(n):
        return None if n is None else n - 1

    def with_profile(request: dict) -> dict:
        if getattr(args, "profile", None) is not None:
            request["profile"] = zero(args.profile)
        if getattr(args, "app", None):
            request["app"] = args.app
        return request

    cmd = args.cmd or "status"
    shortcut_update = None
    if cmd == "shortcut":
        try:
            set_shortcut(args.action, args.sequence)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            detail = getattr(error, "stderr", "") or str(error)
            print("Error: %s" % detail.strip(), file=sys.stderr)
            return 1
        shortcut_update = {args.action + "Shortcut": args.sequence}
        cmd = "status"
    if cmd == "status":
        request = {"op": "set_option", "options": shortcut_update} if shortcut_update else {"op": "status"}
    elif cmd == "devices":
        request = {"op": "devices"}
    elif cmd == "use":
        request = {"op": "use", "id": args.id}
    elif cmd == "default":
        request = {"op": "app_activate_default"}
    elif cmd == "profile":
        request = {"op": "set_profile", "profile": args.number - 1, "leaveApps": args.leave_apps}
    elif cmd == "apps-enter":
        request = {"op": "apps_enter"}
    elif cmd == "export-all":
        request = {"op": "export_all"}
    elif cmd == "import-all":
        try:
            with open(args.file, "rb") as stream:
                request = {"op": "import_all", "export": read_archive(stream.read(ARCHIVE_LIMIT + 1))}
        except (OSError, ValueError) as error:
            parser.error(str(error))
    elif cmd in ("next", "prev"):
        request = {"op": "step", "delta": 1 if cmd == "next" else -1}
    elif cmd == "allow":
        request = {"op": "set_allowed", "profiles": profile_list(args.profiles)}
    elif cmd == "capture":
        request = {"op": "capture"}
    elif cmd == "light":
        request = with_profile({"op": "set_light"})
        for name in ("mode", "brightness", "speed", "direction", "mono", "color"):
            if getattr(args, name) is not None:
                request[name] = getattr(args, name)
    elif cmd == "keys":
        request = with_profile({"op": "set_keys"})
        if args.all:
            request["all"] = args.all
        elif args.colors:
            request["colors"] = args.colors.split(",")
        elif args.key and args.color:
            request.update(key=args.key - 1, color=args.color)
        else:
            parser.error("keys needs --all, --colors or --key with --color")
    elif cmd in ("apply", "copy-to-all", "forget"):
        request = with_profile({"op": cmd.replace("-", "_")})
    elif cmd == "app-lock":
        request = {"op": "app_lock", "app": args.id}
    elif cmd == "context":
        request = {"op": "context", "window": json.loads(args.window)}
    elif cmd == "app":
        if args.action == "add":
            request = {"op": "app_add"}
            if args.window:
                request["window"] = json.loads(args.window)
        elif not args.id:
            parser.error("app %s needs --id" % args.action)
        elif args.action == "set":
            fields = {"name": args.name, "appId": args.app_id, "title": args.title, "process": args.process,
                      "icon": args.icon, "enabled": args.enabled}
            request = {"op": "app_update", "id": args.id, "fields": {k: v for k, v in fields.items() if v is not None}}
        elif args.action == "delete":
            request = {"op": "app_delete", "id": args.id}
        elif args.action in ("up", "down"):
            request = {"op": "app_move", "id": args.id, "delta": -1 if args.action == "up" else 1}
        else:
            request = {"op": "app_keymap", "id": args.id}
    elif cmd == "reset-writes":
        request = {"op": "reset_writes"}
    elif cmd == "slot-restore":
        request = with_profile({"op": "slot_restore"})
    elif cmd == "option":
        value = args.value
        if args.name in ("autoApply", "followPad", "appsEnabled"):
            value = value.lower() in ("1", "true", "on", "yes")
        elif args.name in ("pollMs", "appDebounceMs"):
            value = int(value)
        elif args.name == "appSlot":
            value = int(value) - 1
        elif args.name in ("indicatorBase", "indicatorPerBlink"):
            value = float(value)
        request = {"op": "set_option", "options": {args.name: value}}
    elif cmd in ("pause", "resume"):
        request = {"op": "pause", "paused": cmd == "pause"}
    elif cmd == "key":
        try:
            kind = next(k for k in ("shortcut", "media", "mouse", "system", "wheel", "disabled", "profile_switch") if getattr(args, k) is not None and getattr(args, k) is not False)
            request = with_profile({"op": "key_set", "slot": args.slot - 1,
                                    "binding": encode_binding(kind, getattr(args, kind))})
        except ValueError as error:
            parser.error(str(error))
    elif cmd == "macro":
        if args.action != "list" and args.index is None:
            parser.error("macro %s needs a slot (0-15)" % args.action)
        if args.index is not None and not 0 <= args.index < 16:
            parser.error("macro slot must be 0-15")
        request = {"op": "macro_get" if args.action in ("list", "show") else "macro_" + args.action,
                   "index": args.index}
        if args.action in ("set", "rename"):
            if not args.value:
                parser.error("macro %s needs a file/name" % args.action)
            try:
                if args.action == "set":
                    request["actions"] = json.loads(Path(args.value).read_text())
                else:
                    request["name"] = args.value
            except (OSError, ValueError) as error:
                parser.error(str(error))
    elif cmd == "keymap":
        request = with_profile({"op": "keymap_" + args.action})
        if args.action == "copy":
            if not (args.from_app or args.from_profile):
                parser.error("copy needs --from-profile or --from-app")
            if not (args.app or args.profile):
                parser.error("copy needs --profile or --app as destination")
            request = {"op": "keymap_copy", "source": {"app": args.from_app} if args.from_app else {"profile": args.from_profile - 1},
                       "target": {"app": args.app} if args.app else {"profile": args.profile - 1}}
        if args.action in ("export", "import") and not args.file:
            parser.error("export/import needs --file")
        if args.action == "import":
            try:
                with open(args.file) as stream:
                    request["backup"] = json.load(stream)
            except (OSError, ValueError) as error:
                parser.error(str(error))
    else:
        parser.error("unknown command")

    try:
        reply = call(request)
    except (OSError, ValueError) as error:
        status = {"version": SCHEMA, "service": False,
                  "error": "The sdcx-keypad service is not running (%s)." % error}
        print(json.dumps(status) if args.json else human(status))
        return 0 if cmd == "status" else 3

    status = reply.get("status") or {}
    if reply.get("ok") and cmd == "export-all":
        try:
            with open(args.file, "wb") as stream:
                stream.write(write_archive(status.pop("export")))
        except OSError as error:
            print("Error: %s" % error, file=sys.stderr)
            return 1
    if reply.get("ok") and cmd == "keymap":
        if args.action == "export":
            try:
                with open(args.file, "w") as stream:
                    json.dump(status["backup"], stream, indent=2)
            except OSError as error:
                print("Error: %s" % error, file=sys.stderr)
                return 1
        elif args.action == "get" and not args.json:
            print(json.dumps(status.get("keymap")))
            return 0
    if args.json:
        if not reply.get("ok"):
            status["requestError"] = reply.get("error", "")
        print(json.dumps(status))
    elif cmd == "macro" and reply.get("ok"):
        macros, names = status.get("macros"), status["macroNames"]
        if args.action == "rename":
            print("M%d · %s" % (args.index, names[args.index]))
        elif args.action == "show":
            print(json.dumps(macros[args.index], indent=2))
        else:
            for index in range(16):
                print("M%d · %s: %d actions" % (index, names[index], len(macros[index])))
    elif cmd == "devices":
        for device in status.get("devices", []):
            print("%s  %s  %s%s" % (device["id"], device["name"], "connected" if device["connected"] else "known", " (active)" if device["active"] else ""))
    else:
        print(human(status))
    if not reply.get("ok"):
        print("Error: %s" % reply.get("error"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
