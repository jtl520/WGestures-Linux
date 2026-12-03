import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

export async function run() {
    await Scripting.sleep(1000);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    if (record?.state !== 1)
        throw new Error(`Extension not enabled: ${JSON.stringify({state: record?.state, error: record?.error})}`);
    const extension = record.stateObj;
    print('CROSSGESTURES_CAPABILITIES=' + JSON.stringify(extension._capabilityReport));
    if (!extension._capabilityReport?.integrationReady)
        throw new Error('Shell integration not ready');
    extension._panel.showAt(600, 400);
    await Scripting.sleep(150);
    if (!extension._panel.visible)
        throw new Error('Quick panel did not open');
    extension._panel.close();
    print('CROSSGESTURES_PANEL=passed');
    Main.overview.hide();
    const logfile = GLib.build_filenamev([GLib.get_tmp_dir(), `crossgestures-input-${GLib.get_monotonic_time()}.jsonl`]);
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.NONE});
    launcher.setenv('GDK_BACKEND', 'wayland', true);
    const fixture = launcher.spawnv(['python3', Gio.File.new_for_uri(import.meta.url).get_parent().get_child('wayland-input-fixture.py').get_path(), logfile]);
    const settings = extension._settings;
    const originalFade = settings.get_int('fade-duration');
    const originalShowName = settings.get_boolean('show-command-name');
    settings.set_int('fade-duration', 1000);
    settings.set_boolean('show-command-name', true);
    try {
        await Scripting.sleep(1200);
        const window = global.get_window_actors().map(actor => actor.meta_window)
            .find(w => w.get_title() === 'CrossGestures capability fixture');
        if (!window) throw new Error('Fixture window not found');
        window.activate(global.get_current_time());
        await Scripting.sleep(200);
        const rect = window.get_frame_rect();
        const x = rect.x + 240, y = rect.y + 220;
        const types = Clutter.InputDeviceType;
        const seat = global.stage.get_context().get_backend().get_default_seat();
        const pointer = seat.create_virtual_device(types.POINTER_DEVICE);
        const move = async (px, py) => {
            pointer.notify_absolute_motion(GLib.get_monotonic_time(), px, py);
            await Scripting.sleep(40);
        };
        const button = async down => {
            pointer.notify_button(GLib.get_monotonic_time(), 3,
                down ? Clutter.ButtonState.PRESSED : Clutter.ButtonState.RELEASED);
            await Scripting.sleep(80);
        };
        const read = () => {
            if (!GLib.file_test(logfile, GLib.FileTest.EXISTS)) return [];
            const [ok, data] = GLib.file_get_contents(logfile);
            return ok ? new TextDecoder().decode(data).trim().split('\n').filter(Boolean).map(JSON.parse) : [];
        };
        await move(x, y);
        await button(true);
        await button(false);
        await Scripting.sleep(200);
        const context = JSON.parse(extension.BeginGesture());
        if (context.identity.wmClass !== 'CrossGesturesFixture' && !context.windowId)
            throw new Error('Window context not captured');
        await move(x, y - 40);
        extension.MoveGesture();
        const response = JSON.parse(extension.ExecuteAction(JSON.stringify({
            action: {type: 'ShortcutAction', accelerator: 'Ctrl+C', name: 'Copy regression'}, context,
        })));
        if (!response.ok) throw new Error(response.error);
        if (extension._gestureOpen || !extension._overlay._area.visible ||
            !extension._overlay._label.visible || extension._overlay._label.text !== 'Copy regression' ||
            extension._overlay._points.length < 2)
            throw new Error('Successful gesture feedback was cleared before its fade');
        print('CROSSGESTURES_COMPLETION_FEEDBACK=passed');
        await Scripting.sleep(200);
        const events = read();
        if (!events.some(e => e.type === 'key' && e.press && e.key.toLowerCase() === 'c') ||
            !events.some(e => e.type === 'key' && e.press && e.key === 'Control_L'))
            throw new Error(`Native shortcut delivery failed: ${JSON.stringify(events)}`);
        extension.MoveGesture();
        extension.EndGesture();
        print('CROSSGESTURES_WAYLAND_SHORTCUT=passed');
        const windowResponse = JSON.parse(extension.ExecuteAction(JSON.stringify({
            action: {type: 'WindowAction', operation: 'toggle-above'}, context,
        })));
        if (!windowResponse.ok || !window.is_above())
            throw new Error('Native window action failed');
        print('CROSSGESTURES_WINDOW_ACTION=passed');
        window.delete(global.get_current_time());
        for (let attempt = 0; attempt < 20 && global.get_window_actors().some(actor =>
            actor.meta_window.get_id?.() === context.windowId); attempt++)
            await Scripting.sleep(50);
        if (global.get_window_actors().some(actor => actor.meta_window.get_id?.() === context.windowId))
            throw new Error('Fixture window did not close');
        const closedResponse = JSON.parse(extension.ExecuteAction(JSON.stringify({
            action: {type: 'ShortcutAction', accelerator: 'Ctrl+W'}, context,
        })));
        if (closedResponse.ok || !closedResponse.error?.includes('目标窗口已关闭'))
            throw new Error('Closed target window did not cancel its shortcut');
        print('CROSSGESTURES_CLOSED_WINDOW=passed');
        if (extension._capabilityReport.ready || extension._capabilityReport.capabilities.capture)
            throw new Error('Shell integration must not claim global capture');
    } finally {
        settings.set_int('fade-duration', originalFade);
        settings.set_boolean('show-command-name', originalShowName);
        fixture.force_exit();
        GLib.unlink(logfile);
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
