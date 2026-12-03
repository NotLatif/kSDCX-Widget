#!/usr/bin/env python3
"""Standalone native keymap editor. Only this process requires PySide6."""
from pathlib import Path
import argparse
import copy
import json
import os
import shlex
import sys
import time

# Resolve the installed launcher symlink, including when started with python -I.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sdcx_keypad as service

from PySide6.QtCore import ClassInfo, QObject, Property, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusMessage
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import QApplication  # KDE's icon picker is a widgets dialog
from PySide6.QtQml import QQmlApplicationEngine


# Match the desktop-file id and freedesktop application activation specification.
EDITOR_BUS_NAME = "io.github.notlatif.ksdcx.editor"
EDITOR_BUS_PATH = "/org/kde/sdcx_keypad_editor"
APPLICATION_INTERFACE = "org.freedesktop.Application"


# Linux evdev key code -> USB HID usage, for recording physical keys.
EVDEV_HID = {1: 41, **{n: 28 + n for n in range(2, 11)}, 11: 39, 12: 45, 13: 46, 14: 42, 15: 43,
             16: 20, 17: 26, 18: 8, 19: 21, 20: 23, 21: 28, 22: 24, 23: 12, 24: 18, 25: 19,
             26: 47, 27: 48, 28: 40, 29: 224, 30: 4, 31: 22, 32: 7, 33: 9, 34: 10, 35: 11,
             36: 13, 37: 14, 38: 15, 39: 51, 40: 52, 41: 53, 42: 225, 43: 49, 44: 29, 45: 27,
             46: 6, 47: 25, 48: 5, 49: 17, 50: 16, 51: 54, 52: 55, 53: 56, 54: 229, 55: 85,
             56: 226, 57: 44, 58: 57, **{n: n - 1 for n in range(59, 69)}, 69: 83, 70: 71,
             71: 95, 72: 96, 73: 97, 74: 86, 75: 92, 76: 93, 77: 94, 78: 87, 79: 89, 80: 90,
             81: 91, 82: 98, 83: 99, 86: 100, 87: 68, 88: 69, 96: 88, 97: 228, 98: 84, 99: 70,
             100: 230, 102: 74, 103: 82, 104: 75, 105: 80, 106: 79, 107: 77, 108: 81, 109: 78,
             110: 73, 111: 76, 119: 72, 125: 227, 126: 231, 127: 101,
             **{n: n - 79 for n in range(183, 195)}}


@ClassInfo(**{"D-Bus Interface": APPLICATION_INTERFACE})
class WindowActivation(QObject):
    """Expose the standard launcher protocol; KDE handles window activation."""

    requested = Signal(str, str)

    @Slot('QVariantMap')
    def Activate(self, platform_data):
        def text(key):
            value = platform_data.get(key, "")
            return str(value.variant() if hasattr(value, "variant") else value)
        self.requested.emit(text("activation-token"), text("desktop-startup-id"))

    @Slot('QStringList', 'QVariantMap')
    def Open(self, uris, platform_data):
        self.Activate(platform_data)

    @Slot(str, 'QVariantList', 'QVariantMap')
    def ActivateAction(self, action, parameters, platform_data):
        self.Activate(platform_data)


def claim_editor(activation, platform_data):
    """Claim the standard app identity, or forward launch metadata to its owner."""
    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        raise RuntimeError("Cannot connect to the desktop session bus: " + bus.lastError().message())
    if not bus.registerObject(EDITOR_BUS_PATH, activation, QDBusConnection.ExportAllSlots):
        raise RuntimeError("Cannot export editor activation: " + bus.lastError().message())
    if bus.registerService(EDITOR_BUS_NAME):
        return True
    message = QDBusMessage.createMethodCall(EDITOR_BUS_NAME, EDITOR_BUS_PATH, APPLICATION_INTERFACE, "Activate")
    message.setArguments([platform_data])
    reply = bus.call(message, timeout=10000)
    if reply.type() == QDBusMessage.ErrorMessage:
        raise RuntimeError("Cannot activate the existing editor: " + reply.errorMessage())
    return False


