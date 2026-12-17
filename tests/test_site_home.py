"""
test_site_home.py: the family site's home page (TOOLING §12, "Home").

What a cousin sees when she opens the site: the family line over the site's
name, a search box with a few example searches, a featured ancestor, one
newspaper article from the family's history picked at random, the main
family lines, and other ways in (by place, by time of birth, the family
chart). The full lists of people, places and records live on their own
index pages, so the home page stays short on an archive of thousands.

What must never reach the shared copy: a living, unknown, restricted or
by-request person on the featured card, in a family line, in a "By time"
list or count, or an article that rests on a private record or names one
of them, in the page or in the list the browser picks from.

Built from a synthetic .cache/index.sqlite, as tests/test_site.py does.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site as base   # noqa: E402  (its fixture helpers)

site = base.site
HOME_JS = ROOT / 'tools' / 'templates' / 'vendor' / 'fha-home.js'
HAS_NODE = shutil.which('node') is not None

THOMAS = 'p-aaaaaaaaaa'      # dead, the home person
CALEB = 'p-bbbbbbbbbb'       # Thomas's father, dead
LIVE = 'p-cccccccccc'        # living
SECRET = 'p-dddddddddd'      # dead, restricted
MARGARET = 'p-eeeeeeeeee'    # dead
FAIRVIEW = 'l-aaaaaaaaaa'
EASTON = 'l-bbbbbbbbbb'

LONG_TEXT = ' '.join(['The hunting party came home with a wagon load of game.'] * 20)  # 220 words
SHORT_TEXT = 'Married. Hartley and Cole, at the bride\'s home, last week.'


def _words(n: int) -> str:
    return ' '.join(f'word{i}' for i in range(n))


class _Home(base._Base):
    def setUp(self) -> None:
        super().setUp()
        self._n = 0

    def _config(self, site_yaml: str = '', root: str = THOMAS) -> None:
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: {root}\nsite:\n  home_person: {root}\n{site_yaml}',
            encoding='utf-8')

    def _article(self, sid, title, text, *, date='1883-12-20', source_type='newspaper',
                 people=(), restricted=0, role='transcript', paper='Fairview Champion',
                 scan=True, repository='family scrapbook'):
        """A newspaper source with its transcription on disk, printed in
        `paper` (its `newspaper:`) and kept in a family scrapbook; with
        `scan`, the clipping's picture too, which a featured article needs."""
        self._seed_source(sid, title, source_type=source_type, restricted=restricted,
                          people=people,
                          frontmatter=(f'---\nid: {sid}\ntitle: "{title}"\n'
                                       f'source_type: {source_type}\n'
                                       'repository: family scrapbook\n'
                                       f'newspaper: "{paper}"\n---\n\n## Claims\n'))
        self.conn.execute('UPDATE sources SET date_edtf = ?, date_min = ?, repository = ? '
                          'WHERE id = ?', (date, date, repository, sid))
        if text is not None:
            rel = f'documents/newspaper/{sid}.txt'
            path = self.archive_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode('utf-8'))
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              (sid, rel, role))
        if scan and site._PIL_AVAILABLE:
            from PIL import Image
            rel = f'documents/newspaper/{sid}.jpg'
            img = self.archive_root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (300, 400), (230, 220, 200)).save(img)
            old = time.time() - 3600       # settled: a file still being edited is never shown
            os.utime(img, (old, old))
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              (sid, rel, 'clipping'))

    def _place(self, lid, name):
        self.conn.execute('INSERT INTO places(id, name) VALUES (?,?)', (lid, name))

    def _at(self, pid, lid, year, ctype='residence'):
        """An accepted claim putting `pid` at `lid` in `year`."""
        self._n += 1
        sid = f's-r{self._n:09d}'
        self._seed_source(sid, f'Record {self._n}', source_type='census', people=(pid,))
        cid = f'c-r{self._n:09d}'
        self._seed_claim(cid, sid, ctype, f'{ctype} record', date_edtf=str(year),
                         persons=(pid,), roles={pid: 'subject'} if ctype != 'birth' else {pid: 'child'})
        self.conn.execute('UPDATE claims SET place_id = ? WHERE id = ?', (lid, cid))

    def _born(self, pid, year):
        self._n += 1
        sid = f's-b{self._n:09d}'
        self._seed_source(sid, f'Birth {self._n}', source_type='vital-record', people=(pid,))
        self._seed_claim(f'c-b{self._n:09d}', sid, 'birth', 'born', date_edtf=str(year),
                         persons=(pid,), roles={pid: 'child'})

    def _parent(self, child, parent):
        self._seed_rel(child, 'parent', parent)
        self._seed_rel(parent, 'child', child)

    def home(self) -> str:
        return self._read('index.html')

    def card(self) -> str:
        """The featured article's card, or '' when there is none. Its
        title may also be among the newest newspaper stories further down
        the page, which is not featuring it."""
        m = re.search(r'<section id="featured-article" class="section section-featured-article featured-article".*?</section>', self.home(), re.S)
        return m.group(0) if m else ''

    def featured_data(self) -> list | None:
        m = re.search(r'<script type="application/json" id="fha-featured-data">(.*?)</script>',
                      self.home(), re.S)
        return json.loads(m.group(1)) if m else None


