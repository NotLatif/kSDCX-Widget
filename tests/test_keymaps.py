"""Protocol and service checks using an in-memory pad; never opens hidraw."""
import copy
import json
import tempfile
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package/contents/code'))
import sdcx_keypad as s


class Pad:
    def __init__(self, device=None, count=6):
        self.device = device or s.Device()
        self.count = count
        self.notified = False
        self.path = '/dev/fake-sdcx'
        self.foreign_at = 0
        self.writes = dict.fromkeys(s.DEFAULTS['writes'], 0)
        self.profile = 0
        self.maps = [[0x13, 0, 0, 0] * self.device.slots for _ in range(count)]
        self.lighting = [1, 0, 1, 4, 2, 0, 0, 0, 0, 0, 255]
        self.colours = [255] * self.device.rgb_len
        self.macro_data = bytearray(s.encode_macros([[] for _ in range(32)]))
        self.log = []
        self.reject = False
        self.ignore_switch = False

    macro_area = s.Keypad.macro_area
    set_macro_area = s.Keypad.set_macro_area

    def command(self, *packet, reply=None):
        command = packet[0]
        if command in (0x0F, 0x5A):
            raise AssertionError("Forbidden device command")
        offset = packet[2] | packet[3] << 8
        length = packet[1]
        self.log.append(("macro", packet))
        if command == 0x0C:
            return bytes([0xAA, command] + [0xEE] * 6) + self.macro_data[offset:offset + length]
        if command == 0x0D:
            if not self.reject:
                self.macro_data[offset:offset + length] = bytes(packet[4:])
            return bytes(64)
        raise AssertionError("Unexpected device command")

    def config(self):
        return {'profile': self.profile, 'firmware': 106, 'count': self.count}

    def close(self):
        pass

    def keymap(self):
        self.log.append(('read', self.profile))
        return list(self.maps[self.profile])

    def set_profile(self, profile):
        self.log.append(('profile', profile))
        self.writes['profile'] += 1
        if not self.ignore_switch:
            self.profile = profile

    def light(self):
        return list(self.lighting)

    def rgb(self):
        return list(self.colours)

    def set_light(self, light):
        self.lighting = list(light)
        self.writes['light'] += 1

    def set_rgb(self, rgb):
        self.colours = list(rgb)
        self.writes['rgb'] += 1

    def set_key(self, slot, binding):
        self.log.append(('key', self.profile, slot, binding))
        self.writes['key'] += 1
        if not self.reject:
            self.maps[self.profile][slot * 4:slot * 4 + 4] = binding

    def set_keymap(self, data):
        self.log.append(('map', self.profile))
        self.writes['keymap'] += 1
        self.maps[self.profile] = list(data)


