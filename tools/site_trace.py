"""`fha site trace PAGE [PART | #anchor | "words"]`: where the words on a
built site page come from (TOOLING §12, "Trace").

An owner looking at his site who wants a sentence changed needs to know which
of his files says it: a person's `## Biography`, an accepted claim on a
source, the place registry, `notes/home.md`, a site setting. The generated
page is never the place to edit, because the next `fha site` writes it
again. This command answers from three things, best first:

  - the page itself: which named part (`site_sections.SECTIONS`) holds the
    words, which fact row, and which records its footnotes cite;
  - the build's journal (`site_journal`): which record the page was made
    from, the outside files it read, and whether a record file changed
    after the build (then the page may be behind, and the answer says so);
  - the index and the archive's own files: the accepted claims behind a
    fact, and the file and line where the words are written.

What each named part is made from (`TRACE`, beside `SECTIONS`, a test keeps
the two in step) fills in what the page cannot show. An answer found in a
file or a claim is marked exact; one taken from that map is marked as what
the part is made from; words found on the page but in no file are a guess,
and say so. It reads only: no file is written, the index is opened
read-only, and nothing is built.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import site_changes
import site_journal
import site_touched
from _lib import (HOME_SECTIONS, VITAL_SUBJECT_ROLES, claim_is_own_vital, claim_role_pairs, claim_subjects,
                  load_fha_yaml, normalize_id, resolve_path, sqlite_readonly_uri)
import site_own_pages
from site_sections import SECTIONS

# The ties the Friends & associates part shows (site.py `_FAMILY_GROUPS`).
_SOCIAL_TIES = ('friend', 'associate', 'neighbor')

# - what each part of a page is made from -

FIELD = 'field'        # a front-matter line of the page's own record file
HEADING = 'heading'    # a `## Heading` part of the page's own record file
CLAIMS = 'claims'      # accepted claims (on source records) about the record
PLACES = 'places'      # the place's entry in places/places.yaml
NOTE = 'note'          # a notes file (home.md, discoveries.md, a story ...)
SETTING = 'setting'    # a `site:` setting in fha.yaml
PHOTOS = 'photos'      # the photo catalog: the photos' own details
FILES = 'files'        # a source's attached files (scans, transcripts)
TOOLS = 'tools'        # worked out by the tools from the records
LINKED = 'linked'      # the source records this part of the page links


@dataclass(frozen=True)
class Feed:
    """One thing a part of a page is made from."""
    kind: str
    what: str          # field names, a heading, claim kinds, a file, a setting
    words: str         # the same, in plain words


@dataclass(frozen=True)
class Trace:
    """What a part of a page is made from, and how to change it. `edit` may
    name `{id}` (the page's record) and `{file}` (its record file)."""
    feeds: tuple[Feed, ...]
    edit: str


def _t(edit: str, *feeds: Feed) -> Trace:
    return Trace(feeds=tuple(feeds), edit=edit)


FACT_EDIT = ('A fact: go through the claim behind it with the review-claims skill (the '
             'weigh-evidence skill when records disagree). The page follows the claim at '
             'the next `fha site`.')
TOOLS_EDIT = ('The tools work this out from your records, so there is no file to edit here: '
              'change the records it is made from, or ask for a change to the tools.')
_CLAIMS_ANY = Feed(CLAIMS, '*', 'the accepted claims about this record')
_PHOTOS = Feed(PHOTOS, 'tagged', 'the photos tagged with this record and marked to share '
               '(their own details, written by your photo program or `fha photoindex`)')
_PHOTO_EDIT = ('`fha photoindex tag-person`, `fha photoindex untag-person` or '
               '`fha photoindex publish` choose which photos show; '
               '`fha photoindex set-summary` writes a caption.')
_CITED = Feed(TOOLS, 'cited', 'the records this page cites, with their titles and claims')
_CITED_EDIT = ('A record\'s title: `fha source set-display-title s-... "Title for relatives"` '
               '(or `fha source set-title s-... "New title"` for the one it was filed under). What it says: '
               'the review-claims skill.')
_STORIES = Feed(NOTE, 'notes/narratives/', 'the stories in notes/narratives/ that link this '
                'record and are shared')
_STORY_EDIT = 'A story\'s words: `fha story edit NAME --text "..."`; to share it or not: `fha story set NAME --share true`.'

_OWN_PAGES = _t(f'The title, the words and the place of each card: edit {site_own_pages.REGISTRY_REL}.',
                Feed(NOTE, site_own_pages.REGISTRY_REL, 'your own pages, one entry for each'))

TRACE: dict[str, dict[str, Trace]] = {
    'home': {
        'family-lines': _t(
            'A family name\'s words: edit notes/surnames/NAME.md. The cards follow the people.',
            Feed(TOOLS, 'surnames', 'the family names of the people on the site'),
            Feed(NOTE, 'notes/surnames/', 'the words for each family name, in notes/surnames/')),
        'family-trees': _t(TOOLS_EDIT, Feed(TOOLS, 'links', 'the Charts page and the page on how two people are related')),
        'places': _t(TOOLS_EDIT, Feed(TOOLS, 'links', 'the places with a page, their positions and how many people each has')),
        'home-stories': _t(_STORY_EDIT, _STORIES),
        'own-pages': _OWN_PAGES,
        'this-week': _t(FACT_EDIT, Feed(CLAIMS, 'dated', 'accepted claims whose date falls this week')),
        'recently-added': _t(TOOLS_EDIT, Feed(TOOLS, 'created', 'the records added most lately')),
        'this-month': _t(FACT_EDIT + ' To turn the panel off: `fha site set calendar false`.',
                         Feed(CLAIMS, 'dated', 'accepted claims dated to the day, shown for the week around today'),
                         Feed(TOOLS, 'newspaper', 'newspaper sources dated to the day, up to three shown for the week around today'),
                         Feed(SETTING, 'calendar', 'the calendar switch')),
        'people': _t(TOOLS_EDIT, Feed(TOOLS, 'people', 'everyone in the index')),
    },
    'person': {
        'key-facts': _t(
            FACT_EDIT + ' A guessed date with no record: `fha person estimate {id} --birth ...`. '
            'The Elsewhere links: `fha person set-external-id {id} SITE ID`.',
            Feed(CLAIMS, 'birth,baptism,christening,death,burial,marriage,residence,occupation,'
                 'relationship', 'the accepted claims for birth, marriage, death and the like'),
            Feed(FIELD, 'birth,death', 'a guessed `birth:` or `death:` with no record behind it'),
            Feed(FIELD, 'external_ids', 'the `external_ids:` (WikiTree, Ancestry) for the Elsewhere line'),
            Feed(NOTE, 'notes/questions.md', 'an open question whose `refs:` name the person and '
                 'a fact\'s record marks that fact as maybe another person\'s')),
        'family-in-brief': _t(
            FACT_EDIT + ' Two records of one person: the merge-identities skill.',
            Feed(CLAIMS, 'relationship,marriage', 'the accepted relationship and marriage claims'),
            Feed(FIELD, 'relationships', 'the `relationships:` list in the person file')),
        'roles': _t(
            FACT_EDIT + ' To show or hide the panel: the `page_sections:` line in {file}.',
            Feed(CLAIMS, 'occupation,residence,education,event,membership,military',
                 'the accepted claims that say what the person did'),
            Feed(FIELD, 'page_sections', 'the `page_sections:` line that turns the panel on')),
        'timeline': _t(
            FACT_EDIT + ' Place names over time: `fha places set l-... --history "..."`.'
            ' A box names the town the records put the person in: a wrong town is fixed'
            " by the record's place, or by the place's `within:`, `kind:`, `hierarchy:`"
            ' or `alt_names:` in places/places.yaml.',
            _CLAIMS_ANY,
            Feed(PLACES, 'within,kind,hierarchy,alt_names',
                 'which town each place is in, for the boxes beside the lines'),
            Feed(PLACES, 'history', 'the places\' names over time in places/places.yaml'),
            Feed(SETTING, 'timeline_record_pictures', 'whether record pictures show on it')),
        'life-map': _t(
            FACT_EDIT + ' A pin in the wrong spot: `fha places set l-... --coords "LAT, LON"`.',
            Feed(CLAIMS, 'places', 'the accepted claims with a place'),
            Feed(PLACES, 'coords', 'each place\'s `coords:` in places/places.yaml'),
            Feed(FIELD, 'page_sections', 'the `page_sections:` line that turns the map on')),
        'life-story': _t(
            'fha person edit {id} --section biography --text "..." (it writes the whole Biography; '
            'the write-biography skill drafts new words, `fha confirm draft {id}` accepts a draft)',
            Feed(HEADING, 'Biography', 'the `## Biography` part of the person file')),
        'own-work': _t(
            'Each work\'s own source record ({linked}): its `authorship` claim says who made '
            'it, and its `subtype:` what it is (poem, song, drawing).',
            Feed(LINKED, 'sources', 'the creative works whose accepted `authorship` claim names '
                 'this person')),
        'recordings': _t(
            'The recording\'s own source record ({linked}): its `speakers:` line says who is '
            'heard. A voice goes public only with `recording_ok: true` on that source, which you '
            'add yourself.',
            Feed(LINKED, 'sources', 'the interview sources whose `speakers:` name this person')),
        'photos': _t(_PHOTO_EDIT, _PHOTOS),
        'stories': _t(
            'fha person edit {id} --section stories --text "..."; a shared story: '
            '`fha story edit NAME --text "..."`.',
            Feed(HEADING, 'Stories', 'the `## Stories` part of the person file'), _STORIES,
            Feed(TOOLS, 'newspaper', 'the newspaper sources about this person; one shows here only when its '
                 'transcript has 60 or more words of its own, else it stays in Records'),
            ),
        'research-notes': _t(
            'fha person note {id} --section research --text "..." (or `fha person edit-note`)',
            Feed(HEADING, 'Research Notes', 'the `## Research Notes` part of the person file')),
        'open-questions': _t(
            'fha person note {id} --section questions --text "..." (or `fha person edit-note`)',
            Feed(HEADING, 'Open Questions', 'the `## Open Questions` part of the person file')),
        'notes-research': _t(
            'fha person note {id} --section research --text "..."; to change a line: '
            'fha person edit-note {id} --section research --old-text "..." --text "..."',
            Feed(HEADING, 'Research Notes', 'the first lines of the `## Research Notes` part of '
                 'the person file')),
        'notes-questions': _t(
            'fha person note {id} --section questions --text "..."; to change a line: '
            'fha person edit-note {id} --section questions --old-text "..." --text "..."',
            Feed(HEADING, 'Open Questions', 'the first lines of the `## Open Questions` part of '
                 'the person file')),
        'question-log': _t(
            'Edit the question where it is written (the question\'s `refs:` name the person).',
            Feed(NOTE, 'notes/questions.md', 'open questions whose `refs:` name the person')),
        'research-links': _t(TOOLS_EDIT, Feed(TOOLS, 'searches', 'searches built from the name, '
                                              'dates and places')),
        'family': _t(
            FACT_EDIT + ' Two records of one person: the merge-identities skill.',
            Feed(CLAIMS, 'relationship,marriage', 'the accepted relationship and marriage claims'),
            Feed(FIELD, 'relationships', 'the `relationships:` list in the person file')),
        'shared-records': _t(
            TOOLS_EDIT + ' Who a record names is a fact: the review-claims skill.',
            Feed(TOOLS, 'shared', 'the people named on the same source records')),
        'friends': _t(
            'How each friend knew him: edit that line under ## Friends & Family in {file}. A tie '
            'from a record is a fact: the review-claims skill.',
            Feed(HEADING, 'Friends & Family', 'your own lines under `## Friends & Family` in the '
                 'person file'),
            Feed(CLAIMS, 'roles', 'the accepted friend, associate and neighbour ties')),
        'fact-notes': _t(
            'The weigh-evidence skill lays the records side by side and can write up why one is right.',
            Feed(CLAIMS, 'differ', 'accepted claims whose records disagree')),
        'records': _t(_CITED_EDIT, _CITED),
    },
    'family': {
        'partner': _t(
            FACT_EDIT,
            Feed(FIELD, 'name', 'the partner\'s own person file'),
            Feed(CLAIMS, 'marriage,relationship', 'the accepted marriage and parent claims')),
        'children': _t(FACT_EDIT, Feed(CLAIMS, 'relationship', 'the accepted parent and child claims')),
    },
    'source': {
        'summary': _t(
            'Edit the `## Summary` part of {file} (the mine-transcript skill drafts one; '
            '`fha confirm draft {id}` accepts it). A quote is a `quotes:` line there.',
            Feed(HEADING, 'Summary', 'the `## Summary` part of the source record'),
            Feed(FIELD, 'quotes', 'the `quotes:` lines of the source record')),
        'says': _t('Each claim is in {file}: the review-claims skill goes through them.',
                   Feed(CLAIMS, 'source', 'the claims written in this source record')),
        'people-named': _t(
            FACT_EDIT + ' The `people:` line in {file} names people with no claim.',
            Feed(CLAIMS, 'source', 'the people the claims name'),
            Feed(FIELD, 'people', 'the `people:` line of the source record')),
        'files': _t(
            '`fha source set-primary {id} --file NAME` picks the main picture; `fha process --more` adds a file.',
            Feed(FILES, '*', 'the files attached to the source (its `files:` list)')),
        'transcription': _t(
            'The transcript file named here (the transcribe-source skill writes one); for a '
            'record with its words in the file, edit {file}.',
            Feed(FILES, 'transcript', 'the transcript attached to the source'),
            Feed(HEADING, 'Transcription', 'the words written in the source record')),
        'household': _t(
            'The household answers are in {file}: edit them there, then the review-claims skill '
            'for the claims they give.',
            Feed(HEADING, 'Household', 'the household table of the census source record'),
            Feed(CLAIMS, 'source', 'the claims the answers give')),
        'argument': _t(
            'Edit {file} (the weigh-evidence skill drafts an argument; its conclusion is a claim '
            'to review).',
            Feed(HEADING, '*', 'the written argument in the proof source record')),
        'translation': _t('The translation file named here.',
                          Feed(FILES, 'translation', 'the translation attached to the source')),
        'research-notes': _t(
            'fha source note {id} --text "..." (or `fha source edit-note {id} --old-text "..." --text "..."`)',
            Feed(HEADING, 'Notes', 'the `## Notes` part of the source record')),
        'related': _t(TOOLS_EDIT, Feed(TOOLS, 'related', 'sources of the same event, place and time')),
    },
    'place': {
        'key-facts': _t(
            'fha places set {id} --kind WORD | --aka NAME | --history "PERIOD | HIERARCHY" | --coords "LAT, LON"',
            Feed(PLACES, 'name,kind,hierarchy,within,coords,alt_names,history',
                 'the place\'s entry in places/places.yaml'),
            Feed(TOOLS, 'counts', 'counts of the people and records here')),
        'elsewhere': _t('fha places set {id} --coords "LAT, LON"',
                        Feed(PLACES, 'coords', 'the place\'s `coords:` in places/places.yaml')),
        'who-was-here': _t(FACT_EDIT, Feed(CLAIMS, 'place', 'accepted claims at this place, or a '
                                           'place inside it; the type and roles say who lived '
                                           'here and who was a visitor ("Also here")')),
        'places-inside': _t(
            'fha places set <that place\'s l-id> --kind WORD | --aka NAME (its `within:` and '
            '`hierarchy:` in places/places.yaml say what it is inside)',
            Feed(PLACES, 'within,hierarchy,name', 'every place with a page inside this one, in '
                 'places/places.yaml'),
            Feed(TOOLS, 'counts', 'each one\'s years and people, as the Places list counts them')),
        'timeline': _t(
            FACT_EDIT + ' Names over time: `fha places set {id} --history "..."`.',
            Feed(CLAIMS, 'place', 'accepted claims at this place, but a visitor\'s visit or '
                 'undated record, which the "Also here" line names instead'),
            Feed(PLACES, 'history', 'the place\'s names over time in places/places.yaml')),
        'history': _t(
            'Edit {file} under ## Description or ## Biography (the place-research skill drafts new '
            'words); the short note: fha places edit-note {id} --old-text "..." --text "..."',
            Feed(HEADING, 'Description', 'the `## Description` of the place\'s page (after its '
                 'first paragraph, which is the summary under the name)'),
            Feed(HEADING, 'Biography', 'the `## Biography` of the place\'s page'),
            Feed(PLACES, 'notes', 'the `notes:` of the place in places/places.yaml')),
        'stories': _t('Edit {file} under ## Stories; a shared story: `fha story edit NAME --text "..."`.',
                      Feed(HEADING, 'Stories', 'the `## Stories` of the place\'s page'), _STORIES),
        'photos': _t(_PHOTO_EDIT, _PHOTOS),
        'records': _t(_CITED_EDIT, _CITED),
    },
    'event': {
        'key-facts': _t('Edit the `date:`, `place:` or `kind:` line in {file}.',
                        Feed(FIELD, 'title,kind,date,place', 'the event record\'s own lines')),
        'series': _t('Edit the series line in {file}.',
                     Feed(FIELD, 'series', 'the event record\'s series'),
                     Feed(TOOLS, 'series', 'the other events of the series')),
        'who-was-there': _t(
            'fha event add {id} --person p-... (or `fha event remove`); a part someone played is a '
            'fact: the review-claims skill.',
            Feed(FIELD, 'subjects', 'the people the event record names'),
            Feed(CLAIMS, 'people', 'accepted claims about those people tied to the event')),
        'story': _t('fha event edit {id} --section story --text "..."',
                    Feed(HEADING, 'Story', 'the `## Story` part of the event record')),
        'stories': _t(_STORY_EDIT, _STORIES),
        'photos': _t(_PHOTO_EDIT, _PHOTOS),
        'what-the-records-say': _t(
            FACT_EDIT + ' To tie a record to the event: `fha event add {id} --source s-...`.',
            Feed(CLAIMS, 'event', 'accepted claims on the event\'s sources')),
        'records': _t(_CITED_EDIT, _CITED),
        'more': _t(TOOLS_EDIT, Feed(TOOLS, 'more', 'events of the same kind or place')),
    },
    'photo': {
        'evidence': _t(
            FACT_EDIT + ' The caption: `fha photoindex set-summary`.',
            Feed(PHOTOS, 'details', 'the photo\'s own details (caption, date, people)'),
            Feed(CLAIMS, 'source', 'the claims of the photo\'s source record')),
        'appears': _t(TOOLS_EDIT, Feed(TOOLS, 'appears', 'the pages that show the photo')),
    },
    'story': {
        'story-text': _t('fha story edit {id} --text "..." (or `fha story note`, `fha story edit-note`)',
                         Feed(NOTE, 'notes/narratives/{id}.md', 'the story file\'s words')),
        'in-this-story': _t('The links in the story\'s words: `fha story edit {id}`.',
                            Feed(NOTE, 'notes/narratives/{id}.md', 'the people, places and '
                                 'events the story links')),
        'story-sources': _t('The citations in the story\'s words: `fha story edit {id}`.',
                            Feed(NOTE, 'notes/narratives/{id}.md', 'the records the story cites')),
    },
    'tag': {
        'people': _t('fha person tag p-... --add TAG (or --remove TAG)',
                     Feed(FIELD, 'tags', 'the `tags:` line of each person file')),
    },
    'surname': {
        'people': _t('A person\'s name: `fha person rename p-... "New Name"`.',
                     Feed(TOOLS, 'names', 'the people with this family name')),
        'records': _t(_CITED_EDIT, Feed(TOOLS, 'records', 'the records that name them')),
    },
    'stories': {
        'own-pages': _OWN_PAGES,
        'stories': _t(_STORY_EDIT, _STORIES),
        'events': _t('Each event\'s own record: `fha event edit e-... --section story --text "..."`.',
                     Feed(TOOLS, 'events', 'the event records')),
        'newspapers': _t('The newspaper source\'s transcript (the transcribe-source skill).',
                         Feed(TOOLS, 'newspaper', 'newspaper sources with a transcript')),
    },
    'photos': {
        'latest': _t(_PHOTO_EDIT, Feed(PHOTOS, 'latest', 'the photos marked to share, newest first')),
        'galleries': _t(_PHOTO_EDIT, Feed(PHOTOS, 'galleries', 'the photos of each person, place '
                                          'and event')),
    },
    'map': {
        'places-on-map': _t('fha places set l-... --coords "LAT, LON"',
                            Feed(PLACES, 'coords', 'places with `coords:` in places/places.yaml')),
        'places-not-on-map': _t('fha places set l-... --coords "LAT, LON" (or `fha places geocode`)',
                                Feed(PLACES, 'coords', 'places with no `coords:` yet')),
    },
    'graves': {
        'grave-place': _t(FACT_EDIT, Feed(CLAIMS, 'burial', 'accepted burial claims'), _PHOTOS),
    },
    'charts': {
        'own-pages': _OWN_PAGES,
        'pedigree': _t(FACT_EDIT + ' The person the chart starts from: `fha site set home_person p-...`.',
                       Feed(CLAIMS, 'relationship', 'the accepted parent claims'),
                       Feed(SETTING, 'home_person', 'the home person')),
    },
    'statistics': {
        name: _t(TOOLS_EDIT, Feed(TOOLS, 'counted', 'counted from the accepted claims'))
        for name in ('record-holders', 'birthdays', 'when-they-married',
                     'through-time', 'how-long-they-lived', 'age-at-marriage',
                     'couples', 'parents-ages', 'children-per-family', 'common-names',
                     'names-over-time', 'named-for-a-parent')
    } | {
        'records-by-decade': _t('fha source set s-... --date DATE', Feed(
            TOOLS, 'counted', 'counted from the dates of the records on the Records page')),
    },
    'questions': {
        'question': _t(
            'fha person edit-note p-... --section questions --old-text "..." --text "..."',
            Feed(HEADING, 'Open Questions', 'the `## Open Questions` of a person file'),
            Feed(NOTE, 'notes/questions.md', 'the archive\'s open questions')),
    },
    'records-differ': {
        'person': _t('The weigh-evidence skill lays the records side by side.',
                     Feed(CLAIMS, 'differ', 'accepted claims whose records disagree')),
    },
    'whats-new': {
        'month': _t(TOOLS_EDIT, Feed(TOOLS, 'created', 'the records added or reviewed that month')),
    },
}

# What the owner can say about every section of the home page but the
# workbench's list of everyone (`site: home:`).
for _part, _how in list(TRACE['home'].items()):
    _name = 'this-week' if _part == 'this-month' else _part
    if _name in HOME_SECTIONS:
        TRACE['home'][_part] = replace(_how, edit=(
            f'{_how.edit} Its heading: `fha site set home.headings.{_name} "..."`. Its place on '
            'the page, or to leave it out: `fha site set home.sections "..."`.'))

# Parts of a page with no section name, found by their class (`*` on any page).
PARTS: dict[str, dict[str, tuple[str, Trace]]] = {
    'person': {
        'person-summary': ('The line under the name', _t(
            'Edit the `summary:` line in {file} yourself: it is your own words, and no command writes it.',
            Feed(FIELD, 'summary', 'the `summary:` line of the person file'))),
        'alt-names': ('The years and other names under the name', _t(
            'fha person aka {id} --add "NAME" (or --remove "NAME"); the years follow the birth and death facts.',
            Feed(FIELD, 'name_variants,also_known_as,married_name,name_at_birth',
                 'the other names in the person file'),
            Feed(CLAIMS, 'birth,death', 'the accepted birth and death claims'))),
        'tag-pills': ('The tags', _t('fha person tag {id} --add TAG (or --remove TAG)',
                                     Feed(FIELD, 'tags', 'the `tags:` line of the person file'))),
        'person-portrait': ('The portrait', _t('fha person set-profile-photo {id} PHOTO',
                                               Feed(FIELD, 'profile_photo', 'the `profile_photo:` line'))),
        'h1': ('The name', _t('fha person rename {id} "New Name" (add --keep-variant to keep the old one)',
                              Feed(FIELD, 'name', 'the `name:` line of the person file'))),
    },
    'source': {
        'h1': ('The title', _t(
            'fha source set-display-title {id} "Title for relatives" (the title you filed it under '
            'stays; `fha source set-title {id} "New title"` changes that one)',
            Feed(FIELD, 'display_title,title',
                 'the `display_title:` line of the source record, else its `title:` line'))),
        'source-note': ('The sentence under the title', _t(
            'fha source set-display-note {id} "A sentence for relatives"',
            Feed(FIELD, 'display_note', 'the `display_note:` line of the source record'))),
        'source-lead': ('The line saying the record is kept as a lead', _t(
            'The tools add this line when the record links nobody. Link a person in `people:` '
            'or on a claim and it goes; `display_note:` says why it is kept.',
            Feed(FIELD, 'people', 'the `people:` line of the source record'))),
    },
    'place': {
        'person-summary': ('The words under the name', _t(
            'Edit the first paragraph under ## Description in {file}.',
            Feed(HEADING, 'Description', 'the first paragraph of the place page\'s `## Description`'))),
        'h1': ('The name', _t('Edit the `name:` line of {id} in places/places.yaml.',
                              Feed(PLACES, 'name', 'the place\'s `name:` in places/places.yaml'))),
    },
    'event': {
        'person-summary': ('The words under the title', _t(
            'Edit the `summary:` line in {file}.', Feed(FIELD, 'summary', 'the event\'s `summary:` line'))),
        'h1': ('The title', _t('Edit the `title:` line in {file}.',
                               Feed(FIELD, 'title', 'the event\'s `title:` line'))),
    },
    'story': {
        'h1': ('The title', _t('fha story set {id} --title "..."',
                               Feed(NOTE, 'notes/narratives/{id}.md', 'the story\'s `title:` line'))),
    },
    'home': {
        'home-intro': ('The welcome words', _t(
            'fha site home --text "..." (`fha site home --show` prints the words as they are now)',
            Feed(NOTE, 'notes/home.md', 'your home page words, notes/home.md'))),
        'home-lede': ('The line under the title', _t('fha site set hero.tagline "..."',
                                                     Feed(SETTING, 'hero.tagline', 'the banner\'s tagline'))),
        'home-hero': ('The banner picture', _t('fha site set hero.image PHOTO (and hero.focus "center 30%")',
                                               Feed(SETTING, 'hero.image', 'the banner picture'))),
        'home-ancestor': ('The featured ancestor', _t(
            'fha site set featured_person p-...; the line under the name is that person\'s `summary:`.',
            Feed(SETTING, 'featured_person', 'the featured ancestor setting'),
            Feed(FIELD, 'summary', 'that person\'s `summary:` line'))),
        'h1': ('The title', _t('fha site set hero.title "..." (the masthead uses archive_name)',
                               Feed(SETTING, 'hero.title,archive_name', 'the site\'s title'))),
    },
    '*': {
        'home-link': ('The site\'s name in the masthead', _t(
            'fha site set archive_name "..."', Feed(SETTING, 'archive_name', 'the site\'s name'))),
        'site-footer': ('The footer', _t(TOOLS_EDIT + ' The contact line: `fha site set contact_email ...`.',
                                         Feed(TOOLS, 'footer', 'counts and links'),
                                         Feed(SETTING, 'contact_email', 'the contact address'))),
        'crumbs': ('The trail of links at the top', _t(TOOLS_EDIT, Feed(TOOLS, 'crumbs', 'where the page sits'))),
        'site-header': ('The menu', _t(TOOLS_EDIT, Feed(TOOLS, 'menu', 'the pages the site has'))),
    },
}

LOOKS = ('For how it looks (colours, sizes, spacing): `fha site look --list`, or a rule in '
         '.fha/design/custom.css on `.section-{name}`.')

# A fact row's id on a page (`fact-birth`) -> the claim types behind it.
FACT_CLAIMS = {
    'birth': ('birth',), 'baptism': ('baptism',), 'death': ('death',), 'burial': ('burial',),
    'marriage': ('marriage',), 'children': ('relationship',), 'lived-in': ('residence',),
    'worked': ('occupation',),
}

# The rows whose claims are all of one kind of fact, so the claims found are
# the ones behind the row (not, as for children, a family's every tie).
_ONE_KIND_FACTS = frozenset({'birth', 'baptism', 'death', 'burial', 'marriage', 'worked'})
# The Key facts rows the site draws from one picked record (`_fact_evidence`).
_VITAL_FACTS = frozenset({'birth', 'baptism', 'death', 'burial', 'marriage'})

_ID_RE = re.compile(r'[psleh]-[0-9a-z]{4,}', re.I)
_PAGE_DIRS = {'p': 'persons', 's': 'sources', 'l': 'places', 'e': 'events'}
_TYPE_OF_DIR = {'persons': 'person', 'sources': 'source', 'places': 'place', 'events': 'event',
                'families': 'family', 'stories': 'story', 'photos': 'photo', 'tags': 'tag',
                'surnames': 'surname'}
_TEXT_SUFFIXES = ('.md', '.txt', '.yaml', '.yml')


# - reading the page -

_VOID = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
                   'source', 'track', 'wbr'})
