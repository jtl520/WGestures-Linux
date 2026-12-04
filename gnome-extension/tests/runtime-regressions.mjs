import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {createDefaultPanel, expandDesktopExec, panelPage, PANEL_SLOT_COUNT, validPanelTarget, panelItemsEqual, panelSlotSnapshot, movePanelSlot, pastePanelSlot} from '../core/panel.js';
import {createDefaultConfig, normalizeConfig} from '../core/config.js';

// Exercise the production classes with desktop actors supplied by the fixture.
// GI imports are deliberately not emulated; native GI storage/parsing has its
// own gjs test, and the Shell smoke test covers a real compositor.
function productionClass(relative, name, globals) {
    const url = new URL(relative, import.meta.url);
    // vm.Script has no module scope. Supply the same resource URL as the module loader.
    const source = readFileSync(url, 'utf8').replaceAll('import.meta.url', JSON.stringify(url.href));
    const declaration = new RegExp(`export (?:default )?class ${name}\\b`);
    const offset = source.search(declaration);
    assert.notEqual(offset, -1);
    const body = source.slice(offset).replace(declaration, `class ${name}`);
    return vm.runInNewContext(`${body}\n${name};`, globals, {filename: relative});
}

class Actor {
    constructor(properties = {}) { Object.assign(this, properties); this.animations = []; }
    connect() {}
    set_position(x, y) { this.position = [x, y]; }
    set_scale(x, y) { this.scale = [x, y]; }
    set_size() {}
    remove_all_transitions() { this.animations = []; }
    hide() { this.visible = false; }
    show() { this.visible = true; }
    queue_repaint() {}
    ease(options) { this.animations.push(options); }
}

function extensionFixture() {
    const current = {id: 22, get_id() { return this.id; }, activate() { this.activated = true; }};
    const windows = [current];
    const shell = {
        get_window_actors: () => windows.map(meta_window => ({meta_window})),
        get_current_time: () => 123,
        get_pointer: () => [100, 200],
        display: {focus_window: current},
        stage: {width: 1920, height: 1080, get_actor_at_pos: () => null},
    };
    const main = {uiGroup: {add_child() {}}, sessionMode: {isLocked: false, isGreeter: false}};
    const Overlay = productionClass('../shell/overlay.js', 'GestureOverlay', {
        St: {DrawingArea: Actor, Label: Actor}, Main: main, global: shell,
        Clutter: {AnimationMode: {EASE_OUT_QUAD: 1}},
    });
    const ExtensionClass = productionClass('../extension.js', 'WGesturesExtension', {
        Extension: class {}, Main: main, global: shell,
        Clutter: {PickMode: {REACTIVE: 1}},
        actionDisplayName: action => action.name || '',
    });
    const instance = new ExtensionClass();
    instance._overlay = new Overlay({get_boolean: () => true, get_int: () => 300});
    instance._overlay.begin(10, 20);
    instance._overlay.addPoint(80, 20);
    instance._gestureOpen = true;
    instance._panel = {containsActor: () => false, close() {}};
    instance._identityForWindow = window => ({wmClass: window?.id ?? null});
    const calls = [];
    instance._executor = {execute: (action, context) => calls.push({action, context})};
    return {instance, calls, current, windows, main, shell};
}

const tests = [];
const test = (name, run) => tests.push({name, run});
const execute = (instance, action, windowId) => JSON.parse(instance.ExecuteAction(JSON.stringify({action, context: {windowId}})));

test('gesture on an unfocused window keeps the picked target through release', () => {
    const {instance, calls, current, windows, shell} = extensionFixture();
    const target = {id: 33, get_id() { return this.id; }, activate() { this.activated = true; }};
    windows.push(target);
    const windowActor = {get_meta_window: () => target};
    const container = {get_parent: () => windowActor};
    shell.stage.get_actor_at_pos = () => ({get_parent: () => container});
    const context = JSON.parse(instance.BeginGesture());
    assert.equal(context.windowId, target.id);
    assert.equal(context.identity.wmClass, target.id);
    assert.equal(shell.display.focus_window, current);
    // Releasing over a different surface must not retarget the action.
    shell.stage.get_actor_at_pos = () => ({get_meta_window: () => current});
    assert.equal(execute(instance, {type: 'WindowAction', operation: 'toggle-above'}, context.windowId).ok, true);
    assert.equal(calls[0].context.window, target);
    assert.equal(current.activated, undefined);
});

