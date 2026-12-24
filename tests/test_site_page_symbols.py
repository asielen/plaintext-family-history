"""test_site_page_symbols.py: small drawn symbols on the family site.

What a relative sees: the People page opens with a small framed charm before
its title, a census page with a census tag beside its two heading lines, and
Thomas Edward Hartley's timeline with a star beside his birth and two rings
beside his wedding; his Key facts show the same star beside "Born". The home
page has no drawing over its title. The symbols are decoration: the page still
says what it is in words, a screen reader skips them, and paper gets none.
Only the drawings a build's pages show are copied into the site
(docs/DESIGN.md, "Symbols"; TOOLING §12).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_site import ROOT, _Base, site  # noqa: E402
from test_site_person_extras import REG, THOMAS, _Person, _roles_panel  # noqa: E402
from _lib import SOURCE_TYPES  # noqa: E402

SYMBOLS = ROOT / 'design' / 'symbols'
TEMPLATES = ROOT / 'tools' / 'templates'
STYLES = ROOT / 'design' / 'styles.css'

PAGE_KINDS = ('home', 'person', 'family', 'source', 'place', 'event', 'story', 'photo',
              'gallery', 'map', 'graves', 'trees', 'questions', 'discoveries', 'on-this-day',
              'what-s-new', 'search', 'numbers', 'surnames')
RECORD_KINDS = ('census', 'birth-marriage-death', 'letter', 'newspaper', 'photograph',
                'interview', 'gravestone', 'book', 'will-or-deed', 'church-record',
                'passenger-list', 'military', 'proof-argument', 'keepsake', 'other',
                'land', 'directory', 'dna', 'website', 'ephemera', 'creative-work',
                'naturalization', 'passport', 'draft-card', 'school', 'obituary', 'postcard',
                'family-bible', 'recording', 'film', 'map')
MARKS = ('born', 'baptised', 'married', 'moved', 'sailed', 'worked', 'counted', 'served',
         'died', 'buried', 'studied', 'joined')
RULES = ('beads', 'contour', 'lights', 'moons', 'stitch')

# An <img> that a screen reader skips (empty alt text and aria-hidden), with
# the width and height that save its room before the file loads.
DECORATION = (r'<img class="{cls}" src="([^"]+)" width="(\d+)" height="(\d+)" '
              r'alt="" aria-hidden="true"(?: loading="lazy")?>')
# A page's charm, or a source's record tag.
PAGE_SYMBOL = r'page-symbol(?: record-tag)?'


def _symbol_src(html: str, cls: str) -> list[str]:
    return [m[0] for m in re.findall(DECORATION.format(cls=cls), html)]


def _symbol_size(html: str, cls: str) -> list[tuple[int, int]]:
    return [(int(w), int(h)) for _src, w, h in re.findall(DECORATION.format(cls=cls), html)]


def _css() -> str:
    """The stylesheet without its comments."""
    return re.sub(r'/\*.*?\*/', '', STYLES.read_text(encoding='utf-8'), flags=re.S)


def _media_blocks(css: str, query: str) -> list[str]:
    """The text inside every `@media {query} { ... }` block, braces matched."""
    blocks = []
    for m in re.finditer(re.escape(f'@media {query}'), css):
        open_at = css.index('{', m.end())
        depth = 0
        for i in range(open_at, len(css)):
            depth += {'{': 1, '}': -1}.get(css[i], 0)
            if depth == 0:
                blocks.append(css[open_at + 1:i])
                break
    return blocks


def _outside_media(css: str) -> str:
    """The stylesheet's rules that apply at every width (no @media)."""
    out, depth, i = [], 0, 0
    for m in re.finditer(r'@media[^{]*\{', css):
        if m.start() < i:
            continue
        out.append(css[i:m.start()])
        depth, j = 1, m.end()
        while depth:
            depth += {'{': 1, '}': -1}.get(css[j], 0)
            j += 1
        i = j
    out.append(css[i:])
    return ''.join(out)


