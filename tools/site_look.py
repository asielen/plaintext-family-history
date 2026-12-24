"""`fha site look`: change the site's colours, text size, headings font, spacing,
portrait size and tile size without writing CSS (TOOLING §12, "The look").

An owner who wants "bigger print", "a cream page" or "larger portraits" gains one
plain command. It checks the value before writing anything, keeps what the
owner wrote in `custom.css` exactly as it was, says in words what changed and
the exact command that puts it back, and never starts a build. A change to
`custom.css` is a quick build (`site_css`), so the next `fha site` shows it in
the time of any small change.

The dials live in one marked block at the very top of `custom.css`:

    /* fha:look - written by fha site look; edit the rest of this file freely */
    :root { --text-scale: 1.15; }
    @media (prefers-color-scheme: dark) { html:root { --accent: #9fc29a; } }
    /* /fha:look */

Everything below the block is the owner's, and wins over it (the owner's rules
come later in the same file). The block's colours use the design's published
tokens (docs/DESIGN.md, "Tokens"); the size dials use `--text-scale`,
`--space-scale`, `--portrait-width` and `--card-min`, which `design/styles.css`
defines with the values the site always had, so a site with no dials looks as it
did before.

Safety. A value is checked against a short list of shapes (a colour, a size in
a stated range, a font-family list), and anything that could end the rule or
start another (`;`, braces, `</`, `url(`, `@`, comments, backslashes) is refused.
After the new file text is built it is read back: the part before the block and
the part after it must be byte for byte what the file held, and the block must
read back as the old dials plus the one change. Otherwise nothing is written.
"""
from __future__ import annotations

import difflib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from _lib import (
    EXIT_CLEAN, EXIT_ERRORS, EXIT_FAILURE, fha_launcher, read_text_exact, resolve_root_arg,
    shell_quote, to_undo, write_text_exact_atomic,
)
import site_css


class LookError(Exception):
    """A request the tool refuses, in words an owner can act on."""


START = '/* fha:look - written by fha site look; edit the rest of this file freely */'
END = '/* /fha:look */'
_START_RE = re.compile(r'/\* fha:look\b[^\n]*?\*/')
_END_RE = re.compile(r'/\* /fha:look \*/')


@dataclass(frozen=True)
class Dial:
    name: str
    kind: str                    # colour | scale | length | font
    tokens: tuple[str, ...]      # the CSS custom properties it writes
    light: str                   # what the site uses with no dial, in words or a value
    dark: str                    # the same on a dark screen ('' when there is no dark value)
    help: str
    low: float = 0.0
    high: float = 0.0
    words: tuple[tuple[str, str], ...] = ()   # a word and the value it stands for


# The one list. docs/DESIGN.md names the same dials, and a test compares them.
DIALS: tuple[Dial, ...] = (
    Dial('page', 'colour', ('--page',), '#f2f1ee', '#101010',
         'the colour behind the white page'),
    Dial('paper', 'colour', ('--paper',), '#ffffff', '#1a1a1a',
         'the page itself, where the words sit'),
    Dial('ink', 'colour', ('--ink',), '#111111', '#eeeeee',
         'the colour of the words'),
    Dial('accent', 'colour', ('--accent',), '#b3261e', '#ff8f85',
         'the one accent colour: links, map pins and marks'),
    Dial('links', 'colour', ('--link',), 'the accent colour', 'the accent colour',
         'the colour of links alone, when it should differ from the accent'),
    Dial('heading-font', 'font', ('--font-display', '--font-serif'), 'Playfair Display', '',
         'the typeface of titles, headings and the stories and biographies'),
    Dial('body-font', 'font', ('--font-sans',), 'Lato', '',
         'the typeface of facts, lists and captions'),
    Dial('text-size', 'scale', ('--text-scale',), 'normal (100%)', '',
         'how large the writing is, everywhere',
         low=0.8, high=1.6,
         words=(('smaller', '0.9'), ('normal', '1'), ('larger', '1.15'), ('largest', '1.3'))),
    Dial('spacing', 'scale', ('--space-scale',), 'normal (100%)', '',
         'how much room there is between things',
         low=0.7, high=1.6,
         words=(('tighter', '0.85'), ('normal', '1'), ('roomier', '1.2'), ('roomiest', '1.4'))),
    Dial('portrait-size', 'length', ('--portrait-width',), '9rem', '',
         'the width of the portrait on a person page (a phone never goes past 7rem)',
         low=6, high=16,
         words=(('small', '7rem'), ('normal', '9rem'), ('large', '11rem'), ('largest', '13rem'))),
    Dial('tile-size', 'length', ('--card-min',), '10rem', '',
         'the narrowest a picture tile may be on lists of people and records (photo galleries keep their own Small, Medium and Large)',
         low=6, high=24,
         words=(('small', '8rem'), ('normal', '10rem'), ('large', '12rem'), ('largest', '15rem'))),
)
BY_NAME: dict[str, Dial] = {d.name: d for d in DIALS}
# The words written for the owner (`fha site look --list`) name one token per dial.
TOKEN_OWNER: dict[str, str] = {t: d.name for d in DIALS for t in d.tokens}