class FeaturedArticleTests(_Home):
    """One real newspaper article, picked at random, never a short notice."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._config()

    def test_a_long_transcribed_newspaper_article_is_featured(self):
        self._article('s-1111111111', 'Hunters return', LONG_TEXT, people=(THOMAS,))
        self._run()
        home = self.home()
        self.assertIn('From the newspapers', home)
        self.assertIn('Hunters return', home)
        self.assertIn('sources/s-1111111111.html', home)
        self.assertIn('220 words', home)
        self.assertIn('>Read it</a>', home)
        # The clipping's small picture is the card's picture (T2).
        card = re.search(r'<section id="featured-article" class="section section-featured-article featured-article".*?</section>', home, re.S).group(0)
        self.assertRegex(card, r'<img src="media/thumbs/[^"]+" alt="" data-f="thumb"')
        self.assertIn('Thomas Hartley', card)
        self.assertIn('Fairview Champion', home)
        self.assertIn('20 December 1883', home)
        # The opening lines, not the whole article.
        self.assertIn('The hunting party came home', home)
        self.assertNotIn(LONG_TEXT, home)

    def test_an_article_with_no_scan_is_never_featured(self):
        # The card shows the clipping itself, so a typed-up article with no
        # picture of the page waits until one is added.
        self._article('s-1111111111', 'No picture', LONG_TEXT, scan=False)
        self._article('s-2222222222', 'With its clipping', LONG_TEXT, date='1890')
        self._run()
        self.assertNotIn('No picture', self.card())
        self.assertIn('With its clipping', self.card())
        self.assertIsNone(self.featured_data())

    def test_a_short_notice_is_never_featured(self):
        self._article('s-1111111111', 'Marriage notice', SHORT_TEXT, people=(THOMAS,))
        self._run()
        self.assertNotIn('From the newspapers', self.card())
        self.assertNotIn('Marriage notice', self.card())

    def test_the_bar_is_the_setting_and_defaults_to_150_words(self):
        self._article('s-1111111111', 'Just under', _words(149))
        self._article('s-2222222222', 'Just at', _words(150), date='1884')
        self._run()
        home = self.home()
        self.assertIn('Just at', home)
        self.assertNotIn('Just under', self.card())
        self._config('  featured_article_min_words: 100\n')
        self._run()
        self.assertIn('Just under', self.home())
        self.assertEqual(len(self.featured_data()), 2)

    def test_a_bad_setting_warns_and_uses_the_default(self):
        self._article('s-1111111111', 'Just under', _words(149))
        for bad in ('lots', '0', 'true', '1.5'):
            with self.subTest(bad):
                self._config(f'  featured_article_min_words: {bad}\n')
                res = self._run()
                self.assertTrue(any('featured_article_min_words' in m and '150' in m
                                    for m in res['messages']), res['messages'])
                self.assertNotIn('Just under', self.card())

    def test_whole_number_spellings_are_accepted(self):
        self._article('s-1111111111', 'Short piece', _words(120))
        for good in ('100', '"100"', '100.0'):
            with self.subTest(good):
                self._config(f'  featured_article_min_words: {good}\n')
                res = self._run()
                self.assertFalse(any('featured_article_min_words' in m for m in res['messages']))
                self.assertIn('Short piece', self.home())

    def test_only_newspapers_qualify(self):
        self._article('s-1111111111', 'A long letter', LONG_TEXT, source_type='letter')
        self._run()
        self.assertNotIn('A long letter', self.card())

    def test_a_scan_with_no_transcript_has_no_word_count(self):
        self._article('s-1111111111', 'Scan only', None)
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-1111111111', 'documents/newspaper/scan.jpg', 'front'))
        self._run()
        self.assertNotIn('Scan only', self.card())

    def test_an_unchecked_ai_reading_is_featured_with_a_line_under_the_excerpt(self):
        # Owner ruling: a reading no one has checked shows, and says so under
        # the excerpt, never in place of the clipping's first words.
        text = ('# Transcript - Hunters return [s-1111111111]\n\n'
                'AI transcription (some-model, 2026-11-23); not yet checked by a person against '
                'the image.\n\n[Clipping]\n\n' + LONG_TEXT + '\n<!-- AI-DRAFT 2026-12-01 claude -->\n')
        self._article('s-1111111111', 'Hunters return', text)
        self._run()
        opening = self._opening()
        self.assertTrue(opening.startswith('The hunting party came home'), opening)
        self.assertNotIn('AI transcription', opening)
        card = self.card()
        self.assertRegex(card, r'<p class="featured-unchecked"[^>]*>AI transcription, not yet checked\.</p>')
        self.assertNotIn('featured-unchecked" data-f="unchecked" hidden', card)
        self.assertIn('220 words', card)

    def test_a_notice_with_no_marker_still_labels_the_reading_unchecked(self):
        # The file's own sentence was the only disclosure: stripping it must
        # not leave relatives an AI reading with no note.
        text = ('AI transcription (some-model, 2026-11-23); not yet checked by a person against '
                'the image. Full text of the clipping: ' + LONG_TEXT + '\n')
        self._article('s-1111111111', 'Hunters return', text)
        self._run()
        self.assertTrue(self._opening().startswith('The hunting party came home'))
        self.assertNotRegex(self.card(), r'<p class="featured-unchecked"[^>]*\bhidden\b')

    def test_a_checked_notice_does_not_label_it_unchecked(self):
        text = ('Read and typed out from c.jpg by an AI pass; not yet checked.\n\n' + LONG_TEXT
                + '\n<!-- AI-ACCEPTED 2026-12-01 some-model (accepted 2026-12-02) -->\n')
        self._article('s-1111111111', 'Hunters return', text)
        self._run()
        self.assertRegex(self.card(), r'<p class="featured-unchecked"[^>]*\bhidden\b')

    def test_notice_and_words_in_one_paragraph_keep_the_words(self):
        words, unchecked = site._reader_header(
            'Read and typed out from c.jpg by an AI pass. Married at the bride\'s home, last week.')
        self.assertEqual(words, "Married at the bride's home, last week.")
        self.assertFalse(unchecked)
        words, unchecked = site._reader_header(
            'AI transcription; not yet checked.\nMarried at the bride\'s home.')
        self.assertEqual(words, "Married at the bride's home.")
        self.assertTrue(unchecked)

    def test_a_record_sentence_with_a_notice_word_is_never_cut(self):
        notice = 'Read and typed out from c.jpg by an AI pass. '
        for sentence in ('The estate was not yet checked by the appraisers.',
                         'The deed was entered as evidence of record on May 2, 1891.'):
            words, unchecked = site._reader_header(notice + sentence)
            self.assertEqual(words, sentence)
            self.assertFalse(unchecked)
        words, _u = site._reader_header(notice + 'The deed was entered as evidence of record.')
        self.assertTrue(words)

    def test_the_skill_templates_wrapped_notice_goes_whole(self):
        wrapped = ('# Transcript - Hunters return [s-1111111111]\n\n'
                   'Read and typed out from clip.jpg by an AI pass. The image is the evidence of record; this text is an\n'
                   'index into it, not a substitute for it. Uncertain readings are marked in line: `[illegible]`, `[word?]`,\n'
                   '`[unclear: a or b]`, `[sic]`.\n\n[Page 1]\nMarried at the bride\'s home.\n')
        words, _u = site._reader_header(wrapped)
        self.assertEqual(words, "[Page 1]\nMarried at the bride's home.\n")
        one_line = ('Read and typed out from clip.jpg by an AI pass. The image is the evidence of record; '
                    'this text is an index into it, not a substitute for it. Uncertain readings are marked '
                    'in line: `[illegible]`, `[sic]`.\n\nMarried at the bride\'s home.')
        self.assertEqual(site._reader_header(one_line)[0], "Married at the bride's home.")

    def test_a_notice_line_with_no_full_stop_keeps_the_lines_under_it(self):
        poem = 'In memory of Ruth\nWho fell asleep\nAged 81.'
        words, _u = site._reader_header('Read and typed out from poem.jpg by an AI pass\n' + poem)
        self.assertEqual(words, poem)
        ledger = '1891 May 2 Hartley J.'
        words, unchecked = site._reader_header('AI transcription (m, 2026-11-23)\n' + ledger)
        self.assertEqual(words, ledger)
        # A notice line ending in a comma or a colon is no soft wrap when the
        # next line starts with a capital or a digit: the record's first line
        # stays.
        ledger = '1891 May 2 Hartley J.\n3 bu. wheat\n'
        self.assertEqual(site._reader_header('AI transcription (m, 2026-11-23):\n' + ledger)[0], ledger)
        words, _u = site._reader_header('Read and typed out from poem.jpg by an AI pass,\n' + poem)
        self.assertEqual(words, poem)

    def test_only_known_role_labels_are_dropped(self):
        header = '# Transcript - Deed [s-1111111111]\n\nRead and typed out from d.jpg by an AI pass.\n\n'
        self.assertEqual(site._reader_words(header + '[Seal]\n\nSigned.'), '[Seal]\n\nSigned.')
        self.assertEqual(site._reader_words(header + '[Clipping]\n\nSigned.'), 'Signed.')

    def test_a_checked_reading_has_no_disclosure_line(self):
        self._article('s-1111111111', 'Hunters return', LONG_TEXT)
        self._run()
        self.assertRegex(self.card(), r'<p class="featured-unchecked"[^>]*\bhidden\b')

    def test_the_reader_words_drop_the_header_in_the_forms_tools_write(self):
        article = 'DIED.-At the home of her son, Mrs. Cole, aged 80 years.'
        header = ('# Transcript - Cole death notice [s-1111111111]\n\n'
                  'Read and typed out from clip.jpg by an AI pass.\n\n[Clipping]\n\n')
        self.assertEqual(site._reader_words(header + article).strip(), article)
        run_in = ('AI transcription (some-model, 2026-11-23); not yet checked by a person '
                  'against the image. Full text of the clipping: ' + article)
        self.assertEqual(site._reader_words(run_in).strip(), article)
        # A document's own heading and a lone mark are its words.
        letter = '# Letter from Ruth\n\n[illegible] the wheat is in.'
        self.assertEqual(site._reader_words(letter), letter)

    def test_oldest_article_is_the_one_in_the_page_and_builds_match(self):
        self._article('s-2222222222', 'Later article', LONG_TEXT, date='1890-01-01')
        self._article('s-1111111111', 'Earlier article', LONG_TEXT, date='1883-12-20')
        self._run()
        first = self.home()
        card = re.search(r'<section id="featured-article" class="section section-featured-article featured-article".*?</section>', first, re.S).group(0)
        self.assertIn('Earlier article', card.split('fha-featured-data')[0])
        data = self.featured_data()
        self.assertEqual([a['title'] for a in data], ['Earlier article', 'Later article'])
        self.assertIn('Show another', first)
        self._run()
        self.assertEqual(first, self.home())

    def test_one_article_needs_no_picker(self):
        self._article('s-1111111111', 'Only article', LONG_TEXT)
        self._run()
        self.assertIn('Only article', self.home())
        self.assertIsNone(self.featured_data())
        self.assertNotIn('Show another', self.card())

    def _opening(self) -> str:
        m = re.search(r'<p class="featured-opening" data-f="opening">(.*?)</p>', self.card(), re.S)
        return m.group(1) if m else ''

    def test_the_opening_starts_at_the_articles_own_words(self):
        # A typed-up record carries the transcriber's heading, its notice
        # that a program read it, a bracketed id and page labels; none of
        # that is the article.
        text = ('# Transcript - Hunters return [s-1111111111]\n\n'
                'Read and typed out from clipping.jpg by an AI pass. The image is the evidence of '
                'record; this text is an index into it, not a substitute for it.\n\n'
                '[Page 1]\n[s-1111111111]\n\n' + LONG_TEXT + '\n')
        self._article('s-1111111111', 'Hunters return', text, people=(THOMAS,))
        self._run()
        opening = self._opening()
        self.assertTrue(opening.startswith('The hunting party came home'), opening)
        for stray in ('Transcript', 'AI pass', 'evidence', 's-1111111111', 'Page 1'):
            self.assertNotIn(stray, opening)
        # The word count is the article's, not the notice's.
        self.assertIn('220 words', self.card())
        self.assertTrue(self.featured_data() is None)

    def test_a_heading_and_notice_do_not_make_a_short_notice_long_enough(self):
        text = ('# Transcript (unreviewed AI reading)\n\nRead and typed out from clip.jpg by an AI pass. '
                'The image is the evidence of record.\n\n' + _words(135))
        self._article('s-1111111111', 'Header padded', text)
        self._run()
        self.assertNotIn('Header padded', self.card())

    def test_a_notice_is_skipped_only_before_the_articles_own_words(self):
        notice = 'Read and typed out from clip.jpg by an AI pass. The image is the evidence of record.'
        article = 'The jury found the evidence of record plain and the deed void.'
        self.assertEqual(site._article_words(f'# Transcript\n\n{notice}\n\n{article}'), article)
        # The same words inside a short article are the article's own.
        short = f'Court notice.\n\n{article}'
        self.assertEqual(site._article_words(short), short)
        # The text a PDF dump starts with is a notice too.
        dump = ('# Extracted text - Hunters [s-1111111111]\n\nMachine-extracted from the embedded '
                'text layer of clip.pdf by `fha source extract`. A derived working copy.\n\n' + article)
        self.assertEqual(site._article_words(dump), article)

    def test_bracketed_header_and_footer_notes_are_not_the_articles_words(self):
        header = ('[Transcription of a newspaper clipping - an invented sample document]\n'
                  '[Fairview Champion, Fairview, Kansas, March 1871; page 3]\n\n')
        count = site._article_word_count
        self.assertEqual(count(site._article_words(header + _words(45))), 45)
        # A heading line above the notes does not make them the article's.
        self.assertEqual(count(site._article_words('MARRIED.\n' + header + _words(45) + '\n\n[end of transcription]')), 46)
        self.assertEqual(count(site._article_words(header + _words(70) + '\n\n[end of transcription]')), 70)

    def test_a_bare_mark_counts_as_no_word_and_a_reading_as_one(self):
        count = site._article_word_count
        marked = _words(55) + ' [illegible] [illegible] [sic] [illegible]\n\n[end of transcription]'
        self.assertEqual(count(site._article_words(marked)), 55)
        self.assertEqual(count('Mr. [Hartlee?] was elected clerk'), 5)
        self.assertEqual(count('Miss [unclear: Cole or Coe] of Fairview'), 4)

    def test_quoted_text_keeps_its_marks_and_its_bracketed_lines(self):
        words = site._article_words
        self.assertEqual(words('Mr. [Hartlee?] was elected clerk'), 'Mr. [Hartlee?] was elected clerk')
        self.assertEqual(words('Miss [unclear: Cole or Coe] of Fairview'), 'Miss [unclear: Cole or Coe] of Fairview')
        line = '[illegible] the farm of Mr. Cole was sold at auction [sic]'
        self.assertEqual(words(line), line)
        # A whole text that is one bracketed line is kept as it was.
        self.assertEqual(words('[Torn at the fold]'), '[Torn at the fold]')
        # A bracketed line in the middle of the article is the article's own.
        mid = '\n'.join([_words(10)] * 5 + ['[a note from the editor]'] + [_words(10)] * 5)
        self.assertIn('[a note from the editor]', words(mid))

    def test_a_forty_word_notice_under_a_bracketed_header_is_records_only(self):
        header = ('[Transcription of a newspaper clipping - an invented sample document]\n'
                  '[Fairview Champion, Fairview, Kansas, March 1871; page 3]\n\n')
        text = header + _words(45) + '\n\n[end of transcription]'
        self._article('s-1111111111', 'Marriage notice', text)
        self._run()
        self.assertNotIn('Marriage notice', self.card())

    def test_a_clipping_with_no_paper_prints_nothing_in_its_place(self):
        # A paper of "unknown", or none, and a holder that says "unknown" too.
        self._article('s-1111111111', 'Unsigned one', LONG_TEXT, paper='unknown', repository='unknown')
        self._run()
        card = self.card()
        self.assertNotIn('unknown', card.lower())
        self.assertRegex(card, r'From the newspapers<span data-f="where"></span>')
        self._article('s-2222222222', 'No paper at all', LONG_TEXT, paper=None, repository='',
                      date='1884')
        self._run()
        self.assertNotIn('unknown', self.card().lower())
        self.assertNotIn('None', self.card())

    def test_a_placeholder_publisher_falls_back_to_the_holder(self):
        self._article('s-1111111111', 'Kept in a scrapbook', LONG_TEXT, paper='unknown')
        self._run()
        self.assertIn('family scrapbook', self.card())

    def test_the_featured_pool_has_no_more_than_one_clipping_per_lead_person(self):
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._article('s-1111111111', 'Thomas first', LONG_TEXT, date='1883', people=(THOMAS,))
        self._article('s-2222222222', 'Thomas again', LONG_TEXT, date='1884', people=(THOMAS,))
        self._article('s-3333333333', 'Thomas a third time', LONG_TEXT, date='1885', people=(THOMAS,))
        self._article('s-4444444444', 'Caleb once', LONG_TEXT, date='1886', people=(CALEB,))
        self._run()
        self.assertEqual([a['title'] for a in self.featured_data()], ['Thomas first', 'Caleb once'])

    def _news(self) -> str:
        m = re.search(r'<div class="home-news">.*?</ul>', self.home(), re.S)
        return m.group(0) if m else ''

    def test_the_newspaper_rows_are_clippings_with_text(self):
        # An index entry: a title and a date, no words of the article.
        self._article('s-1111111111', 'Index entry only', None, date='1890', scan=False)
        self._article('s-2222222222', 'A real clipping', _words(40), date='1885', people=(THOMAS,))
        self._run()
        news = self._news()
        self.assertNotIn('Index entry only', news)
        self.assertIn('A real clipping', news)
        self.assertIn('Index entry only', self._read('stories.html'))   # the full list keeps it

    def test_the_newspaper_rows_pick_by_score_not_by_newest_date(self):
        # Three bare, newer typed-up notices (no picture, no claim on anyone)
        # against an older clipping with its picture and a claim on Thomas.
        for n, year in enumerate(('1990', '1991', '1992'), 1):
            self._article(f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Bare notice {n}', _words(80),
                          date=year, scan=False)
        self._article('s-aaaaaaaaaa', 'Full clipping', _words(80), date='1880', people=(THOMAS,))
        self._seed_claim('c-aaaaaaaaaa', 's-aaaaaaaaaa', 'birth', 'born', date_edtf='1850',
                         persons=(THOMAS,), roles={THOMAS: 'child'})
        self._run()
        news = self._news()
        self.assertIn('Full clipping', news)
        self.assertEqual(len(re.findall(r'Bare notice \d', news)), 2)
        # Rows still read newest first.
        self.assertLess(news.index('Bare notice 3'), news.index('Full clipping'))

    def test_modern_index_entries_lose_to_typed_clippings(self):
        # Three derivative index entries, newer, one line of text, an accepted
        # claim each; three 220-word clippings with no scan.
        for n in (1, 2, 3):
            sid = f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}'
            self._article(sid, f'Index entry {n}', 'Hartley, Thomas - Obituary Records.',
                          date=f'202{n}', people=(THOMAS,), scan=False)
            self.conn.execute("UPDATE sources SET source_class = 'derivative' WHERE id = ?", (sid,))
            self._seed_claim(f'c-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', sid, 'birth', 'born',
                             date_edtf='1850', persons=(THOMAS,), roles={THOMAS: 'child'})
        for n in (4, 5, 6):
            self._seed_person(f'p-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Person {n}', surname='Hartley')
            self._article(f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Typed clipping {n}', LONG_TEXT,
                          date=f'188{n}', scan=False, people=(f'p-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}',))
        self._run()
        news = self._news()
        self.assertEqual(len(re.findall(r'Typed clipping \d', news)), 3)
        self.assertNotIn('Index entry', news)

    def test_short_typed_notices_still_fill_the_rows_when_nothing_beats_them(self):
        for n in (1, 2, 3):
            self._article(f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Short notice {n}', _words(10),
                          date=f'188{n}', scan=False)
        self._run()
        self.assertEqual(len(re.findall(r'Short notice \d', self._news())), 3)

    def test_a_clipping_with_a_picture_but_no_words_is_not_an_index_entry(self):
        self._article('s-1111111111', 'Picture only', None, date='1880')
        self._article('s-2222222222', 'Index row', None, date='1990', scan=False)
        self._run()
        news = self._news()
        self.assertIn('Picture only', news)
        self.assertNotIn('Index row', news)

    def test_equal_scores_break_by_newest_then_id_and_two_builds_agree(self):
        for n in range(1, 6):
            self._article(f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Same {n}', _words(40), date='1885')
        self._run()
        first = self._news()
        self.assertEqual([n for n in '12345' if f'Same {n}' in first], ['1', '2', '3'])
        self._run()
        self.assertEqual(self._news(), first)

    def test_three_notices_naming_the_same_parents_still_fill_three_rows(self):
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        for n, year in enumerate(('1883', '1884', '1885'), 1):
            self._article(f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Wedding {n}', _words(40), date=year,
                          people=(THOMAS, CALEB))
        self._run()
        news = self._news()
        for n in (1, 2, 3):
            self.assertIn(f'Wedding {n}', news)

    def test_a_much_written_about_ancestor_takes_one_row_and_the_others_get_theirs(self):
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._seed_person(MARGARET, 'Margaret Hartley', surname='Hartley')
        for n, year in enumerate(('1880', '1881', '1882', '1883', '1884'), 1):
            self._article(f's-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', f'Thomas {n}', _words(40), date=year,
                          people=(THOMAS,))
        self._article('s-aaaaaaaaaa', 'Caleb once', _words(40), date='1870', people=(CALEB,))
        self._article('s-bbbbbbbbbb', 'Margaret once', _words(40), date='1860', people=(MARGARET,))
        self._run()
        news = self._news()
        self.assertEqual(len(re.findall(r'Thomas \d', news)), 1)
        self.assertIn('Thomas 5', news)               # his newest
        self.assertIn('Caleb once', news)
        self.assertIn('Margaret once', news)
        # Newest first, as the rows always read.
        self.assertLess(news.index('Thomas 5'), news.index('Caleb once'))
        self.assertLess(news.index('Caleb once'), news.index('Margaret once'))

    def test_the_lead_person_is_the_subject_of_the_most_claims_not_everyone_named(self):
        # Two notices naming Thomas first, but one is about Caleb (the claim's
        # subject): their leads differ, so neither is ranked behind the other.
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._article('s-1111111111', 'About Thomas', LONG_TEXT, date='1883', people=(THOMAS, CALEB))
        self._article('s-2222222222', 'About Caleb', LONG_TEXT, date='1884', people=(THOMAS, CALEB))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'lived here',
                         persons=(THOMAS, CALEB), roles={THOMAS: 'subject', CALEB: 'mentioned'})
        self._seed_claim('c-2222222222', 's-2222222222', 'residence', 'lived there',
                         persons=(THOMAS, CALEB), roles={THOMAS: 'mentioned', CALEB: 'subject'})
        self._run()
        self.assertEqual([a['title'] for a in self.featured_data()], ['About Thomas', 'About Caleb'])


class FeaturedArticlePrivacyTests(_Home):
    """An article resting on a private record or naming a living, unknown or
    restricted person is never picked, on the page or in its list."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larry')
        self._seed_person(SECRET, 'Sealed Sam', surname='Sam',
                          frontmatter_extra='restricted: by-request')
        self._config()
        self._article('s-1111111111', 'Open article', LONG_TEXT, people=(THOMAS,))

    def _check_only_open(self):
        home = self.home()
        for title in ('Names the living', 'Restricted article', 'Names the sealed',
                      'Unknown status article'):
            self.assertNotIn(title, home)
        self.assertIn('Open article', home)

    def test_living_restricted_and_by_request_articles_stay_out(self):
        self._seed_person('p-ffffffffff', 'Unknown Una', living='unknown', surname='Una')
        self._article('s-2222222222', 'Names the living', LONG_TEXT, people=(LIVE,))
        self._article('s-3333333333', 'Restricted article', LONG_TEXT, restricted=1)
        self._article('s-4444444444', 'Names the sealed', LONG_TEXT, people=(SECRET,))
        self._article('s-5555555555', 'Unknown status article', LONG_TEXT,
                      people=('p-ffffffffff',))
        self._run()
        self._check_only_open()
        self.assertIsNone(self.featured_data())

    def test_an_article_kept_for_a_dead_mans_census_line_still_stays_out(self):
        # A record whose page is kept because a claim about the dead is shown
        # with the living son unnamed still prints the son's name in its words.
        # (The dead father is not Thomas, so one-per-person cannot be what
        # keeps the article out.)
        self._seed_person(MARGARET, 'Margaret Hartley', surname='Hartley')
        self._article('s-2222222222', 'Names the living', LONG_TEXT, people=(MARGARET, LIVE))
        self._seed_claim('c-2222222222', 's-2222222222', 'census', 'Household',
                         persons=(MARGARET, LIVE), roles={MARGARET: 'head', LIVE: 'household_member'})
        self._run()
        self._check_only_open()

    def test_the_owners_preview_features_any_long_article(self):
        self._article('s-2222222222', 'Names the living', LONG_TEXT, people=(LIVE,))
        self._run(linked=True)
        self.assertEqual(len(self.featured_data()), 2)


