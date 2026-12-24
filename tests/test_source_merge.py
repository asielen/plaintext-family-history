"""`fha source merge`: two source records for one piece of evidence become one.

When an index entry and the document it indexes were filed as two sources,
or one record was saved from two sites, the owner merges them. The keeper
takes the retiree's files (documents renamed into its grammar, photos never
renamed, every embedded SOURCE: keyword changed), its claims with their ids,
its notes, people, links and AI passes; it lists the retiree's id in
`aliases:` and a `merged_from:` entry; and the retiree's record is removed
(SPEC §9 "Merged sources").

Covered here: the documents-root happy path, where each moved file lands
(the kept source's folder, its own name, its role: #819), the photos-root
keyword-only path, a file both records list, each refusal (with nothing written,
and the same refusal under --dry-run), --dry-run writing nothing, and a failure
part-way through rolling everything back; and what his pages and questions
mean when they still name the record that went.

exiftool is never called: a fake keyword store, keyed by each file's bytes so
it follows a rename, stands in for `source._merge_read_keywords` and
`source._merge_write_keywords`.

Run: python -m pytest tests/test_source_merge.py -q   (from the repo root)
"""

import contextlib
import datetime
import io
import os
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import claim
import index
import lint
import source
import views
import wikitree
from _lib import (EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS,
                  ExiftoolUnavailableError, apply_private_fence, fha_launcher, load_fha_yaml,
                  read_record, set_aside_manifest_block)

KEEP = 's-2b3c4d5e6f'
RETIRE = 's-7q2x9c4m1k'
OTHER = 's-9z8y7x6w5v'
THOMAS = 'p-de957bcda1'
MARGARET = 'p-cd795c61e0'
ETHEL = 'p-c4b26bb4bc'


class FakeKeywords:
    """Embedded keywords, keyed by a file's bytes so they survive a rename."""

    def __init__(self) -> None:
        self.by_bytes: dict[bytes, list[str]] = {}
        self.fail_on: set[str] = set()      # file names whose write fails
        self.unavailable = False
        self.writes: list[str] = []

    def read(self, path: Path) -> list[str]:
        if self.unavailable:
            raise ExiftoolUnavailableError('simulated: exiftool not on PATH')
        return list(self.by_bytes.get(Path(path).read_bytes(), []))

    def write(self, path: Path, *, add, remove, backup) -> str | None:
        path = Path(path)
        if path.name in self.fail_on:
            return 'simulated exiftool failure'
        self.writes.append(path.name)
        old = path.read_bytes()
        kws = [k for k in self.by_bytes.get(old, []) if k not in remove]
        for k in add:
            if k not in kws:
                kws.append(k)
        # Like exiftool, a write changes the file's bytes; putting the old
        # bytes back (the documents rollback) brings the old keywords back.
        new = old + f' kw{len(self.writes)}'.encode()
        path.write_bytes(new)
        self.by_bytes[new] = kws
        return None

    def of(self, path: Path) -> list[str]:
        return self.by_bytes.get(path.read_bytes(), [])


def _claim(cid: str, value: str, pid: str, status: str = 'accepted') -> str:
    return (f'- value: {value}\n  id: {cid}\n  type: residence\n  persons:\n'
            f'    - "[[{pid}]]"\n  status: {status}\n')


def _record(sid: str, *, title: str, files: list[str], claims: list[str],
            people: list[str], citation: str, extra: str = '', notes: str = '',
            body_extra: str = '', source_type: str = 'letter') -> str:
    fm = [f'id: {sid}', f'aliases: [{sid}, {title.lower().replace(" ", "-")}]',
          f'title: {title}', f'source_type: {source_type}', 'source_class: original',
          'repository: family collection', f'citation: {citation}']
    fm.append('people:' if people else 'people: []')
    fm += [f'  - "[[{p}]]"' for p in people]
    fm.append('files:')
    fm += files
    if extra:
        fm.append(extra.rstrip('\n'))
    fm.append('created: 2026-06-10')
    return ('---\n' + '\n'.join(fm) + '\n---\n\n'
            '> **This source\'s record - yours to write.**\n\n'
            '## Claims\n```yaml\n' + '\n'.join(claims) + '```\n\n'
            '## Notes\n' + (notes or '(none yet)') + '\n' + body_extra)


