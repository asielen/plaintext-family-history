"""
test_doctor.py - fha doctor: counts parity, degraded checks, exit ladder.

Doctor had no dedicated tests. Three contracts locked here:

  - Counts parity: the index path (_counts_from_index, WHERE restricted = 1)
    and the scan path (_counts_from_scan, frontmatter walk) must report
    identical restricted/living counts - including a source restricted by a
    TYPED value (`restricted: by-request`, SPEC §19), which the old narrow
    `in (True, 'true')` idiom dropped on both paths: the index write stored 0
    and the scan test skipped it.

  - Degraded checks: a broken capture module (a partial tools update, say)
    must degrade the staged-captures check to a warning line with a next
    step, never kill the whole health report - doctor is the tool a human
    reaches for when something is already broken.

  - Exit ladder: a fresh archive with no caches built lands on 1 (warnings
    only - design decision D5, TOOLING §3a), never 2/3; an unreachable
    mapped root is an error (2).

Synthetic tmp archives only - the real archive is never a test bed.
"""

import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
import capture
import doctor
import index
from _lib import (
    EXIT_ERRORS, EXIT_WARNINGS, PYPDF_REQUIREMENT, index_manifest_path, pip_command,
    record_path_manifest, write_path_manifest,
)


_PERSON = '''---
id: {pid}
name: {name}
living: {living}
tier: stub
---

# {name}
'''

_SOURCE = '''---
id: {sid}
title: {title}
source_type: other
{line}---

## Claims
'''


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _make_archive(root: Path) -> None:
    """A small synthetic archive: three persons (living true/unknown/false)
    and three sources (restricted by-request / true / unrestricted). The
    by-request source is the parity linchpin - a typed value must count as
    restricted on both the index and scan paths."""
    _write(root / 'fha.yaml', 'roots: {}\n')
    _write(root / 'people' / 'smith__alice_P-aaaaaaaaaa.md',
           _PERSON.format(pid='P-aaaaaaaaaa', name='Alice Smith', living='true'))
    _write(root / 'people' / 'smith__bob_P-bbbbbbbbbb.md',
           _PERSON.format(pid='P-bbbbbbbbbb', name='Bob Smith', living='unknown'))
    _write(root / 'people' / 'smith__carol_P-cccccccccc.md',
           _PERSON.format(pid='P-cccccccccc', name='Carol Smith', living='false'))
    _write(root / 'sources' / 'other' / 'letter_S-1111111111.md',
           _SOURCE.format(sid='S-1111111111', title='Private letter',
                          line='restricted: by-request\n'))
    _write(root / 'sources' / 'other' / 'diary_S-2222222222.md',
           _SOURCE.format(sid='S-2222222222', title='Family diary',
                          line='restricted: true\n'))
    _write(root / 'sources' / 'other' / 'census_S-3333333333.md',
           _SOURCE.format(sid='S-3333333333', title='Census page', line=''))


def _scandir_denying(unreadable: Path):
    """An os.scandir stand-in that refuses to list `unreadable`.

    The fault goes in at `os.scandir` because `os.walk` resolves it at call
    time on every supported Python - that is what makes the `onerror` seam
    observable here. chmod cannot produce this: CI runs as root, which ignores
    mode bits, and Windows has no equivalent.

    What this deliberately does NOT rely on: that pathlib's `rglob` reaches the
    disk the same way. It does on 3.11/3.12/3.14, but NOT on 3.10
    (pathlib routes through an accessor object that bound `os.scandir` at
    import time, so a later patch is invisible) and not on 3.13. So the
    injection does not reproduce the pre-fix `rglob` behaviour on every version
    we support - a regression back to `rglob` is still caught everywhere, but
    on 3.10 it is caught by the warning going missing rather than by the
    folder reading as empty.
    """
    real_scandir = os.scandir
    target = unreadable.resolve()

    def scandir(path='.'):
        try:
            denied = Path(path).resolve() == target
        except (TypeError, ValueError, OSError):
            denied = False
        if denied:
            err = PermissionError(13, 'Permission denied')
            err.filename = str(path)
            raise err
        return real_scandir(path)

    return scandir


class StaleIndexCauseTests(unittest.TestCase):
    """"Stale, run fha index" is a dead end when fha index cannot fix it.

    A record folder that will not list holds the index at stale by design
    (the watermark reports 'now' rather than a number it cannot stand behind),
    so the human runs `fha index`, it stays stale, and doctor - the tool whose
    whole job is explaining the archive to him - has nothing more to say.
    `fha index` and `fha lint` (W123) both name the folder; doctor must too."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)
        index.build_index(self.root, {})
        # Age the records and the index into the past, index last: without the
        # shut folder this archive reads 'fresh', so the test cannot pass by
        # accident. (Pushing the index into the FUTURE instead would mask the
        # fix - the honest 'now' watermark an unreadable folder produces would
        # still be older than the db.)
        now = time.time()
        for q in self.root.rglob('*'):
            if q.is_file() and '.cache' not in q.parts:
                os.utime(q, (now - 600, now - 600))
        os.utime(self.root / '.cache' / 'index.sqlite', (now - 300, now - 300))
        # #48: the #48 path manifest build_index wrote captured each record's
        # mtime BEFORE this loop rewound it, so every record now reads as
        # "modified" against that stale snapshot - a real staleness signal in
        # general (the file's mtime genuinely no longer matches what the
        # cache last saw), but not the one this test class is about. Resync
        # the manifest to the now-aged mtimes, exactly as an archive that had
        # legitimately settled into this state (aged records, an index built
        # after them) would have on disk - `newest_record_mtime` is a max, so
        # bumping every file down together does not need a real rebuild to
        # stay internally consistent, only the manifest catching up to it.
        write_path_manifest(index_manifest_path(self.root), record_path_manifest(self.root))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _report(self, denied: Path):
        with unittest.mock.patch('os.scandir', new=_scandir_denying(denied)):
            result = doctor.run_doctor(self.root, {})
        return result, '\n'.join(result.data['lines'])

    def test_without_a_shut_folder_the_index_reads_fresh(self) -> None:
        result = doctor.run_doctor(self.root, {})
        check = next(c for c in result.data['checks'] if c['id'] == 'index')
        self.assertEqual(check['status'], 'ok')

    def test_the_stale_line_names_the_folder_and_the_real_fix(self) -> None:
        result, report = self._report(self.root / 'sources' / 'other')
        self.assertIn('index: ', report)
        self.assertIn('stale', report)
        self.assertIn('sources/other', report)
        self.assertIn('could not be opened', report)
        self.assertIn('reconnect it', report)
        check = next(c for c in result.data['checks'] if c['id'] == 'index')
        self.assertEqual(check['unreadable_dirs'], ['sources/other'])

    def test_the_stale_diagnosis_walks_each_record_tree_only_once(self) -> None:
        # Audit finding: naming WHICH folder was unreadable used to be a
        # second, independent walk of the exact same sources/people/notes
        # trees `_index_freshness`'s own watermark computation had just
        # walked - the same duplicate-expensive-walk shape already fixed
        # once elsewhere in this suite (report.py's places.run_candidates()
        # history). The diagnosis must walk each record tree exactly once,
        # whether or not a folder turns out to be unreadable. The whole check
        # is left out: it takes its own listing as it begins, so that a file
        # saved while it runs is known to have changed (`last_check`).
        calls: list[Path] = []
        real = _lib._scan_md_entries

        def spy(root, *a, **kw):
            calls.append(Path(root))
            return real(root, *a, **kw)

        with unittest.mock.patch.object(_lib, '_scan_md_entries', side_effect=spy), \
                unittest.mock.patch('lint.run_lint_silent', return_value=(0, 0, [])):
            self._report(self.root / 'sources' / 'other')
        record_trees = (self.root / 'sources', self.root / 'people', self.root / 'notes')
        tree_calls = [p for p in calls if p in record_trees]
        self.assertEqual(sorted(tree_calls), sorted(set(record_trees)), tree_calls)

    def test_the_scanned_counts_say_they_are_a_floor(self) -> None:
        # These count privacy-bearing records, and they are counted by
        # walking the same folders that would not open.
        _result, report = self._report(self.root / 'people')
        self.assertIn('counts (scanned', report)
        self.assertIn('counted low', report)

    def test_a_readable_archive_says_none_of_this(self) -> None:
        report = '\n'.join(doctor.run_doctor(self.root, {}).data['lines'])
        self.assertNotIn('could not be opened', report)
        self.assertNotIn('counted low', report)


class CountsParityTests(unittest.TestCase):
    """Index-backed and scan-backed counts must agree exactly (the report
    switches between them on freshness, so a disagreement shows the human
    two different archives depending on when he last ran `fha index`)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_index_and_scan_counts_agree_including_typed_restricted(self) -> None:
        scan = doctor._counts_from_scan(self.root)
        index.build_index(self.root, {})
        idx = doctor._counts_from_index(self.root)
        self.assertIsNotNone(idx, 'index counts unavailable after a fresh build')
        self.assertEqual(idx, scan)
        # And both agree on the truth: by-request + true = 2 restricted
        # (the typed value counted), one living, one unknown-living.
        self.assertEqual(scan, {'restricted': 2, 'living': 1, 'unknown': 1, 'unread': 0})