class ShippedFilesTests(unittest.TestCase):

    def test_all_sixty_seven_drawings_ship_with_the_tools(self):
        want = ({f'page-{k}.svg' for k in PAGE_KINDS} | {f'record-{k}.svg' for k in RECORD_KINDS}
                | {f'mark-{k}.svg' for k in MARKS} | {f'rule-{k}.svg' for k in RULES}
                )
        self.assertEqual(len(want), 67)
        self.assertEqual({f.name for f in SYMBOLS.iterdir()}, want)
        # Every one ships into an archive with the tools.
        import json
        manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
        listed = {p.rsplit('/', 1)[-1] for p in json.dumps(manifest).split('"')
                  if p.startswith('design/symbols/')}
        self.assertEqual(listed, want)

    def test_no_drawing_has_a_line_ending(self):
        # An archive kept in git on Windows would otherwise get CRLF on
        # checkout, the file's checksum would stop matching the manifest, and
        # every `fha update-tools` would back up all of them as "edited". With
        # no line ending at all, no checkout can rewrite one.
        for folder in (SYMBOLS, ROOT / 'design' / 'placeholders'):
            for f in folder.iterdir():
                with self.subTest(f.name):
                    data = f.read_bytes()
                    self.assertNotIn(b'\n', data)
                    self.assertNotIn(b'\r', data)

    def test_the_drawings_carry_no_words_and_no_script(self):
        # The page says what it is in words; the drawing adds none.
        for f in SYMBOLS.iterdir():
            text = f.read_text(encoding='utf-8')
            with self.subTest(f.name):
                self.assertTrue(text.startswith('<svg'))
                self.assertNotIn('<script', text)
                self.assertNotIn('<text', text)
                self.assertNotIn('<a ', text)

    def test_every_symbol_the_tools_name_ships(self):
        named = (set(site._PAGE_SYMBOLS.values()) | set(site._RECORD_TAGS.values())
                 | set(site._CLAIM_TYPE_MARKS.values()) | set(site._EVENT_KIND_MARKS.values())
                 | set(site._SUBTYPE_TAGS.values()))
        for stem in named:
            self.assertTrue((SYMBOLS / f'{stem}.svg').is_file(), stem)

    def test_every_page_symbol_has_a_kind_of_page(self):
        # The home page opens with its banner photo and title, nothing hung
        # over them; a photo's page has the photo beside its title. Both
        # charms ship for later use.
        self.assertEqual({v for v in site._PAGE_SYMBOLS.values()},
                         {f'page-{k}' for k in PAGE_KINDS if k not in ('home', 'photo')})

    def test_which_pages_have_no_charm(self):
        # A person's own page: beside a portrait the framed figure reads as a
        # missing photo. The home page has its banner photo; a photo page its
        # photo; dates.html is a note on how dates are written.
        for template in ('person.html', 'index.html', 'photo.html', 'dates.html'):
            self.assertNotIn(template, site._PAGE_SYMBOLS)
            self.assertNotIn('_page_symbol.html', (TEMPLATES / template).read_text(encoding='utf-8'))

    def test_every_template_named_draws_its_symbol(self):
        for template in site._PAGE_SYMBOLS:
            text = (TEMPLATES / template).read_text(encoding='utf-8')
            with self.subTest(template):
                # The title's first child: one anchor on every page, whether
                # or not a kind line sits above the title.
                # The title is marked when, and only when, a charm is drawn.
                self.assertIn('<h1{% if page_symbol %} class="has-symbol"{% endif %}>'
                              '{% include "_page_symbol.html" %}', text)
        partial = (TEMPLATES / '_page_symbol.html').read_text(encoding='utf-8')
        self.assertIn('width="{{ page_symbol.width }}" height="{{ page_symbol.height }}" '
                      'alt="" aria-hidden="true">', partial)

    def test_the_differ_page_and_the_old_family_names_page(self):
        self.assertEqual(site._PAGE_SYMBOLS['records-differ.html'], 'page-questions')
        self.assertEqual(site._PAGE_SYMBOLS['surnames-moved.html'], 'page-surnames')


