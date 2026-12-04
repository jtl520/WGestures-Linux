// Native private-Shell command menu/transfer/transport checks. No command runs.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Scripting from 'resource:///org/gnome/shell/ui/scripting.js';

export async function run() {
    let checks = 0;
    const groups = [], metrics = [], dispatched = [], screenshots = [];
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
    check(record?.state === 1, 'Extension must be enabled');
    const panel = record.stateObj._panel, settings = record.stateObj._settings;
    const baselineModals = Main.modalCount;
    const seat = global.stage.get_context().get_backend().get_default_seat();
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const bounds = actor => {
        const [x, y] = actor.get_transformed_position(), [width, height] = actor.get_transformed_size();
        return {x, y, width, height};
    };
    const click = async (actor, number = 1) => {
        const b = bounds(actor);
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), b.x + b.width / 2, b.y + b.height / 2);
        await pause(60);
        pointer.notify_button(GLib.get_monotonic_time(), number, Clutter.ButtonState.PRESSED);
        await pause(60);
        pointer.notify_button(GLib.get_monotonic_time(), number, Clutter.ButtonState.RELEASED);
        await pause();
    };
    const key = async (value, ctrl = false) => {
        if (ctrl) keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Control_L, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.PRESSED);
        keyboard.notify_keyval(GLib.get_monotonic_time(), value, Clutter.KeyState.RELEASED);
        if (ctrl) keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Control_L, Clutter.KeyState.RELEASED);
        await pause();
    };
    const tile = index => panel._slotActors.find(actor => actor._panelSlot.index === index);
    const read = () => panel._store.load().config;
    const actions = () => panel._itemMenu._getMenuItems().filter(item => item.label?.text);
    const action = label => actions().find(item => item.label.text === label);
    const actorOf = item => item.actor ?? item;
    const descendants = actor => [actor, ...actor.get_children().flatMap(descendants)];
    const open = async (index, number = 3, x = 640, y = 360) => {
        panel.close(); panel.showAt(x, y); await pause(); await click(tile(index), number);
        check(panel.visible && panel._itemMenu?.isOpen, 'Native click must open the item menu');
    };
    const dismiss = async () => {
        await key(Clutter.KEY_Escape);
        check(!panel.visible && Main.modalCount === baselineModals, 'Dismiss must release menu input');
    };
    const screenshot = async name => {
        const a = bounds(panel.actor), b = bounds(panel._itemMenu.actor);
        const x = Math.max(0, Math.floor(Math.min(a.x, b.x)) - 8);
        const y = Math.max(0, Math.floor(Math.min(a.y, b.y)) - 8);
        const right = Math.min(global.stage.width, Math.ceil(Math.max(a.x+a.width, b.x+b.width)) + 8);
        const bottom = Math.min(global.stage.height, Math.ceil(Math.max(a.y+a.height, b.y+b.height)) + 8);
        const stream = Gio.File.new_for_path(GLib.build_filenamev([output, name + '.png']))
            .replace(null, false, Gio.FileCreateFlags.NONE, null);
        try { await new Shell.Screenshot().screenshot_area(x, y, right-x, bottom-y, stream); }
        finally { stream.close(null); }
        screenshots.push(name + '.png');
    };
    const command = {id: 'command-source', label: '运行命令示例', type: 'command',
        target: '  printf "%s\\n" "a b" "$HOME" \'中文; $(literal) `literal`\'\nprintf \'done\'\n',
        commandFile: '/tmp/命令 文件/script \'"$().sh ',
        workingDirectory: '/tmp/工作 目录/quote\'"$()` ', keepTerminalOpen: false,
        description: '保留命令原文和完整路径'};
    const sameCommand = (item, id = item?.id) => {
        check(Boolean(item), 'Command item is missing');
        check(Object.keys(item).length === Object.keys(command).length &&
            Object.keys(command).every(key => key === 'id' || item[key] === command[key]), 'Command metadata changed');
        check(item.id === id, 'Command identity changed');
    };
    const config = read();
    config.pages = [{id: 'first', name: 'First', slots: Array(16).fill(null)},
        {id: 'second', name: 'Second', slots: Array(16).fill(null)}];
    config.activePageId = 'first'; config.pages[0].slots[0] = {...command};
    let fixtureObserved = false;
    const monitorId = panel._monitor.connect('changed', () => { fixtureObserved = true; });
    panel._store.save(config);
    for (let attempt = 0; attempt < 60 && !fixtureObserved; attempt++) await pause(100);
    check(fixtureObserved, 'Fixture configuration must settle before native input');
    await pause(250); panel._monitor.disconnect(monitorId); panel._dirty = true;
    settings.set_string('panel-skin', 'frost'); settings.set_int('panel-scale', 100);
    settings.set_boolean('panel-default-expanded', false);
    const originalSubprocess = Gio.Subprocess.new;
    Gio.Subprocess.new = (argv, flags) => {
        // PanelStore uses a real flock helper; preserve normal Shell/storage
        // subprocesses and replace only this feature's external UI/runner.
        if (argv[0] !== 'wgestures') return originalSubprocess(argv, flags);
        check(['--panel-edit', '--run-panel-command'].includes(argv[1]),
            'Unexpected subprocess in command-only fixture');
        dispatched.push({argv: Array.from(argv), flags});
        const process = {
            wait_check_async(_cancel, callback) {
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => { callback(process, {}); return GLib.SOURCE_REMOVE; });
            },
            wait_check_finish() { return true; },
            communicate_utf8_async(_stdin, _cancel, callback) {
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => { callback(process, {}); return GLib.SOURCE_REMOVE; });
            },
            communicate_utf8_finish() { return [true, '', '']; },
            get_successful() { return true; },
        };
        return process;
    };
    try {
        sameCommand(read().pages[0].slots[0], command.id);
        for (const number of [1, 3]) {
            await open(1, number);
            check(JSON.stringify(actions().map(item => item.label.text)) ===
                JSON.stringify(['启动软件', '打开文件', '打开文件夹', '打开网址', '运行命令']),
            'Run command must be the fifth empty-slot action');
            check(action('运行命令')._icon.icon_name === 'utilities-terminal-symbolic', 'Command menu must use a terminal icon');
            await dismiss();
        }
        groups.push('native-left-and-right-empty-menu');

        await open(1, 1);
        await click(actorOf(action('运行命令')));
        check(!panel.visible && !panel._editing && Main.modalCount === baselineModals,
            'Command menu action must close the Shell panel before the editor');
        check(JSON.stringify(dispatched.at(-1).argv) === JSON.stringify(
            ['wgestures', '--panel-edit', '1', '--panel-page', 'first', '--panel-type', 'command']),
        'Native command menu dispatched the wrong editor arguments');
        groups.push('native-menu-command-editor-dispatch');

        for (const skin of ['frost', 'graphite']) {
            settings.set_string('panel-skin', skin);
            for (const percentage of [50, 100, 200]) {
                settings.set_int('panel-scale', percentage);
                await open(1, 1);
                const menu = panel._itemMenu, row = actorOf(action('运行命令'));
                const b = bounds(menu.actor), r = bounds(row), scale = panel.actor.scale_x;
                const area = Main.layoutManager.getWorkAreaForMonitor(global.display.get_current_monitor());
                const colors = [menu.actor, menu.box, menu.box.get_parent()].flatMap(actor => {
                    const node = actor.get_theme_node();
                    const [found, color] = node.lookup_color('-arrow-background-color', false);
                    return found ? [node.get_background_color(), color] : [node.get_background_color()];
                });
                check(colors.some(c => c.red === 48 && c.green === 55 && c.blue === 65 && c.alpha === 255),
                    'Command menu must retain the opaque graphite surface');
                for (const item of actions()) {
                    const [, natural] = item.label.get_preferred_width(-1);
                    check(natural <= item.label.width + 1, 'Scaled command menu label is clipped');
                    check(descendants(actorOf(item)).filter(a => a instanceof St.Icon && a.visible).length === 1,
                        'Each action must retain one visible icon');
                }
                check(b.width/scale >= 180 && b.width/scale < 245 && r.height/scale >= 27 && r.height/scale <= 40,
                    'Command menu lost its compact width or row height');
                check(b.x >= area.x-1 && b.y >= area.y-1 && b.x+b.width <= area.x+area.width+1 &&
                    b.y+b.height <= area.y+area.height+1, 'Scaled fifth menu item is outside the work area');
                metrics.push({skin, percentage, scale, menu: b, commandRow: r});
                await screenshot(`${skin}-${percentage}`); await dismiss();
            }
        }
        groups.push('command-menu-skins-and-scales');

        settings.set_int('panel-scale', 100);
        panel.showAt(640, 360); await pause();
        const beforeLaunch = dispatched.length;
        await click(tile(0));
        check(dispatched.length === beforeLaunch+1 && !panel.visible, 'Native command click must launch once');
        const launch = dispatched.at(-1).argv;
        check(launch.length === 3 && launch[0] === 'wgestures' && launch[1] === '--run-panel-command',
            'Native launch must use one JSON payload argument');
        sameCommand(JSON.parse(launch[2]), command.id);
        groups.push('native-command-launch-lossless-json');

        await open(0); await click(actorOf(action('复制')));
        await click(panel._pageNext);
        tile(0).grab_key_focus(); await key(Clutter.KEY_v, true);
        let copied = read().pages[1].slots[0];
        sameCommand(copied);
        check(copied.id !== command.id, 'Copy must create a fresh command identity');
        sameCommand(read().pages[0].slots[0], command.id);
        groups.push('native-command-copy-across-pages');
        const copiedId = copied.id;
        tile(0).grab_key_focus(); await key(Clutter.KEY_x, true);
        check(tile(0).opacity < 255 && read().pages[1].slots[0] !== null, 'Cut must defer source deletion');
        await click(panel._pagePrevious);
        tile(1).grab_key_focus(); await key(Clutter.KEY_v, true);
        check(read().pages[1].slots[0] === null && panel._clipboard === null, 'Cut must atomically clear its source');
        sameCommand(read().pages[0].slots[1], copiedId);
        sameCommand(read().pages[0].slots[0], command.id);
        groups.push('native-command-cut-across-pages');
        panel.close(); await pause();
        check(Main.modalCount === baselineModals, 'Command checks leaked a modal grab');
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), new TextEncoder().encode(
            JSON.stringify({passed: true, checks, groups, nativeGroups: groups.length, metrics, screenshots, dispatched,
                nativeShell: true, nativePointerAndKeyboard: true, helperSubprocessStubbed: true,
                commandsActuallyExecuted: false, productionProfileModified: false}, null, 2)));
    } catch (error) {
        GLib.file_set_contents(GLib.build_filenamev([output, 'report.json']), new TextEncoder().encode(
            JSON.stringify({passed: false, checks, groups, metrics, screenshots, dispatched, error: error.message}, null, 2)));
        throw error;
    } finally {
        Gio.Subprocess.new = originalSubprocess;
        panel.close();
        await Main.extensionManager.disableExtension(record.uuid);
    }
}
