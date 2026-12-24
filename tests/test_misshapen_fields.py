"""
test_misshapen_fields.py - one badly typed value never stops a command.

`files: 1`, `title: [Letter]`, `aliases: 1912` or half an emoji pasted from a
web page is one slip in one record. Every command goes on with the rest of the
archive, reads that value as not there, and names the file; `fha lint` says
what is wrong with it. A value about privacy that cannot be read keeps the
record home (SPEC §19).
"""

from __future__ import annotations

import contextlib
import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import doctor  # noqa: E402
import fha  # noqa: E402
import find  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import report  # noqa: E402

CENSUS = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
NOTES = 'sources/other/hartley-family-notes_s-fa1234567b.md'
LODGE = 'sources/other/hartley-lodge-roster_s-3m7k9n2p4q.md'
CALVIN = 'people/stubs/hartley__calvin_george_p-fa7541e871.md'
SUSAN = 'people/connections/cole__susan_p-s5a8g87at3.md'
WEDDING = 'events/hartley-cole-wedding_e-5h4rq3mh5j.md'
REUNION = 'events/bradford-hartley-reunion_e-ghwvgcn0g7.md'
PLACES = 'places/places.yaml'

# (file, text in example-archive, what a slip made of it, a word lint must say)
SLIPS = [
    (CENSUS, 'title: 1880 U.S. Census - Hartley household, Fairview, Kansas', 'title: [Census]', '`title:`'),
    (CENSUS, '- value: Hartley household residing in Fairview, Kansas (1880)',
     '- Zebra\n- value: [torn]', 'c-a63ebf9152: `value:`'),
    (LODGE, 'files:\n  - file:', 'files: 1\nold_files:\n  - file:', '`files:`'),
    (LODGE, 'people:\n  -', 'people:\n  - 1912\n  -', '`people:`'),
    (LODGE, '  roles:\n', '  roles: 1\n  old_roles:\n', ''),
    (NOTES, 'title: ', 'title: "Hartley \\ud83d notes"\nold_title: ', 'on line 3'),
    (CALVIN, 'living: false', 'living: flase', "'flase'"),
    (SUSAN, 'living: false', 'living:', "'living'"),
    (SUSAN, 'name: Susan Cole', 'name: Susan Cole\nface_tags: 1912\nname_variants: 5', ''),
    (WEDDING, 'title: Hartley-Cole wedding', 'title: {Hartley: Cole}', '`title:`'),
    (REUNION, 'aliases:\n  - e-ghwvgcn0g7', 'aliases: 1955', ''),
    (PLACES, 'alt_names: [Fairview City]', 'alt_names: 1858', ''),
    (PLACES, 'coords: [43.03, -73.53]', 'coords: 43.03', 'coordinate pair'),
    (PLACES, 'name: 88 Elm St', 'name: [88 Elm St]', '`name:`'),
    (PLACES, 'hierarchy: Easton, Washington County, New York, USA',
     'hierarchy: 99999999999999999999999', ''),
]


