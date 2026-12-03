import os
import sys
import unittest
from unittest import mock
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from wgestures.diagnostics import backend_readiness, collect_diagnostics, probe_gnome, select_backend
from wgestures import cli


class CapabilityTests(unittest.TestCase):
    def test_live_report_required_even_when_extension_is_enabled(self):
        gnome = {'extension': {'state': 1}}
        self.assertFalse(backend_readiness('gnome-wayland', gnome, {}, {}, True)[0])
        gnome['runtime'] = {'ready': True}
        self.assertTrue(backend_readiness('gnome-wayland', gnome, {}, {}, True)[0])
        gnome['extension']['state'] = 2
        self.assertFalse(backend_readiness('gnome-wayland', gnome, {}, {}, True)[0])

    def test_x11_checks_server_not_distribution(self):
        self.assertFalse(backend_readiness('x11', {}, {'connected': True, 'xtest': False}, {}, True)[0])
        self.assertTrue(backend_readiness('x11', {}, {'connected': True, 'xtest': True}, {}, True)[0])
        self.assertFalse(backend_readiness('x11', {}, {'connected': True, 'xtest': True}, {'giCairo': False}, True)[0])

    def test_shell_probe_preserves_missing_runtime_as_not_ready(self):
        with mock.patch('wgestures.diagnostics._dbus_call', side_effect=[({},), RuntimeError('not loaded')]):
            result = probe_gnome()
        self.assertTrue(result['available'])
        self.assertIsNone(result['runtime'])
        self.assertEqual(result['error'], 'not loaded')

    def test_desktop_string_and_version_cannot_fake_capability(self):
        self.assertEqual(select_backend('wayland', 'GNOME', 46)[0], 'evdev')
        self.assertFalse(backend_readiness('evdev', {}, {}, {}, True, {'errors': ['no device access']})[0])
        self.assertEqual(select_backend('wayland', 'custom', 999, {'gnome': {'available': True}})[0], 'evdev')

    def test_enable_does_not_succeed_for_unsupported_backend(self):
        with mock.patch.object(cli, 'Settings') as settings:
            self.assertEqual(cli._set_enabled(True, {'backend': 'unsupported', 'unsupportedReason': 'no input API'}), 3)
            settings.return_value.set.assert_not_called()

    def test_diagnose_exits_nonzero_without_live_capability(self):
        with mock.patch.object(cli, 'collect_diagnostics', return_value={'backend': 'gnome-wayland', 'ready': False}), mock.patch.object(cli, 'Settings'), mock.patch('builtins.print'):
            self.assertEqual(cli.main(['--diagnose', '--json']), 3)

    def test_daemon_with_failed_grab_is_not_ready(self):
        evdev = {'available': True, 'errors': [], 'daemon': {'active': True, 'inputReady': False, 'lastError': 'Device busy'}}
        ready, errors = backend_readiness('evdev', {}, {}, {}, True, evdev)
        self.assertFalse(ready)
        self.assertIn('Device busy', errors)

    def test_device_daemon_can_wait_for_hotplug_but_not_missing_permissions(self):
        diagnostics = {'backend': 'evdev', 'evdev': {'module': True, 'uinput': True, 'devices': []}, 'gsettings': {'available': True}}
        self.assertTrue(cli._can_wait_for_mouse(diagnostics))
        diagnostics['evdev']['uinput'] = False
        self.assertFalse(cli._can_wait_for_mouse(diagnostics))

    def test_config_read_failure_does_not_break_diagnostics_or_disable(self):
        with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'custom'}), \
                mock.patch('wgestures.evdev_backend.probe_evdev', return_value={'available': True, 'errors': []}), \
                mock.patch('wgestures.diagnostics.probe_gnome', return_value={'available': False}), \
                mock.patch('wgestures.diagnostics.ConfigStore') as store:
            store.return_value.load.side_effect = ValueError('Unsupported schema')
            data = collect_diagnostics(probe_x11=False)
        self.assertFalse(data['ready'])
        self.assertEqual(data['configuration']['error'], 'Unsupported schema')
        self.assertEqual(data['configuration']['status'], 'unreadable')
        with mock.patch.object(cli, 'collect_diagnostics', return_value=data), \
                mock.patch.object(cli, 'Settings') as settings:
            self.assertEqual(cli.main(['--disable']), 0)
            settings.return_value.set.assert_called_with('enabled', False)

    def test_hotplug_wait_does_not_bypass_configuration_error(self):
        data = {'backend': 'evdev', 'evdev': {'module': True, 'uinput': True},
                'gsettings': {'available': True}, 'configuration': {'error': 'newer schema'}}
        self.assertFalse(cli._can_wait_for_mouse(data))
