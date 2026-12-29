"""
test_rename_opens_few_files.py: one `fha person rename` opens the records that
name the person, not the whole archive.

Correcting one name in an archive of 28,000 records took over five minutes on
a hard disk, because every record was opened twice to find the few that link
to the person. The rename now asks `.cache/id_scan.json` (which IDs each file
held, with the size and time the file had) and opens only the files that name
the person or have changed since.

Two things are held here:

  * the files opened are counted, on a small archive and on one five times as
    large, so the cost of one rename does not grow with the archive;
  * the result is what reading every file gives. `_plan_by_reading_all` below
    is that plain way, kept as the reference: each verb runs on two copies of
    one archive, once each way, and every file is compared byte for byte, for
    every written form of a mention and for a cache that is missing, damaged,
    or older than a hand edit, and an index that is missing, stale or damaged.

Temp copies throughout; the example archive itself is never written.
"""

import contextlib
import importlib.util
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import confirm  # noqa: E402
import index  # noqa: E402
import lint  # noqa: E402
import normalize_links  # noqa: E402
import person  # noqa: E402
import set_aside  # noqa: E402
import source  # noqa: E402
import views  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'obsidian_rename_helpers', ROOT / 'tests' / 'test_obsidian_renames.py')
_renames = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_renames)
_obsidian_example = _renames._obsidian_example
_quiet = _renames._quiet
TOM, TOM_STEM = _renames.TOM, _renames.TOM_STEM
CALVIN = _renames.CALVIN
KEEPER, RETIREE = _renames.KEEPER, _renames.RETIREE
RETIREE_STEM, RETIREE_FILE = _renames.RETIREE_STEM, _renames.RETIREE_FILE

PAGE = 'places/fairview_l-7c1a9f4e22.md'
STORY = 'notes/narratives/how-the-hartleys-came-to-fairview.md'


# ── The plain way: every record opened, twice ────────────────────────────────

def _files_by_reading_all(root) -> list[Path]:
    root = Path(root)
    out = []
    for sub in _lib.LINK_RECORD_DIRS:
        base = root / sub
        if base.is_dir():
            out += [p for p in sorted(base.rglob('*.md'))
                    if not (_lib.is_template_file(p) or _lib.is_generated_file(p))]
    return out + _lib.place_page_files(root)


def _plan_by_reading_all(archive_root, links, *, pending=None, gone=()):
    if links is None or not links.obsidian:
        return []
    links._follows_claims = True      # every claim link looked up, needed or not
    pending = dict(pending or {})
    paths = _files_by_reading_all(archive_root)
    paths += [p for p in pending if p not in set(paths)]
    texts = []
    for path in paths:
        if path in {Path(p) for p in gone}:
            continue
        try:
            text = pending[path] if path in pending else _lib.read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            continue
        if '[[' in text:
            texts.append((path, text))
    links.find_claim_links(text for _path, text in texts)
    edits = []
    for path, text in texts:
        new, count, _worded = _lib.rewrite_record_links_to_stems(text, links)
        if count:
            edits.append(_lib.RenameLinkEdit(path, text, new, count))
    return edits


def _texts_by_reading_all(archive_root, ids=None, *, also=()):
    for path in _files_by_reading_all(archive_root):
        try:
            yield path, _lib.read_text_exact(path)
        except UnicodeDecodeError:
            yield path, None
        except OSError:
            continue


@contextlib.contextmanager
def _the_plain_way():
    with contextlib.ExitStack() as stack:
        for module in (person, confirm, source, set_aside, lint):
            stack.enter_context(
                mock.patch.object(module, 'plan_rename_links', _plan_by_reading_all))
        stack.enter_context(
            mock.patch.object(normalize_links, 'link_record_texts', _texts_by_reading_all))
        stack.enter_context(
            mock.patch.object(views, 'records_with_stale_place_links',
                              lambda root, _stems, _keep: _files_by_reading_all(root)))
        yield


# ── Helpers ──────────────────────────────────────────────────────────────────

_OPENED: list[str] | None = None


def _note_open(event, args):
    if event == 'open' and _OPENED is not None and isinstance(args[0], (str, os.PathLike)):
        _OPENED.append(os.fspath(args[0]))


sys.addaudithook(_note_open)      # sees every open, whichever function makes it


