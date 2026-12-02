"""
test_event_obsidian.py: an owner who works in Obsidian (`links: obsidian`)
sees the Hartley-Cole wedding as one note joined to Thomas, Margaret, the
newspaper notice and the claim it records, and those joins survive every
rename, merge and fix the tools make (SPEC §12, §15a, §18; TOOLING §3e).

Covered here:
  * the link form: an event's `people:`, `subjects:`, `sources:` and
    `place:` name the records' files, its `claims:` name each claim's
    source opened at its Claims section, and a link to the event names the
    event's file and shows its title;
  * lint W161 reads events/ as it reads every other record tree;
  * each tool that renames, merges or removes a record file leaves no event
    link pointing at a file that is gone: `fha person rename`, `fha confirm
    merge`, `fha source merge`, `fha lint --fix-ids`, `fha views places`
    after a place is renamed, and `fha normalize-links` after an event file
    is renamed by hand;
  * `fha confirm merge` re-points an event's subjects: and people: in
    either link mode, as it does a source's people:;
  * `Events.base`: written with the other tables in a new notes/obsidian/,
    given once to an archive that already has the folder, never put back
    after the owner deletes it, never written over;
  * the family canvases carry a card for each event someone on the board is
    a subject of, joined to them.

Temp copies throughout; the example archive itself is never written.
"""

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib  # noqa: E402
import confirm  # noqa: E402
import index as index_mod  # noqa: E402
import lint  # noqa: E402
import normalize_links  # noqa: E402
import person  # noqa: E402
import source  # noqa: E402
import views  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402

WEDDING = 'e-5h4rq3mh5j'
WEDDING_FILE = f'events/hartley-cole-wedding_{WEDDING}.md'
WEDDING_STEM = f'hartley-cole-wedding_{WEDDING}'
TOM = 'p-de957bcda1'
TOM_STEM = 'hartley__thomas_edward_p-de957bcda1'
TOM_NEW_STEM = 'hartley__thomas_e_p-de957bcda1'
MARGARET = 'p-cd795c61e0'
CALVIN = 'p-fa7541e871'
NOTICE = 's-ea61339378'
FAMILY_NOTES = 's-fa1234567b'
FAMILY_NOTES_STEM = 'hartley-family-notes_s-fa1234567b'
RETIREE = 's-fb2345678c'
WEDDING_CLAIM = 'c-60730c8524'
PLACE = 'l-7c1a9f4e22'
NOTE = 'notes/wedding-notes.md'
FOLDER = Path('notes') / 'obsidian'
BASES_NOTE = Path('.fha') / 'obsidian-bases.txt'
HARTLEY = '040 Thomas Edward Hartley'

_LINK_RE = re.compile(r'\[\[([^\[\]|#]+?)(?:#[^\[\]|]*)?(?:\\?\|[^\[\]]*)?\]\]')


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _copy_example(dest: Path) -> Path:
    shutil.copytree(ROOT / 'example-archive', dest,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    # These tests follow Fairview's generated note; the example archive's
    # page for Fairview (test_place_pages.py) would take the note's place.
    (dest / 'places' / 'fairview_l-7c1a9f4e22.md').unlink()
    return dest


def _set_mode(root: Path, mode) -> None:
    path = root / 'fha.yaml'
    text = re.sub(r'(?m)^links:.*\n', '', path.read_text(encoding='utf-8'))
    if mode is not None:
        text += f'\nlinks: {mode}\n'
    path.write_text(text, encoding='utf-8')


def _index(root: Path) -> None:
    _quiet(index_mod.build_index, root, load_fha_yaml(root))


def _codes(root: Path, code: str) -> list:
    findings, _registry = _quiet(lint._run_lint_core, root, load_fha_yaml(root))
    return [f for f in findings if f.code == code]


def _stems(root: Path) -> set[str]:
    return {p.stem for p in root.rglob('*.md') if '.cache' not in p.parts}


def _stem_of(root: Path, rid: str) -> str:
    return next(p.stem for p in root.rglob(f'*_{rid}.md') if 'people' in p.parts
                or 'sources' in p.parts or 'events' in p.parts)


def _frontmatter(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding='utf-8').split('---', 2)[1])


def _event_text(root: Path) -> str:
    return (root / WEDDING_FILE).read_text(encoding='utf-8')


