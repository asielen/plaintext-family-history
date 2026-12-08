"""
test_vital_pick.py - #201: which accepted claim becomes a person's life date.

A person often has several accepted claims for one vital that disagree: a
death certificate's "19 Jan 1941" beside a relative's memory of the funeral,
"about 1940". The headline date used to be whichever claim id sorted first.
Claim ids are random, so the family memory could win, on the person page, on
every chart node and in `fha views tree`, with nothing to say so. GEDCOM took
the earliest `date_min`, which always favoured the vaguest date.

One rule now, `_lib.vital_pick_order`, used by every surface. Where the
records disagree, the version more records support leads, counted the way
`fact_certainty` counts them (#710): two censuses saying about 1840 beat one
low-confidence obituary saying 12 March 1838, however exact. Among records
that agree, and between versions of equal weight, `_lib.vital_pick_key`
decides: a dated claim before an undated one, then the narrowest date
range, then confidence, then claim id. The owner's ruling always wins: a
record he set aside is no longer accepted, so it is never a candidate.

Synthetic tmp archive only - the real archive is never a test bed.
"""

import contextlib
import importlib.util
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import gedcom  # noqa: E402
import views  # noqa: E402
import _lib  # noqa: E402
import find  # noqa: E402
from _lib import vital_pick_key, vital_pick_order  # noqa: E402
from index import build_index  # noqa: E402

# tools/site.py shares its name with the stdlib `site` module, which Python
# has already imported, so it is loaded by path (as tests/test_site.py does).
_spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site'] = site_mod
_spec.loader.exec_module(site_mod)

PID = 'P-aaaaaaaaaa'

PERSON = """---
id: P-aaaaaaaaaa
name: Ann Doe
sex: F
living: false
tier: stub
created: 2026-11-06
---
"""


def _source(sid: str, title: str, claims_yaml: str) -> str:
    return (
        f'---\nid: {sid}\ntitle: {title}\nsource_type: vital-record\n'
        f'source_class: original\npeople:\n  - "[[{PID}|Ann Doe]]"\n'
        f'created: 2026-11-06\n---\n\n## Claims\n```yaml\n{claims_yaml}```\n'
    )


# The lowest claim id carries no date at all, the next the vague memory, the
# highest the certificate: under the old `ORDER BY c.id` pick the undated or
# vague claim always won.
MEMORY = _source('S-2222222222', 'Family memory of the funeral', """\
- value: "Ann died, no date remembered"
  id: C-0000000000
  type: death
  persons: [P-aaaaaaaaaa]
  status: accepted
  confidence: low
- value: "Ann died about 1940"
  id: C-aaaaaaaaaa
  type: death
  persons: [P-aaaaaaaaaa]
  date: 1940~
  status: accepted
  confidence: medium
- value: "Ann born 1880, as the family tells it"
  id: C-bbbbbbbbbb
  type: birth
  persons: [P-aaaaaaaaaa]
  date: 1880
  status: accepted
  confidence: low
""")

CERTIFICATE = _source('S-1111111111', 'Death certificate of Ann Doe', """\
- value: "Ann Doe died 19 January 1941"
  id: C-zzzzzzzzzz
  type: death
  persons: [P-aaaaaaaaaa]
  date: 1941-01-19
  status: accepted
  confidence: high
- value: "Ann Doe born 1880, per the certificate"
  id: C-yyyyyyyyyy
  type: birth
  persons: [P-aaaaaaaaaa]
  date: 1880
  status: accepted
  confidence: high
""")


