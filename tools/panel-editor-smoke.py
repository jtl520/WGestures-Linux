#!/usr/bin/env python3
"""Drive real GTK panel editors on the current desktop with temporary data."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def worker(runtime, sandbox):
    sys.path.insert(0, str(runtime))
    from wgestures import panel_ui
    from wgestures.panel import PanelStore, add_panel_page, panel_page, panel_slots
    from gi.repository import Gdk, GLib, Gtk

    initialized, _arguments = Gtk.init_check(None)
    if not initialized:
        raise RuntimeError('GTK cannot connect to the current desktop')
    fixture = sandbox / 'fixtures'
    fixture.mkdir()
    document = fixture / 'smoke-document.txt'
    document.write_text('Temporary panel editor smoke test.\n')
    folder = fixture / 'smoke-folder'
    folder.mkdir()
    store = PanelStore()
    if Path(store.path).parent != sandbox / 'config/wgestures':
        raise RuntimeError('Panel configuration is not isolated')
    checks = []

    def children(widget):
        yield widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from children(child)

    def cancel_windows():
        for window in Gtk.Window.list_toplevels():
            if isinstance(window, Gtk.Dialog):
                window.response(Gtk.ResponseType.CANCEL)

    def edit(index, item_type, target=None, cancel=False, page_id=None):
        state = {'chooserRequested': False, 'chooserAccepted': False,
                 'selected': target, 'error': None, 'polling': True,
                 'deadline': time.monotonic() + 10}

        def poll():
            try:
                if time.monotonic() > state['deadline']:
                    raise RuntimeError('Timed out editing ' + item_type)
                windows = [window for window in Gtk.Window.list_toplevels()
                           if window.get_visible() and window.get_mapped()]
                error = next((window for window in windows
                              if isinstance(window, Gtk.MessageDialog)), None)
                if error is not None:
                    raise RuntimeError('Editor displayed an error: ' +
                                       str(error.get_property('text')))
                editor = next((window for window in windows
                               if isinstance(window, panel_ui.PanelItemDialog)), None)
                if editor is None:
                    return GLib.SOURCE_CONTINUE
                if cancel:
                    editor.label_entry.set_text('cancelled edit')
                    editor.target_entry.set_text('https://cancelled.invalid/')
                    editor.response(Gtk.ResponseType.CANCEL)
                    return GLib.SOURCE_CONTINUE
                if item_type == 'application' and not state['chooserAccepted']:
                    chooser = next((window for window in windows
                                    if window.get_title() == '选择软件'), None)
                    if chooser is None:
                        return GLib.SOURCE_CONTINUE
                    view = next(widget for widget in children(chooser)
                                if isinstance(widget, Gtk.TreeView))
                    model = view.get_model()
                    first = model.get_iter_first()
                    if first is None:
                        raise RuntimeError('No installed desktop application is available')
                    view.get_selection().select_iter(first)
                    state['selected'] = model[first][2]
                    chooser.response(Gtk.ResponseType.OK)
                    state['chooserAccepted'] = True
                    return GLib.SOURCE_CONTINUE
                if item_type in ('file', 'folder') and not state['chooserAccepted']:
                    chooser = next((window for window in windows
                                    if isinstance(window, Gtk.FileChooserDialog)), None)
                    if chooser is None:
                        if not state['chooserRequested']:
                            state['chooserRequested'] = True

                            def open_chooser():
                                editor.choose_button.clicked()
                                return GLib.SOURCE_REMOVE

                            # The chooser runs a nested GTK loop; open it from
                            # another source so this poll continues to run.
                            GLib.idle_add(open_chooser)
                        return GLib.SOURCE_CONTINUE
                    if not state.get('selectionRequested'):
                        chooser.set_current_folder(str(Path(target).parent))
                        chooser.select_filename(target)
                        state['selectionRequested'] = True
                        return GLib.SOURCE_CONTINUE
                    if chooser.get_filename() != target:
                        chooser.select_filename(target)
                        return GLib.SOURCE_CONTINUE
                    chooser.response(Gtk.ResponseType.OK)
                    state['chooserAccepted'] = True
                    return GLib.SOURCE_CONTINUE
                if item_type == 'url':
                    editor.target_entry.set_text(target)
                elif editor.target_entry.get_text() != state['selected']:
                    raise RuntimeError('Chooser target did not reach the editor')
                editor.label_entry.set_text('smoke-' + item_type)
                editor.response(Gtk.ResponseType.OK)
                return GLib.SOURCE_CONTINUE
            except Exception as error:
                state['error'] = str(error)
                state['polling'] = False
                cancel_windows()
                return GLib.SOURCE_REMOVE

        source = GLib.timeout_add(150, poll)
        try:
            result = panel_ui.edit_panel_slot(index, initial_type=item_type, page_id=page_id)
        finally:
            if state['polling']:
                GLib.source_remove(source)
        if state['error']:
            raise RuntimeError(state['error'])
        if result != 0:
            raise RuntimeError('Editor returned ' + str(result))
        return state

    try:
        for index, item_type, target in (
                (0, 'application', None),
                (1, 'file', str(document)),
                (2, 'folder', str(folder)),
                (3, 'url', 'https://example.com/panel-smoke')):
            state = edit(index, item_type, target)
            saved = panel_slots(store.load()['config'])[index]
            if saved['type'] != item_type or saved['target'] != state['selected']:
                raise RuntimeError('Saved item did not survive reload: ' + item_type)
            if saved['label'] != 'smoke-' + item_type:
                raise RuntimeError('Editor label was not saved: ' + item_type)
            checks.append({'type': item_type, 'savedAndReloaded': True,
                           'chooserAccepted': state['chooserAccepted'],
                           'target': state['selected']})
        config = store.load()['config']
        first_id = panel_page(config)['id']
        original_slots = list(panel_slots(config))
        second_id = add_panel_page(config)['id']
        store.save(config)
        edit(0, 'url', 'https://example.com/second-page', page_id=second_id)
        saved = store.load()['config']
        if panel_slots(saved, first_id) != original_slots:
            raise RuntimeError('Editing the second page changed the first page')
        if panel_slots(saved, second_id)[0]['target'] != 'https://example.com/second-page':
            raise RuntimeError('Explicit page editor wrote the wrong page')
        checks.append({'explicitPageEditor': True, 'otherPagesPreserved': True})
        before = Path(store.path).read_bytes()
        for index in (3, 4):
            edit(index, 'url', cancel=True)
            if Path(store.path).read_bytes() != before:
                raise RuntimeError('Cancel changed the panel configuration')
        checks.append({'cancelExistingAndNew': True, 'configurationUnchanged': True})
        return {'ok': True, 'runtime': str(runtime),
                'display': Gdk.Display.get_default().get_name(),
                'configurationIsolated': True, 'checks': checks}
    finally:
        for window in Gtk.Window.list_toplevels():
            window.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path,
                        help='Installed Python runtime; default: temporary copy of this checkout')
    parser.add_argument('--output', type=Path, help='Optional JSON verification report')
    parser.add_argument('--timeout', type=float, default=45,
                        help='Maximum total test duration in seconds (default: 45)')
    parser.add_argument('--worker-sandbox', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker_sandbox is not None:
        try:
            report = worker(args.runtime, args.worker_sandbox)
        except Exception as error:
            report = {'ok': False, 'error': str(error)}
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report['ok'] else 1
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    with tempfile.TemporaryDirectory(prefix='crossgestures-panel-editor-') as temporary:
        sandbox = Path(temporary)
        runtime = args.runtime.resolve() if args.runtime else sandbox / 'runtime'
        if args.runtime is None:
            root = Path(__file__).resolve().parents[1]
            shutil.copytree(root / 'linux', runtime,
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
            (runtime / 'defaults').mkdir(exist_ok=True)
            shutil.copy2(root / 'gnome-extension/defaults/panel-skins.json',
                         runtime / 'defaults/panel-skins.json')
        env = dict(os.environ, XDG_CONFIG_HOME=str(sandbox / 'config'),
                   XDG_CACHE_HOME=str(sandbox / 'cache'),
                   XDG_DATA_HOME=str(sandbox / 'data'),
                   GSETTINGS_BACKEND='memory')
        command = [sys.executable, str(Path(__file__).resolve()),
                   '--runtime', str(runtime), '--worker-sandbox', str(sandbox)]
        try:
            result = subprocess.run(command, env=env, capture_output=True,
                                    text=True, timeout=args.timeout)
            if result.stderr:
                print(result.stderr, file=sys.stderr, end='')
            try:
                report = json.loads(result.stdout)
            except ValueError:
                report = {'ok': False, 'error': 'Worker did not return a report',
                          'returncode': result.returncode, 'stdout': result.stdout}
        except subprocess.TimeoutExpired:
            report = {'ok': False, 'error': 'Total test timeout exceeded'}
    report['temporaryDataRemoved'] = not sandbox.exists()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
