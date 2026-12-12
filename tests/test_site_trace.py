"""
`fha site trace` (#746, 5f): what the owner gains is an answer to "where do
these words come from?" for any part of his built site, so a change goes into
the record it was made from (a person's biography, an accepted claim and its
source, the place registry, notes/home.md, a site setting) and never into the
generated page, which the next build would overwrite.

The rules these tests hold, on the example archive's shared site:
- a person page's life story traces to the person file's `## Biography`;
- the birth row of Key facts traces to the accepted birth claims and the
  source files they sit in;
- a place page's History traces to the place's own page and its registry
  entry;
- the home page's welcome words trace to notes/home.md;
- an unknown page, and words that are not on the page, get a plain answer;
- `--json` has the shape the page-edit skill reads;
- every registered section has a trace entry;
- a missing or stale build record is said plainly;
- tracing writes nothing.
"""

from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

from _lib import EXIT_FAILURE, load_site_module  # noqa: E402
from example_site import example_site  # noqa: E402

site = load_site_module()

THOMAS = 'p-de957bcda1'
FAIRVIEW = 'l-7c1a9f4e22'


def _built():
    out, res = example_site(site)
    assert res['status'] == 'ok', res
    return out.parent / 'archive', out


def _run(*argv: str) -> tuple[int, str, str]:
    """`fha site ...` as the owner types it, with what it printed."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = site._standalone_main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _feed_files(answer: dict) -> set[str]:
    files = set()
    for feed in answer.get('feeds') or []:
        if feed.get('file'):
            files.add(feed['file'])
        for claim in feed.get('claims') or []:
            files.add(claim['file'])
    return files


class TraceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import site_trace
        cls.trace = staticmethod(site_trace.trace)
        cls.root, cls.out = _built()
        conn = sqlite3.connect(f'file:{(cls.root / ".cache" / "index.sqlite").as_posix()}?mode=ro',
                               uri=True)
        try:
            cls.thomas_file = conn.execute(
                'SELECT path FROM persons WHERE id = ?', (THOMAS,)).fetchone()[0].replace('\\', '/')
            cls.births = {cid: path.replace('\\', '/') for cid, path in conn.execute(
                "SELECT c.id, s.path FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id "
                "JOIN sources s ON s.id = c.source_id "
                "WHERE cp.person_id = ? AND c.type = 'birth' AND c.status = 'accepted'", (THOMAS,))}
        finally:
            conn.close()
        assert cls.births

    def _trace(self, page, element=None):
        return self.trace(self.root, page, element, out_dir=self.out)

    def test_life_story_traces_to_the_biography_section(self):
        got = self._trace(f'persons/{THOMAS}.html', 'life-story')
        self.assertTrue(got['ok'], got)
        self.assertEqual(got['page']['type'], 'person')
        self.assertEqual(got['page']['record'], THOMAS)
        answer = got['answer']
        self.assertEqual(answer['section'], 'life-story')
        bio = [f for f in answer['feeds'] if f['kind'] == 'heading']
        self.assertTrue(bio, answer)
        self.assertEqual(bio[0]['file'], self.thomas_file)
        self.assertEqual(bio[0]['what'], 'Biography')
        self.assertIsInstance(bio[0]['line'], int)
        self.assertIn(f'fha person edit {THOMAS} --section biography', answer['edit'])

    def test_words_of_the_life_story_are_found_in_the_person_file(self):
        got = self._trace(f'persons/{THOMAS}.html', 'He spent most of his adult life in Fairview')
        self.assertTrue(got['ok'], got)
        answer = got['answer']
        self.assertEqual(answer['section'], 'life-story')
        self.assertEqual(answer['how'], 'exact')
        found = answer['feeds'][0]
        self.assertEqual(found['file'], self.thomas_file)
        self.assertEqual(found['heading'], 'Biography')
        lines = (self.root / self.thomas_file).read_text(encoding='utf-8').splitlines()
        self.assertIn('He spent most of his adult life in', lines[found['line'] - 1])
        self.assertIn(f'fha person edit {THOMAS} --section biography', answer['edit'])

    def test_key_facts_birth_traces_to_the_accepted_claim_and_its_source(self):
        for element in ('#fact-birth', 'about 1840 - New York'):
            with self.subTest(element=element):
                got = self._trace(f'persons/{THOMAS}.html', element)
                self.assertTrue(got['ok'], got)
                answer = got['answer']
                self.assertEqual(answer['section'], 'key-facts')
                self.assertEqual(answer['fact'], 'birth')
                self.assertEqual(answer['how'], 'exact')
                claims = {c['id']: c for f in answer['feeds'] for c in f.get('claims') or []}
                self.assertEqual(set(claims), set(self.births))
                for cid, path in self.births.items():
                    self.assertEqual(claims[cid]['file'], path)
                    self.assertEqual(claims[cid]['type'], 'birth')
                self.assertIn('review-claims', answer['edit'])

    def test_a_place_page_section(self):
        got = self._trace(f'places/{FAIRVIEW}.html', 'history')
        self.assertTrue(got['ok'], got)
        self.assertEqual(got['page']['type'], 'place')
        files = _feed_files(got['answer'])
        self.assertIn(f'places/fairview_{FAIRVIEW}.md', files)
        self.assertIn('places/places.yaml', files)
        self.assertIn(f'fha places edit-note {FAIRVIEW}', got['answer']['edit'])

        words = self._trace(f'places/{FAIRVIEW}.html', 'set their own by it')
        self.assertEqual(words['answer']['how'], 'exact', words)
        self.assertEqual(words['answer']['feeds'][0]['file'], f'places/fairview_{FAIRVIEW}.md')
        self.assertEqual(words['answer']['feeds'][0]['heading'], 'Description')

    def test_home_page_words_trace_to_home_md(self):
        got = self._trace('index.html', 'A record of the Hartley family and the lines')
        self.assertTrue(got['ok'], got)
        self.assertEqual(got['page']['type'], 'home')
        answer = got['answer']
        self.assertEqual(answer['how'], 'exact')
        self.assertEqual(answer['feeds'][0]['file'], 'notes/home.md')
        self.assertIn('fha site home', answer['edit'])

    def test_a_page_with_no_element_lists_its_sections(self):
        got = self._trace(THOMAS)       # a record ID is a page too
        self.assertTrue(got['ok'], got)
        self.assertEqual(got['page']['path'], f'persons/{THOMAS}.html')
        names = [s['section'] for s in got['sections']]
        for name in ('key-facts', 'life-story', 'records'):
            self.assertIn(name, names)
        self.assertNotIn('research-notes', names)      # a workbench part, not on this page
        for s in got['sections']:
            self.assertTrue(s['feeds'], s)
            self.assertTrue(s['edit'], s)

    def test_urls_and_anchors(self):
        for page in (f'http://localhost:8000/persons/{THOMAS}.html#life-story',
                     (self.out / 'persons' / f'{THOMAS}.html').as_uri() + '#life-story'):
            with self.subTest(page=page):
                got = self._trace(page)
                self.assertTrue(got['ok'], got)
                self.assertEqual(got['answer']['section'], 'life-story')

    def test_unknown_page_section_and_words(self):
        got = self._trace('persons/p-zzzzzzzzzz.html')
        self.assertFalse(got['ok'])
        self.assertIn('no page', got['message'])

        got = self._trace(f'persons/{THOMAS}.html', 'no-such-part')
        self.assertFalse(got['ok'])
        self.assertIn('life-story', got['message'])       # it lists the parts there are

        got = self._trace(f'persons/{THOMAS}.html', 'words nobody ever wrote here')
        self.assertFalse(got['ok'])
        self.assertIn('not on this page', got['message'])

    def test_cli_words_and_json(self):
        code, out, err = _run('trace', f'persons/{THOMAS}.html', 'life-story',
                              '--root', str(self.root), '--out', str(self.out))
        self.assertEqual(code, 0, err)
        self.assertIn('## Biography', out)
        self.assertIn(self.thomas_file, out)
        self.assertIn(f'fha person edit {THOMAS} --section biography', out.strip().splitlines()[-1])

        code, out, err = _run('trace', f'persons/{THOMAS}.html', 'life-story', '--json',
                              '--root', str(self.root), '--out', str(self.out))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(set(data) >= {'ok', 'page', 'build', 'answer', 'sections'}, True, data)
        self.assertEqual(set(data['page']) >= {'path', 'type', 'record', 'files'}, True)
        self.assertEqual(set(data['build']) >= {'state', 'words'}, True)
        self.assertEqual(set(data['answer']) >= {'section', 'about', 'how', 'feeds', 'edit'}, True)
        for feed in data['answer']['feeds']:
            self.assertEqual(set(feed) >= {'kind', 'what', 'words'}, True, feed)

        code, _out, err = _run('trace', 'persons/p-zzzzzzzzzz.html',
                               '--root', str(self.root), '--out', str(self.out))
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('no page', err)

    def test_the_build_record_is_read(self):
        got = self._trace(f'persons/{THOMAS}.html')
        self.assertEqual(got['build']['state'], 'ok', got['build'])

    def test_a_missing_build_record_is_said_plainly(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / 'site'
            shutil.copytree(self.out, copy)
            got = self.trace(self.root, f'persons/{THOMAS}.html', 'life-story', out_dir=copy)
            self.assertTrue(got['ok'], got)
            self.assertEqual(got['build']['state'], 'missing')
            self.assertIn('no record of the last build', got['build']['words'])
            # The static map still answers.
            self.assertEqual(got['answer']['section'], 'life-story')

    def test_a_changed_record_file_is_said_plainly(self):
        import site_trace
        head = {'inputs': {self.thomas_file: [1, 1]}}
        state = site_trace.build_state(self.root, head, True, [self.thomas_file])
        self.assertEqual(state['state'], 'stale')
        self.assertIn(self.thomas_file, state['words'])
        self.assertIn('fha site', state['words'])

    def test_tracing_writes_nothing(self):
        def snapshot():
            seen = {}
            for top in (self.root, self.out):
                for dirpath, _dirs, files in os.walk(top):
                    for name in files:
                        # SQLite's own shared-memory files change under any reader.
                        if name.endswith(('-shm', '-wal')):
                            continue
                        path = os.path.join(dirpath, name)
                        st = os.stat(path)
                        seen[path] = (st.st_mtime_ns, st.st_size)
            return seen
        before = snapshot()
        for argv in ((THOMAS,), (f'persons/{THOMAS}.html', '#fact-birth', '--json'),
                     ('index.html', 'A record of the Hartley family'),
                     (f'places/{FAIRVIEW}.html', 'history')):
            _run('trace', *argv, '--root', str(self.root), '--out', str(self.out))
        self.assertEqual(snapshot(), before)


class TraceMapTests(unittest.TestCase):

    def test_every_registered_section_has_a_trace_entry(self):
        import site_trace
        from site_sections import SECTIONS
        for page, names in SECTIONS.items():
            for name in names:
                with self.subTest(page=page, section=name):
                    entry = site_trace.TRACE.get(page, {}).get(name)
                    self.assertIsNotNone(entry)
                    self.assertTrue(entry.feeds)
                    self.assertTrue(entry.edit)
        for page, names in site_trace.TRACE.items():
            for name in names:
                with self.subTest(page=page, section=name, extra=True):
                    self.assertIn(name, SECTIONS.get(page, {}))


if __name__ == '__main__':
    unittest.main()