test('non-window surfaces retain focused-window fallback and panel passthrough', () => {
    const {instance, current, shell} = extensionFixture();
    shell.stage.get_actor_at_pos = () => ({get_parent: () => null});
    assert.equal(JSON.parse(instance.BeginGesture()).windowId, current.id);
    instance._panel.containsActor = () => true;
    assert.equal(JSON.parse(instance.BeginGesture()).passthrough, true);
});

test('Ctrl panel requests toggle and recheck lock, pause, settings and editor state', () => {
    const {instance, main} = extensionFixture();
    const settings = {enabled: true, paused: false, 'ctrl-panel-enabled': true};
    instance._settings = {get_boolean: key => settings[key]};
    const points = [];
    instance._panel = {visible: false, toggleAt(x, y) { points.push([x, y]); this.visible = !this.visible; },
        _itemMenu: {isOpen: false}};
    instance._gestureOpen = false;
    assert.equal(instance.TogglePanelFromCtrl(), '{}');
    assert.deepEqual(points, [[100, 200]]);
    assert.equal(instance._panel.visible, true);
    instance.TogglePanelFromCtrl();
    assert.equal(instance._panel.visible, false, 'A second Ctrl tap must close the panel');
    assert.equal(points.length, 2);
    for (const [target, key, value] of [
        [settings, 'enabled', false], [settings, 'paused', true],
        [settings, 'ctrl-panel-enabled', false], [main.sessionMode, 'isLocked', true],
        [main.sessionMode, 'isGreeter', true], [instance, '_gestureOpen', true],
        [instance._panel, '_editing', true], [instance._panel, '_dragging', true],
        [instance._panel, '_pressedTile', {}], [instance._panel._itemMenu, 'isOpen', true],
    ]) {
        const original = target[key];
        target[key] = value;
        instance.TogglePanelFromCtrl();
        assert.equal(points.length, 2, `Blocked Ctrl request toggled during ${key}`);
        target[key] = original;
    }
    instance.TogglePanelFromCtrl();
    assert.equal(points.length, 3);
    assert.equal(instance._panel.visible, true);
});

test('closing the panel repicks the window underneath its outside-click shield', () => {
    const {instance, current, shell} = extensionFixture();
    const target = {get_id: () => 44};
    let panelOpen = true;
    shell.stage.get_actor_at_pos = () => panelOpen ? {get_parent: () => null} : {get_meta_window: () => target};
    instance._panel.close = () => { panelOpen = false; };
    assert.equal(JSON.parse(instance.BeginGesture()).windowId, 44);
    assert.equal(shell.display.focus_window, current);
});

test('closed captured window cancels every window-targeted action', () => {
    for (const type of ['ShortcutAction', 'CopyAction', 'PasteAction', 'WindowAction']) {
        const {instance, calls, current} = extensionFixture();
        assert.equal(execute(instance, {type, accelerator: 'Ctrl+W'}, 11).ok, false);
        assert.equal(calls.length, 0);
        assert.equal(current.activated, undefined);
        assert.equal(instance._gestureOpen, false);
        assert.equal(instance._overlay._area.visible, false);
    }
});

test('successful action keeps path and label until fade completes', () => {
    const {instance, calls, current} = extensionFixture();
    assert.equal(execute(instance, {type: 'ShortcutAction', accelerator: 'Ctrl+C', name: 'Copy'}, 22).ok, true);
    assert.equal(current.activated, true);
    assert.equal(calls[0].context.window, current);
    assert.equal(instance._gestureOpen, false);
    assert.equal(instance._overlay._points.length, 2);
    assert.equal(instance._overlay._area.visible, true);
    assert.equal(instance._overlay._label.visible, true);
    assert.equal(instance._overlay._label.text, 'Copy');
    instance._overlay._area.animations[0].onComplete();
    assert.equal(instance._overlay._area.visible, false);
    assert.equal(instance._overlay._label.visible, false);
    assert.equal(instance._overlay._points.length, 0);
});

test('short click or canceled gesture still clears immediately', () => {
    const {instance, calls} = extensionFixture();
    instance.EndGesture();
    assert.equal(instance._gestureOpen, false);
    assert.equal(instance._overlay._points.length, 0);
    assert.equal(instance._overlay._area.visible, false);
    assert.equal(calls.length, 0);
});

