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
from pathlib import Path
from typing import Collection, Iterable, Mapping


@dataclass(frozen=True)
class OptionalPage:
    """A page a build can leave out."""
    file: str
    title: str                  # the page's own heading
    setting: str                # the `site:` setting that turns it on, or '' for the map


MAP_FILE = 'map.html'
PAGES: tuple[OptionalPage, ...] = (
    OptionalPage(MAP_FILE, 'Family map', ''),
    OptionalPage('calendar.html', 'Family calendar', 'calendar'),
    OptionalPage('statistics.html', 'Family statistics', 'statistics'),
    OptionalPage('whats-new.html', "What's new", 'whats_new'),
    OptionalPage('questions.html', 'Questions for the family', 'questions_page'),
)
# One line whatever left the map empty: no place with a position, or only
# facts about people the shared site keeps private. A second wording would
# tell that hidden people exist.
MAP_LINE = ('Family map: not built. No accepted fact on this site is at a place with a map position '
            'yet. `fha places geocode --all` looks up the places that have none and asks before it '
            'saves.')
HEADING = 'Pages not built:'


def left_out_lines(built: Collection[str], *, linked: bool, switched_off: bool) -> list[str]:
    """One line for each optional page whose file is not in `built`.

    `switched_off=False` (a quick build) leaves out the pages that are off by
    choice, so he is not reminded of them at every edit. The preview
    (`linked`) never has the questions page, so it never offers it."""
    lines = []
    for page in PAGES:
        if page.file in built:
            continue
        if page.file == MAP_FILE:
            lines.append(MAP_LINE)
        elif switched_off and not (linked and page.file == 'questions.html'):
            lines.append(f'{page.title}: off. Turn it on with `fha site set {page.setting} true`.')
    return lines


def for_both(sites: Iterable[Mapping]) -> list[str]:
    """The lines of `fha site --both`, from each site's answer, each once.

    The map's line goes when either site has a map. The preview can have one
    the shareable site lacks: "not built" would then be false, and naming
    the one site would tell that hidden people are behind it. A site that
    was up to date gives no lines, so its folder is looked at."""
    sites = list(sites)
    lines = dict.fromkeys(line for site in sites for line in site.get('left_out') or ())
    if any(MAP_LINE not in site['left_out'] if 'left_out' in site
           else (Path(site['out_dir']) / MAP_FILE).is_file() for site in sites):
        lines.pop(MAP_LINE, None)
    return list(lines)


def block(lines: Collection[str]) -> list[str]:
    """`lines` as printed after a build: under one heading, apart from the
    notes, since none of them needs anything from him. Empty with no lines."""
    return [HEADING, *(f'- {line}' for line in lines)] if lines else []