class MergeTestCase(unittest.TestCase):
    """An archive whose photos and documents roots are folders beside it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / 'archive'
        self.docs = self.tmp / 'lib-docs'
        self.photos = self.tmp / 'lib-photos'
        for d in (self.archive / 'sources' / 'letter', self.archive / 'sources' / 'photos',
                  self.archive / 'people', self.docs / 'letter', self.photos / '1880'):
            d.mkdir(parents=True)
        (self.archive / 'fha.yaml').write_text(
            f'roots:\n  photos: {self.photos.as_posix()}\n'
            f'  documents: {self.docs.as_posix()}\n', encoding='utf-8')
        self.kw = FakeKeywords()
        self._saved = (source._merge_read_keywords, source._merge_write_keywords,
                       source._merge_today, source.write_text_exact_atomic)
        source._merge_read_keywords = self.kw.read
        source._merge_write_keywords = self.kw.write
        source._merge_today = lambda: datetime.date(2026, 11, 20)

    def tearDown(self) -> None:
        (source._merge_read_keywords, source._merge_write_keywords,
         source._merge_today, source.write_text_exact_atomic) = self._saved
        self._tmp.cleanup()

    # ── helpers ──────────────────────────────────────────────────────────────

    def _put(self, path: Path, data: bytes, keywords: list[str] | None = None) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if keywords is not None:
            self.kw.by_bytes[data] = list(keywords)
        return path

    def _write(self, rel: str, text: str) -> Path:
        path = self.archive / rel
        path.write_text(text, encoding='utf-8')
        return path

    def _run(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = source._standalone_main(['merge', *argv, '--root', str(self.archive)])
        return rc, out.getvalue(), err.getvalue()

    def _snapshot(self) -> dict:
        files = {p.relative_to(self.tmp).as_posix(): p.read_bytes()
                 for p in self.tmp.rglob('*') if p.is_file() and '.cache' not in p.parts}
        return {'files': files, 'keywords': {k: list(v) for k, v in self.kw.by_bytes.items()}}

    def _letters(self, *, retiree_people=(THOMAS,), keeper_people=(THOMAS,)) -> tuple[Path, Path]:
        """A keeper letter and a retiree letter (a second capture of it, with a
        second page) in the documents root; return the two record paths."""
        self._put(self.docs / 'letter' / f'letter-from-aunt_{KEEP}.pdf', b'%PDF keeper',
                  [f'SOURCE: {KEEP}'])
        self._put(self.docs / 'letter' / f'aunt-letter-copy_{RETIRE}.pdf', b'%PDF retiree',
                  [f'SOURCE: {RETIRE}', 'Margaret Hartley'])
        self._put(self.docs / 'letter' / f'aunt-letter-copy-page-2_{RETIRE}.jpg',
                  b'\xff\xd8 retiree page 2', [f'SOURCE: {RETIRE}'])
        self._put(self.docs / 'letter' / f'aunt-letter-copy-transcript_{RETIRE}.md',
                  b'transcript text')
        keeper = self._write(f'sources/letter/letter-from-aunt_{KEEP}.md', _record(
            KEEP, title='Letter from Aunt Margaret', citation='Letter, family collection.',
            files=[f'  - file: documents/letter/letter-from-aunt_{KEEP}.pdf',
                   '    is_primary: true', '    original_filename: scan-0412.pdf'],
            claims=[_claim('c-1a2b3c4d5e', 'Thomas in Fairview', p) for p in keeper_people[:1]],
            people=list(keeper_people), notes='Kept in the blue box.'))
        retiree = self._write(f'sources/letter/aunt-letter-copy_{RETIRE}.md', _record(
            RETIRE, title='Aunt letter (second scan)',
            citation='Letter from Aunt Margaret, scanned again 2026.',
            files=[f'  - file: documents/letter/aunt-letter-copy_{RETIRE}.pdf',
                   '    is_primary: true', '    original_filename: IMG_0001.pdf',
                   f'  - file: documents/letter/aunt-letter-copy-page-2_{RETIRE}.jpg',
                   '    role: page-2',
                   f'  - file: documents/letter/aunt-letter-copy-transcript_{RETIRE}.md',
                   '    role: transcript', '    derived: true'],
            claims=[_claim('c-6f7g8h9jka', 'Thomas wrote from Easton', p)
                    for p in retiree_people[:1]],
            people=list(retiree_people) + [MARGARET],
            extra=('external_links:\n  - url: https://example.org/letter\n'
                   '    accessed: 2026-06-10\nai_passes:\n'
                   "  - {date: '2026-06-11', by: claude-opus-4, task: claims}"),
            notes='Second scan, better light.',
            body_extra='\n## Stories\nThe letter mentions the move west.\n'))
        return keeper, retiree


class DocumentsMergeTests(MergeTestCase):

    def test_documents_are_rekeyed_and_the_retiree_record_removed(self) -> None:
        keeper, retiree = self._letters()

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertFalse(retiree.exists())
        # The keeper is no longer one file, so its files share its own folder
        # (SPEC §12.1), and each keeps its own descriptive name with the
        # keeper's id.
        letter = self.docs / 'letter' / f'letter-from-aunt_{KEEP}'
        main_copy = letter / f'aunt-letter-copy-b_{KEEP}.pdf'
        page = letter / f'aunt-letter-copy-page-2_{KEEP}.jpg'
        transcript = letter / f'aunt-letter-copy-transcript_{KEEP}.md'
        for path in (main_copy, page, transcript):
            self.assertTrue(path.is_file(), sorted(p.name for p in letter.iterdir()))
        self.assertEqual(sorted(p.name for p in letter.iterdir()),
                         sorted([f'letter-from-aunt_{KEEP}.pdf', main_copy.name, page.name,
                                 transcript.name]))
        self.assertEqual([p.name for p in (self.docs / 'letter').iterdir()], [letter.name])
        # The keyword follows the file: the keeper's in, the retiree's out,
        # every other keyword untouched. A Markdown file takes none.
        self.assertEqual(self.kw.of(main_copy), ['Margaret Hartley', f'SOURCE: {KEEP}'])
        self.assertEqual(self.kw.of(page), [f'SOURCE: {KEEP}'])
        self.assertNotIn(transcript.name, self.kw.writes)

        rec = read_record(keeper)
        meta = rec['meta']
        self.assertIn(RETIRE, [str(a).lower() for a in meta['aliases']])
        self.assertIn('aunt-letter-(second-scan)', meta['aliases'])
        files = meta['files']
        self.assertEqual(len(files), 4)
        self.assertEqual(sum(1 for f in files if str(f.get('is_primary')).lower() == 'true'), 1)
        self.assertEqual(files[0]['file'],
                         f'documents/letter/letter-from-aunt_{KEEP}/letter-from-aunt_{KEEP}.pdf')
        here = f'documents/letter/letter-from-aunt_{KEEP}'
        moved = {f['file']: f for f in files[1:]}
        first = moved[f'{here}/{main_copy.name}']
        self.assertEqual(first['copy'], 'b')
        self.assertNotIn('is_primary', first)
        # The name it had before it was ever processed stays on record.
        self.assertEqual(first['original_filename'], 'IMG_0001.pdf')
        self.assertEqual(moved[f'{here}/{page.name}']['original_filename'],
                         f'aunt-letter-copy-page-2_{RETIRE}.jpg')
        self.assertEqual(moved[f'{here}/{page.name}']['role'], 'page-2')
        self.assertEqual(str(moved[f'{here}/{transcript.name}']['derived']).lower(),
                         'true')

        self.assertEqual([c['id'] for c in rec['claims']], ['c-1a2b3c4d5e', 'c-6f7g8h9jka'])
        people = ' '.join(str(p) for p in meta['people'])
        self.assertIn(MARGARET, people)
        self.assertEqual(people.count(THOMAS), 1)
        self.assertEqual([str(e['url']) for e in meta['external_links']],
                         ['https://example.org/letter'])
        self.assertEqual(len(meta['ai_passes']), 1)
        self.assertEqual(meta['citation'], 'Letter, family collection.')

        merged = meta['merged_from']
        self.assertEqual(len(merged), 1)
        entry = merged[0]
        self.assertEqual(entry['source'], RETIRE)
        self.assertEqual(str(entry['date']), '2026-11-20')
        self.assertEqual(entry['claims'], ['c-6f7g8h9jka'])
        self.assertIn({'from': f'documents/letter/aunt-letter-copy-page-2_{RETIRE}.jpg',
                       'to': f'{here}/{page.name}'}, entry['files'])
        # The keeper's own file moved into the new folder too, and is listed
        # so an undo by hand can put it back.
        self.assertIn({'from': f'documents/letter/letter-from-aunt_{KEEP}.pdf',
                       'to': f'{here}/letter-from-aunt_{KEEP}.pdf'}, entry['files'])

        body = keeper.read_text(encoding='utf-8')
        self.assertIn('Kept in the blue box.', body)
        self.assertIn('Second scan, better light.', body)
        self.assertIn('Letter from Aunt Margaret, scanned again 2026.', body)
        self.assertIn('## Stories\nThe letter mentions the move west.', body)
        self.assertIn('fha index', out)

    def test_merged_from_is_in_the_spec_key_order(self) -> None:
        keeper, _retiree = self._letters()
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        keys = list(read_record(keeper)['meta'])
        self.assertLess(keys.index('ai_passes'), keys.index('merged_from'))
        self.assertLess(keys.index('merged_from'), keys.index('created'))

    def test_crlf_records_stay_crlf(self) -> None:
        keeper, retiree = self._letters()
        for path in (keeper, retiree):
            text = path.read_text(encoding='utf-8')
            with open(path, 'w', encoding='utf-8', newline='') as fh:
                fh.write(text.replace('\n', '\r\n'))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        raw = keeper.read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'), 'a bare LF crept in')
        rec = read_record(keeper)
        self.assertFalse(rec.get('parse_errors'))
        self.assertEqual([c['id'] for c in rec['claims']], ['c-1a2b3c4d5e', 'c-6f7g8h9jka'])

    def test_dry_run_writes_nothing_and_previews_the_same_plan(self) -> None:
        self._letters()
        before = self._snapshot()

        rc, out, err = self._run(KEEP, RETIRE, '--dry-run')

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(self._snapshot(), before)
        self.assertEqual(self.kw.writes, [])
        self.assertIn('[dry-run] Would merge', out)
        self.assertIn(f'documents/letter/letter-from-aunt_{KEEP}/aunt-letter-copy-page-2_{KEEP}.jpg',
                      out)
        self.assertIn('c-6f7g8h9jka', out)
        self.assertIn('Nothing was written', out)

    def test_documents_without_exiftool_are_renamed_with_a_warning(self) -> None:
        keeper, retiree = self._letters()
        self.kw.unavailable = True

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn('could not be read', out + err)
        self.assertTrue((self.docs / 'letter' / f'letter-from-aunt_{KEEP}'
                         / f'aunt-letter-copy-page-2_{KEEP}.jpg').is_file())
        self.assertFalse(retiree.exists())


class PhotosMergeTests(MergeTestCase):

    def _photos(self) -> tuple[Path, Path, Path]:
        keeper_front = self._put(self.photos / '1880' / 'portrait.jpg', b'\xff\xd8 keeper',
                                 [f'SOURCE: {KEEP}'])
        retiree_front = self._put(self.photos / '1880' / 'portrait-larger.jpg',
                                  b'\xff\xd8 retiree', [f'SOURCE: {RETIRE}', THOMAS])
        keeper = self._write(f'sources/photos/studio-portrait_{KEEP}.md', _record(
            KEEP, title='Studio portrait', citation='Portrait, family album.',
            files=['  - file: photos/1880/portrait.jpg', '    role: front',
                   '    is_primary: true'], claims=[], people=[THOMAS]))
        retiree = self._write(f'sources/photos/larger-portrait_{RETIRE}.md', _record(
            RETIRE, title='Studio portrait (larger download)',
            citation='Portrait, family album.',
            files=['  - file: photos/1880/portrait-larger.jpg', '    role: front',
                   '    is_primary: true'], claims=[], people=[THOMAS]))
        return keeper, retiree, retiree_front

    def test_photo_keeps_its_name_and_only_its_keyword_changes(self) -> None:
        keeper, retiree, photo = self._photos()

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertTrue(photo.is_file())
        self.assertEqual(sorted(p.name for p in (self.photos / '1880').iterdir()),
                         ['portrait-larger.jpg', 'portrait.jpg'])
        self.assertEqual(self.kw.of(photo), [THOMAS, f'SOURCE: {KEEP}'])
        self.assertFalse(retiree.exists())
        files = read_record(keeper)['meta']['files']
        self.assertEqual(files[1]['file'], 'photos/1880/portrait-larger.jpg')
        self.assertEqual(files[1]['role'], 'front')
        self.assertEqual(files[1]['copy'], 'b')
        self.assertNotIn('original_filename', files[1])
        self.assertIn('fha photoindex', out)

    def test_photo_whose_keyword_cannot_be_read_refuses(self) -> None:
        self._photos()
        self.kw.unavailable = True
        before = self._snapshot()

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('exiftool', err)
        self.assertEqual(self._snapshot(), before)


class FileOnBothRecordsTests(MergeTestCase):
    """Two records of one photo, or of one document, each list the same file.
    The file stays as the kept record has it, and only the code inside it
    changes. Before, the merge refused and asked him to take it off one of
    the records by hand first."""

    PHOTO = 'photos/1880/portrait.jpg'
    MINE = {'file': PHOTO, 'role': 'front', 'is_primary': 'true'}

    def _one_photo(self, *, on_retiree: str = '', keywords=(f'SOURCE: {RETIRE}', THOMAS)) -> tuple[Path, Path, Path]:
        photo = self._put(self.photos / '1880' / 'portrait.jpg', b'\xff\xd8 one', list(keywords))
        keeper = self._write(f'sources/photos/cabinet-card_{KEEP}.md', _record(
            KEEP, title='Cabinet card', citation='Portrait, family album.', files=[
                f'  - file: {self.PHOTO}', '    role: front', '    is_primary: true'], claims=[], people=[THOMAS]))
        retiree = self._write(f'sources/photos/studio-portrait_{RETIRE}.md', _record(
            RETIRE, title='Studio portrait', citation='Portrait, family album.', files=[
                f'  - file: {self.PHOTO}', '    is_primary: true', *on_retiree.splitlines()],
            claims=[], people=[THOMAS]))
        return keeper, retiree, photo

    def _files(self, keeper: Path) -> list[dict]:
        return [{k: str(v).lower() if k == 'is_primary' else v for k, v in f.items()}
                for f in read_record(keeper)['meta']['files']]

    def test_a_photo_stays_and_takes_the_kept_records_code(self) -> None:
        keeper, retiree, photo = self._one_photo()
        rc, out, err = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn(f'  leave {self.PHOTO} where it is, name unchanged (both records list it), and set '
                      f'its SOURCE: keyword to {KEEP}\n', out)
        self.assertTrue(retiree.exists())

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertFalse(retiree.exists())
        self.assertEqual(self.kw.of(photo), [THOMAS, f'SOURCE: {KEEP}'])
        self.assertEqual(self._files(keeper), [self.MINE])
        self.assertEqual(read_record(keeper)['meta']['merged_from'][0]['files'],
                         [{'from': self.PHOTO, 'to': self.PHOTO}])
        # What an undo by hand needs to know: the file was on this record too.
        self.assertIn(f'Both records listed {self.PHOTO}.', keeper.read_text(encoding='utf-8'))

    def test_what_only_the_other_record_said_of_it_goes_into_the_notes(self) -> None:
        keeper, _retiree, _photo = self._one_photo(on_retiree='    role: back\n    original_filename: IMG_7.jpg')
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(self._files(keeper), [self.MINE])
        self.assertIn(f'- {self.PHOTO}: {{original_filename: IMG_7.jpg, role: back}}\n',
                      keeper.read_text(encoding='utf-8'))
        self.assertIn('where the two records differ', out)

    def test_one_that_has_the_kept_records_code_is_not_written_to(self) -> None:
        self._one_photo(keywords=(f'SOURCE: {KEEP}',))
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(self.kw.writes, [])

    def test_what_refuses_any_other_file_refuses_this_one(self) -> None:
        _keeper, _retiree, photo = self._one_photo(keywords=(f'SOURCE: {OTHER}',))
        for why, says in (('a third record has it', f'fha find {OTHER}'), ('it cannot be read', 'exiftool'),
                          ('it is not on disk', 'fha reconcile')):
            with self.subTest(why):
                self.kw.unavailable = why == 'it cannot be read'
                if why == 'it is not on disk':
                    photo.unlink()
                before = self._snapshot()
                rc, _out, err = self._run(KEEP, RETIRE)
                self.assertEqual(rc, EXIT_ERRORS)
                self.assertIn(says, err)
                self.assertEqual(self._snapshot(), before)

    def test_a_write_that_fails_puts_the_code_and_the_records_back(self) -> None:
        keeper, retiree, photo = self._one_photo()
        before = [path.read_text(encoding='utf-8') for path in (keeper, retiree)]

        def failing(path, text):
            raise OSError('simulated disk full')
        source.write_text_exact_atomic = failing
        rc, _out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_FAILURE)
        self.assertIn('everything was put back', err)
        self.assertEqual(sorted(self.kw.of(photo)), sorted([f'SOURCE: {RETIRE}', THOMAS]))
        self.assertEqual([path.read_text(encoding='utf-8') for path in (keeper, retiree)], before)


class RefusalTests(MergeTestCase):
    """Every refusal comes before the first write, the same under --dry-run."""

    def _refused(self, *argv: str, code: int = EXIT_ERRORS) -> str:
        before = self._snapshot()
        rc, out, err = self._run(*argv)
        self.assertEqual(rc, code, out + err)
        self.assertEqual(self._snapshot(), before)
        rc2, out2, err2 = self._run(*argv, '--dry-run')
        self.assertEqual(rc2, code)
        self.assertEqual(err2, err)
        self.assertEqual(self._snapshot(), before)
        return out + err

    def test_invalid_id(self) -> None:
        self._letters()
        self.assertIn('not a valid id', self._refused(KEEP, 's-123'))

    def test_same_id_twice(self) -> None:
        self._letters()
        self.assertIn('both ids are', self._refused(KEEP, KEEP.upper()))

    def test_a_person_id_is_not_a_source(self) -> None:
        self._letters()
        self.assertIn('not a source id', self._refused(KEEP, THOMAS))

    def test_missing_record_is_not_found(self) -> None:
        self._letters()
        text = self._refused(KEEP, OTHER, code=EXIT_WARNINGS)
        self.assertIn(f'fha find {OTHER}', text)

    def test_accepted_claims_about_different_people(self) -> None:
        self._letters(keeper_people=(THOMAS,), retiree_people=(ETHEL,))
        text = self._refused(KEEP, RETIRE)
        self.assertIn('two different records', text)
        self.assertIn(THOMAS, text)
        self.assertIn(ETHEL, text)

    def test_suggested_claims_do_not_count_as_different_people(self) -> None:
        keeper, retiree = self._letters(keeper_people=(THOMAS,), retiree_people=(ETHEL,))
        retiree.write_text(retiree.read_text(encoding='utf-8')
                           .replace('status: accepted', 'status: suggested'), encoding='utf-8')
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)

    def test_restricted_retiree_into_open_keeper(self) -> None:
        _keeper, retiree = self._letters()
        retiree.write_text(retiree.read_text(encoding='utf-8')
                           .replace('created: 2026-06-10', 'restricted: true\ncreated: 2026-06-10'),
                           encoding='utf-8')
        self.assertIn('restricted', self._refused(KEEP, RETIRE))

    def test_file_carrying_a_third_sources_keyword(self) -> None:
        self._letters()
        page = self.docs / 'letter' / f'aunt-letter-copy-page-2_{RETIRE}.jpg'
        self.kw.by_bytes[page.read_bytes()] = [f'SOURCE: {OTHER}']
        self.assertIn(f'fha find {OTHER}', self._refused(KEEP, RETIRE))

    def test_listed_file_missing_from_disk(self) -> None:
        self._letters()
        (self.docs / 'letter' / f'aunt-letter-copy-page-2_{RETIRE}.jpg').unlink()
        self.assertIn('fha reconcile', self._refused(KEEP, RETIRE))

    def test_claim_on_both_records(self) -> None:
        _keeper, retiree = self._letters()
        retiree.write_text(retiree.read_text(encoding='utf-8')
                           .replace('c-6f7g8h9jka', 'c-1a2b3c4d5e'), encoding='utf-8')
        self.assertIn('on both records', self._refused(KEEP, RETIRE))


class StaysHomeTests(MergeTestCase):
    """Nora Pryor was set aside, and MANIFEST.md in her folder lists the scans
    that stay off the family site for her. It goes by their paths, so a merge
    that moves or renames one writes its line anew."""

    PAGE, OWN = f'aunt-letter-copy-page-2_{RETIRE}.jpg', f'letter-from-aunt_{KEEP}.pdf'

    def setUp(self) -> None:
        super().setUp()
        self._letters()
        self.manifest = self.archive / 'set-aside' / '2026-12-14_pryor' / 'MANIFEST.md'
        self.manifest.parent.mkdir(parents=True)
        self.manifest.write_text(set_aside_manifest_block(
            '2026-12-14', 'No family of ours', 'fha set-aside p-wrpdnf9nhn', [{'id': 'p-wrpdnf9nhn'}],
            extra={'photos_held': [f'documents/letter/{self.PAGE}', f'documents/letter/{self.OWN}',
                                   'photos/1880/picnic.jpg']}), encoding='utf-8')

    def test_the_list_gets_the_new_paths(self) -> None:
        before, text = self._snapshot(), self.manifest.read_text(encoding='utf-8')
        says = '  write the new path on the list of photos that stay home in set-aside/2026-12-14_pryor/MANIFEST.md\n'
        rc, out, err = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual((rc, out.count(says)), (EXIT_CLEAN, 1), out + err)
        self.assertEqual(self._snapshot(), before)
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual((rc, out.count(says)), (EXIT_CLEAN, 1), out + err)
        here = f'documents/letter/letter-from-aunt_{KEEP}'
        self.assertEqual(self.manifest.read_text(encoding='utf-8'), text.replace(
            f'- documents/letter/{self.PAGE}\n', f'- {here}/aunt-letter-copy-page-2_{KEEP}.jpg\n').replace(
            f'- documents/letter/{self.OWN}\n', f'- {here}/{self.OWN}\n'))

    def test_a_merge_that_fails_puts_the_list_back(self) -> None:
        before = self._snapshot()['files']
        with mock.patch.object(Path, 'unlink', side_effect=PermissionError('open in another program')):
            rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_FAILURE, out + err)
        self.assertEqual(self._snapshot()['files'], before)


class RollbackTests(MergeTestCase):
    """A failure part-way puts everything back."""

    def test_keyword_write_failure_on_a_later_file_rolls_back(self) -> None:
        self._letters()
        before = self._snapshot()
        # The page's keyword write fails after the first file was already
        # renamed and keyworded.
        self.kw.fail_on.add(f'aunt-letter-copy-page-2_{KEEP}.jpg')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_FAILURE, out + err)
        self.assertIn('everything was put back', err)
        # The keeper's own folder, made for the merge, is gone again.
        self.assertFalse((self.docs / 'letter' / f'letter-from-aunt_{KEEP}').exists())
        # The first file's keyword write was undone byte for byte, so its
        # old keywords are back with its old name.
        self.assertEqual(self._snapshot()['files'], before['files'])
        self.assertEqual(self.kw.of(self.docs / 'letter' / f'aunt-letter-copy_{RETIRE}.pdf'),
                         [f'SOURCE: {RETIRE}', 'Margaret Hartley'])
        self.assertEqual(self.kw.writes, [f'aunt-letter-copy-b_{KEEP}.pdf'])

    def test_record_write_failure_rolls_back_the_renames(self) -> None:
        self._letters()
        before = self._snapshot()
        real = source.write_text_exact_atomic

        def failing(path, text):
            if Path(path).name.startswith('letter-from-aunt_'):
                raise OSError('simulated disk full')
            return real(path, text)
        source.write_text_exact_atomic = failing

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_FAILURE, out + err)
        self.assertIn('simulated disk full', err)
        self.assertEqual(self._snapshot()['files'], before['files'])

    def test_retiree_removal_failure_restores_the_keeper(self) -> None:
        _keeper, retiree = self._letters()
        before = self._snapshot()
        real_unlink = Path.unlink

        def failing_unlink(self_path, *a, **k):
            if self_path == retiree:
                raise PermissionError('simulated: file is open in another program')
            return real_unlink(self_path, *a, **k)
        Path.unlink = failing_unlink
        try:
            rc, out, err = self._run(KEEP, RETIRE)
        finally:
            Path.unlink = real_unlink

        self.assertEqual(rc, EXIT_FAILURE, out + err)
        self.assertEqual(self._snapshot()['files'], before['files'])

    def test_ctrl_c_part_way_puts_everything_back(self) -> None:
        # Stopped between two files, a merge would leave some files named for
        # one source and some for the other; it is undone, then Ctrl+C goes on.
        _keeper, retiree = self._letters()
        before = self._snapshot()
        real = self.kw.write
        calls = {'n': 0}

        def write(path, **kw):
            calls['n'] += 1
            if calls['n'] == 2:
                raise KeyboardInterrupt
            return real(path, **kw)
        source._merge_write_keywords = write

        with self.assertRaises(KeyboardInterrupt):
            self._run(KEEP, RETIRE)

        self.assertEqual(self._snapshot()['files'], before['files'])
        self.assertTrue(retiree.exists())

    def test_ctrl_c_with_an_undo_that_fails_says_what_was_left(self) -> None:
        self._letters()
        real = self.kw.write
        calls = {'n': 0}

        def write(path, **kw):
            calls['n'] += 1
            if calls['n'] == 2:
                raise KeyboardInterrupt
            return real(path, **kw)

        def locked(_copy, _path):
            raise PermissionError(13, 'the file is open in another program')
        source._merge_write_keywords = write
        saved = source.restore_undo_copy
        source.restore_undo_copy = locked
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    source._standalone_main(['merge', KEEP, RETIRE, '--root', str(self.archive)])
        finally:
            source.restore_undo_copy = saved
        text = err.getvalue()
        self.assertIn('could not finish', text)
        self.assertIn('use the `fha undo` command below', text)
        self.assertIn('original bytes are kept at', text)
        self.assertIn('fha doctor', text)

    def test_an_undo_that_fails_names_the_file_as_it_is_now_called(self) -> None:
        # The bytes could not be put back, but the rename back did run: the
        # owner must be sent to the name the file has now, not the merge name.
        self._letters()
        self.kw.fail_on.add(f'aunt-letter-copy-page-2_{KEEP}.jpg')

        def locked(_copy, _path):
            raise PermissionError(13, 'the file is open in another program')
        saved = source.restore_undo_copy
        source.restore_undo_copy = locked
        try:
            rc, out, err = self._run(KEEP, RETIRE)
        finally:
            source.restore_undo_copy = saved

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertTrue((self.docs / 'letter' / f'aunt-letter-copy_{RETIRE}.pdf').is_file())
        self.assertIn(f'original bytes of aunt-letter-copy_{RETIRE}.pdf', err)
        self.assertNotIn(f'aunt-letter-copy-b_{KEEP}.pdf', err)
        self.assertIn('original bytes are kept at', err)

    def test_a_failed_run_never_says_it_merged(self) -> None:
        self._letters()
        self.kw.fail_on.add(f'aunt-letter-copy-page-2_{KEEP}.jpg')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_FAILURE)
        self.assertNotIn('Merged ', out + err)
        self.assertNotIn('renamed', out)
        self.assertIn('will', out)

    def test_a_good_run_says_it_merged_after_the_plan(self) -> None:
        self._letters()
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertLess(out.index('The merge will:'), out.index('Merged '))


class PrivacyMarkerTests(MergeTestCase):
    """The keeper must keep the retiree's files at least as private as it did."""

    def _set(self, path: Path, old: str, new: str) -> None:
        path.write_text(path.read_text(encoding='utf-8').replace(old, new, 1),
                        encoding='utf-8')

    def _refused(self) -> str:
        before = self._snapshot()
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_ERRORS, out + err)
        rc2, _out2, err2 = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual((rc2, err2), (rc, err))
        self.assertEqual(self._snapshot(), before)
        return err

    def test_dna_retiree_into_plain_restricted_keeper(self) -> None:
        keeper, retiree = self._letters()
        self._set(keeper, 'created:', 'restricted: true\ncreated:')
        self._set(retiree, 'created:', 'restricted: dna\ncreated:')
        self.assertIn('restricted: dna', self._refused())

    def test_by_request_retiree_into_plain_restricted_keeper(self) -> None:
        keeper, retiree = self._letters()
        self._set(keeper, 'created:', 'restricted: true\ncreated:')
        self._set(retiree, 'created:', 'restricted: by-request\ncreated:')
        self.assertIn('restricted: by-request', self._refused())

    def test_dna_source_type_without_a_restricted_line(self) -> None:
        _keeper, retiree = self._letters()
        self._set(retiree, 'source_type: letter', 'source_type: dna')
        self.assertIn('source_type: dna', self._refused())

    def _named(self, verb: str) -> str:
        """Run the `fha source` command of this verb the refusal names, then
        the merge, which goes ahead. Returns the command."""
        found = re.search(rf'`{re.escape(fha_launcher())} (source {verb} [^`]+)`', self._refused())
        self.assertIsNotNone(found)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = source._standalone_main([*shlex.split(found.group(1))[1:],
                                          '--root', str(self.archive)])
        self.assertEqual(rc, EXIT_CLEAN)
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        return found.group(1)

    def test_a_letter_merges_with_a_dna_record_once_it_is_filed_as_one(self) -> None:
        # The DNA record is an old one, with no `restricted:` line of its own.
        keeper, retiree = self._letters()
        self._set(retiree, 'source_type: letter', 'source_type: dna')
        self.assertEqual(self._named('set'), f'source set {KEEP} --type dna')
        meta = read_record(self.archive / 'sources' / 'dna' / keeper.name)['meta']
        self.assertEqual((meta['source_type'], meta['restricted']), ('dna', 'dna'))

    def test_a_letter_merges_with_a_restricted_one_once_it_is_restricted(self) -> None:
        keeper, retiree = self._letters()
        self._set(retiree, 'created:', 'restricted: true\ncreated:')
        self.assertEqual(self._named('restrict'), f'source restrict {KEEP}')
        self.assertIn(read_record(keeper)['meta']['restricted'], (True, 'true'))

    def test_a_letter_kept_by_request_stays_so_when_it_is_filed_as_dna(self) -> None:
        keeper, retiree = self._letters()
        self._set(keeper, 'created:', 'restricted: by-request\ncreated:')
        self._set(retiree, 'source_type: letter', 'source_type: dna\nrestricted: by-request')
        self.assertEqual(self._named('set'), f'source set {KEEP} --type dna')
        meta = read_record(self.archive / 'sources' / 'dna' / keeper.name)['meta']
        self.assertEqual((meta['source_type'], meta['restricted']), ('dna', 'by-request'))

    def test_a_command_that_would_not_make_them_agree_is_not_named(self) -> None:
        # Filing it as DNA leaves `by-request` on the first, and changes
        # nothing on the second, which is DNA already.
        keeper, retiree = self._letters()
        self._set(retiree, 'source_type: letter', 'source_type: dna\nrestricted: dna')
        plain = keeper.read_text(encoding='utf-8')
        for mine in ('source_type: letter\nrestricted: by-request', 'source_type: dna\nrestricted: true'):
            with self.subTest(mine):
                keeper.write_text(plain.replace('source_type: letter', mine, 1), encoding='utf-8')
                err = self._refused()
                self.assertNotIn(' source ', err)
                self.assertIn(f'write the same lines in {keeper.name} and {retiree.name}', err)

    def test_not_for_publication_retiree(self) -> None:
        _keeper, retiree = self._letters()
        self._set(retiree, 'created:', 'rights:\n  publication_ok: false\ncreated:')
        self.assertIn('publication_ok', self._refused())

    def test_a_stricter_keeper_is_refused_without_advice_to_weaken_it(self) -> None:
        # Keeper `dna`, retiree `true`: the advice must not be "add
        # `restricted: true` to the keeper", which would replace `dna`.
        keeper, retiree = self._letters()
        self._set(keeper, 'created:', 'restricted: dna\ncreated:')
        self._set(retiree, 'created:', 'restricted: true\ncreated:')
        err = self._refused()
        self.assertIn('protected differently', err)
        self.assertIn('`restricted: dna`', err)
        self.assertIn('`restricted: true`', err)
        self.assertNotIn('Add `', err)
        self.assertNotIn('source restrict', err)

    def test_an_unmarked_retiree_takes_the_keepers_protection(self) -> None:
        keeper, _retiree = self._letters()
        self._set(keeper, 'created:', 'restricted: by-request\ncreated:')
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(read_record(keeper)['meta']['restricted'], 'by-request')

    def test_same_markers_on_both_merge(self) -> None:
        keeper, retiree = self._letters()
        self._set(keeper, 'created:', 'restricted: dna\ncreated:')
        self._set(retiree, 'created:', 'restricted: dna\ncreated:')
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)


