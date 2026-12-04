import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Mtk from 'gi://Mtk';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as DND from 'resource:///org/gnome/shell/ui/dnd.js';

import {expandDesktopExec, matchesExecutableName, panelPage, panelPageNumbers, PANEL_SLOT_COUNT, validPanelTarget, visiblePanelRows,
    panelItemsEqual, panelSlotSnapshot, movePanelSlot, pastePanelSlot} from '../core/panel.js';
import {PanelStore} from './storage.js';


const FALLBACK_ICONS = Object.freeze({
    application: 'application-x-executable-symbolic',
    file: 'text-x-generic-symbolic',
    folder: 'folder-symbolic',
    url: 'web-browser-symbolic',
    command: 'utilities-terminal-symbolic',
});

const PANEL_ACTION_LABELS = Object.freeze({
    application: '启动软件',
    file: '打开文件',
    folder: '打开文件夹',
    url: '打开网址',
    command: '运行命令',
});

const FILE_MANAGER_DESKTOP_IDS = Object.freeze([
    'org.gnome.Nautilus.desktop',
    'nautilus.desktop',
    'thunar.desktop',
    'org.kde.dolphin.desktop',
    'nemo.desktop',
    'caja.desktop',
    'pcmanfm-qt.desktop',
    'pcmanfm.desktop',
]);

const skinFile = Gio.File.new_for_uri(import.meta.url).get_parent().get_parent()
    .resolve_relative_path('defaults/panel-skins.json');
const [, skinBytes] = skinFile.load_contents(null);
const skinIds = new Set(JSON.parse(new TextDecoder().decode(skinBytes)).skins.map(skin => skin.id));


