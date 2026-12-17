"""
test_site_key_facts_short.py: a person's Key facts stay short (#773, 2e).

What a relative sees: on the page of a well-documented ancestor, Born and
Died carry at most three record numbers, then "and 11 more" that opens the
fact's note (or the Records list) with every one; "Lived in" names each town
once per stay, however many houses, wards and streets the records give, and
stops at eight with "and N more" opening the timeline; and a marriage a
record gives without naming the spouse sits in the row of the marriage it
matches, with its record number, not in a row of its own beside it.

What must hold: four or fewer numbers all show (never "and 1 more"); the
numbers a print shows are all of them; the shared site counts only the
records it shows (a sealed record is not counted or named); two named
marriages near the nameless one's date mean it is left alone, and so does no
match; the stay's town is read by the one town reader (`_town_of`); the
marriage's date is worded as the family charts word it.

The archive is real files on disk, indexed with `fha index` and built with
`fha site`.

Run: py -3.14 -m pytest tests/test_site_key_facts_short.py -q
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import busy_person  # noqa: E402
import index as index_mod  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

# tools/site.py, loaded under its own name: `import site` is Python's own.
_spec = importlib.util.spec_from_file_location('fha_site_key_facts_short', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_key_facts_short'] = site_mod
_spec.loader.exec_module(site_mod)

THOMAS, MARGARET, EDITH, RUTH = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd'
MILL, HOUSE, WARD, STOW, SEALED = (
    'l-aaaaaaaaaa', 'l-bbbbbbbbbb', 'l-cccccccccc', 'l-dddddddddd', 'l-eeeeeeee01')
ASH, TOPEKA = 'l-eeeeeeee03', 'l-eeeeeeee04'
FAIR = 'l-eeeeeeee02'
RESIDENCE_SRC = 's-rrrrrrrrrr'

PLACES = f"""\
- id: {MILL}
  name: Millbrook
  hierarchy: Millbrook, Breton County, Kansas, USA
- id: {HOUSE}
  name: 214 Elm Street
  within: {MILL}
- id: {WARD}
  name: Fourth Ward
  within: {MILL}
- id: {STOW}
  name: Stowbridge
  hierarchy: Stowbridge, Ash County, Kansas, USA
- id: {FAIR}
  name: Fairview
  hierarchy: Fairview, Breton County, Kansas, USA
- id: {ASH}
  name: Ashford
  hierarchy: Ashford, Breton County, Ohio, USA
- id: {TOPEKA}
  name: Topeka
  hierarchy: Topeka, Shawnee County, Kansas, USA
- id: {SEALED}
  name: 9 Hidden Lane
  within: {FAIR}
  restricted: true
