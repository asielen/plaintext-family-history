"""
test_site_kin_partner.py: the relationship line for someone tied to the
family only through a child (TOOLING §12, "Person, head of the page"), and
the home page's sentence about those lines.

A cousin opens the page of a woman who had a child with Thomas's grandson.
No record says they married, so she has no in-law word, and before this her
page said nothing about how she fits. Her line now reads "Had a child with
Warren Hartley, Thomas Hartley's grandson". It names nobody the shared site
hides and rests on no tie it may not show, and it goes only one step: her
own mother gets no line.

The home page says "Every person's page says how they are related to …"
only when that is true of the archive being built.

Built from a synthetic .cache/index.sqlite, as tests/test_site.py does.
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site as base   # noqa: E402  (its fixture helpers)

HOME = 'p-aaaaaaaaaa'      # Thomas, the home person
SON = 'p-bbbbbbbbbb'       # his son
GRANDSON = 'p-cccccccccc'  # his grandson, the son's son
CLARA = 'p-dddddddddd'     # had a child with the grandson; never recorded married
EDITH = 'p-eeeeeeeeee'     # their daughter
CLARA_MA = 'p-ffffffffff'  # Clara's mother
WIFE = 'p-gggggggggg'      # the son's wife (a marriage record)
OTHER = 'p-hhhhhhhhhh'     # someone with no tie at all


class _Partner(base._Base):
    def setUp(self) -> None:
        super().setUp()
        self._n = 0

    def _tie(self, child, parent, *, restricted=0):
        """`parent` is `child`'s parent, on a record of its own."""
        self._n += 1
        sid, cid = f's-t{self._n:09d}', f'c-t{self._n:09d}'
        self._seed_source(sid, f'Record {self._n}', restricted=restricted)
        self._seed_claim(cid, sid, 'relationship', 'parent', persons=(child, parent),
                         roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=cid)
        self._seed_rel(parent, 'child', child, claim_id=cid)

    def _married(self, a, b):
        self._n += 1
        sid, cid = f's-m{self._n:09d}', f'c-m{self._n:09d}'
        self._seed_source(sid, f'Marriage {self._n}')
        self._seed_claim(cid, sid, 'marriage', 'married', persons=(a, b),
                         roles={a: 'spouse', b: 'spouse'})
        self._seed_rel(a, 'spouse', b, claim_id=cid)
        self._seed_rel(b, 'spouse', a, claim_id=cid)

    def _family(self, *, clara_sex='F', edith_living='false', grandson_living='false',
                restricted_tie=0):
        self._seed_person(HOME, 'Thomas Hartley', surname='Hartley')
        self._seed_person(SON, 'Calvin Hartley', surname='Hartley')
        self._seed_person(GRANDSON, 'Warren Hartley', surname='Hartley', living=grandson_living)
        self._seed_person(CLARA, 'Clara Frost', surname='Frost', sex=clara_sex)
        self._seed_person(EDITH, 'Edith Hartley', surname='Hartley', sex='F', living=edith_living)
        self._seed_person(CLARA_MA, 'Ada Frost', surname='Frost', sex='F')
        self._tie(SON, HOME)
        self._tie(GRANDSON, SON)
        self._tie(EDITH, GRANDSON)
        self._tie(EDITH, CLARA, restricted=restricted_tie)
        self._tie(CLARA, CLARA_MA)
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: {HOME}\nsite:\n  home_person: {HOME}\n', encoding='utf-8')

    def _kin(self, pid):
        m = re.search(r'<p class="kin-line">(.*?)</p>', self._read(f'persons/{pid}.html'), re.S)
        return m.group(1) if m else None


