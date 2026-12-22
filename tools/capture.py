#!/usr/bin/env python3
"""
capture.py - fha capture: bring web records into the inbox (TOOLING §13b).

  fha capture [--url URL] [--title "…"] [--type TYPE] [--date DATE] [--asset FILE]

Capture turns *an open web record page* into a **source stub** in `inbox/`
(SPEC §12.1) - never a finished Source. It reads the page HTML the human already
has in front of them (piped on stdin, or read from `--asset` when that file is
the saved page) and writes a `{slug}.notes.md` stub whose light frontmatter holds
the citation fields a recipe could recover and whose body is the page's visible
text. A later `fha process` session (the `process-source` skill) mints the S-id,
drafts claims, and promotes the stub into a real record - capture only *stages*.

This is the paste-fallback delivery form: it needs no browser extension, reads
only what is handed to it, and never logs in or fetches behind auth (the §13b
boundary). The browser companion is a thinner front-end onto this same backend.

Two extraction layers:

  * **Site recipes** (`tools/capture_recipes/`, TOOLING_INGESTION §2.2) - Ancestry,
    FamilySearch, Newspapers.com, FindAGrave each know where that site keeps the
    title, date, collection, repository, image URL, and the persons it lists.
    Recipes are *data*: a module exposing `detect(html, url)` and
    `extract(html, url)`, discovered at runtime and tried in priority order.
  * **Generic recipe** (this file) - the universal fallback for an unknown
    site: page title, canonical/`--url`, accessed-date, and visible text as the
    citation basis. Any page is capturable, just with more to fix in review.

`--title` / `--type` / `--date` always override whatever a recipe (or the
generic pass) inferred - the human's explicit word wins. Capture also writes a
research-log entry (capture is itself a logged search): one SPEC §17c entry
appended to `notes/research-log.md` - the one search log, the durable copy
`fha index` reads back - and, when an index exists, a row straight into its
`search_log` so `fha report` sees it at once.

A third mode, `fha capture --path PATH`, has nothing to do with web pages: it
registers a file (most often a photo) that must stay exactly where it is - the
photo library is never reorganized. It reads no HTML and stages no asset copy;
it writes one pointer stub (`asset_elsewhere: true` + the path, both as given
and resolved) so the item enters the inbox processing queue without ever being
moved, renamed, or opened.

Stdlib only - the page is parsed with `html.parser`, never a third-party HTML
library (the project adds no dependency before Jinja2 in M8).
"""

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#
#  HTML parsing (stdlib html.parser - shared with the recipes)
#    _PageParser               - _lib.PageTextParser: title / first h1 / base / canonical / meta / text
#    parse_html                - _PageParser → a ParsedPage of the fields recipes read
#    _TableParser, extract_tables - table rows as text grids (household/index tables)
#    visible_text, domain_of, meta_content, first_nonempty - recipe-facing helpers
#
#  Recipe layer
#    RecipeResult              - the normalized citation fields a recipe returns
#    generic_extract           - the universal fallback recipe
#    _load_site_recipes        - discover capture_recipes/*.py, sorted by PRIORITY
#    choose_recipe             - first recipe whose detect() matches, else generic
#
#  Stub assembly
#    _slugify / _yaml_inline   - slug + safe single-line YAML scalar
#    site_person_ids           - a person page's own site id (SPEC A.7), from its URL
#    _render_stub              - RecipeResult + body → the inbox notes.md text
#    _unique_stub_stem         - collision-free {stem} for the stub (+ its asset)
#
#  Research log
#    (the research-log writer lives in _lib: append_research_log_entry)
#    _write_capture_log        - append it to notes/research-log.md (+ search_log row if indexed)
#
#  Top-level + CLI
#    run_capture               - read HTML, choose recipe, write stub + asset + log
#    run_ingest                - sweep staged bundles (§6) → run_capture per bundle
#    _resolve_staging_dir / _iter_bundles / _read_bundle / _read_scrape_source
#    _add_unlisted_files / _is_photo_data / _read_photo_data / _fill_without_page /
#    _main_file_without_page / _files_not_taken / _is_unfinished
#                                a bundle with no saved page: its files and photo-data.json
#    _park_ingested
#    _loose_files / _where_in_archive / _why_not_loose / _still_changing / _HeldFiles /
#    _set_aside / _ingest_loose_files
#                                a photo or PDF lying loose in the staging folder
#    _render_pointer_stub      - the --path mode's stub text (no recipe, no HTML)
#    run_capture_path          - register a must-never-move asset by path
#    register / _run_capture / _standalone_main
#
#  Native-messaging host (--host, §5.7)
#    _read_native_message / _write_native_message - length-prefixed JSON framing
#    _host_ingest              - file a framed bundle through run_ingest
#    _RecordFacts              - per-file .cache of what each record said (size+mtime keyed)
#    _host_suggest_names       - person names/aliases for the panel's name boxes
#    _normalize_source_url     - host+path(+clipping_id) identity of a page URL
#    _host_check_url           - is this page already saved? (sources/ then inbox/)
#    _host_batch_lists / _host_batch_list_rewrite   the batch downloads' record
#                                lists in the staging folder: read them, then write back what is left
#    _host_dispatch / run_host - route one request / serve until EOF
#
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime
import functools
import hashlib
import importlib
import json
import os
import pkgutil
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlparse, urlsplit

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    EXIT_CLEAN,
    downloads_dir,
    DOCUMENTS_SET_ASIDE_DIR,
    PHOTO_EXTENSIONS,
    PICTURE_SUFFIXES,
    free_filing_name,
    jpeg_filing_name,
    jpeg_filing_note,
    SEARCH_LOG_DDL,
    append_research_log_entry,
    SOURCE_CLASS_VALUES,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    INBOX_PROCESSED_DIRNAME,
    SOURCE_TYPES,
    FhaConfigError,
    PageTextParser,
    Result,
    collapse_whitespace,
    configure_utf8_stdout,
    format_edtf_error,
    format_source_type_error,
    get_roots,
    id_type_of,
    is_template_file,
    is_valid_edtf,
    load_fha_yaml,
    normalize_date,
    parse_media_filename,
    photo_alias_is_ignored,
    photo_filing_folder_setting,
    photos_ignore_matcher,
    photos_ignore_patterns,
    picture_fingerprint,
    read_record,
    resolve_path,
    resolve_root_arg,
    select_variation_primary,
    sqlite_readonly_uri,
    write_text_exact_atomic,
    yaml_inline,
)

import yaml

configure_utf8_stdout()

# The generic fallback's source_type. SPEC §14 / _lib.SOURCE_TYPES spell the
# web vocabulary term `website` (the capture design writes the shorthand `web`); we
# emit the controlled-vocabulary value so the staged stub processes cleanly -
# `fha process` refuses an out-of-vocabulary source_type hint.
_GENERIC_SOURCE_TYPE = 'website'

# A trailing " | Site Name" / " — Site Name" tail on a page <title> is site
# chrome, not the record title (e.g. KU Libraries Digital Collections). Stripped
# only off the page.title fallback, never off og:title. The plain hyphen is
# deliberately NOT a separator here: a record title like "Jane Smith - 1920
# Census" legitimately uses one, and stripping it would drop the descriptor (and
# hide the year from the harvest below).
_SITE_SUFFIX_RE = re.compile(r'\s+[|–—]\s+[^|–—]+$')

# A four-digit year (1500s-2099) to harvest as the source_date guess when a page
# ships no explicit published date - the same window the recipes' harvest uses.
_GENERIC_YEAR_RE = re.compile(r'\b(1[5-9]\d{2}|20\d{2})\b')


def _strip_site_suffix(title: str | None) -> str | None:
    """Drop a trailing " | / - / — Site Name" tail; keep the title if that's all."""
    if not title:
        return title
    stripped = _SITE_SUFFIX_RE.sub('', title).strip()
    return stripped or title


# Visible-text body is a citation *basis*, not the whole page - cap it so a long
# article doesn't bloat every stub (TOOLING_INGESTION §2.1: "visible text … ~2000 chars").
_BODY_CHAR_CAP = 2000

# Staged-bundle `capture.json` schema version (TOOLING_INGESTION §3). Bump only on
# an INCOMPATIBLE shape change. Ingest is forgiving: an absent `schema` is treated
# as current (legacy/hand-authored bundles), and a NEWER schema is read for the
# fields it shares with a one-line warning - never refused. So a companion can add
# fields without breaking older tools, and newer tools read older bundles as-is.
#
# Schema 2 replaced the single `asset_mode`/`asset_file` pair with an
# `assets: [{file, role, mode, provisional?}]` LIST so one capture can carry BOTH
# a self-contained page copy (role `webpage`) AND a separate evidence file (role
# `record`) - the "both" case. Ingest reads BOTH shapes: schema 1's flat pair is
# still honored, so older bundles keep filing unchanged (`_read_bundle`).
#
# How each lands in the inbox follows SPEC §12.1's stub grammar:
#   • zero or one asset → the lone-sidecar stub `{stem}.notes.md` (+ same-stem
#     asset, or pointer-only) - `run_capture`, unchanged.
#   • two or more assets → a §12.1 BUNDLE FOLDER `inbox/<slug>/` holding a single
#     `notes.md` (freeform body + light frontmatter hints, incl. per-file `files:`
#     role hints) plus every asset, exactly the shape `fha process` dissolves into
#     one source with a populated `files:` inventory - `_ingest_bundle_folder`.
_CAPTURE_JSON_SCHEMA = 2

# Role given to a staged asset that carries no explicit role: it is the record
# evidence, the natural primary of the bundle.
_DEFAULT_ASSET_ROLE = 'record'


def _today() -> str:
    return datetime.date.today().isoformat()


# ── HTML parsing ──────────────────────────────────────────────────────────────

@dataclass
class ParsedPage:
    """The handful of fields every recipe reads off a page (one parse pass).

    `meta` maps a lowercased `<meta name=…>`/`<meta property=…>` to its content
    (so `og:title`, `article:published_time`, etc. are one dict lookup). `text`
    is the collapsed visible text with `<script>`/`<style>`/`<title>` removed.
    """
    title: str | None
    h1: str | None
    base_href: str | None
    canonical: str | None
    meta: dict
    text: str


# The page parser is shared with the text search (a saved page copy is searched
# by what it shows), so it lives in _lib; these names keep the recipes' view.
_PageParser = PageTextParser
_clean_ws = collapse_whitespace


def parse_html(html: str) -> ParsedPage:
    """Parse page HTML into the fields recipes and the generic pass read."""
    parser = _PageParser()
    try:
        parser.feed(html or '')
    except Exception:
        # HTMLParser is forgiving, but a pathological document can still raise;
        # whatever was collected before the break is still usable.
        pass
    return ParsedPage(
        title=parser.title(),
        h1=parser.h1(),
        base_href=parser.base_href,
        canonical=parser.canonical,
        meta=parser.meta,
        text=parser.text(),
    )


class _TableParser(HTMLParser):
    """Collect every `<table>` as a grid of cell texts (rows × cells).

    Recipes that read a census household table or a record index table get a
    plain `list[list[list[str]]]` rather than each re-implementing tag tracking.
    Header (`<th>`) and data (`<td>`) cells are both kept, in document order.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == 'table':
            self._depth += 1
            self.tables.append([])
        elif tag == 'tr' and self._depth:
            self._row = []
        elif tag in ('td', 'th') and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == 'table' and self._depth:
            self._depth -= 1
        elif tag == 'tr' and self._row is not None:
            self.tables[-1].append(self._row)
            self._row = None
        elif tag in ('td', 'th') and self._cell is not None:
            self._row.append(_clean_ws(''.join(self._cell)))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def extract_tables(html: str) -> list[list[list[str]]]:
    """Return every `<table>` in `html` as a grid of cell-text rows."""
    parser = _TableParser()
    try:
        parser.feed(html or '')
    except Exception:
        pass
    return parser.tables


def domain_of(url: str | None) -> str:
    """Return the bare host of a URL (`www.` stripped), or '' when unparseable."""
    if not url:
        return ''
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith('www.') else host


def meta_content(page: ParsedPage, *keys: str) -> str | None:
    """First non-empty `<meta>` content among `keys` (already lowercased)."""
    for key in keys:
        val = page.meta.get(key.lower())
        if val and val.strip():
            return val.strip()
    return None


def first_nonempty(*values: str | None) -> str | None:
    """First value that is a non-blank string, else None."""
    for v in values:
        if v and str(v).strip():
            return str(v).strip()
    return None


def visible_text(html_or_page: str | ParsedPage, *, cap: int = _BODY_CHAR_CAP) -> str:
    """Collapsed visible text, truncated to `cap` chars at a word boundary."""
    text = html_or_page.text if isinstance(html_or_page, ParsedPage) else parse_html(html_or_page).text
    if len(text) <= cap:
        return text
    cut = text[:cap]
    # Don't slice mid-word: back up to the last space when one is near the cap.
    space = cut.rfind(' ')
    if space > cap - 40:
        cut = cut[:space]
    return cut.rstrip() + ' …'


# ── Recipe layer ──────────────────────────────────────────────────────────────

@dataclass
class RecipeResult:
    """Normalized citation fields a recipe (or the generic pass) produces.

    A recipe may fill any subset; `run_capture` supplies defaults, stamps the
    accessed-date on every `external_links` entry, and lets the explicit
    `--title`/`--type`/`--date` flags override. `collection`/`terms` are not
    written to the stub - they feed the research-log entry (§16).
    """
    title: str | None = None
    source_type: str = _GENERIC_SOURCE_TYPE
    citation: str | None = None
    repository: str | None = None
    # SPEC §14 `newspaper:`: the paper an article was printed in, when the
    # page names it. `repository:` stays where the clipping was found.
    newspaper: str | None = None
    source_date: str | None = None
    external_links: list[dict] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    body: str = ''
    collection: str = ''
    terms: str = ''
    # SPEC §14's optional original | derivative | authored, when the page says
    # which (an index entry is derivative). None leaves `fha process` to its
    # default; only a recipe or capture.json that knows sets it.
    source_class: str | None = None
    # Why the item still needs its details (SPEC §14 `needs_info_reason:`), set
    # when it came in with nothing but a file name for a title; None otherwise.
    needs_info: str | None = None


def generic_extract(html: str, url: str | None) -> RecipeResult:
    """The universal fallback: title, URL, accessed-date, visible text.

    Used for any page no site recipe claims. Everything it produces is a
    citation *basis* the reviewer refines - the source_type is the generic
    `website` and the citation is assembled from whatever the page exposed.
    """
    page = parse_html(html)
    page_url = first_nonempty(url, page.canonical, page.base_href,
                              meta_content(page, 'og:url'))
    # Prefer the clean og:title; fall back to page.title with its site-suffix
    # stripped (a print-shop run-on or " | Site" tail is not the record title),
    # then the h1.
    title = first_nonempty(
        meta_content(page, 'og:title'),
        _strip_site_suffix(page.title),
        page.h1,
    ) or (domain_of(page_url) or 'captured page')
    repository = domain_of(page_url)
    accessed = _today()

    # An explicit published date wins; otherwise harvest a year from the title
    # or og:description (a citation guess the reviewer refines).
    source_date = first_nonempty(meta_content(page, 'article:published_time'))
    if not source_date:
        ym = _GENERIC_YEAR_RE.search(
            ' '.join(filter(None, [title, meta_content(page, 'og:description')])))
        source_date = ym.group(1) if ym else None

    citation_bits = [title.rstrip('.')]
    if repository:
        citation_bits.append(repository)
    if page_url:
        citation_bits.append(page_url)
    citation = '. '.join(citation_bits) + f' (accessed {accessed}).'

    external_links = [{'url': page_url}] if page_url else []
    return RecipeResult(
        title=title,
        source_type=_GENERIC_SOURCE_TYPE,
        citation=citation,
        repository=repository or None,
        source_date=source_date,
        external_links=external_links,
        people=[],
        body=visible_text(page),
        collection='',
        terms='',
    )


@functools.lru_cache(maxsize=1)
def _load_site_recipes() -> list:
    """Import every `tools/capture_recipes/*.py` recipe module, sorted by PRIORITY.

    Recipes are plug-in *data* for capture (the §13b "recipe set is data"
    promise), not sibling tools, so importing them here does not breach the
    tools-never-import-tools rule. A module missing the recipe interface, or one
    that fails to import, is skipped with a warning rather than taking the whole
    command down - an unknown page still captures via the generic fallback.
    Discovery is cached per process because batch/test runs may call
    `run_capture` many times while the recipe set itself is static.
    """
    pkg_dir = Path(__file__).parent / 'capture_recipes'
    if not pkg_dir.is_dir():
        return []
    recipes = []
    for info in pkgutil.iter_modules([str(pkg_dir)]):
        if info.name.startswith('_'):
            continue
        try:
            mod = importlib.import_module(f'capture_recipes.{info.name}')
        except Exception as e:  # noqa: BLE001 - a broken recipe must not abort capture
            print(f'WARNING: skipping capture recipe {info.name!r}: {e}', file=sys.stderr)
            continue
        if not (hasattr(mod, 'detect') and hasattr(mod, 'extract')):
            print(f'WARNING: capture recipe {info.name!r} lacks detect/extract; skipping',
                  file=sys.stderr)
            continue
        recipes.append(mod)
    recipes.sort(key=lambda m: getattr(m, 'PRIORITY', 1000))
    return recipes


def choose_recipe(html: str, url: str | None, recipes: list) -> tuple[str, RecipeResult]:
    """Run the first recipe whose `detect` matches; else the generic fallback.

    Returns `(source_name, result)`. A recipe whose `detect`/`extract` raises is
    treated as a non-match (warned, then skipped) so one site's quirk never
    blocks capturing the page generically.
    """
    for mod in recipes:
        name = getattr(mod, 'SOURCE_NAME', mod.__name__.rsplit('.', 1)[-1])
        try:
            if not mod.detect(html, url):
                continue
            raw = mod.extract(html, url)
        except Exception as e:  # noqa: BLE001
            print(f'WARNING: capture recipe {name!r} failed ({e}); trying the next',
                  file=sys.stderr)
            continue
        return name, _coerce_result(raw)
    return 'generic', generic_extract(html, url)


def _coerce_result(raw) -> RecipeResult:
    """Accept a recipe's dict (or RecipeResult) and normalize to a RecipeResult."""
    if isinstance(raw, RecipeResult):
        return raw
    if not isinstance(raw, dict):
        raise TypeError(f'recipe extract() must return a dict or RecipeResult, got {type(raw).__name__}')
    return RecipeResult(
        title=raw.get('title'),
        source_type=raw.get('source_type') or _GENERIC_SOURCE_TYPE,
        citation=raw.get('citation'),
        repository=raw.get('repository'),
        newspaper=raw.get('newspaper') or None,
        source_date=raw.get('source_date'),
        external_links=list(raw.get('external_links') or []),
        people=list(raw.get('people') or []),
        body=raw.get('body') or '',
        collection=raw.get('collection') or '',
        terms=raw.get('terms') or '',
        source_class=_valid_source_class(raw.get('source_class')),
    )


def _valid_source_class(value) -> str | None:
    """`value` as a SPEC §14 source_class, or None when it is not one.

    Forgiving on purpose: a stub hint is never a reason to refuse a capture, so
    an unknown word is dropped (filing then uses its default) rather than
    raised. Case and spaces are tidied.
    """
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    return v if v in SOURCE_CLASS_VALUES else None


# ── Stub assembly ─────────────────────────────────────────────────────────────

def _slugify(text: str) -> str:
    """Collapse text to a lowercase-hyphenated slug (matches process.py / SPEC §13)."""
    text = (text or '').strip().lower()
    slug = re.sub(r'[^a-z0-9]+', '-', text).strip('-')
    return slug or 'capture'


# The one quoting rule every writer shares (`_lib.yaml_inline`): a title or
# name holding ` #` comes out quoted, so YAML never reads its tail as a comment.
_yaml_inline = yaml_inline


# A page that is one person's own page on a site (SPEC A.7 `external_ids`):
# its id is in the address. Only these four shapes - a record or search page
# names no one person, so it gets none.
_SITE_PERSON_ID_RES = (
    ('findagrave', re.compile(r'findagrave\.com/memorial/(\d+)', re.I)),
    ('wikitree', re.compile(r'wikitree\.com/wiki/(?:Profile:)?([A-Za-z][^/?#\s:]*-\d+)\b', re.I)),
    ('familysearch', re.compile(
        r'familysearch\.org/(?:[a-z]{2}/)?tree/person/(?:[a-z]+/)?([A-Z0-9]{4}-[A-Z0-9]{2,4})\b', re.I)),
    # An Ancestry person is only findable with its tree, so both go in:
    # `ancestry: "<tree>/<person>"`.
    ('ancestry', re.compile(r'ancestry\.[a-z.]+/family-tree/person/tree/(\d+)/person/(\d+)', re.I)),
)


