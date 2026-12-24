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

import confirm
import person
import site_home
import story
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
        self.assertIn(' site home --text ' + shell_quote('Old welcome.'), out)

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


class PersonQuestionsFenceTests(_PersonBase):
    def _body(self, research: str, family: str) -> None:
        text = _person(THOMAS, 'Thomas Hartley', '', aliases=['p-aaaaaaaaaa'])
        head = text.split('\n---\n', 1)[0] + '\n---\n'
        self.path.write_bytes((head + '\n# Thomas Hartley\n\n## Research Notes\n\n' + research
                               + '\n## Friends & Family\n\n' + family).encode('utf-8'))

    def test_a_new_questions_heading_is_refused_inside_an_open_private_fence(self) -> None:
        self._body('<!-- private -->\nA private note.\n', 'Closes here.\n<!-- /private -->\n')
        before = self.path.read_bytes()
        for first in (False, True):
            result = person.run_note(self.root, THOMAS, 'questions', '- Why?', first=first)
            self.assertNotEqual(result.exit_code, EXIT_CLEAN)
            self.assertIn('Research Notes', self.said(result))
            self.assertIn('still open', self.said(result))
            self.assertEqual(self.path.read_bytes(), before)
        result = person.run_edit(self.root, THOMAS, 'questions', text='- Why?')
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_closed_fence_above_does_not_stop_the_new_heading(self) -> None:
        self._body('<!-- private -->\nA private note.\n<!-- /private -->\n', 'Family.\n')
        result = person.run_note(self.root, THOMAS, 'questions', '- Why?')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIn('## Open Questions', self.path.read_text(encoding='utf-8'))

    def test_edit_first_refuses_a_stray_closer_like_note_does(self) -> None:
        self._body('Notes.\n', 'Family.\n')
        person.run_edit(self.root, THOMAS, 'questions', text='- One?\n<!-- /private -->')
        before = self.path.read_bytes()
        result = person.run_edit(self.root, THOMAS, 'questions', text='- Two?', first=True)
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(self.path.read_bytes(), before)


