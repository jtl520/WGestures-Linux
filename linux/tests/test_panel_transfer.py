"""Panel transfers must preserve data across pages, failures and other writers."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from wgestures.panel import (PanelStore, create_default_panel, panel_slots,
    add_panel_page, remove_panel_page, capture_panel_item, replace_panel_item,
    transfer_panel_item)


def full_item(identity='a', item_type='application'):
    return dict(id=identity, label='完整配置', type=item_type,
                target={'application': '/usr/bin/example', 'file': '/tmp/a.txt',
                        'folder': '/tmp', 'url': 'https://example.com'}[item_type],
                description='描述', arguments='--profile "中文目录"',
                workingDirectory='/tmp', browser='firefox.desktop',
                runAsAdministrator=True, activateIfRunning=True)


class PanelTransferTests(unittest.TestCase):
    def setUp(self):
        self.config = create_default_panel()
        self.first = self.config['activePageId']
        self.second = add_panel_page(self.config)['id']
        panel_slots(self.config, self.first)[0] = full_item()

    def transfer(self, mode, target_page=None, index=1, source=None, replace=False):
        target_page = target_page or self.first
        source = source or capture_panel_item(self.config, self.first, 0)
        return transfer_panel_item(self.config, source, target_page, index, mode,
                                   capture_panel_item(self.config, target_page, index), replace)

    def test_move_empty_then_swap_preserves_every_field_and_identity(self):
        original = copy.deepcopy(panel_slots(self.config, self.first)[0])
        self.assertTrue(self.transfer('move'))
        slots = panel_slots(self.config, self.first)
        self.assertIsNone(slots[0])
        self.assertEqual(slots[1], original)
        slots[0] = full_item('b', 'url')
        other = copy.deepcopy(slots[0])
        self.transfer('move')
        self.assertEqual(slots[:2], [original, other])

    def test_self_move_and_cut_leave_config_unchanged(self):
        before = copy.deepcopy(self.config)
        for mode in ('move', 'cut'):
            self.assertFalse(self.transfer(mode, index=0))
            self.assertEqual(self.config, before)

    def test_copy_all_four_types_repeatably_from_snapshot_after_source_deleted(self):
        for item_type in ('application', 'file', 'folder', 'url'):
            with self.subTest(item_type=item_type):
                self.setUp()
                panel_slots(self.config, self.first)[0] = full_item(item_type=item_type)
                snapshot = capture_panel_item(self.config, self.first, 0)
                remove_panel_page(self.config, self.first)
                for index in (0, 1):
                    self.transfer('copy', self.second, index, snapshot)
                copies = panel_slots(self.config, self.second)[:2]
                self.assertEqual(len({snapshot['item']['id'], copies[0]['id'], copies[1]['id']}), 3)
                for item in copies:
                    self.assertEqual(dict(item, id='a'), snapshot['item'])
                copies[0]['label'] = '只改副本'
                self.assertEqual(copies[1]['label'], '完整配置')
                self.assertEqual(snapshot['item']['label'], '完整配置')

    def test_cut_cross_page_and_id_collision(self):
        source = capture_panel_item(self.config, self.first, 0)
        panel_slots(self.config, self.second)[4] = full_item()
        self.transfer('cut', self.second)
        self.assertIsNone(panel_slots(self.config, self.first)[0])
        moved = panel_slots(self.config, self.second)[1]
        self.assertNotEqual(moved['id'], source['item']['id'])
        self.assertEqual(dict(moved, id='a'), source['item'])
        self.assertEqual(panel_slots(self.config, self.second)[4], source['item'])

    def test_cross_page_swap_does_not_duplicate_ids(self):
        slots = panel_slots(self.config, self.second)
        slots[1] = full_item('b', 'url')
        slots[2] = full_item('a', 'file')
        panel_slots(self.config, self.first)[3] = full_item('b', 'folder')
        self.transfer('move', self.second)
        for page in self.config['pages']:
            ids = [item['id'] for item in page['slots'] if item]
            self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(panel_slots(self.config, self.first)[0]['type'], 'url')
        self.assertEqual(slots[1]['type'], 'application')

    def test_occupied_paste_needs_confirmation_and_keeps_source_until_commit(self):
        panel_slots(self.config, self.second)[1] = full_item('other', 'url')
        before = copy.deepcopy(self.config)
        with self.assertRaisesRegex(ValueError, '确认'):
            self.transfer('cut', self.second)
        self.assertEqual(self.config, before)
        self.transfer('cut', self.second, replace=True)
        self.assertIsNone(panel_slots(self.config, self.first)[0])
        self.assertEqual(panel_slots(self.config, self.second)[1], before['pages'][0]['slots'][0])

    def test_changed_or_deleted_source_or_destination_rejects_without_mutation(self):
        for mode in ('move', 'cut'):
            for change in ('source', 'destination', 'source-page', 'destination-page'):
                with self.subTest(mode=mode, change=change):
                    self.setUp()
                    source = capture_panel_item(self.config, self.first, 0)
                    target = capture_panel_item(self.config, self.second, 1)
                    if change == 'source': panel_slots(self.config, self.first)[0]['label'] = '编辑了'
                    elif change == 'destination': panel_slots(self.config, self.second)[1] = full_item('new')
                    elif change == 'source-page': remove_panel_page(self.config, self.first)
                    else: remove_panel_page(self.config, self.second)
                    before = copy.deepcopy(self.config)
                    with self.assertRaises(ValueError):
                        transfer_panel_item(self.config, source, self.second, 1, mode, target, True)
                    self.assertEqual(self.config, before)

    def test_empty_source_invalid_index_or_wrong_snapshot_does_not_mutate(self):
        before = copy.deepcopy(self.config)
        for index in (-1, 16, True, '0'):
            with self.assertRaises(ValueError): capture_panel_item(self.config, self.first, index)
        with self.assertRaises(ValueError):
            self.transfer('copy', source=capture_panel_item(self.config, self.first, 9))
        with self.assertRaises(ValueError):
            transfer_panel_item(self.config, capture_panel_item(self.config, self.first, 0),
                                self.second, 1, 'cut', capture_panel_item(self.config, self.first, 1))
        self.assertEqual(self.config, before)

    def test_atomic_updates_preserve_other_writer_and_failed_save_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'panel-v1.json'
            first = PanelStore(str(path)); second = PanelStore(str(path))
            first.save(self.config)
            source = capture_panel_item(first.load()['config'], self.first, 0)
            target = capture_panel_item(first.load()['config'], self.second, 1)
            other = capture_panel_item(second.load()['config'], self.second, 8)
            second.update(lambda config: replace_panel_item(config, other, full_item('other')))
            before = path.read_bytes()
            mutation = lambda config: transfer_panel_item(config, source, self.second, 1, 'cut', target)
            original_replace = os.replace
            def fail_primary(src, dst):
                if str(dst) == str(path): raise OSError('simulated disk error')
                return original_replace(src, dst)
            with mock.patch('wgestures.panel.os.replace', side_effect=fail_primary):
                with self.assertRaisesRegex(OSError, 'disk error'): first.update(mutation)
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(list(Path(directory).glob('panel-v1.*.tmp')))
            result = first.update(mutation)
            self.assertIsNone(panel_slots(result, self.first)[0])
            self.assertEqual(panel_slots(result, self.second)[8]['id'], 'other')
            self.assertEqual(panel_slots(result, self.second)[1], source['item'])
            self.assertEqual(second.load()['config'], result)

    def test_noop_and_stale_editor_do_not_touch_primary_or_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'panel-v1.json'
            store = PanelStore(str(path)); store.save(self.config); store.save(self.config)
            source = capture_panel_item(self.config, self.first, 0)
            original = (path.read_bytes(), Path(str(path)+'.bak').read_bytes())
            store.update(lambda config: transfer_panel_item(config, source, self.first, 0, 'cut', source))
            self.assertEqual((path.read_bytes(), Path(str(path)+'.bak').read_bytes()), original)
            store.update(lambda config: replace_panel_item(config, source, full_item('changed')))
            changed = path.read_bytes()
            with self.assertRaisesRegex(ValueError, '修改'):
                store.update(lambda config: replace_panel_item(config, source, None))
            self.assertEqual(path.read_bytes(), changed)

    def test_flock_protocol_contends_both_directions_and_releases_after_owner_crash(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PanelStore(os.path.join(directory, 'panel-v1.json'))
            store.save(self.config)
            command = ['flock', '-n', '-E', '75', '--', store.path + '.lock',
                       'sh', '-c', 'printf "locked\\n"; read -r ignored || :']
            holder = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline(), 'locked\n')
                with self.assertRaisesRegex(ValueError, '稍后重试'): store.load()
                with self.assertRaisesRegex(ValueError, '稍后重试'): store.save(self.config)
                with self.assertRaisesRegex(ValueError, '稍后重试'): store.update(lambda config: False)
            finally:
                holder.stdin.close(); holder.wait(timeout=5); holder.stdout.close()
            with store._locked():
                # Same-store recovery/save reentry is allowed, another store is not.
                self.assertEqual(store.load()['config'], self.config)
                with self.assertRaises(ValueError): PanelStore(store.path).load()
                blocked = subprocess.run(command, input='', text=True, capture_output=True, timeout=5)
                self.assertEqual(blocked.returncode, 75)
            script = ('import fcntl,sys; f=open(sys.argv[1],"a+"); fcntl.flock(f,fcntl.LOCK_EX); '
                      'print("locked",flush=True); sys.stdin.read()')
            child = subprocess.Popen([sys.executable, '-c', script, store.path+'.lock'],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline(), 'locked\n')
                with self.assertRaises(ValueError): store.load()
                child.kill(); child.wait(timeout=5)
                self.assertEqual(store.load()['config'], self.config)
                self.assertTrue(os.path.isfile(store.path+'.lock'))
            finally:
                if child.poll() is None: child.kill(); child.wait(timeout=5)
                child.stdin.close(); child.stdout.close()


if __name__ == '__main__': unittest.main()
