#!/usr/bin/env python3
"""SDCX HCY-K012 keypad manager (USB 0816:2473).

One file, Python standard library only:

* ``daemon``  - background service (systemd --user). Owns the keypad's vendor
  HID interface, watches the active profile, keeps a lighting record and a
  per-key colour palette for every profile, enforces the allowed-profile cycle,
  and runs the local web configurator on demand.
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
import json
import os
import select
import selectors
import signal
import socket
import subprocess
import sys
import time

VENDOR_ID, PRODUCT_ID = 0x0816, 0x2473
HID_ID = "HID_ID=0003:%08X:%08X" % (VENDOR_ID, PRODUCT_ID)
KEYS = 12                      # keys with LEDs (layout indices 0-11)
RGB_LEN = KEYS * 3
MODES = ["Off", "Static", "Breath", "Trigger", "Spectrum", "User light"]
SCHEMA = 1

CMD_CONFIG, CMD_LIGHT_GET, CMD_LIGHT_SET = 5, 10, 11
CMD_RGB_GET, CMD_RGB_SET, CMD_PROFILE_SET = 19, 20, 251
LIGHT_NOTIFY = 250             # unsolicited "AA FA" report: lighting changed on the pad

RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
SOCKET_PATH = os.path.join(RUNTIME_DIR, "sdcx-keypad.sock")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "sdcx-keypad")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DEFAULT_SITE = "/home/latif/Development/Websites/SDCX_OFFLINE/sdcx-offline"
DEFAULTS = {
    "version": SCHEMA,
    "allowed": [],             # zero-based profiles in the cycle; empty = all
    "autoApply": True,         # apply a profile's saved lighting when it becomes active
    "followPad": True,         # lighting changed on the pad itself is saved to the active profile
    "pollMs": 300,
    "port": 8767,
    "siteDir": DEFAULT_SITE,
    "chromeCommand": "flatpak run com.google.Chrome",
    "lastCount": 6,
    # The firmware blinks key 1 once per profile number after a switch and leaves it
    # black afterwards; lighting is re-sent once the blinking should be over.
    "indicatorBase": 0.6,      # seconds
    "indicatorPerBlink": 0.55,  # seconds per blink
    "profiles": {},            # "0": {"light": [11 bytes], "rgb": [36 bytes]}
}


class DeviceError(Exception):
    pass


# --------------------------------------------------------------------------- device

def find_node() -> str | None:
    """hidraw node of the keypad's vendor-defined (usage page 0xFF00) interface."""
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(path + "/device/uevent") as f:
                uevent = f.read()
            with open(path + "/device/report_descriptor", "rb") as f:
                descriptor = f.read()
        except OSError:
            continue
        if HID_ID in uevent.upper() and descriptor.startswith(b"\x06\x00\xff"):
            return "/dev/" + os.path.basename(path)
    return None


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

    def __init__(self, path: str):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.notified = False
        self.foreign_at = 0.0     # last time we saw a reply we did not ask for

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

    def command(self, *data: int, timeout: float = 1.0) -> bytes:
        self.drain()
        packet = bytes([0, 6, *data])
        os.write(self.fd, packet + bytes(65 - len(packet)))
        deadline = time.monotonic() + timeout
        while True:
            report = self._read(deadline - time.monotonic())
            if report is None:
                raise DeviceError("The keypad did not answer command %d." % data[0])
            if len(report) > 1 and report[0] == 0xAA and report[1] == data[0]:
                return report
            self._note(report)

    def config(self) -> dict:
        r = self.command(CMD_CONFIG)
        count, profile = r[15], r[16]
        if not 1 <= count <= 16 or profile >= count:
            raise DeviceError("Invalid profile status from keypad (%d of %d)." % (profile, count))
        return {"firmware": r[9] | r[10] << 8, "count": count, "profile": profile}

    def light(self) -> list[int]:
        return list(self.command(CMD_LIGHT_GET)[5:16])

    def set_light(self, record: list[int]) -> None:
        self.command(CMD_LIGHT_SET, 11, 0, 0, *record)

    def rgb(self) -> list[int]:
        return list(self.command(CMD_RGB_GET, 58, 0, 0)[8:8 + RGB_LEN])

    def set_rgb(self, rgb: list[int]) -> None:
        self.command(CMD_RGB_SET, RGB_LEN, 0, 0, 0, 0, 0, *rgb)
        if self.rgb() == rgb:
            return
        # Fall back to the vendor app's one-key-at-a-time write.
        for key in range(KEYS):
            offset = key * 3
            self.command(CMD_RGB_SET, 3, offset & 255, offset >> 8, 0, 0, 0, *rgb[offset:offset + 3])
        if self.rgb() != rgb:
            raise DeviceError("Key colours did not verify after writing.")

    def set_profile(self, profile: int) -> None:
        self.command(CMD_PROFILE_SET, profile)