class StagedCapturesDegradeTests(unittest.TestCase):
    """A failing `capture.staged_bundles` must not kill the report: the
    staged-captures check degrades to a warning line naming the next step,
    every later section (counts, E018, backup reminder) still renders, and
    the exit lands on the warnings rung at worst-error, never a traceback."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_report_completes_when_staged_bundles_raises(self) -> None:
        def _boom(fha_config, **_kwargs):
            raise RuntimeError('bundles exploded')

        orig = capture.staged_bundles
        capture.staged_bundles = _boom
        try:
            result = doctor.run_doctor(self.root, {})
        finally:
            capture.staged_bundles = orig

        report = '\n'.join(result.data['lines'])
        self.assertIn('staged captures', report)
        self.assertIn('check skipped', report)
        self.assertIn('bundles exploded', report)
        self.assertIn('fha capture --ingest', report)   # the next step is named
        # The report ran to its end: counts and the closing backup reminder
        # both rendered after the failed check.
        self.assertIn('sources restricted:', report)
        self.assertIn('Backup policy', report)
        statuses = {c['id']: c['status'] for c in result.data['checks']}
        self.assertEqual(statuses.get('staged-captures'), 'warn')
        # Warnings at least (the degraded check contributes 1); errors only
        # if some other check independently found one - never clean, never 3.
        self.assertIn(result.exit_code, (EXIT_WARNINGS, EXIT_ERRORS))


class ExitLadderTests(unittest.TestCase):
    """The 0/1/2 ladder: a fresh archive with nothing built yet is warnings
    (D5 - doctor must be safe and useful before any caches exist); a broken
    mapped root is an error."""

    def test_fresh_empty_archive_exits_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / 'fha.yaml', 'roots: {}\n')
            result = doctor.run_doctor(root, {})
            self.assertEqual(result.exit_code, EXIT_WARNINGS)
            report = '\n'.join(result.data['lines'])
            self.assertIn('not yet built', report)   # absent index = warn, not error

    def test_unreachable_mapped_root_exits_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = str(root / 'no-such-folder')
            _write(root / 'fha.yaml', f'roots:\n  photos: {missing}\n')
            result = doctor.run_doctor(root, {'roots': {'photos': missing}})
            self.assertEqual(result.exit_code, EXIT_ERRORS)
            self.assertFalse(result.ok)
            self.assertIn('not reachable', '\n'.join(result.data['lines']))


class PypdfVersionTests(unittest.TestCase):
    """A genealogist whose pypdf is 7.2 or newer gets PDF text with words
    split apart ("Tho mas Hart ley"), so searches miss pages; doctor says so
    and prints the capped install command, the same cap requirements.txt sets."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, version):
        import importlib.metadata as real_md
        import importlib.util as real_ilu
        real_find_spec = real_ilu.find_spec
        real_version = real_md.version

        def fake_find_spec(name, *a, **kw):
            if name == 'pypdf':
                return None if version is None else object()
            return real_find_spec(name, *a, **kw)

        def fake_version(name):
            if name == 'pypdf':
                return version
            return real_version(name)

        with unittest.mock.patch('importlib.util.find_spec', side_effect=fake_find_spec), \
             unittest.mock.patch('importlib.metadata.version', side_effect=fake_version):
            result = doctor.run_doctor(self.root, {})
        check = next(c for c in result.data['checks'] if c['id'] == 'pypdf')
        line = next(l for l in result.data['lines'] if l.startswith('pypdf ('))
        return result, check, line

    def test_pypdf_7_2_warns_that_words_split_and_gives_the_capped_command(self) -> None:
        for version in ('7.2.0', '7.10.1', '8.0'):
            with self.subTest(version=version):
                result, check, line = self._run(version)
                self.assertEqual(check['status'], 'warn')
                self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)
                self.assertIn('words split apart', line)
                self.assertIn('searches miss', line)
                self.assertEqual(check['next_step'], pip_command(PYPDF_REQUIREMENT))
                self.assertIn(pip_command(PYPDF_REQUIREMENT), line)

    def test_pypdf_below_7_2_is_ok(self) -> None:
        for version in ('4.0.0', '6.14.2', '7.1.1'):
            with self.subTest(version=version):
                _result, check, _line = self._run(version)
                self.assertEqual(check['status'], 'ok')

    def test_missing_pypdf_offers_the_capped_command(self) -> None:
        _result, check, line = self._run(None)
        self.assertEqual(check['status'], 'info')
        self.assertEqual(check['next_step'], pip_command(PYPDF_REQUIREMENT))
        self.assertIn(pip_command(PYPDF_REQUIREMENT), line)


class MediaOptionalDependencyTests(unittest.TestCase):
    """`fha media probe`'s two backends (#44), reported the way exiftool
    (binary, warn-if-missing) and Pillow/pypdf (optional package,
    info-if-missing) already are - ffprobe is the primary so its absence
    warns, PyAV is only the fallback so its absence alone is informational."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _check(self, result, check_id: str) -> dict:
        return next(c for c in result.data['checks'] if c['id'] == check_id)

    def test_ffprobe_present_is_ok_and_never_warns(self) -> None:
        with unittest.mock.patch('doctor.shutil.which',
                                 side_effect=lambda name: '/usr/bin/%s' % name):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'ffprobe')
        self.assertEqual(check['status'], 'ok')

    def test_ffprobe_missing_warns_and_names_the_fix(self) -> None:
        real_which = shutil.which

        def fake_which(name):
            if name == 'ffprobe':
                return None
            return real_which(name)

        with unittest.mock.patch('doctor.shutil.which', side_effect=fake_which):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'ffprobe')
        self.assertEqual(check['status'], 'warn')
        self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)
        report = '\n'.join(result.data['lines'])
        self.assertIn('ffprobe', report)
        self.assertIn('media probe', report)

    def test_pyav_missing_is_informational_only_never_a_warning(self) -> None:
        """PyAV is only the fallback (ffprobe is primary) - its own absence
        must not, by itself, move the exit code the way ffprobe's does.

        `run_doctor` does `import importlib.util as _ilu` LOCALLY (matching
        the existing Jinja2/Pillow/pypdf checks right above it), so the alias
        is bound to the one real `importlib.util` module object each call -
        patching `find_spec` there, not a nonexistent `doctor._ilu`, is what
        actually reaches it.
        """
        import importlib.util as real_ilu
        real_find_spec = real_ilu.find_spec

        def fake_find_spec(name, *a, **kw):
            if name == 'av':
                return None
            return real_find_spec(name, *a, **kw)

        with unittest.mock.patch('doctor.shutil.which',
                                 side_effect=lambda name: '/usr/bin/%s' % name), \
             unittest.mock.patch('importlib.util.find_spec', side_effect=fake_find_spec):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'pyav')
        self.assertEqual(check['status'], 'info')

    def test_no_first_pages_of_pdfs_is_information_with_the_command_for_them(self) -> None:
        import importlib.util as real_ilu
        real_find_spec = real_ilu.find_spec
        with unittest.mock.patch(
                'importlib.util.find_spec',
                side_effect=lambda name, *a, **kw: None if name == 'pypdfium2'
                else real_find_spec(name, *a, **kw)):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'pypdfium2')
        self.assertEqual((check['status'], check['next_step']), ('info', pip_command('pypdfium2')))
        line = next(x for x in result.data['lines'] if x.startswith('pypdfium2'))
        self.assertIn('`fha site pictures`', line)

    def test_pyav_present_is_ok(self) -> None:
        with unittest.mock.patch('doctor.shutil.which',
                                 side_effect=lambda name: '/usr/bin/%s' % name):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'pyav')
        self.assertIn(check['status'], ('ok', 'info'))   # 'ok' when PyAV is actually installed here

    def test_ffmpeg_absent_is_info_and_says_recordings_need_it(self) -> None:
        # Without ffmpeg the shared site plays no recordings (TOOLING §12).
        with unittest.mock.patch(
                'doctor.shutil.which',
                side_effect=lambda name: None if name == 'ffmpeg' else '/usr/bin/%s' % name):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'ffmpeg')
        self.assertEqual(check['status'], 'info')
        self.assertIn('recordings', '\n'.join(result.data['lines']))

    def test_ffmpeg_present_is_ok(self) -> None:
        with unittest.mock.patch('doctor.shutil.which',
                                 side_effect=lambda name: '/usr/bin/%s' % name):
            result = doctor.run_doctor(self.root, {})
        self.assertEqual(self._check(result, 'ffmpeg')['status'], 'ok')

    def test_pdftotext_absent_is_info_not_warning(self) -> None:
        # #281: pdftotext is `fha source extract`'s optional third reader.
        with unittest.mock.patch(
                'doctor.shutil.which',
                side_effect=lambda name: None if name == 'pdftotext' else '/usr/bin/%s' % name):
            result = doctor.run_doctor(self.root, {})
        check = self._check(result, 'pdftotext')
        self.assertEqual(check['status'], 'info')
        self.assertIn('poppler', check['next_step'])

    def test_pdftotext_present_is_ok(self) -> None:
        with unittest.mock.patch('doctor.shutil.which',
                                 side_effect=lambda name: '/usr/bin/%s' % name):
            result = doctor.run_doctor(self.root, {})
        self.assertEqual(self._check(result, 'pdftotext')['status'], 'ok')


class BackupStampTests(unittest.TestCase):
    """The backup reminder reads real state from `.cache/last_backup.json`
    (written by `fha backup`) - the actual date and zip when a stamp exists,
    an honest "none recorded" when it doesn't - and stays info-level either
    way: the reminder's job is to name the command and the date, never to
    turn a fresh archive's health check red (plan 04 / TOOLING §13e)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _backup_check(self, result) -> dict:
        return next(c for c in result.data['checks'] if c['id'] == 'backup')

    def test_stamp_present_reports_date_and_zip(self) -> None:
        stamp = {
            'date': (datetime.datetime.now() - datetime.timedelta(days=3)
                     ).isoformat(timespec='seconds'),
            'zip': str(self.root.parent / 'arch-backups' / 'arch-backup_x.zip'),
            'files': 12, 'bytes': 3456, 'assets_included': False,
        }
        cache = self.root / '.cache'
        cache.mkdir(exist_ok=True)
        (cache / 'last_backup.json').write_text(json.dumps(stamp), encoding='utf-8')

        result = doctor.run_doctor(self.root, {})
        check = self._backup_check(result)
        self.assertEqual(check['status'], 'ok')
        self.assertIn('3 days ago', check['detail'])
        self.assertIn('arch-backup_x.zip', check['detail'])
        report = '\n'.join(result.data['lines'])
        self.assertIn('last backup:', report)
        self.assertIn('records only', report)
        # Exit contribution stays CLEAN: only the usual fresh-archive
        # warnings (absent caches) set the code, never the backup check.
        self.assertEqual(result.exit_code, EXIT_WARNINGS)

    def test_an_incomplete_backup_says_so_where_he_reads_it(self) -> None:
        """The stamp is where a human checks whether he is covered.

        `fha backup` refuses to write a zip it could not fill, so only his own
        --allow-incomplete run can produce this stamp - and "last backup: 1
        day ago" over a zip missing half his photos is the same false comfort
        one layer further out."""
        stamp = {
            'date': (datetime.datetime.now() - datetime.timedelta(days=1)
                     ).isoformat(timespec='seconds'),
            'zip': str(self.root.parent / 'arch-backup_x-INCOMPLETE.zip'),
            'files': 3, 'bytes': 99, 'assets_included': True,
            'complete': False, 'unreadable_dirs': ['photos/1975'],
        }
        cache = self.root / '.cache'
        cache.mkdir(exist_ok=True)
        (cache / 'last_backup.json').write_text(json.dumps(stamp), encoding='utf-8')

        result = doctor.run_doctor(self.root, {})
        report = '\n'.join(result.data['lines'])
        self.assertIn('INCOMPLETE', report)
        self.assertIn('photos/1975', report)
        self.assertIn('fha backup', report)
        check = self._backup_check(result)
        self.assertIn('incomplete', check['detail'])
        # Still info-level: he chose this backup, and the check's documented
        # contract is that it never moves the exit code.
        self.assertEqual(check['status'], 'info')

    def test_a_stamp_without_the_complete_key_is_read_as_complete(self) -> None:
        # Written before the key existed; it was a complete backup and must
        # not start reporting itself as short.
        stamp = {
            'date': datetime.datetime.now().isoformat(timespec='seconds'),
            'zip': 'old.zip', 'files': 1, 'bytes': 1, 'assets_included': False,
        }
        cache = self.root / '.cache'
        cache.mkdir(exist_ok=True)
        (cache / 'last_backup.json').write_text(json.dumps(stamp), encoding='utf-8')
        result = doctor.run_doctor(self.root, {})
        self.assertNotIn('INCOMPLETE', '\n'.join(result.data['lines']))
        self.assertEqual(self._backup_check(result)['status'], 'ok')

    def test_stamp_absent_names_the_command_and_stays_clean(self) -> None:
        result = doctor.run_doctor(self.root, {})
        check = self._backup_check(result)
        self.assertEqual(check['status'], 'info')
        self.assertIn('fha backup', check['next_step'])
        report = '\n'.join(result.data['lines'])
        self.assertIn('none recorded', report)
        self.assertIn('restore = unzip', report)
        self.assertEqual(result.exit_code, EXIT_WARNINGS)

    def test_timezone_aware_stamp_date_reports_instead_of_crashing(self) -> None:
        """A stamp date carrying a timezone (a hand-edit, a foreign tool's
        stamp) must report normally: naive-now minus aware-when used to raise
        an uncaught TypeError that killed the whole doctor run, violating the
        check's 'unreadable = treated as absent' promise."""
        when = (datetime.datetime.now(datetime.timezone.utc)
                - datetime.timedelta(days=3))
        stamp = {
            'date': when.isoformat(timespec='seconds'),   # e.g. ...+00:00
            'zip': str(self.root.parent / 'arch-backups' / 'arch-backup_x.zip'),
            'files': 12, 'bytes': 3456, 'assets_included': False,
        }
        cache = self.root / '.cache'
        cache.mkdir(exist_ok=True)
        (cache / 'last_backup.json').write_text(json.dumps(stamp), encoding='utf-8')

        result = doctor.run_doctor(self.root, {})
        check = self._backup_check(result)
        self.assertEqual(check['status'], 'ok')
        self.assertIn('3 days ago', check['detail'])
        self.assertIn('last backup:', '\n'.join(result.data['lines']))
        self.assertEqual(result.exit_code, EXIT_WARNINGS)

    def test_unreadable_stamp_degrades_to_none_recorded(self) -> None:
        cache = self.root / '.cache'
        cache.mkdir(exist_ok=True)
        (cache / 'last_backup.json').write_text('{not json', encoding='utf-8')
        result = doctor.run_doctor(self.root, {})
        check = self._backup_check(result)
        self.assertEqual(check['status'], 'info')
        self.assertIn('unreadable', check['detail'])
        self.assertIn('fha backup', check['next_step'])
        self.assertEqual(result.exit_code, EXIT_WARNINGS)


