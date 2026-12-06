"""
A shared site build takes each record's privacy markers from the index
(`record_privacy`, `_lib.IndexedPrivacyFacts`) instead of reading every person
and source file again (#679). A relative who asked to be left out must stay
out exactly as before, so every test here checks that the decisions taken
from the index equal a fresh read of the records (`privacy_equivalence`), and
the ones that edit a record also check the index still equals a full rebuild
(`index_equivalence`).

The edits go through the paths that write the index: a targeted `fha index`
(`update_index`, `--changed`), `upsert_source`, `upsert_person`, and write
commands that catch the index up themselves (set-living, merge). The rest
cover what must send a reader back to the file: a record edited since the
index saw it, a file put back from an older copy, a damaged record, an odd
marker value, a damaged row, and an index with no table at all.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import fha  # noqa: E402
import index  # noqa: E402
from _lib import EXIT_FAILURE, load_fha_yaml, same_name_key  # noqa: E402
from index_equivalence import assert_matches_full_rebuild  # noqa: E402
from privacy_equivalence import (  # noqa: E402
    assert_privacy_matches_records, export_decisions, records_answered_by_index,
    site_decisions,
)

THOMAS = 'p-de957bcda1'
CODY = 'p-2bwevp9s1c'
GLENN = 'p-2d08y5p5y1'
AMY = 'p-c3erm9dtf3'          # living: true in the example archive
CENSUS = 's-4f5f215e60'
CENSUS_BIRTH = 'c-1b9d4e7a30'
OBITUARY = 's-fe5678901f'
OBITUARY_DEATH = 'c-fe0000001a'

_BUILT: Path | None = None
_BUILT_TMP: tempfile.TemporaryDirectory | None = None


def _built_archive() -> Path:
    """example-archive with a fresh full index, built once for the module."""
    global _BUILT, _BUILT_TMP
    if _BUILT is None:
        _BUILT_TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        _BUILT = Path(_BUILT_TMP.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', _BUILT)
        index.build_index(_BUILT, load_fha_yaml(_BUILT))
    return _BUILT


def tearDownModule() -> None:  # noqa: N802 - unittest hook
    global _BUILT, _BUILT_TMP
    if _BUILT_TMP is not None:
        _BUILT_TMP.cleanup()
    _BUILT = _BUILT_TMP = None


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(_built_archive(), self.root)
        self.cfg = load_fha_yaml(self.root)

    # - reading and editing records -

    def path_of(self, rid: str) -> Path:
        table = 'persons' if rid.startswith('p-') else 'sources'
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            row = conn.execute(f'SELECT path FROM {table} WHERE id = ?', (rid,)).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row, rid)
        return self.root / row[0]

    def edit(self, rid: str, change) -> Path:
        """Rewrite a record's text through `change`, and move its time on, so
        an edit within the clock's step still reads as an edit."""
        path = self.path_of(rid)
        before = path.stat().st_mtime
        text = path.read_text(encoding='utf-8')
        new = change(text)
        self.assertNotEqual(new, text)
        path.write_text(new, encoding='utf-8', newline='')
        os.utime(path, (before + 10, before + 10))
        return path

    @staticmethod
    def add_field(line: str):
        return lambda text: text.replace('---\n', f'---\n{line}\n', 1)

    @staticmethod
    def seal_claim(cid: str):
        return lambda text: re.sub(rf'(\n  id: {cid}\n)', r'\1  restricted: by-request\n',
                                   text, count=1)

    def run_fha(self, *argv: str) -> str:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fha.main([*argv, '--root', str(self.root)])
        text = out.getvalue() + err.getvalue()
        self.assertNotEqual(rc, EXIT_FAILURE, text)
        return text

    def row_count(self) -> int:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            return conn.execute('SELECT COUNT(*) FROM record_privacy').fetchone()[0]
        finally:
            conn.close()

    # - the checks -

    def assert_same(self, *, rebuilt: bool = True) -> None:
        """The index agrees with the records; with `rebuilt`, the targeted
        update also left exactly what a full rebuild writes, and the rebuilt
        index agrees too."""
        assert_privacy_matches_records(self, self.root)
        if rebuilt:
            assert_matches_full_rebuild(self, self.root, self.cfg)
            assert_privacy_matches_records(self, self.root)


