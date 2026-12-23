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
import site_punct  # noqa: E402
from _lib import (ConnectionGraph, KinshipGraph, is_genetic_parent_subtype,  # noqa: E402
                  kinship_answer, kinship_path, connection_path, _kin_bounds,
                  _kinship_graph_from_rows)

ROOT = Path(__file__).resolve().parents[1]
RELATE_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-relate.js'
WORDS = ROOT / 'tests' / 'fixtures' / 'relate-golden' / 'kinship-words.json'
EXAMPLE = ROOT / 'example-archive'
HAS_NODE = shutil.which('node') is not None


# How a sentence on the relationship page names a Private card it has to mention ("may
# instead have been a living relative's wife"). A Private card is never named.
RELATE_PRIVATE_NAME = 'a living relative'


def _relate_rows(chart: dict, extra: dict) -> tuple[list[dict], dict]:
    """The family rows the page's two files give, sorted as `kin_graph`
    reads the index, and the people as the page names them
    (`relate_kin_graph`)."""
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
    return rows, named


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
    rows, named = _relate_rows(chart, extra)
    graph = _kinship_graph_from_rows(named, rows)
    graph.half_sibling_pairs = {frozenset(pair) for pair in extra.get('half') or []}
    return graph


# The index's rel behind each power-tie word: the row is filed under the
# person whose own role it names (`_lib._POWER_TIE_OTHER_ROLE` read back).
_TIE_RAW = {word: edge for edge, word in _lib._POWER_TIE_OTHER_ROLE.items()}
# A power tie's word from the other side (`_lib.POWER_TIE_ROLES`).
_TIE_BACK = {role_a: role_b for (role_a, _), (role_b, _) in _lib.POWER_TIE_ROLES}
_TIE_BACK.update({b: a for a, b in list(_TIE_BACK.items())})


def _source_id(entry: dict) -> str:
    return entry['href'].rsplit('/', 1)[-1].rsplit('.', 1)[0]


def relate_connection_graph(chart: dict, extra: dict, connect: dict,
                            sources: dict) -> ConnectionGraph:
    """The connection graph the page searches for "Connected through
    records", built from the files it loads: the family rows of
    `relate_kin_graph`, the ties of `data/connect-data.js` as the two rows
    `fha index` writes for each (each person's own rel: an employee's row
    says 'employee'), all sorted as `kin_graph` sorts the index, and the
    records in the file's order with each title from
    `data/sources-data.js`. `vendor/fha-relate.js` builds the same graph
    (`connectGraph`), so `_lib.connection_path` on this graph is the chain
    the page must give."""
    rows, named = _relate_rows(chart, extra)
    names = connect['people']
    for a, b, word in connect['ties']:
        back = _TIE_BACK.get(word, word)
        rows.append({'person_id': names[a], 'rel': _TIE_RAW.get(word, word),
                     'other_id': names[b]})
        rows.append({'person_id': names[b], 'rel': _TIE_RAW.get(back, back),
                     'other_id': names[a]})
    rows = [r for r in rows if r['person_id'] in named and r['other_id'] in named]
    rows.sort(key=lambda r: (r['person_id'], r['rel'], r['other_id']))
    kin = _kinship_graph_from_rows(named, rows)
    graph = ConnectionGraph(kin=kin, max_named=connect['cap'])
    listed = sources['sources']
    records = [(at, positions, graph.person_sources)
               for positions, at in zip(connect['records'], connect['src'])]
    records += [(at, positions, graph.person_wide) for at, *positions in connect['wide']]
    for n, (at, positions, into) in enumerate(records):
        sid = _source_id(listed[at])
        # The date keeps the file's order when records over the cap are
        # ranked in with the rest (fewest people first, then this).
        graph.sources[sid] = {'title': listed[at]['title'], 'date': f'{n:06d}',
                              'people': tuple(names[i] for i in positions)}
        for pid in graph.sources[sid]['people']:
            into.setdefault(pid, []).append(sid)
    return graph


