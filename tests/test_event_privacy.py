"""
test_event_privacy.py - the one reader that decides what a shared copy shows
of an event (SPEC §21a, plan 20 step 6a).

When the owner gathers his grandfather's funeral into one record, the family
site may show it, but never with his living cousin's name on it, never with a
photo of her, and never at all when the event is hers. These tests are the
plan's sixteen privacy fixtures, written before the reader, plus the
invariants: a withheld event leaves nothing a page could count, and nothing
in a public view would be withheld on its own.

The site-side rules come from a real `_SiteBuilder` over a tiny archive
(`_SiteBuilder.event_privacy_rules`), so the reader is tested against the
predicates the site already uses for photos, sources and claims, not against
copies of them. The packet's come from packet.py (`_packet_event_rules`),
and an end-to-end `fha packet` run checks what its `events.md` holds.
"""

from __future__ import annotations

import json
import dataclasses
import importlib.util
import itertools
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import index as index_mod  # noqa: E402
import lint  # noqa: E402
import packet  # noqa: E402
from _lib import (  # noqa: E402
    EVENT_AUDIENCE_PACKET, EVENT_WITHHELD, LIVING_PERSON_LABEL,
    RESTRICTED_PERSON_LABEL, EventPrivacyRules, PublicEvent, event_privacy_rules,
    event_withheld_reason, load_fha_yaml, public_event_view, public_events, read_event,
    read_events,
)

# tools/site.py, loaded under its own name: `import site` is Python's own.
_spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
site_mod = importlib.util.module_from_spec(_spec)
sys.modules['fha_site'] = site_mod
_spec.loader.exec_module(site_mod)

# People. Thomas and Margaret have died; Livia and Leo are living; Una's
# living flag is unknown; Rosa asked to be left out; Beth asked by request.
THOMAS, MARGARET, LIVIA, ROSA, BETH, UNA, LEO = (
    'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd', 'p-eeeeeeeeee',
    'p-ffffffffff', 'p-gggggggggg')
NOTICE, OBIT, PHOTO, REUNION, SEALED = (
    's-1111111111', 's-2222222222', 's-3333333333', 's-4444444444', 's-5555555555')
MARRIAGE, BURIAL, GATHERING, SEALED_CLAIM = (
    'c-1111111111', 'c-2222222222', 'c-4444444444', 'c-5555555555')

E1, E2, E3, E4, E5, E6, E7, E8, E9, E10, E11, E12, E13, E14 = (
    'e-1111111111', 'e-2222222222', 'e-3333333333', 'e-4444444444', 'e-5555555555',
    'e-6666666666', 'e-7777777777', 'e-8888888888', 'e-9999999999', 'e-aaaaaaaaaa',
    'e-bbbbbbbbbb', 'e-cccccccccc', 'e-dddddddddd', 'e-eeeeeeeeee')
E_MARKED, E_DNA, E_BYREQ_EVENT, E_NO_EVIDENCE, E_UNREADABLE, E_UNKNOWN_ATT, E_FENCED = (
    'e-ffffffffff', 'e-gggggggggg', 'e-hhhhhhhhhh', 'e-jjjjjjjjjj', 'e-kkkkkkkkkk',
    'e-mmmmmmmmmm', 'e-nnnnnnnnnn')
E_TITLE_LINK, E_SPACED, E_NOBODY_LINK = 'e-pppppppppp', 'e-qqqqqqqqqq', 'e-rrrrrrrrrr'


def _person(root: Path, pid: str, name: str, *, living: str = 'false', extra: str = '') -> None:
    first, last = name.lower().split()
    (root / 'people' / f'{last}__{first}_{pid}.md').write_text(
        f'---\nid: {pid}\nname: {name}\nliving: {living}\ntier: curated\n{extra}---\n\n'
        f'# {name}\n', encoding='utf-8')


def _claim(cid: str, ctype: str, persons: list[str], roles: str, date: str) -> str:
    return (f'- id: {cid}\n  type: {ctype}\n  value: {ctype}\n'
            f'  persons: [{", ".join(persons)}]\n  roles: {roles}\n  date: {date}\n'
            '  status: accepted\n  reviewed: 2026-01-01\n'
            '  information: primary\n  evidence: direct\n')


def _source(root: Path, sid: str, title: str, stype: str, people: list[str],
            claims: str = '', extra: str = '') -> None:
    folder = root / 'sources' / stype
    folder.mkdir(parents=True, exist_ok=True)
    people_yaml = ''.join(f'\n  - "[[{p}]]"' for p in people)
    text = (f'---\nid: {sid}\naliases: [{sid}]\ntitle: {title}\nsource_type: {stype}\n'
            f'people:{people_yaml or " []"}\n{extra}---\n\n# {title}\n')
    if claims:
        text += f'\n## Claims\n```yaml\n{claims}```\n'
    (folder / f'{title.lower().replace(" ", "-")}_{sid}.md').write_text(text, encoding='utf-8')


def _links(ids) -> str | None:
    if ids is None:
        return None
    return ''.join(f'\n  - "[[{i}]]"' for i in ids)


def _event(root: Path, eid: str, *, kind: str, subjects, people=(), sources=(),
           claims=(), story: str = '', extra: str = '', title: str | None = None) -> Path:
    fields = {
        'id': eid,
        'aliases': f'\n  - {eid}',
        'title': title or f'Event {eid}',
        'kind': kind,
        'date': '1900',
        'subjects': subjects if isinstance(subjects, str) else _links(subjects),
        'people': _links(people) if people else None,
        'sources': _links(sources) if sources else None,
        'claims': _links(claims) if claims else None,
        'created': '2026-11-29',
    }
    lines = ['---'] + [f'{k}: {v}' for k, v in fields.items() if v is not None]
    if extra:
        lines.append(extra.rstrip('\n'))
    lines += ['---', '']
    path = root / 'events' / f'event_{eid}.md'
    path.write_text('\n'.join(lines) + '\n> Purpose block.\n\n'
                    f'## Story\n{story}\n\n## Notes\nNever published.\n', encoding='utf-8')
    return path


