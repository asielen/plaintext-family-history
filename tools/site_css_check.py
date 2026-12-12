"""site_css_check.py - warn when the owner's own style rules match nothing.

What the owner gains: after an update renames a part of the site, a rule he
wrote in `.fha/design/custom.css` (or a file in `.fha/design/css/`) that
used the old name would quietly stop doing anything, and nothing would tell
him why the page went back to looking as it did. This check reads those files
after `fha update-tools` and in `fha lint` (W208) and says, in a line each,
which rule matches nothing and what the part is called now.

What counts as a name the site publishes (TOOLING §12, "Section names"):

  - the section names (`site_sections.SECTIONS`): `section-life-map` and the
    id `life-map` (and `life-map-2` for a part that repeats);
  - the page classes: `page`, `page-person` and the rest, and a record's own
    id on its body (`#p-0f3a9c`);
  - the old class a section had before it was named, kept for one release
    (`LEGACY_DROPPED_IN` says when it stops). It matches today and is
    reported as going;
  - any other class or id the templates, the style sheets or the build's own
    code write. A rule against an inner class such as `.person-portrait`
    is the owner's to make, so it is not flagged while the tools still
    write it.

Reads only. CSS is read conservatively: comments, strings and the dials
block (`site_look`) are skipped; element-only selectors, pseudo-classes,
attribute selectors and anything inside `:not(...)` / `:is(...)` are ignored;
rules inside `@media`, `@supports`, `@layer` and `@container` are read, and
`@keyframes`, `@font-face` and other at-rules with no selectors are skipped.
A name found nowhere is only reported, never changed.
"""
from __future__ import annotations

import difflib
import functools
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import site_sections

# The folders the owner's rules live in, inside `.fha/design/`.
CUSTOM_FILE = 'custom.css'
EXTRA_FOLDER = 'css'

# At-rules whose body holds ordinary rules, read like the top level. Any other
# at-rule's body (`@keyframes`, `@font-face`, `@page`, `@property`) is skipped.
_NESTING_AT_RULES = frozenset({'media', 'supports', 'layer', 'container', 'scope', 'document'})

_NAME = r'-?[_a-zA-Z -￿][\w -￿-]*'
_CLASS_RE = re.compile(r'\.(' + _NAME + ')')
_ID_RE = re.compile(r'#(' + _NAME + ')')
_TOKEN_RE = re.compile(r'[A-Za-z_][\w-]*')
# A record's own ID on a page body (SPEC §10): one letter, a dash, ten characters.
# A family page's body carries its two partners' IDs joined by an underscore.
_RECORD_ID_RE = re.compile(r'^[a-z]-[0-9a-z]{4,}(?:_[a-z]-[0-9a-z]{4,})*$')
# `section_open('name', 'old-class other-old')`: group 1 is everything up to the
# old classes, which are what is cut out.
_LEGACY_ARG_RE = re.compile(r"(section_open\(\s*'[\w-]+'\s*,\s*)'[^']+'")
# The dials block `fha site look` writes at the top of custom.css.
_LOOK_START = re.compile(r'/\* fha:look\b[^\n]*?\*/')
_LOOK_END = re.compile(r'/\* /fha:look \*/')


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    message: str

    def plain(self) -> str:
        return f'{self.path.name} line {self.line}: {self.message}'


# - what the tools publish -

def _tools_dir(tools: Path | None) -> Path:
    return Path(tools) if tools else Path(__file__).resolve().parent


def _legacy_map(tools: Path) -> dict[str, list[str]]:
    """{old class: [section names that kept it]} from the templates' `section_open`
    calls, the one place a legacy class is written."""
    found: dict[str, list[str]] = {}
    for tpl in sorted((tools / 'templates').glob('*.html')):
        try:
            text = tpl.read_text(encoding='utf-8')
        except OSError:
            continue
        for m in re.finditer(r"section_open\(\s*'([\w-]+)'\s*,\s*'([^']+)'", text):
            for old in m.group(2).split():
                names = found.setdefault(old, [])
                if m.group(1) not in names:
                    names.append(m.group(1))
    return found


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''


def _code_strings(source: str) -> str:
    """The string literals of Python `source`, joined, without docstrings and comments."""
    import ast
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return source
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant):
                skip.add(id(body[0].value))
    return '\n'.join(n.value for n in ast.walk(tree)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip)