_SKIP = frozenset({'script', 'style', 'title', 'svg', 'noscript'})
_BLOCKS = frozenset({'p', 'li', 'dt', 'dd', 'td', 'th', 'figcaption', 'h1', 'h2', 'h3', 'h4',
                     'h5', 'h6', 'blockquote', 'summary', 'pre'})
_BREAKS = _BLOCKS | {'div', 'section', 'aside', 'article', 'tr', 'ul', 'ol', 'dl', 'br',
                     'figure', 'header', 'footer', 'nav', 'table', 'details', 'main'}
_RECORD_LINK = re.compile(r'(?:^|/)(?:sources|persons)/([ps]-[0-9a-z]+)\.html', re.I)
# A link to another record's page: the words in it are that record's name.
_LINK_TARGET = re.compile(r'(?:^|/)(persons|sources|places|events|stories)/([^/#?]+)\.html(?:[#?]|$)', re.I)
_SAME_FOLDER_LINK = re.compile(r'^([psle]-[0-9a-z]+)\.html(?:[#?]|$)', re.I)
_ID_TYPES = {'p': 'person', 's': 'source', 'l': 'place', 'e': 'event'}
_LINK_TYPES = {'persons': 'person', 'sources': 'source', 'places': 'place', 'events': 'event',
               'stories': 'story'}
