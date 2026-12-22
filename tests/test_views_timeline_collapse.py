"""
test_views_timeline_collapse.py - a person's timeline shows one line per fact.

When four records give Thomas's birth, his timeline used to show four birth
lines, and a well-documented life ran to hundreds of lines. `fha views
timeline` now folds records that agree, by the rules `fha compare` uses to
say records disagree (TOOLING §7d, `_lib.same_fact_records_disagree`):

  - one line per birth, baptism, death, burial, and marriage per couple,
    with every source cited and the number of records;
  - records that disagree (dates that cannot overlap, places that rule each
    other out) stay on their own lines, so a conflict is never hidden;
  - residence records in a row at one place, and occupation records in a row
    with one value, become a span: "1870 to 1875 - residence: ...";
  - a parked record never folds into a settled one.

Nothing a record said is lost: every source still appears on some line.
"""

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod
import views
from _lib import load_fha_yaml

PID = 'P-aaaaaaaaaa'
WIFE = 'P-cccccccccc'
WIFE2 = 'P-dddddddddd'
COUPLE_DIR = '040 Cur Hartley + Ann Reed'
FAIRVIEW = 'L-fffffffff1'
TOPEKA = 'L-fffffffff2'
KANSAS = 'L-fffffffff3'

_SIDS = [f'S-{d * 10}' for d in '123456789']


def _claim(cid, ctype, value, date, *, persons=(PID,), place=None, place_text=None,
           status='accepted', reviewed='2026-01-01', roles=None):
    lines = [f'- value: "{value}"', f'  id: {cid}', f'  type: {ctype}',
             f'  persons: [{", ".join(persons)}]']
    if roles:
        lines.append(f'  roles: {roles}')
    if date:
        lines.append(f'  date: "{date}"')
    if place:
        lines.append(f'  place: {place}')
    if place_text:
        lines.append(f'  place_text: "{place_text}"')
    lines.append(f'  status: {status}')
    if reviewed:
        lines.append(f'  reviewed: {reviewed}')
    lines += ['  confidence: medium', '  information: primary', '  evidence: direct',
              '  notes: x.']
    return '\n'.join(lines) + '\n'


