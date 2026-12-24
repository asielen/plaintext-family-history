"""`site: hide:` on a person, source or place: leave a part off that one page.

A relative who finds a page too busy ("the map on Grandpa's page adds
nothing") can name the parts to leave off in the record itself:

    site:
      hide: [life-map, timeline]

The names are the section names of TOOLING 12 ("Section names",
`site_sections.SECTIONS`). The build leaves a hidden section out of that one
page: no heading, no empty box, no link to it in the page's own menu. Other
pages and other records are not touched.

This is how a page looks, not a privacy tool. The words stay in the archive,
and the workbench (`fha serve`) still shows every part so the owner can work
on it. Whatever the privacy rules keep off the shared site stays off it
whether or not it is hidden here; to keep something private, use those rules
(`fha person restrict`, `living:`, a private fence).

Here: reading the key (the site and `fha lint` W207 read it the same way),
cutting the sections out of a rendered page, and `fha site hide` / `fha site
unhide`, which write the key. Nothing here is imported by the page templates.
"""
from __future__ import annotations

import difflib
import re
import sys
from pathlib import Path

from _lib import (
    EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, EXIT_WARNINGS,
    FieldEdit, PERSON_FRONTMATTER_KEY_ORDER, SOURCE_FRONTMATTER_KEY_ORDER, Result,
    edit_frontmatter_field, fha_launcher, find_person_record_path, find_source_record_path,
    fmt_id_display, frontmatter_fence_span, frontmatter_key_line_indexes, frontmatter_value_end,
    id_type_of, index_after_write, is_merged_meta, is_valid_id, normalize_id,
    parse_frontmatter_strict, place_page_path, read_places_registry, read_text_exact,
    resolve_root_arg, result_fail, shell_quote,
)
import site_sections

# The records that can leave a part off their page, and the page type each is.
PAGE_OF_ID_TYPE = {'P': 'person', 'S': 'source', 'L': 'place'}
_NOUN = {'person': 'person', 'source': 'record', 'place': 'place'}

# Where a new `site:` line lands in a person's or a source's header (SPEC 9, 14).
# A place page's header has only `aliases:` and `location:`, so it goes last.
_ORDER = {'person': PERSON_FRONTMATTER_KEY_ORDER, 'source': SOURCE_FRONTMATTER_KEY_ORDER,
          'place': ()}


# ── Reading the key ──────────────────────────────────────────────────────────

# A part that shows only in the workbench cannot be hidden on the site. Two of
# them have a part of the site's own that says the same thing (the foot-of-page
# notes), and an owner who copies the page menu's anchor `#research-notes` means
# that one; the rest have nothing on the site to hide.
_SITE_PART_OF = {('person', 'research-notes'): 'notes-research',
                 ('person', 'open-questions'): 'notes-questions'}
_WORKBENCH_ONLY = '(the workbench only)'


def workbench_only(page: str) -> list[str]:
    """The names of `page`-type parts that only the workbench shows."""
    return [n for n, d in site_sections.SECTIONS.get(page, {}).items() if _WORKBENCH_ONLY in d]


def site_part(page: str, name: str) -> str:
    """The part of the site's own page that `name` means: the name itself, or
    (for a workbench-only part with a twin on the site) its twin."""
    return _SITE_PART_OF.get((page, name), name)


class HideRead:
    """What a record's `site:` value says: `typed` (every name written, lowercase,
    once each), `names` (the parts of the site's own page they leave off),
    `unknown` (names the page type does not have), `workbench` (names of parts
    only the workbench shows, with no twin on the site) and `problems` (words for
    each part that is not the shape the build reads)."""

    def __init__(self) -> None:
        self.typed: list[str] = []
        self.names: list[str] = []
        self.unknown: list[str] = []
        self.workbench: list[str] = []
        self.problems: list[str] = []


def section_names(page: str) -> list[str]:
    """The section names a `page`-type page has, in the order it shows them."""
    return list(site_sections.SECTIONS.get(page, {}))


