import builtins, contextlib, io, sys, types, unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wgestures import cli
class SharedEntryTests(unittest.TestCase):
    def test_missing_webkit_reports_error_without_native_fallback(self):
        real_import = builtins.__import__
        seen = []
        def injected_import(name, *args, **kwargs):
            seen.append(name)
            if name == 'webprefs': raise ValueError('Namespace WebKit2 not available')
            if name == 'prefs': raise AssertionError('Native preferences fallback was invoked')
            return real_import(name, *args, **kwargs)
        stderr = io.StringIO()
        with patch.object(cli, 'Settings', return_value=types.SimpleNamespace(available=True)), patch('builtins.__import__', side_effect=injected_import), contextlib.redirect_stderr(stderr):
            self.assertEqual(4, cli._settings({}))
        self.assertIn('WebKitGTK', stderr.getvalue())
        self.assertNotIn('prefs', seen)
    def test_shared_window_is_only_settings_entry(self):
        shared = types.ModuleType('wgestures.webprefs')
        shared.run_preferences = lambda: 42
        with patch.object(cli, 'Settings', return_value=types.SimpleNamespace(available=True)), patch.dict(sys.modules, {'wgestures.webprefs': shared}):
            self.assertEqual(42, cli._settings({}))
if __name__ == '__main__': unittest.main(verbosity=2)