class _CollapseBase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / 'people' / COUPLE_DIR).mkdir(parents=True)
        (self.root / 'people' / 'stubs').mkdir(parents=True)
        (self.root / 'sources' / 'census').mkdir(parents=True)
        (self.root / 'places').mkdir()
        (self.root / 'fha.yaml').write_text(
            'site:\n  archive_name: Test Archive\nroots:\n  documents: documents\n',
            encoding='utf-8')
        (self.root / 'places' / 'places.yaml').write_text(
            f'- id: {KANSAS}\n  name: Kansas\n  hierarchy: Kansas, USA\n'
            f'- id: {FAIRVIEW}\n  name: Fairview\n  hierarchy: Fairview, Kansas, USA\n'
            f'  within: {KANSAS}\n'
            f'- id: {TOPEKA}\n  name: Topeka\n  hierarchy: Topeka, Kansas, USA\n'
            f'  within: {KANSAS}\n', encoding='utf-8')
        (self.root / 'people' / COUPLE_DIR / f'hartley__cur_{PID}.md').write_text(
            f'---\nid: {PID}\nname: Cur Hartley\nliving: false\ntier: curated\n---\n\n'
            '# Cur Hartley\n', encoding='utf-8')
        for pid, name in ((WIFE, 'Ann Reed'), (WIFE2, 'Bea Moore')):
            (self.root / 'people' / 'stubs' / f'stub_{pid}.md').write_text(
                f'---\nid: {pid}\nname: {name}\nliving: false\ntier: stub\n---\n\n# {name}\n',
                encoding='utf-8')

    def _write(self, *claims_per_source: str) -> None:
        """One source per argument, each holding the claims given."""
        for i, claims in enumerate(claims_per_source):
            sid = _SIDS[i]
            (self.root / 'sources' / 'census' / f'record-{i}_{sid}.md').write_text(
                f'---\nid: {sid}\ntitle: Record {i}\nsource_type: census\n---\n\n'
                f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')
        index_mod.build_index(self.root, load_fha_yaml(self.root))

    def _timeline(self, fmt: str = 'md') -> str:
        res = views.run_timeline(self.root, person_id=PID, fmt=fmt)
        return Path(res.changed[0]).read_text(encoding='utf-8')

    @staticmethod
    def _lines(text: str, needle: str) -> list[str]:
        return [ln for ln in text.splitlines() if ln.startswith('- ') and needle in ln]


class VitalCollapseTests(_CollapseBase):
    def test_agreeing_births_are_one_line_citing_every_source_with_a_count(self):
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born about 1840 in New York', '1840~',
                   place_text='New York'),
            _claim('C-1000000002', 'birth', 'Cur born 1840 at Easton', '1840',
                   place_text='Easton, Washington County, New York'),
            _claim('C-1000000003', 'birth', 'Cur born 4 March 1840', '1840-03-04'))
        text = self._timeline()
        births = self._lines(text, '- birth:')
        self.assertEqual(len(births), 1, text)
        line = births[0]
        # The headline is the most exact record (the site's own pick).
        self.assertTrue(line.startswith('- 1840-03-04 - birth: Cur born 4 March 1840'), line)
        for sid in _SIDS[:3]:
            self.assertIn(f'[[{sid.lower()}]]', line)
        self.assertIn('(3 records)', line)

    def test_disagreeing_births_stay_on_their_own_lines(self):
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1838', '1838'),
            _claim('C-1000000002', 'birth', 'Cur born 1845', '1845'),
            _claim('C-1000000003', 'birth', 'Cur born in Topeka', '1838', place=TOPEKA),
            _claim('C-1000000004', 'birth', 'Cur born in Fairview', '1838', place=FAIRVIEW))
        text = self._timeline()
        births = self._lines(text, '- birth:')
        # 1838 and 1845 cannot be one birth; nor can Topeka and Fairview.
        self.assertEqual(len(births), 3, text)
        self.assertTrue(any('Cur born 1845' in ln and 'records)' not in ln for ln in births))

    def test_marriages_fold_per_couple(self):
        couple1 = f'{{spouse: [{PID}, {WIFE}]}}'
        couple2 = f'{{spouse: [{PID}, {WIFE2}]}}'
        self._write(
            _claim('C-2000000001', 'marriage', 'Cur married Ann', '1865',
                   persons=(PID, WIFE), roles=couple1),
            _claim('C-2000000002', 'marriage', 'Cur and Ann wed', '1865-06',
                   persons=(PID, WIFE), roles=couple1),
            _claim('C-2000000003', 'marriage', 'Cur married Bea', '1865',
                   persons=(PID, WIFE2), roles=couple2))
        text = self._timeline()
        marriages = self._lines(text, '- marriage:')
        self.assertEqual(len(marriages), 2, text)
        ann = next(ln for ln in marriages if 'Ann' in ln)
        bea = next(ln for ln in marriages if 'Bea' in ln)
        self.assertIn('(2 records)', ann)
        self.assertIn(f'[[{_SIDS[0].lower()}]]', ann)
        self.assertIn(f'[[{_SIDS[1].lower()}]]', ann)
        self.assertNotIn('records)', bea)

    def test_a_parked_record_does_not_fold_into_a_settled_one(self):
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1840', '1840'),
            _claim('C-1000000002', 'birth', 'Cur born 1840 maybe', '1840',
                   status='suggested', reviewed='2026-03-01'))
        text = self._timeline()
        births = self._lines(text, '- birth:')
        self.assertEqual(len(births), 2, text)
        self.assertTrue(any('[unconfirmed - parked 2026-03-01]' in ln for ln in births))

    def test_two_claims_on_one_source_cite_it_once(self):
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1840', '1840')
            + _claim('C-1000000002', 'birth', 'Cur born 1840 again', '1840'))
        line = self._lines(self._timeline(), '- birth:')[0]
        self.assertEqual(line.count(f'[[{_SIDS[0].lower()}]]'), 1, line)
        self.assertIn('(2 records)', line)