# --------------------------------------------------------------------------- helpers

def valid_bytes(value, length: int) -> bool:
    return isinstance(value, list) and len(value) == length and all(isinstance(b, int) and 0 <= b <= 255 for b in value)


def decode_light(record: list[int]) -> dict:
    r, g, b = colorsys.hsv_to_rgb(record[8] / 255, record[9] / 255, record[10] / 255)
    return {
        "mode": record[2], "modeName": MODES[record[2]] if record[2] < len(MODES) else "Mode %d" % record[2],
        "brightness": record[3], "speed": record[4], "direction": record[5], "mono": bool(record[6]),
        "color": "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255)),
    }


def keys_hex(rgb: list[int]) -> list[str]:
    return ["#%02x%02x%02x" % tuple(rgb[i:i + 3]) for i in range(0, RGB_LEN, 3)]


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


# --------------------------------------------------------------------------- daemon

class Daemon:
    def __init__(self):
        self.config = self.load_config()
        self.pad: Keypad | None = None
        self.profile: int | None = None
        self.count: int = self.config["lastCount"]
        self.firmware: int | None = None
        self.device_light: list[int] | None = None
        self.device_rgb: list[int] | None = None
        self.manual_pause = False
        self.web: subprocess.Popen | None = None
        self.error = ""
        self.event = ""
        self.next_poll = 0.0
        self.next_connect = 0.0
        self.ignore_notify_until = 0.0
        self.failures = 0
        self.after_web = False
        self.refresh_times: list[float] = []   # when to re-send lighting after a switch
        self.foreign = ""          # who else is using the keypad, if anyone
        self.warning = ""
        self.foreign_checked = 0.0
        self.running = True

    # config ------------------------------------------------------------------
    @staticmethod
    def load_config() -> dict:
        config = json.loads(json.dumps(DEFAULTS))
        try:
            with open(CONFIG_PATH) as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                config.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            print("Ignoring unreadable %s: %s" % (CONFIG_PATH, error), file=sys.stderr)
        profiles = {}
        for key, record in (config.get("profiles") or {}).items():
            if str(key).isdigit() and isinstance(record, dict):
                clean = {}
                if valid_bytes(record.get("light"), 11):
                    clean["light"] = record["light"]
                if valid_bytes(record.get("rgb"), RGB_LEN):
                    clean["rgb"] = record["rgb"]
                if clean:
                    profiles[str(int(key))] = clean
        config["profiles"] = profiles
        config["allowed"] = sorted({int(p) for p in config.get("allowed") or [] if isinstance(p, int) and 0 <= p < 16})
        return config

    def save_config(self) -> None:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        temp = CONFIG_PATH + ".tmp"
        with open(temp, "w") as f:
            json.dump(self.config, f, indent=1)
        os.replace(temp, CONFIG_PATH)

    def record(self, profile: int, create: bool = False) -> dict | None:
        records = self.config["profiles"]
        if create and str(profile) not in records:
            records[str(profile)] = {}
        return records.get(str(profile))

    # state -------------------------------------------------------------------
    @property
    def web_running(self) -> bool:
        return self.web is not None and self.web.poll() is None

    @property
    def paused(self) -> bool:
        return self.manual_pause or self.web_running

    def allowed(self) -> list[int]:
        chosen = [p for p in self.config["allowed"] if p < self.count]
        return chosen or list(range(self.count))

    def disconnect(self, message: str = "") -> None:
        if self.pad:
            self.pad.close()
        self.pad = None
        self.profile = None
        if message:
            self.error = message

    def require_pad(self) -> Keypad:
        if self.paused:
            raise DeviceError("Paused while the web configurator is running." if self.web_running else "Paused.")
        if not self.pad:
            raise DeviceError("Keypad not connected.")
        return self.pad

    def connect(self) -> None:
        node = find_node()
        if not node:
            self.error = "Keypad not connected."
            return
        try:
            self.pad = Keypad(node)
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
        self.error = ""
        self.event = "Connected (%s)." % node
        self.profile = None
        if self.after_web:
            # Keep lighting edited in the web configurator instead of overwriting it.
            self.after_web = False
            self.on_profile(info["profile"], None, apply=False)
            if self.config["followPad"]:
                self.capture(self.profile, source="configurator")
        else:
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
                    self.capture(self.profile, source="keypad")
            if self.pad and self.refresh_times and time.monotonic() >= self.refresh_times[0]:
                self.refresh_times.pop(0)
                self.refresh_leds(self.profile)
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
        pad = self.require_pad()
        allowed = self.allowed()
        if profile not in allowed:
            step = -1 if previous is not None and profile == (previous - 1) % self.count else 1
            target = profile
            for _ in range(self.count):
                target = (target + step) % self.count
                if target in allowed:
                    break
            pad.set_profile(target)
            profile = pad.config()["profile"]
            self.event = "Skipped to profile %d (outside the allowed set)." % (profile + 1)
        else:
            self.event = "Profile %d active." % (profile + 1)
        self.profile = profile
        if self.config["autoApply"] if apply is None else apply:
            self.apply(profile)
        # After the profile indicator (key 1 blinking profile+1 times) re-send the
        # lighting, then once more a second later in case the estimate is short.
        done = time.monotonic() + self.config["indicatorBase"] + self.config["indicatorPerBlink"] * (profile + 1)
        self.refresh_times = [done, done + 1.0]

    def apply(self, profile: int) -> bool:
        pad = self.require_pad()
        record = self.record(profile)
        if profile != self.profile or not record:
            return False
        self.ignore_notify_until = time.monotonic() + 1.5
        for _attempt in range(2):
            # Key colours first: the pad stores them but only redraws the LEDs when
            # it receives a lighting-settings write, so send that afterwards whenever
            # the colours changed, even if the settings themselves are identical.
            colours_written = False
            if "rgb" in record:
                self.device_rgb = pad.rgb()
                if self.device_rgb != record["rgb"]:
                    pad.set_rgb(record["rgb"])
                    self.device_rgb = pad.rgb()
                    colours_written = True
            self.device_light = pad.light()
            wanted = record.get("light", self.device_light)
            if self.device_light != wanted or colours_written:
                pad.set_light(wanted)
                self.device_light = pad.light()
            if self.device_light == record.get("light", self.device_light) and self.device_rgb == record.get("rgb", self.device_rgb):
                break
        else:
            raise DeviceError("The keypad did not keep profile %d's lighting (is another program using it?)." % (profile + 1))
        self.ignore_notify_until = time.monotonic() + 1.5
        self.warning = ""
        return True

    def refresh_leds(self, profile: int | None) -> None:
        """Re-send key colours and lighting even if they read back unchanged: the
        pad only redraws on a lighting write, and its profile indicator leaves key 1
        dark."""
        pad = self.require_pad()
        if profile is None:
            return
        record = (self.record(profile) or {}) if self.config["autoApply"] else {}
        rgb = record.get("rgb") or pad.rgb()
        light = record.get("light") or pad.light()
        self.ignore_notify_until = time.monotonic() + 1.5
        pad.set_rgb(rgb)
        pad.set_light(light)
        self.device_rgb, self.device_light = list(rgb), list(light)
        self.ignore_notify_until = time.monotonic() + 1.5

    def capture(self, profile: int | None, source: str = "widget") -> None:
        pad = self.require_pad()
        if profile is None or profile != self.profile:
            raise DeviceError("Only the active profile's lighting can be read from the keypad.")
        self.device_light, self.device_rgb = pad.light(), pad.rgb()
        if pad.config()["profile"] != profile:
            raise DeviceError("The profile changed while reading; try again.")
        record = self.record(profile, create=True)
        record["light"], record["rgb"] = list(self.device_light), list(self.device_rgb)
        self.save_config()
        origin = {"keypad": "lighting changed on the keypad", "configurator": "lighting from the web configurator"}
        self.event = "Saved %s to profile %d." % (origin.get(source, "the current lighting"), profile + 1)

    def base_record(self, profile: int) -> dict:
        """Record to edit: the saved one, else the keypad's current lighting."""
        record = self.record(profile, create=True)
        if "light" not in record or "rgb" not in record:
            pad = self.require_pad()
            record.setdefault("light", self.device_light or pad.light())
            record.setdefault("rgb", self.device_rgb or pad.rgb())
        return record

    # web configurator --------------------------------------------------------
    def web_start(self) -> None:
        if self.web_running:
            return
        site = self.config["siteDir"]
        if not os.path.isfile(os.path.join(site, "index.html")):
            raise ValueError("Configurator not found in %s." % site)
        port = int(self.config["port"])
        probe = socket.socket()
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            raise ValueError("Port %d is already in use; choose another in the widget settings." % port)
        finally:
            probe.close()
        # Release the keypad first so the browser's WebHID session has it alone.
        self.disconnect()
        self.web = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", site],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(0.4)
        if self.web.poll() is not None:
            self.web = None
            raise ValueError("The web server exited immediately.")
        self.event = "Web configurator running; keypad control paused."

    def web_stop(self) -> None:
        if self.web:
            if self.web.poll() is None:
                self.web.terminate()
                try:
                    self.web.wait(3)
                except subprocess.TimeoutExpired:
                    self.web.kill()
            self.web = None
            self.after_web = True
            self.event = "Web configurator stopped."
            self.next_connect = 0
            self.next_poll = 0

    # status ------------------------------------------------------------------
    def status(self) -> dict:
        profiles = []
        for index in range(self.count):
            record = self.record(index) or {}
            profiles.append({
                "index": index,
                "allowed": index in self.allowed(),
                "hasLight": "light" in record, "hasKeys": "rgb" in record,
                "light": decode_light(record["light"]) if "light" in record else None,
                "keys": keys_hex(record["rgb"]) if "rgb" in record else None,
            })
        return {
            "version": SCHEMA, "service": True,
            "connected": self.pad is not None, "paused": self.paused,
            "pauseReason": "web" if self.web_running else ("manual" if self.manual_pause else ""),
            "profile": self.profile, "count": self.count, "firmware": self.firmware,
            "allowed": self.config["allowed"], "autoApply": self.config["autoApply"],
            "followPad": self.config["followPad"],
            "device": {
                "light": decode_light(self.device_light) if self.device_light else None,
                "keys": keys_hex(self.device_rgb) if self.device_rgb else None,
            },
            "profiles": profiles,
            "web": {"running": self.web_running, "port": self.config["port"],
                    "url": "http://localhost:%d/" % self.config["port"], "siteDir": self.config["siteDir"],
                    "chromeCommand": self.config["chromeCommand"]},
            "modes": MODES,
            "foreign": self.foreign, "warning": self.warning,
            "error": self.error, "event": self.event,
        }

    # requests ----------------------------------------------------------------
    def handle(self, request: dict) -> dict:
        op = request.get("op")
        profile = request.get("profile", self.profile)
        if profile is not None:
            profile = clamp(profile, 0, max(self.count - 1, 0))

        if op == "status":
            pass
        elif op == "set_profile":
            pad = self.require_pad()
            if profile not in self.allowed():
                raise ValueError("Profile %d is not in the allowed set." % (profile + 1))
            pad.set_profile(profile)
            self.on_profile(pad.config()["profile"], self.profile)
        elif op == "step":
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
            chosen = sorted({clamp(p, 0, 15) for p in request.get("profiles") or []})
            self.config["allowed"] = chosen
            self.save_config()
            if self.pad and not self.paused and self.profile is not None and self.profile not in self.allowed():
                self.on_profile(self.profile, None)
        elif op == "capture":
            self.capture(profile)
        elif op == "set_light":
            record = self.base_record(profile)
            light = list(record["light"])
            if "mode" in request:
                light[2] = clamp(request["mode"], 0, len(MODES) - 1)
            if "brightness" in request:
                light[3] = clamp(request["brightness"], 0, 4)
            if "speed" in request:
                light[4] = clamp(request["speed"], 0, 4)
            if "mono" in request:
                light[6] = 1 if request["mono"] else 0
            if "color" in request:
                h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in parse_hex(request["color"])))
                light[8], light[9], light[10] = round(h * 255), round(s * 255), round(v * 255)
            light[0] = light[0] or 1
            if light[2] == 0:
                light[6] = 0
            record["light"] = light
            self.save_config()
            if profile == self.profile and self.pad and not self.paused:
                self.apply(profile)
        elif op == "set_keys":
            record = self.base_record(profile)
            rgb = list(record["rgb"])
            if "colors" in request:
                colors = request["colors"]
                if len(colors) != KEYS:
                    raise ValueError("Give exactly %d key colours." % KEYS)
                rgb = [b for c in colors for b in parse_hex(c)]
            else:
                key = clamp(request["key"], 0, KEYS - 1)
                rgb[key * 3:key * 3 + 3] = parse_hex(request["color"])
            record["rgb"] = rgb
            self.save_config()
            if profile == self.profile and self.pad and not self.paused:
                self.apply(profile)
        elif op == "apply":
            if not self.apply(profile):
                raise ValueError("Profile %d has no saved lighting." % (profile + 1))
        elif op == "copy_to_all":
            source = self.record(profile)
            if not source:
                raise ValueError("Profile %d has no saved lighting to copy." % (profile + 1))
            for index in range(self.count):
                self.config["profiles"][str(index)] = json.loads(json.dumps(source))
            self.save_config()
        elif op == "forget":
            self.config["profiles"].pop(str(profile), None)
            self.save_config()
        elif op == "set_option":
            for key, value in (request.get("options") or {}).items():
                if key in ("autoApply", "followPad"):
                    self.config[key] = bool(value)
                elif key == "pollMs":
                    self.config[key] = clamp(value, 100, 5000)
                elif key in ("indicatorBase", "indicatorPerBlink"):
                    value = float(value)
                    if not 0 <= value <= 5:
                        raise ValueError("%s must be between 0 and 5 seconds." % key)
                    self.config[key] = value
                elif key == "port":
                    self.config[key] = clamp(value, 1024, 65535)
                elif key in ("siteDir", "chromeCommand"):
                    self.config[key] = str(value)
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
        elif op == "web_start":
            self.web_start()
        elif op == "web_stop":
            self.web_stop()
            self.poll()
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
            self.web_stop()
            self.disconnect()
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
            while not data.endswith(b"\n") and len(data) < 65536:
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


