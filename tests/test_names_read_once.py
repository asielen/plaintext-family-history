"""
test_names_read_once.py - one daily act goes through the archive's file names
no more often than it must.

Accepting a fact, a birth or a marriage, adding a person and renaming one all
need the archive's file names. When every step of an act takes each name apart
again, the act keeps him waiting 4 to 25 seconds in an archive of 100,000
sources, whoever it is about.

Two things are held here:

  * the cost, counted and never timed: each act runs on a small archive and on
    one four times as large, and what it does more there is divided by the
    records there are more. That says how often one act goes through the names,
    and an act that goes through them once more than now fails;
  * the answers: each function that was made quicker is compared with a plain
    version of itself, kept below, over an archive of odd names.
"""

import contextlib
import functools
import io
import ntpath
import os
import random
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path, PurePath
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib  # noqa: E402
import claim  # noqa: E402
import fha  # noqa: E402
import index  # noqa: E402
import person  # noqa: E402
from index_equivalence import assert_matches_full_rebuild  # noqa: E402

_PAST = 1_600_000_000      # long settled, so what is read of a file is kept
SMALL, LARGE = 10, 40      # families, each three people and one source


def _write(root: Path, rel: str, text: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode('utf-8'))
    os.utime(path, (_PAST, _PAST))
    return path


def _rid(kind: str, n: int) -> str:
    return f'{kind}-{n:010d}'


def _claim(n: int, kind: str, roles: str) -> str:
    people = ', '.join(dict.fromkeys(re.findall(r'p-\d{10}', roles)))
    return (f'- id: {_rid("c", n)}\n  type: {kind}\n  value: So it was\n  persons: [{people}]\n'
            f'  roles: {{{roles}}}\n  date: 1900\n  status: suggested\n  confidence: medium\n')


def make_archive(root: Path, families: int) -> Path:
    """Families of a couple and a child, each person's record keeping a
    `relationships:` list, with one source of three suggested facts."""
    _write(root, 'fha.yaml', 'name: Names\nlinks: obsidian\n')
    _write(root, 'places/places.yaml', '[]\n')
    for n in range(families):
        father, mother, child = (_rid('p', n * 3 + k) for k in range(3))
        for pid, given in ((father, 'thomas'), (mother, 'margaret'), (child, 'ethel')):
            _write(root, f'people/stubs/hartley{n}__{given}_{pid}.md',
                   f'---\nid: {pid}\nname: {given.title()} Hartley{n}\nliving: false\n'
                   f'relationships: []\ntier: stub\n---\n\n# {given.title()} Hartley{n}\n')
        _write(root, f'sources/census/census-{n}_{_rid("s", n)}.md',
               f'---\nid: {_rid("s", n)}\ntitle: Census {n}\nsource_type: census\n'
               f'people: ["[[hartley{n}__thomas_{father}]]"]\n---\n\n## Claims\n```yaml\n'
               + _claim(n * 3, 'residence', f'resident: [{father}]')
               + _claim(n * 3 + 1, 'birth', f'child: [{child}], parent: [{father}, {mother}]')
               + _claim(n * 3 + 2, 'marriage', f'spouse: [{father}, {mother}]')
               + '```\n\n## Notes\nNothing more.\n')
    return root


