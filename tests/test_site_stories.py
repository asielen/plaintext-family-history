"""
test_site_stories.py: the owner's written stories on the family site
(SPEC §17e, TOOLING §12, "Stories").

What a relative sees: a page for each story the owner chose to share, with
its people, places, events and records as links, its photos as numbered
figures, a list of everything it mentions and the sources it cites; a
Stories page listing them with the short newspaper stories; and the story
listed on the page of each place and event it mentions.

What must never reach the shared copy: a story the owner did not mark
`share: true`, one marked restricted, one whose draft marker is damaged, an
unaccepted draft or a private paragraph, a linked living or restricted
person's name, or any of them in a "Stories" list or a mentions list.

Built from a synthetic .cache/index.sqlite, as tests/test_site.py does, plus
one build of a copy of example-archive for the event page.
"""

import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site as base   # noqa: E402  (its fixture helpers)

site = base.site

THOMAS = 'p-aaaaaaaaaa'      # dead
LIVE = 'p-cccccccccc'        # living
SECRET = 'p-dddddddddd'      # dead, by-request
FAIRVIEW = 'l-aaaaaaaaaa'
CENSUS = 's-1111111111'


class _Stories(base._Base):
    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larrimore')
        self._seed_person(SECRET, 'Sealed Sam', surname='Samsonite',
                          frontmatter_extra='restricted: by-request')
        self.conn.execute('INSERT INTO places(id, name) VALUES (?,?)', (FAIRVIEW, 'Fairview'))
        self._seed_source(CENSUS, '1880 census of Fairview', people=(THOMAS,))
        self._seed_claim('c-1111111111', CENSUS, 'residence', 'Lived in Fairview',
                         persons=(THOMAS,), date_edtf='1880')
        self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (FAIRVIEW, 'c-1111111111'))
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: {THOMAS}\nsite: {{}}\n', encoding='utf-8')

    def story(self, name: str, body: str, *, share='true', extra='') -> None:
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        share_line = f'share: {share}\n' if share is not None else ''
        (folder / f'{name}.md').write_bytes(
            (f'---\ntitle: The {name} story\nsummary: One line about {name}.\n'
             f'date: 1870/1885\n{share_line}{extra}---\n\n# The {name} story\n\n{body}\n')
            .encode('utf-8'))

    def page(self, rel: str) -> str:
        return self._read(rel)

    def exists(self, rel: str) -> bool:
        return (self.out_dir / rel).exists()


