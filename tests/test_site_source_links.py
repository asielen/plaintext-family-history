"""
test_site_source_links.py - where a record is online, and the day it was seen there.

A web page changes and disappears, so a relative reading a fact taken from one
needs the link and the date of the version it came from. A source page lists
the record's `external_links:` (SPEC §14) with the day each was captured, and
for an Internet Archive address the day the Archive saved it too (TOOLING §12,
"Source"). What a shared copy may link follows SPEC §21: nothing of a withheld
record, and no page another site has about a living person.
"""

import contextlib
import datetime
import html
import io
import re
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod                     # noqa: E402
import test_site_recordings as tr             # noqa: E402
import person as person_mod                   # noqa: E402
from _lib import external_profile_links, load_fha_yaml, site_person_ids  # noqa: E402
from site_equivalence import assert_site_matches_full_build  # noqa: E402

site = tr.site
SID = tr.SID
ARCHIVED = 'https://web.archive.org/web/20131210084419/http://example.org/hartley/page14.html'
PAGE = 'https://www.example.org/hartley'
PROFILE = 'https://www.wikitree.com/wiki/Hartley-6084'
RESTRICTIONS = ('restricted: true', 'restricted: by-request', 'restricted: dna',
                'rights:\n  publication_ok: false')


def shown(page: str) -> list[tuple[str, str, str]]:
    """(address, the link's words, the whole line) of each web link."""
    out = []
    for line in re.findall(r'<span class="web-link">(.*?)</span>', page, re.S):
        href, words = re.search(r'<a href="([^"]*)"[^>]*>(.*?)</a>', line).groups()
        out.append((html.unescape(href), words, html.unescape(re.sub(r'<[^>]+>', '', line))))
    return out


def copied(page: str) -> str:
    return html.unescape(re.search(r'data-cite-text="([^"]*)"', page).group(1))


class _Links(tr._Base):
    def record(self, links: str, citation: str = '', extra: str = '', sid=SID) -> None:
        """A web page saved as a record; `links` is its `external_links:` YAML."""
        self.source(sid, files=[], speakers=None, recording_ok=None, source_type='website',
                    extra='\n'.join(x for x in (extra, links and 'external_links:\n' + links) if x),
                    claims=[{'id': f'c-{sid[2:10]}01', 'persons': [tr.GRANDPA]}])
        if citation:
            path, = self.root.glob(f'sources/**/*{sid}.md')
            text = path.read_text(encoding='utf-8')
            path.write_text(re.sub(r'(?m)^citation: .*$', lambda _m: f"citation: '{citation}'", text),
                            encoding='utf-8')

    def quick(self, linked=False):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            res = site.run_site(self.root, self.out, linked=linked, changed=True)
        self.assertEqual(res['status'], 'ok', res['messages'])
        return res


class OnThePageTests(_Links):
    def test_one_link_with_its_date(self):
        self.record(f'  - url: {PAGE}\n    accessed: 2026-06-10', extra='created: 2025-01-02')
        for linked in (False, True):
            self.build(linked=linked)
            self.assertEqual(shown(self.page()),
                             [(PAGE, 'example.org', 'example.org, captured 10 June 2026')])

    def test_a_link_without_a_date_shows_alone_and_never_the_filing_day(self):
        self.record(f'  - url: {PAGE}', extra='created: 2025-01-02')
        self.build()
        self.assertEqual(shown(self.page()), [(PAGE, 'example.org', 'example.org')])
        self.assertNotIn('2 January 2025', self.page())
        self.assertEqual(copied(self.page()), 'Walter Hartley, interviewed 1998.')

    def test_several_links_each_with_its_own_date_and_a_bare_address(self):
        self.record(f'  - url: {ARCHIVED}\n    accessed: 2026-06-10\n'
                    '  - url: https://www.findagrave.com/memorial/900000001\n    accessed: 2025-05\n'
                    '  - https://example.net/a?b=1&c="2"\n'
                    '  - https://example.net/a?b=1&c=2')
        self.build()
        self.assertEqual([line for _u, _w, line in shown(self.page())], [
            'Internet Archive copy saved 10 December 2013, captured 10 June 2026',
            'findagrave.com, captured May 2025', 'example.net'])
        self.assertEqual(shown(self.page())[0][:2], (ARCHIVED, 'Internet Archive copy'))
        self.assertIn('href="https://example.net/a?b=1&amp;c=2"', self.page())

    def test_one_bare_address_as_the_whole_field(self):
        self.record('')
        path, = self.root.glob(f'sources/**/*{SID}.md')
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('files:\n', f'external_links: {PAGE}\nfiles:\n', 1), encoding='utf-8')
        self.build()
        self.assertEqual([x[0] for x in shown(self.page())], [PAGE])

    def test_it_stands_apart_from_the_records_own_date(self):
        self.record(f'  - url: {PAGE}\n    accessed: 2026-06-10', extra='source_date: 1880-11')
        self.build()
        rows = dict(re.findall(r'<dt>(?:<svg.*?</svg>)?([^<]+)</dt><dd>(.*?)</dd>', self.page(), re.S))
        self.assertIn('November 1880', rows['Date'])
        self.assertNotIn('2026', rows['Date'])
        self.assertIn('captured 10 June 2026', rows['Online'])

    def test_a_record_with_no_link_has_no_row(self):
        self.record('')
        self.build()
        self.assertNotIn('>Online</dt>', self.page())


