"""
test_site_source_files.py - a record's own files are on its page, not in a list.

A relative who opens a tax list, a wedding film or a typed letter should meet
the record at the top of its page, where a picture's scan would be, and not
hunt for it in a list of working files (TOOLING §12, "A record's files on its
page"). Only the workbench, where the owner works with the files, lists them.

What each page may show comes from TOOLING §12 and SPEC §19 and §21: the
family site never carries an original, so it shows a PDF by a picture of its
first page, a Word document or a spreadsheet is reached from the owner's own
copies alone, and no name of a
file the family site leaves out is on it anywhere.

The picture of a PDF's first page needs the optional package pypdfium2. The
tests that make a real one are skipped without it; the others stand in for it.
"""

import argparse
import contextlib
import io
import re
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod                     # noqa: E402
import site_noop                              # noqa: E402
import site_pdf                               # noqa: E402
import test_site_recordings as tr             # noqa: E402
from _lib import load_fha_yaml                # noqa: E402
from site_equivalence import assert_site_matches_full_build  # noqa: E402

site = tr.site
SID = tr.SID
FOLDER = 'documents/letter/hartley-letter'


def small_pdf(width: int = 300, height: int = 400, *, encrypt: bool = False,
              filled: bool = False) -> bytes:
    """A one-page PDF with a dark block on it, written by hand so the tests
    need no PDF package. `filled` adds a form with one filled-in box, whose
    look is a dark block to the right of the other."""
    draw = b'0 0 0 rg 40 40 100 200 re f'
    objects = [b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
               b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 %d %d]/Contents 4 0 R>>' % (width, height),
               b'<</Length %d>>stream\n%s\nendstream' % (len(draw), draw)]
    if filled:
        objects[0] = b'<</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[5 0 R]>>>>'
        objects[2] = objects[2][:-2] + b'/Annots[5 0 R]>>'
        look = b'/Tx BMC 0 0 0 rg 0 0 80 100 re f EMC'
        objects += [b'<</Type/Annot/Subtype/Widget/FT/Tx/T(name)/V(Margaret)/F 4/P 3 0 R'
                    b'/Rect[200 40 280 140]/DA(/Helv 12 Tf 0 g)/AP<</N 6 0 R>>>>',
                    b'<</Type/XObject/Subtype/Form/BBox[0 0 80 100]/Length %d>>stream\n%s\nendstream'
                    % (len(look), look)]
    if encrypt:
        # A user password nobody was told: every key check fails.
        objects.append(b'<</Filter/Standard/V 1/R 2/P -4/O<%s>/U<%s>>>' % (b'11' * 32, b'22' * 32))
    out, at = b'%PDF-1.4\n', []
    for n, body in enumerate(objects, 1):
        at.append(len(out))
        out += b'%d 0 obj%s endobj\n' % (n, body)
    start = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    out += b''.join(b'%010d 00000 n \n' % a for a in at)
    out += b'trailer<</Size %d/Root 1 0 R%s>>\nstartxref\n%d\n%%%%EOF\n' % (
        len(objects) + 1, b'/Encrypt 5 0 R/ID[<00><00>]' if encrypt else b'', start)
    return out