def build_fixture_archive(root: Path) -> None:
    """The sixteen fixtures' archive: seven people, five sources, one event
    file per fixture (and a few more for the withhold-whole rules)."""
    (root / 'fha.yaml').write_text('roots:\n  documents: documents\n', encoding='utf-8')
    for folder in ('people', 'places', 'events'):
        (root / folder).mkdir()
    (root / 'places' / 'places.yaml').write_text('[]\n', encoding='utf-8')
    _person(root, THOMAS, 'Thomas Hartley')
    _person(root, MARGARET, 'Margaret Cole')
    _person(root, LIVIA, 'Livia Hartley', living='true')
    _person(root, ROSA, 'Rosa Hartley', extra='restricted: true\n')
    _person(root, BETH, 'Beth Hartley', extra='restricted: by-request\n')
    _person(root, UNA, 'Una Hartley', living='unknown')
    _person(root, LEO, 'Leo Hartley', living='true')

    _source(root, NOTICE, 'Marriage notice', 'newspaper', [THOMAS, MARGARET],
            _claim(MARRIAGE, 'marriage', [THOMAS, MARGARET],
                   f'{{spouse: [{THOMAS}, {MARGARET}]}}', '1871-02-14'))
    _source(root, OBIT, 'Obituary', 'newspaper', [THOMAS],
            _claim(BURIAL, 'burial', [THOMAS], f'{{deceased: [{THOMAS}]}}', '1920-05'))
    # A photograph of Thomas with his living granddaughter (fixture 14).
    _source(root, PHOTO, 'Garden photo', 'photo', [THOMAS, LIVIA])
    # A newspaper item on the reunion, naming Thomas (fixture 8).
    _source(root, REUNION, 'Reunion notice', 'newspaper', [THOMAS],
            _claim(GATHERING, 'event', [THOMAS], f'{{subject: [{THOMAS}]}}', '1985-07'))
    # A sealed record: a restricted source and claim.
    _source(root, SEALED, 'Sealed letter', 'letter', [MARGARET],
            _claim(SEALED_CLAIM, 'residence', [MARGARET], f'{{subject: [{MARGARET}]}}', '1890'),
            extra='restricted: true\n')

    # 1. Everyone deceased.
    _event(root, E1, kind='wedding', subjects=[THOMAS, MARGARET], people=[THOMAS, MARGARET],
           sources=[NOTICE], claims=[MARRIAGE], title='Hartley-Cole wedding',
           story=f'[[{THOMAS}|Thomas]] married [[{MARGARET}|Margaret]] [[{NOTICE}]].')
    # 2. Deceased subject, a living attendee linked in the story.
    _event(root, E2, kind='funeral', subjects=[THOMAS], people=[THOMAS, LIVIA],
           sources=[OBIT], claims=[BURIAL],
           story=f'[[{LIVIA}|Livia Hartley]] spoke for [[{THOMAS}|Thomas]] [[{OBIT}]].')
    # 3. One living subject.
    _event(root, E3, kind='birthday', subjects=[LIVIA], people=[LIVIA], sources=[OBIT])
    # 4. One restricted subject.
    _event(root, E4, kind='wedding', subjects=[ROSA], people=[ROSA], sources=[OBIT])
    # 5. A restricted attendee.
    _event(root, E5, kind='memorial', subjects=[THOMAS], people=[THOMAS, ROSA],
           sources=[OBIT], story=f'[[{ROSA}|Rosa]] laid the wreath [[{OBIT}]].')
    # 6. A by-request attendee linked in the story.
    _event(root, E6, kind='memorial', subjects=[THOMAS], people=[THOMAS, BETH],
           sources=[OBIT], story=f'[[{BETH}|Beth]] sang [[{OBIT}]].')
    # 7. `subjects:` blank.
    _event(root, E7, kind='visit', subjects=None, people=[THOMAS], sources=[OBIT])
    # 8. `subjects: none`, living and deceased mixed, with a source.
    _event(root, E8, kind='reunion', subjects='none', people=[THOMAS, LIVIA],
           sources=[REUNION], claims=[GATHERING],
           story=f'[[{THOMAS}|Thomas]] and [[{LIVIA}|Livia]] posed [[{REUNION}]].')
    # 9. `subjects: none`, everyone living.
    _event(root, E9, kind='reunion', subjects='none', people=[LIVIA, LEO], sources=[OBIT])
    # 10. `subjects: none` on a birthday.
    _event(root, E10, kind='Birthday', subjects='none', people=[THOMAS], sources=[OBIT])
    # 11. A living attendee's full name typed as plain text.
    _event(root, E11, kind='funeral', subjects=[THOMAS], people=[THOMAS, LIVIA],
           sources=[OBIT], story=f'Livia Hartley read the eulogy [[{OBIT}]].')
    # 12. A name in `subjects:` that names nobody.
    _event(root, E12, kind='funeral', subjects=f'\n  - "[[{THOMAS}]]"\n  - "[[Mary Nobody]]"',
           people=[THOMAS], sources=[OBIT])
    # 13. A damaged AI-DRAFT marker in the story.
    _event(root, E13, kind='funeral', subjects=[THOMAS], people=[THOMAS], sources=[OBIT],
           story=f'Thomas was buried [[{OBIT}]]. <!-- AI-DRAFT by agent, never closed')
    # 14. Only a photo, and it shows a living person.
    _event(root, E14, kind='party', subjects=[THOMAS], people=[THOMAS], sources=[PHOTO])

    # The other withhold-whole rules of SPEC §21a.
    _event(root, E_MARKED, kind='funeral', subjects=[THOMAS], people=[THOMAS],
           sources=[OBIT], extra='restricted: true')
    _event(root, E_DNA, kind='visit', subjects=[THOMAS], people=[THOMAS],
           sources=[OBIT], extra='restricted: dna')
    _event(root, E_BYREQ_EVENT, kind='visit', subjects=[THOMAS], people=[THOMAS],
           sources=[OBIT], extra='restricted: by-request')
    _event(root, E_NO_EVIDENCE, kind='reunion', subjects='none', people=[THOMAS],
           sources=[SEALED], claims=[SEALED_CLAIM])
    (root / 'events' / f'event_{E_UNREADABLE}.md').write_text(
        f'---\nid: {E_UNREADABLE}\ntitle: [unclosed\n---\n', encoding='utf-8')
    _event(root, E_UNKNOWN_ATT, kind='funeral', subjects=[THOMAS], people=[THOMAS, UNA],
           sources=[OBIT], story=f'[[Una Hartley]] and [[{UNA}]] came; so did {UNA}.')
    _event(root, E_FENCED, kind='funeral', subjects=[THOMAS], people=[THOMAS], sources=[OBIT],
           story=(f'Thomas was buried in May [[{OBIT}]].\n\n'
                  'A guess about the hymn. <!-- AI-DRAFT by agent on 2026-11-29 -->\n\n'
                  '<!-- private -->His niece wept.<!-- /private -->\n\nThe end.'))

    # Links the owner may write that must still be anonymized: a living name
    # linked in the title (lint W180 tells him to link it), spaces around the
    # pipe, and a name link to no record whose display is a living name.
    _event(root, E_TITLE_LINK, kind='funeral', subjects=[THOMAS], people=[THOMAS, LIVIA],
           sources=[OBIT], title=f'"[[{LIVIA}|Livia Hartley]] says goodbye to Thomas"')
    _event(root, E_SPACED, kind='funeral', subjects=[THOMAS], people=[THOMAS],
           sources=[OBIT],
           story=(f'[[{LIVIA} | Livia Hartley]] read, [[ {ROSA} |Rosa]] laid the wreath '
                  f'and [[ {BETH} ]] sang [[{OBIT}]].'))
    _event(root, E_NOBODY_LINK, kind='funeral', subjects=[THOMAS], people=[THOMAS],
           sources=[OBIT], story=f'[[Nobody Here|Livia Hartley]] spoke [[{OBIT}]].')


