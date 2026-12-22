"""
Targeted index updates (#658): `fha index <id>`, `fha index --changed`.

After filing a few records the index catches up in seconds instead of a full
rebuild. Every test here edits a copy of example-archive, runs the targeted
update, and checks with `index_equivalence.assert_matches_full_rebuild` that
every table holds exactly what a full rebuild writes, and that the index
counts as fresh afterwards.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
from _lib import (  # noqa: E402
    EXIT_FAILURE, index_manifest_path, load_fha_yaml, pending_rebuild_path,
    pending_rebuild_read,
)
from index_equivalence import (  # noqa: E402
    assert_matches_full_rebuild, index_is_fresh, index_table_rows,
)

THOMAS = 'p-de957bcda1'
MARGARET = 'p-cd795c61e0'
CODY = 'p-2bwevp9s1c'
GLENN = 'p-2d08y5p5y1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               'hartley__thomas_edward_p-de957bcda1.md')
MARGARET_FILE = 'people/stubs/cole__margaret_a_p-cd795c61e0.md'
CODY_FILE = 'people/stubs/avery__cody_p-2bwevp9s1c.md'
ROSTER_FILE = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'
LETTER_FILE = 'sources/other/cole-letter_s-9w8v7t6s5r.md'
LETTER_NOTE = 'notes/narratives/cole-letter-reading.md'

# A source that names people the way a hand-filer does: by name, not id.
_LETTER = """---
id: s-9w8v7t6s5r
aliases: [s-9w8v7t6s5r, cole-letter-1890]
title: Letter from Margaret to her sister, 1890
source_type: other
source_date: '1890'
people:
  - "[[Margaret A. Cole]]"
  - "[[T. E. Hartley]]"
created: 2026-12-04
---

## Claims
```yaml
- value: Margaret writes from Fairview
  id: c-9w8v7t6s5a
  type: residence
  persons: ["[[Margaret A. Cole]]"]
  place: "[[Fairview]]"
  date: 1890
  status: accepted
  reviewed: 2026-12-04
  confidence: high
- value: Thomas and Margaret are married
  id: c-9w8v7t6s5b
  type: marriage
  persons: ["[[T. E. Hartley]]", "[[Margaret Hartley]]"]
  roles:
    spouse: ["[[T. E. Hartley]]", "[[Margaret Hartley]]"]
  status: accepted
  reviewed: 2026-12-04
  confidence: medium
```

## Notes
Written by [[Margaret A. Cole]] to her sister; mentions [[Cody Avery]].
"""

# A note that links by name, by file stem and by claim id.
_NOTE = """# Reading the Cole letter

[[Margaret A. Cole]] wrote it; see [[cole-letter-1890]] and [[c-9w8v7t6s5a]].
Her husband signs as [[T. E. Hartley]]. Family called her [[Peggy Hartley]].
A second letter is [[cole-letter-1891]], claim [[c-9w8v7t6s5k]].
"""

# A second source, added during a test.
_LETTER_2 = """---
id: s-9w8v7t6s5m
aliases: [s-9w8v7t6s5m, cole-letter-1891]
title: Second letter from Margaret, 1891
source_type: other
source_date: '1891'
people: ["[[Margaret A. Cole]]"]
created: 2026-12-04
---

## Claims
```yaml
- value: Margaret still in Fairview
  id: c-9w8v7t6s5k
  type: residence
  persons: ["[[Margaret A. Cole]]", "[[p-2bwevp9s1c]]"]
  date: 1891
  status: accepted
  reviewed: 2026-12-04
  confidence: high
```
"""

_NAMESAKE = """---
id: p-9w8v7t6s5c
aliases: [p-9w8v7t6s5c, Margaret A. Cole]
name: Margaret A. Cole
sex: F
living: false
tier: stub
created: 2026-12-04
---

# Margaret A. Cole

