"""
test_scan_cache.py - the whole-tree scans that remember each file (#679).

Filing an inbox item minted its one new ID by reading every text file in the
archive (4-5 s on an archive of 7,400 sources), and every command that writes
links read every source and person file to find merged records (about 3 s).
Those scans now keep what each file held in `.cache/` (`_lib.FileScanCache`)
and re-read only files whose size or time changed.

These tests hold the cached answer to a full read after every kind of change
(an edit, an add, a delete, a rename, a file copied in with an old time, a
same-size edit), and check the guarantee that matters most: a new ID never
collides with one already written. There is no index here, so the scan answers
for a new ID; tests/test_quick_ids.py covers the archive that has one.
"""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
from _lib import (FileScanCache, LinkWriter, locate_claim_records, mint_ids, scan_ids_in_tree,
                  scan_person_merge_survivors, source_alias_ids)

# An hour ago: old enough that a scan caches the file (not "racy").
_PAST = time.time() - 3600


def _age(path: Path, when: float = _PAST) -> None:
    os.utime(path, (when, when))


def _write(root: Path, rel: str, text: str, *, old: bool = True) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    if old:
        _age(path)
    return path


def _archive(tmp: str) -> Path:
    root = Path(tmp)
    for d in ('people', 'sources', 'places', 'notes', '.cache'):
        (root / d).mkdir(parents=True)
    _write(root, 'fha.yaml', 'roots: {}\n')
    _write(root, 'sources/census_s-0000000001.md',
           '---\nid: s-0000000001\ntitle: Census\n---\n- id: c-0000000011\n')
    _write(root, 'people/hartley__thomas_p-0000000002.md',
           '---\nid: p-0000000002\nname: Thomas Hartley\n---\n')
    _write(root, 'places/places.yaml', '- id: l-0000000003\n  name: Fairview\n')
    _write(root, 'notes/research-log.md', 'asked about p-0000000004\n')
    return root


def _full_read(root: Path) -> set[str]:
    """What `scan_ids_in_tree` answers with no cache to lean on."""
    with mock.patch.object(FileScanCache, '_load', lambda self: {}):
        return scan_ids_in_tree(root)


class IdScanCacheTests(unittest.TestCase):

    def test_cached_answer_matches_a_full_read_after_every_kind_of_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            first = scan_ids_in_tree(root)
            self.assertTrue((root / '.cache' / 'id_scan.json').is_file())
            self.assertEqual(first, _full_read(root))
            self.assertEqual(scan_ids_in_tree(root), first)

            steps = []
            # An edit: the file gets a new time and size.
            steps.append(lambda: _write(
                root, 'notes/research-log.md', 'asked about p-0000000005 instead\n',
                old=False))
            # An add, copied in from elsewhere with an old time preserved.
            steps.append(lambda: _write(
                root, 'sources/letter_s-0000000006.md', 'id: s-0000000006\n',
                old=True))
            # A delete.
            steps.append(lambda: (root / 'places' / 'places.yaml').unlink())
            # A rename: same bytes, same time, new name.
            steps.append(lambda: (root / 'sources' / 'census_s-0000000001.md').rename(
                root / 'sources' / 'census-1900_s-0000000001.md'))
            for step in steps:
                step()
                self.assertEqual(scan_ids_in_tree(root), _full_read(root))

            found = scan_ids_in_tree(root)
            self.assertIn('p-0000000005', found)
            self.assertNotIn('p-0000000004', found)
            self.assertIn('s-0000000006', found)
            self.assertNotIn('l-0000000003', found)
            self.assertIn('c-0000000011', found)

    def test_same_size_edit_with_a_new_time_is_read_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            scan_ids_in_tree(root)
            path = root / 'notes' / 'research-log.md'
            path.write_text('asked about p-0000000009\n', encoding='utf-8')
            _age(path, _PAST + 60)
            self.assertIn('p-0000000009', scan_ids_in_tree(root))
            self.assertNotIn('p-0000000004', scan_ids_in_tree(root))

    def test_a_file_written_moments_ago_is_not_trusted_to_the_cache(self) -> None:
        # Two edits inside one clock tick can leave the same time and size:
        # a recent file is read every scan until it has settled.
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            path = _write(root, 'notes/fresh.md', 'p-000000000a\n', old=False)
            scan_ids_in_tree(root)
            before = os.stat(path)
            path.write_text('p-000000000b\n', encoding='utf-8')
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            found = scan_ids_in_tree(root)
            self.assertIn('p-000000000b', found)
            self.assertNotIn('p-000000000a', found)
            cached = json.loads((root / '.cache' / 'id_scan.json').read_text(encoding='utf-8'))
            self.assertNotIn('notes/fresh.md', cached['files'])

    def test_a_broken_cache_reads_every_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            scan_ids_in_tree(root)
            for junk in ('{not json', '[]', '{"version": 99, "files": {}}',
                         '{"version": 1, "files": {"notes/research-log.md": "x"}}'):
                (root / '.cache' / 'id_scan.json').write_text(junk, encoding='utf-8')
                self.assertEqual(scan_ids_in_tree(root), _full_read(root))

    def test_no_cache_folder_is_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            (root / '.cache').rmdir()
            self.assertIn('p-0000000002', scan_ids_in_tree(root))
            self.assertFalse((root / '.cache').exists())


