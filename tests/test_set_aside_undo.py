"""
test_set_aside_undo.py - `fha set-aside --undo FOLDER` and `--list`
(TOOLING §3g, SPEC §9).

What the owner gets: a branch he set aside comes back with one command.
`fha set-aside --list` shows each set-aside folder, when and why, who went
and how many records, and the command that puts it back. That command shows
the plan first; with --apply the Pryors' records and document files go back
to their places, every line the set-aside changed in a record that stays
(the census page's people, its claims, the picnic's lists, the links in his
notes) reads as it did, and the folder is removed. The archive is then as it
was, byte for byte, apart from the generated view a refresh makes again. A
line he changed since is never overwritten: it is left as he has it, the
lines as they were kept beside it for him to copy back. An undo is refused
when a record's old place is taken again. A failure, Ctrl+C or a power cut
part way leaves it set aside as it was (`--resume-undo`), never half back.

The archive is test_set_aside_apply.py's Pryor example (example-archive
names), set aside with --apply first.

Run: py -3.14 -m pytest tests/test_set_aside_undo.py -q
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import lint  # noqa: E402
import set_aside  # noqa: E402
from _lib import EXIT_CLEAN, load_fha_yaml  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'set_aside_apply_fixture', ROOT / 'tests' / 'test_set_aside_apply.py')
apply_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_fixture)

EDWIN, NORA, WALTER = apply_fixture.EDWIN, apply_fixture.NORA, apply_fixture.WALTER
CALVIN = apply_fixture.CALVIN
NOTES_SRC, MARRIAGE_SRC = apply_fixture.NOTES_SRC, apply_fixture.MARRIAGE_SRC
C_CENSUS_SHARED = apply_fixture.C_CENSUS_SHARED
C_CENSUS_PRYORS = apply_fixture.C_CENSUS_PRYORS
C_CENSUS_NEIGHBOR = apply_fixture.C_CENSUS_NEIGHBOR
CENSUS, PICNIC = apply_fixture.CENSUS, apply_fixture.PICNIC
NOTES_PDF, MARRIAGE_JPG = apply_fixture.NOTES_PDF, apply_fixture.MARRIAGE_JPG
REASON = apply_fixture.REASON
VIEW = f'people/stubs/pryor__edwin_view_timeline_{EDWIN}.md'
NORA_FILE = f'people/stubs/pryor__nora_{NORA}.md'


class _Archive(apply_fixture._Archive):
    def undo(self, *argv: str) -> tuple[int, str, str]:
        return self.cli('--undo', self.name, *argv)

    def kept(self) -> dict[str, str]:
        """The tree, less the caches and the generated view an undo does
        not make again (`fha views refresh` does)."""
        return {rel: h for rel, h in self.records_hash().items() if rel != VIEW}


class _Base(unittest.TestCase):
    """Set aside with --apply, then the undo is the test's."""

    argv: tuple[str, ...] = ()

    def setUp(self) -> None:
        self.a = _Archive()
        self.addCleanup(self.a.close)
        self.prepare()
        self.original = self.a.kept()
        code, self.apply_out, err = self.a.apply(*self.argv)
        self.assertEqual(code, EXIT_CLEAN, err)
        self.a.name = self.a.folder().name
        self.set_aside = self.a.records_hash()

    def prepare(self) -> None:
        """Changes to the archive before it is set aside."""


