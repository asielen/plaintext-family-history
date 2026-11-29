"""
test_views_events.py - the owner's own views read event records (SPEC §15a, §16).

Thomas's wedding is known from a marriage notice and a family typescript.
Once the owner gathers it into one event record, his timeline shows one line
for the wedding, linking the event and citing its records, instead of a line
per record; a guest's timeline says they attended. His Sources list says
which event each source belongs to, and his draft queue lists the events his
biography does not mention yet.

These are the owner's private views, so every event shows, restricted ones
included (the withheld-event rules of SPEC §21a are for shared output). A
damaged event file never stops a view: it is simply not there, and its
claims show as their own lines.
"""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod
import views
from _lib import load_fha_yaml

PID = 'p-aaaaaaaaaa'      # Cur Hartley, curated: the groom
WIFE = 'p-cccccccccc'     # Ann Reed, stub: the bride
GUEST = 'p-gggggggggg'    # Gus Hartley, curated: his father, at the wedding
FAIRVIEW = 'l-fffffffff1'
COUPLE_DIR = '040 Cur Hartley + Ann Reed'
GUEST_DIR = '080 Gus Hartley'
EVENT = 'e-wwwwwwwwww'
REUNION = 'e-rrrrrrrrrr'

NOTICE = 's-1111111111'
TYPESCRIPT = 's-2222222222'
CENSUS = 's-3333333333'


def _claim(cid, ctype, value, date, *, persons, roles=None, place=None):
    lines = [f'- value: "{value}"', f'  id: {cid}', f'  type: {ctype}',
             f'  persons: [{", ".join(persons)}]']
    if roles:
        lines.append(f'  roles: {roles}')
    if date:
        lines.append(f'  date: "{date}"')
    if place:
        lines.append(f'  place: {place}')
    lines += ['  status: accepted', '  reviewed: 2026-01-01', '  confidence: medium',
              '  information: primary', '  evidence: direct', '  notes: x.']
    return '\n'.join(lines) + '\n'


WEDDING_ROLES = f'{{spouse: [{PID}, {WIFE}], witness: [{GUEST}]}}'


def _event(eid, title, kind, *, date=None, subjects=None, people=(), sources=(),
           claims=(), restricted=False, story='', place=None):
    lines = ['---', f'id: {eid}', 'aliases:', f'  - {eid}', f'title: {title}',
             f'kind: {kind}']
    if date:
        lines.append(f'date: {date}')
    if place:
        lines.append(f'place: "[[{place}|Fairview]]"')
    if subjects == 'none':
        lines.append('subjects: none')
    else:
        lines.append('subjects:')
        lines += [f'  - "[[{p}]]"' for p in subjects or ()]
    for key, vals in (('people', people), ('sources', sources), ('claims', claims)):
        if vals:
            lines.append(f'{key}:')
            lines += [f'  - "[[{v}]]"' for v in vals]
    if restricted:
        lines.append('restricted: true')
    lines += ['created: 2026-11-29', '---', '', '## Story', story, '', '## Notes', '']
    return '\n'.join(lines)


