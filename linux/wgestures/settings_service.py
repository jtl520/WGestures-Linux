"""Native adapter for the settings UI; independent of GTK and the web renderer."""
from __future__ import unicode_literals

import copy
import hashlib
import json
import math
import os
import re
import uuid
from contextlib import ExitStack

from .autostart import set_session_autostart
from . import __version__
from .config import ACTION_TYPES, WINDOW_OPERATIONS, create_default_config, normalize_config
from .gesture import DIRECTIONS, GestureRecognizer, gesture_key
from .portable import export_portable_config, import_config
from .settings import DEFAULTS, Settings
from .panel import PanelStore, normalize_panel
from .panel_skins import SKINS, SKIN_CHOICES
from .shortcut import normalize_accelerator, display_accelerator
from .storage import ConfigStore


MATCHERS = ("wmClass", "desktopId", "gtkApplicationId", "sandboxedAppId")
NUMBERS = {"direction-mode": (4, 8), "start-threshold": (2, 100),
           "segment-threshold": (2, 200), "path-width": (1, 24), "fade-duration": (0, 3000),
           "panel-scale": (50, 200)}


class SettingsService(object):
    def __init__(self, store=None, settings=None, panel_store=None, activate_backend=None):
        self.store = store or ConfigStore()
        self.settings = settings or Settings()
        self.panel_store = panel_store or PanelStore()
        self.activate_backend = activate_backend
        self.pending_import = None
        self.pending_full_import = None

    def _config(self):
        return self.store.load()["config"]

    def _values(self):
        return dict((key, self.settings.get(key)) for key in DEFAULTS if key != "config-revision")

    def _revision(self, config):
        value = json.dumps([config, self._values()], sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _profiles(config):
        return [config["globalProfile"]] + config["profiles"]

    def _profile(self, config, identity):
        for profile in self._profiles(config):
            if profile["id"] == identity:
                return profile
        raise ValueError("应用配置已不存在，请重新选择。")

    @staticmethod
    def _gesture(profile, identity):
        for item in profile["gestures"]:
            if item["id"] == identity:
                return item
        raise ValueError("手势已不存在，请刷新后重试。")

    def snapshot(self):
        config = self._config()
        actions = dict((a["id"], a) for a in config["actions"])
        profiles = copy.deepcopy(self._profiles(config))
        for profile in profiles:
            for gesture in profile["gestures"]:
                gesture["action"] = copy.deepcopy(actions[gesture["actionId"]])
                if gesture["action"]["type"] == "ShortcutAction":
                    try:
                        gesture["action"]["accelerator"] = display_accelerator(gesture["action"]["accelerator"])
                    except ValueError:
                        # Keep the editor usable for an invalid legacy value;
                        # normal import/save paths reject it before persistence.
                        pass
                gesture["editable"] = gesture["button"] != "middle"
        capabilities = {"actions": list(ACTION_TYPES), "operations": list(WINDOW_OPERATIONS),
                        "matchers": list(MATCHERS), "reorder": True, "legacy": False, "fullBackup": True,
                        "panelSkins": SKIN_CHOICES}
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            from .evdev_backend import probe_evdev
            probe = probe_evdev()
            if not probe.get("ctrlPanelAvailable"):
                capabilities["ctrlPanelNotice"] = probe.get("ctrlPanelError") or "Ctrl 入口需要可读取的键盘设备。"
        return {"platform": "Ubuntu / Linux", "version": __version__, "revision": self._revision(config),
                "settings": self._values(), "profiles": profiles, "capabilities": capabilities}

    def _save(self, config):
        used = set(g["actionId"] for p in self._profiles(config) for g in p["gestures"])
        config["actions"] = [a for a in config["actions"] if a["id"] in used]
        normalized = normalize_config(config)
        if normalized["warnings"]:
            raise ValueError("\n".join(normalized["warnings"]))
        self.store.save(normalized["config"])
        self.settings.bump_revision()

    @staticmethod
    def _validate_setting(key, value):
        if key not in DEFAULTS or key == "config-revision":
            raise ValueError("未知设置项。")
        if isinstance(DEFAULTS[key], bool):
            if not isinstance(value, bool):
                raise ValueError("开关值无效。")
        elif key in NUMBERS:
            lower, upper = NUMBERS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("请输入有效数字。")
            if not lower <= value <= upper or (key != "path-width" and value != int(value)):
                raise ValueError("数值超出允许范围。")
            if key == "direction-mode" and value not in (4, 8):
                raise ValueError("仅支持四方向或八方向。")
            value = float(value) if key == "path-width" else int(value)
        elif key in ("path-color", "invalid-path-color"):
            if not isinstance(value, str) or not re.match(r"^#[0-9a-fA-F]{6}$", value):
                raise ValueError("颜色必须为 #RRGGBB。")
        elif key == "panel-skin":
            if not isinstance(value, str) or value not in ["system"] + list(SKINS):
                raise ValueError("未知面板皮肤。")
        elif key == "trigger-buttons":
            if not isinstance(value, list) or any(b not in ("right", "x1", "x2") for b in value) or len(set(value)) != len(value):
                raise ValueError("触发按钮无效。")
        return value

    def _write_setting(self, key, value):
        previous = self.settings.get(key)
        self.settings.set(key, value)
        if self.settings.get(key) != value:
            raise ValueError("设置未能写入，请检查 GSettings 权限。")
        if key == "autostart-enabled":
            try:
                set_session_autostart(value)
            except Exception:
                self.settings.set(key, previous)
                if self.settings.get(key) != previous:
                    raise ValueError("启动文件写入失败，且自启动设置未能回滚，请检查权限。")
                raise

    def _set(self, key, value):
        value = self._validate_setting(key, value)
        entrances = ("trigger-buttons", "middle-panel-enabled", "ctrl-panel-enabled")
        if key in entrances and not any(value if name == key else self.settings.get(name)
                                        for name in entrances):
            raise ValueError("请至少保留一个手势按钮或面板入口。")
        # Explicitly resuming from the old disabled state may also need to
        # start the input daemon and re-enable the GNOME extension.
        if key == "paused" and not value and not self.settings.get("enabled"):
            previous_pause = self.settings.get("paused")
            try:
                self._write_setting("paused", False)
                if self.activate_backend:
                    self.activate_backend()
                self._write_setting("enabled", True)
            except Exception:
                self._write_setting("enabled", False)
                self._write_setting("paused", previous_pause)
                raise
        else:
            self._write_setting(key, value)

    def mutate(self, method, params):
        config = self._config()
        if params.get("revision") != self._revision(config):
            raise ValueError("配置已在其他窗口中修改，请刷新后重试。")
        if method == "setting":
            self._set(params.get("key"), params.get("value"))
            return {"snapshot": self.snapshot()}
        if method == "fullImportApply":
            self._restore_full_backup(params.get("token"), config)
            return {"snapshot": self.snapshot()}
        if method.startswith("gesture"):
            profile = self._profile(config, params.get("profileId"))
            if method == "gestureSave":
                self._save_gesture(config, profile, params)
            elif method == "gestureDelete":
                profile["gestures"].remove(self._gesture(profile, params.get("id")))
            elif method == "gestureMove":
                self._move(profile["gestures"], self._gesture(profile, params.get("id")), params.get("delta"))
            else:
                raise ValueError("未知操作。")
        elif method == "profileSave":
            self._save_profile(config, params)
        elif method in ("profileDelete", "profileToggle", "profileMove"):
            profile = self._profile(config, params.get("id"))
            if method == "profileToggle":
                if not isinstance(params.get("enabled"), bool):
                    raise ValueError("开关值无效。")
                profile["enabled"] = params["enabled"]
            elif profile["id"] == "global":
                raise ValueError("不能移除或移动全局配置。")
            elif method == "profileDelete":
                config["profiles"].remove(profile)
            else:
                self._move(config["profiles"], profile, params.get("delta"))
        elif method == "reset":
            config = create_default_config()
        elif method == "importApply":
            if not self.pending_import or params.get("token") != self.pending_import[0]:
                raise ValueError("导入预览已失效，请重新选择文件。")
            self._merge(config, self.pending_import[1])
        else:
            raise ValueError("未知操作。")
        self._save(config)
        if method == "importApply":
            self.pending_import = None
        return {"snapshot": self.snapshot()}

    @staticmethod
    def _move(items, item, delta):
        if delta not in (-1, 1):
            raise ValueError("移动方向无效。")
        index = items.index(item)
        target = index + delta
        if 0 <= target < len(items):
            items[index], items[target] = items[target], items[index]

    def _save_gesture(self, config, profile, params):
        name = str(params.get("name") or "").strip()
        if not name or len(name) > 120:
            raise ValueError("请填写 1–120 字的手势名称。")
        button = params.get("button")
        directions = params.get("directions")
        if button not in ("right", "x1", "x2"):
            raise ValueError("触发按钮无效。")
        if not isinstance(directions, list) or not 1 <= len(directions) <= 32 or any(d not in DIRECTIONS for d in directions):
            raise ValueError("手势方向无效。")
        existing = self._gesture(profile, params["id"]) if params.get("id") else None
        key = gesture_key(button, directions)
        for item in profile["gestures"]:
            if item is not existing and gesture_key(item["button"], item["directions"]) == key:
                raise ValueError("与手势“{0}”冲突。".format(item["name"]))
        action = copy.deepcopy(params.get("action"))
        if not isinstance(action, dict) or action.get("type") not in ACTION_TYPES:
            raise ValueError("动作类型无效。")
        if action["type"] == "ShortcutAction":
            action["accelerator"] = normalize_accelerator(action.get("accelerator", ""))
        elif action["type"] == "WindowAction" and action.get("operation") not in WINDOW_OPERATIONS:
            raise ValueError("窗口动作无效。")
        elif action["type"] in ("CommandAction", "LaunchAction"):
            field = "command" if action["type"] == "CommandAction" else "target"
            if not isinstance(action.get(field), str) or not action[field].strip():
                raise ValueError("动作内容不能为空。")
        # Imported gestures may share an action. Fork it for this edit while keeping
        # its enabled state, which is not exposed in the shared gesture editor.
        enabled = True
        if existing:
            original = next(item for item in config["actions"] if item["id"] == existing["actionId"])
            enabled = original["enabled"]
        action.update({"id": "action-" + uuid.uuid4().hex, "name": name, "enabled": enabled})
        config["actions"].append(action)
        gesture = existing if existing is not None else {"id": "gesture-" + uuid.uuid4().hex, "enabled": True}
        gesture.update({"name": name, "button": button, "directions": directions, "actionId": action["id"]})
        if existing is None:
            profile["gestures"].append(gesture)

    def _save_profile(self, config, params):
        name = str(params.get("name") or "").strip()
        if not name or len(name) > 120:
            raise ValueError("请填写应用名称。")
        matchers = params.get("matchers")
        profile = self._profile(config, params["id"]) if params.get("id") else None
        unbound = profile and profile.get("legacyExecutablePath") and not profile["matchers"]
        if not isinstance(matchers, list) or (not matchers and not unbound):
            raise ValueError("请填写至少一个应用匹配条件。")
        for matcher in matchers:
            if not isinstance(matcher, dict) or matcher.get("type") not in MATCHERS or not isinstance(matcher.get("value"), str) or not matcher["value"].strip():
                raise ValueError("应用匹配条件无效。")
            matcher["value"] = matcher["value"].strip()
        if len({(m["type"], m["value"].lower()) for m in matchers}) != len(matchers):
            raise ValueError("应用匹配条件重复。")
        if profile and profile["id"] == "global":
            raise ValueError("全局配置不使用应用匹配条件。")
        for other in config["profiles"]:
            if other is profile:
                continue
            if any(a["type"] == b["type"] and a["value"].lower() == b["value"].lower() for a in matchers for b in other["matchers"]):
                raise ValueError("匹配条件已被“{0}”使用。".format(other["name"]))
        for key in ("enabled", "inheritGlobal"):
            if not isinstance(params.get(key), bool):
                raise ValueError("应用开关值无效。")
        if profile is None:
            profile = {"id": "profile-" + uuid.uuid4().hex, "gestures": []}
            config["profiles"].append(profile)
        profile.update({"name": name, "enabled": params["enabled"], "inheritGlobal": params["inheritGlobal"], "matchers": matchers})

    def export_full(self):
        backup = {"format": "CrossGestures/Linux", "version": 1, "settings": self._values(),
                  "gestures": self._config(), "panel": self.panel_store.load()["config"]}
        return json.dumps(backup, ensure_ascii=False, indent=2, allow_nan=False) + "\n"

    def prepare_full_import(self, text):
        self.pending_full_import = None
        backup = json.loads(text)
        if (not isinstance(backup, dict) or backup.get("format") != "CrossGestures/Linux" or
                type(backup.get("version")) is not int or backup["version"] != 1):
            raise ValueError("请选择受支持的 Linux 完整备份。")
        settings = backup.get("settings")
        if not isinstance(settings, dict) or set(settings) != set(DEFAULTS) - {"config-revision"}:
            raise ValueError("备份中的常规设置不完整或版本不兼容。")
        for key, value in settings.items():
            settings[key] = self._validate_setting(key, value)
        if not any(settings[key] for key in ("trigger-buttons", "middle-panel-enabled", "ctrl-panel-enabled")):
            raise ValueError("备份必须保留至少一个手势按钮或面板入口。")
        for key, normalize in (("gestures", normalize_config), ("panel", normalize_panel)):
            raw = backup.get(key)
            if not isinstance(raw, dict) or type(raw.get("schemaVersion")) is not int:
                raise ValueError("备份缺少有效的手势或面板配置。")
            result = normalize(raw)
            if result["warnings"] or result["config"] != raw:
                raise ValueError("备份包含不完整或无法还原的手势或面板配置。")
        token = uuid.uuid4().hex
        self.pending_full_import = (token, backup, self._revision(self._config()), self.panel_store.load()["config"])
        gestures = sum(len(profile["gestures"]) for profile in self._profiles(backup["gestures"]))
        return {"token": token, "message": "将替换当前常规设置、全部手势及快捷面板。备份含 {0} 个手势、{1} 个应用配置、{2} 个面板页面。".format(
            gestures, len(backup["gestures"]["profiles"]), len(backup["panel"]["pages"]))}

    def _restore_full_backup(self, token, current_config):
        if not self.pending_full_import or token != self.pending_full_import[0]:
            raise ValueError("恢复预览已失效，请重新选择文件。")
        _, backup, revision, previous_panel = self.pending_full_import
        with self.panel_store._locked(), ExitStack() as undo:
            if revision != self._revision(current_config) or previous_panel != self.panel_store.load()["config"]:
                raise ValueError("预览后配置已变化，请重新选择备份。")
            if current_config != backup["gestures"]:
                self.store.save(backup["gestures"])
                undo.callback(self.store.save, current_config, create_backup=False)
            if previous_panel != backup["panel"]:
                self.panel_store.save(backup["panel"])
                undo.callback(self.panel_store.save, previous_panel, create_backup=False)
            # Enable the replacement input route before disabling the old one.
            activate = backup["settings"]["enabled"] and not self.settings.get("enabled")
            ordered = sorted(backup["settings"].items(), key=lambda item: not bool(item[1]))
            for key, value in ordered:
                old_value = self.settings.get(key)
                if old_value != value:
                    undo.callback(self._write_setting, key, old_value)
                    self._write_setting(key, value)
            if activate and self.activate_backend:
                self.activate_backend()
            self.settings.bump_revision()
            undo.pop_all()
        self.pending_full_import = None

    def export(self, identity):
        config = self._config()
        profile = self._profile(config, identity)
        if identity != "global":
            config["globalProfile"]["gestures"] = []
            config["profiles"] = [profile]
        else:
            config["profiles"] = []
        used = set(g["actionId"] for g in profile["gestures"])
        config["actions"] = [a for a in config["actions"] if a["id"] in used]
        return export_portable_config(config)

    def prepare_import(self, text):
        imported = import_config(text)
        token = uuid.uuid4().hex
        self.pending_import = (token, imported["config"])
        report = imported["report"]
        message = "可导入 {0} 个手势。".format(report["imported"])
        if report["unsupported"]:
            message += "\n\n跳过或修正：\n" + "\n".join(str(x) for x in report["unsupported"])
        if report["unboundProfiles"]:
            message += "\n\n以下应用需重新绑定：\n" + "\n".join(x["name"] for x in report["unboundProfiles"])
        return {"token": token, "message": message}

    def _merge(self, config, imported):
        def matcher_key(profile):
            return frozenset((item["type"], str(item["value"]).lower())
                             for item in profile["matchers"])

        actions = dict((a["id"], a) for a in imported["actions"])
        for source in self._profiles(imported):
            if source["id"] == "global":
                target = config["globalProfile"]
            else:
                target = next((p for p in config["profiles"] if matcher_key(p) == matcher_key(source) and p.get("legacyExecutablePath") == source.get("legacyExecutablePath") and (p["matchers"] or p.get("legacyExecutablePath"))), None)
                if target is None:
                    target = copy.deepcopy(source)
                    target.update({"id": "profile-" + uuid.uuid4().hex, "gestures": []})
                    config["profiles"].append(target)
            for gesture in source["gestures"]:
                action = copy.deepcopy(actions[gesture["actionId"]])
                action["id"] = "action-" + uuid.uuid4().hex
                config["actions"].append(action)
                new_gesture = copy.deepcopy(gesture)
                new_gesture.update({"id": "gesture-" + uuid.uuid4().hex, "actionId": action["id"]})
                key = gesture_key(gesture["button"], gesture["directions"])
                old = next((g for g in target["gestures"] if gesture_key(g["button"], g["directions"]) == key), None)
                if old is None:
                    target["gestures"].append(new_gesture)
                else:
                    target["gestures"][target["gestures"].index(old)] = new_gesture

    def recognize(self, points):
        if not isinstance(points, list) or not 2 <= len(points) <= 20000:
            raise ValueError("请绘制一段有效轨迹。")
        if any(not isinstance(p, list) or len(p) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in p) for p in points):
            raise ValueError("轨迹坐标无效。")
        recognizer = GestureRecognizer(int(self.settings.get("direction-mode")), 5, 12)
        recognizer.begin(*points[0])
        for point in points[1:]:
            recognizer.add_point(*point)
        result = recognizer.finish()
        return {"directions": result["directions"] if result["effective"] else []}
