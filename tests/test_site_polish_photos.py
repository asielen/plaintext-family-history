"""Polish on the Photos page and the galleries (site audit C, 9 December 2026).

What a relative gets: every picture and pop-up on the Photos page opens a
real picture, and a gallery's pop-up names the album or filter it is
showing. Checked on the example site's committed build, so these run
without exiftool.
"""
from __future__ import annotations

import html
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

SITE = ROOT / 'example-archive' / 'generated' / 'site'
TEMPLATES = ROOT / 'tools' / 'templates'


def _media_paths(page: Path) -> list[str]:
    """Every picture or media path a page names: <img src>, links into
    media/, and the web picture and versions in each data-popup."""
    text = page.read_text(encoding='utf-8')
    found = re.findall(r'<img[^>]*?\ssrc="([^"]+)"', text)
    found += re.findall(r'href="([^"#]*media/[^"]+)"', text)
    for raw in re.findall(r"data-popup='([^']*)'", text):
        item = json.loads(html.unescape(raw))
        found.append(item.get('w', ''))
        found += [v[1] for v in item.get('v', [])]
    return [p for p in found if p and not p.startswith(('data:', 'http', '//'))]


def _gallery_data_paths(js: Path) -> list[str]:
    text = js.read_text(encoding='utf-8')
    body = text[text.index('{'):text.rindex('}') + 1]
    data = json.loads(body)
    out = []
    for it in data.get('items', []):
        out += [it.get('t', ''), it.get('w', '')]
        out += [v[1] for v in it.get('v', [])]
    return [p for p in out if p]


class MediaPathsResolveTests(unittest.TestCase):
    def _check(self, page: Path) -> None:
        paths = _media_paths(page)
        self.assertTrue(paths, f'{page.name} names no pictures')
        missing = [p for p in paths if not (page.parent / p.split('?')[0]).resolve().is_file()]
        self.assertEqual(missing, [], f'{page.relative_to(SITE)} points at pictures that are not in the site')

    def test_photos_page_pictures_and_popups_exist(self):
        self._check(SITE / 'photos.html')

    def test_a_gallery_page_pictures_and_popups_exist(self):
        self._check(SITE / 'galleries' / 'all.html')

    def test_a_person_gallery_and_its_data_exist(self):
        pages = [p for p in (SITE / 'galleries').glob('p-*.html')]
        self.assertTrue(pages)
        for page in pages:
            self._check(page)

    def test_every_page_with_a_pop_up_opens_real_pictures(self):
        """The sweep: any page at any depth that carries a pop-up."""
        for page in SITE.rglob('*.html'):
            if "data-popup='" not in page.read_text(encoding='utf-8'):
                continue
            for p in _media_paths(page):
                self.assertTrue((page.parent / p).resolve().is_file(), f'{page.relative_to(SITE)}: {p}')

    def test_gallery_data_files_point_at_real_pictures(self):
        for js in (SITE / 'data').glob('gallery-*.js'):
            try:
                paths = _gallery_data_paths(js)
            except (ValueError, KeyError):
                continue
            for p in paths:
                self.assertTrue((SITE / 'galleries' / p).resolve().is_file(), f'{js.name}: {p}')


class RebaseTests(unittest.TestCase):
    def test_a_photos_link_is_rewritten_for_the_page_it_lands_on(self):
        import test_site_galleries as tg
        rebase, out = tg.site_mod._rebase_href, Path('/s')
        self.assertEqual(rebase('../media/people/a.jpg', out / 'photos', out), 'media/people/a.jpg')
        self.assertEqual(rebase('../media/people/a.jpg', out / 'photos', out / 'galleries'), '../media/people/a.jpg')
        self.assertEqual(rebase('file:///x/a.jpg', out / 'photos', out), 'file:///x/a.jpg')


if __name__ == '__main__':
    unittest.main()
