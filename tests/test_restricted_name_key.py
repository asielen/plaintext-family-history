"""
test_restricted_name_key.py: a name he marked private stays private when
another copy of it is typed with a doubled space or pasted with its accent
as a separate mark (#582).

`Zoë Quenby` marked private in `name_at_birth:` and the same name listed
again elsewhere as `Zoe` + combining diaeresis, or as `Zoë  Quenby`, is one
name to him. Every check that compares a copy against the names
`_lib.person_restricted_names` returns compares by `_lib.same_name_key`
(one Unicode form, runs of spaces collapsed, lower case): the alias mirror
and W111, `fha lint --fix-aliases`, the merge, the WikiTree name-link check,
the family site and the packet. What is shown is unchanged.
"""

import contextlib
import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index           # noqa: E402
import lint            # noqa: E402
import packet          # noqa: E402
import wikitree        # noqa: E402
from _lib import (     # noqa: E402
    person_alias_mirror,
    person_restricted_names,
    read_record,
    sync_person_aliases,
)

PID = 'p-de957bcda1'
PRIVATE = 'Zoë Quenby'                 # as he marked it private (one character ë)
DECOMPOSED = 'Zoë Quenby'             # the accent pasted as a separate mark
DOUBLED = 'Zoë  Quenby'                # typed with two spaces
COPIES = (('decomposed accent', DECOMPOSED), ('doubled space', DOUBLED))


def _person(aliases: str, extra: str = '') -> str:
    return ('---\n'
            f'id: {PID}\n'
            f'{aliases}'
            'name: Thomas Edward Hartley\n'
            f'name_at_birth: {{value: {PRIVATE}, restricted: true}}\n'
            f'{extra}'
            'living: false\n'
            'tier: curated\n'
            '---\n\n## Biography\n')


class SharedRuleTests(unittest.TestCase):

    def test_restricted_names_are_returned_as_one_key(self):
        for label, copy in COPIES:
            with self.subTest(label):
                meta = {'name_variants': [{'value': copy, 'restricted': True}]}
                self.assertEqual(person_restricted_names(meta), {'zoë quenby'})

    def test_a_plain_copy_never_joins_the_alias_mirror(self):
        for label, copy in COPIES:
            with self.subTest(label):
                meta = {'name': 'Thomas Edward Hartley',
                        'name_at_birth': {'value': PRIVATE, 'restricted': True},
                        'name_variants': [copy, 'T. E. Hartley']}
                self.assertEqual(person_alias_mirror(meta),
                                 ['Thomas Edward Hartley', 'T. E. Hartley'])


