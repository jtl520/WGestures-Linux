// Run only with dbus-run-session -- gnome-shell-test-tool --headless.
// Set CROSSGESTURES_SCALE_REPORT_DIR to an absolute results directory.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

function check(value, message) { if (!value) throw new Error(message); }

export async function run() {
    await Scripting.sleep(1000);
    Main.overview.hide();
    await Scripting.sleep(250);
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']),
        'This smoke requires a private configuration');
    const output = GLib.getenv('CROSSGESTURES_SCALE_REPORT_DIR');
    check(output?.startsWith('/'), 'Set an absolute scale report directory');
    GLib.mkdir_with_parents(output, 0o700);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension must be enabled');
    const extension = record.stateObj;
    const panel = extension._panel;
    const settings = extension._settings;
    const initialModals = Main.modalCount;
    const original = settings.get_int('panel-scale');
    let fixtureObserved = false;
    const fixtureSignal = panel._monitor.connect('changed', () => { fixtureObserved = true; });
    const config = panel._store.load().config;
    config.pages[0].slots[0] = {id: 'scale-a', type: 'application', label: 'Antigravity', target: '/usr/bin/true'};
    config.pages[0].slots[1] = {id: 'scale-b', type: 'application', label: 'ChatGPT', target: '/usr/bin/true'};
    panel._store.save(config);
    const saved = JSON.stringify(panel._store.load().config);
    // A monitor started before the first file exists can report its creation
    // several seconds later. Let the fixture write settle before testing a
    // settings-only change, which must preserve existing tile actors.
    for (let attempt = 0; attempt < 60 && !fixtureObserved; attempt++)
        await Scripting.sleep(100);
    check(fixtureObserved, 'Fixture configuration was not observed');
    await Scripting.sleep(250);
    panel._monitor.disconnect(fixtureSignal);
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const move = async (x, y) => {
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        await Scripting.sleep(60);
    };
    const click = async (x, y) => {
        await move(x, y);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.PRESSED);
        await Scripting.sleep(60);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.RELEASED);
        await Scripting.sleep(150);
    };
    const clickActor = async actor => {
        const [x, y] = actor.get_transformed_position();
        const [w, h] = actor.get_transformed_size();
        await click(x + w / 2, y + h / 2);
    };
    const escape = async () => {
        keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Escape, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Escape, Clutter.KeyState.RELEASED);
        await Scripting.sleep(100);
    };
    const bounds = actor => {
        const [x, y] = actor.get_transformed_position();
        const [width, height] = actor.get_transformed_size();
        return {x, y, width, height};
    };
    const reports = [];
    Main.overview.hide();
    try {
        settings.set_string('panel-skin', 'frost');
        for (const percentage of [50, 75, 100, 125, 150, 200]) {
            panel.close();
            settings.set_int('panel-scale', percentage);
            panel.showAt(640, 360);
            await Scripting.sleep(180);
            const children = panel.actor.get_children();
            const tile = children[1].get_children()[0];
            const data = {percentage, panel: bounds(panel.actor), tile: bounds(tile),
                icon: bounds(tile.get_child().get_children()[0]),
                label: bounds(tile.get_child().get_children()[1]),
                header: bounds(children[0])};
            if (reports.length) {
                const expected = percentage / reports[0].percentage;
                for (const key of ['panel', 'tile', 'icon', 'label', 'header'])
                    for (const dimension of ['width', 'height'])
                        check(Math.abs(data[key][dimension] - reports[0][key][dimension] * expected) < 1.5,
                            `${key} ${dimension} did not scale proportionally at ${percentage}%`);
            }
            reports.push(data);
            const {x, y, width, height} = data.panel;
            const file = Gio.File.new_for_path(GLib.build_filenamev([output, `panel-${percentage}.png`]));
            const stream = file.replace(null, false, Gio.FileCreateFlags.NONE, null);
            try {
                await new Shell.Screenshot().screenshot_area(Math.floor(x) - 8, Math.floor(y) - 8,
                    Math.ceil(width) + 16, Math.ceil(height) + 16, stream);
            } finally { stream.close(null); }
            await move(20, 680);
            await escape();
            check(!panel.visible && Main.modalCount === initialModals, 'Scaled panel failed to release Escape/grab');
            print(`CROSSGESTURES_PANEL_PERCENT_${percentage}=passed`);
        }

        settings.set_int('panel-scale', 100);
        panel.showAt(640, 360);
        const firstTile = panel.actor.get_children()[1].get_children()[0];
        settings.set_int('panel-scale', 80);
        await Scripting.sleep(150);
        check(panel.actor.get_children()[1].get_children()[0] === firstTile, 'Scale update rebuilt configured tiles');
        check(Math.abs(bounds(panel.actor).width - reports.find(item => item.percentage === 100).panel.width * .8) < 1,
            'Visible panel did not update to 80%');
        check(Main.modalCount === initialModals, 'Scale update duplicated the input grab');
        check(extension.getSettings().get_int('panel-scale') === 80,
            'Saved percentage could not be read back');
        await clickActor(panel.actor.get_children()[1].get_children()[2]);
        check(panel._itemMenu?.isOpen && panel.visible, 'Scaled empty tile did not receive its click');
        await escape();
        check(!panel.visible && Main.modalCount === initialModals, 'Scaled menu did not release its grabs');
        print('CROSSGESTURES_PANEL_SCALE_LIVE_AND_MENU=passed');

        settings.set_int('panel-scale', 200);
        panel.showAt(global.stage.width - 1, global.stage.height - 1);
        await Scripting.sleep(120);
        await clickActor(panel.actor.get_children()[0].get_children()[1]);
        check(panel._expanded, 'Scaled expand control did not receive its click');
        const area = Main.layoutManager.getWorkAreaForMonitor(global.display.get_current_monitor());
        const expanded = bounds(panel.actor);
        check(expanded.x >= area.x - 1 && expanded.y >= area.y - 1 &&
            expanded.x + expanded.width <= area.x + area.width + 1 &&
            expanded.y + expanded.height <= area.y + area.height + 1,
        'Expanded 200% panel extends off-screen');
        check(settings.get_int('panel-scale') === 200, 'Screen fitting changed the saved percentage');
        await click(10, global.stage.height - 10);
        check(!panel.visible && Main.modalCount === initialModals, 'Outside click on scaled panel did not close it');
        check(JSON.stringify(panel._store.load().config) === saved, 'Scaling changed panel shortcuts');
        print('CROSSGESTURES_PANEL_SCALE_FIT_AND_CONFIG=passed');

        // An external edit can add rows while a compact panel is already
        // visible. The file-monitor refresh must re-fit it around its anchor.
        panel.showAt(global.stage.width - 1, global.stage.height - 1);
        await Scripting.sleep(100);
        const growing = panel._store.load().config;
        growing.pages[0].slots[15] = {id: 'scale-last', type: 'application', label: 'Last', target: '/usr/bin/true'};
        panel._store.save(growing);
        for (let attempt = 0; attempt < 60 && panel.actor.get_children().length !== 6; attempt++)
            await Scripting.sleep(100);
        await Scripting.sleep(150);
        check(panel.actor.get_children().length === 6, 'External configuration did not add four visible rows');
        const reloaded = bounds(panel.actor);
        check(reloaded.x >= area.x - 1 && reloaded.y >= area.y - 1 &&
            reloaded.x + reloaded.width <= area.x + area.width + 1 &&
            reloaded.y + reloaded.height <= area.y + area.height + 1,
        'Configuration refresh left a scaled panel outside the workarea');
        check(Main.modalCount === initialModals, 'Configuration refresh duplicated the modal grab');
        await escape();
        check(!panel.visible && Main.modalCount === initialModals, 'Configuration refresh broke Escape');
        panel._store.save(config);
        check(JSON.stringify(panel._store.load().config) === saved, 'Fixture shortcuts were not restored');
        print('CROSSGESTURES_PANEL_SCALE_CONFIG_REFRESH=passed');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), new TextEncoder().encode(
            JSON.stringify({passed: true, percentages: reports, expandedBounds: expanded, reloadedBounds: reloaded, shortcutsUnchanged: true}, null, 2)));
    } finally {
        panel.close();
        settings.set_int('panel-scale', original);
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