class FeaturedPersonTests(_Home):
    """The featured ancestor: the owner's choice, else the home person when
    they have died, else the home person's nearest ancestor who has died."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley',
                          frontmatter_extra='summary: Railroad bookkeeper in Fairview [[s-9999999999]].')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley',
                          frontmatter_extra='summary: A farmer in Easton.')
        self._parent(THOMAS, CALEB)
        self._born(THOMAS, 1840)

    def card(self) -> str:
        m = re.search(r'<div class="home-ancestor".*?</div>\s*</div>', self.home(), re.S)
        return m.group(0) if m else ''

    def test_a_dead_home_person_is_featured_with_years_and_their_line(self):
        self._config()
        self._run()
        card = self.card()
        self.assertIn('Featured ancestor', card)
        self.assertIn('Thomas Hartley', card)
        self.assertIn('persons/p-aaaaaaaaaa.html', card)
        self.assertIn('Railroad bookkeeper in Fairview', card)
        self.assertIn('1840', card)
        # No portrait: the drawn picture his own page shows.
        self.assertIn('<img class="home-ancestor-photo portrait-placeholder" '
                      f'src="assets/placeholders/{site.placeholder_picture(THOMAS, "M")}.svg" alt="">', card)
        self.assertNotIn('No photo yet', card)
        self.assertNotIn('s-9999999999', card)   # a citation has nowhere to point here

    def test_a_linked_summary_keeps_its_links_outside_any_other_link(self):
        # "Father of [[p-…|Nell Quill]]": a link inside a card that is itself
        # one link is a link in a link, which browsers split apart. The card
        # is a box; its picture and name link the person, the line its own.
        self._seed_person(MARGARET, 'Nell Quill', surname='Quill')
        self._seed_person('p-gggggggggg', 'Amos Quill', surname='Quill',
                          frontmatter_extra=f'summary: Father of [[{MARGARET}|Nell Quill]].')
        self._config('  featured_person: p-gggggggggg\n')
        self._run()
        home = self.home()
        start = home.index('class="home-ancestor"')
        box = home[home.rindex('<', 0, start):home.index('</div>', start)]
        self.assertIn('persons/p-eeeeeeeeee.html">Nell Quill</a>', box)
        self.assertIn('persons/p-gggggggggg.html', box)
        depth = 0
        for m in re.finditer(r'<(/?)a[\s>]', box):
            depth += -1 if m.group(1) else 1
            self.assertLessEqual(depth, 1, 'a link sits inside another link')
        self.assertEqual(depth, 0)

    def test_the_setting_chooses_the_person(self):
        self._config(f'  featured_person: {CALEB}\n')
        self._run()
        self.assertIn('Caleb Hartley', self.card())
        self.assertIn('A farmer in Easton.', self.card())

    def test_a_living_home_person_hands_off_to_the_nearest_dead_ancestor(self):
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Hartley')
        self._parent(LIVE, THOMAS)
        self._config(root=LIVE)
        self._run()
        card = self.card()
        self.assertIn('Thomas Hartley', card)
        self.assertNotIn('Living Larry', self.home())

    def test_a_living_or_private_choice_is_passed_over_with_a_warning(self):
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larry')
        self._seed_person(SECRET, 'Sealed Sam', surname='Sam',
                          frontmatter_extra='restricted: by-request')
        for chosen, name in ((LIVE, 'Living Larry'), (SECRET, 'Sealed Sam'),
                             ('p-zzzzzzzzzz', 'nobody')):
            with self.subTest(chosen):
                self._config(f'  featured_person: {chosen}\n')
                res = self._run()
                self.assertNotIn(name, self.home())
                self.assertIn('Thomas Hartley', self.card())
                warned = [m for m in res['messages'] if 'site.featured_person' in m]
                self.assertEqual(len(warned), 1, res['messages'])
                self.assertNotIn(name, warned[0])

    def test_the_warning_says_who_is_featured_instead(self):
        # A dead home person is featured himself: the warning must not say
        # an ancestor was chosen.
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larry')
        self._config(f'  featured_person: {LIVE}\n')
        res = self._run()
        warned = [m for m in res['messages'] if 'site.featured_person' in m]
        self.assertIn('featuring the home person instead', warned[0])
        self.assertNotIn('ancestor', warned[0])
        # A living home person hands off to his nearest dead ancestor.
        self._seed_person('p-ffffffffff', 'Living Lou', living='true', surname='Hartley')
        self._parent('p-ffffffffff', THOMAS)
        self._config(f'  featured_person: {LIVE}\n', root='p-ffffffffff')
        res = self._run()
        warned = [m for m in res['messages'] if 'site.featured_person' in m]
        self.assertIn("home person's nearest ancestor who has died", warned[0])

    def test_a_stub_can_be_featured_and_opens_her_page(self):
        # A stub has a page like anyone the shared site shows.
        self._seed_person('p-ffffffffff', 'Stub Stan', tier='stub', surname='Stan')
        self._config('  featured_person: p-ffffffffff\n')
        res = self._run()
        self.assertIn('Stub Stan', self.card())
        self.assertIn('persons/p-ffffffffff.html', self.card())
        self.assertFalse(any('site.featured_person' in m for m in res['messages']),
                         res['messages'])

    def test_no_one_to_feature_leaves_the_card_out(self):
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larry')
        self._config(root=LIVE)
        self._run()
        self.assertEqual(self.card(), '')
        self.assertNotIn('Living Larry', self.home())


class FamilyLineTests(_Home):
    """"Start with a family line": the names with the most people, each with
    its places in the order the family reached them and its first year."""

    def test_lines_rank_by_people_and_list_places_in_time_order(self):
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._seed_person(MARGARET, 'Margaret Cole', surname='Cole')
        self._born(CALEB, 1810)
        self._at(CALEB, EASTON, 1850)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(THOMAS, EASTON, 1850)
        self._config()
        self._run()
        home = self.home()
        section = re.search(r'<ul class="pcards home-lines".*?</ul>', home, re.S).group(0)
        self.assertLess(section.index('Hartley'), section.index('Cole'))
        self.assertIn('Easton → Fairview', section)
        self.assertIn('from 1810', section)
        self.assertIn('surnames/hartley.html', section)
        self.assertIn('2 people', section)
        # No one in the line has a portrait or a photo: the card shows a
        # drawing chosen by the name, as a story with no photo does.
        self.assertIn(f'assets/placeholders/{site.story_standin("Hartley")}.svg', section)

    def _line_sub(self, name='Hartley') -> str:
        """The words under one family line's name on its card."""
        section = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        card = re.search(rf'<li[^>]*>(?:(?!</li>).)*?{name}.*?</li>', section, re.S).group(0)
        return card

    def test_route_follows_where_they_lived_not_how_many_records_name_a_place(self):
        # Fairview has the most records and Easton came first: Easton leads.
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._parent(THOMAS, CALEB)
        self._born(CALEB, 1810)
        self._at(CALEB, EASTON, 1850)
        self._at(CALEB, EASTON, 1860)
        self._at(THOMAS, EASTON, 1870)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(THOMAS, FAIRVIEW, 1900)
        self._at(THOMAS, FAIRVIEW, 1910)
        self._config()
        self._run()
        self.assertIn('Easton → Fairview', self._line_sub())

    def test_route_never_names_a_cemetery_or_a_state_beside_its_town(self):
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._place('l-cccccccccc', 'Fairview Cemetery')
        self._place('l-dddddddddd', 'Kansas')
        self.conn.execute("UPDATE places SET kind = 'cemetery', within = ? WHERE id = ?",
                          (FAIRVIEW, 'l-cccccccccc'))
        self.conn.execute("UPDATE places SET kind = 'state' WHERE id = ?", ('l-dddddddddd',))
        self.conn.execute("UPDATE places SET kind = 'town', within = ? WHERE id IN (?, ?)",
                          ('l-dddddddddd', FAIRVIEW, EASTON))
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._at(THOMAS, EASTON, 1850)
        self._at(THOMAS, 'l-dddddddddd', 1860)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(THOMAS, 'l-cccccccccc', 1890, ctype='burial')
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('Cemetery', sub)
        self.assertNotIn('Kansas', sub)
        self.assertIn('Easton → Fairview', sub)

    def test_route_uses_middots_when_no_move_links_the_places(self):
        # Two Hartleys in two towns, no tie between them and nothing shows
        # one family went from one town to the other: no arrow.
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._at(CALEB, EASTON, 1850)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('→', sub)
        self.assertRegex(sub, r'Easton · Fairview|Fairview · Easton')

    def test_route_never_points_against_the_only_move(self):
        # The only person in both towns went Fairview then Easton.
        self._place(FAIRVIEW, 'Fairview')
        self._place(EASTON, 'Easton')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._at(THOMAS, EASTON, 1840)
        self._at(CALEB, FAIRVIEW, 1850)
        self._at(CALEB, EASTON, 1860)
        self._at(CALEB, EASTON, 1870)
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('Easton → Fairview', sub)
        self.assertNotIn('→', sub)

    def test_towns_with_one_name_are_told_apart_by_state(self):
        self._place(FAIRVIEW, 'Springfield, Illinois')
        self._place(EASTON, 'Springfield, Missouri')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._at(THOMAS, FAIRVIEW, 1850)
        self._at(THOMAS, EASTON, 1860)
        self._config()
        self._run()
        sub = self._line_sub()
        self.assertNotIn('Springfield → Springfield', sub)
        self.assertIn('Springfield, Illinois', sub)
        self.assertIn('Springfield, Missouri', sub)

    def test_a_name_only_living_people_carry_is_not_a_line(self):
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Larrimore')
        self._seed_person(SECRET, 'Sealed Sam', surname='Samsonite',
                          frontmatter_extra='restricted: true')
        self._config()
        self._run()
        home = self.home()
        self.assertIn('Hartley', home)
        self.assertNotIn('Larrimore', home)
        self.assertNotIn('Samsonite', home)