"""


def _id(prefix: str, n: int) -> str:
    return f'{prefix}-{n:010d}'


def _claim(cid, ctype, persons, roles, date, extra='', status='accepted') -> str:
    return (f'- id: {cid}\n  type: {ctype}\n  value: {ctype}\n'
            f'  persons: [{", ".join(persons)}]\n  roles: {roles}\n  date: "{date}"\n'
            f'{extra}  status: {status}\n  reviewed: 2026-01-01\n'
            '  information: primary\n  evidence: direct\n')


def _source(sid: str, title: str, claims: str, *, restricted: bool = False,
            source_type: str = 'vital-record', source_class: str = '') -> str:
    return (f'---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: {source_type}\n'
            + (f'source_class: {source_class}\n' if source_class else '')
            + ('restricted: true\n' if restricted else '')
            + f'date: 1900\n---\n\n# {title}\n\n## Claims\n```yaml\n{claims}```\n')


class Archive:
    """A small archive written to `root`: Thomas, his people and the records
    each test adds. `add_source` writes one record holding the claims."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.n = 0
        (root / 'fha.yaml').write_text(
            f'roots:\n  documents: documents\nroot_person: {THOMAS}\n', encoding='utf-8')
        for folder in ('people', 'places', 'sources/vital-record'):
            (root / folder).mkdir(parents=True)
        (root / 'places' / 'places.yaml').write_text(PLACES, encoding='utf-8')
        for pid, name, sex in ((THOMAS, 'Thomas Hartley', 'M'), (MARGARET, 'Margaret Cole', 'F'),
                               (EDITH, 'Edith Wren', 'F'), (RUTH, 'Ruth Dunn', 'F')):
            first, last = name.lower().split()
            (root / 'people' / f'{last}__{first}_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {name}\nsex: {sex}\nliving: false\ntier: curated\n---\n\n'
                f'# {name}\n', encoding='utf-8')

    def add_source(self, claims: str, *, title: str | None = None, **kw) -> str:
        self.n += 1
        sid = _id('s', self.n)
        title = title or f'Record number {self.n}'
        (self.root / 'sources' / 'vital-record' / f'rec_{sid}.md').write_text(
            _source(sid, title, claims, **kw), encoding='utf-8')
        return sid

    def birth(self, date='1840-03-03', status='accepted', **kw) -> str:
        self.n += 1
        cid = _id('c', self.n)
        return self.add_source(_claim(cid, 'birth', [THOMAS], f'{{child: [{THOMAS}]}}', date,
                                      status=status), **kw)

    def residence(self, date: str, place: str) -> None:
        self.n += 1
        cid = _id('c', self.n)
        self.add_source(_claim(cid, 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}', date,
                               f'  place: "[[{place}]]"\n'), source_type='vital-record')

    def residence_words(self, date: str, words: str) -> None:
        self.n += 1
        self.add_source(_claim(_id('c', self.n), 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}',
                               date, f'  place_text: {words}\n'))

    def marriage(self, date: str, *, spouse: str | None = MARGARET, place: str = '',
                 words: str = '') -> str:
        self.n += 1
        cid = _id('c', self.n)
        who = [THOMAS, spouse] if spouse else [THOMAS]
        roles = f'{{spouse: [{", ".join(who)}]}}'
        extra = f'  place: "[[{place}]]"\n' if place else ''
        if words:
            extra += f'  place_text: {words}\n'
        return self.add_source(_claim(cid, 'marriage', who, roles, date, extra),
                               title=f'Marriage record {self.n}')


def build(root: Path, *, linked: bool = False) -> Path:
    out = root / '.cache' / ('site-linked' if linked else 'site')
    index_mod.build_index(root, load_fha_yaml(root))
    with unittest.mock.patch.object(site_mod, '_today', return_value='2026-06-15'):
        site_mod.run_site(root, out, linked=linked)
    return out


def _fact(page: str, key: str) -> str:
    """One Key fact's dd."""
    m = re.search(rf'<dt id="fact-{key}">.*?</dt>\s*<dd>(.*?)</dd>', page, re.S)
    return m.group(1) if m else ''


def _shown_numbers(dd: str) -> list[str]:
    """The record numbers a reader sees on screen (not the ones only a print shows)."""
    dd = re.sub(r'<span class="fn-extra">.*?</span>', '', dd, flags=re.S)
    return re.findall(r'<sup class="fn-ref"><a [^>]*>(\d+)</a></sup>', dd)


def _all_numbers(dd: str) -> list[str]:
    return re.findall(r'<sup class="fn-ref"><a [^>]*>(\d+)</a></sup>', dd)


def _more(dd: str) -> str:
    m = re.search(r'<a class="fn-more" href="([^"]+)"[^>]*>and (\d+) more', dd)
    return f'{m.group(2)} {m.group(1)}' if m else ''


def _rows(page: str, label: str) -> list[str]:
    return re.findall(rf'<dt[^>]*>(?:(?!</dt>).)*?{label}</dt>\s*<dd>(.*?)</dd>', page, re.S)


def _lived(page: str) -> str:
    m = re.search(r'<dt id="fact-lived-in">.*?</dt>\s*<dd>(.*?)</dd>', page, re.S)
    return m.group(1) if m else ''


