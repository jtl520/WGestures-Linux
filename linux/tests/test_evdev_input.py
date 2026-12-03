import os
import sys
import unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from wgestures.evdev_input import MouseFilter, EV_KEY, EV_REL, EV_SYN, SYN_REPORT, SYN_DROPPED


class EvdevInputTests(unittest.TestCase):
    def setUp(self):
        self.events, self.gestures = [], []
        self.filt = MouseFilter(lambda *e: self.events.append(e), lambda *g: self.gestures.append(g))

    def send(self, *events):
        for event in events: self.filt.process(*event)

    def test_short_click_replayed_once(self):
        self.send((EV_KEY, 273, 1), (EV_SYN, 0, 0))
        self.assertFalse(any(e[0] == EV_KEY for e in self.events))
        self.send((EV_KEY, 273, 0), (EV_SYN, 0, 0))
        self.assertEqual([e for e in self.events if e[0] == EV_KEY], [(EV_KEY, 273, 1), (EV_KEY, 273, 0)])
        self.assertIsNone(self.gestures[0][1])

    def test_gesture_consumes_trigger_but_preserves_motion(self):
        self.send((EV_KEY, 273, 1), (EV_REL, 1, -50), (EV_SYN, 0, 0), (EV_KEY, 273, 0), (EV_SYN, 0, 0))
        self.assertEqual(self.gestures[0][1]['directions'], ['up'])
        self.assertFalse(any(e[0] == EV_KEY for e in self.events))
        self.assertIn((EV_REL, 1, -50), self.events)

    def test_xy_frame_is_one_diagonal_sample(self):
        self.send((EV_KEY, 273, 1), (EV_REL, 0, 50), (EV_REL, 1, -50), (EV_SYN, 0, 0), (EV_KEY, 273, 0), (EV_SYN, 0, 0))
        self.assertEqual(self.gestures[0][1]['directions'], ['up-right'])

    def test_unrelated_button_and_wheel_pass_through(self):
        events = [(EV_KEY, 272, 1), (EV_REL, 8, 1), (EV_KEY, 272, 0), (EV_SYN, 0, 0)]
        self.send(*events)
        self.assertEqual(self.events, events)

    def test_pause_and_panel_surface_preserve_clicks(self):
        for disabled in [True, False]:
            self.events.clear()
            self.filt.enabled = not disabled
            self.filt.on_begin = lambda: {'passthrough': True}
            self.send((EV_KEY, 273, 1), (EV_KEY, 273, 0))
            self.assertEqual(self.events, [(EV_KEY, 273, 1), (EV_KEY, 273, 0)])

    def test_middle_panel_keeps_buttons_balanced(self):
        panels = []
        self.filt.on_panel = lambda: panels.append(True)
        self.filt.middle_panel = True
        self.send((EV_KEY, 274, 1), (EV_KEY, 274, 0))
        self.assertEqual(panels, [True])
        self.assertEqual(self.events, [])

    def test_unplug_releases_forwarded_buttons_and_cancels_trigger(self):
        self.send((EV_KEY, 272, 1), (EV_KEY, 273, 1))
        self.filt.release()
        self.assertIn((EV_KEY, 272, 0), self.events)
        self.assertIsNone(self.filt.active)
        self.assertEqual(self.gestures, [])

    def test_overflow_requires_reopen_instead_of_guessing_state(self):
        with self.assertRaises(RuntimeError): self.send((EV_SYN, SYN_DROPPED, 0))

    def test_fast_click_followed_by_gesture_does_not_use_timing_guard(self):
        self.send((EV_KEY, 273, 1), (EV_KEY, 273, 0), (EV_SYN, SYN_REPORT, 0),
                  (EV_KEY, 273, 1), (EV_REL, 0, 80), (EV_SYN, SYN_REPORT, 0), (EV_KEY, 273, 0), (EV_SYN, SYN_REPORT, 0))
        self.assertEqual(self.gestures[1][1]['directions'], ['right'])

    def test_release_frame_includes_motion_before_or_after_button(self):
        for release_first in (False, True):
            with self.subTest(release_first=release_first):
                self.setUp()
                self.send((EV_KEY, 273, 1), (EV_SYN, SYN_REPORT, 0))
                motion = [(EV_REL, 0, 80), (EV_REL, 1, -80)]
                release = [(EV_KEY, 273, 0)]
                self.send(*(release + motion if release_first else motion + release))
                self.assertEqual(self.gestures, [])
                self.send((EV_SYN, SYN_REPORT, 0))
                self.assertEqual(len(self.gestures), 1)
                self.assertEqual(self.gestures[0][1]['directions'], ['up-right'])
                self.assertEqual(self.gestures[0][1]['end'], (80, -80))
                self.assertFalse(any(e[0] == EV_KEY for e in self.events))

    def test_cancel_pending_release_does_not_execute_or_leak_motion(self):
        self.send((EV_KEY, 273, 1), (EV_SYN, SYN_REPORT, 0),
                  (EV_KEY, 273, 0), (EV_REL, 0, 80))
        self.filt.release()
        self.send((EV_SYN, SYN_REPORT, 0))
        self.assertEqual(self.gestures, [])
        self.assertEqual((self.filt.x, self.filt.y), (0, 0))

    def test_two_short_clicks_are_replayed_once_each(self):
        for _ in range(2):
            self.send((EV_KEY, 273, 1), (EV_SYN, SYN_REPORT, 0),
                      (EV_KEY, 273, 0), (EV_SYN, SYN_REPORT, 0))
        self.assertEqual([e for e in self.events if e[0] == EV_KEY],
                         [(EV_KEY, 273, 1), (EV_KEY, 273, 0)] * 2)
        self.assertEqual(len(self.gestures), 2)

