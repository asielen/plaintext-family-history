"""Tests for `fha capture --ingest` (TOOLING_INGESTION §6).

The sweep reads staged bundles (`page.html` + optional `asset.*` + `capture.json`)
and feeds each through `run_capture` wholesale, then parks the bundle in
`.ingested/`. No network, no browser: bundles are built in a temp staging dir
here, reusing the committed capture-samples HTML as the raw `page.html`.

Run: py -3.14 -m pytest tests/test_capture_ingest.py -q
"""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import capture
import index
from _lib import (
    EXIT_CLEAN, EXIT_ERRORS, append_research_log_entry, load_fha_yaml, open_index_db, read_record,
)
from index_equivalence import index_differences, index_is_fresh, index_table_rows

SAMPLES = ROOT / 'tests' / 'fixtures' / 'capture-samples'


def _sample(name: str) -> str:
    return (SAMPLES / f'{name}.html').read_text(encoding='utf-8')


def _make_archive(tmp: Path) -> tuple[Path, dict]:
    archive = tmp / 'archive'
    archive.mkdir()
    (archive / 'fha.yaml').write_text(
        'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
    return archive, load_fha_yaml(archive, strict=True)


def _make_bundle(staging: Path, name: str, *, page_html: str, capture_json: dict,
                 asset: tuple[str, bytes] | None = None) -> Path:
    bundle = staging / name
    bundle.mkdir(parents=True)
    (bundle / 'page.html').write_text(page_html, encoding='utf-8')
    (bundle / 'capture.json').write_text(json.dumps(capture_json), encoding='utf-8')
    if asset is not None:
        (bundle / asset[0]).write_bytes(asset[1])
    return bundle


class IngestTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive, self.config = _make_archive(self.tmp)
        self.staging = self.tmp / 'staging'
        self.staging.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _ingest(self, dry_run=False) -> capture.Result:
        return capture.run_ingest(self.archive, self.config,
                                  staging_dir=str(self.staging), dry_run=dry_run)

    def _stubs(self) -> list[Path]:
        return sorted((self.archive / 'inbox').glob('*.notes.md'))

    def test_the_file_a_capture_marks_as_main_is_the_one_filing_picks(self) -> None:
        # PR #221 audit (F13): a Find a Grave memorial's gravestone, not the
        # family photo that sorts first by name, is the source's main file.
        import argparse
        import process
        bundle = _make_bundle(
            self.staging, 'calvin-memorial', page_html=_sample('findagrave-memorial'),
            capture_json={
                'schema': 2, 'url': 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley',
                'title': 'Calvin George Hartley (1842-1918) - Find a Grave memorial', 'source_type': 'website',
                'assets': [{'file': 'family-1.png', 'role': 'family-1'},
                           {'file': 'grave-1.jpg', 'role': 'grave-1', 'is_primary': True},
                           {'file': 'record-data.json', 'role': 'site-data'}],
            })
        (bundle / 'family-1.png').write_bytes(b'png')
        (bundle / 'grave-1.jpg').write_bytes(b'jpg')
        (bundle / 'record-data.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        folder = next(p for p in (self.archive / 'inbox').iterdir() if p.is_dir())
        notes = (folder / 'notes.md').read_text(encoding='utf-8')
        self.assertIn('  - file: grave-1.jpg\n    role: grave-1\n    is_primary: true\n', notes)
        self.assertEqual(notes.count('is_primary'), 1)
        args = argparse.Namespace(root=str(self.archive), file=str(folder), source_type=None, title=None,
                                  slug=None, source_date=None, more=None, people=None, dry_run=False)
        with mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(process.run_process(args).exit_code, EXIT_CLEAN)
        record = read_record(next((self.archive / 'sources').rglob('*_s-*.md')))
        primary = [f for f in record['meta']['files'] if f.get('is_primary')]
        self.assertEqual(len(primary), 1)
        self.assertIn('grave-1', primary[0]['file'])
        self.assertEqual(primary[0]['role'], 'grave-1')

    def test_a_familysearch_story_keeps_its_words_as_the_main_file(self) -> None:
        words = 'The Barn at Fairview\r\nSe\u00f1or Hartley raised it.\n'.encode('utf-8')
        link = 'https://www.familysearch.org/memories/memory/5550001'
        bundle = _make_bundle(
            self.staging, 'the-barn', page_html=_sample('familysearch-memory-open'),
            capture_json={
                'schema': 2, 'url': link, 'title': 'The barn', 'source_type': 'other', 'recipe_hint': 'familysearch',
                'assets': [{'file': 'page-snapshot.html', 'role': 'webpage'},
                           {'file': 'record.txt', 'role': 'record', 'is_primary': True},
                           {'file': 'record-data.json', 'role': 'site-data'}],
            }, asset=('record.txt', words))
        (bundle / 'page-snapshot.html').write_text('<p>x</p>', encoding='utf-8')
        (bundle / 'record-data.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self._ingest().exit_code, 0)
        kept = [p for p in (self.archive / 'inbox').rglob('*.txt') if p.read_bytes() == words]
        self.assertEqual(len(kept), 1)
        notes = '\n'.join(p.read_text(encoding='utf-8') for p in (self.archive / 'inbox').rglob('*notes.md'))
        self.assertIn(link, notes)
        self.assertIn('The barn', notes)

    def test_a_wikitree_capture_files_its_held_sources_as_source_n_and_keeps_the_id_line(self) -> None:
        # #423: a WikiTree profile's capture files the page text, the scan and
        # the transcription WikiTree holds for its cited sources (`source-N`,
        # never a family photo), the profile's photo (`photo-1`), and its
        # "Cited sources" list into the source's Notes. The WikiTree id line
        # the process-source skill reads is still written.
        import argparse
        import process
        notes = ('WikiTree citation: WikiTree, "Calvin Hartley (Hartley-6084)," '
                 '(https://www.wikitree.com/wiki/Hartley-6084 : last edited 2023-05-26; accessed 2026-11-24).\n\n'
                 '### Cited sources\n\nLinked (open each and check it):\n'
                 '- [ ] Marriage record: image - https://www.wikitree.com/photo/jpg/Hartley-6084-2; saved in this '
                 'source as source-1.jpg ("Hartley-Cole marriage record"), from '
                 'https://www.wikitree.com/photo/jpg/Hartley-6084-2\n\nTo find:\n- [ ] Family letters')
        bundle = _make_bundle(
            self.staging, 'calvin-wikitree', page_html=_sample('wikitree-profile'),
            capture_json={
                'schema': 2, 'url': 'https://www.wikitree.com/wiki/Hartley-6084',
                'title': 'Calvin Hartley (Hartley-6084) - WikiTree profile', 'source_type': 'website',
                'source_class': 'derivative', 'repository': 'WikiTree', 'recipe_hint': 'wikitree',
                'people': ['Calvin Hartley'], 'notes': notes,
                'citation': 'WikiTree, "Calvin Hartley (Hartley-6084)," (https://www.wikitree.com/wiki/Hartley-6084 '
                            ': last edited 2023-05-26; accessed 2026-11-24).',
                'assets': [{'file': 'page.md', 'role': 'transcript', 'is_primary': True},
                           {'file': 'source-1.jpg', 'role': 'source-1'},
                           {'file': 'source-2.md', 'role': 'source-2'},
                           {'file': 'photo-1.jpg', 'role': 'photo-1'},
                           {'file': 'record-data.json', 'role': 'site-data'}],
            })
        (bundle / 'page.md').write_text('# Calvin Hartley (WikiTree Hartley-6084)\n\nBorn 1842.\n', encoding='utf-8')
        (bundle / 'source-1.jpg').write_bytes(b'\xff\xd8\xff\xe0 marriage record scan')
        (bundle / 'source-2.md').write_text('# Hartley Family Bible\n\nCalvin Hartley born 12 March 1842\n',
                                            encoding='utf-8')
        (bundle / 'photo-1.jpg').write_bytes(b'\xff\xd8\xff\xe0 portrait')
        (bundle / 'record-data.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        folder = next(p for p in (self.archive / 'inbox').iterdir() if p.is_dir())
        args = argparse.Namespace(root=str(self.archive), file=str(folder), source_type=None, title=None,
                                  slug=None, source_date=None, more=None, people=None, dry_run=False)
        with mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(process.run_process(args).exit_code, EXIT_CLEAN)
        record_path = next((self.archive / 'sources').rglob('*_s-*.md'))
        record = read_record(record_path)
        files = {f['role']: f for f in record['meta']['files']}
        self.assertEqual(set(files), {'transcript', 'source-1', 'source-2', 'photo-1', 'site-data'})
        self.assertTrue(files['transcript'].get('is_primary'))
        self.assertTrue(files['source-1']['file'].endswith('.jpg'))
        self.assertTrue(files['source-2']['file'].endswith('.md'))
        for entry in files.values():
            self.assertTrue((self.archive / entry['file']).is_file(), entry['file'])
        self.assertEqual(record['meta']['source_class'], 'derivative')
        text = record_path.read_text(encoding='utf-8')
        self.assertIn('### Cited sources', text)
        self.assertIn('saved in this source as source-1.jpg', text)
        self.assertIn('Site id of the person this page is about (Calvin Hartley): wikitree: Hartley-6084', text)

    # ── a neighbouring film image added to the source he already has ────────

    def _film_bundle(self, name: str, number: int, *, attach_to=None) -> Path:
        """A bare FamilySearch film image capture, as the add-on stages it."""
        ark = f'https://www.familysearch.org/ark:/61903/3:1:HRT1-FLM{number}'
        cap = {'schema': 2, 'url': ark, 'title': f'Deeds, 1785-1851, image {number}',
               'source_type': 'land-record', 'repository': 'FamilySearch',
               'citation': f'"Deeds, 1785-1851," images, FamilySearch ({ark}); image {number} of 689.',
               'notes': f'FamilySearch citation: image {number} of the deed film.',
               'assets': [{'file': 'record.jpg', 'role': 'record'},
                          {'file': 'record-data.json', 'role': 'site-data'}]}
        if attach_to is not None:
            cap['attach_to'] = attach_to
        bundle = _make_bundle(self.staging, name, page_html=_sample('familysearch-film-image'),
                              capture_json=cap)
        (bundle / 'record.jpg').write_bytes(b'jpg %d' % number)
        (bundle / 'record-data.json').write_text(json.dumps(
            {'image': {'imageId': f'HRT1-FLM{number}', 'dgs': '8000011', 'imageNumber': number}}),
            encoding='utf-8')
        return bundle

    def _process_inbox_folder(self) -> None:
        import argparse
        import process
        folder = next(p for p in (self.archive / 'inbox').iterdir()
                      if p.is_dir() and (p / 'notes.md').is_file())
        args = argparse.Namespace(root=str(self.archive), file=str(folder), source_type=None, title=None,
                                  slug=None, source_date=None, more=None, people=None, dry_run=False)
        with mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(process.run_process(args).exit_code, EXIT_CLEAN)

    def test_a_neighbouring_film_image_he_said_yes_to_joins_the_source_he_has(self) -> None:
        # He captured image 11 of a deed film and filed it; the deed runs onto
        # image 12, and when he captured that the panel asked "add this image
        # to it?" and he said yes. Ingest and processing put image 12 into the
        # same source: one deed, one source.
        self._film_bundle('deed-image-11', 11)
        self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        self._process_inbox_folder()
        first = next((self.archive / 'sources').rglob('*_s-*.md'))
        sid = read_record(first)['meta']['id']

        self._film_bundle('deed-image-12', 12, attach_to=sid.upper())
        self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        folder = next(p for p in (self.archive / 'inbox').iterdir() if (p / 'notes.md').is_file())
        self.assertIn(f'attach_to: {sid}', (folder / 'notes.md').read_text(encoding='utf-8'))
        self._process_inbox_folder()

        self.assertEqual(list((self.archive / 'sources').rglob('*_s-*.md')), [first], 'no second source')
        files = read_record(first)['meta']['files']
        self.assertEqual(len(files), 4)
        self.assertEqual(len([f for f in files if f.get('is_primary')]), 1)
        self.assertIn('image-11', next(f for f in files if f.get('is_primary'))['file'])
        added = [f for f in files if 'image-12' in f['file']]
        self.assertEqual(sorted(f['role'] for f in added), ['record', 'site-data'])
        for f in added:
            self.assertTrue(f['file'].endswith(f'_{sid}' + Path(f['file']).suffix), f)
        self.assertIn('image 12 of the deed film', first.read_text(encoding='utf-8'))

    def test_no_answer_files_the_neighbouring_image_as_a_new_source_as_before(self) -> None:
        self._film_bundle('deed-image-12', 12)
        self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        folder = next(p for p in (self.archive / 'inbox').iterdir() if p.is_dir())
        self.assertNotIn('attach_to', (folder / 'notes.md').read_text(encoding='utf-8'))

    def test_an_attach_to_of_none_reaches_the_notes_so_it_is_filed_by_itself(self) -> None:
        self._film_bundle('deed-image-12', 12, attach_to='none')
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        folder = next(p for p in (self.archive / 'inbox').iterdir() if p.is_dir())
        self.assertIn('attach_to: none\n', (folder / 'notes.md').read_text(encoding='utf-8'))
        self.assertNotIn('attach', err.getvalue())
        self._process_inbox_folder()

    def test_an_attach_to_that_is_not_a_source_id_is_dropped_with_a_warning(self) -> None:
        # Whatever the add-on sent, filing it as a new source is the safe answer.
        self._film_bundle('deed-image-12', 12, attach_to='the deed before')
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            self.assertEqual(self._ingest().exit_code, EXIT_CLEAN)
        folder = next(p for p in (self.archive / 'inbox').iterdir() if p.is_dir())
        self.assertNotIn('attach_to', (folder / 'notes.md').read_text(encoding='utf-8'))
        self.assertIn('new source', err.getvalue())

    def test_an_older_primary_role_is_written_as_the_main_file_mark(self) -> None:
        # SPEC §14: `is_primary: true` alone marks the main file; a capture
        # whose asset came in as role `primary` never writes `role: primary`.
        result = capture.RecipeResult(title='A page', source_type='website')
        notes = capture._render_bundle_notes(
            result, accessed='2026-11-16',
            assets=[('page.png', 'primary'), ('page-data.json', 'site-data')])
        self.assertNotIn('role: primary', notes)
        self.assertIn('  - file: page.png\n    is_primary: true\n', notes)
        self.assertEqual(notes.count('is_primary'), 1)

    def test_a_main_file_mark_on_a_file_not_in_the_bundle_is_ignored(self) -> None:
        self.assertIsNone(capture._bundle_primary(
            {'assets': [{'file': 'grave-1.jpg', 'is_primary': True}]}, [(Path('family-1.png'), 'family-1')]))
        self.assertIsNone(capture._bundle_primary({'assets': [{'file': 'grave-1.jpg', 'is_primary': 'yes'}]},
                                                  [(Path('grave-1.jpg'), 'grave-1')]))

    def _two_clean_bundles(self) -> None:
        _make_bundle(
            self.staging, 'census-20260624',
            page_html=_sample('ancestry'),
            capture_json={'url': 'https://www.ancestry.com/rec/1',
                          'accessed': '2026-06-24',
                          'asset_mode': 'manual', 'asset_file': 'asset.jpg',
                          'people': ['Thomas Hartley', 'Margaret Hartley'],
                          'notes': 'The household I was looking for.'},
            asset=('asset.jpg', b'\xff\xd8\xff\xe0 fake jpeg'))
        _make_bundle(
            self.staging, 'obit-20260624',
            page_html=_sample('findagrave'),
            capture_json={'url': 'https://www.findagrave.com/memorial/1',
                          'accessed': '2026-06-24',
                          'asset_mode': 'singlefile', 'asset_file': 'asset.html'},
            asset=('asset.html', b'<html>inlined snapshot</html>'))

    # ── core sweep ──────────────────────────────────────────────────────────────

    def test_clean_sweep_files_stubs_and_parks_bundles(self) -> None:
        self._two_clean_bundles()
        res = self._ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertEqual(res.data['ingested'], 2)

        stubs = self._stubs()
        self.assertEqual(len(stubs), 2)
        for stub in stubs:
            self.assertEqual(read_record(stub)['parse_errors'], [])

        # Assets copied alongside their stubs.
        assets = [p for p in (self.archive / 'inbox').iterdir()
                  if p.suffix in ('.jpg', '.html')]
        self.assertEqual(len(assets), 2)

        # Bundles parked, not deleted; none left in the staging root.
        parked = sorted((self.staging / '.ingested').iterdir())
        self.assertEqual([p.name for p in parked], ['census-20260624', 'obit-20260624'])
        self.assertEqual(capture._iter_bundles(self.staging), [])

    def test_capture_json_overrides_win(self) -> None:
        self._two_clean_bundles()
        self._ingest()
        # Find the census stub by its people hint.
        census = next(s for s in self._stubs()
                      if 'Thomas Hartley' in s.read_text(encoding='utf-8'))
        rec = read_record(census)
        # notes → body; curated people → people:; accessed → link accessed date
        self.assertIn('The household I was looking for.', rec['body'])
        self.assertIn('Thomas Hartley', rec['meta']['people'])
        self.assertEqual(rec['meta']['external_links'][0]['accessed'], '2026-06-24')

    def test_ingest_stub_is_byte_identical_to_paste_fallback(self) -> None:
        """The seam's core guarantee: ingest produces the paste path's stub exactly."""
        cap = {'url': 'https://www.ancestry.com/rec/1', 'accessed': '2026-06-24',
               'asset_mode': 'none', 'people': ['Thomas Hartley'],
               'notes': 'A note.'}
        _make_bundle(self.staging, 'b-1', page_html=_sample('ancestry'), capture_json=cap)
        self._ingest()
        ingested_stub = self._stubs()[0].read_text(encoding='utf-8')

        # Same inputs straight through run_capture in a fresh archive.
        other = self.tmp / 'other'
        other.mkdir()
        arch2, cfg2 = _make_archive(other)
        capture.run_capture(
            arch2, cfg2, url=cap['url'], title=None, source_type=None,
            source_date=None, asset=None, html=_sample('ancestry'),
            accessed=cap['accessed'], notes=cap['notes'], people=cap['people'])
        paste_stub = next((arch2 / 'inbox').glob('*.notes.md')).read_text(encoding='utf-8')

        self.assertEqual(ingested_stub, paste_stub)

    # ── dry-run ───────────────────────────────────────────────────────────────

    def test_dry_run_writes_nothing(self) -> None:
        self._two_clean_bundles()
        res = self._ingest(dry_run=True)
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertFalse((self.archive / 'inbox').exists())
        self.assertFalse((self.staging / '.ingested').exists())
        # Bundles still in place.
        self.assertEqual(len(capture._iter_bundles(self.staging)), 2)

    # ── idempotency ───────────────────────────────────────────────────────────

    def test_idempotent_second_run_ingests_nothing(self) -> None:
        self._two_clean_bundles()
        self._ingest()
        res2 = self._ingest()
        self.assertEqual(res2.exit_code, EXIT_CLEAN)
        self.assertEqual(res2.data['ingested'], 0)
        self.assertEqual(len(self._stubs()), 2)  # no duplicates

    def test_same_named_bundle_after_ingest_is_skipped(self) -> None:
        _make_bundle(self.staging, 'dup', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none'})
        self._ingest()
        # A new bundle reuses a parked name → skipped, not clobbered.
        _make_bundle(self.staging, 'dup', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/2', 'asset_mode': 'none'})
        res = self._ingest()
        self.assertEqual(res.data['skipped'], 1)
        self.assertEqual(res.data['ingested'], 0)
        self.assertEqual(len(self._stubs()), 1)

    # ── resilience ──────────────────────────────────────────────────────────────

    def test_malformed_bundle_reported_and_left_in_place(self) -> None:
        # Missing page.html.
        bad = self.staging / 'bad-1'
        bad.mkdir()
        (bad / 'capture.json').write_text('{"url": "https://x"}', encoding='utf-8')
        # Broken capture.json.
        bad2 = self.staging / 'bad-2'
        bad2.mkdir()
        (bad2 / 'page.html').write_text('<html></html>', encoding='utf-8')
        (bad2 / 'capture.json').write_text('{not json', encoding='utf-8')
        # A good one alongside.
        _make_bundle(self.staging, 'good', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/ok', 'asset_mode': 'none'})

        res = self._ingest()
        self.assertEqual(res.exit_code, EXIT_ERRORS)   # non-clean: something failed
        self.assertEqual(res.data['ingested'], 1)       # the good one filed
        self.assertEqual(res.data['failed'], 2)
        self.assertEqual(len(self._stubs()), 1)
        # The two bad bundles stay in place.
        self.assertTrue(bad.exists())
        self.assertTrue(bad2.exists())

    def test_numeric_scalar_fields_are_coerced_not_crashed(self) -> None:
        # A JSON number where text is expected is forgivingly str()-coerced,
        # never a crash that aborts the sweep.
        _make_bundle(self.staging, 'b', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none',
                                   'notes': 42, 'title': 1880})
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        self.assertIn('42', self._stubs()[0].read_text(encoding='utf-8'))

    def test_curated_people_merge_keeps_recipe_found_relatives(self) -> None:
        # The capture.json people list is additive, not a replacement: the human's
        # curated name comes first, but recipe-found household/family names (which
        # the panel never showed) must NOT be dropped. The human's name leads.
        _make_bundle(self.staging, 'b-people', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/9',
                                   'asset_mode': 'none', 'people': ['Thomas Hartley']})
        self._ingest()
        people = read_record(self._stubs()[0])['meta']['people']
        self.assertEqual(people[0], 'Thomas Hartley')          # human name leads
        self.assertGreater(len(people), 1)                     # recipe relatives kept
        # The ancestry sample's grid people survive the merge.
        self.assertIn('Calvin Hartley', people)

    def test_capture_json_repository_override(self) -> None:
        # A human correction to "Where it's from" (capture.json repository) wins
        # over the recipe/host guess.
        _make_bundle(self.staging, 'b-repo', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/3',
                                   'asset_mode': 'none',
                                   'repository': 'Andrews Family Bible'})
        self._ingest()
        self.assertEqual(read_record(self._stubs()[0])['meta']['repository'],
                         'Andrews Family Bible')

    def test_capture_json_newspaper_reaches_the_stub(self) -> None:
        # The add-on sends the paper a clipping was printed in; the stub
        # carries it as `newspaper:` for `fha process` to copy (SPEC §14).
        _make_bundle(self.staging, 'b-paper', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/6',
                                   'asset_mode': 'none', 'repository': 'Newspapers.com',
                                   'newspaper': '  Fairview Champion '})
        self._ingest()
        meta = read_record(self._stubs()[0])['meta']
        self.assertEqual(meta['newspaper'], 'Fairview Champion')
        self.assertEqual(meta['repository'], 'Newspapers.com')

    def test_capture_json_citation_override(self) -> None:
        # A citation the site itself supplied (capture.json citation, e.g. a
        # Newspapers.com "Source Citation") replaces the recipe's assembled one;
        # a blank one leaves the recipe's in place.
        _make_bundle(self.staging, 'b-cite', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/4',
                                   'asset_mode': 'none',
                                   'citation': '  The Gazette, March 3, 1931, Page 5.  '})
        _make_bundle(self.staging, 'b-nocite', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/5',
                                   'asset_mode': 'none', 'title': 'Other record',
                                   'citation': '   '})
        self._ingest()
        cites = sorted(str(read_record(p)['meta'].get('citation') or '').strip()
                       for p in self._stubs())
        self.assertIn('The Gazette, March 3, 1931, Page 5.', cites)
        recipe_cite = [c for c in cites if c != 'The Gazette, March 3, 1931, Page 5.']
        self.assertEqual(len(recipe_cite), 1)
        self.assertTrue(recipe_cite[0])   # the recipe's own, not blanked

    def test_ti066_old_ancestry_bundle_is_typed_from_its_own_page(self) -> None:
        # The bundles that showed TI-066: the companion sent no type or date,
        # so ingest read them off today's record page - and typed a census
        # `website` and dated a 1957 death 1940. Now the recipe reads that
        # layout: census -> census, a death index -> vital-record dated by the
        # death, an index entry -> derivative.
        _make_bundle(self.staging, 'anc-census', page_html=_sample('ancestry-record-census'),
                     capture_json={'url': 'https://www.ancestry.com/search/collections/90001/records/1000001',
                                   'title': 'Calvin Hartley - 1880 United States Federal Census',
                                   'asset_mode': 'none', 'recipe_hint': 'ancestry'})
        _make_bundle(self.staging, 'anc-death', page_html=_sample('ancestry-record-death-index'),
                     capture_json={'url': 'https://www.ancestry.com/search/collections/90002/records/2000001',
                                   'title': 'Ethel Hartley - California, U.S., Death Index, 1940-1997',
                                   'asset_mode': 'none', 'recipe_hint': 'ancestry'})
        self._ingest()
        metas = {read_record(p)['meta']['title']: read_record(p)['meta'] for p in self._stubs()}
        census = metas['Calvin Hartley - 1880 United States Federal Census']
        death = metas['Ethel Hartley - California, U.S., Death Index, 1940-1997']
        self.assertEqual(census['source_type'], 'census')
        self.assertEqual(str(census['source_date']), '1880')
        self.assertNotIn('source_class', census)
        self.assertEqual(death['source_type'], 'vital-record')
        # An index entry's only date is the death itself, not the date of the
        # index, so it gets no source_date (SPEC §14: the date OF the source).
        self.assertNotIn('source_date', death)
        self.assertEqual(death['source_class'], 'derivative')

    def test_capture_json_source_class_reaches_the_stub(self) -> None:
        # The companion now sends what the record said about itself; ingest
        # keeps it (a valid class only - a stray word is dropped, never refused).
        _make_bundle(self.staging, 'b-class', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/6', 'asset_mode': 'none',
                                   'title': 'An index entry', 'source_class': 'Derivative '})
        _make_bundle(self.staging, 'b-noclass', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://www.ancestry.com/rec/7', 'asset_mode': 'none',
                                   'title': 'A stray class', 'source_class': 'index'})
        self._ingest()
        metas = {read_record(p)['meta']['title']: read_record(p)['meta'] for p in self._stubs()}
        self.assertEqual(metas['An index entry']['source_class'], 'derivative')
        self.assertNotIn('source_class', metas['A stray class'])

    def test_ancestry_record_bundle_files_its_parts_with_roles_and_class(self) -> None:
        # The shape the companion stages for one Ancestry record: page copy,
        # scan, the site's index as record-data.json, and the record's hints.
        bundle = self.staging / 'anc-record'
        bundle.mkdir(parents=True)
        (bundle / 'page.html').write_text(_sample('ancestry-record-death-index'), encoding='utf-8')
        (bundle / 'capture.json').write_text(json.dumps({
            'schema': 2, 'url': 'https://www.ancestry.com/search/collections/90002/records/2000001',
            'title': 'Ethel Hartley - California, U.S., Death Index, 1940-1997',
            'accessed': '2026-11-06', 'source_type': 'vital-record', 'source_date': '1957-01-07',
            'source_class': 'derivative', 'recipe_hint': 'ancestry',
            'assets': [
                {'file': 'page-snapshot.html', 'role': 'webpage', 'mode': 'singlefile'},
                {'file': 'record-data.json', 'role': 'site-data', 'mode': 'ancestry-page-data'},
            ],
        }), encoding='utf-8')
        (bundle / 'page-snapshot.html').write_text('<html>copy</html>', encoding='utf-8')
        (bundle / 'record-data.json').write_text('{"fields": []}', encoding='utf-8')
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        meta = read_record(self._bundle_dirs()[0] / 'notes.md')['meta']
        self.assertEqual({f['file']: f.get('role') for f in meta['files']},
                         {'page-snapshot.html': 'webpage', 'record-data.json': 'site-data'})
        self.assertEqual(meta['source_type'], 'vital-record')
        self.assertEqual(str(meta['source_date']), '1957-01-07')
        self.assertEqual(meta['source_class'], 'derivative')

    def test_bundle_with_missing_declared_asset_is_malformed(self) -> None:
        # A schema-2 assets entry naming a file absent on disk is an incomplete
        # capture: reported malformed and left in staging, never filed.
        _make_bundle(self.staging, 'a-missing', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'schema': 2,
                                   'assets': [{'file': 'record.jpg', 'role': 'record'}]})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            res = self._ingest()
        self.assertEqual(res.data['failed'], 1)
        self.assertEqual(self._stubs(), [])                  # nothing filed
        self.assertTrue((self.staging / 'a-missing').exists())  # left in place
        self.assertIn('missing', err.getvalue())

    def test_structural_bad_field_reported_and_sweep_continues(self) -> None:
        # A list/dict where text belongs is structurally malformed → reported,
        # left in place, and must NOT abort a good sibling sorted after it.
        _make_bundle(self.staging, 'a-bad', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none',
                                   'notes': {'oops': 1}})
        _make_bundle(self.staging, 'z-good', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/2', 'asset_mode': 'none'})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)   # good sibling still filed
        self.assertEqual(res.data['failed'], 1)
        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertEqual(len(self._stubs()), 1)
        self.assertTrue((self.staging / 'a-bad').exists())  # left in place

    def test_people_with_nonstring_elements_coerced(self) -> None:
        _make_bundle(self.staging, 'b', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none',
                                   'people': ['Anna', None, 5]})
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        people = read_record(self._stubs()[0])['meta']['people']
        self.assertIn('Anna', people)
        self.assertIn('5', people)            # 5 → "5"
        self.assertNotIn(None, people)        # null dropped

    def test_non_utf8_capture_json_reported_not_crash(self) -> None:
        bad = self.staging / 'a-bad'
        bad.mkdir()
        (bad / 'page.html').write_text('<html></html>', encoding='utf-8')
        (bad / 'capture.json').write_bytes(b'{"url": "\xff\xfe not utf-8"}')
        _make_bundle(self.staging, 'z-good', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/2', 'asset_mode': 'none'})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        self.assertEqual(res.data['failed'], 1)
        self.assertEqual(len(self._stubs()), 1)

    def test_unreadable_page_html_skips_bundle_not_sweep(self) -> None:
        # A permission-denied/locked page.html (the browser still holding the
        # file - the normal Windows case) must be reported and left in place
        # like any other malformed bundle, never an OSError traceback out of
        # run_ingest that aborts the sibling bundles.
        _make_bundle(self.staging, 'a-locked', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none'})
        _make_bundle(self.staging, 'z-good', page_html=_sample('findagrave'),
                     capture_json={'url': 'https://x/2', 'asset_mode': 'none'})

        real_read = Path.read_text

        def deny_locked(self_path, *args, **kwargs):
            # chmod is unreliable for this on Windows, so the lock is simulated
            # by path instead: only the bad bundle's page.html is denied.
            if self_path.name == 'page.html' and 'a-locked' in str(self_path):
                raise PermissionError(13, 'being used by another process', str(self_path))
            return real_read(self_path, *args, **kwargs)

        err = io.StringIO()
        with mock.patch.object(Path, 'read_text', deny_locked), \
                mock.patch('sys.stderr', err):
            res = self._ingest()

        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertEqual(res.data['ingested'], 1)                 # sibling filed
        self.assertEqual(res.data['failed'], 1)
        self.assertEqual(len(self._stubs()), 1)
        self.assertTrue((self.staging / 'a-locked').exists())     # left in place
        self.assertFalse((self.staging / '.ingested' / 'a-locked').exists())
        message = err.getvalue()
        self.assertIn('page.html', message)
        self.assertIn('close the program', message)               # names the fix
        self.assertNotIn('Traceback', message)

    def test_park_failure_counts_as_ingested_with_warning(self) -> None:
        _make_bundle(self.staging, 'b', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none'})
        err = io.StringIO()
        with mock.patch('capture._park_ingested', side_effect=OSError('disk full')), \
                mock.patch('sys.stderr', err):
            res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)       # the stub DID land
        self.assertEqual(res.data['park_failed'], 1)
        self.assertEqual(res.data['failed'], 0)         # not a failure-to-file
        self.assertEqual(res.exit_code, EXIT_ERRORS)    # but surfaced as non-clean
        self.assertEqual(len(self._stubs()), 1)
        self.assertIn('could not park', err.getvalue())

    def test_float_schema_still_warns(self) -> None:
        _make_bundle(self.staging, 'f', page_html=_sample('ancestry'),
                     capture_json={'schema': float(capture._CAPTURE_JSON_SCHEMA + 1),
                                   'url': 'https://x/1', 'asset_mode': 'none'})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            self._ingest()
        self.assertIn('newer than this tool', err.getvalue())

    def test_multi_extension_asset_detected(self) -> None:
        _make_bundle(self.staging, 'b', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'manual'},
                     asset=('asset.tar.gz', b'fake tarball'))
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        gz = [p for p in (self.archive / 'inbox').iterdir() if p.suffix == '.gz']
        self.assertEqual(len(gz), 1)

    def test_pointer_only_bundle_flags_asset_elsewhere(self) -> None:
        _make_bundle(self.staging, 'pointer', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/held-at-courthouse',
                                   'asset_mode': 'none'})
        self._ingest()
        rec = read_record(self._stubs()[0])
        self.assertTrue(rec['meta'].get('asset_elsewhere'))

    # ── schema 2: the assets[] list and the "both" case ─────────────────────────

    def _bundle_dirs(self) -> list[Path]:
        return sorted(p for p in (self.archive / 'inbox').iterdir() if p.is_dir())

    def test_schema2_single_asset_files_as_lone_sidecar(self) -> None:
        # One asset in the schema-2 list → the SPEC §12.1 lone-sidecar stub, same
        # as schema 1's single asset (a folder would be overkill for one file).
        bundle = self.staging / 's2-single'
        bundle.mkdir(parents=True)
        (bundle / 'page.html').write_text(_sample('ancestry'), encoding='utf-8')
        (bundle / 'capture.json').write_text(json.dumps({
            'schema': 2, 'url': 'https://www.ancestry.com/rec/1', 'accessed': '2026-06-24',
            'assets': [{'file': 'record.jpg', 'role': 'record', 'mode': 'manual'}],
        }), encoding='utf-8')
        (bundle / 'record.jpg').write_bytes(b'\xff\xd8\xff\xe0 fake jpeg')
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        self.assertEqual(len(self._stubs()), 1)        # lone sidecar
        self.assertEqual(self._bundle_dirs(), [])      # no bundle folder
        jpgs = [p for p in (self.archive / 'inbox').iterdir() if p.suffix == '.jpg']
        self.assertEqual(len(jpgs), 1)

    def test_newspapers_clipping_bundle_files_every_part_with_its_role(self) -> None:
        # The shape the companion stages for one Newspapers.com clipping: the
        # clipping, the whole page, the annotated view and the site's data, plus
        # the site's own citation. One bundle folder, every file keeping its role,
        # and the site's citation in place of the recipe's guess.
        bundle = self.staging / 'np-clip'
        bundle.mkdir(parents=True)
        (bundle / 'page.html').write_text(_sample('newspapers'), encoding='utf-8')
        cite = ('The Fairview Gazette, March 3, 1931, Page 5. via Newspapers.com '
                '(https://www.newspapers.com/article/x/123456/ : accessed October 8, 2026), '
                'clip page for Obituary by user someone')
        (bundle / 'capture.json').write_text(json.dumps({
            'schema': 2, 'url': 'https://www.newspapers.com/article/x/123456/',
            'title': 'Obituary - The Fairview Gazette, 3 Mar 1931, p. 5',
            'accessed': '2026-10-08', 'source_date': '1931-03-03',
            'source_type': 'newspaper', 'citation': cite, 'recipe_hint': 'newspapers',
            'assets': [
                {'file': 'clipping.jpg', 'role': 'clipping', 'mode': 'newspapers-tiles'},
                {'file': 'page.jpg', 'role': 'page', 'mode': 'newspapers-tiles'},
                {'file': 'annotated.jpg', 'role': 'annotated', 'mode': 'newspapers-derived'},
                {'file': 'clipping-data.json', 'role': 'site-data',
                 'mode': 'newspapers-page-data'},
            ],
        }), encoding='utf-8')
        for name in ('clipping.jpg', 'page.jpg', 'annotated.jpg'):
            (bundle / name).write_bytes(b'\xff\xd8\xff\xe0 fake jpeg')
        (bundle / 'clipping-data.json').write_text('{"site_ocr": null}', encoding='utf-8')

        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        folder = self._bundle_dirs()[0]
        meta = read_record(folder / 'notes.md')['meta']
        self.assertEqual({f['file']: f.get('role') for f in meta['files']}, {
            'clipping.jpg': 'clipping', 'page.jpg': 'page',
            'annotated.jpg': 'annotated', 'clipping-data.json': 'site-data'})
        self.assertEqual(' '.join(str(meta['citation']).split()), cite)
        self.assertIn('https://www.newspapers.com/clip/123456/',
                      [l['url'] for l in meta['external_links']])

    def test_schema2_both_case_files_as_bundle_folder(self) -> None:
        # Two assets (page copy + record) → a §12.1 bundle FOLDER with notes.md +
        # both assets + per-file role hints fha process reads.
        bundle = self.staging / 's2-both'
        bundle.mkdir(parents=True)
        (bundle / 'page.html').write_text(_sample('ancestry'), encoding='utf-8')
        (bundle / 'capture.json').write_text(json.dumps({
            'schema': 2, 'url': 'https://www.ancestry.com/rec/1', 'accessed': '2026-06-24',
            'people': ['Thomas Hartley'], 'notes': 'Both artifacts saved.',
            'assets': [
                {'file': 'record.jpg', 'role': 'record', 'mode': 'fetch'},
                {'file': 'page-snapshot.html', 'role': 'webpage', 'mode': 'singlefile'},
            ],
        }), encoding='utf-8')
        (bundle / 'record.jpg').write_bytes(b'\xff\xd8\xff\xe0 fake jpeg')
        (bundle / 'page-snapshot.html').write_text('<html>snapshot</html>', encoding='utf-8')

        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        self.assertEqual(self._stubs(), [])            # no lone sidecar
        dirs = self._bundle_dirs()
        self.assertEqual(len(dirs), 1)
        folder = dirs[0]
        self.assertTrue((folder / 'notes.md').is_file())
        self.assertTrue((folder / 'record.jpg').is_file())
        self.assertTrue((folder / 'page-snapshot.html').is_file())
        # page.html is the scrape source, consumed at ingest - never filed.
        self.assertFalse((folder / 'page.html').exists())

        rec = read_record(folder / 'notes.md')
        self.assertEqual(rec['parse_errors'], [])
        self.assertIn('Both artifacts saved.', rec['body'])
        self.assertIn('Thomas Hartley', rec['meta']['people'])
        by_name = {f['file']: f.get('role') for f in rec['meta']['files']}
        self.assertEqual(by_name.get('record.jpg'), 'record')
        self.assertEqual(by_name.get('page-snapshot.html'), 'webpage')

    def test_schema2_empty_assets_is_pointer_only(self) -> None:
        # assets: [] (the panel's pointer-only emission) → asset_elsewhere stub.
        bundle = self.staging / 's2-pointer'
        bundle.mkdir(parents=True)
        (bundle / 'page.html').write_text(_sample('ancestry'), encoding='utf-8')
        (bundle / 'capture.json').write_text(json.dumps({
            'schema': 2, 'url': 'https://x/held-elsewhere', 'assets': [],
        }), encoding='utf-8')
        self._ingest()
        self.assertEqual(self._bundle_dirs(), [])
        rec = read_record(self._stubs()[0])
        self.assertTrue(rec['meta'].get('asset_elsewhere'))

    def test_snapshot_only_bundle_parses_the_webpage_asset(self) -> None:
        # A bundle that omits the raw page.html still ingests: the webpage-role
        # HTML snapshot is parsed as the scrape source (it preserves JSON-LD/meta),
        # and is the single companion of the lone-sidecar stub.
        bundle = self.staging / 'snapshot-only'
        bundle.mkdir(parents=True)
        # No page.html - only the single-file snapshot asset.
        (bundle / 'page-snapshot.html').write_text(_sample('ancestry'), encoding='utf-8')
        (bundle / 'capture.json').write_text(json.dumps({
            'schema': 2, 'url': 'https://www.ancestry.com/rec/1', 'accessed': '2026-06-24',
            'assets': [{'file': 'page-snapshot.html', 'role': 'webpage', 'mode': 'singlefile'}],
        }), encoding='utf-8')
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        self.assertEqual(res.data['failed'], 0)
        stubs = self._stubs()
        self.assertEqual(len(stubs), 1)
        rec = read_record(stubs[0])
        self.assertEqual(rec['parse_errors'], [])

    # ── a photo or PDF with no saved page ───────────────────────────────────────

    PHOTO_BUNDLE = (ROOT / 'browser-companion' / 'test-bundle'
                    / 'thomas-and-margaret-hartley-at-the-fairview-farm-about-1925-20261110-101500-k3m9px')
    PHOTO_URL = ('https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/'
                 '7c0ffee0-1234-4abc-8def-0123456789ab')
    PHOTO_NAME = 'ancestry-7c0ffee0-1234-4abc-8def-0123456789ab-photo.jpg'
    PHOTO_TITLE = 'Thomas and Margaret Hartley at the Fairview farm, about 1925'
    JPEG = b'\xff\xd8\xff\xe0 fictional photo'
    PDF = b'%PDF-1.4\n% fictional will\n%%EOF\n'

    def _pageless(self, name: str, capture_json: dict, **files) -> Path:
        """A staged bundle with no page.html; `files` maps a name (`.` as `__`)
        to its bytes."""
        bundle = self.staging / name
        bundle.mkdir()
        (bundle / 'capture.json').write_text(json.dumps(capture_json), encoding='utf-8')
        for key, data in files.items():
            (bundle / key.replace('__', '.').replace('_', '-')).write_bytes(data)
        return bundle

    def _photo_data(self) -> bytes:
        """photo-data.json as the capture add-on writes it."""
        return (self.PHOTO_BUNDLE / 'photo-data.json').read_bytes()

    def _stuck_photo(self, name: str = 'stuck-photo', **capture_json) -> Path:
        """A crawled Ancestry photo: capture.json that says only what it is and
        where it was, the photo, and photo-data.json. Nothing lists the files."""
        bundle = self._pageless(name, {'schema': 2, 'source_type': 'photo', 'url': self.PHOTO_URL + '?hid=1001',
                                       **capture_json}, photo_data__json=self._photo_data())
        (bundle / self.PHOTO_NAME).write_bytes(self.JPEG)
        return bundle

    def _ingest_quiet(self, dry_run: bool = False) -> tuple[capture.Result, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            res = self._ingest(dry_run=dry_run)
        return res, out.getvalue(), err.getvalue()

    def _process(self, item: Path) -> tuple[dict, str]:
        """`fha process` on an inbox item; the one record's (frontmatter, text)."""
        import argparse
        import process
        args = argparse.Namespace(root=str(self.archive), file=str(item), source_type=None, title=None,
                                  slug=None, source_date=None, more=None, people=None, dry_run=False)
        with mock.patch.object(process, '_run_exiftool_embed_source', return_value=None), \
                mock.patch.object(process, '_run_exiftool_read_keywords', return_value=[]), \
                mock.patch.object(process, '_run_exiftool_remove_source', return_value=None), \
                mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(process.run_process(args).exit_code, EXIT_CLEAN)
        records = list((self.archive / 'sources').rglob('*_s-*.md'))
        self.assertEqual(len(records), 1, records)
        return read_record(records[0])['meta'], records[0].read_text(encoding='utf-8')

    def test_a_photo_with_no_saved_page_ingests_with_its_own_details(self) -> None:
        bundle = self._stuck_photo()
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.exit_code, EXIT_CLEAN, err)
        self.assertEqual(res.data['ingested'], 1)
        self.assertTrue((self.staging / '.ingested' / bundle.name).is_dir())
        folder, = self._bundle_dirs()
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         [self.PHOTO_NAME, 'notes.md', 'photo-data.json'])
        rec = read_record(folder / 'notes.md')
        self.assertEqual(rec['parse_errors'], [])
        meta = rec['meta']
        self.assertEqual(meta['title'], self.PHOTO_TITLE)
        self.assertEqual(meta['source_date'], '1925~')
        self.assertEqual(meta['source_type'], 'photo')
        self.assertEqual(meta['people'], ['Thomas Hartley', 'Margaret Hartley'])
        # The owner's tree numbers in the address's query go nowhere.
        self.assertNotIn('hid=', (folder / 'notes.md').read_text(encoding='utf-8'))
        self.assertIn(self.PHOTO_URL, ' '.join(meta['citation'].split()))

    def test_a_photo_with_no_saved_page_becomes_a_photo_source(self) -> None:
        self._stuck_photo()
        self._ingest_quiet()
        folder, = self._bundle_dirs()
        meta, text = self._process(folder)
        self.assertEqual(meta['source_type'], 'photo')
        self.assertEqual(meta['title'], self.PHOTO_TITLE)
        self.assertEqual(meta['source_date'], '1925~')
        main, = [f for f in meta['files'] if f.get('is_primary')]
        self.assertTrue(main['file'].endswith(self.PHOTO_NAME), main)
        filed, = (self.archive / 'photos').rglob('*.jpg')
        self.assertEqual(filed.read_bytes(), self.JPEG)
        # The people are names to match, never accepted.
        self.assertFalse(meta.get('people'))
        self.assertIn('unreconciled): Thomas Hartley, Margaret Hartley', text)
        self.assertNotIn('status: accepted', text)

    def test_the_small_preview_warning_reaches_the_filed_source(self) -> None:
        # The line the add-on puts in capture.json's notes for a picture that
        # is only a preview (#956): he reads it on the source he files.
        say = ('This is a small preview (400 by 312 pixels), not the full clipping. '
               'Look for the original where it was first published.')
        self._stuck_photo(notes='A photo on Ancestry.\n\n' + say)
        self._ingest_quiet()
        folder, = self._bundle_dirs()
        _meta, text = self._process(folder)
        self.assertIn(say, ' '.join(text.split()))

    def test_capture_json_wins_over_photo_data(self) -> None:
        self._stuck_photo(title='The porch at Fairview', source_date='1926', people=['Ethel Hartley'])
        self._ingest_quiet()
        folder, = self._bundle_dirs()
        meta = read_record(folder / 'notes.md')['meta']
        self.assertEqual(meta['title'], 'The porch at Fairview')
        self.assertEqual(str(meta['source_date']), '1926')
        self.assertEqual(meta['people'], ['Ethel Hartley'])

    def test_a_page_beside_the_photo_is_still_read(self) -> None:
        # With HTML the recipe runs and photo-data.json is not consulted.
        _make_bundle(self.staging, 'with-page', page_html='<html><title>Fairview farm</title></html>',
                     capture_json={'schema': 2, 'url': 'https://example.org/farm',
                                   'assets': [{'file': 'farm.jpg', 'role': 'front'}]},
                     asset=('farm.jpg', self.JPEG))
        (self.staging / 'with-page' / 'photo-data.json').write_bytes(self._photo_data())
        self._ingest_quiet()
        meta = read_record(self._stubs()[0])['meta']
        self.assertEqual(meta['title'], 'Fairview farm')

    def test_a_bare_photo_takes_its_title_from_its_file_name_and_nothing_else(self) -> None:
        self._pageless('bare', {}, thomas_hartley_farm__jpg=self.JPEG)
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.data['ingested'], 1, err)
        text = self._stubs()[0].read_text(encoding='utf-8')
        meta = read_record(self._stubs()[0])['meta']
        self.assertEqual(meta, {
            'title': 'thomas hartley farm', 'source_type': 'photo', 'needs_info': 'true',
            'needs_info_reason': 'filed from a bare file; no title, date or people recorded'})
        self.assertNotIn('captured page', text)

    def test_a_pdf_with_no_type_and_no_page_is_a_document(self) -> None:
        # Its name sorts after photo-data.json, which must not become the main file.
        self._pageless('will', {'title': 'Will of Thomas Hartley'},
                       will__pdf=self.PDF, photo_data__json=self._photo_data())
        self._ingest_quiet()
        folder, = self._bundle_dirs()
        meta, _text = self._process(folder)
        self.assertEqual(meta['source_type'], 'other')
        main, = [f for f in meta['files'] if f.get('is_primary')]
        self.assertTrue(main['file'].endswith('.pdf'), main)

    def test_a_shared_pdf_with_no_page_is_not_taken_for_a_missing_picture(self) -> None:
        bundle = self._stuck_photo()
        (bundle / self.PHOTO_NAME).unlink()
        (bundle / self.PHOTO_NAME.replace('.jpg', '.pdf')).write_bytes(self.PDF)
        res, _out, err = self._ingest_quiet()
        self.assertEqual((res.data['ingested'], res.data['not_filed']), (1, 0), err)

    def test_a_shared_photo_with_no_page_and_no_picture_is_set_aside(self) -> None:
        bundle = self._stuck_photo()
        (bundle / self.PHOTO_NAME).unlink()
        res, _out, _err = self._ingest_quiet()
        self.assertEqual((res.data['ingested'], res.data['not_filed']), (0, 1))
        self.assertTrue((self.staging / '.not-filed' / bundle.name / 'photo-data.json').is_file())

    def test_a_front_and_back_dropped_in_by_hand_keep_the_front_as_the_main_file(self) -> None:
        self._pageless('two-sides', {'title': 'Fairview farm', 'assets': []},
                       farm_back__jpg=self.JPEG + b'2', farm__jpg=self.JPEG)
        self._ingest_quiet()
        folder, = self._bundle_dirs()
        meta, _text = self._process(folder)
        self.assertEqual({Path(f['file']).name: (f.get('role'), bool(f.get('is_primary'))) for f in meta['files']},
                         {'farm.jpg': (None, True), 'farm-back.jpg': ('back', False)})

    def test_a_web_address_and_a_photo_make_a_citation_without_stock_words(self) -> None:
        # Every site recipe has stock words for an empty page; none may appear.
        for i, host in enumerate(('www.ancestry.com/rec/1', 'www.familysearch.org/ark:/1',
                                  'www.newspapers.com/clip/1', 'www.findagrave.com/memorial/900000001', 'x.org/1')):
            self._pageless(f'b{i}', {'url': f'https://{host}', 'title': f'Fairview farm {i}'}, farm__jpg=self.JPEG)
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.data['ingested'], 5, err)
        for stub in self._stubs():
            meta = read_record(stub)['meta']
            url = meta['external_links'][0]['url']
            site = {'findagrave.com': 'Find a Grave'}.get(capture.domain_of(url), capture.domain_of(url))
            self.assertEqual(' '.join(meta['citation'].split()), f"{meta['title']}. {site}. {url}")
            self.assertEqual(meta['source_type'], 'photo')
            self.assertNotIn('source_date', meta)
            self.assertNotIn('people', meta)

    def test_nothing_to_file_is_still_reported_and_left_in_place(self) -> None:
        empty = self._pageless('a-empty', {'source_type': 'photo', 'title': 'Fairview farm'})
        data_only = self._pageless('b-data-only', {'source_type': 'photo'}, photo_data__json=self._photo_data())
        self._stuck_photo('z-good')
        for bundle in (empty, data_only):
            with self.assertRaises(capture.BundleError):
                capture._read_bundle(bundle)
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertEqual((res.data['ingested'], res.data['failed']), (1, 2))
        self.assertTrue(empty.is_dir() and data_only.is_dir())
        self.assertIn('no page.html, no photo and no PDF', err)
        self.assertIn('fha capture --ingest', err)

    def test_damaged_photo_data_never_stops_the_photo_or_the_other_bundles(self) -> None:
        bad = {'truncated': b'{"details": {"title": "Far', 'not-text': b'\xff\xfe\x00', 'a-list': b'[1]',
               'deep': b'[' * 200000, 'wrong-kinds': b'{"media": 3, "details": {"title": 5, "date": [], "linkedTo": 7}}',
               'odd-people': b'{"details": {"linkedTo": [null, 4, " ", "Thomas Hartley"]}}'}
        for name, data in bad.items():
            self._pageless(name, {'source_type': 'photo'}, farm__jpg=self.JPEG, photo_data__json=data)
        self._stuck_photo('z-good')
        res, _out, err = self._ingest_quiet()
        self.assertEqual((res.data['ingested'], res.data['failed']), (len(bad) + 1, 0), err)
        self.assertEqual(err.count('is damaged'), 4)
        people = [read_record(d / 'notes.md')['meta'].get('people') for d in self._bundle_dirs()]
        self.assertEqual(sorted(p for p in people if p), [['Thomas Hartley'], ['Thomas Hartley', 'Margaret Hartley']])

    def test_a_date_no_one_can_read_in_photo_data_is_left_out_with_a_warning(self) -> None:
        self._pageless('b', {'title': 'Fairview farm'}, farm__jpg=self.JPEG,
                       photo_data__json=b'{"details": {"date": "the summer the barn burned"}}')
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.data['ingested'], 1)
        self.assertNotIn('source_date', read_record(self._bundle_dirs()[0] / 'notes.md')['meta'])
        self.assertIn('the summer the barn burned', err)

    def test_an_empty_photo_is_never_filed_as_the_photo(self) -> None:
        # A failed download leaves a file of 0 bytes under the photo's name.
        self._pageless('listed', {'title': 'Farm', 'assets': [{'file': 'farm.jpg', 'role': 'record'}]},
                       farm__jpg=b'')
        self._pageless('unlisted', {'title': 'Will'}, will__pdf=b'')
        shared = self._stuck_photo('shared', assets=[{'file': self.PHOTO_NAME, 'role': 'front'}])
        (shared / self.PHOTO_NAME).write_bytes(b'')
        self._stuck_photo('z-good')
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.exit_code, EXIT_ERRORS)
        self.assertEqual((res.data['ingested'], res.data['failed'], res.data['not_filed']), (1, 3, 0), err)
        for name, file in (('listed', 'farm.jpg'), ('unlisted', 'will.pdf'), ('shared', self.PHOTO_NAME)):
            self.assertTrue((self.staging / name).is_dir())
            self.assertIn(f'{file} is empty (0 bytes)', err)

    def _two_sides(self, name: str, back: bytes) -> Path:
        """A front and a back, both listed; `back` is the back's bytes."""
        return self._pageless(name, {'title': name, 'notes': 'From the farm album.', 'assets': [
            {'file': 'farm.jpg', 'role': 'front', 'is_primary': True}, {'file': 'farm-back.jpg', 'role': 'back'}]},
            farm__jpg=self.JPEG, farm_back__jpg=back)

    def test_deleting_an_empty_file_as_told_lets_the_rest_be_filed(self) -> None:
        bundle = self._two_sides('album', b'')
        res, _out, err = self._ingest_quiet()
        self.assertEqual(res.data['failed'], 1)
        self.assertIn('farm-back.jpg is empty (0 bytes)', err)
        self.assertIn('Delete it', err)
        (bundle / 'farm-back.jpg').unlink()
        res, _out, err = self._ingest_quiet()
        self.assertEqual((res.exit_code, res.data['ingested']), (EXIT_CLEAN, 1), err)
        self.assertIn('farm-back.jpg', err)
        text = self._stubs()[0].read_text(encoding='utf-8')
        self.assertIn('From the farm album.\n\nListed in this capture but missing when it was brought in: '
                      'farm-back.jpg', text)

    def test_a_file_downloaded_again_under_another_name_is_filed(self) -> None:
        bundle = self._two_sides('album', b'')
        self._ingest_quiet()
        (bundle / 'farm-back.jpg').unlink()
        (bundle / 'farm-back (1).jpg').write_bytes(self.JPEG + b'2')
        # The marked main file can be the missing one.
        main = self._two_sides('main', self.JPEG + b'2')
        (main / 'farm.jpg').rename(main / 'farm (1).jpg')
        # A listed download that has since finished under its own name.
        done = self._pageless('done', {'title': 'done', 'assets': [{'file': 'farm.jpg.crdownload'}]},
                              farm__jpg=self.JPEG)
        res, _out, err = self._ingest_quiet()
        self.assertEqual((res.data['ingested'], res.data['failed']), (3, 0), err)
        self.assertFalse(done.exists())
        mains = {}
        for folder in self._bundle_dirs():
            meta = read_record(folder / 'notes.md')['meta']
            mains[meta['title']], = [f['file'] for f in meta['files'] if f.get('is_primary')]
        self.assertEqual(mains, {'album': 'farm.jpg', 'main': 'farm (1).jpg'})

    def test_a_missing_file_with_no_photo_left_stays_in_place_with_a_next_step(self) -> None:
        lone = self._pageless('lone', {'title': 'x', 'assets': [{'file': 'farm.jpg'}]})
        shared = self._stuck_photo('shared', assets=[{'file': self.PHOTO_NAME, 'role': 'front'}])
        (shared / self.PHOTO_NAME).unlink()
        res, _out, err = self._ingest_quiet()
        self.assertEqual((res.data['ingested'], res.data['failed'], res.data['not_filed']), (0, 2, 0))
        self.assertTrue(lone.is_dir() and shared.is_dir())
        self.assertEqual(err.count('Put the photo or PDF in this folder'), 2)

    def test_a_missing_file_beside_a_saved_page_still_stops_the_bundle(self) -> None:
        bundle = self._two_sides('paged', self.JPEG)
        (bundle / 'farm-back.jpg').unlink()
        (bundle / 'page.html').write_text('<html></html>', encoding='utf-8')
        res, _out, err = self._ingest_quiet()
        self.assertEqual((res.data['ingested'], res.data['failed']), (0, 1))
        self.assertIn("declared asset 'farm-back.jpg' is missing from the bundle", err)

    def test_a_shared_photos_page_copy_is_not_offered(self) -> None:
        # The page lists other Ancestry members, so it is kept out on purpose.
        bundle = self._stuck_photo()
        (bundle / 'Ancestry photo.html').write_text('<html></html>', encoding='utf-8')
        (bundle / 'copy.mhtml').write_bytes(b'MIME')
        (bundle / 'story.docx').write_bytes(b'PK')
        _res, out, _err = self._ingest_quiet()
        line, = [ln for ln in out.splitlines() if 'Not brought in' in ln]
        self.assertIn('Not brought in: story.docx. ', line)

    def test_files_not_brought_in_are_named(self) -> None:
        bundle = self._pageless('b', {'title': 'Farm'}, farm__jpg=self.JPEG, story__docx=b'PK',
                                record__html=b'<html><title>Rec</title></html>')
        (bundle / 'farm-2.jpg.crdownload').write_bytes(self.JPEG)
        for dry_run in (True, False):
            _res, out, _err = self._ingest_quiet(dry_run=dry_run)
            line, = [ln for ln in out.splitlines() if 'Not brought in' in ln]
            self.assertIn('farm-2.jpg.crdownload, record.html, story.docx', line)
            self.assertIn('.ingested/b', line)
            self.assertNotIn('no saved page', out)
        self.assertNotIn('no saved page', self._stubs()[0].read_text(encoding='utf-8'))
        self.assertEqual(self._bundle_dirs(), [])
        self.assertTrue((self.staging / '.ingested' / 'b' / 'story.docx').is_file())

    def test_an_unfinished_download_is_never_the_photo(self) -> None:
        for suffix in ('crdownload', 'part', 'tmp'):
            bundle = self._stuck_photo(suffix, assets=[{'file': f'farm.jpg.{suffix}', 'role': 'front'}])
            (bundle / self.PHOTO_NAME).rename(bundle / f'farm.jpg.{suffix}')
        res, _out, err = self._ingest_quiet()
        # Left where it is, since it may yet finish; not set aside for good.
        self.assertEqual((res.data['ingested'], res.data['failed'], res.data['not_filed']), (0, 3, 0), err)
        self.assertIn('farm.jpg.crdownload', err)

    def test_the_main_file_is_the_front_picture(self) -> None:
        cases = [({'assets': [{'file': '1.jpg', 'role': 'back'}, {'file': '2.jpg', 'role': 'front'}]},
                  ['1.jpg', '2.jpg'], '2.jpg'),
                 ({}, ['certificate.pdf', 'farm.jpg'], 'farm.jpg'),
                 ({'assets': [{'file': 'farm.jpg'}, {'file': 'will.pdf', 'is_primary': True}]},
                  ['farm.jpg', 'will.pdf'], 'will.pdf')]
        for i, (cap, names, _main) in enumerate(cases):
            bundle = self._pageless(f'b{i}', {'title': f'Case {i}', **cap})
            for name in names:
                (bundle / name).write_bytes(self.PDF if name.endswith('.pdf') else self.JPEG)
        _res, _out, err = self._ingest_quiet()
        got = []
        for folder in self._bundle_dirs():
            meta = read_record(folder / 'notes.md')['meta']
            main, = [f['file'] for f in meta['files'] if f.get('is_primary')]
            got.append((main, meta['source_type']))
        self.assertEqual(got, [('2.jpg', 'photo'), ('farm.jpg', 'photo'), ('will.pdf', 'other')], err)

    def test_dry_run_of_a_photo_with_no_page_writes_nothing(self) -> None:
        self._stuck_photo()
        before = {p: p.read_bytes() for p in self.tmp.rglob('*') if p.is_file()}
        folders = {p for p in self.tmp.rglob('*') if p.is_dir()}
        res, out, err = self._ingest_quiet(dry_run=True)
        self.assertEqual(res.exit_code, EXIT_CLEAN, err)
        self.assertIn(f'[dry-run]   {self.PHOTO_NAME}', out)
        self.assertEqual({p: p.read_bytes() for p in self.tmp.rglob('*') if p.is_file()}, before)
        self.assertEqual({p for p in self.tmp.rglob('*') if p.is_dir()}, folders)

    def test_schema1_bundle_still_ingests_back_compat(self) -> None:
        # A legacy schema-1 bundle (flat asset_mode/asset_file) still files as the
        # lone-sidecar stub, unchanged - back-compat is non-negotiable.
        _make_bundle(self.staging, 's1-legacy', page_html=_sample('ancestry'),
                     capture_json={'schema': 1, 'url': 'https://x/1',
                                   'asset_mode': 'singlefile', 'asset_file': 'asset.html'},
                     asset=('asset.html', b'<html>legacy snapshot</html>'))
        res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)
        self.assertEqual(len(self._stubs()), 1)
        self.assertEqual(self._bundle_dirs(), [])

    # ── CLI dispatch + config/default resolution ────────────────────────────────

    def test_cli_ingest_dispatch(self) -> None:
        _make_bundle(self.staging, 'b', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none'})
        args = SimpleNamespace(root=str(self.archive), ingest=str(self.staging),
                               dry_run=False)
        self.assertEqual(capture._run_capture(args), EXIT_CLEAN)
        self.assertEqual(len(self._stubs()), 1)

    def test_cli_ingest_into_non_archive_root_refused(self) -> None:
        # Round-2 finding 10, the --ingest face: a typo'd --root used to file
        # every staged bundle into `<typo>/inbox` with exit 0. The shared
        # resolve_root_arg guard refuses before the sweep reads anything -
        # bundles stay staged, the typo folder stays empty.
        from contextlib import redirect_stderr
        from _lib import EXIT_FAILURE
        _make_bundle(self.staging, 'b', page_html=_sample('ancestry'),
                     capture_json={'url': 'https://x/1', 'asset_mode': 'none'})
        typo = self.tmp / 'typo-root'
        typo.mkdir()
        err = io.StringIO()
        with redirect_stderr(err):
            rc = capture._run_capture(SimpleNamespace(
                root=str(typo), ingest=str(self.staging), dry_run=False))
        self.assertEqual(rc, EXIT_FAILURE)
        self.assertEqual(list(typo.iterdir()), [])
        self.assertIn('does not look like an archive', err.getvalue())
        # The bundle was not consumed or parked.
        self.assertTrue((self.staging / 'b' / 'page.html').exists())

    def test_capture_staging_config_key(self) -> None:
        d = capture._resolve_staging_dir(None, {'capture_staging': str(self.staging)})
        self.assertEqual(d, self.staging.resolve())

    def test_default_staging_when_unset(self) -> None:
        d = capture._resolve_staging_dir(None, {})
        self.assertEqual(d, (capture.downloads_dir() / 'fha-inbox').resolve())

    def test_missing_staging_dir_is_clean_noop(self) -> None:
        res = capture.run_ingest(self.archive, self.config,
                                 staging_dir=str(self.tmp / 'nope'), dry_run=False)
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertEqual(res.data['status'], 'no-staging')

    # ── capture.json schema versioning ──────────────────────────────────────────

    def test_newer_schema_warns_but_still_ingests(self) -> None:
        _make_bundle(self.staging, 'future', page_html=_sample('ancestry'),
                     capture_json={'schema': capture._CAPTURE_JSON_SCHEMA + 5,
                                   'url': 'https://x/1', 'asset_mode': 'none'})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            res = self._ingest()
        self.assertEqual(res.data['ingested'], 1)        # never refused
        self.assertIn('newer than this tool', err.getvalue())

    def test_current_and_absent_schema_are_silent(self) -> None:
        _make_bundle(self.staging, 'cur', page_html=_sample('ancestry'),
                     capture_json={'schema': capture._CAPTURE_JSON_SCHEMA,
                                   'url': 'https://x/1', 'asset_mode': 'none'})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            self._ingest()
        self.assertNotIn('newer than this tool', err.getvalue())

    # ── doctor staged-captures nudge ────────────────────────────────────────────

    def test_staged_bundles_helper(self) -> None:
        self._two_clean_bundles()
        staging, pending = capture.staged_bundles(
            {'capture_staging': str(self.staging)})
        self.assertEqual(staging, self.staging.resolve())
        self.assertEqual(len(pending), 2)
        # After a sweep, the helper reports none pending (parked names excluded).
        self._ingest()
        _, pending2 = capture.staged_bundles({'capture_staging': str(self.staging)})
        self.assertEqual(pending2, [])

    def test_batch_ledger_files_at_the_staging_root_are_never_filed(self) -> None:
        # The capture add-on's batch downloads (switched off unless the owner
        # turns them on) write a reading copy of each queue beside the
        # bundles: `_{site}-batch-ledger.json`, a FILE at the staging root.
        # A sweep files bundle folders only, so the ledgers stay exactly
        # where they are, and are no bundle to count, file or report.
        self._two_clean_bundles()
        ledgers = {}
        for site in ('newspapers', 'ancestry', 'familysearch', 'findagrave'):
            path = self.staging / f'_{site}-batch-ledger.json'
            body = json.dumps({'note': 'ledger', 'entries': []}).encode('utf-8')
            path.write_bytes(body)
            ledgers[path] = body
        _, pending = capture.staged_bundles({'capture_staging': str(self.staging)})
        self.assertEqual(len(pending), 2)
        res = self._ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertEqual(res.data['ingested'], 2)
        self.assertEqual(len(self._stubs()), 2)
        for path, body in ledgers.items():
            self.assertEqual(path.read_bytes(), body)
        self.assertFalse(any('ledger' in p.name for p in (self.archive / 'inbox').rglob('*')))

    def test_the_list_of_links_no_batch_could_save_is_never_filed_or_complained_of(self) -> None:
        # The add-on keeps the links on a tree person it cannot save in one
        # list beside the captures. It is his to come back to: a sweep neither
        # files it nor ends in a warning because it is there.
        self._two_clean_bundles()
        names = ['_tree-leads-2026-12-31.json', '_tree-leads-2026-12-31 (1).json']
        for name in names:
            (self.staging / name).write_text('{"links": []}', encoding='utf-8')
        res = self._ingest()
        self.assertEqual(res.exit_code, EXIT_CLEAN)
        self.assertEqual(res.data['ingested'], 2)
        self.assertEqual([n for n in names if (self.staging / n).is_file()], names)
        self.assertEqual(len(self._stubs()), 2)

    def test_doctor_warns_on_pending_bundles(self) -> None:
        import doctor
        self._two_clean_bundles()
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n'
            f'capture_staging: "{self.staging.as_posix()}"\n', encoding='utf-8')
        config = load_fha_yaml(self.archive, strict=True)
        res = doctor.run_doctor(self.archive, config)
        check = next(c for c in res.data['checks'] if c['id'] == 'staged-captures')
        self.assertEqual(check['status'], 'warn')
        self.assertEqual(check['next_step'], 'fha capture --ingest')
        self.assertTrue(any('staged captures: 2 item' in ln for ln in res.data['lines']))


