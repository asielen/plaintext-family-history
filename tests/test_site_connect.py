"""test_site_connect.py - data/connect-data.js, the relationship page's file
of connections through records (#813, TOOLING §12 "How are two people
related? page").

When no family tie joins two people, the page will say how the records do:
Thomas is named with Ida in the 1900 census, and Ida's husband is Harold.
The browser works that chain out from this file and the chart data, so the
file must hold what `fha relate --connections` searches, and nothing the
family site holds back (SPEC §21): a record step only between two people
the site shows, through a record it shows; a living or unknown adult only
along a family tie the chart data draws; a sealed record or claim never.
The owner's preview holds everyone, as it does today.
"""
from __future__ import annotations

import contextlib
import io
import itertools
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site_related import _RelatedBase  # noqa: E402
from test_site import site  # noqa: E402

import _lib  # noqa: E402
from _lib import ConnectionGraph, KinshipGraph, connection_graph, connection_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'example-archive'


# What a power tie's word reads as from the other side.
_BACK = {'employer': 'employee', 'employee': 'employer',
         'enslaver': 'enslaved', 'enslaved': 'enslaver'}


def _load(path: Path) -> dict:
    text = path.read_text(encoding='utf-8')
    return json.loads(text[text.index('=') + 1:].strip().rstrip(';'))


def _sid(entry: dict) -> str:
    return entry['href'].rsplit('/', 1)[-1].rsplit('.', 1)[0]


def file_graph(chart: dict, connect: dict, sources: dict) -> ConnectionGraph:
    """The connection graph the page will search, from the three files it
    loads: family from `data/chart-data.js`, ties and records from
    `data/connect-data.js`, record ids from `data/sources-data.js`. Records
    keep the file's order, which is `connection_graph`'s best-first order."""
    people = chart['people']
    parent_edges = [(key, tie[0], tie[1] or None) for key, p in people.items()
                    for tie in p.get('p') or [] if not (len(tie) > 2 and tie[2] == 'h')]
    spouse_edges = [(key, tie[0], None, None) for key, p in people.items()
                    for tie in p.get('sp') or [] if not (len(tie) > 2 and tie[2] == 'h')
                    and key < tie[0]]
    names = connect['people']
    social = [(names[a], names[b], rel) for a, b, rel in connect['ties'] if rel not in _BACK]
    kin = KinshipGraph.from_edges(
        {k: {'name': p.get('n') or k, 'sex': (p.get('s') or '').upper()} for k, p in people.items()},
        sorted(parent_edges), sorted(spouse_edges), social)
    # A power tie reads one way from each side: b is a's employer, a is b's
    # employee.
    for a, b, rel in connect['ties']:
        if rel in _BACK:
            kin.adjacency.setdefault(names[a], []).append((names[b], rel, None))
            kin.adjacency.setdefault(names[b], []).append((names[a], _BACK[rel], None))
    graph = ConnectionGraph(kin=kin, max_named=connect['cap'])
    listed = sources['sources']
    for positions, at in zip(connect['records'], connect['src']):
        sid = _sid(listed[at])
        named = tuple(names[i] for i in positions)
        graph.sources[sid] = {'title': listed[at]['title'], 'date': None, 'people': named}
        for pid in named:
            graph.person_sources.setdefault(pid, []).append(sid)
    for at, *positions in connect['wide']:
        sid = _sid(listed[at])
        named = tuple(names[i] for i in positions)
        graph.sources[sid] = {'title': listed[at]['title'], 'date': None, 'people': named}
        for pid in named:
            graph.person_wide.setdefault(pid, []).append(sid)
    return graph


def _chain(found):
    if found is None:
        return None
    return (found['steps'], found['record_steps'], found['tie_steps'],
            [(h['from'], h['to'], h['kind'], h['source']) for h in found['path'] or []])