@contextlib.contextmanager
def _records_opened(root: Path):
    """The record files opened inside the block, once per open."""
    global _OPENED
    _OPENED = []
    found: list[str] = []
    try:
        yield found
    finally:
        seen, _OPENED = _OPENED, None
        base = os.path.join(os.fspath(root), '')
        found += [name[len(base):].replace(os.sep, '/') for name in seen
                  if name.startswith(base) and name.endswith('.md')]


def _records(root: Path) -> dict[str, bytes]:
    """Every file but the caches."""
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob('*') if p.is_file() and p.relative_to(root).parts[0] != '.cache'}


def _age(root: Path) -> None:
    """Give every file a time an hour back, so the scan cache keeps it."""
    past = time.time() - 3600
    for path in root.rglob('*.md'):
        os.utime(path, (past, past))


def _warm(root: Path) -> None:
    """The caches of an archive in use: aged files, all of them scanned."""
    (root / '.cache').mkdir(exist_ok=True)
    _age(root)
    _lib.scan_ids_in_tree(root)


def _said(result) -> list[tuple[str, str]]:
    return [(m.level, m.text) for m in result.messages]


def _every_kind_of_mention(root: Path) -> None:
    """Tom, and the 1898 marriage record, mentioned in every form and place."""
    cid = _renames.re.search(r'id: (c-\w+)', (root / RETIREE_FILE).read_text('utf-8')).group(1)
    forms = '\n\n'.join((
        f'[[{TOM}]]', f'[[{TOM}|Tom]]', f'[[{TOM_STEM}]]', f'[[{TOM_STEM}|Tom]]',
        f'[[hartley__tommy_{TOM}|an older file name]]', f'[[{TOM.upper()}|upper case]]',
        f'[[ {TOM} ]]', f'[[{TOM} |a space inside]]', f'[[{TOM_STEM} ]]',
        f'![[{TOM_STEM}]]', f'[[{TOM_STEM}#Biography|his life]]',
        f'[[hartley__thomas_edward_research_{TOM}]]',
        f'[[hartley__thomas_edward_view_timeline_{TOM}|his years]]',
        f'[{RETIREE}|a bracket left open, see [[{TOM_STEM}|Tom]]',
        '[[Thomas Edward Hartley]] by name', '[[hartley__thomas_edward]] by half a file name',
        f'bare {TOM} and [{TOM}]', f'`[[{TOM_STEM}|in code]]`',
        f'| who | link |\n| --- | --- |\n| Tom | [[{TOM_STEM}\\|Tom]] |',
        f'```\n[[{TOM_STEM}|fenced]]\n```',
        f'<!-- GENERATED-BEGIN x -->\n[[{TOM_STEM}|listed]]\n<!-- GENERATED-END x -->',
        f'[[{RETIREE}]] [[{RETIREE_STEM}|the record]] ![[{RETIREE}|the porch]]',
        f'[[{RETIREE_STEM}#Claims|{cid}]]', '[[c-zzzzzzzzz9]] nobody holds',
    ))

    def write(rel: str, text: str, encoding: str = 'utf-8') -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode(encoding))

    def append(rel: str, text: str) -> None:
        path = root / rel
        path.write_bytes(path.read_bytes() + text.encode('utf-8'))

    write('notes/forms.md', f'# Forms\n\n{forms}\n')
    write('notes/claim-alone.md', f'# One claim\n\nSee [[{cid}]].\n')
    write('notes/windows.md', f'# Windows\r\n\r\n[[{TOM_STEM}|Tom]]\r\n')
    write('notes/bom.md', f'\ufeff---\ntitle: x\n---\n[[{TOM_STEM}|Tom]]\n')
    write('notes/latin.md', f'# Caf\xe9\n\n[[{TOM_STEM}|Tom]]\n', 'latin-1')
    write('notes/_set-aside/kept.md', f'[[{TOM_STEM}|Tom]]\n')
    write('notes/_TEMPLATE.note.md', f'[[{TOM_STEM}|Tom]]\n')
    write('notes/generated.md', f'\n<!-- GENERATED by hand -->\n[[{TOM_STEM}|Tom]]\n')
    write('notes/nobody.md', '# Nobody\n\nNo one is named.\n')
    append(PAGE, f'\nTom built it: [[{TOM_STEM}|Tom]], [[{TOM}]].\n<!-- GENERATED-END people -->\n')
    append(STORY, f'\nTom told it: [[{TOM_STEM}|Tom]].\n')
    people = ('---\nid: {}\ntitle: {}\npeople:\n  - "[[{}|Tom]]"   # his name typed by hand\n'
              '  - {}\n  - "[[{}|grandfather]]"\nsources:\n  - "[[{}|{}]]"\n---\n\n# {}\n')
    for rel, rid in (('events/barn-raising_e-zzzzzzzzz1.md', 'e-zzzzzzzzz1'),
                     ('sources/other/barn-ledger_s-zzzzzzzzz2.md', 's-zzzzzzzzz2')):
        write(rel, people.format(rid, 'Barn raising', TOM_STEM, TOM, TOM, RETIREE_STEM,
                                 RETIREE, 'Barn raising'))