class OneSlipTests(unittest.TestCase):
    """A copy of example-archive with a slip in seven files, indexed and linted."""

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', cls.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        for rel, old, new, _said in SLIPS:
            path = cls.root / rel
            text = path.read_text(encoding='utf-8')
            assert old in text, (rel, old)
            path.write_text(text.replace(old, new, 1), encoding='utf-8')
        cls.index_code, cls.index_out = cls.run_tool(index)
        cls.lint_out = cls.run_tool(lint)[1]

    @classmethod
    def run_tool(cls, tool, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = tool._standalone_main([*args, '--root', str(cls.root)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue()

    def rows(self, sql: str) -> list[tuple]:
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        self.addCleanup(conn.close)
        return conn.execute(sql).fetchall()

    def test_the_index_holds_everything_but_the_broken_values(self) -> None:
        self.assertIn(self.index_code, (0, 1), self.index_out)
        self.assertEqual(self.rows("SELECT title FROM sources WHERE id = 's-4f5f215e60'"), [('',)])
        self.assertEqual(self.rows("SELECT value, status FROM claims WHERE id = 'c-a63ebf9152'"),
                         [('', 'accepted')])
        self.assertEqual(self.rows("SELECT name FROM persons WHERE id = 'p-s5a8g87at3'"),
                         [('Susan Cole',)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sources")[0][0],
                         len(list((self.root / 'sources').rglob('*_s-*.md'))) - 1)
        self.assertEqual(self.rows("SELECT id FROM places WHERE name IS NULL"), [('l-n97978c2y1',)])

    def test_a_single_number_is_one_name_not_its_digits(self) -> None:
        self.assertEqual(self.rows("SELECT tag FROM person_face_tags WHERE "
                                   "person_id = 'p-s5a8g87at3'"), [('1912',)])
        self.assertEqual(self.rows("SELECT alias FROM aliases WHERE length(alias) = 1"
                                   " AND alias != '5'"), [])

    def test_the_index_names_each_file_that_lost_something(self) -> None:
        for name in {Path(rel).name for rel, _o, _n, said in SLIPS if said and rel != SUSAN}:
            self.assertIn(name, self.index_out)

    def test_lint_names_each_file_and_field(self) -> None:
        lines = self.lint_out.splitlines()
        for rel, _old, new, said in SLIPS:
            if said:
                with self.subTest(rel=rel, slip=new):
                    self.assertTrue([line for line in lines if str(Path(rel)) in line and said in line],
                                    self.lint_out)

    def test_a_value_named_once_is_not_also_called_missing(self) -> None:
        self.assertNotIn("missing required field: 'title'", self.lint_out)
        self.assertNotIn("missing required field: 'value'", self.lint_out)
        self.assertNotIn('has no `title:`', self.lint_out)

    def test_the_other_commands_finish(self) -> None:
        for tool, args in ((report, []), (doctor, []), (find, ['--text', 'Fairview']),
                           (find, ['s-4f5f215e60']), (index, ['--changed'])):
            with self.subTest(tool=tool.__name__, args=args):
                code, out = self.run_tool(tool, *args)
                self.assertIn(code, (0, 1, 2), out)
                self.assertNotIn('object is not', out)


class WritingTests(unittest.TestCase):
    """A command that writes to a record with a slip elsewhere in it."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache', 'photos'))
        self.path = self.root / LODGE
        self.path.write_text(self.path.read_text(encoding='utf-8').replace(
            'files:\n  - file:', 'files: 1\nold_files:\n  - file:', 1), encoding='utf-8')

    def run_fha(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            fha.main(['--root', str(self.root), *args])
        self.assertNotIn('something went wrong', out.getvalue())
        return out.getvalue()

    def test_another_field_can_still_be_set(self) -> None:
        self.run_fha('source', 'set', 's-3m7k9n2p4q', '--repository', 'Fairview Lodge')
        self.assertIn('repository: Fairview Lodge', self.path.read_text(encoding='utf-8'))

    def test_a_file_is_not_added_to_a_list_that_is_none(self) -> None:
        before = self.path.read_text(encoding='utf-8')
        (self.root / 'documents' / 'other' / 'back.txt').write_text('back', encoding='utf-8')
        out = self.run_fha('process', 'documents/other/hartley-lodge-roster_s-3m7k9n2p4q.txt',
                           '--more', 'documents/other/back.txt', 'back')
        self.assertIn(self.path.name, out)
        self.assertEqual(self.path.read_text(encoding='utf-8'), before)
        self.assertTrue((self.root / 'documents' / 'other' / 'back.txt').is_file())


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def load(self, text: str) -> dict:
        (self.root / 'fha.yaml').write_text(text, encoding='utf-8')
        return _lib.load_fha_yaml(self.root, strict=True)

    def test_folders_nobody_can_read_are_refused_by_name(self) -> None:
        # Read as not set, every photo and document would look lost.
        for text in ('roots: 1\n', 'roots: [photos]\n', 'roots:\n  photos: [a, b]\n'):
            with self.subTest(text=text), self.assertRaisesRegex(_lib.FhaConfigError, 'fha.yaml.*roots'):
                self.load(text)

    def test_a_folder_with_a_hidden_character_is_refused_by_name(self) -> None:
        # "D:\\0412" in double quotes: YAML reads \\0 as a character.
        for text, name in (('roots:\n  photos: "D:\\0412"\n', 'roots: photos'),
                           ('backup:\n  path: "D:\\0412"\n', 'backup: path'),
                           ('photos_ignore: ["a\\0b"]\n', 'photos_ignore')):
            with self.subTest(text=text), self.assertRaisesRegex(
                    _lib.FhaConfigError, f'fha.yaml: `{name}:`'):
                self.load(text)

    def test_a_blank_folder_is_one_not_set(self) -> None:
        for text in ('roots:\n', 'roots:\n  photos:\n'):
            with self.subTest(text=text):
                self.assertEqual(_lib.resolve_path('photos/a.jpg', self.load(text), self.root),
                                 self.root / 'photos' / 'a.jpg')

    def test_lint_names_a_setting_of_the_wrong_kind(self) -> None:
        self.load('site: The Hartleys\nbackup:\n  path: [a]\nphotos_ignore: Phone\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            lint._standalone_main(['--root', str(self.root)])
        found = [line for line in out.getvalue().splitlines() if 'E010 fha.yaml' in line]
        self.assertEqual(len(found), 2, out.getvalue())


class YamlTests(unittest.TestCase):
    def test_a_code_that_is_no_character_is_a_yaml_error_with_its_line(self) -> None:
        for text in ('a: 1\nb: "x\\ud83dy"\n', 'a: 1\nb: "\\UFFFFFFFF"\n', 'a: 1\nb: !!int about 40\n'):
            for c_loader in (getattr(yaml, 'CSafeLoader', None), None):
                with self.subTest(text=text, c=bool(c_loader)), \
                        unittest.mock.patch.object(yaml, 'CSafeLoader', c_loader, create=True), \
                        self.assertRaises(yaml.YAMLError) as caught:
                    _lib.safe_load_yaml(text)
                self.assertEqual(caught.exception.problem_mark.line, 1)


    def test_a_household_block_with_one_is_said_to_be_unreadable(self) -> None:
        for bad in ('"\\ud83d"', '"\\UFFFFFFFF"'):
            with self.subTest(bad=bad):
                rows, problems = _lib.read_household(
                    f'## Household\n```yaml\ncolumns: [Name]\nrows:\n  - answers: [{bad}]\n```\n')
                self.assertIsNone(rows)
                self.assertIn('not readable', problems[0])


class CarefulAnswerTests(unittest.TestCase):
    def test_only_a_plain_true_lets_a_source_out(self) -> None:
        for rights, wanted in ((None, None), ({'holder': 'x'}, None),
                               ({'publication_ok': True}, True), ({'publication_ok': 'true'}, True),
                               ({'publication_ok': 1}, False), ({'publication_ok': None}, False),
                               ({'publication_ok': ['true']}, False), ('false', False),
                               (['publication_ok'], False), (0, False), (False, False),
                               ('No', False), ('Public domain', None), ('© Ancestry', None),
                               ('none', None), ('', None), ([], None), ('true', None)):
            with self.subTest(rights=rights):
                self.assertIs(_lib.publication_marker({'rights': rights}), wanted)

    def problems(self, front: str, claim: str = '') -> dict[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.md'
            path.write_text(f'---\nid: s-4f5f215e60\n{front}\n---\n## Claims\n```yaml\n'
                            f'- id: c-a63ebf9152\n{claim}\n```\n', encoding='utf-8')
            return dict(_lib.read_record(path)['field_errors'])

    def test_the_advice_fits_the_slip(self) -> None:
        self.assertIn('no rule for sharing is read in it and this source can be shared',
                      self.problems('rights: Public domain')['rights'])
        self.assertIn('kept out of everything', self.problems('rights: false')['rights'])
        said = self.problems('citation:\n  - page 12\n  - line 4', '  notes: [a, b]\n  negated: maybe')
        self.assertIn('`citation: >`', said['citation'])
        self.assertIn('`notes: >`', said['c-a63ebf9152.notes'])
        self.assertIn('should be true or false', said['c-a63ebf9152.negated'])
        self.assertIn('"[Letter]"', self.problems('title: [Letter]')['title'])
        self.assertIn('should be a list', self.problems('aliases: {a: b}')['aliases'])

    def test_claims_nested_without_end_are_unreadable_not_a_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.md'
            path.write_text('---\nid: s-4f5f215e60\n---\n## Claims\n```yaml\n- &x [*x]\n```\n',
                            encoding='utf-8')
            rec = _lib.read_record(path)
        self.assertEqual((rec['claims'], rec['parse_errors'][0][0]), ([], 'E010'))

    def test_a_marker_that_is_no_word_restricts_and_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'a.md'
            path.write_text('---\nid: s-4f5f215e60\nrestricted: [dna]\n---\n## Claims\n```yaml\n'
                            '- id: c-a63ebf9152\n  restricted: {a: b}\n```\n', encoding='utf-8')
            rec = _lib.read_record(path)
            self.assertEqual([field for field, _m in rec['field_errors']],
                             ['restricted', 'c-a63ebf9152.restricted'])
            self.assertEqual(rec['meta']['restricted'], ['dna'])
            self.assertEqual(rec['claims'][0]['restricted'], {'a': 'b'})

    def test_what_is_no_name(self) -> None:
        for value, bad in (('Thomas Hartley', 0), ('[[p-de957bcda1]]', 0), ([['p-de957bcda1']], 0),
                           (None, 0), ([None, ''], 0), (1, 1), ('true', 1), (['1871-03-02'], 1),
                           (['?', '—', ['?']], 0), ('Unknown', 0),
                           ([{'Thomas Hartley': 'farmer'}], 1)):
            with self.subTest(value=value):
                self.assertEqual(len(_lib.unreadable_names(value)), bad)

    def test_a_list_among_the_names_is_no_name(self) -> None:
        self.assertEqual(_lib.public_name_variants(['T. E. Hartley', [{}], {'value': 'Tom'}]),
                         ['T. E. Hartley', 'Tom'])

    def test_an_empty_line_in_a_list_is_nobody(self) -> None:
        self.assertEqual(_lib.link_field_refs(['Thomas Hartley', None]), ['Thomas Hartley'])


if __name__ == '__main__':
    unittest.main()