class RecordTagTests(unittest.TestCase):
    """A source page's tag, from SPEC §14's source_type vocabulary."""

    def test_each_source_type_with_a_tag(self):
        for source_type, tag in (
                ('census', 'census'), ('vital-record', 'birth-marriage-death'),
                ('newspaper', 'newspaper'), ('photo', 'photograph'),
                ('interview', 'interview'), ('letter', 'letter'),
                ('military-record', 'military'), ('land-record', 'land'),
                ('probate', 'will-or-deed'), ('directory', 'directory'), ('book', 'book'),
                ('artifact', 'keepsake'), ('proof-argument', 'proof-argument'),
                ('dna', 'dna'), ('website', 'website'), ('ephemera', 'ephemera'),
                ('creative-work', 'creative-work'),
                ('other', 'other')):
            self.assertEqual(site.record_tag(source_type), f'record-{tag}', source_type)

    def test_every_source_type_has_a_tag_of_its_own(self):
        # A saved web page and a poem used to show the same general charm, and
        # a deed the will's tag.
        self.assertEqual(set(site._RECORD_TAGS), set(SOURCE_TYPES))
        self.assertEqual(len(set(site._RECORD_TAGS.values())), len(SOURCE_TYPES))

    def test_every_shipped_tag_is_one_a_record_can_show(self):
        self.assertEqual({f'record-{k}' for k in RECORD_KINDS},
                         set(site._RECORD_TAGS.values()) | set(site._SUBTYPE_TAGS.values()))

    def test_a_word_that_is_no_source_type_falls_back_to_the_source_symbol(self):
        for source_type in ('', None, 'scrapbook'):
            self.assertEqual(site.record_tag(source_type), 'page-source', source_type)

    def test_an_immigration_record_gets_the_passenger_list(self):
        # SPEC §14: a passenger list is `other` with `subtype: immigration`.
        self.assertEqual(site.record_tag('other', 'immigration'), 'record-passenger-list')
        self.assertEqual(site.record_tag('Other', ' Immigration '), 'record-passenger-list')
        self.assertEqual(site.record_tag('other', 'campaign card'), 'record-other')
        self.assertEqual(site.record_tag('census', 'immigration'), 'record-census')

    def test_a_kind_named_in_the_subtype_gets_its_own_tag(self):
        for source_type, subtype, tag in (
                ('newspaper', 'obituary', 'obituary'), ('letter', 'Postcard', 'postcard'),
                ('military-record', 'draft card', 'draft-card'),
                ('military-record', 'draft-card', 'draft-card'),
                ('other', 'naturalization', 'naturalization'), ('other', 'passport', 'passport'),
                ('other', 'family bible', 'family-bible'), ('book', 'family bible', 'family-bible'),
                ('other', 'yearbook', 'school'), ('other', 'church register', 'church-record'),
                ('photo', 'gravestone', 'gravestone'), ('land-record', 'map', 'map'),
                ('interview', 'audio recording', 'recording'), ('other', 'home movie', 'film'),
                ('other', 'letter', 'letter')):
            self.assertEqual(site.record_tag(source_type, subtype), f'record-{tag}', (source_type, subtype))

    def test_the_words_are_the_ones_the_spec_fixes(self):
        # The owner types the word he read in the SPEC, or picks the one the
        # process-source skill offered; if the lists drift, his passport goes
        # back to a blank sheet.
        for name, start in (('SPEC.md', 'spell these common subtypes one way, lowercase: '),
                            ('docs/DESIGN.md', 'and its type can hold one: '),
                            ('.claude/skills/process-source/SKILL.md', "use it as the source's `subtype:`** (SPEC §14): ")):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertEqual(text.count(start), 1, name)
            words = re.findall(r'`([^`]+)`', text.split(start)[1].split('.')[0])
            self.assertEqual(words, list(site._SUBTYPE_TAGS), name)

    def test_a_kind_shows_on_every_type_it_is_filed_under(self):
        # A gravestone page saved from the web is filed as a website, and a
        # home movie someone made as a creative work: each is still that kind.
        for source_type, subtype, tag in (
                ('website', 'gravestone', 'gravestone'), ('website', 'obituary', 'obituary'),
                ('ephemera', 'postcard', 'postcard'), ('ephemera', 'map', 'map'),
                ('creative-work', 'audio recording', 'recording'), ('creative-work', 'home movie', 'film'),
                ('artifact', 'gravestone', 'gravestone'), ('artifact', 'postcard', 'postcard'),
                ('artifact', 'family bible', 'family-bible'),
                # A type that cannot hold the kind keeps its own tag.
                ('website', 'draft card', 'website'), ('ephemera', 'obituary', 'ephemera'),
                ('creative-work', 'map', 'creative-work'), ('artifact', 'map', 'keepsake')):
            self.assertEqual(site.record_tag(source_type, subtype), f'record-{tag}', (source_type, subtype))

    def test_the_words_name_the_kind_the_tag_shows(self):
        for source_type, subtype, words in (
                ('other', 'passport', 'Passport'), ('other', 'Draft-Card', 'Draft card'),
                ('book', 'family bible', 'Family Bible'), ('website', 'gravestone', 'Gravestone'),
                ('other', 'letter', 'Letter'), ('other', 'vital record', 'Vital record'),
                # No fixed word, or a kind the type cannot hold: the type.
                ('other', 'membership roster', 'Other'), ('census', 'yearbook', 'Census'),
                ('vital-record', '', 'Vital record'), (None, None, 'Other')):
            self.assertEqual(site.record_kind_words(source_type, subtype), words, (source_type, subtype))

    def test_any_other_subtype_keeps_the_general_tag(self):
        for word in ('diploma', 'headstone', 'membership roster', 'campaign card'):
            self.assertEqual(site.record_tag('other', word), 'record-other', word)

    def test_a_subtype_is_never_guessed_at(self):
        # A longer phrase, or a kind the type cannot hold, changes nothing.
        for source_type, subtype, tag in (
                ('newspaper', 'obituary index', 'newspaper'), ('other', 'letter to the editor', 'other'),
                ('dna', 'map', 'dna'), ('census', 'yearbook', 'census'),
                ('newspaper', 'postcard', 'newspaper'), ('other', 'family notes', 'other')):
            self.assertEqual(site.record_tag(source_type, subtype), f'record-{tag}', (source_type, subtype))

    def test_case_does_not_matter(self):
        self.assertEqual(site.record_tag(' Census '), 'record-census')