class ReadingTests(unittest.TestCase):
    """The reader of `external_links:` and the citation it completes."""

    @staticmethod
    def lines(*links) -> list[str]:
        return [x['name'] + x['said'] for x in site._web_links({'external_links': list(links)})]

    @staticmethod
    def cited(citation, *links) -> str:
        return site._citation_with_capture(citation, site._web_links({'external_links': list(links)}))

    def test_the_archives_day_with_a_suffix_and_without_a_real_one(self):
        def line(stamp):
            return self.lines(f'https://web.archive.org/web/{stamp}/http://example.org/')[0]
        for stamp in ('20131210084419', '20131210084419if_', '20131210084419id_'):
            self.assertEqual(line(stamp), 'Internet Archive copy saved 10 December 2013')
        for stamp in ('2013', '20131210', '20131310084419', '20130230084419', '00011210084419',
                      '20131210084419*', '*'):
            self.assertEqual(line(stamp), 'Internet Archive copy', stamp)

    def test_what_is_no_web_address_is_never_a_link(self):
        for bad in ('javascript:alert(1)', 'JavaScript://example.org/%0aalert(1)', 'data:text/html,x',
                    'file:///C:/letter.pdf', 'ftp://example.org/x', '//example.org', 'example.org/page',
                    'https://', 'https://[bad', 'https://example.org:x/', 'https://exa mple.org',
                    'https://example.org/\nx', 'https://good.org\\@bad.org/', '', None, 7, ['x'],
                    {'accessed': '2026-06-10'}, {'url': {'a': 1}}):
            self.assertEqual(self.lines(bad), [], bad)
        self.assertEqual(site._web_links({'external_links': 5}), [])
        self.assertEqual(self.lines('HTTPS://Example.ORG/Page'), ['example.org'])

    def test_a_date_as_yaml_reads_it_and_one_with_a_time(self):
        for when in (datetime.date(2026, 6, 10), datetime.datetime(2026, 6, 10, 9, 30),
                     '2026-06-10T09:30'):
            self.assertEqual(self.lines({'url': PAGE, 'accessed': when}),
                             ['example.org, captured 10 June 2026'])
        for nothing in (None, '', 'unknown', True, ['x']):
            self.assertEqual(self.lines({'url': PAGE, 'accessed': nothing}), ['example.org'])

    def test_one_address_written_twice_is_one_line(self):
        self.assertEqual(self.lines(PAGE, {'url': PAGE, 'accessed': '2026-06-10'}, PAGE),
                         ['example.org, captured 10 June 2026'])

    def test_the_citation_gains_the_date_once(self):
        link = {'url': PAGE, 'accessed': '2026-06-10'}
        self.assertEqual(self.cited('Hartley family page.', link),
                         'Hartley family page. Accessed 10 June 2026.')
        self.assertEqual(self.cited('Hartley family page', link),
                         'Hartley family page (accessed 10 June 2026).')
        for said in ('Hartley page (https://example.org : accessed 10 June 2026).',
                     'Hartley page, June 10, 2026.', 'Hartley page, 10 Jun 2026.',
                     'Hartley page [2026-06-10].', 'Hartley page, viewed 3 May 2020.',
                     'Hartley page (accessed 6/10/2026).'):
            self.assertEqual(self.cited(said, link), said)
        # Neither a day that only looks alike nor a wartime "captured".
        for said in ('Hartley page, 110 June 2026.', 'Letter of a soldier captured 1945.',
                     'Death certificate. FamilySearch (accessed via familysearch.org).',
                     # A date in the address is the page's own, not the day it was read.
                     'Hartley page. Retrieved from https://example.org/2020/06/10/history.',
                     'Hartley page. Retrieved from example.org/2020/06/10/history.',
                     'Hartley page, https://example.org/2026-06-10/history.'):
            self.assertEqual(self.cited(said, link), said + ' Accessed 10 June 2026.')
        said = 'Hartley page. Retrieved from https://example.org/1999/history on 3 May 2020.'
        self.assertEqual(self.cited(said, link), said)
        self.assertEqual(self.cited('', link), '')
        self.assertEqual(self.cited('Hartley page.', PAGE), 'Hartley page.')

    def test_different_days_each_name_their_website(self):
        links = ({'url': PAGE, 'accessed': '2026-06-10'}, {'url': ARCHIVED, 'accessed': '2025-05-03'})
        self.assertEqual(
            self.cited('Hartley page.', *links),
            'Hartley page. Accessed 10 June 2026 at example.org and 3 May 2025 at the Internet Archive.')
        self.assertEqual(self.cited('Hartley page, 10 June 2026.', *links),
                         'Hartley page, 10 June 2026. Accessed 3 May 2025 at the Internet Archive.')


