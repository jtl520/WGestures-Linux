from __future__ import print_function, unicode_literals

import io
import copy
import json
import os
import shlex
import shutil
import subprocess
import threading
import time
import uuid
import cairo

import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .panel_skins import resolve_skin
from .panel_command import launch_panel_command, panel_command_spec

from .panel import (PANEL_ITEM_TYPES, PANEL_SLOT_COUNT, PanelStore,
                    add_panel_page, create_default_panel, default_panel_label,
                    capture_panel_item, replace_panel_item, transfer_panel_item,
                    desktop_exec_argv, favicon_cache_path, favicon_url,
                    find_running_process_pid, is_valid_favicon, normalize_panel,
                    panel_item_from_drop_uri, panel_page, panel_page_numbers, panel_slots,
                    remove_panel_page, select_panel_page, visible_panel_rows)


TYPE_LABELS = {
    "application": "启动软件",
    "file": "打开文件",
    "folder": "打开文件夹",
    "url": "打开网址",
    "command": "运行命令",
}

FALLBACK_ICON_NAMES = {
    "application": "application-x-executable",
    "file": "text-x-generic",
    "folder": "folder",
    "url": "web-browser",
    "command": "utilities-terminal",
}

_MENU_ICON_NAMES = {
    "application": "application-x-executable-symbolic",
    "file": "text-x-generic-symbolic",
    "folder": "folder-symbolic",
    "url": "web-browser-symbolic",
    "command": "utilities-terminal-symbolic",
    "edit": "document-edit-symbolic",
    "copy": "edit-copy-symbolic",
    "cut": "edit-cut-symbolic",
    "paste": "edit-paste-symbolic",
    "delete": "user-trash-symbolic",
}

_URI_LIST_TARGET = Gtk.TargetEntry.new("text/uri-list", 0, 0)
_PANEL_ITEM_TARGET = Gtk.TargetEntry.new(
    "application/x-crossgestures-panel-item", Gtk.TargetFlags.SAME_APP, 1)


_FAVICON_TIMEOUT_SECONDS = 3


_FILE_MANAGER_COMMANDS_BY_DESKTOP = (
    ("xfce", ("thunar",)),
    ("gnome", ("nautilus",)),
    ("kde", ("dolphin",)),
    ("plasma", ("dolphin",)),
    ("cinnamon", ("nemo",)),
    ("mate", ("caja",)),
    ("lxqt", ("pcmanfm-qt",)),
    ("lxde", ("pcmanfm",)),
)
_FILE_MANAGER_FALLBACK_COMMANDS = (
    "thunar", "nautilus", "dolphin", "nemo", "caja", "pcmanfm-qt", "pcmanfm",
)


def panel_layout_for_area(width, height, percent=100):
    """Return adaptive GTK panel dimensions for a logical monitor area."""
    scale = max(0.85, min(1.25, min(width, height) / 1080.0))
    base = (
        int(round(84 * scale)), int(round(84 * scale)),
        int(round(36 * scale)), max(3, int(round(4 * scale))),
        max(8, int(round(10 * scale))),
    )
    return tuple(max(1, int(round(value * percent / 100.0))) for value in base)


def _file_manager_commands(desktop=None):
    """Return installed-file-manager candidates in desktop-preferred order."""
    desktop_name = (desktop if desktop is not None else
                    (os.environ.get("XDG_CURRENT_DESKTOP") or
                     os.environ.get("DESKTOP_SESSION") or "")).lower()
    commands = []
    for marker, preferred in _FILE_MANAGER_COMMANDS_BY_DESKTOP:
        if marker in desktop_name:
            commands.extend(preferred)
    commands.extend(_FILE_MANAGER_FALLBACK_COMMANDS)
    return list(dict.fromkeys(commands))


def _launch_folder(path, popen=None, which=None, uri_launcher=None, desktop=None):
    """Open a directory with a file manager, never a search/indexing app."""
    popen = popen or subprocess.Popen
    which = which or shutil.which
    for command in _file_manager_commands(desktop):
        executable = which(command)
        if executable:
            popen([executable, path], close_fds=True)
            return
    launcher = uri_launcher or Gio.AppInfo.launch_default_for_uri
    launcher(Gio.File.new_for_path(path).get_uri(), None)


def _favicon_cache_directory():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "wgestures", "favicons")


def _favicon_bytes(url):
    import urllib.request

    request = urllib.request.Request(
        url, headers={"User-Agent": "CrossGestures/2.1 quick-panel favicon"})
    with urllib.request.urlopen(
            request, timeout=_FAVICON_TIMEOUT_SECONDS) as response:
        data = response.read(256 * 1024 + 1)
    return data if is_valid_favicon(data) else None


def _favicon_candidate_urls(target):
    """Prefer the site itself, then handle sites that reject icon clients."""
    direct = favicon_url(target)
    if not direct:
        return []
    from urllib.parse import quote, urlsplit
    host = (urlsplit(target).hostname or "").lower()
    return [
        direct,
        "https://www.google.com/s2/favicons?domain={0}&sz=128".format(
            quote(host, safe="")),
    ]


def _ensure_favicon(item, on_ready):
    # 后台线程下载站点图标；仅下载成功时回调（无新数据不打断面板交互，
    # 离线或站点无图标时静默保持通用图标）。
    url = favicon_url(item["target"])
    if not url:
        return

    def worker():
        if not fetch_favicon(item["target"]):
            return
        GLib.idle_add(on_ready)

    threading.Thread(target=worker, daemon=True).start()


def fetch_favicon(target):
    """Fetch one URL icon for GTK or the GNOME Shell helper process."""
    urls = _favicon_candidate_urls(target)
    if not urls:
        return False
    data = None
    for url in urls:
        try:
            data = _favicon_bytes(url)
        except (OSError, ValueError):
            data = None
        if data:
            break
    if not data:
        return False
    cache_path = favicon_cache_path(_favicon_cache_directory(), target)
    if not cache_path:
        return False
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        temporary = cache_path + ".tmp"
        with io.open(temporary, "wb") as stream:
            stream.write(data)
        os.replace(temporary, cache_path)
        return True
    except OSError:
        return False


_APPLICATION_RECORDS_TTL_SECONDS = 30.0
_APPLICATION_RECORDS_CACHE = {"records": None, "expires": 0.0}


def warm_application_records():
    # 预热应用记录缓存：后台守护启动时调用一次，避免开机后第一次弹出
    # 面板时现场扫描全部 desktop 文件。
    _application_records()


def prewarm_application_records_async():
    threading.Thread(target=warm_application_records, daemon=True).start()


def _application_records():
    # Gio.AppInfo.get_all() scans every installed desktop file; caching the
    # result keeps repeated panel opens fast while still noticing newly
    # installed applications within half a minute.
    now = time.monotonic()
    cache = _APPLICATION_RECORDS_CACHE
    if cache["records"] is not None and now < cache["expires"]:
        return cache["records"]
    records = []
    for application in Gio.AppInfo.get_all():
        app_id = application.get_id()
        if app_id and application.should_show():
            records.append((application.get_display_name() or app_id, app_id, application))
    records.sort(key=lambda item: item[0].lower())
    cache["records"] = records
    cache["expires"] = now + _APPLICATION_RECORDS_TTL_SECONDS
    return records


def _lookup_gicon(item, on_missing_favicon=None):
    icon = None
    try:
        if item["type"] == "application":
            raw_target = item["target"]
            record = next((record for record in _application_records()
                           if record[1] == raw_target), None)
            application = record[2] if record else None
            # DesktopAppInfo.new() raises TypeError (rather than returning
            # None) for paths such as ./studio on current PyGObject. Only a
            # real freedesktop launcher ID belongs in that constructor.
            if (application is None and "/" not in raw_target and
                    raw_target.endswith(".desktop")):
                try:
                    application = Gio.DesktopAppInfo.new(raw_target)
                except (GLib.Error, TypeError):
                    application = None
            icon = application.get_icon() if application else None
            if icon is None:
                target = raw_target
                working_directory = item.get("workingDirectory")
                if not os.path.isabs(target) and working_directory:
                    target = os.path.join(working_directory, target)
                target = os.path.abspath(os.path.expanduser(target))
                if os.path.isfile(target):
                    # Portable applications commonly ship an icon beside the
                    # executable (Android Studio has bin/studio.svg/png).
                    for extension in (".svg", ".png", ".xpm", ".ico"):
                        icon_path = target + extension
                        if os.path.isfile(icon_path):
                            icon = Gio.FileIcon.new(
                                Gio.File.new_for_path(icon_path))
                            break
                    if icon is None:
                        info = Gio.File.new_for_path(target).query_info(
                            "standard::icon", Gio.FileQueryInfoFlags.NONE, None)
                        icon = info.get_icon()
        elif item["type"] in ("file", "folder"):
            info = Gio.File.new_for_path(item["target"]).query_info(
                "standard::icon", Gio.FileQueryInfoFlags.NONE, None)
            icon = info.get_icon()
        elif item["type"] == "url":
            cache_path = favicon_cache_path(
                _favicon_cache_directory(), item["target"])
            if cache_path and os.path.isfile(cache_path):
                with io.open(cache_path, "rb") as stream:
                    data = stream.read()
                if is_valid_favicon(data):
                    icon = Gio.BytesIcon.new(GLib.Bytes.new(data))
            if icon is None and on_missing_favicon is not None:
                on_missing_favicon(item)
    except (GLib.Error, OSError, TypeError):
        icon = None
    return icon


