"""
test_serve.py - the `fha serve` localhost workbench (plan 17, Wave 3).

Runs a REAL server on 127.0.0.1:0 against a tempdir copy of example-archive
(setUpClass skips when the fixture is absent, like test_person's round-trip
class). The security invariants are the whole trust boundary, so they are tested
as hard acceptance criteria: traversal, Host-header spoofing, CSRF, upload
sanitization, and /api/open confinement. Functional coverage proves the two-step
dry-run/apply flow: a dry run leaves the record tree byte-identical, and a live
claim.review flips a fixture claim, stamps `reviewed:`, echoes the exact CLI
command, and invalidates the snapshot so the next GET rebuilds it.

serve.py imports site.py under the private name `fha_site`; this test imports
serve.py directly (its own import wiring handles the site load).
"""

import argparse
import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import shlex
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

EXAMPLE = ROOT / 'example-archive'
THOMAS_PROFILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
                  'hartley__thomas_edward_p-de957bcda1.md')

import serve  # noqa: E402
import index as index_mod  # noqa: E402
import process  # noqa: E402
import test_site_indexes as site_indexes  # noqa: E402  (where Chrome is)
from _cdp import Cdp  # noqa: E402
from _lib import load_fha_yaml, read_record  # noqa: E402
from index_equivalence import assert_matches_full_rebuild, index_is_fresh  # noqa: E402


def _tree_hash(root: Path) -> str:
    """SHA-256 over the record trees (not .cache/, not assets) - the bytes a
    dry run must never change."""
    h = hashlib.sha256()
    for base in ('sources', 'people', 'places', 'notes'):
        for p in sorted((root / base).rglob('*')):
            if p.is_file():
                h.update(p.relative_to(root).as_posix().encode())
                h.update(p.read_bytes())
    return h.hexdigest()


class _ServeCase(unittest.TestCase):
    # The workbench snapshot takes about two seconds to build, and a page GET
    # builds it on demand anyway. Only a class that tests the snapshot itself
    # (staleness, deletion, rebuild results) builds one before its test runs.
    needs_snapshot = False

    @classmethod
    def setUpClass(cls) -> None:
        if not EXAMPLE.is_dir():
            raise unittest.SkipTest('example-archive not present')

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'arc'
        shutil.copytree(EXAMPLE, self.root, ignore=shutil.ignore_patterns('generated'))
        self.config = load_fha_yaml(self.root, strict=True)
        index_mod.build_index(self.root, self.config)
        self.state = serve.ServeState(self.root, self.config, 0)
        if self.needs_snapshot:
            # Until it is done: a page request stops waiting after 20 seconds,
            # and a busy machine would then build pages under the test.
            serve.ensure_snapshot(self.state, wait=120)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), serve._Handler)
        self.httpd.state = self.state
        self.port = self.httpd.server_address[1]
        self.state.port = self.port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        # A page build still running on its thread must finish before the
        # archive copy is deleted under it (WinError 145 on Windows).
        deadline = time.monotonic() + 120
        while getattr(self.state, '_build_running', False) and time.monotonic() < deadline:
            time.sleep(0.05)
        self._tmp.cleanup()

    # - request helpers -

    def req(self, method, path, *, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        h = {'Host': host or f'127.0.0.1:{self.port}'}
        if headers:
            h.update(headers)
        conn.request(method, path, body=body, headers=h)
        r = conn.getresponse()
        status = r.status
        data = r.read()
        rheaders = dict(r.getheaders())
        conn.close()
        return status, data, rheaders

    def csrf(self):
        _s, d, _h = self.req('GET', '/')
        import re
        m = re.search(rb'name="fha-csrf" content="([0-9a-f]+)"', d)
        return m.group(1).decode() if m else None

    def post_run(self, verb, args, dry_run, csrf=True):
        headers = {'Content-Type': 'application/json'}
        if csrf:
            headers['X-FHA-CSRF'] = self.state.csrf_token
        body = json.dumps({'verb': verb, 'args': args, 'dry_run': dry_run})
        return self.req('POST', '/api/run', body=body, headers=headers)

    def a_suggested_claim(self):
        import sqlite3
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute(
                "SELECT id, source_id FROM claims WHERE status='suggested' LIMIT 1").fetchone()
        finally:
            conn.close()
        return row


class ToolsUpdatedTests(_ServeCase):
    """`fha update-tools` while the workbench is open: the old program is
    still at work, so every page says to start it again."""

    def test_every_page_says_so_and_only_then(self) -> None:
        said = serve._TOOLS_UPDATED_TEXT.encode()
        pages = ('/', '/review', '/inbox')
        for path in pages:
            self.assertNotIn(said, self.req('GET', path)[1], path)
        with mock.patch.object(serve, '_TOOL_FILES_AT_START', {'index.py': (1, 1)}):
            for path in pages:
                status, body, headers = self.req('GET', path)
                self.assertEqual(status, 200)
                self.assertEqual(body.count(said), 1, path)
                self.assertEqual(headers['Content-Length'], str(len(body)))
            self.assertNotIn(said, self.req('GET', '/api/find?q=hartley')[1])


class HomeAndChromeTests(_ServeCase):
    def test_home_ok_with_servebar_and_csrf(self):
        s, d, h = self.req('GET', '/')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn('fha serve', txt)               # serve bar chrome
        self.assertIn('name="fha-csrf"', txt)          # CSRF meta tag
        self.assertEqual(h.get('Cache-Control'), 'no-store')
        self.assertEqual(h.get('X-Content-Type-Options'), 'nosniff')

    def test_person_page_uses_root_asset_urls_not_relative_escape(self):
        # Thomas Hartley has a portrait in the fixture.
        s, d, _h = self.req('GET', '/persons/p-de957bcda1.html')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn('record:', txt)                  # workbench record strip
        # Asset hrefs must be /root/ URLs, never ../../ escapes over HTTP.
        self.assertIn('/root/', txt)
        self.assertNotIn('src="../../', txt)
        self.assertNotIn('src="..\\', txt)

    def test_person_page_lists_searches_on_other_websites(self):
        # Thomas Hartley's page offers pre-filled searches; each opens in a new
        # tab without telling the site which address the owner came from.
        s, d, _h = self.req('GET', '/persons/p-de957bcda1.html')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn('wb-research-links', txt)
        self.assertIn('target="_blank"', txt)
        self.assertIn('rel="noopener noreferrer"', txt)
        self.assertIn('q.surname=Hartley', txt)

    def test_people_together_migrates_legacy_dismissed_and_logs_it(self) -> None:
        # #48: `gather_together` calls `cooccur.run_cooccur`, which can migrate
        # a legacy `.cache/cooccur_dismissed.json` forward on its own - the
        # one write this "human gate: every write is preview -> confirm"
        # module allows without a confirm step. It must never be silent:
        # this asserts the console note serve.py's own foreground terminal
        # (the human's actual gate here) prints when it happens.
        legacy_path = self.root / '.cache' / 'cooccur_dismissed.json'
        legacy_path.write_text(json.dumps({'pairs': [['p-nonexistent1', 'p-nonexistent2']]}),
                                encoding='utf-8')
        new_path = self.root / 'notes' / 'cooccur_dismissed.json'
        self.assertFalse(new_path.exists())

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            serve.gather_together(self.state)

        self.assertTrue(new_path.exists())
        self.assertFalse(legacy_path.exists())
        self.assertIn('notes/cooccur_dismissed.json', stderr.getvalue())

    def test_parked_claim_leaves_the_review_queue(self):
        # "Not sure yet" keeps a claim `suggested` and dates it (SPEC §8.1);
        # the queue lists never-reviewed drafts only, so it leaves the queue.
        import claim as claim_mod
        claims = [i for i in serve.gather_review(self.state)['items']
                  if i.get('actions') == 'claim']
        self.assertTrue(claims, 'fixture must have a suggested claim for this to prove anything')
        cid = claims[0]['claim_id']
        result = claim_mod.run_claim(self.root, claim_id=cid, status='suggested')
        self.assertTrue(result.ok, result.messages)
        serve.invalidate_snapshot(self.state)
        serve.ensure_snapshot(self.state)
        after = [i['claim_id'] for i in serve.gather_review(self.state)['items']
                 if i.get('actions') == 'claim']
        self.assertNotIn(cid, after)

    def test_review_and_inbox_render(self):
        # 'Review'/'Inbox' appear in the servebar nav on every page, so those
        # words alone cannot tell a working queue render from a broken one -
        # assert the actual queue-item markup and a real fixture claim's
        # value/inbox item name instead.
        review_data = serve.gather_review(self.state)
        self.assertTrue(review_data['items'], 'fixture must have a suggested claim for this to prove anything')
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn('class="queue-item"', txt)
        self.assertIn(review_data['items'][0]['headline'], txt)

        inbox_data = serve.gather_inbox(self.state)
        self.assertTrue(inbox_data['items'], 'fixture must have inbox contents for this to prove anything')
        s, d, _h = self.req('GET', '/inbox')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn('class="wb-inbox-list"', txt)
        self.assertIn(inbox_data['items'][0]['name'], txt)


class SecurityTests(_ServeCase):
    def test_traversal_variants_are_rejected(self):
        for path in ('/persons/../../fha.yaml', '/%2e%2e/fha.yaml',
                     '/persons/..%2f..%2ffha.yaml', '/root/photos/../../fha.yaml',
                     '/root/nope/x', '/root/documents/..%2f..%2ffha.yaml'):
            s, d, _h = self.req('GET', path)
            self.assertGreaterEqual(s, 400, f'{path} should be 4xx, got {s}')
            self.assertNotIn(b'root_person', d)   # fha.yaml never leaks

    def test_host_header_spoof_403(self):
        s, _d, _h = self.req('GET', '/', host='evil.example.com')
        self.assertEqual(s, 403)
        s, _d, _h = self.req('GET', '/', host='evil.example.com:1234')
        self.assertEqual(s, 403)

    def test_localhost_host_allowed(self):
        s, _d, _h = self.req('GET', '/', host=f'localhost:{self.port}')
        self.assertEqual(s, 200)

    def test_post_without_csrf_403(self):
        s, _d, _h = self.post_run('index.rebuild', {}, False, csrf=False)
        self.assertEqual(s, 403)

    def test_post_with_non_ascii_csrf_is_plain_403(self):
        # compare_digest on str raises TypeError for non-ASCII; the gate must
        # answer a garbage header with a plain 403, never an exception.
        s, _d, _h = self.req('POST', '/api/run', body=b'{}',
                             headers={'Content-Type': 'application/json',
                                      'X-FHA-CSRF': 'café'})
        self.assertEqual(s, 403)

    def test_snapshot_from_previous_session_is_stale(self):
        # The CSRF token is baked into snapshot pages, so a snapshot built by a
        # DIFFERENT serve process must read as stale even when no record
        # changed - otherwise every Apply after a restart 403s.
        serve.ensure_snapshot(self.state)
        self.assertFalse(serve.snapshot_is_stale(self.state))
        restarted = serve.ServeState(self.root, self.config, self.port)
        self.assertTrue(serve.snapshot_is_stale(restarted))

    def test_post_with_wrong_csrf_403(self):
        s, _d, _h = self.req('POST', '/api/run',
                             body=json.dumps({'verb': 'index.rebuild', 'dry_run': False}),
                             headers={'Content-Type': 'application/json',
                                      'X-FHA-CSRF': 'deadbeef' * 4})
        self.assertEqual(s, 403)


class PagesOnDiskTests(_ServeCase):
    """The pages on disk hold nothing of one session: serve puts the security
    token, the port and the counts in as it sends a page."""
    needs_snapshot = True

    def test_no_file_on_disk_holds_the_token(self):
        self.req('GET', '/')
        token = self.state.csrf_token.encode('ascii')
        files = [p for p in (self.root / '.cache').rglob('*') if p.is_file()]
        self.assertGreater(len(files), 50)
        self.assertEqual([str(p) for p in files if token in p.read_bytes()], [])
        page = (self.state.snapshot_dir / 'index.html').read_text(encoding='utf-8')
        self.assertIn('<meta name="fha-csrf" content="">', page)

    def test_every_page_is_sent_with_the_token_the_port_and_the_counts(self):
        review, inbox = serve._counts(self.state)
        folder = self.state.snapshot_dir
        pages = [next((folder / sub).glob('*.html')) for sub in ('persons', 'sources', 'places')]
        for page in [folder / 'index.html', *pages]:
            path = '/' + page.relative_to(folder).as_posix()
            s, d, h = self.req('GET', path)
            self.assertEqual((s, h['Cache-Control']), (200, 'no-store'), path)
            self.assertEqual(int(h['Content-Length']), len(d))
            txt = d.decode('utf-8')
            self.assertEqual(txt.count(self.state.csrf_token), 1, path)
            self.assertIn(f'<meta name="fha-csrf" content="{self.state.csrf_token}">', txt)
            self.assertIn(f'127.0.0.1:{self.port} - this machine only', txt)
            self.assertIn(f'data-wb-counts="review">{review}<', txt)
            self.assertIn(f'data-wb-counts="inbox">{inbox}<', txt)

    def test_a_page_of_his_own_gets_no_token_and_cannot_act_for_him(self):
        # A page a cousin made may hold a script, and the workbench can
        # change the archive (SPEC §12.5).
        html = b'<html><head><meta name="fha-csrf" content=""></head><body>Lines</body></html>'
        folder = self.root / 'notes' / 'site-pages'
        folder.mkdir(parents=True)
        (folder / 'lines.html').write_bytes(html)
        (folder / 'pages.yaml').write_text(
            'pages:\n' + ''.join(f'  - {{slug: {slug}, title: {slug}, file: lines.html, show_in: [menu]}}\n'
                                 for slug in ('lines', 'more')), encoding='utf-8')
        time.sleep(serve._MEMO_TTL + 0.1)
        for path in ('/pages/lines.html', '/PAGES/lines.html', '/pages/./more.html'):
            s, d, h = self.req('GET', path)
            if s == 404 and path.startswith('/PAGES'):
                continue        # a disk that tells capitals apart
            self.assertEqual((s, d), (200, html), path)
            self.assertIn('sandbox', h['Content-Security-Policy'])
            self.assertNotIn('allow-same-origin', h['Content-Security-Policy'])
        for path in ('/', '/pages/index.html'):       # the tools' own
            s, d, h = self.req('GET', path)
            self.assertEqual((s, d.count(self.state.csrf_token.encode('ascii'))), (200, 1), path)
            self.assertNotIn('Content-Security-Policy', h)

    def test_a_records_own_words_never_get_the_token(self):
        # A record that quotes the place the token goes: only the page's own
        # head is filled in.
        page = next((self.root / 'people').rglob('hartley__thomas_edward_p-de957bcda1.md'))
        text = page.read_text(encoding='utf-8')
        page.write_text(text.replace(
            '## Biography\n', '## Biography\n\n<meta name="fha-csrf" content="">\n'
            '[look](https://example.org/?q=<meta name="fha-csrf" content="">)\n', 1), encoding='utf-8')
        self.assertNotEqual(page.read_text(encoding='utf-8'), text)
        time.sleep(serve._MEMO_TTL + 0.1)
        s, d, _h = self.req('GET', '/persons/p-de957bcda1.html')
        self.assertEqual(s, 200)
        self.assertIn(b'&lt;meta name=', d)
        self.assertEqual(d.count(self.state.csrf_token.encode('ascii')), 1)
        self.assertLess(d.index(self.state.csrf_token.encode('ascii')), d.index(b'</head>'))


class FindTests(_ServeCase):
    def test_find_returns_results(self):
        s, d, h = self.req('GET', '/api/find?q=Hartley')
        self.assertEqual(s, 200)
        self.assertIn('application/json', h.get('Content-Type', ''))
        results = json.loads(d)['results']
        self.assertTrue(results)
        self.assertIn('id', results[0])
        self.assertIn('type', results[0])

    def test_find_unknown_kind_is_a_plain_400(self):
        # Same rule as an unknown verb: a typo'd kind must be a named 400,
        # never a silently empty result set.
        s, d, _h = self.req('GET', '/api/find?q=Hartley&kind=persno')
        self.assertEqual(s, 400)
        self.assertIn('persno', d.decode('utf-8'))

    def test_find_valid_kind_filter_still_works(self):
        s, d, _h = self.req('GET', '/api/find?q=Hartley&kind=person')
        self.assertEqual(s, 200)
        results = json.loads(d)['results']
        self.assertTrue(all(r['type'] == 'person' for r in results))

    def test_a_name_typed_with_another_apostrophe(self):
        # "Search people" and the place pickers: O'Brien, O’Brien and OBrien
        # are one name, whichever way the record has it.
        import sqlite3
        from urllib.parse import quote
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            conn.execute("INSERT INTO persons(id, name, living, tier, path) VALUES "
                         "('p-typ0000001', 'Mary O’Brien', 'false', 'stub', 'people/x.md')")
            conn.execute("INSERT INTO places(id, name) VALUES ('l-typ0000001', 'O''Brien Landing')")
            conn.commit()
        finally:
            conn.close()
        for typed in ("O'Brien", 'O’Brien', 'OBrien'):
            for kind, record in (('person', 'p-typ0000001'), ('place', 'l-typ0000001')):
                with self.subTest(typed=typed, kind=kind):
                    s, d, _h = self.req('GET', f'/api/find?q={quote(typed)}&limit=8&kind={kind}')
                    self.assertEqual(s, 200)
                    self.assertEqual([r['id'] for r in json.loads(d)['results']], [record])


class SearchWarningsTests(_ServeCase):
    """The workbench search box carries the two warnings the CLI carries.

    `fha find --text` has said since #46 how much of the archive it could not
    read (D14), and since the transcript work which of its hits nobody has
    checked against the image (D15). The box in the browser is the same search
    over the same index, and a person reading a short result list there is at
    exactly the moment #46 records - about to read "nothing found" as "not in
    any source". If the fix stops at the API, it stops before the human."""

    # A valid Crockford S-id (SPEC §10) for the injected transcript.
    SID = 's-9r2t4w6x8y'
    REL = 'documents/charts/chart-transcript_S-9R2T4W6X8Y.md'

    def _inject_unchecked_transcript(self):
        """Put one unreviewed AI transcript into the index the server reads.

        Written straight into `.cache/index.sqlite` rather than through a file
        + `fha index` run because what is under test is the search path, not
        the indexer - test_index already owns how a `role: transcript`
        companion gets loaded, and test_find owns the marker rule."""
        import sqlite3
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            conn.execute(
                "INSERT INTO sources(id, title, path) VALUES (?,?,?)",
                (self.SID, 'A hand-drawn chart', f'sources/other/chart_{self.SID}.md'))
            conn.execute(
                'INSERT INTO transcripts_fts(source_id, path, content) VALUES (?,?,?)',
                (self.SID, self.REL,
                 '[Page 1]\nHartlee kept the west field.\n'
                 '\n<!-- AI-DRAFT 2026-08-16 a-model - transcript of chart.jpg, '
                 'pages 1-1; not yet checked against the image by a human -->\n'))
            conn.commit()
        finally:
            conn.close()

    def test_the_search_response_carries_the_coverage_caveat(self):
        s, d, _h = self.req('GET', '/api/find?q=Hartley')
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['results'])
        self.assertIn('no searchable text for', payload['coverage'])
        self.assertIn('fha source extract', payload['coverage'])

    def test_a_search_that_finds_nothing_still_explains_itself(self):
        # The #46 moment: an empty dropdown is the least informative and most
        # dangerous answer this box can give, so it is the one that most needs
        # the caveat beside it.
        s, d, _h = self.req('GET', '/api/find?q=zzznotinthisarchivezzz')
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertEqual(payload['results'], [])
        self.assertIn('could not look everywhere', payload['coverage'])

    def test_an_unchecked_transcript_hit_is_flagged_in_the_response(self):
        self._inject_unchecked_transcript()
        s, d, _h = self.req('GET', '/api/find?q=Hartlee&limit=50')
        self.assertEqual(s, 200)
        hits = {r['id']: r for r in json.loads(d)['results']}
        self.assertIn(self.REL, hits)
        self.assertIs(hits[self.REL].get('unchecked'), True)

    def test_ordinary_hits_gain_no_key(self):
        # Present-or-absent, never `"unchecked": false` - and never on a record
        # hit at all, whose label is what a person wrote down.
        s, d, _h = self.req('GET', '/api/find?q=Hartley&kind=person')
        for hit in json.loads(d)['results']:
            self.assertEqual(set(hit), {'id', 'type', 'label', 'detail'})

    def test_the_shipped_frontend_renders_both(self):
        # There is no JS test harness in this repo (see the note on
        # test_live_claim_review_place_id_writes_structured_place), so this
        # pins the served asset itself: the script the browser actually gets
        # reads both fields, and the stylesheet defines what they render as.
        # Without this the server could keep answering correctly while the
        # dropdown silently dropped both warnings on the floor.
        s, js, _h = self.req('GET', '/assets/workbench.js')
        self.assertEqual(s, 200)
        js = js.decode('utf-8')
        self.assertIn('hit.unchecked', js)
        self.assertIn('j.coverage', js)
        s, css, _h = self.req('GET', '/assets/workbench.css')
        self.assertEqual(s, 200)
        css = css.decode('utf-8')
        self.assertIn('.wb-unchecked', css)
        self.assertIn('.wb-coverage', css)


class CoverageIsNotCountedForPickerLookupsTests(_ServeCase):
    """The coverage count is for the search bar, and only the search bar.

    Counting it means two indexed scans - all of `source_files`, and
    `transcripts_fts`'s key column - and /api/find runs on every debounced
    keystroke. The person and place pickers ask "which record do you mean";
    they never render the caveat and could not use it if they had it. So a
    `kind`-filtered request must not pay for the count at all, and a response
    that merely omits the field while still computing it would leave the cost
    exactly where it was.
    """

    def _count_calls(self, path):
        """Drive one request with the counter under a spy; return (calls, payload)."""
        import find as find_mod
        calls = []
        real = find_mod._count_sources_without_text

        def spy(conn):
            calls.append(1)
            return real(conn)

        find_mod._count_sources_without_text = spy
        try:
            s, d, _h = self.req('GET', path)
        finally:
            find_mod._count_sources_without_text = real
        self.assertEqual(s, 200)
        return len(calls), json.loads(d)

    def test_a_kind_filtered_lookup_never_runs_the_count(self):
        calls, payload = self._count_calls('/api/find?q=Hartley&kind=person')
        self.assertEqual(calls, 0, 'the picker paid for a count nothing renders')
        self.assertIsNone(payload['coverage'])
        self.assertTrue(payload['results'], 'the search itself must still work')

    def test_the_search_bar_still_runs_it(self):
        # The other half: the whole-archive search is the surface the caveat
        # exists for, and gating the wrong way would silently take it away.
        calls, payload = self._count_calls('/api/find?q=Hartley')
        self.assertEqual(calls, 1)
        self.assertIn('no searchable text for', payload['coverage'] or '')

    def test_the_api_cannot_give_two_coverage_answers_for_one_query(self):
        # The count is archive-wide. Recomputing it over the filtered rows
        # would produce a second, smaller number for the same archive - so the
        # filtered answer is absence, never a rival number.
        _c, unfiltered = self._count_calls('/api/find?q=Hartley')
        _c, filtered = self._count_calls('/api/find?q=Hartley&kind=person')
        self.assertIsNotNone(unfiltered['coverage'])
        self.assertIsNone(filtered['coverage'])

    def test_the_frontend_asks_for_coverage_only_where_it_shows_it(self):
        # The gate is only safe because the shipped script never renders the
        # caveat for a kinded lookup: it is inside the `!opts.kind` branch, and
        # `j.coverage` appears nowhere else in the file.
        import re
        s, js, _h = self.req('GET', '/assets/workbench.js')
        self.assertEqual(s, 200)
        js = js.decode('utf-8')
        guard = js.index("if ((!opts || !opts.kind) && listEl.closest('.wb-search-results'))")
        end = js.index('wb-search-echo')      # the next statement in that block
        spots = [m.start() for m in re.finditer('coverage', js)]
        self.assertTrue(spots, 'the front end stopped reading coverage entirely')
        for spot in spots:
            self.assertTrue(guard < spot < end,
                            'coverage is read outside the unkinded search-bar branch: '
                            + js[max(0, spot - 80):spot + 80])