class SharedCopyTests(_Links):
    LINK = f'  - url: {PAGE}\n    accessed: 2026-06-10'

    def test_a_withheld_record_shows_nothing_in_the_shared_copy(self):
        for marker in RESTRICTIONS:
            with self.subTest(marker):
                self.record(self.LINK, extra=marker)
                self.build()
                self.assertNotIn('example.org/hartley', self.all_output())
                self.assertNotIn('10 June 2026', self.all_output())

    def test_a_living_persons_page_is_linked_on_the_preview_alone(self):
        self.person(tr.LIVE, 'Carol Hartley', living='true',
                    extra='external_ids:\n  wikitree: hartley-6084\n  ancestry: "192837465"\n')
        tree = 'https://www.ancestry.com/family-tree/person/tree/111/person/192837465/facts'
        self.record(f'  - url: {PROFILE}\n    accessed: 2026-06-10\n  - {tree}\n  - {PAGE}')
        self.build(linked=True)
        self.assertEqual([x[0] for x in shown(self.page())], [PROFILE, tree, PAGE])
        self.build(out=self.root / 'shared')
        page = (self.root / 'shared/sources' / f'{SID}.html').read_text(encoding='utf-8')
        self.assertEqual([x[0] for x in shown(page)], [PAGE])
        self.assertNotIn('10 June 2026', page)

    def test_a_living_persons_second_page_is_not_linked_either(self):
        # Someone made two WikiTree profiles for her; the record links the other one.
        self.person(tr.LIVE, 'Carol Hartley', living='true',
                    extra='external_ids:\n  wikitree: Hartley-7001\n'
                          'external_duplicates:\n  WikiTree:\n    - {id: hartley-6084}\n')
        self.record(f'  - {PROFILE}\n  - {PAGE}')
        self.build(linked=True)
        self.assertEqual([x[0] for x in shown(self.page())], [PROFILE, PAGE])
        self.build(out=self.root / 'shared')
        page = (self.root / 'shared/sources' / f'{SID}.html').read_text(encoding='utf-8')
        self.assertEqual([x[0] for x in shown(page)], [PAGE])

    def test_a_living_persons_page_is_known_however_its_address_is_written(self):
        # A browser copies an accented letter or a space as %-codes.
        wiki = 'https://www.wikitree.com/wiki/'
        for ext_id, written in (('M\u00fcller-1', ('M\u00fcller-1', 'M%C3%BCller-1', 'm%c3%bcller-1',
                                                 'Mu\u0308ller-1', 'Profile%3AM%C3%BCller-1')),
                                ('\u00d6stman-3', ('\u00d6stman-3', '%C3%96stman-3')),
                                ('M%C3%BCller-1', ('M\u00fcller-1',)),
                                (f'{wiki}Hartley-6084', ('Hartley-6084',)),
                                ('Van Dyke-12', ('Van_Dyke-12', 'Van%20Dyke-12'))):
            self.person(tr.LIVE, 'Carol Hartley', living='true',
                        extra=f'external_ids:\n  wikitree: "{ext_id}"\n')
            self.record('\n'.join(f'  - "{wiki}{w}"' for w in written) + f'\n  - {PAGE}')
            self.build()
            self.assertEqual([x[0] for x in shown(self.page())], [PAGE], ext_id)

    def test_a_deceased_persons_page_is_linked(self):
        self.person(tr.GRANDPA, 'Walter Hartley', extra='external_ids:\n  wikitree: Hartley-6084\n')
        self.record(f'  - {PROFILE}')
        self.build()
        self.assertEqual([x[0] for x in shown(self.page())], [PROFILE])

    def test_an_id_that_begins_with_an_accented_letter_is_used_everywhere(self):
        # What capture notes from the page, the person's page links and a command takes.
        page = 'https://www.wikitree.com/wiki/%C3%96stman-3'
        ids = site_person_ids([page])
        self.assertEqual(ids, {'wikitree': '\u00d6stman-3'})
        self.assertEqual([x['site'] for x in external_profile_links(ids)], ['wikitree'])
        self.assertTrue(person_mod._EXTERNAL_ID_SHAPES['wikitree'][0].match(ids['wikitree']))


