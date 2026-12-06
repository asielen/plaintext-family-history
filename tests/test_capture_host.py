"""Tests for the `fha capture --host` native-messaging host (capture-frontend-06).

The host speaks length-prefixed JSON over stdin/stdout: one write (file a bundle
into inbox/, reusing the ingest path) and two read-only archive queries
(suggestNames, checkUrl). No network, no browser - the framing is exercised with
in-memory byte streams and the queries against a tiny fixture archive.

Run: python -m unittest tests.test_capture_host -v   (from the repo root)
"""

import base64
import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import capture
from _lib import load_fha_yaml, read_record

SAMPLES = ROOT / 'tests' / 'fixtures' / 'capture-samples'


def _frame(obj: dict) -> bytes:
    data = json.dumps(obj).encode('utf-8')
    return struct.pack('@I', len(data)) + data


def _unframe_all(blob: bytes) -> list[dict]:
    out, i = [], 0
    while i + 4 <= len(blob):
        (length,) = struct.unpack('@I', blob[i:i + 4])
        i += 4
        out.append(json.loads(blob[i:i + length].decode('utf-8')))
        i += length
    return out


class HostFramingTestCase(unittest.TestCase):
    def test_round_trip(self) -> None:
        buf = io.BytesIO()
        capture._write_native_message(buf, {'action': 'ping', 'n': 1})
        buf.seek(0)
        self.assertEqual(capture._read_native_message(buf), {'action': 'ping', 'n': 1})

    def test_clean_eof_returns_none(self) -> None:
        self.assertIsNone(capture._read_native_message(io.BytesIO(b'')))

    def test_truncated_prefix_raises(self) -> None:
        with self.assertRaises(capture.BundleError):
            capture._read_native_message(io.BytesIO(b'\x01\x02'))

    def test_truncated_body_raises(self) -> None:
        with self.assertRaises(capture.BundleError):
            capture._read_native_message(io.BytesIO(struct.pack('@I', 100) + b'short'))

    def test_oversized_frame_rejected_not_allocated(self) -> None:
        with self.assertRaises(capture.BundleError):
            capture._read_native_message(io.BytesIO(struct.pack('@I', 1 << 30)))


class HostArchiveTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = Path(self._tmp.name) / 'archive'
        (self.archive / 'people').mkdir(parents=True)
        (self.archive / 'sources').mkdir(parents=True)
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.config = load_fha_yaml(self.archive, strict=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _person(self, fname: str, name: str, *aliases: str) -> None:
        alias_list = ', '.join([f'"{a}"' for a in aliases])
        (self.archive / 'people' / fname).write_text(
            f'---\nid: P-{fname[:8]}\nname: {name}\naliases: [{alias_list}]\n---\n',
            encoding='utf-8')

    def _source(self, fname: str, sid: str, *urls: str) -> None:
        links = ''.join(f'  - url: "{u}"\n    accessed: 2026-06-12\n' for u in urls)
        (self.archive / 'sources' / fname).write_text(
            f'---\nid: {sid}\ntitle: A record\nexternal_links:\n{links}---\n',
            encoding='utf-8')

    # ── ping / dispatch ──────────────────────────────────────────────────────

    def test_ping_and_unknown_action(self) -> None:
        self.assertEqual(capture._host_dispatch(self.archive, self.config,
                                                {'action': 'ping'})['ok'], True)
        bad = capture._host_dispatch(self.archive, self.config, {'action': 'nope'})
        self.assertFalse(bad['ok'])
        self.assertIn('unsupported', bad['error'])

    # ── Capability 1: filing equivalence ─────────────────────────────────────

    def test_ingest_files_a_bundle_and_returns_the_stub(self) -> None:
        page_html = (SAMPLES / 'ancestry.html').read_text(encoding='utf-8')
        msg = {
            'action': 'ingest',
            'bundleName': 'ancestry-rec',
            'pageHtml': page_html,
            'captureJson': {
                'schema': 2, 'url': 'https://www.ancestry.com/rec/1',
                'accessed': '2026-06-24',
                'assets': [{'file': 'record.jpg', 'role': 'record', 'mode': 'manual'}],
            },
            'assets': [{'filename': 'record.jpg',
                        'base64': base64.b64encode(b'\xff\xd8\xff fake').decode()}],
        }
        resp = capture._host_dispatch(self.archive, self.config, msg)
        self.assertTrue(resp['ok'], resp)
        self.assertTrue(resp['stub'].startswith('inbox/'))
        stub = self.archive / resp['stub']
        self.assertTrue(stub.is_file())
        self.assertEqual(read_record(stub)['meta']['repository'], 'Ancestry.com')

    def test_ingest_rejects_missing_capture_json(self) -> None:
        resp = capture._host_dispatch(self.archive, self.config,
                                      {'action': 'ingest', 'pageHtml': '<html></html>'})
        self.assertFalse(resp['ok'])
        self.assertIn('captureJson', resp['error'])

    def test_ingest_rejects_empty_asset_data(self) -> None:
        # A filename with absent/blank base64 must error, not file a 0-byte image.
        msg = {
            'action': 'ingest', 'bundleName': 'rec',
            'captureJson': {'schema': 2, 'url': 'https://x/1', 'accessed': '2026-06-24'},
            'assets': [{'filename': 'record.jpg', 'base64': '   '}],
        }
        resp = capture._host_dispatch(self.archive, self.config, msg)
        self.assertFalse(resp['ok'])
        self.assertIn('no data', resp['error'])

    def test_ingest_rejects_path_traversal_asset(self) -> None:
        # A malicious filename must not escape the bundle dir; it's sanitized to
        # a single segment, so the write stays inside the temp staging folder.
        self.assertEqual(capture._safe_member_name('../../etc/passwd', 'x'), 'passwd')
        self.assertEqual(capture._safe_member_name('a/b/c.jpg', 'x'), 'c.jpg')

    # ── Capability 2: suggestNames ───────────────────────────────────────────

    def test_suggest_names_matches_name_and_alias(self) -> None:
        self._person('hartley01.md', 'Thomas E Hartley', 'P-hartley01', 'Thom Hartley')
        self._person('hartley1.md', 'Calvin Hartley', 'P-hartley1')
        resp = capture._host_suggest_names(self.archive, self.config, 'thom', 8)
        self.assertTrue(resp['ok'])
        self.assertIn('Thomas E Hartley', resp['names'])
        self.assertIn('Thom Hartley', resp['names'])          # alias matched
        self.assertNotIn('Calvin Hartley', resp['names'])
        self.assertNotIn('P-hartley01', resp['names'])         # id alias never suggested

    def test_suggest_names_respects_limit_and_empty(self) -> None:
        self._person('a.md', 'Anna Smith', 'P-aaaaaa01')
        self._person('b.md', 'Anne Smith', 'P-bbbbbb01')
        self.assertEqual(len(capture._host_suggest_names(self.archive, self.config, 'smith', 1)['names']), 1)
        self.assertEqual(capture._host_suggest_names(self.archive, self.config, 'zzz', 8)['names'], [])

    # ── Capability 3: checkUrl ───────────────────────────────────────────────

    def test_check_url_known_across_tracking_params(self) -> None:
        self._source('s1.md', 'S-aaaa1111',
                     'https://www.ancestry.com/imageviewer/collections/1/images/X?_phsrc=a&pId=9')
        # The same record, different throwaway params + a www/slash difference.
        resp = capture._host_check_url(
            self.archive, self.config,
            'https://ancestry.com/imageviewer/collections/1/images/X/?queryId=zzz')
        self.assertTrue(resp['known'])
        self.assertEqual(resp['source'], 'S-aaaa1111')

    def test_check_url_unknown_is_clean(self) -> None:
        self._source('s1.md', 'S-aaaa1111', 'https://www.ancestry.com/a/b')
        resp = capture._host_check_url(self.archive, self.config, 'https://www.ancestry.com/totally/new')
        self.assertEqual(resp, {'ok': True, 'known': False})

    def test_check_url_distinguishes_clipping_ids(self) -> None:
        # Two clippings off the same Newspapers.com image page differ only by
        # clipping_id; capturing one must not mark the other already-captured.
        self._source('s1.md', 'S-bbbb2222',
                     'https://www.newspapers.com/image/123/?clipping_id=111')
        same = capture._host_check_url(
            self.archive, self.config,
            'https://www.newspapers.com/image/123/?clipping_id=111&_phsrc=x')
        self.assertTrue(same['known'])                       # same clip, throwaway param
        other = capture._host_check_url(
            self.archive, self.config,
            'https://www.newspapers.com/image/123/?clipping_id=222')
        self.assertFalse(other['known'])                     # different clip

    # ── run_host loop over framed streams ────────────────────────────────────

    def test_run_host_serves_then_eofs(self) -> None:
        stdin = io.BytesIO(_frame({'action': 'ping'}) + _frame({'action': 'checkUrl',
                                                                 'url': 'https://x/new'}))
        stdout = io.BytesIO()
        rc = capture.run_host(self.archive, self.config, stdin=stdin, stdout=stdout)
        self.assertEqual(rc, capture.EXIT_CLEAN)
        replies = _unframe_all(stdout.getvalue())
        self.assertEqual(replies[0], {'ok': True, 'v': 1})
        self.assertEqual(replies[1], {'ok': True, 'known': False})

    def test_run_host_reports_garbled_frame(self) -> None:
        stdout = io.BytesIO()
        rc = capture.run_host(self.archive, self.config,
                              stdin=io.BytesIO(struct.pack('@I', 1 << 30)), stdout=stdout)
        self.assertEqual(rc, capture.EXIT_ERRORS)
        self.assertFalse(_unframe_all(stdout.getvalue())[0]['ok'])


class HostInstallTestCase(unittest.TestCase):
    def test_install_writes_manifest_and_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'arch'
            archive.mkdir()
            target = Path(tmp) / 'nm'
            rc = capture._install_host(archive, extension_id='abcdefghij',
                                       manifest_dir=str(target))
            self.assertEqual(rc, capture.EXIT_CLEAN)
            manifest = json.loads((target / f'{capture._NATIVE_HOST_NAME}.json').read_text())
            self.assertEqual(manifest['name'], capture._NATIVE_HOST_NAME)
            self.assertEqual(manifest['type'], 'stdio')
            self.assertEqual(manifest['allowed_origins'], ['chrome-extension://abcdefghij/'])
            self.assertTrue(Path(manifest['path']).is_file())          # launcher exists
            # The launcher points at the real CLI entrypoint, tools/fha.py.
            self.assertIn('fha.py', Path(manifest['path']).read_text())

    def test_install_resolves_relative_manifest_dir_to_absolute(self) -> None:
        # Chrome/Edge require an absolute manifest `path`; a relative
        # --host-manifest-dir must be resolved before the manifest is written.
        import os
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'arch'
            archive.mkdir()
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                rc = capture._install_host(archive, extension_id='abcdefghij',
                                           manifest_dir='nm-rel')
            finally:
                os.chdir(cwd)
            self.assertEqual(rc, capture.EXIT_CLEAN)
            manifest = json.loads(
                (Path(tmp) / 'nm-rel' / f'{capture._NATIVE_HOST_NAME}.json').read_text())
            self.assertTrue(Path(manifest['path']).is_absolute())

    def test_native_manifest_dir_edge_differs_from_chrome(self) -> None:
        chrome = str(capture._native_manifest_dir('chrome')).lower()
        edge = str(capture._native_manifest_dir('edge')).lower()
        self.assertNotEqual(chrome, edge)
        self.assertIn('edge', edge)

    def test_host_rejects_dry_run(self) -> None:
        # --host --dry-run must be refused: the host files live bundles into the
        # inbox, so there is no no-mutation preview to honor.
        import argparse
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'arch'
            (archive / 'people').mkdir(parents=True)
            (archive / 'fha.yaml').write_text('schema: 1\n', encoding='utf-8')
            args = argparse.Namespace(
                root=str(archive), host=True, dry_run=True, install_host=False,
                ingest=False, extension_id=None, host_manifest_dir=None, browser='chrome')
            self.assertEqual(capture._run_capture(args), capture.EXIT_FAILURE)

    def test_install_dry_run_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'arch'
            archive.mkdir()
            target = Path(tmp) / 'nm'
            rc = capture._install_host(archive, extension_id='abcdefghij',
                                       manifest_dir=str(target), dry_run=True)
            self.assertEqual(rc, capture.EXIT_CLEAN)
            self.assertFalse(target.exists())          # nothing written under dry-run


class HostBatchListTestCase(unittest.TestCase):
    """The capture add-on's batch downloads read record lists (batch-add*.txt /
    .json) from the staging folder through the host, then have it write back
    only the lines still to fix. A list an agent added to meanwhile must keep
    every line it added."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.staging = Path(self._tmp.name) / 'fha-inbox'
        self.staging.mkdir()
        self.config = {'capture_staging': str(self.staging)}
        self.archive = Path(self._tmp.name) / 'archive'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _ask(self, msg: dict) -> dict:
        return capture._host_dispatch(self.archive, self.config, msg)

    def test_lists_only_batch_add_files_at_the_top(self) -> None:
        (self.staging / 'batch-add.txt').write_bytes(b'https://www.findagrave.com/memorial/900000001\n')
        (self.staging / 'Batch-Add-hartleys.JSON').write_text('[]', encoding='utf-8')
        (self.staging / 'notes.txt').write_text('not a list', encoding='utf-8')
        (self.staging / 'batch-add.csv').write_text('not a list', encoding='utf-8')
        bundle = self.staging / 'batch-add-bundle.txt'
        bundle.mkdir()                                   # a folder, not a list
        sub = self.staging / 'some-bundle'
        sub.mkdir()
        (sub / 'batch-add.txt').write_text('inside a bundle', encoding='utf-8')
        r = self._ask({'action': 'batchLists'})
        self.assertTrue(r['ok'], r)
        self.assertEqual([f['name'] for f in r['files']], ['Batch-Add-hartleys.JSON', 'batch-add.txt'])
        first = r['files'][1]
        self.assertEqual(first['text'], 'https://www.findagrave.com/memorial/900000001\n')
        self.assertEqual(len(first['stamp']), 64)

    def test_no_staging_folder_is_no_lists(self) -> None:
        self.config = {'capture_staging': str(Path(self._tmp.name) / 'missing')}
        r = self._ask({'action': 'batchLists'})
        self.assertEqual((r['ok'], r['files']), (True, []))

    def test_oversized_list_is_named_not_dropped(self) -> None:
        (self.staging / 'batch-add-big.txt').write_bytes(b'x' * (capture._BATCH_LIST_ANSWER_CAP + 1))
        r = self._ask({'action': 'batchLists'})
        self.assertEqual(r['files'], [])
        self.assertEqual(r['skipped'][0]['name'], 'batch-add-big.txt')

    def _read(self, name: str) -> dict:
        return next(f for f in self._ask({'action': 'batchLists'})['files'] if f['name'] == name)

    def test_rewrite_keeps_what_is_left_atomically(self) -> None:
        path = self.staging / 'batch-add.txt'
        path.write_bytes(b'one\ntwo\n')
        f = self._read('batch-add.txt')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'],
                       'text': '# not understood: x\ntwo\n'})
        self.assertEqual((r['ok'], r['written']), (True, True))
        self.assertEqual(path.read_bytes(), b'# not understood: x\ntwo\n')
        self.assertEqual(sorted(p.name for p in self.staging.iterdir()), ['batch-add.txt'])  # no temp left

    def test_rewrite_with_nothing_left_removes_the_list(self) -> None:
        path = self.staging / 'batch-add.txt'
        path.write_bytes(b'one\n')
        f = self._read('batch-add.txt')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': None})
        self.assertEqual(r, {'ok': True, 'removed': True})
        self.assertFalse(path.exists())

    def test_a_list_appended_to_after_reading_is_left_alone(self) -> None:
        path = self.staging / 'batch-add.txt'
        path.write_bytes(b'one\n')
        f = self._read('batch-add.txt')
        with path.open('ab') as fh:
            fh.write(b'appended by an agent\n')
        for text in ('', None, 'left\n'):
            r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': text})
            self.assertEqual(r, {'ok': True, 'changed': True})
        self.assertEqual(path.read_bytes(), b'one\nappended by an agent\n')

    def test_append_during_the_write_is_not_lost(self) -> None:
        # The append lands after the first check, while the temp file is
        # written: the second check, just before the swap, catches it.
        path = self.staging / 'batch-add.txt'
        path.write_bytes(b'one\n')
        f = self._read('batch-add.txt')
        real = capture.os.fdopen

        def fdopen_then_append(*a, **k):
            with path.open('ab') as fh:
                fh.write(b'two\n')
            return real(*a, **k)

        capture.os.fdopen = fdopen_then_append
        try:
            r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': 'x\n'})
        finally:
            capture.os.fdopen = real
        self.assertEqual(r, {'ok': True, 'changed': True})
        self.assertEqual(path.read_bytes(), b'one\ntwo\n')
        self.assertEqual(sorted(p.name for p in self.staging.iterdir()), ['batch-add.txt'])

    def test_rewrite_refuses_any_other_file(self) -> None:
        (self.staging / 'notes.txt').write_bytes(b'keep')
        for name in ('notes.txt', '../batch-add.txt', 'sub/batch-add.txt', None):
            r = self._ask({'action': 'batchListRewrite', 'name': name, 'stamp': 'x', 'text': None})
            self.assertFalse(r['ok'], name)
        self.assertEqual((self.staging / 'notes.txt').read_bytes(), b'keep')

    def test_every_name_the_listing_reads_can_be_rewritten(self) -> None:
        # Audit F1: names with spaces, brackets or accents were listed (and
        # queued every check) but refused by the rewrite, so never trimmed.
        for name in ('batch-add (1).txt', 'batch-add Hartleys.txt', 'batch-add-müller.txt'):
            path = self.staging / name
            path.write_bytes(b'one\n')
            f = self._read(name)
            r = self._ask({'action': 'batchListRewrite', 'name': name, 'stamp': f['stamp'], 'text': None})
            self.assertEqual(r, {'ok': True, 'removed': True}, name)
            self.assertFalse(path.exists(), name)

    def test_a_list_too_big_for_one_answer_is_named_never_cut(self) -> None:
        # Audit F3: Chrome refuses a host answer over 1 MB. Text that JSON
        # escapes (é becomes \\u00e9, six bytes) grows past the cap although
        # the file is well under it on disk.
        (self.staging / 'batch-add-big.txt').write_text('é' * 200_000 + '\n', encoding='utf-8')
        r = self._ask({'action': 'batchLists'})
        self.assertEqual(r['files'], [])
        self.assertEqual(r['skipped'], [{'name': 'batch-add-big.txt',
                                         'reason': 'too big to read at once: split it into smaller files'}])
        self.assertLess(len(json.dumps(r)), capture._NATIVE_ANSWER_MAX)

    def test_lists_kept_in_the_folder_never_crowd_out_a_new_one(self) -> None:
        # Codex PRRT_kwDOS6vm6c7AQg4b: 50 kept lists (notes, lines not
        # understood) filled every check, so a new list was never reached.
        for n in range(capture._BATCH_LIST_MAX_FILES):
            (self.staging / f'batch-add-{n:02d}.txt').write_text(f'# notes {n}\n', encoding='utf-8')
        (self.staging / 'batch-add-zz-new.txt').write_text('new\n', encoding='utf-8')
        first = self._ask({'action': 'batchLists'})
        self.assertEqual(len(first['files']), capture._BATCH_LIST_MAX_FILES)
        self.assertEqual(first['skipped'][0]['name'], 'batch-add-zz-new.txt')
        # The panel passes the stamps of the lists it left as they were.
        known = [f['stamp'] for f in first['files']]
        second = self._ask({'action': 'batchLists', 'known': known})
        self.assertEqual([f['name'] for f in second['files']], ['batch-add-zz-new.txt'])
        self.assertEqual(second['skipped'], [])
        # A known list he changes is read again.
        (self.staging / 'batch-add-00.txt').write_text('# notes 0\nmore\n', encoding='utf-8')
        third = self._ask({'action': 'batchLists', 'known': known})
        self.assertEqual(sorted(f['name'] for f in third['files']), ['batch-add-00.txt', 'batch-add-zz-new.txt'])

    def test_a_rewrite_answers_the_stamp_of_what_it_wrote(self) -> None:
        path = self.staging / 'batch-add.txt'
        path.write_bytes(b'one\ntwo\n')
        f = self._read('batch-add.txt')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': 'two\n'})
        self.assertEqual(r['stamp'], self._read('batch-add.txt')['stamp'])

    def test_lists_past_the_answer_cap_wait_for_the_next_check(self) -> None:
        for n in range(4):
            (self.staging / f'batch-add-{n}.txt').write_text('x' * 300_000 + '\n', encoding='utf-8')
        r = self._ask({'action': 'batchLists'})
        self.assertEqual([f['name'] for f in r['files']], ['batch-add-0.txt', 'batch-add-1.txt'])
        self.assertEqual([s['name'] for s in r['skipped']], ['batch-add-2.txt', 'batch-add-3.txt'])
        self.assertIn('read at the next check', r['skipped'][0]['reason'])
        self.assertLess(len(json.dumps(r)), capture._NATIVE_ANSWER_MAX)

    def test_an_answer_too_big_for_chrome_is_refused_cleanly(self) -> None:
        buf = io.BytesIO()
        capture._write_native_message(buf, {'ok': True, 'text': 'x' * (1024 * 1024)})
        buf.seek(0)
        sent = capture._read_native_message(buf)
        self.assertFalse(sent['ok'])
        self.assertIn('too big', sent['error'])

    def test_a_windows_text_list_is_read_exactly_and_written_back_as_utf8(self) -> None:
        # Audit F4: bytes that are not UTF-8 were turned into U+FFFD, and the
        # rewrite then wrote the replacement characters into his file.
        path = self.staging / 'batch-add.txt'
        path.write_bytes('# Müller family\nnot an address\n'.encode('cp1252'))
        f = self._read('batch-add.txt')
        self.assertEqual(f['text'], '# Müller family\nnot an address\n')
        self.assertEqual(f['encoding'], 'cp1252')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': f['text']})
        self.assertEqual((r['ok'], r['written']), (True, True))
        self.assertEqual(path.read_bytes(), '# Müller family\nnot an address\n'.encode('utf-8'))
        utf8 = self.staging / 'batch-add-2.txt'
        utf8.write_bytes(b'\xef\xbb\xbf# M\xc3\xbcller\n')
        g = self._read('batch-add-2.txt')
        self.assertEqual((g['text'], g.get('encoding')), ('# Müller\n', None))

    def test_one_windows_line_in_a_utf8_list_leaves_the_rest_as_written(self) -> None:
        # Re-audit A: PowerShell 5.1's Add-Content appends Windows text to a
        # UTF-8 file. Reading the whole file as cp1252 turned "Großvater"
        # into "GroÃŸvater", and the rewrite saved it that way.
        path = self.staging / 'batch-add.txt'
        path.write_bytes('# Großvater Müller\r\n'.encode('utf-8') + 'Müller line\n'.encode('cp1252')
                         + 'last é'.encode('utf-8'))
        f = self._read('batch-add.txt')
        self.assertEqual(f['text'], '# Großvater Müller\r\nMüller line\nlast é')
        self.assertEqual(f['encoding'], 'mixed')

    def test_a_list_already_holding_a_replacement_character_can_be_trimmed(self) -> None:
        # Re-audit C: refused only when the new text adds one.
        path = self.staging / 'batch-add.txt'
        path.write_bytes('# M�ller\none\n'.encode('utf-8'))
        f = self._read('batch-add.txt')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': '# M�ller\n'})
        self.assertEqual((r['ok'], r['written']), (True, True))
        self.assertEqual(path.read_bytes(), '# M�ller\n'.encode('utf-8'))
        f = self._read('batch-add.txt')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'],
                       'text': '# M�ller �\n'})
        self.assertFalse(r['ok'])

    def test_a_name_ending_in_a_newline_is_not_a_list_name(self) -> None:
        self.assertFalse(capture._batch_list_name_ok('batch-add.txt\n'))

    def test_a_replacement_character_is_never_written(self) -> None:
        path = self.staging / 'batch-add.txt'
        path.write_bytes(b'one\n')
        f = self._read('batch-add.txt')
        r = self._ask({'action': 'batchListRewrite', 'name': f['name'], 'stamp': f['stamp'], 'text': 'M�ller\n'})
        self.assertFalse(r['ok'])
        self.assertEqual(path.read_bytes(), b'one\n')

    def test_a_list_already_gone_is_said(self) -> None:
        r = self._ask({'action': 'batchListRewrite', 'name': 'batch-add.txt', 'stamp': 'x', 'text': None})
        self.assertEqual(r, {'ok': True, 'gone': True})

    def test_ingest_never_takes_a_list_for_a_bundle(self) -> None:
        (self.staging / 'batch-add.txt').write_bytes(b'one\n')
        _staging, bundles = capture.staged_bundles(self.config)
        self.assertEqual(bundles, [])


if __name__ == '__main__':
    unittest.main()