class AliasTests(unittest.TestCase):
    """W111 and `fha lint --fix-aliases`."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / 'fha.yaml').write_text('roots:\n  documents: documents\n',
                                            encoding='utf-8')
        self.people = self.root / 'people' / 'stubs'
        self.people.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_fix_aliases_takes_a_copy_out(self):
        for label, copy in COPIES:
            with self.subTest(label):
                text = _person(f'aliases: [{PID}, Thomas Edward Hartley, {copy}]\n')
                new, added, removed = sync_person_aliases(text)
                self.assertEqual(removed, [copy])
                self.assertEqual(added, [])
                self.assertNotIn('Quenby', new.split('name_at_birth')[0])

    def test_w111_reports_a_copy_and_fix_aliases_clears_it(self):
        for label, copy in COPIES:
            with self.subTest(label):
                path = self.people / f'hartley__thomas_edward_{PID}.md'
                path.write_text(
                    _person(f'aliases: [{PID}, Thomas Edward Hartley, {copy}]\n'),
                    encoding='utf-8')
                found = [m for m in lint.run_lint(self.root, {}).messages
                         if m.code == 'W111']
                self.assertEqual(len(found), 1)
                self.assertIn('restricted name', found[0].text)
                self.assertNotIn('Quenby', found[0].text)
                lint.run_lint(self.root, {}, fix_aliases=True)
                self.assertEqual(read_record(path)['meta']['aliases'],
                                 [PID, 'Thomas Edward Hartley'])


class PacketTests(unittest.TestCase):

    def test_an_alias_copy_leaves_with_the_private_name(self):
        for label, copy in COPIES:
            with self.subTest(label):
                text = _person(f'aliases:\n  - {PID}\n  - Thomas Edward Hartley\n'
                               f'  - {copy}\n  - "[[{copy}]]"\n')
                out = packet._redact_profile_text(
                    text, include_restricted=False, include_dna=False)
                self.assertIsNotNone(out)
                self.assertNotIn('Quenby', out[0])
                self.assertIn('Thomas Edward Hartley', out[0])

    def test_a_plain_copy_in_another_name_field_leaves_with_the_private_name(self):
        # #600: he marked his birth name private, and the same name also sits,
        # unmarked, in his other names. The packet leaves it out of every
        # name field, as the family site and the alias mirror do; a public
        # name in the same list stays.
        for field in ('name_variants', 'also_known_as'):
            for label, copy in (('as marked', PRIVATE),) + COPIES:
                for form in (f'{field}: [{copy}, T. E. Hartley]\n',
                             f'{field}:\n  - {copy}\n  - T. E. Hartley\n'):
                    with self.subTest(field, copy=label, form=form):
                        text = _person(f'aliases: [{PID}, Thomas Edward Hartley]\n',
                                       extra=form)
                        out = packet._redact_profile_text(
                            text, include_restricted=False, include_dna=False)
                        self.assertIsNotNone(out)
                        self.assertNotIn('Quenby', out[0])
                        self.assertIn('T. E. Hartley', out[0])
                        self.assertIn(f'{field}:', out[0])

    def test_a_plain_copy_as_a_single_value_leaves_too(self):
        text = _person(f'aliases: [{PID}, Thomas Edward Hartley]\n',
                       extra=f'married_name: {DOUBLED}\n')
        out = packet._redact_profile_text(
            text, include_restricted=False, include_dna=False)
        self.assertIsNotNone(out)
        self.assertNotIn('Quenby', out[0])
        self.assertNotIn('married_name', out[0])

    def test_an_accented_name_kept_beside_the_copy_stays_readable(self):
        # A married name with an accent, kept in the same list as the dropped
        # copy, must read as he typed it in the relative's copy, not as
        # "Zo\xEB" escape codes.
        text = _person(f'aliases: [{PID}, Thomas Edward Hartley]\n',
                       extra=f'married_name: [{PRIVATE}, Zoë Müller]\n')
        out = packet._redact_profile_text(
            text, include_restricted=False, include_dna=False)
        self.assertIsNotNone(out)
        self.assertNotIn('Quenby', out[0])
        self.assertIn('married_name: [Zoë Müller]\n', out[0])

    def test_an_accented_file_path_left_in_a_flow_files_list_stays_readable(self):
        fm = ('id: s-aaaaaaaaaa\n'
              'files: [{file: documents/Müller letter.pdf, role: original}, '
              '{file: /Users/someone/Zoë.pdf, role: transcript}]\n')
        out = packet._redact_frontmatter_files_field(fm)
        self.assertIsNotNone(out)
        self.assertEqual(out[1], 1)
        self.assertIn('Müller letter.pdf', out[0])
        self.assertNotIn('\\x', out[0])

    def test_a_plain_copy_ships_when_he_includes_his_private_names(self):
        text = _person(f'aliases: [{PID}, Thomas Edward Hartley]\n',
                       extra=f'name_variants: [{DECOMPOSED}, T. E. Hartley]\n')
        out = packet._redact_profile_text(
            text, include_restricted=True, include_dna=False)
        self.assertEqual(out[0], text)

    def test_the_packet_leaves_the_copy_out_and_his_record_untouched(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        arch = tmp / 'arch'
        shutil.copytree(ROOT / 'example-archive', arch,
                        ignore=shutil.ignore_patterns('.cache', 'generated'))
        rec = next(arch.rglob(f'hartley__thomas_edward_{PID}.md'))
        text = rec.read_text(encoding='utf-8')
        self.assertIn('name_variants: [T. E. Hartley]\n', text)
        text = text.replace(
            'name_variants: [T. E. Hartley]\n',
            f'name_variants: [{DECOMPOSED}, T. E. Hartley]\n'
            f'name_at_birth: {{value: {PRIVATE}, restricted: true}}\n'
            f'also_known_as: [{DOUBLED}]\n', 1)
        rec.write_bytes(text.encode('utf-8'))
        before = rec.read_bytes()
        out = tmp / 'packet'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(arch, {})
            result = packet.run_packet(arch, PID, out, no_photos=True)
        self.assertEqual(result['status'], 'ok', result)
        copied = next(out.rglob(rec.name)).read_text(encoding='utf-8')
        self.assertNotIn('Quenby', copied)
        self.assertIn('T. E. Hartley', copied)
        self.assertEqual(rec.read_bytes(), before)


class WikiTreeTests(unittest.TestCase):

    def test_a_link_showing_a_copy_blocks_the_export(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        arch = tmp / 'arch'
        shutil.copytree(ROOT / 'example-archive', arch,
                        ignore=shutil.ignore_patterns('.cache'))
        rec = next(arch.rglob(f'hartley__thomas_edward_{PID}.md'))
        text = rec.read_text(encoding='utf-8')
        self.assertIn('name_variants: [T. E. Hartley]\n', text)
        rec.write_text(text.replace(
            'name_variants: [T. E. Hartley]\n',
            'name_variants: [T. E. Hartley]\n'
            f'name_at_birth: {{value: {PRIVATE}, restricted: true}}\n', 1),
            encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index.build_index(arch, {})
        conn = sqlite3.connect(arch / '.cache' / 'index.sqlite')
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        for label, copy in COPIES:
            for body in (f'As a girl she was [[{PID}|{copy}]].',
                         f'As a girl she was [[Thomas Edward Hartley|{copy}]].',
                         f'As a girl she was [[{copy}]].'):
                with self.subTest(label, body=body):
                    flagged = wikitree._restricted_name_refs(conn, arch, body)
                    self.assertEqual(len(flagged), 1, flagged)


class SiteTests(unittest.TestCase):

    def test_a_plain_copy_is_not_on_the_shared_site(self):
        import test_site_search as base
        for label, copy in COPIES:
            with self.subTest(label):
                case = base._Base('setUp')
                case.setUp()
                try:
                    case.person(base.MARGARET, 'Margaret Cole', extra=(
                        f'name_at_birth: {{value: {PRIVATE}, restricted: true}}\n'
                        f'also_known_as: [{copy}]\n'
                        f'name_variants: [{copy}, Maggie Cole]\n'))
                    case.build()
                    self.assertIn('magie', case.person_entry('Margaret Cole')['t'].split())
                    for path in case.out.rglob('*'):
                        if path.suffix in ('.html', '.js', '.json'):
                            self.assertNotIn('quenb', path.read_text(encoding='utf-8').lower(),
                                             path.name)
                finally:
                    case.tearDown()

    def test_a_link_typed_as_a_copy_names_the_dead_man_not_living_person(self):
        # His prose says [[Zoë  Quenby]] with two spaces for the birth name he
        # marked private: the shared site shows his own name, linked, never
        # "Living Person" for a man long dead, and never the private name.
        import test_site_search as base
        fha_site = base.site     # tools/site.py, not the standard library's `site`
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        for label, copy in COPIES:
            with self.subTest(label):
                arch = tmp / label.replace(' ', '_')
                shutil.copytree(ROOT / 'example-archive', arch,
                                ignore=shutil.ignore_patterns('.cache', 'generated'))
                rec = next(arch.rglob(f'hartley__thomas_edward_{PID}.md'))
                text = rec.read_text(encoding='utf-8')
                text = text.replace(
                    'name_variants: [T. E. Hartley]\n',
                    'name_variants: [T. E. Hartley]\n'
                    f'name_at_birth: {{value: {PRIVATE}, restricted: true}}\n', 1)
                text = text.replace('## Biography\n',
                                    f'## Biography\n\nAs a child he was [[{copy}]] at home.\n', 1)
                rec.write_text(text, encoding='utf-8')
                out = arch / 'site-out'
                with contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    index.build_index(arch, {})
                    fha_site.run_site(arch, out)
                # His own page (a family group sheet's file name holds his id too).
                page = (out / 'persons' / f'{PID}.html').read_text(encoding='utf-8')
                shown = page.split('As a child he was ', 1)[1].split(' at home', 1)[0]
                self.assertIn('Thomas Edward Hartley', shown)
                self.assertNotIn('Living Person', shown)
                self.assertNotIn('Quenby', shown)


class MergeTests(unittest.TestCase):

    def test_a_copy_in_the_merged_records_aliases_stays_off_the_survivor(self):
        import test_confirm_merge as base
        for label, copy in COPIES:
            with self.subTest(label):
                case = base.MergeArchiveTests('setUp')
                case.setUp()
                try:
                    text = case.merged_path.read_text(encoding='utf-8')
                    text = text.replace(
                        'aliases: [P-bbbbbbbbbb, Thos. Hartley, Tommy]',
                        f'aliases: [P-bbbbbbbbbb, Thos. Hartley, Tommy, {copy}]\n'
                        f'also_known_as:\n  - {{value: {PRIVATE}, restricted: true}}')
                    case.merged_path.write_text(text, encoding='utf-8')
                    result = base.run_merge(case.root)
                    self.assertEqual(result['status'], 'ok')
                    aliases = [str(a) for a in
                               read_record(case.survivor_path)['meta']['aliases']]
                    self.assertIn('Tommy', aliases)
                    self.assertFalse(any('Quenby' in a for a in aliases), aliases)
                finally:
                    case.tearDown()


if __name__ == '__main__':
    unittest.main()