@unittest.skipUnless(shutil.which('git'), 'requires git on PATH')
class SourcesGitignoreTests(unittest.TestCase):
    """#57: an unanchored `.gitignore` pattern (`photos/` instead of
    `/photos/`) also matches `sources/photos/` at any depth - silently
    dropping SOURCE RECORDS from version control, not the binary asset the
    pattern was meant for. Nothing else surfaces this (lint is clean, `git
    status` shows nothing), so doctor has to ask git directly - and stay
    silent, never crash, when there is no git repo or no git binary at all,
    since neither is an error condition for doctor."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'fha.yaml',
               'roots:\n  photos: photos\n  documents: documents\n')
        (self.root / 'photos').mkdir()
        (self.root / 'documents').mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _fha_config(self) -> dict:
        return {'roots': {'photos': 'photos', 'documents': 'documents'}}

    def _gitignore_check(self, result):
        return next(
            (c for c in result.data['checks'] if c['id'] == 'sources_gitignore'),
            None,
        )

    def test_unanchored_pattern_is_flagged_with_pattern_and_fix(self) -> None:
        _write(self.root / '.gitignore', 'photos/\ndocuments/\ninbox/\n')
        (self.root / 'sources' / 'photos').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('sources ignored', report)
        self.assertIn('sources/photos', report)
        self.assertIn('photos/', report)          # the offending pattern, named
        self.assertIn('/photos/', report)         # the one-line repair, named
        check = self._gitignore_check(result)
        self.assertIsNotNone(check, 'doctor must report a sources_gitignore finding')
        self.assertEqual(check['status'], 'warn')
        self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)

    def test_anchored_pattern_is_clean(self) -> None:
        _write(self.root / '.gitignore', '/photos/\n/documents/\n/inbox/\n')
        (self.root / 'sources' / 'photos').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertNotIn('sources ignored', report)
        self.assertIsNone(self._gitignore_check(result))

    def test_no_gitignore_file_is_clean(self) -> None:
        (self.root / 'sources' / 'photos').mkdir(parents=True)
        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._gitignore_check(result))

    def test_not_a_git_repo_is_silent_never_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp2:
            root2 = Path(tmp2)
            _write(root2 / 'fha.yaml', 'roots:\n  photos: photos\n')
            (root2 / 'photos').mkdir()
            _write(root2 / '.gitignore', 'photos/\n')     # no `git init` at all
            (root2 / 'sources' / 'photos').mkdir(parents=True)

            result = doctor.run_doctor(root2, {'roots': {'photos': 'photos'}})
            self.assertIsNone(self._gitignore_check(result))
            self.assertNotIn('sources ignored', '\n'.join(result.data['lines']))

    def test_git_binary_missing_is_silent_never_an_error(self) -> None:
        """A broken PATH (git uninstalled or unreachable) must degrade this
        one check to silence, exactly like the .gitattributes check it
        borrows the pattern from - never a traceback, never a false finding."""
        _write(self.root / '.gitignore', 'photos/\n')
        (self.root / 'sources' / 'photos').mkdir(parents=True)

        orig_run = doctor.subprocess.run

        def _no_git(cmd, **kwargs):
            if 'check-ignore' in cmd:
                raise FileNotFoundError('git not found on PATH')
            return orig_run(cmd, **kwargs)

        doctor.subprocess.run = _no_git
        try:
            result = doctor.run_doctor(self.root, self._fha_config())
        finally:
            doctor.subprocess.run = orig_run

        self.assertIsNone(self._gitignore_check(result))
        self.assertNotIn('sources ignored', '\n'.join(result.data['lines']))

    def test_custom_source_type_folder_is_probed_too(self) -> None:
        """Not just photos/documents from roots: - any real subfolder under
        sources/ is probed, so a custom source_type folder name colliding
        with some other unrelated pattern is caught too."""
        _write(self.root / '.gitignore', 'newspapers/\n')
        (self.root / 'sources' / 'newspapers').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])
        self.assertIn('sources/newspapers', report)

    def test_whitelist_style_gitignore_produces_no_finding(self) -> None:
        """PR #60 review finding 1: `git check-ignore -v` also prints a line
        for a `!`-negated pattern - the path is NOT ignored, and git still
        exits 0 - so a whitelist-shaped .gitignore (`*` then `!sources/` /
        `!sources/**`, the common way to track only sources/ in an otherwise-
        ignored tree) must NOT be reported as a finding. Verified against
        real git first (not reasoned about): `git check-ignore -v` on this
        exact shape prints `.gitignore:3:!sources/**  sources/photos/...`
        and exits 0, while `git add -n` confirms the path is genuinely
        trackable. The old code counted every printed -v line as a finding,
        so this shape produced a false "sources ignored" warning - and its
        remedy (`change !sources/** to /!sources/**`) is invalid syntax that
        git parses as a LITERAL path named "!sources/**", silencing the
        unignore rule and re-ignoring the file: the fix would cause the very
        data-loss bug #57 exists to catch."""
        _write(self.root / '.gitignore', '*\n!sources/\n!sources/**\n')
        (self.root / 'sources' / 'photos').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertNotIn('sources ignored', report)
        self.assertIsNone(self._gitignore_check(result))

    def test_nested_archive_inside_parent_repo_is_still_checked(self) -> None:
        """PR #60 review finding 2: the archive itself need not hold `.git` -
        a normal way to keep an archive is as a records folder inside a
        larger personal git repo, where the archive's files are still
        subject to a `.gitignore` higher up the tree. Verified against real
        git first: `git check-ignore -v` run with cwd set to a subfolder
        that has no `.git` of its own still walks up and answers from the
        parent repo's .gitignore. The old `(archive_root / '.git').exists()`
        gate skipped this case entirely - exactly where #57 bites - even
        though `_check_sources_gitignore` already degrades silently on its
        own when git cannot answer, making the gate redundant everywhere
        else and harmful here."""
        with tempfile.TemporaryDirectory() as tmp2:
            parent = Path(tmp2)
            subprocess.run(['git', 'init', '-q'], cwd=parent, check=True)
            _write(parent / '.gitignore', 'photos/\ndocuments/\ninbox/\n')
            archive = parent / 'family-archive'
            _write(archive / 'fha.yaml',
                   'roots:\n  photos: photos\n  documents: documents\n')
            (archive / 'photos').mkdir()
            (archive / 'documents').mkdir()
            (archive / 'sources' / 'photos').mkdir(parents=True)
            self.assertFalse((archive / '.git').exists(),
                             'the archive itself must NOT hold its own .git')

            result = doctor.run_doctor(archive, self._fha_config())
            report = '\n'.join(result.data['lines'])

            self.assertIn('sources ignored', report)
            check = self._gitignore_check(result)
            self.assertIsNotNone(
                check, 'a nested archive still owes a sources_gitignore finding')

    def test_nested_gitignore_gets_a_remedy_that_actually_works(self) -> None:
        """PR #60 review round 2, finding 1: when the offending pattern lives
        in a NESTED .gitignore (sources/.gitignore, not the archive root's),
        the round-1 anchoring advice - 'change `photos/` to `/photos/`' - is
        a no-op: a leading slash in a nested file anchors to THAT FILE's own
        directory (still sources/photos/), not the archive root. Verified
        against real git: after applying the round-1 advice literally,
        `git add -n sources/photos/rec.md` still refuses the file. The fixed
        report must (a) name the file that actually holds the pattern, (b)
        say plainly that anchoring there will not help, and (c) not repeat
        the round-1 wording verbatim for this case."""
        _write(self.root / 'sources' / '.gitignore', 'photos/\n')
        (self.root / 'sources' / 'photos').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('sources ignored', report)
        self.assertIn('sources/.gitignore', report)          # names the real file
        self.assertIn('sources/photos', report)
        # The round-1 remedy text must NOT be offered for a nested file - it
        # does not fix anything there (verified against real git above).
        self.assertNotIn('anchor it to the archive root', report)
        # A remedy that is verified to work: delete the line, or negate it
        # in place, in the SAME (nested) file.
        self.assertIn('!photos/', report)

    def test_nonascii_source_folder_name_is_reported_cleanly(self) -> None:
        """PR #60 review round 2, finding 2: a `sources/fötos/` folder
        produced a mangled, unfollowable message on Windows - the pattern
        rendered as `fÃ¶tos/` (locale-codepage mis-decode of git's UTF-8
        output) and the probe path arrived C-quoted (`"sources/f\\303\\266
        tos/probe.md"`, since git quotes non-ASCII paths by default), so the
        `.../probe.md` suffix strip silently failed and the raw quoted probe
        path leaked into the report with a stray `/` appended. A genealogy
        archive is exactly where `Kraków`, `Suwałki`, `fötos` appear, so this
        is not a corner case here. Verified against real git first (not
        reasoned about): `git -c core.quotePath=false check-ignore -v`
        prints the path unquoted, and decoding the subprocess output with
        `encoding='utf-8'` (not the implicit locale codepage) renders it
        correctly."""
        _write(self.root / '.gitignore', 'fötos/\n')  # 'fötos/'
        (self.root / 'sources' / 'fötos').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])
        gi_line = next((l for l in result.data['lines']
                         if l.startswith('sources ignored')), '')

        self.assertIn('sources ignored', report)
        self.assertIn('sources/fötos/', gi_line)   # the folder, spelled correctly
        self.assertNotIn('Ã', gi_line)                   # locale-codepage mojibake
        self.assertNotIn('\\303\\266', gi_line)          # git's C-quoted octal escape
        self.assertNotIn('"', gi_line)                   # no stray quoting artifact
        self.assertNotIn('probe.md"', gi_line)            # the failed-strip symptom

    def test_source_folder_name_with_spaces_still_works(self) -> None:
        """Not a bug found in review, but named explicitly as a case that
        must not regress while fixing the non-ASCII quoting/encoding bug
        above: git does NOT C-quote a path for a plain space (only for
        non-ASCII or other special bytes), so this already worked - keep it
        working under the `-c core.quotePath=false` + explicit `utf-8`
        decode change."""
        _write(self.root / '.gitignore', 'family photos/\n')
        (self.root / 'sources' / 'family photos').mkdir(parents=True)

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])
        gi_line = next((l for l in result.data['lines']
                         if l.startswith('sources ignored')), '')

        self.assertIn('sources ignored', report)
        self.assertIn('sources/family photos/', gi_line)
        self.assertNotIn('"', gi_line)