class SpanTests(_CollapseBase):
    def test_residences_in_a_row_at_one_place_are_a_span_and_a_move_starts_a_new_one(self):
        self._write(
            _claim('C-3000000001', 'residence', 'Cur in Fairview', '1870', place=FAIRVIEW),
            _claim('C-3000000002', 'residence', 'Cur still in Fairview', '1875', place=FAIRVIEW),
            _claim('C-3000000003', 'residence', 'Cur in Topeka', '1880', place=TOPEKA),
            _claim('C-3000000004', 'residence', 'Cur back in Fairview', '1885', place=FAIRVIEW))
        text = self._timeline()
        lines = self._lines(text, 'residence:')
        self.assertEqual(len(lines), 3, text)
        self.assertTrue(lines[0].startswith('- 1870 to 1875 - residence: Cur in Fairview'), lines[0])
        self.assertIn(f'[[{_SIDS[0].lower()}]]', lines[0])
        self.assertIn(f'[[{_SIDS[1].lower()}]]', lines[0])
        self.assertIn('(2 records)', lines[0])
        self.assertTrue(lines[1].startswith('- 1880 - residence: Cur in Topeka'), lines[1])
        self.assertTrue(lines[2].startswith('- 1885 - residence: Cur back in Fairview'), lines[2])

    def test_a_registered_place_and_a_written_place_are_not_joined(self):
        self._write(
            _claim('C-3000000001', 'residence', 'Cur in Easton', '1850',
                   place_text='Easton, Washington County, New York'),
            _claim('C-3000000002', 'residence', 'Cur in Fairview', '1860', place=FAIRVIEW),
            _claim('C-3000000003', 'residence', 'Cur somewhere', '1865'))
        self.assertEqual(len(self._lines(self._timeline(), 'residence:')), 3)

    def test_occupation_with_one_value_is_a_span(self):
        self._write(
            _claim('C-4000000001', 'occupation', 'Farmer', '1870'),
            _claim('C-4000000002', 'occupation', 'farmer', '1880'),
            _claim('C-4000000003', 'occupation', 'Miller', '1885'))
        text = self._timeline()
        lines = self._lines(text, 'occupation:')
        self.assertEqual(len(lines), 2, text)
        self.assertTrue(lines[0].startswith('- 1870 to 1880 - occupation: Farmer'), lines[0])
        self.assertIn('(2 records)', lines[0])

    def test_a_span_sits_under_its_first_year_and_html_says_the_same(self):
        self._write(
            _claim('C-4000000001', 'occupation', 'Farmer', '1878'),
            _claim('C-4000000002', 'occupation', 'Farmer', '1885'))
        text = self._timeline()
        self.assertEqual(re.findall(r'^### (\d{4}s)$', text, flags=re.M), ['1870s'])
        html_text = self._timeline('html')
        self.assertIn('1878 to 1885 - occupation: Farmer', html_text)
        self.assertIn('(2 records)', html_text)