class StoryPageTests(_Stories):
    def test_a_shared_story_has_a_page_with_its_parts(self):
        self.story('hunting', f'[[{THOMAS}|Thomas]] lived in [[{FAIRVIEW}]] [[{CENSUS}]].\n\n'
                              '## The trip\n\nThey went north.')
        self._run()
        page = self.page('stories/hunting.html')
        self.assertRegex(page, r'<h1(?: class="has-symbol")?>(?:<img class="page-symbol[^>]*>)?The hunting story</h1>')
        self.assertEqual(page.count('The hunting story</h1>'), 1)   # the # Title line is not repeated
        self.assertIn('One line about hunting.', page)
        self.assertIn('1870 to 1885', page)
        self.assertIn('href="../persons/p-aaaaaaaaaa.html">Thomas</a>', page)
        self.assertIn('class="fn-ref"', page)
        self.assertIn('1880 census of Fairview', page)
        self.assertIn('<h3>The trip</h3>', page)     # his sub-heading, under the page's own
        self.assertIn('In this story', page)
        self.assertIn('Cite this page: "The hunting story."', page)

    def test_a_story_not_marked_shared_stays_home(self):
        self.story('quiet', 'Words.', share=None)
        self.story('no', 'Words.', share='false')
        self._run()
        self.assertFalse(self.exists('stories/quiet.html'))
        self.assertFalse(self.exists('stories/no.html'))
        self._run(linked=True)
        self.assertTrue(self.exists('stories/quiet.html'))

    def test_a_restricted_story_stays_off_whatever_share_says(self):
        self.story('sealed', 'Words.', extra='restricted: true\n')
        self._run()
        self.assertFalse(self.exists('stories/sealed.html'))
        self.assertNotIn('The sealed story', self.page('index.html'))

    def test_linked_living_and_restricted_people_are_anonymized(self):
        self.story('family', f'With [[{LIVE}|Larry Larrimore]] and [[{SECRET}|Sam]] and '
                             'Typed Name, and [[p-zzzzzzzzzz|Nobody Known]].',
                   extra=f'people:\n  - "[[{LIVE}]]"\n  - "[[{SECRET}]]"\n  - "[[{THOMAS}]]"\n')
        self._run()
        page = self.page('stories/family.html')
        for hidden in ('Larrimore', 'Larry', 'Sam', 'Samsonite', LIVE, SECRET, 'Nobody Known'):
            self.assertNotIn(hidden, page)
        self.assertIn('[Living Person]', page)
        self.assertIn('[Restricted Person]', page)
        self.assertIn('Typed Name', page)    # a name typed as plain text is published as written
        panel = re.search(r'<section id="in-this-story".*?</section>', page, re.S).group(0)
        self.assertIn('Thomas Hartley', panel)
        self.assertNotIn('Living', panel)    # no placeholder in the mentions list

    def test_drafts_and_private_paragraphs_are_cut(self):
        self.story('drafts', 'Kept words.\n\n<!-- private -->\nSECRET-PARA\n<!-- /private -->\n\n'
                             '## Later\n\nDRAFT-PARA\n\n<!-- AI-DRAFT 2026-12-01 claude-x - drafted -->\n')
        self._run()
        page = self.page('stories/drafts.html')
        self.assertIn('Kept words.', page)
        self.assertNotIn('SECRET-PARA', page)
        self.assertNotIn('DRAFT-PARA', page)
        self._run(linked=True)
        self.assertIn('SECRET-PARA', self.page('stories/drafts.html'))
        self.assertNotIn('DRAFT-PARA', self.page('stories/drafts.html'))

    def test_a_damaged_draft_marker_withholds_the_story_and_every_link_to_it(self):
        self.story('broken', f'Fine words about [[{FAIRVIEW}]].\n\n'
                             '<!-- AI-DRAFT 2026-12-01 claude\nunfinished marker\n')
        res = self._run()
        self.assertFalse(self.exists('stories/broken.html'))
        self.assertTrue(any('notes/narratives/broken.md' in m and 'damaged' in m
                            for m in res['messages']), res['messages'])
        self.assertNotIn('stories/broken.html', self.page(f'places/{FAIRVIEW}.html'))
        self.assertNotIn('broken', self.page('index.html'))

    def test_a_story_still_all_draft_has_no_page_and_no_link(self):
        # An AI drafted the whole story and he has not accepted it yet: the
        # shared site would show a title over nothing, linked from the home
        # page and every person it names. Headings stay when drafts are cut.
        self.story('wanted', '## Kansas State Vital Records Office\n\n'
                             f'[[{THOMAS}|Thomas Hartley]]: death certificate.\n\n'
                             '<!-- AI-DRAFT 2026-12-07 claude-x - records-to-get -->\n\n'
                             f'## FamilySearch Center\n\nA census page at [[{FAIRVIEW}]].\n\n'
                             '<!-- AI-DRAFT 2026-12-07 claude-x - records-to-get -->\n',
                   extra=f'people:\n  - "[[{THOMAS}|Thomas Hartley]]"\n')
        res = self._run()
        self.assertFalse(self.exists('stories/wanted.html'))
        self.assertTrue(any('notes/narratives/wanted.md' in m for m in res['messages']),
                        res['messages'])
        for rel in ('index.html', f'people/{THOMAS}.html', f'places/{FAIRVIEW}.html'):
            if self.exists(rel):
                self.assertNotIn('wanted', self.page(rel), rel)
        if self.exists('stories.html'):
            self.assertNotIn('wanted', self.page('stories.html'))
        self.assertEqual(res['pages'], len(list(self.out_dir.rglob('*.html'))))
        # Once he accepts it, the page is built.
        path = self.archive_root / 'notes' / 'narratives' / 'wanted.md'
        path.write_text(path.read_text(encoding='utf-8').replace('AI-DRAFT', 'AI-ACCEPTED'),
                        encoding='utf-8')
        self._run()
        self.assertIn('death certificate', self.page('stories/wanted.html'))

    def test_a_story_with_no_title_has_no_page_and_says_so(self):
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True)
        (folder / 'untitled.md').write_bytes(b'---\nshare: true\n---\nWords.\n')
        res = self._run()
        self.assertFalse(self.exists('stories/untitled.html'))
        self.assertTrue(any('notes/narratives/untitled.md' in m and 'title' in m
                            for m in res['messages']))

    def test_an_odd_file_name_gets_a_plain_page_name(self):
        self.story('Grandma Ölund', 'Words.')
        self._run()
        names = [p.name for p in (self.out_dir / 'stories').glob('*.html')]
        self.assertEqual(len(names), 1)
        self.assertRegex(names[0], r'^story-[0-9a-f]{10}\.html$')

    def test_a_figure_is_numbered_and_links_its_source_page(self):
        render = site._SiteBuilder._render_embed
        calls = []

        def fake(builder, target, caption, page_dir, **kw):
            calls.append(kw)
            if target == 'missing.jpg':
                return ''
            return render(builder, target, caption, page_dir, **kw) or (
                f'<figure class="embed">Fig. {kw.get("number")}|{kw.get("link_href")}</figure>')

        self.story('figs', f'![[{CENSUS}|The census page]]\n\n![[missing.jpg|Gone]]\n\n'
                           f'![[{CENSUS}|Again]]')
        with unittest.mock.patch.object(site._SiteBuilder, '_render_embed', fake):
            self._run()
        page = self.page('stories/figs.html')
        self.assertIn('Fig. 1|../sources/s-1111111111.html', page)
        self.assertIn('Fig. 2|../sources/s-1111111111.html', page)   # the missing one took no number
        self.assertEqual([c['number'] for c in calls], [1, 2, 2])

    def test_the_embed_itself_prints_the_number_and_the_link(self):
        self.story('one', 'Words.')
        self._run()
        b = site._SiteBuilder.__new__(site._SiteBuilder)
        b.linked = True
        b._page_label = ''
        b.messages = []
        b._web_picture = lambda *a, **k: {'src': 'pic.jpg', 'width': 40, 'height': 30}
        html = site._SiteBuilder._render_embed(b, 's-x', 'Porch', Path('.'), number=3,
                                               link_href='../photos/p.html')
        self.assertIn('<a href="../photos/p.html"><img', html)
        self.assertIn('<span class="fig-num">Fig. 3.</span> Porch', html)
        # The picture keeps its place while it loads.
        self.assertIn('width="40" height="30"', html)
        plain = site._SiteBuilder._render_embed(b, 's-x', 'Porch', Path('.'))
        self.assertNotIn('Fig.', plain)
        self.assertNotIn('<a ', plain)


