"""
test_site_creative_work.py: a poem, song or drawing a relative made, on the
family site (SPEC 14 "Creative works", TOOLING 12 "Source").

What a relative sees: the poem's page says what it is and who made it ("A
poem by Thomas Edward Hartley") where any other record says who told it, and
never "told by people who were there"; its words sit under "The poem", as
the work itself, not under "What it reads"; and Thomas's own page lists it
as his own work. A drawing of a living person stays home the way a photo of
them does; a poem that names one keeps its page the way a census does.

Built from a synthetic .cache/index.sqlite the way tests/test_site_search.py
does. Invented names only.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)

THOMAS, LIVE = base.THOMAS, base.LIVE
POEM = 's-ppppppppp1'
MAKER = 'c-ppppppppp1'


class _Work(base._Base):
    def page(self, sid=POEM, out=None) -> str:
        return ((out or self.out) / 'sources' / f'{sid}.html').read_text(encoding='utf-8')

    def person_page(self, pid=THOMAS) -> str:
        return (self.out / 'persons' / f'{pid}.html').read_text(encoding='utf-8')

    def file(self, sid, rel, role, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (sid, rel, role))

    def work(self, sid=POEM, *, subtype='poem', title='The Fall of Troy', words=True,
             picture=False):
        """A creative work Thomas made, its maker an accepted authorship
        claim, with the words typed out and/or a scan."""
        extra = 'source_class: original'
        if subtype:
            extra += f'\nsubtype: {subtype}'
        self.source(sid, title, source_type='creative-work', date='1860-12-20', extra=extra)
        self.conn.execute("UPDATE sources SET source_class = 'original' WHERE id = ?", (sid,))
        cid = 'c-' + sid[2:]
        self.claim(cid, sid, 'event', '1860-12-20', [THOMAS])
        self.conn.execute("UPDATE claims SET subtype = 'authorship', information = 'primary', "
                          "value = ? WHERE id = ?", (f'wrote "{title}"', cid))
        if words:
            self.file(sid, f'documents/creative-work/work_{sid}.txt', '',
                      'Sing of the walls that would not fall,\nand the horse they let inside.\n')
        if picture:
            self.file(sid, f'documents/creative-work/work_{sid}.jpg', '', 'not really a jpeg')

    def seed(self, **kw):
        self.seed_couple()
        self.work(**kw)


class CreativeWorkPageTests(_Work):
    def test_a_poem_says_who_made_it_and_is_never_told_by_witnesses(self):
        self.seed()
        self.build()
        page = self.page()
        self.assertNotIn('told by', page)
        self.assertNotIn('Original record', page)
        self.assertRegex(page, r'A poem by <a [^>]*href="\.\./persons/' + THOMAS
                         + r'\.html"[^>]*>Thomas Edward Hartley</a>')

    def test_its_words_show_as_the_work_under_its_own_heading(self):
        self.seed()
        self.build()
        page = self.page()
        self.assertRegex(page, r'<h2 class="section-heading"[^>]*>The poem</h2>')
        self.assertNotIn('What it reads', page)
        self.assertIn('Sing of the walls that would not fall', page)

    def test_with_no_form_written_it_is_a_creative_work(self):
        self.seed(subtype=None)
        self.build()
        page = self.page()
        self.assertIn('A creative work by ', page)
        self.assertRegex(page, r'<h2 class="section-heading"[^>]*>The work</h2>')

    def test_a_maker_not_yet_accepted_is_not_named_as_the_maker(self):
        self.seed()
        self.conn.execute("UPDATE claims SET status = 'suggested' WHERE id = ?", ('c-' + POEM[2:],))
        self.build()
        page = self.page()
        self.assertNotIn('A poem by', page)
        self.assertNotIn('told by', page)

    def test_any_other_record_keeps_its_told_by_line(self):
        self.seed_couple()
        self.source('s-qqqqqqqqq1', 'A letter', source_type='letter', date='1880',
                    extra='source_class: original')
        self.conn.execute("UPDATE sources SET source_class = 'original' WHERE id = 's-qqqqqqqqq1'")
        self.claim('c-qqqqqqqqq1', 's-qqqqqqqqq1', 'residence', '1880', [THOMAS])
        self.conn.execute("UPDATE claims SET information = 'primary' WHERE id = 'c-qqqqqqqqq1'")
        self.build()
        self.assertIn('Original record · told by people who were there',
                      self.page('s-qqqqqqqqq1'))


class OwnWorkOnThePersonPageTests(_Work):
    def test_the_makers_page_lists_the_work_as_their_own(self):
        self.seed()
        self.build()
        page = self.person_page()
        self.assertIn("Thomas's own work", page)
        section = page.split("Thomas's own work", 1)[1].split('</section>', 1)[0]
        self.assertIn(f'../sources/{POEM}.html', section)
        self.assertIn('The Fall of Troy', section)
        self.assertIn('Poem', section)

    def test_someone_the_work_only_names_does_not_list_it_as_theirs(self):
        self.seed()
        self.claim('c-rrrrrrrrr1', POEM, 'event', '1860-12-20', [base.MARGARET])
        self.conn.execute("UPDATE claims SET subtype = 'dedication' WHERE id = 'c-rrrrrrrrr1'")
        self.build()
        self.assertNotIn('own work', self.person_page(base.MARGARET))

    def test_life_at_a_glance_says_what_they_made(self):
        self.seed()
        self.build()
        glance = self.person_page().split('id="timeline"', 1)[1].split('</section>', 1)[0]
        self.assertIn('Wrote "The Fall of Troy"', glance)
        self.assertNotRegex(glance, r'class="tl-what">Authorship')

    def test_the_person_a_poem_is_for_is_not_its_maker(self):
        # One authorship claim: Thomas made it (subject), Margaret is the one
        # it was written for (mentioned).
        self.seed()
        cid = 'c-' + POEM[2:]
        self.conn.execute('UPDATE claim_persons SET role = ? WHERE claim_id = ?', ('subject', cid))
        self.conn.execute('INSERT INTO claim_persons(claim_id, person_id, position, role) '
                          "VALUES (?, ?, 1, 'mentioned')", (cid, base.MARGARET))
        self.build()
        page = self.page()
        self.assertRegex(page, r'A poem by <a [^>]*>Thomas Edward Hartley</a></dd>')
        self.assertNotIn('own work', self.person_page(base.MARGARET))
        self.assertIn("Thomas's own work", self.person_page())

    def test_a_finding_that_someone_did_not_make_it_credits_no_one(self):
        self.seed()
        cid = 'c-' + POEM[2:]
        self.conn.execute('UPDATE claims SET negated = 1, value = ? WHERE id = ?',
                          ('Thomas did not write "The Fall of Troy"', cid))
        self.build()
        self.assertNotIn('A poem by', self.page())
        page = self.person_page()
        self.assertNotIn('own work', page)
        self.assertNotIn('Wrote "The Fall of Troy"', page)

    def test_with_no_work_there_is_no_section(self):
        self.seed_couple()
        self.build()
        self.assertNotIn('own work', self.person_page())


class LivingPersonTests(_Work):
    """A work naming a living person: words follow the rule for a record
    that prints a name; a picture follows the photo rule (SPEC 21)."""

    def seed_living(self, **kw):
        self.seed(**kw)
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        # Thomas made it; it is of (or for) his living grandson.
        self.claim('c-sssssssss1', POEM, 'event', '1860-12-20', [LIVE])
        self.conn.execute("UPDATE claims SET subtype = 'portrait' WHERE id = 'c-sssssssss1'")

    def test_a_poem_naming_a_living_person_keeps_its_page(self):
        self.seed_living()
        self.build()
        page = self.page()
        self.assertIn('The Fall of Troy', page)
        self.assertNotIn('Livesey', page)

    def test_a_drawing_of_a_living_person_stays_home(self):
        self.seed_living(subtype='drawing', words=False, picture=True)
        self.build()
        self.assertFalse((self.out / 'sources' / f'{POEM}.html').exists())

    def test_a_painting_with_a_typed_description_still_stays_home(self):
        self.seed_living(subtype='painting', words=True, picture=True)
        self.build()
        self.assertFalse((self.out / 'sources' / f'{POEM}.html').exists())

    def test_a_picture_form_in_several_words_stays_home_even_with_words_typed(self):
        for form in ('oil painting', 'cross-stitch sampler', 'drawings', 'Pencil-Drawing'):
            with self.subTest(form=form):
                self.tearDown()
                self.setUp()
                self.seed_living(subtype=form, words=True, picture=True)
                self.build()
                self.assertFalse((self.out / 'sources' / f'{POEM}.html').exists())

    def test_any_form_not_plainly_written_stays_home_when_it_has_a_picture(self):
        for form in ('pencil sketches', 'embroideries', 'water colour', 'water-colour',
                     'oil on canvas', 'charcoal', 'keepsake'):
            with self.subTest(form=form):
                self.tearDown()
                self.setUp()
                self.seed_living(subtype=form, words=True, picture=True)
                self.build()
                self.assertFalse((self.out / 'sources' / f'{POEM}.html').exists())

    def test_a_written_form_keeps_its_page_even_with_a_scan(self):
        for form in ('love poems', 'song lyrics', 'hymns', 'speeches'):
            with self.subTest(form=form):
                self.tearDown()
                self.setUp()
                self.seed_living(subtype=form, words=True, picture=True)
                self.build()
                self.assertTrue((self.out / 'sources' / f'{POEM}.html').exists())


    def test_an_unnamed_form_with_only_a_picture_stays_home(self):
        self.seed_living(subtype=None, words=False, picture=True)
        self.build()
        self.assertFalse((self.out / 'sources' / f'{POEM}.html').exists())

    def test_an_unnamed_form_with_words_keeps_its_page(self):
        self.seed_living(subtype=None, words=True, picture=False)
        self.build()
        self.assertTrue((self.out / 'sources' / f'{POEM}.html').exists())

    def test_the_owners_preview_shows_the_drawing(self):
        self.seed_living(subtype='drawing', words=False, picture=True)
        self.build(linked=True)
        self.assertTrue((self.out / 'sources' / f'{POEM}.html').exists())


class PluralFormWordingTests(unittest.TestCase):
    def test_a_plural_form_has_no_article(self):
        site = base.site
        for form, want in (('speeches', 'Speeches by T'), ('lyrics', 'Lyrics by T'),
                           ('sketches', 'Sketches by T'), ('embroideries', 'Embroideries by T'),
                           ('poem', 'A poem by T'), ('essay', 'An essay by T'),
                           ('cross-stitch sampler', 'A cross-stitch sampler by T')):
            with self.subTest(form=form):
                self.assertEqual(site._creative_work_words(form, 'T'), want)


if __name__ == '__main__':
    unittest.main()
