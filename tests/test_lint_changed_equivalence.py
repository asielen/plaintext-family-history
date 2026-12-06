"""
test_lint_changed_equivalence.py: `fha lint --changed` runs fewer checks but
reports exactly what it always did.

`--changed` is the quick check before a commit. It used to run every check over
the whole archive and then keep only the findings on what changed and the
records linked to it, so on a large archive it took as long as a full lint.
Now the checks skip the records whose findings it would throw away. That is
only right if the report comes out the same, finding for finding, in the same
order, with the same exit code.

These tests hold it to that. A copy of the example archive is put in git, then
each case changes it (a fixed list of edits that reach every kind of check,
then seeded random edits: lines deleted or doubled, IDs swapped for other IDs,
files deleted, copied or renamed, links to records that do not exist, claims
accepted with no date) and runs `run_lint(changed_ref='HEAD')` both ways: the
narrowed checks, and every check in full and then filtered
(`narrow_checks=False`, the old behaviour). The two Results must be equal.

A narrowed run also reuses the records of files git says are unchanged
(`lint._UnchangedRecords`), so the cases share one kept-records file, and
more tests check it: it is reused on a later run, it follows a new commit,
a file changed and committed is never served from it, a damaged one is
ignored, a read that failed (a locked file) is never kept, nor one edited
while the run read it, an edit hidden from git (`--assume-unchanged`) is
still read, an edit does not rewrite it, and a temporary file a stopped
save left behind is removed.
"""

from __future__ import annotations

import contextlib
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import lint
from _lib import load_fha_yaml

_GIT = shutil.which('git')
EXAMPLE = ROOT / 'example-archive'
_ID_RE = re.compile(r'(?<![0-9A-Za-z])[pscleh]-[0-9a-z]{10}(?![0-9A-Za-z])',
                    re.IGNORECASE)


def _result_shape(result) -> dict:
    """Everything a Result says, less the per-check timings."""
    data = {k: v for k, v in result.data.items() if k != 'timings'}
    return {
        'exit_code': result.exit_code,
        'ok': result.ok,
        'messages': [(m.level, m.code, str(m.path), m.text) for m in result.messages],
        'data': data,
        'changed': list(result.changed),
    }