class RoundTripTests(_Base):
    """The proposal's example, set aside and put back."""

    def test_the_command_apply_prints_puts_it_all_back_byte_for_byte(self) -> None:
        self.assertIn(f'set-aside --undo {self.a.name}', self.apply_out)
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.kept(), self.original)
        self.assertFalse((self.a.root / 'set-aside').exists())
        self.assertFalse((self.a.root / 'documents' / '_set-aside').exists())
        self.assertIn(f'Done. set-aside/{self.a.name}/ and its documents folder are removed.',
                      out)
        self.assertIn('The search index is up to date with this change.', out)

    def test_the_plan_comes_first_and_writes_nothing(self) -> None:
        code, out, err = self.a.undo()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.records_hash(), self.set_aside)
        self.assertIn(f'Plan (nothing is written yet). Putting back set-aside/{self.a.name}/',
                      out)
        self.assertIn(f'-> people/stubs/pryor__edwin_{EDWIN}.md', out)
        self.assertIn(f'-> {NOTES_PDF}', out)
        self.assertIn(f'{CENSUS} line 6', out)
        self.assertIn(f'{C_CENSUS_PRYORS} in {CENSUS}', out)
        self.assertIn(f'views refresh --around {EDWIN} --degrees 0', out)
        self.assertIn('Run the same command with --apply to do it. Nothing was written.', out)

    def test_the_folder_may_be_named_as_list_shows_it(self) -> None:
        for given in (f'set-aside/{self.a.name}/', f'set-aside\\{self.a.name}'):
            with self.subTest(given=given):
                code, _out, err = self.a.cli('--undo', given)
                self.assertEqual(code, EXIT_CLEAN, err)

    def test_the_index_and_lint_see_them_again(self) -> None:
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        conn = sqlite3.connect(self.a.root / '.cache' / 'index.sqlite')
        self.addCleanup(conn.close)
        people = {r[0] for r in conn.execute('SELECT id FROM persons')}
        self.assertLessEqual({EDWIN, NORA, WALTER, CALVIN}, people)
        on_census = {r[0] for r in conn.execute(
            'SELECT person_id FROM claim_persons WHERE claim_id = ?', (C_CENSUS_SHARED,))}
        self.assertEqual(on_census, {CALVIN, NORA})
        self.assertEqual(_lib.read_set_aside(self.a.root), {})
        findings, _registry = lint._run_lint_core(self.a.root, load_fha_yaml(self.a.root))
        self.assertFalse(any(f.code in ('W217', 'E022', 'E004', 'E005') for f in findings))

    def test_each_built_site_folder_is_told_their_pages_come_back(self) -> None:
        builds = self.a.root / '.cache' / 'site-builds'
        builds.mkdir(parents=True, exist_ok=True)
        (builds / 'journal-aaaa1111bbbb2222.jsonl').write_text(
            '{"mode": "standalone", "t": "head"}\n', encoding='utf-8')
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        _header, entries = _lib.pending_rebuild_read(
            _lib.pending_rebuild_path(self.a.root, 'site-aaaa1111bbbb2222'))
        self.assertLessEqual({(EDWIN, 'put-back'), (NOTES_SRC, 'put-back'),
                              (C_CENSUS_PRYORS, 'put-back')}, set(entries))
        self.assertIn('fha site --full', out)

    def test_json_says_undone(self) -> None:
        code, out, err = self.a.undo('--apply', '--json')
        self.assertEqual(code, EXIT_CLEAN, err)
        data = json.loads(out)['data']
        self.assertEqual(data['status'], 'undone')
        self.assertFalse(data['kept'])
        self.assertEqual(data['hand'], [])

    def test_it_can_be_set_aside_again_afterwards(self) -> None:
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.folder().name, self.a.name)


class EdwinAloneRoundTripTests(_Base):
    """Only Edwin set aside: claims that kept their place without him, the
    marriage that left whole, Walter's claim that kept his mother."""

    argv = (EDWIN,)

    def test_put_back_byte_for_byte(self) -> None:
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.kept(), self.original)


class CrlfRoundTripTests(_Base):
    """A census saved with Windows line endings comes back with them."""

    def prepare(self) -> None:
        path = self.a.root / CENSUS
        path.write_bytes(path.read_bytes().replace(b'\n', b'\r\n'))
        self.a.reindex()

    def test_put_back_byte_for_byte(self) -> None:
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.kept(), self.original)


