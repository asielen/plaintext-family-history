"""
test_embed_links.py: an Obsidian embed of a record (`![[hartley__thomas_edward_p-…]]`,
`![[p-…]]`, `![[fairview_l-…]]`) is a link to that record (SPEC §18).

An owner who shows Tom's profile inside a note with `![[…]]` keeps seeing it
after `fha person rename`, and a packet copied for a cousin never carries the
file name of a living relative through an embed. A picture or a scan
(`![[photo.jpg]]`, `![[census_s-….jpg]]`) is a file, not a record, and every
tool leaves it exactly as written. Covered:

  * the one formatter: an embed keeps its `!` and its own display, and gets
    no display added; picture and scan embeds are untouched;
  * the read-back an export copies through (`links_to_id_form`);
  * `fha person rename` re-points embeds in a profile and on a place page;
  * a place page's rename (`fha views places`) re-points an embed of it;
  * the packet: no living person's file name, by embed;
  * lint W161 names a record embed Obsidian cannot follow;
  * `fha normalize-links` leaves a name embed alone.

Temp copies throughout; the example archive itself is never written.
"""

import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import normalize_links  # noqa: E402
import packet  # noqa: E402
import person  # noqa: E402
from _lib import (  # noqa: E402
    LinkWriter,
    links_to_id_form,
    load_fha_yaml,
    rewrite_stale_stem_links,
    unlink_event_links,
)

_spec = importlib.util.spec_from_file_location(
    'obsidian_link_mode_helpers_embeds', ROOT / 'tests' / 'test_obsidian_link_mode.py')
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
_copy_example = _helpers._copy_example
_set_mode = _helpers._set_mode
_codes = _helpers._codes
_quiet = _helpers._quiet
_private_example = _helpers._private_example

TOM = _helpers.TOM
TOM_STEM = _helpers.TOM_STEM
TOM_NAME = _helpers.TOM_NAME
TOM_NEW_STEM = 'hartley__thomas_e_p-de957bcda1'
TOM_PROFILE = _helpers.TOM_PROFILE
CENSUS = _helpers.CENSUS
CENSUS_STEM = _helpers.CENSUS_STEM
CLAIM = _helpers.CLAIM
CLAIM_STEM = _helpers.CLAIM_STEM
PLACE = _helpers.PLACE
PLACE_STEM = f'fairview_{PLACE}'
PLACE_PAGE = f'places/{PLACE_STEM}.md'
CALVIN_PROFILE = 'people/stubs/hartley__calvin_george_p-fa7541e871.md'
ALEX = _helpers.ALEX
ALEX_STEM = f'bradford__alex_james_{ALEX}'
LIVING_SON = _helpers.LIVING_SON

# Files, not records: each must come through every tool byte for byte.
PICTURES = (
    '![[caleb-chastina-hartley.jpg|Caleb and Chastina Hartley]]',
    f'![[1880-census-fairview-hartley-household_{CENSUS}.jpg]]',
    f'![[{CENSUS_STEM}.pdf#page=2]]',
    f'![[tom-interview_{TOM}.m4a]]',
    '![[farm.png|300]]',
)


def _add(root: Path, rel: str, before: str, text: str) -> None:
    path = root / rel
    body = path.read_text(encoding='utf-8')
    assert before in body, (rel, before)
    path.write_text(body.replace(before, before + text, 1), encoding='utf-8', newline='')