def read_hide(value: object, page: str) -> HideRead:
    """Read a record's `site:` value for a `page`-type page ("person", "source",
    "place"). A name is compared without case or surrounding spaces. One word
    (`hide: life-map`) or a comma line (`hide: life-map, timeline`) reads as a
    list, as `page_sections:` does."""
    out = HideRead()
    if value is None:
        return out
    if not isinstance(value, dict):
        out.problems.append('`site:` should be a block with `hide:` inside, like '
                            '`site:` then `  hide: [life-map, timeline]` on the next line, '
                            'so the site shows every part until it is.')
        return out
    for key in value:
        if str(key) != 'hide':
            out.problems.append(f'`site:` has "{key}", which the site does not read, so it '
                                'changes nothing. The one key it reads is `hide:`.')
    raw = value.get('hide')
    if raw is None:
        return out
    if isinstance(raw, str):
        raw = [w for w in raw.split(',')]
    if not isinstance(raw, list):
        out.problems.append('`hide:` should be a list of section names, like '
                            '`hide: [life-map, timeline]`, so the site shows every part until it is.')
        return out
    valid = site_sections.SECTIONS.get(page, {})
    only = workbench_only(page)
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            out.problems.append(f'`hide:` holds {item!r}, which is not a section name, so the '
                                'site skips it. Each name is a word like `life-map`.')
            continue
        name = item.strip().lower()
        if name in out.typed:
            continue
        out.typed.append(name)
        if name not in valid:
            out.unknown.append(name)
        elif name in only and (page, name) not in _SITE_PART_OF:
            out.workbench.append(name)
        else:
            twin = site_part(page, name)
            if twin not in out.names:
                out.names.append(twin)
    return out


def workbench_words(name: str, page: str) -> str:
    """Why `name` cannot be hidden on the site, and what to use instead."""
    twin = _SITE_PART_OF.get((page, name))
    if twin:
        return (f'"{name}" is the workbench part, and the site has its own, `{twin}`, '
                f'so `{twin}` is what to hide.')
    others = [n for n in site_sections.SECTIONS.get(page, {}) if n not in workbench_only(page)]
    return (f'"{name}" shows only in the workbench, never on the site, so there is nothing to '
            f'hide. The parts the site shows on a {page} page are: {", ".join(others)}.')


def valid_words(page: str) -> str:
    """Every section name a `page`-type page has, with what it holds, for a
    refusal or a warning to quote."""
    return '; '.join(f'{n} ({d})' for n, d in site_sections.SECTIONS.get(page, {}).items())


def unknown_hint(name: str, page: str) -> str:
    near = difflib.get_close_matches(name, section_names(page), n=2, cutoff=0.6)
    return (' Did you mean ' + ' or '.join(f'`{n}`' for n in near) + '?') if near else ''


def hidden_from_meta(meta: object, page: str) -> frozenset:
    """The section names a record's header leaves off its `page`-type page
    (only names that page has; the rest are ignored here and flagged by lint)."""
    if not isinstance(meta, dict):
        return frozenset()
    return frozenset(read_hide(meta.get('site'), page).names)


# ── Cutting sections out of a page ───────────────────────────────────────────

_TAG = re.compile(r'<(/?)(section|aside)\b[^>]*>')
_MENU = re.compile(r'(<nav class="page-menu"[^>]*>)(.*?)(</nav>)', re.S)
_MENU_LINK = re.compile(r'<a href="#([^"]+)">.*?</a>', re.S)
_ID = re.compile(r'\sid="([^"]+)"')