class StoryListsTests(_Stories):
    def test_a_place_page_lists_the_stories_that_mention_it(self):
        self.story('fairview', f'They settled in [[{FAIRVIEW}|the town]].')
        self.story('elsewhere', 'Nothing about the town.')
        self._run()
        place = self.page(f'places/{FAIRVIEW}.html')
        self.assertIn('../stories/fairview.html', place)
        self.assertNotIn('../stories/elsewhere.html', place)

    def test_a_person_page_lists_the_stories_that_mention_them(self):
        # #611 "Done when": the people a story mentions link back to it.
        self.story('mentions', f'[[{THOMAS}|Thomas]] and [[{LIVE}|Larry]] went north.')
        self.story('listed', 'Words.', extra=f'people:\n  - "[[{THOMAS}]]"\n')
        self.story('other', 'Nothing about him.')
        self.story('kept', f'[[{THOMAS}]] at home.', share=None)
        self.story('broken', f'[[{THOMAS}]] words.\n\n<!-- AI-DRAFT 2026-12-01 claude\n')
        self._run()
        page = self.page(f'persons/{THOMAS}.html')
        self.assertIn('../stories/mentions.html', page)
        self.assertIn('../stories/listed.html', page)
        self.assertIn('The mentions story', page)
        for absent in ('other', 'kept', 'broken'):
            self.assertNotIn(f'stories/{absent}.html', page)
        # The living person mentioned has no page, and nothing names him.
        self.assertFalse(self.exists(f'persons/{LIVE}.html'))
        self.assertNotIn('Larry', page)

    def test_the_owners_preview_lists_every_story_on_the_person_page(self):
        self.story('kept', f'[[{THOMAS}]] at home.', share=None)
        self._run(linked=True)
        self.assertIn('../stories/kept.html', self.page(f'persons/{THOMAS}.html'))

    def test_a_story_kept_home_is_listed_nowhere(self):
        self.story('home-only', f'In [[{FAIRVIEW}]].', share=None)
        self._run()
        self.assertNotIn('home-only', self.page(f'places/{FAIRVIEW}.html'))
        self.assertNotIn('stories/', self.page('index.html'))

    def test_the_stories_index_and_the_home_page(self):
        self.story('first', 'Words.')
        self._seed_source('s-2222222222', 'Hunters return', source_type='newspaper',
                          people=(THOMAS,))
        self._seed_source('s-3333333333', 'Larry wins a prize', source_type='newspaper',
                          people=(LIVE,))
        self._run()
        index = self.page('stories.html')
        self.assertIn('The first story', index)
        self.assertIn('Short newspaper stories', index)
        self.assertIn('Hunters return', index)
        self.assertNotIn('Larry', index)
        home = self.page('index.html')
        self.assertIn('href="stories/first.html"', home)
        self.assertIn('All stories', home)
        self.assertIn('href="./stories.html"', home)     # the menu link

    def test_no_story_and_no_newspaper_means_no_stories_page(self):
        res = self._run()
        self.assertFalse(self.exists('stories.html'))
        self.assertNotIn('stories.html', self.page('index.html'))
        self.assertEqual(res['pages'], len(list(self.out_dir.rglob('*.html'))))

    def test_page_count_matches_with_stories(self):
        self.story('first', 'Words.')
        self.story('second', 'More words.', share=None)
        res = self._run()
        self.assertEqual(res['pages'], len(list(self.out_dir.rglob('*.html'))))
        dry = self._run(dry_run=True)
        self.assertEqual(dry['pages'], res['pages'])

    def test_turning_sharing_off_removes_the_old_page(self):
        self.story('later', 'Words.')
        self._run()
        self.assertTrue(self.exists('stories/later.html'))
        self.story('later', 'Words.', share='false')
        self._run()
        self.assertFalse(self.exists('stories/later.html'))


