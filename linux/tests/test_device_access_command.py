import os
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wgestures import device_access


class DeviceAccessCommandTests(unittest.TestCase):
    def test_source_command_uses_existing_absolute_helper(self):
        command = shlex.split(device_access.device_access_command())
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(command, ['sudo', 'sh', str(root / 'tools/install-device-access.sh')])
        self.assertTrue(Path(command[2]).is_file())

    def test_user_runtime_quotes_spaces_and_shell_metacharacters(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime = Path(temporary) / "user's $HOME `id` directory" / 'crossgestures'
            for resource in ('tools/install-device-access.sh',
                             'packaging/linux/70-crossgestures-input.rules'):
                target = runtime / resource
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('fixture')
            with mock.patch.object(device_access, '__file__',
                                   str(runtime / 'wgestures/device_access.py')):
                command = device_access.device_access_command()
            self.assertEqual(shlex.split(command),
                             ['sudo', 'sh', str(runtime / 'tools/install-device-access.sh')])

    def test_debian_runtime_uses_packaged_resource(self):
        files = {'/usr/share/wgestures/tools/install-device-access.sh',
                 '/usr/share/wgestures/packaging/linux/70-crossgestures-input.rules'}
        with mock.patch.object(device_access, '__file__',
                               '/usr/lib/wgestures/wgestures/device_access.py'), \
                mock.patch.object(Path, 'is_file', lambda path: str(path) in files):
            self.assertEqual(device_access.device_access_command(),
                             'sudo sh /usr/share/wgestures/tools/install-device-access.sh')

    def test_x11_skips_device_probe_even_with_wayland_display_in_environment(self):
        with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'x11', 'WAYLAND_DISPLAY': 'wayland-0'}), \
                mock.patch('wgestures.evdev_backend.probe_evdev') as probe:
            self.assertIsNone(device_access.installation_keyboard_notice())
            probe.assert_not_called()


if __name__ == '__main__':
    unittest.main()
