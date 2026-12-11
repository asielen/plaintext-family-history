"""
test_note_verbs.py - the small verbs that write a note or a section, so no skill
hand-edits these files (issue #746, 5e-3b).

  fha site home            the words at the top of the home page (`notes/home.md`)
  fha person aka           other names, with the `aliases:` mirror kept in step
  fha story ...            narratives under notes/narratives/
  fha person edit --section questions    the Open Questions section
  fha confirm discovery --edit / --remove

Each verb changes only what it names: every other byte of the file stays.
Fixtures only: temp trees, never a real archive.
Run: py -3.14 -m pytest tests/test_note_verbs.py -q -n 1
"""

import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import person
import site_home
from _lib import parse_frontmatter_strict, shell_quote, EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS

THOMAS = 'p-aaaaaaaaaa'


def _run(func, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = func(*a, **kw)
    return code, out.getvalue(), err.getvalue()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / 'arc'
        (self.root / 'notes').mkdir(parents=True)
        (self.root / 'people').mkdir()
        (self.root / 'fha.yaml').write_text('root_person: p-aaaaaaaaaa\n', encoding='utf-8')

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def read(self, path: Path) -> bytes:
        return path.read_bytes()


# ── site home ────────────────────────────────────────────────────────────────

class SiteHomeTests(_Base):
    def home_args(self, **kw):
        base = dict(step='home', words=[], home_text=None, home_file=None, home_show=False,
                    dry_run=False, root=str(self.root))
        base.update(kw)
        return argparse.Namespace(**base)

    @property
    def home(self) -> Path:
        return self.root / 'notes' / 'home.md'

    def test_text_writes_the_file_and_prints_undo(self) -> None:
        self.home.write_bytes(b'Old welcome.\n')
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_text='New welcome.'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'New welcome.\n')
        self.assertIn('-Old welcome.', out)
        self.assertIn('+New welcome.', out)
        self.assertIn('To undo: fha site home --text ' + shell_quote('Old welcome.'), out)

    def test_dry_run_writes_nothing(self) -> None:
        self.home.write_bytes(b'Old welcome.\n')
        code, out, _ = _run(site_home.cmd_home,
                            self.home_args(home_text='New welcome.', dry_run=True))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'Old welcome.\n')
        self.assertIn('[dry-run]', out)

    def test_crlf_file_keeps_its_line_endings(self) -> None:
        self.home.write_bytes(b'Line one.\r\nLine two.\r\n')
        _run(site_home.cmd_home, self.home_args(home_text='Line one.\nLine three.'))
        self.assertEqual(self.read(self.home), b'Line one.\r\nLine three.\r\n')

    def test_file_option_reads_the_words_from_a_file(self) -> None:
        src = self.root / 'words.txt'
        src.write_bytes('Welcome to the Hartleys.\nCome in.\n'.encode('utf-8'))
        code, _, _ = _run(site_home.cmd_home, self.home_args(home_file=str(src)))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'Welcome to the Hartleys.\nCome in.\n')

    def test_empty_text_is_refused_and_the_file_is_untouched(self) -> None:
        self.home.write_bytes(b'Keep me.\n')
        code, _, err = _run(site_home.cmd_home, self.home_args(home_text='   '))
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('empty', err)
        self.assertEqual(self.read(self.home), b'Keep me.\n')

    def test_same_words_say_no_change(self) -> None:
        self.home.write_bytes(b'Same.\n')
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_text='Same.'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('no change', out)

    def test_show_prints_the_file_and_handles_a_missing_one(self) -> None:
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_show=True))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('does not exist yet', out)
        self.home.write_bytes(b'Hello.\n')
        code, out, _ = _run(site_home.cmd_home, self.home_args(home_show=True))
        self.assertEqual(out, 'Hello.\n')

    def test_exactly_one_of_text_file_show(self) -> None:
        code, _, err = _run(site_home.cmd_home, self.home_args())
        self.assertEqual(code, EXIT_ERRORS)
        code, _, err = _run(site_home.cmd_home,
                            self.home_args(home_text='x', home_show=True))
        self.assertEqual(code, EXIT_ERRORS)
        self.assertFalse(self.home.exists())

    def test_a_link_to_a_moved_section_is_warned_about(self) -> None:
        code, out, _ = _run(site_home.cmd_home,
                            self.home_args(home_text='See the [family tree](#tree).'))
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('Warning:', out)
        self.assertIn('#tree', out)
        self.assertTrue(self.home.exists())

    def test_serve_uses_the_same_writer(self) -> None:
        import serve
        import inspect
        src = inspect.getsource(serve._verb_home_edit)
        self.assertIn('site_home.edit_home', src)

    def test_the_command_line_reads_through_fha(self) -> None:
        import fha
        self.home.write_bytes(b'Old.\n')
        argv = ['site', 'home', '--text', 'Via fha.', '--root', str(self.root)]
        code, _, _ = _run(fha.main, argv)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertEqual(self.read(self.home), b'Via fha.\n')