class StoryTitleSummaryPrivacyTests(_Stories):
    """A story's `title:` and `summary:` are printed on its page, its card on
    the home page and the Stories page, and in the Stories list of each
    person, place and event it mentions. A linked living or restricted
    person there reads as in the body, never by name or code."""

    def _write(self, title: str, summary: str) -> None:
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'trip.md').write_bytes(
            (f'---\ntitle: "{title}"\nsummary: "{summary}"\nshare: true\n---\n\n'
             f'[[{THOMAS}]] went north from [[{FAIRVIEW}]].\n').encode('utf-8'))

    def _surfaces(self) -> dict[str, str]:
        return {rel: self.page(rel) for rel in (
            'stories/trip.html', 'index.html', 'stories.html',
            f'persons/{THOMAS}.html', f'places/{FAIRVIEW}.html')}

    def test_linked_living_and_restricted_people_in_title_and_summary(self):
        for field in ('title', 'summary'):
            for pid, name, label in ((LIVE, 'Larry Larrimore', '[Living Person]'),
                                     (SECRET, 'Sam Samsonite', '[Restricted Person]')):
                with self.subTest(field=field, who=name):
                    linked = f'A trip with [[{pid}|{name}]]'
                    self._write(linked if field == 'title' else 'The north trip',
                                linked if field == 'summary' else 'One line.')
                    self._run()
                    for rel, page in self._surfaces().items():
                        self.assertNotIn(pid, page, rel)
                        for part in name.split():
                            self.assertNotIn(part, page, rel)
                        self.assertNotIn('[[', page, rel)
                    self.assertIn(f'A trip with {label}', self.page('stories/trip.html'))
                    self.assertIn(f'A trip with {label}', self.page('stories.html'))

    def test_a_labelled_private_place_in_title_and_summary(self):
        # A private address reads as its public town, never by the label
        # typed for it; one with no public place above it reads as nothing
        # (SPEC §15), as the page's own links do.
        self.conn.execute('INSERT INTO places(id, name, within, restricted) VALUES (?,?,?,?)',
                          ('l-hhhhhhhhhh', '9 Hidden Lane', FAIRVIEW, 'true'))
        self.conn.execute('INSERT INTO places(id, name, within, restricted) VALUES (?,?,?,?)',
                          ('l-jjjjjjjjjj', 'Secret Farm', None, 'true'))
        for field in ('title', 'summary'):
            with self.subTest(field=field):
                line = ('A walk to [[l-hhhhhhhhhh|9 Hidden Lane]] and '
                        '[[l-jjjjjjjjjj|the Secret Farm]] today')
                self._write(line if field == 'title' else 'The walk',
                            line if field == 'summary' else 'One line.')
                self._run()
                for rel, page in self._surfaces().items():
                    for hidden in ('Hidden Lane', 'Secret Farm', 'l-hhhhhhhhhh',
                                   'l-jjjjjjjjjj', '[['):
                        self.assertNotIn(hidden, page, rel)
                self.assertIn('A walk to Fairview and today', self.page('stories/trip.html'))

    def test_a_shown_person_in_the_title_reads_as_their_name(self):
        self._write(f'A trip with [[{THOMAS}|Tom]]', f'Led by [[{THOMAS}]].')
        self._run()
        page = self.page('stories/trip.html')
        self.assertIn('A trip with Tom', page)
        self.assertIn('Led by Thomas Hartley', page)
        self.assertNotIn('[[', page)


