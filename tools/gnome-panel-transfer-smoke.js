// Private headless GNOME smoke. Set CROSSGESTURES_TRANSFER_REPORT_DIR.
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
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']), 'Private configuration required');
    const output = GLib.getenv('CROSSGESTURES_TRANSFER_REPORT_DIR');
    check(output?.startsWith('/'), 'Absolute report directory required');
    GLib.mkdir_with_parents(output, 0o700);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'Extension must be enabled');
    const panel = record.stateObj._panel;
    const settings = record.stateObj._settings;
    const initialModals = Main.modalCount;
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const wait = (ms = 180) => Scripting.sleep(ms);
    const center = actor => {
        const [x, y] = actor.get_transformed_position(); const [w, h] = actor.get_transformed_size();
        return [x + w / 2, y + h / 2];
    };
    const move = async (x, y) => { pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y); await wait(40); };
    const button = (number, pressed) => pointer.notify_button(GLib.get_monotonic_time(), number, pressed ? Clutter.ButtonState.PRESSED : Clutter.ButtonState.RELEASED);
    const click = async (actor, number = 1) => { await move(...center(actor)); button(number, true); await wait(60); button(number, false); await wait(); };
    const key = async (value, ctrl = false) => {
        if (ctrl) keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Control_L, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.RELEASED);
        if (ctrl) keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Control_L, Clutter.KeyState.RELEASED);
        await wait();
    };
    const tile = index => panel._slotActors.find(actor => actor._panelSlot.index === index);
    const read = () => panel._store.load().config;
    const digest = () => JSON.stringify(read());
    const active = () => read().pages.find(page => page.id === read().activePageId);
    const steady = () => check(panel.visible && !panel._dragging && Main.modalCount === initialModals, 'Drag left panel hidden or leaked a grab');
    const beginDrag = async (source, target, refreshPressed = false) => {
        const [sx, sy] = center(source); const [tx, ty] = Array.isArray(target) ? target : center(target);
        await move(sx, sy); button(1, true); await wait(90);
        if (refreshPressed) {
            panel._refreshContents();
            check(tile(source._panelSlot.index) === source, 'Refresh destroyed the tile before the drag threshold');
        }
        for (let i = 1; i <= 8; i++) await move(sx + (tx - sx) * i / 8, sy + (ty - sy) * i / 8);
        check(panel._dragging, 'Native DND threshold did not start a drag');
    };
    const drag = async (source, target) => { await beginDrag(source, target); button(1, false); await wait(400); steady(); };
    const menuAction = async label => {
        check(panel._itemMenu?.isOpen, 'Item menu is not open');
        const action = panel._itemMenu._getMenuItems().find(item => item.label?.text === label);
        check(action, `Missing menu action ${label}`);
        await click(action.actor ?? action);
    };
    Main.overview.hide();
    const config = panel._store.load().config;
    config.pages = [{id: 'first', name: 'First', slots: Array(16).fill(null)}, {id: 'second', name: 'Second', slots: Array(16).fill(null)}];
    config.activePageId = 'first';
    config.pages[0].slots[0] = {id: 'a', label: 'Alpha', type: 'application', target: '/usr/bin/true', arguments: '--a', description: 'Complete metadata'};
    config.pages[0].slots[1] = {id: 'b', label: 'Beta', type: 'application', target: '/usr/bin/false'};
    panel._store.save(config);
    settings.set_string('panel-skin', 'frost');
    settings.set_boolean('panel-default-expanded', false);
    let launches = 0;
    let disabled = false;
    panel._execute = () => { launches++; }; // Check click arbitration without launching real apps.
    panel._dirty = true;
    try {
        panel.showAt(640, 360); await wait(300);
        const originalTile = tile(0);
        await beginDrag(originalTile, tile(2), true);
        panel._store.update(value => { value.pages[1].name = 'Concurrent page edit'; });
        panel._refreshContents();
        settings.set_int('panel-scale', 125);
        check(tile(0) === originalTile && panel._dragging, 'Refresh or scale rebuilt the active drag source');
        button(1, false); await wait(400); steady();
        check(active().slots[0] === null && active().slots[2].id === 'a', 'Drag to empty did not move');
        await drag(tile(2), tile(1));
        check(active().slots[1].id === 'a' && active().slots[2].id === 'b', 'Occupied drag did not swap');
        check(launches === 0, 'Dragging launched an item');
        print('CROSSGESTURES_TRANSFER_MOVE_SWAP=passed');

        const stable = digest();
        await beginDrag(tile(1), [10, 680]); button(1, false); await wait(400); steady();
        check(digest() === stable, 'External drop changed configuration');
        const origin = center(tile(1));
        await beginDrag(tile(1), tile(2)); await move(...origin); button(1, false); await wait(400); steady();
        check(digest() === stable, 'Same-slot drop changed configuration');
        await beginDrag(tile(1), tile(2)); await key(Clutter.KEY_Escape); await wait(350); button(1, false); await wait(); steady();
        check(digest() === stable && launches === 0, 'Escape cancellation changed configuration or launched');
        check(!panel._acceptSlotDrop({owner: panel, snapshot: tile(1)._panelSlot}, tile(2)._panelSlot), 'Forged drop source accepted');
        print('CROSSGESTURES_TRANSFER_CANCEL=passed');

        await click(tile(1), 3); await menuAction('复制');
        const copied = panel._clipboard.source.item;
        panel.close(); panel.showAt(640, 360); await wait();
        await click(panel._pageNext);
        tile(0).grab_key_focus(); await key(Clutter.KEY_v, true);
        tile(1).grab_key_focus(); await key(Clutter.KEY_v, true);
        let second = read().pages[1];
        check(second.slots[0].id !== copied.id && second.slots[0].id !== second.slots[1].id, 'Repeated copy did not create fresh IDs');
        check(second.slots[0].arguments === copied.arguments && second.slots[0].description === copied.description, 'Copy lost metadata');
        panel.actor.grab_key_focus(); const noFocus = digest(); await key(Clutter.KEY_v, true);
        check(digest() === noFocus, 'Paste without a focused tile mutated data');
        print('CROSSGESTURES_TRANSFER_COPY_AND_FOCUS=passed');

        tile(0).grab_key_focus(); await key(Clutter.KEY_x, true);
        check(tile(0).opacity < 255 && read().pages[1].slots[0] !== null, 'Cut must only dim the source');
        await click(panel._pagePrevious);
        await click(tile(0)); await menuAction('粘贴');
        check(read().pages[1].slots[0] === null && read().pages[0].slots[0] !== null && panel._clipboard === null, 'Cut did not atomically move and clear its buffer');
        print('CROSSGESTURES_TRANSFER_CUT_ACROSS_PAGES=passed');

        tile(1).grab_key_focus(); await key(Clutter.KEY_x, true);
        tile(2).grab_key_focus(); await key(Clutter.KEY_v, true);
        check(panel._itemMenu?.isOpen, 'Occupied paste did not ask for confirmation');
        const beforeCancel = digest(); await menuAction('取消');
        check(digest() === beforeCancel && panel._clipboard?.mode === 'cut', 'Cancel lost source or cut buffer');
        tile(2).grab_key_focus(); await key(Clutter.KEY_v, true);
        await menuAction('确认替换此格子');
        check(active().slots[1] === null && active().slots[2].id === 'a' && panel._clipboard === null, 'Confirmed replacement failed');
        print('CROSSGESTURES_TRANSFER_REPLACE_CONFIRM=passed');

        for (const percent of [50, 200]) {
            settings.set_int('panel-scale', percent); await wait();
            await drag(tile(2), tile(3)); await drag(tile(3), tile(2));
            check(active().slots[2].id === 'a' && launches === 0, 'Scaled drag failed or launched');
        }
        print('CROSSGESTURES_TRANSFER_SCALE=passed');
        settings.set_int('panel-scale', 100); await wait();
        const [x, y] = panel.actor.get_transformed_position(); const [w, h] = panel.actor.get_transformed_size();
        const file = Gio.File.new_for_path(GLib.build_filenamev([output, 'panel-transfer.png']));
        const stream = file.replace(null, false, Gio.FileCreateFlags.NONE, null);
        try { await new Shell.Screenshot().screenshot_area(Math.floor(x) - 5, Math.floor(y) - 5, Math.ceil(w) + 10, Math.ceil(h) + 10, stream); }
        finally { stream.close(null); }
        await click(tile(2));
        check(launches === 1 && !panel.visible && Main.modalCount === initialModals, 'Ordinary release click did not launch exactly once');
        panel.showAt(640, 360); await wait();
        await beginDrag(tile(2), tile(3));
        await Main.extensionManager.disableExtension(record.uuid); disabled = true;
        await wait(400); button(1, false); await wait();
        check(!panel.actor && Main.modalCount === initialModals, 'Disabling during drag retained actors or grabs');
        print('CROSSGESTURES_TRANSFER_DRAG_DESTROY=passed');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), new TextEncoder().encode(JSON.stringify({passed: true, nativeGroups: 7, launchDispatchStubbed: true}, null, 2)));
    } finally { panel.close(); if (!disabled) await Main.extensionManager.disableExtension(record.uuid); }
}
