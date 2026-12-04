import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {createDefaultConfig, normalizeConfig, SCHEMA_VERSION} from '../core/config.js';
import {createDefaultPanel, normalizePanel, PANEL_SCHEMA_VERSION} from '../core/panel.js';

const decoder = new TextDecoder('utf-8');
const encoder = new TextEncoder();

export function getConfigDirectory() {
    return GLib.build_filenamev([GLib.get_user_config_dir(), 'wgestures']);
}

export function getConfigPath() {
    return GLib.build_filenamev([getConfigDirectory(), 'gestures-v1.json']);
}

export function getPanelConfigPath() {
    return GLib.build_filenamev([getConfigDirectory(), 'panel-v1.json']);
}

function readUtf8(path) {
    const [ok, contents] = GLib.file_get_contents(path);
    if (!ok)
        throw new Error(`Unable to read ${path}`);
    return decoder.decode(contents);
}

function writeUtf8(path, text) {
    if (!GLib.file_set_contents(path, encoder.encode(text)))
        throw new Error(`Unable to write ${path}`);
}

class UnsupportedConfigurationVersion extends Error {}

function parseConfiguration(text, normalize, version) {
    const raw = JSON.parse(text);
    if (raw && typeof raw === 'object' && raw.schemaVersion !== undefined &&
        !(Array.isArray(version) ? version : [version]).includes(raw.schemaVersion))
        throw new UnsupportedConfigurationVersion(`不支持的配置版本：${raw.schemaVersion}；已保留原文件`);
    return normalize(raw);
}

function preserveInvalidConfiguration(path) {
    const preservedPath = `${path}.recovery-${GLib.uuid_string_random()}`;
    Gio.File.new_for_path(path).copy(
        Gio.File.new_for_path(preservedPath), Gio.FileCopyFlags.NONE, null, null
    );
    return preservedPath;
}

function backupBeforeSave(store, normalize, version) {
    const destination = Gio.File.new_for_path(store.path);
    if (!destination.query_exists(null)) return;
    // Revalidate the file on disk, rather than assuming it is still the same
    // version that was loaded before the user edited the settings.
    const contents = readUtf8(store.path);
    try {
        parseConfiguration(contents, normalize, version);
    } catch (error) {
        if (error instanceof UnsupportedConfigurationVersion) throw error;
        preserveInvalidConfiguration(store.path);
        return;
    }
    // Backup I/O errors must abort the save. Catching these as invalid content
    // would replace a valid primary even though no backup was created.
    const backupPath = `${store.path}.bak`;
    const backupTemp = Gio.File.new_for_path(`${backupPath}.tmp`);
    destination.copy(backupTemp, Gio.FileCopyFlags.OVERWRITE, null, null);
    backupTemp.move(Gio.File.new_for_path(backupPath), Gio.FileCopyFlags.OVERWRITE, null, null);
}

function loadConfiguration(store, normalize, createDefaults, version) {
    GLib.mkdir_with_parents(store.directory, 0o700);
    if (!GLib.file_test(store.path, GLib.FileTest.EXISTS)) {
        const defaults = createDefaults();
        store.save(defaults, false);
        return {config: defaults, warnings: [], source: 'defaults'};
    }
    // Read failures are not content corruption. Do not overwrite an unreadable
    // configuration, or a valid file from a newer version of the application.
    const contents = readUtf8(store.path);
    let originalError;
    try {
        return {...parseConfiguration(contents, normalize, version), source: 'primary'};
    } catch (error) {
        if (error instanceof UnsupportedConfigurationVersion) throw error;
        originalError = error;
    }
    const preservedPath = preserveInvalidConfiguration(store.path);
    const backupPath = `${store.path}.bak`;
    let recovered = null;
    if (GLib.file_test(backupPath, GLib.FileTest.EXISTS)) {
        const backupContents = readUtf8(backupPath);
        try {
            recovered = parseConfiguration(backupContents, normalize, version);
        } catch (error) {
            if (error instanceof UnsupportedConfigurationVersion) throw error;
            console.warn(`CrossGestures: 备份配置无效：${error.message}`);
        }
    }
    const config = recovered?.config || createDefaults();
    // Keep writes outside the parsing catch: a failed recovery write must be
    // reported, rather than being mistaken for another invalid configuration.
    store.save(config, false);
    return {
        config,
        warnings: [
            `配置损坏，已从${recovered ? '备份' : '默认值'}恢复；原文件保存在 ${preservedPath}：${originalError.message}`,
            ...(recovered?.warnings || []),
        ],
        source: recovered ? 'backup' : 'defaults-recovery',
    };
}

