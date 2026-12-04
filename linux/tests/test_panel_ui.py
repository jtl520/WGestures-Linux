from __future__ import unicode_literals

import os
import copy
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

LINUX_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, LINUX_ROOT)

try:
    import gi  # noqa: F401
    from gi.repository import Gio
    from wgestures import panel_ui
    from wgestures.panel import (PanelStore, create_default_panel, panel_page, panel_slots,
                                 add_panel_page, remove_panel_page, select_panel_page)
    from wgestures.panel_ui import (FALLBACK_ICON_NAMES, PanelItemDialog,
                                    QuickPanel, _configure_modal_child,
                                    _cached_gicon, _icon_widget,
                                    _application_records,
                                    _favicon_candidate_urls, fetch_favicon,
                                    _file_manager_commands, _launch_folder,
                                    _resolve_executable_target,
                                    launch_panel_item,
                                    panel_layout_for_area)
    HAS_GTK = True
except (ImportError, ValueError):
    HAS_GTK = False


@unittest.skipUnless(HAS_GTK, "PyGObject/GTK3 is not available")
class PanelLaunchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="wgestures-panel-launch-")
        panel_ui._APPLICATION_RECORDS_CACHE.update(records=None, expires=0.0)
        # 屏蔽真实网络下载：URL 图标测试只验证缓存命中与缺失回调。
        favicon_patcher = mock.patch.object(panel_ui, "_ensure_favicon")
        favicon_patcher.start()
        self.addCleanup(favicon_patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.directory)
        panel_ui._APPLICATION_RECORDS_CACHE.update(records=None, expires=0.0)

    def test_dispatches_application_file_folder_and_url(self):
        class FakeApplication(object):
            def __init__(self):
                self.calls = []

            def launch(self, files, context):
                self.calls.append((files, context))

        application = FakeApplication()
        launch_panel_item(
            {"type": "application", "target": "test.desktop"},
            application_records=[("Test", "test.desktop", application)])
        self.assertEqual(application.calls, [([], None)])

        file_path = os.path.join(self.directory, "document.txt")
        with open(file_path, "w") as stream:
            stream.write("test")
        launched = []
        launch_panel_item(
            {"type": "file", "target": file_path},
            uri_launcher=lambda uri, context: launched.append((uri, context)))
        launch_panel_item(
            {"type": "folder", "target": self.directory},
            uri_launcher=lambda uri, context: launched.append((uri, context)))
        launch_panel_item(
            {"type": "url", "target": "https://example.com"},
            uri_launcher=lambda uri, context: launched.append((uri, context)))
        self.assertTrue(launched[0][0].startswith("file://"))
        self.assertTrue(launched[1][0].startswith("file://"))
        self.assertEqual(launched[2], ("https://example.com", None))

    def test_folder_launch_prefers_desktop_file_manager_over_default_uri_handler(self):
        launched = []
        executables = {"thunar": "/usr/bin/thunar", "nautilus": "/usr/bin/nautilus"}
        _launch_folder(
            "/root/Downloads",
            popen=lambda command, **kwargs: launched.append((command, kwargs)),
            which=executables.get,
            uri_launcher=lambda *_args: self.fail("URI handler must not be used"),
            desktop="XFCE")
        self.assertEqual(launched, [
            (["/usr/bin/thunar", "/root/Downloads"], {"close_fds": True})])

    def test_folder_launch_uses_gnome_preference_and_has_uri_fallback(self):
        self.assertEqual(_file_manager_commands("GNOME")[0], "nautilus")
        launched = []
        _launch_folder(
            self.directory, popen=lambda *_args, **_kwargs: None,
            which=lambda _command: None,
            uri_launcher=lambda uri, context: launched.append((uri, context)))
        self.assertTrue(launched[0][0].startswith("file://"))
        self.assertIsNone(launched[0][1])

    def test_missing_targets_fail_without_exiting_backend(self):
        with self.assertRaisesRegex(ValueError, "找不到软件"):
            launch_panel_item(
                {"type": "application", "target": "missing.desktop"},
                application_records=[])
        with self.assertRaisesRegex(ValueError, "文件不存在"):
            launch_panel_item(
                {"type": "file", "target": os.path.join(self.directory, "missing")},
                uri_launcher=lambda _uri, _context: None)

    def test_launches_absolute_executable_with_arguments_and_default_cwd(self):
        executable = os.path.join(self.directory, "studio.sh")
        with open(executable, "w") as stream:
            stream.write("#!/bin/sh\n")
        os.chmod(executable, 0o755)
        with mock.patch("wgestures.panel_ui.subprocess.Popen") as popen:
            launch_panel_item({
                "type": "application", "target": executable,
                "arguments": '--project "hello world"',
            }, application_records=[])
        popen.assert_called_once_with(
            [executable, "--project", "hello world"],
            cwd=self.directory, close_fds=True)

    def test_launches_dot_relative_executable_from_working_directory(self):
        executable = os.path.join(self.directory, "jadx-gui")
        with open(executable, "w") as stream:
            stream.write("#!/bin/sh\n")
        os.chmod(executable, 0o755)
        with mock.patch("wgestures.panel_ui.subprocess.Popen") as popen:
            launch_panel_item({
                "type": "application", "target": "./jadx-gui",
                "workingDirectory": self.directory,
            }, application_records=[])
        popen.assert_called_once_with(
            [executable], cwd=self.directory, close_fds=True)

    def test_relative_executable_requires_cwd_and_execute_permission(self):
        with self.assertRaisesRegex(ValueError, "必须填写工作目录"):
            _resolve_executable_target("./studio.sh")
        executable = os.path.join(self.directory, "studio.sh")
        with open(executable, "w") as stream:
            stream.write("#!/bin/sh\n")
        os.chmod(executable, 0o644)
        with self.assertRaisesRegex(ValueError, "chmod \+x"):
            _resolve_executable_target(executable)

    def test_application_chooser_exposes_executable_file_path(self):
        source_path = os.path.join(LINUX_ROOT, "wgestures", "panel_ui.py")
        with open(source_path, encoding="utf-8") as stream:
            source = stream.read()
        self.assertIn('dialog.add_button("选择可执行文件…",', source)
        self.assertIn('self.working_entry.set_text(os.path.dirname(target))',
                      source)
        self.assertIn("程序或启动目标", source)
        self.assertIn("./程序名会从这里查找", source)
        self.assertNotIn("self.help_label", source)

    def test_save_validation_reports_fully_resolved_relative_target(self):
        working_directory = os.path.join(self.directory, "android-studio")
        os.makedirs(working_directory)
        expected = os.path.join(working_directory, "studio")
        with self.assertRaisesRegex(
                ValueError, "程序文件不存在.*{0}".format(
                    expected.replace("\\", "\\\\"))):
            _resolve_executable_target("./studio", working_directory)

    def test_item_dialog_builds_and_returns_a_saved_application(self):
        from gi.repository import Gdk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for a real item dialog")
        executable = os.path.join(self.directory, "studio")
        with open(executable, "w") as stream:
            stream.write("#!/bin/sh\n")
        os.chmod(executable, 0o755)
        with mock.patch.object(panel_ui, "_application_records",
                               return_value=[]):
            dialog = PanelItemDialog(None, 0)
            try:
                dialog.target_entry.set_text("./studio")
                dialog.working_entry.set_text(self.directory)
                item = dialog.result_item()
            finally:
                dialog.destroy()
        self.assertEqual(item["label"], "studio")
        self.assertEqual(item["target"], "./studio")
        self.assertEqual(item["workingDirectory"], self.directory)

    def test_panel_layout_adapts_to_small_and_large_logical_screens(self):
        small = panel_layout_for_area(800, 600)
        standard = panel_layout_for_area(1920, 1080)
        large = panel_layout_for_area(3840, 2160)
        self.assertLess(small[0], standard[0])
        self.assertEqual(standard[0], 84)
        self.assertGreater(large[0], standard[0])
        self.assertEqual(panel_layout_for_area(320, 240),
                         panel_layout_for_area(800, 600))

    def test_long_tile_name_cannot_resize_the_fixed_four_by_four_grid(self):
        from gi.repository import Gdk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for a real quick panel")
        store = PanelStore(os.path.join(self.directory, "fixed-grid-panel.json"))
        config = store.load()["config"]
        panel_slots(config)[0] = {
            "id": "long-name", "type": "url",
            "label": "android studio " * 20,
            "target": "https://example.com",
        }
        store.save(config)
        panel = QuickPanel()
        panel.store = store
        try:
            panel.show_at(400, 300)
            while panel_ui.Gtk.events_pending():
                panel_ui.Gtk.main_iteration()
            long_size = panel.get_size()
            widths = [child.get_allocated_width()
                      for child in panel._grid.get_children()]
            self.assertEqual(len(widths), 4)
            self.assertEqual(len(set(widths)), 1)

            panel_slots(config)[0]["label"] = "A"
            store.save(config)
            panel.show_at(400, 300)
            while panel_ui.Gtk.events_pending():
                panel_ui.Gtk.main_iteration()
            self.assertEqual(panel.get_size(), long_size)
        finally:
            panel.destroy()

    def test_tile_names_use_two_small_lines_without_clipping_or_resizing_columns(self):
        from gi.repository import Gdk, Gtk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no display available for real text layout")
        names = ["Antigravity", "Visual Studio Code", "文件资源管理器",
                 "VeryLongSoftwareNameWithoutSpaces" * 4]
        panel = QuickPanel()
        panel.store = PanelStore(os.path.join(self.directory, "wrapped-labels.json"))
        config = panel.store.load()["config"]
        for index, name in enumerate(names):
            panel_slots(config)[index] = {"id": str(index), "type": "application",
                                      "label": name, "target": "/usr/bin/true"}
        panel.store.save(config)
        try:
            panel.show_at(400, 300)
            while Gtk.events_pending():
                Gtk.main_iteration()
            widths, heights = set(), set()
            for index, name in enumerate(names):
                tile = panel._grid.get_child_at(index, 0)
                icon, label = tile.get_child().get_children()
                layout = label.get_layout()
                widths.add(tile.get_allocated_width())
                heights.add(tile.get_allocated_height())
                self.assertLessEqual(layout.get_line_count(), 2)
                text_width, text_height = layout.get_pixel_size()
                self.assertLessEqual(text_width, label.get_allocated_width())
                self.assertLessEqual(text_height, label.get_allocated_height())
                self.assertGreaterEqual(label.get_allocation().y,
                                        icon.get_allocation().y + icon.get_allocated_height())
                self.assertIn(name, tile.get_tooltip_text())
                if index < 3:
                    self.assertFalse(layout.is_ellipsized(), name)
                else:
                    self.assertEqual(layout.get_line_count(), 2)
                    self.assertTrue(layout.is_ellipsized())
            self.assertEqual(len(widths), 1)
            self.assertEqual(len(heights), 1)
            self.assertLessEqual(next(iter(widths)), panel._tile_width)
        finally:
            panel.destroy()

    def test_compact_panel_counts_sparse_slots_expansion_and_screen_edges(self):
        from wgestures.panel import visible_panel_rows
        from gi.repository import Gdk, Gtk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display")
        def settle():
            deadline = time.monotonic() + 0.08
            while time.monotonic() < deadline:
                while Gtk.events_pending(): Gtk.main_iteration()
                time.sleep(0.002)
        store = PanelStore(os.path.join(self.directory, "compact.json"))
        panel = QuickPanel()
        panel.store = store
        try:
            previous_height = 0
            for count in range(17):
                config = create_default_panel()
                for index in range(count):
                    panel_slots(config)[index] = {"id": str(index), "type": "url",
                        "label": "中文 Long label " * 10, "target": "https://example.com"}
                store.save(config)
                panel.show_at(99999, 99999)
                settle()
                rows = min(4, count // 4 + 1)
                self.assertEqual(len(panel._grid.get_children()), rows * 4)
                self.assertGreaterEqual(panel.get_size().height, previous_height)
                previous_height = panel.get_size().height
                area = panel.get_display().get_monitor_at_point(0, 0).get_workarea()
                x, y = panel.get_position()
                self.assertLessEqual(x + panel.get_size().width, area.x + area.width)
                self.assertLessEqual(y + panel.get_size().height, area.y + area.height)
            sparse = [None] * 16
            sparse[15] = panel_slots(store.load()["config"])[15]
            self.assertEqual(visible_panel_rows(sparse), 4)
            store.save({"schemaVersion": 1, "slots": sparse})
            panel.show_at(0, 0)
            self.assertEqual(panel_slots(panel.config), sparse)
            store.save({"schemaVersion": 1, "slots": [None] * 16})
            panel.show_at(0, 0)
            settle()
            compact = panel.get_size()
            panel._toggle_expanded(None)
            settle()
            self.assertEqual(len(panel._grid.get_children()), 16)
            self.assertGreater(panel.get_size().height, compact.height)
            panel._toggle_expanded(None)
            settle()
            self.assertEqual(panel.get_size(), compact)
            self.assertEqual(panel_slots(store.load()["config"]), [None] * 16)
        finally:
            panel.destroy()

    def test_default_expansion_applies_on_open_and_preserves_manual_toggle_while_visible(self):
        from gi.repository import Gdk, Gtk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display available for panel expansion")
        selected = [False]
        panel = QuickPanel(get_default_expanded=lambda: selected[0])
        panel.store = PanelStore(os.path.join(self.directory, "default-expanded.json"))
        panel.store.save({"schemaVersion": 1, "slots": [None] * 16})
        original = Path(panel.store.path).read_bytes()

        def rows(expected):
            while Gtk.events_pending():
                Gtk.main_iteration()
            self.assertTrue(panel.get_visible())
            self.assertEqual(len(panel._grid.get_children()), expected * 4)

        try:
            panel.show_at(400, 300)
            rows(1)
            panel._toggle_expanded(None)
            rows(4)
            panel.refresh_layout()
            rows(4)
            panel.close_panel()
            panel.show_at(400, 300)
            rows(1)
            selected[0] = True
            panel.refresh_layout()
            rows(1)  # A changed default applies only to the next opening.
            panel.close_panel()
            panel.show_at(400, 300)
            rows(4)
            panel._toggle_expanded(None)
            rows(1)
            panel.refresh_layout()
            panel.refresh_appearance()
            rows(1)
            panel.close_panel()
            panel.show_at(400, 300)
            rows(4)
            selected[0] = False
            panel.close_panel()
            panel.show_at(400, 300)
            rows(1)
            self.assertEqual(Path(panel.store.path).read_bytes(), original)
        finally:
            panel.destroy()

    def test_pages_navigate_persist_and_keep_current_expansion(self):
        from gi.repository import Gdk, Gtk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display available for panel pages")
        store = PanelStore(os.path.join(self.directory, "pages.json"))
        panel = QuickPanel(get_default_expanded=lambda: True)
        panel.store = store
        try:
            panel.show_at(400, 300)
            first_id = panel_page(panel.config)["id"]
            self.assertFalse(panel._page_previous.get_sensitive())
            self.assertFalse(panel._page_next.get_sensitive())
            self.assertFalse(panel._page_delete.get_sensitive())
            panel._toggle_expanded(None)
            self.assertFalse(panel._expanded)
            panel._add_page()
            second_id = panel_page(panel.config)["id"]
            self.assertNotEqual(first_id, second_id)
            self.assertEqual(panel_slots(panel.config), [None] * 16)
            self.assertEqual([button.get_label() for button in panel._page_numbers], ["1", "2"])
            self.assertTrue(panel._page_numbers[1].get_style_context().has_class("current-page"))
            panel._page_numbers[0].clicked()
            self.assertEqual(panel_page(panel.config)["id"], first_id)
            panel._page_numbers[1].clicked()
            self.assertEqual(panel_page(panel.config)["id"], second_id)
            self.assertFalse(panel._expanded)
            self.assertEqual(len(panel._grid.get_children()), 4)
            panel._change_page(1)  # Last page does not wrap.
            self.assertEqual(panel_page(panel.config)["id"], second_id)
            panel._editing = True
            panel._change_page(-1)
            panel._scroll_pages(None, type("Scroll", (), {"direction": Gdk.ScrollDirection.UP})())
            self.assertEqual(panel_page(panel.config)["id"], second_id)
            panel._editing = False
            panel._scroll_pages(None, type("Scroll", (), {"direction": Gdk.ScrollDirection.UP})())
            self.assertEqual(panel_page(panel.config)["id"], first_id)
            panel._change_page(-1)
            self.assertEqual(panel_page(panel.config)["id"], first_id)
            panel._change_page(1)
            panel.close_panel()
            panel.show_at(400, 300)
            self.assertEqual(panel_page(panel.config)["id"], second_id)
            self.assertTrue(panel._expanded)
            self.assertEqual(len(panel._grid.get_children()), 16)
            # A fresh process/model sees the last selected page too.
            self.assertEqual(panel_page(PanelStore(store.path).load()["config"])["id"], second_id)
            before = Path(store.path).read_bytes()
            with mock.patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.CANCEL):
                panel._delete_page()
            self.assertEqual(Path(store.path).read_bytes(), before)
            with mock.patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.OK):
                panel._delete_page()
            self.assertEqual(panel_page(panel.config)["id"], first_id)
            self.assertEqual(len(panel.config["pages"]), 1)
            self.assertFalse(panel._page_delete.get_sensitive())
            panel._delete_page()
            self.assertEqual(len(store.load()["config"]["pages"]), 1)
        finally:
            panel.destroy()

    def test_page_drop_and_delete_preserve_other_pages_and_reject_deleted_target(self):
        from gi.repository import Gdk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display available for panel pages")
        store = PanelStore(os.path.join(self.directory, "page-edits.json"))
        panel = QuickPanel()
        panel.store = store
        try:
            panel.show_at(400, 300)
            first_id = panel_page(panel.config)["id"]
            external = store.load()["config"]
            second_id = add_panel_page(external)["id"]
            sentinel = {"id": "external", "type": "url", "label": "Other page",
                        "target": "https://example.com/other"}
            panel_slots(external, second_id)[0] = sentinel
            store.save(external)
            panel._apply_drop(0, ["https://example.com/first"], page_id=first_id)
            saved = store.load()["config"]
            self.assertEqual(panel_slots(saved, second_id)[0], sentinel)
            self.assertEqual(panel_slots(saved, first_id)[0]["target"], "https://example.com/first")
            panel._delete(0, first_id)
            saved = store.load()["config"]
            self.assertIsNone(panel_slots(saved, first_id)[0])
            self.assertEqual(panel_slots(saved, second_id)[0], sentinel)
            remove_panel_page(saved, first_id)
            store.save(saved)
            before = Path(store.path).read_bytes()
            with mock.patch.object(panel, "_error") as error:
                panel._apply_drop(0, ["https://example.com/wrong"], page_id=first_id)
                panel._delete(0, first_id)
                panel._editing = True  # A menu target may disappear before activation.
                panel._edit(0, page_id=first_id)
                self.assertFalse(panel.editing)
                self.assertEqual(error.call_count, 3)
            self.assertEqual(Path(store.path).read_bytes(), before)
        finally:
            panel.destroy()

    def test_external_editor_captures_page_and_reloads_before_save(self):
        from gi.repository import Gtk
        store = PanelStore(os.path.join(self.directory, "external-page-editor.json"))
        config = store.load()["config"]
        first_id = panel_page(config)["id"]
        second_id = add_panel_page(config)["id"]
        store.save(config)
        result = {"id": "edited", "type": "url", "label": "Edited",
                  "target": "https://example.com/edited"}

        def change_other_page():
            current = store.load()["config"]
            panel_slots(current, second_id)[3] = dict(result, id="other")
            select_panel_page(current, second_id)
            store.save(current)
            return Gtk.ResponseType.OK

        dialog = mock.Mock()
        dialog.run.side_effect = change_other_page
        dialog.result_item.return_value = result
        with mock.patch.object(panel_ui, "PanelStore", return_value=store), \
                mock.patch.object(panel_ui, "PanelItemDialog", return_value=dialog):
            panel_ui.edit_panel_slot(0, page_id=first_id)
        saved = store.load()["config"]
        self.assertEqual(panel_slots(saved, first_id)[0], result)
        self.assertEqual(panel_slots(saved, second_id)[3]["id"], "other")
        self.assertEqual(saved["activePageId"], second_id)

        def remove_target_page():
            current = store.load()["config"]
            remove_panel_page(current, first_id)
            store.save(current)
            return Gtk.ResponseType.REJECT

        dialog.run.side_effect = remove_target_page
        with mock.patch.object(panel_ui, "PanelStore", return_value=store), \
                mock.patch.object(panel_ui, "PanelItemDialog", return_value=dialog):
            with self.assertRaises(ValueError):
                panel_ui.edit_panel_slot(0, page_id=first_id)
        self.assertEqual(panel_slots(store.load()["config"], second_id)[3]["id"], "other")

    def _transfer_panel(self):
        from gi.repository import Gdk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display available for panel transfers")
        panel = QuickPanel()
        panel.store = PanelStore(os.path.join(self.directory, "transfers.json"))
        config = panel.store.load()["config"]
        first = panel_page(config)["id"]
        item = {"id": "full-item", "type": "application", "label": "完整快捷项",
                "target": "/usr/bin/true", "arguments": '--name "中文 名称"',
                "workingDirectory": self.directory, "description": "完整描述",
                "runAsAdministrator": True, "activateIfRunning": True}
        panel_slots(config)[0] = item
        second = add_panel_page(config)["id"]
        select_panel_page(config, first)
        panel.store.save(config)
        panel.show_at(400, 300)
        self.addCleanup(panel.destroy)
        return panel, first, second, item

    def test_private_clipboard_copies_complete_items_and_cuts_only_after_save(self):
        panel, first, second, item = self._transfer_panel()
        panel._copy_slot(0, first)
        panel._change_page(1)
        panel.close_panel()
        panel.show_at(400, 300)
        self.assertTrue(panel._paste_slot(2, second))
        saved = panel.store.load()["config"]
        copied = panel_slots(saved, second)[2]
        self.assertNotEqual(copied["id"], item["id"])
        self.assertEqual(dict(copied, id=item["id"]), item)
        self.assertEqual(panel_slots(saved, first)[0], item)
        self.assertTrue(panel._paste_slot(3, second))
        self.assertNotEqual(panel_slots(panel.store.load()["config"], second)[3]["id"], copied["id"])
        panel._change_page(-1)
        panel._copy_slot(0, first, cut=True)
        self.assertAlmostEqual(panel._grid.get_child_at(0, 0).get_opacity(), .45, places=2)
        panel._change_page(1)
        before = Path(panel.store.path).read_bytes()
        with mock.patch.object(panel.store, "update", side_effect=OSError("disk failure")), \
                mock.patch.object(panel, "_error"):
            self.assertFalse(panel._paste_slot(0, second))
        self.assertIsNotNone(panel._clipboard)
        self.assertEqual(Path(panel.store.path).read_bytes(), before)
        self.assertTrue(panel._paste_slot(0, second))
        saved = panel.store.load()["config"]
        self.assertIsNone(panel_slots(saved, first)[0])
        self.assertEqual(panel_slots(saved, second)[0], item)
        self.assertIsNone(panel._clipboard)

    def test_paste_confirmation_checks_target_again_and_keeps_cut_on_cancel_or_conflict(self):
        from gi.repository import Gtk
        panel, first, second, item = self._transfer_panel()
        panel._copy_slot(0, first, cut=True)
        panel._change_page(1)
        other = {"id": "target", "type": "url", "label": "目标", "target": "https://example.com"}
        config = panel.store.load()["config"]
        panel_slots(config, second)[0] = other
        panel.store.save(config)
        panel._refresh_saved_panel(config)
        before = Path(panel.store.path).read_bytes()
        with mock.patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.CANCEL):
            self.assertFalse(panel._paste_slot(0, second))
        self.assertEqual(Path(panel.store.path).read_bytes(), before)
        self.assertIsNotNone(panel._clipboard)

        def change_target(_dialog):
            changed = panel.store.load()["config"]
            panel_slots(changed, second)[0]["label"] = "另一个编辑器的新内容"
            panel.store.save(changed)
            return Gtk.ResponseType.OK

        with mock.patch.object(Gtk.Dialog, "run", change_target), mock.patch.object(panel, "_error") as error:
            self.assertFalse(panel._paste_slot(0, second))
            error.assert_called_once()
        saved = panel.store.load()["config"]
        self.assertEqual(panel_slots(saved, first)[0], item)
        self.assertEqual(panel_slots(saved, second)[0]["label"], "另一个编辑器的新内容")
        self.assertIsNotNone(panel._clipboard)
        panel._refresh_saved_panel(saved)
        with mock.patch.object(Gtk.Dialog, "run", return_value=Gtk.ResponseType.OK):
            self.assertTrue(panel._paste_slot(0, second))
        self.assertIsNone(panel._clipboard)

    def test_internal_drag_token_swap_and_click_suppression(self):
        from gi.repository import Gtk
        panel, first, _second, item = self._transfer_panel()
        config = panel.store.load()["config"]
        target_item = {"id": "swap", "type": "url", "label": "交换目标", "target": "https://example.com"}
        panel_slots(config)[1] = target_item
        panel.store.save(config)
        panel._refresh_saved_panel(config)
        source = panel._grid.get_child_at(0, 0)
        target = panel._grid.get_child_at(1, 0)._panel_snapshot
        grid = panel._grid
        panel._drag_begin(source, object())
        before = Path(panel.store.path).read_bytes()
        self.assertFalse(panel._apply_internal_drop(b'{"instance":"wrong","drag":"wrong"}', target))
        self.assertEqual(Path(panel.store.path).read_bytes(), before)
        panel.close_panel()
        panel._change_page(1)
        panel._toggle_expanded(None)
        panel._rebuild_tiles()
        self.assertTrue(panel.get_visible())
        self.assertIs(panel._grid, grid)
        self.assertEqual(panel_page(panel.config)["id"], first)
        payload = json.dumps({"instance": panel._instance_token, "drag": panel._drag_token}).encode()
        self.assertTrue(panel._apply_internal_drop(payload, target))
        saved = panel.store.load()["config"]
        self.assertEqual(panel_slots(saved)[0], target_item)
        self.assertEqual(panel_slots(saved)[1], item)
        self.assertIs(panel._grid, grid)
        with mock.patch.object(panel_ui, "launch_panel_item") as launch:
            panel._execute(source, item)
            panel._drag_end(source, None)
            panel._execute(source, item)
            while Gtk.events_pending(): Gtk.main_iteration()
            launch.assert_not_called()
        self.assertFalse(panel._dragging)
        self.assertFalse(panel._apply_internal_drop(payload, target))
        self.assertTrue(panel.get_visible())

    def test_shortcuts_use_only_the_selected_current_page_tile(self):
        from gi.repository import Gdk
        panel, first, second, _item = self._transfer_panel()
        key = lambda value: type("Key", (), {"keyval": value, "state": Gdk.ModifierType.CONTROL_MASK})()
        panel._selected_slot = None
        self.assertFalse(panel._key_press(None, key(Gdk.KEY_c)))
        self.assertIsNone(panel._clipboard)
        panel._selected_slot = (first, 0)
        self.assertTrue(panel._key_press(None, key(Gdk.KEY_c)))
        panel._change_page(1)
        self.assertFalse(panel._key_press(None, key(Gdk.KEY_v)))
        panel._selected_slot = (second, 1)
        self.assertTrue(panel._key_press(None, key(Gdk.KEY_v)))
        self.assertIsNotNone(panel_slots(panel.store.load()["config"], second)[1])

    def test_standalone_editor_rejects_concurrent_source_change(self):
        from gi.repository import Gtk
        store = PanelStore(os.path.join(self.directory, "editor-conflict.json"))
        config = store.load()["config"]
        page_id = panel_page(config)["id"]
        original = {"id": "edited", "type": "url", "label": "原内容", "target": "https://example.com"}
        panel_slots(config)[0] = original
        store.save(config)
        responses = [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL]

        def respond():
            if len(responses) == 2:
                latest = store.load()["config"]
                panel_slots(latest)[0]["label"] = "其他窗口已保存"
                store.save(latest)
            return responses.pop(0)

        dialog = mock.Mock()
        dialog.run.side_effect = respond
        dialog.result_item.return_value = dict(original, label="过时的编辑")
        with mock.patch.object(panel_ui, "PanelStore", return_value=store), \
                mock.patch.object(panel_ui, "PanelItemDialog", return_value=dialog), \
                mock.patch.object(Gtk, "MessageDialog") as error:
            panel_ui.edit_panel_slot(0, page_id=page_id)
            error.assert_called_once()
        self.assertEqual(panel_slots(store.load()["config"])[0]["label"], "其他窗口已保存")

    def test_scale_updates_open_panel_proportionally_and_fits_full_grid_to_workarea(self):
        from gi.repository import Gdk, Gtk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display available for panel scaling")
        selected = [50]
        panel = QuickPanel(get_scale=lambda: selected[0])
        panel.store = PanelStore(os.path.join(self.directory, "scaled-panel.json"))
        config = panel.store.load()["config"]
        for index in range(16):
            panel_slots(config)[index] = {"id": str(index), "type": "application",
                "label": "文件资源管理器" if index % 2 else "Visual Studio Code",
                "target": "/usr/bin/true"}
        panel.store.save(config)
        original = Path(panel.store.path).read_bytes()

        def settle():
            deadline = time.monotonic() + 0.08
            while time.monotonic() < deadline:
                while Gtk.events_pending(): Gtk.main_iteration()
                time.sleep(0.002)

        try:
            panel.show_at(99999, 99999)
            settle()
            previous_width, previous_icon = 0, 0
            for percent in (50, 75, 100, 125, 200):
                selected[0] = percent
                panel.refresh_layout()
                settle()
                self.assertTrue(panel.get_visible())
                self.assertTrue(panel._has_keyboard_focus())
                area = panel.get_display().get_monitor_at_point(0, 0).get_workarea()
                x, y = panel.get_position()
                width, height = panel.get_size()
                self.assertGreaterEqual(x, area.x)
                self.assertGreaterEqual(y, area.y)
                self.assertLessEqual(x + width, area.x + area.width)
                self.assertLessEqual(y + height, area.y + area.height)
                self.assertGreaterEqual(width, previous_width)
                self.assertGreaterEqual(panel._icon_size, previous_icon)
                previous_width, previous_icon = width, panel._icon_size
                self.assertEqual(len(panel._grid.get_children()), 16)
                for tile in panel._grid.get_children():
                    icon, label = tile.get_child().get_children()
                    self.assertLessEqual(label.get_layout().get_pixel_size()[1],
                                         label.get_allocated_height())
                    self.assertGreaterEqual(label.get_allocation().y,
                                            icon.get_allocation().y + icon.get_allocated_height())
                self.assertEqual(Path(panel.store.path).read_bytes(), original)
            self.assertEqual(selected[0], 200)  # Screen fit never changes saved intent.
            selected[0] = 100
            panel.refresh_layout()
            settle()
            self.assertEqual(panel._layout_factor, 1.0)
        finally:
            panel.destroy()

    def test_builtin_skins_update_open_panel_without_changing_focus_or_slots(self):
        from wgestures.panel_skins import SKIN_CHOICES, resolve_skin
        from gi.repository import Gdk, Gtk
        from Xlib import display
        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display")
        selected = ["system"]
        panel = QuickPanel(get_skin=lambda: selected[0])
        panel.store = PanelStore(os.path.join(self.directory, "skins.json"))
        connection = display.Display()
        try:
            panel.show_at(400, 300)
            panel._toggle_expanded(None)
            while Gtk.events_pending(): Gtk.main_iteration()
            original = Path(panel.store.path).read_bytes()
            grid = panel._grid
            window = panel.get_window().get_xid()
            bounds = (panel.get_position(), panel.get_size())
            for choice in SKIN_CHOICES[1:]:
                selected[0] = choice["id"]
                panel.refresh_appearance()
                while Gtk.events_pending(): Gtk.main_iteration()
                self.assertTrue(panel.get_visible())
                self.assertTrue(panel._expanded)
                self.assertIs(grid, panel._grid)
                self.assertEqual(window, connection.get_input_focus().focus.id)
                self.assertEqual(bounds, (panel.get_position(), panel.get_size()))
                expected = Gdk.RGBA()
                expected.parse(resolve_skin(choice["id"])["background"])
                actual = panel.get_child().get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
                self.assertEqual(expected.to_string(), actual.to_string())
                self.assertEqual(original, Path(panel.store.path).read_bytes())
            selected[0] = "not-a-skin"
            panel.refresh_appearance()  # Safe system fallback for an older/invalid preference.
        finally:
            panel.destroy()
            connection.close()

    def test_admin_launch_reports_missing_pkexec(self):
        executable = os.path.join(self.directory, "admin-tool")
        with open(executable, "w") as stream:
            stream.write("#!/bin/sh\n")
        os.chmod(executable, 0o755)
        with mock.patch("wgestures.panel_ui.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "未安装 pkexec"):
                launch_panel_item({
                    "type": "application", "target": executable,
                    "runAsAdministrator": True,
                }, application_records=[])

    def test_activate_if_running_skips_launch_and_launches_when_absent(self):
        class FakeApplication(object):
            def __init__(self):
                self.launches = 0

            def get_executable(self):
                return "testapp"

            def launch(self, _files, _context):
                self.launches += 1

        application = FakeApplication()
        item = {"type": "application", "target": "test.desktop",
                "activateIfRunning": True}
        with mock.patch("wgestures.panel_ui._activate_running_application",
                        return_value=True) as activate:
            launch_panel_item(item, application_records=[
                ("Test", "test.desktop", application)])
        activate.assert_called_once_with("testapp")
        self.assertEqual(application.launches, 0)

        with mock.patch("wgestures.panel_ui._activate_running_application",
                        return_value=False):
            launch_panel_item(item, application_records=[
                ("Test", "test.desktop", application)])
        self.assertEqual(application.launches, 1)

    def test_application_records_are_cached(self):
        with mock.patch.object(Gio.AppInfo, "get_all",
                               return_value=[]) as get_all:
            panel_ui.warm_application_records()
            panel_ui.warm_application_records()
        get_all.assert_called_once()

    def test_quick_panel_reuses_config_until_file_changes(self):
        from gi.repository import Gdk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for a real quick panel")

        store = PanelStore(os.path.join(self.directory, "panel-v1.json"))
        panel = QuickPanel()
        try:
            panel.store = store
            panel.show_at(60, 60)
            original_grid = panel.get_child()
            with mock.patch.object(panel.store, "load",
                                   side_effect=AssertionError(
                                       "面板文件未变化时不应重新读取")):
                panel.show_at(60, 60)
            self.assertIs(panel.get_child(), original_grid)

            changed = store.load()["config"]
            panel_slots(changed)[0] = {
                "id": "marker", "label": "M", "type": "url",
                "target": "https://example.com",
            }
            store.save(changed)
            panel.show_at(60, 60)
            self.assertEqual(panel_slots(panel.config)[0]["label"], "M")
            self.assertIsNot(panel.get_child(), original_grid)
        finally:
            panel.destroy()

    def test_quick_panel_and_editors_form_managed_modal_chain(self):
        from gi.repository import Gdk, Gtk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for real window hierarchy")

        panel = QuickPanel()
        editor = None
        chooser = None
        try:
            self.assertEqual(panel.get_window_type(), Gtk.WindowType.POPUP)
            editor = PanelItemDialog(panel, 0)
            self.assertIs(editor.get_transient_for(), panel)
            self.assertTrue(editor.get_modal())
            self.assertTrue(editor.get_destroy_with_parent())

            chooser = Gtk.Dialog(title="chooser")
            _configure_modal_child(chooser, editor)
            self.assertIs(chooser.get_transient_for(), editor)
            self.assertTrue(chooser.get_modal())
            self.assertTrue(chooser.get_destroy_with_parent())

            panel._editing = False
            panel._begin_dialog_stack()
            self.assertTrue(panel.editing)
            panel._end_dialog_stack()
            self.assertFalse(panel.editing)
        finally:
            if chooser is not None:
                chooser.destroy()
            if editor is not None:
                editor.destroy()
            panel.destroy()

    def test_menu_deactivation_does_not_close_active_dialog_stack(self):
        class Holder(object):
            _editing = True
            _dialog_active = True
            _menu_action_invoked = False
            closed = False

            @property
            def editing(self):
                return self._editing or self._dialog_active

            def is_active(self):
                return False

            def close_panel(self):
                self.closed = True

        holder = Holder()
        timeout_callbacks = []
        with mock.patch("wgestures.panel_ui.GLib.timeout_add",
                        side_effect=lambda _delay, callback:
                        timeout_callbacks.append(callback)):
            QuickPanel._menu_deactivated(holder, None)
        self.assertFalse(holder._editing)
        self.assertEqual(len(timeout_callbacks), 1)
        timeout_callbacks[0]()
        self.assertFalse(holder.closed)

        holder._dialog_active = False
        holder._menu_action_invoked = False
        with mock.patch("wgestures.panel_ui.GLib.timeout_add",
                        side_effect=lambda _delay, callback:
                        timeout_callbacks.append(callback)):
            QuickPanel._menu_deactivated(holder, None)
        timeout_callbacks[-1]()
        self.assertTrue(holder.closed)

    def test_watchdog_requires_activated_once(self):
        from gi.repository import Gdk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for a real quick panel")

        panel = QuickPanel()
        try:
            panel.store = PanelStore(os.path.join(self.directory, "panel-v1.json"))
            panel.show_at(60, 60)
            # 无窗口管理器的 Xvfb 里 focus-in 未必到达；无论哪种情况，
            # 未激活过的面板都不得被看门狗自动关闭。
            deadline = time.monotonic() + 3.6
            with mock.patch.object(type(panel), "_has_keyboard_focus",
                                   return_value=False):
                while time.monotonic() < deadline:
                    panel._watchdog_tick()
                    time.sleep(0.1)
                self.assertTrue(panel.get_visible())
                panel._activated_once = True
                panel._shown_at = time.monotonic() - 4.0
                panel._watchdog_tick()
                self.assertFalse(panel.get_visible())
        finally:
            panel.destroy()

    def test_escape_reopen_restores_focus_and_keyboard_grab_keeps_panel(self):
        from gi.repository import Gdk, Gtk
        from Xlib import X, XK, display
        from Xlib.ext import xtest

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display")
        fixture = Gtk.Window()
        fixture.show_all()
        panel = QuickPanel()
        panel.store = PanelStore(os.path.join(self.directory, "escape-panel.json"))
        connection = display.Display()

        def settle():
            deadline = time.monotonic() + 0.08
            while time.monotonic() < deadline:
                while Gtk.events_pending():
                    Gtk.main_iteration()
                time.sleep(0.005)

        try:
            Gdk.Display.get_default().sync()
            settle()  # Finish the fixture's initial map/focus notifications.
            previous = connection.create_resource_object("window", fixture.get_window().get_xid())
            previous.set_input_focus(X.RevertToParent, X.CurrentTime)
            connection.sync()
            for _cycle in range(3):
                panel.show_at(300, 300)
                settle()
                self.assertEqual(connection.get_input_focus().focus.id,
                                 panel.get_window().get_xid())
                result = connection.screen().root.grab_keyboard(
                    False, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime)
                self.assertEqual(result, X.GrabSuccess)
                settle()
                self.assertTrue(panel.get_visible())
                connection.ungrab_keyboard(X.CurrentTime)
                connection.sync()
                settle()
                if _cycle:
                    # Pointer motion must not decide whether Escape works.
                    xtest.fake_input(connection, X.MotionNotify, x=1, y=1)
                    connection.sync()
                    settle()
                    if _cycle == 2:
                        x, y = panel.get_position()
                        xtest.fake_input(connection, X.MotionNotify, x=x + 20, y=y + 20)
                        connection.sync()
                        settle()
                key = connection.keysym_to_keycode(XK.string_to_keysym("Escape"))
                xtest.fake_input(connection, X.KeyPress, key)
                xtest.fake_input(connection, X.KeyRelease, key)
                connection.sync()
                settle()
                self.assertFalse(panel.get_visible())
                self.assertEqual(connection.get_input_focus().focus.id, previous.id)
        finally:
            connection.ungrab_keyboard(X.CurrentTime)
            connection.close()
            panel.destroy()
            fixture.destroy()

    def test_closing_panel_does_not_steal_focus_from_another_window(self):
        from gi.repository import Gdk, Gtk
        from Xlib import X, display

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display")
        previous, other = Gtk.Window(), Gtk.Window()
        previous.show_all()
        other.show_all()
        panel = QuickPanel()
        panel.store = PanelStore(os.path.join(self.directory, "focus-panel.json"))
        connection = display.Display()

        def settle():
            deadline = time.monotonic() + 0.08
            while time.monotonic() < deadline:
                while Gtk.events_pending():
                    Gtk.main_iteration()
                time.sleep(0.005)

        try:
            Gdk.Display.get_default().sync()
            settle()
            original = connection.create_resource_object("window", previous.get_window().get_xid())
            destination = connection.create_resource_object("window", other.get_window().get_xid())
            original.set_input_focus(X.RevertToParent, X.CurrentTime)
            connection.sync()
            panel.show_at(300, 300)
            settle()
            self.assertEqual(connection.get_input_focus().focus.id, panel.get_window().get_xid())
            destination.set_input_focus(X.RevertToParent, X.CurrentTime)
            connection.sync()
            settle()
            self.assertFalse(panel.get_visible())
            self.assertEqual(connection.get_input_focus().focus.id, destination.id)
        finally:
            connection.close()
            panel.destroy()
            previous.destroy()
            other.destroy()

    def test_icon_lookup_is_cached_per_target(self):
        folder = os.path.join(self.directory, "icon-cache")
        os.makedirs(folder)
        item = {"type": "folder", "target": folder}
        real_new = Gio.File.new_for_path
        queried = []

        def counting_new(path):
            queried.append(path)
            return real_new(path)

        cache = {}
        with mock.patch.object(Gio.File, "new_for_path",
                               staticmethod(counting_new)):
            icon_one = _cached_gicon(item, 40, cache)
            icon_two = _cached_gicon(item, 40, cache)
        # PyGObject wraps the same C icon in a new proxy per call; a single
        # query is the proof that the cache works.
        self.assertEqual(len(queried), 1)
        self.assertIs(icon_one, icon_two)

    def test_relative_executable_uses_adjacent_icon_not_desktop_id(self):
        executable = os.path.join(self.directory, "studio")
        icon_path = executable + ".svg"
        with open(executable, "w") as stream:
            stream.write("#!/bin/sh\n")
        with open(icon_path, "w") as stream:
            stream.write('<svg xmlns="http://www.w3.org/2000/svg"/>')
        item = {
            "type": "application", "target": "./studio",
            "workingDirectory": self.directory,
        }
        with mock.patch.object(panel_ui, "_application_records",
                               return_value=[]), mock.patch.object(
                                   Gio.DesktopAppInfo, "new",
                                   side_effect=AssertionError(
                                       "relative paths are not Desktop IDs")):
            icon = panel_ui._lookup_gicon(item)
        self.assertIsInstance(icon, Gio.FileIcon)
        self.assertEqual(icon.get_file().get_path(), icon_path)

    def test_failed_tile_rebuild_keeps_previous_four_by_four_grid(self):
        from gi.repository import Gdk

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for a real quick panel")
        panel = QuickPanel()
        panel.store = PanelStore(os.path.join(
            self.directory, "atomic-rebuild-panel.json"))
        original = panel_ui.Gtk.Grid()
        panel.add(original)
        panel._grid = original
        panel.config = panel.store.load()["config"]
        try:
            with mock.patch.object(panel, "_tile",
                                   side_effect=TypeError("bad icon")):
                with self.assertRaisesRegex(TypeError, "bad icon"):
                    panel._rebuild_tiles()
            self.assertIs(panel.get_child(), original)
        finally:
            panel.destroy()

    def test_url_icon_uses_cached_favicon_and_requests_missing(self):
        from wgestures import panel_ui

        cache_home = os.path.join(self.directory, "cache-home")
        favicons = os.path.join(cache_home, "wgestures", "favicons")
        os.makedirs(favicons)
        png = bytes((0x89, 0x50, 0x4E, 0x47)) + b"0" * 60
        with open(os.path.join(favicons, "cached.com.ico"), "wb") as stream:
            stream.write(png)

        cached_item = {"type": "url", "target": "https://cached.com/page"}
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache_home}):
            icon = panel_ui._lookup_gicon(cached_item)
            self.assertIsNotNone(icon)
            self.assertEqual(bytes(icon.get_bytes().get_data()), png)

            requested = []
            missing_item = {"type": "url", "target": "https://missing.com/"}
            icon = panel_ui._lookup_gicon(missing_item,
                                          on_missing_favicon=requested.append)
            self.assertIsNone(icon)
        self.assertEqual(requested, [missing_item])
        panel_ui._ensure_favicon.assert_not_called()

    def test_favicon_fetch_is_atomic_and_panel_invalidates_missing_icon(self):
        from gi.repository import Gdk

        cache_home = os.path.join(self.directory, "cache-home")
        png = bytes((0x89, 0x50, 0x4E, 0x47)) + b"0" * 60
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache_home}), \
                mock.patch.object(panel_ui, "_favicon_bytes", return_value=png):
            self.assertTrue(fetch_favicon("https://example.com/path"))
        cached = os.path.join(
            cache_home, "wgestures", "favicons", "example.com.ico")
        self.assertTrue(os.path.isfile(cached))
        self.assertFalse(os.path.exists(cached + ".tmp"))

        if Gdk.Screen.get_default() is None:
            return
        store = PanelStore(os.path.join(self.directory, "panel-favicon.json"))
        config = store.load()["config"]
        panel_slots(config)[0] = {
            "id": "url", "label": "URL", "type": "url",
            "target": "https://missing.example/",
        }
        store.save(config)
        panel = QuickPanel()
        try:
            panel.store = store
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache_home}):
                panel.show_at(60, 60)
                key = ("url", "https://missing.example/", 40)
                panel._icon_cache[key] = object()
                with open(os.path.join(
                        cache_home, "wgestures", "favicons",
                        "missing.example.ico"), "wb") as stream:
                    stream.write(png)
                ready = panel_ui._ensure_favicon.call_args[0][1]
                ready()
                self.assertIn(key, panel._icon_cache)
                self.assertIsNotNone(panel._icon_cache[key])
        finally:
            panel.destroy()

    def test_favicon_fetch_falls_back_when_site_rejects_direct_request(self):
        cache_home = os.path.join(self.directory, "cache-fallback")
        png = bytes((0x89, 0x50, 0x4E, 0x47)) + b"0" * 60
        candidates = _favicon_candidate_urls("https://chatgpt.com/path")
        self.assertEqual(candidates[0], "https://chatgpt.com/favicon.ico")
        self.assertIn("domain=chatgpt.com", candidates[1])
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache_home}), \
                mock.patch.object(panel_ui, "_favicon_bytes",
                                  side_effect=[OSError("403"), png]) as fetch:
            self.assertTrue(fetch_favicon("https://chatgpt.com/path"))
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(os.path.isfile(os.path.join(
            cache_home, "wgestures", "favicons", "chatgpt.com.ico")))

    def test_quick_panel_tiles_accept_uri_list_drops(self):
        from gi.repository import Gdk, Gio

        if Gdk.Screen.get_default() is None:
            self.skipTest("no X display available for a real quick panel")

        store = PanelStore(os.path.join(self.directory, "panel-v1.json"))
        dropped_file = os.path.join(self.directory, "dropped.txt")
        with open(dropped_file, "w") as stream:
            stream.write("drop")
        dropped_folder = os.path.join(self.directory, "dropped-dir")
        os.makedirs(dropped_folder)
        panel = QuickPanel()
        try:
            panel.store = store
            panel.show_at(60, 60)
            panel._apply_drop(2, [
                Gio.File.new_for_path(dropped_file).get_uri(),
                Gio.File.new_for_path(dropped_folder).get_uri(),
                "https://example.com/",
            ], desktop_lookup=lambda _desktop_id: True)
            slots = panel_slots(store.load()["config"])
            self.assertEqual(slots[2]["type"], "file")
            self.assertEqual(slots[3]["type"], "folder")
            self.assertEqual(slots[4]["type"], "url")

            occupied = panel_slots(store.load()["config"])
            panel._apply_drop(2, [dropped_file],
                              desktop_lookup=lambda _desktop_id: True)
            self.assertEqual(panel_slots(store.load()["config"]), occupied)

            labels = [slot["label"] if slot else None
                      for slot in panel_slots(store.load()["config"])]
            self.assertEqual(labels[2], "dropped.txt")
        finally:
            panel.destroy()

    def test_all_action_types_have_stable_fallback_icons(self):
        self.assertEqual(set(FALLBACK_ICON_NAMES),
                         {"application", "file", "folder", "url", "command"})
        self.assertTrue(all(FALLBACK_ICON_NAMES.values()))

    def test_empty_tile_menu_exposes_five_direct_action_entries(self):
        from gi.repository import Gdk, Gtk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display for native menu widgets")
        panel = QuickPanel()
        panel.config = create_default_panel()
        page_id = panel_page(panel.config)["id"]
        menus = []
        try:
            with mock.patch.object(panel, "_edit") as edit:
                menu = panel._build_item_menu(4, None, page_id)
                menus.append(menu)
                actions = [entry for entry in menu.get_children()
                           if not isinstance(entry, Gtk.SeparatorMenuItem)]
                self.assertEqual([entry.get_accessible().get_name() for entry in actions],
                                 ["启动软件", "打开文件", "打开文件夹", "打开网址", "运行命令"])
                for entry in actions:
                    entry.activate()
                self.assertEqual(edit.call_args_list, [
                    mock.call(4, kind, page_id)
                    for kind in ("application", "file", "folder", "url", "command")])
            panel._clipboard = {"mode": "copy"}
            menu = panel._build_item_menu(4, None, page_id)
            menus.append(menu)
            self.assertEqual(menu.get_children()[-1].get_accessible().get_name(), "粘贴")
        finally:
            for menu in menus:
                menu.destroy()
            panel.destroy()

    def test_command_dialog_defaults_and_saved_fields_round_trip(self):
        from gi.repository import Gdk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display for native command editor")
        command_file = os.path.join(self.directory, "脚本 ' $(literal).py ")
        dialog = PanelItemDialog(None, 0, initial_type="command")
        try:
            self.assertEqual(dialog.target_label.get_text(), "命令（sh）")
            self.assertTrue(dialog.command_file_box.get_visible())
            self.assertTrue(dialog.keep_terminal_open.get_active())
            self.assertFalse(dialog.options_box.get_visible())
            self.assertFalse(dialog.arguments_entry.get_visible())
            self.assertFalse(dialog.choose_button.get_visible())
            dialog.target_entry.set_text('  python3 "{file}"  ')
            dialog.command_file_entry.set_text(command_file)
            dialog.working_entry.set_text(self.directory)
            dialog.keep_terminal_open.set_active(False)
            saved = dialog.result_item()
            self.assertEqual(saved['label'], '运行命令')
            self.assertEqual(saved['target'], '  python3 "{file}"  ')
            self.assertEqual(saved['commandFile'], command_file)
            self.assertFalse(saved['keepTerminalOpen'])
        finally:
            dialog.destroy()
        dialog = PanelItemDialog(None, 0, item=saved)
        try:
            self.assertEqual(dialog.result_item(), saved)
            dialog.type_combo.set_active_id('url')
            self.assertFalse(dialog.command_file_box.get_visible())
            self.assertFalse(dialog.keep_terminal_open.get_visible())
            self.assertFalse(dialog.working_box.get_visible())
        finally:
            dialog.destroy()

    def test_command_dialog_reports_missing_or_embedded_file_placeholder(self):
        from gi.repository import Gdk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display for native command editor")
        dialog = PanelItemDialog(None, 0, initial_type='command')
        try:
            dialog.target_entry.set_text('python3 {file}')
            with self.assertRaisesRegex(ValueError, '请先选择文件'):
                dialog.result_item()
            dialog.command_file_entry.set_text(os.path.join(self.directory, 'script.py'))
            dialog.target_entry.set_text('python3 "prefix {file}"')
            with self.assertRaisesRegex(ValueError, '单独'):
                dialog.result_item()
        finally:
            dialog.destroy()

    def test_command_tile_uses_shared_terminal_launcher(self):
        item = {'type': 'command', 'target': 'printf example', 'keepTerminalOpen': True}
        with mock.patch.object(panel_ui, 'launch_panel_command') as launch, \
                mock.patch.object(panel_ui, '_application_records') as applications:
            launch_panel_item(item)
            launch.assert_called_once_with(item)
            applications.assert_not_called()

    def test_configured_tile_menu_includes_clipboard_actions(self):
        from gi.repository import Gdk, Gtk
        if Gdk.Screen.get_default() is None:
            self.skipTest("no display for native menu widgets")
        panel = QuickPanel()
        panel.config = create_default_panel()
        page_id = panel_page(panel.config)["id"]
        item = {"id": "test", "type": "url", "label": "Test", "target": "https://example.com"}
        panel_slots(panel.config)[0] = item
        menus = []
        try:
            with mock.patch.object(panel, "_copy_slot") as copy_slot:
                menu = panel._build_item_menu(0, item, page_id)
                menus.append(menu)
                actions = [entry for entry in menu.get_children()
                           if not isinstance(entry, Gtk.SeparatorMenuItem)]
                self.assertEqual([entry.get_accessible().get_name() for entry in actions],
                                 ["编辑", "复制", "剪切", "删除"])
                actions[1].activate()
                actions[2].activate()
                self.assertEqual(copy_slot.call_args_list, [
                    mock.call(0, page_id, False), mock.call(0, page_id, True)])
            panel._clipboard = {"mode": "copy"}
            menu = panel._build_item_menu(0, item, page_id)
            menus.append(menu)
            actions = [entry for entry in menu.get_children()
                       if not isinstance(entry, Gtk.SeparatorMenuItem)]
            self.assertEqual([entry.get_accessible().get_name() for entry in actions],
                             ["编辑", "复制", "剪切", "粘贴", "删除"])
            self.assertTrue(actions[-1].get_style_context().has_class("panel-menu-delete"))
        finally:
            for menu in menus:
                menu.destroy()
            panel.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
