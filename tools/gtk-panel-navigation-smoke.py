#!/usr/bin/env python3
"""Exercise direct page navigation on a disposable X11 display."""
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
    with tempfile.TemporaryDirectory(prefix='crossgestures-page-navigation-') as temporary:
        os.environ['XDG_CONFIG_HOME'] = temporary
        os.environ['XDG_CACHE_HOME'] = temporary
        os.environ['GSETTINGS_BACKEND'] = 'memory'
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linux'))
        from wgestures import panel_ui
        from gi.repository import Gdk, Gtk
        from wgestures.panel import PanelStore
        from Xlib import X, display
        from Xlib.ext import xtest
        connection = display.Display()
        scale, skin = [100], ['frost']
        panel = panel_ui.QuickPanel(get_scale=lambda: scale[0], get_skin=lambda: skin[0])
        panel.store = PanelStore()
        checks = []

        def pump():
            until = time.monotonic() + .15
            while time.monotonic() < until:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                time.sleep(.005)

        def click(widget):
            left, top = panel.get_position()
            x, y = widget.translate_coordinates(panel, 0, 0)
            xtest.fake_input(connection, X.MotionNotify,
                            x=left + x + widget.get_allocated_width() // 2,
                            y=top + y + widget.get_allocated_height() // 2)
            xtest.fake_input(connection, X.ButtonPress, 1)
            connection.sync()
            pump()
            xtest.fake_input(connection, X.ButtonRelease, 1)
            connection.sync()
            pump()

        def seed(count, current):
            config = {'schemaVersion': 2, 'activePageId': 'p-' + str(current),
                      'pages': [{'id': 'p-' + str(n), 'name': '第 %s 页' % n,
                                 'slots': [None] * 16} for n in range(1, count + 1)]}
            panel._refresh_saved_panel(panel.store.update(lambda latest: latest.update(config)))
            panel.show_at(600, 400)
            pump()

        def selected(number):
            assert panel.config['activePageId'] == 'p-' + str(number)
            assert panel.store.load()['config']['activePageId'] == 'p-' + str(number)
            buttons = [b for b in panel._page_numbers if b.get_style_context().has_class('current-page')]
            assert len(buttons) == 1 and buttons[0].get_label() == str(number)

        def screenshot(name):
            width, height = panel.get_size()
            Gdk.pixbuf_get_from_window(panel.get_window(), 0, 0, width, height).savev(
                str(output / (name + '.png')), 'png', [], [])

        try:
            seed(100, 50)
            assert [b.get_label() for b in panel._page_numbers] == ['1', '50', '100']
            click(panel._page_numbers[-1]); selected(100)
            click(panel._page_numbers[0]); selected(1)
            assert not panel._page_previous.get_sensitive()
            click(panel._page_numbers[-1]); selected(100)
            assert not panel._page_next.get_sensitive()
            screenshot('hundred-pages')
            checks.append('native-click-endpoints-and-persistence')
            panel._editing = True
            panel._select_page('p-1')
            selected(100)
            panel._editing = False
            checks.append('editor-guard')
            seed(5, 3)
            for percent in (50, 100, 200):
                scale[0] = percent
                panel.refresh_layout(); pump()
                width, height = panel.get_size()
                right = 0
                buttons = [panel._page_previous] + panel._page_numbers + [
                    panel._page_next, panel._page_add, panel._page_delete]
                for button in buttons:
                    x, y = button.translate_coordinates(panel, 0, 0)
                    bw, bh = button.get_allocated_width(), button.get_allocated_height()
                    assert x >= right and x + bw <= width and y + bh <= height
                    right = x + bw
                click(panel._page_numbers[4]); selected(5)
                click(panel._page_numbers[2]); selected(3)
                screenshot('five-pages-%s' % percent)
                checks.append('five-pages-fit-and-click-%s' % percent)
            scale[0] = 100
            for name in ('frost', 'graphite', 'navy', 'cream', 'celadon', 'violet'):
                skin[0] = name
                panel.refresh_layout(); pump()
                screenshot('skin-' + name)
            checks.append('six-skins')
            click(panel._page_add)
            assert len(panel.config['pages']) == 6
            assert panel.config['activePageId'] == panel.config['pages'][-1]['id']
            checks.append('native-add-page')
            (output / 'report.json').write_text(json.dumps({'passed': True, 'checks': checks}, indent=2) + '\n')
            print(json.dumps({'passed': True, 'checks': len(checks)}))
        finally:
            panel.destroy()
            connection.close()


if __name__ == '__main__':
    main()
