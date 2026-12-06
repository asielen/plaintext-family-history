"""
test_site_changed.py - `fha site --changed` (tools/site_changes.py).

After an edit the researcher can rebuild only the pages it reaches. The
folder that build leaves must be exactly what a full build writes, so each
case below edits a copy of example-archive, catches the index up, runs the
`--changed` build on top of the last build's folder and compares it, file
by file, with a full build into an empty folder (tests/site_equivalence.py).
The cases that must not take the short cut (a privacy change, a rename, a
page that appears or goes, a changed setting) are checked to build
everything, and the privacy cases also check the withheld person or claim
is gone from every file of the folder.
"""

from __future__ import annotations

import contextlib
import io
import os
import random
import re
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import index as index_mod  # noqa: E402
from site_equivalence import site_differences, site_files, full_build_files  # noqa: E402

from fha import _load_site_module  # noqa: E402

site = _load_site_module()

THOMAS = 'people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/hartley__thomas_edward_p-de957bcda1.md'
JAMES = "people/002 James Robert Bradford [Alex]/bradford__james_robert_p-2b3c4d5e6f.md"
CALVIN = 'people/stubs/hartley__calvin_george_p-fa7541e871.md'
MARRIAGE_1898 = 'sources/vital-record/calvin-hartley-marriage-1898_s-fb2345678c.md'
CENSUS_1880 = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'
OBITUARY_1948 = 'sources/newspaper/fairview-gazette-hartley-obituary-1948_s-vme3hhkdm1.md'
HOME = 'notes/home.md'
PORTRAIT = 'sources/photos/thomas-hartley-studio-portrait_s-a4pr5tpsmt.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _touch_later(path: Path) -> None:
    """Give an edited file the time of the edit (a rename keeps the old
    one), as an editor would."""
    now = time.time_ns()
    os.utime(path, ns=(now, now))