class TheIndexAnswersAsTheRecordsDo(_Case):

    def test_example_archive(self) -> None:
        # Every record in the example archive reads cleanly, so the index
        # answers for all of them, and its answer is the records' answer.
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            total = conn.execute(
                'SELECT (SELECT COUNT(*) FROM persons) + '
                '(SELECT COUNT(*) FROM sources WHERE restricted = 0)').fetchone()[0]
        finally:
            conn.close()
        self.assertGreater(total, 0)
        self.assertEqual(records_answered_by_index(self.root), total)
        self.assert_same(rebuilt=False)


class EditsThroughTheTargetedPaths(_Case):

    def test_person_asks_to_be_left_out(self) -> None:
        self.edit(CODY, self.add_field('restricted: by-request'))
        index.update_index(self.root, self.cfg, ids=[CODY])
        self.assert_same()
        self.assertIn(CODY, export_decisions(self.root, from_index=True)['restricted_persons'])
        self.assertIn(CODY, site_decisions(self.root, from_index=True)['restricted_persons'])

    def test_private_former_name(self) -> None:
        self.edit(CODY, self.add_field(
            'name_variants:\n  - value: Cody Private\n    restricted: true'))
        index.upsert_person(self.root, self.cfg, CODY)
        self.assert_same()
        self.assertIn(CODY, site_decisions(self.root, from_index=True)['restricted_names'])

    def test_source_restricted_by_request(self) -> None:
        self.edit(CENSUS, self.add_field('restricted: by-request'))
        index.upsert_source(self.root, self.cfg, CENSUS)
        self.assert_same()
        # The `restricted` column already withholds it; the readers skip it.
        self.assertNotIn(CENSUS, export_decisions(self.root, from_index=True)
                         ['restricted_sources'])

    def test_claim_sealed(self) -> None:
        self.edit(CENSUS, self.seal_claim(CENSUS_BIRTH))
        index.update_index(self.root, self.cfg, changed=True)
        self.assert_same()
        self.assertIn(CENSUS_BIRTH, export_decisions(self.root, from_index=True)
                      ['restricted_claims'])
        self.assertIn(CENSUS_BIRTH, site_decisions(self.root, from_index=True)
                      ['restricted_claims'])

    def test_person_marked_living_then_not(self) -> None:
        self.run_fha('person', 'set-living', CODY, 'true')
        self.assert_same()
        self.assertIn(CODY, export_decisions(self.root, from_index=True)['withheld'])
        self.run_fha('person', 'set-living', AMY, 'false')
        self.assert_same()
        self.assertNotIn(AMY, export_decisions(self.root, from_index=True)['withheld'])

    def test_death_date_changed(self) -> None:
        self.run_fha('claim', OBITUARY_DEATH, '--date', '2016-01-02')
        self.assert_same()

    def test_restricted_person_merged(self) -> None:
        self.edit(CODY, self.add_field('restricted: by-request'))
        index.update_index(self.root, self.cfg, ids=[CODY])
        self.run_fha('confirm', 'merge', CODY, '--into', GLENN,
                     '--reason', 'the same man under two spellings')
        self.assert_same()
        # The survivor speaks for the restricted record's claims now.
        self.assertIn(GLENN, export_decisions(self.root, from_index=True)['restricted_persons'])

    def test_records_deleted(self) -> None:
        self.edit(OBITUARY, self.seal_claim(OBITUARY_DEATH))
        index.update_index(self.root, self.cfg, changed=True)
        rows = self.row_count()
        self.path_of(OBITUARY).unlink()
        self.path_of(CODY).unlink()
        index.update_index(self.root, self.cfg, changed=True)
        self.assertEqual(self.row_count(), rows - 2)
        self.assert_same()
        self.assertNotIn(OBITUARY_DEATH, export_decisions(self.root, from_index=True)
                         ['restricted_claims'])


