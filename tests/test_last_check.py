"""
test_last_check.py - the report and doctor answer from the last whole check.

`fha lint` keeps what it found in `.cache/findings.sqlite`; `fha report` and
`fha doctor` show that with its age and leave out what it said about records
changed since (TOOLING §3, "The kept check"). The cost is counted in files
opened, never timed, on an archive and on one several times as large. A check
is made to look slow by writing its length into the kept file: a quick one is
run again, so small archives never see a kept one.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import backup  # noqa: E402
import doctor  # noqa: E402
import index  # noqa: E402
import last_check  # noqa: E402
import lint  # noqa: E402
import packet  # noqa: E402
import report  # noqa: E402
import set_aside  # noqa: E402
import test_index_update_cost as made_up  # noqa: E402
from index_equivalence import assert_matches_full_rebuild  # noqa: E402

THOMAS = 'p-de957bcda1'
THOMAS_GAP = f'Curated person {THOMAS} missing vital(s): death'
LODGE = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'
NOTES = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'

_opened: list[Path] = []
_watching = False


def _note_open(event: str, args: tuple) -> None:
    if _watching and event == 'open' and isinstance(args[0], (str, os.PathLike)):
        _opened.append(Path(args[0]))


sys.addaudithook(_note_open)


def files_opened(root: Path, top: str, run) -> int:
    """How many times `run` opens an .md file under `root/top`."""
    global _watching
    _opened.clear()
    _watching = True
    try:
        run()
    finally:
        _watching = False
    return sum(1 for p in _opened if p.suffix == '.md' and p.is_relative_to(root / top))


def quietly(run, *args, **kwargs):
    with contextlib.redirect_stderr(io.StringIO()):
        return run(*args, **kwargs)


def alter(root: Path, sql: str, *values) -> None:
    conn = sqlite3.connect(root / last_check.CHECK_FILE)
    with conn:
        conn.execute(sql, values)
    conn.close()


class CostTests(unittest.TestCase):
    """With a kept check the check itself opens no record, however many."""

    def counts(self, sources: int) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            made_up.make_archive(root, sources)
            config = {'name': 'Cost test'}
            quietly(report.run_report, root, config)
            quietly(lint.run_lint, root, config)
            path = root / last_check.CHECK_FILE
            if path.exists():      # the tools before this kept none
                alter(root, 'UPDATE run SET seconds = 600')
            # The report reads each person for a waiting draft, and doctor each
            # source for its photos: neither is the check, so each is counted
            # in the folder that only the check would read.
            out = {'report': files_opened(
                       root, 'sources', lambda: quietly(report.run_report, root, config)),
                   'doctor': files_opened(
                       root, 'people', lambda: quietly(doctor.run_doctor, root, config))}
            out['nothing changed'] = files_opened(root, '.', lambda: last_check.load(root))
            made_up._write(root, made_up._person_rel(3), '---\nid: x\n---\n')
            os.utime(root / made_up._person_rel(3))
            out['one changed'] = files_opened(root, '.', lambda: last_check.load(root))
            return out

    def test_no_record_is_opened_for_the_check(self) -> None:
        want = {'report': 0, 'doctor': 0, 'nothing changed': 0, 'one changed': 1}
        self.assertEqual(self.counts(8), want)
        self.assertEqual(self.counts(40), want)


class ExampleCase(unittest.TestCase):
    """A copy of example-archive with a whole check kept that "took" long."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(REPO / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        for path in self.root.rglob('*'):
            if path.is_file():
                os.utime(path, (1_700_000_000, 1_700_000_000))
        self.config = _lib.load_fha_yaml(self.root)
        quietly(index.build_index, self.root, self.config)

    def keep(self) -> None:
        """A whole `fha lint`, made to look slow."""
        quietly(lint.run_lint, self.root, self.config)
        alter(self.root, 'UPDATE run SET seconds = 600')

    def report(self, **kwargs):
        return quietly(report.run_report, self.root, self.config, **kwargs)

    def edit(self, rel: str, old: str, new: str) -> None:
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')

    def rel(self, record_id: str) -> str:
        found, = [p for p in (self.root / 'people').rglob(f'*_{record_id}.md')
                  if _lib.parse_filename(p)['kind'] == 'profile']
        return found.relative_to(self.root).as_posix()

    def add_death_of_thomas(self, person: str = f'"[[{THOMAS}]]"') -> None:
        self.edit(LODGE, '```yaml\n', f'''```yaml
- value: Thomas Edward Hartley died in 1915
  id: c-9zzzzzzzz1
  type: death
  persons: [{person}]
  date: 1915
  status: accepted
  reviewed: 2026-07-01
  confidence: medium
''')