class _EventViewsBase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        for sub in (f'people/{COUPLE_DIR}', f'people/{GUEST_DIR}', 'people/stubs',
                    'sources/newspapers', 'events', 'places'):
            (self.root / sub).mkdir(parents=True)
        (self.root / 'fha.yaml').write_text(
            'site:\n  archive_name: Test Archive\nroots:\n  documents: documents\n',
            encoding='utf-8')
        (self.root / 'places' / 'places.yaml').write_text(
            f'- id: {FAIRVIEW}\n  name: Fairview\n  hierarchy: Fairview, Kansas, USA\n',
            encoding='utf-8')
        self.profile = self.root / 'people' / COUPLE_DIR / f'hartley__cur_{PID}.md'
        self.profile.write_text(
            f'---\nid: {PID}\nname: Cur Hartley\nliving: false\ntier: curated\n---\n\n'
            '# Cur Hartley\n\n## Sources\n\n## Biography\n\nCur farmed.\n', encoding='utf-8')
        (self.root / 'people' / GUEST_DIR / f'hartley__gus_{GUEST}.md').write_text(
            f'---\nid: {GUEST}\nname: Gus Hartley\nliving: false\ntier: curated\n---\n\n'
            '# Gus Hartley\n', encoding='utf-8')
        (self.root / 'people' / 'stubs' / f'stub_{WIFE}.md').write_text(
            f'---\nid: {WIFE}\nname: Ann Reed\nliving: false\ntier: stub\n---\n\n# Ann Reed\n',
            encoding='utf-8')
        self._source(NOTICE, 'Marriage notice',
                     _claim('c-1000000001', 'marriage', 'Cur married Ann; Gus witnessed',
                            '1871-03', persons=(PID, WIFE, GUEST), roles=WEDDING_ROLES))
        self._source(TYPESCRIPT, 'Family typescript',
                     _claim('c-1000000002', 'marriage', 'Cur and Ann wed in 1871', '1871',
                            persons=(PID, WIFE), roles=f'{{spouse: [{PID}, {WIFE}]}}'))
        self._source(CENSUS, 'Census 1880',
                     _claim('c-1000000003', 'residence', 'Cur in Fairview', '1880',
                            persons=(PID,), place=FAIRVIEW))

    def _source(self, sid, title, claims):
        (self.root / 'sources' / 'newspapers' / f'{title.lower().replace(" ", "-")}_{sid}.md'
         ).write_text(f'---\nid: {sid}\ntitle: {title}\nsource_type: newspaper\n---\n\n'
                      f'## Claims\n```yaml\n{claims}```\n', encoding='utf-8')

    def _wedding(self, **kw):
        args = dict(date='1871-02/1871-03', subjects=(PID, WIFE), people=(PID, WIFE),
                    sources=(NOTICE, TYPESCRIPT), claims=('c-1000000001', 'c-1000000002'),
                    place=FAIRVIEW)
        args.update(kw)
        (self.root / 'events' / f'hartley-reed-wedding_{EVENT}.md').write_text(
            _event(EVENT, 'Hartley-Reed wedding', 'wedding', **args), encoding='utf-8')

    def _index(self):
        index_mod.build_index(self.root, load_fha_yaml(self.root))

    def _timeline(self, pid=PID, fmt='md') -> str:
        res = views.run_timeline(self.root, person_id=pid, fmt=fmt)
        self.assertTrue(res.changed, res)
        return Path(res.changed[0]).read_text(encoding='utf-8')

    @staticmethod
    def _lines(text: str, needle: str) -> list[str]:
        return [ln for ln in text.splitlines() if ln.startswith('- ') and needle in ln]