class EvdevDeviceTests(unittest.TestCase):
    def test_keyboard_and_absolute_devices_are_not_grabbed(self):
        from types import SimpleNamespace
        from wgestures.evdev_backend import eligible
        codes = SimpleNamespace(EV_REL=2, EV_KEY=1, REL_X=0, REL_Y=1, BTN_LEFT=272)
        def device(name, caps):
            return SimpleNamespace(name=name, capabilities=lambda: caps)
        self.assertTrue(eligible(device('mouse', {2: [0, 1], 1: [272]}), codes))
        self.assertFalse(eligible(device('keyboard', {1: [30]}), codes))
        self.assertFalse(eligible(device('tablet', {3: [0, 1], 1: [272]}), codes))
        self.assertFalse(eligible(device('CrossGestures virtual mouse', {2: [0, 1], 1: [272]}), codes))

    def test_failed_session_probe_disables_capture(self):
        from unittest import mock
        from wgestures.evdev_backend import EvdevBackend
        backend = EvdevBackend.__new__(EvdevBackend)
        backend.session_path = '/session/test'
        backend.system_bus = mock.Mock()
        backend.system_bus.call_sync.side_effect = RuntimeError('bus lost')
        self.assertFalse(backend.session_active())

    def test_shortcut_releases_modifiers_when_injection_fails(self):
        from types import SimpleNamespace
        from unittest import mock
        from wgestures.evdev_backend import DeviceActions
        writes = []
        def write(kind, code, value):
            if code == 46 and value == 1: raise OSError('device gone')
            writes.append((kind, code, value))
        keyboard = SimpleNamespace(write=write, syn=lambda: None)
        fake_evdev = SimpleNamespace(ecodes=SimpleNamespace(KEY_LEFTCTRL=29, KEY_C=46, EV_KEY=1))
        with mock.patch.dict(sys.modules, {'evdev': fake_evdev}):
            with self.assertRaises(OSError): DeviceActions(keyboard, None, None).shortcut('Ctrl+C')
        self.assertEqual(writes, [(1, 29, 1), (1, 29, 0)])
