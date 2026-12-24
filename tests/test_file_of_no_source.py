"""A photo or a letter that carries the id of a source that is not there.

A filing that was cut short leaves one: the photo has its keyword, or the letter
its new name, and the record was never written. So does a record that got lost.
No list shows such a file, and until its owner is told he thinks it was filed.
`fha lint` names it (W218), `fha reconcile` too, and what they print works as it
is printed: the tests run those very commands.

Run: py -3.14 -m pytest tests/test_file_of_no_source.py
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))

import _lib  # noqa: E402
import lint  # noqa: E402
import process  # noqa: E402
import reconcile  # noqa: E402
from _lib import EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, load_fha_yaml, read_record  # noqa: E402
from tests.test_process_batch import BatchBase  # noqa: E402
from tests.test_process_more_and_people import SID, THOMAS  # noqa: E402

LOST = 's-7k3m9x2q4w'       # no source has it
OTHER = 's-8n4p5r6t7v'      # nor this one
FARM = 'photos/Trip/farm.jpg'
DEED = f'documents/land-record/farm-deed_{LOST}.pdf'


class LostBase(BatchBase):
    def photo(self, name: str = FARM, sid: str | None = LOST, data: bytes = b'photo') -> Path:
        """A photo that carries that id in its keywords."""
        path = self.file(name, data)
        if sid is not None:
            self.store.keywords[str(path)] = [f'SOURCE: {sid}']
        return path

    def catalog_of(self, **photos: str) -> None:
        """What `fha photoindex` wrote down of these photos."""
        db = self.archive / '.cache' / 'photos.sqlite'
        db.parent.mkdir(exist_ok=True)
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            conn.execute('CREATE TABLE photos(path TEXT PRIMARY KEY, source_id TEXT)')
            conn.executemany('INSERT INTO photos VALUES (?, ?)', photos.items())

    def w218(self, **kw) -> list:
        config = load_fha_yaml(self.archive)
        return [f for f in lint._run_lint_core(self.archive, config, **kw)[0] if f.code == 'W218']

    def commands(self, text: str) -> list[list[str]]:
        """The commands printed there, as the words fha is started with."""
        found = re.findall(r'`' + re.escape(_lib.fha_launcher()) + r' process ([^`]+)`', text)
        self.assertTrue(found, text)
        return [[a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', line)] for line in found]

    def entries(self, sid: str = LOST) -> list[dict]:
        return self.record(sid)['meta']['files']

    def reconciled(self) -> str:
        """What `fha reconcile` says."""
        return ' '.join(m.text for m in reconcile.run_reconcile(self.archive, load_fha_yaml(self.archive)).messages)


class LintNamesIt(LostBase):
    def test_a_letter_by_its_file_name(self) -> None:
        self.file(DEED)
        [found] = self.w218()
        self.assertEqual((found.severity, Path(found.path)), ('W', self.archive / DEED))
        for needed in (DEED, LOST, 'no source has that id', f'_{LOST}.md', 'backup', 'git'):
            self.assertIn(needed, found.message)
        said = [found.message.index(words) for words in ('fha undo', 'backup', ' process ')]
        self.assertEqual(said, sorted(said))        # taken back first, then a lost record, then a new one

    def test_a_photo_from_the_catalog(self) -> None:
        self.photo()
        self.assertEqual(self.w218(), [])           # no catalog yet: nothing is read for this
        self.catalog_of(**{FARM: LOST, 'photos/Trip/barn.jpg': ''})
        [found] = self.w218()
        self.assertIn(FARM, found.message)

    def test_all_files_of_one_id_are_named_once(self) -> None:
        self.file(DEED)
        self.file(DEED.replace('deed', 'deed-page-2'))
        self.file(f'documents/letter/other_{OTHER}.pdf')
        one, other = self.w218()
        self.assertEqual([DEED in one.message, 'deed-page-2' in one.message, 'other_' in other.message],
                         [True, True, True])

    def test_doctor_counts_it(self) -> None:
        """Doctor gives the number of lint's warnings, and says to run lint."""
        config = load_fha_yaml(self.archive)
        before = lint.run_lint_silent(self.archive, config)[1]
        self.file(DEED)
        self.assertEqual(lint.run_lint_silent(self.archive, config)[1], before + 1)

    def test_the_example_archive_has_none(self) -> None:
        for name in ('example-archive', 'quickstart-example', 'archive-template'):
            archive = ROOT / name
            if (archive / 'fha.yaml').is_file():
                found = lint._run_lint_core(archive, load_fha_yaml(archive))[0]
                self.assertEqual([f.message for f in found if f.code == 'W218'], [], name)


