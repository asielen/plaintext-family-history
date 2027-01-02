"""Tests for `fha undo`: whatever a command did, the undo puts every file back.

What the owner gets: he runs any fha command, sees it was the wrong one, types
`fha undo`, and the archive is byte for byte what it was. An undo that misses
one file is worse than none, so `CHANGES` below lists every command, and every
action in the workbench, that changes the archive. Each one is run on a copy of
example-archive, taken back, and made again with `--redo` (and taken back
once more, where the next row uses the same copy). Every time the whole tree is
compared, folders included.

`LEAVES_ALONE` lists the others, and each of those is run too: the archive must
be as it was, and nothing kept to take back. `NOT_COVERED` says why a few are in
neither. `TestNoCommandIsForgotten` reads the parsers and the workbench's own
list of actions and fails when something is in none of the three, so a new
command, action or repair flag needs a line here before the tests pass. So does
any new flag of a command that only reads (`ONLY_READ`).

The rows marked `exiftool` write into a photo or a document and are skipped
where the program is missing (CI has none): run them on a computer that has it.
tests/test_undo_recorder.py covers that path without it.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import io
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
for folder in (REPO, REPO / 'tools', HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import build_commands_doc  # noqa: E402
import fha  # noqa: E402
import helper  # noqa: E402
import serve  # noqa: E402
import set_aside as set_aside_tool  # noqa: E402
import site_css  # noqa: E402
import turns  # noqa: E402
import undo  # noqa: E402
import undo_log  # noqa: E402
from _lib import load_fha_yaml  # noqa: E402
from keyword_fixture_files import EXIFTOOL, fixture_bytes, legacy_iptc_write  # noqa: E402
from site_snapshot import find_browser  # noqa: E402
from test_places import _write_geonames  # noqa: E402
from test_source_extract import HAVE_PYPDF, _minimal_pdf  # noqa: E402


Setup = Callable[[Path], 'str | None']


class Row(NamedTuple):
    """One command, or one action in the workbench."""
    words: str                                # as typed after `fha`; {} is what the setup returns
    setup: Setup | None = None                # what has to be there first
    exiftool: bool = False                    # it reads or writes inside photos or documents
    during: Callable[[Path], contextlib.AbstractContextManager] | None = None    # goes around it
    args: dict | None = None                  # the workbench: `words` is the action, these its fields
    ready: object = True                      # false: something it needs is not on this computer


# ── What has to be there first ────────────────────────────────────────────────

def put(rel: str, content: str | bytes) -> Setup:
    """A new file."""
    def setup(archive: Path) -> None:
        path = archive / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
    return setup


def change(rel: str, old: str, new: str) -> Setup:
    """A record he has edited."""
    def setup(archive: Path) -> None:
        path = archive / rel
        text = path.read_text(encoding='utf-8')
        if text.count(old) != 1:
            raise AssertionError(f'{old!r} is there {text.count(old)} times in {rel}')
        path.write_text(text.replace(old, new), encoding='utf-8', newline='\n')
    return setup


def move(rel: str, to: str) -> Setup:
    """A file he has moved himself."""
    def setup(archive: Path) -> None:
        (archive / to).parent.mkdir(parents=True, exist_ok=True)
        (archive / rel).rename(archive / to)
    return setup


def first(*lines: str) -> Setup:
    """Commands that have to have run."""
    def setup(archive: Path) -> None:
        for words in lines:
            code, said = run(archive, words, ANSWERS)
            if code > 1:                      # 1 is "there are warnings"
                raise AssertionError(f'fha {words} gave {code}: {said}')
    return setup


def each(*setups: Setup) -> Setup:
    def setup(archive: Path) -> str | None:
        found = [s(archive) for s in setups]
        return next((f for f in found if f), None)
    return setup


def set_aside(archive: Path) -> str:
    """Somebody set aside; returns the folder that holds the plan."""
    first(SET_ASIDE)(archive)
    return next(p.name for p in (archive / 'set-aside').iterdir() if p.is_dir())


def stays_home(name: str) -> Setup:
    """A list from an earlier set-aside keeps this file off the shared site."""
    return put('set-aside/2026-12-14_pryor/MANIFEST.md',
               f'```yaml\nrecords:\n- id: p-wrpdnf9nhn\nphotos_held:\n- {name}\n```\n')


def half_set_aside(archive: Path) -> None:
    """The same, but his file was held open just then, so it could not move and
    the other records could not be put back either."""
    put = {'problems': ['the file is held open'], 'by_hand': [], 'notes': []}
    with (mock.patch.object(set_aside_tool, '_rename', side_effect=OSError('the file is held open')),
          mock.patch.object(set_aside_tool, '_restore', return_value=put)):
        run(archive, SET_ASIDE)


def a_site(archive: Path) -> None:
    """The site, built when no row before this one has built it."""
    if not (archive / 'generated' / 'site' / 'index.html').exists():
        first('site')(archive)


def in_this_design(archive: Path):
    """`fha site look` writes beside the tools, so say they are in the archive."""
    own = archive / '.fha' / 'design'
    own.mkdir(parents=True, exist_ok=True)
    if not (own / 'custom.css').exists():
        shutil.copy2(REPO / 'design' / 'custom.css', own)
    return mock.patch.object(site_css, 'DESIGN_DIR', own)


ANSWERS = 'y\n' * 9                           # what he types when a command asks
FIXTURES = (HERE / 'fixtures').as_posix()

THOMAS, MARGARET, CALVIN = 'p-de957bcda1', 'p-cd795c61e0', 'p-fa7541e871'
ALEX, JAMES, CAESAR = 'p-0a1b2c3d4e', 'p-2b3c4d5e6f', 'p-3kq9v8x2m1'
CALEB, CHASTINA, EDWIN = 'p-075114a0f8', 'p-d00c678c1a', 'p-pk4bz9swq7'
CENSUS, CENSUS_1880, POEM = 's-7k2m9q4w1e', 's-4f5f215e60', 's-73w2svmqx2'
PORTRAIT, NOTES = 's-a4pr5tpsmt', 's-fa1234567b'
BIRTH, COUNTY_COPY = 's-fd4567890e', 's-h6dk4mktwd'
SUGGESTED = 'c-r6r1xk7aym'
FAIRVIEW, EASTON = 'l-7c1a9f4e22', 'l-hs0wwyd15z'
WEDDING = 'e-5h4rq3mh5j'
STORY = 'how-the-hartleys-came-to-fairview'

THOMAS_RECORD = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
                 f'hartley__thomas_edward_{THOMAS}.md')
JAMES_RECORD = f'people/002 James Robert Bradford [Alex]/bradford__james_robert_{JAMES}.md'
CAESAR_RECORD = f'people/stubs/__caesar_{CAESAR}.md'
CENSUS_NAME = '1850-census-easton-hartley-household_s-7k2m9q4w1e'
CENSUS_RECORD = f'sources/census/{CENSUS_NAME}.md'
CENSUS_SCAN = f'documents/census/{CENSUS_NAME}/{CENSUS_NAME}.jpg'
PORTRAIT_RECORD = f'sources/photos/thomas-hartley-studio-portrait_{PORTRAIT}.md'
PORTRAIT_PHOTO = 'photos/thomas-hartley-portrait.jpg'
LETTER = 'Dear Ethel,\n\nThe mill is running again.\n\nThomas\n'
SET_ASIDE = f'set-aside {EDWIN} --reason "Not family." --despite-tie --apply'
A_CLAIM = '''- value: The lodge supper in Fairview
  id: c-bee5000001
  type: event
  persons:
    - "[[p-de957bcda1|Thomas Edward Hartley]]"
    - "[[p-cd795c61e0|Margaret A. Cole]]"
    - "[[p-fa7541e871|Calvin George Hartley]]"
  date: 1882-05-02
  status: accepted
  reviewed: 2026-07-02
  confidence: medium
  information: primary
  evidence: direct

'''

DRAFTS = f'''- source: {CENSUS}
  new_people:
    boarder: {{name: Rose Tillman, sex: F, birth: about 1830}}
  facts:
    - type: residence
      value: Rose Tillman lived with the Hartleys in Easton
      date: 1850
      persons: [boarder, {THOMAS}]
'''

A_BOOK = '''---
id: s-bee5000001
title: A history of Breton County
source_type: book
files:
  - file: documents/book/county-history_s-bee5000001.pdf
    is_primary: true
created: 2026-06-14
---

## Notes
A fat county history.
'''


def somebody_new(pid: str) -> Setup:
    """A claim that names a person who has no record yet."""
    return change(CENSUS_RECORD, '```yaml\n', '```yaml\n' + A_CLAIM.replace(
        'p-fa7541e871|Calvin George Hartley', f'{pid}|Mary Hartley'))


CHANGES = {
    'claims': [
        Row(f'claim {SUGGESTED} --status accepted'),
        Row(f'claim {SUGGESTED} --value "A portrait made in the studio" --notes "Checked."'),
        Row(f'claim new --source {CENSUS} --type residence --persons {THOMAS} '
            '--value "Lived in Easton" --date 1850'),
        Row(f'claim new --source {CENSUS} --type birth --value "Born to Caleb" --date 1840~ '
            f'--role child:{THOMAS} --role parent:{CALEB}'),
        # His mother is no parent on it any more: their lines in each other's records go too.
        Row(f'claim c-2e6b1f9c45 --role child:{THOMAS} --role parent:{CALEB} --role witness:{CHASTINA}'),
        Row('claim c-d22ce0ac77 --clear place --clear place-text'),
        Row('claim new --from-file ../drafts.yaml', put('../drafts.yaml', DRAFTS)),
    ],
    'decisions': [
        Row('confirm xref c-77a0c5e218 c-fa0000001a --as corroborates'),
        Row(f'confirm cooccur {THOMAS} {CAESAR} --source {CENSUS} --subtype neighbor'),
        Row(f'confirm dismiss {THOMAS} {CAESAR}'),
        Row(f'confirm undismiss {THOMAS} {CAESAR}', first(f'confirm dismiss {THOMAS} {CAESAR}')),
        Row('confirm place c-fe0000003c --name Manhattan --hierarchy "Manhattan, Kansas, USA"'),
        Row('confirm event c-bee5000001 --title "The lodge supper" --kind gathering '
            f'--subjects {THOMAS}',
            each(change(CENSUS_RECORD, '```yaml\n', '```yaml\n' + A_CLAIM), first('index'))),
        Row(f'confirm discovery "Thomas kept bees." --refs {THOMAS}'),
        Row('confirm discovery --edit 1 "Thomas kept bees and pigs."'),
        Row('confirm discovery --remove 1'),
        Row(f'confirm search {THOMAS} --repository "Suffolk County Archive" --result nil'),
        Row(f'confirm draft {JAMES}',
            change(JAMES_RECORD, '\n## Stories\n', '\n## Stories\n\nHe kept bees.\n\n'
                   '<!-- AI-DRAFT 2026-12-01 a story to check -->\n')),
        Row(f'confirm merge {CAESAR} --into {THOMAS} --reason "The same man"'),
        Row(f'confirm unmerge {CAESAR}',
            first(f'confirm merge {CAESAR} --into {THOMAS} --reason "The same man"')),
        Row(f'confirm unmerge {CAESAR} --give c-4q2p9k3n7m:{CAESAR}',
            first(f'confirm merge {CAESAR} --into {THOMAS} --reason "The same man"')),
    ],
    'people': [
        Row('person new "Rose Tillman" --sex F --birth 1871'),
        Row(f'person rename {THOMAS} "Thomas Edwin Hartley"'),
        Row(f'person set-living {ALEX} true'),
        Row(f'person set-sex {ALEX} M'),
        Row(f'person set-profile-photo {THOMAS} photos/thomas-hartley-portrait.jpg'),
        Row(f'person split {THOMAS} --as "Thomas Hartley" --sources s-7k2m9q4w1e --reason "Two men" --apply'),
        Row(f'person split {THOMAS} --to {CALVIN} --claims c-4q2p9k3n7m --reason "Two men" --apply'),
        Row(f'person tag {THOMAS} --add farmer'),
        Row(f'person tag {THOMAS} --remove farmer', first(f'person tag {THOMAS} --add farmer')),
        Row(f'person restrict {CAESAR}'),
        Row(f'person aka {THOMAS} --add "Tom Hartley"'),
        Row(f'person aka {THOMAS} --remove "Tom Hartley"',
            first(f'person aka {THOMAS} --add "Tom Hartley"')),
        Row(f'person estimate {CAESAR} --birth "circa 1840"'),
        Row(f'person note {THOMAS} --section stories --text "He kept bees."'),
        Row(f'person edit {THOMAS} --section biography --text "Thomas farmed near Fairview."'),
        Row(f'person edit-note {CALEB} --section stories --old-text "He kept bees." '
            '--text "He kept bees and pigs."',
            first(f'person edit {CALEB} --section stories --text "He kept bees."')),
        Row(f'person promote {CALEB}'),
        Row(f'person promote {CAESAR} --into connections/'),
        Row(f'person relate {CAESAR} --spouse {CHASTINA} --reciprocal'),
        Row(f'person relate {CAESAR} --remove {CHASTINA}',
            first(f'person relate {CAESAR} --spouse {CHASTINA} --reciprocal')),
        Row(f'person set-external-id {THOMAS} findagrave 12345678'),
        Row(f'person set-external-id {THOMAS} findagrave 87654321 --remove',
            first(f'person set-external-id {THOMAS} findagrave 12345678',
                  f'person set-external-id {THOMAS} findagrave 87654321 --duplicate')),
        Row(f'person set-external-reviewed {THOMAS} wikitree --date 2026-12-01'),
    ],
    'sources': [
        Row(f'source set-title {CENSUS} "The Hartleys in the census of 1850"'),
        Row(f'source set {CENSUS} --date 1850-08-15 --citation "Page 207." --repository "FamilySearch" '
            f'--add-person {CALVIN} --add-link https://example.org/record/12'),
        Row(f'source set {CENSUS} --remove-person {THOMAS} --remove-link https://example.org/record/12 '
            '--clear repository', first(f'source set {CENSUS} --add-link https://example.org/record/12')),
        Row(f'source set {CENSUS} --type vital-record'),
        Row(f'source note {CENSUS} --text "The corner of the page is torn."'),
        Row('source new --type proof-argument --title "When Thomas Edward Hartley was born"'),
        Row(f'source edit-note {PORTRAIT} --old-text "The corner is torn." --text "It is whole."',
            first(f'source note {PORTRAIT} --text "The corner is torn."')),
        Row(f'source set-display-title {CENSUS} "The Hartleys in 1850"'),
        Row(f'source set-display-note {CENSUS} "The first census to name everybody."'),
        Row(f'source restrict {CENSUS}'),
        Row(f'source clear-needs-info {POEM}',
            change(f'sources/creative-work/the-evening-freight_{POEM}.md', '\ncreated:',
                   '\nneeds_info: true\nneeds_info_reason: "filed from a bare file"\ncreated:')),
        Row(f'source set-primary {PORTRAIT} --file calvin-hartley-garden.jpg',
            change(PORTRAIT_RECORD, '    is_primary: true\n', '    is_primary: true\n'
                   '  - file: photos/calvin-hartley-garden.jpg\n    role: back\n')),
        Row(f'source merge {BIRTH} {COUNTY_COPY}',
            stays_home(f'documents/vital-record/james-bradford-birth-county-copy_{COUNTY_COPY}.txt')),
        Row(f'source clear-keyword {CENSUS} --keyword Heartley --replace-with Hartley '
            f'--file {CENSUS_NAME}.jpg',
            lambda archive: legacy_iptc_write(archive / CENSUS_SCAN, 'Heartley'), exiftool=True),
        Row('source extract s-bee5000001', each(
            put('sources/book/county-history_s-bee5000001.md', A_BOOK),
            put('documents/book/county-history_s-bee5000001.pdf',
                _minimal_pdf(['Hartley arrived 1854', 'He farmed Marsh Creek']))), ready=HAVE_PYPDF),
    ],
    'events and stories': [
        Row(f'event new --title "A picnic" --kind gathering --subjects {THOMAS} --date 1882-06-14'),
        Row(f'event add {WEDDING} --person {CAESAR} --source {CENSUS}'),
        Row(f'event remove {WEDDING} --person {CAESAR}',
            first(f'event add {WEDDING} --person {CAESAR}')),
        Row(f'event edit {WEDDING} --section story --text "It rained all day."'),
        Row(f'event note {WEDDING} --section notes --text "It rained."'),
        Row(f'event edit-note {WEDDING} --section notes --old-text "It rained." --text "It poured."',
            first(f'event edit {WEDDING} --section notes --text "It rained."')),
        Row('story new --title "The bees" --text "Thomas kept bees."'),
        Row(f'story edit {STORY} --text "They came by cart."'),
        Row(f'story note {STORY} --text "They came by cart."'),
        Row(f'story edit-note {STORY} --old-text "They came by cart." --text "They came by train."',
            first(f'story edit {STORY} --text "They came by cart."')),
        Row(f'story set {STORY} --author "Alex James Bradford"'),
    ],
    'places': [
        Row(f'places set {EASTON} --coords "43.05, -73.5" --kind town'),
        Row(f'places note {FAIRVIEW} --text "The mill burned."'),
        Row(f'places edit-note {EASTON} --old-text "The mill burned." --text "It burned twice."',
            change('places/places.yaml', '  coords: [43.03, -73.53]\n',
                   '  coords: [43.03, -73.53]\n  notes: |\n    The mill burned.\n')),
        Row(f'places page {EASTON}'),
        Row('places candidates --register --threshold 1'),
        Row('places link --apply', each(
            change(PORTRAIT_RECORD, '  date: 1895~\n  status',
                   '  date: 1895~\n  place_text: Fairview, Breton County, Kansas\n  status'),
            first('index'))),
        Row(f'places geocode --place {FAIRVIEW} --offline', each(
            change('places/places.yaml', '  coords: [39.8, -95.6]\n', ''), first('index'),
            lambda archive: _write_geonames(archive / '.cache' / 'geonames'))),
    ],
    'filing': [
        Row('process inbox/mill-letter.txt --type letter --title "Letter about the mill" '
            '--date 1883-04-02', put('inbox/mill-letter.txt', LETTER)),
        Row('process inbox/1964-ethel-hartley-tape --type interview --title "The Ethel Hartley tape"'),
        Row(f'process inbox/porch.jpg --type photo --title "The porch" --people {THOMAS}',
            put('inbox/porch.jpg', fixture_bytes('.jpg')), exiftool=True),
        Row('process inbox/scans/* --type letter --yes', each(
            *(put(f'inbox/scans/{name}-letter.txt', f'{name}: {LETTER}') for name in ('mill', 'farm', 'lodge')),
            put('inbox/scans/farm-letter.notes.md', '---\ntitle: A letter from the farm\n---\nFrom the attic.\n'))),
        Row('process inbox/scans/* --variants one --yes', each(
            put('inbox/scans/porch.jpg', fixture_bytes('.jpg')), put('inbox/scans/porch-back.png', fixture_bytes('.png')),
            put('inbox/scans/deed/notes.md', '---\ntitle: The farm deed\nsource_type: land-record\n---\n'),
            put('inbox/scans/deed/deed.pdf', _minimal_pdf(['The farm deed']))), exiftool=True),
        Row(f'process inbox/ethel --people {THOMAS}', each(     # her entry joins the source that has the page
            *(put(f'inbox/{name}/{file}', text) for name, record in (
                ('thomas', '{"dbId": "6742", "recordId": "1001", "imageId": "45", "imageSaved": true}'),
                ('ethel', '{"dbId": "6742", "recordId": "1002", "imageId": "45", "imageSaved": false, '
                          '"same_image_as": {"where": "archive"}}'))
              for file, text in (
                  ('notes.md', f'---\ntitle: 1880 census, {name}\nsource_type: census\nexternal_links:\n'
                               f'  - url: https://www.ancestry.com/{name}\n---\nOf {name}.\n'),
                  ('record-data.json', f'{{"record": {record}}}'), ('page.html', f'<html>{name}</html>'))),
            put('inbox/thomas/record.gif', b'the page'), first('process inbox/thomas'))),
        Row(f'process {POEM} --more inbox/page-two.txt transcript', put('inbox/page-two.txt', LETTER)),
        Row(f'process refile {POEM} --to photos --yes',
            stays_home(f'documents/creative-work/the-evening-freight_{POEM}.txt')),
        Row(f'process refile {POEM} --to photos --dest Poems --yes', change(     # another record lists it too
            f'sources/census/1880-census-fairview-hartley-household_{CENSUS_1880}.md', 'files:\n',
            f'files:\n  - file: documents/creative-work/the-evening-freight_{POEM}.txt\n    role: page-2\n')),
        Row('capture --path "D:/Pictures/the mill.jpg" --note "The mill in the flood."'),
        Row('reconcile', move(f'documents/creative-work/the-evening-freight_{POEM}.txt',
                              f'documents/poems/the-evening-freight_{POEM}.txt')),
        Row('reorganize --apply --yes', each(
            move(f'documents/census/{CENSUS_NAME}/{CENSUS_NAME}.txt', f'documents/census/{CENSUS_NAME}.txt'),
            move(CENSUS_SCAN, f'documents/census/{CENSUS_NAME}.jpg'),
            change(CENSUS_RECORD, f'{CENSUS_NAME}/{CENSUS_NAME}.txt', f'{CENSUS_NAME}.txt'),
            change(CENSUS_RECORD, f'{CENSUS_NAME}/{CENSUS_NAME}.jpg', f'{CENSUS_NAME}.jpg'),
            first('index'))),
        Row(SET_ASIDE),
        Row('set-aside --undo {} --apply', set_aside),
        Row('set-aside --resume-undo', half_set_aside),
        Row(f'set-aside {CENSUS} --alone --reason "Another family." --apply'),
        Row('working-copy on'),
        Row('working-copy off --yes', first('working-copy on')),
    ],
    'photos': [
        Row(f'photoindex tag-person {CAESAR} --paths {PORTRAIT_PHOTO}', first('photoindex'),
            exiftool=True),
        Row(f'photoindex untag-person {PORTRAIT_PHOTO} {THOMAS}', first('photoindex'),
            exiftool=True),
        Row(f'photoindex publish {PORTRAIT_PHOTO} --album "The farm"', first('photoindex'),
            exiftool=True),
        Row(f'photoindex publish {PORTRAIT_PHOTO} --remove --album "The farm"',
            first('photoindex', f'photoindex publish {PORTRAIT_PHOTO} --album "The farm"',
                  'photoindex'), exiftool=True),
        Row(f'photoindex set-summary {PORTRAIT_PHOTO} --text "Thomas in his Sunday coat."',
            first('photoindex'), exiftool=True),
    ],
    'bringing things in': [
        Row(f'gedcom import "{FIXTURES}/gedcom/small.ged" --apply'),
        Row('convert-mining --apply', lambda archive: shutil.copytree(
            HERE / 'fixtures' / 'legacy-export' / 'mining', archive / 'mining') and None),
        Row('stubs --from-names "Rose Tillman; Albert Tillman"'),
        Row('stubs', each(somebody_new('p-bee5000001'), first('index'))),
    ],
    'repairs': [
        Row('lint --mint-stubs', somebody_new('p-bee5000001')),
        Row('lint --spawn-questions', change(CENSUS_RECORD, '  corroborates: [c-1b9d4e7a30]',
                                             '  contradicts: [c-1b9d4e7a30]')),
        Row('lint --fix-claims-fence', each(change(PORTRAIT_RECORD, '```yaml\n', ''),
                                            change(PORTRAIT_RECORD, '```\n', ''))),
        Row('lint --fix-ids', put('people/stubs/rose-tillman.md',
                                  '---\nname: Rose Tillman\nliving: false\n---\n\n# Rose Tillman\n')),
        Row('lint --fix-reciprocal',
            change('people/stubs/hartley__edith_louise_p-5e6f7g8h9j.md',
                   '  - to: "[[p-2b3c4d5e6f|James Robert Bradford]]"\n    type: child\n'
                   '    claims: ["[[c-fc0000002b]]"]\n', '')),
        Row('lint --fix-applied', each(
            change(JAMES_RECORD, '  - to: "[[p-3c4d5e6f7g|Carol Anne Simmons]]"\n    type: spouse\n'
                   '    claims: ["[[c-fc0000004d]]"]\n', ''),
            change('people/stubs/simmons__carol_anne_p-3c4d5e6f7g.md',
                   '  - to: "[[p-2b3c4d5e6f|James Robert Bradford]]"\n    type: spouse\n'
                   '    claims: ["[[c-fc0000004d]]"]\n', ''))),
        Row('lint --fix-duplicates', change(
            JAMES_RECORD, 'relationships:\n', 'relationships:\n'
            '  - to: "[[p-4d5e6f7g8h|George Arthur Bradford]]"\n    type: parent\n')),
        Row('lint --fix-surnames', put(
            'people/stubs/garcia_lopez__maria_jose_p-bee5000001.md',
            '---\nid: p-bee5000001\naliases: [p-bee5000001]\nname: Maria Jose Garcia Lopez\n'
            'living: false\ntier: stub\n---\n')),
        Row('lint --fix-aliases', change(JAMES_RECORD, 'aliases: [p-2b3c4d5e6f, James Robert Bradford',
                                         'aliases: [James Robert Bradford')),
        Row('lint --format-write', change(JAMES_RECORD, 'id: p-2b3c4d5e6f\n', '\n\nid: p-2b3c4d5e6f\n')),
        Row('normalize-links --write', change(JAMES_RECORD, '\n## Stories\n',
                                              '\n## Stories\nBorn at home [S-fd4567890e].\n')),
    ],
    'lists fha makes': [
        Row(f'views timeline {THOMAS}'),
        Row(f'views draft-queue {THOMAS}'),
        Row(f'views sources-index {JAMES}', each(
            change(JAMES_RECORD, '- Birth certificate - James', '- A certificate - James'),
            first('index'))),
        Row(f'views summary {JAMES}', each(
            change(JAMES_RECORD, '**Died:** 3 November', '**Died:** 4 November'), first('index'))),
        Row('views places', each(
            change('places/places.yaml', '  alt_names: [Fairview City]\n',
                   '  alt_names: [Fairview City, Fair View]\n'), first('index'))),
        Row('views refresh'),
        Row('views clean'),
        Row('views brackets --fix --yes', each(
            move('people/002 James Robert Bradford [Alex]', 'people/002 James Robert Bradford [Alexander]'),
            first('index'))),
        Row('views brackets --fix-promote --yes'),
        Row('views brackets --realign --yes'),
    ],
    'the site': [
        Row('site set hero.title "The Hartleys of Fairview"'),
        Row('site unset hero.title'),
        Row('site home --text "Welcome."'),
        Row(f'site hide {THOMAS} life-map'),
        Row(f'site unhide {THOMAS} life-map', first(f'site hide {THOMAS} life-map')),
        Row('site look text-size larger', during=in_this_design),
    ],
    # An archive with `links: obsidian` in its fha.yaml, where more files are made.
    'an Obsidian vault': [
        Row('views places'),
        Row(f'views canvas {THOMAS}'),
        Row('views refresh', first(f'views canvas {THOMAS}')),
        Row('normalize-links --write --obsidian'),
        Row(f'claim {SUGGESTED} --status accepted'),
        Row(f'person rename {CALEB} "Caleb Corey Hartley"'),
        Row(f'source set-title {CENSUS} "The Hartleys in the census of 1850"'),
    ],
    'the workbench': [
        Row('claim.review', args={'claim_id': SUGGESTED, 'status': 'accepted'}),
        Row('claim.new', args={'source_id': CENSUS, 'claim_type': 'residence', 'date': '1850',
                               'value': 'Lived in Easton', 'persons': [THOMAS]}),
        Row('confirm.xref', args={'claim_a': 'c-77a0c5e218', 'claim_b': 'c-fa0000001a',
                                  'relation': 'corroborates'}),
        Row('confirm.cooccur', args={'person_a': THOMAS, 'person_b': CAESAR, 'source_id': CENSUS,
                                     'subtype': 'neighbor'}),
        Row('confirm.dismiss', args={'person_a': THOMAS, 'person_b': CAESAR}),
        Row('confirm.undismiss', first(f'confirm dismiss {THOMAS} {CAESAR}'),
            args={'person_a': THOMAS, 'person_b': CAESAR}),
        Row('confirm.search', args={'person_id': THOMAS, 'result': 'nil',
                                    'repository': 'Suffolk County Archive'}),
        Row('person.new', args={'name': 'Rose Tillman', 'sex': 'F'}),
        Row('person.set-living', args={'person_id': ALEX, 'value': 'true'}),
        Row('person.set-sex', args={'person_id': ALEX, 'value': 'M'}),
        Row('person.set-profile-photo', args={'person_id': THOMAS, 'value': PORTRAIT_PHOTO}),
        Row('person.relate', args={'person_id': CAESAR, 'relation_type': 'spouse',
                                   'target_id': CHASTINA}),
        Row('person.add_family', args={'person_id': CAESAR, 'relation_type': 'child',
                                       'name': 'Rose Tillman', 'sex': 'F'}),
        Row('person.estimate', args={'person_id': CAESAR, 'birth': 'circa 1840'}),
        Row('person.edit', args={'person_id': THOMAS, 'section': 'biography',
                                 'text': 'Thomas farmed near Fairview.'}),
        Row('person.note', args={'person_id': THOMAS, 'section': 'stories',
                                 'text': 'He kept bees.'}),
        Row('person.edit_note', first(f'person edit {CALEB} --section stories --text "He kept bees."'),
            args={'person_id': CALEB, 'section': 'stories', 'old_text': 'He kept bees.',
                  'text': 'He kept bees and pigs.'}),
        Row('source.note', args={'source_id': CENSUS, 'text': 'The corner is torn.'}),
        Row('source.edit_note', first(f'source note {PORTRAIT} --text "The corner is torn."'),
            args={'source_id': PORTRAIT, 'old_text': 'The corner is torn.', 'text': 'It is whole.'}),
        Row('place.set', args={'place_id': EASTON, 'lat': '43.05', 'lon': '-73.5'}),
        Row('place.note', args={'place_id': FAIRVIEW, 'text': 'The mill burned.'}),
        Row('place.edit_note', change('places/places.yaml', '  coords: [43.03, -73.53]\n',
                                      '  coords: [43.03, -73.53]\n  notes: |\n    The mill burned.\n'),
            args={'place_id': EASTON, 'old_text': 'The mill burned.', 'text': 'It burned twice.'}),
        Row('process.file', put('inbox/mill-letter.txt', LETTER),
            args={'file': 'inbox/mill-letter.txt', 'source_type': 'letter',
                  'title': 'Letter about the mill'}),
        Row('capture.path', args={'path': 'D:/Pictures/the mill.jpg', 'note': 'In the flood.'}),
        Row('home.edit', args={'text': 'Welcome.'}),
        Row('upload', args={'filename': 'mill-letter.txt', 'data': LETTER.encode(),
                            'what': 'A letter about the mill', 'who': 'Thomas'}),
    ],
}

# What only reads, or makes files that can be made again from the records. The
# ones marked `exiftool` want the photo catalog, which it makes.
LEAVES_ALONE = [
    Row('id mint P'),
    Row(f'id check {THOMAS}'),
    Row(f'id find {THOMAS}'),
    Row('index'),
    Row('lint'),
    Row('check'),
    Row('doctor'),
    Row('stubs'),                             # nobody is waiting for a record
    Row(f'find {THOMAS}'),
    Row('search Fairview'),
    Row(f'relate {THOMAS} {JAMES}'),
    Row('metrics'),
    Row(f'compare {THOMAS}'),
    Row(f'compare {THOMAS} {CAESAR}'),
    Row('claim list'),
    Row(f'person split {THOMAS} --as "Thomas Hartley" --sources s-7k2m9q4w1e --reason "Two men"'),
    Row('brief --who "Thomas Hartley" "Margaret Cole" --place Fairview --year 1880'),
    Row('helper'),
    Row('calendar june'),
    Row('date convert 1732-02-11 --from julian'),
    Row('date feast Michaelmas 1850'),
    Row('repositories --place Fairview --year 1860 --record birth'),
    Row('xref'),
    Row('xref --include-suggested'),
    Row('cooccur'),
    Row('report'),
    Row('places lint'),
    Row('places candidates'),
    Row(f'views tree {THOMAS} --mode ancestors'),
    Row(f'views family-sheet {THOMAS}'),
    Row(f'views register {THOMAS}'),
    Row(f'views descendants {THOMAS}'),
    Row(f'views ahnentafel {JAMES}'),
    Row('views ahnentafel-index'),
    Row('photoindex', exiftool=True),
    Row(f'photoindex find --person {THOMAS}', exiftool=True),
    Row(f'photoindex gallery --person {THOMAS}', exiftool=True),
    Row('photoindex triage', exiftool=True),
    Row('photoindex report', exiftool=True),
    Row('photoindex reconcile', exiftool=True),    # corrects the catalog, not a record
    Row('media dedupe photos'),
    Row(f'media probe {PORTRAIT_PHOTO}', ready=shutil.which('ffprobe')),
    Row(f'packet {THOMAS} --no-photos'),
    Row(f'wikitree {THOMAS}'),
    Row(f'gedcom {THOMAS} --out ../tree.ged'),
    Row('backup --to ../backups'),
    Row('working-copy status'),
    Row('site'),
    Row('site pictures', ready=importlib.util.find_spec('PIL')),
    Row(f'site page {THOMAS}', a_site),
    Row(f'site trace {THOMAS}', a_site),
    Row('site snapshot index.html --out generated/home.png', a_site, ready=find_browser()),
    Row('index.rebuild', args={}),
    Row('site.publish', args={}),
]

NOT_COVERED = {
    'undo': 'takes back, and is taken back with --redo',
    'serve': 'the workbench; each action in it is a change of its own, listed above',
    'install': 'makes a new archive, or puts the tools into one',
    'update-tools': 'changes the tools, not the records',
    'capture --ingest': 'moves files in from the Downloads folder, where undo has no business',
    'capture --host': 'the browser puts what it captured in the inbox, while he does other things',
}


# ── Running a row ─────────────────────────────────────────────────────────────

NOT_KEPT = {'.cache', 'generated', 'out', '.git'}


def tree(archive: Path) -> dict[str, object]:
    """Every folder and file of an archive, with its bytes, but for what is
    made again from the records."""
    out: dict[str, object] = {}
    for here, dirs, files in os.walk(archive):
        rel = Path(here).relative_to(archive).as_posix()
        if rel == '.':
            dirs[:] = [d for d in dirs if d not in NOT_KEPT]
        out[f'{rel}/'] = 'folder'
        for name in files:
            path = Path(here, name)
            writable = bool(path.stat().st_mode & stat.S_IWUSR)
            out[f'{rel}/{name}'] = writable, hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def differences(before: dict, after: dict) -> list[str]:
    return [f'{"changed" if name in before and name in after else "missing" if name in before else "extra"}'
            f' {name}' for name in sorted(before.keys() | after.keys())
            if before.get(name) != after.get(name)]


class Keyboard(io.StringIO):
    """Somebody at the keyboard."""

    def isatty(self) -> bool:
        return True


def run(archive: Path, words: str, answers: str = '', during=None) -> tuple[int, str]:
    """Run one command as he would; returns the exit code and what it said."""
    said = io.StringIO()
    argv = [*shlex.split(words), '--root', str(archive)]
    with (contextlib.redirect_stdout(said), contextlib.redirect_stderr(said),
          contextlib.chdir(archive), mock.patch.object(sys, 'stdin', Keyboard(answers)),
          during(archive) if during else contextlib.nullcontext()):
        try:
            code = fha.main(argv)
        except SystemExit as e:
            code = e.code
    return code or 0, said.getvalue()


def act(archive: Path, action: str, args: dict) -> tuple[int, str]:
    """Do one thing in the workbench; returns its exit code and what it said."""
    if serve.jinja2 is None:
        raise unittest.SkipTest('the workbench needs Jinja')
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        state = serve.ServeState(archive, load_fha_yaml(archive), 0)
        if action == 'upload':
            _status, answer = serve.run_api_upload(state, **args)
        else:
            _status, answer = serve.run_api_run(state, action, args, dry_run=False)
    way = f'\nTo undo: {answer["undo"]}' if answer.get('undo') else ''
    return answer['exit_code'], ' '.join(m['text'] for m in answer['messages']) + said.getvalue() + way


def make_archive(folder: Path, *, obsidian: bool = False) -> Path:
    """A copy of example-archive with its index made."""
    archive = folder / 'archive'
    shutil.copytree(REPO / 'example-archive', archive,
                    ignore=shutil.ignore_patterns(*NOT_KEPT))
    if obsidian:
        with open(archive / 'fha.yaml', 'a', encoding='utf-8', newline='\n') as fh:
            fh.write('\nlinks: obsidian\n')
    code, said = run(archive, 'index')
    if code:
        raise RuntimeError(said)
    return archive


class Changes(unittest.TestCase):
    """The rows of one group, each run and taken back on a copy of the archive:
    a new copy after a row that needed something in it, or that failed."""
    group = ''
    archive: Path | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if not cls.group:
            raise unittest.SkipTest('the shared part of the classes below')
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-')
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.clean = make_archive(cls.folder, obsidian='Obsidian' in cls.group)

    def setUp(self) -> None:
        if self.archive is None:
            type(self).archive = Path(tempfile.mkdtemp(dir=self.folder)) / 'archive'
            shutil.copytree(self.clean, self.archive)

    def do(self, row: Row, words: str) -> tuple[int, str]:
        if row.args is None:
            return run(self.archive, words, ANSWERS, row.during)
        return act(self.archive, words, row.args)

    def skip_if_it_cannot_run(self, row: Row) -> None:
        if not row.ready or row.exiftool and not EXIFTOOL:
            self.skipTest('something it needs is not on this computer')

    def assert_he_hears_how(self, words: str, said: str) -> None:
        """One line says how to take it back, as he has to type it. After lists
        that fha makes there is none: nobody wants only those back."""
        ways = re.findall(r'\bTo (?:undo|put (?:it )?(?:all )?back)\b[^:\n]*: .+', said)
        lists = words.startswith('views ') and not words.startswith('views brackets')
        self.assertEqual(len(ways), 0 if lists else 1, f'fha {words} says: {said}')
        self.assertNotRegex(' '.join(ways), r'(?<![\w`\\/])fha ', f'fha {words}')

    def take_back(self, row: Row) -> None:
        self.skip_if_it_cannot_run(row)
        try:
            words = row.words
            if row.during:
                row.during(self.archive)
            if row.setup:
                words = words.replace('{}', row.setup(self.archive) or '')
            before = tree(self.archive)
            code, said = self.do(row, words)
            after = tree(self.archive)
            self.assertTrue(differences(before, after),
                            f'fha {words} changed nothing (exit code {code}): {said}')
            if row.args is None:
                self.assert_he_hears_how(words, said)
            else:
                self.assertRegex(said, rf'\nTo undo: \S*fha undo {undo._History(self.archive).last()}\Z', row.words)
            again = row.setup is None and row.during is None    # may the next row use this copy?
            for way, wanted in (('undo --yes', before), ('undo --redo --yes', after),
                                *([('undo --yes', before)] if again else [])):
                code, said = run(self.archive, way)
                self.assertEqual(code, 0, f'fha {way}, after fha {words}: {said}')
                self.assertEqual(differences(wanted, tree(self.archive)), [],
                                 f'fha {way}, after fha {words}: {said}')
            if again and (self.archive / '.cache' / 'index.sqlite').exists():
                return
        except BaseException:
            type(self).archive = None
            raise
        shutil.rmtree(self.archive)
        type(self).archive = None

    def leave_alone(self, row: Row) -> None:
        self.skip_if_it_cannot_run(row)
        if row.exiftool and not (self.archive / '.cache' / 'photos.sqlite').exists():
            first('photoindex')(self.archive)
        if row.setup:
            row.setup(self.archive)
        before = tree(self.archive)
        code, said = self.do(row, row.words)
        self.assertTrue(code < 3 and 'usage: ' not in said, f'fha {row.words} did not run: {said}')
        self.assertEqual(differences(before, tree(self.archive)), [], f'fha {row.words}')
        kept = self.archive / '.cache' / 'undo'
        self.assertEqual(list(kept.glob('*.change')), [], f'fha {row.words} changed nothing, but '
                         'something was kept to take back')
        if row.args is not None:
            self.assertNotIn('To undo: ', said)


def _add_groups() -> None:
    """One class for each group of `CHANGES`, one test for each row, and the
    same for `LEAVES_ALONE`."""
    def add(title: str, group: str, doc: str, rows: list[Row], how: str) -> None:
        body = {'group': group, '__doc__': doc, '__module__': __name__}
        for row in rows:
            name = 'test_' + re.sub(r'\W+', '_', row.words).strip('_')[:70]
            assert name not in body, name

            def test(self, row=row):
                getattr(self, how)(row)
            test.__name__ = name
            test.__doc__ = f'`fha {row.words}`' if row.args is None else f'The action {row.words}'
            body[name] = test
        globals()[title] = type(title, (Changes,), body)
    for group, rows in CHANGES.items():
        add('TestUndo' + ''.join(w.title() for w in re.split(r'\W+', group)), group,
            f'Taking back what was done to {group}.', rows, 'take_back')
    add('TestTheOthersLeaveItAlone', 'nothing', 'What only reads leaves the archive as it is.',
        LEAVES_ALONE, 'leave_alone')


_add_groups()


class TestWhatItCosts(unittest.TestCase):
    def test_one_claim_waits_twice_for_the_disk(self):
        """Once for the text that he had, and once for the end of the log. Each
        takes as long as writing the record."""
        folder = tempfile.TemporaryDirectory(prefix='fha-undo-test-')
        self.addCleanup(folder.cleanup)
        archive, sync, waits = make_archive(Path(folder.name)), undo_log._Log.sync, []

        def note(log) -> None:
            waits.append(log.path.suffix)
            sync(log)
        with mock.patch.object(undo_log._Log, 'sync', note), mock.patch.object(
                undo_log, '_HOLD_SECONDS', 10 ** 6):
            code, said = run(archive, f'claim {SUGGESTED} --status accepted')
        self.assertEqual((code, waits), (0, ['.change'] * 2), said)


# The flags of each command that waits for no other one, because it only reads
# (`turns._READS`): with none of these does it write into the archive.
ONLY_READ = {
    'any of them': '-h --help --root --json --text --dry-run --no-wait',
    'backup': '--to --include-assets --allow-incomplete',
    'brief': '--who --place --year --date --kind --page --from-file',
    'calendar': '--week --days --year --birthdays --include-suggested --format',
    'claim list': '--around --limit',
    'compare': '--fact --accepted-only --include-rejected',
    'cooccur': '--threshold',
    'date convert': '--from',
    'date feast': '--church',
    'doctor': '--live',
    'find': '--related --spelling-groups --sounds-like --not-looked-at-since --duplicate-pages --site --date '
            '--kind --limit',
    'gedcom': '--mode --generations --all --include-living --basic --out',
    'gedcom import': '--plan-out --as-new-tree --confirm-matches',
    'helper': '--long',
    'id mint': '-n',
    'index': '--catch-up --changed --source -v --verbose --schedule-help',
    'install': '--repo',
    **dict.fromkeys(('lint', 'check'), '--spec-root --with-exif --timings --format-check --changed'),
    'media dedupe': '--quiet',
    'metrics': '--all --include-suggested',
    'normalize-links': '--quiet --obsidian',
    'packet': '--include-research --include-restricted --include-dna --no-photos --overwrite -o --out',
    'person split': '--as --to --reason --sources --claims --confirm-deceased --photos',
    'photoindex': '--full',
    'photoindex find': '--person --keyword --edtf --files --under --not-under',
    'photoindex gallery': '--person --keyword --edtf --under --not-under --out',
    'photoindex reconcile': '--with-exif',
    'photoindex triage': '--top --under --not-under',
    'places candidates': '--threshold --unsettled --person --all --include-suggested',
    'places lint': '--all',
    'relate': '--all --cm --connections --suggested --max-named',
    'reorganize': '--yes --batch-size --group-threshold --limit',
    'report': '--full --section --live',
    'repositories': '--place --country --year --record --topic --access --limit',
    'set-aside': '--group-of --from-file --alone --reason --despite-tie --undo --list',
    **dict.fromkeys(('site', 'site page', 'site pictures', 'site snapshot', 'site trace'),
                    '--file --show --list --dark --widths --site --reset --standalone --linked --both --full --changed '
                    '--fresh --swap --quiet --status --watch --stop --background --out --page-only'),
    **dict.fromkeys(('views ahnentafel', 'views descendants', 'views register'), '--generations --format'),
    'views ahnentafel-index': '--generations --collaterals',
    'views brackets': '--generations --yes',
    'views family-sheet': '--spouse --format',
    'views tree': '--mode --generations --format --out',
    'wikitree': '--out',
    'xref': '--around --include-suggested',
}


class TestNoCommandIsForgotten(unittest.TestCase):
    """Whoever adds a command, a workbench action or a repair has to say here
    whether it changes the archive, and then `fha undo` is proved for it."""

    WRITES = re.compile(r'--(fix|mint|spawn|format-w|apply|write|regist|realign|ingest|edit|remove|undo)')
    rows = [row for group in CHANGES.values() for row in group]

    @staticmethod
    def commands() -> dict[str, argparse.ArgumentParser]:
        """Every command by its words, such as 'source set-title'."""
        found = {}

        def walk(parser: argparse.ArgumentParser, words: tuple[str, ...]) -> None:
            found[' '.join(words)] = parser
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for word, below in action.choices.items():
                        walk(below, (*words, word))
                elif words == ('site',) and not action.option_strings and action.choices:
                    for word in action.choices:   # `fha site` reads its second word itself
                        found[f'site {word}'] = parser
        walk(fha.build_full_parser(), ())
        found.update(build_commands_doc._extra_parsers())
        del found['']
        return found

    def test_every_command_is_listed(self):
        lines = [f'{row.words} ' for row in self.rows + LEAVES_ALONE if row.args is None]
        self.assertEqual([name for name in self.commands() if name not in NOT_COVERED
                          and not any(line.startswith(f'{name} ') for line in lines)], [],
                         'Give each of these a row in CHANGES if it changes the archive, or in '
                         'LEAVES_ALONE if it does not.')

    def test_every_flag_that_writes_is_used_in_a_row(self):
        """A repair such as `fha lint --fix-ids` is a command of its own."""
        missing = []
        for name, parser in self.commands().items():
            if name in NOT_COVERED or name == 'check':    # the same as `fha lint`
                continue
            used = [row.words.split() for row in self.rows if f'{row.words} '.startswith(f'{name} ')]
            for flag in sorted({flag for action in parser._actions for flag in action.option_strings}):
                only_with_it = turns.writes([*name.split(), flag]) > turns.writes(name.split())
                if ((self.WRITES.match(flag) or only_with_it) and f'{name} {flag}' not in NOT_COVERED
                        and not any(flag in words for words in used)):
                    missing.append(f'{name} {flag}')
        self.assertEqual(missing, [], 'Give each of these a row in CHANGES.')

    def test_every_flag_of_a_command_that_only_reads_is_listed(self):
        """Such a command waits for no other. One that writes with a new flag
        would do that in the middle of another one's work, and one of the two
        edits could be lost."""
        new = [f'{name} {flag}' for name, parser in self.commands().items() if not turns.writes(name.split())
               for action in parser._actions for flag in action.option_strings
               if not turns.writes([*name.split(), flag])
               and flag not in [*ONLY_READ['any of them'].split(), *ONLY_READ.get(name, '').split()]]
        self.assertEqual(new, [], 'Decide for each of these whether it has the command write into the archive. '
                                  'If so, name it in turns._READS and give it a row in CHANGES. If not, list it '
                                  'in ONLY_READ.')

    def test_every_action_in_the_workbench_is_listed(self):
        listed = {row.words for row in self.rows + LEAVES_ALONE if row.args is not None}
        self.assertEqual(sorted(serve.VERBS.keys() - listed), [],
                         'Give each of these a row in CHANGES if it changes the archive, or in '
                         'LEAVES_ALONE if it does not.')

    def test_what_changes_the_archive_waits_its_turn(self):
        """Or two at the same moment could lose an edit (turns.py). A preview
        does not wait."""
        rows = [shlex.split(row.words) for row in self.rows]
        self.assertEqual([words for words in rows if not turns.writes(words)], [])
        self.assertEqual([words for words in rows if turns.writes([*words, '--dry-run'])], [])

    def test_what_only_reads_does_not(self):
        self.assertEqual([row.words for row in LEAVES_ALONE if turns.writes(shlex.split(row.words))],
                         ['stubs'], 'Give each of the others a line in turns._READS.')

    def test_the_helper_holds_nobody_up(self):
        """A round of it can take hours. Each of its chores is a command of its own."""
        words = [*(['helper', word] for word in ('on', 'off', 'status', 'round')),
                 *(['--root', 'D:/Archive', *chore.argv] for chore in helper.CHORES)]
        self.assertEqual([these for these in words if turns.writes(these)], [])

    def test_every_one_says_in_plain_words_what_it_does(self):
        """`fha undo` shows that beside the command, for somebody who does not
        read commands: it is the command's own line of help."""
        ours = re.compile(r'\b(mint|stub|scaffold|frontmatter|tier|registry|cluster|companion|markers|enact|'
                          r'traverse|unsourced|[WE]\d{3})', re.I)
        said = {row.words: undo._in_plain_words(f'fha {row.words}') for row in self.rows if row.args is None}
        self.assertEqual({words: line for words, line in said.items() if not line or ours.search(line)}, {})

    def test_nothing_is_listed_that_is_gone(self):
        commands = self.commands()
        self.assertEqual([name for name in NOT_COVERED if name.split(' --')[0] not in commands], [])
        flags = {name: {flag for action in parser._actions for flag in action.option_strings}
                 for name, parser in commands.items()}
        self.assertEqual([f'{name} {flag}' for name, listed in ONLY_READ.items() if name != 'any of them'
                          for flag in listed.split() if flag not in flags.get(name, ())], [])


if __name__ == '__main__':
    unittest.main()