class WaysInTests(_Home):
    """By place, by time, by chart, and the examples under the search box."""

    def setUp(self) -> None:
        super().setUp()
        self._place(FAIRVIEW, 'Fairview')
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._seed_person(LIVE, 'Living Larry', living='true', surname='Hartley')
        self._born(THOMAS, 1840)
        self._born(CALEB, 1812)
        self._born(LIVE, 1960)
        self._at(THOMAS, FAIRVIEW, 1880)
        self._at(LIVE, FAIRVIEW, 1990)
        self._config()

    def test_by_time_pages_list_the_people_born_then(self):
        self._run()
        home = self.home()
        self.assertIn('href="born/1800.html"', home)
        self.assertNotIn('people-by-time.html#when', home)
        self.assertIn('1800 to 1849', home)
        page = self._read('born/1800.html')
        self.assertIn('People born 1800 to 1849', page)
        self.assertLess(page.index('Caleb Hartley'), page.index('Thomas Hartley'))
        self.assertIn('../persons/p-aaaaaaaaaa.html', page)

    def test_by_time_never_lists_or_counts_the_living(self):
        self._run()
        self.assertFalse((self.out_dir / 'born' / '1950.html').exists())
        self.assertNotIn('1950 to 1999', self.home())
        m = re.search(r'aria-label="1800 to 1849, (\d+) people"', self.home())
        self.assertEqual(m.group(1), '2')
        for page in (self.out_dir / 'born').glob('*.html'):
            self.assertNotIn('Living Larry', page.read_text(encoding='utf-8'))

    def test_by_place_counts_only_people_the_site_shows(self):
        # By place is a drawn map, so the place needs a position to be a pin.
        self.conn.execute('UPDATE places SET lat = 39.56, lon = -95.12 WHERE id = ?', (FAIRVIEW,))
        self._run()
        m = re.search(r'aria-label="Fairview, (\d+) (person|people)"', self.home())
        self.assertEqual(m.group(1), '1')
        self.assertIn('All 1 place', self.home())

    def test_search_examples_are_names_on_the_page(self):
        self._run()
        self.assertIn('<span>Try:</span> <a class="pill" href="search.html?q=Hartley">Hartley</a>',
                      self.home())
        self._config('  search: false\n')
        self._run()
        self.assertNotIn('Try:', self.home())
        self.assertNotIn('home-search', self.home())

    def test_the_family_chart_is_on_its_own_page(self):
        self._run()
        home = self.home()
        self.assertNotIn('id="pedigree"', home)
        self.assertNotIn('pedigree-home-wrap', home)
        # By chart: four buttons, each opening the Charts page on its chart.
        for kind in ('pedigree', 'fan', 'descendants'):
            self.assertIn(f'href="charts.html#type={kind}"', home)
        charts = self._read('charts.html')
        self.assertIn('id="pedigree"', charts)
        self.assertIn('Thomas Hartley', charts)

    def test_no_home_person_means_no_family_chart_on_the_charts_page(self):
        # The Charts page (#612) is built whenever anyone has a page; with
        # no home person it has no family chart to show without script, and
        # opens on the first person instead.
        (self.archive_root / 'fha.yaml').write_text('roots: {}\nsite: {}\n', encoding='utf-8')
        res = self._run()
        charts = self._read('charts.html')
        self.assertNotIn('id="pedigree"', charts)
        self.assertIn('href="charts.html#type=pedigree"', self.home())
        dry = self._run(dry_run=True)
        self.assertEqual(dry['pages'], res['pages'])

    def test_are_you_family_makes_no_promise_about_every_page(self):
        # Only a blood relative of the home person carries a relationship
        # line, so the home page never says every page has one, even here
        # where every page but Thomas's own happens to.
        self._seed_source('s-f000000001', 'Family Bible')
        self._seed_claim('c-f000000001', 's-f000000001', 'relationship', 'father',
                         persons=(THOMAS, CALEB), roles={THOMAS: 'child', CALEB: 'parent'})
        self._seed_rel(THOMAS, 'parent', CALEB, claim_id='c-f000000001')
        self._seed_rel(CALEB, 'child', THOMAS, claim_id='c-f000000001')
        self._run()
        home = self.home()
        self.assertNotRegex(home, r"(?i)(every|each|most) (person's|people's) pages? says?")
        self.assertNotIn('how they are related to Thomas Hartley', home)

    def test_page_count_matches_the_pages_written(self):
        res = self._run()
        written = len(list(self.out_dir.rglob('*.html')))
        self.assertEqual(res['pages'], written)