def site_event_rules(builder) -> EventPrivacyRules:
    """The site's own rules for the shared reader, built by the site itself
    (`_SiteBuilder.event_privacy_rules`), the one place they are assembled."""
    return builder.event_privacy_rules()


class _FixtureArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.root = Path(cls._tmp.name)
        build_fixture_archive(cls.root)
        cls.extend_archive(cls.root)
        cls.cfg = load_fha_yaml(cls.root)
        index_mod.build_index(cls.root, cls.cfg)
        cls.conn = sqlite3.connect(str(cls.root / '.cache' / 'index.sqlite'))
        cls.addClassCleanup(cls.conn.close)
        cls.conn.row_factory = sqlite3.Row
        cls.builder = site_mod._SiteBuilder(cls.conn, cls.root, cls.cfg,
                                            cls.root / '.cache' / 'site', linked=False)
        cls.addClassCleanup(cls.builder.close)
        cls.builder.prepare()
        cls.rules = site_event_rules(cls.builder)
        cls.findings, _reg = lint._run_lint_core(cls.root, cls.cfg)

    @classmethod
    def extend_archive(cls, root: Path) -> None:
        """A subclass's additions to the fixture archive, before it is indexed."""

    def event(self, eid: str):
        return read_event(self.root / 'events' / f'event_{eid}.md')

    def view(self, eid: str, **kw):
        return public_event_view(self.event(eid), self.rules, **kw)

    def lint_codes(self, eid: str) -> set[str]:
        return {f.code for f in self.findings if eid in str(f.path)}

    def assertView(self, eid: str, **fields) -> None:
        """The whole public view, every field: a funeral of Thomas with the
        obituary, unless `fields` says otherwise."""
        want = dict(id=eid, title=f'Event {eid}', kind='funeral', date='1900', place=None,
                    place_written=None, group=False, subjects=(THOMAS,), people=(THOMAS,),
                    story='', sources=(OBIT,), claims=(), photos=(), created='2026-11-29')
        want.update(fields)
        self.assertEqual(self.view(eid), PublicEvent(**want))


class SitePrivacyFixtureTests(_FixtureArchive):
    """Plan 20's fixtures 1-14, through the site's own rules."""

    def test_01_everyone_deceased_shows_the_whole_event(self) -> None:
        self.assertView(E1, title='Hartley-Cole wedding', kind='wedding',
                        subjects=(THOMAS, MARGARET), people=(THOMAS, MARGARET),
                        story=f'[[{THOMAS}|Thomas]] married [[{MARGARET}|Margaret]] '
                              f'[[{NOTICE}]].',
                        sources=(NOTICE,), claims=(MARRIAGE,))

    def test_02_living_attendee_left_off_and_anonymized(self) -> None:
        self.assertView(E2, story=f'{LIVING_PERSON_LABEL} spoke for [[{THOMAS}|Thomas]] '
                                  f'[[{OBIT}]].', claims=(BURIAL,))
        self.assertEqual(LIVING_PERSON_LABEL, '[Living Person]')

    def test_03_living_subject_withholds_the_event(self) -> None:
        # The member claims still show as their own lines (step 6b's timeline).
        self.assertIs(self.view(E3), EVENT_WITHHELD)

    def test_04_restricted_subject_withholds_the_event(self) -> None:
        self.assertIs(self.view(E4), EVENT_WITHHELD)

    def test_05_restricted_attendee_left_off_and_anonymized(self) -> None:
        self.assertView(E5, kind='memorial',
                        story=f'{RESTRICTED_PERSON_LABEL} laid the wreath [[{OBIT}]].')
        self.assertEqual(RESTRICTED_PERSON_LABEL, '[Restricted Person]')

    def test_06_by_request_attendee_anonymized_and_lint_warns(self) -> None:
        self.assertView(E6, kind='memorial', story=f'{RESTRICTED_PERSON_LABEL} sang [[{OBIT}]].')
        self.assertIn('W181', self.lint_codes(E6))

    def test_07_blank_subjects_withholds_the_event(self) -> None:
        self.assertIs(self.view(E7), EVENT_WITHHELD)

    def test_08_group_event_with_living_and_deceased_is_shown(self) -> None:
        self.assertView(E8, kind='reunion', group=True, subjects=(),
                        story=f'[[{THOMAS}|Thomas]] and {LIVING_PERSON_LABEL} posed '
                              f'[[{REUNION}]].',
                        sources=(REUNION,), claims=(GATHERING,))

    def test_09_group_event_of_living_people_withheld(self) -> None:
        self.assertIs(self.view(E9), EVENT_WITHHELD)

    def test_10_none_on_a_birthday_withheld_and_lint_warns(self) -> None:
        self.assertIs(self.view(E10), EVENT_WITHHELD)
        self.assertIn('W179', self.lint_codes(E10))

    def test_11_typed_name_ships_as_written_and_lint_warns(self) -> None:
        self.assertView(E11, story=f'Livia Hartley read the eulogy [[{OBIT}]].')
        self.assertIn('W180', self.lint_codes(E11))

    def test_12_unresolved_subject_withholds_the_event(self) -> None:
        self.assertIs(self.view(E12), EVENT_WITHHELD)

    def test_13_damaged_draft_marker_withholds_the_story_only(self) -> None:
        self.assertView(E13, story=None)

    def test_14_only_a_photo_of_a_living_person_withholds_the_event(self) -> None:
        self.assertNotIn(PHOTO, self.builder.source_pages)
        self.assertIs(self.view(E14), EVENT_WITHHELD)


