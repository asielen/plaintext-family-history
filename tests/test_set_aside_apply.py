"""
test_set_aside_apply.py - `fha set-aside --apply` (TOOLING §3g, SPEC §9).

What the owner gets: once he has read the plan, the same command with
--apply takes the branch out exactly as the plan said. Edwin, Nora and Walter
Pryor's records move to `set-aside/{date}_pryor/` under the paths they had,
their document files to `documents/_set-aside/{date}_pryor/`, and their
photos stay where they are. The 1900 census page of Fairview stays, with the
Pryors taken off its people and its claims, the two claims that were theirs
alone written word for word into the folder's MANIFEST.md. Each link to them
in the records that stay becomes the plain name. If anything fails part way,
or he presses Ctrl+C, everything is put back. The search index and the
family site's list of pages to rebuild catch up in the same run, `fha lint`
reads the archive as sound, and the manifest holds every change, so the
undo can put it all back.

The archive is test_set_aside_plan.py's Pryor example (example-archive
names), with the document and photo files it lists made on disk.

Run: py -3.14 -m pytest tests/test_set_aside_apply.py -q
"""

from __future__ import annotations

import contextlib
import importlib.util
import re
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import index as index_mod  # noqa: E402
import lint  # noqa: E402
import set_aside  # noqa: E402
from _lib import EXIT_CLEAN, load_fha_yaml, safe_load_yaml  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'set_aside_plan_fixture', ROOT / 'tests' / 'test_set_aside_plan.py')
plan_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plan_fixture)

CALVIN, EDWIN, NORA, WALTER = (plan_fixture.CALVIN, plan_fixture.EDWIN, plan_fixture.NORA,
                               plan_fixture.WALTER)
NOTES_SRC, MARRIAGE_SRC, CENSUS_SRC = (plan_fixture.NOTES_SRC, plan_fixture.MARRIAGE_SRC,
                                       plan_fixture.CENSUS_SRC)
C_WALTER_CHILD = plan_fixture.C_WALTER_CHILD
C_PRYOR_MARRIAGE = plan_fixture.C_PRYOR_MARRIAGE
C_CENSUS_SHARED = plan_fixture.C_CENSUS_SHARED
C_CENSUS_PRYORS = plan_fixture.C_CENSUS_PRYORS
C_CENSUS_NEIGHBOR = plan_fixture.C_CENSUS_NEIGHBOR
WEDDING_EVENT, PICNIC_EVENT = plan_fixture.WEDDING_EVENT, plan_fixture.PICNIC_EVENT

CENSUS = f'sources/census/1900-census-fairview_{CENSUS_SRC}.md'
NOTES = f'sources/other/pryor-family-notes_{NOTES_SRC}.md'
MARRIAGE = f'sources/vital-record/pryor-marriage-1891_{MARRIAGE_SRC}.md'
PICNIC = f'events/fairview-picnic-1900_{PICNIC_EVENT}.md'
CALVIN_FILE = f'people/stubs/hartley__calvin_george_{CALVIN}.md'
NOTES_PDF = f'documents/other/pryor-family-notes_{NOTES_SRC}/pryor-notes.pdf'
MARRIAGE_JPG = f'documents/vital-record/pryor-marriage-1891_{MARRIAGE_SRC}.jpg'
CENSUS_JPG = f'documents/census/1900-census-fairview_{CENSUS_SRC}.jpg'
PHOTO = 'photos/pryor/edwin-and-nora.jpg'
REASON = 'From an online tree; the tie to the Hartleys was disproved'


class _Archive(plan_fixture._Archive):
    """The Pryor example with its document and photo files on disk."""

    def __init__(self) -> None:
        super().__init__()
        for rel in (NOTES_PDF, MARRIAGE_JPG, CENSUS_JPG, PHOTO):
            self.write(rel, f'bytes of {rel}')
        self.reindex()

    def apply(self, *argv: str) -> tuple[int, str, str]:
        return self.cli(*(argv or ('--group-of', EDWIN)), '--reason', REASON, '--apply')

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding='utf-8')

    def folder(self) -> Path:
        found = sorted((self.root / 'set-aside').iterdir())
        assert len(found) == 1, found
        return found[0]

    def manifest_data(self) -> dict:
        text = (self.folder() / 'MANIFEST.md').read_text(encoding='utf-8')
        block = re.search(r'^```yaml\n(.*?)^```$', text, re.M | re.S).group(1)
        return safe_load_yaml(block)

    def records_hash(self) -> dict[str, str]:
        """The tree, less the caches a run may write."""
        return {rel: h for rel, h in self.tree_hash().items() if not rel.startswith('.cache/')}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.a = _Archive()
        self.addCleanup(self.a.close)