class _ConnectBase(_RelatedBase):

    def _connect(self) -> dict:
        text = self._read('data/connect-data.js')
        self.assertTrue(text.startswith('window.FHA_CONNECT = '))
        return _load(self.out_dir / 'data' / 'connect-data.js')

    def _records(self) -> list[tuple[str, list[str]]]:
        """Each record in the file as (s-id, the p-ids it names), records
        over the cap included."""
        data = self._connect()
        listed = _load(self.out_dir / 'data' / 'sources-data.js')['sources']
        names = data['people']
        out = [(_sid(listed[at]), sorted(names[i] for i in positions))
               for positions, at in zip(data['records'], data['src'])]
        out += [(_sid(listed[at]), sorted(names[i] for i in positions))
                for at, *positions in data['wide']]
        return out

    def _ties(self) -> list[tuple[str, str, str]]:
        data = self._connect()
        return [(data['people'][a], data['people'][b], rel) for a, b, rel in data['ties']]

    def _strangers(self):
        """Thomas and his family (`_line_family`, with the living Walter and
        Ruth), and two families with no tie to them: Ida Castle, who has
        died, and her husband Harold Lindqvist; Ada Easton, who has died."""
        self._line_family()
        self._seed_person('p-iiiiiiiiii', 'Ida Castle', surname='Castle', sex='F')
        self._seed_person('p-jjjjjjjjjj', 'Harold Lindqvist', surname='Lindqvist')
        self._seed_person('p-kkkkkkkkkk', 'Ada Easton', surname='Easton', sex='F')
        self._spouses('p-iiiiiiiiii', 'p-jjjjjjjjjj', '1890-05-01', claim_id='c-spouseij0')
        self._born('p-iiiiiiiiii', '1865')
        self._born('p-jjjjjjjjjj', '1862')

    def _census(self, sid, people, title='1900 census, Fairview', **kw):
        self._seed_source(sid, title, people=people, **kw)


