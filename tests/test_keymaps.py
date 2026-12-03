"""Protocol and service checks using an in-memory pad; never opens hidraw."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package/contents/code'))
import sdcx_keypad as s


class Pad:
    def __init__(self):
        self.path = '/dev/fake-sdcx'
        self.foreign_at = 0
        self.writes = dict.fromkeys(s.DEFAULTS['writes'], 0)
        self.profile = 0
        self.maps = [[0x13, 0, 0, 0] * 23 for _ in range(6)]
        self.lighting = [1, 0, 1, 4, 2, 0, 0, 0, 0, 0, 255]
        self.colours = [255] * 36
        self.log = []
        self.reject = False
        self.ignore_switch = False

    def config(self):
        return {'profile': self.profile}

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

    def test_packet_and_counter(self):
        pad = object.__new__(s.Keypad)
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


if __name__ == '__main__':
    unittest.main()
