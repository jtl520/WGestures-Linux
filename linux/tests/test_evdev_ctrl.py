import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from wgestures.ctrl_tap import CtrlTapTracker
from wgestures.evdev_backend import EvdevBackend, DeviceActions, eligible, eligible_observer


CODES = SimpleNamespace(EV_SYN=0, EV_KEY=1, EV_REL=2, EV_ABS=3, EV_FF=21,
    SYN_DROPPED=3, REL_X=0, REL_Y=1, REL_WHEEL=8, REL_HWHEEL=6,
    BTN_LEFT=272, BTN_MISC=256, KEY_LEFTCTRL=29, KEY_RIGHTCTRL=97)


def event(code, value, timestamp, kind=1):
    return SimpleNamespace(type=kind, code=code, value=value, timestamp=lambda: timestamp)


class EvdevCtrlTests(unittest.TestCase):
    def setUp(self):
        self.backend = EvdevBackend.__new__(EvdevBackend)
        self.backend.evdev = SimpleNamespace(ecodes=CODES)
        self.backend.settings = mock.Mock()
        self.values = {'enabled': True, 'paused': False, 'ctrl-panel-enabled': True}
        self.backend.settings.get.side_effect = self.values.get
        self.backend._ctrl_enabled = True
        self.backend._ctrl_epoch = 0
        self.backend._dispatch_pending = mock.Mock()
        self.backend.ctrl_tap = CtrlTapTracker((29, 97))
        self.backend.session_active = mock.Mock(return_value=True)
        self.backend.bridge = mock.Mock(available=True)
        self.backend.devices = {}
        self.backend.observers = {}
        self.backend.selector = mock.Mock()
        self.backend.last_error = None

    def send(self, *events, path='keyboard'):
        for item in events: self.backend._observe_ctrl(path, item)

    def refresh(self, paths):
        self.backend.keyboard = mock.Mock()
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch('wgestures.evdev_backend.glob.glob', return_value=paths), \
                mock.patch('wgestures.evdev_backend.os.access', return_value=True), \
                mock.patch('wgestures.evdev_backend.runtime_directory', return_value=directory), \
                mock.patch('wgestures.evdev_backend.status_path', return_value=directory + '/status.json'), \
                mock.patch.dict(os.environ, {'WGESTURES_INPUT_DEVICES': ''}):
            self.backend.refresh()

    def keyboard(self, pressed=()):
        device = mock.Mock()
        device.name, device.fd = 'Physical keyboard', 19
        device.capabilities.return_value = {1: [29, 97, 30]}
        device.active_keys.return_value = list(pressed)
        self.backend.observers['keyboard'] = device
        return device

    def session_property(self, changed, invalidated=()):
        parameters = mock.Mock()
        parameters.unpack.return_value = ('org.freedesktop.login1.Session', changed, invalidated)
        self.backend._ctrl_session_properties_changed(None, None, None, None, None, parameters)

    def test_isolated_left_and_right_control_dispatch_only_after_release(self):
        for code in (29, 97):
            self.send(event(code, 1, 1))
            self.backend.bridge.call.assert_not_called()
            self.send(event(code, 0, 1.2))
            self.backend.bridge.call.assert_called_once_with('TogglePanelFromCtrl')
            self.backend.bridge.call.reset_mock()

    def test_session_and_setting_guards_cancel_pending_release(self):
        for key in ('enabled', 'paused', 'ctrl-panel-enabled'):
            self.send(event(29, 1, 1))
            previous = self.values[key]
            self.values[key] = not previous
            self.send(event(29, 0, 1.2))
            self.values[key] = previous
        self.send(event(29, 1, 2))
        self.backend.session_active.return_value = False
        self.send(event(29, 0, 2.1))
        self.backend.bridge.call.assert_not_called()

    def test_setting_off_on_requires_fresh_state_before_another_candidate(self):
        self.send(event(29, 1, 1))
        self.backend._cancel_ctrl()
        self.send(event(29, 0, 1.2), event(97, 1, 1.3), event(97, 0, 1.4))
        self.backend.bridge.call.assert_not_called()

    def test_reenable_excludes_old_keyboard_queue_but_forwards_every_mouse_event(self):
        keyboard = self.keyboard()
        keyboard.read.return_value = [event(29, 1, 1), event(29, 0, 1.2)]
        mouse, filt = mock.Mock(), mock.Mock()
        mouse.capabilities.return_value = {2: [0, 1], 1: [272]}
        mouse.active_keys.return_value = []
        mouse_events = [event(0, 5, 1.05, 2), event(272, 1, 1.1), event(272, 0, 1.15)]
        mouse.read.return_value = mouse_events
        self.backend.devices['mouse'] = (mouse, mock.Mock(), filt)
        with mock.patch('wgestures.evdev_backend.time.time', return_value=3):
            self.values['ctrl-panel-enabled'] = False
            self.backend._cancel_ctrl()
            self.values['ctrl-panel-enabled'] = True
            self.backend._cancel_ctrl()
        with mock.patch('wgestures.evdev_backend.time.time', return_value=4):
            self.refresh(['keyboard', 'mouse'])
        self.assertTrue(self.backend._ctrl_enabled)
        self.backend._read_input()
        self.backend.bridge.call.assert_not_called()
        self.assertEqual(filt.process.call_args_list,
            [mock.call(item.type, item.code, item.value) for item in mouse_events])
        self.send(event(29, 1, 5), event(29, 0, 5.2))
        self.backend.bridge.call.assert_called_once_with('TogglePanelFromCtrl')

    def test_reenable_seeds_held_control_and_requires_a_fresh_press(self):
        self.keyboard((29,))
        self.backend._cancel_ctrl()
        with mock.patch('wgestures.evdev_backend.time.time', return_value=4):
            self.refresh(['keyboard'])
        self.send(event(29, 1, 3.9), event(29, 0, 4.1))
        self.backend.bridge.call.assert_not_called()
        self.send(event(29, 1, 5), event(29, 0, 5.2))
        self.backend.bridge.call.assert_called_once_with('TogglePanelFromCtrl')

    def test_brief_session_transitions_cancel_candidate_and_old_queue_after_resume(self):
        for key, away, restored in (('LockedHint', True, False), ('Active', False, True)):
            with self.subTest(property=key):
                self.backend.ctrl_tap.reset()
                self.backend._ctrl_epoch, self.backend._ctrl_enabled = 0, True
                self.send(event(29, 1, 1))
                with mock.patch('wgestures.evdev_backend.time.time', return_value=1.05):
                    self.session_property({key: away})
                with mock.patch('wgestures.evdev_backend.time.time', return_value=1.1):
                    self.session_property({key: restored})
                with mock.patch('wgestures.evdev_backend.time.time', return_value=1.15):
                    self.backend._resync_ctrl()
                self.backend._ctrl_enabled = True
                self.send(event(29, 0, 1.2), event(97, 1, 1.02), event(97, 0, 1.04))
                self.backend.bridge.call.assert_not_called()
                self.send(event(29, 1, 2), event(29, 0, 2.2))
                self.backend.bridge.call.assert_called_once_with('TogglePanelFromCtrl')
                self.backend.bridge.call.reset_mock()

    def test_session_signal_queued_during_sync_release_probe_prevents_dispatch(self):
        self.send(event(29, 1, 1))
        # GetAll already says unlocked; GLib has not dispatched its intervening
        # locked/unlocked PropertiesChanged signals until the sync call returns.
        self.backend._dispatch_pending.side_effect = lambda: self.session_property({'LockedHint': False})
        with mock.patch('wgestures.evdev_backend.time.time', return_value=1.3):
            self.send(event(29, 0, 1.2))
        self.backend.session_active.assert_called_once()
        self.backend.bridge.call.assert_not_called()

    def test_session_property_filter_and_invalidated_state(self):
        self.send(event(29, 1, 1))
        self.session_property({'IdleHint': True})
        self.assertTrue(self.backend._ctrl_enabled)
        self.session_property({}, ['Active'])
        self.assertFalse(self.backend._ctrl_enabled)
        self.send(event(29, 0, 1.2))
        self.backend.bridge.call.assert_not_called()

    def test_session_subscriptions_are_scoped_and_include_lock_and_sleep_boundaries(self):
        self.backend.system_bus = mock.Mock()
        self.backend.session_path = '/org/freedesktop/login1/session/self'
        gio = SimpleNamespace(DBusSignalFlags=SimpleNamespace(NONE=0))
        with mock.patch.dict(sys.modules, {'gi.repository': SimpleNamespace(Gio=gio)}):
            self.backend._watch_ctrl_session()
        subscriptions = self.backend.system_bus.signal_subscribe.call_args_list
        self.assertEqual([item.args[2] for item in subscriptions],
                         ['PropertiesChanged', 'Lock', 'Unlock', 'PrepareForSleep'])
        self.assertTrue(all(item.args[3] == self.backend.session_path for item in subscriptions[:3]))
        self.assertEqual(subscriptions[0].args[4], 'org.freedesktop.login1.Session')
        for subscription in subscriptions[1:]:
            self.backend._ctrl_enabled, self.backend._ctrl_epoch = True, 0
            self.send(event(29, 1, 1))
            subscription.args[6](None, None, None, None, None, None)
            self.assertFalse(self.backend._ctrl_enabled)

    def test_wheel_touchpad_and_other_key_cancel(self):
        for other in (event(8, 1, 1.1, 2), event(0, 900, 1.1, 3), event(46, 1, 1.1)):
            self.backend.ctrl_tap.reset()
            self.send(event(29, 1, 1))
            self.send(other, path='other-device')
            self.send(event(29, 0, 1.2))
        self.backend.bridge.call.assert_not_called()

    def test_keyboard_attach_is_read_only_and_seeds_already_held_control(self):
        device = mock.Mock(name='keyboard')
        device.name = 'Physical keyboard'
        device.fd = 19
        device.capabilities.return_value = {1: [29, 97, 30]}
        device.active_keys.return_value = [29]
        self.backend.evdev.InputDevice = mock.Mock(return_value=device)
        self.backend.attach_observer('keyboard')
        device.grab.assert_not_called()
        device.write.assert_not_called()
        self.send(event(29, 0, 1))
        self.backend.bridge.call.assert_not_called()
        self.backend.detach_observer('keyboard')
        device.ungrab.assert_not_called()
        device.close.assert_called_once()

    def test_own_output_is_excluded_and_absolute_pointer_only_observed(self):
        device = SimpleNamespace(name='CrossGestures virtual keyboard', capabilities=lambda: {1: [29, 97]})
        self.assertFalse(eligible_observer(device, CODES))
        device.name = 'Touchpad'
        device.capabilities = lambda: {3: [0, 1], 1: [272]}
        self.assertTrue(eligible_observer(device, CODES))
        self.assertFalse(eligible(device, CODES))

    def test_buffered_cross_device_chord_uses_kernel_event_order(self):
        # A blocked loop can read a whole keyboard tap before the mouse queue.
        # Mouse activity inside that interval must still suppress the tap.
        keyboard = mock.Mock()
        keyboard.read.return_value = [event(29, 1, 1), event(29, 0, 1.2)]
        mouse = mock.Mock()
        mouse.read.return_value = [event(272, 1, 1.05), event(272, 0, 1.15)]
        self.backend.observers = {'keyboard': keyboard, 'mouse': mouse}
        self.backend._read_input()
        self.backend.bridge.call.assert_not_called()
        keyboard.write.assert_not_called()
        mouse.write.assert_not_called()

    def test_kernel_timestamps_reject_long_hold_even_when_delivered_together(self):
        self.send(event(29, 1, 1), event(29, 0, 4))
        self.backend.bridge.call.assert_not_called()

    def test_overflow_cancels_and_requires_resynchronization(self):
        self.send(event(29, 1, 1))
        with self.assertRaisesRegex(RuntimeError, 'SYN_DROPPED'):
            self.send(event(3, 0, 1.1, 0))
        self.backend.ctrl_tap.reset_device('keyboard', (29,))
        self.send(event(29, 0, 1.2))
        self.backend.bridge.call.assert_not_called()

    def test_output_shortcut_cancels_a_physical_pending_tap(self):
        self.send(event(29, 1, 1))
        keyboard = mock.Mock()
        codes = SimpleNamespace(KEY_LEFTCTRL=29, KEY_C=46, EV_KEY=1)
        with mock.patch.dict(sys.modules, {'evdev': SimpleNamespace(ecodes=codes)}), \
                mock.patch('wgestures.evdev_backend.time.sleep'):
            DeviceActions(keyboard, None, None, self.backend.ctrl_tap.cancel).shortcut('Ctrl+C')
        self.send(event(29, 0, 1.2))
        self.backend.bridge.call.assert_not_called()

    def test_mouse_observed_while_held_is_captured_after_release(self):
        mouse = mock.Mock()
        mouse.name, mouse.fd = 'Mouse', 12
        mouse.capabilities.return_value = {2: [0, 1], 1: [272]}
        mouse.active_keys.return_value = []
        self.backend.observers = {'mouse': mouse}
        self.backend.keyboard = mock.Mock()
        self.backend.evdev.list_devices = lambda: ['mouse']
        captured = []
        def attach(path):
            captured.append(path)
            self.backend.devices[path] = (mouse, mock.Mock(), mock.Mock())
        self.backend.attach = attach
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch('wgestures.evdev_backend.glob.glob', return_value=['mouse']), \
                mock.patch('wgestures.evdev_backend.os.access', return_value=True), \
                mock.patch('wgestures.evdev_backend.runtime_directory', return_value=directory), \
                mock.patch('wgestures.evdev_backend.status_path', return_value=directory + '/status.json'), \
                mock.patch.dict(os.environ, {'WGESTURES_INPUT_DEVICES': ''}):
            self.backend.refresh()
        self.assertEqual(captured, ['mouse'])
        self.assertNotIn('mouse', self.backend.observers)


if __name__ == '__main__':
    unittest.main()
