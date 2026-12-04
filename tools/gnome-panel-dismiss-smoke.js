// Run only in a private Shell:
// dbus-run-session -- gnome-shell-test-tool --headless \
//   --extra-filter CrossGesturesFixture --extra-filter wayland-input-fixture.py \
//   --extra-filter main.py \
//   --extension <extension.zip> tools/gnome-panel-dismiss-smoke.js
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

function check(value, message) {
    if (!value) throw new Error(message);
}

export async function run() {
    await Scripting.sleep(1000);
    Main.overview.hide();
    await Scripting.sleep(250);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension is not enabled');
    const extension = record.stateObj;
    const panel = extension._panel;
    const originalModalCount = Main.modalCount;
    const logfile = GLib.build_filenamev([GLib.get_tmp_dir(),
        `crossgestures-panel-dismiss-${GLib.get_monotonic_time()}.jsonl`]);
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.NONE});
    launcher.setenv('GDK_BACKEND', 'wayland', true);
    const fixture = launcher.spawnv(['python3', Gio.File.new_for_uri(import.meta.url)
        .get_parent().get_child('wayland-input-fixture.py').get_path(), logfile]);
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const move = async (x, y) => {
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        await Scripting.sleep(80);
    };
    const click = async (x, y) => {
        await move(x, y);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.PRESSED);
        await Scripting.sleep(60);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.RELEASED);
        await Scripting.sleep(160);
    };
    const clickActor = async actor => {
        const [x, y] = actor.get_transformed_position();
        const [width, height] = actor.get_transformed_size();
        await click(x + width / 2, y + height / 2);
    };
    const escape = async () => {
        keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Escape, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Escape, Clutter.KeyState.RELEASED);
        await Scripting.sleep(160);
    };
    // This is the same Shell method called by the evdev middle-click handler.
    // Actual outside/inside clicks use a native virtual pointer, not callbacks.
    const open = async () => {
        await move(1000, 380);
        extension.TogglePanel();
        await Scripting.sleep(180);
        check(panel.visible, 'Middle-click TogglePanel did not open the panel');
    };
    const events = () => {
        if (!GLib.file_test(logfile, GLib.FileTest.EXISTS)) return [];
        const [ok, data] = GLib.file_get_contents(logfile);
        return ok ? new TextDecoder().decode(data).trim().split('\n').filter(Boolean).map(JSON.parse) : [];
    };
    const presses = () => events().filter(event => event.type === 'button' && event.press && event.button === 1).length;
    Main.overview.hide();
    try {
        let window;
        for (let attempt = 0; attempt < 30 && !window; attempt++) {
            await Scripting.sleep(100);
            window = global.get_window_actors().map(actor => actor.meta_window)
                .find(item => item.get_title() === 'CrossGestures capability fixture');
        }
        check(window, 'Native Wayland fixture did not open');
        window.move_resize_frame(false, 80, 100, 500, 400);
        window.activate(global.get_current_time());
        await Scripting.sleep(200);
        const rect = window.get_frame_rect();
        const outside = [rect.x + 180, rect.y + 180];
        await click(...outside);
        check(presses() >= 1, 'Fixture must receive native clicks before the panel opens');

        for (const moveBack of [false, true]) {
            await open();
            await move(...outside);
            if (moveBack) {
                const [x, y] = panel.actor.get_transformed_position();
                await move(x + 20, y + 20);
            }
            await escape();
            check(!panel.visible, moveBack
                ? 'Escape must dismiss after the pointer leaves and re-enters the panel'
                : 'Escape must dismiss after the pointer leaves the panel');
            check(Main.modalCount === originalModalCount, 'Pointer movement and Escape left a modal grab behind');
            const keyPresses = () => events().filter(event =>
                event.type === 'key' && event.press && event.key === 'a').length;
            const beforeKey = keyPresses();
            keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_a, Clutter.KeyState.PRESSED);
            keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_a, Clutter.KeyState.RELEASED);
            await Scripting.sleep(180);
            check(keyPresses() === beforeKey + 1, 'Escape must return keyboard input to the original window exactly once');
            print(`CROSSGESTURES_PANEL_ESCAPE_${moveBack ? 'LEAVE_RETURN' : 'OUTSIDE'}=passed`);
        }

        await open();
        await click(...outside);
        check(!panel.visible, 'Clicking a native Wayland window outside the panel must dismiss it');
        check(Main.modalCount === originalModalCount, 'Dismissed panel retained a modal grab');
        const before = presses();
        await click(...outside);
        check(presses() === before + 1, 'The next normal application click must be delivered exactly once');
        print('CROSSGESTURES_PANEL_OUTSIDE_CLIENT=passed');

        await open();
        await click(20, global.stage.height - 20);
        check(!panel.visible, 'Clicking desktop background outside the panel must dismiss it');
        print('CROSSGESTURES_PANEL_OUTSIDE_DESKTOP=passed');

        await open();
        const header = panel.actor.get_children()[0];
        await clickActor(header.get_children()[0]);
        check(panel.visible, 'Clicking the panel title must not dismiss it');
        await clickActor(panel.actor.get_children()[0].get_children()[1]);
        check(panel.visible && panel._expanded, 'Expanding the panel must preserve its open state');
        print('CROSSGESTURES_PANEL_INSIDE=passed');

        await clickActor(panel.actor.get_children()[1].get_children()[0]);
        check(panel.visible && panel._itemMenu?.isOpen, 'Empty-slot menu must open without dismissing its panel');
        await escape();
        check(!panel._itemMenu?.isOpen, 'Escape must close the item menu');
        if (panel.visible) await escape();
        check(!panel.visible, 'Escape must dismiss the panel');
        check(Main.modalCount === originalModalCount, 'Escape left an input grab behind');
        print('CROSSGESTURES_PANEL_MENU_ESCAPE=passed');

        await open();
        await clickActor(panel.actor.get_children()[1].get_children()[0]);
        check(panel._itemMenu?.isOpen, 'Second item menu did not open');
        await click(...outside);
        check(!panel.visible && !panel._itemMenu?.isOpen, 'Outside click must close both panel and its open item menu');
        check(Main.modalCount === originalModalCount, 'Closing the item menu left a modal grab behind');
        print('CROSSGESTURES_PANEL_MENU_OUTSIDE=passed');

        await open();
        await clickActor(panel.actor.get_children()[1].get_children()[0]);
        check(panel._itemMenu?.isOpen, 'Editor action menu did not open');
        const folderAction = panel._itemMenu._getMenuItems()[2];
        await clickActor(folderAction.actor ?? folderAction);
        check(!panel.visible && !panel._itemMenu?.isOpen, 'Opening an editor must close the panel and menu first');
        check(Main.modalCount === originalModalCount, 'Opening an editor left a Shell modal grab behind');
        let editor, editorRect, lastGeometry = null, stableFrames = 0;
        for (let attempt = 0; attempt < 50 && stableFrames < 2; attempt++) {
            await Scripting.sleep(100);
            const actor = global.get_window_actors()
                .find(item => item.meta_window.get_title() === '添加格子');
            // A MetaWindow can publish its title before its Wayland surface
            // maps or Shell's forced opening animation reaches the final
            // geometry. Clicking that early samples a stale frame rectangle.
            if (!actor?.is_mapped() || !actor.has_allocation() || actor.opacity !== 255) {
                lastGeometry = null;
                stableFrames = 0;
                continue;
            }
            editor = actor.meta_window;
            editorRect = editor.get_frame_rect();
            const geometry = JSON.stringify([editorRect.x, editorRect.y,
                editorRect.width, editorRect.height,
                ...actor.get_transformed_position(), ...actor.get_transformed_size()]);
            stableFrames = editorRect.width > 200 && editorRect.height > 200 &&
                geometry === lastGeometry ? stableFrames + 1 : 0;
            lastGeometry = geometry;
        }
        check(editor && stableFrames >= 2,
            'Folder menu action must map the real GTK editor with stable geometry');
        const [environmentRead, environmentBytes] = GLib.file_get_contents(`/proc/${editor.get_pid()}/environ`);
        check(environmentRead, 'Cannot verify the editor process environment');
        const environment = new TextDecoder().decode(environmentBytes).split('\0');
        check(environment.includes('WAYLAND_DISPLAY=gnome-shell-test-display'), 'Editor connected to a non-test display');
        check(environment.includes(`XDG_CONFIG_HOME=${GLib.get_user_config_dir()}`), 'Editor configuration must use the isolated test directory');
        const editorPoint = [editorRect.x + editorRect.width / 2,
            editorRect.y + editorRect.height / 2];
        let picked = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, ...editorPoint);
        while (picked && typeof picked.get_meta_window !== 'function')
            picked = picked.get_parent?.();
        check(picked?.get_meta_window() === editor,
            'Stable editor click point must hit its actual Wayland surface');
        await click(...editorPoint);
        for (let attempt = 0; attempt < 10 && global.display.focus_window !== editor; attempt++)
            await Scripting.sleep(50);
        check(global.display.focus_window === editor, 'Real editor must receive mouse focus after the panel closes');
        editor.delete(global.get_current_time());
        for (let attempt = 0; attempt < 20 && global.get_window_actors().some(actor =>
            actor.meta_window === editor); attempt++)
            await Scripting.sleep(100);
        check(!global.get_window_actors().some(actor => actor.meta_window === editor), 'Cancel must close the test editor');
        check(panel._store.load().config.pages[0].slots.every(item => item === null), 'Canceling the real editor must not add a panel item');
        print('CROSSGESTURES_PANEL_EDITOR=passed');

        await open();
        extension.TogglePanel();
        await Scripting.sleep(120);
        check(!panel.visible, 'Second middle-click TogglePanel must close the panel');
        check(Main.modalCount === originalModalCount, 'Middle-click close left a modal grab behind');
        print('CROSSGESTURES_PANEL_TOGGLE=passed');

        await open();
        await Main.extensionManager.disableExtension(record.uuid);
        check(Main.modalCount === originalModalCount, 'Disabling the extension left a modal grab behind');
        const afterDisable = presses();
        await click(...outside);
        check(presses() === afterDisable + 1, 'Disabling the extension must restore normal application input');
        print('CROSSGESTURES_PANEL_DISABLE=passed');
    } finally {
        fixture.force_exit();
        GLib.unlink(logfile);
        if (record.state === 1) await Main.extensionManager.disableExtension(record.uuid);
    }
}
