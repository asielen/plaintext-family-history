"""
site_own_pages.py - the owner's own HTML pages on the family site
(SPEC §12.5; TOOLING §12, "Your own pages").

What the owner gains: a page he made himself, such as a chart of where every
line reached America, is on the site with a link where he wants one, on the
full site only or on the shared one too. He puts one `.html` file in
`notes/site-pages/`, writes a few lines about it in `pages.yaml` beside it,
and `fha site` does the rest.

The shape of it:

    notes/site-pages/pages.yaml  ->  read_registry()  ->  Registry
    Registry + the site's folder ->  OwnPages         ->  pages/{slug}.html,
                                                          the links to it, warnings

SHARED ONLY WHEN HE SAID SO. The tools cannot read a page of his for living
people the way they read a story, so `sites: both` is his own word that it is
safe to share. Nothing else puts a page on the shared site: no `sites:`, a
word that is not known, a registry that cannot be read all mean "the full
site only". A shared build that leaves a page out says nothing about it in
the folder. `Guard` helps him keep his word: it counts the withheld people
and records a shared page still names, and says how many, never who.

READ ONCE. A page's bytes are read when the build gets ready, and those same
bytes are checked, counted and written. A page saved while the build runs
waits for the next one.

HIS FILES ARE NEVER TOUCHED. `pages/` in the site folder is not the build's.
Only the files the build put there are, by name: they are listed in the
folder's own `.fha-site` marker (`read_listed`), so a build knows them after
the caches are deleted, or when the folder was copied from another computer. The
list is written before the first page is, so a build that stops part way
leaves nothing it would later take for his. A file of his with the name of a
page to be built keeps its place, and that page is refused.

Code map:
  read_registry        pages.yaml -> Registry (pages, problems, who is held back)
  _read_entry          one entry -> OwnPage, or the sentence that refuses it
  read_listed          the pages the last build of a folder put there
  left_behind          pages a shared folder may still hold that are not for it
  OwnPages             what one build shows: its pages, links, cards, files
  write                the build step: copy the pages, write the list page
  Guard                withheld names, ids and missing record pages, counted
  guard_of_builder     a Guard from a shared build's own decisions
  private_warnings, link_warnings
                       the plain sentences for a set of pages (build and lint)
  dead_story_links     stories and the home page linking a page not shared
  now_private          the last look: was a page taken off while it built?
"""

from __future__ import annotations

import html
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import site_journal
import site_punct
import site_shared
from _lib import (
    fold_accents, narrative_is_restricted, narrative_paths, normalize_id, read_narrative,
    public_prose, read_text_exact, safe_load_yaml, yaml,
)

FOLDER_REL = 'notes/site-pages'
REGISTRY_REL = f'{FOLDER_REL}/pages.yaml'
# Where the pages go in the site, and the list of those that share the menu's
# one item.
SITE_FOLDER = 'pages'
LIST_PAGE = f'{SITE_FOLDER}/index.html'
LIST_TITLE = 'More pages'

FULL, BOTH = 'full', 'both'
PLACES = ('menu', 'charts', 'stories', 'home', 'footer')
_FIELDS = ('slug', 'title', 'file', 'summary', 'sites', 'show_in')

# The menu holds seven items at most, so it stays on one line on a laptop
# (docs/DESIGN.md, "Masthead").
MENU_MOST = 7

_SLUG_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,79}')
# Names Windows keeps for devices: a file called con.html cannot be made
# there, or copied there by the cousin he sends the site to.
_DEVICE_NAMES = frozenset(
    ['con', 'prn', 'aux', 'nul'] + [f'{d}{n}' for d in ('com', 'lpt') for n in range(10)])
_RESERVED = frozenset(['index'])

_LISTED_RE = re.compile(r'^[ \t]+(pages/[a-z0-9][a-z0-9-]*\.html)[ \t]*$', re.M)