VERBS = {
    'person rename': lambda root, dry: person.run_rename(
        root, TOM, 'Thomas E. Hartley', dry_run=dry),
    'confirm merge': lambda root, dry: confirm.run_confirm_merge(
        root, person_merged=CALVIN, into=TOM, reason='one person', dry_run=dry),
    'source merge': lambda root, dry: source.run_source_merge(
        root, load_fha_yaml(root), KEEPER, RETIREE, dry_run=dry),
    'lint --fix-ids': lambda root, dry: lint.run_lint(
        root, load_fha_yaml(root), fix_ids=True, dry_run=dry),
    'normalize-links': lambda root, dry: normalize_links.run_normalize_links(
        root, load_fha_yaml(root), write=not dry),
}


class SameResultTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = Path(tempfile.mkdtemp(prefix='fha-few-opens-'))
        cls.addClassCleanup(shutil.rmtree, cls._tmp, True)
        cls.base = _obsidian_example(cls._tmp / 'base')
        _every_kind_of_mention(cls.base)
        _warm(cls.base)

    def _copy(self, name: str, prepare=None) -> Path:
        root = self._tmp / name
        shutil.rmtree(root, ignore_errors=True)
        shutil.copytree(self.base, root)      # keeps each file's time
        if prepare is not None:
            prepare(root)
        return root

    def assert_same(self, verb: str, prepare=None, *, dry: bool = False) -> Path:
        """`verb` on two copies made alike, the plain way and the tools' way."""
        run = VERBS[verb]
        ids = mock.patch.object(lint, 'mint_ids', lambda *a, **k: ['s-h7tsyf48ny'])
        # One path for both runs, so a message naming a file reads the same.
        root = self._copy('run', prepare)
        before = _records(root)
        with ids, _the_plain_way():
            want = _said(_quiet(run, root, dry))
        want_files = _records(root)
        self.assertEqual(want_files == before, dry, want)
        root = self._copy('run', prepare)
        with ids:
            got = _said(_quiet(run, root, dry))
        got_files = _records(root)
        self.assertEqual(got, want)
        self.assertEqual(sorted(got_files), sorted(want_files))
        for rel, data in want_files.items():
            self.assertEqual(got_files[rel], data, rel)
        return root

    def test_every_kind_of_mention_with_each_verb(self):
        for verb in VERBS:
            for dry in (True, False):
                with self.subTest(verb, dry_run=dry):
                    prepare = None
                    if verb == 'lint --fix-ids':
                        def prepare(root):
                            (root / 'sources/other/grandmas-album.md').write_text(
                                '---\ntitle: Album\nsource_type: other\n---\n\n# Album\n',
                                encoding='utf-8')
                            (root / 'notes/album.md').write_text(
                                'See [[grandmas-album|her album]].\n', encoding='utf-8')
                    self.assert_same(verb, prepare, dry=dry)

    def test_the_rename_reached_each_kind_of_place(self):
        # The comparison above would also pass if neither way changed anything.
        root = self.assert_same('person rename')
        for rel in ('notes/forms.md', 'notes/windows.md', 'notes/bom.md',
                    'notes/_set-aside/kept.md', PAGE, STORY,
                    'events/barn-raising_e-zzzzzzzzz1.md',
                    'sources/other/barn-ledger_s-zzzzzzzzz2.md'):
            self.assertIn(_renames.TOM_NEW_STEM, (root / rel).read_text(encoding='utf-8'), rel)
        for rel in ('notes/latin.md', 'notes/_TEMPLATE.note.md', 'notes/generated.md'):
            self.assertEqual((root / rel).read_bytes(), (self.base / rel).read_bytes(), rel)

    def test_a_source_merge_follows_a_note_that_names_only_the_claim(self):
        root = self.assert_same('source merge')
        self.assertIn(f'[[{_renames.KEEPER_STEM}#Claims|',
                      (root / 'notes/claim-alone.md').read_text(encoding='utf-8'))

    def test_a_record_edited_by_hand_a_minute_ago(self):
        def edit(root):
            # The caches and the index were made before he added this link.
            _quiet(index.build_index, root, load_fha_yaml(root))
            path = root / 'notes/nobody.md'
            path.write_text(f'# Somebody\n\n[[{TOM_STEM}|Tom]]\n', encoding='utf-8')
            (root / 'notes/new.md').write_text(f'[[{TOM_STEM}|Tom]]\n', encoding='utf-8')
        root = self.assert_same('person rename', edit)
        for rel in ('notes/nobody.md', 'notes/new.md'):
            self.assertIn(_renames.TOM_NEW_STEM, (root / rel).read_text(encoding='utf-8'))

    def test_a_file_copied_in_with_an_old_time(self):
        def copy_in(root):
            path = root / 'notes/nobody.md'
            path.write_text(f'[[{TOM_STEM}|Tom]]\n', encoding='utf-8')
            os.utime(path, (1_000_000_000, 1_000_000_000))
        root = self.assert_same('person rename', copy_in)
        self.assertIn(_renames.TOM_NEW_STEM,
                      (root / 'notes/nobody.md').read_text(encoding='utf-8'))

    def test_a_cache_that_is_missing_or_damaged(self):
        def drop(root):
            (root / '.cache/id_scan.json').unlink()

        def no_folder(root):
            shutil.rmtree(root / '.cache')

        def cut_short(root):
            path = root / '.cache/id_scan.json'
            path.write_bytes(path.read_bytes()[:200])

        def not_ids(root):
            path = root / '.cache/id_scan.json'
            raw = _lib.json.loads(path.read_text(encoding='utf-8'))
            for entry in raw['files'].values():
                entry[2] = None
            path.write_text(_lib.json.dumps(raw), encoding='utf-8')
        for prepare in (drop, no_folder, cut_short, not_ids):
            with self.subTest(prepare.__name__):
                self.assert_same('person rename', prepare)

    def test_an_index_that_is_missing_stale_or_damaged(self):
        def stale(root):
            _quiet(index.build_index, root, load_fha_yaml(root))
            conn = _lib.sqlite3.connect(root / '.cache/index.sqlite')
            with conn:
                conn.execute('DELETE FROM citations')
            conn.close()

        def damaged(root):
            (root / '.cache/index.sqlite').write_bytes(b'not a database')
        for prepare in (stale, damaged):      # the base archive has none at all
            with self.subTest(prepare.__name__):
                self.assert_same('person rename', prepare)

    def test_setting_records_aside_still_refuses_a_link_left_over(self):
        # The check `fha set-aside` makes: no link to a record that goes.
        links = _lib.rename_link_writer(self.base, load_fha_yaml(self.base), [TOM, RETIREE])
        gone = [self.base / RETIREE_FILE]
        got = _lib.plan_rename_links(self.base, links, gone=gone)
        self.assertTrue(got)
        links = _lib.rename_link_writer(self.base, load_fha_yaml(self.base), [TOM, RETIREE])
        self.assertEqual(got, _plan_by_reading_all(self.base, links, gone=gone))

    def test_a_renamed_place(self):
        def run(prepare_way):
            root = self._copy('run')
            _quiet(index.build_index, root, load_fha_yaml(root))
            _quiet(views.run_places, root)
            (root / 'notes/town.md').write_text(
                '[[fairview_l-7c1a9f4e22|the town]] [[old-name_l-7c1a9f4e22]]\n',
                encoding='utf-8')
            yaml = root / 'places/places.yaml'
            text = yaml.read_text(encoding='utf-8')
            self.assertIn('\n  name: Fairview\n', text)
            yaml.write_text(text.replace('\n  name: Fairview\n', '\n  name: Fair View\n'),
                            encoding='utf-8')
            _quiet(index.build_index, root, load_fha_yaml(root))
            out = io.StringIO()
            with prepare_way, contextlib.redirect_stdout(out):
                views.run_places(root)
            return out.getvalue(), _records(root)
        want = run(_the_plain_way())
        got = run(contextlib.nullcontext())
        self.assertEqual(got, want)
        self.assertIn('[[fair-view_l-7c1a9f4e22|the town]]', got[1]['notes/town.md'].decode())