# ── The index is updated once for a whole sweep ──────────────────────────────
#
# Each capture must be in `notes/research-log.md` as soon as it is filed, but
# the index (the log's full-text row, its `search_log` rows, the list of indexed
# files) waits for the end of the sweep (`_lib.ResearchLogSweep`). The cost tests
# count files opened and database steps, never time.

LOG = Path('notes') / 'research-log.md'


class SweepCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def archive(self, name: str, *, notes: int = 5, indexed: bool = True,
                log: bytes | None = b'# Research log\n\n- date: 2020-01-01\n  question: earlier\n  result: nil\n') -> Path:
        root = self.tmp / name
        (root / 'notes').mkdir(parents=True)
        (root / 'fha.yaml').write_text('roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        for i in range(notes):
            (root / 'notes' / f'note-{i}.md').write_text(
                f'# Note {i}\n\n' + 'Calvin Hartley kept a store in Fairview. ' * 30, encoding='utf-8')
        if log is not None:
            (root / LOG).write_bytes(log)
        if indexed:
            self.rebuild(root)
        return root

    def rebuild(self, root: Path) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(root, load_fha_yaml(root, strict=True))

    def bundles(self, name: str, numbers, bad: tuple = ()) -> Path:
        staging = self.tmp / name
        for i in numbers:
            bundle = staging / f'page-{i:03}'
            bundle.mkdir(parents=True)
            (bundle / 'page.html').write_text(f'<html><title>Page {i}</title><body>Census</body></html>',
                                              encoding='utf-8')
            fields = {'schema': 1, 'url': f'https://records.example/{i}', 'title': f'Census page {i}',
                      'source_type': 'census', 'accessed': '2026-02-03'}
            (bundle / 'capture.json').write_text('{broken' if i in bad else json.dumps(fields), encoding='utf-8')
        return staging

    def sweep(self, root: Path, staging: Path) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = capture.run_ingest(root, load_fha_yaml(root, strict=True), staging_dir=str(staging)).exit_code
        return code, out.getvalue(), err.getvalue()

    def rows(self, root: Path) -> dict:
        rows = index_table_rows(root / '.cache' / 'index.sqlite')
        rows.pop('meta')   # when it was built
        return rows

    def assert_same_as_rebuild(self, root: Path) -> None:
        """The index is up to date and holds what a full rebuild writes. A
        search logged without years has NULL there, and '' after a rebuild;
        every reader takes the two alike, so they count as equal here."""
        def rows() -> dict:
            out = self.rows(root)
            out['search_log'] = sorted(tuple(v or '' for v in row) for row in out['search_log'])
            return out
        self.assertTrue(index_is_fresh(root), 'the index reads as stale')
        updated = rows()
        self.rebuild(root)
        self.assertEqual(index_differences(updated, rows()), [])

    def questions(self, root: Path) -> list[str]:
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        try:
            return [q for (q,) in conn.execute('SELECT question FROM search_log ORDER BY rowid')]
        finally:
            conn.close()


class CostTests(SweepCase):
    @contextlib.contextmanager
    def counting(self):
        """Count what the archive's size could make grow: steps the database
        takes, times it is opened, and whole reads of the list of indexed files
        and of the log."""
        count = {'steps': 0, 'connections': 0, 'list': 0, 'log': 0}
        connect, read_text, read_bytes = sqlite3.connect, Path.read_text, Path.read_bytes

        def step() -> int:
            count['steps'] += 1
            return 0

        def counted_connect(*args, **kwargs):
            count['connections'] += 1
            conn = connect(*args, **kwargs)
            conn.set_progress_handler(step, 1)
            return conn

        def note(path: Path) -> None:
            if path.name == 'index_manifest.json':
                count['list'] += 1
            elif path.name == LOG.name:
                count['log'] += 1

        def counted_text(path, *args, **kwargs):
            note(path)
            return read_text(path, *args, **kwargs)

        def counted_bytes(path):
            note(path)
            return read_bytes(path)

        with mock.patch('sqlite3.connect', counted_connect), \
                mock.patch.object(Path, 'read_text', counted_text), \
                mock.patch.object(Path, 'read_bytes', counted_bytes):
            yield count

    def cost(self, notes: int, bundles: int) -> dict:
        name = f'a{notes}-{bundles}'
        root = self.archive(name, notes=notes)
        staging = self.bundles(name + '-staging', range(bundles))
        with self.counting() as count:
            code, _out, _err = self.sweep(root, staging)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertTrue(index_is_fresh(root))
        return count

    def test_one_more_bundle_costs_the_same_in_a_larger_archive(self) -> None:
        small_3, small_12 = self.cost(5, 3), self.cost(5, 12)
        large_3, large_12 = self.cost(300, 3), self.cost(300, 12)
        for few, many in ((small_3, small_12), (large_3, large_12)):
            for what in ('connections', 'list', 'log'):
                self.assertEqual(few[what], many[what], what)
        per_bundle_small = (small_12['steps'] - small_3['steps']) / 9
        per_bundle_large = (large_12['steps'] - large_3['steps']) / 9
        self.assertLess(per_bundle_small, 100)
        self.assertAlmostEqual(per_bundle_small, per_bundle_large, delta=5)

    def test_one_search_does_not_read_every_record(self) -> None:
        steps = []
        for notes in (5, 300):
            root = self.archive(f'one-{notes}', notes=notes)
            with self.counting() as count:
                append_research_log_entry(root, date='2026-02-03', question='Where was Calvin born?',
                                          repository='FamilySearch', result='nil')
            steps.append(count['steps'])
            self.assert_same_as_rebuild(root)
        self.assertLess(steps[1], steps[0] + 50)


class SameResultTests(SweepCase):
    def tree(self, folder: Path) -> dict[str, bytes]:
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file()}

    def check(self, *, bad: tuple = (), before=None, **archive_kwargs) -> Path:
        """Bring five bundles in together and, in a second archive, one at a
        time; both must end the same. Returns the first archive."""
        together = self.archive('together', **archive_kwargs)
        apart = self.archive('apart', **archive_kwargs)
        for root in (together, apart):
            if before:
                before(root)
        code, out, err = self.sweep(together, self.bundles('staging', range(5), bad))
        lines, errors, codes = [], [], []
        for i in range(5):
            one_code, one_out, one_err = self.sweep(apart, self.bundles(f'staging-{i}', [i], bad))
            codes.append(one_code)
            lines += [line for line in one_out.splitlines() if not line.startswith('Ingested ')]
            errors.append(one_err.replace(f'staging-{i}', 'staging'))
        self.assertEqual(code, max(codes))
        self.assertEqual(code, EXIT_ERRORS if bad else EXIT_CLEAN)
        self.assertEqual([line for line in out.splitlines() if not line.startswith('Ingested ')], lines)
        self.assertEqual(err, ''.join(errors))
        self.assertEqual((together / LOG).read_bytes(), (apart / LOG).read_bytes())
        self.assertEqual(self.tree(together / 'inbox'), self.tree(apart / 'inbox'))
        filed = {f'page-{i:03}' for i in range(5)} - {f'page-{i:03}' for i in bad}
        self.assertEqual({p.name for p in (self.tmp / 'staging' / '.ingested').iterdir()}, filed)
        db = Path('.cache') / 'index.sqlite'
        self.assertEqual((together / db).exists(), (apart / db).exists())
        if (together / db).exists():
            self.assertEqual(self.questions(together), self.questions(apart))
            self.assertEqual(index_differences(self.rows(together), self.rows(apart)), [])
            self.assertEqual(index_is_fresh(together), index_is_fresh(apart))
        return together

    def test_a_sweep_that_works(self) -> None:
        self.assert_same_as_rebuild(self.check())

    def test_a_bad_bundle_in_the_middle(self) -> None:
        self.assert_same_as_rebuild(self.check(bad=(2,)))

    def test_no_log_file_yet(self) -> None:
        self.assert_same_as_rebuild(self.check(log=None))

    def test_no_index(self) -> None:
        root = self.check(indexed=False)
        self.assertEqual((root / LOG).read_text(encoding='utf-8').count('result: staged inbox/'), 5)

    def test_a_log_saved_in_notepad(self) -> None:
        root = self.check(log=b'# Research log\r\n\r\n- date: 2020-01-01\r\n  question: earlier\r\n  result: nil')
        self.assert_same_as_rebuild(root)

    def test_an_entry_typed_by_hand_keeps_the_index_stale(self) -> None:
        def type_an_entry(root: Path) -> None:
            with open(root / LOG, 'a', encoding='utf-8', newline='') as f:
                f.write('\n- date: 2026-01-01\n  question: by hand\n  result: nil\n')
            later = (root / LOG).stat().st_mtime + 5
            os.utime(root / LOG, (later, later))
        root = self.check(before=type_an_entry)
        self.assertFalse(index_is_fresh(root))

    def test_a_damaged_index_is_said_for_each_search(self) -> None:
        def damage(root: Path) -> None:
            for name in ('index.sqlite-wal', 'index.sqlite-shm'):
                (root / '.cache' / name).unlink(missing_ok=True)
            (root / '.cache' / 'index.sqlite').write_bytes(b'not a database ' * 100)
        with mock.patch.object(self, 'questions', lambda root: []), \
                mock.patch.object(self, 'rows', lambda root: {}):
            self.check(before=damage)

    def test_a_note_with_a_similar_name_stays_searchable(self) -> None:
        def add_note(root: Path) -> None:
            (root / 'notes' / 'research').mkdir()
            (root / 'notes' / 'research' / 'log.md').write_text('The Fairview mill', encoding='utf-8')
            self.rebuild(root)
        self.assert_same_as_rebuild(self.check(before=add_note))