test('hiding the trail preserves action execution and the independent name label', () => {
    const {instance, calls} = extensionFixture();
    const overlay = instance._overlay;
    overlay._settings.get_boolean = key => key !== 'show-path';
    overlay._area.get_context = () => assert.fail('hidden trail attempted to paint');
    overlay._repaint();
    assert.equal(execute(instance, {type: 'CopyAction', name: '复制'}, 22).ok, true);
    assert.equal(calls.length, 1);
    assert.equal(overlay._label.visible, true);
    assert.equal(overlay._label.text, '复制');
});

test('global shortcut without an original window and non-window command remain supported', () => {
    for (const [action, id] of [[{type: 'ShortcutAction', accelerator: '<Super>d'}, null], [{type: 'CommandAction', command: 'example'}, 11]]) {
        const {instance, calls} = extensionFixture();
        assert.equal(execute(instance, action, id).ok, true);
        assert.equal(calls.length, 1);
    }
});

test('lock or executor failure clears pending gesture without success feedback', () => {
    for (const locked of [true, false]) {
        const {instance, main} = extensionFixture();
        main.sessionMode.isLocked = locked;
        if (!locked) instance._executor.execute = () => { throw new Error('injection failed'); };
        assert.equal(execute(instance, {type: 'CopyAction'}, 22).ok, false);
        assert.equal(instance._overlay._area.visible, false);
        assert.equal(instance._overlay._label.visible, false);
        assert.equal(instance._gestureOpen, false);
    }
});

function panelFixture(application = null, editorFailure = null) {
    const launched = [], errors = [];
    const parsed = [];
    const parserValues = new Map([
        ['--extra', ['--extra']],
        ['/usr/bin/env FIXED=1 /usr/bin/program --fixed %U', ['/usr/bin/env', 'FIXED=1', '/usr/bin/program', '--fixed', '%U']],
    ]);
    const Panel = productionClass('../shell/panel.js', 'QuickPanel', {
        validPanelTarget, expandDesktopExec, panelPage, PANEL_SLOT_COUNT,
        global: {create_app_launch_context() {}, get_current_time: () => 1},
        Main: {notifyError: (...args) => errors.push(args)},
        Gio: {DesktopAppInfo: {new: () => application},
            SubprocessFlags: {NONE: 0, STDOUT_SILENCE: 1, STDERR_SILENCE: 2},
            Subprocess: {new: argv => {
                launched.push(Array.from(argv));
                return {
                    wait_check_async(_cancel, callback) { callback(this, {}); },
                    wait_check_finish() { if (editorFailure) throw editorFailure; return true; },
                };
            }},
            SubprocessLauncher: class { set_cwd() {} spawnv(argv) { launched.push(Array.from(argv)); } }},
        GLib: {
            shell_parse_argv: text => {
                parsed.push(text);
                if (!text.trim()) throw new Error('Text was empty');
                if (!parserValues.has(text)) throw new Error('Unexpected parser input: ' + text);
                return [true, parserValues.get(text)];
            },
            path_get_dirname: () => '/usr/bin',
        },
    });
    const instance = Object.create(Panel.prototype);
    instance._config = createDefaultPanel();
    instance._resolveExecutable = target => target;
    return {instance, launched, errors, parsed};
}