class FileIdentityTests(MergeTestCase):
    """One file spelled two ways is still one file."""

    def test_a_document_both_list_in_other_capitals_stays_as_the_keeper_has_it(self) -> None:
        if os.path.normcase('A') == os.path.normcase('a'):
            spelled = f'documents/letter/Letter-from-aunt_{KEEP}.pdf'
        else:
            spelled = f'documents/letter/./letter-from-aunt_{KEEP}.pdf'
        keeper, retiree = self._letters()
        mine = read_record(keeper)['meta']['files'][0]
        retiree.write_text(retiree.read_text(encoding='utf-8').replace(
            'files:\n', f'files:\n  - file: {spelled}\n    role: copy\n', 1), encoding='utf-8')
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn(f'leave {spelled} where it is, name unchanged (both records list it)', out)
        files = read_record(keeper)['meta']['files']
        self.assertEqual(files[0], mine)
        # The three files only the other record had, beside it.
        self.assertEqual([f['file'] for f in files[1:]], [
            f'documents/letter/{name}' for name in (
                f'aunt-letter-copy-b_{KEEP}.pdf', f'aunt-letter-copy-page-2_{KEEP}.jpg',
                f'aunt-letter-copy-transcript_{KEEP}.md')])
        for f in files:
            self.assertTrue((self.docs / str(f['file']).removeprefix('documents/')).is_file(), f)
        self.assertIn(f'- {spelled}: {{role: copy}}\n', keeper.read_text(encoding='utf-8'))

    def test_one_file_listed_twice_on_the_retiree_refuses_in_the_dry_run_too(self) -> None:
        if os.path.normcase('A') == os.path.normcase('a'):
            spelled = f'documents/letter/Aunt-letter-copy-page-2_{RETIRE}.jpg'
        else:
            spelled = f'documents/letter/./aunt-letter-copy-page-2_{RETIRE}.jpg'
        _keeper, retiree = self._letters()
        retiree.write_text(retiree.read_text(encoding='utf-8').replace(
            'files:\n', f'files:\n  - file: {spelled}\n    role: page-2\n', 1), encoding='utf-8')
        before = self._snapshot()
        rc, _out, err = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('same file twice', err)
        rc, _out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertEqual(self._snapshot(), before)

    def test_a_retiree_file_already_named_for_the_keeper_gets_the_id_once(self) -> None:
        _keeper, retiree = self._letters()
        odd = self._put(self.docs / 'letter' / f'stray-scan_{KEEP}.tif', b'II* stray')
        retiree.write_text(retiree.read_text(encoding='utf-8').replace(
            'files:\n', f'files:\n  - file: documents/letter/{odd.name}\n    role: page-3\n', 1),
            encoding='utf-8')
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        names = [p.name for p in (self.docs / 'letter').rglob('*')]
        self.assertFalse([n for n in names if n.lower().count(KEEP) > 1], names)


