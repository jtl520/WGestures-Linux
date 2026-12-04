import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class InstalledResourcesTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('glib-compile-schemas'),
                         'glib-compile-schemas is not available')
    def test_user_install_bundles_panel_catalog_with_runtime(self):
        with tempfile.TemporaryDirectory(prefix='crossgestures-install-') as temporary:
            home = Path(temporary) / 'home'
            config = home / '.config'
            data = home / '.local/share'
            runtime = home / '.local/lib/crossgestures'
            # Exercise the actual installer without accessing the user's
            # configuration or connecting to the running desktop session.
            env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(config),
                       XDG_DATA_HOME=str(data), XDG_CACHE_HOME=str(home / '.cache'),
                       XDG_CURRENT_DESKTOP='', XDG_SESSION_TYPE='x11',
                       GSETTINGS_BACKEND='memory')
            result = subprocess.run(
                [sys.executable, str(ROOT / 'tools/install-user.py')],
                env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            catalog = runtime / 'defaults/panel-skins.json'
            self.assertEqual(catalog.read_bytes(),
                             (ROOT / 'gnome-extension/defaults/panel-skins.json').read_bytes())
            for resource in ('tools/install-device-access.sh',
                             'packaging/linux/70-crossgestures-input.rules'):
                self.assertEqual((runtime / resource).read_bytes(),
                                 (ROOT / resource).read_bytes())
            # Resolve from the installed module with no checkout on sys.path.
            repair = subprocess.run(
                [sys.executable, '-I', '-c',
                 'import sys; sys.path.insert(0, sys.argv[1]); '
                 'from wgestures.device_access import device_access_command; '
                 'print(device_access_command())', str(runtime)],
                cwd=temporary, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(repair.returncode, 0, repair.stderr)
            self.assertEqual(shlex.split(repair.stdout.strip()),
                             ['sudo', 'sh', str(runtime / 'tools/install-device-access.sh')])
            # The GTK editor must also work when the Shell extension is absent,
            # for example in an X11 session or before Shell loads the extension.
            shutil.rmtree(data / 'gnome-shell')
            probe = subprocess.run(
                [sys.executable, '-I', '-c',
                 'import json,sys\n'
                 'from unittest import mock\n'
                 'sys.path.insert(0,sys.argv[1])\n'
                 'with mock.patch("builtins.open", wraps=open) as opened:\n'
                 '    from wgestures import panel_skins\n'
                 'print(json.dumps({"path": panel_skins.__file__, '
                 '"catalogPath": opened.call_args[0][0], '
                 '"catalog": panel_skins.CATALOG}))', str(runtime)],
                cwd=temporary, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
            loaded = json.loads(probe.stdout)
            self.assertEqual(Path(loaded['path']), runtime / 'wgestures/panel_skins.py')
            self.assertEqual(Path(loaded['catalogPath']).resolve(), catalog)
            self.assertEqual(loaded['catalog'], json.loads(catalog.read_text()))
            self.assertFalse((config / 'wgestures').exists())

    @unittest.skipUnless(shutil.which('glib-compile-schemas'),
                         'glib-compile-schemas is not available')
    def test_upgrade_reports_actual_keyboard_access_and_installed_repair_command(self):
        # Exercise the real installer and newly installed probe without reading
        # physical input or changing system ACLs. The existing runtime represents
        # a user upgrading from the old mouse-only authorization version.
        runner = '''
import errno, runpy, sys
from types import SimpleNamespace
from unittest import mock
mode = sys.argv[2]
codes = SimpleNamespace(REL_X=0, REL_Y=1, EV_REL=2, EV_KEY=1,
    BTN_LEFT=272, BTN_MISC=256, KEY_LEFTCTRL=29, KEY_RIGHTCTRL=97)
def device(path):
    if mode == 'denied':
        raise PermissionError(errno.EACCES, 'Permission denied', path)
    return SimpleNamespace(name='Physical keyboard',
        capabilities=lambda: {1: [29, 97]}, close=lambda: None)
sys.modules['evdev'] = (None if mode == 'missing-module' else
    SimpleNamespace(InputDevice=device, ecodes=codes))
with mock.patch('glob.glob', return_value=['/dev/input/event-fixture']), \\
     mock.patch('subprocess.check_output', return_value='ID_INPUT_KEYBOARD=1\\n'):
    runpy.run_path(sys.argv[1], run_name='__main__')
'''
        cases = [('wayland', 'denied', '缺少键盘读取权限'),
                 ('wayland', 'readable', None),
                 ('wayland', 'missing-module', '缺少 python3-evdev'),
                 ('x11', 'denied', None)]
        for session, mode, expected in cases:
            with self.subTest(session=session, mode=mode), \
                    tempfile.TemporaryDirectory(prefix='crossgestures-upgrade-') as temporary:
                home = Path(temporary) / "home with 'quotes'"
                runtime = home / '.local/lib/crossgestures'
                runtime.mkdir(parents=True)
                (runtime / 'old-runtime').write_text('previous installation')
                env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
                           XDG_DATA_HOME=str(home / '.local/share'),
                           XDG_CACHE_HOME=str(home / '.cache'),
                           XDG_RUNTIME_DIR=str(home / '.run'),
                           XDG_CURRENT_DESKTOP='', XDG_SESSION_TYPE=session,
                           GSETTINGS_BACKEND='memory')
                result = subprocess.run(
                    [sys.executable, '-I', '-c', runner,
                     str(ROOT / 'tools/install-user.py'), mode],
                    cwd=temporary, env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse((runtime / 'old-runtime').exists())
                backups = home / '.local/share/crossgestures-backups'
                self.assertEqual(len(list(backups.rglob('old-runtime'))), 1)
                if expected:
                    self.assertIn('安装检查：', result.stdout)
                    self.assertIn(expected, result.stdout)
                    command = 'sudo sh ' + shlex.quote(str(runtime / 'tools/install-device-access.sh'))
                    self.assertIn(command, result.stdout)
                    self.assertTrue(Path(shlex.split(command)[2]).is_file())
                else:
                    self.assertNotIn('安装检查：', result.stdout)


if __name__ == '__main__':
    unittest.main()
