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
import re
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


class TraceAuditTests(unittest.TestCase):
    """The first audit's findings, each held by a test."""

    ETHEL = 'p-c4b26bb4bc'

    @classmethod
    def setUpClass(cls):
        import site_trace
        cls.st = site_trace
        cls.root, cls.out = _built()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)

    def _trace(self, page, element=None, **kw):
        kw.setdefault('out_dir', self.out)
        return self.st.trace(self.root, page, element, **kw)

    def test_a_relatives_birth_is_not_behind_the_row(self):
        # A birth record of his daughter names him as her father: it is not
        # the record of his own birth, and the row never shows it.
        root = Path(self.tmp.name) / 'relative'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO claims (id, source_id, type, value, status) VALUES "
                     "('c-ethelbirth', 's-4f5f215e60', 'birth', 'Ethel born', 'accepted')")
        conn.executemany('INSERT INTO claim_persons (claim_id, person_id, position, role) '
                         'VALUES (?, ?, ?, ?)', [('c-ethelbirth', self.ETHEL, 0, 'child'),
                                                 ('c-ethelbirth', THOMAS, 1, 'father')])
        conn.commit()
        conn.close()
        got = self.st.trace(root, f'persons/{THOMAS}.html', '#fact-birth', out_dir=self.out)
        claims = {c['id'] for f in got['answer']['feeds'] for c in f.get('claims') or []}
        self.assertNotIn('c-ethelbirth', claims)
        self.assertTrue(claims)
        listing = self.st.trace(root, f'persons/{THOMAS}.html', 'key-facts', out_dir=self.out)
        claims = {c['id'] for f in listing['answer']['feeds'] for c in f.get('claims') or []}
        self.assertNotIn('c-ethelbirth', claims)

    def test_an_archive_in_a_folder_with_a_hash_in_its_name(self):
        root = Path(self.tmp.name) / 'Family #2'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        before = sorted(p.name for p in Path(self.tmp.name).iterdir())
        conn = self.st._open_index(root)
        self.assertIsNotNone(conn)
        conn.close()
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), before)

    def test_the_name_traces_to_the_name_line(self):
        got = self._trace(f'persons/{THOMAS}.html', 'Thomas Edward Hartley')
        answer = got['answer']
        self.assertEqual(answer['part'], 'h1')
        self.assertEqual(answer['feeds'][0].get('field'), 'name')
        self.assertIn(f'fha person rename {THOMAS}', answer['edit'])

    def test_registry_words_trace_to_the_places_own_entry(self):
        got = self._trace(f'places/{FAIRVIEW}.html', 'Breton County, Kansas, USA')
        feed = got['answer']['feeds'][0]
        self.assertEqual(feed['file'], 'places/places.yaml')
        lines = (self.root / 'places' / 'places.yaml').read_text(encoding='utf-8').splitlines()
        self.assertFalse(lines[feed['line'] - 1].lstrip().startswith('#'), lines[feed['line'] - 1])
        self.assertIn('hierarchy', feed['field'])
        self.assertNotIn('()', self.st.words(got))

    def test_words_of_a_claim_name_the_claim(self):
        got = self._trace('sources/s-4f5f215e60.html', 'bookkeeper, Plains Junction Railroad')
        answer = got['answer']
        self.assertEqual(answer['how'], 'exact')
        self.assertIn('c-d22ce0ac77', json.dumps(answer['feeds']))
        self.assertIn('review-claims', answer['edit'])

    def test_hidden_words_are_named_before_a_whole_section_edit(self):
        got = self._trace(f'persons/{THOMAS}.html', 'notes-research')
        self.assertIn('private', got['answer']['edit'])
        self.assertIn('line 100', got['answer']['edit'])
        home = self._trace('index.html', 'A record of the Hartley family and the lines')
        self.assertIn('picture', home['answer']['edit'])
        self.assertIn('line 1', home['answer']['edit'])

    def test_recordings_name_the_recordings_source(self):
        site_dir = Path(self.tmp.name) / 'rec-site'
        (site_dir / 'persons').mkdir(parents=True)
        (site_dir / '.fha-site').write_text('', encoding='utf-8')
        (site_dir / 'persons' / f'{THOMAS}.html').write_text(
            f'<html><body id="{THOMAS}" class="page page-person"><main>'
            '<section id="recordings" class="section section-recordings">'
            '<h2 class="section-heading">Recordings</h2>'
            '<p><a href="../sources/s-4f5f215e60.html">An interview</a></p></section>'
            '</main></body></html>', encoding='utf-8')
        got = self._trace(f'persons/{THOMAS}.html', 'recordings', out_dir=site_dir)
        files = _feed_files(got['answer'])
        self.assertIn('sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md', files)
        self.assertIn('s-4f5f215e60', got['answer']['edit'])

    def test_friends_reads_the_friends_section_and_only_the_social_ties(self):
        got = self._trace(f'persons/{THOMAS}.html', 'friends')
        feeds = got['answer']['feeds']
        self.assertIn('Friends & Family', [f.get('heading') for f in feeds])
        claims = [c for f in feeds for c in f.get('claims') or []]
        self.assertTrue(claims)
        self.assertNotIn('birth', {c['type'] for c in claims})

    def test_archive_relative_paths_and_words_across_elements(self):
        site_dir = Path(self.tmp.name) / 'arch'
        shutil.copytree(self.out, site_dir / 'generated' / 'site')
        shutil.copytree(self.root / '.cache', site_dir / '.cache')
        for page in (f'generated/site/persons/{THOMAS}.html',
                     f'generated\\site\\persons\\{THOMAS}.html'):
            with self.subTest(page=page):
                got = self.st.trace(site_dir, page, 'life-story')
                self.assertTrue(got['ok'], got)
        page = self.st.read_page(self.out / 'persons' / f'{THOMAS}.html')
        self.assertTrue(self.st.find_words(page, 'June 1880 age about 39'))
        self.assertFalse(self.st.find_words(page, 'words nobody wrote'))

    # The PR review's findings.

    def test_a_changed_cited_source_makes_the_page_stale(self):
        # He corrects the census record, not Thomas's own file: the page
        # still shows the old words, and the trace must say so.
        root = Path(self.tmp.name) / 'cited'
        shutil.copytree(self.root, root)
        got = self.st.trace(root, f'persons/{THOMAS}.html', 'life-story', out_dir=self.out)
        self.assertEqual(got['build']['state'], 'ok', got['build'])
        census = root / 'sources' / 'census' / '1880-census-fairview-hartley-household_s-4f5f215e60.md'
        census.write_text(census.read_text(encoding='utf-8') + '\nA corrected line.\n', encoding='utf-8')
        got = self.st.trace(root, f'persons/{THOMAS}.html', 'life-story', out_dir=self.out)
        self.assertEqual(got['build']['state'], 'stale', got['build'])
        self.assertIn('1880-census-fairview-hartley-household_s-4f5f215e60.md', got['build']['words'])

    def test_a_transcript_under_an_outside_root_is_read(self):
        root = Path(self.tmp.name) / 'roots'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        outside = Path(self.tmp.name) / 'family-docs'
        (outside / 'census').mkdir(parents=True)
        (outside / 'census' / 'hartley-1880.txt').write_text(
            'Thomas Hartley, bookkeeper, Plains Junction Railroad\n', encoding='utf-8')
        (root / 'fha.yaml').write_text(f'roots:\n  documents: "{outside.as_posix()}"\n',
                                       encoding='utf-8')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO source_files (source_id, path, role, is_primary) VALUES "
                     "('s-4f5f215e60', 'documents/census/hartley-1880.txt', 'transcript', 0)")
        conn.commit()
        conn.close()
        got = self.st.trace(root, 'sources/s-4f5f215e60.html', 'Plains Junction Railroad',
                            out_dir=self.out)
        self.assertIn('documents/census/hartley-1880.txt', _feed_files(got['answer']))

    def test_a_link_with_its_own_words_traces_to_where_they_are_written(self):
        # "her father" is a link to Thomas written in the story; renaming
        # Thomas would not change it.
        root = Path(self.tmp.name) / 'label'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        story = 'notes/narratives/how-the-hartleys-came-to-fairview.md'
        (root / story).parent.mkdir(parents=True)
        (root / story).write_text(
            (self.root / story).read_text(encoding='utf-8')
            + '\nEthel remembered [[p-de957bcda1|her father]] at the depot.\n', encoding='utf-8')
        site_dir = Path(self.tmp.name) / 'label-site'
        (site_dir / 'stories').mkdir(parents=True)
        (site_dir / '.fha-site').write_text('', encoding='utf-8')
        (site_dir / 'stories' / 'how-the-hartleys-came-to-fairview.html').write_text(
            '<html><body class="page page-story"><main><h1>How the Hartleys came to Fairview</h1>'
            '<p>Ethel remembered <a href="../persons/p-de957bcda1.html">her father</a> at the '
            'depot.</p></main></body></html>', encoding='utf-8')
        got = self.st.trace(root, 'stories/how-the-hartleys-came-to-fairview.html', 'her father',
                            out_dir=site_dir)
        answer = got['answer']
        self.assertEqual(answer['how'], 'exact')
        self.assertEqual(answer['feeds'][0]['file'], story)
        self.assertNotIn('rename', answer['edit'])
        self.assertIn('how-the-hartleys-came-to-fairview', answer['edit'])

    def test_json_keeps_every_claim(self):
        # Ida Mae Castle: her timeline stands on more than eight records.
        # Thomas's rows stand on seven since a row is one fact (TOOLING §12,
        # "Life at a glance: one row per fact"), too few to need "more".
        ida = 'p-agg57k0gwy'
        got = self._trace(f'persons/{ida}.html')
        feeds = [(a.get('section'), f) for a in got['sections'] for f in a['feeds']
                 if f.get('kind') == 'claims']
        self.assertTrue(feeds)
        section, longest = max(feeds, key=lambda sf: len(sf[1].get('claims') or []))
        # Every record the site's own code picks for the part (`trace_claims`).
        conn = self.st._open_index(self.root)
        try:
            site_view, _evidence = self.st._site_view(self.root, self.out, None, conn, 'person', ida)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    picked = site_view.trace_claims('person', ida, section, self.out / 'persons')
            finally:
                site_view.close()
        finally:
            conn.close()
        everything = picked
        self.assertGreater(len(everything), 8)
        self.assertEqual(len(longest['claims']), len(everything))
        text = self.st.words(self._trace(f'persons/{ida}.html', section))
        self.assertIn(f'and {len(everything) - 8} more (all of them with --json)', text)

    def test_an_undated_line_is_not_traced_to_the_timeline(self):
        # An undated line is not on the shared page's timeline (it is in
        # Records), so the timeline part names none of those records.
        louisa = 'p-nf819w33dy'
        conn = self.st._open_index(self.root)
        try:
            undated = {r[0] for r in conn.execute(
                "SELECT c.id FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id "
                "WHERE cp.person_id = ? AND c.type = 'relationship' AND c.status = 'accepted' "
                "AND (c.date_edtf IS NULL OR c.date_edtf = '') "
                "AND c.value LIKE '%raised her stepson%'", (louisa,))}
            self.assertTrue(undated)
            site_view, _evidence = self.st._site_view(self.root, self.out, None, conn, 'person', louisa)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    ids = site_view.trace_claims('person', louisa, 'timeline', self.out / 'persons')
            finally:
                site_view.close()
        finally:
            conn.close()
        self.assertEqual(undated & set(ids), set())

    def test_a_second_marriage_row_finds_its_claims(self):
        page = 'persons/p-nf819w33dy.html'
        parsed = self.st.read_page(self.out / page)
        self.assertIn('fact-marriage-2', parsed.ids)
        for anchor in ('#fact-marriage', '#fact-marriage-2'):
            with self.subTest(anchor=anchor):
                answer = self._trace(page, anchor)['answer']
                claims = [c for f in answer['feeds'] for c in f.get('claims') or []]
                self.assertTrue(claims, answer)
                self.assertEqual({c['type'] for c in claims}, {'marriage'})
                self.assertEqual(answer['how'], 'exact')

    def _label_site(self, name, prose, html):
        """A copy of the index, the story file with `prose` added, and a
        one-page site showing the story's `html`."""
        root = Path(self.tmp.name) / name
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        story = 'notes/narratives/how-the-hartleys-came-to-fairview.md'
        (root / story).parent.mkdir(parents=True)
        (root / story).write_text((self.root / story).read_text(encoding='utf-8') + f'\n{prose}\n',
                                  encoding='utf-8')
        site_dir = Path(self.tmp.name) / f'{name}-site'
        (site_dir / 'stories').mkdir(parents=True)
        (site_dir / '.fha-site').write_text('', encoding='utf-8')
        (site_dir / 'stories' / 'how-the-hartleys-came-to-fairview.html').write_text(
            '<html><body class="page page-story"><main><h1>How the Hartleys came to Fairview</h1>'
            f'<p>{html}</p></main></body></html>', encoding='utf-8')
        return root, site_dir, story

    def test_words_running_past_a_link_trace_to_the_prose(self):
        root, site_dir, story = self._label_site(
            'past-link', '[[p-de957bcda1|Thomas Edward Hartley]] was a boy of ten at the depot.',
            '<a href="../persons/p-de957bcda1.html">Thomas Edward Hartley</a> was a boy of ten '
            'at the depot.')
        got = self.st.trace(root, 'stories/how-the-hartleys-came-to-fairview.html',
                            'Thomas Edward Hartley was a boy of ten', out_dir=site_dir)
        answer = got['answer']
        self.assertEqual(answer['feeds'][0]['file'], story)
        self.assertNotIn('rename', answer['edit'])

    def test_a_denial_is_not_the_evidence_for_a_birth_row(self):
        # His file gives a provisional `birth: 1890~`, and an accepted record
        # says he was NOT born in 1900: the row is not drawn from the denial.
        root = Path(self.tmp.name) / 'denial'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        thomas_file = conn.execute('SELECT path FROM persons WHERE id = ?',
                                   (THOMAS,)).fetchone()[0].replace('\\', '/')
        conn.execute("UPDATE claims SET status = 'suggested' WHERE type = 'birth' AND id IN "
                     "(SELECT claim_id FROM claim_persons WHERE person_id = ?)", (THOMAS,))
        conn.execute("INSERT INTO claims (id, source_id, type, value, status, negated) VALUES "
                     "('c-notborn', 's-4f5f215e60', 'birth', 'Not born in 1900', 'accepted', 1)")
        conn.execute("INSERT INTO claim_persons (claim_id, person_id, position) VALUES "
                     "('c-notborn', ?, 0)", (THOMAS,))
        conn.commit()
        conn.close()
        text = (self.root / thomas_file).read_text(encoding='utf-8')
        (root / thomas_file).parent.mkdir(parents=True)
        (root / thomas_file).write_text(text.replace('living: false\n', 'living: false\nbirth: 1890~\n'),
                                        encoding='utf-8')
        answer = self.st.trace(root, f'persons/{THOMAS}.html', '#fact-birth',
                               out_dir=self.out)['answer']
        claims = {c['id'] for f in answer['feeds'] for c in f.get('claims') or []}
        self.assertNotIn('c-notborn', claims)
        self.assertEqual(answer['feeds'][0].get('field'), 'birth')

    def test_a_baptism_in_the_same_record_is_not_behind_the_birth_row(self):
        # The page shows a baptism as a fact of its own: the birth row is
        # drawn from birth records only, as the page picks them.
        root = Path(self.tmp.name) / 'baptism'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO claims (id, source_id, type, value, status) VALUES "
                     "('c-b4pt1sm000', 's-4f5f215e60', 'baptism', 'Thomas baptised', 'accepted')")
        conn.execute("INSERT INTO claim_persons (claim_id, person_id, position) VALUES "
                     "('c-b4pt1sm000', ?, 0)", (THOMAS,))
        conn.commit()
        conn.close()
        answer = self.st.trace(root, f'persons/{THOMAS}.html', '#fact-birth',
                               out_dir=self.out)['answer']
        claims = [c for f in answer['feeds'] for c in f.get('claims') or []]
        self.assertTrue(claims, answer)
        self.assertEqual({c['type'] for c in claims}, {'birth'})

    def test_a_restricted_claim_is_not_behind_the_shared_birth_row(self):
        # One census gives a second, restricted birth: the shared page never
        # used it, so the trace never names it.
        import index as index_mod
        from _lib import load_fha_yaml
        root = Path(self.tmp.name) / 'restricted'
        shutil.copytree(self.root, root)
        census = root / 'sources' / 'census' / '1880-census-fairview-hartley-household_s-4f5f215e60.md'
        text = census.read_text(encoding='utf-8')
        mark = '- value: Thomas Hartley born about 1840 in New York\n'
        self.assertIn(mark, text)
        census.write_text(text.replace(mark, (
            '- value: Thomas Hartley born in 1841 in Ohio\n'
            '  id: c-r3stb1rth0\n'
            '  type: birth\n'
            '  persons:\n'
            '    - "[[p-de957bcda1|Thomas Edward Hartley]]"\n'
            '  date: 1841\n'
            '  status: accepted\n'
            '  restricted: true\n\n') + mark), encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, load_fha_yaml(root))
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        self.assertTrue(conn.execute("SELECT 1 FROM claims WHERE id = 'c-r3stb1rth0'").fetchone())
        conn.close()
        answer = self.st.trace(root, f'persons/{THOMAS}.html', '#fact-birth',
                               out_dir=self.out)['answer']
        claims = {c['id'] for f in answer['feeds'] for c in f.get('claims') or []}
        self.assertTrue(claims, answer)
        self.assertNotIn('c-r3stb1rth0', claims)

    def test_words_in_a_claims_notes_and_a_transcript_trace_to_the_transcript(self):
        # A claim's `notes:` are never shown on a page: words the page shows
        # come from the transcript, even when a note quotes them.
        root = Path(self.tmp.name) / 'notes-quote'
        shutil.copytree(self.root, root)
        record = root / 'sources' / 'newspaper' / '1871-marriage-notice-fairview_s-ea61339378.md'
        text = record.read_text(encoding='utf-8')
        old = '  notes: The notice appeared in the March 1871 issue;'
        self.assertIn(old, text)
        record.write_text(text.replace(old, '  notes: "At the residence of the bride\'s sister, in '
                                            'this city." The notice appeared in the March 1871 issue;'),
                          encoding='utf-8')
        got = self.st.trace(root, 'sources/s-ea61339378.html', "At the residence of the bride's sister",
                            out_dir=self.out)
        answer = got['answer']
        self.assertEqual(answer['feeds'][0].get('file'),
                         'documents/newspaper/1871-marriage-notice-fairview_s-ea61339378.txt', answer)
        self.assertNotIn('review-claims', answer['edit'])

    def test_a_town_shows_the_claims_at_a_house_inside_it(self):
        # The page for Fairview counts a record at a house in the town, as
        # the site does (`_place_scope_claims`): so does the trace.
        root = Path(self.tmp.name) / 'house'
        shutil.copytree(self.root, root)
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO places (id, name, hierarchy, within) VALUES "
                     "('l-h0use00001', 'The Hartley house', 'The Hartley house, Fairview', ?)",
                     (FAIRVIEW,))
        conn.execute("INSERT INTO claims (id, source_id, type, value, status, place_id, date_edtf, "
                     "date_min, date_max) VALUES ('c-h0usec1a1m', 's-4f5f215e60', 'residence', "
                     "'Thomas lived at the house', 'accepted', 'l-h0use00001', '1880', "
                     "'1880-01-01', '1880-12-31')")
        conn.execute("INSERT INTO claim_persons (claim_id, person_id, position) VALUES "
                     "('c-h0usec1a1m', ?, 0)", (THOMAS,))
        conn.commit()
        conn.close()
        for section in ('who-was-here', 'timeline'):
            with self.subTest(section=section):
                answer = self.st.trace(root, f'places/{FAIRVIEW}.html', section,
                                       out_dir=self.out)['answer']
                claims = {c['id'] for f in answer['feeds'] for c in f.get('claims') or []}
                self.assertIn('c-h0usec1a1m', claims)

    def test_a_visitors_record_is_behind_who_was_here_and_not_the_timeline(self):
        # Charley Layng's visit to Fairview, which mentions Thomas: Charley
        # is on the "Also here" line, so the page gives the visit no
        # timeline line and the trace of the timeline does not name it;
        # "Who was here" still reads it.
        root = Path(self.tmp.name) / 'visit'
        shutil.copytree(self.root, root)
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO claims (id, source_id, type, subtype, value, status, place_id, date_edtf, "
                     "date_min, date_max) VALUES ('c-v1s1tc1a1m', 's-4f5f215e60', 'event', 'visit', "
                     "'A traveller wrote that he had heard of Thomas', 'accepted', ?, '1881', "
                     "'1881-01-01', '1881-12-31')", (FAIRVIEW,))
        conn.executemany("INSERT INTO claim_persons (claim_id, person_id, role, position) VALUES "
                         "('c-v1s1tc1a1m', ?, ?, ?)",
                         [('p-ajnng40q36', 'subject', 0), (THOMAS, 'mentioned', 1)])
        conn.commit()
        conn.close()
        named = {}
        for section in ('who-was-here', 'timeline'):
            answer = self.st.trace(root, f'places/{FAIRVIEW}.html', section, out_dir=self.out)['answer']
            named[section] = {c['id'] for f in answer['feeds'] for c in f.get('claims') or []}
        self.assertIn('c-v1s1tc1a1m', named['who-was-here'])
        self.assertNotIn('c-v1s1tc1a1m', named['timeline'])
        self.assertTrue(named['timeline'], 'the timeline still names its records')

    def test_an_extracted_text_attachment_is_what_the_record_reads(self):
        # The page shows a scan's extracted text as "What it reads": that
        # file is where its words are, as the site picks it.
        root = Path(self.tmp.name) / 'extracted'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("UPDATE source_files SET role = 'extracted-text' "
                     "WHERE source_id = 's-4f5f215e60' AND role = 'transcript'")
        conn.commit()
        conn.close()
        got = self.st.trace(root, 'sources/s-4f5f215e60.html', 'transcription', out_dir=self.out)
        self.assertIn('documents/census/1880-census-fairview-hartley-household_s-4f5f215e60.txt',
                      _feed_files(got['answer']))

    def test_the_life_map_names_only_the_records_it_draws(self):
        # An undated record and one at a place with no position are not
        # stops on the map, so the trace does not name them behind it.
        root = Path(self.tmp.name) / 'map-stops'
        shutil.copytree(self.root, root)
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO places (id, name, hierarchy) VALUES "
                     "('l-n0p1n00001', 'Nowhere Farm', 'Nowhere Farm, Kansas')")
        conn.executemany(
            "INSERT INTO claims (id, source_id, type, value, status, place_id, date_edtf, "
            "date_min, date_max) VALUES (?, 's-4f5f215e60', 'residence', ?, 'accepted', ?, ?, ?, ?)",
            [('c-und4ted001', 'Thomas lived in Fairview', FAIRVIEW, None, None, None),
             ('c-unp1nned01', 'Thomas lived at Nowhere Farm', 'l-n0p1n00001', '1885',
              '1885-01-01', '1885-12-31')])
        conn.executemany("INSERT INTO claim_persons (claim_id, person_id, position) VALUES (?, ?, 0)",
                         [('c-und4ted001', THOMAS), ('c-unp1nned01', THOMAS)])
        conn.commit()
        conn.close()
        import site_trace
        conn = site_trace._open_index(root)
        try:
            view, _ev = site_trace._site_view(root, self.out, None, conn, 'person', THOMAS)
            self.assertIsNotNone(view)
            try:
                entries = {c['id'] for c, _pos in view._person_map_claims(THOMAS)}
                drawn = view.trace_claims('person', THOMAS, 'life-map', self.out / 'persons')
            finally:
                view.close()
        finally:
            conn.close()
        self.assertTrue(drawn)
        for cid in ('c-und4ted001', 'c-unp1nned01'):
            if cid in entries:          # the map reads it, and leaves it off
                self.assertNotIn(cid, drawn)

    def test_a_spouses_name_in_the_married_row_traces_to_her_record(self):
        got = self._trace(f'persons/{THOMAS}.html', 'Margaret A. Cole')
        answer = got['answer']
        self.assertEqual(answer.get('fact'), 'marriage', answer)
        self.assertIn('fha person rename p-cd795c61e0', answer['edit'])

    def test_the_roles_part_names_a_lodge_membership(self):
        # The roles panel reads membership ties (`relationship` claims) as
        # well as jobs: the trace names what the panel chose, unfiltered.
        answer = self._trace(f'persons/{THOMAS}.html', 'roles')['answer']
        claims = {c['id'] for f in answer['feeds'] for c in f.get('claims') or []}
        self.assertIn('c-4q2p9k3n7m', claims)

    def test_words_of_a_role_trace_to_the_record_not_the_biography(self):
        answer = self._trace(f'persons/{THOMAS}.html', 'Fairview Masonic')['answer']
        self.assertEqual(answer.get('section'), 'roles', answer)
        self.assertIn('c-4q2p9k3n7m', json.dumps(answer['feeds']))
        self.assertNotIn('Biography', answer['edit'])

    def test_an_index_only_answer_says_so(self):
        root = Path(self.tmp.name) / 'index-only'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        answer = self.st.trace(root, f'persons/{THOMAS}.html', '#fact-birth',
                               out_dir=self.out)['answer']
        self.assertIn('search index', json.dumps(answer['feeds']))
        built = self._trace(f'persons/{THOMAS}.html', '#fact-birth')['answer']
        self.assertNotIn('search index', json.dumps(built['feeds']))

    def test_private_words_are_not_where_shown_words_come_from(self):
        # The same sentence sits in a private paragraph of the Biography and
        # in the Stories, which the shared page shows: it is the Story's.
        sentence = 'He kept bees behind the depot every summer.'
        root = Path(self.tmp.name) / 'private-words'
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        rel = conn.execute('SELECT path FROM persons WHERE id = ?',
                           (THOMAS,)).fetchone()[0].replace('\\', '/')
        conn.close()
        text = (self.root / rel).read_text(encoding='utf-8')
        text = text.replace('## Biography\n', f'## Biography\n\n<!-- private -->\n{sentence}\n'
                                              '<!-- /private -->\n', 1)
        text = text.replace('## Stories\n', f'## Stories\n\n{sentence}\n', 1)
        (root / rel).parent.mkdir(parents=True)
        (root / rel).write_text(text, encoding='utf-8')
        site_dir = Path(self.tmp.name) / 'private-words-site'
        (site_dir / 'persons').mkdir(parents=True)
        (site_dir / '.fha-site').write_text('', encoding='utf-8')
        (site_dir / 'persons' / f'{THOMAS}.html').write_text(
            f'<html><body id="{THOMAS}" class="page page-person"><main>'
            '<section id="stories" class="section section-stories">'
            f'<h2 class="section-heading">Stories</h2><p>{sentence}</p></section>'
            '</main></body></html>', encoding='utf-8')
        answer = self.st.trace(root, f'persons/{THOMAS}.html', sentence, out_dir=site_dir)['answer']
        self.assertEqual(answer['feeds'][0].get('heading'), 'Stories', answer)

    def test_a_married_name_is_changed_in_its_own_field(self):
        answer = self._trace('persons/p-cd795c61e0.html', 'Margaret Hartley')['answer']
        self.assertEqual(answer['feeds'][0].get('field'), 'married_name', answer)
        self.assertIn('--field married_name', answer['edit'])

    def _fact_note_claims(self, name, status):
        """The 1850 census's birth claim for Thomas made 1820 (and given
        `status`), against the 1880 census's about 1840: what the facts'
        notes name, as the trace gives it and as the note itself links."""
        root = Path(self.tmp.name) / name
        shutil.copytree(self.root, root)
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("UPDATE claims SET date_edtf = '1820', date_min = '1820-01-01', "
                     "date_max = '1820-12-31', status = ?, reviewed = '2026-06-12' "
                     "WHERE id = 'c-2d5g8j1k4m'", (status,))
        conn.commit()
        conn.close()
        import site_trace
        conn = site_trace._open_index(root)
        try:
            view, _ev = site_trace._site_view(root, self.out, None, conn, 'person', THOMAS)
            self.assertIsNotNone(view)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    named = view.trace_claims('person', THOMAS, 'fact-notes', self.out / 'persons')
                    summary = view._person_summary(THOMAS, self.out / 'persons')
                    view._footnotes, view._footnote_seq = {}, []
                    notes = view._fact_notes(THOMAS, summary, self.out / 'persons')
            finally:
                view.close()
        finally:
            conn.close()
        shown = set()
        for note in notes:
            for part in [note['heading'], *note['lines'], note['tail']]:
                shown.update(re.findall(r'c-[0-9a-z]{10}', str(part)))
        return set(named), shown, notes

    def test_records_that_disagree_are_all_named_behind_the_note(self):
        named, _shown, notes = self._fact_note_claims('disagree', 'accepted')
        self.assertTrue(any('disagree' in str(n['heading']) for n in notes), notes)
        self.assertLessEqual({'c-1b9d4e7a30', 'c-2d5g8j1k4m'}, named)

    def test_a_settled_fact_names_what_its_note_shows(self):
        named, _shown, notes = self._fact_note_claims('settled', 'disputed')
        self.assertTrue(any('Settled' in str(n['heading']) for n in notes), notes)
        self.assertLessEqual({'c-1b9d4e7a30', 'c-2d5g8j1k4m'}, named)

    def _story_and_biography(self, name, *, hide_life_story):
        """Thomas's file with one sentence in both its Biography and its
        Stories, and a page that shows it in Stories (and, unless hidden,
        a Life story with other words)."""
        sentence = 'He walked the line to Plains Junction every spring.'
        root = Path(self.tmp.name) / name
        (root / '.cache').mkdir(parents=True)
        shutil.copy(self.root / '.cache' / 'index.sqlite', root / '.cache' / 'index.sqlite')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        rel = conn.execute('SELECT path FROM persons WHERE id = ?',
                           (THOMAS,)).fetchone()[0].replace('\\', '/')
        conn.close()
        text = (self.root / rel).read_text(encoding='utf-8')
        if hide_life_story:
            text = text.replace('living: false\n', 'living: false\nsite:\n  hide: [life-story]\n', 1)
        text = text.replace('## Biography\n', f'## Biography\n\n{sentence}\n', 1)
        text = text.replace('## Stories\n', f'## Stories\n\n{sentence}\n', 1)
        (root / rel).parent.mkdir(parents=True)
        (root / rel).write_text(text, encoding='utf-8')
        site_dir = Path(self.tmp.name) / f'{name}-site'
        (site_dir / 'persons').mkdir(parents=True)
        (site_dir / '.fha-site').write_text('', encoding='utf-8')
        life = ('' if hide_life_story else
                '<section id="life-story" class="section section-life-story">'
                '<h2 class="section-heading">Life story</h2><p>Other words of his life.</p></section>')
        (site_dir / 'persons' / f'{THOMAS}.html').write_text(
            f'<html><body id="{THOMAS}" class="page page-person"><main>{life}'
            '<section id="stories" class="section section-stories">'
            f'<h2 class="section-heading">Stories</h2><p>{sentence}</p></section>'
            '</main></body></html>', encoding='utf-8')
        return self.st.trace(root, f'persons/{THOMAS}.html', sentence, out_dir=site_dir)['answer']

    def test_words_in_a_hidden_biography_and_a_shown_story_are_the_storys(self):
        answer = self._story_and_biography('hidden-bio', hide_life_story=True)
        self.assertEqual(answer['section'], 'stories')
        self.assertEqual(answer['feeds'][0].get('heading'), 'Stories', answer)
        self.assertNotIn('biography', answer['edit'].lower())

    def test_words_traced_in_the_stories_are_found_under_stories(self):
        answer = self._story_and_biography('both-shown', hide_life_story=False)
        self.assertEqual(answer['section'], 'stories')
        self.assertEqual(answer['feeds'][0].get('heading'), 'Stories', answer)
        self.assertNotIn('--section biography', answer['edit'])

    def test_the_persons_stories_name_their_newspaper_sources_and_the_transcript_rule(self):
        # A clipping under 60 words of its own text is only in Records: the
        # trace says so, so the owner knows the fix is a transcript.
        feeds = self.st.TRACE['person']['stories'].feeds
        news = [f for f in feeds if f.what == 'newspaper']
        self.assertEqual(len(news), 1)
        self.assertIn('newspaper sources about this person', news[0].words)
        self.assertIn('60 or more words', news[0].words)
        self.assertIn('stays in Records', news[0].words)

    def test_a_home_known_only_from_a_census_names_that_census(self):
        # A new town on the place strip gets a home row, "Living in ...",
        # citing the census that puts him there (TOOLING §12, "Life at a
        # glance: one row per fact"): the trace names that census behind the
        # timeline too.
        root = Path(self.tmp.name) / 'census-home'
        shutil.copytree(self.root, root)
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO places (id, name, hierarchy) VALUES "
                     "('l-c3nsush0me', 'Prairie Hollow', 'Prairie Hollow, Kansas')")
        conn.execute("INSERT INTO claims (id, source_id, type, value, status, place_id, date_edtf, "
                     "date_min, date_max) VALUES ('c-c3nsus1895', 's-4f5f215e60', 'census', "
                     "'Thomas in the household', 'accepted', 'l-c3nsush0me', '1895', "
                     "'1895-01-01', '1895-12-31')")
        conn.execute("INSERT INTO claim_persons (claim_id, person_id, position) VALUES "
                     "('c-c3nsus1895', ?, 0)", (THOMAS,))
        conn.commit()
        conn.close()
        import site_trace
        conn = site_trace._open_index(root)
        try:
            view, _ev = site_trace._site_view(root, self.out, None, conn, 'person', THOMAS)
            self.assertIsNotNone(view)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    named = view.trace_claims('person', THOMAS, 'timeline', self.out / 'persons')
                    page_dir = self.out / 'persons'
                    rows = view.trace_timeline_rows(THOMAS, page_dir)
            finally:
                view.close()
        finally:
            conn.close()
        lines = [r for r in rows if r['words'] == 'Living in Prairie Hollow']
        self.assertTrue(lines, rows)          # the page's row, standing for the census
        self.assertEqual(lines[0]['rule'], 'home')
        self.assertIn('c-c3nsus1895', lines[0]['claims'])
        self.assertIn('c-c3nsus1895', named)

    def test_an_event_held_at_a_place_names_its_claims_behind_the_timeline(self):
        # A place's timeline has a line for each event held there, citing
        # the event's records, whatever place those records name.
        easton = 'l-hs0wwyd15z'
        import site_trace
        conn = site_trace._open_index(self.root)
        try:
            view, _ev = site_trace._site_view(self.root, self.out, None, conn, 'place', easton)
            self.assertIsNotNone(view)
            try:
                eid, held = next((e, v) for e, v in view.event_views.items() if v.claims)
                try:
                    held.place = easton
                except AttributeError:
                    import dataclasses
                    view.event_views[eid] = held = dataclasses.replace(held, place=easton)
                with contextlib.redirect_stdout(io.StringIO()):
                    named = view.trace_claims('place', easton, 'timeline', self.out / 'places')
            finally:
                view.close()
        finally:
            conn.close()
        self.assertLessEqual(set(held.claims), set(named))

    def _translated_source(self, name):
        """The 1880 census page with a translation under its transcription,
        as source.html draws it, and the translation attached to the source
        (its words those of a claim of the source too)."""
        root = Path(self.tmp.name) / name
        shutil.copytree(self.root, root)
        rel = 'documents/census/hartley-1880-translation.txt'
        (root / rel).write_text('Hartley household residing in Fairview, seven persons.\n', encoding='utf-8')
        conn = sqlite3.connect(root / '.cache' / 'index.sqlite')
        conn.execute("INSERT INTO source_files (source_id, path, role, is_primary) VALUES "
                     "('s-4f5f215e60', ?, 'translation', 0)", (rel,))
        conn.commit()
        conn.close()
        site_dir = Path(self.tmp.name) / f'{name}-site'
        (site_dir / 'sources').mkdir(parents=True)
        (site_dir / '.fha-site').write_text('', encoding='utf-8')
        (site_dir / 'sources' / 's-4f5f215e60.html').write_text(
            '<html><body id="s-4f5f215e60" class="page page-source"><main>'
            '<section id="transcription" class="section section-transcription">'
            '<h2 class="section-heading">What it reads</h2><p>The household of Thomas.</p>'
            '<div data-text="translation"><h3 id="translation" data-text-head>Translation</h3>'
            '<p>Hartley household residing in Fairview, seven persons.</p></div></section>'
            '</main></body></html>', encoding='utf-8')
        return root, site_dir, rel

    def test_the_translation_anchor_traces_to_the_translation_file(self):
        root, site_dir, rel = self._translated_source('translation-anchor')
        answer = self.st.trace(root, 'sources/s-4f5f215e60.html', '#translation',
                               out_dir=site_dir)['answer']
        self.assertEqual(answer['section'], 'translation', answer)
        self.assertIn(rel, _feed_files(answer))

    def test_translated_words_trace_to_the_translation_file(self):
        root, site_dir, rel = self._translated_source('translation-words')
        # The same words are a claim's value in the source record: the
        # translation shown here is still where they come from.
        answer = self.st.trace(root, 'sources/s-4f5f215e60.html',
                               'Hartley household residing in Fairview', out_dir=site_dir)['answer']
        self.assertEqual(answer['section'], 'translation', answer)
        self.assertEqual(answer['feeds'][0].get('file'), rel, answer)

    def test_options_between_the_page_and_the_words(self):
        code, out, err = _run('trace', f'persons/{THOMAS}.html', '--json', 'life-story',
                              '--root', str(self.root), '--out', str(self.out))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['answer']['section'], 'life-story')


