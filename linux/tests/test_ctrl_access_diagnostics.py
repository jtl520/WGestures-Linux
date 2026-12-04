import contextlib
import copy
import errno
import io
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wgestures import cli, diagnostics, evdev_backend
from wgestures.settings import DEFAULTS
from wgestures.settings_service import SettingsService
from wgestures.storage import ConfigStore


class CtrlAccessTests(unittest.TestCase):
    command = "sudo sh '/tmp/install with spaces/tools/install-device-access.sh'"

    def probe(self, denied=True, keyboard=True):
        codes = SimpleNamespace(EV_KEY=1, EV_REL=2, REL_X=0, REL_Y=1,
            BTN_MISC=256, BTN_LEFT=272, KEY_LEFTCTRL=29, KEY_RIGHTCTRL=97)
        mouse = mock.Mock(name='mouse')
        mouse.name = 'Physical mouse'
        mouse.capabilities.return_value = {1: [272], 2: [0, 1]}
        keys = mock.Mock(name='keyboard')
        keys.name = 'Physical keyboard'
        keys.capabilities.return_value = {1: [29, 97]}

        def device(path):
            if path.endswith('1'):
                if denied:
                    raise PermissionError(errno.EACCES, 'Permission denied', path)
                return keys
            return mouse

        fake = SimpleNamespace(ecodes=codes, InputDevice=device)
        paths = ['/dev/input/event0'] + (['/dev/input/event1'] if keyboard else [])
        with mock.patch.dict(sys.modules, {'evdev': fake}), \
                mock.patch.object(evdev_backend.glob, 'glob', return_value=paths), \
                mock.patch.object(evdev_backend.os, 'open', return_value=10), \
                mock.patch.object(evdev_backend.os, 'close'), \
                mock.patch.object(evdev_backend.subprocess, 'check_output',
                    return_value='ID_INPUT_KEYBOARD=1\n'), \
                mock.patch.object(evdev_backend, 'status_path', return_value='/nonexistent/status.json'), \
                mock.patch.object(evdev_backend, 'device_access_command', return_value=self.command):
            result = evdev_backend.probe_evdev()
        mouse.close.assert_called_once()
        if keyboard and not denied:
            keys.close.assert_called_once()
        return result

    def test_mouse_only_upgrade_reports_keyboard_acl_and_exact_repair_command(self):
        probe = self.probe()
        self.assertTrue(probe['available'], 'Missing keyboard access must not break mouse gestures')
        self.assertFalse(probe['ctrlPanelAvailable'])
        self.assertEqual(probe['unreadableKeyboards'], ['/dev/input/event1'])
        self.assertIn('缺少键盘读取权限', probe['ctrlPanelError'])
        self.assertIn(self.command, probe['ctrlPanelError'])
        self.assertFalse(probe['errors'])

    def test_readable_keyboard_clears_permission_notice(self):
        probe = self.probe(denied=False)
        self.assertTrue(probe['ctrlPanelAvailable'])
        self.assertIsNone(probe['ctrlPanelError'])
        self.assertFalse(probe['unreadableKeyboards'])

    def test_absent_keyboard_is_not_reported_as_confirmed_permission_denial(self):
        probe = self.probe(keyboard=False)
        self.assertNotIn('缺少键盘读取权限', probe['ctrlPanelError'])
        self.assertIn('未授权或未连接', probe['ctrlPanelError'])

    def test_udev_failure_or_non_keyboard_does_not_invent_acl_failure(self):
        for output in ('ID_INPUT_MOUSE=1\n', 'ID_INPUT_KEYBOARD=10\n'):
            with mock.patch.object(evdev_backend.subprocess, 'check_output', return_value=output):
                self.assertFalse(evdev_backend._is_keyboard_path('/dev/input/event0'))
        with mock.patch.object(evdev_backend.subprocess, 'check_output', side_effect=OSError()):
            self.assertFalse(evdev_backend._is_keyboard_path('/dev/input/event0'))

    def test_missing_evdev_is_not_reported_as_keyboard_permission_failure(self):
        with mock.patch.dict(sys.modules, {'evdev': None}), \
                mock.patch.object(evdev_backend, 'device_access_command', return_value=self.command):
            probe = evdev_backend.probe_evdev()
        self.assertIn('缺少 python3-evdev', probe['ctrlPanelError'])
        self.assertIn(self.command, probe['ctrlPanelError'])
        self.assertNotIn('缺少键盘读取权限', probe['ctrlPanelError'])

    def collect(self, probe, enabled=True):
        values = dict(DEFAULTS, **{'ctrl-panel-enabled': enabled})
        settings = mock.Mock(available=True, error=None)
        settings.get.side_effect = values.get
        with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': ''}), \
                mock.patch.object(evdev_backend, 'probe_evdev', return_value=copy.deepcopy(probe)), \
                mock.patch.object(diagnostics, 'probe_gnome', return_value={'available': True}), \
                mock.patch.object(diagnostics, 'Settings', return_value=settings), \
                mock.patch.object(diagnostics, 'ConfigStore') as store, \
                mock.patch.object(diagnostics, 'dependency_status', return_value={}), \
                mock.patch.object(diagnostics, 'runtime_status_path', return_value='/nonexistent/status.json'):
            store.return_value.path = '/test/gestures.json'
            store.return_value.load.return_value = {'source': 'primary', 'warnings': []}
            return diagnostics.collect_diagnostics()

    def test_diagnostics_reports_partial_failure_even_with_older_daemon(self):
        probe = self.probe()
        probe['daemon'] = {'inputReady': True, 'active': True, 'ctrlPanelReady': True}
        data = self.collect(probe)
        self.assertTrue(data['ready'])
        self.assertEqual(data['warnings'], [probe['ctrlPanelError']])
        text = diagnostics.format_diagnostics(data)
        self.assertIn('就绪（部分功能不可用）', text)
        self.assertIn(self.command, text)
        self.assertIn(self.command, diagnostics.diagnostics_json(data))

    def test_disabled_ctrl_does_not_report_a_partial_failure(self):
        data = self.collect(self.probe(), enabled=False)
        self.assertFalse(data['warnings'])
        self.assertIn('单击 Ctrl 面板: 已关闭', diagnostics.format_diagnostics(data))

    def test_settings_hint_exposes_complete_repair_command_and_recovers(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = mock.Mock()
            settings.get.side_effect = DEFAULTS.get
            service = SettingsService(ConfigStore(os.path.join(directory, 'gestures.json')), settings)
            denied, available = self.probe(), self.probe(denied=False)
            with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'wayland'}), \
                    mock.patch.object(evdev_backend, 'probe_evdev', return_value=denied) as probe:
                self.assertIn(self.command, service.snapshot()['capabilities']['ctrlPanelNotice'])
                probe.return_value = available
                self.assertNotIn('ctrlPanelNotice', service.snapshot()['capabilities'])

    def test_status_and_enable_warn_without_stopping_working_mouse_backend(self):
        probe = self.probe()
        probe['daemon'] = {'inputReady': True, 'active': True, 'ctrlPanelReady': False}
        data = self.collect(probe)
        data['gnome']['available'] = False
        settings = mock.Mock(available=True)
        settings.get.side_effect = DEFAULTS.get
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, 'collect_diagnostics', return_value=data), \
                mock.patch.object(cli, 'Settings', return_value=settings), \
                mock.patch.object(evdev_backend, 'probe_evdev', return_value=probe), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(['--status']), 0)
            self.assertEqual(cli.main(['--enable']), 0)
        self.assertIn(self.command, output.getvalue())
        self.assertIn(self.command, errors.getvalue())


if __name__ == '__main__':
    unittest.main()