class PartnerLineTests(_Partner):

    def test_a_co_parent_of_a_relative_says_whose_child_she_had(self):
        self._family()
        self._run()
        kin = self._kin(CLARA)
        self.assertEqual(
            'Had a child with <a href="p-cccccccccc.html">Warren Hartley</a>, '
            '<a href="p-aaaaaaaaaa.html">Thomas Hartley</a>\'s grandson', kin.strip())
        # No record says they married, so she is not called his wife.
        self.assertNotIn('Wife', kin)

    def test_the_line_does_not_depend_on_her_sex(self):
        self._family(clara_sex='unknown')
        self._run()
        self.assertIn('Had a child with', self._kin(CLARA))

    def test_one_step_only_her_mother_gets_no_line(self):
        self._family()
        self._run()
        self.assertIsNone(self._kin(CLARA_MA))

    def test_one_step_only_a_partner_of_an_in_law_gets_no_line(self):
        # Louisa married Thomas's son (her line: daughter-in-law) and had a
        # child with another man; his line would be two steps from Thomas.
        self._family()
        self._seed_person(WIFE, 'Louisa Denton', surname='Denton', sex='F')
        self._married(SON, WIFE)
        self._seed_person(OTHER, 'Edwin Pryor', surname='Pryor')
        self._seed_person('p-jjjjjjjjjj', 'Nora Pryor', surname='Pryor', sex='F')
        self._tie('p-jjjjjjjjjj', WIFE)
        self._tie('p-jjjjjjjjjj', OTHER)
        self._run()
        self.assertIn('daughter-in-law', self._kin(WIFE))
        self.assertIsNone(self._kin(OTHER))

    def test_a_living_partner_is_never_named_and_gives_no_line(self):
        self._family(grandson_living='true')
        self._run()
        self.assertIsNone(self._kin(CLARA))
        self.assertNotIn('Warren', self._read(f'persons/{CLARA}.html'))

    def test_a_living_shared_child_gives_no_line(self):
        # The line would tell a reader that a living child exists.
        self._family(edith_living='true')
        self._run()
        self.assertIsNone(self._kin(CLARA))

    def test_a_tie_on_a_restricted_record_gives_no_line_but_the_preview_shows_it(self):
        self._family(restricted_tie=1)
        self._run()
        self.assertIsNone(self._kin(CLARA))
        self._run(linked=True)
        self.assertIn('Had a child with', self._kin(CLARA))

    def test_the_nearest_relative_wins(self):
        # Clara also had a child with Calvin himself, Thomas's son.
        self._family()
        self._seed_person(OTHER, 'Lena Frost', surname='Frost', sex='F')
        self._tie(OTHER, CLARA)
        self._tie(OTHER, SON)
        self._run()
        kin = self._kin(CLARA)
        self.assertIn('Calvin Hartley</a>, ', kin)
        self.assertIn("'s son", kin)

    def test_two_children_with_one_partner_say_children(self):
        self._family()
        self._seed_person(OTHER, 'Lena Hartley', surname='Hartley', sex='F')
        self._tie(OTHER, CLARA)
        self._tie(OTHER, GRANDSON)
        self._run()
        self.assertIn('Had children with', self._kin(CLARA))

    def test_a_married_partner_keeps_the_in_law_word(self):
        self._family()
        self._seed_person(WIFE, 'Louisa Denton', surname='Denton', sex='F')
        self._married(SON, WIFE)
        self._run()
        kin = self._kin(WIFE)
        self.assertIn("Thomas Hartley</a>'s daughter-in-law", kin)
        self.assertNotIn('Had a child', kin)

    def test_the_workbench_says_your(self):
        self._family()
        self._run(linked=True, workbench=True)
        self.assertIn('Warren Hartley</a>, your grandson', self._kin(CLARA))


class HomeSentenceTests(_Partner):
    """"Every person's page says how they are related to …" only when it is
    true; "Most people's pages …" when more than half are; else nothing."""

    def _sentence(self):
        home = self._read('index.html')
        m = re.search(r"(\w+) (?:person's page says|people's pages say) how they are related to",
                      home)
        return m.group(1) if m else None

    def test_most_then_every_as_the_pages_gain_lines(self):
        self._family()
        self._run()
        # Son, grandson, Edith (blood), Clara (her child); her mother has none.
        self.assertEqual('Most', self._sentence())
        self._seed_person(WIFE, 'Louisa Denton', surname='Denton', sex='F')
        self._married(SON, WIFE)
        self.conn.execute('DELETE FROM relationships WHERE person_id = ? OR other_id = ?',
                          (CLARA_MA, CLARA_MA))
        self.conn.execute('DELETE FROM persons WHERE id = ?', (CLARA_MA,))
        self._run()
        self.assertEqual('Every', self._sentence())

    def test_no_sentence_when_half_or_fewer_have_a_line(self):
        self._family()
        for i in range(5):
            self._seed_person(f'p-{i}{i}{i}{i}{i}zzzzz', f'Stranger {i}', surname='Stranger')
        self._run()
        self.assertIsNone(self._sentence())
        self.assertNotIn('how they are related to', self._read('index.html'))

    def test_no_home_person_no_sentence(self):
        self._family()
        (self.archive_root / 'fha.yaml').write_text('roots: {}\nsite: {}\n', encoding='utf-8')
        self._run()
        self.assertIsNone(self._sentence())


if __name__ == '__main__':
    unittest.main()
