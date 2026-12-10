"""
test_site_place_page.py: who was here, sources and photos on a place's page
(SPEC Part IV "Static site generator", §15; TOOLING §12 "Place").

What the owner gets: the family site's page for the farm says who lived
there and when ("lived 1890-1895, buried 1920"), lists the records that name
the farm even when none has a claim there yet, and shows the photos taken
there. A cousin still living who is recorded at the farm appears nowhere on
the shared page: not in the people list, not in a photo. A record kept off the
shared site is not listed either.

Builds a temp copy of the example archive; the committed copy is never
written. Expected answers come from the rules (person pages' source and photo
rules, SPEC §21), not from the code's output.
"""

import contextlib
import importlib.util
import io
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from PIL import Image   # noqa: E402

from photoindex import _DDL as PHOTO_DDL   # noqa: E402

_spec = importlib.util.spec_from_file_location('fha_site_place_page', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site_place_page'] = site
_spec.loader.exec_module(site)

FAIRVIEW = 'l-7c1a9f4e22'
FARM = 'l-farm00000a'
THOMAS = 'p-de957bcda1'
CAROL = 'p-3c4d5e6f7g'      # living
ALEX = 'p-0a1b2c3d4e'       # living
CALVIN = 'p-fa7541e871'
THOMAS_NOTES = 'sources/other/hartley-family-notes_s-fa1234567b.md'
BRADFORD_NOTES = 'sources/other/bradford-family-genealogy-notes_s-fc3456789d.md'
MARRIAGE_1898 = 'sources/vital-record/calvin-hartley-marriage-1898_s-fb2345678c.md'
OBITUARY = 'sources/newspaper/fairview-gazette-bradford-obituary-2015_s-fe5678901f.md'


def _copy_example(dest: Path) -> Path:
    root = dest / 'archive'
    shutil.copytree(ROOT / 'example-archive', root,
                    ignore=shutil.ignore_patterns('generated', '.cache'))
    return root


def _build(root: Path, out: Path, **mode):
    import index as index_mod
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, {})
        res = site.run_site(root, out, **mode)
    assert res['status'] == 'ok', res['messages']
    return res


def _section(page: str, heading: str) -> str:
    """The HTML from an <h2> heading to the next <h2> (or the article's end)."""
    m = re.search(rf'<h2>{re.escape(heading)}.*?(?=<h2>|</article>)', page, re.S)
    return m.group(0) if m else ''


def _rows(section: str) -> list[str]:
    """Each person's row of "Who was here, when" as its words."""
    return [' '.join(re.sub(r'<[^>]+>', ' ', m).split())
            for m in re.findall(r'<div class="who-row(?! who-axis)[^"]*">(.*?)</div>', section, re.S)]


def _person_line(section: str, pid: str) -> str:
    m = re.search(rf'<div class="who-row[^"]*">((?:(?!</div>).)*?{pid}\.html.*?)</div>',
                  section, re.S)
    return ' '.join(re.sub(r'<[^>]+>', ' ', m.group(1)).split()) if m else ''


def _row_of(section: str, name: str) -> str:
    return next((r for r in _rows(section) if r.startswith(name)), '')


def _add_claims(root: Path, source_rel: str, claim_yaml: str) -> None:
    path = root / source_rel
    text = path.read_text(encoding='utf-8')
    head, sep, tail = text.rpartition('```\n\n## Notes')
    assert sep, f'{source_rel} has no claims block to add to'
    path.write_text(head + '\n' + claim_yaml + sep + tail, encoding='utf-8', newline='')


def _name_place(root: Path, source_rel: str, lid: str, name: str) -> None:
    """Add a place to a source's `places:` list (making the list if needed)."""
    path = root / source_rel
    text = path.read_text(encoding='utf-8')
    item = f'  - "[[{lid}|{name}]]"\n'
    if '\nplaces:\n' in text:
        text = text.replace('\nplaces:\n', '\nplaces:\n' + item, 1)
    else:
        text = text.replace('\nfiles:\n', '\nplaces:\n' + item + 'files:\n', 1)
    path.write_text(text, encoding='utf-8', newline='')