class _ArchiveCase(unittest.TestCase):
    """A fresh copy of example-archive, indexed, with one full build of its
    site (and that build's record) in `self.out`."""

    linked = False

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        self.out = Path(self._tmp.name) / 'site'
        self.prepare_archive()
        _quiet(index_mod.build_index, self.root, {})
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked)
        self.assertEqual(result['status'], 'ok', result['messages'])

    def prepare_archive(self) -> None:
        """Changes to the archive before its first index and build."""

    # - edits -

    def edit(self, rel: str, old: str, new: str, count: int = 1) -> None:
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text, f'{old!r} not in {rel}')
        path.write_text(text.replace(old, new, count), encoding='utf-8', newline='\n')
        _touch_later(path)

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
        _touch_later(path)

    # - builds -

    def changed_build(self) -> dict:
        """Catch the index up, as every write command does, then `--changed`."""
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        result = _quiet(site.run_site, self.root, self.out, linked=self.linked, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        return result

    def assert_matches_full(self, msg: str = '') -> dict[str, bytes]:
        want = full_build_files(site, self.root, self.out, linked=self.linked)
        lines = site_differences(site_files(self.out), want)
        if lines:
            self.fail((msg + ': ' if msg else '') + '; '.join(lines))
        return want

    def assert_targeted(self, result: dict) -> None:
        self.assertIsNotNone(result['rebuilt'], f'expected a targeted build: {result["notes"]}')

    def assert_full(self, result: dict) -> None:
        self.assertIsNone(result['rebuilt'], 'expected every page to be built')

    def assert_somewhere(self, text: str) -> None:
        """`text` is in the site before the edit, so its absence after
        means something."""
        needle = text.encode('utf-8')
        self.assertTrue(any(needle in data for data in site_files(self.out).values()), text)

    def assert_nowhere(self, text: str) -> None:
        """`text` appears in no file of the site folder (SPEC §21)."""
        needle = text.encode('utf-8')
        found = [rel for rel, data in site_files(self.out).items() if needle in data]
        self.assertEqual(found, [], f'{text!r} still in {found[:5]}')


class TestChangedBuildBattery(_ArchiveCase):
    """One edit at a time; each `--changed` build must equal a full build."""

    def test_nothing_changed_rebuilds_no_record_page(self) -> None:
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([k for k in result['rebuilt'] if not k.startswith('e:')], [])
        self.assert_matches_full()

    def test_claim_rejected(self) -> None:
        self.edit(CENSUS_1880, 'status: accepted', 'status: rejected')
        self.changed_build()
        self.assert_matches_full()

    def test_claim_accepted(self) -> None:
        self.edit(PORTRAIT, 'status: suggested', 'status: accepted')
        self.changed_build()
        self.assert_matches_full()

    def test_fact_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'value: Calvin George Hartley married Harriet Frances Webb, 22 April 1898',
                  'value: Calvin George Hartley married Harriet Frances Webb at the courthouse, 22 April 1898')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_claim_date_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-23')
        self.changed_build()
        self.assert_matches_full()

    def test_biography_edited(self) -> None:
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_source_notes_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'Transcribed from a photocopy of the register page.',
                  'Transcribed from a photocopy of the register page, checked twice.')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertLess(len(result['rebuilt']), 15)
        self.assert_matches_full()

    def test_home_page_edited(self) -> None:
        self.edit(HOME, '# The Hartley Family\n', '# The Hartley Family\n\nWelcome, cousins.\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assertEqual([k for k in result['rebuilt'] if not k.startswith('e:')], [])
        self.assert_matches_full()

    def test_person_renamed(self) -> None:
        self.edit(THOMAS, 'name: Thomas Edward Hartley', 'name: Thomas Edwin Hartley')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_relationship_added(self) -> None:
        text = (self.root / CENSUS_1880).read_text(encoding='utf-8')
        block = ('```yaml\n- value: Calvin George Hartley was the brother-in-law of Frank Odell\n'
                 '  id: c-zz00000001\n  type: relationship\n  persons:\n'
                 '    - "[[p-fa7541e871|Calvin George Hartley]]"\n'
                 '    - "[[p-kc7n0jhg99|Frank Odell]]"\n'
                 '  roles:\n    parent: [p-fa7541e871]\n    child: [p-kc7n0jhg99]\n'
                 '  status: accepted\n  confidence: low\n')
        self.assertIn('```yaml\n', text)
        self.edit(CENSUS_1880, '```yaml\n', block)
        self.changed_build()
        self.assert_matches_full()

    def test_source_added(self) -> None:
        self.write('sources/other/new-letter_s-zz11111111.md', (
            '---\nid: s-zz11111111\ntitle: A letter from Calvin\nsource_type: letter\n'
            'source_date: 1901\nsource_class: original\n---\n\n## Claims\n```yaml\n'
            '- value: Calvin George Hartley lived in Fairview in 1901\n  id: c-zz11111112\n'
            '  type: residence\n  persons:\n    - "[[p-fa7541e871|Calvin George Hartley]]"\n'
            '  place: l-7c1a9f4e22\n  date: 1901\n  status: accepted\n  confidence: high\n```\n'))
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_source_deleted(self) -> None:
        (self.root / MARRIAGE_1898).unlink()
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assertFalse((self.out / 'sources' / 's-fb2345678c.html').exists())

    def test_source_file_renamed(self) -> None:
        old = self.root / MARRIAGE_1898
        old.rename(old.with_name('calvin-harriet-marriage_s-fb2345678c.md'))
        _touch_later(old.with_name('calvin-harriet-marriage_s-fb2345678c.md'))
        self.changed_build()
        self.assert_matches_full()

    def test_person_marked_living(self) -> None:
        self.assert_somewhere('Calvin George Hartley')
        self.edit(CALVIN, 'living: false', 'living: true')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assert_nowhere('Calvin George Hartley')

    def test_person_by_request(self) -> None:
        self.assert_somewhere('Calvin George Hartley')
        self.edit(CALVIN, 'living: false', 'living: false\nrestricted: by-request')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assert_nowhere('Calvin George Hartley')

    def test_claim_restricted(self) -> None:
        self.assert_somewhere('Calvin George Hartley married Harriet Frances Webb')
        self.edit(MARRIAGE_1898, '  status: accepted\n', '  status: accepted\n  restricted: true\n')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assert_nowhere('Calvin George Hartley married Harriet Frances Webb')

    def test_source_restricted(self) -> None:
        self.edit(MARRIAGE_1898, 'source_class: original', 'source_class: original\nrestricted: true')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assertFalse((self.out / 'sources' / 's-fb2345678c.html').exists())
        self.assert_nowhere('Marriage certificate - Calvin Hartley &amp; Harriet Webb')

    def test_place_added(self) -> None:
        self.edit('places/places.yaml', '- id: l-7c1a9f4e22\n',
                  '- id: l-zz22222222\n  name: Easton\n  kind: town\n- id: l-7c1a9f4e22\n')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_merge(self) -> None:
        self.edit('people/stubs/hartley__warren_calvin_p-6f7g8h9jka.md', 'tier: stub',
                  'tier: stub\nmerged_into: "[[p-fa7541e871]]"')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_setting_changed(self) -> None:
        self.edit('fha.yaml', 'archive_name: The Hartley Family Archive',
                  'archive_name: The Hartley and Bradford Archive')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_face_tag_added(self) -> None:
        self.edit(JAMES, '\ncreated:', '\nface_tags: [Jim]\ncreated:')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_two_changed_builds_in_a_row(self) -> None:
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-21')
        self.changed_build()
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        result = self.changed_build()
        self.assert_targeted(result)
        self.assert_matches_full()

    def test_transcript_changed_after_a_changed_build(self) -> None:
        """A transcript lives outside the records; a page left unbuilt by
        one `--changed` build must still notice its transcript changing
        before the next."""
        self.edit(THOMAS, '# Thomas Edward Hartley\n', '# Thomas Edward Hartley\n\nHe kept bees.\n')
        self.assert_targeted(self.changed_build())
        self.edit('documents/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p.txt',
                  'Fairview', 'Fair View')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_site_folder_edited_by_hand_builds_everything(self) -> None:
        page = self.out / 'index.html'
        page.write_text(page.read_text(encoding='utf-8') + '<!-- mine -->', encoding='utf-8')
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()

    def test_interrupted_build_leaves_no_record(self) -> None:
        """A build that stops half way must leave the next `--changed` build
        nothing to trust: the record is removed before the folder changes."""
        import site_changes
        self.assertTrue(site_changes.manifest_path(self.root, self.out).exists())
        original = site._SiteBuilder.build_index_page

        def boom(builder):
            raise KeyboardInterrupt
        site._SiteBuilder.build_index_page = boom
        try:
            with self.assertRaises(KeyboardInterrupt):
                _quiet(site.run_site, self.root, self.out, changed=True)
        finally:
            site._SiteBuilder.build_index_page = original
        self.assertFalse(site_changes.manifest_path(self.root, self.out).exists())
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()


INTERVIEW = 'sources/interview/interview_s-zz33333333.md'
INTERVIEW_AUDIO = 'documents/interviews/jb/jb_s-zz33333333.m4a'
QUOTE = 'Cousin Amy Tillman kept the farm books secret.'
STRIPPED = b'STRIPPED COPY'


def _interview(speakers: list[str], *, quote: bool = True, recording_ok: bool = False) -> str:
    """An interview with James Bradford (p-2b3c4d5e6f): a recording, his
    quote naming a living cousin, and one claim."""
    q = (f'quotes:\n  - {{speaker: p-2b3c4d5e6f, text: "{QUOTE}", anchor: "00:01:00"}}\n'
         if quote else '')
    rights = 'rights:\n  recording_ok: true\n' if recording_ok else ''
    return ('---\nid: s-zz33333333\ntitle: Interview with James Bradford, 2010\n'
            'source_type: interview\nsource_class: authored\n'
            'citation: "James Bradford, interviewed 2010."\n'
            f'speakers: [{", ".join(speakers)}]\n' + q + rights +
            f'files:\n  - file: {INTERVIEW_AUDIO}\n'
            '---\n\n## Claims\n```yaml\n'
            '- value: Charley Layng worked at the mill\n  id: c-zz33333301\n  type: occupation\n'
            '  persons:\n    - "[[p-ajnng40q36|Charley Layng]]"\n  status: accepted\n'
            '  confidence: low\n```\n')


def _fake_remux(self, src: Path, dest: Path) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(STRIPPED)
    return True


class _InterviewCase(_ArchiveCase):
    """example-archive plus an interview whose speaker has a page. ffmpeg is
    faked, so a recording the site may share gets a player and a copy."""

    recording_ok = False

    def setUp(self) -> None:
        real_which = shutil.which
        patches = [
            unittest.mock.patch.object(site.shutil, 'which', lambda name, *a, **k: (
                '/fake/bin/ffmpeg' if name == 'ffmpeg' else real_which(name, *a, **k))),
            unittest.mock.patch.object(site._SiteBuilder, '_remux_audio', _fake_remux),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        super().setUp()

    def prepare_archive(self) -> None:
        self.write(INTERVIEW_AUDIO, 'not really audio')
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f'], recording_ok=self.recording_ok))


class TestChangedBuildQuotes(_InterviewCase):
    """A speaker's quote is on their page; when it must go, it goes."""

    def test_quote_deleted(self) -> None:
        self.assert_somewhere(QUOTE)
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f'], quote=False))
        self.changed_build()
        self.assert_matches_full()
        self.assert_nowhere(QUOTE)

    def test_living_speaker_added(self) -> None:
        self.assert_somewhere(QUOTE)
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f', 'p-c3erm9dtf3']))
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assert_nowhere(QUOTE)


class TestChangedBuildRecordings(_InterviewCase):
    """A shared recording's player goes when a living speaker joins it."""

    recording_ok = True

    def test_living_speaker_added(self) -> None:
        self.assert_somewhere('<audio')
        self.write(INTERVIEW, _interview(['p-2b3c4d5e6f', 'p-c3erm9dtf3'], quote=False,
                                         recording_ok=True))
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()
        self.assert_nowhere('<audio')
        self.assertFalse((self.out / 'media' / 's-zz33333333').exists())


class TestChangedBuildKinship(_ArchiveCase):
    """Source pages say how each person named is related to the home person."""

    def test_family_tie_rejected(self) -> None:
        self.edit('sources/other/hartley-family-notes_s-fa1234567b.md',
                  '    - "[[p-8h9jkambne|Harriet Frances Webb]]"\n  status: accepted',
                  '    - "[[p-8h9jkambne|Harriet Frances Webb]]"\n  status: rejected')
        self.changed_build()
        self.assert_matches_full()


class TestChangedBuildPictureBack(_ArchiveCase):
    """A picture missing at the last build that comes back is shown."""

    PORTRAIT = 'photos/thomas-hartley-portrait.jpg'

    def prepare_archive(self) -> None:
        self.held = Path(self._tmp.name) / 'held.jpg'
        shutil.move(str(self.root / self.PORTRAIT), str(self.held))

    def test_picture_put_back(self) -> None:
        shutil.move(str(self.held), str(self.root / self.PORTRAIT))
        result = self.changed_build()
        self.assert_full(result)
        self.assert_matches_full()


class TestChangedBuildLinked(_ArchiveCase):
    """The linked preview keeps its own record and takes the same short cut."""

    linked = True

    def test_fact_edited(self) -> None:
        self.edit(MARRIAGE_1898, 'date: 1898-04-22', 'date: 1898-04-24')
        self.changed_build()
        self.assert_matches_full()

    def test_question_names_someone_far_away(self) -> None:
        """A question in Thomas's research file that now also names James
        (more than three family steps from Thomas) shows on James's page."""
        self.edit(THOMAS.replace('_p-de957bcda1.md', '_research_p-de957bcda1.md').replace(
                      'hartley__thomas_edward_', 'hartley__thomas_edward_'),
                  '- refs: [p-de957bcda1, p-cd795c61e0]',
                  '- refs: [p-de957bcda1, p-cd795c61e0, p-2b3c4d5e6f]')
        self.changed_build()
        self.assert_matches_full()

    def test_mode_switch_builds_everything(self) -> None:
        result = _quiet(site.run_site, self.root, self.out, linked=False, changed=True)
        self.assertIsNone(result['rebuilt'])


_STATUS = re.compile(r'^(  status: )(accepted|suggested|rejected)$', re.M)
_DATE = re.compile(r'^(  date: )(\d{4})', re.M)


class TestChangedBuildRandomEdits(_ArchiveCase):
    """Several ordinary edits at once (claims reviewed, dates and values
    changed, prose touched), from fixed seeds."""

    def _random_edit(self, rng: random.Random) -> str:
        sources = sorted(p for p in (self.root / 'sources').rglob('*.md'))
        path = rng.choice(sources)
        text = path.read_text(encoding='utf-8')
        kind = rng.choice(['status', 'date', 'prose'])
        if kind == 'status' and _STATUS.search(text):
            matches = list(_STATUS.finditer(text))
            m = rng.choice(matches)
            new = rng.choice([s for s in ('accepted', 'suggested', 'rejected') if s != m.group(2)])
            text = text[:m.start(2)] + new + text[m.end(2):]
        elif kind == 'date' and _DATE.search(text):
            m = rng.choice(list(_DATE.finditer(text)))
            year = int(m.group(2)) + rng.choice([-2, -1, 1, 2])
            text = text[:m.start(2)] + str(year) + text[m.end(2):]
        else:
            text = text.rstrip('\n') + f'\n\nChecked again ({rng.randint(1, 999)}).\n'
        path.write_text(text, encoding='utf-8', newline='\n')
        _touch_later(path)
        return f'{kind} {path.name}'

    def test_seeds(self) -> None:
        for seed in range(4):
            rng = random.Random(seed)
            done = [self._random_edit(rng) for _ in range(rng.randint(2, 4))]
            self.changed_build()
            want = full_build_files(site, self.root, self.out)
            lines = site_differences(site_files(self.out), want)
            self.assertEqual(lines, [], f'seed {seed}: {done}')


if __name__ == '__main__':
    unittest.main()