@dataclass
class OwnPage:
    """One usable entry of the registry."""
    slug: str
    title: str
    path: Path                 # the file, links followed
    summary: str = ''
    sites: str = FULL
    show_in: tuple = ()
    data: bytes = b''          # the page itself, read once

    @property
    def rel(self) -> str:
        """Its address, from the site's top."""
        return f'{SITE_FOLDER}/{self.slug}.html'


@dataclass
class Registry:
    pages: list[OwnPage] = field(default_factory=list)
    # One plain sentence for each thing he should put right.
    problems: list[str] = field(default_factory=list)
    # Every address an entry asks for that is not for the shared site.
    held: set[str] = field(default_factory=set)
    # Every place the build looked for a page's file, found or not.
    looked: list[Path] = field(default_factory=list)


# - the registry -

def read_registry(archive_root: Path, *, contents: bool = True) -> Registry:
    """Read `notes/site-pages/pages.yaml`. No file is an empty registry. An
    entry that cannot be used is left out with a sentence naming it; the
    others are not held up by it. `contents=False` leaves the pages' own
    files unread, for a caller that wants only the entries."""
    root = Path(archive_root)
    path = root / REGISTRY_REL
    out = Registry()
    if not os.path.lexists(path):
        return out
    example = ('It starts with `pages:`, then one entry for each page, as in '
               'docs/CUSTOMIZING_SITE.md, "Add a page of your own".')
    none = 'so none of your own pages are on the site'
    if yaml is None:
        out.problems.append(f'{REGISTRY_REL} cannot be read without PyYAML, {none}.')
        return out
    try:
        text = path.read_text(encoding='utf-8-sig')
        data = safe_load_yaml(text)
    except (OSError, UnicodeError):
        out.problems.append(f'{REGISTRY_REL} cannot be opened as UTF-8 text, {none}. '
                            'Save it again as UTF-8 text.')
        return out
    except yaml.YAMLError as e:
        mark = getattr(e, 'problem_mark', None)
        where = f' near line {mark.line + 1}' if mark is not None else ''
        out.problems.append(f'{REGISTRY_REL} cannot be read{where}, {none}. {example}')
        return out
    if data is None:
        return out
    entries = data.get('pages') if isinstance(data, dict) else data
    if entries is None and isinstance(data, dict) and 'pages' in data:
        return out
    if not isinstance(entries, list):
        out.problems.append(f'{REGISTRY_REL} has no list of pages, {none}. {example}')
        return out
    twice_on_top, twice = _keys_written_twice(text)
    if 'pages' in twice_on_top:
        out.problems.append(f'{REGISTRY_REL} has more than one `pages:` line, {none}. Put every '
                            'entry under one `pages:` line.')
        return out
    seen: dict[str, OwnPage | None] = {}
    for n, entry in enumerate(entries, 1):
        _read_entry(root, n, entry, seen, out, contents, twice.get(n, []))
    out.pages = [page for page in seen.values() if page is not None]
    out.held |= {page.slug for page in out.pages if page.sites != BOTH}
    return out


def _keys_written_twice(text: str) -> tuple[list[str], dict[int, list[str]]]:
    """(the names written twice at the top of the registry, {entry number:
    those written twice in it}). YAML keeps the last of two lines and says
    nothing, so an old `sites: both` left below a new `sites: full` would
    share the page."""
    def twice(node) -> list[str]:
        if not isinstance(node, yaml.MappingNode):
            return []
        names = [key.value for key, _value in node.value if isinstance(key, yaml.ScalarNode)]
        return sorted({name for name in names if names.count(name) > 1})

    top = yaml.compose(text, Loader=yaml.SafeLoader)
    entries = top
    if isinstance(top, yaml.MappingNode):
        entries = next((value for key, value in top.value
                        if isinstance(key, yaml.ScalarNode) and key.value == 'pages'), None)
    if not isinstance(entries, yaml.SequenceNode):
        return twice(top), {}
    return twice(top), {n: twice(node) for n, node in enumerate(entries.value, 1)}


