"""Book punctuation on the finished pages: curly quotation marks and
apostrophes in place of the typewriter's.

What a relative sees: "Thomas’s own work" set as a book sets it, on every page
of the site. What the owner keeps: his records, which are never touched. The
marks are turned as a page or a list file is written, on the words a reader
sees and nothing else:

- never inside a tag, so links, attributes and class names stay as they are
  (but for the few attributes whose words a script prints: `_SHOWN_RE`);
- never in scripts, styles, code or form fields;
- never in words copied from a record, which stay exactly as they were typed
  (SPEC §4: transcripts are kept word for word): a transcription, a block
  quotation, a census answer, the name as the record prints it, and any
  element marked `data-verbatim`;
- never in text marked as another language, whose quotation marks differ;
- never inside a web or e-mail address, printed on the page or not;
- never on feet, inches, minutes and seconds (5'10", a 3½" x 5½" card), which
  stay straight.

Exports (WikiTree, GEDCOM, packets) do not come through here.

Pure functions only; `site.py` calls `curl_page` for a page and `curl_words`
for a list file (`curl_data` reads the data a page carries).
"""
from __future__ import annotations

import html
import json
import re

_STRAIGHT_RE = re.compile(r"""['"]|&(?:#39|#x27|apos|#34|#x22|quot);""")
_ENTITY = {'&#39;': "'", '&#x27;': "'", '&apos;': "'", '&#34;': '"', '&#x22;': '"', '&quot;': '"'}

# Words that can begin with an apostrophe standing for missing letters. The
# mark opens a quotation when its partner comes later ('Cause of death', 'Till
# we meet again'); alone it stands for the letters ('cause he was tired).
# Years are read so too ('49). A plural's own mark further on (the Hartleys'
# farm) is nobody's partner; after a dropped letter it is only known for one by
# the word before it, since a title can end so ('Twas the night before
# Christmas' she read).
_ELISIONS = frozenset(('tis', 'twas', 'twere', 'twill', 'til', 'till', 'cause', 'bout', 'round', 'neath'))
# A mark before one of these is never a quotation's, whatever comes later: van
# 't Hooft, 's-Gravenhage, rock 'n' roll, give 'em. Not an initial ('T. E.
# Hartley'), nor the letter itself ('t').
_NEVER_OPENS_RE = re.compile(r"(?:em|[nN])\b(?!\.)|[st]\b(?!['.])")
_WORD_RE = re.compile(r"\d\ds?\b|[A-Za-z]+")

# Addresses: https://example.org/o'brien, example.org/o'brien, o'brien@example.org.
# A mark that ends one, with a full stop or a bracket, belongs to the sentence.
_ADDRESS_RE = re.compile(
    r'(?:[a-z][a-z0-9+.-]*://|www\.)(?:="[^\s<>"]*"|[^\s<>"])+'
    r'|(?<![\w@./-])(?:[\w-]+\.)+[a-z]{2,}/[^\s<>"]*'
    r"|(?<![\w.+-])[\w.+-]+(?:'[\w.+-]+)*@[\w-]+(?:\.[\w-]+)+", re.I)
_AFTER_ADDRESS_RE = re.compile(r"[.,;:!?)\]}'\u2019\u201d]+$")

# What stands before a mark that closes a quotation or measures: a year closes
# it, and inches after feet measure.
_YEAR_RE = re.compile(r'(?<![\d.,])(?:1\d|20)\d\d$')
_FEET_RE = re.compile(r"\d'\s?(?:\d+(?:\s\d+/\d+)?)?[\u00bc-\u00be\u2150-\u215e]?$")
# A plural's own apostrophe, with the word it belongs to after it: Hartleys' farm.
_PLURAL_RE = re.compile(r"s'\s+[^\W\d_]", re.I)
_WHOSE_RE = re.compile(r"\b(?:the|their|his|her|our|my|both|all|two|three|four)\s+[^\W\d_]+$", re.I)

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
_KEEP_INLINE = _INLINE | {'code', 'kbd', 'samp'}
_KEEP_CLASSES = frozenset(('transcript', 'household-table', 'household-answers'))
_CLASS_RE = re.compile(r"""\sclass=(?:"([^"]*)"|'([^']*)')""")
_LANG_RE = re.compile(r"""\slang=["']?([\w-]*)""")
# The attributes a script prints words from: the photo pop-up's data and its
# name, the name of a filter's choice or of a page of a scan, and the site's
# own name, at the foot of a printed or saved chart.
_SHOWN_RE = re.compile(
    r"""(\sdata-(popup|popup-title|gallery-title|label|archive)=)("[^"]*"|'[^']*')""")