class LintLeavesTheseAlone(LostBase):
    """Each of these has a reason of its own to carry that id."""

    def setUp(self) -> None:
        super().setUp()
        self.file(DEED)
        self.photo()
        self.catalog_of(**{FARM: LOST})
        self.assertEqual(len(self.w218()), 1)

    def test_a_source_that_was_set_aside(self) -> None:
        self.file(f'set-aside/2026-12-14_farm/sources/land-record/farm-deed_{LOST}.md',
                  f'---\nid: {LOST}\ntitle: Farm deed\n---\n'.encode())
        self.assertEqual(self.w218(), [])
        self.file(f'documents/_set-aside/2026-12-14_farm/farm-deed_{OTHER}.pdf')
        self.assertEqual(self.w218(), [])

    def test_a_source_merged_into_another(self) -> None:
        self.file(f'sources/letter/lodge-letter_{SID}.md', (
            f'---\nid: {SID}\naliases: [{SID}, {LOST}]\ntitle: Lodge letter\nsource_type: letter\n---\n').encode())
        self.assertEqual(self.w218(), [])

    def test_a_record_that_cannot_be_read(self) -> None:
        # Another finding names each of these records, and the file is theirs.
        for data in (f'---\nid: {LOST}\ntitle: caf\xe9\n---\n'.encode('cp1252'),
                     b'---\ntitle: "never closed\n---\n', f'---\nid: {OTHER}\ntitle: Deed\n---\n'.encode()):
            with self.subTest(data):
                self.file(f'sources/land-record/farm-deed_{LOST}.md', data)
                self.assertEqual(self.w218(), [])

    def test_a_folder_of_records_that_cannot_be_opened(self) -> None:
        def unreadable(root, *a, on_error=None, **kw):
            if on_error is not None and Path(root).name == 'sources':
                on_error(OSError(13, 'denied', str(Path(root) / 'land-record')))
            return iter(())
        self.assertTrue(self.w218())
        with unittest.mock.patch.object(lint, 'walk_files', unreadable), \
                unittest.mock.patch.object(_lib, 'walk_files', unreadable):
            self.assertEqual(self.w218(), [])

    def test_a_template_and_an_ignored_folder_of_photos(self) -> None:
        (self.archive / DEED).unlink()
        self.file(f'documents/letter/_TEMPLATE_{LOST}.md')
        self.assertEqual(len(self.w218()), 1)           # the photo
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\nphotos_ignore:\n  - Trip\n', encoding='utf-8')
        self.assertEqual(self.w218(), [])

    def test_a_photo_that_is_not_there_any_more(self) -> None:
        (self.archive / DEED).unlink()
        (self.archive / FARM).unlink()
        self.assertEqual(self.w218(), [])


class ReconcileNamesIt(LostBase):
    def test_a_letter_whose_source_is_not_there(self) -> None:
        self.file(DEED)
        said = self.reconciled()
        self.assertNotIn('that record does not list it', said)
        self.assertIn('no source has that id', said)
        self.assertEqual(self.commands(said), [[DEED, '--type', 'land-record']])

    def test_a_letter_whose_source_does_not_list_it(self) -> None:
        self.filed_letter()
        self.file(f'documents/letter/lodge-letter-back_{SID}.txt')
        self.assertIn('that record does not list it', self.reconciled())


