"""Tests for `fha capture` (TOOLING_INGESTION §2: the generic recipe and the site recipes).

No network and no third-party HTML library: capture reads HTML handed to it
(here, the anonymized fixtures under tests/fixtures/capture-samples/) and parses
with the stdlib. The CLI's stdin path is exercised by monkeypatching
`sys.stdin`; everything else calls `capture.run_capture` directly.

Run: py -3.14 -m pytest tests/test_capture.py -q
"""

import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import capture
from _lib import (
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    load_fha_yaml,
    read_record,
)

SAMPLES = ROOT / 'tests' / 'fixtures' / 'capture-samples'


def _sample(name: str) -> str:
    return (SAMPLES / f'{name}.html').read_text(encoding='utf-8')


class CaptureTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / 'archive'
        self.archive.mkdir()
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.config = load_fha_yaml(self.archive, strict=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _capture(self, html='', **kwargs) -> int:
        params = dict(url=None, title=None, source_type=None, source_date=None, asset=None)
        params.update(kwargs)
        return capture.run_capture(self.archive, self.config, html=html, **params)

    def _only_stub(self) -> Path:
        stubs = list((self.archive / 'inbox').glob('*.notes.md'))
        self.assertEqual(len(stubs), 1, f'expected exactly one stub, got {stubs}')
        return stubs[0]

    # ── generic recipe ─────────────────────────────────────────────────────────

    def test_generic_stub_frontmatter_and_log_fallback(self) -> None:
        html = ('<html><head><title>Test Page</title>'
                '<link rel="canonical" href="https://example.com/rec/1"></head>'
                '<body><h1>Heading</h1><p>Body text here.</p>'
                '<script>ignored()</script></body></html>')
        rc = self._capture(html, url='https://example.com/rec/1')
        self.assertEqual(rc, EXIT_CLEAN)

        rec = read_record(self._only_stub())
        self.assertEqual(rec['parse_errors'], [])           # stub re-parses cleanly
        self.assertEqual(rec['meta']['title'], 'Test Page')
        self.assertEqual(rec['meta']['source_type'], 'website')
        self.assertEqual(rec['meta']['repository'], 'example.com')
        self.assertEqual(rec['meta']['external_links'][0]['url'], 'https://example.com/rec/1')
        self.assertIn('Body text here.', rec['body'])
        self.assertNotIn('ignored', rec['body'])            # script body dropped

        # No index present -> the search lands in the one research log,
        # notes/research-log.md (SPEC §17c) - no separate capture log.
        log = self.archive / 'notes' / 'research-log.md'
        self.assertFalse((self.archive / '.cache' / 'capture_log.jsonl').exists())
        self.assertFalse((self.archive / 'notes' / 'capture-log.jsonl').exists())
        self.assertTrue(log.exists())
        self.assertIn('repository: example.com', log.read_text(encoding='utf-8'))

    def test_a_page_title_with_a_hash_reads_back_whole(self) -> None:
        # #364: `title: Deed to Lot #4` unquoted would read back as "Deed to
        # Lot". The stub quotes it with the shared `_lib.yaml_inline`.
        import _lib
        self.assertIs(capture._yaml_inline, _lib.yaml_inline)
        self._capture('<html><title>Deed to Lot #4 of block 2</title></html>',
                      url='https://x.test/deed')
        rec = read_record(self._only_stub())
        self.assertEqual(rec['meta']['title'], 'Deed to Lot #4 of block 2')

    def _log_entries(self) -> list[dict]:
        import index
        text = (self.archive / 'notes' / 'research-log.md').read_text(encoding='utf-8')
        return [{k: index._strip_quotes(v) for k, v in e.items()}
                for e in index._parse_md_list_blocks(text)]

    def test_research_log_entry_has_the_spec_shape(self) -> None:
        # SPEC §17c: date, question (the page title), repository, collection
        # when known, terms if any, result `staged <inbox path>`. A title with
        # a colon and quotes must still read back as one value.
        html = _sample('ancestry-record-death-index')
        self._capture(html, url='https://www.ancestry.com/discoveryui-content/view/1:2')
        self._capture('<html><title>Say "hi": a page</title></html>', url='https://x.test/q')
        entries = self._log_entries()
        self.assertEqual(len(entries), 2, entries)
        first, second = entries
        stub_names = sorted(p.name for p in (self.archive / 'inbox').glob('*.notes.md'))
        self.assertTrue(first['result'].startswith('staged inbox/'), first)
        self.assertIn(first['result'][len('staged inbox/'):], stub_names)
        self.assertEqual(first['repository'], 'Ancestry.com')
        self.assertTrue(first['collection'], first)
        self.assertRegex(first['date'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertEqual(second['question'], "Say 'hi': a page")
        self.assertEqual(second['repository'], 'x.test')
        self.assertNotIn('collection', second)               # unknown -> left out
        self.assertNotIn('terms', second)

    def test_search_log_written_when_index_present(self) -> None:
        cache = self.archive / '.cache'
        cache.mkdir()
        conn = sqlite3.connect(str(cache / 'index.sqlite'))
        conn.execute(capture._SEARCH_LOG_DDL)
        conn.commit()
        conn.close()

        rc = self._capture('<html><title>Indexed</title></html>',
                           url='https://site.test/p')
        self.assertEqual(rc, EXIT_CLEAN)

        conn = sqlite3.connect(str(cache / 'index.sqlite'))
        rows = conn.execute(
            'SELECT question, result, path, source_id, years FROM search_log').fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'Indexed')
        self.assertIsNone(rows[0][4])                        # capture never writes years
        self.assertTrue(rows[0][1].startswith('staged inbox/'))
        self.assertIsNone(rows[0][3])                        # no S-id at capture time
        # Always also appended to the research log (durability across a
        # search_log drop/rebuild), even though the index row already exists.
        self.assertTrue((self.archive / 'notes' / 'research-log.md').exists())
        self.assertFalse((self.archive / 'notes' / 'capture-log.jsonl').exists())

    def test_a_log_without_a_final_newline_is_not_glued_onto(self) -> None:
        # A file last saved by hand or by a git merge may not end in a
        # newline; the next capture must start its own entry, or neither
        # search would ever reach "already searched".
        notes = self.archive / 'notes'
        notes.mkdir()
        (notes / 'research-log.md').write_bytes(
            b'- date: 2020-01-01\n  question: earlier\n  result: nil')
        self._capture('<html><title>Later</title></html>', url='https://x.test/later')
        questions = [e.get('question') for e in self._log_entries()]
        self.assertEqual(questions, ['earlier', 'Later'])

    def test_a_capture_keeps_a_fresh_index_fresh_and_a_hand_edit_stales_it(self) -> None:
        # The research log is a freshness input: an entry that arrives another
        # way (typed by hand, a git pull from a second machine) means "already
        # searched" is short until the next fha index. But a capture writes
        # its own row straight into the index, so it must not make a fresh
        # index read stale.
        import index
        from _lib import record_manifest_is_stale
        self._capture('<html><title>First</title></html>', url='https://x.test/1')
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.archive, self.config)
        self.assertFalse(record_manifest_is_stale(self.archive))
        self._capture('<html><title>Second</title></html>', url='https://x.test/2')
        self.assertFalse(record_manifest_is_stale(self.archive))
        log = self.archive / 'notes' / 'research-log.md'
        with open(log, 'a', encoding='utf-8', newline='') as f:
            f.write('\n- date: 2026-01-01\n  question: from the other machine\n')
        future = log.stat().st_mtime + 5
        os.utime(log, (future, future))
        self.assertTrue(record_manifest_is_stale(self.archive))

    def test_a_local_capture_does_not_hide_a_synced_entry(self) -> None:
        # An entry pulled in from another machine, then a capture here. The
        # capture may not mark the whole log as read - the synced entry is
        # still missing from the index, so the index must stay stale until
        # fha index replays it, and then search_log must hold it.
        import index
        from _lib import record_manifest_is_stale
        self._capture('<html><title>First</title></html>', url='https://x.test/1')
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.archive, self.config)
        log = self.archive / 'notes' / 'research-log.md'
        with open(log, 'a', encoding='utf-8', newline='') as f:
            f.write('\n- date: 2026-01-01\n  question: from the other machine\n')
        future = log.stat().st_mtime + 5
        os.utime(log, (future, future))
        self._capture('<html><title>Local</title></html>', url='https://x.test/2')
        self.assertTrue(record_manifest_is_stale(self.archive))
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.archive, self.config)
        self.assertFalse(record_manifest_is_stale(self.archive))
        conn = sqlite3.connect(str(self.archive / '.cache' / 'index.sqlite'))
        try:
            got = [r[0] for r in conn.execute('SELECT question FROM search_log')]
        finally:
            conn.close()
        self.assertIn('from the other machine', got)
        self.assertIn('Local', got)
        self.assertEqual(got.count('First'), 1)              # never double-counted

    def test_old_capture_logs_are_left_alone_and_still_read(self) -> None:
        # An archive from before the one research log still holds its capture
        # history in notes/capture-log.jsonl. Capture never rewrites that
        # history; fha index keeps reading it, so "already searched" still
        # sees every old capture alongside new ones.
        import index
        import report
        cache = self.archive / '.cache'
        cache.mkdir()
        notes = self.archive / 'notes'
        notes.mkdir()
        mid = json.dumps({'date': '2024-01-01', 'question': 'old notes',
                          'result': 'staged inbox/b.notes.md'}) + '\n'
        (notes / 'capture-log.jsonl').write_text(mid, encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self._capture('<html><title>New</title></html>', url='https://n.test/p')
        self.assertEqual((notes / 'capture-log.jsonl').read_text(encoding='utf-8'), mid)
        self.assertIn('notes/research-log.md', out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.archive, self.config)
        conn = sqlite3.connect(str(cache / 'index.sqlite'))
        conn.row_factory = sqlite3.Row
        try:
            got = sorted(r[0] for r in conn.execute(
                "SELECT question FROM search_log WHERE result LIKE 'staged %'"))
            self.assertEqual(got, ['New', 'old notes'])
            # fha report's "recently captured" call-out sees today's capture.
            lines = report._section_search_log(conn, {'vitals_gap_person_ids': []})
        finally:
            conn.close()
        self.assertTrue(any(': New' in ln for ln in lines), lines)

    def test_flag_overrides_and_unknown_type_refused(self) -> None:
        html = '<html><title>Original</title></html>'
        rc = self._capture(html, url='https://x.test/p', title='My Title',
                           source_type='newspaper', source_date='1880')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['title'], 'My Title')
        self.assertEqual(meta['source_type'], 'newspaper')
        self.assertEqual(meta['source_date'], '1880')

        shutil.rmtree(self.archive / 'inbox')
        rc = self._capture(html, source_date='about 1880')
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual(read_record(self._only_stub())['meta']['source_date'], '1880~')

        shutil.rmtree(self.archive / 'inbox')
        rc = self._capture(html, source_date='June 1880')
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertEqual(read_record(self._only_stub())['meta']['source_date'], '1880-06')

        with self.assertRaises(capture.CaptureError) as type_ctx:
            self._capture(html, source_type='not-a-type')
        self.assertIn('source category', str(type_ctx.exception))
        self.assertIn('census', str(type_ctx.exception))
        self.assertIn('photo', str(type_ctx.exception))

        with self.assertRaises(capture.CaptureError) as date_ctx:
            self._capture(html, source_date='last summer')
        self.assertIn('date the archive can read', str(date_ctx.exception))
        self.assertIn('1880-06-15', str(date_ctx.exception))

    def test_dry_run_writes_nothing(self) -> None:
        asset = self.tmp / 'scan.jpg'
        asset.write_bytes(b'image')
        rc = self._capture('<html><title>Preview</title></html>',
                           url='https://x.test/p', asset=asset, dry_run=True)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertFalse((self.archive / 'inbox').exists())
        self.assertFalse((self.archive / '.cache').exists())

    def test_cli_write_failure_returns_tool_failure(self) -> None:
        args = SimpleNamespace(
            root=str(self.archive), url='https://x.test/p', title=None,
            source_type=None, source_date=None, asset=None, dry_run=False,
        )
        with (
            mock.patch('capture._read_html', return_value='<html><title>Fail</title></html>'),
            mock.patch.object(capture.Path, 'write_text', side_effect=OSError('disk full')),
        ):
            rc = capture._run_capture(args)
        self.assertEqual(rc, EXIT_FAILURE)
        self.assertFalse(list((self.archive / 'inbox').glob('*.notes.md')))

    def _mode_conflict_rc(self, **flags) -> tuple[int, str]:
        args = SimpleNamespace(root=str(self.archive), **flags)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = capture._run_capture(args)
        return rc, err.getvalue()

    def test_ingest_with_page_flag_refuses_and_stages_nothing(self) -> None:
        rc, err = self._mode_conflict_rc(ingest=True, url='https://x.test/p')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--url', err)
        self.assertIn('--ingest', err)
        self.assertIn('two separate commands', err)
        self.assertFalse(list((self.archive / 'inbox').glob('*.notes.md')))

    def test_host_with_page_flag_refuses(self) -> None:
        rc, err = self._mode_conflict_rc(host=True, title='Stray Title')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--title', err)
        self.assertIn('--host', err)

    def test_install_host_option_on_ingest_refuses(self) -> None:
        rc, err = self._mode_conflict_rc(ingest=True, extension_id='abc123')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--extension-id', err)
        self.assertIn('--ingest', err)

    def test_two_mode_flags_refuse(self) -> None:
        rc, err = self._mode_conflict_rc(host=True, ingest=True)
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--ingest', err)
        self.assertIn('--host', err)

    def test_path_with_url_refuses_and_writes_nothing(self) -> None:
        # --path is mutually exclusive with the capture-from-page flow.
        rc, err = self._mode_conflict_rc(path='C:/photos/x.jpg', url='https://x.test/p')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--path', err)
        self.assertIn('--url', err)
        self.assertIn('two separate commands', err)
        self.assertFalse((self.archive / 'inbox').exists())

    def test_path_with_asset_refuses(self) -> None:
        rc, err = self._mode_conflict_rc(path='C:/photos/x.jpg', asset='scan.html')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--path', err)
        self.assertIn('--asset', err)

    def test_note_without_path_refuses(self) -> None:
        # --note only means something alongside --path.
        rc, err = self._mode_conflict_rc(note='a note with nowhere to go')
        self.assertEqual(rc, EXIT_ERRORS)
        self.assertIn('--note', err)

    def test_path_with_title_is_allowed(self) -> None:
        # --title is shared between page capture and --path (it labels either).
        rc, err = self._mode_conflict_rc(ingest=True, path='C:/photos/x.jpg')
        self.assertEqual(rc, EXIT_ERRORS)  # path vs ingest still conflicts...
        self.assertIn('--path', err)
        # ...but --title alongside --path alone is NOT a mode conflict.
        args = SimpleNamespace(
            root=str(self.archive), path=str(self.tmp / 'missing.jpg'),
            title='My Photo', note=None, dry_run=True,
        )
        err2 = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err2):
            rc2 = capture._run_capture(args)
        self.assertEqual(rc2, EXIT_CLEAN)
        self.assertNotIn('--title', err2.getvalue())

    def test_asset_copied_with_matching_stem(self) -> None:
        asset = self.tmp / 'scan.jpg'
        asset.write_bytes(b'\xff\xd8\xff jpeg-ish')
        rc = self._capture('<html><title>Photo Page</title></html>',
                           url='https://x.test/p', asset=asset)
        self.assertEqual(rc, EXIT_CLEAN)
        stub = self._only_stub()
        # Stub and asset share a stem so they pair by basename (SPEC §12.1).
        copied = stub.with_name(stub.name[:-len('.notes.md')] + '.jpg')
        self.assertTrue(copied.exists())
        self.assertEqual(copied.read_bytes(), b'\xff\xd8\xff jpeg-ish')

    def test_asset_collision_affects_stub_stem(self) -> None:
        inbox = self.archive / 'inbox'
        inbox.mkdir()
        (inbox / 'photo-page.jpg').write_bytes(b'existing')
        asset = self.tmp / 'scan.jpg'
        asset.write_bytes(b'new')

        rc = self._capture('<html><title>Photo Page</title></html>',
                           url='https://x.test/p', asset=asset)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((inbox / 'photo-page-2.notes.md').exists())
        self.assertTrue((inbox / 'photo-page-2.jpg').exists())
        self.assertEqual((inbox / 'photo-page.jpg').read_bytes(), b'existing')

    def test_slug_collision_uniquifies(self) -> None:
        html = '<html><title>Same Title</title></html>'
        self._capture(html, url='https://x.test/1')
        self._capture(html, url='https://x.test/2')
        stubs = sorted(p.name for p in (self.archive / 'inbox').glob('*.notes.md'))
        self.assertEqual(stubs, ['same-title-2.notes.md', 'same-title.notes.md'])

    def test_cli_reads_utf8_stdin(self) -> None:
        # The CLI decodes stdin as UTF-8 (not the locale codec) - an en-dash in
        # a piped page must survive into the stub.
        raw = '<html><title>Smith–Jones</title></html>'.encode('utf-8')

        class _FakeStdin:
            buffer = io.BytesIO(raw)
            def isatty(self):  # noqa: D401 - piped, not a terminal
                return False

        orig = sys.stdin
        sys.stdin = _FakeStdin()
        try:
            rc = capture._standalone_main(['--root', str(self.archive),
                                           '--url', 'https://x.test/p'])
        finally:
            sys.stdin = orig
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('Smith–Jones', self._only_stub().read_text(encoding='utf-8'))

    def test_generic_prefers_ogtitle_over_junk_page_title(self) -> None:
        # EX19 shape: og:title is clean; page.title is a print-shop run-on.
        rc = self._capture(_sample('open-archive-luna'),
                           url='https://maps.example.com/luna/detail/9981')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['title'], 'National City and Vicinity')
        self.assertEqual(meta['source_date'], '1887')        # harvested from og:description

    def test_generic_strips_site_suffix_and_harvests_title_year(self) -> None:
        # EX18 shape: no og:title; strip the " | Site" chrome and harvest the
        # year from the title.
        rc = self._capture(_sample('open-archive-islandora'),
                           url='https://digital.example.edu/items/fairview-1910')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['title'], 'Panoramic map of Fairview, 1910')
        self.assertEqual(meta['source_date'], '1910')

    # ── site recipes ───────────────────────────────────────────────────

    def test_recipe_detection_is_mutually_exclusive(self) -> None:
        recipes = capture._load_site_recipes()
        names = {getattr(m, 'SOURCE_NAME', m.__name__): m for m in recipes}
        self.assertEqual(set(names), {'Ancestry', 'FamilySearch', 'Newspapers.com', 'FindAGrave', 'WVCulture',
                                      'InternetArchive', 'WikiTree'})

        urls = {
            'Ancestry': 'https://www.ancestry.com/discoveryui-content/view/1:2',
            'FamilySearch': 'https://www.familysearch.org/ark:/61903/1:1:X',
            'Newspapers.com': 'https://www.newspapers.com/clip/1/x/',
            'FindAGrave': 'https://www.findagrave.com/memorial/1/x',
            'WVCulture': 'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148&ImageNumber=2530',
            'InternetArchive': 'https://archive.org/details/historyofamadorc00maso/page/n20',
            'WikiTree': 'https://www.wikitree.com/wiki/Hartley-6084',
        }
        samples = {
            'Ancestry': _sample('ancestry'),
            'FamilySearch': _sample('familysearch'),
            'Newspapers.com': _sample('newspapers'),
            'FindAGrave': _sample('findagrave'),
            'WVCulture': _sample('wvculture-view'),
            'InternetArchive': _sample('archiveorg-bookreader'),
            'WikiTree': _sample('wikitree-profile'),
        }
        # Each recipe detects its own sample and rejects the others.
        for owner, mod in names.items():
            for site, html in samples.items():
                detected = mod.detect(html, urls[site])
                self.assertEqual(detected, owner == site,
                                 f'{owner}.detect on {site} sample was {detected}')

    def test_ancestry_recipe(self) -> None:
        rc = self._capture(_sample('ancestry'),
                           url='https://www.ancestry.com/discoveryui-content/view/1:2')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_type'], 'census')
        self.assertEqual(meta['repository'], 'Ancestry.com')
        self.assertIn('Calvin Hartley', meta['people'])
        self.assertIn('Edith Hartley', meta['people'])
        self.assertEqual(meta['source_date'], '1880')

    def test_ancestry_imageviewer_grid_people_and_hint_title(self) -> None:
        # EX5 shape: no household <table>; the detail panel is a grid of
        # grid-cell divs (Surname/Given Name columns). The grid reader recovers
        # the people the table path returns [] for, and the tree-hint <h1> is
        # kept out of the title.
        rc = self._capture(_sample('ancestry-imageviewer'),
                           url='https://www.ancestry.com/imageviewer/collections/2442/images/x')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_type'], 'census')
        self.assertEqual(meta['source_date'], '1940')
        self.assertIn('Calvin Hartley', meta['people'])           # Given Name + Surname
        self.assertIn('Edith Hartley', meta['people'])
        self.assertNotIn('Given Name', meta['people'])            # label never leaks
        self.assertNotIn('Surname', meta['people'])
        self.assertNotIn('Does', meta['title'])                   # hint prompt not the title

    # ── TI-066 / TI-067: today's record layout ─────────────────────────────────
    # The <h1> is the person and the collection lives only in <title>; the old
    # reading took the <h1> as the collection, so every record typed `website`
    # and dated from whatever year came first on the page.

    def test_ancestry_record_layout_census_is_a_census(self) -> None:
        rc = self._capture(_sample('ancestry-record-census'),
                           url='https://www.ancestry.com/search/collections/90001/records/1000001')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['title'], 'Calvin Hartley - 1880 United States Federal Census')
        self.assertEqual(meta['source_type'], 'census')
        self.assertEqual(meta['source_date'], '1880')
        self.assertNotIn('source_class', meta)           # a census is filed as original
        for name in ('Calvin Hartley', 'Harriet Hartley', 'Warren Hartley', 'Edith Hartley'):
            self.assertIn(name, meta['people'])

    def test_ancestry_record_layout_death_index_is_an_undated_vital_record(self) -> None:
        rc = self._capture(_sample('ancestry-record-death-index'),
                           url='https://www.ancestry.com/search/collections/90002/records/2000001')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['title'], 'Ethel Hartley - California, U.S., Death Index, 1940-1997')
        self.assertEqual(meta['source_type'], 'vital-record')
        # An index entry is not dated by her death (SPEC §14: the date OF the
        # source) - nor by the 1940 its collection opens with. The death date
        # stays in the text, for a claim.
        self.assertNotIn('source_date', meta)
        self.assertEqual(meta['source_class'], 'derivative')       # an index entry
        self.assertIn('7 Jan 1957', read_record(self._only_stub())['body'])

    def test_ancestry_citation_keeps_every_date_but_a_bare_year_the_title_names(self) -> None:
        """PR #258 round 3: the citation dropped a real date whose year opened
        the collection's range - a death on 1940-01-07 in "Death Index,
        1940-1997" lost its date. Only a bare year the title already names on
        its own is dropped ("1880 United States Federal Census. 1880.")."""
        from capture_recipes import ancestry
        # The death record itself (not an index, which is undated): its date
        # is the death's, whatever year the collection's range opens with.
        html = _sample('ancestry-record-death-index').replace('Death Index', 'Death Records')
        for day in ('1940-01-07', '1997-01-07', '1957-01-07'):
            r = ancestry.extract(html.replace('1957', day[:4]),
                                 'https://www.ancestry.com/search/collections/90002/records/2000001')
            self.assertEqual(r['source_date'], day)
            self.assertIn(f'1940-1997. {day}. Ancestry.com.', r['citation'])
        # The index entry carries no date, so its citation names none.
        r = ancestry.extract(_sample('ancestry-record-death-index'),
                             'https://www.ancestry.com/search/collections/90002/records/2000001')
        self.assertIsNone(r['source_date'])
        self.assertIn('1940-1997. Ancestry.com.', r['citation'])
        r = ancestry.extract(_sample('ancestry-record-census'),
                             'https://www.ancestry.com/search/collections/90001/records/1000001')
        self.assertEqual(r['source_date'], '1880')
        self.assertIn('Calvin Hartley - 1880 United States Federal Census. Ancestry.com.', r['citation'])
        # A bare year the title gives only as one end of a range is kept.
        self.assertFalse(ancestry._year_already_in_title('1917', 'U.S., WWI Draft Cards, 1917-1918'))
        self.assertTrue(ancestry._year_already_in_title('1880', '1880 United States Federal Census'))

    def test_ancestry_shared_photo_page_gives_no_people_and_no_text(self) -> None:
        """PR #258 rounds 4-5: a shared photo's page lists the other members
        who saved it - here as a table, which the recipe reads people from on
        every other Ancestry page. On a shared photo it reads none, and keeps
        none of the page's words as the stub's text: the photo's people and
        words come from the capture add-on, which stops at that list."""
        from capture_recipes import ancestry
        html = ('<html><head><title>Hartley farm</title></head><body><h3>Saved by</h3><table><tr><th>Name</th>'
                '<th>Relationship</th></tr><tr><td>Cousin Member One</td><td>3rd cousin</td></tr>'
                '<tr><td>Cousin Member Two</td><td>friend</td></tr></table>'
                '<p>Originally added by <a>cousin_member_three</a></p></body></html>')
        r = ancestry.extract(html, 'https://www.ancestry.com/mediaui-viewer/tree/1/person/2/media/'
                                   '7c0ffee0-1234-4abc-8def-0123456789ab')
        self.assertEqual(r['people'], [])
        self.assertEqual(r['body'], '')
        self.assertNotIn('Cousin Member', r['citation'])
        # Any other Ancestry page still gives its table's people.
        r = ancestry.extract(html, 'https://www.ancestry.com/family-trees/1/people/2/facts')
        self.assertIn('Cousin Member One', r['people'])

    def test_ancestry_shared_photo_is_titled_by_its_tab_never_by_its_heading(self) -> None:
        """PR #258 round 10 (audit W): with no title from the capture, a shared
        photo's page gives its tab title - never its <h1> or og:title, which can
        name the sharer's tree - and no links found in its body."""
        from capture_recipes import ancestry
        html = ('<html><head><title>Hartley farm | Ancestry</title><meta property="og:title" content="A tree">'
                '<meta property="og:image" content="https://www.ancestry.com/banner.jpg"></head><body>'
                "<h1>cousin_member_one's Hartley-Whitcombe Tree</h1>"
                '<p>https://www.newspapers.com/clip/1234/cousin-clip/</p></body></html>')
        url = 'https://www.ancestry.com/mediaui-viewer/tree/1/person/2/media/7c0ffee0-1234-4abc-8def-0123456789ab'
        r = ancestry.extract(html, url)
        self.assertEqual(r['title'], 'Hartley farm')
        self.assertEqual(r['citation'], 'Hartley farm. Ancestry.com. ' + url)
        self.assertEqual(r['external_links'], [{'url': url}])
        self.assertNotIn('Tree', r['collection'])

    def test_ancestry_citation_reads_a_range_however_it_is_joined(self) -> None:
        """PR #258 round 4 (audit J): "1940 - 1997", "1865 to 1925" and
        "1908—1932" were read as single years, so a date of 1940, 1925 or
        1908 was dropped from the citation as if the title already said it."""
        from capture_recipes import ancestry
        for year, title in (('1940', 'California, U.S., Death Index, 1940 - 1997'),
                            ('1997', 'California, U.S., Death Index, 1940 - 1997'),
                            ('1865', 'Kansas State Census Collection, 1865 to 1925'),
                            ('1925', 'Kansas State Census Collection, 1865 to 1925'),
                            ('1908', 'Fairview Gazette, 1908—1932'),
                            ('1932', 'Fairview Gazette, 1908—1932'),
                            ('1880', 'Ledger, 1880–1890'),
                            ('1917', 'Draft Cards, 1917/1918')):
            self.assertFalse(ancestry._year_already_in_title(year, title), (year, title))
        # Named on its own - and once more after a range - it is the title's.
        self.assertTrue(ancestry._year_already_in_title('1880', 'Census of 1880, Fairview'))
        self.assertTrue(ancestry._year_already_in_title('1880', '1870-1875 survey; the 1880 census'))

    def test_ancestry_shared_photo_is_never_dated_from_the_page(self) -> None:
        """PR #258 round 3 (Codex PRRT_kwDOS6vm6c61wZYE): an undated shared
        photo was filed with a linked relative's birth year - 1840, from
        "Thomas Hartley 1840-1910" - as its date. A shared photo's date is the
        one its Details give (sent by the add-on), or unknown."""
        from capture_recipes import ancestry
        html = ('<html><head><title>Thomas and Margaret on the porch</title></head><body>'
                '<aside><h2>Details</h2><h3>Linked to</h3><ul><li>Thomas Hartley 1840–1910</li></ul>'
                '<p>Originally added by <a>hartley_family_tree</a> on 3 Mar 2015</p></aside></body></html>')
        r = ancestry.extract(html, 'https://www.ancestry.com/mediaui-viewer/tree/90000001/person/90000002/media/'
                                   '7c0ffee0-1234-4abc-8def-0123456789ab')
        self.assertIsNone(r['source_date'])
        self.assertEqual(r['source_type'], 'photo')
        self.assertNotIn('1840', r['citation'])
        self.assertNotIn('2015', r['citation'])

    def test_ancestry_record_layout_ignores_seen_it_badges(self) -> None:
        # TI-067: a page saved with the Seen It add-on's badges reads as if they
        # were not there - no badge text in the people or the stub body.
        rc = self._capture(_sample('ancestry-record-census'),
                           url='https://www.ancestry.com/search/collections/90001/records/1000001')
        self.assertEqual(rc, EXIT_CLEAN)
        stub = self._only_stub()
        text = stub.read_text(encoding='utf-8')
        for badge in ('Captured, not filed', 'Seen 1', 'Nothing here', 'Not in archive'):
            self.assertNotIn(badge, text)
        self.assertIn('Warren Hartley', read_record(stub)['meta']['people'])  # the marked row stays

    def test_ancestry_hints_shared_table(self) -> None:
        # One case table for the recipe and the companion
        # (browser-companion/tests/test-ancestry.js runs the same rows).
        from capture_recipes import ancestry
        cases = json.loads((SAMPLES / 'ancestry-hints.json').read_text(encoding='utf-8'))
        for value, want in cases['dates']:
            self.assertEqual(ancestry._date_to_edtf(value), want, value)
        for case in cases['records']:
            got = ancestry._record_hints(case['collection'], [tuple(f) for f in case['fields']])
            want = case['expect']
            self.assertEqual(got, {'source_type': want['sourceType'], 'source_date': want['sourceDate'],
                                   'source_class': want['sourceClass']}, case['collection'])

    def test_seen_it_stripper_keeps_the_page_otherwise_intact(self) -> None:
        from capture_recipes import ancestry
        html = ('<p class="nsi-ruled-out">Row &amp; more<br>next</p>'
                '<span class="nsi-pills"><span class="nsi-pill">Seen</span><img src="x"></span>'
                '<div id="nsi-anc-badge"><b>badge</b></div><!-- c --><i>end</i>')
        self.assertEqual(ancestry._strip_seen_it(html),
                         '<p class="nsi-ruled-out">Row &amp; more<br>next</p><!-- c --><i>end</i>')
        self.assertEqual(ancestry._strip_seen_it('<p>no badges</p>'), '<p>no badges</p>')
        self.assertEqual(ancestry._strip_seen_it(''), '')

    def test_ancestry_offsite_index_pointer(self) -> None:
        # An Ancestry "Index" record embedding a Newspapers.com clip URL surfaces
        # it as an external link so the reviewer can go upstream (WS B.5).
        html = ('<html><head><meta property="og:site_name" content="Ancestry">'
                '<meta property="og:title" content="California Newspapers Index">'
                '</head><body><a href="https://www.newspapers.com/clip/152871046/">'
                'View on Newspapers.com</a></body></html>')
        rc = self._capture(html, url='https://www.ancestry.com/search/collections/9/records/5')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        urls = [link['url'] for link in meta['external_links']]
        self.assertIn('https://www.newspapers.com/clip/152871046/', urls)

    def test_familysearch_recipe(self) -> None:
        rc = self._capture(_sample('familysearch'),
                           url='https://www.familysearch.org/ark:/61903/1:1:X')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_type'], 'vital-record')
        self.assertEqual(meta['repository'], 'FamilySearch')
        self.assertIn('Harriet Webb', meta['people'])

    def test_familysearch_bare_film_image_names_film_image_and_ark(self) -> None:
        # A deed found by paging an unindexed film (ark 3:1, no record behind
        # it): the stub's citation names the film, image number and 3:1 link,
        # so it reads right even when the add-on's own hints are missing.
        # The fixture is the live viewer's header (2026-11-22): there "Film #"
        # is the DGS number, padded to nine digits, not the microfilm number.
        ark = 'https://www.familysearch.org/ark:/61903/3:1:3Q9M-CSVG-HDJG?lang=en&i=10'
        rc = self._capture(_sample('familysearch-film-image'), url=ark)
        self.assertEqual(rc, EXIT_CLEAN)
        text = self._only_stub().read_text(encoding='utf-8')
        citation = ' '.join(text.split('citation:', 1)[1].split('repository:', 1)[0].split())
        self.assertRegex(citation, r'^> "Deeds, 1785-1851," images, FamilySearch \(https://www\.familysearch\.org/ark:/61903/'
                                   r'3:1:3Q9M-CSVG-HDJG : accessed [\d-]+\); citing DGS 8129459\.$')
        self.assertNotIn('film 008129459', text)  # the viewer's "Film #" is never cited as the film
        self.assertNotIn('ark:/61903/3:1:3Q9M-CSVG-HDJG;', text)  # the page title's ark tail is not in the title
        self.assertNotIn('?i=10', citation)  # the citation links the image, not the viewer's position

    def test_familysearch_bare_film_image_with_no_film_text_leaves_parts_out(self) -> None:
        rc = self._capture('<html><head><title>Will book B | FamilySearch</title></head><body></body></html>',
                           url='https://www.familysearch.org/ark:/61903/3:1:HRT2-FILM2')
        self.assertEqual(rc, EXIT_CLEAN)
        text = self._only_stub().read_text(encoding='utf-8')
        self.assertIn('"Will book B," images, FamilySearch (https://www.familysearch.org/ark:/61903/3:1:HRT2-FILM2', text)
        self.assertNotIn('citing', text)
        from capture_recipes import familysearch as fsrecipe
        for page_title in ('Will book B - FamilySearch', 'Will book B | FamilySearch',
                           'Will book B; ark:/61903/3:1:HRT2-FILM2', 'Will book B – Film # 008129459'):
            self.assertEqual(fsrecipe._TITLE_TAIL_RE.sub('', page_title), 'Will book B', page_title)

    def test_familysearch_viewer_opened_from_a_record_is_still_a_record_page(self) -> None:
        from capture_recipes import familysearch as fsrecipe
        self.assertTrue(fsrecipe._ark_image(
            'https://www.familysearch.org/ark:/61903/3:1:HRT2-FILM1'))
        self.assertFalse(fsrecipe._ark_image(
            'https://www.familysearch.org/ark:/61903/3:1:X?personArk=%2Fark%3A%2F61903%2F1%3A1%3AHRT1-CEN1'))
        self.assertFalse(fsrecipe._ark_image('https://www.familysearch.org/ark:/61903/1:1:HRT1-CEN1'))

    def test_familysearch_recipe_label_value_fact_table(self) -> None:
        # A tree-person page lists facts as label/value rows (`Name | value`,
        # `Father's Name | value`) rather than the record-detail column shape;
        # the value cells must be read as people, not the labels themselves.
        rc = self._capture(_sample('familysearch-tree-person'),
                           url='https://www.familysearch.org/tree/person/details/ABCD-123')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertIn('John Smith', meta['people'])
        self.assertIn('William Smith', meta['people'])
        self.assertIn('Mary Smith', meta['people'])
        self.assertNotIn("Father's Name", meta['people'])
        self.assertNotIn("Mother's Name", meta['people'])
        self.assertNotIn('Birth Date', meta['people'])       # fact label, not a person

    def test_familysearch_content_page_grid_people(self) -> None:
        # EX13 shape: React content panel, no table. The subject comes from the
        # "Given Name:/Surname:" text and the household from the "Others on This
        # Record" data-testid names. title/date/type already work; people was [].
        rc = self._capture(_sample('familysearch-content'),
                           url='https://www.familysearch.org/ark:/61903/3:1:XXYY-ZZZ')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_type'], 'census')
        self.assertEqual(meta['source_date'], '1860')
        self.assertIn('William W Hartley', meta['people'])         # subject, not []
        self.assertIn('Caleb C Hartley', meta['people'])           # household member
        self.assertNotIn('Given Name', meta['people'])            # label never leaks

    def test_familysearch_index_page_title_collection_split(self) -> None:
        # EX14 shape: the <title> is the person with the collection quoted; the
        # split recovers the collection so the type re-derives (vital-record,
        # not the generic 'website') and the person is captured, not the labels.
        rc = self._capture(_sample('familysearch-index'),
                           url='https://www.familysearch.org/ark:/61903/1:1:AAAA-111')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_type'], 'vital-record')
        # An index entry: neither its birth date nor the index's first year.
        self.assertNotIn('source_date', meta)
        self.assertEqual(meta['source_class'], 'derivative')
        self.assertEqual(meta['title'], 'California, Birth Index, 1905-1995')
        self.assertIn('Warren B Hartley', meta['people'])
        self.assertNotIn('Event Type', meta['people'])
        self.assertNotIn('Event Place', meta['people'])

    # ── TI-066 on FamilySearch: the record's own event, never the collection's first year ──

    def _fs_record_page(self, person: str, collection: str, body: str) -> str:
        """A FamilySearch record page as saved: the person and the collection
        in <title>, the record's facts in its text (label, then value)."""
        return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
                f'<title>{person}, "{collection}"</title>'
                '<meta property="og:site_name" content="FamilySearch"></head>'
                f'<body><h1>{person}</h1><div class="facts">{body}</div>'
                '<footer>© 2026 by Intellectual Reserve</footer></body></html>')

    def test_familysearch_record_dated_by_its_own_event(self) -> None:
        cases = [
            ('Calvin Hartley', 'Kansas, County Marriages, 1855-1911',
             '<span>Event Type</span> <strong>Marriage</strong> <span>Event Date</span> <strong>12 October 1866</strong>'
             ' <span>Event Place</span> <strong>Fairview, Breton, Kansas</strong>',
             'vital-record', '1866-10-12', None),
            ('Ethel Hartley', 'California, County Birth and Death Records, 1849-1980',
             '<span>Birth Date</span> <strong>24 Mar 1902</strong> <span>Event Type</span> <strong>Death</strong>'
             ' <span>Event Date</span> <strong>7 Jan 1957</strong>',
             'vital-record', '1957-01-07', None),
            ('Calvin Hartley', 'United States, Census, 1880',
             '<span>Event Type</span> <strong>Census</strong> <span>Event Date</span> <strong>1880</strong>',
             'census', '1880', None),
            ('Ethel Hartley', 'California Death Index, 1940-1997',
             '<span>Event Type</span> <strong>Death</strong> <span>Event Date</span> <strong>7 Jan 1957</strong>',
             'vital-record', None, 'derivative'),        # an index: never dated by the death
            # Nothing dated on the page: no date at all, never 1850.
            ('Warren Hartley', 'California, Marriages, 1850-1952', '<span>Event Type</span> <strong>Marriage</strong>',
             'vital-record', None, None),
        ]
        for i, (person, collection, body, stype, sdate, sclass) in enumerate(cases):
            with self.subTest(collection=collection):
                for stub in list((self.archive / 'inbox').glob('*.notes.md')):
                    stub.unlink()
                rc = self._capture(self._fs_record_page(person, collection, body),
                                   url=f'https://www.familysearch.org/ark:/61903/1:1:HRT1-TST{i}')
                self.assertEqual(rc, EXIT_CLEAN)
                meta = read_record(self._only_stub())['meta']
                self.assertEqual(meta['source_type'], stype)
                self.assertEqual(str(meta['source_date']) if 'source_date' in meta else None, sdate)
                self.assertEqual(meta.get('source_class'), sclass)

    def test_familysearch_label_colon_value_layout(self) -> None:
        # PR #214 review (Codex 4500422483): FamilySearch also draws a record's
        # facts one per line as "Label: Value" (the content panel,
        # familysearch-content.html); the colon must not hide the date.
        html = self._fs_record_page(
            'Ethel Hartley', 'California Death Index, 1940-1997',
            '<div>Event Type: Death</div><div>Event Date: 7 Jan 1957</div>'
            '<div>Birth Date: 24 Mar 1902</div><div>Event Place: Riverside</div>')
        rc = self._capture(html, url='https://www.familysearch.org/ark:/61903/1:1:HRT1-COL1')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_class'], 'derivative')
        self.assertNotIn('source_date', meta)        # an index entry: its death stays a fact
        # ...and the documented content-panel fixture, opened as a record.
        for stub in list((self.archive / 'inbox').glob('*.notes.md')):
            stub.unlink()
        from capture_recipes import familysearch
        page = _sample('familysearch-content').replace(
            '<div>Census Date: 1860</div>', '<div>Event Type: Residence</div><div>Residence Date: 1861</div>')
        r = familysearch.extract(page, 'https://www.familysearch.org/ark:/61903/1:1:HRT1-COL2')
        self.assertEqual(r['source_date'], '1861')   # its own Residence date, not the 1860 in its name

    def test_familysearch_record_falls_back_to_its_own_description_date(self) -> None:
        # PR #214 audit #5: a record whose facts give no date still has its own
        # date in og:description ("Marriage on 14 June 1898 in Fairview.
        # Collection: County Marriages, 1865-1950."): that, never the
        # collection's years. The repo's familysearch.html fixture filed 1898.
        rc = self._capture(_sample('familysearch'),
                           url='https://www.familysearch.org/ark:/61903/1:1:ABCD-123')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(str(meta['source_date']), '1898-06-14')
        self.assertTrue(str(meta['source_date']).startswith('1898'))
        from capture_recipes import familysearch
        self.assertIsNone(familysearch._description_date(
            'Collection: County Marriages, 1865-1950.', 'County Marriages, 1865-1950'))
        self.assertIsNone(familysearch._description_date('Records from 1850-1952 and 1930-Current.', None))
        self.assertEqual(familysearch._description_date('Death in 1957. Collection: X, 1940-1997', 'X, 1940-1997'),
                         '1957')

    def test_familysearch_description_date_when_no_collection_is_named(self) -> None:
        # PR #214 review (Codex 4500491554): without its fs:collection tag the
        # page's "collection" falls back to the whole og:description; cutting
        # that out before reading the date erased the date with it.
        html = _sample('familysearch').replace(
            '<meta name="fs:collection" content="County Marriages, 1865-1950">', '')
        self.assertNotIn('fs:collection', html)
        rc = self._capture(html, url='https://www.familysearch.org/ark:/61903/1:1:ABCD-123')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(str(meta['source_date']), '1898-06-14')

    def test_familysearch_page_saved_with_seen_it_badges(self) -> None:
        # TI-067 on FamilySearch: Seen It's pills on a saved page are not the record.
        html = self._fs_record_page(
            'Calvin Hartley', 'United States, Census, 1880',
            '<span>Event Type</span> <strong>Census</strong> <span>Event Date</span> <strong>1880</strong>'
            '<span class="nsi-pills"><span class="nsi-pill nsi-captured">Captured, not filed</span></span>'
            '<div id="nsi-fs-badge"><span class="nsi-pill nsi-seen">Seen 2x</span></div>')
        rc = self._capture(html, url='https://www.familysearch.org/ark:/61903/1:1:HRT1-TSTS')
        self.assertEqual(rc, EXIT_CLEAN)
        text = self._only_stub().read_text(encoding='utf-8')
        self.assertNotIn('Captured, not filed', text)
        self.assertNotIn('Seen 2x', text)

    def test_newspapers_recipe(self) -> None:
        rc = self._capture(_sample('newspapers'),
                           url='https://www.newspapers.com/clip/1/x/')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_type'], 'newspaper')
        self.assertEqual(meta['repository'], 'The Fairview Gazette')
        # The paper's name also goes in `newspaper:` (SPEC §14), the line the
        # family site's newspaper card reads.
        self.assertEqual(meta['newspaper'], 'The Fairview Gazette')
        # No "Mon DD, YYYY" phrase in og:description here → year-only fallback
        # (proves the harvest_date path still fires).
        self.assertEqual(meta['source_date'], '1898')

    def test_newspapers_page_saved_with_seen_it_badges(self) -> None:
        # #357: a clipping saved by hand with Seen It running, and no
        # description of its own. Its badge ("Seen 3x · last Nov 8, 2025")
        # is not the newspaper: never the body, and never the date.
        html = ('<html><head><title>Hartley Notice - The Fairview Gazette</title>'
                '<meta property="og:site_name" content="Newspapers.com"></head><body>'
                '<h1>The Fairview Gazette</h1><article><p>MARRIED - Mr. Orrin Pell to Miss '
                'Ada Webb.</p></article>'
                '<div id="nsi-page-badge"><span class="nsi-pills">'
                '<span class="nsi-pill nsi-archive">📚 Page in archive</span>'
                '<span class="nsi-pill nsi-seen">Seen 3× · last Nov 8, 2025</span></span>'
                '<span class="nsi-marks"><button class="nsi-mark">✓ Nothing here</button></span>'
                '</div></body></html>')
        rc = self._capture(html, url='https://www.newspapers.com/clip/1/x/')
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertIn('Orrin Pell', rec['body'])
        for badge in ('Page in archive', 'Seen 3', 'Nothing here', '2025'):
            self.assertNotIn(badge, rec['body'])
        self.assertNotIn('source_date', rec['meta'])

    def test_newspapers_article_url_keeps_the_clip_link(self) -> None:
        # Today's clipping address is /article/{slug}/{id}/; the upstream clip
        # link must still be recovered from it, as from the older /clip/{id}/.
        from capture_recipes.newspapers import _clip_id
        self.assertEqual(_clip_id(
            'https://www.newspapers.com/article/the-fairview-gazette-obituary-hartley/123456/'), '123456')
        self.assertEqual(_clip_id('https://www.newspapers.com/article/123456/'), '123456')
        self.assertEqual(_clip_id('https://www.newspapers.com/clip/42/x/'), '42')
        self.assertIsNone(_clip_id('https://www.newspapers.com/image/987654/'))
        rc = self._capture(_sample('newspapers'),
                           url='https://www.newspapers.com/article/the-gazette-x/987654/')
        self.assertEqual(rc, EXIT_CLEAN)
        urls = [l['url'] for l in read_record(self._only_stub())['meta']['external_links']]
        self.assertIn('https://www.newspapers.com/clip/987654/', urls)

    def test_newspapers_wholepage_full_date_and_clean_citation(self) -> None:
        # EX3 shape: nav-style og:title, full date in og:description, no clip id.
        rc = self._capture(_sample('newspapers-wholepage'),
                           url='https://www.newspapers.com/image/1046785212/')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_date'], '1884-08-07')        # full ISO date
        # The nav-style page title is not quoted into the citation as a headline.
        self.assertNotIn('"Aug 07, 1884', meta['citation'])
        self.assertIn('The Fairview Gazette, 7 Aug 1884, p. 3', meta['citation'])
        # No clipping_id → only the viewer URL, no clip link.
        self.assertEqual([link['url'] for link in meta['external_links']],
                         ['https://www.newspapers.com/image/1046785212/'])

    def test_familysearch_multiword_surname(self) -> None:
        # A spaced surname (Van Buren / De La Cruz) must be kept whole, not
        # truncated to its first token, and must stop at the next fact label.
        sys.path.insert(0, str(ROOT / 'tools'))
        from capture_recipes import familysearch
        self.assertEqual(
            familysearch._subject_from_text('Given Name: Martin Surname: Van Buren Sex: Male'),
            'Martin Van Buren')
        self.assertEqual(
            familysearch._subject_from_text(
                'Given Name: Ana Surname: De La Cruz Birth Date: 1880'),
            'Ana De La Cruz')
        # A possessive relationship label ("Mother's Name:") is a boundary too.
        self.assertEqual(
            familysearch._subject_from_text(
                "Given Name: Martin Surname: Van Buren Mother's Name: Jane"),
            'Martin Van Buren')

    def test_generic_keeps_hyphen_descriptor_and_year(self) -> None:
        # A record title using a plain hyphen ("Jane Smith - 1920 Census") is not
        # site chrome: keep the descriptor and let the year harvest see 1920.
        sys.path.insert(0, str(ROOT / 'tools'))
        import capture as capture_mod
        self.assertEqual(
            capture_mod._strip_site_suffix('Jane Smith - 1920 Census'),
            'Jane Smith - 1920 Census')
        # A genuine " | Site" tail is still stripped.
        self.assertEqual(
            capture_mod._strip_site_suffix('Panoramic map, 1910 | Example Libraries'),
            'Panoramic map, 1910')

    def test_newspapers_parses_sept_abbreviation(self) -> None:
        # "Sept" is a very common dateline abbreviation strptime rejects; the
        # recipe must still recover the full date instead of degrading to a year.
        sys.path.insert(0, str(ROOT / 'tools'))
        from capture_recipes import newspapers
        iso, cite = newspapers._parse_full_date('Sept 05, 1900')
        self.assertEqual(iso, '1900-09-05')
        self.assertEqual(cite, '5 Sep 1900')

    def test_newspapers_clip_emits_public_clip_link(self) -> None:
        # EX9 shape: clipping_id on the URL → durable public clip link emitted.
        rc = self._capture(
            _sample('newspapers-clip'),
            url='https://www.newspapers.com/image/1046785212/?match=1&clipping_id=152871046')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['source_date'], '1904-03-10')
        # The clip link is the durable, subscription-free citation anchor. The
        # stub frontmatter persists url + accessed per link (not the recipe's
        # `label`), and the viewer URL stays first.
        links = meta['external_links']
        self.assertEqual(links[0]['url'],
                         'https://www.newspapers.com/image/1046785212/?match=1&clipping_id=152871046')
        self.assertEqual(links[1]['url'], 'https://www.newspapers.com/clip/152871046/')

    def test_findagrave_recipe(self) -> None:
        rc = self._capture(_sample('findagrave'),
                           url='https://www.findagrave.com/memorial/1/x')
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        meta = rec['meta']
        self.assertEqual(meta['repository'], 'Find a Grave')
        self.assertIn('Calvin George Hartley', meta['people'])
        self.assertNotIn('Family Members', meta['people'])   # header row not a person
        self.assertIn('Fairview Cemetery', rec['body'])
        self.assertNotIn('source_date', meta)        # a memorial is never dated by the death

    def test_wvculture_recipe_names_film_image_and_page(self) -> None:
        # A West Virginia Archives view page is filed as one record image with
        # its film and image number and the page it came from.
        url = 'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148&ImageNumber=2530'
        rc = self._capture(_sample('wvculture-view'), url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        meta = rec['meta']
        self.assertEqual(meta['repository'], 'West Virginia Archives and History')
        self.assertEqual(meta['title'], 'West Virginia Vital Research Records, film 1984148, image 2530')
        self.assertIn('Film 1984148, image 2530', rec['body'])
        self.assertIn('https://images.wvculture.org/1984148/0002530.gif', rec['body'])
        # A death certificate or register page is a vital record, not a web page.
        self.assertEqual(meta['source_type'], 'vital-record')

    def test_wvculture_recipe_leaves_other_archive_pages_to_the_generic_recipe(self) -> None:
        # Codex 4660426755: another page on the archive's site keeps its own
        # title and text instead of a fixed "image page" title and no body.
        from capture_recipes import wvculture
        html = '<html><head><title>Marriage Records Search</title></head><body><p>Search by county</p></body></html>'
        for url in ('https://archive.wvculture.org/vrr/va_select.aspx',
                    'https://archive.wvculture.org/vrr/va_view2.aspx?FilmNumber=1984148',
                    'https://www.wvculture.org/history/',
                    'https://images.wvculture.org/1984148/0002530.gif'):
            self.assertFalse(wvculture.detect(html, url), url)
        self.assertTrue(wvculture.detect(
            html, 'https://archive.wvculture.org/vrr/va_view2.aspx?filmnumber=1984148&imagenumber=2530'))
        rc = self._capture(html, url='https://archive.wvculture.org/vrr/va_select.aspx')
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertEqual(rec['meta']['title'], 'Marriage Records Search')

    def test_wvculture_recipe_reads_the_image_the_add_on_reads(self) -> None:
        # The add-on resolves a protocol-relative src or one with a query
        # string to the same image; the stub names it too.
        from capture_recipes import wvculture
        for src in ('//images.wvculture.org/1984148/0002530.gif',
                    'https://images.wvculture.org/1984148/0002530.gif?t=1'):
            self.assertEqual(wvculture._image_src(f'<img alt="x" src="{src}">'),
                             'https://images.wvculture.org/1984148/0002530.gif', src)

    def test_internet_archive_book_page_is_filed_as_a_book_with_a_citation(self) -> None:
        # A page of a county history on archive.org, saved without the add-on's
        # own hints: still a book, still a citation that names the book and the
        # link to the page - not a generic website with the viewer's text.
        url = 'https://archive.org/details/historyofamadorc00maso/page/n20/mode/2up'
        rc = self._capture(_sample('archiveorg-bookreader'), url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertEqual(meta['title'], 'History of Amador County, California')
        self.assertEqual(meta['source_type'], 'book')
        self.assertEqual(meta['source_class'], 'derivative')
        self.assertEqual(meta['repository'], 'Internet Archive')
        self.assertNotIn('source_date', meta)    # the book's year is the add-on's to give
        self.assertTrue(meta['citation'].startswith(
            'Jesse D. Mason, History of Amador County, California; digital images, Internet Archive '
            '(https://archive.org/details/historyofamadorc00maso/page/n20 : accessed '), meta['citation'])
        self.assertIn('https://archive.org/details/historyofamadorc00maso/page/n20',
                      [x['url'] for x in meta['external_links']])

    def test_familysearch_collaborate_page_is_other_peoples_words_about_one_person(self) -> None:
        # Notes and discussions researchers wrote about a tree person: undated
        # (the years in the page title are his life), and nobody who wrote one
        # is offered as family.
        for url in ('https://www.familysearch.org/en/tree/person/collaborate/KWCB-X7M',
                    'https://www.familysearch.org/tree/person/collaborate/KWCB-X7M?x=1'):
            with self.subTest(url=url):
                from capture_recipes import familysearch
                got = familysearch.extract(_sample('familysearch-collaborate'), url)
                self.assertEqual(got['people'], ['Calvin Hartley'])
        rc = self._capture(_sample('familysearch-collaborate'), url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        meta = rec['meta']
        self.assertEqual(meta['title'], 'Calvin Hartley (KWCB-X7M) - FamilySearch notes and discussions')
        self.assertEqual(meta['source_type'], 'website')
        self.assertEqual(meta['source_class'], 'derivative')
        self.assertNotIn('source_date', meta)
        self.assertEqual(meta['people'], ['Calvin Hartley'])
        self.assertEqual(meta['external_ids'], {'familysearch': 'KWCB-X7M'})
        self.assertTrue(meta['citation'].startswith(
            'FamilySearch Family Tree, "Calvin Hartley (KWCB-X7M)," notes and discussions written by '
            'FamilySearch users (https://www.familysearch.org/tree/person/collaborate/KWCB-X7M : accessed '),
            meta['citation'])
        self.assertIn('Fairview church register, 1866, p. 12', rec['body'])

    def test_familysearch_memory_takes_nothing_from_the_list_behind_it(self) -> None:
        # The page is often a whole list of other items: its names may be living
        # people's and its years are not the item's.
        rc = self._capture(_sample('familysearch-memory-open'),
                           url='https://www.familysearch.org/en/memories/memory/5550001?cid=mem_copy')
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertEqual(rec['parse_errors'], [])
        meta = rec['meta']
        self.assertEqual(meta['title'], 'FamilySearch memory 5550001')
        self.assertFalse(meta.get('people'))
        self.assertNotIn('source_date', meta)
        self.assertIn('(https://www.familysearch.org/memories/memory/5550001 : accessed ', meta['citation'])
        self.assertNotIn('Hartley', rec['body'])

    def test_wikitree_profile_keeps_its_id_last_edit_family_and_sources_to_find(self) -> None:
        # #423: a WikiTree profile filed from a saved page keeps its WikiTree ID
        # (so the person can be matched later), the day it was last edited, its
        # family as WikiTree IDs, and its cited sources as a list to tick.
        url = 'https://www.wikitree.com/wiki/Hartley-6084'
        rc = self._capture(_sample('wikitree-profile'), url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        meta = rec['meta']
        self.assertEqual(meta['title'], 'Calvin Hartley (Hartley-6084) - WikiTree profile')
        self.assertEqual(meta['repository'], 'WikiTree')
        self.assertEqual(meta['source_type'], 'website')
        self.assertEqual(meta['source_class'], 'derivative')   # a compiled tree page
        self.assertNotIn('source_date', meta)                   # never dated by the person's dates
        self.assertEqual(meta['external_ids'], {'wikitree': 'Hartley-6084'})
        self.assertEqual(meta['people'][0], 'Calvin Hartley')
        self.assertTrue(meta['citation'].startswith(
            'WikiTree, "Calvin Hartley (Hartley-6084)," (https://www.wikitree.com/wiki/Hartley-6084 : '
            'last edited 2023-05-26; accessed '), meta['citation'])
        body = rec['body']
        self.assertIn('WikiTree ID: Hartley-6084', body)
        self.assertIn('Family (father): Caleb Comstock Hartley (WikiTree Hartley-6083)', body)
        self.assertIn('Family (spouse): Ethel (Cole) Hartley (WikiTree Cole-1234)', body)
        self.assertIn('Family (child): Edith Louise Hartley (WikiTree Hartley-6090)', body)
        self.assertNotIn('Hartley-6085', body)                  # a sibling is not listed as family here
        self.assertIn('lived at Fairview on the paternal homestead', body)
        self.assertIn('### Cited sources\n\nTo find:\n- [ ] 1. [S362] History of the Hartley Family', body)
        self.assertEqual(body.count('- [ ] '), 4)

    def test_wikitree_recipe_takes_profiles_and_space_pages_only(self) -> None:
        from capture_recipes import wikitree
        html = '<html><head><title>WikiTree</title></head><body><h1>Hartley Family Bible</h1></body></html>'
        for url in ('https://www.wikitree.com/wiki/Hartley-6084', 'https://wikitree.com/wiki/Hartley-6084',
                    'https://www.wikitree.com/wiki/Space:Hartley_Family_Bible'):
            self.assertTrue(wikitree.detect(html, url), url)
        for url in ('https://www.wikitree.com/wiki/Category:Fairview', 'https://www.wikitree.com/genealogy/HARTLEY',
                    'https://www.wikitree.com/photo/jpg/Hartley-6084-2', 'https://example.org/wiki/Hartley-6084'):
            self.assertFalse(wikitree.detect(html, url), url)
        got = wikitree.extract(html, 'https://www.wikitree.com/wiki/Space:Hartley_Family_Bible')
        self.assertEqual(got['title'], 'Hartley Family Bible - WikiTree free-space page')
        self.assertTrue(got['citation'].startswith('WikiTree, "Space:Hartley Family Bible," '
                                                   '(https://www.wikitree.com/wiki/Space:Hartley_Family_Bible : accessed '))
        self.assertEqual(got['people'], [])
        self.assertEqual(capture.site_person_ids(got['external_links']), {})   # a Space page names no one person

    def test_wikitree_profile_id_may_start_with_an_accented_letter(self) -> None:
        # Review of #512: an Åberg profile is a profile, not a plain page save.
        from capture_recipes import wikitree
        html = '<html><head><title>WikiTree</title></head><body><h1>Anna Åberg</h1></body></html>'
        self.assertTrue(wikitree.detect(html, 'https://www.wikitree.com/wiki/%C3%85berg-55'))
        self.assertFalse(wikitree.detect(html, 'https://www.wikitree.com/wiki/1890-12'))
        self.assertFalse(wikitree.detect(html, 'https://www.wikitree.com/wiki/_Hartley-12'))

    def test_wikitree_sources_under_sub_headings_stay_but_thanks_do_not(self) -> None:
        # Review of #512: Primary/Secondary sub-headings hold sources; Acknowledgements does not.
        from capture_recipes import wikitree
        root = wikitree._tree('<html><body><div class="body-text"><h2 id="Sources">Sources</h2>'
                                   '<h3>Primary sources</h3><ul><li>Fairview marriage register, 1866.</li></ul>'
                                   '<h3>Acknowledgements</h3><ul><li>Thanks to Edith Hartley.</li></ul>'
                                   '<h3>Secondary sources</h3><ul><li>Webb, A History of Fairview.</li></ul>'
                                   '<h2>Research Notes</h2><ul><li>Check the Reed letters.</li></ul>'
                                   '</div></body></html>')
        self.assertEqual([e['text'] for e in wikitree._sources(root)],
                         ['Fairview marriage register, 1866.', 'Webb, A History of Fairview.'])

    def test_wikitree_sources_list_puts_linked_ones_first(self) -> None:
        from capture_recipes import wikitree
        html = ('<html><body><h1>Calvin Hartley</h1><div class="body-text"><h2 id="Biography">Biography</h2>'
                '<p>Born 1842.</p><h2 id="Sources">Sources</h2>'
                '<ol class="references"><li><span class="reference-text">Family letters</span></li></ol>'
                '<ul><li>Census: <a href="https://www.familysearch.org/ark:/61903/1:1:ABCD-123">FamilySearch</a></li>'
                '<li>See <a href="/wiki/Hartley-6083">his father</a></li></ul></div></body></html>')
        body = wikitree.extract(html, 'https://www.wikitree.com/wiki/Hartley-6084')['body']
        self.assertIn('### Cited sources\n\nLinked (open each and check it):\n'
                      '- [ ] Census: FamilySearch - https://www.familysearch.org/ark:/61903/1:1:ABCD-123\n\n'
                      'To find:\n- [ ] Family letters\n- [ ] See his father', body)

    def test_internet_archive_recording_is_not_filed_as_a_book(self) -> None:
        # Codex 4662757865: an oral-history recording saved from archive.org is
        # captured as a plain page, never filed as a book.
        from capture_recipes import archiveorg
        html = ('<html><head><title>Oral history interview : Free Download, Borrow, and Streaming : Internet Archive'
                '</title><meta property="mediatype" content="audio"></head><body><p>An interview</p></body></html>')
        url = 'https://archive.org/details/oral-history-interview-01'
        self.assertFalse(archiveorg.detect(html, url))
        rc = self._capture(html, url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertNotEqual(meta.get('source_type'), 'book')

    def test_internet_archive_other_pages_are_not_claimed(self) -> None:
        from capture_recipes import archiveorg
        for url in ('https://archive.org/search?query=hartley', 'https://archive.org/',
                    'https://archive.org.evil.example/details/abc', 'https://example.com/details/abc'):
            self.assertFalse(archiveorg.detect('<html></html>', url), url)

    def test_findagrave_date_from_title_and_memorial_park(self) -> None:
        # B2: lifespan only in the title → still read (the title shows it),
        # but a memorial is never dated by its death.
        # B3: a "Memorial Park" burial place is found, and the "Virtual
        # Cemetery" decoy is rejected.
        rc = self._capture(_sample('findagrave-memorial-park'),
                           url='https://www.findagrave.com/memorial/900000020/frances-hartley')
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        meta = rec['meta']
        self.assertNotIn('source_date', meta)
        self.assertIn('1921', meta['title'])
        # The place hint is the Memorial Park, not the "Virtual Cemetery" decoy.
        self.assertIn('place_text hint): Fairview Memorial Park', rec['body'])
        self.assertNotIn('place_text hint): Ancestry Virtual Cemetery', rec['body'])

    def test_findagrave_memorial_todays_layout(self) -> None:
        # Today's memorial page (findagrave-memorial.html, an invented memorial):
        # read as the capture companion reads it (lib/findagrave-record.js).
        url = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley'
        rc = self._capture(_sample('findagrave-memorial'), url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        meta, body = rec['meta'], rec['body']
        self.assertEqual(meta['title'], 'Calvin George Hartley (1842-1918) - Find a Grave memorial')
        # A website, derivative, and undated: the memorial was made long after
        # the death (SPEC §14 - the date OF the source); the dates stay in the text.
        self.assertEqual(meta['source_type'], 'website')
        self.assertNotIn('source_date', meta)
        self.assertIn('Death: 4 Jan 1918', body)
        # The memorial is his own page on Find a Grave: its id rides on the
        # stub for his person record's external_ids (SPEC A.7).
        self.assertEqual(meta['external_ids'], {'findagrave': '900000001'})
        self.assertEqual(meta['source_class'], 'derivative')
        self.assertEqual(meta['repository'], 'Find a Grave')
        self.assertTrue(str(meta['citation']).startswith(
            'Find a Grave, database and images (https://www.findagrave.com/memorial/900000001/'
            'calvin-george-hartley: accessed %s), memorial page for Calvin George Hartley'
            % capture._today()))  # PR #221 audit (F10/F16): the blank "accessed" date is filled
        self.assertEqual(meta['people'], ['Calvin George Hartley', 'Thomas Hartley',
                                          'Harriet Frances Hartley', 'Warren Calvin Hartley'])
        self.assertIn('Cemetery (place_text hint): Fairview Cemetery, Fairview, Brown County, Kansas, USA', body)
        self.assertIn('Death: 4 Jan 1918, Fairview, Brown County, Kansas, USA', body)
        self.assertIn('Plot: Block 4, Lot 12', body)
        self.assertIn('Inscription: Gone home / Rest in peace', body)
        self.assertIn('Family (Spouse): Harriet Frances Hartley (1846–1915)', body)
        self.assertEqual(body.count('Family ('), 3, 'the memorial linking itself is not its own family')
        # TI-067: the Seen It add-on's badge is not the memorial
        for badge in ('Seen 2', 'Not in archive'):
            self.assertNotIn(badge, body)

    def test_findagrave_memorial_saved_with_seen_it_running(self) -> None:
        # #357: Seen It's pills inside each family member's linked name, and
        # its page badge, are not the memorial's family.
        url = 'https://www.findagrave.com/memorial/900000001/calvin-george-hartley'
        rc = self._capture(_sample('findagrave-memorial-seen-it'), url=url)
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertEqual(rec['meta']['people'], ['Calvin George Hartley', 'Thomas Hartley',
                                                 'Harriet Frances Hartley', 'Warren Calvin Hartley'])
        self.assertIn('Family (Parents): Thomas Hartley (1810–1880)', rec['body'])
        self.assertIn('Family (Spouse): Harriet Frances Hartley (1846–1915)', rec['body'])
        text = self._only_stub().read_text(encoding='utf-8')
        for badge in ('Seen 1', 'Seen 3', 'Opened 2', 'Index in archive', 'In archive', 'Not ours',
                      'Later', 'Captured, not filed', 'S-7k2m9x4q1p', 'S-3n8v5c2w0r'):
            self.assertNotIn(badge, text)

    def test_findagrave_memorial_saved_by_hand_with_no_address(self) -> None:
        # PR #221 audit (F11): filed with no URL, the memorial's canonical link
        # says which memorial it is - its link to itself is not its own family.
        rc = self._capture(_sample('findagrave-memorial'), url=None)
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertEqual(rec['body'].count('Family ('), 3)
        self.assertNotIn('Family (Children): Calvin George Hartley', rec['body'])
        self.assertEqual(rec['meta']['external_links'][0]['url'],
                         'https://www.findagrave.com/memorial/900000001/calvin-george-hartley')

    def test_findagrave_memorial_never_dated_by_its_birth(self) -> None:
        html = _sample('findagrave-memorial').replace(
            '<span id="deathDateLabel">4 Jan 1918 (aged 75)</span>', '<span id="deathDateLabel"></span>')
        rc = self._capture(html, url='https://www.findagrave.com/memorial/900000001/calvin-george-hartley')
        self.assertEqual(rc, EXIT_CLEAN)
        meta = read_record(self._only_stub())['meta']
        self.assertNotIn('source_date', meta)
        self.assertEqual(meta['source_type'], 'website')
        self.assertEqual(meta['title'], 'Calvin George Hartley (1842-?) - Find a Grave memorial')

    def test_site_person_ids_only_from_a_persons_own_page(self) -> None:
        # SPEC A.7: external_ids are a person's own page on a site. Capture
        # knows the id from the address; a record or search page names none.
        ids = capture.site_person_ids
        self.assertEqual(ids([{'url': 'https://www.findagrave.com/memorial/123/x-y'}]),
                         {'findagrave': '123'})
        self.assertEqual(ids(['https://www.wikitree.com/wiki/Hartley-6084']),
                         {'wikitree': 'Hartley-6084'})
        self.assertEqual(ids(['https://www.familysearch.org/tree/person/details/kwcb-x7m']),
                         {'familysearch': 'KWCB-X7M'})
        self.assertEqual(ids(['https://www.ancestry.com/family-tree/person/tree/111/person/382013742308/facts']),
                         {'ancestry': '111/382013742308'})
        for url in ('https://www.ancestry.com/search/collections/90002/records/2000001',
                    'https://www.familysearch.org/ark:/61903/1:1:AAAA-111',
                    'https://www.findagrave.com/cemetery/55/fairview',
                    'https://example.com/memorial/5'):
            self.assertEqual(ids([url]), {}, url)
        # A record page's stub carries no external_ids at all.
        self._capture(_sample('ancestry-record-death-index'),
                      url='https://www.ancestry.com/search/collections/90002/records/2000001')
        self.assertNotIn('external_ids', read_record(self._only_stub())['meta'])

    def test_an_ancestry_tree_person_is_stored_with_its_tree(self) -> None:
        # An Ancestry person page can only be opened again with its tree, so
        # the stub keeps both as `ancestry: "<tree>/<person>"` (SPEC A.7) and
        # the person page can link straight back to it.
        stub_lines = capture._external_ids_lines(capture.RecipeResult(
            external_links=[{'url': 'https://www.ancestry.co.uk/family-tree/person/tree/'
                                    '98765/person/43210/facts'}]))
        self.assertEqual(stub_lines, ['external_ids:', '  ancestry: 98765/43210'])
        import yaml
        meta = yaml.safe_load('\n'.join(stub_lines))
        self.assertEqual(meta['external_ids']['ancestry'], '98765/43210')

    # ── helpers ──────────────────────────────────────────────────────────────

    def test_visible_text_truncates_on_word_boundary(self) -> None:
        body = '<html><body>' + ('word ' * 600) + '</body></html>'
        text = capture.visible_text(body, cap=100)
        self.assertLessEqual(len(text), 104)
        self.assertTrue(text.endswith('…'))
        self.assertNotIn('wor…', text)                       # not sliced mid-word

    def test_domain_strips_www(self) -> None:
        self.assertEqual(capture.domain_of('https://www.Example.com/x'), 'example.com')
        self.assertEqual(capture.domain_of(None), '')


class CaptureRootGuardTestCase(unittest.TestCase):
    """`fha capture --root <non-archive>` must refuse (exit 3) and create
    NOTHING (round-2 finding 10). Empirically, before the shared
    resolve_root_arg guard: exit 0 and a stub staged into `<typo>/inbox` -
    real capture evidence filed into a folder that is not the archive."""

    def test_non_archive_root_refused_and_stages_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            typo = Path(tmp) / 'typo-root'
            typo.mkdir()
            err = io.StringIO()
            with (
                mock.patch('capture._read_html',
                           return_value='<html><title>T</title></html>'),
                contextlib.redirect_stderr(err),
            ):
                rc = capture._run_capture(SimpleNamespace(
                    root=str(typo), url='https://x.test/p', title=None,
                    source_type=None, source_date=None, asset=None, dry_run=False,
                ))
            self.assertEqual(rc, EXIT_FAILURE)
            # The empirical heart of the finding: no inbox, no .cache, nothing.
            self.assertEqual(list(typo.iterdir()), [])
            self.assertIn('does not look like an archive', err.getvalue())
            self.assertIn('fha capture', err.getvalue())

    def test_root_with_fha_yaml_still_captures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
            with mock.patch('capture._read_html',
                            return_value='<html><title>Kept Page</title></html>'):
                rc = capture._run_capture(SimpleNamespace(
                    root=str(root), url='https://x.test/p', title=None,
                    source_type=None, source_date=None, asset=None, dry_run=False,
                ))
            self.assertEqual(rc, EXIT_CLEAN)
            self.assertTrue(list((root / 'inbox').glob('*.notes.md')))


class CapturePathTestCase(unittest.TestCase):
    """`fha capture --path` - register a must-never-move asset (TOOLING §13b's
    "the photo library is never reorganized" case). No HTML, no stdin, no
    asset copy - exactly one pointer stub in the inbox."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / 'archive'
        self.archive.mkdir()
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.config = load_fha_yaml(self.archive, strict=True)
        self.target = self.tmp / 'library' / 'grandma-wedding.jpg'
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'not-a-real-jpeg')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _only_stub(self) -> Path:
        stubs = list((self.archive / 'inbox').glob('*.notes.md'))
        self.assertEqual(len(stubs), 1, f'expected exactly one stub, got {stubs}')
        return stubs[0]

    def test_writes_one_pointer_stub_and_never_touches_target(self) -> None:
        before = self.target.read_bytes()
        rc = capture.run_capture_path(
            self.archive, self.config, path=str(self.target)).exit_code
        self.assertEqual(rc, EXIT_CLEAN)

        inbox_files = list((self.archive / 'inbox').iterdir())
        self.assertEqual(len(inbox_files), 1)          # ONE file only
        stub = self._only_stub()
        self.assertEqual(stub.name, 'grandma-wedding.notes.md')

        rec = read_record(stub)
        self.assertEqual(rec['parse_errors'], [])
        self.assertTrue(rec['meta']['asset_elsewhere'])
        self.assertEqual(
            rec['meta']['asset_path'], str(self.target).replace('\\', '/'))
        self.assertEqual(
            rec['meta']['asset_path_absolute'],
            str(self.target.resolve()).replace('\\', '/'))

        # The target itself is completely untouched.
        self.assertTrue(self.target.is_file())
        self.assertEqual(self.target.read_bytes(), before)

    def test_check_path_drives_existence_but_asset_path_stays_as_typed(self) -> None:
        # P2 codex finding (round 6, PR #30): `fha serve`'s workbench resolves
        # a relative form value against archive_root for existence-checking
        # purposes (the server process has no cwd meaningful to the
        # browser) - but that resolved value must never leak into the
        # stored `asset_path`, which stays exactly what a human typed
        # (TOOLING §13b). `check_path` is the seam that lets the caller
        # supply the resolved candidate separately.
        relative_typed = 'library/grandma-wedding.jpg'
        rc = capture.run_capture_path(
            self.archive, self.config, path=relative_typed,
            check_path=self.target).exit_code
        self.assertEqual(rc, EXIT_CLEAN)   # exists via check_path, not `path`
        rec = read_record(self._only_stub())
        self.assertEqual(rec['meta']['asset_path'], relative_typed)
        self.assertEqual(
            rec['meta']['asset_path_absolute'],
            str(self.target.resolve()).replace('\\', '/'))

    def test_note_and_title_land_in_the_stub(self) -> None:
        rc = capture.run_capture_path(
            self.archive, self.config, path=str(self.target),
            note='Found in the cedar chest.', title='Grandma\'s Wedding',
        ).exit_code
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertEqual(rec['meta']['title'], "Grandma's Wedding")
        self.assertIn('Found in the cedar chest.', rec['body'])

    def test_no_note_gets_a_placeholder_body(self) -> None:
        rc = capture.run_capture_path(
            self.archive, self.config, path=str(self.target)).exit_code
        self.assertEqual(rc, EXIT_CLEAN)
        rec = read_record(self._only_stub())
        self.assertIn('no note given', rec['body'])

    def test_stem_collision_gets_dash_two(self) -> None:
        inbox = self.archive / 'inbox'
        inbox.mkdir()
        (inbox / 'grandma-wedding.notes.md').write_text(
            '---\nasset_elsewhere: true\n---\n\nan older registration\n',
            encoding='utf-8')
        rc = capture.run_capture_path(
            self.archive, self.config, path=str(self.target)).exit_code
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((inbox / 'grandma-wedding-2.notes.md').exists())
        # The original stub is untouched.
        self.assertIn('an older registration',
                      (inbox / 'grandma-wedding.notes.md').read_text(encoding='utf-8'))

    def test_unrelated_same_stem_inbox_asset_also_bumps_the_stub(self) -> None:
        # P2 codex finding (round 7, PR #30): the collision check used to
        # only look for a same-stem `.notes.md`, not a same-stem ASSET - so
        # an external `--path` target could land its pointer stub at the
        # same stem as an unrelated LOCAL inbox/grandma-wedding.jpg.
        # gather_inbox()/fha process pair a sidecar with any same-stem
        # asset, so that stranger file would get wrongly paired with this
        # pointer-only stub instead of the pointer-only source staying
        # unpaired as intended.
        inbox = self.archive / 'inbox'
        inbox.mkdir()
        (inbox / 'grandma-wedding.jpg').write_bytes(b'an unrelated local photo')
        rc = capture.run_capture_path(
            self.archive, self.config, path=str(self.target)).exit_code
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertTrue((inbox / 'grandma-wedding-2.notes.md').exists())
        self.assertFalse((inbox / 'grandma-wedding.notes.md').exists())
        # The unrelated local asset is untouched.
        self.assertEqual((inbox / 'grandma-wedding.jpg').read_bytes(), b'an unrelated local photo')

    def test_missing_target_warns_but_still_writes(self) -> None:
        # The house engine contract: run_capture_path returns a Result and
        # never prints - the warning lives in Result.messages, not stderr.
        missing = self.tmp / 'library' / 'does-not-exist.jpg'
        result = capture.run_capture_path(self.archive, self.config, path=str(missing))
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        texts = ' '.join(m.text for m in result.messages)
        self.assertIn('not found right now', texts)
        self.assertIn('may be unplugged', texts)
        self.assertTrue(any(m.level == 'warning' for m in result.messages))
        # Forgiving: the stub is still written despite the warning.
        stub = self._only_stub()
        self.assertTrue(stub.read_text(encoding='utf-8'))

    def test_dry_run_writes_nothing(self) -> None:
        result = capture.run_capture_path(
            self.archive, self.config, path=str(self.target), dry_run=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        self.assertFalse((self.archive / 'inbox').exists())
        texts = ' '.join(m.text for m in result.messages)
        self.assertIn('grandma-wedding.notes.md', texts)
        self.assertIn('asset_path', texts)

    def test_dry_run_on_missing_target_still_exits_clean_but_warns(self) -> None:
        # Every other dry-run branch in this module reports a clean preview
        # regardless of what a live run would warn about; --path matches.
        missing = self.tmp / 'library' / 'does-not-exist.jpg'
        result = capture.run_capture_path(
            self.archive, self.config, path=str(missing), dry_run=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN)
        texts = ' '.join(m.text for m in result.messages)
        self.assertIn('not found right now', texts)
        self.assertFalse((self.archive / 'inbox').exists())

    def test_cli_end_to_end(self) -> None:
        args = SimpleNamespace(
            root=str(self.archive), path=str(self.target), note='via CLI',
            title=None, dry_run=False,
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = capture._run_capture(args)
        self.assertEqual(rc, EXIT_CLEAN)
        self.assertIn('Registered', out.getvalue())
        rec = read_record(self._only_stub())
        self.assertIn('via CLI', rec['body'])


class LabelGuardTestCase(unittest.TestCase):
    """The shared `_common.py` label-as-people guard (capture-frontend-01 WS-A).

    Field labels ("Birth Date", "Event Type", …) leaked into the people list
    across the Ancestry / FamilySearch / Find a Grave recipes. The guard is
    site-neutral, so it is tested directly against `_common`.
    """

    # Real labels seen leaking in the EX1/EX2/EX4/EX6 corpus - none may pass.
    LABELS = [
        'Birth Date', 'Death Date', 'Residence Place', 'Residence Date',
        'Marital Status', 'Event Type', 'Event Place', 'Newspaper Title',
        'Estimated Birth Year', 'Highest Grade Completed',
        'Relation to Head of House', "Father's Name", "Mother's Name",
        'Name at Birth', 'Household Members', 'Family Members',
    ]
    # Genuine names, including surnames that brush against label vocabulary.
    NAMES = [
        'Calvin Hartley', 'Edith May Hartley', 'Harriet Webb',
        "Mary O'Brien", 'Jean-Luc Picard', 'John Q. Adams',
        'Larry Page', 'John Ward', 'Sarah Young',
        # Surnames that collide with field-label tail words: must still pass.
        'Mary Place', 'John Race', 'Anna Roll',
    ]

    def setUp(self) -> None:
        sys.path.insert(0, str(ROOT / 'tools'))
        from capture_recipes import _common
        self.common = _common

    def test_labels_never_look_like_names(self) -> None:
        for label in self.LABELS:
            self.assertTrue(self.common.is_field_label(label), f'{label!r} not a label')
            self.assertFalse(self.common.looks_like_name(label),
                             f'{label!r} leaked as a name')

    def test_real_names_pass(self) -> None:
        for name in self.NAMES:
            self.assertFalse(self.common.is_field_label(name), f'{name!r} flagged as label')
            self.assertTrue(self.common.looks_like_name(name), f'{name!r} rejected as a name')

    def test_label_value_rows_read_the_value(self) -> None:
        rows = [
            ['Name', 'John Smith'],
            ["Father's Name", 'William Smith'],
            ['Birth Date', '1850'],
            ['Marital Status', 'Married'],
            ['Event Type', 'Birth'],
        ]
        self.assertEqual(self.common.people_from_table(rows),
                         ['John Smith', 'William Smith'])

    def test_household_rows_read_the_name(self) -> None:
        # A genuine household/index table: first column IS the person.
        rows = [
            ['Name', 'Relationship', 'Age'],          # header row, skipped
            ['Calvin Hartley', 'Head', '45'],
            ['Edith Hartley', 'Wife', '42'],
        ]
        self.assertEqual(self.common.people_from_table(rows),
                         ['Calvin Hartley', 'Edith Hartley'])

    def test_bare_label_with_no_value_is_dropped(self) -> None:
        # A known label in a single-column row must never leak as a person.
        self.assertEqual(self.common.people_from_table([['Birth Date'], ['Event Type']]), [])

    def test_collision_surname_in_household_row_survives(self) -> None:
        # A person whose surname doubles as a field-label word ("Place") must
        # not be mistaken for a label and dropped from a household table.
        rows = [
            ['Name', 'Relationship', 'Age'],          # header row, skipped
            ['Mary Place', 'Head', '38'],
            ['John Race', 'Boarder', '24'],
        ]
        self.assertEqual(self.common.people_from_table(rows),
                         ['Mary Place', 'John Race'])

    def test_domain_place_label_still_caught(self) -> None:
        # "<domain> Place" remains a label even though bare "Place" is a surname.
        for label in ('Birth Place', 'Event Place', 'Residence Place'):
            self.assertTrue(self.common.is_field_label(label), f'{label!r} not a label')

    def test_place_value_is_not_promoted_to_a_person(self) -> None:
        # A place/date/status label's value is NOT a person; only a name-bearing
        # label ("Father's Name") reads its value cell.
        rows = [
            ['Birth Place', 'New York'],
            ['Event Place', 'Los Angeles'],
            ['Marital Status', 'Married'],
            ["Father's Name", 'William Smith'],   # name-bearing → value IS read
        ]
        self.assertEqual(self.common.people_from_table(rows), ['William Smith'])


if __name__ == '__main__':
    unittest.main()