class PryorApplyTests(_Base):
    """The proposal's example, carried out."""

    def setUp(self) -> None:
        super().setUp()
        self.before = {rel: (self.a.root / rel).read_text(encoding='utf-8')
                       for rel in (CENSUS, PICNIC, CALVIN_FILE, 'notes/questions.md',
                                   'places/fairview_l-7c1a9f4e22.md')}
        self.photo_bytes = (self.a.root / PHOTO).read_bytes()
        self.photo_mtime = (self.a.root / PHOTO).stat().st_mtime_ns
        self.code, self.out, self.err = self.a.apply()
        self.assertEqual(self.code, EXIT_CLEAN, self.err)

    def test_the_records_move_under_their_own_paths(self) -> None:
        folder = self.a.folder()
        self.assertRegex(folder.name, r'^\d{4}-\d{2}-\d{2}_pryor$')
        for rel in (f'people/stubs/pryor__edwin_{EDWIN}.md', f'people/stubs/pryor__nora_{NORA}.md',
                    f'people/stubs/pryor__walter_{WALTER}.md',
                    f'people/stubs/pryor__edwin_research_{EDWIN}.md', NOTES, MARRIAGE,
                    f'events/pryor-wedding_{WEDDING_EVENT}.md'):
            with self.subTest(rel=rel):
                self.assertFalse((self.a.root / rel).exists())
                self.assertTrue((folder / rel).is_file())

    def test_the_generated_view_is_deleted(self) -> None:
        rel = f'people/stubs/pryor__edwin_view_timeline_{EDWIN}.md'
        self.assertFalse((self.a.root / rel).exists())
        self.assertFalse((self.a.folder() / rel).exists())

    def test_document_files_move_into_the_documents_set_aside_folder(self) -> None:
        name = self.a.folder().name
        for rel in (NOTES_PDF, MARRIAGE_JPG):
            with self.subTest(rel=rel):
                moved = self.a.root / 'documents' / '_set-aside' / name / rel.split('/', 1)[1]
                self.assertFalse((self.a.root / rel).exists())
                self.assertEqual(moved.read_text(encoding='utf-8'), f'bytes of {rel}')
        # The notes record's own folder, empty now, is gone too.
        self.assertFalse((self.a.root / NOTES_PDF).parent.exists())
        # The census page stays, and so does its scan.
        self.assertTrue((self.a.root / CENSUS_JPG).is_file())

    def test_photos_never_move_or_change(self) -> None:
        photo = self.a.root / PHOTO
        self.assertEqual(photo.read_bytes(), self.photo_bytes)
        self.assertEqual(photo.stat().st_mtime_ns, self.photo_mtime)

    def test_the_census_keeps_calvin_and_loses_the_pryors_as_spec_9_says(self) -> None:
        text = self.a.read(CENSUS)
        expected = self.before[CENSUS]
        for gone in (f'  - "[[{EDWIN}|Edwin Pryor]]"\n', f'  - "[[{NORA}|Nora Pryor]]"\n'):
            expected = expected.replace(gone, '', 1)          # people: list
        expected = expected.replace(f'    - "[[{NORA}|Nora Pryor]]"\n', '', 1)   # persons:
        expected = expected.replace(f'household_member: [{CALVIN}, {NORA}]',
                                    f'household_member: [{CALVIN}]')
        # The Pryors' own residence and Nora's tie to Calvin leave whole.
        start = expected.index('- value: "Edwin and Nora Pryor in Fairview"')
        expected = expected[:start].rstrip('\n') + '\n```\n'
        self.assertEqual(text, expected)

    def test_the_event_that_stays_loses_their_entries(self) -> None:
        expected = self.before[PICNIC]
        for gone in (f'  - "[[{NORA}|Nora Pryor]]"\n',
                     f'  - "[[{NOTES_SRC}|Pryor family notes]]"\n',
                     f'  - "[[{C_CENSUS_PRYORS}]]"\n'):
            self.assertIn(gone, expected)
            expected = expected.replace(gone, '', 1)
        self.assertEqual(self.a.read(PICNIC), expected)

    def test_links_become_the_plain_names_and_nothing_else_changes(self) -> None:
        cases = {
            'notes/questions.md': (f'[[{NORA}|Nora Pryor]]', 'Nora Pryor'),
            CALVIN_FILE: (f'His neighbor [[{NORA}]] kept bees.', 'His neighbor Nora Pryor kept bees.'),
            'places/fairview_l-7c1a9f4e22.md': (f'[[{EDWIN}|Edwin Pryor]]', 'Edwin Pryor'),
        }
        for rel, (link, plain) in cases.items():
            with self.subTest(rel=rel):
                self.assertEqual(self.a.read(rel), self.before[rel].replace(link, plain, 1))
        # The generated summary line is the views refresh's to rewrite.
        self.assertIn(f'**Neighbor:** [[{NORA}|Nora Pryor]]', self.a.read(CALVIN_FILE))

    def test_the_output_says_what_was_done_and_where_it_is_listed(self) -> None:
        self.assertIn(f'Set aside into set-aside/{self.a.folder().name}/', self.out)
        self.assertIn('MANIFEST.md', self.out)
        self.assertIn('The search index is up to date with this change.', self.out)

    def test_the_index_drops_them_and_reads_the_census_again(self) -> None:
        conn = sqlite3.connect(self.a.root / '.cache' / 'index.sqlite')
        self.addCleanup(conn.close)
        people = {r[0] for r in conn.execute('SELECT id FROM persons')}
        self.assertFalse(people & {EDWIN, NORA, WALTER})
        self.assertIn(CALVIN, people)
        sources = {r[0] for r in conn.execute('SELECT id FROM sources')}
        self.assertFalse(sources & {NOTES_SRC, MARRIAGE_SRC})
        claims = {r[0] for r in conn.execute('SELECT id FROM claims')}
        self.assertFalse(claims & {C_CENSUS_PRYORS, C_CENSUS_NEIGHBOR, C_PRYOR_MARRIAGE})
        on_census = {r[0] for r in conn.execute(
            'SELECT person_id FROM claim_persons WHERE claim_id = ?', (C_CENSUS_SHARED,))}
        self.assertEqual(on_census, {CALVIN})

    def test_lint_reads_the_archive_as_sound_afterwards(self) -> None:
        # The fixture's own shortcuts (no reviewed: dates, no transcripts)
        # are reported the same before and after: nothing new but W217.
        findings, _registry = lint._run_lint_core(self.a.root, load_fha_yaml(self.a.root))
        after = {(f.code, Path(f.path).name) for f in findings}
        fresh = _Archive()
        self.addCleanup(fresh.close)
        before, _registry = lint._run_lint_core(fresh.root, load_fha_yaml(fresh.root))
        before = {(f.code, Path(f.path).name) for f in before}
        new = {item for item in after - before if item[0] != 'W217'}
        self.assertEqual(new, set())
        self.assertFalse(any(f.code in ('E004', 'E005', 'W115') for f in findings))

    def test_a_full_index_afterwards_is_clean(self) -> None:
        result = index_mod.build_index(self.a.root, load_fha_yaml(self.a.root))
        self.assertEqual(result.exit_code, EXIT_CLEAN, [m.text for m in result.messages])

    def test_the_readers_read_the_manifest_written(self) -> None:
        gone = _lib.read_set_aside(self.a.root)
        folder = f'set-aside/{self.a.folder().name}'
        expected = {EDWIN, NORA, WALTER, NOTES_SRC, MARRIAGE_SRC, WEDDING_EVENT,
                    C_CENSUS_PRYORS, C_CENSUS_NEIGHBOR, C_WALTER_CHILD, C_PRYOR_MARRIAGE}
        self.assertEqual(set(gone), expected)
        self.assertEqual(gone[NORA].folder, folder)
        self.assertEqual(gone[NORA].name, 'Nora Pryor')
        self.assertEqual(gone[NORA].path, f'people/stubs/pryor__nora_{NORA}.md')
        self.assertEqual(gone[C_CENSUS_PRYORS].source, CENSUS_SRC)
        self.assertTrue(gone[EDWIN].has_manifest)

    def test_the_manifest_says_in_words_what_why_and_how(self) -> None:
        text = (self.a.folder() / 'MANIFEST.md').read_text(encoding='utf-8')
        self.assertIn(f'Edwin Pryor ({EDWIN}), Nora Pryor ({NORA}) and Walter Pryor ({WALTER}) '
                      'were taken out of the archive', text)
        self.assertIn(f'Why: {REASON}', text)
        self.assertIn(f'set-aside --group-of {EDWIN} --reason', text)
        self.assertIn(f'set-aside --undo {self.a.folder().name}', text)

    def test_the_manifest_keeps_the_claims_that_left_word_for_word(self) -> None:
        data = self.a.manifest_data()
        left = {c['id']: c for c in data['claims']}
        self.assertEqual(set(left), {C_CENSUS_PRYORS, C_CENSUS_NEIGHBOR})
        start = self.before[CENSUS].index('- value: "Edwin and Nora Pryor in Fairview"')
        end = self.before[CENSUS].index('- value: "Nora Pryor was a neighbor of Calvin"')
        self.assertEqual(left[C_CENSUS_PRYORS]['text'],
                         self.before[CENSUS][start:end].rstrip('\n') + '\n')
        self.assertEqual(left[C_CENSUS_PRYORS]['source'], CENSUS_SRC)
        self.assertEqual(data['changed_claims'], [{
            'id': C_CENSUS_SHARED, 'source': CENSUS_SRC, 'file': CENSUS,
            'people_taken_off': [NORA]}])
        self.assertEqual(data['photos'], [{'path': PHOTO, 'source': NOTES_SRC}])

    def test_the_manifest_round_trip_puts_every_byte_back(self) -> None:
        """Undoing by hand from the manifest alone (its moves and its edits,
        line for line) gives back every record file as it was."""
        data = self.a.manifest_data()
        edits: dict[str, list[dict]] = {}
        for edit in data['edits']:
            edits.setdefault(edit['file'], []).append(edit)
        for rel, runs in edits.items():
            lines = self.a.read(rel).split('\n')
            # Each run's line is where it started in the file as it was. Put
            # back in that order, everything above a run is as it was, so
            # the line is also where it starts now.
            for run in sorted(runs, key=lambda r: r['line']):
                at = run['line'] - 1
                self.assertEqual(lines[at:at + len(run['after'])], run['after'])
                lines[at:at + len(run['after'])] = run['before']
            self.assertEqual('\n'.join(lines), self.before[rel], rel)
            self.a.write(rel, '\n'.join(lines))
        for move in data['moves']:
            src = self.a.root / move['to']
            dest = self.a.root / move['from']
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dest)
        fresh = _Archive()
        self.addCleanup(fresh.close)
        want = {rel: h for rel, h in fresh.records_hash().items()
                if rel not in set(data['deleted_views'])}
        got = {rel: h for rel, h in self.a.records_hash().items()
               if not rel.startswith(('set-aside/', 'documents/_set-aside/'))}
        self.assertEqual(got, want)