class WhatExiftoolLeftIsNoPage(LostBase):
    """Stopped while it writes into a letter, exiftool leaves a second file beside
    it. That has the id in its name too, but it is no page of anything."""

    def naming(self, path: Path, **kw) -> list:
        found = lint._run_lint_core(self.archive, load_fha_yaml(self.archive), **kw)[0]
        return [f for f in found if path == Path(f.path or '') or path.name in f.message]

    def test_lint_says_what_it_is_and_reconcile_leaves_it_out(self) -> None:
        self.filed_letter()
        for name in (DEED, f'documents/letter/lodge-letter_{SID}.txt', 'documents/letter/scan 12.pdf'):
            for left, needed in ((b'whole', 'the two are the same. Delete'), (b'who', 'do not delete it')):
                with self.subTest((name, left)):
                    self.file(name, b'whole')
                    beside = self.file(name + '_exiftool_tmp', left)
                    [found] = self.naming(beside)
                    self.assertEqual((found.code, Path(found.path)), ('W219', beside))
                    self.assertIn(needed, found.message)
                    self.assertNotIn('_exiftool_tmp', self.reconciled())
                    beside.unlink()

    def test_one_beside_a_photo_when_lint_reads_the_photos(self) -> None:
        self.source('')
        photo, beside = self.file(FARM), self.file(FARM + '_exiftool_tmp')
        read = []

        def rows(paths):
            read.extend(paths)
            return [{'SourceFile': str(p), 'Keywords': [f'SOURCE: {SID}']} for p in paths]
        with unittest.mock.patch.object(lint, '_run_exiftool_keyword_rows', rows):
            self.assertEqual([f.code for f in self.naming(beside, with_exif=True)], ['W219'])
        self.assertEqual(read, [photo])

    def test_a_record_is_not_tied_to_it(self) -> None:
        self.filed_letter()
        [entry] = self.entries(SID)
        letter = self.archive / entry['file']
        letter.rename(letter.with_name(letter.name + '_exiftool_tmp'))
        self.assertIn('is gone', self.reconciled())
        self.assertEqual(self.entries(SID), [entry])


class ThePrintedCommandsWork(LostBase):
    """Every way out is run as it is printed."""

    def do_as_told(self) -> str:
        [found] = self.w218()
        for argv in self.commands(found.message):
            rc, out, err = self.run_cli(*argv)
            self.assertEqual(rc, EXIT_CLEAN, (argv, out + err))
        self.assertEqual(self.w218(), [])
        self.assertEqual(len(self.records()), 1)
        return out + err

    def test_a_photo(self) -> None:
        photo = self.photo()
        self.catalog_of(**{FARM: LOST})
        self.do_as_told()
        self.assertEqual([e['file'] for e in self.entries()], [FARM])
        self.assertEqual(self.store.keywords[str(photo)], [f'SOURCE: {LOST}'])     # not written into again

    def test_a_photo_and_its_back(self) -> None:
        back = 'photos/Trip/farm-back.jpg'
        self.photo(), self.photo(back)
        self.catalog_of(**{FARM: LOST, back: LOST})
        self.do_as_told()
        self.assertEqual([(e['file'], e.get('role')) for e in self.entries()], [(FARM, None), (back, 'back')])
        self.assertEqual([self.store.keywords[str(self.archive / name)] for name in (FARM, back)],
                         [[f'SOURCE: {LOST}']] * 2)

    def test_two_photos_of_one_source_that_are_not_a_set(self) -> None:
        barn = 'photos/Trip/barn.jpg'
        self.photo(), self.photo(barn)
        self.catalog_of(**{FARM: LOST, barn: LOST})
        self.do_as_told()
        self.assertEqual(sorted(e['file'] for e in self.entries()), [barn, FARM])
        self.assertEqual(self.store.keywords[str(self.archive / FARM)], [f'SOURCE: {LOST}'])

    def test_a_letter(self) -> None:
        self.file(DEED, b'the deed')
        self.do_as_told()
        record = self.record(LOST)
        self.assertEqual([e['file'] for e in record['meta']['files']], [DEED])
        self.assertEqual((record['meta']['source_type'], record['meta']['title']), ('land-record', 'farm deed'))
        self.assertNotIn('original_filename', record['meta']['files'][0])       # what it was called is not known
        self.assertEqual((self.archive / DEED).read_bytes(), b'the deed')

    def test_a_letter_with_his_notes_on_it(self) -> None:
        self.file(DEED, b'the deed')
        [found] = self.w218()
        beside = re.search(r'if you wrote a notes file for it, copy that to (\S+) first', found.message)
        self.file(beside[1], b'---\ntitle: The farm\nsource_date: 1888\n---\nFrom Aunt Ruth.\n')
        self.do_as_told()
        record = self.record(LOST)
        self.assertEqual((record['meta']['title'], str(record['meta']['source_date'])), ('The farm', '1888'))
        self.assertIn('From Aunt Ruth.', record['body'])

    def test_the_pages_of_a_captured_folder(self) -> None:
        folder = f'documents/land-record/farm-deed_{LOST}'
        names = [f'{folder}/farm-deed{part}_{LOST}.{ext}'
                 for part, ext in (('-page-1', 'jpg'), ('-page-2', 'jpg'), ('-transcript', 'txt'))]
        for name in names:
            self.file(name, name.encode())
        self.do_as_told()
        self.assertEqual([(e['file'], e.get('role')) for e in self.entries()],
                         [(names[0], None), (names[1], 'page-2'), (names[2], 'transcript')])