def _cached_gicon(item, size, icon_cache):
    # Cache GIcon objects (headless-safe); widget creation stays separate
    # because Gtk.Image requires a display connection.
    key = (item["type"], item["target"], size)
    icon = icon_cache.get(key)
    if icon is None:
        icon = _lookup_gicon(item)
        icon_cache[key] = icon
    return icon


def _icon_widget(item, size=40, icon_cache=None, on_missing_favicon=None):
    if icon_cache is not None:
        key = (item["type"], item["target"], size)
        icon = icon_cache.get(key)
        if icon is None:
            icon = _lookup_gicon(item, on_missing_favicon=on_missing_favicon)
            icon_cache[key] = icon
    else:
        icon = _lookup_gicon(item, on_missing_favicon=on_missing_favicon)
    if icon is not None:
        image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DIALOG)
        image.set_pixel_size(size)
        return image
    fallback = FALLBACK_ICON_NAMES[item["type"]]
    image = Gtk.Image.new_from_icon_name(fallback, Gtk.IconSize.DIALOG)
    image.set_pixel_size(size)
    return image


def _configure_modal_child(dialog, parent):
    """Keep every chooser above its owner without making the panel topmost."""
    dialog.set_transient_for(parent)
    dialog.set_modal(True)
    dialog.set_destroy_with_parent(True)
    dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
    return dialog