class OrphanedBackPhotosTests(unittest.TestCase):
    """#113: a `-back`/`_back` photo sibling sitting on disk but not listed
    in its source's `files:` - the standing safety net for anything the
    `fha process` import-time fix (its own back-sibling pull-in) didn't
    catch: a photo filed before that fix existed, a variation set the human
    answered "separate"/"skip" for, or anything filed by hand outside
    `fha process` altogether."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'fha.yaml',
               'roots:\n  photos: photos\n  documents: documents\n')
        (self.root / 'photos').mkdir()
        (self.root / 'documents').mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _fha_config(self) -> dict:
        return {'roots': {'photos': 'photos', 'documents': 'documents'}}

    def _finding(self, result, check_id: str = 'orphaned_back_photos'):
        return next(
            (c for c in result.data['checks'] if c['id'] == check_id),
            None,
        )

    def test_unlisted_back_sibling_is_flagged(self) -> None:
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00100-back.jpg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'card_S-1111111111.md', _SOURCE.format(
            sid='S-1111111111', title='Card',
            line='files:\n  - file: photos/x-00100.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('orphaned back scan', report)
        self.assertIn('photos/x-00100-back.jpg', report)
        check = self._finding(result)
        self.assertIsNotNone(check, 'doctor must report an orphaned_back_photos finding')
        self.assertEqual(check['status'], 'warn')
        self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)

    def test_a_note_named_like_a_back_is_not_a_back_scan(self) -> None:
        # #276: `x-back.xmp` (a Lightroom sidecar) and `x-back.md` beside the
        # real back scan are notes, not scans - the same rule `fha process`
        # files by (`_lib.is_back_scan_candidate`). The real back is the
        # one orphan, not one of an "ambiguous" set.
        (self.root / 'photos' / 'x-00700.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00700-back.jpg').write_bytes(b'back')
        (self.root / 'photos' / 'x-00700-back.xmp').write_bytes(b'<x:xmpmeta/>')
        (self.root / 'photos' / 'x-00700-back.md').write_bytes(b'note')
        _write(self.root / 'sources' / 'photos' / 'card7_S-1111111117.md', _SOURCE.format(
            sid='S-1111111117', title='Card 7',
            line='files:\n  - file: photos/x-00700.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('photos/x-00700-back.jpg', report)
        self.assertNotIn('x-00700-back.xmp', report)
        self.assertNotIn('x-00700-back.md', report)
        self.assertNotIn('ambiguous', report.lower())

    def test_a_lone_note_named_like_a_back_is_not_an_orphan(self) -> None:
        (self.root / 'photos' / 'x-00800.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00800-back.md').write_bytes(b'note')
        _write(self.root / 'sources' / 'photos' / 'card8_S-1111111118.md', _SOURCE.format(
            sid='S-1111111118', title='Card 8',
            line='files:\n  - file: photos/x-00800.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())

        self.assertNotIn('x-00800-back.md', '\n'.join(result.data['lines']))

    # ── Codex review, PR #145 followups (PR #161), finding 2 ─────────────────

    def test_unlisted_back_sibling_different_case_is_flagged(self) -> None:
        # Finding #2: a back scan saved in a DIFFERENT CASE than the primary
        # must still be found. The old hand-built candidate check only ever
        # probed the exact lowercase `{base_id}-back{ext}` / `_back{ext}`
        # spellings, so a back saved as `x-00200-BACK.jpg` was invisible to
        # it on a case-sensitive filesystem - the fix scans the directory and
        # parses each candidate's own stem instead, the same way
        # `process.py`'s `_find_back_sibling` already does at import time.
        (self.root / 'photos' / 'x-00200.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00200-BACK.jpg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'card2_S-1111111112.md', _SOURCE.format(
            sid='S-1111111112', title='Card 2',
            line='files:\n  - file: photos/x-00200.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('orphaned back scan', report)
        self.assertIn('photos/x-00200-BACK.jpg', report)
        check = self._finding(result)
        self.assertIsNotNone(check)
        self.assertEqual(check['status'], 'warn')

    def test_unlisted_back_sibling_different_extension_is_flagged(self) -> None:
        # Finding #2: a back scan saved with a DIFFERENT EXTENSION than the
        # primary must still be found - `x-00300-back.jpeg` beside a
        # `x-00300.jpg` primary, invisible to the old
        # `{base_id}-back{PRIMARY's own extension}` guess.
        (self.root / 'photos' / 'x-00300.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00300-back.jpeg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'card3_S-1111111113.md', _SOURCE.format(
            sid='S-1111111113', title='Card 3',
            line='files:\n  - file: photos/x-00300.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('orphaned back scan', report)
        self.assertIn('photos/x-00300-back.jpeg', report)

    # ── Codex review, PR #145 followups (PR #161), finding 5 ─────────────────

    def test_missing_primary_routes_to_reconcile_not_a_dead_process_command(self) -> None:
        # Finding #5: when the source's LISTED primary is itself missing from
        # disk while its back scan still sits there, the suggested command
        # must not be `fha process <missing primary> --more ...` - that
        # command's positional FILE argument would not exist, so it would
        # fail the instant it is run. The suggestion must route to the
        # missing-file recovery path (`fha reconcile`) instead.
        (self.root / 'photos' / 'x-00400-back.jpg').write_bytes(b'back')
        # x-00400.jpg (the listed primary) is deliberately never created.
        _write(self.root / 'sources' / 'photos' / 'card4_S-1111111114.md', _SOURCE.format(
            sid='S-1111111114', title='Card 4',
            line='files:\n  - file: photos/x-00400.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('orphaned back scan', report)
        self.assertIn('missing from disk', report)
        self.assertIn('reconcile', report)
        self.assertNotIn(
            f'{doctor._LAUNCHER} process {doctor.shell_quote("photos/x-00400.jpg")}', report)
        check = self._finding(result)
        self.assertIsNotNone(check)
        self.assertEqual(check['status'], 'warn')

    def test_listed_back_is_clean(self) -> None:
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00100-back.jpg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'card_S-2222222222.md', _SOURCE.format(
            sid='S-2222222222', title='Card',
            line=('files:\n'
                  '  - file: photos/x-00100.jpg\n    is_primary: true\n'
                  '  - file: photos/x-00100-back.jpg\n    role: back\n')))

        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result))
        self.assertNotIn('orphaned back scan', '\n'.join(result.data['lines']))

    def test_no_back_sibling_on_disk_is_clean(self) -> None:
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        _write(self.root / 'sources' / 'photos' / 'card_S-3333333333.md', _SOURCE.format(
            sid='S-3333333333', title='Card',
            line='files:\n  - file: photos/x-00100.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result))

    def test_copy_letter_sibling_is_not_mistaken_for_a_missing_back(self) -> None:
        # #113's own bare-letter shape: a second print of the same negative
        # must not itself trip this check - it is a print/copy variant, not
        # evidence of a missing back scan.
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00100b.jpg').write_bytes(b'second print')
        _write(self.root / 'sources' / 'photos' / 'card_S-4444444444.md', _SOURCE.format(
            sid='S-4444444444', title='Card',
            line='files:\n  - file: photos/x-00100.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result))

    def test_documents_root_entries_are_out_of_scope(self) -> None:
        # A documents-root entry never reaches this check - the file was
        # RENAMED on import, so there is no filename-comparable sibling left
        # to check against on disk (see the function's own docstring for why
        # the document side of #113 is fixed at import time instead).
        (self.root / 'documents' / 'letter-back.txt').write_text('x', encoding='utf-8')
        _write(self.root / 'sources' / 'other' / 'letter_S-5555555555.md', _SOURCE.format(
            sid='S-5555555555', title='Letter',
            line='files:\n  - file: documents/letter_S-5555555555.txt\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result))

    def test_copy_lettered_listed_file_does_not_borrow_plain_prints_back(self) -> None:
        # Codex review finding #6 (PR #145): a source that lists a
        # COPY-LETTERED print (x-00100b.jpg, filed via #113's own copy-letter
        # grammar as a SEPARATE physical item from the plain print) must
        # never have its letter folded off by grouping_stem for this
        # comparison - that would match it against the UNLETTERED print's
        # OWN back scan and recommend attaching a back scan that belongs
        # with a different print to the wrong source.
        (self.root / 'photos' / 'x-00100b.jpg').write_bytes(b'second print')
        (self.root / 'photos' / 'x-00100-back.jpg').write_bytes(b'plain prints back')
        _write(self.root / 'sources' / 'photos' / 'copy_S-6666666666.md', _SOURCE.format(
            sid='S-6666666666', title='Copy',
            line='files:\n  - file: photos/x-00100b.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result))

    def test_print_bs_back_is_never_offered_to_print_a(self) -> None:
        # #209 audit: print A and print B are separate sources, and print B's
        # back is filed on print B's. Doctor used to fold B's copy letter
        # off the candidate and hand print A a ready command attaching it.
        (self.root / 'photos' / 'Smith-Farm-01400.tif').write_bytes(b'print a')
        (self.root / 'photos' / 'Smith-Farm-01400b.tif').write_bytes(b'print b')
        (self.root / 'photos' / 'Smith-Farm-01400b-back.tif').write_bytes(b'b back')
        _write(self.root / 'sources' / 'photos' / 'printa_S-1111111111.md', _SOURCE.format(
            sid='S-1111111111', title='Print A',
            line='files:\n  - file: photos/Smith-Farm-01400.tif\n    is_primary: true\n'))
        _write(self.root / 'sources' / 'photos' / 'printb_S-2222222222.md', _SOURCE.format(
            sid='S-2222222222', title='Print B',
            line=('files:\n  - file: photos/Smith-Farm-01400b.tif\n    is_primary: true\n'
                  '  - file: photos/Smith-Farm-01400b-back.tif\n    role: back\n')))
        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result), '\n'.join(result.data['lines']))

    def test_a_damaged_files_value_elsewhere_does_not_stop_doctor(self) -> None:
        # #209 review: the "listed on any record" pass iterated `files: 1`
        # and raised, so one hand-damaged record disabled the whole report.
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00100-back.jpg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'card_S-1111111111.md', _SOURCE.format(
            sid='S-1111111111', title='Card',
            line='files:\n  - file: photos/x-00100.jpg\n    is_primary: true\n'))
        _write(self.root / 'sources' / 'photos' / 'broken_S-2222222222.md', _SOURCE.format(
            sid='S-2222222222', title='Broken', line='files: 1\n'))
        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNotNone(self._finding(result), '\n'.join(result.data['lines']))

    def test_a_back_filed_on_another_record_is_not_an_orphan(self) -> None:
        # A back already listed on ANY source has a home; only a file no
        # record names is orphaned.
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00100-back.jpg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'front_S-1111111111.md', _SOURCE.format(
            sid='S-1111111111', title='Front',
            line='files:\n  - file: photos/x-00100.jpg\n    is_primary: true\n'))
        _write(self.root / 'sources' / 'photos' / 'other_S-2222222222.md', _SOURCE.format(
            sid='S-2222222222', title='Other',
            line='files:\n  - file: photos/x-00100-back.jpg\n    role: back\n'))
        result = doctor.run_doctor(self.root, self._fha_config())
        self.assertIsNone(self._finding(result), '\n'.join(result.data['lines']))

    def test_a_crop_of_the_back_is_not_a_second_back(self) -> None:
        (self.root / 'photos' / 'x-00100.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00100-back.jpg').write_bytes(b'back')
        (self.root / 'photos' / 'x-00100-back-crop.jpg').write_bytes(b'detail')
        _write(self.root / 'sources' / 'photos' / 'card_S-1111111111.md', _SOURCE.format(
            sid='S-1111111111', title='Card',
            line='files:\n  - file: photos/x-00100.jpg\n    is_primary: true\n'))
        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])
        self.assertIn('photos/x-00100-back.jpg', report)
        self.assertNotIn('ambiguous', report.lower())
        self.assertNotIn('x-00100-back-crop.jpg', report)

    def test_same_basename_different_folders_checked_independently(self) -> None:
        # Codex review finding #7 (PR #145): two listed photos sharing a
        # basename from DIFFERENT folders must be keyed and checked
        # independently. Keying the candidate map by base_id alone silently
        # keeps only the FIRST folder's copy (dict.setdefault), so a real
        # back scan sitting beside the SECOND folder's copy is never even
        # looked for.
        (self.root / 'photos' / 'album-a').mkdir()
        (self.root / 'photos' / 'album-b').mkdir()
        (self.root / 'photos' / 'album-a' / 'scan001.jpg').write_bytes(b'a')
        (self.root / 'photos' / 'album-b' / 'scan001.jpg').write_bytes(b'b')
        (self.root / 'photos' / 'album-b' / 'scan001-back.jpg').write_bytes(b'b back')
        _write(self.root / 'sources' / 'photos' / 'twofolders_S-7777777777.md', _SOURCE.format(
            sid='S-7777777777', title='Two Folders',
            line=('files:\n'
                  '  - file: photos/album-a/scan001.jpg\n    is_primary: true\n'
                  '  - file: photos/album-b/scan001.jpg\n    is_primary: true\n')))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('orphaned back scan', report)
        self.assertIn('photos/album-b/scan001-back.jpg', report)

    def test_repair_command_names_real_primary_and_is_quoted(self) -> None:
        # Codex review finding #4 (PR #145): the suggested repair command
        # must name the source's REAL listed primary path - not the literal
        # placeholder text "<that source's primary file>", which cannot be
        # run as typed - and both file arguments must be quoted with
        # `_lib.shell_quote` so a path containing spaces still runs when
        # copied verbatim.
        (self.root / 'photos' / 'my album').mkdir()
        (self.root / 'photos' / 'my album' / 'scan 001.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'my album' / 'scan 001-back.jpg').write_bytes(b'back')
        _write(self.root / 'sources' / 'photos' / 'spaced_S-8888888888.md', _SOURCE.format(
            sid='S-8888888888', title='Spaced',
            line='files:\n  - file: photos/my album/scan 001.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertNotIn("<that source's primary file>", report)
        self.assertIn(doctor.shell_quote('photos/my album/scan 001.jpg'), report)
        self.assertIn(doctor.shell_quote('photos/my album/scan 001-back.jpg'), report)

    # ── Issue #169, finding 2 ──────────────────────────────────────────────

    def test_ambiguous_back_siblings_are_flagged_not_silently_clean(self) -> None:
        # Finding #2: when a listed primary has TWO DIFFERENT unlisted back
        # candidates on disk (e.g. differing in case or extension, as in the
        # issue's own examples), `_find_back_on_disk` used to collapse that
        # ambiguity into the same None as "no back scan at all" - so `fha
        # doctor` reported clean even though both files were orphaned. The
        # fix must name every candidate in its own finding instead.
        (self.root / 'photos' / 'x-00500.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00500-back.jpg').write_bytes(b'back candidate one')
        (self.root / 'photos' / 'x-00500_back.jpeg').write_bytes(b'back candidate two')
        _write(self.root / 'sources' / 'photos' / 'ambiguous_S-9999999999.md', _SOURCE.format(
            sid='S-9999999999', title='Ambiguous',
            line='files:\n  - file: photos/x-00500.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        # Not the old silent-pass outcome: this must warn, not read clean.
        self.assertIn('ambiguous back scan', report)
        self.assertIn('photos/x-00500-back.jpg', report)
        self.assertIn('photos/x-00500_back.jpeg', report)
        # Neither candidate is silently attached/recommended as THE back -
        # doctor must not guess which one is real.
        self.assertNotIn('orphaned back scan', report)
        # Issue #169 followup review, finding 5: a purely-ambiguous run
        # reports under its OWN 'ambiguous_back_photos' check, not folded
        # into 'orphaned_back_photos' (whose "attach each" next_step would
        # be wrong advice here).
        self.assertIsNone(self._finding(result, 'orphaned_back_photos'))
        check = self._finding(result, 'ambiguous_back_photos')
        self.assertIsNotNone(check, 'doctor must report an ambiguous_back_photos finding')
        self.assertEqual(check['status'], 'warn')
        self.assertEqual(check['detail'], '1 primary(ies) with 2+ unlisted back-shaped '
                         'candidates on disk')
        self.assertNotIn('attach each', check['next_step'])
        self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)

    def test_ambiguous_back_scan_finding_never_tells_owner_to_rename_a_photo(self) -> None:
        # Issue #169 followup review, finding 1 (P1): following the recovery
        # advice by renaming one of the ambiguous candidates on disk would
        # break the external photo catalog that the archive's no-rename rule
        # (AGENTS.md: "NEVER rename or move anything under the photos root")
        # protects. The finding must direct the owner to a non-renaming fix
        # (attach the correct candidate) instead.
        (self.root / 'photos' / 'x-00501.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00501-back.jpg').write_bytes(b'back candidate one')
        (self.root / 'photos' / 'x-00501_back.jpeg').write_bytes(b'back candidate two')
        _write(self.root / 'sources' / 'photos' / 'ambiguous2_S-9999999998.md', _SOURCE.format(
            sid='S-9999999998', title='Ambiguous 2',
            line='files:\n  - file: photos/x-00501.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('ambiguous back scan', report)
        self.assertNotIn('remove or rename', report)
        self.assertNotIn('rename the other', report)
        # The structured next_step must not INSTRUCT a rename either (it may
        # mention "never rename" as a safeguard - that is a prohibition, not
        # an instruction to do it).
        check = self._finding(result, 'ambiguous_back_photos')
        self.assertIsNotNone(check)
        self.assertNotIn('remove or rename', check['next_step'])
        self.assertNotIn('rename the other', check['next_step'])

    def test_missing_primary_with_ambiguous_backs_routes_to_reconcile(self) -> None:
        # Issue #169 followup review, finding 6: when the listed primary is
        # ITSELF missing from disk AND its directory holds 2+ unlisted
        # back-shaped candidates, the ambiguity branch used to run BEFORE
        # the missing-primary check, so it fired first and suggested `fha
        # process <missing primary> --more ...` - a command that fails
        # immediately because its positional FILE argument does not exist.
        # The missing-primary check must win regardless of candidate count,
        # matching the single-candidate case's own correct behavior.
        (self.root / 'photos' / 'x-00700-back.jpg').write_bytes(b'back candidate one')
        (self.root / 'photos' / 'x-00700_back.jpeg').write_bytes(b'back candidate two')
        # x-00700.jpg (the listed primary) is deliberately never created.
        _write(self.root / 'sources' / 'photos' / 'card7_S-1313131313.md', _SOURCE.format(
            sid='S-1313131313', title='Card 7',
            line='files:\n  - file: photos/x-00700.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        # Both candidates are still named, and the guidance is the
        # reconciliation/manual-repair path - never a dead `fha process`
        # command naming the nonexistent primary.
        self.assertIn('missing from disk', report)
        self.assertIn('reconcile', report)
        self.assertIn('photos/x-00700-back.jpg', report)
        self.assertIn('photos/x-00700_back.jpeg', report)
        self.assertNotIn(
            f'{doctor._LAUNCHER} process {doctor.shell_quote("photos/x-00700.jpg")}', report)
        # This is the missing-primary shape, not the "doctor cannot tell
        # which is real" ambiguity message - the two are different failures.
        self.assertNotIn('ambiguous back scan', report)
        self.assertIsNone(self._finding(result, 'ambiguous_back_photos'))
        check = self._finding(result, 'orphaned_back_photos')
        self.assertIsNotNone(check)
        self.assertEqual(check['status'], 'warn')

    def test_ambiguous_back_siblings_ignore_a_candidate_already_listed(self) -> None:
        # A candidate that is already listed in files: (just under some OTHER
        # role, e.g. attached as a plain 'attachment' rather than 'back') is
        # not itself orphaned - it must be dropped before judging ambiguity,
        # so a genuinely lone unlisted candidate still reports as a normal
        # single "orphaned back scan", not as "ambiguous".
        (self.root / 'photos' / 'x-00600.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00600-back.jpg').write_bytes(b'already listed elsewhere')
        (self.root / 'photos' / 'x-00600_back.jpeg').write_bytes(b'genuinely unlisted')
        _write(self.root / 'sources' / 'photos' / 'partial_S-1212121212.md', _SOURCE.format(
            sid='S-1212121212', title='Partial',
            line=('files:\n'
                  '  - file: photos/x-00600.jpg\n    is_primary: true\n'
                  '  - file: photos/x-00600-back.jpg\n    role: attachment\n')))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertNotIn('ambiguous back scan', report)
        self.assertIn('orphaned back scan', report)
        self.assertIn('photos/x-00600_back.jpeg', report)
        # Exactly one orphan reported - the already-listed candidate must
        # not also show up as a second, spurious finding.
        self.assertEqual(report.count('orphaned back scan'), 1)

    # ── Issue #169 followup review, finding 3 ─────────────────────────────

    def test_second_unlisted_back_still_flagged_after_first_is_attached(self) -> None:
        # The old `has_back` group-skip stopped checking a (folder, base_id)
        # group entirely the moment ANY back was listed for it - so once the
        # owner followed THIS very check's own advice and attached one of
        # two originally-unlisted back candidates, the second, still-unlisted
        # one became permanently invisible on every later run instead of
        # surfacing on its own as the ambiguous finding's message promises.
        # Start from the ambiguous shape (two unlisted back-shaped files),
        # then attach ONE of them under role: back, and confirm the OTHER is
        # now reported - not silently dropped.
        #
        # It must NOT read as a plain, ready-to-attach orphan though (issue
        # #169 followup review round 2): the group already lists a back, so
        # this leftover candidate may be exactly the wrong/duplicate file the
        # owner implicitly rejected when they attached the OTHER one - it
        # gets its own "needs investigation" finding instead.
        (self.root / 'photos' / 'x-00650.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00650-back.jpg').write_bytes(b'now attached')
        (self.root / 'photos' / 'x-00650_back.jpeg').write_bytes(b'still unlisted')
        _write(self.root / 'sources' / 'photos' / 'twoback_S-1414141414.md', _SOURCE.format(
            sid='S-1414141414', title='Two Back',
            line=('files:\n'
                  '  - file: photos/x-00650.jpg\n    is_primary: true\n'
                  '  - file: photos/x-00650-back.jpg\n    role: back\n')))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertNotIn('ambiguous back scan', report)
        self.assertNotIn('orphaned back scan', report)
        self.assertIn('unlisted back-shaped file', report)
        self.assertIn('photos/x-00650_back.jpeg', report)
        self.assertIn('needs investigation', report)
        # The already-listed back is named as context, not re-reported as its
        # own orphan.
        self.assertIn('photos/x-00650-back.jpg', report)
        self.assertNotIn('photos/x-00650-back.jpg sits on disk', report)
        self.assertIsNone(self._finding(result, 'orphaned_back_photos'))
        self.assertIsNone(self._finding(result, 'ambiguous_back_photos'))
        check = self._finding(result, 'duplicate_back_photos')
        self.assertIsNotNone(check, 'the leftover unlisted back must still be reported')
        self.assertEqual(check['status'], 'warn')
        self.assertNotIn('fha process', check['next_step'])

    # ── Issue #169 followup review, finding 4 ─────────────────────────────

    def test_ambiguous_back_scan_finding_has_no_unsubstituted_placeholder(self) -> None:
        # The ambiguous-back-scan finding used to splice the literal text
        # "<the file>" into the middle of an otherwise-real `fha process`
        # command - even though this report's own preamble promises "every
        # `next:` below is a command you can copy". Copying that command
        # verbatim hands a shell `<the` as input redirection, and `fha` never
        # even runs. Every candidate's real alias is already known, so the
        # fix names a complete, runnable command for each one instead of a
        # fill-in-the-blank placeholder.
        (self.root / 'photos' / 'x-00660.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00660-back.jpg').write_bytes(b'back candidate one')
        (self.root / 'photos' / 'x-00660_back.jpeg').write_bytes(b'back candidate two')
        _write(self.root / 'sources' / 'photos' / 'placeholder_S-1515151515.md', _SOURCE.format(
            sid='S-1515151515', title='Placeholder',
            line='files:\n  - file: photos/x-00660.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertIn('ambiguous back scan', report)
        self.assertNotIn('<the file>', report)
        # A real, fully-quoted, runnable command names EACH candidate - not
        # just the ambiguity itself.
        cmd_one = (f'{doctor._LAUNCHER} process {doctor.shell_quote("photos/x-00660.jpg")} '
                   f'--more {doctor.shell_quote("photos/x-00660-back.jpg")} back')
        cmd_two = (f'{doctor._LAUNCHER} process {doctor.shell_quote("photos/x-00660.jpg")} '
                   f'--more {doctor.shell_quote("photos/x-00660_back.jpeg")} back')
        self.assertIn(cmd_one, report)
        self.assertIn(cmd_two, report)

    # ── Issue #169 followup review round 2 (post-merge Codex pass, #175) ──

    def test_duplicate_back_candidate_needs_investigation_not_a_ready_attach(self) -> None:
        # Finding: once an owner resolves an ambiguous pair by attaching the
        # CORRECT candidate under role: back, the group's leftover unlisted
        # candidate must not be handed the same ready "next: attach it"
        # command a genuinely un-backed group's orphan gets - it may be
        # exactly the wrong/duplicate file the owner implicitly rejected.
        # It gets its own finding text and its own check id, and it names
        # the already-listed back scan so a human can compare the two.
        (self.root / 'photos' / 'x-00900.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00900-back.jpg').write_bytes(b'the real one, attached')
        (self.root / 'photos' / 'x-00900_back.jpeg').write_bytes(b'rejected duplicate')
        _write(self.root / 'sources' / 'photos' / 'dup_S-1717171717.md', _SOURCE.format(
            sid='S-1717171717', title='Duplicate',
            line=('files:\n'
                  '  - file: photos/x-00900.jpg\n    is_primary: true\n'
                  '  - file: photos/x-00900-back.jpg\n    role: back\n')))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        self.assertNotIn('orphaned back scan', report)
        self.assertNotIn('ambiguous back scan', report)
        self.assertIn('needs investigation', report)
        self.assertIn('photos/x-00900_back.jpeg', report)
        # The already-listed back is named as context for the comparison.
        self.assertIn('photos/x-00900-back.jpg', report)
        self.assertIsNone(self._finding(result, 'orphaned_back_photos'))
        self.assertIsNone(self._finding(result, 'ambiguous_back_photos'))
        check = self._finding(result, 'duplicate_back_photos')
        self.assertIsNotNone(check)
        self.assertEqual(check['status'], 'warn')
        self.assertEqual(
            check['detail'],
            '1 unlisted back-shaped file(s) where a back scan is already listed')
        # The structured next_step must not read as a ready-to-run attach -
        # it must not even open with "attach", the shape a headless consumer
        # would most likely mistake for the definitive fix.
        self.assertFalse(check['next_step'].lower().startswith('attach'))
        self.assertIn('investigate', check['next_step'].lower())

    def test_ambiguous_back_photos_next_step_names_the_launcher_and_root(self) -> None:
        # Finding: the structured `ambiguous_back_photos` check's own
        # `next_step` (read by headless/workbench consumers, distinct from
        # the human-readable detailed report which already gets this right)
        # must not hand back a bare `fha process ...` - `fha` is not on PATH
        # on macOS, on Linux, or in PowerShell, so a consumer that renders or
        # runs only this field could not copy it as promised.
        (self.root / 'photos' / 'x-00910.jpg').write_bytes(b'front')
        (self.root / 'photos' / 'x-00910-back.jpg').write_bytes(b'candidate one')
        (self.root / 'photos' / 'x-00910_back.jpeg').write_bytes(b'candidate two')
        _write(self.root / 'sources' / 'photos' / 'launcher_S-1818181818.md', _SOURCE.format(
            sid='S-1818181818', title='Launcher',
            line='files:\n  - file: photos/x-00910.jpg\n    is_primary: true\n'))

        result = doctor.run_doctor(self.root, self._fha_config())
        check = self._finding(result, 'ambiguous_back_photos')

        self.assertIsNotNone(check)
        self.assertIn(f'{doctor._LAUNCHER} process', check['next_step'])
        self.assertIn('--root', check['next_step'])
        self.assertNotIn(' fha process', check['next_step'])

    def test_primary_role_wins_disk_path_even_when_listed_after_back(self) -> None:
        # Finding: a valid files: list may order its role: back entry BEFORE
        # its role: primary entry. `sample_path` must still pick the entry
        # whose OWN role is primary for `disk_path` - not whichever entry
        # happened to be listed first - or the existence check and repair
        # commands below silently treat the back scan as the primary.
        #
        # Shape: the listed primary is MISSING from disk, the listed back is
        # PRESENT, and a genuinely unlisted back-shaped file also sits on
        # disk. Getting `disk_path` wrong here means doctor thinks the
        # (present) back is the primary and skips straight to a bogus
        # single-candidate finding that names the back as though it were the
        # primary - instead of the correct missing-primary/reconcile advice.
        (self.root / 'photos' / 'x-00920-back.jpg').write_bytes(b'back present')
        (self.root / 'photos' / 'x-00920_back.jpeg').write_bytes(b'unlisted candidate')
        # x-00920.jpg (the listed primary) is deliberately never created.
        _write(self.root / 'sources' / 'photos' / 'reordered_S-1919191919.md', _SOURCE.format(
            sid='S-1919191919', title='Reordered',
            line=('files:\n'
                  '  - file: photos/x-00920-back.jpg\n    role: back\n'
                  '  - file: photos/x-00920.jpg\n    is_primary: true\n')))

        result = doctor.run_doctor(self.root, self._fha_config())
        report = '\n'.join(result.data['lines'])

        # The real, missing primary is named and routed to reconcile advice.
        self.assertIn('photos/x-00920.jpg', report)
        self.assertIn('missing from disk', report)
        self.assertIn('reconcile', report)
        # The back scan must never be mistaken for the primary in the
        # generated command - `--more` naming the back as though it were
        # the primary file argument would be exactly backwards.
        self.assertNotIn(
            f'{doctor._LAUNCHER} process {doctor.shell_quote("photos/x-00920-back.jpg")} '
            '--more', report)
        check = self._finding(result, 'orphaned_back_photos')
        self.assertIsNotNone(check)
        self.assertEqual(check['status'], 'warn')


class UnresolvedCompanionOwnerTests(unittest.TestCase):
    """#193/#179 followup, round 4, finding 4: a mid-graduation research
    companion (named before its id was minted, no trailing `_P-…` in its
    filename) whose own frontmatter DOES carry a syntactically valid id,
    but that id names no profile anywhere in the archive.

    `fha site`'s Open Questions build already detects this exact state
    (site.py's `_origin_id_from_frontmatter_is_by_request`) and withholds
    the companion's questions with a "restore or create the profile"
    warning - but that only reaches someone who runs `fha site`. lint.py's
    own `is_companion` test requires `parse_filename` to succeed on the
    FILENAME first, so an id-less filename never reaches it - the file
    gets registered as the pid's PROFILE instead and lint reports E010
    "missing required field", a genuinely different, misleading problem.
    This is the standing doctor check that names the real one, for anyone
    who runs `fha doctor` first (or instead of `fha site`)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'fha.yaml', 'roots: {}\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _finding(self, result, check_id: str = 'unresolved_companion_owners'):
        return next(
            (c for c in result.data['checks'] if c['id'] == check_id),
            None,
        )

    def test_id_less_companion_with_no_matching_profile_is_flagged(self) -> None:
        _write(
            self.root / 'people' / 'ghost__missing_research.md',
            '---\nid: p-zzzzzzzzzz\ncreated: 2026-06-01\n---\n\n## Open Questions\n')

        result = doctor.run_doctor(self.root, {})
        report = '\n'.join(result.data['lines'])

        self.assertIn('unresolved companion owner', report)
        self.assertIn('ghost__missing_research.md', report)
        self.assertIn('p-zzzzzzzzzz', report)
        check = self._finding(result)
        self.assertIsNotNone(
            check, 'doctor must report an unresolved_companion_owners finding')
        self.assertEqual(check['status'], 'warn')
        self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)

    def test_id_less_companion_with_a_real_profile_is_clean(self) -> None:
        _write(self.root / 'people' / 'smith__alice_P-aaaaaaaaaa.md',
               _PERSON.format(pid='P-aaaaaaaaaa', name='Alice Smith', living='true'))
        _write(
            self.root / 'people' / 'smith__alice_research.md',
            '---\nid: p-aaaaaaaaaa\ncreated: 2026-06-01\n---\n\n## Open Questions\n')

        result = doctor.run_doctor(self.root, {})

        self.assertIsNone(
            self._finding(result),
            'a companion whose id resolves to a real profile must not be flagged')

    def test_malformed_id_is_not_this_check(self) -> None:
        # A malformed id: (fails is_valid_id) is a DIFFERENT, already-named
        # problem - fha lint's own E002 - never this check's job.
        _write(
            self.root / 'people' / 'stray__owner_research.md',
            '---\nid: P-abc\ncreated: 2026-06-01\n---\n\n## Open Questions\n')

        result = doctor.run_doctor(self.root, {})

        self.assertIsNone(self._finding(result))

    def test_no_id_at_all_is_not_this_check(self) -> None:
        # No id anywhere is the auto-mintable idless_records state (`fha
        # lint --fix-ids` once the owner supplies the real id) - a
        # different, already-served problem, not this check's job.
        _write(
            self.root / 'people' / 'ghost__unminted_research.md',
            '---\ncreated: 2026-06-01\n---\n\n## Open Questions\n')

        result = doctor.run_doctor(self.root, {})

        self.assertIsNone(self._finding(result))

    def test_hand_authored_idless_profile_is_not_this_check(self) -> None:
        # A real, hand-authored profile with no filename id yet (its own
        # frontmatter carries the SPEC §9 person-record fields) is a
        # different, already-mintable state - never misread as an
        # unresolved companion just because its stem ends in a companion-
        # kind word (Marie Timeline Hartley's own shape, carries_person_
        # record_fields's whole reason for existing).
        _write(
            self.root / 'people' / 'new__person_research.md',
            '---\nname: New Person\nliving: true\n---\n\n# New Person\n')

        result = doctor.run_doctor(self.root, {})

        self.assertIsNone(self._finding(result))


