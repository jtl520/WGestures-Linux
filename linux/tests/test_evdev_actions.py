import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from wgestures.evdev_backend import DeviceActions, EvdevBackend, ShellBridge
from wgestures.config import create_default_config


class ActionDeliveryTests(unittest.TestCase):
    def bridge(self):
        bridge = ShellBridge.__new__(ShellBridge)
        bridge.available = True
        bridge.last_motion = 0
        return bridge

    def test_timeout_after_remote_execution_never_replays_command(self):
        remote = []
        def execute_then_timeout(*_args, **_kwargs):
            remote.append('executed')
            raise TimeoutError('reply delayed')
        bridge = self.bridge()
        with mock.patch('wgestures.diagnostics._dbus_call', side_effect=execute_then_timeout), \
                mock.patch('wgestures.evdev_backend.subprocess.Popen') as local:
            with self.assertRaises(RuntimeError):
                DeviceActions(None, None, bridge).execute(
                    {'type': 'CommandAction', 'command': 'example'}, {})
        self.assertEqual(remote, ['executed'])
        local.assert_not_called()
        self.assertFalse(bridge.available)

    def test_invalid_or_failed_remote_acknowledgement_never_replays(self):
        for reply in ('{}', '{"ok":false,"error":"window closed"}', 'not-json'):
            with self.subTest(reply=reply), \
                    mock.patch('wgestures.diagnostics._dbus_call', return_value=(reply,)), \
                    mock.patch('wgestures.evdev_backend.subprocess.Popen') as local:
                with self.assertRaises(RuntimeError):
                    DeviceActions(None, None, self.bridge()).execute(
                        {'type': 'CommandAction', 'command': 'example'}, {})
                local.assert_not_called()

    def test_missing_shell_before_dispatch_still_uses_generic_backend(self):
        bridge = self.bridge()
        bridge.available = False
        with mock.patch('wgestures.evdev_backend.subprocess.Popen') as local:
            self.assertFalse(DeviceActions(None, None, bridge).execute(
                {'type': 'CommandAction', 'command': 'example'}, {}))
        local.assert_called_once()

    def test_lost_shell_does_not_inject_into_an_unverified_target(self):
        bridge = self.bridge()
        bridge.available = False
        for action in ({'type': 'ShortcutAction', 'accelerator': 'Ctrl+W'},
                       {'type': 'CopyAction'}, {'type': 'PasteAction'},
                       {'type': 'WindowAction', 'operation': 'close'}):
            with self.subTest(action=action), mock.patch.object(DeviceActions, 'shortcut') as shortcut:
                with self.assertRaisesRegex(RuntimeError, '原目标窗口'):
                    DeviceActions(None, None, bridge).execute(action, {'windowId': 42})
                shortcut.assert_not_called()

    def backend(self, action_result):
        backend = EvdevBackend.__new__(EvdevBackend)
        backend.store = SimpleNamespace(load=lambda: {'config': create_default_config()})
        backend.bridge = mock.Mock()
        backend.actions = SimpleNamespace(execute=mock.Mock(return_value=action_result))
        backend.last_error = None
        return backend

    def test_shell_success_preserves_finish_feedback(self):
        backend = self.backend(True)
        backend.gesture('right', {'directions': ['up']}, {})
        backend.actions.execute.assert_called_once()
        backend.bridge.call.assert_not_called()

    def test_local_action_and_short_click_clear_overlay(self):
        for result in ({'directions': ['up']}, None, {'directions': ['left', 'up', 'right']}):
            with self.subTest(result=result):
                backend = self.backend(False)
                backend.gesture('right', result, {})
                backend.bridge.call.assert_called_once_with('EndGesture')

    def test_config_failure_clears_overlay_without_exiting_input_loop(self):
        backend = self.backend(False)
        backend.store.load = mock.Mock(side_effect=ValueError('unsupported schema'))
        backend.gesture('right', {'directions': ['up']}, {})
        backend.actions.execute.assert_not_called()
        self.assertEqual(backend.last_error, 'unsupported schema')
        backend.bridge.call.assert_called_once_with('EndGesture')

    def test_remote_action_failure_clears_overlay(self):
        backend = self.backend(False)
        backend.actions.execute.side_effect = RuntimeError('unconfirmed')
        backend.gesture('right', {'directions': ['up']}, {})
        self.assertEqual(backend.last_error, 'unconfirmed')
        backend.bridge.call.assert_called_once_with('EndGesture')