class Keymaps(unittest.TestCase):
    def setUp(self):
        self.defaults = patch.object(s.Daemon, 'load_config', return_value=copy.deepcopy(s.DEFAULTS))
        self.defaults.start()
        self.addCleanup(self.defaults.stop)
        self.save = patch.object(s.Daemon, 'save_config')
        self.save.start()
        self.addCleanup(self.save.stop)
        self.holders = patch.object(s, 'holders', return_value='')
        self.holders.start()
        self.addCleanup(self.holders.stop)
        self.d = s.Daemon()
        self.d.pad = Pad()
        self.d.profile = 0
        self.d.config['autoApply'] = False
        self.binding = s.shortcut_binding('Ctrl+C')
        self.rule = {'id': 'app', 'name': 'App', 'keymap': list(self.d.pad.maps[0])}
        self.d.config['apps'] = [self.rule]

    def test_app_lock_survives_focus_changes_and_updates_live_keys(self):
        self.d.config['appsEnabled'] = False
        self.d.suspended_key = ('other', 1)
        self.d.handle({'op': 'app_lock', 'app': 'app'})
        self.assertIs(self.d.app, self.rule)
        self.assertEqual(self.d.status()['lockedApp'], 'app')
        before = dict(self.d.pad.writes)
        for app_id in ('other', 'editor', 'another'):
            self.d.handle({'op': 'context', 'window': {'appId': app_id, 'pid': 1}})
            self.d.evaluate()
            self.assertIs(self.d.app, self.rule)
        self.assertEqual(self.d.pad.writes, before)
        self.d.handle({'op': 'key_set', 'app': 'app', 'slot': 0, 'binding': self.binding})
        self.assertEqual(self.d.pad.maps[self.d.slot][:4], self.binding)
        self.d.handle({'op': 'app_lock', 'app': None})
        self.assertIsNone(self.d.app)
        self.assertIsNone(self.d.status()['lockedApp'])

    def test_app_lock_requires_explicit_unlock_before_manual_switch_or_delete(self):
        self.d.handle({'op': 'app_lock', 'app': 'app'})
        for request in ({'op': 'set_profile', 'profile': 1}, {'op': 'step'},
                        {'op': 'app_delete', 'id': 'app'}, {'op': 'slot_restore'},
                        {'op': 'key_set', 'profile': 1, 'slot': 0, 'binding': self.binding}):
            before = list(self.d.pad.log)
            with self.assertRaisesRegex(ValueError, 'Unlock'):
                self.d.handle(request)
            self.assertEqual(self.d.pad.log, before)
            self.assertEqual(self.d.config['lockedApp'], 'app')
        # A physical profile change restores the locked app, rather than unlocking.
        self.d.pad.profile = 1
        self.d.on_profile(1, self.d.slot)
        self.assertEqual(self.d.pad.profile, self.d.slot)
        self.assertIs(self.d.app, self.rule)

    def test_app_lock_persists_and_unlock_works_disconnected(self):
        self.rule['enabled'] = False
        self.d.handle({'op': 'app_lock', 'app': 'app'})
        restored = self.d.clean_config(self.d.config, self.d.device)
        self.assertEqual(restored['lockedApp'], 'app')
        self.d.config = restored
        self.d.app = None
        self.d.evaluate()
        self.assertEqual(self.d.app['id'], 'app')
        self.d.pad = None
        self.d.handle({'op': 'app_lock', 'app': None})
        self.assertIsNone(self.d.config['lockedApp'])
        restored['lockedApp'] = 'missing'
        self.assertIsNone(self.d.clean_config(restored, self.d.device)['lockedApp'])

    def test_unlock_immediately_loads_focused_app(self):
        self.rule['appId'] = 'app'
        other = dict(self.rule, id='other', name='Other', appId='other')
        self.d.config['apps'].append(other)
        self.d.window = {'appId': 'other'}
        self.d.handle({'op': 'app_lock', 'app': 'app'})
        self.d.handle({'op': 'app_lock', 'app': None})
        self.assertIs(self.d.app, other)

    def test_app_lock_applies_lighting_even_without_auto_apply(self):
        self.rule['light'] = list(self.d.pad.lighting)
        self.rule['light'][4] = 3
        self.rule['rgb'] = [0] * self.d.device.rgb_len
        self.d.handle({'op': 'app_lock', 'app': 'app'})
        self.assertEqual(self.d.pad.lighting, self.rule['light'])
        self.assertEqual(self.d.pad.colours[:3], [0, 0, 0])
        self.d.handle({'op': 'set_keys', 'app': 'app', 'key': 0, 'color': '#ff0000'})
        self.assertEqual(self.d.pad.colours[:3], [255, 0, 0])

    def test_packet_and_counter(self):
        pad = object.__new__(s.Keypad)
        pad.device = s.Device()
        pad.writes = {'key': 0}
        packets = []
        pad.command = lambda *args: packets.append(args)
        pad.set_key(18, self.binding)
        self.assertEqual(packets, [(16, 7, 72, 0, 0, 0, 0, 32, 1, 6, 0)])
        self.assertEqual(pad.writes['key'], 1)

    def test_profile_edit_switches_reads_writes_and_verifies(self):
        self.d.key_set({'profile': 2, 'slot': 5, 'binding': self.binding})
        self.assertEqual(self.d.pad.log, [('profile', 2), ('read', 2), ('key', 2, 5, self.binding), ('read', 2)])
        self.assertEqual(self.d.config['writes']['key'], 1)
        self.assertEqual(self.d.config['keymaps']['2'], self.d.pad.maps[2])
        self.assertEqual(self.d.pad.maps[0], [19, 0, 0, 0] * 23)

    def test_noop_does_not_write(self):
        self.d.pad.maps[0][4:8] = self.binding
        self.d.key_set({'profile': 0, 'slot': 1, 'binding': self.binding})
        self.assertEqual(self.d.pad.log, [('read', 0)])
        self.assertEqual(self.d.config['writes']['key'], 0)

    def test_inactive_app_edit_works_disconnected(self):
        self.d.pad = None
        self.d.key_set({'app': 'app', 'slot': 0, 'binding': self.binding})
        self.assertEqual(self.rule['keymap'][:4], self.binding)
        self.assertEqual(self.d.config['writes']['key'], 0)

    def test_loaded_app_edits_only_one_key_and_preserves_backup(self):
        self.d.app = self.rule
        self.d.profile = self.d.pad.profile = self.d.slot
        backup = list(self.d.pad.maps[0])
        self.d.config['slotBackups']['5'] = backup
        self.d.key_set({'app': 'app', 'slot': 18, 'binding': self.binding})
        self.assertEqual(self.rule['keymap'][72:76], self.binding)
        self.assertEqual(self.d.slot_keymap[72:76], self.binding)
        self.assertEqual(self.d.config['slotBackups']['5'], backup)
        self.assertEqual(self.d.config['writes']['keymap'], 0)

    def test_wrong_active_profile_never_writes_app(self):
        self.d.app = self.rule
        with self.assertRaises(s.DeviceError):
            self.d.key_set({'app': 'app', 'slot': 0, 'binding': self.binding})
        self.assertEqual(self.d.pad.log, [])

    def test_failed_switch_never_writes(self):
        self.d.pad.ignore_switch = True
        with self.assertRaises(s.DeviceError):
            self.d.key_set({'profile': 2, 'slot': 0, 'binding': self.binding})
        self.assertFalse(any(item[0] == 'key' for item in self.d.pad.log))

    def test_failed_verification_never_caches_requested_data(self):
        self.d.pad.reject = True
        self.d.config['keymaps']['0'] = list(self.d.pad.maps[0])
        with self.assertRaises(s.DeviceError):
            self.d.key_set({'profile': 0, 'slot': 0, 'binding': self.binding})
        self.assertNotIn('0', self.d.config['keymaps'])
        self.assertEqual(self.d.writes_total()['key'], 1)

    def test_slot_profile_cannot_overwrite_own_backup(self):
        backup = list(self.d.pad.maps[0])
        self.d.config['slotBackups']['5'] = backup
        with self.assertRaises(ValueError):
            self.d.key_set({'profile': 5, 'slot': 0, 'binding': self.binding})
        self.assertEqual(self.d.pad.log, [])
        self.assertEqual(self.d.keymap_get({'profile': 5}), backup)

    def test_foreign_holder_blocks_profile_edit(self):
        with patch.object(s, 'holders', return_value='chrome'):
            with self.assertRaises(s.DeviceError):
                self.d.key_set({'profile': 0, 'slot': 0, 'binding': self.binding})
        self.assertEqual(self.d.pad.log, [])

    def test_validate_entire_import_before_writes(self):
        document = {'format': 'sdcx-keymaps', 'version': 1,
                    'profiles': {'0': self.d.pad.maps[0], '1': [256] * 92}, 'apps': []}
        with self.assertRaises(ValueError):
            self.d.import_keymaps(document)
        self.assertEqual(self.d.pad.log, [])
        self.assertEqual(self.d.config['keymaps'], {})

    def test_backup_roundtrip_preserves_unknown_and_reserved_slots(self):
        data = list(range(92))
        self.d.config['keymaps']['1'] = data
        self.rule['keymap'] = data
        document = self.d.export_keymaps()
        self.d.import_keymaps(copy.deepcopy(document))
        self.assertEqual(self.d.pad.maps[1], data)
        self.assertEqual(self.rule['keymap'], data)
        self.assertEqual(self.d.config['keymaps']['1'], data)

    def test_copy_cached_profile_to_offline_app_does_not_switch_pad(self):
        self.d.config['keymaps']['2'] = list(range(92))
        self.d.handle({'op': 'keymap_copy', 'source': {'profile': 2}, 'target': {'app': 'app'}})
        self.assertEqual(self.rule['keymap'], list(range(92)))
        self.assertEqual(self.d.pad.log, [])

    def test_default_is_fallback_regardless_of_rule_order(self):
        default = dict(self.rule, id='default', name='Default', default=True)
        self.rule['appId'] = 'zen'
        self.d.config['apps'] = [default, self.rule]
        self.d.window = {'appId': 'zen'}
        self.assertIs(self.d.match_window(), self.rule)
        self.d.window = {'appId': 'other'}
        self.assertIs(self.d.match_window(), default)
        default['enabled'] = False
        self.assertIsNone(self.d.match_window())

    def test_default_and_apps_share_slot_without_profile_switches(self):
        default = dict(self.rule, id='default', name='Default', default=True)
        default['keymap'] = self.binding * 23
        self.d.config['apps'].append(default)
        self.d.switch_context(self.rule)
        self.d.pad.log.clear()
        self.d.switch_context(default)
        self.d.switch_context(self.rule)
        self.assertFalse(any(item[0] == 'profile' for item in self.d.pad.log))
        self.assertEqual(self.d.profile, self.d.slot)
        self.assertEqual(self.d.config['slotBackups']['5'], [19, 0, 0, 0] * 23)

    def test_inactive_app_lighting_is_independent_and_editable_offline(self):
        other = dict(self.rule, id='other')
        self.d.config['apps'].append(other)
        self.d.pad = None
        self.d.handle({'op': 'set_light', 'app': 'app', 'mode': 2, 'brightness': 1})
        self.d.handle({'op': 'set_keys', 'app': 'app', 'colors': ['#ff0000'] * 12})
        self.assertEqual(self.rule['light'][2:4], [2, 1])
        self.assertEqual(self.rule['rgb'], [255, 0, 0] * 12)
        self.assertNotIn('light', other)
        self.assertNotIn('rgb', other)
        self.assertEqual(self.d.config['profiles'], {})

    def test_app_and_default_restore_their_own_lighting_without_switching_profiles(self):
        self.d.config['autoApply'] = True
        self.rule.update(light=list(self.d.pad.lighting), rgb=[255, 0, 0] * 12)
        default = dict(self.rule, id='default', name='Default', default=True, rgb=[0, 0, 255] * 12)
        self.d.config['apps'].append(default)
        self.d.switch_context(self.rule)
        self.d.pad.log.clear()
        self.d.switch_context(default)
        self.assertEqual(self.d.pad.rgb(), [0, 0, 255] * 12)
        self.d.switch_context(self.rule)
        self.assertEqual(self.d.pad.rgb(), [255, 0, 0] * 12)
        self.assertFalse(any(item[0] == 'profile' for item in self.d.pad.log))

    def test_add_default_copies_current_state_and_rejects_duplicate(self):
        self.d.handle({'op': 'app_add_default'})
        default = self.d.default_app()
        self.assertEqual(default['keymap'], self.d.pad.maps[0])
        self.assertEqual(default['light'], self.d.pad.light())
        self.assertEqual(default['rgb'], self.d.pad.rgb())
        with self.assertRaises(ValueError):
            self.d.handle({'op': 'app_add_default'})

    def test_copy_lighting_does_not_replace_bindings(self):
        self.rule.update(light=list(self.d.pad.lighting), rgb=[255, 0, 0] * 12)
        other = dict(self.rule, id='other', rgb=[0, 255, 0] * 12)
        self.d.config['apps'].append(other)
        self.d.handle({'op': 'lighting_copy', 'source': {'app': 'other'}, 'target': {'app': 'app'}})
        self.assertEqual(self.rule['rgb'], other['rgb'])
        self.assertIsNot(self.rule['rgb'], other['rgb'])
        self.assertEqual(self.rule['keymap'], self.d.pad.maps[0])
        self.assertEqual(self.d.pad.log, [])

    def test_default_backup_preserves_fallback_marker(self):
        self.rule['default'] = True
        backup = self.d.export_keymaps()
        self.d.import_keymaps(backup)
        self.assertTrue(self.rule['default'])
        self.assertTrue(self.d.status()['apps'][0]['default'])

    def test_duplicate_default_import_rejected_before_mutation(self):
        self.rule['default'] = True
        backup = self.d.export_keymaps()
        backup['apps'].append(dict(self.rule, id='another'))
        with self.assertRaises(ValueError):
            self.d.import_keymaps(backup)
        self.assertEqual(len(self.d.config['apps']), 1)
        self.assertEqual(self.d.pad.log, [])

    def test_binding_encoding(self):
        self.assertEqual(s.shortcut_binding('Ctrl+Alt+Shift+F12'), [32, 7, 69, 0])
        self.assertEqual(s.encode_binding('media', 'Calculator'), [48, 146, 1, 0])
        self.assertEqual(s.encode_binding('profile_switch'), [31, 19, 0, 0])
        self.assertEqual(s.encode_binding('wheel', 'down'), [112, 255, 0, 0])
        for kind, choices in (('media', s.MEDIA), ('mouse', s.MOUSE), ('system', s.SYSTEM)):
            for choice in choices:
                s.validate_binding(s.encode_binding(kind, choice))
        for invalid in ([True, 0, 0, 0], [15, 255, 0, 0], [90, 160, 0, 0]):
            with self.assertRaises(ValueError):
                s.validate_binding(invalid)