class ApiRunTests(_ServeCase):
    def test_unknown_verb_400(self):
        s, d, _h = self.post_run('nope.explode', {}, True)
        self.assertEqual(s, 400)
        self.assertFalse(json.loads(d)['ok'])

    def test_extra_args_400(self):
        row = self.a_suggested_claim()
        self.assertIsNotNone(row)
        s, d, _h = self.post_run('claim.review',
                                 {'claim_id': row[0], 'status': 'accepted', 'bogus': 'x'}, True)
        self.assertEqual(s, 400)

    def test_dry_run_leaves_tree_byte_identical(self):
        row = self.a_suggested_claim()
        before = _tree_hash(self.root)
        s, d, _h = self.post_run('claim.review', {'claim_id': row[0], 'status': 'accepted'}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertIn('cli_echo', payload)
        self.assertEqual(_tree_hash(self.root), before, 'dry-run must write nothing')

    def test_default_dry_run_when_flag_absent(self):
        # A POST with no dry_run key is a preview (defense in depth).
        row = self.a_suggested_claim()
        before = _tree_hash(self.root)
        body = json.dumps({'verb': 'claim.review', 'args': {'claim_id': row[0], 'status': 'accepted'}})
        s, _d, _h = self.req('POST', '/api/run', body=body,
                             headers={'Content-Type': 'application/json',
                                      'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertEqual(_tree_hash(self.root), before, 'no explicit dry_run:false must not write')

    def test_live_claim_review_flips_and_invalidates(self):
        row = self.a_suggested_claim()
        cid = row[0]
        before = _tree_hash(self.root)
        s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('--status accepted', payload['cli_echo'])
        # The tree changed and the marker was invalidated (next GET rebuilds).
        self.assertNotEqual(_tree_hash(self.root), before)
        self.assertFalse(self.state.marker.exists())
        # The change landed: status accepted + reviewed stamped.
        src = None
        for f in (self.root / 'sources').rglob('*.md'):
            if cid.lower() in f.read_text(encoding='utf-8').lower():
                src = f
                break
        self.assertIsNotNone(src)
        text = src.read_text(encoding='utf-8')
        self.assertIn('status: accepted', text)
        self.assertIn('reviewed:', text)
        # Next GET rebuilds the marker.
        self.req('GET', '/')
        self.assertTrue(self.state.marker.exists())

    def test_live_claim_review_batch_flips_multiple(self):
        # The grouped-review verdict (TOOLING §3b) must reach the workbench API,
        # not only the CLI: a claim_ids list routes through run_claim_batch, so
        # API/workbench callers can accept several claims in one status-only call
        # and get the all-ID echo. Previously claim.review took a single claim_id.
        # The example archive keeps one claim awaiting review, so the batch
        # disputes two accepted ones instead - the same grouped status write.
        import sqlite3
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            ids = [r[0] for r in conn.execute(
                "SELECT id FROM claims WHERE status = 'accepted' ORDER BY id LIMIT 2").fetchall()]
        finally:
            conn.close()
        self.assertEqual(len(ids), 2, 'fixture needs two accepted claims')
        s, d, _h = self.post_run(
            'claim.review', {'claim_ids': ids, 'status': 'disputed'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertIn('--status disputed', payload['cli_echo'])
        for cid in ids:                                  # echo names every id
            self.assertIn(cid, payload['cli_echo'])
        # Both landed as disputed in their source records.
        for cid in ids:
            found = False
            for f in (self.root / 'sources').rglob('*.md'):
                t = f.read_text(encoding='utf-8')
                if cid.lower() in t.lower():
                    self.assertIn('status: disputed', t)
                    found = True
                    break
            self.assertTrue(found, f'{cid} not found in any source record')

    def test_reindex_failure_after_a_successful_write_is_a_warning_not_a_false_failure(self):
        # P2 codex finding (round 5, PR #30): the engine write and its
        # follow-up reindex/snapshot-invalidation used to share one
        # try/except - a failure in the FOLLOW-UP step escaped run_api_run
        # entirely, hit do_POST's generic handler, and answered 500/"internal
        # error", which the workbench renders as "Nothing was written" even
        # though the record was already saved. The write must be reported as
        # what it was: a success, with a warning that the refresh needs a
        # manual `fha index`.
        row = self.a_suggested_claim()
        cid = row[0]
        real_reindex_after = serve._reindex_after

        def flaky_reindex_after(state, verb, result):
            raise RuntimeError('simulated index corruption')

        serve._reindex_after = flaky_reindex_after
        try:
            s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
        finally:
            serve._reindex_after = real_reindex_after
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)   # the write itself succeeded
        self.assertTrue(payload['changed'])       # and is reported as such
        msg = payload['messages'][-1]
        self.assertEqual(msg['level'], 'warning')
        self.assertIn('could not refresh automatically', msg['text'])
        self.assertEqual(msg['next_step'], 'fha index')
        # The record really was written to disk, despite the follow-up failure.
        src = None
        for f in (self.root / 'sources').rglob('*.md'):
            if cid.lower() in f.read_text(encoding='utf-8').lower():
                src = f
                break
        self.assertIsNotNone(src)
        self.assertIn('status: accepted', src.read_text(encoding='utf-8'))

    def test_person_new_apply_reuses_the_previewed_minted_id(self):
        # P2 codex finding (round 5, PR #30): the workbench's dry-run preview
        # calls person.new and shows a real minted P-id, but Apply used to
        # call the SAME engine again with dry_run:false - drawing a second,
        # DIFFERENT random id, so the record actually created never matched
        # what the preview showed. `/api/run`'s person.new verb now threads
        # a client-supplied person_id straight through to person.run_new, so
        # a client that reuses the preview's id gets that exact record.
        s, d, _h = self.post_run('person.new', {'name': 'Preview Reuse Test'}, True)
        self.assertEqual(s, 200)
        previewed = json.loads(d)['data']['person_id']
        s, d, _h = self.post_run(
            'person.new', {'name': 'Preview Reuse Test', 'person_id': previewed}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertEqual(payload['data']['person_id'], previewed)

    def test_person_new_surname_override_reaches_the_engine(self):
        # Issue #53's --surname escape hatch (person.run_new's `surname`
        # kwarg) is threaded through `_verb_person_new`, but the verb's
        # schema whitelist did not list it - `_coerce` rejected any request
        # carrying `surname` with a 400 before the new code ever ran. Prove
        # the API round-trips it end to end, the same as the CLI.
        s, d, _h = self.post_run(
            'person.new',
            {'name': 'Maria Jose Garcia Lopez', 'surname': 'Garcia Lopez'}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        filename = Path(payload['data']['path']).name
        self.assertTrue(filename.startswith('garcia_lopez__maria_jose_'), filename)

    def test_add_family_surname_override_reaches_the_engine(self):
        # Same schema gap as person.new, on person.add_family's typed-name
        # mint path (`_verb_add_family` also threads `surname` through).
        s, d, _h = self.post_run(
            'person.add_family',
            {'person_id': 'P-6f7g8h9jka', 'relation_type': 'sibling',
             'name': 'Maria Jose Garcia Lopez', 'surname': 'Garcia Lopez'}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        filename = Path(payload['data']['path']).name
        self.assertTrue(filename.startswith('garcia_lopez__maria_jose_'), filename)

    def test_claim_new_apply_reuses_the_previewed_minted_id(self):
        row = self.a_suggested_claim()
        sid = row[1]
        args = {'source_id': sid, 'claim_type': 'occupation', 'value': 'Reuse test claim'}
        s, d, _h = self.post_run('claim.new', args, True)
        self.assertEqual(s, 200)
        previewed = json.loads(d)['data']['claim_id']
        s, d, _h = self.post_run('claim.new', dict(args, claim_id=previewed), False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertEqual(payload['data']['claim_id'], previewed)

    def test_claim_new_forwards_negated_to_confirmed_absence(self):
        # P2 finding (PR #32): the `--negated` authoring path (a SPEC 8.6
        # confirmed absence) existed only on the CLI - the claim.new verb
        # rejected `negated` as an unexpected field, so the browser front door
        # could not write the confirmed-absence claim the change advertises,
        # even though it drives the same engine. Applying claim.new with
        # negated=True must land `negated: true` and its pairing
        # `evidence: negative`, exactly like `fha claim new --negated`.
        row = self.a_suggested_claim()
        sid = row[1]
        args = {'source_id': sid, 'claim_type': 'marriage',
                'value': 'no marriage found after research', 'negated': True}
        s, d, _h = self.post_run('claim.new', args, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        matches = [f for f in (self.root / 'sources').rglob('*.md')
                   if 'no marriage found after research' in f.read_text(encoding='utf-8')]
        self.assertEqual(len(matches), 1, matches)
        text = matches[0].read_text(encoding='utf-8')
        self.assertIn('negated: true', text)
        self.assertIn('evidence: negative', text)

    def test_claim_review_information_evidence_anchor_notes_reach_the_engine(self):
        # Issue #50's four new claim.py flags, threaded through _verb_claim_review,
        # must also be whitelisted in the claim.review verb's _coerce schema -
        # the exact gap PR #69/12c5f46 found and fixed for person.new's
        # --surname (a field reachable from the CLI but silently 400'd through
        # the JSON API because nobody added it to the schema dict).
        row = self.a_suggested_claim()
        cid = row[0]
        args = {'claim_id': cid, 'information': 'primary', 'evidence': 'direct',
                'anchor': '00:14:32', 'notes': 'Written through the workbench API.'}
        s, d, _h = self.post_run('claim.review', args, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        matches = [f for f in (self.root / 'sources').rglob('*.md')
                   if 'Written through the workbench API.' in f.read_text(encoding='utf-8')]
        self.assertEqual(len(matches), 1, matches)
        text = matches[0].read_text(encoding='utf-8')
        self.assertIn('information: primary', text)
        self.assertIn('evidence: direct', text)
        self.assertIn('anchor:', text)

    def test_claim_new_information_evidence_anchor_notes_reach_the_engine(self):
        row = self.a_suggested_claim()
        sid = row[1]
        args = {'source_id': sid, 'claim_type': 'occupation',
                'value': 'Mills fields via the API', 'information': 'secondary',
                'evidence': 'indirect', 'anchor': 'p. 9', 'notes': 'Minted through the API.'}
        s, d, _h = self.post_run('claim.new', args, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        matches = [f for f in (self.root / 'sources').rglob('*.md')
                   if 'Mills fields via the API' in f.read_text(encoding='utf-8')]
        self.assertEqual(len(matches), 1, matches)
        text = matches[0].read_text(encoding='utf-8')
        self.assertIn('information: secondary', text)
        self.assertIn('evidence: indirect', text)
        self.assertIn('notes: Minted through the API.', text)

    def test_process_file_apply_reuses_the_previewed_minted_source_id(self):
        # P2 codex finding (round 7, PR #30): same preview/apply mismatch as
        # person.new/claim.new above, for `process.file` - the dry-run
        # preview mints and shows a real S-id, but Apply used to call
        # run_process again with no way to reuse it, drawing a second,
        # different id. `process.file`'s schema now carries a `source_id`
        # round-trip key the same way, threaded through to
        # `_mint_one_source_id`'s override.
        target = self.root / 'documents' / 'transcripts' / 'new-interview.txt'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('a fresh transcript', encoding='utf-8')
        s, d, _h = self.post_run(
            'process.file', {'file': 'documents/transcripts/new-interview.txt'}, True)
        self.assertEqual(s, 200)
        preview_payload = json.loads(d)
        self.assertTrue(preview_payload['ok'], preview_payload)
        previewed = preview_payload['data']['source_id']
        self.assertTrue(previewed and previewed.upper().startswith('S-'))
        self.assertTrue(target.exists())  # dry run wrote nothing

        s, d, _h = self.post_run(
            'process.file',
            {'file': 'documents/transcripts/new-interview.txt', 'source_id': previewed},
            False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertEqual(payload['data']['source_id'], previewed)
        records = [
            f for f in (self.root / 'sources').rglob('*.md')
            if previewed.lower() in f.read_text(encoding='utf-8').lower()
        ]
        self.assertEqual(len(records), 1)

    def test_live_claim_review_place_id_writes_structured_place(self):
        # P2 codex finding (PR #30): the workbench claim-edit modal's place
        # lookup had no id target, so a place picked from the lookup could
        # only ever be submitted as `place_text` (a wikilink), never the
        # structured `place` L-id the picker promised to resolve. The
        # frontend fix lives in workbench.js/_modals.html (no JS test
        # harness in this repo); this locks in the server-side contract
        # those templates now drive - `place` alone reaches `run_claim` and
        # writes a real `place:` L-id, exactly like `fha claim --place`.
        # The obituary's education claim: written as "Manhattan, Kansas",
        # with no registry place yet.
        cid = 'c-fe0000003c'
        s, d, _h = self.post_run(
            'claim.review', {'claim_id': cid, 'place': 'L-7c1a9f4e22'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('--place L-7c1a9f4e22', payload['cli_echo'])
        src = None
        for f in (self.root / 'sources').rglob('*.md'):
            if cid.lower() in f.read_text(encoding='utf-8').lower():
                src = f
                break
        self.assertIsNotNone(src)
        text = src.read_text(encoding='utf-8')
        self.assertIn('place: l-7c1a9f4e22', text)
        # The source-as-written wording survives the id edit (SPEC §15:
        # backfilling place: never alters place_text; P2 codex finding,
        # round 4, PR #31 - the old switch-removes-the-other behavior made
        # any workbench claim edit erase it).
        self.assertIn('place_text: Manhattan, Kansas', text)


class ConfirmSearchVerbTests(_ServeCase):
    """The "Nothing found" button on the person page logs the search through
    `confirm.search`, previewed first, with the CLI command echoed."""

    ARGS = {'person_id': 'p-de957bcda1', 'repository': 'Ancestry',
            'terms': 'Thomas Hartley, born about 1840, New York', 'result': 'nil'}

    def test_no_dry_run_field_is_a_preview_and_writes_nothing(self):
        before = _tree_hash(self.root)
        body = json.dumps({'verb': 'confirm.search', 'args': self.ARGS})
        s, d, _h = self.req('POST', '/api/run', body=body,
                            headers={'Content-Type': 'application/json',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertEqual(_tree_hash(self.root), before)
        self.assertIn('- date:', ' '.join(m['text'] for m in json.loads(d)['messages']))

    def test_apply_appends_echoes_the_command_and_the_page_says_searched(self):
        s, d, _h = self.post_run('confirm.search', self.ARGS, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertEqual(
            payload['cli_echo'],
            'fha confirm search p-de957bcda1 --repository "Ancestry" '
            '--terms "Thomas Hartley, born about 1840, New York" --result nil')
        log = (self.root / 'notes' / 'research-log.md').read_text(encoding='utf-8')
        self.assertIn('  repository: Ancestry\n  terms: "Thomas Hartley, born about 1840, New York"\n'
                      '  result: nil\n', log)
        s, d, _h = self.req('GET', '/persons/p-de957bcda1.html')
        txt = d.decode('utf-8')
        today = __import__('datetime').date.today().isoformat()
        self.assertIn(f'searched {today}: nothing found', txt)


class DuplicateNameMintTests(_ServeCase):
    """The workbench's person.new mint asks about a name that already has
    a record (issue #282) instead of failing opaquely, and "Create a
    separate record anyway" carries force plus the previewed id to Apply."""

    def test_duplicate_preview_offers_force_and_apply_keeps_the_preview_id(self):
        s, d, _h = self.post_run('person.new', {'name': 'Ethel Hartley'}, True)
        self.assertEqual(s, 200)
        refused = json.loads(d)
        self.assertFalse(refused['ok'])
        self.assertEqual(refused['data']['status'], 'duplicate-name')
        self.assertEqual([m['id'] for m in refused['data']['duplicates']], ['p-c4b26bb4bc'])
        # The page builds its own wording from data['duplicates'] (id, name,
        # path), so the CLI's `--force` sentence never sits beside the button.
        self.assertTrue(all(m.get('path') and m.get('name')
                            for m in refused['data']['duplicates']))

        s, d, _h = self.post_run('person.new', {'name': 'Ethel Hartley', 'force': True}, True)
        preview = json.loads(d)
        self.assertTrue(preview['ok'], preview['messages'])
        self.assertIn('--force', preview['cli_echo'])
        pid = preview['data']['person_id']

        before = {p.name for p in (self.root / 'people').rglob('*.md')}
        s, d, _h = self.post_run(
            'person.new', {'name': 'Ethel Hartley', 'force': True, 'person_id': pid}, False)
        applied = json.loads(d)
        self.assertTrue(applied['ok'], applied['messages'])
        self.assertEqual(applied['data']['person_id'], pid)
        added = {p.name for p in (self.root / 'people').rglob('*.md')} - before
        self.assertEqual(added, {f'hartley__ethel_{pid.lower()}.md'})

    def test_workbench_js_renders_the_force_button_for_duplicate_name(self):
        s, js, _h = self.req('GET', '/assets/workbench.js')
        self.assertEqual(s, 200)
        js = js.decode('utf-8')
        self.assertIn("result.data.status === 'duplicate-name'", js)
        self.assertIn('data-wb-force-run', js)
        self.assertIn('mf._run.args.force = true', js)
        self.assertIn('Create a separate record anyway', js)
        # The refusal is re-worded for the page from data.duplicates rather
        # than showing the CLI's "run again with --force" sentence.
        self.assertIn('result.data.duplicates', js)


class SnapshotIndexFreshnessTests(_ServeCase):
    """P2 codex finding (round 3, PR #30): `ensure_snapshot` used to check
    `snapshot_is_stale` (which DOES watch record-file mtimes) but then call
    `run_site` without first rebuilding a stale `.cache/index.sqlite` -
    `open_index_db(..., strict=False)` only warns and still hands back rows
    from before the edit. The rebuilt snapshot then got stamped `.built`
    over stale content, hiding a record edit made outside serve until some
    unrelated file happened to bump the marker's staleness check again."""

    def test_ensure_snapshot_rebuilds_a_stale_index_before_rendering(self):
        import sqlite3
        row = self.a_suggested_claim()
        self.assertIsNotNone(row)
        cid, _sid = row
        src_path = None
        for f in (self.root / 'sources').rglob('*.md'):
            if cid.lower() in f.read_text(encoding='utf-8').lower():
                src_path = f
                break
        self.assertIsNotNone(src_path)

        # Add a brand-new claim item to the ## Claims block by hand - exactly
        # what a human editing the file directly (outside serve) would do.
        # This bumps the file's mtime past the already-built snapshot AND
        # leaves the index (built in setUp) with no row for the new claim.
        lines = src_path.read_text(encoding='utf-8').splitlines()
        heading_idx = next(i for i, ln in enumerate(lines) if ln.strip() == '## Claims')
        close_idx = next(i for i in range(heading_idx, len(lines)) if lines[i].strip() == '```')
        new_claim_id = 'C-zzzzzzzzzz'
        lines[close_idx:close_idx] = [
            '- value: "A brand-new fact added outside serve"',
            f'  id: {new_claim_id}',
            '  type: note',
            '  status: suggested',
        ]
        src_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

        serve.invalidate_snapshot(self.state)
        self.assertTrue(serve.snapshot_is_stale(self.state))
        serve.ensure_snapshot(self.state)

        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            found = conn.execute(
                'SELECT 1 FROM claims WHERE id = ?', (new_claim_id.lower(),)).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(
            found, 'ensure_snapshot must rebuild the index before rendering the snapshot')

    def test_an_event_changed_by_hand_is_noticed(self):
        serve.ensure_snapshot(self.state)
        self.assertFalse(serve.snapshot_is_stale(self.state))
        event = next((self.root / 'events').glob('hartley-cole-wedding_*.md'))
        event.write_text(event.read_text(encoding='utf-8').replace(
            'title: Hartley-Cole wedding', 'title: The Hartley wedding'), encoding='utf-8')
        later = time.time() + 5
        os.utime(event, (later, later))
        self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))


class PhotoIndexStalenessTests(_ServeCase):
    """P2 codex finding (round 3, PR #30): photo strips/portraits/captions
    render straight from `.cache/photos.sqlite`, but the staleness probe
    didn't watch it - a `fha photoindex scan`/`tag-person`/`set-summary`
    run while serve stayed open left the snapshot looking fresh over a
    stale catalog until an unrelated watched file happened to change."""

    def test_touching_photos_sqlite_marks_the_snapshot_stale(self):
        serve.ensure_snapshot(self.state)   # fresh baseline
        self.assertFalse(serve.snapshot_is_stale(self.state))
        photos_db = self.root / '.cache' / 'photos.sqlite'
        photos_db.write_text('', encoding='utf-8')
        future = time.time() + 5
        os.utime(photos_db, (future, future))
        # Bypass the short-TTL mtime memo (_MEMO_TTL, unrelated to this fix)
        # so the freshly-touched file is seen immediately rather than
        # possibly within the same 1s cache window as the baseline check.
        self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))


class UploadTests(_ServeCase):
    def _multipart(self, filename, content, fields=None):
        boundary = '----testboundary1234'
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n']
        body = parts[0].encode() + content + b'\r\n'
        for k, v in (fields or {}).items():
            body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'
                     f'{v}\r\n').encode()
        body += f'--{boundary}--\r\n'.encode()
        return boundary, body

    def test_upload_sanitizes_and_writes_only_into_inbox(self):
        boundary, body = self._multipart('../evil.txt', b'payload',
                                         fields={'what': 'a smoke note'})
        s, d, _h = self.req('POST', '/api/upload', body=body,
                            headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        inbox = self.root / 'inbox'
        self.assertTrue((inbox / 'evil.txt').is_file())         # basename only
        self.assertFalse((self.root / 'evil.txt').exists())     # no escape
        # The sidecar is named after the ASSET's stem (`evil`), never the full
        # `evil.txt` name - that is the form process.py's _find_sidecar looks
        # for (SPEC §12.1); the old `evil.txt.notes.md` form was never found.
        self.assertTrue((inbox / 'evil.notes.md').is_file())
        self.assertFalse((inbox / 'evil.txt.notes.md').exists())

    def test_upload_with_note_sidecar_is_found_by_fha_process(self):
        # End-to-end proof of fix 1: an uploaded note is not just SHAPED like
        # a sidecar, `fha process` must actually consume it.
        boundary, body = self._multipart(
            'grandpa-letter.txt', b'payload',
            fields={'what': 'A letter grandpa wrote in 1945.', 'who': 'Grandpa Joe'})
        s, d, _h = self.req('POST', '/api/upload', body=body,
                            headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        inbox = self.root / 'inbox'
        asset = inbox / 'grandpa-letter.txt'
        sidecar = inbox / 'grandpa-letter.notes.md'
        self.assertTrue(asset.is_file())
        self.assertTrue(sidecar.is_file())
        found = process._find_sidecar(asset)
        self.assertEqual(found, sidecar)
        meta, note_body = process._read_sidecar(sidecar)
        # The "what" text is prose body (-> ## Notes); the "who" hint is under
        # `people:`, the field _read_sidecar actually reads for names, so it
        # is folded into that same body rather than silently dropped.
        self.assertIn('A letter grandpa wrote in 1945.', note_body)
        self.assertIn('Grandpa Joe', note_body)

    def test_upload_note_sidecar_write_failure_is_reported_not_swallowed(self):
        # P2 codex finding (PR #30): a sidecar write failure AFTER the asset
        # bytes are already saved used to be swallowed (`except OSError:
        # pass`) - the API still answered 200 with no hint the note was
        # lost. It must now surface as a warning, and `changed` must not
        # falsely claim the sidecar was written.
        boundary, body = self._multipart(
            'sidecar-fail.txt', b'payload',
            fields={'what': 'a note that will not save', 'who': 'Someone'})

        real_write_text = Path.write_text

        def _flaky_write_text(self_path, *a, **kw):
            if self_path.name.endswith('.notes.md'):
                raise OSError('simulated disk failure')
            return real_write_text(self_path, *a, **kw)

        with mock.patch.object(Path, 'write_text', _flaky_write_text):
            s, d, _h = self.req('POST', '/api/upload', body=body,
                                headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                         'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])   # the asset itself is safe
        inbox = self.root / 'inbox'
        asset = inbox / 'sidecar-fail.txt'
        sidecar = inbox / 'sidecar-fail.notes.md'
        self.assertTrue(asset.is_file())
        self.assertFalse(sidecar.exists())                 # genuinely never landed
        self.assertEqual(payload['changed'], [str(asset)])  # not falsely reported as written
        msg = payload['messages'][0]
        self.assertEqual(msg['level'], 'warning')
        self.assertIn('note could not be saved', msg['text'])

    def test_upload_snapshot_invalidation_failure_is_a_warning_not_a_false_refusal(self):
        # P2 codex finding (round 6, PR #30): the round-5 refresh-failure fix
        # covered /api/run's invalidate_snapshot call but not /api/upload's -
        # a failure there (e.g. the .built marker locked/read-only) escaped
        # uncaught to do_POST's generic 500 handler, which the workbench
        # renders as "Upload refused" for a file that was already safely
        # written - inviting a duplicate re-upload. It must report success
        # with a warning instead.
        boundary, body = self._multipart('snapshot-fail.txt', b'payload')
        real_invalidate = serve.invalidate_snapshot

        def _flaky_invalidate(state):
            raise OSError('simulated marker unlink failure')

        serve.invalidate_snapshot = _flaky_invalidate
        try:
            s, d, _h = self.req('POST', '/api/upload', body=body,
                                headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                         'X-FHA-CSRF': self.state.csrf_token})
        finally:
            serve.invalidate_snapshot = real_invalidate
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)   # the file itself is safe
        asset = self.root / 'inbox' / 'snapshot-fail.txt'
        self.assertTrue(asset.is_file())
        self.assertEqual(payload['changed'], [str(asset)])
        msg = payload['messages'][-1]
        self.assertEqual(msg['level'], 'warning')
        self.assertIn('could not refresh automatically', msg['text'])

    def test_upload_note_bumps_stem_when_only_the_sidecar_collides(self):
        # The asset name `photo.jpg` has no collision, but an unrelated OLDER
        # stub already holds its sidecar's stem (`photo.notes.md`) - both the
        # asset and its new sidecar must bump together, not just the sidecar,
        # or the new note would end up split from the file it describes.
        inbox = self.root / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / 'photo.notes.md').write_text(
            '---\nnoted: 2020-01-01\n---\n\nan older stub\n', encoding='utf-8')
        boundary, body = self._multipart('photo.jpg', b'bytes', fields={'what': 'a new note'})
        s, d, _h = self.req('POST', '/api/upload', body=body,
                            headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        self.assertTrue((inbox / 'photo -2.jpg').is_file())
        self.assertTrue((inbox / 'photo -2.notes.md').is_file())
        self.assertFalse((inbox / 'photo.jpg').exists())
        # The pre-existing, unrelated stub is untouched.
        self.assertIn('an older stub', (inbox / 'photo.notes.md').read_text(encoding='utf-8'))

    def test_upload_without_a_note_still_bumps_on_a_stranger_sidecar(self):
        # P2 codex finding (round 4, PR #30): the collision check used to
        # only look at an existing same-stem sidecar when THIS upload also
        # carried a note (`has_note`). Uploading a bare `photo.jpg` with no
        # note next to an unrelated pre-existing `photo.notes.md` used to
        # sail straight through - `fha process`/`gather_inbox` pair an asset
        # with ANY same-stem sidecar by stem alone, so that stranger's note
        # would silently get filed onto this new, unrelated source.
        inbox = self.root / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / 'photo.notes.md').write_text(
            '---\nnoted: 2020-01-01\n---\n\nan older, unrelated stub\n', encoding='utf-8')
        boundary, body = self._multipart('photo.jpg', b'bytes')  # no what/who fields
        s, d, _h = self.req('POST', '/api/upload', body=body,
                            headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        self.assertTrue((inbox / 'photo -2.jpg').is_file())
        self.assertFalse((inbox / 'photo.jpg').exists())
        self.assertFalse((inbox / 'photo -2.notes.md').exists())  # no note was given
        # The pre-existing, unrelated stub is untouched and still paired only
        # with the ORIGINAL `photo.jpg` stem, not silently claimed by the new upload.
        self.assertIn('an older, unrelated stub', (inbox / 'photo.notes.md').read_text(encoding='utf-8'))

    def test_upload_bumps_destination_when_a_part_file_already_exists(self):
        # P2 codex finding (round 3, PR #30): the write lands at
        # `<dest>.part` first (write-then-atomic-replace). A pre-existing
        # `letter.pdf.part` - a genuine partial download someone left in the
        # inbox - has no matching `letter.pdf`, so the old collision check
        # (dest.exists() / sidecar.exists() only) missed it entirely and the
        # upload's temp write clobbered that `.part` file before the rename
        # to `letter.pdf` ever ran.
        inbox = self.root / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        partial = inbox / 'letter.pdf.part'
        partial.write_bytes(b'a partial download in progress')
        boundary, body = self._multipart('letter.pdf', b'the real upload')
        s, d, _h = self.req('POST', '/api/upload', body=body,
                            headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        # The pre-existing partial download survives untouched...
        self.assertEqual(partial.read_bytes(), b'a partial download in progress')
        # ...and the new upload landed at a bumped name instead of clobbering it.
        self.assertTrue((inbox / 'letter -2.pdf').is_file())
        self.assertEqual((inbox / 'letter -2.pdf').read_bytes(), b'the real upload')
        self.assertFalse((inbox / 'letter.pdf').exists())

    def test_upload_without_csrf_403(self):
        boundary, body = self._multipart('x.txt', b'x')
        s, _d, _h = self.req('POST', '/api/upload', body=body,
                             headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
        self.assertEqual(s, 403)

    def test_upload_rejects_windows_reserved_device_names(self):
        # CON.part (any extension) is the console device under classic Win32
        # semantics - a plain 400, never a write attempt.
        for bad in ('CON', 'con.txt', 'NUL.jpg', 'com1.pdf'):
            boundary, body = self._multipart(bad, b'x')
            s, _d, _h = self.req('POST', '/api/upload', body=body,
                                 headers={'Content-Type':
                                          f'multipart/form-data; boundary={boundary}',
                                          'X-FHA-CSRF': self.state.csrf_token})
            self.assertEqual(s, 400, bad)
        # Trailing dots are stripped (Win32 does it silently on write); the
        # remaining plain name is accepted.
        boundary, body = self._multipart('evil...', b'x')
        s, _d, _h = self.req('POST', '/api/upload', body=body,
                             headers={'Content-Type':
                                      f'multipart/form-data; boundary={boundary}',
                                      'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertTrue((self.root / 'inbox' / 'evil').is_file())

    def test_upload_note_newlines_cannot_inject_frontmatter_keys(self):
        # 'what' lands in the prose body now, not frontmatter, but 'who' still
        # writes a `people:` frontmatter value - an embedded newline there
        # must still collapse to one line rather than splice a second key in.
        boundary, body = self._multipart(
            'note-inject.txt', b'x',
            fields={'what': 'a scan\nliving: hacked', 'who': 'Grandma\nliving: hacked'})
        s, _d, _h = self.req('POST', '/api/upload', body=body,
                             headers={'Content-Type':
                                      f'multipart/form-data; boundary={boundary}',
                                      'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        sidecar_path = self.root / 'inbox' / 'note-inject.notes.md'
        sidecar = sidecar_path.read_text(encoding='utf-8')
        self.assertNotIn('\nliving:', sidecar)
        # The sidecar still parses cleanly as one frontmatter block + body.
        rec = read_record(sidecar_path)
        self.assertEqual(rec['parse_errors'], [])


class OpenTests(_ServeCase):
    def test_open_confinement(self):
        opened = {}
        orig = serve._os_open
        serve._os_open = lambda p: opened.setdefault('p', p)
        try:
            # In-archive file: allowed, _os_open invoked.
            s, _d, _h = self.req('POST', '/api/open', body=json.dumps({'path': 'fha.yaml'}),
                                 headers={'Content-Type': 'application/json',
                                          'X-FHA-CSRF': self.state.csrf_token})
            self.assertEqual(s, 200)
            self.assertIn('p', opened)
            # Outside the archive: refused, _os_open never called.
            opened.clear()
            s, _d, _h = self.req('POST', '/api/open',
                                 body=json.dumps({'path': '../../etc/passwd'}),
                                 headers={'Content-Type': 'application/json',
                                          'X-FHA-CSRF': self.state.csrf_token})
            self.assertIn(s, (403, 404))
            self.assertNotIn('p', opened)
        finally:
            serve._os_open = orig

    def test_open_resolves_an_externally_configured_inbox_root(self):
        # P2 codex finding (round 2, PR #30): `gather_inbox` hands the open/
        # process APIs a relative `inbox/<name>` path assuming it always
        # means `archive_root/inbox/<name>` - but fha.yaml's `roots:` may
        # point `inbox` OUTSIDE the archive (same config surface as
        # photos/documents), in which case that assumption is simply wrong
        # and every Inbox button 404'd on a file that genuinely exists.
        ext_tmp = tempfile.TemporaryDirectory()
        try:
            ext_inbox = Path(ext_tmp.name)
            (ext_inbox / 'letter.txt').write_text('hi', encoding='utf-8')
            self.state.fha_config = dict(self.state.fha_config)
            self.state.fha_config['roots'] = dict(self.state.fha_config.get('roots') or {})
            self.state.fha_config['roots']['inbox'] = str(ext_inbox)

            opened = {}
            orig = serve._os_open
            serve._os_open = lambda p: opened.setdefault('p', p)
            try:
                s, _d, _h = self.req(
                    'POST', '/api/open', body=json.dumps({'path': 'inbox/letter.txt'}),
                    headers={'Content-Type': 'application/json',
                             'X-FHA-CSRF': self.state.csrf_token})
                self.assertEqual(s, 200)
                self.assertEqual(Path(opened.get('p')).resolve(),
                                 (ext_inbox / 'letter.txt').resolve())
            finally:
                serve._os_open = orig
        finally:
            ext_tmp.cleanup()


class DisposabilityTests(_ServeCase):
    needs_snapshot = True

    def test_delete_serve_snapshot_leaves_site_unchanged(self):
        site = serve._load_site_module()
        out_a = Path(self._tmp.name) / 'site_a'
        r = site.run_site(self.root, out_a, linked=False)
        self.assertTrue(r.ok)
        files_a = sorted(p.relative_to(out_a).as_posix()
                         for p in out_a.rglob('*') if p.is_file())
        # A serve session (snapshot already built in setUp); now delete it.
        shutil.rmtree(self.root / '.cache' / 'serve')
        out_b = Path(self._tmp.name) / 'site_b'
        r = site.run_site(self.root, out_b, linked=False)
        self.assertTrue(r.ok)
        files_b = sorted(p.relative_to(out_b).as_posix()
                         for p in out_b.rglob('*') if p.is_file())
        self.assertEqual(files_a, files_b,
                         'deleting .cache/serve must not change the standalone site')


class PreflightTests(_ServeCase):
    def test_an_index_made_before_an_update_of_the_tools_is_rebuilt_at_the_start(self):
        db = self.root / '.cache' / 'index.sqlite'
        key = "SELECT value FROM meta WHERE key='tools_fingerprint'"
        with contextlib.closing(sqlite3.connect(str(db))) as conn, conn:
            conn.execute("UPDATE meta SET value='older' WHERE key='tools_fingerprint'")
        result = serve.run_serve_preflight(self.root, port=0)
        self.assertEqual((result.ok, result.data['index_built']), (True, True), result.messages)
        with contextlib.closing(sqlite3.connect(str(db))) as conn:
            self.assertNotEqual(conn.execute(key).fetchone()[0], 'older')
        self.assertFalse(serve.run_serve_preflight(self.root, port=0).data['index_built'])

    def test_preflight_ok(self):
        r = serve.run_serve_preflight(self.root, port=0)
        self.assertTrue(r.ok)
        self.assertEqual(r.data['status'], 'ok')

    def test_preflight_refuses_working_copy_mode(self):
        # P2 codex finding (round 2, PR #30): fha serve must refuse a
        # working-copy archive up front, naming the fix - not silently
        # start, build an empty snapshot, and 404 every workbench page.
        (self.root / 'WORKING_COPY').write_text('', encoding='utf-8')
        try:
            r = serve.run_serve_preflight(self.root, port=0)
            self.assertFalse(r.ok)
            self.assertEqual(r.data['status'], 'working-copy')
            self.assertTrue(any('working-copy' in m.text for m in r.messages))
        finally:
            (self.root / 'WORKING_COPY').unlink()


class EnsureSnapshotWorkingCopyTests(_ServeCase):
    """P2 codex finding (round 2, PR #30): even with the preflight refusal
    above, the archive can transition into working-copy mode DURING a
    long-running serve session. `ensure_snapshot` must not stamp `.built`
    over a snapshot `run_site` reports as working-copy (ok=True, zero
    pages) - defense in depth alongside the preflight check."""
    needs_snapshot = True

    def test_working_copy_result_does_not_stamp_built_marker(self):
        self.state.marker.unlink(missing_ok=True)
        real_run_site = self.state.site_mod.run_site
        self.state.site_mod.run_site = lambda *a, **kw: serve.Result(
            ok=True, exit_code=serve.EXIT_CLEAN,
            data={'status': 'working-copy', 'out_dir': str(self.state.snapshot_dir), 'pages': []},
        )
        try:
            serve.ensure_snapshot(self.state)
            self.assertFalse(self.state.marker.exists())
            self.assertTrue(serve.snapshot_is_stale(self.state))
        finally:
            self.state.site_mod.run_site = real_run_site

    def test_ensure_snapshot_returns_the_result_when_a_rebuild_was_attempted(self):
        # P2 codex finding (round 6, PR #30): callers need to tell "already
        # fresh, nothing done" (None) apart from "a rebuild ran" (the
        # run_site Result) so they can refuse a request rather than
        # silently serve a stale/failed snapshot - see GetRefusesStale...
        # below for the HTTP-level half of this fix.
        self.assertIsNone(serve.ensure_snapshot(self.state))   # already fresh from setUp
        self.state.marker.unlink(missing_ok=True)
        result = serve.ensure_snapshot(self.state)
        self.assertIsNotNone(result)
        self.assertTrue(result.ok)


class GetRefusesStaleSnapshotOnRebuildFailureTests(_ServeCase):
    """P2 codex finding (round 6, PR #30): `ensure_snapshot` avoided stamping
    `.built` over a failed/working-copy rebuild (round 2's fix), but every
    `do_GET` route called it and then read `.cache/serve/site/` regardless -
    silently serving whatever snapshot files an earlier, now-stale build
    left behind, with no sign anything was wrong."""
    needs_snapshot = True

    def tearDown(self):
        # site_mod is the one process-wide cached module (sys.modules
        # caching in _load_site_module), not a fresh copy per ServeState -
        # a run_site patch left in place would leak into the NEXT test's
        # setUp, which builds its own "prior good snapshot" before the test
        # body ever runs.
        if hasattr(self, '_real_run_site'):
            self.state.site_mod.run_site = self._real_run_site
        super().tearDown()

    def _force_rebuild_to_fail(self):
        self.state.marker.unlink(missing_ok=True)   # snapshot_is_stale() -> True
        self._real_run_site = self.state.site_mod.run_site
        self.state.site_mod.run_site = lambda *a, **kw: serve.Result(
            ok=False, exit_code=serve.EXIT_FAILURE,
        ).add('error', 'simulated: fha.yaml is broken')

    def test_static_page_refuses_rather_than_serving_a_stale_snapshot(self):
        # A real snapshot already exists from setUp (a prior good build).
        self.assertTrue(self.state.marker.exists())
        self._force_rebuild_to_fail()
        s, d, _h = self.req('GET', '/')
        self.assertEqual(s, 503)
        self.assertIn('simulated: fha.yaml is broken', d.decode('utf-8'))

    def test_review_page_refuses_rather_than_serving_stale(self):
        self._force_rebuild_to_fail()
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 503)
        self.assertIn('simulated: fha.yaml is broken', d.decode('utf-8'))

    def test_inbox_page_refuses_rather_than_serving_stale(self):
        self._force_rebuild_to_fail()
        s, d, _h = self.req('GET', '/inbox')
        self.assertEqual(s, 503)
        self.assertIn('simulated: fha.yaml is broken', d.decode('utf-8'))

    def test_preflight_port_busy(self):
        # The class already holds self.port; a second bind must be refused.
        r = serve.run_serve_preflight(self.root, port=self.port)
        self.assertFalse(r.ok)
        self.assertEqual(r.data['status'], 'port-busy')
        self.assertTrue(any('busy' in m.text for m in r.messages))


class ConfineAssetPathExternalRootTests(_ServeCase):
    """P2 codex finding (round 2, PR #30): `_confine_asset_path` (the gate
    `process.file` - the Inbox "File as a source…" button - runs every path
    through) has the same externally-configured-root gap as `run_api_open`,
    since both used to join a relative path straight onto `archive_root`."""

    def test_confine_asset_path_resolves_an_external_inbox_root(self):
        ext_tmp = tempfile.TemporaryDirectory()
        try:
            ext_inbox = Path(ext_tmp.name)
            (ext_inbox / 'letter.txt').write_text('hi', encoding='utf-8')
            self.state.fha_config = dict(self.state.fha_config)
            self.state.fha_config['roots'] = dict(self.state.fha_config.get('roots') or {})
            self.state.fha_config['roots']['inbox'] = str(ext_inbox)

            resolved, err = serve._confine_asset_path(self.state, 'inbox/letter.txt')
            self.assertIsNone(err)
            self.assertEqual(resolved.resolve(), (ext_inbox / 'letter.txt').resolve())
        finally:
            ext_tmp.cleanup()


class ProcessVerbExternalRootTests(_ServeCase):
    """P2 codex finding (round 4, PR #30): `_verb_process` ran `raw` through
    `_confine_asset_path` (which understands an externally-configured
    `roots.inbox`, per `ConfineAssetPathExternalRootTests` above) but then
    discarded the resolved path and handed the ENGINE the raw alias string -
    `process.py`'s own `_resolve_input_file` only retries a relative path
    under `archive_root`, so an external inbox root still 404'd inside the
    engine even though the confinement gate itself passed."""

    def test_verb_process_passes_the_confined_path_not_the_raw_alias(self):
        ext_tmp = tempfile.TemporaryDirectory()
        try:
            ext_inbox = Path(ext_tmp.name)
            (ext_inbox / 'scan.jpg').write_bytes(b'not-a-real-jpeg')
            self.state.fha_config = dict(self.state.fha_config)
            self.state.fha_config['roots'] = dict(self.state.fha_config.get('roots') or {})
            self.state.fha_config['roots']['inbox'] = str(ext_inbox)

            seen = {}
            real_run_process = serve.process_mod.run_process

            def spy(ns):
                seen['file'] = ns.file
                return serve.Result(ok=True, exit_code=serve.EXIT_CLEAN)

            serve.process_mod.run_process = spy
            try:
                serve._verb_process(self.state, {'file': 'inbox/scan.jpg'}, True)
            finally:
                serve.process_mod.run_process = real_run_process

            self.assertIn('file', seen)
            self.assertEqual(Path(seen['file']).resolve(), (ext_inbox / 'scan.jpg').resolve())
        finally:
            ext_tmp.cleanup()


class ProcessVerbDestAdviceTests(_ServeCase):
    """PR #287 review L5: the workbench's process.file verb has no way to send
    `--dest`, so it asks the engine not to advise it (`offer_dest=False`)."""

    def test_verb_process_asks_for_no_dest_advice(self):
        (self.root / 'inbox').mkdir(exist_ok=True)
        (self.root / 'inbox' / 'scan.jpg').write_bytes(b'not-a-real-jpeg')
        seen = {}
        real_run_process = serve.process_mod.run_process

        def spy(ns):
            seen['offer_dest'] = getattr(ns, 'offer_dest', True)
            return serve.Result(ok=True, exit_code=serve.EXIT_CLEAN)

        serve.process_mod.run_process = spy
        try:
            serve._verb_process(self.state, {'file': 'inbox/scan.jpg'}, True)
        finally:
            serve.process_mod.run_process = real_run_process
        self.assertIs(seen.get('offer_dest'), False)


class ProcessVerbIntakeDefaultTests(_ServeCase):
    """PR #287 third review: the workbench's filing modals default to "no
    type", so an `intake_defaults:` rule applies and its line is shown."""

    def setUp(self) -> None:
        super().setUp()
        self._orig_stdout, self._orig_stderr = sys.stdout, sys.stderr
        sys.stdout = serve._ThreadTee(self._orig_stdout)
        sys.stderr = serve._ThreadTee(self._orig_stderr)

    def tearDown(self) -> None:
        sys.stdout, sys.stderr = self._orig_stdout, self._orig_stderr
        super().tearDown()

    def _default_source_type(self, template_id: str) -> str:
        import re
        html = (Path(serve.__file__).parent / 'templates' / 'workbench'
                / '_modals.html').read_text(encoding='utf-8')
        block = html.split(f'id="{template_id}"', 1)[1].split('</template>', 1)[0]
        select = block.split('<select name="source_type">', 1)[1].split('</select>', 1)[0]
        m = re.search(r'<option([^>]*)\bselected\b[^>]*>', select)
        self.assertIsNotNone(m, 'no preselected source_type option')
        value = re.search(r'value="([^"]*)"', m.group(0))
        return value.group(1) if value else re.search(r'>([^<]*)', select[m.start():]).group(1)

    def test_inbox_folder_refusal_carries_the_per_file_command(self):
        folder = self.root / 'inbox' / 'Trip'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'IMG_0001.jpg').write_bytes(b'\xff\xd8\xff')
        result = serve._verb_process(self.state, {'file': 'inbox/Trip'}, dry_run=True)
        self.assertFalse(result.ok)
        steps = [m.next_step for m in result.messages if getattr(m, 'next_step', None)]
        self.assertTrue(any(step.startswith('fha process') and 'IMG_0001.jpg' in step
                            for step in steps), [m.text for m in result.messages])

    def test_modals_default_to_no_type(self):
        self.assertEqual(self._default_source_type('tpl-process'), '')
        self.assertEqual(self._default_source_type('tpl-process-bundle'), '')

    def test_the_default_lets_an_intake_rule_apply(self):
        cfg = self.root / 'fha.yaml'
        cfg.write_text(cfg.read_text(encoding='utf-8')
                       + '\nintake_defaults:\n  - match: "Postcards/**"\n    source_type: letter\n',
                       encoding='utf-8')
        inbox = self.root / 'inbox' / 'Postcards'
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / 'card.txt').write_text('a postcard', encoding='utf-8')
        kw = {'file': 'inbox/Postcards/card.txt'}
        default = self._default_source_type('tpl-process')
        if default.strip():  # workbench.js omits a blank field
            kw['source_type'] = default
        result = serve._verb_process(self.state, kw, dry_run=True)
        texts = ' '.join(m.text for m in result.messages)
        self.assertIn('intake_defaults', texts)


class CapturePathVerbTests(_ServeCase):
    """Fix 2: `capture.path` registers a file OUTSIDE the archive on purpose -
    no `_confine_asset_path` gate - but a RELATIVE path must resolve against
    the archive root, not this test process's own working directory."""

    def test_out_of_archive_path_is_not_confined(self):
        outside = Path(self._tmp.name) / 'elsewhere' / 'grandma.jpg'
        outside.parent.mkdir(parents=True, exist_ok=True)
        outside.write_bytes(b'not-a-real-jpeg')
        s, d, _h = self.post_run('capture.path', {'path': str(outside)}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        texts = ' '.join(m['text'] for m in payload['messages'])
        self.assertNotIn('outside the archive', texts)

    def test_relative_path_resolves_against_archive_root_not_cwd(self):
        target = self.root / 'some-scan.jpg'
        target.write_bytes(b'bytes')
        # The fixture's inbox/ already holds an unrelated stub - name the new
        # one by the slug `run_capture_path` mints from the target's own
        # stem, rather than assume it is the only *.notes.md in the folder.
        stub_path = self.root / 'inbox' / 'some-scan.notes.md'
        self.assertFalse(stub_path.exists())
        s, d, _h = self.post_run('capture.path', {'path': 'some-scan.jpg'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertTrue(stub_path.is_file())
        rec = read_record(stub_path)
        self.assertEqual(rec['meta']['asset_path_absolute'],
                         str(target.resolve()).replace('\\', '/'))
        # P2 codex finding (round 6, PR #30): `asset_path` must stay exactly
        # what the human typed - the archive-root resolution above is for
        # the existence check / `asset_path_absolute` only. It used to
        # overwrite `asset_path` with that same machine-specific absolute
        # path, contrary to TOOLING §13b ("asset_path is the path exactly as
        # the human typed it") and to what `fha capture --path` itself
        # stores for the identical relative-path case.
        self.assertEqual(rec['meta']['asset_path'], 'some-scan.jpg')


class ThreadTeeTests(unittest.TestCase):
    """Fix 4: a plain `contextlib.redirect_stdout` is process-global and races
    when two request threads both drive engines that print. `_ThreadTee`
    routes each write by the CALLING thread instead, so a concurrent thread
    with no buffer of its own installed always reaches the real stream."""

    def test_write_from_another_thread_reaches_real_stream_not_the_buffer(self):
        real = io.StringIO()
        tee = serve._ThreadTee(real)
        # A "slow verb" on the main thread holds its own capture buffer...
        held_buffer = io.StringIO()
        tee.set_buffer(held_buffer)
        try:
            done = threading.Event()

            def other_thread_write():
                # ...while a concurrent GET on ANOTHER thread writes with no
                # buffer of its own - it must land in the real stream, never
                # in the buffer the main thread is holding.
                tee.write('from another thread\n')
                done.set()

            t = threading.Thread(target=other_thread_write)
            t.start()
            t.join(timeout=5)
        finally:
            tee.set_buffer(None)
        self.assertTrue(done.is_set(), 'the other thread never finished writing')
        self.assertIn('from another thread', real.getvalue())
        self.assertNotIn('from another thread', held_buffer.getvalue())

    def test_write_goes_to_own_buffer_when_installed(self):
        real = io.StringIO()
        tee = serve._ThreadTee(real)
        buf = io.StringIO()
        tee.set_buffer(buf)
        tee.write('captured line\n')
        tee.set_buffer(None)
        self.assertEqual(buf.getvalue(), 'captured line\n')
        self.assertEqual(real.getvalue(), '')


class ProcessVerbCaptureTests(_ServeCase):
    """Fix 5: `_verb_process` classifies each captured line by its own
    ERROR:/WARNING: prefix (process.py's plain-print convention, no
    structured level to read) - anything else is 'info'. Needs a `_ThreadTee`
    installed on sys.stdout/stderr (as `_cmd_serve` does at startup) for
    `_verb_process` to have anything to capture at all."""

    def setUp(self) -> None:
        super().setUp()
        self._orig_stdout, self._orig_stderr = sys.stdout, sys.stderr
        sys.stdout = serve._ThreadTee(self._orig_stdout)
        sys.stderr = serve._ThreadTee(self._orig_stderr)

    def tearDown(self) -> None:
        sys.stdout, sys.stderr = self._orig_stdout, self._orig_stderr
        super().tearDown()

    def test_captured_lines_classified_by_prefix(self):
        def fake_run_process(ns):
            print('ERROR: boom')
            print('WARNING: careful')
            print('a plain info line')
            return serve.Result(ok=True, exit_code=serve.EXIT_CLEAN)

        orig = serve.process_mod.run_process
        serve.process_mod.run_process = fake_run_process
        try:
            result = serve._verb_process(self.state, {'file': 'fha.yaml'}, dry_run=True)
        finally:
            serve.process_mod.run_process = orig
        levels = {m.text: m.level for m in result.messages}
        self.assertEqual(levels.get('ERROR: boom'), 'error')
        self.assertEqual(levels.get('WARNING: careful'), 'warning')
        self.assertEqual(levels.get('a plain info line'), 'info')


class ReindexAfterTests(_ServeCase):
    """Every save brings the index up to date with one targeted update of
    what it wrote (`serve._index_catch_up`), never a full rebuild (#699): a
    place, home-page, person or process save used to start one, minutes on
    a large archive, with the workbench waiting on it."""

    def counting(self):
        calls = {'update': [], 'full': 0}
        orig_update, orig_build = index_mod.update_index, index_mod.build_index

        def counting_update(*a, **kw):
            calls['update'].append(kw)
            return orig_update(*a, **kw)

        def counting_build(*a, **kw):
            calls['full'] += 1
            return orig_build(*a, **kw)

        serve.index_mod.update_index = counting_update
        serve.index_mod.build_index = counting_build

        def restore():
            serve.index_mod.update_index = orig_update
            serve.index_mod.build_index = orig_build
        self.addCleanup(restore)
        return calls

    def assert_targeted(self, calls) -> None:
        self.assertEqual(len(calls['update']), 1, calls)
        self.assertEqual(calls['full'], 0)
        self.assertTrue(index_is_fresh(self.root))
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_claim_review_is_read_without_a_full_rebuild(self):
        row = self.a_suggested_claim()
        self.assertIsNotNone(row)
        calls = self.counting()
        s, d, _h = self.post_run('claim.review', {'claim_id': row[0], 'status': 'accepted'}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        self.assert_targeted(calls)

    def test_a_save_that_names_no_source_is_still_read(self):
        # A Result with no source_id and nothing in `changed` (an engine that
        # does not list what it wrote): the update finds the edited record
        # through the path manifest. The record is named, not the first file
        # a folder walk returns: on Linux that was Thomas's generated view
        # timeline, which the manifest does not watch by design (#37; `fha
        # views` keeps its own rows), so an unlisted edit to it is not a
        # record edit (the next test covers a listed one).
        orig_run_claim = serve.claim.run_claim
        person = self.root / THOMAS_PROFILE

        def fake_run_claim(*a, **kw):
            person.write_bytes(person.read_bytes() + b'\n')
            return serve.Result(ok=True, exit_code=serve.EXIT_CLEAN, data={'status': 'ok'})

        serve.claim.run_claim = fake_run_claim
        self.addCleanup(setattr, serve.claim, 'run_claim', orig_run_claim)
        calls = self.counting()
        s, d, _h = self.post_run(
            'claim.review', {'claim_id': 'C-0000000000', 'status': 'accepted'}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        self.assert_targeted(calls)

    def test_a_generated_companion_a_save_lists_is_read(self):
        # A save that rewrites a generated view (outside the path manifest)
        # and lists it in `changed`: the update reads it from that list.
        orig_run_claim = serve.claim.run_claim
        timeline = self.root / THOMAS_PROFILE.replace(
            'hartley__thomas_edward_p-', 'hartley__thomas_edward_view_timeline_p-')
        self.assertTrue(timeline.is_file())

        def fake_run_claim(*a, **kw):
            timeline.write_bytes(timeline.read_bytes() + b'\n- 1890 - a new line\n')
            result = serve.Result(ok=True, exit_code=serve.EXIT_CLEAN, data={'status': 'ok'})
            result.changed = [str(timeline)]
            return result

        serve.claim.run_claim = fake_run_claim
        self.addCleanup(setattr, serve.claim, 'run_claim', orig_run_claim)
        calls = self.counting()
        s, d, _h = self.post_run(
            'claim.review', {'claim_id': 'C-0000000000', 'status': 'accepted'}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        self.assert_targeted(calls)

    def test_place_and_person_saves_are_read_without_a_full_rebuild(self):
        saves = (
            ('place.note', {'place_id': 'l-7c1a9f4e22', 'text': 'The depot burned in 1901.'}),
            ('place.set', {'place_id': 'l-7c1a9f4e22', 'aka': 'Fair View'}),
            ('person.note', {'person_id': 'p-de957bcda1', 'section': 'research',
                             'text': 'Check the 1885 state census.'}),
            ('home.edit', {'text': 'Our family, from Fairview.'}),
        )
        for verb, args in saves:
            with self.subTest(verb):
                calls = self.counting()
                s, d, _h = self.post_run(verb, args, False)
                self.assertEqual(s, 200, d)
                self.assertTrue(json.loads(d)['ok'], d)
                self.assert_targeted(calls)

    def test_an_index_from_other_tools_is_still_rebuilt_whole(self):
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        with conn:
            conn.execute("UPDATE meta SET value='older' WHERE key='tools_fingerprint'")
        conn.close()
        calls = self.counting()
        s, d, _h = self.post_run('person.note', {'person_id': 'p-de957bcda1',
                                                 'section': 'research', 'text': 'x'}, False)
        self.assertEqual(s, 200, d)
        self.assertEqual(calls['full'], 1)


class DesignStalenessTests(_ServeCase):
    needs_snapshot = True

    def test_editing_design_custom_css_marks_snapshot_stale(self):
        self.assertFalse(serve.snapshot_is_stale(self.state))
        design = self.root / 'design'
        design.mkdir(parents=True, exist_ok=True)
        css = design / 'custom.css'
        css.write_text('body { color: red; }', encoding='utf-8')
        # Force the new file's mtime strictly past the snapshot's build time -
        # some filesystems have coarse mtime resolution, and this test must
        # not flake on how fast the two statements above ran.
        future = time.time() + 5
        os.utime(css, (future, future))
        # The assertFalse above primed the staleness memo (cleanup task 1) -
        # reset it so this check does a real walk instead of reusing that
        # now-stale-in-fact-but-still-within-TTL cached answer. A real editor
        # save and the next page load are rarely under a second apart; the
        # test collapses that gap deliberately rather than sleeping.
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))


class HomeEditNewlineTests(_ServeCase):
    """Fix 8: `home.edit` preserves notes/home.md's existing newline style."""

    def test_crlf_authored_home_md_keeps_crlf_after_edit(self):
        home = self.root / 'notes' / 'home.md'
        home.parent.mkdir(parents=True, exist_ok=True)
        home.write_bytes(b'Old intro line.\r\nSecond line.\r\n')
        s, d, _h = self.post_run('home.edit', {'text': 'A brand new intro paragraph.'}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        raw = home.read_bytes()
        self.assertIn(b'\r\n', raw)
        # Every LF must be part of a CRLF pair - no bare LF snuck in.
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))

    def test_new_home_md_gets_plain_lf(self):
        home = self.root / 'notes' / 'home.md'
        if home.exists():
            home.unlink()
        s, d, _h = self.post_run('home.edit', {'text': 'First ever intro.'}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        raw = home.read_bytes()
        self.assertNotIn(b'\r\n', raw)
        self.assertIn(b'\n', raw)


class InboxPairingTests(_ServeCase):
    """Fix 9: `gather_inbox` pairs a sidecar with the ONE other file whose
    stem matches exactly (process.py's own rule) - never a prefix match, and
    never a guess when more than one file shares that stem."""

    def _reset_inbox(self):
        inbox = self.root / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        for p in list(inbox.iterdir()):
            if p.is_file():
                p.unlink()
            else:
                shutil.rmtree(p)
        return inbox

    def test_stem_exact_match_pairs_deterministically(self):
        inbox = self._reset_inbox()
        # `photo.raw.jpg` starts with the same "photo." prefix as the sidecar
        # but has a DIFFERENT stem (`photo.raw`) - only `photo.jpg` (stem
        # `photo`) may pair with `photo.notes.md`.
        (inbox / 'photo.jpg').write_bytes(b'a')
        (inbox / 'photo.raw.jpg').write_bytes(b'b')
        (inbox / 'photo.notes.md').write_text(
            '---\nnoted: 2020-01-01\n---\n\nan old note\n', encoding='utf-8')
        result = serve.gather_inbox(self.state)
        by_name = {item['name']: item for item in result['items']}
        self.assertEqual(len(result['items']), 2)
        self.assertEqual(by_name['photo.jpg']['kind'], 'asset+note')
        self.assertEqual(by_name['photo.jpg']['sidecar'], 'inbox/photo.notes.md')
        self.assertEqual(by_name['photo.raw.jpg']['kind'], 'asset')
        self.assertNotIn('photo.notes.md', by_name)  # folded into the pair above

    def test_ambiguous_stem_lists_sidecar_alone(self):
        inbox = self._reset_inbox()
        (inbox / 'letter.txt').write_bytes(b'a')
        (inbox / 'letter.pdf').write_bytes(b'b')
        (inbox / 'letter.notes.md').write_text(
            '---\nnoted: 2020-01-01\n---\n\nan old note\n', encoding='utf-8')
        result = serve.gather_inbox(self.state)
        by_name = {item['name']: item for item in result['items']}
        self.assertEqual(len(result['items']), 3)
        self.assertEqual(by_name['letter.notes.md']['kind'], 'note')
        self.assertEqual(by_name['letter.txt']['kind'], 'asset')
        self.assertEqual(by_name['letter.pdf']['kind'], 'asset')

    def test_bundle_file_links_include_the_bundle_directory(self):
        # P2 codex finding (round 2, PR #30): a bundle item's `files` are
        # bare basenames living inside the bundle SUBFOLDER, but the
        # inbox.html template built every file link as `inbox/<basename>` -
        # dropping the subfolder, so /api/open 404'd on a file the page had
        # just listed as present.
        inbox = self._reset_inbox()
        bundle = inbox / 'census-bundle'
        bundle.mkdir()
        (bundle / 'notes.md').write_text('---\nnoted: 2020-01-01\n---\n\nbody\n', encoding='utf-8')
        (bundle / 'scan.jpg').write_bytes(b'x')
        s, d, _h = self.req('GET', '/inbox')
        self.assertEqual(s, 200)
        page = d.decode('utf-8')
        self.assertIn('data-wb-open-file="inbox/census-bundle/scan.jpg"', page)
        self.assertIn('data-wb-open-file="inbox/census-bundle/notes.md"', page)
        self.assertNotIn('data-wb-open-file="inbox/scan.jpg"', page)

    def test_processed_park_folder_excluded_from_inbox_page(self):
        # #109: `fha process` now parks already-filed originals in
        # inbox/processed/ (process.py's `_relocate_from_inbox`) instead of
        # deleting them. That folder is an audit trail, not new material -
        # left in, it would show up here as a bogus "bundle" item (and
        # inflate the /inbox badge count) inviting a re-process of something
        # already done.
        inbox = self._reset_inbox()
        (inbox / 'fresh.txt').write_bytes(b'a')
        parked_dir = inbox / process._INBOX_PROCESSED_DIRNAME / 'sub'
        parked_dir.mkdir(parents=True)
        (parked_dir / 'already-filed.txt').write_bytes(b'b')

        result = serve.gather_inbox(self.state)
        names = {item['name'] for item in result['items']}
        self.assertEqual(names, {'fresh.txt'})
        self.assertNotIn(process._INBOX_PROCESSED_DIRNAME, names)
        self.assertNotIn(process._INBOX_PROCESSED_DIRNAME + '/', names)


class PortZeroTests(unittest.TestCase):
    """Fix 10: an explicit `--port 0` must reach preflight/bind, not be
    silently replaced by DEFAULT_PORT (`0 or DEFAULT_PORT` is the bug - 0 is
    falsy). Cheap unit test of the extracted `_resolved_port` helper."""

    def test_explicit_port_zero_is_not_replaced(self):
        args = argparse.Namespace(port=0)
        self.assertEqual(serve._resolved_port(args), 0)

    def test_absent_port_falls_back_to_default(self):
        args = argparse.Namespace()
        self.assertEqual(serve._resolved_port(args), serve.DEFAULT_PORT)

    def test_explicit_nonzero_port_passes_through(self):
        args = argparse.Namespace(port=9001)
        self.assertEqual(serve._resolved_port(args), 9001)


class CmdServeEphemeralPortTests(unittest.TestCase):
    """P2 codex finding (PR #30): `_cmd_serve` must serve on - and print/embed
    - the OS-assigned port when `--port 0` is given, not the literal 0 it was
    asked for. `_resolved_port` already passed 0 through untouched
    (PortZeroTests above); the remaining bug was that `_cmd_serve` built the
    banner URL and the ServeState (whose `port` the snapshot embeds) from
    that requested port BEFORE binding, instead of `httpd.server_address[1]`
    after. The functional server tests elsewhere in this file sidestep
    `_cmd_serve` entirely - they build ServeState/httpd by hand and fix up
    `state.port` themselves (see `_ServeCase.setUp`) - which is exactly why
    this shipped uncaught; this test drives the real CLI entrypoint."""

    @classmethod
    def setUpClass(cls) -> None:
        if not EXAMPLE.is_dir():
            raise unittest.SkipTest('example-archive not present')

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'arc'
        shutil.copytree(EXAMPLE, self.root)
        config = load_fha_yaml(self.root, strict=True)
        index_mod.build_index(self.root, config)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_port_0_serves_and_prints_the_bound_port(self) -> None:
        args = argparse.Namespace(root=str(self.root), port=0, no_browser=True)

        class _ImmediateStop(ThreadingHTTPServer):
            """Binds for real (so `server_address[1]` is a genuine OS-assigned
            port) but returns from `serve_forever` at once, so the test
            doesn't block on a server no request will ever reach."""
            def serve_forever(self, poll_interval=0.5):
                raise KeyboardInterrupt

        real_ths = serve.ThreadingHTTPServer
        serve.ThreadingHTTPServer = _ImmediateStop
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                exit_code = serve._cmd_serve(args)
        finally:
            serve.ThreadingHTTPServer = real_ths

        self.assertEqual(exit_code, serve.EXIT_CLEAN)
        banner = out.getvalue()
        self.assertNotIn('127.0.0.1:0/', banner)
        self.assertRegex(banner, r'serving at  http://127\.0\.0\.1:[1-9]\d*/')


class EchoTests(unittest.TestCase):
    """Fix 11: the `--confidence`/`--title` CLI-echo parity additions.
    `_echo_*` are pure string-building functions of the coerced kwargs - no
    server fixture needed."""

    def test_echo_claim_new_includes_confidence_when_given(self):
        echo = serve._echo_claim_new({
            'source_id': 'S-fa1234567b', 'claim_type': 'birth', 'value': '1870',
            'confidence': 'direct',
        })
        self.assertIn('--confidence direct', echo)

    def test_echo_claim_new_omits_confidence_when_absent(self):
        echo = serve._echo_claim_new({
            'source_id': 'S-fa1234567b', 'claim_type': 'birth', 'value': '1870',
        })
        self.assertNotIn('--confidence', echo)

    def test_claim_new_schema_accepts_and_coerces_negated(self):
        # P2 finding (PR #32): before this fix `negated` was not in the
        # claim.new schema, so _coerce rejected it as an unexpected field and
        # the workbench could never send it. Lock in that the verb now accepts
        # it AND coerces it to a real bool (both a JSON bool and a string-form
        # 'true' from a JSON-less client), so it reaches run_claim_new intact.
        schema = serve.VERBS['claim.new']['schema']
        self.assertEqual(schema.get('negated'), 'bool')
        clean, err = serve._coerce(schema, {
            'source_id': 'S-fa1234567b', 'claim_type': 'marriage',
            'value': 'no marriage found', 'negated': True})
        self.assertIsNone(err)
        self.assertIs(clean['negated'], True)
        clean2, err2 = serve._coerce(schema, {'source_id': 'S-fa1234567b', 'negated': 'true'})
        self.assertIsNone(err2)
        self.assertIs(clean2['negated'], True)

    def test_echo_claim_new_includes_negated_when_set(self):
        echo = serve._echo_claim_new({
            'source_id': 'S-fa1234567b', 'claim_type': 'marriage',
            'value': 'no marriage found', 'negated': True,
        })
        self.assertIn('--negated', echo)

    def test_echo_claim_new_omits_negated_when_absent(self):
        echo = serve._echo_claim_new({
            'source_id': 'S-fa1234567b', 'claim_type': 'birth', 'value': '1870',
        })
        self.assertNotIn('--negated', echo)

    def test_echo_capture_path_includes_title_when_given(self):
        echo = serve._echo_capture_path(
            {'path': '/library/grandma.jpg', 'title': "Grandma's Wedding"})
        self.assertIn('--title', echo)
        self.assertIn("Grandma's Wedding", echo)

    def test_echo_capture_path_omits_title_when_absent(self):
        echo = serve._echo_capture_path({'path': '/library/grandma.jpg'})
        self.assertNotIn('--title', echo)

    def test_q_escapes_command_substitution_so_it_cannot_run(self):
        # P2 codex finding (round 4, PR #30): a value holding `$(...)` was
        # still expanded by a POSIX shell inside the OLD double-quote form -
        # only `"`/space/tab triggered quoting at all, and the `$` itself was
        # never escaped even when quoted. Copy-pasting the echoed command
        # must never execute anything hidden inside the value.
        echo = serve._echo_person_new({'name': 'bad $(touch pwned)'})
        self.assertIn('\\$(touch pwned)', echo)
        self.assertNotIn('"bad $(touch pwned)"', echo)

    def test_q_escapes_backtick_command_substitution(self):
        echo = serve._echo_person_new({'name': 'bad `touch pwned`'})
        self.assertIn('\\`touch pwned\\`', echo)

    def test_q_quotes_a_value_with_no_spaces_but_a_shell_operator(self):
        # An unquoted value with no space (e.g. `R&D`) used to be echoed bare
        # - `&` backgrounds a command in an unquoted POSIX shell argument.
        echo = serve._echo_person_new({'name': 'R&D'})
        self.assertIn('"R&D"', echo)

    def test_echo_claim_review_quotes_a_plain_words_date(self):
        # P2 codex finding (round 7, PR #30): `--date` was appended bare - a
        # plain-words date like "June 1923" (which `fha claim`/`claim.new`
        # itself accepts and normalizes) split into multiple unquoted shell
        # tokens in the copyable echo, so pasting it ran a different command
        # than the previewed action.
        echo = serve._echo_claim_review({'claim_id': 'C-fa1234567b', 'date': 'June 1923'})
        self.assertIn('"June 1923"', echo)

    def test_echo_claim_review_batch_ids_are_space_separated_and_reparse(self):
        # P2 codex finding (round 8): the batch echo joined ids with commas, but
        # the CLI positional is space-separated `nargs='+'`, so `fha claim C-a,C-b`
        # is ONE malformed id the CLI refuses - the copyable command could not
        # reproduce the workbench batch action. The echo must space-separate, and
        # re-parse to both ids through the real CLI parser.
        import argparse
        import shlex
        import claim
        ids = ['C-1a2b3c4d5e', 'C-2b3c4d5e6f']
        echo = serve._echo_claim_review({'claim_ids': ids, 'status': 'accepted'})
        # No comma-joined id blob in the command word (before the first flag).
        self.assertNotIn(',', echo.split('--', 1)[0])
        self.assertIn('--status accepted', echo)
        # The emitted command re-parses to BOTH ids through the real CLI positional.
        parser = argparse.ArgumentParser()
        claim._add_arguments(parser)
        tokens = shlex.split(echo)[2:]     # drop the leading 'fha' 'claim'
        ns = parser.parse_args(tokens)
        self.assertEqual(ns.claim_ids, ids)

    def test_echo_claim_new_quotes_a_plain_words_date(self):
        echo = serve._echo_claim_new({
            'source_id': 'S-fa1234567b', 'claim_type': 'birth', 'value': '1870',
            'date': 'June 1923',
        })
        self.assertIn('"June 1923"', echo)

    def test_echo_estimate_quotes_plain_words_birth_and_death(self):
        echo = serve._echo_estimate({
            'person_id': 'P-fa1234567b', 'birth': 'circa 1870', 'death': 'June 1923',
        })
        self.assertIn('"circa 1870"', echo)
        self.assertIn('"June 1923"', echo)

    def test_echoed_command_is_never_truncated(self):
        # P2 codex finding (round 7, PR #30): `_short()` cut any echoed value
        # over 60 chars with an ellipsis before quoting it - the workbench
        # labels this block "This button is exactly", so a copied command
        # for a long claim value/biography edit/note used to write different
        # (truncated) text than what was actually previewed/applied.
        long_value = 'x' * 200
        echo = serve._echo_claim_review({'claim_id': 'C-fa1234567b', 'value': long_value})
        self.assertIn(long_value, echo)
        self.assertNotIn('...', echo)

        echo = serve._echo_person_edit({
            'person_id': 'P-fa1234567b', 'section': 'biography', 'text': long_value,
        })
        self.assertIn(long_value, echo)
        self.assertNotIn('...', echo)

        echo = serve._echo_source_note({'source_id': 'S-fa1234567b', 'text': long_value})
        self.assertIn(long_value, echo)
        self.assertNotIn('...', echo)


class StalenessMemoTests(_ServeCase):
    """Cleanup task 1: `snapshot_is_stale`'s record-tree walk used to run on
    EVERY page GET, and twice on a stale hit (once before `ensure_snapshot`
    takes the lock, again just inside it). `_input_times_cached` memos
    the walk for `_MEMO_TTL` seconds; `invalidate_snapshot` drops the memo
    immediately so a serve-side write is never masked by the TTL."""
    needs_snapshot = True

    def test_memo_prevents_a_second_walk_within_the_ttl(self):
        # Force a cold memo regardless of what setUp's own ensure_snapshot
        # already primed, so the first call below is a guaranteed real walk.
        with self.state._memo_lock:
            self.state._mtime_memo = None
        calls = {'n': 0}
        orig = serve._input_times_under

        def counting(base, key):
            calls['n'] += 1
            return orig(base, key)

        serve._input_times_under = counting
        try:
            serve.snapshot_is_stale(self.state)
            first = calls['n']
            self.assertGreater(first, 0, 'the first call after a cold memo must walk the tree')
            serve.snapshot_is_stale(self.state)
            self.assertEqual(calls['n'], first, 'a second call within the TTL must reuse the memo')
        finally:
            serve._input_times_under = orig

    def test_staleness_still_detected_after_a_record_edit(self):
        self.assertFalse(serve.snapshot_is_stale(self.state))
        target = next((self.root / 'sources').rglob('*.md'))
        text = target.read_text(encoding='utf-8')
        target.write_text(text, encoding='utf-8')
        # Force the new mtime strictly past the snapshot's build time - some
        # filesystems have coarse mtime resolution and this must not flake.
        future = time.time() + 5
        os.utime(target, (future, future))
        # The memo from the assertFalse above is still within its TTL - reset
        # it explicitly (matching the human-timescale gap a real edit-then-
        # reload would have) rather than sleep in a test.
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))

    def test_invalidate_snapshot_drops_the_mtime_memo(self):
        serve.snapshot_is_stale(self.state)   # primes the memo
        self.assertIsNotNone(self.state._mtime_memo)
        serve.invalidate_snapshot(self.state)
        self.assertIsNone(self.state._mtime_memo)


class SnapshotDeletionFreshnessTests(_ServeCase):
    """#48: a DELETED record is invisible to the mtime watermark above -
    removing a file raises no OTHER file's mtime, so the newest time
    alone would keep reading the snapshot as current over a source that no
    longer exists. `snapshot_is_stale` ORs a path-manifest check on top of it
    (`_input_times_cached` vs `state._snapshot_manifest`,
    captured the moment `ensure_snapshot` last rebuilt) to catch exactly
    that, the same additive design as `open_index_db`/`photoindex_status`."""
    needs_snapshot = True

    def test_deleting_a_source_marks_the_snapshot_stale(self):
        self.assertFalse(serve.snapshot_is_stale(self.state))
        target = next((self.root / 'sources').rglob('*.md'))
        target.unlink()
        # Both TTL memos (the mtime watermark and the #48 manifest) are still
        # within their window from the assertFalse above - reset them
        # explicitly, matching the human-timescale gap a real delete-then-
        # reload would have, rather than sleep in a test.
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))

    def test_a_rebuild_clears_the_staleness(self):
        target = next((self.root / 'sources').rglob('*.md'))
        target.unlink()
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))
        serve.ensure_snapshot(self.state)
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertFalse(serve.snapshot_is_stale(self.state))

    def test_deleting_fha_yaml_marks_the_snapshot_stale(self):
        # #106 review finding: deleting a plain file under sources/ already
        # bumps that file's PARENT DIRECTORY's own mtime (unlink touches the
        # directory entry), so the pre-existing mtime-only watermark above
        # already catches that specific case on its own - the manifest fix
        # is untested by it. fha.yaml is one of the three SINGLETON files
        # `_input_times` stats directly (no
        # parent-directory walk at all): deleting it changes no other file's
        # mtime, so only the #48 manifest half can see it go missing.
        self.assertFalse(serve.snapshot_is_stale(self.state))
        (self.root / 'fha.yaml').unlink()
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))

    def test_removing_a_whole_tracked_directory_marks_the_snapshot_stale(self):
        # A directory that vanishes ENTIRELY makes `_input_times_under`
        # return 0.0 for it (base.exists() is False) - that can only LOWER
        # the watermark's running max, never raise it, so the mtime-only
        # check structurally cannot flag this. Only the #48 manifest (every
        # file that WAS under notes/ now missing from a fresh listing) can.
        self.assertFalse(serve.snapshot_is_stale(self.state))
        shutil.rmtree(self.root / 'notes')
        with self.state._memo_lock:
            self.state._mtime_memo = None
        self.assertTrue(serve.snapshot_is_stale(self.state))


class CountsPipelineTests(_ServeCase):
    """Cleanup task 2: gather_review/gather_inbox (full index queries plus
    xref/cooccur detection) used to run 2-3x per /review or /inbox request -
    once for the page's own items, again for the servebar count, again
    inside a snapshot rebuild. Counts are now memoized on ServeState, and the
    /review and /inbox routes thread their own already-gathered item count
    straight into the servebar instead of triggering a second gather."""
    needs_snapshot = True

    def test_review_requests_gather_the_queue_at_most_once(self):
        # The queue is kept until something changes (`_cached_review_data`):
        # the snapshot build in setUp already gathered it for the servebar,
        # so a /review, another /review and an /inbox gather it at most once.
        calls = {'n': 0}
        orig = serve.gather_review

        def counting(state):
            calls['n'] += 1
            return orig(state)

        serve.gather_review = counting
        try:
            for path in ('/review', '/review', '/inbox'):
                s, _d, _h = self.req('GET', path)
                self.assertEqual(s, 200)
        finally:
            serve.gather_review = orig
        self.assertLessEqual(calls['n'], 1)

    def test_inbox_request_calls_gather_inbox_exactly_once(self):
        calls = {'n': 0}
        orig = serve.gather_inbox

        def counting(state):
            calls['n'] += 1
            return orig(state)

        serve.gather_inbox = counting
        try:
            s, _d, _h = self.req('GET', '/inbox')
        finally:
            serve.gather_inbox = orig
        self.assertEqual(s, 200)
        self.assertEqual(calls['n'], 1)

    def test_invalidate_snapshot_drops_both_count_memos(self):
        serve._counts(self.state)   # primes both
        self.assertIsNotNone(self.state._review_memo)
        self.assertIsNotNone(self.state._inbox_count_memo)
        serve.invalidate_snapshot(self.state)
        self.assertIsNone(self.state._review_memo)
        self.assertIsNone(self.state._inbox_count_memo)


def _queue_items_by_view(html: str) -> dict[str, list[str]]:
    """The queue-item markup on a review page, in page order, split by the
    view its section belongs to ('source' or 'person')."""
    import re
    out: dict[str, list[str]] = {'source': [], 'person': []}
    for m in re.finditer(r'<section class="wb-group" data-wb-groupview="(\w+)"[^>]*>(.*?)</section>',
                         html, re.S):
        body = m.group(2).rsplit('</div>', 1)[0]   # the section's own item wrapper
        out[m.group(1)].extend(part.strip() for part in body.split('<div class="queue-item">')[1:])
    return out


class ReviewPairTests(_ServeCase):
    def test_each_kind_of_pair_asks_its_own_question(self):
        # Two records whose dates agree but whose places may be one or two
        # must not be put to him as records that back each other up.
        def claim(n: str) -> dict:
            return {'id': f'c-{n * 10}', 'source_id': f's-{n * 10}', 'source_title': f'Record {n}',
                    'type': 'birth', 'value': 'born', 'date_edtf': '1840', 'place_text': None,
                    'place_shown': 'Fairview' if n == '1' else '', 'negated': 0}
        kinds = ('corroborates', 'contradicts', 'may disagree')
        found = {'status': 'ok', 'unscoped': [], 'groups': [
            {'person_id': 'p-de957bcda1', 'person_name': 'Thomas Edward Hartley',
             'pairs': [{'kind': kind, 'claim_a': claim('1'), 'claim_b': claim('2')} for kind in kinds]}]}
        with mock.patch.object(serve.xref_mod, 'run_xref', return_value=found):
            items = serve.gather_pairs(self.state)['people'][0]['items']
        self.assertEqual(
            [(i['kind'], i['headline']) for i in items if i['actions'] == 'xref'],
            [('corroboration', 'Do these two claims corroborate each other?'),
             ('contradiction', 'Do these two claims contradict each other?'),
             ('possible contradiction',
              'The dates agree. Can both places be right, such as a town and the county it is in?')])
        pair = next(i for i in items if i['actions'] == 'xref')
        self.assertTrue(pair['pair_a'].startswith('born @ Fairview (1840, '), pair['pair_a'])
        self.assertTrue(pair['pair_b'].startswith('born ('), pair['pair_b'])


class ReviewPagingTests(_ServeCase):
    """#679: /review draws one page of the queue (100 items) with next and
    previous links. On a large archive the whole queue was one 77 MB page
    that took minutes to draw."""

    def setUp(self) -> None:
        super().setUp()
        # One fact waits in the example, too few to page: six of its facts wait again.
        with contextlib.closing(sqlite3.connect(self.root / '.cache' / 'index.sqlite')) as conn, conn:
            conn.execute("UPDATE claims SET status = 'suggested', reviewed = NULL WHERE id IN "
                         "(SELECT id FROM claims WHERE status = 'accepted' ORDER BY id LIMIT 6)")

    def render(self, data: dict) -> str:
        ctx = serve._workbench_context(self.state, review_count=len(data['items']))
        ctx.update(data)
        ctx['page_title'] = 'Review'
        return self.state.env.get_template('review.html').render(**ctx)

    def test_one_page_is_exactly_the_page_drawn_before_paging(self):
        data = serve.gather_review(self.state)
        self.assertGreater(len(data['items']), 3, 'fixture must have a queue to page')
        before = self.render(data)   # what /review drew before paging
        self.assertEqual(self.render(serve._review_page(data, 1, page_size=1000)), before)

    def test_pages_together_are_the_full_list_item_for_item(self):
        data = serve.gather_review(self.state)
        full = _queue_items_by_view(self.render(data))
        self.assertEqual(len(full['source']), len(data['items']))
        for size in (1, 2, 3):
            with self.subTest(page_size=size):
                first = serve._review_page(data, 1, page_size=size)
                self.assertGreater(first['pages'], 1)
                by_source: list[str] = []
                by_person: list[str] = []
                for n in range(1, first['pages'] + 1):
                    page = serve._review_page(data, n, page_size=size)
                    self.assertEqual(page['total_items'], len(data['items']))
                    self.assertLessEqual(len(page['items']), size)
                    shown = _queue_items_by_view(self.render(page))
                    by_source += shown['source']
                    by_person += shown['person']
                # Same items, same order, same markup per item.
                self.assertEqual(by_source, full['source'])
                # The by-person view lists each item under each of its people.
                self.assertEqual(sorted(by_person), sorted(full['person']))

    def test_review_route_pages_with_links_and_the_full_count(self):
        data = serve.gather_review(self.state)
        total = len(data['items'])
        with mock.patch.object(serve, '_REVIEW_PAGE_SIZE', 3):
            s, d, _h = self.req('GET', '/review')
            self.assertEqual(s, 200)
            txt = d.decode('utf-8')
            self.assertEqual(len(_queue_items_by_view(txt)['source']), 3)
            self.assertIn(f'data-wb-counts="review">{total}<', txt)   # servebar + header
            self.assertIn(f'Showing 1&ndash;3 of {total}', txt)
            self.assertIn('review?page=2" rel="next"', txt)
            self.assertNotIn('rel="prev"', txt)
            s, d, _h = self.req('GET', '/review?page=2')
            txt = d.decode('utf-8')
            self.assertIn(f'Showing 4&ndash;6 of {total}', txt)
            self.assertIn('review?page=1" rel="prev"', txt)
            # Past the end, or nonsense: the nearest real page.
            s, d, _h = self.req('GET', '/review?page=999')
            self.assertEqual(s, 200)
            self.assertNotIn('rel="next"', d.decode('utf-8'))
            s, d, _h = self.req('GET', '/review?page=x')
            self.assertEqual(s, 200)
            self.assertIn('Showing 1&ndash;3', d.decode('utf-8'))

    def test_a_short_queue_has_no_page_links(self):
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)
        self.assertNotIn('wb-pager', d.decode('utf-8'))


class ReviewCacheTests(_ServeCase):
    """#679: the review queue (and so the servebar's review count) is kept
    until serve writes something or the index changes, not for one second.
    On a large archive one gather takes tens of seconds, and every page with
    the servebar, /inbox included, paid it again."""

    def counting(self):
        calls = {'n': 0}
        orig = serve.gather_review

        def gather(state):
            calls['n'] += 1
            return orig(state)
        patcher = mock.patch.object(serve, 'gather_review', gather)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_kept_across_requests_until_a_write(self):
        calls = self.counting()
        for path in ('/inbox', '/review', '/inbox', '/review?page=1'):
            s, _d, _h = self.req('GET', path)
            self.assertEqual(s, 200)
        time.sleep(serve._MEMO_TTL + 0.1)   # the old memo would have run out here
        self.req('GET', '/inbox')
        self.assertEqual(calls['n'], 1)
        cid = self.a_suggested_claim()[0]
        s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
        self.assertEqual(s, 200, d)
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(calls['n'], 2)
        self.assertNotIn(f'"claim_id": "{cid}"', d.decode('utf-8'))

    def test_every_write_path_drops_it(self):
        def primed():
            serve._cached_review_data(self.state)
            self.assertIsNotNone(self.state._review_memo)
            return self.state.write_gen

        gen = primed()
        cid = self.a_suggested_claim()[0]
        self.post_run('claim.review', {'claim_id': cid, 'status': 'disputed'}, False)
        self.assertIsNone(self.state._review_memo)
        self.assertGreater(self.state.write_gen, gen)

        gen = primed()
        boundary = 'xYzBoundary'
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="note.txt"\r\nContent-Type: text/plain\r\n\r\n').encode()
        body += b'hello\r\n' + f'--{boundary}--\r\n'.encode()
        s, d, _h = self.req('POST', '/api/upload', body=body,
                            headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                     'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200, d)
        self.assertIsNone(self.state._review_memo)
        self.assertGreater(self.state.write_gen, gen)

        gen = primed()
        s, d, _h = self.req('POST', '/api/reindex', body=b'',
                            headers={'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200, d)
        self.assertIsNone(self.state._review_memo)
        self.assertGreater(self.state.write_gen, gen)

        # A dry run writes nothing and keeps it.
        gen = primed()
        self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, True)
        self.assertIsNotNone(self.state._review_memo)
        self.assertEqual(self.state.write_gen, gen)

    def test_a_change_made_outside_serve_is_picked_up_on_the_next_request(self):
        import claim as claim_mod
        s, d, _h = self.req('GET', '/review')
        claims = [i for i in serve._cached_review_data(self.state)['items']
                  if i.get('actions') == 'claim']
        cid = claims[0]['claim_id']
        # `fha claim` in a terminal: the record changes, serve is not told.
        result = claim_mod.run_claim(self.root, claim_id=cid, status='accepted')
        self.assertTrue(result.ok, result.messages)
        # The record-folder probe keeps its one-second memo (`_MEMO_TTL`).
        time.sleep(serve._MEMO_TTL + 0.1)
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertNotIn(f'"claim_id": "{cid}"', txt)
        now = len(serve.gather_review(self.state)['items'])
        self.assertIn(f'data-wb-counts="review">{now}<', txt)

    def test_the_key_moves_when_the_index_or_dismissed_pairs_change(self):
        key = serve._review_inputs_key(self.state)
        self.assertEqual(serve._review_inputs_key(self.state), key)
        dismissed = self.root / 'notes' / 'cooccur_dismissed.json'
        dismissed.write_text('{"pairs": []}\n', encoding='utf-8')
        key2 = serve._review_inputs_key(self.state)
        self.assertNotEqual(key2, key)
        index_mod.build_index(self.root, self.config)
        self.assertNotEqual(serve._review_inputs_key(self.state), key2)


class BackgroundBuildTests(_ServeCase):
    """#679: on a large archive a full page rebuild takes minutes. A page
    request waits for it only so long, then shows the pages it has with a
    note while the build carries on; saves are never held up behind it."""
    needs_snapshot = True

    def setUp(self) -> None:
        super().setUp()
        self.gate = threading.Event()
        self.entered = threading.Event()   # the build has reached the hook
        self.builds = []
        real = serve._build_snapshot_pages

        def slow(state, out_dir):
            self.builds.append(out_dir)
            self.entered.set()
            self.gate.wait(60)
            return real(state, out_dir)
        self.patches = [mock.patch.object(serve, '_build_snapshot_pages', slow),
                        mock.patch.object(serve, '_BUILD_WAIT_SECONDS', 0.3)]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        # Before the archive copy is removed: no build may still be reading it.
        self.finish_builds()
        super().tearDown()

    def finish_builds(self) -> None:
        self.gate.set()
        deadline = time.monotonic() + 120
        while self.state._build_running and time.monotonic() < deadline:
            time.sleep(0.05)
        for p in self.patches:
            p.stop()

    def wait_for_build(self) -> None:
        self.gate.set()
        deadline = time.monotonic() + 120
        while self.state._build_running and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.state._build_running)

    def save(self, status='accepted'):
        if not hasattr(self, 'cid'):
            self.cid = self.a_suggested_claim()[0]
        t = time.monotonic()
        s, d, _h = self.post_run('claim.review', {'claim_id': self.cid, 'status': status}, False)
        self.assertEqual(s, 200, d)
        self.assertTrue(json.loads(d)['ok'], d)
        return self.cid, time.monotonic() - t

    def test_pages_on_show_are_served_with_a_note_while_the_build_runs(self):
        shown = self.state.snapshot_dir
        self.save()
        t = time.monotonic()
        s, d, _h = self.req('GET', '/')
        self.assertLess(time.monotonic() - t, 5)
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn('rebuilding its pages', txt)
        self.assertIn(f'name="fha-csrf" content="{self.state.csrf_token}"', txt)
        # The page is answered after 0.3 s whether or not the build thread
        # has finished its index checks; on a loaded machine those alone take
        # longer, so wait for it to reach the hook before asking where it
        # builds.
        self.assertTrue(self.entered.wait(30))
        self.assertEqual(self.builds, [self.state.spare_snapshot_dir])   # never the pages on show
        # Review and Inbox are drawn live, with no wait and no note.
        for path in ('/review', '/inbox'):
            s, d, _h = self.req('GET', path)
            self.assertEqual(s, 200)
            self.assertNotIn('rebuilding its pages', d.decode('utf-8'))
        self.wait_for_build()
        self.assertNotEqual(self.state.snapshot_dir, shown)
        self.assertFalse(serve.snapshot_is_stale(self.state))
        s, d, _h = self.req('GET', '/')
        self.assertEqual(s, 200)
        self.assertNotIn('rebuilding its pages', d.decode('utf-8'))

    def test_a_save_is_not_held_up_and_a_save_during_a_build_is_built_next(self):
        self.save()
        self.req('GET', '/')                 # starts the build, which waits on the gate
        self.assertTrue(self.state._build_running)
        _cid, took = self.save('disputed')   # lands while the build runs
        self.assertLess(took, 10)
        self.wait_for_build()
        # The first build did not include the second save, so the loop built
        # again; the pages on show now include both.
        self.assertEqual(len(self.builds), 2)
        self.assertEqual(self.state._snapshot_write_gen, self.state.write_gen)
        self.assertFalse(serve.snapshot_is_stale(self.state))

    def test_pages_read_while_the_index_was_rebuilt_are_built_once_more(self):
        self.save()
        self.req('GET', '/')
        self.assertTrue(self.state._build_running)
        s, d, _h = self.req('POST', '/api/reindex', body=b'',
                            headers={'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200, d)
        self.wait_for_build()
        self.assertEqual(len(self.builds), 2)
        self.assertFalse(serve.snapshot_is_stale(self.state))

    def test_a_new_session_shows_the_last_sessions_pages_with_its_own_token(self):
        old_token = self.state.csrf_token
        restarted = serve.ServeState(self.root, self.config, self.port)
        self.assertTrue(restarted.pages_adopted)
        self.httpd.state = restarted
        self.state = restarted
        s, d, _h = self.req('GET', '/')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn(f'name="fha-csrf" content="{restarted.csrf_token}"', txt)
        self.assertNotIn(old_token, txt)
        self.assertIn('as it was on', txt)
        self.wait_for_build()
        s, d, _h = self.req('GET', '/')
        self.assertNotIn('rebuilding its pages', d.decode('utf-8'))
        self.assertIn(f'content="{restarted.csrf_token}"', d.decode('utf-8'))

    def test_pages_written_with_a_token_in_them_never_send_it(self):
        # Pages from tools that wrote the token, the port and the counts into
        # every page, and their `.session` note (token, port, day).
        old_token, folder = 'ab' * 16, self.state.snapshot_dir
        for page in folder.rglob('*.html'):
            text = page.read_text(encoding='utf-8')
            for empty, was in (('name="fha-csrf" content="', old_token),
                               ('<span>127.0.0.1:', '4321'), ('data-wb-counts="review">', '77')):
                text = text.replace(empty, empty + was, 1)
            page.write_text(text, encoding='utf-8')
        (folder / '.session').write_text(f'{old_token}\n4321\n2026-12-01\n', encoding='utf-8')
        self.httpd.state = self.state = serve.ServeState(self.root, self.config, self.port)
        s, d, h = self.req('GET', '/')
        self.assertEqual((s, h['Cache-Control']), (200, 'no-store'))
        txt = d.decode('utf-8')
        self.assertNotIn(old_token, txt)
        self.assertIn(f'name="fha-csrf" content="{self.state.csrf_token}"', txt)
        self.assertIn(f'127.0.0.1:{self.port} - this machine only', txt)
        self.assertIn('data-wb-counts="review">77<', txt)
        self.assertIn('as it was on 2026-12-01', txt)
        s, _d, _h = self.req('POST', '/api/run', body=b'{}', headers={'X-FHA-CSRF': old_token})
        self.assertEqual(s, 403)

    def test_no_pages_yet_says_reload_in_a_while(self):
        for name in ('site', 'site-b'):
            shutil.rmtree(self.root / '.cache' / 'serve' / name, ignore_errors=True)
        fresh = serve.ServeState(self.root, self.config, self.port)
        self.httpd.state = fresh
        self.state = fresh
        s, d, _h = self.req('GET', '/')
        self.assertEqual(s, 503)
        self.assertIn('reload this page in a while', d.decode('utf-8'))
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)
        self.wait_for_build()
        s, d, _h = self.req('GET', '/')
        self.assertEqual(s, 200)

    def test_after_a_slow_build_page_requests_do_not_wait_at_all(self):
        self.state._last_build_seconds = serve._SLOW_BUILD_SECONDS + 1
        self.assertEqual(serve._build_wait(self.state), 0)
        self.state._last_build_seconds = 2.0
        self.assertEqual(serve._build_wait(self.state), serve._BUILD_WAIT_SECONDS)

    def test_an_edit_made_outside_serve_during_a_build_is_not_lost(self):
        import claim as claim_mod
        cid = self.a_suggested_claim()[0]
        s, d, _h = self.req('POST', '/api/reindex', body=b'',
                            headers={'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200, d)
        self.req('GET', '/')                 # starts a build, held at the gate
        self.assertTrue(self.state._build_running)
        # `fha claim` in a terminal while the pages are being built.
        result = claim_mod.run_claim(self.root, claim_id=cid, status='accepted')
        self.assertTrue(result.ok, result.messages)
        self.wait_for_build()
        time.sleep(serve._MEMO_TTL + 0.1)
        # The pages built from before the edit were not taken as current:
        # either the loop built again, or the next page load does.
        s, d, _h = self.req('GET', '/review')
        self.wait_for_build()
        self.assertFalse(serve.snapshot_is_stale(self.state))
        s, d, _h = self.req('GET', '/review')
        self.assertNotIn(f'"claim_id": "{cid}"', d.decode('utf-8'))
        self.assertGreaterEqual(len(self.builds), 2)


class SlowArchiveTests(_ServeCase):
    """#692 audit: what a large archive's owner sees once builds are known to
    be slow (`_build_wait` is 0, so no page request waits for one)."""
    needs_snapshot = True

    def setUp(self) -> None:
        super().setUp()
        self.state._last_build_seconds = serve._SLOW_BUILD_SECONDS + 1

    def wait_for_build(self) -> None:
        deadline = time.monotonic() + 120
        while self.state._build_running and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.state._build_running)

    def test_a_failed_build_is_shown_and_not_started_again_until_something_changes(self):
        calls = []

        def failing(state, out_dir):
            calls.append(out_dir)
            time.sleep(0.3)
            return serve.Result(ok=False, exit_code=1).add('error', 'DISK FULL')

        cid = self.a_suggested_claim()[0]
        with mock.patch.object(serve, '_build_snapshot_pages', failing):
            s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
            self.assertEqual(s, 200, d)
            answers = []
            for _ in range(5):
                answers.append(self.req('GET', '/'))
                time.sleep(0.8)
            self.wait_for_build()
            self.assertEqual(len(calls), 1, 'a failed build must not be started again on reload')
            s, d, _h = answers[-1]
            self.assertEqual(s, 503)
            self.assertIn(b'DISK FULL', d)
            self.assertIn(b'could not refresh its view', d)
            # Try again: one more build, and its failure shown again.
            s, d, _h = self.req('GET', '/?retry=1')
            self.wait_for_build()
            self.assertEqual(len(calls), 2)
            # A change starts a build again on its own.
            s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'disputed'}, False)
            self.assertEqual(s, 200, d)
            self.req('GET', '/')
            self.wait_for_build()
            self.assertEqual(len(calls), 3)

    def test_review_shows_the_whole_queue_while_a_report_rebuilds_the_index(self):
        # A command that is not `fha index` can rebuild it too (`fha report`,
        # `fha site`). The tables used to be empty meanwhile, and /review
        # could say "No open facts".
        expected = len(serve.gather_review(self.state)['items'])
        self.assertGreater(expected, 0)
        real = index_mod._index_places
        rebuilding = threading.Event()

        def slow(*a, **kw):
            rebuilding.set()
            time.sleep(4)
            return real(*a, **kw)

        with mock.patch.object(index_mod, '_index_places', slow), \
                mock.patch.object(serve, '_INDEX_WAIT_SECONDS', 0.5):
            other = threading.Thread(target=index_mod.build_index,
                                     args=(self.root, self.config), daemon=True)
            other.start()
            self.assertTrue(rebuilding.wait(20))
            answers = []
            for _ in range(2):
                self.state._review_memo = None      # nothing kept to fall back on
                s, d, _h = self.req('GET', '/review')
                answers.append((s, d))
                time.sleep(0.5)
            other.join(60)
            self.wait_for_build()
        for s, d in answers:
            self.assertEqual(s, 200, d[:300])
            self.assertIn(f'data-wb-counts="review">{expected}<'.encode(), d)

    def test_review_never_reads_the_index_while_a_build_rebuilds_it(self):
        import claim as claim_mod
        # The example has one open fact; with a second the queue is not empty after it is accepted.
        result = claim_mod.run_claim_new(
            self.root, source_id='s-4f5f215e60', claim_type='occupation', value='Clerk',
            persons=['p-de957bcda1'], status='suggested')
        self.assertTrue(result.ok, result.messages)
        index_mod.build_index(self.root, self.config)
        self.state._review_memo = None
        expected_before = len(serve.gather_review(self.state)['items'])
        self.assertGreater(expected_before, 0)
        claims = [i for i in serve.gather_review(self.state)['items'] if i.get('actions') == 'claim']
        result = claim_mod.run_claim(self.root, claim_id=claims[0]['claim_id'], status='accepted')
        self.assertTrue(result.ok, result.messages)
        time.sleep(serve._MEMO_TTL + 0.1)
        real = index_mod._index_places

        def slow(*a, **kw):
            time.sleep(3)
            return real(*a, **kw)

        import re
        counts = []
        with mock.patch.object(index_mod, '_index_places', slow):
            for _ in range(4):
                s, d, _h = self.req('GET', '/review')
                self.assertEqual(s, 200)
                m = re.search(rb'data-wb-counts="review">(\d+)<', d)
                counts.append(int(m.group(1)))
                self.assertNotIn(b'No open facts', d)
                time.sleep(0.5)
            self.wait_for_build()
        expected = len(serve.gather_review(self.state)['items'])
        self.assertEqual(counts, [expected] * 4)



class ReviewGatherDoesNotHoldUpSavesTests(_ServeCase):
    """#692 re-audit: gathering the review queue (tens of seconds on a large
    archive) must never make a save wait, and /review says plainly when the
    index is being brought up to date instead of hanging for minutes."""
    needs_snapshot = True

    def test_a_save_that_rebuilds_the_index_does_not_wait_for_a_gather(self):
        gate = threading.Event()
        started = threading.Event()
        real = serve.gather_review

        def slow(state):
            started.set()
            gate.wait(60)
            return real(state)

        self.state._review_memo = None          # the queue must be gathered
        with mock.patch.object(serve, 'gather_review', slow):
            review = {}
            t_review = threading.Thread(
                target=lambda: review.update(answer=self.req('GET', '/review')), daemon=True)
            t_review.start()
            self.assertTrue(started.wait(10), 'the /review gather never started')
            save = {}

            def do_save():
                save['answer'] = self.post_run('home.edit', {'text': 'Welcome, family.\n'}, False)
            t_save = threading.Thread(target=do_save, daemon=True)
            t_save.start()
            t_save.join(20)
            finished_while_gathering = not t_save.is_alive()
            gate.set()
            t_save.join(60)
            t_review.join(60)
        self.assertTrue(finished_while_gathering, 'the save waited for the review gather')
        s, d, _h = save['answer']
        self.assertEqual(s, 200, d)
        self.assertTrue(json.loads(d)['ok'], d)
        # The gather that overlapped the index rebuild was not kept.
        s, d, _h = review['answer']
        self.assertEqual(s, 200)
        self.assertNotIn(b'No open facts', d)
        expected = len(serve.gather_review(self.state)['items'])
        self.assertIn(f'data-wb-counts="review">{expected}<'.encode(), d)

    def test_review_says_the_index_is_being_updated_instead_of_hanging(self):
        self.state._last_build_seconds = serve._SLOW_BUILD_SECONDS + 1   # a large archive
        with mock.patch.object(serve, '_INDEX_WAIT_SECONDS', 0.5):
            got = self.state.index_lock.acquire(timeout=10)   # a long index rebuild
            self.assertTrue(got)
            try:
                with self.state.lock:
                    serve.invalidate_snapshot(self.state)   # nothing kept to show
                t = time.monotonic()
                s, d, _h = self.req('GET', '/review')
                self.assertLess(time.monotonic() - t, 5)
                self.assertEqual(s, 503)
                self.assertIn(b'being brought up to date', d)
            finally:
                self.state.index_lock.release()
        self.state._last_build_seconds = None
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)


class StreamedFileTests(_ServeCase):
    """Cleanup task 3: `_send_file` now streams via `shutil.copyfileobj`
    instead of reading the whole file into memory first. Byte-identity and
    HEAD-is-headers-only are the observable contract; the streaming itself is
    an implementation detail behind that contract."""

    def test_large_file_served_byte_identical(self):
        photos = self.root / 'photos'
        photos.mkdir(parents=True, exist_ok=True)
        # Several multiples of the 64 KiB stream chunk size so the copy loop
        # actually iterates more than once.
        data = os.urandom(5 * serve._STREAM_CHUNK_SIZE + 1234)
        target = photos / 'big-test-file.bin'
        target.write_bytes(data)
        s, d, h = self.req('GET', '/root/photos/big-test-file.bin')
        self.assertEqual(s, 200)
        self.assertEqual(d, data)
        self.assertEqual(h.get('Content-Length'), str(len(data)))

    def test_head_request_on_a_streamed_file_sends_no_body(self):
        photos = self.root / 'photos'
        photos.mkdir(parents=True, exist_ok=True)
        target = photos / 'head-test-file.bin'
        target.write_bytes(os.urandom(4096))
        s, d, h = self.req('HEAD', '/root/photos/head-test-file.bin')
        self.assertEqual(s, 200)
        self.assertEqual(d, b'')
        self.assertEqual(h.get('Content-Length'), '4096')


class RangeRequestTests(_ServeCase):
    """A recording in the workbench jumps to a moment when the player's
    slider is dragged: that needs `Range` answered with 206. One range is
    served; several ranges or a malformed header get the whole file; a start
    past the end gets 416."""

    def setUp(self) -> None:
        super().setUp()
        docs = self.root / 'documents'
        docs.mkdir(parents=True, exist_ok=True)
        self.data = bytes(range(256)) * 1000 + b'tail-bytes'   # 256,010 bytes
        (docs / 'rec.m4a').write_bytes(self.data)
        self.url = '/root/documents/rec.m4a'

    def get(self, rng, method='GET', url=None):
        return self.req(method, url or self.url, headers={'Range': rng})

    def test_plain_get_advertises_ranges_and_audio_type(self):
        s, d, h = self.req('GET', self.url)
        self.assertEqual(s, 200)
        self.assertEqual(d, self.data)
        self.assertEqual(h.get('Accept-Ranges'), 'bytes')
        self.assertEqual(h.get('Content-Type'), 'audio/mp4')

    def test_first_ten_bytes(self):
        s, d, h = self.get('bytes=0-9')
        self.assertEqual(s, 206)
        self.assertEqual(d, self.data[:10])
        self.assertEqual(h['Content-Range'], f'bytes 0-9/{len(self.data)}')
        self.assertEqual(h['Content-Length'], '10')

    def test_open_ended_range_runs_to_the_end(self):
        s, d, h = self.get('bytes=100000-')
        self.assertEqual(s, 206)
        self.assertEqual(d, self.data[100000:])
        n = len(self.data)
        self.assertEqual(h['Content-Range'], f'bytes 100000-{n - 1}/{n}')

    def test_suffix_range_is_the_last_bytes(self):
        s, d, h = self.get('bytes=-5')
        self.assertEqual(s, 206)
        self.assertEqual(d, self.data[-5:])
        n = len(self.data)
        self.assertEqual(h['Content-Range'], f'bytes {n - 5}-{n - 1}/{n}')

    def test_suffix_longer_than_file_is_the_whole_file_as_206(self):
        s, d, _h = self.get('bytes=-99999999')
        self.assertEqual(s, 206)
        self.assertEqual(d, self.data)

    def test_end_past_the_file_is_clamped(self):
        s, d, h = self.get('bytes=256000-999999')
        self.assertEqual(s, 206)
        self.assertEqual(d, self.data[256000:])
        n = len(self.data)
        self.assertEqual(h['Content-Range'], f'bytes 256000-{n - 1}/{n}')

    def test_range_across_several_stream_chunks(self):
        a, b = 1000, 1000 + 3 * serve._STREAM_CHUNK_SIZE + 17
        s, d, _h = self.get(f'bytes={a}-{b}')
        self.assertEqual(s, 206)
        self.assertEqual(d, self.data[a:b + 1])

    def test_start_past_the_end_is_416_with_the_size(self):
        n = len(self.data)
        for rng in (f'bytes={n}-', 'bytes=999999999-', 'bytes=-0'):
            s, d, h = self.get(rng)
            self.assertEqual(s, 416, rng)
            self.assertEqual(h['Content-Range'], f'bytes */{n}', rng)

    def test_several_ranges_get_the_whole_file(self):
        s, d, h = self.get('bytes=0-1,5-6')
        self.assertEqual(s, 200)
        self.assertEqual(d, self.data)
        self.assertNotIn('Content-Range', h)

    def test_malformed_or_other_unit_ranges_get_the_whole_file(self):
        for rng in ('bytes=abc', 'bytes=5-2', 'items=0-9', 'bytes=', 'bytes=1-2-3'):
            s, d, _h = self.get(rng)
            self.assertEqual(s, 200, rng)
            self.assertEqual(d, self.data, rng)

    def test_head_with_range_has_headers_and_no_body(self):
        s, d, h = self.get('bytes=0-9', method='HEAD')
        self.assertEqual(s, 206)
        self.assertEqual(d, b'')
        self.assertEqual(h['Content-Length'], '10')
        self.assertEqual(h['Content-Range'], f'bytes 0-9/{len(self.data)}')

    def test_empty_file_range_is_416(self):
        (self.root / 'documents' / 'empty.m4a').write_bytes(b'')
        s, _d, h = self.get('bytes=0-9', url='/root/documents/empty.m4a')
        self.assertEqual(s, 416)
        self.assertEqual(h['Content-Range'], 'bytes */0')

    def test_paths_outside_the_root_still_404_with_a_range(self):
        for p in ('/root/documents/..%2f..%2ffha.yaml', '/root/photos/../../fha.yaml',
                  '/root/nope/x.m4a'):
            s, _d, _h = self.get('bytes=0-9', url=p)
            self.assertEqual(s, 404, p)

    def test_snapshot_files_answer_ranges_too_and_a_page_comes_whole(self):
        s, d, h = self.get('bytes=0-14', url='/assets/styles.css')
        self.assertEqual(s, 206)
        self.assertEqual(len(d), 15)
        # A page is filled in for this session as it is sent, so whole.
        s, d, h = self.get('bytes=0-14', url='/')
        self.assertEqual(s, 200)
        self.assertIn(b'</html>', d)


class KeepAliveHygieneTests(_ServeCase):
    """Cleanup task 4: two undrained-body paths used to desync HTTP/1.1
    keep-alive - `/api/reindex` never read its body at all, and `_read_body`
    returned None over the cap with nothing drained. Both are exercised here
    by reusing ONE http.client connection across two requests, which is how a
    real browser/fetch keep-alive connection behaves."""

    def test_reindex_drains_its_body_and_the_connection_stays_reusable(self):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            headers = {'Host': f'127.0.0.1:{self.port}', 'Content-Type': 'application/json',
                      'X-FHA-CSRF': self.state.csrf_token}
            conn.request('POST', '/api/reindex', body=b'{}', headers=headers)
            r1 = conn.getresponse()
            self.assertEqual(r1.status, 200)
            r1.read()
            # If the small body above were left undrained, this second
            # request on the SAME connection would desync - either hang
            # waiting on stray bytes or read garbage as its status line.
            conn.request('GET', '/', headers={'Host': f'127.0.0.1:{self.port}'})
            r2 = conn.getresponse()
            self.assertEqual(r2.status, 200)
            r2.read()
        finally:
            conn.close()

    def test_over_cap_post_gets_413_with_connection_close(self):
        # The server refuses on the declared length alone, so only the headers
        # are sent. Sending the body as well raced the refusal: on a busy
        # Windows machine the server closed the socket mid-upload and the
        # client failed with ConnectionAbortedError before reading the 413.
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            conn.putrequest('POST', '/api/reindex', skip_host=True)
            for name, value in (('Host', f'127.0.0.1:{self.port}'),
                                ('Content-Type', 'application/json'),
                                ('X-FHA-CSRF', self.state.csrf_token),
                                ('Content-Length', str(64 * 1024 + 1))):
                conn.putheader(name, value)
            conn.endheaders()
            r = conn.getresponse()
            self.assertEqual(r.status, 413)
            self.assertEqual((r.getheader('Connection') or '').lower(), 'close')
            r.read()
        finally:
            conn.close()


class PlaceVerbTests(_ServeCase):
    """place.set / place.note: the place page's registry write-backs
    (owner request, review 2026-07-16). L-7c1a9f4e22 is the example
    archive's Fairview."""

    LID = 'L-7c1a9f4e22'

    def test_place_set_dry_run_previews_and_writes_nothing(self):
        before = _tree_hash(self.root)
        s, d, _h = self.post_run('place.set',
                                 {'place_id': self.LID, 'lat': '40.1', 'lon': '-95.0'}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('fha places set L-7c1a9f4e22 --coords "40.1, -95.0"',
                      payload['cli_echo'])
        self.assertEqual(_tree_hash(self.root), before)

    def test_place_set_dry_run_previews_degrees_minutes_seconds_as_decimals(self):
        before = _tree_hash(self.root)
        s, d, _h = self.post_run('place.set',
                                 {'place_id': self.LID, 'lat': '39°33\'47"N',
                                  'lon': '95°07\'18"W'}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload)
        self.assertIn('[39.563056, -95.121667]', json.dumps(payload))
        self.assertEqual(_tree_hash(self.root), before)

    def test_place_set_apply_moves_the_pin(self):
        s, d, _h = self.post_run('place.set',
                                 {'place_id': self.LID, 'lat': '40.1', 'lon': '-95.0'}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        registry = (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8')
        self.assertIn('coords: [40.1, -95.0]', registry)

    def test_place_aka_one_per_line_round_trips_commas(self):
        # P2 codex finding (round 2, PR #31): the modal speaks one alias per
        # LINE, so "Washington, D.C." stays a single alias instead of being
        # resplit into two on an untouched round-trip. The echo names one
        # verbatim --aka per name.
        s, d, _h = self.post_run('place.set',
                                 {'place_id': self.LID,
                                  'aka': 'Washington, D.C.\nOld Fairview'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('--aka "Washington, D.C." --aka "Old Fairview"',
                      payload['cli_echo'])
        import yaml as _yaml
        registry = _yaml.safe_load(
            (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8'))
        entry = next(e for e in registry if e['id'].lower() == self.LID.lower())
        self.assertEqual(entry['alt_names'], ['Washington, D.C.', 'Old Fairview'])

    def test_place_aka_empty_clears_the_list(self):
        # P2 codex finding (round 3, PR #31): an emptied textarea is an
        # explicit "clear the whole list", submitted as an empty string
        # (data-wb-allowempty) - the echo spells it the CLI way, `--aka -`.
        s, d, _h = self.post_run('place.set',
                                 {'place_id': self.LID, 'aka': ''}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('--aka -', payload['cli_echo'])
        import yaml as _yaml
        registry = _yaml.safe_load(
            (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8'))
        entry = next(e for e in registry if e['id'].lower() == self.LID.lower())
        self.assertEqual(entry.get('alt_names'), [])

    def test_place_history_empty_clears_the_list(self):
        s, d, _h = self.post_run('place.set',
                                 {'place_id': self.LID, 'history': ''}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('--history -', payload['cli_echo'])
        import yaml as _yaml
        registry = _yaml.safe_load(
            (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8'))
        entry = next(e for e in registry if e['id'].lower() == self.LID.lower())
        self.assertEqual(entry.get('history'), [])

    def test_place_note_apply_appends_dated_note(self):
        s, d, _h = self.post_run('place.note',
                                 {'place_id': self.LID, 'text': 'Platted 1858.'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('fha places note L-7c1a9f4e22 --text "Platted 1858."',
                      payload['cli_echo'])
        registry = (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8')
        self.assertIn('Platted 1858.', registry)

    def test_place_edit_note_rewrites_one_entry(self):
        s, _d, _h = self.post_run('place.note',
                                  {'place_id': self.LID, 'text': 'First finding.'}, False)
        self.assertEqual(s, 200)
        registry = (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8')
        line = next(ln.strip() for ln in registry.splitlines() if 'First finding.' in ln)
        s, d, _h = self.post_run('place.edit_note',
                                 {'place_id': self.LID, 'old_text': line,
                                  'text': 'First finding, corrected.'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('fha places edit-note', payload['cli_echo'])
        registry = (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8')
        self.assertIn('First finding, corrected.', registry)
        self.assertNotIn('First finding.\n', registry)

    def test_place_edit_note_miss_keeps_the_reload_wording(self):
        # Issue #272: the engine now words a miss for the command line; the
        # workbench's per-entry button always sends a whole entry, so a miss
        # there (absent or only part of a longer note) still means "reload".
        before = (self.root / 'places' / 'places.yaml').read_bytes()
        for old in ('Never written anywhere.', 'town'):
            s, d, _h = self.post_run('place.edit_note',
                                     {'place_id': self.LID, 'old_text': old,
                                      'text': 'x'}, False)
            self.assertEqual(s, 200)
            payload = json.loads(d)
            self.assertFalse(payload['ok'])
            self.assertEqual(payload['exit_code'], 3)
            text = payload['messages'][0]['text']
            self.assertIn('Reload the page', text)
            self.assertNotIn('--old-text', text)
        self.assertEqual((self.root / 'places' / 'places.yaml').read_bytes(), before)

    def test_place_edit_note_duplicate_keeps_the_engine_wording(self):
        # An ambiguous duplicate is not a stale page - reloading would not
        # help - so the workbench shows the engine's own "edit the file" text.
        for _ in range(2):
            s, _d, _h = self.post_run('place.note',
                                      {'place_id': self.LID, 'text': 'Same.'}, False)
            self.assertEqual(s, 200)
        registry = (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8')
        dup = next(ln.strip() for ln in registry.splitlines() if ln.strip().endswith('Same.'))
        before = (self.root / 'places' / 'places.yaml').read_bytes()
        s, d, _h = self.post_run('place.edit_note',
                                 {'place_id': self.LID, 'old_text': dup, 'text': 'x'}, False)
        payload = json.loads(d)
        self.assertFalse(payload['ok'])
        text = payload['messages'][0]['text']
        self.assertIn('2 times', text)
        self.assertNotIn('Reload', text)
        self.assertEqual((self.root / 'places' / 'places.yaml').read_bytes(), before)

    def test_place_edit_note_spanning_two_notes_reads_as_stale(self):
        s, _d, _h = self.post_run('place.note',
                                  {'place_id': self.LID, 'text': 'Second one.'}, False)
        self.assertEqual(s, 200)
        import yaml as _yaml
        registry = _yaml.safe_load(
            (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8'))
        notes = next(e for e in registry if e['id'].lower() == self.LID.lower())['notes'].strip()
        first, second = notes.split('\n\n')[0], notes.split('\n\n')[-1]
        s, d, _h = self.post_run('place.edit_note',
                                 {'place_id': self.LID, 'old_text': first + '\n\n' + second,
                                  'text': 'x'}, False)
        payload = json.loads(d)
        self.assertFalse(payload['ok'])
        self.assertIn('Reload the page', payload['messages'][0]['text'])

    def test_source_and_person_edit_note_miss_keep_the_reload_wording(self):
        # The same #272 rule for the two section-log verbs that share
        # `_lib.replace_paragraph_in_section`.
        for verb, args in (
            ('source.edit_note', {'source_id': 'S-fa1234567b'}),
            ('person.edit_note', {'person_id': 'P-de957bcda1', 'section': 'research'}),
            ('person.edit_note', {'person_id': 'P-de957bcda1', 'section': 'stories'}),
        ):
            with self.subTest(verb=verb, args=args):
                before = _tree_hash(self.root)
                s, d, _h = self.post_run(verb, dict(args, old_text='Never written anywhere.',
                                                    text='x'), False)
                self.assertEqual(s, 200)
                payload = json.loads(d)
                self.assertFalse(payload['ok'])
                self.assertEqual(payload['exit_code'], 3)
                text = payload['messages'][0]['text']
                self.assertIn('Reload the page', text)
                self.assertNotIn('--old-text', text)
                self.assertEqual(_tree_hash(self.root), before)

    def test_claim_review_empty_persons_is_worded_for_the_api(self):
        before = _tree_hash(self.root)
        for empty in ('', []):
            with self.subTest(persons=empty):
                s, d, _h = self.post_run('claim.review',
                                         {'claim_id': 'C-1b9d4e7a30', 'persons': empty},
                                         False)
                self.assertEqual(s, 200)
                payload = json.loads(d)
                self.assertFalse(payload['ok'])
                self.assertEqual(payload['exit_code'], 3)
                text = payload['messages'][0]['text']
                self.assertIn('at least one person', text)
                self.assertNotIn('--persons', text)
        self.assertEqual(_tree_hash(self.root), before)

    def test_place_set_unknown_id_is_a_plain_refusal(self):
        s, d, _h = self.post_run('place.set',
                                 {'place_id': 'L-bbbbbbbbbb', 'lat': '1', 'lon': '2'}, True)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertFalse(payload['ok'])
        self.assertIn('fha find', payload['messages'][0]['text'])


class ReciprocalRelateTests(_ServeCase):
    """The workbench mirrors unsourced ties on BOTH records by default
    (owner request, review 2026-07-16): add John as Jane's spouse and it
    shows from John's page too."""

    A = 'P-6f7g8h9jka'   # Warren Calvin Hartley
    B = 'P-c4b26bb4bc'   # Ethel Hartley

    def _person_file(self, pid):
        hits = [p for p in (self.root / 'people').rglob('*.md')
                if pid.lower() in p.name.lower()
                and '_timeline' not in p.name and '_sources-index' not in p.name
                and '_draft-queue' not in p.name]
        self.assertTrue(hits, f'no record file found for {pid}')
        return hits[0]

    def test_relate_defaults_to_reciprocal_and_echoes_it(self):
        s, d, _h = self.post_run('person.relate',
                                 {'person_id': self.A, 'relation_type': 'spouse',
                                  'target_id': self.B}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertIn('--reciprocal', payload['cli_echo'])
        a_text = self._person_file(self.A).read_text(encoding='utf-8')
        b_text = self._person_file(self.B).read_text(encoding='utf-8')
        self.assertIn(self.B.lower(), a_text)
        self.assertIn(self.A.lower(), b_text)
        self.assertIn('status: hypothesis', a_text)
        self.assertIn('status: hypothesis', b_text)

    def test_explicit_false_still_records_one_sided(self):
        b_before = self._person_file(self.B).read_bytes()
        s, d, _h = self.post_run('person.relate',
                                 {'person_id': self.A, 'relation_type': 'spouse',
                                  'target_id': self.B, 'reciprocal': False}, False)
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(d)['ok'])
        a_text = self._person_file(self.A).read_text(encoding='utf-8')
        self.assertIn(self.B.lower(), a_text)
        # The target's record is byte-identical - no mirror was written.
        self.assertEqual(self._person_file(self.B).read_bytes(), b_before)


class AddFamilyRollbackTests(_ServeCase):
    """person.add_family's typed-name path mints the stub, then relates. A
    relate refusal must not leave the fresh stub behind as an orphan - a
    failed combined action may not mutate the archive (P2 codex finding,
    round 1, PR #31)."""

    A = 'P-6f7g8h9jka'   # Warren Calvin Hartley

    def _stub_names(self):
        stubs = self.root / 'people' / 'stubs'
        return {p.name for p in stubs.iterdir()} if stubs.is_dir() else set()

    def test_failed_relate_rolls_the_minted_stub_back(self):
        before = self._stub_names()
        s, d, _h = self.post_run('person.add_family',
                                 {'person_id': self.A, 'relation_type': 'cousin',
                                  'name': 'Orphan Candidate'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertFalse(payload['ok'])
        self.assertEqual(self._stub_names(), before)
        text = ' '.join(m['text'] for m in payload['messages'])
        self.assertIn('rolled back', text)

    def test_successful_mint_and_relate_keeps_the_stub(self):
        before = self._stub_names()
        s, d, _h = self.post_run('person.add_family',
                                 {'person_id': self.A, 'relation_type': 'sibling',
                                  'name': 'Kept Sibling'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'])
        self.assertEqual(len(self._stub_names() - before), 1)


class PickFileTests(_ServeCase):
    """/api/pickfile - only the no-dialog paths (a real dialog would hang a
    headless test run): the one-at-a-time lock refusal, and the CSRF gate."""

    def test_busy_lock_is_a_plain_refusal_not_a_second_dialog(self):
        self.state.pick_lock.acquire()
        try:
            headers = {'Content-Type': 'application/json',
                       'X-FHA-CSRF': self.state.csrf_token}
            s, d, _h = self.req('POST', '/api/pickfile', body='{}', headers=headers)
            self.assertEqual(s, 200)
            payload = json.loads(d)
            self.assertFalse(payload['ok'])
            self.assertIn('already open', payload['messages'][0]['text'])
        finally:
            self.state.pick_lock.release()

    def test_pickfile_requires_csrf(self):
        s, _d, _h = self.req('POST', '/api/pickfile', body='{}',
                             headers={'Content-Type': 'application/json'})
        self.assertEqual(s, 403)


class WhoIsWhoOnThePageTests(_ServeCase):
    """A claim says who is the child and who the parents, from the page: each
    person's part goes to the engine as `--role` does. A claim that needs one
    is refused in the page's own words, with the likeliest parts for the page
    to fill in. The death of someone marked as living is confirmed on the page,
    with a tick box."""

    CERTIFICATE = 's-ha06hegpmx'
    CALVIN, LOUISA, ADA = 'p-fa7541e871', 'p-nf819w33dy', 'p-htyn3mpg9g'    # Ada's parents: accepted
    WARREN, ALEX = 'p-6f7g8h9jka', 'p-0a1b2c3d4e'
    FAMILY = {'child': [ADA], 'parent': [CALVIN, LOUISA]}

    def _mint(self, ctype: str, status: str = 'suggested', **more) -> str:
        result = serve.claim.run_claim_new(
            self.root, source_id=self.CERTIFICATE, claim_type=ctype, value=f'a {ctype} record',
            status=status, confidence='high', **more)
        self.assertTrue(result.ok, [m.text for m in result.messages])
        return result['claim_id']

    def _error(self, payload: dict) -> str:
        return next(m['text'] for m in payload['messages'] if m['level'] == 'error')

    def _refused(self, verb: str, args: dict) -> dict:
        """Preview it, then apply it anyway: refused both times with nothing
        written, and with no command or flag to go and type."""
        before = _tree_hash(self.root)
        for dry_run in (True, False):
            payload = self._payload(verb, args, dry_run)
            self.assertFalse(payload['ok'], payload['messages'])
            text = self._error(payload)
            self.assertNotIn('fha claim', text)
            self.assertNotIn('--', text)
            self.assertNotIn('archive folder', text)
            self.assertNotIn('cannot change who is who', text)
            self.assertNotIn('ask', payload['data'])
        self.assertEqual(_tree_hash(self.root), before)
        return payload

    def _offered(self, payload: dict) -> dict:
        """The parts the page fills in: {word: [p-id, ...]}."""
        self.assertIn('beside each name', self._error(payload))
        return self._map(payload['data']['who_is_who']['roles'])

    @staticmethod
    def _map(lines: list[str]) -> dict:
        return {word: ids.lower().split(',') for word, _, ids in (line.partition(':') for line in lines)}

    @staticmethod
    def _lines(roles: dict) -> list[str]:
        return [f'{word}:{",".join(ids)}' for word, ids in roles.items()]

    def _done(self, verb: str, args: dict) -> dict:
        """Previewed without writing, then applied."""
        before = _tree_hash(self.root)
        preview = self._payload(verb, args, True)
        self.assertTrue(preview['ok'], preview['messages'])
        self.assertEqual(_tree_hash(self.root), before)
        if verb == 'claim.new':
            args = {**args, 'claim_id': preview['data']['claim_id']}
        applied = self._payload(verb, args, False)
        self.assertTrue(applied['ok'], applied['messages'])
        return applied

    def _typed(self, root: Path, echo: str) -> None:
        """The command the page says its button is, typed in a terminal."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = serve.claim._standalone_main(
                [*shlex.split(echo.partition('fha claim ')[2]), '--root', str(root)])
        self.assertEqual(code, 0, out.getvalue())

    def _roles(self, cid: str) -> dict | None:
        roles = self._claim(cid).get('roles')
        return roles and {w: v if isinstance(v, list) else [v] for w, v in roles.items()}

    def _ties(self, root: Path) -> list:
        """Every family tie the archive's records make."""
        index_mod.build_index(root, self.config)
        conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
        try:
            return sorted(conn.execute('SELECT person_id, rel, other_id FROM relationships'), key=str)
        finally:
            conn.close()

    def _new(self, ctype: str, people: list[str], roles: dict | None = None) -> dict:
        args = {'source_id': self.CERTIFICATE, 'claim_type': ctype, 'value': f'a {ctype} record',
                'persons': people}
        return args if roles is None else {**args, 'roles': self._lines(roles)}

    def test_a_birth_with_its_parts_is_what_the_command_records(self):
        # Someone with no parents on record yet, so the ties are new.
        family = {'child': [self.ALEX], 'parent': [self.WARREN, self.LOUISA]}
        twin = self.root.parent / (self.root.name + '-typed')
        shutil.copytree(self.root, twin)
        self.addCleanup(shutil.rmtree, twin, True)
        applied = self._done('claim.new', self._new('birth', [self.ALEX, self.WARREN, self.LOUISA], family))
        self.assertEqual(self._roles(applied['data']['claim_id']), family)
        self.assertIn(f'--role child:{self.ALEX} --role parent:{self.WARREN},{self.LOUISA}', applied['cli_echo'])
        before = self._ties(twin)
        self._typed(twin, applied['cli_echo'])
        self.assertNotEqual(self._ties(twin), before)
        self.assertEqual(self._ties(self.root), self._ties(twin))

    # The kinds "Add a claim" offers: (subtype, the parts it is recorded with).
    @staticmethod
    def _kinds() -> list[tuple[str, tuple[str, ...]]]:
        page = (ROOT / 'tools' / 'templates' / 'workbench' / '_modals.html').read_text(encoding='utf-8')
        return [(word, tuple(needs.split(',')))
                for word, needs in re.findall(r'<option value="([^"]*)" data-wb-needs="([^"]*)"', page)]

    def test_every_kind_of_relationship_is_offered_with_its_parts(self):
        kinds = self._kinds()
        # An employee and an enslaved person are the same ties said from the other side.
        self.assertEqual({w for w, _n in kinds} - {'sibling', 'spouse'},
                         set(serve.claim.RELATIONSHIP_NATURES) - {'employee', 'enslaved-by'})
        for word, needs in kinds:
            if word not in ('sibling', 'spouse'):
                self.assertEqual(set(needs), set(serve.claim.relationship_kind_parts(word)), word)
        self.assertEqual([n for w, n in kinds if w in ('sibling', 'spouse')], [('sibling',), ('spouse',)])

    def test_a_relationship_of_each_kind_is_what_the_command_records(self):
        twin = self.root.parent / (self.root.name + '-typed')
        shutil.copytree(self.root, twin)
        self.addCleanup(shutil.rmtree, twin, True)

        def files(root: Path) -> dict:
            """Every record, with the minted ids (which differ) left out."""
            return {f.relative_to(root).as_posix(): re.sub(r'c-[0-9a-z]{10}', 'c-', f.read_text(encoding='utf-8'))
                    for top in ('people', 'sources') for f in (root / top).rglob('*.md')}

        for word, needs in self._kinds():
            with self.subTest(kind=word, needs=needs):
                roles = ({needs[0]: [self.ALEX], needs[1]: [self.WARREN]} if len(needs) == 2 else
                         {needs[0]: [self.ALEX] if needs == ('member',) else [self.ALEX, self.WARREN]})
                args = self._new('relationship', sorted({p for ids in roles.values() for p in ids}), roles)
                applied = self._done('claim.new', {**args, 'subtype': word})
                # The archive has no word for the kind of a couple or of full sisters.
                self.assertEqual(self._claim(applied['data']['claim_id']).get('subtype'),
                                 None if word in ('sibling', 'spouse') else word)
                self._typed(twin, applied['cli_echo'])
                self.assertEqual(files(self.root), files(twin))

    def test_a_relationship_naming_one_side_says_what_to_add(self):
        for word, roles, said in (
                ('step', {'parent': [self.CALVIN]}, 'names a parent and no child'),
                ('biological', {'child': [self.ADA]}, 'names a child and no parent'),
                ('half', {'sibling': [self.ADA]}, 'one person as brother or sister and nobody beside'),
                ('spouse', {'spouse': [self.ADA]}, 'one person as husband or wife and nobody beside'),
                ('friend', {'friend': [self.ADA]}, 'one person as friend and nobody beside'),
                ('associate', {'associate': [self.ADA]}, 'one person as associate and nobody beside'),
                ('neighbor', {'neighbor': [self.ADA]}, 'one person as neighbor and nobody beside')):
            with self.subTest(word=word, roles=roles):
                people = [p for ids in roles.values() for p in ids]
                payload = self._refused('claim.new', {**self._new('relationship', people, roles), 'subtype': word})
                self.assertIn(said, self._error(payload))
                self.assertRegex(self._error(payload), '[Aa]dd (them|the other person) under People')

    def test_one_side_that_means_something_is_taken_and_said_to_make_no_tie(self):
        for word, part in (('enslaver', 'enslaver'), ('enslaver', 'enslaved'), ('employer', 'employee'),
                           ('employer', 'employer'), ('member-of', 'member')):
            with self.subTest(part):
                args = {**self._new('relationship', [self.CALVIN], {part: [self.CALVIN]}), 'subtype': word}
                ties = self._tie_list('claim.new', args)
                self.assertEqual([(t['tie'], t['record']) for t in ties], [('none', 'unchanged')])
                self.assertTrue(ties[0]['text'].startswith(
                    'No tie is made, because the other side is not named: '), ties)
                # Accepting it would make none either, so a suggested one does not say to wait.
                self.assertEqual(self._tie_list('claim.new', {**args, 'status': 'suggested'}), ties)
                self._done('claim.new', args)

    def test_a_kind_and_parts_that_do_not_agree_are_never_saved(self):
        pair = [self.ADA, self.CALVIN]
        for word, roles in (
                ('step', {'friend': pair}), ('step', {'sibling': [self.ADA, self.CALVIN], 'friend': pair}),
                ('friend', {'child': [self.ADA], 'parent': [self.CALVIN]}),
                ('half', {'child': [self.ADA], 'parent': [self.CALVIN]}),
                ('sibling', {'child': [self.ADA], 'parent': [self.CALVIN]}),
                ('spouse', {'friend': pair}), ('member-of', {'friend': pair}),
                ('employer', {'child': [self.ADA], 'parent': [self.CALVIN]})):
            with self.subTest(word=word, roles=roles):
                payload = self._refused('claim.new', {**self._new('relationship', pair, roles), 'subtype': word})
                self.assertIn('This kind of relationship goes with', self._error(payload))
        payload = self._refused('claim.new', self._new(
            'relationship', pair, {'child': [self.ADA], 'parent': [self.CALVIN]}))
        self.assertIn('What kind of relationship is it?', self._error(payload))

    def test_correcting_to_a_tie_that_needs_its_kind_says_what_to_do(self):
        for part in ('friend', 'associate', 'neighbor', 'member'):
            for status in ('accepted', None):
                with self.subTest(part=part, status=status):
                    cid = self._mint('note', persons=[self.ADA, self.WARREN])
                    args = {'claim_id': cid, 'claim_type': 'relationship',
                            'roles': self._lines({part: [self.ADA, self.WARREN]})}
                    payload = self._refused('claim.review', {**args, **({'status': status} if status else {})})
                    self.assertIn('this page cannot give a kind to a claim that is already here',
                                  self._error(payload))
                    self.assertIn('Add a claim', self._error(payload))

    def test_a_suggested_tie_with_a_name_in_it_waits_to_be_accepted(self):
        cid = self._mint('relationship', subtype='step', roles={'child': [self.ADA], 'parent': [self.WARREN]})
        path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
        text = path.read_bytes().decode('utf-8')
        at = text.lower().index(cid.lower())
        said = re.sub(rf'(child: ).*?{self.ADA}[^\r\n]*', r'\1"[[Ada Jane Hartley]]"', text[at:], count=1)
        self.assertNotEqual(said, text[at:])
        path.write_bytes((text[:at] + said).encode('utf-8'))
        self.assertEqual([t['text'] for t in self._tie_list('claim.review', {'claim_id': cid, 'date': '1901'})],
                         ['No tie is made until this claim is accepted.'])

    def test_accepting_a_friend_claim_with_a_parent_on_it(self):
        cid = self._mint('relationship', subtype='friend',
                         roles={'child': [self.ALEX], 'parent': [self.WARREN]})
        for args in ({'claim_id': cid}, {'claim_ids': [cid]}):
            payload = self._refused('claim.review', {**args, 'status': 'accepted'})
            self.assertIn('This kind of relationship goes with', self._error(payload))

    def test_a_relationship_left_suggested_says_it_makes_no_tie(self):
        for verb, args in (
                ('claim.new', {**self._new('relationship', [self.ADA, self.WARREN], {
                    'child': [self.ADA], 'parent': [self.WARREN]}), 'subtype': 'step', 'status': 'suggested'}),
                ('claim.review', {'claim_id': self._mint('note', persons=[self.ADA, self.WARREN]),
                                  'claim_type': 'relationship', 'roles': self._lines(
                                      {'child': [self.ADA], 'parent': [self.WARREN]})})):
            with self.subTest(verb):
                self.assertEqual([t['text'] for t in self._tie_list(verb, args)],
                                 ['No tie is made until this claim is accepted.'])

    def test_two_people_and_no_parts_are_offered_the_parts_of_the_kind(self):
        for word, parts in (('friend', {'friend'}), ('half', {'sibling'}), ('step', {'child', 'parent'}),
                            ('employer', {'employee', 'employer'})):
            with self.subTest(word):
                payload = self._refused('claim.new', {
                    **self._new('relationship', [self.ADA, self.CALVIN]), 'subtype': word})
                self.assertEqual(set(self._offered(payload)), parts)

    def test_correcting_the_date_of_a_relationship_with_one_side(self):
        cid = self._mint('birth', roles={'parent': [self.CALVIN]})
        path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
        text = path.read_bytes().decode('utf-8')
        at = text.lower().index(cid.lower())
        path.write_bytes((text[:at] + text[at:].replace('type: birth', 'type: relationship', 1)).encode('utf-8'))
        self._done('claim.review', {'claim_id': cid, 'claim_type': 'relationship', 'date': '1901'})
        self.assertEqual(str(self._claim(cid)['date']), '1901')

    CHARLEY = 'p-ajnng40q36'     # his record keeps no list of family ties

    def _tie_list(self, verb: str, args: dict) -> list[dict]:
        """The ties a preview says, with nothing written."""
        before = _tree_hash(self.root)
        payload = self._payload(verb, args, True)
        self.assertTrue(payload['ok'], payload['messages'])
        self.assertEqual(_tree_hash(self.root), before)
        return payload['data']['ties']

    def test_the_preview_says_whose_record_will_list_whom(self):
        ties = self._tie_list('claim.new', self._new('birth', [self.ALEX, self.WARREN, self.LOUISA], {
            'child': [self.ALEX], 'parent': [self.WARREN, self.LOUISA]}))
        self.assertEqual([(t['people'][0].lower(), t['people'][1].lower(), t['tie']) for t in ties], [
            (self.ALEX, self.WARREN, 'parent'), (self.ALEX, self.LOUISA, 'parent'),
            (self.WARREN, self.ALEX, 'child'), (self.LOUISA, self.ALEX, 'child')])
        for t in ties:
            self.assertEqual(t['record'], 'will-list')
            self.assertRegex(t['text'], r"^.+'s record will list .+ as (his|her|their) \w+\.$")

        applied = self._done('claim.new', self._new('birth', [self.ALEX, self.WARREN, self.LOUISA], {
            'child': [self.ALEX], 'parent': [self.WARREN, self.LOUISA]}))
        self.assertEqual({p.lower() for p in applied['data']['relationships_updated']},
                         {t['people'][0].lower() for t in ties})

    def test_the_words_are_those_of_the_kind_and_the_person(self):
        def said(word: str, roles: dict) -> list[str]:
            return [t['text'] for t in self._tie_list('claim.new', {
                **self._new('relationship', [p for ids in roles.values() for p in ids], roles),
                'subtype': word})]
        self.assertIn("Ada Jane Hartley's record will list Warren Calvin Hartley as her stepfather.",
                      said('step', {'child': [self.ADA], 'parent': [self.WARREN]}))
        self.assertTrue(any('(donor sperm)' in s
                            for s in said('donor-sperm', {'child': [self.ADA], 'parent': [self.WARREN]})))
        self.assertIn('By this claim, Ada Jane Hartley and Warren Calvin Hartley are friends.',
                      said('friend', {'friend': [self.ADA, self.WARREN]})[0])
        self.assertIn('are half-siblings.', said('half', {'sibling': [self.ADA, self.WARREN]})[0])
        self.assertIn("Ada Jane Hartley's record will list Louisa",
                      said('social', {'child': [self.ADA], 'parent': [self.LOUISA]})[0])
        self.assertIn('as her mother by upbringing.',
                      said('social', {'child': [self.ADA], 'parent': [self.LOUISA]})[0])
        self.assertIn('By this claim, Ada Jane Hartley was enslaved by Warren Calvin Hartley.',
                      said('enslaver', {'enslaved': [self.ADA], 'enslaver': [self.WARREN]})[0])
        self.assertIn('By this claim, Ada Jane Hartley worked for Warren Calvin Hartley.',
                      said('employer', {'employee': [self.ADA], 'employer': [self.WARREN]})[0])

    def test_a_record_with_no_list_is_said_to_stay_unchanged(self):
        ties = self._tie_list('claim.new', self._new('marriage', [self.LOUISA, self.CHARLEY]))
        by = {t['people'][0].lower(): t for t in ties}
        self.assertEqual({p: t['record'] for p, t in by.items()},
                         {self.LOUISA: 'will-list', self.CHARLEY: 'unchanged'})
        self.assertIn('keeps no list of family ties, so it stays unchanged', by[self.CHARLEY]['text'])

    def test_correcting_an_accepted_birth_says_who_comes_off_and_who_goes_on(self):
        cid = self._mint('birth', 'accepted', roles={'child': [self.ALEX], 'parent': [self.WARREN]})
        ties = self._tie_list('claim.review', {
            'claim_id': cid, 'persons': [self.ALEX, self.LOUISA],
            'roles': self._lines({'child': [self.ALEX], 'parent': [self.LOUISA]})})
        states = {(t['people'][0].lower(), t['people'][1].lower()): t['record'] for t in ties}
        self.assertEqual(states, {(self.ALEX, self.WARREN): 'no-longer-lists', (self.WARREN, self.ALEX): 'no-longer-lists',
                                  (self.ALEX, self.LOUISA): 'will-list', (self.LOUISA, self.ALEX): 'will-list'})

    def test_accepting_a_claim_says_its_ties(self):
        cid = self._mint('birth', roles={'child': [self.ALEX], 'parent': [self.WARREN]})
        ties = self._tie_list('claim.review', {'claim_id': cid, 'status': 'accepted'})
        self.assertEqual([t['record'] for t in ties], ['will-list'] * 2)

    def test_the_two_people_on_a_marriage_need_no_part(self):
        applied = self._done('claim.new', self._new('marriage', [self.CALVIN, self.LOUISA]))
        self.assertEqual(self._roles(applied['data']['claim_id']), {'spouse': [self.CALVIN, self.LOUISA]})
        self.assertNotIn('--role', applied['cli_echo'])

    def test_a_marriage_of_a_father_and_his_daughter_asks(self):
        args = self._new('marriage', [self.ADA, self.CALVIN])
        payload = self._refused('claim.new', args)
        self.assertEqual(self._offered(payload), {'spouse': [self.ADA], 'parent': [self.CALVIN]})
        self.assertIn('choose "husband or wife" for both', self._error(payload))
        for roles in (self._offered(payload), {'spouse': [self.ADA, self.CALVIN]}):
            with self.subTest(roles):
                applied = self._done('claim.new', {**args, 'roles': self._lines(roles)})
                self.assertEqual(self._roles(applied['data']['claim_id']), roles)

    def test_accepting_a_claim_that_does_not_say(self):
        cid = self._mint('birth', persons=[self.ADA, self.CALVIN, self.LOUISA])
        args = {'claim_id': cid, 'status': 'accepted'}
        payload = self._refused('claim.review', args)
        self.assertEqual(payload['data']['who_is_who']['claim_id'].lower(), cid.lower())
        self.assertEqual(self._offered(payload), self.FAMILY)
        applied = self._done('claim.review', {**args, 'roles': payload['data']['who_is_who']['roles']})
        self.assertEqual(self._roles(cid), self.FAMILY)
        self.assertIn('--role', applied['cli_echo'])

    def test_a_batch_says_which_claim_it_stopped_at(self):
        fine = self._mint('occupation', persons=[self.CALVIN])
        for ctype, people in (('birth', [self.ADA, self.CALVIN, self.LOUISA]),
                              ('marriage', [self.ADA, self.CALVIN])):
            with self.subTest(ctype):
                cid = self._mint('residence', persons=people)
                path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
                head, mark, claim_text = path.read_text(encoding='utf-8').rpartition('type: residence')
                self.assertTrue(mark)
                path.write_text(f'{head}type: {ctype}{claim_text}', encoding='utf-8', newline='\n')
                payload = self._refused('claim.review', {'claim_ids': [cid, fine], 'status': 'accepted'})
                self.assertIn(cid.lower(), self._error(payload).lower())
                self.assertEqual(payload['data']['who_is_who']['claim_id'].lower(), cid.lower())

    def test_correcting_something_else_keeps_the_parts(self):
        cid = self._mint('birth', 'accepted', roles=self.FAMILY)
        self._done('claim.review', {'claim_id': cid, 'value': 'Ada was born at home'})
        self.assertEqual(self._roles(cid), self.FAMILY)

    def test_the_form_opens_with_the_parts_the_claim_has(self):
        cid = self._mint('birth', roles=self.FAMILY)
        index_mod.build_index(self.root, self.config)
        for page in ('/review', f'/sources/{self.CERTIFICATE}.html'):
            with self.subTest(page):
                _s, d, _h = self.req('GET', page)
                html = d.decode('utf-8') if isinstance(d, bytes) else d
                tag = next(t for t in re.findall(r'<(?:a|button)\b[^>]*data-wb-open="tpl-claim-edit"[^>]*>', html)
                           if cid.lower() in t.lower())
                prefill = json.loads(re.search(r"data-wb-prefill='([^']*)'", tag).group(1))
                self.assertEqual(self._map(prefill['roles']), self.FAMILY)

    def test_putting_one_person_in_place_of_another_asks(self):
        cid = self._mint('birth', 'accepted', roles=self.FAMILY)
        payload = self._refused('claim.review', {
            'claim_id': cid, 'persons': [self.ADA, self.LOUISA, self.WARREN]})
        self.assertEqual(self._offered(payload), {'child': [self.ADA], 'parent': [self.WARREN, self.LOUISA]})

    def test_taking_somebody_off_with_their_part(self):
        cid = self._mint('birth', 'accepted', roles=self.FAMILY)
        left = {'child': [self.ADA], 'parent': [self.LOUISA]}
        self._done('claim.review', {'claim_id': cid, 'persons': [self.ADA, self.LOUISA],
                                    'roles': self._lines(left)})
        self.assertEqual(self._roles(cid), left)

    def test_a_batch_writes_what_came_before_the_claim_it_stopped_at(self):
        fine = self._mint('occupation', persons=[self.CALVIN])
        cid = self._mint('birth', persons=[self.ADA, self.CALVIN, self.LOUISA])
        after = self._mint('residence', persons=[self.CALVIN])
        payload = self._payload('claim.review', {'claim_ids': [fine, cid, after], 'status': 'accepted'}, False)
        self.assertFalse(payload['ok'])
        self.assertEqual([self._claim(c)['status'] for c in (fine, cid, after)],
                         ['accepted', 'suggested', 'suggested'])
        self.assertEqual([c.lower() for c in payload['data']['applied']], [fine.lower()])
        self.assertEqual(payload['data']['who_is_who']['claim_id'].lower(), cid.lower())
        self.assertIn(cid.lower(), self._error(payload).lower())
        said = ' '.join(m['text'] for m in payload['messages']).lower()
        self.assertIn(fine.lower(), said)
        self.assertIn(after.lower(), said)

    def test_a_birth_without_its_child_says_to_add_the_child(self):
        cid = self._mint('birth', roles={'parent': [self.CALVIN, self.LOUISA]})
        text = self._error(self._refused('claim.review', {'claim_id': cid, 'status': 'accepted'}))
        self.assertIn('If the child is not on this claim yet, add them under People', text)
        self.assertNotIn('filled in', text)

    def test_parts_as_the_form_opened_with_leave_the_claim_alone(self):
        cid = self._mint('birth', roles=self.FAMILY)
        before = self._claim(cid)['roles']
        applied = self._done('claim.review', {
            'claim_id': cid, 'value': 'Ada was born at home', 'roles': self._lines(self.FAMILY),
            'roles_as_opened': True})
        self.assertNotIn('--role', applied['cli_echo'])
        self.assertEqual(self._claim(cid)['roles'], before)

    def _child_by_name(self, cid: str) -> list[str]:
        """The claim's child given as he typed it, by name. Its roles lines."""
        path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
        head, tail = path.read_text(encoding='utf-8').rsplit('child:', 1)
        path.write_text(head + 'child: "[[Ada Jane Hartley]]"\n' + tail.partition('\n')[2],
                        encoding='utf-8', newline='\n')
        return self._role_lines(cid)

    def _role_lines(self, cid: str) -> list[str]:
        text = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md')).read_text(encoding='utf-8')
        block = next(b for b in re.split(r'(?m)^(?=- )', text) if cid.lower() in b.lower())
        return re.search(r'(?m)^  roles:.*\n(?:   .*\n)*', block).group(0).splitlines()

    def test_correcting_the_date_leaves_a_name_he_typed(self):
        cid = self._mint('birth', 'accepted', roles=self.FAMILY)
        typed = self._child_by_name(cid)
        self.assertIn('[[Ada Jane Hartley]]', ' '.join(typed))
        applied = self._done('claim.review', {
            'claim_id': cid, 'claim_type': 'birth', 'value': 'a birth record', 'date': '1904',
            'persons': [self.ADA, self.CALVIN, self.LOUISA], 'roles': self._lines(self.FAMILY),
            'roles_as_opened': True})
        self.assertEqual(str(self._claim(cid)['date']), '1904')
        self.assertEqual(self._role_lines(cid), typed)
        self.assertNotIn('--role', applied['cli_echo'])

    def test_a_name_becomes_a_link_only_to_accept_and_the_preview_says_so(self):
        cid = self._mint('birth', roles=self.FAMILY)
        self._child_by_name(cid)
        args = {'claim_id': cid, 'status': 'accepted', 'persons': [self.ADA, self.CALVIN, self.LOUISA],
                'roles': self._lines(self.FAMILY), 'roles_as_opened': True}
        said = [m['text'] for m in self._payload('claim.review', args, True)['messages'] if m['level'] == 'warning']
        self.assertTrue(any('Ada Jane Hartley' in t and 'link to their record' in t for t in said), said)
        applied = self._done('claim.review', args)
        self.assertEqual(self._roles(cid), self.FAMILY)
        self.assertIn('--role', applied['cli_echo'])

    def test_taking_the_last_part_off_says_where_it_can_be_done(self):
        cid = self._mint('census', roles={'head': [self.CALVIN], 'witness': [self.WARREN]})
        text = self._error(self._refused('claim.review', {
            'claim_id': cid, 'persons': [self.WARREN], 'roles': []}))
        path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
        self.assertIn(path.relative_to(self.root).as_posix(), text)
        self.assertIn('delete the roles: lines', text)
        self.assertIn('this page has no way', text)
        self.assertIn('such as lodger', text)
        self.assertNotIn('cannot be recorded', text)

    def test_a_birth_with_no_parts_is_told_to_choose_them(self):
        cid = self._mint('birth', roles=self.FAMILY)
        text = self._error(self._refused('claim.review', {
            'claim_id': cid, 'persons': [self.ADA, self.CALVIN], 'roles': []}))
        self.assertIn('has to say who is who', text)
        self.assertNotIn('delete', text)

    def test_a_name_he_took_off_is_not_said_to_become_a_link(self):
        cid = self._mint('birth', roles=self.FAMILY)
        self._child_by_name(cid)
        payload = self._payload('claim.review', {
            'claim_id': cid, 'persons': [self.CALVIN, self.LOUISA],
            'roles': [f'parent:{self.CALVIN},{self.LOUISA}']}, True)
        self.assertTrue(payload['ok'], payload['messages'])
        self.assertNotIn('link to their record', ' '.join(m['text'] for m in payload['messages']))

    def test_edit_beside_each_marriage_opens_with_that_marriage(self):
        index_mod.build_index(self.root, self.config)
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            on: dict[str, list[str]] = {}
            for cid, pid in conn.execute('SELECT claim_id, person_id FROM claim_persons ORDER BY position'):
                on.setdefault(cid.lower(), []).append(pid.lower())
        finally:
            conn.close()
        # Calvin, Louisa, Ida Castle, Mary Ann Penrose and Susan Lindqvist married more than once.
        for person, marriages in ((self.CALVIN, 2), (self.LOUISA, 2), ('p-agg57k0gwy', 2),
                                  ('p-8p7fdc9h7j', 2), ('p-f6atty1zaf', 3)):
            with self.subTest(person):
                _s, d, _h = self.req('GET', f'/persons/{person}.html')
                opened = {}
                for tag in re.findall(r'<a [^>]*data-wb-open="tpl-claim-edit"[^>]*>', d.decode('utf-8')):
                    args, prefill = (json.loads(re.search(f"data-wb-{k}='([^']*)'", tag).group(1))
                                     for k in ('args', 'prefill'))
                    if prefill['claim_type'] == 'marriage':
                        opened[args['claim_id'].lower()] = prefill['persons'].lower().split(',')
                self.assertEqual(len(opened), marriages)
                self.assertEqual(opened, {cid: on[cid] for cid in opened})

    def test_a_part_that_cannot_be_kept_is_refused_in_page_words(self):
        people = [self.ADA, self.CALVIN]
        for roles, said in (
                ({'child': [self.ADA], '2nd!': [self.CALVIN]}, 'cannot be written as a part'),
                ({'child': [self.ADA], 'parents': [self.CALVIN]}, 'Choose "parent" from the list'),
                ({'child': [self.ADA], self.WARREN: [self.CALVIN]}, 'is the code of a record, not a part'),
                ({'child': [self.ADA], self.WARREN.replace('-', '_'): [self.CALVIN]}, 'is the code of a record'),
                ({}, 'Choose at least one')):
            with self.subTest(roles):
                payload = self._refused('claim.new', self._new('birth', people, roles))
                self.assertIn(said, self._error(payload))
                self.assertIn('Nothing was changed', self._error(payload))

    def _payload(self, verb: str, args: dict, dry_run: bool) -> dict:
        _s, d, _h = self.post_run(verb, args, dry_run)
        return json.loads(d)

    def _living(self, pid: str) -> str:
        path = next((self.root / 'people').rglob(f'*{pid}.md'))
        return str(read_record(path)['meta']['living']).lower()

    def _asks_for_the_tick(self, verb: str, args: dict) -> None:
        """Refused without the tick, preview and apply alike, with nothing
        written and no command to go and type."""
        before = _tree_hash(self.root)
        for dry_run in (True, False):
            payload = self._payload(verb, args, dry_run)
            self.assertFalse(payload['ok'], payload['messages'])
            self.assertTrue(payload['data'].get('confirm_deceased_offer'), payload['data'])
            text = next(m['text'] for m in payload['messages'] if m['level'] == 'error')
            self.assertIn('marked as living', text)
            self.assertIn('tick "Yes, this is their death"', text)
            self.assertNotIn('fha claim', text)
            self.assertNotIn('--', text)
            self.assertNotIn('--confirm-deceased', payload['cli_echo'])
        self.assertEqual(_tree_hash(self.root), before)

    def _ticked(self, verb: str, args: dict) -> dict:
        """The tick previews without writing, then writes and marks them."""
        args = {**args, 'confirm_deceased': True}
        before = _tree_hash(self.root)
        preview = self._payload(verb, args, True)
        self.assertTrue(preview['ok'], preview['messages'])
        self.assertIn('--confirm-deceased', preview['cli_echo'])
        self.assertEqual(_tree_hash(self.root), before)
        if preview['data'].get('claim_id'):
            args['claim_id'] = preview['data']['claim_id']
        applied = self._payload(verb, args, False)
        self.assertTrue(applied['ok'], applied['messages'])
        self.assertIn('--confirm-deceased', applied['cli_echo'])
        self.assertEqual(self._living(self.ALEX), 'false')
        return applied

    def _claim(self, cid: str) -> dict:
        path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
        return next(c for c in read_record(path)['claims'] if str(c['id']).lower() == cid.lower())

    def test_the_death_of_someone_marked_as_living(self):
        serve.person.run_set_living(self.root, self.ALEX, 'true')
        cid = self._mint('death', persons=[self.ALEX])
        args = {'claim_id': cid, 'status': 'accepted'}
        self._asks_for_the_tick('claim.review', args)
        self._ticked('claim.review', args)
        self.assertEqual(self._claim(cid)['status'], 'accepted')

    def test_adding_the_death_of_someone_marked_as_living(self):
        serve.person.run_set_living(self.root, self.ALEX, 'true')
        args = {'source_id': self.CERTIFICATE, 'claim_type': 'death', 'value': 'Alex died',
                'persons': [self.ALEX]}
        self._asks_for_the_tick('claim.new', args)
        applied = self._ticked('claim.new', args)
        self.assertEqual(self._claim(applied['data']['claim_id'])['status'], 'accepted')

    def test_correcting_an_accepted_death_onto_someone_living_offers_the_tick(self):
        serve.person.run_set_living(self.root, self.ALEX, 'true')
        cid = self._mint('death', 'accepted', persons=[self.CALVIN])
        args = {'claim_id': cid, 'persons': [self.ALEX]}
        self._asks_for_the_tick('claim.review', args)
        self._ticked('claim.review', args)

    def test_who_died_comes_before_the_tick(self):
        # The claim does not name him as the one who died, so a yes is not
        # enough: the page asks for that part, and then for the tick.
        serve.person.run_set_living(self.root, self.ALEX, 'true')
        cid = self._mint('death', roles={'subject': [self.ALEX]})
        args = {'claim_id': cid, 'status': 'accepted'}
        payload = self._refused('claim.review', args)
        self.assertFalse(payload['data'].get('confirm_deceased_offer'))
        self.assertIn(self.ALEX, self._offered(payload)['deceased'])
        args['roles'] = payload['data']['who_is_who']['roles']
        self._asks_for_the_tick('claim.review', args)
        self._ticked('claim.review', args)


@unittest.skipUnless(site_indexes.CHROME, 'Chrome is not installed')
class DeathTickBoxInTheBrowserTests(_ServeCase):
    """Accept as-is on the Review page, for the death of someone marked as
    living: a tick box appears, and ticking it is what lets Apply write."""

    CERTIFICATE, ALEX = WhoIsWhoOnThePageTests.CERTIFICATE, WhoIsWhoOnThePageTests.ALEX
    BOX = "document.querySelector('.wb-modal [data-wb-confirm-death]')"
    APPLY = "document.querySelector('.wb-modal [data-wb-apply-run]')"

    def _open(self, button: str, **wanted) -> tuple[Cdp, str]:
        """A suggested death of a living person, and the Review page's button
        for it, clicked. The browser, and the records as they were."""
        serve.person.run_set_living(self.root, self.ALEX, 'true')
        cid = serve.claim.run_claim_new(
            self.root, source_id=self.CERTIFICATE, claim_type='death', value='Alex died',
            status='suggested', confidence='high', persons=[self.ALEX])['claim_id']
        index_mod.build_index(self.root, self.config)
        before = _tree_hash(self.root / 'sources')
        c = Cdp(site_indexes.CHROME, 1280, 900, shared=True)
        self.addCleanup(c.close)
        c.open(f'http://127.0.0.1:{self.port}/review')
        found = (f"Array.prototype.find.call(document.querySelectorAll('{button}'),"
                 " function (b) { var a = JSON.parse(b.getAttribute('data-wb-args'));"
                 f" return a.claim_id.toLowerCase() === '{cid.lower()}'"
                 + ''.join(f" && a.{k} === '{v}'" for k, v in wanted.items()) + '; })')
        c.wait_for(f'!!({found})', 30, 'the button')
        c.value(f'({found}).click(); true')
        return c, before

    def test_back_and_a_new_preview_starts_unticked(self):
        c, before = self._open('[data-wb-open="tpl-claim-edit"]')
        preview = "document.querySelector('.wb-modal [data-wb-preview]').click(); true"
        c.value(preview)
        c.wait_for(f'!!{self.BOX}', 30, 'the tick box')
        c.value(f'{self.BOX}.click(); true')
        c.wait_for(f'!!{self.APPLY} && !{self.APPLY}.disabled', 30, 'a preview that can be applied')
        c.value("document.querySelector('.wb-modal [data-wb-back]').click(); true")
        c.value(preview)
        c.wait_for(f'!{self.APPLY} && !!{self.BOX} && !{self.BOX}.checked', 30, 'the refusal again')
        self.assertEqual(_tree_hash(self.root / 'sources'), before)

    def test_tick_then_apply(self):
        c, before = self._open('[data-wb-direct][data-wb-args]', status='accepted')

        c.wait_for(f'!!{self.BOX}', 30, 'the tick box')
        self.assertFalse(c.value(f'{self.BOX}.checked'))
        self.assertFalse(c.value(f'!!{self.APPLY}'))
        self.assertIn('Yes, this is their death', c.value(f'{self.BOX}.closest("label").textContent'))

        c.value(f'{self.BOX}.click(); true')
        c.wait_for(f'!!{self.APPLY} && !{self.APPLY}.disabled', 30, 'a preview that can be applied')
        self.assertTrue(c.value(f'{self.BOX}.checked'))

        c.value(f'{self.BOX}.click(); true')     # taken back: nothing to apply again
        c.wait_for(f'!{self.APPLY} && !!{self.BOX} && !{self.BOX}.checked', 30, 'the refusal')
        self.assertEqual(_tree_hash(self.root / 'sources'), before)

        c.value(f'{self.BOX}.click(); true')
        c.wait_for(f'!!{self.APPLY} && !{self.APPLY}.disabled', 30, 'a preview that can be applied')
        # While Apply is saving the box is grey, and a change of it asks
        # nothing: it could no longer take the yes back.
        held = c.value(f'{self.APPLY}.click(); var box = {self.BOX}, grey = box.disabled; '
                       'box.checked = false; box.dispatchEvent(new Event("change", {bubbles: true})); grey')
        self.assertTrue(held)
        c.wait_for("/Applied/.test((document.querySelector('.wb-modal .wb-step-dynamic .wb-kicker')"
                   " || {}).textContent)", 60, 'the answer to Apply')
        deadline = time.monotonic() + 60
        while _tree_hash(self.root / 'sources') == before and time.monotonic() < deadline:
            time.sleep(0.1)
        path = next((self.root / 'people').rglob(f'*{self.ALEX}.md'))
        while str(read_record(path)['meta']['living']).lower() != 'false' and time.monotonic() < deadline:
            time.sleep(0.1)
            path = next((self.root / 'people').rglob(f'*{self.ALEX}.md'))
        self.assertEqual(str(read_record(path)['meta']['living']).lower(), 'false')


@unittest.skipUnless(site_indexes.CHROME, 'Chrome is not installed')
class ChoosingPartsInTheBrowserTests(_ServeCase):
    """Beside each person on a claim the page has a list of the parts they can
    have had. What he chooses there, and nothing else, is what is written."""

    CERTIFICATE = WhoIsWhoOnThePageTests.CERTIFICATE
    CALVIN, LOUISA, ADA = (WhoIsWhoOnThePageTests.CALVIN, WhoIsWhoOnThePageTests.LOUISA,
                           WhoIsWhoOnThePageTests.ADA)
    WARREN, FAMILY = WhoIsWhoOnThePageTests.WARREN, WhoIsWhoOnThePageTests.FAMILY
    APPLY = "document.querySelector('.wb-modal [data-wb-apply-run]')"
    STEP = "document.querySelector('.wb-modal .wb-step-dynamic')"
    SENT = """(function () { window.sent = []; var real = window.fetch; window.fetch = function (u, o) {
        if (u === '/api/run') window.sent.push(JSON.parse(o.body)); return real.apply(this, arguments); }; })(); true"""

    def _mint(self, ctype: str, status: str = 'suggested', **more) -> str:
        return serve.claim.run_claim_new(
            self.root, source_id=self.CERTIFICATE, claim_type=ctype, value=f'a {ctype} record',
            status=status, confidence='high', **more)['claim_id']

    def _page(self, path: str) -> Cdp:
        index_mod.build_index(self.root, self.config)
        c = Cdp(site_indexes.CHROME, 1280, 900, shared=True)
        self.addCleanup(c.close)
        c.open(f'http://127.0.0.1:{self.port}{path}')
        c.value(self.SENT)
        return c

    def _click(self, c: Cdp, opens: str, cid: str = '', extra: str = '') -> None:
        found = (f"Array.prototype.find.call(document.querySelectorAll('[data-wb-open=\"{opens}\"]{extra}'),"
                 f" function (b) {{ return (b.getAttribute('data-wb-args') || '').toLowerCase()"
                 f".indexOf('{cid.lower()}') >= 0; }})")
        c.wait_for(f'!!({found})', 30, 'the button')
        c.value(f'({found}).click(); true')

    def _row(self, pid: str) -> str:
        return f"document.querySelector('.wb-modal .wb-part-row[data-pid=\"{pid}\"]')"

    def _chosen(self, c: Cdp) -> dict:
        return json.loads(c.value(
            "JSON.stringify(Array.prototype.reduce.call(document.querySelectorAll('.wb-modal .wb-part-row'),"
            " function (all, r) { all[r.getAttribute('data-pid')] = Array.prototype.map.call("
            "r.querySelectorAll('[data-wb-part]'), function (s) { return s.value; }); return all; }, {}))"))

    def _choose(self, c: Cdp, pid: str, part: str, nth: int = 0) -> None:
        c.value(f"(function () {{ var s = {self._row(pid)}.querySelectorAll('[data-wb-part]')[{nth}];"
                f" s.value = '{part}'; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})(); true")

    def _set(self, c: Cdp, name: str, value: str, event: str = 'change') -> None:
        c.value(f"(function () {{ var f = document.querySelector('.wb-modal [name=\"{name}\"]');"
                f" f.value = '{value}'; f.dispatchEvent(new Event('{event}', {{bubbles: true}})); }})(); true")

    def _preview(self, c: Cdp) -> dict:
        """What the page sent for a new preview."""
        c.value("window.sent = []; document.querySelector('.wb-modal [data-wb-preview]').click(); true")
        c.wait_for("window.sent.length > 0 && !document.querySelector('.wb-modal')._busy", 30, 'the answer')
        return json.loads(c.value('JSON.stringify(window.sent[0].args)'))

    def _apply(self, c: Cdp) -> None:
        c.wait_for(f'!!{self.APPLY} && !{self.APPLY}.disabled', 30, 'a preview that can be applied')
        c.value(f'{self.APPLY}.click(); true')
        # The page then loads itself again (a warning holds that back). The
        # server is still at work in the archive until it has.
        c.wait_for(f"document.readyState === 'complete' && (!document.querySelector('.wb-modal') || (!!{self.STEP}"
                   f" && /Applied/.test({self.STEP}.textContent) && !!{self.STEP}.querySelector('.wb-warn-callout')))",
                   60, 'the page after Apply')

    def _claims(self) -> list[dict]:
        return read_record(next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md')))['claims']

    def _roles(self, claim: dict) -> dict:
        return {w: v if isinstance(v, list) else [v] for w, v in claim['roles'].items()}

    def test_adding_a_birth_with_its_child_and_parents(self):
        c = self._page(f'/sources/{self.CERTIFICATE}.html')
        self._click(c, 'tpl-add-claim')
        self._set(c, 'claim_type', 'birth')
        self._set(c, 'value', 'Ada was born')
        self._set(c, 'persons', f'{self.ADA},{self.CALVIN},{self.LOUISA}', 'input')
        c.wait_for(f'!!{self._row(self.LOUISA)}', 30, 'a list for each person')
        c.wait_for(f"/Ada/.test({self._row(self.ADA)}.textContent)", 30, 'the name')
        words = json.loads(c.value(f"JSON.stringify(Array.prototype.map.call({self._row(self.ADA)}"
                                   ".querySelectorAll('option'), function (o) { return o.textContent; }))"))
        self.assertEqual(words[:3], ['(no part chosen)', 'child', 'parent'])
        self.assertIn('husband or wife', words)
        self._set(c, 'claim_type', 'death')
        self.assertEqual(c.value(f"{self._row(self.ADA)}.querySelectorAll('option')[1].textContent"),
                         'the one who died')
        self._set(c, 'claim_type', 'birth')
        self._choose(c, self.ADA, 'child')
        self._choose(c, self.CALVIN, 'parent')
        self._choose(c, self.LOUISA, 'parent')
        c.value(f"{self._row(self.LOUISA)}.querySelector('[data-wb-more-parts]').click(); true")
        self._choose(c, self.LOUISA, 'informant', 1)
        before = len(self._claims())
        args = self._preview(c)
        self.assertEqual(args['roles'], [f'child:{self.ADA}', f'parent:{self.CALVIN},{self.LOUISA}',
                                         f'informant:{self.LOUISA}'])
        self.assertEqual(len(self._claims()), before)
        self._apply(c)
        self.assertEqual(self._roles(self._claims()[-1]), {**self.FAMILY, 'informant': [self.LOUISA]})

    TIES = "document.querySelector('.wb-modal .wb-ties')"

    def _shown_ties(self, c: Cdp) -> list[str]:
        """The ties in the open part of the preview, not folded away."""
        c.wait_for(f'!!{self.TIES}', 30, 'the ties')
        self.assertFalse(c.value(f"!!{self.TIES}.closest('details')"))
        self.assertGreater(c.value(f'{self.TIES}.offsetHeight'), 0)
        return json.loads(c.value(f"JSON.stringify(Array.prototype.map.call({self.TIES}.querySelectorAll('li'),"
                                  " function (l) { return l.textContent; }))"))

    def _kind(self, c: Cdp, words: str) -> None:
        c.value("(function () { var s = document.querySelector('.wb-modal select[name=\"subtype\"]');"
                " s.selectedIndex = Array.prototype.findIndex.call(s.options, function (o) {"
                f" return o.textContent.trim() === '{words}'; }});"
                " s.dispatchEvent(new Event('change', {bubbles: true})); })(); true")

    def test_adding_a_relationship_shows_its_ties_and_writes_it(self):
        c = self._page(f'/sources/{self.CERTIFICATE}.html')
        self._click(c, 'tpl-add-claim')
        shown = "!document.querySelector('.wb-modal select[name=\"subtype\"]').closest('.wb-field').hidden"
        self.assertFalse(c.value(shown))
        self._set(c, 'claim_type', 'relationship')
        self.assertTrue(c.value(shown))
        self._set(c, 'value', 'Warren was her stepfather')
        self._set(c, 'persons', f'{self.ADA},{self.WARREN}', 'input')
        c.wait_for(f'!!{self._row(self.WARREN)}', 30, 'a list for each person')
        # With no kind chosen, Preview asks for it and sends nothing.
        c.value("window.sent = []; document.querySelector('.wb-modal [data-wb-preview]').click(); true")
        self.assertIn('What kind of relationship', self._asked(c))
        self.assertEqual(c.value('window.sent.length'), 0)
        # Friends all have the one part, so it is filled in, and goes with the kind.
        self._kind(c, 'friends')
        self.assertEqual(self._chosen(c), {self.ADA: ['friend'], self.WARREN: ['friend']})
        self._kind(c, 'step-parent and stepchild')
        self.assertEqual(self._chosen(c), {self.ADA: [''], self.WARREN: ['']})
        self._choose(c, self.ADA, 'child')
        self._choose(c, self.WARREN, 'parent')
        # A part he chose goes too when the new kind has no such part.
        self._kind(c, 'friends')
        self.assertEqual(self._chosen(c), {self.ADA: ['friend'], self.WARREN: ['friend']})
        self._kind(c, 'adoptive parent and child')
        self._choose(c, self.ADA, 'child')
        self._choose(c, self.WARREN, 'parent')
        self._kind(c, 'step-parent and stepchild')
        self.assertEqual(self._chosen(c), {self.ADA: ['child'], self.WARREN: ['parent']})
        before = len(self._claims())
        args = self._preview(c)
        self.assertEqual((args['subtype'], args['roles']), ('step', [f'child:{self.ADA}', f'parent:{self.WARREN}']))
        self.assertIn("Ada Jane Hartley's record will list Warren Calvin Hartley as her stepfather.", self._shown_ties(c))
        self.assertEqual(len(self._claims()), before)
        self._apply(c)
        claim = self._claims()[-1]
        self.assertEqual((claim['type'], claim['subtype'], self._roles(claim)),
                         ('relationship', 'step', {'child': [self.ADA], 'parent': [self.WARREN]}))

    def test_the_kind_is_not_sent_with_another_type(self):
        c = self._page(f'/sources/{self.CERTIFICATE}.html')
        self._click(c, 'tpl-add-claim')
        self._set(c, 'claim_type', 'relationship')
        self._set(c, 'value', 'A wedding')
        self._set(c, 'persons', f'{self.CALVIN},{self.LOUISA}', 'input')
        c.wait_for(f'!!{self._row(self.LOUISA)}', 30, 'a list for each person')
        self._kind(c, 'friends')
        self._set(c, 'claim_type', 'marriage')
        args = self._preview(c)
        self.assertNotIn('subtype', args)
        self.assertNotIn('friend', json.dumps(args.get('roles', [])))
        self.assertEqual(len(self._shown_ties(c)), 2)

    def test_the_ties_of_a_birth_with_two_parents_stand_open(self):
        c = self._page(f'/sources/{self.CERTIFICATE}.html')
        self._click(c, 'tpl-add-claim')
        self._set(c, 'claim_type', 'birth')
        self._set(c, 'value', 'A birth')
        alex = WhoIsWhoOnThePageTests.ALEX
        self._set(c, 'persons', f'{alex},{self.WARREN},{self.LOUISA}', 'input')
        c.wait_for(f'!!{self._row(self.LOUISA)}', 30, 'a list for each person')
        for pid, part in ((alex, 'child'), (self.WARREN, 'parent'), (self.LOUISA, 'parent')):
            self._choose(c, pid, part)
        self._preview(c)
        ties = self._shown_ties(c)
        self.assertEqual(len(ties), 4)
        self.assertTrue(all('record will list' in said for said in ties), ties)

    def test_a_marriage_added_as_a_timeline_event_shows_its_ties(self):
        c = self._page(f'/persons/{self.LOUISA}.html')
        self._click(c, 'tpl-add-event')
        self._set(c, 'source_pick', '__other__')
        self._set(c, 'source_manual', self.CERTIFICATE)
        self._set(c, 'claim_type', 'marriage')
        self._set(c, 'value', 'A wedding')
        self._set(c, 'persons', f'{self.LOUISA},{WhoIsWhoOnThePageTests.CHARLEY}', 'input')
        c.wait_for(f'!!{self._row(self.LOUISA)}', 30, 'a list for each person')
        self._preview(c)
        ties = self._shown_ties(c)
        self.assertEqual(len(ties), 2)
        self.assertTrue(any('stays unchanged' in said for said in ties), ties)

    def test_correcting_a_claim_to_a_relationship(self):
        cid = self._mint('note', persons=[self.ADA, self.WARREN])
        c = self._page('/review')
        self._click(c, 'tpl-claim-edit', cid)
        self._set(c, 'claim_type', 'relationship')
        self.assertIn('cannot change what kind', c.value(
            "document.querySelector('.wb-modal [data-wb-showif=\"claim_type:relationship\"]:not([hidden])').textContent"))
        # The parts that need a kind, which this form cannot save, are not in its lists.
        listed = json.loads(c.value(f"JSON.stringify(Array.prototype.map.call({self._row(self.ADA)}"
                                    ".querySelectorAll('option'), function (o) { return o.value; }))"))
        self.assertIn('sibling', listed)
        self.assertFalse({'friend', 'associate', 'neighbor', 'member'} & set(listed), listed)
        self._choose(c, self.ADA, 'child')
        self._choose(c, self.WARREN, 'parent')
        self._set(c, 'status', 'accepted')
        self._preview(c)
        self.assertIn("Ada Jane Hartley's record will list Warren Calvin Hartley as her father.", self._shown_ties(c))
        self._apply(c)
        claim = next(x for x in self._claims() if str(x['id']).lower() == cid.lower())
        self.assertEqual((claim['type'], claim['status']), ('relationship', 'accepted'))

    def test_rejecting_a_claim_does_not_say_that_it_makes_ties(self):
        cid = self._mint('birth', 'accepted', roles={'child': [WhoIsWhoOnThePageTests.ALEX],
                                                     'parent': [self.WARREN]})
        c = self._page(f'/sources/{self.CERTIFICATE}.html')
        self._click(c, 'tpl-claim-edit', cid)
        self._set(c, 'status', 'rejected')
        self._preview(c)
        self.assertTrue(all('will still list' in said for said in self._shown_ties(c)))
        heading = c.value(f"{self.TIES}.querySelector('strong').textContent")
        self.assertEqual(heading, 'What becomes of the ties this claim made:')

    def test_accept_as_is_opens_the_form_with_the_likeliest_parts(self):
        cid = self._mint('birth', persons=[self.ADA, self.CALVIN, self.LOUISA])
        c = self._page('/review')
        self._click(c, 'tpl-confirm', cid, '[data-wb-args*="accepted"]')
        c.wait_for("!!document.querySelector('.wb-modal .wb-parts-asked')", 30, 'the question')
        self.assertEqual(self._chosen(c), {self.ADA: ['child'], self.CALVIN: ['parent'], self.LOUISA: ['parent']})
        self.assertEqual(c.value("document.querySelector('.wb-modal [name=\"status\"]').value"), 'accepted')
        self.assertNotIn('--', c.value("document.querySelector('.wb-modal .wb-parts-asked').textContent"))
        self._preview(c)
        self._apply(c)
        claim = next(x for x in self._claims() if str(x['id']).lower() == cid.lower())
        self.assertEqual((claim['status'], self._roles(claim)), ('accepted', self.FAMILY))

    def _asked(self, c: Cdp) -> str:
        """The question above the People field."""
        c.wait_for("!!document.querySelector('.wb-modal .wb-parts-asked')", 30, 'the question')
        return c.value("document.querySelector('.wb-modal .wb-parts-asked').textContent")

    def test_a_child_named_by_a_name_is_accepted_as_shown(self):
        cid = self._mint('birth', roles=self.FAMILY)
        path = next((self.root / 'sources').rglob(f'*{self.CERTIFICATE}.md'))
        head, tail = path.read_text(encoding='utf-8').rsplit('child:', 1)
        rest = tail.partition('\n')[2]
        path.write_text(f'{head}child: "[[Ada Jane Hartley]]"\n{rest}', encoding='utf-8', newline='\n')
        c = self._page('/review')
        self._click(c, 'tpl-claim-edit', cid)
        self.assertEqual(self._chosen(c), {self.ADA: ['child'], self.CALVIN: ['parent'], self.LOUISA: ['parent']})
        self._preview(c)
        c.wait_for(f'!!{self.APPLY}', 30, 'the preview')
        # In the open part, not in the folded technical preview.
        self.assertIn('link to their record', c.value(f"{self.STEP}.querySelector('.wb-warn-callout').textContent"))
        self._apply(c)
        claim = next(x for x in self._claims() if str(x['id']).lower() == cid.lower())
        self.assertEqual((claim['status'], self._roles(claim)), ('accepted', self.FAMILY))

    def test_once_asked_the_parts_shown_are_always_sent(self):
        cid = self._mint('birth', roles=self.FAMILY)
        c = self._page('/review')
        self._click(c, 'tpl-claim-edit', cid)
        self._set(c, 'persons', f'{self.ADA},{self.LOUISA},{self.WARREN}', 'input')
        self._preview(c)
        self._asked(c)
        self._set(c, 'persons', f'{self.ADA},{self.CALVIN},{self.LOUISA}', 'input')
        args = self._preview(c)
        self.assertEqual(args['roles'], [f'child:{self.ADA}', f'parent:{self.CALVIN},{self.LOUISA}'])
        self.assertNotIn('roles_as_opened', args)

    def test_no_part_chosen_is_an_answer(self):
        cid = self._mint('census', persons=[self.CALVIN, self.WARREN], roles={'head': [self.CALVIN]})
        c = self._page('/review')
        self._click(c, 'tpl-claim-edit', cid)
        self._set(c, 'persons', self.WARREN, 'input')
        self._preview(c)
        self.assertIn('likeliest parts are filled in', self._asked(c))
        self.assertEqual(self._chosen(c), {self.WARREN: ['head']})
        self._choose(c, self.WARREN, '')
        self.assertEqual(self._preview(c)['roles'], [])
        c.wait_for(f'!!{self.STEP} && {self.STEP}.offsetParent !== null', 30, 'the refusal')
        self.assertIn('this page has no way', c.value(f'{self.STEP}.textContent'))
        self.assertEqual(self._chosen(c), {self.WARREN: ['']})
        # The way out it names.
        c.value("document.querySelector('.wb-modal [data-wb-back]').click(); true")
        self._choose(c, self.WARREN, '__other__')
        c.value(f"{self._row(self.WARREN)}.querySelector('[data-wb-part-word]').value = 'lodger'; true")
        self._preview(c)
        self._apply(c)
        claim = next(x for x in self._claims() if str(x['id']).lower() == cid.lower())
        self.assertEqual(self._roles(claim), {'lodger': [self.WARREN]})

    def test_a_part_is_proposed_once(self):
        cid = self._mint('birth', persons=[self.ADA, self.CALVIN, self.LOUISA])
        c = self._page('/review')
        self._click(c, 'tpl-confirm', cid, '[data-wb-args*="accepted"]')
        self.assertIn('likeliest parts are filled in', self._asked(c))
        self._choose(c, self.LOUISA, '')
        self._preview(c)
        said = self._asked(c)
        self.assertIn('Your own choices are left as they are', said)
        self.assertNotIn('filled in', said)
        self.assertEqual(self._chosen(c)[self.LOUISA], [''])

    def test_other_without_a_word_stops_the_preview(self):
        c = self._page(f'/sources/{self.CERTIFICATE}.html')
        self._click(c, 'tpl-add-claim')
        self._set(c, 'claim_type', 'marriage')
        self._set(c, 'value', 'A wedding')
        self._set(c, 'persons', 'p-fa7541e871,p-0a1b2c3d4e', 'input')
        c.wait_for(f"!!{self._row('p-0a1b2c3d4e')}", 30, 'a list for each person')
        self._choose(c, 'p-0a1b2c3d4e', '__other__')
        c.value("window.sent = []; document.querySelector('.wb-modal [data-wb-preview]').click(); true")
        self.assertIn('Type it in the box under "other"', self._asked(c))
        self.assertEqual(c.value('window.sent.length'), 0)
        c.value(f"{self._row('p-0a1b2c3d4e')}.querySelector('[data-wb-part-word]').value = 'witness'; true")
        self.assertEqual(self._preview(c)['roles'], ['witness:p-0a1b2c3d4e'])

    def test_a_birth_without_its_child_can_be_put_right(self):
        cid = self._mint('birth', roles={'parent': [self.CALVIN, self.LOUISA]})
        c = self._page('/review')
        self._click(c, 'tpl-confirm', cid, '[data-wb-args*="accepted"]')
        said = self._asked(c)
        self.assertIn('add them under People', said)
        self.assertNotIn('filled in', said)
        self._set(c, 'persons', f'{self.CALVIN},{self.LOUISA},{self.ADA}', 'input')
        c.wait_for(f'!!{self._row(self.ADA)}', 30, 'a list for the child')
        self._choose(c, self.ADA, 'child')
        self._preview(c)
        self._apply(c)
        claim = next(x for x in self._claims() if str(x['id']).lower() == cid.lower())
        self.assertEqual((claim['status'], self._roles(claim)), ('accepted', self.FAMILY))

    def test_a_milestone_that_must_say_who_married_opens_the_form_for_a_claim(self):
        c = self._page(f'/persons/{self.ADA}.html')
        self._click(c, 'tpl-milestone', self.ADA)
        for name, value in (('mtype', 'Married'), ('msource', '__paste__'), ('msource_id', self.CERTIFICATE),
                            ('mspouse', self.CALVIN), ('mdate', '1901')):
            self._set(c, name, value)
        self._preview(c)
        c.wait_for("!!document.querySelector('.wb-modal .wb-parts-asked')", 30, 'the question')
        self.assertEqual(self._chosen(c), {self.ADA: ['spouse'], self.CALVIN: ['parent']})
        self._preview(c)
        self._apply(c)
        claim = self._claims()[-1]
        self.assertEqual((claim['type'], str(claim['date'])), ('marriage', '1901'))
        self.assertEqual(self._roles(claim), {'spouse': [self.ADA], 'parent': [self.CALVIN]})

    def test_correcting_a_claim_that_says_who_is_who(self):
        # `mother` is not in the list: the claim's own word stays, and can be kept.
        roles = {'child': [self.ADA], 'mother': [self.LOUISA], 'parent': [self.CALVIN]}
        cid = self._mint('birth', roles=roles)
        c = self._page('/review')
        self._click(c, 'tpl-claim-edit', cid)
        self.assertEqual(self._chosen(c), {self.ADA: ['child'], self.LOUISA: ['mother'], self.CALVIN: ['parent']})
        self.assertTrue(self._preview(c)['roles_as_opened'])       # nothing changed: the claim keeps its own
        c.value("document.querySelector('.wb-modal [data-wb-back]').click(); true")

        # Taken off, a person takes their part with them.
        self._set(c, 'persons', f'{self.ADA},{self.LOUISA}', 'input')
        args = self._preview(c)
        self.assertEqual(sorted(args['roles']), [f'child:{self.ADA}', f'mother:{self.LOUISA}'])
        c.value("document.querySelector('.wb-modal [data-wb-back]').click(); true")

        # Someone new in their place: the page asks, with the swap filled in.
        self._set(c, 'persons', f'{self.ADA},{self.LOUISA},{self.WARREN}', 'input')
        self.assertNotIn('roles', self._preview(c))
        c.wait_for("!!document.querySelector('.wb-modal .wb-parts-asked')", 30, 'the question')
        self.assertEqual(self._chosen(c)[self.WARREN], ['parent'])

        # A word of his own, typed under "other".
        self._choose(c, self.WARREN, '__other__')
        c.value(f"{self._row(self.WARREN)}.querySelector('[data-wb-part-word]').value = 'God Parent'; true")
        self.assertIn(f'god_parent:{self.WARREN}', self._preview(c)['roles'])


class DeathAcceptMarksNotLivingTests(_ServeCase):
    """#246 through the workbench: accepting a death claim in the browser marks
    the person as no longer living, exactly as `fha claim` does, and the index
    is rebuilt in full so the site stops treating them as living at once (a
    one-source upsert never rereads the person record)."""

    ALEX = 'P-0a1b2c3d4e'   # example-archive: living: unknown

    def _add_death_claim(self) -> str:
        import sqlite3
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            sid = conn.execute('SELECT id FROM sources ORDER BY id LIMIT 1').fetchone()[0]
        finally:
            conn.close()
        result = serve.claim.run_claim_new(
            self.root, source_id=sid, claim_type='death', value='Alex died 1999',
            persons=[self.ALEX], status='suggested', confidence='high')
        self.assertTrue(result.ok, [m.text for m in result.messages])
        index_mod.build_index(self.root, self.config)
        return result['claim_id']

    def _living_in_index(self) -> str:
        import sqlite3
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return conn.execute('SELECT living FROM persons WHERE id = ?',
                                (self.ALEX.lower(),)).fetchone()[0]
        finally:
            conn.close()

    def test_accept_in_the_workbench_marks_and_reindexes_the_person(self):
        cid = self._add_death_claim()
        self.assertEqual(self._living_in_index(), 'unknown')
        s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
        self.assertEqual(s, 200)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload['messages'])
        self.assertIn('is now marked as no longer living',
                      ' '.join(m['text'] for m in payload['messages']))
        self.assertEqual(self._living_in_index(), 'false')

    def test_keep_living_reaches_the_engine_and_the_echo(self):
        cid = self._add_death_claim()
        s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted',
                                                  'keep_living': True}, False)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload['messages'])
        self.assertIn('--keep-living', payload['cli_echo'])
        self.assertEqual(self._living_in_index(), 'unknown')

    def test_un_accepting_in_the_workbench_warns_and_keeps_the_flag(self):
        cid = self._add_death_claim()
        self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
        s, d, _h = self.post_run('claim.review', {'claim_id': cid, 'status': 'rejected'},
                                 False)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload['messages'])
        warnings = [m['text'] for m in payload['messages'] if m['level'] == 'warning']
        self.assertTrue(any(f'fha person set-living {self.ALEX.lower()} unknown' in w
                            for w in warnings), payload['messages'])
        self.assertEqual(self._living_in_index(), 'false')

    def test_editing_an_accepted_death_in_the_workbench_warns(self):
        cid = self._add_death_claim()
        self.post_run('claim.review', {'claim_id': cid, 'status': 'accepted'}, False)
        self.assertEqual(self._living_in_index(), 'false')
        s, d, _h = self.post_run('claim.review', {'claim_id': cid,
                                                  'claim_type': 'residence'}, False)
        payload = json.loads(d)
        self.assertTrue(payload['ok'], payload['messages'])
        warnings = [m['text'] for m in payload['messages'] if m['level'] == 'warning']
        self.assertTrue(any(f'fha person set-living {self.ALEX.lower()} unknown' in w
                            for w in warnings), payload['messages'])
        self.assertEqual(self._living_in_index(), 'false')


class RememberedDecisionsTests(_ServeCase):
    """03 PR5: the Review page lists the pairs the archive remembers (not
    connected, not the same person) and offers Undo for each, through the same
    preview-then-confirm /api/run path as every other workbench write."""

    def two_people(self):
        import sqlite3
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            rows = conn.execute('SELECT id FROM persons ORDER BY id LIMIT 2').fetchall()
        finally:
            conn.close()
        return serve.fmt_id_display(rows[0][0]), serve.fmt_id_display(rows[1][0])

    def dismissed_path(self):
        return self.root / 'notes' / 'cooccur_dismissed.json'

    def test_undismiss_verb_registered(self):
        v = serve.VERBS['confirm.undismiss']
        self.assertEqual(v['schema'], {'person_a': 'str', 'person_b': 'str',
                                       'not_same_person': 'bool'})
        self.assertEqual(v['reindex'], 'none')
        self.assertEqual(serve.VERBS['confirm.dismiss']['schema'].get('not_same_person'), 'bool')

    def test_echoes(self):
        self.assertEqual(serve._echo_dismiss({'person_a': 'p-a', 'person_b': 'p-b'}),
                         'fha confirm dismiss p-a p-b')
        self.assertEqual(
            serve._echo_dismiss({'person_a': 'p-a', 'person_b': 'p-b', 'not_same_person': True}),
            'fha confirm dismiss p-a p-b --not-same-person')
        self.assertEqual(serve._echo_undismiss({'person_a': 'p-a', 'person_b': 'p-b'}),
                         'fha confirm undismiss p-a p-b')
        self.assertEqual(
            serve._echo_undismiss({'person_a': 'p-a', 'person_b': 'p-b', 'not_same_person': True}),
            'fha confirm undismiss p-a p-b --not-same-person')

    def test_dismiss_not_same_person_through_api_is_dated(self):
        a, b = self.two_people()
        s, d, _h = self.post_run('confirm.dismiss',
                                 {'person_a': a, 'person_b': b, 'not_same_person': True}, False)
        self.assertEqual(s, 200, d)
        listed = serve.confirm.run_list_dismissed(self.root).data
        self.assertEqual(len(listed['not_same_person']), 1)
        self.assertEqual(listed['not_connected'], [])

    def test_undismiss_preview_writes_nothing_then_live_removes_it(self):
        a, b = self.two_people()
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b)
        before = self.dismissed_path().read_bytes()
        args = {'person_a': a, 'person_b': b}
        s, d, _h = self.post_run('confirm.undismiss', args, True)
        self.assertEqual(s, 200, d)
        self.assertEqual(self.dismissed_path().read_bytes(), before)
        body = json.dumps({'verb': 'confirm.undismiss', 'args': args})  # no dry_run key
        s, _d, _h = self.req('POST', '/api/run', body=body,
                             headers={'Content-Type': 'application/json',
                                      'X-FHA-CSRF': self.state.csrf_token})
        self.assertEqual(s, 200)
        self.assertEqual(self.dismissed_path().read_bytes(), before)
        s, d, _h = self.post_run('confirm.undismiss', args, False, csrf=False)
        self.assertEqual(s, 403)
        self.assertEqual(self.dismissed_path().read_bytes(), before)
        s, d, _h = self.post_run('confirm.undismiss', args, False)
        self.assertEqual(s, 200, d)
        self.assertEqual(json.loads(d)['cli_echo'], f'fha confirm undismiss {a} {b}')
        self.assertEqual(serve.confirm.run_list_dismissed(self.root).data['not_connected'], [])

    def test_undismiss_not_same_person_leaves_the_other_list_alone(self):
        a, b = self.two_people()
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b)
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b, not_same_person=True)
        s, d, _h = self.post_run('confirm.undismiss',
                                 {'person_a': a, 'person_b': b, 'not_same_person': True}, False)
        self.assertEqual(s, 200, d)
        listed = serve.confirm.run_list_dismissed(self.root).data
        self.assertEqual(listed['not_same_person'], [])
        self.assertEqual(len(listed['not_connected']), 1)

    def test_gather_review_carries_remembered_without_changing_the_count(self):
        a, b = self.two_people()
        before = serve.gather_review(self.state)
        self.assertEqual(before['remembered'], {'not_connected': [], 'not_same_person': []})
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b)
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b, not_same_person=True)
        after = serve.gather_review(self.state)
        self.assertEqual(len(after['remembered']['not_connected']), 1)
        self.assertEqual(len(after['remembered']['not_same_person']), 1)
        # Remembered pairs never add to the queue.
        self.assertLessEqual(len(after['items']), len(before['items']))

    def test_review_page_shows_remembered_block_with_undo(self):
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)
        self.assertNotIn('wb-remembered', d.decode('utf-8'))
        a, b = self.two_people()
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b)
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=b, not_same_person=True)
        s, d, _h = self.req('GET', '/review')
        txt = d.decode('utf-8')
        self.assertIn('wb-remembered', txt)
        self.assertIn('Remembered decisions (2)', txt)
        self.assertIn('Not the same person', txt)
        self.assertEqual(txt.count('data-wb-verb="confirm.undismiss"'), 2)
        self.assertIn('"not_same_person": true', txt)

    def test_deleted_person_shows_without_a_dead_link_and_undo_still_works(self):
        # A pair whose person record was since deleted: he sees the id, not a
        # link to a "Not found" page, and Undo still takes the pair back.
        a, _b = self.two_people()
        gone = 'p-zzzzzzzzzz'
        serve.confirm.run_dismiss(self.root, person_a=a, person_b=gone)
        s, d, _h = self.req('GET', '/review')
        self.assertEqual(s, 200)
        txt = d.decode('utf-8')
        self.assertIn(gone, txt)
        self.assertNotIn(f'/persons/{gone}.html', txt)
        self.assertIn(f'/persons/{a.lower()}.html', txt)
        s, d, _h = self.post_run('confirm.undismiss', {'person_a': a, 'person_b': gone}, False)
        self.assertEqual(s, 200, d)
        self.assertEqual(serve.confirm.run_list_dismissed(self.root).data['not_connected'], [])


if __name__ == '__main__':
    unittest.main()