class TimelineMarkTests(unittest.TestCase):

    def test_each_claim_type_with_a_mark(self):
        for claim_type, mark in (
                ('birth', 'born'), ('baptism', 'baptised'), ('marriage', 'married'),
                ('immigration', 'sailed'), ('occupation', 'worked'),
                ('census', 'counted'), ('military', 'served'), ('death', 'died'),
                ('burial', 'buried'), ('education', 'studied')):
            self.assertEqual(site.timeline_mark(claim_type), f'mark-{mark}', claim_type)

    def test_other_claim_types_keep_the_bullet(self):
        # A residence says where someone lived, not that they moved there.
        for claim_type in ('residence', 'relationship', 'event', 'note', 'name', 'divorce',
                           '', None):
            self.assertIsNone(site.timeline_mark(claim_type), claim_type)

    def test_a_relationship_line_reads_the_roles_rule(self):
        # A lodge membership and a job tie show the pictures Roles shows.
        pid, org = 'p-1', 'p-2'
        self.assertEqual(site.relationship_role_key('member-of', [(pid, 'member')], pid), 'member')
        self.assertEqual(site.relationship_role_key('Member-of', [(pid, None)], pid), 'member')
        self.assertEqual(site.relationship_role_key(
            'employer', [(org, 'employer'), (pid, 'employee')], pid), 'occupation')
        self.assertIsNone(site.relationship_role_key(
            'employer', [(pid, 'employer'), (org, 'employee')], pid))
        self.assertIsNone(site.relationship_role_key('parent-child', [(pid, 'child')], pid))
        self.assertEqual(site.timeline_mark('relationship', role_key='member'), 'mark-joined')
        self.assertEqual(site.timeline_mark('relationship', role_key='occupation'), 'mark-worked')
        self.assertIsNone(site.timeline_mark('relationship', role_key=None))

    def test_an_event_line_reads_the_event_kind(self):
        self.assertEqual(site.timeline_mark(event_kind='wedding'), 'mark-married')
        self.assertEqual(site.timeline_mark(event_kind='Baptism'), 'mark-baptised')
        self.assertEqual(site.timeline_mark(event_kind='voyage'), 'mark-sailed')
        self.assertEqual(site.timeline_mark(event_kind='funeral'), 'mark-buried')
        self.assertIsNone(site.timeline_mark(event_kind='reunion'))
        self.assertIsNone(site.timeline_mark(event_kind=''))