function panelInputFixture(area = {x: 0, y: 0, width: 1920, height: 1080}) {
    const previousFocus = {};
    const state = {focus: previousFocus, grabs: 0, order: [], percentage: 100,
        width: 300, height: 200, reloads: 0, errors: [], generatedPageIds: 0, idle: []};
    const stage = {
        get_key_focus: () => state.focus,
        set_key_focus: actor => { state.focus = actor; },
        get_event_actor: event => event.target,
    };
    const Panel = productionClass('../shell/panel.js', 'QuickPanel', {
        panelPage, PANEL_SLOT_COUNT, panelItemsEqual, panelSlotSnapshot, movePanelSlot, pastePanelSlot,
        GLib: {uuid_string_random: () => `generated-${++state.generatedPageIds}`,
            idle_add: (_priority, callback) => { state.idle.push(callback); return state.idle.length; }},
        Clutter: {EVENT_STOP: 1, EVENT_PROPAGATE: 0,
            EventType: {BUTTON_PRESS: 'press', BUTTON_RELEASE: 'release', KEY_PRESS: 'key', SCROLL: 'scroll'}, KEY_Escape: 'Escape',
            ModifierType: {CONTROL_MASK: 4},
            ScrollDirection: {UP: 'up', DOWN: 'down', LEFT: 'left', RIGHT: 'right', SMOOTH: 'smooth'}},
        Shell: {ActionMode: {POPUP: 'popup'}},
        Mtk: {Rectangle: class { constructor(properties) { Object.assign(this, properties); } }},
        global: {stage, display: {get_monitor_index_for_rect: () => 0,
            get focus_window() { return state.window; }}},
        Main: {
            notifyError: (...args) => state.errors.push(args),
            layoutManager: {getWorkAreaForMonitor: () => area},
            pushModal: (actor, options) => {
                assert.equal(options.actionMode, 'popup');
                state.grabs++;
                const grab = {previousFocus: state.focus};
                state.focus = actor;
                return grab;
            },
            popModal: grab => {
                state.order.push('panel');
                state.grabs--;
                state.focus = grab.previousFocus;
            },
        },
    });
    const instance = Object.create(Panel.prototype);
    instance.actor = new Actor({visible: false});
    instance._inputShield = new Actor({visible: false});
    instance.actor.get_preferred_width = () => [state.width, state.width];
    instance.actor.get_preferred_height = () => [state.height, state.height];
    instance._reload = () => {
        state.reloads++;
        if (state.pendingHeight !== undefined) state.height = state.pendingHeight;
        instance._dirty = false;
    };
    instance._refreshAppearance = instance._applyMonitorLayout = () => {};
    instance._expanded = false;
    instance._scrollDelta = 0;
    instance._settings = {get_int: () => state.percentage,
        get_boolean: () => state.defaultExpanded ?? false};
    instance._config = {};
    instance._itemMenu = {actor: {}, close: () => state.order.push('menu')};
    return {instance, state, previousFocus};
}

function panelPagesFixture() {
    const fixture = panelInputFixture();
    const {instance, state} = fixture;
    const copy = value => JSON.parse(JSON.stringify(value));
    state.saved = createDefaultPanel();
    state.saved.pages.push({id: 'second', name: 'Second', slots: Array(16).fill(null)});
    state.saves = 0;
    instance._config = copy(state.saved);
    instance._store = {
        load: () => ({config: copy(state.saved)}),
        save: value => { state.saved = copy(value); state.saves++; },
        update: mutate => {
            const config = copy(state.saved);
            const changed = mutate(config) !== false;
            if (changed) { state.saved = copy(config); state.saves++; }
            return {config, changed};
        },
    };
    instance._refreshContents = () => { instance._config = copy(state.saved); };
    return fixture;
}

test('DND accepts only the captured source and defers refresh until its end idle', () => {
    const {instance, state} = panelPagesFixture();
    state.saved.pages[0].slots[0] = {id: 'a', type: 'application', target: '/usr/bin/true'};
    instance._config = JSON.parse(JSON.stringify(state.saved));
    const source = {owner: instance, snapshot: panelSlotSnapshot(instance._config, 'page-1', 0)};
    const target = panelSlotSnapshot(instance._config, 'page-1', 1);
    instance._dragging = true;
    instance._dragSource = source;
    assert.equal(instance._acceptSlotDrop({...source}, target), false);
    assert.equal(state.saves, 0);
    const changed = [];
    instance._refreshContents = () => { instance._dirty = true; if (!instance._dragging) changed.push('refresh'); };
    assert.equal(instance._acceptSlotDrop(source, target), true);
    assert.equal(state.saved.pages[0].slots[0], null);
    assert.equal(state.saved.pages[0].slots[1].id, 'a');
    assert.deepEqual(changed, []);
    instance._finishSlotDrag();
    assert.equal(instance._dragging, true);
    assert.deepEqual(changed, []);
    state.idle.shift()();
    assert.equal(instance._dragging, false);
    assert.deepEqual(changed, ['refresh']);
});

test('a failed cut paste keeps its buffer and both saved slots', () => {
    const {instance, state} = panelPagesFixture();
    state.saved.pages[0].slots[0] = {id: 'a', type: 'application', target: '/usr/bin/true'};
    instance._config = JSON.parse(JSON.stringify(state.saved));
    instance._copySlot(panelSlotSnapshot(instance._config, 'page-1', 0), 'cut');
    const clip = instance._clipboard;
    const target = panelSlotSnapshot(instance._config, 'second', 0);
    instance._store.update = () => { throw new Error('busy'); };
    instance._requestPaste({}, target);
    assert.equal(instance._clipboard, clip);
    assert.equal(state.saved.pages[0].slots[0].id, 'a');
    assert.equal(state.saved.pages[1].slots[0], null);
    assert.equal(state.errors.length, 1);
});

