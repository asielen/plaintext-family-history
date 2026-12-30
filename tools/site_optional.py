"""The optional pages of the family site, and the line `fha site` says for each
one it leaves out (TOOLING §12, "Pages left out").

Someone who reads about the family map or the statistics page and cannot find
it on his site is told whether it is off or waiting for information, and the
command that brings it.

The builder (`site.py`, `_SiteBuilder.left_out_notes`) knows which of these
pages it writes and hands that in; the names and the words are here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Collection


@dataclass(frozen=True)
class OptionalPage:
    """A page a build can leave out."""
    file: str
    title: str                  # the page's own heading
    setting: str | None = None  # the `site:` setting that turns it on; None for the map


PAGES: tuple[OptionalPage, ...] = (
    OptionalPage('map.html', 'Family map'),
    OptionalPage('calendar.html', 'Family calendar', 'calendar'),
    OptionalPage('statistics.html', 'Family statistics', 'statistics'),
    OptionalPage('whats-new.html', "What's new", 'whats_new'),
    OptionalPage('questions.html', 'Questions for the family', 'questions_page'),
)


HEADING = 'Pages not built:'


def left_out_lines(built: Collection[str], *, questions_on: bool = False) -> list[str]:
    """One line for each optional page whose file is not in `built`.

    The map has one line whatever left it empty: no place with a position, or
    only facts about people the shared site keeps private. A second wording
    would tell the reader of a shared build that hidden people exist.

    `questions_on` says the questions page is switched on. When it is and is
    still not built, this is the private preview, which never has it; when it
    is off, that is all there is to say on either site."""
    lines = []
    for page in PAGES:
        if page.file in built:
            continue
        if page.setting is None:
            why = ('not built. No accepted fact on this site is at a place with a map position '
                   'yet. Run `fha places geocode --all --dry-run` to see which places could '
                   'get one.')
        elif questions_on and page.file == 'questions.html':
            why = 'never in the private preview. It is a page of the shareable site only.'
        else:
            why = f'off. Turn it on with `fha site set {page.setting} true`.'
        lines.append(f'{page.title}: {why}')
    return lines


def block(lines: Collection[str]) -> list[str]:
    """`lines` as printed after a build: under one heading, apart from the
    notes, since none of them needs anything from him. Empty with no lines."""
    return [HEADING, *(f'- {line}' for line in lines)] if lines else []