class PersonAkaAcrossFieldsTests(_PersonBase):
    extra = ('name_variants: [{value: Peggy, restricted: true}]\n'
             'also_known_as: [Peggy]\n')
    aliases = ['p-aaaaaaaaaa', 'Thomas Hartley']

    def test_removing_the_private_copy_would_publish_the_public_one_so_it_is_refused(self) -> None:
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, field='name_variants',
                                       remove=['Peggy'])
        self.assertEqual(result.exit_code, EXIT_FAILURE, self.said(result))
        self.assertIn('also_known_as', self.said(result))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn('Peggy', self.meta()['aliases'])

    def test_adding_a_public_copy_of_a_private_name_in_another_field_is_refused(self) -> None:
        self.path.write_bytes(_person(
            THOMAS, 'Thomas Hartley', 'name_variants: [{value: Peggy, restricted: true}]\n',
            aliases=['p-aaaaaaaaaa', 'Thomas Hartley']).encode('utf-8'))
        before = self.path.read_bytes()
        result = person.run_person_aka(self.root, THOMAS, add=['Peggy'])
        self.assertEqual(result.exit_code, EXIT_FAILURE, self.said(result))
        self.assertIn('private', self.said(result))
        self.assertEqual(self.path.read_bytes(), before)

    def test_removing_the_public_copy_first_then_the_private_one_is_fine(self) -> None:
        person.run_person_aka(self.root, THOMAS, remove=['Peggy'])
        result = person.run_person_aka(self.root, THOMAS, field='name_variants',
                                       remove=['Peggy'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertNotIn('Peggy', self.text())


class PersonAkaMarkerTests(_PersonBase):
    extra = 'also_known_as: [{value: Peg, restricted: by-request}]\n'
    aliases = ['p-aaaaaaaaaa', 'Thomas Hartley']

    def test_undo_of_removing_a_typed_marker_keeps_the_marker(self) -> None:
        result = person.run_person_aka(self.root, THOMAS, remove=['Peg'])
        undo = [m.text for m in result.messages if m.text.startswith('To undo:')][0]
        self.assertIn('--private by-request', undo)
        person.run_person_aka(self.root, THOMAS, add=['Peg'], private='by-request')
        self.assertEqual(self.meta()['also_known_as'],
                         [{'value': 'Peg', 'restricted': 'by-request'}])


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


# ── story ────────────────────────────────────────────────────────────────────

STORY_SLUG = 'how-the-hartleys-came'
STORY = (
    '---\n'
    'title: How the Hartleys came to Fairview   # the name\n'
    'summary: Thomas leaves New York for a railroad town.\n'
    'date: 1868/1871\n'
    'people:\n'
    '  - "[[p-aaaaaaaaaa|Thomas Hartley]]"\n'
    'created: 2026-12-03\n'
    '---\n'
    '\n'
    '# How the Hartleys came to Fairview\n'
    '\n'
    'First paragraph, cited [[s-2b3c4d5e6f]].\n'
    '\n'
    'Second paragraph, about the farm.\n'
    '\n'
    '## Later\n'
    '\n'
    'Third paragraph.\n')

DRAFT_STORY = STORY + (
    '\n'
    'An unreviewed paragraph the drafter wrote.\n'
    '<!-- AI-DRAFT: written from [[s-2b3c4d5e6f]] -->\n')


class _StoryBase(_Base):
    content = STORY
    nl = '\n'

    def setUp(self) -> None:
        super().setUp()
        folder = self.root / 'notes' / 'narratives'
        folder.mkdir(parents=True)
        self.path = folder / f'{STORY_SLUG}.md'
        self.path.write_bytes(self.content.replace('\n', self.nl).encode('utf-8'))

    def raw(self) -> bytes:
        return self.path.read_bytes()

    def text(self) -> str:
        return self.raw().decode('utf-8').replace('\r\n', '\n')

    def said(self, result) -> str:
        return '\n'.join(m.text for m in result.messages)


class StoryNewTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.folder = self.root / 'notes' / 'narratives'

    def test_new_writes_a_header_a_title_and_the_first_words_and_is_not_shared(self) -> None:
        result = story.run_story_new(self.root, title='The Move West: 1868', summary='Why they left.',
                                     author='Alex Bradford', date='1868/1871',
                                     text='They left in spring.')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self._said(result))
        path = self.folder / 'the-move-west-1868.md'
        text = path.read_text(encoding='utf-8')
        meta = parse_frontmatter_strict(text)
        self.assertEqual(meta['title'], 'The Move West: 1868')
        self.assertEqual(meta['date'], '1868/1871')
        self.assertNotIn('share', meta)
        self.assertTrue(text.endswith('# The Move West: 1868\n\nThey left in spring.\n'))
        from _lib import read_narrative
        self.assertEqual(read_narrative(path)['problems'], [])
        self.assertIn('--share', self._said(result))

    def test_new_links_people_and_refuses_a_bad_code(self) -> None:
        result = story.run_story_new(self.root, title='Kin', people=['p-aaaaaaaaaa,p-bbbbbbbbbb'])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self._said(result))
        meta = parse_frontmatter_strict((self.folder / 'kin.md').read_text(encoding='utf-8'))
        self.assertEqual(meta['people'], ['[[p-aaaaaaaaaa]]', '[[p-bbbbbbbbbb]]'])
        self.assertEqual(story.run_story_new(self.root, title='Bad', people=['nobody']).exit_code,
                         EXIT_FAILURE)

    def test_new_writes_people_in_the_archives_link_form(self) -> None:
        (self.root / 'fha.yaml').write_text(
            'root_person: p-aaaaaaaaaa\nlinks: obsidian\n', encoding='utf-8')
        (self.root / 'people' / f'hartley__thomas_{THOMAS}.md').write_bytes(
            _person(THOMAS, 'Thomas Hartley').encode('utf-8'))
        result = story.run_story_new(self.root, title='Kin', people=[THOMAS])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self._said(result))
        text = (self.folder / 'kin.md').read_text(encoding='utf-8')
        self.assertIn(f'hartley__thomas_{THOMAS}', text)

    def test_new_refuses_a_name_already_taken_and_a_bad_date(self) -> None:
        story.run_story_new(self.root, title='The Move West')
        before = (self.folder / 'the-move-west.md').read_bytes()
        again = story.run_story_new(self.root, title='The Move West', text='x')
        self.assertEqual(again.exit_code, EXIT_FAILURE)
        self.assertEqual((self.folder / 'the-move-west.md').read_bytes(), before)
        bad = story.run_story_new(self.root, title='Other', date='someday')
        self.assertEqual(bad.exit_code, EXIT_FAILURE)
        self.assertFalse((self.folder / 'other.md').exists())
        odd = story.run_story_new(self.root, title='Other', name='../escape')
        self.assertEqual(odd.exit_code, EXIT_FAILURE)

    def test_new_dry_run_writes_nothing(self) -> None:
        result = story.run_story_new(self.root, title='The Move West', dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertFalse(self.folder.exists())

    def _said(self, result) -> str:
        return '\n'.join(m.text for m in result.messages)


class StoryBodyTests(_StoryBase):
    def test_note_adds_one_paragraph_and_nothing_else_moves(self) -> None:
        before = self.text()
        result = story.run_story_note(self.root, STORY_SLUG, 'They bought the farm in 1871.')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.text(), before + '\nThey bought the farm in 1871.\n')

    def test_note_refuses_an_unclosed_private_fence(self) -> None:
        self.path.write_text(STORY + '\n<!-- private -->Half a secret.\n', encoding='utf-8',
                             newline='')
        before = self.raw()
        result = story.run_story_note(self.root, STORY_SLUG, 'More.')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(self.raw(), before)

    def test_note_refuses_while_a_mark_is_damaged(self) -> None:
        self.path.write_text(STORY + '\nProse.\n<!-- AI-DRAFT never closed\n', encoding='utf-8',
                             newline='')
        before = self.raw()
        result = story.run_story_note(self.root, STORY_SLUG, 'More.')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('damaged', self.said(result))
        self.assertEqual(self.raw(), before)

    def test_note_after_a_draft_lands_outside_it(self) -> None:
        self.path.write_bytes(DRAFT_STORY.encode('utf-8'))
        result = story.run_story_note(self.root, STORY_SLUG, 'His own words.')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        cleaned, problem = __import__('_lib').strip_unaccepted_drafts(self.text())
        self.assertIsNone(problem)
        self.assertIn('His own words.', cleaned)
        self.assertNotIn('unreviewed paragraph', cleaned)

    def test_edit_note_rewrites_one_paragraph_only(self) -> None:
        before = self.text()
        result = story.run_story_edit_note(self.root, STORY_SLUG,
                                           'Second paragraph, about the farm.',
                                           'Second paragraph, about the farm and the mill.')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.text(), before.replace('about the farm.', 'about the farm and the mill.'))

    def test_edit_note_works_below_a_subheading(self) -> None:
        before = self.text()
        story.run_story_edit_note(self.root, STORY_SLUG, 'Third paragraph.', 'Third, fixed.')
        self.assertEqual(self.text(), before.replace('Third paragraph.', 'Third, fixed.'))

    def test_edit_note_refuses_a_paragraph_inside_a_draft(self) -> None:
        self.path.write_bytes(DRAFT_STORY.encode('utf-8'))
        before = self.raw()
        result = story.run_story_edit_note(
            self.root, STORY_SLUG,
            'An unreviewed paragraph the drafter wrote.\n'
            '<!-- AI-DRAFT: written from [[s-2b3c4d5e6f]] -->', 'Slipped in.')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('AI draft', self.said(result))
        self.assertEqual(self.raw(), before)

    def test_edit_note_names_a_paragraph_it_cannot_find(self) -> None:
        before = self.raw()
        result = story.run_story_edit_note(self.root, STORY_SLUG, 'Not in the story.', 'x')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(self.raw(), before)

    def test_edit_replaces_the_words_and_keeps_the_title_line_and_the_header(self) -> None:
        before = self.text()
        result = story.run_story_edit(self.root, STORY_SLUG, text='All new words.\n\nTwo paragraphs.')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text()
        self.assertEqual(before.split('---\n', 2)[1], after.split('---\n', 2)[1])
        self.assertTrue(after.endswith('# How the Hartleys came to Fairview\n\n'
                                       'All new words.\n\nTwo paragraphs.\n'))

    def test_edit_append_adds_at_the_end(self) -> None:
        before = self.text()
        story.run_story_edit(self.root, STORY_SLUG, text='Ending.', append=True)
        self.assertEqual(self.text(), before + '\nEnding.\n')

    def test_edit_refuses_to_replace_a_story_that_holds_ai_marks(self) -> None:
        self.path.write_bytes(DRAFT_STORY.encode('utf-8'))
        before = self.raw()
        result = story.run_story_edit(self.root, STORY_SLUG, text='Wipe it.')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertIn('AI marks', self.said(result))
        self.assertEqual(self.raw(), before)

    def test_edit_warns_when_the_new_words_drop_a_private_fence(self) -> None:
        self.path.write_text(STORY + '\n<!-- private -->Secret.<!-- /private -->\n',
                             encoding='utf-8', newline='')
        result = story.run_story_edit(self.root, STORY_SLUG, text='Fresh.')
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertIn('private', self.said(result))

    def test_dry_run_changes_nothing_and_shows_the_diff(self) -> None:
        before = self.raw()
        result = story.run_story_note(self.root, STORY_SLUG, 'New.', dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(self.raw(), before)
        self.assertIn('+New.', self.said(result))

    def test_an_unknown_story_is_a_warning_that_lists_the_stories(self) -> None:
        result = story.run_story_note(self.root, 'nope', 'x')
        self.assertEqual(result.exit_code, EXIT_WARNINGS)
        self.assertIn(STORY_SLUG, self.said(result))
        self.assertEqual(story.run_story_note(self.root, '../x', 'x').exit_code, EXIT_FAILURE)


class StoryBodyCrlfTests(_StoryBase):
    nl = '\r\n'

    def test_a_crlf_story_keeps_its_line_endings(self) -> None:
        story.run_story_note(self.root, STORY_SLUG, 'New paragraph.')
        raw = self.raw()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))
        self.assertTrue(raw.endswith(b'New paragraph.\r\n'))
        story.run_story_edit_note(self.root, STORY_SLUG, 'Third paragraph.', 'Third, fixed.')
        raw = self.raw()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))
        self.assertIn(b'Third, fixed.', raw)


