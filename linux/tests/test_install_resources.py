import json
import os
from pathlib import Path
import shutil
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
                       XDG_CURRENT_DESKTOP='', GSETTINGS_BACKEND='memory')
            result = subprocess.run(
                [sys.executable, str(ROOT / 'tools/install-user.py')],
                env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            catalog = runtime / 'defaults/panel-skins.json'
            self.assertEqual(catalog.read_bytes(),
                             (ROOT / 'gnome-extension/defaults/panel-skins.json').read_bytes())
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


if __name__ == '__main__':
    unittest.main()