def site_person_ids(links) -> dict[str, str]:
    """`{site: id}` for a captured page that is one person's own page.

    Capture creates an inbox stub, not a person, so the id is a hint on the
    stub (`external_ids:`) about the person the page is about - the first
    name under `people:`. `fha process` carries it into the source's notes so
    it reaches that person's `external_ids` when the person is linked.
    """
    found: dict[str, str] = {}
    for link in links or []:
        url = link.get('url') if isinstance(link, dict) else link
        for site, rx in _SITE_PERSON_ID_RES:
            m = rx.search(str(url or ''))
            if m and site not in found:
                if site == 'ancestry':
                    found[site] = f'{m.group(1)}/{m.group(2)}'
                else:
                    found[site] = m.group(1).upper() if site == 'familysearch' else m.group(1)
    return found


def _external_ids_lines(result: 'RecipeResult') -> list[str]:
    ids = site_person_ids(result.external_links)
    if not ids:
        return []
    return ['external_ids:'] + [f'  {site}: {_yaml_inline(str(v))}' for site, v in ids.items()]


def _needs_info_lines(result: 'RecipeResult') -> list[str]:
    if not result.needs_info:
        return []
    return ['needs_info: true', f'needs_info_reason: {_yaml_inline(result.needs_info)}']


def _render_stub(result: RecipeResult, *, accessed: str, has_asset: bool,
                 original_filename: str | None = None) -> str:
    """Render the inbox `*.notes.md` source stub (SPEC §12.1) as text.

    Light, optional frontmatter (the recipe's citation fields) over a freeform
    body - never a §14 record. `people:` lists the *names* the page showed, a
    hint the processing pass reconciles against the index; it is not the §14
    P-id `people:` list (a stub has no resolved P-ids yet).

    `has_asset` is False for TOOLING §13b case (c) - the page only points
    elsewhere, no downloadable image/document and no HTML snapshot. That
    pointer-only case is flagged `asset_elsewhere: true` so `fha process`
    knows the missing companion is deliberate, not an oversight (the explicit
    flag `process.py`'s `_companion_for_sidecar` requires before it will mint
    a no-asset source record).

    `original_filename` is the name of a `.jfif` photo whose copy is named
    `.jpg` (`_lib.jpeg_filing_name`); `fha process` carries it into the record.
    """
    lines = ['---']
    if result.title:
        lines.append(f'title: {_yaml_inline(result.title)}')
    lines.append(f'source_type: {result.source_type}')
    if original_filename:
        lines.append(f'original_filename: {_yaml_inline(original_filename)}')
    if not has_asset and result.external_links:
        lines.append('asset_elsewhere: true')
    if result.citation:
        lines.append('citation: >')
        lines += [f'  {ln}' for ln in (result.citation.splitlines() or [''])]
    if result.repository:
        lines.append(f'repository: {_yaml_inline(result.repository)}')
    if result.newspaper:
        lines.append(f'newspaper: {_yaml_inline(result.newspaper)}')
    if result.source_date:
        lines.append(f'source_date: {_yaml_inline(result.source_date)}')
    if result.source_class:
        lines.append(f'source_class: {result.source_class}')
    if result.external_links:
        lines.append('external_links:')
        for link in result.external_links:
            url = link.get('url') if isinstance(link, dict) else str(link)
            if not url:
                continue
            lines.append(f'  - url: {_yaml_inline(str(url))}')
            link_accessed = (link.get('accessed') if isinstance(link, dict) else None) or accessed
            lines.append(f'    accessed: {_yaml_inline(str(link_accessed))}')
    if result.people:
        lines.append('people:')
        lines += [f'  - {_yaml_inline(str(name))}' for name in result.people]
    lines += _external_ids_lines(result)
    lines += _needs_info_lines(result)
    lines.append('---')
    lines.append('')
    body = result.body.strip()
    lines.append(body if body else '*(captured page - no visible text extracted)*')
    lines.append('')
    return '\n'.join(lines)


def _unique_stub_stem(inbox: Path, slug: str, asset_suffix: str | None = None) -> str:
    """Return a `{stem}` (slug, else slug-2, slug-3 …) free of a `.notes.md` clash.

    The stub and its optional asset share this stem so they pair by basename
    (SPEC §12.1 lone-sidecar rule) - so the collision check looks at the stub
    name and the optional asset name. `shutil.copy2` overwrites by default, so
    the asset collision check is part of the safety contract, not decoration.
    """
    stem = slug
    n = 2
    suffix = (asset_suffix or '').lower()
    while (
        (inbox / f'{stem}.notes.md').exists()
        or (suffix and (inbox / f'{stem}{suffix}').exists())
    ):
        stem = f'{slug}-{n}'
        n += 1
    return stem


# ── Research log ──────────────────────────────────────────────────────────────
# The writer lives in `_lib` (shared with `fha confirm search`); these are the
# names capture and its tests have always used.

_SEARCH_LOG_DDL = SEARCH_LOG_DDL


def _write_capture_log(
    archive_root: Path,
    *,
    date: str,
    question: str,
    repository: str,
    collection: str,
    terms: str,
    result: str,
) -> str:
    """Record the capture as a search in the research log (SPEC §17c), so
    `fha report`'s "already searched" can see it. Returns 'index', 'log' or
    'none' for the status line; a logging failure never fails the capture
    (the stub is already safely written)."""
    return append_research_log_entry(
        archive_root, date=date, question=question, repository=repository,
        collection=collection, terms=terms, result=result)


# ── Top-level ─────────────────────────────────────────────────────────────────

class CaptureError(Exception):
    """A user-facing capture failure (bad input or refusal)."""


class CaptureWriteError(Exception):
    """A filesystem failure while staging a capture.

    Bad flags and unsafe inputs are user errors (exit 2). A failed mkdir,
    write, or asset copy means the tool could not complete a requested
    mutation, so the CLI must report the standard tool-failure exit code
    instead of looking like the page itself was invalid.
    """


class BundleError(Exception):
    """A staged bundle that `--ingest` cannot read (TOOLING_INGESTION §6).

    A malformed bundle (nothing in it to file, unreadable/invalid `capture.json`)
    is reported and left in place - never half-ingested, never silently dropped
    - and must not abort the sweep of its sibling bundles.
    """


def _read_html(asset: Path | None) -> str:
    """Read page HTML from stdin, falling back to an HTML `--asset` file.

    The paste-fallback path pipes the page on stdin (`… | fha capture`); when no
    stdin is piped, an `--asset` that is itself the saved page is read as the
    HTML (TOOLING_INGESTION §2.1: HTML comes from stdin or `--asset`). A binary asset
    (an image download) yields no usable HTML - the generic recipe then works
    from `--url`/`--title` alone.
    """
    data = ''
    if not sys.stdin.isatty():
        try:
            # Read the raw bytes and decode UTF-8 explicitly: sys.stdin.read()
            # would use the locale encoding (cp1252 on Windows), turning a piped
            # UTF-8 page's en-dashes and accents into mojibake that then breaks
            # date/name extraction. errors='replace' keeps a stray byte from
            # aborting the whole capture.
            raw = sys.stdin.buffer.read()
            data = raw.decode('utf-8', errors='replace')
        except Exception:
            data = ''
    if data.strip():
        return data
    if asset is not None and asset.suffix.lower() in ('.html', '.htm', '.xhtml'):
        try:
            return asset.read_text(encoding='utf-8', errors='replace')
        except OSError as e:
            raise CaptureError(f'could not read --asset {asset.name}: {e}')
    return ''


def _resolve_recipe_result(
    *,
    url: str | None,
    title: str | None,
    source_type: str | None,
    source_date: str | None,
    html: str | None,
    notes: str | None,
    people: list[str] | None,
    repository: str | None = None,
    citation: str | None = None,
    source_class: str | None = None,
    newspaper: str | None = None,
    needs_info: str | None = None,
) -> tuple[str, RecipeResult]:
    """Choose a recipe and apply the explicit/override fields (the human's nudge).

    Shared by the lone-sidecar path (`run_capture`) and the §12.1 bundle-folder
    path (`_ingest_bundle_folder`), so both resolve title/type/date/notes/people
    identically. `--title`/`--type`/`--date` (and the staged-bundle
    `notes`/`people` overrides) always win over the recipe's scrape (§13b).
    Returns `(recipe_name, result)`.

    `html` is None for a bundle that holds no saved page. No recipe runs then:
    given an empty page a recipe still fills in its stock words ("Ancestry
    record", "captured page"), and those would reach the source's citation as
    if someone had read them. Everything comes from the explicit fields.
    """
    if html is None:
        recipe_name, result = _NO_PAGE, RecipeResult(repository=domain_of(url) or None)
    else:
        recipe_name, result = choose_recipe(html, url, _load_site_recipes())

    result.needs_info = needs_info
    if title:
        result.title = title
    if repository:
        # A human correction to "Where it's from" wins over the recipe/host
        # guess, like --title/--type/--date.
        result.repository = repository
    if newspaper and newspaper.strip():
        # The paper the page named (the add-on reads it from the clipping).
        result.newspaper = newspaper.strip()
    if citation and citation.strip():
        # A citation the page itself supplied (a site's own "cite this", sent
        # in capture.json) is better than the one the recipe assembles.
        result.citation = citation.strip()
    if _valid_source_class(source_class):
        # What the record said about itself at capture (an index entry is
        # derivative) wins over the recipe's reading of the saved page.
        result.source_class = _valid_source_class(source_class)
    if source_type:
        st = source_type.strip().lower()
        if st not in SOURCE_TYPES:
            raise CaptureError(format_source_type_error(source_type, where='--type'))
        result.source_type = st
    elif result.source_type not in SOURCE_TYPES:
        # A recipe must still stay within vocabulary; the generic default already
        # does, but a misbehaving recipe shouldn't write a bad stub.
        result.source_type = _GENERIC_SOURCE_TYPE
    if source_date:
        normalized = normalize_date(source_date)
        if normalized is None:
            raise CaptureError(format_edtf_error(source_date, field='--date'))
        result.source_date = normalized
    elif result.source_date and not is_valid_edtf(str(result.source_date)):
        normalized = normalize_date(str(result.source_date))
        if normalized is None:
            print(f'WARNING: recipe produced a source_date {result.source_date!r} '
                  'that the archive could not read; dropping it from the stub.',
                  file=sys.stderr)
            result.source_date = None
        else:
            result.source_date = normalized

    # Staged-bundle overrides (TOOLING_INGESTION §6): the human's curated body and
    # names win over the recipe's scrape, exactly like --title/--type/--date above.
    if notes is not None:
        result.body = notes
    if people is not None:
        # The human's curated names come first, then any recipe-found name not
        # already present (case-insensitive dedup, preserving each name's
        # first-seen spelling). This is additive on purpose: the panel's people
        # come from the in-browser JSON-LD/microdata harvest, while the Python
        # recipe extracts household/family people from tables the panel never
        # showed - replacing rather than merging would silently DROP those
        # recipe-found relatives (e.g. a Find a Grave family list). People are
        # review hints the reviewer reconciles, so extra noise is tolerable but
        # lost relatives are not. (Place-shaped label noise is already kept out
        # by the _common.py people guard.)
        seen = {name.strip().lower() for name in people}
        merged = list(people)
        merged += [n for n in result.people if n.strip().lower() not in seen]
        result.people = merged

    # An explicit url that no recipe surfaced still belongs in external_links.
    if url and not any((isinstance(l, dict) and l.get('url') == url) for l in result.external_links):
        result.external_links.insert(0, {'url': url})

    if html is None:
        # With an address there is something to cite; with none, filing uses
        # the title alone.
        if url and result.title and not result.citation:
            bits = [result.title.rstrip('.'), result.repository]
            result.citation = '. '.join(b for b in bits if b) + f'. {url}'
        if not result.body.strip():
            result.body = '*(no notes came with this file)*'

    return recipe_name, result


# The recipe name reported for a bundle with no saved page to read.
_NO_PAGE = 'no-page'


def _recipe_words(recipe_name: str) -> str:
    """How the capture lines name where the details came from."""
    if recipe_name == _NO_PAGE:
        return "the capture's own files"
    return 'generic recipe' if recipe_name == 'generic' else f'{recipe_name} recipe'


def run_capture(
    archive_root: Path,
    fha_config: dict,
    *,
    url: str | None,
    title: str | None,
    source_type: str | None,
    source_date: str | None,
    asset: Path | None,
    html: str | None,
    accessed: str | None = None,
    notes: str | None = None,
    people: list[str] | None = None,
    repository: str | None = None,
    citation: str | None = None,
    source_class: str | None = None,
    newspaper: str | None = None,
    needs_info: str | None = None,
    log_search: bool = True,
    dry_run: bool = False,
) -> Result:
    """Capture a page into an inbox source stub and log the search (TOOLING §13b).

    Returns a `Result` (Result == int, so callers/tests comparing against EXIT_*
    keep working).  The capture narration is printed inline as the stub/asset are
    staged - those side effects and their progress lines stay here per the
    structured-result contract - and the staged stub/asset are listed in
    `changed` (empty under --dry-run).  Raises CaptureError/CaptureWriteError for
    the `_run_capture` bridge to translate into exit codes.

    `accessed`/`notes`/`people` are the staged-bundle override seam (the
    `--ingest` sweep, TOOLING_INGESTION §6): they default to inert (`None`), so
    the paste-fallback path is byte-identical.  When supplied they win over the
    scrape the same way `--title`/`--type`/`--date` do - `accessed` is the date
    the human actually viewed the page, `notes` is their free-text body, and
    `people` are their curated name hints (unioned ahead of any recipe-found
    names, deduplicated). `citation` is one the page itself supplied (a site's
    own "cite this"), which replaces the recipe's assembled guess, and
    `source_class` what the record said about itself (an index is derivative).
    `html` is None when a staged bundle holds no saved page (`_read_bundle`).
    `needs_info` marks an item that came in with no title of its own, and
    `log_search` is False for a loose file: dropping a photo in is no search.
    """
    recipe_name, result = _resolve_recipe_result(
        url=url, title=title, source_type=source_type, source_date=source_date,
        html=html, notes=notes, people=people, repository=repository,
        citation=citation, source_class=source_class, newspaper=newspaper,
        needs_info=needs_info,
    )

    accessed = accessed or _today()
    if not result.title:
        result.title = domain_of(url) or 'captured page'

    slug = _slugify(result.title)
    inbox = resolve_path('inbox', fha_config, archive_root)
    filing_name = jpeg_filing_name(asset) if asset is not None else ''
    asset_suffix = Path(filing_name).suffix.lower() if asset is not None else None
    renamed = asset is not None and filing_name != asset.name
    stem = _unique_stub_stem(inbox, slug, asset_suffix)
    if needs_info and stem != slug:
        # A second farm.jpg is `farm 2` in title as in file name, so the two can be told
        # apart, and `source_needs_details` can tell a file-name title from one he wrote.
        result.title += ' ' + stem[len(slug) + 1:]
    stub_path = inbox / f'{stem}.notes.md'
    stub_text = _render_stub(result, accessed=accessed, has_asset=asset is not None,
                             original_filename=asset.name if renamed else None)

    asset_dest: Path | None = None
    if asset is not None:
        asset_dest = inbox / f'{stem}{asset_suffix}'

    matched = _recipe_words(recipe_name)
    if dry_run:
        print(f'[dry-run] Would capture via {matched} ({result.source_type})')
        print(f'[dry-run] Would stage stub {_rel(stub_path, archive_root)}')
        if asset_dest is not None:
            print(f'[dry-run] Would copy asset {_rel(asset_dest, archive_root)}')
        if renamed:
            print(f'[dry-run] {jpeg_filing_note(asset.name, asset_dest.name)}')
        if log_search:
            print('[dry-run] Would log the search in notes/research-log.md (and the index, if built)')
        return Result(exit_code=EXIT_CLEAN, data={'status': 'dry-run', 'recipe': recipe_name})

    try:
        inbox.mkdir(parents=True, exist_ok=True)
        stub_path.write_text(stub_text, encoding='utf-8')
    except OSError as e:
        raise CaptureWriteError(
            f'could not stage stub {_rel(stub_path, archive_root)}: {e}'
        ) from e
    if asset is not None and asset_dest is not None:
        if asset_dest.exists():
            stub_path.unlink(missing_ok=True)
            raise CaptureError(
                f'inbox asset destination already exists: {_rel(asset_dest, archive_root)}'
            )
        try:
            shutil.copy2(asset, asset_dest)
        except OSError as e:
            stub_path.unlink(missing_ok=True)
            raise CaptureWriteError(
                f'could not copy --asset {asset.name} into the inbox: {e}'
            ) from e

    stub_rel = _rel(stub_path, archive_root)
    log_sink = _write_capture_log(
        archive_root,
        date=accessed,
        question=result.title or '',
        repository=result.repository or domain_of(url),
        collection=result.collection,
        terms=result.terms,
        result=f'staged {stub_rel}',
    ) if log_search else 'none'

    print(f'Captured via {matched} ({result.source_type})')
    print(f'Staged stub {stub_rel}')
    if asset_dest is not None:
        print(f'Copied asset {_rel(asset_dest, archive_root)}')
    if renamed:
        print(jpeg_filing_note(asset.name, asset_dest.name))
    if result.people:
        print(f'Person hints: {", ".join(result.people)}')
    if log_sink == 'index':
        print('Logged the search in the index (search_log)')
    elif log_sink == 'log':
        print('Logged the search in notes/research-log.md')
    changed = [str(stub_path)]
    if asset_dest is not None:
        changed.append(str(asset_dest))
    return Result(
        exit_code=EXIT_CLEAN,
        data={'status': 'ok', 'recipe': recipe_name, 'stub': stub_rel},
        changed=changed,
    )


def _rel(path: Path, archive_root: Path) -> str:
    """Display a path relative to the archive root when possible, else posix."""
    try:
        return path.resolve().relative_to(archive_root.resolve()).as_posix()
    except (ValueError, OSError):
        return path.as_posix()


# ── --path: register an asset that must never move ──────────────────────────

def _render_pointer_stub(
    *, title: str | None, note: str | None, given_path: str, absolute_path: str,
) -> str:
    """Render the `--path` pointer stub: no recipe, no HTML, just a location.

    `asset_elsewhere: true` reuses the existing TOOLING §13b case-(c) flag - a
    stub with no same-stem companion asset sitting beside it in the inbox -
    so a later `fha process` does not treat the missing local file as a
    mistake (`_companion_for_sidecar` in process.py already treats that flag
    as deliberate). `asset_path` / `asset_path_absolute` are new fields: no
    existing stub key names an elsewhere-asset's actual location (the case-c
    flag only ever says THAT one is missing, never WHERE it lives), so this
    build adds them rather than overload a boolean. Both carry forward
    slashes for a stable cross-platform read; `asset_path` is the path
    exactly as the human typed it (their own shorthand may be meaningful to
    them - a mapped drive letter, a relative note-to-self), `asset_path_absolute`
    is the resolved, unambiguous form a future `fha process` pass can act on
    regardless of the working directory it runs from.
    """
    lines = ['---']
    if title:
        lines.append(f'title: {_yaml_inline(title)}')
    lines.append('asset_elsewhere: true')
    lines.append(f'asset_path: {_yaml_inline(given_path)}')
    lines.append(f'asset_path_absolute: {_yaml_inline(absolute_path)}')
    lines.append('---')
    lines.append('')
    body = (note or '').strip()
    lines.append(body if body else '*(registered by path - no note given)*')
    lines.append('')
    return '\n'.join(lines)