class SocketWorker(QObject):
    finished = Signal(object)

    @Slot(object)
    def execute(self, job):
        request, target, read_map = job
        try:
            reply = service.call(request)
            if reply.get("ok") and read_map:
                maps = service.call(dict(target, op="keymap_get"))
                if not maps.get("ok"):
                    reply = maps
                else:
                    if reply["status"].get("device", {}).get("id") == maps["status"].get("device", {}).get("id"):
                        reply["status"]["keymap"] = maps["status"].get("keymap")
        except (OSError, ValueError) as error:
            reply = {"ok": False, "error": "Cannot reach the keypad service: %s" % error}
        self.finished.emit((reply, read_map))


class Editor(QObject):
    changed = Signal()
    mapChanged = Signal()
    macrosChanged = Signal()
    send = Signal(object)

    def __init__(self, target):
        super().__init__()
        self._state = {}
        self._target = target
        self._macros = []
        self._macro_names = []
        self._macro_dirty = False
        self._record_keys = set()
        self._record_at = None
        self._data = []
        self._busy = False
        self._polling = False
        self._error = ""
        self._message = ""
        self.next_sequence = None   # set by main() from --next-shortcut
        self.prev_sequence = None   # set by main() from --prev-shortcut
        self.thread = QThread()
        self.worker = SocketWorker()
        self.worker.moveToThread(self.thread)
        self.send.connect(self.worker.execute)
        self.worker.finished.connect(self.received)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.start()
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        QTimer.singleShot(0, lambda: self.request({"op": "status"}, True))

    @Property('QVariantMap', notify=changed)
    def state(self):
        return self._state

    @Property('QVariantMap', notify=changed)
    def target(self):
        return self._target

    @Property('QVariantList', notify=mapChanged)
    def keymap(self):
        return self._data

    @Property('QStringList', notify=mapChanged)
    def labels(self):
        names = self._state.get("macroNames")
        return [self.profile_label(self._data[i:i + 4]) or service.binding_label(self._data[i:i + 4], names)
                for i in range(0, len(self._data), 4)]

    # Next/Previous profile sit after M15 in the macro list. They aren't pad macros:
    # the key sends the widget's configured shortcut, which the service handles.
    PROFILE_ENTRIES = {16: ("next", "Next profile"), 17: ("prev", "Previous profile")}

    def profile_sequence(self, which):
        given = self.next_sequence if which == "next" else self.prev_sequence
        return given if given is not None else self._state.get(which + "Shortcut", "")

    def profile_binding(self, which):
        try:
            return service.shortcut_binding(self.profile_sequence(which))
        except ValueError:
            return None

    def profile_label(self, data):
        for which, label in self.PROFILE_ENTRIES.values():
            if data == self.profile_binding(which):
                return label
        return ""

    def resolve(self, kind, value):
        """Turn the Next/Previous profile macro entries into the shortcut they send."""
        if kind != "macro":
            return kind, value
        try:
            index = json.loads(value).get("index") if isinstance(value, str) else None
        except (ValueError, AttributeError):
            return kind, value
        if index not in self.PROFILE_ENTRIES:
            return kind, value
        which, label = self.PROFILE_ENTRIES[index]
        sequence = self.profile_sequence(which)
        if not sequence:
            raise ValueError("Set the %s shortcut in the widget's Profile Shortcuts settings first." % label.lower())
        return "shortcut", sequence

    @Property('QVariantList', notify=macrosChanged)
    def macros(self):
        return self._macros

    @Property('QStringList', notify=macrosChanged)
    def macroNames(self):
        return self._macro_names or self._state.get("macroNames", ["M%d" % i for i in range(16)])

    @Property(bool, notify=macrosChanged)
    def macroDirty(self):
        return self._macro_dirty

    @Property(int, notify=macrosChanged)
    def macroUsed(self):
        return sum(len(actions) for actions in self._macros)

    def macro_changed(self):
        self._macro_dirty = True
        self.clear_stale_error()
        self.macrosChanged.emit()

    def clear_stale_error(self):
        # A successful local edit means an earlier local error no longer applies.
        if self._error:
            self._error = ""
            self.changed.emit()

    @Slot()
    def clearError(self):
        self.clear_stale_error()

    @Slot()
    def readMacros(self):
        self.request({"op": "macro_read"})

    @Slot()
    def applyMacros(self):
        if self._macros:
            self.request({"op": "macro_write", "macros": self._macros, "names": self._macro_names})

    @Slot(int, str)
    def renameMacro(self, index, name):
        if self._macros and 0 <= index < 16:
            self._macro_names[index] = name
            self.macro_changed()

    @Slot(int, int, int)
    def macroDelay(self, slot, row, delay):
        self._macros[slot][row]["delay"] = delay
        self.macro_changed()

    @Slot(int, int, int)
    def moveAction(self, slot, row, delta):
        actions = self._macros[slot]
        if 0 <= row + delta < len(actions):
            actions.insert(row + delta, actions.pop(row))
            self.macro_changed()

    @Slot(int, int)
    def removeAction(self, slot, row):
        self._macros[slot].pop(row)
        self.macro_changed()

    def append_actions(self, slot, actions):
        if not self._macros:
            return
        try:
            proposed = copy.deepcopy(self._macros)
            proposed[slot].extend(actions)
            service.encode_macros(proposed)
            self._macros = proposed
            self.macro_changed()
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()

    @Slot(int, 'QVariant')
    def addTap(self, slot, sequence):
        if hasattr(sequence, 'toString') and not isinstance(sequence, str):
            sequence = sequence.toString(QKeySequence.PortableText)
        sequence = str(sequence or "").split(",")[0].strip()
        try:
            if not sequence:
                raise ValueError("Record a key or shortcut in the box next to “Add key tap” first.")
            _, mods, key, _ = service.shortcut_binding(sequence)
            keys = [224 + bit for bit in range(8) if mods & (1 << bit)] + [key]
            self.append_actions(slot, [{"kind": 2, "code": k, "down": down, "delay": 0}
                                       for down, usages in ((True, keys), (False, keys[::-1])) for k in usages])
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()

    @Slot(int, int, int, bool)
    def addAction(self, slot, kind, code, down):
        self.append_actions(slot, [{"kind": kind, "code": code, "down": down, "delay": 0}])

    @Slot('QVariantMap', result=str)
    def actionLabel(self, action):
        kind, code = action.get("kind"), action.get("code")
        if kind == 2:
            names = {224 + bit: name for bit, name in enumerate(service.HID_MODS)}
            name = names.get(code, service.HID_NAMES.get(code, "HID %s" % code))
        elif kind == 3:
            name = {1: "Left", 2: "Right", 4: "Middle", 8: "Forward", 16: "Back"}.get(code, str(code)) + " mouse button"
        elif kind in (4, 5):
            return ({(4, 1): "Wheel up", (4, 255): "Wheel down",
                     (5, 255): "Scroll Left", (5, 1): "Scroll Right"}.get((kind, code), "Wheel %s" % code))
        else:
            name = "kind %s / code %s" % (kind, code)
        return ("Press " if action.get("down") else "Release ") + name

    @Slot()
    def startRecording(self):
        self._record_keys.clear()
        self._record_at = None

    @Slot(int, int, int, bool, int)
    def recordKey(self, slot, key, scancode, down, fixed):
        try:
            # Record the physical key (Shift+7 is Shift then 7, not "&"); on X11
            # and Wayland the native scan code is the evdev code + 8.
            code = EVDEV_HID.get(scancode - 8)
            if code is None:
                modifiers = {0x01000020: 225, 0x01000021: 224, 0x01000022: 227, 0x01000023: 226,
                             0x01001103: 230, 0x01000053: 227, 0x01000054: 231}
                code = modifiers.get(key)
            if code is None:
                sequence = QKeySequence(key).toString(QKeySequence.PortableText)
                try:
                    code = service.shortcut_binding(sequence)[2]
                except ValueError:
                    raise ValueError("Can't record %s; add it with “Add key” instead." % (sequence or "that key")) from None
            if (down and code in self._record_keys) or (not down and code not in self._record_keys):
                return
            # Reserve enough room to release every recorded key on focus loss.
            needed = 1 + len(self._record_keys) + (1 if down else -1)
            if self.macroUsed + needed > service.MACRO_CAPACITY:
                raise ValueError("Macro capacity exceeded (1008 actions, including pending releases).")
            now = time.monotonic()
            if self._record_at is not None and self._macros[slot]:
                self._macros[slot][-1]["delay"] = fixed if fixed >= 0 else min(65535, round((now - self._record_at) * 1000))
            self.append_actions(slot, [{"kind": 2, "code": code, "down": down, "delay": 0}])
            self._record_at = now
            if down:
                self._record_keys.add(code)
            else:
                self._record_keys.discard(code)
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()

    @Slot(int)
    def stopRecording(self, slot):
        if self._record_keys:
            self.append_actions(slot, [{"kind": 2, "code": code, "down": False, "delay": 0}
                                       for code in sorted(self._record_keys, reverse=True)])
        self._record_keys.clear()
        self._record_at = None

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy and not self._polling

    @Property(str, notify=changed)
    def error(self):
        return self._error

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property('QVariantMap', constant=True)
    def choices(self):
        return {"keys": list(service.HID_KEYS) + list(service.HID_MODS),
                "usages": list(service.HID_KEYS.values()) + list(range(224, 232)),
                "media": list(service.MEDIA), "mouse": list(service.MOUSE), "system": list(service.SYSTEM)}

    def request(self, request, read_map=False):
        if self._busy:
            return
        self._busy = True
        self._polling = request["op"] == "status"
        if request["op"] != "status":
            self._error = ""
            self._message = ""
        self.changed.emit()
        self.send.emit((request, dict(self._target), read_map))

    @Slot(object)
    def received(self, result):
        reply, read_map = result
        self._busy = False
        self._polling = False
        if "status" in reply:
            previous_device = self._state.get("device", {}).get("id")
            self._state = reply["status"]
            device = self._state.get("device", {})
            if previous_device and previous_device != device.get("id"):
                self._target = {"profile": self._state.get("profile") or 0}
                self._data = []
                self._macros, self._macro_names = [], []
                self._macro_dirty = False
                self.macrosChanged.emit()
                self.mapChanged.emit()
                read_map = False
                QTimer.singleShot(0, lambda: self.select(dict(self._target)))
        if reply.get("ok") and "macros" in self._state:
            self._macros = self._state.pop("macros") or []
            self._macro_names = list(self._state["macroNames"])
            self._macro_dirty = False
            self.macrosChanged.emit()
            self.mapChanged.emit()
        if not reply.get("ok"):
            self._error = reply.get("error", "Request failed")
        elif read_map:
            self._data = self._state.get("keymap") or []
            self.mapChanged.emit()
        if hasattr(self, "archive_path"):
            path = self.archive_path
            del self.archive_path
            document = self._state.pop("export", None)
            if reply.get("ok") and document is not None:
                try:
                    path.write_bytes(service.write_archive(document))
                    self._message = "Exported everything to %s." % path
                except OSError as error:
                    self._error = str(error)
        if reply.get("ok") and "backup" in self._state:
            # File dialog returns a local URL; all file I/O stays in the editor.
            if hasattr(self, "export_path"):
                try:
                    self.export_path.write_text(json.dumps(self._state["backup"], indent=2) + "\n")
                    self._message = "Exported keymaps."
                except OSError as error:
                    self._error = str(error)
                del self.export_path
        elif hasattr(self, "export_path"):
            del self.export_path
        self.changed.emit()

    @Slot()
    def poll(self):
        if not self._busy:
            self.request({"op": "status"})

    @Slot(int)
    def selectProfile(self, profile):
        self.select({"profile": profile})

    @Slot(str)
    def selectApp(self, app_id):
        self.select({"app": app_id})

    @Slot(bool)
    def setAppLocked(self, locked):
        if locked and not self._target.get("app"):
            return
        self.request({"op": "app_lock", "app": self._target.get("app") if locked else None})

    def select(self, target):
        if self._busy:
            return
        self._target = target
        self._data = []
        self.mapChanged.emit()
        self.request(dict(target, op="keymap_get"), True)

    @Slot()
    def readProfile(self):
        self.request(dict(self._target, op="keymap_read"), True)

    @Slot(int, str, str)
    def applyKey(self, slot, kind, value):
        try:
            binding = service.encode_binding(*self.resolve(kind, value))
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()
            return
        self.request(dict(self._target, op="key_set", slot=slot, binding=binding), True)

    @Slot(int, int, result=str)
    def capture(self, key, modifiers):
        # QKeySequence gives a portable Qt name; the service maps it to USB HID.
        sequence = QKeySequence(key | modifiers).toString(QKeySequence.PortableText)
        try:
            label = service.binding_label(service.shortcut_binding(sequence))
            self.clear_stale_error()
            return label
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()
            return ""

    @Slot('QVariant', result=str)
    def fromSequence(self, sequence):
        """Label for a sequence recorded by KDE's KeySequenceItem ('' if unusable)."""
        if hasattr(sequence, "toString") and not isinstance(sequence, str):
            sequence = sequence.toString(QKeySequence.PortableText)
        sequence = str(sequence or "").split(",")[0].strip()
        if not sequence:
            return ""
        try:
            label = service.binding_label(service.shortcut_binding(sequence))
            self.clear_stale_error()
            return label
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()
            return ""

    @Slot(int, result='QVariantMap')
    def binding(self, slot):
        data = self._data[slot * 4:slot * 4 + 4]
        if len(data) != 4:
            return {"kind": "disabled", "value": ""}
        typ = data[0]
        kind = {0x20: "shortcut", 0x30: "media", 0x10: "mouse", 0x40: "system",
                0x70: "wheel", 0x60: "macro", 0x13: "disabled"}.get(typ, "unknown")
        if data == service.PROFILE_SWITCH:
            kind = "profile_switch"
        for index, (which, _) in self.PROFILE_ENTRIES.items():
            if data == self.profile_binding(which):
                return {"kind": "macro", "value": json.dumps({"index": index, "count": 1, "mode": 0})}
        value = service.binding_label(data)
        if kind == "macro":
            value = json.dumps({"index": data[1], "count": data[2], "mode": data[3]})
        if kind == "wheel":
            value = "up" if data[1] == 1 else "down"
        return {"kind": kind, "value": value}

    @Slot(int, str, str, result=bool)
    def hasExit(self, slot, kind, value):
        data = list(self._data)
        if len(data) != 4 * self._state.get("device", {}).get("slots", 0):
            return True
        try:
            data[slot * 4:slot * 4 + 4] = service.encode_binding(*self.resolve(kind, value))
        except ValueError:
            return True
        # Query the same sequence configured by the widget (sent at launch).
        exits = [service.PROFILE_SWITCH]
        if self.profile_binding("next"):
            exits.append(self.profile_binding("next"))
        return any(data[i:i + 4] in exits for i in range(0, len(data), 4))

    @Slot(str, 'QVariant')
    def option(self, name, value):
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        self.request({"op": "set_option", "options": {name: value}})

    @Slot(int, bool)
    def allowed(self, index, enabled):
        # The app slot follows window-aware switching; only the other profiles are ticked here.
        chosen = [p["index"] for p in self._state.get("profiles", [])
                  if not p.get("slot") and (enabled if p["index"] == index else p["allowed"])]
        if not chosen:
            if not self._state.get("defaultActive"):
                self._error = "At least one profile must stay in the cycle (or add an enabled Default to use only the app slot)."
                self.changed.emit()
                return
            chosen = [self._state.get("appSlot", 0)]
        self.request({"op": "set_allowed", "profiles": chosen})

    @Slot()
    def restoreSlot(self):
        self.request({"op": "slot_restore"}, True)

    @Slot()
    def addWindow(self):
        self.request({"op": "app_add"}, True)

    @Slot()
    def addDefault(self):
        self.request({"op": "app_add_default"})

    @Slot(str, 'QVariant')
    def setLight(self, field, value):
        if hasattr(value, "toVariant"):
            value = value.toVariant()
        self.request(dict(self._target, op="set_light", **{field: value}))

    @Slot(int, str)
    def setColor(self, key, color):
        fields = {"colors": [color] * self._state.get("device", {}).get("ledSlots", 0)} if key < 0 else {"key": key, "color": color}
        self.request(dict(self._target, op="set_keys", **fields))

    @Slot(str)
    def lightingAction(self, op):
        if op in ("capture", "forget"):
            self.request(dict(self._target, op=op))

    @Slot(str)
    def run(self, command):
        # Adapter for the shared AppRow; never execute shell input.
        try:
            tokens = shlex.split(command)
            if len(tokens) < 4 or tokens[0] != "app" or tokens[2] != "--id":
                raise ValueError("Invalid app command")
            action, app_id = tokens[1], tokens[3]
            if action == "set" and len(tokens) == 6:
                field = {"app-id": "appId"}.get(tokens[4][2:], tokens[4][2:])
                value = tokens[5] == "1" if field == "enabled" else tokens[5]
                request = {"op": "app_update", "id": app_id, "fields": {field: value}}
            elif action in ("up", "down"):
                request = {"op": "app_move", "id": app_id, "delta": -1 if action == "up" else 1}
            elif action == "delete":
                if self._target.get("app") == app_id:
                    self._target = {"profile": self._state.get("lastProfile") or 0}
                request = {"op": "app_delete", "id": app_id}
            else:
                raise ValueError("Invalid app action")
            self.request(request, True)
        except ValueError as error:
            self._error = str(error)
            self.changed.emit()

    @Slot(str, bool)
    def copyFrom(self, value, lighting):
        source = json.loads(value)
        self.request({"op": "lighting_copy" if lighting else "keymap_copy", "source": source, "target": self._target}, not lighting)

    @Slot(QUrl)
    def exportFile(self, url):
        if self._busy or not url.isLocalFile():
            return
        self.export_path = Path(url.toLocalFile())
        self.request({"op": "keymap_export"})

    @Slot(QUrl)
    def importFile(self, url):
        if self._busy or not url.isLocalFile():
            return
        try:
            document = json.loads(Path(url.toLocalFile()).read_text())
        except (OSError, ValueError) as error:
            self._error = str(error)
            self.changed.emit()
            return
        self.request({"op": "keymap_import", "backup": document}, True)

    @Slot(QUrl)
    def exportAll(self, url):
        if self._busy or not url.isLocalFile():
            return
        path = Path(url.toLocalFile())
        if not path.name.endswith(".tar.gz"):
            path = path.with_name(path.name.removesuffix(".gz").removesuffix(".tar") + ".tar.gz")
        self.archive_path = path
        self.request({"op": "export_all"})

    @Slot(QUrl, result='QVariantMap')
    def inspectImport(self, url):
        """Read a chosen file before asking for confirmation. Nothing is sent yet."""
        self._pending_import = None
        try:
            if not url.isLocalFile():
                raise ValueError("Choose a local file.")
            path = Path(url.toLocalFile())
            if path.suffix == ".json":
                return {"ok": True, "legacy": True, "path": str(path)}
            with path.open("rb") as stream:
                document = service.read_archive(stream.read(service.ARCHIVE_LIMIT + 1))
            if document.get("format") != service.EXPORT_FORMAT:
                raise ValueError("Not a keypad export.")
            config = document.get("config") if isinstance(document.get("config"), dict) else {}
            self._pending_import = document
            return {"ok": True, "legacy": False, "path": str(path),
                    "device": document.get("device", ""), "deviceName": document.get("deviceName", ""),
                    "created": document.get("created", ""), "apps": len(config.get("apps") or []),
                    "profiles": len(config.get("keymaps") or {})}
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error)}

    @Slot()
    def importAll(self):
        document = getattr(self, "_pending_import", None)
        self._pending_import = None
        if document is None or self._busy:
            return
        self._target = {"profile": self._state.get("profile") or 0}
        self.request({"op": "import_all", "export": document}, True)

    @Slot()
    def openSettingsFolder(self):
        folder = self._state.get("device", {}).get("settingsFolder")
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def close(self):
        self.timer.stop()
        self.thread.quit()
        self.thread.wait()  # a socket call has a bounded timeout; keep worker alive until it returns


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=int, default=1)
    parser.add_argument("--app")
    parser.add_argument("--rotation", type=int, choices=(0, 90, 180, 270), default=0)
    parser.add_argument("--next-shortcut")
    parser.add_argument("--prev-shortcut")
    args = parser.parse_args()
    # Qt may consume startup environment variables during application creation.
    platform_data = {key: os.environ[env] for key, env in (
        ("activation-token", "XDG_ACTIVATION_TOKEN"),
        ("desktop-startup-id", "DESKTOP_STARTUP_ID"),
    ) if os.environ.get(env)}
    app = QApplication(sys.argv[:1])
    app.setApplicationName("sdcx-keypad-editor")
    app.setDesktopFileName("io.github.notlatif.ksdcx.editor")
    app.setApplicationDisplayName("Keypad Editor")
    activation = WindowActivation()
    try:
        if not claim_editor(activation, platform_data):
            return 0
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    editor = Editor({"app": args.app} if args.app else {"profile": args.profile - 1})
    editor.next_sequence = args.next_shortcut
    editor.prev_sequence = args.prev_shortcut
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("editor", editor)
    engine.rootContext().setContextProperty("editorActivation", activation)
    engine.rootContext().setContextProperty("initialRotation", args.rotation)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parent.parent / "ui/Editor.qml")))
    if not engine.rootObjects():
        editor.close()
        return 1
    app.aboutToQuit.connect(editor.close)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