class ConnectDataTests(_ConnectBase):
    """The file's shape, and that every build with a relationship page
    writes it."""

    def test_a_shared_record_joins_two_families(self):
        self._strangers()
        self._census('s-census1900', ('p-aaaaaaaaaa', 'p-iiiiiiiiii'))
        self._run(linked=False)
        data = self._connect()
        self.assertEqual(data['version'], 1)
        self.assertEqual(data['cap'], _lib.CONNECTION_MAX_NAMED)
        self.assertEqual(sorted(data), ['cap', 'people', 'records', 'src', 'ties', 'version',
                                        'wide'])
        self.assertEqual(self._records(), [('s-census1900', ['p-aaaaaaaaaa', 'p-iiiiiiiiii'])])
        self.assertEqual(data['people'], sorted(data['people']))
        # Every person is a chart-data key, so the page can name them.
        chart = self._data()['people']
        self.assertTrue(all(k in chart and not chart[k].get('pv') for k in data['people']))

    def test_a_claim_naming_two_people_joins_them(self):
        self._strangers()
        self._census('s-census1900', ())
        self._seed_claim('c-census1a0', 's-census1900', 'residence', 'Lived on Elm Street',
                         date_edtf='1900', persons=('p-hhhhhhhhhh', 'p-kkkkkkkkkk'))
        self._run(linked=False)
        self.assertEqual(self._records(), [('s-census1900', ['p-hhhhhhhhhh', 'p-kkkkkkkkkk'])])

    def test_the_file_is_written_when_it_joins_nobody(self):
        self._line_family()
        self._run(linked=False)
        self.assertEqual(self._connect(), {'version': 1, 'cap': _lib.CONNECTION_MAX_NAMED,
                                           'people': [], 'records': [], 'src': [],
                                           'ties': [], 'wide': []})

    def test_no_file_without_anyone_to_chart(self):
        self._seed_person('p-aaaaaaaaaa', 'Walter Hartley', living='true')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'data' / 'connect-data.js').exists())

    def test_a_friend_tie_is_written_from_the_first_persons_side(self):
        self._strangers()
        self._seed_source('s-letter0001', 'Letter from Ada', source_type='letter')
        self._seed_claim('c-friendak0', 's-letter0001', 'relationship', 'Friends',
                         persons=('p-aaaaaaaaaa', 'p-kkkkkkkkkk'))
        self._seed_rel('p-aaaaaaaaaa', 'friend', 'p-kkkkkkkkkk', claim_id='c-friendak0')
        self._seed_rel('p-kkkkkkkkkk', 'friend', 'p-aaaaaaaaaa', claim_id='c-friendak0')
        self._run(linked=False)
        self.assertEqual(self._ties(), [('p-aaaaaaaaaa', 'p-kkkkkkkkkk', 'friend')])

    def _power_tie(self, cid, roles: dict[str, str]):
        """One relationship claim with power-tie roles ({pid: role}), and
        the two rows `fha index` writes for it: each person's own role
        (`_lib.POWER_TIE_ROLES`)."""
        edge = {'employee': 'employee', 'employer': 'employer',
                'enslaved': 'enslaved-by', 'enslaver': 'enslaver'}
        sid = 's-' + cid[2:]
        self._seed_source(sid, 'Mill ledger', source_type='other')
        (a, role_a), (b, role_b) = roles.items()
        self._seed_claim(cid, sid, 'relationship', 'A power tie', persons=(a, b), roles=roles)
        self._seed_rel(a, edge[role_a], b, claim_id=cid)
        self._seed_rel(b, edge[role_b], a, claim_id=cid)

    def test_a_power_tie_names_what_the_second_person_is_to_the_first(self):
        # Thomas worked for Ada; Ada is Thomas's employer.
        self._strangers()
        self._power_tie('c-employ000', {'p-aaaaaaaaaa': 'employee', 'p-kkkkkkkkkk': 'employer'})
        self._run(linked=False)
        self.assertEqual(self._ties(), [('p-aaaaaaaaaa', 'p-kkkkkkkkkk', 'employer')])

    def test_an_employee_is_named_as_the_employee(self):
        self._strangers()
        self._power_tie('c-employ000', {'p-aaaaaaaaaa': 'employer', 'p-kkkkkkkkkk': 'employee'})
        self._run(linked=False)
        self.assertEqual(self._ties(), [('p-aaaaaaaaaa', 'p-kkkkkkkkkk', 'employee')])

    def test_enslavement_names_who_enslaved_whom(self):
        # Ida enslaved Ada: Ada is a person Ida enslaved; the other way
        # round, Ida is Ada's enslaver.
        self._strangers()
        self._power_tie('c-enslave00', {'p-iiiiiiiiii': 'enslaver', 'p-kkkkkkkkkk': 'enslaved'})
        self._run(linked=False)
        self.assertEqual(self._ties(), [('p-iiiiiiiiii', 'p-kkkkkkkkkk', 'enslaved')])

    def test_an_enslaver_is_named_as_the_enslaver(self):
        self._strangers()
        self._power_tie('c-enslave00', {'p-iiiiiiiiii': 'enslaved', 'p-kkkkkkkkkk': 'enslaver'})
        self._run(linked=False)
        self.assertEqual(self._ties(), [('p-iiiiiiiiii', 'p-kkkkkkkkkk', 'enslaver')])

    def test_with_search_off_records_still_point_into_the_sources_file(self):
        # sources-data.js is written by every build (the Sources index reads
        # it); search off only drops its person and place positions.
        self._strangers()
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: p-aaaaaaaaaa\nsite:\n  search: false\n', encoding='utf-8')
        self._census('s-census1900', ('p-aaaaaaaaaa', 'p-iiiiiiiiii'))
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'data' / 'search-data.js').exists())
        self.assertEqual(self._records(), [('s-census1900', ['p-aaaaaaaaaa', 'p-iiiiiiiiii'])])


