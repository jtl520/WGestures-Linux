#!/usr/bin/env python3
"""Check compact item menus using real GTK/X11 input on a disposable display."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='crossgestures-gtk-menu-') as temporary:
        os.environ['XDG_CONFIG_HOME'] = temporary
        os.environ['XDG_CACHE_HOME'] = temporary
        os.environ['GSETTINGS_BACKEND'] = 'memory'
        os.environ['GDK_BACKEND'] = 'x11'
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linux'))
        from wgestures import panel_ui
        from wgestures.panel import PanelStore, panel_page, panel_slots
        from gi.repository import Gdk, Gtk
        from Xlib import X, XK, display
        from Xlib.ext import xtest

        connection = display.Display()
        scale, skin = [100], ['frost']
        panel_ui._ensure_favicon = lambda *_args: None
        launched = []
        panel_ui.launch_panel_item = launched.append
        panel = panel_ui.QuickPanel(get_scale=lambda: scale[0], get_skin=lambda: skin[0])
        panel.store = PanelStore()
        config = panel.store.load()['config']
        item = {'id': 'source', 'type': 'application', 'label': '终端',
                'target': '/usr/bin/true', 'arguments': '--test',
                'description': '菜单测试'}
        panel_slots(config)[0] = item
        panel.store.save(config)
        checks, dimensions, menus = [], [], []
        build_menu = panel._build_item_menu

        def capture_menu(*args):
            menu = build_menu(*args)
            menus.append(menu)
            return menu
        panel._build_item_menu = capture_menu

        def pump(seconds=.12):
            until = time.monotonic() + seconds
            while time.monotonic() < until:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                time.sleep(.003)

        def click(widget, button=1):
            top = widget.get_toplevel()
            left, upper = top.get_position()
            x, y = widget.translate_coordinates(top, 0, 0)
            xtest.fake_input(connection, X.MotionNotify,
                            x=left+x+widget.get_allocated_width()//2,
                            y=upper+y+widget.get_allocated_height()//2)
            xtest.fake_input(connection, X.ButtonPress, button)
            connection.sync(); pump(.05)
            xtest.fake_input(connection, X.ButtonRelease, button)
            connection.sync(); pump()

        def key(name):
            code = connection.keysym_to_keycode(XK.string_to_keysym(name))
            xtest.fake_input(connection, X.KeyPress, code)
            xtest.fake_input(connection, X.KeyRelease, code)
            connection.sync(); pump()

        def show():
            panel.show_at(700, 420)
            pump()

        def tile(index):
            return panel._grid.get_child_at(index % 4, index // 4)

        def open_menu(index, button=3):
            show()
            count = len(menus)
            click(tile(index), button)
            assert len(menus) == count + 1, 'native click did not open a menu'
            assert menus[-1].get_visible()
            return menus[-1]

        def entries(menu):
            return {entry.get_accessible().get_name(): entry for entry in menu.get_children()
                    if not isinstance(entry, Gtk.SeparatorMenuItem)}

        def inspect(menu, name):
            color = menu.get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
            assert [round(c*255) for c in (color.red, color.green, color.blue)] == [48,55,65]
            assert abs(color.alpha - 1) < .001
            expected_width = round(198 * panel._layout_factor)
            assert abs(menu.get_allocated_width() - expected_width) <= 2, (
                name, menu.get_allocated_width(), expected_width)
            for entry in entries(menu).values():
                icon, label = entry.get_child().get_children()
                assert icon.get_pixel_size() == round(18 * panel._layout_factor)
                width, height = label.get_layout().get_pixel_size()
                assert width <= label.get_allocated_width(), (name, label.get_text(), 'width')
                assert height <= label.get_allocated_height(), (name, label.get_text(), 'height')
                assert abs(entry.get_allocated_height() - round(32 * panel._layout_factor)) <= 2
            window = menu.get_toplevel().get_window()
            x, y = menu.translate_coordinates(menu.get_toplevel(), 0, 0)
            width, height = menu.get_allocated_width(), menu.get_allocated_height()
            Gdk.pixbuf_get_from_window(window, x, y, width, height).savev(
                str(output / (name + '.png')), 'png', [], [])
            dimensions.append({'name': name, 'width': width, 'height': height})

        try:
            for percent in (50, 100, 200):
                scale[0] = percent
                panel._clipboard = None
                menu = open_menu(0)
                assert list(entries(menu)) == ['编辑', '复制', '剪切', '删除']
                inspect(menu, 'filled-' + str(percent))
                key('Escape')
                assert not panel.get_visible() and not menu.get_visible()
                assert not panel.editing
                menu = open_menu(1, 1)
                assert list(entries(menu)) == ['启动软件', '打开文件', '打开文件夹', '打开网址', '运行命令']
                inspect(menu, 'empty-' + str(percent))
                key('Escape')
                checks.append('native-open-escape-layout-' + str(percent))
            scale[0] = 100
            for name in ('frost', 'graphite', 'navy', 'cream', 'celadon', 'violet'):
                skin[0] = name
                menu = open_menu(0)
                inspect(menu, 'skin-' + name)
                key('Escape')
            checks.append('graphite-menu-on-six-panel-skins')
            menu = open_menu(0)
            click(entries(menu)['复制'])
            assert panel._clipboard['mode'] == 'copy' and panel.get_visible()
            menu = open_menu(1, 1)
            assert list(entries(menu))[-1] == '粘贴'
            inspect(menu, 'empty-with-paste')
            key('End'); key('Return')
            pasted = panel_slots(panel.store.load()['config'])[1]
            assert pasted['target'] == item['target'] and pasted['id'] != item['id']
            assert pasted['arguments'] == item['arguments']
            checks.append('native-copy-and-keyboard-paste')
            menu = open_menu(0)
            inspect(menu, 'filled-with-paste')
            click(entries(menu)['剪切'])
            assert panel._clipboard['mode'] == 'cut'
            menu = open_menu(2, 1)
            click(entries(menu)['粘贴'])
            slots = panel_slots(panel.store.load()['config'])
            assert slots[0] is None and slots[2]['id'] == item['id']
            assert panel._clipboard is None
            checks.append('native-cut-and-paste')
            menu = open_menu(2)
            click(entries(menu)['删除'])
            assert panel_slots(panel.store.load()['config'])[2] is None
            checks.append('native-delete')
            show(); click(tile(1))
            assert len(launched) == 1 and launched[0]['target'] == item['target']
            assert not panel.get_visible()
            checks.append('populated-left-click-still-launches')
            (output / 'report.json').write_text(json.dumps(
                {'passed': True, 'checks': checks, 'dimensions': dimensions}, indent=2) + '\n')
            print(json.dumps({'passed': True, 'checks': len(checks), 'screenshots': len(dimensions)}))
        finally:
            for menu in menus:
                menu.destroy()
            panel.destroy()
            connection.close()


if __name__ == '__main__':
    main()