class HomeListsTests(_Home):
    """The home page lists nothing in full; the owner's workbench keeps its
    A to Z with the "+" for a name the claims use."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Census of 1880')
        self._config()

    def test_shared_home_lists_no_everyone(self):
        self._run()
        home = self.home()
        self.assertNotIn('Census of 1880', home)
        self.assertNotIn('<h3>H</h3>', home)

    def test_workbench_keeps_the_a_to_z(self):
        self._seed_claim('c-1111111111', 's-1111111111', 'census', 'x', persons=('p-zzzzzzzzzz',))
        self._run(linked=True, workbench=True)
        home = self.home()
        self.assertIn('<h3>H</h3>', home)
        self.assertIn('Thomas Hartley', home)
        self.assertIn('data-wb-open="tpl-mint"', home)
        self.assertIn('P-ZZZZZZZZZZ', home.upper())


class OldHomeTextTests(_Home):
    """A notes/home.md written for the old layout links `#tree`, `#people`
    and `#sources`, parts of the homepage that are now pages of their own.
    His words are kept as written; the build and lint say where to point
    each link."""

    OLD = ('Start with the [family tree](#tree) below, browse the [people](#people) by '
           'surname, or look through the [sources](#sources). See [the chart](#pedigree).\n')

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._config()

    def _home_md(self, text: str) -> Path:
        path = self.archive_root / 'notes' / 'home.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def test_the_build_names_each_dead_link_and_where_it_should_go(self):
        path = self._home_md(self.OLD)
        res = self._run()
        warned = [m for m in res['messages'] if 'notes/home.md' in m and '#tree' in m]
        self.assertEqual(len(warned), 1, res['messages'])
        for anchor, page in (('#tree', 'charts.html'), ('#people', 'people.html'),
                             ('#sources', 'sources.html'), ('#pedigree', 'charts.html')):
            self.assertIn(f'"{anchor}" to {page}', warned[0])
        self.assertEqual(path.read_bytes().decode('utf-8'), self.OLD)   # his words untouched

    def test_new_style_links_draw_no_warning(self):
        self._home_md('Browse the [people](people.html) or jump to [the top](#top).\n')
        res = self._run()
        self.assertFalse([m for m in res['messages'] if 'notes/home.md' in m])

    def test_lint_gives_the_same_warning(self):
        import lint
        from types import SimpleNamespace
        self._home_md(self.OLD)
        findings = []
        lint._check_home_links(SimpleNamespace(archive_root=self.archive_root), findings)
        self.assertEqual([f.code for f in findings], ['W200'])
        self.assertIn('"#people" to people.html', findings[0].message)
        self._home_md('Plain words.\n')
        findings = []
        lint._check_home_links(SimpleNamespace(archive_root=self.archive_root), findings)
        self.assertEqual(findings, [])


class HomeAuditTests(_Home):
    """The audit of the home page (site human review, 9 Dec): one title, one
    use of each portrait, the owner's words near the top, nothing empty."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._seed_person(CALEB, 'Caleb Hartley', surname='Hartley')
        self._parent(THOMAS, CALEB)
        self._born(THOMAS, 1840)
        self._born(CALEB, 1810)

    def _two_months(self):
        """Claims accepted in April, one a week after the rest: two days, one month."""
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-02'")
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-09' "
                          "WHERE id = (SELECT MIN(id) FROM claims)")

    def test_recently_added_is_left_off_when_everything_was_added_on_one_day(self):
        # A whole archive arriving at once says nothing about what is new;
        # an archive built over several days of one month keeps its list.
        self.conn.execute("UPDATE claims SET reviewed = '2026-04-02'")
        self._config()
        self._run()
        home = self.home()
        self.assertNotIn('Recently added', home)
        self.assertNotIn('home-recent', home)
        self.assertNotIn('id="recently-added"', home)
        self._two_months()
        self._run()
        self.assertIn('Recently added', self.home())

    def test_recently_added_shows_no_month_unless_whats_new_is_on(self):
        self._two_months()
        self._config()
        self._run()
        recent = re.search(r'<ul class="home-recent">.*?</ul>', self.home(), re.S)
        self.assertIsNotNone(recent, 'Recently added shows by default')
        self.assertNotIn('April 2026', recent.group(0))
        # Each line carries its kind's drawing, drawn in the page itself.
        self.assertIn('<svg class="icon', recent.group(0))
        self.assertNotIn('<img', recent.group(0))
        self._config('  whats_new: true\n')
        self._run()
        recent = re.search(r'<ul class="home-recent">.*?</ul>', self.home(), re.S).group(0)
        self.assertIn('April 2026', recent)

    def test_the_family_line_is_the_one_visible_title(self):
        self._config('  archive_name: The Hartley Archive\n  hero:\n    title: The Hartley and Bradford families\n')
        self._run()
        home = self.home()
        self.assertEqual(re.findall(r'<h1>(.*?)</h1>', home, re.S), ['The Hartley and Bradford families'])
        self.assertEqual(home.count('The Hartley Archive</a>'), 1)    # the masthead keeps the name

    def test_without_a_family_line_the_masthead_name_steps_aside_on_home(self):
        self._config('  archive_name: The Hartley Archive\n')
        self._run()
        home = self.home()
        self.assertEqual(re.findall(r'<h1>(.*?)</h1>', home, re.S), ['The Hartley Archive'])
        header = re.search(r'<header class="site-header">.*?</header>', home, re.S).group(0)
        self.assertNotIn('The Hartley Archive', header)
        people = re.search(r'<header class="site-header">.*?</header>', self._read('people.html'), re.S)
        self.assertIn('The Hartley Archive', people.group(0))

    def test_a_portrait_is_shown_once(self):
        from unittest import mock
        files = {THOMAS: Path('thomas.jpg'), CALEB: Path('caleb.jpg')}
        with mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                               lambda self, pid: files.get(pid)), \
             mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                               lambda self, pid, page_dir: f'media/{pid}.jpg' if pid in files else None):
            self._config(f'  featured_person: {CALEB}\n')
            self._run()
        home = self.home()
        self.assertEqual(home.count(f'media/{CALEB}.jpg'), 1)
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', home, re.S).group(0)
        self.assertIn(f'media/{THOMAS}.jpg', lines)   # the next oldest face in the line

    def test_a_line_with_no_picture_gets_a_drawing_chosen_by_its_name(self):
        self._config()
        self._run()
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        self.assertIn(f'assets/placeholders/{site.story_standin("Hartley")}.svg', lines)
        self.assertNotIn('page-family.svg', lines)

    def test_no_places_means_no_by_place(self):
        self._config()
        self._run()
        self.assertNotIn('By place', self.home())
        self.assertNotIn('All 0 places', self.home())

    def test_the_owners_words_sit_under_the_welcome(self):
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'home.md').write_text('Welcome, cousins.\n', encoding='utf-8')
        self._config()
        self._run()
        home = self.home()
        self.assertLess(home.index('Welcome, cousins.'), home.index('Start with a family line'))
        self.assertLess(home.index('<h1>'), home.index('Welcome, cousins.'))


