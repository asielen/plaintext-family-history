"""Filing says when a record looks like one he holds from the other website.

He has a census entry from FamilySearch and files the same entry from Ancestry:
one record, two sources. `fha process` files it as ever and says so in one
line, with the command that previews joining them (TOOLING §6). Lint W162 finds
the same pair later, by the same rule.
"""
import argparse
import contextlib
import io
import json
import os
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib
import index
import index_code
import lint
import process
import source
from _lib import EXIT_CLEAN, EXIT_ERRORS, read_record
from tests.made_up_archive import files_opened
from tests.test_process_batch import BatchBase

THOMAS = 'p-de957bcda1'
SITES = {'ancestry': 'Ancestry', 'fs': 'FamilySearch'}
CENSUS = {'ancestry': '6742', 'fs': '1417683'}      # the 1880 US census on each


class OtherSite(BatchBase):
    def setUp(self):
        super().setUp()
        self.person(THOMAS, 'Thomas Hartley')

    def capture(self, folder, site, *, name='Thomas Hartley', age=40, date='1880-06-04', coll=None, notes='',
                record=1001, image=None, same=False):
        """A capture of one census entry as `fha capture --ingest` leaves it in the inbox."""
        coll = coll or CENSUS[site]
        if site == 'fs':
            url = f'https://www.familysearch.org/ark:/61903/1:1:HRT{record}'
            rec = {'url': url, 'fsId': f'HRT{record}', 'collectionId': coll, 'name': name}
            data = {'record': rec, 'gedcomx': {'persons': [{'principal': True, 'fields': [
                {'type': 'http://familysearch.org/types/fields/Age', 'values': [{'text': str(age)}]}]}]}}
        else:
            url = f'https://www.ancestry.com/search/collections/{coll}/records/{record}'
            rec = {'dbId': coll, 'recordId': str(record), 'name': name}
            data = {'record': rec, 'fields': [{'label': 'Age', 'value': str(age)}]}
        pictured = ''
        if image:
            rec.update(imageId=image, imageSaved=not same)
            if same:
                rec['same_image_as'] = {'where': 'inbox'}
            else:
                pictured = '  - file: record.jpg\n    role: record\n    is_primary: true\n'
                self.file(f'inbox/{folder}/record.jpg', f'the page {image} {site}'.encode())
        self.file(f'inbox/{folder}/record-data.json', json.dumps(data).encode())
        self.file(f'inbox/{folder}/page-snapshot.html', f'<html>{site} {name} {record}</html>'.encode())
        self.file(f'inbox/{folder}/notes.md', (
            f'---\ntitle: 1880 census, {name}\n{notes}source_type: census\n'
            + (f"source_date: '{date}'\n" if date else '')
            + f'citation: "1880 census, entry of {name}, {SITES[site]} ({url})"\nexternal_links:\n  - url: {url}\n'
            f'files:\n{pictured}  - file: page-snapshot.html\n    role: webpage\n  - file: record-data.json\n'
            '    role: site-data\n---\nMine.\n').encode())
        return f'inbox/{folder}'

    def file_it(self, *argv, code=EXIT_CLEAN):
        rc, out, err = self.run_cli(*argv)
        self.assertEqual(rc, code, out + err)
        return out + err

    def held(self, site='fs', **more):
        """One entry, filed and in the index: its id."""
        before = set(self.records())
        self.file_it(self.capture(f'held-{site}-{more.get("record", 1001)}', site, **more), '--people', THOMAS)
        [record] = set(self.records()) - before
        self.reindex()
        return read_record(record)['meta']['id']

    def reindex(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(self.archive, {})

    def new_id(self, *held):
        [sid] = {read_record(p)['meta']['id'] for p in self.records()} - set(held)
        return sid

    def silent(self, folder):
        self.assertNotIn('looks like', self.file_it(folder, '--dry-run'))
        self.assertNotIn('looks like', self.file_it(folder))

    # ── the line ──

    def test_the_same_entry_from_the_other_site_is_said_both_ways(self):
        for first, second in (('fs', 'ancestry'), ('ancestry', 'fs')):
            with self.subTest(first=first):
                held = self.held(first)
                [record] = self.records()
                before = record.read_bytes()
                out = self.file_it(self.capture('new', second))
                new = self.new_id(held)
                command = process._fha(f'source merge {held} {new} --dry-run')
                self.assertIn(f'\nThis looks like {held}, saved from {SITES[first]}: "1880 census, Thomas Hartley". '
                              'To see what joining them would do, run `', out)
                self.assertEqual(out.count('looks like'), 1)
                self.assertIn(command.removeprefix('fha '), out)
                self.assertEqual(record.read_bytes(), before)
                self.assertEqual(len(self.records()), 2)
                for path in self.records():
                    path.unlink()

    def test_the_command_it_gives_previews_the_merge(self):
        held = self.held()
        self.file_it(self.capture('new', 'ancestry'))
        out = io.StringIO()
        before = self.tree()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = source._standalone_main(['merge', held, self.new_id(held), '--dry-run', '--root', str(self.archive)])
        self.assertEqual(int(rc), EXIT_CLEAN, out.getvalue())
        self.assertRegex(out.getvalue(), rf'Would merge .*into .*{held}')
        self.assertEqual(self.tree(), before)

    def test_the_preview_says_so_and_writes_nothing(self):
        held = self.held()
        folder = self.capture('new', 'ancestry')
        before = self.tree()
        out = self.file_it(folder, '--dry-run')
        self.assertEqual(self.tree(), before)
        self.assertIn(f'[dry-run] This looks like {held}, saved from FamilySearch: "1880 census, Thomas Hartley". '
                      'Once it is filed, `', out)
        self.assertIn(f'source merge {held} <the id of this one> --dry-run', out)

    def test_nothing_else_it_prints_changes(self):
        self.held()
        folder = self.capture('new', 'ancestry')
        with mock.patch.object(process, '_mint_one_source_id', lambda *a, **k: 's-0a1b2c3d4e'):
            for options in (['--dry-run'], []):
                with mock.patch.object(process, '_held_from_other_site', lambda *a, **k: None):
                    without = self.file_it(folder, *options)
                if not options:
                    (self.archive / 'sources/census').joinpath(
                        '1880-census-thomas-hartley_s-0a1b2c3d4e.md').unlink()
                    for path in (self.archive / 'documents').rglob('*_s-0a1b2c3d4e*'):
                        if path.is_file():
                            path.unlink()
                    self.capture('new', 'ancestry')
                lines = self.file_it(folder, *options).splitlines(keepends=True)
                self.assertEqual(''.join(line for line in lines if 'looks like' not in line), without)

    def test_the_structured_result_has_it(self):
        held = self.held()
        folder = self.capture('new', 'ancestry')
        parser = argparse.ArgumentParser()
        process._add_arguments(parser)
        for options in (['--dry-run'], []):
            with contextlib.redirect_stdout(io.StringIO()):
                data = process.run_process(parser.parse_args([folder, *options, '--root', str(self.archive)])).data
            [like] = data['looks_like']
            self.assertEqual((like['held'], like['site'], like['title']),
                             (held, 'FamilySearch', '1880 census, Thomas Hartley'))
            self.assertEqual(like['source_id'], None if options else self.new_id(held))
            self.assertIn(f'source merge {held} ', like['command'])

    def test_several_that_match_are_named_and_none_is_picked(self):
        first = self.held(date='1880')
        second = self.held(record=1002)
        for options in (['--dry-run'], []):
            out = self.file_it(self.capture('new', 'ancestry'), *options)
            [line] = [x for x in out.splitlines() if 'looks like' in x]
            # The one of the same day is first, whichever id is lower.
            self.assertTrue(line.endswith(
                f'This looks like one of 2 records saved from FamilySearch: {second}, "1880 census, Thomas Hartley"; '
                f'{first}, "1880 census, Thomas Hartley". Open them to see which one it is, if any.'), line)
            self.assertNotIn('source merge', out)

    def test_no_more_than_three_are_named(self):
        ids = {self.held(record=1001 + n) for n in range(4)}
        out = self.file_it(self.capture('new', 'ancestry'))
        [line] = [x for x in out.splitlines() if 'looks like' in x]
        self.assertIn('one of 4 records', line)
        self.assertIn('; and 1 more. Open', line)
        self.assertEqual(sum(sid in line for sid in ids), 3)

    def test_the_title_most_like_it_is_first(self):
        self.held(record=1001)
        near = self.held(record=1002)
        [path] = [p for p in self.records() if near in p.name]
        for p in self.records():
            if p != path:
                p.write_text(p.read_text(encoding='utf-8').replace('title: 1880 census, Thomas Hartley',
                                                                   'title: The farm sheet'), encoding='utf-8')
        self.reindex()
        self.assertIn(f'saved from FamilySearch: {near}, ', self.file_it(self.capture('new', 'ancestry')))

    def test_one_held_and_one_in_the_batch_are_both_named(self):
        held = self.held()
        self.capture('a', 'fs', record=1002)
        self.capture('b', 'ancestry')
        shown = self.file_it('inbox/*', '--dry-run')
        [line] = [x for x in shown.splitlines() if 'looks like' in x]
        self.assertIn('one of 2 records', line)
        self.assertIn(held, line)
        self.assertIn('inbox/a, "', line)

    def test_attach_to_is_not_a_way_to_join_them(self):
        held = self.held()
        self.file_it(self.capture('new', 'ancestry', notes=f'attach_to: {held}\n'), code=EXIT_ERRORS)

    # ── when it says nothing ──

    def test_another_record_draws_no_line(self):
        self.held()
        for number, (why, more) in enumerate({
                'another age': {'age': 12}, 'another day': {'date': '1880-06-05'},
                'another collection': {'coll': '7163', 'date': '1880-06-04'},
                'a collection not in the map': {'coll': '999999'},
                'another name': {'name': 'Ethel Hartley'},
                'he said it is its own': {'notes': 'attach_to: none\n'},
                'a more private one': {'notes': 'restricted: true\n'}}.items()):
            with self.subTest(why):
                self.silent(self.capture(f'new{number}', 'ancestry', record=2000 + number, **more))

    def test_the_same_site_draws_no_line(self):
        self.held('ancestry')
        self.silent(self.capture('new', 'ancestry', record=1002))

    def test_a_folder_with_no_site_data_draws_no_line(self):
        self.held()
        self.file('inbox/new/notes.md', b'---\ntitle: 1880 census, Thomas Hartley\nsource_type: census\n---\nMine.\n')
        self.file('inbox/new/page.txt', b'Thomas Hartley, 40')
        self.silent('inbox/new')

    def test_a_restricted_source_he_holds_is_not_named(self):
        held = self.held(notes='restricted: by-request\n')
        self.assertNotIn(held, self.file_it(self.capture('new', 'ancestry')))
        # Marked since the index was made: the record itself is asked.
        other = self.held('fs', record=1005)
        [record] = [p for p in self.records() if other in p.name]
        record.write_text(record.read_text(encoding='utf-8').replace(
            'source_type: census\n', 'source_type: census\nrestricted: true\n', 1), encoding='utf-8')
        self.silent(self.capture('new2', 'ancestry', record=1006))

    def test_without_an_index_it_files_and_says_nothing(self):
        self.held()
        for left in (self.archive / '.cache').glob('index.sqlite*'):
            left.unlink()
        self.silent(self.capture('new', 'ancestry'))

    def test_a_source_deleted_since_the_index_was_made_is_not_named(self):
        self.held()
        self.records()[0].unlink()
        self.silent(self.capture('new', 'ancestry'))

    # ── it never stops a filing ──

    def files_all_the_same(self, folder):
        """Previewed and filed with no error: what both printed."""
        count = len(self.records())
        out = self.file_it(folder, '--dry-run'), self.file_it(folder)
        self.assertEqual(len(self.records()), count + 1)
        return out

    def test_a_held_record_that_cannot_be_read_is_named_and_passed_over(self):
        def windows(path):
            path.write_bytes(path.read_text(encoding='utf-8').replace('Mine.', 'Zoë wrote it.').encode('cp1252'))

        def damaged(path):
            path.write_text('---\nid: [\n---\n', encoding='utf-8')

        for n, spoil in enumerate((windows, damaged)):
            with self.subTest(spoil.__name__):
                self.held(record=1001 + n)
                [record] = self.records()
                spoil(record)
                for out in self.files_all_the_same(self.capture(f'new{n}', 'ancestry')):
                    self.assertEqual(out.count(f'Could not read {record.relative_to(self.archive).as_posix()}, so'), 1)
                    self.assertNotIn('looks like', out)
                for path in self.records():
                    path.unlink()

    def test_a_batch_says_which_record_it_could_not_read(self):
        self.held()
        [record] = self.records()
        record.write_bytes(record.read_bytes().replace(b'Mine.', b'Zo\xeb'))
        self.capture('a', 'ancestry')
        self.capture('b', 'ancestry', name='Ethel Hartley', record=1002)
        preview, _, result = self.file_it('inbox/*').partition('1 of 2')
        self.assertEqual((preview.count('Could not read'), result.count('Could not read')), (1, 1))

    def test_a_locked_record_does_not_stop_it(self):
        self.held()
        [record] = self.records()
        real = Path.read_text

        def locked(path, *args, **kwargs):
            if path == record:
                raise PermissionError(13, 'in use', str(path))
            return real(path, *args, **kwargs)
        with mock.patch.object(Path, 'read_text', locked):
            for out in self.files_all_the_same(self.capture('new', 'ancestry')):
                self.assertIn('Could not read sources/census/', out)

    def test_site_data_that_is_damaged_locked_or_gone_does_not_stop_it(self):
        self.held()
        [data] = (self.archive / 'documents').rglob('*site-data*.json')
        good = data.read_bytes()
        for n, spoiled in enumerate((b'{"record": ', b'[1]', b'{"record": 7}', b'\xff\xfe\x00', b'[' * 200000, None)):
            with self.subTest(spoiled and spoiled[:12]):
                data.write_bytes(spoiled) if spoiled is not None else data.unlink()
                for out in self.files_all_the_same(self.capture(f'new{n}', 'ancestry', record=2000 + n)):
                    self.assertNotIn('looks like', out)
        data.write_bytes(good)
        real = Path.read_bytes

        def locked(path):
            if path == data:
                raise PermissionError(13, 'in use', str(path))
            return real(path)
        with mock.patch.object(Path, 'read_bytes', locked):
            self.files_all_the_same(self.capture('locked', 'ancestry', record=2100))

    def test_no_failure_in_the_lookup_stops_it(self):
        self.held()
        for n, name in enumerate(('held_from_other_site', 'source_site_record')):
            for error in (RuntimeError('odd'), KeyError('odd'), RecursionError()):
                with self.subTest(name, error=error), mock.patch.object(process, name, side_effect=error):
                    self.files_all_the_same(self.capture(f'new{n}{type(error).__name__}', 'ancestry'))

    # ── several at once ──

    def test_an_entry_that_joins_the_sheet_is_not_a_second_match(self):
        self.capture('a', 'fs', image='sheet_1')
        self.capture('b', 'fs', name='Ethel Hartley', record=1002, image='sheet_1', same=True)
        self.capture('c', 'ancestry', image='sheet_9', same=True, record=1003)
        preview, _, result = self.file_it('inbox/*').partition('1 of 3')
        self.assertIn('This looks like inbox/a, saved from FamilySearch', preview)
        self.assertIn('source merge ', preview)
        self.assertRegex(result, r'looks like s-\w{10}, saved from FamilySearch.*source merge ')
        self.assertNotIn('looks like one of', preview + result)

    def test_a_batch_says_it_for_the_item_it_is_true_of(self):
        held = self.held()
        self.capture('a', 'ancestry')
        self.capture('b', 'ancestry', name='Ethel Hartley', record=1002)
        preview, _, result = self.file_it('inbox/*').partition('1 of 2')
        self.assertEqual((preview.count('looks like'), result.count('looks like')), (1, 1))
        self.assertIn(f'       This looks like {held}, saved from FamilySearch', preview.split('  2. ')[0])
        [new] = re.findall(rf'source merge {held} (s-\w{{10}}) --dry-run', result)
        self.assertIn(new, result.split('2 of 2')[0])

    def test_both_copies_in_one_batch(self):
        self.capture('a', 'fs')
        self.capture('b', 'ancestry')
        shown = self.file_it('inbox/*', '--dry-run')
        self.assertIn('This looks like inbox/a, saved from FamilySearch: "1880 census, Thomas Hartley". Once both', shown)
        self.assertNotRegex(shown, r'looks like s-')
        result = self.file_it('inbox/*').partition('1 of 2')[2]
        [(held, new)] = re.findall(r'source merge (s-\w{10}) (s-\w{10}) --dry-run', result)
        ids = {read_record(p)['meta']['id'] for p in self.records()}
        self.assertEqual({held, new}, ids)
        self.assertIn(f'looks like {held}, saved from FamilySearch', result)

    def test_a_copy_of_an_entry_that_joined_a_sheet_in_the_same_batch(self):
        self.capture('a', 'ancestry', image='sheet_1')
        self.capture('b', 'ancestry', name='Ethel Hartley', record=1002, image='sheet_1', same=True)
        self.capture('c', 'fs', name='Ethel Hartley', record=1003, image='sheet_9', same=True)
        out = self.file_it('inbox/*')
        self.assertIn('This looks like inbox/a, ', out)
        self.assertRegex(out.partition('1 of 3')[2], r'looks like s-\w{10}, saved from Ancestry')

    # ── cost, and lint ──

    def test_what_it_opens_in_a_busy_census_year(self):
        held = self.held()
        for n in range(6):
            self.held('fs', name=f'Caleb Hartley {n}', record=3000 + n)
        self.held('fs', name='Rose Hartley', record=3100, date='1900-06-04', coll='1325221')
        folder = self.capture('new', 'ancestry')
        kept = {}
        for again in (False, True):
            with files_opened(self.archive) as opened:
                record = _lib.source_site_record(*self.as_filed(folder))
                [found] = _lib.held_from_other_site(self.archive, {}, record, kept)
            self.assertEqual(found[0], held)
            archive_files = {p for p in opened if p.startswith(('sources/', 'documents/'))}
            # Every site data of that year once in a batch, one record, and nothing of another year.
            self.assertEqual({p for p in archive_files if p.startswith('sources/')},
                             {p for p in archive_files if p.startswith('sources/') and held in p})
            self.assertEqual(len(archive_files), 2 if again else 1 + 7)

    def as_filed(self, folder):
        meta = read_record(self.archive / folder / 'notes.md')['meta']
        read = _lib.site_data_reader(self.archive, {}, files_at={
            'record-data.json': self.archive / folder / 'record-data.json'})
        return meta, read

    def test_the_index_has_no_part_in_it(self):
        # Code that counts for the index (tools/index_code.py) rebuilds every archive's
        # index when it changes, which one line at filing is not worth.
        counted = index_code.IndexCode(ROOT / 'tools').names
        self.assertEqual({'held_from_other_site', 'source_site_record', 'one_record_two_sites', 'site_data_reader',
                          'source_record_subjects', 'SiteRecord', 'RECORD_SITE_NAMES'} & counted, set())
        with contextlib.closing(sqlite3.connect(':memory:')) as conn:
            conn.executescript(index._SCHEMA)
            columns = {row[1] for row in conn.execute('PRAGMA table_info(sources)')}
        self.assertFalse({c for c in columns if 'site' in c or 'subject' in c or 'collection' in c})

    def test_lint_still_finds_the_pair_once_filed(self):
        held = self.held()
        self.file_it(self.capture('new', 'ancestry'), '--people', THOMAS)
        found = [f for f in lint._run_lint_core(self.archive, {})[0] if f.code == 'W162']
        self.assertEqual(len(found), 1)
        self.assertIn(held, found[0].message)


if __name__ == '__main__':
    unittest.main()