class FiledAgainUnderItsId(LostBase):
    def test_what_he_is_told_and_what_a_preview_does(self) -> None:
        self.photo(sid=OTHER), self.file(DEED)
        before = self.tree()
        for name, sid in ((FARM, OTHER), (DEED, LOST)):
            rc, out, err = self.run_cli(name, '--dry-run')
            self.assertEqual(rc, EXIT_CLEAN, err)
            self.assertIn(f'carries {sid}', out)
            self.assertNotIn('Would mint', out)
            self.assertNotIn('Would embed', out if name == FARM else '')
            self.assertEqual(self.tree(), before)
            rc, out, _err = self.run_cli(name)
            self.assertIn(f'carries {sid}', out)
            self.assertIn('backup', out)
            self.assertNotIn('Minted', out)
            before = self.tree()

    def test_no_word_of_writing_into_a_photo_that_is_not_written_into(self) -> None:
        self.person()
        barn, mill = 'photos/Trip/barn.jpg', 'photos/Trip/mill.jpg'
        self.photo(), self.photo('photos/Trip/farm-back.jpg'), self.photo(barn, OTHER), self.photo(mill, OTHER)
        for argv in ((FARM, '--variants', 'one'), (barn,), (OTHER, '--more', mill, 'photo')):
            for more in (['--people', THOMAS, '--dry-run'], ['--dry-run'], [])[argv[0] == OTHER:]:
                rc, out, err = self.run_cli(*argv, *more)
                self.assertEqual((rc, 'about to write' in out + err), (EXIT_CLEAN, '--people' in more),
                                 (argv, more, out + err))

    def test_a_letter_another_program_renamed(self) -> None:
        letter = self.photo('documents/letter/scan 12.pdf')
        rc, _out, err = self.run_cli('documents/letter/scan 12.pdf', '--title', 'Farm deed')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertFalse(letter.exists())
        [entry] = self.entries()
        self.assertEqual((entry['file'], entry['original_filename']),
                         (f'documents/letter/farm-deed_{LOST}.pdf', 'scan 12.pdf'))
        self.assertNotIn(str(self.archive / entry['file']), self.store.keywords)       # not written into again

    def test_a_letter_he_put_back_in_the_inbox(self) -> None:
        self.file(f'inbox/farm-deed_{LOST}.pdf')
        self.assertEqual(self.run_cli(f'inbox/farm-deed_{LOST}.pdf', '--type', 'land-record')[0], EXIT_CLEAN)
        self.assertEqual([e['file'] for e in self.entries()], [DEED])

    def test_the_people_named_go_into_the_photo_and_out_again_if_it_fails(self) -> None:
        self.person()
        photo = self.photo()
        (self.archive / 'sources/photos').write_bytes(b'in the way')
        rc, _out, err = self.run_cli(FARM, '--people', THOMAS)
        self.assertEqual(rc, EXIT_FAILURE, err)
        self.assertEqual(self.store.keywords[str(photo)], [f'SOURCE: {LOST}'])     # what it had, it keeps
        (self.archive / 'sources/photos').unlink()
        self.assertEqual(self.run_cli(FARM, '--people', THOMAS)[0], EXIT_CLEAN)
        self.assertIn(THOMAS, self.store.keywords[str(photo)])

    def test_a_folder_he_put_together_again(self) -> None:
        # One page had moved out when the computer went off; he moves it back.
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nsource_type: land-record\n---\nFrom Aunt Ruth.\n')
        for name in ('inbox/deed/one.pdf', f'inbox/deed/farm-deed-two_{LOST}.pdf'):
            self.photo(name, data=name.encode())
        self.file('inbox/deed/three.pdf', b'three')
        rc, _out, err = self.run_cli('inbox/deed')
        self.assertEqual(rc, EXIT_CLEAN, err)
        record = self.record(LOST)
        self.assertIn('From Aunt Ruth.', record['body'])
        self.assertEqual(sorted(e['file'].rsplit('/', 1)[1] for e in record['meta']['files']),
                         [f'farm-deed-two_{LOST}.pdf', f'one-attachment_{LOST}.pdf',
                          f'three-attachment_{LOST}.pdf'])
        self.assertEqual({e.get('original_filename') for e in record['meta']['files']},
                         {None, 'one.pdf', 'three.pdf'})        # what the second was called is not known
        self.assertEqual([path for path in self.store.keywords if '_from' in path or 'documents' in path],
                         [str(self.archive / record['meta']['files'][-1]['file'])])      # only the third is written into

    def test_a_page_he_put_back_under_its_new_name(self) -> None:
        # The notes know the page by its old name. "Delete the folder" would lose both pages.
        self.file('inbox/deed/notes.md', b'---\ntitle: Farm deed\nfiles:\n  - file: one.pdf\n---\n')
        self.photo(f'inbox/deed/farm-deed-one_{LOST}.pdf'), self.file('inbox/deed/two.pdf')
        before = self.tree()
        rc, _out, err = self.run_cli('inbox/deed')
        self.assertEqual((rc, self.tree()), (EXIT_ERRORS, before))
        self.assertIn(f'farm-deed-one_{LOST}.pdf', err)
        self.assertIn('give it back the name one.pdf', err)
        self.assertNotIn('delete', err)

    def test_a_folder_of_photos_too(self) -> None:
        self.file('inbox/album/notes.md', b'---\ntitle: Album\nsource_type: photo\n---\n')
        self.photo('inbox/album/page-1.jpg'), self.photo('inbox/album/page-2.jpg', None, b'two')
        self.person()
        rc, _out, err = self.run_cli('inbox/album', '--people', THOMAS)
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual(len(self.entries()), 2)
        filed = {name: str(self.archive / 'photos/_from-archive' / name) for name in ('page-1.jpg', 'page-2.jpg')}
        self.assertEqual(self.store.keywords[filed['page-2.jpg']], [f'SOURCE: {LOST}', THOMAS])
        self.assertEqual(self.store.keywords[filed['page-1.jpg']], [THOMAS])       # it has its source already