class NewspaperCardPrivacyTests(_Stories):
    """The home page's featured article and the Stories page's short
    newspaper stories print a record's title and the paper it was printed
    in. A link typed into either reads as words, and a linked living or
    restricted person never by name or code."""

    def test_links_in_a_newspaper_title_and_paper(self):
        sid = 's-2222222222'
        title = (f'Hunters home, with [[{LIVE}|Larry Larrimore]] and '
                 f'[[{SECRET}|Sam Samsonite]]')
        self._seed_source(sid, title, source_type='newspaper', people=(THOMAS,),
                          frontmatter=(f'---\nid: {sid}\ntitle: "{title}"\nsource_type: newspaper\n'
                                       f'newspaper: "Scrapbook of [[{LIVE}|Larry Larrimore]]"\n'
                                       '---\n\n## Claims\n'))
        self.conn.execute('UPDATE sources SET date_edtf = ?, date_min = ? WHERE id = ?',
                          ('1883', '1883', sid))
        rel = 'documents/newspaper/s-2222222222.txt'
        (self.archive_root / 'documents' / 'newspaper').mkdir(parents=True)
        (self.archive_root / rel).write_bytes((' '.join(['word'] * 200)).encode('utf-8'))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-2222222222', rel, 'transcript'))
        self._run()
        for page_rel in ('index.html', 'stories.html'):
            page = self.page(page_rel)
            self.assertIn('Hunters home', page, page_rel)
            for hidden in (LIVE, SECRET, 'Larry', 'Larrimore', 'Samsonite', '[['):
                self.assertNotIn(hidden, page, page_rel)
        self.assertIn('[Living Person] and [Restricted Person]', self.page('stories.html'))

    def test_a_labelled_private_place_in_a_newspaper_title_and_paper(self):
        sid = 's-2222222222'
        self.conn.execute('INSERT INTO places(id, name, within, restricted) VALUES (?,?,?,?)',
                          ('l-hhhhhhhhhh', '9 Hidden Lane', FAIRVIEW, 'true'))
        self._seed_source(sid, 'Fire at [[l-hhhhhhhhhh|9 Hidden Lane]]',
                          source_type='newspaper', people=(THOMAS,),
                          frontmatter=(f'---\nid: {sid}\ntitle: "Fire at [[l-hhhhhhhhhh|9 Hidden Lane]]"\n'
                                       'source_type: newspaper\n'
                                       'newspaper: "Kept at [[l-hhhhhhhhhh|9 Hidden Lane]]"\n'
                                       '---\n\n## Claims\n'))
        self.conn.execute('UPDATE sources SET date_edtf = ?, date_min = ? WHERE id = ?',
                          ('1883', '1883', sid))
        rel = 'documents/newspaper/s-2222222222.txt'
        (self.archive_root / 'documents' / 'newspaper').mkdir(parents=True)
        (self.archive_root / rel).write_bytes((' '.join(['word'] * 200)).encode('utf-8'))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-2222222222', rel, 'transcript'))
        self._run()
        for page_rel in ('index.html', 'stories.html'):
            page = self.page(page_rel)
            self.assertIn('Fire at Fairview', page, page_rel)
            self.assertNotIn('Hidden Lane', page, page_rel)
        self.assertIn('Kept at Fairview', self.page('index.html'))