def _cut(page: str, name: str) -> tuple[str, int]:
    """`page` without the section named `name` (a `<section>` or `<aside>`,
    nested sections inside it with it) and how many were cut."""
    start_re = re.compile(
        r'<(section|aside) id="' + re.escape(name) + r'" class="section section-'
        + re.escape(name) + r'(?:[ "])[^>]*>')
    cut = 0
    while True:
        m = start_re.search(page)
        if m is None:
            return page, cut
        tag, depth, end = m.group(1), 1, None
        for t in _TAG.finditer(page, m.end()):
            if t.group(2) != tag:
                continue
            depth += -1 if t.group(1) else 1
            if depth == 0:
                end = t.end()
                break
        if end is None:          # unbalanced: leave the page as it is
            return page, cut
        begin = m.start()
        # take the line break the section started after, so no blank gap is left
        while begin > 0 and page[begin - 1] in ' \t':
            begin -= 1
        if begin > 0 and page[begin - 1] == '\n':
            begin -= 1
        page = page[:begin] + page[end:]
        cut += 1


_RELATED_MARK = '<!--fha-related-->'
_TOOLS = re.compile(r'[ \t]*<p class="text-tools" data-text-tools hidden>.*?</p>[ \t]*\n?', re.S)


def _cut_translation(page: str) -> tuple[str, int]:
    """A record that reads in two languages shows its translation inside the
    "What it reads" part, in a `<div data-text="translation">`, beside a switch
    between the two. Take both out, so the words that are left read as one."""
    start = re.search(r'[ \t]*<div data-text="translation"[^>]*>', page)
    if start is None:
        return page, 0
    depth = 1
    for t in re.finditer(r'<(/?)div\b[^>]*>', page[start.end():]):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            end = start.end() + t.end()
            break
    else:
        return page, 0
    if page[end:end + 1] == '\n':
        end += 1
    page = page[:start.start()] + page[end:]
    return _TOOLS.sub('', page), 1


_PAIR = re.compile(r'[ \t]*<div class="notes-pair" id="research-notes">\s*</div>[ \t]*\n?')

_BY_DATE = re.compile(r'[ \t]*<p class="records-by-date">.*?</p>[ \t]*\n?', re.S)

_LINK = re.compile(r'<a\b[^>]*\bhref="#([^"]+)"[^>]*>(.*?)</a>', re.S)


def strip_hidden(page: str, names) -> str:
    """The rendered `page` with each section in `names` left out; the links to
    it dropped from the page's own menu (the whole menu goes when two or fewer
    links are left, as the menu is never drawn for so few); and any other link
    in the page into a part that is gone ("and 3 more", "see them under
    Records") unwrapped, keeping its words. A page with none of the names comes
    back as it was, byte for byte."""
    before = set(_ID.findall(page))
    cut = 0
    for name in names:
        page, n = _cut(page, name)
        cut += n
        if name == 'records':
            # the timeline's "All 208 records, by date" line goes with them
            page = _BY_DATE.sub('', page)
        if name == 'related' and _RELATED_MARK in page:
            # a source's Related sources are drawn into this mark once every
            # source page is built, so a hidden part leaves the mark empty
            page, n = page.replace(_RELATED_MARK, ''), 1
            cut += n
        elif name == 'translation':
            page, n = _cut_translation(page)
            cut += n
    if not cut:
        return page
    page = _PAIR.sub('', page)      # the foot-of-page pair's box, once both its parts are gone
    here = set(_ID.findall(page))
    gone = before - here

    def tidy(m):
        links = _MENU_LINK.findall(m.group(2))
        kept = [ln for ln in _MENU_LINK.finditer(m.group(2)) if ln.group(1) in here]
        if len(kept) == len(links):
            return m.group(0)
        if len(kept) <= 2:
            return ''
        return m.group(1) + ''.join(ln.group(0) for ln in kept) + m.group(3)
    page = _MENU.sub(tidy, page)
    return _LINK.sub(lambda m: m.group(2) if m.group(1) in gone else m.group(0), page)


# ── Writing the key: fha site hide / unhide ──────────────────────────────────

_HIDE_LINE = re.compile(r'^([ \t]+)hide[ \t]*:')


def _flow(names: list[str]) -> str:
    return '[' + ', '.join(names) + ']'


