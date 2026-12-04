// Private headless Shell: validates the real D-Bus route, separately from
// physical keyboard observation in the evdev daemon.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

export async function run() {
    let checks = 0;
    const check = (value, message) => { checks++; if (!value) throw new Error(message); };
    await Scripting.sleep(1000);
    Main.overview.hide();
    await Scripting.sleep(250);
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']),
        'Private configuration required');
    const output = GLib.getenv('CROSSGESTURES_TRANSFER_REPORT_DIR');
    check(output?.startsWith('/'), 'Report directory required');
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension must be enabled');
    const extension = record.stateObj;
    const panel = extension._panel, settings = extension._settings;
    const initialModals = Main.modalCount;
    const invoke = async () => {
        const reply = await new Promise((resolve, reject) => Gio.DBus.session.call(
            'org.gnome.Shell', '/org/gnome/Shell/Extensions/CrossGestures',
            'org.gnome.Shell.Extensions.CrossGestures', 'TogglePanelFromCtrl',
            null, new GLib.VariantType('(s)'), Gio.DBusCallFlags.NONE, 2000, null,
            (bus, result) => { try { resolve(bus.call_finish(result).deep_unpack()); } catch (error) { reject(error); } }
        ));
        check(reply[0] === '{}', 'Ctrl toggle returned an unexpected response');
        await Scripting.sleep(150);
    };
    try {
        settings.set_boolean('enabled', true);
        settings.set_boolean('paused', false);
        settings.set_boolean('middle-panel-enabled', false);
        settings.set_boolean('ctrl-panel-enabled', true);
        for (let i = 0; i < 3; i++) {
            await invoke();
            check(panel.visible, 'Ctrl must open independently from the middle button');
            await invoke();
            check(!panel.visible && Main.modalCount === initialModals, 'Second Ctrl must close and release input');
        }
        await invoke();
        const saved = JSON.stringify(panel._store.load().config);
        panel._showItemMenu(panel._slotActors[0], 0, null);
        await Scripting.sleep(150);
        await invoke();
        check(panel.visible && panel._itemMenu.isOpen, 'Ctrl must not interrupt an item menu');
        panel._itemMenu.close();
        panel.close();
        for (const field of ['_editing', '_dragging', '_pressedTile']) {
            panel[field] = true;
            await invoke();
            check(!panel.visible, `Ctrl opened during ${field}`);
            panel[field] = false;
        }
        extension._gestureOpen = true;
        await invoke();
        check(!panel.visible, 'Ctrl opened during a gesture');
        extension._gestureOpen = false;
        for (const [key, blocked, normal] of [['enabled', false, true], ['paused', true, false],
            ['ctrl-panel-enabled', false, true]]) {
            settings.set_boolean(key, blocked);
            await invoke();
            check(!panel.visible, `Ctrl ignored ${key}`);
            settings.set_boolean(key, normal);
        }
        await invoke();
        check(panel.visible, 'Re-enabled Ctrl did not open');
        const [x, y] = panel.actor.get_transformed_position();
        const [w, h] = panel.actor.get_transformed_size();
        const stream = Gio.File.new_for_path(GLib.build_filenamev([output, 'ctrl-panel.png']))
            .replace(null, false, Gio.FileCreateFlags.NONE, null);
        try { await new Shell.Screenshot().screenshot_area(Math.floor(x), Math.floor(y), Math.ceil(w), Math.ceil(h), stream); }
        finally { stream.close(null); }
        await invoke();
        check(!panel.visible && Main.modalCount === initialModals, 'Final Ctrl did not close');
        check(JSON.stringify(panel._store.load().config) === saved, 'Ctrl changed the shortcut configuration');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), new TextEncoder().encode(JSON.stringify({
            passed: true, checks, nativeShell: true, realDBus: true,
            physicalKeyboardObserved: false, scope: 'Ctrl toggle D-Bus dispatch, panel state and UI interaction guards',
        }, null, 2)));
    } finally {
        panel._editing = panel._dragging = false;
        panel._pressedTile = null;
        panel.close();
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
