import os
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from Xlib import X
    from Xlib.ext import ge, xinput
    from wgestures.x11_ctrl import X11CtrlObserver
except ImportError:
    X11CtrlObserver = None


@unittest.skipIf(X11CtrlObserver is None, 'python-xlib unavailable')
class X11CtrlTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.enabled = True
        self.observer = X11CtrlObserver.__new__(X11CtrlObserver)
        self.observer.opcode = 131
        self.observer.ignored_sources = {5}
        self.observer.scroll_axes = {6: {3}}
        self.observer.allowed = lambda: self.enabled
        self.observer.on_tap = lambda: self.events.append('toggle')
        self.observer._sync_pending = 0
        self.observer._sync_epoch = 0
        self.observer._sync_atom = 10
        self.observer._sync_window = mock.Mock(id=500)
        self.observer.display = mock.Mock()
        self.observer.display.query_keymap.return_value = [0] * 32
        self.observer.display.xinput_query_device.return_value = SimpleNamespace(devices=[])
        # Use the production constructor's clock configuration for wire events.
        connection = self.observer.display
        connection.query_extension.return_value = SimpleNamespace(present=True, major_opcode=131)
        connection.screen.return_value.root.create_window.return_value = self.observer._sync_window
        connection.intern_atom.return_value = 10
        with mock.patch('wgestures.x11_ctrl.xinput.XIQueryVersion',
                return_value=SimpleNamespace(major_version=2, minor_version=1)), \
                mock.patch.object(X11CtrlObserver, '_ctrl_codes', return_value={37, 105}), \
                mock.patch.object(X11CtrlObserver, '_refresh_devices'):
            self.observer.__init__(connection, lambda: self.enabled,
                                   lambda: self.events.append('toggle'))
        self.observer.ignored_sources = {5}
        self.observer.scroll_axes = {6: {3}}
        self.marker()

    def marker(self):
        return self.observer.handle(SimpleNamespace(type=X.PropertyNotify,
            window=SimpleNamespace(id=500), atom=10, send_event=False))

    def raw(self, kind, code, timestamp, source=7, flags=0, mask=b''):
        data = struct.pack('=HIIHHII', 3, timestamp, code, source, len(mask)//4, flags, 0) + mask
        return self.observer.handle(SimpleNamespace(type=ge.GenericEventCode,
            extension=131, evtype=kind, data=data, send_event=False))

    def press(self, code=37, **kwargs):
        return self.raw(xinput.RawKeyPress, code, 1000, **kwargs)

    def release(self, code=37, **kwargs):
        return self.raw(xinput.RawKeyRelease, code, 1100, **kwargs)

    def test_wire_timestamp_and_left_right_keys(self):
        for code in (37, 105):
            self.press(code); self.release(code)
        self.assertEqual(self.events, ['toggle', 'toggle'])
        self.press()
        self.raw(xinput.RawKeyRelease, 37, 1450)
        self.assertEqual(len(self.events), 2)

    def test_wire_repeat_flag_cancels_tap(self):
        self.press()
        self.raw(xinput.RawKeyPress, 37, 1020, flags=xinput.KeyRepeat)
        self.release()
        self.assertEqual(self.events, [])

    def test_synthetic_source_never_toggles_and_cancels_a_pending_tap(self):
        self.press(source=5); self.release(source=5)
        self.press()
        self.raw(xinput.RawKeyPress, 54, 1050, source=5)
        self.release()
        self.assertEqual(self.events, [])

    def test_smooth_scroll_cancels_but_pointer_motion_does_not(self):
        self.press()
        self.raw(xinput.RawMotion, 0, 1030, source=6, mask=b'\x01\0\0\0')
        self.release()
        self.assertEqual(self.events, ['toggle'])
        self.press()
        self.raw(xinput.RawMotion, 0, 1030, source=6, mask=b'\x08\0\0\0')
        self.release()
        self.assertEqual(self.events, ['toggle'])

    def test_injected_held_key_blocks_a_physical_ctrl_tap(self):
        self.raw(xinput.RawKeyPress, 54, 950, source=5)
        self.press(); self.release()
        self.raw(xinput.RawKeyRelease, 54, 1150, source=5)
        self.assertEqual(self.events, [])

    def test_startup_hold_clears_without_creating_a_candidate(self):
        self.observer.tracker.reset_device('initial-keys', [37])
        self.release()
        self.assertEqual(self.events, [])
        self.press(); self.release()
        self.assertEqual(self.events, ['toggle'])

    def test_source_device_identity_prevents_cross_keyboard_taps(self):
        self.press(source=7)
        self.raw(xinput.RawKeyPress, 37, 1040, source=8)
        self.release(source=8); self.release(source=7)
        self.assertEqual(self.events, [])

    def test_disabling_before_release_cannot_toggle(self):
        self.press()
        self.enabled = False
        self.release()
        self.enabled = True
        self.release()
        self.assertEqual(self.events, [])

    def test_timestamp_wrap_accepts_short_tap(self):
        self.raw(xinput.RawKeyPress, 37, 0xffffffd0)
        self.raw(xinput.RawKeyRelease, 37, 52)
        self.assertEqual(self.events, ['toggle'])

    def test_exact_400_ms_boundary_is_inclusive(self):
        for start in (1100, 1234567, 0xffffffd0):
            with self.subTest(start=start):
                self.events.clear()
                self.raw(xinput.RawKeyPress, 37, start)
                self.raw(xinput.RawKeyRelease, 37, (start + 400) & 0xffffffff)
                self.assertEqual(self.events, ['toggle'])

    def test_long_and_backwards_timestamps_do_not_toggle(self):
        for start, end in ((1100, 1501), (0xffffffd0, 353), (1100, 1099)):
            self.raw(xinput.RawKeyPress, 37, start)
            self.raw(xinput.RawKeyRelease, 37, end)
        self.assertEqual(self.events, [])

    def test_resynchronize_rejects_queued_complete_tap_before_marker(self):
        self.observer.synchronize()
        self.press(); self.release()
        self.assertEqual(self.events, [])
        self.assertTrue(self.marker())
        self.press(); self.release()
        self.assertEqual(self.events, ['toggle'])

    def test_multiple_boundaries_wait_for_latest_marker_and_preserve_parity(self):
        self.observer.synchronize()
        self.observer.synchronize()
        self.marker()
        self.press(); self.release()
        self.assertEqual(self.events, [])
        self.marker()
        self.press(); self.release(); self.press(); self.release()
        self.assertEqual(self.events, ['toggle', 'toggle'])

    def test_candidate_cannot_straddle_boundary_and_other_events_pass_through(self):
        self.press()
        self.observer.synchronize()
        self.assertFalse(self.observer.handle(SimpleNamespace(type=X.ButtonPress)))
        self.assertFalse(self.observer.handle(SimpleNamespace(type=X.PropertyNotify,
            window=SimpleNamespace(id=999), atom=10, send_event=False)))
        self.marker()
        self.release()
        self.assertEqual(self.events, [])

    def test_snapshot_held_key_stays_blocking_after_old_events_are_discarded(self):
        keys = [0] * 32
        keys[54 // 8] = 1 << (54 % 8)
        self.observer.display.query_keymap.return_value = keys
        self.observer.synchronize()
        self.raw(xinput.RawKeyPress, 54, 950)
        self.marker()
        self.press(); self.release()
        self.assertEqual(self.events, [])
        self.raw(xinput.RawKeyRelease, 54, 1200)
        self.press(); self.release()
        self.assertEqual(self.events, ['toggle'])

    def test_private_marker_window_is_destroyed_on_initialization_failure(self):
        connection = mock.Mock()
        connection.query_extension.return_value = SimpleNamespace(present=True, major_opcode=131)
        connection.keysym_to_keycode.return_value = 37
        window = connection.screen.return_value.root.create_window.return_value
        with mock.patch('wgestures.x11_ctrl.xinput.XIQueryVersion',
                return_value=SimpleNamespace(major_version=2, minor_version=1)), \
                mock.patch.object(X11CtrlObserver, '_refresh_devices', side_effect=RuntimeError('fixture')):
            with self.assertRaisesRegex(RuntimeError, 'fixture'):
                X11CtrlObserver(connection, lambda: True, lambda: None)
        window.destroy.assert_called_once()


if __name__ == '__main__':
    unittest.main()
