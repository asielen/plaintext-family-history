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
import re
import shutil
import sys
import tempfile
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
        self.assertIn('<h1>The hunting story</h1>', page)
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
        panel = re.search(r'<aside class="story-panel".*?</aside>', page, re.S).group(0)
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
        b._image_href = lambda *a, **k: 'pic.jpg'
        html = site._SiteBuilder._render_embed(b, 's-x', 'Porch', Path('.'), number=3,
                                               link_href='../photos/p.html')
        self.assertIn('<a href="../photos/p.html"><img', html)
        self.assertIn('<span class="fig-num">Fig. 3.</span> Porch', html)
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
    newspaper stories print a record's title and where it is held. A link
    typed into either reads as words, and a linked living or restricted
    person never by name or code."""

    def test_links_in_a_newspaper_title_and_holder(self):
        self._seed_source('s-2222222222', f'Hunters home, with [[{LIVE}|Larry Larrimore]] '
                          f'and [[{SECRET}|Sam Samsonite]]', source_type='newspaper',
                          people=(THOMAS,))
        self.conn.execute('UPDATE sources SET repository = ?, date_edtf = ?, date_min = ? '
                          'WHERE id = ?', (f'Scrapbook of [[{LIVE}|Larry Larrimore]]',
                                           '1883', '1883', 's-2222222222'))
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

    def test_a_labelled_private_place_in_a_newspaper_title_and_holder(self):
        self.conn.execute('INSERT INTO places(id, name, within, restricted) VALUES (?,?,?,?)',
                          ('l-hhhhhhhhhh', '9 Hidden Lane', FAIRVIEW, 'true'))
        self._seed_source('s-2222222222', 'Fire at [[l-hhhhhhhhhh|9 Hidden Lane]]',
                          source_type='newspaper', people=(THOMAS,))
        self.conn.execute('UPDATE sources SET repository = ?, date_edtf = ?, date_min = ? '
                          'WHERE id = ?', ('Kept at [[l-hhhhhhhhhh|9 Hidden Lane]]',
                                           '1883', '1883', 's-2222222222'))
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
            for rel in ('places/l-7c1a9f4e22.html', 'events/e-5h4rq3mh5j.html', 'stories.html',
                        'persons/p-de957bcda1.html',
                        'index.html'):
                self.assertIn(f'stories/{slug}.html', (out / rel).read_text(encoding='utf-8'), rel)


if __name__ == '__main__':
    unittest.main()