class StoppedSweepTests(SweepCase):
    """`_park_ingested` runs right after a capture is filed, so it is where
    these tests look at, or stop, a running sweep."""

    def sweep_with(self, root: Path, staging: Path, at_bundle: int, act) -> tuple[int, str, str]:
        park, seen = capture._park_ingested, []

        def parked(bundle, ingested_dir):
            park(bundle, ingested_dir)
            seen.append(bundle.name)
            if len(seen) == at_bundle:
                act()
        with mock.patch.object(capture, '_park_ingested', parked):
            return self.sweep(root, staging)

    def logged(self, root: Path) -> int:
        return (root / LOG).read_text(encoding='utf-8').count('result: staged inbox/')

    def test_each_capture_is_in_the_log_when_it_is_filed(self) -> None:
        root, seen = self.archive('a'), []
        self.sweep_with(root, self.bundles('s', range(5)), 3, lambda: seen.append(self.logged(root)))
        self.assertEqual(seen, [3])

    def test_a_sweep_stopped_half_way_leaves_the_index_up_to_date(self) -> None:
        for stop in (KeyboardInterrupt, RuntimeError):
            with self.subTest(stop=stop.__name__):
                root = self.archive(stop.__name__)

                def raise_it() -> None:
                    raise stop('stopped')
                with self.assertRaises(stop):
                    self.sweep_with(root, self.bundles(f's-{stop.__name__}', range(5)), 3, raise_it)
                self.assertEqual(self.logged(root), 3)
                self.assertEqual(self.questions(root), ['earlier'] + [f'Census page {i}' for i in range(3)])
                self.assert_same_as_rebuild(root)

    def test_after_a_power_cut_the_next_command_reads_the_log_again(self) -> None:
        for log in (b'# Research log\n', None):
            with self.subTest(log=log):
                name = 'cut' if log else 'cut-no-log'
                root = self.archive(name, log=log)
                staging = self.bundles(name + '-staging', range(5))
                child = (
                    'import os, sys\n'
                    'from pathlib import Path\n'
                    f'sys.path.insert(0, {str(ROOT / "tools")!r})\n'
                    'import capture\n'
                    'from _lib import load_fha_yaml\n'
                    'root = Path(sys.argv[1])\n'
                    'park, seen = capture._park_ingested, []\n'
                    'def parked(*args):\n'
                    '    park(*args)\n'
                    '    seen.append(1)\n'
                    '    if len(seen) == 3:\n'
                    '        os._exit(9)\n'     # no `finally`, no closing of files: the process is gone
                    'capture._park_ingested = parked\n'
                    'capture.run_ingest(root, load_fha_yaml(root, strict=True), staging_dir=sys.argv[2])\n')
                run = subprocess.run([sys.executable, '-c', child, str(root), str(staging)], capture_output=True)
                self.assertEqual(run.returncode, 9, run.stderr)
                self.assertEqual(self.logged(root), 3)
                # What he sees, and what he sees after editing a note by hand, are the same.
                self.assertIn('index may be stale', self.reader_says(root))
                # The next sweep may not call the log read either: three searches are still missing.
                self.assertEqual(self.sweep(root, staging)[0], EXIT_CLEAN)
                self.assertIn('index may be stale', self.reader_says(root))
                with contextlib.redirect_stdout(io.StringIO()):
                    result = index.update_index(root, load_fha_yaml(root), changed=True)
                self.assertEqual(result.data['mode'], 'targeted')
                self.assertEqual(self.questions(root), [f'Census page {i}' for i in range(5)])
                self.assertEqual(self.reader_says(root), '')
                self.assert_same_as_rebuild(root)

    def reader_says(self, root: Path) -> str:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            open_index_db(root, ('search_log',)).close()
        return err.getvalue()

    def test_an_index_rebuilt_during_the_sweep_lists_no_search_twice(self) -> None:
        root = self.archive('a')
        self.sweep_with(root, self.bundles('s', range(5)), 3, lambda: self.rebuild(root))
        self.assertEqual(self.questions(root), ['earlier'] + [f'Census page {i}' for i in range(3)])
        self.assertFalse(index_is_fresh(root))
        with contextlib.redirect_stdout(io.StringIO()):
            index.update_index(root, load_fha_yaml(root), changed=True)
        self.assertEqual(len(self.questions(root)), 6)
        self.assert_same_as_rebuild(root)

    def check_each_search_once(self, root: Path, out: str) -> None:
        """No search is listed twice, the captures filed after the other
        command are not called "in the index", and the index is either right
        or reads as stale and is put right by `fha index --changed`."""
        questions = self.questions(root)
        self.assertEqual(len(questions), len(set(questions)), questions)
        said = out.count('Logged the search in the index')
        self.assertEqual(said + out.count('Logged the search in notes/research-log.md'), 5)
        self.assertEqual(said, len(questions) - 1)     # `earlier` was there before
        if len(questions) < 6:
            self.assertFalse(index_is_fresh(root))
        with contextlib.redirect_stdout(io.StringIO()):
            index.update_index(root, load_fha_yaml(root), changed=True)
        self.assertEqual(self.questions(root), ['earlier'] + [f'Census page {i}' for i in range(5)])
        self.assert_same_as_rebuild(root)

    def test_a_note_saved_by_another_command_during_the_sweep(self) -> None:
        # Updating any note reads the whole log again, and does not say so in
        # the list of indexed files.
        root = self.archive('a')

        def save_a_note() -> None:
            (root / 'notes' / 'discoveries.md').write_text('- A made-up find\n', encoding='utf-8')
            index.update_index(root, load_fha_yaml(root), paths=['notes/discoveries.md'])
        _code, out, _err = self.sweep_with(root, self.bundles('s', range(5)), 3, save_a_note)
        self.check_each_search_once(root, out)

    def test_a_rebuild_that_listed_its_files_before_the_sweep(self) -> None:
        root = self.archive('a')
        listed = index.record_path_manifest(root)

        def rebuild() -> None:
            with mock.patch.object(index, 'record_path_manifest', lambda _root: listed):
                self.rebuild(root)
        _code, out, _err = self.sweep_with(root, self.bundles('s', range(5)), 3, rebuild)
        self.check_each_search_once(root, out)

    def test_an_update_that_commits_just_as_the_sweep_ends(self) -> None:
        # Its rows are in the index; its list of files is written a moment later.
        root, later = self.archive('a'), []

        def update() -> None:
            with mock.patch.object(index, 'update_path_manifest', lambda *args: later.append(args)):
                index.update_index(root, load_fha_yaml(root), changed=True)
        _code, out, _err = self.sweep_with(root, self.bundles('s', range(5)), 5, update)
        for args in later:
            index.update_path_manifest(*args)
        self.assertTrue(later)
        self.assertTrue(index_is_fresh(root))
        self.check_each_search_once(root, out)

    def test_no_other_command_can_change_the_index_while_the_log_is_marked_as_read(self) -> None:
        # A rebuild between the check and the mark could leave later searches
        # out of an index that reads as up to date.
        import _lib
        root, write, locked = self.archive('a'), _lib.write_path_manifest, []

        def write_list(*args) -> None:
            conn = sqlite3.connect(root / '.cache' / 'index.sqlite', timeout=0)
            try:
                conn.execute('BEGIN IMMEDIATE')
                locked.append(False)
            except sqlite3.OperationalError:
                locked.append(True)
            finally:
                conn.close()
            write(*args)
        with mock.patch.object(_lib, 'write_path_manifest', write_list):
            self.sweep(root, self.bundles('s', range(5)))
        self.assertEqual(locked, [True])
        self.assert_same_as_rebuild(root)

    def test_an_entry_typed_during_the_sweep_keeps_the_index_stale(self) -> None:
        root = self.archive('a')

        def type_an_entry() -> None:
            with open(root / LOG, 'a', encoding='utf-8', newline='') as f:
                f.write('\n- date: 2026-01-01\n  question: by hand\n  result: nil\n')
            later = (root / LOG).stat().st_mtime + 5
            os.utime(root / LOG, (later, later))
        self.sweep_with(root, self.bundles('s', range(5)), 3, type_an_entry)
        self.assertFalse(index_is_fresh(root))
        with contextlib.redirect_stdout(io.StringIO()):
            index.update_index(root, load_fha_yaml(root), changed=True)
        self.assertIn('by hand', self.questions(root))
        self.assert_same_as_rebuild(root)

    def test_an_index_that_fails_at_the_end_is_said_and_reads_as_stale(self) -> None:
        root = self.archive('a')
        db = root / '.cache' / 'index.sqlite'

        def damage() -> None:
            for name in ('index.sqlite-wal', 'index.sqlite-shm'):
                (root / '.cache' / name).unlink(missing_ok=True)
            shutil.copy(db, self.tmp / 'kept.sqlite')
            db.write_bytes(b'not a database ' * 100)
        code, _out, err = self.sweep_with(root, self.bundles('s', range(5)), 3, damage)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.logged(root), 5)
        self.assertIn('Run `fha index --changed`', err)
        shutil.copy(self.tmp / 'kept.sqlite', db)
        self.assertFalse(index_is_fresh(root))


if __name__ == '__main__':
    unittest.main()
