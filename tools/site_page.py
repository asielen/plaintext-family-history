"""
site_page.py - `fha site page`: put one corrected page on the site now
(TOOLING §12, "Updating one page, and a stopped quick build").

What the owner gains: he reviews a record or finds a cousin and sees the page
in minutes, however large the archive, and does the lists, charts and search
once, at the end, with `fha site`.

    fha site page p-de957bcda1            that person, and every page that shows
                                          them and is out of date
    fha site page s-2b4c81e09f p-...      several at once
    fha site page p-... --page-only       the named pages only

The command asks the quick build what is out of date (`plan_changed_build`)
and builds the part of it the named records reach. A page may link a record
whose own page is not there yet: that page is built too, and the one linking
it again after it, so no page counts or links a record it cannot show. The same
holds for a corrected record whose facts a named page shows (`_facts_from`). The
shared pages (lists, charts, family, story and photo pages, search) are left
for the next `fha site`, which knows what this changed (`site_touched`). A
shared folder says it is not ready to share until then.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import site_changes
from _lib import fmt_id_display, id_type_of, is_valid_id, normalize_id

_KINDS = {'S': 's', 'P': 'p', 'L': 'l', 'E': 'e'}
_LINK_RE = re.compile(r'\b([spel]-[0-9a-z]{10})\.html')


@dataclass
class Asked:
    """What `fha site page` was asked for."""
    ids: list[str]
    page_only: bool = False
    # Asked with `--both`: this site and the other one are both updated.
    both: bool = False
    # What takes the shared folder's "not ready to share" file away again,
    # once this run has put it there (`site_changes.mark_pages_updated`).
    marked: str | None = None
    # The records whose facts can read differently since the last whole build
    # (`narrow`): a page that shows a fact of one needs its page built first
    # (`_facts_from`).
    corrected: frozenset[str] = frozenset()

    def command(self, archive_root, out_dir, linked: bool, *, again: bool = False) -> str:
        """The command that builds the whole of this site, or (`again`) the
        one that was typed."""
        page = ' '.join([*self.ids, *(['--page-only'] if self.page_only else [])]) if again else ''
        return site_changes.site_command(archive_root, out_dir, linked=linked, both=self.both,
                                         page=page)


def refusal(ids: list[str]) -> str | None:
    """What is wrong with the IDs typed, or None."""
    if not ids:
        return ('Say which page: `fha site page p-…` for a person, `s-…` for a source, `l-…` for a '
                'place or `e-…` for an event. Several can be named at once.')
    for rid in ids:
        if not is_valid_id(rid) or id_type_of(rid) not in _KINDS:
            return (f'"{rid}" is not the ID of a person, source, place or event. The lists, charts '
                    'and other pages are updated by `fha site`.')
    return None


def narrow(builder, choice, asked: Asked, out_dir) -> str | None:
    """Cut the quick build's plan down to the pages asked for, or say why
    it cannot be done. Nothing is written."""
    plan = choice.plan
    linked = builder.linked
    site = asked.command(builder.archive_root, out_dir, linked)
    if plan is None and choice.why == site_changes.INDEX_FIRST:
        return ('One page cannot be updated yet: your records changed since the index was made. '
                'Run `fha index`, then the same command again.')
    built = (choice.manifest or {}).get('mode')
    if plan is None and built in ('linked', 'standalone') and (built == 'linked') != linked:
        return ('That folder holds the private preview. Add `--linked` to update a page of it.'
                if built == 'linked' else
                'That folder holds the shared site. Leave out `--linked` to update a page of it.')
    if plan is None:
        return (f'One page cannot be updated on its own: {choice.why}. Run `{site}` to build the '
                'site, then try again.')
    if plan.update is not None:
        # One page of the new kind among pages and scripts of the old.
        return (f'One page cannot be updated on its own: the tools have changed since the last '
                f'build. Run `{site}` to bring the site up to date, then try again.')
    named = set()
    for rid in map(normalize_id, asked.ids):
        key = f'{_KINDS[id_type_of(rid)]}:{rid}'
        if key not in plan.expected:
            return _no_page(builder, rid, site)
        named.add(key)
    todo = set(named)
    if not asked.page_only:
        todo |= site_changes.reach_of(builder, choice.manifest, named) & plan.rebuild
    plan.waiting = frozenset(plan.rebuild)
    asked.corrected = frozenset({f's:{sid}' for sid in plan.facts_moved} & plan.rebuild)
    plan.rebuild = todo
    plan.only = asked
    return None


def _no_page(builder, rid: str, site: str) -> str:
    known = (any(rid in found for found in (builder.person_meta, builder.source_meta,
                                            builder.place_meta))
             or builder.conn.execute('SELECT 1 FROM events WHERE LOWER(id) = ?', (rid,)).fetchone())
    name = fmt_id_display(rid)
    if not known:
        return (f'{name} is not in the index. Check the ID, or run `fha index` if the record is new.')
    survivor = builder._merge_survivor(rid) if rid.startswith('p-') else rid
    if survivor != rid:
        return f'{name} was merged into {fmt_id_display(survivor)}. Name that one.'
    return (f'{name} has no page on this site: it is kept private, or left out by a setting. '
            f'If an old page of it is still there, `{site}` takes it off.')


def build(builder, plan) -> int:
    """Build the pages of a narrowed `plan` (`_SiteBuilder.run` has made
    itself ready); how many were built."""
    steps = [('sources', 's', builder.source_pages, builder.build_source_page),
             ('persons', 'p', builder.person_pages, builder.build_person_page),
             ('places', 'l', builder.place_pages, builder.build_place_page),
             ('events', 'e', builder.event_views, builder.build_event_page)]
    # What the other pages left for these, without their warnings.
    said = list(builder.messages)
    for _name, kind, ids, _page in steps:
        for rid in ids:
            key = f'{kind}:{rid}'
            if key in plan.units and key not in plan.rebuild:
                builder._build_unit(key, None, rid, plan)
    builder.messages[:] = said
    todo, done = set(plan.rebuild), set()

    def build_all(kind: str, ids, page) -> list[str]:
        mine = [rid for rid in builder._in_order(kind, ids)
                if f'{kind}:{rid}' in todo and f'{kind}:{rid}' not in done]
        for rid in mine:
            builder._build_unit(f'{kind}:{rid}', page, rid, plan)
            done.add(f'{kind}:{rid}')
        return mine

    def expect() -> None:
        for name, kind, _ids, _page in steps:
            builder.status.expect(name, sum(1 for key in plan.rebuild if key[0] == kind))

    while todo:
        done.clear()
        for name, kind, ids, page in steps:
            if not any(key[0] == kind for key in todo):
                continue
            expect()
            builder._stage(name)
            built = build_all(kind, ids, page)
            if kind == 's':
                if not plan.only.page_only:
                    counted = builder._pages_with_changed_counts(plan, built)
                    todo |= counted
                    plan.rebuild |= counted
                    build_all(kind, ids, page)
                builder._fill_related_sources()
        todo = _links_to_new_pages(builder, plan, todo) | _facts_from(builder, plan, todo)
        plan.rebuild |= todo
    builder._save_file_meta()
    builder._say_pictures_waiting()
    builder.messages[:] = dict.fromkeys(builder.messages)
    builder.timings.end()
    return len(plan.rebuild)


def _links_to_new_pages(builder, plan, built: set[str]) -> set[str]:
    """The record pages the `built` ones link that are not there yet, and
    the pages linking them."""
    folders = {'s': builder.sources_dir, 'p': builder.persons_dir,
               'l': builder.places_dir, 'e': builder.events_dir}
    out: set[str] = set()
    for key in built:
        for rel in (builder.unit_log.get(key) or {}).get('files') or ():
            if not rel.endswith('.html'):
                continue
            text = (builder.out_dir / rel).read_text(encoding='utf-8')
            new = {f'{rid[0]}:{rid}' for rid in _LINK_RE.findall(text)}
            new = {other for other in (new & plan.expected) - plan.rebuild
                   if not (folders[other[0]] / f'{other[2:]}.html').is_file()}
            if new:
                out |= new | {key}
    return out


def _facts_from(builder, plan, built: set[str]) -> set[str]:
    """The corrected records the `built` pages show a fact of, whose own
    pages this run has not built, and the pages showing them: a page reads a
    record's facts as the record's own page left them, so without it they
    would be the ones from before the correction."""
    out: set[str] = set()
    for key in built:
        read = {f's:{sid}' for sid in builder.facts_read.get(key, ())}
        old = (read & plan.only.corrected) - plan.rebuild
        if old:
            out |= old | {key}
    return out


def _named(builder, plan, most: int = 10) -> str:
    """The pages by name, the ones asked for first."""
    keys = sorted(plan.rebuild, key=lambda key: (key[2:] not in plan.only.ids, key))
    names = [str(builder._status_name(key)) or fmt_id_display(key[2:]) for key in keys]
    more = len(names) - most
    return '; '.join(names[:most]) + (f'; and {more:,} more' if more > 0 else '')


def payload(builder, plan, out_dir, *, dry_run: bool = False) -> dict:
    """The command's answer, `lines` in plain sentences."""
    n = len(plan.rebuild)
    pages = f'{n:,} page{"s" if n != 1 else ""}'
    command = plan.only.command(builder.archive_root, out_dir, builder.linked)
    if dry_run:
        lines = [f'(dry run - no files written) Would rebuild {pages}: {_named(builder, plan)}.',
                 'A new record they link that has no page yet would get one too.']
    else:
        lines = [f'Rebuilt {pages}: {_named(builder, plan)}.',
                 'The lists, charts and search are as they were. Run '
                 f'`{command}` when you are done, to bring them and any other page up to date.']
        if plan.only.marked:
            until = 'then' if ' --full' not in plan.only.marked else f'`{plan.only.marked}` has run'
            lines.append(f'The shared folder is marked NOT READY TO SHARE until {until}.')
    return {'status': 'dry-run' if dry_run else 'ok', 'kind': 'page', 'out_dir': out_dir,
            'messages': builder.messages, 'pages': n, 'rebuilt': sorted(plan.rebuild),
            'lines': lines, 'next': '' if dry_run else ' '.join(lines[1:]), 'notes': [],
            'skipped': list(builder.skipped), 'swapped': True}