def _run(root: Path, *argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = fha.main([*argv, '--root', str(root)])
    return code, out.getvalue()


# ── Counting ─────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def _counting():
    """What one act does: file names taken apart, Paths made, files asked for
    by Path, and passes over the list of people."""
    counts = dict.fromkeys(('names', 'paths', 'asked', 'people'), 0)

    def counted(what: str, real):
        def count(*args, **kwargs):
            counts[what] += 1
            return real(*args, **kwargs)
        return count

    parse = counted('names', _lib.parse_filename)
    with contextlib.ExitStack() as patches:
        for tool in (_lib, claim, index, person):
            if hasattr(tool, 'parse_filename'):
                patches.enter_context(mock.patch.object(tool, 'parse_filename', parse))
        patches.enter_context(mock.patch.object(
            PurePath, '__init__', counted('paths', PurePath.__init__)))
        patches.enter_context(mock.patch.object(Path, 'is_file', counted('asked', Path.is_file)))
        patches.enter_context(mock.patch.object(
            _lib, '_person_files', counted('people', _lib._person_files)))
        yield counts


class CostTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.roots = {}
        for size in (SMALL, LARGE):
            root = make_archive(Path(tmp.name).resolve() / str(size), size)
            index.build_index(root, _lib.load_fha_yaml(root))
            # What earlier acts leave noted about each file.
            _lib.scan_ids_in_tree(root)
            _lib.source_alias_ids(root)
            _lib.keep_person_names(root)
            for top in ('people', 'sources'):
                index._files_declaring(root, top, ['s-0000000000'])
            cls.roots[size] = root

    def cost(self, *argv: str, names: float, paths: float, people: int,
             code: tuple[int, ...] = (0,)) -> None:
        """Run the act on both archives. `names` and `paths` are how many file
        names it may take apart, and Paths it may make, for each family the
        archive has more (three person files and one source file). Half of one
        more is let pass: a file written a moment ago is looked at twice, and
        that is a file or two in either archive, however large it is."""
        done = {}
        for size, root in self.roots.items():
            with _counting() as done[size]:
                got, out = _run(root, *argv)
            self.assertIn(got, code, out)
            self.assertIn('up to date', out)
        more = {what: (done[LARGE][what] - done[SMALL][what]) / (LARGE - SMALL)
                for what in done[SMALL]}
        self.assertLess(more['names'], names + 0.5, 'file names taken apart, per family')
        self.assertLess(more['paths'], paths + 0.5, 'Paths made, per family')
        self.assertLess(more['asked'], 0.5, 'files asked for on the disk, per family')
        self.assertLessEqual(done[LARGE]['people'], people, 'passes over the list of people')

    # An act runs on both archives in place, each on a family of its own.

    def test_a_plain_fact_takes_no_name_apart(self) -> None:
        self.cost('claim', _rid('c', 0), '--status', 'accepted', names=0, paths=0, people=0)

    def test_a_birth(self) -> None:
        # The people twice, for who is meant and for the links; the sources once.
        self.cost('claim', _rid('c', 4), '--status', 'accepted', names=7, paths=0, people=1)

    def test_a_marriage(self) -> None:
        self.cost('claim', _rid('c', 8), '--status', 'accepted', names=7, paths=0, people=1)

    def test_a_marriage_entered_as_accepted(self) -> None:
        self.cost('claim', 'new', '--source', _rid('s', 3), '--type', 'marriage',
                  '--value', 'Wed at Fairview', '--role', f'spouse:{_rid("p", 9)},{_rid("p", 10)}',
                  '--status', 'accepted', names=7, paths=0, people=1)

    def test_a_new_person(self) -> None:
        self.cost('person', 'new', 'Ruth Cole', names=3, paths=0, people=1)

    def test_a_rename(self) -> None:
        self.cost('person', 'rename', _rid('p', 12), 'Tobias Cole', names=7, paths=0, people=1)


class ClaimSourceTests(unittest.TestCase):

    def test_a_fact_just_accepted_or_entered_is_not_looked_for_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_archive(Path(tmp).resolve() / 'a', 3)
            index.build_index(root, _lib.load_fha_yaml(root))
            for argv in ((_rid('c', 1), '--status', 'accepted'),
                         ('new', '--source', _rid('s', 1), '--type', 'marriage', '--value', 'Wed',
                          '--role', f'spouse:{_rid("p", 3)},{_rid("p", 4)}', '--status', 'accepted')):
                with self.subTest(argv[0]), mock.patch.object(
                        _lib, 'locate_claim_records', side_effect=AssertionError('looked again')):
                    code, out = _run(root, 'claim', *argv)
                    self.assertEqual(code, 0, out)
            thomas = (root / f'people/stubs/hartley1__thomas_{_rid("p", 3)}.md').read_text('utf-8')
            self.assertRegex(thomas, rf'\[\[census-1_{_rid("s", 1)}#Claims\|c-\w{{10}}\]\]')
            assert_matches_full_rebuild(self, root)

    def test_names_are_read_only_when_someone_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_archive(Path(tmp).resolve() / 'a', 3)
            path = root / f'sources/census/census-1_{_rid("s", 1)}.md'
            index.build_index(root, _lib.load_fha_yaml(root))
            real, built = _lib.build_alias_map, []
            with mock.patch.object(_lib, 'build_alias_map',
                                   lambda records: built.append(1) or real(records)):
                code, out = _run(root, 'claim', _rid('c', 1), '--status', 'accepted')
                self.assertEqual((code, built), (0, []), out)
                path.write_text(path.read_text('utf-8').replace(
                    f'persons: [{_rid("p", 3)}', 'persons: ["[[Thomas Hartley1]]"').replace(
                    f'spouse: [{_rid("p", 3)}', 'spouse: ["[[Thomas Hartley1]]"'), encoding='utf-8')
                code, out = _run(root, 'claim', _rid('c', 5), '--status', 'accepted')
                self.assertEqual(code, 0, out)
                self.assertTrue(built)
            margaret = (root / f'people/stubs/hartley1__margaret_{_rid("p", 4)}.md').read_text('utf-8')
            self.assertIn(f'hartley1__thomas_{_rid("p", 3)}', margaret)


# ── The plain versions ───────────────────────────────────────────────────────

def _plain_parse(path, flavour=os.path) -> dict | None:
    name, ext = flavour.splitext(flavour.basename(os.fspath(path)))
    m = re.search(r'_([PSCLHE]-[0-9a-hjkmnp-tv-z]{10})$', name, re.I)
    if not m:
        return None
    rid = m.group(1).lower()
    out = {'id_str': rid, 'id_type': rid[0].upper(), 'kind': None,
           'is_companion': False, 'kind_ambiguous': False}
    if out['id_type'] == 'P' and ext.lower() == '.md':
        out['kind'] = 'profile'
        for kind in sorted(_lib.COMPANION_KINDS, key=len, reverse=True):
            if name[:m.start()].endswith(f'_{kind}'):
                out.update(kind=kind, is_companion=True, kind_ambiguous=True)
                break
    return out


def _plain_stems(root: Path) -> tuple[dict[str, str], dict[str, Path]]:
    stems, paths = {}, {}
    for sub, kind in (('people', 'P'), ('sources', 'S'), ('events', 'E')):
        for path in sorted(_lib.walk_files(root / sub, suffix='.md')):
            parsed = _plain_parse(path)
            if path.name.startswith('_TEMPLATE') or not parsed or parsed['id_type'] != kind:
                continue
            rid = parsed['id_str']
            if rid in stems:
                continue
            if kind == 'P' and parsed['kind'] != 'profile' and _lib.person_file_kind(
                    path, _lib.read_record(path)['meta']) != 'profile':
                continue
            stems[rid], paths[rid] = path.stem, path
    return stems, paths


def _plain_source_aliases(root: Path) -> list[tuple[str, list[str]]]:
    out = []
    for path in sorted(p for p in (root / 'sources').rglob('*') if p.name.lower().endswith('.md')):
        parsed = _plain_parse(path)
        if parsed and parsed['id_type'] == 'S' and not path.name.startswith('_TEMPLATE'):
            ids = _lib._source_alias_targets(path, parsed['id_str'])
            if ids:
                out.append((parsed['id_str'], ids))
    return out


def _plain_name_key(text: object) -> str:
    folded = _lib.unicodedata.normalize('NFKD', str(text or '').translate(_lib.ACCENT_FOLD))
    folded = ''.join(c for c in folded if not _lib.unicodedata.combining(c)).casefold()
    return ' '.join(re.sub(r'[\W_]+', ' ', folded).split())


def _plain_declaring(root: Path, top: str, ids: set[str]) -> dict[Path, set[str]]:
    found = {}
    for path in _lib.walk_files(root / top, suffix='.md'):
        blob = path.read_bytes().lower()
        hits = {rid for rid in ids if re.search(
            rb'(?<![\w-])["\']?id["\']?[ \t]*:[ \t]*["\']?' + re.escape(rid.encode()) + rb'\b', blob)}
        parsed = _plain_parse(path)
        hits |= {parsed['id_str']} & ids if parsed else set()
        if hits:
            found[path] = hits
    return found


def _odd_archive(root: Path) -> Path:
    """The example archive with names and files no tool would make."""
    shutil.copytree(ROOT / 'example-archive', root, ignore=shutil.ignore_patterns('generated', '.cache'))
    (root / '.cache').mkdir()

    def someone(rel: str, name: str, extra: str = '') -> None:
        _write(root, rel, f'---\nid: {rel[-15:-3].lower()}\nname: "{name}"\nliving: false\n{extra}---\n')

    someone('people/stubs/hartley__ada_P-000000000A.md', 'Ada Hartley')
    someone('people/stubs/hartley__marie_timeline_p-0000000001.md', 'Marie Timeline Hartley')
    # Two files with one id, the later folder listed first or not.
    someone('people/stubs/zz__second_p-0000000002.md', 'Second Copy')
    someone('people/connections/aa__first_p-0000000002.md', 'First Copy')
    # A view's name before the person's, as a view and as a person.
    _write(root, 'people/stubs/cole__a_draft-queue_p-0000000003.md', 'a list\n')
    someone('people/stubs/cole__b_p-0000000003.md', 'Ann Cole')
    someone('people/stubs/cole__a_research_p-0000000004.md', 'Anne Research Cole')
    someone('people/stubs/cole__b_p-0000000004.md', 'Anne R. Cole')
    # ... and after it, where the person's own file counts.
    someone('people/stubs/cole__c_view_timeline_p-0000000003.md', 'Not Asked')
    someone('people/stubs/wisniewska__halina_p-0000000005.md', 'Halina Wiśniewska', 'aliases: [Halinka]\n')
    someone("people/stubs/odell__mary_p-0000000006.md", "Mary Ann O'Dell")
    someone('people/stubs/mccole__ruth_p-0000000007.md', 'Ruth  McCole')
    someone('people/stubs/hartley__tom_p-0000000008.md', 'Tom Hartley',
            'status: merged\nmerged_into: p-0000000009\n')
    someone('people/stubs/hartley__tom_p-0000000009.md', 'Tom Hartley',
            'status: merged\nmerged_into: p-0000000007\n')
    # Somebody's id among another's aliases, and an id nobody has.
    someone('people/stubs/hartley__ida_p-000000000b.md', 'Ida Hartley',
            'aliases: [p-0000000007, p-zzzzzzzzzz]\n')
    someone('people/_TEMPLATE__name_p-0123456789.md', 'Ada Hartley')
    _write(root, 'people/stubs/Mary Smith.md', '---\nid: p-000000000c\nname: Mary Smith\n---\n')
    _write(root, 'people/stubs/cut__off_p-00000000.md', '---\nname: Cut Off\n---\n')
    _write(root, 'people/stubs/odd__bytes_p-000000000d.md', b'---\nname: Caf\xe9\n---\n')
    _write(root, 'sources/_TEMPLATE_s-0123456789.md', '---\naliases: [s-0000000009]\n---\n')
    _write(root, 'sources/census/merged_S-000000000A.md',
           '---\nid: s-000000000a\naliases: [s-000000000a, S-0000000001, s-0000000002]\n---\n')
    _write(root, 'sources/census/kept-once_s-0000000003.md',
           '---\nid: s-0000000003\naliases: [s-0000000003]\n---\n\n## Claims\n```yaml\n'
           '- {id: C-0000000001, value: One}\n- "id" : c-0000000002-x\n- id: c-00000000033\n```\n')
    _write(root, 'sources/other/copy_s-0000000003.md', '---\nid: s-0000000003\n---\n')
    _write(root, 'notes/about.md', 'See [[P-0000000007|Ruth]] and [[ s-0000000003 ]].\n')
    return root


class SameAnswerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = _odd_archive(Path(tmp.name).resolve() / 'odd')

    def test_file_names(self) -> None:
        names = [p for p in self.root.rglob('*') if p.is_file()]
        names += ['', '.', '.md', '..md', 'a', 'a/', '_p-0123456789', '._p-0123456789', 'C:a_p-0123456789.md',
                  'C:\\people\\a_timeline_P-0123456789.MD', '\\\\srv\\share_p-0123456789.md', '//a_s-0123456789.md',
                  'a_p-0123456789.md\n', 'a_p-0123456789\n', 'a_p-012345678u.md', 'a_\u212a-0123456789.md',
                  'a_p-\u212a123456789.md', 'x_p-0123456789/_TEMPLATE.md', 'a_sources-index_p-0123456789.html']
        draw, parts = random.Random(5), [
            'a', '_', '__', 'é', ' ', '.', '..', '/', '\\', 'C:', ':', '\n', '.md', '.MD', '.html', '_p-', '_S-',
            '-p-', '0123456789', 'htyn3mpg9g', 'HTYN3MPG9G', '012345678', '_research', '_view_timeline', '\u017f-']
        names += [''.join(draw.choices(parts, k=draw.randint(1, 8))) for _ in range(20_000)]
        names += [f'{n}_p-0123456789.md' for n in names[-5_000:] if isinstance(n, str)]
        windows = mock.Mock(wraps=os, path=ntpath)
        windows.name = 'nt'
        for name in names:
            self.assertEqual(_lib.parse_filename(name), _plain_parse(name), repr(name))
            self.assertEqual(_lib.is_template_file(name), Path(name).name.startswith('_TEMPLATE'), repr(name))
        with mock.patch.object(_lib, 'os', windows):
            for name in map(os.fspath, names):
                self.assertEqual(_lib.parse_filename(name), _plain_parse(name, ntpath), repr(name))

    def test_the_file_each_link_names(self) -> None:
        links = _lib.LinkWriter(self.root, 'obsidian')
        links.stem_of('p-0000000000')
        stems, paths = _plain_stems(self.root)
        self.assertEqual(links._stems, stems)
        self.assertEqual({rid: Path(path) for rid, path in links._paths.items()}, paths)
        self.assertEqual(stems['p-0000000002'], 'aa__first_p-0000000002')
        self.assertEqual(stems['p-0000000003'], 'cole__b_p-0000000003')
        self.assertEqual(stems['p-0000000004'], 'cole__a_research_p-0000000004')
        self.assertEqual(stems['p-000000000a'], 'hartley__ada_P-000000000A')

    def test_a_view_after_the_persons_file_is_not_opened(self) -> None:
        read, real = [], _lib.read_record
        with mock.patch.object(_lib, 'read_record', lambda p, *a, **k: read.append(p.name) or real(p, *a, **k)):
            _lib.LinkWriter(self.root, 'obsidian').stem_of('p-0000000000')
        self.assertIn('cole__a_draft-queue_p-0000000003.md', read)
        self.assertNotIn('cole__c_view_timeline_p-0000000003.md', read)

    def test_merged_sources_with_and_without_a_kept_answer(self) -> None:
        expected = _plain_source_aliases(self.root)
        self.assertIn(('s-000000000a', ['s-0000000001', 's-0000000002']), expected)
        (self.root / '.cache/source_aliases.json').unlink(missing_ok=True)
        for run in ('without', 'with'):
            with self.subTest(run):
                self.assertEqual(_lib.source_alias_ids(self.root), expected)

    def test_files_of_one_person(self) -> None:
        expected: dict[str, list[Path]] = {}
        for path in sorted(_lib.walk_files(self.root / 'people', suffix='.md')):
            expected.setdefault(path.stem[-12:].strip().lower(), []).append(path)
        self.assertEqual({pid: _lib._files_of_person(self.root, pid) for pid in expected}, expected)
        self.assertEqual(_lib._files_of_person(self.root, 'p-zzzzzzzzzz'), [])
        self.assertEqual(
            _lib.record_display_names(self.root, ['p-0000000005', 'p-000000000a', 'p-0000000002', 'p-zzzzzzzzzz']),
            {'p-0000000005': 'Halina Wiśniewska', 'p-000000000a': 'Ada Hartley', 'p-0000000002': 'First Copy'})

    def test_name_keys(self) -> None:
        names = ['Ada Hartley', 'ADA  hartley', "Mary O'Dell", 'Mary O’Dell', 'McCole', 'Mc Cole', 'Wiśniewska',
                 'Żółć', 'Straße', 'İda', 'ﬁnn', '', None, 0, 1912, 'A_B', 'tab\there', '\x1c', 'Ⅷ', 'Анна', 'e\u0301']
        names += [chr(n) for n in range(0x250)]
        for name in names:
            self.assertEqual(_lib.person_name_key(name), _plain_name_key(name), repr(name))
        self.assertEqual(set(_lib.find_people_by_name(
            self.root, ['halina wisniewska', "MARY ANN O DELL", 'ruth mccole', 'Mc Cole', 'Ada Hartley'])),
            {'halina wisniewska', "MARY ANN O DELL", 'ruth mccole', 'Ada Hartley'})

    def test_files_that_name_an_id(self) -> None:
        _lib.scan_ids_in_tree(self.root)      # what each file holds is noted
        everything = [(p, t) for p, t in _lib.link_record_texts(self.root)]
        also = self.root / 'notes/about.md'
        for ids in (['p-0000000007'], ['P-0000000007', 's-0000000003'], ['c-0000000001'], ['p-000000000'],
                    ['p-zzzzzzzzz1'], [f'p-{n:010d}' for n in range(60)]):
            wanted = {i.lower() for i in ids}
            expected = [(p, t) for p, t in everything if p == also or wanted & set(
                _lib._ids_in_text(p.read_bytes().decode('utf-8', 'ignore')).split())]
            with self.subTest(ids[:2]):
                self.assertEqual(list(_lib.link_record_texts(self.root, ids, also={also})), expected)

    def test_files_that_declare_an_id(self) -> None:
        many = {f's-{n:010d}' for n in range(60)}
        for top, ids in (('sources', {'s-0000000003'}), ('sources', {'s-000000000a', 'c-0000000001'}),
                         ('sources', {'c-0000000002'}), ('sources', {'c-0000000003'}), ('sources', many),
                         ('people', {'p-0000000002', 'p-000000000a'}), ('people', {'p-000000000d', 'p-000000000c'})):
            for run in ('read', 'noted'):
                with self.subTest(sorted(ids)[:2], run=run):
                    self.assertEqual(index._files_declaring(self.root, top, ids),
                                     _plain_declaring(self.root, top, ids))

    def test_who_was_merged_and_who_a_name_means(self) -> None:
        people = _lib.read_person_records(self.root)
        self.assertEqual(people.merge_survivors(), _lib.scan_person_merge_survivors(self.root))
        self.assertEqual(people.merge_survivors()['p-0000000008'], 'p-0000000007')
        aliases = _lib.person_alias_map(people)
        whole = _lib.person_alias_map(dict(people.items()))
        self.assertEqual((dict(aliases), aliases.survivors), (dict(whole), whole.survivors))
        for ref in ('p-0000000007', 'p-0000000008', '[[p-zzzzzzzzzz]]', 'Ida Hartley', 'nobody', 'p-0000000002'):
            self.assertEqual(_lib.resolve_typed_ref(ref, aliases, want='P'),
                             _lib.resolve_typed_ref(ref, whole, want='P'), ref)
        self.assertEqual(aliases.get('p-zzzzzzzzzz'), 'p-000000000b')
        self.assertIsNone(aliases.get('p-0000000007'))     # his own, and in Ida's aliases

    def test_a_tie_folds_the_same_when_its_id_stands_in_an_alias(self) -> None:
        # Ruth's id is also in Ida's aliases, so the map gives no answer for
        # it, and the second claim must still join the entry Ruth has.
        ada = _write(self.root, 'people/stubs/cole__ada_p-000000000e.md',
                     '---\nid: p-000000000e\nname: Ada Cole\nliving: false\nrelationships:\n'
                     '  - to: "[[p-0000000005]]"\n    type: spouse\n    claims: ["[[c-0000000011]]"]\n'
                     '  - to: "[[p-0000000007]]"\n    type: child\n    status: hypothesis\n---\n')
        self.addCleanup(ada.unlink)
        birth = {'id': 'c-0000000012', 'type': 'birth', 'status': 'accepted',
                 'persons': ['p-0000000007', 'p-000000000e'],
                 'roles': {'child': ['p-0000000007'], 'parent': ['p-000000000e']}}
        plans = []
        for people in (_lib.read_person_records(self.root),
                       dict(_lib.read_person_records(self.root).items())):
            plans.append(_lib.plan_relationship_entries([birth], people, _lib.person_alias_map(people)))
        self.assertEqual(plans[0], plans[1])
        self.assertIn('c-0000000012', plans[0]['edits'][ada]['after'])


if __name__ == '__main__':
    unittest.main()