def _commands(edit: str) -> list[tuple[list[str], list[str]]]:
    """Each `fha ...` command an edit line names: (its words, its --flags)."""
    out = []
    for chunk in edit.split('fha ')[1:]:
        words = []
        for token in chunk.split():
            word = token.rstrip('`.,;:)')
            if not re.fullmatch(r'[a-z][a-z-]*', word):
                break
            words.append(word)
            if word != token:
                break
        flags = re.findall(r'(?<![\w-])(--[a-z][a-z-]*)', chunk.split(';')[0])
        out.append((words, flags))
    return out


def _parser_for(parser, words: list[str]):
    """The sub-parser `fha WORDS` reaches, and how many words it took."""
    import argparse
    used = 0
    for word in words:
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or word not in subs[0].choices:
            break
        parser = subs[0].choices[word]
        used += 1
    return parser, used


def _flags(parser) -> set[str]:
    return {s for a in parser._actions for s in a.option_strings}


def _file_verbs(rel: str) -> list[str]:
    """The commands that write file `rel`: an edit for words found there
    must name the file itself or one of these."""
    m = re.search(r'_([psle]-[0-9a-z]+)\.md$', rel)
    rid = m.group(1) if m else None
    if rel == 'places/places.yaml':
        return ['fha places set', 'fha places edit-note', 'fha places note']
    if rel == 'notes/home.md':
        return ['fha site home']
    if rel == 'fha.yaml':
        return ['fha site set']
    if rel == 'notes/discoveries.md':
        return ['fha confirm discovery']
    if rel.startswith('notes/narratives/'):
        return [f'fha story {v} {Path(rel).stem}' for v in ('set', 'edit', 'edit-note', 'note')]
    if rid and rid.startswith('p-'):
        return [f'fha person {v} {rid}' for v in (
            'rename', 'aka', 'tag', 'edit', 'edit-note', 'note', 'estimate')]
    if rid and rid.startswith('s-'):
        return [f'fha source {v} {rid}' for v in ('set-display-title', 'set-display-note', 'set-title', 'edit-note')] + ['review-claims']
    if rid and rid.startswith('e-'):
        return [f'fha event {v} {rid}' for v in ('edit', 'edit-note', 'note')]
    return []