class TimelineEventTests(_EventViewsBase):
    def test_subject_gets_one_event_line_in_place_of_the_member_records(self):
        self._wedding()
        self._index()
        text = self._timeline()
        lines = self._lines(text, EVENT)
        self.assertEqual(len(lines), 1, text)
        line = lines[0]
        self.assertTrue(line.startswith(
            f'- 1871-02/1871-03 - event: [[{EVENT}|Hartley-Reed wedding]]'), line)
        self.assertIn(f'[[{FAIRVIEW}|Fairview]]', line)
        self.assertIn(f'[[{NOTICE}]]', line)
        self.assertIn(f'[[{TYPESCRIPT}]]', line)
        self.assertIn('(2 records)', line)
        # The member records no longer show as lines of their own.
        self.assertEqual(self._lines(text, '- marriage:'), [], text)
        # A record that is not on the event still does.
        self.assertEqual(len(self._lines(text, '- residence:')), 1, text)

    def test_attendee_gets_an_attended_line_and_not_the_member_record(self):
        self._wedding(people=(PID, WIFE, GUEST))
        self._index()
        text = self._timeline(GUEST)
        lines = self._lines(text, EVENT)
        self.assertEqual(len(lines), 1, text)
        self.assertIn(f'- attended: [[{EVENT}|Hartley-Reed wedding]]', lines[0])
        self.assertNotIn('Gus witnessed', text)

    def test_a_person_a_member_claim_names_counts_as_there(self):
        # Gus is not typed on the event, but the notice that is on it names
        # him as witness: the index adds him, so his timeline says he attended.
        self._wedding()
        self._index()
        text = self._timeline(GUEST)
        self.assertEqual(len(self._lines(text, '- attended:')), 1, text)

    def test_group_event_gives_everyone_an_attended_line(self):
        (self.root / 'events' / f'reunion_{REUNION}.md').write_text(
            _event(REUNION, 'Hartley reunion', 'reunion', date='1885-07', subjects='none',
                   people=(PID, GUEST)), encoding='utf-8')
        self._index()
        for pid in (PID, GUEST):
            text = self._timeline(pid)
            self.assertEqual(
                self._lines(text, REUNION),
                [f'- 1885-07 - attended: [[{REUNION}|Hartley reunion]]'], text)

    def test_restricted_event_still_shows_in_the_owners_view(self):
        self._wedding(restricted=True)
        self._index()
        self.assertEqual(len(self._lines(self._timeline(), EVENT)), 1)

    def test_undated_event_takes_the_date_of_its_records(self):
        self._wedding(date=None)
        self._index()
        line = self._lines(self._timeline(), EVENT)[0]
        self.assertTrue(line.startswith('- 1871 - event:'), line)

    def test_damaged_event_file_does_not_stop_the_view(self):
        (self.root / 'events' / f'broken_{EVENT}.md').write_text(
            '---\nid: [unclosed\n---\n', encoding='utf-8')
        self._index()
        text = self._timeline()
        self.assertNotIn('event:', text)
        # Its records show as their own lines.
        self.assertEqual(len(self._lines(text, '- marriage:')), 1, text)

    def test_html_twin_shows_the_event_line(self):
        self._wedding()
        self._index()
        html = self._timeline(fmt='html')
        self.assertIn('Hartley-Reed wedding', html)
        self.assertIn('event:', html)

    def test_family_line_from_a_member_record_is_not_repeated_for_a_guest(self):
        # Gus is Cur's father. His timeline would say "son Cur married Ann";
        # with Gus on the wedding, the attended line says it once.
        self._source('s-4444444444', 'Family bible',
                     _claim('c-1000000004', 'relationship', 'Gus is father of Cur', None,
                            persons=(GUEST, PID),
                            roles=f'{{parent: [{GUEST}], child: [{PID}]}}')
                     + _claim('c-1000000005', 'birth', 'Gus born 1820', '1820',
                              persons=(GUEST,)))
        self._index()
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        for a, rel, b in ((GUEST, 'child', PID), (PID, 'parent', GUEST)):
            conn.execute('INSERT OR IGNORE INTO relationships(person_id, rel, other_id, '
                         'claim_id) VALUES (?,?,?,?)', (a, rel, b, 'c-1000000004'))
        conn.commit()
        conn.close()
        before = self._timeline(GUEST)
        self.assertTrue(self._lines(before, '- family:'), before)
        self._wedding(people=(PID, WIFE, GUEST))
        self._index()
        conn = sqlite3.connect(self.root / '.cache' / 'index.sqlite')
        for a, rel, b in ((GUEST, 'child', PID), (PID, 'parent', GUEST)):
            conn.execute('INSERT OR IGNORE INTO relationships(person_id, rel, other_id, '
                         'claim_id) VALUES (?,?,?,?)', (a, rel, b, 'c-1000000004'))
        conn.commit()
        conn.close()
        after = self._timeline(GUEST)
        self.assertEqual(self._lines(after, 'family:'), [], after)
        self.assertEqual(len(self._lines(after, '- attended:')), 1, after)


    def test_disputed_wedding_never_reads_settled(self):
        # The owner turned down both records of the wedding: the event line
        # must not read as a settled fact.
        self._park('c-1000000001', 'c-1000000002', status='disputed')
        self._wedding()
        self._index()
        line = self._lines(self._timeline(), EVENT)[0]
        self.assertTrue(line.endswith('[unconfirmed]'), line)

    def _park(self, *cids, confidence=None, status='suggested'):
        # The owner looked at these records but has not settled them yet.
        for path in (self.root / 'sources' / 'newspapers').glob('*.md'):
            text = path.read_text(encoding='utf-8')
            for cid in cids:
                if f'id: {cid}\n' in text:
                    head, _, tail = text.partition(f'id: {cid}\n')
                    block, sep, rest = tail.partition('  notes: x.')
                    if confidence:
                        block = block.replace('confidence: medium', f'confidence: {confidence}')
                    else:
                        block = block.replace('status: accepted', f'status: {status}')
                    text = head + f'id: {cid}\n' + block + sep + rest
            path.write_text(text, encoding='utf-8')

    def test_parked_wedding_stays_marked_unconfirmed(self):
        # Both records of the wedding are parked: gathering them into one
        # event must not make the wedding read as settled.
        self._park('c-1000000001', 'c-1000000002')
        self._wedding()
        self._index()
        line = self._lines(self._timeline(), EVENT)[0]
        self.assertTrue(line.endswith('[unconfirmed - parked 2026-01-01]'), line)

    def test_low_confidence_wedding_keeps_its_mark(self):
        self._park('c-1000000001', 'c-1000000002', confidence='low')
        self._wedding()
        self._index()
        line = self._lines(self._timeline(), EVENT)[0]
        self.assertTrue(line.endswith('[low confidence]'), line)

    def test_one_settled_record_makes_the_wedding_settled(self):
        self._park('c-1000000002')
        self._wedding()
        self._index()
        line = self._lines(self._timeline(), EVENT)[0]
        self.assertNotIn('[unconfirmed', line)
        self.assertNotIn('[low confidence]', line)

    def test_a_man_dead_before_the_wedding_did_not_attend_it(self):
        # The notice names Gus as "the late" father of the groom. He died in
        # 1850, so his timeline must not say he attended an 1871 wedding; the
        # notice keeps its own line on his timeline instead.
        self._source('s-4444444444', 'Death register',
                     _claim('c-1000000005', 'death', 'Gus died', '1850', persons=(GUEST,)))
        self._wedding()
        self._index()
        text = self._timeline(GUEST)
        self.assertEqual(self._lines(text, '- attended:'), [], text)
        self.assertEqual(len(self._lines(text, 'Gus witnessed')), 1, text)
        res = views.run_draft_queue(self.root, person_id=GUEST)
        if res.changed:
            self.assertNotIn(EVENT, Path(res.changed[0]).read_text(encoding='utf-8'))