def published_words(tools: Path, design: Path, markup_only: bool = False) -> tuple[set[str], tuple[str, ...]]:
    """(every word the tools write in a page or style it, the prefixes of
    names they build from a part and a variable ("pcard-{{ kind }}")).
    Deliberately generous: a rule is only flagged when its name is found nowhere.
    `markup_only` leaves the style sheets out: a class the tools only style is not one
    they write into a page."""
    words: set[str] = set()
    prefixes: set[str] = set()
    files: list[Path] = []
    templates = tools / 'templates'
    if templates.is_dir():
        kinds = ('.html', '.js', '.svg') if markup_only else ('.html', '.js', '.css', '.svg')
        files += [p for p in templates.rglob('*') if p.is_file() and p.suffix in kinds]
    files += [p for p in sorted(tools.glob('site*.py')) if p.name != Path(__file__).name]
    if not markup_only:
        for name in ('styles.css', 'view.css'):
            files.append(design / name)
    for path in files:
        text = _read(path)
        if markup_only and path.suffix == '.py':
            text = _code_strings(text)      # what the code writes, not what its comments say
        if path.suffix == '.html':
            # A class passed to `section_open` as the section's old class is not
            # a place the tools write it for its own sake: `prose` is also a class
            # of its own elsewhere, `person-map` is not.
            text = _LEGACY_ARG_RE.sub(lambda m: m.group(1), text)
        for tok in _TOKEN_RE.findall(text):
            words.add(tok)
            if tok.endswith('-') and len(tok) >= 3 and tok not in ('section-', 'page-'):
                prefixes.add(tok)
    return words, tuple(sorted(prefixes))


class Published:
    """The names the site publishes, and how to say what a missing one became."""

    def __init__(self, tools: Path | None = None, design: Path | None = None) -> None:
        self.tools = _tools_dir(tools)
        self.design = Path(design) if design else self.tools.parent / 'design'
        self.sections: dict[str, set[str]] = {}
        for page, names in site_sections.SECTIONS.items():
            for name in names:
                self.sections.setdefault(name, set()).add(page)

    # The word lists are read from every template and build module, which takes
    # seconds, so they are worked out only when a rule's name needs checking (an
    # archive whose style files hold no class or id never pays for them).

    @functools.cached_property
    def pages(self) -> set[str]:
        """`page` and `page-TYPE` for every page type: base.html writes the type of
        each template, which is its file name unless `site_sections` names it."""
        found = {'page'} | {f'page-{p}' for p in site_sections.SECTIONS}
        found |= {'page-not-found', 'page-gallery', 'page-surname-moved'}
        templates = self.tools / 'templates'
        if templates.is_dir():
            for tpl in templates.glob('*.html'):
                if not tpl.name.startswith('_'):
                    found.add('page-' + site_sections.page_type(tpl.name))
        return found

    @functools.cached_property
    def legacy(self) -> dict[str, list[str]]:
        return _legacy_map(self.tools)

    @functools.cached_property
    def _all_words(self) -> tuple[set[str], tuple[str, ...]]:
        return published_words(self.tools, self.design)

    @property
    def words(self) -> set[str]:
        return self._all_words[0] | set(self.legacy)

    @property
    def prefixes(self) -> tuple[str, ...]:
        return self._all_words[1]

    @functools.cached_property
    def words_elsewhere(self) -> set[str]:
        """Every word the tools write into a page except as a section's old class: such
        a class is going only when nothing else uses it (`.prose` is also a class of
        its own). Worked out the first time an old class is met."""
        return published_words(self.tools, self.design, markup_only=True)[0]

    def known_class(self, cls: str) -> bool:
        if cls in self.words or cls in self.pages:
            return True
        if cls.startswith('section-') and cls[8:] in self.sections:
            return True
        return any(cls.startswith(p) for p in self.prefixes)

    def known_id(self, ident: str) -> bool:
        if ident in self.words or _RECORD_ID_RE.match(ident):
            return True
        ident = re.sub(r'-head$', '', ident)       # a section's heading: life-map-head
        base = re.sub(r'-\w+$', '', ident)    # a part that repeats: life-map-2, grave-place-l-...
        if ident in self.sections or base in self.sections:
            return True
        return any(ident.startswith(p) for p in self.prefixes)    # fact-birth, fn-3, letter-a

    def _suggest(self, wanted: str, pool: list[str]) -> tuple[str, bool] | None:
        """(nearest name, whether it differs only by hyphens and capitals) or None."""
        squashed = wanted.replace('-', '').lower()
        for cand in pool:
            if cand.replace('-', '').lower() == squashed:
                return cand, True
        close = difflib.get_close_matches(wanted, pool, n=1, cutoff=0.8)
        return (close[0], False) if close else None

    def message_for_class(self, cls: str) -> str | None:
        """What to tell the owner about `.cls`, or None when it matches."""
        legacy_of = self.legacy.get(cls)
        if legacy_of and cls not in self.words_elsewhere:
            if site_sections.LEGACY_DROPPED_IN and cls not in self.sections:
                use = ' or '.join(f'`.section-{n}`' for n in legacy_of)
                return (f'`.{cls}` is the old name of a part of the page. It still matches, but will '
                        f'stop matching after {site_sections.LEGACY_DROPPED_IN}. '
                        f'Use {use} instead.')
        if self.known_class(cls):
            return None
        pool = [f'section-{n}' for n in self.sections] + sorted(self.pages)
        near = self._suggest(cls, pool)
        if near:
            return f'`.{cls}` matches nothing on the site{self._said(near)}'
        return (f'`.{cls}` matches nothing on the site. Check the spelling, or look up '
                'the names to use in docs/CUSTOMIZING_SITE.md ("Pointing a rule at one part of a page").')

    @staticmethod
    def _said(near: tuple[str, bool]) -> str:
        """The end of a message about a class: a name that differs only by hyphens or
        capitals was most likely renamed; any other near name is a likely slip."""
        name, renamed = near
        what = 'section is now called' if name.startswith('section-') else 'page class is'
        if renamed:
            return f' any more. The {what} `{name}`.'
        return f'. Did you mean `.{name}`?'

    def message_for_id(self, ident: str) -> str | None:
        if self.known_id(ident):
            return None
        near = self._suggest(ident, sorted(self.sections))
        if near:
            if near[1]:
                return (f'`#{ident}` matches nothing on the site any more. The section is now '
                        f'called `#{near[0]}`.')
            return f'`#{ident}` matches nothing on the site. Did you mean `#{near[0]}`?'
        return (f'`#{ident}` matches nothing on the site. Check the spelling, or look up '
                'the names to use in docs/CUSTOMIZING_SITE.md ("Pointing a rule at one part of a page").')