class WithholdWholeRuleTests(_FixtureArchive):
    """SPEC §21a's other reasons to keep an event home."""

    def test_any_restricted_marker_withholds(self) -> None:
        for eid in (E_MARKED, E_DNA, E_BYREQ_EVENT):
            with self.subTest(eid):
                self.assertIs(self.view(eid), EVENT_WITHHELD)

    def test_no_public_member_record_withholds(self) -> None:
        self.assertIs(self.view(E_NO_EVIDENCE), EVENT_WITHHELD)

    def test_unreadable_file_withholds(self) -> None:
        self.assertIs(self.view(E_UNREADABLE), EVENT_WITHHELD)

    def test_reason_is_for_the_owner_only(self) -> None:
        self.assertIsNone(event_withheld_reason(self.event(E1), self.rules))
        self.assertIn('living', event_withheld_reason(self.event(E3), self.rules))
        self.assertIn('subjects', event_withheld_reason(self.event(E7), self.rules))

    def test_unknown_attendee_reads_as_living_by_link_name_and_bare_id(self) -> None:
        self.assertView(E_UNKNOWN_ATT,
                        story=f'{LIVING_PERSON_LABEL} and {LIVING_PERSON_LABEL} came; '
                              f'so did {LIVING_PERSON_LABEL}.')

    def test_drafts_and_private_fences_are_cut(self) -> None:
        # A draft runs back to the last heading or marker, so the paragraph
        # above it goes too (§16c, failing closed); the text after survives.
        self.assertView(E_FENCED, story='The end.')


class LinkFormTests(_FixtureArchive):
    """Ways an owner may link a living or restricted relative that must still
    come out anonymized: in the title, with spaces around the pipe, and as a
    name link to no record whose display text is a living person's name."""

    def test_a_linked_living_name_in_the_title_is_anonymized(self) -> None:
        # Lint W180 tells the owner to link a living name typed in the title;
        # once he does, the shared title must not still carry it.
        self.assertView(E_TITLE_LINK, title=f'{LIVING_PERSON_LABEL} says goodbye to Thomas')
        self.assertNotIn('W180', self.lint_codes(E_TITLE_LINK))

    def test_spaces_around_the_pipe_do_not_slip_a_name_through(self) -> None:
        self.assertView(E_SPACED, story=(
            f'{LIVING_PERSON_LABEL} read, {RESTRICTED_PERSON_LABEL} laid the wreath '
            f'and {RESTRICTED_PERSON_LABEL} sang [[{OBIT}]].'))
        # ...and lint still sees the by-request link (W181).
        self.assertIn('W181', self.lint_codes(E_SPACED))

    def test_a_name_link_to_no_record_showing_a_living_name(self) -> None:
        self.assertView(E_NOBODY_LINK, story=f'{LIVING_PERSON_LABEL} spoke [[{OBIT}]].')


class OneDeciderTests(_FixtureArchive):
    """Invariant 3: a surface hands the reader its own rules, but a lax one
    cannot open what the index already says is private."""

    def test_the_site_builds_its_own_rules(self) -> None:
        self.assertIsInstance(self.builder.event_privacy_rules(), EventPrivacyRules)

    def test_a_lax_surface_cannot_publish_a_living_or_unknown_person(self) -> None:
        lax = event_privacy_rules(
            self.conn, person_living=lambda _pid: False, person_restriction=lambda _pid: None,
            claim_public=lambda _cid: True, source_public=lambda _sid: True,
            alias_map=self.builder.alias_map, alias_candidates=self.builder._alias_candidates)
        self.assertIs(public_event_view(self.event(E3), lax), EVENT_WITHHELD)
        self.assertIs(public_event_view(self.event(E9), lax), EVENT_WITHHELD)
        self.assertIs(public_event_view(self.event(E_NO_EVIDENCE), lax), EVENT_WITHHELD)
        view = public_event_view(self.event(E2), lax)
        self.assertEqual(view.people, (THOMAS,))
        self.assertNotIn('Livia', view.story)
        unknown = public_event_view(self.event(E_UNKNOWN_ATT), lax)
        self.assertEqual(unknown.people, (THOMAS,))
        self.assertNotIn(UNA, unknown.story)

    @staticmethod
    def _example_views(funeral_claim: bool) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            if not funeral_claim:
                path = root / 'events' / 'james-bradford-funeral_e-p2kzccfeth.md'
                text = path.read_text(encoding='utf-8')
                cut = 'claims:\n  - "[[c-fe0000004d]]"\n'
                assert cut in text
                path.write_text(text.replace(cut, '', 1), encoding='utf-8')
            cfg = load_fha_yaml(root)
            index_mod.build_index(root, cfg)
            conn = sqlite3.connect(str(root / '.cache' / 'index.sqlite'))
            conn.row_factory = sqlite3.Row
            builder = site_mod._SiteBuilder(conn, root, cfg, root / '.cache' / 'site',
                                            linked=False)
            try:
                builder.prepare()
                return public_events(read_events(root), site_event_rules(builder))
            finally:
                builder.close()
                conn.close()

    def test_example_funeral_without_its_burial_claim_still_shows(self) -> None:
        # The funeral's only record is an obituary naming Jim's living wife
        # and son; it keeps its page for Jim's own facts (SPEC 21), so the
        # funeral shows by it even without the burial claim, still without
        # the living. The reunion, with no record at all, stays home.
        views = self._example_views(False)
        self.assertEqual(sorted(views), ['e-5h4rq3mh5j', 'e-p2kzccfeth'])
        funeral = views['e-p2kzccfeth']
        self.assertEqual(funeral.sources, ('s-fe5678901f',))
        self.assertNotIn('Carol', funeral.story)
        self.assertNotIn('Alex', funeral.story)

    def test_example_archive_events(self) -> None:
        # As shipped, the funeral lists Jim's burial claim (not his death: a
        # death and a funeral are two happenings, so his death keeps its own
        # timeline line), and the example site shows its page without the
        # living (SPEC 21a).
        views = self._example_views(True)
        self.assertEqual(sorted(views), ['e-5h4rq3mh5j', 'e-p2kzccfeth'])
        funeral = views['e-p2kzccfeth']
        self.assertEqual(funeral.claims, ('c-fe0000004d',))
        self.assertEqual(funeral.people, ('p-2b3c4d5e6f',))
        self.assertEqual(funeral.sources, ('s-fe5678901f',))    # kept for Jim's facts (SPEC 21)
        self.assertEqual(funeral.story.count(LIVING_PERSON_LABEL), 2)
        self.assertNotIn('Carol', funeral.story)
        self.assertNotIn('Alex', funeral.story)