class HomeTopTests(_Home):
    """The top of the home page as one piece (owner, 9 Dec): no drawing
    over the title, the banner photo as the top of the white sheet itself,
    and the featured ancestor's picture in its own shape."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._born(THOMAS, 1840)

    def _hero_config(self, hero_yaml: str, size=(1600, 900)) -> None:
        from PIL import Image
        img = self.archive_root / 'photos' / 'reunion.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', size, (120, 90, 60)).save(img)
        (self.archive_root / 'fha.yaml').write_text(
            f'roots:\n  photos: photos\nroot_person: {THOMAS}\nsite:\n  home_person: {THOMAS}\n'
            f'  hero:\n{hero_yaml}', encoding='utf-8')

    def test_no_drawing_hangs_over_the_title(self):
        self._config()
        self._run()
        self.assertNotIn('curtain', self.home())
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertNotIn('home-curtain', css)

    def test_the_banner_photo_is_the_top_of_the_sheet(self):
        self._hero_config('    image: reunion.jpg\n    focus: center 30%\n')
        res = self._run()
        self.assertEqual(res['status'], 'ok', res['messages'])
        home = self.home()
        self.assertNotIn('site-hero', home)
        main = home.index('<main')
        article = home.index('<article class="home', main)
        hero = home.index('<figure class="home-hero"', main)
        # The first thing on the sheet, before the welcome.
        self.assertLess(article, hero)
        self.assertEqual(home[article:hero].count('<'), 1)
        self.assertLess(hero, home.index('<h1>'))
        figure = re.search(r'<figure class="home-hero".*?</figure>', home, re.S).group(0)
        self.assertIn('style="object-position: center 30%"', figure)
        self.assertRegex(figure, r'<img src="media/hero/[^"]+" width="1200" height="675"')

    def test_the_sheet_does_not_ride_over_a_band(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertNotIn('sheet-overlap', css)
        self.assertNotIn('.site-hero', css)
        hero = re.search(r'\n\.home-hero \{([^}]*)\}', css).group(1)
        # Edge to edge: out through the sheet's own padding, no further.
        self.assertIn('calc(-1 * var(--sheet-pad-x))', hero)
        self.assertIn('calc(-1 * var(--sheet-pad-top))', hero)
        img = re.search(r'\n\.home-hero img \{([^}]*)\}', css).group(1)
        self.assertIn('max-height: min(30vh, 20rem)', img)
        self.assertIn('min-height: 9rem', img)
        self.assertIn('object-fit: cover', img)
        main = re.search(r'\nmain \{([^}]*padding[^}]*)\}', css).group(1)
        self.assertIn('var(--sheet-pad-top) var(--sheet-pad-x)', main)

    def test_no_banner_photo_means_the_sheet_starts_with_the_welcome(self):
        self._config('  hero:\n    title: The Hartley family\n')
        self._run()
        home = self.home()
        self.assertNotIn('home-hero', home)
        self.assertNotIn('site-hero', home)

    def test_an_upright_banner_shows_whole_and_the_build_says_so(self):
        # Round 3 audit: a portrait as the banner showed as a thin strip of
        # forehead on a computer. It now shows whole, centred, and the
        # build suggests a photo wider than tall.
        self._hero_config('    image: reunion.jpg\n', size=(720, 1280))
        res = self._run()
        figure = re.search(r'<figure class="home-hero[^"]*"', self.home()).group(0)
        self.assertEqual(figure, '<figure class="home-hero is-upright"')
        self.assertEqual(sum('taller than wide' in m for m in res['messages']), 1, res['messages'])
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-hero\.is-upright img \{([^}]*)\}', css).group(1)
        self.assertIn('width: auto', rule)
        self.assertIn('margin: 0 auto', rule)
        # A photo wider than tall is not marked and draws no line.
        self._hero_config('    image: reunion.jpg\n')
        res = self._run()
        self.assertIn('<figure class="home-hero"', self.home())
        self.assertFalse(any('taller than wide' in m for m in res['messages']))

    def test_an_upright_banner_has_a_known_height(self):
        # Round 4 audit: with only a width the page jumped as the photo
        # arrived. A set height keeps the words where they are.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-hero\.is-upright img \{([^}]*)\}', css).group(1)
        self.assertRegex(rule, r'(?<![-\w])height: min\(30vh, 20rem\)')

    def test_a_small_portrait_column_uses_a_smaller_name(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-top\.portrait-small \.home-ancestor-name \{([^}]*)\}', css).group(1)
        self.assertIn('font-size: var(--text-lg)', rule)

    def test_a_focus_that_is_not_a_position_is_left_out_with_a_warning(self):
        self._hero_config('    image: reunion.jpg\n    focus: "red; background: url(x)"\n')
        res = self._run()
        self.assertNotIn('object-position', re.search(r'<figure class="home-hero".*?</figure>',
                                                      self.home(), re.S).group(0))
        self.assertTrue(any('site.hero.focus' in m for m in res['messages']), res['messages'])

    def _featured_with(self, size):
        from unittest import mock
        from PIL import Image
        pic = self.archive_root / 'portrait.jpg'
        Image.new('RGB', size, (90, 90, 90)).save(pic)
        with mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                               lambda self, pid: pic if pid == THOMAS else None), \
             mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                               lambda self, pid, page_dir: 'media/t.jpg' if pid == THOMAS else None):
            self._run()
        return re.search(r'<img class="home-ancestor-photo"[^>]*>', self.home()).group(0)

    def test_the_featured_picture_keeps_its_own_shape(self):
        self._config()
        for what, size in (('portrait', (300, 450)), ('square', (400, 400)),
                           ('landscape', (450, 300))):
            with self.subTest(what):
                img = self._featured_with(size)
                self.assertIn(f'width="{size[0]}" height="{size[1]}"', img)
                self.assertNotIn('aspect-ratio', img)

    def test_a_very_tall_or_wide_picture_is_cut_to_the_limit(self):
        self._config()
        img = self._featured_with((200, 500))
        self.assertIn('width="200" height="500"', img)
        self.assertIn('aspect-ratio: 2 / 3', img)
        img = self._featured_with((600, 200))
        self.assertIn('aspect-ratio: 3 / 2', img)

    def test_the_owner_sets_the_featured_picture_size(self):
        for setting, want in (('', 'medium'), ('    portrait_size: large\n', 'large'),
                              ('    portrait_size: small\n', 'small')):
            with self.subTest(want):
                self._config('  hero:\n    title: The Hartleys\n' + setting)
                self._run()
                self.assertIn(f'<div class="home-top is-short portrait-{want}">', self.home())
        self._config('  hero:\n    portrait_size: huge\n')
        res = self._run()
        self.assertIn('<div class="home-top is-short portrait-medium">', self.home())
        self.assertTrue(any('portrait_size' in m for m in res['messages']), res['messages'])
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        for size, rem in (('small', '11rem'), ('medium', '15rem'), ('large', '19rem')):
            self.assertRegex(css, r'\.home-top\.portrait-' + size + r' \{[^}]*--portrait-w: ' + rem)


class HomeTopBalanceTests(_Home):
    """Owner review of the 1440 shot (9 Dec): no white hole under the search
    box. His home text sits in the welcome column beside the featured
    ancestor; with little or none, the ancestor's picture is held lower."""

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._born(THOMAS, 1840)

    def _home_md(self, text: str) -> None:
        (self.archive_root / 'notes').mkdir(parents=True, exist_ok=True)
        (self.archive_root / 'notes' / 'home.md').write_text(text, encoding='utf-8')

    def welcome(self) -> str:
        home = self.home()
        start = home.index('<div class="home-welcome">')
        return home[start:home.index('<div class="home-ancestor">', start)]

    def test_the_owners_words_sit_in_the_welcome_column(self):
        self._home_md('Welcome, cousins.\n')
        self._config()
        self._run()
        welcome = self.welcome()
        self.assertIn('Welcome, cousins.', welcome)
        self.assertLess(welcome.index('home-search'), welcome.index('Welcome, cousins.'))

    def test_a_short_welcome_holds_the_picture_lower(self):
        self._home_md('Welcome, cousins.\n')
        self._config()
        self._run()
        self.assertIn('<div class="home-top is-short portrait-medium">', self.home())
        self._home_md(' '.join(['The family farmed the bottom land for three generations.'] * 8) + '\n')
        self._run()
        self.assertIn('<div class="home-top portrait-medium">', self.home())
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-top\.is-short \.home-ancestor-photo \{([^}]*)\}', css).group(1)
        # A known height, so nothing moves when the picture arrives, scaled
        # with the owner's size; the width follows the picture's shape.
        self.assertRegex(rule, r'(?<![-\w])height: min\(var\(--short-h\)')
        self.assertNotIn('max-height', rule)
        self.assertIn('width: auto', rule)
        for size, rem in (('small', '12rem'), ('medium', '15rem'), ('large', '18rem')):
            self.assertRegex(css, r'\.home-top\.portrait-' + size + r' \{[^}]*--short-h: ' + rem)
        # Beside a short welcome the column narrows to the picture's drawn
        # width (never under 11rem), so large is never smaller than small
        # and no empty space sits beside it.
        cols = re.search(r'\.home-top\.is-short \{([^}]*)\}', css).group(1)
        self.assertIn('calc(var(--short-h) * var(--portrait-ratio, 0.8))', cols)
        self.assertIn('max(11rem,', cols)

    def test_a_short_row_knows_the_pictures_shape(self):
        from unittest import mock
        from PIL import Image
        pic = self.archive_root / 'portrait.jpg'
        Image.new('RGB', (300, 450), (90, 90, 90)).save(pic)
        self._config('  hero:\n    portrait_size: large\n')
        with mock.patch.object(site._SiteBuilder, '_profile_photo_file',
                               lambda self, pid: pic if pid == THOMAS else None), \
             mock.patch.object(site._SiteBuilder, '_profile_photo_href',
                               lambda self, pid, page_dir: 'media/t.jpg' if pid == THOMAS else None):
            self._run()
        self.assertIn('<div class="home-top is-short portrait-large" style="--portrait-ratio: 0.667">',
                      self.home())