class VitalPickKeyTests(unittest.TestCase):
    """The rule itself, on plain mappings."""

    @staticmethod
    def _c(cid, date_min, date_max, confidence):
        return {'id': cid, 'date_min': date_min, 'date_max': date_max,
                'confidence': confidence}

    def _best(self, *claims):
        return sorted(claims, key=vital_pick_key)[0]['id']

    def test_an_exact_day_beats_an_about_year(self):
        self.assertEqual(self._best(
            self._c('C-a', '1939-01-01', '1941-12-31', 'medium'),
            self._c('C-z', '1941-01-19', '1941-01-19', 'high')), 'C-z')

    def test_exactness_beats_confidence(self):
        # Confidence first was tried on a real archive and mostly traded an
        # exact month for a year range.
        self.assertEqual(self._best(
            self._c('C-a', '1824-01-01', '1825-12-31', 'high'),
            self._c('C-z', '1825-06-01', '1825-06-30', 'medium')), 'C-z')

    def test_confidence_breaks_an_equal_span(self):
        self.assertEqual(self._best(
            self._c('C-a', '1880-01-01', '1880-12-31', 'low'),
            self._c('C-z', '1880-01-01', '1880-12-31', 'high')), 'C-z')

    def test_an_open_before_date_still_beats_no_date(self):
        # [..1900] is a very wide range, but it is a date.
        self.assertEqual(self._best(
            self._c('C-a', None, None, 'high'),
            self._c('C-z', '0001-01-01', '1900-12-31', 'low')), 'C-z')

    def test_an_exact_year_before_1000_beats_its_decade(self):
        # #207 review: '0999' used to get bounds '999-01-01', which the span
        # parser rejected, so the exact year read as undated and the decade
        # '099X' won even at lower confidence.
        from _lib import edtf_bounds

        def dated(cid, edtf, confidence):
            lo, hi = edtf_bounds(edtf)
            return self._c(cid, lo, hi, confidence)
        self.assertEqual(self._best(
            dated('C-a', '099X', 'high'), dated('C-z', '0999', 'low')), 'C-z')

    def _dated(self, cid, edtf, confidence):
        from _lib import edtf_bounds
        lo, hi = edtf_bounds(edtf)
        return self._c(cid, lo, hi, confidence)

    def test_a_leap_year_does_not_outrank_confidence(self):
        # #207 audit: by raw days 1881 (364) was "narrower" than leap-year
        # 1880 (365), so a low-confidence memory beat the certificate.
        self.assertEqual(self._best(
            self._dated('C-a', '1880', 'high'), self._dated('C-z', '1881', 'low')), 'C-a')

    def test_month_length_does_not_outrank_confidence(self):
        self.assertEqual(self._best(
            self._dated('C-a', '1925-03', 'high'), self._dated('C-z', '1925-02', 'low')), 'C-a')

    def test_two_about_years_go_by_confidence(self):
        self.assertEqual(self._best(
            self._dated('C-a', '1880~', 'high'), self._dated('C-z', '1882~', 'low')), 'C-a')

    def test_a_backwards_interval_does_not_win(self):
        # A typing slip '1950/1940' has a negative width; it must not beat
        # the certificate's exact day by looking narrower than zero.
        self.assertEqual(self._best(
            self._dated('C-a', '1950/1940', 'low'),
            self._dated('C-z', '1941-01-19', 'high')), 'C-z')

    def test_an_index_built_before_padding_still_ranks(self):
        # An index written by the old tools still holds '999-01-01'.
        self.assertEqual(self._best(
            self._c('C-a', '0990-01-01', '0999-12-31', 'high'),
            self._c('C-z', '999-01-01', '999-12-31', 'low')), 'C-z')

    def test_claim_id_is_the_last_tie_break(self):
        self.assertEqual(self._best(
            self._c('C-z', '1880-01-01', '1880-12-31', 'high'),
            self._c('C-a', '1880-01-01', '1880-12-31', 'high')), 'C-a')


class EarlyYearBoundsTests(unittest.TestCase):
    """#207 review: date bounds are ISO strings compared as text (timeline
    order, `fha xref` overlap), so a year must always be four digits."""

    def test_years_before_1000_are_zero_padded(self):
        from _lib import edtf_bounds
        self.assertEqual(edtf_bounds('0999'), ('0999-01-01', '0999-12-31'))
        self.assertEqual(edtf_bounds('0999~'), ('0998-01-01', '1000-12-31'))
        self.assertEqual(edtf_bounds('099X'), ('0990-01-01', '0999-12-31'))
        self.assertEqual(edtf_bounds('0850-03'), ('0850-03-01', '0850-03-31'))
        self.assertEqual(edtf_bounds('0850-03-07'), ('0850-03-07', '0850-03-07'))
        self.assertEqual(edtf_bounds('0000~')[0], '0000-01-01')

    def test_text_order_is_date_order_across_year_1000(self):
        from _lib import edtf_bounds
        self.assertLess(edtf_bounds('0999')[1], edtf_bounds('1000')[0])


