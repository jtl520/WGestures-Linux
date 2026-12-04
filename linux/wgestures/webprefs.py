"""GTK/WebKit host for the shared, bundled settings interface."""
from __future__ import unicode_literals

import io
import json
import os
import subprocess
import sys
import tempfile

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_foreign("cairo")
try:
    gi.require_version("WebKit2", "4.1")
except ValueError:
    gi.require_version("WebKit2", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2

from .settings_service import SettingsService
from .branding import set_window_icon


def ui_directory():
    package = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(package, "..", "settings-ui"),
                      os.path.join(package, "..", "..", "settings-ui")):
        if os.path.isfile(os.path.join(candidate, "index.html")):
            return os.path.realpath(candidate)
    raise RuntimeError("未找到共享设置界面，请重新安装 CrossGestures。")


def activate_input_backend():
    main = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    try:
        result = subprocess.run([sys.executable, main, "--enable"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError("启用手势后端超时，请检查后台服务。")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "手势后端未启动。")


class SettingsWindow(Gtk.ApplicationWindow):
    def __init__(self, application, service=None):
        Gtk.ApplicationWindow.__init__(self, application=application, title="CrossGestures 设置")
        set_window_icon(self)
        self.set_default_size(1050, 780)
        self.set_size_request(660, 540)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.service = service or SettingsService(activate_backend=activate_input_backend)
        self.entry_uri = Gio.File.new_for_path(os.path.join(ui_directory(), "index.html")).get_uri()
        manager = WebKit2.UserContentManager()
        manager.connect("script-message-received::crossgestures", self._message)
        manager.register_script_message_handler("crossgestures")
        self.web = WebKit2.WebView.new_with_user_content_manager(manager)
        self.web.get_settings().set_property("enable-developer-extras", False)
        self.web.get_settings().set_property("enable-html5-database", False)
        self.web.connect("decide-policy", self._policy)
        self.web.connect("permission-request", lambda _web, request: (request.deny(), True)[1])
        self.web.connect("context-menu", lambda *_args: True)
        self.add(self.web)
        self.connect("delete-event", self._delete)
        self.connect("window-state-event", self._state_changed)
        self.web.load_uri(self.entry_uri)

    def _policy(self, _web, decision, kind):
        if kind in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
            uri = decision.get_navigation_action().get_request().get_uri()
            if uri != self.entry_uri:
                decision.ignore()
                return True
        return False

    def _delete(self, *_args):
        # The daemon is independent. Destroying the view releases WebKit processes.
        return False

    def _state_changed(self, _window, event):
        if (self.service.settings.get("minimize-to-tray") and
                event.changed_mask & Gdk.WindowState.ICONIFIED and
                event.new_window_state & Gdk.WindowState.ICONIFIED):
            self.hide()
        return False

    def _message(self, _manager, result):
        message = None
        try:
            if self.web.get_uri() != self.entry_uri:
                return
            message = json.loads(result.get_js_value().to_string())
            if not isinstance(message, dict) or not isinstance(message.get("id"), int):
                raise ValueError("无效设置请求。")
            params = message.get("params") or {}
            if not isinstance(params, dict):
                raise ValueError("无效设置参数。")
            value = self.dispatch(message.get("method"), params)
            response = {"id": message["id"], "result": value}
        except Exception as error:
            response = {"id": message.get("id") if isinstance(message, dict) else None, "error": str(error)}
        script = "window.CrossGesturesNative.receive(" + json.dumps(response, ensure_ascii=True) + ");"
        self.web.run_javascript(script, None, None, None)

    def dispatch(self, method, params):
        if method == "snapshot":
            return self.service.snapshot()
        if method == "recognize":
            return self.service.recognize(params.get("points"))
        if method in ("export", "importPreview", "fullExport", "fullImportPreview"):
            full = method in ("fullExport", "fullImportPreview")
            save = method in ("export", "fullExport")
            extension = "cgbak" if full else "cgestures"
            titles = {"export": "导出配置", "importPreview": "导入配置",
                      "fullExport": "导出完整配置", "fullImportPreview": "恢复完整备份"}
            dialog = Gtk.FileChooserDialog(title=titles[method], transient_for=self,
                                           action=Gtk.FileChooserAction.SAVE if save else Gtk.FileChooserAction.OPEN)
            dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "保存" if save else "打开", Gtk.ResponseType.OK)
            file_filter = Gtk.FileFilter()
            file_filter.set_name("CrossGestures Linux 完整备份" if full else "CrossGestures 配置")
            file_filter.add_pattern("*." + extension)
            if not save and not full:
                file_filter.add_pattern("*.wg2")
            dialog.add_filter(file_filter)
            if save:
                dialog.set_do_overwrite_confirmation(True)
                dialog.set_current_name("CrossGestures." + extension)
            path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
            dialog.destroy()
            if not path:
                return None
            if not save:
                limit = (50 if full else 10) * 1024 * 1024
                with io.open(path, "rb") as stream:
                    data = stream.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("文件不能超过 {0} MB。".format(limit // (1024 * 1024)))
                text = data.decode("utf-8-sig")
                return self.service.prepare_full_import(text) if full else self.service.prepare_import(text)
            text = self.service.export_full() if full else self.service.export(params.get("profileId", "global"))
            if full and len(text.encode("utf-8")) > 50 * 1024 * 1024:
                raise ValueError("完整备份不能超过 50 MB。")
            descriptor, temporary = tempfile.mkstemp(prefix=".crossgestures-", dir=os.path.dirname(path))
            try:
                with io.open(descriptor, "w", encoding="utf-8", closefd=True) as stream:
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return {"message": "已导出常规设置、全部手势及快捷面板。" if full else "已导出当前应用配置。"}
        return self.service.mutate(method, params)


class SettingsApplication(Gtk.Application):
    def __init__(self):
        Gtk.Application.__init__(self, application_id="com.jtl520.CrossGestures.Settings",
                                 flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        window = next((w for w in self.get_windows() if isinstance(w, SettingsWindow)), None)
        if window is None:
            window = SettingsWindow(self)
        window.deiconify()
        window.show_all()
        window.present()


def run_preferences():
    return SettingsApplication().run([])
