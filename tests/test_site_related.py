"""test_site_related.py - the "How are two people related?" page (#613,
TOOLING §12 "How are two people related? page").

A cousin picks two people on related.html and reads how they are related in
the words `fha relate` uses, with a tree of only the people who connect
them. The browser works the answer out (vendor/fha-relate.js) from the
Charts page's data file and data/related-data.js, so the JavaScript engine
must give `fha relate`'s words: these tests run it and `_lib`'s engine over
the same graphs, every ordered pair, and compare every field.

The data files are the shared site's family after its privacy rules
(SPEC §21): a living adult on the path between two people who have died is
a "Private" card and nothing else, and a living child or a by-request person
is not in them. A sentence that has to mention a Private card never names
them. The JavaScript runs in node where node is installed.
"""
from __future__ import annotations

import contextlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site_charts import _ChartsBase  # noqa: E402
from test_site import site  # noqa: E402

import _lib  # noqa: E402
from _lib import (KinshipGraph, is_genetic_parent_subtype, kinship_answer,  # noqa: E402
                  kinship_path, _kin_bounds, _kinship_graph_from_rows)

ROOT = Path(__file__).resolve().parents[1]
RELATE_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-relate.js'
WORDS = ROOT / 'tests' / 'fixtures' / 'relate-golden' / 'kinship-words.json'
EXAMPLE = ROOT / 'example-archive'
HAS_NODE = shutil.which('node') is not None


# How a sentence on the relationship page names a Private card it has to mention ("may
# instead have been a living relative's wife"). A Private card is never named.
RELATE_PRIVATE_NAME = 'a living relative'


def relate_kin_graph(chart: dict, extra: dict) -> KinshipGraph:
    """The family graph the relationship page works on, built from the two
    files it loads: `data/chart-data.js` (everyone, with parents and
    husbands or wives) and `data/related-data.js` (dates and half-sibling
    records). `vendor/fha-relate.js` builds the same graph from the same
    files by the same steps, so its answers are `fha relate`'s answers for
    that graph; these tests run both over every pair to keep it so.

    The rows go through `_lib`'s one rule (`_kinship_graph_from_rows`) in
    the order `kin_graph` reads the index (person, kind of tie, other
    person), because the shortest chain takes the first of two equal ones
    it meets. An unsourced guess (mark 'h', the workbench) is left out, as
    `fha relate` leaves it out. A Private card is "a living relative" with
    no sex, and a marriage's dates are already (earliest, latest) days."""
    people = chart.get('people') or {}
    dates = {}
    for a, b, s_lo, s_hi, e_lo, e_hi in extra.get('marriages') or []:
        dates[frozenset((a, b))] = ((s_lo, s_hi), (e_lo, e_hi))
    rows: list[dict] = []
    for key, person in people.items():
        for tie in person.get('p') or []:
            if len(tie) > 2 and tie[2] == 'h':
                continue
            sub = tie[1] or None
            rows.append({'person_id': key, 'rel': 'parent', 'other_id': tie[0], 'subtype': sub})
            rows.append({'person_id': tie[0], 'rel': 'child', 'other_id': key, 'subtype': sub})
        for tie in person.get('sp') or []:
            if len(tie) > 2 and tie[2] == 'h':
                continue
            start, end = dates.get(frozenset((key, tie[0])), (None, None))
            rows.append({'person_id': key, 'rel': 'spouse', 'other_id': tie[0],
                         'date_start': start, 'date_end': end})
    rows = [r for r in rows if r['person_id'] in people and r['other_id'] in people]
    rows.sort(key=lambda r: (r['person_id'], r['rel'], r['other_id']))
    named = {key: {'name': RELATE_PRIVATE_NAME if p.get('pv') else (p.get('n') or key),
                   'sex': '' if p.get('pv') else str(p.get('s') or '').upper()}
             for key, p in people.items()}
    graph = _kinship_graph_from_rows(named, rows)
    graph.half_sibling_pairs = {frozenset(pair) for pair in extra.get('half') or []}
    return graph


def relate_life(extra: dict):
    """The `life` callable `marriage_answer`'s step-parent date rule reads,
    from `data/related-data.js`: each person's birth and death as
    (earliest, latest) days, or None when nothing is written for them."""
    life = extra.get('life') or {}

    def read(key: str):
        got = life.get(key)
        if not got:
            return None
        return {'born': (got[0], got[1]),
                'died': (got[2], got[3]) if len(got) > 2 else None}
    return read


def _node_skip_reason(has_node: bool, env) -> str | None:
    """Why the tests that run the page's script are skipped, or None to run
    them. They skip on a machine without node, but never in CI (the `CI`
    variable set): there a skip would let the browser's answers drift from
    `fha relate` with every check green, so they run and fail instead."""
    if has_node or env.get('CI'):
        return None
    return 'node is not installed'


def needs_node(obj):
    """Skip a test or class without node, except in CI (`_node_skip_reason`)."""
    reason = _node_skip_reason(HAS_NODE, os.environ)
    return unittest.skip(reason)(obj) if reason else obj