class EverySurfaceAgreesTests(unittest.TestCase):
    """End to end: one archive, every surface that shows a life date."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        (cls.root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
        (cls.root / 'people' / 'stubs').mkdir(parents=True)
        (cls.root / 'people' / 'stubs' / 'doe__ann_P-aaaaaaaaaa.md').write_text(
            PERSON, encoding='utf-8')
        (cls.root / 'sources' / 'vital-record').mkdir(parents=True)
        (cls.root / 'sources' / 'vital-record' / 'memory_S-2222222222.md').write_text(
            MEMORY, encoding='utf-8')
        (cls.root / 'sources' / 'vital-record' / 'certificate_S-1111111111.md').write_text(
            CERTIFICATE, encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            result = build_index(cls.root, {'roots': {'documents': 'documents'}})
        assert result.ok, result
        cls.conn = sqlite3.connect(str(cls.root / '.cache' / 'index.sqlite'))
        cls.conn.row_factory = sqlite3.Row
        cls.pid = cls.conn.execute('SELECT id FROM persons').fetchone()['id']

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls._tmp.cleanup()

    def _builder(self):
        builder = site_mod._SiteBuilder(
            self.conn, self.root, {}, self.root / '.cache' / 'site', linked=True)
        builder.prepare()
        return builder

    def test_the_fixture_really_has_three_accepted_deaths(self):
        n = self.conn.execute(
            "SELECT COUNT(*) FROM claims WHERE type = 'death' AND status = 'accepted'"
        ).fetchone()[0]
        self.assertEqual(n, 3)

    def test_person_page_summary(self):
        builder = self._builder()
        page_dir = self.root / '.cache' / 'site' / 'persons'
        rows = {r['label']: r for r in builder._person_summary(self.pid, page_dir)}
        died = next(r for label, r in rows.items() if label.startswith('Died'))
        born = next(r for label, r in rows.items() if label.startswith('Born'))
        self.assertEqual(died['value'], '1941-01-19')
        # Same year on both birth claims: the certificate's high confidence wins.
        self.assertEqual(born['confidence'], 'high')

    def test_site_chart_node(self):
        self.assertEqual(self._builder()._person_vitals(self.pid)['death'], '1941-01-19')

    def test_views_tree_node(self):
        nodes = views._build_nodes_bulk(self.conn, [self.pid])
        self.assertEqual(nodes[self.pid]['vitals']['death'], '1941-01-19')

    def test_gedcom_deat(self):
        rows = gedcom._load_vitals(self.conn, {self.pid})
        self.assertEqual(rows[(self.pid, 'death')]['date_edtf'], '1941-01-19')
        self.assertEqual(rows[(self.pid, 'birth')]['id'].lower(), 'c-yyyyyyyyyy')

    def test_gedcom_file_carries_the_certificate_date(self):
        result = gedcom.run_gedcom(self.root, None, all_persons=True)
        self.assertIn('19 JAN 1941', result['text'])
        self.assertNotIn('ABT 1940', result['text'])


CENSUS_1850, CENSUS_1880, OBITUARY, REGISTER, INDEX = (
    's-cccccccccc', 's-dddddddddd', 's-eeeeeeeeee', 's-aaaaaaaaaa', 's-ffffffffff')


def _birth(cid, sid, lo, hi, confidence='medium', source_class='original', **extra):
    return {'id': cid, 'type': 'birth', 'date_min': lo, 'date_max': hi, 'place_id': None,
            'place_text': None, 'source_id': sid, 'confidence': confidence,
            'source_class': source_class, 'source_type': 'census', **extra}


def _about_1840(cid, sid, **kw):
    return _birth(cid, sid, '1839-01-01', '1841-12-31', **kw)


def _march_1838(cid, sid, **kw):
    return _birth(cid, sid, '1838-03-12', '1838-03-12', **kw)


class BestSupportedVersionTests(unittest.TestCase):
    """`vital_pick_order` on plain records: which version a page leads with
    when the records disagree (#710)."""

    def _best(self, *rows, obtained=None):
        return min(rows, key=vital_pick_order(None, rows, obtained=obtained))['id']

    def test_two_records_that_agree_beat_one_low_confidence_record_more_exact(self):
        # Thomas Hartley: two censuses say about 1840, an obituary of low
        # confidence 12 March 1838. Exactness alone picked the obituary.
        self.assertEqual(self._best(
            _about_1840('c-b', CENSUS_1850), _about_1840('c-c', CENSUS_1880),
            _march_1838('c-a', OBITUARY, confidence='low')), 'c-b')

    def test_a_low_confidence_record_adds_nothing(self):
        # One census against two low-confidence family stories that agree.
        self.assertEqual(self._best(
            _about_1840('c-z', CENSUS_1850),
            _march_1838('c-a', OBITUARY, confidence='low'),
            _march_1838('c-b', REGISTER, confidence='low')), 'c-z')

    def test_versions_of_equal_weight_go_to_the_more_exact(self):
        self.assertEqual(self._best(
            _about_1840('c-a', CENSUS_1850), _march_1838('c-z', OBITUARY)), 'c-z')

    def test_one_high_confidence_original_is_as_strong_as_two_records(self):
        # `fact_certainty` calls such a record well supported on its own, so
        # it ties with two censuses, and the exact date breaks the tie.
        self.assertEqual(self._best(
            _about_1840('c-a', CENSUS_1850), _about_1840('c-b', CENSUS_1880),
            _march_1838('c-z', REGISTER, confidence='high')), 'c-z')

    def test_an_index_and_the_original_it_was_made_from_count_once(self):
        register = _march_1838('c-a', REGISTER)
        index = _march_1838('c-b', INDEX, source_class='derivative')
        obtained = {INDEX: REGISTER}.get
        self.assertEqual(self._best(
            register, index, _about_1840('c-y', CENSUS_1850), _about_1840('c-z', CENSUS_1880),
            obtained=lambda sid: obtained(sid, '')), 'c-y')

    def test_two_claims_from_one_record_count_once(self):
        self.assertEqual(self._best(
            _about_1840('c-y', CENSUS_1850), _about_1840('c-z', CENSUS_1850),
            _march_1838('c-a', OBITUARY)), 'c-a')

    def test_within_a_version_the_most_exact_record_leads(self):
        self.assertEqual(self._best(
            _about_1840('c-a', CENSUS_1850),
            _birth('c-z', REGISTER, '1840-03-03', '1840-03-03')), 'c-z')

    def test_each_person_is_weighed_apart(self):
        # Rows for two people in one call: Thomas's two censuses do not
        # lend weight to his daughter Ethel's records.
        rows = [dict(_about_1840('c-b', CENSUS_1850), person_id='p-thomas'),
                dict(_about_1840('c-c', CENSUS_1880), person_id='p-thomas'),
                dict(_about_1840('c-b', CENSUS_1850), person_id='p-ethel'),
                dict(_march_1838('c-a', OBITUARY), person_id='p-ethel')]
        key = vital_pick_order(None, rows)
        ethel = min((r for r in rows if r['person_id'] == 'p-ethel'), key=key)
        self.assertEqual(ethel['id'], 'c-a')

    def test_a_record_with_no_date_or_place_comes_last(self):
        self.assertEqual(self._best(
            _birth('c-a', OBITUARY, None, None),
            _birth('c-b', CENSUS_1880, None, None),
            _about_1840('c-z', CENSUS_1850, confidence='low')), 'c-z')


THOMAS, MARGARET = 'p-de957bcda1', 'p-cd795c61e0'


def _claim(sid, title, kind, ctype, date, place=None, confidence='medium', status='accepted'):
    return {'sid': sid, 'title': title, 'kind': kind, 'type': ctype, 'date': date,
            'place': place, 'confidence': confidence, 'status': status}


def _write_archive(root: Path, claims: list[dict]) -> None:
    """Thomas Edward Hartley and Margaret A. Cole, with the given claims,
    one source per `sid` (claims sharing an sid share its record). A
    marriage names both as spouses; every other claim is Thomas's."""
    (root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
    (root / 'people').mkdir(parents=True)
    for pid, name, sex, slug in ((THOMAS, 'Thomas Edward Hartley', 'M', 'hartley__thomas_edward'),
                                 (MARGARET, 'Margaret A. Cole', 'F', 'cole__margaret_a')):
        (root / 'people' / f'{slug}_{pid}.md').write_text(
            f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\n'
            'tier: curated\ncreated: 2026-12-07\n---\n', encoding='utf-8')
    by_source: dict[str, list[dict]] = {}
    for c in claims:
        by_source.setdefault(c['sid'], []).append(c)
    n = 0
    for sid, group in by_source.items():
        body = ''
        for c in group:
            n += 1
            persons = f'[{THOMAS}, {MARGARET}]' if c['type'] == 'marriage' else f'[{THOMAS}]'
            body += (f'- value: Thomas {c["type"]} record\n  id: c-{n:010d}\n'
                     f'  type: {c["type"]}\n  persons: {persons}\n'
                     f'  status: {c["status"]}\n  reviewed: 2026-10-04\n'
                     f'  confidence: {c["confidence"]}\n')
            if c['date']:
                body += f"  date: '{c['date']}'\n"
            if c['place']:
                body += f'  place_text: {c["place"]}\n'
            if c['type'] == 'marriage':
                body += f'  roles:\n    spouse: [{THOMAS}, {MARGARET}]\n'
        folder = root / 'sources' / group[0]['kind']
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f'src_{sid}.md').write_text(
            f'---\nid: {sid}\ntitle: {group[0]["title"]}\nsource_type: {group[0]["kind"]}\n'
            f'source_class: original\npeople:\n  - "[[{THOMAS}|Thomas Edward Hartley]]"\n'
            f'created: 2026-12-07\n---\n\n## Claims\n```yaml\n{body}```\n', encoding='utf-8')


def _hartley_claims(census_status: str = 'accepted') -> list[dict]:
    """Two censuses (about 1840), an obituary of low confidence that gives
    12 March 1838, and his death in 1920."""
    return [
        _claim(CENSUS_1850, '1850 census, Easton', 'census', 'birth', '1840~', status=census_status),
        _claim(CENSUS_1880, '1880 census, Fairview', 'census', 'birth', '1840~', status=census_status),
        _claim(OBITUARY, 'Obituary of Thomas Hartley', 'newspaper', 'birth', '1838-03-12',
               confidence='low'),
        _claim(OBITUARY, 'Obituary of Thomas Hartley', 'newspaper', 'death', '1920'),
    ]


class _HartleyArchive(unittest.TestCase):
    claims = _hartley_claims()

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        _write_archive(cls.root, cls.claims)
        with contextlib.redirect_stdout(io.StringIO()):
            result = build_index(cls.root, {'roots': {'documents': 'documents'}})
        assert result.ok, result
        cls.conn = sqlite3.connect(str(cls.root / '.cache' / 'index.sqlite'))
        cls.conn.row_factory = sqlite3.Row
        cls.pid = THOMAS

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls._tmp.cleanup()

    def builder(self):
        builder = site_mod._SiteBuilder(
            self.conn, self.root, {}, self.root / '.cache' / 'site', linked=False)
        builder.prepare()
        return builder

    def every_surface(self) -> dict[str, str]:
        """The birth date each surface shows for Thomas."""
        builder = self.builder()
        page_dir = self.root / '.cache' / 'site' / 'persons'
        born = next(r for r in builder._person_summary(self.pid, page_dir)
                    if r['label'].startswith('Born'))
        rp = views._ReportPrivacy(self.conn, self.root)
        return {
            'person page': born['value'],
            'chart node': builder._person_vitals(self.pid)['birth'] or '',
            'timeline ages': _lib.family_life_events(self.conn, self.pid)['birth']['date_edtf'] or '',
            'family context': _lib._cf_best(self.conn, self.pid, 'birth', {})['date_edtf'] or '',
            'fha views tree': views._build_nodes_bulk(self.conn, [self.pid])[self.pid]['vitals']['birth'] or '',
            'fha views summary': views._summary_own_vital(self.conn, self.pid, ('birth',), {})['date_edtf'] or '',
            'printed report': views._report_pick_vital(rp, self.pid, 'birth')['date_edtf'] or '',
            'gedcom': gedcom._load_vitals(self.conn, {self.pid})[(self.pid, 'birth')]['date_edtf'] or '',
            'find --sounds-like': find._sounds_like_years(self.conn, [self.pid])[self.pid],
        }

    def every_marriage_surface(self) -> dict[str, str]:
        """The wedding date each surface shows for Thomas and Margaret."""
        builder = self.builder()
        page_dir = self.root / '.cache' / 'site' / 'persons'
        married = next(r for r in builder._person_summary(self.pid, page_dir)
                       if r['label'].startswith('Married'))
        rp = views._ReportPrivacy(self.conn, self.root)
        summary = views._summary_region_body(self.conn, self.pid)
        return {
            'person page': married['value'],
            'family page': builder._couple_marriage(self.pid, MARGARET, page_dir)['when'],
            'fha views summary': next(line for line in summary.splitlines() if 'Married' in line),
            'printed report': views._report_marriage(rp, self.pid, MARGARET)['date_edtf'] or '',
            'gedcom': next(iter(gedcom._load_marriages(self.conn).values()))['date_edtf'] or '',
        }

    def assert_every_surface_shows(self, surfaces: dict[str, str], shown: str, never: str = ''):
        for surface, text in surfaces.items():
            with self.subTest(surface=surface):
                self.assertIn(shown, text)
                if never:
                    self.assertNotIn(never, text)


class EverySurfaceLeadsWithTheBestSupportedTests(_HartleyArchive):
    """End to end: Thomas's page, charts, views and exports all lead with
    the two censuses' about 1840 (#710)."""

    def test_every_surface_shows_about_1840(self):
        self.assert_every_surface_shows(self.every_surface(), '1840', never='1838')

    def test_the_gedcom_file_exports_about_1840(self):
        text = gedcom.run_gedcom(self.root, None, all_persons=True)['text']
        self.assertIn('ABT 1840', text)
        self.assertNotIn('12 MAR 1838', text)


class TheOwnersRulingStillWinsTests(_HartleyArchive):
    """He disputed both censuses: the obituary is the one accepted version
    left, and every surface shows it."""
    claims = _hartley_claims(census_status='disputed')

    def test_every_surface_shows_12_march_1838(self):
        self.assert_every_surface_shows(self.every_surface(), '1838')


class ADatedVersionLeadsAPlaceOnlyOneTests(_HartleyArchive):
    """Two records give only where Thomas was born, or where he married;
    one gives the day. Every surface shows the day: a Born or Married line
    with no date beside years under the name that have one tells two
    stories."""
    claims = [
        _claim(CENSUS_1850, '1850 census, Easton', 'census', 'birth', None, place='Ohio'),
        _claim(CENSUS_1880, '1880 census, Fairview', 'census', 'birth', None, place='Ohio'),
        _claim(OBITUARY, 'Obituary of Thomas Hartley', 'newspaper', 'birth', '1838-03-12',
               place='Easton, New York', confidence='low'),
        _claim(OBITUARY, 'Obituary of Thomas Hartley', 'newspaper', 'death', '1920'),
        _claim(REGISTER, 'Fairview church register', 'church-record', 'marriage', None,
               place='Fairview'),
        _claim(INDEX, 'Fairview Gazette notice', 'newspaper', 'marriage', None, place='Fairview'),
        _claim('s-gggggggggg', 'Easton marriage notice', 'newspaper', 'marriage', '1871-02-14',
               place='Easton'),
    ]

    def test_every_surface_shows_the_birth_date(self):
        self.assert_every_surface_shows(self.every_surface(), '1838')

    def test_every_surface_shows_the_wedding_date(self):
        # The views summary writes the day out ("14 February 1871").
        self.assert_every_surface_shows(self.every_marriage_surface(), '1871')


class ARecordThatFitsTwoVersionsSupportsBothTests(_HartleyArchive):
    """The 1850 census's "1838/1841" fits both the obituary's 12 March 1838
    and the 1880 census's about 1840. It supports both, so the low-confidence
    obituary never leads over two records that agree."""
    claims = [
        _claim(OBITUARY, 'Obituary of Thomas Hartley', 'newspaper', 'birth', '1838-03-12',
               confidence='low'),
        _claim(CENSUS_1880, '1880 census, Fairview', 'census', 'birth', '1840~'),
        _claim(CENSUS_1850, '1850 census, Easton', 'census', 'birth', '1838/1841'),
        _claim(OBITUARY, 'Obituary of Thomas Hartley', 'newspaper', 'death', '1920'),
    ]

    def test_every_surface_shows_about_1840(self):
        surfaces = self.every_surface()
        self.assertEqual(surfaces.pop('find --sounds-like'), 'born about 1840, died 1920')
        self.assert_every_surface_shows(surfaces, '1840~', never='1838')


if __name__ == '__main__':
    unittest.main()
