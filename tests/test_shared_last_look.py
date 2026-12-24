"""
test_shared_last_look.py - someone marked living, or a record made private,
while a shared build runs never goes out with it (SPEC §21; TOOLING §12, "The
last look").

What the owner notices: he marks Walter Briggs living while the family site
is being built. The build then stops, says so by name, and leaves the site he
already has as it was; the same command makes it again with the change. An
ordinary edit stops nothing.

The mechanism: just before a finished build goes in place,
`site_changes.privacy_changes` lists the record folders again and opens only
the files whose size or time moved since the build began. The builds here are
changed half way by a hook on the first person page they write.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
import site_changes  # noqa: E402
from example_site import example_copy  # noqa: E402
from fha import _load_site_module  # noqa: E402
from site_equivalence import full_build_files, site_differences, site_files  # noqa: E402

site = _load_site_module()

WALTER = 'people/stubs/briggs__walter_p-2aq2cn4t5n.md'
JAMES = 'people/002 James Robert Bradford [Alex]/bradford__james_robert_p-2b3c4d5e6f.md'
CAROL = 'people/stubs/simmons__carol_anne_p-3c4d5e6f7g.md'
BIBLE = 'sources/other/castle-family-bible-register_s-7xzcj5506r.md'
WEDDING = 'events/hartley-cole-wedding_e-5h4rq3mh5j.md'
STORY = 'notes/narratives/how-the-hartleys-came-to-fairview.md'
FAIRVIEW = 'places/fairview_l-7c1a9f4e22.md'
PLACES = 'places/places.yaml'
FENCE = '\n<!-- private -->\nHe never spoke of it.\n<!-- /private -->\n'

_OPENED: list[str] | None = None


def _on_open(event, args):
    if _OPENED is not None and event == 'open' and isinstance(args[0], (str, os.PathLike)):
        _OPENED.append(os.fspath(args[0]).replace('\\', '/'))


sys.addaudithook(_on_open)      # sees every file Python opens; cannot be taken off


@contextlib.contextmanager
def files_opened(root: Path):
    """The archive's record files opened inside the `with`, each once."""
    global _OPENED
    _OPENED, found = [], set()
    try:
        yield found
    finally:
        base = root.as_posix() + '/'
        found.update(p[len(base):] for p in _OPENED if p.startswith(base) and '/.cache/' not in p)
        _OPENED = None


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def change(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding='utf-8')
    assert old in text, (path, old)
    path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')


def half_way(edit):
    """A patch: the first person page a build writes comes after `edit()`."""
    real = site._SiteBuilder.build_person_page
    done = []

    def page(self, pid):
        if not done:
            done.append(pid)
            edit()
        return real(self, pid)
    return unittest.mock.patch.object(site._SiteBuilder, 'build_person_page', page)


class _SiteCase(unittest.TestCase):
    """A copy of the built example archive with its shared site."""

    def setUp(self):
        self.root, self.out = example_copy(site)
        self.addCleanup(shutil.rmtree, self.root.parent, True)
        self.before = site_files(self.out)

    def reindex(self):
        _quiet(index_mod.build_index, self.root, {})

    def mark_walter_living(self):
        change(self.root / WALTER, 'living: false', 'living: true')

    def assert_says_what_changed(self, result):
        self.assertEqual(result['status'], 'made-private', result['messages'])
        text = result['messages'][-1]
        self.assertIn('Walter Briggs (p-2aq2cn4t5n) is now marked living', text)
        self.assertIn('Run `fha index`, then the same command again', text)
        return text