# ── person aka ───────────────────────────────────────────────────────────────

BODY = (
    '\n'
    '# Thomas Hartley\n'
    '\n'
    '## Biography\n'
    'Uncited context prose.\n'
    '\n'
    '## Research Notes\n'
    'A note.\n'
    '\n'
    '## Friends & Family\n'
    'None yet.\n')


def _person(pid, name, extra='', aliases=None, nl='\n'):
    al = aliases if aliases is not None else [pid, name]
    head = (
        '---\n'
        f'id: {pid}\n'
        f'aliases: [{", ".join(al)}]\n'
        f'name: {name}\n'
        f'{extra}'
        'sex: M\n'
        'living: false\n'
        'created: 2026-01-01\n'
        'tier: curated\n'
        '---\n')
    return (head + BODY).replace('\n', nl)


class _PersonBase(_Base):
    extra = ''
    aliases = None
    nl = '\n'

    def setUp(self) -> None:
        super().setUp()
        self.path = self.root / 'people' / f'hartley__thomas_{THOMAS}.md'
        self.path.write_bytes(_person(THOMAS, 'Thomas Hartley', self.extra,
                                      self.aliases, self.nl).encode('utf-8'))

    def text(self) -> str:
        return self.path.read_bytes().decode('utf-8')

    def meta(self) -> dict:
        return parse_frontmatter_strict(self.text())

    def said(self, result) -> str:
        return '\n'.join(m.text for m in result.messages)