class SitePageTests(_Base):

    PID = 'p-de957bcda1'

    def _copied(self) -> set[str]:
        folder = self.out_dir / 'assets' / 'symbols'
        return {f.name for f in folder.iterdir()} if folder.is_dir() else set()

    def _seed_life(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source('s-4f5f215e60', '1880 census, the Hartley household',
                          source_type='census', people=(self.PID,))
        self._seed_claim('c-aaaaaaaaa1', 's-4f5f215e60', 'birth', 'Thomas born about 1840',
                         date_edtf='1840~', persons=(self.PID,))
        self._seed_claim('c-aaaaaaaaa2', 's-4f5f215e60', 'relationship', 'Thomas is a son',
                         date_edtf='1880', persons=(self.PID,))

    def test_a_list_page_shows_its_charm_and_a_person_page_none(self):
        self._seed_life()
        self._run()
        people = self._read('people.html')
        self.assertEqual(_symbol_src(people, 'page-symbol'), ['assets/symbols/page-person.svg'])
        # The title says it holds a charm in its own class, not through :has().
        self.assertRegex(people, r'<h1 class="has-symbol"><img class="page-symbol" [^>]*>People</h1>')
        self.assertEqual(_symbol_size(people, 'page-symbol'), [(37, 42)])
        copied = self.out_dir / 'assets' / 'symbols' / 'page-person.svg'
        self.assertEqual(copied.read_bytes(), (SYMBOLS / 'page-person.svg').read_bytes())
        html = self._read(f'persons/{self.PID}.html')
        self.assertNotIn('page-symbol', html)
        self.assertIn('<h1>Thomas Edward Hartley</h1>', html)

    def test_a_source_page_shows_its_record_tag_and_its_kind_in_words(self):
        self._seed_life()
        self._run()
        html = self._read('sources/s-4f5f215e60.html')
        self.assertEqual(_symbol_src(html, 'page-symbol record-tag'),
                         ['../assets/symbols/record-census.svg'])
        # Half as tall again as a page's charm.
        self.assertEqual(_symbol_size(html, 'page-symbol record-tag'), [(48, 62)])
        self.assertIn('<p class="page-kind has-symbol">Source, Census</p>', html)

    def test_the_kind_the_tag_shows_is_also_said_in_words(self):
        # A passport tag over "Source, Other" told a screen reader user, or
        # anyone reading the printed page, less than the picture did.
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source(
            's-ge9ac9h64p', 'Passport, 1866', source_type='other', people=(self.PID,),
            frontmatter=('---\nid: s-ge9ac9h64p\ntitle: Passport, 1866\n'
                         'source_type: other\nsubtype: passport\ncitation: "A passport."\n'
                         '---\n\n## Claims\n'))
        self._seed_claim('c-aaaaaaaaa3', 's-ge9ac9h64p', 'residence', 'Fairview, Kansas',
                         date_edtf='1866', persons=(self.PID,))
        self._run()
        page = self._read('sources/s-ge9ac9h64p.html')
        self.assertIn('<p class="page-kind has-symbol">Source, Passport</p>', page)
        # The row on the Sources page and on his page, and the list the
        # browser redraws the first from.
        self.assertIn('<small class="rrow-line">Passport', self._read('sources.html'))
        person = self._read(f'persons/{self.PID}.html')
        self.assertIn('<small class="rrow-line">Passport', person)
        data = self._read('data/sources-data.js')
        self.assertIn('"k":"Passport"', data)
        # The filter still goes by the type.
        self.assertIn('"type":"Other"', data)
        self.assertIn('data-f-type="Other"', person)
        self.assertNotIn('data-f-type="Passport"', person)
        # The "What this record says" panel reads its kind from the row.
        self.assertIn('data-kind="Passport"', person)
        self.assertIn("getAttribute('data-kind')",
                      (TEMPLATES / 'vendor' / 'fha-records.js').read_text(encoding='utf-8'))
        surname = self._read('surnames/hartley.html')
        self.assertIn('<small class="rrow-line">Passport', surname)
        self.assertIn('data-f-type="Other"', surname)

    def test_the_browser_draws_the_same_words(self):
        if shutil.which('node') is None:
            self.skipTest('node is not installed')
        script = (TEMPLATES / 'vendor' / 'fha-index.js').read_text(encoding='utf-8')
        start = script.index('function sourceRowData(')
        body = script[start:script.index('api.sourceRowData', start)]
        out = subprocess.run(
            ['node', '-e', 'function peopleWords(){return "";}' + body
             + 'console.log([{type:"Other",k:"Passport"},{type:"Other"}]'
               '.map(function(r){return sourceRowData(r,null,[]).kind;}).join());'],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), 'Passport,Other', out.stderr)

    def test_a_type_the_tools_do_not_know_shows_the_source_symbol(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source('s-7k2m9q4w1e', 'A family scrapbook', source_type='scrapbook',
                          people=(self.PID,))
        self._run()
        html = self._read('sources/s-7k2m9q4w1e.html')
        self.assertEqual(_symbol_src(html, 'page-symbol'), ['../assets/symbols/page-source.svg'])
        self.assertEqual(_symbol_size(html, 'page-symbol'), [(37, 42)])

    def test_a_passenger_list_shows_its_own_tag(self):
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._seed_source(
            's-ge9ac9h64p', 'Passenger list, 1866', source_type='other', people=(self.PID,),
            frontmatter=('---\nid: s-ge9ac9h64p\ntitle: Passenger list, 1866\n'
                         'source_type: other\nsubtype: immigration\ncitation: "A list."\n'
                         '---\n\n## Claims\n'))
        self._run()
        html = self._read('sources/s-ge9ac9h64p.html')
        self.assertEqual(_symbol_src(html, PAGE_SYMBOL),
                         ['../assets/symbols/record-passenger-list.svg'])

    def test_timeline_lines_with_an_event_get_its_mark(self):
        self._seed_life()
        # A shared page with one birth is the short layout, which leaves the
        # line to Key facts; this test reads the timeline, so it asks for the full one.
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\npromotion:\n  claims_threshold: 1\n', encoding='utf-8')
        self._run()
        timeline = self._timeline_part(self._read(f'persons/{self.PID}.html'))
        born = re.search(r'<li class="tl-marked">' + DECORATION.format(cls='tl-mark')
                         + r'<span class="tl-date"><span class="date-words" title="1840~">about 1840'
                         r'</span></span><span class="tl-what">Born',
                         timeline)
        self.assertIsNotNone(born, timeline)
        self.assertEqual(born.group(1), '../assets/symbols/mark-born.svg')
        self.assertEqual(_symbol_size(timeline, 'tl-mark'), [(15, 15)])
        # A record of a family tie alone makes no row (TOOLING §12, "Life
        # at a glance: one row per fact").
        self.assertNotIn('Thomas is a son', timeline)
        self.assertEqual(len(_symbol_src(timeline, 'tl-mark')), 1)

    def test_a_residence_line_keeps_its_bullet(self):
        self._seed_life()
        self._seed_source('s-ea61339378', 'A letter from Fairview', source_type='letter',
                          people=(self.PID,))
        self._seed_claim('c-aaaaaaaaa3', 's-ea61339378', 'residence', 'Thomas lived in Fairview',
                         date_edtf='1885', place_text='Fairview', persons=(self.PID,))
        self._run()
        timeline = self._timeline_part(self._read(f'persons/{self.PID}.html'))
        # Said short, verb first, without his name (plan A): the home row,
        # "in" its first record's year (TOOLING §12, "Life at a glance: one
        # row per fact").
        self.assertIn('<li><span class="tl-date">in 1885</span><span class="tl-what">Living in Fairview',
                      timeline)
        self.assertNotIn('mark-moved', timeline)

    def test_key_facts_show_the_timelines_marks(self):
        # One picture per idea: "Born" in Key facts has the star his birth
        # line has, not a second drawing of the same thing.
        self._seed_life()
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        facts = html.split('id="key-facts"', 1)[1].split('</dl>', 1)[0]
        self.assertIn('<img class="icon icon-mark" src="../assets/symbols/mark-born.svg" '
                      'width="18" height="18" alt="" aria-hidden="true">Born</dt>', facts)
        self.assertNotIn('icon-born', facts)

    def test_a_places_key_facts_keep_line_icons_throughout(self):
        # A place's rows (who was here, places within, its events) are not
        # life events: no drawn mark among the line icons, whatever row a
        # later build adds.
        text = (TEMPLATES / 'place.html').read_text(encoding='utf-8')
        self.assertIn("{% call key_facts(place.facts, page='place') %}", text)
        self.assertNotIn('key_facts(place.facts, symbol)', text)

    def test_the_home_page_has_no_drawing_over_its_title(self):
        # Owner, 9 Dec: the swag over the title looked awkward. Nothing
        # takes its place, and the build copies no curtain into the site.
        self._seed_life()
        self._run()
        html = self._read('index.html')
        self.assertNotIn('curtain', html)
        self.assertNotIn('page-symbol', html)
        self.assertFalse((self.out_dir / 'assets' / 'symbols' / 'curtain.svg').exists())

    def test_index_pages_show_what_they_list(self):
        self._seed_life()
        self._run()
        for page, stem in (('people.html', 'page-person'), ('sources.html', 'page-source'),
                           ('places.html', 'page-place'), ('discoveries.html', 'page-discoveries'),
                           ('records-differ.html', 'page-questions'),
                           ('surnames/index.html', 'page-surnames')):
            with self.subTest(page):
                prefix = '../' if '/' in page else ''
                self.assertEqual(_symbol_src(self._read(page), 'page-symbol'),
                                 [f'{prefix}assets/symbols/{stem}.svg'])
        self.assertNotIn('page-symbol', self._read('dates.html'))

    def test_only_the_symbols_the_pages_show_are_copied(self):
        self._seed_life()
        self._run()
        copied = self._copied()
        self.assertIn('mark-born.svg', copied)
        self.assertIn('record-census.svg', copied)
        # Nothing here is a letter, a death or a voyage, and no page draws
        # a rule.
        for name in ('record-letter.svg', 'mark-died.svg', 'mark-sailed.svg', 'rule-beads.svg',
                     'rule-moons.svg'):
            self.assertNotIn(name, copied)
        # Every copied drawing is shown on some page.
        pages = ''.join(p.read_text(encoding='utf-8') for p in self.out_dir.rglob('*.html'))
        for name in copied:
            self.assertIn(f'assets/symbols/{name}', pages, name)

    def test_a_transcripts_rule_is_a_plain_line(self):
        # A transcript is evidence: its `---` is a plain rule, not a drawing.
        self._seed_person(self.PID, 'Thomas Edward Hartley', surname='Hartley')
        self._run()
        self.assertIn('<hr>', site._transcript_to_html('Page one\n\n---\n\nPage two')[0])
        css = _css()
        self.assertNotIn('url(symbols/', css)
        self.assertRegex(_outside_media(css),
                         r'(?m)^hr \{ border: none; border-top: 1px solid var\(--rule\);')
        self.assertFalse((self.out_dir / 'assets' / 'symbols').is_dir()
                         and any((self.out_dir / 'assets' / 'symbols').glob('rule-*')))


class RolesMarkTests(_Person):

    def test_roles_show_the_timelines_marks(self):
        # Every row under Roles carries a drawn mark, so the list never mixes
        # drawings with line icons: his work, service, schooling and lodge.
        self.thomas('roles')
        self._seed_claim('c-1000000001', REG, 'occupation', 'bookkeeper', persons=(THOMAS,),
                         date_edtf='1874')
        self._seed_claim('c-1000000004', REG, 'military', 'Private, Co. K', persons=(THOMAS,),
                         date_edtf='1862')
        self._seed_claim('c-1000000005', REG, 'education', 'Fairview Academy',
                         persons=(THOMAS,), date_edtf='1855')
        self._seed_claim('c-1000000003', REG, 'relationship', 'Member, Fairview Lodge No. 12',
                         persons=(THOMAS,), date_edtf='1882', subtype='member-of',
                         roles={THOMAS: 'member'})
        self._run()
        panel = _roles_panel(self.page())
        for stem, kind in (('mark-worked', 'Occupation'), ('mark-served', 'Military'),
                           ('mark-studied', 'Education'), ('mark-joined', 'Membership')):
            self.assertIn(f'<span class="role-kind"><img class="icon icon-mark" '
                          f'src="../assets/symbols/{stem}.svg" width="18" height="18" alt="" '
                          f'aria-hidden="true">{kind}</span>', panel)
        self.assertNotIn('<svg', panel)

    def test_a_membership_and_a_job_tie_show_one_picture_on_the_timeline(self):
        # The lodge line on his timeline carried the badge his Roles row
        # shows, and the railroad job the briefcase: one event, one picture.
        # A tie record makes no timeline row now (TOOLING §12, "Life at a
        # glance: one row per fact"), so Roles alone shows them, each with
        # its picture, and the timeline shows neither.
        self.thomas('roles')
        self._seed_claim('c-1000000003', REG, 'relationship', 'Member, Fairview Lodge No. 12',
                         persons=(THOMAS,), date_edtf='1882', subtype='member-of',
                         roles={THOMAS: 'member'})
        self._seed_claim('c-1000000010', REG, 'relationship', 'Worked for the railroad',
                         persons=(THOMAS,), date_edtf='1870', subtype='employee',
                         roles={THOMAS: 'employee'})
        self._seed_claim('c-1000000011', REG, 'relationship', 'Son of the household',
                         persons=(THOMAS,), date_edtf='1860', subtype='parent-child',
                         roles={THOMAS: 'child'})
        self._run()
        page = self.page()
        timeline = page[page.find('<div class="timeline">'):page.find('<section id="records"')]
        for stem, words in (('mark-joined', 'Member, Fairview Lodge'),
                            ('mark-worked', 'Worked for the railroad')):
            with self.subTest(stem):
                self.assertIn(f'src="../assets/symbols/{stem}.svg"', _roles_panel(page))
                self.assertNotIn(words, timeline)
        self.assertNotIn('Son of the household', timeline)


def _print_blocks(css: str) -> list[str]:
    """The text inside every `@media print { ... }` block, braces matched."""
    return _media_blocks(css, 'print')


class StylesheetTests(unittest.TestCase):

    def test_the_symbols_stay_off_paper(self):
        from test_site_print import _hidden_selectors
        css = STYLES.read_text(encoding='utf-8')
        hidden = [s for b in _print_blocks(css) for s in _hidden_selectors(b)]
        for selector in ('.page-symbol', '.tl-mark'):
            self.assertIn(selector, hidden)
        # A handout's Key facts and Roles keep their marks, like the line
        # icons they stand in for.
        self.assertNotIn('.icon-mark', hidden)
        self.assertFalse(any('icon-mark' in s for s in hidden))

    def test_a_mark_prints_in_ink_from_a_dark_screen(self):
        # Printing from a screen set to dark: the paper is white, so a Key
        # facts or Roles mark must not stay turned light.
        css = _css()
        printed = ''.join(_print_blocks(css))
        self.assertRegex(printed, r'(?m)^\s*\.icon-mark \{ filter: none !important; \}')
        # The turning-light rules are for a screen only.
        for block in _media_blocks(css, '(prefers-color-scheme: dark)'):
            self.assertNotIn('icon-mark', block)
            self.assertNotIn('tl-mark', block)
        self.assertEqual(len(_media_blocks(css, 'screen and (prefers-color-scheme: dark)')), 1)

    def test_the_symbol_needs_no_has_rule_and_never_hangs(self):
        css = _css()
        rules = css.split('.page-symbol { display: inline-block;', 1)[1].split('.timeline li.tl-marked', 1)[0]
        # The template marks the lines; no :has(), which older browsers lack.
        self.assertNotIn(':has(', rules)
        # Nothing places it from the title's right or left edge outwards.
        self.assertNotIn('calc(100%', rules)
        # Beside the two lines on a screen only: a printed page has no symbol,
        # so nothing may hold a place for one there.
        self.assertIn('padding-left: 3.75rem', ''.join(_media_blocks(css, 'screen and (min-width: 40rem)')))

    def test_a_kind_over_a_title_is_marked_with_the_title(self):
        # The kind line and the title step aside together, or the symbol
        # would stand on the kind's words.
        kind = re.compile(r'<p class="page-kind([^"]*)">[^\n]*\n\s*<h1\{% if page_symbol %\} class="has-symbol"')
        found = {t.name: kind.search(t.read_text(encoding='utf-8')) for t in TEMPLATES.glob('*.html')}
        marked = {name: m.group(1) for name, m in found.items() if m}
        self.assertEqual(sorted(marked), ['event.html', 'family.html', 'place.html', 'source.html', 'story.html'])
        self.assertEqual(set(marked.values()), {'{% if page_symbol %} has-symbol{% endif %}'})

    def test_a_timeline_mark_sits_in_the_bullets_place(self):
        rule = re.search(r'(?m)^\.tl-mark \{([^}]*)\}', _outside_media(_css())).group(1)
        self.assertIn('position: absolute', rule)
        self.assertIn('width: 0.9em', rule)
        self.assertIn('height: 0.9em', rule)

    def test_marks_are_turned_light_on_a_dark_screen(self):
        dark = ''.join(_media_blocks(_css(), 'screen and (prefers-color-scheme: dark)'))
        for cls in ('.tl-mark', '.icon-mark'):
            self.assertRegex(dark, re.escape(cls) + r'[^{]*\{ filter: invert\(1\)')
        # A charm keeps its colours, with a thin light edge for its outline.
        # The record tags and charms in lists, cards and person rows (a
        # photo page's places and albums) are the same drawings.
        self.assertRegex(dark, r'\.page-symbol, [^{]*\.rrow-tag,[^{]*\.rrow-badge, [^{]*\.pcard-charm,'
                               r'[^{]*\.prow-face\.is-charm img \{\s*'
                               r'filter: drop-shadow\(0 0 0\.5px var\(--ink-soft\)\) '
                               r'drop-shadow\(0 0 0\.5px var\(--ink-soft\)\); \}')


CHROME = next((c for c in ('C:/Program Files/Google/Chrome/Application/chrome.exe',
                           '/usr/bin/google-chrome', '/usr/bin/chromium') if Path(c).exists()), None)


@unittest.skipUnless(CHROME, 'Chrome is not installed')
class PlacementTests(unittest.TestCase):
    """Where the symbol stands on the built page, measured in a real browser.

    It hung in the sheet's margin once, almost touching the sheet's edge, and
    looked tacked on. It belongs with the words: on their left edge, clear of
    them, and never over the lines above and below.
    """

    # The page's text column, the symbol, and every line of words near it.
    PROBE = r"""(function () {
      function box(r) { return [r.left, r.top, r.right, r.bottom]; }
      function lines(el) {
        var out = [], walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), n;
        while ((n = walk.nextNode())) {
          if (!n.data.trim()) continue;
          var range = document.createRange();
          range.selectNodeContents(n);
          Array.prototype.forEach.call(range.getClientRects(), function (r) { if (r.width > 1) out.push(box(r)); });
        }
        return out;
      }
      var h1 = document.querySelector('main h1'), kind = h1.previousElementSibling;
      if (kind && !kind.classList.contains('page-kind')) kind = null;
      var crumbs = document.querySelector('main .crumbs, main nav');
      var next = h1.nextElementSibling || h1.parentElement.nextElementSibling;
      return {column: h1.getBoundingClientRect().left, symbol: box(h1.querySelector('.page-symbol').getBoundingClientRect()),
              title: lines(h1), kind: kind ? lines(kind) : [], crumbs: crumbs ? lines(crumbs) : [],
              below: next ? lines(next) : [], wide: document.documentElement.scrollWidth - innerWidth};
    })()"""

    PAGES = {'record': 'sources/s-3p8v6n0d5t.html', 'record, long title': 'sources/s-7xzcj5506r.html',
             'event': 'events/e-5h4rq3mh5j.html', 'story': 'stories/*.html', 'family': 'families/*.html',
             'place': 'places/*.html', 'search': 'search.html'}

    @classmethod
    def setUpClass(cls):
        # Every page measured once at each width: a phone, a small tablet and a desk.
        from _cdp import Cdp
        from example_site import example_site
        cls.out, _ = example_site(site)
        cls.measured = []
        for width in (390, 700, 1440):
            cdp = Cdp(CHROME, width=width, shared=True)
            try:
                if width < 700:
                    cdp.phone(width)
                for name, path in cls.PAGES.items():
                    cdp.open(sorted(cls.out.glob(path))[0].as_uri())
                    cls.measured.append((name, width, cdp.value(cls.PROBE)))
            finally:
                cdp.close()

    def test_it_stands_on_the_texts_left_edge_and_clear_of_every_line(self):
        for name, width, got in self.measured:
            with self.subTest(page=name, width=width):
                left, top, right, bottom = got['symbol']
                # Its drawn edge is on the text's edge: the picture's blank rim
                # may reach a hair past it, the drawing never does.
                self.assertGreaterEqual(left, got['column'] - 5)
                self.assertLessEqual(left, got['column'] + 1)
                self.assertLessEqual(got['wide'], 0)
                for part in ('title', 'kind', 'crumbs', 'below'):
                    for l, t, r, b in got[part]:
                        if part in ('crumbs', 'below'):   # nothing above or under it is touched
                            self.assertTrue(b <= top + 1 or t >= bottom - 1, (part, got['symbol'], (l, t, r, b)))
                        elif t < bottom - 4 and b > top + 4:   # a line it stands beside
                            self.assertGreaterEqual(l, right + 5, (part, got['symbol'], (l, t, r, b)))

    def test_beside_two_lines_it_is_as_tall_as_they_are(self):
        # From a small tablet up, a page that names its kind over the title
        # has the symbol beside both lines, and both start at one place.
        beside = [m for m in self.measured if m[1] >= 700 and m[2]['kind']]
        self.assertEqual({m[0] for m in beside}, set(self.PAGES) - {'search'})
        for name, width, got in beside:
            with self.subTest(page=name, width=width):
                left, top, right, bottom = got['symbol']
                first = min(got['title'], key=lambda r: r[1])
                self.assertAlmostEqual(got['kind'][0][0], first[0], delta=4)
                self.assertEqual({round(r[0]) for r in got['title'] if r[0] < first[0] + 30}, {round(first[0])})
                block = first[3] - got['kind'][0][1]
                self.assertGreater(bottom - top, 0.6 * block)
                self.assertLess(abs((top + bottom) / 2 - (got['kind'][0][1] + first[3]) / 2), 6)

    def test_paper_keeps_no_empty_place_for_it(self):
        from _cdp import Cdp
        cdp = Cdp(CHROME, width=1050, shared=True)
        try:
            cdp.paper()
            cdp.open((self.out / self.PAGES['record']).as_uri())
            got = cdp.value(self.PROBE)
        finally:
            cdp.close()
        self.assertEqual(got['symbol'][2] - got['symbol'][0], 0)   # not on the paper
        self.assertAlmostEqual(got['title'][0][0], got['column'], delta=2)
        self.assertAlmostEqual(got['kind'][0][0], got['column'], delta=2)


class QuickRebuildTests(unittest.TestCase):
    """`fha site --changed` on a copy of example-archive (test_site_changed)."""

    def test_a_tag_no_page_shows_any_more_is_dropped(self):
        from test_site_changed import _ArchiveCase

        class Case(_ArchiveCase):
            def runTest(self):
                tag = self.out / 'assets' / 'symbols' / 'record-proof-argument.svg'
                self.assertTrue(tag.is_file())
                # Thomas's wedding line carries the wedding's mark.
                thomas = (self.out / 'persons' / 'p-de957bcda1.html').read_text(encoding='utf-8')
                self.assertIn('<li class="tl-event tl-marked"><img class="tl-mark" '
                              'src="../assets/symbols/mark-married.svg"', thomas)
                self.edit('sources/proofs/thomas-hartley-parentage_s-3p8v6n0d5t.md',
                          'source_type: proof-argument', 'source_type: other')
                self.changed_build()
                self.assertFalse(tag.exists())
                self.assert_matches_full()

        result = unittest.TestResult()
        Case().run(result)
        self.assertEqual(result.errors + result.failures, [])


if __name__ == '__main__':
    unittest.main()