_FORBIDDEN = (';', '{', '}', '</', 'url(', '@', '/*', '*/', '\\', '<', '>', 'expression(', 'var(',
              'calc(')

_NAMED_COLOURS = frozenset('''
aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet
brown burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue
darkcyan darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange
darkorchid darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise
darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen
fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink indianred
indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan
lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen
lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime limegreen linen magenta
maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue
mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin
navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen
paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple rebeccapurple
red rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue
slateblue slategray slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet
wheat white whitesmoke yellow yellowgreen
'''.split())

_HEX_RE = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')
_NUM = r'-?\d{1,3}(?:\.\d+)?%?'
_FUNC_RE = re.compile(rf'^(?:rgb|rgba|hsl|hsla)\(\s*{_NUM}\s*(?:[,\s]\s*{_NUM}\s*){{2}}'
                      rf'(?:[,/]\s*{_NUM}\s*)?\)$', re.I)
_LENGTH_RE = re.compile(r'^(\d{1,3}(?:\.\d+)?)\s*(rem|px)$', re.I)
_FONT_ITEM_RE = re.compile(r'''^(?:"[A-Za-z0-9 ._-]+"|'[A-Za-z0-9 ._-]+'|[A-Za-z][A-Za-z0-9 _-]*)$''')
_GENERIC_FONTS = ('serif', 'sans-serif', 'monospace', 'cursive', 'fantasy', 'system-ui')


# ── Checking names and values ─────────────────────────────────────────────

def _clean(raw: str) -> str:
    return re.sub(r'[\s_]+', '-', str(raw).strip().lower())


def suggest(raw: str) -> list[str]:
    word = _clean(raw)
    names = [d.name for d in DIALS]
    near = difflib.get_close_matches(word, names, n=2, cutoff=0.6)
    near += [n for n in names if (word and (word in n or n in word)) and n not in near]
    return near[:3]


def check_name(raw: str) -> Dial:
    word = _clean(raw)
    if word in BY_NAME:
        return BY_NAME[word]
    # Natural aliases an owner might type.
    alias = {'link': 'links', 'colour': 'accent', 'color': 'accent', 'text': 'text-size',
             'font': 'body-font', 'headings': 'heading-font', 'heading': 'heading-font',
             'portrait': 'portrait-size', 'tiles': 'tile-size', 'tile': 'tile-size',
             'background': 'page', 'text-colour': 'ink', 'text-color': 'ink'}.get(word)
    near = suggest(raw)
    if alias and alias not in near:
        near.insert(0, alias)
    hint = (' Did you mean ' + ' or '.join(f'`{n}`' for n in near[:3]) + '?') if near else ''
    raise LookError(f'"{raw}" is not a dial of the site look.{hint} '
                    'Run `fha site look --list` to see them all.')


