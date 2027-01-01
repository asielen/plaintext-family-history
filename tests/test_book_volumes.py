"""Book volumes filed as several sources: the match, lint W223 and the line
`fha process` says (SPEC §14, Books).

Run: python -m pytest tests/test_book_volumes.py -q   (from the repo root)
"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index
import lint
import process
from _lib import load_fha_yaml, same_book_volume, split_book_volumes


def _book(title='History of Fairview, p. 114', *, url='', date='1881', kind='book', citation=''):
    meta = {'source_type': kind, 'title': title, 'source_date': date, 'citation': citation}
    if url:
        meta['external_links'] = [{'url': url}]
    return meta


IA = 'https://archive.org/details/histfairview'
HATHI = 'https://babel.hathitrust.org/cgi/pt?id=wu.89066&seq=12'


class SameVolumeTests(unittest.TestCase):
    def test_one_scanned_item_is_one_volume(self) -> None:
        self.assertTrue(same_book_volume(_book(url=IA + '/page/114'), _book('Other', url=IA)))
        self.assertTrue(same_book_volume(
            _book(url=HATHI), _book('Other', url='https://hdl.handle.net/2027/wu.89066?seq=40')))

    def test_title_and_year_without_an_item(self) -> None:
        self.assertTrue(same_book_volume(_book(), _book('History of Fairview, p. 236')))
        self.assertFalse(same_book_volume(_book(), _book(date='1902')))
        self.assertFalse(same_book_volume(_book(date=''), _book(date='')))

    def test_two_volumes_and_two_items_stay_apart(self) -> None:
        self.assertFalse(same_book_volume(_book(citation='History, vol. 1.'),
                                          _book(citation='History, vol. 2.')))
        self.assertFalse(same_book_volume(_book(url=IA), _book(url=IA + 'v2')))

    def test_two_volume_numbers_never_pair(self) -> None:
        one = _book(url=IA, citation='History, vol. 1.')
        two = _book(url=IA, citation='History, Volume II.')
        both = _book(url=IA, citation='History, vols. 1-2.')
        self.assertFalse(same_book_volume(one, two))
        self.assertFalse(same_book_volume(one, both))
        self.assertTrue(same_book_volume(_book(citation='Vol. 2.'), _book(citation='Vol. II.')))
        self.assertTrue(same_book_volume(_book('History, Vol. I, p. 3'), _book('History', citation='Vol. 1.')))
        sources = {'s-1': one, 's-2': two, 's-3': both, 's-4': _book(url=IA), 's-5': one,
                   's-6': two}
        self.assertEqual(split_book_volumes(sources), [['s-1', 's-5'], ['s-2', 's-6']])

    def test_an_unnumbered_record_never_joins_two_volumes_by_title(self) -> None:
        sources = {'s-1': _book(citation='Vol. 1.', url=IA), 's-2': _book(citation='Vol. 2.', url=IA),
                   's-3': _book(), 's-4': _book()}
        self.assertEqual(split_book_volumes(sources), [['s-3', 's-4']])

    def test_a_title_ending_in_who_the_page_is_about(self) -> None:
        self.assertTrue(same_book_volume(
            _book('History of Fairview, p. 5: the Hartley family'),
            _book('History of Fairview, p. 9: Caleb Hartley')))

    def test_one_volume_saved_from_two_websites(self) -> None:
        sources = {'s-1': _book(url=IA), 's-2': _book(url=HATHI)}
        self.assertEqual(split_book_volumes(sources), [['s-1', 's-2']])
        sources['s-3'] = _book(url=IA + 'v2')
        self.assertEqual(split_book_volumes(sources), [])

    def test_a_group_joined_by_title_keeps_its_scanned_item(self) -> None:
        other = 'Annals of Fairview'
        sources = {'s-1': _book(), 's-2': _book(url=IA), 's-3': _book(other, url=IA),
                   's-4': _book(other, url=HATHI)}
        self.assertEqual(split_book_volumes(sources), [['s-1', 's-2', 's-3', 's-4']])
        sources['s-4'] = _book(other, url=IA + 'v2')
        self.assertEqual(split_book_volumes(sources), [['s-1', 's-2', 's-3']])

    def test_only_books(self) -> None:
        self.assertFalse(same_book_volume(_book(url=IA), _book(url=IA, kind='website')))

    def test_an_unnamed_record_never_joins_two_items(self) -> None:
        sources = {'s-1': _book(url=IA), 's-2': _book(url=IA + 'v2'), 's-3': _book(),
                   's-4': _book(url=IA)}
        self.assertEqual(split_book_volumes(sources), [['s-1', 's-4']])


SID = 's-2b3c4d5e6f'


class ArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for d in ('sources/book', 'documents/book', 'people', 'photos'):
            (self.root / d).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text('roots:\n  photos: photos\n  documents: documents\n',
                                            encoding='utf-8')
        (self.root / 'documents' / 'book' / f'held_{SID}.txt').write_text('p', encoding='utf-8')
        (self.root / 'sources' / 'book' / f'held_{SID}.md').write_text(
            f'---\nid: {SID}\ntitle: "History of Fairview, p. 114"\nsource_type: book\n'
            'source_class: derivative\nsource_date: 1881\ncitation: History.\npeople: []\n'
            f'files:\n  - file: documents/book/held_{SID}.txt\n    is_primary: true\n---\n\n'
            '## Claims\n```yaml\n```\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, load_fha_yaml(self.root))

    def test_the_same_scan_under_another_title_is_found(self) -> None:
        record = self.root / 'sources' / 'book' / f'held_{SID}.md'
        record.write_text(record.read_text(encoding='utf-8').replace(
            'citation: History.', f'citation: "History. {IA}"'), encoding='utf-8')
        meta = _book('County Annals', url=IA + '/page/9')
        text = '---\n' + yaml.safe_dump(meta) + '---\n'
        found = process._held_volume(self.root, load_fha_yaml(self.root), text,
                                     's-3c4d5e6f7g', dry_run=False)
        self.assertEqual(found['held'].lower(), SID)

    def _file(self, name: str, **kwargs) -> str:
        path = self.root / 'documents' / name
        path.write_text('page text', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = process.process_document(
                self.root, load_fha_yaml(self.root), path, source_type='book', slug=None,
                title='History of Fairview, p. 236', source_date='1881', **kwargs)
        self.assertEqual(rc, 0, out.getvalue())
        return out.getvalue()

    def test_a_scan_kept_in_the_photo_library_is_told_too(self) -> None:
        path = self.root / 'photos' / 'page236.jpg'
        path.write_bytes(b'\xff\xd8 page')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = process.process_photo(
                self.root, load_fha_yaml(self.root), path, slug=None, source_type='book',
                title='History of Fairview, p. 236', source_date='1881', dry_run=True)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn(f'already filed as {SID}', out.getvalue())

    def test_changed_only_lint_keeps_the_warning_on_the_new_record(self) -> None:
        self._file('page236.txt', dry_run=False)
        new = next(p for p in (self.root / 'sources' / 'book').glob('*.md') if SID not in p.name)
        for name in ('first', 'second'):
            if subprocess.run(['git', '-C', str(self.root), *{
                    'first': ('init', '-q'), 'second': ('add', '-A')}[name]]).returncode:
                self.skipTest('git is not available')
        subprocess.run(['git', '-C', str(self.root), '-c', 'user.email=a@example.org',
                        '-c', 'user.name=a', 'commit', '-qm', 'filed'], check=True)
        new.write_text(new.read_text(encoding='utf-8') + '\nA note.\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            result = lint.run_lint(self.root, load_fha_yaml(self.root), changed_ref='HEAD')
        self.assertIn('W223', str(result))

    def test_a_captured_page_is_filed_under_its_printed_number(self) -> None:
        folder = self.root / 'inbox' / 'capture'
        folder.mkdir(parents=True)
        for n in (1, 2):
            (folder / f'page-{n}.jpg').write_bytes(b'\xff\xd8 page %d' % n)
        (folder / 'site.json').write_text(json.dumps({'pages': [
            {'file': 'page-1.jpg', 'printed': '236'}, {'file': 'page-2.jpg', 'printed': ''}]}),
            encoding='utf-8')
        (folder / 'notes.md').write_text(
            '---\nsource_type: book\ntitle: Annals of Fairview\nfiles:\n'
            '  - file: page-1.jpg\n    role: page-1\n  - file: page-2.jpg\n    role: page-2\n'
            '  - file: site.json\n    role: site-data\n---\n', encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = process.process_bundle(
                self.root, load_fha_yaml(self.root), folder, source_type=None, slug=None,
                title=None, source_date=None, dry_run=True)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn('-page-236_', out.getvalue())
        self.assertIn('annals-of-fairview-page-236_', out.getvalue())
        self.assertNotIn('page-1-page-236', out.getvalue())
        self.assertNotIn('-page-1_', out.getvalue())

    def test_filing_a_second_page_says_which_source_holds_the_volume(self) -> None:
        said = self._file('page236.txt', dry_run=True)
        self.assertIn(f'already filed as {SID}', said)
        self.assertIn(f'source merge {SID} <the id of this one> --same-book --dry-run', said)
        said = self._file('page236.txt', dry_run=False)
        self.assertIn(f'source merge {SID} s-', said)

        findings, _ = lint._run_lint_core(self.root, load_fha_yaml(self.root))
        split = [f for f in findings if f.code == 'W223']
        self.assertEqual(len(split), 1)
        self.assertIn('--same-book', split[0].message)


if __name__ == '__main__':
    unittest.main()