class ProtocolPad(s.Keypad):
    """Emulate wire replies, including final partial chunks, without hidraw."""
    def __init__(self, device):
        self.device = device
        self.writes = dict.fromkeys(s.DEFAULTS['writes'], 0)
        self.data = [n % 256 for n in range(device.keymap_len)]
        self.colours = [n % 256 for n in range(device.rgb_len)]
        self.macro_data = bytearray(s.encode_macros([[] for _ in range(32)]))
        self.packets = []

    def command(self, *packet, reply=None):
        self.packets.append((packet, reply))
        command = packet[0]
        if command in (0x0F, 0x5A):
            raise AssertionError("Forbidden device command")
        if command in (0x0C, 0x0D):
            offset = packet[2] | packet[3] << 8
            if command == 0x0C:
                return bytes([0xAA, command] + [0xEE] * 6) + self.macro_data[offset:offset + packet[1]]
            self.macro_data[offset:offset + packet[1]] = bytes(packet[4:])
            return bytes(64)
        if command in (8, 19):
            offset = packet[2] | packet[3] << 8
            source = self.data if command == 8 else self.colours
            return bytes([0xAA, reply or command] + [0] * 6 + source[offset:offset + 56])
        if command in (9, 18, 20, 16):
            offset = packet[2] | packet[3] << 8
            destination = self.data if command in (9, 16) else self.colours
            destination[offset:offset + len(packet[7:])] = packet[7:]
        return bytes(64)