class WholeBuildTests(_SiteCase):

    def test_the_build_stops_and_the_site_in_place_is_left_as_it_was(self):
        with half_way(self.mark_walter_living):
            result = _quiet(site.run_site, self.root, self.out)
        text = self.assert_says_what_changed(result)
        self.assertIn('was left as it was', text)
        self.assertFalse(result.ok)
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(site_differences(site_files(self.out), self.before), [])

        # Nothing vouches for the stopped build: not `--swap`, not a stamp.
        self.assertIsNone(site_changes.load_manifest(self.root, self.out))
        self.assertEqual(_quiet(site.run_site, self.root, self.out, swap=True)['status'], 'no-swap')

        # The same command makes the site as things stand now.
        self.reindex()
        again = _quiet(site.run_site, self.root, self.out, changed=True)
        self.assertEqual(again['status'], 'ok', again['messages'])
        now = site_files(self.out)
        self.assertEqual(site_differences(now, full_build_files(site, self.root, self.out)), [])
        self.assertNotIn('persons/p-2aq2cn4t5n.html', now)

    def test_an_edit_that_updates_the_index_too_needs_only_the_same_command(self):
        def edit():
            self.mark_walter_living()
            self.reindex()
        with half_way(edit):
            result = _quiet(site.run_site, self.root, self.out)
        self.assertEqual(result['status'], 'made-private', result['messages'])
        self.assertIn('Run the same command again', result['messages'][-1])

    def test_an_ordinary_edit_does_not_stop_the_build(self):
        with half_way(lambda: change(self.root / WALTER, '## Biography\n',
                                     '## Biography\nHe kept bees.\n\n')):
            result = _quiet(site.run_site, self.root, self.out)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertTrue(result['swapped'])

    def test_the_private_preview_is_never_stopped(self):
        out = self.root.parent / 'preview'
        with half_way(self.mark_walter_living):
            result = _quiet(site.run_site, self.root, out, linked=True)
        self.assertEqual(result['status'], 'ok', result['messages'])

    def test_a_new_fence_alone_is_gone_from_the_next_build(self):
        words = 'Returning to Fairview, James taught history'
        self.assertIn(words.encode(), self.before['persons/p-2b3c4d5e6f.html'])
        with half_way(lambda: change(self.root / JAMES, words, f'<!-- private -->{words}<!-- /private -->')):
            result = _quiet(site.run_site, self.root, self.out)
        self.assertEqual(result['status'], 'made-private', result['messages'])
        self.assertIn('James Robert Bradford (p-2b3c4d5e6f) has a new or changed private part',
                      result['messages'][-1])
        self.reindex()
        _quiet(site.run_site, self.root, self.out, changed=True)
        now = site_files(self.out)
        self.assertNotIn(words.encode(), now['persons/p-2b3c4d5e6f.html'])
        self.assertEqual(site_differences(now, full_build_files(site, self.root, self.out)), [])


class QuickBuildTests(_SiteCase):

    def test_a_quick_build_stops_and_leaves_no_stamp(self):
        change(self.root / JAMES, '## Biography\n', '## Biography\nHe kept bees.\n\n')
        self.reindex()
        with half_way(self.mark_walter_living):
            result = _quiet(site.run_site, self.root, self.out, changed=True)
        text = self.assert_says_what_changed(result)
        # It writes in place, so it says so, and the folder says so too.
        self.assertIn('marked as not ready to share', text)
        self.assertTrue((self.out / site_changes.NOT_READY_FILE).is_file())
        self.assertIsNone(site_changes.load_manifest(self.root, self.out))

        self.reindex()
        again = _quiet(site.run_site, self.root, self.out, changed=True)
        self.assertEqual(again['status'], 'ok', again['messages'])
        self.assertIsNone(again.get('up_to_date'))
        self.assertFalse((self.out / site_changes.NOT_READY_FILE).exists())
        self.assertEqual(site_differences(site_files(self.out),
                                          full_build_files(site, self.root, self.out)), [])