class ConnectDataPrivacyTests(_ConnectBase):
    """Nothing the shared build withholds reaches data/connect-data.js."""

    def test_a_living_middle_person_is_never_a_record_step(self):
        # Ellen is named with the living Walter in one record, and Walter
        # with Ida in another. Walter is Ellen's brother, so the chart data
        # draws him as a Private card; no record may say which record names
        # him, so neither record joins anyone on the shared site.
        self._strangers()
        self._census('s-census1950', ('p-hhhhhhhhhh', 'p-cccccccccc'), title='1950 census')
        self._census('s-letter1960', ('p-cccccccccc', 'p-iiiiiiiiii'), title='Letter')
        self._seed_source('s-friendwi0', 'Club roll', source_type='other')
        self._seed_claim('c-friendwi0', 's-friendwi0', 'relationship', 'Friends',
                         persons=('p-cccccccccc', 'p-iiiiiiiiii'))
        self._seed_rel('p-cccccccccc', 'friend', 'p-iiiiiiiiii', claim_id='c-friendwi0')
        self._seed_rel('p-iiiiiiiiii', 'friend', 'p-cccccccccc', claim_id='c-friendwi0')
        self._run(linked=False)
        text = self._read('data/connect-data.js')
        self.assertNotIn('p-cccccccccc', text)
        self.assertEqual(self._records(), [])
        self.assertEqual(self._ties(), [])
        self._run(linked=True)
        self.assertEqual(self._records(), [('s-census1950', ['p-cccccccccc', 'p-hhhhhhhhhh']),
                                           ('s-friendwi0', ['p-cccccccccc', 'p-iiiiiiiiii']),
                                           ('s-letter1960', ['p-cccccccccc', 'p-iiiiiiiiii'])])
        self.assertEqual(self._ties(), [('p-cccccccccc', 'p-iiiiiiiiii', 'friend')])

    def test_a_restricted_source_is_never_in_the_file(self):
        self._strangers()
        self._census('s-sealedcen', ('p-aaaaaaaaaa', 'p-iiiiiiiiii'), restricted=1)
        self._census('s-census1900', ('p-hhhhhhhhhh', 'p-kkkkkkkkkk'))
        self._run(linked=False)
        self.assertEqual(self._records(), [('s-census1900', ['p-hhhhhhhhhh', 'p-kkkkkkkkkk'])])
        self.assertNotIn('p-iiiiiiiiii', self._read('data/connect-data.js'))
        self._run(linked=True)
        self.assertIn(('s-sealedcen', ['p-aaaaaaaaaa', 'p-iiiiiiiiii']), self._records())

    def test_a_sealed_claim_joins_nobody(self):
        self._strangers()
        self._census('s-census1900', (), frontmatter=(
            '---\nid: s-census1900\ntitle: 1900 census\nsource_type: census\n'
            'citation: "A census."\n---\n\n## Claims\n```yaml\n'
            '- id: c-sealedcl0\n  type: residence\n  value: "Lodger"\n  restricted: true\n'
            '```\n'))
        self._seed_claim('c-sealedcl0', 's-census1900', 'residence', 'Lodger',
                         date_edtf='1900', persons=('p-aaaaaaaaaa', 'p-iiiiiiiiii'))
        self._run(linked=False)
        self.assertEqual(self._records(), [])
        self._run(linked=True)
        self.assertEqual(self._records(), [('s-census1900', ['p-aaaaaaaaaa', 'p-iiiiiiiiii'])])

    def test_a_tie_only_a_sealed_record_backs_is_not_written(self):
        self._strangers()
        self._seed_source('s-sealedlet', 'Sealed letter', source_type='letter', restricted=1)
        self._seed_claim('c-sealedfr0', 's-sealedlet', 'relationship', 'Friends',
                         persons=('p-aaaaaaaaaa', 'p-kkkkkkkkkk'))
        self._seed_rel('p-aaaaaaaaaa', 'friend', 'p-kkkkkkkkkk', claim_id='c-sealedfr0')
        self._seed_rel('p-kkkkkkkkkk', 'friend', 'p-aaaaaaaaaa', claim_id='c-sealedfr0')
        self._run(linked=False)
        self.assertEqual(self._ties(), [])
        self._run(linked=True)
        self.assertEqual(self._ties(), [('p-aaaaaaaaaa', 'p-kkkkkkkkkk', 'friend')])

    def test_a_record_over_the_cap_is_listed_as_wide_only(self):
        self._strangers()
        crowd = [f'p-crowd{n:05d}' for n in range(_lib.CONNECTION_MAX_NAMED)]
        for pid in crowd:
            self._seed_person(pid, f'Crowd {pid[-2:]}', surname='Crowd')
        # A cemetery list naming 16 people: one more than the cap.
        self._census('s-cemetery0', (*crowd, 'p-aaaaaaaaaa'), title='Cemetery list')
        self._census('s-census1900', (crowd[0], 'p-iiiiiiiiii'))
        self._run(linked=False)
        data = self._connect()
        self.assertEqual(len(data['records']), 1)
        self.assertEqual(self._records()[0], ('s-census1900', sorted([crowd[0], 'p-iiiiiiiiii'])))
        self.assertEqual(len(data['wide']), 1)
        self.assertEqual(self._records()[1], ('s-cemetery0', sorted([*crowd, 'p-aaaaaaaaaa'])))

    def test_a_record_naming_fifteen_shown_people_is_under_the_cap(self):
        self._strangers()
        crowd = [f'p-crowd{n:05d}' for n in range(_lib.CONNECTION_MAX_NAMED - 1)]
        for pid in crowd:
            self._seed_person(pid, f'Crowd {pid[-2:]}', surname='Crowd')
        self._census('s-cemetery0', (*crowd, 'p-aaaaaaaaaa'), title='Cemetery list')
        self._run(linked=False)
        data = self._connect()
        self.assertEqual((len(data['records']), len(data['wide'])), (1, 0))


