#!/usr/bin/env python3
"""Check that GTK and GNOME migrate and round-trip the same panel files."""
import json
from pathlib import Path
import subprocess
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'linux'))
from wgestures.panel import normalize_panel, panel_page_numbers

item = {'id': 'same', 'type': 'url', 'target': 'https://example.com', 'label': '工具',
        'arguments': '--new-window', 'description': '保留参数', 'browser': 'firefox.desktop'}
fixtures = [
    {'schemaVersion': 1, 'slots': [None]*15 + [item]},
    {'schemaVersion': 2, 'activePageId': 'b', 'pages': [
        {'id':'a','name':'第一页','slots':[item]},
        {'id':'b','name':'第二页','slots':[None]*8+[item]}]},
    {'schemaVersion': 2, 'activePageId': {}, 'pages': [
        {'id':'same','slots':[item,item,dict(item,id='slot-2')]},
        {'id':'same','slots':[None]*16}, {'id':'page-2','slots':[None]*16}]},
    {'schemaVersion': 2, 'activePageId': 'missing', 'pages': [
        {'id':'','name':' ','slots':[]}, {'id':'page-1','slots':[item]}]},
    {'schemaVersion': 2, 'activePageId': 'p-99', 'pages': [
        {'id':'p-'+str(i),'slots':[dict(item,id='i-'+str(i))]} for i in range(100)]},
    {'schemaVersion': 2, 'pages': []},
    {'schemaVersion': 2, 'pages': [{'slots': [item]}, {'slots': None}]},
    {'schemaVersion': 3, 'pages': []},
]
command = {'type': 'command', 'target': '  printf "%s\\n" {file}\n',
           'commandFile': '/tmp/脚本 \'$()`% 文件 ', 'workingDirectory': '/tmp/工作目录 ',
           'keepTerminalOpen': False}
fixtures.extend([
    {'schemaVersion': 2, 'pages': [{'id': 'commands', 'slots': [
        command, dict(command, keepTerminalOpen=True),
        {'type': 'command', 'target': 'pwd'},
        dict(command, keepTerminalOpen='false'),
    ]}]},
    {'schemaVersion': 2, 'pages': [{'id': 'invalid-commands', 'slots': [
        dict(command, target=4), dict(command, target='echo\0bad'),
        dict(command, commandFile=['/tmp/array-path']),
        dict(command, workingDirectory=['/tmp/array-path']),
        dict(command, commandFile='relative'),
        dict(command, workingDirectory='/tmp/nul\0path'),
    ]}]},
])
script = """
import {normalizePanel} from './gnome-extension/core/panel.js';
let input='';for await (const chunk of process.stdin) input+=chunk;
process.stdout.write(JSON.stringify(JSON.parse(input).map(raw=>{
 try {const config=normalizePanel(raw).config;
      if(JSON.stringify(normalizePanel(config).config)!==JSON.stringify(config)) throw Error('Unstable round-trip');
      return {config};} catch(error){return {error:true};}
})));
"""
result = subprocess.run(['node','--input-type=module','-e',script], cwd=ROOT,
                        input=json.dumps(fixtures),text=True,capture_output=True,check=True)
js_results = json.loads(result.stdout)
for index, (raw, js) in enumerate(zip(fixtures, js_results)):
    try:
        config = normalize_panel(raw)['config']
        assert normalize_panel(config)['config'] == config
        py = {'config': config}
    except (ValueError, TypeError):
        py = {'error': True}
    assert py == js, 'GTK/GNOME panel fixture {0} differs: {1}'.format(index, (py,js))
print(json.dumps({'passed': True, 'fixtures':len(fixtures),
                  'checks':'legacy migration, active page, duplicates, 100 pages, command metadata, invalid/future files, stable round-trip'}))

navigation = [(current, count) for count in (1, 2, 3, 4, 5, 6, 7, 10, 100, 1000)
              for current in range(1, count + 1)]
script = """
import {panelPageNumbers} from './gnome-extension/core/panel.js';
let input='';for await(const chunk of process.stdin) input+=chunk;
console.log(JSON.stringify(JSON.parse(input).map(([current,count])=>panelPageNumbers(current,count))));
"""
result = subprocess.run(['node', '--input-type=module', '-e', script], cwd=ROOT,
                        input=json.dumps(navigation), text=True, capture_output=True, check=True)
for (current, count), js in zip(navigation, json.loads(result.stdout)):
    numbers = panel_page_numbers(current, count)
    assert numbers == js
    actual = [number for number in numbers if number is not None]
    assert len(numbers) <= 5 and actual == sorted(set(actual))
    assert actual[0] == 1 and actual[-1] == count and current in actual
print(json.dumps({'passed': True, 'navigationCases': len(navigation)}))