class StorySetTests(_StoryBase):
    def meta(self) -> dict:
        return parse_frontmatter_strict(self.text())

    def changed(self, before: str):
        b, a = before.split('\n'), self.text().split('\n')
        return [(x, y) for x, y in zip(b, a) if x != y], len(b) - len(a)

    def test_share_true_writes_one_line_and_says_who_it_links(self) -> None:
        before = self.text()
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIs(self.meta()['share'], True)
        self.assertEqual(self.text().replace('share: true\n', ''), before)
        said = self.said(result)
        self.assertIn('It links 1 people', said)
        self.assertIn('[Living Person]', said)
        self.assertIn(f'story set {STORY_SLUG} --share false', said)

    def test_share_false_and_undo_round_trip(self) -> None:
        before = self.raw()
        story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        story.run_story_set(self.root, STORY_SLUG, setting='share', value='false')
        self.assertIs(self.meta()['share'], False)
        story.run_story_set(self.root, STORY_SLUG, setting='share', value=None)
        self.assertEqual(self.raw(), before)

    def test_sharing_a_restricted_story_says_it_stays_home(self) -> None:
        story.run_story_set(self.root, STORY_SLUG, setting='restricted', value='true')
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        said = self.said(result)
        self.assertIn('stays home', said)
        self.assertNotIn('It links', said)
        self.assertNotIn('quick build', said)

    def test_turning_sharing_off_only_mentions_an_earlier_build_when_it_was_shared(self) -> None:
        story.run_story_set(self.root, STORY_SLUG, setting='share', value='false')
        said = self.said(story.run_story_set(self.root, STORY_SLUG, setting='share',
                                             value=None))
        self.assertNotIn('built earlier', said)
        story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='false')
        self.assertIn('built earlier', self.said(result))

    def test_the_old_share_value_is_printed_as_true_or_false_and_the_undo_matches(self) -> None:
        story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value=None)
        said = self.said(result)
        self.assertNotIn('True', said)
        self.assertIn(f'story set {STORY_SLUG} --share true', said)
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='false')
        self.assertNotIn('None', self.said(result))

    def test_share_already_set_says_so(self) -> None:
        story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        before = self.raw()
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='true')
        self.assertEqual(result.data['status'], 'already')
        self.assertEqual(self.raw(), before)

    def test_share_needs_true_or_false(self) -> None:
        before = self.raw()
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='maybe')
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(self.raw(), before)

    def test_title_with_a_colon_is_quoted_and_the_comment_stays(self) -> None:
        before = self.text()
        result = story.run_story_set(self.root, STORY_SLUG, setting='title',
                                     value='Fairview: the first year')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.meta()['title'], 'Fairview: the first year')
        changes, delta = self.changed(before)
        self.assertEqual(len(changes), 1)
        self.assertIn('# the name', changes[0][1])
        self.assertEqual(delta, 0)
        self.assertIn('To undo:', self.said(result))

    def test_summary_set_and_unset(self) -> None:
        before = self.raw()
        story.run_story_set(self.root, STORY_SLUG, setting='summary', value='A new line.')
        self.assertEqual(self.meta()['summary'], 'A new line.')
        story.run_story_set(self.root, STORY_SLUG, setting='summary', value=None)
        self.assertNotIn('summary', self.meta())
        self.assertNotEqual(self.raw(), before)
        again = story.run_story_set(self.root, STORY_SLUG, setting='summary', value=None)
        self.assertEqual(again.data['status'], 'already')

    def test_a_new_key_lands_in_spec_order(self) -> None:
        story.run_story_set(self.root, STORY_SLUG, setting='author', value='Alex Bradford')
        lines = self.text().split('\n')
        self.assertLess(lines.index('summary: Thomas leaves New York for a railroad town.'),
                        lines.index('author: Alex Bradford'))
        self.assertLess(lines.index('author: Alex Bradford'), lines.index('date: 1868/1871'))

    def test_date_is_checked_and_created_is_a_day(self) -> None:
        before = self.raw()
        for setting, value in (('date', 'someday'), ('created', 'yesterday'),
                               ('created', '2026-13-45')):
            result = story.run_story_set(self.root, STORY_SLUG, setting=setting, value=value)
            self.assertEqual(result.exit_code, EXIT_FAILURE, (setting, value))
        self.assertEqual(self.raw(), before)
        ok = story.run_story_set(self.root, STORY_SLUG, setting='created', value='2026-12-04')
        self.assertEqual(ok.exit_code, EXIT_CLEAN, self.said(ok))
        self.assertIn('created: 2026-12-04', self.text())
        story.run_story_set(self.root, STORY_SLUG, setting='date', value='1868')
        self.assertEqual(self.meta()['date'], '1868')

    def test_title_cannot_be_taken_off_or_emptied(self) -> None:
        before = self.raw()
        self.assertEqual(story.run_story_set(self.root, STORY_SLUG, setting='title',
                                             value=None).exit_code, EXIT_FAILURE)
        self.assertEqual(story.run_story_set(self.root, STORY_SLUG, setting='title',
                                             value='  ').exit_code, EXIT_FAILURE)
        self.assertEqual(self.raw(), before)

    def test_restricted_is_a_privacy_change_and_says_so(self) -> None:
        result = story.run_story_set(self.root, STORY_SLUG, setting='restricted', value='true')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIs(self.meta()['restricted'], True)
        self.assertIn('privacy change', self.said(result))
        self.assertIn('fha site --full', self.said(result))
        off = story.run_story_set(self.root, STORY_SLUG, setting='restricted', value='false')
        self.assertEqual(off.exit_code, EXIT_CLEAN, self.said(off))
        self.assertIs(self.meta()['restricted'], False)

    def test_dry_run_changes_nothing(self) -> None:
        before = self.raw()
        result = story.run_story_set(self.root, STORY_SLUG, setting='share', value='true',
                                     dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(self.raw(), before)
        self.assertIn('+share: true', self.said(result))

    def test_the_body_is_untouched_by_a_setting(self) -> None:
        before = self.text()
        story.run_story_set(self.root, STORY_SLUG, setting='author', value='Alex Bradford')
        self.assertEqual(before.split('\n---\n', 1)[1], self.text().split('\n---\n', 1)[1])

    def test_unknown_setting_is_refused(self) -> None:
        result = story.run_story_set(self.root, STORY_SLUG, setting='people', value='x')
        self.assertEqual(result.exit_code, EXIT_FAILURE)

    def test_the_command_line_takes_one_setting_at_a_time(self) -> None:
        import fha
        argv = ['story', 'set', STORY_SLUG, '--share', 'true', '--title', 'X',
                '--root', str(self.root)]
        before = self.raw()
        code, _, err = _run(fha.main, argv)
        self.assertEqual(code, EXIT_FAILURE)
        self.assertIn('one setting at a time', err)
        self.assertEqual(self.raw(), before)
        code, out, _ = _run(fha.main, ['story', 'set', STORY_SLUG, '--share', 'true',
                                       '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIs(self.meta()['share'], True)
        code, out, _ = _run(fha.main, ['story', 'note', STORY_SLUG, '--text', 'Via fha.',
                                       '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN)
        self.assertTrue(self.text().endswith('Via fha.\n'))


# ── person edit / note --section questions, --first ──────────────────────────

FULL_BODY = (
    '\n'
    '# Thomas Hartley\n'
    '\n'
    '## Sources\n'
    '(generated)\n'
    '\n'
    '## Biography\n'
    'Born in Fairview.\n'
    '\n'
    '## Stories\n'
    'None yet.\n'
    '\n'
    '## Research Notes\n'
    'Check the 1880 census.\n'
    '\n'
    '## Friends & Family\n'
    'The Coles next door.\n')


class PersonQuestionsTests(_PersonBase):
    def setUp(self) -> None:
        super().setUp()
        self.write_body(FULL_BODY)

    def write_body(self, body: str, nl: str = '\n') -> None:
        head = _person(THOMAS, 'Thomas Hartley').split('---\n', 2)
        text = '---\n' + head[1] + '---\n' + body
        self.path.write_bytes(text.replace('\n', nl).encode('utf-8'))

    def test_edit_creates_open_questions_between_research_notes_and_friends(self) -> None:
        before = self.text()
        result = person.run_edit(self.root, THOMAS, 'questions', text='- When did he die?')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        after = self.text()
        self.assertEqual(after, before.replace(
            '## Friends & Family\n', '## Open Questions\n- When did he die?\n\n## Friends & Family\n'))

    def test_edit_replaces_an_existing_section(self) -> None:
        person.run_edit(self.root, THOMAS, 'questions', text='- First?')
        before = self.text()
        person.run_edit(self.root, THOMAS, 'questions', text='- Second?')
        self.assertEqual(self.text(), before.replace('- First?', '- Second?'))

    def test_first_puts_the_new_lines_under_the_heading_above_his_own(self) -> None:
        person.run_edit(self.root, THOMAS, 'questions', text='- His own question?')
        before = self.text()
        result = person.run_edit(self.root, THOMAS, 'questions', text='- New one?', first=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.text(), before.replace(
            '## Open Questions\n- His own question?', '## Open Questions\n- New one?\n- His own question?'))

    def test_first_with_a_draft_marker_keeps_his_lines_below_it(self) -> None:
        person.run_edit(self.root, THOMAS, 'questions', text='- His own question?')
        marker = '<!-- AI-DRAFT 2026-12-11 model - notes for the person page -->'
        person.run_note(self.root, THOMAS, 'questions', f'- Drafted?\n{marker}', first=True)
        text = self.text()
        self.assertIn(f'## Open Questions\n- Drafted?\n{marker}\n\n- His own question?\n', text)
        cleaned, problem = __import__('_lib').strip_unaccepted_drafts(text)
        self.assertIsNone(problem)
        self.assertIn('His own question?', cleaned)
        self.assertNotIn('Drafted?', cleaned)

    def test_first_after_a_draft_goes_below_its_marker_not_inside_it(self) -> None:
        marker = '<!-- AI-DRAFT 2026-12-11 model - notes for the person page -->'
        for section in ('questions', 'research'):
            person.run_note(self.root, THOMAS, section, f'- Drafted?\n{marker}', first=True)
            result = person.run_note(self.root, THOMAS, section, '- My own line?', first=True)
            self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
            text = self.text()
            cleaned, problem = __import__('_lib').strip_unaccepted_drafts(text)
            self.assertIsNone(problem)
            self.assertIn('My own line?', cleaned, section)
            self.assertNotIn('Drafted?', cleaned, section)
            self.assertIn(f'{marker}\n\n- My own line?', text)
        result = person.run_edit(self.root, THOMAS, 'questions', text='- Via edit?', first=True)
        cleaned, _ = __import__('_lib').strip_unaccepted_drafts(self.text())
        self.assertIn('Via edit?', cleaned)

    def test_first_after_a_draft_keeps_his_older_lines_below_his_new_one(self) -> None:
        marker = '<!-- AI-DRAFT 2026-12-11 model - notes -->'
        person.run_edit(self.root, THOMAS, 'questions', text='- Old own?')
        person.run_note(self.root, THOMAS, 'questions', f'- Drafted?\n{marker}', first=True)
        person.run_note(self.root, THOMAS, 'questions', '- New own?', first=True)
        text = self.text()
        self.assertLess(text.index(marker), text.index('- New own?'))
        self.assertLess(text.index('- New own?'), text.index('- Old own?'))

    def test_first_with_no_section_creates_it_in_order(self) -> None:
        result = person.run_note(self.root, THOMAS, 'questions', '- Where was she born?',
                                 first=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        text = self.text()
        self.assertLess(text.index('## Research Notes'), text.index('## Open Questions'))
        self.assertLess(text.index('## Open Questions'), text.index('## Friends & Family'))

    def test_without_friends_and_family_it_lands_after_research_notes_at_the_end(self) -> None:
        self.write_body(FULL_BODY.replace('## Friends & Family\nThe Coles next door.\n', ''))
        result = person.run_note(self.root, THOMAS, 'questions', '- Why Fairview?')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertTrue(self.text().endswith('Check the 1880 census.\n\n## Open Questions\n'
                                             '- Why Fairview?\n'))

    def test_note_and_edit_note_work_on_questions(self) -> None:
        person.run_note(self.root, THOMAS, 'questions', '- One?')
        person.run_note(self.root, THOMAS, 'questions', '- Two?')
        before = self.text()
        result = person.run_edit_note(self.root, THOMAS, 'questions', '- Two?', '- Two, reworded?')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.text(), before.replace('- Two?', '- Two, reworded?'))

    def test_first_and_append_together_are_refused(self) -> None:
        before = self.path.read_bytes()
        result = person.run_edit(self.root, THOMAS, 'questions', text='- x', append=True,
                                 first=True)
        self.assertEqual(result.exit_code, EXIT_FAILURE)
        self.assertEqual(self.path.read_bytes(), before)

    def test_first_works_on_research_notes_too_and_other_sections_stay(self) -> None:
        before = self.text()
        person.run_note(self.root, THOMAS, 'research', 'Top note.', first=True)
        self.assertEqual(self.text(), before.replace(
            '## Research Notes\nCheck', '## Research Notes\nTop note.\n\nCheck'))

    def test_dry_run_changes_nothing(self) -> None:
        before = self.path.read_bytes()
        result = person.run_edit(self.root, THOMAS, 'questions', text='- x?', dry_run=True)
        self.assertEqual(result.data['status'], 'dry-run')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertIn('+## Open Questions', self.said(result))

    def test_a_crlf_profile_keeps_its_endings(self) -> None:
        self.write_body(FULL_BODY, nl='\r\n')
        person.run_note(self.root, THOMAS, 'questions', '- CRLF?', first=True)
        raw = self.path.read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))
        self.assertIn(b'## Open Questions\r\n- CRLF?\r\n', raw)

    def test_the_command_line_takes_questions_and_first(self) -> None:
        import fha
        code, out, _ = _run(fha.main, ['person', 'note', THOMAS, '--section', 'questions',
                                       '--text', '- Via fha?', '--first',
                                       '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertIn('## Open Questions\n- Via fha?\n', self.text())


# ── confirm discovery --list / --edit / --remove ─────────────────────────────

LOG = (
    '# Discoveries Log\n'
    '- 2026-07-03: Proved the parents of Thomas Hartley. [[p-aaaaaaaaaa]]\n'
    '- 2026-08-10: Found the 1850 census page for the Coles.\n'
    '  An indented note under it.\n'
    '- 2026-09-01: The marriage record names the witnesses. [[p-aaaaaaaaaa]] [S-2b3c4d5e6f]\n')


class DiscoveryEditTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.log = self.root / 'notes' / 'discoveries.md'
        self.log.write_bytes(LOG.encode('utf-8'))
        (self.root / 'people' / f'hartley__thomas_{THOMAS}.md').write_bytes(
            _person(THOMAS, 'Thomas Hartley').encode('utf-8'))

    def text(self) -> str:
        return self.log.read_bytes().decode('utf-8')

    def said(self, result) -> str:
        return '\n'.join(m.text for m in result.messages)

    def test_list_numbers_the_entries(self) -> None:
        result = confirm.run_list_discoveries(self.root)
        lines = [m.text for m in result.messages]
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith('1. 2026-07-03: Proved'))
        self.assertTrue(lines[2].startswith('3. 2026-09-01'))

    def test_edit_changes_the_words_and_keeps_the_date_the_links_and_every_other_line(self) -> None:
        result = confirm.run_edit_discovery(self.root, number=1, text='Proved both parents.')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.text(), LOG.replace(
            'Proved the parents of Thomas Hartley. [[p-aaaaaaaaaa]]',
            'Proved both parents. [[p-aaaaaaaaaa]]'))
        undo = [m.text for m in result.messages if 'To undo:' in m.text][0]
        self.assertIn('confirm discovery --edit 1 ' + shell_quote('Proved the parents of Thomas Hartley.'), undo)

    def _refused(self, body: str, **kw) -> None:
        self.log.write_bytes(body.encode('utf-8'))
        before = self.log.read_bytes()
        for args in ({'remove': True}, {'text': 'New words.'}):
            result = confirm.run_edit_discovery(self.root, number=1, **args)
            self.assertNotEqual(result.exit_code, EXIT_CLEAN, body)
            self.assertIn('by hand', self.said(result))
            self.assertEqual(self.log.read_bytes(), before)
        listed = confirm.run_list_discoveries(self.root)
        self.assertIn('will not touch', self.said(listed))

    def test_a_private_fence_on_either_side_is_never_touched(self) -> None:
        self._refused('# Log\n- 2026-07-03: One.\n<!-- private -->\n- 2026-08-10: Hidden.\n'
                      '<!-- /private -->\n')
        self._refused('# Log\n<!-- private -->\n- 2026-08-10: Hidden.\n<!-- /private -->\n'
                      '- 2026-07-03: One.\n')

    def test_a_heading_a_star_entry_and_a_lazy_line_are_refused(self) -> None:
        self._refused('# Log\n- 2026-07-03: One.\n## 2027\n- 2027-01-01: Two.\n')
        self._refused('# Log\n- 2026-07-03: One.\n* 2027-01-01: Star.\n')
        self._refused('# Log\n- 2026-07-03: One\nruns on, lazily.\n')
        self._refused('# Log\n- 2026-07-03: One.\n\n  A paragraph after a blank line.\n')

    LEAKS = (
        '# Log\n- 2026-01-01: One.\n  <!-- private -->\n- 2026-01-02: Secret.\n  <!-- /private -->\n',
        '# Log\n- 2026-01-01: Public <!-- private -->\n- 2026-01-02: Secret <!-- /private -->\n',
        '# Log\n- 2026-01-01: Public <!-- note to self:\n  cousin Jane (living) is adopted -->\n',
        '# Log\n- 2026-01-01: One.\n  <!-- AI-DRAFT 2026-12-01 model - x\n- 2026-01-02: Two.\n  -->\n',
    )

    def test_a_marker_anywhere_in_the_file_means_the_verbs_refuse_and_nothing_changes(self) -> None:
        from _lib import withhold_private_and_drafts
        for body in self.LEAKS:
            self.log.write_bytes(body.encode('utf-8'))
            before = self.log.read_bytes()
            for number in (1, 2):
                for args in ({'remove': True}, {'text': 'Public changed'}):
                    result = confirm.run_edit_discovery(self.root, number=number, **args)
                    self.assertNotEqual(result.exit_code, EXIT_CLEAN, (body, args))
                    self.assertEqual(self.log.read_bytes(), before)
            self.assertIn('will not touch', self.said(confirm.run_list_discoveries(self.root)))
            cleaned, _problem = withhold_private_and_drafts(
                before.decode('utf-8'), drop_private=True)
            self.assertNotIn('Secret', cleaned)

    def test_mixed_line_endings_keep_each_lines_own(self) -> None:
        self.log.write_bytes(b'# T\n- A\r\n- B\n')
        confirm.run_edit_discovery(self.root, number=1, remove=True)
        self.assertEqual(self.log.read_bytes(), b'# T\n- B\n')
        self.log.write_bytes(b'# T\r\n- A\r\n- B\n')
        confirm.run_edit_discovery(self.root, number=2, text='C')
        self.assertEqual(self.log.read_bytes(), b'# T\r\n- A\r\n- C\n')

    def test_a_leading_byte_order_mark_is_kept_and_does_not_block_the_verbs(self) -> None:
        self.log.write_bytes('﻿# T\n- A\n- B\n'.encode('utf-8'))
        result = confirm.run_edit_discovery(self.root, number=1, remove=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.log.read_bytes(), '﻿# T\n- B\n'.encode('utf-8'))
        self.assertEqual(len(confirm.run_list_discoveries(self.root).messages), 1)

    def test_the_removed_entry_is_printed_raw_with_its_indented_lines(self) -> None:
        self.log.write_bytes(b'# T\n- A \\ back\n  second line\n- B\n')
        said = self.said(confirm.run_edit_discovery(self.root, number=1, remove=True))
        self.assertIn('word for word:\n- A \\ back\n  second line\nTo undo:', said)

    def test_edit_after_a_star_entry_is_refused_not_a_crash(self) -> None:
        self.log.write_bytes(b'# Log\n* 2026-07-03: Star.\n- 2026-08-10: Two.\n')
        result = confirm.run_edit_discovery(self.root, number=1, text='x')
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)

    def test_the_remove_undo_says_what_it_brings_back_and_prints_the_line(self) -> None:
        self.log.write_bytes(
            '# Log\n- 2026-07-03: Proved it. [[p-aaaaaaaaaa]] [[Thomas Hartley]]\n'.encode('utf-8'))
        result = confirm.run_edit_discovery(self.root, number=1, remove=True)
        said = self.said(result)
        self.assertIn('[[Thomas Hartley]]', said)
        self.assertIn('do not come back', said)
        self.assertIn('--refs', said)
        self.assertEqual(self.text(), '# Log\n')

    def test_edit_then_the_undo_words_put_it_back(self) -> None:
        confirm.run_edit_discovery(self.root, number=3, text='Changed.')
        confirm.run_edit_discovery(self.root, number=3,
                                   text='The marriage record names the witnesses.')
        self.assertEqual(self.text(), LOG)

    def test_edit_can_replace_the_links(self) -> None:
        result = confirm.run_edit_discovery(self.root, number=2, text='Found it.',
                                            refs=[THOMAS])
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertIn('- 2026-08-10: Found it. [p-aaaaaaaaaa]', self.text())
        self.assertIn('  An indented note under it.', self.text())

    def test_a_ref_that_names_nothing_is_refused(self) -> None:
        before = self.log.read_bytes()
        result = confirm.run_edit_discovery(self.root, number=2, text='x', refs=['p-zzzzzzzzzz'])
        self.assertNotEqual(result.exit_code, EXIT_CLEAN)
        self.assertEqual(self.log.read_bytes(), before)

    def test_remove_takes_the_entry_and_its_indented_lines_and_nothing_else(self) -> None:
        result = confirm.run_edit_discovery(self.root, number=2, remove=True)
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertEqual(self.text(), LOG.replace(
            '- 2026-08-10: Found the 1850 census page for the Coles.\n'
            '  An indented note under it.\n', ''))
        self.assertIn('moved up by one', self.said(result))
        self.assertIn('--date 2026-08-10', self.said(result))

    def test_remove_undo_command_restores_the_entry_at_the_end(self) -> None:
        confirm.run_edit_discovery(self.root, number=1, remove=True)
        result = confirm.run_add_discovery(
            self.root, text='Proved the parents of Thomas Hartley.', refs=[THOMAS],
            date='2026-07-03')
        self.assertEqual(result.exit_code, EXIT_CLEAN, self.said(result))
        self.assertTrue(self.text().rstrip('\n').endswith('- 2026-07-03: Proved the parents of Thomas Hartley. [p-aaaaaaaaaa]'))

    def test_dry_run_writes_nothing(self) -> None:
        before = self.log.read_bytes()
        for kwargs in ({'text': 'New.'}, {'remove': True}):
            result = confirm.run_edit_discovery(self.root, number=1, dry_run=True, **kwargs)
            self.assertEqual(result.data['status'], 'dry-run')
            self.assertEqual(self.log.read_bytes(), before)

    def test_a_number_that_is_not_there_is_a_warning(self) -> None:
        before = self.log.read_bytes()
        for n in (0, 4, -1):
            result = confirm.run_edit_discovery(self.root, number=n, remove=True)
            self.assertEqual(result.exit_code, EXIT_WARNINGS, n)
        self.assertEqual(self.log.read_bytes(), before)

    def test_edit_needs_exactly_one_of_words_or_remove(self) -> None:
        before = self.log.read_bytes()
        self.assertEqual(confirm.run_edit_discovery(self.root, number=1).exit_code, EXIT_FAILURE)
        self.assertEqual(confirm.run_edit_discovery(self.root, number=1, text='x',
                                                    remove=True).exit_code, EXIT_FAILURE)
        self.assertEqual(confirm.run_edit_discovery(self.root, number=1, text='  ').exit_code,
                         EXIT_FAILURE)
        self.assertEqual(self.log.read_bytes(), before)

    def test_a_crlf_log_keeps_its_endings(self) -> None:
        self.log.write_bytes(LOG.replace('\n', '\r\n').encode('utf-8'))
        confirm.run_edit_discovery(self.root, number=2, text='Reworded.')
        confirm.run_edit_discovery(self.root, number=1, remove=True)
        raw = self.log.read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))
        self.assertIn(b'Reworded.', raw)

    def test_a_missing_log_is_a_warning(self) -> None:
        self.log.unlink()
        self.assertEqual(confirm.run_edit_discovery(self.root, number=1, remove=True).exit_code,
                         EXIT_WARNINGS)

    def test_the_command_line(self) -> None:
        import fha
        root = ['--root', str(self.root)]
        code, out, _ = _run(fha.main, ['confirm', 'discovery', '--list', *root])
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn('2. 2026-08-10', out)
        code, out, _ = _run(fha.main, ['confirm', 'discovery', '--edit', '2', 'Better words.', *root])
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertIn('Better words.', self.text())
        code, out, err = _run(fha.main, ['confirm', 'discovery', '--remove', '2', *root])
        self.assertEqual(code, EXIT_CLEAN, out + err)
        self.assertNotIn('Better words.', self.text())
        code, _, err = _run(fha.main, ['confirm', 'discovery', '--edit', '1', '--remove', '2', *root])
        self.assertEqual(code, EXIT_FAILURE)
        code, out, _ = _run(fha.main, ['confirm', 'discovery', 'A plain new one.', *root])
        self.assertEqual(code, EXIT_CLEAN, out)
        self.assertTrue(self.text().rstrip('\n').endswith('A plain new one.'))