def _node(script: str, payload) -> object:
    """Run `script` in node with fha-relate.js as `R` and `payload` as
    `data` (sent on stdin, so a large payload fits); the script answers with
    `out(value)`. Keys starting with "_" (the engine's notes for drawing the
    tree) are left out of the answer."""
    if not HAS_NODE:
        raise AssertionError('node is not installed, and these tests must run in CI: '
                             'install node (https://nodejs.org) on the runner.')
    prelude = ("const R = require(process.argv[1]); let raw = '';"
               "process.stdin.on('data', d => { raw += d; });"
               "process.stdin.on('end', () => { const data = JSON.parse(raw);"
               "const out = v => process.stdout.write(JSON.stringify(v, (k, x) => "
               "k.startsWith('_') ? undefined : x));")
    r = subprocess.run(['node', '-e', prelude + script + '});', str(RELATE_JS)],
                       input=json.dumps(payload), capture_output=True, text=True,
                       encoding='utf-8')
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


_JS_ANSWERS = """
out(data.map(c => {
  const g = R.buildGraph(c.chart, c.extra);
  const res = {};
  c.pairs.forEach(([a, b]) => {
    const k = R.kinshipAnswer(g, a, b, c.extra.life);
    res[a + ' ' + b] = {blood: k.blood, by_marriage: k.by_marriage, path: R.kinshipPath(g, a, b)};
  });
  return res;
}));
"""


def _py_answers(case: dict) -> dict:
    """`_lib`'s answers for every pair of a case, on the graph the page's
    data files make (`relate_kin_graph`)."""
    graph = relate_kin_graph(case['chart'], case['extra'])
    life = relate_life(case['extra'])
    out = {}
    for a, b in case['pairs']:
        ans = kinship_answer(graph, a, b, life=life)
        out[f'{a} {b}'] = {'blood': ans['blood'], 'by_marriage': ans['by_marriage'],
                           'path': kinship_path(graph, a, b)}
    return json.loads(json.dumps(out))


def _every_pair(chart: dict) -> list[list[str]]:
    keys = sorted(chart['people'])
    return [[a, b] for a in keys for b in keys]


def _case_from_edges(people, parent_edges=(), spouse_edges=(), social_edges=(),
                     half_sibling_pairs=()) -> dict:
    """A hand-built `KinshipGraph.from_edges` graph as the page's two data
    files would carry it. Friend and neighbour ties are not family ties and
    are not in the files."""
    chart: dict[str, dict] = {}

    def person(pid):
        if pid not in chart:
            p = people.get(pid) or {}
            sex = str(p.get('sex') or '').strip().lower()[:1]
            chart[pid] = {'n': p.get('name') or pid, 's': sex if sex in ('m', 'f') else '', 'y': ''}
        return chart[pid]

    for pid in people:
        person(pid)
    for child, parent, subtype in parent_edges:
        person(parent)
        nature = '' if is_genetic_parent_subtype(subtype) else str(subtype).strip().lower()
        ties = person(child).setdefault('p', [])
        if not any(t[0] == parent for t in ties):
            ties.append([parent, nature, ''])
    marriages = []
    for a, b, start, end in spouse_edges:
        for x, y in ((a, b), (b, a)):
            ties = person(x).setdefault('sp', [])
            if not any(t[0] == y for t in ties):
                ties.append([y, ''])
        if not any({m[0], m[1]} == {a, b} for m in marriages):
            marriages.append([a, b, *_kin_bounds(start), *_kin_bounds(end)])
    chart_data = {'people': chart, 'start': next(iter(chart), '')}
    extra = {'version': 1, 'home': '', 'life': {}, 'marriages': marriages,
             'half': sorted(sorted(p) for p in half_sibling_pairs)}
    return {'chart': chart_data, 'extra': extra, 'pairs': _every_pair(chart_data)}


def _kinship_test_graphs() -> list[dict]:
    """Every graph tests/test_kinship.py builds by hand, as cases: the
    cousins, half and double cousins, cousin marriages, in-laws, step and
    adoptive ties that test pins for `fha relate`."""
    import test_kinship
    seen: list[dict] = []
    original = KinshipGraph.from_edges

    def record(people, parent_edges=(), spouse_edges=(), social_edges=(),
               half_sibling_pairs=()):
        seen.append(_case_from_edges(people, tuple(parent_edges), tuple(spouse_edges),
                                     tuple(social_edges), tuple(half_sibling_pairs)))
        return original(people, parent_edges, spouse_edges, social_edges, half_sibling_pairs)

    suite = unittest.defaultTestLoader.loadTestsFromModule(test_kinship)
    with mock.patch.object(KinshipGraph, 'from_edges', staticmethod(record)), \
            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    return seen