@unittest.skipUnless(_GIT, 'git is not installed')
class ChangedEquivalenceTests(unittest.TestCase):
    """`--changed` with narrowed checks == every check, then filtered."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / 'archive'
        shutil.copytree(EXAMPLE, cls.root,
                        ignore=shutil.ignore_patterns('.cache'))
        # Obsidian links mode, so the link check (W161) has findings to keep.
        with (cls.root / 'fha.yaml').open('a', encoding='utf-8', newline='') as fh:
            fh.write('\nlinks: obsidian\n')
        cls._git('init', '-q')
        cls._git('add', '-A')
        cls._git('commit', '-q', '-m', 'start')
        # The tools' own folder, ignored as an archive's .gitignore ignores
        # it, so the kept records (`_UnchangedRecords`) are written and read
        # back across the cases below.
        (cls.root / '.cache').mkdir()
        with (cls.root / '.git' / 'info' / 'exclude').open('a', encoding='utf-8') as fh:
            fh.write('.cache/\n')
        cls.config = load_fha_yaml(cls.root)
        cls.records = sorted(
            p for sub in ('people', 'sources', 'notes', 'events', 'places')
            for p in (cls.root / sub).rglob('*.md'))
        cls.ids = sorted({m.group(0) for p in cls.records
                          for m in _ID_RE.finditer(p.read_text(encoding='utf-8'))})

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @classmethod
    def _git(cls, *args: str) -> None:
        subprocess.run([_GIT, '-c', 'user.name=Test', '-c', 'user.email=t@example.com',
                        '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', *args],
                       cwd=cls.root, check=True, capture_output=True)

    def setUp(self) -> None:
        # Every case starts from the committed archive.
        self._git('checkout', '-q', '--', '.')
        self._git('clean', '-fdq')

    def _assert_same(self, label: str) -> dict:
        narrowed = lint.run_lint(self.root, self.config, changed_ref='HEAD')
        reference = lint.run_lint(self.root, self.config, changed_ref='HEAD',
                                  narrow_checks=False)
        got, want = _result_shape(narrowed), _result_shape(reference)
        if got != want:
            only_got = [m for m in got['messages'] if m not in want['messages']]
            only_want = [m for m in want['messages'] if m not in got['messages']]
            self.fail(f'{label}: --changed differs from the full run filtered.\n'
                      f'  only narrowed: {only_got[:5]}\n  only full: {only_want[:5]}\n'
                      f'  exit {got["exit_code"]} vs {want["exit_code"]}; '
                      f'data equal: {got["data"] == want["data"]}')
        return got

    # ── helpers for the edits ──────────────────────────────────────────

    def _file(self, pattern: str) -> Path:
        hits = sorted(self.root.glob(pattern))
        self.assertTrue(hits, pattern)
        return hits[0]

    @staticmethod
    def _edit(path: Path, old: str, new: str, count: int = 1) -> None:
        text = path.read_text(encoding='utf-8')
        assert old in text, (path, old)
        path.write_text(text.replace(old, new, count), encoding='utf-8', newline='')

    @staticmethod
    def _append(path: Path, text: str) -> None:
        with path.open('a', encoding='utf-8', newline='') as fh:
            fh.write(text)

    # ── the fixed battery ──────────────────────────────────────────────

    def test_nothing_changed(self) -> None:
        self._assert_same('no edit')

    def test_fixed_edits(self) -> None:
        cases = {
            'person renamed': lambda: self._edit(
                self._file('people/**/hartley__thomas_edward*.md'),
                'name: Thomas Edward Hartley', 'name: Tom Hartley'),
            'person deleted': lambda: self._file(
                'people/stubs/frost__clara_mabel*.md').unlink(),
            'source deleted': lambda: self._file('sources/newspaper/*.md').unlink(),
            'claim accepted with no date': lambda: self._edit(
                self._first_with('sources', 'status: suggested'),
                'status: suggested', 'status: accepted'),
            'reviewed date removed': lambda: self._drop_line(
                self._first_with('sources', 'reviewed:'), 'reviewed:'),
            'link to a missing person': lambda: self._append(
                self._file('people/stubs/cole__margaret_a*.md'),
                '\nSee also [[p-zzzzzzzzzz]].\n'),
            'link to a missing claim in a source': lambda: self._append(
                self._file('sources/other/*.md'), '\nCompare [[c-zzzzzzzzzz]].\n'),
            'duplicate source copied': lambda: self._copy(
                self._file('sources/other/*.md'), 'copy-of-it'),
            'source renamed': lambda: self._rename(self._file('sources/other/*.md')),
            'question block removed': lambda: self._truncate(
                self.root / 'notes' / 'questions.md'),
            'place page edited': lambda: self._append(
                self._file('places/fairview_*.md'), '\nNear [[p-zzzzzzzzzz]].\n'),
            'event edited': lambda: self._append(
                self._file('events/hartley-cole-wedding_*.md'), '\n[[p-zzzzzzzzzz]]\n'),
            'relationships entry dropped': lambda: self._drop_line(
                self._first_with('people', '  - to:'), '  - to:'),
            'sex changed': lambda: self._edit(
                self._first_with('people', 'sex: F'), 'sex: F', 'sex: M'),
            'new untracked source': lambda: self._copy(
                self._file('sources/newspaper/*.md'), 'brand-new', keep_id=False),
            'document deleted from disk': lambda: next(
                p for p in sorted((self.root / 'documents').rglob('*')) if p.is_file()
            ).unlink(),
            'fha.yaml edited': lambda: self._append(self.root / 'fha.yaml', '\n# note\n'),
            'places.yaml edited': lambda: self._append(
                self.root / 'places' / 'places.yaml', '\n# note\n'),
            'person field cut by a hash': lambda: self._suffix_line(
                self._first_with('people', 'name: '), 'name: ', ' #2'),
            'claim value cut by a hash': lambda: self._suffix_line(
                self._first_with('sources', '- value: '), 'value: ', ' #4'),
            'source title cut by a hash': lambda: self._suffix_line(
                self._first_with('sources', 'title: '), 'title: ', ' #1'),
            'research log edited': lambda: self._append(
                self.root / 'notes' / 'research-log.md', '\n- [[s-zzzzzzzzzz]] searched\n'),
        }
        for label, apply in cases.items():
            with self.subTest(label):
                self.setUp()
                apply()
                self._assert_same(label)

    def test_random_edits(self) -> None:
        rng = random.Random(679)
        for trial in range(16):
            with self.subTest(trial=trial):
                self.setUp()
                done = [self._random_edit(rng) for _ in range(rng.randint(1, 3))]
                self._assert_same(f'trial {trial}: {done}')

    # ── the kept records of unchanged files ───────────────────────────

    def _reads(self) -> int:
        """How many records one narrowed run reads from disk."""
        real, count = lint.read_record, [0]

        def counting(*args, **kwargs):
            count[0] += 1
            return real(*args, **kwargs)
        lint.read_record = counting
        try:
            lint.run_lint(self.root, self.config, changed_ref='HEAD')
        finally:
            lint.read_record = real
        return count[0]

    def test_unchanged_records_are_reused(self) -> None:
        self._append(self._file('people/stubs/cole__margaret_a*.md'), '\nA note.\n')
        self._reads()
        self.assertTrue((self.root / lint._UnchangedRecords.FILE).is_file())
        records = sum(1 for sub in ('people', 'sources')
                      for _p in (self.root / sub).rglob('*.md'))
        # Second run: only the changed file (and the curated profiles the
        # summary check reads itself) come from disk.
        self.assertLess(self._reads(), records // 2)
        self._assert_same('second run, from the kept records')

    def test_kept_records_follow_a_new_commit(self) -> None:
        source = self._file('sources/other/*.md')
        self._assert_same('before')
        self._suffix_line(source, 'title: ', ' #5')
        self._git('commit', '-q', '-am', 'edit')
        try:
            self._assert_same('the edit committed, nothing changed since')
            self._append(source, '\nSee [[p-zzzzzzzzzz]].\n')
            self._assert_same('changed again after the commit')
        finally:
            self._git('reset', '-q', '--hard', 'HEAD~1')

    def test_kept_record_is_not_used_after_its_file_changes(self) -> None:
        # A claim id renamed in a commit: the source is unchanged since that
        # commit, so it is read through the kept records, which must be the
        # new text's. The person citing the old id is then edited, and the
        # report must say the claim it cites no longer exists (W115).
        person = self._file('people/002 */bradford__james_robert_*.md')
        cid = re.search(r'c-[0-9a-z]{10}', person.read_text(encoding='utf-8')).group(0)
        source = next(p for p in self.records if p.is_relative_to(self.root / 'sources')
                      and f'id: {cid}' in p.read_text(encoding='utf-8'))
        self._reads()   # keep every record as committed
        self._edit(source, f'id: {cid}', 'id: c-qqqqqqqqqq')
        self._git('commit', '-q', '-am', 'renumber a claim')
        try:
            self._append(person, '\nA note.\n')
            got = self._assert_same('a claim renamed in a commit')
            self.assertTrue(any(code == 'W115' and cid in text
                                for _l, code, _p, text in got['messages']))
        finally:
            self._git('reset', '-q', '--hard', 'HEAD~1')

    def test_unreadable_kept_records_are_ignored(self) -> None:
        self._append(self._file('sources/other/*.md'), '\nA note.\n')
        (self.root / lint._UnchangedRecords.FILE).write_bytes(b'not a record file')
        self._assert_same('a damaged kept-records file')

    # A person file the walk reads, and a source naming her: a stale or empty
    # kept record for the person shows as broken links on the source (E005).
    _PERSON = 'people/002 */bradford__james_robert_p-2b3c4d5e6f.md'
    _NAMING = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'

    def _run_reading(self, target: Path, before_read) -> None:
        """One narrowed run in which `before_read(target)` happens just as
        the walk reads `target`."""
        real = lint.read_record

        def reading(path, *args, **kwargs):
            if Path(path) == target:
                with before_read(target):
                    return real(path, *args, **kwargs)
            return real(path, *args, **kwargs)
        lint.read_record = reading
        # Start with nothing kept, so the walk really reads `target`.
        (self.root / lint._UnchangedRecords.FILE).unlink(missing_ok=True)
        try:
            lint.run_lint(self.root, self.config, changed_ref='HEAD')
        finally:
            lint.read_record = real

    def test_a_failed_read_is_not_kept(self) -> None:
        # A file locked for one run (a virus scanner, a sync tool) reads as
        # an empty record with an E010. It must not stand in for the person
        # on the runs after the lock is gone.
        person = self._file(self._PERSON)
        real_read_text = Path.read_text

        @contextlib.contextmanager
        def locked(target):
            def refuse(self_path, *args, **kwargs):
                if self_path == target:
                    raise PermissionError(13, 'locked', str(target))
                return real_read_text(self_path, *args, **kwargs)
            Path.read_text = refuse
            try:
                yield
            finally:
                Path.read_text = real_read_text
        self._append(self._file('sources/newspaper/*.md'), '\nA note.\n')
        self._run_reading(person, locked)
        self._append(self.root / self._NAMING, '\nA note.\n')
        self._assert_same('the run after a locked read')

    def test_a_file_edited_during_the_run_is_not_kept(self) -> None:
        person = self._file(self._PERSON)
        original = person.read_text(encoding='utf-8')

        @contextlib.contextmanager
        def edited(target):
            target.write_text(original.replace('id: p-2b3c4d5e6f', 'id: p-zzzzzzzzzz'),
                              encoding='utf-8', newline='')
            yield
        self._append(self._file('sources/newspaper/*.md'), '\nA note.\n')
        self._run_reading(person, edited)
        self._git('checkout', '-q', '--', person.relative_to(self.root).as_posix())
        self._append(self.root / self._NAMING, '\nA note.\n')
        self._assert_same('the run after an edit made mid-run was undone')

    def test_a_file_git_is_told_not_to_watch_is_still_read(self) -> None:
        # `git update-index --assume-unchanged` (or skip-worktree) hides an
        # edit from git diff; the kept record must not hide it from lint.
        person = self._file(self._PERSON)
        rel = person.relative_to(self.root).as_posix()
        self._append(self._file('sources/newspaper/*.md'), '\nA note.\n')
        self._reads()   # keep the person's record as committed
        self._git('update-index', '--assume-unchanged', rel)
        try:
            self._edit(person, 'id: p-2b3c4d5e6f', 'id: p-zzzzzzzzzz')
            self._append(self.root / self._NAMING, '\nA note.\n')
            self._assert_same('an edit git was told not to watch')
        finally:
            self._git('update-index', '--no-assume-unchanged', rel)
            self._git('checkout', '-q', '--', rel)

    def test_a_temp_file_left_by_a_killed_save_is_removed(self) -> None:
        cache = self.root / lint._UnchangedRecords.FILE
        stale = cache.with_name(cache.name + '.99999999.tmp')
        stale.write_bytes(b'x' * 1000)
        old = time.time() - 2 * 3600
        os.utime(stale, (old, old))
        cache.unlink(missing_ok=True)   # so this run saves
        self._append(self._file('sources/newspaper/*.md'), '\nA note.\n')
        self._reads()
        self.assertFalse(stale.exists())

    def test_an_edit_does_not_rewrite_the_kept_records(self) -> None:
        # Once kept, an edit to one file (not committed) leaves the file of
        # kept records as it was: a synced archive folder does not upload
        # 100 MB again for each edit.
        self._append(self._file('sources/newspaper/*.md'), '\nA note.\n')
        self._reads()
        cache = self.root / lint._UnchangedRecords.FILE
        before = cache.stat().st_mtime_ns
        self._append(self.root / self._NAMING, '\nA note.\n')
        self._reads()
        self.assertEqual(cache.stat().st_mtime_ns, before)
        self._assert_same('an edit after the records were kept')

    # ── edit primitives ────────────────────────────────────────────────

    def _first_with(self, sub: str, needle: str) -> Path:
        for path in self.records:
            if path.is_relative_to(self.root / sub) and path.is_file() \
                    and needle in path.read_text(encoding='utf-8'):
                return path
        self.fail(f'no file under {sub} holds {needle!r}')

    @staticmethod
    def _drop_line(path: Path, needle: str) -> None:
        lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
        n = next(i for i, ln in enumerate(lines) if needle in ln)
        path.write_text(''.join(lines[:n] + lines[n + 1:]), encoding='utf-8', newline='')

    @staticmethod
    def _suffix_line(path: Path, start: str, suffix: str) -> None:
        lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
        n = next(i for i, ln in enumerate(lines) if ln.lstrip(' -').startswith(start.strip()))
        lines[n] = lines[n].rstrip('\n') + suffix + '\n'
        path.write_text(''.join(lines), encoding='utf-8', newline='')

    @staticmethod
    def _truncate(path: Path) -> None:
        text = path.read_text(encoding='utf-8')
        path.write_text(text[:len(text) // 2], encoding='utf-8', newline='')

    @staticmethod
    def _copy(path: Path, slug: str, keep_id: bool = True) -> None:
        text = path.read_text(encoding='utf-8')
        name = path.name
        if not keep_id:
            old = _ID_RE.search(name).group(0)
            fresh = old[:2] + ('Q' if old[2:].isupper() else 'q') * 10
            text, name = text.replace(old, fresh), name.replace(old, fresh)
        (path.parent / f'{slug}-{name}').write_text(text, encoding='utf-8', newline='')

    @staticmethod
    def _rename(path: Path) -> None:
        path.rename(path.with_name('renamed-' + path.name))

    def _random_edit(self, rng: random.Random) -> str:
        live = [p for p in self.records if p.is_file()]
        path = rng.choice(live)
        rel = path.relative_to(self.root).as_posix()
        lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
        kind = rng.choice(['drop', 'double', 'swap-id', 'swap-id', 'delete', 'copy',
                           'rename', 'bad-link', 'accept', 'suggest', 'unreview',
                           'hash', 'hash'])
        if kind == 'delete':
            path.unlink()
        elif kind == 'copy':
            self._copy(path, f'c{rng.randint(0, 999)}')
        elif kind == 'rename':
            self._rename(path)
        elif kind == 'bad-link':
            self._append(path, f'\nAlso [[{rng.choice("pscle")}-zzzzzzzzzz]].\n')
        elif kind == 'hash' and lines:
            n = rng.randrange(len(lines))
            lines[n] = lines[n].rstrip('\n') + ' #9\n'
            path.write_text(''.join(lines), encoding='utf-8', newline='')
        elif kind in ('drop', 'double') and lines:
            n = rng.randrange(len(lines))
            lines[n:n + 1] = [] if kind == 'drop' else [lines[n], lines[n]]
            path.write_text(''.join(lines), encoding='utf-8', newline='')
        elif kind == 'swap-id':
            text = ''.join(lines)
            found = list(_ID_RE.finditer(text))
            if found:
                m = rng.choice(found)
                text = text[:m.start()] + rng.choice(self.ids) + text[m.end():]
                path.write_text(text, encoding='utf-8', newline='')
        else:
            old, new = {'accept': ('status: suggested', 'status: accepted'),
                        'suggest': ('status: accepted', 'status: suggested'),
                        'unreview': ('reviewed:', 'noted:')}[kind]
            text = ''.join(lines)
            if old in text:
                path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='')
        return f'{kind} {rel}'


if __name__ == '__main__':
    unittest.main()