# ── the skills use the verbs ─────────────────────────────────────────────────

SKILLS = ROOT / '.claude' / 'skills'


def _skill(name, page='SKILL.md'):
    return (SKILLS / name / page).read_text(encoding='utf-8')


class SkillsUseTheVerbsTests(unittest.TestCase):
    def test_the_hand_edit_rescue_writes_home_with_the_verb(self) -> None:
        text = _skill('edit-site-page', 'hand-edits.md')
        self.assertIn('fha site home --file', text)
        self.assertIn('fha site home --show', text)

    def test_records_to_get_creates_its_story_and_shares_it_with_the_verbs(self) -> None:
        text = _skill('records-to-get', 'story-page.md')
        self.assertIn('fha story new --name records-we-are-looking-for', text)
        self.assertIn('fha story set records-we-are-looking-for --share true', text)
        self.assertNotIn('Add `share: true`, since he asked', text)

    def test_no_skill_tells_the_agent_to_hand_edit_a_story_header(self) -> None:
        import re
        for path in SKILLS.glob('*/*.md'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?i)(add|set|write) `?share: true`?[ ,]', path.name)
            self.assertNotRegex(text, r'(?i)edit the `(share|summary|author)`', path.name)

    def test_write_biography_writes_notes_and_questions_with_first(self) -> None:
        text = (SKILLS / 'write-biography' / 'page-notes.md').read_text(encoding='utf-8')
        self.assertIn('fha person note <p-id> --section research --first', text)
        self.assertIn('--section questions --first', text)
        self.assertNotIn('writes these lines into the file directly', text)
        self.assertNotIn('Create the `## Open Questions` heading when the profile has none', text)

    def test_today_edits_and_removes_discoveries_with_the_verb(self) -> None:
        text = _skill('today')
        self.assertIn('fha confirm discovery --edit N', text)
        self.assertIn('--remove N', text)

    def test_no_skill_tells_the_agent_to_hand_edit_the_discoveries_log(self) -> None:
        for path in SKILLS.glob('*/*.md'):
            for line in path.read_text(encoding='utf-8').splitlines():
                if 'discoveries.md' in line and 'ever' not in line:
                    self.assertNotRegex(line, r'(?i)(edit|fix|remove|delete)[^.]{0,40}by hand', path.name)

    def test_no_skill_tells_the_agent_to_edit_home_md_by_hand(self) -> None:
        import re
        for path in SKILLS.glob('*/*.md'):
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?i)(edit|rewrite|overwrite) `?notes/home\.md`? by hand',
                                path.name)


if __name__ == '__main__':
    unittest.main()
