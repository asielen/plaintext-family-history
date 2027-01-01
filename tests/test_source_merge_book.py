"""`fha source merge --same-book`: two saved pages of one book become one source.

A book is often met a page at a time: page 114 for one person, months later
page 236 for another. Filed as two sources, one author's word counts twice
(SPEC §9). `--same-book` merges them although their claims are about different
people, labels each page picture `role: page-N` (its transcript and saved web
page by copy label), and puts the page in front of any claim anchor that gives
none.

Run: python -m pytest tests/test_source_merge_book.py -q   (from the repo root)
"""

import json
import unittest

from test_source_merge import (KEEP, MARGARET, RETIRE, THOMAS, MergeTestCase, _claim, _record)

import source
from _lib import EXIT_CLEAN, EXIT_ERRORS, book_pages_in, read_record, without_page


class PageNumberTests(unittest.TestCase):
    def test_what_names_a_page(self) -> None:
        self.assertEqual(book_pages_in('(Chicago, 1881), p. 236; digital images'), ['236'])
        self.assertEqual(book_pages_in('pp. 317–318'), ['317-318'])
        self.assertEqual(book_pages_in('page xiv'), ['xiv'])
        self.assertEqual(book_pages_in('S.P. Smith, Map 12'), [])
        self.assertEqual(book_pages_in('p. 12, scan n20 (printed page not known)'), [])

    def test_a_page_list_is_read_whole(self) -> None:
        self.assertEqual(book_pages_in('pp. 165, 220'), ['165', '220'])
        self.assertEqual(book_pages_in('pp. 4 and 6'), ['4', '6'])
        self.assertEqual(book_pages_in('pp. 8, 9, 50; digital images'), ['8', '9', '50'])
        self.assertEqual(without_page('History (1881), pp. 165, 220; images.'),
                         'History (1881); images.')

    def test_a_number_after_one_page_is_not_a_second_page(self) -> None:
        self.assertEqual(book_pages_in('p. 164, iv. Ruth'), ['164'])
        self.assertEqual(book_pages_in('p. 34, 8'), ['34'])
        self.assertEqual(without_page('Smith, History, p. 236, 1881.'),
                         'Smith, History, 1881.')
        cut_short = '(1867), pp. 1-2, 4 and 9: John Alden'
        self.assertEqual(without_page(cut_short), cut_short)

    def test_the_offered_citation_drops_the_page(self) -> None:
        self.assertEqual(
            without_page('Mason, History (1881), p. 236; digital images '
                                 '(https://archive.org/details/hist/page/236 : accessed 2026).'),
            'Mason, History (1881); digital images (https://archive.org/details/hist : accessed 2026).')
        self.assertEqual(without_page('History of Fairview'), 'History of Fairview')