class ClaimSplitTests(_Base):
    """SPEC §9's order, with only Edwin set aside: a claim that also ties two
    people who stay keeps its place without him; one that ties him to
    someone who stays leaves whole; a shared census entry keeps its place."""

    def setUp(self) -> None:
        super().setUp()
        self.code, _out, self.err = self.a.apply(EDWIN)
        self.assertEqual(self.code, EXIT_CLEAN, self.err)

    def claims(self, rel: str) -> dict[str, dict]:
        return {c['id']: c for c in _lib.claims_in_text(self.a.read(rel))}

    def test_walter_keeps_his_mother(self) -> None:
        walter = self.claims(NOTES)[C_WALTER_CHILD]
        self.assertEqual(walter['persons'], [f'[[{WALTER}|Walter Pryor]]',
                                             f'[[{NORA}|Nora Pryor]]'])
        self.assertEqual(walter['roles'], {'child': [WALTER], 'parent': [NORA]})

    def test_the_marriage_that_tied_him_to_nora_leaves_whole(self) -> None:
        self.assertEqual(self.claims(MARRIAGE), {})
        left = {c['id'] for c in self.a.manifest_data()['claims']}
        self.assertIn(C_PRYOR_MARRIAGE, left)

    def test_the_census_household_keeps_nora_without_him(self) -> None:
        household = self.claims(CENSUS)[C_CENSUS_PRYORS]
        self.assertEqual(household['persons'], [f'[[{NORA}|Nora Pryor]]'])
        self.assertEqual(household['roles'], {'household_member': [NORA]})

    def test_his_records_go_and_hers_stay(self) -> None:
        self.assertTrue((self.a.root / f'people/stubs/pryor__nora_{NORA}.md').is_file())
        self.assertFalse((self.a.root / f'people/stubs/pryor__edwin_{EDWIN}.md').exists())