def _claim(cid: str, pid: str, name: str, ctype: str, role: str, date: str, value: str) -> str:
    return (f'- value: {value}\n  id: {cid}\n  place: {FARM}\n  type: {ctype}\n'
            f'  persons:\n    - "[[{pid}|{name}]]"\n  date: {date}\n  status: accepted\n'
            f'  reviewed: 2026-12-02\n  roles:\n    {role}: {pid}\n')


def _set_up_farm(root: Path) -> None:
    """The Hartley farm: Thomas lived there in 1890 and 1895 and is buried
    there; Carol (living) lived there in 1985; the 1898 marriage certificate
    names it only in `places:`; the obituary (kept off the shared site)
    names it in `places:` too."""
    reg = root / 'places' / 'places.yaml'
    reg.write_text(reg.read_text(encoding='utf-8').rstrip('\n')
                   + f'\n- id: {FARM}\n  name: Hartley farm\n'
                   '  hierarchy: Breton County, Kansas, USA\n', encoding='utf-8', newline='')
    _add_claims(root, THOMAS_NOTES,
                _claim('c-farm00001a', THOMAS, 'Thomas Edward Hartley', 'residence', 'subject',
                       '1890', 'Thomas Edward Hartley farmed near Fairview in 1890')
                + _claim('c-farm00002a', THOMAS, 'Thomas Edward Hartley', 'residence', 'subject',
                         '1895', 'Thomas Edward Hartley still on the farm in 1895')
                + _claim('c-farm00003a', THOMAS, 'Thomas Edward Hartley', 'burial', 'deceased',
                         '1920', 'Thomas Edward Hartley buried on the farm'))
    _add_claims(root, BRADFORD_NOTES,
                _claim('c-farm00004a', CAROL, 'Carol Anne Simmons', 'residence', 'subject',
                       '1985', 'Carol Anne Simmons rented the farmhouse in 1985'))
    _name_place(root, MARRIAGE_1898, FARM, 'Hartley farm')
    _name_place(root, OBITUARY, FARM, 'Hartley farm')


