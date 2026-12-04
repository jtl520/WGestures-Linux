// Run with tools/test-gnome-panel-native.py and CROSSGESTURES_SNIPASTE_APP.
// Requires a private headless Shell/IPC namespace and private Snipaste profile.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

function check(value, message) { if (!value) throw new Error(message); }
export async function run() {
    const output = GLib.getenv('CROSSGESTURES_SCREENSHOT_REPORT_DIR');
    const app = GLib.getenv('CROSSGESTURES_SNIPASTE_APP');
    check(output?.startsWith('/') && app?.startsWith('/'), 'Private report and Snipaste executable required');
    check(GLib.getenv('CROSSGESTURES_PRIVATE_IPC') === '1', 'Snipaste test requires a private IPC namespace');
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']), 'Private configuration required');
    await Scripting.sleep(1000);
    Main.overview.hide(); await Scripting.sleep(250);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension not enabled');
    const panel = record.stateObj._panel;
    const baseline = Main.modalCount;
    // Match an already-authorized screenshot app. This permission store is
    // under the disposable profile on the private session bus, never the host.
    await new Promise((resolve, reject) => Gio.DBus.session.call(
        'org.freedesktop.impl.portal.PermissionStore', '/org/freedesktop/impl/portal/PermissionStore',
        'org.freedesktop.impl.portal.PermissionStore', 'SetPermission',
        new GLib.Variant('(sbssas)', ['screenshot', true, 'screenshot', '', ['yes']]),
        null, Gio.DBusCallFlags.NONE, 5000, null, (connection, result) => {
            try { connection.call_finish(result); resolve(); } catch (error) { reject(error); }
        }));
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const wait = (ms = 160) => Scripting.sleep(ms);
    const until = async (predicate, message) => {
        for (let i = 0; i < 100; i++) { if (predicate()) return; await wait(60); }
        throw Error(message);
    };
    const key = async value => {
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.PRESSED);
        await wait(60);
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.RELEASED);
        await wait();
    };
    const move = async (x, y) => { pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y); await wait(60); };
    const button = async (number, down) => {
        pointer.notify_button(GLib.get_monotonic_time(), number, down ? Clutter.ButtonState.PRESSED : Clutter.ButtonState.RELEASED);
        await wait(80);
    };
    const snapshot = async name => {
        const stream = Gio.File.new_for_path(GLib.build_filenamev([output, name])).replace(null, false, Gio.FileCreateFlags.NONE, null);
        try { await new Shell.Screenshot().screenshot(false, stream); } finally { stream.close(null); }
    };
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.NONE});
    launcher.setenv('QT_QPA_PLATFORM', 'xcb', true);
    const ini = GLib.build_filenamev([GLib.get_user_config_dir(), 'snipaste-test.ini']);
    GLib.file_set_contents(ini, '[Hotkey]\nsnip=\npaste=\n');
    let primary, exited = false, command = [], activated = 0;
    const action = global.display.grab_accelerator('F1', Meta.KeyBindingFlags.NONE);
    check(action !== Meta.KeyBindingAction.NONE, 'Could not register the screenshot shortcut');
    // Same allowed modes as GNOME Settings' ordinary custom launch shortcuts.
    Main.wm.allowKeybinding(Meta.external_binding_name_for_action(action), Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW);
    const signal = global.display.connect('accelerator-activated', (_display, id) => {
        if (id !== action) return;
        activated++;
        // --config is a startup option, not part of a remote snip command.
        launcher.spawnv([app, ...command]);
    });
    const snipWindows = () => global.get_window_actors().map(actor => actor.meta_window)
        .filter(window => /snipaste/i.test(window.get_wm_class() || ''));
    try {
        primary = launcher.spawnv([app, `--config=${ini}`]);
        primary.wait_async(null, () => { exited = true; });
        await wait(1800);
        check(!exited, 'Private Snipaste did not remain running');
        print('SNIPASTE_START=' + JSON.stringify({pid: primary.get_identifier(), windows: snipWindows().map(w => w.get_title())}));
        const config = panel._store.load().config;
        config.pages[0].slots[0] = {id: 'screenshot', type: 'application', target: '/usr/bin/true', label: 'Screenshot Test'};
        panel._store.save(config); panel._dirty = true;
        record.stateObj._settings.set_string('panel-skin', 'frost');
        const stable = JSON.stringify(panel._store.load().config);
        await move(40, 600);
        panel.showAt(640, 360); await wait(250);
        check(panel.visible && Main.modalCount === baseline, 'Panel blocked desktop input');
        await snapshot('before-capture.png');
        const [x, y] = panel.actor.get_transformed_position(); const [width, height] = panel.actor.get_transformed_size();
        const full = GLib.build_filenamev([output, 'snipaste-full.png']);
        command = ['snip', '--full', '-o', full];
        await key(Clutter.KEY_F1);
        check(activated === 1, 'F1 was blocked with the panel open');
        await until(() => GLib.file_test(full, GLib.FileTest.EXISTS), 'Snipaste did not save its screenshot');
        print('CROSSGESTURES_SCREENSHOT_CONTENT=passed');

        // The real XWayland overlay must receive selection input above the panel.
        panel.close(); panel.showAt(640, 360); await wait(200);
        const old = new Set(snipWindows());
        const selection = GLib.build_filenamev([output, 'snipaste-selection.png']);
        command = ['snip', '-o', selection]; await key(Clutter.KEY_F1);
        await until(() => snipWindows().some(w => !old.has(w)), 'Interactive Snipaste window did not open');
        await wait(300);
        print('SNIPASTE_INTERACTIVE=' + JSON.stringify({panelVisible: panel.visible, windows: snipWindows().map(w => ({title: w.get_title(), type: w.get_window_type(), focus: w.has_focus()}))}));
        check(panel.visible && Main.modalCount === baseline, 'Screenshot hid the panel before capturing it or retained a grab');
        panel._refreshContents();
        check(!global.stage.get_key_focus(), 'Configuration refresh stole screenshot keyboard focus');
        await move(200, 170); await button(1, true); await move(1000, 610); await button(1, false);
        await snapshot('interactive-selection.png');
        await until(() => GLib.file_test(selection, GLib.FileTest.EXISTS), 'Snipaste did not save the selected area');
        await until(() => !snipWindows().some(w => w.has_focus()), 'Selection overlay stayed active');
        print('CROSSGESTURES_SCREENSHOT_SELECTION=passed');

        panel.showAt(640, 360); await wait();
        // Open a child menu, then use the same registered desktop shortcut.
        const tile = panel._slotActors[0]; const [tx, ty] = tile.get_transformed_position();
        await move(tx + 20, ty + 20); await button(3, true); await button(3, false);
        check(panel._itemMenu?.isOpen, 'Tile menu did not open');
        const previous = activated;
        command = ['snip']; await key(Clutter.KEY_F1);
        await until(() => activated === previous + 1 && snipWindows().some(w => w.has_focus()), 'Screenshot shortcut or menu grab was blocked');
        check(!panel._itemMenu.isOpen && Main.modalCount === baseline, 'Child menu kept its modal grab');
        await wait(300);
        await key(Clutter.KEY_Escape); await wait(300);
        // A fresh Snipaste profile asks to confirm the first cancellation.
        if (snipWindows().some(w => w.has_focus() && !w.is_override_redirect()))
            await key(Clutter.KEY_Return);
        await until(() => !snipWindows().some(w => w.has_focus()), 'Snipaste did not finish cancelling');
        check(Main.modalCount === baseline && !snipWindows().some(w => w.has_focus()), 'Screenshot cancellation left a modal grab or active screenshot window');
        panel.showAt(640, 360); await wait();
        await key(Clutter.KEY_Escape);
        check(!panel.visible && !panel._inputShield.visible, 'Panel Escape failed after screenshot cancellation');
        check(JSON.stringify(panel._store.load().config) === stable, 'Screenshot changed panel configuration');
        print('CROSSGESTURES_SCREENSHOT_MENU_AND_CANCEL=passed');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), JSON.stringify({passed: true,
            actualSnipaste: true, nativeGroups: 3, panelBounds: {x, y, width, height}, configurationUnchanged: true}));
    } finally {
        panel.close(); global.display.disconnect(signal); global.display.ungrab_accelerator(action);
        if (primary && !exited) primary.force_exit();
    }
}