class _Base(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-event-obs-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def obsidian(self, name='a') -> Path:
        """The example archive in Obsidian mode, links in the file-name form,
        with a note that links the wedding."""
        root = _copy_example(self.tmp / name)
        _set_mode(root, 'obsidian')
        (root / NOTE).write_text(
            f'# The wedding\n\nSee [[{WEDDING}]] for the day itself.\n', encoding='utf-8')
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        return root

    def assert_no_dangling_event_link(self, root: Path):
        """Every file-name link in an event file, and every link to an event,
        names a file that is there; lint finds nothing Obsidian cannot follow."""
        stems = _stems(root)
        for path in sorted((root / 'events').glob('*.md')) + [root / NOTE]:
            if not path.exists():
                continue
            for m in _LINK_RE.finditer(path.read_text(encoding='utf-8')):
                target = m.group(1).rstrip('\\').strip()
                if '_' in target and _lib.id_type_of(target.rsplit('_', 1)[-1]):
                    self.assertIn(target, stems, f'{path.name}: {m.group(0)}')
        found = [(Path(f.path).name, f.message) for f in _codes(root, 'W161')
                 if 'events' in Path(f.path).parts or Path(f.path).name == Path(NOTE).name]
        self.assertEqual(found, [])


# ── The link form ────────────────────────────────────────────────────────────

class LinkFormTests(_Base):

    def test_every_event_link_names_a_file_obsidian_can_follow(self):
        root = self.obsidian()
        fm = _frontmatter(root / WEDDING_FILE)
        self.assertEqual(fm['subjects'], [f'[[{TOM_STEM}|Thomas Edward Hartley]]',
                                          f'[[{_stem_of(root, MARGARET)}|Margaret A. Cole]]'])
        self.assertIn(f'[[{_stem_of(root, NOTICE)}|Marriage notice, Fairview Champion]]',
                      fm['sources'])
        self.assertIn(f'[[{TOM_STEM}|Thomas Edward Hartley]]', fm['people'])
        # A place keeps its ID form until its place note exists (SPEC §18).
        self.assertEqual(fm['place'], f'[[{PLACE}|Fairview]]')
        # A claim has no file: its link opens the claim's source at Claims.
        holder = _lib.locate_claim_records(root, [WEDDING_CLAIM])[WEDDING_CLAIM][0]
        self.assertEqual(fm['claims'], [f'[[{holder.stem}#Claims|{WEDDING_CLAIM}]]'])
        # The readers still see the same members.
        event = _lib.read_event(root / WEDDING_FILE)
        self.assertEqual(event.claims, [WEDDING_CLAIM])
        self.assertEqual([_lib.normalize_id(s) for s in event.subjects], [TOM, MARGARET])

    def test_a_link_to_the_event_names_its_file_and_shows_its_id(self):
        # An event's title can name a living guest, and a withheld event
        # leaves no trace on a shared surface (SPEC §21a); the display a tool
        # writes is the ID, which every reader takes as no display at all.
        root = self.obsidian()
        note = (root / NOTE).read_text(encoding='utf-8')
        self.assertIn(f'[[{WEDDING_STEM}|{WEDDING}]]', note)
        self.assertNotIn('Hartley-Cole wedding', note)

    def test_normalizing_a_profile_puts_no_event_title_on_the_site(self):
        """A biography that links a wedding, normalized for Obsidian, never
        prints the code as words. The wedding is shown on the shared site, so
        the link reads as the shared reader's public title and opens its page
        (step 6b); a withheld event's would read as nothing
        (tests/test_event_privacy.py)."""
        import importlib.util
        # `import site` would find the stdlib module, which is already loaded.
        spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
        site_mod = sys.modules.get('fha_site') or importlib.util.module_from_spec(spec)
        if 'fha_site' not in sys.modules:
            sys.modules['fha_site'] = site_mod
            spec.loader.exec_module(site_mod)
        root = _copy_example(self.tmp / 'site')
        _set_mode(root, 'obsidian')
        profile = next((root / 'people').rglob(f'{TOM_STEM}.md'))
        text = profile.read_text(encoding='utf-8')
        profile.write_text(text.replace(
            '## Biography\n', f'## Biography\n\nThe family later gathered for [[{WEDDING}]].\n', 1),
            encoding='utf-8')
        self.assertIn(WEDDING, profile.read_text(encoding='utf-8'))
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        line = next(ln for ln in profile.read_text(encoding='utf-8').splitlines()
                    if ln.startswith('The family later gathered for'))
        self.assertEqual(line, f'The family later gathered for [[{WEDDING_STEM}|{WEDDING}]].')
        _index(root)
        out = self.tmp / 'site-out'
        _quiet(site_mod.run_site, root, out, linked=False)
        page = (out / 'persons' / f'{TOM}.html').read_text(encoding='utf-8')
        self.assertIn(f'The family later gathered for <a href="../events/{WEDDING}.html">'
                      'Hartley-Cole wedding</a>.', page)
        self.assertNotIn(f'gathered for {WEDDING}', page)

    def test_event_new_and_add_write_the_obsidian_form(self):
        """A record the owner starts with `fha event new` and grows with `fha
        event add --claim` links the way the rest of his vault does: people
        and sources by file name, each claim at its source's Claims section."""
        import event as event_mod
        root = self.obsidian()
        _index(root)
        parentage, census = 'c-2e6b1f9c45', 'c-bdfbce2a11'
        result = _quiet(event_mod.run_event_new, root, title='Hartley christening',
                        kind='baptism', subjects=[TOM], claims=[parentage])
        self.assertEqual(result.data.get('status'), 'ok', result.messages)
        path = next((root / 'events').glob(f"*_{result.data['event_id']}.md"))
        _index(root)
        result = _quiet(event_mod.run_event_add, root, result.data['event_id'], claims=[census])
        self.assertEqual(result.data.get('status'), 'ok', result.messages)
        fm = _frontmatter(path)
        self.assertIn(f'[[{TOM_STEM}|Thomas Edward Hartley]]', fm['subjects'])
        holders = _lib.locate_claim_records(root, [parentage, census])
        self.assertEqual(sorted(fm['claims']), sorted(
            [f'[[{holders[parentage][0].stem}#Claims|{parentage}]]',
             f'[[{holders[census][0].stem}#Claims|{census}]]']))
        self.assertIn(f'[[{holders[census][0].stem}', ' '.join(fm.get('sources') or []))
        self.assertNotIn('[[p-', path.read_text(encoding='utf-8'))
        self.assertNotIn('[[c-', path.read_text(encoding='utf-8'))
        self.assertNotIn('[[s-', path.read_text(encoding='utf-8'))
        self.assert_no_dangling_event_link(root)

    def test_lint_warns_about_an_id_link_in_an_event_file(self):
        root = self.obsidian()
        self.assert_no_dangling_event_link(root)
        path = root / WEDDING_FILE
        path.write_text(path.read_text(encoding='utf-8').replace(
            f'[[{TOM_STEM}|Thomas Edward Hartley]]', f'[[{TOM}|Thomas Edward Hartley]]', 1),
            encoding='utf-8')
        self.assertTrue([f for f in _codes(root, 'W161') if Path(f.path) == path])

    def test_id_mode_writes_the_id_form(self):
        root = _copy_example(self.tmp / 'id')
        before = _event_text(root)
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        self.assertEqual(_event_text(root), before)
        writer = _lib.link_writer(root)
        self.assertEqual(writer.link(WEDDING), f'[[{WEDDING}]]')


# ── Renames, merges and fixes ────────────────────────────────────────────────

class RenameTests(_Base):

    def test_person_rename(self):
        root = self.obsidian()
        result = person.run_rename(root, TOM, 'Thomas E. Hartley')
        self.assertEqual(result.data['status'], 'ok')
        text = _event_text(root)
        self.assertNotIn(TOM_STEM, text)
        self.assertIn(f'[[{TOM_NEW_STEM}|Thomas Edward Hartley]]', text)
        self.assert_no_dangling_event_link(root)

    def test_confirm_merge_points_the_event_at_the_survivor(self):
        root = self.obsidian()
        path = root / WEDDING_FILE
        calvin_stem = _stem_of(root, CALVIN)
        path.write_text(path.read_text(encoding='utf-8').replace(
            'sources:\n', f'  - "[[{calvin_stem}|Calvin George Hartley]]"\nsources:\n', 1),
            encoding='utf-8')
        result = confirm.run_confirm_merge(root, person_merged=CALVIN, into=TOM,
                                           reason='one person')
        self.assertEqual(result.data['status'], 'ok')
        self.assertNotIn(calvin_stem, _event_text(root))
        # The survivor was already there, so the list names him once.
        self.assertEqual(_frontmatter(path)['people'].count(
            f'[[{TOM_STEM}|Thomas Edward Hartley]]'), 1)
        self.assert_no_dangling_event_link(root)

    def test_confirm_merge_in_id_mode_repoints_subjects_and_people(self):
        root = _copy_example(self.tmp / 'id')
        path = root / WEDDING_FILE
        path.write_text(path.read_text(encoding='utf-8').replace(
            f'  - "[[{MARGARET}|Margaret A. Cole]]"\npeople:',
            f'  - "[[{MARGARET}|Margaret A. Cole]]"\n  - "[[{CALVIN}|Calvin]]"\npeople:', 1),
            encoding='utf-8')
        result = confirm.run_confirm_merge(root, person_merged=CALVIN, into=TOM,
                                           reason='one person')
        self.assertEqual(result.data['status'], 'ok')
        self.assertEqual(result.data['relinked_events'], 1)
        fm = _frontmatter(path)
        self.assertNotIn(CALVIN, _event_text(root))
        self.assertEqual(fm['subjects'], [f'[[{TOM}|Thomas Edward Hartley]]',
                                          f'[[{MARGARET}|Margaret A. Cole]]'])

    def test_source_merge(self):
        root = self.obsidian()
        retiree_stem = _stem_of(root, RETIREE)
        path = root / WEDDING_FILE
        path.write_text(path.read_text(encoding='utf-8').replace(
            'claims:\n', f'  - "[[{retiree_stem}|s-fb2345678c]]"\nclaims:\n', 1),
            encoding='utf-8')
        retiree_file = next(root.rglob(f'{retiree_stem}.md'))
        cid = re.search(r'id: (c-\w+)', retiree_file.read_text(encoding='utf-8')).group(1)
        path.write_text(path.read_text(encoding='utf-8').replace(
            'created:', f'  - "[[{retiree_stem}#Claims|{cid}]]"\ncreated:', 1), encoding='utf-8')
        result = source.run_source_merge(root, load_fha_yaml(root), FAMILY_NOTES, RETIREE)
        self.assertEqual(result.data['status'], 'ok')
        text = _event_text(root)
        self.assertNotIn(retiree_stem, text)
        self.assertIn(f'[[{FAMILY_NOTES_STEM}#Claims|{cid}]]', text)
        self.assert_no_dangling_event_link(root)

    def test_fix_ids(self):
        root = self.obsidian()
        album = root / 'sources/other/grandmas-album.md'
        album.write_text('---\ntitle: Grandma album\nsource_type: other\n---\n\n'
                         '# Grandma album\n\n## Notes\n\nPhotos.\n', encoding='utf-8')
        path = root / WEDDING_FILE
        path.write_text(path.read_text(encoding='utf-8').replace(
            'claims:\n', '  - "[[grandmas-album]]"\nclaims:\n', 1), encoding='utf-8')
        _quiet(lint.run_lint, root, load_fha_yaml(root), fix_ids=True)
        stem = next((root / 'sources/other').glob('grandmas-album_s-*.md')).stem
        self.assertIn(f'[[{stem}|grandmas-album]]', _event_text(root))
        self.assert_no_dangling_event_link(root)

    def test_views_places_follows_a_renamed_place(self):
        root = self.obsidian()
        _index(root)
        _quiet(views.run_places, root)
        # The notes exist now, so the place link takes the file-name form.
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        old = next((root / 'places').glob(f'*_{PLACE}.md')).stem
        self.assertIn(f'[[{old}|Fairview]]', _event_text(root))
        registry = root / 'places' / 'places.yaml'
        text = registry.read_text(encoding='utf-8')
        registry.write_text(re.sub(r'(?m)^(\s*name:\s*)Fairview\s*$', r'\1Fairview Township',
                                   text, count=1), encoding='utf-8')
        _index(root)
        _quiet(views.run_places, root)
        new = next((root / 'places').glob(f'*_{PLACE}.md')).stem
        self.assertNotEqual(old, new)
        self.assertIn(f'[[{new}|Fairview]]', _event_text(root))
        self.assert_no_dangling_event_link(root)

    def test_normalize_links_follows_an_event_file_renamed_by_hand(self):
        root = self.obsidian()
        old = root / WEDDING_FILE
        new = old.with_name(f'thomas-and-margaret-wed_{WEDDING}.md')
        old.rename(new)
        self.assertTrue([f for f in _codes(root, 'W161')
                         if Path(f.path).name == Path(NOTE).name])
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        self.assertIn(f'[[{new.stem}|{WEDDING}]]',
                      (root / NOTE).read_text(encoding='utf-8'))
        self.assertEqual([f for f in _codes(root, 'W161')
                          if Path(f.path).name == Path(NOTE).name], [])


# ── Events.base ──────────────────────────────────────────────────────────────

class EventsBaseTests(_Base):

    def _archive(self, name='b') -> Path:
        root = _copy_example(self.tmp / name)
        _set_mode(root, 'obsidian')
        _index(root)
        return root

    def test_a_new_folder_gets_all_four_tables(self):
        root = self._archive()
        _quiet(views.run_places, root)
        self.assertEqual(sorted(p.name for p in (root / FOLDER).glob('*.base')),
                         ['Events.base', 'People.base', 'Places.base', 'Sources.base'])
        self.assertEqual((root / FOLDER / 'Events.base').read_bytes(),
                         (ROOT / 'tools/templates/obsidian/Events.base').read_bytes())

    def test_an_archive_already_in_obsidian_mode_gets_it_once(self):
        root = self._archive()
        folder = root / FOLDER
        folder.mkdir(parents=True)
        # Before events: the owner kept People.base and deleted the others.
        (folder / 'People.base').write_text('# mine\n', encoding='utf-8')
        _quiet(views.run_refresh, root)
        self.assertEqual(sorted(p.name for p in folder.glob('*.base')),
                         ['Events.base', 'People.base'])
        self.assertEqual((folder / 'People.base').read_text(encoding='utf-8'), '# mine\n')
        (folder / 'Events.base').unlink()
        _quiet(views.run_refresh, root)
        _quiet(views.run_places, root)
        self.assertFalse((folder / 'Events.base').exists())

    def test_the_owners_own_events_table_is_never_written_over(self):
        root = self._archive()
        folder = root / FOLDER
        folder.mkdir(parents=True)
        (folder / 'Events.base').write_text('# my events\n', encoding='utf-8')
        _quiet(views.run_places, root)
        self.assertEqual((folder / 'Events.base').read_text(encoding='utf-8'), '# my events\n')
        (folder / 'Events.base').unlink()
        _quiet(views.run_places, root)
        self.assertFalse((folder / 'Events.base').exists())

    def test_dry_run_and_id_mode_write_nothing(self):
        root = self._archive()
        (root / FOLDER).mkdir(parents=True)
        _quiet(views.run_places, root, dry_run=True)
        self.assertFalse((root / FOLDER / 'Events.base').exists())
        self.assertFalse((root / BASES_NOTE).exists())
        _set_mode(root, 'id')
        _quiet(views.run_refresh, root)
        self.assertFalse((root / FOLDER / 'Events.base').exists())

    def test_the_table_reads_the_event_fields(self):
        doc = yaml.safe_load((ROOT / 'tools/templates/obsidian/Events.base')
                             .read_text(encoding='utf-8'))
        fields = set()
        for v in doc['views']:
            fields |= set(v.get('order', []))
        fm = _frontmatter(ROOT / 'example-archive' / WEDDING_FILE)
        for key in fields:
            self.assertIn(key.split('.', 1)[1], set(fm) | {'place'}, key)


# ── Family canvases ──────────────────────────────────────────────────────────

class CanvasTests(_Base):

    def test_the_wedding_is_a_card_joined_to_the_couple(self):
        root = _copy_example(self.tmp / 'c')
        _set_mode(root, 'obsidian')
        _index(root)
        result = _quiet(views.run_canvas, root)
        self.assertEqual(result.exit_code, 0)
        data = json.loads((root / FOLDER / 'canvas' / f'{HARTLEY}.canvas')
                          .read_text(encoding='utf-8'))
        card = next(n for n in data['nodes'] if n['id'] == f'n-{WEDDING}')
        self.assertEqual(card['type'], 'file')
        self.assertEqual(card['file'], WEDDING_FILE)
        family_rows = [n['y'] for n in data['nodes']
                       if n['id'].startswith('n-p-')]
        self.assertGreater(card['y'], max(family_rows))
        joined = sorted(e['fromNode'] for e in data['edges'] if e['toNode'] == card['id'])
        self.assertEqual(joined, sorted([f'n-{TOM}', f'n-{MARGARET}']))
        # Every edge still lands on a card.
        ids = {n['id'] for n in data['nodes']}
        for e in data['edges']:
            self.assertIn(e['fromNode'], ids)
            self.assertIn(e['toNode'], ids)


if __name__ == '__main__':
    unittest.main()