def run_capture_path(
    archive_root: Path,
    fha_config: dict,
    *,
    path: str,
    note: str | None = None,
    title: str | None = None,
    dry_run: bool = False,
    check_path: str | Path | None = None,
) -> Result:
    """Register a must-never-move asset: write ONE pointer stub, touch nothing else.

    `check_path` is NOT a CLI concern - `fha capture --path` always resolves
    `path` itself against its own process cwd, the natural reading for a
    human-typed shell argument. It exists for a caller (`fha serve`'s
    capture.path verb) whose relative paths mean something else: the server
    process has no cwd meaningful to the browser, so the workbench resolves
    a relative form value against `archive_root` instead - but that resolved
    form must never overwrite what gets stored as `asset_path` (P2 codex
    finding, round 6, PR #30: a typed `photos/grandma.jpg` was being stored
    as a machine-specific absolute path). Passing the archive-relative
    candidate here lets it drive the existence check / `asset_path_absolute`
    while `path` itself - stored verbatim as `asset_path` below - stays
    exactly what the human typed.

    Some assets (a photo still living in a family member's own library, a
    document in someone else's archive folder) can never be copied, moved, or
    renamed - but the human still wants it on the processing queue. This mode
    reads no HTML and stages no asset copy; the pointed-at file is only ever
    `.exists()`-checked, never opened, moved, or renamed. Durable identity
    (an embedded `SOURCE:` keyword, per TOOLING §13b's photos-are-never-
    renamed rule) is a later `fha process` pass's job - this tool only gets
    the item into the queue.

    `slug` comes from the target FILE's own stem (there is no page title to
    borrow), so the stub is named after what it points at, not a generic
    placeholder; `_unique_stub_stem` still guards against a same-named stub
    already sitting in the inbox.

    A missing target (an unplugged external drive, a typo'd path) is not a
    hard refusal - the human may be capturing before reconnecting the drive -
    so the stub is still written and the warning is recorded either way; only
    the LIVE write's exit code reflects it (1, warnings), matching the
    module's other dry-run branches, which always report a clean preview
    (exit 0) regardless of what a real run would warn about.

    House engine contract: this returns a Result and never prints - every line
    a terminal run shows lives in `Result.messages` instead, in the same order
    and wording, for `_run_capture` (the CLI layer) to render. That is what
    lets `fha serve` read this function's output as structured messages
    instead of scraping captured stdout/stderr.
    """
    target = Path(check_path) if check_path is not None else Path(path)
    given_path = str(path).replace('\\', '/')
    absolute_path = str(target.resolve()).replace('\\', '/')
    exists = target.exists()

    slug = _slugify(target.stem)
    inbox = resolve_path('inbox', fha_config, archive_root)
    # `asset_suffix` matters here exactly like it does for the scraped-page
    # path above: without it, `_unique_stub_stem` only checks for a colliding
    # `.notes.md`, so a pointer stub for an EXTERNAL /library/grandma.jpg
    # could land at the same stem as an unrelated LOCAL inbox/grandma.jpg -
    # `gather_inbox()`/`fha process` then pair the new sidecar with that
    # stranger asset by stem, and the pointer-only source is never processed
    # as pointer-only (P2 codex finding, round 7, PR #30).
    stem = _unique_stub_stem(inbox, slug, target.suffix.lower())
    stub_path = inbox / f'{stem}.notes.md'
    stub_text = _render_pointer_stub(
        title=title, note=note, given_path=given_path, absolute_path=absolute_path)

    missing_warning = (
        f'WARNING: {given_path} not found right now - recorded anyway; '
        'the drive may be unplugged.'
    )

    if dry_run:
        result = Result(exit_code=EXIT_CLEAN, data={'status': 'dry-run', 'exists': exists})
        result.add('info', f'[dry-run] Would register {given_path}')
        if not exists:
            result.add('warning', missing_warning)
        result.add('info', f'[dry-run] Would stage stub {_rel(stub_path, archive_root)}')
        result.add('info', '[dry-run] --- stub contents ---')
        for line in stub_text.splitlines():
            result.add('info', f'[dry-run] {line}')
        result.add('info', '[dry-run] --- end stub contents ---')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    result = Result(
        exit_code=(EXIT_CLEAN if exists else EXIT_WARNINGS),
        data={'status': 'ok', 'exists': exists, 'stub': _rel(stub_path, archive_root)},
        changed=[str(stub_path)],
    )
    if not exists:
        result.add('warning', missing_warning)

    try:
        inbox.mkdir(parents=True, exist_ok=True)
        stub_path.write_text(stub_text, encoding='utf-8')
    except OSError as e:
        raise CaptureWriteError(
            f'could not stage stub {_rel(stub_path, archive_root)}: {e}'
        ) from e

    result.add('info', f'Registered {given_path}')
    result.add('info', f'Staged stub {_rel(stub_path, archive_root)}')

    return result


# ── Multi-asset ingest: the §12.1 inbox bundle folder (the "both" case) ─────────

def _unique_bundle_dir(inbox: Path, slug: str) -> Path:
    """Return an inbox bundle-folder path (`slug`, else `slug-2`, …) free of clash."""
    name = slug
    n = 2
    while (inbox / name).exists():
        name = f'{slug}-{n}'
        n += 1
    return inbox / name


def _render_bundle_notes(
    result: RecipeResult,
    *,
    accessed: str,
    assets: list[tuple[str, str]],
    primary: str | None = None,
    attach_to: str | None = None,
    original_names: dict[str, str] | None = None,
) -> str:
    """Render a §12.1 bundle `notes.md`: light hint frontmatter + per-file roles + prose.

    `attach_to` is the source he said these files belong to (a neighbouring
    FamilySearch film image of a deed he already holds): written as
    `attach_to: s-…`, which `fha process` reads to add the files to that
    source instead of minting a new one. Deleting the line files them as a
    new source, so the comment beside it says so.

    `primary` names the one file the capture marked as the source's main file
    (capture.json `is_primary`, e.g. a Find a Grave memorial's gravestone): it
    is written `is_primary: true`, which `fha process` honours.

    `original_names` maps a file the bundle copy names `.jpg` to the `.jfif`
    name it was saved under, written as its `original_filename:`.

    `assets` is a list of `(filename, role)` pairs filed in the bundle folder. The
    frontmatter mirrors the lone-sidecar stub's hints (title/source_type/citation/
    repository/source_date/external_links/people) and adds the `files:` role
    inventory `fha process` reads when it dissolves the bundle into one source
    (each file → the record's `files:` inventory with its role). The body is the
    human's notes (or the page's visible text), which flow into `## Notes`.
    """
    lines = ['---']
    if result.title:
        lines.append(f'title: {_yaml_inline(result.title)}')
    if attach_to:
        lines.append(f'attach_to: {attach_to}   # add these files to that source; '
                     'delete this line to file them as a new source')
    lines.append(f'source_type: {result.source_type}')
    if result.citation:
        lines.append('citation: >')
        lines += [f'  {ln}' for ln in (result.citation.splitlines() or [''])]
    if result.repository:
        lines.append(f'repository: {_yaml_inline(result.repository)}')
    if result.newspaper:
        lines.append(f'newspaper: {_yaml_inline(result.newspaper)}')
    if result.source_date:
        lines.append(f'source_date: {_yaml_inline(result.source_date)}')
    if result.source_class:
        lines.append(f'source_class: {result.source_class}')
    if result.external_links:
        lines.append('external_links:')
        for link in result.external_links:
            url = link.get('url') if isinstance(link, dict) else str(link)
            if not url:
                continue
            lines.append(f'  - url: {_yaml_inline(str(url))}')
            link_accessed = (link.get('accessed') if isinstance(link, dict) else None) or accessed
            lines.append(f'    accessed: {_yaml_inline(str(link_accessed))}')
    if result.people:
        lines.append('people:')
        lines += [f'  - {_yaml_inline(str(name))}' for name in result.people]
    lines += _external_ids_lines(result)
    lines += _needs_info_lines(result)
    if assets:
        # SPEC §14: `is_primary: true` alone marks the main file. An asset
        # an older add-on sent as role `primary` is written that way.
        if not primary:
            primary = next((f for f, r in assets if r == 'primary'), None)
        lines.append('files:')
        for filename, role in assets:
            lines.append(f'  - file: {_yaml_inline(filename)}')
            if role and role != 'primary':
                lines.append(f'    role: {_yaml_inline(role)}')
            if primary and filename == primary:
                lines.append('    is_primary: true')
            if original_names and filename in original_names:
                lines.append(f'    original_filename: {_yaml_inline(original_names[filename])}')
    lines.append('---')
    lines.append('')
    body = result.body.strip()
    lines.append(body if body else '*(captured page - no visible text extracted)*')
    lines.append('')
    return '\n'.join(lines)


def _ingest_bundle_folder(
    archive_root: Path,
    fha_config: dict,
    *,
    url: str | None,
    title: str | None,
    source_type: str | None,
    source_date: str | None,
    html: str | None,
    accessed: str | None,
    notes: str | None,
    people: list[str] | None,
    repository: str | None,
    assets: list[tuple[Path, str]],
    citation: str | None = None,
    source_class: str | None = None,
    newspaper: str | None = None,
    needs_info: str | None = None,
    dry_run: bool = False,
    primary: str | None = None,
    attach_to: str | None = None,
) -> Result:
    """File a multi-asset capture as a §12.1 inbox BUNDLE FOLDER (the "both" case).

    SPEC §12.1: the moment a stub has more than one file it is a bundle folder
    `inbox/<slug>/` holding one `notes.md` plus every asset, the folder grouping
    them until `fha process` dissolves it into a single source (one S-id, each
    file in the record's `files:` inventory with its role, notes → `## Notes`).

    The raw `page.html` is the scrape source the recipe re-extracts from here (as
    in the lone-sidecar path); it is NOT copied in as a durable asset, so the
    bundle folder holds only `notes.md` + the page copy + the evidence file (the
    capture's three durable artifacts). Mirrors `run_capture`'s recipe/override
    resolution and research-log write so the only difference is the on-disk shape.
    """
    recipe_name, result = _resolve_recipe_result(
        url=url, title=title, source_type=source_type, source_date=source_date,
        html=html, notes=notes, people=people, repository=repository,
        citation=citation, source_class=source_class, newspaper=newspaper,
        needs_info=needs_info,
    )
    accessed = accessed or _today()
    if not result.title:
        result.title = domain_of(url) or 'captured page'

    slug = _slugify(result.title)
    inbox = resolve_path('inbox', fha_config, archive_root)
    folder = _unique_bundle_dir(inbox, slug)

    # Plan the destination filenames (each asset's own name; the page copy and
    # evidence already arrive uniquely named). A name clash between two assets is a
    # malformed bundle the engine should refuse before writing anything.
    # A photo saved as .jfif is copied as .jpg; one whose .jpg name another file
    # of the bundle has takes `-2`, so both come in.
    planned: list[tuple[Path, str, str]] = []  # (src, dest_name, role)
    used: set[str] = set()
    own_names = {src.name.lower() for src, _role in assets}
    original_names: dict[str, str] = {}
    for src, role in assets:
        dest_name = src.name
        if dest_name in used:
            raise CaptureError(
                f'bundle has two assets named {dest_name!r}; cannot file them together'
            )
        filing_name = jpeg_filing_name(src)
        if filing_name != src.name:
            dest_name = free_filing_name(filing_name, own_names | {name.lower() for name in used})
            original_names[dest_name] = src.name
            if primary == src.name:
                primary = dest_name
        used.add(dest_name)
        planned.append((src, dest_name, role))

    asset_hints = [(dest_name, role) for _, dest_name, role in planned]
    notes_text = _render_bundle_notes(result, accessed=accessed, assets=asset_hints, primary=primary,
                                      attach_to=attach_to, original_names=original_names)

    matched = _recipe_words(recipe_name)
    notes_rel = _rel(folder / 'notes.md', archive_root)
    if dry_run:
        print(f'[dry-run] Would capture via {matched} ({result.source_type})')
        print(f'[dry-run] Would stage bundle folder {_rel(folder, archive_root)}/ with:')
        print(f'[dry-run]   notes.md')
        for _, dest_name, role in planned:
            print(f'[dry-run]   {dest_name}' + (f'  (role: {role})' if role else ''))
        for dest_name, old_name in original_names.items():
            print(f'[dry-run] {jpeg_filing_note(old_name, dest_name)}')
        print('[dry-run] Would log the search in notes/research-log.md (and the index, if built)')
        return Result(exit_code=EXIT_CLEAN, data={'status': 'dry-run', 'recipe': recipe_name})

    try:
        folder.mkdir(parents=True, exist_ok=False)
    except OSError as e:
        raise CaptureWriteError(
            f'could not create bundle folder {_rel(folder, archive_root)}: {e}'
        ) from e
    try:
        (folder / 'notes.md').write_text(notes_text, encoding='utf-8')
        for src, dest_name, _role in planned:
            shutil.copy2(src, folder / dest_name)
    except OSError as e:
        # Roll the partial folder back so a failed write never leaves a half bundle.
        shutil.rmtree(folder, ignore_errors=True)
        raise CaptureWriteError(
            f'could not stage bundle folder {_rel(folder, archive_root)}: {e}'
        ) from e

    log_sink = _write_capture_log(
        archive_root,
        date=accessed,
        question=result.title or '',
        repository=result.repository or domain_of(url),
        collection=result.collection,
        terms=result.terms,
        result=f'staged {notes_rel}',
    )

    print(f'Captured via {matched} ({result.source_type})')
    print(f'Staged bundle folder {_rel(folder, archive_root)}/')
    if attach_to:
        print(f'  (its files go into the source you already have, {attach_to}, when you process it)')
    print(f'  notes.md')
    for _, dest_name, role in planned:
        print(f'  {dest_name}' + (f'  (role: {role})' if role else ''))
    for dest_name, old_name in original_names.items():
        print(jpeg_filing_note(old_name, dest_name))
    if result.people:
        print(f'Person hints: {", ".join(result.people)}')
    if log_sink == 'index':
        print('Logged the search in the index (search_log)')
    elif log_sink == 'log':
        print('Logged the search in notes/research-log.md')

    changed = [str(folder / 'notes.md')]
    changed += [str(folder / dest_name) for _, dest_name, _ in planned]
    return Result(
        exit_code=EXIT_CLEAN,
        data={'status': 'ok', 'recipe': recipe_name, 'stub': notes_rel,
              'bundle_folder': True},
        changed=changed,
    )


# ── Ingest: sweep staged bundles into the inbox (TOOLING_INGESTION §6) ──────────

# Where the browser companion (and the bookmarklet / native host) drop staged
# bundles when nothing reroutes the browser's downloads. `--ingest` sweeps from
# here into the archive's real `inbox/` - the one sanctioned move at intake.
_DEFAULT_STAGING_NAME = 'fha-inbox'   # inside the Downloads folder
# Swept bundles are *parked* here, never hard-deleted (never-lose-the-human's-work).
_INGESTED_DIRNAME = '.ingested'