class BothSitesTests(_SiteCase):

    def test_both_stops_before_either_site_changes(self):
        preview = self.out.parent / 'site-linked'
        with half_way(self.mark_walter_living):
            result = _quiet(site.run_both, self.root, self.out, preview)
        self.assert_says_what_changed({**result['shared'],
                                       'messages': result['shared']['messages'][:-1]})
        self.assertIn('private preview was not built', result['shared']['messages'][-1])
        self.assertEqual(result['status'], 'made-private')
        self.assertIsNone(result['linked'])
        self.assertFalse(preview.exists())
        self.assertEqual(site_differences(site_files(self.out), self.before), [])

        self.reindex()
        again = _quiet(site.run_both, self.root, self.out, preview, changed=True)
        self.assertEqual(again['status'], 'ok')
        self.assertNotIn('persons/p-2aq2cn4t5n.html', site_files(self.out))
        self.assertIn('persons/p-2aq2cn4t5n.html', site_files(preview))


class WhatStopsABuildTests(unittest.TestCase):
    """One prepared build, held against one edit at a time."""

    @classmethod
    def setUpClass(cls):
        cls.root, out = example_copy(site)
        cls.addClassCleanup(shutil.rmtree, cls.root.parent, True)
        # A place inside Fairview, and a fence that is there from the start.
        with (cls.root / PLACES).open('a', encoding='utf-8', newline='\n') as fh:
            fh.write('- id: l-zz11111111\n  name: Fairview depot\n  within: l-7c1a9f4e22\n'
                     '  restricted: false\n')
        with (cls.root / BIBLE).open('a', encoding='utf-8', newline='\n') as fh:
            fh.write('\n## Notes\nA family register.\n' + FENCE)
        _quiet(index_mod.build_index, cls.root, {})
        conn = site.open_index_db(cls.root, site._REQUIRED_TABLES)
        cls.builder = site._SiteBuilder(conn, cls.root, site.load_fha_yaml(cls.root), out, linked=False)
        cls.addClassCleanup(conn.close)
        cls.addClassCleanup(cls.builder.close)
        _quiet(cls.builder.prepare)
        _quiet(cls.builder._story_views)
        cls.start = site_changes.privacy_start(conn)
        cls.began = site_changes.scan_inputs(cls.root)

    def look(self, edit) -> list[str]:
        """What the last look says after `edit(root)`, which is then undone."""
        with tempfile.TemporaryDirectory() as tmp:
            kept = Path(tmp) / 'kept'
            for top in ('people', 'sources', 'places', 'events', 'notes'):
                shutil.copytree(self.root / top, kept / top)
            try:
                edit(self.root)
                return site_changes.privacy_changes(self.builder, self.began, self.start)
            finally:
                for top in ('people', 'sources', 'places', 'events', 'notes'):
                    shutil.rmtree(self.root / top)
                    shutil.copytree(kept / top, self.root / top)

    def assert_stops(self, edit, words: str) -> None:
        found = self.look(edit)
        self.assertEqual(len(found), 1, found)
        self.assertIn(words, found[0])

    def test_nothing_changed(self):
        self.assertEqual(self.look(lambda root: None), [])

    def test_what_stops_it(self):
        def edits(rel, old, new):
            return lambda root: change(root / rel, old, new)

        def append(rel, text):
            return lambda root: (root / rel).write_text(
                (root / rel).read_text(encoding='utf-8') + text, encoding='utf-8', newline='\n')
        claim = 'type: birth\n'
        for name, edit, words in (
                ('living unknown', edits(WALTER, 'living: false', 'living: unknown'), 'Walter Briggs'),
                ('living line gone', edits(WALTER, 'living: false\n', ''), 'Walter Briggs'),
                ('restricted', edits(WALTER, 'living: false', 'living: false\nrestricted: by-request'),
                 'is now marked restricted'),
                ('a living person restricted', edits(CAROL, 'living: ', 'restricted: true\nliving: '),
                 'Carol Anne Simmons'),
                ('a restricted name', edits(WALTER, 'living: false', 'living: false\nname_variants:\n'
                                            '  - {value: Wat, restricted: true}'), 'name that is now'),
                ('merged', edits(WALTER, 'living: false', 'living: false\nstatus: merged\n'
                                 'merged_into: p-3c4d5e6f7g'), 'was merged'),
                ('unreadable', lambda root: (root / WALTER).write_text(''), 'can no longer be read'),
                ('person dragged to notes', lambda root: (root / WALTER).rename(
                    root / 'notes' / Path(WALTER).name), 'has no record any more'),
                ('source restricted', edits(BIBLE, 'source_type:', 'restricted: true\nsource_type:'),
                 'is now restricted'),
                ('source not for publication', edits(
                    BIBLE, 'source_type:', 'rights: {publication_ok: false}\nsource_type:'),
                 'not for publication'),
                ('claim restricted', edits(BIBLE, claim, claim + '  restricted: true\n'),
                 'a fact that is now restricted'),
                ('source deleted', lambda root: (root / BIBLE).unlink(), 'has no record any more'),
                ('event restricted', edits(WEDDING, 'kind:', 'restricted: true\nkind:'),
                 'may no longer be shown'),
                ('event deleted', lambda root: (root / WEDDING).unlink(), 'has no record any more'),
                ('story not shared', edits(STORY, 'share: true', 'share: false'), 'no longer shared'),
                ('story deleted', lambda root: (root / STORY).unlink(), 'was taken away'),
                ('fence in a story', append(STORY, FENCE), 'private part'),
                ('fence in an event', append(WEDDING, FENCE), 'private part'),
                ('fence on a place page', append(FAIRVIEW, FENCE), 'private part'),
                ('a second fence in a record', append(BIBLE, FENCE.replace('it', 'that')),
                 'private part'),
                ('fence in the home words', append('notes/home.md', FENCE), 'private part')):
            with self.subTest(name):
                self.assert_stops(edit, words)

    def test_a_place_made_private_names_it_and_every_place_inside_it(self):
        found = self.look(lambda root: change(
            root / PLACES, 'id: l-7c1a9f4e22\n', 'id: l-7c1a9f4e22\n  restricted: true\n'))
        self.assertTrue([f for f in found if f.startswith('Fairview (') and 'is now restricted' in f], found)
        self.assertTrue([f for f in found if f.startswith('Fairview depot (')], found)

    def test_what_does_not_stop_it(self):
        def move(root):
            to = root / 'people' / 'connections' / Path(WALTER).name
            (root / WALTER).rename(to)

        def unfence(root):
            change(root / BIBLE, FENCE, '\nHe never spoke of it.\n')
        for name, edit in (
                ('a typo in a life story', lambda root: change(root / WALTER, '## Biography\n',
                                                             '## Biography\nHe kept bees.\n')),
                ('a living person recorded as dead', lambda root: change(
                    root / CAROL, 'living: unknown', 'living: false')),
                ('a living person deleted', lambda root: (root / CAROL).unlink()),
                ('a record moved within people/', move),
                ('a fence taken away', unfence),
                ('an edit beside an old fence', lambda root: change(
                    root / BIBLE, 'A family register.', 'A family register, 1881.')),
                ('a private line in working notes', lambda root: (
                    root / 'notes' / 'to-do.md').write_text(FENCE)),
                ('a new person', lambda root: (root / 'people' / 'stubs' / 'avery__glenn_p-zz11111111.md')
                 .write_text('---\nid: p-zz11111111\nname: Glenn Avery\nliving: true\n---\n'))):
            with self.subTest(name):
                self.assertEqual(self.look(edit), [])

    def test_only_the_changed_files_are_opened(self):
        with files_opened(self.root) as opened:
            site_changes.privacy_start(self.builder.conn)
            self.assertEqual(site_changes.privacy_changes(self.builder, self.began, self.start), [])
        self.assertEqual(opened, set())

        def edit(root):
            change(root / WALTER, '## Biography\n', '## Biography\nHe kept bees.\n')
            change(root / BIBLE, 'A family register.', 'A family register, 1881.')
        found = set()

        def look(root):
            edit(root)
            with files_opened(root) as opened:
                site_changes.privacy_changes(self.builder, self.began, self.start)
            found.update(opened)
        self.look(look)
        self.assertEqual(found, {WALTER, BIBLE})


if __name__ == '__main__':
    unittest.main()
