"""One census page is one source, however many of its people he captures.

He has the sheet under the head of the household and captures the daughter's
own entry on it. The capture add-on does not download the page twice and says
so (`same_image_as` in the site data); `fha process` adds her entry to the
source he has (TOOLING §6, TOOLING_INGESTION §1.4).
"""
import argparse
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import lint
import process
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, read_record
from tests.test_process_batch import BatchBase

THOMAS, ETHEL = 'p-de957bcda1', 'p-c4b26bb4bc'
PAGE = '4000123_00045'
IN_ARCHIVE = {'where': 'archive'}


def address(record):
    return f'https://www.ancestry.com/discoveryui-content/view/{record}:6742'


class SamePage(BatchBase):
    def setUp(self):
        super().setUp()
        self.person(THOMAS, 'Thomas Hartley')
        self.file(f'people/hartley__ethel_{ETHEL}.md', f'---\nid: {ETHEL}\nname: Ethel Hartley\n---\n'.encode())

    def entry(self, folder, name, record, *, page=PAGE, saved=False, same=None, notes='', kind='census'):
        """A capture of one person's entry, as `fha capture --ingest` leaves it in the inbox."""
        rec = {'dbId': '6742', 'recordId': str(record), 'name': name, 'imageId': page, 'imageSaved': saved}
        if same:
            rec['same_image_as'] = same
        files = '  - file: page-snapshot.html\n    role: webpage\n  - file: record-data.json\n    role: site-data\n'
        if saved:
            files = '  - file: record.jpg\n    role: record\n    is_primary: true\n' + files
            self.file(f'inbox/{folder}/record.jpg', f'the page {page}'.encode())
        self.file(f'inbox/{folder}/page-snapshot.html', f'<html>{name}</html>'.encode())
        self.file(f'inbox/{folder}/record-data.json', json.dumps(
            {'record': rec, 'fields': [{'label': 'Birthplace', 'value': f'{name} was born in Kansas'}]}).encode())
        self.file(f'inbox/{folder}/notes.md', (
            f'---\ntitle: 1880 census, {name}\n{notes}source_type: {kind}\n'
            f'citation: "1880 census, entry of {name}, Ancestry.com ({address(record)})"\n'
            f'repository: Ancestry.com\nexternal_links:\n  - url: {address(record)}\n    accessed: 2026-05-02\n'
            f'files:\n{files}---\nWhat I saw of {name}.\n').encode())
        return f'inbox/{folder}'

    def head(self, folder='thomas', record=1001, **more):
        return self.entry(folder, 'Thomas Hartley', record, saved=True, **more)

    def daughter(self, folder='ethel', name='Ethel Hartley', record=1002, same=IN_ARCHIVE, **more):
        return self.entry(folder, name, record, same=same, **more)

    def file_it(self, *argv, code=EXIT_CLEAN):
        rc, out, err = self.run_cli(*argv)
        self.assertEqual(rc, code, out + err)
        return out + err

    def held(self):
        """The head's sheet, filed: (its record, its id)."""
        self.file_it(self.head(), '--people', THOMAS)
        [record] = self.records()
        return record, read_record(record)['meta']['id']

    def paths(self, record, ending):
        return [f['file'] for f in read_record(record)['meta']['files'] if f['file'].endswith(ending)]

    # ── one source, both entries ──

    def test_the_daughters_entry_goes_into_the_source_he_has(self):
        record, sid = self.held()
        before = read_record(record)['meta']
        out = self.file_it(self.daughter(), '--people', ETHEL)
        self.assertEqual(self.records(), [record])
        self.assertIn('Added the entry "1880 census, Ethel Hartley" (2 files) to '
                      f'{sid}, "1880 census, Thomas Hartley"', out)
        after = read_record(record)
        meta = after['meta']
        self.assertEqual([link['url'] for link in meta['external_links']], [address(1001), address(1002)])
        self.assertEqual([THOMAS in str(p) or ETHEL in str(p) for p in meta['people']], [True, True])
        self.assertIn(ETHEL, str(meta['people'][1]))
        self.assertEqual(meta['files'][:3], before['files'])
        self.assertEqual({k: v for k, v in meta.items() if k not in ('files', 'external_links', 'people')},
                         {k: v for k, v in before.items() if k not in ('files', 'external_links', 'people')})
        data = [json.loads((self.archive / f).read_text(encoding='utf-8')) for f in self.paths(record, '.json')]
        self.assertEqual([d['record']['name'] for d in data], ['Thomas Hartley', 'Ethel Hartley'])
        self.assertEqual(len(self.paths(record, '.jpg')), 1)
        self.assertEqual(len(list(self.archive.glob('documents/**/*.jpg'))), 1)
        self.assertEqual(len([f for f in meta['files'] if f.get('is_primary')]), 1)
        self.assertIn('1880 census, entry of Ethel Hartley, Ancestry.com', after['body'])
        self.assertIn('What I saw of Ethel Hartley.', after['body'])
        self.assertFalse((self.archive / 'inbox/ethel').exists())

    def test_what_he_wrote_in_the_record_stays_byte_for_byte(self):
        record, _sid = self.held()
        for newline in ('\n', '\r\n'):
            text = record.read_bytes().decode().replace('\r\n', '\n')
            text = text.replace('people:\n', '# checked against the film\npeople:   # the household\n', 1)
            text = text.rstrip('\n') + '\n\nMy own note,  two spaces and all.\n'
            record.write_bytes(text.replace('\n', newline).encode())
            before = record.read_bytes().decode().split(newline)
            name = 'crlf' if newline == '\r\n' else 'lf'
            self.file_it(self.daughter(name, record=1002 + len(newline)), '--people', ETHEL)
            after = iter(record.read_bytes().decode().split(newline))
            self.assertEqual([line for line in before if line not in after], [], 'every line, in its order')

    def test_someone_in_the_people_list_already_is_not_listed_twice(self):
        record, _sid = self.held()
        self.file_it(self.daughter(), '--people', f'{THOMAS},{ETHEL}')
        self.assertEqual(len(read_record(record)['meta']['people']), 2)

    def test_a_person_id_in_its_notes_is_listed_and_a_bare_name_is_not_guessed(self):
        record, _sid = self.held()
        self.file_it(self.daughter(notes=f'people: ["[[{ETHEL}|Ethel Hartley]]", "Frances Hartley"]\n'))
        meta = read_record(record)
        self.assertEqual(len(meta['meta']['people']), 2)
        self.assertIn('Frances Hartley', meta['body'])

    def test_the_preview_says_so_and_changes_nothing(self):
        _record, sid = self.held()
        folder = self.daughter()
        before = self.tree()
        out = self.file_it(folder, '--dry-run')
        self.assertEqual(self.tree(), before)
        self.assertIn(f'to {sid}, "1880 census, Thomas Hartley", which you already have', out)
        self.assertIn('no second source is made', out)
        self.assertIn('attach_to: none', out)

    def test_a_familysearch_entry_joins_by_its_image_too(self):
        def as_familysearch(folder, fs_id):
            path = self.archive / folder / 'record-data.json'
            data = json.loads(path.read_text(encoding='utf-8'))
            for key in ('dbId', 'recordId'):
                del data['record'][key]
            path.write_text(json.dumps({'record': {**data['record'], 'fsId': fs_id}}), encoding='utf-8')
            return folder
        self.file_it(as_familysearch(self.head(), 'HRT1-CEN1'))
        self.file_it(as_familysearch(self.daughter(page=PAGE.lower()), 'HRT1-CEN2'))
        self.assertEqual(len(self.records()), 1)

    def test_seen_it_knows_the_second_entry_afterwards(self):
        spec = importlib.util.spec_from_file_location('seenit_host', ROOT / 'seen-it/host/seenit_host.py')
        host = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, {'SEENIT_CONFIG_DIR': str(self.archive.parent / 'settings'),
                                          'LOCALAPPDATA': str(self.archive.parent / 'local')}):
            spec.loader.exec_module(host)
            _record, sid = self.held()
            self.file_it(self.daughter())
            items, _ = host.scan_known(host.scan_folders({'archive': str(self.archive)}))
        for key in ('rec:6742:1001', 'rec:6742:1002', f'img:6742:{PAGE}'):
            self.assertEqual((items[key]['state'], items[key]['sid'].lower()), ('filed', sid), key)

    # ── his no, and when there is no one source to be sure of ──

    def test_attach_to_none_files_it_as_a_source_of_its_own(self):
        self.held()
        self.file_it(self.daughter(notes='attach_to: none\n'))
        self.assertEqual(len(self.records()), 2)
        self.assertFalse(any('attach_to' in p.read_text(encoding='utf-8') for p in self.records()))

    def test_no_source_with_the_page_files_a_new_one_and_says_why(self):
        self.file_it(self.head(page='another_page'))
        out = self.file_it(self.daughter())
        self.assertEqual(len(self.records()), 2)
        self.assertIn('no source here has it now', out)

    def test_two_sources_with_the_page_file_a_new_one_unless_he_names_one(self):
        self.file_it(self.head())
        self.file_it(self.head('thomas-again', record=1009))
        ids = [read_record(p)['meta']['id'] for p in self.records()]
        out = self.file_it(self.daughter())
        self.assertEqual(len(self.records()), 3)
        for sid in ids:
            self.assertIn(sid, out)
        self.file_it(self.daughter('frances', 'Frances Hartley', 1003, notes=f'attach_to: {ids[0]}\n'))
        self.assertEqual(len(self.records()), 3)

    def test_naming_a_source_without_the_page_is_still_refused(self):
        self.file_it(self.head(page='another_page'))
        [record] = self.records()
        folder = self.daughter(notes=f'attach_to: {read_record(record)["meta"]["id"]}\n')
        self.file_it(folder, code=EXIT_ERRORS)
        self.assertEqual(self.records(), [record])

    def test_a_restricted_entry_keeps_its_mark_in_a_source_of_its_own(self):
        self.held()
        out = self.file_it(self.daughter(notes='restricted: true\n'))
        self.assertEqual(len(self.records()), 2)
        self.assertIn('keeps that mark', out)

    def test_a_type_or_date_for_a_new_source_is_refused(self):
        self.held()
        out = self.file_it(self.daughter(), '--date', '1880', code=EXIT_ERRORS)
        self.assertIn('attach_to: none', out)
        self.assertEqual(len(self.records()), 1)

    def test_a_gravestone_photo_two_memorials_share_keeps_two_sources(self):
        # A husband's and a wife's memorials are two records, though one photo shows both names.
        self.held()
        folder = self.daughter()
        self.file(f'{folder}/record-data.json', json.dumps(
            {'record': {'memorialId': 5505}, 'photos': [{'photoId': 9, 'same_image_as': IN_ARCHIVE}]}).encode())
        self.file_it(folder)
        self.assertEqual(len(self.records()), 2)

    def test_a_failed_write_puts_everything_back(self):
        self.held()
        folder = self.daughter()
        before = {p: (self.archive / p).read_bytes() for p in self.tree()}

        def refuse(path, text):
            raise OSError('simulated: the disk is full')
        with mock.patch.object(process, 'write_text_exact_atomic', refuse):
            self.file_it(folder, code=EXIT_FAILURE)
        self.assertEqual({p: (self.archive / p).read_bytes() for p in self.tree()}, before)

    # ── both in the inbox ──

    def test_both_in_one_sweep_end_as_one_source(self):
        # The daughters' folders come first by name, and the page still goes in first.
        self.daughter('a-ethel', same={'record': 'rec:6742:1001', 'url': address(1001), 'name': 'Thomas Hartley'})
        self.daughter('b-frances', 'Frances Hartley', 1003, same={'where': 'inbox'})
        self.head('c-thomas')
        out = self.file_it('inbox/*')
        [record] = self.records()
        self.assertEqual(len(self.paths(record, '.json')), 3)
        self.assertEqual(len(self.paths(record, '.jpg')), 1)
        self.assertEqual(len(read_record(record)['meta']['external_links']), 3)
        preview = out.split('1 of 3')[0]
        self.assertEqual(preview.count('it is another entry on the page that source has'), 2)
        self.assertEqual(preview.count('attach_to: none'), 2)
        for f in read_record(record)['meta']['files']:
            self.assertIn(f'goes to {f["file"]}\n', preview)

    def test_the_command_a_preview_ends_with_files_the_same_sweep(self):
        self.daughter('a-ethel', same={'where': 'inbox'})
        self.head('c-thomas')
        out = self.file_it('inbox/*', '--dry-run')
        expect = out.split('--expect ')[1].split()[0]
        self.file_it('inbox/*', '--yes', '--expect', expect)
        self.assertEqual(len(self.records()), 1)

    def test_an_entry_waits_for_its_page_while_that_is_in_the_inbox(self):
        folder, page = self.daughter(same={'where': 'inbox'}), self.head()
        out = self.file_it(folder, code=EXIT_ERRORS)
        self.assertIn('process inbox/thomas', out)
        self.assertEqual(self.records(), [])
        self.file_it(page)
        self.file_it(folder)
        self.assertEqual(len(self.records()), 1)

    def test_a_sweep_that_brings_the_page_a_second_time_files_what_it_showed(self):
        self.held()
        self.daughter('ethel')
        self.head('thomas-again', record=1009)
        out = self.file_it('inbox/*')
        self.assertEqual(len(self.records()), 3)
        self.assertIn('more than one source', out)

    def test_a_page_that_could_not_be_filed_leaves_its_entries_waiting(self):
        self.daughter('a-ethel', same={'where': 'inbox'})
        self.head('c-thomas')
        real = process._write_new_record
        with mock.patch.object(process, '_write_new_record', side_effect=OSError('the disk is full')):
            self.run_cli('inbox/*')
        self.assertIs(process._write_new_record, real)
        self.assertEqual(self.records(), [])
        self.assertTrue((self.archive / 'inbox/a-ethel/record-data.json').is_file())
        self.assertTrue((self.archive / 'inbox/c-thomas/record.jpg').is_file())

    # ── lint ──

    def test_lint_has_nothing_to_say_about_the_source_and_still_finds_a_real_double(self):
        record, _sid = self.held()
        self.file_it(self.daughter(), '--people', ETHEL)

        def codes():
            return sorted(f.code for f in lint._run_lint_core(self.archive, {})[0]
                          if record.stem in str(f.path) or f.code == 'W162')
        self.assertEqual([c for c in codes() if c in ('W162', 'W183', 'W184', 'W131', 'W111')], [])
        # Her entry saved from FamilySearch as well: that is one record from two sites.
        text = record.read_text(encoding='utf-8')
        record.write_text(text.replace('source_type: census\n', "source_type: census\nsource_date: '1880'\n", 1),
                          encoding='utf-8')
        other = 's-1b2c3d4e5f'
        self.file(f'documents/census/record-data_{other}.json', json.dumps({'record': {
            'url': 'https://www.familysearch.org/ark:/61903/1:1:ABCD-123', 'fsId': 'ABCD-123',
            'collectionId': '1417683', 'name': 'Ethel Hartley'}}).encode())
        self.file(f'sources/census/ethel_{other}.md', (
            f"---\nid: {other}\naliases: [{other}]\ntitle: Ethel\nsource_type: census\nsource_date: '1880'\n"
            f'people:\n  - "[[{ETHEL}|Ethel Hartley]]"\nfiles:\n'
            f'  - file: documents/census/record-data_{other}.json\n    role: site-data\n---\n\n'
            '## Claims\n```yaml\n```\n\n## Notes\n').encode())
        self.assertEqual(codes().count('W162'), 1)


if __name__ == '__main__':
    unittest.main()