class HandEditTests(_Base):
    """He edited records that stay after the set-aside: a line the
    set-aside left is never overwritten; everything else comes back."""

    def setUp(self) -> None:
        super().setUp()
        census = self.a.read(CENSUS)
        self.his_line = f'    household_member: [{CALVIN}]  # checked the page again'
        self.assertIn(f'    household_member: [{CALVIN}]\n', census)
        self.a.write(CENSUS, census.replace(f'    household_member: [{CALVIN}]',
                                            self.his_line, 1))
        # A line he added above a changed one moves it down; it still goes back.
        questions = self.a.read('notes/questions.md')
        self.a.write('notes/questions.md',
                     questions.replace('# Open Questions\n', '# Open Questions\nAsked Rose.\n', 1))
        self.a.reindex()
        self.code, self.out, self.err = self.a.undo('--apply')

    def test_his_line_is_kept_and_the_rest_is_back(self) -> None:
        self.assertEqual(self.code, EXIT_CLEAN, self.err)
        census = self.a.read(CENSUS)
        self.assertIn(self.his_line, census)
        # The people: list came back; the claims that left are back at the end.
        self.assertIn(f'  - "[[{EDWIN}|Edwin Pryor]]"\n  - "[[{NORA}|Nora Pryor]]"\n', census)
        claims = {c['id'] for c in _lib.claims_in_text(census)}
        self.assertEqual(claims, {C_CENSUS_SHARED, C_CENSUS_PRYORS, C_CENSUS_NEIGHBOR})
        self.assertIn(f'- guess: [[{NORA}|Nora Pryor]], from the census',
                      self.a.read('notes/questions.md'))
        self.assertIn('Asked Rose.', self.a.read('notes/questions.md'))
        self.assertTrue((self.a.root / NORA_FILE).is_file())
        self.assertTrue((self.a.root / NOTES_PDF).is_file())

    def test_the_folder_is_kept_with_the_lines_as_they_were(self) -> None:
        folder = self.a.root / 'set-aside' / self.a.name
        note = (folder / 'PUT-BACK-BY-HAND.md').read_text(encoding='utf-8')
        copy = folder / 'put-back-by-hand' / (CENSUS + '.txt')
        self.assertIn(f'{CENSUS} near line 20: not put back, because they were changed after '
                      'the set-aside', note)
        self.assertIn(f'Claim {C_CENSUS_PRYORS} was put back at the end of the ## Claims', note)
        text = copy.read_text(encoding='utf-8')
        self.assertIn('as it was before the set-aside', text)
        self.assertIn(f'    household_member: [{CALVIN}, {NORA}]', text)
        self.assertTrue((folder / 'MANIFEST.md').is_file())
        # Nothing else is left in it, and the documents folder is gone.
        left = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
        self.assertEqual(left, {'MANIFEST.md', 'PUT-BACK-BY-HAND.md',
                                f'put-back-by-hand/{CENSUS}.txt'})
        self.assertFalse((self.a.root / 'documents' / '_set-aside').exists())
        self.assertIn(f'{CENSUS} near line 20: changed since the set-aside', self.out)
        self.assertIn('is kept, with PUT-BACK-BY-HAND.md', self.out)

    def test_list_says_it_is_back_with_lines_left(self) -> None:
        code, out, err = self.a.cli('--list')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('Put back, with some lines left for you', out)
        self.assertNotIn('To put it back', out)

    def test_nothing_reads_as_set_aside_any_more(self) -> None:
        self.assertEqual(_lib.read_set_aside(self.a.root), {})


class RecordGivenItsRightTypeTests(_Base):
    """The census page the Pryors were taken off turned out to be a directory
    page, and `fha source set --type` moved its record to that folder."""

    def test_its_lines_and_claims_come_back_where_it_is_now(self) -> None:
        now = CENSUS.replace('sources/census/', 'sources/book/')
        text = self.a.read(CENSUS)
        self.a.write(now, text)
        (self.a.root / CENSUS).unlink()
        self.a.reindex()
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertNotIn('put back by hand', out)
        self.assertIn(f'    {now} line 6\n', out)
        kept = self.a.kept()
        self.assertEqual(kept.pop(now), self.original[CENSUS])
        self.assertEqual(kept, {rel: h for rel, h in self.original.items() if rel != CENSUS})