# The `data-text` blocks drawn inside another part (source.html), each a
# part of its own: its id is its name.
_INNER_SECTIONS = frozenset({'translation'})
_FN_SOURCE = re.compile(r'(?:^|/)sources/(s-[0-9a-z]+)\.html', re.I)


class _Page(HTMLParser):
    """A built page read for tracing: its body, its named parts in order,
    every element id, and its visible words, each character knowing the part
    of the page it sits in."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.body: dict = {}
        self.page_type = ''
        self.sections: list[dict] = []    # {'name', 'id', 'heading'} in page order
        self.ids: dict[str, dict] = {}    # element id -> its context
        self.chars: list[str] = []
        self.ctx_of: list[int] = []       # per character, an index into self.ctxs
        self.ctxs: list[dict] = []
        self.block_refs: dict[int, set] = {}
        self.fact_refs: dict[str, set] = {}
        self.fn_source: dict[str, str] = {}
        self.links: dict[str, list[str]] = {}   # part or section -> records it links
        self._stack: list[dict] = []
        self._last_fact: str | None = None
        self._blocks = 0
        self._entries: dict[str, dict] = {}

    # the context of the element now open
    def _top(self) -> dict:
        return self._stack[-1] if self._stack else {
            'section': None, 'section_id': None, 'fact': None, 'part': None, 'block': None,
            'skip': False, 'fn': None, 'idx': None}

    def handle_starttag(self, tag, attrs):
        a = {k: (v or '') for k, v in attrs}
        classes = a.get('class', '').split()
        if tag == 'body':
            self.body = a
            for c in classes:
                if c.startswith('page-'):
                    self.page_type = c[5:]
                    break
        parent = self._top()
        ctx = dict(parent, tag=tag, idx=None)
        if tag in _BREAKS:
            self._sep()
        if (tag in ('section', 'aside') and 'section' in classes and a.get('id')):
            name = next((c[8:] for c in classes if c.startswith('section-') and c != 'section-heading'), None)
            if name:
                ctx['section'], ctx['section_id'] = name, a['id']
                entry = {'name': name, 'id': a['id'], 'heading': ''}
                self.sections.append(entry)
                self._entries[a['id']] = entry
        if a.get('data-text') in _INNER_SECTIONS:
            # A part drawn inside another (a source's translation, under its
            # transcription, `<div data-text="translation">` with its own
            # `<h3 id="translation">`): its words and its anchor are its own.
            name = a['data-text']
            ctx['section'], ctx['section_id'] = name, name
            if name not in self._entries:
                entry = {'name': name, 'id': name, 'heading': ''}
                self.sections.append(entry)
                self._entries[name] = entry
        if tag in ('h2', 'h3') and ('section-heading' in classes or 'data-text-head' in a):
            entry = self._entries.get(ctx.get('section_id') or '')
            if entry is not None and not entry['heading']:
                ctx['heading_of'] = entry['id']
        if tag == 'dl':
            self._last_fact = None
        fid = a.get('id', '')
        if fid.startswith('fact-'):
            ctx['fact'] = fid[5:]
            self._last_fact = fid[5:]
        elif tag == 'dd' and self._last_fact:
            ctx['fact'] = self._last_fact
        part = self._part_of(tag, classes)
        if part:
            ctx['part'] = part
        if tag in _BLOCKS:
            self._blocks += 1
            ctx['block'] = self._blocks
        if tag in _SKIP or ('visually-hidden' in classes) or (
                tag == 'sup' and ({'fn-ref', 'fn-sep'} & set(classes))):
            ctx['skip'] = True
        if re.fullmatch(r'fn-\d+', fid):
            ctx['fn'] = fid
        href = a.get('href', '')
        if tag == 'a' and href.startswith('#fn-'):
            ref = href[1:]
            if ctx.get('block') is not None:
                self.block_refs.setdefault(ctx['block'], set()).add(ref)
            if ctx.get('fact'):
                self.fact_refs.setdefault(ctx['fact'], set()).add(ref)
        if tag == 'a' and ctx.get('fn') and ctx['fn'] not in self.fn_source:
            m = _FN_SOURCE.search(href)
            if m:
                self.fn_source[ctx['fn']] = m.group(1)
        if tag == 'a' and not ctx.get('fn'):
            target = _LINK_TARGET.search(href)
            if target:
                ctx['link'] = (_LINK_TYPES[target.group(1).lower()], target.group(2))
            else:
                # A link to a page in the same folder ("p-cd795c61e0.html"
                # from a person page): its id says what it is.
                same = _SAME_FOLDER_LINK.match(href)
                if same:
                    ctx['link'] = (_ID_TYPES[same.group(1)[0].lower()], same.group(1).lower())
            m = _RECORD_LINK.search(href)
            area = ctx.get('part') or ctx.get('section')
            if m and area:
                linked = self.links.setdefault(area, [])
                if m.group(1) not in linked:
                    linked.append(m.group(1))
        if fid:
            self.ids.setdefault(fid, dict(ctx))
        if tag not in _VOID:
            self._stack.append(ctx)
        elif tag in _BREAKS:
            self._sep()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and self._stack and self._stack[-1]['tag'] == tag:
            self._stack.pop()

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i]['tag'] == tag:
                del self._stack[i:]
                break
        if tag in _BREAKS:
            self._sep()

    def _part_of(self, tag: str, classes: list[str]) -> str | None:
        parts = {**PARTS.get('*', {}), **PARTS.get(self.page_type, {})}
        if tag == 'h1' and 'h1' in parts:
            return 'h1'
        for c in classes:
            if c in parts:
                return c
        return None

    def _sep(self) -> None:
        if self.chars and self.chars[-1] != ' ':
            self.chars.append(' ')
            self.ctx_of.append(-1)

    def handle_data(self, data):
        ctx = self._top()
        if ctx.get('skip') or not data:
            return
        text = _fold_chars(data)
        if ctx.get('heading_of'):
            entry = self._entries[ctx['heading_of']]
            entry['heading'] = ' '.join((entry['heading'] + ' ' + data).split())
        self.ctxs.append(ctx)
        n = len(self.ctxs) - 1
        for ch in text:
            if ch.isspace():
                if not self.chars or self.chars[-1] == ' ':
                    continue
                ch = ' '
            elif ch in ',.;:)!?' and self.chars and self.chars[-1] == ' ':
                # A footnote mark left a space before the comma: "New York , the".
                self.chars.pop()
                self.ctx_of.pop()
            self.chars.append(ch)
            self.ctx_of.append(n)

    def text(self) -> str:
        return ''.join(self.chars)


_CHAR_FOLD = str.maketrans({'‘': "'", '’': "'", '“': '"', '”': '"',
                            '–': '-', '—': '-', ' ': ' ', ' ': ' '})


def _fold_chars(text: str) -> str:
    """One character for one: curly quotes and dashes made plain, lower case."""
    return ''.join(ch if len(ch.lower()) != 1 else ch.lower() for ch in text.translate(_CHAR_FOLD))


def _norm(text: str) -> str:
    text = _fold_chars(text)
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r' ([,.;:)!?])', r'\1', text)
    return text.strip()


def _plain_md(text: str) -> str:
    """A line or paragraph of a record file as the page shows it: links as
    their words, citations gone (they become footnote numbers), no marks."""
    text = re.sub(r'<!--.*?-->', ' ', text)
    text = re.sub(r'!\[\[[^\]|]*(?:\|([^\]]*))?\]\]', lambda m: m.group(1) or '', text)
    text = re.sub(r'\[\[[^\]|]*\|([^\]]*)\]\]', r'\1', text)
    text = re.sub(r'\[\[[^\]]*\]\]', '', text)
    text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'\*\*|__|`|(?<!\w)[*_]|[*_](?!\w)', '', text)
    text = re.sub(r'^\s*(?:#+|>|[-+]|\d+\.)\s+', '', text)
    return _norm(text)


def read_page(path: Path) -> _Page:
    page = _Page()
    page.feed(path.read_text(encoding='utf-8', errors='replace'))
    page.close()
    return page


# - the archive: index (read-only), record files -

def _open_index(root: Path) -> sqlite3.Connection | None:
    db = Path(root) / '.cache' / 'index.sqlite'
    if not db.is_file():
        return None
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(db), uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute('SELECT 1 FROM persons LIMIT 1')
        return conn
    except sqlite3.Error:
        return None


def _rel(path) -> str:
    return str(path or '').replace('\\', '/')


def _one(conn, sql: str, args=()) -> sqlite3.Row | None:
    if conn is None:
        return None
    try:
        return conn.execute(sql, args).fetchone()
    except sqlite3.Error:
        return None


def _all(conn, sql: str, args=()) -> list:
    if conn is None:
        return []
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.Error:
        return []


def record_files(root: Path, conn, ptype: str, rid: str | None) -> dict:
    """{'main': the page's own record file (archive-relative) or None,
    'files': every file the page is made from that the owner writes,
    'name': the record's name or title}."""
    root = Path(root)
    main, files, name = None, [], ''
    if not rid:
        if ptype == 'home':
            files = [p for p in ('notes/home.md', 'fha.yaml') if (root / p).is_file()]
            main = 'notes/home.md' if 'notes/home.md' in files else None
        return {'main': main, 'files': files, 'name': name}
    if ptype == 'person':
        row = _one(conn, 'SELECT name, path FROM persons WHERE id = ?', (rid,))
        if row:
            name, main = row['name'], _rel(row['path'])
            files = [main] + [_rel(r['path']) for r in _all(
                conn, 'SELECT path FROM person_files WHERE person_id = ? AND NOT generated '
                'ORDER BY kind', (rid,)) if _rel(r['path']) != main]
    elif ptype == 'source':
        row = _one(conn, 'SELECT title, path FROM sources WHERE id = ?', (rid,))
        if row:
            name, main = row['title'], _rel(row['path'])
            files = [main]
    elif ptype == 'place':
        row = _one(conn, 'SELECT name FROM places WHERE id = ?', (rid,))
        name = row['name'] if row else ''
        pages = sorted((root / 'places').rglob(f'*_{rid}.md')) if (root / 'places').is_dir() else []
        if pages:
            main = _rel(pages[0].relative_to(root))
            files.append(main)
        files.append('places/places.yaml')
    elif ptype == 'event':
        row = _one(conn, 'SELECT title, path FROM events WHERE id = ?', (rid,))
        if row:
            name, main = row['title'], _rel(row['path'])
            files = [main]
    elif ptype == 'family':
        for pid in rid.split('_'):
            row = _one(conn, 'SELECT name, path FROM persons WHERE id = ?', (pid,))
            if row:
                files.append(_rel(row['path']))
                name = f'{name} and {row["name"]}' if name else row['name']
        main = files[0] if files else None
    elif ptype == 'story':
        rel = f'notes/narratives/{rid}.md'
        if (root / rel).is_file():
            main, files = rel, [rel]
    elif ptype == 'surname':
        rel = f'notes/surnames/{rid}.md'
        if (root / rel).is_file():
            main, files = rel, [rel]
    return {'main': main, 'files': files, 'name': name or ''}


class _Files:
    """Lines of archive files, read once each."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lines: dict[str, list[str] | None] = {}
        self._config: dict | None = None
        self._hidden: dict[str, set[int]] = {}
        # The shared site leaves out `<!-- private -->` text; every site
        # leaves out an AI draft not yet accepted (`_trace` sets this from
        # the traced folder's kind of build).
        self.drop_private = True

    def hidden(self, rel: str) -> set[int]:
        """The line numbers of `rel` the traced site does not show: inside
        a private fence (the shared site) or an unaccepted AI draft, by the
        cut the build makes (`_lib.withhold_private_and_drafts`)."""
        if rel not in self._hidden:
            from _lib import _draft_cuts, private_fence_spans
            lines = self.lines(rel) or []
            text = chr(10).join(lines)
            spans = list(_draft_cuts(text)) if 'AI-DRAFT' in text else []
            if self.drop_private and '<!--' in text:
                spans += private_fence_spans(text)
            out: set[int] = set()
            if spans:
                starts, pos = [], 0
                for line in lines:
                    starts.append(pos)
                    pos += len(line) + 1
                for n, start in enumerate(starts, 1):
                    end = start + len(lines[n - 1])
                    if any(a <= start and end <= b for a, b in spans):
                        out.add(n)
            self._hidden[rel] = out
        return self._hidden[rel]

    def path(self, rel: str) -> Path:
        """Where an alias-form path is on disk, through fha.yaml `roots:`
        (a transcript kept in an outside documents folder), as the build
        reads it."""
        if self._config is None:
            self._config = load_fha_yaml(self.root) or {}
        return resolve_path(rel, self._config, self.root)

    def lines(self, rel: str) -> list[str] | None:
        if rel not in self._lines:
            try:
                self._lines[rel] = self.path(rel).read_text(
                    encoding='utf-8', errors='replace').splitlines()
            except OSError:
                self._lines[rel] = None
        return self._lines[rel]

    def line_of(self, rel: str, pattern: str) -> int | None:
        rx = re.compile(pattern, re.I)
        for n, line in enumerate(self.lines(rel) or (), 1):
            if rx.search(line):
                return n
        return None


def _front_matter_end(lines: list[str]) -> int:
    if not lines or lines[0].strip() != '---':
        return 0
    for n in range(1, len(lines)):
        if lines[n].strip() in ('---', '...'):
            return n + 1
    return 0


def _field_line(files: _Files, rel: str, names: list[str]) -> tuple[int | None, str | None]:
    """(line, name) of the first of `names` in the file's front matter."""
    found = _field_lines(files, rel, names)
    return found[0] if found else (None, None)


def _field_lines(files: _Files, rel: str, names: list[str]) -> list[tuple[int, str]]:
    """[(line, name)] of each of `names` that is in the file's front matter."""
    lines = files.lines(rel) or []
    end = _front_matter_end(lines)
    out = []
    for name in names:
        for n in range(end):
            if re.match(rf'{re.escape(name)}\s*:', lines[n]):
                out.append((n + 1, name))
                break
    return out


def _heading_line(files: _Files, rel: str, heading: str) -> int | None:
    return files.line_of(rel, rf'^##\s+{re.escape(heading)}\s*$')


# The words in a `TRACE` claims feed that are not claim types.
_CLAIM_WORDS = frozenset(('*', 'dated', 'places', 'roles', 'differ', 'source', 'place', 'event',
                          'people'))


def _claims_for(conn, ptype: str, rid: str, kinds: str, sources: set[str] | None = None) -> list[dict]:
    """The accepted claims about record `rid` of the kinds named (a comma
    list of claim types; '*' and the other words in `TRACE` mean any), as
    near as the index alone can tell: used only when the traced build's own
    code cannot be asked (`_site_claims`)."""
    types = [k for k in kinds.split(',') if k and k not in _CLAIM_WORDS]
    # A denial ("not born in 1900") is never the evidence for a fact the
    # page states, as the site picks them (`_person_picked_vitals`); a
    # source's own claim list shows it, so a source keeps it.
    where, args = ["c.status = 'accepted'", 'COALESCE(c.negated, 0) = 0'], []
    if ptype in ('person', 'family'):
        pids = rid.split('_') if ptype == 'family' else [rid]
        where.append(f'c.id IN (SELECT claim_id FROM claim_persons WHERE person_id IN '
                     f'({",".join("?" * len(pids))}))')
        args += pids
    elif ptype == 'source':
        where = ['c.source_id = ?']
        args.append(rid)
    elif ptype == 'place':
        where.append('c.place_id = ?')
        args.append(rid)
    elif ptype == 'event':
        where.append('(c.id IN (SELECT claim_id FROM event_claims WHERE event_id = ?) '
                     'OR c.source_id IN (SELECT source_id FROM event_sources WHERE event_id = ?))')
        args += [rid, rid]
        if kinds == 'people':
            # Only what the records say of the event's own people.
            where.append('c.id IN (SELECT claim_id FROM claim_persons WHERE person_id IN '
                         '(SELECT person_id FROM event_people WHERE event_id = ?))')
            args.append(rid)
    else:
        return []
    if kinds == 'roles' and ptype == 'person':
        # The friend, associate and neighbour ties, as Friends & associates reads them.
        where.append(f'c.id IN (SELECT claim_id FROM relationships WHERE person_id = ? '
                     f'AND rel IN ({",".join("?" * len(_SOCIAL_TIES))}))')
        args += [rid, *_SOCIAL_TIES]
    if kinds == 'places':
        where.append('c.place_id IS NOT NULL')
    if types:
        where.append(f'c.type IN ({",".join("?" * len(types))})')
        args += types
    if sources:
        where.append(f'c.source_id IN ({",".join("?" * len(sources))})')
        args += sorted(sources)
    rows = _all(conn, 'SELECT c.id, c.type, c.status, c.value, c.date_edtf, c.source_id, s.path '
                f'FROM claims c LEFT JOIN sources s ON s.id = c.source_id WHERE {" AND ".join(where)} '
                'ORDER BY c.date_min, c.id', args)
    if ptype in ('person', 'family'):
        pids = {normalize_id(p) for p in (rid.split('_') if ptype == 'family' else [rid])}
        rows = [r for r in rows if _about(conn, r['id'], r['type'], pids)]
    return [{'id': r['id'], 'type': r['type'], 'status': r['status'], 'source': r['source_id'],
             'file': _rel(r['path']), 'value': r['value'] or '', 'date': r['date_edtf'] or ''}
            for r in rows]


def _site_claims(ctx: dict, conn, what: str) -> list[dict] | None:
    """The claims part `ctx['area']` of the page is drawn from. With the
    traced build's own builder, exactly the ones its code picks
    (`_SiteBuilder.trace_claims`), or None when it has no per-record
    selection to name; with no builder (an index alone), the accepted
    claims of the kinds named, as near as the index can tell."""
    site = ctx.get('site')
    if site is None:
        return _claims_for(conn, ctx['type'], ctx['id'], what)
    try:
        ids = site.trace_claims(ctx['type'], ctx['id'], ctx.get('area') or '',
                                Path(ctx['out_dir']) / _TYPE_DIRS.get(ctx['type'], ''))
    except Exception:  # noqa: BLE001 - a part the builder cannot answer for: name none
        return None
    if ids is None:
        return None
    # The build's own choice stands as it is: no second filter by the map's
    # claim types (the roles panel also reads `relationship` claims).
    return _claim_rows(conn, ids)


# Said when the build's own code could not be asked (`_site_view`).
_FROM_INDEX = (' (read from the search index, not from the build: the page may show fewer '
               'of them)')
_TYPE_DIRS = {'person': 'persons', 'source': 'sources', 'place': 'places', 'event': 'events'}


def _claim_rows(conn, ids: list[str]) -> list[dict]:
    """Claims by ID, in the order given, shaped as `_claims_for` gives them."""
    out = []
    for cid in ids:
        r = _one(conn, 'SELECT c.id, c.type, c.status, c.value, c.date_edtf, c.source_id, s.path '
                 'FROM claims c LEFT JOIN sources s ON s.id = c.source_id WHERE c.id = ?', (cid,))
        if r:
            out.append({'id': r['id'], 'type': r['type'], 'status': r['status'],
                        'source': r['source_id'], 'file': _rel(r['path']), 'value': r['value'] or '',
                        'date': r['date_edtf'] or ''})
    return out


def _site_view(root: Path, out_dir: Path, head: dict | None, conn, ptype: str, rid: str | None):
    """(the site's own builder for the traced folder's kind of build, the
    records each Key facts row of a person page cites) - the same code that
    built the page, so the trace names only what the page used - or
    (None, None) when it cannot be set up (then the trace answers from the
    index alone). Writes nothing."""
    if conn is None:
        return None, None
    import contextlib
    import io
    mode = (head or {}).get('mode') or ('linked' if Path(out_dir).name == 'site-linked'
                                        else 'standalone')
    try:
        from _lib import load_site_module
        site_mod = load_site_module()
        builder = site_mod._SiteBuilder(conn, Path(root), load_fha_yaml(root) or {}, Path(out_dir),
                                        linked=mode != 'standalone', picture_pool=False)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            builder.prepare()
            pages = {'person': builder.person_pages, 'source': builder.source_pages,
                     'place': builder.place_pages, 'event': builder.event_views}.get(ptype)
            if pages is not None and rid and normalize_id(rid) not in {normalize_id(p) for p in pages}:
                # The build would give this record no page now (its files are
                # gone, or it became private): its view of the page is not
                # the one that made it, so the trace answers from the index.
                builder.close()
                return None, None
            evidence = None
            if ptype == 'person' and rid:
                summary = builder._person_summary(rid, Path(out_dir) / 'persons')
                evidence = {fkey: [rec['id'] for rec in builder._fact_cited(found)]
                            for _row, fkey, _picked, found in builder._fact_evidence(rid, summary)}
    except Exception:  # noqa: BLE001 - the trace still answers from the index
        return None, None
    return builder, evidence


def _about(conn, claim_id: str, claim_type: str, pids: set[str]) -> bool:
    """Is the claim about one of `pids`, not only naming them? A birth
    record names the parents and a death record the informant; the page
    reads a vital claim as a person's own only when it is
    (`_lib.claim_is_own_vital`, as `_SiteBuilder._claim_is_own_vital`), and
    any other claim by its subjects (`_lib.claim_subjects`)."""
    ctype = str(claim_type or '').strip().lower()
    if ctype in VITAL_SUBJECT_ROLES:
        return any(claim_is_own_vital(conn, pid, claim_id, ctype) for pid in pids)
    rows = _all(conn, 'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                'ORDER BY position', (claim_id,))
    pairs = claim_role_pairs((normalize_id(str(r[0])), r[1]) for r in rows)
    return bool(pids & set(claim_subjects(ctype, pairs)))


# - the build's record of the page -

def build_state(root: Path, head: dict | None, finished: bool, files: list[str],
                reads: dict | None = None, *, updated: Path | None = None,
                again: str = 'fha site') -> dict:
    """How far the last build of the folder can be trusted for this page, in
    plain words: 'missing' (no record), 'unfinished', 'stale' (a file the
    page is made from changed after the build), 'updated' (`fha site page`
    wrote it since) or 'ok'. `updated` is the page's own file when something
    has written it since the last whole build (`site_touched`), and `again`
    the command that brings the rest of the folder up to date."""
    if head is None:
        return {'state': 'missing', 'changed': [], 'words': (
            'There is no record of the last build of this site folder, so this answer comes '
            'from what each part of a page is made of, not from the build itself. '
            'Run `fha site` to build it with a record.')}
    if not finished:
        return {'state': 'unfinished', 'changed': [], 'words': (
            'The last build of this folder did not finish, so the page may be older than your '
            'records. Run `fha site` to finish it.')}
    inputs = head.get('inputs') or {}
    changed = []
    # The same comparison a quick build makes (`site_changes`): the
    # archive files the page is made from against the build's record of
    # them, the outside files the page read against what it read, and
    # fha.yaml against the settings the build used.
    if 'config' in head and site_journal.file_sig(Path(root) / 'fha.yaml') != head['config']:
        changed.append('fha.yaml')
    for path, sig in (reads or {}).items():
        if site_journal.file_sig(path) != sig:
            try:
                changed.append(_rel(Path(path).resolve().relative_to(Path(root).resolve())))
            except (ValueError, OSError):
                changed.append(str(path))
    for rel in dict.fromkeys(files):
        if rel in changed:
            continue
        if rel in inputs and site_journal.file_sig(Path(root) / rel) != inputs[rel]:
            changed.append(rel)
        elif rel not in inputs and (Path(root) / rel).is_file() and rel.split('/', 1)[0] in (
                'people', 'sources', 'places', 'events', 'notes'):
            changed.append(rel)
    if updated is not None:
        try:
            written = updated.stat().st_mtime_ns
            since = [rel for rel in changed if (Path(root) / rel).stat().st_mtime_ns > written]
        except OSError:
            since = changed or ['this page']
        if not since:
            return {'state': 'updated', 'changed': [], 'words': (
                'This page was updated on its own after the last whole build of this folder. '
                f'The lists, charts and other pages wait for `{again}`.')}
        changed = since
    if changed:
        listed = ', '.join(changed[:3]) + (f' and {len(changed) - 3} more' if len(changed) > 3 else '')
        return {'state': 'stale', 'changed': changed, 'words': (
            f'This page was built before {listed} last changed, so it may not show that change '
            'yet. Run `fha site` to bring it up to date.')}
    return {'state': 'ok', 'changed': [], 'words': 'The page was built from your records as they are now.'}


# - finding the page -

class TraceError(Exception):
    """The page or the part asked for cannot be traced; the message is for the owner."""


def _site_folder_of(path: Path) -> Path | None:
    for folder in [path.parent, *path.parent.parents]:
        if (folder / '.fha-site').exists():
            return folder
    return None


def resolve_page(root: Path, out_dir: Path, page: str) -> tuple[Path, str, str]:
    """(site folder, page path inside it, `#anchor` or '') for what the owner
    typed: a path in the site folder, a full path, a file:// or http:// address,
    or a record ID."""
    page = (page or '').strip().strip('"\'')
    fragment = ''
    if re.match(r'^(?:https?|file):', page, re.I):
        parts = urlsplit(page)
        fragment = unquote(parts.fragment)
        if parts.scheme.lower() == 'file':
            from urllib.request import url2pathname
            raw = url2pathname(parts.path)
            if parts.netloc and parts.netloc.lower() != 'localhost':
                raw = f'//{parts.netloc}{raw}'
            page = raw
        else:
            segs = [s for s in unquote(parts.path).split('/') if s]
            if not segs or not segs[-1].lower().endswith('.html'):
                segs.append('index.html')
            for i in range(len(segs)):       # a site served under a base path
                rel = '/'.join(segs[i:])
                if (out_dir / rel).is_file():
                    return out_dir, rel, fragment
            return out_dir, '/'.join(segs), fragment
    elif '#' in page and not Path(page).exists():
        page, fragment = page.rsplit('#', 1)
    if _ID_RE.fullmatch(page):
        rid = page.lower()
        folder = _PAGE_DIRS.get(rid[0])
        if folder is None:
            raise TraceError(f'{page} is not a record with a page of its own. Give a page of the '
                             'site instead, for example persons/p-....html.')
        return out_dir, f'{folder}/{rid}.html', fragment
    path = Path(page)
    if path.is_absolute():
        found = _site_folder_of(path)
        if found is not None:
            return found, _rel(path.relative_to(found)), fragment
        try:
            return out_dir, _rel(path.resolve().relative_to(out_dir.resolve())), fragment
        except ValueError:
            raise TraceError(f'{page} is not a page of a site built by fha site (no site folder '
                             'around it).') from None
    rel = _rel(page).lstrip('./') if page not in ('', '/', '.') else 'index.html'
    if not (out_dir / rel).exists() and (Path(root) / rel).exists():
        # A path from the archive's own folder (generated/site/persons/...).
        found, inner, _none = resolve_page(root, out_dir, str(Path(root).absolute() / rel))
        return found, inner, fragment
    if (out_dir / rel).is_dir():
        rel = rel.rstrip('/') + '/index.html'
    if not rel.lower().endswith('.html'):
        rel += '.html'
    return out_dir, rel, fragment


def _page_type_from_path(rel: str) -> str:
    top = rel.split('/', 1)[0] if '/' in rel else ''
    if top in _TYPE_OF_DIR:
        return _TYPE_OF_DIR[top]
    stem = Path(rel).stem
    return 'home' if stem == 'index' else stem


# - answering -

def _resolve_feed(feed: Feed, ctx: dict, files: _Files, conn) -> dict:
    """One feed as an answer line: the words, and where in the archive."""
    root, rid, ptype, main = ctx['root'], ctx['id'], ctx['type'], ctx['main']
    out = {'kind': feed.kind, 'what': feed.what, 'words': feed.words, 'how': 'map'}
    what = feed.what.replace('{id}', rid or '')
    if feed.kind == FIELD and ptype == 'family' and len(ctx['files']) > 1:
        # One part per partner: both partners' own files.
        out['files'] = []
        for rel in ctx['files']:
            found = _field_lines(files, rel, what.split(','))
            out['files'].append({'file': rel, 'role': ', '.join(n for _l, n in found),
                                 'line': found[0][0] if found else None})
    elif feed.kind == LINKED:
        ids = [i for i in (ctx.get('links') or {}).get(ctx.get('area') or '', []) if i.startswith('s-')]
        out['sources'] = []
        for sid in ids:
            row = _one(conn, 'SELECT title, path FROM sources WHERE id = ?', (sid,))
            out['sources'].append({'id': sid, 'title': row['title'] if row else '',
                                   'file': _rel(row['path']) if row else ''})
        if len(out['sources']) == 1:
            out['file'] = out['sources'][0]['file']
    elif feed.kind == FIELD and main:
        found = _field_lines(files, main, what.split(','))
        out.update(file=main, field=', '.join(name for _n, name in found) or what.split(',')[0],
                   line=found[0][0] if found else None)
        if not found:
            out['words'] += ' (not in the file now)'
    elif feed.kind == HEADING:
        target = main
        if target is None:
            return out
        out['file'] = target
        if what == '*':
            out['line'] = None
        else:
            out['heading'] = what
            out['line'] = _heading_line(files, target, what)
            if out['line'] is None:
                out['words'] += ' (not in the file now)'
    elif feed.kind == CLAIMS and rid and ptype in ('person', 'source', 'place', 'event', 'family'):
        claims = _site_claims(ctx, conn, what)
        if claims is None:
            return out          # the tools work the list out: no records to name one by one
        if ctx.get('site') is None:
            out['words'] += _FROM_INDEX
        for c in claims:
            c['line'] = files.line_of(c['file'], re.escape(c['id'])) if c['file'] else None
        out['claims'] = claims            # all of them: the words show the first few
    elif feed.kind == PLACES:
        out['file'] = 'places/places.yaml'
        if ptype == 'place' and rid:
            out['line'] = files.line_of('places/places.yaml', rf'^\s*-?\s*id:\s*{re.escape(rid)}\b')
    elif feed.kind == NOTE:
        out['file'] = what
        if not what.endswith('/') and not (Path(root) / what).exists():
            out['words'] += ' (no such file yet)'
    elif feed.kind == SETTING:
        out['file'] = 'fha.yaml'
        out['field'] = what.split(',')[0]
        out['line'] = _yaml_key_line(files, 'fha.yaml', ['site'] + out['field'].split('.'))
    elif feed.kind == FILES and ptype == 'source' and rid:
        if what in ('transcript', 'translation'):
            # The file the page shows the words of, picked as the site picks
            # it (`source_text_files`): a transcript, a transcription,
            # extracted text or a typed record with no role.
            from _lib import load_site_module
            rows = _all(conn, 'SELECT path, role FROM source_files WHERE source_id = ? '
                        'ORDER BY rowid', (rid,))
            shown = load_site_module().source_text_files(rows).get(what)
            rows = [r for r in rows if r['path'] == shown]
        else:
            rows = _all(conn, 'SELECT path, role FROM source_files WHERE source_id = ? '
                        'ORDER BY is_primary DESC, path', (rid,))
        out['files'] = [{'file': _rel(r['path']), 'role': r['role'] or ''} for r in rows]
        if out['files'] and len(out['files']) == 1:
            out['file'] = out['files'][0]['file']
    return out


def _yaml_key_line(files: _Files, rel: str, keys: list[str]) -> int | None:
    lines = files.lines(rel) or []
    want, depth, indent = keys, 0, -1
    for n, line in enumerate(lines, 1):
        m = re.match(r'^(\s*)([A-Za-z_][\w-]*)\s*:', line)
        if not m:
            continue
        ind = len(m.group(1))
        if ind <= indent and depth:
            return None                   # left the block without finding the key
        if m.group(2) == want[depth] and ind > indent:
            depth, indent = depth + 1, ind
            if depth == len(want):
                return n
    return None


def _yaml_path_at(lines: list[str], n: int) -> str:
    """The dotted key path a YAML line sits under (`site.hero.tagline`)."""
    path: list[tuple[int, str]] = []
    for line in lines[:n]:
        m = re.match(r'^(\s*)(?:-\s+)?([A-Za-z_][\w-]*)\s*:', line)
        if not m:
            continue
        ind = len(m.group(1))
        while path and path[-1][0] >= ind:
            path.pop()
        path.append((ind, m.group(2)))
    return '.'.join(k for _i, k in path)


# Front-matter keys the tools keep in step with others (`aliases:` mirrors the
# name and other names), or that are no one's words: a match there is not
# where the words are written.
_TOOL_KEPT = frozenset({'id', 'aliases', 'created', 'tier', 'version'})


def _key_at(rel: str, lines: list[str], n: int, fm_end: int) -> str:
    """The key path line `n` sits under; in places.yaml, inside its place's
    entry (`hierarchy`, `notes`), the entry's `id` left off."""
    path = _yaml_path_at(lines[:fm_end] if 0 < n <= fm_end else lines, n)
    if rel == 'places/places.yaml' and path.startswith('id.'):
        path = path[3:]
    return path


def _place_entry(lines: list[str], lid: str) -> tuple[int, int] | None:
    """(first, last) line numbers of place `lid`'s entry in places.yaml."""
    start = None
    for n, line in enumerate(lines, 1):
        if start is None:
            if re.match(rf'^-\s+id:\s*{re.escape(lid)}\b', line):
                start = n
        elif re.match(r'^-\s', line):
            return start, n - 1
    return (start, len(lines)) if start else None


def _entry_id(lines: list[str], n: int) -> str | None:
    """The id of the YAML list entry line `n` sits in (a place in
    places.yaml), or None."""
    for line in reversed(lines[:n]):
        m = re.match(r'^-\s+id:\s*(\S+)', line)
        if m:
            return m.group(1)
        if re.match(r'^-\s', line):
            break
    return None


def _claim_at(lines: list[str], n: int) -> str | None:
    """The claim (`id: c-...`) whose block line `n` sits in, or None."""
    first = n
    while first > 1 and not re.match(r'^-\s', lines[first - 1]) and not lines[first - 1].startswith('#'):
        first -= 1
    last = n
    while last < len(lines) and not re.match(r'^(?:-\s|#)', lines[last]):
        last += 1
    for line in lines[first - 1:last]:
        m = re.search(r'\bid:\s*["\']?(c-[0-9a-z]+)', line)
        if m:
            return m.group(1)
    return None


# The parts of a claim a page shows: its words, the organization, the date
# and the place (`_source_claims`, the timeline, the Key facts). Its `notes:`,
# review marks and evidence grades are the archive's paperwork and are shown
# nowhere (AGENTS.md), so words found there are not where a page's words come
# from.
_CLAIM_SHOWN_KEYS = frozenset(('value', 'value_org', 'date', 'place_text', 'place'))
# Front-matter keys of a record file that no page shows.
_FM_UNSHOWN_KEYS = frozenset(('notes', 'reviewed', 'reviewed_by', 'anchor', 'information',
                              'evidence', 'confidence', 'corroborates', 'hypothesis', 'status',
                              'restricted', 'original_filename', 'is_primary', 'role', 'sha256'))


def _claim_key_at(lines: list[str], n: int) -> str | None:
    """The key of the claim field line `n` belongs to (`value`, `notes`,
    ...), following a folded line back to its key."""
    for k in range(n, 0, -1):
        m = re.match(r'^(?:-\s+|\s{2})([A-Za-z_]+)\s*:', lines[k - 1])
        if m:
            return m.group(1)
        if re.match(r'^(?:-\s|#|```)', lines[k - 1]):
            return None
    return None


def _left_off_headings(page: _Page, ptype: str) -> frozenset:
    """The `## Headings` (lower case) of the parts this page does not show
    (`site: hide:`, or nothing to show), less any heading a part it does show
    is made from."""
    shown = {s['name'] for s in page.sections}
    heads: dict[str, set[str]] = {}
    for name, entry in TRACE.get(ptype, {}).items():
        for feed in entry.feeds:
            if feed.kind == HEADING and feed.what != '*':
                heads.setdefault(feed.what.lower(), set()).add(name)
    return frozenset(h for h, names in heads.items() if not names & shown)


def _search_file(files: _Files, rel: str, query: str, *, place: str | None = None,
                 claim: str | None = None, under: str | None = None,
                 skip: frozenset = frozenset()) -> dict | None:
    """Where in file `rel` the words are written: {'file', 'line',
    'heading' or 'field', and 'claim' or 'place' when the line is part of
    one}, or None. Lines the tools write (generated blocks, the tool notes,
    a person file's summary lines, `aliases:`), and YAML comments, are not
    counted. In places.yaml with `place`, only that place's entry."""
    lines = files.lines(rel)
    if not lines:
        return None
    is_yaml = rel.endswith(('.yaml', '.yml'))
    fm_end = 0 if is_yaml else _front_matter_end(lines)
    span = _place_entry(lines, place) if (place and rel == 'places/places.yaml') else None
    if place and rel == 'places/places.yaml' and span is None:
        return None
    usable: list[tuple[int, str]] = []
    heading, generated = None, False
    headings: dict[int, str | None] = {}
    hidden = files.hidden(rel)
    for n, line in enumerate(lines, 1):
        if span and not span[0] <= n <= span[1]:
            continue
        if n in hidden:
            continue                          # private or a draft: on no page of this site
        if (is_yaml or n <= fm_end) and line.lstrip().startswith('#'):
            continue
        if (is_yaml or n <= fm_end) and _key_at(rel, lines, n, fm_end).split('.')[0] in _TOOL_KEPT:
            continue
        if (is_yaml or n <= fm_end) and _LINK_ONLY.match(line):
            continue                          # a link to another record: its words are that record's
        if not is_yaml and n <= fm_end and set(
                _key_at(rel, lines, n, fm_end).split('.')) & _FM_UNSHOWN_KEYS:
            continue                          # a field no page shows
        if n > fm_end and not is_yaml:
            if 'GENERATED-BEGIN' in line:
                generated = True
            if 'GENERATED-END' in line:
                generated = False
                continue
            m = re.match(r'^##\s+(.+?)\s*$', line)
            if m:
                heading = m.group(1)
            if generated or line.lstrip().startswith('>'):
                continue
            if (heading or '').lower() == 'claims' and (
                    _claim_key_at(lines, n) not in _CLAIM_SHOWN_KEYS):
                continue                      # a claim's notes and marks: shown on no page
            if heading is None and re.match(r'^\*\*[^*]+:\*\*', line):
                continue                      # a person file's generated summary lines
        if claim and ((heading or '').lower() != 'claims' or _claim_at(lines, n) != claim):
            continue                          # only that claim's own lines
        if under and (heading or '').lower() != under.lower():
            continue                          # only the traced part's own `## Heading`
        if heading and heading.lower() in skip:
            continue                          # a part this page leaves off
        headings[n] = heading
        usable.append((n, line))
    hit = None
    for n, line in usable:
        if query in _plain_md(line):
            hit = n
            break
    if hit is None and not is_yaml:
        para: list[tuple[int, str]] = []
        for n, line in usable + [(0, '')]:
            if line.strip() and n:
                para.append((n, line))
                continue
            if para and query in _plain_md(' '.join(t for _n, t in para)):
                hit = para[0][0]
                break
            para = []
    if hit is None:
        return None
    out = {'file': rel, 'line': hit}
    if is_yaml:
        out['field'] = _key_at(rel, lines, hit, fm_end)
        if rel == 'places/places.yaml':
            out['place'] = _entry_id(lines, hit)
    elif hit <= fm_end:
        out['field'] = _yaml_path_at(lines[:fm_end], hit)
    elif headings.get(hit):
        out['heading'] = headings[hit]
        claim = _claim_at(lines, hit) if headings[hit].lower() == 'claims' else None
        if claim:
            out['claim'] = claim
    if not out.get('field'):
        out.pop('field', None)
    return out


def _record_of_file(rel: str) -> str | None:
    m = re.search(r'_([psle]-[0-9a-z]+)\.md$', rel, re.I)
    return m.group(1).lower() if m else None


_LINK_ONLY = re.compile(r'''^\s*(?:-\s*|[\w.-]+:\s*)?["']?\[\[[^\]]+\]\]["']?\s*,?\s*$''')
_STORY_SET = ('title', 'summary', 'author', 'date', 'created', 'share', 'restricted')
_PLACE_FLAGS = {'kind': '--kind WORD', 'alt_names': '--aka NAME', 'aka': '--aka NAME',
                'history': '--history "PERIOD | HIERARCHY"', 'coords': '--coords "LAT, LON"'}


def _edit_for_hit(hit: dict, ctx: dict) -> str:
    """The command or file that changes words found at `hit`."""
    rel, line = hit['file'], hit.get('line')
    heading, field = hit.get('heading'), hit.get('field') or ''
    near = f'edit {rel} near line {line}' if line else f'edit {rel}'
    if hit.get('claim'):
        return FACT_EDIT
    if rel == 'notes/home.md':
        return 'fha site home --text "..." (`fha site home --show` prints the words as they are now)'
    if rel == 'fha.yaml':
        return f'fha site set {field[5:]} "..."' if field.startswith('site.') else near
    if rel == 'places/places.yaml':
        lid = hit.get('place') or (ctx['id'] if ctx['type'] == 'place' else None) or 'l-...'
        key = field.split('.')[0]
        if key == 'notes':
            return f'fha places edit-note {lid} --old-text "..." --text "..."'
        if key in _PLACE_FLAGS:
            return f'fha places set {lid} {_PLACE_FLAGS[key]}'
        if key:
            return f'edit the `{key}:` line of {lid} in places/places.yaml (line {line})'
        return near
    if rel == 'notes/discoveries.md':
        return '`fha confirm discovery --list`, then `fha confirm discovery --edit N "new words"`'
    if rel.startswith('notes/narratives/'):
        name = Path(rel).stem
        key = field.split('.')[0]
        if key in _STORY_SET:
            return f'fha story set {name} --{key} "..."'
        if field:
            return f'edit the `{key}:` lines in {rel} (line {line})'
        return f'fha story edit {name} --text "..." (or `fha story edit-note {name} --old-text "..." --text "..."`)'
    rid = _record_of_file(rel)
    if rid and rid.startswith('p-'):
        key = field.split('.')[0]
        section = {'biography': 'biography', 'stories': 'stories', 'research notes': 'research',
                   'open questions': 'questions'}.get((heading or '').lower())
        if section == 'biography':
            return (f'fha person edit {rid} --section biography --text "..." (it writes the whole '
                    'Biography: give all of it, with --dry-run first to see the change)')
        if section:
            return f'fha person edit-note {rid} --section {section} --old-text "..." --text "..."'
        if (heading or '').lower() == 'friends & family':
            return f'edit {rel} near line {line} (your line under ## Friends & Family)'
        if key == 'name':
            return f'fha person rename {rid} "New Name" (add --keep-variant to keep the old one)'
        if key in ('name_variants', 'also_known_as', 'married_name', 'name_at_birth'):
            return (f'fha person aka {rid} --field {key} --add "NAME" '
                    f'(or `fha person aka {rid} --field {key} --remove "NAME"`)')
        if key == 'tags':
            return f'fha person tag {rid} --add TAG (or --remove TAG)'
        if key == 'summary':
            return f'edit the `summary:` line in {rel} yourself (your own words; no command writes it)'
        return near
    if rid and rid.startswith('s-'):
        if field.split('.')[0] == 'title':
            return f'fha source set-title {rid} "New title"'
        if field.split('.')[0] == 'display_title':
            return f'fha source set-display-title {rid} "Title for relatives"'
        if field.split('.')[0] == 'display_note':
            return f'fha source set-display-note {rid} "A sentence for relatives"'
        if (heading or '').lower() == 'notes':
            return f'fha source edit-note {rid} --old-text "..." --text "..."'
        return near
    if rid and rid.startswith('e-'):
        if (heading or '').lower() == 'story':
            return (f'fha event edit {rid} --section story --text "..." (it writes the whole '
                    'Story: give all of it, with --dry-run first)')
        if (heading or '').lower() == 'notes':
            return f'fha event edit-note {rid} --section notes --old-text "..." --text "..."'
        if field:
            return f'edit the `{field.split(".")[0]}:` line in {rel} (line {line})'
        return near
    if rid and rid.startswith('l-') and heading:
        return f'edit {rel} under ## {heading} (the place-research skill drafts new words)'
    return near


def _hidden_note(files: _Files, rel: str | None, heading: str | None, rid: str | None) -> str:
    """A sentence naming what a part holds that the shared page does not
    show (an AI draft not yet accepted, private words) or that a whole-part
    write would drop (a picture line in notes/home.md), or ''."""
    lines = files.lines(rel) if rel else None
    if not lines:
        return ''
    if rel == 'notes/home.md':
        pics = [n for n, line in enumerate(lines, 1) if '![[' in line]
        if not pics:
            return ''
        where = ', '.join(f'line {n}' for n in pics[:3])
        return (f' notes/home.md also holds a picture ({where}, a `![[...]]` line): '
                '`fha site home --text` writes the whole file, so keep that line in the new words, '
                f'or edit notes/home.md near the words you want to change.')
    if not heading or heading == '*':
        return ''
    start = _first_line(lines, rf'^##\s+{re.escape(heading)}\s*$')
    if start is None:
        return ''
    found = []
    for n in range(start + 1, len(lines) + 1):
        line = lines[n - 1]
        if re.match(r'^##\s', line):
            break
        if 'AI-DRAFT' in line and not any(k == 'draft' for k, _n in found):
            found.append(('draft', n))
        elif re.search(r'<!--\s*private', line, re.I) and not any(k == 'private' for k, _n in found):
            found.append(('private', n))
    if not found:
        return ''
    words = {'draft': 'an AI draft not yet accepted', 'private': 'private words'}
    held = ' and '.join(f'{words[k]} (line {n})' for k, n in found)
    out = (f' Under ## {heading}, {rel} also holds {held}, which the shared page does not show, '
           'so they cannot be copied from the page. A command that writes the whole part would '
           f'replace them: edit {rel} near line {found[0][1]}')
    if any(k == 'draft' for k, _n in found) and rid:
        out += f', or accept the draft with `fha confirm draft {rid}`'
    if rid and rid.startswith('p-'):
        out += f'; to add a line, `fha person note {rid}`'
    return out + '.'


def _first_line(lines: list[str], pattern: str) -> int | None:
    rx = re.compile(pattern, re.I)
    return next((n for n, line in enumerate(lines, 1) if rx.search(line)), None)


def _format_edit(edit: str, ctx: dict) -> str:
    linked = [i for i in (ctx.get('links') or {}).get(ctx.get('area') or '', []) if i.startswith('s-')]
    return (edit.replace('{id}', ctx['id'] or 'ID')
            .replace('{file}', ctx['main'] or 'the record file')
            .replace('{linked}', ', '.join(linked) if linked else 'the source the page links there'))


def _with_hidden(edit: str, feeds: list[dict], files: _Files, rid: str | None) -> str:
    """`edit`, followed by what the part's own files hold that the page
    does not show (`_hidden_note`)."""
    for feed in feeds:
        if feed.get('file') == 'notes/home.md' or (feed.get('kind') == HEADING and feed.get('file')):
            note = _hidden_note(files, feed['file'], feed.get('heading'), rid)
            if note and note not in edit:
                edit += note
    return edit


def _section_answer(name: str, ctx: dict, files: _Files, conn, page: _Page | None) -> dict:
    entry = TRACE.get(ctx['type'], {}).get(name)
    about = SECTIONS.get(ctx['type'], {}).get(name, '')
    shown = next((s for s in (page.sections if page else ()) if s['name'] == name), None)
    ctx = dict(ctx, area=name)
    feeds = [_resolve_feed(f, ctx, files, conn) for f in entry.feeds] if entry else []
    out = {
        'section': name, 'about': about,
        'heading': shown['heading'] if shown else '',
        'on_page': shown is not None,
        'how': 'map',
        'feeds': feeds,
        'edit': _with_hidden(_format_edit(entry.edit, ctx), feeds, files, ctx['id'])
                if entry else TOOLS_EDIT,
        'looks': LOOKS.replace('{name}', name) + (
            f' To leave this part off this page: `fha site hide {ctx["id"]} {name}`.'
            if ctx['type'] in ('person', 'source', 'place') and ctx['id'] else ''),
    }
    rows = _timeline_rows(ctx, name)
    if rows is not None:
        out['rows'] = rows
    return out


def _part_answer(part: str, ctx: dict, files: _Files, conn) -> dict:
    parts = {**PARTS.get('*', {}), **PARTS.get(ctx['type'], {})}
    label, entry = parts[part]
    ctx = dict(ctx, area=part)
    people = [i for i in (ctx.get('links') or {}).get(part, []) if i.startswith('p-')]
    if ctx['type'] == 'home' and people:
        # The featured ancestor's line is that person's own `summary:`.
        row = _one(conn, 'SELECT path FROM persons WHERE id = ?', (people[0],))
        ctx = dict(ctx, main=_rel(row['path']) if row else None)
    feeds = [_resolve_feed(f, ctx, files, conn) for f in entry.feeds]
    out = {'section': None, 'part': part, 'about': label, 'how': 'map', 'feeds': feeds,
           'edit': _with_hidden(_format_edit(entry.edit, ctx), feeds, files, ctx['id'])}
    rows = _timeline_rows(ctx, part)
    if rows is not None:
        out['rows'] = rows
    return out


def _timeline_rows(ctx: dict, part: str) -> list[dict] | None:
    """A person page's timeline row by row, from the build's own code
    (`_SiteBuilder.trace_timeline_rows`): each row's date, words, the rule
    that made it and every record behind it, and the rows a drop step left
    off. None for any other part, or with no builder to ask."""
    site = ctx.get('site')
    if part != 'timeline' or ctx.get('type') != 'person' or site is None or not ctx.get('id'):
        return None
    try:
        return site.trace_timeline_rows(ctx['id'], Path(ctx['out_dir']) / _TYPE_DIRS['person'])
    except (sqlite3.Error, OSError):    # an index or folder gone mid-trace: the
        return None                     # trace still names the part's records


_RENAME = {
    'person': 'fha person rename {id} "New Name" (add --keep-variant to keep the old one)',
    'source': 'fha source set-title {id} "New title"',
    'story': 'fha story set {id} --title "New title"',
    'place': 'edit the `name:` line of {id} in places/places.yaml',
    'event': 'edit the `title:` line in {file}',
}


def _linked_name(link: tuple[str, str], query: str, ctx: dict, files: _Files, conn,
                 candidates: list[str]):
    """Words that sit wholly inside a link to another record: (hit, edit)
    when they are found as written, else (None, (edit, feed)) naming the
    linked record's name line. A link written with its own words
    (`[[p-...|her father]]`) is traced to where it is written, since
    renaming the record would not change them; otherwise the words are the
    record's name or title, in that record's file."""
    ltype, lid = link
    label = re.compile(rf'\[\[{re.escape(lid)}\|([^\]]+)\]\]', re.I)
    rec = record_files(Path(ctx['root']), conn, ltype, lid)
    name = _norm(rec['name'] or '')
    for rel in dict.fromkeys([*ctx['files'], *candidates]):
        hit = _search_file(files, rel, query)
        lines = files.lines(rel) or []
        if not hit or hit.get('claim'):
            continue
        if any(query in _norm(m.group(1)) and _norm(m.group(1)) != name
               for m in label.finditer(lines[hit['line'] - 1])):
            hit.update(kind=HEADING if hit.get('heading') else FIELD if hit.get('field') else NOTE,
                       what=hit.get('heading') or hit.get('field') or rel, how='exact',
                       words=f'the words of a link to {lid}, as written in your file')
            return hit, _with_hidden(_edit_for_hit(hit, ctx), [hit], files,
                                     _record_of_file(rel) or ctx['id'])
    rels = ['places/places.yaml'] if ltype == 'place' else [r for r in (rec['main'],) if r]
    lctx = dict(ctx, type=ltype, id=lid, main=rec['main'])
    for rel in rels:
        hit = _search_file(files, rel, query, place=lid if ltype == 'place' else None)
        if hit and not hit.get('claim'):
            hit.update(kind=FIELD if hit.get('field') else HEADING if hit.get('heading') else NOTE,
                       what=hit.get('field') or hit.get('heading') or rel, how='exact',
                       words=f'the name of the record this link goes to ({lid}), as written in its file')
            return hit, _with_hidden(_edit_for_hit(hit, lctx), [hit], files, lid)
    rel = rels[0] if rels else None
    key = 'name' if ltype in ('person', 'place') else 'title'
    line = None
    if rel and ltype == 'place':
        lines = files.lines(rel) or []
        span = _place_entry(lines, lid)
        if span:
            line = next((n for n in range(span[0], span[1] + 1)
                         if re.match(r'^\s*name\s*:', lines[n - 1])), span[0])
    elif rel:
        line, _f = _field_line(files, rel, [key])
    feed = {'kind': FIELD, 'what': key, 'how': 'map', 'file': rel, 'field': key, 'line': line,
            'words': f'the {key} of the record this link goes to ({lid})'}
    edit = _RENAME[ltype].replace('{id}', lid).replace('{file}', rel or 'its file')
    return None, (edit, feed)


def _cited_sources(conn, refs: set[str], page: _Page, files: _Files) -> list[dict]:
    out = []
    for ref in sorted(refs, key=lambda r: int(r.split('-')[1]) if r.split('-')[1].isdigit() else 0):
        sid = page.fn_source.get(ref)
        if not sid:
            continue
        row = _one(conn, 'SELECT title, path FROM sources WHERE id = ?', (sid,))
        out.append({'id': sid, 'note': ref, 'title': row['title'] if row else '',
                    'file': _rel(row['path']) if row else ''})
    return out


def _element_answer(found: dict, query: str | None, ctx: dict, files: _Files, conn,
                    page: _Page, candidates: list[str]) -> dict:
    """The answer for one place on the page (`found` is its context)."""
    section, part, fact = found.get('section'), found.get('part'), found.get('fact')
    if section and section in TRACE.get(ctx['type'], {}):
        base = _section_answer(section, ctx, files, conn, page)
    elif part:
        base = _part_answer(part, ctx, files, conn)
    else:
        base = {'section': None, 'about': 'A part of the page the tools lay out', 'how': 'map',
                'feeds': [{'kind': TOOLS, 'what': 'layout', 'words': 'the page\'s own layout and '
                           'wording', 'how': 'map'}], 'edit': TOOLS_EDIT}
    if section and part and part in {**PARTS.get('*', {}), **PARTS.get(ctx['type'], {})}:
        inner = _part_answer(part, ctx, files, conn)
        base.update(part=part, about=inner['about'], feeds=inner['feeds'], edit=inner['edit'])
    base['fact'] = fact
    base['also'] = base['feeds']
    exact: list[dict] = []
    edit = None
    refs = set(page.fact_refs.get(fact) or ()) if fact else set()
    if found.get('block') is not None:
        refs |= page.block_refs.get(found['block'], set())
    cited = _cited_sources(conn, refs, page, files) if refs else []
    # A second marriage row is `fact-marriage-2`: the number finds the row
    # and its footnotes; the kind of fact is `marriage`.
    kind = re.sub(r'-\d+$', '', fact) if fact else None
    # Words wholly inside a link (a spouse's name in the Married row) are
    # the linked record's name, whatever row or part the link sits in:
    # asked first, before the row's own records.
    link = found.get('link')
    in_link = bool(query and link and conn is not None)
    if in_link:
        hit, edit = _linked_name(link, query, ctx, files, conn, candidates)
        if hit:
            exact.append(hit)
        else:
            base['feeds'] = [edit[1]]
            base['edit'] = edit[0]
            edit = None
            query = None                      # a name from the linked record, not words to search for
    if fact and not in_link and ctx['type'] in ('person', 'family') and ctx['id']:
        kinds = ','.join(FACT_CLAIMS.get(kind, (kind,)))
        sources = {c['id'] for c in cited}
        evidence = ctx.get('evidence')
        from_index = False
        if kind in _VITAL_FACTS and evidence is not None:
            # The records the page itself cites for this row, chosen by the
            # site's own code (`_fact_evidence`) for this build's site.
            claims = _claim_rows(conn, evidence.get(fact, []))
        elif ctx.get('site') is not None:
            # A row the tools work out from several records (the children,
            # the places lived): the page names no one record behind it.
            claims = []
        else:
            claims = _claims_for(conn, ctx['type'], ctx['id'], kinds, sources or None) or (
                _claims_for(conn, ctx['type'], ctx['id'], kinds) if sources else [])
            from_index = True
        for c in claims:
            c['line'] = files.line_of(c['file'], re.escape(c['id'])) if c['file'] else None
        if claims and kind in _ONE_KIND_FACTS:
            exact.append({'kind': CLAIMS, 'what': kinds, 'how': 'exact', 'claims': claims,
                          'words': f'the accepted {kind} claim{"s" if len(claims) != 1 else ""} '
                                   'behind this row' + (_FROM_INDEX if from_index else '')})
            edit = FACT_EDIT
        elif claims:
            # A row drawn from several kinds of tie (children, the places
            # lived): the claims it may use, not proof of which it did.
            base['feeds'] = [{'kind': CLAIMS, 'what': kinds, 'how': 'map', 'claims': claims,
                              'words': f'the accepted {kinds.replace(",", ", ")} claims this row is '
                                       'drawn from' + (_FROM_INDEX if from_index else '')}]
            base['edit'] = FACT_EDIT
        elif kind in ('birth', 'death') and ctx['main']:
            fact = kind
            line, _f = _field_line(files, ctx['main'], [fact])
            if line:
                exact.append({'kind': FIELD, 'what': fact, 'how': 'exact', 'file': ctx['main'],
                              'field': fact, 'line': line,
                              'words': f'the guessed `{fact}:` line, with no record behind it yet'})
                edit = (f'fha person estimate {ctx["id"]} --{fact} DATE (a record that gives the '
                        'date is better: the process-source and review-claims skills)')
    if query and not exact and len(query) >= 6:
        place = ctx['id'] if ctx['type'] == 'place' else None
        # The part's own files first, in the order its map gives them: the
        # transcript a "Transcript" part shows before the record file.
        own = []
        # A part built from records: the words of those records first, each
        # in its own claim in its source's Claims block.
        scoped = [(c['file'], c['id']) for f in base['feeds'] for c in f.get('claims') or ()
                  if c.get('file')]
        for f in base['feeds']:
            own += [x['file'] for x in f.get('files') or () if x.get('file')]
            if f.get('file'):
                own.append(f['file'])
        # The traced part's own `## Heading` in its file before anything
        # else: the same sentence in the Biography and the Stories is the
        # Story's when it is the Stories part being traced.
        under = [(f['file'], None, f['heading']) for f in base['feeds']
                 if f.get('kind') == HEADING and f.get('file') and f.get('heading')
                 and f['heading'] != '*']
        order = list(dict.fromkeys(under + [(r, c, None) for r, c in scoped]
                                   + [(r, None, None) for r in own + candidates]))
        # A part this page leaves off (`site: hide:`, or nothing to show) is
        # not where words on it come from, while the words are found anywhere
        # the page shows.
        skip = _left_off_headings(page, ctx['type'])
        found_at = None
        for skipping in (skip, frozenset()):
            for rel, only, head in order:
                hit = _search_file(files, rel, query, place=place, claim=only, under=head,
                                   skip=skipping if rel == ctx['main'] else frozenset())
                if hit:
                    found_at = (rel, hit)
                    break
            if found_at or not skipping:
                break
        for rel, hit in [found_at] if found_at else []:
            if hit.get('claim'):
                claim = _one(conn, 'SELECT id, type, status, value, date_edtf, source_id FROM claims '
                             'WHERE id = ?', (hit['claim'],))
                exact.append({'kind': CLAIMS, 'what': 'claim', 'how': 'exact',
                              'words': 'the claim these words are part of', 'claims': [{
                                  'id': hit['claim'], 'type': claim['type'] if claim else '',
                                  'status': claim['status'] if claim else '',
                                  'value': claim['value'] if claim else '',
                                  'source': claim['source_id'] if claim else '',
                                  'file': rel, 'line': hit['line']}]})
                edit = FACT_EDIT + f' The claim is {hit["claim"]} in {rel}.'
                break
            where = ('its record file' if rel == ctx['main'] else 'your file')
            hit.update(kind=HEADING if hit.get('heading') else FIELD if hit.get('field') else NOTE,
                       what=hit.get('heading') or hit.get('field') or rel, how='exact',
                       words=f'the words, as written in {where}')
            exact.append(hit)
            edit = _with_hidden(_edit_for_hit(hit, ctx), [hit], files, _record_of_file(rel) or ctx['id'])
            break
    if cited:
        exact_or_map = 'exact' if exact else 'map'
        cited_feed = {'kind': 'sources', 'what': 'cited', 'how': exact_or_map, 'sources': cited,
                      'words': 'the records cited right here'}
    else:
        cited_feed = None
    if exact:
        base['how'] = 'exact'
        base['feeds'] = exact + ([cited_feed] if cited_feed else [])
        base['edit'] = edit
    else:
        base['how'] = 'guess' if query else 'map'
        if cited_feed:
            base['feeds'] = base['feeds'] + [cited_feed]
    return base


def _candidates(ctx: dict, conn, page: _Page, found: dict | None, unit: dict | None) -> list[str]:
    """The files to look for the words in, most likely first."""
    root = Path(ctx['root'])
    out: list[str] = list(ctx['files'])
    if ctx['type'] == 'home':
        out += ['notes/home.md', 'notes/discoveries.md']
    if ctx['type'] in ('person', 'place', 'event', 'home', 'stories', 'story'):
        folder = root / 'notes' / 'narratives'
        if folder.is_dir():
            out += sorted(_rel(p.relative_to(root)) for p in folder.glob('*.md'))[:200]
    if ctx['type'] in ('place', 'map', 'places'):
        out.append('places/places.yaml')
    if ctx['type'] == 'questions':
        out.append('notes/questions.md')
    if found:
        refs = set(page.fact_refs.get(found.get('fact')) or ()) if found.get('fact') else set()
        if found.get('block') is not None:
            refs |= page.block_refs.get(found['block'], set())
        for c in _cited_sources(conn, refs, page, _Files(root)):
            if c['file']:
                out.append(c['file'])
    if ctx['type'] == 'source' and ctx['id']:
        out += [_rel(r['path']) for r in _all(conn, 'SELECT path FROM source_files WHERE source_id = ?',
                                              (ctx['id'],))]
    for read in (unit or {}).get('reads') or ():
        try:
            rel = _rel(Path(read).resolve().relative_to(root.resolve()))
        except (ValueError, OSError):
            continue
        out.append(rel)
    out.append('fha.yaml')
    seen, keep = set(), []
    for rel in out:
        if rel and rel not in seen and rel.lower().endswith(_TEXT_SUFFIXES):
            seen.add(rel)
            keep.append(rel)
    return keep


def _page_inputs(conn, parsed: _Page, ptype: str) -> list[str]:
    """The archive files besides the page's own record that the page shows
    words from: the records it cites or links (with their transcripts), and
    the place registry on a place page."""
    out = ['places/places.yaml'] if ptype in ('place', 'map', 'places') else []
    if conn is None:
        return out
    sids = set(parsed.fn_source.values()) | {
        i for linked in parsed.links.values() for i in linked if i.startswith('s-')}
    for sid in sorted(sids):
        row = _one(conn, 'SELECT path FROM sources WHERE id = ?', (sid,))
        if row:
            out.append(_rel(row['path']))
        out += [_rel(r['path']) for r in _all(conn, 'SELECT path FROM source_files WHERE source_id = ?',
                                              (sid,))]
    return out


def _find_unit(journal, rel: str, rid: str | None, ptype: str) -> dict | None:
    if journal is None:
        return None
    prefix = {'person': 'p', 'source': 's', 'place': 'l', 'event': 'e'}.get(ptype)
    if rid and prefix:
        line = journal.units.get(f'{prefix}:{rid}')
        if line:
            return line
    for line in journal.units.values():
        if rel in ((line.get('rec') or {}).get('files') or ()):
            return line
    return None


def _section_key(name: str, ptype: str) -> str | None:
    """A section name as typed (`life-story`, `#more-2`, `Life story`) -> its
    registered name for the page type, or None."""
    names = SECTIONS.get(ptype, {})
    key = name.strip().lstrip('#').lower().replace(' ', '-')
    if key in names:
        return key
    base = re.sub(r'-(?:\d+|\d{4}-\d{2})$', '', key)
    return base if base in names else None


def trace(root, page: str, element: str | None = None, *, out_dir=None,
          linked: bool = False) -> dict:
    """Trace `page` of the site in `out_dir` (default generated/site, or
    generated/site-linked with `linked`), and `element` on it when given:
    a section name, `#anchor`, or words. Read-only. Returns
    {'ok', 'message', 'page', 'build', 'sections', 'parts', 'answer'}."""
    root = Path(root).absolute()
    out_dir = Path(out_dir) if out_dir else Path('generated') / ('site-linked' if linked else 'site')
    if not out_dir.is_absolute():
        out_dir = root / out_dir
    result: dict = {'ok': False, 'message': '', 'page': None, 'build': None, 'sections': [],
                    'parts': [], 'answer': None}
    try:
        out_dir, rel, fragment = resolve_page(root, out_dir, page)
    except TraceError as e:
        result['message'] = str(e)
        return result
    if element is None and fragment:
        element = '#' + fragment
    path = out_dir / rel
    if not path.is_file():
        if not out_dir.is_dir():
            result['message'] = (f'There is no site in {out_dir} yet, so there is no page {rel} to '
                                 'trace. Build it with `fha site` first.')
        else:
            result['message'] = (f'There is no page {rel} in {out_dir}. A record can be left off '
                                 'the shared site (a living or private person, a restricted record), '
                                 'or the site was built before it was added: run `fha site`. For '
                                 'your private preview, build it with `fha site --linked` and trace '
                                 'it with `fha site trace --linked`.')
        return result
    own = site_own_pages.where_from(root, out_dir, rel)
    if own:
        result['message'] = own
        return result
    parsed = read_page(path)
    ptype = parsed.page_type or _page_type_from_path(rel)
    rid = parsed.body.get('id') or None
    if ptype in ('story', 'surname') and not rid:
        rid = Path(rel).stem
    conn = _open_index(root)
    opened: list = []
    try:
        return _trace(root, out_dir, rel, element, parsed, ptype, rid, conn, result, opened)
    finally:
        for builder in opened:
            builder.close()
        if conn is not None:
            conn.close()


def _trace(root, out_dir, rel, element, parsed, ptype, rid, conn, result, opened) -> dict:
    rec = record_files(root, conn, ptype, rid)
    journal = site_journal.read_journal(site_journal.journal_path(root, out_dir))
    unit = _find_unit(journal, rel, rid, ptype)
    touched = site_touched.read(root, out_dir)
    # A quick build that stopped leaves its own journal beside the last one.
    finished = (journal is not None and journal.end is not None and touched is not None
                and not site_journal.unfinished_path(root, out_dir).exists())
    build = build_state(root, journal.head if journal else None, finished,
                        list(rec['files']) + _page_inputs(conn, parsed, ptype),
                        (unit or {}).get('reads') or {},
                        updated=Path(out_dir) / rel if rel in (touched or ()) else None,
                        again=site_changes.site_command(
                            root, out_dir, linked=bool(journal and journal.head.get('mode') == 'linked')))
    build['reads'] = sorted((unit or {}).get('reads') or {})
    ctx = {'root': str(root), 'type': ptype, 'id': rid, 'main': rec['main'], 'files': rec['files'],
           'links': parsed.links, 'out_dir': str(out_dir)}
    ctx['site'], ctx['evidence'] = _site_view(root, out_dir, journal.head if journal else None,
                                              conn, ptype, rid)
    if ctx['site'] is not None:
        opened.append(ctx['site'])
    files = _Files(root)
    mode = ((journal.head if journal else None) or {}).get('mode') or (
        'linked' if Path(out_dir).name == 'site-linked' else 'standalone')
    files.drop_private = mode == 'standalone'
    result['page'] = {'path': rel, 'site': str(out_dir), 'type': ptype, 'record': rid,
                      'name': rec['name'], 'files': rec['files'], 'main': rec['main']}
    result['build'] = build
    if conn is None:
        build['words'] += (' The search index is missing, so claims and record files cannot be '
                           'named: run `fha index`.')
    result['sections'] = [_section_answer(s['name'], ctx, files, conn, parsed)
                          for s in _unique_sections(parsed)]
    present_parts = {c.get('part') for c in parsed.ctxs if c.get('part')}
    result['parts'] = [_part_answer(p, ctx, files, conn) for p in
                       [*PARTS.get(ptype, {}), *PARTS.get('*', {})] if p in present_parts]
    result['ok'] = True
    if element is None:
        return result
    element = element.strip()
    if element.startswith('#'):
        anchor = element[1:]
        found = parsed.ids.get(anchor)
        if found is None:
            key = _section_key(anchor, ptype)
            if key:
                result['answer'] = _section_answer(key, ctx, files, conn, parsed)
                return result
            result['ok'] = False
            result['message'] = (f'There is nothing called #{anchor} on this page. '
                                 + _parts_sentence(parsed, ptype))
            return result
        if found.get('section') and not found.get('fact') and _section_key(anchor, ptype) == found['section']:
            result['answer'] = _section_answer(found['section'], ctx, files, conn, parsed)
            return result
        result['answer'] = _element_answer(found, None, ctx, files, conn, parsed,
                                           _candidates(ctx, conn, parsed, found, unit))
        return result
    key = _section_key(element, ptype)
    if key and not re.search(r'\s', element.strip()):
        answer = _section_answer(key, ctx, files, conn, parsed)
        if not answer['on_page']:
            answer['note'] = ('This page does not show that part now: it has nothing to show, or '
                              'it is a part of the workbench only.')
        result['answer'] = answer
        return result
    query = _norm(element.strip().strip('"\N{LEFT DOUBLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}'))
    spans = find_words(parsed, query) if query else []
    at = spans[0][0] if spans else -1
    if at < 0:
        result['ok'] = False
        if re.fullmatch(r'[a-z0-9-]+', element.strip()):
            result['message'] = (f'This {ptype} page has no part called "{element}", and those '
                                 f'words are not on it either. {_parts_sentence(parsed, ptype)}')
        else:
            result['message'] = (f'The words "{element}" are not on this page. Copy a few words '
                                 'exactly as the page shows them, or name a part. '
                                 + _parts_sentence(parsed, ptype))
        return result
    n = next((parsed.ctx_of[i] for i in range(at, min(spans[0][1], len(parsed.ctx_of)))
              if parsed.ctx_of[i] >= 0), -1)
    found = parsed.ctxs[n] if n >= 0 else {}
    inside = {parsed.ctxs[i].get('link') for i in
              (parsed.ctx_of[j] for j in range(at, min(spans[0][1], len(parsed.ctx_of)))) if i >= 0}
    # The link counts only when the words lie wholly inside it: words that
    # run on into the prose are written where the prose is.
    found = {k: v for k, v in found.items() if k != 'link'}
    if len(inside) == 1 and None not in inside:
        found['link'] = inside.pop()
    others = len(spans) - 1
    answer = _element_answer(found, query, ctx, files, conn, parsed,
                             _candidates(ctx, conn, parsed, found, unit))
    answer['found'] = element
    if others > 0:
        answer['elsewhere'] = others
    result['answer'] = answer
    return result


def find_words(page: _Page, query: str) -> list[tuple[int, int]]:
    """Where words copied from the page are in its text, as (start, end)
    spans. Spaces count for nothing, so words split across the page's
    elements ("June 1880" then "age about 39", drawn with no space between)
    are found as the reader sees them."""
    tokens = [re.escape(ch) for ch in _norm(query).replace(' ', '')]
    if not tokens:
        return []
    rx = re.compile(r'\s*'.join(tokens))
    return [(m.start(), m.end()) for m in rx.finditer(page.text())]


def _unique_sections(page: _Page) -> list[dict]:
    seen, out = set(), []
    for s in page.sections:
        if s['name'] not in seen:
            seen.add(s['name'])
            out.append(s)
    return out


def _parts_sentence(page: _Page, ptype: str) -> str:
    names = [s['name'] for s in _unique_sections(page)]
    if not names:
        names = list(SECTIONS.get(ptype, {}))
    if not names:
        return 'This page has no named parts.'
    return 'Its parts are: ' + ', '.join(names) + '.'


# - the words for the owner -

_HOW = {'exact': 'Found', 'map': 'This part is made from', 'guess': 'Most likely (a guess: the '
        'words were not found as written in a file)'}


def _where(feed: dict, main: str | None) -> str:
    """Where a feed is written, short: the page's own record file is named
    once at the top, and a field or heading its words already name is not
    named again."""
    if not feed.get('file'):
        return ''
    said = feed.get('words') or ''
    parts = [] if feed['file'] == main else [feed['file']]
    if feed.get('heading') and f'## {feed["heading"]}' not in said:
        parts.append(f'under "## {feed["heading"]}"')
    elif feed.get('field') and (feed['kind'] == SETTING or feed['file'] == 'fha.yaml'):
        key = feed['field'][5:] if feed['field'].startswith('site.') else feed['field']
        parts.append(f'`site: {key}`' if feed['kind'] == SETTING or feed['field'].startswith('site.')
                     else f'`{key}`')
    elif feed.get('field') and ', ' in feed['field']:
        parts.append('the ' + ', '.join(f'`{f}:`' for f in feed['field'].split(', ')) + ' lines')
    elif feed.get('field') and f'`{feed["field"]}:`' not in said:
        parts.append(f'the `{feed["field"]}:` line')
    loc = ', '.join(parts)
    if feed.get('line'):
        loc += f' (line {feed["line"]})' if loc else f'line {feed["line"]}'
    return loc


CLAIMS_SHOWN = 8      # claims listed in the words; --json gives every one


def _feed_lines(feed: dict, main: str | None, brief: bool = False) -> list[str]:
    where = _where(feed, main)
    first = f'  - {feed["words"]}' + (f': {where}' if where else '')
    claims = feed.get('claims') or []
    if brief:
        n = len(claims)
        if feed['kind'] == CLAIMS:
            first += f' ({n} now)' if n else ' (none now)'
        return [first]
    lines = [first]
    for c in claims[:CLAIMS_SHOWN]:
        at = ('' if c['file'] == main else f' in {c["file"]}') + (f' (line {c["line"]})' if c.get('line') else '')
        status = '' if c.get('status') in (None, 'accepted') else f', {c["status"]}'
        lines.append(f'      claim {c["id"]} ({c["type"]}{status}'
                     f'{": " + c["value"] if c.get("value") else ""}){at}')
    if len(claims) > CLAIMS_SHOWN:
        lines.append(f'      and {len(claims) - CLAIMS_SHOWN} more (all of them with --json)')
    for s in feed.get('sources') or []:
        lines.append(f'      {s["id"]} {s["title"]}: {s["file"]}')
    for f in feed.get('files') or []:
        lines.append(f'      {f["file"]}' + (f' ({f["role"]})' if f.get('role') else ''))
    return lines


def _row_lines(rows: list[dict]) -> list[str]:
    """The timeline row by row (`_timeline_rows`): each row with the rule
    that made it and its records, then the rows left off and why."""
    lines = ['  Row by row (one row stands for every record of its fact):']
    for r in rows:
        if r.get('left_off'):
            continue
        n = len(r['claims'])
        lines.append(f'    {r["date"]}: {r["words"]} ({r["rule"]}; {n} claim{"s" if n != 1 else ""})')
        if r['claims']:
            lines.append('      ' + ', '.join(r['claims']))
        if r.get('sources'):
            lines.append('      records: ' + ', '.join(r['sources']))
    left = [r for r in rows if r.get('left_off')]
    if left:
        lines.append('  Left off to keep the timeline to twenty rows:')
        for r in left:
            lines.append(f'    {r["date"]}: {r["words"]} (the {r["left_off"]} step)')
    return lines


def _answer_lines(answer: dict, main: str | None, brief: bool = False) -> list[str]:
    title = answer.get('heading') or answer.get('about') or ''
    head = (f'{title} ({answer["section"]})' if answer.get('section') else title)
    if answer.get('fact'):
        head += f', the {answer["fact"].replace("-", " ")} row'
    lines = [head]
    if not brief and answer.get('section') and answer.get('about') and answer.get('heading'):
        lines.append(f'  {answer["about"]}.')
    if answer.get('note'):
        lines.append(f'  {answer["note"]}')
    lines.append(f'  {_HOW[answer["how"]]}:')
    for feed in answer['feeds']:
        lines += _feed_lines(feed, main, brief)
    if answer['how'] != 'map' and answer.get('also') and answer['also'] is not answer['feeds']:
        lines.append('  The whole part is made from:')
        for feed in answer['also']:
            lines += _feed_lines(feed, main, brief=True)
    if answer.get('elsewhere'):
        n = answer['elsewhere']
        lines.append(f'  The same words are in {n} more place{"s" if n != 1 else ""} on the page.')
    if not brief and answer.get('looks') and answer.get('section'):
        lines.append(f'  {answer["looks"]}')
    if not brief and answer.get('rows') is not None:
        lines += _row_lines(answer['rows'])
    lines.append(f'  To change it: {answer["edit"]}')
    return lines


def words(result: dict) -> str:
    """The answer in plain words; every answer ends with what to edit."""
    if not result['ok']:
        return result['message']
    page = result['page']
    if page['name']:
        out = [f'{page["name"]}: the {page["type"]} page {page["path"]}']
    else:
        out = [f'The {page["type"].replace("-", " ")} page {page["path"]}']
    if page['main']:
        out.append(f'Its record file: {page["main"]}')
    others = [f for f in page['files'] if f != page['main']]
    if others:
        out.append('Also made from: ' + ', '.join(others))
    out.append(result['build']['words'])
    out.append('')
    main = page['main']
    if result['answer'] is not None:
        out += _answer_lines(result['answer'], main)
        return '\n'.join(out)
    for part in result['parts']:
        if part['part'] in PARTS.get('*', {}):
            continue                  # the masthead, menu and footer: ask for them by their words
        out += _answer_lines(part, main, brief=True)
        out.append('')
    for section in result['sections']:
        out += _answer_lines(section, main, brief=True)
        out.append('')
    if not result['sections'] and not result['parts']:
        out.append('This page has no named parts: the tools lay it out from your records.')
        out.append(f'To change it: {TOOLS_EDIT}')
    else:
        out.append(f'For one part in full: fha site trace {page["path"]} PART-NAME, or '
                   'fha site trace ' + page['path'] + ' "a few words from the page".')
    return '\n'.join(out).rstrip()


def cmd_trace(args) -> int:
    """`fha site trace PAGE [PART | #anchor | "words"] [--json] [--linked] [--out PATH]`."""
    from _lib import EXIT_CLEAN, EXIT_FAILURE, resolve_root_arg
    words_in = list(getattr(args, 'words', None) or [])
    if not words_in:
        print('Name the page to trace, for example `fha site trace persons/p-0f3a9c.html '
              'life-story`, or a record ID: `fha site trace p-0f3a9c`.', file=sys.stderr)
        return EXIT_FAILURE
    root = resolve_root_arg(args, command='fha site trace')
    if root is None:
        return EXIT_FAILURE
    page, element = words_in[0], (' '.join(words_in[1:]) or None)
    result = trace(root, page, element, out_dir=getattr(args, 'out', None),
                   linked=bool(getattr(args, 'linked', False)))
    if getattr(args, 'trace_json', False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return EXIT_CLEAN if result['ok'] else EXIT_FAILURE
    if not result['ok']:
        print(result['message'], file=sys.stderr)
        return EXIT_FAILURE
    print(words(result))
    return EXIT_CLEAN
