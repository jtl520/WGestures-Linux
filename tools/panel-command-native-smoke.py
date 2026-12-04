#!/usr/bin/env python3
"""Exercise command editors and Ptyxis using a private Xvfb and session bus."""
import argparse
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time


def worker(output, sandbox, unit=False):
    assert os.environ.get('CROSSGESTURES_COMMAND_PRIVATE_TEST') == '1'
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'linux'))
    from wgestures import panel_ui
    from gi.repository import Gdk, GLib, Gtk
    from Xlib import X, XK, display
    from Xlib.ext import xtest
    from wgestures.panel import PanelStore, panel_slots
    from wgestures.panel_command import launch_panel_command

    if unit:
        with (output / 'panel-tests.log').open('w') as log:
            result = subprocess.run([sys.executable, '-m', 'unittest', 'discover',
                '-s', str(root / 'linux/tests'), '-p', 'test_panel*.py', '-v'],
                cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=45)
        assert result.returncode == 0, 'Panel unit tests failed; see panel-tests.log'
        with (output / 'menu-native.log').open('w') as log:
            result = subprocess.run([sys.executable, str(root / 'tools/gtk-panel-menu-smoke.py'),
                '--output', str(output / 'menu')], cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=45)
        assert result.returncode == 0, 'Native menu tests failed; see menu-native.log'
        return

    fixture = sandbox / 'fixtures'
    fixture.mkdir()
    script = fixture / "中文 ' \" $(touch INJECTED) `touch BACKTICK` ; & %!.py"
    script.write_text('import json,os,sys\nfrom pathlib import Path\n'
                      'Path("marker.json").write_text(json.dumps({"cwd":os.getcwd(),'
                      '"file":__file__,"args":sys.argv[1:]}))\nprint("CrossGestures command completed")\n')
    connection = display.Display()
    checks = []

    def pump(seconds=.08):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            while Gtk.events_pending(): Gtk.main_iteration_do(False)
            time.sleep(.005)

    def wait(predicate, message, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate(): return
            pump()
        windows = []
        for window in connection.screen().root.query_tree().children:
            try:
                windows.append({'id': window.id, 'class': window.get_wm_class(),
                                'title': window.get_wm_name(), 'mapped': window.get_attributes().map_state})
            except Exception: pass
        (output / 'failure-state.json').write_text(json.dumps({'message': message, 'windows': windows,
            'markerPresent': (fixture / 'marker.json').exists()}, ensure_ascii=False, indent=2))
        Gdk.pixbuf_get_from_window(Gdk.get_default_root_window(), 0, 0, 1280, 900).savev(
            str(output / 'failure-screen.png'), 'png', [], [])
        raise AssertionError(message)

    def click(widget):
        top = widget.get_toplevel()
        left, upper = top.get_position()
        x, y = widget.translate_coordinates(top, 0, 0)
        xtest.fake_input(connection, X.MotionNotify,
            x=left + x + widget.get_allocated_width() // 2,
            y=upper + y + widget.get_allocated_height() // 2)
        xtest.fake_input(connection, X.ButtonPress, 1)
        xtest.fake_input(connection, X.ButtonRelease, 1)
        connection.sync()
        pump()

    def screenshot(widget, name):
        window = widget.get_window()
        width, height = widget.get_size()
        Gdk.pixbuf_get_from_window(window, 0, 0, width, height).savev(
            str(output / name), 'png', [], [])

    panel_ui._ensure_favicon = lambda *_: None
    panel = panel_ui.QuickPanel()
    panel.store = PanelStore()
    assert Path(panel.store.path).is_relative_to(sandbox)
    built_menus = []
    build_menu = panel._build_item_menu
    def capture_menu(*args):
        menu = build_menu(*args)
        built_menus.append(menu)
        return menu
    panel._build_item_menu = capture_menu
    state = {'editor': False, 'error': None, 'stage': 'initial', 'deadline': time.monotonic() + 15}
    try:
        panel.show_at(500, 400)
        pump()
        click(panel._grid.get_child_at(0, 0))
        wait(lambda: bool(built_menus), 'Empty tile did not open menu')
        menu = built_menus[-1]
        entries = {entry.get_accessible().get_name(): entry for entry in menu.get_children()
                   if not isinstance(entry, Gtk.SeparatorMenuItem)}
        assert list(entries) == ['启动软件', '打开文件', '打开文件夹', '打开网址', '运行命令']
        checks.append('native-empty-menu-command-entry')

        def fill_editor():
            editor = next((window for window in Gtk.Window.list_toplevels()
                           if isinstance(window, panel_ui.PanelItemDialog)), None)
            if editor is None: return GLib.SOURCE_CONTINUE
            try:
                assert time.monotonic() < state['deadline'], 'Timed out editing command'
                if state['stage'] == 'initial':
                    assert editor.type_combo.get_active_id() == 'command'
                    assert editor.keep_terminal_open.get_active()
                    editor.target_entry.set_text('/usr/bin/python3 "{file}" "native argument"')
                    editor.working_entry.set_text(str(fixture))
                    state['stage'] = 'choosing'
                    def open_chooser():
                        editor.command_file_choose.clicked()
                        return GLib.SOURCE_REMOVE
                    GLib.idle_add(open_chooser)
                    return GLib.SOURCE_CONTINUE
                if state['stage'] == 'choosing':
                    chooser = next((window for window in Gtk.Window.list_toplevels()
                                    if isinstance(window, Gtk.FileChooserDialog)), None)
                    if chooser is None: return GLib.SOURCE_CONTINUE
                    if not state.get('selected'):
                        chooser.set_current_folder(str(fixture))
                        chooser.select_filename(str(script))
                        state['selected'] = time.monotonic()
                        return GLib.SOURCE_CONTINUE
                    if chooser.get_filename() != str(script) or time.monotonic() - state['selected'] < .2:
                        return GLib.SOURCE_CONTINUE
                    chooser.response(Gtk.ResponseType.OK)
                    state['stage'], state['paintAfter'] = 'paint', time.monotonic() + .2
                    return GLib.SOURCE_CONTINUE
                if not editor.get_mapped() or time.monotonic() < state['paintAfter']:
                    return GLib.SOURCE_CONTINUE
                assert editor.command_file_entry.get_text() == str(script)
                screenshot(editor, 'gtk-command-editor.png')
                state['editor'] = True
                editor.response(Gtk.ResponseType.OK)
            except Exception as error:
                state['error'] = repr(error)
                for window in Gtk.Window.list_toplevels():
                    if isinstance(window, Gtk.FileChooserDialog): window.response(Gtk.ResponseType.CANCEL)
                editor.response(Gtk.ResponseType.CANCEL)
            return GLib.SOURCE_REMOVE
        source = GLib.timeout_add(30, fill_editor)
        click(entries['运行命令'])
        assert state['error'] is None, state['error']
        assert state['editor']
        item = panel_slots(panel.store.load()['config'])[0]
        assert item['type'] == 'command' and item['commandFile'] == str(script)
        assert item['keepTerminalOpen'] is True
        checks.append('native-command-editor-save-default-hold')
        checks.append('native-command-file-chooser-special-filename')
        panel.close_panel()

        def terminal_windows():
            found = []
            for window in connection.screen().root.query_tree().children:
                try:
                    classes = window.get_wm_class() or ()
                    if any('ptyxis' in value.lower() for value in classes) and window.get_attributes().map_state == X.IsViewable:
                        found.append(window)
                except Exception:
                    pass
            return found

        # Use the production chooser, including xdg-terminal-exec, with only
        # this private bus/display/config visible to the terminal process.
        launch_panel_command(item)
        marker = fixture / 'marker.json'
        wait(lambda: marker.exists() and terminal_windows(), 'Ptyxis did not execute the script')
        evidence = json.loads(marker.read_text())
        assert evidence == {'cwd': str(fixture), 'file': str(script), 'args': ['native argument']}
        assert not (fixture / 'INJECTED').exists() and not (fixture / 'BACKTICK').exists()
        checks.append('real-ptyxis-file-quoting-and-working-directory')
        pump(.6)
        assert terminal_windows(), 'Default hold closed the terminal'
        Gdk.pixbuf_get_from_window(Gdk.get_default_root_window(), 0, 0, 1280, 900).savev(
            str(output / 'ptyxis-hold.png'), 'png', [], [])
        checks.append('real-ptyxis-remains-open-after-child-exits')
        window = terminal_windows()[0]
        window.set_input_focus(X.RevertToParent, X.CurrentTime)
        keycode = connection.keysym_to_keycode(XK.string_to_keysym('Return'))
        xtest.fake_input(connection, X.KeyPress, keycode)
        xtest.fake_input(connection, X.KeyRelease, keycode)
        connection.sync()
        wait(lambda: not terminal_windows(), 'Enter did not close held terminal')
        checks.append('real-ptyxis-enter-closes-held-terminal')

        # Explicitly choose the documented Ptyxis fallback (without the xdg
        # launcher) and verify the no-hold case through the same production code.
        marker.unlink()
        item['keepTerminalOpen'] = False
        launch_panel_command(item, which=lambda name: shutil.which(name) if name == 'ptyxis' else None)
        wait(marker.exists, 'Direct Ptyxis fallback did not execute')
        wait(lambda: not terminal_windows(), 'No-hold command left terminal open')
        checks.append('real-ptyxis-fallback-and-close-option')

        # Exercise the GNOME-facing JSON CLI with actual terminal execution.
        marker.unlink()
        result = subprocess.run([sys.executable, str(root / 'linux/main.py'),
            '--run-panel-command', json.dumps(item, ensure_ascii=False)],
            text=True, capture_output=True, timeout=8)
        assert result.returncode == 0, result.stderr
        wait(marker.exists, 'JSON CLI did not run command')
        wait(lambda: not terminal_windows(), 'CLI command did not close')
        checks.append('real-json-cli-terminal-command')
        (output / 'native-report.json').write_text(json.dumps({
            'passed': True, 'checks': checks, 'terminal': 'Ptyxis',
            'isolatedDisplay': os.environ['DISPLAY'], 'privateSessionBus': True,
            'ptyxisWithoutSystemdUserScope': True,
            'hostConfigurationModified': False, 'executionEvidence': evidence}, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'passed': True, 'checks': len(checks)}, ensure_ascii=False))
    finally:
        panel.destroy()
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--worker', type=Path)
    parser.add_argument('--unit', action='store_true')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if args.worker:
        worker(output, args.worker, args.unit)
        return
    xvfb = shutil.which('Xvfb') or '/tmp/crossgestures-panel-default-xvfb/root/usr/bin/Xvfb'
    with tempfile.TemporaryDirectory(prefix='crossgestures-command-native-') as temporary:
        sandbox = Path(temporary)
        for name in ('home', 'config', 'cache', 'data', 'runtime'):
            (sandbox / name).mkdir(mode=0o700)
        # This private runtime has no systemd user manager. Ptyxis natively
        # skips its optional systemd scope wrapper when systemd-run is absent;
        # expose the real installed tools through a test-only search directory.
        # Neither the terminal nor its agent/child command is mocked.
        test_bin = sandbox / 'bin'
        test_bin.mkdir()
        for executable in Path('/usr/bin').iterdir():
            if executable.name != 'systemd-run' and executable.is_file():
                (test_bin / executable.name).symlink_to(executable)
        read_fd, write_fd = os.pipe()
        with (output / 'xvfb.log').open('w') as log:
            server = subprocess.Popen([xvfb, '-displayfd', str(write_fd), '-screen', '0',
                '1280x900x24', '-nolisten', 'tcp'], pass_fds=(write_fd,), stdout=log, stderr=log)
        os.close(write_fd)
        try:
            ready, _, _ = select.select([read_fd], [], [], 10)
            if not ready: raise RuntimeError('Xvfb did not start')
            display = os.read(read_fd, 32).decode().strip()
            if not display: raise RuntimeError('Xvfb failed; see xvfb.log')
            env = dict(os.environ, HOME=str(sandbox / 'home'), XDG_CONFIG_HOME=str(sandbox / 'config'),
                       XDG_CACHE_HOME=str(sandbox / 'cache'), XDG_DATA_HOME=str(sandbox / 'data'),
                       XDG_RUNTIME_DIR=str(sandbox / 'runtime'), DISPLAY=':' + display,
                       GDK_BACKEND='x11', GSK_RENDERER='cairo', GSETTINGS_BACKEND='memory',
                       XDG_CURRENT_DESKTOP='GNOME', CROSSGESTURES_COMMAND_PRIVATE_TEST='1',
                       GTK_A11Y='none', NO_AT_BRIDGE='1', PATH=str(test_bin))
            for key in ('DBUS_SESSION_BUS_ADDRESS', 'DBUS_STARTER_ADDRESS', 'DBUS_STARTER_BUS_TYPE',
                        'WAYLAND_DISPLAY', 'XDG_SESSION_ID', 'AT_SPI_BUS_ADDRESS', 'SESSION_MANAGER'):
                env.pop(key, None)
            with (output / 'native.log').open('w') as log:
                result = subprocess.run(['dbus-run-session', '--', sys.executable, str(Path(__file__).resolve()),
                    '--worker', str(sandbox), '--output', str(output)] + (['--unit'] if args.unit else []), env=env,
                    stdout=log, stderr=subprocess.STDOUT, timeout=100)
            print(json.dumps({'exitCode': result.returncode, 'log': str(output / 'native.log')}))
            if result.returncode: raise SystemExit(result.returncode)
        finally:
            os.close(read_fd)
            server.terminate()
            server.wait(timeout=5)


if __name__ == '__main__':
    main()
