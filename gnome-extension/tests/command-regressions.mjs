import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {createDefaultPanel, defaultPanelLabel, normalizePanel, PANEL_ITEM_TYPES,
    panelPage, panelSlotSnapshot, pastePanelSlot, validPanelTarget} from '../core/panel.js';

const tests = [];
const test = (name, run) => tests.push({name, run});
const command = {
    id: 'command-source', label: '命令示例', type: 'command',
    target: 'printf "%s\\n" "a b" "$HOME" \'quote"\'\nprintf \'%s\' \'中文; $(literal) `literal` \\ path\'',
    commandFile: '/tmp/命令 文件/quote\'"$()` script.sh',
    workingDirectory: '/tmp/工作 目录/quote\'"$()`', keepTerminalOpen: false,
    description: '保留完整命令和路径',
};
const configuration = item => {
    const config = createDefaultPanel();
    config.pages[0].slots[0] = {...item};
    return config;
};

test('command is the fifth schema-2 panel type and has a concise default label', () => {
    assert.deepEqual(PANEL_ITEM_TYPES, ['application', 'file', 'folder', 'url', 'command']);
    assert.equal(createDefaultPanel().schemaVersion, 2);
    assert.equal(defaultPanelLabel('command', command.target), '运行命令');
    assert.equal(validPanelTarget('command', command.target), true);
    assert.equal(validPanelTarget('command', 'echo C:\\some\\path'), true);
    assert.equal(validPanelTarget('command', ' \n\t '), false);
});

test('command normalization keeps shell syntax, paths and explicit false unchanged', () => {
    const normalized = normalizePanel(configuration(command));
    assert.equal(normalized.warnings.length, 0);
    assert.deepEqual(normalized.config.pages[0].slots[0], command);
    assert.deepEqual(normalizePanel(normalized.config).config, normalized.config);
});

test('new commands default to keeping the terminal open and accept explicit true', () => {
    for (const fields of [{}, {keepTerminalOpen: true}, {keepTerminalOpen: 'false'}, {keepTerminalOpen: 0}]) {
        const item = normalizePanel(configuration({type: 'command', target: 'pwd', ...fields})).config.pages[0].slots[0];
        assert.equal(item.label, '运行命令');
        assert.equal(item.keepTerminalOpen, true);
        assert.equal(Object.hasOwn(item, 'commandFile'), false);
    }
});

test('command preserves meaningful outer whitespace in shell text and absolute paths', () => {
    const original = {...command, target: `  ${command.target}\n`,
        commandFile: command.commandFile + ' ', workingDirectory: command.workingDirectory + ' '};
    assert.deepEqual(normalizePanel(configuration(original)).config.pages[0].slots[0], original);
});

test('invalid command targets, paths and NUL shell text reject the item with a warning', () => {
    for (const item of [{...command, workingDirectory: 'relative directory'},
        {...command, workingDirectory: '/tmp/invalid\0path'}, {...command, target: 'printf valid\0invalid'},
        {...command, commandFile: 'relative script.sh'}, {...command, commandFile: '/tmp/invalid\0script.sh'},
        ...['commandFile', 'workingDirectory'].flatMap(key =>
            [['/tmp/array-path'], {path: '/tmp/object-path'}, true, 4].map(value => ({...command, [key]: value}))),
        ...[4, true, ['echo', 'not a command string'], {command: 'pwd'}, null].map(target => ({...command, target}))]) {
        const result = normalizePanel(configuration(item));
        assert.equal(result.config.pages[0].slots[0], null);
        assert.ok(result.warnings.length > 0);
    }
});

test('schema-1 migration keeps command metadata without changing schema-2 compatibility', () => {
    const slots = Array(16).fill(null); slots[15] = {...command};
    const result = normalizePanel({schemaVersion: 1, slots}).config;
    assert.equal(result.schemaVersion, 2);
    assert.deepEqual(result.pages[0].slots[15], command);
});