test('delayed page-file refresh keeps an open menu alive and applies after closing', () => {
    const {instance, state} = panelInputFixture();
    instance.actor.visible = true;
    instance._anchor = [400, 300];
    let onState, connects = 0;
    instance._itemMenu = {isOpen: true, connect: (_signal, callback) => { onState = callback; connects++; }};
    instance._refreshContents();
    instance._refreshContents();
    assert.equal(state.reloads, 0);
    assert.equal(instance._dirty, true);
    assert.equal(connects, 1);
    instance._itemMenu.isOpen = false;
    onState(instance._itemMenu, false);
    state.idle.shift()();
    assert.equal(state.reloads, 1);
    assert.equal(instance._dirty, false);
});

test('direct page selection uses stable IDs and respects editing, menu and drag guards', () => {
    const {instance, state} = panelPagesFixture();
    instance._expanded = true;
    instance._selectPage('second');
    assert.equal(state.saved.activePageId, 'second');
    assert.equal(instance._expanded, true);
    const saved = state.saves;
    instance._selectPage('second');
    assert.equal(state.saves, saved);
    for (const flag of ['_editing', '_dragging']) {
        instance[flag] = true;
        instance._selectPage('page-1');
        assert.equal(state.saved.activePageId, 'second');
        instance[flag] = false;
    }
    instance._itemMenu.isOpen = true;
    instance._selectPage('page-1');
    assert.equal(state.saved.activePageId, 'second');
    instance._itemMenu.isOpen = false;
    state.saved.pages = state.saved.pages.filter(page => page.id !== 'page-1');
    instance._selectPage('page-1');
    assert.equal(state.saved.activePageId, 'second');
    assert.equal(state.errors.length, 1);
});

test('panel navigation persists page selection, preserves expansion and does not wrap', () => {
    const {instance, state} = panelPagesFixture();
    instance._expanded = true;
    instance._changePage(-1);
    assert.equal(state.saves, 0);
    instance._changePage(1);
    assert.equal(state.saved.activePageId, 'second');
    assert.equal(instance._expanded, true);
    instance._changePage(1);
    assert.equal(state.saves, 1);
    instance._itemMenu.isOpen = true;
    instance._changePage(-1);
    assert.equal(state.saved.activePageId, 'second');
    instance._itemMenu.isOpen = false;
    instance._editing = true;
    instance._changePage(-1);
    assert.equal(state.saves, 1);
    instance._editing = false;
    instance._changePage(-1);
    assert.equal(state.saved.activePageId, 'page-1');
});

test('page and slot mutations reread latest data and never overwrite other pages', () => {
    const {instance, state} = panelPagesFixture();
    const firstItem = {id: 'first', type: 'application', target: '/usr/bin/true'};
    const otherItem = {id: 'other', type: 'application', target: '/usr/bin/false'};
    state.saved.pages[0].slots[0] = firstItem;
    state.saved.pages[1].slots[1] = otherItem; // External edit after grid creation.
    instance._addPage();
    assert.equal(state.saved.pages.length, 3);
    assert.equal(state.saved.pages[2].slots.length, 16);
    assert.equal(state.saved.pages[2].slots.every(slot => slot === null), true);
    assert.equal(state.saved.activePageId, state.saved.pages[2].id);
    instance._delete(0, 'page-1');
    assert.equal(state.saved.pages[0].slots[0], null);
    assert.deepEqual(state.saved.pages[1].slots[1], otherItem);
    const missingSaves = state.saves;
    instance._delete(1, 'missing');
    assert.equal(state.saves, missingSaves);
    instance._deletePage(state.saved.activePageId);
    assert.equal(state.saved.pages.length, 2);
    assert.equal(state.saved.activePageId, 'second');
    assert.deepEqual(state.saved.pages[1].slots[1], otherItem);
    instance._deletePage('second');
    assert.equal(state.saved.activePageId, 'page-1');
    const finalSaves = state.saves;
    instance._deletePage('page-1');
    assert.equal(state.saved.pages.length, 1);
    assert.equal(state.saves, finalSaves);
});

