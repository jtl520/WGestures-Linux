// Run: dbus-run-session -- gnome-shell-test-tool --headless \
//   --extension <current extension.zip> tools/gnome-window-target-smoke.js
// Uses a private test Shell session; never run this as a live-session injection.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

const fixtureSource = `
import gi, sys
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk
window = Gtk.Window(title=sys.argv[1])
window.set_default_size(500, 400)
window.connect('destroy', Gtk.main_quit)
window.show_all()
Gtk.main()
`;

function check(value, message) {
    if (!value) throw new Error(message);
}

export async function run() {
    await Scripting.sleep(1000);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension is not enabled');
    const extension = record.stateObj;
    const processes = [];
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.NONE});
    launcher.setenv('GDK_BACKEND', 'wayland', true);
    Main.overview.hide();
    try {
        for (const name of ['A', 'B'])
            processes.push(launcher.spawnv(['python3', '-c', fixtureSource, `CrossGestures target ${name}`]));
        const findWindow = name => global.get_window_actors().map(actor => actor.meta_window)
            .find(window => window.get_title() === `CrossGestures target ${name}`);
        for (let attempt = 0; attempt < 30 && (!findWindow('A') || !findWindow('B')); attempt++)
            await Scripting.sleep(100);
        const target = findWindow('A'), other = findWindow('B');
        check(target && other, 'Both test windows must open');
        target.move_resize_frame(false, 80, 100, 500, 400);
        other.move_resize_frame(false, 650, 150, 500, 400);
        const pointer = global.stage.get_context().get_backend().get_default_seat()
            .create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        const move = async (x, y) => {
            pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
            await Scripting.sleep(100);
        };
        const pointAtTarget = async () => {
            const rect = target.get_frame_rect();
            await move(rect.x + 150, rect.y + 180);
        };
        const toggle = context => {
            const response = JSON.parse(extension.ExecuteAction(JSON.stringify({
                action: {type: 'WindowAction', operation: 'toggle-above', name: 'Target regression'}, context,
            })));
            check(response.ok, `Toggle failed: ${response.error}`);
        };

        target.make_above();
        other.activate(global.get_current_time());
        await Scripting.sleep(100);
        await pointAtTarget();
        check(global.display.focus_window === other, 'Other window must own keyboard focus');
        const first = JSON.parse(extension.BeginGesture());
        check(first.windowId === target.get_id(), 'Gesture must capture the window under the pointer, not keyboard focus');
        toggle(first);
        await Scripting.sleep(100);
        check(!target.is_above() && !other.is_above(), 'Cancel always-on-top must change only the pointed target');

        other.activate(global.get_current_time());
        await Scripting.sleep(100);
        await pointAtTarget();
        const second = JSON.parse(extension.BeginGesture());
        check(second.windowId === target.get_id(), 'Next gesture lost the pointer target');
        toggle(second);
        await Scripting.sleep(100);
        check(target.is_above() && !other.is_above(), 'Next gesture must restore always-on-top on the same target');
        print('CROSSGESTURES_POINTER_TARGET_TOGGLE=passed');

        await pointAtTarget();
        const frozen = JSON.parse(extension.BeginGesture());
        other.activate(global.get_current_time());
        await Scripting.sleep(100);
        const otherRect = other.get_frame_rect();
        await move(otherRect.x + 150, otherRect.y + 180);
        toggle(frozen);
        check(!target.is_above() && !other.is_above(), 'Changing focus after gesture start changed its target');
        print('CROSSGESTURES_FROZEN_POINTER_TARGET=passed');

        extension.EndGesture();
        extension._panel.showAt(450, 350);
        await Scripting.sleep(100);
        const [px, py] = extension._panel.actor.get_transformed_position();
        await move(px + 15, py + 15);
        const panel = JSON.parse(extension.BeginGesture());
        check(panel.passthrough === true, 'Panel input must retain native passthrough');
        extension._panel.close();
        print('CROSSGESTURES_PANEL_PASSTHROUGH=passed');

        other.activate(global.get_current_time());
        await Scripting.sleep(100);
        extension._panel.showAt(1000, 560);
        await pointAtTarget();
        const outsidePanel = JSON.parse(extension.BeginGesture());
        check(!extension._panel.visible && outsidePanel.windowId === target.get_id(),
            'Outside gesture must remove the panel shield and pick the underlying unfocused window');
        extension.EndGesture();
        print('CROSSGESTURES_PANEL_SHIELD_TARGET=passed');

        await pointAtTarget();
        const closing = JSON.parse(extension.BeginGesture());
        check(closing.windowId === target.get_id(), 'Closing fixture target was not captured');
        target.delete(global.get_current_time());
        for (let attempt = 0; attempt < 20 && findWindow('A'); attempt++)
            await Scripting.sleep(50);
        check(!findWindow('A'), 'Target fixture must close');
        const closed = JSON.parse(extension.ExecuteAction(JSON.stringify({
            action: {type: 'WindowAction', operation: 'toggle-above'}, context: closing,
        })));
        check(!closed.ok && closed.error?.includes('目标窗口已关闭'), 'Closed target must reject the window action');
        check(!other.is_above(), 'Closing a target must never redirect its action to another window');
        print('CROSSGESTURES_CLOSED_TARGET=passed');
    } finally {
        for (const process of processes) process.force_exit();
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