def _site_lines(text: str, before_meta: dict, names: list[str]) -> tuple[list[str] | None, object]:
    """The lines to write for the header's `site:` key so its `hide:` list is
    `names`, and the value the key must read back as. Other keys under `site:`
    and the comments between lines stay. A list written over several lines
    that holds a comment is refused (ValueError)."""
    old = before_meta.get('site')
    others = {k: v for k, v in old.items() if str(k) != 'hide'} if isinstance(old, dict) else {}
    if not isinstance(old, dict) and old is not None:
        raise ValueError('`site:` is not a block of settings, so it cannot be edited safely')
    expected: dict = dict(others)
    if names:
        expected['hide'] = list(names)
    if 'site' not in before_meta:
        return (['site:', f'  hide: {_flow(names)}'] if names else None), (expected or None)
    lines = text.split('\n')
    start, end = frontmatter_fence_span(lines)
    first = frontmatter_key_line_indexes(lines, start + 1, end, 'site')[0]
    last = frontmatter_value_end(lines, first, end)
    block = [ln.rstrip('\r') for ln in lines[first:last]]
    head = block[0]
    if head.split('#')[0].strip() != 'site:':
        # `site: {hide: [a]}` (one line) or `site: {}`: a flow mapping
        if others:
            raise ValueError('`site:` is written on one line with other settings in it')
        return ([f'site: {{hide: {_flow(names)}}}'] if names else None), (expected or None)
    at = next((i for i, ln in enumerate(block) if i and _HIDE_LINE.match(ln)), None)
    if at is None:
        if not names:
            return block, (expected or None)
        indent = next((re.match(r'[ \t]+', ln).group(0) for ln in block[1:]
                       if ln.strip() and not ln.lstrip().startswith('#')
                       and re.match(r'[ \t]', ln)), '  ')
        return block + [f'{indent}hide: {_flow(names)}'], expected
    indent = _HIDE_LINE.match(block[at]).group(1)
    stop = at + 1
    while stop < len(block) and (
            not block[stop].strip() or len(block[stop]) - len(block[stop].lstrip()) > len(indent)
            or re.match(rf'^{re.escape(indent)}- ', block[stop])):
        stop += 1
    while stop > at + 1 and not block[stop - 1].strip():
        stop -= 1
    if any('#' in ln for ln in block[at + 1:stop]):
        raise ValueError('the `hide:` list has comment lines inside it')
    comment = ''
    if stop == at + 1:
        found = re.search(r'\s+#.*$', block[at])
        comment = found.group(0) if found else ''
    new = [f'{indent}hide: {_flow(names)}{comment}'] if names else []
    block[at:stop] = new
    if not names and not others:
        if any(ln.strip() for ln in block[1:]):
            return block, None          # the comments written under `site:` stay with it
        return None, None
    return block, (expected or None)