class RollbackTests(_Base):
    """A failure part way, or Ctrl+C, puts every file back as it was."""

    def fail_on(self, name: str, n: int, exc: BaseException):
        real = getattr(set_aside, name)
        calls = {'n': 0}

        def broken(*args, **kw):
            calls['n'] += 1
            if calls['n'] == n:
                raise exc
            return real(*args, **kw)
        return mock.patch.object(set_aside, name, broken)

    def test_a_move_that_fails_part_way_puts_everything_back(self) -> None:
        before = self.a.records_hash()
        with self.fail_on('_rename', 4, OSError('the file is held open')):
            code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('everything was put back as it was', err)
        self.assertEqual(self.a.records_hash(), before)
        self.assertFalse((self.a.root / 'set-aside').exists())

    def test_an_edit_that_fails_part_way_puts_everything_back(self) -> None:
        before = self.a.records_hash()
        with self.fail_on('_write', 3, OSError('disk full')):
            code, _out, _err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertEqual(self.a.records_hash(), before)

    def test_the_manifest_write_failing_last_puts_everything_back(self) -> None:
        before = self.a.records_hash()
        writes = 5 + 1          # five records that stay are edited, then the manifest
        with self.fail_on('_write', writes, OSError('disk full')):
            code, _out, _err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertEqual(self.a.records_hash(), before)

    def test_ctrl_c_part_way_puts_everything_back_and_says_so(self) -> None:
        before = self.a.records_hash()
        with self.fail_on('_rename', 6, KeyboardInterrupt()):
            code, out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertEqual(err.strip(), 'ERROR: The set-aside was stopped (Ctrl+C), and '
                                      'everything was put back as it was. Nothing changed.')
        self.assertNotIn('Traceback', out + err)
        self.assertEqual(self.a.records_hash(), before)
        self.assertFalse((self.a.root / 'set-aside').exists())

    def test_ctrl_c_while_putting_back_does_not_stop_the_rest(self) -> None:
        """A second Ctrl+C during the undo stops only that one step: the
        others still run, the journal stays, and --resume-undo finishes."""
        before = self.a.records_hash()
        real = set_aside.write_text_exact_atomic
        calls = {'n': 0}

        def interrupted_once(path, text):
            calls['n'] += 1
            if calls['n'] == 1 + 5 + 1:   # the journal, five edits, then the first put-back
                raise KeyboardInterrupt()
            return real(path, text)
        with self.fail_on('_rename', 4, OSError('the file is held open')), \
                mock.patch.object(set_aside, 'write_text_exact_atomic', interrupted_once):
            code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('putting things back could not finish', err)
        self.assertIn('use the `fha undo` command below', err)
        self.assertIn(set_aside.SET_ASIDE_JOURNAL, err)
        self.assertEqual(len(list((self.a.root / 'set-aside').glob('*/UNFINISHED.json'))), 1)
        code, out, err = self.a.cli('--resume-undo')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.records_hash(), before)
        self.assertFalse((self.a.root / 'set-aside').exists())

    def test_a_refused_plan_writes_nothing(self) -> None:
        before = self.a.records_hash()
        code, _out, err = self.a.apply(CALVIN)
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('never set aside', err)
        self.assertEqual(self.a.records_hash(), before)


# A run killed outright at the n-th call of a write seam: no except, no
# finally, nothing of Python's own clean-up runs (a power cut, the window
# closed).
_KILL_SCRIPT = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import set_aside
from _lib import load_fha_yaml
seam, n, root, group_of, reason = sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]), \\
    sys.argv[5], sys.argv[6]
real = getattr(set_aside, seam)
calls = [0]
def killed(*args, **kw):
    calls[0] += 1
    if calls[0] == n:
        os._exit(9)
    return real(*args, **kw)
setattr(set_aside, seam, killed)
set_aside.run_set_aside(root, load_fha_yaml(root), [], group_of=group_of, reason=reason,
                        apply=True)
