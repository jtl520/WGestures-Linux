import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {ConfigStore, PanelStore} from '../gnome-extension/shell/storage.js';
import {createDefaultConfig} from '../gnome-extension/core/config.js';
import {createDefaultPanel, expandDesktopExec} from '../gnome-extension/core/panel.js';

const root = GLib.dir_make_tmp('crossgestures-gnome-storage-XXXXXX');
const decoder = new TextDecoder();
let passed = 0;
function assert(condition, message) {
    if (!condition) throw new Error(message);
}
function read(path) { return decoder.decode(GLib.file_get_contents(path)[1]); }
function write(path, value) { GLib.file_set_contents(path, value); }
function children(path) {
    const file = Gio.File.new_for_path(path);
    const enumeration = file.enumerate_children('standard::name,standard::type', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
    const result = [];
    try {
        for (let info = enumeration.next_file(null); info; info = enumeration.next_file(null))
            result.push({file: file.get_child(info.get_name()), type: info.get_file_type(), name: info.get_name()});
    } finally { enumeration.close(null); }
    return result;
}
function removeTree(path) {
    for (const child of children(path)) {
        if (child.type === Gio.FileType.DIRECTORY) removeTree(child.file.get_path());
        else child.file.delete(null);
    }
    Gio.File.new_for_path(path).delete(null);
}
function throws(callback) {
    let threw = false;
    try { callback(); } catch (_) { threw = true; }
    assert(threw, 'operation unexpectedly succeeded');
}
function test(name, run) {
    run();
    passed++;
    print('ok - ' + name);
}
function fixture(name, Store) {
    const directory = GLib.build_filenamev([root, `${name}-${GLib.uuid_string_random()}`]);
    GLib.mkdir_with_parents(directory, 0o700);
    const store = new Store();
    store.directory = directory;
    store.path = GLib.build_filenamev([directory, 'config.json']);
    return store;
}
try {
    for (const [label, Store, defaults] of [['gestures', ConfigStore, createDefaultConfig], ['panel', PanelStore, createDefaultPanel]]) {
        const version = defaults().schemaVersion;
        test(`${label}: initial load creates normal defaults`, () => {
            const store = fixture(label, Store);
            assert(store.load().source === 'defaults', 'wrong initial source');
            assert(JSON.parse(read(store.path)).schemaVersion === version, 'defaults not saved');
        });
        test(`${label}: newer valid JSON is not replaced even with a valid backup`, () => {
            const store = fixture(label, Store);
            const newer = JSON.stringify({...defaults(), schemaVersion: version + 1});
            write(store.path, newer);
            write(store.path + '.bak', JSON.stringify(defaults()));
            throws(() => store.load());
            assert(read(store.path) === newer, 'newer configuration was overwritten');
            assert(children(store.directory).filter(child => !child.name.endsWith('.lock')).length === 2, 'unexpected recovery file for an unknown version');
        });
        test(`${label}: invalid content is preserved before backup recovery`, () => {
            const store = fixture(label, Store);
            write(store.path, '{ invalid original');
            const backup = JSON.stringify(defaults());
            write(store.path + '.bak', backup);
            assert(store.load().source === 'backup', 'backup was not recovered');
            const recovery = children(store.directory).find(child => child.name.startsWith('config.json.recovery-'));
            assert(recovery && read(recovery.file.get_path()) === '{ invalid original', 'original bytes were not retained');
            assert(read(store.path + '.bak') === backup, 'good backup was replaced');
        });
        test(`${label}: invalid primary and backup preserve both original files`, () => {
            const store = fixture(label, Store);
            write(store.path, 'bad primary');
            write(store.path + '.bak', 'bad backup');
            assert(store.load().source === 'defaults-recovery', 'default recovery failed');
            const recovery = children(store.directory).find(child => child.name.startsWith('config.json.recovery-'));
            assert(recovery && read(recovery.file.get_path()) === 'bad primary', 'bad primary lost');
            assert(read(store.path + '.bak') === 'bad backup', 'bad backup lost');
        });
        test(`${label}: primary I/O failure does not enter recovery`, () => {
            const store = fixture(label, Store);
            GLib.mkdir_with_parents(store.path, 0o700);
            throws(() => store.load());
            assert(children(store.directory).filter(child => !child.name.endsWith('.lock')).length === 1, 'I/O failure attempted recovery');
        });
        test(`${label}: backup I/O failure does not overwrite the primary`, () => {
            const store = fixture(label, Store);
            write(store.path, 'invalid primary');
            GLib.mkdir_with_parents(store.path + '.bak', 0o700);
            throws(() => store.load());
            assert(read(store.path) === 'invalid primary', 'primary overwritten after backup read failure');
        });
        test(`${label}: normal save backs up the previous valid contents`, () => {
            const store = fixture(label, Store);
            const original = JSON.stringify(defaults());
            write(store.path, original);
            store.save(defaults());
            assert(read(store.path + '.bak') === original, 'valid prior configuration was not backed up');
            assert(JSON.parse(read(store.path)).schemaVersion === version, 'new configuration was not saved');
        });
        test(`${label}: save rejects a newer configuration written after load`, () => {
            const store = fixture(label, Store);
            const cached = store.load().config;
            const newer = JSON.stringify({...defaults(), schemaVersion: version + 1});
            write(store.path, newer);
            throws(() => store.save(cached));
            assert(read(store.path) === newer, 'save overwrote the newer configuration');
            assert(children(store.directory).filter(child => !child.name.endsWith('.lock')).length === 1, 'rejected save changed other files');
        });
        test(`${label}: save rejects primary I/O errors before creating its temporary output`, () => {
            const store = fixture(label, Store);
            GLib.mkdir_with_parents(store.path, 0o700);
            throws(() => store.save(defaults()));
            assert(GLib.file_test(store.path, GLib.FileTest.IS_DIR), 'unreadable primary was replaced');
            assert(children(store.directory).filter(child => !child.name.endsWith('.lock')).length === 1, 'failed primary read created output files');
        });
        test(`${label}: failed backup write aborts save without replacing the valid primary`, () => {
            const store = fixture(label, Store);
            const original = JSON.stringify(defaults());
            write(store.path, original);
            GLib.mkdir_with_parents(store.path + '.bak', 0o700);
            throws(() => store.save(defaults()));
            assert(read(store.path) === original, 'primary replaced after backup write failure');
            assert(GLib.file_test(store.path + '.bak', GLib.FileTest.IS_DIR), 'backup path replaced despite write failure');
            assert(!children(store.directory).some(child => child.name.includes('.recovery-')), 'backup I/O failure was misclassified as bad primary content');
        });
        test(`${label}: save preserves corrupt primary bytes and keeps the existing backup`, () => {
            const store = fixture(label, Store);
            write(store.path, 'invalid contents written after load');
            const backup = JSON.stringify(defaults());
            write(store.path + '.bak', backup);
            store.save(defaults());
            const recovery = children(store.directory).find(child => child.name.startsWith('config.json.recovery-'));
            assert(recovery && read(recovery.file.get_path()) === 'invalid contents written after load', 'save lost corrupt primary contents');
            assert(read(store.path + '.bak') === backup, 'save rotated corrupt content over the good backup');
            assert(JSON.parse(read(store.path)).schemaVersion === version, 'valid replacement was not saved');
        });
    }
    test('panel: v1 load and subsequent v2 save retain original slots and backup', () => {
        const store = fixture('migration', PanelStore);
        const legacy = {schemaVersion: 1, slots: Array(16).fill(null)};
        legacy.slots[15] = {id: 'last', label: 'Last', type: 'application', target: '/usr/bin/true'};
        const original = JSON.stringify(legacy);
        write(store.path, original);
        const migrated = store.load().config;
        assert(migrated.schemaVersion === 2 && migrated.pages[0].slots[15].id === 'last', 'v1 migration lost a slot');
        assert(read(store.path) === original, 'read should not rewrite the legacy file');
        migrated.pages.push({id: 'page-2', name: '第 2 页', slots: Array(16).fill(null)});
        migrated.activePageId = 'page-2';
        store.save(migrated);
        const saved = store.load().config;
        assert(saved.pages.length === 2 && saved.activePageId === 'page-2', 'v2 pages were not saved');
        assert(!Object.hasOwn(JSON.parse(read(store.path)), 'slots'), 'v2 save retained root slots');
        assert(read(store.path + '.bak') === original, 'legacy source was not backed up');
    });
    test('panel: broken v2 page preserves bytes and recovers the complete backup', () => {
        const store = fixture('broken-page', PanelStore);
        const valid = createDefaultPanel();
        valid.pages.push({id: 'other', name: 'Other', slots: Array(16).fill(null)});
        valid.activePageId = 'other';
        const broken = JSON.stringify({...valid, pages: [...valid.pages, {id: 'broken'}]});
        write(store.path, broken);
        write(store.path + '.bak', JSON.stringify(valid));
        const loaded = store.load();
        assert(loaded.source === 'backup' && loaded.config.pages.length === 2, 'broken page was silently dropped');
        const recovery = children(store.directory).find(child => child.name.startsWith('config.json.recovery-'));
        assert(recovery && read(recovery.file.get_path()) === broken, 'broken page source was not preserved');
    });
    test('panel: update is reentrant, rolls back failed mutations and releases its lock', () => {
        const store = fixture('transaction', PanelStore);
        store.load();
        const original = read(store.path);
        throws(() => store.update(config => { config.pages[0].name = 'Bad'; throw new Error('abort'); }));
        assert(read(store.path) === original, 'failed mutation was written');
        const result = store.update(config => {
            assert(store.load().config.schemaVersion === 2, 'nested read failed');
            config.pages[0].name = 'Committed';
        });
        assert(result.changed && store.load().config.pages[0].name === 'Committed', 'next transaction did not acquire lock');
        const beforeNoop = read(store.path);
        assert(!store.update(() => false).changed && read(store.path) === beforeNoop, 'no-op was written');
    });
    test('panel: Python and GJS share a nonblocking kernel lock and release it on EOF', () => {
        const store = fixture('cross-runtime-lock', PanelStore);
        store.load();
        const process = Gio.Subprocess.new(['python3', '-c',
            'import fcntl,sys; f=open(sys.argv[1], "a"); fcntl.flock(f, fcntl.LOCK_EX|fcntl.LOCK_NB); print("locked",flush=True); sys.stdin.read()',
            store.path + '.lock'], Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE);
        const stream = new Gio.DataInputStream({base_stream: process.get_stdout_pipe()});
        assert(stream.read_line_utf8(null)[0] === 'locked', 'Python failed to acquire lock');
        const before = read(store.path);
        const start = GLib.get_monotonic_time();
        throws(() => store.update(config => { config.pages[0].name = 'Blocked'; }));
        assert(GLib.get_monotonic_time() - start < 1000000, 'GJS waited on the busy lock');
        assert(read(store.path) === before, 'contending writer changed the file');
        process.get_stdin_pipe().close(null);
        process.wait(null);
        store.update(config => {
            const probe = Gio.Subprocess.new(['python3', '-c',
                'import fcntl,sys; f=open(sys.argv[1], "a");\ntry: fcntl.flock(f, fcntl.LOCK_EX|fcntl.LOCK_NB)\nexcept BlockingIOError: sys.exit(75)',
                store.path + '.lock'], Gio.SubprocessFlags.NONE);
            probe.wait(null);
            assert(probe.get_exit_status() === 75, 'Python entered a GJS transaction');
            config.pages[0].name = 'Unlocked';
        });
        assert(store.load().config.pages[0].name === 'Unlocked', 'lock was not released on EOF');
    });
    test('native GLib parsing and desktop field expansion preserve fixed arguments', () => {
        throws(() => GLib.shell_parse_argv(''));
        const [, argv] = GLib.shell_parse_argv('/usr/bin/env FIXED=1 /app/program "two words" %U %i %c %k 100%%');
        const expanded = expandDesktopExec(argv, {name: 'App Name', icon: 'app-icon', filename: '/tmp/app.desktop'});
        assert(JSON.stringify(expanded) === JSON.stringify(['/usr/bin/env', 'FIXED=1', '/app/program', 'two words', '--icon', 'app-icon', 'App Name', '/tmp/app.desktop', '100%']), 'desktop Exec expansion changed fixed arguments');
    });
    test('native DesktopAppInfo retains its wrapper, fixed parameters and source filename', () => {
        const filename = GLib.build_filenamev([root, 'regression.desktop']);
        write(filename, '[Desktop Entry]\nType=Application\nName=Regression App\nIcon=test-icon\nExec=/usr/bin/env FIXED=1 /usr/bin/true --fixed %U %c %k\n');
        const app = Gio.DesktopAppInfo.new_from_filename(filename);
        assert(app !== null, 'desktop fixture was not loaded');
        const [, argv] = GLib.shell_parse_argv(app.get_commandline());
        const expanded = expandDesktopExec(argv, {name: app.get_name(), icon: app.get_string('Icon'), filename: app.get_filename()});
        assert(JSON.stringify(expanded) === JSON.stringify(['/usr/bin/env', 'FIXED=1', '/usr/bin/true', '--fixed', 'Regression App', filename]), 'DesktopAppInfo expansion lost original parameters');
    });
    print(`${passed}/${passed} GNOME native storage/parsing regressions passed`);
} finally {
    removeTree(root);
}