class SourcesIndexEventTests(_EventViewsBase):
    def test_source_line_names_its_event(self):
        self._wedding()
        self._index()
        views.run_sources_index(self.root, person_id=PID)
        text = self.profile.read_text(encoding='utf-8')
        notice = [ln for ln in text.splitlines() if NOTICE in ln and ln.startswith('- ')]
        self.assertEqual(len(notice), 1, text)
        self.assertIn(f'(event: [[{EVENT}|Hartley-Reed wedding]])', notice[0])
        census = [ln for ln in text.splitlines() if CENSUS in ln and ln.startswith('- ')]
        self.assertNotIn('event:', census[0])

    def test_wikitree_does_not_publish_the_event_note(self):
        # The owner marks the wedding restricted and exports Cur to WikiTree.
        # The Sources list in his profile names the event; WikiTree ignores
        # events (SPEC §21a), so the title must not reach the public page.
        import wikitree
        self._wedding(restricted=True)
        self._index()
        views.run_sources_index(self.root, person_id=PID)
        self.assertIn('Hartley-Reed wedding', self.profile.read_text(encoding='utf-8'))
        self._index()
        payload = wikitree._wikitree_payload(self.root, PID)
        self.assertEqual(payload['status'], 'ok', payload)
        self.assertNotIn('Hartley-Reed wedding', payload['text'])
        self.assertNotIn(EVENT, payload['text'])
        self.assertNotIn('(event:', payload['text'])


class DraftQueueEventTests(_EventViewsBase):
    def _queue(self) -> str:
        res = views.run_draft_queue(self.root, person_id=PID)
        return Path(res.changed[0]).read_text(encoding='utf-8')

    def test_queue_lists_events_the_biography_does_not_link(self):
        self._wedding()
        self._index()
        text = self._queue()
        self.assertIn('## Events', text)
        self.assertIn(f'[[{EVENT}|Hartley-Reed wedding]]', text)

    def test_linked_event_leaves_the_queue(self):
        self._wedding()
        self.profile.write_text(
            self.profile.read_text(encoding='utf-8')
            + f'\nCur married Ann at the [[{EVENT}|Hartley-Reed wedding]].\n',
            encoding='utf-8')
        self._index()
        # The Sources list names the event too; that is not the biography.
        views.run_sources_index(self.root, person_id=PID)
        self._index()
        self.assertNotIn(EVENT, self._queue())

    def test_sources_list_mention_is_not_a_biography_link(self):
        self._wedding()
        self._index()
        views.run_sources_index(self.root, person_id=PID)
        self._index()
        self.assertIn(EVENT, self._queue())


if __name__ == '__main__':
    unittest.main()
