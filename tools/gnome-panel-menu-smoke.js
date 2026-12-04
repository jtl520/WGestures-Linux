// Native input in the private Shell created by test-gnome-panel-native.py.
// CROSSGESTURES_TRANSFER_REPORT_DIR is reused for this menu-specific report.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

export async function run() {
    let checks = 0;
    const check = (value, message) => { checks++; if (!value) throw new Error(message); };
    const pause = (ms = 180) => Scripting.sleep(ms);
    await pause(1000);
    Main.overview.hide();
    await pause(250);
    check(GLib.get_user_config_dir() !== GLib.build_filenamev([GLib.get_home_dir(), '.config']),
        'A private configuration is required');
    const output = GLib.getenv('CROSSGESTURES_TRANSFER_REPORT_DIR');
    check(output?.startsWith('/'), 'An absolute report directory is required');
    GLib.mkdir_with_parents(output, 0o700);
    const record = Main.extensionManager.lookup('wgestures@yingdev.com');
    check(record?.state === 1, 'The extension must be enabled');
    const panel = record.stateObj._panel;
    const settings = record.stateObj._settings;
    const baselineModals = Main.modalCount;
    const metrics = [];
    const screenshots = [];
    const keyboardReopens = [];
    const desktop = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    const originalAnimations = desktop.get_boolean('enable-animations');
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const bounds = actor => {
        const [x, y] = actor.get_transformed_position();
        const [width, height] = actor.get_transformed_size();
        return {x, y, width, height};
    };
    const move = async actor => {
        const b = bounds(actor);
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), b.x + b.width / 2, b.y + b.height / 2);
        await pause(60);
    };
    const click = async (actor, number = 1) => {
        await move(actor);
        pointer.notify_button(GLib.get_monotonic_time(), number, Clutter.ButtonState.PRESSED);
        await pause(60);
        pointer.notify_button(GLib.get_monotonic_time(), number, Clutter.ButtonState.RELEASED);
        await pause();
    };
    const key = async value => {
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.RELEASED);
        await pause();
    };
    const tile = index => panel._slotActors.find(actor => actor._panelSlot.index === index);
    const actions = () => panel._itemMenu._getMenuItems().filter(item => item.label?.text);
    const action = label => actions().find(item => item.label.text === label);
    const actorOf = item => item.actor ?? item;
    const descendants = actor => [actor, ...actor.get_children().flatMap(descendants)];
    const rgb = color => [color.red, color.green, color.blue, color.alpha];
    const isColor = (color, expected) => rgb(color).every((value, i) => value === expected[i]);
    const assertLabels = expected => {
        check(panel.visible && panel._itemMenu?.isOpen, 'Menu must be open without hiding the panel');
        check(JSON.stringify(actions().map(item => item.label.text)) === JSON.stringify(expected),
            `Unexpected menu actions: ${actions().map(item => item.label.text).join(', ')}`);
        for (const item of actions()) {
            const icons = descendants(actorOf(item)).filter(child => child instanceof St.Icon &&
                child.visible && Boolean(child.icon_name || child.gicon));
            check(icons.length === 1,
                `${item.label.text} must have a visible action icon`);
        }
    };
    const dismiss = async () => {
        await key(Clutter.KEY_Escape);
        check(!panel.visible && !panel._itemMenu?.isOpen && Main.modalCount === baselineModals,
            'Escape must dismiss the panel and menu without leaking a grab');
    };
    const open = async (index, mouseButton = 3, x = 640, y = 360) => {
        panel.close();
        panel.showAt(x, y);
        await pause();
        await click(tile(index), mouseButton);
    };
    const screenshot = async name => {
        const a = bounds(panel.actor), b = bounds(panel._itemMenu.actor);
        const x = Math.max(0, Math.floor(Math.min(a.x, b.x)) - 8);
        const y = Math.max(0, Math.floor(Math.min(a.y, b.y)) - 8);
        const right = Math.min(global.stage.width, Math.ceil(Math.max(a.x + a.width, b.x + b.width)) + 8);
        const bottom = Math.min(global.stage.height, Math.ceil(Math.max(a.y + a.height, b.y + b.height)) + 8);
        const path = GLib.build_filenamev([output, `${name}.png`]);
        const stream = Gio.File.new_for_path(path).replace(null, false, Gio.FileCreateFlags.NONE, null);
        try { await new Shell.Screenshot().screenshot_area(x, y, right - x, bottom - y, stream); }
        finally { stream.close(null); }
        screenshots.push(`${name}.png`);
    };
    const config = panel._store.load().config;
    config.pages = [{id: 'menu-page', name: 'Menu', slots: Array(16).fill(null)}];
    config.activePageId = 'menu-page';
    config.pages[0].slots[0] = {id: 'menu-source', label: 'Browser', type: 'url', target: 'https://example.invalid'};
    let fixtureObserved = false;
    const fixtureSignal = panel._monitor.connect('changed', () => { fixtureObserved = true; });
    panel._store.save(config);
    // A monitor started before the fixture file exists can report its first
    // creation several seconds later. Let setup settle before native clicks.
    for (let attempt = 0; attempt < 60 && !fixtureObserved; attempt++)
        await pause(100);
    check(fixtureObserved, 'Fixture configuration must be observed before testing menu input');
    await pause(250);
    panel._monitor.disconnect(fixtureSignal);
    panel._dirty = true;
    settings.set_string('panel-skin', 'frost');
    settings.set_int('panel-scale', 100);
    settings.set_boolean('panel-default-expanded', false);
    const before = JSON.stringify(panel._store.load().config);
    let launches = 0;
    panel._execute = () => { launches++; }; // Dispatch arbitration only, no real application launch.
    panel._requestFavicon = () => {}; // The fixture is intentionally offline.
    try {
        for (const number of [1, 3]) {
            await open(1, number);
            assertLabels(['启动软件', '打开文件', '打开文件夹', '打开网址', '运行命令']);
            await dismiss();
        }
        print('CROSSGESTURES_MENU_EMPTY_MOUSE_BUTTONS=passed');

        await open(0);
        assertLabels(['编辑', '复制', '剪切', '删除']);
        const copy = actorOf(action('复制'));
        copy.grab_key_focus();
        await key(Clutter.KEY_Down);
        check(actorOf(action('剪切')).contains(global.stage.get_key_focus()), 'Down must reach Cut');
        await key(Clutter.KEY_Up);
        check(copy.contains(global.stage.get_key_focus()), 'Up must return to Copy');
        await key(Clutter.KEY_Return);
        check(panel._clipboard?.mode === 'copy' && panel._clipboard.source.item.id === 'menu-source',
            'Keyboard activation must copy the original shortcut');
        check(panel.visible && !panel._itemMenu?.isOpen && Main.modalCount === baselineModals,
            'Copy must close only the menu and release its grab');
        print('CROSSGESTURES_MENU_KEYBOARD_COPY=passed');

        await open(1, 1);
        assertLabels(['启动软件', '打开文件', '打开文件夹', '打开网址', '运行命令', '粘贴']);
        await screenshot('empty-100');
        await dismiss();
        for (const skin of ['frost', 'graphite']) {
            settings.set_string('panel-skin', skin);
            for (const percentage of [50, 100, 200]) {
                settings.set_int('panel-scale', percentage);
                await open(0);
                assertLabels(['编辑', '复制', '剪切', '粘贴', '删除']);
                const menu = panel._itemMenu;
                check(menu.actor.has_style_class_name('wgestures-item-menu'), 'Menu-specific styling must be applied');
                const surfaceColors = [];
                for (const actor of [menu.actor, menu.box, menu.box.get_parent()]) {
                    const node = actor.get_theme_node();
                    surfaceColors.push(node.get_background_color());
                    const [found, color] = node.lookup_color('-arrow-background-color', false);
                    if (found) surfaceColors.push(color);
                }
                check(surfaceColors.some(color => isColor(color, [48, 55, 65, 255])),
                    `${skin} ${percentage}% menu must use opaque graphite instead of the system popup surface`);
                const edit = actorOf(action('编辑'));
                const foreground = action('编辑').label.get_theme_node().get_foreground_color();
                check(isColor(foreground, [242, 245, 250, 255]), 'Menu label contrast must remain light');
                const danger = action('删除').label.get_theme_node().get_foreground_color();
                check(isColor(danger, [255, 192, 186, 255]), 'Delete must use the subdued danger color');
                await move(edit);
                check(isColor(edit.get_theme_node().get_background_color(), [68, 79, 94, 255]),
                    'Native pointer hover must show the graphite highlight');
                for (const item of actions()) {
                    const label = item.label;
                    const [, natural] = label.get_preferred_width(-1);
                    check(natural <= label.width + 1, `${label.text} must fit without clipping`);
                }
                const scale = panel.actor.scale_x;
                const geometry = {skin, percentage, scale, popup: bounds(menu.actor), row: bounds(edit)};
                const area = Main.layoutManager.getWorkAreaForMonitor(global.display.get_current_monitor());
                const fits = b => b.x >= area.x - 1 && b.y >= area.y - 1 &&
                    b.x + b.width <= area.x + area.width + 1 && b.y + b.height <= area.y + area.height + 1;
                check(geometry.popup.width / scale < 245 && geometry.popup.width / scale >= 180,
                    'Menu should retain compact logical width');
                check(geometry.row.height / scale <= 40 && geometry.row.height / scale >= 27,
                    'Menu rows should remain compact and readable');
                metrics.push(geometry);
                await screenshot(`${skin}-${percentage}`);
                check(fits(geometry.popup), `Centered ${percentage}% menu must fit the monitor: ${JSON.stringify(geometry.popup)}`);
                await dismiss();
            }
        }
        print('CROSSGESTURES_MENU_SKINS_AND_SCALES=passed');

        for (const [x, y] of [[1, 1], [global.stage.width - 1, global.stage.height - 1]]) {
            await open(0, 3, x, y);
            assertLabels(['编辑', '复制', '剪切', '粘贴', '删除']);
            const b = bounds(panel._itemMenu.actor);
            const area = Main.layoutManager.getWorkAreaForMonitor(global.display.get_current_monitor());
            await screenshot(`edge-${x === 1 ? 'top-left' : 'bottom-right'}-200`);
            check(b.x >= area.x - 1 && b.y >= area.y - 1 &&
                b.x + b.width <= area.x + area.width + 1 && b.y + b.height <= area.y + area.height + 1,
            `The scaled menu must stay inside the monitor workarea: ${JSON.stringify({menu: b,
                area: {x: area.x, y: area.y, width: area.width, height: area.height}})}`);
            const clipboardBeforeClick = panel._clipboard;
            await click(actorOf(action('复制')));
            check(panel._clipboard !== clipboardBeforeClick && panel._clipboard?.mode === 'copy' &&
                panel._clipboard.source.item.id === 'menu-source',
            'A repositioned edge menu must dispatch native pointer input to the correct action');
            check(panel.visible && !panel._itemMenu?.isOpen && Main.modalCount === baselineModals,
                'An edge-menu action must close only its menu and release the grab');
            await open(0, 3, x, y);
            await dismiss();
        }
        print('CROSSGESTURES_MENU_SCREEN_EDGES=passed');

        // PopupMenu also listens on its source tile after an action closes it.
        // Reopening that same menu uses Shell's normal animated toggle path.
        desktop.set_boolean('enable-animations', true);
        for (const [name, symbol] of [['return', Clutter.KEY_Return], ['space', Clutter.KEY_space]]) {
            await open(0, 3, global.stage.width - 1, global.stage.height - 1);
            const originalMenu = panel._itemMenu;
            await click(actorOf(action('复制')));
            check(panel.visible && !panel._itemMenu?.isOpen, 'Copy must close the edge menu before keyboard reopening');
            const launchesBeforeKey = launches;
            tile(0).grab_key_focus();
            await key(symbol);
            await pause(300); // Inspect after the native open animation has finished.
            const reopened = panel._itemMenu?.isOpen;
            const state = {key: name, animations: desktop.get_boolean('enable-animations'), reopened,
                reusedMenu: panel._itemMenu === originalMenu, launched: launches - launchesBeforeKey};
            keyboardReopens.push(state);
            if (reopened) {
                state.bounds = bounds(panel._itemMenu.actor);
                const area = Main.layoutManager.getWorkAreaForMonitor(global.display.get_current_monitor());
                await screenshot(`edge-keyboard-${name}-200`);
                check(state.bounds.x >= area.x - 1 && state.bounds.y >= area.y - 1 &&
                    state.bounds.x + state.bounds.width <= area.x + area.width + 1 &&
                    state.bounds.y + state.bounds.height <= area.y + area.height + 1,
                `Animated ${name} reopening must keep the menu onscreen: ${JSON.stringify(state)}`);
                const previousClipboard = panel._clipboard;
                await click(actorOf(action('复制')));
                check(panel._clipboard !== previousClipboard && panel._clipboard?.mode === 'copy' &&
                    !panel._itemMenu?.isOpen && Main.modalCount === baselineModals,
                'A keyboard-reopened menu must retain correct native pointer action targets');
            } else {
                check(!panel.visible && launches === launchesBeforeKey + 1 && Main.modalCount === baselineModals,
                    'A source key must either reopen its menu or launch exactly once without a leaked grab');
            }
        }
        desktop.set_boolean('enable-animations', false);
        print('CROSSGESTURES_MENU_ANIMATED_KEYBOARD_REOPEN=passed');

        settings.set_int('panel-scale', 100);
        const launchesBeforeClick = launches;
        panel.showAt(640, 360);
        await pause();
        await click(tile(0));
        check(launches === launchesBeforeClick + 1 && !panel.visible && Main.modalCount === baselineModals,
            'An ordinary left click must still launch once, without opening a menu');
        check(JSON.stringify(panel._store.load().config) === before, 'Appearance and copy checks must not rewrite shortcuts');
        print('CROSSGESTURES_MENU_ORDINARY_CLICK_AND_CONFIG=passed');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']),
            new TextEncoder().encode(JSON.stringify({passed: true, checks, nativeGroups: 6, metrics, screenshots, keyboardReopens,
                launchDispatchStubbed: true, realNativePointerAndKeyboard: true}, null, 2)));
    } catch (error) {
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']),
            new TextEncoder().encode(JSON.stringify({passed: false, checks, metrics, screenshots, keyboardReopens,
                error: error.message, launchDispatchStubbed: true, realNativePointerAndKeyboard: true}, null, 2)));
        throw error;
    } finally {
        desktop.set_boolean('enable-animations', originalAnimations);
        panel.close();
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
