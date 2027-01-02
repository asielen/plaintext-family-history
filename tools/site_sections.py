"""Names for the parts of every page `fha site` writes.

A relative who wants a page to look different, and the tools that help
with it, need a way to say "the life map on a person's page" that still
works after the next update. Every part of a page that has its own heading
is a `<section>` with a published name:

    <section id="life-map" class="section section-life-map">

and every page says what it is on its `<body>`:

    <body id="p-0f3a9c" class="page page-person">

The body's id is the record's own ID; a page with no record of its own (the
home page, a list) has the class and no id. `docs/CUSTOMIZING_SITE.md` tells
the owner how to point `custom.css` at these names; TOOLING 12 ("Section
names") lists them all, and a test keeps that table and this one the same.

Templates open a section with `{{ section_open('life-map') }}` (the page
type comes from the page being written) and close it with `</section>`. A
name that is not in `SECTIONS` for its page raises, so a new section cannot
reach a page without being named here and in TOOLING.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

# Importable without Jinja2, so `fha site` and `fha serve` still reach their
# own "install Jinja2" message instead of a traceback (they check after
# importing this module).
try:  # Jinja2 3 renamed `contextfunction`; the old name still works on 2.x
    from jinja2 import pass_context
except ImportError:  # pragma: no cover - old or missing Jinja2
    try:
        from jinja2 import contextfunction as pass_context  # type: ignore[no-redef]
    except ImportError:
        def pass_context(func):  # type: ignore[no-redef]
            return func
try:
    from markupsafe import Markup
except ImportError:  # pragma: no cover - missing with Jinja2
    Markup = str  # type: ignore[misc,assignment]

# Page type -> {section name: what it holds, in the owner's words}.
# The order is the order a page shows them. A name is the same on every
# page that has it (`photos` is the photo strip wherever it appears).
SECTIONS: dict[str, dict[str, str]] = {
    'home': {
        'this-month': 'This week in the family: the dates and newspaper clippings near today (the shared site; the workbench has this-week)',
        'home-stories': 'The latest story',
        'family-lines': 'The family-name cards to start from',
        'family-trees': 'The cards for the charts',
        'places': 'The map of the places',
        'own-pages': 'Cards for pages of your own',
        'this-week': 'This week in the family (the workbench only)',
        'recently-added': 'What was added lately',
        'people': 'Everyone, A to Z (the workbench only)',
    },
    'person': {
        'key-facts': 'Born, married, died and the like, with where',
        'family-in-brief': 'Parents, spouse, children, brothers and sisters, in brief',
        'roles': 'What the person did, by kind',
        'timeline': 'Life at a glance, with where they lived',
        'life-map': 'The map of the places in the life',
        'life-story': 'The written biography',
        'own-work': 'The poems, songs and drawings the person made',
        'recordings': 'Recordings the person can be heard on',
        'photos': 'The photo strip',
        'stories': 'Stories that mention the person',
        'research-notes': 'Research notes (the workbench only)',
        'open-questions': 'Open questions (the workbench only)',
        'notes-research': 'Research notes, above Records',
        'notes-questions': 'Open questions, above Records',
        'question-log': 'The questions that name the person (the workbench only)',
        'research-links': 'Searches on other websites (the workbench only)',
        'family': 'The family tree',
        'shared-records': 'Who shares records with the person',
        'friends': 'Friends and associates',
        'fact-notes': 'Notes on facts whose records differ',
        'records': 'The records the page cites',
    },
    'family': {
        'partner': 'One of the couple, with their parents (numbered, 1 and 2)',
        'children': 'The children',
    },
    'source': {
        'summary': 'What a long record is: who talks with whom, its chapters and quotes',
        'says': 'What the record says (its claims)',
        'people-named': 'The people the record names',
        'files': 'The record\'s files (the workbench only)',
        'transcription': 'What the record reads (its words)',
        'household': 'A census household, every answer',
        'argument': 'A proof argument\'s own words',
        'translation': 'The translation',
        'research-notes': 'Research notes (the workbench only)',
        'related': 'Related sources',
    },
    'place': {
        'key-facts': 'What the place is, who was there, what it holds',
        'elsewhere': 'The place on other websites',
        'who-was-here': 'Who was here, and when',
        'places-inside': 'The places inside this one',
        'timeline': 'What happened there, by decade',
        'history': 'The place\'s history',
        'stories': 'Stories that mention the place',
        'photos': 'The photo strip',
        'records': 'The records the page cites',
    },
    'event': {
        'key-facts': 'When, where and what kind',
        'series': 'The other events of the same series',
        'who-was-there': 'Who was there, and their part',
        'story': 'The event\'s story',
        'stories': 'Stories that mention the event',
        'photos': 'The photo strip',
        'what-the-records-say': 'The day as each record tells it',
        'records': 'The records the page cites',
        'more': 'More events of the same kind or place (numbered)',
    },
    'photo': {
        'evidence': 'What the photo shows as evidence',
        'appears': 'Where the photo appears',
    },
    'story': {
        'story-text': 'The story itself',
        'in-this-story': 'The people, places and events in the story',
        'story-sources': 'The records the story rests on',
    },
    'tag': {
        'people': 'The people who carry the tag',
    },
    'surname': {
        'people': 'The people with the family name',
        'records': 'Records that mention them',
    },
    'stories': {
        'stories': 'Written stories',
        'events': 'Events',
        'newspapers': 'Short newspaper stories',
        'own-pages': 'Cards for pages of your own',
    },
    'photos': {
        'latest': 'The latest photos',
        'galleries': 'The galleries',
    },
    'map': {
        'places-on-map': 'The places that are on the map',
        'places-not-on-map': 'The places with no position yet',
    },
    'graves': {
        'grave-place': 'The graves in one place (numbered)',
    },
    'charts': {
        'pedigree': 'The family tree shown before the chart draws',
        'own-pages': 'Cards for pages of your own',
    },
    'statistics': {
        'record-holders': 'The longest life, the largest family and other records',
        'birthdays': 'Birthdays on each day of the year',
        'when-they-married': 'Weddings by day of the week and by month',
        'through-time': 'How many of the family were alive in each year',
        'how-long-they-lived': 'Age at death, and who died young or reached 80',
        'age-at-marriage': 'Age at first marriage',
        'couples': 'Age gaps between spouses, how long marriages lasted, and who married again',
        'parents-ages': 'Ages of mothers and fathers when their children were born',
        'children-per-family': 'Children per family',
        'common-names': 'Common names',
        'names-over-time': 'The commonest first names in each half-century',
        'named-for-a-parent': 'Children with their father\'s or mother\'s first name',
        'records-by-decade': 'How many records there are from each decade',
    },
    'questions': {
        'question': 'One open question (numbered)',
    },
    'records-differ': {
        'person': 'One person whose records differ (numbered)',
    },
    'whats-new': {
        'month': 'One month\'s changes (named by the month)',
    },
}

# When the classes a section had before it was named stop being written.
# `fha lint` (W208) tells an owner whose style rule still uses one. Set it to
# '' once the old classes are kept for good.
LEGACY_DROPPED_IN = 'the next release'

# The template each kind of page is written from -> its page type. A
# template not named here takes its own file name ("people.html" -> people).
_TYPE_OF_TEMPLATE = {
    'index.html': 'home',
    '404.html': 'not-found',
    'photo-gallery.html': 'gallery',
    'surnames-moved.html': 'surname-moved',
}

# The pages that are one record's, whose body carries the record's ID. The
# ID is the page's own file name.
_RECORD_TEMPLATES = frozenset({
    'person.html', 'source.html', 'place.html', 'event.html', 'photo.html', 'family.html',
})


class UnregisteredSection(KeyError):
    """A template opened a section the registry does not name."""


def page_type(template: str) -> str:
    """The page type a template is written for ("person.html" -> "person")."""
    if template in _TYPE_OF_TEMPLATE:
        return _TYPE_OF_TEMPLATE[template]
    return template[:-5] if template.endswith('.html') else template


def body_id(template: str, path: Path) -> str | None:
    """The record ID a page carries on its body, or None for a page that is
    not one record's."""
    if template in _RECORD_TEMPLATES:
        return path.stem
    return None