class NeverWidensTests(_FixtureArchive):
    """Invariant 1: nothing is public because it is on an event."""

    def test_every_member_in_a_public_view_is_public_on_its_own(self) -> None:
        views = public_events(read_events(self.root), self.rules)
        self.assertTrue(views)
        for eid, view in views.items():
            with self.subTest(eid):
                for sid in view.sources:
                    self.assertIn(sid, self.builder.source_pages)
                for cid in view.claims:
                    row = self.conn.execute('SELECT status, source_id FROM claims WHERE id = ?',
                                            (cid,)).fetchone()
                    self.assertEqual(row['status'], 'accepted')
                    self.assertTrue(self.builder._claim_row_is_publishable(
                        cid, row['source_id'], row['status']))
                for _sid, path in view.photos:
                    self.assertTrue(self.builder._photo_is_public(path))
                for pid in view.people + view.subjects:
                    self.assertFalse(self.builder._pid_is_redacted(pid))

    def test_reader_keeps_only_what_each_rule_passes(self) -> None:
        # Every combination of the surface saying yes or no to the two
        # sources, the claim and the photo: the view never holds one it said
        # no to, and an event with nothing public left is withheld.
        ev = self.event(E1)
        ev.sources = [NOTICE, PHOTO]
        members = [NOTICE, PHOTO, MARRIAGE, 'photo.jpg']
        for yes in itertools.product((False, True), repeat=4):
            allowed = {m for m, ok in zip(members, yes) if ok}
            rules = dataclasses.replace(
                self.rules,
                claim_public=allowed.__contains__,
                source_public=allowed.__contains__,
                source_photos=lambda sid: ['photo.jpg'] if sid == PHOTO else [],
                photo_public=allowed.__contains__)
            with self.subTest(allowed=sorted(allowed)):
                view = public_event_view(ev, rules)
                if view is EVENT_WITHHELD:
                    continue
                self.assertTrue(set(view.sources) <= allowed)
                self.assertTrue(set(view.claims) <= allowed)
                self.assertTrue({p for _s, p in view.photos} <= allowed)
                self.assertTrue(set(view.sources) <= {NOTICE, PHOTO})
                # A photo source whose every picture is withheld cannot keep
                # an event alive on its own (fixture 14).
                if not view.claims and NOTICE not in view.sources:
                    self.assertTrue(view.photos)


FAIRVIEW = 'l-aaaaaaaaaa'
LETTER, LETTER_CLAIM = 's-6666666666', 'c-6666666666'
E_FALLBACK = 'e-sssssssss0'
SECRET_TITLE = "Livia's surprise party"
# As a page or a list would hold it: typed, curled on the way out, or escaped.
SECRET_TITLE_FORMS = (SECRET_TITLE, 'Livia’s surprise party', 'Livia&#39;s surprise party',
                      'Livia\\u2019s surprise party')


class _BuiltSite(_FixtureArchive):
    """The fixture archive built into a real shared site (`fha site`), with
    search, the calendar panel and "What's new" switched on. Thomas's
    biography links a shown event, a withheld one by its typed words and a
    withheld one bare; the wedding (fixture 1) and a withheld event about
    living Livia are both at Fairview; a withheld event's member claim falls
    back to its own line (invariant 2)."""

    @classmethod
    def extend_archive(cls, root: Path) -> None:
        (root / 'fha.yaml').write_text(
            'roots:\n  documents: documents\nsite:\n  search: true\n  calendar: true\n'
            '  whats_new: true\n', encoding='utf-8')
        (root / 'places' / 'places.yaml').write_text(
            f'- id: {FAIRVIEW}\n  name: Fairview\n', encoding='utf-8')
        for eid, title in ((E1, None), (E3, SECRET_TITLE)):
            path = root / 'events' / f'event_{eid}.md'
            text = path.read_text(encoding='utf-8').replace(
                'date: 1900\n', f'date: 1900\nplace: "[[{FAIRVIEW}]]"\n', 1)
            if title:
                text = text.replace(f'title: Event {eid}\n', f'title: {title}\n', 1)
            path.write_text(text, encoding='utf-8')
        _source(root, LETTER, 'Letter home', 'letter', [THOMAS],
                _claim(LETTER_CLAIM, 'residence', [THOMAS], f'{{subject: [{THOMAS}]}}',
                       '1910-04'))
        _event(root, E_FALLBACK, kind='visit', subjects=[LIVIA], people=[THOMAS, LIVIA],
               sources=[LETTER], claims=[LETTER_CLAIM], title=SECRET_TITLE)
        thomas = root / 'people' / f'hartley__thomas_{THOMAS}.md'
        thomas.write_text(thomas.read_text(encoding='utf-8') + (
            f'\n## Biography\nHe married at [[{E1}|the wedding]] [[{NOTICE}]]. '
            f'He went to [[{E3}|a party]] and to [[{E9}]]. Then home.\n\n'
            # Obsidian mode writes an event link with its code as the text.
            f'Recall [[event_{E1}|{E1}]] and [[event_{E3}|{E3}]] too.\n'), encoding='utf-8')

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.out = cls.root / '.cache' / 'site'
        cls.pages = cls.builder.run()
        cls.files = {p.relative_to(cls.out).as_posix(): p.read_text(encoding='utf-8')
                     for p in cls.out.rglob('*')
                     if p.is_file() and p.suffix in ('.html', '.js', '.json')}

    def page(self, rel: str) -> str:
        return self.files[rel]

    def event_page(self, eid: str) -> str:
        return self.page(f'events/{eid}.html')


class SiteEventPageTests(_BuiltSite):
    """Plan 20 fixtures 1, 2, 3, 8, 13 and 14 on a built site."""

    def test_01_full_page_for_an_event_of_the_dead(self) -> None:
        page = self.event_page(E1)
        self.assertRegex(page, r'<h1(?: class="has-symbol")?>(?:<img class="page-symbol[^>]*>)?Hartley-Cole wedding</h1>')
        self.assertIn(f'href="../persons/{THOMAS}.html">Thomas Hartley</a>', page)
        self.assertIn(f'href="../persons/{MARGARET}.html">Margaret Cole</a>', page)
        self.assertIn('married', page)
        self.assertIn(f'href="../sources/{NOTICE}.html"', page)
        self.assertIn(f'href="../places/{FAIRVIEW}.html">Fairview</a>', page)

    def test_02_living_guest_left_off_and_anonymized(self) -> None:
        page = self.event_page(E2)
        self.assertNotIn('Livia', page)
        self.assertNotIn(LIVIA, page)
        self.assertIn(f'{LIVING_PERSON_LABEL} spoke for', page)
        self.assertNotIn('Also there', page)     # no list holding only the hidden guest

    def test_03_event_of_a_living_person_has_no_page_and_its_claim_falls_back(self) -> None:
        self.assertNotIn(f'events/{E3}.html', self.files)
        self.assertNotIn(f'events/{E_FALLBACK}.html', self.files)
        thomas = self.page(f'persons/{THOMAS}.html')
        # The letter's residence claim, on a withheld event, falls back to
        # an ordinary record: no event line, the letter still in his Records.
        # A residence with no town makes no timeline row (TOOLING §12, "Life
        # at a glance: one row per fact"), so the timeline has no line for it.
        self.assertNotIn(E_FALLBACK, thomas)
        self.assertIn(f'href="../sources/{LETTER}.html"', thomas)
        self.assertNotRegex(thomas, r'<span class="tl-what">[^<]*Visit')

    def test_08_group_event_names_only_the_dead(self) -> None:
        page = self.event_page(E8)
        self.assertIn('Who was there', page)
        self.assertIn(f'href="../persons/{THOMAS}.html"', page)
        self.assertNotIn('Livia', page)
        thomas = self.page(f'persons/{THOMAS}.html')
        self.assertIn(f'Attended <a href="../events/{E8}.html">', thomas)

    def test_13_damaged_draft_marker_drops_only_the_story(self) -> None:
        page = self.event_page(E13)
        self.assertNotIn('The story', page)
        self.assertNotIn('Thomas was buried', page)
        self.assertIn(f'href="../sources/{OBIT}.html"', page)

    def test_14_photo_of_a_living_person_keeps_the_event_home(self) -> None:
        self.assertNotIn(f'events/{E14}.html', self.files)

    def test_subject_timeline_has_one_line_in_place_of_the_records(self) -> None:
        thomas = self.page(f'persons/{THOMAS}.html')
        # His own wedding names his wife and opens the event (plan A).
        self.assertIn(f'<a href="../events/{E1}.html">Married Margaret Cole</a>', thomas)
        # The member claim is the event's line, never a line of its own
        # (its words, "marriage", after a date).
        self.assertNotRegex(thomas, r'(?:</time>|\b\d{4})</span><span class="tl-what">[Mm]arriage\b')

    def test_page_count_includes_event_pages(self) -> None:
        events = [k for k in self.files if k.startswith('events/')]
        self.assertEqual(len(events), len(self.builder.event_views))
        self.assertEqual(self.pages, self.builder._page_count())