def _read_entry(root: Path, n: int, entry, seen: dict, out: Registry, contents: bool,
                twice: list[str]) -> None:
    """Read entry `n` into `seen` ({slug: page, or None when refused}) and
    `out`. A field he can do without is reported and passed over; `slug`,
    `title` and `file` are needed."""
    if not isinstance(entry, dict):
        out.problems.append(f'{REGISTRY_REL}, entry {n}: it is not a page. An entry has at least '
                            '`slug:`, `title:` and `file:`.')
        return
    slug = '' if entry.get('slug') is None else str(entry['slug']).strip()
    title = _one_line(entry.get('title'))
    name = f'"{slug or title}"' if slug or title else 'with no name'
    where = f'{REGISTRY_REL}, entry {n} ({name})'

    def refuse(why: str) -> None:
        out.problems.append(f'{where}: {why} This page stays off the site until it is put right.')

    if not slug:
        return refuse('it has no `slug:`, the page\'s address. Add one, such as `lines-to-america`.')
    if not _SLUG_RE.fullmatch(slug):
        return refuse(f'the slug "{slug}" cannot be an address. Use small letters, digits and '
                      'hyphens only, such as `lines-to-america`.')
    if slug in _RESERVED:
        return refuse(f'the slug "{slug}" is kept for the site\'s own list of your pages. '
                      'Choose another.')
    if slug in _DEVICE_NAMES:
        return refuse(f'Windows does not allow a file named "{slug}.html". Choose another slug.')

    sites = entry.get('sites', FULL)
    if sites not in (FULL, BOTH):
        out.problems.append(f'{where}: `sites:` is "{_one_line(sites)}", which is not `full` or '
                            '`both`, so the page is on the full site only.')
        sites = FULL
    if twice:
        sites = FULL        # which line he means is his to say: nothing is shared meanwhile
    if slug in seen:
        # Two entries that disagree about sharing: the careful one holds.
        if sites != BOTH:
            out.held.add(slug)
            if seen[slug] is not None:
                seen[slug].sites = FULL
        return refuse('another entry above has the same slug. Give each page its own.')
    seen[slug] = None
    if sites != BOTH:
        out.held.add(slug)
    if twice:
        return refuse(f'it has more than one `{twice[0]}:` line. Keep the one you mean.')
    if not title:
        return refuse('it has no `title:`, the words on every link to it. Add one.')
    if entry.get('file') is None or not str(entry['file']).strip():
        return refuse('it has no `file:`, the name of the page\'s HTML file. Add one.')
    written = str(entry['file']).strip()
    path, why = _find_file(root, written, out)
    if path is None:
        return refuse(why)
    try:
        data = path.read_bytes() if contents else b''
    except OSError as e:
        return refuse(f'its file "{written}" could not be read ({e.strerror or e}). Close any '
                      'program that has it open.')

    shown, asked = [], entry.get('show_in')
    for word in (asked if isinstance(asked, list) else [] if asked is None else [asked]):
        if isinstance(word, str) and word in PLACES:
            shown.append(word)
        else:
            out.problems.append(f'{where}: `show_in:` has "{_one_line(word)}", which is not a place '
                                f'for a link. The places are {", ".join(PLACES)}.')
    for key in entry:
        if key not in _FIELDS:
            out.problems.append(f'{where}: "{_one_line(key)}" is not read. An entry can have '
                                f'{", ".join(_FIELDS)}.')
    summary = entry.get('summary')
    seen[slug] = OwnPage(slug, title, path, _one_line(summary), sites,
                         tuple(p for p in PLACES if p in shown), data)


def _one_line(value) -> str:
    return '' if value is None else ' '.join(str(value).split())