# A photo another member shared to an Ancestry tree, in the media viewer.
# Ancestry's page for it lists the other members who saved the photo, so a
# copy of that page is never brought into the archive (PR #258 round 5): the
# capture add-on stopped making one, and a capture from an older add-on that
# still did has it left in the staging folder.
_ANCESTRY_SHARED_PHOTO_RE = re.compile(
    r'ancestry\.[a-z.]+/mediaui-viewer/(?:[^?#\s]*/)?media/'
    r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', re.I)
_SHARED_PHOTO_COPY_NOTE = ("The copy of Ancestry's page was left out: it lists other members who saved "
                           "this photo. The photo's address is kept.")
_PAGE_COPY_SUFFIXES = ('.html', '.htm', '.xhtml', '.mhtml', '.mht')


class SharedPhotoWithoutPicture(BundleError):
    """A shared Ancestry photo's capture that holds no photo once the copy of
    Ancestry's page is left out - an older add-on saved only that copy. Not
    ingested at all: filed, it would be a photo source with no photo, which
    the Seen It add-on would show as "in the archive" (PR #258 round 6)."""


_SHARED_PHOTO_OLD_ADDON = (
    "This shared photo was captured with an older version of the add-on, which saved only a copy of "
    "Ancestry's page (it lists other members) and not the photo. Nothing was filed. Update the add-on "
    "(fha update-tools, then reload it in chrome://extensions), open the photo again and press Capture "
    "this photo.")
_SHARED_PHOTO_NO_PICTURE = (
    "This shared photo was captured without the photo itself - only its address was saved. Nothing was "
    "filed. Update the add-on (fha update-tools, then reload it in chrome://extensions), open the photo "
    "again and press Capture this photo.")
# Where a shared-photo capture that cannot be filed is set aside in the
# staging folder - beside `.ingested/`, never deleted - so it is reported
# once and then left in peace (PR #258 round 7).
_NOT_FILED_DIRNAME = '.not-filed'


# The roles a capture gives the photo itself (the add-on's `front`, an older
# capture's `record`, a hand-built bundle's `photo`, an older add-on's
# `primary` main-file mark).
_PICTURE_ROLES = frozenset({'front', 'back', 'record', 'photo', 'primary'})


def _looks_like_picture(path: Path) -> bool:
    """Whether a file's first bytes are a picture's: JPEG (whatever its
    extension: Chrome on Windows saves one as .jfif), PNG, GIF, WebP,
    TIFF, BMP, or HEIC/AVIF. A PDF counts too: a shared will or deed is
    often one, and it is the item itself. Read from the bytes, never from
    the name."""
    try:
        with open(path, 'rb') as fh:
            head = fh.read(16)
    except OSError:
        return False
    return (head[:3] == b'\xff\xd8\xff' or head[:8] == b'\x89PNG\r\n\x1a\n' or head[:6] in (b'GIF87a', b'GIF89a')
            or (head[:4] == b'RIFF' and head[8:12] == b'WEBP') or head[:4] in (b'II*\x00', b'MM\x00*')
            or head[:2] == b'BM' or head[:5] == b'%PDF-'
            or head[4:12] in (b'ftypheic', b'ftypheix', b'ftypmif1', b'ftypavif', b'ftypmsf1'))


def _holds_a_picture(assets: list[tuple[Path, str]]) -> bool:
    """Whether a capture's kept assets include its picture: an asset in a
    picture role, or any whose bytes are a picture's. Never decided by the
    file's extension: a photo with an odd name is still the photo (PR #258
    round 8)."""
    for path, role in assets:
        if path.suffix.lower() in _PAGE_COPY_SUFFIXES or path.suffix.lower() in ('.json', '.txt', '.md'):
            continue
        if role in _PICTURE_ROLES or _looks_like_picture(path):
            return True
    return False


def _without_shared_photo_page_copy(cap: dict, assets: list[tuple[Path, str]]) -> list[tuple[Path, str]]:
    """A shared Ancestry photo's capture, less any copy of Ancestry's page.

    The copy (role `webpage`, or any saved HTML page) stays in the staging
    folder, parked with the rest of the bundle - never deleted - and one plain
    line in the notes says why it is not in the archive. The photo's address
    keeps only its path through /media/{id}: its query (destTreeId, hid, …)
    names her own tree, and goes into no citation or link. A capture with
    no picture once that copy is left out - or with none at all - raises
    `SharedPhotoWithoutPicture`: a photo source without its photo is never
    filed. Every other capture is returned as it came."""
    url = str(cap.get('url') or '')
    if not _ANCESTRY_SHARED_PHOTO_RE.search(url):
        return assets
    parts = urlsplit(url)
    m = re.match(r'^(.*?/media/[0-9a-f-]{36})', parts.path, re.I)
    if parts.scheme and parts.netloc and m:
        cap['url'] = f'{parts.scheme}://{parts.netloc}{m.group(1)}'
    # The citation names the photo by the title the capture gave it, never by
    # the page's <h1> or og:title, which can be the sharer's tree name and
    # would reach the shared site (PR #258 round 10). With no title in
    # capture.json, the recipe uses the tab's own <title>.
    title = str(cap.get('title') or '').strip()
    if title and not str(cap.get('citation') or '').strip():
        cap['citation'] = f"{title.rstrip('.')}. Ancestry.com. {cap['url']}"

    kept = [(path, role) for path, role in assets
            if role != 'webpage' and path.suffix.lower() not in _PAGE_COPY_SUFFIXES]
    if not _holds_a_picture(kept):
        raise SharedPhotoWithoutPicture(
            _SHARED_PHOTO_OLD_ADDON if len(kept) != len(assets) else _SHARED_PHOTO_NO_PICTURE)
    if len(kept) != len(assets):
        notes = str(cap.get('notes') or '').rstrip()
        cap['notes'] = (notes + '\n\n' + _SHARED_PHOTO_COPY_NOTE) if notes else _SHARED_PHOTO_COPY_NOTE
    return kept


def _resolve_staging_dir(staging_arg: str | None, fha_config: dict) -> Path:
    """Resolve the staging folder: explicit arg → fha.yaml `capture_staging:` → default.

    `capture_staging` is *not* an archive root (it lives under the browser's
    Downloads tree, outside the archive), so it is read straight off the config
    and `~`-expanded - never routed through `resolve_path`, which would anchor it
    under the archive root.
    """
    if staging_arg:
        return Path(staging_arg).expanduser().resolve()
    configured = fha_config.get('capture_staging')
    if configured:
        return Path(str(configured)).expanduser().resolve()
    # The default follows the real Downloads folder (a moved Downloads on
    # Windows is not ~/Downloads), where the add-on saves its bundles.
    return (downloads_dir() / _DEFAULT_STAGING_NAME).resolve()


def _iter_bundles(staging: Path) -> list[Path]:
    """Bundle subfolders of `staging`, excluding the `.ingested/` parking lot
    and the `.not-filed/` one (shared photos that could not be filed, said
    once when they were set aside - never again, and never waiting).

    Sorted by name so a sweep is deterministic (the `<slug>-<timestamp>` naming
    makes that chronological in practice).
    """
    return sorted(
        d for d in staging.iterdir()
        if d.is_dir() and d.name not in (_INGESTED_DIRNAME, _NOT_FILED_DIRNAME)
    )


def staged_bundles(fha_config: dict, staging_dir: str | None = None,
                   archive_root: Path | None = None) -> tuple[Path, list[Path]]:
    """Resolve the staging folder and list what waits in it: its un-ingested
    bundles, then the loose photos and PDFs a sweep would bring in.

    The shared discovery used by both `run_ingest` (to sweep) and `fha doctor`
    (to nudge "you have N captures waiting"). A bundle whose name is already
    parked in `.ingested/` is excluded, so the count reflects real outstanding
    work. Returns `(staging_dir, [])` when the folder doesn't exist yet.
    """
    staging = _resolve_staging_dir(staging_dir, fha_config)
    if not staging.is_dir():
        return staging, []
    ingested = staging / _INGESTED_DIRNAME
    waiting = [b for b in _iter_bundles(staging) if not (ingested / b.name).exists()]
    if archive_root is not None and _where_in_archive(staging, archive_root, fha_config):
        return staging, waiting
    return staging, waiting + [p for p in _loose_files(staging) if p.suffix.lower() in _LOOSE_SUFFIXES]


def _read_bundle(bundle: Path) -> tuple[dict, str | None, list[tuple[Path, str]]]:
    """Read a staged bundle (§3 contract): `capture.json` + `page.html` + assets.

    Returns `(capture_json, page_html, assets)`, `page_html` None when the
    bundle holds no saved page, where `assets` is a list of
    `(path, role)` pairs in capture.json order (empty for a pointer-only
    capture). Both capture.json schemas are read:

      • schema 2: an `assets: [{file, role, mode, provisional?}]` list - one entry
        per staged file, each with its role (`webpage` for the page copy,
        `record`/`front` for the evidence).
      • schema 1: the flat `asset_mode` / `asset_file` pair (one asset, or none),
        given the default `record` role.

    `run_ingest` then files zero/one asset as a lone-sidecar stub and two-or-more
    as a §12.1 bundle folder.

    The scrape source is `page.html` (the always-saved raw DOM, §3) when present;
    if a bundle omits it, the `webpage`-role HTML asset (the single-file snapshot)
    is parsed instead - the recipe reads title/canonical/meta/JSON-LD/tables, all
    of which a JSON-LD-preserving snapshot still carries. This keeps ingest
    working for a snapshot-only bundle without dropping the §3 page.html contract
    for the bundles that ship it.

    A saved photo or PDF needs no page beside it. With no HTML, the picture and
    PDF files in the folder that capture.json does not list are taken too (a
    person may have dropped one in by hand), and whatever capture.json leaves
    out is read from `photo-data.json` (`_fill_without_page`).

    Raises BundleError (left-in-place, reported) when the bundle is malformed:
    no HTML and no file to keep, a missing/unreadable/invalid
    `capture.json`, or an unreadable page/snapshot file - a browser still
    holding `page.html` open (common on Windows) must skip THIS bundle with a
    close-the-program next step, never abort the sibling bundles' sweep.
    """
    cap_path = bundle / 'capture.json'
    if not cap_path.is_file():
        raise BundleError("missing capture.json")
    try:
        # ValueError catches BOTH json.JSONDecodeError (a ValueError) and a
        # UnicodeDecodeError from non-UTF-8 bytes - the latter is NOT an OSError,
        # so a mis-encoded capture.json must be converted to BundleError here or
        # it escapes uncaught and aborts the whole sweep.
        cap = json.loads(cap_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise BundleError(f"could not read capture.json: {e}") from e
    if not isinstance(cap, dict):
        raise BundleError("capture.json is not a JSON object")

    # Forgiving schema check (never refuse): a newer companion may add fields a
    # current tool doesn't know - read what we share, nudge the human to update.
    # Accept int OR float (`2.0`) since JSON numbers often deserialize as float.
    schema = cap.get('schema')
    if isinstance(schema, (int, float)) and not isinstance(schema, bool) \
            and schema > _CAPTURE_JSON_SCHEMA:
        print(f'WARNING: bundle {bundle.name} declares capture.json schema '
              f'{schema}, newer than this tool reads ({_CAPTURE_JSON_SCHEMA}); '
              f'filing the fields it shares. Run `fha update-tools` if anything '
              f'looks missing.', file=sys.stderr)

    # Normalize the fields that flow into run_capture so a type-malformed-but-
    # JSON-valid value (a number `title`, a `null` in `people`) can't crash the
    # engine mid-sweep - that would abort sibling bundles, breaking the resilient
    # contract. Scalars are str()-coerced (forgiving: `1880` → "1880"); a
    # list/dict where text belongs is structurally wrong → reported BundleError.
    for key in ('url', 'title', 'source_type', 'source_date', 'accessed', 'notes',
                'repository', 'newspaper', 'citation', 'source_class'):
        val = cap.get(key)
        if val is None or isinstance(val, str):
            continue
        if isinstance(val, (list, dict)):
            raise BundleError(
                f"capture.json '{key}' must be text, got {type(val).__name__}")
        cap[key] = str(val)
    people = cap.get('people')
    if people is not None:
        if not isinstance(people, list):
            people = [people]
        # Drop nulls/nested structures; str()-coerce the rest (numbers etc.).
        cap['people'] = [str(x) for x in people
                         if x is not None and not isinstance(x, (list, dict))]

    # `attach_to`: the source he said this capture's files belong to (the
    # panel asks when a FamilySearch film image sits next to one the archive
    # holds). Anything but a source id is dropped: a new source is the safe
    # answer, and he is told.
    cap.pop('needs_info', None)      # ours to decide (`_fill_without_page`), never the capture's
    attach = cap.pop('attach_to', None)
    if attach is not None:
        sid = attach.strip().lower() if isinstance(attach, str) else ''
        if id_type_of(sid) == 'S':
            cap['attach_to'] = sid
        else:
            print(f'WARNING: bundle {bundle.name} asked to add its files to {attach!r}, which is not '
                  'a source id (one looks like s-0a1b2c3d4e), so it is filed as a new source.',
                  file=sys.stderr)

    assets, missing = _resolve_bundle_assets(bundle, cap)

    # Scrape source: the raw page.html when shipped, else the webpage-role HTML
    # snapshot (single-file snapshots preserve JSON-LD/meta, so they parse), else
    # the first .html/.htm asset. A bundle with none of these is read from its files.
    # These reads get the same OSError -> BundleError treatment as capture.json:
    # a permission-denied/locked file (the browser still writing or holding it,
    # the common Windows case) is this one bundle's problem, not the sweep's.
    page = bundle / 'page.html'
    scrape = page if page.is_file() else _scrape_source_from_assets(assets)
    if scrape is None:
        assets = _add_unlisted_files(bundle, assets)
        _fill_without_page(bundle, cap, assets, missing)
        return cap, None, assets
    if missing:
        # A file listed in capture.json is part of the completed-capture
        # contract; if it's missing (interrupted download, renamed payload) the
        # bundle is malformed: report it and leave it in staging rather than
        # silently filing an incomplete capture.
        raise BundleError(f"declared asset {missing[0]!r} is missing from the bundle")
    return cap, _read_scrape_source(scrape), assets


# What the capture add-on wrote about a shared photo: its title, date and the
# people it is linked to, beside the picture they describe.
_PHOTO_DATA_NAME = 'photo-data.json'


def _is_photo_data(path: Path) -> bool:
    return path.name.lower() == _PHOTO_DATA_NAME


def _is_picture(path: Path) -> bool:
    """A picture or PDF, by its extension or, for one with an odd name, its bytes."""
    return path.suffix.lower() in PHOTO_EXTENSIONS or path.suffix.lower() == '.pdf' or _looks_like_picture(path)


# What a browser calls a file it is still downloading.
_UNFINISHED_SUFFIXES = ('.crdownload', '.part', '.tmp')


def _is_unfinished(name: str) -> bool:
    return name.lower().endswith(_UNFINISHED_SUFFIXES)


def _files_not_taken(bundle: Path, cap: dict, assets: list[tuple[Path, str]]) -> list[str]:
    """Names in a bundle that are not brought in, so he is told: a
    Word file, a saved web page capture.json does not list, a folder, an
    unfinished download. Hidden files are the system's own and not named, and
    neither is a copy of a shared Ancestry photo's page: it lists other members,
    so nothing should suggest adding it by hand."""
    taken = {path.name for path, _role in assets} | {'capture.json'}
    shared = _ANCESTRY_SHARED_PHOTO_RE.search(str(cap.get('url') or ''))
    return sorted(p.name for p in bundle.iterdir() if p.name not in taken and not p.name.startswith('.')
                  and not (shared and p.suffix.lower() in _PAGE_COPY_SUFFIXES))


def _add_unlisted_files(bundle: Path, assets: list[tuple[Path, str]]) -> list[tuple[Path, str]]:
    """`assets` plus the picture, PDF and photo-data.json files in the folder
    that capture.json does not list.

    Only for a bundle with no saved page, where the file is the whole of the
    capture and leaving it behind would file a source with nothing in it. A
    picture or PDF gets no role, so `fha process` reads one from its name
    (`...-back`) as it does for any file with no hint. An unfinished download is
    never taken, listed or not.
    """
    have = {path.name for path, _role in assets}
    out = [(path, role) for path, role in assets if not _is_unfinished(path.name)]
    try:
        found = sorted(p for p in bundle.iterdir() if p.is_file())
    except OSError as e:
        raise BundleError(f'could not list the files in this folder ({e}). Check that the drive is '
                          'connected, then re-run `fha capture --ingest`') from e
    for path in found:
        if path.name in have or path.name.startswith('.') or _is_unfinished(path.name):
            continue
        if _is_photo_data(path):
            out.append((path, 'site-data'))
        elif _is_picture(path):
            out.append((path, ''))
    return out


def _read_photo_data(bundle: Path, assets: list[tuple[Path, str]]) -> dict:
    """`{title, date, people}` from the bundle's photo-data.json, any subset.

    The shape is the add-on's (browser-companion/src/panel.js): `details` is
    what the photo's Details panel showed (`title`, `date`, `linkedTo`) and
    `media.title` the title the page gave the photo. A field of the wrong kind
    is passed over. A file that is not valid JSON is a warning: the photo
    beside it is sound, and is still filed.
    """
    path = next((p for p, _role in assets if _is_photo_data(p)), None)
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except OSError as e:
        raise BundleError(
            f'could not read {path.name} ({e}). Close the program that is using it, then re-run '
            '`fha capture --ingest`') from e
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        print(f'WARNING: {path.name} in {bundle.name} is damaged, so no title, date or people were read '
              'from it. The photo is still brought in; add what is missing to its notes file in the '
              'inbox before you process it.', file=sys.stderr)
        return {}
    details = data.get('details') if isinstance(data.get('details'), dict) else {}
    media = data.get('media') if isinstance(data.get('media'), dict) else {}

    def text(value) -> str:
        return collapse_whitespace(value) if isinstance(value, str) else ''

    linked = details.get('linkedTo')
    people = [text(name) for name in linked] if isinstance(linked, list) else []
    return {'title': text(details.get('title')) or text(media.get('title')),
            'date': text(details.get('date')),
            'people': [name for name in people if name]}


def _fill_without_page(bundle: Path, cap: dict, assets: list[tuple[Path, str]], missing: list[str]) -> None:
    """Fill what capture.json leaves out, for a bundle with no saved page.

    capture.json always wins, field by field. Then photo-data.json gives the
    title, date and people, and the file's own name gives a title when neither
    has one. The people stay what capture.json's are: names for a reviewer to
    match, never accepted. A date photo-data.json words in a way that cannot be
    read is left out with a warning, since a stranger's wording is no reason to
    refuse the photo. Raises BundleError when there is no file to keep, or when
    one is empty: a download that failed would otherwise be filed as the photo.

    `missing` names the files capture.json lists that are not in the folder. A
    photo or PDF that is there is still filed, with a warning and a line in the
    notes, because he may have deleted an empty download or fetched it again
    under another name, and he cannot be asked to edit capture.json.
    """
    evidence = [path for path, _role in assets if not _is_photo_data(path)]
    others = _files_not_taken(bundle, cap, assets)
    if missing and any(map(_is_unfinished, others)):
        waiting = ', '.join(name for name in others if _is_unfinished(name))
        raise BundleError(
            f'capture.json lists {", ".join(missing)}, and a download here has not finished ({waiting}). Wait for it '
            'to finish, or delete it if it was abandoned, then re-run `fha capture --ingest`')
    if missing and not any(_is_picture(path) for path in evidence):
        raise BundleError(
            f'capture.json lists {", ".join(missing)}, which is not in this folder, and there is no other photo '
            'or PDF here' + (f' (only {", ".join(others)})' if others else '') + '. Put the photo or PDF in this '
            'folder (any file name will do), then re-run `fha capture --ingest`')
    if not evidence:
        # An unfinished download may yet finish, so that bundle stays put.
        if assets and not any(map(_is_unfinished, others)) and _ANCESTRY_SHARED_PHOTO_RE.search(str(cap.get('url') or '')):
            return  # _without_shared_photo_page_copy sets this one aside
        raise BundleError(
            'there is nothing here to file: no page.html, no photo and no PDF'
            + (f' (only {", ".join(others)})' if others else '') + '. Put the photo or PDF in this folder, '
            'or rename a saved web page to page.html, then re-run `fha capture --ingest`')
    for path in evidence:
        try:
            empty = path.stat().st_size == 0
        except OSError as e:
            raise BundleError(f'could not read {path.name} ({e}). Close the program that is using it, then '
                              're-run `fha capture --ingest`') from e
        if empty:
            raise BundleError(f'{path.name} is empty (0 bytes), so its download probably failed. Delete it, '
                              'download it again into this folder if you want it, then re-run '
                              '`fha capture --ingest`')
    pictures = [(path, role) for path, role in assets if not _is_photo_data(path) and _is_picture(path)]
    if pictures and all(role == 'back' for _path, role in pictures):
        raise BundleError(
            f'the only picture here is the back of a photo ({", ".join(p.name for p, _r in pictures)}). Put the front '
            'in this folder, then re-run `fha capture --ingest`. If the back is all there is, move the picture out '
            'of this folder, to sit beside it, and it is brought in as a photo of its own. Then copy out any title '
            'or notes you want to keep, and delete this folder')
    if missing:
        names = ', '.join(missing)
        print(f'WARNING: {bundle.name}: capture.json lists {names}, which is not in the folder. The rest is '
              'brought in without it. If you find it after this is filed, add it with `fha process '
              '<a file of that source> --more <the file> ROLE`, where ROLE says what it is, like back.', file=sys.stderr)
        line = f'Listed in this capture but missing when it was brought in: {names}'
        cap['notes'] = '\n\n'.join(t for t in (str(cap.get('notes') or '').rstrip(), line) if t)
    title = str(cap.get('title') or '').strip()
    date = str(cap.get('source_date') or '').strip()
    if not (title and date and cap.get('people')):
        said = _read_photo_data(bundle, assets)
        if not title:
            cap['title'] = said.get('title')
        if not date and said.get('date'):
            cap['source_date'] = normalize_date(said['date'])
            if cap['source_date'] is None:
                print(f'WARNING: {bundle.name}: the date in {_PHOTO_DATA_NAME} ({said["date"]!r}) could not be '
                      'read, so none was set. Add source_date: to its notes file in the inbox before you '
                      'process it, like 1880 or "about 1880".', file=sys.stderr)
        if not cap.get('people') and said.get('people'):
            cap['people'] = said['people']
    main = _main_file_without_page(cap, assets)
    if not str(cap.get('title') or '').strip():
        cap['title'] = _title_from_file_name(main)
        cap['needs_info'] = (_NEEDS_INFO_NO_TITLE if cap.get('source_date') or cap.get('people')
                             else _NEEDS_INFO_BARE)
    if not str(cap.get('source_type') or '').strip():
        # As `fha process` types a bare file: a picture is a photo, all else `other`.
        cap['source_type'] = 'photo' if _is_picture(main) and main.suffix.lower() != '.pdf' else 'other'


# Why an item is marked `needs_info: true` (SPEC §14).
_NEEDS_INFO_BARE = 'filed from a bare file; no title, date or people recorded'
_NEEDS_INFO_NO_TITLE = 'came in without a title, so its file name stands in for one'


def _title_from_file_name(path: Path) -> str:
    return collapse_whitespace(re.sub(r'[-_]+', ' ', path.stem)) or path.stem


def _main_file_without_page(cap: dict, assets: list[tuple[Path, str]]) -> Path:
    """The file a bundle with no saved page is about.

    The one capture.json marks (`is_primary`, or an older capture's `primary`
    role). Otherwise a picture before a PDF, and a PDF before anything else; of
    those, a `front` before the rest and a `back` last; then the shared naming
    rule, so `farm` comes before `farm-back`. Never photo-data.json, which
    `fha process` would take as the main file of a bundle of documents when its
    name sorts first.
    """
    evidence = [(path, role) for path, role in assets if not _is_photo_data(path)]
    marked = _bundle_primary(cap, evidence)
    for path, role in evidence:
        if path.name == marked or (marked is None and role == 'primary'):
            return path
    shown = [(path, role) for path, role in evidence if _is_picture(path)]
    pool = [(path, role) for path, role in shown if path.suffix.lower() != '.pdf'] or shown or evidence
    pool = ([item for item in pool if item[1] == 'front'] or [item for item in pool if item[1] != 'back']
            or pool)
    return select_variation_primary([path for path, _role in pool], lambda p: parse_media_filename(p.stem))


def _read_scrape_source(path: Path) -> str:
    """Read a bundle's HTML scrape source, turning an OSError into BundleError.

    The bytes decode with errors='replace' (a stray byte must not kill a
    capture), but the read itself can fail outright - a locked or permission-
    denied `page.html` while the browser still holds it is the normal Windows
    failure. That must surface as a reported, left-in-place bundle with a plain
    next step, not an OSError traceback that aborts every sibling bundle.
    """
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError as e:
        raise BundleError(
            f"could not read {path.name} ({e}) - close the program that is "
            "using it (or recapture the page), then re-run `fha capture "
            "--ingest`") from e


def _scrape_source_from_assets(assets: list[tuple[Path, str]]) -> Path | None:
    """Pick the HTML asset to parse when a bundle omits the raw page.html.

    Prefers the `webpage`-role asset (the page snapshot); falls back to the first
    `.html`/`.htm` asset. Returns None when no asset is HTML.
    """
    html_exts = ('.html', '.htm', '.xhtml')
    for path, role in assets:
        if role == 'webpage' and path.suffix.lower() in html_exts:
            return path
    for path, _role in assets:
        if path.suffix.lower() in html_exts:
            return path
    return None


def _bundle_file(bundle: Path, named) -> Path | None:
    """Resolve a capture.json-named asset file inside a bundle, if it exists.

    Names are taken as relative to the bundle and confined to it (a `..` or
    absolute path that escapes the bundle is ignored), since a staged bundle's
    asset must live inside the bundle the sweep is reading. `page.html` and
    `capture.json` are never returned as assets - they are the bundle scaffolding.
    """
    if not named:
        return None
    base = Path(str(named)).name
    if base in ('page.html', 'capture.json'):
        return None
    cand = bundle / base
    return cand if cand.is_file() else None


def _resolve_bundle_assets(bundle: Path, cap: dict) -> tuple[list[tuple[Path, str]], list[str]]:
    """Resolve a bundle's assets to an ordered list of `(path, role)` pairs, and
    the names a schema-2 list gives that are not in the folder (`_read_bundle`
    decides what a missing one means).

    Schema 2 (`assets:` list) and schema 1 (`asset_mode`/`asset_file`) both flow
    through here. Order is preserved (record-then-webpage as the panel emits, so
    the record evidence is the natural primary). Roles are normalized to a string;
    an asset with no role becomes the default `record`.
    """
    out: list[tuple[Path, str]] = []
    missing: list[str] = []
    seen: set[str] = set()

    assets = cap.get('assets')
    if isinstance(assets, list):
        for item in assets:
            if not isinstance(item, dict):
                continue
            declared = item.get('file')
            # The scaffolding files are not assets (a producer that lists one is
            # harmlessly ignored, not treated as a missing-asset error).
            if declared and Path(str(declared)).name in ('page.html', 'capture.json'):
                continue
            path = _bundle_file(bundle, declared)
            if path is None:
                if declared and str(declared) not in missing:
                    missing.append(str(declared))
                continue
            if path.name in seen:
                continue
            role = str(item.get('role') or '').strip().lower() or _DEFAULT_ASSET_ROLE
            out.append((path, role))
            seen.add(path.name)
        return out, missing

    # ── schema 1 fallback: the flat asset_mode / asset_file pair ───────────────
    if cap.get('asset_mode') == 'none':
        return [], []
    asset = _bundle_file(bundle, cap.get('asset_file'))
    if asset is None:
        # Fall back to any file named `asset.<ext>` (asset.jpg/.pdf/.html, and
        # multi-extension like asset.tar.gz - `startswith` catches what a
        # `stem == 'asset'` test would miss; a bare extensionless `asset` is
        # skipped since it can't be staged with a suffix).
        for p in sorted(bundle.iterdir()):
            if p.is_file() and p.name.startswith('asset.'):
                asset = p
                break
    return ([(asset, _DEFAULT_ASSET_ROLE)] if asset is not None else []), []


def _bundle_primary(cap: dict, assets: list[tuple[Path, str]]) -> str | None:
    """The file a schema-2 capture marks as the source's main one
    (`assets[].is_primary: true` - the capture companion marks a Find a Grave
    memorial's gravestone, which would otherwise lose to `family-1` by name).
    The first marked file that is really in the bundle; None when none is."""
    listed = cap.get('assets')
    present = {path.name for path, _role in assets}
    if not isinstance(listed, list):
        return None
    for item in listed:
        if isinstance(item, dict) and item.get('is_primary') is True:
            name = Path(str(item.get('file') or '')).name
            if name in present:
                return name
    return None


def _park_ingested(bundle: Path, ingested_dir: Path) -> None:
    """Move a swept bundle into `.ingested/` (never hard-delete)."""
    ingested_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(bundle), str(ingested_dir / bundle.name))


# ── Loose files: a photo or PDF dropped straight into the staging folder ───────

# Every kind of picture the archive shows, and PDF.
_LOOSE_SUFFIXES = (*sorted(PICTURE_SUFFIXES), '.pdf')
# Files Windows and macOS leave in a folder by themselves (a Mac's start with a dot).
_SYSTEM_FILES = frozenset({'thumbs.db', 'ehthumbs.db', 'desktop.ini'})
# The add-on's own record of a batch download, `_{site}-batch-ledger.json`.
_BATCH_LEDGER_RE = re.compile(r'^_.+-batch-ledger.*\.json$', re.I)
# A file changed this recently may still be being copied in: it is looked at
# twice, this far apart, before it is read.
_SETTLE_WINDOW_SECONDS = 10.0
_SETTLE_WAIT_SECONDS = 1.0
# Filing writes a source keyword into a copy, so a filed copy differs a little
# in size from the original.
_KEYWORD_ROOM = 64 * 1024
# How long one sweep may spend reading files of a similar size to compare them.
_COMPARE_BUDGET_SECONDS = 30.0


def _same_place(one: Path, two: Path) -> bool:
    """Whether two paths are one file or folder, however each is spelled or linked."""
    if os.path.normcase(one) == os.path.normcase(two):
        return True
    try:
        return os.path.samefile(one, two)
    except OSError:
        return False


def _where_in_archive(staging: Path, archive_root: Path, fha_config: dict) -> tuple[str, str] | None:
    """How the staging folder overlaps the archive, as (the place, a phrase
    such as "is inside your photo library"), or None when the two are apart.

    Loose files are swept only from a folder that is apart. Elsewhere a file
    lying there may be his only copy, already filed: the sweep would find the
    photo in the archive, call it a duplicate of itself and set it aside.
    """
    words = {'inbox': "your archive's inbox", 'photos': 'your photo library', 'documents': 'your documents folder'}
    places = [(name, words.get(name, f'your {name} folder'), resolve_path(name, fha_config, archive_root).resolve())
              for name in dict.fromkeys([*words, *get_roots(fha_config)])]
    places.append(('archive', 'your archive', archive_root.resolve()))
    staging = staging.resolve()
    for name, called, place in places:
        if _same_place(staging, place):
            return name, f'is {called}'
        if any(_same_place(up, place) for up in staging.parents):
            return name, f'is inside {called}'
    for name, called, place in reversed(places):
        if any(_same_place(up, staging) for up in place.parents):
            return name, f'has {called} inside it'
    return None


def _loose_files(staging: Path) -> list[Path]:
    """Files lying directly in the staging folder, leaving out what is not his:
    the system's own files, the add-on's batch lists and ledgers, and a
    download the browser has not finished (it comes in once it has). Shorter
    names first, so of `farm.jpg` and `farm (1).jpg` the plain name is kept."""
    return sorted(
        (p for p in staging.iterdir()
        if p.is_file() and not p.name.startswith('.') and p.name.lower() not in _SYSTEM_FILES
        and not _is_unfinished(p.name) and not _BATCH_LEDGER_RE.match(p.name)
        and not _BATCH_LIST_RE.match(p.name)),
        key=lambda p: (len(p.stem), p.name.lower()),
    )


def _file_state(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def _still_changing(paths: list[Path]) -> set[Path]:
    """Which of `paths` are still being written: changed in the last few
    seconds, and changed again while watched. One short wait covers them all."""
    recent = {p: state for p in paths if (state := _file_state(p)) is not None
              and abs(time.time() - state[1] / 1e9) < _SETTLE_WINDOW_SECONDS}
    if not recent:
        return set()
    time.sleep(_SETTLE_WAIT_SECONDS)
    return {p for p, state in recent.items() if _file_state(p) != state}


def _why_not_loose(path: Path) -> str | None:
    """Why a loose file cannot be brought in, with what to do, or None when it can."""
    if path.suffix.lower() not in _LOOSE_SUFFIXES:
        kinds = ', '.join(_LOOSE_SUFFIXES)
        return (f'a loose file is brought in only when it is a photo or PDF ({kinds}). To keep this one, put it in '
                "your archive's inbox folder and file it with `fha process`")
    try:
        with open(path, 'rb') as fh:
            head = fh.read(1024)
    except OSError as e:
        return f'it could not be read ({e}). Close the program that is using it, then re-run `fha capture --ingest`'
    if not head:
        return ('it is empty (0 bytes), so its download or copy probably failed. Delete it and save it again, '
                'then re-run `fha capture --ingest`')
    if not (_looks_like_picture(path) or b'%PDF-' in head or head[4:8] == b'ftyp' or head[:4] in (b'II+\0', b'MM\0+')):
        return ('it is not a photo or PDF inside, whatever its name says (a site may have sent an error page '
                'instead). Open it to see, and save the photo again')
    return None


class _HeldFiles:
    """Whether the archive already holds a file, without reading the archive.

    `find` looks at, in order: files already taken in this sweep; the
    documents folder, what waits in the inbox, and the photo folder `fha
    process` files into, where a photo sits before the catalog has seen it;
    the photo library, through the photo catalog; and, for a file that came in
    before, the filed files its source record may list. Sizes come from the
    folder listings, and only a file whose size fits is read. The photo
    library may be large and slow, so outside the filing folder only a photo
    the catalog or a record points to is read there. `notes` says what could
    not be checked.

    `came_before` looks at the originals kept from earlier runs, in
    `inbox/processed/` and `.ingested/`. They show that a file came in once,
    never that the archive still holds it. `before_words` says what is known.

    Three ways a file is the same: the same bytes; the same picture data (JPEG
    and PNG), which a keyword or caption does not change; or a filed PDF that
    is the very same bytes with only exiftool's own update after them
    (`_only_retagged`). A filed PDF another program added to is not the same:
    `before_words` names it.

    What the archive leaves out is not looked at: photos under
    `photos_ignore:`, the documents of a source he set aside, and the
    `_TEMPLATE` files. A file a source record names still counts wherever it
    lies, because he filed it there.
    """

    def __init__(self, archive_root: Path, fha_config: dict, staging: Path):
        self.archive_root = archive_root
        self.fha_config = fha_config
        self.staging = staging
        self._inbox = resolve_path('inbox', fha_config, archive_root)
        self.notes: list[str] = []
        self.taken: list[tuple[int, Path]] = []
        self._listed: list[tuple[int, Path]] | None = None
        self._earlier: list[tuple[int, Path]] | None = None
        self._fingerprints: dict[Path, str | None] = {}
        self._entries: list[tuple[str, set[str]]] | None = None
        self._maybe: dict[Path, tuple[list[str], list[str]]] = {}
        self._library_unsure = True         # until the library is known to hold no photo
        self._documents_unsure = False
        self._spent = 0.0
        self.edited: dict[Path, list[Path]] = {}    # filed PDFs that hold a dropped one, and more
        try:
            patterns = photos_ignore_patterns(fha_config)
        except RuntimeError:
            patterns = []                   # a malformed setting is photoindex's to report
        self._is_ignored = photos_ignore_matcher(patterns)
        self._photos = os.path.join(resolve_path('photos', fha_config, archive_root), '')
        self._set_aside = os.path.normcase(
            resolve_path('documents', fha_config, archive_root) / DOCUMENTS_SET_ASIDE_DIR)
        self._catalog = self._open_catalog()

    def close(self) -> None:
        if self._catalog is not None:
            self._catalog.close()

    def find(self, path: Path, size: int) -> Path | None:
        """The copy already held, or None."""
        match = self._match(path, size, self.taken)
        if match is None:
            if self._listed is None:
                documents = resolve_path('documents', self.fha_config, self.archive_root)
                if not documents.is_dir():
                    self._note(_not_checked('Your documents folder was', documents))
                    self._documents_unsure = True
                self._listed = (self._list(documents)
                                + self._list(self._inbox, skip=self._inbox / INBOX_PROCESSED_DIRNAME)
                                + self._in_filing_folder())
            match = self._match(path, size, self._listed)
        match = match or self._in_catalog(path, size)
        if match is None and (earlier := self.came_before(path, size)) is not None:
            match = self._filed_from(earlier, path, size)
        return match

    def _left_out(self, path: str) -> bool:
        """Whether a file or folder is one the archive does not count as its own."""
        if is_template_file(path) or os.path.normcase(path) == self._set_aside:
            return True
        return os.path.normcase(path).startswith(os.path.normcase(self._photos)) and photo_alias_is_ignored(
            'photos/' + path[len(self._photos):].replace('\\', '/'), self._is_ignored)

    def _in_filing_folder(self) -> list[tuple[int, Path]]:
        """(size, path) of the photos in the folder `fha process` files into."""
        value, _is_set = photo_filing_folder_setting(self.fha_config)
        photos = resolve_path('photos', self.fha_config, self.archive_root)
        if not isinstance(value, str):
            return []                       # process refuses it and says so
        folder = photos / value
        if self._left_out(str(folder)):
            return []
        if _same_place(folder, photos):
            return self._list(folder, deep=False)
        if not folder.resolve().is_relative_to(photos.resolve()):
            return []
        return self._list(folder)

    def _filed_from(self, earlier: Path, path: Path, size: int) -> Path | None:
        """The filed copy of a file that came in before as `earlier`, or None.

        A photo filed with `--dest`, or moved since, may be in a folder the
        catalog has not read. Its source record names it, by the name the
        inbox gave it, so the records' own `files:` lines are looked at for
        that name. The name counts with its number (`scan-003`, not `scan-001`);
        only when no record has that name does one without the number do.
        `before_words` names every file that may be the copy: one of a kind
        whose picture cannot be compared (a TIFF with a keyword added), and one
        that is not there now, such as on a drive that is not plugged in.
        """
        names = {_plain_stem(held.name) for held_size, held in self._earlier or []
                 if held == earlier or (held_size == size and _same_bytes(path, held))}
        loose = names | {_without_number(name) for name in names}
        exact, near = [], []
        for alias, stems in self._filed_entries():
            if names & stems:
                exact.append(alias)
            elif loose & (stems | {_without_number(stem) for stem in stems}):
                near.append(alias)
        for aliases in (exact, near):
            there: list[tuple[int, Path, str]] = []
            gone: list[str] = []
            for alias in aliases:
                other = resolve_path(alias, self.fha_config, self.archive_root)
                try:
                    there.append((other.stat().st_size, other, alias))
                except OSError:
                    if (other.suffix.lower() == '.pdf') == (path.suffix.lower() == '.pdf'):
                        gone.append(alias)
            match = self._match(path, size, [(held_size, other) for held_size, other, _alias in there], limited=False)
            if match is not None:
                self._maybe.pop(path, None)
                return match
            unlike = [] if self._fingerprint(path) is not None or path.suffix.lower() == '.pdf' else [
                alias for held_size, other, alias in there
                if abs(held_size - size) <= _KEYWORD_ROOM and other.suffix.lower() == path.suffix.lower()]
            if (unlike or gone) and path not in self._maybe:
                self._maybe[path] = (unlike, gone)
        return None

    def _filed_entries(self) -> list[tuple[str, set[str]]]:
        """Every file the source records list, with the plain names it goes by."""
        if self._entries is None:
            self._entries = []
            for record in sorted((self.archive_root / 'sources').rglob('*.md')):
                if is_template_file(record):
                    continue
                meta = read_record(record, on_decode_error=lambda _p: None).get('meta') or {}
                files = meta.get('files') if isinstance(meta.get('files'), list) else []
                for entry in files:
                    if isinstance(entry, dict) and entry.get('file'):
                        self._entries.append((str(entry['file']), {
                            _plain_stem(str(entry[key])) for key in ('file', 'original_filename') if entry.get(key)}))
        return self._entries

    def before_words(self, path: Path, earlier: Path | None) -> str:
        """What to say of a file that comes in although it came in before, or
        although a filed PDF begins with it."""
        if path in self.edited:
            others = ', '.join(_rel(other, self.archive_root) for other in self.edited[path])
            return (f'{others} {"holds" if len(self.edited[path]) == 1 else "each hold"} this PDF with something added '
                    'to it later, such as a changed page, so it is '
                    'not the same file and this one comes in too. Look at both before you process this one. If you '
                    'do not need the PDF as it was, delete the new item from the inbox.')
        said = f'It came in once before (the original is kept at {_rel(earlier, self.archive_root)})'
        if path in self._maybe:
            unlike, gone = self._maybe[path]
            told = []
            if unlike:
                told.append((f'{unlike[0]} may be its filed copy: the two' if len(unlike) == 1 else
                             f'one of these may be its filed copy: {", ".join(unlike)}. They')
                            + ' could not be compared, because filing changes this kind of file')
            if gone:
                told.append(f'your source records list {", ".join(gone)}, which may be its filed copy but '
                            + ('is' if len(gone) == 1 else 'are') + ' not there now. If that is on a drive that is '
                            'not plugged in, plug it in')
            return (f'{said}, and {". Also, ".join(told)}. Look there before you process this one, and if it is the '
                    'same, delete the new item from the inbox.')
        if path.suffix.lower() != '.pdf' and self._library_unsure:
            return (f'{said}, and a filed copy may be in your photo library, where not every photo could be checked. '
                    'Run `fha photoindex`, then look for it with `fha find` before you process this one. If it is '
                    'there, delete the new item from the inbox.')
        if self._documents_unsure:
            return (f'{said}, and a filed copy may be where this run could not look (see below), so look there before '
                    'you process this one. If it is there, delete the new item from the inbox.')
        return (f'{said}, but no copy was found in your archive now, so it comes in again. If you did not mean that, '
                'delete the new item from the inbox.')

    def came_before(self, path: Path, size: int) -> Path | None:
        """The original of the same file kept by an earlier run, or None."""
        if self._earlier is None:
            self._earlier = (self._list(self.staging / _INGESTED_DIRNAME, deep=False)
                             + self._list(self._inbox / INBOX_PROCESSED_DIRNAME))
        return self._match(path, size, self._earlier, note_edited=False)

    def _note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def _list(self, folder: Path, *, deep: bool = True, skip: Path | None = None) -> list[tuple[int, Path]]:
        """(size, path) of the photos and PDFs under `folder`, leaving out the folder `skip`."""
        out: list[tuple[int, Path]] = []
        pending = [folder] if folder.is_dir() else []
        while pending:
            here = pending.pop()
            try:
                with os.scandir(here) as entries:
                    for entry in entries:
                        if entry.name.startswith('.') or self._left_out(entry.path):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if deep and Path(entry.path) != skip:
                                pending.append(Path(entry.path))
                        elif os.path.splitext(entry.name)[1].lower() in _LOOSE_SUFFIXES:
                            out.append((entry.stat().st_size, Path(entry.path)))
            except OSError as e:
                self._note(f'{here.as_posix()} could not be read ({e}), so nothing in it was compared.')
                self._documents_unsure = True
        return out

    def _fingerprint(self, path: Path) -> str | None:
        if path not in self._fingerprints:
            self._fingerprints[path] = picture_fingerprint(path)
        return self._fingerprints[path]

    def _match(self, path: Path, size: int, held: list[tuple[int, Path]],
               *, limited: bool = True, note_edited: bool = True) -> Path | None:
        """The one of `held` that is the same file, or None. Reading pictures
        stops after a time, except with `limited` off: the few files a record
        names are always compared."""
        for held_size, other in held:
            if held_size == size and _same_bytes(path, other):
                return other
        if path.suffix.lower() == '.pdf':
            near = [other for held_size, other in held
                    if size < held_size <= size + _KEYWORD_ROOM and other.suffix.lower() == '.pdf']
            for other in near:
                if _same_bytes(path, other, only=size):
                    if _only_retagged(other, size):
                        return other
                    if note_edited and other not in self.edited.setdefault(path, []):
                        self.edited[path].append(other)
            return None
        mine = self._fingerprint(path)
        if mine is None:
            return None
        near = sorted((abs(held_size - size), other) for held_size, other in held
                      if abs(held_size - size) <= _KEYWORD_ROOM and other.suffix.lower() != '.pdf')
        for _gap, other in near:
            if limited and other not in self._fingerprints and self._spent > _COMPARE_BUDGET_SECONDS:
                self._note('Some files of about the same size were not compared, because that was taking too '
                           'long. An exact copy would still have been found.')
                self._documents_unsure = True
                return None
            began = time.monotonic()
            same = self._fingerprint(other) == mine
            if limited:
                self._spent += time.monotonic() - began
            if same:
                return other
        return None

    def _open_catalog(self) -> sqlite3.Connection | None:
        db = self.archive_root / '.cache' / 'photos.sqlite'
        photos = resolve_path('photos', self.fha_config, self.archive_root)
        if not photos.is_dir():
            self._note(_not_checked('Your photo library was', photos))
            return None
        try:
            if db.is_file():
                conn = sqlite3.connect(sqlite_readonly_uri(db), uri=True)
                try:
                    conn.execute('SELECT path, size, fingerprint FROM photos LIMIT 1').fetchone()
                except sqlite3.Error:
                    conn.close()
                    raise
                day = datetime.date.fromtimestamp(db.stat().st_mtime).isoformat()
                self._note(f'Your photo library was checked through its catalog, last updated {day}. A photo added '
                           'or changed since then may have been missed.')
                return conn
            if all(self._left_out(str(p)) for p in photos.iterdir()):
                self._library_unsure = False
                return None
            why = 'there is no photo catalog yet'
        except (OSError, sqlite3.Error) as e:
            why = f'the photo catalog could not be read ({e})'
        self._note(f'Your photo library was not checked for copies, because {why}. Run `fha photoindex` to make one, '
                   'and later sweeps will check it.')
        return None

    def _in_catalog(self, path: Path, size: int) -> Path | None:
        if self._catalog is None:
            return None
        mine = self._fingerprint(path) if path.suffix.lower() != '.pdf' else None
        try:
            rows = self._catalog.execute(
                'SELECT path, fingerprint FROM photos WHERE size = ? OR (fingerprint IS NOT NULL AND fingerprint = ?)',
                (size, mine)).fetchall()
        except sqlite3.Error as e:
            self._note(f'The photo catalog could not be read ({e}), so your photo library was not checked for copies.')
            return None
        for alias, fingerprint in rows:
            # A row may be from before he told the catalog to skip its folder.
            if photo_alias_is_ignored(alias, self._is_ignored) and not any(
                    alias == named for named, _stems in self._filed_entries()):
                continue
            other = resolve_path(alias, self.fha_config, self.archive_root)
            # The photo may have been cropped or replaced since the catalog was made, so it is read now.
            if other.is_file() and (_same_bytes(path, other) or (
                    mine is not None and fingerprint == mine and self._fingerprint(other) == mine)):
                return other
        return None


def _plain_stem(name: str) -> str:
    """A file name as filing words it, without its ending or a source code:
    `Thomas_Hartley-farm.png` and `thomas-hartley-farm.tif` are one. Only
    picks what to compare."""
    stem = re.sub(r'(?i)_s-[0-9a-z]{10}$', '', Path(name.replace('\\', '/')).stem)
    return _slugify(_title_from_file_name(Path(stem + '.x')))


def _without_number(stem: str) -> str:
    """A plain name without the number a name already taken is given (`farm-2`)."""
    return re.sub(r'-\d+$', '', stem)


def _not_checked(what: str, folder: Path) -> str:
    return (f'{what} not checked for copies, because {folder.as_posix()} cannot be found. If it is on a drive that '
            'is not plugged in, plug it in before you process these, and look for a copy there first.')


# What exiftool leaves after a PDF it writes a keyword into: one update, marked
# at both ends, with the size the file had before. Writing again replaces it.
_EXIFTOOL_PDF_UPDATE_RE = re.compile(
    rb'%BeginExifToolUpdate[\r\n]+.*[\r\n]%EndExifToolUpdate (\d+)[\r\n]+startxref[\r\n]+\d+[\r\n]+%%EOF[\r\n]*',
    re.DOTALL)


def _only_retagged(pdf: Path, size: int) -> bool:
    """Whether everything in `pdf` after its first `size` bytes is exiftool's
    own update. Other programs save changed pages and filled-in forms the same
    way, at the end, and then the file as it was is not a spare copy."""
    try:
        with open(pdf, 'rb') as fh:
            fh.seek(size)
            update = _EXIFTOOL_PDF_UPDATE_RE.fullmatch(fh.read(_KEYWORD_ROOM + 1))
    except OSError:
        return False
    return update is not None and int(update.group(1)) == size


def _same_bytes(path: Path, other: Path, *, only: int | None = None) -> bool:
    """Whether two files hold the same bytes; with `only`, whether `other`
    starts with that many of the same bytes. A file that cannot be read is
    never called the same."""
    left = only
    try:
        with open(path, 'rb') as a, open(other, 'rb') as b:
            while left is None or left > 0:
                want = 1 << 20 if left is None else min(1 << 20, left)
                one, two = a.read(want), b.read(want)
                if one != two:
                    return False
                if not one:
                    return only is None
                if left is not None:
                    left -= len(one)
    except OSError:
        return False
    return True


def _free_name(folder: Path, name: str) -> Path:
    """`folder/name`, or `folder/stem-2.ext` and so on when that is taken."""
    path, n = folder / name, 2
    while path.exists():
        path = folder / f'{Path(name).stem}-{n}{Path(name).suffix}'
        n += 1
    return path


def _set_aside(path: Path, folder: Path) -> Path:
    """Move a loose file into `folder` under a free name; its new path.

    Windows will not move a file another program has open: the move then makes
    a copy and fails to remove the original. The copy is taken away again, so
    a failed move changes nothing and the next sweep does not add another.
    """
    folder.mkdir(parents=True, exist_ok=True)
    target = _free_name(folder, path.name)
    try:
        shutil.move(str(path), str(target))
    except OSError:
        if path.exists():
            target.unlink(missing_ok=True)
        raise
    return target


def _ingest_loose_files(archive_root: Path, fha_config: dict, staging: Path, loose: list[Path],
                        *, dry_run: bool) -> dict:
    """Bring each loose photo or PDF into the inbox as an item of its own.

    The file name is its title and `needs_info` marks it as still to be
    described; nothing else is guessed. The original is then parked in
    `.ingested/`. A file the archive already holds is set aside in
    `.not-filed/`, where a later sweep does not see it again. A file that
    cannot be taken is named, with the reason, and stays where it is.

    Returns the tally: `taken`, `duplicate`, `left`, `park_failed`, `changed`
    and one entry per file in `files`.
    """
    tally: dict = {'taken': 0, 'duplicate': 0, 'left': 0, 'park_failed': 0, 'changed': [], 'files': []}
    prefix = '[dry-run] ' if dry_run else ''

    def leave(path: Path, why: str) -> None:
        print(f'WARNING: {path.name} was not brought in: {why}.', file=sys.stderr)
        print(f'         left in place at {path}', file=sys.stderr)
        tally['left'] += 1
        tally['files'].append({'file': path.name, 'status': 'left', 'error': why})

    changing = _still_changing([p for p in loose if p.suffix.lower() in _LOOSE_SUFFIXES])
    held = _HeldFiles(archive_root, fha_config, staging)
    try:
        for path in loose:
            if path in changing:
                leave(path, 'it is still being copied or saved. Re-run `fha capture --ingest` when that has finished')
                continue
            why = _why_not_loose(path)
            if why:
                leave(path, why)
                continue
            try:
                size = path.stat().st_size
                copy = held.find(path, size)
                if copy is not None and _same_place(path, copy):
                    leave(path, f'it is the very file your archive holds at {_rel(copy, archive_root)}, reached '
                                'through a link, so there is nothing to bring in. Leave it where it is')
                    continue
                if copy is not None:
                    shown = _rel(copy, archive_root)
                    # A filed PDF holds every byte of the one dropped, with only a keyword after it.
                    exact = path.suffix.lower() == '.pdf' or _same_bytes(path, copy)
                    aside = _free_name(staging / _NOT_FILED_DIRNAME, path.name)
                    if not dry_run:
                        try:
                            aside = _set_aside(path, aside.parent)
                        except OSError:
                            leave(path, f'the same {"file" if exact else "picture"} is already at {shown}. It could '
                                        'not be set aside, most likely because another program has it open. Close '
                                        'that program, then re-run `fha capture --ingest`')
                            continue
                    print(f'WARNING: {path.name} is a duplicate, so it was not brought in again. The same '
                          + ('file' if exact else 'picture') + f' is already at {shown}. '
                          + ('It would be set aside at ' if dry_run else 'It is set aside at ') + aside.as_posix()
                          + (', and you can delete it there.' if exact else
                             '. Only its caption, its keywords or its rotation can differ, so look at those '
                             'before you delete it.'),
                          file=sys.stderr)
                    tally['duplicate'] += 1
                    tally['files'].append({'file': path.name, 'status': 'duplicate', 'held': shown})
                    continue
                print(f'{prefix}Bringing in loose file {path.name}:')
                earlier = held.came_before(path, size)
                if earlier is not None or path in held.edited:
                    print(f'{prefix}{held.before_words(path, earlier)}')
                result = run_capture(
                    archive_root, fha_config, url=None, title=_title_from_file_name(path),
                    source_type='other' if path.suffix.lower() == '.pdf' else 'photo',
                    source_date=None, asset=path, html=None, needs_info=_NEEDS_INFO_BARE,
                    log_search=False, dry_run=dry_run)
            except Exception as e:  # noqa: BLE001 - one file never stops the others
                leave(path, f'{e}')
                continue
            tally['taken'] += 1
            tally['changed'] += result.changed
            entry = {'file': path.name, 'status': 'dry-run' if dry_run else 'ingested', 'stub': result.data.get('stub')}
            tally['files'].append(entry)
            if dry_run:
                print(f'[dry-run] Would park {path.name} in {_INGESTED_DIRNAME}/')
                held.taken.append((size, path))
                continue
            held.taken.append((size, Path(result.changed[-1])))
            try:
                _set_aside(path, staging / _INGESTED_DIRNAME)
            except OSError:
                entry['status'] = 'ingested-not-parked'
                tally['park_failed'] += 1
                print(f'WARNING: {path.name} is in the inbox, but the original could not be moved to '
                      f'{_INGESTED_DIRNAME}/, most likely because another program has it open. Close that program, '
                      'then re-run `fha capture --ingest`, which will set it aside.', file=sys.stderr)
        if tally['taken']:
            print(f'{prefix}These have only their file name for a title. Add a title, date and people when you '
                  'process them; `fha lint` lists the ones still waiting.')
            for note in held.notes:
                print(f'{prefix}{note}')
    finally:
        held.close()
    return tally


def run_ingest(
    archive_root: Path,
    fha_config: dict,
    *,
    staging_dir: str | None,
    dry_run: bool = False,
) -> Result:
    """Sweep staged capture bundles into the inbox (TOOLING_INGESTION §6).

    Each `<slug>-<timestamp>-<token>/` bundle is fed through `run_capture` wholesale -
    `page.html` as the HTML (none for a photo or PDF saved without its page), the
    asset as `--asset`, the `capture.json` fields as
    explicit overrides - so the stub is byte-identical to the paste-fallback's.
    A photo or PDF lying loose in the staging folder comes in as an item of its
    own (`_ingest_loose_files`).
    On success the bundle is parked in `.ingested/`. The sweep is idempotent
    (a name already parked is skipped) and resilient (a malformed bundle is
    reported and left in place, never aborting its siblings).
    """
    staging = _resolve_staging_dir(staging_dir, fha_config)
    if not staging.is_dir():
        print(f'No staging folder at {staging} - nothing to ingest.')
        print('Capture bundles land there from the browser companion; '
              'point --ingest at a folder or set capture_staging: in fha.yaml.')
        return Result(exit_code=EXIT_CLEAN, data={'status': 'no-staging', 'ingested': 0})

    ingested_dir = staging / _INGESTED_DIRNAME
    bundles = _iter_bundles(staging)
    loose = _loose_files(staging)
    loose_tally: dict = {}
    overlap = _where_in_archive(staging, archive_root, fha_config) if loose else None
    if overlap:
        lying = [p for p in loose if p.suffix.lower() in _LOOSE_SUFFIXES]
        loose = []
        if lying and overlap[0] == 'inbox':
            # Some have the add-on save straight into the inbox, so this is nothing to warn about.
            print(f'{len(lying)} photo(s) or PDF(s) in {staging} left where they are, because that folder '
                  f'{overlap[1]}. File one that is waiting there with `fha process <the file>`.')
        elif lying:
            print(f'WARNING: {len(lying)} photo(s) or PDF(s) lying in {staging} were left alone, because that folder '
                  f'{overlap[1]}, and moving files out of it could take away your only copy. To bring in new photos '
                  'or PDFs, put them in a folder of their own outside the archive and run `fha capture --ingest '
                  '<that folder>`, or name that folder as capture_staging: in fha.yaml.', file=sys.stderr)
            loose_tally = {'left': len(lying)}
    if any(p.suffix.lower() in _LOOSE_SUFFIXES for p in loose) and _same_place(staging, downloads_dir()):
        print('WARNING: your capture folder is the Downloads folder itself, so every photo and PDF lying there '
              'comes in, whatever it is. To keep the two apart, make a folder inside Downloads, such as '
              f'{_DEFAULT_STAGING_NAME}, and name it as capture_staging: in fha.yaml.', file=sys.stderr)
    if not bundles and not loose and not loose_tally:
        print(f'No staged bundles in {staging}.')
        return Result(exit_code=EXIT_CLEAN, data={'status': 'empty', 'ingested': 0})

    changed: list[str] = []
    outcomes: list[dict] = []
    ingested = 0
    skipped = 0
    failed = 0
    park_failed = 0
    not_filed = 0

    for bundle in bundles:
        name = bundle.name
        if (ingested_dir / name).exists():
            print(f'Skipping {name} - already ingested (in {_INGESTED_DIRNAME}/).')
            skipped += 1
            outcomes.append({'bundle': name, 'status': 'skipped'})
            continue
        try:
            cap, html, assets = _read_bundle(bundle)
            assets = _without_shared_photo_page_copy(cap, assets)
        except SharedPhotoWithoutPicture as e:
            # Not malformed, and filed nowhere: set aside beside .ingested/,
            # kept whole, and said this once - a later sweep does not see it.
            aside = staging / _NOT_FILED_DIRNAME / name
            n = 2
            while aside.exists():
                aside = staging / _NOT_FILED_DIRNAME / f'{name}-{n}'
                n += 1
            if not dry_run:
                try:
                    aside.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(bundle), str(aside))
                except OSError as move_error:
                    print(f'WARNING: {e}', file=sys.stderr)
                    print(f'         left in place at {bundle} (it could not be set aside: {move_error})',
                          file=sys.stderr)
                    failed += 1
                    outcomes.append({'bundle': name, 'status': 'shared-photo-without-photo', 'error': str(e)})
                    continue
            kept_at = aside.as_posix()
            kept_words = 'It would be kept in' if dry_run else 'It is kept in'
            print(f'WARNING: {e} {kept_words} {kept_at}; once you\'ve captured the photo again with the '
                  f'updated add-on, you can delete that folder.', file=sys.stderr)
            not_filed += 1
            outcomes.append({'bundle': name, 'status': 'not-filed', 'kept': kept_at, 'error': str(e)})
            continue
        except BundleError as e:
            print(f'WARNING: skipping malformed bundle {name}: {e}', file=sys.stderr)
            print(f'         left in place at {bundle}', file=sys.stderr)
            failed += 1
            outcomes.append({'bundle': name, 'status': 'malformed', 'error': str(e)})
            continue

        # cap fields are already type-normalized by _read_bundle.
        prefix = '[dry-run] ' if dry_run else ''
        print(f'{prefix}Ingesting bundle {name}:')
        try:
            # SPEC §12.1: zero/one asset → a lone-sidecar stub; two-or-more → a
            # bundle FOLDER (the schema-2 "both" case). Both paths re-extract from
            # page.html and apply the same capture.json overrides.
            if len(assets) >= 2:
                result = _ingest_bundle_folder(
                    archive_root, fha_config,
                    url=cap.get('url'),
                    title=cap.get('title'),
                    source_type=cap.get('source_type'),
                    source_date=cap.get('source_date'),
                    html=html,
                    accessed=cap.get('accessed'),
                    notes=cap.get('notes'),
                    people=cap.get('people'),
                    repository=cap.get('repository'),
                    newspaper=cap.get('newspaper'),
                    citation=cap.get('citation'),
                    source_class=cap.get('source_class'),
                    needs_info=cap.get('needs_info'),
                    assets=assets,
                    dry_run=dry_run,
                    primary=(_main_file_without_page(cap, assets).name if html is None
                             else _bundle_primary(cap, assets)),
                    attach_to=cap.get('attach_to'),
                )
            else:
                if cap.get('attach_to'):
                    # Only a bundle folder's notes say where its files go; a
                    # lone file is filed as its own source, and he is told.
                    print(f'WARNING: {name} asked to add its file to {cap["attach_to"]}, but it holds '
                          'only one file, so it is filed as a new source. To add it to that source '
                          'instead, attach it with `fha process <a file of that source> --more <this file> record`.',
                          file=sys.stderr)
                result = run_capture(
                    archive_root, fha_config,
                    url=cap.get('url'),
                    title=cap.get('title'),
                    source_type=cap.get('source_type'),
                    source_date=cap.get('source_date'),
                    asset=assets[0][0] if assets else None,
                    html=html,
                    accessed=cap.get('accessed'),
                    notes=cap.get('notes'),
                    people=cap.get('people'),
                    repository=cap.get('repository'),
                    newspaper=cap.get('newspaper'),
                    citation=cap.get('citation'),
                    source_class=cap.get('source_class'),
                    needs_info=cap.get('needs_info'),
                    dry_run=dry_run,
                )
        except (CaptureError, CaptureWriteError) as e:
            print(f'WARNING: could not ingest {name}: {e}', file=sys.stderr)
            print(f'         left in place at {bundle}', file=sys.stderr)
            failed += 1
            outcomes.append({'bundle': name, 'status': 'failed', 'error': str(e)})
            continue
        except Exception as e:  # noqa: BLE001
            # Resilient-ingest contract: one bundle must never abort the batch.
            # _read_bundle normalizes known fields, but a recipe or an unforeseen
            # input could still raise - report this bundle and keep sweeping
            # rather than crashing out of the loop (and past the CLI guard).
            print(f'WARNING: could not ingest {name}: unexpected error: {e}',
                  file=sys.stderr)
            print(f'         left in place at {bundle}', file=sys.stderr)
            failed += 1
            outcomes.append({'bundle': name, 'status': 'failed', 'error': str(e)})
            continue

        changed.extend(result.changed)
        left = _files_not_taken(bundle, cap, assets)
        if html is not None:
            # Beside a saved page, a data file or a log is no surprise; a photo or PDF is.
            left = [n for n in left
                    if n.lower() != 'page.html' and (bundle / n).is_file() and _is_picture(bundle / n)]
        if left:
            print(f'{prefix}Not brought in: {", ".join(left)}. '
                  + ('Would be kept in ' if dry_run else 'Kept in ')
                  + f'{(ingested_dir / name).as_posix()}, in case you want to add any by hand.')
        if dry_run:
            print(f'[dry-run] Would park {name} in {_INGESTED_DIRNAME}/')
            outcomes.append({'bundle': name, 'status': 'dry-run',
                             'stub': result.data.get('stub')})
            continue
        # The stub is now filed. A failed park does NOT un-file it, so the bundle
        # counts as ingested - but warn, because the un-parked bundle would be
        # re-swept (and duplicated) on the next run until moved by hand.
        parked_ok = True
        try:
            _park_ingested(bundle, ingested_dir)
        except OSError as e:
            parked_ok = False
            park_failed += 1
            print(f'WARNING: filed {name} into the inbox but could not park the '
                  f'bundle in {_INGESTED_DIRNAME}/: {e}', file=sys.stderr)
            print(f'         the stub IS filed - move or delete {bundle} by hand '
                  f'so a re-run does not ingest it again.', file=sys.stderr)
        ingested += 1
        outcomes.append({'bundle': name,
                         'status': 'ingested' if parked_ok else 'ingested-not-parked',
                         'stub': result.data.get('stub')})

    if loose:
        loose_tally = _ingest_loose_files(archive_root, fha_config, staging, loose, dry_run=dry_run)
    changed.extend(loose_tally.get('changed', []))

    verb = 'Would ingest' if dry_run else 'Ingested'
    summary = f'{verb} {len(bundles) - skipped - failed - not_filed} bundle(s)'
    if loose_tally.get('taken'):
        summary += f', {loose_tally["taken"]} loose file(s)'
    if loose_tally.get('duplicate'):
        summary += (f', {loose_tally["duplicate"]} duplicate file(s) '
                    + ('to set' if dry_run else 'set') + f' aside in {_NOT_FILED_DIRNAME}/')
    if loose_tally.get('left'):
        summary += f', {loose_tally["left"]} loose file(s) left in place (see above)'
    if not_filed:
        summary += f', {not_filed} shared photo(s) set aside unfiled in {_NOT_FILED_DIRNAME}/ (see above)'
    if skipped:
        summary += f', skipped {skipped} already-ingested'
    if park_failed:
        summary += f', {park_failed} filed but not parked (bundle left in staging)'
    if failed:
        summary += f', {failed} left in place (see warnings)'
    print(summary + '.')

    needs_a_look = not_filed or loose_tally.get('duplicate') or loose_tally.get('left')
    return Result(
        exit_code=(EXIT_ERRORS if failed or park_failed or loose_tally.get('park_failed')
                   else EXIT_WARNINGS if needs_a_look else EXIT_CLEAN),
        data={'status': 'ok', 'ingested': ingested, 'skipped': skipped,
              'failed': failed, 'park_failed': park_failed, 'not_filed': not_filed, 'bundles': outcomes,
              'loose': loose_tally.get('files', [])},
        changed=changed,
    )


# ── Native-messaging host (TOOLING_INGESTION §5.7) ─────────────────────────────
#
# The browser launches `fha capture --host` on demand (no resident daemon) and
# exchanges length-prefixed JSON over stdin/stdout. One write (file a bundle
# straight into inbox/, reusing run_ingest) and two read-only queries (name
# autocomplete, already-captured check) - everything against the local archive,
# nothing published (§7). The extension's `nativeHost.sendBundle()` already
# speaks this; only this backend was missing.

_NATIVE_HOST_NAME = 'com.plaintext.fha_capture'
_NATIVE_HOST_PROTOCOL = 1
# Cap a frame so a garbled length prefix can't make the host allocate wildly; a
# bundle with a base64 asset or two is a few MB, 64 MiB is comfortable headroom.
_NATIVE_MAX_FRAME = 64 * 1024 * 1024
# Chrome's own limit on one message from the host to the browser.
_NATIVE_ANSWER_MAX = 1024 * 1024


def _read_native_message(stream) -> dict | None:
    """One length-prefixed JSON message from `stream`, or `None` at clean EOF.

    Native-messaging framing: a 4-byte unsigned length in native byte order,
    then that many UTF-8 JSON bytes. A short/oversized/garbled frame raises
    `BundleError` rather than hanging or over-allocating.
    """
    raw_len = stream.read(4)
    if not raw_len:
        return None
    if len(raw_len) < 4:
        raise BundleError('native message length prefix truncated')
    (length,) = struct.unpack('@I', raw_len)
    if length == 0:
        return {}
    if length > _NATIVE_MAX_FRAME:
        raise BundleError(f'native message too large ({length} bytes)')
    payload = stream.read(length)
    if len(payload) < length:
        raise BundleError('native message body truncated')
    return json.loads(payload.decode('utf-8'))


def _write_native_message(stream, obj: dict) -> None:
    """Write `obj` as one length-prefixed JSON native message and flush.

    Chrome drops the connection on an answer over 1 MB, so an answer that big
    is replaced by a plain error the panel can show."""
    data = json.dumps(obj).encode('utf-8')
    if len(data) > _NATIVE_ANSWER_MAX:
        data = json.dumps({'ok': False, 'error': 'the answer is too big to send to the browser '
                           f'({len(data)} bytes; the browser takes at most {_NATIVE_ANSWER_MAX})'}).encode('utf-8')
    stream.write(struct.pack('@I', len(data)))
    stream.write(data)
    stream.flush()


def _safe_member_name(name: str | None, default: str) -> str:
    """A browser-supplied bundle/file name reduced to a single safe path segment."""
    base = os.path.basename((name or '').replace('\\', '/').strip())
    base = re.sub(r'[^A-Za-z0-9._-]', '-', base).strip('.-')
    return base or default


def _host_ingest(archive_root: Path, fha_config: dict, msg: dict) -> dict:
    """Materialize the framed bundle and file it through the normal ingest path.

    The transport is the only new thing: write `page.html` + `capture.json` +
    the base64 assets into a temp staging dir and call `run_ingest` wholesale, so
    the stub is byte-identical to the `--ingest` / paste-fallback path (§6 seam).
    """
    capture_json = msg.get('captureJson')
    if capture_json in (None, ''):
        return {'ok': False, 'error': 'missing captureJson'}
    bundle_name = _safe_member_name(msg.get('bundleName'), f'capture-{_today()}')
    with tempfile.TemporaryDirectory(prefix='fha-host-') as tmp:
        bundle = Path(tmp) / bundle_name
        bundle.mkdir(parents=True)
        page_html = msg.get('pageHtml')
        if page_html is not None:
            (bundle / 'page.html').write_text(page_html, encoding='utf-8')
        text = capture_json if isinstance(capture_json, str) else json.dumps(capture_json)
        (bundle / 'capture.json').write_text(text, encoding='utf-8')
        for asset in (msg.get('assets') or []):
            if not isinstance(asset, dict):
                return {'ok': False, 'error': 'each asset must be an object'}
            fn = _safe_member_name(asset.get('filename'), '')
            if not fn:
                continue
            b64 = asset.get('base64')
            # Strip transport whitespace, then require real data: an absent/blank
            # value must not silently file a zero-byte record image as success.
            stripped = re.sub(r'\s', '', b64) if isinstance(b64, str) else ''
            if not stripped:
                return {'ok': False, 'error': f'asset {fn!r} has no data'}
            try:
                data = base64.b64decode(stripped, validate=True)
            except (ValueError, TypeError):
                return {'ok': False, 'error': f'asset {fn!r} is not valid base64'}
            (bundle / fn).write_bytes(data)
        try:
            result = run_ingest(archive_root, fha_config, staging_dir=str(Path(tmp)))
        except CaptureWriteError as e:
            return {'ok': False, 'error': str(e)}
    for outcome in result.data.get('bundles', []):
        if outcome.get('bundle') == bundle_name:
            if outcome.get('stub'):
                return {'ok': True, 'stub': outcome['stub']}
            return {'ok': False, 'error': outcome.get('error') or 'bundle could not be filed'}
    return {'ok': False, 'error': 'capture was not filed'}


# ── The two lookups the panel asks while the human works ─────────────────────
#
# checkUrl runs on every record page he opens ("have I saved this already?") and
# suggestNames on every keystroke in a name box. Both used to read and parse
# every record in the archive for every question - about eight seconds a page
# on a 3,000-source archive. Chrome's `sendNativeMessage` starts a brand-new
# host process for EACH message, so nothing kept in memory survives from one
# question to the next; what each record says is remembered on disk instead,
# in `_RecordFacts`.

# Bump when the cache file's own layout changes. Changes to how a record is READ
# need no bump: `_reader_fingerprint` covers those.
_RECORD_FACTS_VERSION = 1
# A file must sit unchanged this long before what it says is cached. A second
# save inside the window could land in the same mtime tick with the same size
# and look untouched (FAT/exFAT drives keep mtimes to 2 s); not caching a
# just-saved file is git's "racily clean" rule, and costs one extra re-read.
_RECORD_FACTS_SETTLE_SECONDS = 2.0


@functools.lru_cache(maxsize=1)
def _reader_fingerprint() -> str | None:
    """A stamp of the code that turns a record file into facts, or None.

    The cache holds what each file said *as this code read it*. If an
    `fha update-tools` teaches the reader something new - a record saved with
    a byte-order mark that used to read as having no links, a YAML quirk the
    parser now accepts - every cached answer from the old reader is suspect,
    and a stale "not saved" is exactly the answer this cache must never give.
    So the stamp covers all of it: this file (the extractors) and `_lib.py`
    (`read_record`, `safe_load_yaml`, `_coerce_yaml`, `FRONT_RE`) by content
    hash, plus the PyYAML version and whether its C loader is in use. Any
    tools update therefore throws the cache away once. Hashing the two files
    costs about a millisecond per host start. None (a file that will not
    read) turns the cache off for this process: every record is read.
    """
    h = hashlib.sha256()
    try:
        for f in (Path(__file__), Path(__file__).with_name('_lib.py')):
            h.update(f.read_bytes())
    except OSError:
        return None
    h.update(f"yaml {getattr(yaml, '__version__', '?')} "
             f"c={bool(getattr(yaml, 'CSafeLoader', None))}".encode())
    return h.hexdigest()


class _RecordFacts:
    """A disposable `.cache/` file remembering what each record file said.

    One entry per record path: `[mtime_ns, size, facts]`. An entry is used
    only while the file on disk still has exactly that size and modification
    time, so an edit, a new capture or a restored backup is read afresh on the
    very next lookup; a file that is gone is never walked, so its entry is
    never consulted. Only a clean read is remembered - a file that would not
    open (locked mid-save), would not decode or has a YAML error is read again
    every time - and only when what it said survives a round trip through
    JSON unchanged. Everything else is read exactly as the lookups always read
    it, which is why the answers cannot drift from the old full scan: the
    cache can only skip a read whose result it already holds.

    The file is thrown away whenever the code that reads records changes
    (`_reader_fingerprint`), so a tools update never answers from facts an
    older reader produced.

    Not the index (`.cache/index.sqlite`): it does not store a source's
    external links or an alias's own spelling, never holds the inbox, and is
    only as fresh as the last `fha index` - while a page saved a minute ago
    must already read as saved, and a name typed into a person file a minute
    ago must already be offered.
    """

    def __init__(self, archive_root: Path, filename: str) -> None:
        self.path = Path(archive_root) / '.cache' / filename
        self.reader = _reader_fingerprint()
        self.entries = self._load()
        self.loaded = dict(self.entries)
        self.walked: set[str] = set()
        self.settled_before = time.time() - _RECORD_FACTS_SETTLE_SECONDS

    def _load(self) -> dict:
        """The stored entries, or `{}` - missing, corrupt, another version or
        written by other reading code all just mean every file is read once more."""
        if self.reader is None:
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        if (not isinstance(raw, dict) or raw.get('version') != _RECORD_FACTS_VERSION
                or raw.get('reader') != self.reader):
            return {}
        files = raw.get('files')
        return files if isinstance(files, dict) else {}

    def facts(self, md: Path, extract, valid):
        """What `md` says, from the cache when it is unchanged, else `extract(md)`.

        `extract` returns `(facts, cacheable)`; it is the lookup's own reading
        of one file, and whatever it raises reaches the caller as before.
        `valid(facts)` vets a cached value's shape, so a cache file damaged by
        hand costs a re-read, never a crash or a wrong answer.
        """
        key = os.path.abspath(md)
        self.walked.add(key)
        try:
            st = md.stat()      # stat BEFORE reading: a save landing in between
        except OSError:         # reads as changed next time, never as cached
            st = None
        entry = self.entries.get(key)
        if (st is not None and isinstance(entry, list) and len(entry) == 3
                and entry[0] == st.st_mtime_ns and entry[1] == st.st_size
                and valid(entry[2])):
            return entry[2]
        self.entries.pop(key, None)
        facts, cacheable = extract(md)
        if cacheable and st is not None and st.st_mtime < self.settled_before:
            try:
                same = json.loads(json.dumps(facts)) == facts
            except (TypeError, ValueError):
                same = False
            if same:
                self.entries[key] = [st.st_mtime_ns, st.st_size, facts]
        return facts

    def save(self, *, walked_everything: bool) -> None:
        """Write the cache back when it changed; a failure is ignored on purpose.

        `walked_everything` drops entries for files the walk no longer found
        (deleted or moved records), which only a complete walk can know. The
        cache only buys speed: a read-only `.cache/`, or two host processes
        racing to replace the file, costs the next lookup a re-read, never a
        wrong answer, so there is nothing worth telling the human about.
        """
        if walked_everything:
            self.entries = {k: v for k, v in self.entries.items() if k in self.walked}
        if self.reader is None or self.entries == self.loaded:
            return
        payload = json.dumps({'version': _RECORD_FACTS_VERSION, 'reader': self.reader,
                              'files': self.entries})
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text_exact_atomic(self.path, payload)
        except OSError:
            pass


def _person_name_facts(md: Path) -> tuple[list[str], bool]:
    """The names one person file offers: its `name`, then each non-id alias."""
    try:
        rec = read_record(md)
    except Exception:                            # noqa: BLE001 - skip a bad file
        return [], False
    meta = rec.get('meta') or {}
    candidates = [str(meta['name'])] if meta.get('name') else []
    for alias in (meta.get('aliases') or []):
        alias = str(alias)
        if not re.match(r'^[PSLC]-[A-Za-z0-9]+$', alias):  # skip id aliases
            candidates.append(alias)
    return candidates, not rec.get('parse_errors')


def _is_name_facts(facts) -> bool:
    return isinstance(facts, list) and all(isinstance(n, str) for n in facts)


def _host_suggest_names(archive_root: Path, fha_config: dict, q: str | None, limit: int) -> dict:
    """Archive person names + aliases matching `q` (suggestion-only).

    Walks every person file, but parses only the ones that changed since the
    last keystroke (`_RecordFacts`), so typing a name costs a folder walk per
    letter rather than a parse of the whole people/ tree.
    """
    query = (q or '').strip().lower()
    people_dir = resolve_path('people', fha_config, archive_root)
    names: list[str] = []
    seen: set[str] = set()
    if people_dir.is_dir():
        cache = _RecordFacts(archive_root, 'capture_names.json')
        for md in sorted(people_dir.rglob('*.md')):
            if md.name.startswith('_'):                  # templates
                continue
            for name in cache.facts(md, _person_name_facts, _is_name_facts):
                key = name.lower()
                if key in seen or (query and query not in key):
                    continue
                seen.add(key)
                names.append(name)
        cache.save(walked_everything=True)
    names.sort(key=lambda n: (not n.lower().startswith(query), n.lower()))
    return {'ok': True, 'names': names[:max(0, limit)]}


# Query params that carry the durable record identity (not per-visit chrome) and
# so must survive normalization. Newspapers.com clippings share one image path
# and differ only by `clipping_id`, so dropping the whole query would conflate
# two distinct clips.
_DURABLE_QUERY_KEYS = ('clipping_id',)


def _normalize_source_url(url: str | None) -> str:
    """`host+path(+durable id)` for dup checks: www- and trailing-slash-stripped,
    per-visit query dropped but a durable record id kept.

    Ancestry/FamilySearch URLs carry throwaway params (`_phsrc`, `pId`, …) that
    change each visit; the stable record id usually lives in the path. But a
    Newspapers.com clip's identity is the `clipping_id` query param, so that one
    is preserved - otherwise two clippings off the same image page collapse to
    one and a valid new capture is wrongly reported already-captured.
    """
    p = urlparse(url or '')
    host = (p.netloc or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    if not host:
        return ''
    path = (p.path or '').rstrip('/')
    qs = parse_qs(p.query)
    ids = [f'{k}={qs[k][0]}' for k in _DURABLE_QUERY_KEYS if qs.get(k)]
    return f'{host}{path}' + ('?' + '&'.join(sorted(ids)) if ids else '')


def _source_link_facts(md: Path) -> tuple[dict | None, bool]:
    """The page URLs one record says it came from, plus the S-id and date
    checkUrl reports back - read exactly as the full scan read them."""
    try:
        rec = read_record(md)
    except Exception:                            # noqa: BLE001
        return None, False
    meta = rec.get('meta') or {}
    hrefs = [link.get('url') if isinstance(link, dict) else link
             for link in (meta.get('external_links') or [])]
    facts = {'hrefs': hrefs, 'source': meta.get('id'),
             'date': meta.get('source_date') or meta.get('created')}
    return facts, not rec.get('parse_errors')


def _is_link_facts(facts) -> bool:
    return (isinstance(facts, dict) and isinstance(facts.get('hrefs'), list)
            and 'source' in facts and 'date' in facts)


def _host_check_url(archive_root: Path, fha_config: dict, url: str | None) -> dict:
    """Whether a source URL is already captured (by normalized host+path).

    Scans the *configured* sources/inbox roots (an archive may map either outside
    the tree via fha.yaml), so a URL already staged in a relocated inbox is found.
    The records are walked in the same order as ever, so the answer - and the
    source it names when two records share a page - is unchanged; only a record
    edited since the last check is parsed (`_RecordFacts`). The stored URLs are
    normalized here at lookup time, never in the cache, so a change to
    `_normalize_source_url` takes effect without a stale cache in the way.
    """
    target = _normalize_source_url(url)
    if not target:
        return {'ok': True, 'known': False}
    cache = _RecordFacts(archive_root, 'capture_links.json')
    walked_everything = False
    try:
        for sub in ('sources', 'inbox'):
            root = resolve_path(sub, fha_config, archive_root)
            if not root.is_dir():
                continue
            for md in sorted(root.rglob('*.md')):
                if is_template_file(md):
                    continue
                facts = cache.facts(md, _source_link_facts, _is_link_facts)
                if facts is None:
                    continue
                for href in facts['hrefs']:
                    if href and _normalize_source_url(href) == target:
                        return {'ok': True, 'known': True,
                                'source': facts['source'], 'date': facts['date']}
        walked_everything = True
    finally:
        cache.save(walked_everything=walked_everything)
    return {'ok': True, 'known': False}


# ── Record lists for the add-on's batch downloads ────────────────────────────
#
# The owner (or an agent working for him) can queue many records at once by
# writing their addresses into `batch-add*.txt` / `batch-add*.json` at the top
# of the capture staging folder, instead of pressing a button for every person.
# The add-on's batch downloads (switched off unless he turned them on in his
# browser) asks the host for those files, queues what it understands, and then
# asks the host to write back only the lines it could not understand. The
# parsing and the queueing live in the add-on (browser-companion/src/lib/
# capture-batch.js); the host only reads and rewrites the files, because an
# extension cannot read a folder by itself.
#
# A rewrite happens only when the file is byte-for-byte as it was read (its
# sha256 `stamp`): an agent that appended lines meanwhile keeps them, and the
# next check reads them. The new text goes to a temp file in the same folder
# and replaces the list in one step, so a list is never left half-written.
# `--ingest` sweeps sub-folders only, so these files never reach the inbox.

_BATCH_LIST_RE = re.compile(r'^batch-add.*\.(txt|json)$', re.I)
# Chrome refuses a host answer over 1 MB, so one list, and the whole answer
# of one check, stay under this many bytes of the JSON actually sent.
_BATCH_LIST_ANSWER_CAP = 900_000
_BATCH_LIST_MAX_FILES = 50
_BATCH_LIST_TOO_BIG = 'too big to read at once: split it into smaller files'
_BATCH_LIST_NEXT_CHECK = 'more lists than one check reads; it is read at the next check'


def _batch_list_name_ok(name) -> bool:
    """The one rule for a list's name, shared by the listing and the rewrite
    so a list that is read can always be written back: a plain file name (no
    folder, drive or NUL) that starts with batch-add and ends in .txt/.json.
    Spaces, brackets and accents are fine (`batch-add (1).txt`)."""
    return (isinstance(name, str) and bool(_BATCH_LIST_RE.fullmatch(name))
            and not any(c in name for c in '/\\:\0') and Path(name).name == name)


def _batch_list_stamp(data: bytes) -> str:
    """The fingerprint a rewrite is checked against: the bytes, not the mtime,
    because two quick writes can share an mtime on a coarse filesystem."""
    return hashlib.sha256(data).hexdigest()


def _decode_batch_list(data: bytes) -> tuple[str, str | None]:
    """A list's text, read exactly, line by line: each line as UTF-8, and
    only a line that is not UTF-8 as Windows text (cp1252, what Notepad and
    PowerShell 5.1's Add-Content write), else Latin-1, which reads any byte.
    Line by line because an agent appending Windows text to a UTF-8 list must
    not garble the lines already there. Never a replacement character: a
    rewrite would write it into his file. Answers (text, None when all UTF-8,
    else 'cp1252', 'latin-1' or 'mixed')."""
    if data.startswith(b'\xef\xbb\xbf'):
        data = data[3:]
    parts: list[str] = []
    seen: set[str] = set()
    for line in data.splitlines(keepends=True):
        if line.isascii():  # the same in every one of them
            parts.append(line.decode('ascii'))
            continue
        for enc in ('utf-8', 'cp1252', 'latin-1'):
            try:
                parts.append(line.decode(enc))
            except UnicodeDecodeError:
                continue
            seen.add(enc)
            break
    if seen <= {'utf-8'}:
        return ''.join(parts), None
    other = seen - {'utf-8'}
    if 'utf-8' in seen or len(other) > 1:
        return ''.join(parts), 'mixed'
    return ''.join(parts), other.pop()


def _host_batch_lists(fha_config: dict, known=None) -> dict:
    """The record lists waiting at the top of the staging folder.

    Answers `{ok, folder, files: [{name, text, stamp, encoding?}], skipped:
    [{name, reason}]}`. A list is read whole or not at all: one too big for a
    single answer, one that cannot be read, and the lists past the answer's
    cap are named in `skipped` with the reason, never cut or dropped.

    `known` holds the stamps of lists the panel has already been through
    and left as they were (his notes, lines not understood): nothing in them
    can be queued until they change, which changes their stamp. They are
    left out without counting against the caps, so lists kept in the folder
    never crowd out a new one ("read at the next check" stays true)."""
    staging = _resolve_staging_dir(None, fha_config)
    out: dict = {'ok': True, 'folder': str(staging), 'files': [], 'skipped': []}
    if not staging.is_dir():
        return out
    settled = {s for s in (known or []) if isinstance(s, str)} if isinstance(known, list) else set()
    used = len(json.dumps(out))
    for path in sorted(staging.iterdir(), key=lambda p: p.name.lower()):
        if not _batch_list_name_ok(path.name) or path.is_symlink() or not path.is_file():
            continue
        skip = lambda reason: out['skipped'].append({'name': path.name, 'reason': reason})  # noqa: E731
        try:
            if path.stat().st_size > _BATCH_LIST_ANSWER_CAP:
                skip(_BATCH_LIST_TOO_BIG)
                continue
            data = path.read_bytes()
        except OSError as e:
            skip(f'could not be read ({e.strerror or e})')
            continue
        stamp = _batch_list_stamp(data)
        if stamp in settled:
            continue
        if len(out['files']) >= _BATCH_LIST_MAX_FILES:
            skip(_BATCH_LIST_NEXT_CHECK)
            continue
        text, encoding = _decode_batch_list(data)
        entry = {'name': path.name, 'text': text, 'stamp': stamp}
        if encoding:
            entry['encoding'] = encoding
        # Measured as _write_native_message sends it (JSON, non-ASCII escaped).
        size = len(json.dumps(entry)) + 2
        if size > _BATCH_LIST_ANSWER_CAP:
            skip(_BATCH_LIST_TOO_BIG)
            continue
        if used + size + 200 > _BATCH_LIST_ANSWER_CAP:
            skip(_BATCH_LIST_NEXT_CHECK)
            continue
        used += size
        out['files'].append(entry)
    return out


def _host_batch_list_rewrite(fha_config: dict, msg: dict) -> dict:
    """Write back what is left of one list, or remove it when nothing is left.

    `msg`: `{name, stamp, text}`; `text` null or blank removes the file. Only
    a `batch-add*` list at the top of the staging folder is touched, and only
    while it still has the bytes it had when it was read (`stamp`): otherwise
    the answer is `{ok: True, changed: True}` and the file is left as it is."""
    name = msg.get('name')
    if not _batch_list_name_ok(name):
        return {'ok': False, 'error': f'not a record list name: {name!r}'}
    staging = _resolve_staging_dir(None, fha_config)
    path = staging / name
    text = msg.get('text')
    if text is not None and not isinstance(text, str):
        return {'ok': False, 'error': 'text must be a string or null'}

    def still_as_read() -> bool | None:
        try:
            return _batch_list_stamp(path.read_bytes()) == msg.get('stamp')
        except FileNotFoundError:
            return None

    try:
        same = still_as_read()
        if same is None:
            return {'ok': True, 'gone': True}
        if not same:
            return {'ok': True, 'changed': True}
        if text is None or not text.strip():
            path.unlink()
            return {'ok': True, 'removed': True}
        # A replacement character the list did not hold would be a letter
        # lost in reading; one he already had in it is his.
        replacement = chr(0xFFFD)
        if text.count(replacement) > _decode_batch_list(path.read_bytes())[0].count(replacement):
            return {'ok': False, 'error': f'the text for {name} holds a character that could not be read; it is left as it was'}
        fd, tmp = tempfile.mkstemp(prefix='.batch-add-', suffix='.tmp', dir=str(staging))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='') as fh:
                fh.write(text)
            # Checked again just before the swap: the window in which an
            # append could still be lost is the replace call alone.
            if not still_as_read():
                return {'ok': True, 'changed': True}
            os.replace(tmp, path)
            tmp = None
        finally:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        # The stamp of what is now in the file, so the panel can leave it out
        # of later checks until he changes it (_host_batch_lists `known`).
        return {'ok': True, 'written': True, 'stamp': _batch_list_stamp(text.encode('utf-8'))}
    except OSError as e:
        return {'ok': False, 'error': f'could not rewrite {name} ({e.strerror or e}); it is left as it was'}


def _host_dispatch(archive_root: Path, fha_config: dict, msg: dict) -> dict:
    """Route one native-messaging request to its handler (unknown → clean error)."""
    action = (msg.get('action') or msg.get('type') or '').strip()
    if action == 'ping':
        return {'ok': True, 'v': _NATIVE_HOST_PROTOCOL}
    if action in ('ingest', 'file'):
        return _host_ingest(archive_root, fha_config, msg)
    if action == 'suggestNames':
        try:
            limit = int(msg.get('limit') or 8)
        except (TypeError, ValueError):
            limit = 8
        return _host_suggest_names(archive_root, fha_config, msg.get('q'), limit)
    if action == 'checkUrl':
        return _host_check_url(archive_root, fha_config, msg.get('url'))
    if action == 'batchLists':
        return _host_batch_lists(fha_config, msg.get('known'))
    if action == 'batchListRewrite':
        return _host_batch_list_rewrite(fha_config, msg)
    return {'ok': False, 'error': f'unsupported action: {action!r}'}


def run_host(archive_root: Path, fha_config: dict, *, stdin=None, stdout=None) -> int:
    """Serve native-messaging requests until EOF (one read, one query, no daemon)."""
    stdin = stdin if stdin is not None else sys.stdin.buffer
    stdout = stdout if stdout is not None else sys.stdout.buffer
    while True:
        try:
            msg = _read_native_message(stdin)
        except (BundleError, ValueError, json.JSONDecodeError) as e:
            try:
                _write_native_message(stdout, {'ok': False, 'error': str(e)})
            except OSError:  # browser already closed the pipe
                return EXIT_CLEAN
            return EXIT_ERRORS
        if msg is None:
            return EXIT_CLEAN
        try:
            # Native-messaging stdout must carry ONLY framed messages, but a
            # handler (run_ingest) prints progress lines. `stdout` above is the
            # real binary channel, captured before this redirect, so routing any
            # stray stdout to stderr keeps the protocol uncorrupted.
            with contextlib.redirect_stdout(sys.stderr):
                resp = _host_dispatch(archive_root, fha_config, msg)
        except Exception as e:  # noqa: BLE001 - a single request must never crash the host
            resp = {'ok': False, 'error': f'unexpected error: {e}'}
        try:
            _write_native_message(stdout, resp)
        except OSError:  # browser closed stdout - exit quietly, not with a traceback
            return EXIT_CLEAN


def _install_host(archive_root: Path, *, extension_id: str | None,
                  manifest_dir: str | None, dry_run: bool = False,
                  browser: str = 'chrome') -> int:
    """Write the native-messaging manifest (+ launcher) registering this CLI.

    `manifest_dir` overrides the per-OS native-messaging location (used by tests
    and for a non-default browser profile); `browser` ('chrome' | 'edge') picks
    the default location and registry key otherwise. The launcher is a tiny
    wrapper that invokes this interpreter on `tools/fha.py` with `capture --host
    --root <archive>`. `dry_run` previews the paths without writing anything.
    """
    # Chrome/Edge require the manifest `path` (and so the manifest dir) to be
    # ABSOLUTE on every OS; a relative --host-manifest-dir would otherwise write
    # a host the browser can't launch.
    target_dir = (Path(manifest_dir).expanduser().resolve()
                  if manifest_dir else _native_manifest_dir(browser))

    # The CLI is run as `tools/fha.py` (there is no bare `fha` executable in the
    # repo/installed layout); point the launcher at the real entrypoint.
    fha_entry = Path(__file__).resolve().parent / 'fha.py'
    archive_root = Path(archive_root).expanduser().resolve()
    ext = '.bat' if os.name == 'nt' else '.sh'
    launcher = target_dir / f'fha-capture-host{ext}'
    manifest_path = target_dir / f'{_NATIVE_HOST_NAME}.json'

    origin = f'chrome-extension://{extension_id}/' if extension_id else \
        'chrome-extension://REPLACE_WITH_EXTENSION_ID/'
    manifest = {
        'name': _NATIVE_HOST_NAME,
        'description': 'Plaintext Family History capture host',
        'path': str(launcher),
        'type': 'stdio',
        'allowed_origins': [origin],
    }

    if dry_run:
        print(f'[dry-run] would write native-messaging manifest → {manifest_path}')
        print(f'[dry-run] would write launcher → {launcher}')
        return EXIT_CLEAN

    target_dir.mkdir(parents=True, exist_ok=True)
    # The browser appends args when it launches the host (the calling extension's
    # origin on every platform, plus `--parent-window=<HWND>` on Windows). The
    # host reads only stdin/stdout, so the launcher must NOT forward them - the
    # CLI parses strictly and an unrecognized positional would abort host startup.
    if os.name == 'nt':
        launcher.write_text(
            f'@echo off\r\n"{sys.executable}" "{fha_entry}" capture --host '
            f'--root "{archive_root}"\r\n', encoding='utf-8')
    else:
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{fha_entry}" capture --host '
            f'--root "{archive_root}"\n', encoding='utf-8')
        os.chmod(launcher, 0o755)

    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'Wrote native-messaging manifest → {manifest_path}')
    print(f'Launcher → {launcher}')
    if os.name == 'nt':
        # Chrome/Edge discover Windows hosts via the registry, not a directory
        # scan, so the manifest alone is not enough - point the user at the key
        # for the chosen browser.
        reg_vendor = 'Microsoft\\Edge' if browser == 'edge' else 'Google\\Chrome'
        print('NOTE: on Windows the browser finds the host through the registry. '
              'Register it with:\n'
              f'  REG ADD "HKCU\\Software\\{reg_vendor}\\NativeMessagingHosts\\'
              f'{_NATIVE_HOST_NAME}" /ve /t REG_SZ /d "{manifest_path}" /f')
    if not extension_id:
        print('NOTE: edit "allowed_origins" to your extension id '
              '(chrome://extensions → the companion → ID), or re-run with '
              '--extension-id.')
    return EXIT_CLEAN


