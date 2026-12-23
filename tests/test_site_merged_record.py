"""
test_site_merged_record.py - the family site after two records become one
(SPEC §9 "Merged sources", TOOLING §12).

What the owner gets: he joins two records of Thomas Hartley's portrait with
`fha source merge`, and every page still reads as it did. A citation of the
record that went is a number that opens the kept record, a link with words
keeps them, the picture in the written story keeps its place and its caption,
and Thomas's portrait stays. Before, each of these was gone from the site
until he had changed the code by hand everywhere: "there is  in the album".

The archive is a copy of example-archive with a second record of the portrait.

Run: py -3.14 -m pytest tests/test_site_merged_record.py -q
"""

from __future__ import annotations

import re
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import source  # noqa: E402
from _lib import EXIT_CLEAN  # noqa: E402
from test_site_changed import (  # noqa: E402
    PORTRAIT, _ArchiveCase, _quiet, site, write_photo_catalog,
)

THOMAS = 'p-de957bcda1'
THOMAS_FILE = ('people/040 Thomas Edward Hartley [Calvin + Ethel + Frances]/'
               f'hartley__thomas_edward_{THOMAS}.md')
STORY = 'stories/how-the-hartleys-came-to-fairview.html'
STORY_FILE = 'notes/narratives/how-the-hartleys-came-to-fairview.md'


class MergedRecordTests(_ArchiveCase):
    """The studio's record of the portrait is folded into the album card's."""

    photos = True
    KEPT, GONE = 's-7b3k9m2q4t', 's-a4pr5tpsmt'
    PICTURE = 'photos/thomas-hartley-portrait.jpg'

    def prepare_archive(self) -> None:
        self.write(f'sources/photos/thomas-hartley-cabinet-card_{self.KEPT}.md', (
            f'---\nid: {self.KEPT}\naliases: [{self.KEPT}]\ntitle: Cabinet card of Thomas Edward Hartley\n'
            f'source_type: photo\npeople:\n  - "[[{THOMAS}|Thomas Edward Hartley]]"\n'
            f'files:\n  - file: {self.PICTURE}\n---\n\n## Notes\nFrom the album Frances kept.\n'))
        self.edit(THOMAS_FILE, 'profile_photo: thomas-hartley-portrait.jpg', f'profile_photo: {self.GONE}')
        self.edit(THOMAS_FILE, 'He married [[p-cd795c61e0|Margaret A. Cole]]', (
            f'He sat for a portrait about 1895 [[{self.GONE}]], and there is [[{self.GONE}|a card of it]] '
            'in the album. He married [[p-cd795c61e0|Margaret A. Cole]]'))
        self.edit(STORY_FILE, 'sources:\n', f'sources:\n  - "[[{self.GONE}]]"\n')

    def merge(self) -> None:
        with mock.patch.object(source, '_merge_read_keywords', lambda path: [f'SOURCE: {self.GONE}']), \
                mock.patch.object(source, '_merge_write_keywords', lambda path, **change: None):
            code = _quiet(source._standalone_main, ['merge', self.KEPT, self.GONE, '--root', str(self.root)])
        self.assertEqual(code, EXIT_CLEAN)
        self.assertFalse((self.root / PORTRAIT).exists())

    def scan(self) -> None:
        """`fha photoindex`, which reads the code the merge put into the photo."""
        write_photo_catalog(self.root)
        conn = sqlite3.connect(self.root / '.cache' / 'photos.sqlite')
        with conn:
            conn.execute('UPDATE photos SET source_id = ?, group_id = ? WHERE source_id = ?',
                         (self.KEPT, f'SOURCE:{self.KEPT}', self.GONE))
            conn.execute('UPDATE photo_groups SET group_id = ? WHERE group_id = ?',
                         (f'SOURCE:{self.KEPT}', f'SOURCE:{self.GONE}'))
        conn.close()

    def quick(self) -> None:
        result = _quiet(site.run_site, self.root, self.out, changed=True)
        self.assertEqual(result['status'], 'ok', result['messages'])
        self.assertNotIn('matched no publishable photo', '\n'.join(result['messages']))
        self.assert_matches_full()

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding='utf-8')

    def reads(self) -> dict[str, str]:
        """What his page and the story show where they name the record: the
        sentence with its links, the picture with its caption, his portrait,
        and the record in the story's own list."""
        his, story = self.page(f'persons/{THOMAS}.html'), self.page(STORY)
        portrait = re.search(r'<img[^>]*src="\.\./(media/profiles/[^"]+)"', his)
        figure = re.search(r'<figure class="embed">.*?</figure>', story, re.S)
        return {
            'sentence': re.search(r'He sat for a portrait.*?in the album\.', his, re.S).group(),
            'portrait': portrait.group(1) if portrait else '',
            'picture': ' '.join(re.findall(r'src="[^"]+"|<figcaption>.*?</figcaption>', figure.group(), re.S))
            if figure else '',
            'listed': ' '.join(sorted(set(re.findall(rf'sources/({self.KEPT}|{self.GONE})\.html', story)))),
        }

    def test_every_page_reads_as_it_did_and_opens_the_record_that_was_kept(self) -> None:
        before = self.reads()
        self.assertIn(f'sources/{self.GONE}.html">a card of it</a>', before['sentence'])
        self.assertIn('Thomas Edward Hartley, about 1895</figcaption>', before['picture'])
        self.assertEqual(before['listed'], self.GONE)
        self.assertTrue(before['portrait'])
        self.merge()
        after = {k: v.replace(self.GONE, self.KEPT).replace(
            'Studio portrait of Thomas Edward Hartley, circa 1895', 'Cabinet card of Thomas Edward Hartley')
            for k, v in before.items()}
        self.quick()                    # right after it, the photo catalog out of date
        self.assertEqual(self.reads(), after)
        self.scan()
        self.quick()
        self.assertEqual(self.reads(), after)


if __name__ == '__main__':
    unittest.main()