class PersonAkaTests(_PersonBase):
    extra = 'also_known_as: [Ned]   # his friends\n'
    aliases = ['p-aaaaaaaaaa', 'Thomas Hartley', 'Ned']

    def test_add_writes_the_field_and_the_alias_in_one_write(self) -> None:
        before = self.text()
        result = person.run_person_aka(self.root, THOMAS, add=['Tom'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(result.data['status'], 'ok')
        meta = self.meta()
        self.assertEqual(meta['also_known_as'], ['Ned', 'Tom'])
        self.assertEqual(meta['aliases'], ['p-aaaaaaaaaa', 'Thomas Hartley', 'Ned', 'Tom'])
        self.assertIn('also_known_as: [Ned, Tom]   # his friends', self.text())
        # Only those two lines changed; the body is byte for byte.
        self.assertEqual(before.split('---\n', 2)[2], self.text().split('---\n', 2)[2])
        self.assertEqual(len(before.split('\n')), len(self.text().split('\n')))

    def test_undo_command_reverses_it(self) -> None:
        before = self.text()
        result = person.run_person_aka(self.root, THOMAS, add=['Tom'])
        undo = [m.text for m in result.messages if m.text.startswith('To undo:')]
        self.assertEqual(len(undo), 1)
        self.assertIn(f'person aka {THOMAS} --field also_known_as --remove Tom', undo[0])
        person.run_person_aka(self.root, THOMAS, remove=['Tom'])
        self.assertEqual(self.text(), before)

    def test_dry_run_changes_nothing_and_shows_the_lines(self) -> None:
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, add=['Tom'], dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIn('+also_known_as: [Ned, Tom]', self.said(result))
        self.assertEqual(result.changed, [])

    def test_name_that_needs_quoting_still_reads_back(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, add=['Hartley, Tom', 'Lot #4'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.meta()['also_known_as'], ['Ned', 'Hartley, Tom', 'Lot #4'])
        self.assertIn('Hartley, Tom', self.meta()['aliases'])

    def test_remove_takes_the_name_out_of_aliases_too(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, remove=['ned'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        meta = self.meta()
        self.assertNotIn('also_known_as', meta)
        self.assertEqual(meta['aliases'], ['p-aaaaaaaaaa', 'Thomas Hartley'])

    def test_remove_keeps_the_alias_when_another_field_still_carries_it(self) -> None:
        person.run_person_aka(self.root, THOMAS, add=['Ned'], field='name_variants')
        person.run_person_aka(self.root, THOMAS, remove=['Ned'])
        self.assertIn('Ned', self.meta()['aliases'])
        self.assertEqual(self.meta()['name_variants'], ['Ned'])

    def test_private_name_is_never_mirrored_into_aliases(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, add=['Tommy Boy'], private=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        meta = self.meta()
        self.assertEqual(meta['also_known_as'],
                         ['Ned', {'value': 'Tommy Boy', 'restricted': True}])
        self.assertNotIn('Tommy Boy', meta['aliases'])
        self.assertIn('{value: "Tommy Boy", restricted: true}'.replace('"', ''), self.text())

    def test_a_plain_name_made_private_leaves_aliases(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, add=['Ned'], private=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        meta = self.meta()
        self.assertEqual(meta['also_known_as'], [{'value': 'Ned', 'restricted': True}])
        self.assertNotIn('Ned', meta['aliases'])

    def test_a_private_name_is_never_made_public(self) -> None:
        person.run_person_aka(self.root, THOMAS, add=['Tommy Boy'], private=True)
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, add=['Tommy Boy'])
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('never makes a private name public', self.said(result))
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_name_already_there_is_said_not_added_twice(self) -> None:
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, add=['NED'])
        self.assertEqual(result.data['status'], 'already')
        self.assertEqual(self.path.read_bytes(), before)

    def test_his_own_name_is_not_added_as_another(self) -> None:
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, add=['Thomas Hartley'])
        self.assertEqual(result.data['status'], 'already')
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_scalar_field_holds_one_name(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, add=['Thomas Hart'],
                                       field='name_at_birth')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.meta()['name_at_birth'], 'Thomas Hart')
        self.assertIn('Thomas Hart', self.meta()['aliases'])
        self.assertIn('name_at_birth: Thomas Hart\n', self.text())
        before = self.path.read_bytes()
        again = person.run_person_aka(self.root, THOMAS, add=['Tom Hart'],
                                      field='name_at_birth')
        self.assertEqual(again.exit_code, EXIT_FAILURE)
        self.assertIn('holds one name', self.said(again))
        self.assertEqual(self.path.read_bytes(), before)

    def test_remove_of_a_name_that_is_not_there_warns_and_points_at_the_field(self) -> None:
        person.run_person_aka(self.root, THOMAS, add=['Tom'], field='name_variants')
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, remove=['Tom'])
        self.assertIn('--field name_variants', self.said(result))
        self.assertEqual(self.path.read_bytes(), before)

    def test_list_shows_every_name_field_and_the_aliases(self) -> None:
        person.run_person_aka(self.root, THOMAS, add=['Secret'], field='name_variants',
                              private=True)
        result = person.run_person_aka(self.root, THOMAS, list_only=True)
        said = self.said(result)
        self.assertIn('also_known_as: Ned', said)
        self.assertIn('name_variants: Secret (private)', said)
        self.assertIn('aliases (links that find this person)', said)

    def test_a_bad_field_and_a_lone_private_are_refused(self) -> None:
        before = self.path.read_bytes()
        self.assertEqual(person.run_person_aka(
            self.root, THOMAS, add=['X'], field='nickname').exit_code, EXIT_FAILURE)
        self.assertEqual(person.run_person_aka(
            self.root, THOMAS, remove=['Ned'], private=True).exit_code, EXIT_FAILURE)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unknown_person_is_a_warning_and_writes_nothing(self) -> None:
        result = person.run_person_aka(self.root, 'p-zzzzzzzzzz', add=['X'])
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)

    def test_an_entry_it_cannot_read_stops_the_write(self) -> None:
        self.path.write_bytes(_person(
            THOMAS, 'Thomas Hartley', 'also_known_as: [{value: Ned, extra: 1}]\n').encode('utf-8'))
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, add=['Tom'])
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(self.path.read_bytes(), before)


