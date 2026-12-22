"""Book punctuation on the finished pages: curly quotation marks and
apostrophes in place of the typewriter's.

What a relative sees: "Thomas’s own work" set as a book sets it, on every page
of the site. What the owner keeps: his records, which are never touched. The
marks are turned as a page or a list file is written, on the words a reader
sees and nothing else:

- never inside a tag, so links, attributes and class names stay as they are
  (the photo pop-up's own data, whose words are shown, is the one exception);
- never in scripts, styles, code or form fields;
- never in words copied from a record, which stay exactly as they were typed
  (SPEC §4: transcripts are kept word for word): a transcription, a block
  quotation, a census answer, the name as the record prints it, and any
  element marked `data-verbatim`;
- never in text marked as another language, whose quotation marks differ;
- never on feet, inches, minutes and seconds (5'10", 12"), which stay straight.

Exports (WikiTree, GEDCOM, packets) do not come through here.

Pure functions only; `site.py` calls `curl_page` and `curl_data`.
"""
from __future__ import annotations

import html
import json
import re

_STRAIGHT_RE = re.compile(r"""['"]|&(?:#39|#x27|apos|#34|#x22|quot);""")
_ENTITY = {'&#39;': "'", '&#x27;': "'", '&apos;': "'", '&#34;': '"', '&#x22;': '"', '&quot;': '"'}

# Words that begin with an apostrophe standing for missing letters: "'tis",
# "rock 'n' roll". Years ('80s, '49) are told by their digits.
_ELISIONS = frozenset(('tis', 'twas', 'twere', 'twill', 'em', 'til', 'till', 'cause', 'bout', 'round', 'n', 'neath'))

_TAG = r"""<(?:[^"'<>]|"[^"]*"|'[^']*')*>"""
_TOKEN_RE = re.compile(
    r'(<!--.*?-->|<script\b.*?</script\s*>|<style\b.*?</style\s*>|' + _TAG + ')', re.S | re.I)
_NAME_RE = re.compile(r'<(/?)([a-zA-Z][\w:-]*)')
_VOID = frozenset(('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
                   'source', 'track', 'wbr'))
# Tags that sit inside a line of words: a quotation can open before a link
# and close after it, so they do not end the run of words being read.
_INLINE = frozenset(('a', 'abbr', 'b', 'bdi', 'cite', 'del', 'em', 'i', 'ins', 'mark', 'q', 's', 'small',
                     'span', 'strong', 'sub', 'sup', 'time', 'u', 'wbr', 'tspan'))
_KEEP_TAGS = frozenset(('pre', 'code', 'kbd', 'samp', 'textarea', 'blockquote'))
_KEEP_CLASSES = frozenset(('transcript', 'household-table', 'household-answers'))
_CLASS_RE = re.compile(r"""\sclass=(?:"([^"]*)"|'([^']*)')""")
_LANG_RE = re.compile(r"""\slang=["']?([\w-]*)""")
_POPUP_RE = re.compile(r"""(\sdata-popup=)("[^"]*"|'[^']*')""")

# The words of a page's data (JSON): these keys hold text a script shows as
# it stands (a title, a caption, a name, a line about someone).
_DATA_RE = re.compile(
    r'"(c|n|nt|r|name|full|title|label|line|within|caption|text|detail|rel|words|life)":(\s?)"((?:[^"\\]|\\.)*)"')
# A name with its page's address after it: ["Thomas Hartley", "../persons/..."].
_PAIR_RE = re.compile(r'\["((?:[^"\\]|\\.)*)"(?=,\s?"[^"]*\.html)')
_SPACE_ENTITY_RE = re.compile(r'&(?:nbsp|#160|mdash|ndash|ldquo|lsquo);$')


def curl(text: str, keep: str = '') -> str:
    """`text` with its straight quotation marks and apostrophes curled:
    `curl("Thomas's \\"Freight\\"")` is `Thomas’s “Freight”`. A run of words
    is judged whole, since only what follows tells an opening quotation mark
    from the apostrophe of a missing letter."""
    if "'" not in text and '"' not in text:
        return text
    out = list(text)
    n = len(text)
    open_double = open_single = False
    for i, ch in enumerate(text):
        if ch == '\u201c':
            open_double = True
        elif ch == '\u201d':
            open_double = False
        if ch not in '\'"':
            continue
        before = out[i - 1] if i else ' '
        if before == ';' and _SPACE_ENTITY_RE.search(text[max(0, i - 7):i]):
            before = ' '
        after = text[i + 1] if i + 1 < n else ' '
        at_start = before.isspace() or before in '([{/\u2013\u2014-\u201c\u2018'
        if ch == '"':
            if before.isdigit() and (not open_double or re.search(r"\d'\s?\d+$", text[max(0, i - 8):i])):
                continue                                    # 12", 5'10"
            if at_start and after.isspace():
                if open_double and not before.isspace():
                    out[i], open_double = '\u201d', False
                continue                                    # a mark standing alone
            if at_start and not (open_double and before in '\u2013\u2014-'):
                out[i], open_double = '\u201c', True
            else:
                out[i], open_double = '\u201d', False
            continue
        if before.isalnum() and after.isalpha() and not before.isdigit():
            out[i] = '\u2019'                               # O'Brien, don't
        elif before.isdigit():
            if re.match(r's\b', text[i + 1:]):
                out[i] = '\u2019'                           # the 1880's
            elif open_single and not after.isalnum():
                out[i], open_single = '\u2019', False
            continue                                        # else 6' tall, 5'10
        elif at_start and not after.isspace():
            word = re.match(r"[A-Za-z]+|\d+", text[i + 1:])
            word = word.group(0) if word else ''
            if (re.match(r'\d\d(?:s\b|\b)', text[i + 1:]) or word.lower() in _ELISIONS
                    or not _closes(text, i + 1)):
                out[i] = '\u2019'
            else:
                out[i], open_single = '\u2018', True
        elif at_start:
            continue
        else:
            out[i], open_single = '\u2019', False
    return ''.join(out)


