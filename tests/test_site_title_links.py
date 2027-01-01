"""
test_site_title_links.py: a record's title that links a person (SPEC §14,
§18, §21; TOOLING §12).

What the owner gains: he files a letter as "Letter from [[p-…|Walter]]" and
the shared site lists it as "Letter from [Living Person]" everywhere, as it
already does in his biographies. A relative who has died keeps her name, as
plain words with no brackets or code. A "(TODO …)" note to himself in a title
stays on his own preview.

What must never show on the shared site: a living, unknown or restricted
person's linked name or ID, or a dead person's private name, taken from a
title, a title's note, a holder or a citation. A name typed as plain words is
his own choice and stays.

Invented names only.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import test_site_search as base  # noqa: E402  (its fixture helpers)
from _lib import LIVING_PERSON_LABEL, RESTRICTED_PERSON_LABEL  # noqa: E402

THOMAS, LIVE, UNK, QUIET = base.THOMAS, base.LIVE, base.UNK, base.QUIET
LETTER, CLIP, COPY, NOTED = 's-aaaaaaaaaa', 's-bbbbbbbbbb', 's-cccccccccc', 's-dddddddddd'
FAIR = 'e-aaaaaaaaaa'
SECRETS = ('Walter', 'Livesey', LIVE, 'Ursula', UNK, 'Prudence', QUIET, 'Tamsin', 'TODO', 'ask Rose')


class TitleLinkTests(base._Base):
    def seed(self):
        self.config(f'root_person: {THOMAS}\n')
        self.person(THOMAS, 'Thomas Edward Hartley', sex='M',
                    extra='name_variants:\n  - value: Tamsin Hartley\n    restricted: true\n')
        self.person(LIVE, 'Walter Livesey', living='true', sex='M')
        self.person(UNK, 'Ursula Unwin', living='unknown')
        self.person(QUIET, 'Prudence Quayle', extra='restricted: by-request\n')
        self.source(LETTER, f'Letter to [[{THOMAS}|Tom Hartley]] from [[{LIVE}|Walter Livesey]] '
                            '(TODO ask Rose)', source_type='letter', date='1901-03-04')
        self.source(CLIP, f'Fair notes, [[{UNK}|Ursula]] and [[{QUIET}|Prudence]] and [[Walter Livesey]]',
                    source_type='newspaper', date='1902-05-06')
        # A title that links another record by its code alone reads as that
        # record's title, which holds a link of its own.
        self.source(COPY, f'Copy of [[{LETTER}]], kept by [[{THOMAS}|Tamsin Hartley]]',
                    source_type='letter', date='1903-07-08')
        self.source(NOTED, 'Ledger of Agnes Typed-Out', source_type='other', date='1904')
        self.conn.execute('UPDATE sources SET display_note = ?, repository = ? WHERE id = ?',
                          (f'Found by [[{LIVE}|Walter]].', f'Papers of [[{LIVE}|Walter Livesey]]', NOTED))
        path = self.root / f'sources/other/src_{NOTED}.md'
        path.write_text(path.read_text(encoding='utf-8').replace(
            '"A citation."', f'"Ledger, shown by [[{LIVE}|Walter Livesey]], 1904."'), encoding='utf-8')
        for n, sid in enumerate((LETTER, CLIP, COPY, NOTED)):
            self.claim(f'c-aaaaaaaaa{"abcd"[n]}', sid, 'residence', f'190{n + 1}', [THOMAS])
        for name, pid in (('walter livesey', LIVE), ('thomas edward hartley', THOMAS)):
            self.conn.execute('INSERT INTO aliases(alias, canonical_id) VALUES (?,?)', (name, pid))
        event = self.root / 'events' / f'fair_{FAIR}.md'
        event.parent.mkdir(exist_ok=True)
        event.write_text(
            f'---\nid: {FAIR}\ntitle: "Fair day with [[{THOMAS}|Tom Hartley]] and [[{LIVE}|Walter]] '
            f'(TODO ask Rose)"\nkind: other\ndate: 1901\nsubjects: ["[[{THOMAS}]]"]\n'
            f'sources: ["[[{LETTER}]]"]\n---\n\nA fair.\n', encoding='utf-8')

    def files(self, out=None) -> dict[str, str]:
        return {p.relative_to(out or self.out).as_posix(): p.read_text(encoding='utf-8', errors='replace')
                for p in (out or self.out).rglob('*') if p.suffix in ('.html', '.js', '.json', '.xml', '.txt')
                and 'vendor' not in p.parts}

    def test_no_file_of_the_shared_site_names_a_withheld_person_from_a_title(self):
        self.seed()
        self.build()
        files = self.files()
        found = sorted(f'{rel}: {word}' for rel, text in files.items() for word in SECRETS if word in text)
        self.assertEqual(found, [])
        self.assertEqual(sorted(rel for rel, text in files.items() if f'[[{THOMAS}' in text), [])

    def test_the_published_name_and_the_rest_of_the_title_stay(self):
        self.seed()
        self.build()
        files = self.files()
        letter = f'Letter to Tom Hartley from {LIVING_PERSON_LABEL}'
        for rel in (f'sources/{LETTER}.html', f'persons/{THOMAS}.html', f'events/{FAIR}.html'):
            self.assertIn(letter, files[rel], rel)
        self.assertIn(f'Copy of {letter}, kept by Thomas Edward Hartley', files[f'sources/{COPY}.html'])
        self.assertIn(f'{LIVING_PERSON_LABEL} and {RESTRICTED_PERSON_LABEL} and {LIVING_PERSON_LABEL}',
                      files[f'sources/{CLIP}.html'])
        self.assertIn(f'Fair day with Tom Hartley and {LIVING_PERSON_LABEL}', files[f'events/{FAIR}.html'])
        self.assertIn('Ledger of Agnes Typed-Out', files[f'sources/{NOTED}.html'])
        self.assertIn(f'Ledger, shown by {LIVING_PERSON_LABEL}, 1904.', files[f'sources/{NOTED}.html'])
        titles = {s['href']: s['title'] for s in self.data()['sources']}
        self.assertEqual(titles[f'sources/{LETTER}.html'], letter)

    def test_a_search_for_living_does_not_list_the_record_for_its_label(self):
        self.seed()
        self.build()
        entry = next(s for s in self.data()['sources'] if s['href'] == f'sources/{LETTER}.html')
        self.assertNotIn('living', str(entry['t']).split())
        self.assertNotIn('living', list(entry['t']))

    def test_the_owners_preview_names_everyone_and_keeps_his_note(self):
        self.seed()
        out = self.root / '.cache' / 'site-linked'
        self.build(linked=True, out=out)
        page = self.files(out)[f'sources/{LETTER}.html']
        self.assertIn('Letter to Tom Hartley from Walter Livesey (TODO ask Rose)', page)

    def test_an_event_titled_only_with_a_note_to_himself_still_has_a_name(self):
        self.seed()
        event = self.root / 'events' / f'fair_{FAIR}.md'
        text = event.read_text(encoding='utf-8')
        event.write_text('\n'.join('title: "(TODO name this)"' if ln.startswith('title:') else ln
                                   for ln in text.split('\n')), encoding='utf-8')
        self.build()
        page = self.files()[f'events/{FAIR}.html']
        self.assertRegex(page, rf'<h1[^>]*>(?:<img[^>]*>)?{FAIR}</h1>')
        self.assertEqual([e['title'] for e in self.data()['events']], [FAIR])

    def test_a_survivor_held_as_living_and_an_unreadable_file(self):
        self.seed()
        self.person('p-kkkkkkkkkk', 'Agnes Mott')
        self.person('p-mmmmmmmmmm', 'Aggie Mott', living='true')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-kkkkkkkkkk' "
                          "WHERE id = 'p-mmmmmmmmmm'")
        self.person('p-nnnnnnnnnn', 'Zoe Quill')
        next((self.root / 'people').glob('*p-nnnnnnnnnn.md')).write_bytes(
            '---\nid: p-nnnnnnnnnn\nname: Zo\xeb Quill\nliving: false\n---\n'.encode('cp1252'))
        self.conn.execute('UPDATE sources SET title = ? WHERE id = ?',
                          ('Note of [[p-kkkkkkkkkk]] and [[p-nnnnnnnnnn|Zoe]]', LETTER))
        self.build()
        page = self.files()[f'sources/{LETTER}.html']
        self.assertIn(f'Note of {LIVING_PERSON_LABEL} and {RESTRICTED_PERSON_LABEL}', page)
        self.assertNotIn('Agnes', page)

    def test_two_titles_that_link_each_other_still_build(self):
        self.seed()
        for a, b in ((LETTER, COPY), (COPY, LETTER)):
            self.conn.execute('UPDATE sources SET title = ? WHERE id = ?', (f'See [[{b}]] too', a))
        self.build()
        self.assertIn('See', self.files()[f'sources/{LETTER}.html'])


if __name__ == '__main__':
    unittest.main()