class SharedFarmPageTests(unittest.TestCase):
    """One shared build of the example archive with the farm added, and a
    photo catalog holding one public photo and one with a living cousin."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up_farm(cls.root)
        cls._make_photos(cls.root)
        cls.out = tmp / 'site'
        with unittest.mock.patch.object(site, 'photoindex_status', return_value=('fresh', 0)):
            _build(cls.root, cls.out)
        cls.farm = (cls.out / 'places' / f'{FARM}.html').read_text(encoding='utf-8')
        cls.fairview = (cls.out / 'places' / f'{FAIRVIEW}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @staticmethod
    def _make_photos(root: Path) -> None:
        (root / '.cache').mkdir(exist_ok=True)
        conn = sqlite3.connect(str(root / '.cache' / 'photos.sqlite'))
        conn.executescript(PHOTO_DDL)
        for rel, sid, caption, who in (
                ('photos/farm/calvin-at-the-farm.jpg', 's-fb2345678c', 'Calvin at the farm', CALVIN),
                ('photos/farm/carol-at-the-farm.jpg', 's-fa1234567b', 'Carol at the farm', CAROL)):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (60, 40), (120, 90, 60)).save(path)
            conn.execute('INSERT INTO photos(path, mtime, size, source_id, group_id, is_primary, '
                         'caption) VALUES (?,?,?,?,?,?,?)', (rel, 1.0, 1, sid, None, 1, caption))
            conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                         (rel, who, 'pid-keyword'))
        conn.commit()
        conn.close()

    def test_a_deceased_residents_ties_and_years(self):
        line = _person_line(_section(self.farm, 'Who was here'), THOMAS)
        self.assertIn('lived 1890–1895, buried 1920', line)
        # The two residences five years apart join into one bar (the span
        # rule); the record that says so is in the page's Sources.
        self.assertIn('1890 to 1895', line)
        self.assertIn('Hartley family notes', _section(self.farm, 'Sources'))

    def test_a_living_resident_appears_nowhere_on_the_page(self):
        for text in (CAROL, 'Carol Anne Simmons', 'Carol at the farm', 'rented the farmhouse'):
            self.assertNotIn(text, self.farm)
        for text in (CAROL, ALEX, 'Carol Anne Simmons', 'Alex James Bradford'):
            self.assertNotIn(text, self.fairview)

    def test_a_source_naming_the_place_only_in_places_is_listed(self):
        sources = _section(self.farm, 'Sources')
        self.assertIn('Marriage certificate - Calvin Hartley &amp; Harriet Webb, 1898', sources)
        self.assertIn('s-fb2345678c.html', sources)
        self.assertIn('Hartley family notes', sources)    # behind a claim shown here

    def test_a_withheld_source_is_never_listed(self):
        # The obituary names the living widow but holds facts the site keeps
        # here, so it is listed (SPEC 21) by its kind and year, its title
        # sharing a living son's name; the notes hold only Carol's claim.
        self.assertIn('Newspaper, 2015', _section(self.farm, 'Sources'))
        self.assertNotIn('Obituary - James Robert Bradford', self.farm)
        self.assertNotIn('Bradford family genealogy notes', self.farm)
        self.assertNotIn('Restricted - not included', _section(self.farm, 'Sources'))

    def test_a_photo_with_a_living_cousin_in_it_is_withheld(self):
        strip = _section(self.farm, 'Photographs')
        self.assertIn('Calvin at the farm', strip)
        self.assertEqual(strip.count('<a class="pcard is-strip'), 1)   # one tile in the shared strip
        self.assertNotIn('Carol at the farm', self.farm)

    def test_the_old_frequency_list_is_gone(self):
        self.assertNotIn('People associated', self.farm)
        self.assertNotIn('People associated', self.fairview)

    def test_two_weddings_read_as_two_dates_not_a_span(self):
        line = _row_of(_section(self.fairview, 'Who was here'), 'Calvin George Hartley')
        self.assertIn('married 1898, 1903', line)


class LinkedFarmPageTests(unittest.TestCase):
    """The owner's linked preview shows the same sections, with everyone."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.root = _copy_example(tmp)
        _set_up_farm(cls.root)
        cls.out = tmp / 'site'
        _build(cls.root, cls.out, linked=True)
        cls.farm = (cls.out / 'places' / f'{FARM}.html').read_text(encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_preview_shows_everyone_and_every_source(self):
        people = _section(self.farm, 'Who was here')
        self.assertIn('lived 1890–1895, buried 1920', _person_line(people, THOMAS))
        self.assertIn('lived 1985', _row_of(people, 'Carol Anne Simmons'))
        sources = _section(self.farm, 'Sources')
        self.assertIn('Obituary - James Robert Bradford', sources)
        self.assertIn('Marriage certificate - Calvin Hartley', sources)


class TieYearTests(unittest.TestCase):
    def test_about_a_year_reads_as_that_year(self):
        self.assertEqual(site.place_tie_years('1885~', '1884-01-01', '1886-12-31'), (1885, 1885))

    def test_a_range_keeps_both_ends(self):
        self.assertEqual(site.place_tie_years('1900/1910', '1900-01-01', '1910-12-31'),
                         (1900, 1910))

    def test_an_undated_claim_has_no_years(self):
        self.assertEqual(site.place_tie_years('', '', ''), (None, None))

    def test_a_stay_is_one_span_and_events_keep_their_dates(self):
        self.assertEqual(site._place_tie_when('lived', [(1880, 1880), (1885, 1885)]),
                         '1880–1885')
        # Records further apart than the chart joins are two dates, not a stay.
        self.assertEqual(site._place_tie_when('lived', [(1822, 1822), (1883, 1883)]), '1822, 1883')
        self.assertEqual(site._place_tie_when('married', [(1903, 1903), (1898, 1898)]),
                         '1898, 1903')
        self.assertEqual(site._place_tie_when('buried', [(None, None)]), '')

    def test_a_stay_before_one_year_and_after_a_later_one_never_reads_backwards(self):
        # "lived there before 1900" and "lived there from 1905" span 1900-1905,
        # not "1905-1900".
        self.assertEqual(site._place_tie_when('lived', [(None, 1900), (1905, None)]),
                         '1900–1905')


if __name__ == '__main__':
    unittest.main()