class _Tmp(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='fha-embed-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)


# ── The one formatter ───────────────────────────────────────────────────────

class LinkWriterEmbedTests(unittest.TestCase):

    def setUp(self):
        self.obs = LinkWriter(ROOT / 'example-archive', 'obsidian')

    def test_a_record_embed_names_its_file_and_keeps_its_bang(self):
        self.assertEqual(self.obs.convert(f'![[{TOM}]]'), f'![[{TOM_STEM}]]')
        self.assertEqual(self.obs.convert(f'![[{CENSUS}]]'), f'![[{CENSUS_STEM}]]')
        self.assertEqual(self.obs.convert(f'![[{PLACE}]]'), f'![[{PLACE_STEM}]]')

    def test_an_embed_keeps_its_own_display_and_heading_and_gains_none(self):
        self.assertEqual(self.obs.convert(f'![[{TOM}#Biography]]'),
                         f'![[{TOM_STEM}#Biography]]')
        self.assertEqual(self.obs.convert(f'![[{CENSUS}|The 1880 census]]'),
                         f'![[{CENSUS_STEM}|The 1880 census]]')
        self.assertEqual(self.obs.convert(f'![[hartley__tom_old_{TOM}|Tom]]'),
                         f'![[{TOM_STEM}|Tom]]')

    def test_a_claim_embed_takes_the_claim_form(self):
        self.assertEqual(self.obs.convert(f'![[{CLAIM}]]'),
                         f'![[{CLAIM_STEM}#Claims|{CLAIM}]]')

    def test_a_current_embed_is_left_alone(self):
        text = f'![[{TOM_STEM}]] ![[{CENSUS_STEM}|{CENSUS}]]'
        self.assertEqual(self.obs.convert_counted(text), (text, 0, []))

    def test_pictures_scans_and_names_are_left_byte_for_byte(self):
        text = ' '.join(PICTURES) + ' ![[Grandpa Joe]] ![[Fairview]]'
        self.assertEqual(self.obs.convert_counted(text), (text, 0, []))


class ReadBackEmbedTests(unittest.TestCase):

    def test_a_record_embed_reads_back_to_the_id_form(self):
        self.assertEqual(links_to_id_form(f'![[{TOM_STEM}]] ![[{CENSUS_STEM}|{CENSUS}]]'),
                         f'![[{TOM}]] ![[{CENSUS}]]')
        self.assertEqual(links_to_id_form(f'![[{PLACE_STEM}#Stories|Fairview]]'),
                         f'![[{PLACE}#Stories|Fairview]]')

    def test_a_withheld_persons_name_goes_with_the_file_name(self):
        self.assertEqual(
            links_to_id_form(f'See ![[{ALEX_STEM}|{LIVING_SON}]].',
                             drop_names={ALEX: LIVING_SON}),
            f'See ![[{ALEX}]].')

    def test_pictures_and_scans_are_left_byte_for_byte(self):
        text = ' '.join(PICTURES)
        self.assertEqual(links_to_id_form(text), text)

    def test_a_withheld_event_embed_goes_with_its_bang(self):
        event = 'e-0000000001'
        self.assertEqual(unlink_event_links(f'At the party ![[{event}]].'), 'At the party.')
        self.assertEqual(unlink_event_links(f'At ![[{event}|the party]].'), 'At the party.')


# ── Renames ──────────────────────────────────────────────────────────────────

class RenameEmbedTests(_Tmp):

    def _obsidian(self) -> Path:
        root = _copy_example(self.tmp / 'a')
        _set_mode(root, 'obsidian')
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        return root

    def test_person_rename_repoints_embeds_in_a_profile_and_a_place_page(self):
        root = self._obsidian()
        embeds = (f'\nHis father: ![[{TOM_STEM}]]\n\n![[{TOM_STEM}#Biography|Tom]]\n\n'
                  + '\n'.join(PICTURES) + '\n\n')
        _add(root, CALVIN_PROFILE, '## Stories\n', embeds)
        _add(root, PLACE_PAGE, '## Stories\n', embeds)
        self.assertEqual(_codes(root, 'W161'), [])
        result = person.run_rename(root, TOM, 'Thomas E. Hartley')
        self.assertEqual(result.data['status'], 'ok')
        for rel in (CALVIN_PROFILE, PLACE_PAGE):
            text = (root / rel).read_text(encoding='utf-8')
            self.assertIn(f'His father: ![[{TOM_NEW_STEM}]]', text, rel)
            self.assertIn(f'![[{TOM_NEW_STEM}#Biography|Tom]]', text, rel)
            self.assertNotIn(TOM_STEM, text, rel)
            for picture in PICTURES:
                self.assertIn(picture, text, rel)
        self.assertEqual(_codes(root, 'W161'), [])

    def test_a_place_page_rename_repoints_an_embed_of_it(self):
        stems = {PLACE: f'fair-view_{PLACE}'}
        text = (f'![[{PLACE_STEM}]] and ![[{PLACE_STEM}#Stories|Fairview]] '
                f'and ![[{PLACE_STEM}.jpg]]\n')
        new, count = rewrite_stale_stem_links(text, stems)
        self.assertEqual(count, 2)
        self.assertEqual(new, (f'![[fair-view_{PLACE}]] and ![[fair-view_{PLACE}#Stories|Fairview]] '
                               f'and ![[{PLACE_STEM}.jpg]]\n'))


# ── Exports ──────────────────────────────────────────────────────────────────

class PacketEmbedTests(_Tmp):

    def test_a_living_sons_file_name_never_reaches_the_packet(self):
        root = _private_example(self.tmp / 'a')
        _add(root, TOM_PROFILE, '## Stories\n',
             f'His grandson: ![[{ALEX_STEM}]]\n\n![[{ALEX_STEM}|{LIVING_SON}]]\n\n')
        out = self.tmp / 'packet'
        with _helpers.contextlib.redirect_stdout(_helpers.io.StringIO()), \
                _helpers.contextlib.redirect_stderr(_helpers.io.StringIO()):
            _helpers.index_mod.build_index(root, load_fha_yaml(root))
            result = packet.run_packet(root, TOM, out, no_photos=True)
        self.assertIn(result.exit_code, (0, 1))
        copied = {p.relative_to(out).as_posix(): p.read_bytes()
                  for p in out.rglob('*') if p.is_file()}
        profile = [body for name, body in copied.items()
                   if name.endswith(f'{TOM}.md') and b'His grandson' in body]
        self.assertEqual(len(profile), 1, sorted(copied))
        self.assertIn(f'His grandson: ![[{ALEX}]]'.encode(), profile[0])
        self.assertIn(b'caleb-chastina-hartley.jpg', profile[0])
        for name, body in copied.items():
            self.assertNotIn(ALEX_STEM.encode(), body, name)
            self.assertNotIn(b'bradford__alex', body, name)


# ── Lint ─────────────────────────────────────────────────────────────────────

class LintEmbedTests(_Tmp):

    def test_w161_names_a_record_embed_obsidian_cannot_follow(self):
        root = _copy_example(self.tmp / 'a')
        _set_mode(root, 'obsidian')
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        (root / 'notes' / 'embeds.md').write_text(
            '# Pictures\n\n' + '\n'.join(PICTURES) + '\n', encoding='utf-8')
        self.assertEqual(_codes(root, 'W161'), [])
        (root / 'notes' / 'embeds.md').write_text(
            f'# Pictures\n\n![[hartley__tom_old_{TOM}]]\n', encoding='utf-8')
        found = _codes(root, 'W161')
        self.assertEqual([Path(f.path).name for f in found], ['embeds.md'])
        self.assertIn('1 link(s)', found[0].message)


class NormalizeNameEmbedTests(_Tmp):

    def test_a_name_embed_is_a_file_and_is_left_as_written(self):
        root = _copy_example(self.tmp / 'a')
        note = root / 'notes' / 'embeds.md'
        note.write_text('# Town\n\n![[Fairview]]\n\nIn [[Fairview]].\n', encoding='utf-8')
        _quiet(normalize_links.run_normalize_links, root, load_fha_yaml(root), write=True)
        text = note.read_text(encoding='utf-8')
        self.assertIn('![[Fairview]]\n', text)
        self.assertIn(f'In [[{PLACE}|Fairview]].', text)


if __name__ == '__main__':
    unittest.main()