class EventLinksInProseTests(_BuiltSite):
    """A biography's `[[e-…]]` links (SPEC §18, §21a): a shown event links to
    its page; a withheld one reads as the words typed, plain, never its stored
    title; a bare one is dropped cleanly."""

    def test_links_in_a_biography(self) -> None:
        thomas = self.page(f'persons/{THOMAS}.html')
        self.assertIn(f'<a href="../events/{E1}.html">the wedding</a>', thomas)
        self.assertIn('He went to a party and to. Then home.', thomas)
        # A link whose text is only the code: the public title, or nothing.
        self.assertIn(f'Recall <a href="../events/{E1}.html">Hartley-Cole wedding</a> and too.',
                      thomas)
        for title in SECRET_TITLE_FORMS:
            self.assertNotIn(title, thomas)
        self.assertNotIn(E3, thomas)
        self.assertNotIn(E9, thomas)
        self.assertNotIn('  ', thomas.split('He went to', 1)[1].split('</p>', 1)[0])

    def test_unlink_event_links_helper(self) -> None:
        from _lib import unlink_event_links
        self.assertEqual(unlink_event_links(f'At [[{E3}|the party]] [[{OBIT}]].'),
                         f'At the party [[{OBIT}]].')
        self.assertEqual(unlink_event_links(f'See [[{E3}]].'), 'See.')
        self.assertEqual(unlink_event_links(f'See [[{E3}]] and more.'), 'See and more.')
        self.assertEqual(unlink_event_links(f'[[{E3}]] They met.'), 'They met.')
        self.assertEqual(unlink_event_links(f'See [[party_{E3}|{E3}]].'), 'See.')
        self.assertEqual(unlink_event_links(f'At [[{E1}]].', lambda e: e == E1),
                         f'At [[{E1}]].')


class Fixture15WithheldLeavesNoTraceTests(_BuiltSite):
    """Fixture 15: a withheld event leaves no trace anywhere on the built
    site (search file, what's-new, calendar panel, place page, source page,
    person pages): no page, no link, no id, no title, and no count."""

    WITHHELD = (E3, E4, E7, E9, E10, E12, E14, E_MARKED, E_DNA, E_BYREQ_EVENT,
                E_NO_EVIDENCE, E_UNREADABLE)

    def test_no_withheld_event_appears_in_any_file(self) -> None:
        for rel, text in self.files.items():
            for eid in self.WITHHELD + (E_FALLBACK,):
                self.assertNotIn(eid, text, f'{eid} in {rel}')
            for title in SECRET_TITLE_FORMS:
                self.assertNotIn(title, text, rel)

    def test_the_events_index_lists_and_counts_only_the_shown_events(self) -> None:
        # The Events section of Stories & events (TOOLING 12) is one more
        # surface: one row per shown event, and no row, kind or decade
        # filter left behind by a withheld one.
        page = self.page('stories.html')
        section = re.search(r'<section id="events" class="section section-events stories-part"[^>]*>.*?</section>',
                            page, re.S).group(0)
        listed = re.findall(r'href="events/(e-[0-9a-z]{10})\.html"', section)
        self.assertEqual(sorted(listed), sorted(self.builder.event_views))
        self.assertNotIn('Livia', page)
        self.assertNotIn('data-value="visit"', page, 'the withheld visit leaves no kind filter')
        self.assertIn('url=stories.html#events', self.page('events.html'))
        self.assertIn('<a href="./stories.html">Stories &amp; events</a>', self.page('index.html'))

    def test_each_surface_shows_the_shown_events_only(self) -> None:
        href = f'events/{E1}.html'
        # The search file lists exactly the shown events.
        search = self.page('data/search-data.js')
        listed = set(re.findall(r'events/(e-[0-9a-z]{10})\.html', search))
        self.assertEqual(listed, set(self.builder.event_views))
        # What's new lists the wedding, in the month its record was made.
        self.assertIn(f'New event: <a href="{href}">', self.page('whats-new.html'))
        # The calendar panel points from the marriage to its page.
        text = self.page('data/calendar-data.js')
        data = json.loads(text[len('window.FHA_CALENDAR = '):].rstrip().rstrip(';'))
        self.assertIn(['Hartley-Cole wedding', href], data['pages'])
        self.assertTrue(any(len(e) > 5 for e in data['events']))
        # Fairview's page lists the wedding, not the withheld party there.
        place = self.page(f'places/{FAIRVIEW}.html')
        self.assertIn(f'../{href}', place)
        # Key facts and the timeline both link it; no other event is linked.
        self.assertEqual(set(re.findall(r'\.\./events/(e-[0-9a-z]{10})\.html', place)), {E1})
        # The notice's page names the wedding; the obituary's page lists the
        # shown events it belongs to and no more.
        self.assertIn(f'../{href}', self.page(f'sources/{NOTICE}.html'))
        obit = self.page(f'sources/{OBIT}.html')
        shown = {e for e, v in self.builder.event_views.items() if OBIT in v.sources}
        self.assertEqual(set(re.findall(r'\.\./events/(e-[0-9a-z]{10})\.html', obit)), shown)

    def test_withheld_page_is_removed_on_the_next_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_fixture_archive(root)
            cfg = load_fha_yaml(root)
            out = root / 'site'

            def build() -> set[str]:
                index_mod.build_index(root, cfg)
                result = site_mod.run_site(root, out)
                self.assertIn(result['status'], ('ok',))
                return {p.name for p in (out / 'events').glob('*.html')}

            self.assertIn(f'{E1}.html', build())
            path = root / 'events' / f'event_{E1}.md'
            path.write_text(path.read_text(encoding='utf-8').replace(
                'created:', 'restricted: true\ncreated:', 1), encoding='utf-8')
            self.assertNotIn(f'{E1}.html', build())

    def test_withheld_events_are_absent_from_the_public_set(self) -> None:
        views = public_events(read_events(self.root), self.rules)
        for eid in self.WITHHELD:
            self.assertNotIn(eid, views)
        self.assertEqual(set(views), {E1, E2, E5, E6, E8, E11, E13, E_UNKNOWN_ATT, E_FENCED,
                                      E_TITLE_LINK, E_SPACED, E_NOBODY_LINK})

    def test_withheld_is_a_bare_sentinel_and_a_view_counts_nothing_hidden(self) -> None:
        self.assertIsNone(EVENT_WITHHELD)
        names = {f.name for f in dataclasses.fields(PublicEvent)}
        self.assertEqual(names, {'id', 'title', 'kind', 'date', 'place', 'place_written',
                                 'group', 'subjects', 'people', 'story', 'sources',
                                 'claims', 'photos', 'created', 'series', 'summary'})