class NewspaperNameTests(_Stories):
    """A newspaper record's `newspaper:` (SPEC §14) names the paper it was
    printed in. The home page's card, the Stories page and the record's own
    page show it; `repository:` is where the clipping is kept, which the
    card no longer shows."""

    def _article(self, sid: str, paper_line: str) -> None:
        self._seed_source(sid, 'Hunters return', source_type='newspaper', people=(THOMAS,),
                          frontmatter=(f'---\nid: {sid}\ntitle: Hunters return\n'
                                       'source_type: newspaper\n'
                                       'repository: family collection (clipping)\n'
                                       f'{paper_line}---\n\n## Claims\n'))
        self.conn.execute('UPDATE sources SET repository = ?, date_edtf = ?, date_min = ? '
                          'WHERE id = ?', ('family collection (clipping)', '1883', '1883', sid))
        rel = f'documents/newspaper/{sid}.txt'
        (self.archive_root / 'documents' / 'newspaper').mkdir(parents=True, exist_ok=True)
        (self.archive_root / rel).write_bytes((' '.join(['word'] * 200)).encode('utf-8'))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (sid, rel, 'transcript'))
        # The clipping's picture: the home page features only an article
        # it can show.
        from PIL import Image
        scan = f'documents/newspaper/{sid}.jpg'
        Image.new('RGB', (300, 400), (230, 220, 200)).save(self.archive_root / scan)
        old = time.time() - 3600
        os.utime(self.archive_root / scan, (old, old))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          (sid, scan, 'clipping'))

    def test_the_paper_shows_on_the_card_the_stories_page_and_the_source_page(self):
        self._article('s-2222222222', 'newspaper: Fairview Champion\n')
        self._run()
        home = self.page('index.html')
        card = re.search(r'<section id="featured-article" class="section section-featured-article featured-article".*?</section>', home, re.S).group(0)
        self.assertIn('Fairview Champion', card)
        self.assertNotIn('family collection', card)
        stories = self.page('stories.html')
        self.assertIn('<small class="rrow-line">Fairview Champion · Thomas Hartley</small>', stories)
        source = self.page('sources/s-2222222222.html')
        self.assertIn('Newspaper</dt><dd>Fairview Champion</dd>', source)
        self.assertIn('family collection (clipping)', source)   # still "Held at"

    def test_an_older_record_with_no_paper_line_shows_its_repository(self):
        # Captures made before `newspaper:` existed carry the paper in
        # `repository:`; the card and the Stories list keep showing it. The
        # record's own page has no "Newspaper" line, only "Held at".
        self._article('s-2222222222', '')
        self._run()
        card = re.search(r'<section id="featured-article" class="section section-featured-article featured-article".*?</section>',
                         self.page('index.html'), re.S).group(0)
        self.assertIn('family collection (clipping)', card)
        self.assertIn('<small class="rrow-line">family collection (clipping) · Thomas Hartley</small>',
                      self.page('stories.html'))
        source = self.page('sources/s-2222222222.html')
        self.assertNotIn('Newspaper</dt>', source)
        self.assertIn('family collection (clipping)', source)

    def test_each_record_is_read_once_for_its_paper(self):
        # The source page already reads every record; the paper's name comes
        # from that reading, so no record is opened a second time for it
        # (a 7,000-source archive would pay for it on every build).
        self._article('s-2222222222', 'newspaper: Fairview Champion\n')
        callers = []
        real = site.read_record

        def counting(path, *a, **kw):
            callers.append(traceback.extract_stack()[-2].name)
            return real(path, *a, **kw)
        with unittest.mock.patch.object(site, 'read_record', counting):
            self._run()
        self.assertNotIn('_paper_name', callers)
        self.assertIn('Fairview Champion', self.page('index.html'))