export class QuickPanel {
    constructor(onClosed = null, settings = null) {
        this._onClosed = onClosed;
        this._settings = settings;
        this._desktopSettings = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        this._store = new PanelStore();
        this._config = null;
        this._dirty = true;
        this._expanded = false;
        this._editing = false;
        this._scrollDelta = 0;
        this._clipboard = null;
        this._slotActors = [];
        this._dragging = false;
        this._dragSource = null;
        this._dragPreview = null;
        this._dragEndIdle = 0;
        this._pressedTile = null;
        this._tileReleaseIdle = 0;
        this._focusBeforePanel = null;
        this._focusBeforeDestroy = 0;
        this._faviconRequests = new Set();
        this.actor = new St.BoxLayout({
            vertical: true,
            reactive: true,
            can_focus: true,
            visible: false,
            style_class: 'wgestures-quick-panel',
        });
        this.actor.connect('captured-event', (_actor, event) => this._onCapturedEvent(event));
        // Catch outside clicks without a compositor grab. A modal POPUP grab
        // filters desktop shortcuts and prevents screenshot clients selecting
        // an area. This transparent sibling only participates in pointer pick.
        this._inputShield = new St.Widget({reactive: true, visible: false});
        this._inputShield.add_constraint(new Clutter.BindConstraint({
            source: global.stage, coordinate: Clutter.BindCoordinate.ALL,
        }));
        this._inputShield.connect('button-press-event', (_actor, event) => this._onCapturedEvent(event));
        // Keep screenshot/other override-redirect windows above both actors.
        // Their frozen image includes the panel, while selection input goes
        // to the screenshot window. Tracking chrome restores the input region
        // after child menus/DND release their grabs on older Shell versions.
        Main.layoutManager.addChrome(this._inputShield);
        Main.layoutManager.addChrome(this.actor);
        this._focusWindowSignal = global.display.connect('notify::focus-window', () => this._onWindowFocusChanged());
        this._overviewSignal = Main.overview.connect('showing', () => this.close());
        this._acceleratorSignal = global.display.connect('accelerator-activated', () => {
            // Child menus still use Shell's standard modal menu machinery.
            // Release their grab before an external shortcut opens a client.
            if (this.visible && !this._dragging)
                this._itemMenu?.close();
        });
        this._skinSignal = settings?.connect('changed::panel-skin', () => this._refreshAppearance());
        this._scaleSignal = settings?.connect('changed::panel-scale', () => {
            if (this.visible) {
                this._itemMenu?.close();
                this.showAt(...this._anchor);
            }
        });
        this._desktopSignal = this._desktopSettings.connect('changed::color-scheme', () => this._refreshAppearance());
        this._itemMenu = null;
        this._itemMenuManager = new PopupMenu.PopupMenuManager(this.actor, {
            actionMode: Shell.ActionMode.NORMAL | Shell.ActionMode.POPUP,
        });
        this._layout = {
            tileWidth: 104, tileHeight: 92, iconSize: 40,
            spacing: 8, padding: 12, radius: 16,
        };
        this._monitor = null;
        try {
            this._monitor = Gio.File.new_for_path(this._store.path).monitor_file(
                Gio.FileMonitorFlags.WATCH_MOVES, null
            );
            this._monitor.connect('changed', () => {
                this._dirty = true;
                if (this.visible)
                    GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                        if (this.visible && this._dirty)
                            this._refreshContents();
                        return GLib.SOURCE_REMOVE;
                    });
            });
        } catch (error) {
            console.warn(`CrossGestures: 无法监视面板配置：${error.message}`);
        }
    }

    get visible() {
        return Boolean(this.actor?.visible);
    }

    showAt(x, y) {
        if (this._dragging || this._pressedTile) {
            this._dirty = true;
            return;
        }
        if (!this.visible) {
            const expanded = this._settings?.get_boolean('panel-default-expanded') ?? false;
            if (this._expanded !== expanded) {
                this._expanded = expanded;
                this._dirty = true;
            }
        }
        this._anchor = [x, y];
        this._refreshAppearance();
        const monitorIndex = global.display.get_monitor_index_for_rect(new Mtk.Rectangle({
            x: Math.floor(x), y: Math.floor(y), width: 1, height: 1,
        }));
        const area = Main.layoutManager.getWorkAreaForMonitor(
            monitorIndex >= 0 ? monitorIndex : global.display.get_current_monitor()
        );
        this._applyMonitorLayout(area);
        if (this._dirty || !this._config) {
            try { this._reload(); }
            catch (error) {
                Main.notifyError('CrossGestures 面板', error.message);
                return;
            }
        }
        if (!this.visible) {
            this._windowBeforePanel = global.display.focus_window;
            this._focusBeforePanel = global.stage.get_key_focus();
            this._focusBeforeDestroy = this._focusBeforePanel?.connect?.('destroy', () => {
                this._focusBeforePanel = null;
                this._focusBeforeDestroy = 0;
            }) || 0;
        }
        this._inputShield.show();
        this.actor.show();
        const [, width] = this.actor.get_preferred_width(-1);
        const [, height] = this.actor.get_preferred_height(width);
        const percentage = this._settings?.get_int('panel-scale') ?? 100;
        const requested = Number.isInteger(percentage) && percentage >= 50 && percentage <= 200
            ? percentage / 100 : 1;
        // Scale the whole actor, so text, icons, padding and hit targets keep
        // their proportions. Keep the saved percentage when a small screen
        // requires a lower display scale to fit every row and the close hint.
        const scale = Math.min(requested, area.width / width, area.height / height);
        this.actor.set_scale(scale, scale);
        const scaledWidth = width * scale;
        const scaledHeight = height * scale;
        const left = Math.max(area.x, Math.min(Math.round(x - scaledWidth / 2), area.x + area.width - scaledWidth));
        const top = Math.max(area.y, Math.min(Math.round(y - scaledHeight / 2), area.y + area.height - scaledHeight));
        this.actor.set_position(left, top);
        if (!this._externalPopup && !this.containsActor(global.stage.get_key_focus()))
            global.stage.set_key_focus(this.actor);
    }

    _applyMonitorLayout(area) {
        const scale = Math.max(0.85, Math.min(1.25,
            Math.min(area.width, area.height) / 1080));
        const layout = {
            tileWidth: Math.round(84 * scale),
            tileHeight: Math.round(84 * scale),
            iconSize: Math.round(36 * scale),
            spacing: Math.max(3, Math.round(4 * scale)),
            padding: Math.max(10, Math.round(14 * scale)),
            radius: Math.max(16, Math.round(24 * scale)),
        };
        const changed = Object.keys(layout).some(key => layout[key] !== this._layout[key]);
        if (!changed)
            return;
        this._layout = layout;
        this.actor.set_style(
            `spacing: ${layout.spacing}px; padding: ${layout.padding}px;`
        );
        this._dirty = true;
    }

    _refreshAppearance() {
        const skin = this._settings?.get_string('panel-skin') || 'system';
        const dark = this._desktopSettings.get_string('color-scheme') === 'prefer-dark';
        const extra = skinIds.has(skin) ? ` wgestures-skin-${skin}` : dark ? ' wgestures-panel-dark' : '';
        // CSS restyles the existing actors, keeping focus, menus and expansion.
        this.actor.set_style_class_name('wgestures-quick-panel' + extra);
    }

    close() {
        if (this._dragging) {
            this._closeAfterDrag = true;
            return;
        }
        this._itemMenu?.close();
        this._clearTilePress();
        this._inputShield?.hide();
        if (!this.visible)
            return;
        // Do not steal focus back from a screenshot/editor window that opened
        // through a desktop shortcut while the panel was visible.
        if (this.containsActor(global.stage.get_key_focus()))
            global.stage.set_key_focus(this._focusBeforePanel);
        if (this._focusBeforeDestroy)
            this._focusBeforePanel.disconnect(this._focusBeforeDestroy);
        this._focusBeforePanel = null;
        this._focusBeforeDestroy = 0;
        this._externalPopup = false;
        this.actor.hide();
        this._onClosed?.();
    }

    toggleAt(x, y) {
        if (this.visible)
            this.close();
        else
            this.showAt(x, y);
    }

    containsActor(actor) {
        let current = actor;
        while (current) {
            if (current === this.actor || current === this._itemMenu?.actor)
                return true;
            current = current.get_parent?.() || null;
        }
        return false;
    }

    _onWindowFocusChanged() {
        if (!this.visible)
            return;
        const window = global.display.focus_window;
        if (window?.is_override_redirect()) {
            // Screenshot overlays need both keyboard and pointer input, but
            // must capture the still-visible panel before drawing their image.
            this._externalPopup = true;
            this._itemMenu?.close();
            if (this.containsActor(global.stage.get_key_focus()))
                global.stage.set_key_focus(null);
        } else if (window && window !== this._windowBeforePanel) {
            this.close();
        } else if (this._externalPopup) {
            this._externalPopup = false;
            if (!global.stage.get_key_focus())
                global.stage.set_key_focus(this.actor);
        }
    }

    _onCapturedEvent(event) {
        if (!this.visible)
            return Clutter.EVENT_PROPAGATE;
        // A monitor notification must not destroy the pressed St.Button
        // before a click or drag completes. Refresh after release/click instead.
        if (event.type() === Clutter.EventType.BUTTON_RELEASE && this._pressedTile &&
            event.get_button() === 1 && !this._tileReleaseIdle) {
            this._tileReleaseIdle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                this._tileReleaseIdle = 0;
                this._pressedTile = null;
                if (this.visible && this._dirty)
                    this._refreshContents();
                return GLib.SOURCE_REMOVE;
            });
        }
        if (this._dragging)
            return Clutter.EVENT_PROPAGATE;
        if (event.type() === Clutter.EventType.KEY_PRESS && !this._itemMenu?.isOpen && !this._editing &&
            (event.get_state?.() & Clutter.ModifierType.CONTROL_MASK)) {
            const key = event.get_key_symbol();
            const target = this._focusedTile();
            if (target && [Clutter.KEY_c, Clutter.KEY_C, Clutter.KEY_x, Clutter.KEY_X,
                Clutter.KEY_v, Clutter.KEY_V].includes(key)) {
                if (key === Clutter.KEY_v || key === Clutter.KEY_V)
                    this._requestPaste(target, target._panelSlot);
                else
                    this._copySlot(target._panelSlot, key === Clutter.KEY_x || key === Clutter.KEY_X ? 'cut' : 'copy');
                return Clutter.EVENT_STOP;
            }
        }
        if (event.type() === Clutter.EventType.KEY_PRESS &&
            event.get_key_symbol() === Clutter.KEY_Escape) {
            this.close();
            return Clutter.EVENT_STOP;
        }
        const actor = global.stage.get_event_actor?.(event) || event.get_source?.();
        if (event.type() === Clutter.EventType.SCROLL && this.containsActor(actor)) {
            if (!this._itemMenu?.isOpen && !this._editing) {
                const direction = event.get_scroll_direction();
                if (direction === Clutter.ScrollDirection.UP || direction === Clutter.ScrollDirection.LEFT)
                    this._changePage(-1);
                else if (direction === Clutter.ScrollDirection.DOWN || direction === Clutter.ScrollDirection.RIGHT)
                    this._changePage(1);
                else if (direction === Clutter.ScrollDirection.SMOOTH) {
                    const [dx, dy] = event.get_scroll_delta();
                    this._scrollDelta += dy || dx;
                    if (Math.abs(this._scrollDelta) >= 1) {
                        this._changePage(Math.sign(this._scrollDelta));
                        this._scrollDelta = 0;
                    }
                }
            }
            return Clutter.EVENT_STOP;
        }
        if (event.type() === Clutter.EventType.BUTTON_PRESS && !this.containsActor(actor)) {
            this.close();
            return Clutter.EVENT_STOP;
        }
        return Clutter.EVENT_PROPAGATE;
    }

    _clearTilePress() {
        if (this._tileReleaseIdle)
            GLib.source_remove(this._tileReleaseIdle);
        this._tileReleaseIdle = 0;
        this._pressedTile = null;
    }

    destroy() {
        if (this._dragging) {
            this._destroyAfterDrag = true;
            this._dragPreview?.destroy();
            return;
        }
        this.close();
        if (this._focusWindowSignal) global.display.disconnect(this._focusWindowSignal);
        if (this._acceleratorSignal) global.display.disconnect(this._acceleratorSignal);
        if (this._overviewSignal) Main.overview.disconnect(this._overviewSignal);
        if (this._skinSignal) this._settings.disconnect(this._skinSignal);
        if (this._scaleSignal) this._settings.disconnect(this._scaleSignal);
        this._desktopSettings.disconnect(this._desktopSignal);
        this._settings = this._desktopSettings = null;
        this._monitor?.cancel();
        this._monitor = null;
        this._itemMenu?.destroy();
        this._itemMenu = null;
        this._itemMenuManager = null;
        if (this._inputShield) {
            Main.layoutManager.removeChrome(this._inputShield);
            this._inputShield.destroy();
        }
        this._inputShield = null;
        if (this.actor) {
            Main.layoutManager.removeChrome(this.actor);
            this.actor.destroy();
        }
        this.actor = null;
        this._store = null;
        this._config = null;
        this._faviconRequests = null;
        this._clipboard = null;
        this._slotActors = [];
    }

    _refreshContents() {
        this._dirty = true;
        // Atomic page saves may deliver a delayed monitor notification after
        // the user opens a menu. Keep its source actor alive until it closes.
        const menu = this._itemMenu;
        if (menu?.isOpen) {
            if (!menu._panelRefreshPending) {
                menu._panelRefreshPending = true;
                menu.connect('open-state-changed', (_menu, open) => {
                    if (!open)
                        GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                            if (this.visible && this._dirty)
                                this._refreshContents();
                            return GLib.SOURCE_REMOVE;
                        });
                });
            }
            return;
        }
        // A file update can add rows while the popup is already open. Refit
        // its transformed size and anchor as well as rebuilding the contents.
        if (this.visible && !this._dragging)
            this.showAt(...this._anchor);
    }

    _reload() {
        const focus = this._focusedTile()?._panelSlot;
        this._itemMenu?.destroy();
        this._itemMenu = null;
        const loaded = this._store.load();
        this._config = loaded.config;
        const page = panelPage(this._config);
        this._dirty = false;
        for (const child of this.actor.get_children())
            child.destroy();
        this._slotActors = [];
        const header = new St.BoxLayout({style_class: 'wgestures-panel-header'});
        header.add_child(new St.Label({text: '快捷启动', x_expand: true}));
        const expand = new St.Button({label: this._expanded ? '完成' : '展开',
            can_focus: true, style_class: 'wgestures-panel-expand'});
        expand.connect('clicked', () => {
            this._expanded = !this._expanded;
            this._dirty = true;
            this.showAt(...this._anchor);
        });
        header.add_child(expand);
        this.actor.add_child(header);
        const rows = visiblePanelRows(page.slots, this._expanded);
        for (let rowIndex = 0; rowIndex < rows; rowIndex++) {
            const row = new St.BoxLayout({
                style_class: 'wgestures-quick-panel-row',
                style: `spacing: ${this._layout.spacing}px;`,
            });
            this.actor.add_child(row);
            for (let column = 0; column < 4; column++) {
                const index = rowIndex * 4 + column;
                row.add_child(this._tile(index, page.slots[index]));
            }
        }
        const footer = new St.BoxLayout({vertical: true, style_class: 'wgestures-panel-footer',
            style: `spacing: ${Math.max(6, this._layout.spacing)}px;`});
        const navigation = new St.BoxLayout({style_class: 'wgestures-panel-navigation',
            style: `spacing: ${Math.max(2, Math.round(3 * this._layout.tileWidth / 84))}px;`});
        const pageIndex = this._config.pages.indexOf(page);
        this._pagePrevious = this._pageButton('go-previous-symbolic', '上一页', pageIndex > 0, () => this._changePage(-1));
        this._pageNext = this._pageButton('go-next-symbolic', '下一页', pageIndex < this._config.pages.length - 1, () => this._changePage(1));
        this._pageAdd = this._pageButton('list-add-symbolic', '新增空白页', true, () => this._addPage());
        this._pageAdd.add_style_class_name('wgestures-page-add');
        this._pageDelete = this._pageButton('user-trash-symbolic', '删除当前页', this._config.pages.length > 1,
            () => this._showDeletePageMenu(this._pageDelete, page.id));
        this._pageDelete.add_style_class_name('wgestures-page-delete');
        navigation.add_child(this._pagePrevious);
        this._pageNumbers = [];
        for (const number of panelPageNumbers(pageIndex + 1, this._config.pages.length)) {
            if (number === null) {
                navigation.add_child(new St.Label({text: '…', y_align: Clutter.ActorAlign.CENTER,
                    style: `width: ${Math.round(18 * this._layout.tileWidth / 84)}px; text-align: center;`}));
                continue;
            }
            const target = this._config.pages[number - 1];
            const current = target.id === page.id;
            const button = this._pageButton(String(number),
                `第 ${number} 页，共 ${this._config.pages.length} 页：${target.name}${current ? '，当前页' : ''}`,
                true, () => this._selectPage(target.id), true);
            button._pageId = target.id;
            if (current)
                button.add_style_pseudo_class('checked');
            this._pageNumbers.push(button);
            navigation.add_child(button);
        }
        navigation.add_child(this._pageNext);
        navigation.add_child(new St.Widget({x_expand: true}));
        for (const control of [this._pageAdd, this._pageDelete])
            navigation.add_child(control);
        footer.add_child(navigation);
        const status = new St.BoxLayout();
        status.add_child(new St.Label({text: `${page.slots.filter(Boolean).length} 个快捷项`, x_expand: true}));
        status.add_child(new St.Label({text: 'Esc 关闭'}));
        footer.add_child(status);
        this.actor.add_child(footer);
        this._updateCutMarks();
        if (focus) {
            const tile = this._slotActors.find(actor => actor._panelSlot.pageId === focus.pageId && actor._panelSlot.index === focus.index);
            tile?.grab_key_focus();
        }
        for (const warning of loaded.warnings)
            Main.notifyError('CrossGestures 面板', warning);
    }

    _pageButton(content, accessibleName, enabled, action, numbered = false) {
        const factor = this._layout.tileWidth / 84;
        const size = Math.round(38 * factor);
        const button = new St.Button({accessible_name: accessibleName,
            reactive: enabled, can_focus: enabled, style_class: 'wgestures-page-button',
            y_align: Clutter.ActorAlign.CENTER,
            style: `width: ${size}px; height: ${size}px; ` +
                `font-size: ${Math.round(13 * factor)}px;`,
            opacity: enabled ? 255 : 90});
        const chevron = content === 'go-previous-symbolic' ? 'left' :
            content === 'go-next-symbolic' ? 'right' : null;
        const icon = chevron ? {gicon: new Gio.FileIcon({file:
            Gio.File.new_for_uri(import.meta.url).get_parent().get_parent()
                .resolve_relative_path(`icons/crossgestures-chevron-${chevron}-symbolic.svg`),
        })} : {icon_name: content};
        button.set_child(numbered ? new St.Label({text: content, y_align: Clutter.ActorAlign.CENTER}) :
            new St.Icon({...icon, icon_size: Math.round(24 * factor)}));
        button.connect('clicked', action);
        return button;
    }

    _selectPage(pageId) {
        if (this._itemMenu?.isOpen || this._editing || this._dragging)
            return;
        this._updatePages(config => {
            const page = panelPage(config, pageId);
            if (config.activePageId === page.id)
                return false;
            config.activePageId = page.id;
        });
    }

    _updatePages(update) {
        let result;
        try {
            // Editors and file monitors may have saved another page since the
            // current grid was built. Always mutate the latest complete file.
            result = this._store.update(update);
        } catch (error) {
            Main.notifyError('CrossGestures 面板', error.message);
            return false;
        }
        if (result.changed) {
            try { this._refreshContents(); }
            catch (error) { Main.notifyError('CrossGestures 面板', error.message); }
        }
        return result.changed;
    }

    _changePage(delta) {
        if (this._itemMenu?.isOpen || this._editing || this._dragging)
            return;
        this._updatePages(config => {
            const current = panelPage(config, this._config?.activePageId);
            const index = config.pages.indexOf(current);
            const next = Math.max(0, Math.min(config.pages.length - 1, index + delta));
            if (next === index)
                return false;
            config.activePageId = config.pages[next].id;
        });
    }

    _addPage() {
        if (this._itemMenu?.isOpen || this._editing || this._dragging)
            return;
        this._updatePages(config => {
            const ids = new Set(config.pages.map(page => page.id));
            let id;
            do { id = `page-${GLib.uuid_string_random()}`; } while (ids.has(id));
            const page = {id, name: `第 ${config.pages.length + 1} 页`,
                slots: Array(PANEL_SLOT_COUNT).fill(null)};
            config.pages.push(page);
            config.activePageId = page.id;
        });
    }

    _showDeletePageMenu(button, pageId) {
        if (this._editing || this._config.pages.length <= 1)
            return;
        const menu = this._createItemMenu(button);
        this._addItemMenuAction(menu, '确认删除此页及全部快捷项', () => {
            GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                this._deletePage(pageId);
                return GLib.SOURCE_REMOVE;
            });
        }, 'user-trash-symbolic', true);
        this._addItemMenuAction(menu, '取消', () => {}, 'window-close-symbolic');
        menu.open();
    }

    _deletePage(pageId) {
        this._updatePages(config => {
            const index = config.pages.findIndex(page => page.id === pageId);
            if (index < 0 || config.pages.length <= 1)
                return false;
            config.pages.splice(index, 1);
            if (config.activePageId === pageId)
                config.activePageId = config.pages[Math.max(0, index - 1)].id;
        });
    }

    _tile(index, item) {
        const content = new St.BoxLayout({
            vertical: true,
            style_class: 'wgestures-quick-panel-tile-content',
            style: `spacing: ${Math.max(4, Math.round(this._layout.spacing * 0.75))}px;`,
        });
        content.add_child(new St.Icon({
            gicon: item ? this._iconFor(item) : new Gio.ThemedIcon({name: 'list-add-symbolic'}),
            icon_size: item ? this._layout.iconSize : Math.max(16, Math.round(this._layout.iconSize / 2)),
            style_class: item ? '' : 'wgestures-quick-panel-empty-icon',
        }));
        const label = new St.Label({
            text: item?.label || '添加',
            style_class: 'wgestures-quick-panel-label',
            style: `width: ${this._layout.tileWidth}px; ` +
                `font-size: ${Math.max(10, Math.round(11 * this._layout.tileWidth / 84))}px;`,
        });
        label.clutter_text.set_single_line_mode(false);
        label.clutter_text.set_line_wrap(true);
        label.clutter_text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR);
        label.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        label.clutter_text.set_line_alignment(Pango.Alignment.CENTER);
        content.add_child(label);
        const button = new St.Button({
            child: content,
            reactive: true,
            can_focus: true,
            track_hover: true,
            style_class: 'wgestures-quick-panel-tile' + (item ? '' : ' wgestures-panel-empty'),
            style: `width: ${this._layout.tileWidth}px; ` +
                `height: ${this._layout.tileHeight}px; ` +
                `padding: ${Math.max(5, this._layout.spacing)}px;`,
        });
        const snapshot = panelSlotSnapshot(this._config, this._config.activePageId, index);
        button._panelSlot = snapshot;
        this._slotActors.push(button);
        button.connect('button-press-event', (_actor, event) => {
            if (event.get_button() === 1)
                this._pressedTile = button;
            if (event.get_button() === 3 && !this._dragging) {
                button.grab_key_focus();
                this._showItemMenu(button, index, item);
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });
        // St.Button emits clicked only on release. DND arbitrates the drag
        // threshold, and the end-of-drag idle suppresses the final release.
        button.connect('clicked', () => {
            if (this._dragging)
                return;
            if (item) {
                this.close();
                this._execute(item);
            } else {
                this._showItemMenu(button, index, item);
            }
        });
        const delegate = {
            owner: this, actor: button, snapshot,
            handleDragOver: source => this._validDragSource(source, snapshot)
                ? DND.DragMotionResult.MOVE_DROP : DND.DragMotionResult.NO_DROP,
            acceptDrop: source => this._acceptSlotDrop(source, snapshot),
            getDragActorSource: () => button,
            getDragActor: () => {
                const preview = new Clutter.Clone({source: button});
                preview.set_size(...button.get_transformed_size());
                this._dragPreview = preview;
                preview.connect('destroy', () => { if (this._dragPreview === preview) this._dragPreview = null; });
                return preview;
            },
        };
        button._delegate = delegate;
        if (item) {
            const draggable = DND.makeDraggable(button, {dragActorOpacity: 180});
            draggable.connect('drag-begin', () => {
                this._dragging = true;
                this._clearTilePress();
                this._dragSource = delegate;
                this._itemMenu?.close();
            });
            draggable.connect('drag-end', () => this._finishSlotDrag());
        }
        return button;
    }

    _validDragSource(source, target) {
        return this._dragging && source === this._dragSource && source?.owner === this &&
            source.snapshot.pageId === target.pageId && source.snapshot.index !== target.index;
    }

    _acceptSlotDrop(source, target) {
        if (!this._validDragSource(source, target))
            return false;
        return this._updatePages(config => movePanelSlot(config, source.snapshot, target));
    }

    _finishSlotDrag() {
        if (this._dragEndIdle)
            return;
        // GNOME emits drag-end before popping its own modal grab. Never
        // destroy source/target actors in that signal.
        this._dragEndIdle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._dragEndIdle = 0;
            this._dragging = false;
            this._dragSource = this._dragPreview = null;
            if (this._destroyAfterDrag) {
                this._destroyAfterDrag = false;
                this.destroy();
            } else if (this._closeAfterDrag) {
                this._closeAfterDrag = false;
                this.close();
            } else if (this._dirty) {
                this._refreshContents();
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _focusedTile() {
        let actor = global.stage?.get_key_focus?.();
        while (actor && actor !== this.actor) {
            if (this._slotActors?.includes(actor))
                return actor;
            actor = actor.get_parent?.();
        }
        return null;
    }

    _copySlot(snapshot, mode) {
        if (!snapshot.item || this._dragging || this._editing)
            return;
        this._clipboard = {mode, source: JSON.parse(JSON.stringify(snapshot))};
        this._updateCutMarks();
    }

    _updateCutMarks() {
        const source = this._clipboard?.mode === 'cut' ? this._clipboard.source : null;
        for (const actor of this._slotActors || []) {
            const target = actor._panelSlot;
            actor.opacity = source && source.pageId === target.pageId && source.index === target.index &&
                panelItemsEqual(source.item, target.item) ? 110 : 255;
        }
    }

    _requestPaste(button, target) {
        const clipboard = this._clipboard;
        if (!clipboard || this._dragging || this._editing)
            return;
        if (clipboard.mode === 'cut' && clipboard.source.pageId === target.pageId && clipboard.source.index === target.index)
            return;
        const paste = () => {
            if (this._clipboard !== clipboard)
                return;
            if (this._updatePages(config => pastePanelSlot(config, clipboard, target,
                () => `slot-${GLib.uuid_string_random()}`)) && clipboard.mode === 'cut') {
                this._clipboard = null;
                this._updateCutMarks();
            }
        };
        if (!target.item) {
            paste();
            return;
        }
        const menu = this._createItemMenu(button);
        this._addItemMenuAction(menu, '确认替换此格子', () => {
            GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => { paste(); return GLib.SOURCE_REMOVE; });
        }, 'edit-paste-symbolic');
        this._addItemMenuAction(menu, '取消', () => {}, 'window-close-symbolic');
        menu.open();
    }

    _createItemMenu(button) {
        this._itemMenu?.destroy();
        const menu = new PopupMenu.PopupMenu(button, 0.5, St.Side.TOP);
        this._itemMenu = menu;
        menu.actor.add_style_class_name('wgestures-item-menu');
        // Menus live outside the scaled panel. Scale their logical dimensions
        // instead of transforming the actor so Shell can still fit them to the
        // monitor and route pointer/keyboard input through its normal menu code.
        const scale = this.actor.scale_x || 1;
        menu._panelMenuScale = scale;
        menu.box.set_style(`min-width: ${184 * scale}px; padding: ${6 * scale}px; ` +
            `border-radius: ${12 * scale}px; font-size: ${13 * scale}px;`);
        Main.uiGroup.add_child(menu.actor);
        // A child menu has its own modal grab. Its captured events start at
        // that actor, so it must also handle dismissal of the whole panel.
        menu.actor.connect('captured-event', (_actor, event) => this._onCapturedEvent(event));
        const fitToWorkArea = () => {
            if (!menu.isOpen || !menu.actor.has_allocation())
                return;
            // BoxPointer only flips when a whole menu fits above/below its
            // source. At large scales neither side may fit, even though the
            // menu itself fits the monitor. This arrowless menu may overlap
            // its source; translate its final allocation back into the area.
            const monitor = Main.layoutManager.findIndexForActor(button);
            const area = Main.layoutManager.getWorkAreaForMonitor(monitor >= 0
                ? monitor : global.display.get_current_monitor());
            const [x, y] = menu.actor.get_transformed_position();
            const [width, height] = menu.actor.get_transformed_size();
            const originX = x - menu.actor.translation_x;
            const originY = y - menu.actor.translation_y;
            menu.actor.translation_x = Math.max(area.x,
                Math.min(originX, area.x + area.width - width)) - originX;
            menu.actor.translation_y = Math.max(area.y,
                Math.min(originY, area.y + area.height - height)) - originY;
        };
        menu.actor.connect('notify::allocation', fitToWorkArea);
        // Keyboard reopening can reuse the same allocation while BoxPointer
        // animates translation back to zero. Reapply the final boundary after
        // that animation instead of leaving the last rows outside the screen.
        menu.actor.connect('transitions-completed', fitToWorkArea);
        this._itemMenuManager.addMenu(menu);
        return menu;
    }

    _addItemMenuAction(menu, label, callback, icon, danger = false) {
        const action = menu.addAction(label, callback, icon);
        const scale = menu._panelMenuScale;
        action.set_style(`height: ${24 * scale}px; padding: ${4 * scale}px ${9 * scale}px; ` +
            `spacing: ${10 * scale}px; border-radius: ${7 * scale}px;`);
        action._icon.set_style(`icon-size: ${18 * scale}px; width: ${18 * scale}px; height: ${18 * scale}px;`);
        if (danger)
            action.add_style_class_name('wgestures-item-menu-danger');
        return action;
    }

    _addItemMenuSeparator(menu) {
        const separator = new PopupMenu.PopupSeparatorMenuItem();
        const scale = menu._panelMenuScale;
        separator.set_style(`height: ${scale}px; padding: ${5 * scale}px ${8 * scale}px; margin: 0;`);
        menu.addMenuItem(separator);
    }

    _showItemMenu(button, index, item) {
        const pageId = panelPage(this._config).id;
        const snapshot = panelSlotSnapshot(this._config, pageId, index);
        const menu = this._createItemMenu(button);
        if (item) {
            this._addItemMenuAction(menu, '编辑', () => this._edit(index, null, pageId), 'document-edit-symbolic');
            this._addItemMenuSeparator(menu);
            this._addItemMenuAction(menu, '复制', () => this._copySlot(snapshot, 'copy'), 'edit-copy-symbolic');
            this._addItemMenuAction(menu, '剪切', () => this._copySlot(snapshot, 'cut'), 'edit-cut-symbolic');
        } else {
            for (const [type, label] of Object.entries(PANEL_ACTION_LABELS))
                this._addItemMenuAction(menu, label, () => this._edit(index, type, pageId), FALLBACK_ICONS[type]);
        }
        if (this._clipboard) {
            if (!item) this._addItemMenuSeparator(menu);
            this._addItemMenuAction(menu, '粘贴', () => {
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                    if (this.visible && button.get_parent()) this._requestPaste(button, snapshot);
                    return GLib.SOURCE_REMOVE;
                });
            }, 'edit-paste-symbolic');
        }
        if (item) {
            this._addItemMenuSeparator(menu);
            this._addItemMenuAction(menu, '删除', () => {
                // Rebuilding the tile grid also destroys the menu source.
                // Defer it until the activation signal has unwound.
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                    this._delete(index, pageId);
                    return GLib.SOURCE_REMOVE;
                });
            }, 'user-trash-symbolic', true);
        }
        menu.open();
    }

    _iconFor(item) {
        try {
            if (item.type === 'application') {
                const application = Gio.DesktopAppInfo.new(item.target);
                if (application?.get_icon())
                    return application.get_icon();
                let path = item.target;
                if (!path.startsWith('/') && item.workingDirectory)
                    path = GLib.build_filenamev([item.workingDirectory, path]);
                if (path.startsWith('/') && GLib.file_test(path, GLib.FileTest.IS_REGULAR)) {
                    const info = Gio.File.new_for_path(path).query_info(
                        'standard::icon', Gio.FileQueryInfoFlags.NONE, null
                    );
                    if (info.get_icon())
                        return info.get_icon();
                }
            } else if (item.type === 'file' || item.type === 'folder') {
                const info = Gio.File.new_for_path(item.target).query_info(
                    'standard::icon', Gio.FileQueryInfoFlags.NONE, null
                );
                if (info.get_icon())
                    return info.get_icon();
            } else if (item.type === 'url') {
                const path = this._faviconPath(item.target);
                if (path && GLib.file_test(path, GLib.FileTest.IS_REGULAR))
                    return new Gio.FileIcon({file: Gio.File.new_for_path(path)});
                this._requestFavicon(item.target);
            }
        } catch (_error) {
            // Keep a stable fallback when a configured target was removed.
        }
        return new Gio.ThemedIcon({name: FALLBACK_ICONS[item.type]});
    }

    _faviconPath(target) {
        try {
            const uri = GLib.Uri.parse(target, GLib.UriFlags.NONE);
            const host = uri.get_host()?.toLocaleLowerCase();
            if (!host || !['http', 'https'].includes(uri.get_scheme()?.toLocaleLowerCase()))
                return null;
            return GLib.build_filenamev([
                GLib.get_user_cache_dir(), 'wgestures', 'favicons', `${host}.ico`,
            ]);
        } catch (_error) {
            return null;
        }
    }

    _requestFavicon(target) {
        if (this._faviconRequests.has(target))
            return;
        this._faviconRequests.add(target);
        try {
            const process = Gio.Subprocess.new(
                ['wgestures', '--panel-fetch-icon', target],
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE
            );
            process.wait_check_async(null, (source, result) => {
                try {
                    source.wait_check_finish(result);
                    this._refreshContents();
                } catch (_error) {
                    // Offline sites keep the stable themed browser icon.
                }
            });
        } catch (_error) {
            // Missing helper or an offline site is non-fatal.
        }
    }

    _edit(index, initialType = null, pageId = panelPage(this._config).id) {
        // The editor is a separate GTK process. Close the Shell actor first so
        // its global outside-click handler cannot swallow the editor's first
        // click.
        this.close();
        this._editing = true;
        try {
            const command = ['wgestures', '--panel-edit', String(index), '--panel-page', pageId];
            if (initialType)
                command.push('--panel-type', initialType);
            const process = Gio.Subprocess.new(
                command,
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE
            );
            process.wait_check_async(null, (source, result) => {
                this._editing = false;
                try {
                    source.wait_check_finish(result);
                    this._refreshContents();
                } catch (error) {
                    Main.notifyError('CrossGestures 面板', error.message);
                }
            });
        } catch (error) {
            this._editing = false;
            Main.notifyError('CrossGestures 面板', `无法打开格子编辑器：${error.message}`);
        }
    }

    _activateRunning(executable) {
        // Match windows to processes through /proc comm, the same heuristic
        // the GTK3 backend uses, and raise the first window that fits.
        for (const actor of global.get_window_actors()) {
            const metaWindow = actor.meta_window;
            const pid = metaWindow.get_pid();
            if (pid <= 0)
                continue;
            try {
                const [, contents] = GLib.file_get_contents(`/proc/${pid}/comm`);
                if (!matchesExecutableName(executable, new TextDecoder().decode(contents)))
                    continue;
            } catch (_error) {
                // The process may have exited between enumeration and read.
                continue;
            }
            Main.activateWindow(metaWindow, global.get_current_time());
            return true;
        }
        return false;
    }

    _delete(index, pageId = panelPage(this._config).id) {
        this._updatePages(config => {
            const page = config.pages.find(item => item.id === pageId);
            if (!page)
                return false;
            page.slots[index] = null;
        });
    }

    _resolveExecutable(target, workingDirectory = null) {
        let executable = String(target || '').trim();
        if (!executable.startsWith('/')) {
            if (executable.includes('/')) {
                if (!workingDirectory)
                    throw new Error(`使用相对程序路径时必须填写工作目录：${target}`);
                executable = GLib.build_filenamev([workingDirectory, executable]);
            } else {
                const local = workingDirectory
                    ? GLib.build_filenamev([workingDirectory, executable]) : null;
                executable = local && GLib.file_test(local, GLib.FileTest.IS_REGULAR)
                    ? local : GLib.find_program_in_path(executable);
                if (!executable)
                    throw new Error(`找不到软件或命令：${target}`);
            }
        }
        executable = GLib.canonicalize_filename(executable, null);
        if (!GLib.file_test(executable, GLib.FileTest.IS_REGULAR))
            throw new Error(`程序文件不存在：${executable}`);
        if (!GLib.file_test(executable, GLib.FileTest.IS_EXECUTABLE))
            throw new Error(`程序文件不可执行，请先运行 chmod +x：${executable}`);
        return executable;
    }

    _runCommand(item) {
        // GTK and Shell share one command/terminal launcher. Pass the complete
        // item as one argv entry; the shell never interprets this JSON payload.
        const process = Gio.Subprocess.new(
            ['wgestures', '--run-panel-command', JSON.stringify(item)],
            Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_PIPE
        );
        process.communicate_utf8_async(null, null, (source, result) => {
            try {
                const [_ok, _stdout, stderr] = source.communicate_utf8_finish(result);
                if (!source.get_successful())
                    Main.notifyError('CrossGestures 命令启动失败',
                        stderr?.trim() || '无法打开终端，请检查命令和文件路径。');
            } catch (error) {
                Main.notifyError('CrossGestures 命令启动失败', error.message);
            }
        });
    }

    _execute(item) {
        try {
            if (!validPanelTarget(item.type, item.target))
                throw new Error('格子目标无效');
            if (item.type === 'command') {
                this._runCommand(item);
                return;
            }
            const context = global.create_app_launch_context(global.get_current_time(), -1);
            if (item.type === 'application') {
                const application = Gio.DesktopAppInfo.new(item.target);
                if (!application || item.arguments || item.workingDirectory || item.runAsAdministrator) {
                    const executable = application?.get_executable() ||
                        this._resolveExecutable(item.target, item.workingDirectory);
                    if (item.activateIfRunning && this._activateRunning(executable))
                        return;
                    const argumentsText = String(item.arguments || '').trim();
                    const parsedArguments = argumentsText ? GLib.shell_parse_argv(argumentsText)[1] : [];
                    const command = application ? expandDesktopExec(
                        GLib.shell_parse_argv(application.get_commandline())[1], {
                            name: application.get_name() || '',
                            icon: application.get_string('Icon') || '',
                            filename: application.get_filename() || '',
                        }
                    ) : [executable];
                    command.push(...parsedArguments);
                    if (item.runAsAdministrator) {
                        const pkexec = GLib.find_program_in_path('pkexec');
                        if (!pkexec)
                            throw new Error('系统未安装 pkexec，无法以管理员身份运行');
                        command.unshift(pkexec);
                    }
                    const launcher = new Gio.SubprocessLauncher({
                        flags: Gio.SubprocessFlags.NONE,
                    });
                    if (item.workingDirectory)
                        launcher.set_cwd(item.workingDirectory);
                    else if (!application)
                        launcher.set_cwd(GLib.path_get_dirname(executable));
                    launcher.spawnv(command);
                } else {
                    // Desktop activation normally raises an existing window
                    // when the application supports the freedesktop protocol.
                    application.launch([], context);
                }
                return;
            }
            if (item.type === 'file' || item.type === 'folder') {
                const file = Gio.File.new_for_path(item.target);
                if (!file.query_exists(null))
                    throw new Error(`目标不存在：${item.target}`);
                if (item.type === 'folder') {
                    for (const desktopId of FILE_MANAGER_DESKTOP_IDS) {
                        const fileManager = Gio.DesktopAppInfo.new(desktopId);
                        if (fileManager) {
                            fileManager.launch([file], context);
                            return;
                        }
                    }
                }
                Gio.AppInfo.launch_default_for_uri(file.get_uri(), context);
                return;
            }
            if (item.browser) {
                if (item.browser.startsWith('/')) {
                    Gio.Subprocess.new(
                        [item.browser, item.target], Gio.SubprocessFlags.NONE
                    );
                } else {
                    const browser = Gio.DesktopAppInfo.new(item.browser);
                    if (!browser)
                        throw new Error(`找不到浏览器：${item.browser}`);
                    browser.launch_uris([item.target], context);
                }
                return;
            }
            Gio.AppInfo.launch_default_for_uri(item.target, context);
        } catch (error) {
            Main.notifyError('CrossGestures 面板启动失败', error.message);
        }
    }
}