class PanelItemDialog(Gtk.Dialog):
    def __init__(self, parent, index, item=None, initial_type=None):
        Gtk.Dialog.__init__(self, title="编辑格子" if item else "添加格子")
        _configure_modal_child(self, parent)
        self.set_default_size(720, 520)
        self.add_button("取消", Gtk.ResponseType.CANCEL)
        if item:
            self.add_button("删除", Gtk.ResponseType.REJECT)
        self.add_button("保存", Gtk.ResponseType.OK)
        self.index = index
        self.item = dict(item) if item else None
        grid = Gtk.Grid(column_spacing=12, row_spacing=12, margin=18)
        self.get_content_area().pack_start(grid, True, True, 0)

        self.type_combo = Gtk.ComboBoxText()
        for item_type in PANEL_ITEM_TYPES:
            self.type_combo.append(item_type, TYPE_LABELS[item_type])
        selected_type = item["type"] if item else (initial_type or "application")
        self.type_combo.set_active(PANEL_ITEM_TYPES.index(selected_type))
        self.type_combo.connect("changed", self._type_changed)
        self._row(grid, 0, "动作类型", self.type_combo)

        self.label_entry = Gtk.Entry()
        self.label_entry.set_text(item.get("label", "") if item else "")
        self.label_entry.set_placeholder_text("留空时自动生成名称")
        self._row(grid, 1, "显示名称", self.label_entry)

        self.description_entry = Gtk.Entry()
        self.description_entry.set_text(item.get("description", "") if item else "")
        self._row(grid, 2, "功能/用途说明", self.description_entry)

        target_box = Gtk.Box(spacing=8)
        self.target_entry = Gtk.Entry()
        self.target_entry.set_hexpand(True)
        self.target_entry.set_text(item.get("target", "") if item else "")
        target_box.pack_start(self.target_entry, True, True, 0)
        self.choose_button = Gtk.Button(label="选择…")
        self.choose_button.connect("clicked", self._choose_target)
        target_box.pack_start(self.choose_button, False, False, 0)
        self.target_label = self._row(grid, 3, "路径或网址", target_box)

        self.arguments_entry = Gtk.Entry()
        self.arguments_entry.set_text(item.get("arguments", "") if item else "")
        self.arguments_label = self._row(grid, 4, "参数（可选）", self.arguments_entry)

        working_box = Gtk.Box(spacing=8)
        self.working_box = working_box
        self.working_entry = Gtk.Entry()
        self.working_entry.set_hexpand(True)
        self.working_entry.set_text(item.get("workingDirectory", "") if item else "")
        working_box.pack_start(self.working_entry, True, True, 0)
        working_choose = Gtk.Button(label="选择…")
        working_choose.connect("clicked", self._choose_working_directory)
        working_box.pack_start(working_choose, False, False, 0)
        self.working_label = self._row(grid, 5, "工作目录", working_box)

        self.browser_combo = Gtk.ComboBoxText()
        self.browser_combo.append("", "系统默认浏览器")
        browser_ids = set()
        for browser in Gio.AppInfo.get_recommended_for_type("x-scheme-handler/http"):
            browser_id = browser.get_id()
            if browser_id and browser_id not in browser_ids:
                self.browser_combo.append(browser_id, browser.get_display_name() or browser_id)
                browser_ids.add(browser_id)
        saved_browser = item.get("browser", "") if item else ""
        if saved_browser and saved_browser not in browser_ids:
            self.browser_combo.append(saved_browser, saved_browser)
        self.browser_combo.set_active_id(saved_browser)
        if self.browser_combo.get_active() < 0:
            self.browser_combo.set_active(0)
        self.browser_label = self._row(grid, 6, "浏览器", self.browser_combo)

        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.options_box = options
        self.run_as_admin = Gtk.CheckButton(label="以管理员身份运行（通过 pkexec）")
        self.run_as_admin.set_active(bool(item.get("runAsAdministrator")) if item else False)
        self.activate_running = Gtk.CheckButton(label="如果程序已运行，尝试激活已打开的窗口")
        self.activate_running.set_active(bool(item.get("activateIfRunning")) if item else False)
        options.pack_start(self.run_as_admin, False, False, 0)
        options.pack_start(self.activate_running, False, False, 0)
        self.options_label = self._row(grid, 7, "选项", options)

        self.command_file_box = Gtk.Box(spacing=8)
        self.command_file_entry = Gtk.Entry()
        self.command_file_entry.set_hexpand(True)
        self.command_file_entry.set_text(item.get("commandFile", "") if item else "")
        self.command_file_entry.set_placeholder_text("选择脚本或文件")
        self.command_file_box.pack_start(self.command_file_entry, True, True, 0)
        self.command_file_choose = Gtk.Button(label="选择…")
        self.command_file_choose.connect("clicked", self._choose_command_file)
        self.command_file_box.pack_start(self.command_file_choose, False, False, 0)
        # These rows are shared with controls for other action types; their
        # visibility is mutually exclusive in _type_changed.
        self.command_file_label = self._row(grid, 4, "文件（可选）", self.command_file_box)
        self.command_hint = Gtk.Label(label="用 {file} 指定文件位置；未填写时自动追加。", xalign=0)
        self.command_hint.set_line_wrap(True)
        grid.attach(self.command_hint, 1, 6, 1, 1)
        self.keep_terminal_open = Gtk.CheckButton(label="执行后保留终端")
        self.keep_terminal_open.set_active(
            item.get("keepTerminalOpen", True) is not False if item else True)
        grid.attach(self.keep_terminal_open, 1, 7, 1, 1)
        self.arguments_entry.set_tooltip_text(
            "传给程序的额外内容，例如 --project \"/home/user/My Project\"；不要重复填写程序路径。")
        self.working_entry.set_tooltip_text(
            "相当于先在终端执行 cd 到这个目录，再启动程序；./程序名会从这里查找。")
        self.run_as_admin.set_tooltip_text(
            "Linux 使用 pkexec 弹出系统身份认证窗口；认证成功后以 root 身份启动。")
        self.show_all()
        self._type_changed(self.type_combo)
        if item is None and initial_type == "application":
            GLib.idle_add(self._auto_choose_application)

    def _auto_choose_application(self):
        self._choose_target(None)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _row(grid, row, title, widget):
        label = Gtk.Label(label=title, xalign=0)
        grid.attach(label, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
        return label

    def _type_changed(self, _combo):
        item_type = self.type_combo.get_active_id()
        placeholders = {
            "application": "Desktop ID、/绝对路径，或 ./程序名",
            "file": "/home/user/file.txt",
            "folder": "/home/user/Documents",
            "url": "https://example.com",
            "command": "例如 python3 {file}，或输入一条命令",
        }
        self.target_entry.set_placeholder_text(placeholders[item_type])
        self.target_label.set_text({
            "application": "程序或启动目标",
            "file": "文件路径",
            "folder": "文件夹路径",
            "url": "网址",
            "command": "命令（sh）",
        }[item_type])
        self.target_entry.set_tooltip_text({
            "application": "可以填写 Desktop ID、PATH 中的命令、绝对程序路径，或 ./程序名。",
            "file": "要由系统默认应用打开的文件绝对路径。",
            "folder": "要由文件管理器打开的文件夹绝对路径。",
            "url": "完整网址，例如 https://example.com。",
            "command": "使用 /bin/sh 运行，可使用管道和重定向。{file} 必须单独作为一个参数。",
        }[item_type])
        self.arguments_label.set_text("启动参数（不含程序名）")
        self.working_label.set_text("工作目录（启动位置）")
        self.choose_button.set_sensitive(item_type != "url")
        self.choose_button.set_visible(item_type != "command")
        is_application = item_type == "application"
        is_url = item_type == "url"
        is_command = item_type == "command"
        for widget in (self.arguments_label, self.arguments_entry,
                       self.options_label, self.options_box):
            widget.set_visible(is_application)
        for widget in (self.working_label, self.working_box):
            widget.set_visible(is_application or is_command)
        self.working_label.set_text("工作目录" if is_command else "工作目录（启动位置）")
        self.working_entry.set_placeholder_text("留空时使用文件所在目录或主目录" if is_command else "")
        for widget in (self.command_file_label, self.command_file_box,
                       self.command_hint, self.keep_terminal_open):
            widget.set_visible(is_command)
        self.browser_label.set_visible(is_url)
        self.browser_combo.set_visible(is_url)

    def _choose_working_directory(self, _button):
        dialog = Gtk.FileChooserDialog(
            title="选择工作目录",
            action=Gtk.FileChooserAction.SELECT_FOLDER)
        _configure_modal_child(dialog, self)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL,
                           "选择", Gtk.ResponseType.OK)
        if dialog.run() == Gtk.ResponseType.OK:
            self.working_entry.set_text(dialog.get_filename())
        dialog.destroy()

    def _choose_command_file(self, _button):
        dialog = Gtk.FileChooserDialog(title="选择脚本或文件", action=Gtk.FileChooserAction.OPEN)
        _configure_modal_child(dialog, self)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "选择", Gtk.ResponseType.OK)
        if dialog.run() == Gtk.ResponseType.OK:
            self.command_file_entry.set_text(dialog.get_filename())
        dialog.destroy()

    def _choose_target(self, _button):
        item_type = self.type_combo.get_active_id()
        if item_type == "application":
            records = _application_records()
            dialog = Gtk.Dialog(title="选择软件")
            _configure_modal_child(dialog, self)
            dialog.set_default_size(540, 520)
            dialog.add_button("取消", Gtk.ResponseType.CANCEL)
            dialog.add_button("选择可执行文件…", Gtk.ResponseType.APPLY)
            dialog.add_button("选择", Gtk.ResponseType.OK)
            store = Gtk.ListStore(object, str, str)
            for name, app_id, application in records:
                store.append([application.get_icon(), name, app_id])
            search = Gtk.SearchEntry()
            search.set_placeholder_text("搜索应用名称或 Desktop ID")
            filtered = store.filter_new()
            filtered.set_visible_func(lambda model, tree_iter, _data:
                not search.get_text().strip().lower() or
                search.get_text().strip().lower() in model[tree_iter][1].lower() or
                search.get_text().strip().lower() in model[tree_iter][2].lower())
            search.connect("search-changed", lambda _entry: filtered.refilter())
            view = Gtk.TreeView(model=filtered)
            view.append_column(Gtk.TreeViewColumn(
                "", Gtk.CellRendererPixbuf(), gicon=0))
            view.append_column(Gtk.TreeViewColumn(
                "软件", Gtk.CellRendererText(), text=1))
            view.append_column(Gtk.TreeViewColumn(
                "Desktop ID", Gtk.CellRendererText(), text=2))
            scroll = Gtk.ScrolledWindow()
            scroll.add(view)
            dialog.get_content_area().pack_start(search, False, False, 8)
            dialog.get_content_area().pack_start(scroll, True, True, 0)
            dialog.show_all()
            response = dialog.run()
            if response == Gtk.ResponseType.OK:
                model, selected = view.get_selection().get_selected()
                if selected is not None:
                    self.target_entry.set_text(model[selected][2])
                    if not self.label_entry.get_text().strip():
                        self.label_entry.set_text(model[selected][1])
            dialog.destroy()
            if response == Gtk.ResponseType.APPLY:
                self._choose_executable_file()
            return
        action = (Gtk.FileChooserAction.OPEN if item_type == "file"
                  else Gtk.FileChooserAction.SELECT_FOLDER)
        dialog = Gtk.FileChooserDialog(
            title="选择文件" if item_type == "file" else "选择文件夹",
            action=action)
        _configure_modal_child(dialog, self)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL,
                           "选择", Gtk.ResponseType.OK)
        if dialog.run() == Gtk.ResponseType.OK:
            target = dialog.get_filename()
            self.target_entry.set_text(target)
            if not self.label_entry.get_text().strip():
                self.label_entry.set_text(os.path.basename(target.rstrip(os.sep)))
        dialog.destroy()

    def _choose_executable_file(self):
        dialog = Gtk.FileChooserDialog(
            title="选择可执行文件",
            action=Gtk.FileChooserAction.OPEN)
        _configure_modal_child(dialog, self)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL,
                           "选择", Gtk.ResponseType.OK)
        current_directory = self.working_entry.get_text().strip()
        if os.path.isdir(current_directory):
            dialog.set_current_folder(current_directory)
        if dialog.run() == Gtk.ResponseType.OK:
            target = dialog.get_filename()
            self.target_entry.set_text(target)
            self.working_entry.set_text(os.path.dirname(target))
            if not self.label_entry.get_text().strip():
                self.label_entry.set_text(os.path.basename(target))
        dialog.destroy()

    def result_item(self):
        item_type = self.type_combo.get_active_id()
        target = self.target_entry.get_text()
        if item_type != "command": target = target.strip()
        candidate = create_default_panel()
        panel_slots(candidate)[self.index] = {
            "id": self.item.get("id", "slot-{0}".format(self.index + 1))
            if self.item else "slot-{0}".format(self.index + 1),
            "label": self.label_entry.get_text().strip() or
                     default_panel_label(item_type, target),
            "type": item_type,
            "target": target,
        }
        slot = panel_slots(candidate)[self.index]
        description = self.description_entry.get_text().strip()
        if description:
            slot["description"] = description
        if item_type == "application":
            arguments = self.arguments_entry.get_text().strip()
            working_directory = self.working_entry.get_text().strip()
            if arguments:
                slot["arguments"] = arguments
            if working_directory:
                slot["workingDirectory"] = working_directory
            if self.run_as_admin.get_active():
                slot["runAsAdministrator"] = True
            if self.activate_running.get_active():
                slot["activateIfRunning"] = True
        if item_type == "url" and self.browser_combo.get_active_id():
            slot["browser"] = self.browser_combo.get_active_id()
        if item_type == "command":
            if self.command_file_entry.get_text():
                slot["commandFile"] = self.command_file_entry.get_text()
            if self.working_entry.get_text():
                slot["workingDirectory"] = self.working_entry.get_text()
            slot["keepTerminalOpen"] = self.keep_terminal_open.get_active()
            panel_command_spec(slot, check_paths=False)
        normalized = panel_slots(normalize_panel(candidate)["config"])[self.index]
        if normalized is None:
            raise ValueError("目标无效，请检查动作类型和路径或网址")
        if item_type == "application":
            records = _application_records()
            is_desktop_application = any(
                record[1] == target for record in records)
            if not is_desktop_application:
                _resolve_executable_target(
                    target, normalized.get("workingDirectory"))
        return normalized


def edit_panel_slot(index, parent=None, initial_type=None, page_id=None):
    if index < 0 or index >= 16:
        raise ValueError("面板格子索引必须在 0 到 15 之间")
    if initial_type is not None and initial_type not in PANEL_ITEM_TYPES:
        raise ValueError("未知的面板动作类型：{0}".format(initial_type))
    store = PanelStore()
    panel = store.load()["config"]
    page_id = panel_page(panel, page_id)["id"]
    snapshot = capture_panel_item(panel, page_id, index)
    dialog = PanelItemDialog(
        parent, index, panel_slots(panel, page_id)[index], initial_type=initial_type)
    response = dialog.run()
    if response == Gtk.ResponseType.REJECT:
        try:
            store.update(lambda config: replace_panel_item(config, snapshot, None))
        finally:
            dialog.destroy()
        return 0
    while response == Gtk.ResponseType.OK:
        try:
            item = dialog.result_item()
            store.update(lambda config: replace_panel_item(config, snapshot, item))
            dialog.destroy()
            return 0
        except (OSError, ValueError) as error:
            message = Gtk.MessageDialog(
                transient_for=dialog, modal=True, message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.OK, text=str(error))
            message.run()
            message.destroy()
            response = dialog.run()
    dialog.destroy()
    return 0


