#!/usr/bin/env python3
"""Verify GTK and GNOME apply the same full-item transfers and stale guards."""
import copy
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'linux'))
from wgestures.panel import capture_panel_item, transfer_panel_item

item = dict(id='source', label='中文工具', type='url', target='https://example.com',
            description='完整配置', arguments='--new-window', workingDirectory='/tmp',
            browser='firefox.desktop', runAsAdministrator=True, activateIfRunning=True)
base = dict(schemaVersion=2, activePageId='a', pages=[
    dict(id='a', name='第一页', slots=[item, dict(item, id='other', target='https://example.org')]+[None]*14),
    dict(id='b', name='第二页', slots=[None]*16)])
fixtures = []
for mode in ('move', 'copy', 'cut'):
    for target_page in (('a',) if mode == 'move' else ('a', 'b')):
        for index in (1, 2):
            fixtures.append(dict(name=f'{mode}-{target_page}-{index}', config=copy.deepcopy(base),
                                 mode=mode, targetPage=target_page, index=index))
for mode in ('move', 'copy', 'cut'):
    for change in ('source', 'target', 'missing-target', 'missing-source'):
        if mode == 'move' and change.startswith('missing-'): continue
        fixtures.append(dict(name=f'{mode}-{change}', config=copy.deepcopy(base), mode=mode,
                             targetPage='a' if mode == 'move' else 'b', index=1, change=change))
for mode in ('copy', 'cut'):
    value = copy.deepcopy(base)
    value['pages'][1]['slots'][5] = copy.deepcopy(item)
    fixtures.append(dict(name=f'{mode}-collision', config=value, mode=mode, targetPage='b', index=1))

script = """
import {panelSlotSnapshot, movePanelSlot, pastePanelSlot} from './gnome-extension/core/panel.js';
let input='';for await(const chunk of process.stdin) input+=chunk;
process.stdout.write(JSON.stringify(JSON.parse(input).map(fixture=>{
 const config=fixture.config,source=panelSlotSnapshot(config,'a',0),
       target=panelSlotSnapshot(config,fixture.targetPage,fixture.index);
 if(fixture.change==='source') config.pages[0].slots[0].label='已编辑';
 if(fixture.change==='target') config.pages.find(p=>p.id===target.pageId).slots[target.index]={...source.item,id:'new'};
 if(fixture.change==='missing-source') config.pages=config.pages.filter(p=>p.id!=='a');
 if(fixture.change==='missing-target') config.pages=config.pages.filter(p=>p.id!==target.pageId);
 let counter=0;
 try {const changed=fixture.mode==='move'?movePanelSlot(config,source,target):
       pastePanelSlot(config,{mode:fixture.mode,source},target,()=>`item-parity-${++counter}`);
       return {changed,config};} catch(e) {return {error:true,config};}
})));
"""
js = json.loads(subprocess.run(['node', '--input-type=module', '-e', script], cwd=ROOT,
                              input=json.dumps(fixtures), text=True, capture_output=True, check=True).stdout)
for fixture, actual in zip(fixtures, js):
    config = copy.deepcopy(fixture['config'])
    source = capture_panel_item(config, 'a', 0)
    target = capture_panel_item(config, fixture['targetPage'], fixture['index'])
    change = fixture.get('change')
    if change == 'source': config['pages'][0]['slots'][0]['label'] = '已编辑'
    if change == 'target':
        next(p for p in config['pages'] if p['id'] == target['pageId'])['slots'][target['index']] = dict(source['item'], id='new')
    if change == 'missing-source': config['pages'] = [p for p in config['pages'] if p['id'] != 'a']
    if change == 'missing-target': config['pages'] = [p for p in config['pages'] if p['id'] != target['pageId']]
    try:
        with patch('wgestures.panel.uuid.uuid4', return_value=SimpleNamespace(hex='parity-1')):
            changed = transfer_panel_item(config, source, target['pageId'], target['index'],
                                          fixture['mode'], target, replace=True)
        expected = dict(changed=changed, config=config)
    except ValueError:
        expected = dict(error=True, config=config)
    assert actual == expected, f"Transfer backend mismatch: {fixture['name']}: {actual} != {expected}"
print(json.dumps(dict(passed=True, fixtures=len(fixtures),
    checks='move/swap, independent copy, cross-page cut, full fields, stale source/target, deleted pages, ID collisions')))
