// Run in a private Shell:
// dbus-run-session -- gnome-shell-test-tool --headless \
//   --extension <extension.zip> tools/gnome-panel-default-smoke.js
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

function check(value, message) { if (!value) throw new Error(message); }

export async function run() {
    await Scripting.sleep(1000);
    Main.overview.hide();
    await Scripting.sleep(250);
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']),
        'This test requires a private configuration');
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension must be enabled');
    const extension = record.stateObj;
    const panel = extension._panel;
    const settings = extension._settings;
    const initialModals = Main.modalCount;
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const clickToggle = async () => {
        const actor = panel.actor.get_children()[0].get_children()[1];
        const [x, y] = actor.get_transformed_position();
        const [w, h] = actor.get_transformed_size();
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x + w / 2, y + h / 2);
        await Scripting.sleep(60);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.PRESSED);
        await Scripting.sleep(60);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.RELEASED);
        await Scripting.sleep(120);
    };
    const open = async () => { panel.showAt(640, 360); await Scripting.sleep(150); };
    const verify = expanded => {
        check(panel.visible && panel._expanded === expanded, 'Incorrect expansion state');
        check(panel.actor.get_children().length === (expanded ? 6 : 3), 'Incorrect visible rows');
        check(Main.modalCount === initialModals, 'Incorrect modal grab count');
    };
    Main.overview.hide();
    const fixture = panel._store.load().config;
    fixture.pages[0].slots = Array(16).fill(null);
    panel._store.save(fixture);
    const saved = JSON.stringify(panel._store.load().config);
    try {
        check(settings.get_boolean('panel-default-expanded') === false, 'Legacy default must be collapsed');
        await open();
        verify(false);
        await clickToggle();
        verify(true);
        panel.close();
        await open();
        verify(false);
        print('CROSSGESTURES_PANEL_DEFAULT_COLLAPSED=passed');

        settings.set_boolean('panel-default-expanded', true);
        verify(false);
        panel.close();
        await open();
        verify(true);
        check(extension.getSettings().get_boolean('panel-default-expanded'), 'Saved default did not round trip');
        await clickToggle();
        verify(false);
        settings.set_int('panel-scale', 125);
        settings.set_string('panel-skin', 'frost');
        panel._refreshContents();
        await Scripting.sleep(150);
        verify(false);
        panel.close();
        await open();
        verify(true);
        print('CROSSGESTURES_PANEL_DEFAULT_EXPANDED=passed');

        settings.set_boolean('panel-default-expanded', false);
        settings.set_int('panel-scale', 100);
        panel._refreshContents();
        verify(true);
        panel.close();
        await open();
        verify(false);
        check(JSON.stringify(panel._store.load().config) === saved, 'Default setting changed shortcuts');
        panel.close();
        check(Main.modalCount === initialModals, 'Panel left a modal grab');
        print('CROSSGESTURES_PANEL_DEFAULT_LIVE_AND_SHORTCUTS=passed');
    } finally {
        panel.close();
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
