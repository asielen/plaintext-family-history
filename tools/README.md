# tools/

The `fha` command suite lives here. Run via `python tools/fha.py <command>` from the repo root, or `python tools/<tool>.py` for standalone use.

These tools are **generic**: they operate on any spec-conforming archive and contain no family data. They are meant to be replaceable: disposable, regenerable from the spec, and safe to publish. `TOOLING.md` (repo root; `docs/TOOLING.md` in an installed archive) is the design document for every tool; consult it before changing any behavior.

Two optional **companions** live beside this suite, and nothing in it depends on them. [`browser-companion/`](../browser-companion/) is the web capture extension. It is developed here and, having no build step, is copied ready to load into every archive at `.fha/browser-companion/` by `fha install` and `fha update-tools`. [`obsidian-templater/`](https://github.com/asielen/plaintext-family-history/tree/master/obsidian-templater) holds optional Obsidian Templater templates for new person and source notes (see [docs/USING_WITH_OBSIDIAN.md](https://github.com/asielen/plaintext-family-history/blob/master/docs/USING_WITH_OBSIDIAN.md)). It is installed into a user's own Obsidian setup and never copied into an archive. Both of its links are absolute because this file also lands in an archive at `.fha/tools/`, where the pack does not exist and `../docs/…` would point at the wrong place.

CLI recovery contract: `fha` prints help on no args; unknown subcommands get a "did you mean?" hint; ordinary failures explain the cause and the next command to try; tracebacks are hidden by default and shown only with the global `--debug` flag for tool-building diagnostics. Shared messages cover missing PyYAML, malformed `fha.yaml`, missing archive roots, missing exiftool, bad `source_type` values, and bad archive-date/EDTF values.

`Result` contract: every command splits its engine from its interface. The engine (`run_*`) computes and returns a `_lib.Result`, a small JSON-serializable record carrying `ok`, `exit_code`, `data` (the structured payload), `messages` (human-facing `Message{level, text, next_step, code, path}` lines), and `changed` (paths created/written/renamed/embedded, empty under `--dry-run`). The interface (`_cmd_*`) is the only layer that renders a `Result` to stdout/stderr and returns the exit code. `lint` is the reference implementation. The split lets a terminal, an agent shelling out, the in-process report orchestrator or `fha serve` drive the same engine and read the same structured result (TOOLING §1).

## Where to look

- **Every command and flag:** `docs/COMMANDS.md`, generated from the commands themselves (`py -3.14 build_commands_doc.py` in the repo after changing a flag), and `fha <command> --help`.
- **How each tool works:** `TOOLING.md` (core), `TOOLING_INGESTION.md` (inbox and capture), `TOOLING_INTERFACE.md` (`fha serve` and the skills).
- **The order to build them in, with the tests that show each layer is done:** `TOOLING.md` §15.
- **The rules every tool enforces:** `SPEC.md`.

## Modules

`fha.py` is a thin dispatcher: each module below defines `register(subs)` and is also runnable on its own (`python tools/<module>.py --help`). Shared code lives only in `_lib.py`.

| Module | What it is |
|---|---|
| `_lib.py` | shared library for all fha tools |
| `anniversaries.py` | fha calendar: family births, marriages, deaths and arrivals by month and day (TOOLING §7b) |
| `backup.py` | fha backup: a dated zip snapshot of the archive |
| `brief.py` | fha brief: what the archive knows about the names on a new record, or on up to 100 at once, before a fact is drafted (TOOLING §7e). Flags: `--who`, `--place`, `--year`, `--date`, `--kind`, `--page`, `--from-file`, `--json`, `--root` all ✓ implemented; read-only, so no `--dry-run`. Exit codes 0 shown (also when nobody has the name), 2 a record it cannot read (a wrong key, kind or date is named), 3 index missing |
| `capture.py` | fha capture: bring web records into the inbox (TOOLING §13b) |
| `claim.py` | fha claim: human-directed claim review + minting, and the list of open facts (AGENTS.md, SPEC §8) |
| `claim_file.py` | `fha claim new --from-file`: the new people and facts of many records, written in one go from a YAML file (TOOLING §3b) |
| `compare.py` | fha compare: every record about one fact of one person, side by side, or with a second person the two of them side by side (TOOLING §7d). Flags: `--fact` (one person only), `--accepted-only`, `--include-rejected`, `--json`, `--root` all ✓ implemented; read-only, so no `--dry-run`. Exit codes 0 shown, 1 no such person, no records for that fact or one record named twice, 2 bad ID, a name that matches several people or `--fact` with two people, 3 index missing |
| `confirm.py` | fha confirm: human-directed write-back for detection candidates; `confirm discovery` also lists, edits and removes a logged entry. `confirm unmerge` (take a wrong merge of two people apart, TOOLING §14a3): `--give` (whose a fact or a record written since is), `--dry-run`, `--list-parts`, `--root` ✓ implemented; exit codes 0 done, previewed or not merged, 1 the same with something to check, 3 refused or put back after a failure |
| `convert_mining.py` | fha convert-mining: convert an older transcript-mining output into sources and claims |
| `cooccur.py` | fha cooccur: connection candidate detection over the claim index |
| `dates.py` | fha date: convert old-calendar, feast and Hebrew dates (TOOLING §4b) |
| `doctor.py` | fha doctor: archive health check. `--live`, `--root` |
| `event.py` | fha event: start an event record, add and remove its claims, sources and people, and write its story (TOOLING §3e) |
| `story.py` | fha story: start a narrative under `notes/narratives/`, change its words and its settings, share it (TOOLING §3f) |
| `undo.py` | fha undo: take back the last change a command or a workbench action made (TOOLING §3h). `--list`, `--redo`, `--yes`, `--dry-run`, `--no-wait`, `--root` all ✓ implemented. Exit codes 0 done, shown or declined, 1 no such change, 2 refused with nothing changed, 3 stopped part way or another command is at work |
| `fha.py` | the `fha` dispatcher |
| `find.py` | fha find: the universal locator. `--not-looked-at-since DATE` (people whose pages on other sites were last looked at before then, or never) and `--duplicate-pages` (people with more than one page on a site): `--site`, `--json`, `--limit` all ✓ implemented |
| `gedcom.py` | fha gedcom: derive a GEDCOM 5.5.1 exchange file (TOOLING §13a) |
| `gedcom_import.py` | fha gedcom import: import a family tree file such as an Ancestry export (TOOLING §13a2) |
| `helper.py` | fha helper: one optional background task that works ahead and steps aside for everything else (TOOLING §13g). `on`, `off`, `status` (the default), `round`; flags `--long` (with `round`), `--root` all ✓ implemented. Exit codes: 0 done, 1 a round made way for another command, 3 it could not run, another command was at work, or a chore failed |
| `id.py` | fha id: mint and check archive IDs |
| `index.py` | fha index: build the SQLite query surface. Flags: ids, `--changed`, `--catch-up` (`--changed` and a look through the document folders, or a full rebuild when a quick update left something waiting; then a thirtieth of the records read again and compared: `fha helper` runs it once a day), `--dry-run`, `--source`, `--schedule-help`, `--no-wait`, `-v`, `--root` all ✓ implemented. A quick update reads places.yaml, place pages and fha.yaml itself and notes what it cannot settle in `.cache/pending-rebuild-index.txt` (lint W205) |
| `index_code.py` | Works out which code decides what is in the search index, so an update of the tools rebuilds it only when that code changed. Run by `scaffold.py write-manifest`, which stores the answer in `index_code.json` (TOOLING §2) |
| `last_check.py` | What the last whole check found, kept in `.cache/findings.sqlite` so `fha report` and `fha doctor` answer at once and say how old it is (TOOLING §3, The kept check) |
| `lint.py` | fha lint: verify the archive against the spec. Every E and W code in the TOOLING §3 lint table, W191-W193 (narratives, census households, summary and series lines) and W194-W197 and W199 (photos marked for the family site) and W200 (homepage links to sections that moved), W201 (a hand edit inside a generated region), W202 (a place kind not on the list), W203 (a person's page_sections: line) W204 (the shared site out of date after quick builds (plain `fha site`), by how many records wait: under 25 a note, 25-199 a warning, 200 or more, or any privacy change, run `fha site --full` now) and W205 (the search index out of step after quick updates, at the same levels, run `fha index`) included, is ✓ implemented; `tests/test_commands_doc.py` (LintCatalogueTests) fails if the table and the codes lint emits ever differ |
| `media.py` | fha media: content-hash dedupe and recording-metadata probe for incoming audio and video |
| `metrics.py` | fha metrics: person completeness checks and archive totals (TOOLING §7a) |
| `normalize_links.py` | fha normalize-links: settle citations to their canonical form |
| `packet.py` | fha packet: build a person data-export packet |
| `person.py` | fha person: deterministic person-field write-backs (TOOLING §3c). `set-external-id`: `--replace`, `--duplicate`, `--remove`, `--dry-run`, `--root` all ✓ implemented. `set-external-reviewed` (the day another site was last looked at, `external_reviewed:`): `--date`, `--id`, `--from-file`, `--yes`, `--dry-run`, `--root` all ✓ implemented. `tag` (a person's own labels in `tags:`): `--add`, `--remove`, `--list`, `--dry-run`, `--root` all ✓ implemented. `aka` (other names and the `aliases:` mirror): `--add`, `--remove`, `--private`, `--field`, `--list`, `--dry-run`, `--root` all ✓ implemented. `relate` (a guessed family tie): `--parent`, `--child`, `--sibling`, `--spouse`, `--remove`, `--subtype`, `--reciprocal`, `--working-answer`, `--dry-run`, `--root` all ✓ implemented. `restrict` (`restricted: true`, a privacy change): `--off`, `--dry-run`, `--root` all ✓ implemented |
| `person_split.py` | `fha person split`: takes a record that holds two people apart, the plan first (TOOLING §14a3). `--as`, `--to`, `--reason`, `--sources`, `--claims`, `--confirm-deceased`, `--photos`, `--json`, `--root`, `--apply` ✓ implemented |
| `photoindex.py` | fha photoindex: photo metadata catalog. `publish` (mark photos for the family site, SPEC §20 rule 9): `--album`, `--related`, `--remove`, `--recursive`, `--dry-run`, `--root` all ✓ implemented; exit codes 0 written, previewed, declined or refused in working-copy mode, 3 a target or code refused, a write failed, or the catalog is missing or out of date. `untag-person` (take a wrong p-id keyword off a photo, the inverse of `tag-person`, same preview, `[y/N]` and safety copy): `--dry-run`, `--root` ✓ implemented |
| `places.py` | fha places: place registry hygiene, recurrence detection, linking claims to registered places and registering a backlog in one reviewed batch, geocoding from GeoNames (one reviewed batch) and human-directed edits. `lint`: `--all`, `--no-wait`, `--root` all ✓ implemented (PL001 to PL008). `candidates`: `--threshold`, `--include-suggested`, `--unsettled`, `--person`, `--all`, `--register`, `--dry-run`, `--root` all ✓ implemented. `set`: `--coords`, `--kind`, `--aka`, `--history`, `--dry-run`, `--root` all ✓ implemented |
| `process.py` | fha process: Stage A of the intake pipeline |
| `reconcile.py` | fha reconcile: heal record inventory paths after files move (TOOLING §9) |
| `repositories.py` | fha repositories: which archives and record sites hold a place's records in a year (TOOLING §7c). Flags: `--place`, `--country`, `--year`, `--record`, `--topic`, `--access`, `--limit`, `--json`, `--root` all ✓ implemented; read-only, so no `--dry-run`. Exit codes 0 listed, 1 nothing matched, 2 bad arguments, 3 list or index missing |
| `relate.py` | fha relate: how are two people related? `--connections` (how records connect two people, SPEC §14), `--suggested`, `--max-named` all ✓ implemented; `--suggested` and `--max-named` turn on `--connections` |
| `reorganize.py` | fha reorganize: give each multi-file source its own documents folder (SPEC §12.1) |
| `report.py` | fha report: the session report (research feed). `--full`, `--section`, `--live`, `--no-wait`, `--root` |
| `scaffold.py` | fha install / fha update-tools: vendor the operating layer into an archive; also writes manifest.json, `index_code.json` and `site_code.json` |
| `serve.py` | fha serve: the local browser workbench (TOOLING_INTERFACE §1b) |
| `set_aside.py` | fha set-aside: take people and records that do not belong out of the archive, plan first, then `--apply`, and put them back (SPEC §9, TOOLING §3g). Flags: `--group-of`, `--from-file`, `--alone` (a record filed by mistake, out by itself with its claims: the people it names stay, and the plan says which facts and ties no other record gives), `--reason`, `--despite-tie`, `--apply`, `--undo FOLDER` (put a set-aside back: a plan, then `--apply`), `--list` (every set-aside folder and the command that puts it back), `--resume-undo`, `--no-wait`, `--json`, `--root` all ✓ implemented |
| `site.py` | fha site: the static-HTML family explorer (TOOLING §12). `--both` (the shareable site and the private preview in one run, each exactly as built alone; refuses `--linked`, `--out`, `--swap`, `--dry-run` and `fha site pictures`) ✓ implemented |
| `site_both.py` | `fha site --both`: counting every read that could differ between the two sites while the family site's build works out a record page, and handing a page found the same to the preview's build (TOOLING §12) |
| `site_pictures.py` | The Pictures step: which web copies a page could ask for, and saving the ones the picture cache lacks (`fha site pictures`; TOOLING §12) |
| `site_parts.py` | The Records page's list and the search box's lists of a long site cut into part files, so a phone fetches about a megabyte, and few files change with one record (`fha site`; TOOLING §12, "Long lists in parts") |
| `site_pdf.py` | The picture of a PDF's first page at the top of its record's page, drawn by the optional package pypdfium2 in a process of its own (`fha site pictures`; TOOLING §12) |
| `site_settings.py` | `fha site set`, `fha site unset` and `fha site set --list`: change a `site:` setting in `fha.yaml` after checking its name and value, keeping the file's comments (TOOLING §12). The list of settings is `_lib.SITE_SETTINGS` |
| `site_sections.py` | The published names of every page and section `fha site` writes (`SECTIONS`, `section_open`), so `custom.css` and the page-edit skill can point at one part of a page (TOOLING §12, "Section names") |
| `site_towns.py` | Which town a registered place or a claim's place text is in, else its state, else its country (`TownReader`, made once a build; `_SiteBuilder._town_of`); no page reads it yet (TOOLING §12, "Towns: the roll-up rule") |
| `site_look.py` | `fha site look`: change the site's colours, text size, typefaces, spacing, portrait and tile size from named dials, written in a marked block at the top of `.fha/design/custom.css` with the owner's own rules left as they were (TOOLING §12). The list of dials is `site_look.DIALS` |
| `site_updates.py` | Which pages an update of the tools changes, so the next `fha site` writes those and not the whole site: reads `site_code.json` (the hash of what the pages are made from) and `site_updates.json` (one entry for each change, naming its pages), and gives `fha update-tools` its last line (TOOLING §12, "After an update of the tools") |
| `site_code.py` | Works out from the source which code and templates make the site's pages. Run by `scaffold.py write-manifest`, which stores the answer in `site_code.json` |
| `site_page.py`, `site_touched.py` | `fha site page`: rebuild the pages of the records named and the out-of-date pages that show them, leaving the lists for the next `fha site`; and the list of files a build changed without finishing, which lets that next build, or one after a stopped quick build, go on instead of building every page |
| `site_hide.py` | `fha site hide` and `fha site unhide`: leave a part off one person, source or place page with `site: hide:` in its record, and the code that reads that key, cuts the sections out of a rendered page and checks names (lint W207; TOOLING §12, SPEC §9) |
| `site_home.py` | `fha site home`: write the words at the top of the home page (`notes/home.md`) from `--text` or `--file`, or print them with `--show`; the workbench's home-page save calls the same `edit_home` (TOOLING §12) |
| `site_snapshot.py` | `fha site snapshot`: PNG pictures of one built page at phone and desktop width (and `--dark`), from the Chrome or Edge already on the machine; reads the built site only (TOOLING §12, "Snapshot") |
| `site_css_check.py` | Warns about rules in the owner's own `custom.css` and `css/*.css` that match nothing the site writes now (lint W208; also printed after `fha update-tools`; TOOLING §12) |
| `site_trace.py` | `fha site trace`: say which record, field and file a part of a built page (or some words on it) come from, and what to edit, from the page, the build's journal and the index; reads only. What each named section is made from is `site_trace.TRACE`, beside `site_sections.SECTIONS` (TOOLING §12, "Trace") |
| `site_status.py` | The names of a site build's phases, the timer that writes `.cache/site-builds/last-timings.json`, and the status file and one-screen view a build shows (`fha site --status`, `--watch`) (TOOLING §12) |
| `site_background.py` | `fha site --background` (a detached, low-priority build) and `fha site --stop` (a clean stop through a request file the build checks between records) (TOOLING §12) |
| `site_changes.py` | The quick build, plain `fha site` (`--full` builds every page): which pages an edit reaches, the build record in `.cache/site-builds/`, and the pending-rebuild log a full build clears; and the last look of every shared build, which stops it when something public was made private, merged or taken out while it ran (TOOLING §12) |
| `site_own_pages.py` | The owner's own HTML pages on the site, from `notes/site-pages/pages.yaml`: reads the registry, copies the pages, gives the menu, footer, cards and search their links, and counts what a shared page says that the shared site does not (lint W220 to W222; SPEC §12.5, TOOLING §12) |
| `site_optional.py` | The line `fha site` says after a build for each optional page it left out (family map, calendar, statistics, What's new, questions) and how to get it (TOOLING §12, "Pages left out"); also the line `fha update-tools` says for each optional page an update brings in (TOOLING §13c) |
| `site_order.py` | The order a site build writes record pages in: the home person's closest family first, by family steps; the order changes no page (TOOLING §12) |
| `site_journal.py` | The site build's journal, its staging folder and the swap: a stopped `fha site` carries on where it stopped, `--fresh` starts over, `--swap` puts a waiting build in place (TOOLING §12) |
| `site_slots.py` | One page render filled in for either site: the marked slots where the shared site and the preview put different words, filled in when a page is written, and the check that no slot mark reaches a site (TOOLING §12) |
| `source.py` | fha source: deterministic source-record write-backs, and merging two records of one piece of evidence (TOOLING §3d). `set`: `--date`, `--type`, `--citation`, `--repository`, `--add-person`, `--remove-person`, `--add-link`, `--remove-link`, `--clear`, `--dry-run`, `--root` all ✓ implemented. `set-title`, `set-display-title`, `set-display-note`, `restrict` (a privacy change; `--off`) and `clear-needs-info`: `--dry-run`, `--root` ✓ implemented. `merge`: `--same-book`, `--keeper-page`, `--page`, `--dry-run`, `--root` ✓ implemented |
| `stubs.py` | fha stubs: mint person stubs for unresolved P-id references |
| `turns.py` | One command at a time changes an archive: which commands wait, how a long one lets others in, and the lock (TOOLING §1) |
| `undo_log.py` | Remembers what a command changes while it runs, for `fha undo`: the log in `.cache/undo/` and what is in it (TOOLING §3h) |
| `views.py` | fha views: generate view files from the index |
| `wikitree.py` | fha wikitree: render a curated profile to the WikiTree dialect |
| `word_list.py` | Which files can hold what was typed, so that `fha find --text` opens only those; `fha index` fills the list, `.cache/word-list.sqlite` (TOOLING §4a) |
| `working_copy.py` | fha working-copy: working-copy mode for a synced records core |
| `xref.py` | fha xref: which facts back each other up and which conflict (`--around ID` ✓, `--include-suggested` ✓: also facts nobody has reviewed yet) |

## Tests

From the repo root: `py -3.14 -m pytest tests -q`. Each tool has a `tests/test_<tool>.py`; `example-archive/` is the shared fixture.

One test at a time, the whole suite takes about an hour on a Windows machine. Spread over every CPU core it takes about ten minutes: install `pytest-xdist` once (`py -3.14 -m pip install pytest-xdist`) and add `-n auto --dist loadscope`:

```
py -3.14 -m pytest tests -q -n auto --dist loadscope
```

While fixing one tool, get first results sooner with the quick run, which leaves out the slowest test files (the ones `tests/ci_durations.json` records at 60 seconds or more, marked `slow` in `tests/conftest.py`):

```
py -3.14 -m pytest tests -q -n auto --dist loadscope -m "not slow"
```

Run the full command above before a PR; CI never filters by the mark.

`--dist loadscope` keeps each test class on one worker, so a class's shared setup (`setUpClass`) is built once. CI runs the suite this way, split across five parallel jobs (shards). `tests/ci_shards.py` gives each shard whole test files, balanced by the per-file times in `tests/ci_durations.json`, and `tests/test_ci_shards.py` checks that every test file is in exactly one shard. A new test file runs in whichever shard is lightest. When the shards drift out of balance, download the `junit-shard-*` artifacts from a recent CI run and refresh the times with `py -3.14 tests/ci_shards.py --update junit-shard-*.xml`. A test that writes to a fixed path (the system temp folder, a fixed port, a file in the repo) can collide with another worker, so give each test its own temp folder or port 0. The suite removes those folders when a run ends, and what a run that was stopped left behind goes with the next one (`tests/_temp_home.py`).

Two scale checks build a made-up archive the size of a large real one: `ScaleTests` in `test_site_indexes.py` (2,000 people and 10,000 records) and `ThousandsOfPhotosTests` in `test_site_galleries.py` (2,500 photos). They take minutes, so neither CI nor a plain run includes them, and they show as skipped. Run them by name with `FHA_SCALE_TESTS=1` set after a change to how the index pages or galleries are split into pages:

```
$env:FHA_SCALE_TESTS = '1'   # PowerShell; in bash: export FHA_SCALE_TESTS=1
py -3.14 -m pytest tests/test_site_indexes.py::ScaleTests tests/test_site_galleries.py::ThousandsOfPhotosTests -q
```
