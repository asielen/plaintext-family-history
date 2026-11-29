"""
test_views_ahnentafel_index.py - `fha views ahnentafel-index`, the owner's
private index of his ancestors and their families (issue #549).

Before this archive the owner kept one hand-written page: every ancestor by the
number of their couple folder, a heading per generation, and under each
ancestor the brothers, sisters and in-laws who matter to that branch, each with
a short code saying how they attach. These tests build that page for a small
Hartley family and check every kind of code the issue names: two sisters who
share an initial, a half-brother from a second marriage, a brother's wife, and
cousins marrying (one person at two numbers).
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod   # noqa: E402
import views                # noqa: E402
from _lib import EXIT_CLEAN, EXIT_ERRORS, load_fha_yaml   # noqa: E402
from test_views_reports import _claim, _person, _rel, _source   # noqa: E402

ADA = 'p-aaaaaaaa01'      # #1 with Ben: the children (living)
BEN = 'p-aaaaaaaa02'
THOMAS = 'p-bbbbbbbb01'   # root_person, #2
RUTH = 'p-bbbbbbbb02'     # his wife, #3, also his first cousin
SAMUEL = 'p-cccccccc01'   # #4
LENA = 'p-cccccccc02'     # #5
ARTHUR = 'p-cccccccc03'   # #6
HELEN = 'p-cccccccc04'    # #7, Samuel's sister
WALTER = 'p-dddddddd01'   # #8, and #14 through Helen
EDITH = 'p-dddddddd02'    # #9, and #15 through Helen
MARY = 'p-eeeeeeee01'     # Thomas's sister, born 1902
MARGARET = 'p-eeeeeeee02'  # Thomas's sister, born 1905: same initial
DAVID = 'p-eeeeeeee03'    # Ruth's brother
JOY = 'p-eeeeeeee04'      # David's wife
PAT = 'p-eeeeeeee05'      # Ruth's sibling, sex not recorded
ALBERT = 'p-ffffffff01'   # Samuel's brother
CHARLES = 'p-ffffffff02'  # Edith's second husband
KARL = 'p-ffffffff03'     # Samuel's half-brother: Edith and Charles's son


def _birth(label: str, pid: str, year: str) -> str:
    return _claim(label, 'birth', [pid], year, roles=f'{{child: {pid}}}')


def _marriage(label: str, a: str, b: str) -> str:
    return _claim(label, 'marriage', [a, b], '1900', roles=f'{{spouse: [{a}, {b}]}}')


class _IndexBase(unittest.TestCase):
    FHA_YAML = f'root_person: {THOMAS}\nroot_generation: children\n'

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        (self.root / 'people' / 'stubs').mkdir(parents=True)
        (self.root / 'sources' / 'vital-record').mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(
            'site:\n  archive_name: Test Archive\n' + self.FHA_YAML, encoding='utf-8')
        people = [
            (ADA, 'Ada Hartley', 'F', 'true'), (BEN, 'Ben Hartley', 'M', 'true'),
            (THOMAS, 'Thomas Hartley', 'M', 'true'), (RUTH, 'Ruth Cole', 'F', 'true'),
            (SAMUEL, 'Samuel Hartley', 'M', 'false'), (LENA, 'Lena Ward', 'F', 'false'),
            (ARTHUR, 'Arthur Cole', 'M', 'false'), (HELEN, 'Helen Hartley', 'F', 'false'),
            (WALTER, 'Walter Hartley', 'M', 'false'), (EDITH, 'Edith Moss', 'F', 'false'),
            (MARY, 'Mary Hartley', 'F', 'false'), (MARGARET, 'Margaret Hartley', 'F', 'false'),
            (DAVID, 'David Cole', 'M', 'false'), (JOY, 'Joy Baker', 'F', 'false'),
            (PAT, 'Pat Cole', '', 'false'), (ALBERT, 'Albert Hartley', 'M', 'false'),
            (CHARLES, 'Charles Fenn', 'M', 'false'), (KARL, 'Karl Fenn', 'M', 'false'),
        ]
        for pid, name, sex, living in people:
            text = _person(pid, name, sex, living)
            if not sex:
                text = text.replace('sex: \n', '')
            (self.root / 'people' / 'stubs' / f'x__{pid}.md').write_text(text, encoding='utf-8')
        claims = ''.join([
            _rel('r-kids-a', ADA, [THOMAS, RUTH]), _rel('r-kids-b', BEN, [THOMAS, RUTH]),
            _rel('r-thomas', THOMAS, [SAMUEL, LENA]), _rel('r-mary', MARY, [SAMUEL, LENA]),
            _rel('r-margaret', MARGARET, [SAMUEL, LENA]),
            _rel('r-ruth', RUTH, [ARTHUR, HELEN]), _rel('r-david', DAVID, [ARTHUR, HELEN]),
            _rel('r-pat', PAT, [ARTHUR, HELEN]),
            _rel('r-samuel', SAMUEL, [WALTER, EDITH]), _rel('r-helen', HELEN, [WALTER, EDITH]),
            _rel('r-albert', ALBERT, [WALTER, EDITH]), _rel('r-karl', KARL, [EDITH, CHARLES]),
            _marriage('m-david', DAVID, JOY), _marriage('m-edith', EDITH, CHARLES),
            _birth('b-ada', ADA, '1930'), _birth('b-ben', BEN, '1932'),
            # Margaret is listed before Mary in the file; birth order still
            # makes Mary the first m.
            _birth('b-margaret', MARGARET, '1905'), _birth('b-mary', MARY, '1902'),
        ])
        (self.root / 'sources' / 'vital-record' / 'x_s-1111111111.md').write_text(
            _source('s-1111111111', 'Hartley family Bible', 'Hartley family Bible.', claims),
            encoding='utf-8')
        index_mod.build_index(self.root, load_fha_yaml(self.root))

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def run_index(self, generations=None, collaterals='siblings'):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = views.run_ahnentafel_index(self.root, generations, collaterals)
        return result, out.getvalue(), err.getvalue()

    def text(self, generations=None, collaterals='siblings') -> str:
        result, out, err = self.run_index(generations, collaterals)
        self.assertEqual(result.exit_code, EXIT_CLEAN, out + err)
        return Path(result.changed[0]).read_text(encoding='utf-8')

    def add(self, people, claims: str = '') -> None:
        """More relatives and a second source on top of the base family."""
        for pid, name, sex, living, extra in people:
            (self.root / 'people' / 'stubs' / f'x__{pid}.md').write_text(
                _person(pid, name, sex, living, extra), encoding='utf-8')
        if claims:
            (self.root / 'sources' / 'vital-record' / 'x_s-2222222222.md').write_text(
                _source('s-2222222222', 'Cole letters', 'Cole letters.', claims),
                encoding='utf-8')
        index_mod.build_index(self.root, load_fha_yaml(self.root))

    def line(self, text: str, code: str, pid: str, indent: int = 0, tail: str = '') -> None:
        pattern = (rf'(?m)^{" " * indent}- {re.escape(code)} \[\[{pid}\|[^\]]+\]\]'
                   rf'{re.escape(tail)}$')
        self.assertRegex(text, pattern)


class AhnentafelIndexCodeTests(_IndexBase):
    def test_numbers_match_the_couple_folders_and_the_children_share_number_one(self):
        text = self.text()
        self.assertTrue((self.root / 'generated' / 'views' / 'ahnentafel-index.md').is_file())
        self.assertIn('# Index of ancestors and their families', text)
        self.assertIn('## Generation 0', text)
        self.line(text, '001', ADA)
        self.line(text, '001', BEN)
        self.line(text, '002', THOMAS)
        self.line(text, '003', RUTH)
        self.line(text, '004', SAMUEL)
        self.line(text, '005', LENA)
        self.line(text, '006', ARTHUR)
        self.line(text, '007', HELEN)
        self.assertLess(text.index(ADA), text.index(BEN))
        self.assertLess(text.index('## Generation 1'), text.index(THOMAS))

    def test_two_sisters_with_one_initial_take_a_digit_in_birth_order(self):
        text = self.text()
        self.line(text, '004m', MARY, 2)
        self.line(text, '004m2', MARGARET, 2)

    def test_a_brother_is_his_fathers_number_and_a_capital(self):
        text = self.text()
        self.line(text, '006D', DAVID, 2)
        self.line(text, '008A', ALBERT, 2)

    def test_unknown_sex_takes_the_capital_and_says_so(self):
        self.line(self.text(), '006P', PAT, 2, ' (sex not recorded)')

    def test_a_half_brother_from_a_second_marriage_hangs_from_the_other_husband(self):
        self.line(self.text(), '009.C.K', KARL, 2)

    def test_cousins_marrying_home_to_the_folder_number_with_the_other_noted(self):
        text = self.text()
        self.line(text, '008', WALTER, 0, ' (also no. 14)')
        self.line(text, '009', EDITH, 0, ' (also no. 15)')
        self.assertEqual(text.count(f'[[{WALTER}|'), 1)
        # Helen is an ancestor (no. 7), never also listed as Samuel's sister.
        self.assertEqual(text.count(f'[[{HELEN}|'), 1)

    def test_siblings_mode_leaves_spouses_out_and_families_adds_them(self):
        self.assertNotIn(JOY, self.text())
        self.assertNotIn(CHARLES, self.text())
        text = self.text(collaterals='families')
        self.line(text, '006D.j', JOY, 4)
        self.line(text, '009.C', CHARLES, 2)
        self.assertEqual(text.count(f'[[{KARL}|'), 1)

    def test_none_lists_ancestors_only(self):
        text = self.text(collaterals='none')
        self.assertNotIn(MARY, text)
        self.line(text, '004', SAMUEL)

    def test_generations_stops_at_the_heading_asked_for(self):
        text = self.text(generations=1)
        self.line(text, '003', RUTH)
        self.assertNotIn('## Generation 2', text)
        self.assertNotIn(f'- 004 [[{SAMUEL}', text)

    def test_the_page_is_the_same_on_every_run(self):
        first = self.text(collaterals='families')
        self.assertEqual(first, self.text(collaterals='families'))

    def test_living_relatives_are_named_on_this_private_page(self):
        self.assertIn('Ada Hartley', self.text())

    def test_bad_flags_and_no_root_person_are_refused(self):
        self.assertEqual(self.run_index(collaterals='cousins')[0].exit_code, EXIT_ERRORS)
        self.assertEqual(self.run_index(generations=0)[0].exit_code, EXIT_ERRORS)
        (self.root / 'fha.yaml').write_text('site:\n  archive_name: Test Archive\n',
                                            encoding='utf-8')
        index_mod.build_index(self.root, load_fha_yaml(self.root))
        result, _out, err = self.run_index()
        self.assertEqual(result.exit_code, EXIT_ERRORS)
        self.assertIn('no root_person', err)


MINNIE = 'p-eeeeeeee06'   # Thomas's sister, "about 1904" written on her record only
MAUD = 'p-eeeeeeee07'     # Thomas's sister, "born before 1910"
KIT = 'p-eeeeeeee08'      # Mary and David's son


class AhnentafelIndexReviewTests(_IndexBase):
    """Cases a review of the first cut caught (PR #564)."""

    def test_sisters_keep_birth_order_whatever_kind_of_date_they_carry(self):
        # An "about" date written on the person's record and a "before"
        # date on a claim used to sort as text: the about-1904 sister came
        # last and the before-1910 one first, so the owner's codes (which he
        # also uses in file names) came out in the wrong order.
        self.add([(MINNIE, 'Minnie Hartley', 'F', 'false', 'birth: ~1904\n'),
                  (MAUD, 'Maud Hartley', 'F', 'false', '')],
                 _rel('r-minnie', MINNIE, [SAMUEL, LENA]) + _rel('r-maud', MAUD, [SAMUEL, LENA])
                 + _birth('b-maud', MAUD, '../1910'))
        text = self.text()
        self.line(text, '004m', MARY, 2)
        self.line(text, '004m2', MINNIE, 2)
        self.line(text, '004m3', MARGARET, 2)
        self.line(text, '004m4', MAUD, 2)

    def test_a_mistyped_date_on_a_record_does_not_stop_the_page(self):
        # `fha index` takes `birth: 1900-13` on a record as written; the
        # page must still be written, with that sister sorted as undated.
        self.add([(MINNIE, 'Minnie Hartley', 'F', 'false', 'birth: 1900-13\n')],
                 _rel('r-minnie', MINNIE, [SAMUEL, LENA]))
        text = self.text()
        self.line(text, '004m3', MINNIE, 2)

    def test_a_brother_who_married_an_in_law_stays_under_his_own_family(self):
        # Ruth's brother David married Thomas's sister Mary. With families
        # on, David used to appear only as Mary's husband and vanish from
        # under Ruth, with a different code than the siblings page gave him.
        self.add([(KIT, 'Kit Cole', 'M', 'false', '')],
                 _marriage('m-mary', MARY, DAVID) + _rel('r-kit', KIT, [DAVID, MARY]))
        siblings = self.text()
        self.line(siblings, '006D', DAVID, 2)
        text = self.text(collaterals='families')
        self.line(text, '006D', DAVID, 2)
        self.line(text, '004m.D', DAVID, 4, ' (listed as 006D)')
        self.assertEqual(text.count(f'[[{KIT}|'), 1)

    def test_the_key_says_the_other_parents_line_has_no_folders(self):
        self.assertIn('no couple folders', self.text())


class AhnentafelIndexChildlessTests(_IndexBase):
    """`root_generation: children` with no children recorded yet: SPEC §12.2
    makes the researcher and spouse #2 and #3."""

    FHA_YAML = f'root_person: {JOY}\nroot_generation: children\n'

    def test_the_only_spouse_is_number_three(self):
        text = self.text()
        self.line(text, '002', JOY)
        self.line(text, '003', DAVID)
        self.line(text, '006', ARTHUR)
        self.line(text, '007', HELEN)


class AhnentafelIndexSelfAnchorTests(_IndexBase):
    """Anchored at Ada (`root_generation: self`) the same family numbers one
    generation up, and cousins marrying are caught inside a single walk."""

    FHA_YAML = f'root_person: {ADA}\n'

    def test_ada_is_one_and_her_brother_hangs_from_their_parents(self):
        text = self.text()
        self.line(text, '001', ADA)
        self.line(text, '002B', BEN, 2)
        self.line(text, '004', SAMUEL)
        self.line(text, '008', WALTER, 0, ' (also no. 14)')
        self.line(text, '009', EDITH, 0, ' (also no. 15)')
        self.line(text, '004m', MARY, 2)

    def test_obsidian_links_point_at_the_record_files(self):
        (self.root / 'fha.yaml').write_text(
            f'site:\n  archive_name: Test Archive\nroot_person: {ADA}\nlinks: obsidian\n',
            encoding='utf-8')
        index_mod.build_index(self.root, load_fha_yaml(self.root))
        text = self.text()
        self.assertIn(f'- 001 [[x__{ADA}|Ada Hartley]]', text)


class AhnentafelIndexPrivacyTests(_IndexBase):
    def test_fha_site_never_ships_the_index(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('fha_site_aix', ROOT / 'tools' / 'site.py')
        site_mod = importlib.util.module_from_spec(spec)
        sys.modules['fha_site_aix'] = site_mod
        spec.loader.exec_module(site_mod)
        self.text(collaterals='families')
        out = self.root / 'generated' / 'site'
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            site_mod.run_site(self.root, out)
        self.assertTrue(out.is_dir(), sink.getvalue())
        for path in out.rglob('*'):
            self.assertNotIn('ahnentafel-index', path.name)
            if path.is_file() and path.suffix in ('.html', '.js', '.json', '.md', '.txt'):
                body = path.read_text(encoding='utf-8', errors='replace')
                self.assertNotIn('Index of ancestors and their families', body, path)
                self.assertNotIn('004m2', body, path)

    def test_the_views_folder_is_ignored_by_git_in_a_new_archive(self):
        ignore = (ROOT / 'archive-template' / '.gitignore').read_text(encoding='utf-8')
        self.assertIn('\n/generated/\n', ignore)


if __name__ == '__main__':
    unittest.main()