class WrongMainImageTests(unittest.TestCase):
    """#200: a source record written while the filename bug was live names a
    photo's back as its main image, with the front scan listed beside it.
    Doctor reports it (read-only) and names the `fha source set-primary`
    command that fixes it; running that command clears the finding. A record
    that is right - or whose main image is an even choice a human may have
    made by hand - stays silent."""

    SID = 'S-2b3c4d5e6f'

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / 'fha.yaml', 'roots:\n  photos: photos\n')
        (self.root / 'photos').mkdir()
        self.record = self.root / 'sources' / 'photos' / f'farm_{self.SID}.md'

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _record(self, files_block: str) -> None:
        _write(self.record, _SOURCE.format(sid=self.SID, title='Farm', line=files_block))

    def _doctor(self):
        result = doctor.run_doctor(self.root, {'roots': {'photos': 'photos'}})
        check = next((c for c in result.data['checks'] if c['id'] == 'wrong_main_image'), None)
        found = [ln for ln in result.data['lines'] if ln.startswith('main image:')]
        return result, check, found

    # The shape `fha process` wrote for a front/back pair while #200 was live.
    BUG_ERA = ('files:\n'
               '  - file: photos/1950/Smith-Farm-01400-back.tif\n'
               '    is_primary: true\n'
               '  - file: photos/1950/smith-farm-01400.tif\n'
               '    role: farm-01400\n')

    def test_a_front_with_a_trailing_letter_is_still_reported(self) -> None:
        # #210 audit: '1950s' reads its 's' as a copy letter, so the old rank
        # put front and back level and the bug-era record stayed silent.
        self._record('files:\n'
                     '  - file: photos/1950/Reunion-1950s-back.jpg\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/Reunion-1950s.jpg\n'
                     '    role: variant\n')
        _result, _check, found = self._doctor()
        self.assertEqual(len(found), 1)
        self.assertIn('--file Reunion-1950s.jpg', found[0])

    def test_a_print_b_pair_is_still_reported(self) -> None:
        self._record('files:\n'
                     '  - file: photos/1950/Smith-Farm-01400b-back.tif\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/Smith-Farm-01400b.tif\n'
                     '    role: variant\n')
        _result, _check, found = self._doctor()
        self.assertEqual(len(found), 1)
        self.assertIn('--file Smith-Farm-01400b.tif', found[0])

    def test_a_record_without_an_id_is_sent_to_lint_fix_ids(self) -> None:
        # #210 audit: plain `fha lint` only reports, so the advice looped.
        self.record = self.root / 'sources' / 'photos' / 'farm.md'
        _write(self.record, _SOURCE.format(sid=self.SID, title='Farm', line=self.BUG_ERA)
               .replace(f'id: {self.SID}\n', '').replace(f'aliases: [{self.SID}]\n', ''))
        result, check, found = self._doctor()
        self.assertEqual(len(found), 1, result.data['lines'])
        fix = f'{doctor._LAUNCHER} lint --fix-ids --root "{self.root}"'
        self.assertIn(fix, found[0])
        self.assertEqual(check['next_step'], fix)

    def test_a_metadata_companion_is_never_suggested_as_the_main_image(self) -> None:
        # #210 review: x-00100.xmp sorted ahead of the marked back scan.
        self._record('files:\n'
                     '  - file: photos/1950/x-00100-back.jpg\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/x-00100.xmp\n'
                     '    role: metadata\n')
        _result, _check, found = self._doctor()
        self.assertFalse(any('.xmp' in f for f in found), found)

    def test_a_name_powershell_would_break_is_quoted(self) -> None:
        # #210 audit: `.\fha` is pasted into PowerShell, where a bare
        # O'Brien opens an unclosed string and (1950) is a subexpression.
        self._record('files:\n'
                     "  - file: photos/1950/O'Brien-Farm_(1950)-back.tif\n"
                     '    is_primary: true\n'
                     "  - file: photos/1950/O'Brien-Farm_(1950).tif\n"
                     '    role: variant\n')
        _result, _check, found = self._doctor()
        self.assertEqual(len(found), 1)
        expected = ('"O\'Brien-Farm_(1950).tif"' if os.name == 'nt'
                    else doctor.shell_quote("O'Brien-Farm_(1950).tif"))
        self.assertIn(f'--file {expected} --root', found[0])

    def test_a_record_whose_file_name_lost_its_id_is_told_to_rename_it(self) -> None:
        # #210 audit: `--fix-ids` only mints missing IDs, so for a record
        # that has one in its frontmatter the advice looped forever.
        self.record = self.root / 'sources' / 'photos' / 'farm.md'
        self._record(self.BUG_ERA)
        result, check, found = self._doctor()
        self.assertEqual(len(found), 1, result.data['lines'])
        self.assertIn(f'ends in _{self.SID.lower()}.md', found[0])
        self.assertNotIn('--fix-ids', found[0])

    def test_a_front_named_like_a_document_gets_its_full_path(self) -> None:
        # #210 review: set-primary matches --file against EVERY entry, so a
        # documents-root file sharing the front's name made the bare name
        # ambiguous and the suggested command was refused.
        self._record(self.BUG_ERA
                     + '  - file: documents/photos/smith-farm-01400.tif\n'
                       '    role: transcript\n')
        _result, _check, found = self._doctor()
        self.assertEqual(len(found), 1)
        self.assertIn('--file photos/1950/smith-farm-01400.tif', found[0])

    def test_bug_era_record_is_reported_with_a_runnable_fix(self) -> None:
        # Capitals differ between the two names on purpose: a scanner does not
        # keep them consistent, and they are still one photo (#200).
        self._record(self.BUG_ERA)
        before = self.record.read_bytes()
        result, check, found = self._doctor()

        self.assertEqual(len(found), 1, result.data['lines'])
        self.assertIn('the back of the photo (Smith-Farm-01400-back.tif)', found[0])
        self.assertIn('the front scan smith-farm-01400.tif', found[0])
        command = (f'{doctor._LAUNCHER} source set-primary {self.SID.lower()} '
                   f'--file smith-farm-01400.tif --root "{self.root}"')
        self.assertIn(command, found[0])
        self.assertIsNotNone(check)
        self.assertEqual(check['status'], 'warn')
        self.assertEqual(check['next_step'], command)
        self.assertGreaterEqual(result.exit_code, EXIT_WARNINGS)
        self.assertEqual(self.record.read_bytes(), before, 'doctor must stay read-only')

    def test_running_the_next_command_clears_the_finding(self) -> None:
        import shlex
        import fha
        self._record(self.BUG_ERA)
        _, check, _ = self._doctor()
        command = check['next_step']
        self.assertTrue(command.startswith(doctor._LAUNCHER + ' '), command)
        # The launcher is stripped before splitting: POSIX shlex would read
        # the backslash in Windows' `.\fha` as an escape. A double-quoted
        # Windows path survives it (a backslash there only escapes $ ` " \).
        argv = shlex.split(command[len(doctor._LAUNCHER) + 1:])
        with redirect_stdout(io.StringIO()):
            rc = fha.main(argv)
        self.assertEqual(rc, 0)
        _, check, found = self._doctor()
        self.assertIsNone(check)
        self.assertEqual(found, [])

    def test_correct_record_is_silent(self) -> None:
        self._record('files:\n'
                     '  - file: photos/1950/smith-farm-01400.tif\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/smith-farm-01400-back.tif\n'
                     '    role: back\n')
        _, check, found = self._doctor()
        self.assertIsNone(check)
        self.assertEqual(found, [])

    def test_hand_chosen_plain_scan_is_silent(self) -> None:
        # Two plain scans of one photo (an original and a rescan in another
        # format). The filename rule would pick the alphabetically-first, but
        # the other is just as plain - a human's choice, not the bug.
        self._record('files:\n'
                     '  - file: photos/1950/smith-farm-01400.jpg\n'
                     '    role: variant\n'
                     '  - file: photos/1950/smith-farm-01400.tif\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/smith-farm-01400-back.tif\n'
                     '    role: back\n')
        _, check, found = self._doctor()
        self.assertIsNone(check)
        self.assertEqual(found, [])

    def test_main_image_in_a_different_group_is_silent(self) -> None:
        # Two different photos on one record: the main image is one of them,
        # and the other photo's own front/back pair has no main-image mark to
        # compare. Nothing to report.
        self._record('files:\n'
                     '  - file: photos/1950/smith-house.tif\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/smith-farm-01400-back.tif\n'
                     '    role: back\n'
                     '  - file: photos/1950/smith-farm-01400.tif\n'
                     '    role: variant\n')
        _, check, found = self._doctor()
        self.assertIsNone(check)
        self.assertEqual(found, [])

    def test_print_b_as_main_image_is_reported(self) -> None:
        self._record('files:\n'
                     '  - file: photos/x-00100b.jpg\n'
                     '    is_primary: true\n'
                     '  - file: photos/x-00100.jpg\n'
                     '    role: variant\n')
        _, check, found = self._doctor()
        self.assertIsNotNone(check)
        self.assertIn('print B (a second copy) (x-00100b.jpg)', found[0])
        self.assertIn('--file x-00100.jpg', check['next_step'])

    def test_shared_bare_name_gets_the_full_path(self) -> None:
        # Two listed files share the front's bare name in different folders,
        # so `--file <name>` would be refused as ambiguous; the command names
        # the full path instead.
        self._record('files:\n'
                     '  - file: photos/1950/x-00100-back.jpg\n'
                     '    is_primary: true\n'
                     '  - file: photos/1950/x-00100.jpg\n'
                     '    role: variant\n'
                     '  - file: photos/album2/x-00100.jpg\n'
                     '    role: variant\n')
        _, check, _ = self._doctor()
        self.assertIn('--file photos/1950/x-00100.jpg', check['next_step'])