class RecordsTheIndexCannotVouchFor(_Case):
    """Each of these must be read from its file, never answered from a row."""

    def test_edited_since_the_index_saw_it(self) -> None:
        # No index update at all: the stored row is for the old text.
        rows = self.row_count()
        self.edit(CODY, self.add_field('restricted: by-request'))
        self.assertEqual(self.row_count(), rows)
        self.assert_same(rebuilt=False)
        self.assertIn(CODY, export_decisions(self.root, from_index=True)['restricted_persons'])
        self.assertIn(CODY, site_decisions(self.root, from_index=True)['restricted_persons'])

    def test_older_copy_put_back(self) -> None:
        # A copy with an older time than the indexed file, as a restore from
        # a backup leaves it: the watermark alone would call the index fresh.
        path = self.path_of(THOMAS)
        stamp = path.stat().st_mtime
        path.write_text(path.read_text(encoding='utf-8').replace(
            '---\n', '---\nrestricted: by-request\n', 1), encoding='utf-8', newline='')
        os.utime(path, (stamp - 1000, stamp - 1000))
        self.assert_same(rebuilt=False)
        self.assertIn(THOMAS, export_decisions(self.root, from_index=True)
                      ['restricted_persons'])

    def test_edited_with_its_old_time_put_back(self) -> None:
        # A tool that keeps file times (a sync, a copy) can leave the edited
        # file with the very time the index stored; its size still differs.
        path = self.path_of(CODY)
        before = path.stat()
        path.write_text(path.read_text(encoding='utf-8').replace(
            '---\n', '---\nrestricted: by-request\n', 1), encoding='utf-8', newline='')
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assert_same(rebuilt=False)
        self.assertIn(CODY, export_decisions(self.root, from_index=True)['restricted_persons'])

    def test_person_with_no_frontmatter(self) -> None:
        def strip(text: str) -> str:
            return re.sub(r'\A---\n.*?\n---\n', '', text, count=1, flags=re.S)
        path = self.edit(CODY, strip)
        index.update_index(self.root, self.cfg, changed=True)
        rel = str(path.relative_to(self.root))
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            self.assertIsNone(conn.execute(
                'SELECT 1 FROM record_privacy WHERE path = ?', (rel,)).fetchone())
        finally:
            conn.close()
        self.assert_same(rebuilt=False)

    def test_source_whose_claims_will_not_read(self) -> None:
        self.edit(CENSUS, lambda t: t.replace('```yaml\n', '```yaml\n- [unclosed\n', 1))
        index.update_index(self.root, self.cfg, changed=True)
        self.assert_same()
        # Its claims are not in the index at all, and the site says the
        # source's claims could not be read: it came from the file.
        site = site_decisions(self.root, from_index=True)
        self.assertTrue(any('could not be read' in m for m in site['messages']))

    def test_marker_that_is_not_a_word(self) -> None:
        rows = self.row_count()
        self.edit(CODY, self.add_field('restricted: 1'))
        index.update_index(self.root, self.cfg, ids=[CODY])
        self.assertEqual(self.row_count(), rows - 1)
        self.assert_same()

    def test_damaged_row(self) -> None:
        answered = records_answered_by_index(self.root)
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            conn.execute("UPDATE record_privacy SET marker = '{' WHERE path = "
                         '(SELECT path FROM persons WHERE id = ?)', (CODY,))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(records_answered_by_index(self.root), answered - 1)
        self.assert_same(rebuilt=False)

    def test_index_without_the_table(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            conn.execute('DROP TABLE record_privacy')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(records_answered_by_index(self.root), 0)
        self.assert_same(rebuilt=False)


@contextlib.contextmanager
def _unopenable(path: Path):
    """`path` cannot be opened by this user while the block runs: a real
    deny where the platform gives one (an ACL deny on Windows, mode 000 on
    POSIX when not root), else every open of it refused."""
    if os.name == 'nt' and shutil.which('icacls'):
        user = subprocess.run(['whoami'], capture_output=True, text=True,
                              check=True).stdout.strip()
        subprocess.run(['icacls', str(path), '/deny', f'{user}:(RD)'],
                       capture_output=True, check=True)
        try:
            yield
        finally:
            subprocess.run(['icacls', str(path), '/remove:d', user],
                           capture_output=True, check=True)
        return
    if os.name == 'posix' and hasattr(os, 'geteuid') and os.geteuid() != 0:
        mode = path.stat().st_mode
        path.chmod(0)
        try:
            yield
        finally:
            path.chmod(mode)
        return
    target = os.path.normcase(os.path.abspath(path))
    real_os_open, real_io_open = os.open, io.open

    def refused(p) -> bool:
        return os.path.normcase(os.path.abspath(os.fspath(p))) == target

    def os_open(p, *a, **kw):
        if refused(p):
            raise PermissionError(13, 'Permission denied', os.fspath(p))
        return real_os_open(p, *a, **kw)

    def io_open(p, *a, **kw):
        if isinstance(p, (str, os.PathLike)) and refused(p):
            raise PermissionError(13, 'Permission denied', os.fspath(p))
        return real_io_open(p, *a, **kw)
    with mock.patch('os.open', os_open), mock.patch('io.open', io_open), \
            mock.patch('builtins.open', io_open):
        yield


class RecordThatNoLongerOpens(_Case):
    """A file whose permissions changed after it was indexed keeps its time
    and size, so only opening it shows a fresh read would fail and withhold
    the person. Both readers must withhold, exactly as from the records."""

    def test_person_record_denied(self) -> None:
        path = self.path_of(CODY)
        rel = str(path.relative_to(self.root))
        before = records_answered_by_index(self.root)
        with _unopenable(path):
            self.assertEqual(records_answered_by_index(self.root), before - 1)
            export = export_decisions(self.root, from_index=True)
            self.assertEqual(export, export_decisions(self.root, from_index=False))
            self.assertIn(CODY, export['restricted_persons'])
            self.assertIn(rel, export['unreadable_persons'])
            site = site_decisions(self.root, from_index=True)
            self.assertEqual(site, site_decisions(self.root, from_index=False))
            self.assertIn(CODY, site['restricted_persons'])
            self.assertTrue(any('could not read' in m for m in site['messages']))

    def test_source_record_denied(self) -> None:
        path = self.path_of(OBITUARY)
        with _unopenable(path):
            export = export_decisions(self.root, from_index=True)
            self.assertEqual(export, export_decisions(self.root, from_index=False))
            self.assertIn(OBITUARY, export['restricted_sources'])
            site = site_decisions(self.root, from_index=True)
            self.assertEqual(site, site_decisions(self.root, from_index=False))
            self.assertIn(OBITUARY, site['restricted_sources'])


class RowsFromOtherTools(_Case):
    """A row holds what the tools of its day worked out from the record. After
    `fha update-tools` a rule may have changed (#598 made restricted names
    compare by `same_name_key`), so no row is trusted unless the running tools
    built the index; a full `fha index` makes the rows good again."""

    # Typed with two spaces: the older rule stored it so, while the current
    # one compares `same_name_key` ("tommy secretname"), which the link in
    # the biography matches. An older row would miss it and print the name.
    PRIVATE = 'Tommy  Secretname'

    def _old_rule(self, meta):
        # `person_restricted_names` before #598: the names as written.
        return {v for v, restricted in _lib._person_other_names(meta) if restricted}

    def _index_with_older_tools(self) -> None:
        self.edit(THOMAS, lambda t: t.replace(
            '---\n', f'---\nalso_known_as:\n  - value: {self.PRIVATE}\n    restricted: true\n', 1
        ).replace('## Biography\n', '## Biography\n\nAs a boy he was [[Tommy Secretname]].\n', 1))
        with mock.patch.object(_lib, 'person_restricted_names', self._old_rule), \
                mock.patch.object(index, 'tools_fingerprint', lambda: 'older-tools'):
            index.build_index(self.root, self.cfg)
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            stored = conn.execute(
                'SELECT rp.restricted_names FROM record_privacy rp '
                'JOIN persons p ON p.path = rp.path WHERE p.id = ?', (THOMAS,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(stored[0], f'["{self.PRIVATE}"]')   # the older rule's value

    def test_changed_rule_reads_every_record(self) -> None:
        self._index_with_older_tools()
        self.assertEqual(records_answered_by_index(self.root), 0)
        self.assert_same(rebuilt=False)
        names = site_decisions(self.root, from_index=True)['restricted_names']
        self.assertEqual(names.get(THOMAS), [same_name_key(self.PRIVATE)])

    def test_site_publishes_nothing_private(self) -> None:
        self._index_with_older_tools()
        out = Path(self._tmp.name) / 'site'
        self.run_fha('site', '--standalone', '--out', str(out))
        leaks = [p for p in out.rglob('*') if p.is_file() and p.suffix in ('.html', '.js', '.json')
                 and 'Secretname' in p.read_text(encoding='utf-8', errors='ignore')]
        self.assertEqual(leaks, [])

    def test_fingerprint_mismatch_reads_files_for_export(self) -> None:
        answered = records_answered_by_index(self.root)
        self.assertGreater(answered, 0)
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            conn.execute("UPDATE meta SET value = 'older' WHERE key = 'tools_fingerprint'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(records_answered_by_index(self.root), 0)
        reads = []
        real = _lib._export_marker

        def counting(root, rel):
            reads.append(rel)
            return real(root, rel)
        with mock.patch.object(_lib, '_export_marker', counting):
            export_decisions(self.root, from_index=True)
        self.assertGreaterEqual(len(reads), answered)

    def test_missing_fingerprint_reads_every_record(self) -> None:
        conn = sqlite3.connect(str(self.root / '.cache' / 'index.sqlite'))
        try:
            conn.execute("DELETE FROM meta WHERE key = 'tools_fingerprint'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(records_answered_by_index(self.root), 0)
        self.assert_same(rebuilt=False)

    def test_full_index_with_current_tools_trusts_rows_again(self) -> None:
        self._index_with_older_tools()
        self.assertEqual(records_answered_by_index(self.root), 0)
        self.run_fha('index')
        self.assertGreater(records_answered_by_index(self.root), 0)
        self.assert_same(rebuilt=False)
        names = site_decisions(self.root, from_index=True)['restricted_names']
        self.assertEqual(names.get(THOMAS), [same_name_key(self.PRIVATE)])

    def test_no_mixed_index_after_a_write_under_new_tools(self) -> None:
        # Only a full rebuild stamps the index. A write's catch-up under new
        # tools leaves the old stamp, so nothing in it is trusted; a targeted
        # `fha index` sees the old stamp and rebuilds everything.
        self._index_with_older_tools()
        self.run_fha('person', 'set-living', CODY, 'true')
        self.assertEqual(records_answered_by_index(self.root), 0)
        self.assert_same(rebuilt=False)
        index.update_index(self.root, self.cfg, ids=[CODY])
        self.assertGreater(records_answered_by_index(self.root), 0)
        self.assert_same(rebuilt=False)
        names = site_decisions(self.root, from_index=True)['restricted_names']
        self.assertEqual(names.get(THOMAS), [same_name_key(self.PRIVATE)])


if __name__ == '__main__':
    unittest.main()