class PersonAkaFormTests(_PersonBase):
    def test_a_new_field_lands_where_the_spec_orders_it(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, add=['Ned'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        lines = self.text().split('\n')
        self.assertLess(lines.index('name: Thomas Hartley'), lines.index('also_known_as: [Ned]'))
        self.assertLess(lines.index('also_known_as: [Ned]'), lines.index('sex: M'))

    def test_a_block_list_keeps_his_lines_and_comments(self) -> None:
        self.path.write_bytes(_person(
            THOMAS, 'Thomas Hartley',
            'also_known_as:\n  - Ned   # the family\n  # a note\n  - "Tom"\n',
            aliases=['p-aaaaaaaaaa', 'Thomas Hartley', 'Ned', 'Tom']).encode('utf-8'))
        result = person.run_person_aka(self.root, THOMAS, add=['Teddy'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        text = self.text()
        self.assertIn('  - Ned   # the family\n  # a note\n  - "Tom"\n  - Teddy\n', text)
        result = person.run_person_aka(self.root, THOMAS, remove=['Tom'])
        self.assertIn('  - Ned   # the family\n  # a note\n  - Teddy\n', self.text())
        self.assertEqual(self.meta()['also_known_as'], ['Ned', 'Teddy'])

    def test_crlf_file_keeps_its_line_endings(self) -> None:
        self.nl = '\r\n'
        self.path.write_bytes(_person(THOMAS, 'Thomas Hartley', nl='\r\n').encode('utf-8'))
        result = person.run_person_aka(self.root, THOMAS, add=['Ned'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        raw = self.path.read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))
        self.assertIn(b'also_known_as: [Ned]\r\n', raw)

    def test_a_record_without_an_aliases_list_is_written_without_one(self) -> None:
        text = _person(THOMAS, 'Thomas Hartley').replace(
            'aliases: [p-aaaaaaaaaa, Thomas Hartley]\n', '')
        self.path.write_bytes(text.encode('utf-8'))
        result = person.run_person_aka(self.root, THOMAS, add=['Ned'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertNotIn('aliases', self.meta())
        self.assertEqual(self.meta()['also_known_as'], ['Ned'])

    def test_the_command_line_reads_through_fha(self) -> None:
        import fha
        code, out, _ = _run(fha.main, ['person', 'aka', THOMAS, '--add', 'Ned',
                                       '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertEqual(self.meta()['also_known_as'], ['Ned'])
        code, out, _ = _run(fha.main, ['person', 'aka', THOMAS, '--list',
                                       '--root', str(self.root)])
        self.assertIn('also_known_as: Ned', out)


# ── the skills use the verbs ─────────────────────────────────────────────────

SKILLS = ROOT / '.claude' / 'skills'


def _skill(name):
    return (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')


class SkillsUseTheVerbsTests(unittest.TestCase):
    def test_reconcile_site_edits_writes_home_with_the_verb(self) -> None:
        text = _skill('reconcile-site-edits')
        self.assertIn('fha site home --file', text)
        self.assertIn('fha site home --show', text)

    def test_no_skill_tells_the_agent_to_edit_home_md_by_hand(self) -> None:
        import re
        for path in SKILLS.glob('*/SKILL.md'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?i)(edit|rewrite|overwrite) `?notes/home\.md`? by hand',
                                path.name)


if __name__ == '__main__':
    unittest.main()