os._exit(0)
"""


class KilledRunTests(_Base):
    """A run cut off with no chance to put anything back leaves its journal
    on disk: every staying record as it was, every move and the claims that
    leave, word for word. The next run refuses until --resume-undo puts
    everything back from it, byte for byte."""

    def kill_at(self, seam: str, n: int) -> None:
        import subprocess
        done = subprocess.run(
            [sys.executable, '-c', _KILL_SCRIPT, str(ROOT / 'tools'), seam, str(n),
             str(self.a.root), EDWIN, REASON], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 9, done.stderr)

    def check_kill(self, seam: str, n: int) -> None:
        texts = {rel: (self.a.root / rel).read_bytes()
                 for rel in (CENSUS, PICNIC, CALVIN_FILE, 'notes/questions.md',
                             'places/fairview_l-7c1a9f4e22.md')}
        before = self.a.records_hash()
        self.kill_at(seam, n)
        journals = list((self.a.root / 'set-aside').glob('*/UNFINISHED.json'))
        self.assertEqual(len(journals), 1)
        import json
        journal = json.loads(journals[0].read_text(encoding='utf-8'))
        # Every staying record as it was, byte for byte.
        self.assertEqual({e['file'] for e in journal['edits']}, set(texts))
        for e in journal['edits']:
            self.assertEqual(e['before'].encode('utf-8'), texts[e['file']], e['file'])
        # The claims that leave, word for word.
        census = texts[CENSUS].decode('utf-8')
        left = {c['id']: c['text'] for c in journal['claims_left']}
        self.assertEqual(set(left), {C_CENSUS_PRYORS, C_CENSUS_NEIGHBOR})
        start = census.index('- value: "Edwin and Nora Pryor in Fairview"')
        end = census.index('- value: "Nora Pryor was a neighbor of Calvin"')
        self.assertEqual(left[C_CENSUS_PRYORS], census[start:end].rstrip('\n') + '\n')
        self.assertEqual({m['from'] for m in journal['moves']} >= {NOTES, MARRIAGE}, True)
        # Any next run refuses, naming the folder and the way back.
        for argv in ((), ('--apply',)):
            code, _out, err = self.a.cli('--group-of', EDWIN, '--reason', REASON, *argv)
            self.assertNotEqual(code, EXIT_CLEAN)
            self.assertIn('was cut off before it finished', err)
            self.assertIn('fha set-aside --resume-undo', err)
            self.assertIn(journals[0].parent.name, err)
        code, out, err = self.a.cli('--resume-undo')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('Put back as it was before', out)
        self.assertEqual(self.a.records_hash(), before)
        self.assertFalse((self.a.root / 'set-aside').exists())
        self.assertFalse((self.a.root / 'documents' / '_set-aside').exists())
        # And the set-aside then runs as if nothing had happened.
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)

    def test_killed_before_the_first_edit(self) -> None:
        self.check_kill('_write', 1)

    def test_killed_part_way_through_the_edits(self) -> None:
        self.check_kill('_write', 3)

    def test_killed_part_way_through_the_moves(self) -> None:
        self.check_kill('_rename', 4)

    def test_killed_writing_the_manifest(self) -> None:
        self.check_kill('_write', 6)


class EditedMeanwhileTests(_Base):
    """A record his editor saves while the run goes, or that he edits after
    a run was cut off, is never overwritten and never locks him out."""

    kill_at = KilledRunTests.kill_at

    def originals(self) -> dict[str, str]:
        return {rel: self.a.read(rel) for rel in (CENSUS, PICNIC, CALVIN_FILE,
                                                  'notes/questions.md',
                                                  'places/fairview_l-7c1a9f4e22.md')}

    def test_a_save_from_his_editor_during_the_run_is_left_alone(self) -> None:
        before = self.originals()
        saved = before[CENSUS] + '\nTyped in Obsidian while it ran.\n'
        real = set_aside._write
        calls = {'n': 0}

        def editor_saves(path, text):
            calls['n'] += 1
            if calls['n'] == 1:       # his editor saves the census, not yet written
                (self.a.root / CENSUS).write_text(saved, encoding='utf-8', newline='\n')
            return real(path, text)
        with mock.patch.object(set_aside, '_write', editor_saves):
            code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('everything was put back as it was', err)
        self.assertEqual(self.a.read(CENSUS), saved)
        for rel, text in before.items():
            if rel != CENSUS:
                self.assertEqual(self.a.read(rel), text, rel)
        self.assertFalse((self.a.root / 'set-aside').exists())
        self.a.reindex()            # his save is a hand edit: `fha index` reads it
        code, _out, err = self.a.cli('--group-of', EDWIN, '--reason', REASON)
        self.assertEqual(code, EXIT_CLEAN, err)

    def test_an_edit_after_a_crash_is_kept_and_the_old_text_saved_beside_it(self) -> None:
        before = self.originals()
        self.kill_at('_rename', 1)          # every staying record written, nothing moved
        folder = next((self.a.root / 'set-aside').iterdir())
        mine = self.a.read(CENSUS) + '\nMy own note, typed after the crash.\n'
        (self.a.root / CENSUS).write_text(mine, encoding='utf-8', newline='\n')
        code, out, err = self.a.cli('--resume-undo')
        self.assertNotEqual(code, set_aside.EXIT_FAILURE, err)
        self.assertEqual(self.a.read(CENSUS), mine)
        kept = folder / 'put-back-by-hand' / (CENSUS + '.txt')
        self.assertEqual(kept.read_text(encoding='utf-8'), before[CENSUS])
        self.assertIn('compare the two and copy back what you want', out + err)
        self.assertIn(CENSUS, (folder / 'PUT-BACK-BY-HAND.md').read_text(encoding='utf-8'))
        for rel, text in before.items():
            if rel != CENSUS:
                self.assertEqual(self.a.read(rel), text, rel)
        self.assertFalse((folder / 'UNFINISHED.json').exists())
        # Not locked out: the next run goes ahead.
        code, _out, err = self.a.cli('--group-of', EDWIN, '--reason', REASON)
        self.assertEqual(code, EXIT_CLEAN, err)


class TwoWindowsTests(_Base):
    """The same set-aside started twice at once: the second never undoes
    the first's work."""

    def test_the_second_run_refuses_and_leaves_the_first_alone(self) -> None:
        real = set_aside._manifest_text
        first = {}

        def first_window_finishes(*args, **kw):
            if not first:
                first['result'] = None
                first['result'] = set_aside.run_set_aside(
                    self.a.root, load_fha_yaml(self.a.root), [], group_of=EDWIN,
                    reason=REASON, apply=True)
            return real(*args, **kw)
        with mock.patch.object(set_aside, '_manifest_text', first_window_finishes):
            code, _out, err = self.a.apply()
        self.assertTrue(first['result'].ok)
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('appeared while the plan was made', err)
        done = self.a.read(CENSUS)
        self.assertNotIn(C_CENSUS_PRYORS, done)
        self.assertTrue((self.a.folder() / 'MANIFEST.md').is_file())
        self.assertFalse((self.a.folder() / 'UNFINISHED.json').exists())

    def test_apply_waits_its_turn_behind_another_long_run(self) -> None:
        @contextlib.contextmanager
        def busy(*_args, **_kw):
            yield 'fha index is working on this archive (process 4242, started 10:02).'
        before = self.a.records_hash()
        with mock.patch.object(set_aside, 'heavy_run_lock_or_refusal', busy):
            code, _out, err = self.a.cli('--group-of', EDWIN, '--reason', REASON, '--apply',
                                         '--no-wait')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('fha index is working on this archive', err)
        self.assertEqual(self.a.records_hash(), before)


