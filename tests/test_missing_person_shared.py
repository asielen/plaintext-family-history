"""
test_missing_person_shared.py - a person whose record is missing counts as
living in everything that leaves the archive (SPEC §21).

What the owner could notice: nothing, which is the trouble. He drags Amy
Tillman's file into notes/, or copies half an archive, and her number is
left behind in a letter, a census, an event and a photograph. Nobody can say
from what is left whether she is alive. So the shared site leaves her out of
every page and data file, as it leaves out anyone living, and the build ends
with a line that lists the numbers with no record.

Amy (living: true in example-archive) is put into every kind of record that
can name a person by number; then her file is moved away. A name written with
no number keeps the rules it has: those are checked here too, so the repair
never hides a neighbour who was only ever a name.
"""

from __future__ import annotations

import contextlib
import io
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import gedcom  # noqa: E402
import index as index_mod  # noqa: E402
import packet  # noqa: E402
import site_changes  # noqa: E402
import wikitree  # noqa: E402
from fha import _load_site_module  # noqa: E402
from site_equivalence import full_build_files, site_differences, site_files  # noqa: E402
from test_site_changed import write_photo_catalog  # noqa: E402

site = _load_site_module()

AMY = 'p-c3erm9dtf3'
AMY_FILE = 'people/stubs/tillman__amy_p-c3erm9dtf3.md'
JOAN = 'p-0gzzc64207'
JOAN_FILE = 'people/stubs/lindqvist__joan_p-0gzzc64207.md'
THOMAS = 'p-de957bcda1'
AMY_LINK = f'"[[{AMY}|Amy Tillman]]"'
JOAN_LINK = f'"[[{JOAN}|Joan Lindqvist]]"'
# Amy's birth date, used by nothing else in the example, however it is written.
BORN = re.compile(r'1951-05-17|17 May 1951|May 17, 1951|17 May')

LETTER = f'''---
id: s-zz11111111
title: Letter about a birth in Fairview
source_type: letter
source_class: original
citation: "Letter, 1951."
people:
  - {AMY_LINK}
  - {JOAN_LINK}
created: 2026-12-01
---

## Transcript
The baby came at dawn and the whole street heard of it.

## Claims
```yaml
- value: "[[{AMY}|Amy Tillman]] was born 17 May 1951"
  id: c-zz11111101
  type: birth
  persons: [{AMY_LINK}, {JOAN_LINK}]
  roles: {{child: {AMY}, parent: [{JOAN}]}}
  date: 1951-05-17
  place: l-7c1a9f4e22
  status: accepted
  confidence: high
- value: Amy Tillman is a child of Joan Lindqvist
  id: c-zz11111102
  type: relationship
  subtype: parent-child
  persons: [{AMY_LINK}, {JOAN_LINK}]
  roles: {{child: {AMY}, parent: [{JOAN}]}}
  status: accepted
  confidence: high
```
'''

CENSUS = f'''---
id: s-zz22222222
title: Fairview directory, 1960
source_type: other
source_class: original
source_date: 1960
citation: "Fairview directory, 1960."
people:
  - {AMY_LINK}
  - {JOAN_LINK}
  - "[[p-zz99999999|Amy Tillman]]"
  - Old Mr Penrose of Mill Lane
created: 2026-12-01
---

## Claims
```yaml
- value: Joan Lindqvist and Amy Tillman lived in Fairview
  id: c-zz22222201
  type: residence
  persons: [{JOAN_LINK}, {AMY_LINK}]
  roles: {{head: {JOAN}, household_member: [{AMY}]}}
  date: 1960
  place: l-7c1a9f4e22
  status: accepted
  confidence: high
```
'''

# Only names, no number for the second: the rules for plain names hold.
NAMES = f'''---
id: s-zz33333333
title: Fairview church supper, 1938
source_type: other
source_class: original
source_date: 1938
citation: "Church supper list, 1938."
people:
  - {JOAN_LINK}
  - Old Mr Penrose of Mill Lane
created: 2026-12-01
---

## Claims
```yaml
- value: Joan Lindqvist sang at the supper beside Old Mr Penrose of Mill Lane
  id: c-zz33333301
  type: residence
  persons: [{JOAN_LINK}, "[[Old Mr Penrose of Mill Lane]]"]
  roles: {{head: {JOAN}}}
  date: 1938
  place: l-7c1a9f4e22
  status: accepted
  confidence: high
```
'''