class StoryBylineTests(_Stories):
    """A story's `author:` (SPEC §17e) is its byline, shown only when given.
    A typed name prints as written; a linked person goes through the same
    reader as the title, so a living author reads `[Living Person]`
    (SPEC §2 principle 6)."""

    def test_a_typed_author_prints_as_written(self):
        self.story('trip', 'Words.', extra='author: Alex Bradford\n')
        self._run()
        self.assertRegex(self.page('stories/trip.html'),
                         r'<p class="story-byline">By Alex Bradford &middot; (?:covers [^&]+ &middot; )?\d+ min read</p>')

    def test_no_author_means_no_byline(self):
        self.story('trip', 'Words.')
        self._run()
        # The row still says how long it takes; it names no author.
        self.assertRegex(self.page('stories/trip.html'), r'<p class="story-byline">(?:covers [^&]+ &middot; )?\d+ min read</p>')

    def test_a_linked_dead_author_reads_as_their_name(self):
        self.story('trip', 'Words.', extra=f'author: "[[{THOMAS}]]"\n')
        self._run()
        self.assertIn('By Thomas Hartley &middot; ', self.page('stories/trip.html'))

    def test_an_unquoted_linked_author_still_shows(self):
        self.story('trip', 'Words.', extra=f'author: [[{THOMAS}|Tom Hartley]]\n')
        self._run()
        self.assertIn('By Tom Hartley &middot; ', self.page('stories/trip.html'))
        self.story('trip', 'Words.', extra=f'author: [[{LIVE}|Larry Larrimore]]\n')
        self._run()
        page = self.page('stories/trip.html')
        self.assertIn('By [Living Person] &middot; ', page)
        self.assertNotIn('Larrimore', page)

    def test_a_linked_living_or_restricted_author_is_never_named(self):
        for pid, name, label in ((LIVE, 'Larry Larrimore', '[Living Person]'),
                                 (SECRET, 'Sam Samsonite', '[Restricted Person]')):
            with self.subTest(who=name):
                self.story('trip', 'Words.', extra=f'author: "[[{pid}|{name}]]"\n')
                self._run()
                page = self.page('stories/trip.html')
                self.assertIn(f'By {label} &middot; ', page)
                for hidden in (pid, '[[', *name.split()):
                    self.assertNotIn(hidden, page)
                # The owner's own preview keeps the name.
                self._run(linked=True)
                self.assertIn(f'By {name} &middot; ', self.page('stories/trip.html'))


class StoryOrderTests(_Stories):
    """The home page's story card and the Stories page list the
    newest written first, by `created:`; stories with none follow, by the
    years they cover, as before."""

    def test_newest_written_first_then_the_rest_by_period(self):
        folder = self.archive_root / 'notes' / 'narratives'
        folder.mkdir(parents=True, exist_ok=True)
        for name, date, created in (('older', '1900', '2026-01-05'),
                                    ('newer', '1800', '2026-06-01'),
                                    ('late', '1950', None),
                                    ('early', '1850', None)):
            line = f'created: {created}\n' if created else ''
            (folder / f'{name}.md').write_bytes(
                (f'---\ntitle: The {name} story\ndate: {date}\nshare: true\n{line}---\n\n'
                 'Words.\n').encode('utf-8'))
        self._run()

        def order(page: str) -> list[str]:
            return re.findall(r'href="(?:\./)?stories/(\w+)\.html"', page)
        self.assertEqual(order(self.page('stories.html')), ['newer', 'older', 'late', 'early'])
        # The home page shows the newest one as its wide story card (T7).
        home = [s for s in order(self.page('index.html')) if s != 'index']
        self.assertEqual(home, ['newer'])


class ExampleArchiveStoryTests(unittest.TestCase):
    """The example archive's story: a page with its figure and mentions,
    listed on the page of the place and the wedding it mentions."""

    def test_example_story(self):
        import index as index_mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'example'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, {})
                out = Path(tmp) / 'site'
                res = site.run_site(root, out, linked=False)
            self.assertEqual(res['status'], 'ok', res['messages'])
            slug = 'how-the-hartleys-came-to-fairview'
            page = (out / 'stories' / f'{slug}.html').read_text(encoding='utf-8')
            self.assertIn('How the Hartleys came to Fairview', page)
            self.assertIn('Fig. 1.', page)
            self.assertIn('Hartley-Cole wedding', page)
            self.assertIn('By Alex Bradford', page)       # a typed byline prints as written
            self.assertIn('Fairview Champion', (out / 'stories.html').read_text(encoding='utf-8'))
            for rel in ('places/l-7c1a9f4e22.html', 'events/e-5h4rq3mh5j.html', 'stories.html',
                        'persons/p-de957bcda1.html',
                        'index.html'):
                self.assertIn(f'stories/{slug}.html', (out / rel).read_text(encoding='utf-8'), rel)


if __name__ == '__main__':
    unittest.main()