class CutOffElsewhereTests(_Base):
    """After a crash, lint, doctor and the family site say so too."""

    kill_at = KilledRunTests.kill_at

    def setUp(self) -> None:
        super().setUp()
        self.kill_at('_rename', 4)
        self.folder = next((self.a.root / 'set-aside').iterdir())

    def test_lint_says_it_first_as_an_error_and_not_w217(self) -> None:
        findings, _registry = lint._run_lint_core(self.a.root, load_fha_yaml(self.a.root))
        self.assertEqual(findings[0].code, 'E022')
        self.assertIn(self.folder.name, findings[0].message)
        self.assertIn('fha set-aside --resume-undo', findings[0].message)
        self.assertEqual([f for f in findings if f.code == 'W217'], [])

    def test_doctor_says_it_first(self) -> None:
        import doctor
        result = doctor.run_doctor(self.a.root, load_fha_yaml(self.a.root))
        self.assertTrue(result.data['lines'][0].startswith('set-aside: '))
        self.assertIn('--resume-undo', result.data['lines'][0])
        self.assertEqual(result.data['checks'][0]['id'], 'set_aside_unfinished')

    def test_the_family_site_is_not_built(self) -> None:
        spec = importlib.util.spec_from_file_location('fha_site_tool', ROOT / 'tools' / 'site.py')
        site_tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(site_tool)
        out = self.a.root.parent / 'family-site'
        result = site_tool.run_site(self.a.root, out)
        self.assertEqual(result['status'], 'set-aside-unfinished')
        self.assertIn('fha set-aside --resume-undo', result['messages'][0])
        self.assertFalse(out.exists())


class RefusalTests(_Base):

    def test_a_working_copy_is_refused(self) -> None:
        self.a.write('WORKING_COPY', '')
        before = self.a.records_hash()
        code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('working copy', err)
        self.assertEqual(self.a.records_hash(), before)

    def test_an_unreadable_record_folder_is_refused(self) -> None:
        before = self.a.records_hash()
        real_walk = set_aside.walk_files

        def walk(folder, suffix=None, on_error=None, **kw):
            if Path(folder).name == 'notes' and on_error is not None:
                on_error(PermissionError(13, 'Access is denied', str(folder)))
            return real_walk(folder, suffix=suffix, on_error=on_error, **kw)
        with mock.patch.object(set_aside, 'walk_files', walk):
            code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('could not be opened', err)
        self.assertEqual(self.a.records_hash(), before)

    def test_a_document_already_at_its_new_place_is_refused(self) -> None:
        plan = self.a.plan(group_of=EDWIN)
        taken = plan.data['documents'][0]['to']
        self.a.write(taken, 'something else')
        before = self.a.records_hash()
        code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('is already there', err)
        self.assertEqual(self.a.records_hash(), before)

    def test_a_claim_written_in_a_form_not_edited_here_is_refused_by_file(self) -> None:
        old = f'  roles:\n    household_member: [{CALVIN}, {NORA}]\n'
        text = self.a.read(CENSUS)
        self.assertIn(old, text)
        self.a.write(CENSUS, text.replace(
            old, f'  roles: {{household_member: [{CALVIN}, {NORA}]}}\n', 1))
        self.a.reindex()
        before = self.a.records_hash()
        code, _out, err = self.a.apply()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn(CENSUS, err)
        self.assertIn('could not be changed safely', err)
        self.assertEqual(self.a.records_hash(), before)