test('cross-page repeated copies retain command metadata and use independent IDs', () => {
    const config = normalizePanel(configuration(command)).config;
    config.pages.push({id: 'second', name: 'Second', slots: Array(16).fill(null)});
    const clip = {mode: 'copy', source: panelSlotSnapshot(config, 'page-1', 0)};
    for (const index of [0, 1])
        pastePanelSlot(config, clip, panelSlotSnapshot(config, 'second', index), () => `copy-${index}`);
    const restored = normalizePanel(config).config;
    for (const index of [0, 1])
        assert.deepEqual(restored.pages[1].slots[index], {...command, id: `copy-${index}`});
    assert.deepEqual(restored.pages[0].slots[0], command);
});

test('cross-page cut moves the complete command and retains its identity', () => {
    const config = normalizePanel(configuration(command)).config;
    config.pages.push({id: 'second', name: 'Second', slots: Array(16).fill(null)});
    pastePanelSlot(config, {mode: 'cut', source: panelSlotSnapshot(config, 'page-1', 0)},
        panelSlotSnapshot(config, 'second', 3), () => 'unused');
    const restored = normalizePanel(config).config;
    assert.equal(restored.pages[0].slots[0], null);
    assert.deepEqual(restored.pages[1].slots[3], command);
});

function panelFixture(failure = null) {
    const url = new URL('../shell/panel.js', import.meta.url);
    const source = readFileSync(url, 'utf8').replaceAll('import.meta.url', JSON.stringify(url.href));
    const declaration = /export class QuickPanel\b/;
    const offset = source.search(declaration);
    assert.notEqual(offset, -1);
    const body = source.slice(offset).replace(declaration, 'class QuickPanel');
    const argv = [], errors = [];
    const Panel = vm.runInNewContext(`${body}\nQuickPanel;`, {
        validPanelTarget, panelPage,
        global: {get_current_time: () => 1, create_app_launch_context: () => ({})},
        Main: {notifyError: (...values) => errors.push(values)},
        Gio: {SubprocessFlags: {NONE: 0, STDOUT_SILENCE: 1, STDERR_SILENCE: 2, STDERR_PIPE: 4},
            Subprocess: {new: values => {
                argv.push(Array.from(values));
                return {wait_check_async(_cancel, callback) { callback(this, {}); },
                    wait_check_finish() { if (failure) throw failure; return true; },
                    communicate_utf8_async(_stdin, _cancel, callback) { callback(this, {}); },
                    communicate_utf8_finish() { return [true, '', failure ? failure.message : '']; },
                    get_successful() { return !failure; }};
            }}},
        GLib: {shell_parse_argv: () => { throw new Error('Command must not be split by GNOME'); }},
    });
    const panel = Object.create(Panel.prototype);
    panel._config = configuration(command);
    panel.close = () => {};
    panel._refreshContents = () => {};
    return {panel, argv, errors};
}

test('command launch passes complete shell syntax and paths as one JSON argument', () => {
    const {panel, argv, errors} = panelFixture();
    panel._execute(command);
    assert.equal(errors.length, 0);
    assert.equal(argv.length, 1);
    assert.deepEqual(argv[0].slice(0, 2), ['wgestures', '--run-panel-command']);
    assert.equal(argv[0].length, 3);
    assert.deepEqual(JSON.parse(argv[0][2]), command);
});

test('command helper failure is visible to the user', () => {
    const {panel, argv, errors} = panelFixture(new Error('terminal fixture unavailable'));
    panel._execute(command);
    assert.equal(argv.length, 1);
    assert.equal(errors.length, 1);
    assert.match(errors[0][1], /terminal fixture unavailable/);
});

test('command editor preserves the captured page and type as separate arguments', () => {
    const {panel, argv, errors} = panelFixture();
    panel._edit(7, 'command', 'page " $() ; 中文');
    assert.equal(errors.length, 0);
    assert.equal(panel._editing, false);
    assert.deepEqual(argv, [['wgestures', '--panel-edit', '7', '--panel-page',
        'page " $() ; 中文', '--panel-type', 'command']]);
});

let failed = 0;
for (const {name, run} of tests) {
    try { run(); console.log(`ok - ${name}`); }
    catch (error) { failed++; console.error(`not ok - ${name}\n${error.stack}`); }
}
console.log(`${tests.length - failed}/${tests.length} GNOME command regressions passed`);
process.exitCode = failed ? 1 : 0;
