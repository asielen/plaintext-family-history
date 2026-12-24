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
import confirm  # noqa: E402
import doctor  # noqa: E402
import index  # noqa: E402
import last_check  # noqa: E402
import lint  # noqa: E402
import packet  # noqa: E402
import person  # noqa: E402
import report  # noqa: E402
import set_aside  # noqa: E402
import test_index_update_cost as made_up  # noqa: E402
from index_equivalence import assert_matches_full_rebuild, index_table_rows  # noqa: E402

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
    """How many times `run` opens an .md file under `root/top`, `.cache` left out."""
    global _watching
    _opened.clear()
    _watching = True
    try:
        run()
    finally:
        _watching = False
    return sum(1 for p in _opened if p.suffix == '.md' and p.is_relative_to(root / top)
               and not p.is_relative_to(root / '.cache'))


def quietly(run, *args, **kwargs):
    with contextlib.redirect_stderr(io.StringIO()):
        return run(*args, **kwargs)


def alter(root: Path, sql: str, *values) -> None:
    conn = sqlite3.connect(root / last_check.CHECK_FILE)
    with conn:
        conn.execute(sql, values)
    conn.close()


class CostTests(unittest.TestCase):
    """With a kept check, neither command opens more records because the
    archive holds more."""

    CONFIG = {'name': 'Cost test'}

    def archive(self, sources: int) -> Path:
        """Made-up records, one person in four curated, each of those with a
        research file and a tool-made timeline, and a check that "took" long."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        made_up.make_archive(root, sources)
        for n in range(0, sources * 4, 4):
            rel, rid = made_up._person_rel(n), made_up._rid('p', n)
            text = (root / rel).read_text(encoding='utf-8')
            made_up._write(root, rel, text.replace('tier: stub', 'tier: curated'))
            made_up._write(root, rel.replace(f'_{rid}', f'_research_{rid}'),
                           f'# Notes\n\n## Q: Where was Test{n} born?\n- status: open\n'
                           f'- ask: Aunt Rose\n- refs: {rid}\n')
            made_up._write(root, rel.replace(f'_{rid}', f'_view_timeline_{rid}'),
                           f'{_lib.GENERATED_PREFIX} by fha views -->\n')
        quietly(report.run_report, root, self.CONFIG)
        quietly(doctor.run_doctor, root, self.CONFIG)
        # The first quick update of an index notes the id lines of every file
        # (`index._IdLineCache`), once.
        self.edit(root, 1_700_000_050)
        quietly(report.run_report, root, self.CONFIG)
        path = root / '.cache' / 'findings.sqlite'
        if path.exists():      # the tools before this kept none
            quietly(lint.run_lint, root, self.CONFIG)
            alter(root, 'UPDATE run SET seconds = 600')
        return root

    def edit(self, root: Path, when: int) -> None:
        """A line added by hand to three people and two sources."""
        for n in range(5):
            path = root / (made_up._person_rel(n) if n < 3 else made_up._source_rel(n))
            path.write_text(path.read_text(encoding='utf-8') + '\nOne more line.\n',
                            encoding='utf-8', newline='\n')
            os.utime(path, (when, when))

    def opened_by(self, root: Path) -> tuple[int, int]:
        """Files opened by doctor, then by the report."""
        return tuple(files_opened(root, '.', lambda: quietly(run, root, self.CONFIG))
                     for run in (doctor.run_doctor, report.run_report))

    def test_the_count_does_not_grow_with_the_archive(self) -> None:
        small, large = self.archive(8), self.archive(40)
        self.assertEqual(self.opened_by(small), (0, 0))
        self.assertEqual(self.opened_by(large), (0, 0))
        self.edit(small, 1_700_000_100)
        self.edit(large, 1_700_000_100)
        counts = self.opened_by(small)
        self.assertEqual(counts, self.opened_by(large))
        self.assertLess(max(counts), 40)


class FileFactsTests(unittest.TestCase):
    """What the index says of a page's words is what the file says."""

    PERSON = 'people/stubs/hartley__ada_p-0000000001.md'
    SOURCE = 'sources/photos/farm_s-0000000001.md'

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        made_up._write(self.root, 'fha.yaml', 'name: Facts\n')
        self.person('A plain life.')
        self.source('front')
        quietly(index.build_index, self.root, {})

    def person(self, words: str, tier: str = 'curated') -> None:
        (self.root / self.PERSON).parent.mkdir(parents=True, exist_ok=True)
        (self.root / self.PERSON).write_text(
            f'---\nid: p-0000000001\nname: Ada Hartley\nliving: false\ntier: {tier}\n---\n\n'
            f'# Ada Hartley\n\n## Biography\n\n{words}\n', encoding='utf-8', newline='\n')

    def source(self, main: str) -> None:
        files = ''.join(f'  - file: photos/farm{end}.jpg\n    is_primary: {str(name == main).lower()}\n'
                        for name, end in (('front', ''), ('back', '-back')))
        (self.root / self.SOURCE).parent.mkdir(parents=True, exist_ok=True)
        (self.root / self.SOURCE).write_text(
            '---\nid: s-0000000001\ntitle: The farm\nsource_type: photo\nfiles:\n' + files
            + '---\n\n## Claims\n```yaml\n- value: Ada lived in Fairview\n  id: c-0000000001\n'
            '  type: residence\n  persons: [p-0000000001]\n  status: accepted\n```\n',
            encoding='utf-8', newline='\n')

    def hypotheses(self) -> str:
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        conn.row_factory = sqlite3.Row
        try:
            return '\n'.join(report._section_hypotheses(conn, self.root))
        finally:
            conn.close()

    def test_a_draft_and_a_citation_count_before_and_after_the_index_reads_them(self) -> None:
        draft = 'She kept bees.\n<!-- AI-DRAFT 2026-07-01 -->'
        self.assertNotIn('waiting for review', self.hypotheses())
        self.assertIn('uncited accepted claims', self.hypotheses())
        for reads in (lambda: None, lambda: index.update_index(self.root, {}, changed=True)):
            self.person(f'{draft}\n\nShe lived in Fairview [[c-0000000001]].')
            quietly(reads)
            self.assertIn('waiting for review (1)', self.hypotheses())
            self.assertNotIn('uncited accepted claims', self.hypotheses())
            self.person('A plain life.')
            quietly(reads)
            self.assertNotIn('waiting for review', self.hypotheses())
            self.assertIn('uncited accepted claims', self.hypotheses())
            quietly(index.build_index, self.root, {})
        self.person(draft)
        quietly(index.update_index, self.root, {}, changed=True)
        assert_matches_full_rebuild(self, self.root, {})

    def test_a_page_the_tools_refreshed_keeps_its_facts_right(self) -> None:
        self.person('She lived in Fairview [[c-0000000001]].')
        _lib.resync_person_profile_rows(self.root, [self.root / self.PERSON])
        self.assertNotIn('uncited accepted claims', self.hypotheses())
        rows = index_table_rows(self.root / '.cache' / 'index.sqlite')['persons']
        quietly(index.build_index, self.root, {})
        self.assertEqual(rows, index_table_rows(self.root / '.cache' / 'index.sqlite')['persons'])

    def test_doctor_sees_the_main_image_as_the_file_has_it(self) -> None:
        def said() -> bool:
            return any(c['id'] == 'wrong_main_image'
                       for c in quietly(doctor.run_doctor, self.root, {}).data['checks'])
        self.assertFalse(said())
        self.source('back')
        self.assertTrue(said())                                  # the index has not read it
        index.update_index(self.root, {}, changed=True)
        self.assertTrue(said())                                  # and now it has
        assert_matches_full_rebuild(self, self.root, {})
        self.source('front')
        self.assertFalse(said())

    def test_a_files_line_with_an_odd_word_before_the_colon_stops_nothing(self) -> None:
        path = self.root / self.SOURCE
        good = path.read_text(encoding='utf-8')
        path.write_text(good.replace('files:\n', """files:
  - 1920-05-01: front.jpg
  - 1920: front.jpg
  - 2.5: front.jpg
  - true: front.jpg
  - null: front.jpg
  - file: photos/farm-old.jpg
    more: {1920-05-01: {7: [{null: x}]}}
"""), encoding='utf-8', newline='\n')
        quietly(index.build_index, self.root, {})
        quietly(report.run_report, self.root, {})
        records = dict(doctor._source_records(
            self.root, _lib.record_path_manifest(self.root)))
        listed = [f.get('file') for f in records[path]['meta']['files']]
        self.assertEqual(listed, [None] * 5 + ['photos/farm-old.jpg', 'photos/farm.jpg',
                                               'photos/farm-back.jpg'])
        quietly(doctor.run_doctor, self.root, {})

    def test_updating_one_source_in_an_older_index_says_what_to_run(self) -> None:
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        with conn:
            conn.execute('ALTER TABLE sources RENAME COLUMN files TO not_there_yet')
        conn.close()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = index._standalone_main(['--source', 's-0000000001', '--root', str(self.root)])
        self.assertEqual(code, _lib.EXIT_FAILURE)
        self.assertIn('Run `fha index` first', err.getvalue())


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

    def test_a_search_logged_since_shows_for_somebody_whose_record_changed(self) -> None:
        self.keep()
        charley = 'p-ajnng40q36'
        quietly(confirm.run_confirm_search, self.root, charley, repository='FamilySearch',
                result='nil')
        note = quietly(person.run_note, self.root, charley, 'research', 'Ask Aunt Rose.')
        self.assertTrue(note.ok)
        result = self.report()
        self.assertNotIn(charley, self.gaps(result))   # left out until the next check
        self.assertIn('- Charley Layng [p-ajnng40q36], FamilySearch: already searched',
                      '\n'.join(result['sections']['search-log']))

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
        self.assertNotIn('E018 agent-instruction drift', said())
        self.assertIn('E018 findings: ⚠ the instruction files have changed since', said())
        self.keep()
        self.assertIn('E018 findings: none', said())
        # Nothing was wrong with them at the check: a first fault shows too.
        agents.write_text('Then run fha promote.\n', encoding='utf-8')
        os.utime(agents, (1_800_000_100, 1_800_000_100))
        self.assertIn('E018 findings: ⚠ the instruction files have changed since', said())
        self.keep()
        self.assertIn('E018 agent-instruction drift', said())

    def lint_line(self) -> tuple[str, dict]:
        """Doctor's `lint:` line and that check as data."""
        data = quietly(doctor.run_doctor, self.root, self.config).data
        line, = [line for line in data['lines'] if line.startswith('lint: ')]
        check, = [c for c in data['checks'] if c['id'] == 'lint']
        return line, check

    def test_errors_left_out_are_never_taken_for_mended(self) -> None:
        self.edit(NOTES, '  id: c-fc0000001a\n',
                  '  id: c-fc0000001a\n  contradicts: [c-2e6b1f9c45]\n')
        self.keep()
        # Only the contradiction, so that no other finding hides the answer.
        alter(self.root, "DELETE FROM findings WHERE code != 'E009'")
        line, check = self.lint_line()
        self.assertIn('lint: E:1 W:0  ✗', line)
        self.assertEqual(self.report().exit_code, _lib.EXIT_ERRORS)

        def one_line() -> None:
            with open(self.root / NOTES, 'a', encoding='utf-8', newline='\n') as f:
                f.write('\nOne more line.\n')

        def new_times() -> None:     # a restored backup, or a sync
            for path in self.root.rglob('*.md'):
                os.utime(path, (1_750_000_000, 1_750_000_000))
        for change in (one_line, new_times):
            with self.subTest(change=change.__name__):
                change()
                line, check = self.lint_line()
                self.assertIn('lint: E:0 W:0  ⚠', line)
                self.assertNotIn('no action needed', line)
                self.assertIn(' lint ', line)
                self.assertEqual(check['status'], 'warn')
                self.assertIn(' lint ', check['next_step'])
                self.assertNotEqual(self.report().exit_code, _lib.EXIT_CLEAN)

    def test_no_tick_while_a_changed_record_is_not_checked(self) -> None:
        self.keep()
        alter(self.root, 'DELETE FROM findings')
        line, check = self.lint_line()
        self.assertIn('lint: E:0 W:0  ✓  next: no action needed', line)
        self.assertEqual(self.report().exit_code, _lib.EXIT_CLEAN)

        self.edit(LODGE, 'status: accepted', 'status: nonsense')
        words = 'E:0 W:0 at the last whole check; 1 changed record not checked yet'
        line, check = self.lint_line()
        self.assertTrue(line.startswith(f'lint: {words}  next: run `'), line)
        self.assertNotIn('✓', line)
        self.assertEqual((check['status'], check['detail']), ('warn', words))
        self.assertIn(' lint ', check['next_step'])
        self.assertEqual(quietly(doctor.run_doctor, self.root, self.config).exit_code,
                         _lib.EXIT_WARNINGS)
        result = self.report()
        self.assertEqual(result.exit_code, _lib.EXIT_WARNINGS)
        self.assertIn('1 record has changed since and is not checked yet.', result['markdown'])
        self.assertEqual(result['last_check']['records_changed_since'], 1)

        # A second one, and a warning to show: still no tick.
        self.edit(NOTES, '## Claims', 'One more line.\n\n## Claims')
        self.assertIn('; 2 changed records not checked yet  next: ', self.lint_line()[0])
        self.assertIn('2 records have changed since and are not checked yet.',
                      self.report()['markdown'])
        alter(self.root, "INSERT INTO findings VALUES ('', 'fha.yaml', 'W999', 'W', 'x', '', '')")
        line, check = self.lint_line()
        self.assertIn('lint: E:0 W:1 at the last whole check; 2 changed records', line)
        self.assertEqual(check['status'], 'warn')

        live = quietly(doctor.run_doctor, self.root, self.config, live=True)
        self.assertEqual(live.exit_code, _lib.EXIT_ERRORS)

    def test_an_empty_list_never_promises_none(self) -> None:
        self.keep()
        alter(self.root, 'DELETE FROM findings')
        self.report()
        sections = self.report()['sections']
        self.assertEqual(sections['vitals-gaps'], ['No vitals gaps for curated persons.'])
        self.assertEqual(sections['contradictions'], ['No unresolved contradictions.'])
        stub = next(p for p in sorted((self.root / 'people').rglob('*.md'))
                    if 'tier: stub' in p.read_text(encoding='utf-8'))
        self.edit(stub.relative_to(self.root).as_posix(), 'tier: stub', 'tier: curated')
        sections = self.report()['sections']
        for key in ('vitals-gaps', 'contradictions'):
            self.assertEqual(sections[key], ['None at the last whole check. Records changed '
                                             'since then are not checked yet.'])
        for key in ('discoveries', 'search-log'):
            if sections[key][0].startswith('No '):
                self.assertIn('Records changed since the last whole check are not checked yet.',
                              sections[key][0])
        self.assertIn(' Not checked.', report._section_discoveries(
            None, {}, {'claim_status_by_id': {}, 'claim_links': [], 'relationships': [],
                       'question_status_by_heading': {}, 'vitals_gap_person_ids': []},
            ' Not checked.')[0])
        self.assertTrue(sections['discoveries'][0].startswith('No '), sections['discoveries'])
        self.assertIn(_lib.parse_filename(stub)['id_str'], self.gaps(self.report(live=True)))

    def test_a_missing_file_put_back_is_noticed(self) -> None:
        away = self.root.parent / 'documents-away'
        (self.root / 'documents').rename(away)       # a drive that is not plugged in
        self.keep()
        lost = [f for f in last_check.load(self.root).findings if f.missing]
        self.assertGreater(len(lost), 2)
        errors = sum(f.severity == 'E' for f in last_check.load(self.root).findings)
        for f in lost[:2]:
            path = self.root / f.missing
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'here again')
        check = last_check.load(self.root)
        self.assertEqual((check.back, check.changed, len(check.left_out)), (2, 0, 2))
        self.assertIn(' 2 missing files are back, so 2 finding(s) about what changed are left '
                      'out until the next check.', last_check.describe(check))
        self.assertIn(f'lint: E:{errors - 2} ', self.lint_line()[0])

        # A few hundred at most, and it says so when there are more.
        with mock.patch.object(last_check, 'LOOK_AGAIN_FOR', 1):
            check = last_check.load(self.root)
            self.assertEqual((check.back, check.not_looked_for), (1, len(lost) - 1))
            self.assertIn('Only 1 of the missing files were looked for again',
                          last_check.describe(check))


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

    def test_a_title_and_a_file_that_are_the_word_none(self) -> None:
        path = self.root / 'sources/other/none_s-0000000001.md'
        path.write_text('---\nid: s-0000000001\ntitle: None\nsource_type: other\n'
                        'needs_info: true\noriginal: Easton library\nfiles:\n  - file: None\n'
                        '---\n', encoding='utf-8')
        result = self.report()
        _findings, registry = lint._run_lint_core(self.root, self.config)
        wanted = lint.sources_needing_details(registry)[0]
        self.assertTrue(wanted.startswith('None, s-0000000001 (None): '), wanted)
        self.assertEqual(result['sections']['needs-details'][0], f'- {wanted}')
        self.assertIn('  - None [s-0000000001]', result['sections']['records-to-get'])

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

    def test_impossible_values_are_no_check_at_all(self) -> None:
        self.keep()
        path = self.root / last_check.CHECK_FILE
        good = path.read_bytes()
        for sql, value in (('UPDATE findings SET names = ?', None),
                           ('UPDATE findings SET message = ?', b'\xff'),
                           ('UPDATE findings SET severity = ?', 'X'),
                           ('UPDATE findings SET path = ?', 'a\0b'),
                           ('UPDATE files SET path = ? WHERE rowid = 1', None),
                           ('UPDATE files SET mtime = ? WHERE rowid = 1', 'noon'),
                           ('UPDATE run SET seconds = ?', None),
                           ('UPDATE run SET tools = ?', None),
                           ('UPDATE run SET ended = ?', 1e300)):
            with self.subTest(sql=sql):
                path.write_bytes(good)
                alter(self.root, sql, value)
                self.assertIsNone(last_check.load(self.root))
        path.write_bytes(good)
        alter(self.root, 'UPDATE findings SET names = NULL')
        self.assertIn(THOMAS_GAP, self.report()['markdown'])

    def test_a_file_another_program_holds_is_done_without(self) -> None:
        self.keep()
        waits: list[float] = []
        connect = sqlite3.connect

        def watched(database, *args, **kwargs):
            if str(database).endswith('findings.sqlite'):
                waits.append(kwargs['timeout'])
                kwargs['timeout'] = 0.1      # what it asks for counts: no test waits it out
            return connect(database, *args, **kwargs)
        holder = connect(self.root / last_check.CHECK_FILE, isolation_level=None)
        err = io.StringIO()
        try:
            holder.execute('BEGIN EXCLUSIVE')
            with mock.patch.object(sqlite3, 'connect', watched), contextlib.redirect_stderr(err):
                data = doctor.run_doctor(self.root, self.config).data
        finally:
            holder.close()
        self.assertTrue(data['last_check']['live'])
        self.assertEqual(waits, [1, 30])     # once to read, once to save
        self.assertIn('another program is using the file', err.getvalue())

    def test_a_check_is_kept_when_another_program_reads_the_file_for_a_while(self) -> None:
        self.keep()
        before = last_check.load(self.root).ended
        reader = sqlite3.connect(self.root / last_check.CHECK_FILE, isolation_level=None,
                                 check_same_thread=False)
        self.addCleanup(reader.close)
        reader.execute('BEGIN')
        reader.execute('SELECT * FROM run').fetchall()
        # The three seconds start when the check begins to save.
        done = threading.Timer(3, reader.execute, ('COMMIT',))
        save = last_check.save

        def save_while_read(*args):
            done.start()
            return save(*args)
        err = io.StringIO()
        with mock.patch.object(last_check, 'save', save_while_read), \
                contextlib.redirect_stderr(err):
            lint.whole_check(self.root, self.config)
        done.join()
        self.assertNotIn('could not be kept', err.getvalue())
        self.assertGreater(last_check.load(self.root).ended, before)

    def test_two_at_once_leave_one_whole_check(self) -> None:
        # Many writers on a slow disk: this asks who wins, not who waits.
        patience = mock.patch.object(last_check, 'READ_WAIT_SECONDS', 30)
        patience.start()
        self.addCleanup(patience.stop)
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
                ({'ended': time.time() + 400 * 86400},
                 "By this computer's clock its date is still to come"),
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