export class ConfigStore {
    constructor() {
        this.path = getConfigPath();
        this.directory = getConfigDirectory();
    }

    load() {
        return loadConfiguration(this, normalizeConfig, createDefaultConfig, SCHEMA_VERSION);
    }

    save(config, createBackup = true) {
        const normalized = normalizeConfig(config).config;
        GLib.mkdir_with_parents(this.directory, 0o700);
        if (createBackup) backupBeforeSave(this, normalizeConfig, SCHEMA_VERSION);

        const tempPath = `${this.path}.tmp`;
        writeUtf8(tempPath, `${JSON.stringify(normalized, null, 2)}\n`);

        const destination = Gio.File.new_for_path(this.path);
        Gio.File.new_for_path(tempPath).move(
            destination,
            Gio.FileCopyFlags.OVERWRITE,
            null,
            null
        );
        return normalized;
    }
}

export class PanelStore {
    constructor(path = null) {
        this.path = path || getPanelConfigPath();
        this.directory = GLib.path_get_dirname(this.path);
        this._lockProcess = null;
    }

    load() {
        return this._withLock(() => loadConfiguration(this, normalizePanel, createDefaultPanel, [1, PANEL_SCHEMA_VERSION]));
    }

    _withLock(operation) {
        if (this._lockProcess)
            return operation();
        const flock = GLib.find_program_in_path('flock');
        if (!flock)
            throw new Error('面板保存需要 util-linux 提供的 flock');
        GLib.mkdir_with_parents(this.directory, 0o700);
        // Same persistent lock file as Python's LOCK_EX | LOCK_NB. Closing
        // stdin (including Shell process death) releases the kernel lock.
        const process = Gio.Subprocess.new([flock, '-n', '-E', '75', '--',
            `${GLib.canonicalize_filename(this.path, null)}.lock`, 'sh', '-c',
            'printf "locked\\n"; read -r ignored || :'],
        Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE);
        try {
            const stream = new Gio.DataInputStream({base_stream: process.get_stdout_pipe()});
            let line;
            try { [line] = stream.read_line_utf8(null); }
            finally { stream.close(null); }
            if (line !== 'locked') {
                process.wait(null);
                if (process.get_if_exited() && process.get_exit_status() === 75)
                    throw new Error('面板正在保存，请稍后重试');
                throw new Error('无法取得面板配置锁');
            }
            this._lockProcess = process;
            return operation();
        } finally {
            this._lockProcess = null;
            try { process.get_stdin_pipe().close(null); }
            finally { process.wait(null); }
        }
    }

    update(mutate) {
        return this._withLock(() => {
            const config = this.load().config;
            if (mutate(config) === false)
                return {config, changed: false};
            return {config: this.save(config), changed: true};
        });
    }

    save(config, createBackup = true) {
        return this._withLock(() => this._save(config, createBackup));
    }

    _save(config, createBackup) {
        const normalized = normalizePanel(config).config;
        GLib.mkdir_with_parents(this.directory, 0o700);
        if (createBackup) backupBeforeSave(this, normalizePanel, [1, PANEL_SCHEMA_VERSION]);
        const tempPath = `${this.path}.tmp`;
        writeUtf8(tempPath, `${JSON.stringify(normalized, null, 2)}\n`);
        const destination = Gio.File.new_for_path(this.path);
        Gio.File.new_for_path(tempPath).move(
            destination, Gio.FileCopyFlags.OVERWRITE, null, null
        );
        return normalized;
    }
}
