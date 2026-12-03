"""Regressions for configuration preservation and desktop entry launching."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from wgestures.config import (UnsupportedConfigVersion, create_default_config,
                              resolve_gesture)
from wgestures.panel import (PanelStore, create_default_panel, desktop_exec_argv)
from wgestures.settings import DEFAULTS
from wgestures.settings_service import SettingsService
from wgestures.storage import ConfigStore


class MemorySettings:
    def __init__(self): self.values = copy.deepcopy(DEFAULTS)
    def get(self, key): return copy.deepcopy(self.values[key])
    def set(self, key, value): self.values[key] = copy.deepcopy(value)
    def bump_revision(self): self.values["config-revision"] += 1


class ConfigPreservationTests(unittest.TestCase):
    stores = ((ConfigStore, create_default_config, "wgestures.storage"),
              (PanelStore, create_default_panel, "wgestures.panel"))

    def test_unknown_version_is_not_overwritten_or_restored_from_older_backup(self):
        for store_type, defaults, _module in self.stores:
            with self.subTest(store=store_type.__name__), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.json"
                original = json.dumps({"schemaVersion": defaults()["schemaVersion"] + 1, "futureData": ["keep me"]}).encode()
                path.write_bytes(original)
                backup = path.with_suffix(".json.bak")
                backup.write_text(json.dumps(defaults()))
                store = store_type(str(path))
                with self.assertRaises(UnsupportedConfigVersion): store.load()
                with self.assertRaises(UnsupportedConfigVersion): store.save(defaults())
                self.assertEqual(original, path.read_bytes())
                self.assertFalse(list(Path(directory).glob("*.invalid-*")))

    def test_io_errors_do_not_trigger_recovery(self):
        for store_type, defaults, _module in self.stores:
            with self.subTest(store=store_type.__name__), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.json"
                path.write_text(json.dumps(defaults()))
                original = path.read_bytes()
                store = store_type(str(path))
                with mock.patch.object(store, "_read", side_effect=PermissionError("denied")):
                    with self.assertRaises(PermissionError): store.load()
                    with self.assertRaises(PermissionError): store.save(defaults())
                self.assertEqual(original, path.read_bytes())
                self.assertFalse(list(Path(directory).glob("*.invalid-*")))

    def test_corrupt_primary_is_preserved_before_backup_or_default_recovery(self):
        for store_type, defaults, _module in self.stores:
            for with_backup in (False, True):
                with self.subTest(store=store_type.__name__, backup=with_backup), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "config.json"
                    original = b'{broken JSON\x00\xff'
                    path.write_bytes(original)
                    if with_backup:
                        Path(str(path) + ".bak").write_text(json.dumps(defaults()))
                    result = store_type(str(path)).load()
                    self.assertEqual("backup" if with_backup else "defaults-recovery", result["source"])
                    self.assertEqual(defaults(), json.loads(path.read_text()))
                    copies = list(Path(directory).glob("*.invalid-*"))
                    self.assertEqual(1, len(copies))
                    self.assertEqual(original, copies[0].read_bytes())
                    self.assertIn(str(copies[0]), result["warnings"][0])
                    self.assertEqual(0o600, copies[0].stat().st_mode & 0o777)

    def test_failed_preservation_aborts_without_replacing_primary(self):
        for store_type, _defaults, module in self.stores:
            with self.subTest(store=store_type.__name__), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "config.json"
                path.write_bytes(b'{broken')
                with mock.patch(module + ".preserve_invalid_config", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError): store_type(str(path)).load()
                self.assertEqual(b'{broken', path.read_bytes())


class ImportRecoveryTests(unittest.TestCase):
    def test_invalid_import_is_reported_and_settings_remain_usable(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConfigStore(os.path.join(directory, "gestures.json"))
            settings = MemorySettings()
            service = SettingsService(store, settings)
            before = service.snapshot()
            document = create_default_config()
            document["portableFormat"] = "crossgestures-portable"
            document["actions"][2]["accelerator"] = "<Hyper>a"
            preview = service.prepare_import(json.dumps(document))
            self.assertIn("Hyper", preview["message"])
            self.assertIn("可导入 3 个手势", preview["message"])
            service.mutate("importApply", {"token": preview["token"], "revision": before["revision"]})
            reopened = SettingsService(store, settings).snapshot()
            self.assertEqual(4, len(reopened["profiles"][0]["gestures"]))
            self.assertNotIn("<Hyper>", Path(store.path).read_text())

    def test_snapshot_can_display_an_invalid_value_from_a_legacy_store(self):
        config = create_default_config()
        config["actions"][2]["accelerator"] = "<Hyper>a"
        store = mock.Mock()
        store.load.return_value = {"config": config}
        snapshot = SettingsService(store, MemorySettings()).snapshot()
        self.assertEqual("<Hyper>a", snapshot["profiles"][0]["gestures"][2]["action"]["accelerator"])

    def test_import_merges_equivalent_case_and_matcher_order(self):
        config = create_default_config()
        profile = copy.deepcopy(config["globalProfile"])
        profile.update(id="browser", name="Browser", inheritGlobal=True,
                       matchers=[{"type": "wmClass", "value": "Firefox"},
                                 {"type": "desktopId", "value": "Firefox.desktop"}])
        config["profiles"] = [profile]
        imported = copy.deepcopy(config)
        imported["globalProfile"]["gestures"] = []
        imported["profiles"][0]["matchers"] = [
            {"type": "desktopId", "value": "firefox.desktop"},
            {"type": "wmClass", "value": "firefox"}]
        imported["actions"][0]["name"] = "Imported copy"
        service = SettingsService(mock.Mock(), MemorySettings())
        service._merge(config, imported)
        self.assertEqual(1, len(config["profiles"]))
        self.assertEqual("Imported copy", resolve_gesture(
            config, {"wmClass": "Firefox"}, "right", ["up"])["action"]["name"])


class DesktopExecTests(unittest.TestCase):
    def test_preserves_fixed_args_and_expands_desktop_fields_without_shell(self):
        self.assertEqual([
            "/usr/bin/env", "FIXED=one two", "/usr/bin/example", "--fixed",
            "A name $(not-a-command)", "--icon", "example-icon",
            "/tmp/example desktop.desktop", "--literal=%", "--url="],
            desktop_exec_argv('/usr/bin/env "FIXED=one two" /usr/bin/example --fixed '
                              '%c %i %k --literal=%% --url=%u %F %U',
                              "A name $(not-a-command)", "example-icon",
                              "/tmp/example desktop.desktop"))

    def test_rejects_unknown_or_embedded_multiargument_fields(self):
        for command in ("example %Z", "example --icon=%i", "example --files=%F", "example %"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                desktop_exec_argv(command)
        self.assertEqual(["example"], desktop_exec_argv("example %i %f %u %d %D %n %N %v %m"))

    def test_custom_options_keep_desktop_exec_wrappers(self):
        try:
            from gi.repository import Gio
            from wgestures.panel_ui import launch_panel_item
        except (ImportError, ValueError):
            self.skipTest("GTK/Gio unavailable")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wrapped.desktop"
            path.write_text('[Desktop Entry]\nType=Application\nName=Wrapped app\n'
                            'Icon=wrapped-icon\nExec=/usr/bin/env REVIEW_FIXED=1 '
                            '/usr/bin/true --fixed %U %c %i %k %%\n')
            app = Gio.DesktopAppInfo.new_from_filename(str(path))
            self.assertIsNotNone(app)
            for item_options in ({"arguments": '--user-option "space value"'},
                                 {"workingDirectory": directory},
                                 {"runAsAdministrator": True}):
                with self.subTest(options=item_options), mock.patch("wgestures.panel_ui.subprocess.Popen") as popen, \
                        mock.patch("wgestures.panel_ui.shutil.which", return_value="/usr/bin/pkexec"):
                    item = {"type": "application", "target": "wrapped.desktop"}
                    item.update(item_options)
                    launch_panel_item(item, application_records=[("Wrapped", "wrapped.desktop", app)])
                    expected = ["/usr/bin/env", "REVIEW_FIXED=1", "/usr/bin/true", "--fixed",
                                "Wrapped app", "--icon", "wrapped-icon", str(path), "%"]
                    if "arguments" in item_options: expected += ["--user-option", "space value"]
                    if item_options.get("runAsAdministrator"): expected.insert(0, "/usr/bin/pkexec")
                    popen.assert_called_once_with(expected, cwd=item_options.get("workingDirectory"), close_fds=True)

    def test_field_expansion_matches_gio_desktop_launch(self):
        try:
            from gi.repository import Gio
        except ImportError:
            self.skipTest("Gio unavailable")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script, output, path = root / "record.py", root / "argv.json", root / "test.desktop"
            script.write_text('import sys,json\nopen(sys.argv[1], "w").write(json.dumps(sys.argv[2:]))\n')
            path.write_text('[Desktop Entry]\nType=Application\nName=One name\nIcon=test-icon\n'
                            'Exec="{}" "{}" "{}" fixed %c %i %k %% %U\n'.format(
                                sys.executable, script, output))
            app = Gio.DesktopAppInfo.new_from_filename(str(path))
            expected = desktop_exec_argv(app.get_commandline(), app.get_name(),
                                         app.get_string("Icon"), app.get_filename())[3:]
            # Launch only this temporary argv recorder, never a desktop application.
            app.launch([], None)
            deadline = time.monotonic() + 3
            while not output.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(expected, json.loads(output.read_text()))


if __name__ == "__main__":
    unittest.main()