def _native_manifest_dir(browser: str = 'chrome') -> Path:
    """The per-OS native-messaging hosts directory for `browser` (chrome|edge)."""
    home = Path.home()
    if browser == 'edge':
        if os.name == 'nt':
            return Path(os.environ.get('LOCALAPPDATA', home)) / 'Microsoft' / \
                'Edge' / 'User Data' / 'NativeMessagingHosts'
        if sys.platform == 'darwin':
            return home / 'Library' / 'Application Support' / 'Microsoft Edge' / \
                'NativeMessagingHosts'
        return home / '.config' / 'microsoft-edge' / 'NativeMessagingHosts'
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', home)) / 'Google' / 'Chrome' / \
            'User Data' / 'NativeMessagingHosts'
    if sys.platform == 'darwin':
        return home / 'Library' / 'Application Support' / 'Google' / 'Chrome' / \
            'NativeMessagingHosts'
    return home / '.config' / 'google-chrome' / 'NativeMessagingHosts'


# ── CLI ───────────────────────────────────────────────────────────────────────

# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Clip an open web-record page into your inbox to process later.

  fha capture --url URL              Capture a page (HTML piped on stdin)
  fha capture --asset saved.html     Capture from a saved page file
  fha capture --path PATH            Register a file that must never move
  fha capture --ingest               Sweep staged capture bundles into the inbox