def _step_cases() -> list[dict]:
    """A father's two wives and their children, with dates, so every branch
    of the step-parent date rule is asked: a wife whose marriage ended
    before the child was born, one married after the child died, one whose
    marriage ran over the birth, one with no dates, and the children of two
    marriages as step-siblings."""
    cases = []
    for start, end, born, died in (
            (('1880-01-01', '1880-12-31'), ('1890-01-01', '1890-12-31'), '1900', None),
            (('1925-01-01', '1925-12-31'), (None, None), '1900', '1920'),
            (('1895-01-01', '1895-12-31'), ('1930-01-01', '1930-12-31'), '1900', '1960'),
            ((None, None), (None, None), '1900', None),
            ((None, None), (None, None), None, None)):
        people = {'p-father': {'n': 'Calvin Hartley', 's': 'm', 'y': '',
                               'sp': [['p-wife1', ''], ['p-wife2', '']]},
                  'p-wife1': {'n': 'Harriet Webb', 's': 'f', 'y': '', 'sp': [['p-father', '']]},
                  'p-wife2': {'n': 'Louisa Denton', 's': 'f', 'y': '',
                              'sp': [['p-father', ''], ['p-other', '']]},
                  'p-other': {'n': 'Edwin Pryor', 's': 'm', 'y': '', 'sp': [['p-wife2', '']]},
                  'p-child': {'n': 'Warren Hartley', 's': 'm', 'y': '',
                              'p': [['p-father', '', ''], ['p-wife1', '', '']]},
                  'p-nora': {'n': 'Nora Pryor', 's': 'f', 'y': '',
                             'p': [['p-wife2', '', ''], ['p-other', '', '']]},
                  'p-ada': {'n': 'Ada Hartley', 's': 'f', 'y': '',
                            'p': [['p-father', '', ''], ['p-wife2', 'step', '']]}}
        life = {}
        if born:
            life['p-child'] = [f'{born}-01-01', f'{born}-12-31'] + (
                [f'{died}-01-01', f'{died}-12-31'] if died else [])
            life['p-nora'] = [f'{born}-01-01', f'{born}-12-31']
            life['p-ada'] = [f'{born}-06-01', f'{born}-06-01']
        chart = {'people': people, 'start': 'p-father'}
        extra = {'version': 1, 'home': 'p-father', 'life': life, 'half': [],
                 'marriages': [['p-father', 'p-wife2', *start, *end],
                               ['p-father', 'p-wife1', '1870-01-01', '1870-12-31', None, None],
                               ['p-other', 'p-wife2', '1850-01-01', '1850-12-31',
                                '1860-01-01', '1860-12-31']]}
        cases.append({'chart': chart, 'extra': extra, 'pairs': _every_pair(chart)})
    return cases


@needs_node
class EngineMatchesFhaRelateTests(unittest.TestCase):
    """The page's engine gives `_lib`'s answer, every field, for every pair
    of every graph."""

    def _assert_same(self, cases):
        js = _node(_JS_ANSWERS, cases)
        self.assertEqual(len(js), len(cases))
        for case, got in zip(cases, js):
            want = _py_answers(case)
            for pair, answer in want.items():
                with self.subTest(pair=pair):
                    self.assertEqual(got.get(pair), answer)

    def test_every_graph_test_kinship_builds(self):
        cases = _kinship_test_graphs()
        self.assertGreater(len(cases), 20)
        self._assert_same(cases)

    def test_step_parent_dates(self):
        cases = _step_cases()
        self._assert_same(cases)
        # The rule's own outcomes are there to be matched.
        words = json.dumps([_py_answers(c) for c in cases])
        for word in ('earlier wife', 'later wife', 'stepmother', 'stepson', 'stepsister',
                     'stepdaughter', "aren't all recorded"):
            with self.subTest(word=word):
                self.assertIn(word, words)

    def test_word_table(self):
        grid = json.loads(WORDS.read_text(encoding='utf-8'))
        got = _node("out(Object.fromEntries(Object.keys(data).map(k => { const [a, b, s] = k.split(' ');"
                    "return [k, R.kinshipWord(+a, +b, s || '')]; })));", grid)
        self.assertEqual(got, grid)

    def test_half_and_double_words(self):
        cases = []
        for half in (True, False):
            for dbl in (True, False):
                cases.append([half, dbl])
        got = _node("out(data.map(([h, d]) => [R.kinshipWord(1, 1, 'F', h, d), R.kinshipWord(2, 3, 'M', h, d),"
                    "R.kinshipWord(3, 3, '', h, d), R.kinshipWord(1, 4, 'M', h, d)]));", cases)
        want = [[_lib.kinship_word(1, 1, 'F', half=h, double=d), _lib.kinship_word(2, 3, 'M', half=h, double=d),
                 _lib.kinship_word(3, 3, '', half=h, double=d), _lib.kinship_word(1, 4, 'M', half=h, double=d)]
                for h, d in cases]
        self.assertEqual(got, want)