def _find_file(root: Path, written: str, out: Registry) -> tuple[Path | None, str]:
    """(the file an entry names, '') or (None, why it cannot be used).

    The name is looked for beside the registry, then from the archive's top.
    A link or a `..` is followed to where it really leads: a page from
    outside the archive would be shared without being part of what he keeps
    and backs up."""
    rel = written.replace('\\', '/')
    if rel.startswith('/') or re.match(r'[A-Za-z]:', rel):
        return None, (f'its file "{written}" is a full path. Put the file in {FOLDER_REL}/ and '
                      'write only its name.')
    if not rel.lower().endswith('.html'):
        return None, f'its file "{written}" is not an .html file. Save the page as .html.'
    found = None
    for base in (root / FOLDER_REL, root):
        path = base / rel
        out.looked.append(path)
        if found is None and os.path.lexists(path):
            found = path
    if found is None:
        return None, (f'its file "{written}" is not in {FOLDER_REL}/, nor at that place from the '
                      'top of the archive. Put it there, or correct the name.')
    try:
        real, top = found.resolve(strict=True), root.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, f'its file "{written}" is a link that leads nowhere. Put the file itself there.'
    if top not in real.parents:
        return None, (f'its file "{written}" is outside the archive. Copy it into {FOLDER_REL}/.')
    if not real.is_file() or real.suffix.lower() != '.html':
        return None, f'"{written}" is not an .html file. Save the page as .html.'
    if real != found:
        out.looked.append(real)
    return real, ''


def files_elsewhere(archive_root: Path) -> list[Path]:
    """The page files kept outside `notes/`: the workbench, which looks
    through `notes/` for what changed, asks for these one by one."""
    root = Path(archive_root)
    if not os.path.lexists(root / REGISTRY_REL):
        return []
    notes = root / 'notes'
    return [p for p in read_registry(root, contents=False).looked
            if notes not in Path(os.path.normpath(p)).parents]


# - what the build put in a site folder -

def where_from(archive_root: Path, folder: Path, rel: str) -> str:
    """What `fha site trace` says of one of his own pages, or '' for any other:
    the tools made nothing in it, so the answer is his file."""
    if rel not in read_listed(folder):
        return ''
    if rel == LIST_PAGE:
        return (f'{rel} lists the pages of your own that ask for the menu. Their titles and words '
                f'are in {REGISTRY_REL}.')
    for page in read_registry(archive_root, contents=False).pages:
        if page.rel == rel:
            top = Path(archive_root).resolve()
            return (f'{rel} is a page of your own, copied as it is from '
                    f'{page.path.relative_to(top).as_posix()}. Change that file, then run `fha site`.')
    return (f'{rel} is a page of your own that {REGISTRY_REL} no longer has. The next `fha site` '
            'takes it off.')



def read_listed(folder: Path, marker: str = '.fha-site') -> set[str]:
    """The pages the last build put in the site folder, from its marker.
    One that is a folder or a link by now is not what the build wrote, so it
    is his."""
    folder = Path(folder)
    if site_journal.is_link(folder / SITE_FOLDER):
        return set()
    try:
        text = (folder / marker).read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return set()
    return {rel for rel in _LISTED_RE.findall(text)
            if not (folder / rel).is_dir() and not site_journal.is_link(folder / rel)}


def marker_words(rels) -> str:
    """The lines that go into the marker for the pages the build put in."""
    if not rels:
        return ''
    return ('Pages of your own that this build put here, and that the next build '
            'replaces or removes:\n' + ''.join(f'  {rel}\n' for rel in sorted(rels)))


def left_behind(archive_root: Path, folder: Path) -> bool:
    """May a shared folder hold a page that is not for the shared site? Yes
    when it has a file with the address of one that the build did not write
    (a copy put in by hand). It is his, so it is not deleted, but the folder
    must not look ready to share."""
    registry = read_registry(archive_root, contents=False)
    return bool(_strays(registry, Path(folder), read_listed(folder)))


def _strays(registry: Registry, folder: Path, listed: set[str]) -> list[str]:
    rels = (f'{SITE_FOLDER}/{slug}.html' for slug in sorted(registry.held))
    return [rel for rel in rels if rel not in listed and os.path.lexists(folder / rel)]


# Why the shared folder is marked: said in the folder, so it names no page.
NOT_READY_WHY = ('The pages folder in here has a file with the name of a page you keep off the\n'
                 'shared site. The build did not write that file, so it did not delete it.\n'
                 'Delete it, or move it out, first. The last build named it.')


