#!/usr/bin/env python3
"""Exercise native GTK DND and clipboard keys on an isolated X11 display."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="crossgestures-gtk-transfer-") as temporary:
        os.environ["XDG_CONFIG_HOME"] = temporary
        os.environ["XDG_CACHE_HOME"] = temporary
        os.environ["GSETTINGS_BACKEND"] = "memory"
        os.environ["GDK_BACKEND"] = "x11"
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "linux"))
        from wgestures import panel_ui
        from wgestures.panel import PanelStore, panel_page, panel_slots, add_panel_page, select_panel_page
        from gi.repository import Gdk, GLib, Gtk
        from Xlib import X, XK, display
        from Xlib.ext import xtest

        connection = display.Display()
        panel_ui._ensure_favicon = lambda *_args: None
        launches = []
        panel_ui.launch_panel_item = launches.append
        percent = [100]
        panel = panel_ui.QuickPanel(get_scale=lambda: percent[0])
        panel.store = PanelStore()
        config = panel.store.load()["config"]
        first = panel_page(config)["id"]
        item = {"id": "full", "type": "application", "label": "完整快捷项",
                "target": "/usr/bin/true", "arguments": '--label "中文 参数"',
                "workingDirectory": temporary, "description": "完整描述",
                "activateIfRunning": True, "runAsAdministrator": True}
        other = {"id": "other", "type": "url", "label": "网页", "target": "https://example.com/",
                 "browser": "firefox.desktop", "description": "指定浏览器"}
        panel_slots(config)[0], panel_slots(config)[1] = item, other
        second = add_panel_page(config)["id"]
        select_panel_page(config, first)
        panel.store.save(config)
        checks = []

        def pump(seconds=.12):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                while Gtk.events_pending(): Gtk.main_iteration()
                time.sleep(.002)

        def point(widget):
            left, top = panel.get_position()
            x, y = widget.translate_coordinates(panel, 0, 0)
            return left + x + widget.get_allocated_width() // 2, top + y + widget.get_allocated_height() // 2

        def tile(index):
            return panel._grid.get_child_at(index % 4, index // 4)

        def motion(x, y):
            xtest.fake_input(connection, X.MotionNotify, x=int(x), y=int(y))
            connection.sync()
            pump(.035)

        def button(pressed):
            xtest.fake_input(connection, X.ButtonPress if pressed else X.ButtonRelease, 1)
            connection.sync()
            pump(.07)

        def keys(name, control=False):
            code = connection.keysym_to_keycode(XK.string_to_keysym(name))
            ctrl = connection.keysym_to_keycode(XK.string_to_keysym("Control_L"))
            if control: xtest.fake_input(connection, X.KeyPress, ctrl)
            xtest.fake_input(connection, X.KeyPress, code)
            xtest.fake_input(connection, X.KeyRelease, code)
            if control: xtest.fake_input(connection, X.KeyRelease, ctrl)
            connection.sync()
            pump()

        def drag(source, target=None, cancel=False):
            start = point(tile(source))
            finish = point(tile(target)) if target is not None else (20, 20)
            motion(*start)
            button(True)
            for step in range(1, 11):
                motion(start[0] + (finish[0] - start[0]) * step / 10,
                       start[1] + (finish[1] - start[1]) * step / 10)
            assert panel._dragging, "Native pointer movement did not start a GTK drag"
            assert panel.get_visible(), "Panel closed during drag"
            if cancel: keys("Escape")
            button(False)
            pump(.3)
            assert not panel._dragging, "GTK drag did not terminate"
            assert not launches, "Dragging launched a shortcut"

        def select(index):
            tile(index).grab_focus()
            panel._focus_keyboard()
            pump()
            assert panel._selected_slot == (panel_page(panel.config)["id"], index), "Keyboard focus did not select tile"

        def screenshot(name):
            pump()
            width, height = panel.get_size()
            Gdk.pixbuf_get_from_window(panel.get_window(), 0, 0, width, height).savev(
                str(output / name), "png", [], [])

        try:
            panel.show_at(600, 400)
            pump()
            drag(0, 2)
            saved = panel.store.load()["config"]
            assert panel_slots(saved, first)[0] is None and panel_slots(saved, first)[2] == item
            drag(2, 1)
            saved = panel.store.load()["config"]
            assert panel_slots(saved, first)[1] == item and panel_slots(saved, first)[2] == other
            checks.append("native-move-and-swap")
            before = Path(panel.store.path).read_bytes()
            drag(1, 3, cancel=True)
            assert Path(panel.store.path).read_bytes() == before
            assert panel.get_visible(), "Escape drag cancellation closed panel"
            drag(1, None)
            assert Path(panel.store.path).read_bytes() == before
            checks.append("escape-and-outside-cancel")
            for scale in (50, 200):
                percent[0] = scale
                panel.refresh_layout()
                pump()
                drag(1, 3)
                drag(3, 1)
                assert panel_slots(panel.store.load()["config"], first)[1] == item
            checks.append("native-drag-at-50-and-200-percent")
            percent[0] = 100
            panel.refresh_layout()
            pump()
            select(1)
            keys("c", True)
            assert panel._clipboard["mode"] == "copy"
            panel._page_next.clicked()
            pump()
            select(0)
            keys("v", True)
            copied = panel_slots(panel.store.load()["config"], second)[0]
            assert copied["id"] != item["id"] and dict(copied, id=item["id"]) == item
            checks.append("native-copy-paste-across-pages")
            select(0)
            keys("x", True)
            assert tile(0).get_opacity() < .5
            screenshot("cut-second-page.png")
            panel.close_panel()
            panel.show_at(600, 400)
            pump()
            panel._page_previous.clicked()
            pump()
            select(0)
            keys("v", True)
            saved = panel.store.load()["config"]
            assert panel_slots(saved, second)[0] is None and panel_slots(saved, first)[0] == copied
            assert panel._clipboard is None
            checks.append("native-cut-paste-after-reopen")
            # Offer only URI data, like an external file manager. The panel
            # must negotiate COPY even when the source also permits MOVE.
            dropped = Path(temporary) / "external.txt"
            dropped.write_text("external drag fixture\n")
            uri_source = tile(2)
            uri_source.drag_source_set(Gdk.ModifierType.BUTTON1_MASK,
                [Gtk.TargetEntry.new("text/uri-list", 0, 0)], Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
            uri_source.connect("drag-data-get", lambda _w, _c, selection, _i, _t:
                selection.set_uris([dropped.as_uri()]))
            uri_actions = []
            uri_source.connect("drag-end", lambda _w, context: uri_actions.append(context.get_selected_action()))
            drag(2, 3)
            saved = panel.store.load()["config"]
            assert panel_slots(saved, first)[2] == other and panel_slots(saved, first)[3]["target"] == str(dropped)
            assert uri_actions == [Gdk.DragAction.COPY] and dropped.exists()
            checks.append("native-external-uri-copy")
            select(1)
            keys("Return")
            pump(.3)
            assert launches == [item] and not panel.get_visible(), "Keyboard activation remained suppressed after drag"
            checks.append("keyboard-activation-after-drag")
            panel.show_at(600, 400)
            pump()
            # A fresh ordinary click after a drag must still launch exactly once.
            motion(*point(tile(1)))
            button(True)
            button(False)
            assert launches == [item, item] and not panel.get_visible()
            checks.append("ordinary-click-after-drag")
            report = {"passed": True, "nativeXTest": True, "checks": checks,
                      "configurationIsolated": True, "launchedTestItems": len(launches)}
            (output / "native-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
            print(json.dumps(report, ensure_ascii=False))
            return 0
        finally:
            panel.destroy()
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
