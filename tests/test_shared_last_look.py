"""
test_shared_last_look.py - someone marked living, or a record made private,
while a shared build runs never goes out with it (SPEC §21; TOOLING §12, "The
last look").

What the owner notices: he marks Walter Briggs living while the family site
is being built. The build then stops, says so by name, and leaves the site he
already has as it was; the same command makes it again with the change. An
ordinary edit stops nothing, and neither does a note that was private from the
start. When it cannot be told, the build stops.

The mechanism: just before a finished build goes in place,
`site_changes.privacy_changes` lists the record folders again and opens only
the files whose size or time moved since the build began. The builds here are
changed half way by a hook on the first person page they write.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import io
import os
import re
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
import site_journal  # noqa: E402
import site_status  # noqa: E402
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
TALK = 'sources/interviews/talk-with-walter_s-zz11111111.md'
OLD_WALTER = 'people/stubs/briggs__walt_p-zz33333333.md'
KEPT_BOOKS = 'Thomas Hartley kept the books for the Plains Junction Railroad'
OWED = 'He owed the bank money.'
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


def append(rel: str, text: str):
    """An edit: `text` typed at the end of the file `rel`."""
    return lambda root: (root / rel).write_text(
        (root / rel).read_text(encoding='utf-8') + text, encoding='utf-8', newline='\n')


def edits(rel: str, old: str, new: str):
    """An edit: `old` replaced by `new` in the file `rel`."""
    return lambda root: change(root / rel, old, new)


def private(words: str) -> str:
    return f'<!-- private -->{words}<!-- /private -->'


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

    def test_a_private_note_typed_meanwhile_does_not_stop_the_build(self):
        with half_way(lambda: append(WALTER, private('Ask cousin about the money.'))(self.root)):
            result = _quiet(site.run_site, self.root, self.out)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertTrue(result['swapped'])
        for rel, data in site_files(self.out).items():
            self.assertNotIn(b'Ask cousin about the money', data, rel)

    def test_words_public_for_part_of_the_build_stop_it(self):
        """He adds a sentence, his page is built with it, then he fences it:
        at the end the file reads as if the sentence was always private."""
        words = 'He owed the bank money.'
        real = site._SiteBuilder.build_place_page
        done = []

        def place_page(builder, lid):
            if not done:
                done.append(lid)
                page = (builder.out_dir / 'persons' / 'p-2aq2cn4t5n.html').read_text(encoding='utf-8')
                self.assertIn(words, page)
                change(self.root / WALTER, words, private(words))
            return real(builder, lid)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_place_page', place_page), \
                unittest.mock.patch.object(site_changes, 'LOOK_EVERY', 0.0), \
                half_way(lambda: change(self.root / WALTER, '## Biography\n',
                                        f'## Biography\n{words}\n\n')):
            result = _quiet(site.run_site, self.root, self.out)
        self.assertTrue(done)
        self.assertEqual(result['status'], 'made-private', result['messages'])
        self.assertEqual(site_differences(site_files(self.out), self.before), [])

    quick = False

    def fenced_again(self, *, looks: bool, again):
        """Walter's life story holds a private sentence from the start. He
        opens it while the site is built, the page is written with it, and
        `again(root)` fences it again."""
        real = site._SiteBuilder.build_index_page
        done = []

        def home_page(builder, *args):
            page = (builder.out_dir / 'persons' / 'p-2aq2cn4t5n.html').read_text(encoding='utf-8')
            self.assertIn(OWED, page)
            done.append(again(self.root))
            return real(builder, *args)
        change(self.root / WALTER, '## Biography\n', f'## Biography\nHe kept bees. {private(OWED)}\n\n')
        self.reindex()
        with unittest.mock.patch.object(site._SiteBuilder, 'build_index_page', home_page), \
                unittest.mock.patch.object(site_changes, 'LOOK_EVERY', 0.0 if looks else 3600.0), \
                half_way(lambda: change(self.root / WALTER, private(OWED), OWED)):
            result = _quiet(site.run_site, self.root, self.out, changed=self.quick)
        self.assertTrue(done)
        return result

    def test_a_private_sentence_opened_and_fenced_again_stops_it(self):
        for looks in (True, False):
            for name, again in (
                    ('as before', edits(WALTER, OWED, private(OWED))),
                    ('with a correction', edits(WALTER, f'He kept bees. {OWED}',
                                                f'He kept hens. {private(OWED)}'))):
                with self.subTest(name, looks=looks):
                    self.setUp()
                    result = self.fenced_again(looks=looks, again=again)
                    self.assertEqual(result['status'], 'made-private', result['messages'])
                    self.assertIn('Walter Briggs (p-2aq2cn4t5n)', result['messages'][-1])
                    self.assertIsNone(site_changes.load_manifest(self.root, self.out))
                    if not self.quick:
                        self.assertEqual(site_differences(site_files(self.out), self.before), [])

    def test_the_same_in_a_story_a_place_page_and_a_note(self):
        """A story, a place page and the home words, each opened as the build
        starts and fenced again once its own page is written. `fha index`
        run after the fencing changes nothing."""
        for rel, beside in ((STORY, 'Nothing on file says why'), (FAIRVIEW, KEPT_BOOKS),
                            ('notes/home.md', 'Start with a family line below')):
            for index_after in (False, True):
                with self.subTest(rel, index_after=index_after):
                    self.setUp()
                    change(self.root / rel, beside, f'{private(OWED)} {beside}')
                    self.reindex()
                    real, done = site._SiteBuilder.build_people_index, []
                    marker = site._SiteBuilder._write_marker

                    def opened(builder, *args):
                        if private(OWED) in (self.root / rel).read_text(encoding='utf-8') and not done:
                            change(self.root / rel, private(OWED), OWED)
                        return marker(builder, *args)

                    def step(builder, *args, **kwargs):
                        if not done:
                            done.append([f for f, data in site_files(builder.out_dir).items()
                                         if OWED.encode() in data])
                            change(self.root / rel, OWED, private(OWED))
                            if index_after:
                                self.reindex()
                        return real(builder, *args, **kwargs)
                    with unittest.mock.patch.object(site._SiteBuilder, 'build_people_index', step), \
                            unittest.mock.patch.object(site_changes, 'LOOK_EVERY', 3600.0), \
                            unittest.mock.patch.object(site._SiteBuilder, '_write_marker', opened):
                        result = _quiet(site.run_site, self.root, self.out)
                    self.assertTrue(done and done[0], done)
                    self.assertEqual(result['status'], 'made-private', result['messages'])
                    self.assertIn('moved into a private part', result['messages'][-1])
                    self.assertEqual(site_differences(site_files(self.out), self.before), [])

    def test_an_accepted_fact_and_a_private_note_do_not_stop_it(self):
        note = 'Ask cousin about the money.'

        def edit():
            change(self.root / BIBLE, 'status: suggested', 'status: accepted')
            append(BIBLE, '\n' + private(note) + '\n')(self.root)
            self.reindex()
        change(self.root / BIBLE, 'status: accepted', 'status: suggested')
        change(self.root / WALTER, '## Biography\n', '## Biography\nHe kept bees.\n\n')
        self.reindex()
        with half_way(edit):
            result = _quiet(site.run_site, self.root, self.out, changed=self.quick)
        self.assertEqual(result['status'], 'ok', result['messages'])
        for rel, data in site_files(self.out).items():
            self.assertNotIn(note.encode(), data, rel)

    def test_a_finished_build_that_waited_is_looked_at_before_it_goes_in_place(self):
        """The folder was open in another program, so the finished build waits;
        he marks Walter living just as the next run is about to put it there."""
        with unittest.mock.patch.object(site_journal, 'swap', return_value='a file is open'):
            waits = _quiet(site.run_site, self.root, self.out)
        self.assertFalse(waits['swapped'])
        real = site._nothing_changed

        def nothing_changed(*args, **kwargs):
            answer = real(*args, **kwargs)
            self.assertTrue(answer)
            self.mark_walter_living()
            return answer
        with unittest.mock.patch.object(site, '_nothing_changed', nothing_changed):
            result = _quiet(site.run_site, self.root, self.out)
        self.assert_says_what_changed(result)
        self.assertEqual(site_differences(site_files(self.out), self.before), [])

    def test_status_gives_the_reason_and_the_next_command(self):
        """`fha site --background`, then `fha site --status`: all he sees."""
        def status():
            out = io.StringIO()
            site_status.cmd_status(self.root, out)
            return ' '.join(out.getvalue().split())

        def build(edit):
            args = argparse.Namespace(root=str(self.root), out=str(self.out), linked=False,
                                      dry_run=False, full=True, status=False, watch=False, quiet=True)
            with half_way(edit):
                self.assertEqual(_quiet(site._cmd_site, args), 3)
            return status()

        def restrict_and_index():
            change(self.root / BIBLE, 'source_type:', 'restricted: true\nsource_type:')
            self.reindex()
        text = build(self.mark_walter_living)
        self.assertIn('The build stopped to protect your privacy', text)
        self.assertIn('Run `fha index`, then `fha site --out ', text)
        self.assertNotIn('because of an error', text)
        log = (self.root / site_status.LOG_FILE).read_text(encoding='utf-8')
        self.assertIn('Walter Briggs (p-2aq2cn4t5n) is now marked living', log)
        self.assertIn('Why it stopped', log)

        self.reindex()
        text = build(restrict_and_index)
        self.assertIn('The build stopped to protect your privacy', text)
        self.assertNotIn('fha index', text)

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
        self.assertIn('James Robert Bradford (p-2b3c4d5e6f) has words that may have been moved into a '
                      'private part',
                      result['messages'][-1])
        self.reindex()
        _quiet(site.run_site, self.root, self.out, changed=True)
        now = site_files(self.out)
        self.assertNotIn(words.encode(), now['persons/p-2b3c4d5e6f.html'])
        self.assertEqual(site_differences(now, full_build_files(site, self.root, self.out)), [])


class QuickBuildTests(_SiteCase):

    quick = True
    fenced_again = WholeBuildTests.fenced_again
    test_a_private_sentence_opened_and_fenced_again_stops_it = (
        WholeBuildTests.test_a_private_sentence_opened_and_fenced_again_stops_it)
    test_an_accepted_fact_and_a_private_note_do_not_stop_it = (
        WholeBuildTests.test_an_accepted_fact_and_a_private_note_do_not_stop_it)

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
        # A place inside Fairview, and a fence that is there from the start,
        # with the same words in public beside it.
        with (cls.root / PLACES).open('a', encoding='utf-8', newline='\n') as fh:
            fh.write('- id: l-zz11111111\n  name: Fairview depot\n  within: l-7c1a9f4e22\n'
                     '  restricted: false\n')
        with (cls.root / BIBLE).open('a', encoding='utf-8', newline='\n') as fh:
            fh.write('\n## Notes\nA family register. He never spoke of it. '
                     '[[p-2aq2cn4t5n|Captain Briggs]] is in it.\n' + FENCE)
        change(cls.root / BIBLE, '```yaml\n', '```yaml\n- {id: c-zz11111102, type: occupation, '
               'persons: [p-2aq2cn4t5n], value: He drank, status: suggested}\n')
        change(cls.root / WALTER, 'living: false\n', 'living: false\nname_variants: [Wally]\n'
               'married_name: {value: Quiet Name, restricted: true}\n')
        # As the tools keep it, his other name stands in `aliases:` too.
        change(cls.root / WALTER, 'Walter Briggs]', 'Walter Briggs, Wally]')
        # An older record of his, merged into this one, and a talk with him.
        (cls.root / OLD_WALTER).write_text(
            '---\nid: p-zz33333333\nname: Walt Briggs\nliving: unknown\nstatus: merged\n'
            'merged_into: p-2aq2cn4t5n\n---\n', encoding='utf-8')
        (cls.root / TALK).parent.mkdir(parents=True, exist_ok=True)
        (cls.root / TALK).write_text(
            '---\nid: s-zz11111111\ntitle: Talk with Walter Briggs\nsource_type: interview\n'
            'citation: "Walter Briggs, 1970."\nspeakers: [p-2aq2cn4t5n]\npeople: [p-2aq2cn4t5n]\n'
            'rights:\n  recording_ok: true\nfiles:\n  - file: documents/other/talk_s-zz11111111.m4a\n'
            '---\n', encoding='utf-8')
        (cls.root / 'documents' / 'other' / 'talk_s-zz11111111.m4a').write_bytes(b'talk')
        _quiet(index_mod.build_index, cls.root, {})
        conn = site.open_index_db(cls.root, site._REQUIRED_TABLES)
        cls.builder = site._SiteBuilder(conn, cls.root, site.load_fha_yaml(cls.root), out, linked=False)
        cls.addClassCleanup(conn.close)
        cls.addClassCleanup(cls.builder.close)
        _quiet(cls.builder.prepare)
        _quiet(cls.builder._story_views)
        assert cls.builder.recordings['s-zz11111111']['public']
        assert 'p-2aq2cn4t5n' in cls.builder.person_pages
        cls.start = site_changes.privacy_start(conn)
        cls.began = site_changes.scan_inputs(cls.root)

    def look(self, edit, start=None) -> list[str]:
        """What the last look says after `edit(root)`, which is then undone."""
        with tempfile.TemporaryDirectory() as tmp:
            kept = Path(tmp) / 'kept'
            for top in ('people', 'sources', 'places', 'events', 'notes'):
                shutil.copytree(self.root / top, kept / top)
            try:
                edit(self.root)
                return site_changes.privacy_changes(self.builder, self.began, start or self.start)
            finally:
                for top in ('people', 'sources', 'places', 'events', 'notes'):
                    shutil.rmtree(self.root / top)
                    shutil.copytree(kept / top, self.root / top)

    def look_after_two_saves(self, first, second) -> list[str]:
        """As `look`, with a look on the way between the two saves."""
        start = copy.deepcopy(self.start)
        start['look_at'] = 0.0

        def both(root):
            first(root)
            site_changes.note_saves(root, self.began, start)
            second(root)
        return self.look(both, start)

    def assert_stops(self, edit, words: str) -> None:
        found = self.look(edit)
        self.assertEqual(len(found), 1, found)
        self.assertIn(words, found[0])

    def test_nothing_changed(self):
        self.assertEqual(self.look(lambda root: None), [])

    def test_what_stops_it(self):
        claim = 'type: birth\n'
        for name, edit, words in (
                ('living unknown', edits(WALTER, 'living: false', 'living: unknown'), 'Walter Briggs'),
                ('living line gone', edits(WALTER, 'living: false\n', ''), 'Walter Briggs'),
                ('restricted', edits(WALTER, 'living: false', 'living: false\nrestricted: by-request'),
                 'is now marked restricted'),
                ('a living person restricted', edits(CAROL, 'living: ', 'restricted: true\nliving: '),
                 'Carol Anne Simmons'),
                ('merged', edits(WALTER, 'living: false', 'living: false\nstatus: merged\n'
                                 'merged_into: p-3c4d5e6f7g'), 'was merged'),
                ('unreadable', lambda root: (root / WALTER).write_text(''), 'can no longer be read'),
                ('person dragged to notes', lambda root: (root / WALTER).rename(
                    root / 'notes' / Path(WALTER).name), 'has no record any more'),
                ('source restricted', edits(BIBLE, 'source_type:', 'restricted: true\nsource_type:'),
                 'is now restricted'),
                ('source is DNA', edits(BIBLE, 'source_type: other', 'source_type: dna'),
                 'is now restricted'),
                ('recording permission withdrawn', edits(TALK, 'recording_ok: true', 'recording_ok: false'),
                 'a recording that may no longer be shared'),
                ('a merged record marked living', edits(OLD_WALTER, 'living: unknown', 'living: true'),
                 'is now marked living'),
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
                ('story deleted', lambda root: (root / STORY).unlink(), 'was taken away')):
            with self.subTest(name):
                self.assert_stops(edit, words)

    def test_public_words_moved_into_a_fence_stop_it(self):
        words = 'may have been moved into a private part'

        def two_saves(root):
            change(root / BIBLE, 'A family register. ', '')
            append(BIBLE, private('A family register, he said.'))(root)

        def windows_lines(root):
            text = (root / BIBLE).read_text(encoding='utf-8').replace(
                'A family register. He never', private('A family\nregister.') + ' He never')
            (root / BIBLE).write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
        text = (self.root / BIBLE).read_text(encoding='utf-8')
        claim = text[text.index('- value: Cody Avery was born'):text.index('- value: Cody Avery died')]
        for name, edit, why in (
                ('in a record', edits(BIBLE, 'A family register.', private('A family register.')), words),
                ('in a story', edits(STORY, 'Nothing on file says why', private('Nothing on file says why')),
                 words),
                ('in an event', edits(WEDDING, 'The issue date was trimmed off the clipping',
                                      private('The issue date was trimmed off the clipping')), words),
                ('on a place page', edits(FAIRVIEW, KEPT_BOOKS, private(KEPT_BOOKS)), words),
                ('in the home words', edits('notes/home.md', 'Start with a family line below',
                                            private('Start with a family line below')), words),
                ('in the notes of a place', edits(PLACES, '    2026-06-12: A fictional town',
                                                  f'    2026-06-12: {private("A fictional town")}'), words),
                ('in the fields at the top', edits(BIBLE, 'title: Castle family',
                                                   f'title: {private("Castle")} family'), words),
                ('the same words as an older fence', edits(BIBLE, 'He never spoke of it. ',
                                                           FENCE.strip() + ' '), words),
                ('a fence opened and never closed', edits(BIBLE, 'A family register.',
                                                          '<!-- private -->\nA family register.'), words),
                ('a fence round a whole claim', edits(BIBLE, claim, private('\n' + claim) + '\n'), ''),
                ('half of a word', edits(BIBLE, 'A family register.', f'A family reg{private("ister")}.'),
                 words),
                ('in a file saved with Windows line endings', windows_lines, words),
                ('taken out in one save, typed into a fence in the next', two_saves, words)):
            with self.subTest(name):
                self.assert_stops(edit, why)

    def test_little_words_alone_do_not_make_a_note_a_moved_sentence(self):
        """He cuts or rewrites a public sentence and types a private note in
        the same file: they share "the", "he" and "and". A sentence that is
        moved, shortened or partly reworded still stops the build."""
        def look(public, instead, note):
            def edit(root):
                change(root / BIBLE, 'A family register. ', instead)
                append(BIBLE, private(note))(root)
            text = (self.root / BIBLE).read_text(encoding='utf-8')
            start = copy.deepcopy(self.start)
            start['versions'][BIBLE] = {text.replace('A family register. ', public + ' ', 1)}
            return self.look(edit, start)
        sold = 'He sold the farm and the mill to his brother in Topeka.'
        for note in ('Ask cousin about the money and where it is.', 'She was with him at the end.',
                     'The letter is in the box on the shelf.'):
            with self.subTest(note):
                self.assertEqual(look(sold, '', note), [])
                self.assertEqual(look(sold, 'The farm and mill went to a brother in Topeka. ', note), [])
        for name, public, fenced in (
                ('moved', sold, sold),
                ('shortened', sold, 'He sold the mill.'),
                ('partly reworded', sold, 'He gave the farm away.'),
                ('moved into a longer note', sold, f'Ask cousin. {sold} Is it so?'),
                ('only little words', 'He was with her.', 'He was with her.'),
                ('only little words, shortened', 'He was with her.', 'He was.'),
                ('only little words, in a longer note', 'He was with her then.',
                 'Ask cousin about the money. He was with her. Where is the letter?'),
                ('little words round a new one', 'He was with her when ill.',
                 'He was with her when unwell.')):
            with self.subTest(name):
                self.assertEqual(len(look(public, '', fenced)), 1)
        # Its telling words stand in another public sentence now.
        self.assertEqual(len(look(sold, 'She sold a mill. ', 'He sold the mill.')), 1)

    def test_words_public_at_a_look_on_the_way_stop_it(self):
        sentence = 'He owed the bank money.'
        for name, first, second in (
                ('a sentence', append(BIBLE, sentence), edits(BIBLE, sentence, private(sentence))),
                ('a name', edits(WALTER, '[Wally]', '[Wally, Slim]'),
                 edits(WALTER, '[Wally, Slim]', '[Wally, {value: Slim, restricted: true}]')),
                ('a fact', edits(BIBLE, '```yaml\n', '```yaml\n- {id: c-zz11111101, value: He drank}\n'),
                 edits(BIBLE, 'value: He drank', 'value: He drank, restricted: true'))):
            with self.subTest(name):
                self.assertEqual(len(self.look_after_two_saves(first, second)), 1)
        # A private note that he goes on typing was never public.
        self.assertEqual(self.look_after_two_saves(
            append(BIBLE, private('Ask cousin')),
            edits(BIBLE, 'Ask cousin', 'Ask cousin about the money.')), [])

    def test_a_restricted_draft_stops_it_only_if_it_was_accepted_meanwhile(self):
        """No shared page shows a draft fact. One he accepts while the site is
        built may be on a page by the time he restricts it."""
        def becomes(status, restricted=True):
            more = ', restricted: true' if restricted else ''
            return lambda root: (root / BIBLE).write_text(re.sub(
                r'(id: c-zz11111102, .*status: )[^}]*', rf'\g<1>{status}{more}',
                (root / BIBLE).read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
        new = edits(BIBLE, '```yaml\n', '```yaml\n- {id: c-zz11111103, value: He sang, status: suggested}\n')
        self.assertEqual(self.look(becomes('suggested')), [])
        self.assertEqual(self.look_after_two_saves(new, edits(
            BIBLE, 'He sang, status: suggested', 'He sang, status: suggested, restricted: true')), [])
        self.assertEqual(len(self.look(becomes('accepted'))), 1)
        self.assertEqual(len(self.look_after_two_saves(
            becomes('accepted', False), becomes('suggested'))), 1)

    def test_a_restricted_name_or_fact_stops_it_only_if_it_was_public(self):
        def name(value, others='Wally, '):
            return edits(WALTER, '[Wally]', f'[{others}{{value: {value}, restricted: true}}]')

        def respelled(root):
            change(root / WALTER, 'Walter Briggs, Wally]', 'Walter Briggs]')
            name('Walley', '')(root)

        def fact(root):
            change(root / BIBLE, '```yaml\n', '```yaml\n- value: He drank\n  id: c-zz11111101\n'
                   '  restricted: true\n\n')
        for what, edit, words in (
                ('a public name', name('Wally', ''), 'name that is now'),
                ('a public name spelled anew', respelled, 'name that is now'),
                ('a name a link shows', name('captain  briggs'), 'name that is now'),
                ('a public fact under a new number', edits(
                    BIBLE, 'id: c-ede6pka14v\n', 'id: c-zz11111101\n  restricted: true\n'),
                 'may stand for one taken out')):
            with self.subTest(what):
                self.assert_stops(edit, words)
        for what, edit in (('a new name', name('Slim')), ('a new fact', fact)):
            with self.subTest(what):
                self.assertEqual(self.look(edit), [])

    def test_a_places_file_saved_in_the_windows_encoding_stops_it_plainly(self):
        def ansi(root):
            text = (root / PLACES).read_text(encoding='utf-8')
            (root / PLACES).write_bytes(text.replace('A fictional town', 'A café town').encode('cp1252'))
        found = self.look(ansi)
        self.assertEqual(found, ['places/places.yaml can no longer be read '
                                 '(open it and save it again as UTF-8 text)'])

    def test_a_places_file_that_is_no_list_any_more_stops_it_plainly(self):
        self.assert_stops(append(PLACES, '\n[ not closed'), 'can no longer be read (`fha lint` says why)')

    def test_the_words_fit_a_merge_and_a_deletion(self):
        text = site_changes.privacy_stop_message(
            ['Walter Briggs (p-2aq2cn4t5n) was merged, or taken out of a merge'], self.root / 'none',
            'generated/site', in_place=False, index_first=True)
        self.assertNotIn('made private', text)
        self.assertIn('Your records changed while the shared site was being built', text)
        self.assertIn('keep private, merged or took out: Walter Briggs', text)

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

        def correction_and_note(root):
            change(root / BIBLE, 'A family register.', 'A family Bible.')
            append(BIBLE, private('Ask cousin about the money.'))(root)

        def ruling_and_note(root):
            change(root / BIBLE, 'status: accepted', 'status: disputed')
            append(BIBLE, private('Ask cousin about the money.'))(root)

        def moved_and_note(root):
            change(root / BIBLE, 'A family register. ', '')
            append(BIBLE, 'A family register. ' + private('Is this a family register?'))(root)

        def windows_lines(root):
            text = (root / BIBLE).read_text(encoding='utf-8') + private('Ask cousin.')
            (root / BIBLE).write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
        for name, edit in (
                ('a typo in a life story', lambda root: change(root / WALTER, '## Biography\n',
                                                             '## Biography\nHe kept bees.\n')),
                ('a living person recorded as dead', lambda root: change(
                    root / CAROL, 'living: unknown', 'living: false')),
                ('an edit to a living person', append(CAROL, 'She kept bees.\n')),
                ('a private note on a place in the list', edits(
                    PLACES, '  name: Fairview depot\n',
                    f'  name: Fairview depot\n  notes: "{private("Ask cousin.")}"\n')),
                ('an old fence mended', edits(BIBLE, FENCE, FENCE.replace('spoke', 'ever spoke'))),
                ('a note at the end whose fence is never closed', append(
                    BIBLE, '\n<!-- private -->\nAsk cousin.\n')),
                ('a living person deleted', lambda root: (root / CAROL).unlink()),
                ('a record moved within people/', move),
                ('a fence taken away', unfence),
                ('a correction and a private note', correction_and_note),
                ('a ruling on a fact and a private note', ruling_and_note),
                ('words moved within the file and a private note', moved_and_note),
                ('a private note, saved with Windows line endings', windows_lines),
                ('an edit beside an old fence', lambda root: change(
                    root / BIBLE, 'A family register.', 'A family register, 1881.')),
                ('a restricted name that is new', lambda root: change(
                    root / WALTER, 'living: false',
                    'living: false\nname_variants:\n  - {value: Wat, restricted: true}')),
                ('a private note in a story', append(STORY, FENCE)),
                ('a private note in an event', append(WEDDING, FENCE)),
                ('a private note on a place page', append(FAIRVIEW, FENCE)),
                ('a second private note in a record', append(BIBLE, FENCE.replace('it', 'that'))),
                ('a private note in the home words', append('notes/home.md', FENCE)),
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