LEFT_BEHIND_WAITING = ('The pages folder of the shared site has a file with the name of a page you keep '
                       'off it: delete or move that file before sharing the site.')


class OwnPages:
    """The owner's pages as one build shows them.

    `folder` is the site folder he opens (never the staging folder), whose
    files decide what is his. `linked`: the full site or the workbench, which
    show every page; the shared site shows only those marked `both`."""

    def __init__(self, archive_root: Path, folder: Path, *, linked: bool,
                 workbench: bool = False) -> None:
        self.root, self.folder = Path(archive_root), Path(folder)
        self.linked, self.workbench = linked, workbench
        self.registry = read_registry(archive_root)
        self.listed = read_listed(folder)
        self.messages = [f'WARNING: {p}' for p in self.registry.problems]
        self.done = False            # `write` has finished and the old pages are gone
        wanted = [p for p in self.registry.pages if linked or p.sites == BOTH]
        self.pages: list[OwnPage] = []
        # The folder in the site is a link or a file of his: nothing goes in.
        blocked = os.path.lexists(self.folder / SITE_FOLDER) and (
            site_journal.is_link(self.folder / SITE_FOLDER)
            or not (self.folder / SITE_FOLDER).is_dir())
        if blocked and wanted:
            self.messages.append(
                f'WARNING: "{SITE_FOLDER}" in {self.folder.name} is a link or a file of your own, so '
                'your own pages cannot go in it and are not on the site. Move it away, or give it '
                'another name, then build again.')
        for page in [] if blocked else wanted:
            if self._his(page.rel, page.data):
                self.messages.append(
                    f'WARNING: your page "{page.slug}" is not on the site: {self.folder.name} already '
                    f'has a file {page.rel} that `fha site` did not write, and it is kept. Move that '
                    'file away, or choose another `slug:`, then build again.')
            else:
                self.pages.append(page)
        in_menu = self.placed('menu')
        self.list_page = len(in_menu) > 1
        if self.list_page and self._his(LIST_PAGE, None):
            self.list_page = False
            self.messages.append(
                f'WARNING: {self.folder.name} already has a file {LIST_PAGE} that `fha site` did not '
                'write, and it is kept. The site cannot list your pages there, so the pages that '
                'ask for the menu are linked at the foot of every page.')
        if not linked:
            for rel in _strays(self.registry, self.folder, self.listed):
                self.messages.append(
                    f'WARNING: {self.folder.name} has a file {rel}, the name of a page you keep off '
                    'the shared site. `fha site` did not write it, so it did not delete it. Delete '
                    'it, or move it out, before you share the folder, then build again.')

    def _his(self, rel: str, data: bytes | None) -> bool:
        """Is there a file of his at `rel`? One with exactly the page's own
        bytes (he copied it there himself) loses nothing by being replaced."""
        path = self.folder / rel
        if rel in self.listed or not os.path.lexists(path):
            return False
        if data is None or site_journal.is_link(path):
            return True
        try:
            return path.read_bytes() != data
        except OSError:
            return True

    def placed(self, place: str) -> list[OwnPage]:
        return [p for p in self.pages if place in p.show_in]

    def rels(self) -> set[str]:
        """The files this build puts in the site for them."""
        return {p.rel for p in self.pages} | ({LIST_PAGE} if self.list_page else set())

    def targets(self, out_dir: Path) -> set[str]:
        """What a rebuild may clear: what the last builds put there and what
        this one does. Never the folder, which can hold files of his."""
        return self.listed | read_listed(out_dir) | self.rels()

    def in_marker(self, out_dir: Path) -> set[str]:
        """The pages the marker lists: the old ones too until they are gone."""
        return self.rels() if self.done else self.rels() | read_listed(out_dir)

    def finish(self, out_dir: Path) -> None:
        """The pages that went are deleted: list only what is there, and
        leave no empty folder a full build would not make."""
        self.done = True
        folder = Path(out_dir) / SITE_FOLDER
        if site_journal.is_link(folder):
            return      # his: `rmdir` removes a link whatever is behind it
        try:
            folder.rmdir()      # only when empty
        except OSError:
            pass

    def files(self) -> dict[str, str]:
        """{path from the archive's top: '1'} of every page's file, for the
        quick build: a changed one reaches these pages and nothing else."""
        out = {}
        for path in self.registry.looked:
            try:
                out[Path(os.path.normpath(path)).relative_to(self.root).as_posix()] = '1'
            except ValueError:
                pass
        return out

    def words(self, text: str) -> str:
        return text if self.workbench else site_punct.curl_words(text)

    def links(self, count_items) -> dict:
        """{'own_menu': [address, words] or None, 'own_footer': [[address,
        words], ...]}. `count_items()` is how many items the menu already has;
        asked only when a page wants to be in it. When it is full, the item
        goes to the foot of the page, where the pages the menu leaves out
        are."""
        def link(page: OwnPage) -> list[str]:
            return [page.rel, self.words(page.title)]
        foot = [link(p) for p in self.placed('footer')]
        asked = [link(p) for p in self.placed('menu')]
        if self.list_page:
            asked = [[LIST_PAGE, LIST_TITLE]]
        if len(asked) == 1 and count_items() < MENU_MOST:
            return {'own_menu': asked[0], 'own_footer': foot}
        return {'own_menu': None, 'own_footer': foot + [a for a in asked if a not in foot]}

    def cards(self, place: str) -> list[dict]:
        """The cards of the pages that ask for `place`, for a page at the top
        of the site."""
        return [{'href': p.rel, 'title': p.title, 'summary': p.summary} for p in self.placed(place)]

    def search_entries(self, tokens) -> list[dict]:
        """What the search box can find: the title and the summary."""
        return [{'title': p.title, 'href': p.rel, 't': tokens(p.title, p.summary),
                 'line': p.summary} for p in self.pages]