class HandWrittenTextTests(MergeTestCase):
    """Nothing a person wrote on the retiree is lost or let out."""

    def test_frontmatter_comments_and_own_blockquote_are_kept(self) -> None:
        keeper, retiree = self._letters()
        text = retiree.read_text(encoding='utf-8')
        text = text.replace('repository: family collection',
                            'repository: family collection   # original in the cedar chest', 1)
        text = text.replace('created:', '# Cousin Ruth has the second page\ncreated:', 1)
        text = text.replace('## Claims', '> Written the week after the funeral.\n\n## Claims', 1)
        retiree.write_text(text, encoding='utf-8')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        body = keeper.read_text(encoding='utf-8')
        for kept in ('original in the cedar chest', 'Cousin Ruth has the second page',
                     'Written the week after the funeral.'):
            self.assertIn(kept, body)
        # The scaffold's purpose block is not copied a second time.
        self.assertEqual(body.count("This source's record"), 1)

    def test_a_quotation_typed_under_the_notice_is_kept(self) -> None:
        from _lib import SOURCE_PURPOSE_BLOCK
        keeper, retiree = self._letters()
        head = retiree.read_text(encoding='utf-8')
        head, claims = head.split('## Claims', 1)
        front = head[:head.index('---', 3) + 3]
        retiree.write_text(
            f'{front}\n\n{SOURCE_PURPOSE_BLOCK}\n> Written the week after the funeral.\n\n'
            f'## Claims{claims}', encoding='utf-8')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        body = keeper.read_text(encoding='utf-8')
        self.assertIn('> Written the week after the funeral.', body)
        self.assertEqual(body.count("This source's record"), 1)

    def test_a_private_fence_across_a_heading_stays_whole(self) -> None:
        secret = 'Uncle Fred was not her father; the family never spoke of it.'
        keeper, retiree = self._letters()
        keeper.write_text(keeper.read_text(encoding='utf-8').replace(
            '## Notes', '## Stories\nThe move west in 1871.\n\n## Notes', 1), encoding='utf-8')
        text = retiree.read_text(encoding='utf-8')
        text = text.replace('\n## Stories\nThe letter mentions the move west.\n', '')
        text = text.replace('## Notes', f'<!-- private -->\n## Stories\n{secret}\n'
                                        '<!-- /private -->\n\n## Notes', 1)
        retiree.write_text(text, encoding='utf-8')
        self.assertNotIn(secret, apply_private_fence(text, drop=True))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        after = keeper.read_text(encoding='utf-8')
        self.assertIn(secret, after)
        shared = apply_private_fence(after, drop=True)
        self.assertNotIn(secret, shared)
        self.assertIn('Kept in the blue box.', shared)
        self.assertIn('The move west in 1871.', shared)

    def test_notes_after_a_lifted_fence_stay_visible(self) -> None:
        # The lifted fence must not start a section of its own: the retiree's
        # ordinary notes and a later `fha source note` land after its closer.
        keeper, retiree = self._letters()
        keeper.write_text(keeper.read_text(encoding='utf-8').replace(
            '## Notes', '## Stories\nThe move west in 1871.\n\n## Notes', 1), encoding='utf-8')
        text = retiree.read_text(encoding='utf-8')
        text = text.replace('\n## Stories\nThe letter mentions the move west.\n', '')
        text = text.replace('## Notes', '<!-- private -->\n## Stories\nA family secret.\n'
                                        '<!-- /private -->\n\n## Notes', 1)
        retiree.write_text(text, encoding='utf-8')

        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        out2, err2 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
            rc2 = source._standalone_main(['note', KEEP, '--text', 'A later note.',
                                           '--root', str(self.archive)])
        self.assertEqual(rc2, EXIT_CLEAN, out2.getvalue() + err2.getvalue())

        after = keeper.read_text(encoding='utf-8')
        shared = apply_private_fence(after, drop=True)
        self.assertNotIn('A family secret.', shared)
        self.assertIn('Second scan, better light.', shared)
        self.assertIn('A later note.', shared)
        self.assertEqual(after.count('\n## Stories'), 1)

    def _nested_fence_case(self, block: str) -> None:
        """Merge a retiree whose body ends in `block`, add a note afterwards,
        and check the note shows and every fence in the keeper is closed."""
        keeper, retiree = self._letters()
        text = retiree.read_text(encoding='utf-8')
        text = text.replace('\n## Stories\nThe letter mentions the move west.\n', '')
        retiree.write_text(text[:text.index('## Notes')] + block, encoding='utf-8')

        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            source._standalone_main(['note', KEEP, '--text', 'A later note.',
                                     '--root', str(self.archive)])

        after = keeper.read_text(encoding='utf-8')
        shared = apply_private_fence(after, drop=True)
        self.assertNotIn('Secret', shared)
        self.assertIn('A later note.', shared)
        self.assertIn('Kept in the blue box.', shared)
        self.assertEqual(source._open_fence_depth(after), 0, 'a fence is left open')

    def test_an_unclosed_outer_fence_holding_a_closed_one(self) -> None:
        self._nested_fence_case(
            '<!-- private -->\nSecret A.\n## Stories\nSecret B.\n\n## Notes\nOld note.\n'
            '<!-- private -->example<!-- /private -->\n')

    def test_two_openers_never_closed(self) -> None:
        self._nested_fence_case(
            '<!-- private -->\nSecret A.\n## Stories\n<!-- private -->\nSecret B.\n\n'
            '## Notes\nOld note.\n')

    def test_an_unclosed_fence_does_not_hide_the_keepers_later_text(self) -> None:
        keeper, retiree = self._letters()
        keeper.write_text(keeper.read_text(encoding='utf-8') + '\n## Sources seen\nThe county index.\n',
                          encoding='utf-8')
        retiree.write_text(retiree.read_text(encoding='utf-8').replace(
            'Second scan, better light.', 'Second scan.\n<!-- private -->\nA hunch.'), encoding='utf-8')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        shared = apply_private_fence(keeper.read_text(encoding='utf-8'), drop=True)
        self.assertNotIn('A hunch.', shared)
        self.assertIn('The county index.', shared)