Writes a stub in inbox/, never a finished source; a later `fha process` turns it
into a real record. It reads only the page you already have and never logs in.
--path is different: it never reads anything, it just remembers where a file
(often a photo) already lives, so it enters the queue without being moved."""


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'capture',
        help='Capture an open web record page into an inbox source stub',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    p.set_defaults(func=_run_capture)


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('--root', metavar='PATH', help='Archive root')
    p.add_argument('--url', metavar='URL', help='Source page URL (the record being captured)')
    p.add_argument('--title', metavar='TITLE', help='Override the captured title')
    p.add_argument('--type', metavar='TYPE', dest='source_type',
                   help='Override the inferred source_type (controlled vocabulary)')
    p.add_argument('--date', metavar='DATE', dest='source_date',
                   help="Override the source's own date, e.g. 1880 or 'about 1880'")
    p.add_argument('--asset', metavar='FILE',
                   help='Asset to stage alongside the stub (an image, or the saved page HTML)')
    p.add_argument('--path', metavar='PATH',
                   help='Register a file that must stay exactly where it is (a photo '
                        'library is never reorganized). Writes a pointer stub only; '
                        'never moves, renames, or reads the file itself')
    p.add_argument('--note', metavar='TEXT',
                   help='A note to record with --path (goes in the stub body)')
    p.add_argument('--ingest', nargs='?', const=True, default=False, metavar='DIR',
                   help='Sweep staged capture bundles from DIR (default: the '
                        'capture_staging folder or fha-inbox in your Downloads folder) into the inbox')
    p.add_argument('--host', action='store_true',
                   help='Run as the browser native-messaging host (stdin/stdout '
                        'framed JSON); launched by the companion, not by hand')
    p.add_argument('--install-host', action='store_true',
                   help='Register the native-messaging host manifest for the browser')
    p.add_argument('--extension-id', metavar='ID',
                   help='Companion extension id for --install-host allowed_origins')
    p.add_argument('--host-manifest-dir', metavar='DIR',
                   help='Override where --install-host writes the manifest (default: '
                        "the browser's native-messaging hosts dir)")
    p.add_argument('--browser', choices=('chrome', 'edge'), default='chrome',
                   help='Target browser for --install-host paths/registry (default: chrome)')
    p.add_argument('--dry-run', action='store_true', help='Preview without writing')


# Each capture mode owns a set of flags. Mode precedence (highest first):
# --install-host, --host, --ingest, --path, then the default page capture.
# Mixing flags from two modes is almost always a copy-paste mistake (a stray
# --url left on an --ingest command line); the old code silently ran the
# winning mode and dropped the loser's flags without a word. Refuse the
# combination up front instead, naming both sides so the fix is obvious.
# --browser (defaulted, only read by --install-host) and --dry-run
# (cross-mode; --host keeps its own refusal) are deliberately not mode-owned
# here.
_CAPTURE_MODE_NOUN = {
    'install-host': 'the host installer',
    'host': 'the native-messaging host',
    'ingest': 'the staging sweep',
    'path': 'registering a file that must never move',
    'page capture': 'a page capture',
}

# (attr, display flag, owning mode) in a stable reporting order. `mode` names
# the noun used in the conflict message; a flag legitimately shared by more
# than one mode (only --title so far: it labels both a captured page and a
# --path pointer stub) is widened via _SHARED_FLAG_MODES below rather than
# duplicated here, so its message wording stays exactly what it was before
# --path existed whenever the OTHER mode (page capture) is the one refusing.
_CAPTURE_FLAG_MODES = [
    ('install_host', '--install-host', 'install-host'),
    ('extension_id', '--extension-id', 'install-host'),
    ('host_manifest_dir', '--host-manifest-dir', 'install-host'),
    ('host', '--host', 'host'),
    ('ingest', '--ingest', 'ingest'),
    ('path', '--path', 'path'),
    ('note', '--note', 'path'),
    ('url', '--url', 'page capture'),
    ('title', '--title', 'page capture'),
    ('source_type', '--type', 'page capture'),
    ('source_date', '--date', 'page capture'),
    ('asset', '--asset', 'page capture'),
]

# Flags allowed in more than one mode without tripping the conflict check.
# --title overrides a captured page's title AND labels a --path pointer stub
# (TOOLING §13b: "optional title:") - the same human intent ("call this...")
# either way, so it is not page-capture-exclusive the way --url/--asset are.
_SHARED_FLAG_MODES: dict[str, frozenset[str]] = {
    'title': frozenset({'page capture', 'path'}),
}


def _flag_owning_modes(attr: str, primary_mode: str) -> frozenset[str]:
    """The set of modes `attr` is allowed in - usually just its primary mode."""
    return _SHARED_FLAG_MODES.get(attr, frozenset({primary_mode}))


def _flag_given(args: argparse.Namespace, attr: str) -> bool:
    """True when a capture flag was explicitly supplied (past its default)."""
    # --ingest defaults to False (bare = True, DIR = str); the rest default to
    # None (options) or False (store_true), so "not in (None, False)" covers all.
    return getattr(args, attr, None) not in (None, False)


def _mode_conflict_error(args: argparse.Namespace) -> str | None:
    """Return a plain refusal if flags from two capture modes were mixed, else None.

    The winning mode is whichever the dispatch would actually run (precedence
    order above). Any explicitly-given flag not ALLOWED in the winning mode
    (see `_flag_owning_modes`) is a conflict: report the first such flag,
    naming both the losing flag's mode and the winning mode, and tell the
    human to run the two as separate commands.
    """
    if _flag_given(args, 'install_host'):
        winner, trigger = 'install-host', '--install-host'
    elif _flag_given(args, 'host'):
        winner, trigger = 'host', '--host'
    elif _flag_given(args, 'ingest'):
        winner, trigger = 'ingest', '--ingest'
    elif _flag_given(args, 'path'):
        winner, trigger = 'path', '--path'
    else:
        winner, trigger = 'page capture', None

    for attr, display, mode in _CAPTURE_FLAG_MODES:
        if winner in _flag_owning_modes(attr, mode):
            continue
        if _flag_given(args, attr):
            trigger_note = f' ({trigger})' if trigger else ''
            return (
                f'{display} belongs to {_CAPTURE_MODE_NOUN[mode]}, but '
                f'{_CAPTURE_MODE_NOUN[winner]} is what this command is doing'
                f'{trigger_note}. Run them as two separate commands.'
            )
    return None


def _run_capture(args: argparse.Namespace) -> int:
    # resolve_root_arg carries the archive guard: a typo'd --root used to
    # stage stubs into `<typo>/inbox` with exit 0 (round-2 finding 10). The
    # command name keeps the refusal exact on the standalone-main path too.
    archive_root = resolve_root_arg(args, command='fha capture')
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    conflict = _mode_conflict_error(args)
    if conflict is not None:
        print(f'ERROR: {conflict}', file=sys.stderr)
        return EXIT_ERRORS

    # The native-messaging host and its installer are distinct modes.
    if getattr(args, 'install_host', False):
        try:
            return _install_host(
                archive_root,
                extension_id=getattr(args, 'extension_id', None),
                manifest_dir=getattr(args, 'host_manifest_dir', None),
                dry_run=getattr(args, 'dry_run', False),
                browser=getattr(args, 'browser', 'chrome'),
            )
        except OSError as e:
            # The browser's native-messaging dir may be missing/protected; report
            # the path and bail cleanly instead of dumping a traceback.
            print(f'ERROR: could not write the native-messaging host: {e}',
                  file=sys.stderr)
            return EXIT_FAILURE
    if getattr(args, 'host', False):
        if getattr(args, 'dry_run', False):
            # The host is a live server: its `ingest` action files real bundles
            # into inbox/. There is nothing to preview, so honor --dry-run's
            # no-mutation contract by refusing the combination up front.
            print('ERROR: --dry-run is not compatible with --host (the native '
                  'host files live capture bundles into the inbox; there is '
                  'nothing to preview).', file=sys.stderr)
            return EXIT_FAILURE
        return run_host(archive_root, fha_config)

    # The --ingest sweep is a distinct mode: it reads staged bundles, not stdin.
    ingest = getattr(args, 'ingest', False)
    if ingest:
        staging_dir = ingest if isinstance(ingest, str) else None
        try:
            return run_ingest(
                archive_root, fha_config,
                staging_dir=staging_dir,
                dry_run=bool(getattr(args, 'dry_run', False)),
            ).exit_code
        except CaptureWriteError as e:
            print(f'ERROR: {e}', file=sys.stderr)
            return EXIT_FAILURE

    # --path is a distinct mode: no stdin/HTML read at all, just a pointer
    # stub recording where an asset that must never move already lives.
    path_arg = getattr(args, 'path', None)
    if path_arg:
        try:
            path_result = run_capture_path(
                archive_root, fha_config,
                path=path_arg, note=getattr(args, 'note', None),
                title=getattr(args, 'title', None),
                dry_run=bool(getattr(args, 'dry_run', False)),
            )
        except CaptureWriteError as e:
            print(f'ERROR: {e}', file=sys.stderr)
            return EXIT_FAILURE
        # run_capture_path follows the house engine contract (Result, never a
        # print) - render its messages here so the terminal output is exactly
        # what it always was, just sourced from Result.messages now.
        for msg in path_result.messages:
            stream = sys.stdout if msg.level == 'info' else sys.stderr
            print(msg.text, file=stream)
        return path_result.exit_code

    asset: Path | None = None
    if args.asset:
        asset = Path(args.asset).resolve()
        if not asset.is_file():
            print(f'ERROR: --asset file not found: {args.asset}', file=sys.stderr)
            return EXIT_ERRORS

    try:
        html = _read_html(asset)
        return run_capture(
            archive_root, fha_config,
            url=args.url, title=args.title, source_type=args.source_type,
            source_date=args.source_date, asset=asset, html=html,
            dry_run=bool(getattr(args, 'dry_run', False)),
        ).exit_code
    except CaptureError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS
    except CaptureWriteError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE


# ── Standalone ────────────────────────────────────────────────────────────────

def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha capture',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(parser)
    args = parser.parse_args(argv)
    return _run_capture(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