test('deleted page IDs are not reused and middle-page deletion selects its predecessor', () => {
    const {instance, state} = panelPagesFixture();
    instance._addPage();
    const removedId = state.saved.activePageId;
    instance._deletePage(removedId);
    instance._addPage();
    assert.notEqual(state.saved.activePageId, removedId);
    const thirdId = state.saved.activePageId;
    // A still-open editor retains removedId, which must never address this page.
    const saves = state.saves;
    instance._delete(0, removedId);
    assert.equal(state.saves, saves);
    instance._changePage(-1);
    assert.equal(state.saved.activePageId, 'second');
    instance._deletePage('second');
    assert.equal(state.saved.activePageId, 'page-1');
    assert.equal(state.saved.pages[1].id, thirdId);
    instance._addPage();
    const activeId = state.saved.activePageId;
    instance._deletePage('page-1');
    assert.equal(state.saved.activePageId, activeId);
});

test('scroll paging stays within boundaries and is blocked by menus or the editor', () => {
    const {instance, state} = panelPagesFixture();
    instance.actor.visible = true;
    const scroll = direction => instance._onCapturedEvent({type: () => 'scroll',
        target: instance.actor, get_scroll_direction: () => direction, get_scroll_delta: () => [0, 0.6]});
    assert.equal(scroll('up'), 1);
    assert.equal(state.saves, 0);
    scroll('smooth');
    assert.equal(state.saves, 0);
    scroll('smooth');
    assert.equal(state.saved.activePageId, 'second');
    scroll('down');
    assert.equal(state.saves, 1);
    instance._itemMenu.isOpen = true;
    scroll('up');
    assert.equal(state.saved.activePageId, 'second');
    instance._itemMenu.isOpen = false;
    instance._editing = true;
    scroll('up');
    assert.equal(state.saved.activePageId, 'second');
    instance._editing = false;
    scroll('left');
    assert.equal(state.saved.activePageId, 'page-1');
});

test('panel applies its saved default on each opening in both directions', () => {
    const {instance, state} = panelInputFixture();
    instance.showAt(600, 400);
    assert.equal(instance._expanded, false);
    instance.close();
    state.defaultExpanded = true;
    instance.showAt(600, 400);
    assert.equal(instance._expanded, true);
    assert.equal(state.reloads, 1);
    instance._expanded = false; // User collapses this opening.
    instance.close();
    instance.showAt(600, 400);
    assert.equal(instance._expanded, true);
    assert.equal(state.reloads, 2);
    instance.close();
    state.defaultExpanded = false;
    instance.showAt(600, 400);
    assert.equal(instance._expanded, false);
    assert.equal(state.reloads, 3);
    instance._expanded = true; // User expands this opening.
    instance.close();
    instance.showAt(600, 400);
    assert.equal(instance._expanded, false);
    assert.equal(state.reloads, 4);
    instance.close();
    assert.equal(state.grabs, 0);
});

test('panel preserves the current expansion during live settings and content refreshes', () => {
    const {instance, state} = panelInputFixture();
    instance.showAt(600, 400);
    state.defaultExpanded = true;
    state.percentage = 150;
    instance.showAt(600, 400);
    instance._refreshContents();
    assert.equal(instance._expanded, false);
    assert.equal(state.grabs, 0);
    instance.close();
    instance.showAt(600, 400);
    assert.equal(instance._expanded, true);
    state.defaultExpanded = false;
    instance.showAt(600, 400);
    instance._refreshContents();
    assert.equal(instance._expanded, true);
    assert.equal(state.grabs, 0);
    instance.close();
});

test('panel scale changes the whole surface proportionally without leaving the work area', () => {
    const {instance, state} = panelInputFixture();
    for (const percentage of [50, 75, 100, 125, 150, 200]) {
        state.percentage = percentage;
        instance.showAt(1919, 1079);
        assert.deepEqual(instance.actor.scale, [percentage / 100, percentage / 100]);
        assert.ok(instance.actor.position[0] + 300 * instance.actor.scale[0] <= 1920);
        assert.ok(instance.actor.position[1] + 200 * instance.actor.scale[1] <= 1080);
        assert.equal(state.grabs, 0);
    }
    instance.close();
    const small = panelInputFixture({x: 30, y: 40, width: 120, height: 70});
    small.state.percentage = 200;
    small.instance.showAt(149, 109);
    const [sx, sy] = small.instance.actor.scale;
    const [x, y] = small.instance.actor.position;
    assert.equal(sx, sy);
    assert.ok(x >= 30 && y >= 40 && x + 300 * sx <= 150 && y + 200 * sy <= 110);
    assert.equal(small.state.percentage, 200);
    small.instance.close();
});