def a_page(src, max_px):
    """Stands in for pypdfium2: a plain page, `max_px` tall."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (max_px * 3 // 4, max_px), (240, 240, 240)).save(buf, format='JPEG')
    return buf.getvalue()


class _Files(tr._Base):
    """An archive of one letter, whose files each test gives."""

    def doc(self, name: str, data: bytes = b'words') -> str:
        path = self.root / FOLDER / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f'{FOLDER}/{name}'

    def picture(self, name: str) -> str:
        from PIL import Image
        path = self.root / FOLDER / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (300, 400), (200, 190, 170)).save(path)
        return f'{FOLDER}/{name}'

    def letter(self, *files, **kw):
        """`files`: (path, role or None), in record order."""
        kw.setdefault('claims', [{'id': 'c-aaaaaaaa01', 'persons': [tr.GRANDPA]}])
        self.source(files=[(rel, None, role) if role else (rel, None) for rel, role in files],
                    source_type='letter', **kw)

    def workbench(self) -> str:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            res = site.run_site(self.root, self.out, linked=True, workbench=True)
        self.assertEqual(res['status'], 'ok', res['messages'])
        return self.page()

    def save_pictures(self, make=a_page) -> dict:
        """`fha site pictures`, with `make` for the PDF package (None: the
        real one)."""
        stand_in = [] if make is None else [
            mock.patch.object(site_pdf, 'works', lambda: True),
            mock.patch.object(site_pdf, 'first_page', make)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.ExitStack() as stack:
            for patch in stand_in:
                stack.enter_context(patch)
            stack.enter_context(mock.patch.object(site, '_DERIVATIVE_SETTLE_SECONDS', -100))
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            return site.run_pictures(self.root)

    @staticmethod
    def at_the_top(html: str) -> str:
        """The record's place, before the facts and the citation."""
        if 'class="source-record"' not in html:
            return ''
        return html[html.index('class="source-record"'):html.index('class="source-about"')]

    @staticmethod
    def by_the_citation(html: str) -> str:
        found = re.search(r'<ul class="record-links">(.*?)</ul>', html, re.S)
        return found.group(1) if found else ''

    @staticmethod
    def links(part: str) -> list[tuple[str, str]]:
        """(the file's name, the link's words) of each plain link."""
        return [(unquote(href).split('/')[-1], ' '.join(re.sub(r'<[^>]+>', ' ', words).split()))
                for href, words in re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', part, re.S)]


class NoFilesListTests(_Files):
    def _one_of_each(self):
        self.letter((self.picture(f'scan_{SID}.jpg'), 'page-1'), (self.doc(f'deed_{SID}.pdf'), None),
                    (self.doc(f'typed_{SID}.docx'), None), (self.doc(f'page_{SID}.html'), 'webpage'),
                    (self.doc(f'data_{SID}.json', b'{}'), 'site-data'))

    def test_the_family_site_and_the_preview_have_no_files_section(self):
        self._one_of_each()
        for linked in (False, True):
            self.build(linked=linked)
            html = self.page()
            self.assertNotIn('id="files"', html, linked)
            self.assertNotIn('>Files</h2>', html, linked)
            self.assertNotIn('#files', html, linked)

    def test_the_workbench_lists_every_file(self):
        self._one_of_each()
        html = self.workbench()
        files = html[html.index('id="files"'):]
        for name in ('scan', 'deed', 'typed', 'page', 'data'):
            self.assertIn(f'{name}_{SID}.', files)

    def test_hiding_the_section_is_still_a_name_the_tools_know(self):
        # A record that already says `hide: [files]` must not start warning.
        self.letter((self.doc(f'deed_{SID}.pdf'), None), extra='site:\n  hide: [files]\n')
        self.assertFalse([m for m in self.build(linked=True)['messages'] if 'hide' in m])


class FamilySiteTests(_Files):
    def test_an_original_never_goes_on_it_and_is_never_named(self):
        self.letter((self.doc(f'uncle-deed_{SID}.pdf', small_pdf()), None),
                    (self.doc(f'uncle-typed_{SID}.docx'), None))
        self.save_pictures()
        self.build()
        self.assertEqual([Path(m).suffix for m in self.media()], ['.jpg'])
        self.assertNotIn('uncle-', self.all_output())
        self.assertNotIn('Open the PDF', self.page())
        self.assertNotIn('site-derivatives', self.all_output())

    def test_a_recording_kept_home_is_not_mentioned(self):
        self.source(recording_ok=None)
        self.build()
        self.assertNotIn('kept in the archive', self.page())
        self.assertNotIn('<audio', self.page())


class FamilySiteFirstPageTests(_Files):
    """A certificate kept as a PDF is seen on the family site as a scan is:
    a picture of its first page. The PDF itself stays home."""

    def _cover(self) -> re.Match | None:
        return re.search(r'<a href="([^"]*)"[^>]*><img src="([^"]*)" width="900" height="1200" '
                         r'alt="First page of [^"]*"> <span>([^<]*)</span>', self.at_the_top(self.page()))

    def _drawing(self, make=a_page, works=True):
        stack = contextlib.ExitStack()
        for patch in (mock.patch.object(site_pdf, 'works', lambda: works),
                      mock.patch.object(site_pdf, 'installed', lambda: works),
                      mock.patch.object(site_pdf, 'first_page', make),
                      mock.patch.object(site, '_DERIVATIVE_SETTLE_SECONDS', -100)):
            stack.enter_context(patch)
        return stack

    def _quick(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            return site.run_site(self.root, self.out, linked=False, changed=True)

    def test_a_build_with_no_saved_picture_draws_it_and_links_the_picture(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        with self._drawing():
            self.build()
        m = self._cover()
        self.assertIsNotNone(m, self.at_the_top(self.page()))
        self.assertEqual((m.group(1), m.group(3)), (m.group(2), 'See the first page larger'))
        self.assertTrue((self.out / 'sources' / m.group(2)).resolve().is_file())
        self.assertNotIn('.pdf', self.all_output().lower())

    def test_several_are_told_apart(self):
        self.letter((self.doc(f'b_{SID}.pdf'), 'part-1'), (self.doc(f'a_{SID}.pdf'), 'part-2'))
        with self._drawing():
            self.build()
        self.assertEqual([w for _f, w in self.links(self.at_the_top(self.page()))],
                         ['See the first page larger: Part 1', 'See the first page larger: Part 2'])
        self.letter((self.doc(f'b_{SID}.pdf'), None), (self.doc(f'a_{SID}.pdf'), None))
        with self._drawing():
            self.build()
        self.assertEqual([w for _f, w in self.links(self.at_the_top(self.page()))],
                         ['See the first page of PDF 1 larger', 'See the first page of PDF 2 larger'])

    def test_one_held_back_as_a_scan_would_be_is_not_shown(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        with self._drawing(), mock.patch.object(site._SiteBuilder, '_source_file_withheld',
                                                lambda *_a: True):
            self.build()
        self.assertEqual(self.media(), [])
        self.assertNotIn('First page of', self.page())

    def test_one_that_cannot_be_drawn_leaves_no_word_on_the_page(self):
        self.letter((self.doc(f'deed_{SID}.pdf', b'not a PDF'), None))
        with self._drawing(lambda *_a: None):
            res = self.build()
        self.assertEqual(self.media(), [])
        self.assertNotIn('PDF', self.page())
        self.assertEqual(len([m for m in res['messages'] if 'the first page of' in m]), 1, res['messages'])

    def test_the_words_of_a_recording_kept_home_stay_home_with_it(self):
        files = [(self.recording(f'{FOLDER}/talk_{SID}.m4a'), None), (self.doc(f'typed_{SID}.pdf', small_pdf()), None, 'transcript'),
                 (self.doc(f'more_{SID}.pdf', small_pdf()), None),
                 (self.picture(f'typed_{SID}.jpg'), None, 'transcript')]
        for ok, pictures in ((None, 0), (True, 3)):
            self.source(files=files, recording_ok=ok)
            with self._drawing():
                self.build()
            self.assertEqual(len([m for m in self.media() if m.parent.name == SID and m.suffix == '.jpg']),
                             pictures, ok)
            self.assertEqual('First page of' in self.page(), bool(pictures), ok)

    def test_a_busy_minute_costs_a_pdf_one_try_not_its_picture(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        tried = []

        def slow(*a):
            tried.append(a)
            raise site_pdf.TooSlow
        with self._drawing(slow):
            self.build()
        self.assertEqual(len(tried), 1)
        with self._drawing():
            self.build()
        self.assertIsNotNone(self._cover())

    def test_a_quick_build_still_names_one_that_cannot_be_drawn(self):
        self.letter((self.doc(f'deed_{SID}.pdf', b'not a PDF'), None))
        with self._drawing(lambda *_a: None):
            self.build()
            self.source(tr.SID2, files=[], claims=[{'id': 'c-bbbbbbbb01', 'persons': [tr.GRANDPA]}])
            res = self._quick()
        self.assertEqual(len([m for m in res['messages'] if 'the first page of' in m]), 1, res['messages'])

    def test_one_saved_a_moment_ago_is_shown_at_once(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        with self._drawing(), mock.patch.object(site, '_DERIVATIVE_SETTLE_SECONDS', 3600):
            self.build()
        self.assertIsNotNone(self._cover())

    def test_a_picture_that_cannot_be_kept_for_next_time_is_still_shown(self):
        # Two, so the second is drawn after the first could not be saved.
        self.letter((self.doc(f'a_{SID}.pdf', small_pdf()), None), (self.doc(f'b_{SID}.pdf', small_pdf()), None))

        def full_disk(*_a):
            raise OSError('No space left on device')
        with self._drawing(), mock.patch.object(site._DerivativeCache, '_write_atomic', full_disk):
            self.build()
        self.assertEqual(self.at_the_top(self.page()).count('First page of'), 2)

    def test_a_quick_build_draws_a_new_one_and_a_changed_one(self):
        self.letter((self.doc(f'typed_{SID}.docx'), None))
        with self._drawing():
            self.build()
            self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
            self._quick()
            self.assertIsNotNone(self._cover())
            assert_site_matches_full_build(self, site, self.root, self.out, linked=False)
        before = [(self.out / 'sources' / self._cover().group(2)).resolve().read_bytes()]
        self.doc(f'deed_{SID}.pdf', small_pdf(400, 300))
        with self._drawing(lambda src, px: a_page(src, px // 2)):
            self._quick()
            after = re.search(r'<img src="([^"]*)" width="450"', self.at_the_top(self.page()))
            self.assertIsNotNone(after, self.at_the_top(self.page()))
            self.assertNotEqual((self.out / 'sources' / after.group(1)).resolve().read_bytes(), before[0])
            assert_site_matches_full_build(self, site, self.root, self.out, linked=False)

    def test_the_package_put_in_later_shows_them_after_the_pictures_are_saved(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        with self._drawing(works=False):
            self.build()
        self.assertIsNone(self._cover())
        self.save_pictures()
        with self._drawing():
            self._quick()
            self.assertIsNotNone(self._cover())
            assert_site_matches_full_build(self, site, self.root, self.out, linked=False)


class PdfTests(_Files):
    def test_a_pdf_with_no_picture_yet_is_a_plain_link_at_the_top(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        for html in (self.build(linked=True) and self.page(), self.workbench()):
            top = self.at_the_top(html)
            self.assertEqual(self.links(top), [(f'deed_{SID}.pdf', 'Open the PDF')])
            self.assertNotIn('<img', top)

    def test_its_first_page_is_a_picture_that_opens_the_pdf(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        self.save_pictures()
        self.build(linked=True)
        top = self.at_the_top(self.page())
        m = re.search(r'<a href="([^"]*)"[^>]*><img src="([^"]*)" width="900" height="1200" '
                      r'alt="First page of Interview with Walter Hartley, 1998"', top)
        self.assertIsNotNone(m, top)
        self.assertTrue(m.group(1).endswith(f'deed_{SID}.pdf'))
        self.assertTrue((self.out / 'sources' / m.group(2)).resolve().is_file())

    def test_several_pdfs_each_have_a_place_in_record_order(self):
        self.letter((self.doc(f'b_{SID}.pdf'), 'part-1'), (self.doc(f'a_{SID}.pdf'), 'part-2'))
        self.build(linked=True)
        self.assertEqual(self.links(self.at_the_top(self.page())),
                         [(f'b_{SID}.pdf', 'Open the PDF: Part 1'), (f'a_{SID}.pdf', 'Open the PDF: Part 2')])
        self.letter((self.doc(f'b_{SID}.pdf'), None), (self.doc(f'a_{SID}.pdf'), None))
        self.build(linked=True)
        self.assertEqual([w for _f, w in self.links(self.at_the_top(self.page()))],
                         ['Open PDF 1', 'Open PDF 2'])

    def test_pictures_come_first_and_the_pdf_after_them(self):
        self.letter((self.doc(f'deed_{SID}.pdf'), None), (self.picture(f'scan_{SID}.jpg'), 'page-1'))
        self.build(linked=True)
        top = self.at_the_top(self.page())
        self.assertLess(top.index('data-viewer-stage'), top.index('Open the PDF'))

    def test_a_pdf_that_is_gone_makes_no_dead_link(self):
        self.letter((self.doc(f'deed_{SID}.pdf'), None))
        (self.root / FOLDER / f'deed_{SID}.pdf').unlink()
        self.build(linked=True)
        self.assertNotIn('Open the PDF', self.page())

    def test_a_pdf_no_picture_can_be_made_of_keeps_its_link_and_is_not_tried_again(self):
        self.letter((self.doc(f'deed_{SID}.pdf', b'not a PDF'), None))
        tried = []
        with mock.patch.object(site_pdf, 'installed', lambda: True):
            for _ in range(2):
                self.assertEqual(self.save_pictures(lambda *a: tried.append(a))['status'], 'ok')
            res = self.build(linked=True)
        self.assertEqual(len(tried), 1)
        self.assertEqual([w for _f, w in self.links(self.at_the_top(self.page()))], ['Open the PDF'])
        self.assertFalse([m for m in res['messages'] if 'fha site pictures' in m], res['messages'])


class NotDrawnTests(_Files):
    """A PDF whose first page could not be drawn: what passes is tried
    again, what does not is named, so the owner knows which file to look at."""

    def setUp(self):
        super().setUp()
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        self.tried = 0

    def _pass(self, trouble=None) -> dict:
        def make(src, max_px):
            self.tried += 1
            if trouble is not None:
                raise trouble
            return a_page(src, max_px)
        return self.save_pictures(make)

    def test_a_helper_that_could_not_start_is_never_held_against_the_pdf(self):
        for _ in range(3):
            pdfs = self._pass(OSError('not enough memory'))['pdfs']
            self.assertEqual((pdfs.failed, pdfs.later), (0, 1))
        self.assertEqual(self._pass()['pdfs'].made, 1)

    def test_a_slow_pdf_gets_one_more_try_and_then_no_more(self):
        self.assertEqual(self._pass(site_pdf.TooSlow())['pdfs'].later, 1)
        # Building the family site tidies the saved pictures; the note of the
        # first try must live through it.
        self.build()
        self.assertEqual(self._pass(site_pdf.TooSlow())['pdfs'].failed, 1)
        self.assertEqual(self._pass()['pdfs'].failed, 1)
        self.assertEqual(self.tried, 2)

    def test_a_slow_pdf_that_is_drawn_the_second_time_has_its_picture(self):
        self._pass(site_pdf.TooSlow())
        self.assertEqual(self._pass()['pdfs'].made, 1)
        self.assertEqual([p.suffix for p in (self.root / '.cache/site-derivatives').iterdir()
                          if p.suffix in ('.slow', '.failed')], [])

    def _command(self, make) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(site_pdf, 'works', lambda: True), \
                mock.patch.object(site_pdf, 'first_page', make), \
                mock.patch.object(site, '_DERIVATIVE_SETTLE_SECONDS', -100):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            site._cmd_site_pictures(argparse.Namespace(root=str(self.root), step='pictures', quiet=True))
        return out.getvalue()

    def test_the_command_names_the_pdf_each_time_by_its_place_in_the_archive(self):
        for _ in range(2):
            said = self._command(lambda *a: None)
            self.assertIn(f'the first page of {FOLDER}/deed_{SID}.pdf', said)
            self.assertNotIn(str(self.root), said)

    def test_the_command_says_when_one_is_left_for_next_time(self):
        def slow(*_a):
            raise site_pdf.TooSlow
        self.assertIn('1 left for the next run', self._command(slow))

    def test_both_sites_built_together_name_it_and_show_that_work_goes_on(self):
        seen = []

        class Watcher(type(site.site_status.NO_STATUS)):
            def detail(self, text):
                seen.append(text)

            def expect(self, key, count):
                seen.append((key, count))

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(site.site_status, 'NO_STATUS', Watcher()), \
                mock.patch.object(site_pdf, 'works', lambda: True), \
                mock.patch.object(site_pdf, 'first_page', lambda *a: None), \
                mock.patch.object(site, '_DERIVATIVE_SETTLE_SECONDS', -100):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            res = site.run_both(self.root, *(self.root / 'generated' / n for n in ('site', 'site-linked')))
        self.assertIn('first pages of PDFs', seen)
        self.assertIn(('pictures', 1), seen)
        self.assertIn(f'the first page of {FOLDER}/deed_{SID}.pdf', '\n'.join(res['shared']['messages']))


class LinkToAnOddNameTests(_Files):
    def test_a_name_with_a_hash_or_a_percent_sign_still_opens(self):
        name = f'Sons#1 100%25_{SID}.pdf'
        self.letter((self.doc(name, small_pdf()), None))
        self.build(linked=True)
        href, = re.findall(r'<a href="([^"]*)"', self.at_the_top(self.page()))
        self.assertNotIn('#', href)
        self.assertTrue((self.out / 'sources' / unquote(href)).resolve().is_file(), href)


class InstalledLaterTests(_Files):
    """The package put in after the preview was built: the pages do not stay
    as they were without a word."""

    def setUp(self):
        super().setUp()
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))

    def _quick(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return site.run_site(self.root, self.out, linked=True, changed=True)

    def test_without_the_package_the_build_says_nothing(self):
        with mock.patch.object(site_pdf, 'installed', lambda: False):
            res = self.build(linked=True)
        self.assertFalse([m for m in res['messages'] if 'PDF' in m], res['messages'])

    def test_a_quick_build_after_it_says_what_to_run(self):
        with mock.patch.object(site_pdf, 'installed', lambda: False):
            self.build(linked=True)
        with mock.patch.object(site_pdf, 'installed', lambda: True):
            said = [m for m in self._quick()['messages'] if 'PDF' in m]
        self.assertEqual(len(said), 1, said)
        self.assertIn('`fha site pictures`', said[0])

    def test_the_package_is_one_of_the_things_nothing_changed_compares(self):
        self.assertIn('pypdfium2', site_noop.library_versions())

    def test_once_the_pictures_are_saved_a_quick_build_shows_them(self):
        self.build(linked=True)
        self.save_pictures()
        self._quick()
        self.assertIn('site-derivatives', self.at_the_top(self.page()))
        assert_site_matches_full_build(self, site, self.root, self.out, linked=True)


class BothSitesTests(_Files):
    def test_both_built_together_are_each_as_built_alone(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None), (self.doc(f'typed_{SID}.docx'), None))
        self.source(tr.SID2, files=[(self.doc(f'notes_{tr.SID2}.docx'), None)], source_type='letter',
                    claims=[{'id': 'c-bbbbbbbb01', 'persons': [tr.GRANDPA]}])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(site_pdf, 'works', lambda: True), \
                mock.patch.object(site_pdf, 'first_page', a_page), \
                mock.patch.object(site, '_DERIVATIVE_SETTLE_SECONDS', -100):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            site.run_both(self.root, *(self.root / 'generated' / n for n in ('site', 'site-linked')))
        shared, linked = (self.root / 'generated' / n for n in ('site', 'site-linked'))
        self.assertIn('site-derivatives', (linked / 'sources' / f'{SID}.html').read_text(encoding='utf-8'))
        for name in (f'{SID}.html', f'{tr.SID2}.html'):
            page = (shared / 'sources' / name).read_text(encoding='utf-8')
            self.assertNotRegex(page, r'deed_|typed_|notes_|record-links|site-derivatives')
        assert_site_matches_full_build(self, site, self.root, linked, linked=True)
        assert_site_matches_full_build(self, site, self.root, shared, linked=False)


class VideoTests(_Files):
    def _film(self, suffix='.mp4', **kw):
        self.source(files=[(self.recording(f'documents/interviews/film_{SID}{suffix}'), None)], **kw)

    def test_a_video_plays_at_the_top_with_a_plain_link_beneath(self):
        self._film()
        self.build(linked=True)
        top = self.at_the_top(self.page())
        self.assertRegex(top, r'<video controls preload="metadata"[^>]*>')
        self.assertIn((f'film_{SID}.mp4', 'Open the video'), self.links(top.split('</video>', 1)[1]))

    def test_it_plays_beside_a_sound_recording_of_the_same_event(self):
        self.source(files=[(self.recording(f'documents/interviews/tape_{SID}.m4a'), None),
                           (self.recording(f'documents/interviews/film_{SID}.mov'), None)])
        for linked in (True, False):
            self.build(linked=linked)
            top = self.at_the_top(self.page())
            self.assertIn('<video ', top)
            self.assertIn('<audio id="rec-1"', top)
            # The recording is still the one the facts play from.
            self.assertNotIn('rec-2', top)

    def test_a_kind_no_browser_plays_is_a_link_and_no_dead_player(self):
        for suffix, words in (('.avi', 'Open the video'), ('.wma', 'Open the recording')):
            self._film(suffix)
            self.build(linked=True)
            top = self.at_the_top(self.page())
            self.assertNotRegex(top, r'<(video|audio)\b')
            self.assertEqual(self.links(top), [(f'film_{SID}{suffix}', words)])

    def test_the_family_site_plays_a_stripped_copy_only_when_the_rule_allows(self):
        self._film()
        self.build()
        copy, = self.media()
        self.assertEqual(copy.read_bytes(), tr.STRIPPED)
        self.assertIn(f'src="../media/{SID}/{copy.name}"', self.at_the_top(self.page()))
        self.assertNotIn('film_', self.all_output())
        self._film(recording_ok=None)
        self.build()
        self.assertEqual(self.media(), [])
        self.assertNotIn('<video', self.page())
        self.assertNotIn('film_', self.all_output())


class LinksByTheCitationTests(_Files):
    def shown(self, *files, **kw) -> list[tuple[str, str]]:
        self.letter(*files, **kw)
        self.build(linked=True)
        return self.links(self.by_the_citation(self.page()))

    def test_a_document_or_a_spreadsheet_is_a_plain_link(self):
        self.assertEqual(
            self.shown((self.doc(f'typed_{SID}.docx'), None), (self.doc(f'taxes_{SID}.xlsx'), None),
                       (self.doc(f'will_{SID}.docx'), 'will'), (self.doc(f'odd_{SID}.wpd'), None)),
            [(f'typed_{SID}.docx', 'Open the Word document'), (f'taxes_{SID}.xlsx', 'Open the spreadsheet'),
             (f'will_{SID}.docx', 'Open the Word document: Will'), (f'odd_{SID}.wpd', 'Open the document')])

    def test_two_of_one_kind_are_told_apart(self):
        self.assertEqual([w for _f, w in self.shown((self.doc(f'a_{SID}.docx'), None),
                                                    (self.doc(f'b_{SID}.docx'), None))],
                         ['Open Word document 1', 'Open Word document 2'])

    def test_working_files_get_nothing(self):
        self.assertEqual(self.shown(
            (self.doc(f'deed_{SID}.pdf'), None), (self.doc(f'page_{SID}.html'), 'webpage'),
            (self.doc(f'data_{SID}.json', b'{}'), 'site-data'),
            (self.doc(f'words_{SID}.txt', b'Dear Margaret'), 'transcript'),
            (self.doc(f'pdf-words_{SID}.md', b'Dear Margaret'), 'extracted-text')), [])

    def test_words_that_are_not_on_the_page_are_linked(self):
        # The page prints one transcript; the second tape's is its own file.
        self.assertEqual(self.shown(
            (self.doc(f'one_{SID}.txt', b'The first tape'), 'transcript'),
            (self.doc(f'two_{SID}.txt', b'The second tape'), 'transcript'),
            (self.doc(f'ida_{SID}.txt', b'From Ida'), 'letter')),
            [(f'two_{SID}.txt', 'Open the text: Transcript'), (f'ida_{SID}.txt', 'Open the text: Letter')])

    def test_words_left_off_for_a_damaged_marker_are_linked(self):
        self.assertEqual(self.shown((self.doc(f'one_{SID}.txt', b'<!-- AI-DRAFT\nDear Margaret'), 'transcript')),
                         [(f'one_{SID}.txt', 'Open the text: Transcript')])

    def test_a_saved_web_page_is_linked_when_it_is_all_the_record_has(self):
        self.assertEqual(self.shown((self.doc(f'page_{SID}.html'), 'webpage'),
                                    (self.doc(f'data_{SID}.json', b'{}'), 'site-data')),
                         [(f'page_{SID}.html', 'Open the saved web page')])

    def test_the_only_file_a_record_has_is_always_linked(self):
        for file, words in (((f'data_{SID}.json', b'{}', 'site-data'), 'Open the file: Site data'),
                            ((f'page_{SID}.html', b'<p>x</p>', 'site-data'), 'Open the saved web page'),
                            ((f'words_{SID}.md', b'<!-- AI-DRAFT\nDear Margaret', 'extracted-text'),
                             'Open the text: Extracted text')):
            name, data, role = file
            self.assertEqual(self.shown((self.doc(name, data), role)), [(name, words)])

    def test_a_will_beside_a_recording_is_linked_whatever_it_is_called(self):
        """`extract` in a name folds a file in the workbench; it must never
        put a will or a table of taxes out of reach on the preview."""
        kept = [(f'will-extract_{SID}.docx', None), (f'estate_{SID}.docx', 'probate-extract'),
                (f'taxes_{SID}.tsv', None), (f'whisper-creek_{SID}.docx', None)]
        self.source(files=[(self.recording(f'documents/interviews/tape_{SID}.m4a'), None),
                           *((self.doc(name), None, role) if role else (self.doc(name), None)
                             for name, role in kept)])
        self.build(linked=True)
        self.assertEqual([f for f, _w in self.links(self.by_the_citation(self.page()))],
                         [name for name, _role in kept])

    def test_what_a_transcription_pass_left_beside_a_recording_gets_nothing(self):
        self.source(files=[(self.recording(f'documents/interviews/tape_{SID}.m4a'), None),
                           (self.doc(f'tape-whisper_{SID}.srt'), None, 'whisper-srt'),
                           (self.doc(f'tape-whisper_{SID}.tsv'), None),
                           (self.doc(f'tape_{SID}.vtt'), None),
                           (self.doc(f'tape_{SID}.json', b'{}'), None),
                           (self.doc(f'notes_{SID}.docx'), None)])
        self.build(linked=True)
        self.assertEqual([f for f, _w in self.links(self.by_the_citation(self.page()))], [f'notes_{SID}.docx'])


class EveryFileIsReachedTests(_Files):
    def test_every_part_of_the_record_is_reached_from_its_page(self):
        """What the issue asks: with no list, every PDF, recording, document
        and picture this site may show is still on the page."""
        held = [(self.picture(f'scan_{SID}.jpg'), 'page-1'),
                (self.picture(f'rescan_{SID}.jpg'), 'page-1-rescan-a'),
                (self.doc(f'deed_{SID}.pdf'), None), (self.doc(f'map_{SID}.pdf'), 'map'),
                (self.recording(f'documents/interviews/tape_{SID}.m4a'), None),
                (self.recording(f'documents/interviews/film_{SID}.mp4'), None),
                (self.recording(f'documents/interviews/film2_{SID}.avi'), None),
                (self.recording(f'documents/interviews/memo_{SID}.wma'), None),
                (self.doc(f'typed_{SID}.docx'), None), (self.doc(f'taxes_{SID}.ods'), None),
                (self.doc(f'tree_{SID}.ged'), None), (self.doc(f'raw_{SID}.nef'), None)]
        self.letter(*held)
        for linked in (True, False):
            self.build(linked=linked)
            html = self.page()
            reached = {unquote(x).split('/')[-1].split('#')[0]
                       for x in re.findall(r'(?:href|src|data-full)="([^"]*)"', html)}
            for rel, _role in held:
                name = rel.split('/')[-1]
                suffix = Path(name).suffix
                if linked:
                    self.assertIn(name, reached)
                elif suffix == '.jpg':
                    self.assertIn(site.media_file_name(rel), reached, name)
                elif suffix in ('.m4a', '.mp4', '.avi', '.wma'):
                    self.assertIn(Path(site.media_file_name(rel)).stem + suffix, reached, name)
                else:
                    self.assertNotIn(name, html)


class RealPdfPackageTests(_Files):
    """With the package itself, in a process of its own."""

    def setUp(self):
        super().setUp()
        if not site_pdf.works():
            self.skipTest('pypdfium2 is not installed')

    def _first_page(self, data: bytes):
        path = self.root / 'one.pdf'
        path.write_bytes(data)
        return site_pdf.first_page(path, 1200)

    def test_the_first_page_is_a_plain_jpeg_of_a_sensible_size(self):
        from PIL import Image
        data = self._first_page(small_pdf())
        with Image.open(io.BytesIO(data)) as im:
            self.assertEqual((im.format, im.size), ('JPEG', (900, 1200)))
            self.assertLess(im.convert('L').getpixel((200, 800)), 40)   # the block drawn on it
        self.assertTrue(site._holds_only_the_picture(data))

    def test_a_filled_in_form_is_pictured_filled_in(self):
        from PIL import Image
        with Image.open(io.BytesIO(self._first_page(small_pdf(filled=True)))) as im:
            grey = im.convert('L')
        self.assertLess(grey.getpixel((200, 800)), 40)   # the page itself
        self.assertLess(grey.getpixel((720, 930)), 40)   # what was typed into the box

    def test_a_broken_a_locked_and_an_empty_pdf_make_no_picture(self):
        for data in (b'not a PDF', b'', small_pdf(encrypt=True)):
            self.assertIsNone(self._first_page(data))

    def test_a_poster_and_a_long_strip_stay_inside_the_size(self):
        from PIL import Image
        for size in ((14400, 14400), (20, 14000)):
            with Image.open(io.BytesIO(self._first_page(small_pdf(*size)))) as im:
                self.assertEqual(max(im.size), 1200)

    def test_the_command_saves_it_for_the_preview(self):
        self.letter((self.doc(f'deed_{SID}.pdf', small_pdf()), None))
        self.assertEqual(self.save_pictures(None)['pdfs'].made, 1)
        self.build(linked=True)
        self.assertIn('site-derivatives', self.at_the_top(self.page()))


class HelperTests(unittest.TestCase):
    def test_starting_the_tools_never_loads_the_package(self):
        self.assertNotIn('pypdfium2', sys.modules)

    def test_a_slow_pdf_and_a_helper_that_cannot_start_are_told_from_a_bad_pdf(self):
        for trouble, said in ((site_pdf.subprocess.TimeoutExpired('x', 60), site_pdf.TooSlow),
                              (OSError('no memory'), OSError)):
            with mock.patch.object(site_pdf.subprocess, 'run', side_effect=trouble):
                self.assertRaises(said, site_pdf.first_page, Path('a.pdf'), 1200)
        bad = site_pdf.subprocess.CompletedProcess('x', 1, b'', b'')
        with mock.patch.object(site_pdf.subprocess, 'run', return_value=bad):
            self.assertIsNone(site_pdf.first_page(Path('a.pdf'), 1200))


if __name__ == '__main__':
    unittest.main()