# ── The count ────────────────────────────────────────────────────────────────

def _made_up_archive(root: Path, families: int) -> None:
    """`families` couples with a census each, all named Pryor, and Tom Hartley
    named in one source, one note and one event, however many there are."""
    def write(rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    write('fha.yaml', 'links: obsidian\n')
    write('places/places.yaml', '- id: l-7c1a9f4e22\n  name: Fairview\n')
    write(f'people/stubs/{TOM_STEM}.md',
          f'---\nid: {TOM}\nname: Thomas Edward Hartley\nliving: false\n---\n')
    write('sources/other/letter_s-zzzzzzzzz1.md',
          f'---\nid: s-zzzzzzzzz1\npeople:\n  - "[[{TOM_STEM}|Tom]]"\n---\n\n# Letter\n')
    write('notes/tom.md', f'[[{TOM_STEM}|Tom]] and [[c-zzzzzzzzz9]]\n')
    write('events/fair_e-zzzzzzzzz1.md',
          f'---\nid: e-zzzzzzzzz1\npeople:\n  - "[[{TOM_STEM}|Tom]]"\n---\n\n# Fair\n')
    for n in range(families):
        pid, sid, cid = f'p-{n:010d}', f's-{n:010d}', f'c-{n:010d}'
        write(f'people/stubs/pryor__edwin_{pid}.md',
              f'---\nid: {pid}\nname: Edwin Pryor\nliving: false\n---\n\n'
              f'In the census [[census_{sid}#Claims|{cid}]].\n')
        write(f'people/stubs/pryor__edwin_view_timeline_{pid}.md',
              f'<!-- GENERATED by fha views timeline -->\n[[pryor__edwin_{pid}|Edwin]]\n')
        write(f'sources/census/census_{sid}.md',
              f'---\nid: {sid}\npeople:\n  - "[[pryor__edwin_{pid}|Edwin]]"\n---\n\n'
              f'## Claims\n\n```yaml\n- id: {cid}\n  type: residence\n  persons: [{pid}]\n```\n')
        write(f'notes/pryor-{n}.md', f'[[pryor__edwin_{pid}|Edwin]]\n')


class OpensTests(unittest.TestCase):

    def _opened(self, families: int, verb: str) -> list[str]:
        root = Path(tempfile.mkdtemp(prefix='fha-few-opens-'))
        self.addCleanup(shutil.rmtree, root, True)
        _made_up_archive(root, families)
        _warm(root)
        # The two caches every link-writing command keeps, as a first run leaves them.
        _lib.scan_person_merge_survivors(root)
        _lib.source_alias_ids(root)
        with _records_opened(root) as opened:
            result = _quiet(VERBS[verb], root, False)
        self.assertEqual(result.exit_code, 0, _said(result))
        if verb == 'person rename':
            self.assertIn(_renames.TOM_NEW_STEM,
                          (root / 'notes/tom.md').read_text(encoding='utf-8'))
        return opened

    def test_a_rename_costs_the_same_in_an_archive_five_times_the_size(self):
        small = self._opened(20, 'person rename')
        large = self._opened(100, 'person rename')
        self.assertEqual(sorted(small), sorted(large))
        self.assertEqual([rel for rel in large if 'pryor' in rel or 'census' in rel], [])

    def test_reading_every_record_opens_each_one_once(self):
        opened = [rel for rel in self._opened(20, 'normalize-links') if rel.startswith('notes/')]
        self.assertEqual(len(opened), len(set(opened)))
        self.assertGreater(len(opened), 20)


if __name__ == '__main__':
    unittest.main()