def _refuse_unsafe(text: str, what: str) -> None:
    if '\n' in text or '\r' in text:
        raise LookError(f'{what} must be on one line. Nothing was changed.')
    low = text.lower()
    for bad in _FORBIDDEN:
        if bad in low:
            raise LookError(f'{what} cannot contain "{bad}": it could change more of the site '
                            'than the one setting. Nothing was changed.')


def _colour(text: str, dial: Dial) -> str:
    low = text.lower()
    if _HEX_RE.match(text) or _FUNC_RE.match(text) or low in _NAMED_COLOURS:
        return low if low in _NAMED_COLOURS else text
    raise LookError(f'{dial.name} is a colour: write it like #f5efe0, rgb(245, 239, 224) or a '
                    f'colour name such as ivory, not "{text}".')


def _scale(text: str, dial: Dial) -> str:
    low = text.lower().strip()
    for word, value in dial.words:
        if low == word:
            return value
    body = low[:-1] if low.endswith('%') else low
    pct = low.endswith('%')
    try:
        num = float(body) / (100.0 if pct else 1.0)
    except ValueError:
        num = None
    words = ', '.join(w for w, _ in dial.words)
    if num is None:
        raise LookError(f'{dial.name} is one of {words}, or a percentage such as 120%, '
                        f'not "{text}".')
    if not dial.low - 1e-9 <= num <= dial.high + 1e-9:
        raise LookError(f'{dial.name} must be between {round(dial.low * 100)}% and '
                        f'{round(dial.high * 100)}%, not "{text}".')
    out = f'{num:.3f}'.rstrip('0').rstrip('.')
    return out or '1'


def _length(text: str, dial: Dial) -> str:
    low = text.lower().strip()
    for word, value in dial.words:
        if low == word:
            return value
    m = _LENGTH_RE.match(low)
    words = ', '.join(w for w, _ in dial.words)
    if not m:
        raise LookError(f'{dial.name} is one of {words}, or a size such as 11rem or 176px, '
                        f'not "{text}".')
    num, unit = float(m.group(1)), m.group(2)
    lo, hi = (dial.low, dial.high) if unit == 'rem' else (dial.low * 16, dial.high * 16)
    if not lo - 1e-9 <= num <= hi + 1e-9:
        raise LookError(f'{dial.name} must be between {lo:g}{unit} and {hi:g}{unit}, '
                        f'not "{text}".')
    return f'{num:g}{unit}'


def _font(text: str, dial: Dial) -> tuple[str, list[str]]:
    cautions: list[str] = []
    if len(text) > 200:
        raise LookError(f'{dial.name} is too long to be a list of typefaces.')
    items = [i.strip() for i in text.split(',')]
    if not all(items) or not all(_FONT_ITEM_RE.match(i) for i in items):
        raise LookError(f'{dial.name} is a list of typefaces separated by commas, such as '
                        f'Georgia, serif, with a name that has spaces in quotes, such as '
                        f'"Iowan Old Style", Georgia, serif; not "{text}".')
    for i in items:
        if i[0] in '"\'' and i[0] != i[-1]:
            raise LookError(f'{dial.name} has a quote that is not closed: {i}.')
    if items[-1].lower() not in _GENERIC_FONTS:
        cautions.append(f'Note: end the list with serif or sans-serif, so a reader without '
                        f'{items[0]} still sees a sensible typeface.')
    return ', '.join(items), cautions


def check_value(dial: Dial, raw: str) -> tuple[str, list[str]]:
    """The value to write for what was typed, and any cautions to print.
    Raises LookError (what is wrong and what is allowed) when it cannot be used."""
    text = str(raw).strip()
    if not text:
        raise LookError(f'{dial.name} needs a value. To go back to the design\'s own, use '
                        f'`fha site look --reset {dial.name}`.')
    _refuse_unsafe(text, f'The value for {dial.name}')
    if dial.kind == 'colour':
        return _colour(text, dial), []
    if dial.kind == 'scale':
        return _scale(text, dial), []
    if dial.kind == 'length':
        return _length(text, dial), []
    return _font(text, dial)


