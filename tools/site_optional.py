"""The optional pages of the family site: the line `fha site` says for each
one it leaves out (TOOLING §12, "Pages left out"), and the line
`fha update-tools` says for each one an update brings in (TOOLING §13c).

Someone who reads about the family map or the statistics page and cannot find
it on his site is told whether it is off or waiting for information, and the
command that brings it.

The builder (`site.py`, `_SiteBuilder.left_out_notes`) knows which of these
pages it writes and hands that in; the names and the words are here.

`fha update-tools` runs this file as a program, from the copy it has just
installed (`--root ARCHIVE [--dry-run] FILE...`, the files the update adds),
since the updater that is running is the older one and does not know the new
pages. A page is new when its template, `tools/templates/<page file>`, is one
of those files.
"""
from __future__ import annotations

import argparse
import sys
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


def is_on(value) -> bool:
    """Is a `site:` switch on? Read as the build reads it (`site._site_switch`):
    anything that is not a yes leaves the page off."""
    return str(value).strip().lower() in ('true', 'yes', 'on')


def new_page_lines(added: Iterable[str], site_cfg: Mapping, *, dry_run: bool) -> list[str]:
    """One line for each optional page whose template is among the `added`
    archive paths, saying whether it is on in this archive and, when it is off,
    how to turn it on."""
    paths = [f'/{str(path)}'.replace('\\', '/') for path in added]
    lines = []
    for page in PAGES:
        if not any(path.endswith(f'/tools/templates/{page.file}') for path in paths):
            continue
        lead = ('Would add a new optional page' if dry_run else 'New optional page')
        if not page.setting:
            state = (f'It {"would be" if dry_run else "is"} built once an accepted fact is at '
                     'a place with a map position.')
        elif is_on(site_cfg.get(page.setting)):
            state = ('It would be on in this archive and would be built' if dry_run
                     else 'It is on in this archive and will be built')
            state += ' the next time you run `fha site`.'
        else:
            state = (f'It {"would be" if dry_run else "is"} off in this archive. '
                     f'{"After the update, turn" if dry_run else "Turn"} it on with '
                     f'`fha site set {page.setting} true`, then run `fha index` and `fha site`.')
        lines.append(f'{lead}: {page.title}. {state}')
    return lines


def main(argv: list[str] | None = None) -> int:
    """What `fha update-tools` runs. A `fha.yaml` that cannot be read ends in an
    error, and the updater then says nothing: "off" would be a guess."""
    from _lib import load_fha_yaml
    parser = argparse.ArgumentParser(description='Name the optional site pages among added files.')
    parser.add_argument('--root', required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('added', nargs='*')
    args = parser.parse_args(argv)
    site_cfg = load_fha_yaml(args.root, strict=True).get('site')
    for line in new_page_lines(args.added, site_cfg if isinstance(site_cfg, dict) else {},
                               dry_run=args.dry_run):
        print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