def _activate_running_application(executable):
    # Best effort: without libwnck the caller falls back to a normal launch.
    pid = find_running_process_pid(executable)
    if pid is None:
        return False
    try:
        gi.require_version("Wnck", "3.0")
        from gi.repository import Wnck
    except (ValueError, ImportError):
        return False
    screen = Wnck.Screen.get_default()
    if screen is None:
        return False
    screen.force_update()
    for window in screen.get_windows():
        if window.get_pid() == pid:
            window.activate(Gtk.get_current_event_time())
            return True
    return False


def _resolve_executable_target(target, working_directory=None):
    """Resolve a panel application target without invoking a shell."""
    target = os.path.expanduser(str(target or "").strip())
    working_directory = (os.path.expanduser(working_directory)
                         if working_directory else None)
    if os.path.isabs(target):
        executable = os.path.normpath(target)
    elif "/" in target:
        if not working_directory:
            raise ValueError(
                "使用相对程序路径时必须填写工作目录：{0}".format(target))
        executable = os.path.normpath(os.path.join(working_directory, target))
    else:
        local_candidate = (os.path.join(working_directory, target)
                           if working_directory else None)
        executable = (local_candidate if local_candidate and
                      os.path.isfile(local_candidate) else shutil.which(target))
        if executable is None:
            raise ValueError("找不到软件或命令：{0}".format(target))
    if not os.path.isfile(executable):
        raise ValueError("程序文件不存在：{0}".format(executable))
    if not os.access(executable, os.X_OK):
        raise ValueError(
            "程序文件不可执行，请先运行 chmod +x：{0}".format(executable))
    return os.path.abspath(executable)


def launch_panel_item(item, application_records=None, uri_launcher=None):
    item_type = item["type"]
    target = item["target"]
    if item_type == "command":
        launch_panel_command(item)
        return
    if item_type == "application":
        records = (_application_records() if application_records is None
                   else application_records)
        app = next((record[2] for record in records
                    if record[1] == target), None)
        arguments = item.get("arguments", "").strip()
        working_directory = item.get("workingDirectory") or None
        run_as_admin = bool(item.get("runAsAdministrator"))
        direct_launch = (app is None or bool(arguments) or
                         bool(working_directory) or run_as_admin)
        executable = None
        if direct_launch or bool(item.get("activateIfRunning")):
            executable = (app.get_executable() if app is not None else
                          _resolve_executable_target(target, working_directory))
        if bool(item.get("activateIfRunning")) and _activate_running_application(
                executable):
            return
        if direct_launch:
            if app is not None:
                command = desktop_exec_argv(
                    app.get_commandline(), app.get_name() or "",
                    app.get_string("Icon") or "", app.get_filename() or "")
            else:
                command = [executable]
            command += shlex.split(arguments)
            if run_as_admin:
                pkexec = shutil.which("pkexec")
                if pkexec is None:
                    raise ValueError(
                        "系统未安装 pkexec，无法以管理员身份运行；请安装 pkexec 或 policykit-1。")
                command.insert(0, pkexec)
            launch_directory = working_directory
            if app is None and launch_directory is None:
                launch_directory = os.path.dirname(executable)
            subprocess.Popen(command, cwd=launch_directory, close_fds=True)
        else:
            # Desktop activation normally raises an existing application when
            # it supports the freedesktop activation protocol.
            app.launch([], None)
        return
    if item_type == "file" and not os.path.isfile(target):
        raise ValueError("文件不存在：{0}".format(target))
    if item_type == "folder" and not os.path.isdir(target):
        raise ValueError("文件夹不存在：{0}".format(target))
    if item_type == "folder":
        if uri_launcher is not None:
            uri_launcher(Gio.File.new_for_path(target).get_uri(), None)
        else:
            _launch_folder(target)
        return
    if item_type == "url" and item.get("browser"):
        browser = item["browser"]
        if os.path.isabs(browser):
            subprocess.Popen([browser, target], close_fds=True)
            return
        application = Gio.DesktopAppInfo.new(browser)
        if application is None:
            raise ValueError("找不到浏览器：{0}".format(browser))
        application.launch_uris([target], None)
        return
    launcher = uri_launcher or Gio.AppInfo.launch_default_for_uri
    launcher(
        target if item_type == "url" else Gio.File.new_for_path(target).get_uri(), None)