class HomeDeltaTests(_Home):
    """The delta audit (9 Dec): four family cards with no picture differ,
    the name boxes show their words, four periods fit a phone, no blank
    under the story card, and a photo in the owner's words stays modest."""

    CSS = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')

    def test_a_stand_in_steps_on_past_the_ones_taken(self):
        first = site.story_standin('Hartley')
        second = site.story_standin('Hartley', {first})
        third = site.story_standin('Hartley', {first, second})
        self.assertEqual(len({first, second, third}), 3)
        # Once every drawing is in use, the name's own comes back.
        self.assertEqual(site.story_standin('Hartley', set(site._STORY_STANDINS)), first)

    def test_family_cards_without_pictures_get_different_drawings(self):
        for n, surname in enumerate(('Hartley', 'Bradford', 'Cole')):
            pid = f'p-{"abc"[n] * 10}'
            self._seed_person(pid, f'Ann {surname}', surname=surname)
            self._born(pid, 1850 + n)
        self._config(root='p-aaaaaaaaaa')
        self._run()
        lines = re.search(r'<ul class="pcards home-lines".*?</ul>', self.home(), re.S).group(0)
        drawn = re.findall(r'assets/placeholders/(story-[a-z]+)\.svg', lines)
        self.assertEqual(len(drawn), 3)
        self.assertEqual(len(set(drawn)), 3, drawn)

    def test_the_name_boxes_say_short_words_and_take_the_width(self):
        template = (ROOT / 'tools' / 'templates' / 'index.html').read_text(encoding='utf-8')
        self.assertIn("'A name'", template)
        self.assertIn("'Another name'", template)
        self.assertRegex(self.CSS, r'\.home-family-pick \.ctl-picker \{ flex: 1 1 100%;')

    def test_four_periods_share_a_line_on_a_phone(self):
        self.assertRegex(self.CSS, r'@media \(max-width: 40rem\) \{ \.home-way-time \.period-bar li '
                                   r'\{ min-width: calc\(25% - 1px\); \} \}')

    def test_the_newspaper_stories_sit_under_the_story_card(self):
        rule = re.search(r'\n\.home-stories \{([^}]*)\}', self.CSS).group(1)
        self.assertIn('grid-template-columns: minmax(0, 1fr);', rule)

    def test_a_photo_in_the_owners_words_stands_beside_them(self):
        rule = re.search(r'\n\.home-intro figure\.embed \{([^}]*)\}', self.CSS).group(1)
        self.assertIn('float: right', rule)
        self.assertIn('width: min(50%, 22rem)', rule)
        home_md = (ROOT / 'example-archive' / 'notes' / 'home.md').read_text(encoding='utf-8')
        self.assertNotIn('above', home_md)
        self.assertFalse(home_md.lstrip().startswith('#'))