class SameAnswerTests(ExampleCase):
    def test_a_kept_check_reads_as_a_live_one_does_after_its_first_line(self) -> None:
        self.keep()
        self.report()
        kept = self.report()['markdown']
        live = self.report(live=True)['markdown']
        head, note, rest = kept.split('\n\n', 2)
        self.assertTrue(note.startswith('Last whole check: '), note)
        self.assertEqual(f'{head}\n\n{rest}', live)
        self.assertNotIn('whole check', live)

    def test_a_quick_check_is_run_again_and_says_nothing(self) -> None:
        quietly(lint.run_lint, self.root, self.config)
        with mock.patch.object(lint, '_run_lint_core', wraps=lint._run_lint_core) as core:
            result = self.report()
            lines = '\n'.join(quietly(doctor.run_doctor, self.root, self.config).data['lines'])
        self.assertEqual(core.call_count, 2)
        self.assertNotIn('whole check', result['markdown'] + lines)
        self.assertTrue(result['last_check']['live'])

    def test_doctor_shows_the_kept_counts_and_live_checks_again(self) -> None:
        live = quietly(doctor.run_doctor, self.root, self.config)
        self.keep()
        with mock.patch.object(lint, '_run_lint_core', wraps=lint._run_lint_core) as core:
            kept = quietly(doctor.run_doctor, self.root, self.config)
            self.assertEqual(core.call_count, 0)
            again = quietly(doctor.run_doctor, self.root, self.config, live=True)
            self.assertEqual(core.call_count, 1)
        note, = [line for line in kept.data['lines'] if 'whole check' in line]
        self.assertEqual([x for x in kept.data['lines'] if x != note], live.data['lines'])
        self.assertEqual(live.data['lines'], again.data['lines'])
        self.assertEqual(kept.data['checks'], live.data['checks'])
        self.assertEqual(kept.exit_code, live.exit_code)
        self.assertFalse(kept.data['last_check']['live'])
        datetime.datetime.fromisoformat(kept.data['last_check']['date'])

    def test_the_command_line_takes_live(self) -> None:
        self.keep()
        for tool in (report, doctor):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                quietly(tool._standalone_main, ['--root', str(self.root)])
            self.assertIn('Last whole check: ', out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                quietly(tool._standalone_main, ['--root', str(self.root), '--live'])
            self.assertNotIn('whole check', out.getvalue())
            alter(self.root, 'UPDATE run SET seconds = 600')


class ChangedSinceTests(ExampleCase):
    """What the check said of a record changed since is never shown as true."""

    def gaps(self, result) -> str:
        return '\n'.join(result['sections']['vitals-gaps'])

    def test_a_gap_closed_in_a_source_is_not_shown_for_the_person(self) -> None:
        for person in (f'"[[{THOMAS}]]"', '"[[Thomas Edward Hartley]]"', 'T. E. Hartley'):
            with self.subTest(person=person):
                before = (self.root / LODGE).read_text(encoding='utf-8')
                self.keep()
                self.assertIn(THOMAS_GAP, self.gaps(self.report()))
                self.add_death_of_thomas(person)
                result = self.report()
                self.assertNotIn(THOMAS_GAP, result['full_markdown'])
                self.assertIn('left out', self.gaps(result))
                self.assertIn('1 record has changed since', result['markdown'])
                (self.root / LODGE).write_text(before, encoding='utf-8', newline='\n')

    def test_closing_a_gap_is_news_once_the_next_whole_check_agrees(self) -> None:
        self.keep()
        self.report()
        self.add_death_of_thomas()
        for _ in range(2):      # not known yet, so neither new nor gone
            self.assertNotIn('vital-complete', self.report()['markdown'])
        self.keep()
        self.assertIn('newly vital-complete', self.report()['markdown'])
        self.assertNotIn('newly vital-complete', self.report()['markdown'])

    def test_kept_then_live_reports_nothing_as_gone(self) -> None:
        self.keep()
        self.report()
        self.edit(self.rel(THOMAS), '# Thomas Edward Hartley', '# Thomas Edward  Hartley')
        self.report()
        live = self.report(live=True)
        self.assertIn(THOMAS_GAP, self.gaps(live))
        self.assertNotIn('vital-complete', live['markdown'])

    def test_a_contradiction_is_left_out_once_a_question_names_it(self) -> None:
        self.edit(NOTES, '  id: c-fc0000001a\n',
                  '  id: c-fc0000001a\n  contradicts: [c-2e6b1f9c45]\n')
        self.keep()
        shown = self.report()['sections']['contradictions']
        self.assertIn('c-fc0000001a contradicts c-2e6b1f9c45', shown[0])
        path = self.root / 'notes' / 'questions.md'
        with open(path, 'a', encoding='utf-8', newline='\n') as f:
            f.write(f'\n## Q: Which is right about {THOMAS}?\n- status: open\n'
                    '- refs: [c-fc0000001a, c-2e6b1f9c45]\n')
        result = self.report()
        self.assertNotIn('contradicts', '\n'.join(result['sections']['contradictions']))
        self.assertIn('1 left out', result['sections']['contradictions'][0])
        # The question names Thomas too, and says nothing of his missing death.
        self.assertIn(THOMAS_GAP, self.gaps(result))

    def test_a_person_set_aside_or_merged_is_not_shown(self) -> None:
        gap = 'Curated person p-ajnng40q36 missing'
        self.keep()
        self.assertIn(gap, self.gaps(self.report()))
        self.edit(self.rel('p-ajnng40q36'), 'tier: curated\n',
                  f'tier: curated\nstatus: merged\nmerged_into: {THOMAS}\n')
        self.assertNotIn(gap, self.report()['full_markdown'])

        self.keep()
        gap = 'Curated person p-s5a8g87at3 missing'
        self.assertIn(gap, self.gaps(self.report()))
        done = quietly(set_aside.run_set_aside, self.root, self.config, ['p-s5a8g87at3'],
                       despite_tie=True, apply=True, reason='another family')
        self.assertEqual(done.data['status'], 'applied', done.messages)
        self.assertNotIn(gap, self.report()['full_markdown'])

    def test_a_copy_put_back_with_an_older_time_counts_as_changed(self) -> None:
        self.keep()
        path = self.root / self.rel(THOMAS)
        path.write_text(path.read_text(encoding='utf-8') + '\n', encoding='utf-8', newline='\n')
        os.utime(path, (1_600_000_000, 1_600_000_000))
        self.assertEqual(last_check.load(self.root).changed, 1)

    def test_instructions_repaired_since_leave_doctor(self) -> None:
        agents = self.root / 'AGENTS.md'
        agents.write_text('Then run fha promote.\n', encoding='utf-8')
        self.keep()
        said = lambda: '\n'.join(quietly(  # noqa: E731
            doctor.run_doctor, self.root, self.config).data['lines'])
        self.assertIn('E018 agent-instruction drift', said())
        agents.write_text('Then run fha person promote-this.\n', encoding='utf-8')
        os.utime(agents, (1_800_000_000, 1_800_000_000))
        self.assertIn('E018 findings: none', said())


class FreshListTests(ExampleCase):
    """Two lists come from the index, so a kept check never dates them."""

    def test_both_lists_know_what_was_saved_a_minute_ago(self) -> None:
        self.keep()
        self.report()
        self.edit(LODGE, '\nsource_type:', '\noriginal:\n  repository: Breton County clerk\n'
                                           '  locator: book 4\nsource_type:')
        self.edit(NOTES, '\nsource_type:', '\nneeds_info: true\nneeds_info_reason: no title yet'
                                           '\noriginal: Easton library\nsource_type:')
        self.edit(NOTES, 'title: Bradford family genealogy notes - handwritten, undated',
                  'title: bradford-family-genealogy-notes')
        result = self.report()
        to_get = '\n'.join(result['sections']['records-to-get'])
        self.assertIn('**Breton County clerk**: 1', to_get)
        self.assertIn('[s-3m7k9n2p4q]: book 4', to_get)
        self.assertIn('**Easton library**: 1', to_get)
        _findings, registry = lint._run_lint_core(self.root, self.config)
        wanted = lint.sources_needing_details(registry)
        self.assertEqual(len(wanted), 1)
        self.assertEqual(result['sections']['needs-details'][0], f'- {wanted[0]}')
        assert_matches_full_rebuild(self, self.root, self.config)

        self.edit(LODGE, '  locator: book 4\n', '  locator: book 4\n  obtained: yes, in May\n')
        self.edit(NOTES, 'needs_info: true\n', '')
        result = self.report()
        self.assertNotIn('Breton County clerk', '\n'.join(result['sections']['records-to-get']))
        self.assertEqual(result['sections']['needs-details'], [])
        assert_matches_full_rebuild(self, self.root, self.config)

    def test_an_empty_title_reads_as_none(self) -> None:
        path = self.root / 'sources/other/empty_s-0000000001.md'
        path.write_text('---\nid: s-0000000001\ntitle:\nsource_type: other\nneeds_info: true\n'
                        'original: Easton library\nfiles:\n  - file:\n  - role: back\n---\n',
                        encoding='utf-8')
        result = self.report()
        _findings, registry = lint._run_lint_core(self.root, self.config)
        self.assertEqual(result['sections']['needs-details'][0],
                         f'- {lint.sources_needing_details(registry)[0]}')
        self.assertIn('  - s-0000000001 [s-0000000001]', result['sections']['records-to-get'])


class KeptFileTests(ExampleCase):
    def test_a_check_cut_short_leaves_the_last_whole_one(self) -> None:
        self.keep()
        before = last_check.load(self.root)
        with mock.patch.object(lint, '_cross_file_checks', side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, lint.run_lint, self.root, self.config)
        self.assertEqual(last_check.load(self.root), before)

        def stops():
            yield from [('x', 1.0), ('y', 2.0)]
            raise KeyboardInterrupt
        files = mock.MagicMock()
        files.__ror__ = lambda _self, _other: mock.Mock(items=stops)
        self.assertRaises(KeyboardInterrupt, last_check.save, self.root, before, files)
        self.assertEqual(last_check.load(self.root), before)

    def test_only_a_whole_check_that_may_write_is_kept(self) -> None:
        kept = self.root / last_check.CHECK_FILE
        quietly(lint.run_lint, self.root, self.config, mint_stubs=True, dry_run=True)
        self.assertFalse(kept.exists())
        git = ['git', '-C', str(self.root), '-c', 'user.name=x', '-c', 'user.email=x@example.org']
        for args in (['init', '-q'], ['add', '.'], ['commit', '-qm', 'x']):
            subprocess.run([*git, *args], check=True)
        quietly(lint.run_lint, self.root, self.config, changed_ref='HEAD')
        self.assertFalse(kept.exists())
        quietly(lint.run_lint, self.root, self.config)
        self.assertTrue(kept.exists())

    def test_a_damaged_file_is_made_again(self) -> None:
        self.keep()
        path = self.root / last_check.CHECK_FILE
        whole = path.read_bytes()
        for damage in (b'', b'not a database at all' * 99, whole[:len(whole) // 2],
                       whole[:3000] + b'\xff' * 6000 + whole[9000:]):
            with self.subTest(size=len(damage)):
                path.write_bytes(damage)
                result = self.report()
                self.assertIn(THOMAS_GAP, result['markdown'])
                self.assertTrue(result['last_check']['live'])
                self.assertIsNotNone(last_check.load(self.root))
                self.assertEqual(quietly(doctor.run_doctor, self.root, self.config)
                                 .data['checks'][-1]['id'], 'backup')

    def test_two_at_once_leave_one_whole_check(self) -> None:
        _f, _r, check = lint.whole_check(self.root, self.config)
        one = check.findings[0]
        problems: list = []

        def write(size: int) -> None:
            mine = check._replace(seconds=float(size), findings=[one] * size)
            for _ in range(5):
                problems.append(last_check.save(self.root, mine, {}))
                read = last_check.load(self.root)
                problems.append('' if read and len(read.findings) + len(read.left_out)
                                == read.seconds else f'mixed: {read}')
        threads = [threading.Thread(target=write, args=(n,)) for n in (30, 60, 90, 120)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(set(problems), {''})

    def test_a_file_that_cannot_be_written_stops_nothing(self) -> None:
        self.keep()
        err = io.StringIO()
        locked = mock.Mock(wraps=sqlite3, OperationalError=sqlite3.OperationalError,
                           DatabaseError=sqlite3.DatabaseError)
        locked.connect.side_effect = sqlite3.OperationalError('database is locked')
        with mock.patch.object(last_check, 'sqlite3', locked), contextlib.redirect_stderr(err):
            findings, _registry, _check = lint.whole_check(self.root, self.config)
        self.assertTrue(findings)
        self.assertIn('could not be kept (database is locked)', err.getvalue())


class WordsTests(unittest.TestCase):
    def test_when(self) -> None:
        now = datetime.datetime(2026, 12, 24, 9, 0)
        for then, words in (
                ((2026, 12, 24, 2, 14), 'last night at 02:14'),
                ((2026, 12, 23, 22, 5), 'last night at 22:05'),
                ((2026, 12, 24, 8, 30), 'today at 08:30'),
                ((2026, 12, 23, 14, 0), 'yesterday at 14:00'),
                ((2026, 12, 14, 2, 14), '10 days ago, on 14 December 2026 at 02:14')):
            self.assertEqual(
                last_check.when_text(datetime.datetime(*then).timestamp(), now), words)

    def test_when_a_new_check_is_due(self) -> None:
        check = last_check.LastCheck(time.time() - 3600, 600.0, last_check._tools(), [])
        self.assertNotIn('fha lint', last_check.describe(check))
        for change, words in (
                ({'ended': time.time() - 8 * 86400}, 'The check is more than seven days old'),
                ({'tools': 'older'}, 'It was made by another version of the tools'),
                ({'settings_changed': True}, 'The settings in fha.yaml have changed since')):
            self.assertIn(f'{words}: run `fha lint` for a new one.',
                          last_check.describe(check._replace(**change)))


class StaysOnThisComputerTests(ExampleCase):
    """The kept check names living people, so it leaves with nothing."""

    SECRET = 'Quillon Zebedee Marchbanks was born in 1999'

    def setUp(self) -> None:
        super().setUp()
        self.keep()
        alter(self.root, 'UPDATE findings SET message = ?', self.SECRET)
        self.out = self.root.parent / 'out'

    def assert_not_in(self, folder: Path) -> None:
        seen = 0
        for path in folder.rglob('*'):
            if not path.is_file():
                continue
            seen += 1
            self.assertNotEqual(path.name, 'findings.sqlite')
            self.assertNotIn(b'Quillon', path.read_bytes(), path)
            if path.suffix == '.zip':
                with zipfile.ZipFile(path) as z:
                    for name in z.namelist():
                        self.assertNotIn('findings.sqlite', name)
                        self.assertNotIn(b'Quillon', z.read(name), name)
        self.assertGreater(seen, 0)

    def test_git_backup_and_packet(self) -> None:
        shutil.copy(REPO / 'archive-template' / '.gitignore', self.root / '.gitignore')
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        subprocess.run(['git', '-C', str(self.root), 'add', '.'], check=True)
        tracked = subprocess.run(['git', '-C', str(self.root), 'ls-files'], check=True,
                                 capture_output=True, text=True).stdout
        self.assertIn('fha.yaml', tracked)
        self.assertNotIn('.cache', tracked)

        (self.out / 'backup').mkdir(parents=True)
        done = quietly(backup.run_backup, self.root, self.config, to=str(self.out / 'backup'),
                       allow_incomplete=True)
        self.assertEqual(done.data['status'], 'ok', done.messages)
        self.assert_not_in(self.out / 'backup')
        done = quietly(packet.run_packet, self.root, THOMAS, self.out / 'packet',
                       no_photos=True)
        self.assertTrue(done.ok, done.data)
        self.assert_not_in(self.out / 'packet')

    def test_the_shared_site(self) -> None:
        # In a process of its own: Python has a module called site too.
        done = subprocess.run(
            [sys.executable, str(REPO / 'tools' / 'fha.py'), 'site', '--full',
             '--root', str(self.root), '--out', str(self.out / 'site')],
            capture_output=True, text=True, encoding='utf-8', errors='replace')
        self.assertTrue((self.out / 'site' / 'index.html').is_file(), done.stderr)
        self.assert_not_in(self.out / 'site')


if __name__ == '__main__':
    unittest.main()
