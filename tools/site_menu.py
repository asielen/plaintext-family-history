"""
site_menu.py - a quick build's way of keeping the menu right on every page.

What the owner gains: when the first story, photo gallery or "What's new"
page appears (or the last one goes), `fha site --changed` no longer rebuilds
every page just to give them the new menu. It writes the new menu links into
the pages it left as they were, and rebuilds only the pages whose own words
changed.

How: base.html writes the menu's links and the footer's quiet links between
marker comments (`<!-- fha:menu ... -->` and `<!-- fha:footer ... -->`), by
calling the macros of `_chrome.html`. A page built before the markers
existed has none. `patch_site` calls the same macros again with the new menu
and puts the result between the markers of each page. The markers hold the
two things the macros need from the page (the way up to the site's top, and
the menu item to mark as the current one), so the patched page equals the
page a full build writes, byte for byte. A page with no markers, or with
them in a shape this module did not write, is never patched blind: the
caller then builds every page.

Only the menu items that show up nowhere but in the header and footer
(`PATCHABLE`) are patched. The Charts link is also on person pages, and the
other items on the home page or the map, so a change to those still follows
the older route (the pages that need it are noted for the next full build, or
a full build is made when one went).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import site_touched
import site_own_pages

# The menu items (the keys of the builder's `after:menu` decision) that come
# only from the header and footer links of base.html, or from pages a quick
# build always rebuilds (the home page, the shared indexes).
PATCHABLE = frozenset({'photos', 'stories', 'whats_new', 'questions', 'records_differ',
                       # The owner's own pages (`site_own_pages`), which hold
                       # their words: a new title is patched in too.
                       'own_menu', 'own_footer'})

_NAV = re.compile(r'<!-- fha:menu root="([\w./-]*)" current="([\w-]*)" -->(.*?)<!-- /fha:menu -->',
                  re.DOTALL)
_FOOT = re.compile(r'<!-- fha:footer root="([\w./-]*)" -->(.*?)<!-- /fha:footer -->', re.DOTALL)


def changed_keys(manifest: dict | None, after: dict) -> set[str]:
    """The patchable menu items that came, went or changed since the last build's
    record: both ways, since a page that is left as it was shows the old
    menu either way."""
    before = (((manifest or {}).get('decisions') or {}).get('after:menu')) or {}
    now = after.get('after:menu') or {}
    return {key for key in PATCHABLE if before.get(key) != now.get(key)}


def _flags(menu: dict) -> dict:
    """The macros' arguments for a menu (the keys of `after:menu`)."""
    return {
        'has_photos': 'photos' in menu, 'has_charts': 'charts' in menu,
        'has_stories': 'stories' in menu, 'has_whats_new': 'whats_new' in menu,
        'questions_page_built': 'questions' in menu,
        'has_records_differ': 'records_differ' in menu,
        **site_own_pages.menu_links(menu),
    }


def patch_text(text: str, chrome, menu: dict) -> str | None:
    """`text` with its menu and footer links written for `menu`, or None when
    it does not hold each pair of markers exactly once. `chrome` is the
    loaded `_chrome.html` module. The new links use the platform's line end,
    the way a page is written."""
    if len(_NAV.findall(text)) != 1 or len(_FOOT.findall(text)) != 1:
        return None
    flags = _flags(menu)
    ends = os.linesep

    def nav(found: re.Match) -> str:
        links = str(chrome.nav_links(found.group(1), found.group(2), flags['has_photos'],
                                     flags['has_charts'], flags['has_stories'], flags['own_menu']))
        return (f'<!-- fha:menu root="{found.group(1)}" current="{found.group(2)}" -->'
                f'{links.replace(chr(10), ends)}<!-- /fha:menu -->')

    def foot(found: re.Match) -> str:
        links = str(chrome.footer_links(found.group(1), flags['has_whats_new'],
                                        flags['questions_page_built'], flags['has_records_differ'],
                                        flags['own_footer']))
        return (f'<!-- fha:footer root="{found.group(1)}" -->'
                f'{links.replace(chr(10), ends)}<!-- /fha:footer -->')

    return _FOOT.sub(foot, _NAV.sub(nav, text, count=1), count=1)


def _html_files(out_dir: Path, owned: list[str]):
    """The pages of `out_dir` the build owns (`owned`: site-relative paths of
    its folders and files), never walking into a link: a junction the owner
    put in the folder leads to files that are not this site's."""
    import site_journal
    owned = [o.strip('/') for o in owned]
    for dirpath, dirs, files in os.walk(out_dir):
        dirs[:] = sorted(d for d in dirs if not site_journal.is_link(Path(dirpath) / d))
        for name in sorted(files):
            if not name.endswith('.html'):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(out_dir).as_posix()
            if (any(rel == o or rel.startswith(o + '/') for o in owned)
                    and not site_journal.is_link(path)):
                yield path


def patch_site(out_dir: Path, env, menu: dict, owned: list[str],
               leave: tuple = ()) -> tuple[int, list[str]]:
    """Write `menu` into every page of the site folder `out_dir`. Returns
    (pages changed, pages without markers). Only pages the build owns
    (`owned`) are looked at; a page whose text is one of `leave` (the plain
    "not built this time" page) has no menu to patch. When any page has no markers
    nothing is written: the caller builds every page instead."""
    chrome = env.get_template('_chrome.html').module
    todo: list[Path] = []
    unmarked: list[str] = []
    for path in _html_files(out_dir, owned):
        try:
            text = path.read_bytes().decode('utf-8')
        except (OSError, UnicodeDecodeError):
            unmarked.append(path.relative_to(out_dir).as_posix())
            continue
        if text.replace(os.linesep, '\n') in leave:
            continue
        new = patch_text(text, chrome, menu)
        if new is None:
            unmarked.append(path.relative_to(out_dir).as_posix())
        elif new != text:
            todo.append(path)
    if unmarked:
        return 0, unmarked
    for path in todo:
        text = path.read_bytes().decode('utf-8')
        site_touched.before(path)
        path.write_bytes(patch_text(text, chrome, menu).encode('utf-8'))
    return len(todo), []
