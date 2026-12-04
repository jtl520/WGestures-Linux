import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from wgestures.config import create_default_config
from wgestures.settings import DEFAULTS, Settings
from wgestures.settings_service import SettingsService
from wgestures.storage import ConfigStore


class MemorySettings(object):
    def __init__(self): self.values = copy.deepcopy(DEFAULTS)
    def get(self, key): return copy.deepcopy(self.values[key])
    def set(self, key, value): self.values[key] = copy.deepcopy(value)
    def bump_revision(self): self.values["config-revision"] += 1


class SettingsServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ConfigStore(os.path.join(self.temp.name, "gestures.json"))
        self.settings = MemorySettings()
        self.service = SettingsService(self.store, self.settings)

    def tearDown(self): self.temp.cleanup()

    def change(self, method, **params):
        params["revision"] = self.service.snapshot()["revision"]
        return self.service.mutate(method, params)["snapshot"]

    def test_edit_forks_shared_action_and_preserves_other_gesture(self):
        config = create_default_config()
        config["globalProfile"]["gestures"][1]["actionId"] = config["globalProfile"]["gestures"][0]["actionId"]
        self.store.save(config)
        self.change("gestureSave", profileId="global", id="gesture-copy", name="Test", button="right", directions=["up"], action={"type": "ShortcutAction", "accelerator": "Ctrl+T"})
        gestures = self.service.snapshot()["profiles"][0]["gestures"]
        self.assertEqual("ShortcutAction", gestures[0]["action"]["type"])
        self.assertEqual("CopyAction", gestures[1]["action"]["type"])

    def test_renaming_a_gesture_preserves_its_disabled_action(self):
        config = create_default_config()
        gesture = config["globalProfile"]["gestures"][0]
        action = next(item for item in config["actions"] if item["id"] == gesture["actionId"])
        action["enabled"] = False
        self.store.save(config)
        snapshot = self.change("gestureSave", profileId="global", id=gesture["id"],
                               name="Renamed", button=gesture["button"],
                               directions=gesture["directions"], action={"type": action["type"]})
        self.assertFalse(snapshot["profiles"][0]["gestures"][0]["action"]["enabled"])

    def test_duplicate_and_invalid_gestures_do_not_mutate_disk(self):
        self.service.snapshot()
        before = Path(self.store.path).read_bytes()
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.change("gestureSave", profileId="global", name="Duplicate", button="right", directions=["up"], action={"type": "NoopAction"})
        with self.assertRaises(ValueError):
            self.change("gestureSave", profileId="global", name="Invalid", button="right", directions=["sideways"], action={"type": "NoopAction"})
        self.assertEqual(before, Path(self.store.path).read_bytes())

    def test_stale_window_rejected_without_losing_external_edit(self):
        old = self.service.snapshot()["revision"]
        config = self.store.load()["config"]
        config["globalProfile"]["gestures"][0]["name"] = "External edit"
        self.store.save(config)
        with self.assertRaisesRegex(ValueError, "其他窗口"):
            self.service.mutate("reset", {"revision": old})
        self.assertEqual("External edit", self.store.load()["config"]["globalProfile"]["gestures"][0]["name"])

    def test_profile_crud_conflicts_order_and_gesture_actions(self):
        params = dict(name="Editor", enabled=True, inheritGlobal=True, matchers=[{"type": "wmClass", "value": "Editor"}])
        snapshot = self.change("profileSave", **params)
        identity = snapshot["profiles"][1]["id"]
        with self.assertRaisesRegex(ValueError, "使用"):
            self.change("profileSave", **params)
        result = self.change("gestureSave", profileId=identity, name="Launch", button="x1", directions=["left"], action={"type": "LaunchAction", "target": "https://example.com"})
        gesture = result["profiles"][1]["gestures"][0]
        self.change("gestureDelete", profileId=identity, id=gesture["id"])
        self.assertFalse(any(a["type"] == "LaunchAction" for a in self.store.load()["config"]["actions"]))
        self.change("profileDelete", id=identity)
        self.assertEqual(1, len(self.service.snapshot()["profiles"]))

    def test_linux_full_backup_round_trip_preserves_all_native_data(self):
        from wgestures.panel import PanelStore, add_panel_page
        self.service.panel_store = panel = PanelStore(os.path.join(self.temp.name, "panel.json"))
        page = panel.load()["config"]
        add_panel_page(page)["name"] = "自定义页面"
        panel.save(page)
        self.change("profileSave", name="Editor", enabled=False, inheritGlobal=False,
                    matchers=[{"type": "wmClass", "value": "editor"},
                              {"type": "desktopId", "value": "editor.desktop"}])
        self.change("gestureSave", profileId="global", name="测试脚本", button="x1", directions=["left"],
                    action={"type": "CommandAction", "command": "true"})
        self.change("setting", key="enabled", value=False)
        self.change("setting", key="ctrl-panel-enabled", value=False)
        backup = self.service.export_full()
        self.change("reset")
        self.change("setting", key="ctrl-panel-enabled", value=True)
        self.change("setting", key="enabled", value=True)
        page["pages"][1]["name"] = "临时页面"
        panel.save(page)
        preview = self.service.prepare_full_import(backup)
        self.assertIn("2 个面板页面", preview["message"])
        self.assertEqual("临时页面", panel.load()["config"]["pages"][1]["name"])
        self.change("fullImportApply", token=preview["token"])
        self.assertEqual(json.loads(backup), json.loads(self.service.export_full()))
        with self.assertRaisesRegex(ValueError, "失效"):
            self.change("fullImportApply", token=preview["token"])

    def test_full_restore_rejects_invalid_backup_and_intervening_panel_edit(self):
        from wgestures.panel import PanelStore
        self.service.panel_store = panel = PanelStore(os.path.join(self.temp.name, "panel.json"))
        backup = self.service.export_full()
        preview = self.service.prepare_full_import(backup)
        config = panel.load()["config"]
        config["pages"][0]["name"] = "新页面名"
        panel.save(config)
        with self.assertRaisesRegex(ValueError, "预览后"):
            self.change("fullImportApply", token=preview["token"])
        original = self.service.export_full()
        for invalid in ({"settings": {}}, {"format": "windows"}, {"panel": {}}, {"gestures": []},
                        {"version": 2}, {"settings": dict(json.loads(backup)["settings"], paused=1)}):
            with self.assertRaises(ValueError):
                self.service.prepare_full_import(json.dumps(dict(json.loads(backup), **invalid)))
            self.assertEqual(original, self.service.export_full())

    def test_full_restore_io_failure_rolls_back_gestures_panel_and_settings(self):
        from wgestures.panel import PanelStore
        self.service.panel_store = PanelStore(os.path.join(self.temp.name, "panel.json"))
        original = self.service.export_full()
        backup = json.loads(original)
        backup["gestures"]["globalProfile"]["name"] = "待恢复"
        backup["panel"]["pages"][0]["name"] = "待恢复页面"
        backup["settings"].update({"paused": True, "panel-scale": 135})
        preview = self.service.prepare_full_import(json.dumps(backup))
        set_value = self.settings.set
        def fail_once(key, value):
            if key == "panel-scale" and value == 135:
                raise OSError("模拟写入失败")
            set_value(key, value)
        with mock.patch.object(self.settings, "set", side_effect=fail_once), self.assertRaises(OSError):
            self.change("fullImportApply", token=preview["token"])
        self.assertEqual(original, self.service.export_full())

    def test_selected_export_does_not_include_other_profiles(self):
        snapshot = self.change("profileSave", name="Editor", enabled=True, inheritGlobal=True, matchers=[{"type": "wmClass", "value": "Editor"}])
        identity = snapshot["profiles"][1]["id"]
        self.change("gestureSave", profileId=identity, name="Noop", button="x1", directions=["left"], action={"type": "NoopAction"})
        document = json.loads(self.service.export(identity))
        self.assertEqual([], document["globalProfile"]["gestures"])
        self.assertEqual(1, len(document["profiles"][0]["gestures"]))
        self.assertEqual(1, len(document["actions"]))
        self.assertEqual(4, len(self.service.snapshot()["profiles"][0]["gestures"]))

    def test_import_preview_is_read_only_and_merge_is_deduplicated(self):
        original = self.service.snapshot()
        preview = self.service.prepare_import(self.service.export("global"))
        self.assertEqual(original, self.service.snapshot())
        snapshot = self.change("importApply", token=preview["token"])
        self.assertEqual(4, len(snapshot["profiles"][0]["gestures"]))
        with self.assertRaisesRegex(ValueError, "失效"):
            self.change("importApply", token=preview["token"])

    def test_validation_rejects_wrong_types_nonfinite_and_out_of_range(self):
        for key, value in (("path-width", float("nan")), ("start-threshold", 999), ("paused", "false"), ("direction-mode", 5), ("path-color", "red"), ("trigger-buttons", ["right", "right"])):
            with self.assertRaises(ValueError): self.change("setting", key=key, value=value)
        self.assertEqual(4.0, self.settings.get("path-width"))
        self.change("setting", key="path-width", value=6.5)
        self.assertEqual(6.5, self.settings.get("path-width"))

    def test_ctrl_panel_is_independent_and_keeps_one_usable_entry(self):
        self.assertIs(self.service.snapshot()["settings"]["ctrl-panel-enabled"], True)
        self.change("setting", key="middle-panel-enabled", value=False)
        self.change("setting", key="trigger-buttons", value=[])
        with self.assertRaisesRegex(ValueError, "面板入口"):
            self.change("setting", key="ctrl-panel-enabled", value=False)
        self.assertIs(self.settings.get("ctrl-panel-enabled"), True)
        self.change("setting", key="middle-panel-enabled", value=True)
        self.change("setting", key="ctrl-panel-enabled", value=False)
        self.assertIs(self.service.snapshot()["settings"]["ctrl-panel-enabled"], False)
        with self.assertRaises(ValueError):
            self.change("setting", key="ctrl-panel-enabled", value="true")

    def test_only_explicit_resume_from_disabled_activates_the_backend(self):
        activate = mock.Mock(side_effect=RuntimeError("permission denied"))
        self.service.activate_backend = activate
        self.change("setting", key="paused", value=True)
        self.change("setting", key="paused", value=False)
        self.change("setting", key="enabled", value=False)
        self.change("setting", key="paused", value=True)
        activate.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            self.change("setting", key="paused", value=False)
        self.assertFalse(self.settings.get("enabled"))
        self.assertTrue(self.settings.get("paused"))
        activate.side_effect = None
        self.change("setting", key="paused", value=False)
        self.assertEqual(2, activate.call_count)
        self.assertTrue(self.settings.get("enabled"))
        self.assertFalse(self.settings.get("paused"))

    def test_legacy_disabled_state_is_preserved_until_explicit_resume(self):
        for paused in (False, True):
            self.settings.set("enabled", False)
            self.settings.set("paused", paused)
            snapshot = self.change("setting", key="show-path", value=False)
            self.assertFalse(snapshot["settings"]["enabled"])
            self.assertIs(snapshot["settings"]["paused"], paused)
            self.assertTrue(snapshot["settings"]["show-command-name"])
            snapshot = self.change("setting", key="paused", value=False)
            self.assertTrue(snapshot["settings"]["enabled"])
            self.assertFalse(snapshot["settings"]["paused"])

    def test_ctrl_keyboard_access_notice_is_specific_to_wayland(self):
        with mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}), \
                mock.patch("wgestures.evdev_backend.probe_evdev") as probe:
            probe.return_value = {"ctrlPanelAvailable": False, "ctrlPanelError": "键盘尚未授权"}
            self.assertEqual("键盘尚未授权", self.service.snapshot()["capabilities"]["ctrlPanelNotice"])
            probe.return_value = {"ctrlPanelAvailable": True, "ctrlPanelError": None}
            self.assertNotIn("ctrlPanelNotice", self.service.snapshot()["capabilities"])
        with mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11"}), \
                mock.patch("wgestures.evdev_backend.probe_evdev") as probe:
            self.assertNotIn("ctrlPanelNotice", self.service.snapshot()["capabilities"])
            probe.assert_not_called()

    def test_skin_choices_validate_and_preserve_gestures(self):
        before = self.service.snapshot()
        self.assertEqual("system", before["settings"]["panel-skin"])
        choices = before["capabilities"]["panelSkins"]
        self.assertEqual(["system", "frost", "graphite", "navy", "cream", "celadon", "violet"],
                         [skin["id"] for skin in choices])
        original = Path(self.store.path).read_bytes()
        for skin in choices:
            result = self.change("setting", key="panel-skin", value=skin["id"])
            self.assertEqual(skin["id"], result["settings"]["panel-skin"])
        for invalid in ("unknown", "", None, {}, 0):
            with self.assertRaisesRegex(ValueError, "皮肤"):
                self.change("setting", key="panel-skin", value=invalid)
        self.assertEqual("violet", self.settings.get("panel-skin"))
        self.assertEqual(original, Path(self.store.path).read_bytes())

    def test_reorder_and_reset_preserve_general_settings(self):
        snapshot = self.change("gestureMove", profileId="global", id="gesture-paste", delta=-1)
        self.assertEqual("gesture-paste", snapshot["profiles"][0]["gestures"][0]["id"])
        self.change("setting", key="path-width", value=7)
        snapshot = self.change("reset")
        self.assertEqual("gesture-copy", snapshot["profiles"][0]["gestures"][0]["id"])
        self.assertEqual(7, snapshot["settings"]["path-width"])

    def test_panel_scale_accepts_percentages_without_rewriting_gestures(self):
        self.assertEqual(100, self.service.snapshot()["settings"]["panel-scale"])
        original = Path(self.store.path).read_bytes()
        for percent in (50, 75, 100, 125, 200):
            result = self.change("setting", key="panel-scale", value=percent)
            self.assertEqual(percent, result["settings"]["panel-scale"])
            self.assertIsInstance(self.settings.get("panel-scale"), int)
        for invalid in (49, 201, 100.5, "125", True, None, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                self.change("setting", key="panel-scale", value=invalid)
        self.assertEqual(200, self.settings.get("panel-scale"))
        self.assertEqual(original, Path(self.store.path).read_bytes())

    def test_panel_default_expanded_is_boolean_and_preserves_gestures(self):
        self.assertIs(False, self.service.snapshot()["settings"]["panel-default-expanded"])
        original = Path(self.store.path).read_bytes()
        for value in (True, False, True):
            result = self.change("setting", key="panel-default-expanded", value=value)
            self.assertIs(value, result["settings"]["panel-default-expanded"])
        for invalid in (0, 1, "true", "false", None, []):
            with self.assertRaises(ValueError):
                self.change("setting", key="panel-default-expanded", value=invalid)
        reloaded = SettingsService(self.store, self.settings)
        self.assertIs(True, reloaded.snapshot()["settings"]["panel-default-expanded"])
        self.assertEqual(original, Path(self.store.path).read_bytes())

    def test_older_schema_defaults_new_scale_and_reports_save_failure(self):
        settings = Settings.__new__(Settings)
        settings._fallback = copy.deepcopy(DEFAULTS)
        settings._settings = object()  # Any attempted Gio call would fail.
        settings._schema = type("OldSchema", (), {"has_key": lambda _self, _key: False})()
        self.assertEqual(100, settings.get("panel-scale"))
        self.assertIsNone(settings.connect("panel-scale", lambda: None))
        with self.assertRaisesRegex(ValueError, "重新安装"):
            settings.set("panel-scale", 125)
        self.assertEqual(100, settings.get("panel-scale"))

    def test_recognition_uses_current_direction_mode(self):
        self.assertEqual(["up", "right"], self.service.recognize([[0, 100], [0, 70], [0, 40], [40, 40]])["directions"])
        with self.assertRaises(ValueError): self.service.recognize([[0, 0], [float("inf"), 1]])

    def test_rejected_autostart_setting_leaves_desktop_file_unchanged(self):
        from wgestures.autostart import set_session_autostart
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.temp.name,
                                         "XDG_SESSION_TYPE": "x11"}):
            for initial in (True, False):
                for failure in (None, OSError("settings locked")):
                    with self.subTest(initial=initial, failure=failure):
                        self.settings.set("autostart-enabled", initial)
                        path = Path(set_session_autostart(initial))
                        before = path.read_bytes()
                        with mock.patch.object(self.settings, "set", side_effect=failure), \
                                self.assertRaises((ValueError, OSError)):
                            self.change("setting", key="autostart-enabled", value=not initial)
                        self.assertEqual(path.read_bytes(), before)
                        self.assertIs(self.settings.get("autostart-enabled"), initial)

    def test_autostart_file_failure_rolls_back_setting(self):
        from wgestures.autostart import set_session_autostart
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.temp.name,
                                         "XDG_SESSION_TYPE": "x11"}):
            # Create the gesture store before failing the desktop-file rename.
            self.service.snapshot()
            for initial in (True, False):
                self.settings.set("autostart-enabled", initial)
                path = Path(set_session_autostart(initial))
                before = path.read_bytes()
                with mock.patch.object(self.settings, "set", wraps=self.settings.set) as write, \
                        mock.patch("wgestures.autostart.os.replace", side_effect=OSError("read only")), \
                        self.assertRaisesRegex(OSError, "read only"):
                    self.change("setting", key="autostart-enabled", value=not initial)
                self.assertEqual(write.call_args_list, [mock.call("autostart-enabled", not initial),
                                                       mock.call("autostart-enabled", initial)])
                self.assertIs(self.settings.get("autostart-enabled"), initial)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_autostart_success_preserves_custom_entry(self):
        from wgestures.autostart import autostart_path, session_autostart_enabled
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.temp.name,
                                         "XDG_SESSION_TYPE": "x11"}):
            path = Path(autostart_path())
            path.parent.mkdir(parents=True)
            path.write_text("[Desktop Entry]\nType=Application\nExec=/custom/wgestures --daemon\n")
            for enabled in (False, True) * 150:
                self.change("setting", key="autostart-enabled", value=enabled)
                self.assertIs(self.settings.get("autostart-enabled"), enabled)
                self.assertIs(session_autostart_enabled(), enabled)
                self.assertIn("Exec=/custom/wgestures --daemon\n", path.read_text())

    def test_rejected_autostart_setting_does_not_create_override(self):
        from wgestures.autostart import autostart_path
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.temp.name,
                                         "XDG_SESSION_TYPE": "x11"}), \
                mock.patch.object(self.settings, "set", return_value=False):
            with self.assertRaisesRegex(ValueError, "设置未能写入"):
                self.change("setting", key="autostart-enabled", value=False)
            self.assertFalse(Path(autostart_path()).exists())

    def test_autostart_failed_rollback_is_reported(self):
        set_value = self.settings.set
        def reject_rollback(key, value):
            if value is False:
                set_value(key, value)
        with mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11"}), \
                mock.patch.object(self.settings, "set", side_effect=reject_rollback), \
                mock.patch("wgestures.settings_service.set_session_autostart",
                           side_effect=OSError("read only")):
            with self.assertRaisesRegex(ValueError, "未能回滚") as failure:
                self.change("setting", key="autostart-enabled", value=False)
            self.assertIsInstance(failure.exception.__context__, OSError)


if __name__ == "__main__": unittest.main()