# - reading the CSS -

def _blank_comments(text: str) -> str:
    """`text` with every comment and string turned to spaces (newlines kept), so
    line numbers hold and a brace or dot inside one is never read as CSS."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith('/*', i):
            end = text.find('*/', i + 2)
            end = n if end < 0 else end + 2
            out.append(''.join(ch if ch == '\n' else ' ' for ch in text[i:end]))
            i = end
        elif c in '"\'':
            j = i + 1
            while j < n and text[j] != c and text[j] != '\n':
                j += 2 if text[j] == '\\' else 1
            j = min(j, n)
            closed = j < n and text[j] == c
            out.append(c + ' ' * (j - i - 1) + (c if closed else ''))
            i = j + (1 if closed else 0)
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def _skip_dials(text: str) -> str:
    """`text` with the dials block turned to blank lines. A damaged pair of
    markers leaves the file as it is."""
    starts, ends = list(_LOOK_START.finditer(text)), list(_LOOK_END.finditer(text))
    if len(starts) == 1 and len(ends) == 1 and ends[0].start() > starts[0].start():
        a, b = starts[0].start(), ends[0].end()
        return text[:a] + ''.join(ch if ch == '\n' else ' ' for ch in text[a:b]) + text[b:]
    return text


def selector_preludes(text: str) -> list[tuple[int, str]]:
    """[(line, selector text)] for each style rule, with the line its selector
    starts on. Walks the braces, so a nested at-rule's rules are read and a
    `@keyframes` body is not."""
    clean = _blank_comments(_skip_dials(text))
    found: list[tuple[int, str]] = []
    # stack entries: True when the block holds rules to read, False when to skip
    stack: list[bool] = []
    start, line, start_line = 0, 1, 1
    for i, c in enumerate(clean):
        if c == '\n':
            line += 1
        elif c == '{':
            prelude = clean[start:i]
            lead = len(prelude) - len(prelude.lstrip())
            at_line = start_line + prelude[:lead].count('\n')
            prelude = prelude.strip()
            reading = not stack or stack[-1]
            if prelude.startswith('@'):
                kind = re.match(r'@([\w-]+)', prelude)
                stack.append(bool(reading and kind and kind.group(1).lower() in _NESTING_AT_RULES))
            else:
                if reading and prelude:
                    found.append((at_line, prelude))
                stack.append(False)     # the declarations (and any nested rules) are not selectors
            start, start_line = i + 1, line
        elif c == '}':
            if stack:
                stack.pop()
            start, start_line = i + 1, line
        elif c == ';' and (not stack or stack[-1]):
            start, start_line = i + 1, line     # an `@import ...;` or `@charset ...;`
    return found


def names_in(selector: str) -> list[tuple[str, str, int]]:
    """[('class'|'id', name, offset)] the selector's own class and id parts, leaving
    out anything in brackets or parentheses (attribute tests, `:not(...)`). The
    offset is where the name's dot or hash is in `selector`."""
    flat: list[str] = []
    depth = 0
    for c in selector:
        if c in '([':
            depth += 1
            flat.append(' ')
        elif c in ')]':
            depth = max(0, depth - 1)
            flat.append(' ')
        else:
            flat.append(c if depth == 0 or c == '\n' else ' ')
    top = ''.join(flat)
    top = re.sub(r'::?[\w-]+', lambda m: ' ' * len(m.group(0)), top)   # pseudo-classes and -elements
    found = [('class', m.group(1), m.start()) for m in _CLASS_RE.finditer(top)]
    found += [('id', m.group(1), m.start()) for m in _ID_RE.finditer(top)]
    return sorted(found, key=lambda f: f[2])


