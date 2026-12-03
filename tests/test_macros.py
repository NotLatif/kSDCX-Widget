"""Shared macro area tests: only in-memory pads, never hidraw."""
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_keymaps import Pad, ProtocolPad, s


def fixture():
    # Independently constructed vendor encoding: header offsets, little endian
    # delays, press/release, unknown kind/usage, horizontal wheel naming.
    raw = bytearray([255] * 64 + [0] * 4032)
    raw[0:2] = bytes([64, 0])
    raw[6:8] = bytes([80, 0])
    raw[64:84] = bytes([10, 0, 66, 224, 20, 0, 66, 6,
                        30, 0, 2, 6, 40, 0, 130, 224,
                        255, 255, 0xFD, 251])
    return bytes(raw)


class MacroCodec(unittest.TestCase):
    def test_vendor_fixture_roundtrip_and_unknowns(self):
        area = fixture()
        macros = s.decode_macros(area)
        self.assertEqual(macros[0][0], dict(delay=10, kind=2, down=True, code=224))
        self.assertEqual(macros[3][0], dict(delay=65535, kind=61, down=True, code=251))
        self.assertEqual(s.encode_macros(macros), area)

    def test_empty_and_invalid_offsets_and_terminator(self):
        area = bytearray(s.encode_macros([[] for _ in range(16)]))
        self.assertEqual(area[:64], bytes([255] * 64))
        self.assertEqual(s.decode_macros(bytes(area)), [[] for _ in range(32)])
        for offset in (0, 1, 63, 4096, 4097, 65535):
            area[:2] = offset.to_bytes(2, 'little')
            self.assertEqual(s.decode_macros(area)[0], [])
        area[:2] = (64).to_bytes(2, 'little')
        area[64:68] = bytes([1, 0, 0, 5])
        self.assertEqual(s.decode_macros(area)[0], [])

    def test_capacity_and_validation(self):
        action = dict(delay=0, kind=2, down=True, code=4)
        macros = [[] for _ in range(16)]
        macros[0] = [action] * 1008
        self.assertEqual(len(s.decode_macros(s.encode_macros(macros))[0]), 1008)
        macros[0].append(action)
        with self.assertRaisesRegex(ValueError, 'capacity'):
            s.encode_macros(macros)
        for field, value in (('kind', 64), ('delay', -1), ('code', 256), ('down', 1), ('delay', True)):
            bad = dict(action, **{field: value})
            with self.assertRaises(ValueError):
                s.encode_macros([[bad]] + [[] for _ in range(15)])

    def test_bindings_and_names(self):
        names = ['M%d' % i for i in range(16)]
        names[3] = 'Copy-paste'
        self.assertEqual(s.binding_label([96, 3, 1, 0], names), 'M3 · Copy-paste ×1')
        for mode, label in ((0, '×2'), (1, 'while held'), (2, 'until any key'), (3, 'until pressed again')):
            binding = s.encode_binding('macro', json.dumps(dict(index=3, mode=mode, count=2)))
            s.validate_binding(binding)
            self.assertIn(label, s.binding_label(binding, names))
        for binding in ([96, 16, 1, 0], [96, 0, 0, 0], [96, 0, 1, 4]):
            with self.assertRaises(ValueError):
                s.validate_binding(binding)

    def test_protocol_chunks_offset_and_verify(self):
        pad = ProtocolPad(s.Device())
        self.assertEqual(pad.macro_area(), s.encode_macros([[] for _ in range(16)]))
        reads = [p for p, _ in pad.packets]
        self.assertEqual([p[2] | p[3] << 8 for p in reads], list(range(0, 4096, 56)))
        self.assertEqual(reads[-1][1], 8)
        pad.packets.clear()
        pad.set_macro_area(fixture())
        writes = [p for p, _ in pad.packets if p[0] == 13]
        self.assertEqual([p[2] | p[3] << 8 for p in writes], list(range(0, 4096, 59)))
        self.assertEqual(len(writes[-1][4:]), 25)
        self.assertTrue(all(len(p) <= 63 and len(p[4:]) == p[1] for p in writes))
        self.assertEqual(pad.writes['macro'], 1)
        self.assertEqual(bytes(pad.macro_data), fixture())
        pad = Pad()
        pad.reject = True
        with self.assertRaisesRegex(s.DeviceError, 'verify'):
            pad.set_macro_area(fixture())
        pad.command = lambda *args: bytes(8)
        with self.assertRaisesRegex(s.DeviceError, 'Incomplete'):
            pad.macro_area()


