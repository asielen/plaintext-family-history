"""
site_slots.py - one page render, filled in for either site.

What the owner gains: the family site and his own preview are two copies
of mostly the same pages. Where they differ on a page that shows nothing
private (the footer's note, a date in words or as he typed it), the page
can be worked out once and each copy made from it by filling in a few
marked places. That is how `fha site --both` (issue #746 item 4c,
`site_both`) builds both sites in one run; in a build of one site it
changes no page.

How: where a page would say one thing on the shared site and another in
the preview, the builder asks this table for a slot (`SlotTable.slot`)
instead of choosing by site. The table hands back a marker, a short run of
letters and digits that no record's words can hold (it carries a random
number drawn for this build), and keeps each site's exact text for it.
When the page is rendered, `fill` replaces every marker with the text for
the site being written. A marker is plain ASCII letters and digits, so the
page's own escaping (HTML, a URL, JSON) leaves it whole wherever it lands.

A table keeps the texts of the build's own site, and of any other site it
is asked to keep (`sites`). A build for one site keeps only its own: each
slot is filled in with the words the page always had, so the page is the
same, byte for byte. A table that keeps both sites is how a page rendered
once is filled in for both.

Rules that keep the shared site safe:

- Each site's text for a slot is worked out by that site's own code from
  the slot's inputs (a date's stored form, nothing more); the shared text
  never comes from anything the preview worked out. The shared fill reads
  only shared texts.
- A slot made without a site's text can never be filled for that site:
  `fill` raises rather than guess.
- A marker left in a page after filling stops the page from being written
  (`check_filled`), so a marker never reaches either site.

Rules that keep each copy right:

- Every text is the exact text that lands in the page. A plain string must
  read the same escaped as not (no `&`, `<`, `>` or quotes), so it lands
  the same in every place a page can put it; anything else is passed as
  Markup by its caller.
- A page reads a slot's words only through `derive` (words worked out
  from slotted words, for each site) or `settle` (the own site's words,
  for a choice), never by looking at the marker.
- Where a slot cannot be made (a text breaks the first rule, or one site
  has words and the other none, which a page would test), the page keeps
  its own site's words and a miss is counted (`misses`). The own words
  then also carry a slot with no text for the other sites, so filling
  that page for another site fails instead of being wrong.
- Every miss is also added to `counted`, which is never reset. In
  `fha site --both` a page whose build moved `counted` read something
  that differs between the sites, so the preview builds that page itself.
  Reads made while one site's own words are worked out (`within`) are
  that site's alone and do not count.
"""

from __future__ import annotations

import re
import secrets
from html import escape
from typing import Callable, Mapping

SHARED = 'shared'
LINKED = 'linked'
SITES = (SHARED, LINKED)

# Any marker of any build: "fhaslot", the build's 16 hex digits, "n", the
# slot's number, "z". Matched without regard to case, so a marker a filter
# changed the case of is still caught as left over.
_ANY_MARKER = re.compile(r'fhaslot[0-9a-f]{16}n\d+z', re.IGNORECASE)


class LeftoverSlot(RuntimeError):
    """A page still holds a slot marker after filling."""


class MissingSlotText(RuntimeError):
    """A page is filled for a site whose text one of its slots never got."""


class CrossedSites(RuntimeError):
    """Working out another site's words tried to write into the build's own
    site (`fha site --both`). Nothing is written. Inside a slot (`SlotTable.slot`)
    it is a miss: the own site's words stand, the page is written for the own
    site, and it is never filled in for the other. Anywhere else (a block, a
    choice, a derived or decided value) the page fails and is not written."""


def _is_markup(value) -> bool:
    """True for a Markup string (one that says it is already HTML)."""
    return hasattr(value, '__html__')


def _lands_as_is(value) -> bool:
    """True for a text that lands in a page the same wherever it is put:
    Markup, or a plain string escaping leaves alone."""
    return _is_markup(value) or escape(str(value), quote=True) == str(value)


def find_marker(text: str) -> str | None:
    """The first slot marker of any build in `text`, or None."""
    m = _ANY_MARKER.search(text)
    return m.group(0) if m else None


def check_filled(text: str, where: str = 'page') -> str:
    """`text`, after making sure it holds no slot marker; raises
    `LeftoverSlot` naming `where` otherwise."""
    found = find_marker(text)
    if found is not None:
        # The marker itself is never repeated: a message is kept and shown.
        raise LeftoverSlot(f'{where} still holds an unfilled slot')
    return text