class Fixture16PacketTests(_FixtureArchive):
    """Fixture 16 at the reader, with packet.py's own rules for a packet
    about Thomas (`packet._packet_event_rules`, fed the sources and claims
    that packet ships under the same flags)."""

    def packet_rules(self, *, include_restricted: bool = False, include_dna: bool = False):
        flags = dict(include_restricted=include_restricted, include_dna=include_dna)
        ids = packet._source_ids_for_person(self.conn, [THOMAS])
        included, _excluded, _unreadable = packet._classify_sources(
            self.conn, self.root, ids, messages=[], **flags)
        plan, withheld = packet._source_copy_plan(
            self.conn, self.root, [r['id'] for r in included], **flags)
        shipped = {r['id'] for r in included} - {s for s, m in plan.items() if m == 'unsafe'}
        return packet._packet_event_rules(self.conn, self.root, shipped_sources=shipped,
                                          withheld_claims=withheld)

    def packet(self, eid: str, **kw):
        return public_event_view(self.event(eid), self.packet_rules(**kw),
                                 audience=EVENT_AUDIENCE_PACKET, **kw)

    def test_the_packet_builds_its_own_rules(self) -> None:
        self.assertIsInstance(self.packet_rules(), EventPrivacyRules)

    def test_a_restricted_attendee_marker_comes_from_her_own_record(self) -> None:
        # The index holds no `restricted:` for a person, so the packet's rules
        # read it from her file; one that cannot be read never opens.
        rules = self.packet_rules()
        self.assertEqual(rules.person_restriction(ROSA), 'plain')
        self.assertEqual(rules.person_restriction(BETH), 'by-request')
        self.assertIsNone(rules.person_restriction(THOMAS))
        path = self.root / self.conn.execute(
            'SELECT path FROM persons WHERE id = ?', (MARGARET,)).fetchone()[0]
        text = path.read_text(encoding='utf-8')
        try:
            path.write_text(text.replace('---\n', '', 1), encoding='utf-8')
            self.assertEqual(self.packet_rules().person_restriction(MARGARET), 'by-request')
        finally:
            path.write_text(text, encoding='utf-8')

    def test_a_source_the_packet_does_not_ship_never_reaches_an_event(self) -> None:
        # The sealed letter is Margaret's, not Thomas's, so his packet never
        # carries it, under any flag: the event cannot add it.
        for flags in ({}, {'include_restricted': True}):
            with self.subTest(**flags):
                self.assertIs(self.packet(E_NO_EVIDENCE, **flags), EVENT_WITHHELD)
        self.assertNotIn(SEALED, self.packet(E1).sources)

    def test_event_of_a_deceased_subject_is_packed(self) -> None:
        view = self.packet(E1)
        self.assertEqual(view.people, (THOMAS, MARGARET))

    def test_by_request_attendee_anonymized_under_every_flag(self) -> None:
        for flags in ({}, {'include_restricted': True},
                      {'include_restricted': True, 'include_dna': True}):
            with self.subTest(**flags):
                view = self.packet(E6, **flags)
                self.assertEqual(view.people, (THOMAS,))
                self.assertEqual(view.story, f'{RESTRICTED_PERSON_LABEL} sang [[{OBIT}]].')

    def test_restricted_attendee_opens_with_include_restricted(self) -> None:
        self.assertEqual(self.packet(E5).story, f'{RESTRICTED_PERSON_LABEL} laid the wreath '
                                                f'[[{OBIT}]].')
        opened = self.packet(E5, include_restricted=True)
        self.assertEqual(opened.people, (THOMAS, ROSA))
        self.assertIn(f'[[{ROSA}|Rosa]]', opened.story)

    def test_living_attendee_is_named_in_a_family_packet(self) -> None:
        # SPEC §21: a packet cites living relatives with a README caution,
        # not redaction.
        view = self.packet(E2)
        self.assertEqual(view.people, (THOMAS, LIVIA))
        self.assertIn('Livia Hartley', view.story)

    def test_restricted_events_and_the_no_override_types(self) -> None:
        self.assertIs(self.packet(E_MARKED), EVENT_WITHHELD)
        self.assertIsInstance(self.packet(E_MARKED, include_restricted=True), PublicEvent)
        self.assertIs(self.packet(E_DNA, include_restricted=True), EVENT_WITHHELD)
        self.assertIsInstance(self.packet(E_DNA, include_restricted=True, include_dna=True),
                              PublicEvent)
        self.assertIs(self.packet(E_BYREQ_EVENT, include_restricted=True, include_dna=True),
                      EVENT_WITHHELD)

    def test_restricted_subject_needs_include_restricted(self) -> None:
        self.assertIs(self.packet(E4), EVENT_WITHHELD)
        self.assertIsInstance(self.packet(E4, include_restricted=True), PublicEvent)

    def test_form_rules_hold_in_a_packet_too(self) -> None:
        for eid in (E7, E10, E12, E_UNREADABLE):
            with self.subTest(eid):
                self.assertIs(self.packet(eid, include_restricted=True), EVENT_WITHHELD)