class BlockListTests(_Base):
    """Roles written as block lists lose their entries line by line."""

    def test_a_block_list_role_loses_the_line(self) -> None:
        text = self.a.read(CENSUS).replace(
            f'    household_member: [{CALVIN}, {NORA}]',
            f'    household_member:\n      - {CALVIN}\n      - {NORA}', 1)
        self.a.write(CENSUS, text)
        self.a.reindex()
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        shared = {c['id']: c for c in _lib.claims_in_text(self.a.read(CENSUS))}[C_CENSUS_SHARED]
        self.assertEqual(shared['roles'], {'household_member': [CALVIN]})
        self.assertIn(f'    household_member:\n      - {CALVIN}\n  status:', self.a.read(CENSUS))


class RelationshipEntryTests(_Base):
    """A `relationships:` entry on someone who stays that cites a claim that
    leaves loses that claim and keeps the rest."""

    def test_the_entry_keeps_its_place_and_loses_the_claim(self) -> None:
        thomas = plan_fixture.THOMAS
        child = plan_fixture.C_CALVIN_CHILD
        self.a.write(CALVIN_FILE, self.a.person_text(CALVIN, extra_fm=(
            'relationships:\n'
            f'  - to: "[[{thomas}|Thomas Edward Hartley]]"\n'
            '    type: parent\n'
            f'    claims: ["[[{child}]]", "[[{C_CENSUS_NEIGHBOR}]]"]\n')))
        self.a.reindex()
        plan = self.a.plan(group_of=EDWIN)
        self.assertTrue(plan.ok, [m.text for m in plan.messages])
        self.assertEqual([e['claims'] for e in plan.data['relationship_edits']],
                         [[C_CENSUS_NEIGHBOR]])
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        meta = _lib.parse_frontmatter_strict(self.a.read(CALVIN_FILE))
        self.assertEqual(meta['relationships'], [{
            'to': f'[[{thomas}|Thomas Edward Hartley]]', 'type': 'parent',
            'claims': [f'[[{child}]]']}])


class ClaimLinkTests(_Base):
    """A claim that stays and names one that leaves (`corroborates:`,
    `contradicts:`, a merge's list of the claims it brought in) loses that
    id, so `fha lint` finds nothing that stays still pointing at it, and the
    manifest's edits can put it back."""

    def setUp(self) -> None:
        super().setUp()
        child = plan_fixture.C_CALVIN_CHILD
        text = self.a.read(CENSUS)
        text = text.replace('  evidence: direct\n', (
            '  evidence: direct\n'
            f'  contradicts: [{C_CENSUS_PRYORS}]\n'
            '  corroborates:\n'
            f'    - "[[{C_PRYOR_MARRIAGE}]]"\n'
            f'    - "[[{child}]]"\n'), 1)
        text = text.replace('files:\n', (
            'merged_from:\n'
            '  - source: s-c190000098\n'
            '    title: Census, second scan\n'
            '    date: 2026-11-20\n'
            f'    claims: [{C_CENSUS_NEIGHBOR}, {C_CENSUS_SHARED}]\n'
            '  - source: s-c190000099\n'
            '    title: Census, third scan\n'
            '    date: 2026-11-21\n'
            '    claims:\n'
            f'      - {C_CENSUS_PRYORS}\n'
            'files:\n'), 1)
        self.a.write(CENSUS, text)
        self.a.reindex()
        self.before = text

    def test_the_plan_lists_each_one(self) -> None:
        plan = self.a.plan(group_of=EDWIN)
        self.assertTrue(plan.ok, [m.text for m in plan.messages])
        got = [(e['claim'], e['field'], e['ids']) for e in plan.data['claim_link_edits']]
        self.assertEqual(got, [(C_CENSUS_SHARED, 'corroborates', [C_PRYOR_MARRIAGE]),
                               (C_CENSUS_SHARED, 'contradicts', [C_CENSUS_PRYORS]),
                               (None, 'merged_from', [C_CENSUS_NEIGHBOR]),
                               (None, 'merged_from', [C_CENSUS_PRYORS])])
        self.assertTrue(all(e['line'] for e in plan.data['claim_link_edits']))

    def test_apply_takes_the_ids_off_and_lint_finds_nothing_naming_them(self) -> None:
        code, out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('corroborates: loses', out)
        text = self.a.read(CENSUS)
        shared = {c['id']: c for c in _lib.claims_in_text(text)}[C_CENSUS_SHARED]
        self.assertNotIn('contradicts', shared)
        self.assertEqual(shared['corroborates'], [f'[[{plan_fixture.C_CALVIN_CHILD}]]'])
        meta = _lib.parse_frontmatter_strict(text)
        self.assertEqual([m['claims'] for m in meta['merged_from']], [[C_CENSUS_SHARED], []])
        self.assertEqual([m['title'] for m in meta['merged_from']],
                         ['Census, second scan', 'Census, third scan'])
        findings, _registry = lint._run_lint_core(self.a.root, load_fha_yaml(self.a.root))
        self.assertEqual([f.message for f in findings
                          if f.code == 'W217' and Path(f.path).name == Path(CENSUS).name], [])

    def test_the_manifest_edits_put_the_census_back(self) -> None:
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        lines = self.a.read(CENSUS).split('\n')
        runs = [e for e in self.a.manifest_data()['edits'] if e['file'] == CENSUS]
        for run in sorted(runs, key=lambda r: r['line']):
            at = run['line'] - 1
            self.assertEqual(lines[at:at + len(run['after'])], run['after'])
            lines[at:at + len(run['after'])] = run['before']
        self.assertEqual('\n'.join(lines), self.before)