class MintNeverCollidesTests(unittest.TestCase):

    def test_mint_skips_an_id_in_a_record_added_since_the_last_scan(self) -> None:
        # The cache is warm, then a record nobody has indexed or scanned
        # arrives (copied in with an old time, as a sync would). The random
        # draw is forced to land on its ID first: the mint must refuse it.
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            scan_ids_in_tree(root)
            _write(root, 'sources/deed_s-00000000zz.md', 'id: s-00000000zz\n', old=True)
            draws = iter(['s-00000000zz', 's-0000000001', 's-00000000yy'])
            with mock.patch.object(_lib, '_mint_candidate', lambda prefix: next(draws)):
                self.assertEqual(mint_ids('S', 1, root), ['s-00000000yy'])

    def test_mint_skips_an_id_typed_into_an_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            scan_ids_in_tree(root)
            _write(root, 'notes/research-log.md',
                   'asked about p-0000000004 and p-00000000zz\n', old=False)
            draws = iter(['p-00000000zz', 'p-00000000yy'])
            with mock.patch.object(_lib, '_mint_candidate', lambda prefix: next(draws)):
                self.assertEqual(mint_ids('P', 1, root), ['p-00000000yy'])


class MergedRecordScanTests(unittest.TestCase):

    def _merges(self, root: Path) -> None:
        _write(root, 'sources/keeper_s-000000000k.md',
               '---\nid: s-000000000k\ntitle: Keeper\naliases: [s-000000000m]\n---\n')
        _write(root, 'people/hartley__tom_p-000000000t.md',
               '---\nid: p-000000000t\nname: Tom Hartley\nstatus: merged\n'
               'merged_into: p-0000000002\n---\n')

    def _fresh(self, root: Path):
        with mock.patch.object(FileScanCache, '_load', lambda self: {}):
            return scan_person_merge_survivors(root), source_alias_ids(root)

    def test_cached_merges_match_a_full_read_after_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            self._merges(root)
            self.assertEqual(scan_person_merge_survivors(root),
                             {'p-000000000t': 'p-0000000002'})
            self.assertEqual(source_alias_ids(root), [('s-000000000k', ['s-000000000m'])])
            self.assertTrue((root / '.cache' / 'person_names.json').is_file())
            self.assertTrue((root / '.cache' / 'source_aliases.json').is_file())
            self.assertEqual((scan_person_merge_survivors(root), source_alias_ids(root)),
                             self._fresh(root))

            # The keeper loses its alias, a second keeper gains one, and the
            # tombstone is undone, each at a new time.
            _write(root, 'sources/keeper_s-000000000k.md',
                   '---\nid: s-000000000k\ntitle: Keeper\n---\n', old=False)
            _write(root, 'sources/other_s-000000000r.md',
                   '---\nid: s-000000000r\ntitle: Other\naliases:\n- S-000000000Q\n---\n',
                   old=True)
            _write(root, 'people/hartley__tom_p-000000000t.md',
                   '---\nid: p-000000000t\nname: Tom Hartley\n---\n', old=False)
            got = (scan_person_merge_survivors(root), source_alias_ids(root))
            self.assertEqual(got, self._fresh(root))
            self.assertEqual(got, ({}, [('s-000000000r', ['s-000000000q'])]))

    def test_a_source_that_would_not_open_is_read_again_once_it_does(self) -> None:
        # A sync tool or virus scanner holds the keeper for one scan. Once it
        # lets go the file's size and time are unchanged, so a cached "no
        # aliases" would hide the merge for good.
        import builtins
        import io
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            self._merges(root)
            keeper = os.path.normcase(str(root / 'sources' / 'keeper_s-000000000k.md'))
            real_open = builtins.open

            def locked_open(file, *args, **kwargs):
                if (isinstance(file, (str, os.PathLike))
                        and os.path.normcase(os.fspath(file)) == keeper):
                    raise PermissionError(13, 'The file is in use', os.fspath(file))
                return real_open(file, *args, **kwargs)

            with mock.patch('builtins.open', locked_open), mock.patch('io.open', locked_open):
                self.assertEqual(source_alias_ids(root), [])
            self.assertEqual(source_alias_ids(root), [('s-000000000k', ['s-000000000m'])])

    def test_a_dry_run_reads_the_caches_but_writes_nothing(self) -> None:
        # `--dry-run must not write, move or delete anything` (AGENTS_TOOLING),
        # the scan caches in .cache/ included.
        import argparse
        import fha
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            self._merges(root)
            before = sorted(p.name for p in (root / '.cache').iterdir())
            seen = {}

            def preview(args):
                seen['ids'] = scan_ids_in_tree(root)
                seen['aliases'] = source_alias_ids(root)
                seen['merges'] = scan_person_merge_survivors(root)
                return 0

            fha._run(argparse.Namespace(dry_run=True, func=preview))
            self.assertEqual(sorted(p.name for p in (root / '.cache').iterdir()), before)
            self.assertEqual(seen['aliases'], [('s-000000000k', ['s-000000000m'])])
            self.assertIn('p-0000000004', seen['ids'])
            # Saving comes back on for the next command in the same process
            # (a test run, or `fha serve` running one command after another).
            fha._run(argparse.Namespace(dry_run=False, func=preview))
            self.assertTrue((root / '.cache' / 'id_scan.json').is_file())

    def test_link_writer_follows_a_merge_with_a_warm_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            self._merges(root)
            cold = LinkWriter(root, 'id')
            self.assertEqual(cold.survivor_of('s-000000000m'), 's-000000000k')
            self.assertEqual(cold.survivor_of('p-000000000t'), 'p-0000000002')
            warm = LinkWriter(root, 'id')
            self.assertEqual(warm.survivor_of('s-000000000m'), 's-000000000k')
            self.assertEqual(warm.survivor_of('p-000000000t'), 'p-0000000002')
            self.assertEqual(warm.survivor_of('s-0000000001'), 's-0000000001')