test('panel preserves desktop shortcut mode and restores focus without a modal grab', () => {
    const {instance, state, previousFocus} = panelInputFixture();
    instance.showAt(600, 400);
    instance.showAt(600, 400);
    assert.equal(state.grabs, 0);
    assert.equal(instance._inputShield.visible, true);
    assert.equal(state.focus, instance.actor);
    instance.close();
    assert.equal(state.grabs, 0);
    assert.equal(state.focus, previousFocus);
    assert.deepEqual(state.order, ['menu']);
    assert.equal(instance._inputShield.visible, false);
    instance.close();
    assert.equal(state.grabs, 0);
    assert.equal(state.focus, previousFocus);
});

test('closing the panel preserves keyboard focus already taken by another window', () => {
    const {instance, state} = panelInputFixture();
    instance.showAt(600, 400);
    const externalFocus = {};
    state.focus = externalFocus;
    instance.close();
    assert.equal(state.focus, externalFocus);
    assert.equal(instance._inputShield.visible, false);
});

test('screenshot overlay gets keyboard focus while the panel stays capturable', () => {
    const {instance, state} = panelInputFixture();
    const previousWindow = {is_override_redirect: () => false};
    state.window = previousWindow;
    instance.showAt(600, 400);
    state.window = {is_override_redirect: () => true};
    instance._onWindowFocusChanged();
    assert.equal(instance.visible, true);
    assert.equal(state.focus, null);
    instance._refreshContents();
    assert.equal(state.focus, null);
    state.window = previousWindow;
    instance._onWindowFocusChanged();
    assert.equal(instance.visible, true);
    assert.equal(state.focus, instance.actor);
    state.window = {is_override_redirect: () => false};
    state.focus = null;
    instance._onWindowFocusChanged();
    assert.equal(instance.visible, false);
    assert.equal(state.focus, null);
});

test('configuration refresh waits for a pressed tile to release before rebuilding', () => {
    const {instance, state} = panelInputFixture();
    instance.showAt(600, 400);
    const tile = {};
    instance._pressedTile = tile;
    instance._refreshContents();
    assert.equal(state.reloads, 0);
    assert.equal(instance._pressedTile, tile);
    instance._onCapturedEvent({type: () => 'release', get_button: () => 1});
    assert.equal(state.reloads, 0);
    state.idle.shift()();
    assert.equal(instance._pressedTile, null);
    assert.equal(state.reloads, 1);
    instance.close();
});

test('visible content growth refits the popup without another grab and hidden updates stay hidden', () => {
    const area = {x: 20, y: 30, width: 500, height: 500};
    const {instance, state, previousFocus} = panelInputFixture(area);
    state.width = 200;
    state.height = 120;
    state.percentage = 200;
    instance.showAt(519, 529);
    assert.deepEqual(instance.actor.scale, [2, 2]);
    // The file monitor's refresh now reveals four rows instead of one.
    state.pendingHeight = 700;
    instance._refreshContents();
    assert.equal(state.reloads, 1);
    assert.ok(instance.actor.scale[0] < 2);
    const [x, y] = instance.actor.position;
    const [sx, sy] = instance.actor.scale;
    assert.ok(x >= area.x && y >= area.y &&
        x + state.width * sx <= area.x + area.width &&
        y + state.height * sy <= area.y + area.height);
    assert.equal(state.grabs, 0);
    assert.equal(state.percentage, 200);
    instance.close();
    state.pendingHeight = 300;
    instance._refreshContents();
    assert.equal(instance.visible, false);
    assert.equal(state.reloads, 1);
    assert.equal(state.grabs, 0);
    assert.equal(state.focus, previousFocus);
    instance.showAt(519, 529);
    assert.equal(state.reloads, 2);
    assert.equal(state.height, 300);
    instance.close();
});

test('panel input accepts its menu and dismisses outside clicks or Escape regardless of pointer target', () => {
    const {instance, state, previousFocus} = panelInputFixture();
    instance.showAt(600, 400);
    for (const parent of [instance.actor, instance._itemMenu.actor]) {
        assert.equal(instance._onCapturedEvent({type: () => 'press',
            target: {get_parent: () => parent}}), 0);
        assert.equal(instance.visible, true);
    }
    // The grabbed event source may be the panel; the actual picked actor wins.
    assert.equal(instance._onCapturedEvent({type: () => 'press', target: {},
        get_source: () => instance.actor}), 1);
    assert.equal(instance.visible, false);
    for (const target of [{}, instance.actor]) {
        instance.showAt(600, 400);
        assert.equal(instance._onCapturedEvent({type: () => 'key',
            target, get_key_symbol: () => 'Escape'}), 1);
        assert.equal(instance.visible, false);
        assert.equal(state.grabs, 0);
        assert.equal(state.focus, previousFocus);
    }
});