class ReviewFixTests(_CollapseBase):
    """Review of PR #553: records whose fold would hide something stay apart."""

    def _places(self) -> None:
        # Lower-case ids, so the index resolves `within:` and the place
        # hierarchy part of the rule is really exercised.
        (self.root / 'places' / 'places.yaml').write_text(
            f'- id: {KANSAS.lower()}\n  name: Kansas\n  hierarchy: Kansas, USA\n'
            f'- id: {FAIRVIEW.lower()}\n  name: Fairview\n  hierarchy: Fairview, Kansas, USA\n'
            f'  within: {KANSAS.lower()}\n'
            f'- id: {TOPEKA.lower()}\n  name: Topeka\n  hierarchy: Topeka, Kansas, USA\n'
            f'  within: {KANSAS.lower()}\n', encoding='utf-8')

    def test_a_registered_birthplace_and_a_written_one_stay_apart(self):
        # "Fairview" (registered) and "Ohio" (written out) are two places;
        # folding them would hide the conflict behind a count.
        self._places()
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1840 at Fairview', '1840',
                   place=FAIRVIEW.lower()),
            _claim('C-1000000002', 'birth', 'Cur born 1840 in Ohio', '1840',
                   place_text='Ohio, USA'))
        births = self._lines(self._timeline(), '- birth:')
        self.assertEqual(len(births), 2, births)
        self.assertTrue(any('Ohio' in ln for ln in births), births)

    def test_a_registered_birthplace_and_the_same_one_written_out_are_one_line(self):
        self._places()
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1840 at Fairview', '1840',
                   place=FAIRVIEW.lower()),
            _claim('C-1000000002', 'birth', 'Cur born 1840 at Fairview', '1840',
                   place_text='Fairview, Kans.'))
        births = self._lines(self._timeline(), '- birth:')
        self.assertEqual(len(births), 1, births)
        self.assertIn('(2 records)', births[0])

    def test_places_the_words_cannot_settle_keep_their_own_lines(self):
        self._places()
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1840 at Fairview', '1840',
                   place_text='Fairview, Kans.'),
            _claim('C-1000000002', 'birth', 'Cur born 1840 in Breton County', '1840',
                   place_text='Breton County, Kansas'))
        self.assertEqual(len(self._lines(self._timeline(), '- birth:')), 2)

    def test_a_negated_record_is_not_counted_as_support(self):
        self._write(
            _claim('C-1000000001', 'death', 'Cur died 1923', '1923-04-02'),
            _claim('C-1000000002', 'death', 'No death record found in the Ohio index',
                   '1900/1950') + '  negated: true\n')
        deaths = self._lines(self._timeline(), '- death:')
        self.assertEqual(len(deaths), 2, deaths)
        self.assertFalse(any('records)' in ln for ln in deaths), deaths)
        self.assertTrue(any('No death record found' in ln for ln in deaths), deaths)

    def test_a_coarse_residence_does_not_swallow_the_finer_town(self):
        self._places()
        self._write(
            _claim('C-3000000001', 'residence', 'Cur in Kansas', '1870', place=KANSAS.lower()),
            _claim('C-3000000002', 'residence', 'Cur in Topeka', '1875', place=TOPEKA.lower()))
        lines = self._lines(self._timeline(), 'residence:')
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(any('Topeka' in ln for ln in lines), lines)

    def test_a_span_runs_to_the_latest_date_its_records_give(self):
        self._write(
            _claim('C-3000000001', 'residence', 'Cur in Fairview', '1870', place=FAIRVIEW),
            _claim('C-3000000002', 'residence', 'Cur in Fairview (deeds)', '1872/1890',
                   place=FAIRVIEW),
            _claim('C-3000000003', 'residence', 'Cur in Fairview', '1875', place=FAIRVIEW))
        lines = self._lines(self._timeline(), 'residence:')
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('- 1870 to 1890 - residence:'), lines[0])

    def test_a_span_opening_on_an_interval_starts_at_its_start(self):
        self._write(
            _claim('C-3000000001', 'residence', 'Cur in Fairview (deeds)', '1870/1890',
                   place=FAIRVIEW),
            _claim('C-3000000002', 'residence', 'Cur in Fairview', '1875', place=FAIRVIEW))
        lines = self._lines(self._timeline(), 'residence:')
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('- 1870 to 1890 - residence:'), lines[0])

    def test_a_negated_residence_ends_the_span(self):
        # "Not found in Fairview in 1875" between two Fairview records: the
        # span must not read straight across it.
        self._write(
            _claim('C-3000000001', 'residence', 'Cur in Fairview', '1870', place=FAIRVIEW),
            _claim('C-3000000002', 'residence', 'Cur not found in Fairview', '1875',
                   place=FAIRVIEW) + '  negated: true\n',
            _claim('C-3000000003', 'residence', 'Cur in Fairview', '1880', place=FAIRVIEW))
        lines = self._lines(self._timeline(), 'residence:')
        self.assertEqual(len(lines), 3, lines)
        self.assertFalse(any(' to ' in ln.split(' - ')[0] for ln in lines), lines)


class NothingLostTests(_CollapseBase):
    def test_every_source_still_appears(self):
        self._write(
            _claim('C-1000000001', 'birth', 'Cur born 1840', '1840'),
            _claim('C-1000000002', 'birth', 'Cur born about 1840', '1840~'),
            _claim('C-3000000001', 'residence', 'Cur in Fairview', '1870', place=FAIRVIEW),
            _claim('C-3000000002', 'residence', 'Cur in Fairview', '1880', place=FAIRVIEW),
            _claim('C-4000000001', 'occupation', 'Farmer', '1870'),
            _claim('C-4000000002', 'occupation', 'Farmer', '1880'))
        text = self._timeline()
        for sid in _SIDS[:6]:
            self.assertIn(f'[[{sid.lower()}]]', text)
        self.assertEqual(self._timeline(), text)


if __name__ == '__main__':
    unittest.main()
