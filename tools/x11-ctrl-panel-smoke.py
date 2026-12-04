#!/usr/bin/env python3
"""Exercise XI2 Ctrl observation and GTK toggling on an isolated Xvfb display.

Xvfb has no physical keyboard. First verify that production rejects XTEST;
then explicitly designate its two XTEST devices as the hardware test fixture.
All remaining key/button events still traverse X11 and the production XI2
decoder; no events are fed straight into the Ctrl state machine.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    assert os.environ.get('CROSSGESTURES_ISOLATED_X11_TEST') == '1', 'Use a private Xvfb display'
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'linux'))
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    gi.require_version('GdkX11', '3.0')
    from gi.repository import Gdk, GdkX11, GLib, Gtk
    from Xlib import X, XK, display
    from Xlib.ext import xinput, xtest
    from wgestures.x11_backend import X11Backend
    from wgestures.x11_ctrl import X11CtrlObserver

    backend = X11Backend()
    injector = display.Display()
    target = Gtk.Window(title='CrossGestures Ctrl input fixture')
    entry = Gtk.Entry()
    entry.set_text('CrossGestures clipboard')
    target.add(entry)
    target.set_default_size(420, 80)
    target.move(40, 40)
    target.show_all()
    backend.settings.set('trigger-buttons', [])
    backend.settings.set('middle-panel-enabled', False)
    backend.settings.set('ctrl-panel-enabled', True)
    checks = []
    observer = None

    def pump(seconds=.08):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if backend.display.pending_events():
                backend._drain_events()
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(.002)

    def focus_target():
        backend.panel.close_panel()
        pump()
        entry.grab_focus()
        xid = GdkX11.X11Window.get_xid(target.get_window())
        injector.create_resource_object('window', xid).set_input_focus(X.RevertToParent, X.CurrentTime)
        injector.sync()
        pump()

    def key(name, down):
        code = injector.keysym_to_keycode(XK.string_to_keysym(name))
        assert code, name
        xtest.fake_input(injector, X.KeyPress if down else X.KeyRelease, code)
        injector.sync()
        pump(.025)

    def tap(name='Control_L', hold=.04):
        key(name, True)
        pump(hold)
        key(name, False)
        pump(.12)

    def combo(names):
        for name in names:
            key(name, True)
        for name in reversed(names):
            key(name, False)
        pump()

    def button(number, down):
        xtest.fake_input(injector, X.ButtonPress if down else X.ButtonRelease, number)
        injector.sync()
        pump(.025)

    def queue_taps(count=1):
        control = injector.keysym_to_keycode(XK.string_to_keysym('Control_L'))
        for _ in range(count):
            xtest.fake_input(injector, X.KeyPress, control)
            xtest.fake_input(injector, X.KeyRelease, control)
        injector.sync()
        backend.display.sync()

    def assert_fresh_toggle(label):
        tap()
        assert backend.panel.get_visible(), label + ': first fresh tap did not open'
        tap()
        no_panel(label)

    def no_panel(label):
        assert not backend.panel.get_visible(), label
        checks.append(label)

    def screenshot(name):
        root = Gdk.get_default_root_window()
        pixbuf = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
        pixbuf.savev(str(output / name), 'png', [], [])

    try:
        focus_target()
        # Warm the Xvfb keymap before observing MappingNotify.
        tap('Shift_L')
        observer = X11CtrlObserver(backend.display, backend._ctrl_panel_allowed, backend._queue_ctrl_panel)
        backend._ctrl_observer = observer
        tap()
        no_panel('production-excludes-xtest-injected-ctrl')
        fixture_sources = set(observer.ignored_sources)
        assert fixture_sources
        observer.ignored_sources.difference_update(fixture_sources)
        observer.synchronize()

        tap()
        assert backend.panel.get_visible(), 'Left Ctrl did not open native GTK panel'
        screenshot('ctrl-open-panel.png')
        tap('Control_R')
        assert not backend.panel.get_visible(), 'Right Ctrl did not toggle the panel closed'
        checks.append('native-left-open-right-close')
        focus_target()
        tap('Control_R')
        assert backend.panel.get_visible(), 'Right Ctrl did not open the panel'
        tap()
        no_panel('native-right-open-left-close')

        # Drain two complete native taps without giving the UI an idle turn.
        # The pair must cancel by parity rather than becoming one stale toggle.
        queue_taps(2)
        backend._drain_events()
        assert backend._ctrl_panel_count == 2, 'Two native taps were not queued'
        pump()
        no_panel('queued-double-tap-preserves-hidden-state')

        focus_target()
        entry.set_text('CrossGestures clipboard')
        entry.select_region(0, -1)
        combo(['Control_L', 'c'])
        no_panel('ctrl-c-does-not-open-panel')
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        assert clipboard.wait_for_text() == 'CrossGestures clipboard', 'Ctrl+C did not reach the application'
        entry.set_text('')
        combo(['Control_L', 'v'])
        assert entry.get_text() == 'CrossGestures clipboard', 'Ctrl+V did not reach the application'
        no_panel('ctrl-v-reaches-application')
        for keys, label in [(['Shift_L','Control_L'], 'shift-before-ctrl'),
                            (['Control_L','Alt_R'], 'ctrl-altgr'),
                            (['Control_L','Control_R'], 'dual-ctrl'),
                            (['c','Control_L'], 'existing-letter-before-ctrl')]:
            combo(keys)
            no_panel(label)
        tap(hold=.46)
        no_panel('long-held-ctrl')

        xtest.fake_input(injector, X.MotionNotify, x=90, y=70)
        injector.sync()
        for number, label in [(1, 'ctrl-click'), (4, 'ctrl-wheel')]:
            key('Control_L', True)
            button(number, True)
            button(number, False)
            key('Control_L', False)
            no_panel(label)
        button(1, True)
        tap()
        button(1, False)
        no_panel('mouse-held-before-ctrl')
        key('Control_L', True)
        observer.synchronize()
        key('Control_L', False)
        no_panel('startup-with-ctrl-already-held')
        button(8, True)
        observer.synchronize()
        tap()
        button(8, False)
        no_panel('startup-with-side-button-held')

        for name, value in [('paused', True), ('enabled', False), ('ctrl-panel-enabled', False)]:
            backend.settings.set(name, value)
            pump()
            tap()
            no_panel('setting-' + name)
            backend.settings.set(name, not value)
            pump()
        key('Control_L', True)
        backend.settings.set('ctrl-panel-enabled', False)
        pump()
        backend.settings.set('ctrl-panel-enabled', True)
        pump()
        key('Control_L', False)
        no_panel('setting-change-while-ctrl-held')
        backend._screen_saver_changed(None, None, None, None, None, GLib.Variant('(b)', (True,)))
        tap()
        no_panel('screen-lock-guard')
        backend._screen_saver_changed(None, None, None, None, None, GLib.Variant('(b)', (False,)))
        backend._prepare_for_sleep(None, None, None, None, None, GLib.Variant('(b)', (True,)))
        tap()
        no_panel('sleep-guard')
        backend._prepare_for_sleep(None, None, None, None, None, GLib.Variant('(b)', (False,)))

        for name, value in [('paused', True), ('enabled', False), ('ctrl-panel-enabled', False)]:
            backend.settings.set(name, value)
            pump()
            queue_taps()
            backend.settings.set(name, not value)
            # Force the settings handler before reading native X11 input. The
            # actual GSettings callback may run as well: both boundaries matter.
            backend._settings_changed()
            pump()
            no_panel('buffered-disabled-tap-rejected-' + name)
            assert_fresh_toggle('first-fresh-toggle-after-' + name)

        for callback, label in [(backend._screen_saver_changed, 'lock'),
                                (backend._prepare_for_sleep, 'sleep')]:
            callback(None, None, None, None, None, GLib.Variant('(b)', (True,)))
            pump()
            queue_taps()
            callback(None, None, None, None, None, GLib.Variant('(b)', (False,)))
            pump()
            no_panel('buffered-inactive-tap-rejected-' + label)
            assert_fresh_toggle('first-fresh-toggle-after-' + label)

        def settings_cycle():
            backend.settings.set('ctrl-panel-enabled', False)
            backend._settings_changed()
            backend.settings.set('ctrl-panel-enabled', True)
            backend._settings_changed()

        def session_cycle(callback):
            callback(None, None, None, None, None, GLib.Variant('(b)', (True,)))
            callback(None, None, None, None, None, GLib.Variant('(b)', (False,)))

        for reset, label in [(backend.cancel, 'cancel'), (settings_cycle, 'settings'),
                (lambda: session_cycle(backend._screen_saver_changed), 'lock'),
                (lambda: session_cycle(backend._prepare_for_sleep), 'sleep')]:
            pump()
            queue_taps()
            backend._drain_events()
            assert backend._ctrl_panel_count == 1, label + ': missing queued toggle'
            reset()
            assert backend._ctrl_panel_count == 0 and backend._ctrl_panel_source is None, label
            pump()
            no_panel('queued-toggle-cleared-by-' + label)
        assert_fresh_toggle('normal-toggle-after-queue-cancellation')

        focus_target()
        click_events = []
        press_handler = entry.connect('button-press-event', lambda *_: click_events.append('press') or False)
        release_handler = entry.connect('button-release-event', lambda *_: click_events.append('release') or False)
        queue_taps()
        xtest.fake_input(injector, X.MotionNotify, x=90, y=70)
        xtest.fake_input(injector, X.ButtonPress, 1)
        xtest.fake_input(injector, X.ButtonRelease, 1)
        injector.sync()
        observer.synchronize()
        pump()
        entry.disconnect(press_handler)
        entry.disconnect(release_handler)
        assert click_events == ['press', 'release'], click_events
        no_panel('old-input-boundary-preserves-application-click')

        focus_target()
        tap()
        assert backend.panel.get_visible()
        tile = backend.panel._grid.get_child_at(0, 0)
        x, y = tile.translate_coordinates(backend.panel, 0, 0)
        left, top = backend.panel.get_position()
        xtest.fake_input(injector, X.MotionNotify, x=left+x+tile.get_allocated_width()//2,
                        y=top+y+tile.get_allocated_height()//2)
        injector.sync()
        button(3, True)
        button(3, False)
        pump()
        assert backend.panel.editing, 'Native item menu did not enter the protected state'
        tap()
        assert backend.panel.get_visible() and backend.panel.editing, 'Ctrl interrupted the menu'
        checks.append('native-menu-protected')
        tap('Escape')
        pump()
        focus_target()

        # XI2.1 still receives raw input while another X11 client owns a grab.
        xid = GdkX11.X11Window.get_xid(target.get_window())
        application = injector.create_resource_object('window', xid)
        assert application.grab_keyboard(False, X.GrabModeAsync, X.GrabModeAsync, X.CurrentTime) == X.GrabSuccess
        injector.sync()
        tap()
        assert backend.panel.get_visible(), 'Raw input stopped during another client keyboard grab'
        injector.ungrab_keyboard(X.CurrentTime)
        injector.sync()
        checks.append('raw-events-during-external-keyboard-grab')
        focus_target()
        # Reinstate production filtering and prove synthetic shortcuts stay inert.
        observer.ignored_sources.update(fixture_sources)
        tap()
        no_panel('production-filter-restored')
        report = {'passed': True, 'groups': len(checks), 'checks': checks,
            'nativeX11Events': True, 'nativeGtkPanel': True,
            'physicalHardwareTested': False,
            'fixture': 'Isolated Xvfb XTEST sources explicitly treated as hardware after checking production filtering',
            'productionProfileModified': False}
        (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report))
    except Exception as error:
        (output / 'report.json').write_text(json.dumps({'passed': False, 'checks': checks,
            'error': repr(error)}, indent=2) + '\n')
        screenshot('failure.png')
        raise
    finally:
        for name in ('Control_L', 'Control_R', 'Shift_L', 'Alt_R', 'c', 'v'):
            code = injector.keysym_to_keycode(XK.string_to_keysym(name))
            if code:
                xtest.fake_input(injector, X.KeyRelease, code)
        for number in (1, 3, 4):
            xtest.fake_input(injector, X.ButtonRelease, number)
        injector.ungrab_keyboard(X.CurrentTime)
        injector.sync()
        backend.cleanup()
        target.destroy()
        injector.close()


if __name__ == '__main__':
    main()