# The words of a page's data (JSON): these keys hold text a script shows as
# it stands (a title, a caption, a name, a line about someone).
_DATA_RE = re.compile(
    r'"(c|n|nt|r|name|full|title|label|line|within|caption|text|detail|rel|words|life)":(\s?)"((?:[^"\\]|\\.)*)"')
# A name with its page's address after it: ["Thomas Hartley", "../persons/..."].
_PAIR_RE = re.compile(r'\["((?:[^"\\]|\\.)*)"(?=,\s?"[^"]*\.html)')
# A text of a list file that is an address: a page's, a picture's, in the
# owner's preview the picture's own path.
_PLACE_RE = re.compile(r'(?:https?:|file:|mailto:|data:|\.{0,2}/|#)\S'
                       r'|\S+\.(?:html?|jpe?g|png|gif|webp|svg|tiff?|pdf|js|css|mp3|m4a|wav|mp4)(?:[?#]\S*)?$', re.I)
_SPACE_ENTITY_RE = re.compile(r'&(?:nbsp|#160|mdash|ndash|ldquo|lsquo);$')


class Typed(str):
    """Words copied from a record (a clipping's first lines), which a list
    file holds exactly as they were typed."""


def _number(ch: str) -> bool:
    """A digit, or a fraction typed as one sign (the ½ of 3½")."""
    return ch.isdigit() or '\u00bc' <= ch <= '\u00be' or '\u2150' <= ch <= '\u215e'


def _before(text: str, i: int) -> str:
    """What stands before the mark at `i`; a space the page writes as an
    entity, or an opening mark written so, reads as a space."""
    if not i:
        return ' '
    if text[i - 1] == ';' and _SPACE_ENTITY_RE.search(text[max(0, i - 7):i]):
        return ' '
    return text[i - 1]


def _opens(before: str) -> bool:
    """Can a mark with `before` in front of it open a quotation?"""
    return before.isspace() or before in '([{/\u2013\u2014-\u201c\u2018'


def _stands(text: str, i: int) -> str:
    """How the mark at `i` stands among the words: 'in' one (O'Brien, the
    1880's), 'before' one, 'after' one, or '' alone. Marks together face
    the way the first of them does."""
    while i and text[i - 1] in '\'"':
        i -= 1
    before, after = _before(text, i), text[i + 1:i + 2] or ' '
    if before.isalnum() and after.isalpha():
        return 'in'
    if _opens(before) and not after.isspace():
        return 'before'
    return '' if before.isspace() or after.isalnum() else 'after'


def _has_partner(text: str, i: int, typed: set[int], in_double: bool) -> bool:
    """Does the mark at `i`, before a word that may only be missing its first
    letters, or a year, open a quotation: is there a mark further on to close
    it? Not one that closes a quotation opened in between, nor one past the
    end of the double quotation around them."""
    year = text[i + 1].isdigit()
    between = 0
    for m in re.finditer('[\'"\u201d]', text[i + 1:]):
        j = i + 1 + m.start()
        stands = _stands(text, j)
        if j in typed or stands not in ('before', 'after'):
            continue
        if text[j] != "'":
            if in_double and stands == 'after':
                return False
        elif stands == 'before':
            between += not _NEVER_OPENS_RE.match(text, j + 1)
        elif not (_PLURAL_RE.match(text, j - 1) and (year or _WHOSE_RE.search(text[max(0, j - 40):j]))):
            if not between:
                return True
            between -= 1
    return False


def _closes(text: str, i: int, typed: set[int]) -> bool:
    """Is there a mark after the one at `i` that could close a quotation?"""
    return any(j not in typed and _stands(text, j) == 'after'
               for j in (i + 1 + m.start() for m in re.finditer("'", text[i + 1:])))


def _ends_quotation(text: str, i: int, typed: set[int]) -> bool:
    """Does the mark at `i`, after a number and inside a quotation, close it
    ("the class of 1880") or measure (a "12" board")? A year is never a
    measurement and inches after feet always are; else the next mark of its
    kind tells: one that closes is the quotation's own."""
    said = text[max(0, i - 16):i]
    if _YEAR_RE.search(said):
        return True
    if text[i] == '"' and _FEET_RE.search(said):
        return False
    for m in re.finditer('["\u201c\u201d]' if text[i] == '"' else "'", text[i + 1:]):
        j = i + 1 + m.start()
        stands = _stands(text, j)
        if j in typed or stands not in ('before', 'after') or _PLURAL_RE.match(text, j - 1):
            continue
        return stands == 'before'
    return True