class FeaturedOpeningTests(_Home):
    def test_a_first_line_in_capitals_or_the_title_is_skipped(self):
        self._seed_person(THOMAS, 'Thomas Hartley', surname='Hartley')
        self._config()
        for n, first in enumerate(('HOME FROM THE MARSH CREEK.', 'Hunters return')):
            with self.subTest(first):
                sid = f's-11111111{n}1'
                self._article(sid, 'Hunters return', f'{first}\n{LONG_TEXT}', date=f'188{n}')
                self._run()
                data = {a['title'] + a['date']: a for a in (self.featured_data() or [])}
                opening = re.search(r'<p class="featured-opening" data-f="opening">(.*?)</p>',
                                    self.home(), re.S).group(1)
                if data:
                    opening = data[f'Hunters return188{n}']['opening']
                self.assertTrue(opening.startswith('The hunting party'), opening)


@unittest.skipUnless(HAS_NODE, 'node is not installed')
class HomeScriptTests(unittest.TestCase):
    """vendor/fha-home.js: a random pick, and "Show another" never repeats."""

    def _run(self, script: str):
        r = subprocess.run(['node', '-e', 'const H = require(process.argv[1]);' + script,
                            str(HOME_JS)], capture_output=True, text=True, encoding='utf-8')
        if r.returncode != 0:
            raise AssertionError(r.stderr)
        return json.loads(r.stdout)

    def test_pick_stays_in_range_and_avoids_the_current_one(self):
        out = self._run(
            'const rs = [0, 0.5, 0.999999, 1];'
            'console.log(JSON.stringify({'
            ' any: rs.map(x => H.pick(3, -1, () => x)),'
            ' avoid: rs.map(x => H.pick(3, Math.min(2, Math.floor(x * 3)), () => x)),'
            ' one: H.pick(1, 0, () => 0.7), none: H.pick(0, -1)}));')
        self.assertEqual(out['any'], [0, 1, 2, 2])
        self.assertEqual(out['avoid'], [1, 2, 0, 0])
        self.assertEqual(out['one'], 0)
        self.assertEqual(out['none'], -1)

    def test_words_reads_as_the_page_does(self):
        out = self._run('console.log(JSON.stringify([H.words(1), H.words(1820)]));')
        self.assertEqual(out, ['1 word', '1,820 words'])


    def test_the_pickers_say_why_they_cannot_help(self):
        out = self._run('console.log(JSON.stringify(['
                        ' H.familyNote("p-1", "p-1", false, false),'
                        ' H.familyNote("p-1", "", true, false),'
                        ' H.familyNote("p-1", "p-2", false, false)]));')
        self.assertEqual(out, ['Pick two different people', 'No one by that name', ''])


    # - the family calendar's week (TOOLING 12, "This week in the family") -

    @staticmethod
    def _rec(md, kind='birth', year=1850, direct=0, who='Ada'):
        """A test event: one person of its own, in or out of the direct line."""
        return [md, kind, year, direct, who]

    def _week(self, today, recs):
        """The ordered `md` and `who` of what the panel would show on `today`."""
        people = [[r[4], f'persons/{n}.html', r[3]] for n, r in enumerate(recs)]
        events = [[r[0], r[1], r[2], [n]] for n, r in enumerate(recs)]
        return self._run(
            f'const t = new Date({today[0]}, {today[1] - 1}, {today[2]});'
            f'const r = H.calendarWeek({json.dumps({"people": people, "events": events})}, t);'
            f'const people = {json.dumps(people)};'
            'console.log(JSON.stringify(r.map(x => x.event[0] + " " + people[x.event[3][0]][0]'
            ' + (x.today ? " (today)" : ""))));')

    def test_the_week_runs_from_three_days_before_to_seven_days_after_today(self):
        recs = [self._rec(f'06-{d:02d}', who=f'd{d}') for d in range(8, 26)]
        got = self._week((2026, 6, 15), recs)
        # 12 to 22 June is the window; the cap of 8 keeps the nearest to today
        # (15th), shown in calendar order.
        self.assertEqual(got, [f'06-{d:02d} d{d}' + (' (today)' if d == 15 else '')
                               for d in range(12, 20)])
        self.assertEqual(self._week((2026, 6, 15), [self._rec('06-11'), self._rec('06-23')]), [])

    def test_a_week_that_crosses_a_month_end_reads_in_calendar_order(self):
        recs = [self._rec('07-02', who='b'), self._rec('06-29', who='a'),
                self._rec('06-27', who='early'), self._rec('07-07', who='late'),
                self._rec('07-08', who='after')]
        self.assertEqual(self._week((2026, 6, 30), recs),
                         ['06-27 early', '06-29 a', '07-02 b', '07-07 late'])

    def test_a_week_that_crosses_the_new_year_reads_december_before_january(self):
        recs = [self._rec('01-03', who='jan'), self._rec('12-30', who='dec'),
                self._rec('12-28', who='before'), self._rec('01-08', who='later')]
        self.assertEqual(self._week((2026, 12, 31), recs),
                         ['12-28 before', '12-30 dec', '01-03 jan'])
        # Early January looks back into December.
        self.assertEqual(self._week((2027, 1, 2), recs), ['12-30 dec', '01-03 jan', '01-08 later'])

    def test_29_february_counts_as_the_28th_in_a_year_without_one(self):
        recs = [self._rec('02-29', who='leapday')]
        self.assertEqual(self._week((2027, 2, 27), recs), ['02-29 leapday'])
        self.assertEqual(self._week((2027, 3, 4), recs), [])   # past the 28th, gone
        self.assertEqual(self._week((2028, 2, 27), recs), ['02-29 leapday'])
        self.assertEqual(self._week((2028, 3, 4), recs), [])

    def test_the_rows_are_shown_in_calendar_order_then_year_then_name(self):
        recs = [self._rec('06-14', who='plain-early'),
                self._rec('06-20', direct=1, who='line-late'),
                self._rec('06-16', direct=1, year=1900, who='line-b'),
                self._rec('06-16', direct=1, year=1850, who='line-z'),
                self._rec('06-16', direct=1, year=1850, who='line-a')]
        self.assertEqual(self._week((2026, 6, 15), recs),
                         ['06-14 plain-early', '06-16 line-a', '06-16 line-z', '06-16 line-b',
                          '06-20 line-late'])

    def test_todays_events_come_first_then_the_direct_line_then_the_nearest(self):
        # Seven fit besides the two of today: the cap picks by that rule
        # (today, direct line, nearness), and the page then shows them by date.
        recs = [self._rec('06-15', who='today-a'), self._rec('06-15', who='today-b')]
        recs += [self._rec(f'06-{d}', direct=1, who=f'line{d}') for d in (17, 18, 19, 20, 21, 22)]
        recs += [self._rec('06-16', who='near'), self._rec('06-12', who='far')]
        got = self._week((2026, 6, 15), recs)
        self.assertEqual(len(got), 8)
        self.assertEqual(got[:2], ['06-15 today-a (today)', '06-15 today-b (today)'])
        self.assertIn('06-22 line22', got)          # the direct line outranks nearness
        self.assertNotIn('06-16 near', got)
        self.assertNotIn('06-12 far', got)

    def test_eight_direct_line_events_later_in_the_week_do_not_push_out_todays(self):
        recs = [self._rec('06-15', who='today')]
        recs += [self._rec(f'06-{d}', direct=1, who=f'line{d}') for d in range(16, 24)][:7]
        recs += [self._rec('06-22', direct=1, who='line-extra'), self._rec('06-21', direct=1, who='x')]
        got = self._week((2026, 6, 15), recs)
        self.assertEqual(len(got), 8)
        self.assertIn('06-15 today (today)', got)

    def test_more_than_eight_events_today_are_cut_to_eight(self):
        recs = [self._rec('06-15', who=f't{n}') for n in range(10)]
        recs.append(self._rec('06-22', direct=1, who='line'))
        got = self._week((2026, 6, 15), recs)
        self.assertEqual(len(got), 8)
        self.assertTrue(all(g.endswith('(today)') for g in got), got)

    def test_nothing_in_the_window_is_an_empty_list(self):
        self.assertEqual(self._week((2026, 6, 15), [self._rec('01-01')]), [])
        self.assertEqual(self._week((2026, 6, 15), []), [])

    def test_a_line_reads_date_year_kind_and_people(self):
        out = self._run('console.log(JSON.stringify(['
                        ' H.calendarDate("06-04", 1850), H.CALENDAR_WORDS.death]));')
        self.assertEqual(out, ['4 June 1850', 'Died'])


if __name__ == '__main__':
    unittest.main()