def _record(archive_root: Path, record_id: str, result: Result):
    """(path, text, meta, id, page type) for the record, or None with the
    refusal in `result`."""
    if not (is_valid_id(record_id) and id_type_of(record_id) in PAGE_OF_ID_TYPE):
        result_fail(result, 'refused',
                    f'{record_id!r} is not the ID of a person, a source or a place. Parts can be '
                    'left off the page of one of those: a p-id, an s-id or an l-id. Nothing was changed.')
        return None
    rid = normalize_id(record_id)
    shown = fmt_id_display(rid)
    page = PAGE_OF_ID_TYPE[id_type_of(rid)]
    result.data['record_id'] = shown
    if page == 'person':
        path = find_person_record_path(archive_root, rid)
    elif page == 'source':
        path = find_source_record_path(archive_root, rid)
    else:
        rows, _err = read_places_registry(archive_root)
        row = next((r for r in rows if normalize_id(str(r.get('id', ''))) == rid), None)
        if row is None:
            result_fail(result, 'not-found', f'No place {shown} in the registry - check the id '
                        f'with `fha find {shown}`.', exit_code=EXIT_WARNINGS, level='warning',
                        next_step=f'fha find {shown}')
            return None
        result.data['name'] = row.get('name')
        path = place_page_path(archive_root, rid, row.get('name'))
        if path is None:
            result_fail(result, 'refused',
                        f'{shown} has no page of its own yet, and the choice is kept in that page. '
                        f'Run `{fha_launcher()} places page {shown}` to make one, then try again. '
                        'Nothing was changed.', next_step=f'fha places page {shown}')
            return None
    if path is None:
        result_fail(result, 'not-found', f'No record found for {shown} - check the id with '
                    f'`fha find {shown}`.', exit_code=EXIT_WARNINGS, level='warning',
                    next_step=f'fha find {shown}')
        return None
    result.data['path'] = str(path)
    try:
        text = read_text_exact(path)
    except OSError as e:
        result_fail(result, 'refused', f'cannot read {path}: {e}. Nothing was changed.')
        return None
    meta = parse_frontmatter_strict(text)
    if meta is None:
        result_fail(result, 'refused',
                    f'The details at the top of {path.name} could not be read, so they cannot be '
                    'changed safely. Run `fha lint` to see what is wrong there, fix it, then try '
                    'again. Nothing was written.', next_step='fha lint')
        return None
    if is_merged_meta(meta):
        result_fail(result, 'refused', f'{shown} was merged into another record, so its page is '
                    'not built. Change the record it was merged into. Nothing was written.')
        return None
    return path, text, meta, rid, page


def _words(names: list[str]) -> str:
    return ', '.join(names) if names else '(nothing)'


