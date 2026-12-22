"""test_site_no_root_line.py - the site says how someone is related to the
home person only when a reader asks (SPEC §21; TOOLING §12, "Person").

The owner does not want "Thomas Edward Hartley's grandson" under every name:
on person pages, in the People list, on born/ and surname pages, in search,
on tag, photo, source and event rows and on the home page. The answer lives
on the relationship page, given once a reader chooses two people. A direct-
line ancestor's family-tree number stays.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

_spec = importlib.util.spec_from_file_location('fha_site_no_root_line', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_no_root_line'] = site
_spec.loader.exec_module(site)

import example_site  # noqa: E402

THOMAS = 'p-de957bcda1'
CALEB = 'p-075114a0f8'          # Thomas's father: ancestor no. 2
# A relationship to Thomas Edward Hartley, the example's home person, as the
# old line worded it, in plain text or HTML.
ROOT_WORDS = re.compile(
    r"Hartley(?:'|’|&#39;|&#x27;|&rsquo;|\\u0027|\\u2019)s "
    r"(?:\d+(?:st|nd|rd|th) )?(?:great-)*(?:grand)?"
    r"(?:son|daughter|father|mother|child|brother|sister|wife|husband|cousin|niece|nephew"
    r"|uncle|aunt|half-brother|half-sister|stepson|stepdaughter|stepfather|stepmother)"
    r"|\bYour (?:\d+(?:st|nd|rd|th) )?(?:great-)*(?:grand)?"
    r"(?:son|daughter|father|mother|brother|sister|wife|husband|cousin)"
    r"|The home person of this site")
# The relationship page is where the answer is given.
ASKED = {'related.html', 'related-data.js'}


class _Pages:

    out: Path

    def carrying_root_words(self) -> list[str]:
        hits = []
        for f in sorted(self.out.rglob('*')):
            if f.suffix not in ('.html', '.js', '.json') or f.name in ASKED or f.parent.name == 'vendor':
                continue
            m = ROOT_WORDS.search(f.read_text(encoding='utf-8', errors='replace'))
            if m:
                hits.append(f'{f.relative_to(self.out).as_posix()}: {m.group(0)}')
        return hits


class SharedSiteTests(_Pages, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.out = example_site.example_site(site)[0]

    def test_no_page_list_or_search_entry_says_how_someone_is_related_to_the_home_person(self):
        self.assertEqual(self.carrying_root_words(), [])
        thomas = (self.out / 'persons' / f'{THOMAS}.html').read_text(encoding='utf-8')
        self.assertNotIn('See how', thomas)
        home = (self.out / 'index.html').read_text(encoding='utf-8')
        self.assertNotRegex(home, r"(?i)(every|most) (person['’]s|people['’]s) pages? says?")

    def test_a_direct_line_ancestor_keeps_the_family_tree_number(self):
        caleb = (self.out / 'persons' / f'{CALEB}.html').read_text(encoding='utf-8')
        line = re.search(r'<p class="kin-line">(.*?)</p>', caleb, re.S)
        self.assertIsNotNone(line)
        self.assertIn('ancestor no. 2', line.group(1))
        self.assertNotIn("'s", re.sub(r'<[^>]+>', '', line.group(1)))

    def test_the_relationship_page_still_answers_when_asked(self):
        related = (self.out / 'related.html').read_text(encoding='utf-8')
        self.assertIn('How are two people related?', related)
        data = (self.out / 'data' / 'related-data.js').read_text(encoding='utf-8')
        self.assertIn(THOMAS, data)
        # Its no-script list of the home person's nearest relatives is the
        # page's own answer, so the words stay there.
        self.assertRegex(related, ROOT_WORDS)


class LinkedPreviewTests(_Pages, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls._tmp.name) / 'preview'
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            site.run_site(example_site._archive(), cls.out, linked=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_owners_preview_does_not_say_it_either(self):
        self.assertEqual(self.carrying_root_words(), [])


if __name__ == '__main__':
    unittest.main()