class FilePlacementTests(MergeTestCase):
    """A file that comes over lands in the kept source's folder, keeps its own
    name with the keeper's id, and says what it is (#819).

    The case: a reading of pages 317-318 of the family Bible, filed as its own
    one-file source, merged into the Bible's record, a folder of page images
    whose main file is page 151. Before, the reading was left loose in the
    type folder, named after page 151, with no role."""

    BIBLE = f'hartley-family-bible_{KEEP}'

    def _bible_keeper(self, *, in_folder: bool = True) -> Path:
        """The keeper: the Bible's page images, in its own folder (or one
        loose page, flat in the type folder)."""
        (self.archive / 'sources' / 'book').mkdir(exist_ok=True)
        if in_folder:
            where = self.docs / 'book' / self.BIBLE
            self._put(where / f'hartley-family-bible-p151_{KEEP}.jpg', b'\xff\xd8 p151',
                      [f'SOURCE: {KEEP}'])
            self._put(where / f'hartley-family-bible-p152_{KEEP}.jpg', b'\xff\xd8 p152',
                      [f'SOURCE: {KEEP}'])
            files = [f'  - file: documents/book/{self.BIBLE}/hartley-family-bible-p151_{KEEP}.jpg',
                     '    is_primary: true',
                     f'  - file: documents/book/{self.BIBLE}/hartley-family-bible-p152_{KEEP}.jpg',
                     '    role: page-152']
        else:
            self._put(self.docs / 'book' / f'hartley-family-bible_{KEEP}.jpg', b'\xff\xd8 p151',
                      [f'SOURCE: {KEEP}'])
            files = [f'  - file: documents/book/hartley-family-bible_{KEEP}.jpg',
                     '    is_primary: true']
        return self._write(f'sources/book/{self.BIBLE}.md', _record(
            KEEP, title='Hartley family Bible', citation='Hartley family Bible.',
            files=files, claims=[], people=[THOMAS], source_type='book'))

    def _reading_retiree(self, *, extra_files: list[str] = ()) -> Path:
        """The retiree: one loose text file, a reading of pages 317-318."""
        self._put(self.docs / 'book' / f'bible-reading-pp317-318_{RETIRE}.md',
                  b'pp. 317-318: Thomas Hartley born ...')
        return self._write(f'sources/book/bible-reading-pp317-318_{RETIRE}.md', _record(
            RETIRE, title='Bible reading pp. 317-318', citation='Hartley family Bible.',
            files=[f'  - file: documents/book/bible-reading-pp317-318_{RETIRE}.md',
                   '    is_primary: true', *extra_files],
            claims=[], people=[THOMAS], source_type='book'))

    def _entry(self, keeper: Path, name: str) -> dict:
        files = read_record(keeper)['meta']['files']
        found = [f for f in files if str(f['file']).endswith('/' + name)]
        self.assertEqual(len(found), 1, [f['file'] for f in files])
        return found[0]

    def test_a_text_reading_lands_in_the_keepers_folder_as_its_transcript(self) -> None:
        keeper = self._bible_keeper()
        retiree = self._reading_retiree()
        folder = self.docs / 'book' / self.BIBLE
        new_name = f'bible-reading-pp317-318-transcript_{KEEP}.md'

        before = self._snapshot()
        rc, out, err = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(self._snapshot(), before)
        # The full new path, and that it leaves the type folder for the
        # keeper's own one.
        self.assertIn(f'documents/book/{self.BIBLE}/{new_name}', out)
        self.assertIn(f'out of documents/book/ into documents/book/{self.BIBLE}/', out)
        self.assertIn('role: transcript', out)

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertFalse(retiree.exists())
        self.assertTrue((folder / new_name).is_file(), sorted(p.name for p in folder.iterdir()))
        self.assertEqual((folder / new_name).read_bytes(), b'pp. 317-318: Thomas Hartley born ...')
        self.assertEqual([p.name for p in (self.docs / 'book').iterdir()], [self.BIBLE])
        entry = self._entry(keeper, new_name)
        self.assertEqual(entry['file'], f'documents/book/{self.BIBLE}/{new_name}')
        self.assertEqual(entry['role'], 'transcript')
        self.assertNotIn('copy', entry)
        self.assertNotIn('is_primary', entry)
        self.assertEqual(entry['original_filename'], f'bible-reading-pp317-318_{RETIRE}.md')
        # Page 151 is still the main file, and nothing of it changed.
        files = read_record(keeper)['meta']['files']
        self.assertEqual(sum(1 for f in files if str(f.get('is_primary')).lower() == 'true'), 1)
        self.assertTrue(str(files[0]['file']).endswith(f'hartley-family-bible-p151_{KEEP}.jpg'))

    def test_a_name_already_taken_takes_the_next_copy_letter(self) -> None:
        keeper = self._bible_keeper()
        self._reading_retiree()
        folder = self.docs / 'book' / self.BIBLE
        taken = self._put(folder / f'bible-reading-pp317-318-transcript_{KEEP}.md',
                          b'somebody else typed this')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        # Nothing is overwritten: the file already there keeps its bytes.
        self.assertEqual(taken.read_bytes(), b'somebody else typed this')
        moved = folder / f'bible-reading-pp317-318-b-transcript_{KEEP}.md'
        self.assertEqual(moved.read_bytes(), b'pp. 317-318: Thomas Hartley born ...')
        entry = self._entry(keeper, moved.name)
        self.assertEqual((entry['role'], entry['copy']), ('transcript', 'b'))

    def test_a_folder_source_into_a_one_file_source(self) -> None:
        # The reverse case: the retiree has its own folder, the keeper is one
        # loose file. The keeper gets a folder, as `fha process --more` gives
        # one, its file moves in, the retiree's files join it, and the
        # retiree's emptied folder goes.
        keeper = self._bible_keeper(in_folder=False)
        old = self.docs / 'book' / f'bible-pages_{RETIRE}'
        self._put(old / f'bible-pages-page-317_{RETIRE}.jpg', b'\xff\xd8 p317', [f'SOURCE: {RETIRE}'])
        self._put(old / f'bible-pages-page-318_{RETIRE}.jpg', b'\xff\xd8 p318', [f'SOURCE: {RETIRE}'])
        self._write(f'sources/book/bible-pages_{RETIRE}.md', _record(
            RETIRE, title='Bible pages 317-318', citation='Hartley family Bible.',
            files=[f'  - file: documents/book/bible-pages_{RETIRE}/bible-pages-page-317_{RETIRE}.jpg',
                   '    role: page-317', '    is_primary: true',
                   f'  - file: documents/book/bible-pages_{RETIRE}/bible-pages-page-318_{RETIRE}.jpg',
                   '    role: page-318'],
            claims=[], people=[THOMAS], source_type='book'))

        rc, out, err = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn(f'make the folder documents/book/{self.BIBLE}/', out)
        self.assertIn(f'remove the folder documents/book/bible-pages_{RETIRE}/', out)

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        folder = self.docs / 'book' / self.BIBLE
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         sorted([f'hartley-family-bible_{KEEP}.jpg',
                                 f'bible-pages-page-317_{KEEP}.jpg',
                                 f'bible-pages-page-318_{KEEP}.jpg']))
        self.assertFalse(old.exists())
        self.assertEqual([p.name for p in (self.docs / 'book').iterdir()], [self.BIBLE])
        meta = read_record(keeper)['meta']
        self.assertEqual(meta['files'][0]['file'],
                         f'documents/book/{self.BIBLE}/hartley-family-bible_{KEEP}.jpg')
        self.assertEqual(self._entry(keeper, f'bible-pages-page-318_{KEEP}.jpg')['role'],
                         'page-318')
        self.assertIn({'from': f'documents/book/hartley-family-bible_{KEEP}.jpg',
                       'to': f'documents/book/{self.BIBLE}/hartley-family-bible_{KEEP}.jpg'},
                      meta['merged_from'][0]['files'])

    def test_both_sources_in_folders(self) -> None:
        keeper = self._bible_keeper()
        old = self.docs / 'book' / f'bible-pages_{RETIRE}'
        self._put(old / f'bible-pages-page-317_{RETIRE}.jpg', b'\xff\xd8 p317', [f'SOURCE: {RETIRE}'])
        self._put(old / f'bible-pages-page-318_{RETIRE}.jpg', b'\xff\xd8 p318', [f'SOURCE: {RETIRE}'])
        self._write(f'sources/book/bible-pages_{RETIRE}.md', _record(
            RETIRE, title='Bible pages 317-318', citation='Hartley family Bible.',
            files=[f'  - file: documents/book/bible-pages_{RETIRE}/bible-pages-page-317_{RETIRE}.jpg',
                   '    role: page-317', '    is_primary: true',
                   f'  - file: documents/book/bible-pages_{RETIRE}/bible-pages-page-318_{RETIRE}.jpg',
                   '    role: page-318'],
            claims=[], people=[THOMAS], source_type='book'))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        folder = self.docs / 'book' / self.BIBLE
        self.assertEqual(len(list(folder.iterdir())), 4)
        self.assertTrue((folder / f'bible-pages-page-317_{KEEP}.jpg').is_file())
        self.assertFalse(old.exists())
        self.assertEqual(self._entry(keeper, f'bible-pages-page-317_{KEEP}.jpg')['role'],
                         'page-317')

    def test_a_file_whose_role_cannot_be_told_is_left_without_one_and_said(self) -> None:
        keeper = self._bible_keeper()
        self._put(self.docs / 'book' / f'bible-reading-extra_{RETIRE}.jpg', b'\xff\xd8 extra',
                  [f'SOURCE: {RETIRE}'])
        self._reading_retiree(extra_files=[
            f'  - file: documents/book/bible-reading-extra_{RETIRE}.jpg'])

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        # No role, and the keeper's main file has none either, so it takes a
        # copy letter: two files never share a name or a (role, copy) pair.
        name = f'bible-reading-extra-b_{KEEP}.jpg'
        self.assertTrue((self.docs / 'book' / self.BIBLE / name).is_file())
        entry = self._entry(keeper, name)
        self.assertNotIn('role', entry)
        # Said, with what to do about it; never asked (tools run unattended).
        self.assertIn(f'documents/book/{self.BIBLE}/{name} comes over with no role:', out + err)
        self.assertIn(f'under its file: entry in {self.BIBLE}.md', out + err)

    def test_a_file_in_a_folder_the_owner_made_stays_there(self) -> None:
        keeper = self._bible_keeper()
        own = self.docs / 'book' / 'from cousin ruth'
        self._put(own / f'bible-reading-pp317-318_{RETIRE}.md', b'typed by Ruth')
        self._write(f'sources/book/bible-reading-pp317-318_{RETIRE}.md', _record(
            RETIRE, title='Bible reading', citation='Hartley family Bible.',
            files=[f'  - file: documents/book/from cousin ruth/bible-reading-pp317-318_{RETIRE}.md',
                   '    is_primary: true'],
            claims=[], people=[THOMAS], source_type='book'))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertTrue((own / f'bible-reading-pp317-318-transcript_{KEEP}.md').is_file())
        self.assertEqual(self._entry(keeper, f'bible-reading-pp317-318-transcript_{KEEP}.md')
                         ['role'], 'transcript')

    def test_a_file_another_record_lists_keeps_its_name_and_place(self) -> None:
        # Moving or renaming it would leave that other record pointing at
        # nothing (SPEC §12.1: a shared file belongs to none of them alone).
        keeper = self._bible_keeper()
        self._reading_retiree()
        shared = f'documents/book/bible-reading-pp317-318_{RETIRE}.md'
        self._write(f'sources/book/family-register_{OTHER}.md', _record(
            OTHER, title='Family register', citation='Hartley family Bible.',
            files=[f'  - file: {shared}', '    role: transcript'],
            claims=[], people=[THOMAS], source_type='book'))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertTrue((self.docs / 'book' / f'bible-reading-pp317-318_{RETIRE}.md').is_file())
        self.assertIn('another record lists it too', out)
        self.assertEqual(self._entry(keeper, f'bible-reading-pp317-318_{RETIRE}.md')['role'],
                         'transcript')

    def _one_file_retiree(self, name: str, data: bytes, keywords=None) -> None:
        """A retired source whose one file, `name`, is its main file with no role."""
        self._put(self.docs / 'book' / name, data, keywords)
        self._write(f'sources/book/other-reading_{RETIRE}.md', _record(
            RETIRE, title='Another capture', citation='Hartley family Bible.',
            files=[f'  - file: documents/book/{name}', '    is_primary: true'],
            claims=[], people=[THOMAS], source_type='book'))

    def test_a_different_page_as_the_main_file_is_flagged(self) -> None:
        # Page 317 with no role comes over as copy b of the main file, which
        # reads as a second scan of page 151; the owner is told how to fix it.
        keeper = self._bible_keeper()
        self._one_file_retiree(f'bible-p317_{RETIRE}.jpg', b'\xff\xd8 p317',
                               [f'SOURCE: {RETIRE}'])

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        name = f'bible-p317-b_{KEEP}.jpg'
        entry = self._entry(keeper, name)
        self.assertEqual(entry['copy'], 'b')
        self.assertNotIn('role', entry)
        text = out + err
        self.assertIn(f'documents/book/{self.BIBLE}/{name} comes over as another copy of '
                      'the main file', text)
        self.assertIn('another page', text)
        self.assertIn(f'under its file: entry in {self.BIBLE}.md', text)

    def test_text_beside_a_spreadsheet_is_not_called_a_transcript(self) -> None:
        (self.archive / 'sources' / 'book').mkdir(exist_ok=True)
        self._put(self.docs / 'book' / f'hartley-accounts_{KEEP}.xlsx', b'PK sheet')
        keeper = self._write(f'sources/book/hartley-accounts_{KEEP}.md', _record(
            KEEP, title='Hartley accounts', citation='Accounts.',
            files=[f'  - file: documents/book/hartley-accounts_{KEEP}.xlsx',
                   '    is_primary: true'],
            claims=[], people=[THOMAS], source_type='book'))
        self._one_file_retiree(f'research-notes_{RETIRE}.txt', b'notes')

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        files = read_record(keeper)['meta']['files']
        self.assertNotIn('transcript', [f.get('role') for f in files])

    def test_a_transcript_line_says_how_to_correct_it(self) -> None:
        self._bible_keeper()
        self._reading_retiree()
        rc, out, err = self._run(KEEP, RETIRE, '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn(f'if it is not a transcript, change its role: in {self.BIBLE}.md', out)

    def test_a_file_named_only_by_its_role_takes_the_keepers_name(self) -> None:
        keeper = self._bible_keeper()
        self._put(self.docs / 'book' / f'transcript_{RETIRE}.md', b'words')
        self._write(f'sources/book/other-reading_{RETIRE}.md', _record(
            RETIRE, title='Another capture', citation='Hartley family Bible.',
            files=[f'  - file: documents/book/transcript_{RETIRE}.md', '    role: transcript',
                   '    is_primary: true'],
            claims=[], people=[THOMAS], source_type='book'))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        names = [str(f['file']) for f in read_record(keeper)['meta']['files']]
        self.assertFalse([n for n in names if 'transcript-transcript' in n], names)
        self.assertIn(f'documents/book/{self.BIBLE}/hartley-family-bible-p151-transcript_{KEEP}.md',
                      names)

    def test_a_role_less_photo_gets_no_page_advice(self) -> None:
        keeper_front = self._put(self.photos / '1880' / 'portrait.jpg', b'\xff\xd8 k',
                                 [f'SOURCE: {KEEP}'])
        self._put(self.photos / '1880' / 'portrait-larger.jpg', b'\xff\xd8 r',
                  [f'SOURCE: {RETIRE}'])
        self._put(self.photos / '1880' / 'portrait-other.jpg', b'\xff\xd8 o',
                  [f'SOURCE: {RETIRE}'])
        self._write(f'sources/photos/studio-portrait_{KEEP}.md', _record(
            KEEP, title='Studio portrait', citation='Portrait.',
            files=['  - file: photos/1880/portrait.jpg', '    role: front',
                   '    is_primary: true'], claims=[], people=[THOMAS]))
        self._write(f'sources/photos/larger-portrait_{RETIRE}.md', _record(
            RETIRE, title='Larger portrait', citation='Portrait.',
            files=['  - file: photos/1880/portrait-larger.jpg', '    is_primary: true',
                   '  - file: photos/1880/portrait-other.jpg'],
            claims=[], people=[THOMAS]))
        self.assertTrue(keeper_front.is_file())

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertNotIn('page-2', out + err)
        self.assertNotIn('see the warning below', out + err)

    def test_lint_finds_nothing_new_after_the_merge(self) -> None:
        import lint
        from _lib import load_fha_yaml
        self._bible_keeper()
        self._reading_retiree()

        def codes() -> set[str]:
            findings, _registry = lint._run_lint_core(self.archive, load_fha_yaml(self.archive))
            return {f.code for f in findings}

        before = codes()
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(codes() - before, set())


class OldCodeTests(MergeTestCase):
    """His own pages and questions still name the record that went. Every
    command takes its code for the record that was kept (SPEC §9)."""

    HOME, DEATH = 'c-1a2b3c4d5e', 'c-6f7g8h9jka'

    def join(self, status: str = 'accepted', marker: str = '') -> None:
        """The second letter says when Thomas died, and is folded into the
        first. His page cites it in the summary and in the biography."""
        keeper, retiree = self._letters()
        for path in (keeper, retiree):
            path.write_text(path.read_text(encoding='utf-8').replace(
                'status: accepted', f'status: {status}').replace(
                'created: 2026', f'{marker}created: 2026').replace(
                '  id: c-6f7g8h9jka\n  type: residence\n',
                '  id: c-6f7g8h9jka\n  type: death\n  date: 1912-04-20\n'), encoding='utf-8')
        self._write(f'people/hartley__thomas_edward_{THOMAS}.md', (
            f'---\nid: {THOMAS}\nname: Thomas Edward Hartley\nsex: M\nliving: false\ntier: curated\n---\n\n'
            f'# Thomas Edward Hartley\n\n**Died:** 20 April 1912 [[{RETIRE}]]\n\n## Biography\n'
            f'He wrote home from Fairview, and died on 20 April 1912 [[{RETIRE}]].\n'))
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(self.archive, load_fha_yaml(self.archive))

    def test_a_fact_his_page_cites_by_it_is_not_offered_again(self) -> None:
        self.join()
        with contextlib.redirect_stdout(io.StringIO()):
            views.run_draft_queue(self.archive, person_id=THOMAS)
        [queue] = (self.archive / 'people').glob('*_draft-queue_*.md')
        self.assertIn('All accepted claims are cited in the profile.', queue.read_text(encoding='utf-8'))

    def test_his_summary_line_is_still_backed_by_the_record(self) -> None:
        self.join()
        findings, _registry = lint._run_lint_core(self.archive, load_fha_yaml(self.archive))
        self.assertEqual([f.message for f in findings if f.code == 'W104'], [])

    def test_the_wikitree_text_gives_the_citation_of_the_record_that_was_kept(self) -> None:
        self.join()
        text = wikitree.run_wikitree(self.archive, THOMAS)['text']
        self.assertIn(f'died on 20 April 1912 <ref name="{KEEP}"/>.', text)
        self.assertIn(f'<ref name="{KEEP}">Letter, family collection.</ref>', text)
        self.assertNotIn('not found', text)

    def test_the_wikitree_text_stops_at_a_restricted_record_cited_by_it(self) -> None:
        self.join(marker='restricted: true\n')
        self.assertEqual(wikitree.run_wikitree(self.archive, THOMAS)['status'], 'restricted-sources')

    def test_a_death_an_open_question_doubts_is_not_accepted_with_the_others(self) -> None:
        self.join('suggested')
        (self.archive / 'notes').mkdir()
        self._write('notes/questions.md', (
            '# Open Questions\n\n## Q: Is the Thomas who died in 1912 ours?\n- status: open\n'
            f'- refs: [{THOMAS}, {RETIRE}]\n'))
        result = claim.run_claim_batch(self.archive, claim_ids=[self.HOME, self.DEATH], status='accepted')
        self.assertEqual(result.data['held'], [self.DEATH])


class MergedPersonTests(MergeTestCase):
    """A claim naming a merged person counts for the survivor."""

    def test_a_merged_person_id_is_the_same_person_as_its_survivor(self) -> None:
        old = 'p-bbbbbbbbbb'
        (self.archive / 'people').mkdir(exist_ok=True)
        (self.archive / 'people' / f'hartley__thomas_{THOMAS}.md').write_text(
            f'---\nid: {THOMAS}\nname: Thomas Hartley\n---\n', encoding='utf-8')
        (self.archive / 'people' / f'MERGED-INTO-{THOMAS}__hartley__thos_{old}.md').write_text(
            f'---\nid: {old}\nname: Thos. Hartley\nstatus: merged\nmerged_into: {THOMAS}\n---\n',
            encoding='utf-8')
        self._letters(keeper_people=(THOMAS,), retiree_people=(old,))

        rc, out, err = self._run(KEEP, RETIRE)

        self.assertEqual(rc, EXIT_CLEAN, out + err)


if __name__ == '__main__':
    unittest.main()