def run_hide(archive_root: Path, record_id: str, names: list[str], *,
             show: bool = False, dry_run: bool = False) -> Result:
    """Leave `names` off one record's page (`show=False`), or put them back
    (`show=True`); with no `names`, say what is left off now. Return a Result.

    Names are checked against the page type's section names (TOOLING 12) and
    an unknown one is refused with the list. Putting a part back needs no
    such check, so a misspelt name lint warned about can still be taken out.
    Only the `site:` key changes; everything else in the header and the whole
    body stay as they were.

    `data`: {'status': 'ok'|'already'|'dry-run'|'listed'|'not-found'|'refused',
    'record_id', 'path', 'old', 'new'}."""
    result = Result(data={'status': None, 'record_id': None, 'path': None,
                          'old': None, 'new': None})
    found = _record(archive_root, record_id, result)
    if found is None:
        return result
    path, text, before_meta, rid, page = found
    shown = fmt_id_display(rid)
    label = f'{shown} ({result.data.get("name") or before_meta.get("name") or before_meta.get("title") or page})'
    now = read_hide(before_meta.get('site'), page)
    current = list(now.typed)
    if not names:
        result.data.update(status='listed', old=_words(current), new=_words(current))
        result.add('info', f'{label}: left off its page now: {_words(current)}.')
        for p in now.problems:
            result.add('warning', f'{p}')
        result.add('info', f'The parts a {_NOUN[page]} page has: {valid_words(page)}.')
        return result
    wanted: list[str] = []
    for raw in names:
        name = str(raw).strip().lower()
        if name and name not in wanted:
            wanted.append(name)
    if not show:
        for n in wanted:
            if n in workbench_only(page):
                if (page, n) not in _SITE_PART_OF:
                    return result_fail(result, 'refused',
                                       f'{label}: {workbench_words(n, page)} Nothing was changed.')
                result.add('info', workbench_words(n, page))
        wanted = [site_part(page, n) for n in wanted]
        wanted = [n for i, n in enumerate(wanted) if n not in wanted[:i]]
        bad = [n for n in wanted if n not in site_sections.SECTIONS[page]]
        if bad:
            hints = ''.join(unknown_hint(n, page) for n in bad[:1])
            return result_fail(result, 'refused',
                               f'{", ".join(bad)} is not a part of a {_NOUN[page]} page.{hints} '
                               f'The parts are: {valid_words(page)}. Nothing was changed.')
        have = {site_part(page, n) for n in current}
        final = current + [n for n in wanted if n not in have]
    else:
        gone = {site_part(page, n) for n in wanted}
        final = [n for n in current if n not in wanted and site_part(page, n) not in gone]
    if final == current:
        result.data.update(status='already', old=_words(current), new=_words(final))
        result.add('info', f'{label}: {_words(wanted)} '
                   + ('is not left off its page' if show else 'is already left off')
                   + ' - nothing to change.')
        return result
    changed = [n for n in current if n not in final] if show else [n for n in final if n not in current]
    try:
        lines, expected = _site_lines(text, before_meta, final)
    except ValueError as bad:
        return result_fail(result, 'refused',
                           f'{label}: {bad}, so this command will not rewrite it. Open {path}, '
                           'change it by hand, then try again. Nothing was written.')
    # The command that puts it back, only for names `hide` takes (a workbench
    # name with a twin on the site is put back as the twin).
    redo: list[str] = []
    lost: list[str] = []
    for n in changed:
        twin = site_part(page, n)
        if twin in site_sections.SECTIONS[page] and twin not in workbench_only(page):
            if twin not in redo:
                redo.append(twin)
        else:
            lost.append(n)
    undo = None                               # `fha undo` then, as fha.py says at the end
    if redo and not (show and lost):
        undo = ' '.join([fha_launcher(), 'site', 'hide' if show else 'unhide',
                         shell_quote(shown), *(shell_quote(n) for n in redo)])
    if show and lost:
        result.add('info', f'Taken out: {_words(lost)}. (Not a name `fha site hide` takes, so '
                   'only `fha undo` puts it back.)')
    edit = FieldEdit(lines, _words(current), _words(final), undo, expected=expected)
    edit_frontmatter_field(path, text, before_meta, 'site', edit, order=_ORDER[page],
                           label=label, noun='left-off parts', dry_run=dry_run, result=result)
    if result.data['status'] == 'ok':
        again = parse_frontmatter_strict(read_text_exact(path)) or {}
        said = read_hide(again.get('site'), page)
        result.add('info', f'Read back from the file: left off its page: {_words(said.typed)}.')
    if result.data['status'] in ('ok', 'dry-run'):
        result.add('info', 'This changes how the page looks, not what is private: the words stay in '
                   'your archive and in the workbench. Use `fha person restrict` or the privacy '
                   'rules to keep something off the shared site.')
        result.add('info', 'The next `fha site` rebuilds this page.')
    if result.data['status'] == 'ok':
        result.add('info', 'Run `fha index` so searches and lists follow.', next_step='fha index')
    return result


def cmd_hide(args, *, show: bool = False) -> int:
    """`fha site hide ID [NAME...]` (`show` False) and `fha site unhide ID NAME...`."""
    verb = 'unhide' if show else 'hide'
    words = list(getattr(args, 'words', None) or [])
    if not words:
        print(f'ERROR: say which record, then which parts, for example `fha site {verb} '
              'p-2b3c4d5e6f life-map timeline`. `fha site hide p-2b3c4d5e6f` on its own lists '
              'what is left off now and the parts there are to choose from.', file=sys.stderr)
        return EXIT_ERRORS
    if show and len(words) < 2:
        print('ERROR: say which parts to put back, for example `fha site unhide p-2b3c4d5e6f '
              'life-map`. `fha site hide p-2b3c4d5e6f` lists what is left off now.', file=sys.stderr)
        return EXIT_ERRORS
    root = resolve_root_arg(args, command=f'fha site {verb}')
    if root is None:
        return EXIT_FAILURE
    dry = bool(getattr(args, 'dry_run', False))
    result = run_hide(Path(root), words[0], words[1:], show=show, dry_run=dry)
    result = index_after_write(result, root, command=f'fha site {verb}', dry_run=dry)
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ('Warning: ' if msg.level == 'warning' else '')
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code