class ClaimLookupTests(unittest.TestCase):
    """Accepting one claim must not open every source in the archive."""

    @staticmethod
    def _source(root: Path, n: int, *claims: str, old: bool = True) -> Path:
        body = ''.join(f'- id: {c}\n  value: from {n}\n' for c in claims)
        return _write(root, f'sources/letter-{n:03d}_s-00000001{n:02d}.md',
                      f'---\nid: s-00000001{n:02d}\n---\n\n## Claims\n```yaml\n{body}```\n',
                      old=old)

    @staticmethod
    def _lookup(root: Path, *ids: str) -> tuple[dict, int]:
        """What the lookup answers, and how many source files it opened."""
        opened: set[str] = set()
        real = Path.read_bytes

        def counting(path):
            if path.suffix == '.md':
                opened.add(path.name)
            return real(path)

        with mock.patch.object(Path, 'read_bytes', counting):
            found = locate_claim_records(root, list(ids))
        return {k: (p.name, c['value']) for k, (p, c) in found.items()}, len(opened)

    def _same_as_a_full_read(self, root: Path, *ids: str) -> dict:
        got, _ = self._lookup(root, *ids)
        with mock.patch.object(FileScanCache, '_load', lambda self: {}):
            full, _ = self._lookup(root, *ids)
        self.assertEqual(got, full)
        return got

    def test_a_second_claim_opens_only_the_source_that_holds_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            for n in range(40):
                self._source(root, n, f'c-00000002{n:02d}')
            scan_ids_in_tree(root)
            found, opened = self._lookup(root, 'c-0000000239')
            self.assertEqual(found, {'c-0000000239': ('letter-039_s-0000000139.md', 'from 39')})
            self.assertEqual(opened, 1)

    def test_a_claim_in_a_file_that_kept_its_size_and_time_is_not_called_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            paths = [self._source(root, n, f'c-00000002{n:02d}') for n in range(5)]
            scan_ids_in_tree(root)
            before = paths[3].stat()
            paths[3].write_bytes(paths[3].read_bytes().replace(b'c-0000000203', b'c-0000000299'))
            os.utime(paths[3], ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(self._lookup(root, 'c-0000000299')[0],
                             {'c-0000000299': (paths[3].name, 'from 3')})

    def test_the_lookup_fills_the_cache_itself_and_keeps_the_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            scan_ids_in_tree(root)
            for n in range(40):
                self._source(root, n, f'c-00000002{n:02d}')
            self.assertGreaterEqual(self._lookup(root, 'c-0000000239')[1], 40)
            self.assertEqual(self._lookup(root, 'c-0000000238')[1], 1)
            files = json.loads((root / '.cache' / 'id_scan.json').read_text(encoding='utf-8'))['files']
            self.assertIn('people/hartley__thomas_p-0000000002.md', files)
            self.assertEqual(scan_ids_in_tree(root), _full_read(root))

    def test_the_answer_is_a_full_reads_after_every_kind_of_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _archive(tmp)
            for n in range(30):
                self._source(root, n, f'c-00000002{n:02d}')
            scan_ids_in_tree(root)
            wanted = 'c-0000000205'
            # Hand-moved to a later source, seconds ago.
            self._source(root, 5, 'c-0000000299')
            self._source(root, 20, 'c-0000000220', wanted, old=False)
            self.assertEqual(self._same_as_a_full_read(root, wanted)[wanted][1], 'from 20')
            # Written in two sources: the first in path order answers.
            self._source(root, 2, wanted, old=False)
            self.assertEqual(self._same_as_a_full_read(root, wanted)[wanted][1], 'from 2')
            # Only named in a note, or gone, or not a standard id.
            (root / 'sources' / 'letter-002_s-0000000102.md').write_text(
                f'---\nid: s-0000000102\n---\n\n## Notes\n{wanted}\n', encoding='utf-8')
            self.assertEqual(self._same_as_a_full_read(root, wanted)[wanted][1], 'from 20')
            (root / 'sources' / 'letter-020_s-0000000120.md').unlink()
            self.assertEqual(self._same_as_a_full_read(root, wanted), {})
            self._source(root, 3, 'c-draft', old=False)
            self.assertEqual(self._same_as_a_full_read(root, 'c-draft')['c-draft'][1], 'from 3')


if __name__ == '__main__':
    unittest.main()