def _typed_marks(text: str) -> set[int]:
    """Where the marks inside web and e-mail addresses are."""
    if '/' not in text and '@' not in text and 'www.' not in text.lower():
        return set()
    out: set[int] = set()
    for m in _ADDRESS_RE.finditer(text):
        address = _AFTER_ADDRESS_RE.sub('', m.group(0))
        if "'" in m.group(0)[len(address):] and not any(
                _stands(text, k.start()) == 'before' for k in re.finditer("'", text[:m.start()])):
            address = m.group(0)       # no quotation around it for the mark to close
        out.update(m.start() + k for k, ch in enumerate(address) if ch in '\'"')
    return out


def curl(text: str) -> str:
    """`text` with its straight quotation marks and apostrophes curled:
    `curl("Thomas's \\"Freight\\"")` is `Thomas’s “Freight”`. A run of words
    is judged whole, since only what follows tells an opening quotation mark
    from the apostrophe of a missing letter."""
    if "'" not in text and '"' not in text:
        return text
    out = list(text)
    typed = _typed_marks(text)
    open_double = open_single = False
    for i, ch in enumerate(text):
        if ch == '\u201c':
            open_double = True
        elif ch == '\u201d':
            open_double = False
        if ch not in '\'"' or i in typed:
            continue
        before = out[i - 1] if i else ' '
        if before == ';':
            before = _before(text, i)
        after = text[i + 1:i + 2] or ' '
        at_start = _opens(before)
        if ch == '"':
            if _number(before) and not (open_double and _ends_quotation(text, i, typed)):
                continue                                    # 12", 5'10", 3½"
            if at_start and after.isspace():
                if open_double and not before.isspace():
                    out[i], open_double = '\u201d', False
                continue                                    # a mark standing alone
            if at_start and not (open_double and before in '\u2013\u2014-'):
                out[i], open_double = '\u201c', True
            else:
                out[i], open_double = '\u201d', False
            continue
        if _number(before):
            if re.match(r's\b', text[i + 1:]):
                out[i] = '\u2019'                           # the 1880's
            elif open_single and not after.isalnum() and _ends_quotation(text, i, typed):
                out[i], open_single = '\u2019', False
            continue                                        # else 6' tall, 5'10
        if before == "'" and _number(text[i - 2:i - 1] or ' '):
            continue                                        # 8'' for eight inches
        if before.isalnum() and after.isalpha():
            out[i] = '\u2019'                               # O'Brien, don't
        elif at_start and not after.isspace():
            word = _WORD_RE.match(text, i + 1)
            missing = word and (word.group(0)[0].isdigit() or word.group(0).lower() in _ELISIONS)
            if _NEVER_OPENS_RE.match(text, i + 1):
                opens = False                               # van 't Hooft
            elif missing:
                opens = not open_single and _has_partner(text, i, typed, open_double)
            else:
                opens = _closes(text, i, typed)
            out[i] = '\u2018' if opens else '\u2019'
            open_single = open_single or opens
        elif not at_start or (open_single and not before.isspace()):
            out[i], open_single = '\u2019', False
    return ''.join(out)


def curl_data(text: str) -> str:
    """The data a page carries (JSON) with the words it shows curled; its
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


def curl_words(value):
    """A list file's data (`data/`: names, titles, captions, places, in
    whatever lists and keys) with every text in it curled, but for the
    addresses of its pages and pictures and the words that are `Typed`."""
    if isinstance(value, str):
        if ("'" not in value and '"' not in value) or isinstance(value, Typed) or _PLACE_RE.match(value):
            return value
        # A value that is markup is read as a page is, so a link in it holds.
        return curl_page(value) if '<' in value else curl(value)
    if isinstance(value, dict):
        return {k: curl_words(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [curl_words(v) for v in value]
    return value


def _curl_shown(tag: str) -> str:
    """A tag with the words a script prints from it curled (`_SHOWN_RE`)."""
    def one(m: re.Match) -> str:
        words = html.unescape(m.group(3)[1:-1])
        new = curl_data(words) if m.group(2) == 'popup' else curl(words)
        return m.group(0) if new == words else f'{m.group(1)}"{html.escape(new, quote=True)}"'
    return _SHOWN_RE.sub(one, tag)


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
        # Words kept as typed inside the line (-1) are one sign in it.
        if any(i >= 0 and _STRAIGHT_RE.search(parts[i]) for i in run):
            plain = [_STRAIGHT_RE.sub(lambda m: _ENTITY.get(m.group(0), m.group(0)), parts[i])
                     if i >= 0 else '\ufffc' for i in run]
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
            if name in _KEEP_INLINE:
                run.append(-1)
            else:
                flush()
            keep.append(name)
            continue
        if ' data-' in part:
            out[i] = _curl_shown(part)
        if name not in _INLINE:
            flush()
    flush()
    return ''.join(out)