class BookMergeTests(MergeTestCase):
    def _pages(self, *, keeper_cite='Mason, History (1881), p. 114.',
               retiree_cite='Mason, History (1881), p. 236.', retiree_type='book',
               retiree_claim: str | None = None):
        """Two captured pages of one book, as `fha capture --ingest` files them."""
        (self.docs / 'book').mkdir(exist_ok=True)
        (self.archive / 'sources' / 'book').mkdir(exist_ok=True)
        records = []
        for sid, cite, kind, claim, pid in (
                (KEEP, keeper_cite, 'book', _claim('c-1a2b3c4d5e', 'Thomas farmed', THOMAS), THOMAS),
                (RETIRE, retiree_cite, retiree_type,
                 retiree_claim or _claim('c-6f7g8h9jka', 'Margaret taught', MARGARET), MARGARET)):
            stem = f'history-of-fairview-{pid[2:6]}'
            self._put(self.docs / 'book' / f'{stem}-record_{sid}.jpg',
                      b'\xff\xd8 ' + sid.encode(), [f'SOURCE: {sid}'])
            self._put(self.docs / 'book' / f'{stem}-transcript_{sid}.md', b'text ' + sid.encode())
            records.append(self._write(f'sources/book/{stem}_{sid}.md', _record(
                sid, title='History of Fairview', citation=cite, source_type=kind,
                files=[f'  - file: documents/book/{stem}-record_{sid}.jpg',
                       '    role: record', '    is_primary: true',
                       f'  - file: documents/book/{stem}-transcript_{sid}.md',
                       '    role: transcript'],
                claims=[claim], people=[pid])))
        return records

    def _capture(self, sid: str, pid: str, cid: str, printed: list[str], *,
                 site_data: bool = True):
        """A record as the browser add-on's book capture files it: pictures
        `role: page-1`.. by capture order, and the site data naming each page."""
        (self.docs / 'book').mkdir(exist_ok=True)
        (self.archive / 'sources' / 'book').mkdir(exist_ok=True)
        stem = f'fairview-{pid[2:6]}'
        files, pages = [], []
        for n, page in enumerate(printed, 1):
            name = f'{stem}-page-{n}_{sid}.jpg'
            self._put(self.docs / 'book' / name, f'{sid}{n}'.encode(), [f'SOURCE: {sid}'])
            files += [f'  - file: documents/book/{name}', f'    role: page-{n}',
                      f'    original_filename: page-{n}.jpg']
            pages.append({'file': f'page-{n}.jpg', 'printed': page})
        if site_data:
            name = f'{stem}-record-data-site-data_{sid}.json'
            self._put(self.docs / 'book' / name, json.dumps({'pages': pages}).encode())
            files += [f'  - file: documents/book/{name}', '    role: site-data']
        span = printed[0] if len(printed) == 1 else f'{printed[0]}-{printed[-1]}'
        return self._write(f'sources/book/{stem}_{sid}.md', _record(
            sid, title='History of Fairview', citation=f'Mason, History, pp. {span}.',
            source_type='book', files=files, claims=[_claim(cid, 'Farmed', pid)], people=[pid]))

    def test_an_add_on_capture_takes_its_printed_pages(self) -> None:
        keeper = self._capture(KEEP, THOMAS, 'c-1a2b3c4d5e', ['114'])
        self._capture(RETIRE, MARGARET, 'c-6f7g8h9jka', ['317', '318'])
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        rec = read_record(keeper)
        self.assertEqual([e.get('role') for e in rec['meta']['files'] if e['file'].endswith('.jpg')],
                         ['page-114', 'page-317', 'page-318'])
        # Which of two pages the claim is on is not known, so it is not guessed.
        self.assertEqual([c.get('anchor') for c in rec['claims']], ['p. 114', None])
        self.assertIn('--page N', out)

    def test_capture_order_without_site_data_follows_the_citation(self) -> None:
        keeper = self._capture(KEEP, THOMAS, 'c-1a2b3c4d5e', ['114'], site_data=False)
        self._capture(RETIRE, MARGARET, 'c-6f7g8h9jka', ['317', '318'], site_data=False)
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual([e.get('role') for e in read_record(keeper)['meta']['files']],
                         ['page-114', 'page-317', 'page-318'])

    def _filed_roles(self, record, roles: dict[int, str]) -> None:
        """The roles filing gives an add-on capture's pictures today."""
        text = record.read_text(encoding='utf-8')
        for n, role in roles.items():
            text = text.replace(f'role: page-{n}\n', f'role: {role}\n')
        record.write_text(text, encoding='utf-8')

    def _picture_roles(self, record) -> list[str]:
        return [e.get('role') for e in read_record(record)['meta']['files']
                if e['file'].endswith('.jpg')]

    def test_a_typed_range_goes_to_two_pictures_of_unknown_pages(self) -> None:
        keeper = self._capture(KEEP, THOMAS, 'c-1a2b3c4d5e', ['114'])
        self._filed_roles(self._capture(RETIRE, MARGARET, 'c-6f7g8h9jka', ['', '']),
                          {1: 'page', 2: 'page'})
        rc, out, err = self._run(KEEP, RETIRE, '--same-book', '--page', '236-237')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(self._picture_roles(keeper), ['page-114', 'page-236', 'page-237'])

    def test_a_typed_page_corrects_a_captured_number(self) -> None:
        keeper = self._capture(KEEP, THOMAS, 'c-1a2b3c4d5e', ['114'])
        self._filed_roles(self._capture(RETIRE, MARGARET, 'c-6f7g8h9jka', ['300']), {1: 'page-300'})
        rc, out, err = self._run(KEEP, RETIRE, '--same-book', '--page', '302')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(self._picture_roles(keeper), ['page-114', 'page-302'])

    def test_one_anchor_never_narrows_a_cited_range(self) -> None:
        keeper = self._capture(KEEP, THOMAS, 'c-1a2b3c4d5e', ['114'])
        self._capture(RETIRE, MARGARET, 'c-6f7g8h9jka', ['317', '318'], site_data=False)
        retiree = next((self.archive / 'sources' / 'book').glob(f'*_{RETIRE}.md'))
        retiree.write_text(retiree.read_text(encoding='utf-8').replace(
            'value: Farmed', 'value: Farmed\n  anchor: p. 317'), encoding='utf-8')
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual([e.get('role') for e in read_record(keeper)['meta']['files']
                          if e['file'].endswith('.jpg')], ['page-114', 'page-317', 'page-318'])

    def test_an_anchor_outside_the_cited_page_leaves_it_untold(self) -> None:
        keeper, _ = self._pages(retiree_claim=_claim('c-6f7g8h9jka', 'Margaret taught', MARGARET)
                                + '  anchor: p. 300\n')
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual([e.get('role') for e in read_record(keeper)['meta']['files']
                          if e['file'].endswith('.jpg')], ['page-114', 'record'])
        self.assertIn('--page N', out)

    def test_a_keeper_merged_before_says_what_has_no_page(self) -> None:
        keeper, _ = self._pages()
        keeper.write_text(keeper.read_text(encoding='utf-8').replace(
            'created:', 'merged_from:\n  - source: s-9z8y7x6w5v\ncreated:'), encoding='utf-8')
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn('--keeper-page N', out)

    def test_without_the_flag_different_people_still_refuse(self) -> None:
        self._pages()
        rc, out, err = self._run(KEEP, RETIRE)
        self.assertEqual(rc, EXIT_ERRORS, out + err)
        self.assertIn('--same-book', out + err)

    def test_both_pages_are_labelled_and_anchored(self) -> None:
        keeper, retiree = self._pages()
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertFalse(retiree.exists())
        rec = read_record(keeper)
        entries = rec['meta']['files']
        self.assertEqual([(e.get('role'), e.get('copy')) for e in entries],
                         [('page-114', None), ('transcript', 'page-114'),
                          ('page-236', None), ('transcript', 'page-236')])
        for entry in entries:
            path = self.docs / entry['file'].split('/', 1)[1]
            self.assertTrue(path.is_file(), entry['file'])
            self.assertNotIn('record', path.name)
        self.assertIn(f'-page-114_{KEEP}.jpg', entries[0]['file'])
        self.assertIn('as role: page-236', out)
        self.assertIn(f'-page-236-transcript_{KEEP}.md', entries[3]['file'])
        self.assertEqual([c['anchor'] for c in rec['claims']], ['p. 114', 'p. 236'])
        moved = rec['meta']['merged_from'][0]['files']
        self.assertIn(f'-record_{KEEP}.jpg', moved[0]['from'])
        # The page was taken out of the offered citation, never written.
        self.assertIn('--citation', out)
        self.assertIn('p. 114', rec['meta']['citation'])

    def test_dry_run_writes_nothing(self) -> None:
        self._pages()
        before = self._snapshot()
        rc, out, err = self._run(KEEP, RETIRE, '--same-book', '--dry-run')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        self.assertIn('page-236', out)
        self.assertEqual(before, self._snapshot())

    def test_typed_pages_and_an_anchor_without_a_page(self) -> None:
        keeper, _ = self._pages(keeper_cite='Mason, History (1881).',
                                retiree_cite='Mason, History (1881).',
                                retiree_claim=_claim('c-6f7g8h9jka', 'Margaret taught', MARGARET)
                                + '  anchor: "line 4"\n')
        rc, out, err = self._run(KEEP, RETIRE, '--same-book', '--keeper-page', 'xiv',
                                 '--page', '317-318')
        self.assertEqual(rc, EXIT_CLEAN, out + err)
        rec = read_record(keeper)
        self.assertEqual([c['anchor'] for c in rec['claims']], ['p. xiv', 'pp. 317-318: line 4'])
        self.assertEqual(rec['meta']['files'][2]['role'], 'page-317-318')

    def test_a_page_that_cannot_be_told_warns_and_merges(self) -> None:
        keeper, _ = self._pages(retiree_cite='Mason, History (1881).')
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertIn('--page N', out + err)
        rec = read_record(keeper)
        self.assertNotIn('anchor', rec['claims'][1])
        self.assertEqual(rec['meta']['files'][2]['role'], 'record')

    def test_same_book_needs_two_books(self) -> None:
        self._pages(retiree_type='website')
        before = self._snapshot()
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertEqual(rc, EXIT_ERRORS, out + err)
        self.assertIn('website', out + err)
        self.assertEqual(before, self._snapshot())

    def test_page_options_need_same_book_and_a_page(self) -> None:
        self._pages()
        for argv in (('--page', '3'), ('--same-book', '--page', 'the third')):
            rc, out, err = self._run(KEEP, RETIRE, *argv)
            self.assertEqual(rc, EXIT_ERRORS, out + err)

    def test_a_write_that_fails_puts_the_renamed_page_back(self) -> None:
        self._pages()
        before = self._snapshot()

        def failing(path, text):
            raise OSError('simulated')
        source.write_text_exact_atomic = failing
        rc, out, err = self._run(KEEP, RETIRE, '--same-book')
        self.assertNotEqual(rc, EXIT_CLEAN, out + err)
        self.assertEqual(before['files'], self._snapshot()['files'])


if __name__ == '__main__':
    unittest.main()
