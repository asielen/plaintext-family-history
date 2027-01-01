"""`fha source merge --same-book`: two saved pages of one book become one source.

A book is often met a page at a time: page 114 for one person, months later
page 236 for another. Filed as two sources, one author's word counts twice
(SPEC §9). `--same-book` merges them although their claims are about different
people, labels each page picture `role: page-N` (its transcript and saved web
page by copy label), and puts the page in front of any claim anchor that gives
none.

Run: python -m pytest tests/test_source_merge_book.py -q   (from the repo root)
"""

import unittest

from test_source_merge import (KEEP, MARGARET, RETIRE, THOMAS, MergeTestCase, _claim, _record)

import source
from _lib import EXIT_CLEAN, EXIT_ERRORS, book_pages_in, read_record


class PageNumberTests(unittest.TestCase):
    def test_what_names_a_page(self) -> None:
        self.assertEqual(book_pages_in('(Chicago, 1881), p. 236; digital images'), ['236'])
        self.assertEqual(book_pages_in('pp. 317–318'), ['317-318'])
        self.assertEqual(book_pages_in('page xiv'), ['xiv'])
        self.assertEqual(book_pages_in('S.P. Smith, Map 12'), [])
        self.assertEqual(book_pages_in('p. 12, scan n20 (printed page not known)'), [])

    def test_the_offered_citation_drops_the_page(self) -> None:
        self.assertEqual(
            source._without_page('Mason, History (1881), p. 236; digital images '
                                 '(https://archive.org/details/hist/page/236 : accessed 2026).'),
            'Mason, History (1881); digital images (https://archive.org/details/hist : accessed 2026).')
        self.assertEqual(source._without_page('History of Fairview'), 'History of Fairview')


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
