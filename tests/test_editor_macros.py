"""Editor action and recording logic, without a socket, display or HID device."""
import json
import unittest
from unittest.mock import patch

from test_keymaps import s
try:
    import sdcx_keypad_editor as ui
    from PySide6.QtCore import QObject
except ImportError:
    ui = None


@unittest.skipIf(ui is None, 'PySide6 is optional outside the editor')
class EditorMacros(unittest.TestCase):
    def setUp(self):
        self.editor = ui.Editor.__new__(ui.Editor)
        QObject.__init__(self.editor)
        self.editor._macros = [[] for _ in range(32)]
        self.editor._macro_names = ['M%d' % i for i in range(16)]
        self.editor._macro_dirty = False
        self.editor._record_keys = set()
        self.editor._record_at = None
        self.editor._error = ''

    def test_tap_order_editing_labels_and_capacity(self):
        e = self.editor
        e.addTap(0, 'Ctrl+C')
        self.assertEqual([(a['code'], a['down']) for a in e.macros[0]],
                         [(224, True), (6, True), (6, False), (224, False)])
        self.assertEqual(e.actionLabel(e.macros[0][0]), 'Press Ctrl')
        e.macroDelay(0, 0, 123)
        e.moveAction(0, 0, 1)
        self.assertEqual(e.macros[0][1]['delay'], 123)
        e.removeAction(0, 1)
        e.renameMacro(0, 'Copy')
        self.assertTrue(e.macroDirty)
        self.assertEqual(e.macroNames[0], 'Copy')
        for code, label in ((255, 'Scroll Left'), (1, 'Scroll Right')):
            self.assertEqual(e.actionLabel(dict(kind=5, code=code)), label)
        e._macros[1] = [dict(kind=2, code=4, down=True, delay=0)] * 1005
        e.addTap(0, 'A')
        self.assertEqual(e.macroUsed, 1008)
        self.assertIn('capacity', e.error)

    def test_record_timing_modifiers_repeat_and_stop_releases(self):
        e = self.editor
        e.startRecording()
        with patch.object(ui.time, 'monotonic', side_effect=[1.0, 1.025, 1.080]):
            e.recordKey(0, 0x01000021, 0, True, -1)  # Ctrl
            e.recordKey(0, ord('C'), 0, True, -1)
            e.recordKey(0, ord('C'), 0, True, -1)  # repeat ignored
            e.recordKey(0, ord('C'), 0, False, -1)
        e.stopRecording(0)
        self.assertEqual([(a['code'], a['down'], a['delay']) for a in e.macros[0]],
                         [(224, True, 25), (6, True, 55), (6, False, 0), (224, False, 0)])
        self.assertFalse(e._record_keys)
        e.startRecording()
        with patch.object(ui.time, 'monotonic', side_effect=[2, 3]):
            e.recordKey(1, ord('A'), 0, True, 50)
            e.recordKey(1, ord('A'), 0, False, 50)
        self.assertEqual(e.macros[1][0]['delay'], 50)

    def test_record_uses_physical_keys_and_errors_clear(self):
        e = self.editor
        e.startRecording()
        # Shift+7 arrives as Key_Ampersand; the scan code (evdev + 8) says which key it was.
        e.recordKey(0, 0x01000020, 42 + 8, True, 10)
        e.recordKey(0, ord('&'), 8 + 8, True, 10)
        e.recordKey(0, 0x01000053, 125 + 8, True, 10)  # left Meta (Super_L)
        self.assertEqual(e.error, '')
        self.assertEqual([a['code'] for a in e.macros[0]], [225, 36, 227])
        e.stopRecording(0)
        e.addTap(0, '')
        self.assertIn('Record a key', e.error)
        e.addTap(0, 'Ctrl+C')
        self.assertEqual(e.error, '')
        e.addTap(0, 'Shift+&')
        self.assertTrue(e.error)

    def test_app_lock_requests_share_service_state(self):
        e = self.editor
        e._target = {'app': 'test-app'}
        with patch.object(e, 'request') as request:
            e.setAppLocked(True)
            request.assert_called_once_with({'op': 'app_lock', 'app': 'test-app'})
            request.reset_mock()
            # Unlock remains possible after navigating to a profile.
            e._target = {'profile': 0}
            e.setAppLocked(False)
            request.assert_called_once_with({'op': 'app_lock', 'app': None})
            request.reset_mock()
            e.setAppLocked(True)
            request.assert_not_called()
        e.clearError()
        self.assertEqual(e.error, '')

    def test_next_and_previous_profile_entries_send_widget_shortcuts(self):
        e = self.editor
        e._target = {'profile': 0}
        e.next_sequence = None
        e.prev_sequence = 'Ctrl+Alt+Shift+F10'  # from the widget; wins over the service
        e._state = {'nextShortcut': 'Ctrl+Alt+Shift+F12', 'prevShortcut': 'Ctrl+Alt+Shift+F11',
                    'device': {'slots': 2}, 'macroNames': ['M%d' % i for i in range(16)]}
        nxt = ui.service.shortcut_binding('Ctrl+Alt+Shift+F12')
        prev = ui.service.shortcut_binding('Ctrl+Alt+Shift+F10')
        with patch.object(e, 'request') as request:
            e.applyKey(1, 'macro', '{"index": 16, "mode": 0, "count": 1}')
            request.assert_called_once_with({'op': 'key_set', 'profile': 0, 'slot': 1, 'binding': nxt}, True)
            request.reset_mock()
            e.applyKey(1, 'macro', '{"index": 17, "mode": 0, "count": 1}')
            self.assertEqual(request.call_args[0][0]['binding'], prev)
            request.reset_mock()
            e.applyKey(1, 'macro', '{"index": 3, "mode": 1, "count": 1}')
            self.assertEqual(request.call_args[0][0]['binding'], [0x60, 3, 1, 1])
        e._data = nxt + prev
        self.assertEqual(e.labels, ['Next profile', 'Previous profile'])
        self.assertEqual(e.binding(0), {'kind': 'macro', 'value': '{"index": 16, "count": 1, "mode": 0}'})
        self.assertEqual(json_index(e.binding(1)), 17)
        self.assertTrue(e.hasExit(1, 'disabled', ''))
        self.assertFalse(e.hasExit(0, 'macro', '{"index": 17, "mode": 0, "count": 1}'))
        e.prev_sequence = ''
        with patch.object(e, 'request') as request:
            e.applyKey(1, 'macro', '{"index": 17, "mode": 0, "count": 1}')
            request.assert_not_called()
        self.assertIn('previous profile shortcut', e.error)

    def test_record_reserves_release_capacity(self):
        e = self.editor
        e._macros[1] = [dict(kind=2, code=4, down=True, delay=0)] * 1006
        e.startRecording()
        e.recordKey(0, ord('A'), 0, True, 50)
        e.recordKey(0, ord('B'), 0, True, 50)
        self.assertIn('capacity', e.error)
        e.stopRecording(0)
        self.assertEqual(e.macroUsed, 1008)
        self.assertEqual([(a['code'], a['down']) for a in e.macros[0]], [(4, True), (4, False)])

    def test_received_macros_refresh_after_import_and_poll_preserves_edits(self):
        e = self.editor
        e._state, e._data = {}, []
        e._message = ''
        e.addTap(0, 'A')
        self.assertTrue(e.macroDirty)
        # Ordinary status polling must never replace a local edit.
        e.received((dict(ok=True, status=dict(macroNames=e.macroNames)), False))
        self.assertTrue(e.macroDirty)
        self.assertEqual(len(e.macros[0]), 2)
        imported = [[] for _ in range(32)]
        imported[3] = [dict(kind=2, code=6, down=True, delay=0)]
        e.received((dict(ok=True, status=dict(macros=imported, macroNames=e.macroNames)), False))
        self.assertFalse(e.macroDirty)
        self.assertEqual(e.macros, imported)
        e.renameMacro(3, 'C')
        e.received((dict(ok=False, error='Write failed', status={}), False))
        self.assertTrue(e.macroDirty)
        self.assertEqual(e.macroNames[3], 'C')


def json_index(binding):
    return json.loads(binding['value'])['index']