class NotFiledAgain(LostBase):
    def refused(self, *argv, rc: int = EXIT_ERRORS) -> str:
        before = self.tree()
        got, out, err = self.run_cli(*argv)
        self.assertEqual(got, rc, out + err)
        self.assertEqual(self.tree(), before)
        return out + err

    def test_when_a_source_has_the_id(self) -> None:
        self.photo(sid=SID), self.file(f'documents/letter/deed_{SID}.pdf')
        for held in ('its record', 'merged', 'set aside'):
            with self.subTest(held):
                if held == 'its record':
                    self.source('')
                elif held == 'merged':
                    self.file(f'sources/letter/lodge-letter_{SID}.md',
                              f'---\nid: {OTHER}\naliases: [{OTHER}, {SID}]\ntitle: x\n---\n'.encode())
                    (self.archive / f'sources/letter/lodge-letter_{SID}.md').rename(
                        self.archive / f'sources/letter/lodge-letter_{OTHER}.md')
                    self.assertEqual(len(self.records()), 1)
                else:
                    (self.archive / f'sources/letter/lodge-letter_{OTHER}.md').unlink()
                    self.file(f'set-aside/2026-12-14_x/sources/letter/lodge-letter_{SID}.md',
                              f'---\nid: {SID}\ntitle: x\n---\n'.encode())
                for name in (FARM, f'documents/letter/deed_{SID}.pdf'):
                    self.assertIn('already carries', self.refused(name))

    def test_in_a_batch_he_is_told_how(self) -> None:
        # He may have a backup of the record, so a pattern never makes one by itself.
        self.photo(), self.file(DEED)
        self.file('inbox/deed/notes.md', b'---\ntitle: Deed\n---\n')
        self.photo('inbox/deed/one.pdf', OTHER)
        self.photo('inbox/barn.jpg', data=b'barn'), self.file(f'inbox/mill_{OTHER}.pdf', b'mill')
        said = self.refused('photos/Trip/*', 'documents/land-record/*', 'inbox/*', '--yes')
        self.assertEqual(sorted(self.commands(said)), sorted([*words, '--root', str(self.archive)] for words in (
            [FARM], [DEED, '--type', 'land-record'], ['inbox/deed'], ['inbox/barn.jpg'], [f'inbox/mill_{OTHER}.pdf'])))
        self.assertEqual(said.count('no source has that id'), 5)

    def test_a_folder_with_the_ids_of_two(self) -> None:
        self.file('inbox/deed/notes.md', b'---\ntitle: Deed\n---\n')
        self.photo('inbox/deed/one.pdf'), self.photo('inbox/deed/two.pdf', OTHER)
        said = self.refused('inbox/deed')
        self.assertIn(LOST, said)
        self.assertIn(OTHER, said)

    def test_a_set_with_the_ids_of_two(self) -> None:
        self.photo(), self.photo('photos/Trip/farm-back.jpg', OTHER)
        said = self.refused(FARM, '--variants', 'one')
        self.assertIn('already carries', said)