class MultiDevice(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config_path = patch.object(s, 'CONFIG_DIR', self.folder.name)
        self.config_path.start()
        self.addCleanup(self.config_path.stop)
        self.found = patch.object(s, 'find_devices', return_value=[])
        self.found.start()
        self.addCleanup(self.found.stop)
        self.holders = patch.object(s, 'holders', return_value='')
        self.holders.start()
        self.addCleanup(self.holders.stop)

    def test_tested_pad_layout_pin(self):
        device = s.Device()
        self.assertEqual((device.slots, device.led_slots, len(device.modes)), (23, 12, 6))
        self.assertEqual([[d[k] for k in ('ccw', 'press', 'cw')] for d in device.layout['dials']],
                         [[18, 16, 17], [21, 19, 20]])
        self.assertTrue(device.layout['tested'])
        self.assertEqual(len(device.layout['keys']), 12)

    def test_protocol_and_preservation_for_every_layout(self):
        for identity in s.LAYOUT_INDEX:
            with self.subTest(device=identity):
                device = s.Device(identity)
                pad = ProtocolPad(device)
                original = list(pad.data)
                self.assertEqual(pad.keymap(), original)
                self.assertEqual([p[0][2] | p[0][3] << 8 for p in pad.packets],
                                 list(range(0, device.keymap_len, 56)))
                self.assertTrue(all(p[0][4:] == (0, 0) and p[1] == 7 for p in pad.packets))
                pad.packets.clear()
                changed = list(original)
                for key in device.layout['keys'][:1]:
                    slot = key['index']
                    pad.set_key(slot, s.PROFILE_SWITCH)
                    changed[slot * 4:slot * 4 + 4] = s.PROFILE_SWITCH
                self.assertEqual(pad.keymap(), changed)
                for dial in device.layout['dials']:
                    self.assertEqual([dial['ccw'], dial['cw']], [dial['press'] + 2, dial['press'] + 1])
                    self.assertFalse(set(dial.values()) & {k['index'] for k in device.layout['keys']})
                    self.assertLess(max(dial.values()), device.slots)
                # Whole-map writes retain every unknown slot that was read.
                pad.packets.clear()
                if not device.slots:
                    with self.assertRaisesRegex(ValueError, "no addressable"):
                        pad.set_keymap([])
                    continue
                pad.set_keymap(changed)
                self.assertEqual(pad.data, changed)
                writes = [p for p, _ in pad.packets if p[0] == 9]
                self.assertEqual(len(writes), (device.keymap_len + 55) // 56)
                for packet in writes:
                    self.assertLessEqual(len(packet), 63)
                    self.assertEqual(packet[1], len(packet[7:]) + 3)
                    self.assertEqual(packet[4:7], (0, 0, 0))
                if device.modes:
                    self.assertEqual(pad.rgb(), pad.colours)
                    rgb = list(reversed(pad.colours))
                    pad.packets.clear()
                    pad.set_rgb(rgb)
                    self.assertEqual(pad.colours, rgb)
                    writes = [p for p, _ in pad.packets if p[0] in (18, 20)]
                    self.assertEqual(len(writes), (device.rgb_len + 55) // 56)
                    for n, packet in enumerate(writes):
                        self.assertEqual(packet[2] | packet[3] << 8, 56 * n)
                        self.assertLessEqual(len(packet), 63)
                        self.assertEqual(packet[0], 20 if device.layout['tested'] else 18)
                else:
                    pad.packets.clear()
                    self.assertEqual(pad.light(), [])
                    self.assertEqual(pad.rgb(), [])
                    self.assertEqual(pad.packets, [])
                    with self.assertRaises(ValueError):
                        pad.set_rgb([])

    def test_migration_split_is_lossless_and_idempotent(self):
        root = Path(self.folder.name)
        old = copy.deepcopy(s.DEFAULTS)
        old.update(version=1, appSlot=5, pollMs=450, nextShortcut='Ctrl+F1')
        old['keymaps']['2'] = list(range(92))
        old['profiles']['2'] = {'rgb': [3] * 36}
        old['apps'] = [{'id': 'old', 'keymap': list(range(92))}]
        raw = json.dumps(old)
        (root / 'config.json').write_text(raw)
        daemon = s.Daemon()
        settings = json.loads((root / 'settings.json').read_text())
        device = json.loads((root / 'devices/0816_2473/config.json').read_text())
        self.assertEqual(settings['version'], 2)
        self.assertEqual(settings['pollMs'], 450)
        self.assertNotIn('profiles', settings)
        self.assertNotIn('nextShortcut', device)
        self.assertEqual(device['keymaps'], old['keymaps'])
        self.assertEqual(device['apps'], old['apps'])
        self.assertEqual((root / 'config.json.v1-backup').read_text(), raw)
        self.assertFalse((root / 'config.json').exists())
        self.assertEqual(daemon.config['profiles'], old['profiles'])
        s.migrate_config()
        self.assertEqual((root / 'config.json.v1-backup').read_text(), raw)

    def test_device_switch_settings_and_write_counters_stay_isolated(self):
        other = next(i for i in s.LAYOUT_INDEX if i != s.DEFAULT_DEVICE and s.Device(i).slots > 0)
        daemon = s.Daemon()
        daemon.config.update(autoApply=False, indicatorBase=1.2)
        daemon.config['writes']['key'] = 7
        daemon.save_config()
        connected = [{'id': i, 'node': '/dev/fake-' + i} for i in (s.DEFAULT_DEVICE, other)]
        def make_pad(path, device):
            return Pad(device, count=3 if device.id == other else 6)
        with patch.object(s, 'find_devices', return_value=connected), patch.object(s, 'Keypad', side_effect=make_pad):
            daemon.use_device(other)
            self.assertEqual(daemon.device.id, other)
            self.assertEqual(daemon.slot, 2)
            self.assertEqual(daemon.count, 3)
            self.assertEqual(daemon.config['writes']['key'], 0)
            self.assertEqual(daemon.config['indicatorBase'], 0.6)
            daemon.config.update(autoApply=False, indicatorBase=0.9)
            daemon.config['writes']['key'] = 19
            daemon.use_device(s.DEFAULT_DEVICE)
            self.assertEqual(daemon.config['writes']['key'], 7)
            self.assertEqual(daemon.config['indicatorBase'], 1.2)
            daemon.use_device(other)
            self.assertEqual(daemon.config['writes']['key'], 19)
            self.assertEqual(daemon.config['indicatorBase'], 0.9)
            metadata = json.loads((daemon.device_folder / 'device.json').read_text())
            self.assertEqual(metadata['profileCnt'], 3)
            self.assertTrue((daemon.device_folder / 'backups').is_dir())
            daemon.disconnect()
            self.assertFalse(daemon.status()['connected'])
            self.assertIsNone(daemon.status()['device']['light'])
            self.assertEqual(json.loads((Path(self.folder.name) / 'settings.json').read_text())['preferredDevice'], other)

    def test_cross_device_import_rejected_before_mutation(self):
        daemon = s.Daemon()
        document = daemon.export_keymaps()
        other = next(i for i in s.LAYOUT_INDEX if i != s.DEFAULT_DEVICE)
        document['device'] = other
        before = copy.deepcopy(daemon.config)
        with self.assertRaisesRegex(ValueError, 'different device'):
            daemon.import_keymaps(document)
        self.assertEqual(before, daemon.config)
        document['device'] = s.DEFAULT_DEVICE
        daemon.config = daemon.load_config(other)
        with self.assertRaisesRegex(ValueError, 'different device'):
            daemon.import_keymaps(document)
        del document['device']
        with self.assertRaisesRegex(ValueError, 'different device'):
            daemon.import_keymaps(document)

    def test_invalid_mode_and_colour_counts_are_rejected(self):
        daemon = s.Daemon()
        daemon.config['apps'] = [{'id': 'app', 'name': 'App'}]
        with self.assertRaisesRegex(ValueError, 'not listed'):
            daemon.handle({'op': 'set_light', 'app': 'app', 'mode': 99})
        with self.assertRaises(ValueError):
            daemon.handle({'op': 'set_keys', 'app': 'app', 'colors': ['#ffffff'] * 11})
        with self.assertRaises(ValueError):
            daemon.handle({'op': 'set_keys', 'app': 'app', 'key': 12, 'color': '#ffffff'})
        daemon.device = s.Device('342d_e451')
        with self.assertRaisesRegex(ValueError, 'no lighting'):
            daemon.handle({'op': 'set_light', 'app': 'app', 'mode': 0})

    def test_sparse_mode_values_and_live_rgb_gaps(self):
        daemon = s.Daemon()
        daemon.device = s.Device('0461_4001')
        daemon.pad = Pad(daemon.device)
        daemon.profile = 0
        daemon.config['autoApply'] = True
        # Gaps remain from hardware even when an offline record has defaults.
        original = list(daemon.pad.colours)
        named = {k['index'] for k in daemon.device.layout['keys']}
        daemon.config['profiles']['0'] = {'rgb': [0] * daemon.device.rgb_len}
        daemon.apply()
        for index in range(daemon.device.led_slots):
            self.assertEqual(daemon.pad.colours[3 * index:3 * index + 3], [0] * 3 if index in named else original[3 * index:3 * index + 3])
        daemon.refresh_leds()
        self.assertEqual(daemon.pad.colours[3:6], original[3:6])
        daemon.pad = None
        daemon.config['apps'] = [{'id': 'app', 'name': 'App'}]
        daemon.device = s.Device('0461_4003')
        daemon.device_light = daemon.device_rgb = None
        daemon.handle({'op': 'set_light', 'app': 'app', 'mode': 13})
        self.assertEqual(daemon.config['apps'][0]['light'][2], 13)
        with self.assertRaisesRegex(ValueError, 'not listed'):
            daemon.handle({'op': 'set_light', 'app': 'app', 'mode': 9})

    def test_unreadable_device_config_cannot_relabel_previous_settings(self):
        daemon = s.Daemon()
        daemon.config['keymaps']['0'] = list(range(92))
        daemon.save_config()
        previous = copy.deepcopy(daemon.config)
        folder = Path(self.folder.name) / 'devices/0461_4001'
        folder.mkdir(parents=True)
        (folder / 'config.json').write_text('{broken')
        with self.assertRaises(ValueError):
            daemon.load_config('0461_4001')
        self.assertEqual(daemon.device.id, s.DEFAULT_DEVICE)
        self.assertEqual(daemon.config, previous)

    def test_selecting_device_while_paused_does_not_open_hardware(self):
        daemon = s.Daemon()
        daemon.manual_pause = True
        other = '0461_4001'
        with patch.object(s, 'find_devices', return_value=[{'id': other, 'node': '/dev/fake'}]), patch.object(s, 'Keypad') as opened:
            daemon.use_device(other)
            opened.assert_not_called()
        self.assertEqual(daemon.device.id, other)
        self.assertEqual(daemon.config['preferredDevice'], other)
        self.assertIsNone(daemon.pad)
        self.assertTrue(daemon.paused)

    def test_cli_device_commands_and_all_colours_use_runtime_capabilities(self):
        from contextlib import redirect_stdout
        import io
        daemon = s.Daemon()
        with patch.object(s, 'call', return_value={'ok': True, 'status': daemon.status()}) as request, redirect_stdout(io.StringIO()):
            self.assertEqual(s.main(['status', '--json']), 0)
            self.assertEqual(s.main(['devices', '--json']), 0)
            request.assert_called_with({'op': 'devices'})
            self.assertEqual(s.main(['use', '0461_4001']), 0)
            request.assert_called_with({'op': 'use', 'id': '0461_4001'})
            self.assertEqual(s.main(['keys', '--all', '#123456']), 0)
            request.assert_called_with({'op': 'set_keys', 'all': '#123456'})
            self.assertEqual(s.main(['app-lock', '--id', 'app']), 0)
            request.assert_called_with({'op': 'app_lock', 'app': 'app'})
            self.assertEqual(s.main(['app-lock']), 0)
            request.assert_called_with({'op': 'app_lock', 'app': None})

    def test_config_count_fallback_and_layer_count(self):
        pad = ProtocolPad(s.Device())
        reply = bytearray(64)
        reply[9:11] = (106, 0)
        reply[15:19] = (0, 2, 4, 1)
        pad.command = lambda *args: reply
        with patch('sys.stderr') as errors:
            self.assertEqual(pad.config()['count'], 6)
            self.assertTrue(errors.write.called)
        self.assertEqual(pad.device.layer_count, 4)
        reply[15] = 9
        self.assertEqual(pad.config()['count'], 9)
        self.assertEqual(pad.device.profile_count, 9)

    def test_detection_filters_unknown_ids_and_non_vendor_interfaces(self):
        self.found.stop()
        nodes = ['/sys/class/hidraw/hidraw%d' % n for n in range(3)]
        def read_text(path):
            return 'HID_ID=0003:00000816:00002473' if 'hidraw2' not in str(path) else 'HID_ID=0003:0000FFFF:0000EEEE'
        def read_bytes(path):
            return bytes.fromhex('0600ff') if 'hidraw1' not in str(path) else bytes.fromhex('050109')
        with patch.object(s.glob, 'glob', return_value=nodes), patch.object(Path, 'read_text', read_text), patch.object(Path, 'read_bytes', read_bytes):
            self.assertEqual(s.find_devices(), [{'id': s.DEFAULT_DEVICE, 'node': '/dev/hidraw0', **s.LAYOUT_INDEX[s.DEFAULT_DEVICE]}])



class AppSlotAndExport(unittest.TestCase):
    """App slot in the cycle, window-aware entry/exit, and full export/import."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for target, value in ((s, 'CONFIG_DIR'), ):
            started = patch.object(target, value, self.folder.name)
            started.start()
            self.addCleanup(started.stop)
        for name, value in (('holders', ''), ('find_devices', [])):
            started = patch.object(s, name, return_value=value)
            started.start()
            self.addCleanup(started.stop)
        started = patch.object(s.Daemon, 'load_config', return_value=copy.deepcopy(s.DEFAULTS))
        started.start()
        self.addCleanup(started.stop)
        self.d = s.Daemon()
        self.d.pad = Pad()
        self.d.profile = 0
        self.d.config['autoApply'] = False
        self.binding = s.shortcut_binding('Ctrl+C')
        self.app = {'id': 'zen', 'name': 'Zen', 'appId': 'zen', 'keymap': self.binding * 23}
        self.default = {'id': 'def', 'name': 'Default', 'default': True, 'keymap': [0x13, 1, 0, 0] * 23}
        self.d.config['apps'] = [self.app]

    def test_slot_is_ticked_and_in_cycle_while_window_aware(self):
        profiles = self.d.status()['profiles']
        self.assertTrue(profiles[5]['allowed'] and profiles[5]['slot'] and profiles[5]['slotReserved'])
        self.d.config['appsEnabled'] = False
        profiles = self.d.status()['profiles']
        self.assertFalse(profiles[5]['slot'])
        self.assertTrue(profiles[5]['slotReserved'])

    def test_stepping_onto_slot_loads_matching_app(self):
        self.d.window, self.d.window_key = {'appId': 'zen'}, ('zen', 0)
        self.d.profile = self.d.pad.profile = 4
        self.d.handle({'op': 'step', 'delta': 1})
        self.assertEqual(self.d.profile, 5)
        self.assertIs(self.d.app, self.app)
        self.assertEqual(self.d.pad.maps[5], self.app['keymap'])
        self.assertIsNone(self.d.suspended_key)

    def test_stepping_skips_slot_when_nothing_matches(self):
        self.d.window, self.d.window_key = {'appId': 'other'}, ('other', 0)
        self.d.profile = self.d.pad.profile = 4
        self.d.handle({'op': 'step', 'delta': 1})
        self.assertEqual(self.d.profile, 0)
        self.assertIsNone(self.d.app)

    def test_pad_key_onto_slot_resumes_window_aware(self):
        self.d.window, self.d.window_key = {'appId': 'zen'}, ('zen', 0)
        self.d.suspended_key = ('zen', 0)          # the user had picked a profile by hand
        self.d.pad.profile = 5
        self.d.on_profile(5, 4)
        self.assertIs(self.d.app, self.app)
        self.assertIsNone(self.d.suspended_key)

    def test_only_slot_needs_default(self):
        with self.assertRaises(ValueError):
            self.d.handle({'op': 'set_allowed', 'profiles': [5]})
        self.d.config['apps'].append(self.default)
        self.d.handle({'op': 'set_allowed', 'profiles': [5]})
        self.assertEqual(self.d.allowed(), [5])
        self.assertEqual(self.d.profile, 5)        # profile 1 left the cycle: Default loaded
        self.assertIs(self.d.app, self.default)
        self.d.handle({'op': 'step', 'delta': 1})
        self.assertEqual(self.d.profile, 5)

    def test_picking_profile_from_widget_leaves_window_aware(self):
        self.d.config['apps'].append(self.default)
        self.d.handle({'op': 'apps_enter'})
        self.assertIs(self.d.app, self.default)
        self.d.handle({'op': 'set_profile', 'profile': 2, 'leaveApps': True})
        self.assertFalse(self.d.config['appsEnabled'])
        self.assertIsNone(self.d.app)
        self.assertEqual(self.d.profile, 2)
        self.d.handle({'op': 'apps_enter'})
        self.assertTrue(self.d.config['appsEnabled'])
        self.assertIs(self.d.app, self.default)
        self.assertEqual(self.d.profile, 5)

    def test_icon_can_be_set_and_reset(self):
        self.d.handle({'op': 'app_update', 'id': 'zen', 'fields': {'icon': '/tmp/my.png'}})
        self.assertEqual(self.app['icon'], '/tmp/my.png')
        with patch.object(s, 'desktop_icon', return_value='zen-browser'):
            self.d.handle({'op': 'app_update', 'id': 'zen', 'fields': {'icon': ''}})
        self.assertEqual(self.app['icon'], 'zen-browser')

    def test_export_reads_unread_profiles_and_roundtrips(self):
        self.d.config['keymaps'] = {'0': list(self.d.pad.maps[0])}
        self.d.pad.maps[3] = self.binding * 23
        document = s.read_archive(s.write_archive(self.d.handle({'op': 'export_all'})['export']))
        self.assertEqual(sorted(document['config']['keymaps'], key=int), [str(p) for p in range(6)])
        self.assertEqual(document['config']['keymaps']['3'], self.binding * 23)
        self.assertEqual(document['config']['apps'][0]['id'], 'zen')
        self.assertNotIn('writes', document['config'])
        self.assertEqual(self.d.profile, 0)        # back where it started
        self.assertEqual(self.d.pad.profile, 0)

    def test_import_replaces_everything_writes_pad_and_keeps_previous_in_temp(self):
        document = self.d.handle({'op': 'export_all'})['export']
        document['config']['apps'] = [dict(self.default)]
        document['config']['keymaps']['2'] = self.binding * 23
        document['config']['allowed'] = [0, 2]
        self.d.config['writes']['keymap'] = 7
        self.d.handle({'op': 'import_all', 'export': s.read_archive(s.write_archive(document))})
        self.assertEqual([r['id'] for r in self.d.config['apps']], ['def'])
        self.assertEqual(self.d.pad.maps[2], self.binding * 23)
        self.assertEqual(self.d.config['allowed'], [0, 2])
        self.assertGreaterEqual(self.d.config['writes']['keymap'], 7)
        previous = Path(self.folder.name, 'devices', self.d.device.id, 'temp', 'before-import.tar.gz')
        self.assertEqual(s.read_archive(previous.read_bytes())['config']['apps'][0]['id'], 'zen')
        self.assertIs(self.d.app, self.d.config['apps'][0])   # window-aware on, Default loaded

    def test_import_rejects_other_devices_and_offline_keymaps(self):
        document = self.d.handle({'op': 'export_all'})['export']
        with self.assertRaises(ValueError):
            self.d.import_all(dict(document, device='36ae_0001'))
        self.d.pad = None
        with self.assertRaises(s.DeviceError):
            self.d.import_all(document)
        self.assertEqual(self.d.config['apps'], [self.app])
        self.assertFalse(Path(self.folder.name, 'devices', self.d.device.id, 'temp').exists())

    def test_archive_reader_rejects_other_files(self):
        with self.assertRaises(ValueError):
            s.read_archive(b'not an archive')


class WidgetContract(unittest.TestCase):
    def test_widget_accepts_the_service_status_version(self):
        qml = (Path(__file__).resolve().parents[1] / 'package/contents/ui/main.qml').read_text()
        self.assertIn('result.version !== %d)' % s.SCHEMA, qml)


if __name__ == '__main__':
    unittest.main()
