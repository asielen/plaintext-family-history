"""
test_person_list.py - one new person must not open everybody else's record.

To add a person the tools ask whether the name is taken, and to accept a birth,
a marriage or a family tie they ask who each name means. Both used to open
every person file in the archive. The fields that name a person are now kept in
`.cache/person_names.json` (`_lib._person_files`), and only new and changed
files are opened.

Three things are checked here:
  - the cost: files opened are counted, never timed, on a small archive and on
    one five times as large, and the two counts must be equal;
  - the list never hides a namesake, whatever was done to a file;
  - the results: the same commands on two copies of one archive, one with its
    lists in place and one with them deleted before every command, leave the
    same files and print the same words.
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib
import fha
import index
from index_equivalence import assert_matches_full_rebuild, index_table_rows

_PAST = 1_600_000_000      # long settled, so a file read now is kept
_LIST = 'person_names.json'

# Every file Python opens while `_opened` is a list (an audit hook cannot be
# taken off again, so there is one, and it is quiet the rest of the time).
_opened: list[str] | None = None


def _note_open(event: str, args: tuple) -> None:
    if _opened is not None and event == 'open' and isinstance(args[0], (str, os.PathLike)):
        _opened.append(os.fspath(args[0]))


sys.addaudithook(_note_open)


@contextlib.contextmanager
def _opened_under(folder: Path):
    """The `.md` files under `folder` opened inside the block."""
    global _opened
    found: list[str] = []
    _opened = []
    try:
        yield found
    finally:
        seen, _opened = _opened, None
        top = os.path.normcase(str(folder)) + os.sep
        found += [p for p in seen
                  if os.path.normcase(p).startswith(top) and p.endswith('.md')]


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='')
    os.utime(path, (_PAST, _PAST))
    return path


def _person(root: Path, n: int, name: str, more: str = '') -> Path:
    pid = f'p-{n:010d}'
    return _write(root, f'people/stubs/hartley__{n}_{pid}.md',
                  f'---\nid: {pid}\naliases:\n  - {pid}\nname: {name}\nliving: false\n'
                  f'tier: stub\n{more}---\n\n# {name}\n')


def _claim(n: int, body: str) -> str:
    return f'- id: c-{n:010d}\n  value: as written\n  status: suggested\n{body}'


def _archive(root: Path, others: int = 0) -> Path:
    """A made-up family whose claims name people by id and by name, and
    `others` people nobody asks about."""
    for folder in ('.cache', 'places', 'notes', 'events', 'documents', 'photos'):
        (root / folder).mkdir(parents=True)
    _write(root, 'fha.yaml', 'roots: {}\n')
    ties = 'relationships: []\n'
    _person(root, 1, 'Thomas Hartley', ties)
    _person(root, 2, 'Calvin Hartley', ties)
    _person(root, 3, 'Ethel Bradford', ties)
    _person(root, 4, 'Margaret Cole', ties + 'name_variants: [Peggy Cole]\n')
    _person(root, 5, 'Margaret Coal', ties)
    _person(root, 6, 'Frances Hartley')
    _write(root, 'sources/record_s-0000000001.md',
           '---\nid: s-0000000001\naliases: [s-0000000001]\ntitle: Family record\n'
           'source_type: letter\n---\n\n## Claims\n\n```yaml\n'
           + _claim(1, '  type: birth\n  date: "1880"\n'
                       '  persons: ["[[p-0000000001]]", "[[Calvin Hartley]]", "[[p-0000000003]]"]\n'
                       '  roles: {child: ["[[p-0000000001]]"], father: ["[[Calvin Hartley]]"],'
                       ' mother: ["[[p-0000000003]]"]}\n')
           + _claim(2, '  type: marriage\n  date: "1901"\n'
                       '  persons: ["[[Thomas Hartley]]", "[[Peggy Cole]]"]\n')
           + _claim(3, '  type: relationship\n  subtype: biological\n'
                       '  persons: ["[[p-0000000006]]", "[[p-0000000001]]"]\n'
                       '  roles: {child: ["[[p-0000000006]]"], parent: ["[[p-0000000001]]"]}\n')
           + _claim(4, '  type: marriage\n  date: "1901"\n'
                       '  persons: ["[[p-0000000001]]", "[[p-0000000005]]"]\n')
           + '```\n')
    for n in range(others):
        _person(root, 1000 + n, f'Ada Quill{n}')
    return root


def _run(root: Path, *argv: str) -> tuple[int, str]:
    """One command: (exit code, what it printed, the archive's own path out)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = fha.main([*argv, '--root', str(root)])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue().replace(str(root), 'ARCHIVE')


def _find(root: Path, name: str, **kw) -> list[str]:
    found = _lib.find_people_by_name(root, [name], **kw).get(name, [])
    return [match['id'] for match in found]


class TempArchiveTest(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()


class CostTests(TempArchiveTest):
    """What one small change opens does not grow with the archive."""

    def _opens(self, others: int, *argv: str) -> int:
        root = _archive(self.tmp / f'{argv[0]}-{argv[1]}-{others}', others)
        _lib.keep_person_names(root)
        with _opened_under(root / 'people') as opened:
            code, said = _run(root, *argv)
        self.assertEqual(code, 0, said)
        return len(opened)

    def _same_cost(self, *argv: str) -> None:
        small, large = self._opens(30, *argv), self._opens(150, *argv)
        self.assertEqual(small, large)
        self.assertLess(large, 30)

    def test_accepting_a_birth(self) -> None:
        self._same_cost('claim', 'c-0000000001', '--status', 'accepted')

    def test_accepting_a_marriage(self) -> None:
        self._same_cost('claim', 'c-0000000002', '--status', 'accepted')

    def test_accepting_a_family_tie(self) -> None:
        self._same_cost('claim', 'c-0000000003', '--status', 'accepted')

    def test_adding_someone_to_an_event(self) -> None:
        def event(root: Path) -> Path:
            return _write(root, 'events/wedding_e-0000000001.md',
                          '---\nid: e-0000000001\naliases:\n  - e-0000000001\ntitle: Wedding\n'
                          'kind: wedding\nsubjects: none\npeople:\n  - "[[p-0000000001]]"\n---\n')
        counts = []
        for others in (30, 150):
            root = _archive(self.tmp / str(others), others)
            event(root)
            _lib.keep_person_names(root)
            with _opened_under(root / 'people') as opened:
                code, said = _run(root, 'event', 'add', 'e-0000000001',
                                  '--person', 'p-0000000002')
            self.assertEqual(code, 0, said)
            counts.append(len(opened))
        self.assertEqual(counts[0], counts[1])

    def test_the_check_for_a_namesake(self) -> None:
        for others in (30, 150):
            root = _archive(self.tmp / str(others), others)
            _lib.keep_person_names(root)
            with _opened_under(root) as opened:
                self.assertEqual(_find(root, 'Edith Bradford'), [])
            self.assertEqual(opened, [])
            with _opened_under(root) as opened:
                self.assertEqual(_find(root, 'Peggy Cole'), ['p-0000000004'])
            self.assertEqual(len(opened), 1)

    def test_a_full_index_fills_the_list(self) -> None:
        root = _archive(self.tmp / 'a', 30)
        index.build_index(root, {})
        with _opened_under(root / 'people') as opened:
            self.assertEqual(_find(root, 'Edith Bradford'), [])
            self.assertEqual(len(_lib.person_alias_map(_lib.read_person_records(root))), 73)
            self.assertEqual(_lib.scan_person_merge_survivors(root), {})
        self.assertEqual(opened, [])

    def test_with_no_list_each_person_is_opened_once(self) -> None:
        root = _archive(self.tmp / 'a', 30)
        with _opened_under(root / 'people') as opened:
            people = _lib.read_person_records(root)
            self.assertEqual(len(people.items()), 36)
            _lib.scan_person_merge_survivors(root)
            _find(root, 'Edith Bradford')
        self.assertEqual(len(opened), 36)


class NeverHideANamesakeTests(TempArchiveTest):

    def setUp(self) -> None:
        super().setUp()
        self.root = _archive(self.tmp / 'a')

    def _kept(self) -> dict:
        path = self.root / '.cache' / _LIST
        return json.loads(path.read_text(encoding='utf-8'))['files']

    def test_a_name_is_found_however_it_is_written(self) -> None:
        for n, (written, asked) in enumerate((
                ('name: "Halina Wi\\u015bniewska"\n', 'Halina Wisniewska'),
                ('name: Małgorzata Cole\n', 'Malgorzata Cole'),
                ('name: Malgorzata Bradford\n', 'Małgorzata Bradford'),
                ('name: "Bradford, Edith"\n', 'bradford  EDITH'),
                ('name: Ruth\n  Bradford\n', 'Ruth Bradford'),
                ("name: 'Mary O''Brien'\n", 'Mary O’Brien'),
                ('name: Edith\naliases: [[[Edie Cole]]]\n', 'Edie Cole'),
                ('name: Rose\nname_variants:\n  - {value: Rosie Cole, restricted: true}\n',
                 'Rosie Cole'),
                ('name: Jane\nmarried_name: Jane Hartley\n', 'Jane Hartley'),
                ('name: 1923-01-02\n', '1923-01-02'),
        ), start=20):
            with self.subTest(written=written):
                pid = f'p-{n:010d}'
                _write(self.root, f'people/stubs/x__{n}_{pid}.md',
                       f'---\nid: {pid}\n{written}living: unknown\n---\n')
                with mock.patch.object(_lib.FileScanCache, '_load', lambda self: {}):
                    without = _lib.find_people_by_name(self.root, [asked])
                self.assertEqual([m['id'] for m in without.get(asked, [])], [pid])
                _lib.keep_person_names(self.root)
                self.assertEqual(_lib.find_people_by_name(self.root, [asked]), without)

    def test_word_order_still_counts(self) -> None:
        self.assertEqual(_find(self.root, 'Hartley Thomas'), [])
        self.assertEqual(_find(self.root, 'Hartley Thomas'), [])

    def test_a_record_edited_a_moment_ago(self) -> None:
        path = _person(self.root, 7, 'Edith Cole')
        _lib.keep_person_names(self.root)
        path.write_text(path.read_text(encoding='utf-8').replace('Edith Cole', 'Edith Dole'),
                        encoding='utf-8')
        self.assertEqual(_find(self.root, 'Edith Dole'), ['p-0000000007'])
        self.assertEqual(_find(self.root, 'Edith Cole'), [])
        self.assertNotIn(f'stubs/{path.name}', self._kept())

    def test_a_record_replaced_by_an_older_copy(self) -> None:
        path = _person(self.root, 7, 'Edith Cole')
        _lib.keep_person_names(self.root)
        path.write_text(path.read_text(encoding='utf-8').replace('Edith Cole', 'Edith Dole'),
                        encoding='utf-8')
        os.utime(path, (_PAST - 99, _PAST - 99))
        self.assertEqual(_find(self.root, 'Edith Dole'), ['p-0000000007'])

    @unittest.skipIf(os.name == 'nt', 'Windows does not say that such a file changed')
    def test_an_edit_whose_size_and_time_were_put_back(self) -> None:
        path = _person(self.root, 7, 'Edith Cole')
        _lib.keep_person_names(self.root)
        before = path.stat()
        path.write_text(path.read_text(encoding='utf-8').replace('Edith Cole', 'Edith Dole'),
                        encoding='utf-8')
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual((path.stat().st_size, path.stat().st_mtime_ns),
                         (before.st_size, before.st_mtime_ns))
        self.assertEqual(_find(self.root, 'Edith Dole'), ['p-0000000007'])

    def test_a_file_that_cannot_be_read_is_named_every_time(self) -> None:
        broken = _write(self.root, 'people/stubs/x__1_p-0000000021.md',
                        '---\nid: p-0000000021\nname: Edith Cole\ntags: [open\n---\n')
        (self.root / 'people/stubs/x__2_p-0000000022.md').write_bytes(
            b'---\nname: Caf\xe9 Owner\n---\n')
        # YAML that Python itself refuses, not the YAML reader.
        _write(self.root, 'people/stubs/x__3_p-0000000023.md', '---\nname: Ruth\nbox: 0x_\n---\n')
        for _again in range(2):
            unreadable: list[str] = []
            _find(self.root, 'Edith Cole', unreadable=unreadable)
            self.assertEqual(unreadable, ['people/stubs/x__1_p-0000000021.md',
                                          'people/stubs/x__2_p-0000000022.md'])
        text = broken.read_text(encoding='utf-8').replace('[open', '[open]')
        _write(self.root, 'people/stubs/x__1_p-0000000021.md', text)
        self.assertEqual(_find(self.root, 'Edith Cole'), ['p-0000000021'])

    def test_a_record_that_failed_once_is_found_at_the_next_run(self) -> None:
        # A backup program holds the file, or only half of it is there, during
        # one command. At the next it is in order, its size and time the same.
        path = _person(self.root, 7, 'Edith Cole', 'relationships: []\n')
        whole = path.read_bytes()
        real = _lib._frontmatter_text

        def held(asked: Path) -> str | None:
            if asked.name == path.name:
                raise PermissionError(13, 'The file is in use', str(asked))
            return real(asked)

        def text(content: bytes):
            other = self.tmp / 'content.md'

            def read(asked: Path) -> str | None:
                if asked.name != path.name:
                    return real(asked)
                other.write_bytes(content)
                return real(other)
            return read

        for what, reader in (('held', held), ('empty', text(b'')),
                             ('half written', text(whole[:40])),
                             ('blank bytes', text(bytes(len(whole)))),
                             ('not UTF-8', text(whole.replace(b'Edith', b'Edit\xe9')))):
            with self.subTest(what):
                (self.root / '.cache' / _LIST).unlink(missing_ok=True)
                with mock.patch.object(_lib, '_frontmatter_text', reader):
                    _lib.keep_person_names(self.root)
                self.assertTrue((self.root / '.cache' / _LIST).is_file())
                self.assertEqual(_find(self.root, 'Edith Cole'), ['p-0000000007'])
                self.assertIn('p-0000000007', _lib.read_person_records(self.root))

    def test_a_damaged_list_is_not_believed(self) -> None:
        _lib.keep_person_names(self.root)
        path = self.root / '.cache' / _LIST
        good = json.loads(path.read_text(encoding='utf-8'))
        for damage in (lambda kept: 'x', lambda kept: [], lambda kept: [None],
                       lambda kept: [kept[0], *kept[2:]], lambda kept: {'name': 'x'}):
            path.write_text(json.dumps({**good, 'files': {
                rel: [mtime, size, damage(kept)]
                for rel, (mtime, size, kept) in good['files'].items()}}), encoding='utf-8')
            self.assertEqual(_find(self.root, 'Peggy Cole'), ['p-0000000004'])

    def test_a_deleted_and_a_renamed_record(self) -> None:
        path = _person(self.root, 7, 'Edith Cole')
        _lib.keep_person_names(self.root)
        moved = path.with_name('cole__edith_p-0000000007.md')
        path.rename(moved)
        self.assertEqual(_find(self.root, 'Edith Cole'), ['p-0000000007'])
        self.assertNotIn(f'stubs/{path.name}', self._kept())
        moved.unlink()
        self.assertEqual(_find(self.root, 'Edith Cole'), [])

    def test_looking_at_person_records_keeps_what_is_known_of_other_files(self) -> None:
        note = _write(self.root, 'people/stubs/Mary Smith.md',
                      '---\nname: Mary Smith\nliving: unknown\n---\n')
        _lib.keep_person_names(self.root)
        _person(self.root, 7, 'Edith Cole')
        _lib.read_person_records(self.root)
        self.assertIn(f'stubs/{note.name}', self._kept())


class PersonRecordsTests(TempArchiveTest):

    @staticmethod
    def _read_all(root: Path) -> dict:
        """Every person record read from its file, as the tools did before
        they kept a list."""
        out: dict = {}
        for path in sorted(_lib.walk_files(root / 'people', suffix='.md')):
            parsed = _lib.parse_filename(path)
            if not parsed or parsed['id_type'] != 'P' or parsed['is_companion']:
                continue
            meta = _lib._person_frontmatter_all(path)
            if meta is not None:
                out.setdefault(parsed['id_str'], (path, meta))
        return out

    def test_the_same_records_and_names_as_reading_every_file(self) -> None:
        root = self.tmp / 'a'
        shutil.copytree(ROOT / 'example-archive', root)
        (root / '.cache').mkdir(exist_ok=True)
        (root / '.cache' / _LIST).unlink(missing_ok=True)
        _write(root, 'people/stubs/a__1_p-0000000001.md', '---\nname: [broken\n---\n')
        _write(root, 'people/stubs/b__1_p-0000000001.md', '---\nname: Edith\naliases: 1912\n---\n')
        _write(root, 'people/stubs/c__1_p-0000000001.md', '---\nname: Another\n---\n')
        _write(root, 'people/stubs/d__2_p-0000000002.md', '---\n- a list\n---\n')
        _write(root, 'people/stubs/e__3_p-0000000003.md', 'no fields\n')
        _write(root, 'people/stubs/f__4_p-0000000004.md', '---\n{}\n---\n')
        _write(root, 'people/stubs/g__5_p-0000000005.md',
               '---\nname: Ruth\nstatus: Merged\nmerged_into: P-0000000001\n---\n')
        for path in (root / 'people').rglob('*.md'):
            os.utime(path, (_PAST, _PAST))
        expected = self._read_all(root)
        names = _lib.person_alias_map(expected)
        for run in ('without a list', 'with one'):
            with self.subTest(run):
                people = _lib.read_person_records(root)
                aliases = _lib.person_alias_map(people)
                self.assertEqual(dict(aliases), dict(names))
                self.assertEqual(aliases.survivors, names.survivors)
                self.assertEqual(aliases.survivors, {'p-0000000005': 'p-0000000001'})
                self.assertEqual(_lib.scan_person_merge_survivors(root), names.survivors)
                self.assertEqual(list(people), list(expected))
                self.assertEqual(dict(people.items()), expected)
                self.assertNotIn('p-0000000002', people)

    def test_a_record_that_will_not_open_is_said_to_be_unread(self) -> None:
        # Another program holds Calvin's record: its ties were not looked at,
        # and he must hear so, not that the record keeps no list.
        root = _archive(self.tmp / 'a')
        _lib.keep_person_names(root)
        real = _lib._frontmatter_text

        def held(path: Path) -> str | None:
            if 'p-0000000002' in path.name:
                raise PermissionError(13, 'The file is in use', str(path))
            return real(path)

        with mock.patch.object(_lib, '_frontmatter_text', held):
            code, said = _run(root, 'claim', 'c-0000000001', '--status', 'accepted')
        self.assertEqual(code, 1)
        self.assertIn('hartley__2_p-0000000002.md could not be read', said)
        people = _lib.read_person_records(root)
        with mock.patch.object(_lib, '_frontmatter_text', held):
            self.assertEqual(len(people.items()), 5)
            self.assertNotIn('p-0000000002', set(people))

    def test_a_name_whose_record_holds_an_odd_value_is_said_to_be_left_out(self) -> None:
        # The claim names Calvin by name, and `0x_` is no number Python knows.
        root = _archive(self.tmp / 'a')
        _person(root, 2, 'Calvin Hartley', 'relationships: []\nbox: 0x_\n')
        code, said = _run(root, 'claim', 'c-0000000001', '--status', 'accepted')
        self.assertEqual(code, 1, said)
        self.assertIn('hartley__2_p-0000000002.md could not be read, so any tie', said)
        # A claim that does not name him says nothing of it.
        code, said = _run(root, 'claim', 'c-0000000002', '--status', 'accepted')
        self.assertEqual(code, 0, said)
        self.assertNotIn('could not be read', said)
        # The advice works: in quotes, his record is read and the tie added.
        _person(root, 2, 'Calvin Hartley', 'relationships: []\nbox: "0x_"\n')
        _run(root, 'index')
        _run(root, 'lint', '--fix-applied')
        self.assertIn('c-0000000001', (
            root / 'people/stubs/hartley__2_p-0000000002.md').read_text(encoding='utf-8'))

    def test_a_dry_run_leaves_the_list_alone(self) -> None:
        root = _archive(self.tmp / 'a')
        _run(root, 'person', 'new', 'Edith Bradford', '--dry-run')
        self.assertFalse((root / '.cache' / _LIST).exists())


class SameResultsTests(TempArchiveTest):
    """The list changes how long a command takes, never what it does."""

    COMMANDS = (
        ('person', 'new', 'Edith Bradford', '--sex', 'F'),
        ('person', 'new', 'edith  BRADFORD'),
        ('person', 'new', 'Peggy Cole'),
        ('person', 'new', 'Edith Bradford', '--force'),
        ('claim', 'c-0000000001', '--status', 'accepted'),
        ('claim', 'c-0000000002', '--status', 'accepted', '--dry-run'),
        ('claim', 'c-0000000002', '--status', 'accepted'),
        ('claim', 'c-0000000003', '--status', 'accepted'),
        ('person', 'rename', 'p-0000000002', 'Calvin Bradford Hartley'),
        ('confirm', 'merge', 'p-0000000005', '--into', 'p-0000000004', '--reason', 'one person'),
        ('person', 'new', 'Margaret Coal'),
        ('claim', 'c-0000000004', '--status', 'accepted'),
        ('person', 'relate', 'p-0000000006', '--sibling', 'p-0000000003'),
        ('person', 'relate', 'p-0000000006', '--remove', 'p-0000000003'),
        ('event', 'new', '--title', 'The wedding', '--kind', 'wedding', '--subjects',
         'p-0000000001,p-0000000004', '--claim', 'c-0000000002'),
        ('claim', 'c-0000000001', '--persons', 'p-0000000001,p-0000000002,p-0000000006',
         '--role', 'child:p-0000000001', '--role', 'father:p-0000000002',
         '--role', 'mother:p-0000000006'),
        ('claim', 'c-0000000003', '--status', 'disputed'),
        ('person', 'new', 'Calvin Hartley'),
    )

    @staticmethod
    def _settle(root: Path) -> None:
        for top in ('people', 'sources', 'events'):
            for path in (root / top).rglob('*.md'):
                os.utime(path, (_PAST, _PAST))

    @staticmethod
    def _files(root: Path) -> dict[str, bytes]:
        return {p.relative_to(root).as_posix(): p.read_bytes()
                for p in sorted(root.rglob('*'))
                if p.is_file() and '.cache' not in p.relative_to(root).parts}

    def _compare(self, forget, *, indexed: bool = False) -> tuple[Path, Path]:
        """Run COMMANDS on two copies; `forget(root)` runs before each one on
        the second."""
        copies = [_archive(self.tmp / 'with', 5), _archive(self.tmp / 'without', 5)]
        if indexed:
            for root in copies:
                index.build_index(root, {})
        codes = []
        for n, argv in enumerate(self.COMMANDS):
            said = []
            for root in copies:
                if root is copies[1]:
                    forget(root)
                # The same new ids on both.
                drawn = iter(f'{n:05d}{k:05d}' for k in range(1, 50))
                with mock.patch.object(_lib, '_mint_candidate',
                                       lambda prefix: f'{prefix.lower()}-{next(drawn)}'):
                    code, words = _run(root, *argv)
                # The changes that `fha undo` takes back are numbered afresh without that folder.
                said.append((code, re.sub(r'(?<=fha undo )[0-9]+', 'N', words)))
            with self.subTest(command=' '.join(argv)):
                self.assertEqual(said[0], said[1])
                self.assertEqual(self._files(copies[0]), self._files(copies[1]))
            codes.append(said[0][0])
            for root in copies:
                self._settle(root)
        self.assertTrue((copies[0] / '.cache' / _LIST).is_file())
        # Only the names already taken are refused.
        self.assertEqual([n for n, code in enumerate(codes) if code == 3], [1, 2, 10])
        return copies[0], copies[1]

    def test_with_the_whole_cache_folder_deleted_each_time(self) -> None:
        self._compare(lambda root: shutil.rmtree(root / '.cache', ignore_errors=True))

    def test_with_an_index_and_the_lists_deleted_each_time(self) -> None:
        def forget(root: Path) -> None:
            for path in (root / '.cache').glob('*.json'):
                if path.name.startswith('person_') or path.name.startswith('source_'):
                    path.unlink()

        with_list, without = self._compare(forget, indexed=True)
        for root in (with_list, without):
            index.update_index(root, {}, changed=True)
        self.assertEqual(index_table_rows(with_list / '.cache/index.sqlite'),
                         index_table_rows(without / '.cache/index.sqlite'))
        assert_matches_full_rebuild(self, with_list)


if __name__ == '__main__':
    unittest.main()
