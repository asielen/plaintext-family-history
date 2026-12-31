"""A captured page names the website it came from (TOOLING_INGESTION §2.1).

Run: py -3.14 -m pytest tests/test_capture_repository_name.py -q
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import _lib
import capture
from _lib import EXIT_CLEAN, load_fha_yaml, read_record

PAGE = '<html><head><title>Hartley births</title></head><body><p>Index.</p></body></html>'
GENETEKA = 'https://geneteka.genealodzy.pl/index.php?op=gt'


class NameForUrlTests(unittest.TestCase):
    def name(self, url):
        return _lib.repository_name_for_url(url)

    def test_known_host(self):
        self.assertEqual(self.name(GENETEKA), 'Geneteka')

    def test_www_is_ignored_both_ways(self):
        self.assertEqual(self.name('https://www.geneteka.genealodzy.pl/x'), 'Geneteka')
        self.assertEqual(self.name('https://myheritage.com/record'), 'MyHeritage')
        self.assertEqual(self.name('HTTPS://WWW.MyHeritage.com:443/record'), 'MyHeritage')

    def test_unknown_host_and_other_subdomain_have_no_name(self):
        for url in ('https://example.org/a', 'https://blog.geneteka.genealodzy.pl/a',
                    'https://genealodzy.pl/a', 'not a url', 'http://[bad', '', None):
            self.assertIsNone(self.name(url), url)

    def test_conflicting_names_have_no_name(self):
        for url in ('https://www.familysearch.org/search', 'https://sok.riksarkivet.se/x',
                    'https://www.ancestry.com/x', 'https://pares.mcu.es/x'):
            self.assertIsNone(self.name(url), url)

    def test_spelling_only_conflicts_are_settled(self):
        cases = {
            'https://data.matricula-online.eu/en/x': 'Matricula Online',
            'https://www.geni.com/people/x': 'Geni',
            'https://www.ancestry.co.uk/x': 'Ancestry',
            'https://yvng.yadvashem.org/nameDetails': "Yad Vashem Central Database of Shoah Victims' Names",
        }
        for url, want in cases.items():
            self.assertEqual(self.name(url), want, url)

    def test_a_section_of_a_large_site_names_only_that_section(self):
        self.assertEqual(self.name('https://www.gob.mx/agn/articulos/x'),
                         'General Archive of the Nation (Mexico)')
        for url in ('https://www.gob.mx/salud', 'https://www.gob.mx/agnx', 'https://www.gob.mx'):
            self.assertIsNone(self.name(url), url)

    def test_a_host_listed_only_for_one_data_set_keeps_the_address(self):
        for url in ('https://catalog.archives.gov/id/123', 'https://www.digital.wienbibliothek.at/x',
                    'https://census.nationalarchives.ie/x', 'https://des.genealogy.net/x',
                    'https://www.gens.info/italia/x', 'https://rusarchives.ru/x'):
            self.assertIsNone(self.name(url), url)

    def check(self, cases):
        for url, want in cases.items():
            self.assertEqual(self.name('https://' + url), want, url)

    def test_brackets_that_say_which_country_stay(self):
        self.check({
            'argentina.gob.ar/interior/archivo-general-de-la-nacion/x':
                'General Archive of the Nation (Argentina)',
            'gro.gov.uk/x': 'General Register Office (England and Wales)',
            'antenati.cultura.gov.it/x': 'Antenati (Italy)',
            'nationalarchives.gov.uk/x': 'The National Archives (UK)',
            'discovery.nationalarchives.gov.uk/x': 'The National Archives (UK)',
        })

    def test_other_brackets_are_dropped(self):
        self.check({
            'anno.onb.ac.at/x': 'ANNO',
            'archion.de/x': 'Archion',
            'metryki.genealodzy.pl/x': 'Metryki',
        })

    def test_the_lists_descriptions_stay_out_of_the_name(self):
        self.check({
            'e-resource.poltava.archives.gov.ua/x': 'State Archive of Poltava Region',
            'web.archive.org/web/1/x': 'Wayback Machine',
            'archive.org/details/x': 'Internet Archive',
            'familio.org/knowledge-base/x': 'Familio',
            'archives.tverreg.ru/x': 'State Archive of Tver Region',
            'dspace.nplg.gov.ge/x': 'National Parliamentary Library of Georgia',
            'francearchives.gouv.fr/x': 'FranceArchives',
            'wikipedia.org/x': 'Wikipedia',
            'arolsen-archives.org/x': 'Arolsen Archives',
            'digitalarkivet.no/x': 'Digitalarkivet',
            'informationwanted.org/x': 'Last Seen: Finding Family After Slavery',
        })

    def test_no_name_on_the_list_carries_a_description(self):
        for row in _lib.load_repositories():
            name = self.name(row.get('url'))
            if name and 'informationwanted' not in row['url']:
                self.assertNotRegex(name, ' [\u2013\u2014] |: ', row['url'])


class CaptureNamesTheWebsiteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.archive = tmp / 'archive'
        self.archive.mkdir()
        (self.archive / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: documents\n', encoding='utf-8')
        self.config = load_fha_yaml(self.archive, strict=True)
        self.staging = tmp / 'staging'
        self.staging.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def stub(self):
        stubs = list((self.archive / 'inbox').glob('*.notes.md'))
        self.assertEqual(len(stubs), 1, stubs)
        record = read_record(stubs[0])
        return record['meta']

    def paste(self, url=GENETEKA):
        with contextlib.redirect_stdout(io.StringIO()):
            capture.run_capture(self.archive, self.config, url=url, title=None, source_type=None,
                                source_date=None, asset=None, html=PAGE)
        return self.stub()

    def ingest(self, page=PAGE, **fields):
        bundle = self.staging / 'b'
        bundle.mkdir()
        if page is not None:
            (bundle / 'page.html').write_text(page, encoding='utf-8')
        else:
            (bundle / 'scan.jpg').write_bytes(b'jpg')
        (bundle / 'capture.json').write_text(json.dumps(
            {'schema': 2, 'url': GENETEKA, **fields}), encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(capture.run_ingest(self.archive, self.config,
                                                staging_dir=str(self.staging)).exit_code, EXIT_CLEAN)
        return self.stub()

    def test_generic_recipe_writes_the_name_in_repository_citation_and_log(self):
        meta = self.paste()
        self.assertEqual(meta['repository'], 'Geneteka')
        self.assertIn(f'Hartley births. Geneteka. {GENETEKA} (accessed ', meta['citation'])
        log = (self.archive / 'notes' / 'research-log.md').read_text(encoding='utf-8')
        self.assertIn('repository: Geneteka', log)

    def test_unknown_host_keeps_the_address(self):
        meta = self.paste('https://example.org/a')
        self.assertEqual(meta['repository'], 'example.org')
        self.assertIn('Hartley births. example.org. ', meta['citation'])

    def test_conflicting_host_keeps_the_address(self):
        meta = self.paste('https://sok.riksarkivet.se/x')
        self.assertEqual(meta['repository'], 'sok.riksarkivet.se')

    def test_a_capture_with_no_page_gets_the_name(self):
        meta = self.ingest(page=None, title='Hartley scan', repository='geneteka.genealodzy.pl')
        self.assertEqual(meta['repository'], 'Geneteka')
        self.assertIn('Hartley scan. Geneteka. ', meta['citation'])

    def test_the_addons_bare_address_is_replaced(self):
        meta = self.ingest(repository='geneteka.genealodzy.pl')
        self.assertEqual(meta['repository'], 'Geneteka')
        self.assertIn('. Geneteka. ', meta['citation'])

    def test_a_typed_name_wins_and_the_citation_agrees(self):
        meta = self.ingest(repository="Aunt Rose's index")
        self.assertEqual(meta['repository'], "Aunt Rose's index")
        self.assertIn("Hartley births. Aunt Rose's index. ", meta['citation'])
        self.assertNotIn('Geneteka', meta['citation'])

    def test_a_filed_source_is_not_changed(self):
        filed = self.archive / 'sources' / 'websites' / 'hartley_s-aaaaaaaaaa.md'
        filed.parent.mkdir(parents=True)
        text = (b'---\nid: s-aaaaaaaaaa\ntitle: Hartley births\nsource_type: website\n'
                b'repository: geneteka.genealodzy.pl\nexternal_links:\n  - url: '
                + GENETEKA.encode() + b'\n---\n')
        filed.write_bytes(text)
        self.ingest(repository='geneteka.genealodzy.pl')
        self.assertEqual(filed.read_bytes(), text)


if __name__ == '__main__':
    unittest.main()