class RenderTests(unittest.TestCase):
    """_cmd_doctor renders data['lines'] verbatim and returns the exit code."""

    def test_cmd_doctor_renders_lines_and_returns_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / 'fha.yaml', 'roots: {}\n')
            result = doctor.run_doctor(root, {})
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = doctor._cmd_doctor(result)
            self.assertEqual(rc, result.exit_code)
            self.assertIn('archive root:', buf.getvalue())


class CopyMeNextStepsNameTheLauncherTests(unittest.TestCase):
    """Doctor's `next:` commands must run when they are pasted back.

    `fha` is a launcher FILE at the archive root - tools/scaffold.py ships
    `fha` and `fha.cmd` and nothing else - so a bare `fha index --root "…"` is
    a command-not-found on macOS, on Linux, and in PowerShell. Doctor is the
    tool a human reaches for when something is already broken, which makes a
    dead-end next step there worse than anywhere else: he is told what is wrong
    and handed a fix his shell refuses.

    The convention this pins is the one commit 7c6ee13 settled for the browser
    companion's copy card and f1a246d reused for the recordings skill's attach
    line: a command printed to be copied carries the prefix its shell needs.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)
        # An unreachable mapped root is what makes doctor name ITSELF as the
        # next step; nothing else in a healthy report does.
        _write(self.root / 'fha.yaml',
               f'roots:\n  photos: {self.root / "no-such-folder"}\n')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _report(self) -> str:
        """The full report with every command-bearing check made to fire.

        No `.cache/` exists, so index and photoindex report "not yet built" and
        no backup stamp is recorded. The other two need help: lint is made to
        report errors (a clean lint says "no action needed" and names no
        command), and the staged-captures check only speaks when the browser
        companion's staging folder exists.

        Doctor gets the fixture's own fha.yaml, not `{}`: its unreachable
        `photos:` root is the one check that names `doctor` on every machine.
        Passed `{}`, only a missing exiftool or ffprobe named it, so the test
        failed wherever both are installed (#259). Loaded strictly, so a
        fixture that stops parsing fails here instead of becoming `{}` again.
        """
        staging = self.root / 'staged'
        staging.mkdir()
        fha_config = _lib.load_fha_yaml(self.root, strict=True)
        import lint as lint_mod
        orig_lint = lint_mod.run_lint_silent
        orig_bundles = capture.staged_bundles
        lint_mod.run_lint_silent = lambda root, cfg: (2, 1, [])
        capture.staged_bundles = lambda cfg, **_kwargs: (staging, [staging / 'bundle-1'])
        try:
            result = doctor.run_doctor(self.root, fha_config)
        finally:
            lint_mod.run_lint_silent = orig_lint
            capture.staged_bundles = orig_bundles
        return '\n'.join(result.data['lines'])

    def test_no_next_step_command_is_spelled_bare(self) -> None:
        import re
        report = self._report()
        for verb in ('index', 'photoindex', 'lint', 'doctor', 'backup',
                     'capture --ingest'):
            with self.subTest(verb=verb):
                # It is there at all (a check that never fired proves nothing).
                self.assertIn(f'{doctor._LAUNCHER} {verb} --root', report)
                # And every occurrence carries the launcher: a bare `fha <verb>`
                # is the bug, wherever in the report it sits.
                bare = re.findall(
                    r'(?<![./\\])\bfha ' + re.escape(verb) + r' --root', report)
                self.assertEqual(bare, [], f'bare `fha {verb}` in the report')

    def test_the_report_explains_the_prefix_once(self) -> None:
        # The reader is a non-technical genealogist: a command starting with
        # `./` is unexplained machinery unless the report says what it is, and
        # someone reading the report on a different shell needs to know what to
        # change. Once, at the top - not on every line.
        report = self._report()
        self.assertEqual(report.count('launcher file in the archive folder'), 1)
        self.assertIn('not a program on your PATH', report)
        self.assertIn('Windows Command Prompt', report)

    def test_the_machine_readable_next_step_matches_what_is_printed(self) -> None:
        # data['checks'] is the headless surface: a consumer that shows
        # `next_step` to a human must not show a command the printed report
        # already knows is unrunnable.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / 'fha.yaml', 'roots: {}\n')
            result = doctor.run_doctor(root, {})
        steps = [c['next_step'] for c in result.data['checks'] if c['next_step']]
        named = [s for s in steps if ' --root ' in s]
        self.assertTrue(named, steps)
        for step in named:
            self.assertTrue(step.startswith(doctor._LAUNCHER), step)


class UndecodableRecordCountsTests(unittest.TestCase):
    """`fha doctor` must survive a record whose bytes are not UTF-8 (#68).

    `_counts_from_scan` reads every source and profile record directly, and it
    runs whenever the index is not fresh - exactly the state a broken archive
    is in. An unguarded read crashed the whole report, and the crash message
    the suite prints on an unhandled error says "Run `fha doctor`": the
    recovery command told the human to run the recovery command.

    These are PRIVACY-bearing counts (restricted sources, living persons), so
    surviving is not enough - a low number a human reads as a total is worse
    than no number. The skipped files are counted and said out loud.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_archive(self.root)
        (self.root / 'people' / 'muller__anne_P-3333333333.md').write_bytes(
            ('---\nid: P-3333333333\nname: Anne Müller\nliving: true\n---\n\n'
             '## Biography\n\nBorn in Kraków.\n').encode('cp1252'))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_the_scan_does_not_crash(self) -> None:
        counts = doctor._counts_from_scan(self.root)
        self.assertEqual(counts['unread'], 1)

    def test_the_records_that_do_decode_are_still_counted(self) -> None:
        counts = doctor._counts_from_scan(self.root)
        self.assertEqual(counts['restricted'], 2)
        self.assertEqual(counts['living'], 1)

    def test_the_report_says_the_counts_are_low(self) -> None:
        result = doctor.run_doctor(self.root, {})
        text = '\n'.join(result.data['lines'])
        self.assertIn('counted low', text)
        self.assertIn('UTF-8', text)
        self.assertEqual(result.data['counts']['unread'], 1)


if __name__ == '__main__':
    unittest.main()