def _chain_of(found, sid_of=None) -> object:
    """A Connected answer reduced to what the page and `_lib` must agree
    on: the counts, each step and the records over the cap passed over.
    `sid_of` turns the page's record positions into s-ids."""
    if found is None:
        return None
    sid = sid_of or (lambda x: x)
    path = found['path']
    wide = found['skipped_wide']
    return {'steps': found['steps'], 'record_steps': found['record_steps'],
            'tie_steps': found['tie_steps'],
            'path': None if path is None else [
                [h['from'], h['to'], h['kind'], h['rel'], h['label'],
                 None if h['source'] is None else sid(h['source'])] for h in path],
            'wide': None if wide is None else [
                wide['steps'], [[sid(s['source']), s['named']] for s in wide['sources']]]}


def _page_words(lines: list[str]) -> list[str]:
    """`fha relate`'s Connected lines as the page words them: a record by
    its title alone (no s-id), no command to run, and "a living relative"
    set off by a comma when it ends a step, in the page's marks."""
    out = []
    for line in lines:
        line = re.sub(r' \(s-[0-9a-z]+\)$', '', line)
        line = re.sub(r', s-[0-9a-z]+(?=[;)])', '', line)
        line = re.sub(r' Add --max-named 0 to use (it|them)\.$', '', line)
        line = re.sub(' (' + RELATE_PRIVATE_NAME + ')$', r', \1', line)
        out.append(site_punct.curl(line))
    return out


_JS_CONNECTED = """
out(data.map(c => {
  const g = R.buildGraph(c.chart, c.extra);
  const cg = R.connectGraph(g, c.connect);
  const listed = c.sources.sources;
  const recordOf = at => listed[at];
  const res = {};
  c.pairs.forEach(([a, b]) => {
    if (a === b) return;
    const found = R.connectionPath(cg, a, b);
    res[a + ' ' + b] = {found: found,
      lines: R.connectedLines(g, found, cg.cap, recordOf).map(R.lineText)};
  });
  return res;
}));
"""


def _py_connected(case: dict, graph: ConnectionGraph | None = None) -> dict:
    """`_lib`'s Connected answer and `fha relate`'s lines for every pair of
    a case, on the graph the page's files make (`relate_connection_graph`)
    unless `graph` is given."""
    import relate
    graph = graph or relate_connection_graph(case['chart'], case['extra'], case['connect'],
                                             case['sources'])
    names = {k: p['name'] for k, p in graph.kin.people.items()}
    out = {}
    for a, b in case['pairs']:
        if a == b:
            continue
        found = connection_path(graph, a, b)
        answer = relate._connected_answer(graph, a, b, False)
        out[f'{a} {b}'] = {'chain': _chain_of(found),
                           'lines': _page_words(relate._connected_lines(answer, names))}
    return out


def _assert_connected_match(test: unittest.TestCase, cases: list[dict], want=None) -> int:
    """Run the page's search over every pair of every case and compare it
    with `_lib`'s (`_py_connected`); returns how many pairs took a record
    step."""
    got_all = _node(_JS_CONNECTED, cases)
    record_chains = 0
    for i, (case, got) in enumerate(zip(cases, got_all)):
        expected = want[i] if want else _py_connected(case)
        listed = case['sources']['sources']
        test.assertEqual(sorted(got), sorted(expected))
        for pair, answer in expected.items():
            mine = got[pair]
            with test.subTest(case=i, pair=pair):
                test.assertEqual(_chain_of(mine['found'], lambda at: _source_id(listed[at])),
                                 answer['chain'])
                test.assertEqual(mine['lines'], answer['lines'])
            record_chains += bool(answer['chain'] and answer['chain']['record_steps'])
    return record_chains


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
    data files make (`relate_kin_graph`), in the page's marks: `fha relate`
    prints Thomas Hartley's in a terminal, the site Thomas Hartley’s."""
    graph = relate_kin_graph(case['chart'], case['extra'])
    life = relate_life(case['extra'])
    out = {}
    for a, b in case['pairs']:
        ans = kinship_answer(graph, a, b, life=life)
        out[f'{a} {b}'] = {'blood': ans['blood'], 'by_marriage': ans['by_marriage'],
                           'path': kinship_path(graph, a, b)}
    return json.loads(json.dumps(site_punct.curl_words(out)))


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
        words = json.dumps([_py_answers(c) for c in cases], ensure_ascii=False)
        for word in ('earlier wife', 'later wife', 'stepmother', 'stepson', 'stepsister',
                     'stepdaughter', 'aren’t all recorded'):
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