EVENT = f'''---
id: e-zz11111111
aliases: [e-zz11111111]
title: Supper on Elm Street
kind: party
date: 1961
place: "[[l-7c1a9f4e22|Fairview]]"
subjects: [{JOAN_LINK}]
people:
  - {AMY_LINK}
sources: ["[[s-zz22222222]]"]
created: 2026-12-01
---

## Story
Joan cooked, and [[{AMY}|Amy Tillman]] carried the plates.
'''

STORY = f'''---
title: The house on Elm Street
summary: Joan and her kitchen.
share: true
people: [{JOAN_LINK}, {AMY_LINK}]
created: 2026-12-01
---

Joan kept house for [[{AMY}|Amy Tillman]] and for herself.
'''


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def archive_naming_amy(folder: Path, *, missing: bool) -> Path:
    """example-archive with Amy in every kind of record; `missing` moves her
    own file into notes/, where the tools do not look for people."""
    root = folder / 'archive'
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    write(root, 'sources/letters/birth-letter_s-zz11111111.md', LETTER)
    write(root, 'sources/other/fairview-directory-1960_s-zz22222222.md', CENSUS)
    write(root, 'sources/other/church-supper-1938_s-zz33333333.md', NAMES)
    write(root, 'events/supper-on-elm-street_e-zz11111111.md', EVENT)
    write(root, 'notes/narratives/the-house-on-elm-street.md', STORY)
    # What an installed archive carries beside its records.
    for rel in ('AGENTS.md', 'docs/SPEC.md', '.claude/skills/today/SKILL.md',
                '.plaintext-backup/2026-12-01/docs/SPEC.md'):
        write(root, rel, 'roles:\n  parent: [p-zz88888888]   # an example\n')
    write(root, 'notes/research/who-was-she.md', 'Ask Ruth who [[p-zz77777777]] was.\n')
    joan = (root / JOAN_FILE).read_text(encoding='utf-8')
    write(root, JOAN_FILE, joan.replace(
        '## Biography\n', f'## Biography\nJoan wrote often to [[{AMY}|Amy Tillman]].\n\n', 1))
    if missing:
        (root / AMY_FILE).rename(root / 'notes' / Path(AMY_FILE).name)
    _quiet(index_mod.build_index, root, {})
    # A photo of Joan with Amy in it, and one marked as tied to Amy.
    write_photo_catalog(
        root,
        extra_people={'clara-frost-portrait.jpg': [(JOAN, 'pid-keyword'), (AMY, 'pid-keyword')]},
        extra_keywords={'clara-frost-portrait.jpg': ['PUBLISH: Family Site'],
                        'bradford-home-1954.jpg': ['PUBLISH: Family Site', f'RELATED: {AMY}']})
    return root


class SharedSiteTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cls.root = archive_naming_amy(folder / 'gone', missing=True)
        cls.out = cls.root / 'generated' / 'site'
        cls.result = _quiet(site.run_site, cls.root, cls.out)
        cls.files = site_files(cls.out)
        living = archive_naming_amy(folder / 'here', missing=False)
        _quiet(site.run_site, living, living / 'generated' / 'site')
        cls.living = site_files(living / 'generated' / 'site')

    def text(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def test_no_file_of_the_shared_site_carries_her_name_birth_date_or_number(self):
        self.assertEqual(self.result['status'], 'ok', self.result['messages'])
        # Each kind of page she is named for was built, so silence means something.
        for rel in (f'persons/{JOAN}.html', 'sources/s-zz22222222.html', 'places/l-7c1a9f4e22.html',
                    'events/e-zz11111111.html', 'stories/the-house-on-elm-street.html',
                    'data/search-data.js', 'data/chart-data.js', 'map.html', 'charts.html'):
            self.assertIn(rel, self.files)
        told = re.compile(f'Amy Tillman|{AMY}|p-zz99999999|{BORN.pattern}', re.IGNORECASE)
        leaks = {}
        for rel, data in self.files.items():
            found = told.findall(f"{rel} {data.decode('utf-8', errors='replace')}")
            if found:
                leaks[rel] = sorted(set(found))
        self.assertEqual(leaks, {})

    def test_the_letter_about_her_birth_has_no_page(self):
        self.assertNotIn('sources/s-zz11111111.html', self.files)

    def test_the_site_has_the_pages_it_has_when_her_record_says_she_is_living(self):
        self.assertEqual(sorted(self.files), sorted(self.living))

    def test_a_photo_of_her_or_tied_to_her_stays_home(self):
        with_amy = _photo_pages(self.root, 'clara-frost-portrait.jpg', 'bradford-home-1954.jpg')
        self.assertEqual([rel for rel in self.files if Path(rel).name in with_amy], [])

    def test_a_plain_name_with_no_number_is_shown_as_before(self):
        # On a record of its own, and on one that also names a missing number.
        for sid in ('s-zz33333333', 's-zz22222222'):
            page = self.text(f'sources/{sid}.html')
            self.assertIn('Old Mr Penrose of Mill Lane', page)
            self.assertIn('Not in the tree yet', page)

    def test_the_build_ends_with_a_line_that_lists_the_numbers(self):
        last = self.result['messages'][-1]
        self.assertTrue(last.startswith('WARNING: 3 person numbers have no record'), last)
        self.assertIn(AMY, last)
        self.assertIn(f'{AMY} (in supper-on-elm-street_e-zz11111111.md)', last)
        self.assertIn('p-zz99999999 (in fairview-directory-1960_s-zz22222222.md)', last)
        self.assertTrue(last.endswith('Run `fha lint` to see where they are used.'), last)

    def test_an_example_number_in_the_manual_or_a_skill_is_nobody(self):
        self.assertNotIn('p-zz88888888', '\n'.join(self.result['messages']))

    def test_a_number_in_his_own_notes_is_somebody(self):
        self.assertIn('p-zz77777777 (in who-was-she.md)', self.result['messages'][-1])

    def test_the_line_names_three_numbers_with_a_file_each_and_counts_the_rest(self):
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.missing_people = {f'p-zz000000{n:02d}': [f'sources/other/a_s-{n}.md', 'notes/b.md']
                                  for n in range(13)}
        line = builder._missing_people_message()
        self.assertEqual(line.count('p-zz'), 3)
        self.assertIn('p-zz00000002 (in a_s-2.md); and 10 more. Run `fha lint`', line)
        self.assertNotIn('b.md', line)
        self.assertLess(len(line), 400)

    def test_the_private_preview_still_shows_her_as_not_in_the_tree(self):
        out = self.root / 'generated' / 'site-linked'
        result = _quiet(site.run_site, self.root, out, linked=True)
        page = (out / 'sources' / 's-zz11111111.html').read_text(encoding='utf-8')
        self.assertIn('Amy Tillman', page)
        self.assertIn('Not in the tree yet', page)
        self.assertFalse([m for m in result['messages'] if 'no record, so the shared' in m])

    def test_building_both_sites_gives_each_as_it_is_alone(self):
        shared, linked = self.root / 'both' / 'site', self.root / 'both' / 'site-linked'
        self.addCleanup(shutil.rmtree, shared.parent, True)
        out = _quiet(site.run_both, self.root, shared, linked)
        self.assertEqual(out['status'], 'ok')
        self.assertEqual(site_differences(site_files(shared), self.files), [])
        alone = self.root / 'alone' / 'site-linked'
        self.addCleanup(shutil.rmtree, alone.parent, True)
        _quiet(site.run_site, self.root, alone, linked=True)
        self.assertEqual(site_differences(site_files(linked), site_files(alone)), [])


def _photo_pages(root: Path, *names: str) -> set[str]:
    """The file names the shared site would give these photos' own pages."""
    conn = sqlite3.connect(root / '.cache' / 'photos.sqlite')
    try:
        return {site.photo_page_name(group or path) for path, group in conn.execute(
            'SELECT path, group_id FROM photos') if Path(path).name in names}
    finally:
        conn.close()


class QuickBuildTests(unittest.TestCase):

    def test_a_quick_build_after_her_record_went_is_what_a_full_build_makes(self):
        """`fha site --changed`, the day after her file was dragged away."""
        with tempfile.TemporaryDirectory() as tmp:
            root = archive_naming_amy(Path(tmp), missing=False)
            # Dead, so the site of the day before names her.
            text = (root / AMY_FILE).read_text(encoding='utf-8')
            write(root, AMY_FILE, text.replace('living: true\n', 'living: false\n'))
            _quiet(index_mod.build_index, root, {})
            out = root / 'generated' / 'site'
            _quiet(site.run_site, root, out)
            self.assertTrue([rel for rel, data in site_files(out).items() if b'Amy Tillman' in data])

            (root / AMY_FILE).rename(root / 'notes' / Path(AMY_FILE).name)
            _quiet(index_mod.build_index, root, {})
            result = _quiet(site.run_site, root, out, changed=True)
            self.assertEqual(result['status'], 'ok', result['messages'])
            self.assertIn(AMY, result['messages'][-1])
            now = site_files(out)
            self.assertEqual([rel for rel, data in now.items() if b'Amy Tillman' in data], [])
            # A change of who may be shown always asks for a full build after it.
            self.assertIsNotNone(now.pop(site_changes.NOT_READY_FILE, None))
            self.assertEqual(site_differences(now, full_build_files(site, root, out)), [])


class MergedIntoNobodyTests(unittest.TestCase):
    """Amy's record says she was merged into a number with no record: she is
    kept out, and the build still names the line to fix."""

    def test_the_merge_warning_still_names_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = archive_naming_amy(Path(tmp), missing=False)
            text = (root / AMY_FILE).read_text(encoding='utf-8')
            write(root, AMY_FILE, text.replace(
                'living: true\n', 'living: false\nstatus: merged\nmerged_into: p-zz99999999\n'))
            _quiet(index_mod.build_index, root, {})
            result = _quiet(site.run_site, root, root / 'generated' / 'site')
            self.assertEqual(result['status'], 'ok')
            broken = [m for m in result['messages'] if 'recorded as merged into another' in m]
            self.assertEqual(len(broken), 1, result['messages'])
            self.assertIn(Path(AMY_FILE).name, broken[0])
            for rel, data in site_files(root / 'generated' / 'site').items():
                self.assertNotIn(b'Amy Tillman', data, rel)


class OtherExportTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = archive_naming_amy(Path(tmp.name), missing=True)
        # Joan's marriage licence, to a man whose record is missing too.
        write(cls.root, 'sources/vital-record/marriage_s-zz44444444.md', f'''---
id: s-zz44444444
title: Marriage licence, 1946
source_type: vital-record
source_class: original
citation: "Marriage licence, 1946."
people: [{JOAN_LINK}, "[[p-zz88888888|Amy Tillman]]"]
created: 2026-12-01
---

## Claims
```yaml
- value: Joan Lindqvist married 11 June 1946
  id: c-zz44444401
  type: marriage
  persons: [{JOAN_LINK}, "[[p-zz88888888]]"]
  roles: {{spouse: [{JOAN}, p-zz88888888]}}
  date: 1946-06-11
  status: accepted
  confidence: high
```
''')
        # Twins: Cody Avery's birthday is his missing twin's too.
        write(cls.root, 'sources/vital-record/twins_s-zz55555555.md', '''---
id: s-zz55555555
title: Birth register, twins
source_type: vital-record
source_class: original
citation: "Birth register."
created: 2026-12-01
---

## Claims
```yaml
- value: Twins born 4 July 1899
  id: c-zz55555501
  type: birth
  persons: [p-2bwevp9s1c, p-zz77777777]
  roles: {child: [p-2bwevp9s1c, p-zz77777777]}
  date: 1899-07-04
  status: accepted
  confidence: high
```
''')
        path = cls.root / JOAN_FILE
        write(cls.root, JOAN_FILE, path.read_text(encoding='utf-8').replace('tier: stub', 'tier: curated'))
        _quiet(index_mod.build_index, cls.root, {})
        write_photo_catalog(cls.root)

    def test_gedcom_leaves_her_and_the_marriage_out(self):
        text = _quiet(gedcom.run_gedcom, self.root, None, all_persons=True)['text']
        self.assertIn('Joan', text)
        for what in ('Amy', AMY, '11 JUN 1946', '17 MAY 1951', 'p-zz88888888', '4 JUL 1899'):
            self.assertNotIn(what, text)

    def test_wikitree_reads_her_as_a_living_person(self):
        result = _quiet(wikitree.run_wikitree, self.root, JOAN)
        self.assertIn('Joan wrote often to [living person].', result['text'] or '', result)
        self.assertNotIn('Amy Tillman', result['text'])

    def test_a_packet_warns_that_someone_in_it_may_be_living(self):
        result = _quiet(packet.run_packet, self.root, JOAN, self.root / 'out')
        self.assertEqual(result['status'], 'ok', result['messages'])
        readme = (Path(result['packet_dir']) / 'README.txt').read_text(encoding='utf-8')
        self.assertIn(f'Someone with no record in the archive [{AMY}]', readme)


if __name__ == '__main__':
    unittest.main()