def _text(html_text: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html_text)).strip()


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.arch = Archive(self.root)

    def page(self, *, linked: bool = False) -> str:
        out = build(self.root, linked=linked)
        return (out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')


class SourceNumberCapTests(_Case):

    def born(self, n: int, **kw) -> str:
        for _ in range(n):
            self.arch.birth()
        return _fact(self.page(**kw), 'birth')

    def test_three_numbers_all_show(self) -> None:
        dd = self.born(3)
        self.assertEqual(_shown_numbers(dd), ['1', '2', '3'])
        self.assertEqual(_more(dd), '')

    def test_four_numbers_all_show_and_never_one_more(self) -> None:
        dd = self.born(4)
        self.assertEqual(_shown_numbers(dd), ['1', '2', '3', '4'])
        self.assertNotIn('more', _text(dd))

    def test_five_numbers_show_three_and_two_more(self) -> None:
        dd = self.born(5)
        self.assertEqual(_shown_numbers(dd), ['1', '2', '3'])
        self.assertRegex(_text(dd), r'and 2 more')
        self.assertEqual(_all_numbers(dd), ['1', '2', '3', '4', '5'])   # a print shows them all

    def test_fourteen_numbers_show_three_and_eleven_more_linking_to_the_records(self) -> None:
        dd = self.born(14)
        self.assertEqual(_shown_numbers(dd), ['1', '2', '3'])
        self.assertEqual(_more(dd), '11 #records')
        self.assertEqual(len(_all_numbers(dd)), 14)

    def test_the_records_list_stays_complete(self) -> None:
        for _ in range(14):
            self.arch.birth()
        page = self.page()
        self.assertEqual(len(re.findall(r'<li class="rrow[^"]*" id="fn-\d+"', page)), 14)

    def test_more_opens_the_facts_note_when_it_has_one(self) -> None:
        for _ in range(5):
            self.arch.birth()
        # A sixth record of another year makes the records differ: the fact has a note.
        self.arch.birth(date='1838-01-01')
        dd = _fact(self.page(), 'birth')
        self.assertIn('records differ', dd)
        self.assertEqual(_more(dd), '2 #note-birth')

    def test_more_opens_records_on_a_settled_fact_since_its_note_names_one_record(self) -> None:
        for _ in range(5):
            self.arch.birth()
        self.arch.birth(date='1838-01-01', status='disputed')
        dd = _fact(self.page(), 'birth')
        self.assertIn('settled', dd)
        self.assertEqual(_more(dd), '2 #records')

    def test_more_is_plain_words_when_its_section_is_hidden(self) -> None:
        for _ in range(5):
            self.arch.birth()
        person = next((self.root / 'people').glob(f'*{THOMAS}.md'))
        text = person.read_text(encoding='utf-8')
        person.write_text(text.replace('tier: curated\n', 'tier: curated\nsite:\n  hide: [records]\n', 1),
                          encoding='utf-8')
        dd = _fact(self.page(), 'birth')
        self.assertIn('and 2 more', _text(dd))
        self.assertNotIn('fn-more', dd)

    def test_the_shared_site_counts_only_the_records_it_shows(self) -> None:
        for _ in range(5):
            self.arch.birth()
        sealed = self.arch.birth(restricted=True, title='Sealed adoption file')
        shared = self.page()
        self.assertEqual(_more(_fact(shared, 'birth')), '2 #records')
        self.assertNotIn('Sealed adoption file', shared)
        self.assertNotIn(sealed, shared)
        # The owner's own preview shows every record, so it counts six.
        preview = self.page(linked=True)
        self.assertEqual(_more(_fact(preview, 'birth')), '3 #records')

    def test_an_original_comes_before_a_derivative_among_the_three(self) -> None:
        for _ in range(3):
            self.arch.birth(source_class='derivative')
        for _ in range(2):
            self.arch.birth(source_class='original')
        dd = _fact(self.page(), 'birth')
        shown = _shown_numbers(dd)
        self.assertEqual(len(shown), 3)
        # The two originals are numbered 4 and 5 by the records' order; both lead.
        self.assertTrue({'4', '5'} <= set(shown), shown)
        # A print shows every number, and in number order.
        everything = _all_numbers(dd)
        self.assertEqual(everything, sorted(everything, key=int))
        self.assertEqual(len(everything), 5)
        self.assertNotRegex(re.sub(r'<span class="fn-extra">.*?</span>', '', dd, flags=re.S),
                            r'<sup class="fn-sep">,</sup><sup class="fn-sep">|^<sup class="fn-sep">')


class LivedInTownsTests(_Case):

    def test_a_house_a_ward_and_a_street_in_one_town_give_the_town_once(self) -> None:
        self.arch.residence('1850', HOUSE)
        self.arch.residence('1860', WARD)
        self.arch.residence('1870', MILL)
        row = _text(_lived(self.page()))
        self.assertEqual(row, 'Millbrook')

    def test_the_town_links_to_its_page(self) -> None:
        self.arch.residence('1850', HOUSE)
        self.assertRegex(_lived(self.page()), rf'<a href="\.\./places/{MILL}\.html">Millbrook</a>')

    def test_two_towns_alternate_in_order(self) -> None:
        for year, place in ((1850, HOUSE), (1860, STOW), (1870, WARD), (1880, MILL), (1890, STOW)):
            self.arch.residence(str(year), place)
        # The ward (1870) and the town (1880) are one stay in Millbrook.
        towns = re.findall(r'<a href="[^"]*">([^<]+)</a>', _lived(self.page()))
        self.assertEqual(towns, ['Millbrook', 'Stowbridge', 'Millbrook', 'Stowbridge'])

    def test_a_state_is_named_only_when_no_town_of_the_person_is_in_it(self) -> None:
        self.arch.n += 1
        self.arch.add_source(
            f'- id: {_id("c", self.arch.n)}\n  type: residence\n  value: residence\n'
            f'  persons: [{THOMAS}]\n  roles: {{subject: [{THOMAS}]}}\n  date: 1845\n'
            '  place_text: Kansas\n  status: accepted\n  reviewed: 2026-01-01\n')
        self.arch.residence('1850', MILL)
        self.arch.residence('1860', STOW)
        self.assertEqual(re.findall(r'<a href="[^"]*">([^<]+)</a>', _lived(self.page())),
                         ['Millbrook', 'Stowbridge'])
        self.assertNotIn('Kansas', _lived(self.page()))

    def test_a_state_between_two_towns_elsewhere_stays_and_one_beside_its_town_goes(self) -> None:
        self.arch.residence('1850', ASH)
        self.arch.residence_words('1855', 'Kansas')
        self.arch.residence('1860', ASH)
        self.arch.residence('1870', TOPEKA)
        self.arch.residence_words('1880', 'Kansas')
        dd = re.sub(r'<span class="fact-arrow".*?</span><span class="visually-hidden">.*?</span>', '|',
                    _lived(self.page()), flags=re.S)
        self.assertEqual([_text(x) for x in dd.split('|')], ['Ashford', 'Kansas', 'Ashford', 'Topeka'])

    def test_more_than_eight_stays_stop_at_eight_and_open_the_timeline(self) -> None:
        for n in range(10):
            self.arch.residence(str(1850 + n * 5), MILL if n % 2 == 0 else STOW)
        dd = _lived(self.page())
        on_screen = re.sub(r'<span class="fn-extra">.*?</span>(?= <a class="fn-more")', '', dd, flags=re.S)
        self.assertEqual(len(re.findall(r'Millbrook|Stowbridge', on_screen)), 8)
        # A print shows all ten.
        self.assertEqual(len(re.findall(r'Millbrook|Stowbridge', dd)), 10)
        self.assertTrue(_text(dd).endswith('and 2 more'))
        self.assertRegex(dd, r'<a class="fn-more" href="#timeline"[^>]*>and 2 more</a>')

    def test_a_private_house_is_its_public_town_on_the_shared_site(self) -> None:
        self.arch.residence('1850', SEALED)
        shared = self.page()
        self.assertEqual(_text(_lived(shared)), 'Fairview')
        self.assertNotIn('Hidden Lane', shared)
        # The owner's preview rolls the house up to its town too.
        self.assertEqual(_text(_lived(self.page(linked=True))), 'Fairview')


class SpouselessMarriageTests(_Case):

    def married(self, **kw) -> list[str]:
        return re.findall(r'<dt id="fact-marriage[^"]*">', self.page(**kw))

    def test_the_same_date_folds_into_the_named_marriage(self) -> None:
        self.arch.marriage('1906-02-28', place=MILL)
        self.arch.marriage('1906-02-28', spouse=None, place=MILL)
        page = self.page()
        self.assertEqual(len(self.married()), 1)
        rows = _rows(page, 'Married')
        self.assertEqual(len(rows), 1)
        self.assertIn('Margaret Cole', rows[0])
        # Both records' numbers are on the one row.
        self.assertEqual(sorted(_all_numbers(rows[0])), ['1', '2'])

    def test_an_approximate_date_near_a_named_marriage_folds(self) -> None:
        self.arch.marriage('1921-05-04')
        self.arch.marriage('1922~', spouse=None)
        self.assertEqual(len(self.married()), 1)

    def test_a_town_in_conflict_keeps_its_own_row(self) -> None:
        self.arch.marriage('1906-02-28', place=MILL)
        self.arch.marriage('1906-02-28', spouse=None, place=STOW)
        self.assertEqual(len(self.married()), 2)

    def test_a_house_and_its_town_do_not_conflict(self) -> None:
        self.arch.marriage('1906-02-28', place=MILL)
        self.arch.marriage('1906-02-28', spouse=None, place=HOUSE)
        self.assertEqual(len(self.married()), 1)

    def test_two_exact_dates_that_differ_do_not_fold(self) -> None:
        self.arch.marriage('1906-02-28')
        self.arch.marriage('1907-02-28', spouse=None)
        self.assertEqual(len(self.married()), 2)

    def test_an_open_date_folds_only_when_its_end_is_near(self) -> None:
        self.arch.marriage('1906-02-28')
        self.arch.marriage('[..1920]', spouse=None)
        self.assertEqual(len(self.married()), 2)   # 1920 is fourteen years on, so "before 1920" is its own row

    def test_an_open_date_near_the_named_one_folds(self) -> None:
        self.arch.marriage('1906-02-28')
        self.arch.marriage('[..1907]', spouse=None)
        self.assertEqual(len(self.married()), 1)

    def test_a_named_marriage_hidden_from_the_family_site_does_not_take_the_record(self) -> None:
        # Ruth is living: the shared site leaves her marriage off, so the
        # nameless record has nothing to fold into and keeps its own row;
        # the owner's preview folds it into hers.
        ruth = next((self.root / 'people').glob(f'*{RUTH}.md'))
        ruth.write_text(ruth.read_text(encoding='utf-8').replace('living: false', 'living: true'),
                        encoding='utf-8')
        self.arch.marriage('1906-02-28', spouse=RUTH)
        self.arch.marriage('1906-02-28', spouse=None)
        preview = _rows(self.page(linked=True), 'Married')
        shared = _rows(self.page(), 'Married')
        self.assertEqual(len(preview), 1)
        self.assertIn('Ruth Dunn', preview[0])
        self.assertEqual(len(_all_numbers(preview[0])), 2)
        self.assertEqual(len(shared), 1)
        self.assertNotIn('Ruth', shared[0])
        self.assertEqual(len(_all_numbers(shared[0])), 1)

    def test_a_folded_open_date_does_not_reorder_the_marriages(self) -> None:
        # "before 1907" is stored from year 0001; folded into the 1906
        # marriage it must not pull that marriage ahead of the 1900 one.
        self.arch.marriage('1906-02-28', spouse=RUTH)
        self.arch.marriage('1900-05-01', spouse=MARGARET)
        self.arch.marriage('[..1907]', spouse=None)
        page = self.page()
        rows = _rows(page, 'Married')
        self.assertEqual(len(rows), 2)
        self.assertIn('Margaret Cole', rows[0])
        self.assertIn('Ruth Dunn', rows[1])
        self.assertTrue(page.index('Margaret Cole') < page.index('Ruth Dunn'))
        anchors = re.findall(r'<dt id="(fact-marriage[^"]*)">', page)
        self.assertEqual(anchors[0], 'fact-marriage')
        self.assertIn('Margaret Cole', _text(_fact(page, 'marriage')))

    def test_a_different_state_keeps_its_own_row(self) -> None:
        self.arch.marriage('1906-02-28', place=MILL)
        self.arch.marriage('1906-02-28', spouse=None, words='Ohio')
        self.assertEqual(len(self.married()), 2)

    def test_the_state_of_the_named_town_does_not_clash(self) -> None:
        self.arch.marriage('1906-02-28', place=MILL)
        self.arch.marriage('1906-02-28', spouse=None, words='Kansas')
        self.assertEqual(len(self.married()), 1)

    def test_it_matching_two_named_marriages_keeps_its_own_row(self) -> None:
        self.arch.marriage('1906-02-28', spouse=MARGARET)
        self.arch.marriage('1907-06-01', spouse=RUTH)
        self.arch.marriage('1906~', spouse=None)
        self.assertEqual(len(self.married()), 3)

    def test_no_match_keeps_its_own_row(self) -> None:
        self.arch.marriage('1906-02-28')
        self.arch.marriage('1925', spouse=None)
        self.assertEqual(len(self.married()), 2)

    def test_an_undated_one_keeps_its_own_row(self) -> None:
        self.arch.marriage('1906-02-28')
        self.arch.n += 1
        self.arch.add_source(
            f'- id: {_id("c", self.arch.n)}\n  type: marriage\n  value: married\n'
            f'  persons: [{THOMAS}]\n  roles: {{spouse: [{THOMAS}]}}\n'
            '  status: accepted\n  reviewed: 2026-01-01\n')
        self.assertEqual(len(self.married()), 2)

    def test_born_is_worded_on_the_family_site_and_stored_in_the_preview(self) -> None:
        self.arch.birth('1840~')
        dd = _text(_fact(self.page(linked=False), 'birth'))
        self.assertIn('about 1840', dd)
        self.assertNotIn('1840~', dd)
        dd = _text(_fact(self.page(linked=True), 'birth'))
        self.assertIn('1840~', dd)

    def test_a_marriage_date_follows_the_same_rule_as_born_and_died(self) -> None:
        self.arch.marriage('1922~')
        row = _text(_rows(self.page(linked=False), 'Married')[0])
        self.assertIn('about 1922', row)
        self.assertNotIn('1922~', row)
        row = _text(_rows(self.page(linked=True), 'Married')[0])
        self.assertIn('1922~', row)


class TraceStaysTruthfulTests(_Case):
    """`fha site trace` still names every record behind a fact: the ones
    behind "and 11 more" and the record folded into a marriage."""

    def claims_of(self, element: str) -> set[str]:
        import site_trace
        out = build(self.root)
        got = site_trace.trace(self.root, f'persons/{THOMAS}.html', element, out_dir=out)
        self.assertTrue(got['ok'], got)
        return {c['id'] for f in got['answer']['feeds'] for c in f.get('claims') or []}

    def test_every_record_behind_and_more_is_named(self) -> None:
        for _ in range(14):
            self.arch.birth()
        self.assertEqual(len(self.claims_of('#fact-birth')), 14)

    def test_the_record_folded_into_a_marriage_is_named(self) -> None:
        self.arch.marriage('1906-02-28')
        self.arch.marriage('1906-02', spouse=None)
        self.assertEqual(len(self.claims_of('#fact-marriage')), 2)


class BusyPersonPageTests(unittest.TestCase):
    """The busy man's page (tests/busy_person.py): three wives, a pension
    affidavit that names none of them, and a dozen records of his birth."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name) / 'archive'
        cls.ids = busy_person.make_busy_archive(cls.root)
        busy_person.build_busy_index(cls.root)
        out = Path(cls._tmp.name) / 'site'
        busy_person.build_busy_site(cls.root, out, site_mod, linked=False)
        cls.page = (out / 'persons' / f'{cls.ids["man"]}.html').read_text(encoding='utf-8')

    def test_three_marriages_and_no_nameless_fourth(self) -> None:
        rows = _rows(self.page, 'Married')
        self.assertEqual(len(rows), 3, [_text(r) for r in rows])
        self.assertTrue(all(re.search(r'<a href="[^"]*p-', r) for r in rows))

    def test_the_first_marriage_carries_the_affidavits_number(self) -> None:
        first = _rows(self.page, 'Married')[0]
        self.assertEqual(len(_all_numbers(first)), 5)   # four registers and notices, and the affidavit
        self.assertEqual(len(_shown_numbers(first)), 3)
        self.assertRegex(_text(first), r'and 2 more')
        sid = self.ids['sources']['marriage-1-5']
        row = re.search(rf'<li class="rrow[^"]*" id="fn-(\d+)"[^>]*>(?:(?!</li>).)*{sid}', self.page, re.S)
        self.assertIsNotNone(row, 'the affidavit is not in Records')
        self.assertIn(row.group(1), _all_numbers(first))

    def test_a_record_that_only_says_less_does_not_make_the_marriage_differ(self) -> None:
        first = _rows(self.page, 'Married')[0]
        self.assertNotIn('records differ', _text(first))

    def test_born_and_died_show_three_and_four_numbers(self) -> None:
        self.assertEqual(_shown_numbers(_fact(self.page, 'birth')), ['1', '2', '3'])
        # The June 1864 record that gives only "Ohio" now agrees with the
        # Ashford, Ohio marriage (no `within:` is recorded, the written
        # hierarchy settles it), so it is cited there and the death's
        # numbers come three places later.
        self.assertEqual(_shown_numbers(_fact(self.page, 'death')), ['14', '15', '16', '17'])

    def test_lived_in_names_each_town_once_per_stay(self) -> None:
        row = _text(_lived(self.page))
        self.assertLess(len(row), 200, row)
        self.assertNotIn('Ward', row)
        self.assertNotIn('Elm Street', row)


if __name__ == '__main__':
    unittest.main()