def check_text(text: str, published: Published, path: Path) -> list[Finding]:
    """The findings for one style sheet's text, in line order, each name once per rule."""
    out: list[Finding] = []
    for line, prelude in selector_preludes(text):
        said: set[tuple[str, str]] = set()
        for kind, name, offset in names_in(prelude):
            if (kind, name) in said:
                continue
            said.add((kind, name))
            msg = published.message_for_class(name) if kind == 'class' else published.message_for_id(name)
            if msg:
                out.append(Finding(path, line + prelude[:offset].count('\n'), msg))
    return out


def own_style_files(design: Path) -> list[Path]:
    """`custom.css`, then the files of the extra folder in the order they are linked."""
    files = []
    custom = design / CUSTOM_FILE
    if custom.is_file():
        files.append(custom)
    folder = design / EXTRA_FOLDER
    if folder.is_dir():
        try:
            names = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == '.css']
        except OSError:
            names = []
        files += sorted(names, key=lambda p: (p.name.lower(), p.name))
    return files


def check_design(design: Path, tools: Path | None = None) -> list[Finding]:
    """Every finding for the owner's style files in `design` (an archive's
    `.fha/design`). `tools` is the tools folder whose names count (default:
    this one). Nothing is written."""
    design = Path(design)
    files = own_style_files(design)
    if not files:
        return []
    texts = [(path, _read(path)) for path in files]
    if not any(names_in(prelude) for _p, text in texts for _l, prelude in selector_preludes(text)):
        return []                  # nothing to check: the stock file is only a comment
    published = Published(tools, design)
    out: list[Finding] = []
    for path, text in texts:
        out += check_text(text, published, path)
    return out


def check_archive(archive_root: Path, tools: Path | None = None) -> list[Finding]:
    return check_design(Path(archive_root) / '.fha' / 'design', tools)


def summary(findings: list[Finding]) -> str:
    n = len(findings)
    return (f'{n} line{"s" if n != 1 else ""} in your own style files need{"" if n != 1 else "s"} a look. '
            'Each is a name the site no longer writes (the page ignores that rule) or an '
            'old name that still works for now:')


def main(argv: list[str] | None = None) -> int:
    """`python site_css_check.py --root ARCHIVE`: print the findings (used by
    `fha update-tools`, which runs the freshly installed copy)."""
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(args[args.index('--root') + 1]) if '--root' in args else Path.cwd()
    findings = check_archive(root)
    if findings:
        print(summary(findings))
        for f in findings:
            print(f'  {f.plain()}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