class MacroService(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for obj, name, value in ((s, 'CONFIG_DIR', folder.name),):
            mocked = patch.object(obj, name, value)
            mocked.start()
            self.addCleanup(mocked.stop)
        for name, value in (('find_devices', []), ('holders', '')):
            mocked = patch.object(s, name, return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.d = s.Daemon()
        self.d.pad = Pad()
        self.d.profile = 0
        self.d.config['autoApply'] = False

    def test_write_backup_count_cache_and_noop(self):
        old = bytes(self.d.pad.macro_data)
        self.d.write_macros(fixture())
        backups = list((self.d.device_folder / 'backups').glob('macros-*.bin'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), old)
        self.assertEqual(self.d.config['macroArea'], fixture().hex())
        self.assertEqual(self.d.config['writes']['macro'], 1)
        self.d.write_macros(fixture())
        self.assertEqual(self.d.config['writes']['macro'], 1)
        loaded = self.d.clean_config(self.d.config, self.d.device)
        self.assertEqual(loaded['macros'], s.decode_macros(fixture()))

    def test_failed_verify_invalidates_cache_counts_attempt_and_keeps_backup(self):
        self.d.read_macros()
        self.d.pad.reject = True
        with self.assertRaises(s.DeviceError):
            self.d.write_macros(fixture())
        self.assertIsNone(self.d.config['macroArea'])
        self.assertIsNone(self.d.config['macros'])
        self.assertEqual(self.d.config['writes']['macro'], 1)
        self.assertTrue(list((self.d.device_folder / 'backups').glob('macros-*.bin')))

    def test_ops_and_reserved_slot_preservation(self):
        raw = bytearray(fixture())
        raw[40:42] = raw[6:8]  # Existing reserved slot 20 must survive editing slot 0.
        self.d.pad.macro_data[:] = raw
        self.d.handle(dict(op='macro_clear', index=0))
        self.assertEqual(self.d.config['macros'][20], s.decode_macros(raw)[20])
        self.d.handle(dict(op='macro_set', index=0, actions=s.decode_macros(fixture())[0]))
        before = self.d.config['writes']['macro']
        self.d.handle(dict(op='macro_rename', index=0, name='Copy'))
        self.assertEqual(self.d.config['macroNames'][0], 'Copy')
        self.assertEqual(self.d.config['writes']['macro'], before)

    def test_archive_roundtrip_preimport_reads_current_area_and_old_archive(self):
        self.d.pad.macro_data[:] = fixture()
        self.d.config['macroNames'][0] = 'Copy'
        doc = s.read_archive(s.write_archive(self.d.export_document()))
        self.assertEqual(doc['config']['macroArea'], fixture().hex())
        self.assertEqual(doc['config']['macroNames'][0], 'Copy')
        other = s.encode_macros([[] for _ in range(16)])
        self.d.pad.macro_data[:] = other
        self.d.import_all(doc)
        self.assertEqual(bytes(self.d.pad.macro_data), fixture())
        previous = s.read_archive((self.d.device_folder / 'temp/before-import.tar.gz').read_bytes())
        self.assertEqual(previous['config']['macroArea'], other.hex())
        old = copy.deepcopy(doc)
        for field in ('macroArea', 'macroNames', 'macros'):
            old['config'].pop(field, None)
        # The cached area can lag another configurator; keep the fresh read.
        self.d.config['macroArea'] = other.hex()
        self.d.config['macros'] = s.decode_macros(other)
        self.d.import_all(s.read_archive(s.write_archive(old)))
        self.assertEqual(self.d.config['macroArea'], fixture().hex())
        self.assertEqual(bytes(self.d.pad.macro_data), fixture())
        self.assertEqual(self.d.config['macroNames'][0], 'Copy')
        for area in ('00', 42, 'zz' * 4096):
            doc['config']['macroArea'] = area
            with self.assertRaises(ValueError):
                s.write_archive(doc)
            with self.assertRaises(ValueError):
                self.d.import_all(doc)

    def test_cli(self):
        status = dict(macros=s.decode_macros(fixture()), macroNames=s.macro_names({}))
        with patch.object(s, 'call', return_value=dict(ok=True, status=status)) as call, redirect_stdout(io.StringIO()):
            self.assertEqual(s.main(['macro', 'list', '--json']), 0)
            self.assertEqual(s.main(['macro', 'show', '3']), 0)
            self.assertEqual(s.main(['macro', 'rename', '3', 'Copy']), 0)
            call.assert_called_with(dict(op='macro_rename', index=3, name='Copy'))
            self.assertEqual(s.main(['macro', 'clear', '3']), 0)
            path = self.d.device_folder / 'actions.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(status['macros'][0]))
            self.assertEqual(s.main(['macro', 'set', '3', str(path)]), 0)
            call.assert_called_with(dict(op='macro_set', index=3, actions=status['macros'][0]))
