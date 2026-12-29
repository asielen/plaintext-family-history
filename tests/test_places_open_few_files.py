"""
test_places_open_few_files.py: `fha views places` opens only the records with
a link to a place by a name it no longer has.

An owner with thousands of letters that name Fairview waited minutes on every
`fha views places` and `fha views refresh`, though no place had a new name,
because each of those letters was opened to look for an old one. Which place
links a file holds is now kept in `.cache/place_links.json`, and whether one
is out of date is asked of that.

Two things are held here:

  * the records opened are counted: none when nothing changed, and after one
    rename only those that link the place by its old name;
  * the result is what opening every record gives. Two copies of one archive
    go through the same long series of edits, one the plain way, and after
    each edit every file and every printed line is compared. The kept file is
    carried from edit to edit, so an answer that has gone stale would show.

Temp copies throughout; the example archive itself is never written.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _lib  # noqa: E402
import index  # noqa: E402
import views  # noqa: E402
from made_up_archive import files_opened  # noqa: E402

TOWN = 'l-7c1a9f4e22'            # Fairview
MILL = 'l-zzzzzzzzz1'            # registered half way through
PAGE = f'places/fairview_{TOWN}.md'
LONG_AGO = int(time.time()) - 400_000
RECORDS = ('people/', 'sources/', 'events/', 'notes/')


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode('utf-8'))


def _swap(root: Path, rel: str, old: str, new: str) -> None:
    text = (root / rel).read_bytes().decode('utf-8')
    assert old in text, (rel, old)
    _write(root, rel, text.replace(old, new, 1))


def _rename(root: Path, old: str, new: str) -> None:
    _swap(root, 'places/places.yaml', f'\n  name: {old}\n', f'\n  name: {new}\n')


def _mode(root: Path, mode: str) -> None:
    path = root / 'fha.yaml'
    lines = [ln for ln in path.read_text(encoding='utf-8').splitlines()
             if not ln.startswith('links:')]
    _write(root, 'fha.yaml', '\n'.join([*lines, f'links: {mode}', '']))


def _archive(root: Path, *, page: bool) -> Path:
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    if not page:
        (root / PAGE).unlink()
    _mode(root, 'obsidian')
    return root


def _settle(root: Path) -> None:
    """Give each file an old time that is its content's own, as in an archive
    last written long ago (a file of the last seconds is never kept), and
    bring the index up to date."""
    for path in root.rglob('*'):
        if path.is_file() and '.cache' not in path.parts:
            when = LONG_AGO + zlib.crc32(path.read_bytes()) % 300_000
            os.utime(path, (when, when))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index.build_index(root, _lib.load_fha_yaml(root))


def _places(root: Path, **kwargs) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        result = views.run_places(root, **kwargs)
    return f'{out.getvalue()}\nexit {result.exit_code}'


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*')
            if p.is_file() and p.relative_to(root).parts[0] != '.cache'}


def _every_record(root, _stems, _keep) -> list[Path]:
    """The plain way: every record whose links are kept, needed or not."""
    return _lib.link_record_files(root)


class OpensTests(unittest.TestCase):

    def setUp(self):
        self._tmp = Path(tempfile.mkdtemp(prefix='fha-places-'))
        self.addCleanup(shutil.rmtree, self._tmp, True)

    def _opened(self, root: Path, run=_places) -> list[str]:
        with files_opened(root) as opened:
            run(root)
        return sorted(rel for rel in opened if rel.startswith(RECORDS) and rel.endswith('.md'))

    def _town_letters(self, root: Path) -> None:
        for n in range(5):
            _write(root, f'notes/letter-{n}.md', f'From [[fairview_{TOWN}|Fairview]], {n}.\n')
        _write(root, 'notes/by-id.md', f'From [[{TOWN}|Fairview]].\n')

    def test_none_when_nothing_changed_and_few_after_a_rename(self):
        for page in (False, True):
            with self.subTest(page=page):
                root = _archive(self._tmp / f'a{page}', page=page)
                self._town_letters(root)
                _settle(root)
                _places(root)
                _settle(root)       # the example's own links were put in order
                _places(root)
                self.assertEqual(self._opened(root), [])

                _rename(root, 'Fairview', 'Fair View')
                _settle(root)
                before = _files(root)
                opened = self._opened(root)
                changed = sorted(rel for rel, data in _files(root).items()
                                 if rel.startswith(RECORDS) and before.get(rel) != data)
                self.assertEqual(opened, changed)
                self.assertTrue({f'notes/letter-{n}.md' for n in range(5)} <= set(opened))
                self.assertNotIn('notes/by-id.md', opened)

    def test_refresh_opens_no_letter_for_its_place_links(self):
        root = _archive(self._tmp / 'a', page=False)
        self._town_letters(root)
        _settle(root)

        def refresh(root):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                views.run_refresh(root)
        refresh(root)
        _settle(root)
        refresh(root)
        self.assertEqual([rel for rel in self._opened(root, refresh) if 'letter-' in rel], [])

    def test_a_look_that_was_stopped_goes_on_and_misses_nothing(self):
        root = _archive(self._tmp / 'a', page=False)
        self._town_letters(root)
        _settle(root)
        real, seen = _lib._place_links_in, []

        def stop_at_the_third_letter(sub, path, raw, loose):
            seen.append(path.name)
            if sum('letter-' in name for name in seen) == 3:
                raise KeyboardInterrupt
            return real(sub, path, raw, loose)
        stems, keep = {TOWN: f'fair-view_{TOWN}'}, set()
        with mock.patch.object(_lib, '_place_links_in', stop_at_the_third_letter), \
                self.assertRaises(KeyboardInterrupt):
            _lib.records_with_stale_place_links(root, stems, keep)
        with files_opened(root) as opened:
            found = _lib.records_with_stale_place_links(root, stems, keep)
        self.assertLessEqual({f'letter-{n}.md' for n in range(5)}, {p.name for p in found})
        letters = [rel for rel in opened if 'letter-' in rel]
        self.assertEqual(len(letters), 3)      # two were read before it stopped


class SameResultTests(unittest.TestCase):

    def setUp(self):
        self._tmp = Path(tempfile.mkdtemp(prefix='fha-places-'))
        self.addCleanup(shutil.rmtree, self._tmp, True)

    def _both(self, step: str, few: Path, every: Path, edit=lambda root: None,
              run=_places, **kwargs) -> str:
        said = []
        for root, way in ((few, contextlib.nullcontext()),
                          (every, mock.patch.object(
                              views, 'records_with_stale_place_links', _every_record))):
            edit(root)
            _settle(root)
            with way:
                said.append(run(root, **kwargs))
        self.assertEqual(said[0], said[1], step)
        got, want = _files(few), _files(every)
        self.assertEqual(sorted(got), sorted(want), step)
        for rel, data in want.items():
            self.assertEqual(got[rel], data, f'{step}: {rel}')
        return said[0]

    def _series(self, page: bool) -> None:
        few, every = (_archive(self._tmp / f'{name}{page}', page=page) for name in 'fe')

        def forms(root):
            old = f'an-old-name_{TOWN}'
            _write(root, 'notes/forms.md', '\n\n'.join((
                '# Forms', f'[[{old}|the town]]', f'[[{old}]]', f'![[{old}]]', f'[[{TOWN}]]',
                f'[[ {old} |spaced]]', f'[[{old}#History|its history]]', f'`[[{old}|code]]`',
                f'[[{old.upper()}|shouted]]', f'[[FAIRVIEW_{TOWN}|other case]]',
                f'| a | b |\n| --- | --- |\n| x | [[{old}\\|town]] |',
                f'```\n[[{old}|fenced]]\n```',
                f'<!-- GENERATED-BEGIN x -->\n[[{old}|listed]]\n<!-- GENERATED-END x -->',
                f'[[old-mill_{MILL}|the mill]] nobody registered yet', '')))
            _write(root, 'notes/windows.md', f'# W\r\n\r\n[[{old}|town]]\r\n')
            (root / 'notes/latin.md').write_bytes(f'Caf\xe9 [[{old}|town]]\n'.encode('latin-1'))
            _write(root, 'notes/_TEMPLATE.x.md', f'[[{old}|town]]\n')
            _write(root, 'notes/generated.md', f'<!-- GENERATED by hand -->\n[[{old}|town]]\n')
            _write(root, 'events/fair_e-zzzzzzzzz1.md',
                   f'---\nid: e-zzzzzzzzz1\ntitle: Fair\nplace: "[[{old}|Fairview]]"\n---\n\n# Fair\n')
            _write(root, 'sources/other/ledger_s-zzzzzzzzz2.md',
                   f'---\nid: s-zzzzzzzzz2\ntitle: Ledger\nsource_type: other\nplaces:\n'
                   f'  - "[[{old}|Fairview]]"\n---\n\n# Ledger\n')

        def own_file(root):
            _write(root, f'notes/town-research_{TOWN}.md', '# My notes on the town\n')
            _write(root, 'notes/to-mine.md', f'See [[town-research_{TOWN}|my notes]].\n')

        def register_mill(root):
            path = 'places/places.yaml'
            _write(root, path, (root / path).read_text(encoding='utf-8')
                   + f'- id: {MILL}\n  name: Mill\n')

        def damage(root):
            cache = root / '.cache' / _lib.PLACE_LINKS_CACHE
            if cache.exists():
                cache.write_bytes(cache.read_bytes()[:100])

        def nonsense(root):
            cache = root / '.cache' / _lib.PLACE_LINKS_CACHE
            if cache.exists():
                raw = _lib.json.loads(cache.read_text(encoding='utf-8'))
                for entry in raw['files'].values():
                    entry[2] = None
                cache.write_text(_lib.json.dumps(raw), encoding='utf-8')

        def drop(root):
            for name in (_lib.PLACE_LINKS_CACHE, 'id_scan.json'):
                (root / '.cache' / name).unlink(missing_ok=True)

        def stopped(root):
            """A run that is stopped at its third record."""
            real, left = views.write_text_exact_atomic, [2]

            def write(path, text):
                if path.parent.name != 'places' and path.suffix == '.md':
                    if not left[0]:
                        raise KeyboardInterrupt
                    left[0] -= 1
                return real(path, text)
            with mock.patch.object(views, 'write_text_exact_atomic', write), \
                    self.assertRaises(KeyboardInterrupt):
                _places(root)
            return ''

        def refused(root):
            """A run that one record will not let itself be written by."""
            real = views.write_text_exact_atomic

            def write(path, text):
                if path.name == 'forms.md':
                    raise PermissionError(13, 'Permission denied')
                return real(path, text)
            with mock.patch.object(views, 'write_text_exact_atomic', write):
                return _places(root)

        def both(step, edit=lambda root: None, **kwargs):
            return self._both(step, few, every, edit, **kwargs)

        both('the first run')
        both('nothing changed')
        self.assertIn('would re-point', both('a preview', forms, dry_run=True))
        self.assertIn('re-point', both('old names written by hand'))
        both('nothing changed again')
        both('a preview of a rename', lambda r: _rename(r, 'Fairview', 'Fair View'), dry_run=True)
        self.assertIn('re-point', both('the rename'))
        both('back again, stopped half way',
             lambda r: _rename(r, 'Fair View', 'Fairview'), run=stopped)
        self.assertIn('re-point', both('the rest of it'))
        self.assertIn('could not update', both(
            'a record that is held open', lambda r: _rename(r, 'Fairview', 'New Fairview'),
            run=refused))
        self.assertIn('forms.md', both('it is free now'))
        both('his own file about the town', own_file)
        self.assertIn('to-mine.md', both(
            'his file is gone', lambda r: (r / f'notes/town-research_{TOWN}.md').unlink()))
        self.assertIn('forms.md', both('a place gets its first note', register_mill))
        both('IDs from now on', lambda r: _mode(r, 'id'))
        both('a rename meanwhile', lambda r: _rename(r, 'Mill', 'Old Stone Mill'))
        self.assertIn('forms.md', both('file names again', lambda r: _mode(r, 'obsidian')))
        both('the place is taken out',
             lambda r: _swap(r, 'places/places.yaml', MILL, 'l-zzzzzzzzz9'))
        both('and put back under another name',
             lambda r: _swap(r, 'places/places.yaml', f'l-zzzzzzzzz9\n  name: Old Stone Mill',
                             f'{MILL}\n  name: Grist Mill'))
        both('a record copied in', lambda r: _write(
            r, 'notes/copied/in.md', f'[[fairview_{TOWN}|town]]\n'))
        for prepare in (damage, nonsense, drop):
            names = [n for n in ('Grist Mill', 'Water Mill')
                     if f'name: {n}\n' in (few / 'places/places.yaml').read_text('utf-8')]
            [now] = names
            new = 'Water Mill' if now == 'Grist Mill' else 'Grist Mill'

            def edit(root):
                _rename(root, now, new)
                prepare(root)
            self.assertIn('forms.md', both(prepare.__name__, edit))

    def test_a_town_with_a_generated_note(self):
        self._series(page=False)

    def test_a_town_with_a_page_of_his_own(self):
        self._series(page=True)


if __name__ == '__main__':
    unittest.main()