class BuildsAgreeTests(_Links):
    def test_a_quick_build_after_an_edit_equals_a_full_one(self):
        self.record('')
        for linked in (False, True):
            self.build(linked=linked)
            for links, count in ((f'  - url: {PAGE}\n    accessed: 2026-06-10', 1),
                                 (f'  - url: {PAGE}\n    accessed: 2026-06-11\n  - {ARCHIVED}', 2), ('', 0)):
                self.record(links)
                self.quick(linked)
                self.assertEqual(len(shown(self.page())), count)
                assert_site_matches_full_build(self, site, self.root, self.out, linked=linked)

    def test_a_link_leaves_when_it_turns_out_to_be_a_living_persons_page(self):
        # Nothing in the record itself names her or changes.
        self.person(tr.LIVE, 'Carol Hartley', living='true')
        self.record(f'  - {PROFILE}')
        self.build()
        self.assertEqual(len(shown(self.page())), 1)
        for field in ('external_ids:\n  wikitree: Hartley-6084\n',
                      'external_duplicates:\n  wikitree:\n    - {id: Hartley-6084}\n'):
            with self.subTest(field):
                self.person(tr.LIVE, 'Carol Hartley', living='true', extra=field)
                self.quick()
                self.assertEqual(shown(self.page()), [])
                assert_site_matches_full_build(self, site, self.root, self.out)
                self.person(tr.LIVE, 'Carol Hartley', living='true')
                self.quick()
                self.assertEqual(len(shown(self.page())), 1)

    def test_setting_a_living_person_aside_never_brings_the_link_back(self):
        for field in ('external_ids:\n  wikitree: Hartley-6084\n',
                      'external_duplicates:\n  wikitree:\n    - {id: Hartley-6084}\n'):
            for living, count in (('true', 0), ('false', 1)):
                with self.subTest(field=field, living=living):
                    self.person(tr.LIVE, 'Carol Hartley', living=living, extra=field)
                    self.record(f'  - {PROFILE}')
                    self.build()
                    self.assertEqual(len(shown(self.page())), count)
                    was, = self.root.glob(f'people/**/*{tr.LIVE}.md')
                    folder = self.root / 'set-aside' / '2026-06-10_carol'
                    aside = folder / was.relative_to(self.root)
                    aside.parent.mkdir(parents=True)
                    was.rename(aside)
                    (folder / 'MANIFEST.md').write_text(
                        '```yaml\ndate: 2026-06-10\nrecords:\n'
                        f'  - {{id: {tr.LIVE}, path: {aside.relative_to(folder).as_posix()}}}\n'
                        'photos_held: []\n```\n', encoding='utf-8')
                    for again in (self.quick, self.build):
                        again()
                        self.assertEqual(len(shown(self.page())), count)
                    shutil.rmtree(folder)

    def test_both_sites_built_together_are_each_as_built_alone(self):
        self.person(tr.LIVE, 'Carol Hartley', living='true', extra='external_ids:\n  wikitree: Hartley-6084\n')
        self.record(f'  - url: {PROFILE}\n    accessed: 2026-06-10\n  - {PAGE}')
        self.record(f'  - url: {ARCHIVED}\n    accessed: 2026-06-10', sid=tr.SID2)
        folders = [self.root / 'generated' / n for n in ('site', 'site-linked')]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, load_fha_yaml(self.root))
            site.run_both(self.root, *folders)
        counts = [len(shown((f / 'sources' / f'{SID}.html').read_text(encoding='utf-8'))) for f in folders]
        self.assertEqual(counts, [1, 2])
        for folder, linked in zip(folders, (False, True)):
            assert_site_matches_full_build(self, site, self.root, folder, linked=linked)


if __name__ == '__main__':
    unittest.main()