test('panel editor passes every item type and reports a child process failure', () => {
    for (const type of ['application', 'file', 'folder', 'url', 'command']) {
        for (const failure of [null, new Error('Editor exited with status 1')]) {
            const {instance, launched, errors} = panelFixture(null, failure);
            let closed = false;
            instance.close = () => { closed = true; instance.actor = {visible: false}; };
            instance._edit(3, type);
            assert.equal(closed, true);
            assert.deepEqual(launched, [['wgestures', '--panel-edit', '3', '--panel-page', 'page-1', '--panel-type', type]]);
            assert.equal(errors.length, failure ? 1 : 0);
            if (failure)
                assert.match(errors[0][1], /Editor exited/);
        }
    }
});

test('panel editor keeps the explicitly captured page even after active selection changes', () => {
    const {instance, launched} = panelFixture();
    instance.close = () => {};
    instance._config.activePageId = 'a-different-page';
    instance._edit(7, 'folder', 'captured-page');
    assert.deepEqual(launched, [['wgestures', '--panel-edit', '7', '--panel-page', 'captured-page', '--panel-type', 'folder']]);
    assert.equal(instance._editing, false);
});

test('direct executable with absent or whitespace arguments never parses an empty command', () => {
    for (const argumentsText of [undefined, '', '   ']) {
        const {instance, launched, errors, parsed} = panelFixture();
        instance._execute({type: 'application', target: '/usr/bin/program', arguments: argumentsText});
        assert.deepEqual(launched, [['/usr/bin/program']]);
        assert.equal(errors.length, 0);
        assert.equal(parsed.length, 0);
    }
});

test('desktop launcher keeps wrapper and fixed arguments before custom arguments', () => {
    const application = {
        get_executable: () => '/usr/bin/env',
        get_commandline: () => '/usr/bin/env FIXED=1 /usr/bin/program --fixed %U',
        get_name: () => 'Example', get_string: () => '', get_filename: () => '/tmp/example.desktop',
    };
    const {instance, launched, errors} = panelFixture(application);
    instance._execute({type: 'application', target: 'example.desktop', arguments: '--extra'});
    assert.deepEqual(launched, [['/usr/bin/env', 'FIXED=1', '/usr/bin/program', '--fixed', '--extra']]);
    assert.equal(errors.length, 0);
});

test('desktop field expansion preserves metadata as individual arguments and escaped percent signs', () => {
    assert.deepEqual(expandDesktopExec(['/app', '%c', '%i', '%k', '100%%', '%F', '%u'], {
        name: 'App name', icon: '/tmp/icon name.png', filename: '/tmp/app name.desktop',
    }), ['/app', 'App name', '--icon', '/tmp/icon name.png', '/tmp/app name.desktop', '100%']);
    assert.deepEqual(expandDesktopExec(['/app', '%i', '%d']), ['/app']);
    for (const bad of ['%z', '--files=%F', '--icons=%i', '%', '%%%'])
        assert.throws(() => expandDesktopExec(['/app', bad]));
    assert.throws(() => expandDesktopExec([]));
});

test('invalid imported shortcut is skipped with a warning instead of breaking preferences', () => {
    const config = createDefaultConfig();
    config.actions.push({id: 'invalid-shortcut', type: 'ShortcutAction', accelerator: '<Hyper>a'});
    config.globalProfile.gestures.push({id: 'invalid-gesture', button: 'right', directions: ['down', 'left'], actionId: 'invalid-shortcut'});
    const normalized = normalizeConfig(config);
    assert.equal(normalized.config.actions.some(action => action.id === 'invalid-shortcut'), false);
    assert.equal(normalized.config.globalProfile.gestures.some(gesture => gesture.id === 'invalid-gesture'), false);
    assert.ok(normalized.warnings.some(warning => warning.includes('invalid-shortcut')));
});

for (const {name, run} of tests) {
    run();
    console.log('ok - ' + name);
}
console.log(`${tests.length}/${tests.length} GNOME runtime regressions passed`);