def _closes(text: str, start: int) -> bool:
    """Is there a mark after `start` that could close a single quotation:
    one after a word, with no letter following it?"""
    for m in re.finditer("'", text[start:]):
        i = start + m.start()
        if i > start and not text[i - 1].isspace() and not text[i + 1:i + 2].isalnum():
            return True
    return False


def curl_data(text: str) -> str:
    """A data file or a page's JSON with the words it shows curled; its
    addresses, ids and search words stay as they are (`_DATA_RE`)."""
    if "'" not in text and '\\"' not in text and '\\u0027' not in text and '\\u0022' not in text:
        return text

    def curled(raw: str) -> str | None:
        if "'" not in raw and '\\' not in raw:
            return None
        try:
            words = json.loads(f'"{raw}"')
        except ValueError:
            return None
        # A value that is markup is read as a page is, so a link in it holds.
        new = curl_page(words) if '<' in words else curl(words)
        if new == words:
            return None
        # The same guards against closing a <script> as the writer's own.
        return (json.dumps(new, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e')
                .replace('&', '\\u0026').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
                .replace("'", '\\u0027'))

    def keyed(m: re.Match) -> str:
        new = curled(m.group(3))
        return m.group(0) if new is None else f'"{m.group(1)}":{m.group(2)}{new}'

    def paired(m: re.Match) -> str:
        new = curled(m.group(1))
        return m.group(0) if new is None else '[' + new
    return _PAIR_RE.sub(paired, _DATA_RE.sub(keyed, text))


def _curl_popup(tag: str) -> str:
    """A tag whose photo pop-up data (`data-popup`) holds a caption."""
    def one(m: re.Match) -> str:
        data = html.unescape(m.group(2)[1:-1])
        new = curl_data(data)
        return m.group(0) if new == data else f'{m.group(1)}"{html.escape(new, quote=True)}"'
    return _POPUP_RE.sub(one, tag)


def _kept_whole(tag: str, name: str) -> bool:
    """Does this opening tag begin words that stay as they were typed?"""
    if name in _KEEP_TAGS or 'data-verbatim' in tag:
        return True
    m = _CLASS_RE.search(tag)
    if m and _KEEP_CLASSES.intersection((m.group(1) or m.group(2) or '').split()):
        return True
    m = _LANG_RE.search(tag) if name != 'html' else None
    return bool(m and m.group(1) and not m.group(1).lower().startswith('en'))


def curl_page(page: str) -> str:
    """A finished page (or a piece of one) with the words a reader sees
    curled, and everything named at the top of this file left alone."""
    parts = _TOKEN_RE.split(page)
    out = list(parts)
    run: list[int] = []         # the pieces of words being read as one run
    keep: list[str] = []        # open tags inside words that stay as typed

    def flush() -> None:
        # The run's words joined, curled as one, and put back piece by piece.
        if any(_STRAIGHT_RE.search(parts[i]) for i in run):
            plain = [_STRAIGHT_RE.sub(lambda m: _ENTITY.get(m.group(0), m.group(0)), parts[i]) for i in run]
            done = curl(''.join(plain))
            at = 0
            for i, words in zip(run, plain):
                new = done[at:at + len(words)]
                at += len(words)
                if new != words:
                    # A mark left straight goes back as the page had it.
                    marks = iter(_STRAIGHT_RE.findall(parts[i]))
                    out[i] = ''.join(
                        (lambda was: was if new[k] in '\'"' else new[k])(next(marks)) if c in '\'"' else c
                        for k, c in enumerate(words))
        run.clear()

    for i, part in enumerate(parts):
        if i % 2 == 0:
            if part and not keep:
                run.append(i)
            continue
        if part.startswith('<!--'):
            continue
        m = _NAME_RE.match(part)
        if m is None:
            continue
        name = m.group(2).lower()
        if name in ('script', 'style'):
            if name == 'script' and 'json' in part[:part.index('>')]:
                head = part.index('>') + 1
                out[i] = part[:head] + curl_data(part[head:])
            continue
        closing = bool(m.group(1))
        if keep:
            if name not in _VOID and not part.endswith('/>'):
                if closing:
                    # Back to the tag this closes; a stray one is passed over.
                    if name in keep:
                        while keep.pop() != name:
                            pass
                else:
                    keep.append(name)
            continue
        if not closing and name not in _VOID and not part.endswith('/>') and _kept_whole(part, name):
            flush()
            keep.append(name)
            continue
        if ' data-popup=' in part:
            out[i] = _curl_popup(part)
        if name not in _INLINE:
            flush()
    flush()
    return ''.join(out)
