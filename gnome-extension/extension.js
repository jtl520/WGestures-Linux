import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Shell from 'gi://Shell';
import St from 'gi://St';
import GObject from 'gi://GObject';

import {Extension, gettext as _} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {actionDisplayName} from './core/shortcut.js';
import {ActionExecutor} from './shell/actions.js';
import {GestureOverlay} from './shell/overlay.js';
import {QuickPanel} from './shell/panel.js';
import {probeInputCapabilities} from './core/capabilities.js';


const WGesturesIndicator = GObject.registerClass(
class WGesturesIndicator extends PanelMenu.Button {
    _init(settings, openPreferences, showQuickPanel, iconDirectory) {
        super._init(0.0, _('CrossGestures'));
        this._settings = settings;
        this._icons = Object.fromEntries(['', '-paused', '-disabled'].map(suffix => [
            suffix, new Gio.FileIcon({file: iconDirectory.get_child(`crossgestures-tray${suffix}-symbolic.svg`)}),
        ]));
        this._icon = new St.Icon({gicon: this._icons[''], style_class: 'system-status-icon'});
        this.add_child(this._icon);

        this._enabledItem = new PopupMenu.PopupSwitchMenuItem(_('启用鼠标手势'), true);
        this._enabledItem.connect('toggled', (_item, state) => settings.set_boolean('enabled', state));
        this.menu.addMenuItem(this._enabledItem);

        this._pausedItem = new PopupMenu.PopupSwitchMenuItem(_('暂停'), false);
        this._pausedItem.connect('toggled', (_item, state) => settings.set_boolean('paused', state));
        this.menu.addMenuItem(this._pausedItem);

        const panelItem = new PopupMenu.PopupMenuItem(_('弹出快捷面板'));
        panelItem.connect('activate', showQuickPanel);
        this.menu.addMenuItem(panelItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        const preferencesItem = new PopupMenu.PopupMenuItem(_('设置'));
        preferencesItem.connect('activate', openPreferences);
        this.menu.addMenuItem(preferencesItem);
        this._sync();
    }

    _sync() {
        const enabled = this._settings.get_boolean('enabled');
        const paused = this._settings.get_boolean('paused');
        this._enabledItem.setToggleState(enabled);
        this._pausedItem.setToggleState(paused);
        this._icon.gicon = this._icons[!enabled ? '-disabled' : paused ? '-paused' : ''];
        if (!enabled || paused)
            this.add_style_class_name('wgestures-indicator-paused');
        else
            this.remove_style_class_name('wgestures-indicator-paused');
    }
});

// Mouse capture is provided by the evdev daemon. Stage captured-event only
// covers Shell actors, not native Wayland application surfaces.
export default class WGesturesExtension extends Extension {
    enable() {
        try {
            this._enable();
        } catch (error) {
            this.disable();
            throw error;
        }
    }

    _enable() {
        const input = probeInputCapabilities(global, Clutter);
        if (!input.report.ready)
            throw new Error(input.report.errors.join('; '));
        this._capabilityReport = {
            ...input.report, ready: false, integrationReady: true,
            inputBackend: 'evdev',
            capabilities: {...input.report.capabilities, capture: false},
        };
        this._virtualKeyboard = input.keyboard;
        this._settings = this.getSettings();
        const buttons = this._settings.get_strv('trigger-buttons');
        if (buttons.includes('middle')) {
            this._settings.set_boolean('middle-panel-enabled', true);
            this._settings.set_strv('trigger-buttons', buttons.filter(item => item !== 'middle'));
        }
        this._overlay = new GestureOverlay(this._settings);
        this._panel = new QuickPanel(null, this._settings);
        this._executor = new ActionExecutor({
            onPause: () => this._settings.set_boolean('paused', true),
            getVirtualKeyboard: () => this._virtualKeyboard,
        });
        this._indicator = new WGesturesIndicator(
            this._settings,
            () => {
                try { Gio.Subprocess.new(['wgestures', '--settings'], Gio.SubprocessFlags.NONE); }
                catch (_) { this.openPreferences(); }
            },
            () => this.TogglePanel(),
            this.dir.get_child('icons')
        );
        Main.panel.addToStatusArea(this.uuid, this._indicator);
        this._signals = [];
        const connect = (object, name, callback) => {
            this._signals.push([object, object.connect(name, callback)]);
        };
        connect(Main.layoutManager, 'monitors-changed', () => {
            this.EndGesture(); this._panel.close(); this._overlay.resize();
        });
        connect(Main.sessionMode, 'updated', () => {
            this.EndGesture(); this._panel.close();
        });
        for (const key of ['enabled', 'paused']) {
            connect(this._settings, `changed::${key}`, () => {
                this.EndGesture(); this._panel.close(); this._indicator._sync();
            });
        }
        const methods = ['GetCapabilities', 'BeginGesture', 'MoveGesture', 'EndGesture', 'TogglePanel', 'TogglePanelFromCtrl'];
        const xml = '<node><interface name="org.gnome.Shell.Extensions.CrossGestures">' +
            methods.map(name => `<method name="${name}"><arg type="s" direction="out"/></method>`).join('') +
            '<method name="ExecuteAction"><arg type="s" direction="in"/><arg type="s" direction="out"/></method>' +
            '</interface></node>';
        this._capabilityService = Gio.DBusExportedObject.wrapJSObject(xml, this);
        this._capabilityService.export(Gio.DBus.session, '/org/gnome/Shell/Extensions/CrossGestures');
    }

    GetCapabilities() { return JSON.stringify(this._capabilityReport); }

    BeginGesture() {
        if (Main.sessionMode.isLocked || Main.sessionMode.isGreeter)
            return JSON.stringify({passthrough: true});
        const [x, y] = global.get_pointer();
        let actor = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x, y);
        if (this._panel.containsActor(actor))
            return JSON.stringify({passthrough: true});
        this._panel.close();
        // Closing the panel removes its outside-click shield. Pick again so
        // an outside gesture still targets the actual window under the mouse.
        actor = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x, y);
        // evdev withholds the gesture button, so clicking an unfocused window
        // does not give it focus. Resolve the picked surface's owning window
        // before drawing the overlay, then keep that target for this gesture.
        let windowActor = actor;
        while (windowActor && typeof windowActor.get_meta_window !== 'function')
            windowActor = windowActor.get_parent?.();
        this._targetWindow = windowActor?.get_meta_window() ?? global.display.focus_window;
        this._overlay.begin(x, y);
        this._gestureOpen = true;
        return JSON.stringify({identity: this._identityForWindow(this._targetWindow),
            windowId: this._targetWindow?.get_id?.() ?? null});
    }

    MoveGesture() {
        if (this._gestureOpen) {
            const [x, y] = global.get_pointer();
            this._overlay.addPoint(x, y);
        }
        return '{}';
    }

    EndGesture() {
        this._gestureOpen = false;
        this._overlay?.clear();
        return '{}';
    }

    TogglePanel() {
        if (!Main.sessionMode.isLocked && !Main.sessionMode.isGreeter) {
            const [x, y] = global.get_pointer();
            this._panel.toggleAt(x, y);
        }
        return '{}';
    }

    TogglePanelFromCtrl() {
        // The Ctrl observer runs in the input daemon. Recheck desktop state
        // here because its request can arrive after pause/lock or an editor open.
        if (!Main.sessionMode.isLocked && !Main.sessionMode.isGreeter &&
            this._settings.get_boolean('enabled') && !this._settings.get_boolean('paused') &&
            this._settings.get_boolean('ctrl-panel-enabled') && !this._gestureOpen &&
            !this._panel._editing && !this._panel._dragging && !this._panel._pressedTile &&
            !this._panel._itemMenu?.isOpen) {
            const [x, y] = global.get_pointer();
            this._panel.toggleAt(x, y);
        }
        return '{}';
    }

    ExecuteAction(payload) {
        try {
            if (Main.sessionMode.isLocked || Main.sessionMode.isGreeter)
                throw new Error('锁屏期间不执行动作');
            const {action, context = {}} = JSON.parse(payload);
            // Re-resolve the captured window by ID. Never accidentally act on a
            // different window if the original target closed during the gesture.
            const window = global.get_window_actors().map(actor => actor.meta_window)
                .find(item => item.get_id?.() === context.windowId) || null;
            const targetsWindow = ['ShortcutAction', 'CopyAction', 'PasteAction', 'WindowAction']
                .includes(action.type);
            if (targetsWindow && context.windowId !== null && context.windowId !== undefined && !window)
                throw new Error('手势目标窗口已关闭，已取消动作');
            if (window) window.activate(global.get_current_time());
            this._executor.execute(action, {window, identity: context.identity || {}});
            this._gestureOpen = false;
            this._overlay.finish(actionDisplayName(action), false);
            return JSON.stringify({ok: true});
        } catch (error) {
            this.EndGesture();
            return JSON.stringify({ok: false, error: error.message});
        }
    }

    _identityForWindow(window) {
        if (!window) return {};
        const app = Shell.WindowTracker.get_default().get_window_app(window);
        return {
            sandboxedAppId: window.get_sandboxed_app_id?.() || null,
            desktopId: app?.get_id?.() || null,
            gtkApplicationId: window.get_gtk_application_id?.() || null,
            wmClass: window.get_wm_class?.() || null,
        };
    }

    disable() {
        this._capabilityService?.unexport();
        this._capabilityService = null;
        for (const [object, id] of this._signals || []) object.disconnect(id);
        this._signals = [];
        this.EndGesture();
        this._indicator?.destroy(); this._panel?.destroy(); this._overlay?.destroy();
        this._indicator = this._panel = this._overlay = null;
        this._virtualKeyboard = this._executor = this._settings = this._targetWindow = null;
    }
}