A cousin of the same name.
"""


def _posix_rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding='utf-8')
    assert old in text, f'{old!r} not in {path}'
    path.write_bytes(text.replace(old, new).encode('utf-8'))


class TargetedIndexTests(unittest.TestCase):
    """Each test: edit a copy of example-archive, update the index for just
    those records, and compare every table with a full rebuild."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_class = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp_class.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', cls.template,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        (cls.template / LETTER_FILE).write_bytes(_LETTER.encode('utf-8'))
        (cls.template / LETTER_NOTE).parent.mkdir(parents=True, exist_ok=True)
        (cls.template / LETTER_NOTE).write_bytes(_NOTE.encode('utf-8'))
        index.build_index(cls.template, load_fha_yaml(cls.template))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_class.cleanup()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(self.template, self.root)
        self.config = load_fha_yaml(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def update(self, *ids, **kw):
        result = index.update_index(self.root, self.config, ids=list(ids), **kw)
        self.assertIsNone(result.data.get('fallback'), result.data.get('fallback'))
        return result

    def assert_equivalent(self) -> None:
        assert_matches_full_rebuild(self, self.root, self.config)

    # ── The full rebuild opens each record once ──────────────────────────────

    def test_a_full_rebuild_reads_each_record_once_and_writes_the_same_rows(self) -> None:
        reads: dict[str, int] = {}
        real = Path.read_text

        def counting(path, *a, **k):
            if path.suffix == '.md':
                rel = _posix_rel(path, self.root)
                reads[rel] = reads.get(rel, 0) + 1
            return real(path, *a, **k)

        # A record saved with Windows line ends, and one that is not UTF-8.
        cody = self.root / CODY_FILE
        cody.write_bytes(cody.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
        (self.root / LETTER_FILE).write_bytes(_LETTER.encode('utf-8') + b'\n[[p-2bwevp9s1c]] \xe9\n')
        with mock.patch.object(Path, 'read_text', counting):
            index.build_index(self.root, self.config)
        for rel in (THOMAS_FILE, MARGARET_FILE, CODY_FILE, ROSTER_FILE):
            self.assertEqual(reads[rel], 1, rel)
        got = index_table_rows(self.root / '.cache' / 'index.sqlite')

        # The plain way: nothing read ahead, and the citation scan opens every file.
        real_scan = index._index_citations
        with mock.patch.object(index, 'read_ahead', iter), \
                mock.patch.object(index, '_index_citations',
                                  lambda *a, texts=None, **k: real_scan(*a, **k)):
            index.build_index(self.root, self.config)
        self.assertEqual(got, index_table_rows(self.root / '.cache' / 'index.sqlite'))

    def test_reading_ahead_keeps_the_order_and_leaves_problems_to_the_build(self) -> None:
        paths = [self.root / f'sources/none-{n}.md' for n in range(3)]
        paths += sorted((self.root / 'people').rglob('*.md')) * 3
        self.assertGreater(len(paths), _lib._READ_AHEAD_FILES)
        self.assertEqual(list(_lib.read_ahead(paths)), paths)
        self.assertEqual(list(_lib.read_ahead([])), [])
        some = _lib.read_ahead(paths)
        next(some)
        some.close()   # a build that stops part way leaves no helper running
        self.assertFalse([t for t in threading.enumerate() if t.name.startswith('fha-read-ahead')])

    def _helpers_running(self) -> list[threading.Thread]:
        return [t for t in threading.enumerate() if t.name.startswith('fha-read-ahead')]

    def test_ctrl_c_or_an_error_part_way_stops_the_build_with_no_helper_left(self) -> None:
        real = index._index_source
        for stop in (KeyboardInterrupt(), PermissionError('locked'), ValueError('odd')):
            with self.subTest(type(stop).__name__):
                index.build_index(self.root, self.config)
                stamp = index_manifest_path(self.root).read_bytes()
                calls = []

                def third(*a, **k):
                    calls.append(1)
                    if len(calls) == 3:
                        raise stop
                    return real(*a, **k)

                with mock.patch.object(index, '_index_source', third), \
                        self.assertRaises(type(stop)) as caught:
                    index.build_index(self.root, self.config)
                self.assertIs(caught.exception, stop)
                self.assertEqual(len(calls), 3)
                self.assertEqual(self._helpers_running(), [])
                self.assertEqual(index_manifest_path(self.root).read_bytes(), stamp)

    def test_a_file_a_helper_cannot_read_fails_in_the_build_itself(self) -> None:
        # Whatever a helper meets, the file is still handed over in its turn.
        paths = sorted((self.root / 'people').rglob('*.md'))
        for problem in (PermissionError('locked'), MemoryError(), ValueError('odd')):
            with self.subTest(type(problem).__name__), \
                    mock.patch.object(_lib, 'open', side_effect=problem, create=True):
                self.assertEqual(list(_lib.read_ahead(paths)), paths)

    def test_reading_ahead_stays_a_few_files_ahead_and_holds_a_piece_at_a_time(self) -> None:
        big = self.root / 'notes' / 'big.md'
        big.write_bytes(b'x' * (_lib._READ_AHEAD_CHUNK * 3))
        sizes: list[int] = []
        taken = [0]
        real = open

        class Spy:
            def __init__(self, *a):
                self.fh = real(*a)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.fh.close()

            def read(self, n):
                sizes.append(n)
                return self.fh.read(n)

        def listed():
            for _ in range(200):
                taken[0] += 1
                yield big

        with mock.patch.object(_lib, 'open', Spy, create=True):
            for done, _path in enumerate(_lib.read_ahead(listed()), 1):
                self.assertLessEqual(taken[0] - done, _lib._READ_AHEAD_FILES)
        self.assertEqual(set(sizes), {_lib._READ_AHEAD_CHUNK})

    def test_a_record_edited_after_it_was_read_ahead_is_indexed_as_it_now_stands(self) -> None:
        self._edited_during_a_build('before its turn')

    def test_a_record_edited_after_the_build_read_it_counts_as_changed(self) -> None:
        self._edited_during_a_build('after its turn')

    def _edited_during_a_build(self, when: str) -> None:
        """Margaret's record is edited while a full build runs. The build may
        hold the old words or the new, never the old words under the new
        file's time: `fha index --changed` must end with what the file says."""
        target = self.root / MARGARET_FILE
        real = index._index_person
        seen: list[str] = []

        def edit() -> None:
            target.write_text(target.read_text(encoding='utf-8')
                              + '\nSee [[p-de957bcda1]] and quillwort.\n', encoding='utf-8')

        def ahead(paths):
            # Every file is read ahead before the first one is handed over.
            return iter(list(real_ahead(list(paths))))

        def person(conn, path, *a, **k):
            if when == 'before its turn' and not seen:
                edit()
            seen.append(path.name)
            real(conn, path, *a, **k)
            if when == 'after its turn' and path == target:
                edit()

        real_ahead = _lib.read_ahead
        with mock.patch.object(index, 'read_ahead', ahead), \
                mock.patch.object(index, '_index_person', person):
            index.build_index(self.root, self.config)
        if when == 'before its turn':
            self.assertNotEqual(seen[0], target.name)
        stale = index.manifest_diff(
            index.read_path_manifest(index_manifest_path(self.root)),
            index.record_path_manifest(self.root))
        self.assertIn(MARGARET_FILE, str(stale))
        self.update(changed=True)
        self.assert_equivalent()

    def test_the_text_kept_for_the_citation_scan_has_a_limit(self) -> None:
        index.build_index(self.root, self.config)
        want = index_table_rows(self.root / '.cache' / 'index.sqlite')
        for limit in (0, 3000):
            with mock.patch.object(index, '_KEPT_TEXT_LIMIT', limit):
                kept = index._KeptTexts()
                for n in range(10):
                    kept[Path(str(n))] = 'x' * 1000
                self.assertEqual(sum(map(len, kept.values())), limit)
                index.build_index(self.root, self.config)
            self.assertEqual(index_table_rows(self.root / '.cache' / 'index.sqlite'), want)

    # ── The edits the targeted update must handle ────────────────────────────

    def test_person_date_and_body_edit(self) -> None:
        path = self.root / THOMAS_FILE
        _edit(path, 'living: false\n', "living: false\nbirth: '1851'\n")
        text = path.read_text(encoding='utf-8')
        path.write_bytes((text + '\nHe kept the railroad ledgers.\n').encode('utf-8'))
        result = self.update(THOMAS)
        self.assertIn(THOMAS_FILE, result.data['reread'])
        # Nothing about his names changed, so nothing else is re-read.
        self.assertEqual(
            [r for r in result.data['reread'] if not r.startswith('people/040 ')], [])
        self.assert_equivalent()

    def test_person_rename_rereads_sources_that_use_the_old_name(self) -> None:
        _edit(self.root / MARGARET_FILE, 'Margaret A. Cole', 'Margaret Anne Cole')
        result = self.update(MARGARET)
        self.assertIn(LETTER_FILE, result.data['reread'])
        self.assertIn('it mentions', result.data['reread'][LETTER_FILE])
        self.assertIn(LETTER_NOTE, result.data['links_rechecked'])
        self.assert_equivalent()

    def test_alias_added_and_removed(self) -> None:
        _edit(self.root / MARGARET_FILE, 'Margaret Hartley]', 'Margaret Hartley, Peggy Hartley]')
        _edit(self.root / THOMAS_FILE, ', T. E. Hartley]', ']')
        _edit(self.root / THOMAS_FILE, 'name_variants: [T. E. Hartley]\n', '')
        result = self.update(MARGARET, THOMAS)
        self.assertIn(LETTER_FILE, result.data['reread'])
        self.assert_equivalent()

    def test_new_person_sharing_an_existing_name(self) -> None:
        (self.root / 'people/stubs/cole__margaret_a_p-9w8v7t6s5c.md').write_bytes(
            _NAMESAKE.encode('utf-8'))
        result = self.update('p-9w8v7t6s5c')
        # "[[Margaret A. Cole]]" now names two people, so the letter loses it.
        self.assertIn(LETTER_FILE, result.data['reread'])
        self.assert_equivalent()

    def test_merge_pointer(self) -> None:
        _edit(self.root / CODY_FILE, 'living: false\n',
              f'living: false\nstatus: merged\nmerged_into: {GLENN}\n')
        result = self.update(CODY)
        self.assertIn('sources/other/castle-family-bible-register_s-7xzcj5506r.md',
                      result.data['reread'])
        self.assert_equivalent()

    def test_deleted_person(self) -> None:
        (self.root / CODY_FILE).unlink()
        result = self.update(CODY)
        self.assertEqual(result.data['reread'][CODY_FILE],
                         f'you named {CODY}; no file has that id any more, '
                         'so it comes out of the index')
        self.assert_equivalent()

    def test_deleted_source(self) -> None:
        (self.root / LETTER_FILE).unlink()
        result = self.update('s-9w8v7t6s5r')
        self.assertIn(LETTER_NOTE, result.data['links_rechecked'])
        self.assert_equivalent()

    def test_new_source(self) -> None:
        (self.root / 'sources/other/cole-letter-2_s-9w8v7t6s5m.md').write_bytes(
            _LETTER_2.encode('utf-8'))
        self.update('s-9w8v7t6s5m')
        self.assert_equivalent()

    def test_claim_edited_updates_its_source(self) -> None:
        _edit(self.root / ROSTER_FILE,
              'associate: [p-de957bcda1, p-ajnng40q36]\n  status: accepted',
              'associate: [p-de957bcda1, p-ajnng40q36]\n  status: suggested')
        result = self.update('c-bfsjthr6sy')
        self.assertIn(ROSTER_FILE, result.data['reread'])
        self.assert_equivalent()

    def test_hand_edits_picked_up_by_changed(self) -> None:
        _edit(self.root / ROSTER_FILE, '## Notes\n', '## Notes\nSee [[Margaret A. Cole]].\n')
        _edit(self.root / 'notes/questions.md', '## Q:', '## Q: Where was Cody born?\n\n## Q:', )
        (self.root / CODY_FILE).unlink()
        (self.root / 'people/stubs/cole__margaret_a_p-9w8v7t6s5c.md').write_bytes(
            _NAMESAKE.encode('utf-8'))
        _edit(self.root / 'events/hartley-cole-wedding_e-5h4rq3mh5j.md',
              'title:', 'aliases_note: edited\ntitle:')
        result = self.update(changed=True)
        reread = result.data['reread']
        self.assertEqual(reread[CODY_FILE], 'deleted since the last update')
        self.assertEqual(reread[ROSTER_FILE], 'edited since the last update')
        self.assertIn('notes/questions.md', reread)
        self.assert_equivalent()

    # ── Places and settings, read without a full rebuild (#699) ─────────────

    def test_place_edits_are_read_without_a_full_rebuild(self) -> None:
        places = self.root / 'places/places.yaml'
        edits = {
            'alternate name added': ('alt_names: [Fairview City]',
                                     'alt_names: [Fairview City, Fair View]'),
            'coordinates moved': ('coords: [39.8, -95.6]', 'coords: [39.9, -95.5]'),
            'place restricted': ('  kind: town\n', '  kind: town\n  restricted: true\n'),
            'history added': ('    - {period: 1858/1861',
                              "    - {period: 1870/1880, hierarchy: 'Fairview, Kansas'}\n"
                              '    - {period: 1858/1861'),
        }
        for label, (old, new) in edits.items():
            with self.subTest(label):
                _edit(places, old, new)
                result = self.update(changed=True)
                self.assertEqual(result.data['mode'], 'targeted')
                self.assertIn('places/places.yaml', result.data['reread'])
                self.assertEqual(result.data['deferred'], {})
                self.assert_equivalent()

    def test_a_renamed_place_rereads_the_records_that_name_it(self) -> None:
        # The letter's claim names "[[Fairview]]": after the rename that name
        # means nothing, so the letter is read again, as a rebuild would.
        _edit(self.root / 'places/places.yaml', '  name: Fairview\n',
              '  name: Fairview Township\n')
        result = self.update(changed=True)
        self.assertIn(LETTER_FILE, result.data['reread'])
        self.assertIn('it mentions', result.data['reread'][LETTER_FILE])
        self.assert_equivalent()

    def test_a_place_id_is_read_without_a_full_rebuild(self) -> None:
        _edit(self.root / 'places/places.yaml', 'alt_names: [Fairview City]',
              'alt_names: [Fairview City, Fair View]')
        result = self.update('l-7c1a9f4e22')
        self.assertEqual(result.data['reread']['places/places.yaml'], 'you named l-7c1a9f4e22')
        self.assert_equivalent()

    def test_a_place_page_edit_is_read_without_a_full_rebuild(self) -> None:
        page = self.root / 'places/fairview_l-7c1a9f4e22.md'
        page.write_bytes(page.read_bytes()
                         + f'\nThe depot clock stopped in 1901; see [[{THOMAS}]].\n'.encode('utf-8'))
        result = self.update(changed=True)
        self.assertIn('places/fairview_l-7c1a9f4e22.md', result.data['reread'])
        self.assert_equivalent()
        page.unlink()
        self.update(changed=True)
        self.assert_equivalent()

    def test_a_settings_edit_rereads_only_the_sources_whose_files_moved(self) -> None:
        # fha.yaml reaches the index only through roots: (where each attached
        # file is looked for). Moving the documents root re-reads the sources
        # with documents, and their files now read as missing, as a rebuild
        # finds them.
        _edit(self.root / 'fha.yaml', '# fha.yaml', '# fha.yaml (edited)')
        result = self.update(changed=True)
        self.assertEqual(list(result.data['reread']), ['fha.yaml'])
        self.assert_equivalent()
        _edit(self.root / 'fha.yaml', '  documents: documents', '  documents: papers')
        self.config = load_fha_yaml(self.root)
        result = self.update(changed=True)
        moved = [r for r, why in result.data['reread'].items() if 'roots:' in why]
        self.assertTrue(moved)
        self.assertTrue(all(r.startswith('sources/') for r in moved))
        self.assert_equivalent()

    # ── Freshness, dry runs and refusals ─────────────────────────────────────

    def test_a_file_not_covered_stays_stale(self) -> None:
        _edit(self.root / ROSTER_FILE, '## Notes\n', '## Notes\nEdited.\n')
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# edited')
        self.update(MARGARET)
        self.assertFalse(index_is_fresh(self.root))
        self.update(changed=True)
        self.assertTrue(index_is_fresh(self.root))

    def test_dry_run_lists_and_changes_nothing(self) -> None:
        _edit(self.root / MARGARET_FILE, 'Margaret A. Cole', 'Margaret Anne Cole')
        db = self.root / '.cache' / 'index.sqlite'
        before = index_table_rows(db)
        manifest_before = index_manifest_path(self.root).read_bytes()
        result = self.update(changed=True, dry_run=True)
        self.assertIn(MARGARET_FILE, result.data['reread'])
        self.assertIn(LETTER_FILE, result.data['reread'])
        self.assertEqual(index_table_rows(db), before)
        self.assertEqual(index_manifest_path(self.root).read_bytes(), manifest_before)
        self.assertFalse(index_is_fresh(self.root))

    def test_nothing_changed(self) -> None:
        result = self.update(changed=True)
        self.assertTrue(result.data.get('nothing'))

    def test_unknown_id_changes_nothing(self) -> None:
        result = index.update_index(self.root, self.config, ids=['p-zzzzzzzzzz', 'nonsense'])
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(result.data['unknown_ids'], ['p-zzzzzzzzzz', 'nonsense'])

    def test_new_tools_fall_back_to_a_full_rebuild(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        with conn:
            conn.execute("UPDATE meta SET value='older' WHERE key='tools_fingerprint'")
        conn.close()
        result = index.update_index(self.root, self.config, ids=[THOMAS])
        self.assertIn('tools have changed', result.data['fallback'])
        self.assertEqual(result.data['mode'], 'full')

    def test_two_records_with_one_id_wait_for_a_full_rebuild(self) -> None:
        copy = 'people/stubs/avery__cody2_p-2bwevp9s1c.md'
        shutil.copy(self.root / CODY_FILE, self.root / copy)
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# edited')
        before = index_table_rows(self.root / '.cache' / 'index.sqlite')
        result = index.update_index(self.root, self.config, changed=True)
        self.assertIsNone(result.data['fallback'])
        self.assertEqual(result.data['deferred'], {copy: index.PENDING_DUPLICATE})
        # The rest of the update went ahead; the index still has Cody once.
        self.assertIn(MARGARET_FILE, result.data['reread'])
        after = index_table_rows(self.root / '.cache' / 'index.sqlite')
        self.assertEqual([r for r in after['persons'] if r[0] == CODY],
                         [r for r in before['persons'] if r[0] == CODY])
        # Removing the original afterwards: the copy, noted earlier, is read
        # on the next update, so Cody does not drop out of the index.
        (self.root / CODY_FILE).unlink()
        result = index.update_index(self.root, self.config, changed=True)
        self.assertIn(copy, result.data['reread'])
        self.assertEqual(result.data['deferred'], {})
        self.assert_equivalent()

    def test_waiting_copies_cost_no_extra_pass(self) -> None:
        # Five copies wait for a full rebuild. A later save is read in one
        # pass, however many wait (each used to cost a pass of its own).
        stubs = sorted((self.root / 'people/stubs').glob('*_p-*.md'))[:5]
        copies = []
        for path in stubs:
            copy = path.with_name('copy-' + path.name)
            shutil.copy(path, copy)
            copies.append(copy.relative_to(self.root).as_posix())
        first = index.update_index(self.root, self.config, changed=True)
        self.assertEqual(set(first.data['deferred']), set(copies))
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# edited')
        real = index._apply_targeted
        with mock.patch.object(index, '_apply_targeted', side_effect=real) as passes:
            result = index.update_index(self.root, self.config, changed=True)
        self.assertEqual(passes.call_count, 1)
        self.assertEqual(set(result.data['deferred']), set(copies))
        self.assertEqual(list(result.data['reread']), [MARGARET_FILE])

    def test_a_waiting_copy_is_not_counted_as_read(self) -> None:
        shutil.copy(self.root / CODY_FILE, self.root / 'people/stubs/avery__cody2_p-2bwevp9s1c.md')
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# edited')
        code, text = self.cli('--changed')
        self.assertIn('Index updated: re-read 1 file(s).', text)

    def test_catch_up_dry_run_says_it_would_rebuild(self) -> None:
        shutil.copy(self.root / CODY_FILE, self.root / 'people/stubs/avery__cody2_p-2bwevp9s1c.md')
        self.cli('--changed')
        db = self.root / '.cache' / 'index.sqlite'
        before = db.read_bytes()
        code, text = self.cli('--catch-up', '--dry-run')
        self.assertEqual(code, 0)
        self.assertIn('Would rebuild the whole index, because 1 record or file waits for '
                      'one. Nothing was changed.', text)
        self.assertEqual(db.read_bytes(), before)
        self.assertTrue(pending_rebuild_path(self.root, 'index').is_file())

    def test_a_full_rebuild_clears_what_was_waiting(self) -> None:
        shutil.copy(self.root / CODY_FILE, self.root / 'people/stubs/avery__cody2_p-2bwevp9s1c.md')
        log = pending_rebuild_path(self.root, 'index')
        index.update_index(self.root, self.config, changed=True)
        self.assertTrue(log.is_file())
        code, text = self.cli('--changed')
        self.assertIn('waits for a full index rebuild', text)
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, self.config)
        self.assertFalse(log.exists())

    def test_catch_up_rebuilds_only_when_something_waits(self) -> None:
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# edited')
        code, text = self.cli('--catch-up')
        self.assertIn('Index updated', text)
        shutil.copy(self.root / CODY_FILE, self.root / 'people/stubs/avery__cody2_p-2bwevp9s1c.md')
        self.cli('--changed')
        log = pending_rebuild_path(self.root, 'index')
        self.assertTrue(log.is_file())
        code, text = self.cli('--catch-up')
        self.assertIn('Rebuilt the whole index, because 1 record or file waited for one', text)
        self.assertFalse(log.exists())
        log.parent.mkdir(exist_ok=True)
        log.write_bytes(b'garbage')   # damaged: read as everything waiting
        code, text = self.cli('--catch-up')
        self.assertIn('the list of what was waiting was damaged', text)
        self.assertFalse(log.exists())

    def test_paths_a_command_wrote(self) -> None:
        # The call a write command makes: the files it just wrote, a
        # generated companion among them, which the manifest does not watch.
        profile = self.root / THOMAS_FILE
        _edit(profile, 'sex: M', 'sex: M\n# checked')
        companion = profile.with_name('hartley__thomas_edward_view_timeline_p-de957bcda1.md')
        result = index.update_index(self.root, self.config, paths=[profile, companion])
        self.assertIsNone(result.data['fallback'])
        self.assertEqual(result.data['reread'][THOMAS_FILE], 'written by this command')
        self.assert_equivalent()

    def test_upsert_person(self) -> None:
        _edit(self.root / THOMAS_FILE, 'sex: M', 'sex: M\n# checked')
        self.assertEqual(index.upsert_person(self.root, self.config, THOMAS), 'indexed')
        self.assertEqual(index.upsert_person(self.root, self.config, 's-9w8v7t6s5r'),
                         'invalid_id')
        self.assertEqual(index.upsert_person(self.root, self.config, 'p-zzzzzzzzzz'),
                         'not_found')
        self.assert_equivalent()

    def test_cli_dry_run_says_what_and_why(self) -> None:
        _edit(self.root / MARGARET_FILE, 'Margaret A. Cole', 'Margaret Anne Cole')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = index._standalone_main(
                ['--root', str(self.root), MARGARET, '--dry-run'])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn('Would re-read:', text)
        self.assertIn(f'{MARGARET_FILE}: you named {MARGARET}', text)
        self.assertIn('Nothing was changed.', text)

    def test_cli_says_when_it_rebuilds_everything(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        with conn:
            conn.execute("UPDATE meta SET value='older' WHERE key='tools_fingerprint'")
        conn.close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            index._standalone_main(['--root', str(self.root), '--changed'])
        self.assertIn('Rebuilt the whole index, because the tools have changed',
                      out.getvalue())

    def cli(self, *args) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = index._standalone_main(['--root', str(self.root), *args])
        return code, out.getvalue() + err.getvalue()

    # ── Review round (#663) ──────────────────────────────────────────────────

    def assert_falls_back(self, result, reason: str) -> None:
        """Two files hold one id (#699): the update finds the copy, leaves
        the files involved as the index had them, notes them for the next
        full rebuild instead of running one, and that rebuild clears the
        note."""
        self.assertIsNone(result.data['fallback'], 'expected no full rebuild')
        self.assertTrue(any(reason in why for why in result.data['duplicates']),
                        result.data['duplicates'])
        deferred = result.data['deferred']
        self.assertTrue(deferred)
        self.assertEqual(set(deferred.values()), {index.PENDING_DUPLICATE})
        log = pending_rebuild_path(self.root, 'index')
        _header, entries = pending_rebuild_read(log)
        self.assertEqual({e for e, _r in entries}, set(deferred))
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, self.config)
        self.assertFalse(log.exists())

    def test_dry_run_leaves_the_index_file_untouched(self) -> None:
        # A preview must not touch the file `photoindex` and the freshness
        # checks read the time of.
        _edit(self.root / MARGARET_FILE, 'Margaret A. Cole', 'Margaret Anne Cole')
        db = self.root / '.cache' / 'index.sqlite'
        before = (db.read_bytes(), db.stat().st_mtime_ns)
        self.update(MARGARET, dry_run=True)
        self.assertEqual((db.read_bytes(), db.stat().st_mtime_ns), before)

    def test_a_copied_source_keeping_its_id_waits_for_a_full_rebuild(self) -> None:
        # A source record copied by hand as the start of a new one, its id
        # left in place: the index holds one of the two, and only a full
        # rebuild settles which, so the copy's edit must not take the
        # other's claims with it.
        roster = (self.root / ROSTER_FILE).read_text(encoding='utf-8')
        copy = self.root / 'sources/other/lodge-roster-1883-copy.md'
        copy.write_bytes(roster.replace('c-4q2p9k3n7m', 'c-4q2p9k3n7x')
                         .replace('c-4dx3aydmwk', 'c-4dx3aydmwx')
                         .replace('c-bfsjthr6sy', 'c-bfsjthr6sx').encode('utf-8'))
        index.build_index(self.root, self.config)
        _edit(copy, 'created: 2026-06-29', 'created: 2026-06-29\n# edited')
        self.assert_falls_back(index.update_index(self.root, self.config, changed=True),
                               'two source records share the id s-3m7k9n2p4q')

    def test_a_copied_person_keeping_its_id_waits_for_a_full_rebuild(self) -> None:
        text = (self.root / CODY_FILE).read_text(encoding='utf-8')
        (self.root / 'people/stubs/avery__cody2_p-2bwevp9s1c.md').write_bytes(
            text.replace('Cody', 'Codie').encode('utf-8'))
        index.build_index(self.root, self.config)
        _edit(self.root / CODY_FILE, 'living: false', 'living: false\n# checked')
        self.assert_falls_back(index.update_index(self.root, self.config, changed=True),
                               'two person records share the id p-2bwevp9s1c')

    def test_a_claim_id_in_two_sources_waits_for_a_full_rebuild(self) -> None:
        roster = (self.root / ROSTER_FILE).read_text(encoding='utf-8')
        block = roster[roster.index('- value: Member,'):roster.index('\n- value: Charley')]
        (self.root / 'sources/aaa').mkdir()
        (self.root / 'sources/aaa/lodge-copy_s-9w8v7t6s5x.md').write_bytes((
            "---\nid: s-9w8v7t6s5x\ntitle: Lodge note copied from the roster\n"
            "source_type: other\n---\n\n## Claims\n```yaml\n" + block + "\n```\n"
        ).encode('utf-8'))
        index.build_index(self.root, self.config)
        _edit(self.root / ROSTER_FILE, 'created: 2026-06-29', 'created: 2026-06-29\n# again')
        self.assert_falls_back(index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q']),
                               'two source records hold the claim id c-4q2p9k3n7m')

    def test_a_working_answer_id_in_two_files_waits_for_a_full_rebuild(self) -> None:
        q = self.root / 'notes/questions.md'
        q.write_bytes((q.read_text(encoding='utf-8') + (
            '\n## Q: When did the Hartleys settle in Fairview? (shared copy)\n'
            '- origin: human\n- status: open\n- refs: [p-cd795c61e0]\n'
            '- id: h-3f2a8c1d04\n- guess: by 1870\n- basis: copied\n'
            '- verify: the 1870 census\n')).encode('utf-8'))
        index.build_index(self.root, self.config)
        research = self.root / THOMAS_FILE.replace('_p-de957bcda1', '_research_p-de957bcda1')
        text = research.read_text(encoding='utf-8')
        research.write_bytes((text + '\nChecked again.\n').encode('utf-8'))
        self.assert_falls_back(index.update_index(self.root, self.config, changed=True),
                               'working-answer id h-3f2a8c1d04')

    def test_a_source_renamed_without_its_id_is_found_by_its_id_line(self) -> None:
        (self.root / ROSTER_FILE).rename(self.root / 'sources/other/lodge roster.md')
        result = self.update('s-3m7k9n2p4q')
        self.assertIn('sources/other/lodge roster.md', result.data['reread'])
        self.assertIn('moved', result.data['reread'][ROSTER_FILE])
        self.assert_equivalent()

    def test_a_person_and_an_event_renamed_without_their_ids(self) -> None:
        (self.root / CODY_FILE).rename(self.root / 'people/stubs/cody.md')
        wedding = self.root / 'events/hartley-cole-wedding_e-5h4rq3mh5j.md'
        wedding.rename(self.root / 'events/the wedding.md')
        result = self.update(CODY, 'e-5h4rq3mh5j')
        self.assertIn('people/stubs/cody.md', result.data['reread'])
        self.assert_equivalent()

    def test_a_dry_run_of_a_full_rebuild_previews_its_exit(self) -> None:
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: [F')
        _edit(self.root / 'fha.yaml', '# fha.yaml', '# fha.yaml (edited)')
        db = self.root / '.cache' / 'index.sqlite'
        before = db.read_bytes()
        dry, dry_text = self.cli('--changed', '--dry-run')
        self.assertEqual(db.read_bytes(), before)
        self.assertIn('Nothing was changed', dry_text)
        live, _text = self.cli('--changed')
        self.assertEqual((dry, live), (1, 1))

    def test_an_unknown_id_is_reported_beside_a_place_id(self) -> None:
        code, text = self.cli(MARGARET, 'l-7c1a9f4e22', 'p-zzzzzzzzzz', '--dry-run')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('No record has the id p-zzzzzzzzzz', text)
        result = index.update_index(self.root, self.config,
                                    ids=['l-7c1a9f4e22', 'p-zzzzzzzzzz'])
        self.assertEqual(result.data['unknown_ids'], ['p-zzzzzzzzzz'])

    def test_source_flag_with_dry_run_previews(self) -> None:
        code, text = self.cli('--source', 's-3m7k9n2p4q', '--dry-run')
        self.assertEqual(code, 0)
        self.assertIn(f'{ROSTER_FILE}: you named s-3m7k9n2p4q', text)

    def test_an_unknown_id_builds_nothing_without_a_usable_index(self) -> None:
        # With no index, or one from older tools, a mistyped id must still
        # be reported before the full rebuild those cases otherwise take.
        cache = self.root / '.cache'
        db = cache / 'index.sqlite'
        conn = sqlite3.connect(str(db))
        with conn:
            conn.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        conn.close()
        old = db.read_bytes()
        code, text = self.cli('p-zzzzzzzzzz')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('No record has the id p-zzzzzzzzzz', text)
        self.assertEqual(db.read_bytes(), old)

        shutil.rmtree(cache)
        code, text = self.cli(MARGARET, 'p-zzzzzzzzzz', 'c-zzzzzzzzzz')
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('p-zzzzzzzzzz, c-zzzzzzzzzz', text)
        self.assertFalse(db.exists())

        # A real id, a claim id and a renamed file are found on disk, and
        # the full rebuild goes ahead.
        (self.root / CODY_FILE).rename(self.root / 'people/stubs/cody.md')
        result = index.update_index(self.root, self.config,
                                    ids=[MARGARET, CODY, 'c-4q2p9k3n7m', 'l-7c1a9f4e22'])
        self.assertEqual(result.data['fallback'], 'there is no index yet')
        self.assertTrue(db.exists())

    def test_a_missing_or_partial_manifest_says_so(self) -> None:
        index_manifest_path(self.root).unlink()
        result = index.update_index(self.root, self.config, ids=[MARGARET])
        self.assertIn('no record of which files', result.data['fallback'])
        index_manifest_path(self.root).unlink()
        # The older one-source update patches together a partial list.
        self.assertEqual(index.upsert_source(self.root, self.config, 's-3m7k9n2p4q'), 'indexed')
        result = index.update_index(self.root, self.config, changed=True)
        self.assertIn('is incomplete', result.data['fallback'])
        self.assert_equivalent()

    def test_nothing_changed_says_what_is_not_watched(self) -> None:
        code, text = self.cli('--changed')
        self.assertEqual(code, 0)
        self.assertIn('No record file has changed since the last update', text)
        self.assertIn('fha index s-<id>', text)

    # ── Family relationships after a targeted update ─────────────────────────

    def _new_source(self, sid: str, claims: str) -> None:
        (self.root / f'sources/other/family-note_{sid}.md').write_bytes((
            f'---\nid: {sid}\ntitle: A family note\nsource_type: other\n---\n\n'
            f'## Claims\n```yaml\n{claims}```\n').encode('utf-8'))

    def assert_relationships_match(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            self.assertTrue(conn.execute('SELECT COUNT(*) FROM relationships').fetchone()[0])
        finally:
            conn.close()
        self.assert_equivalent()

    def test_a_parent_claim_added(self) -> None:
        # Cody gains a second father on a new record: a half-sibling tie to
        # every other child of either parent changes with it.
        self._new_source('s-9w8v7t6s6a', (
            '- value: Cody is a son of Thomas\n  id: c-9w8v7t6s6b\n  type: relationship\n'
            f'  persons: [{CODY}, {THOMAS}]\n  roles: {{child: {CODY}, parent: {THOMAS}}}\n'
            '  status: accepted\n  reviewed: 2026-12-04\n  confidence: low\n'))
        self.update('s-9w8v7t6s6a')
        self.assert_relationships_match()

    def test_a_parent_claim_negated(self) -> None:
        proof = self.root / 'sources/proofs/thomas-hartley-parentage_s-3p8v6n0d5t.md'
        _edit(proof, '  subtype: biological', '  subtype: biological\n  negated: true')
        self.update('c-2e6b1f9c45')
        self.assert_relationships_match()

    def test_a_spouse_added_with_a_step_child(self) -> None:
        # Thomas marries again; her son from before becomes his step-son, and
        # her new child with Thomas a half-sibling of his first children.
        self._new_source('s-9w8v7t6s6c', (
            '- value: Thomas marries Louisa\n  id: c-9w8v7t6s6d\n  type: marriage\n'
            f'  persons: [{THOMAS}, p-nf819w33dy]\n  date: 1902\n'
            '  status: accepted\n  reviewed: 2026-12-04\n  confidence: medium\n'
            '- value: Charley is Louisa\'s son\n  id: c-9w8v7t6s6e\n  type: relationship\n'
            '  persons: [p-ajnng40q36, p-nf819w33dy]\n'
            '  roles: {child: p-ajnng40q36, parent: p-nf819w33dy}\n'
            '  status: accepted\n  reviewed: 2026-12-04\n  confidence: medium\n'
            '- value: Cody is a son of Thomas and Louisa\n  id: c-9w8v7t6s6f\n'
            f'  type: relationship\n  persons: [{CODY}, {THOMAS}, p-nf819w33dy]\n'
            f'  roles: {{child: {CODY}, parent: [{THOMAS}, p-nf819w33dy]}}\n'
            '  status: accepted\n  reviewed: 2026-12-04\n  confidence: low\n'
            '- value: Louisa died\n  id: c-9w8v7t6s6g\n  type: death\n'
            '  persons: [p-nf819w33dy]\n  date: 1910\n'
            '  status: accepted\n  reviewed: 2026-12-04\n  confidence: medium\n'))
        self.update(changed=True)
        self.assert_relationships_match()

    def test_a_merge_moves_relationships(self) -> None:
        # Margaret, a wife and mother, merged into Louisa: every edge moves.
        _edit(self.root / MARGARET_FILE, 'sex: F',
              'sex: F\nstatus: merged\nmerged_into: p-nf819w33dy')
        self.update(MARGARET)
        self.assert_relationships_match()

    def test_a_person_with_relationships_deleted(self) -> None:
        (self.root / MARGARET_FILE).unlink()
        self.update(MARGARET)
        self.assert_relationships_match()

    # The family graph is recalculated only when a re-read source held a
    # claim it is made from, before or after the change.

    def _derived(self, *ids, **kw) -> int:
        """Update the index; how many times the graph was recalculated."""
        with mock.patch.object(index, '_derive_relationships',
                               wraps=index._derive_relationships) as derive:
            self.update(*ids, **kw)
        return derive.call_count

    def test_an_accepted_parent_claim_disputed(self) -> None:
        proof = self.root / 'sources/proofs/thomas-hartley-parentage_s-3p8v6n0d5t.md'
        text = proof.read_text(encoding='utf-8')
        at = text.index('c-2e6b1f9c45')
        status = text.index('status: accepted', at)
        proof.write_bytes((text[:status] + 'status: disputed'
                           + text[status + len('status: accepted'):]).encode('utf-8'))
        self.assertEqual(self._derived('c-2e6b1f9c45'), 1)
        self.assert_relationships_match()

    def test_a_suggested_parent_claim_accepted_later(self) -> None:
        claim = ('- value: Cody is a son of Thomas\n  id: c-9w8v7t6s6b\n  type: relationship\n'
                 f'  persons: [{CODY}, {THOMAS}]\n  roles: {{child: {CODY}, parent: {THOMAS}}}\n'
                 '  status: suggested\n  confidence: low\n')
        self._new_source('s-9w8v7t6s6a', claim)
        self.assertEqual(self._derived('s-9w8v7t6s6a'), 0)
        self.assert_relationships_match()
        source = next((self.root / 'sources').rglob('*s-9w8v7t6s6a*.md'))
        _edit(source, 'status: suggested', 'status: accepted')
        self.assertEqual(self._derived('s-9w8v7t6s6a'), 1)
        self.assert_relationships_match()

    def test_a_residence_claim_leaves_the_graph_alone(self) -> None:
        self._new_source('s-9w8v7t6s6c', (
            '- value: Thomas lives in Fairview\n  id: c-9w8v7t6s6d\n  type: residence\n'
            f'  persons: [{THOMAS}]\n  date: 1902\n'
            '  status: accepted\n  reviewed: 2026-12-04\n  confidence: medium\n'))
        self.assertEqual(self._derived('s-9w8v7t6s6c'), 0)
        self.assert_relationships_match()
        (next((self.root / 'sources').rglob('*s-9w8v7t6s6c*.md'))).unlink()
        self.assertEqual(self._derived(changed=True), 0)
        self.assert_relationships_match()

    def _move_roster_claim_to_bible(self) -> Path:
        bible = self.root / 'sources/other/castle-family-bible-register_s-7xzcj5506r.md'
        roster = (self.root / ROSTER_FILE).read_text(encoding='utf-8')
        start = roster.index('- value: Member,')
        block = roster[start:roster.index('\n- value:', start + 5) + 1]
        (self.root / ROSTER_FILE).write_bytes(roster.replace(block, '').encode('utf-8'))
        text = bible.read_text(encoding='utf-8')
        at = text.index('```yaml\n') + len('```yaml\n')
        bible.write_bytes((text[:at] + block + '\n' + text[at:]).encode('utf-8'))
        return bible

    def test_a_claim_refiled_to_another_source_is_followed(self) -> None:
        # A claim cut from the lodge roster and pasted into the family Bible
        # is a move, not a copy: both sources are re-read, no full rebuild.
        for ids in (['c-4q2p9k3n7m'], ['s-3m7k9n2p4q']):
            with self.subTest(ids=ids):
                self.tearDown()
                self.setUp()
                bible = self._move_roster_claim_to_bible()
                result = self.update(*ids)
                rel = _posix_rel(bible, self.root)
                self.assertEqual(result.data['reread'][rel],
                                 'it now holds c-4q2p9k3n7m, which moved here')
                self.assert_equivalent()

    def test_a_question_moved_into_the_questions_file_is_followed(self) -> None:
        research = self.root / THOMAS_FILE.replace('_p-de957bcda1', '_research_p-de957bcda1')
        text = research.read_text(encoding='utf-8')
        start = text.index('## Q: When did the Hartleys settle in Fairview?')
        end = text.find('\n## ', start + 5)
        block = text[start:] if end == -1 else text[start:end + 1]
        research.write_bytes(text.replace(block, '').encode('utf-8'))
        q = self.root / 'notes/questions.md'
        q.write_bytes((q.read_text(encoding='utf-8') + '\n' + block).encode('utf-8'))
        result = self.update(THOMAS)
        self.assertEqual(result.data['reread']['notes/questions.md'],
                         'it now holds h-3f2a8c1d04, which moved here')
        self.assert_equivalent()

    def test_a_copied_id_in_other_yaml_forms_waits_for_a_full_rebuild(self) -> None:
        # `id : s-…`, `"id": …` and a claim pasted as a flow mapping are the
        # same id to YAML, so the copy must be found in each form.
        roster = (self.root / ROSTER_FILE).read_text(encoding='utf-8')
        cases = {
            'spaced key': ('sources/other/lodge copy.md', roster.replace(
                'id: s-3m7k9n2p4q', 'id : s-3m7k9n2p4q', 1).replace('c-4q2p9k3n7m', 'c-4q2p9k3n7x').replace('c-4dx3aydmwk', 'c-4dx3aydmwx')
                .replace('c-bfsjthr6sy', 'c-bfsjthr6sx'), 'share the id s-3m7k9n2p4q'),
            'flow mapping': ('sources/aaa/lodge-note_s-9w8v7t6s5x.md', (
                '---\nid: s-9w8v7t6s5x\ntitle: Lodge note\nsource_type: other\n---\n\n'
                '## Claims\n```yaml\n- {"id": c-4q2p9k3n7m, value: Member, type: relationship,'
                ' persons: [p-ajnng40q36], status: accepted, date: 1882}\n```\n'),
                'hold the claim id c-4q2p9k3n7m'),
        }
        for label, (rel, text, reason) in cases.items():
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                (self.root / rel).parent.mkdir(exist_ok=True)
                (self.root / rel).write_bytes(text.encode('utf-8'))
                index.build_index(self.root, self.config)
                _edit(self.root / ROSTER_FILE, 'created: 2026-06-29',
                      'created: 2026-06-29\n# again')
                self.assert_falls_back(
                    index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q']), reason)

    def test_a_corrected_transcript_is_read_by_its_source_id(self) -> None:
        transcript = (self.root / 'documents/census/'
                      '1880-census-fairview-hartley-household_s-4f5f215e60.txt')
        transcript.write_bytes(transcript.read_bytes() + b'\nCorrected: a boarder.\n')
        self.update('s-4f5f215e60')
        self.assert_equivalent()

    # ── Copies found after an earlier update noted every file's ids ──────────
    # Saving one claim used to read every source file to make sure no other
    # file holds the same id. The ids are now noted with each file's time and
    # size, and only files saved since are read; a copy must still be found
    # however it arrived.

    def _note_every_file(self) -> None:
        """An update of the letter: it looks at every source and person file
        and notes their ids, as a write command's catch-up does."""
        _edit(self.root / LETTER_FILE, 'created: 2026-12-04', 'created: 2026-12-04\n# read')
        _edit(self.root / THOMAS_FILE, 'living: false', 'living: false\n# read')
        _backdate(self.root / LETTER_FILE, self.root / THOMAS_FILE)
        self.update('s-9w8v7t6s5r', THOMAS)
        self.assertGreater(_noted_files(self.root, 'sources'), 5)
        self.assertGreater(_noted_files(self.root, 'people'), 5)

    def _roster_copy(self, sid: str = 's-3m7k9n2p4q') -> bytes:
        roster = (self.root / ROSTER_FILE).read_text(encoding='utf-8')
        return (roster.replace('id: s-3m7k9n2p4q', f'id: {sid}', 1)
                .replace('c-4q2p9k3n7m', 'c-4q2p9k3n7x').replace('c-4dx3aydmwk', 'c-4dx3aydmwx')
                .replace('c-bfsjthr6sy', 'c-bfsjthr6sx').encode('utf-8'))

    def test_a_copy_pasted_after_the_ids_were_noted_waits_for_a_full_rebuild(self) -> None:
        self._note_every_file()
        (self.root / 'sources/aaa').mkdir()
        (self.root / 'sources/aaa/roster copy.md').write_bytes(
            self._roster_copy('S-3M7K9N2P4Q'))   # the id typed in capitals
        _edit(self.root / ROSTER_FILE, 'created: 2026-06-29', 'created: 2026-06-29\n# again')
        self.assert_falls_back(index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q']),
                               'two source records share the id s-3m7k9n2p4q')

    def test_a_noted_copy_moved_to_another_folder_waits_for_a_full_rebuild(self) -> None:
        # The copy is on disk (not yet indexed) when the ids are noted, then
        # moved: its new path was never noted, so it is read.
        (self.root / 'sources/other/roster copy.md').write_bytes(self._roster_copy())
        self._note_every_file()
        (self.root / 'sources/aaa').mkdir()
        (self.root / 'sources/other/roster copy.md').rename(self.root / 'sources/aaa/moved.md')
        _edit(self.root / ROSTER_FILE, 'created: 2026-06-29', 'created: 2026-06-29\n# again')
        self.assert_falls_back(index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q']),
                               'two source records share the id s-3m7k9n2p4q')

    def test_a_noted_file_edited_into_a_copy_waits_for_a_full_rebuild(self) -> None:
        # A file noted without the id gains it later: its time changed, so
        # it is read again.
        self._note_every_file()
        census = self.root / 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
        _edit(census, '```yaml\n', '```yaml\n- {id: c-4q2p9k3n7m, value: Member, '
              'type: occupation, persons: [p-ajnng40q36], status: suggested}\n')
        _edit(self.root / ROSTER_FILE, 'created: 2026-06-29', 'created: 2026-06-29\n# again')
        self.assert_falls_back(index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q']),
                               'two source records hold the claim id c-4q2p9k3n7m')

    def test_a_file_written_with_a_copied_id_waits_for_a_full_rebuild(self) -> None:
        # The copy is the very file the command wrote.
        self._note_every_file()
        written = self.root / 'sources/other/roster-again_s-3m7k9n2p4q.md'
        written.write_bytes(self._roster_copy())
        self.assert_falls_back(index.update_index(self.root, self.config, paths=[written]),
                               'two source records share the id s-3m7k9n2p4q')

    def test_a_copied_person_after_the_ids_were_noted_waits_for_a_full_rebuild(self) -> None:
        self._note_every_file()
        text = (self.root / CODY_FILE).read_text(encoding='utf-8')
        (self.root / 'people/aaa').mkdir()
        (self.root / 'people/aaa/cody.md').write_bytes(
            text.replace('Cody', 'Codie').encode('utf-8'))
        _edit(self.root / CODY_FILE, 'living: false', 'living: false\n# checked')
        self.assert_falls_back(index.update_index(self.root, self.config, ids=[CODY]),
                               'two person records share the id p-2bwevp9s1c')

    def test_a_preview_writes_nothing_in_the_cache_folder(self) -> None:
        # `--dry-run` writes, moves and deletes nothing (AGENTS_TOOLING): the
        # noted-ids cache is read if it is there, never created or saved.
        cache = self.root / '.cache'
        (cache / 'index-id-lines.sqlite').unlink(missing_ok=True)

        def listing():
            return sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns)
                          for p in cache.iterdir())

        before = listing()
        result = index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q'],
                                    dry_run=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(listing(), before)
        # With the cache already there, a preview still changes nothing in it.
        self._note_every_file()
        before = listing()
        index.update_index(self.root, self.config, ids=['s-3m7k9n2p4q'], dry_run=True)
        self.assertEqual(listing(), before)

    def test_a_preview_in_a_folder_named_with_a_hash_creates_nothing_outside(self) -> None:
        # "Family Archive #2": an unquoted '#' cut the read-only URI before
        # `mode=ro`, so sqlite created an empty file at the cut-off path.
        self._note_every_file()
        parent = self.root.parent / 'box'
        parent.mkdir()
        hashed = parent / 'family archive #2'
        shutil.copytree(self.root, hashed)
        before = sorted(p.name for p in parent.iterdir())
        result = index.update_index(hashed, self.config, ids=['s-3m7k9n2p4q'], dry_run=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(sorted(p.name for p in parent.iterdir()), before)

    def test_a_file_that_would_not_open_is_read_again_once_it_does(self) -> None:
        # A sync tool or virus scanner holds the letter while its ids are
        # noted. Once it lets go the file's size and time are unchanged, so a
        # noted "no ids" would hide a twin id in it for good.
        import builtins
        letter = self.root / LETTER_FILE
        _backdate(letter)
        ids = sorted(_declared_ids(self.root, 'sources'))
        locked = os.path.normcase(str(letter))
        real_open = builtins.open

        def locked_open(file, *args, **kwargs):
            if (isinstance(file, (str, os.PathLike))
                    and os.path.normcase(os.fspath(file)) == locked):
                raise PermissionError(13, 'The file is in use', os.fspath(file))
            return real_open(file, *args, **kwargs)

        with mock.patch('builtins.open', locked_open):
            index._files_declaring(self.root, 'sources', ids)
        self.assertEqual(index._files_declaring(self.root, 'sources', ids),
                         _files_declaring_by_reading(self.root, 'sources', ids))

    def test_noted_ids_answer_as_reading_every_file(self) -> None:
        # The noted answer for every id in the archive (and a few that hold
        # none) equals reading every file, before and after files are added,
        # edited, moved and deleted.
        def check(label: str) -> None:
            for top in ('people', 'sources', 'events'):
                ids = _declared_ids(self.root, top) | {'s-0000000000', 'c-4q2p9k3n7'}
                for chunk in (sorted(ids), *([i] for i in sorted(ids))):
                    with self.subTest(label, top=top, ids=chunk[:2]):
                        self.assertEqual(index._files_declaring(self.root, top, chunk),
                                         _files_declaring_by_reading(self.root, top, chunk))

        _backdate(self.root / LETTER_FILE)
        check('first look')
        self.assertGreater(_noted_files(self.root, 'sources'), 5)
        check('noted')
        (self.root / 'sources/other/roster copy.md').write_bytes(self._roster_copy())
        (self.root / LETTER_FILE).rename(self.root / 'sources/other/letter.md')
        (self.root / MARGARET_FILE).unlink()
        _edit(self.root / CODY_FILE, 'living: false',
              'living: false\nnote: {"id" : c-4q2p9k3n7m-old, ID: p-2d08y5p5y1}')
        check('after edits, read')
        _backdate(self.root / CODY_FILE, self.root / 'sources/other/roster copy.md')
        check('after edits, noted')


def _backdate(*paths: Path) -> None:
    """Date these files a minute back, as if saved a while ago: a file saved
    within the last two seconds is never trusted by its time."""
    for path in paths:
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns - 60_000_000_000))


def _noted_files(root: Path, top: str) -> int:
    """How many files under `top` have their ids noted."""
    conn = sqlite3.connect(str(root / '.cache' / 'index-id-lines.sqlite'))
    try:
        return conn.execute('SELECT COUNT(*) FROM id_lines WHERE top = ?', (top,)).fetchone()[0]
    finally:
        conn.close()


def _declared_ids(root: Path, top: str) -> set[str]:
    import re
    ids: set[str] = set()
    for path in (root / top).rglob('*.md'):
        ids |= set(re.findall(r'\b[a-z]-[0-9a-z]{10}\b', path.read_text(encoding='utf-8').lower()))
    return ids


def _files_declaring_by_reading(root: Path, top: str, ids) -> dict:
    """`_files_declaring` as it was before ids were noted: every file read."""
    import re
    from _lib import normalize_id, parse_filename, walk_files
    wanted = sorted({normalize_id(str(i)) for i in ids if i})
    pattern = re.compile(
        rb'(?<![\w-])["\']?id["\']?[ \t]*:[ \t]*["\']?('
        + b'|'.join(re.escape(w.encode('ascii', 'ignore')) for w in wanted) + rb')\b')
    found: dict = {}
    for path in walk_files(root / top, suffix='.md'):
        hits = set()
        parsed = parse_filename(path)
        if parsed and normalize_id(parsed.get('id_str') or '') in wanted:
            hits.add(normalize_id(parsed['id_str']))
        hits |= {m.group(1).decode('ascii') for m in pattern.finditer(path.read_bytes().lower())}
        if hits:
            found[path] = hits
    return found


class ReportRefreshTests(unittest.TestCase):
    """`fha report` brings the index up to date with `index.refresh_index`:
    only the records changed since the index last read them, plus the files
    a full rebuild would warn about, read again every time so the report
    shows the rebuild's notes at the top until the file is fixed (#699: no
    full rebuild for that). Each test checks the index against a full
    rebuild and the warnings against the ones a rebuild gives."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_class = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp_class.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', cls.template,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        (cls.template / LETTER_FILE).write_bytes(_LETTER.encode('utf-8'))
        index.build_index(cls.template, load_fha_yaml(cls.template))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp_class.cleanup()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(self.template, self.root)
        self.config = load_fha_yaml(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def warn_files(self) -> list[str] | None:
        """The files the index says a full rebuild would warn about."""
        return index._index_warn_files(self.root / '.cache' / 'index.sqlite')

    def refresh(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return index.refresh_index(self.root, self.config)

    def rebuild_messages(self) -> list[str]:
        """What a full rebuild says now (it changes no row: same files)."""
        with contextlib.redirect_stdout(io.StringIO()):
            return [m.text for m in index.build_index(self.root, self.config).messages]

    def add_birth(self) -> None:
        _edit(self.root / THOMAS_FILE, 'living: false\n', "living: false\nbirth: '1851'\n")

    def break_letter(self) -> None:
        _edit(self.root / LETTER_FILE, '- value: Margaret writes from Fairview',
              '- value: [Margaret writes from Fairview')

    def test_clean_archive_rereads_only_the_edited_record(self) -> None:
        self.assertEqual(self.warn_files(), [])
        self.add_birth()
        result = self.refresh()
        self.assertEqual(result.data['mode'], 'targeted')
        self.assertIn(THOMAS_FILE, result.data['reread'])
        self.assertEqual(result.messages, [])
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_nothing_changed_reads_nothing(self) -> None:
        result = self.refresh()
        self.assertTrue(result.data.get('nothing'), result.data)

    def test_a_place_warning_repeats_on_every_refresh(self) -> None:
        places = self.root / 'places' / 'places.yaml'
        _edit(places, 'coords: [39.8, -95.6]', 'coords: "39.8, -95.6"')
        first = self.refresh()       # places.yaml changed: read again, no rebuild
        self.assertEqual(first.data['mode'], 'targeted')
        self.assertTrue(first.messages)
        self.assertEqual(self.warn_files(), ['places/places.yaml'])
        again = self.refresh()       # nothing changed, and still the warning
        self.assertEqual(again.data['mode'], 'targeted')
        self.assertEqual([m.text for m in again.messages],
                         [m.text for m in first.messages])
        self.assertEqual([m.text for m in again.messages], self.rebuild_messages())
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_broken_record_keeps_its_note_until_it_is_fixed(self) -> None:
        self.break_letter()
        first = self.refresh()
        self.assertEqual(first.data['mode'], 'targeted')
        texts = [m.text for m in first.messages]
        self.assertTrue(any(LETTER_FILE in t for t in texts), texts)
        self.assertEqual(texts, self.rebuild_messages())
        again = self.refresh()       # unchanged since: the note is still shown
        self.assertEqual([m.text for m in again.messages], texts)
        # Fixed: a rebuild clears the note, and the next edit is targeted.
        _edit(self.root / LETTER_FILE, '- value: [Margaret writes from Fairview',
              '- value: Margaret writes from Fairview')
        fixed = self.refresh()
        self.assertEqual(fixed.messages, [])
        self.assertEqual(self.warn_files(), [])
        self.add_birth()
        self.assertEqual(self.refresh().data['mode'], 'targeted')
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_write_command_that_meets_a_broken_record_marks_the_index(self) -> None:
        # The record breaks and a write command's catch-up re-reads it; the
        # report afterwards still gives the rebuild's note.
        self.break_letter()
        with contextlib.redirect_stdout(io.StringIO()):
            index.update_index(self.root, self.config, changed=True)
        self.assertEqual(self.warn_files(), [LETTER_FILE])
        result = self.refresh()
        self.assertEqual(result.data['mode'], 'targeted')
        self.assertTrue(any(LETTER_FILE in m.text for m in result.messages))
        self.assertEqual([m.text for m in result.messages], self.rebuild_messages())

    def test_a_source_upsert_that_meets_a_broken_record_marks_the_index(self) -> None:
        self.break_letter()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                index.upsert_source(self.root, self.config, 's-9w8v7t6s5r'), 'indexed')
        self.assertEqual(self.warn_files(), [LETTER_FILE])

    def test_an_index_from_older_tools_is_rebuilt(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            with conn:
                conn.execute('DELETE FROM meta WHERE key=?', (index._WARN_FILES_KEY,))
        finally:
            conn.close()
        self.assertEqual(self.refresh().data['mode'], 'full')
        self.assertEqual(self.warn_files(), [])

    # ── What a rebuild reads outside the record files ────────────────────────

    INBOX_NOTE = 'inbox/great-grandfathers-civil-war-letter.notes.md'
    TIMELINE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
                'hartley__thomas_edward_view_timeline_p-de957bcda1.md')
    CENSUS = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
    CENSUS_TEXT = 'documents/census/1880-census-fairview-hartley-household_s-4f5f215e60.txt'

    def citing(self, pid: str, rel: str) -> int:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return conn.execute('SELECT COUNT(*) FROM citations WHERE token=? AND path=?',
                                (pid, str(Path(rel)))).fetchone()[0]
        finally:
            conn.close()

    def assert_refresh_matches_rebuild(self) -> None:
        result = self.refresh()
        self.assertEqual(result.data['mode'], 'targeted', result.data.get('fallback'))
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_deleted_inbox_note_loses_its_links(self) -> None:
        self.assertEqual(self.citing('p-075114a0f8', self.INBOX_NOTE), 1)
        (self.root / self.INBOX_NOTE).unlink()
        self.assert_refresh_matches_rebuild()
        self.assertEqual(self.citing('p-075114a0f8', self.INBOX_NOTE), 0)

    def test_an_edited_inbox_note_is_read_again(self) -> None:
        path = self.root / self.INBOX_NOTE
        path.write_bytes(path.read_bytes() + f'\nSee also [[{THOMAS}]].\n'.encode('utf-8'))
        self.assert_refresh_matches_rebuild()
        self.assertEqual(self.citing(THOMAS, self.INBOX_NOTE), 1)

    def test_a_new_note_in_the_documents_folder_is_read(self) -> None:
        rel = 'documents/a-note-on-the-farm.md'
        (self.root / rel).write_bytes(f'Thomas [[{THOMAS}]] bought it.\n'.encode('utf-8'))
        self.assert_refresh_matches_rebuild()
        self.assertEqual(self.citing(THOMAS, rel), 1)

    def test_an_edited_start_here_is_read_again(self) -> None:
        path = self.root / 'START_HERE.md'
        path.write_bytes(path.read_bytes() + f'\nAsk about [[{MARGARET}]].\n'.encode('utf-8'))
        self.assert_refresh_matches_rebuild()

    def test_a_regenerated_timeline_is_read_again(self) -> None:
        path = self.root / self.TIMELINE
        path.write_bytes(path.read_bytes() + f'\n- 1890 - see [[{MARGARET}]]\n'.encode('utf-8'))
        self.assert_refresh_matches_rebuild()

    def test_a_deleted_timeline_is_forgotten(self) -> None:
        (self.root / self.TIMELINE).unlink()
        self.assert_refresh_matches_rebuild()

    def test_a_corrected_transcript_is_read_again(self) -> None:
        path = self.root / self.CENSUS_TEXT
        path.write_bytes(path.read_bytes() + b'\nMarginal note: Larkspur Road.\n')
        result = self.refresh()
        self.assertIn(self.CENSUS, result.data['reread'])
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_document_that_goes_missing_or_comes_back_is_noticed(self) -> None:
        path = self.root / self.CENSUS_TEXT
        text = path.read_bytes()
        path.unlink()
        result = self.refresh()
        self.assertIn(self.CENSUS, result.data['reread'])
        assert_matches_full_rebuild(self, self.root, self.config)
        path.write_bytes(text)
        result = self.refresh()
        self.assertIn(self.CENSUS, result.data['reread'])
        assert_matches_full_rebuild(self, self.root, self.config)

    def correct_transcript_before_inputs_are_saved(self):
        """Patch: the transcript is corrected after it was read and before
        the record of what was read is saved."""
        real = index._write_refresh_inputs
        path = self.root / self.CENSUS_TEXT

        def write(*args, **kwargs):
            path.write_bytes(path.read_bytes() + b'\nCorrected while indexing.\n')
            return real(*args, **kwargs)
        return mock.patch.object(index, '_write_refresh_inputs', write)

    def test_a_transcript_corrected_during_a_rebuild_is_read_next_time(self) -> None:
        with self.correct_transcript_before_inputs_are_saved():
            with contextlib.redirect_stdout(io.StringIO()):
                index.build_index(self.root, self.config)
        result = self.refresh()
        self.assertIn(self.CENSUS, result.data['reread'])
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_transcript_corrected_while_links_are_read_is_searchable_next_time(self) -> None:
        # The audit's repro: the correction lands after the sources were
        # read, while the rebuild is reading links.
        real = index._index_citations
        path = self.root / self.CENSUS_TEXT

        def citations(*args, **kwargs):
            path.write_bytes(path.read_bytes() + b'\nQuillfeather\n')
            return real(*args, **kwargs)

        with mock.patch.object(index, '_index_citations', citations):
            with contextlib.redirect_stdout(io.StringIO()):
                index.build_index(self.root, self.config)
        result = self.refresh()
        self.assertFalse(result.data.get('nothing'), result.data)
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            hits = conn.execute("SELECT COUNT(*) FROM transcripts_fts "
                                "WHERE transcripts_fts MATCH 'Quillfeather'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(hits, 1)
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_transcript_corrected_during_a_refresh_is_read_next_time(self) -> None:
        path = self.root / self.CENSUS_TEXT
        path.write_bytes(path.read_bytes() + b'\nFirst correction.\n')
        with self.correct_transcript_before_inputs_are_saved():
            self.assertIn(self.CENSUS, self.refresh().data['reread'])
        result = self.refresh()
        self.assertIn(self.CENSUS, result.data['reread'])
        assert_matches_full_rebuild(self, self.root, self.config)

    def refresh_stderr(self) -> str:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.refresh()
        return err.getvalue()

    def test_a_file_not_saved_as_utf8_gets_the_rebuilds_note(self) -> None:
        # A note and a person file saved in another encoding: the report's
        # banner gives the full rebuild's words, on the refresh that meets
        # them and every refresh after.
        (self.root / 'notes' / 'farm.md').write_bytes('Café on Main St.\n'.encode('cp1252'))
        _edit(self.root / MARGARET_FILE, 'sex: F', 'sex: F\n# Café')
        path = self.root / MARGARET_FILE
        path.write_bytes(path.read_text(encoding='utf-8').encode('cp1252'))
        for attempt in range(2):
            with self.subTest(attempt), contextlib.redirect_stderr(io.StringIO()):
                result = self.refresh()
                self.assertEqual(result.data['mode'], 'targeted')
                texts = [m.text for m in result.messages]
                self.assertTrue(any('not saved as UTF-8' in t for t in texts), texts)
                self.assertEqual(sorted(texts), sorted(self.rebuild_messages()))
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_a_transcript_not_saved_as_utf8_is_warned_about_every_time(self) -> None:
        (self.root / self.CENSUS_TEXT).write_bytes('Café on Main St.\n'.encode('cp1252'))
        for attempt in range(3):
            with self.subTest(attempt):
                self.assertIn('is not valid UTF-8', self.refresh_stderr())
        self.assertEqual(self.warn_files(), [self.CENSUS])

    def test_a_source_update_warns_about_its_transcript_and_does_not_fail(self) -> None:
        # `fha index --source` hands upsert_source the four-argument parse
        # error recorder; a transcript warning must not be passed to it.
        (self.root / self.CENSUS_TEXT).write_bytes('Café on Main St.\n'.encode('cp1252'))
        parse_errors = []

        def on_parse_error(path, rel, line, message):
            parse_errors.append(message)

        with contextlib.redirect_stderr(io.StringIO()) as err:
            status = index.upsert_source(self.root, self.config, 's-4f5f215e60',
                                         on_parse_error=on_parse_error)
        self.assertEqual(status, 'indexed')
        self.assertIn('is not valid UTF-8', err.getvalue())
        self.assertEqual(parse_errors, [])
        self.assertEqual(self.warn_files(), [self.CENSUS])

    def test_a_source_update_that_changes_its_names_is_noted_for_a_full_rebuild(self) -> None:
        # Notes citing the source by a name it gained or lost are not re-read
        # by the upsert (`fha index --source`), so it notes the source for
        # the next full rebuild instead of leaving the index quietly wrong.
        # A note cites the source by a name it does not have yet; the source
        # then gains that name.
        (self.root / 'notes' / 'census-reading.md').write_bytes(
            b'# Reading the census\n\nSee [[hartleys-in-1880]].\n')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.refresh().data['mode'], 'targeted')
        self.assertEqual(self.warn_files(), [])
        src = self.root / 'sources' / 'census' / '1880-census-fairview-hartley-household_s-4f5f215e60.md'
        _edit(src, 'aliases: [s-4f5f215e60, 1880-census-fairview-hartley]',
              'aliases: [s-4f5f215e60, 1880-census-fairview-hartley, hartleys-in-1880]')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(index.upsert_source(self.root, self.config, 's-4f5f215e60'), 'indexed')
        _header, entries = pending_rebuild_read(pending_rebuild_path(self.root, 'index'))
        self.assertEqual(entries, [(self.CENSUS, index.PENDING_NAMES)])
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, self.config)
        self.assertFalse(pending_rebuild_path(self.root, 'index').exists())

    def test_a_places_file_that_will_not_read_is_warned_about_every_time(self) -> None:
        (self.root / 'places' / 'places.yaml').write_bytes(b'name: not a list\n')
        for attempt in range(3):
            with self.subTest(attempt):
                self.assertIn('places/places.yaml is not a YAML list', self.refresh_stderr())

    def test_attached_files_answer_as_the_rebuild_asks(self) -> None:
        # One listing per folder must give `resolve_path(...).exists()` and
        # `os.stat` for every shape of entry.
        from _lib import resolve_path
        (self.root / 'documents' / 'census' / 'Odd Case.TXT').write_bytes(b'x')
        files = index._AttachedFiles(self.root, self.config)
        for entry in (self.CENSUS_TEXT, 'documents/census/odd case.txt',
                      'documents/census/nothing-here.txt', 'documents/no-folder/x.txt',
                      'documents/census/../census/Odd Case.TXT', 'documents',
                      'documents/census/', 'photos/nowhere/y.jpg', 'elsewhere/z.md'):
            with self.subTest(entry):
                want = resolve_path(entry, self.config, self.root)
                self.assertEqual(files.exists(entry), want.exists())
                try:
                    st = os.stat(want)
                    stat = [st.st_mtime_ns, st.st_size]
                except OSError:
                    stat = None
                self.assertEqual(files.stat_key(entry), stat)

    def test_a_folder_that_will_not_open_outside_the_records_is_reported(self) -> None:
        locked = self.root / 'documents' / 'locked-box'
        locked.mkdir()
        (locked / 'letter.md').write_bytes(b'A letter.\n')
        with contextlib.redirect_stdout(io.StringIO()):
            index.build_index(self.root, self.config)
        real_scandir = os.scandir

        def scandir(path='.'):
            if os.path.normcase(os.fspath(path)) == os.path.normcase(str(locked)):
                raise PermissionError(13, 'Access is denied', os.fspath(path))
            return real_scandir(path)

        with mock.patch('os.scandir', scandir):
            result = self.refresh()
            self.assertEqual(result.data['mode'], 'targeted')
            texts = [m.text for m in result.messages]
            self.assertTrue(any('could not be opened' in t for t in texts), texts)
            self.assertEqual(texts, self.rebuild_messages())

    def test_no_record_of_the_other_files_means_a_rebuild(self) -> None:
        (self.root / '.cache' / index._REFRESH_INPUTS_NAME).unlink()
        self.assertEqual(self.refresh().data['mode'], 'full')
        self.assertTrue((self.root / '.cache' / index._REFRESH_INPUTS_NAME).is_file())
        self.assertTrue(self.refresh().data.get('nothing'))


if __name__ == '__main__':
    unittest.main()