class TraceEditTests(unittest.TestCase):
    """Every edit line the trace gives names the file the words were found
    in (or a command that writes that file), and every command it names is
    one fha has, with flags it takes: following the line never fails and
    never changes a different record."""

    PAGES = (f'persons/{THOMAS}.html', f'places/{FAIRVIEW}.html', 'sources/s-4f5f215e60.html',
             'events/e-5h4rq3mh5j.html', 'stories/how-the-hartleys-came-to-fairview.html',
             'index.html')

    @classmethod
    def setUpClass(cls):
        import fha
        import site_trace
        cls.st = site_trace
        cls.parser = fha.build_full_parser()
        cls.root, cls.out = _built()
        cls.answers = []
        for page in cls.PAGES:
            if not (cls.out / page).is_file():
                continue
            got = site_trace.trace(cls.root, page, out_dir=cls.out)
            cls.answers += [(page, None, a) for a in got['sections'] + got['parts']]
            parsed = site_trace.read_page(cls.out / page)
            text = parsed.text()
            seen, spans, start = set(), [], 0
            for i in range(1, len(text) + 1):
                if i == len(text) or parsed.ctx_of[i] != parsed.ctx_of[start]:
                    chunk = text[start:i].strip(' ,.;:')
                    if len(chunk) >= 8 and chunk not in seen and parsed.ctx_of[start] >= 0:
                        seen.add(chunk)
                        spans.append(chunk)
                    start = i
            for words in spans[:40]:
                got = site_trace.trace(cls.root, page, words, out_dir=cls.out)
                if got['answer']:
                    cls.answers.append((page, words, got['answer']))

    def test_a_linked_name_traces_to_that_records_name(self):
        got = self.st.trace(self.root, f'places/{FAIRVIEW}.html', 'Thomas Edward Hartley',
                            out_dir=self.out)
        answer = got['answer']
        self.assertEqual(answer['how'], 'exact')
        feed = answer['feeds'][0]
        self.assertTrue(feed['file'].endswith(f'_{THOMAS}.md'), feed)
        self.assertEqual(feed.get('field'), 'name')
        self.assertIn(f'fha person rename {THOMAS}', answer['edit'])
        self.assertNotIn('story set', answer['edit'])

    def test_a_reader_title_and_note_trace_to_their_own_lines_and_commands(self):
        # The lodge roster carries display_title: and display_note:, so its
        # heading and the sentence under it are not the filing title's.
        got = self.st.trace(self.root, 'sources/s-3m7k9n2p4q.html', out_dir=self.out)
        by_edit = {a['edit']: a for a in got['parts']}
        title = next((a for e, a in by_edit.items() if 'set-display-title' in e), None)
        note = next((a for e, a in by_edit.items() if 'set-display-note' in e), None)
        self.assertIsNotNone(title, [a['edit'] for a in got['parts']])
        self.assertIsNotNone(note, [a['edit'] for a in got['parts']])
        self.assertIn('display_title', ' '.join(f.get('what', '') for f in title['feeds']))
        self.assertIn('display_note', ' '.join(f.get('what', '') for f in note['feeds']))

    def test_every_command_named_exists_with_its_flags(self):
        self.assertTrue(self.answers)
        for page, words, answer in self.answers:
            for cmd, flags in _commands(answer['edit']):
                with self.subTest(page=page, words=words, cmd=' '.join(cmd), edit=answer['edit']):
                    parser, used = _parser_for(self.parser, cmd)
                    self.assertGreater(used, 0)
                    self.assertLessEqual(set(flags) - {'--help'}, _flags(parser))

    def test_every_found_hit_edit_matches_its_file(self):
        checked = 0
        for page, words, answer in self.answers:
            if not words or answer.get('how') != 'exact':
                continue
            feed = answer['feeds'][0]
            rel = feed.get('file')
            if not rel or feed.get('kind') == 'claims':
                continue
            checked += 1
            with self.subTest(page=page, words=words, file=rel, edit=answer['edit']):
                verbs = _file_verbs(rel)
                self.assertTrue(rel in answer['edit'] or any(v in answer['edit'] for v in verbs))
        self.assertGreater(checked, 5)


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