def menu_entries(links: dict) -> dict[str, str]:
    """`OwnPages.links` as the build keeps the menu (`after:menu`): text, so
    a new title counts as a change."""
    return {key: json.dumps(value, ensure_ascii=False) for key, value in links.items() if value}


def menu_links(menu: dict) -> dict:
    """`menu_entries` undone."""
    return {'own_menu': json.loads(menu.get('own_menu') or 'null'),
            'own_footer': json.loads(menu.get('own_footer') or '[]')}


# - the build step -

def write(builder) -> None:
    """Put the pages in the site, byte for byte as they were read, and the
    list page when several share the menu's one item. The marker names them
    first (`in_marker`), so a build cut off here leaves none it would not
    know as its own."""
    own: OwnPages = builder.own_pages
    if own.rels():
        builder._write_marker()
    for page in own.pages:
        path = builder.out_dir / page.rel
        builder._note_output(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        site_shared.write_if_changed(path, page.data)
    if own.list_page:
        builder._write_page(builder.out_dir / LIST_PAGE, 'own-pages.html', {
            'root_prefix': '..', 'nav_current': 'own', 'title': LIST_TITLE,
            'own_cards': builder._own_cards('menu')})
    if own.placed('menu') and builder._own_links()['own_menu'] is None and (
            own.list_page or len(own.placed('menu')) == 1):
        builder.messages.append(
            'NOTE: the top menu already has seven items, the most it holds, so the link to your '
            'own page is at the foot of every page.')
    for place, built, name in (('charts', builder._charts_page_built, 'Charts'),
                               ('stories', builder._stories_page_built, 'Stories & events')):
        if own.placed(place) and not built():
            builder.messages.append(
                f'NOTE: this site has no {name} page yet, so the pages that ask for a card there '
                'have none.')
    if not own.linked:
        if own.pages:
            guard = guard_of_builder(builder)
            builder.messages.extend('WARNING: ' + words for words in
                                    private_warnings(own.pages, guard) + link_warnings(own.pages, guard))
        builder.messages.extend('WARNING: ' + words for words, _path in
                                dead_story_links(own.root, own.registry))


# - what a shared page should not say -

_ID_RE = re.compile(r'(?<![0-9A-Za-z_-])([PSps]-[0-9A-Za-z]{10})(?![0-9A-Za-z_])')
_RECORD_PAGE_RE = re.compile(
    r'(?<![0-9A-Za-z_-])(persons|sources|places|events)[/\\]+([PSLEpsle]-[0-9A-Za-z]{10})\.html')
_ESCAPED_RE = re.compile(r'\\u([0-9a-fA-F]{4})')
_TAG_RE = re.compile(r'<[^<>]*>')
_WORD_RE = re.compile(r'[^\W_]+')


def _name_words(text: str) -> tuple[str, ...]:
    return tuple(_WORD_RE.findall(fold_accents(text).casefold()))


class Guard:
    """Counts what a shared page says that the shared site does not.

    `ids`: withheld people and sources. `names`: (record id, a name or title
    written on it) for each of them. `pages`: {folder: the ids with a page},
    or None when that is not known. A name counts when all its words stand
    together in the page, whatever the accents, capitals or punctuation; a
    name of one word is not looked for, since "Rose" is a flower too."""

    def __init__(self, ids, names, pages: dict[str, set] | None) -> None:
        self.ids = {normalize_id(str(i)) for i in ids}
        self.pages = pages
        self.names: dict[str, dict[tuple, set]] = {}
        for rid, name in names:
            words = _name_words(str(name or ''))
            if len(words) >= 2:
                self.names.setdefault(words[0], {}).setdefault(words, set()).add(rid)

    def private_in(self, text: str) -> int:
        """How many withheld people and records `text` names."""
        plain = html.unescape(_ESCAPED_RE.sub(lambda m: chr(int(m.group(1), 16)), text))
        found = {normalize_id(m) for m in _ID_RE.findall(plain)} & self.ids
        # Once as written, for what a script holds, and once without its
        # tags, for a name with one word in bold.
        for form in (plain, _TAG_RE.sub(' ', plain)) if self.names else ():
            words = _name_words(form)
            for i, word in enumerate(words):
                for name, rids in self.names.get(word, {}).items():
                    if words[i:i + len(name)] == name:
                        found |= rids
        return len(found)

    def missing_links(self, text: str) -> int:
        """How many record pages `text` links that the shared site has not."""
        if self.pages is None:
            return 0
        return len({(folder, normalize_id(rid)) for folder, rid in
                    _RECORD_PAGE_RE.findall(html.unescape(text))
                    if normalize_id(rid) not in self.pages[folder]})


def _text_of(page: OwnPage) -> str:
    """The page's words, with those its links show."""
    data = page.data
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        body = data.decode('utf-16', 'replace')
    else:
        try:
            body = data.decode('utf-8')
        except UnicodeDecodeError:
            body = data.decode('cp1252', 'replace')
    return f'{body}\n{page.title}\n{page.summary}'


def guard_of_builder(b) -> Guard:
    """A `Guard` from what a shared build decided: who and what it withholds,
    and which records have a page."""
    held = {pid for pid, row in b.person_meta.items() if b._person_is_redacted(row)}
    names = [(pid, b.person_meta[pid]['name']) for pid in held]
    names += [(pid, name) for pid, name in b.conn.execute(
        'SELECT person_id, variant FROM person_variants') if pid in held]
    names += [(pid, name) for pid, some in b.restricted_names.items() for name in some]
    kept_off = [sid for sid in b.source_meta if sid not in b.source_pages]
    names += titles_of((sid, b.source_meta[sid][key]) for sid in kept_off
                     for key in ('title', 'filing_title'))
    return Guard(held | set(kept_off), names, {
        'persons': {normalize_id(p) for p in b.person_pages},
        'sources': {normalize_id(s) for s in b.source_pages},
        'places': {normalize_id(p) for p in b.place_pages},
        'events': {normalize_id(e) for e in b.event_views}})


def titles_of(rows) -> list[tuple]:
    """Record titles worth looking for: "1950 census" says nothing of whose."""
    return [(sid, title) for sid, title in rows if len(_name_words(str(title or ''))) >= 3]


def private_warnings(pages: list[OwnPage], guard: Guard) -> list[str]:
    """One sentence for each shared page that names someone or something
    withheld. A count, never a name: these lines are kept in a log and pasted into questions."""
    out = []
    for page in pages:
        text = _text_of(page)
        n = guard.private_in(text)
        if n:
            out.append(f'Your page "{page.slug}" is marked for the shared site and has the name or ID of '
                       f'{n} {"person or record" if n == 1 else "people or records"} that site keeps '
                       f'private. Take {"it" if n == 1 else "them"} off the page, or write `sites: full` '
                       f'for it in {REGISTRY_REL}. (A name that someone else has too also counts.)')
    return out


def link_warnings(pages: list[OwnPage], guard: Guard) -> list[str]:
    """One sentence for each shared page that links record pages the shared
    site has not: a page and a count, since an id would say who was left out."""
    out = []
    for page in pages:
        n = guard.missing_links(_text_of(page))
        if n:
            out.append(f'Your page "{page.slug}" is on the shared site and links {n} record '
                       f'{"page" if n == 1 else "pages"} the shared site does not have, so '
                       f'{"that link leads" if n == 1 else "those links lead"} nowhere there. Take '
                       'the links off the page.')
    return out


_PAGE_LINK_RE = re.compile(r'(?<![0-9A-Za-z_-])pages/([a-z0-9][a-z0-9-]*)\.html')


def dead_story_links(root: Path, registry: Registry) -> list[tuple[str, Path]]:
    """(a sentence, the file) for each shared story, and the home page's
    words, that link a page kept off the shared site: a cousin who follows
    the link would get an error."""
    if not registry.held:
        return []
    texts: list[tuple[Path, str]] = []
    for path in narrative_paths(root):
        story = read_narrative(path)
        if story['share'] is True and not narrative_is_restricted(story):
            texts.append((path, story['body']))
    home = Path(root) / 'notes' / 'home.md'
    try:
        texts.append((home, read_text_exact(home)))
    except (OSError, UnicodeError):
        pass
    out = []
    for path, text in texts:
        shown = public_prose(text, drop_private=True) or ''
        for slug in sorted(set(_PAGE_LINK_RE.findall(shown)) & registry.held):
            rel = path.relative_to(root).as_posix()
            out.append((f'{rel} links to your page "{slug}", which is not on the shared site, so the '
                        'link leads nowhere there. Take the link out, or, if the page is safe to '
                        f'share, write `sites: both` for it in {REGISTRY_REL}.', path))
    return out


def now_private(builder) -> list[str]:
    """The last look of a shared build (`site_changes.privacy_changes`): the
    pages it wrote that the registry no longer gives to the shared site."""
    own = getattr(builder, 'own_pages', None)
    if own is None or not own.pages:
        return []
    now = {p.slug for p in read_registry(own.root).pages if p.sites == BOTH}
    return [f'your page "{p.slug}" is no longer marked for the shared site'
            for p in own.pages if p.slug not in now]


def keep_his_at_swap(out_dir: Path, staging: Path, owned: list[str]) -> list[str]:
    """`owned` for the swap (`site_journal.swap`), without a page he put a
    file of his own in the place of while the build ran: his file is copied
    over the build's, and the new folder's marker does not claim it."""
    folder = site_journal.real_folder(out_dir)
    ours = read_listed(folder)
    his = {rel for rel in owned if rel.startswith(SITE_FOLDER + '/') and rel not in ours
           and os.path.lexists(folder / rel)
           and site_journal.file_sig(folder / rel) is not None
           and not _same_bytes(folder / rel, Path(staging) / rel)}
    if not his:
        return owned
    marker = Path(staging) / '.fha-site'
    text = marker.read_text(encoding='utf-8')
    marker.write_text(''.join(line for line in text.splitlines(True) if line.strip() not in his),
                      encoding='utf-8')
    return [rel for rel in owned if rel not in his]


def _same_bytes(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False
