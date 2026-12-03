// Run only in the private Shell created by gnome-shell-test-tool --headless.
// CROSSGESTURES_PAGES_REPORT_DIR must point to an absolute results directory.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

function check(value, message) { if (!value) throw new Error(message); }

export async function run() {
    await Scripting.sleep(1000);
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']),
        'This smoke requires a private configuration');
    const output = GLib.getenv('CROSSGESTURES_PAGES_REPORT_DIR');
    check(output?.startsWith('/'), 'Set an absolute pages report directory');
    GLib.mkdir_with_parents(output, 0o700);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension must be enabled');
    const panel = record.stateObj._panel;
    const settings = record.stateObj._settings;
    const baselineModals = Main.modalCount;
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const pause = () => Scripting.sleep(200);
    const clickActor = async actor => {
        const [x, y] = actor.get_transformed_position();
        const [w, h] = actor.get_transformed_size();
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x + w / 2, y + h / 2);
        await Scripting.sleep(60);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.PRESSED);
        await Scripting.sleep(60);
        pointer.notify_button(GLib.get_monotonic_time(), 1, Clutter.ButtonState.RELEASED);
        await pause();
    };
    const scroll = async direction => {
        const [x, y] = panel.actor.get_transformed_position();
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x + 30, y + 25);
        await Scripting.sleep(60);
        pointer.notify_discrete_scroll(GLib.get_monotonic_time(), direction, Clutter.ScrollSource.WHEEL);
        await pause();
    };
    const read = () => JSON.parse(new TextDecoder().decode(GLib.file_get_contents(panel._store.path)[1]));
    const verify = (index, count) => {
        check(panel.visible, 'Panel unexpectedly closed');
        check(panel._config.pages.length === count, 'Unexpected page count');
        check(panel._config.activePageId === panel._config.pages[index].id, 'Incorrect active page');
        check(panel._pagePositionLabel.text === `${index + 1} / ${count} 页`, 'Incorrect page indicator');
        check(Main.modalCount === baselineModals + 1, 'Unexpected panel grab count');
    };
    const screenshot = async name => {
        const [x, y] = panel.actor.get_transformed_position();
        const [w, h] = panel.actor.get_transformed_size();
        const file = Gio.File.new_for_path(GLib.build_filenamev([output, `${name}.png`]));
        const stream = file.replace(null, false, Gio.FileCreateFlags.NONE, null);
        try {
            await new Shell.Screenshot().screenshot_area(Math.max(0, Math.floor(x) - 5),
                Math.max(0, Math.floor(y) - 5), Math.ceil(w) + 10, Math.ceil(h) + 10, stream);
        } finally { stream.close(null); }
    };
    Main.overview.hide();
    const legacy = {schemaVersion: 1, slots: Array(16).fill(null)};
    legacy.slots[0] = {id: 'legacy-app', label: 'Legacy shortcut', type: 'application', target: '/usr/bin/true'};
    legacy.slots[4] = {id: 'legacy-folder', label: 'Legacy folder', type: 'folder', target: '/tmp'};
    GLib.mkdir_with_parents(panel._store.directory, 0o700);
    GLib.file_set_contents(panel._store.path, new TextEncoder().encode(JSON.stringify(legacy)));
    settings.set_boolean('panel-default-expanded', false);
    settings.set_string('panel-skin', 'frost');
    panel._dirty = true;
    try {
        panel.showAt(640, 360);
        await pause();
        verify(0, 1);
        check(panel.actor.get_children().length === 4, 'Migrated panel must keep two occupied rows');
        check(panel._config.pages[0].slots[4].id === 'legacy-folder', 'Legacy slot moved');
        check(read().schemaVersion === 1, 'Reading legacy data rewrote the source');
        check(!panel._pageDelete.reactive, 'Last page delete must be disabled');
        await screenshot('legacy-page');
        print('CROSSGESTURES_PANEL_PAGES_MIGRATION=passed');

        await clickActor(panel.actor.get_children()[0].get_children()[1]);
        check(panel._expanded, 'Expand button failed');
        await clickActor(panel._pageAdd);
        verify(1, 2);
        const secondId = panel._config.activePageId;
        check(panel._expanded && panel.actor.get_children().length === 6, 'New page lost expanded state');
        const saved = read();
        check(saved.schemaVersion === 2 && !Object.hasOwn(saved, 'slots'), 'Page save did not emit v2');
        check(saved.pages[1].slots.length === 16 && saved.pages[1].slots.every(slot => slot === null), 'New page must have 16 empty slots');
        check(JSON.stringify(saved.pages[0].slots) === JSON.stringify(legacy.slots), 'Adding a page changed legacy items');
        await screenshot('second-expanded');
        await clickActor(panel._pagePrevious);
        verify(0, 2);
        check(!panel._pagePrevious.reactive && panel._expanded, 'First-page boundary or expansion is wrong');
        await clickActor(panel._pageNext);
        verify(1, 2);
        check(!panel._pageNext.reactive, 'Last-page boundary is wrong');
        print('CROSSGESTURES_PANEL_PAGES_ADD_AND_BUTTONS=passed');

        await scroll(Clutter.ScrollDirection.UP);
        verify(0, 2);
        await scroll(Clutter.ScrollDirection.UP);
        verify(0, 2);
        await scroll(Clutter.ScrollDirection.DOWN);
        verify(1, 2);
        await scroll(Clutter.ScrollDirection.DOWN);
        verify(1, 2);
        await clickActor(panel.actor.get_children()[1].get_children()[0]);
        check(panel._itemMenu?.isOpen, 'Empty-slot menu did not open');
        await scroll(Clutter.ScrollDirection.UP);
        check(panel._config.activePageId === secondId, 'Scroll changed page while menu was open');
        panel._itemMenu.close();
        await pause();
        panel._editing = true;
        await scroll(Clutter.ScrollDirection.UP);
        check(panel._config.activePageId === secondId, 'Scroll changed page while editor was active');
        panel._editing = false;
        print('CROSSGESTURES_PANEL_PAGES_SCROLL=passed');

        panel.close();
        panel.showAt(640, 360);
        await pause();
        verify(1, 2);
        check(!panel._expanded && panel.actor.get_children().length === 3, 'Reopen did not restore collapsed default');
        check(read().activePageId === secondId, 'Active page was not persisted');
        settings.set_boolean('panel-default-expanded', true);
        panel.close();
        panel.showAt(640, 360);
        await pause();
        verify(1, 2);
        check(panel._expanded && panel.actor.get_children().length === 6, 'Reopen did not restore expanded default');
        print('CROSSGESTURES_PANEL_PAGES_DEFAULT_AND_REOPEN=passed');

        await clickActor(panel._pageDelete);
        check(panel._itemMenu?.isOpen && read().pages.length === 2, 'Delete must wait for confirmation');
        await clickActor(panel._itemMenu._getMenuItems()[1].actor);
        verify(1, 2);
        await clickActor(panel._pageDelete);
        await clickActor(panel._itemMenu._getMenuItems()[0].actor);
        verify(0, 1);
        check(panel._expanded && !panel._pageDelete.reactive, 'Deleting page broke expansion or last-page guard');
        check(JSON.stringify(read().pages[0].slots) === JSON.stringify(legacy.slots), 'Deleting another page changed preserved shortcuts');
        await screenshot('remaining-page');
        print('CROSSGESTURES_PANEL_PAGES_DELETE_CONFIRM=passed');
        panel.close();
        check(Main.modalCount === baselineModals, 'Panel left a modal grab');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), new TextEncoder().encode(JSON.stringify({
            passed: true, nativeGroups: 5, migration: true, nativeButtonsAndWheel: true,
            reopenDefaultAndSavedPage: true, deleteConfirmation: true, preservedLegacySlots: true,
        }, null, 2)));
    } finally {
        panel.close();
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
