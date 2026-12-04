import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]


class DeviceAccessTests(unittest.TestCase):
    def run_acl_fragment(self, script):
        source = (ROOT / 'tools' / script).read_text()
        match = re.search(r"<<'(PY(?:CODE)?)'\n([\s\S]*?)\n\1\n", source)
        self.assertIsNotNone(match, 'Python ACL operation block missing')
        fixtures = {
            '/dev/input/event-mouse': ('Mouse', {2: [0, 1], 1: [272]}, 'ID_INPUT_MOUSE=1'),
            '/dev/input/event-keyboard': ('Keyboard', {1: [29, 97]}, 'ID_INPUT_KEYBOARD=1'),
            '/dev/input/event-touchpad': ('Touchpad', {3: [0, 1], 1: [272]}, 'ID_INPUT_TOUCHPAD=1'),
            '/dev/input/event-tablet': ('Tablet', {3: [0, 1]}, 'ID_INPUT_TABLET=1'),
            '/dev/input/event-power': ('Power button', {1: [116]}, 'ID_INPUT_KEY=1'),
            '/dev/input/event-own-mouse': ('CrossGestures virtual mouse', {2: [0, 1], 1: [272]}, 'ID_INPUT_MOUSE=1'),
            '/dev/input/event-own-keyboard': ('CrossGestures virtual keyboard', {1: [29, 97]}, 'ID_INPUT_KEYBOARD=1'),
        }
        opened = []
        def device(path):
            name, caps, _ = fixtures[path]
            result = SimpleNamespace(name=name, capabilities=lambda: caps, close=mock.Mock())
            opened.append(result)
            return result
        evdev = SimpleNamespace(list_devices=lambda: list(fixtures), InputDevice=device,
            ecodes=SimpleNamespace(REL_X=0, REL_Y=1, EV_REL=2, EV_KEY=1, BTN_LEFT=272))
        commands = []
        def properties(command, **_kwargs):
            self.assertEqual(command[:3], ['udevadm', 'info', '--query=property'])
            return fixtures[command[3].split('=', 1)[1]][2]
        with mock.patch.dict(sys.modules, {'evdev': evdev}), \
                mock.patch.object(sys, 'argv', ['-', '1234']), \
                mock.patch('subprocess.check_output', side_effect=properties), \
                mock.patch('subprocess.run', side_effect=lambda command, **_kwargs: commands.append(command)):
            exec(compile(match[2], script, 'exec'), {})
        for entry in opened:
            entry.close.assert_called_once()
        return commands

    def test_uninstall_revokes_every_explicit_input_acl_and_only_that_user(self):
        installed = self.run_acl_fragment('install-device-access.sh')
        removed = self.run_acl_fragment('uninstall-device-access.sh')
        expected = {'/dev/input/event-mouse', '/dev/input/event-keyboard', '/dev/input/event-touchpad'}
        self.assertEqual({command[-1] for command in installed}, expected)
        self.assertEqual({command[-1] for command in removed}, expected | {'/dev/uinput'})
        for command in removed:
            self.assertEqual(command[:3], ['setfacl', '-x', 'u:1234'])
        for command in installed:
            self.assertEqual(command[:2], ['setfacl', '-m'])
            self.assertEqual(command[2], 'u:1234:rw' if command[-1].endswith('mouse') else 'u:1234:r')


if __name__ == '__main__':
    unittest.main()
