"""One census page is one source, however many of its people he captures.

He has the sheet under the head of the household and captures the daughter's
own entry on it. The capture add-on does not download the page twice and says
so (`same_image_as` in the site data); `fha process` adds her entry to the
source he has (TOOLING §6, TOOLING_INGESTION §1.4).
"""
import argparse
import importlib.util
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import index
import lint
import packet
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

    def test_the_line_goes_where_the_output_says_and_anywhere_else_is_refused(self):
        self.held()
        folder = self.daughter()
        out = self.file_it(folder, '--dry-run')
        self.assertIn('`attach_to: none` just below the first `---` line of inbox/ethel/notes.md', out)
        self.assertIn('just below the first `---` line of inbox/ethel/notes.md', self.file_it('inbox/*', '--dry-run'))
        notes = self.archive / folder / 'notes.md'
        text = notes.read_text(encoding='utf-8')
        for wrong in ('attach_to: none\n' + text, '\nattach_to: none\n\n' + text, 'attach_to: none\nMy own words.\n'):
            notes.write_text(wrong, encoding='utf-8')
            before = self.tree()
            self.assertIn('Move it to just below the first `---` line', self.file_it(folder, code=EXIT_ERRORS))
            self.assertEqual((self.tree(), notes.read_text(encoding='utf-8')), (before, wrong))
        notes.write_text(text.replace('---\n', '---\nattach_to: none\n', 1), encoding='utf-8')
        self.file_it(folder)
        titles = [read_record(p)['meta']['title'] for p in self.records()]
        self.assertEqual(sorted(titles), ['1880 census, Ethel Hartley', '1880 census, Thomas Hartley'])

    def test_no_source_with_the_page_files_a_new_one_and_says_why(self):
        self.file_it(self.head(page='another_page'))
        out = self.file_it(self.daughter())
        self.assertEqual(len(self.records()), 2)
        self.assertIn('no source here says that it has it', out)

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
        self.assertIn('would no longer be kept as private', out)

    # ── any page that is no census sheet ──

    def two_on_a_page(self, kind, first, second):
        """Two records of `kind` on one page, the second filed after the first: (the first, its bytes, what was said)."""
        self.file_it(self.entry('first', first, 1001, saved=True, kind=kind))
        [record] = self.records()
        before = record.read_bytes()
        return record, before, self.file_it(self.entry('second', second, 1002, same=IN_ARCHIVE, kind=kind))

    def test_two_baptisms_on_one_register_page_stay_two_sources(self):
        record, before, out = self.two_on_a_page('vital-record', 'Thomas Hartley', 'Ethel Hartley')
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual(len(self.records()), 2)
        sid = read_record(record)['meta']['id']
        [other] = [read_record(p)['meta'] for p in self.records() if p != record]
        self.assertIn('Ethel Hartley', other['citation'])
        self.assertIn(f'Its page image is in {sid} too. Only entries on one census sheet are put together', out)
        self.assertIn(f'source merge {sid} {other["id"]}', out)

    def test_two_obituaries_on_one_newspaper_page_stay_two_sources(self):
        record, before, _out = self.two_on_a_page('newspaper', 'Thomas Hartley', 'Ethel Hartley')
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual(len(self.records()), 2)

    def test_the_line_the_preview_gives_joins_them_when_he_says_so(self):
        for kind in ('vital-record', 'newspaper'):
            with self.subTest(kind):
                page = f'page_{kind}'
                self.file_it(self.entry(f'first-{kind}', 'Thomas Hartley', f'{kind}1', page=page, saved=True, kind=kind))
                count = len(self.records())
                folder = self.entry(f'second-{kind}', 'Ethel Hartley', f'{kind}2', page=page, same=IN_ARCHIVE, kind=kind)
                out = self.file_it(folder, '--dry-run')
                line = out.split('add the line `')[1].split('`')[0]
                self.assertRegex(line, r'^attach_to: s-\w{10}$')
                notes = self.archive / folder / 'notes.md'
                notes.write_text(notes.read_text(encoding='utf-8').replace('---\n', f'---\n{line}\n', 1), encoding='utf-8')
                self.file_it(folder)
                self.assertEqual(len(self.records()), count)

    def test_a_census_entry_does_not_join_a_source_of_another_type(self):
        self.file_it(self.head(kind='vital-record'))
        self.file_it(self.daughter())
        self.assertEqual(len(self.records()), 2)

    def test_a_sweep_keeps_two_baptisms_apart_and_does_not_wait(self):
        self.entry('a-ethel', 'Ethel Hartley', 1002, same={'where': 'inbox'}, kind='vital-record')
        self.head('c-thomas', kind='vital-record')
        out = self.file_it('inbox/*')
        self.assertEqual(len(self.records()), 2)
        self.assertIn('Only entries on one census sheet', out)
        # The page's source has no id yet that he could type.
        self.assertNotIn('attach_to: s-', out)
        self.assertNotRegex(out, r'page image is in s-')
        self.assertIn('file inbox/c-thomas first, then add a line `attach_to:` with the id it was given', out)

    def test_an_entry_filed_alone_while_its_register_page_waits_gives_no_id_either(self):
        self.head('c-thomas', kind='vital-record')
        folder = self.entry('a-ethel', 'Ethel Hartley', 1002, same={'where': 'inbox'}, kind='vital-record')
        self.assertIn('file inbox/c-thomas first', self.file_it(folder, '--dry-run'))
        self.assertRegex(self.file_it(folder), r'once inbox/c-thomas is filed too: `.*source merge <its id> s-')

    def test_the_result_says_that_another_household_on_the_sheet_joins_too(self):
        _record, sid = self.held()
        out = self.file_it(self.daughter())
        self.assertIn(f'An entry of another household on this sheet joins {sid} too', out)
        self.assertIn('attach_to: none', out)

    # ── the mark that keeps it private ──

    def packet_of_thomas(self):
        """Every text of the packet made with --include-restricted."""
        with tempfile.TemporaryDirectory() as out, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            index.build_index(self.archive, {})
            made = packet.run_packet(self.archive, THOMAS, Path(out), include_restricted=True, no_photos=True)
            self.assertEqual(made['status'], 'ok', made['messages'])
            return '\n'.join(p.read_text(encoding='utf-8', errors='replace')
                             for p in sorted(Path(made['packet_dir']).rglob('*')) if p.is_file())

    def restricted_head(self, mark='true'):
        [person] = (self.archive / 'people').rglob(f'*{THOMAS}.md')
        person.write_text(f'---\nid: {THOMAS}\nname: Thomas Hartley\ntier: curated\nliving: false\n---\n\n'
                          '# Thomas Hartley\n', encoding='utf-8')
        self.file_it(self.head(notes=f'restricted: {mark}\n'), '--people', THOMAS)
        [record] = self.records()
        return record, read_record(record)['meta']['id']

    def test_a_by_request_entry_never_reaches_a_packet_through_a_restricted_source(self):
        record, sid = self.restricted_head()
        before = record.read_bytes()
        out = self.file_it(self.daughter(notes='restricted: by-request\n'), '--people', THOMAS)
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual(sorted(str(read_record(p)['meta']['restricted']) for p in self.records()),
                         ['by-request', 'true'])
        self.assertIn('the new one is marked `restricted: by-request` and ' + sid, out)
        text = self.packet_of_thomas()
        self.assertIn('Thomas Hartley was born in Kansas', text)      # what the flag does open
        self.assertNotIn('Ethel Hartley was born in Kansas', text)

    def test_naming_the_source_does_not_get_round_a_different_mark(self):
        record, sid = self.restricted_head()
        before = record.read_bytes()
        for number, mark in enumerate(('restricted: by-request\n', 'restricted: dna\n')):
            folder = self.daughter(f'e{number}', record=2000 + number, notes=f'attach_to: {sid}\n{mark}')
            out = self.file_it(folder, code=EXIT_ERRORS)
            self.assertIn(f'Change the mark of {sid} first', out)
            self.assertEqual(record.read_bytes(), before)

    def test_a_less_restricted_entry_takes_on_the_mark_of_its_source_and_he_is_told(self):
        for mark in ('true', 'by-request'):
            with self.subTest(mark):
                record, sid = self.restricted_head(mark)
                said = f'takes on the mark of {sid}, `restricted: {mark}`'
                folder = self.daughter()
                self.assertIn(said, self.file_it(folder, '--dry-run'))
                self.assertIn(said, self.file_it(folder))
                self.daughter('frances', f'Frances {mark} Hartley', 1003)
                self.assertIn(said, self.file_it('inbox/*'))                       # the preview of a batch
                self.assertNotIn('takes on', self.file_it(
                    self.daughter('caleb', 'Caleb Hartley', 1004, notes=f'restricted: {mark}\n')))
                self.assertEqual(self.records(), [record])
                self.assertEqual(read_record(record)['meta']['restricted'], mark)
                record.unlink()

    def test_which_marks_may_join_which(self):
        marks = (None, 'plain', 'deadname', 'dna', 'by-request')     # of the source, across
        table = {None:         (True, True, True, False, True),
                 'plain':      (False, True, True, False, True),
                 'deadname':   (False, True, True, False, True),
                 'dna':        (False, False, False, True, False),
                 'by-request': (False, False, False, False, True)}
        for entry, row in table.items():
            for source, may in zip(marks, row, strict=True):
                self.assertIs(process._mark_covers(entry, source), may, f'{entry} into {source}')

    # ── the same entry again, a damaged file, a list he typed ──

    def test_the_same_entry_captured_again_is_not_filed_twice(self):
        record, sid = self.held()
        self.file_it(self.daughter())
        before = record.read_bytes()
        for name, notes in (('again', ''), ('named', f'attach_to: {sid}\n')):
            out = self.file_it(self.daughter(name, notes=notes), code=EXIT_ERRORS)
            self.assertIn(f'{name} is an entry which {sid} has already', out)
            self.assertIn(f'delete the folder inbox/{name}', out)
        self.assertEqual((record.read_bytes(), self.records()), (before, [record]))

    def test_the_same_entry_twice_in_one_sweep_goes_in_once(self):
        record, _sid = self.held()
        self.daughter('a')
        self.daughter('b')
        out = self.file_it('inbox/*', code=1)
        self.assertIn('which is in inbox/a too', out)
        self.assertEqual(len(self.paths(record, '.json')), 2)
        self.assertTrue((self.archive / 'inbox/b').is_dir())

    def test_a_source_whose_site_data_is_damaged_is_named(self):
        record, sid = self.held()
        [data] = self.paths(record, '.json')
        path = self.archive / data
        path.write_bytes(path.read_bytes()[:-5])
        out = self.file_it(self.daughter(notes=f'attach_to: {sid}\n'), code=EXIT_ERRORS)
        self.assertIn(f'{data}, is damaged and cannot be read', out)
        out = self.file_it(self.daughter())
        self.assertIn(f'{data}, is damaged and cannot be read', out)
        self.assertNotIn('no source here', out)

    def test_a_person_who_cannot_go_into_a_list_he_typed_is_said_with_the_command(self):
        record, sid = self.held()
        text = record.read_text(encoding='utf-8')
        head, _, rest = text.partition('people:\n')
        record.write_text(f'{head}people: ["[[{THOMAS}|Thomas Hartley]]"]  # the head\n' + rest.split('\n', 1)[1],
                          encoding='utf-8')
        command = f'source set {sid} --add-person {ETHEL}'
        folder = self.daughter()
        self.assertIn(command, self.file_it(folder, '--people', ETHEL, '--dry-run'))
        self.assertIn(command, self.file_it(folder, '--people', ETHEL))
        self.assertIn(f'People in this entry: {ETHEL}', read_record(record)['body'])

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

    def test_the_yes_holds_only_while_the_source_has_the_mark_and_type_he_was_shown(self):
        changes = (('restricted: true', 'restricted: by-request'), ('source_type: census', 'source_type: vital-record'))
        for number, (old, new) in enumerate(changes):
            for when in ('after the preview', 'while it asks'):
                with self.subTest(new, when=when):
                    record, _sid = self.restricted_head()
                    folder = self.daughter(f'e{number}{when[0]}')
                    asked = []

                    def change(*_):
                        text = record.read_text(encoding='utf-8')
                        self.assertIn(old, text)
                        record.write_text(text.replace(old, new, 1), encoding='utf-8')
                        asked.append(record.read_bytes())
                        return 'y'
                    if when == 'after the preview':
                        out = self.file_it(f'{folder}*', '--dry-run')
                        change()
                        rc, out, err = self.run_cli(f'{folder}*', '--yes', '--expect',
                                                    out.split('--expect ')[1].split()[0])
                        self.assertIn('Something in it is not as it was in the preview', err)
                    else:
                        with mock.patch.object(process, '_prompt', change):
                            rc, out, err = self.run_cli(f'{folder}*')
                        self.assertIn('is not as the preview showed it', out + err)
                    self.assertNotEqual(rc, EXIT_CLEAN)
                    self.assertEqual((self.records(), record.read_bytes()), ([record], asked[0]))
                    self.assertTrue((self.archive / folder / 'record-data.json').is_file())
                    record.unlink()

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