class PacketEventsEndToEndTests(_FixtureArchive):
    """`fha packet` for Thomas carries the events he is on, in `events.md`,
    each built only from the reader's packet view."""

    def build(self, **flags) -> str:
        with tempfile.TemporaryDirectory() as out:
            res = packet.run_packet(self.root, THOMAS, Path(out), no_photos=True, **flags)
            self.assertEqual(res['status'], 'ok', res['messages'])
            self.messages = res['messages']
            events = res['packet_dir'] / 'events.md'
            self.assertTrue(events.is_file())
            text = events.read_text(encoding='utf-8')
            readme = (res['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
            self.assertIn('events.md', readme)
            self.readme = readme
            return text

    def test_a_deceased_subjects_event_is_packed(self) -> None:
        text = self.build()
        self.assertIn(f'## Hartley-Cole wedding [{E1}]', text)
        self.assertIn(f'Margaret Cole [{MARGARET}]', text)
        self.assertIn(f'[[{THOMAS}|Thomas]] married [[{MARGARET}|Margaret]]', text)
        # Notes stay home, and events Thomas is not on are not his.
        self.assertNotIn('Never published', text)
        self.assertNotIn(E3, text)
        self.assertNotIn(E4, text)

    def test_a_by_request_attendee_is_anonymized_under_every_flag(self) -> None:
        for flags in ({}, {'include_restricted': True},
                      {'include_restricted': True, 'include_dna': True}):
            with self.subTest(**flags):
                text = self.build(**flags)
                self.assertIn(f'{RESTRICTED_PERSON_LABEL} sang', text)
                self.assertNotIn(BETH, text)
                self.assertNotIn('Beth', text)
                self.assertNotIn(BETH, self.readme)

    def test_a_living_attendee_is_named_with_a_readme_caution(self) -> None:
        text = self.build()
        self.assertIn(f'Livia Hartley [{LIVIA}]', text)
        self.assertIn(f'[[{LIVIA}|Livia Hartley]] spoke for', text)
        self.assertIn('CAUTION', self.readme)
        self.assertIn(f'Livia Hartley [{LIVIA}]', self.readme)

    def test_a_restricted_event_is_out_without_the_flag_and_in_with_it(self) -> None:
        self.assertNotIn(E_MARKED, self.build())
        self.assertIn(E_MARKED, self.build(include_restricted=True))

    def test_a_dna_event_needs_both_flags(self) -> None:
        self.assertNotIn(E_DNA, self.build(include_restricted=True))
        self.assertNotIn(E_DNA, self.build(include_dna=True))
        self.assertIn(E_DNA, self.build(include_restricted=True, include_dna=True))

    def test_a_by_request_event_never_ships(self) -> None:
        self.assertNotIn(E_BYREQ_EVENT, self.build(include_restricted=True, include_dna=True))

    def test_a_restricted_attendee_opens_with_include_restricted(self) -> None:
        self.assertIn(f'{RESTRICTED_PERSON_LABEL} laid the wreath', self.build())
        opened = self.build(include_restricted=True)
        self.assertIn(f'[[{ROSA}|Rosa]] laid the wreath', opened)
        self.assertIn(f'Rosa Hartley [{ROSA}]', opened)

    def test_include_dna_alone_tells_the_owner_to_add_include_restricted(self) -> None:
        # He typed --include-dna and Grandpa's DNA visit is not in the
        # packet: the run must say why, and which command opens it.
        text = self.build(include_dna=True)
        self.assertNotIn(E_DNA, text)
        notes = [m for m in self.messages if '--include-dna' in m]
        self.assertTrue(notes, self.messages)
        self.assertIn('--include-restricted --include-dna', notes[0])
        self.assertIn('also opens the other material you marked restricted', notes[0])
        self.build(include_restricted=True, include_dna=True)
        self.assertFalse([m for m in self.messages if '--include-dna' in m], self.messages)

    def test_an_event_file_that_will_not_read_is_warned_about(self) -> None:
        # A funeral saved with a YAML mistake is not silently missing from
        # Grandpa's packet: the run names the file and why.
        self.build()
        named = [m for m in self.messages if f'event_{E_UNREADABLE}.md' in m]
        self.assertTrue(named, self.messages)
        self.assertIn('could not be read', named[0])
        # One line he can act on, not the parser's caret dump.
        self.assertNotIn('\n', named[0])
        self.assertNotIn('census', named[0])
        self.assertIn('line 2', named[0])

    def test_events_with_loose_dates_are_in_date_order(self) -> None:
        # "circa 1850" and "before 1860" are dates lint accepts; the
        # christening of about 1850 comes before the 1920 funeral.
        def view(eid, date, title='E'):
            return PublicEvent(id=eid, title=title, kind='funeral', date=date, place=None,
                               place_written=None, group=False, subjects=(THOMAS,),
                               people=(THOMAS,), story='', sources=(), claims=(), photos=())
        views = [view('e-0000000001', '1920-05'), view('e-0000000002', 'circa 1850'),
                 view('e-0000000003', 'before 1860'), view('e-0000000004', '1880s'),
                 view('e-0000000005', None), view('e-0000000006', '1871-02-14')]
        real = packet.public_events
        packet.public_events = lambda *a, **k: {v.id: v for v in views}
        try:
            got = packet._packet_events(self.root, self.rules, THOMAS, include_restricted=False,
                                        include_dna=False, messages=[])
        finally:
            packet.public_events = real
        self.assertEqual([v.date for v in got],
                         ['circa 1850', 'before 1860', '1871-02-14', '1880s', '1920-05', None])

    def test_an_obsidian_link_in_a_title_is_read_back_to_the_id_form(self) -> None:
        # In Obsidian mode a link names the record's file; events.md, like
        # every copied record, shows the ID form instead.
        v = PublicEvent(id=E1, title=f'[[hartley__thomas_{THOMAS}|Thomas]] is laid to rest',
                        kind='funeral', date='1920', place=None, place_written=None,
                        group=False, subjects=(THOMAS,), people=(THOMAS,), story='',
                        sources=(), claims=(), photos=())
        saved = packet._LIVING_LINK_NAMES
        packet._LIVING_LINK_NAMES = packet._WithheldLinkNames(
            self.conn, self.root, include_restricted=False, include_dna=False)
        try:
            text = packet._build_events_text(
                self.conn, 'Thomas Hartley', [v], [], lambda title: title)
        finally:
            packet._LIVING_LINK_NAMES = saved
        self.assertIn(f'## [[{THOMAS}|Thomas]] is laid to rest [{E1}]', text)
        self.assertNotIn('hartley__thomas', text)


if __name__ == '__main__':
    unittest.main()