def fill_value(value, fill: Callable[[str], str]):
    """`value` (a page value: text, or dicts and lists of them) with `fill`
    applied to every string in it, Markup kept as Markup. For a value kept
    past the page that made it (the build record), which must carry words,
    never a marker."""
    if isinstance(value, str):
        filled = fill(value)
        return type(value)(filled) if _is_markup(value) else filled
    if isinstance(value, dict):
        return {k: fill_value(v, fill) for k, v in value.items()}
    if isinstance(value, list):
        return [fill_value(v, fill) for v in value]
    if isinstance(value, tuple):
        return tuple(fill_value(v, fill) for v in value)
    if isinstance(value, (set, frozenset)):
        return type(value)(fill_value(v, fill) for v in value)
    return value


class SlotTable:
    """The slots of one build. `own` is the site the build writes; `sites`
    are the other sites whose text each slot also keeps. One table per
    build: a slot made on one page may be filled on another, the same way
    the words it stands for could be reused there."""

    def __init__(self, own: str, sites: tuple[str, ...] = (),
                 nonce: str | None = None) -> None:
        kept = tuple(dict.fromkeys((own,) + tuple(sites)))
        for site in kept:
            if site not in SITES:
                raise ValueError(f'unknown site {site!r}')
        self.own = own
        self.sites = kept
        self.nonce = nonce or secrets.token_hex(8)
        if not re.fullmatch(r'[0-9a-f]{16}', self.nonce):
            raise ValueError('a slot nonce is 16 lowercase hex digits')
        self._prefix = f'fhaslot{self.nonce}n'
        self._marker = re.compile(re.escape(self._prefix) + r'(\d+)z')
        self._texts: list[dict[str, str]] = []
        self._by_words: dict[tuple, str] = {}
        # Places a slot could not be made (see the module's rules), since
        # the last `take_misses`.
        self.misses = 0
        # Every miss this table ever counted, never reset: a page reads it
        # before and after to learn whether anything it did counted one
        # (`fha site --both`, `site_both`).
        self.counted = 0
        # Which site's own words are being worked out right now, innermost
        # last (`within`): words worked out for one site are that site's
        # alone, so nothing read while they are worked out for the build's
        # own site counts as a miss.
        self.context: list[str] = []
        # Called as `enter(site)` for a context manager around each site's
        # words (the builder puts the preview's warnings aside there).
        self.enter: Callable | None = None
        # When a list, why each miss was counted (for tests and measuring).
        self.why: list[str] | None = None

    def count(self, why: str = '') -> None:
        """Count one miss: the page cannot be filled in for the other
        sites."""
        self.misses += 1
        self.counted += 1
        if self.why is not None:
            self.why.append(why)

    def counting(self) -> bool:
        """Does a read that differs between the sites count as a miss right
        now? Not in a build that keeps one site, and not while the own
        site's words are worked out (they are that site's alone)."""
        return len(self.sites) > 1 and not (self.context and self.context[-1] == self.own)

    def within(self, site: str, fn: Callable[[], object]):
        """`fn()` worked out as `site`'s own words (`context`)."""
        self.context.append(site)
        try:
            if self.enter is not None:
                with self.enter(site):
                    return fn()
            return fn()
        finally:
            self.context.pop()

    def _inside(self) -> str | None:
        """The site whose words are being worked out right now, or None at
        a page's own level. Inside one site's words, a slot, block, choice
        or derived value is that site's alone: only its words are worked
        out, so nothing the other site's rules do (a picture made for the
        family site) runs as part of the preview's words."""
        return self.context[-1] if self.context else None

    def slot(self, texts: Mapping[str, Callable[[], object]]):
        """A marker standing for `texts` (site -> a function giving that
        site's exact text). Every kept site's function is called, the own
        site's first, each time: whatever it notes about the page (a
        picture it made, a file it read) is noted for this page too. The
        same words on every site give the same marker. Inside one site's own
        words (`_inside`) only that site's function runs, and its text comes
        back as it is, with no marker.

        The marker comes back as Markup when the own text is Markup, so the
        page treats it as it would have treated the text. No marker is made
        when the own text is empty or None (a page tests it for whether to
        show a line at all), nor when every kept site has the same words:
        the own text comes back as it was given. A text that cannot be a
        slot is a miss (see the module's rules)."""
        for site in self.sites:
            if site not in texts:
                raise ValueError(f'a slot needs the {site} text')
        here = self._inside()
        if here is not None:
            return texts[here]()
        own_raw = self.within(self.own, texts[self.own])
        own_value = '' if own_raw is None else own_raw
        got = {self.own: own_value}
        for site in self.sites[1:]:
            try:
                value = self.within(site, texts[site])
            # Words worked out from a miss, or that tried to write into the
            # own site: that page is never filled in for this site.
            except MissingSlotText:
                return self._miss(own_value) if str(own_value) else self._miss(own_raw)
            except CrossedSites:
                why = 'slot: crossed sites'
                return self._miss(own_value, why) if str(own_value) else self._miss(own_raw, why)
            got[site] = '' if value is None else value
        words = {site: str(v) for site, v in got.items()}
        if not words[self.own]:
            if any(words.values()):
                self._miss(own_value, 'slot: words on one site only')
            return own_raw
        if len(words) > 1 and len(set(words.values())) == 1:
            return own_raw
        if not all(_lands_as_is(v) for v in got.values()) or not all(words.values()):
            return self._miss(own_value, 'slot: words cannot be a slot') if len(words) > 1 else own_raw
        found = tuple(sorted(words.items()))
        marker = self._by_words.get(found)
        if marker is None:
            marker = self._by_words[found] = self._new(words)
        return type(own_value)(marker) if _is_markup(own_value) else marker

    def block(self, texts: Mapping[str, Callable[[], object]]):
        """A marker for a block of a page that one site has and the other
        does not (the owner's Named and Status columns), or a piece of a
        tag only one site writes: `texts` as for `slot`, where a site's
        text may be empty. Unlike `slot`, a marker is made even for empty
        words, so the page must only print it, never test it. Each text
        must land as it is (Markup, or a plain string escaping leaves
        alone): one that does not raises, since a block has no own words
        to fall back on. A block's words may hold other slots: `fill`
        fills those in for the same site. Inside one site's own words
        (`_inside`) only that site's text is worked out, and comes back with
        no marker."""
        for site in self.sites:
            if site not in texts:
                raise ValueError(f'a block needs the {site} text')
        here = self._inside()
        if here is not None:
            value = texts[here]()
            value = '' if value is None else value
            if not _lands_as_is(value):
                raise ValueError(f'the {here} text of a block must be HTML')
            return value
        words = {}
        for site in self.sites:
            value = self.within(site, texts[site])
            value = '' if value is None else value
            if not _lands_as_is(value):
                raise ValueError(f'the {site} text of a block must be HTML')
            words[site] = str(value)
        found = tuple(sorted(words.items()))
        marker = self._by_words.get(found)
        if marker is None:
            marker = self._by_words[found] = self._new(words)
        return marker

    def choose(self, answers: Mapping[str, Callable[[], object]]):
        """The own site's answer where the sites make a different choice
        (show a line or not; how big a picture is drawn): `answers` is site
        -> a function giving that site's answer. When another kept site
        answers otherwise, that page cannot be filled in for it: a miss.
        Inside one site's own words (`_inside`) only that site's answer is
        worked out, and it is the answer."""
        for site in self.sites:
            if site not in answers:
                raise ValueError(f'a choice needs the {site} answer')
        here = self._inside()
        if here is not None:
            return answers[here]()
        own = self.within(self.own, answers[self.own])
        if any(self.within(site, answers[site]) != own for site in self.sites[1:]):
            self.count('choice')
        return own

    def flag(self, value: bool) -> 'SiteFlag':
        """`value` (is this the owner's preview?) as a page's template reads
        it: each time a template asks, the answer is a choice the other
        kept sites would make the other way, so a miss (`SiteFlag`)."""
        return SiteFlag(self, value)

    def derive(self, name: str, fn: Callable[..., object], *args):
        """`fn(*args)` where an argument may hold slots: words a page works
        out from slotted words (the date under a line, unless the line
        already says it) are worked out for each site from that site's own
        words, and are a slot in turn. `fn` must depend on its arguments
        alone, which must be strings or None, and `name` must say what it
        works out. With no slot in the arguments it is just `fn(*args)`.
        Inside one site's own words (`_inside`) it is `fn` read with that
        site's words alone, not a slot."""
        if not any(isinstance(a, str) and self._prefix in a for a in args):
            return fn(*args)
        here = self._inside()
        if here is not None:
            return fn(*(fill_value(a, lambda t: self.fill(t, here, name)) for a in args))

        def for_site(site: str) -> Callable[[], object]:
            return lambda: fn(*(fill_value(a, lambda t: self.fill(t, site, name)) for a in args))
        return self.slot({s: for_site(s) for s in self.sites})

    def decide(self, fn: Callable[..., object], *args):
        """`fn(*args)` read with the own site's words in every slot of the
        arguments, for a choice a page makes by reading them (is this the
        record's own date? is this picture already on the page?). When the
        build keeps other sites and their words give another answer, that
        page cannot be filled in for them: a miss. Inside one site's own
        words (`_inside`) it is read with that site's words alone."""
        def answer(site: str):
            return self.within(site, lambda: fn(
                *(fill_value(a, lambda t: self.fill(t, site)) for a in args)))
        here = self._inside()
        if here is not None:
            return answer(here)
        own = answer(self.own)
        if len(self.sites) > 1 and any(isinstance(a, str) and self._prefix in a for a in args):
            for site in self.sites[1:]:
                try:
                    differs = answer(site) != own
                except MissingSlotText:
                    differs = True
                if differs:
                    self.count('decided')
                    break
        return own

    def settle(self, text: str) -> str:
        """`text` with the own site's words in, for a choice a page makes by
        reading them (`decide`)."""
        return self.decide(lambda t: t, text)

    def take_misses(self) -> int:
        """Misses since the last call (a page's count, when called once a
        page)."""
        n, self.misses = self.misses, 0
        return n

    def fill(self, text: str, site: str | None = None, where: str = 'page') -> str:
        """`text` with every marker of this table replaced by `site`'s text
        (the own site by default), then checked for any marker left over.
        Raises `MissingSlotText` for a slot without that site's text, and
        `LeftoverSlot` for a marker this table did not make."""
        site = site or self.own
        if site not in SITES:
            raise ValueError(f'unknown site {site!r}')

        def put(m: re.Match) -> str:
            n = int(m.group(1))
            if n >= len(self._texts):
                raise LeftoverSlot(f'{where} still holds an unfilled slot')
            texts = self._texts[n]
            if site not in texts:
                raise MissingSlotText(f'{where} cannot be filled in for the {site} site')
            return texts[site]

        # A block's words may hold slots of their own (a table's rows in the
        # family site's half of a page): filled in turn, for the same site.
        # Every marker stands for words made before it, so this ends.
        for _depth in range(len(self._texts) + 1):
            if self._prefix not in text:
                break
            text = self._marker.sub(put, text)
        return check_filled(text, where)

    def _new(self, words: dict[str, str]) -> str:
        """A new marker for `words` (site -> text)."""
        self._texts.append(words)
        return f'{self._prefix}{len(self._texts) - 1}z'

    def _miss(self, own_value, why: str = 'slot'):
        """The own words where a slot could not be made, counted. Words
        that are not empty also carry a slot with no text for any other
        site, so that page is never filled in for one; empty words cannot
        (a page tests them), and only the count tells."""
        self.count(why)
        if own_value is None or not str(own_value):
            return own_value
        stop = self._new({self.own: ''})
        if _is_markup(own_value):
            return own_value + type(own_value)(stop)
        return own_value + stop


class SiteFlag:
    """Whether a page is the owner's preview, as its template reads it
    (`{% if linked %}`). It answers as the build's own site does; when the
    table keeps another site, every question counts a miss, since the other
    site's answer is the other one. A page whose template still chooses by
    site is never filled in for the other site: the choice is the one
    place it cannot be. `owner_only` blocks are the way out."""

    __slots__ = ('_table', '_value')

    def __init__(self, table: SlotTable, value) -> None:
        self._table = table
        # Another flag is taken as it is: reading it would count.
        self._value = value._value if isinstance(value, SiteFlag) else bool(value)

    def __bool__(self) -> bool:
        if self._table.counting():
            self._table.count('linked flag')
        return self._value

    def __repr__(self) -> str:
        return f'SiteFlag({self._value})'