def launch_chrome(command: str, url: str) -> None:
    import shlex
    subprocess.Popen(shlex.split(command) + ["--new-window", url], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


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
    web = status["web"]
    lines.append("Web configurator: %s" % (web["url"] if web["running"] else "stopped"))
    if status["event"]:
        lines.append(status["event"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sdcx-keypad", description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", action="store_true", help="print the daemon status as JSON")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("daemon", help="run the background service")
    sub.add_parser("status")
    p = sub.add_parser("profile", help="switch to profile N (1-based)")
    p.add_argument("number", type=int)
    sub.add_parser("next")
    sub.add_parser("prev")
    p = sub.add_parser("allow", help="profiles in the cycle, e.g. 1,2,3 or 'all'")
    p.add_argument("profiles")
    p = sub.add_parser("capture", help="save the keypad's current lighting to the active profile")
    p = sub.add_parser("light", help="edit a profile's lighting")
    p.add_argument("--profile", type=int, help="1-based; default: active")
    p.add_argument("--mode", type=int, help="0 Off, 1 Static, 2 Breath, 3 Trigger, 4 Spectrum, 5 User light")
    p.add_argument("--brightness", type=int)
    p.add_argument("--speed", type=int)
    p.add_argument("--mono", type=int, choices=(0, 1))
    p.add_argument("--color")
    p = sub.add_parser("keys", help="set key colours: --all #RRGGBB, or --key N --color #RRGGBB")
    p.add_argument("--profile", type=int)
    p.add_argument("--all")
    p.add_argument("--colors", help="12 comma-separated #RRGGBB values")
    p.add_argument("--key", type=int, help="1-12")
    p.add_argument("--color")
    p = sub.add_parser("apply")
    p.add_argument("--profile", type=int)
    p = sub.add_parser("copy-to-all", help="copy a profile's saved lighting to every profile")
    p.add_argument("--profile", type=int)
    p = sub.add_parser("forget", help="delete a profile's saved lighting")
    p.add_argument("--profile", type=int)
    p = sub.add_parser("option")
    p.add_argument("name", choices=("autoApply", "followPad", "pollMs", "port", "siteDir", "chromeCommand",
                                    "indicatorBase", "indicatorPerBlink"))
    p.add_argument("value")
    sub.add_parser("pause")
    sub.add_parser("resume")
    p = sub.add_parser("shortcut", help="set the KDE shortcut for next/prev, e.g. 'Ctrl+Alt+Shift+F12' ('' clears)")
    p.add_argument("action", choices=("next", "prev"))
    p.add_argument("sequence")
    p = sub.add_parser("web", help="local web configurator")
    p.add_argument("action", choices=("start", "stop", "open"))
    p.add_argument("--chrome", action="store_true", help="open it in Chrome after starting")
    args = parser.parse_args(argv)

    if args.cmd == "daemon":
        Daemon().serve()
        return 0

    def zero(n):
        return None if n is None else n - 1

    def with_profile(request: dict) -> dict:
        if getattr(args, "profile", None) is not None:
            request["profile"] = zero(args.profile)
        return request

    cmd = args.cmd or "status"
    if cmd == "shortcut":
        try:
            set_shortcut(args.action, args.sequence)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            detail = getattr(error, "stderr", "") or str(error)
            print("Error: %s" % detail.strip(), file=sys.stderr)
            return 1
        cmd = "status"
    if cmd == "status":
        request = {"op": "status"}
    elif cmd == "profile":
        request = {"op": "set_profile", "profile": args.number - 1}
    elif cmd in ("next", "prev"):
        request = {"op": "step", "delta": 1 if cmd == "next" else -1}
    elif cmd == "allow":
        request = {"op": "set_allowed", "profiles": profile_list(args.profiles)}
    elif cmd == "capture":
        request = {"op": "capture"}
    elif cmd == "light":
        request = with_profile({"op": "set_light"})
        for name in ("mode", "brightness", "speed", "mono", "color"):
            if getattr(args, name) is not None:
                request[name] = getattr(args, name)
    elif cmd == "keys":
        request = with_profile({"op": "set_keys"})
        if args.all:
            request["colors"] = [args.all] * KEYS
        elif args.colors:
            request["colors"] = args.colors.split(",")
        elif args.key and args.color:
            request.update(key=args.key - 1, color=args.color)
        else:
            parser.error("keys needs --all, --colors or --key with --color")
    elif cmd in ("apply", "copy-to-all", "forget"):
        request = with_profile({"op": cmd.replace("-", "_")})
    elif cmd == "option":
        value = args.value
        if args.name in ("autoApply", "followPad"):
            value = value.lower() in ("1", "true", "on", "yes")
        elif args.name in ("pollMs", "port"):
            value = int(value)
        elif args.name in ("indicatorBase", "indicatorPerBlink"):
            value = float(value)
        request = {"op": "set_option", "options": {args.name: value}}
    elif cmd in ("pause", "resume"):
        request = {"op": "pause", "paused": cmd == "pause"}
    elif cmd == "web":
        request = {"op": {"start": "web_start", "stop": "web_stop", "open": "web_start"}[args.action]}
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
    if reply.get("ok") and cmd == "web" and (args.chrome or args.action == "open"):
        launch_chrome(status["web"]["chromeCommand"], status["web"]["url"])
    if args.json:
        if not reply.get("ok"):
            status["requestError"] = reply.get("error", "")
        print(json.dumps(status))
    else:
        print(human(status))
    if not reply.get("ok"):
        print("Error: %s" % reply.get("error"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