class RefusalTests(_Base):

    def test_an_old_place_taken_again_is_refused_and_nothing_moves(self) -> None:
        self.a.write(NORA_FILE, '---\nid: p-zz00000001\nname: Someone else\n---\n')
        before = self.a.records_hash()
        for argv in ((), ('--apply',)):
            with self.subTest(argv=argv):
                code, _out, err = self.a.undo(*argv)
                self.assertNotEqual(code, EXIT_CLEAN)
                self.assertIn(f'Not put back: this place is taken again, so the set-aside copy '
                              f'cannot go back to it: {NORA_FILE}', err)
                self.assertIn('Nothing was written.', err)
                self.assertEqual(self.a.records_hash(), before)

    def test_a_record_back_under_another_name_is_refused(self) -> None:
        moved = self.a.folder() / NORA_FILE
        self.a.write(f'people/stubs/nora_pryor_by_hand_{NORA}.md', moved.read_text('utf-8'))
        before = self.a.records_hash()
        code, _out, err = self.a.undo('--apply')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('is in the archive again under another file name', err)
        self.assertEqual(self.a.records_hash(), before)

    def test_an_unknown_folder_names_the_ones_there(self) -> None:
        code, _out, err = self.a.cli('--undo', '2020-01-01_cole')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn(f"There is no set-aside folder called '2020-01-01_cole'. The set-aside "
                      f'folders are: {self.a.name}.', err)

    def test_undo_stands_alone(self) -> None:
        code, _out, err = self.a.cli('--undo', self.a.name, EDWIN)
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('--undo FOLDER and --list each stand alone', err)


class RollbackTests(_Base):
    """A failure part way, or Ctrl+C, leaves it set aside as it was."""

    def fail_on(self, name: str, n: int, exc: BaseException):
        real = getattr(set_aside, name)
        calls = {'n': 0}

        def broken(*args, **kw):
            calls['n'] += 1
            if calls['n'] == n:
                raise exc
            return real(*args, **kw)
        return mock.patch.object(set_aside, name, broken)

    def test_a_move_that_fails_leaves_it_set_aside(self) -> None:
        with self.fail_on('_rename', 4, OSError('the file is held open')):
            code, _out, err = self.a.undo('--apply')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('The undo failed (the file is held open), and everything was put back',
                      err)
        self.assertEqual(self.a.records_hash(), self.set_aside)

    def test_ctrl_c_leaves_it_set_aside_and_says_so(self) -> None:
        with self.fail_on('_write', 2, KeyboardInterrupt()):
            code, out, err = self.a.undo('--apply')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertEqual(err.strip(), 'ERROR: The undo was stopped (Ctrl+C), and everything '
                                      'was put back as it was. Nothing changed.')
        self.assertNotIn('Traceback', out + err)
        self.assertEqual(self.a.records_hash(), self.set_aside)


# An undo killed outright at the n-th call of a write seam (a power cut).
_KILL_SCRIPT = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import set_aside
from _lib import load_fha_yaml
seam, n, root, name = sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]), sys.argv[5]
real = getattr(set_aside, seam)
calls = [0]
def killed(*args, **kw):
    calls[0] += 1
    if calls[0] == n:
        os._exit(9)
    return real(*args, **kw)