def _every_tie_case() -> dict:
    """A family with every kind of tie in a row, a record that joins them
    to a living relative's daughter, and a record over the cap that would
    give a shorter chain, as the page's four files would carry them (a cap
    of 2, so a record of four is "wide"); Edith is named in that record
    only. Ellen's daughter is a Private card, the living relative a chain
    may pass only along a family tie."""
    people = {
        'p-aaaa': {'n': 'Thomas Hartley', 's': 'm'},
        'p-bbbb': {'n': 'Ellen Hartley', 's': 'f', 'p': [['p-aaaa', '', '']]},
        'x1': {'pv': 1, 'p': [['p-bbbb', '', '']]},
        'p-llll': {'n': 'Baby Hartley', 's': 'f', 'p': [['x1', '', '']]},
        'p-cccc': {'n': 'Ida Castle', 's': 'f', 'sp': [['p-dddd', '']]},
        'p-dddd': {'n': 'Harold Lindqvist', 's': 'm', 'sp': [['p-cccc', '']]},
        'p-eeee': {'n': 'Frank Odell', 's': 'm'},
        'p-ffff': {'n': 'Ada Easton', 's': 'f'},
        'p-gggg': {'n': 'Otis Reed', 's': 'm'},
        'p-hhhh': {'n': 'Nell Price', 's': 'f'},
        'p-iiii': {'n': 'Calvin Webb', 's': 'm'},
        'p-jjjj': {'n': 'Ann Reed', 's': 'f'},
        'p-kkkk': {'n': 'Charley Layng', 's': 'm'},
        'p-mmmm': {'n': 'Edith Cole', 's': 'f'},
    }
    for p in people.values():
        p.setdefault('y', '')
    ties = [('p-bbbb', 'p-cccc', 'friend'), ('p-dddd', 'p-eeee', 'associate'),
            ('p-eeee', 'p-ffff', 'employer'), ('p-ffff', 'p-gggg', 'enslaver'),
            ('p-gggg', 'p-hhhh', 'enslaved'), ('p-hhhh', 'p-iiii', 'neighbor'),
            ('p-iiii', 'p-jjjj', 'employee'), ('p-jjjj', 'p-kkkk', 'member-of')]
    records = [('p-jjjj', 'p-llll')]
    wide = [('p-aaaa', 'p-gggg', 'p-kkkk', 'p-mmmm')]
    named = sorted({p for t in ties for p in t[:2]} | {p for r in records + wide for p in r})
    at = {p: i for i, p in enumerate(named)}
    sources = {'sources': [{'href': 'sources/s-census1900.html', 'title': '1900 census, Fairview'},
                           {'href': 'sources/s-bible00001.html', 'title': 'Castle family Bible'}]}
    connect = {'version': 1, 'cap': 2, 'people': named,
               'records': [sorted(at[p] for p in r) for r in records], 'src': [0],
               'ties': [[at[a], at[b], w] for a, b, w in ties],
               'wide': [[1, *sorted(at[p] for p in r)] for r in wide]}
    chart = {'people': people, 'start': 'p-aaaa'}
    extra = {'version': 1, 'home': '', 'life': {}, 'marriages': [], 'half': []}
    return {'chart': chart, 'extra': extra, 'connect': connect, 'sources': sources,
            'pairs': _every_pair(chart)}