# ── Colour contrast (a warning only) ──────────────────────────────────────

def _rgb(value: str) -> tuple[float, float, float] | None:
    v = value.strip().lower()
    if v in ('white',):
        return (1.0, 1.0, 1.0)
    if v in ('black',):
        return (0.0, 0.0, 0.0)
    if _HEX_RE.match(v):
        h = v[1:]
        if len(h) in (3, 4):
            h = ''.join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))        # type: ignore[return-value]
    m = re.match(r'^rgba?\(\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})', v)
    if m:
        return tuple(min(int(g), 255) / 255 for g in m.groups())          # type: ignore[return-value]
    return None


def _luminance(rgb: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float | None:
    ca, cb = _rgb(a), _rgb(b)
    if ca is None or cb is None:
        return None
    la, lb = sorted((_luminance(ca), _luminance(cb)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _effective(dial_name: str, light: dict[str, str], dark: dict[str, str], scheme: str) -> str:
    """The colour the site shows for a dial in a scheme, dials applied."""
    d = BY_NAME[dial_name]
    chosen = (dark if scheme == 'dark' else light).get(dial_name)
    if chosen:
        return chosen
    if dial_name == 'links':
        return _effective('accent', light, dark, scheme)
    return d.dark if scheme == 'dark' else d.light


def contrast_cautions(light: dict[str, str], dark: dict[str, str]) -> list[str]:
    out: list[str] = []
    for scheme, label in (('light', 'on a light screen'), ('dark', 'on a dark screen')):
        if scheme == 'light' and not any(k in light for k in ('paper', 'ink', 'accent', 'links')):
            continue
        if scheme == 'dark' and not dark:
            continue
        paper = _effective('paper', light, dark, scheme)
        for name, what in (('ink', 'the words'), ('links', 'links')):
            ratio = contrast(_effective(name, light, dark, scheme), paper)
            if ratio is not None and ratio < 4.5:
                out.append(f'Note: {what} against the page is hard to read {label} '
                           f'(contrast {ratio:.1f}; 4.5 or more reads well). Try a darker or '
                           'lighter colour.')
    return out


# ── The block in custom.css ───────────────────────────────────────────────

_DECL_RE = re.compile(r'^\s*(--[a-z0-9-]+)\s*:\s*(.+?)\s*;\s*$')


def find_block(text: str) -> tuple[int, int] | None:
    """(start, end) of the marked block in `text`, the end just past its closing
    marker's line break. None when there is none. Raises LookError when the
    markers are damaged (one missing, repeated or out of order), because then
    nothing can be changed without guessing."""
    starts = [m.start() for m in _START_RE.finditer(text)]
    ends = [m for m in _END_RE.finditer(text)]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or ends[0].start() < starts[0]:
        raise LookError('custom.css has the "fha:look" markers but not as one block (a marker is '
                        'missing, repeated or out of order). Nothing was changed. Fix or delete '
                        'those marker lines by hand, then run this again.')
    end = ends[0].end()
    if text.startswith('\r\n', end):
        end += 2
    elif text.startswith('\n', end):
        end += 1
    return starts[0], end


def read_block(block: str) -> tuple[dict[str, str], dict[str, str]]:
    """The (light, dark) dials a block holds, by dial name."""
    light: dict[str, str] = {}
    dark: dict[str, str] = {}
    in_dark = False
    for line in block.splitlines():
        s = line.strip()
        if s.startswith('@media'):
            in_dark = True
            continue
        m = _DECL_RE.match(line)
        if not m:
            continue
        dial = TOKEN_OWNER.get(m.group(1))
        if dial is None or m.group(1) != BY_NAME[dial].tokens[0]:
            continue
        (dark if in_dark else light)[dial] = m.group(2)
    return light, dark


def render_block(light: dict[str, str], dark: dict[str, str], nl: str = '\n') -> str:
    """The marked block for these dials, in the order of DIALS. Empty text when
    no dial is set."""
    if not light and not dark:
        return ''
    out = [START]
    lines = [f'  {t}: {light[d.name]};' for d in DIALS if d.name in light for t in d.tokens]
    if lines:
        out += [':root {'] + lines + ['}']
    dlines = [f'    {t}: {dark[d.name]};' for d in DIALS if d.name in dark for t in d.tokens]
    if dlines:
        out += ['@media (prefers-color-scheme: dark) {', '  html:root {'] + dlines + ['  }', '}']
    out.append(END)
    return nl.join(out) + nl


def apply(text: str, light: dict[str, str], dark: dict[str, str]) -> str:
    """`text` (the whole of custom.css) with the block replaced by these dials,
    added at the top when there was none, or taken out when no dial is left.
    Everything outside the block is kept byte for byte."""
    nl = '\r\n' if '\r\n' in text else '\n'
    found = find_block(text)
    block = render_block(light, dark, nl)
    if found is None:
        if not block:
            return text
        return block + (nl + text if text else '')
    start, end = found
    if block:
        return text[:start] + block + text[end:]
    # Take the block out, with the one blank line `apply` put after it.
    rest = text[end:]
    if rest.startswith(nl):
        rest = rest[len(nl):]
    return text[:start] + rest


def _check_readback(old: str, new: str, light: dict[str, str], dark: dict[str, str]) -> None:
    """Refuse (writing nothing) unless the owner's own text is untouched and the
    block reads back as the dials it should hold."""
    nl = '\r\n' if '\r\n' in old else '\n'
    found = find_block(old)
    before, after = (old[:found[0]], old[found[1]:]) if found else ('', old)
    got = find_block(new)
    if got is None:
        ok = not light and not dark
        allowed = {before + after}
        if found and after.startswith(nl):
            allowed.add(before + after[len(nl):])
        ok = ok and new in allowed
    else:
        got_light, got_dark = read_block(new[got[0]:got[1]])
        ok = got_light == light and got_dark == dark
        if found:
            ok = ok and new[:got[0]] == before and new[got[1]:] == after
        else:
            ok = ok and got[0] == 0 and new[got[1]:] == (nl + old if old else '')
    if not ok:
        raise LookError('I could not change the look without risking the rest of custom.css, so I '
                        'left the file as it was. Make this change by hand; the names are in '
                        'docs/DESIGN.md.')


# ── The commands ──────────────────────────────────────────────────────────

def custom_css_path() -> Path:
    return site_css.DESIGN_DIR / 'custom.css'


def _quoted(verb: str, name: str = '', value: str | None = None, dark: str | None = None) -> str:
    cmd = f'{fha_launcher()} site look'
    if verb == 'reset':
        return f'{cmd} --reset' + (f' {name}' if name else '')
    cmd += f' {name} {shell_quote(value)}'
    if dark is not None:
        cmd += f' --dark {shell_quote(dark)}'
    return cmd


def _load() -> tuple[Path, str, str]:
    """(path, text, bom): the file's text without a leading byte order mark,
    and the mark itself ('' when there is none), which stays first in the file."""
    path = custom_css_path()
    if not path.is_file():
        return path, '', ''
    try:
        text = read_text_exact(path)
    except UnicodeDecodeError as e:
        raise LookError('custom.css is not saved as UTF-8: open it and save it as UTF-8, then '
                        'try again. Nothing was changed.') from e
    if text.startswith('﻿'):
        return path, text[1:], '﻿'
    return path, text, ''


def change(name: str, raw_value: str, raw_dark: str | None = None, *, dry_run: bool = False) -> list[str]:
    """Set one dial (light, and dark when `raw_dark`). Returns the lines to print;
    raises LookError when it refuses, having written nothing."""
    dial = check_name(name)
    value, cautions = check_value(dial, raw_value)
    dark_value = None
    if raw_dark is not None:
        if dial.kind != 'colour':
            raise LookError(f'{dial.name} is not a colour, so it has no separate value for dark '
                            'screens. Leave `--dark` out.')
        dark_value, more = check_value(dial, raw_dark)
        cautions += more
    path, text, bom = _load()
    found = find_block(text)
    light, dark = read_block(text[found[0]:found[1]]) if found else ({}, {})
    old_l, old_d = light.get(dial.name), dark.get(dial.name)
    new_light, new_dark = dict(light), dict(dark)
    new_light[dial.name] = value
    if dark_value is not None:
        new_dark[dial.name] = dark_value
    if new_light == light and new_dark == dark:
        return [f'{dial.name} is already {value}, so nothing changed.']
    new_text = apply(text, new_light, new_dark)
    _check_readback(text, new_text, new_light, new_dark)
    out: list[str] = []
    verb = ('Would set' if dry_run else 'Set') if old_l is None else \
           ('Would change' if dry_run else 'Changed')
    if old_l is None:
        out.append(f'{verb} {dial.name} to {value}. It was not set before (the site used: '
                   f'{dial.light}).')
    else:
        out.append(f'{verb} {dial.name} from {old_l} to {value}.')
    if dark_value is not None:
        out.append(f'On dark screens it is {dark_value}'
                   + (f' (it was {old_d}).' if old_d else '.'))
    elif dial.kind == 'colour' and not new_dark.get(dial.name):
        out.append('Dark screens keep their own dark colour, so this changes the light page only. '
                   f'To set a dark one too, add `--dark VALUE`.')
    if old_l is None:
        out.append(to_undo(_quoted('reset', dial.name)))
    elif dark_value is not None and old_d is None:
        # Setting a dial again cannot take a dark value away, so undo in two steps.
        out.append(to_undo(_quoted('reset', dial.name) + ' and then ' + _quoted('set', dial.name, old_l),
                           'To undo, run these two'))
    else:
        out.append(to_undo(_quoted('set', dial.name, old_l, old_d)))
    out.extend(cautions)
    out.extend(contrast_cautions(new_light, new_dark))
    if dry_run:
        out.append('(dry run: custom.css was not changed.)')
        return out
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_exact_atomic(path, bom + new_text)
    out.append('This never starts a build. Run `fha site` to show it: a look change is a quick '
               'build.')
    return out


def reset(name: str | None, *, dry_run: bool = False) -> list[str]:
    """Take one dial, or all of them, back to the design's own."""
    dial = check_name(name) if name else None
    path, text, bom = _load()
    found = find_block(text)
    light, dark = read_block(text[found[0]:found[1]]) if found else ({}, {})
    if dial is None:
        new_light, new_dark = {}, {}
        gone = [d.name for d in DIALS if d.name in light or d.name in dark]
    else:
        new_light = {k: v for k, v in light.items() if k != dial.name}
        new_dark = {k: v for k, v in dark.items() if k != dial.name}
        gone = [dial.name] if (dial.name in light or dial.name in dark) else []
    if not gone:
        what = dial.name if dial else 'any dial'
        return [f'{what} was not set, so nothing changed.']
    new_text = apply(text, new_light, new_dark)
    _check_readback(text, new_text, new_light, new_dark)
    out: list[str] = []
    undo: list[str] = []
    for d in DIALS:
        if d.name not in gone:
            continue
        shown = light.get(d.name, '')
        if d.name in dark:
            shown += f' (dark: {dark[d.name]})' if shown else f'dark: {dark[d.name]}'
        out.append(f'{"Would reset" if dry_run else "Reset"} {d.name}. It was: {shown}. '
                   f'The site uses its own: {d.light}.')
        if d.name in light:
            undo.append(_quoted('set', d.name, light[d.name], dark.get(d.name)))
        else:
            undo.append(f'{d.name} had only a dark value, {dark[d.name]}; set it again with '
                        '`--dark` and a light value')
    out.append(to_undo('; '.join(undo), 'To put back'))
    if dry_run:
        out.append('(dry run: custom.css was not changed.)')
        return out
    write_text_exact_atomic(path, bom + new_text)
    out.append('This never starts a build. Run `fha site` to show it: a look change is a quick '
               'build.')
    return out


def list_dials() -> list[str]:
    """Every dial, what it is now and what the site uses when it is left alone."""
    path, text, _bom = _load()
    found = find_block(text)
    light, dark = read_block(text[found[0]:found[1]]) if found else ({}, {})
    lines = ['The look of the site (change one with `fha site look NAME VALUE`, put one back '
             'with `fha site look --reset NAME`):', '']
    width = max(len(d.name) for d in DIALS)
    for d in DIALS:
        now = light.get(d.name)
        shown = (now if now else f'(not set; the site uses: {d.light})')
        if d.name in dark:
            shown += f'; on dark screens: {dark[d.name]}'
        lines.append(f'  {d.name.ljust(width)}  {shown}')
        lines.append(f'  {" " * width}  {d.help}')
        if d.words:
            lines.append(f'  {" " * width}  words: ' + ', '.join(w for w, _ in d.words)
                         + (f'; or a percentage from {round(d.low * 100)}% to {round(d.high * 100)}%'
                            if d.kind == 'scale' else
                            f'; or a size from {d.low:g}rem to {d.high:g}rem'))
        elif d.kind == 'colour':
            lines.append(f'  {" " * width}  a colour: #f5efe0, rgb(245, 239, 224) or a name such '
                         'as ivory; add `--dark VALUE` for dark screens')
        elif d.kind == 'font':
            lines.append(f'  {" " * width}  a typeface list, such as "Iowan Old Style", Georgia, '
                         'serif')
    lines.append('')
    lines.append(f'The dials are kept in a marked block at the top of {path}; '
                 'what you write below the block is yours and wins over it.')
    return lines


def cmd_look(args) -> int:
    """`fha site look NAME VALUE [--dark VALUE]` / `--reset [NAME]` / `--list`."""
    words = list(getattr(args, 'words', None) or [])
    dry = bool(getattr(args, 'dry_run', False))
    # The archive must exist; the file written is the design's own `custom.css`,
    # the one the build copies.
    root = resolve_root_arg(args, command='fha site look')
    if root is None:
        return EXIT_FAILURE
    own = Path(root) / '.fha' / 'design'
    if own.is_dir() and own.resolve() != Path(site_css.DESIGN_DIR).resolve():
        print(f'ERROR: this archive keeps its own design folder ({own}), but these tools would '
              f'change a different one ({site_css.DESIGN_DIR}). Run the command with the '
              "archive's own tools instead (the fha launcher in the archive's folder), so the "
              'file the site reads is the one that changes. Nothing was changed.',
              file=sys.stderr)
        return EXIT_ERRORS
    try:
        if getattr(args, 'list_settings', False):
            if words or getattr(args, 'reset', False):
                raise LookError('`fha site look --list` takes nothing else. Leave the rest out '
                                'to see every dial.')
            lines = list_dials()
        elif getattr(args, 'reset', False):
            if len(words) > 1 or getattr(args, 'dark', None) is not None:
                raise LookError('Say one dial to put back, or none to put them all back, for '
                                'example `fha site look --reset text-size`.')
            lines = reset(words[0] if words else None, dry_run=dry)
        else:
            if len(words) != 2:
                raise LookError('Say which dial and its new value, for example '
                                '`fha site look text-size larger`. `fha site look --list` shows '
                                'every dial.')
            lines = change(words[0], words[1], getattr(args, 'dark', None), dry_run=dry)
    except LookError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS
    except OSError as e:
        print(f'ERROR: could not write custom.css ({e}). Nothing was changed.', file=sys.stderr)
        return EXIT_FAILURE
    for line in lines:
        print(line)
    if not getattr(args, 'list_settings', False):
        print(f'File: {custom_css_path()}')
    return EXIT_CLEAN