class MoreOfItsOwnPhotos(LostBase):
    """A photo that carries the source's own id is added to it, without a word written into the photo."""

    def setUp(self) -> None:
        super().setUp()
        self.filed_letter()
        self.farm = self.photo(sid=SID)

    def test_one_that_its_record_does_not_list(self) -> None:
        rc, out, err = self.run_cli(SID, '--more', FARM, 'photo')
        self.assertEqual(rc, EXIT_CLEAN, err)
        self.assertEqual([e['file'] for e in self.entries(SID)][1:], [FARM])
        self.assertEqual(self.store.keywords[str(self.farm)], [f'SOURCE: {SID}'])
        self.assertNotIn('Embedded', out)
        rc, _out, err = self.run_cli(SID, '--more', FARM, 'photo')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('already', err)
        self.assertEqual(len(self.entries(SID)), 2)

    def test_it_keeps_its_id_when_the_record_cannot_be_written(self) -> None:
        with unittest.mock.patch.object(process, 'write_text_exact_atomic', side_effect=OSError('disk full')):
            self.assertEqual(self.run_cli(SID, '--more', FARM, 'photo')[0], EXIT_FAILURE)
        self.assertEqual(self.store.keywords[str(self.farm)], [f'SOURCE: {SID}'])

    def test_one_of_another_source_is_not(self) -> None:
        self.photo('photos/Trip/barn.jpg', OTHER)
        rc, _out, err = self.run_cli(SID, '--more', 'photos/Trip/barn.jpg', 'photo')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn(OTHER, err)
        self.assertEqual(len(read_record(self.archive / f'sources/letter/lodge-letter_{SID}.md')['meta']['files']), 1)


if __name__ == '__main__':
    unittest.main()