@needs_node
@unittest.skipUnless(EXAMPLE.is_dir(), 'example-archive not present')
class ExampleArchiveTests(unittest.TestCase):
    """On example-archive the page gives `fha relate`'s words for every pair
    it can be asked about, on the shared build and the owner's preview."""

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'arc'
        shutil.copytree(EXAMPLE, cls.root, ignore=shutil.ignore_patterns('.cache', 'generated'))
        cls.cfg = site.load_fha_yaml(cls.root)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(cls.root, cls.cfg)
            cls.data = {}
            for linked in (False, True):
                out = Path(cls._tmp.name) / ('linked' if linked else 'shared')
                site.run_site(cls.root, out, linked=linked)
                cls.data[linked] = tuple(cls._load(out, name) for name in
                                         ('chart-data.js', 'related-data.js'))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @staticmethod
    def _load(out: Path, name: str) -> dict:
        text = (out / 'data' / name).read_text(encoding='utf-8')
        return json.loads(text[text.index('=') + 1:].strip().rstrip(';'))

    def test_engine_matches_lib_on_both_builds(self):
        for linked in (False, True):
            chart, extra = self.data[linked]
            case = {'chart': chart, 'extra': extra, 'pairs': _every_pair(chart)}
            got = _node(_JS_ANSWERS, [case])[0]
            for pair, answer in _py_answers(case).items():
                with self.subTest(linked=linked, pair=pair):
                    self.assertEqual(got.get(pair), answer)

    def test_preview_words_are_fha_relates(self):
        import relate
        chart, extra = self.data[True]
        case = {'chart': chart, 'extra': extra, 'pairs': _every_pair(chart)}
        got = _node(_JS_ANSWERS, [case])[0]
        checked = 0
        for a, b in case['pairs']:
            result = relate.run_relate(self.root, self.cfg, a, b)
            if not result.ok:
                continue
            want, mine = result.data, got[f'{a} {b}']
            with self.subTest(pair=(a, b)):
                for key in ('blood', 'by_marriage'):
                    self.assertEqual(bool(mine[key]), bool(want[key]))
                    if want[key]:
                        for field in ('relationship', 'note', 'hedge', 'explain'):
                            self.assertEqual(mine[key].get(field), want[key].get(field))
            checked += 1
        self.assertGreater(checked, 100)


class _RelatedBase(_ChartsBase):

    def _root(self, pid='p-aaaaaaaaaa'):
        (self.archive_root / 'fha.yaml').write_text(f'roots: {{}}\nroot_person: {pid}\n',
                                                    encoding='utf-8')

    def _died(self, pid, date):
        sid, cid = 's-d' + pid[3:], 'c-d' + pid[3:]
        self._seed_source(sid, 'Death', source_type='vital-record')
        self._seed_claim(cid, sid, 'death', 'Died', date_edtf=date, persons=(pid,),
                         roles={pid: 'deceased'})

    def _line_family(self):
        """Thomas and Margaret, who have died; their living son Walter (a
        grown man) and his living wife Ruth; Walter and Ruth's baby, who
        died in 1976; Walter's living little girl; Thomas's daughter Ellen,
        who has died; and a brother who asked to be left out."""
        self._root()
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', sex='F')
        self._seed_person('p-cccccccccc', 'Walter Hartley', surname='Hartley', living='true')
        self._seed_person('p-dddddddddd', 'Ruth Webb', surname='Webb', sex='F', living='true')
        self._seed_person('p-eeeeeeeeee', 'Baby Hartley', surname='Hartley', sex='F')
        self._seed_person('p-ffffffffff', 'Little Hartley', surname='Hartley', sex='F',
                          living='true')
        self._seed_person('p-gggggggggg', 'Hidden Hartley', surname='Hartley',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-hhhhhhhhhh', 'Ellen Hartley', surname='Hartley', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1871-02-15')
        self._spouses('p-cccccccccc', 'p-dddddddddd', '1972-06-01', claim_id='c-ssssssssss')
        for kid, parents in (('p-cccccccccc', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-hhhhhhhhhh', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-gggggggggg', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-eeeeeeeeee', ('p-cccccccccc', 'p-dddddddddd')),
                             ('p-ffffffffff', ('p-cccccccccc',))):
            for par in parents:
                self._parent(kid, par)
        self._born('p-aaaaaaaaaa', '1840')
        self._born('p-cccccccccc', '1950')
        self._born('p-dddddddddd', '1952')
        self._born('p-eeeeeeeeee', '1975')
        self._died('p-eeeeeeeeee', '1976')
        self._born('p-ffffffffff', '2018')

    def _relate_data(self) -> dict:
        text = self._read('data/related-data.js')
        self.assertTrue(text.startswith('window.FHA_RELATE = '))
        return json.loads(text[len('window.FHA_RELATE = '):].rstrip().rstrip(';'))

    def _render(self, state: dict) -> dict:
        payload = {'chart': self._data(), 'extra': self._relate_data(), 'state': state}
        return _node("const g = R.buildGraph(data.chart, data.extra);"
                     "const st = Object.assign({a: '', b: '', c: '', r: 0}, data.state);"
                     "out(R.render(data.chart, data.extra, g, st));", payload)


class RelatedPageTests(_RelatedBase):

    def test_page_is_built_and_linked_from_charts_people_and_home(self):
        self._line_family()
        self._run(linked=False)
        page = self._read('related.html')
        for part in ('How are two people related?', 'First person', 'Second person', 'Swap',
                     'Add a third person', '<script src="data/chart-data.js"></script>',
                     '<script src="data/related-data.js"></script>',
                     '<script src="vendor/fha-relate.js"></script>'):
            self.assertIn(part, page)
        self.assertTrue((self.out_dir / 'vendor' / 'fha-relate.js').is_file())
        for other in ('charts.html', 'people.html', 'index.html'):
            with self.subTest(page=other):
                self.assertIn('href="related.html"', self._read(other))

    def test_with_search_off_no_index_page_offers_the_page(self):
        # Without the site's list of names nobody can be picked, so the
        # People, home and Charts pages do not offer the page.
        self._line_family()
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: p-aaaaaaaaaa\nsite:\n  search: false\n', encoding='utf-8')
        self._run(linked=False)
        self.assertTrue((self.out_dir / 'related.html').is_file())
        for other in ('charts.html', 'people.html', 'index.html'):
            with self.subTest(page=other):
                self.assertNotIn('related.html', self._read(other))

    def test_shared_page_says_living_people_are_not_included(self):
        self._line_family()
        self._run(linked=False)
        self.assertIn('Living people are not included, so start from a parent or grandparent '
                      'who has died.', self._read('related.html'))
        self._run(linked=True)
        self.assertNotIn('Living people are not included', self._read('related.html'))

    def test_no_page_without_anyone_to_chart(self):
        self._seed_person('p-aaaaaaaaaa', 'Only Living', surname='Bell', living='true')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'related.html').exists())
        self.assertNotIn('related.html', self._read('people.html'))

    def test_a_rebuild_clears_related_html_once(self):
        self._line_family()
        self._run(linked=False)
        conn = site.open_index_db(self.archive_root, site._REQUIRED_TABLES, strict=False)
        try:
            builder = site._SiteBuilder(conn, self.archive_root,
                                        site.load_fha_yaml(self.archive_root, strict=False),
                                        self.out_dir, linked=False)
            self.assertEqual(builder.reset_preview().count('related.html'), 1)
        finally:
            conn.close()

    def test_without_script_the_page_lists_the_home_persons_relatives(self):
        self._line_family()
        self._run(linked=False)
        page = self._read('related.html')
        self.assertIn('Choosing two people needs JavaScript', page)
        self.assertIn('data-relate-fallback', page)
        fallback = html.unescape(page[page.index('data-relate-fallback'):])
        self.assertIn('Ellen Hartley', fallback)
        self.assertIn("Thomas Hartley's daughter", fallback)
        self.assertIn('Baby Hartley', fallback)
        self.assertIn("Thomas Hartley's granddaughter", fallback)
        for leak in ('Walter', 'Ruth', 'Little Hartley', 'Hidden'):
            self.assertNotIn(leak, page)
        # The note names the home person once and says it plainly.
        note = fallback[fallback.index('<p class="note">'):fallback.index('</p>')]
        self.assertEqual(note.count('Thomas Hartley'), 1)
        # His wife is near family: listed with his daughter, before his
        # granddaughter.
        self.assertIn("Thomas Hartley's wife", fallback)
        self.assertLess(fallback.index('Margaret Cole'), fallback.index('Baby Hartley'))

    def test_a_person_page_leaves_the_answer_to_this_page(self):
        # The owner: how someone is related to the home person is shown only
        # here, when a reader asks; a person page neither says it nor links
        # to an answer chosen for them.
        self._line_family()
        self._run(linked=False)
        page = self._read('persons/p-eeeeeeeeee.html')
        self.assertNotIn("'s granddaughter", page)
        self.assertNotIn('See how', page)
        self.assertNotIn('related.html#a=', page)


