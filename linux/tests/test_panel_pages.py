"""Multi-page storage migration and stable page addressing regressions."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from wgestures.config import UnsupportedConfigVersion
from wgestures.panel import (PanelStore, create_default_panel, normalize_panel,
    panel_page, panel_slots, select_panel_page, add_panel_page, remove_panel_page)


class PanelPagesTests(unittest.TestCase):
    def test_legacy_load_is_read_only_and_first_save_keeps_original_backup(self):
        legacy = {'schemaVersion': 1, 'slots': [None] * 16}
        legacy['slots'][15] = {'id': 'last', 'label': '保留位置', 'type': 'url',
                               'target': 'https://example.com', 'description': '说明'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'panel-v1.json'
            original = json.dumps(legacy, ensure_ascii=False).encode()
            path.write_bytes(original)
            store = PanelStore(str(path))
            config = store.load()['config']
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(config['schemaVersion'], 2)
            self.assertEqual(panel_slots(config), legacy['slots'])
            second = add_panel_page(config)
            second['slots'][0] = {'id': 'two', 'label': '第二页', 'type': 'url', 'target': 'https://example.org'}
            store.save(config)
            self.assertEqual(Path(str(path)+'.bak').read_bytes(), original)
            loaded = PanelStore(str(path)).load()['config']
            self.assertEqual(len(loaded['pages']), 2)
            self.assertEqual(loaded['activePageId'], second['id'])
            self.assertEqual(panel_slots(loaded)[0]['label'], '第二页')
            self.assertNotIn('slots', json.loads(path.read_text()))
            select_panel_page(loaded, 'page-1')
            self.assertEqual(panel_slots(loaded), legacy['slots'])

    def test_page_selection_deletion_and_explicit_stale_ids(self):
        config = create_default_panel()
        first = panel_page(config)['id']
        second = add_panel_page(config)['id']
        third = add_panel_page(config)['id']
        self.assertEqual(config['activePageId'], third)
        remove_panel_page(config, third)
        self.assertEqual(config['activePageId'], second)
        with self.assertRaisesRegex(ValueError, '不存在'):
            panel_slots(config, third)
        replacement = add_panel_page(config)['id']
        self.assertNotEqual(replacement, third)
        with self.assertRaisesRegex(ValueError, '不存在'):
            panel_slots(config, third)
        remove_panel_page(config, replacement)
        # Deleting a non-current page must not switch the current page.
        remove_panel_page(config, first)
        self.assertEqual(config['activePageId'], second)
        with self.assertRaisesRegex(ValueError, '至少保留'):
            remove_panel_page(config, second)
        self.assertEqual(len(config['pages']), 1)
        with self.assertRaisesRegex(ValueError, '不存在'):
            select_panel_page(config, 'missing')

    def test_duplicate_ids_are_stable_and_do_not_steal_later_ids(self):
        slots = [{'id': 'duplicate', 'type': 'url', 'target': 'https://example.com'},
                 {'id': 'duplicate', 'type': 'url', 'target': 'https://example.org'},
                 {'id': 'slot-2', 'type': 'url', 'target': 'https://example.net'}]
        raw = {'schemaVersion': 2, 'activePageId': 'missing', 'pages': [
            {'id': 'duplicate', 'slots': slots},
            {'id': 'duplicate', 'slots': [None]*16},
            {'id': 'page-2', 'slots': [None]*16}]}
        original = copy.deepcopy(raw)
        normalized = normalize_panel(raw)['config']
        self.assertEqual(raw, original)
        self.assertEqual([p['id'] for p in normalized['pages']], ['duplicate','page-2-2','page-2'])
        self.assertEqual([s['id'] for s in panel_slots(normalized)[:3]], ['duplicate','slot-2-2','slot-2'])
        self.assertEqual(normalized, normalize_panel(normalized)['config'])
        self.assertEqual(normalized['activePageId'], 'duplicate')

    def test_bad_pages_are_not_silently_discarded(self):
        for pages in ([], None, {}, [None], [{'slots': 'bad'}]):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                normalize_panel({'schemaVersion': 2, 'pages': pages})
        with self.assertRaises(UnsupportedConfigVersion):
            normalize_panel({'schemaVersion': 3, 'pages': []})

    def test_corrupt_primary_recovers_all_pages_and_selected_page(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'panel-v1.json'
            store = PanelStore(str(path))
            config = create_default_panel()
            add_panel_page(config)
            panel_slots(config)[7] = {'id':'kept','label':'Keep','type':'url','target':'https://example.com'}
            saved = store.save(config)
            store.save(saved)
            path.write_text('{broken')
            recovered = store.load()
            self.assertEqual(recovered['source'], 'backup')
            self.assertEqual(recovered['config'], saved)
            self.assertEqual(next(Path(directory).glob('*.invalid-*')).read_text(), '{broken')

if __name__ == '__main__': unittest.main()