class HeaderFormTests(_Base):
    """Header lists written in forms YAML allows: a comment after the key,
    and entries flush with the key."""

    def test_a_comment_after_a_list_key_still_reads_as_the_list(self) -> None:
        rel = 'notes/stories/picnic.md'
        self.a.write(rel, (
            '---\ntitle: The picnic\n'
            'people:   # named on the page\n'
            f'  - "[[{CALVIN}|Calvin George Hartley]]"\n'
            f'  - "[[{EDWIN}|Edwin Pryor]]"\n'
            '---\n\nA picnic by the river.\n'))
        self.a.reindex()
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.read(rel), (
            '---\ntitle: The picnic\n'
            'people:   # named on the page\n'
            f'  - "[[{CALVIN}|Calvin George Hartley]]"\n'
            '---\n\nA picnic by the river.\n'))

    def test_a_list_written_flush_with_its_key_keeps_who_stays(self) -> None:
        text = self.a.read(CENSUS)
        head, rest = text.split('\n---\n', 1)
        flush = re.sub(r'\n  - (?=\S*\[\[)', '\n- ', head)
        self.assertNotEqual(flush, head)
        self.a.write(CENSUS, flush + '\n---\n' + rest)
        self.a.reindex()
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        meta = _lib.parse_frontmatter_strict(self.a.read(CENSUS))
        self.assertEqual(meta['people'], [f'[[{CALVIN}|Calvin George Hartley]]'])
        self.assertIn(f'people:\n- "[[{CALVIN}', self.a.read(CENSUS))


class LineEndingTests(_Base):
    """A record saved with Windows line endings keeps them."""

    def test_a_crlf_census_stays_crlf_and_loses_only_the_pryors(self) -> None:
        path = self.a.root / CENSUS
        lf = path.read_text(encoding='utf-8')
        path.write_bytes(lf.replace('\n', '\r\n').encode('utf-8'))
        self.a.reindex()
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        raw = path.read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))
        claims = {c['id']: c for c in _lib.claims_in_text(raw.decode('utf-8'))}
        self.assertEqual(set(claims), {C_CENSUS_SHARED})
        self.assertEqual(claims[C_CENSUS_SHARED]['roles'], {'household_member': [CALVIN]})


class SiteLogTests(_Base):
    """Each built site folder is told, so its next quick build drops the
    pages and a full build is due before sharing."""

    def test_the_ids_go_into_each_built_folders_pending_rebuild_log(self) -> None:
        builds = self.a.root / '.cache' / 'site-builds'
        builds.mkdir(parents=True)
        (builds / 'journal-aaaa1111bbbb2222.jsonl').write_text(
            '{"mode": "standalone", "t": "head"}\n', encoding='utf-8')
        (builds / 'journal-cccc3333dddd4444.jsonl').write_text(
            '{"mode": "workbench", "t": "head"}\n', encoding='utf-8')
        code, out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        log = _lib.pending_rebuild_path(self.a.root, 'site-aaaa1111bbbb2222')
        header, entries = _lib.pending_rebuild_read(log)
        self.assertEqual(header.get('mode'), 'standalone')
        self.assertLessEqual({(EDWIN, 'set-aside'), (NORA, 'set-aside'), (WALTER, 'set-aside'),
                              (NOTES_SRC, 'set-aside'), (MARRIAGE_SRC, 'set-aside'),
                              (WEDDING_EVENT, 'set-aside')}, set(entries))
        self.assertFalse(_lib.pending_rebuild_path(
            self.a.root, 'site-cccc3333dddd4444').exists())
        self.assertIn('fha site --full', out)

    def test_no_site_built_means_no_log(self) -> None:
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(_lib.pending_rebuild_logs(self.a.root, 'site'), [])


class ObsidianLinkTests(_Base):
    """With links: obsidian a link names the record's file; it becomes the
    plain name the same way."""

    def test_a_file_name_link_becomes_the_plain_name(self) -> None:
        self.a.write('fha.yaml', self.a.config_text + 'links: obsidian\n')
        self.a.write('places/fairview_l-7c1a9f4e22.md', (
            '# Fairview\n\n## Description\nA river town.\n'
            f'An online tree puts [[pryor__edwin_{EDWIN}|Edwin Pryor]] here in 1900.\n'))
        self.a.reindex()
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('An online tree puts Edwin Pryor here in 1900.',
                      self.a.read('places/fairview_l-7c1a9f4e22.md'))


class JsonTests(_Base):

    def test_json_says_applied_and_names_the_manifest(self) -> None:
        import json
        code, out, err = self.a.cli('--group-of', EDWIN, '--reason', REASON, '--apply', '--json')
        self.assertEqual(code, EXIT_CLEAN, err)
        data = json.loads(out)['data']
        self.assertEqual(data['status'], 'applied')
        self.assertTrue(data['manifest'].endswith('_pryor/MANIFEST.md'))


if __name__ == '__main__':
    unittest.main()