class RelatedDataPrivacyTests(_RelatedBase):
    """Nothing the shared build withholds reaches data/related-data.js, and
    nothing in it is about a Private card."""

    def test_living_and_by_request_people_leave_no_trace(self):
        self._line_family()
        self._run(linked=False)
        text = self._read('data/related-data.js') + self._read('data/chart-data.js')
        for leak in ('Walter', 'Ruth', 'Webb', 'Little', 'Hidden', '1950', '1952', '1972',
                     '2018', 'p-cccccccccc', 'p-dddddddddd', 'p-ffffffffff', 'p-gggggggggg'):
            with self.subTest(leak=leak):
                self.assertNotIn(leak, text)
        data = self._relate_data()
        self.assertEqual(data['home'], 'p-aaaaaaaaaa')
        self.assertTrue(all(not k.startswith('x') for k in data['life']))
        # The fixture's records give each date's first day only.
        self.assertEqual(data['life']['p-eeeeeeeeee'], ['1975-01-01', None, '1976-01-01', None])
        for m in data['marriages']:
            self.assertFalse(m[0].startswith('x') or m[1].startswith('x'))
        # Walter and Ruth are two Private cards: no tie between them is written.
        chart = self._data()
        private = {k for k, v in chart['people'].items() if v.get('pv')}
        self.assertEqual(len(private), 2)
        for key in private:
            self.assertFalse(any(t[0] in private for t in chart['people'][key].get('sp', [])))

    def test_a_sealed_birth_record_dates_nobody(self):
        self._line_family()
        self._seed_source('s-sealedbrth', 'Sealed birth', source_type='vital-record', restricted=1)
        self._seed_claim('c-sealedbrth', 's-sealedbrth', 'birth', 'Born', date_edtf='1873',
                         persons=('p-hhhhhhhhhh',), roles={'p-hhhhhhhhhh': 'child'})
        self._run(linked=False)
        self.assertNotIn('p-hhhhhhhhhh', self._relate_data()['life'])
        self.assertNotIn('1873', self._read('data/related-data.js'))
        self._run(linked=True)
        self.assertEqual(self._relate_data()['life']['p-hhhhhhhhhh'][0], '1873-01-01')

    def test_a_sealed_divorce_does_not_date_a_marriage(self):
        self._line_family()
        self._seed_source('s-sealeddiv', 'Sealed divorce', source_type='court', restricted=1)
        self._seed_claim('c-sealeddiv', 's-sealeddiv', 'divorce', 'Divorced', date_edtf='1880',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        # The marriage itself rests on a record the site may show.
        self._seed_source('s-marriage1', 'Marriage register', source_type='church-record')
        self._seed_claim('c-marriage1', 's-marriage1', 'marriage', 'Married', date_edtf='1871-02-15',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self.conn.execute("UPDATE relationships SET claim_id = 'c-marriage1' WHERE rel = 'spouse' "
                          "AND person_id IN ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')")
        self.conn.execute("UPDATE relationships SET date_end = '1880-01-01' WHERE rel = 'spouse' "
                          "AND person_id IN ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')")
        self._run(linked=False)
        thomas = [m for m in self._relate_data()['marriages'] if 'p-aaaaaaaaaa' in m[:2]]
        self.assertEqual(len(thomas), 1)
        self.assertEqual(thomas[0][4:], [None, None])
        self.assertNotIn('1880', self._read('data/related-data.js'))
        self._run(linked=True)
        thomas = [m for m in self._relate_data()['marriages'] if 'p-aaaaaaaaaa' in m[:2]]
        self.assertEqual(thomas[0][4], '1880-01-01')

    def test_records_the_shared_site_withholds_for_a_living_person_date_nothing(self):
        # Each record below also names the living Walter with no part given,
        # so it counts as his own event and the shared site withholds it
        # (SPEC §21): Ellen's death, Thomas and Margaret's wedding and a
        # letter calling Ellen and Baby half-sisters. None may feed a date or
        # a tie into the page's data, whoever else they name.
        self._line_family()
        self._seed_source('s-familybib', 'Family bible', source_type='other')
        self._seed_claim('c-ellendied', 's-familybib', 'death', 'Died', date_edtf='1931',
                         persons=('p-hhhhhhhhhh', 'p-cccccccccc'),
                         roles={'p-hhhhhhhhhh': 'deceased'})
        self._seed_claim('c-weddingtb', 's-familybib', 'marriage', 'Married', date_edtf='1869-05-02',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc'))
        self.conn.execute("UPDATE relationships SET claim_id = 'c-weddingtb', date_start = '1869-05-02' "
                          "WHERE rel = 'spouse' AND person_id IN ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')")
        self._seed_claim('c-halfsisbb', 's-familybib', 'relationship', 'Half-sisters',
                         persons=('p-hhhhhhhhhh', 'p-eeeeeeeeee', 'p-cccccccccc'), subtype='half',
                         roles={'p-hhhhhhhhhh': 'sibling', 'p-eeeeeeeeee': 'sibling'})
        self._run(linked=False)
        data = self._relate_data()
        text = self._read('data/related-data.js')
        self.assertNotIn('p-hhhhhhhhhh', data['life'])
        self.assertNotIn('1931', text)
        self.assertNotIn('1869', text)
        self.assertEqual(data['half'], [])
        self._run(linked=True)
        data = self._relate_data()
        self.assertEqual(data['life']['p-hhhhhhhhhh'][2], '1931-01-01')
        self.assertEqual(data['half'], [['p-eeeeeeeeee', 'p-hhhhhhhhhh']])
        self.assertTrue(any(m[2] == '1869-05-02' for m in data['marriages']))

    def test_a_half_sibling_record_about_a_private_card_is_not_written(self):
        self._line_family()
        self._seed_source('s-halfsibss', 'Family letter', source_type='letter')
        self._seed_claim('c-halfsibs1', 's-halfsibss', 'relationship', 'Half-siblings',
                         persons=('p-hhhhhhhhhh', 'p-cccccccccc'), subtype='half',
                         roles={'p-hhhhhhhhhh': 'sibling', 'p-cccccccccc': 'sibling'})
        self._run(linked=False)
        self.assertEqual(self._relate_data()['half'], [])
        self._run(linked=True)
        self.assertEqual(self._relate_data()['half'], [['p-cccccccccc', 'p-hhhhhhhhhh']])


@needs_node
class RelatedRenderTests(_RelatedBase):
    """What the page shows, from the built data files."""

    def test_a_path_through_a_living_relative_shows_a_private_box(self):
        self._line_family()
        self._run(linked=False)
        out = self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-eeeeeeeeee'})
        self.assertIn("<b>Baby Hartley</b> is Thomas Hartley's <b>granddaughter</b>.", out['html'])
        self.assertIn('>Private<', out['svg'])
        self.assertIn('chart-private', out['svg'])
        self.assertIn('Private: a living relative.', out['key'])
        self.assertIn('A direct line.', out['key'])
        # Only the people who connect them: Thomas, the Private card, Baby.
        self.assertEqual(len(out['nodes']), 3)
        for leak in ('Walter', 'Ruth', 'p-cccccccccc'):
            self.assertNotIn(leak, json.dumps(out))

    def test_cousin_tree_has_the_common_ancestors_at_the_top(self):
        self._line_family()
        self._run(linked=False)
        out = self._render({'a': 'p-hhhhhhhhhh', 'b': 'p-eeeeeeeeee'})
        self.assertIn("<b>Baby Hartley</b> is Ellen Hartley's <b>niece</b>.", out['html'])
        self.assertNotIn('A direct line.', out['key'])
        self.assertEqual(set(out['nodes']) & {'p-aaaaaaaaaa', 'p-bbbbbbbbbb'},
                         {'p-aaaaaaaaaa', 'p-bbbbbbbbbb'})
        self.assertEqual(len(out['nodes']), 5)
        # Thomas and Margaret were married: one marriage line joins them.
        self.assertIn('relate-couple', out['svg'])

    def test_two_private_parents_are_never_drawn_married(self):
        # Baby and her brother share two living parents. Their marriage is
        # not in the data (two Private cards are never shown married), so
        # the tree joins them as parents only, with no marriage line.
        self._line_family()
        self._seed_person('p-kkkkkkkkkk', 'Sam Hartley', surname='Hartley')
        self._parent('p-kkkkkkkkkk', 'p-cccccccccc')
        self._parent('p-kkkkkkkkkk', 'p-dddddddddd')
        self._born('p-kkkkkkkkkk', '1974')
        self._died('p-kkkkkkkkkk', '1980')
        self._run(linked=False)
        out = self._render({'a': 'p-eeeeeeeeee', 'b': 'p-kkkkkkkkkk'})
        self.assertIn("<b>Sam Hartley</b> is Baby Hartley's <b>brother</b>.", out['html'])
        self.assertEqual(out['svg'].count('>Private<'), 2)
        self.assertNotIn('relate-couple', out['svg'])
        self.assertIn('relate-coparents', out['svg'])

    def test_the_owners_preview_names_everyone(self):
        self._line_family()
        self._run(linked=True)
        out = self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-eeeeeeeeee'})
        self.assertIn('Walter Hartley', out['svg'])
        self.assertNotIn('Private: a living relative.', out['key'])

    def test_a_step_tie_through_a_private_card_never_names_them(self):
        # A wife of the living Walter who has died: she is Baby's
        # stepmother if the dates allow it, and the dates are not written for
        # a tie to a Private card, so the answer is hedged.
        self._line_family()
        self._seed_person('p-jjjjjjjjjj', 'Nell Price', surname='Price', sex='F')
        self._spouses('p-cccccccccc', 'p-jjjjjjjjjj', '1970-01-01', claim_id='c-tttttttttt')
        self._born('p-jjjjjjjjjj', '1949')
        self._died('p-jjjjjjjjjj', '1999')
        self._run(linked=False)
        out = self._render({'a': 'p-eeeeeeeeee', 'b': 'p-jjjjjjjjjj'})
        self.assertIn("<b>Nell Price</b> is Baby Hartley's <b>stepmother</b>", out['html'])
        self.assertIn("a living relative's wife", out['html'])
        self.assertNotIn('Walter', json.dumps(out))

    def test_no_connection(self):
        self._line_family()
        self._seed_person('p-kkkkkkkkkk', 'Chastina Reed', surname='Reed', sex='F')
        self._seed_person('p-mmmmmmmmmm', 'Otis Reed', surname='Reed')
        self._parent('p-kkkkkkkkkk', 'p-mmmmmmmmmm')
        self._run(linked=False)
        out = self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-kkkkkkkkkk'})
        self.assertIn('No connection is recorded between these two people.', out['html'])
        self.assertEqual(out['svg'], '')

    def test_a_third_person_joins_the_tree(self):
        self._line_family()
        self._run(linked=False)
        out = self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-eeeeeeeeee', 'c': 'p-hhhhhhhhhh'})
        self.assertIn("<b>Baby Hartley</b> is Thomas Hartley's <b>granddaughter</b>.", out['html'])
        self.assertIn("<b>Ellen Hartley</b> is Thomas Hartley's <b>daughter</b>.", out['html'])
        self.assertIn("<b>Ellen Hartley</b> is Baby Hartley's <b>aunt</b>.", out['html'])
        self.assertTrue({'p-aaaaaaaaaa', 'p-eeeeeeeeee', 'p-hhhhhhhhhh'} <= set(out['nodes']))

    def test_every_route_is_listed_and_any_can_be_drawn(self):
        # Two brothers married two sisters: their children are double first
        # cousins, through both couples.
        self._root('p-aaaaaaaaaa')
        names = {'p-aaaaaaaaaa': ('Thomas Hartley', 'M'), 'p-bbbbbbbbbb': ('Margaret Cole', 'F'),
                 'p-cccccccccc': ('Otis Reed', 'M'), 'p-dddddddddd': ('Ann Reed', 'F'),
                 'p-eeeeeeeeee': ('Calvin Hartley', 'M'), 'p-ffffffffff': ('Frank Hartley', 'M'),
                 'p-gggggggggg': ('Ada Reed', 'F'), 'p-hhhhhhhhhh': ('Ida Reed', 'F'),
                 'p-jjjjjjjjjj': ('Warren Hartley', 'M'), 'p-kkkkkkkkkk': ('Edith Hartley', 'F')}
        for pid, (name, sex) in names.items():
            self._seed_person(pid, name, surname=name.split()[1], sex=sex)
        for kid, parents in (('p-eeeeeeeeee', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-ffffffffff', ('p-aaaaaaaaaa', 'p-bbbbbbbbbb')),
                             ('p-gggggggggg', ('p-cccccccccc', 'p-dddddddddd')),
                             ('p-hhhhhhhhhh', ('p-cccccccccc', 'p-dddddddddd')),
                             ('p-jjjjjjjjjj', ('p-eeeeeeeeee', 'p-gggggggggg')),
                             ('p-kkkkkkkkkk', ('p-ffffffffff', 'p-hhhhhhhhhh'))):
            for par in parents:
                self._parent(kid, par)
        self._run(linked=False)
        first = self._render({'a': 'p-jjjjjjjjjj', 'b': 'p-kkkkkkkkkk'})
        self.assertIn('<b>double first cousin</b>', first['html'])
        self.assertIn('(shown in the tree)', first['html'])
        self.assertIn('data-relate-route="1"', first['html'])
        self.assertIn('p-aaaaaaaaaa', first['nodes'])
        second = self._render({'a': 'p-jjjjjjjjjj', 'b': 'p-kkkkkkkkkk', 'r': 1})
        self.assertIn('p-cccccccccc', second['nodes'])
        self.assertNotIn('p-aaaaaaaaaa', second['nodes'])
        # No marriage is recorded for either couple: they are joined as
        # parents, never with a marriage line.
        for out in (first, second):
            self.assertNotIn('relate-couple', out['svg'])
            self.assertIn('relate-coparents', out['svg'])

    def test_the_page_opens_on_the_people_in_its_address(self):
        self._line_family()
        self._run(linked=False)
        payload = {'chart': self._data(), 'extra': self._relate_data()}
        got = _node("out([R.parseState(data.chart, data.extra, ''),"
                    "R.parseState(data.chart, data.extra, '#a=p-hhhhhhhhhh&b=p-eeeeeeeeee&r=2'),"
                    "R.parseState(data.chart, data.extra, '#a=x1&b=p-cccccccccc'),"
                    "R.hashFor({a: 'p-hhhhhhhhhh', b: 'p-eeeeeeeeee', c: '', r: 0})]);", payload)
        self.assertEqual(got[0]['a'], 'p-aaaaaaaaaa')       # the home person
        self.assertEqual((got[1]['a'], got[1]['b'], got[1]['r']),
                         ('p-hhhhhhhhhh', 'p-eeeeeeeeee', 2))
        # A Private card or a withheld id is never a choice.
        self.assertEqual((got[2]['a'], got[2]['b']), ('', ''))
        self.assertEqual(got[3], 'a=p-hhhhhhhhhh&b=p-eeeeeeeeee')

    def test_script_parses(self):
        self.assertTrue(HAS_NODE, 'node is not installed, and these tests must run in CI.')
        r = subprocess.run(['node', '--check', str(RELATE_JS)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class NodeGateTests(unittest.TestCase):
    """The tests that run the page's script skip on a machine without node,
    but never in CI, where a skip would let a broken engine pass unseen."""

    def test_skips_only_outside_ci(self):
        self.assertEqual(_node_skip_reason(has_node=False, env={}), 'node is not installed')
        self.assertIsNone(_node_skip_reason(has_node=True, env={}))
        self.assertIsNone(_node_skip_reason(has_node=True, env={'CI': 'true'}))
        self.assertIsNone(_node_skip_reason(has_node=False, env={'CI': 'true'}))

    def test_without_node_in_ci_the_run_fails_and_says_why(self):
        with mock.patch(f'{__name__}.HAS_NODE', False):
            with self.assertRaises(AssertionError) as caught:
                _node('out(1);', {})
        self.assertIn('node', str(caught.exception))


class NoScriptWordsTests(unittest.TestCase):
    """With script off, a page says the same things in the same order as the
    scripted one (the final audit's item 14)."""

    @classmethod
    def setUpClass(cls):
        from example_site import example_site
        cls.out, _ = example_site(site)

    def _read(self, rel):
        return (self.out / rel).read_text(encoding='utf-8')

    def test_the_nearest_relatives_are_the_sites_person_rows(self):
        # They were a bold year line above each name and no picture.
        page = self._read('related.html')
        fallback = page[page.index('data-relate-fallback'):].split('</ul>', 1)[0]
        self.assertNotIn('index-year', fallback)
        rows = fallback.split('<li class="prow"')[1:]
        self.assertTrue(rows)
        for row in rows:
            self.assertIn('class="prow-face', row)
            self.assertLess(row.index('prow-main'), row.index('prow-years'))
        self.assertIn("Thomas Edward Hartley's", fallback)

    def test_the_charts_fallback_writes_its_years_in_words(self):
        page = self._read('charts.html')
        dates = re.findall(r'<span class="ped-dates">([^<]*)</span>', page)
        self.assertTrue(dates)
        for d in dates:
            self.assertNotRegex(d, r'\b(?:b|d|abt|bef|aft)\.')
        self.assertIn('born about 1840', dates)

    def test_search_holds_no_blank_space_with_script_off(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        at = css.index('[data-index="search"] ul[data-index-list]:empty')
        self.assertEqual(css[:at].rsplit('@media', 1)[1].split('{', 1)[0].strip(), '(scripting: enabled)')


if __name__ == '__main__':
    unittest.main()
