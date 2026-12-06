"""
test_site_build_caches.py: the shared family site reads each private thing
once a build, and never carries one build's answer into the next (#679).

What a relative sees: the shared site withholds exactly what it withheld
before the build got faster. A cousin who asks on Monday to be left out is
gone from the site the owner rebuilds that afternoon, even when the tools are
still running from the morning's build (the workbench keeps them open).

`fha site` used to read every record file for its private markers five times
a build. It now reads the shared export reader's answer (`export_privacy`)
once a build and keeps it on that build's builder, so a second build, a
linked preview or another archive always reads afresh.

Builds a synthetic .cache/index.sqlite the way tests/test_site_search.py does.
"""

import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base   # noqa: E402  (its fixture helpers)

site = base.site
MARGARET, THOMAS = base.MARGARET, base.THOMAS
PAPER = 's-cccccccccc'


class _Caches(base._Base):
    def seed(self):
        self.config('site:\n  whats_new: true\n')
        self.person(MARGARET, 'Margaret Cole')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M')
        self.source('s-aaaaaaaaaa', 'Parish register', date='1866')
        self.birth('c-aaaaaaaaaa', 's-aaaaaaaaaa', MARGARET, '1840')
        self.birth('c-bbbbbbbbbb', 's-aaaaaaaaaa', THOMAS, '1838')
        self.source(PAPER, 'Hartley farm sold', source_type='newspaper', date='1901')
        self.claim('c-cccccccccc', PAPER, 'residence', '1901', [THOMAS])

    def restrict_thomas(self):
        """Thomas asks to be left out: his record says so; the index, which
        carries no person-level marker, is unchanged."""
        path = next((self.root / 'people').glob(f'*_{THOMAS}.md'))
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('living: false\n', 'living: false\nrestricted: by-request\n'),
                        encoding='utf-8')

    def counted(self, **kw):
        """Build, and count how often the shared export reader was asked."""
        with unittest.mock.patch.object(site, 'export_privacy',
                                        wraps=site.export_privacy) as spy:
            result = self.build(**kw)
        self.assertTrue(result.ok, result.data.get('messages'))
        return spy.call_count


class ReadOncePerBuildTests(_Caches):
    def test_a_shared_build_reads_the_private_markers_once(self):
        # The search file, the surname pages, What's new and the newspaper
        # list all ask; one read answers them all.
        self.seed()
        self.assertEqual(self.counted(), 1)
        self.assertIsNotNone(self.person_entry('Thomas Edward Hartley'))

    def test_a_linked_preview_does_not_read_them(self):
        self.seed()
        self.assertEqual(self.counted(linked=True), 0)

    def test_each_build_reads_afresh(self):
        self.seed()
        self.assertEqual(self.counted(), 1)
        self.assertEqual(self.counted(linked=True), 0)
        self.assertEqual(self.counted(), 1)


class NoAnswerCarriedOverTests(_Caches):
    def test_a_request_made_between_two_builds_is_honoured(self):
        # Same process, same index: the second shared build must see the
        # marker written after the first one.
        self.seed()
        self.build()
        self.assertIsNotNone(self.person_entry('Thomas Edward Hartley'))
        self.restrict_thomas()
        self.build()
        self.assertIsNone(self.person_entry('Thomas Edward Hartley'))
        self.assertNotIn('Hartley', self.data_text())
        self.assertNotIn('Thomas Edward Hartley',
                         (self.out / 'index.html').read_text(encoding='utf-8'))

    def test_a_linked_preview_between_them_changes_nothing(self):
        self.seed()
        self.build()
        self.build(linked=True, out=self.root / 'linked')
        self.restrict_thomas()
        self.build()
        self.assertIsNone(self.person_entry('Thomas Edward Hartley'))


class NewspaperListTests(_Caches):
    def test_each_page_gets_its_own_copy_of_the_list(self):
        # Built once per folder; a page that changed its copy must not change
        # what the next page is given.
        self.seed()
        self.conn.commit()
        builder = site._SiteBuilder(self.conn, self.root, site.load_fha_yaml(self.root),
                                    self.out, linked=False)
        builder.prepare()
        page_dir = self.out / 'persons'
        first = builder._newspaper_stories(page_dir)
        self.assertEqual([a['sid'] for a in first], [PAPER])
        first[0]['title'] = 'changed'
        first.clear()
        again = builder._newspaper_stories(page_dir)
        self.assertEqual([a['sid'] for a in again], [PAPER])
        self.assertEqual(again[0]['title'], 'Hartley farm sold')
        self.assertNotEqual(builder._newspaper_stories(self.out)[0]['href'], again[0]['href'])


class NameShortcutTests(unittest.TestCase):
    """The name shortcut never skips the full withheld-file test for a name
    Windows may resolve to another file's name."""

    def _may(self, name):
        site_mod = base.site   # tools/site.py, loaded by test_site_search
        fake = unittest.mock.Mock()
        fake._withheld_file_names.return_value = {'secret-letter.jpg'}
        disk = unittest.mock.Mock()
        disk.name = name
        disk.is_symlink.return_value = False
        return site_mod._SiteBuilder._may_name_withheld_file(fake, disk)

    def test_a_stream_suffix_takes_the_full_test(self):
        # `secret-letter.jpg::$DATA` opens the same file on Windows.
        self.assertTrue(self._may('secret-letter.jpg::$DATA'))

    def test_an_unrelated_plain_name_skips_it(self):
        self.assertFalse(self._may('public-photo.jpg'))


if __name__ == '__main__':
    unittest.main()
