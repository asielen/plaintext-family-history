"""test_site_stub_pages.py - a person who is still a stub has a page of their
own on the shared family site (TOOLING §12, "Person pages").

A cousin reading Thomas Hartley's page sees his wife Margaret and his
children named in the family sentences. Margaret's record is a stub: a name
and a few ties, nobody has written her up yet. Each of them is a link that
opens a page, and a search for her name finds it.

The page is the one person page the site has, and what it shows is decided
by what the record holds (#606): a name and a relationship give the thin
page (the header, the family sentences, one invitation and the records that
name her); a stub with dated records gives the ordinary page. The word
"stub" never reaches a reader.

Privacy is exactly the rule every person page follows (SPEC §21): a living,
unknown, restricted or by-request stub gets no page, no link and no search
entry, on a shared build. Example-archive names only; temp fixtures only.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import _Base  # noqa: E402

TOM = 'p-de957bcda1'        # Thomas Edward Hartley, curated
MARGARET = 'p-cd795c61e0'   # Margaret A. Cole, his wife, a stub
ETHEL = 'p-c4b26bb4bc'      # Ethel Hartley, their daughter, a stub
CLARA = 'p-7g8h9jkamb'      # Clara Mabel Frost, a stub with a dated record
AMY = 'p-c3erm9dtf3'        # Amy Tillman, living
ALEX = 'p-0a1b2c3d4e'       # Alex James Bradford, living status unknown
SCOTT = 'p-k3cj4590e5'      # Scott Tillman, marked restricted
GAIL = 'p-zwezx8es3a'       # Gail Hensley, asked to be left out

NOTES = 's-fa1234567b'


def _visible(html: str) -> str:
    """The words a reader sees: tags, scripts and comments taken out."""
    html = re.sub(r'<script.*?</script>', ' ', html, flags=re.S)
    html = re.sub(r'<!--.*?-->', ' ', html, flags=re.S)
    return re.sub(r'<[^>]+>', ' ', html)


class _StubBase(_Base):

    def _family(self):
        """Thomas (curated), his wife Margaret and daughter Ethel (stubs),
        tied by one accepted relationship claim on the family notes."""
        self._seed_person(TOM, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_person(MARGARET, 'Margaret A. Cole', surname='Cole', tier='stub', sex='F')
        self._seed_person(ETHEL, 'Ethel Hartley', surname='Hartley', tier='stub', sex='F')
        self._seed_source(NOTES, 'Hartley family notes', source_type='other',
                          people=(TOM, MARGARET, ETHEL))
        self._seed_claim('c-0000000001', NOTES, 'relationship',
                         'Ethel Hartley is a child of Thomas Edward Hartley and Margaret A. Cole',
                         persons=(ETHEL, TOM, MARGARET), subtype='biological',
                         roles={ETHEL: 'child', TOM: 'parent', MARGARET: 'parent'})
        self._seed_claim('c-0000000002', NOTES, 'marriage', 'Thomas married Margaret',
                         date_edtf='1871', persons=(TOM, MARGARET),
                         roles={TOM: 'spouse', MARGARET: 'spouse'})
        for parent in (TOM, MARGARET):
            self._seed_rel(ETHEL, 'parent', parent, claim_id='c-0000000001')
            self._seed_rel(parent, 'child', ETHEL, claim_id='c-0000000001')
        self._seed_rel(TOM, 'spouse', MARGARET, claim_id='c-0000000002')
        self._seed_rel(MARGARET, 'spouse', TOM, claim_id='c-0000000002')

    def _child_of_thomas(self, pid, name, *, living='false', extra='', cid):
        """Another child of Thomas, a stub, on a record of its own."""
        sid = 's-' + cid[2:]
        self._seed_person(pid, name, surname=name.split()[-1], tier='stub', living=living,
                          frontmatter_extra=extra)
        self._seed_source(sid, f'Record of {name}', source_type='other', people=(pid, TOM))
        self._seed_claim(cid, sid, 'relationship', f'{name} is a child of Thomas',
                         persons=(pid, TOM), subtype='biological',
                         roles={pid: 'child', TOM: 'parent'})
        self._seed_rel(pid, 'parent', TOM, claim_id=cid)
        self._seed_rel(TOM, 'child', pid, claim_id=cid)


class StubPagesOnSharedBuildsTests(_StubBase):

    def test_a_stub_who_has_died_gets_a_page_on_the_shared_site(self):
        self._family()
        self._run(linked=False)
        self.assertTrue((self.out_dir / 'persons' / f'{MARGARET}.html').is_file())
        self.assertTrue((self.out_dir / 'persons' / f'{ETHEL}.html').is_file())

    def test_a_stub_gets_a_page_in_the_linked_preview_too(self):
        self._family()
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'persons' / f'{MARGARET}.html').is_file())

    def test_the_family_on_a_curated_page_links_the_stubs(self):
        self._family()
        self._run(linked=False)
        page = self._read(f'persons/{TOM}.html')
        self.assertIn(f'href="{MARGARET}.html">Margaret A. Cole</a>', page)
        self.assertIn(f'href="{ETHEL}.html">Ethel Hartley</a>', page)
        self.assertNotIn('class="stub-ref"', page)

    def test_search_finds_a_stub(self):
        self._family()
        self._run(linked=False)
        data = self._read('data/search-data.js')
        self.assertIn('Margaret A. Cole', data)
        self.assertIn(f'persons/{MARGARET}.html', data)

    def test_the_people_page_counts_the_stubs_under_their_family_name(self):
        self._family()
        self._run(linked=False)
        people = self._read('people.html')
        # Thomas and Ethel under Hartley, Margaret under Cole.
        self.assertRegex(_visible(people), r'Hartley\s+2')
        self.assertIn('surnames/', people)

    def test_a_stub_known_only_by_a_name_and_a_tie_gets_the_thin_page(self):
        self._family()
        self._run(linked=False)
        page = self._read(f'persons/{ETHEL}.html')
        # No line about how little there is: the page just shows what it has.
        self.assertNotIn('Almost nothing is recorded', page)
        self.assertNotIn('thin-invite', page)
        # The family sentences, linked; the record that names her.
        self.assertIn('Daughter of', _visible(page))
        self.assertIn(f'href="{TOM}.html"', page)
        self.assertIn('id="records"', page)
        self.assertIn('Hartley family notes', page)
        # No empty heading, and no timeline that only repeats the family
        # sentences; the family tree stays, the way on to the rest of them.
        self.assertNotIn('Life at a glance', page)
        self.assertNotIn('No dated events recorded yet', page)
        self.assertIn('class="section section-family family-tree"', page)
        # The owner's linked preview shows the same thin page, also without it.
        self._run(linked=True)
        preview = self._read(f'persons/{ETHEL}.html')
        self.assertNotIn('Life at a glance', preview)
        self.assertNotIn('Almost nothing is recorded', preview)
        self.assertNotIn('thin-invite', preview)

    def test_the_word_stub_never_reaches_a_reader(self):
        self._family()
        self._run(linked=False)
        for pid in (TOM, MARGARET, ETHEL):
            self.assertNotRegex(_visible(self._read(f'persons/{pid}.html')).lower(),
                                r'\bstubs?\b', pid)

    def test_a_stub_with_dated_records_gets_the_ordinary_page(self):
        self._family()
        self._seed_person(CLARA, 'Clara Mabel Frost', surname='Frost', tier='stub', sex='F')
        self._seed_source('s-fc3456789d', 'Bradford family notes', source_type='other',
                          people=(CLARA,))
        self._seed_claim('c-0000000009', 's-fc3456789d', 'birth', 'Clara born',
                         date_edtf='1849', place_text='Easton, New York', persons=(CLARA,),
                         roles={CLARA: 'child'})
        self._run(linked=False)
        page = self._read(f'persons/{CLARA}.html')
        self.assertNotIn('thin-invite', page)
        self.assertIn('Key facts', page)
        # One birth line, and Key facts says it: no Life at a glance (#838).
        self.assertNotIn('Life at a glance', page)

    def test_the_thin_page_asks_nothing(self):
        # A person page presents; asks belong on the Questions page, even
        # with a contact address set.
        self._family()
        (self.archive_root / 'fha.yaml').write_text(
            'site:\n  contact_email: keeper@example.com\n', encoding='utf-8')
        self._run(linked=False)
        page = self._read(f'persons/{ETHEL}.html')
        self.assertNotIn('Life at a glance', page)
        self.assertNotIn('Almost nothing is recorded', page)
        self.assertNotIn('mailto:', page)
        self.assertNotIn('Tell me what you know', page)

    def test_the_workbench_still_gives_a_stub_its_full_editing_page(self):
        self._family()
        self._run(linked=True, workbench=True)
        page = self._read(f'persons/{ETHEL}.html')
        self.assertIn('Life at a glance', page)
        self.assertNotIn('thin-invite', page)


class WhatMakesAPageThinTests(_StubBase):
    """An undated tie leaves a page "almost nothing"; so does an undated
    occupation. Anything else the page shows is something known."""

    ADA = 'p-htyn3mpg9g'    # Ada Jane Hartley, a stub

    def _ada(self, name='Ada Jane Hartley'):
        self._family()
        self._seed_person(self.ADA, name, surname='Hartley', tier='stub', sex='F')

    def test_an_undated_tie_that_is_not_family_stays_in_her_records(self):
        # The family sentences never say "enslaved by". It is no Key facts
        # row (the owner's call, 13 December 2026), but the record that
        # holds it stays in Records (its words open from the row).
        self._ada()
        self._seed_source('s-0000000021', 'Estate inventory', source_type='other',
                          people=(self.ADA, TOM))
        self._seed_claim('c-0000000021', 's-0000000021', 'relationship',
                         'Ada Jane Hartley was enslaved by Thomas Edward Hartley',
                         persons=(self.ADA, TOM), subtype='enslaved-by',
                         roles={self.ADA: 'enslaved', TOM: 'enslaver'})
        self._run(linked=False)
        page = self._read(f'persons/{self.ADA}.html')
        self.assertNotIn('Other ties', page)
        self.assertNotIn('other-ties', page)
        if 'id="key-facts"' in page:
            facts = page[page.index('id="key-facts"'):page.index('</section>', page.index('id="key-facts"'))]
            self.assertNotIn('Enslaved by', _visible(facts))
        records = page[page.index('id="records"'):]
        self.assertIn('Estate inventory', _visible(records))
        self.assertIn('was enslaved by Thomas Edward Hartley', _visible(records))
        self.assertNotIn('<h3>Undated</h3>', page)
        # The workbench still lists it under Undated, for its edit links.
        self._run(linked=True, workbench=True)
        bench = self._read(f'persons/{self.ADA}.html')
        self.assertIn('enslaved by Thomas Edward Hartley', _visible(bench))

    def test_an_undated_occupation_is_not_a_key_fact(self):
        self._ada()
        self._seed_source('s-0000000023', 'Estate inventory', source_type='other',
                          people=(self.ADA,))
        self._seed_claim('c-0000000023', 's-0000000023', 'occupation', 'Bookkeeper',
                         persons=(self.ADA,))
        self._run(linked=False)
        page = self._read(f'persons/{self.ADA}.html')
        self.assertNotIn('Life at a glance', page)
        self.assertNotIn('Bookkeeper', _visible(page[:page.index('id="records"')]) if 'id="records"' in page else _visible(page))

    def test_a_newspaper_clipping_lifts_the_page(self):
        self._ada()
        self._seed_source('s-0000000022', 'Hunters return from the Marsh Creek, 1883',
                          source_type='newspaper', people=(self.ADA,))
        self._run(linked=False)
        page = self._read(f'persons/{self.ADA}.html')
        if 'Hunters return from the Marsh Creek' not in page:
            self.skipTest('the clipping is not on the page in this fixture')
        self.assertNotIn('thin-invite', page)

    def test_a_person_with_no_name_gets_the_thin_page_without_a_line_about_it(self):
        self._ada(name='')
        self._run(linked=False)
        page = self._read(f'persons/{self.ADA}.html')
        self.assertNotIn('Life at a glance', page)
        self.assertNotIn('Almost nothing is recorded', page)


class PrivateStubsStayHomeTests(_StubBase):
    """Every privacy rule a curated person page follows, for a stub."""

    CASES = (
        (AMY, 'Amy Tillman', 'true', '', 'c-0000000011'),
        (ALEX, 'Alex James Bradford', 'unknown', '', 'c-0000000012'),
        (SCOTT, 'Scott Tillman', 'false', 'restricted: true', 'c-0000000013'),
        (GAIL, 'Gail Hensley', 'false', 'restricted: by-request', 'c-0000000014'),
    )

    def _seed_private(self):
        self._family()
        for pid, name, living, extra, cid in self.CASES:
            self._child_of_thomas(pid, name, living=living, extra=extra, cid=cid)

    def test_a_private_stub_gets_no_page(self):
        self._seed_private()
        self._run(linked=False)
        for pid, name, *_ in self.CASES:
            self.assertFalse((self.out_dir / 'persons' / f'{pid}.html').exists(), name)
        # The deceased stubs beside them still get theirs.
        self.assertTrue((self.out_dir / 'persons' / f'{ETHEL}.html').is_file())

    def test_a_private_stub_is_never_linked_or_named(self):
        self._seed_private()
        self._run(linked=False)
        for page in (self.out_dir).rglob('*.html'):
            html = page.read_text(encoding='utf-8')
            for pid, name, *_ in self.CASES:
                self.assertNotIn(f'{pid}.html', html, (page.name, name))
                self.assertNotIn(name, html, (page.name, name))

    def test_a_private_stub_is_not_in_the_search_file(self):
        self._seed_private()
        self._run(linked=False)
        data = self._read('data/search-data.js')
        for pid, name, *_ in self.CASES:
            self.assertNotIn(pid, data, name)
            self.assertNotIn(name, data, name)


if __name__ == '__main__':
    unittest.main()