class QuickPanel(Gtk.Window):
    def __init__(self, on_closed=None, get_skin=None, get_scale=None,
                 get_default_expanded=None):
        Gtk.Window.__init__(self, type=Gtk.WindowType.POPUP)
        self.set_decorated(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_resizable(False)
        self.set_border_width(12)
        self.set_name("crossgestures-quick-panel")
        self._expanded = False
        self._focus_display = None
        self._return_focus = None
        self.connect("destroy", self._dispose_focus_display)
        self._theme_signature = None
        self._get_skin = get_skin or (lambda: "system")
        self._get_scale = get_scale or (lambda: 100)
        self._get_default_expanded = get_default_expanded or (lambda: False)
        self._layout_factor = 1.0
        self._base_tile_width = 104
        self._content_spacing = 6
        self._pending_layout = False
        self._css = Gtk.CssProvider()
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)
            self.set_app_paintable(True)
            self.connect("draw", self._clear_background)
        Gtk.StyleContext.add_provider_for_screen(
            screen, self._css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.connect("destroy", lambda *_args:
                     Gtk.StyleContext.remove_provider_for_screen(screen, self._css))
        self.store = PanelStore()
        self.config = None
        self.on_closed = on_closed
        self._closing = False
        self._editing = False
        self._dialog_active = False
        self._menu_action_invoked = False
        self._icon_cache = {}
        self._favicon_requested = set()
        self._shown_at = 0.0
        self._activated_once = False
        self._config_stamp = None
        self._config_changed = True
        self._grid = None
        self._watchdog_source = None
        self._layout_signature = None
        self._tile_width = 104
        self._tile_height = 92
        self._icon_size = 40
        self._empty_icon_size = 20
        self._grid_spacing = 8
        self._scroll_delta = 0.0
        self._instance_token = uuid.uuid4().hex
        self._dragging = False
        self._drag_context = None
        self._drag_source = None
        self._drag_token = None
        self._suppress_click = False
        self._clipboard = None
        self._selected_slot = None
        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.connect("scroll-event", self._scroll_pages)
        self.connect("key-press-event", self._key_press)
        self.connect("focus-in-event", self._focus_in)
        self.connect("focus-out-event", self._focus_out)

    def show_at(self, x, y, activate=True):
        if self._dragging:
            self._pending_layout = True
            return
        if not self.get_visible():
            expanded = bool(self._get_default_expanded())
            if self._expanded != expanded:
                self._expanded = expanded
                self._config_changed = True
                self._grid = None
        self._closing = False
        if activate:
            self._shown_at = time.monotonic()
            self._activated_once = False
        if self._watchdog_source is None:
            self._watchdog_source = GLib.timeout_add(500, self._watchdog_tick)
        self.config = self._load_config_if_changed()
        display = Gdk.Display.get_default()
        monitor = display.get_monitor_at_point(int(x), int(y))
        area = monitor.get_workarea()
        self._apply_monitor_layout(area)
        self._pending_layout = False
        self._apply_style()
        if self._grid is None or self._config_changed:
            self._rebuild_tiles()
        self.realize()
        # present()/mapping may queue a GDK focus request. Remember the owner
        # before either operation, rather than after sync has focused us.
        if activate:
            self._remember_keyboard_focus()
        self.show_all()
        # Font metrics vary by theme and language. Fit the actual requested
        # dimensions, rather than assuming that a 4-row panel fits at 200%.
        for _attempt in range(8):
            natural = self.get_preferred_size()[1]
            fit = min(1.0, area.width / max(1, natural.width),
                      area.height / max(1, natural.height))
            if fit >= 1.0:
                break
            self._apply_monitor_layout(area, self._layout_factor * fit * 0.98)
            self._apply_style()
            self._rebuild_tiles()
            self.show_all()
        natural = self.get_preferred_size()[1]
        width, height = natural.width, natural.height
        self.resize(width, height)
        left = max(area.x, min(int(x - width / 2), area.x + area.width - width))
        top = max(area.y, min(int(y - height / 2), area.y + area.height - height))
        self.move(left, top)
        if activate:
            self.present()
            self._focus_keyboard()

    def _remember_keyboard_focus(self):
        window = self.get_window()
        if not hasattr(window, "get_xid"):
            return
        from Xlib import display, error
        try:
            if self._focus_display is None:
                self._focus_display = display.Display()
            current = self._focus_display.get_input_focus().focus
            if (self._return_focus is None and
                    getattr(current, "id", current) != window.get_xid()):
                self._return_focus = current
        except (error.XError, error.DisplayConnectionError):
            pass

    def _focus_keyboard(self):
        # GTK cannot reliably focus an override-redirect popup through
        # present(). Give only this window focus, without a keyboard grab.
        window = self.get_window()
        if not hasattr(window, "get_xid"):
            return
        from Xlib import X, error
        self._remember_keyboard_focus()
        if self._focus_display is None:
            return
        try:
            window.get_display().sync()  # Map the GDK window before focusing it.
            target = self._focus_display.create_resource_object("window", window.get_xid())
            target.set_input_focus(X.RevertToParent, X.CurrentTime)
            self._focus_display.sync()
        except (error.XError, error.DisplayConnectionError):
            pass

    def _restore_keyboard_focus(self):
        if self._focus_display is None or self._return_focus is None:
            return
        from Xlib import X, error
        previous, self._return_focus = self._return_focus, None
        try:
            current = self._focus_display.get_input_focus().focus
            if (getattr(current, "id", current) == self.get_window().get_xid() and
                    hasattr(previous, "get_attributes") and
                    previous.get_attributes().map_state == X.IsViewable):
                previous.set_input_focus(X.RevertToParent, X.CurrentTime)
                self._focus_display.sync()
        except error.XError:
            pass

    def _dispose_focus_display(self, _widget):
        if self._focus_display is not None:
            self._focus_display.close()
            self._focus_display = None

    def _has_keyboard_focus(self):
        if self._focus_display is not None and self.get_window() is not None:
            from Xlib import error
            try:
                current = self._focus_display.get_input_focus().focus
                return getattr(current, "id", current) == self.get_window().get_xid()
            except error.XError:
                return False
        return self.is_active()

    @staticmethod
    def _clear_background(_widget, context):
        context.set_operator(cairo.OPERATOR_SOURCE)
        context.set_source_rgba(0, 0, 0, 0)
        context.paint()
        context.set_operator(cairo.OPERATOR_OVER)
        return False

    def refresh_appearance(self):
        # Restyle in place: do not hide, rebuild tiles, or take keyboard focus.
        self._apply_style()
        self.queue_draw()

    def refresh_layout(self):
        if not self.get_visible():
            return
        if self.editing:
            self._pending_layout = True
            return
        x, y = self.get_position()
        width, height = self.get_size()
        self.show_at(x + width / 2, y + height / 2, activate=False)

    def _apply_style(self):
        settings = Gtk.Settings.get_default()
        dark = (settings.get_property("gtk-application-prefer-dark-theme") or
                "dark" in (settings.get_property("gtk-theme-name") or "").lower())
        identity = self._get_skin()
        signature = (identity, bool(dark), self._tile_width, self._layout_factor)
        if signature == self._theme_signature:
            return
        skin = resolve_skin(identity, bool(dark))
        factor = self._layout_factor
        scaled = lambda value: max(1, round(value * factor, 2))
        font = scaled(max(11, round(13 * self._base_tile_width / 84)))
        label_font = scaled(max(10, round(11 * self._base_tile_width / 84)))
        css = """
        #crossgestures-quick-panel { background: transparent; }
        #crossgestures-quick-panel .panel-card {
          background: @background@; color: @text@; border: @edge@px solid @line@;
          border-radius: @radius@px; padding: @cardPadding@px;
          box-shadow: 0 @shadowOffset@px @shadowRadius@px rgba(0,0,0,0.14); font-size: @font@px;
        }
        #crossgestures-quick-panel button {
          background: transparent; background-image: none; color: @text@;
          border: @edge@px solid transparent; border-radius: @tileRadius@px;
          box-shadow: none; text-shadow: none; padding: @tilePadding@px;
          min-width: 0; min-height: 0; transition: background 120ms ease;
        }
        #crossgestures-quick-panel .panel-tile { background: @tile@; border-color: @tileLine@; }
        #crossgestures-quick-panel .panel-item-label {
          font-size: @labelFont@px; min-height: @labelHeight@px;
        }
        #crossgestures-quick-panel .panel-empty {
          color: @muted@; background: @empty@; border-color: @emptyLine@; border-style: @emptyStyle@;
        }
        #crossgestures-quick-panel button:hover,
        #crossgestures-quick-panel button:active { background: @hover@; border-color: @hoverLine@; }
        #crossgestures-quick-panel .panel-tile:hover { box-shadow: @underline@; }
        #crossgestures-quick-panel button:focus { border-color: @accent@; }
        #crossgestures-quick-panel .panel-selected { border-color: @accent@; }
        #crossgestures-quick-panel .panel-header {
          color: @headerText@; background: @header@; border-radius: @headerRadius@px;
          padding: 0 @headerSide@px @headerBottom@px;
        }
        #crossgestures-quick-panel .panel-footer {
          color: @muted@; font-size: @footerFont@px; border-top: @edge@px solid @line@;
          padding: @footerTop@px @headerSide@px 0; margin-top: @footerMargin@px;
        }
        #crossgestures-quick-panel .panel-expand {
          padding: @tilePadding@px @expandSide@px; color: @headerText@;
        }
        #crossgestures-quick-panel .panel-navigation { margin-top: @footerMargin@px; }
        #crossgestures-quick-panel .panel-page-button {
          padding: 0; border-radius: @headerRadius@px; border-color: @line@; background: @empty@;
        }
        #crossgestures-quick-panel .panel-page-button:hover { background: @hover@; }
        #crossgestures-quick-panel .panel-page-button:focus { border-color: @accent@; }
        #crossgestures-quick-panel .panel-page-button.current-page {
          background: @text@; color: @background@; border-color: @text@;
        }
        #crossgestures-quick-panel .panel-page-add { background: @hover@; }
        #crossgestures-quick-panel .panel-page-delete { background: transparent; border-color: transparent; }
        #crossgestures-quick-panel button:disabled { color: @muted@; opacity: 0.5; }
        #crossgestures-item-menu {
          background: #303741; background-image: none; color: #f2f5fa;
          border: @edge@px solid #454f5d; border-radius: @menuRadius@px;
          padding: @menuPadding@px; font-size: @menuFont@px;
          box-shadow: 0 @shadowOffset@px @shadowRadius@px rgba(0,0,0,0.20);
        }
        #crossgestures-item-menu menuitem {
          background: transparent; background-image: none; color: #f2f5fa;
          border: 0; border-radius: @menuItemRadius@px;
          padding: @menuVertical@px @menuHorizontal@px;
          min-width: 0; min-height: @menuContentHeight@px;
          box-shadow: none; text-shadow: none; -gtk-icon-shadow: none;
        }
        #crossgestures-item-menu menuitem:hover,
        #crossgestures-item-menu menuitem:selected { background: #444f5e; }
        #crossgestures-item-menu menuitem.panel-menu-delete { color: #ffc0ba; }
        #crossgestures-item-menu menuitem label,
        #crossgestures-item-menu menuitem image { color: inherit; }
        #crossgestures-item-menu separator {
          min-width: 0; min-height: @edge@px; padding: 0;
          margin: @menuSeparatorVertical@px @menuSeparatorHorizontal@px;
          border: 0; background: #454f5d;
        }
        """
        values = dict(skin, font=font, labelFont=label_font, labelHeight=label_font * 3,
                      edge=scaled(1), radius=scaled(skin["radius"]),
                      tileRadius=scaled(skin["tileRadius"]),
                      cardPadding=scaled(12), tilePadding=scaled(5),
                      shadowOffset=scaled(3), shadowRadius=scaled(9),
                      headerRadius=scaled(9), headerSide=scaled(3), headerBottom=scaled(6),
                      footerFont=scaled(11), footerTop=scaled(9), footerMargin=scaled(8),
                      expandSide=scaled(8),
                      menuRadius=scaled(12), menuPadding=scaled(6),
                      menuFont=scaled(13), menuItemRadius=scaled(7),
                      menuVertical=scaled(4), menuHorizontal=scaled(9),
                      menuContentHeight=scaled(24),
                      menuSeparatorVertical=scaled(5), menuSeparatorHorizontal=scaled(8),
                      emptyLine=skin["line"] if "id" in skin else skin["background"],
                      emptyStyle="dashed" if skin.get("emptyDashed") else "solid",
                      underline=("inset 0 -{0}px ".format(scaled(2)) + skin["accent"]
                                 if skin.get("underline") else "none"))
        for key, value in values.items():
            css = css.replace("@" + key + "@", str(value))
        self._css.load_from_data(css.encode("utf-8"))
        self._theme_signature = signature

    def _toggle_expanded(self, _button):
        if self._dragging:
            return
        self._expanded = not self._expanded
        x, y = self.get_position()
        width, height = self.get_size()
        self._rebuild_tiles()
        self.show_at(x + width / 2, y + height / 2)

    def _refresh_saved_panel(self, config):
        if self._dragging:
            self._pending_layout = True
            return
        if self.config and config.get("activePageId") != self.config.get("activePageId"):
            self._selected_slot = None
        self.config = config
        self._config_stamp = None
        self._grid = None
        if self.get_visible():
            x, y = self.get_position()
            width, height = self.get_size()
            self.show_at(x + width / 2, y + height / 2, activate=False)

    def _change_page(self, delta):
        if self.editing or self.config is None:
            return
        page_id = panel_page(self.config)["id"]
        def change(config):
            current = panel_page(config, page_id)
            index = config["pages"].index(current)
            target = index + delta
            if not 0 <= target < len(config["pages"]):
                return False
            select_panel_page(config, config["pages"][target]["id"])
        try:
            self._refresh_saved_panel(self.store.update(change))
        except (OSError, ValueError) as error:
            self._error(str(error), self)

    def _select_page(self, page_id):
        if self.editing or self.config is None:
            return
        def select(config):
            page = panel_page(config, page_id)
            if config["activePageId"] == page["id"]:
                return False
            select_panel_page(config, page_id)
        try:
            self._refresh_saved_panel(self.store.update(select))
        except (OSError, ValueError) as error:
            self._error(str(error), self)

    def _scroll_pages(self, _widget, event):
        if self.editing:
            return False
        direction = event.direction
        if direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.LEFT):
            self._change_page(-1)
        elif direction in (Gdk.ScrollDirection.DOWN, Gdk.ScrollDirection.RIGHT):
            self._change_page(1)
        elif direction == Gdk.ScrollDirection.SMOOTH:
            valid, dx, dy = event.get_scroll_deltas()
            if valid:
                movement = dy if abs(dy) >= abs(dx) else dx
                if self._scroll_delta * movement < 0:
                    self._scroll_delta = 0.0
                self._scroll_delta += movement
                if abs(self._scroll_delta) >= 1.0:
                    self._change_page(1 if self._scroll_delta > 0 else -1)
                    self._scroll_delta = 0.0
        return True

    def _add_page(self, _button=None):
        if self.editing:
            return
        try:
            self._refresh_saved_panel(self.store.update(add_panel_page))
        except (OSError, ValueError) as error:
            self._error(str(error), self)

    def _delete_page(self, _button=None):
        if self.editing or len(self.config["pages"]) <= 1:
            return
        page_id = panel_page(self.config)["id"]
        self._editing = True
        self._begin_dialog_stack()
        dialog = Gtk.MessageDialog(
            message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
            text="删除当前页及其中的所有快捷项？")
        _configure_modal_child(dialog, self)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL,
                           "删除", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                self._refresh_saved_panel(self.store.update(
                    lambda config: remove_panel_page(config, page_id)))
        except (OSError, ValueError) as error:
            self._error(str(error), self)
        finally:
            dialog.destroy()
            self._editing = False
            self._end_dialog_stack()

    def _apply_monitor_layout(self, area, factor=None):
        # GTK coordinates are logical pixels, so work from the monitor's
        # logical short edge. Small screens shrink the 4x4 grid while large
        # unscaled screens gain a moderate enlargement; desktop scaling is
        # already accounted for by GDK.
        base = panel_layout_for_area(area.width, area.height)
        if factor is None:
            percent = self._get_scale()
            if isinstance(percent, bool) or not isinstance(percent, (int, float)):
                percent = 100
            factor = max(50, min(200, percent)) / 100.0
        layout = tuple(max(1, int(round(value * factor))) for value in base)
        signature = layout + (factor,)
        if signature == self._layout_signature:
            return
        self._layout_signature = signature
        self._layout_factor = factor
        self._base_tile_width = base[0]
        self._content_spacing = max(1, round(max(4, round(base[3] * 0.75)) * factor))
        self._empty_icon_size = max(1, round(max(16, base[2] // 2) * factor))
        (self._tile_width, self._tile_height, self._icon_size,
         self._grid_spacing, border) = layout
        self.set_border_width(border)
        if self._grid is not None:
            self._config_changed = True

    def _rebuild_tiles(self):
        if self._dragging:
            self._pending_layout = True
            return
        # Construct the replacement completely before touching the visible
        # grid. A bad icon or malformed item must never collapse the panel to
        # an empty black POPUP.
        grid = Gtk.Grid(row_spacing=self._grid_spacing,
                        column_spacing=self._grid_spacing)
        grid.set_column_homogeneous(True)
        grid.set_row_homogeneous(True)
        slots = panel_slots(self.config)
        rows = visible_panel_rows(slots, self._expanded)
        for index, item in enumerate(slots[:rows * 4]):
            button = self._tile(index, item)
            grid.attach(button, index % 4, index // 4, 1, 1)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("panel-card")
        header = Gtk.Box()
        header.get_style_context().add_class("panel-header")
        header.pack_start(Gtk.Label(label="快捷启动", xalign=0), True, True, 0)
        expand = Gtk.Button(label="完成" if self._expanded else "展开")
        expand.get_style_context().add_class("panel-expand")
        expand.set_tooltip_text("收起末尾空行" if self._expanded else "显示全部 16 个位置")
        expand.connect("clicked", self._toggle_expanded)
        header.pack_end(expand, False, False, 0)
        card.pack_start(header, False, False, 0)
        card.pack_start(grid, False, False, 0)
        pages = self.config["pages"]
        current_index = pages.index(panel_page(self.config))
        factor = self._layout_factor * self._base_tile_width / 84
        navigation = Gtk.Box(spacing=max(1, round(3 * factor)))
        navigation.get_style_context().add_class("panel-navigation")
        def page_button(content, label, numbered=False):
            button = Gtk.Button(label=content) if numbered else Gtk.Button()
            if not numbered:
                image = Gtk.Image.new_from_icon_name(content, Gtk.IconSize.BUTTON)
                image.set_pixel_size(max(1, round(24 * factor)))
                button.add(image)
            button.get_style_context().add_class("panel-page-button")
            button.set_size_request(max(1, round((32 if numbered else 38) * factor)),
                                    max(1, round(38 * factor)))
            button.set_tooltip_text(label)
            button.get_accessible().set_name(label)
            return button
        previous = page_button("go-previous-symbolic", "上一页")
        previous.set_sensitive(current_index > 0)
        previous.connect("clicked", lambda _button: self._change_page(-1))
        following = page_button("go-next-symbolic", "下一页")
        following.set_sensitive(current_index + 1 < len(pages))
        following.connect("clicked", lambda _button: self._change_page(1))
        add_page = page_button("list-add-symbolic", "新增空白页")
        add_page.get_style_context().add_class("panel-page-add")
        add_page.connect("clicked", self._add_page)
        delete_page = page_button("user-trash-symbolic", "删除当前页")
        delete_page.get_style_context().add_class("panel-page-delete")
        delete_page.set_sensitive(len(pages) > 1)
        delete_page.connect("clicked", self._delete_page)
        navigation.pack_start(previous, False, False, 0)
        self._page_numbers = []
        for number in panel_page_numbers(current_index + 1, len(pages)):
            if number is None:
                navigation.pack_start(Gtk.Label(label="…"), False, False, 0)
                continue
            page = pages[number - 1]
            current = number == current_index + 1
            button = page_button(str(number), "第 {0} 页，共 {1} 页：{2}{3}".format(
                number, len(pages), page["name"], "，当前页" if current else ""), True)
            if current:
                button.get_style_context().add_class("current-page")
            button.connect("clicked", lambda _button, page_id=page["id"]: self._select_page(page_id))
            self._page_numbers.append(button)
            navigation.pack_start(button, False, False, 0)
        navigation.pack_start(following, False, False, 0)
        navigation.pack_end(delete_page, False, False, 0)
        navigation.pack_end(add_page, False, False, 0)
        card.pack_start(navigation, False, False, 0)
        self._page_previous, self._page_next = previous, following
        self._page_add, self._page_delete = add_page, delete_page
        footer = Gtk.Box()
        footer.get_style_context().add_class("panel-footer")
        count = sum(item is not None for item in slots)
        footer.pack_start(Gtk.Label(label="{0} 个快捷项".format(count)), False, False, 0)
        footer.pack_end(Gtk.Label(label="Esc 关闭"), False, False, 0)
        card.pack_start(footer, False, False, 0)
        child = self.get_child()
        if child:
            self.remove(child)
        self.add(card)
        self._grid = grid
        self._config_changed = False
        self._update_slot_feedback()

    def _load_config_if_changed(self):
        # 面板文件未变化时直接复用，避免每次弹出的重复读取与解析。
        stamp = (os.path.getmtime(self.store.path)
                 if os.path.exists(self.store.path) else None)
        if self.config is not None and stamp == self._config_stamp:
            self._config_changed = False
            return self.config
        self.config = self.store.load()["config"]
        self._config_stamp = (os.path.getmtime(self.store.path)
                               if os.path.exists(self.store.path) else stamp)
        self._config_changed = True
        return self.config

    def _focus_in(self, _widget, _event):
        # 只有确实获得过输入焦点的面板才允许看门狗自动关闭：焦点被系统
        # 拒绝时面板仍可中键关闭，不该"弹出来又自己消失"。
        self._activated_once = True
        return False

    def _watchdog_tick(self):
        if not self.get_visible():
            self._watchdog_source = None
            return GLib.SOURCE_REMOVE
        if (not self.editing and self._shown_at and
                time.monotonic() - self._shown_at > 3.0 and
                self._activated_once and not self._has_keyboard_focus()):
            # 失焦看门狗：截图工具等全屏覆盖层可能吞掉 focus-out 事件，
            # 非编辑状态失焦超过宽限期仍未收回时强制关闭。
            self._watchdog_source = None
            self.close_panel()
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _request_favicon(self, item):
        key = item["target"]
        if key in self._favicon_requested:
            return
        self._favicon_requested.add(key)

        def ready():
            # 拿到新图标才重绘；菜单或编辑对话框打开时跳过（下次打开
            # 面板自然生效），避免重绘打断进行中的格子交互。
            if self.get_visible() and not self.editing:
                self._icon_cache.pop(
                    ("url", item["target"], self._icon_size), None)
                self._config_changed = True
                self._rebuild_tiles()
                self.show_all()

        _ensure_favicon(item, ready)

    def _select_slot(self, button, _event, page_id, index):
        self._selected_slot = (page_id, index)
        self._update_slot_feedback()
        return False

    def _tile_key_press(self, _button, event):
        if not self._dragging and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self._suppress_click = False
        return False

    def _update_slot_feedback(self):
        if self._grid is None:
            return
        clipboard = self._clipboard
        for button in self._grid.get_children():
            location = getattr(button, "_panel_location", None)
            context = button.get_style_context()
            if location == self._selected_slot:
                context.add_class("panel-selected")
            else:
                context.remove_class("panel-selected")
            source = clipboard["source"] if clipboard and clipboard["mode"] == "cut" else None
            dimmed = (source is not None and location == (source["pageId"], source["index"])
                      and getattr(button, "_panel_snapshot", {}).get("item") == source["item"])
            button.set_opacity(0.45 if dimmed else 1.0)

    def _copy_slot(self, index, page_id=None, cut=False):
        if self._dragging:
            return
        page_id = page_id or panel_page(self.config)["id"]
        try:
            source = capture_panel_item(self.config, page_id, index)
            if source["item"] is None:
                return
            self._clipboard = {"source": source, "mode": "cut" if cut else "copy"}
            self._selected_slot = (page_id, index)
            self._update_slot_feedback()
        except ValueError as error:
            self._error(str(error), self)

    def _paste_slot(self, index, page_id=None):
        if self._dragging or self._clipboard is None:
            return False
        page_id = page_id or panel_page(self.config)["id"]
        clipboard = copy.deepcopy(self._clipboard)
        source = clipboard["source"]
        if clipboard["mode"] == "cut" and (page_id, index) == (source["pageId"], source["index"]):
            return False
        self._editing = True
        try:
            target = capture_panel_item(self.config, page_id, index)
            replace = target["item"] is not None
            if replace:
                self._begin_dialog_stack()
                dialog = Gtk.MessageDialog(
                    message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.NONE,
                    text="替换这个格子的快捷项？")
                _configure_modal_child(dialog, self)
                dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "替换", Gtk.ResponseType.OK)
                dialog.set_default_response(Gtk.ResponseType.CANCEL)
                try:
                    if dialog.run() != Gtk.ResponseType.OK:
                        return False
                finally:
                    dialog.destroy()
            changed = [False]
            def paste(config):
                changed[0] = transfer_panel_item(config, source, page_id, index,
                    mode=clipboard["mode"], expected_target=target, replace=replace)
                return changed[0]
            config = self.store.update(paste)
            if changed[0] and clipboard["mode"] == "cut" and self._clipboard == clipboard:
                self._clipboard = None
            self._selected_slot = (page_id, index)
            self._refresh_saved_panel(config)
            return changed[0]
        except (OSError, ValueError) as error:
            self._error(str(error), self)
            return False
        finally:
            self._editing = False
            if self._dialog_active:
                self._end_dialog_stack()

    def _drag_begin(self, button, context):
        self._drag_source = copy.deepcopy(button._panel_snapshot)
        self._drag_token = uuid.uuid4().hex
        self._drag_context = context
        self._dragging = True
        self._suppress_click = True

    def _drag_data_get(self, _button, _context, selection, _info, _time):
        payload = json.dumps({"instance": self._instance_token, "drag": self._drag_token})
        selection.set(selection.get_target(), 8, payload.encode("utf-8"))

    def _tile_drag_motion(self, button, context, _x, _y, event_time):
        target = button.drag_dest_find_target(context, None)
        target_name = target.name() if target else None
        action = Gdk.DragAction(0)
        if target_name == "application/x-crossgestures-panel-item" and self._dragging:
            action = Gdk.DragAction.MOVE
        elif target_name == "text/uri-list":
            action = Gdk.DragAction.COPY
        action &= context.get_actions()
        Gdk.drag_status(context, action, event_time)
        if action:
            button.drag_highlight()
        else:
            button.drag_unhighlight()
        return bool(action)

    def _drag_end(self, _button, _context):
        self._dragging = False
        self._drag_context = None
        self._drag_source = None
        self._drag_token = None
        self._shown_at = time.monotonic()
        # Replacing the source widget inside GTK's DND callback can leave its
        # release handler alive. Rebuild only after the DND stack unwinds.
        def refresh():
            if not self.get_visible() or self._dragging:
                return GLib.SOURCE_REMOVE
            try:
                self._refresh_saved_panel(self.store.load()["config"])
            except (OSError, ValueError) as error:
                self._error(str(error), self)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(refresh)

    def _apply_internal_drop(self, payload, target):
        if not self._dragging or self._drag_source is None:
            return False
        try:
            message = json.loads(bytes(payload).decode("utf-8"))
            if not isinstance(message, dict) or message != {
                    "instance": self._instance_token, "drag": self._drag_token}:
                return False
            source = copy.deepcopy(self._drag_source)
            config = self.store.update(lambda latest: transfer_panel_item(
                latest, source, target["pageId"], target["index"],
                mode="move", expected_target=target))
            self._selected_slot = (target["pageId"], target["index"])
            self._refresh_saved_panel(config)
            return True
        except (OSError, ValueError, TypeError) as error:
            self._error(str(error), self)
            return False

    def _tile(self, index, item):
        button = Gtk.Button()
        button.get_style_context().add_class("panel-tile")
        button.set_size_request(self._tile_width, self._tile_height)
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=self._content_spacing)
        if item:
            box.pack_start(
                _icon_widget(item, size=self._icon_size,
                             icon_cache=self._icon_cache,
                             on_missing_favicon=(
                                 self._request_favicon
                                 if item["type"] == "url" else None)),
                True, True, 0)
            label = Gtk.Label(label=item["label"])
            label.get_style_context().add_class("panel-item-label")
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_lines(2)
            label.set_justify(Gtk.Justification.CENTER)
            # Keep the tile in charge of width even for unbroken filenames.
            # Pango uses at most two lines, then ellipsizes; the tooltip keeps
            # the original full name available without stretching the grid.
            label.set_max_width_chars(1)
            label.set_hexpand(True)
            box.pack_start(label, False, False, 0)
            details = (item.get("description") or
                       TYPE_LABELS[item["type"]] + "：" + item["target"])
            button.set_tooltip_text(item["label"] + "\n" + details)
        else:
            button.get_style_context().add_class("panel-empty")
            image = Gtk.Image.new_from_icon_name("list-add-symbolic", Gtk.IconSize.MENU)
            image.set_pixel_size(self._empty_icon_size)
            image.set_opacity(0.65)
            box.pack_start(image, True, True, 0)
            box.pack_start(Gtk.Label(label="添加"), False, False, 0)
            button.set_tooltip_text("点击新建，或把文件拖进来")
        button.add(box)
        button.drag_dest_set(
            Gtk.DestDefaults.DROP, [_PANEL_ITEM_TARGET, _URI_LIST_TARGET],
            Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        page_id = panel_page(self.config)["id"]
        button._panel_location = (page_id, index)
        button._panel_snapshot = capture_panel_item(self.config, page_id, index)
        button.connect("drag-data-received", self._tile_drop_received, index, page_id)
        button.connect("drag-motion", self._tile_drag_motion)
        button.connect("drag-leave", lambda widget, _context, _time: widget.drag_unhighlight())
        button.connect("button-press-event", self._tile_press, index, item, page_id)
        button.connect("focus-in-event", self._select_slot, page_id, index)
        button.connect("key-press-event", self._tile_key_press)
        if item:
            button.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [_PANEL_ITEM_TARGET], Gdk.DragAction.MOVE)
            button.connect("drag-begin", self._drag_begin)
            button.connect("drag-data-get", self._drag_data_get)
            button.connect("drag-end", self._drag_end)
            button.connect("clicked", self._execute, item)
        return button

    def _tile_drop_received(self, _button, context, _x, _y, selection_data,
                            _info, time, index, page_id=None):
        _button.drag_unhighlight()
        success = (self._apply_internal_drop(selection_data.get_data(), _button._panel_snapshot)
                   if _info == 1 else self._apply_drop(index, selection_data.get_uris(), page_id=page_id))
        if context is not None:
            context.finish(bool(success), False, time)

    def _apply_drop(self, index, uris, desktop_lookup=None, page_id=None):
        # Mirrors the Windows panel: the drop slot must be free, additional
        # URIs fill the following free slots, and nothing is overwritten.
        if self.config is None or not uris:
            return False
        page_id = page_id or panel_page(self.config)["id"]
        if desktop_lookup is None:
            def desktop_lookup(desktop_id):
                return Gio.DesktopAppInfo.new(desktop_id) is not None
        items, warnings = [], []
        for uri in uris:
            item = panel_item_from_drop_uri(uri, desktop_lookup=desktop_lookup)
            if item is None:
                warnings.append("无法识别拖入的目标：{0}".format(uri))
                continue
            items.append(item)
        added = [0]
        def drop(config):
            slots = panel_slots(config, page_id)
            if slots[index] is not None:
                raise ValueError("第 {0} 个格子已配置：请先右键删除，或拖到空格子。".format(index + 1))
            slot = index
            for item in items:
                while slot < PANEL_SLOT_COUNT and slots[slot] is not None:
                    slot += 1
                if slot >= PANEL_SLOT_COUNT:
                    warnings.append("没有更多空格子可以放置拖入的目标。")
                    break
                slots[slot] = item
                slot += 1
                added[0] += 1
            return bool(added[0])
        try:
            config = self.store.update(drop)
            if added[0]:
                self._refresh_saved_panel(config)
            for warning in warnings:
                self._error(warning, self)
            return bool(added[0])
        except (OSError, ValueError) as error:
            self._error(str(error), self)
            return False

    @property
    def editing(self):
        # 供 X11 后端查询：编辑对话框/右键菜单打开期间手势全局可用。
        return self._editing or self._dialog_active or getattr(self, "_dragging", False)

    def _tile_press(self, button, event, index, item, page_id=None):
        if self._dragging:
            return True
        if event.button == 1:
            self._suppress_click = False
        page_id = page_id or panel_page(self.config)["id"]
        self._selected_slot = (page_id, index)
        self._update_slot_feedback()
        if event.button != 3 and not (event.button == 1 and item is None):
            return False
        self._editing = True
        self._menu_action_invoked = False
        menu = self._build_item_menu(index, item, page_id)
        menu.show_all()
        menu.connect("deactivate", self._menu_deactivated)
        menu.popup_at_pointer(event)
        return True

    def _build_item_menu(self, index, item, page_id):
        snapshot = capture_panel_item(self.config, page_id, index)
        menu = Gtk.Menu()
        menu.set_name("crossgestures-item-menu")
        menu.set_reserve_toggle_size(False)
        menu.set_size_request(max(1, round(198 * self._layout_factor)), -1)

        def append_action(label, icon_name, callback, *arguments):
            entry = Gtk.MenuItem()
            entry.get_accessible().set_name(label)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,
                          spacing=max(1, round(10 * self._layout_factor)))
            image = Gtk.Image.new_from_icon_name(_MENU_ICON_NAMES[icon_name], Gtk.IconSize.MENU)
            image.set_pixel_size(max(1, round(18 * self._layout_factor)))
            row.pack_start(image, False, False, 0)
            row.pack_start(Gtk.Label(label=label, xalign=0), True, True, 0)
            entry.add(row)
            if icon_name == "delete":
                entry.get_style_context().add_class("panel-menu-delete")
            entry.connect("activate", lambda _entry:
                          self._run_menu_action(callback, *arguments))
            menu.append(entry)

        if item:
            append_action("编辑", "edit", self._edit, index, None, page_id)
            menu.append(Gtk.SeparatorMenuItem())
            append_action("复制", "copy", self._copy_slot, index, page_id, False)
            append_action("剪切", "cut", self._copy_slot, index, page_id, True)
        else:
            for item_type in PANEL_ITEM_TYPES:
                append_action(TYPE_LABELS[item_type], item_type,
                              self._edit, index, item_type, page_id)
        if self._clipboard is not None:
            if not item:
                menu.append(Gtk.SeparatorMenuItem())
            append_action("粘贴", "paste", self._paste_slot, index, page_id)
        if item:
            menu.append(Gtk.SeparatorMenuItem())
            append_action("删除", "delete", self._delete, index, page_id, snapshot)
        return menu

    def _run_menu_action(self, callback, *arguments):
        self._menu_action_invoked = True
        callback(*arguments)

    def _menu_deactivated(self, _menu):
        self._editing = False

        def settle_menu_close():
            action_invoked = self._menu_action_invoked
            self._menu_action_invoked = False
            if not self.editing and not action_invoked:
                self.close_panel()
            return GLib.SOURCE_REMOVE

        # A managed toplevel can remain the WM's active window after a menu
        # consumes an outside click. Give an item activation one event-cycle
        # to mark itself, then close unconditionally only when no action ran.
        GLib.timeout_add(50, settle_menu_close)

    def _begin_dialog_stack(self):
        # Keep the low-latency override-redirect panel used by drag/drop and
        # input replay, but move it below the modal chain while editors are
        # open. This preserves panel input semantics without the three-window
        # pile-up seen with Xfwm.
        self._dialog_active = True
        self.set_keep_above(False)
        self.realize()
        window = self.get_window()
        if window is not None:
            window.lower()

    def _end_dialog_stack(self):
        self._dialog_active = False
        self.set_keep_above(True)
        if self.get_visible():
            if self._pending_layout:
                self.refresh_layout()
            self.present()
            self._focus_keyboard()

    def _edit(self, index, initial_type=None, page_id=None):
        page_id = page_id or panel_page(self.config)["id"]
        try:
            snapshot = capture_panel_item(self.store.load()["config"], page_id, index)
            item = snapshot["item"]
        except (OSError, ValueError) as error:
            self._editing = False
            self._error(str(error), self)
            return
        self._editing = True
        self._begin_dialog_stack()
        try:
            dialog = PanelItemDialog(
                self, index, item,
                initial_type=initial_type)
            response = dialog.run()
            if response == Gtk.ResponseType.REJECT:
                dialog.destroy()
                self._delete(index, page_id, snapshot)
                return
            while response == Gtk.ResponseType.OK:
                try:
                    item = dialog.result_item()
                    config = self.store.update(lambda latest: replace_panel_item(latest, snapshot, item))
                    dialog.destroy()
                    self._refresh_saved_panel(config)
                    return
                except (OSError, ValueError) as error:
                    message = Gtk.MessageDialog(
                        message_type=Gtk.MessageType.ERROR,
                        buttons=Gtk.ButtonsType.OK, text=str(error))
                    _configure_modal_child(message, dialog)
                    message.run()
                    message.destroy()
                    response = dialog.run()
            dialog.destroy()
        finally:
            self._editing = False
            self._end_dialog_stack()

    def _delete(self, index, page_id=None, snapshot=None):
        page_id = page_id or panel_page(self.config)["id"]
        try:
            snapshot = snapshot or capture_panel_item(self.config, page_id, index)
            config = self.store.update(lambda latest: replace_panel_item(latest, snapshot, None))
            self._refresh_saved_panel(config)
        except (OSError, ValueError) as error:
            self._error(str(error), self)

    def _execute(self, _button, item):
        if self._dragging or self._suppress_click:
            return
        self.close_panel()
        try:
            launch_panel_item(item)
        except (ValueError, GLib.Error) as error:
            self._error(str(error))

    @staticmethod
    def _error(text, parent=None):
        dialog = Gtk.MessageDialog(
            transient_for=parent, modal=False, message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE, text=text)
        dialog.connect("response", lambda widget, _response: widget.destroy())
        dialog.show_all()

    def _key_press(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            if self._dragging:
                if self._drag_context is not None:
                    Gtk.drag_cancel(self._drag_context)
                return True
            self.close_panel()
            return True
        if (not self.editing and event.state & Gdk.ModifierType.CONTROL_MASK
                and self._selected_slot is not None):
            page_id, index = self._selected_slot
            if page_id != panel_page(self.config)["id"]:
                return False
            key = Gdk.keyval_to_lower(event.keyval)
            if key in (Gdk.KEY_c, Gdk.KEY_x):
                self._copy_slot(index, page_id, cut=key == Gdk.KEY_x)
                return True
            if key == Gdk.KEY_v:
                self._paste_slot(index, page_id)
                return True
        return False

    def _focus_out(self, _widget, _event):
        if self.editing:
            return False
        GLib.idle_add(self._close_if_unfocused)
        return False

    def _close_if_unfocused(self):
        # Gesture cancellation temporarily grabs the keyboard. Its FocusOut
        # notification does not change X input focus and must not hide the panel.
        if not self.editing and not self._has_keyboard_focus():
            self.close_panel()
        return GLib.SOURCE_REMOVE

    def close_panel(self):
        if self._dragging or self._closing or not self.get_visible():
            return GLib.SOURCE_REMOVE
        self._closing = True
        self._restore_keyboard_focus()
        self.hide()
        if self.on_closed:
            self.on_closed()
        return GLib.SOURCE_REMOVE