setattr(set_aside, seam, killed)
set_aside.run_undo(root, load_fha_yaml(root), name, apply=True)
os._exit(0)
"""


class KilledUndoTests(_Base):
    """An undo cut off with no chance to put anything back leaves its
    journal: every run refuses, naming it, until --resume-undo leaves the
    branch set aside as it was; then the undo runs again from the start."""

    def kill_at(self, seam: str, n: int) -> None:
        done = subprocess.run(
            [sys.executable, '-c', _KILL_SCRIPT, str(ROOT / 'tools'), seam, str(n),
             str(self.a.root), self.a.name], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 9, done.stderr)

    def check_kill(self, seam: str, n: int) -> None:
        self.kill_at(seam, n)
        journal = self.a.folder() / 'UNFINISHED.json'
        self.assertEqual(json.loads(journal.read_text(encoding='utf-8'))['kind'], 'undo')
        for argv in (('--list',), ('--undo', self.a.name), ('--undo', self.a.name, '--apply')):
            code, _out, err = self.a.cli(*argv)
            self.assertNotEqual(code, EXIT_CLEAN, argv)
            self.assertIn(f'Putting back set-aside/{self.a.name}/ was cut off before it '
                          'finished', err)
            self.assertIn('fha set-aside --resume-undo', err)
        findings, _registry = lint._run_lint_core(self.a.root, load_fha_yaml(self.a.root))
        e022 = [f for f in findings if f.code == 'E022']
        self.assertEqual(len(e022), 1)
        self.assertIn('Putting back', e022[0].message)
        code, out, err = self.a.cli('--resume-undo')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('Left set aside as it was before the undo started', out)
        self.assertEqual(self.a.records_hash(), self.set_aside)
        # And the undo then runs as if nothing had happened.
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(self.a.kept(), self.original)

    def test_killed_at_the_first_edit(self) -> None:
        self.check_kill('_write', 1)

    def test_killed_part_way_through_the_edits(self) -> None:
        self.check_kill('_write', 3)

    def test_killed_part_way_through_the_moves(self) -> None:
        self.check_kill('_rename', 4)


class ListTests(unittest.TestCase):

    def setUp(self) -> None:
        self.a = _Archive()
        self.addCleanup(self.a.close)

    def test_nothing_set_aside(self) -> None:
        code, out, err = self.a.cli('--list')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertEqual(out.strip(), 'Nothing is set aside in this archive.')

    def test_each_folder_with_when_why_who_how_many_and_its_undo(self) -> None:
        code, _out, err = self.a.apply()
        self.assertEqual(code, EXIT_CLEAN, err)
        name = self.a.folder().name
        when = _lib.humanize_edtf(name[:10])
        code, out, err = self.a.cli('--list')
        self.assertEqual(code, EXIT_CLEAN, err)
        launcher = _lib.fha_launcher()
        self.assertEqual(out.strip().split('\n'), [
            'Set aside (1):',
            f'  set-aside/{name}/, {when}',
            f'    Why: {REASON}',
            '    Who: Edwin Pryor, Nora Pryor, Walter Pryor',
            '    6 records: 3 people, 2 sources, 1 event',
            f'    To put it back: {launcher} set-aside --undo {name}',
        ])
        code, out, err = self.a.cli('--list', '--json')
        self.assertEqual(code, EXIT_CLEAN, err)
        folders = json.loads(out)['data']['folders']
        self.assertEqual([(f['name'], f['records'], f['counts']) for f in folders],
                         [(name, 6, {'people': 3, 'sources': 2, 'events': 1})])

    def test_a_folder_with_no_manifest_is_listed_to_put_back_by_hand(self) -> None:
        self.a.write('set-aside/2026-01-02_cole/people/stubs/x.md', 'x\n')
        code, out, err = self.a.cli('--list')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('set-aside/2026-01-02_cole/, 2 January 2026', out)
        self.assertIn('It has no MANIFEST.md saying why or what went', out)
        code, _out, err = self.a.cli('--undo', '2026-01-02_cole')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('has no MANIFEST.md, so the tool cannot put it back', err)


HARTLEY_CENSUS = 'sources/census/1880-census-fairview-hartley_s-4f5f215e60.md'


def _claims_of(text: str) -> list[dict]:
    return [c for c in _lib.claims_in_text(text) or [] if isinstance(c, dict)]


def _manifest_claim_text(a: _Archive, cid: str) -> str:
    return next(c['text'] for c in a.manifest_data()['claims'] if c['id'] == cid)


class EditedClaimTests(_Base):
    """He corrected a claim that stayed after the set-aside. The undo never
    gives his words to another claim or puts the old ones back."""

    def test_his_edit_stays_on_his_claim(self) -> None:
        census = self.a.read(CENSUS)
        self.assertEqual(census.count('  information: primary'), 1)
        census = census.replace('  information: primary', '  information: secondary', 1)
        census = census.replace('  notes: x.', '  notes: Checked the page again.', 1)
        self.a.write(CENSUS, census)
        self.a.reindex()
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        claims = {c['id']: c for c in _claims_of(self.a.read(CENSUS))}
        self.assertEqual(claims[C_CENSUS_SHARED]['information'], 'secondary')
        self.assertEqual(claims[C_CENSUS_SHARED]['notes'], 'Checked the page again.')
        # The claims that left come back as they were, word for word.
        for cid in (C_CENSUS_PRYORS, C_CENSUS_NEIGHBOR):
            self.assertEqual(claims[cid]['information'], 'primary', cid)
            self.assertEqual(claims[cid]['notes'], 'x.', cid)
        self.assertIn(f'{CENSUS} near line 20', out)
        self.assertTrue((self.a.folder() / 'PUT-BACK-BY-HAND.md').is_file())


class ClaimAlreadyBackTests(_Base):
    """A claim he already pasted back by hand from the manifest is never put
    back a second time."""

    def check_once(self, rel: str) -> None:
        text = _manifest_claim_text(self.a, C_CENSUS_PRYORS)
        target = self.a.read(rel)
        at = target.rindex('```')
        self.a.write(rel, target[:at] + '\n' + text + target[at:])
        self.a.reindex()
        code, out, err = self.a.undo()
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn(f'{C_CENSUS_PRYORS} is already back', out)
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        found = [path for path in (CENSUS, HARTLEY_CENSUS)
                 for c in _claims_of(self.a.read(path)) if c.get('id') == C_CENSUS_PRYORS]
        self.assertEqual(found, [rel])
        self.assertIn(C_CENSUS_NEIGHBOR, {c['id'] for c in _claims_of(self.a.read(CENSUS))})

    def test_pasted_into_the_same_record(self) -> None:
        self.check_once(CENSUS)

    def test_pasted_into_another_record(self) -> None:
        self.check_once(HARTLEY_CENSUS)


class DocumentsDriveTests(_Base):
    """The documents drive not connected: the undo waits for it."""

    def test_refused_and_nothing_moves(self) -> None:
        (self.a.root / 'documents').rename(self.a.root / 'documents-unplugged')
        before = self.a.records_hash()
        code, _out, err = self.a.undo('--apply')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('The documents folder', err)
        self.assertIn('Nothing was written.', err)
        self.assertEqual(self.a.records_hash(), before)


@unittest.skipUnless(sys.platform == 'win32', 'junctions are a Windows thing')
class JunctionTests(_Base):
    """Tidying the folder away never follows a link out of it."""

    def test_an_empty_folder_through_a_junction_is_left(self) -> None:
        import _winapi
        import os
        import shutil
        import tempfile
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / 'inner').mkdir()
        link = self.a.folder() / 'linked'
        _winapi.CreateJunction(str(outside), str(link))
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertTrue((outside / 'inner').is_dir())
        self.assertTrue(link.exists())
        self.assertNotIn('are removed', out)
        self.assertIn('is left in place', out)


class DamagedManifestTests(_Base):

    def damage(self, old: str, new: str) -> None:
        path = self.a.folder() / 'MANIFEST.md'
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')

    def test_list_carries_on_past_a_damaged_folder(self) -> None:
        self.a.write('set-aside/2026-01-03_cole/MANIFEST.md',
                     '# Set aside\n\n```yaml\nrecords: 5\nmoves: 5\n```\n')
        code, out, err = self.a.cli('--list')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn('set-aside/2026-01-03_cole/', out)
        self.assertIn('could not be read', out)
        self.assertIn(f'set-aside --undo {self.a.name}', out)

    def test_undo_refuses_a_damaged_list_plainly(self) -> None:
        self.damage('deleted_views:\n- people/', 'deleted_views: 5\nold_views:\n- people/')
        code, out, err = self.a.undo()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertNotIn('Traceback', out + err)
        self.assertIn('cannot be read safely', err)

    def test_a_changed_line_outside_the_record_folders_is_refused(self) -> None:
        self.damage('- file: notes/questions.md', '- file: fha.yaml')
        code, _out, err = self.a.undo()
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('outside the record folders (fha.yaml)', err)

    def test_a_document_move_outside_its_folder_is_refused(self) -> None:
        census_jpg = apply_fixture.CENSUS_JPG
        self.damage(f'to: documents/_set-aside/{self.a.name}/{MARRIAGE_JPG.split("/", 1)[1]}',
                    f'to: {census_jpg}')
        before = self.a.records_hash()
        code, _out, err = self.a.undo('--apply')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn('cannot be read safely', err)
        self.assertEqual(self.a.records_hash(), before)
        self.assertTrue((self.a.root / census_jpg).is_file())


C_EDWIN_CENSUS = 'c-c190000009'


class LookAlikeClaimTests(_Base):
    """Two claims on one census page read alike once the set-aside took a
    Pryor off each. He deletes the first; its Pryor never lands on the
    other."""

    def prepare(self) -> None:
        census = self.a.read(CENSUS)
        extra = apply_fixture.plan_fixture._claim(
            C_EDWIN_CENSUS, 'residence', 'Calvin Hartley and Edwin Pryor in Fairview',
            [CALVIN, EDWIN], {'household_member': [CALVIN, EDWIN]})
        self.a.write(CENSUS, census.replace('```yaml\n', '```yaml\n' + extra + '\n', 1))
        self.a.reindex()

    def test_the_deleted_claims_person_is_never_added_to_another(self) -> None:
        census = self.a.read(CENSUS)
        start = census.index('- value: "Calvin Hartley and Edwin Pryor in Fairview"')
        end = census.index('- value: "Calvin Hartley and Nora Pryor in Fairview"')
        self.a.write(CENSUS, census[:start] + census[end:])
        self.a.reindex()
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        claims = {c['id']: c for c in _claims_of(self.a.read(CENSUS))}
        self.assertNotIn(C_EDWIN_CENSUS, claims)
        shared = claims[C_CENSUS_SHARED]
        self.assertEqual(shared['roles'], {'household_member': [CALVIN, NORA]})
        self.assertNotIn(EDWIN, ' '.join(str(p) for p in shared['persons']))
        self.assertIn(f'claim {C_EDWIN_CENSUS}', out)


class HeldFolderEmptiedTests(_Base):
    """The drive is there, but he emptied the documents' set-aside folder by
    hand: the records still come back, and the missing files are named."""

    def test_records_come_back_and_the_files_are_named(self) -> None:
        import shutil
        shutil.rmtree(self.a.root / 'documents' / '_set-aside')
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertTrue((self.a.root / NORA_FILE).is_file())
        said = (f'Not found in documents/_set-aside/{self.a.name}/ or at its old place, so '
                f'nothing moved back: {NOTES_PDF}')
        self.assertIn(said, out)
        note = (self.a.folder() / 'PUT-BACK-BY-HAND.md').read_text(encoding='utf-8')
        self.assertIn(said, note)


class LeftInPlaceWordingTests(unittest.TestCase):

    def test_two_folders_left_read_as_plural(self) -> None:
        import contextlib
        import io
        data = {'status': 'undone', 'folder': 'set-aside/2026-12-14_pryor', 'date': '',
                'reason': '', 'moves': [], 'already_back': [], 'lines_back': [],
                'claims_back': [], 'hand': [], 'notes': [], 'views_people': [],
                'kept': False, 'left_in_place': ['set-aside/2026-12-14_pryor',
                                                 'documents/_set-aside/2026-12-14_pryor']}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            set_aside._print_undo(data)
        self.assertIn('documents/_set-aside/2026-12-14_pryor/ are left in place', out.getvalue())
        self.assertIn('delete them when you are sure', out.getvalue())


class HeadingEditedTests(_Base):
    """He fixed or renamed a heading above a link the set-aside made plain:
    the link still goes back."""

    def test_links_under_changed_headings_come_back(self) -> None:
        place = 'places/fairview_l-7c1a9f4e22.md'
        self.a.write(place, self.a.read(place).replace(
            '## Description\n', '## About the town\n### Overview\n', 1))
        questions = 'notes/questions.md'
        self.a.write(questions, self.a.read(questions).replace(
            "## Q: Who was Calvin's neighbor?", "## Q: Who was Calvin's next-door neighbor?", 1))
        calvin = apply_fixture.CALVIN_FILE
        self.a.write(calvin, self.a.read(calvin).replace('## Biography\n', '## Life\n', 1))
        self.a.reindex()
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn(f'[[{EDWIN}|Edwin Pryor]] here in 1900', self.a.read(place))
        self.assertIn(f'- guess: [[{NORA}|Nora Pryor]], from the census', self.a.read(questions))
        self.assertIn(f'His neighbor [[{NORA}]] kept bees.', self.a.read(calvin))
        self.assertNotIn('by hand', out)
        self.assertFalse((self.a.root / 'set-aside').exists())


class ClaimCopiedFromASourceSetAsideTests(_Base):
    """He copied a claim out of a record set aside into one that stays. The
    record cannot come back with it: one id in two records."""

    def test_refused_naming_the_id_and_both_files(self) -> None:
        cid = apply_fixture.C_WALTER_CHILD
        copied = apply_fixture.plan_fixture._claim(
            cid, 'note', 'Copied by hand', [CALVIN], {'subject': [CALVIN]})
        target = self.a.read(HARTLEY_CENSUS)
        at = target.rindex('```')
        self.a.write(HARTLEY_CENSUS, target[:at] + '\n' + copied + target[at:])
        self.a.reindex()
        before = self.a.records_hash()
        code, _out, err = self.a.undo('--apply')
        self.assertNotEqual(code, EXIT_CLEAN)
        self.assertIn(cid, err)
        self.assertIn(HARTLEY_CENSUS, err)
        self.assertIn(f'set-aside/{self.a.name}/{apply_fixture.NOTES}', err)
        self.assertIn('Nothing was written.', err)
        self.assertEqual(self.a.records_hash(), before)


class HandFixNoteFailsTests(HandEditTests):
    """Writing the hand-fix note fails: the undo is rolled back, never left
    half done with no instructions."""

    def setUp(self) -> None:
        _Base.setUp(self)
        census = self.a.read(CENSUS)
        self.a.write(CENSUS, census.replace(f'    household_member: [{CALVIN}]',
                                            f'    household_member: [{CALVIN}]  # mine', 1))
        self.a.reindex()
        self.before = self.a.records_hash()
        real = set_aside.write_text_exact_atomic

        def failing(path, text):
            if Path(path).name == 'PUT-BACK-BY-HAND.md':
                raise OSError('disk full')
            return real(path, text)
        with mock.patch.object(set_aside, 'write_text_exact_atomic', failing):
            self.code, self.out, self.err = self.a.undo('--apply')

    def test_rolled_back_and_said(self) -> None:
        self.assertNotEqual(self.code, EXIT_CLEAN)
        self.assertIn('disk full', self.err)
        self.assertEqual(self.a.records_hash(), self.before)
        self.assertFalse((self.a.folder() / 'UNFINISHED.json').exists())
        self.assertFalse((self.a.folder() / 'put-back-by-hand').exists())

    # The parent's checks are for an undo that went through.
    test_his_line_is_kept_and_the_rest_is_back = None
    test_the_folder_is_kept_with_the_lines_as_they_were = None
    test_list_says_it_is_back_with_lines_left = None
    test_nothing_reads_as_set_aside_any_more = None


class TestedPersonRoundTripTests(_Base):
    """A DNA record that stays loses its tested_person: when that person is
    set aside, and gets it back."""

    def prepare(self) -> None:
        census = self.a.read(CENSUS)
        self.a.write(CENSUS, census.replace(
            'source_type: other\n',
            f'source_type: other\ntested_person: "[[{EDWIN}|Edwin Pryor]]"\n', 1))
        self.a.reindex()

    def test_put_back_byte_for_byte(self) -> None:
        self.assertNotIn('tested_person:', self.a.read(CENSUS))
        code, out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertNotIn('by hand', out)
        self.assertEqual(self.a.kept(), self.original)

    def test_one_he_set_since_is_his(self) -> None:
        census = self.a.read(CENSUS)
        self.a.write(CENSUS, census.replace(
            'source_type: other\n', f'source_type: other\ntested_person: {CALVIN}\n', 1))
        self.a.reindex()
        code, _out, err = self.a.undo('--apply')
        self.assertEqual(code, EXIT_CLEAN, err)
        self.assertIn(f'tested_person: {CALVIN}\n', self.a.read(CENSUS))
        self.assertNotIn(f'tested_person: "[[{EDWIN}', self.a.read(CENSUS))


if __name__ == '__main__':
    unittest.main()