def section_markup(page: str | None, name: str, legacy: str = '',
                   attrs: dict | None = None, n=None, tag: str = 'section') -> str:
    """The opening tag of the section `name` on a `page`-type page.

    `legacy` is any class the section had before it was named, kept so a
    `custom.css` rule written against it keeps matching. `attrs` are extra
    attributes (a value of True is a bare attribute, None leaves it out). `n`
    numbers a section that repeats on a page: the id becomes "name-n". `tag` is
    `aside` for the two parts that are asides (the story's panel, a place's
    Elsewhere box); it is closed with `</aside>`."""
    if page not in SECTIONS or name not in SECTIONS[page]:
        raise UnregisteredSection(f'section "{name}" is not named for {page} pages '
                                  f'(tools/site_sections.py, TOOLING 12 "Section names")')
    sid = name if n is None else f'{name}-{n}'
    classes = f'section section-{name}' + (f' {legacy}' if legacy else '')
    extra = ''
    for key, value in (attrs or {}).items():
        if value is None or value is False:
            continue
        extra += f' {key}' if value is True else f' {key}="{html.escape(str(value), quote=True)}"'
    return f'<{tag} id="{html.escape(sid, quote=True)}" class="{classes}"{extra}>'


@pass_context
def section_open(context, name: str, legacy: str = '', attrs: dict | None = None,
                 n=None, page: str | None = None, tag: str = 'section') -> Markup:
    """`section_markup` for a template: the page type is the page being
    written unless a shared part passes `page`."""
    return Markup(section_markup(page or context.get('page_type'), name, legacy, attrs, n, tag))


# A named section's opening tag, then (past a wrapper line such as a
# `sect-head` div) its first heading. A reader who jumps between a screen
# reader's regions finds each one by that heading.
_LABEL_RE = re.compile(
    r'(?P<open><(?P<tag>section|aside) id="(?P<sid>[^"]+)" class="section [^"]*"(?P<attrs>[^>]*)>)'
    r'(?P<gap>\s*(?:<div class="[^"]*(?:sect-head|photos-latest-head|grave-place-head)[^"]*">\s*)?)'
    r'<(?P<h>h[1-6])(?P<hattrs> class="section-heading[^"]*"[^>]*)>')
_ID_RE = re.compile(r'\sid="([^"]+)"')


def label_sections(page: str) -> str:
    """`page` with each named section labelled by its heading
    (`aria-labelledby` on the section, an id on the heading), so a screen
    reader lists it as a region with the heading's words. A heading that
    already has an id keeps it, and a section already labelled is left as it is."""
    def label(m):
        if 'aria-labelledby=' in m.group('attrs'):
            return m.group(0)
        hattrs = m.group('hattrs')
        found = _ID_RE.search(hattrs)
        head = found.group(1) if found else f'{m.group("sid")}-head'
        if not found:
            hattrs += f' id="{head}"'
        opening = m.group('open')[:-1] + f' aria-labelledby="{head}">'
        return f'{opening}{m.group("gap")}<{m.group("h")}{hattrs}>'
    return _LABEL_RE.sub(label, page)


def install(env) -> None:
    """Make `section_open` available to every template of `env`."""
    env.globals['section_open'] = section_open