@needs_node
class ConnectedMatchesFhaRelateTests(unittest.TestCase):
    """"How they are connected" gives `fha relate`'s chain and words:
    the same search (`_lib.connection_path`) over the same graph, and the
    same sentence for every step."""

    def test_every_tie_word_and_a_record_over_the_cap(self):
        case = _every_tie_case()
        self.assertGreater(_assert_connected_match(self, [case]), 0)
        lines = _py_connected(case)
        text = json.dumps(lines, ensure_ascii=False)
        # The case asks for every sentence, so a word the page lacks fails.
        for words in ('Ellen Hartley’s friend Ida Castle', 'Harold Lindqvist’s associate Frank Odell',
                      'Frank Odell’s employer Ada Easton', 'Ada Easton was enslaved by Otis Reed',
                      'Otis Reed enslaved Nell Price', 'Nell Price’s neighbor Calvin Webb',
                      'Calvin Webb’s employee Ann Reed', 'Ann Reed’s member-of Charley Layng',
                      'Ann Reed is named with Baby Hartley in 1900 census, Fairview',
                      'Ellen Hartley’s child, a living relative',
                      'a living relative’s daughter Baby Hartley',
                      'Not used: 1 record that names more than 2 people (Castle family Bible) '
                      'would give a chain of 1 step.',
                      'no chain through records that name 2 people or fewer'):
            with self.subTest(words=words):
                self.assertIn(words, text)

    def test_hop_words_are_lib_words(self):
        # Every word a tie can carry: the family hops, every power tie's
        # word, the social ties, and one the tables do not hold.
        rels = sorted(set(_lib._KIN_HOP_WORDS) | set(_lib._POWER_TIE_OTHER_ROLE.values())
                      | set(_lib._POWER_TIE_OTHER_ROLE) | {'friend', 'associate', 'neighbor',
                                                          'member-of', 'godparent'})
        asks = [[rel, sex] for rel in rels for sex in ('M', 'F', '')]
        got = _node("out(data.map(([r, s]) => R.hopLabel(r, s)));", asks)
        self.assertEqual(got, [_lib._kin_hop_label(r, s) for r, s in asks])
        self.assertIn('enslaved person', got)

    def test_power_tie_tables_are_libs(self):
        got = _node('out([R.TIE_RAW, R.TIE_BACK]);', {})
        self.assertEqual(got, [_TIE_RAW, _TIE_BACK])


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
            cls.connect = {}
            for linked in (False, True):
                out = Path(cls._tmp.name) / ('linked' if linked else 'shared')
                site.run_site(cls.root, out, linked=linked)
                cls.data[linked] = tuple(cls._load(out, name) for name in
                                         ('chart-data.js', 'related-data.js'))
                cls.connect[linked] = tuple(cls._load(out, name) for name in
                                            ('connect-data.js', 'sources-data.js'))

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
                            self.assertEqual(mine[key].get(field), site_punct.curl_words(want[key].get(field)))
            checked += 1
        self.assertGreater(checked, 100)

    def _connect_case(self, linked: bool) -> dict:
        chart, extra = self.data[linked]
        connect, sources = self.connect[linked]
        return {'chart': chart, 'extra': extra, 'connect': connect, 'sources': sources,
                'pairs': _every_pair(chart)}

    def test_connected_chains_match_lib_on_both_builds(self):
        for linked in (False, True):
            with self.subTest(linked=linked):
                self.assertGreater(
                    _assert_connected_match(self, [self._connect_case(linked)]), 50)

    def test_preview_connected_answer_is_fha_relates(self):
        # On the owner's preview the page's chain and words are `fha
        # relate`'s own over the index, through the site's filter (the
        # records with a page, the people in the search list), not only
        # over the graph rebuilt from the files.
        import relate
        from test_site_connect import _sid
        case = self._connect_case(True)
        chart, (_c, sources) = case['chart'], self.connect[True]
        search = self._load(Path(self._tmp.name) / 'linked', 'search-data.js')
        listed = {_sid(e) for e in sources['sources']}
        shown = ({_sid(e) for e in search['people']}
                 & {k for k, p in chart['people'].items() if not p.get('pv')})

        def keep(row):
            if row['kind'] == 'record':
                return row['source_id'] in listed and row['person_id'] in shown
            if row['rel'] in _lib._CONNECTION_FAMILY_RELS:
                return True
            return row['person_id'] in shown and row['other_id'] in shown

        conn = site.open_index_db(self.root, site._REQUIRED_TABLES, strict=False)
        try:
            graph = _lib.connection_graph(conn, keep=keep)
        finally:
            conn.close()
        # The page names people by their chart names and records by the
        # titles their pages carry.
        for pid, person in graph.kin.people.items():
            if pid in chart['people']:
                person['name'] = chart['people'][pid].get('n') or pid
        titles = {_sid(e): e['title'] for e in sources['sources']}
        for sid, rec in graph.sources.items():
            rec['title'] = titles.get(sid, rec['title'])
        want = _py_connected(case, graph)
        self.assertGreater(_assert_connected_match(self, [case], [want]), 50)
        self.assertTrue(any('named with' in line for a in want.values() for line in a['lines']))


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
        self.assertIn('Thomas Hartley’s daughter', fallback)
        self.assertIn('Baby Hartley', fallback)
        self.assertIn('Thomas Hartley’s granddaughter', fallback)
        for leak in ('Walter', 'Ruth', 'Little Hartley', 'Hidden'):
            self.assertNotIn(leak, page)
        # The note names the home person once and says it plainly.
        note = fallback[fallback.index('<p class="note">'):fallback.index('</p>')]
        self.assertEqual(note.count('Thomas Hartley'), 1)
        # His wife is near family: listed with his daughter, before his
        # granddaughter.
        self.assertIn('Thomas Hartley’s wife', fallback)
        self.assertLess(fallback.index('Margaret Cole'), fallback.index('Baby Hartley'))

    def test_a_person_page_leaves_the_answer_to_this_page(self):
        # The owner: how someone is related to the home person is shown only
        # here, when a reader asks; a person page neither says it nor links
        # to an answer chosen for them.
        self._line_family()
        self._run(linked=False)
        page = self._read('persons/p-eeeeeeeeee.html')
        self.assertNotRegex(page, "['’]s granddaughter")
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
        self.assertIn('<b>Baby Hartley</b> is Thomas Hartley’s <b>granddaughter</b>.', out['html'])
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
        self.assertIn('<b>Baby Hartley</b> is Ellen Hartley’s <b>niece</b>.', out['html'])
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
        self.assertIn('<b>Sam Hartley</b> is Baby Hartley’s <b>brother</b>.', out['html'])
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
        self.assertIn('<b>Nell Price</b> is Baby Hartley’s <b>stepmother</b>', out['html'])
        self.assertIn('a living relative’s wife', out['html'])
        self.assertNotIn('Walter', json.dumps(out))

    def test_no_connection(self):
        self._line_family()
        self._seed_person('p-kkkkkkkkkk', 'Chastina Reed', surname='Reed', sex='F')
        self._seed_person('p-mmmmmmmmmm', 'Otis Reed', surname='Reed')
        self._parent('p-kkkkkkkkkk', 'p-mmmmmmmmmm')
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-kkkkkkkkkk'})
        self.assertIn('No connection is recorded between these two people.', out['html'])
        self.assertEqual(out['svg'], '')

    def test_a_third_person_joins_the_tree(self):
        self._line_family()
        self._run(linked=False)
        out = self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-eeeeeeeeee', 'c': 'p-hhhhhhhhhh'})
        self.assertIn('<b>Baby Hartley</b> is Thomas Hartley’s <b>granddaughter</b>.', out['html'])
        self.assertIn('<b>Ellen Hartley</b> is Thomas Hartley’s <b>daughter</b>.', out['html'])
        self.assertIn('<b>Ellen Hartley</b> is Baby Hartley’s <b>aunt</b>.', out['html'])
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

    def _render_connected(self, state: dict, sources: str = 'loaded') -> dict:
        """`render` once data/connect-data.js has loaded; `sources` is
        whether data/sources-data.js has loaded, is still to be asked for,
        or failed."""
        def load(name):
            text = self._read(f'data/{name}')
            return json.loads(text[text.index('=') + 1:].strip().rstrip(';'))
        payload = {'chart': self._data(), 'extra': self._relate_data(), 'state': state,
                   'connect': load('connect-data.js'), 'sources': load('sources-data.js'),
                   'how': sources}
        return _node("const g = R.buildGraph(data.chart, data.extra);"
                     "const st = Object.assign({a: '', b: '', c: '', r: 0}, data.state);"
                     "const conn = {cg: R.connectGraph(g, data.connect)};"
                     "if (data.how === 'loaded') conn.sources = data.sources;"
                     "if (data.how === 'failed') conn.sources = null;"
                     "out(R.render(data.chart, data.extra, g, st, conn));", payload)

    def _two_families(self):
        """Thomas's family (`_line_family`, with the living Walter), Ida
        Castle and her husband Harold, and two records: Walter's daughter
        Baby, who has died, is named with Ida in the 1900 census, and the
        living Walter is named with Ida in a letter."""
        self._line_family()
        self._seed_person('p-iiiiiiiiii', 'Ida Castle', surname='Castle', sex='F')
        self._seed_person('p-jjjjjjjjjj', 'Harold Lindqvist', surname='Lindqvist')
        self._spouses('p-iiiiiiiiii', 'p-jjjjjjjjjj', '1890-05-01', claim_id='c-spouseij0')
        self._seed_source('s-census1900', '1900 census, Fairview',
                          people=('p-eeeeeeeeee', 'p-iiiiiiiiii'))
        self._seed_source('s-letter1960', 'Letter from Walter',
                          people=('p-cccccccccc', 'p-iiiiiiiiii'))

    def test_with_no_family_tie_the_page_asks_for_the_connections_file(self):
        self._two_families()
        self._run(linked=False)
        out = self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'})
        # Before the file is in, only the missing family tie is known.
        self.assertIn('No family tie is recorded between these two people.', out['html'])
        self.assertNotIn('No connection', out['html'])
        self.assertTrue(out['needConnect'])
        self.assertNotIn('How they are connected', out['html'])
        # A pair with a family tie never asks for it.
        self.assertFalse(self._render({'a': 'p-aaaaaaaaaa', 'b': 'p-hhhhhhhhhh'})['needConnect'])

    def test_a_living_middle_person_is_passed_only_along_a_family_tie(self):
        # On the shared site Walter is a Private card: the chain may pass
        # him as Thomas's child, never through the letter that names him.
        self._two_families()
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'})
        page = html.unescape(out['html'])
        # A chain joins them, so only the family tie is missing.
        self.assertIn('No family tie is recorded between these two people.', page)
        self.assertNotIn('No connection is recorded', page)
        self.assertIn('<h2>How they are connected</h2>', page)
        self.assertIn('<p>4 steps, 1 through a record</p>', page)
        # A Private card carries no sex, so the word is the plain one.
        for step in ('Thomas Hartley’s child, a living relative',
                     'A living relative’s daughter Baby Hartley',
                     'Baby Hartley is named with Ida Castle in '
                     '<a href="sources/s-census1900.html">1900 census, Fairview</a>',
                     'Ida Castle’s husband Harold Lindqvist'):
            with self.subTest(step=step):
                self.assertIn(f'<li>{step}</li>', page)
        for leak in ('Walter', 'p-cccccccccc', 'Letter', 's-letter1960'):
            self.assertNotIn(leak, json.dumps(out))
        # The tree keeps drawing family only: none for this pair.
        self.assertEqual(out['svg'], '')
        # The owner's preview may take the letter: Thomas's son Walter is
        # named with Ida in it.
        self._run(linked=True)
        page = html.unescape(self._render_connected(
            {'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'})['html'])
        self.assertIn('<p>3 steps, 1 through a record</p>', page)
        self.assertIn('<li>Walter Hartley is named with Ida Castle in '
                      '<a href="sources/s-letter1960.html">Letter from Walter</a></li>', page)

    def test_a_record_step_waits_for_the_record_titles(self):
        self._two_families()
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'}, sources='pending')
        self.assertTrue(out['needSources'])
        self.assertFalse(out['needConnect'])
        self.assertNotIn('How they are connected', out['html'])
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'}, sources='failed')
        self.assertFalse(out['needSources'])
        self.assertIn('Baby Hartley is named with Ida Castle in a record', out['html'])

    def test_a_tie_only_chain_needs_no_record_titles(self):
        self._two_families()
        self._seed_source('s-letter0001', 'Letter from Ada', source_type='letter')
        self._seed_claim('c-friendhi0', 's-letter0001', 'relationship', 'Friends',
                         persons=('p-hhhhhhhhhh', 'p-jjjjjjjjjj'))
        self._seed_rel('p-hhhhhhhhhh', 'friend', 'p-jjjjjjjjjj', claim_id='c-friendhi0')
        self._seed_rel('p-jjjjjjjjjj', 'friend', 'p-hhhhhhhhhh', claim_id='c-friendhi0')
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'}, sources='pending')
        self.assertFalse(out['needSources'])
        page = html.unescape(out['html'])
        self.assertIn('<h2>How they are connected</h2><p>2 steps</p>', page)
        self.assertIn('<li>Thomas Hartley’s daughter Ellen Hartley</li>', page)
        self.assertIn('<li>Ellen Hartley’s friend Harold Lindqvist</li>', page)

    def test_when_the_connections_file_fails_the_page_never_says_no_connection(self):
        # A reader whose connections file did not load must not be told
        # that nothing joins Ida's husband to Thomas: a record does.
        self._two_families()
        self._run(linked=False)
        payload = {'chart': self._data(), 'extra': self._relate_data(),
                   'state': {'a': 'p-aaaaaaaaaa', 'b': 'p-jjjjjjjjjj'}}
        out = _node("const g = R.buildGraph(data.chart, data.extra);"
                    "const st = Object.assign({a: '', b: '', c: '', r: 0}, data.state);"
                    "out(R.render(data.chart, data.extra, g, st, {cg: false}));", payload)
        self.assertIn('No family tie is recorded between these two people.', out['html'])
        self.assertNotIn('No connection', out['html'])
        self.assertIn('could not be loaded. Reload the page to look again.', out['html'])
        self.assertFalse(out['needConnect'])

    def test_with_nothing_joining_them_one_sentence_says_so(self):
        self._line_family()
        self._seed_person('p-kkkkkkkkkk', 'Chastina Reed', surname='Reed', sex='F')
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-kkkkkkkkkk'})
        self.assertEqual(out['html'], '<p class="relate-words">No connection is recorded between '
                                      'these two people.</p>')

    def test_a_record_over_the_cap_alone_is_one_line_under_the_sentence(self):
        self._line_family()
        self._seed_person('p-kkkkkkkkkk', 'Chastina Reed', surname='Reed', sex='F')
        crowd = [f'p-crowd{n:05d}' for n in range(_lib.CONNECTION_MAX_NAMED)]
        for pid in crowd:
            self._seed_person(pid, f'Crowd {pid[-2:]}', surname='Crowd')
        self._seed_source('s-cemetery0', 'Cemetery list',
                          people=(*crowd, 'p-aaaaaaaaaa', 'p-kkkkkkkkkk'))
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-kkkkkkkkkk'})
        self.assertEqual(html.unescape(out['html']), (
            '<p class="relate-words">No connection is recorded between these two people.</p>'
            '<p class="note">Not used: 1 record that names more than 15 people '
            '(<a href="sources/s-cemetery0.html">Cemetery list</a>) would give a chain of 1 step.</p>'))

    def test_with_three_people_each_answer_names_its_pair(self):
        self._two_families()
        self._run(linked=False)
        out = self._render_connected({'a': 'p-aaaaaaaaaa', 'b': 'p-hhhhhhhhhh', 'c': 'p-jjjjjjjjjj'})
        page = html.unescape(out['html'])
        self.assertIn('No family tie is recorded between Harold Lindqvist and Thomas Hartley.', page)
        self.assertIn('<h2>How they are connected: Harold Lindqvist and Thomas Hartley</h2>', page)
        self.assertIn('<h2>How they are connected: Harold Lindqvist and Ellen Hartley</h2>', page)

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
        self.assertIn('Thomas Edward Hartley’s', fallback)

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
