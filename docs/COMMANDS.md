# fha command reference

> **Generated; do not edit.** Written by `build_commands_doc.py` from the
> commands' own definitions, so it always matches the tools. Every command
> also prints this help with `--help` (`fha lint --help`).

Most commands report by default and change nothing until given `--apply`
(or the command's own write flag). Every command accepts `--root PATH` to
name the archive; without it, the archive is found by walking up from the
current folder.

## Options for every command

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (default: auto-detect by walking up from CWD) |
| `--spec-root` `PATH` | Spec docs root when SPEC.md/TOOLING.md are not in the archive (e.g. running from the public spec repo). (reserved: only `fha lint` reads it yet) |
| `--debug` | Show Python tracebacks for tool-building diagnostics |

## Commands

- [`fha id`](#fha-id)
- [`fha index`](#fha-index)
- [`fha lint`](#fha-lint)
- [`fha stubs`](#fha-stubs)
- [`fha views`](#fha-views)
- [`fha doctor`](#fha-doctor)
- [`fha find`](#fha-find)
- [`fha search`](#fha-search)
- [`fha relate`](#fha-relate)
- [`fha metrics`](#fha-metrics)
- [`fha compare`](#fha-compare)
- [`fha brief`](#fha-brief)
- [`fha calendar`](#fha-calendar)
- [`fha date`](#fha-date)
- [`fha repositories`](#fha-repositories)
- [`fha photoindex`](#fha-photoindex)
- [`fha xref`](#fha-xref)
- [`fha cooccur`](#fha-cooccur)
- [`fha report`](#fha-report)
- [`fha packet`](#fha-packet)
- [`fha places`](#fha-places)
- [`fha gedcom`](#fha-gedcom)
- [`fha wikitree`](#fha-wikitree)
- [`fha process`](#fha-process)
- [`fha capture`](#fha-capture)
- [`fha convert-mining`](#fha-convert-mining)
- [`fha claim`](#fha-claim)
- [`fha confirm`](#fha-confirm)
- [`fha person`](#fha-person)
- [`fha source`](#fha-source)
- [`fha event`](#fha-event)
- [`fha story`](#fha-story)
- [`fha site`](#fha-site)
- [`fha serve`](#fha-serve)
- [`fha install`](#fha-install)
- [`fha update-tools`](#fha-update-tools)
- [`fha working-copy`](#fha-working-copy)
- [`fha normalize-links`](#fha-normalize-links)
- [`fha backup`](#fha-backup)
- [`fha helper`](#fha-helper)
- [`fha reconcile`](#fha-reconcile)
- [`fha media`](#fha-media)
- [`fha reorganize`](#fha-reorganize)
- [`fha set-aside`](#fha-set-aside)
- [`fha undo`](#fha-undo)

## `fha id`

Mint and check archive IDs

```text
Mint and check the archive's ID codes.

  fha id mint P|S|C|L|H|E [-n N] Print fresh IDs (P=person, S=source, C=claim,
                                 L=place, H=hypothesis, E=event)
  fha id check <ID>              Show everywhere an ID appears in the archive

You rarely need this by hand: `fha lint --fix-ids` assigns IDs to records you
named in plain English.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |

### `fha id mint`

Mint fresh IDs (checked for non-existence)

```text
Generate one or more fresh IDs of the specified type.
```

| Argument | What it does |
|---|---|
| `TYPE` | ID type: P (person) S (source) C (claim) L (place) H (hypothesis) E (event) |
| `-n` `N` | How many IDs to mint (default: 1, max 100) |
| `--root` `PATH` | Archive root |

### `fha id check`

Find where an ID appears in the archive

| Argument | What it does |
|---|---|
| `ID` | ID to locate (e.g. p-de957bcda1) |
| `--root` `PATH` | Archive root |

## `fha index`

Rebuild the SQLite index from the archive tree

```text
Rebuild the search index so timelines, find, and reports see your latest edits.

  fha index                  Full rebuild of everything
  fha index p-xxxx s-xxxx    Update just these records, and the records that
                             name them (fast); a claim id updates its source
  fha index --changed        Update every record file added, edited or
                             deleted since the last update (hand edits too)
  fha index --changed --dry-run
                             List what would be re-read, and why
  fha index --source S-xxxx  Update just one source (older form)
  fha index --catch-up       --changed, and a look through the document folders
                             for changed transcripts and files; or a full
                             rebuild when a quick update left something waiting
                             for one. Then a thirtieth of the records is read
                             again and compared with the index, so in thirty
                             nights all are (the helper runs this)
  fha index --schedule-help  Say how to have this done by itself every day
                             (`fha helper on`)

A quick update reads places and fha.yaml too. What it cannot settle (two
files with one id, a folder that will not open) it notes for the next full
rebuild and says so; `fha lint` counts what is waiting. Only an index from
other tools, or none, is rebuilt whole at once.

The commands that edit records (fha claim, person, confirm, source, event,
process, stubs) update the index themselves as they write. Run
`fha index --changed` after editing a record by hand.

The index is a disposable cache, always rebuildable from your files.
```

| Argument | What it does |
|---|---|
| `[id ...]` | Update just these records (person, source, claim or event ids) and the records that name them |
| `--root` `PATH` | Archive root |
| `--changed` | Update every record file added, edited or deleted since the last update |
| `--catch-up` | Like --changed, and look through the document folders for changed transcripts and files too; rebuild everything when an earlier quick update left something waiting for a full rebuild (`fha helper` runs this once a day) |
| `--dry-run` | With ids or --changed: list what would be re-read and why, and change nothing |
| `--source` `s-id` | Upsert only this source (incremental mode) |
| `-v`, `--verbose` | Show progress, or with ids or --changed, each file re-read |
| `--schedule-help` | Say how to have this done by itself every day: `fha helper on`. Sets nothing up itself |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha lint`

Check the archive for problems, and correct those you ask it to (alias: `fha check`)

```text
Check the archive for problems and report them (a spell-check for your data).

  fha lint                Walk and check the archive; report only
  fha check               The same command, plainer name
  fha lint --fix-ids      Give IDs to records you named in plain English
  fha lint --mint-stubs   Create placeholder records for people named but not filed
  fha lint --changed      Quick check before a commit: report only on files
                          changed since the last commit and the records they
                          link to

Catches broken links, missing dates, contradictions, and people referenced but
never filed. Run it any time something feels off. A full `fha lint` (without
--changed) is still the check before a release and after `fha update-tools`.
Exit: 0 clean, 1 warnings, 2 errors, 3 tool failure.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--spec-root` `PATH` | Spec docs root (when separate from archive root) |
| `--with-exif` | Also verify embedded SOURCE: keywords and stray documents-root person keywords (W131) via exiftool (slow) |
| `--json` | Machine-readable JSON output |
| `--changed` `[REF]` | Report only on files changed since the git commit REF (default HEAD, so: since the last commit) and new files, plus the records they link to. Every record is still read and the report is what a full lint would say about them; findings about scans and photos on disk are always shown, and a change to fha.yaml or places.yaml reports the whole archive. Before a release or after `fha update-tools`, run a full lint without it |
| `--timings` | After the report, print how many seconds each group of checks took (to stderr) |
| `--format-check` | Check formatting only (no fixes) |
| `--format-write` | Apply conservative formatting fixes |
| `--dry-run` | Preview mutating operations without writing |
| `--mint-stubs` | Create person stubs for E005 set |
| `--spawn-questions` | Append questions to notes/questions.md for E009 contradictions |
| `--fix-claims-fence` | Wrap hand-written claims that forgot the ```yaml fence (with --dry-run to preview) |
| `--fix-ids` | Mint IDs for hand-authored id-less records (rename, keep the old name as an alias) and for id-less claims inside sources (with --dry-run to preview) |
| `--fix-reciprocal` | Add the missing mirror edge for each W116 (with --dry-run to preview) |
| `--fix-applied` | Add the relationships: entry each W115 says an accepted claim is missing from, citing the claim (with --dry-run to preview) |
| `--fix-duplicates` | Remove each relationships: entry W160 names, one that cites no evidence beside an entry for the same person that does; an entry holding a note, another line or a comment is left for you to remove by hand (with --dry-run to preview) |
| `--fix-surnames` | Write the surname: line each W138 file name implies, so the record keeps the surname its file name was sorted under (with --dry-run to preview) |
| `--fix-aliases` | Bring each W111 record's aliases: into step: its own ID, and for a person their name and other public names (variants, nicknames, birth and married names), so typing [[ in Obsidian finds them by name (with --dry-run to preview) |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha stubs`

Make a placeholder record for each person who is named but has none yet

```text
Create placeholder records for people who are named but not yet filed.

  fha stubs                          Stub every unresolved person reference
  fha stubs --from-names "A; B; C"   Stub these named people
  fha stubs --dry-run                Preview without writing

Like dropping a blank labeled folder in the cabinet for a name you've heard but
not yet researched. --from-names replaces the reference scan; the two do not run together.
A name that already has a record is refused (nothing is created) so the same
person is never filed twice; add --force when it really is someone else.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--from-names` `NAMES` | Semicolon-separated names to mint IDs and stubs for. Runs instead of the unresolved-reference scan, not in addition to it. |
| `--dry-run` | Preview without writing |
| `--force` | With --from-names: mint even when a name already has a record (two different people who share a name, e.g. a father and son). |

## `fha views`

Generate view files from the index (timeline, sources-index, draft-queue, …).

```text
Build always-current summary pages from your records.

  fha views timeline <p-id>        A person's life chronology
  fha views sources-index <p-id>   Every source about a person
  fha views summary <p-id>         Born / Died / Married / Parents / Children
                                   lines under the person's name
  fha views draft-queue <p-id>     Accepted facts not yet written into the bio
  fha views places                 Keep place pages up to date, and write
                                   one note per place for Obsidian (notes
                                   only with links: obsidian in fha.yaml)
  fha views canvas [p-id]          An Obsidian canvas per direct-line family
                                   (only with links: obsidian in fha.yaml)
  fha views refresh                Rebuild every view for all curated people
  fha views refresh --around <p-id>
                                   Rebuild one person's views and their
                                   close family's, brothers and sisters
                                   included (--degrees N for further)
  fha views family-sheet <p-id>    A printable family group sheet for a couple
  fha views register <p-id>        A printable book-style register of a person's descendants
  fha views ahnentafel <p-id>      A printable numbered list of a person's ancestors
  fha views descendants <p-id>     A printable numbered list of a person's descendants
  fha views ahnentafel-index       Your own private index of the whole line, numbered
                                   like the couple folders, with each ancestor's family

The per-person views take several p-ids, or --people-from FILE, so
the people one filing touched are refreshed in a single run.

Add --format html (refresh also takes --format both) for a printable
single-file page under generated/views/ (private and unredacted, with a
visible not-for-publication banner); share through `fha site` instead.
The family sheet is the exception: it is made to hand to relatives, so
living relatives are counted but never named and private records are
left out.

These pages are generated and rebuildable; edit the records, not the pages.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views timeline`

Write a person's timeline.

```text
Generate {name}_timeline_{p-id}.md in the person's folder.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `[p-id ...]` | Person to generate for (several may be named). |
| `--people-from` `FILE` | Also take p-ids from FILE (one or more per line; text after # is ignored). Several people in one run cost one index check. |
| `--all-curated` | Generate for every curated person. |
| `--format` `{md,html}` | md (default): the companion .md beside the profile. html: a standalone printable page under generated/views/ (private and unredacted; it carries a visible not-for-publication banner; share through `fha site`). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views sources-index`

Refresh a person's own ## Sources section.

```text
Rewrite the ## Sources GENERATED region inside a person's own
profile (works on a stub too, so it can be populated before
promotion). There is no separate sources-index file and no
--format html page; the list lives inside the profile.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `[p-id ...]` | Person whose ## Sources section to refresh (stub or curated; several may be named). |
| `--people-from` `FILE` | Also take p-ids from FILE (one or more per line; text after # is ignored). Several people in one run cost one index check. |
| `--all-curated` | Refresh every curated profile's ## Sources section. |
| `--format` `{md,html}` | md (default). html is refused: the list lives inside the profile, with no separate page. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views summary`

Write the Born / Died / Married / Parents / Children lines under a person's name.

```text
Write the summary lines under the person's name in their own
profile, from accepted claims, between GENERATED summary markers.
Lines a person wrote by hand (no markers) are left alone. Works
on a stub too. With `views: completeness_line: true` in
fha.yaml, the lines end with a Records line saying how well
documented the person is, as `fha metrics` says it. Requires a
fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `[p-id ...]` | Person whose summary lines to write (stub or curated; several may be named). |
| `--people-from` `FILE` | Also take p-ids from FILE (one or more per line; text after # is ignored). Several people in one run cost one index check. |
| `--all-curated` | Write every curated profile's summary lines. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views draft-queue`

List the accepted claims that a person's biography does not cite yet.

```text
Generate {name}_draft-queue_{p-id}.md in the person's folder.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `[p-id ...]` | Person to generate for (several may be named). |
| `--people-from` `FILE` | Also take p-ids from FILE (one or more per line; text after # is ignored). Several people in one run cost one index check. |
| `--all-curated` | Generate for every curated person. |
| `--format` `{md,html}` | md (default): the companion .md beside the profile. html: a standalone printable page under generated/views/ (private and unredacted; it carries a visible not-for-publication banner; share through `fha site`). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views places`

Keep place pages up to date, and write one note per place for Obsidian.

```text
Bring every place page (made with `fha places page`) up to date: its
facts from places/places.yaml and its lists of who was there, what
happened there and which records mention it, from accepted claims.
Everything you wrote on the page is left exactly as it is.
A place renamed in places.yaml has its page moved to the new name,
with every word you wrote in it, and links to the old name follow.
With links: obsidian in fha.yaml, also write one generated note per
place that has no page, in places/ (places/{name}_{l-id}.md), so
Obsidian can follow a place link and show what mentions the place.
A place renamed in places.yaml gets a note under its new name, the old
note is removed, and links to the old name are pointed at the new one.
places.yaml stays the record; edit the place there, never the note.
With links: id (the default) no note is written.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `--dry-run` | Show what would be written, removed and re-pointed, without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views canvas`

Write an Obsidian canvas per direct-line family (links: obsidian only).

```text
With links: obsidian in fha.yaml, write one Obsidian canvas per direct-line
couple folder into notes/obsidian/canvas/: the couple in the middle, their
parents above, their children below, each card the person's own note.
Give a p-id for one canvas centred on that person and their spouses.
A canvas is rebuilt each run (a card you moved is put back) and holds no
data, so deleting one loses nothing. A file there that this tool did not
write is never touched. With links: id nothing is written.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `[p-id ...]` | Make one canvas for this person and their family (several may be named, one canvas each). |
| `--people-from` `FILE` | Also take p-ids from FILE (one or more per line; text after # is ignored). Several people in one run cost one index check. |
| `--dry-run` | Show what would be written or removed, without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views brackets`

Check who is in the couple folders and the names on those folders, and put that right with --fix.

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--fix` | Apply renames/moves after preview. |
| `--fix-promote` | Promote the direct-line stubs (W119) after a preview and an Apply? confirmation: tier flip, move into the couple folder, research file scaffold. |
| `--realign` | Bring the whole promoted tree back in line with the current derivation in one previewed pass: the renames/moves AND the stub promotions together, one combined preview, one Apply? confirmation. Use after anything that shifts the derived tree (a re-anchored root_person, a corrected sex:, a new parent claim, a merge). |
| `--generations` `N` | Only consider direct-line stubs within N generations (1 = parents, 2 = grandparents, …). |
| `--dry-run` | Preview changes without writing. |
| `--yes` | Skip the Apply? confirmation (for scripted or non-interactive runs; the preview still prints). |

### `fha views tree`

Traverse relationships and emit an ancestor/descendant/fan tree.

```text
Traverse the relationships table from a seed person and emit the
result as neutral JSON (TOOLING §7) or GraphViz DOT.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `p-id` | Seed person for traversal. |
| `--mode` `{ancestors,descendants,fan,hourglass}` | ancestors: pedigree BFS; descendants: all descendants + in-law spouses; fan: all edge types (default 2 hops); hourglass: ancestors above and descendants below, with spouses. |
| `--generations` `N` | Maximum generations / hops (default: unlimited; fan default: 2). |
| `--format` `{json,dot,html}` | Output format (default: json). dot is a family chart for Graphviz: each family a union point and a sibling bar, adopted or step ties dashed, friends dotted. Both formats name everyone, living people included (private research use); to share a tree use `fha site`, `fha packet` or `fha gedcom`. html is not available here; run `fha site` for a browsable tree. |
| `--out` `FILE` | Write output to FILE instead of stdout. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views family-sheet`

Print a family group sheet: a couple, their parents and children, each fact with its source.

```text
Write a printed family group sheet for one deceased person and a spouse
(one sheet per spouse when none is named) to generated/views/. Every
fact carries a note number that points to its record. Living relatives
are counted but never named; private records are left out.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `p-id` | A deceased person; the sheet is for them and a spouse. |
| `--spouse` `p-id` | Only the sheet for this spouse (default: one sheet per spouse). |
| `--format` `{md,html}` | md (default) or html: a page to print or save as PDF. Both go under generated/views/. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views register`

Print a book-style register of a person's descendants, each fact with its source.

```text
Write a printed register report to generated/views/: the person is
1, each descendant who has children gets the next number (generation by
generation) and a short paragraph, and children are listed with Roman
numerals. Living descendants are counted under their parent, never
named, and their own children are left out; private records are left out.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `p-id` | A deceased person; everyone descended from them is listed. |
| `--generations` `N` | How many generations to print, the person being the first (default 4, most 10). |
| `--format` `{md,html}` | md (default) or html: a page to print or save as PDF. Both go under generated/views/. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views ahnentafel`

Print a numbered list of a person's ancestors, each fact with its source.

```text
Write a printed Ahnentafel report to generated/views/: the person is
number 1, then 2 his father, 3 his mother, 4 his father's father, and
so on, with dates, places and a note for each fact. A living relative
is shown as "A living relative (not named)"; private records are left
out. The numbering starts at 1 for the person asked about, whatever
root_generation says.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `p-id` | The person whose ancestors are listed (a living person is allowed). |
| `--generations` `N` | How many generations to print, the person being the first (default 6, most 12). |
| `--format` `{md,html}` | md (default) or html: a page to print or save as PDF. Both go under generated/views/. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views descendants`

Print a numbered list of a person's descendants, each fact with its source.

```text
Write a printed descendant report to generated/views/: the person is
1, their children 1.1, 1.2 (oldest first), their grandchildren 1.1.1,
and so on, with years, marriages and a note for each fact. Living
descendants are counted under their parent, never named, and their own
children are left out; private records are left out.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `p-id` | A deceased person; everyone descended from them is listed. |
| `--generations` `N` | How many generations to print, the person being the first (default 5, most 12). |
| `--format` `{md,html}` | md (default) or html: a page to print or save as PDF. Both go under generated/views/. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views ahnentafel-index`

Write your private index of the whole line: every ancestor by their couple-folder number, with their brothers, sisters and in-laws by code.

```text
Write generated/views/ahnentafel-index.md: every direct-line ancestor
under a heading per generation, numbered from root_person and
root_generation exactly as the couple folders in people/ are, each
linked to their record. Under each ancestor go their brothers and
sisters (and with --collaterals families their husbands, wives and
children), each with a short code that says how they attach: 004m is
a daughter of 004, 009.C a husband of 009, 009.C.K their son. The page
names living relatives: it is your own working file, never part of
`fha site`, packets or exports.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `--generations` `N` | Stop at Generation N (1 = the parents of number 1). Default: every generation on record. |
| `--collaterals` `{none,siblings,families}` | none: ancestors only. siblings (default): each ancestor's brothers, sisters and half-siblings. families: also their husbands, wives and children, and each ancestor's husbands or wives off the line with their children. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha views clean`

Delete every list fha wrote (timelines, draft queues, the HTML in generated/views/); `fha views refresh` writes them again.

```text
Delete all GENERATED-headed view files: companion .md files (timeline,
draft-queue, and any old couple-folder sources-index.md) from the
people/ tree, single-file HTML views under generated/views/, and the
place notes Obsidian link mode writes in places/. Uses the <!-- GENERATED
… --> whole-file header as the sole signal, file by file; never touches
profiles, place pages or manually authored files, including a profile
whose own ## Sources section is a GENERATED-BEGIN/END region: that region is
rewritten in place by `fha views sources-index`, never deleted by this
command, because ownership here is judged by a FILE's first line, and a
profile's first line is always its frontmatter fence, never a region
marker. --dry-run lists what would be removed without writing.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | List what would be removed without writing. |

### `fha views refresh`

Write the lists fha makes again for every curated person, or just for one family with --around.

```text
Regenerate timeline and draft-queue for every curated person, and
refresh every person's own ## Sources section and summary lines
(stubs included), and every place page's facts and lists. With
links: obsidian in fha.yaml, the place notes are rebuilt first, as
`fha views places` does.
--format html regenerates the standalone generated/views/ pages
instead; --format both writes the two sets in one pass.
--around <p-id> refreshes only that person's views and their
family's: --degrees 0 is the person alone; 1 (the default) adds
parents, husbands or wives, children, brothers and sisters (half
and step too), and a husband's or wife's own parents, children,
brothers and sisters, whose timelines name the marriage; 2 takes
another step from each of them, and so on. Place pages and
canvases wait for a full refresh. --dry-run lists the people and
views, with the same warnings the run would give, and writes
nothing.
Requires a fresh .cache/index.sqlite (run `fha index` first).
```

| Argument | What it does |
|---|---|
| `--format` `{md,html,both}` | md (default): companion .md files as always. html: standalone pages under generated/views/. both: write the two sets in one pass. |
| `--around` `p-id [p-id ...]` | Refresh only these people's views and their family's. |
| `--people-from` `FILE` | Like --around, with the p-ids read from FILE (one or more per line; text after # is ignored). |
| `--degrees` `N` | With --around: how far out to go. 0 the person only, 1 (default) adds their close family (parents, spouses, children, brothers and sisters, and a spouse's own), 2 another step. |
| `--dry-run` | With --around: list the people and views that would be rewritten, without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha doctor`

Archive health check: what is wrong with this archive?

```text
Check that the tools, dependencies, and file paths are all wired correctly.

  fha doctor
  fha doctor --live    Check every record now, however long it takes

Run this when something's broken, or when setting up on a new machine. Safe on a
fresh archive: missing caches are warnings, not errors.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--live` | Check every record now instead of showing what the last whole check found |

## `fha find`

Locate any ID, or full-text search across records and notes

```text
Locate anything in the archive, or search its full text.

  fha find <ID>              Everything about one ID (person, source, place...)
  fha find --text "phrase"   Full-text search across records, notes, captions
  fha find --related <ID>    Everything connected to an ID (add --date for a time slice)
  fha find --json <ID|text>  Machine-readable result list (add --kind/--limit to narrow it)
  fha find --sounds-like "Kowalski"   People whose names sound alike, in every spelling
  fha find --spelling-groups          Surnames in your records that sound alike (changes nothing)
  fha find --not-looked-at-since 2026-06-01 --site wikitree
                             People whose page there you have not looked at since then, or ever
  fha find --duplicate-pages --site wikitree
                             People with two pages on one site, to clean up there

This is your search box. For plain word search, `fha search <words>` is the same
as `fha find --text`.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--text` `PHRASE` | Full-text search across records, notes, transcripts |
| `--related` `[ID]` | Neighborhood of an ID: the people, places and sources next to it. Combine with --date for a time slice, or pass --related --date EDTF alone for the standalone time-slice neighborhood. |
| `--spelling-groups` | List surnames in your records that sound alike (Hartley, Hartly, Hartlie) with how many people write each. Names are never changed. Works with --json and --limit. |
| `--sounds-like` `NAME` | People whose names sound like NAME in any spelling (Kowalski, Kowalska, Kovalsky), grouped by spelling, with the Daitch-Mokotoff and census Soundex codes. Works with --json and --limit. |
| `--not-looked-at-since` `DATE` | People whose pages on other sites (WikiTree, FamilySearch, ...) were last looked at before DATE (YYYY-MM-DD), or never. Works with --site, --json and --limit. |
| `--duplicate-pages` | People with more than one page on the same other site, with the id and link of each, for cleaning up that site. Works with --site, --json and --limit. |
| `--site` `SITE` | With --not-looked-at-since or --duplicate-pages: only this site, e.g. wikitree. |
| `--date` `EDTF` | Time-slice filter. With --related <ID>, narrows that neighborhood to the given EDTF range; with --related and no ID, reports everything active in that range. |
| `--json` | Machine-readable result list instead of a human report. Valid with a bare ID/text query, --text or --sounds-like; combine with --kind/--limit to narrow it. Not yet valid with --related. |
| `--kind` `KIND[,KIND...]` | With --json: only these result kinds (person, source, place, hypothesis, claim, text (comma list; photo-source = only sources that have photo files)). Default: every kind. |
| `--limit` `N` | Maximum number of results: with --json (default 20), or the people --sounds-like, --not-looked-at-since and --duplicate-pages list (default 50). |
| `[ID_OR_TEXT]` | Archive ID (P-/S-/C-/L-/H-) or text to search |

## `fha search`

Search everything for a word or phrase (same as `fha find --text`)

```text
Search everything for a word or phrase: records, notes, transcripts, photo captions.

Examples:
  fha search rose hartley
  fha search "1880 census"

Same as `fha find --text "..."`.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `WORD [WORD ...]` | Word or phrase to search for (joined with spaces if several words) |

## `fha relate`

How are two people related? Blood degree, tie by marriage, shortest path.

```text
Show how two people are related.

  fha relate P-A P-B          Blood degree, the tie by marriage (brother-in-law,
                              stepmother) and the shortest social path
  fha relate "Ada Hart" P-B   Either person by full name instead of ID (a name
                              two people share is listed so you can pick one)
  fha relate P-A P-B --json   Same answer, as machine-readable JSON
  fha relate P-A P-B --connections
                              Also show how the records join them (shown
                              anyway when no recorded tie joins them)
  fha relate P-A P-B --suggested
                              Let claims not yet reviewed join them too
                              (shows the records answer, as --connections)
  fha relate P-A P-B --max-named 0
                              Use records that name more than 15 people too
                              (shows the records answer, as --connections)
  fha relate P-A --all        Everyone related to one person: blood relatives
                              nearest first, then those related by marriage
  fha relate P-A P-B --cm 450 Does 450 cM of shared DNA fit their recorded tie?
  fha relate --cm 450         Which relationships 450 cM fits (no people needed)

A read-only view over accepted relationship claims: nothing is written. Two
people joined only by a guess (`fha person relate`) read as a guess.
```

| Argument | What it does |
|---|---|
| `[P-A]` | First person: ID or full name |
| `[P-B]` | Second person: ID or full name |
| `--all` | List everyone related to one person, by blood or by marriage |
| `--cm` `CM` | Shared DNA in centimorgans from a match; shows the relationships it fits |
| `--connections` | Also show how the records join the two people, even when a family path does |
| `--suggested` | Let claims not yet reviewed join the two in the records answer, each such step marked; shows that answer, as --connections does |
| `--max-named` `N` | In the records answer, a record naming more than N people joins nobody (default 15; 0 uses every record); shows that answer, as --connections does |
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--json` | Machine-readable JSON output |

## `fha metrics`

How well documented is each person? Completeness checks + archive totals.

```text
How well documented is each person?

  fha metrics               The archive in numbers, then the direct line by generation
  fha metrics p-xxxxxxxxxx  One person's five checks, each with what is missing
  fha metrics "Mary Smith"  The same, by full name (two people with that name:
                            it lists them so you can pick one by ID)
  fha metrics --all         Every person, stubs included
  fha metrics --include-suggested
                            Count suggested claims too (records found, not yet reviewed)
  fha metrics --json        The same answer as machine-readable JSON

The five checks: a birth record; every census they lived through; both parents
named by a sourced claim; a marriage record for each partner; and, for anyone
marked not living or born over 130 years ago, a death or burial. Read-only:
nothing is written.
```

| Argument | What it does |
|---|---|
| `[p-id]` | One person to show in detail, by ID or by full name (default: the direct line) |
| `--all` | List every person, stubs included (not with a p-id) |
| `--include-suggested` | Count suggested claims as well as accepted ones |
| `--json` | Machine-readable JSON output |
| `--root` `PATH` | Archive root (overrides auto-detection) |

## `fha compare`

Every record about one fact of one person, or two people, side by side.

```text
Every record about one fact, side by side.

  fha compare p-xxxxxxxxxx               Which facts of this person have records that disagree
  fha compare "Mary Smith" --fact birth  Every birth or baptism record in one table: what it says,
                                         when it was written, who told it, firsthand or not, and
                                         which records are copies of one another
  fha compare p-xxxxxxxxxx --fact death  death, marriage, parents, name, residence, or any claim type
  fha compare p-xxxxxxxxxx --accepted-only   Leave out records not yet reviewed
  fha compare p-xxxxxxxxxx --include-rejected   Also show rejected and superseded records
  fha compare p-xxxxxxxxxx --json        The same answer as machine-readable JSON

Two people side by side, for "is this the same Thomas?":

  fha compare p-xxxxxxxxxx p-yyyyyyyyyy  Names, dates, places, relatives and shared records in two
                                         columns: what cannot both be true of one person, what
                                         agrees, what only one of them has. The ruling is yours
  fha compare "Thomas Hartley" "Thos. Hartley"   Names work for both (--fact is for one person)

Read-only: nothing is written.
```

| Argument | What it does |
|---|---|
| `p-id` | The person, by ID or by full name |
| `[p-id-2]` | A second person: shows the two side by side |
| `--fact` `FACT` | birth, death, marriage, parents, name, residence or any claim type (default: list the facts whose records disagree) |
| `--accepted-only` | Only accepted claims (default also shows suggested and disputed) |
| `--include-rejected` | Also show rejected and superseded claims |
| `--json` | Machine-readable JSON output |
| `--root` `PATH` | Archive root (overrides auto-detection) |

## `fha brief`

What the archive knows about the names on a new record, asked once.

```text
What the archive knows about the names on a new record, asked once, before a
fact is drafted. It shows whether the record is here already, who the names may
be, which place it is, what is said already, what clashes, who is living, and
which questions are open. It only reads, and it never chooses for you.

  fha brief --who "Thomas Hartley" "Margaret Cole" --place Fairview --year 1871 --kind marriage
  fha brief --from-file waiting.yaml       up to 100 records, one answer for each

Name the person the record is about first (the child, the one who died, the
couple), then the others it names (parents, witnesses). A file is a list:

  - who: [Thomas Hartley, Margaret Cole]
    place: Fairview
    year: 1871
    kind: marriage
    page: https://www.example.org/record/12
```

| Argument | What it does |
|---|---|
| `--who` `NAME [NAME ...]` | The names on the record, each in quotes, the person or couple it is about first |
| `--place` `PLACE` | Where, as the record writes it ("Fairview, Kansas") |
| `--year` `YEAR` | The year of the event (1871, or "about 1840") |
| `--date` `DATE` | The date of the event, in place of --year (1871-03-04) |
| `--kind` `KIND` | What it records: birth, death, marriage, census, residence or another claim type |
| `--page` `ADDRESS` | The web address of the page, or the page's own number |
| `--from-file` `FILE` | A YAML or JSON list of up to 100 records, each with who, place, year or date, kind and page |
| `--json` | The same content in fields |
| `--root` `PATH` | Archive root (overrides auto-detection) |

## `fha calendar`

What happened in the family this month, or on this day?

```text
What happened in the family this month, or on this day?

  fha calendar                 This month: births, marriages, deaths, arrivals
  fha calendar june            Any month, by name or number
  fha calendar june 14         One day (also 06-14, 6/14, 14 june)
  fha calendar today           Today's anniversaries
  fha calendar --week          Today and the six days after it
  fha calendar --include-suggested
                               Count suggested claims too, each marked
  fha calendar --json          The same answer as machine-readable JSON
  fha calendar --birthdays     Living relatives' birthdays in the next 30 days
                               (private: for you only, never in a shared copy)
  fha calendar --birthdays --days 60
  fha calendar --format html   A printable wall calendar for this year
  fha calendar --format html --year 2027
                               The same, for another year

Only dates recorded to the month or day appear. The text views write nothing;
the wall calendar writes one private page under generated/views/ and names
living relatives, so keep it to yourself.
```

| Argument | What it does |
|---|---|
| `[WHEN ...]` | A month or a day (default: this month) |
| `--week` | The week starting on the day given (default: today) |
| `--include-suggested` | Count suggested claims as well as accepted ones; each line resting only on suggested claims is marked |
| `--birthdays` | Living relatives' coming birthdays (private; for you only) |
| `--days` `N` | With --birthdays: how many days ahead (1 to 366, default 30) |
| `--json` | Machine-readable JSON output |
| `--format` `{text,html}` | text (default), or html for a printable twelve-month wall calendar under generated/views/ |
| `--year` `YYYY` | With --format html: the year to print (default: this year) |
| `--root` `PATH` | Archive root (overrides auto-detection) |

## `fha date`

Convert a date from the old calendar, a church feast or the Hebrew calendar

```text
Dates written in another calendar: the old (Julian) calendar, a church feast,
or the Hebrew calendar. Prints the same day in today's calendar, its weekday,
and the lines to put in a claim.

  fha date convert "11 Feb 1731/32" --from julian
  fha date convert 1918-02-14 --from gregorian
  fha date convert "15 Nisan 5650" --from hebrew
  fha date feast Michaelmas 1850
  fha date feast Pokrov 1880 --church orthodox

Pure arithmetic: nothing in the archive is read or written.
```

### `fha date convert`

Convert a date from the old, today's or the Hebrew calendar

```text
Convert one date. Julian or Gregorian: 1732-02-11, "11 Feb 1732", "February 11, 1732", "Feb 1732", 1732, and a double year such as "11 Feb 1731/32". Hebrew: "15 Nisan 5650", "14 Adar II 5784".
```

| Argument | What it does |
|---|---|
| `DATE` | The date as the record writes it |
| `--from` `{julian,gregorian,hebrew}` | The calendar the record uses: julian (the old calendar, "Old Style"), gregorian (today's) or hebrew |
| `--json` | Machine-readable JSON output (one object) |
| `--root` `PATH` | Accepted and ignored: this command needs no archive |

### `fha date feast`

The day a church feast or fast fell on in one year

```text
The day a church feast or fast fell on in one year. Names are matched exactly (accents and case aside): "Michaelmas", "St Stephen", "Easter Monday", "Pokrov". An unknown name lists the ones known.
```

| Argument | What it does |
|---|---|
| `NAME` | The feast, as the record names it |
| `YEAR` | The year, e.g. 1850 |
| `--church` `{western,orthodox}` | western (Catholic and Protestant, the default) or orthodox (kept in the old calendar) |
| `--json` | Machine-readable JSON output (one object) |
| `--root` `PATH` | Accepted and ignored: this command needs no archive |

## `fha repositories`

Where are the records? Archives and record sites for a place, year and kind of record.

```text
Where are the records? Archives and record sites for a place, a year and a kind
of record, from the list that ships with the tools.

  fha repositories --place l-xxxxxxxxxx --year 1911 --record death
  fha repositories --place Fairview --year 1860 --record birth
  fha repositories --country "United States" --year 1880 --record census

A place with dated history is looked up under the government that held it in
that year and under the country it is in today; each line says which. Every
line says what it costs and how to reach it. Read-only.
```

| Argument | What it does |
|---|---|
| `--place` `L-ID|TOWN` | A registered place, by l-id or name |
| `--country` `NAME|CC` | A country by name or two-letter code, for a place not registered yet |
| `--year` `YYYY` | The year the record was made |
| `--record` `KIND` | Kind of record: birth, baptism, marriage, death, burial, grave, census, military, immigration, probate, land, newspaper, church |
| `--topic` `{jewish,african-american}` | A topic list: jewish or african-american |
| `--access` `{free,paid,any}` | free keeps free and free-with-account; paid keeps paid and part-paid |
| `--limit` `N` | How many to list (default 10) |
| `--json` | Machine-readable JSON output |
| `--root` `PATH` | Archive root (overrides auto-detection) |

## `fha photoindex`

Scrape photo metadata into .cache/photos.sqlite

```text
Make your photo library searchable without opening Lightroom.

  fha photoindex                       Scan the photos root into the catalog
  fha photoindex find --person <p-id>  Every photo of someone
  fha photoindex gallery --person <p-id>  A clickable HTML page of the same photos
  fha photoindex triage --top 20       Un-filed photos to process next
  fha photoindex tag-person <p-id>     Tag a face across every copy
  fha photoindex untag-person PHOTO <p-id>  Take a wrong tag back off one photo
  fha photoindex publish <photos or folder>   Mark photos for the family site
  fha photoindex set-summary <path> --text "..."   Update a photo's AI summary

Photos are never renamed; identity lives in the embedded metadata.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--full` | Rescan every file via exiftool, bypassing the incremental mtime/size check |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

### `fha photoindex find`

Query the photo catalog

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--person` `p-id` | Photos resolved to this p-id (any confidence tier) |
| `--keyword` `TERM` | Case-insensitive substring match against cached keywords |
| `--edtf` `EDTF` | Bounds-overlap filter against each photo's resolved date |
| `--text` `TEXT` | Full-text search over title/caption/comment/keywords (photo_fts) |
| `--files` | Show every matching raw row instead of one path per group |
| `--under` `PATH` | Only groups with a variant under this folder (relative to the photos root) |
| `--not-under` `PATH` | Drop groups with any variant under this folder (relative to the photos root) |

### `fha photoindex gallery`

Build a clickable single-file HTML page of the matching photos

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--person` `p-id` | Photos resolved to this p-id (any confidence tier) |
| `--keyword` `TERM` | Case-insensitive substring match against cached keywords |
| `--edtf` `EDTF` | Bounds-overlap filter against each photo's resolved date |
| `--text` `TEXT` | Full-text search over title/caption/comment/keywords (photo_fts) |
| `--out` `FILE` | Write the page here instead of the default generated/gallery/ landing spot |
| `--under` `PATH` | Only groups with a variant under this folder (relative to the photos root) |
| `--not-under` `PATH` | Drop groups with any variant under this folder (relative to the photos root) |

### `fha photoindex triage`

Rank unprocessed photo groups by evidence signals

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--top` `N` | Show this many top candidates (default 10) |
| `--under` `PATH` | Only rank groups with a variant under this folder (relative to the photos root) |
| `--not-under` `PATH` | Skip groups with any variant under this folder (relative to the photos root) |

### `fha photoindex report`

List photo groups with conflicting variant dates

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |

### `fha photoindex reconcile`

Re-match moved photos by name and SOURCE: keyword; flag the rest as missing

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--with-exif` | Read embedded SOURCE: keywords from untracked files to re-match missing paths (requires exiftool) |
| `--dry-run` | Report the rematch/missing/new-file plan without changing the cache |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

### `fha photoindex tag-person`

Say who is in photos: write their p-id into them as a keyword

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `p-id` | Person to tag |
| `--from-face-tag` `TAG` | Tag every photo whose cached face region carries this name |
| `--paths` `PATH [PATH ...]` | Tag these specific catalog paths |
| `--dry-run` | Preview the candidate list without writing or prompting |

### `fha photoindex untag-person`

Take the p-id keyword of somebody who is not in a photo off it again

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `PHOTO` | The photo, as fha photoindex find prints it (or its file path) |
| `p-id` | Person whose tag to remove |
| `--dry-run` | Preview the photo list without writing or prompting |

### `fha photoindex publish`

Mark photos for the family site (PUBLISH: Family Site), with an album or a related person, event or place

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `PHOTO-OR-FOLDER [PHOTO-OR-FOLDER ...]` | Photos (as fha photoindex find prints them, or file paths) or folders |
| `--album` `NAME` | Also write ALBUM: NAME (the site shows albums listed in fha.yaml site: albums:) |
| `--related` `ID` | Also write RELATED: ID for a person, event or place the photo belongs with (repeatable) |
| `--remove` | Take the marks off instead (PUBLISH, or only the --album / --related ones named) |
| `--recursive` | Include photos in subfolders of a folder target |
| `--dry-run` | Preview the changes without writing or prompting |

### `fha photoindex set-summary`

Write an AI summary into a photo's comment, keeping what a person wrote there

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `[PATH]` | One catalog photo path to write (as printed by fha photoindex find) |
| `--group` `GROUP-ID` | Write every variant in this photo group instead of one file (e.g. "SOURCE:s-ab12cd34ef") |
| `--text` `TEXT` | The new summary text (stored AI-marked, as "AI: <text>") |
| `--append` | Keep an existing AI summary and add this one below it instead of replacing it |
| `--dry-run` | Preview the old and new comment per file without writing or prompting |

## `fha xref`

Cross-reference accepted/parked claims for corroboration/contradiction candidates

```text
Find which of your facts back each other up and which ones conflict.

  fha xref                Every pair in the archive, person by person
  fha xref --around ID    Only the pairs around one record: a source (s-...), one
                          fact on it (c-...) or a person (p-...)
  fha xref --around ID --include-suggested
                          Also hold them against facts nobody has reviewed yet

Read-only: it lists pairs that agree, pairs that conflict, and pairs whose dates
agree but whose places you should check. Record what you decide with
`fha confirm xref`. It never writes to the archive.

--around is the one to use after reviewing a record. It lists the same pairs the
whole list has, those that conflict first, and reads only the facts of the people
concerned, so it stays short and quick in a large archive.

Suggested facts nobody has reviewed yet are left out, and the list ends by saying
how many. --include-suggested compares them too, so you can see whether another
record already backs a new fact. Every such pair says it is not settled: review
the fact before you record what the pair shows.
```

| Argument | What it does |
|---|---|
| `--around` `ID [ID ...]` | Show only the pairs around these records: a source or one of its claims (the pairs it is one side of), or a person (every pair of theirs). |
| `--include-suggested` | Also compare suggested claims nobody has reviewed yet. Each such pair is marked as not settled. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha cooccur`

Find people who keep showing up together (shared sources, places, organizations)

```text
Find people who keep showing up together: possible relatives or associates.

  fha cooccur                  Pairs sharing sources, places, or organizations
  fha cooccur --threshold 3    Require more shared sources before suggesting a pair

Read-only: confirm a pair with `fha confirm cooccur`, or set it aside with
`fha confirm dismiss`.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--threshold` `N` | Minimum distinct shared sources for a person co-occurrence candidate (default: 2). |

## `fha report`

Generate the session research report (refresh, diff, render)

```text
Your session briefing: what's new and what to work on next.

  fha report                    The research feed (discoveries first, chores next)
  fha report --full             Everything, not just the highlights
  fha report --section NAME     Just one section
  fha report --live             Check every record and look through the document
                                folders now, however long it takes
  fha report --section questions-to-ask
                                Before a call or visit: your open questions,
                                by who to ask (their ask: line), high first

Refreshes the index and compares against last session. When checking every
record takes long, it shows what the last whole check (fha lint) found and says
when that was. Usually you'll hear this narrated by asking "what should I work
on?".
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--full` | Ignore the snapshot baseline (everything looks new) |
| `--section` `NAME` | Print only this section (still refreshes and records the full snapshot) |
| `--live` | Check every record, and look through the document folders, now instead of showing what the last whole check found |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha packet`

Build a person export packet (profile, timeline, sources, files, photos) and zip it.

```text
Bundle everything about one person into a zip to share with family.

  fha packet <p-id>              Build the packet (profile, timeline, events, sources, photos)
  fha packet <p-id> --dry-run    Preview what's included and what's withheld

A private family export, not a public website. Living people and restricted
material are withheld by default; opt in per export with the --include flags.
```

| Argument | What it does |
|---|---|
| `p-id` | Curated person to export. |
| `-o`, `--out` `PATH` | Output directory (default: 'out/' under the archive root). |
| `--include-research` | Include the person's research.md alongside the profile. |
| `--include-restricted` | Include restricted (non-DNA) sources. Excluded by default. |
| `--include-dna` | Include DNA sources and events, together with --include-restricted (neither flag opens DNA alone). |
| `--no-photos` | Skip photo gathering entirely (no photoindex required). |
| `--dry-run` | Preview the packet path and checks without writing files. |
| `--overwrite` | Replace an existing same-name packet directory/zip. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha places`

Place registry hygiene (lint) and recurrence detection (candidates)

```text
Keep your places tidy, fill in their coordinates, and record what you learn.

  fha places lint                    Check the place registry for problems
  fha places candidates              Place text that recurs often enough for a registry entry
  fha places candidates --register   Register all of them at once (one list, one yes)
  fha places candidates --unsettled  Every unlinked name, the ones records disagree over first
  fha places candidates --person p-id  One person's places, and which may be one place
  fha places link [--apply]          Link claims to the registered places their text names
  fha places geocode (--place l-id | --all)  Fill in coordinates from GeoNames (one table, one yes)
  fha places set l-id [--coords "LAT, LON"] [--kind WORD] [--aka NAME]... [--history "PERIOD | HIERARCHY"]...
  fha places note l-id --text "..."  Append a dated research note to the place
  fha places edit-note l-id --old-text "..." --text "..."  Rewrite one existing note
                                     (--old-text is the note's whole paragraph)
  fha places page l-id [--dry-run]   Give a place a page of its own to write in

"Am I spelling this town three different ways?", "which place should become a
real entry?", "fill in the coordinates for these towns", "move the pin",
"note what I found out about this town", "I want to write up the family home."
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha places lint`

Check places/places.yaml + claims.place_id for registry hygiene

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--all` | List every place that does not say its country and every name written two ways, not only the first 10 of each. |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

### `fha places candidates`

Find the places that claims name often and your list of places does not have yet

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--threshold` `N` | Minimum occurrences for a candidate cluster (default: 3, or 1 with --unsettled). |
| `--unsettled` | List every unlinked place name, one-offs too: first the names that make two records of one birth, death or marriage disagree, then those that could not be compared, then the rest. Lists only. |
| `--person` `P-id` | List the places on one person's facts in date order, the ones that may be one place, and other people's facts with the same words. Lists only. |
| `--all` | With --unsettled: print every name of the last section, not only the first 40. |
| `--include-suggested` | Also cluster place_text on status: suggested claims (normally excluded): a one-time scan of a backlog not yet reviewed, e.g. right after a fresh `fha gedcom import`, not the everyday view. |
| `--register` | Register a place for every cluster listed and link its claims: one list, one yes. Coordinates come from GeoNames data already saved; nothing is downloaded. |
| `--dry-run` | With --register: show the list without asking or writing. |

### `fha places link`

Link existing claims to the registered places their place text names

```text
Link claims written before their place was registered. A claim is linked when its place text names exactly one registered place: the first part is the name of the place or another name for it, and every other part is in its hierarchy ("Chicago, Cook, Illinois" for Chicago, Cook County, Illinois, USA). The place text itself is never changed. Shows what it would link; --apply writes it.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--apply` | Write the links (without it, nothing is written). |

### `fha places geocode`

Fill in coordinates, missing county/state/country and spellings from GeoNames

```text
Match places without coordinates against GeoNames, the free world gazetteer: towns, villages, counties, states and countries. The data is downloaded once into .cache/geonames/ (only the countries your places name). Every match is shown in one table and nothing is written until you answer yes. A place that has coordinates and whose hierarchy stops before a country keeps them and gets the county, state and country of the nearest town. Places that could be more than one GeoNames entry are listed with the command that settles each.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--place` `l-id` | Geocode only this place. |
| `--all` | Every place with no coordinates, or with a hierarchy that stops before a country. |
| `--country` `NAME` | Fetch this country's GeoNames data too, once. Needed for a place that has only coordinates when no other place names its country; with --place, only that country's towns are looked at. |
| `--offline` | Never download; match only against GeoNames data already saved. |
| `--dry-run` | Show the same table without asking or writing. |

### `fha places set`

Set a place's coordinates, kind, other names or names over time (each replaces what was there)

| Argument | What it does |
|---|---|
| `l-id` | The place to update. |
| `--coords` `"LAT, LON"` | New coordinates, latitude first, e.g. "39.8000, -95.6000"; degrees, minutes and seconds work too, as a gravestone gives them, e.g. "39°33'47"N, 95°07'18"W". |
| `--aka` `NAME` | One also-known-as name, taken verbatim, commas and all ("Washington, D.C." is one name); repeat the flag for more. The given set replaces the old list; a lone `--aka -` clears it. |
| `--history` `"PERIOD | HIERARCHY"` | One names-over-time entry; repeat the flag for more (replaces the old list; a lone `--history -` clears it). |
| `--kind` `WORD` | What the place is now: one word such as cemetery, church or farm (the words of SPEC §15 plus any `place_kinds:` in fha.yaml); a lone `--kind -` takes the kind off. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha places note`

Append a dated research note to a place

| Argument | What it does |
|---|---|
| `l-id` | The place the note is about. |
| `--text` `TEXT` | The note, in your own words (loose citations welcome). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha places edit-note`

Rewrite one existing research note on a place (named by its whole current paragraph)

```text
Rewrite one existing research note on a place; the other notes are untouched. --old-text names the note by its exact current text: give the whole paragraph, word for word, not one sentence of it. If it is only part of a note, is not found, or appears more than once, nothing is written and the message says which.
```

| Argument | What it does |
|---|---|
| `l-id` | The place whose note is being corrected. |
| `--old-text` `TEXT` | The note's current text: the whole paragraph, exactly as it stands. |
| `--text` `TEXT` | The corrected note text. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha places page`

Give a place a page of its own to write in

```text
Make the page for one place: places/{name}_{l-id}.md, a file of your own for what the place is, its stories and your working notes. The facts at the top and the lists of who was there, what happened there and which records mention it are kept up to date by `fha views places`. In Obsidian link mode the place's generated note becomes the page, so links to it still work. A page already there is never overwritten.
```

| Argument | What it does |
|---|---|
| `l-id` | The place to make the page for. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Say what would be written, and write nothing. |

## `fha gedcom`

Derive a GEDCOM 5.5.1 export from relationships + accepted vitals.

```text
Export your tree to a GEDCOM file for another genealogy app.

  fha gedcom --all                        Export everyone
  fha gedcom <p-id> --mode descendants    Export from one person, down the line
  fha gedcom <p-id> --mode ancestors      Export from one person, up the line
  fha gedcom --all --out family.ged       Choose the output file
  fha gedcom --all --basic --out dna.ged  For a DNA site: names, dates, places
                                          and family links only

Living people are redacted by default (use --include-living to override). GEDCOM
is the portable format Ancestry, RootsMagic, and others read; it is a one-way
export, never re-imported as truth.

Importing a GEDCOM from Ancestry or another program? That is the separate
`fha gedcom import <file.ged>`; this command is the exporter.
```

| Argument | What it does |
|---|---|
| `[p-id]` | Seed person for traversal (omit with --all). |
| `--mode` `{descendants,ancestors,connected}` | Traversal from the seed (default: descendants). |
| `--generations` `N` | Depth cap for descendants/ancestors (default: unlimited). |
| `--all` | Export every person in the index. Do not combine with a p-id (they conflict); --all needs no --mode. |
| `--include-living` | Export living/unknown persons in full (default: redacted). |
| `--basic` | For a DNA site: only names, sex, birth/death/marriage dates and places, and family links. No sources, citations or archive IDs leave the archive. |
| `--out` `FILE` | Write to FILE (default: stdout). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha gedcom import`

```text
Bring a tree from Ancestry (or any genealogy program) into your archive.

  fha gedcom import family-tree.ged            Show the plan; writes nothing
  fha gedcom import family-tree.ged --apply    Do the import

Download your tree as a GEDCOM (.ged) file, then run this. The file itself is
filed as one source (your original untouched); every person becomes a record
with their dates; every statement becomes a suggested fact for you to review
later, family by family. Nothing imported is treated as proven. Photos your
old program linked are looked for in your photo folders. Re-importing
the same file is refused, and a failed import cleans up after itself.

Downloaded your tree again later? Run this on the newer file. The plan shows
only what changed since the earlier download: the new people, the new
statements, and each one the newer file says differently. With --apply only
those are added. Nothing you have reviewed or edited is changed, and each
statement that disagrees with what you had gets an open question. People it
cannot match for certain are listed with the reason, and nothing is added
for them.

  --plan-out FILE      Also write the full, uncut plan text to FILE.
  --confirm-matches    Show the people the plan names one likely match for,
                       and ask whether they are the same people.
  --as-new-tree        Treat a newer download as a separate tree instead.
```

| Argument | What it does |
|---|---|
| `FILE.ged` | The GEDCOM file to import (e.g. an Ancestry tree download). |
| `--apply` | Write the records (default: print the dry-run plan only). |
| `--plan-out` `FILE` | Also write the full (uncapped) plan text to FILE; refused inside the archive except its out/ folder. |
| `--as-new-tree` | Import every person as new even if this looks like a newer download of a tree already imported. Every person arrives a second time, which is usually not what you want. |
| `--confirm-matches` | For a newer download: show the people the plan could not match for certain but names one likely person for, and ask once whether they are the same people. On yes they are matched for this run; on no, nothing is added for them. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha wikitree`

Render a curated profile to the WikiTree dialect (refs, spacetime spans, links).

```text
Render a person's profile into WikiTree's markup for a family-tree wiki.

  fha wikitree <p-id>              Print the WikiTree-dialect profile
  fha wikitree <p-id> --out FILE   Write it to a file

Turns a curated person's profile prose and its citations into the wiki markup
WikiTree expects. Privacy rules are enforced: restricted material is withheld.
```

| Argument | What it does |
|---|---|
| `p-id` | Curated person to export. |
| `--out` `FILE` | Write to FILE (default: stdout). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha process`

File a scan or photo and make its record

```text
File a new document or photo into the archive with a permanent ID.

  fha process <file>                        File one document or photo
  fha process <photo> --more <file> ROLE    Attach another file to its source
  fha process s-4f5f215e60 --more <file> back
                                            The same, naming the source by its id
  fha process refile <s-id> --to photos|documents [--dest SUB]
                                            Move a filed file to the other root
  fha process <photo> --variants one        A photo with its back beside it: file
                                            both as one source without being asked
                                            (or --variants separate)
  fha process <photo> --dest "Cemetery Visit 2021"
                                            File an inbox photo into that folder of
                                            your photo library (default: _from-archive)
  fha process "inbox/scans/*"               File many at once: one preview of them
  fha process <file> <file> <folder>        all, one question, then each is filed
                                            (--yes files them without asking)
  fha process <file> --dry-run              Preview, write nothing

Documents are renamed with their new ID (the old name is kept as provenance);
photos are never renamed. This step is mechanical; drafting claims and
reviewing them come after, through the process-source and review-claims skills.
```

| Argument | What it does |
|---|---|
| `FILE [FILE ...]` | Asset file to process (or the processed asset, with --more); a folder triages its photos, or files a notes.md bundle as one source. Name several files and bundle folders, or a pattern such as "inbox/scans/*", to see one preview and file them all with one yes. Put the names before the options |
| `--root` `PATH` | Archive root |
| `--type` `TYPE` | What kind of source this is, e.g. census (default: other). Any type but photo files the asset in the documents root whatever its extension, so a scanned record supplied as a .jpg is filed as a record. A file already in the photo library is never moved out of it: the record is typed as asked and `fha process refile` is named as the way to move the file |
| `--title` `TITLE` | Source title (also seeds the slug) |
| `--slug` `SLUG` | Explicit filename slug |
| `--date` `DATE` | Source date, e.g. 1880, 1880-06-15, or 'about 1880' |
| `--more` `FILE ROLE` | Attach FILE to an existing source as ROLE[:copy], e.g. back or record:b. The source is named first, by its s-id or by one of its files |
| `--dest` `SUBPATH` | The folder of your photo library to file a photo into, when filing it out of the inbox, e.g. --dest "Cemetery Visit 2021". Without it the photo is filed in the library's _from-archive folder (or the folder fha.yaml's photos_filing_folder: names). Also applies to the photos of a notes.md bundle folder |
| `--people` `p-ids` | Comma-separated p-ids of the people in this photo, document or notes.md bundle folder, e.g. "p-de957bcda1,p-ab3c8f0e12". They go into the record's people: list, and into each photo as a keyword. Use `fha photoindex tag-person` to tag photos already processed. |
| `--physical-location` `HOLDER` | Who keeps the paper original of a scanned document, e.g. "Aunt Ruth". It is recorded on the source with the current month as the date. Without it you are asked when filing a scan (press Enter to skip) |
| `--variants` `{one,separate}` | When the photo has variations beside it (a back, a second print, a crop), process them as one source or as separate sources without being asked: the answer to the [one / separate / skip] question, for scripts and agents |
| `--yes` | With several files: file them without asking, after the preview. One file is never asked about |
| `--expect` `LIST` | With several files: file them only if everything is as it was in the preview you looked at. If a file, its notes or where it goes is not the same, nothing is filed. The preview of --dry-run ends with the command, with what to give here in it |
| `--dry-run` | Preview without writing |

### `fha process refile`

```text
Move a filed source file to the other asset root to correct how it was filed.

  fha process refile s-2b3c4d5e6f --to photos --dest 1880s    records drawer -> photo library
  fha process refile s-2b3c4d5e6f --to documents --type census   photo library -> records
  fha process refile s-2b3c4d5e6f --file scan-back.jpg --to photos --dest 1880s

Fixes a filing decision after the fact: a scan processed as a document that
belongs in the photo library, or a photo that is really a record. The file is
moved, renamed for its new root's rules, and the source record updated, all in
one transaction. Reorganizing within a root is not this command: move files
freely and run `fha reconcile`. Preview with --dry-run first.
```

| Argument | What it does |
|---|---|
| `s-id` | The source whose file is filed in the wrong root, e.g. s-2b3c4d5e6f |
| `--to` `{photos,documents}` | Which root the file belongs in |
| `--file` `NAME` | Which of the record's files to move, by name; needed only when the record lists more than one |
| `--dest` `SUBPATH` | Destination folder under the target root, e.g. "1880s" or "Family/Hartley". With --to photos it defaults to the photo library's filing folder (_from-archive, or fha.yaml's photos_filing_folder:); with --to documents it defaults to the source's own folder when it has one, otherwise documents/{type}/ |
| `--type` `TYPE` | What kind of source this really is, e.g. census. Rewrites source_type: and moves the record to sources/{type}/ in the same transaction; the source's other documents move to documents/{type}/ with it. Required with --to documents when the record is still typed photo, because a scan leaving the photo library is not a family photo any more |
| `--yes` | Skip the photo-catalog confirmation (--to documents) |
| `--dry-run` | Preview without writing |
| `--root` `PATH` | Archive root |

## `fha capture`

Save a web page, a scan or a photo in your inbox, to file later

```text
Clip an open web-record page into your inbox to process later.

  fha capture --url URL              Capture a page (HTML piped on stdin)
  fha capture --asset saved.html     Capture from a saved page file
  fha capture --path PATH            Register a file that must never move
  fha capture --ingest               Sweep staged capture bundles into the inbox

Writes a stub in inbox/, never a finished source; a later `fha process` turns it
into a real record. It reads only the page you already have and never logs in.
--path is different: it never reads anything, it just remembers where a file
(often a photo) already lives, so it enters the queue without being moved.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--url` `URL` | Source page URL (the record being captured) |
| `--title` `TITLE` | Override the captured title |
| `--type` `TYPE` | Override the inferred source_type (controlled vocabulary) |
| `--date` `DATE` | Override the source's own date, e.g. 1880 or 'about 1880' |
| `--asset` `FILE` | Asset to stage alongside the stub (an image, or the saved page HTML) |
| `--path` `PATH` | Register a file that must stay exactly where it is (a photo library is never reorganized). Writes a pointer stub only; never moves, renames, or reads the file itself |
| `--note` `TEXT` | A note to record with --path (goes in the stub body) |
| `--ingest` `[DIR]` | Sweep staged capture bundles from DIR (default: the capture_staging folder or fha-inbox in your Downloads folder) into the inbox |
| `--host` | Run as the browser native-messaging host (stdin/stdout framed JSON); launched by the companion, not by hand |
| `--install-host` | Register the native-messaging host manifest for the browser |
| `--extension-id` `ID` | Companion extension id for --install-host allowed_origins |
| `--host-manifest-dir` `DIR` | Override where --install-host writes the manifest (default: the browser's native-messaging hosts dir) |
| `--browser` `{chrome,edge}` | Target browser for --install-host paths/registry (default: chrome) |
| `--dry-run` | Preview without writing |

## `fha convert-mining`

```text
Migrate a legacy transcript-mining project into archive records (one-time).

  fha convert-mining            Print the conversion plan (dry run, writes nothing)
  fha convert-mining --apply    Write the records

Dry-run by default. It reads a `mining/` folder of old text files and turns it
into sources, suggested claims, stories, and questions. Run it once: re-applying
mints fresh IDs and would duplicate everything, so review the plan, then apply.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (contains mining/) |
| `--apply` | Write the records (default: dry-run plan only) |

## `fha claim`

Accept, dispute or correct one or more claims (your decision, written to the record)

```text
Record your verdict on a suggested fact.

  fha claim <c-id> --status accepted   Confirm a fact (stamps today's date)
  fha claim <c-id> --status disputed|rejected|superseded
  fha claim <c-id> --status suggested  Looked at it, cannot settle it yet
                                       (stays suggested, dated today)
  fha claim c-a c-b c-c --status accepted   One verdict for several claims at once
  fha claim <c-id> --place l-baba9801fa   Correct a field without touching status
  fha claim <c-id> --clear place_text     Remove an optional field (repeatable)
  fha claim <c-id> --role child:p-a --role parent:p-b,p-c --status accepted
                                       Say who is who on it, and accept it

Only you move a claim to accepted. Nothing becomes a fact until you decide here.
Accepting a death or burial claim also marks the person who died as no longer
living, so shared exports and the site can include them (--keep-living to
leave the flag alone); someone marked as living is never changed.
Correcting who is on an accepted claim moves its family ties too: person
records that list them are changed to match, and each one is named.
At least one of --status/--value/--date/--type/--place/--place-text/--persons/
--role/--confidence/--information/--evidence/--anchor/--notes/--clear is required.
--clear FIELD removes an optional field (place, place_text, date, information,
evidence, anchor, notes); an empty --place-text/--anchor/--notes is refused
rather than written as an empty line, and --value can be corrected but never
emptied (every claim needs one). Several
c-ids at once move status only: every id is checked first, and one bad id
stops the whole batch before anything is written; field corrections take
exactly one claim. Preview any change first with --dry-run.

To mint a brand-new claim onto a source, use `fha claim new` (`fha claim new --help`).
To see every fact still waiting for your verdict, use `fha claim list`.
```

| Argument | What it does |
|---|---|
| `c-id [c-id ...]` | The claim(s) to review (e.g. c-fd0000001a). Several c-ids apply one status move to each. Batches are status-only, and any bad id stops the whole batch before anything is written. |
| `--status` `{accepted,disputed,rejected,superseded,suggested}` | The review status to set; `suggested` parks a claim you looked at but cannot settle yet (it stays suggested, dated today). At least one of --status/--value/--date/--type/--place/--place-text/--persons/--role/--confidence/--information/--evidence/--anchor/--notes/--clear is required. |
| `--reviewed` `DATE` | Review date (YYYY-MM-DD); defaults to today. Only takes effect together with --status. |
| `--reviewed-by` `NAME` | Who made this review decision, written as reviewed_by: on the claim (SPEC §8.4). Defaults to "human"; give a name when several researchers share the archive. Only takes effect together with --status. |
| `--value` `TEXT` | Optionally correct the claim value (single-line scalar only). |
| `--date` `EDTF` | Optionally correct the claim's date (EDTF, e.g. 1880 or 1880-06-15). |
| `--type` `TYPE` | Optionally correct the claim type (SPEC §8.2). A relationship claim must say who is who, with --role. A subtype: that means nothing on the new type is taken off, and you are told which. |
| `--place` `l-id` | Optionally set the normalized place link. An existing place_text: (the place as the source wrote it) is left untouched; the two coexist (SPEC §15). |
| `--place-text` `TEXT` | Optionally set the place as written in the source. An existing place: link is left untouched. |
| `--persons` `p-id[,p-id...]` | Optionally replace the whole persons: list, comma-separated p-ids (every id must already have a person record). |
| `--role` `PART:p-id[,p-id...]` | Say who is who on the record, once for each part: --role child:p-… --role parent:p-…,p-…. The parts are child, parent, spouse, deceased, associate, employee, employer, enslaved, enslaver, friend, head, household_member, informant, member, midwife, neighbor, physician, witness; mother, father, son, daughter, husband and wife are read as parent, child and spouse (SPEC §8.3). The two people on a marriage are both spouses without it, unless the archive already has them as parent and child, or brother and sister: then you are asked. Each marriage is a claim of its own, so more than two spouses are refused. On a claim that already says who is who this replaces every part, so give them all. |
| `--confidence` `{high,medium,low}` | Optionally set the evidence-quality level (SPEC §8.5; separate from --status, the review state). |
| `--information` `{primary,secondary,undetermined}` | Optionally set the Mills information value (SPEC §8.5): was the informant behind this assertion there at the time (primary), reporting secondhand (secondary), or unknown. |
| `--evidence` `{direct,indirect,negative}` | Optionally set the Mills evidence value (SPEC §8.5): does the source answer the question directly (direct), only through correlation (indirect), or is it evidence of an absence (negative). |
| `--anchor` `TEXT` | Optionally set the position inside the source this claim rests on (a timestamp, page, or line, e.g. "00:14:32" or "p. 12"). |
| `--notes` `TEXT` | Optionally replace the claim's notes: (the context or detail behind it). Safe even when the existing notes: is a multi-line block (notes: > or notes: \|); the whole field is replaced, never appended. |
| `--clear` `FIELD` | Remove an optional field from the claim (repeatable): one of place, place_text, date, information, evidence, anchor, notes. The field goes whole (a multi-line value with it); comments and the other keys stay as written. Required fields (value, type, persons, status, confidence) cannot be cleared; correct them with their own flag. |
| `--confirm-deceased` | Accept a death or burial claim for a person marked living: true, or correct an accepted one onto them, after you have checked the record really is their death. The person is marked as no longer living too. Without it such a claim is refused, so a record put on the wrong person never marks someone living as dead. |
| `--keep-living` | Accepting a death or burial claim normally marks the person who died as no longer living (living: false), so shared exports and the site can include them. Pass this to accept the claim and leave their living flag as it is. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the YAML change without writing. |

### `fha claim new`

```text
Mint a brand-new claim onto an existing source record.

  fha claim new --source s-… --type occupation --value "Bookkeeper, 1874 directory" \
      --persons p-… --date 1874 --status accepted
  fha claim new --source s-… --type birth --value "Born to Thomas and Margaret" \
      --role child:p-… --role parent:p-…,p-… --date 1888-03-02

Defaults to --status accepted (typing this command is the review). Pass
--status suggested for an AI-drafted claim awaiting human review.
--role says who is who, so a birth or a relationship puts the parents in the family
tree; the two people on a marriage are both spouses without it, unless the archive
already has them as parent and child, or brother and sister. For a tie you only
suspect, use `fha person relate`. --information/--evidence/--anchor/--notes (SPEC §8.4/§8.5) mint the
Mills analysis fields and context note in the same step, instead of needing a
hand-edit right after minting. Preview any change first with --dry-run.

Many records at once, from a YAML file:

  fha claim new --from-file drafts.yaml --dry-run
  fha claim new --from-file drafts.yaml

  - source: s-4f5f215e60
    new_people:
      bride: {name: Margaret A. Cole, sex: F, birth: about 1850}
    facts:
      - type: marriage
        value: Thomas Hartley married Margaret A. Cole in Fairview
        date: February 1871
        role: {spouse: [p-de957bcda1, bride]}
        anchor: line 3
    ai_pass: {by: the model, note: read from the scan}

A fact has the keys of the flags below, and a new person those of `fha person new`
(`force: true` for somebody else of a name the archive has). The word before a new
person stands for them in the facts of that record; a later record calls them
s-4f5f215e60/bride. A new person whose name is only close to somebody's, in the
archive or in the file, is written, and a line names the other one. ai_pass
(optional) is noted in the source's ai_passes:. The new ids are noted in the file as
`id:`; leave them there.
```

| Argument | What it does |
|---|---|
| `--from-file` `PATH` | Write the new people and facts of many records in one go, from a YAML file (above). Every fact is written as suggested. A record with a mistake waits and the others go in. The new ids are noted in the file, so the same command again finishes a stopped run and writes nothing twice. |
| `--json` | With --from-file: print what was done as JSON. |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |
| `--source` `s-id` | The source this claim is cited to (e.g. s-fa1234567b). |
| `--type` `TYPE` | The claim type (SPEC §8.2). A relationship claim must say who is who, with --role. |
| `--value` `TEXT` | The human-readable summary of the assertion. |
| `--date` `DATE` | When it happened: EDTF (1880-06-15) or plain words like "about 1880". |
| `--place` `l-id` | The place, by its registry id (e.g. l-baba9801fa). |
| `--place-text` `TEXT` | The place as written in the source: alone when it has no l-id yet, or beside --place to keep the wording too. |
| `--persons` `p-id[,p-id...]` | Who the claim is about, comma-separated p-ids. Optional, but lint will flag the claim until at least one is linked. Anyone given a --role is added for you. |
| `--role` `PART:p-id[,p-id...]` | Say who is who on the record, once for each part: --role child:p-… --role parent:p-…,p-…. The parts are child, parent, spouse, deceased, associate, employee, employer, enslaved, enslaver, friend, head, household_member, informant, member, midwife, neighbor, physician, witness; mother, father, son, daughter, husband and wife are read as parent, child and spouse (SPEC §8.3). The two people on a marriage are both spouses without it, unless the archive already has them as parent and child, or brother and sister: then you are asked. Each marriage is a claim of its own, so more than two spouses are refused. |
| `--negated` | Mint a confirmed absence (SPEC §8.6): "we researched and it did not happen". For example --type marriage --negated --value "no marriage found" records confirmed-never-married. Writes negated: true and its pairing evidence: negative on the claim. |
| `--subtype` `WORD` | Free-text refinement of the type (e.g. deacon for occupation). |
| `--status` `{suggested,accepted}` | Review state to mint at (default: accepted, because a person typing this command is the review; AI callers must pass --status suggested). |
| `--confidence` `{high,medium,low}` | Evidence-quality level (SPEC §8.5). Defaults from the source's source_type (vital-record: high, interview: low, else medium). |
| `--information` `{primary,secondary,undetermined}` | Mills information value (SPEC §8.5): was the informant behind this assertion there at the time (primary), reporting secondhand (secondary), or unknown. Optional; omit if undetermined. |
| `--evidence` `{direct,indirect,negative}` | Mills evidence value (SPEC §8.5): does the source answer the question directly (direct), only through correlation (indirect), or is it evidence of an absence (negative). --negated sets this to negative automatically, and --evidence must agree if both are given. |
| `--anchor` `TEXT` | Position inside the source this claim rests on (a timestamp, page, or line, e.g. "00:14:32" or "p. 12"). |
| `--notes` `TEXT` | The context or detail behind the claim. Expected, though not required, on a substantive or low-confidence vital claim (lint W109 flags an accepted one with none). |
| `--confirm-deceased` | Accept a death or burial claim for a person marked living: true, after you have checked the record really is their death. The claim is accepted and the person marked as no longer living. Without it such a claim is refused, so a record put on the wrong person never marks someone living as dead. |
| `--keep-living` | Accepting a death or burial claim normally marks the person who died as no longer living (living: false), so shared exports and the site can include them. Pass this to accept the claim and leave their living flag as it is. |
| `--reviewed-by` `NAME` | Who accepted the claim, written as reviewed_by: (SPEC §8.4). Defaults to "human" on an accepted claim; give a name when several researchers share the archive. Refused with --status suggested. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the claim block that would be appended, without writing. |

### `fha claim list`

```text
Show every open fact: drafted for you, and not yet answered with a yes or a no.

  fha claim list                   All of them, record by record
  fha claim list --around p-...    Only those that name one person
  fha claim list --around s-...    Only those from one record

Each fact comes with its id, what it says, the date, the place and the people, how
sure the draft is, and its note. One you looked at and left open says so, with the
date. It reads the search index, opens no record and changes nothing. Answer with
`fha claim <c-id> --status accepted` (or rejected, or disputed).
```

| Argument | What it does |
|---|---|
| `--around` `ID [ID ...]` | Show only the open facts that name these people (p-...) or are on these sources (s-...). |
| `--limit` `N` | Show only the first N, and say how many more there are (default: all of them). |
| `--json` | Machine-readable: one object with the counts and the same facts, every field. "more" is how many a --limit left off. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha confirm`

Write back a decision the human made (xref/cooccur/dismiss/undismiss/place/event/discovery/search/draft/merge/unmerge)

```text
Write down a suggestion you've decided to accept.

  fha confirm xref <c-a> <c-b> --as corroborates|contradicts
  fha confirm cooccur <p-a> <p-b> --source <s-id> --subtype friend|associate|neighbor
  fha confirm dismiss <p-a> <p-b> [--not-same-person]
  fha confirm undismiss <p-a> <p-b> [--not-same-person]   (or: --list)
  fha confirm place <c-id...> (--name NAME [--hierarchy H] | --into <l-id>)
  fha confirm event <c-id|day> --title TEXT --subjects P-IDS|none [--kind TEXT]   (or: --dismiss)
  fha confirm discovery "<text>"
  fha confirm search <p-id> --repository NAME --result nil|partial|found|unavailable
  fha confirm draft <p-id|s-id|e-id|l-id|story>
  fha confirm merge <p-merged> --into <p-survivor> --reason "<why>"
  fha confirm unmerge <p-merged> [--give <c-id|s-id>:<p-id>]

Each verb writes one kind of decision you have made into the records: a
link, a connection, a place, an event, a note, a draft, or an identity merge (and
unmerge takes a wrong merge apart). Every verb previews with --dry-run first.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm xref`

Write down that two claims agree, or that they contradict each other

| Argument | What it does |
|---|---|
| `c-id-a` | First claim (e.g. c-fd0000001a). |
| `c-id-b` | Second claim. |
| `--as` `{corroborates,contradicts}` | The link to write between the two claims. |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm cooccur`

Write down how two people who keep showing up together are connected

| Argument | What it does |
|---|---|
| `p-id-a` | First person. |
| `p-id-b` | Second person. |
| `--source` `s-id` | The source that supports this connection (cited on the claim). |
| `--subtype` `{friend,associate,neighbor}` | The social relationship subtype. |
| `--accept` | Mint the claim accepted (treat this confirm as the review) rather than suggested. |
| `--reviewed` `DATE` | Review date for --accept (YYYY-MM-DD); defaults to today. |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm dismiss`

Remember a pair: not connected, or (--not-same-person) two different people

| Argument | What it does |
|---|---|
| `p-id-a` | First person. |
| `p-id-b` | Second person. |
| `--not-same-person` | Record that these are two different people, so fha report stops listing them as a possible duplicate. |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm undismiss`

Take a remembered pair back out, or list every one the archive remembers

| Argument | What it does |
|---|---|
| `[p-id-a]` | First person. |
| `[p-id-b]` | Second person. |
| `--not-same-person` | Undo a "two different people" note instead of a "not connected" pair. |
| `--list` | List every remembered pair with the command that undoes it. |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm place`

Add a place that claims name to the list of places, and link those claims to it

| Argument | What it does |
|---|---|
| `c-id [c-id ...]` | Claim(s) to relink to the place. |
| `--name` `NAME` | Name for a new place (required unless --into). |
| `--hierarchy` `TEXT` | The full place up to its country, e.g. "Topeka, Shawnee County, Kansas, USA". |
| `--into` `l-id` | Merge into this existing place instead of minting. |
| `--keep-spelling` | Write the hierarchy as you typed it, though other places write one of its names another way. |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm event`

Make an event record of one of the report's event candidates, or set it aside

| Argument | What it does |
|---|---|
| `c-id|YYYY-MM-DD` | The candidate as fha report prints it: a claim code or a day. |
| `--title` `TEXT` | Your name for the happening. |
| `--kind` `TEXT` | What kind (wedding, funeral, reunion, ...); default: the event claim's subtype. |
| `--subjects` `P-IDS|none` | Whose event it is (comma list of person codes), or none for a group event. |
| `--date` `EDTF` | Override the candidate's date. |
| `--place` `L-ID` | Override the candidate's place. |
| `--dismiss` | Not one event: stop the report offering it. |
| `--undismiss` | Let the report offer a set-aside candidate again. |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm discovery`

Write down a discovery in notes/discoveries.md, or list, change or remove one

| Argument | What it does |
|---|---|
| `[TEXT]` | What was discovered (with --edit: the new words). |
| `--refs` `IDS` | Comma-separated S-/P-/C-/L-/H- refs. |
| `--list` | Number the entries in the log, as --edit and --remove count them. |
| `--edit` `N` | Change the words of entry N (its date and links stay). |
| `--remove` `N` | Take entry N out of the log. |
| `--date` `YYYY-MM-DD` | A new entry dated this day instead of today (puts a removed entry back). |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm search`

Log a search you ran for one person in notes/research-log.md

| Argument | What it does |
|---|---|
| `p-id` | The person you searched for. |
| `--repository` `NAME` | Where you searched, e.g. FamilySearch. |
| `--result` `RESULT` | nil (nothing found), partial, found or unavailable. |
| `--terms` `TEXT` | What you typed in, e.g. "Thomas Hartley, born about 1840". |
| `--collection` `TEXT` | The collection or index searched. |
| `--years` `EDTF` | The years of records it covered, like 1875 or 1911/1925. |
| `--source` `s-id` | The source the search found (--result found). |
| `--note` `TEXT` | What was not covered (partial) or why it could not be searched (unavailable). |
| `--date` `YYYY-MM-DD` | The day you searched (default: today). |
| `--dry-run` | Preview the entry without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm draft`

Accept what an AI drafted in the record of a person, a source or an event, on a place page or in a story

| Argument | What it does |
|---|---|
| `p-id|s-id|e-id|l-id|story` | The person profile, source record (a proof argument), event record or place page whose drafts to accept, or a story in notes/narratives/ named by its file (its-name or notes/narratives/its-name.md). |
| `--dry-run` | Preview the change without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm merge`

Make two records of one person into one

| Argument | What it does |
|---|---|
| `p-merged` | The duplicate record that becomes the tombstone. |
| `--into` `p-survivor` | The record that keeps the canonical home. |
| `--reason` `TEXT` | Why these are one person; stored as merge_reason: on the tombstone. |
| `--dry-run` | Preview every edit and the rename without writing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha confirm unmerge`

Take a wrong merge apart: both people get their own facts and records back

| Argument | What it does |
|---|---|
| `p-merged` | The old record, the one whose file name starts with MERGED-INTO-. |
| `--dry-run` | Preview every line that would go back, without writing. |
| `--give` `ID:p-id` | Whose a fact or a record is that was written since the merge, as c-2b3c4d5e6f:p-2b3c4d5e6f; repeat the flag for more. A record (s-) gives the facts in it that the preview lists. What you do not give stays with the person who was kept. The preview lists them. |
| `--list-parts` | List each role (spouse, witness) that goes back with the claims, by claim and file, instead of only counting them, for an older merge whose note does not list the lines it changed. Lists every fact with no date too, where there are many. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha person`

Change a person record: new, promote, rename, set-living, set-profile-photo, set-sex, set-external-id, set-external-reviewed, tag, restrict, relate, split, estimate, edit, note

```text
Update a person's record directly, one field or section at a time.

  fha person new "Full Name" [--sex M|F|intersex|unknown] [--gender TEXT]
  fha person promote <p-id> [--into FOLDER]
  fha person rename <p-id> "New Name" [--keep-variant]
  fha person set-living <p-id> true|false|unknown
  fha person set-external-id <p-id> SITE ID [--replace | --duplicate | --remove]
  fha person set-external-reviewed <p-id> SITE [--date DATE] [--id ID]
  fha person tag <p-id> --add TAG | --remove TAG | --list
  fha person aka <p-id> --add NAME [--private [MARKER]] | --remove NAME | --list [--field FIELD]
  fha person restrict <p-id> [--off]
  fha person relate <p-id> --parent|--child|--sibling|--spouse|--remove <p-id2>
  fha person split <p-id> --as "Full Name"|--to <p-id2> --claims c-,...|--sources s-,... --reason TEXT
  fha person estimate <p-id> --birth DATE --death DATE
  fha person edit <p-id> --section biography|stories|research|questions --text TEXT [--first]
  fha person note <p-id> --section stories|research|questions --text TEXT [--first]
  fha person edit-note <p-id> --section stories|research|questions --old-text TEXT --text TEXT

new mints a brand-new person and writes their stub record. promote graduates
a direct-line stub to curated (tier flip, couple-folder filing, research
file). rename corrects a name: filename, research companion, stale generated
companions, and (when unambiguous) the couple folder's own text all follow.
set-living marks a person as living, passed away, or unknown (drives
export privacy). set-external-reviewed notes the day you last looked at
someone on another site. tag adds or removes the labels under a name, aka adds or
removes a nickname or other name (and keeps aliases: in step), and
restrict keeps a person out of what you share (a privacy change). relate jots an unsourced
family-tie belief, or removes one. split shows how a record that
holds two people would come apart, and changes nothing. estimate writes
a provisional, unsourced birth/death date. edit and note add or replace
prose in the curated profile's Biography, Stories, and Research Notes
sections.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha person new`

Start a record for a new person.

```text
Mint a brand-new person in one command.

  fha person new "Jane Doe"
  fha person new "Jane Doe" --sex F --birth 1870 --death 1940
  fha person new "Cortez" --gender "two-spirit"
  fha person new "Maria Garcia Lopez" --surname "Garcia Lopez"

Mints one p-id, writes a stub under people/stubs/, and reports where it
landed. --sex accepts M, F, intersex, or unknown (case-insensitive for M/F).
--gender is free text; omit it unless there is something to record.
--birth/--death record provisional, unsourced estimates: the archive's exact
date form (1870, 1870-06) or plain words ("circa 1870", "before 1940") -
loose wording is translated for you. A generational suffix (Jr, Sr, II, III,
IV, V, Esq) in the name is recognised automatically and never taken as the
surname. --surname overrides the filename's surname split outright, for
names no automatic split can be expected to get right (Spanish double
surnames, particles like "van der", surname-first conventions), and
--surname "" files the person with no surname at all (__henry_tudor_...).
A regnal number VI-XXX in capitals ("Henry VII", "Louis XIV") is read as a
suffix too, not a surname, unless the whole name is in capitals. A surname
that is written in capitals and looks like one ("Jinping XI", "Thi VI")
needs --surname XI to be filed under it. name: is written exactly as given
either way. A name that already has a record (same spelling, ignoring case and accents) is refused so the same person is
never filed twice; add --force when it really is someone else who shares
the name. Use `fha person relate` next to tie the new person to family, and
`fha find` to confirm the record.

  fha person new --from-file people.tsv

mints a whole list at once: one person per line, tab-separated columns name,
sex (optional) and surname override (optional; - for no surname), a header
row "name sex surname" allowed. Every row is checked first, so one bad row
means nothing is minted, and the duplicate-name check covers the whole list.
```

| Argument | What it does |
|---|---|
| `[NAME]` | The person's full name, e.g. "Jane Doe". Omit with --from-file. |
| `--from-file` `PATH` | Mint everyone in a tab-separated list instead: one person per line, columns name, sex (optional), surname override (optional; - for no surname). A bad row refuses the whole file. |
| `--surname` `TEXT` | Override the filename's surname split, for names no automatic split can be expected to get right (Spanish double surnames, particles like "van der", surname-first conventions). --surname "" means no surname at all (the file name leads with __, e.g. __henry_tudor_P-....md). name: is written exactly as given either way. |
| `--sex` `M|F|intersex|unknown` | Birth-assigned sex, if known (case-insensitive for M/F). |
| `--gender` `TEXT` | Free-text gender/identity; omit unless there is something to record. |
| `--birth` `DATE` | A provisional, unsourced birth date or estimate. |
| `--birth-place` `PLACE` | A provisional, unsourced birth place (free text). |
| `--death` `DATE` | A provisional, unsourced death date or estimate. |
| `--death-place` `PLACE` | A provisional, unsourced death place (free text). |
| `--force` | Mint even when this name already has a record, for two different people who share a name (a father and son). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the new record; write and mint nothing persistent. |

### `fha person promote`

Make a full record of a placeholder, in the folder where that person belongs.

```text
Graduate a stub to a curated person: tier flip and filing in one step.

  fha person promote p-2b3c4d5e6f
  fha person promote p-2b3c4d5e6f --dry-run
  fha person promote p-2b3c4d5e6f --into "040 Thomas Hartley + Margaret Cole"
  fha person promote p-2b3c4d5e6f --into connections/

Flips the record's tier to curated and adds any of the standard profile
sections it is still missing. A direct-line ancestor moves out of people/stubs/ into their
Ahnentafel couple folder (derived from root_person in fha.yaml; the folder is
created if it does not exist yet). Anyone with no derived position (siblings,
in-laws, friends, associates and neighbors) can still be promoted: --into
connections/ files them flat in
people/connections/ instead (SPEC §12.3), no numbering. Call with no --into at
all and a non-direct person is refused plainly, naming that command (their
stub is a legitimate resting state either way). --into overrides the
destination for a direct-line person only, and still names a folder under
people/, never stubs/. An existing research companion travels with the record;
none is ever scaffolded fresh. Requires a fresh index (`fha index`).
Preview everything first with --dry-run; a failed write rolls itself back.
```

| Argument | What it does |
|---|---|
| `p-id` | The stub to promote (e.g. p-2b3c4d5e6f). |
| `--into` `FOLDER` | File the record in this folder under people/ instead of the derived couple folder: a couple-folder name, or "connections/" for a non-direct person (SPEC §12.3). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the tier flip, move, and research scaffold without writing. |

### `fha person rename`

Correct a person's name, in their record and in the names of their files.

```text
Correct a person's name everywhere it is mechanically derivable.

  fha person rename p-2b3c4d5e6f "Betty Marsh Vance"
  fha person rename p-2b3c4d5e6f "Betty Marsh Vance" --keep-variant
  fha person rename p-2b3c4d5e6f "Maria Garcia Lopez" --surname "Garcia Lopez"

Rewrites name: (and, with --keep-variant, files the old name into
name_variants: rather than losing it), and renames the profile and research
files to match (SPEC §13's filename grammar, the same deriver `fha person
new` uses). It deletes any stale-named generated companion (timeline,
draft-queue, and an older per-person sources-index file); regenerate them
with `fha views timeline|sources-index|draft-queue <p-id>` or `fha views
refresh`. A record's ## Sources section is an inline region and travels with
the rename. When the old name appears as exactly one unambiguous
partner-name segment of the couple folder's own text, the couple folder is
renamed to match too.
The couple-folder step is the one part that can fail on its own (a program
sitting inside the folder blocks a Windows rename); everything else has
already landed if it does, and the warning names the exact retry. --surname
overrides the filename's surname split, same escape hatch as `fha person
new --surname`. Preview everything first with --dry-run; a failed live
write (before the folder step) rolls itself back.
```

| Argument | What it does |
|---|---|
| `P-id` | The person to rename (e.g. P-2b3c4d5e6f). |
| `NAME` | The corrected full name, e.g. "Betty Marsh Vance". |
| `--keep-variant` | File the OLD name into name_variants: instead of losing it. |
| `--surname` `TEXT` | Override the renamed filename's surname split, for names no automatic split can be expected to get right (Spanish double surnames, particles like "van der", surname-first conventions). --surname "" means no surname at all. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview every rename without writing. |

### `fha person set-living`

Set a person's living flag (true/false/unknown), which decides export privacy.

```text
Mark one person as living, passed away, or unknown, which decides what exports show.

  fha person set-living p-2b3c4d5e6f false    Passed away: exports may include them
  fha person set-living p-2b3c4d5e6f true     Living: redacted from every export
  fha person set-living p-2b3c4d5e6f unknown  Not sure: treated as living (safe default)

Changes exactly one line of the person's record and touches nothing else.
Preview the change first with --dry-run.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `true|false|unknown` | The new value. unknown is treated as living (the safe default). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha person set-profile-photo`

Set the portrait shown on a person's page and in the tree.

```text
Set a person's profile_photo: field (a filename, path, or s-id), resolved leniently against the photo catalog when the site is built.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `PHOTO` | A filename, path, or s-id identifying the photo. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha person set-sex`

Set or correct a person's sex: (M \| F \| intersex \| unknown).

```text
Set a person's sex: field. The numbered family-tree folders (Ahnentafel numbering) read it to place a parent in the father or mother slot. A change ends with the reminder to run `fha views brackets` (`--realign` applies any folder-number shift). brackets reads the placement out of the index, which this command brings up to date itself when it can; when it cannot, it says to run `fha index` first.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `SEX` | M, F, intersex, or unknown (case-insensitive). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha person set-external-id`

Record a person's profile id on another site (WikiTree, Ancestry, ...).

```text
Record which profile on another site is this person's, so the next capture and the WikiTree export match the right person.

  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-6084
  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-7001 --duplicate
  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-7001 --replace
  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-7001 --remove

Writes or replaces one key in external_ids: and nothing else. A key the person already has with a different id needs --replace. An id another person already holds is refused, naming them. Preview with --dry-run.

When someone has two pages on one site, --duplicate notes the second under external_duplicates: and the main page stays. --replace with a page already noted there swaps the two. --remove takes a page off once the site has merged them; if that was the main page, the one left becomes the main page. Each page keeps its own last look. `fha find --duplicate-pages` lists the people to clean up.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `SITE` | The site: wikitree, ancestry, familysearch, ... |
| `ID` | The id as the site shows it (e.g. Hartley-6084). |
| `--replace` | Replace an id the person already has for this site, or make an extra page the main one. |
| `--duplicate` | Add it as an extra page beside the main one. |
| `--remove` | Take this page off, once the site has merged the two. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha person set-external-reviewed`

Record the day you last looked at a person on another site (WikiTree, ...).

```text
Record the day someone last looked at a person on another site.

  fha person set-external-reviewed p-2b3c4d5e6f wikitree
  fha person set-external-reviewed p-2b3c4d5e6f wikitree --date 2026-11-03
  fha person set-external-reviewed p-2b3c4d5e6f familysearch --id KWCD-4PQ
  fha person set-external-reviewed --from-file looks.csv --dry-run

Writes the date (today unless --date says otherwise) under external_reviewed:
in the person's record. A newer date replaces an older one; an older one is
ignored, and the command says so. A date with no id for that site means you
looked and found no page. --id adds the id too when the person has none,
with the checks set-external-id makes. When the person has more than one page
there, --id says which page you looked at; without it the main page is dated.
An id that is on neither is refused. It is your research note: it never
reaches the family site or an export.

--from-file takes a CSV list whose first line is person,site,site_id,date
(site_id may be empty, or the column left out). Every row is checked first,
so one bad row means nothing is written. In a list, a row with no site_id
dates no page: if the person has a page on that site, the row is skipped and
named by its line, so you can apply the same list again safely. It shows what
would change and asks once; --yes answers for you.

`fha find --not-looked-at-since 2026-06-01` lists whom to look at again.
```

| Argument | What it does |
|---|---|
| `[p-id]` | The person you looked at (e.g. p-2b3c4d5e6f). Omit with --from-file. |
| `[SITE]` | The site: wikitree, ancestry, familysearch, ... |
| `--date` `DATE` | The day you looked, as YYYY-MM-DD (default: today). |
| `--id` `ID` | The page you looked at (e.g. Hartley-6084): an extra page on record, or the person's id there, to add when the record has none. |
| `--from-file` `PATH` | Take the rows from a CSV file: person,site,site_id,date. |
| `--yes` | With --from-file: skip the Apply? question (the preview still prints). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha person tag`

Add or remove a person's own labels (tags:), or list them.

```text
Add or remove the labels under a person's name on the site (a trade, a war, a lodge). A tag you add takes the spelling the archive already uses; one that is only close to an existing tag is written and flagged. Tags are your labels, never facts, and never a research status. --list shows this person's tags and the ones already in use.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `--add` `TAG` | A tag to add; repeat the flag for more. |
| `--remove` `TAG` | A tag to take off; repeat the flag for more. |
| `--list` | Show this person's tags and the tags the archive already uses. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha person restrict`

Keep a person out of the shared site, packets and exports (a privacy change).

```text
Write restricted: true on a person, which keeps them out of the shared site, packets and exports. This is a privacy change: the site you built earlier still shows them, so run `fha site --full` before you share it again (a quick `fha site` marks the folder NOT READY TO SHARE until then). --off takes a plain restricted: true back off; a typed marker such as by-request is never lifted by this command.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `--off` | Take the restriction off (the person may be shared again). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha person aka`

Add or remove a nickname or other name of a person, or list them.

```text
Add or remove one of the other names of a person (a nickname, a married name, the name at birth, a spelling variant) and keep the aliases: line in step, so a [[Peggy]] link finds her. --private writes the name as private: it is left out of aliases: and off every shared page and export. This verb never makes a private name public. --list shows every name the person carries.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `--add` `NAME` | A name to add; repeat the flag for more. |
| `--remove` `NAME` | A name to take off; repeat the flag for more. |
| `--field` `{also_known_as,name_variants,married_name,name_at_birth}` | Which kind of name: also_known_as (the default: a nickname or other spelling), name_variants, married_name or name_at_birth. |
| `--private` `[MARKER]` | With --add: keep this name off the shared site and exports. An optional marker (such as by-request) is written as given. |
| `--list` | Show every other name this person carries. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha person relate`

Write down a family tie that no source shows yet (parent, child, sibling or spouse), or remove one.

```text
Jot an unsourced family-tie belief, always recorded as a hypothesis.

  fha person relate p-2b3c4d5e6f --parent p-de957bcda1
  fha person relate p-2b3c4d5e6f --spouse p-cd795c61e0 --reciprocal
  fha person relate p-2b3c4d5e6f --child p-c4b26bb4bc --subtype adoptive
  fha person relate p-2b3c4d5e6f --parent p-de957bcda1 --working-answer h-4f20aa91c3
  fha person relate p-2b3c4d5e6f --remove p-de957bcda1     Take it away again

Appends one entry to the first person's relationships: list, naming the
second person and the role (parent/child/sibling/spouse). --subtype names
the nature of the bond (biological is the default; SPEC §8.2 also lists
adoptive, step, foster, guardian, and more). --reciprocal also writes the
mirrored entry on the second person (parent<->child flips; sibling/spouse
mirror as themselves). --working-answer names the question entry that says
why the guess is believed and what would settle it. This is always an
unsourced belief; a sourced tie comes from an accepted claim that says who is
who (`fha claim new ... --role`).

--remove takes every guess between the two people off both their records, and
any other entry whose tie no accepted claim makes (the claim was rejected, or
corrected). A tie an accepted claim makes is never removed here: the claim is
named instead, since that is where it is corrected.
```

| Argument | What it does |
|---|---|
| `p-id` | The person whose relationships: entry gets the new tie. |
| `--parent` `p-id2` | p-id2 is this person's parent. |
| `--child` `p-id2` | p-id2 is this person's child. |
| `--sibling` `p-id2` | p-id2 is this person's sibling. |
| `--spouse` `p-id2` | p-id2 is this person's spouse. |
| `--remove` `p-id2` | Take the tie to p-id2 off both records: a guess, or one no accepted claim makes (never one a claim proves). |
| `--subtype` `WORD` | The nature of the bond (SPEC §8.2), e.g. biological (default), adoptive, step, foster, guardian. |
| `--reciprocal` | Also write the mirrored entry on p-id2's record. |
| `--working-answer` `h-id` | The working answer this guess rests on (the h- id of its question entry); written as the entry's hypothesis: line. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change(s) without writing. |

### `fha person split`

Take a record that holds two people apart. Shows the plan first; --apply carries it out.

```text
Take apart a record that holds two people: a father and a son of one name, an
aunt and a niece. It shows the whole plan first, and changes nothing.

  fha person split p-de957bcda1 --as "Thomas Hartley" --sources s-7k2m9q4w1e --reason "The 1850 boy is a cousin"
  fha person split p-de957bcda1 --to p-fa7541e871 --claims c-d22ce0ac77,c-1b9d4e7a30 --reason "These are the son's"

You say which facts belong to the second person: --claims names them one by
one, and --sources takes every fact about the first person in those records.
--as makes a new record for the second person (a name already in use is
allowed), and --to gives the facts to somebody who has a record.

It says whether the dates fit: a person born after their own child, married
before being born, living after they died, or with two births that do not
agree. It says so for each of the two as divided, and for the record as it is
now, which can show you which facts to move. Then it sets the two lives side
by side, each fact with its date, place and record.

After that comes what would move: the facts, the names on each record and
event, and the family ties those facts make. Then it lists what stays for you
to look at, such as ties you typed yourself, your estimates, and the lines of
the life story and notes that rest on what moves. With --to it also says which
facts the second person has already from the same record.

No photo is ever changed. --photos says which photos marked with the first person
are likely the second one's, each with the commands that change its mark.

Nothing is changed until you add --apply. Then all of the plan is carried out,
or, if anything goes wrong, none of it, and `fha undo` takes the whole split
back.

Exit codes: 0 nothing to look at, 1 something to look at, 2 mistyped,
3 the split cannot be done as asked, and it says why.
```

| Argument | What it does |
|---|---|
| `p-id` | The person whose record holds two people. |
| `--as` `NAME` | The second person gets a new record under this name. |
| `--to` `p-id2` | The second person has this record already. |
| `--reason` `TEXT` | Why these are two people. It goes on both records. |
| `--sources` `s-id,...` | Records in which every fact about the first person is the second one's. |
| `--claims` `c-id,...` | Single facts that are the second one's. |
| `--confirm-deceased` | The second person is marked as living, and you confirm that they have died. |
| `--photos` | Also say which photos marked with the first person are likely the second one's, with the commands that change the mark. No photo is changed. |
| `--apply` | Carry the plan out. |
| `--json` | The whole plan as JSON. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha person estimate`

Write down your own estimate of when or where a person was born or died.

```text
Write a provisional, unsourced birth/death estimate: a starting guess for
the when, the where, or both.

  fha person estimate p-2b3c4d5e6f --birth 1870
  fha person estimate p-2b3c4d5e6f --birth "circa 1870" --death "before 1940"
  fha person estimate p-2b3c4d5e6f --birth-place "Kansas"   Place only, no date needed
  fha person estimate p-2b3c4d5e6f --birth -             Clear the birth estimate

DATE accepts the archive's exact date form (1870, 1870-06, 188X for "the
1880s") or plain words ("circa 1870", "before 1940", "the 1880s"); loose
wording is translated for you. --birth-place/--death-place record the where
as free text ("born in Kansas, no idea when" is real family knowledge), with
or without a date. Use - by itself to clear any field. A sourced birth/death
claim always supersedes this estimate; run `fha claim` once you have a
source. At least one of --birth/--death/--birth-place/--death-place is
required.
```

| Argument | What it does |
|---|---|
| `p-id` | The person to update (e.g. p-2b3c4d5e6f). |
| `--birth` `DATE` | A birth date/estimate, or - to clear it. |
| `--birth-place` `PLACE` | A provisional birth place (free text), or - to clear it. |
| `--death` `DATE` | A death date/estimate, or - to clear it. |
| `--death-place` `PLACE` | A provisional death place (free text), or - to clear it. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha person edit`

Replace or add to a section of a person's record (Biography, Stories or Research Notes).

```text
Replace (or append to) one prose section of a curated profile.

  fha person edit p-2b3c4d5e6f --section biography --text "..."
  fha person edit p-2b3c4d5e6f --section stories --file story.txt --append

--section picks the section: biography (## Biography), stories
(## Stories), or research (## Research Notes). Give the text with --text or
--file (exactly one; no reading from standard input). Replaces the whole
section by default; --append adds the text as a new paragraph at the end
instead. The section is created if it does not exist yet. Frontmatter and
every other section are left byte-for-byte alone.
```

| Argument | What it does |
|---|---|
| `p-id` | The person whose profile gets edited. |
| `--section` `{biography,stories,research,questions}` | Which section to edit (questions is the Open Questions list). |
| `--text` `TEXT` | The prose to write. |
| `--file` `PATH` | A file already holding the prose. |
| `--append` | Add as a new paragraph at the end instead of replacing. |
| `--first` | Add at the top, directly under the heading, instead of replacing; what is there stays below it untouched. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha person note`

Append a quick note to Stories or Research Notes.

```text
Append a quick note to Stories or Research Notes. Nothing you wrote is replaced.

  fha person note p-2b3c4d5e6f --section research --text "Check the 1880 census."

Adds TEXT as a new paragraph at the end of the section (creating it if
missing). Plain markdown, human-written; text you wrote is never rewritten
or removed. The first note replaces the section's "what goes here"
instructions, if they are still there unchanged. Refuses if the section's
<!-- private --> fencing is left unclosed, since it could not tell which
side of it the new text belongs on.
```

| Argument | What it does |
|---|---|
| `p-id` | The person whose profile gets the note. |
| `--section` `{stories,research,questions}` | Which section to append to. |
| `--text` `TEXT` | The note to add. |
| `--first` | Put the note at the top of the section, directly under the heading, instead of at the end. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha person edit-note`

Rewrite one existing Stories/Research Notes entry.

```text
Rewrite one existing entry of Stories or Research Notes; the rest is untouched.

  fha person edit-note p-2b3c4d5e6f --section research \
      --old-text "Check the 1880 census." --text "Checked the 1880 census: nothing."

The entry is named by its exact current text (--old-text): give the whole
paragraph, word for word; one sentence of it is not enough. If --old-text is
only part of an entry, is not found, or appears more than once, nothing is
written and the message says which. This command only rewrites; deleting an
entry stays a hand edit to the record file.
```

| Argument | What it does |
|---|---|
| `p-id` | The person whose entry is being corrected. |
| `--section` `{stories,research,questions}` | Which section the entry lives in. |
| `--old-text` `TEXT` | The entry's current text: the whole paragraph, exactly as it stands. |
| `--text` `TEXT` | The corrected entry text. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

## `fha source`

Change a source record: note (append), edit-note (rewrite one), extract (PDF text layer), clear-keyword (fix a stray keyword), set-primary (choose the main image), set (its date, type, citation, repository, people and web links), set-title (rename it), set-display-title and set-display-note (what a relative reads), restrict (keep it out of what you share), merge (two records into one)

```text
Update a source record directly, one field or section at a time, or merge
two records of one piece of evidence into one.

  fha source new --type proof-argument --title "..." [--people p-...]
  fha source note s-2b3c4d5e6f --text "..."
  fha source edit-note s-2b3c4d5e6f --old-text "..." --text "..."
  fha source extract s-2b3c4d5e6f [--pages 1-60] [--copy LABEL]
  fha source clear-keyword s-2b3c4d5e6f --keyword "..." [--replace-with "..."]
  fha source set-primary s-2b3c4d5e6f --file "front-scan.tif"
  fha source set-title s-2b3c4d5e6f "New title"
  fha source set-display-title s-2b3c4d5e6f "Title for relatives" [--clear]
  fha source set-display-note s-2b3c4d5e6f "A sentence for relatives" [--clear]
  fha source restrict s-2b3c4d5e6f [--off]
  fha source clear-needs-info s-2b3c4d5e6f
  fha source merge s-2b3c4d5e6f s-7q2x9c4m1k

new starts a written proof argument as a source record with no file; note
appends a hand-written paragraph to a source's ## Notes section;
edit-note rewrites one existing paragraph there (named by its exact current
text) and leaves the rest untouched; extract dumps the source PDF's embedded
text layer into a derived [Page N]-labeled companion file (needs the pypdf
helper package); clear-keyword removes (or corrects) one embedded keyword on
a documents-root file, the tool-mediated fix for a stray tag `fha lint
--with-exif` (W131) finds; set-primary chooses which photo is a source's main
image (its front, not its back), the fix `fha doctor` names; set-title
renames the record's title; set-display-title and set-display-note write
the title and the sentence a relative reads on the site; restrict keeps a source out of what you share (a
privacy change); clear-needs-info takes the "needs details" mark off a source
that came in as a bare file; merge folds the
second source into the first (files, claims, notes) and removes its record.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha source note`

Append a paragraph to a source record's ## Notes section.

```text
Add a note to the end of a source's ## Notes section.

  fha source note s-2b3c4d5e6f --text "Found in Grandma's cedar chest, 2024."

Always append-only: an existing note is never edited or removed, and nothing
outside ## Notes changes (the frontmatter and ## Claims are never touched).
A source marked superseded still accepts notes.
Preview the change first with --dry-run.
```

| Argument | What it does |
|---|---|
| `s-id` | The source to update (e.g. s-2b3c4d5e6f). |
| `--text` `TEXT` | The note to add, in your own words. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha source new`

Start a written proof argument as a source record (no file needed).

```text
Start a written proof argument as a source record.

  fha source new --type proof-argument --title "When Thomas Edward Hartley was born" \
      [--people p-de957bcda1,p-075114a0f8] [--date 2026-11-22]

Writes sources/proofs/{title}_{s-id}.md with the question, evidence, reasoning
and conclusion headings empty, ready to write in. It is the one kind of source
made without a file. Other kinds start from a document or a photo: put the file
in the inbox and run `fha process <file>`. Preview with --dry-run.
```

| Argument | What it does |
|---|---|
| `--type` `TYPE` | Only proof-argument starts without a file. |
| `--title` `TITLE` | What the argument settles, e.g. "When Thomas Edward Hartley was born". |
| `--people` `P-IDS` | Comma-separated p-ids the argument is about. |
| `--date` `EDTF` | When it was written (default: today). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the path and file text without writing. |

### `fha source edit-note`

Rewrite one existing paragraph of a source's ## Notes.

```text
Rewrite one existing ## Notes paragraph; the rest of the section is untouched.

  fha source edit-note s-2b3c4d5e6f \
      --old-text "Found in the cedar chest." --text "Found in Grandma's cedar chest, 2024."

The note is named by its exact current text (--old-text): give the whole
paragraph, word for word; one sentence of it is not enough. If --old-text is
only part of a note, is not found, or appears more than once, nothing is
written and the message says which. This command only rewrites; deleting a
note stays a hand edit to the record file. Preview first with --dry-run.
```

| Argument | What it does |
|---|---|
| `s-id` | The source whose note is being corrected. |
| `--old-text` `TEXT` | The note's current text: the whole paragraph, exactly as it stands. |
| `--text` `TEXT` | The corrected note text. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha source extract`

Save the text in a source's PDF as a file beside it.

```text
Reads the source's PDF (its primary file, or the only PDF it lists; when a second digitization is attached as primary:LABEL, the one without a label unless --copy names another) and writes the embedded text layer, page by page, into a [Page N]-labeled companion the assistant can mine like a transcript, in seconds instead of reading hundreds of pages by eye. The PDF itself is never touched. Needs the pypdf helper package (python -m pip install "pypdf>=4.0,<7.2").
```

| Argument | What it does |
|---|---|
| `s-id` | The source whose PDF to extract (e.g. s-2b3c4d5e6f). |
| `--pages` `RANGES` | Only these pages, e.g. `1-60` or `1-60,102,200-210` (default: every page). |
| `--copy` `LABEL` | Read the PDF whose files: entry carries this copy: label (e.g. `familysearch`, the label given to `fha process --more FILE primary:familysearch`) instead of the unlabeled primary. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the dump (page coverage, destination) without writing. |

### `fha source clear-keyword`

Take one keyword out of a source's file in the documents folder, or correct it.

```text
Clear or correct one embedded keyword on a source's documents-root file.

  fha source clear-keyword s-2b3c4d5e6f --keyword "Margaret Hartley"
  fha source clear-keyword s-2b3c4d5e6f --keyword "Margaret Hartley" \
      --replace-with "Margaret Cole"

Reads the file's keyword fields (IPTC Keywords, XMP dc:subject and
Lightroom's hierarchical keywords), matches --keyword case-insensitively, and
removes the exact on-file value from every field it sits in, so a keyword
typed slightly differently on the command line refuses instead of silently
doing nothing. --replace-with writes the correction into every keyword field
the file takes, skipping one that already names it (a Lightroom "People|..."
entry counts). The preview shows exactly what each field will hold.
Documents-root only (`fha lint --with-exif` W131 finds candidates);
--file NAME picks among several files listed on the source. Preview first
with --dry-run.
```

| Argument | What it does |
|---|---|
| `s-id` | The source whose documents-root file to correct. |
| `--keyword` `TEXT` | The keyword to remove, exactly as it reads (matched case-insensitively against the file). |
| `--replace-with` `TEXT` | Add this keyword in place of the one removed, in every keyword field that does not already name it. Omit to just clear it. |
| `--file` `NAME` | Which documents-root file to correct, when the source lists more than one (a filename or its files: alias). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha source set-primary`

Choose which photo is a source's main image (e.g. its front, not its back).

```text
Choose which photo is the main image of a source (its front, not its back).

  fha source set-primary s-2b3c4d5e6f --file "Smith-Farm-01400.tif" --dry-run
  fha source set-primary s-2b3c4d5e6f --file "Smith-Farm-01400.tif"

Changes only the source record's files: list: the named photo becomes the
main image (is_primary: true), and the photo that was the main
image is listed by what its name says it is (role: back, say). No photo is
renamed or touched, and the record's title and filename stay as they are.
`fha doctor` names the records whose main image is a photo's back. Preview
first with --dry-run.
```

| Argument | What it does |
|---|---|
| `s-id` | The source whose main image to change (e.g. s-2b3c4d5e6f). |
| `--file` `NAME` | The photo to make the main image: its filename, or its full files: path when two photos share a name. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha source set`

Correct a source's date, type, citation, repository, people or web links.

```text
Correct a source's date, type, citation, repository, people or web links.

  fha source set s-2b3c4d5e6f --date 1888-03-02
  fha source set s-2b3c4d5e6f --type vital-record --repository "Breton County Clerk"
  fha source set s-2b3c4d5e6f --add-person p-de957bcda1 --remove-person p-075114a0f8

Give as many as you like at once; they are written together, and `fha undo`
puts them all back. --type also moves the record and its documents to the
folders for that type (photos stay where they are). Something that looks odd is
written as you gave it, with a warning. Preview with --dry-run. For the title
use set-title.
```

| Argument | What it does |
|---|---|
| `s-id` | The source to correct (e.g. s-2b3c4d5e6f). |
| `--date` `DATE` | When the record was made: 1888-03-02, 1888, or words like "about 1880". |
| `--type` `TYPE` | What kind of source it is: artifact, book, census, creative-work, directory, dna, ephemera, interview, land-record, letter, military-record, newspaper, other, photo, probate, proof-argument, vital-record, website. The record and its documents move to that type's folders. |
| `--citation` `TEXT` | The whole citation, replacing the old one. |
| `--repository` `TEXT` | Who holds the original. |
| `--add-person` `P-IDS` | Someone the source is about (repeatable, or comma-separated p-ids). |
| `--remove-person` `P-IDS` | Take someone off its people list. Claims that name them are not changed. |
| `--add-link` `URL` | A web page that shows the record, dated today as when you looked at it (repeatable). |
| `--remove-link` `URL` | Take a web page off (repeatable). |
| `--clear` `FIELD` | Leave a field with no value: date, citation or repository (repeatable). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing or moving anything. |

### `fha source set-title`

Change a source record's title.

```text
Change the title of a source record.

  fha source set-title s-2b3c4d5e6f "1880 census, Fairview, Kansas" --dry-run
  fha source set-title s-2b3c4d5e6f "1880 census, Fairview, Kansas"

Changes only the title: line; the file name, the other details and everything
in the body stay as they are. The title is quoted when it needs to be (a colon
or a # in it is safe). The old title is printed so you can put it back.
```

| Argument | What it does |
|---|---|
| `s-id` | The source to retitle (e.g. s-2b3c4d5e6f). |
| `TITLE` | The new title, in your own words. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha source set-display-title`

Set the title a relative reads for a source.

```text
Set the title a relative reads for a source.

  fha source set-display-title s-2b3c4d5e6f "Recites at the church social, March 1879" --dry-run
  fha source set-display-title s-2b3c4d5e6f "Recites at the church social, March 1879"
  fha source set-display-title s-2b3c4d5e6f --clear

Writes display_title: under the title: line. The family site, packets and
printed reports show it wherever they name the record; the title you filed it
under, the file name and the citation do not change. Leave doubt out of it
("possibly", "check"): that belongs on the fact. --clear takes it off. The old
words are printed so you can put them back.
```

| Argument | What it does |
|---|---|
| `s-id` | The source (e.g. s-2b3c4d5e6f). |
| `[TEXT]` | The words a relative should read. |
| `--clear` | Take the line off instead of setting it. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha source set-display-note`

Set the sentence a relative reads under a source's title.

```text
Set the sentence a relative reads under a source's title.

  fha source set-display-note s-2b3c4d5e6f "Reported in the Easton paper the week after." --dry-run
  fha source set-display-note s-2b3c4d5e6f "Reported in the Easton paper the week after."
  fha source set-display-note s-2b3c4d5e6f --clear

Writes display_note: on the record: a sentence or two on what the record has to
do with the family, or why it is kept. The family site shows it under the
title, as written, and it is the caption of a record that is a picture. Your
own notes under ## Notes stay private. --clear takes it off.
```

| Argument | What it does |
|---|---|
| `s-id` | The source (e.g. s-2b3c4d5e6f). |
| `[TEXT]` | The words a relative should read. |
| `--clear` | Take the line off instead of setting it. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha source restrict`

Keep a source out of the shared site, packets and exports (a privacy change).

```text
Keep a source out of the shared site, packets and exports.

  fha source restrict s-2b3c4d5e6f --dry-run
  fha source restrict s-2b3c4d5e6f
  fha source restrict s-2b3c4d5e6f --off

This is a privacy change. It writes restricted: true, so the record is left
out of what you share. The site built earlier
still shows it, so run `fha site --full` before you share it again (a quick
`fha site` marks the folder NOT READY TO SHARE until then). --off takes a plain restricted: true back off; a typed marker
(dna, by-request) is never lifted by this command.
```

| Argument | What it does |
|---|---|
| `s-id` | The source to restrict (e.g. s-2b3c4d5e6f). |
| `--off` | Take the restriction off (the source may be shared again). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the one-line change without writing. |

### `fha source clear-needs-info`

Take the "needs details" mark off a source.

```text
Take the "needs details" mark off a source.

  fha source clear-needs-info s-2b3c4d5e6f --dry-run
  fha source clear-needs-info s-2b3c4d5e6f

A photo or PDF that came in with only its file name is marked needs_info: true,
and `fha lint` and `fha report` list it until it is described. Give it a title
(`fha source set-title`) and a date or a claim, and it leaves the list by
itself. Use this when the file name already says enough. Only the needs_info:
and needs_info_reason: lines are removed.
```

| Argument | What it does |
|---|---|
| `s-id` | The source to change (e.g. s-2b3c4d5e6f). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha source merge`

Make two source records for one piece of evidence into one.

```text
Make two source records for one piece of evidence into one.

  fha source merge s-2b3c4d5e6f s-7q2x9c4m1k --dry-run
  fha source merge s-2b3c4d5e6f s-7q2x9c4m1k

The first id is the record to keep, the second the one folded into it: an
index entry and the document it indexes, or one record saved from two sites.
The second record's files join the first (documents are renamed for it,
photos keep their names), with their SOURCE: keyword changed to match; its
claims move over with their ids; its notes, people, places, web links and AI
passes are added; and its record file is removed. Its id stays in the kept
record's aliases:, so every old link still finds it, and a merged_from:
entry lists what moved. `fha undo` takes back a merge made lately; for an
older one that entry says what to put back by hand.

Refused, with nothing written, when the two records' accepted claims are
about different people, unless they are two pages of one book:

  fha source merge s-2b3c4d5e6f s-7q2x9c4m1k --same-book --dry-run

With --same-book both records must be books. Each page picture is listed as
role: page-N, its transcript and saved web page take page-N as their copy
label, and a claim anchor with no page gets "p. N:". A page that the claims
and citation do not give is set with --keeper-page (the first id) or --page
(the second). Preview first with --dry-run.
```

| Argument | What it does |
|---|---|
| `keeper` | The source to keep (e.g. s-2b3c4d5e6f). |
| `retiree` | The source folded into it and then removed (e.g. s-7q2x9c4m1k). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the merge without writing. |
| `--same-book` | The two are pages of one volume of one edition of a book. |
| `--page` `N` | With --same-book: the printed page of the second record (236, 317-318, xiv). |
| `--keeper-page` `N` | With --same-book: the printed page of the record to keep. |

## `fha event`

Write an event record: new, add, remove, edit, note, edit-note

```text
Gather one wedding, funeral or reunion into one record and tell its story once.

  fha event new --title "Hartley-Cole wedding" --kind wedding \
      --subjects p-de957bcda1,p-cd795c61e0 --date 1871-02 --claim c-60730c8524
  fha event add <e-id> --claim c-... | --source s-... | --person p-...
  fha event remove <e-id> --claim c-... | --source s-... | --person p-...
  fha event edit <e-id> --section story --text "..."
  fha event note <e-id> --section notes --text "..."
  fha event edit-note <e-id> --section notes --old-text "..." --text "..."

Adding a claim adds the people it names and its source too. Removing takes
off only the entry named. --subjects says whose event it is; write
--subjects none for a group event that belongs to everyone there. Every verb
previews with --dry-run first. `fha report` lists happenings worth a record;
say yes to one with `fha confirm event`.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha event new`

Start an event record.

```text
Start an event record in events/ (SPEC §15a).
```

| Argument | What it does |
|---|---|
| `--title` `TITLE` | Your name for the happening. |
| `--kind` `KIND` | What kind: wedding, funeral, reunion, baptism, party, trip, ... |
| `--subjects` `P-IDS|none` | Whose event it is (comma list of person codes), or none for a group event. |
| `--date` `EDTF` | When, e.g. 1871-02-15 or 1985-07~. |
| `--place` `L-ID` | Where: a registered place code. |
| `--claim` `C-ID` | A claim that is part of the happening (repeat, or comma list). |
| `--source` `S-ID` | A source that records it, such as a photo (repeat, or comma list). |
| `--person` `P-ID` | Someone who was there (repeat, or comma list). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha event add`

Add claims, sources or people to an event.

```text
Add claims, sources or people to an event.
```

| Argument | What it does |
|---|---|
| `e-id` | The event (e.g. e-5h4rq3mh5j). |
| `--claim` `C-ID` | A claim that is part of the happening (repeat, or comma list). |
| `--source` `S-ID` | A source that records it, such as a photo (repeat, or comma list). |
| `--person` `P-ID` | Someone who was there (repeat, or comma list). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha event remove`

Take a claim, source or person off an event.

```text
Take a claim, source or person off an event.
```

| Argument | What it does |
|---|---|
| `e-id` | The event (e.g. e-5h4rq3mh5j). |
| `--claim` `C-ID` | A claim that is part of the happening (repeat, or comma list). |
| `--source` `S-ID` | A source that records it, such as a photo (repeat, or comma list). |
| `--person` `P-ID` | Someone who was there (repeat, or comma list). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha event edit`

Replace or append to an event's Story or Notes.

| Argument | What it does |
|---|---|
| `e-id` |  |
| `--section` `{notes,story}` | Which part to change: story or notes. |
| `--text` `TEXT` | The prose to write. |
| `--file` `PATH` | A file holding the prose. |
| `--append` | Add at the end instead of replacing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha event note`

Append a paragraph to an event's Story or Notes.

| Argument | What it does |
|---|---|
| `e-id` |  |
| `--section` `{notes,story}` | Which part to change: story or notes. |
| `--text` `TEXT` | The paragraph to add. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha event edit-note`

Rewrite one paragraph of an event's Story or Notes.

| Argument | What it does |
|---|---|
| `e-id` |  |
| `--section` `{notes,story}` | Which part to change: story or notes. |
| `--old-text` `TEXT` | The paragraph's current text, word for word. |
| `--text` `TEXT` | The corrected paragraph. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

## `fha story`

Write a family story: new, edit, note, edit-note, set

```text
Write down a family story, and say when it goes on the family site.

  fha story new --title "How the Hartleys came to Fairview" --date 1868/1871
  fha story edit NAME --text "..." | --file PATH [--append]
  fha story note NAME --text "..."
  fha story edit-note NAME --old-text "..." --text "..."
  fha story set NAME --title "..." | --summary "..." | --author "..." | --date 1868 |
                     --share true | --restricted true | --unset summary

NAME is the story's file name without .md. A new story is not shared until you
say so with `set --share true`. Every verb previews with --dry-run. `new` and
`set` print the command that undoes the write; `edit`, `note` and `edit-note`
show what changed, and `fha undo` brings the old words back. Words under an AI
draft mark are never rewritten by these commands.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha story new`

Start a story in notes/narratives/.

```text
Start a story. It is not shared until `set --share true`.
```

| Argument | What it does |
|---|---|
| `--title` `TITLE` | The story's name. |
| `--name` `SLUG` | File name without .md (default: from the title). |
| `--summary` `TEXT` | One sentence about the story. |
| `--author` `TEXT` | Who wrote it: a name, or a [[p-...]] link. |
| `--date` `EDTF` | The years it covers, e.g. 1868/1871. |
| `--person` `P-ID` | Someone the story is about (repeat, or comma list); written to people:. |
| `--text` `TEXT` | The first words of the story. |
| `--file` `PATH` | A file holding the first words. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha story edit`

Replace or add to a story's words.

| Argument | What it does |
|---|---|
| `NAME` | The story (file name without .md). |
| `--text` `TEXT` | The words to write. |
| `--file` `PATH` | A file holding the words. |
| `--append` | Add at the end instead of replacing. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha story note`

Add one paragraph at the end of a story.

| Argument | What it does |
|---|---|
| `NAME` |  |
| `--text` `TEXT` | The paragraph to add. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha story edit-note`

Rewrite one paragraph of a story.

| Argument | What it does |
|---|---|
| `NAME` |  |
| `--old-text` `TEXT` | The paragraph's current words, exactly. |
| `--text` `TEXT` | The corrected paragraph. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

### `fha story set`

Change one setting at the top of a story.

```text
Change one setting at a time: title, summary, author, date, created, share, restricted, or --unset one.
```

| Argument | What it does |
|---|---|
| `NAME` |  |
| `--title` `TEXT` |  |
| `--summary` `TEXT` | One sentence. |
| `--author` `TEXT` |  |
| `--date` `EDTF` | The years it covers, e.g. 1868/1871. |
| `--created` `YYYY-MM-DD` | The day it was written down. |
| `--share` `true|false` | true gives it a page on the shared site; says who it links first. |
| `--restricted` `true|false` | true keeps it out of every public output (a privacy change). |
| `--unset` `SETTING` | Take one setting out (summary, author, date, created or share). |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--dry-run` | Preview the change without writing. |

## `fha site`

Generate the static HTML family explorer (standalone snapshot or linked preview).

```text
Build a browsable family website you can open in any browser.

  fha site                Update the shareable snapshot (redacted, self-contained): only
                          what your edits reach, or every page when it must, saying why
  fha site --full         Build every page: run it before you share the site
  fha site --standalone   The same shareable snapshot, named explicitly
  fha site --linked       An unredacted local preview (for yourself, not to share)
  fha site --both         Both of those in one go: the shareable site, then the preview
  fha site page ID...     Only the pages of the records you name, and those that show them;
                          the lists and charts wait for the next `fha site`
  fha site pictures       Only make the web copy of every picture (a full build does this first)
  fha site set NAME VALUE Change a site setting in fha.yaml (builds nothing), e.g.
                          fha site set hero.focus "center 30%"; --dry-run shows it first
  fha site unset NAME     Take a setting out of fha.yaml; the site goes back to its own choice
                          fha site set home.sections "this-week, places" orders the home
                          page's sections (one left out is not shown)
  fha site set --list     Every setting, its value now and what it does
  fha site look NAME VALUE  Change the colours, text size, typefaces, spacing, portrait or
                          tile size in custom.css (builds nothing), e.g. fha site look text-size larger
  fha site look --list    Every dial, its value now and what it accepts; --reset puts one back
  fha site hide ID NAME...  Leave a part (life-map, timeline, ...) off one person, source or
                          place page (builds nothing); `fha site hide ID` lists the parts
  fha site unhide ID NAME...  Put a part back on that page
  fha site trace PAGE [PART | "words"]  Say which record, field and file a part of a built
                          page comes from, and what to edit (reads only; --json for skills)
  fha site snapshot PAGE  Take pictures of one built page at phone and desktop width
                          (reads only; --widths, --dark, --site preview, --out DIR)
  fha site --status       Say how the build is going (or how the last one ended)
  fha site --watch        Watch a running build; closing the window leaves it running
  fha site --fresh        Start over, rather than carry on from where a stopped build left off
  fha site --swap         Put a finished build that is waiting in place as it is
  fha site --background   Build with this window free; low priority, nothing to keep open
  fha site --stop         End a running build after the record it is on

A stopped build carries on from where it stopped the next time you run it.
A quick update that leaves pages for a full build marks the shared folder
NOT READY TO SHARE until `fha site --full` runs.
The site opens from a plain file with no server: build it, then open it.
Living people and restricted material are redacted by default.
```

| Argument | What it does |
|---|---|
| `[{page,pictures,set,unset,look,home,hide,unhide,trace,snapshot}]` | `page`: rebuild the pages of the records you name, and the out-of-date pages that show them; the lists and charts wait for `fha site`. `pictures`: only save the web copy of every picture, write no pages. `set` and `unset`: change a site setting in fha.yaml (build nothing). `look`: change the colours, text size, typefaces, spacing, portrait or tile size in custom.css (build nothing). `home`: write the words at the top of the home page (notes/home.md; build nothing). `hide` and `unhide`: leave a part off one person, source or place page, or put it back (the `site: hide:` key in its record; build nothing). `trace`: say which record, field and file a part of a built page, or some words on it, come from (reads only). `snapshot`: take pictures of one built page at phone and desktop width (reads the built site only; builds nothing). |
| `--text` `TEXT` | With `home`: the new home page words, written whole. |
| `--file` `PATH` | With `home`: take the new home page words from this text file. |
| `--show` | With `home`: print the home page words as they are now. |
| `[SETTING VALUE ...]` | With `page`: the record IDs. With `set`: the setting and its new value. With `unset`: the setting. With `look`: the dial and its new value. With `trace`: the page (a path in the site folder, its address, or a record ID), then a part name, #anchor or "words on the page". |
| `--page-only` | With `page`: only the pages you name (and any new page they link). |
| `--json` | With `trace`: the answer as JSON, for the page-edit skill. |
| `--list` | With `set`: show every setting, its value now and what it does. With `look`: show every dial. |
| `--dark` `[VALUE]` | With `look` and a colour dial: the colour to use on dark screens. With `snapshot`: show the page as a dark-mode screen shows it. |
| `--widths` `W,W` | With `snapshot`: the screen widths to photograph, in pixels (default 390,1280: a phone and a computer). |
| `--site` `{shared,preview}` | With `snapshot`: photograph the shared site (default) or your private preview (built with `fha site --linked`). |
| `--reset` | With `look`: put one dial (or every dial, with no name) back to the design's own. |
| `--out` `PATH` | Output directory (default: generated/site/, or generated/site-linked/ with --linked). With `snapshot`: the folder for the pictures (default: .cache/site-snapshots/). |
| `--standalone` | Self-contained, redacted snapshot safe to share (default). |
| `--linked` | Local developer preview: real paths, no copies, no redaction. |
| `--both` | Build the shareable site and your private preview in one go, into their usual folders. Pages that are the same on both are worked out once. |
| `--dry-run` | Say what the build would do now, and why: nothing, a few pages or every page. Writes nothing. |
| `--full` | Build every page, not only what your edits reach. Run it before you share the site. |
| `--changed` | The same as plain `fha site`, which already rebuilds only what your edits reach; kept so older commands still work. |
| `--fresh` | Start the build over from the beginning, rather than carry on from where a stopped build left off. |
| `--swap` | Put a finished build that is waiting (one with pages it could not build) in place as it is. Builds nothing. |
| `--quiet` | Print no progress, only what a build always printed. |
| `--status` | Say once how the site build is going, or how the last one ended. Builds nothing. |
| `--watch` | Watch a running build from this window. Closing it never stops the build. |
| `--stop` | End a running site build after the record it is on. Run the same `fha site` command to build again. |
| `--background` | Start the build in the background, at low priority, and give this window back. Watch it with --watch, stop it with --stop. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha serve`

Open the localhost workbench, a private, editable view of the archive.

```text
Start a local, private web workbench for this archive.

  fha serve                 open it in your browser on 127.0.0.1:8765
  fha serve --port 8766     use a different port
  fha serve --no-browser    start it but do not open a browser

It runs on this machine only, with no network and no login. Every button is an fha command, previewed before it writes. Stop it with Ctrl-C; nothing is lost.
```

| Argument | What it does |
|---|---|
| `--port` `PORT` | Port to listen on (default 8765). |
| `--no-browser` | Do not open a web browser on startup. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha install`

Bootstrap a new private archive with the plaintext operating layer.

```text
Copy the plaintext tools, rulebooks, and docs into a new archive and stamp it. Run this once from your clone (or unzipped download) of the public tools. Afterwards, refresh with `fha update-tools`.
```

| Argument | What it does |
|---|---|
| `ARCHIVE-PATH` | Folder for your new archive (created if it does not exist). |
| `--repo` `PATH` | Your copy of the plaintext tools (folder with manifest.json). Defaults to the tools you are running from. |
| `--dry-run` | Preview what would be installed; write nothing. |

## `fha update-tools`

Refresh an archive's tools/rulebooks from an updated public clone.

```text
Compare your archive against a newer copy of the public tools and pull in improvements. Never deletes and never overwrites your edits: anything you customized is backed up first. Run from inside your archive with --repo pointing at the updated tools.
```

| Argument | What it does |
|---|---|
| `--repo` `PATH` | Your updated copy of the plaintext tools (folder with manifest.json). |
| `--dry-run` | Preview the update plan; write nothing. |
| `--verbose` | Also list files that are already up to date. |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha working-copy`

Manage working-copy mode (synced archive without asset files).

```text
Work on a synced copy of the archive that has your records but not the big
photo and document files.

  fha working-copy on       Turn on working-copy mode (asset features pause)
  fha working-copy off      Turn it back off (asset files must be present)
  fha working-copy status   Report whether this copy is in working-copy mode

Use this on a second machine that syncs the text records but not the originals.
Read-only commands work normally; commands that touch photos/documents pause.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root. |

### `fha working-copy on`

Activate working-copy mode.

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root. |

### `fha working-copy off`

Deactivate working-copy mode (prompts for confirmation).

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root. |
| `--yes` | Skip the confirmation prompt. |

### `fha working-copy status`

Report whether working-copy mode is active.

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root. |

## `fha normalize-links`

Write every link to a person or source in your records in the same form, [[ID\|name]]

```text
Tidy the citations and cross-links in your prose to the archive's [[ ]] form,
and write each source's people:/places: and each claim's persons: one per line
with the name beside the ID, so a record says who it is about.

  fha normalize-links            Preview the rewrites (dry run, writes nothing)
  fha normalize-links --write    Apply them, showing the same diff
  fha normalize-links --obsidian --write
                                 Also point each person, source, claim and
                                 place link at its file, so Obsidian can
                                 follow it

Runs as a preview by default; a real write needs --write. Your original names
are kept as aliases, so the shortened links still resolve. With links: obsidian
in fha.yaml, every run also does what --obsidian does. A place link names its
place note once `fha views places` has written one; until then it keeps its
ID form.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--write` | Apply the rewrites (default is a dry-run preview) |
| `--dry-run` | Preview without writing (already the default; accepted so the always-preview habit works here too) |
| `--quiet` | Suppress the per-file diff (show only the summary) |
| `--obsidian` | Point each person, source, claim and place link at the record's file (Obsidian link mode); already on when fha.yaml says links: obsidian |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha backup`

Zip the archive into a dated backup beside it (restore = unzip).

```text
Copy your whole archive into one dated zip file, kept outside the archive.

  fha backup                      records-only zip in a folder beside the archive
  fha backup --include-assets     also pack the photos/documents roots
  fha backup --to D:/Backups      choose where the zip goes
  fha backup --dry-run            show the plan; write nothing

If any folder cannot be read, no zip is written at all, because a backup
missing part of your archive would look exactly like a good one. That covers
a folder that will not open, one that is a shortcut to somewhere else, and
(with --include-assets) a photos or documents folder that is not there.
Reconnect the drive or fix the folder and run it again; --allow-incomplete
writes it anyway, clearly marked, for a folder that is gone for good.

Photos and documents are not included unless you pass --include-assets (they
are often huge and often live on another drive; the output names them every
time). To restore a backup, unzip it.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--to` `PATH` | Folder to write the zip into (default: a folder named {archive}-backups beside the archive; fha.yaml `backup: path:` also sets this) |
| `--include-assets` | Also pack the photos/documents roots into the zip (default: records only) |
| `--dry-run` | Print the full plan and write nothing |
| `--allow-incomplete` | Write the backup even if a folder could not be read (the zip is named ...-INCOMPLETE.zip and lists what is missing inside it) |

## `fha helper`

Have the slow work done ahead by one small background task (on, off, status).

```text
Have the slow work done ahead, by one small task on this computer.

  fha helper on              Set it up for this archive (no administrator needed)
  fha helper off             Take it away again, and stop a round that is running
  fha helper                 Is it on, what did it do last, and what went wrong
  fha helper round           Do a round now, as the task does every 15 minutes
  fha helper round --long    The same, with the whole daily part

Every 15 minutes it takes up the records you changed by hand and reads new
pages and pictures ahead. Once a day it brings the index up to date, checks
the whole archive, and refreshes the photo catalog and your private preview if
you have them. It does that after 1 a.m., when no other fha command has run
for ten minutes and, on Windows, nobody has touched the computer for as long.
It waits while a drive with your documents or photos is not connected.

It never changes a record, and nothing needs it: without the helper every
command gives the same answer, only later. When you start something, the
helper stops and you go first. What it did is in .cache/helper/log.txt.
```

| Argument | What it does |
|---|---|
| `[{on,off,status,round}]` | `on` sets it up, `off` takes it away, `round` does a round now, `status` says how it is going (the default) |
| `--long` | With `round`: do the whole daily part now, whatever the time |
| `--root` `PATH` | Archive root |

## `fha reconcile`

Find documents and photos you have moved, and correct their place in the records

```text
Re-tie moved files to their records. Rearrange the documents folder any way you like, then run this: every filed document is found again by the ID in its name and its record updated. A filed photo moved within the photos folder is found again by its name and the SOURCE: keyword inside it (from the photo catalog, or read with --with-exif), and the photo catalog is reconciled too when one exists. Preview with --dry-run first.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--dry-run` | Preview every re-tie without writing anything |
| `--with-exif` | Photos: read the SOURCE: keyword inside photos the catalog does not cover, to find moved photos (needs exiftool; see fha photoindex reconcile) |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha media`

Content-hash dedupe and container-metadata probe for recordings

```text
Answer a question about an incoming recording before it is filed.

  fha media dedupe <file...> [--json PATH]
  fha media probe  <file> [--json]

Both are read-only. `dedupe` content-hashes incoming media against everything
already filed (size first, SHA-256 only on a size collision) so a phone
export renamed by the app never becomes a second source record for one
recording. `probe` reads a recording's true duration and container
creation_time, and derives its local start time without guessing the
timezone the recording was made in.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha media dedupe`

Content-hash incoming recording(s) against what is already filed

| Argument | What it does |
|---|---|
| `FILE_OR_FOLDER [FILE_OR_FOLDER ...]` | the recording(s) that arrived (files, or folders to walk) |
| `--json` `PATH` | also write the findings as JSON (a filename of its own; a path landing on a recording, an archived file, or fha.yaml is refused) |
| `--quiet` | print only warnings/errors |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

### `fha media probe`

Read a recording's true duration and container creation timestamp

| Argument | What it does |
|---|---|
| `FILE` | the recording to probe |
| `--json` | machine-readable JSON instead of plain-language lines |
| `--root` `PATH` | Archive root (auto-detected if omitted). |

## `fha reorganize`

Give each multi-file source its own documents folder (never touches a folder you made)

```text
Tidy the documents folder so you can see in a file browser where one record ends and the next begins. A source with two or more files of its own gets its own folder, documents/{type}/{name}_{s-id}/; a source with one file sits in documents/{type}/. A file whose record changed type moves to the new type's folder. Every source's files: entry is updated in the same step as the move, so nothing points at the wrong place.

What moves: only files whose name carries the record's source id and that sit loose, at the top of the documents folder or directly inside a type folder (census/, letter/ and so on), or inside the record's own {name}_{s-id}/ folder under another type's folder (left behind by a type change; the emptied folder is removed). The record's type decides: a record's folder you moved by hand into another type's folder is moved back, so to keep it there, change the record's source_type instead. A file inside any other folder, including one you made by hand, is never moved. A file several records list (one DNA inventory for several kits) stays where it is, and so does a file whose name carries no source id; the rest of that record still moves. A file is never written over: if something with the same name is already where it would go, it is skipped and named.

Always previews first: run with no flags (or --dry-run) to see the full plan and change nothing. Add --apply to move files, in batches; after each batch the records just changed are checked against the disk, and if anything does not add up the run stops right there. fha reconcile runs once before and once after the whole run. Photos are never moved.

fha lint tells you when this is worth running: W183 counts sources whose files sit loose instead of in their own folder, W184 files left outside their record's type folder.
```

| Argument | What it does |
|---|---|
| `--root` `PATH` | Archive root |
| `--dry-run` | Preview the plan only and change nothing (also the default with no --apply) |
| `--apply` | Actually move files and update records (previews only without this) |
| `--yes` | Skip the [y/N] confirmation before applying |
| `--batch-size` `N` | Files per batch before checking the records just changed (default 200) |
| `--group-threshold` `N` | A source with N or more files of its own gets its own folder (default 2, the rule in SPEC 12.1; 0 or 1 gives every source its own folder) |
| `--limit` `N` | Only plan/apply the first N eligible files this run, whole records only: a record whose own files would cross N is skipped, never split (default: no cap) |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |

## `fha set-aside`

Take people and records that do not belong out of the archive (plan, then --apply).

```text
Take people and records that do not belong out of the archive: a branch from
an online tree whose tie to the family was disproved. Shows the plan; nothing
is written until you run the same command with --apply.

  fha set-aside --group-of P-ID --reason "..."   Everyone tied to that person
  fha set-aside P-ID P-ID S-ID --reason "..."    These people and records
  fha set-aside --from-file FILE --reason "..."  The ids in a file, one a line
  fha set-aside S-ID --alone --reason "..."      One record filed by mistake

The plan lists every person and record that would go, the records kept with
them taken off, each claim and event entry that changes, each link that
comes out or becomes plain words (by file and line), each document file and
its new place, the photos left where they are, and any record they share
with the family. A person tied to root_person's family is refused unless you add
--despite-tie; the root person, the site's home and featured people and the
numbered direct line are never set aside.

--alone takes a wrongly filed record out with the claims in it and leaves
everyone it names. Its plan says first what that costs: the facts and ties
no other record gives as fully, under the name of the person whose page
loses them, with what the nearest other record says, and every life story,
relationship, event, place page, proof, record and note that mentions it,
with what becomes of each mention. When a record that stays lists the same
photo or document, it gives the command that joins the two instead.

--apply makes the plan again and carries it out: the records move to
set-aside/{date}_{name}/, their document files to documents/_set-aside/,
the records that stay are edited as the plan lists, and MANIFEST.md in the
folder lists every move and change. A failure or Ctrl+C puts everything
back. Photos never move.

  fha set-aside --list                           Every set-aside, with its undo
  fha set-aside --undo FOLDER [--apply]          Put one back

--undo reads the folder's MANIFEST.md: the records and document files move
back to their places, and each line it changed in a record that stays is
put back where it still reads as the set-aside left it, the claims and
names it took off included. A line changed since is left as you have it
and listed, with the line as it was, for you to copy back by hand. It is
refused when a record's old place is taken again. The plan comes first;
--apply does it.

If a run was cut off before it finished (a power cut, the window closed),
the next run says so, and --resume-undo puts everything back as it was.
```

| Argument | What it does |
|---|---|
| `[ID ...]` | p- and s- ids to set aside |
| `--group-of` `P-ID` | Everyone joined to this person by accepted family and tie relationships |
| `--from-file` `FILE` | A file with one p- or s- id on each line (# starts a comment) |
| `--alone` | Take records (s- ids) out by themselves, with the claims in them, and leave everyone they name |
| `--reason` `TEXT` | Why they do not belong (required) |
| `--despite-tie` | Set aside people tied to the family, and those ties, anyway |
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--json` | Machine-readable JSON output |
| `--apply` | Carry the plan out (made again first; nothing changes without it) |
| `--resume-undo` | Put back a set-aside that was cut off before it finished |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |
| `--undo` `FOLDER` | Put a set-aside back (its dated folder, as --list shows it); the plan first, --apply to do it |
| `--list` | Show every set-aside folder: when, why, who, and its undo command |

## `fha undo`

Take back the last change an fha command made.

```text
Take back the last change an fha command made. Shows when it was made, the
command, and what happens to each file, then asks.

  fha undo              Take back the last change
  fha undo --list       The last 20 changes, with their numbers
  fha undo --list 60    The last 60 of them
  fha undo 412          Take back change 412
  fha undo --redo       Make the change again that you last took back
  fha undo --redo 412   Make change 412 again

Run it twice and it goes back two steps. Every file goes back, or none does.
A file you have changed by hand since is never touched: the undo is refused,
and it says where the earlier text is, so you can copy from it. If you have
moved one of the files, it says where that is now: move it back first. If a
newer command changed one, that change has to be taken back first, and what you
wrote with it goes too: copy your words out of the file before that.

The last 50 changes are kept, and any from the last 30 days, up to 300 MB in
all. They are in .cache/undo. Do not delete that folder, or the whole .cache
folder: nothing brings them back. (.cache/index.sqlite may go: fha index makes
it again.)

Actions in the workbench (fha serve) are kept too. Files that are made again
from your records (the index, the site, reports, exports) are not, nor are
fha install, fha update-tools and fha capture --ingest.
```

| Argument | What it does |
|---|---|
| `[NUMBER]` | Which change (its number in --list); the last one if left out |
| `--list` `[N]` | Show the last 20 changes, with their numbers, or the last N |
| `--redo` | Make the change again that you last took back, or the one with that number |
| `--yes` | Do it without asking |
| `--dry-run` | Only show what it would do |
| `--root` `PATH` | Archive root (overrides auto-detection) |
| `--no-wait` | If another long fha run is working on this archive, stop at once and say which one, instead of waiting for it to finish |