class ConnectDataMatchesLibTests(unittest.TestCase):
    """On example-archive the chain the page can work out from its files is
    `connection_path`'s chain over the same records and ties."""

    @classmethod
    def setUpClass(cls):
        import index as index_mod
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'arc'
        shutil.copytree(EXAMPLE, cls.root, ignore=shutil.ignore_patterns('.cache', 'generated'))
        cls.cfg = site.load_fha_yaml(cls.root)
        cls.out = Path(cls._tmp.name) / 'linked'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(cls.root, cls.cfg)
            site.run_site(cls.root, cls.out, linked=True)
        cls.files = {name: _load(cls.out / 'data' / f'{name}-data.js')
                     for name in ('chart', 'connect', 'sources', 'search')}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_every_pair_has_connection_paths_chain(self):
        chart, connect = self.files['chart'], self.files['connect']
        sources, search = self.files['sources'], self.files['search']
        # The same filter, read from the files the preview publishes: a
        # record with an entry in the sources file, a named chart person
        # with an entry in the search file, every family tie.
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
            want_graph = connection_graph(conn, keep=keep)
        finally:
            conn.close()
        got_graph = file_graph(chart, connect, sources)
        self.assertTrue(connect['records'])
        keys = sorted(chart['people'])
        record_chains = 0
        for a, b in itertools.permutations(keys, 2):
            want = _chain(connection_path(want_graph, a, b))
            got = _chain(connection_path(got_graph, a, b))
            with self.subTest(pair=(a, b)):
                self.assertEqual(got, want)
            record_chains += bool(want and want[1])
        self.assertGreater(record_chains, 50)

    def test_the_file_is_small(self):
        size = (self.out / 'data' / 'connect-data.js').stat().st_size
        self.assertLess(size, 2048)


if __name__ == '__main__':
    unittest.main()
