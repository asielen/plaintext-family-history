# TOOLING_INGESTION.md: The Inbox Contract and Web Capture

**Who this is for:** developers building or extending the *intake* side of the `fha` tool suite: anything that puts material into an archive's inbox for `fha process` to turn into a source. To use the archive, start with [`docs/GETTING_STARTED.md`](docs/GETTING_STARTED.md).

**Version 2.108, companion to SPEC.md v2.108 and TOOLING.md v2.108 (versions track the SPEC).**

This document defines one thing first and everything else after it: **what a source waiting in the inbox looks like**, and how `fha process` reads it (§1). That shape is the contract. A person dropping a scan and typing a note, the `fha capture` engine (§2), the browser companion (§5), a script someone writes for their own scanner: each is only a front end, and **any front end that produces the §1 shape is conforming**. SPEC.md §12.1 states what a source stub is; TOOLING.md §13b names the `fha capture` engine; this document specifies the contract and the engine in enough detail to build a new front end in any language.

It is one of three sibling design docs: [`TOOLING.md`](TOOLING.md) (core tools), **this doc** (ingestion) and [`TOOLING_INTERFACE.md`](TOOLING_INTERFACE.md) (workbench + skills). The build order for all three is TOOLING.md §15. How the browser companion reads particular sites is in [`browser-companion/README.md`](browser-companion/README.md); the companion does not need to be rebuildable from this document, only to produce the shape it defines.

TOOLING.md's operating rule applies here too: **nothing has to run in the background.** Freshness is refresh-on-use. Capture stages material; nothing sweeps it automatically, and the optional helper (TOOLING §13g) never touches the staging folder or the inbox; a human (or a workbench skill) runs the next step.

Intake is everything before `fha process`: getting material into the inbox as a source stub, the first step of SPEC §4's path from file to fact. A source passes through three states:

| State | Where it lives | What it is | Who makes it |
|---|---|---|---|
| **Research** | the open web, a shoebox, a relative's album | a record the human is looking at | the human |
| **Source stub** | `inbox/` (SPEC §12.1) | an asset (or none) + a freeform notes file with rough notes and any structured hints | hand, **or any front end** |
| **Processed source** | `sources/…` + filed asset | a `{slug}_{s-id}.md` record with `suggested` claims drafted from the stub | `fha process` + the `process-source` skill |

Capture takes everything while the page is open and leaves every decision that can wait to processing.

A stub is *pre-source*: no s-id, no accepted claims, light optional frontmatter over freeform prose. Everything that takes judgment (minting the s-id, resolving people against the index, drafting claims) happens at processing, where the index is at hand.

---

## 1. The inbox contract

### 1.1 The three shapes

A source waiting in `inbox/` (the inbox root resolves through `fha.yaml`, SPEC §12.4) takes exactly one of three shapes:

| Shape | On disk | When |
|---|---|---|
| **Lone sidecar** | `{stem}.{ext}` + `{stem}.notes.md` side by side | one file. The pair is matched by stem: exactly one other file in the folder may share the notes file's stem |
| **Pointer-only stub** | `{stem}.notes.md` alone, frontmatter `asset_elsewhere: true` | no file to copy in: the record is held elsewhere, or the file must never move. It names the evidence with `external_links:`, `asset_path:`, or both |
| **Bundle folder** | `inbox/{name}/` holding a bare `notes.md` and one or more files | more than one file for one source: a page copy and the record, a photo and its back, a recording and its transcript |

A file with no notes file at all is also valid inbox material: processing starts from a blank page. A notes file is never required.

A folder that holds no `notes.md` is not a bundle: `fha process` treats it as a folder of separate items: photos in the library are triaged, and an inbox folder's files are filed together with a pattern, `"inbox/<folder>/*"` (TOOLING.md §6).

### 1.2 The notes file

**The body** is freeform prose, written by a person or filled in by a front end: the human's own words about what this is and why it matters. It has no schema. At processing it becomes the record's `## Notes` (SPEC §14), where a reviewer reads it beside the evidence.

**The frontmatter** is optional; a person may skip it entirely. When present, the keys in the table below are read, every one of them optional. The notes file is deleted once it is read, so nothing in it is passed over. What the record has no field for goes into its `## Notes` as it was written:

- any other key, with its value
- a key of the table with something in it that fha cannot use there: a `source_class` that is not one of its three words, a `note:` inside an `external_links:` or `files:` entry, an `asset_path` beside a file that is there
- the first of two lines with the same key, because the last one is read
- a value that `--title`, `--type`, `--date` or `--physical-location` replaces. The output says so too: "its notes say 1888, and --date makes that 1900".
- any line with a `# comment`. Only the `#` of a comment on a line of its own is left off, since it would make a heading there.

| Key | Meaning | What `fha process` does with it |
|---|---|---|
| `title` | what the item is | the record's `title:` (a `--title` flag wins) |
| `source_type` | SPEC §14 vocabulary | the record's `source_type:` and the asset root it files into (`--type` wins); an out-of-vocabulary value is refused before anything moves, naming the allowed words |
| `source_date` | the date of the evidence itself | normalized to EDTF; a loose date ("about 1880", "1870s") is translated, and an unclear one stops processing before the stub is consumed |
| `source_class` | `original` \| `derivative` \| `authored` | the record's `source_class:` (a proof argument is always `authored`) |
| `citation` | a citation, as text | the record's `citation:` |
| `repository` | where the evidence came from or is held | the record's `repository:` |
| `newspaper` | the paper a newspaper article was printed in | the record's `newspaper:` (SPEC §14) |
| `provenance` | where the original came from | the record's `provenance:` |
| `external_links` | `[{url, accessed}]`, bare URL strings, or one URL | the record's `external_links:` |
| `people` | a list of **names**, or one name, as the page or the person wrote them | never resolved here: the names are added to `## Notes` as one line ("Captured people mentioned on source page (unreconciled): …") for the drafting pass to resolve against the index |
| `external_ids` | the site's own id of the person a page is about, as `fha capture` writes it | added to `## Notes` as one line that says to put it on that person (SPEC A.7) |
| `physical_location` | who keeps the paper original: a name, or `{holder, as_of}` (SPEC A.6) | the record's `physical_location:`, a name with this month as `as_of`; the question who keeps it is then not asked (`--physical-location` wins) |
| `original_filename` | the `.jfif` name of a photo whose copy is named `.jpg`, beside that photo (in a bundle it goes with its file, §1.3) | the file's `original_filename:` |
| `restricted` | `true`, or a type such as `by-request`, keeps the source out of exports (SPEC §19) | the record's `restricted:`, as written (always `true` or a type for `source_type: dna`) |
| `asset_elsewhere` | `true` on a pointer-only stub | lets a notes file with no companion file mint a record with no `files:`; without it a lone notes file is refused as a likely mistake |
| `asset_path` | where a must-never-move file lives, exactly as the person typed it | folded into `provenance:` as "Original not copied into the archive - last known location: …" |
| `asset_path_absolute` | the same path, resolved | written by `fha capture --path` for a person reading the stub; not copied into the record, since a machine-specific path does not belong in a file that travels |
| `needs_info` | `true` when the item came in with only a file name for a title (§6) | the record's `needs_info: true` (SPEC §14) |
| `needs_info_reason` | why, in one line; by itself it says `needs_info: true` too | the record's `needs_info_reason:` |
| `noted` | the day the workbench took an upload in | nothing |
| `files` / `roles` | per-file hints, bundle folders only (§1.3) | each file's entry in the record's `files:` inventory |
| `attach_to` | an existing source's s-id, bundle folders only | the files join that source instead of a new one being minted: filed and named as for a new source but under that s-id, none of them made its main file, each listed in its `files:`, and the notes added to its `## Notes` with the bundle's title and citation. A web address it has not got goes into its `external_links:`, with the day the page was looked at. It joins the list with the indent the list has; beside a list in brackets that has a comment or runs over several lines it goes into the `## Notes` instead, so that nothing typed there is lost. The source keeps its type and everything else it says, so what the bundle's notes say and it does not (a repository, a date, who keeps the paper, another day for a page it has) goes into the `## Notes` as it was written. `--type` and `--date` are refused, as is a bundle more restricted than the source (TOOLING §6 has the order; one that is less restricted takes on the source's mark, and he is told), and a bundle whose site data does not name a FamilySearch film image within two of one that source holds on the same film (so a mistyped s-id cannot fold a different record in). A value that is not a source id, or names no source, stops processing before anything moves; in a lone notes file the key is refused, naming `--more`. The line goes just below the first `---` line; one above it is refused, because the file would be read as prose from there on. Deleting the line files the bundle as a new source. A bundle whose page image is in the source named passes as well, unless that source has the same entry already. A census entry whose sheet a source has joins it with no line at all (§1.4); on any other shared page (a register, a newspaper) only this line joins two entries; `none` files it as a source of its own |

The fill-in template a person copies by hand is `archive-template/inbox/_TEMPLATE.notes.md`: plain questions, no frontmatter. A notes file must be UTF-8; one saved in another encoding, or with frontmatter that does not parse, is refused with the fix named and nothing changed. A frontmatter value with an unquoted ` #` in it (`title: Deed to Lot #4`) parses but loses everything from the `#` on, so `fha lint` reads the notes files waiting in the inbox and names each one (W157, TOOLING.md §3) while the quotes can still go in.

### 1.3 Role hints in a bundle

A bundle's `notes.md` may say what each file is, in either of two forms:

```yaml
files:                       # a list (the form capture writes)
  - file: grave-1.jpg
    role: grave
    is_primary: true         # the file to open first; at most one
  - file: record-data.json
    role: site-data
roles:                       # or a filename -> role mapping
  interview.mp3: recording
  interview-transcript.md: transcript
```

A `files:` entry may also carry `original_filename:` (§1.2) and `copy:` (which print or copy the file is, SPEC §14); `role: record:b` says the same as `role: record` with `copy: b`. Each hint becomes that file's `files:` entry in the record; a file with no hint is given a role from its name (`…-back` → `back`) or none. A hint naming a file that is not in the folder stops processing before anything moves, so a typo is fixed in the stub rather than lost with it. (On Windows `PAGE.PDF` is the file `page.pdf`.) `is_primary: true` marks the record's main file (SPEC §14); without one, processing picks the plain scan or the first record file.

### 1.4 How `fha process` reads it

`fha process` (TOOLING.md §6) takes the item (the asset, its notes file, or the bundle folder) and:

1. **Pairs it.** An asset finds its `{stem}.notes.md`; a notes file finds its one same-stem companion (several is a refusal: process the intended file directly); a notes file with none needs `asset_elsewhere: true` and at least one of `external_links:` / `asset_path:`.
2. **Decides the type and root.** `--type` outranks the notes file's `source_type:`, which outranks an `fha.yaml` `intake_defaults:` rule and then the file's extension. The type decides the asset root: a scanned record saved as a `.jpg` with `source_type: census` files into the documents root, not the photo library.
3. **Mints the s-id and files the evidence** (or takes the s-id of the source it joins: the one its notes name with `attach_to:`, or, for a census entry whose site data says `record.same_image_as`, the census source that has its page image already; TOOLING.md §6, "Another entry on a census page he has"). Documents-root files are renamed `{slug}[-{copy}][-{role}]_{s-id}.{ext}` and carry the `SOURCE:` keyword where the format holds one; photos-root files keep their names and get the keyword (SPEC §12.1, §13). A bundle is one source: one s-id for every file, two or more documents filed together in the source's own folder `documents/{type}/{slug}_{s-id}/`, and the emptied inbox folder removed.
4. **Scaffolds the record** from the frontmatter (§1.2) and the role hints (§1.3), with the notes body, and what the record has no field for, as `## Notes`.
5. **Consumes the stub.** The notes file is gone once the record holds its content; the original files are copied into their roots and the inbox originals parked in `inbox/processed/` (SPEC §12.1). Nothing is deleted.

Every step before the record write can fail cleanly, and a failure leaves the inbox exactly as it was. When a capture looks like a record he has from the other website (Ancestry or FamilySearch), it is filed all the same, and the result says so in one line with the command that previews joining the two (TOOLING.md §6, "The same record from another website"). Drafting claims from the stub is the `process-source` skill's job, after Stage A (TOOLING_INTERFACE.md §2.1): the notes and the name hints seed `suggested` claims, never accepted facts.

### 1.5 Conformance

A front end conforms when what it writes into `inbox/` is one of the §1.1 shapes, its notes file parses as §1.2 describes, and it never writes outside the inbox. It need not use `fha capture`; it need not be a browser. A front end that cannot write into the inbox directly (a browser extension, §5.1) may stage a §3 bundle for `fha capture --ingest` to turn into a §1 shape instead.

---

## 2. The engine: `fha capture`

[`tools/capture.py`](tools/capture.py) is the reference front end, and the one the others feed: given a web page, it decides what the page becomes in the inbox.

### 2.1 What it does

```
fha capture [--url URL] [--title "…"] [--type TYPE] [--date DATE] [--asset FILE] [--dry-run]
```

HTML arrives on **stdin** (`… | fha capture`) or from an `--asset` that is itself a saved page. The engine:

1. **Chooses a recipe.** Site recipes (§2.2) are tried in priority order; the first whose `detect()` matches wins; an unknown site falls to the **generic recipe** (page title, canonical URL, accessed date, and about 2000 characters of visible text as the citation basis). Any page is capturable.
2. **Extracts citation fields:** title, `source_type`, `citation`, `repository`, `newspaper` (the paper a newspaper article was printed in, when the page names it), `source_date`, `source_class`, `external_links`, and the **person names the page lists**. `source_date` is the date of the source itself (SPEC §14), so a derivative record (an index entry, a Find a Grave memorial) gets none: it was made after the event it reports, on a day the page does not give, and the event date stays in the stub's text for a claim. When the page is one person's own page (a Find a Grave memorial, a FamilySearch, Ancestry or WikiTree tree profile), the site's id for that person rides on the stub as `external_ids:` (SPEC A.7); `fha process` carries it into the source's notes, to be added to that person's record when the person is linked. Explicit `--title`/`--type`/`--date` always override the scrape (the human's word wins); `--type` is checked against the `source_type` vocabulary so a typo surfaces now, not as an unprocessable stub later.
   On a site with no recipe of its own, and for a capture with no saved page, `repository` and the citation name the website: `repository_name_for_url` looks the address's host up in `tools/repositories.json` (TOOLING §7c). A leading `www.` is ignored and every other subdomain is its own site. A description after a spaced long dash is left off the name. So is a trailing "(…)", unless it names a country or region or another listed site would then have the same name. A host listed only for one collection or data set keeps the address. Where the list's address is one section of a site, only pages in that section are named. A host the list does not have, or names two ways, keeps the address; a short table in `_lib.py` settles the hosts whose rows do not give the name to write. The add-on sends the bare address as `repository` for such a site, and that value is replaced; any other `repository` it sends stands, and goes in the assembled citation too. Sources already filed are left as they are.
3. **Writes the stub:** a lone sidecar (§1.1): `{slug}.notes.md` whose frontmatter carries the recovered fields (§1.2) and whose body is the human's notes or the page's visible text, beside the asset as `{slug}.{ext}`. A capture with no asset and a URL is a pointer-only stub (`asset_elsewhere: true`). Collisions are detected before any overwrite.
4. **Logs the search.** Capture is itself a search, so each capture appends one entry to `notes/research-log.md`, the archive's one search log, in SPEC §17c's shape: `date` (the capture date), `question` (the page title), `repository` (the site), `collection` (the record's collection when the recipe knows it), `terms` when there are any, and `result: staged <inbox path>` (captured, not yet processed, so no s-id exists yet). `fha index` reads the log, so `fha report`'s "already searched" annotation sees the capture. The log is a durable record under `notes/`, never `.cache/`.

### 2.2 Recipes are data, not code

Recipes live in [`tools/capture_recipes/`](tools/capture_recipes/), one module per site, each exposing `detect(html, url)` and `extract(html, url)`, discovered at runtime and sorted by `PRIORITY`. They are **plug-in data** for capture: a new site needs a new module, not an engine change. A broken or interface-incomplete recipe is skipped with a warning and the page is captured by the generic recipe instead.

Current coverage, in priority order: **Ancestry** (record pages, the image viewer, census household tables, shared tree photos, and a shared PDF as the PDF), **FamilySearch** (record, tree person, and a bare film image with its film, image number and citation, and, when its Full-Text view is open, FamilySearch's machine reading of the image as an unchecked `transcript`; and a tree person's Collaborate page, its notes and discussions as text with their authors and dates, filed as other people's statements and never as evidence), **Newspapers.com** (clipping + citation: "Clip title," Paper, date, p. N; Newspapers.com (URL : accessed date), so the copyable citation names the paper, date and page), **West Virginia Archives** (a Vital Research Records image: its film and image number; also the image behind a FamilySearch record's "View on wvculture.org" badge, saved with that record), **WikiTree** (a profile or free-space page: its ID, last edit, family as WikiTree IDs, its cited sources as a list to tick, and the scans and transcriptions WikiTree holds for them as `source-N`), **Find a Grave** (memorial + cemetery place), **Internet Archive** (a book page: title, author, citation with the page link). Any other site gets the generic recipe.

### 2.3 The three asset cases

Every capture resolves its evidence one of three ways, referred to below as **(a)/(b)/(c)**:

- **(a) A file**, an image or document the page holds, becomes the source's asset.
- **(b) The page is the record:** an obituary, a wiki biography, a memorial page. The asset is a **self-contained preservation copy** of the page: a single-file HTML with its images and stylesheets inlined, so it stays readable offline and after the original page is gone. A bare `outerHTML` dump is not enough: it still points at images and styles by URL, which disappear with the page. The raw DOM is saved separately as the scrape source (`page.html`, §3), because the inlined copy is for the human's eyes and the recipe reads the clean DOM.
- **(c) Pointer-only:** the page only says where the record is held. No asset: citation + `external_links` only, written `asset_elsewhere: true` (§1.1), so the missing file is deliberate.

A screenshot of an image the page will not hand over is a case-(a) asset marked **provisional**, so review knows a cleaner original may exist.

### 2.4 Boundaries

The engine reads only the HTML it is given; it fetches nothing itself. A front end fetches only on the human's own action, in the human's own browser session, and only what that session can already open: it never logs in, never asks for or stores a password, and never sends a site's credentials anywhere but that site. What each site reader fetches, and how it paces itself and stops when a site asks it to slow down, is documented per site in [`browser-companion/README.md`](browser-companion/README.md). Everything that arrives enters as pre-source material; no claim is accepted without a human `reviewed:` date.

### 2.5 Flags & exit codes

| Flag | Meaning |
|---|---|
| `--url URL` | the record page URL (added to `external_links`) |
| `--title "…"` | override the captured title |
| `--type TYPE` | override the inferred `source_type` (controlled vocabulary) |
| `--date DATE` | override the source's own date (EDTF or loose natural language) |
| `--asset FILE` | an image/document to stage, or the saved page HTML to read |
| `--path PATH` | register a file that must stay exactly where it is (§2.6) |
| `--note TEXT` | a note to record with `--path` (goes in the stub body) |
| `--ingest [DIR]` | sweep staged bundles from `DIR` (default: `fha.yaml` `capture_staging:`, else `fha-inbox` in the Downloads folder) into the inbox (§6) |
| `--host` / `--install-host [--browser B] [--extension-id ID] [--host-manifest-dir DIR]` | the native-messaging host and its one-time registration (§5.7) |
| `--dry-run` | preview every write without touching disk |

The modes are mutually exclusive: `--install-host`, `--host`, `--ingest`, `--path`, and the default page capture (`--url`/`--title`/`--type`/`--date`/`--asset`) each run alone. Mixing flags across two modes (e.g. `--ingest --url …`) is a hard error naming both sides, not a silent drop of the losing mode's flags. (`--browser` belongs to `--install-host`; `--dry-run` is cross-mode; `--title` is shared between page capture and `--path`, since both use it to label the stub.)

Exit: `0` clean · `1` warnings (a `--path` target not found right now) · `2` user error (bad `--type`/`--date`, asset destination clash, mixing mode flags) · `3` filesystem failure while staging. Tracebacks never reach the user; every error names a cause and the next command.

### 2.6 `--path`: register a file that must never move

`fha capture --path PATH [--note TEXT] [--title TEXT]` registers a file that can never be copied, moved, or renamed but still belongs on the processing queue, most often a photo in a family member's own library, or a document in someone else's archive folder. It reads no HTML and stages no copy; the target is only checked for existence, never opened.

It writes a pointer-only stub (§1.1) carrying the location:

```yaml
---
title: "Grandma's wedding photo"
asset_elsewhere: true
asset_path: E:/family-photos/grandma-wedding.jpg
asset_path_absolute: E:/family-photos/grandma-wedding.jpg
---
```

`asset_path` is the path exactly as the human typed it (a mapped drive letter, a relative note-to-self); `asset_path_absolute` is the resolved form. Both are forward-slashed. The stub is named after the target file's own stem. A missing target (an unplugged drive, a typo) is a warning, not a refusal: the stub is still written. `fha process` reads `asset_path` into the record's `provenance:` (§1.2).

---

## 3. The staged bundle (written by the browser)

A browser cannot write into `inbox/` (§5.1), so the companion writes a **staged bundle** under the browser's Downloads folder instead, and `fha capture --ingest` (§6) turns each bundle into a §1 inbox shape. A staged bundle is a folder:

```
<slug>-<timestamp>-<token>/
  page.html        ← the raw captured DOM, the scrape source the recipe runs on (none for a photo or PDF saved without its page)
  <asset files>    ← the evidence: the record image, the page snapshot, site data … (none for case (c))
  capture.json     ← the human's inputs + the browser's pre-fill + the list of assets
```

`page.html` and a case-(b) page snapshot are **two files even when both are HTML**: the snapshot inlines its resources so it survives link rot but is bulky to re-parse, while `page.html` stays the clean DOM. A bundle without `page.html` is still read: the `webpage`-role snapshot (else the first HTML asset) is parsed instead. The trailing `<token>` makes the folder name unique even when two captures share a slug and a timestamp.

**A bundle with no saved page.** A photo or a PDF is a whole capture without HTML beside it. No recipe runs, so nothing in the stub is a recipe's stock wording. Each detail comes from the first place that has it:

| Detail | Taken from, in order |
|---|---|
| title | `capture.json`, `photo-data.json`, the file's own name with dashes and underscores as spaces |
| date, people | `capture.json`, `photo-data.json`, otherwise left out |
| type | `capture.json`, otherwise `photo` for a picture and `other` for a PDF or any other file |
| citation | `capture.json`, otherwise title, site and address when there is an address |

`photo-data.json` is the add-on's file for a photo shared on Ancestry: `details.title` (else `media.title`), `details.date` and `details.linkedTo` are read. Whoever shared the photo wrote them, so the people are name hints like any others, and a date that cannot be read is left out with a warning. `media.width`, `media.height` and `media.smallPreview` (§5.6) are not read: the small-preview warning reaches the record through `capture.json`'s notes. A damaged `photo-data.json` is a warning too, and the photo is still filed. Picture and PDF files in the folder that `capture.json` does not list are filed as well, with no role, so a photo dropped in by hand is enough; so is `photo-data.json`, as `site-data`. The main file is the one `capture.json` marks, else a picture before a PDF, with a `front` before the rest and a `back` last. Anything else in the folder (a Word file, a web page `capture.json` does not list, an unfinished `.crdownload`, `.part` or `.tmp` download) is not brought in: it stays with the parked bundle, and one line names it, except a copy of a shared Ancestry photo's page, which is kept out for the other members it lists and is not offered. A photo, PDF or other listed file of 0 bytes makes the bundle malformed. A listed file that is not in the folder is a warning and a line in the notes, as long as a photo or PDF is there to file: an empty download can be deleted, or fetched again under another name, without touching `capture.json`. A bundle with no HTML and no file besides `photo-data.json` is malformed, unless it is a photo shared on Ancestry, which is set aside (§6).

`capture.json`:

```json
{
  "schema": 2,
  "url": "https://www.ancestry.com/...",
  "title": "1880 United States Federal Census - Thomas Hartley",
  "accessed": "2026-06-24",
  "source_date": "1880",
  "source_type": "census",
  "source_class": "derivative",
  "repository": "Ancestry.com",
  "citation": "…",
  "assets": [
    { "file": "record.jpg", "role": "record", "mode": "manual", "provisional": true },
    { "file": "page-snapshot.html", "role": "webpage", "mode": "singlefile" }
  ],
  "people": ["Thomas Hartley", "Margaret Hartley", "Ethel Hartley"],
  "notes": "Bob's great-grandfather's household. The boy listed as 'Calvin' is Cal.",
  "recipe_hint": "ancestry"
}
```

| Field | Meaning |
|---|---|
| `schema` | the shape version (current **2**, `capture._CAPTURE_JSON_SCHEMA`). Absent is read as current; a newer one is read for the fields it shares, with a one-line "run `fha update-tools`" warning, never refused. Bumped only on an incompatible shape change |
| `url` | the record page. The only field a bundle should always carry |
| `title`, `source_type`, `source_date`, `repository` | the human's edits, or the browser's pre-fill; they override what the recipe reads from `page.html` (a `repository` that is only the page's bare address is not one, §2.1) |
| `citation` | a citation the page itself supplied (a site's own "cite this"); replaces the one the recipe assembles |
| `newspaper` | the paper a newspaper article was printed in, when the site names it; written as the stub's and then the record's `newspaper:` (SPEC §14) |
| `source_class` | `original` \| `derivative` \| `authored`, when the page says which; any other word is dropped |
| `accessed` | the capture date |
| `assets` | the ordered list of evidence files, `{file, role, mode, provisional?, is_primary?}`. A listed file missing from the folder makes the bundle malformed: it is reported and left in staging, never filed incomplete. The one exception is a bundle with no saved page that still holds a photo or PDF (above). `role` becomes the file's role hint (§1.3); `is_primary: true` marks the main file. `mode` (how the file was obtained) and `provisional` are informational: the provisional warning reaches review as a line the companion adds to `notes` |
| `people` | names the human ticked or typed, plus names the site reader found; additive |
| `notes` | the human's own words; they become the stub body |
| `recipe_hint` | the browser's guess at the site; the engine still runs detection on `page.html` and may overrule it |
| `attach_to` | the s-id of a source the human said these files belong to (the companion asks when a FamilySearch film image sits within two images of one the archive holds, §5.5). Written into the bundle folder's notes as `attach_to:` (§1.2); a value that is not a source id is dropped with a warning, and a capture with only one file is filed as a new source with a warning, since only a bundle folder's notes carry the key. `none` is written as it is: the bundle is filed as a source of its own even when a source has its page |

The flat schema-1 shape (`asset_mode: "fetch|singlefile|pdf|manual|none"` + `asset_file`) is also accepted: one asset with the default `record` role, or none.

---

## 4. Front ends

Each front end produces either the §1 shape directly or a §3 bundle for `--ingest`.

### 4.1 By hand

Drop a file in `inbox/` and, if there is anything to say, a `{stem}.notes.md` beside it (or make a folder with a `notes.md`). This is the shape everything else imitates; it needs no tool at all.

### 4.2 Paste

`pbpaste | fha capture --url …`, or `fha capture --asset saved-page.html --url …`. Needs no extension and no browser permission; it writes the inbox stub directly. Every other web front end can fall back to it.

### 4.3 Browser extension (§5)

A Manifest V3 extension with a side panel: pre-fill, a notes box, the asset choices, and a staged bundle written to a capture folder. The everyday web front end.

### 4.4 Native-messaging host (§5.7)

An optional local host the extension hands bundles to, so they land straight in the archive `inbox/` (even an external root) with no Downloads detour and no separate ingest step.

### 4.5 An AI harness with browser access

An agent that can read the open page (Claude in Chrome, or any harness with a browser tool) produces the same `capture.json` + `page.html` + assets, or the inbox stub directly, and hands off to `fha capture`/`fha process`. It is a front end, not a separate engine.

A bookmarklet is not a front end: a `javascript:` bookmark can trigger only a single combined `.html` download, never a bundle folder, so a saved page goes through §4.2 instead.

---

## 5. The browser companion

[`browser-companion/`](browser-companion/) is a Manifest V3 extension, Chromium-first (the same code loads in Edge). It runs in the browser, never inside the archive, but **ships with every archive**: `fha install` and `fha update-tools` copy its loadable files (`manifest.json`, `src/`, `icons/`, and the owner's README) into `.fha/browser-companion/`, so any archive owner can load it unpacked with no clone of the project. Its development files (`tests/`, `test-bundle/`, `package.json`) stay in the project repo. Its README documents the panel, every site reader, and the extension's tests; this section states only what the rest of the toolchain relies on.

### 5.1 Transport

An MV3 extension cannot write to an arbitrary path: its only file-writing call, `chrome.downloads.download()`, writes under the browser's Downloads folder. So the companion writes each bundle (§3) to `Downloads/fha-inbox/<slug>-<timestamp>-<token>/`, and the human runs **`fha capture --ingest`** (§6) to file it, the one sanctioned *move* at intake (SPEC §12.1). If the archive's inbox lies under the Downloads folder, or `capture_staging:` points there, the bundle needs only that one command. With the native host (§5.7) installed and switched on, bundles go straight into `inbox/`. The panel never claims it wrote to the archive when it wrote to Downloads: its last line says where the bundle went and gives the exact command, with the folder the browser actually used.

### 5.2 What it writes

Exactly the §3 bundle. `page.html` is saved in every mode, so a wrong pre-fill is recoverable at ingest.

### 5.3 The panel

One gesture opens a side panel over the record page; nothing is written yet. The panel shows the pre-filled title, date, repository and people as editable fields, a notes box, and the evidence choice: a page-copy checkbox (case (b), on by default) and "is there a specific file that is the record?" (case (a): a URL to fetch or a file dropped in; a screen capture is ticked as provisional). With neither, the capture is pointer-only (case (c)). *Capture* writes the bundle and reports where it went; no s-id is assigned and no claim drafted. The panel stays bound to the tab it opened on, follows that tab's navigation, and warns, without blocking, when the page changed after the form was filled.

### 5.4 Permissions

The companion's own [`manifest.json`](browser-companion/manifest.json) is the reference. It asks for `activeTab` and `scripting` (read the page when the human invokes the panel), `downloads` (write the bundle), `storage` (preferences and the batch queues), `unlimitedStorage` (a queue of some ten thousand records passes Chrome's 10 MB default), `sidePanel` (the panel itself), the optional `nativeMessaging` (only when the human turns on §5.7), and `<all_urls>` host access (re-reading a page after the tab navigates, reading the tab's address for the staleness warning, and the site readers' requests to the record's own site).

### 5.5 Pre-fill and site readers

On any page the panel reads generic signals (`<title>`/`og:title`, `<link rel=canonical>`, `article:published_time`, JSON-LD Person names, the largest image) and guesses `recipe_hint` from the hostname. On the sites it knows (Ancestry, FamilySearch, Find a Grave, Newspapers.com, Internet Archive book pages, WikiTree, West Virginia Archives, and IIIF image servers) a **site reader** in the companion reads the record as the site presents it and saves what it finds as bundle assets: the record image at full size, the site's own index of the record as a `site-data` JSON file, photos, and the site's own citation. Each reader is described in [`browser-companion/README.md`](browser-companion/README.md).

The Python recipe still runs on the saved `page.html` at ingest, and the human's typed fields still win over both. Where the browser and the recipe derive the same hint (`source_type`, `source_date`, `source_class` from a record's collection and event date), they apply **one shared rule written twice**, `recordHints` in `browser-companion/src/lib/ancestry-record.js` and `record_hints` in `tools/capture_recipes/_common.py`, held to the same answers by one case table (`tests/fixtures/capture-samples/ancestry-hints.json`) that both test suites run.

### 5.6 Asset acquisition

| Case | How | Caveat |
|---|---|---|
| (a) file by URL | `fetch` in the page's own session | a cross-origin or protected image may refuse; the panel says so and offers a dropped file |
| (a) dropped file | the human's own download, *Save as PDF*, or screenshot dropped on the panel | a screenshot is marked provisional |
| (a) site reader | the record image, photos or page tiles fetched by the site's reader (§5.5) | per site; see the companion's README |
| (b) single-file snapshot | the page cloned after load, images and stylesheets inlined as `data:` URIs, executable scripts dropped, JSON-LD kept, and any value tied to the reader's sign-in taken out of every address, as in every file the add-on writes itself (a fetched or dropped original is saved byte for byte) | bounded in size; fonts and nested CSS resources are not inlined |
| (c) none | citation + `external_links` only | ingest writes `asset_elsewhere: true` |

The companion labels every asset for what it is: a screenshot is labelled provisional, a pointer-only capture is labelled asset-elsewhere, and a snapshot is a copy of the page, not the record.

**A shared Ancestry picture that is only a preview.** The companion measures the picture it saves for a photo shared on Ancestry (fetched or dropped; a PDF is not measured) and writes `media.width` and `media.height`, in pixels, in `photo-data.json`. A longer side of 400 pixels or less adds `media.smallPreview: true`, because clippings sent to a tree from Newspapers.com arrive that small, cut off at the edges. The picture is saved all the same, and the panel and `capture.json`'s notes both say "This is a small preview (400 by 312 pixels), not the full picture." ("full clipping" for a newspaper item or one linked to a Newspapers.com clipping), then either "Open it on Newspapers.com to save it at full size." when that link is known, or "Look for the original where it was first published." In a batch download, the list shows `small preview` beside the item. A file the browser cannot open as a picture gets none of the three fields and no warning.

**Links a batch download cannot save.** The sources of a tree person can hold links no batch can save: a page on a site it does not queue, a page of a known site that is not a record, a record that failed. The companion keeps them in one list, `_tree-leads.json`, at the top of the staging folder, so a person can come back, open one and save it by hand. Each entry has `person`, `personPage`, `link`, `title` (as the tree shows it), `why` and `day`. A FamilySearch citation with no link (a book, a family Bible) is listed too, with an empty `link` and its text in `citation`, and the panel names it. A citation of another member's tree on a tree site is counted in the panel and not listed, because there is nothing behind it to look up. Citations with no link on an Ancestry person are not read. The list never holds the same link twice for one person, and never holds a sign-in value. The file is a copy for reading, written again when a person's sources are read, when a run ends and when an entry leaves the list. An entry leaves when that page is captured by hand, when its set-aside record is saved or queued again, or when the archive already has the page (`checkUrl`, §5.7, asked only for an address with no `?` part). The staging sweep leaves the file alone (§6).

### 5.7 Native-messaging host

`fha capture --host` is a Python native-messaging host the extension launches on demand (no resident process): JSON frames over stdin/stdout, each behind a 4-byte length prefix in native byte order, as Chrome specifies. It files a bundle straight into the configured `inbox/` through the same code as `--ingest`, and answers two read-only questions: `suggestNames` (person names and aliases) and `checkUrl` (is this URL already captured?). Both read the record files, not the index, through caches keyed on each file's size and mtime (`.cache/capture_names.json`, `.cache/capture_links.json`). The host writes only into `inbox/`, so it honours working-copy mode. `fha capture --install-host` writes the per-browser registration once. The extension uses it only when the human turns on "file straight into my archive"; if the host answers but fails to file a bundle, the capture falls back to Downloads and the panel says why, naming `fha capture --ingest` (recover this one) and `fha capture --install-host` (fix it).

### 5.8 Seen It: the research-side add-on

[`seen-it/`](seen-it/) is a separate, optional MV3 add-on for the research half of a sitting: it remembers which Newspapers.com pages, Ancestry/FamilySearch records and Find a Grave memorials the human has already opened, ruled out, clipped or attached to a tree, and marks them on the sites. It writes nothing to the archive and stages nothing; its research-log export produces entries for the human to paste into `notes/research-log.md`. It works standalone by default; its opt-in Advanced mode adds a stdlib-Python native-messaging helper (`seen-it/host/seenit_host.py`) that **only reads** an archive (it resolves `documents` and `inbox` through `fha.yaml` `roots:`, reads `sources/`, and sweeps the staging folder) to say which items are already filed (with their s-id) or captured but not yet filed. It knows a FamilySearch film image as held only when its picture is saved (`fsimg:{image id}`), and each filed one also by where it sits on its film (`fsfilm:{DGS}:{image number}`), which the capture companion asks about to offer a neighbouring image to the source that holds it. It knows a FamilySearch person's saved Collaborate page by the person's id (`fscollab:{person id}`), so the companion can say the archive already has it. Its own data folder is a per-user setting, refused inside an archive or a git checkout. It is not copied into `.fha/`; `fha install`/`update-tools` keep the owner's loaded copy current in the folder `fha.yaml`'s `browser_extensions:` names (TOOLING §13c). See [`seen-it/README.md`](seen-it/README.md).

---

## 6. `fha capture --ingest`: the sweep

Turns staged bundles (§3) into inbox shapes (§1).

```
fha capture --ingest [DIR] [--dry-run]
```

`DIR` is resolved in order: the argument, then `fha.yaml`'s `capture_staging:` (read as a plain path and `~`-expanded; it is not an archive root), then `fha-inbox/` in the user's Downloads folder (on Windows the Known Folder, so a Downloads folder moved to another drive is found; `~/Downloads` elsewhere). For each bundle folder it finds:

1. **Read** `capture.json`, the scrape source if there is one, and the assets (§3).
2. **Run the engine** (§2.1) with the scrape source as the HTML and the `capture.json` fields as explicit overrides, exactly as if a human had typed them. A bundle with no saved page skips the recipe (§3). The recipe re-detects on the page (overruling a wrong `recipe_hint`), the human's `notes` become the stub body, and `people` carry through as name hints.
3. **File** the result into the archive `inbox/`: zero or one asset as a lone sidecar (or a pointer-only stub), two or more as a bundle folder whose `notes.md` carries the `files:` role hints and the `is_primary` mark (§1.3).
4. **Log** the capture in `notes/research-log.md` (§2.1), before the next bundle is read.
5. **Park** the staged bundle in `fha-inbox/.ingested/`, never hard-deleted.

**The index comes last.** When the archive has an index, the searches of the whole sweep are added to it once, when the sweep ends, also when it ends with an error or Ctrl+C (`_lib.ResearchLogSweep`). That step reads the whole log and the list of every indexed file, so doing it for each bundle would make a large sweep slow in a large archive. If the computer loses power or the window is closed during a sweep, every capture already logged stays in the log, and the index reads as stale until `fha index --changed` or `fha index` reads the log again. When another command updates the index during the sweep, it may have read some of these searches in the log already, so the sweep adds none: each search is listed once, the captures filed after that are reported as logged in `notes/research-log.md` only, and the index reads as stale until `fha index --changed`. If the index cannot be updated at the end, a warning says so and names that command.

**How many at once.** Several hundred captures in one sweep are fine: each takes the same moment in a small archive and in one of 100,000 sources, and the index is touched once. File what came in with one `fha process` command for up to about 100 files. A person reads that preview before saying yes, and the command keeps what it has read of the archive in memory until it ends. Do not run `fha index` in between. A sweep, a filing and a file of facts (`fha claim new --from-file`) each bring the index up to date themselves, once, when they end. A small change made while one of them works gets its turn between two items (TOOLING §1); should the index then lag behind it, the command says so, and `fha index --changed` brings it up to date. An unattended run stops at about 20 items, because somebody has to check what it drafted (`.claude/skills/process-source/unattended.md`).

**A photo saved as `.jfif` or `.jpe`** is a JPEG under a name few photo programs look for. When its first bytes say it is one, its copy in the inbox ends in `.jpg`, for a bundle and for a loose file alike. The bytes do not change, the parked original keeps its name, the output says so, and `original_filename:` in the notes carries the old name to the record. When a bundle already has a file of that `.jpg` name, the copy takes `-2`. A `.webp` comes in exactly as saved.

**Loose files.** A photo or PDF does not need a folder. A `.pdf`, or a picture of any kind the site shows (`_lib.PICTURE_SUFFIXES`: `.jpg`, `.jpeg`, `.jpe`, `.jfif`, `.png`, `.webp`, `.tif`, `.tiff`, `.heic`, `.heif`, `.gif`, `.bmp`), lying directly in the staging folder comes in as an inbox item of its own: type `photo` for a picture and `other` for a PDF, title from the file name with dashes and underscores as spaces, and `needs_info: true` (SPEC §14) so it is not forgotten. Nothing else is guessed, and no search is logged. The original is parked in `.ingested/`. It waits in the inbox like everything else until `fha process` files it. When the inbox already holds an item of that name, the second takes a number in its file name and its title (`farm-2.jpg`, "farm 2").

**Only from a folder of its own.** Loose files are not swept when the staging folder is, contains or lies inside the photo library, the documents folder, the inbox or the archive: a file there may be the only copy. Links, junctions and letter case are resolved before comparing. The files stay, the output says why and what to do instead, and the run ends with exit 1; for the inbox it is one plain line and no warning, because some have the add-on save straight there. Bundles in such a folder still come in. A file that is the archive's own reached through a link is left in place too. When the staging folder is the Downloads folder itself, the output warns that every photo and PDF lying there comes in.

- **Left in place and named with the reason, on every run:** a file of another kind, an empty one, one that cannot be read, one that is not a photo or PDF inside (an error page saved as `.jpg`), and one still being copied (its size or time changes while it is watched for a second). The run ends with exit 1.
- **Not mentioned:** `Thumbs.db`, `desktop.ini`, hidden files, the add-on's batch lists, ledgers and list of links it could not save (`_tree-leads.json`, §5.6), and an unfinished `.crdownload`, `.part` or `.tmp` download, which comes in once it is complete.
- **Duplicates.** A file the archive already holds is not brought in again. It is moved to `.not-filed/`, and one line says where the other copy is, and whether only the caption, keywords or rotation can differ; the run ends with exit 1. To bring it in anyway, use `fha process` on it from the archive's inbox. Compared, in order: the files of this run, the documents folder, what waits in the inbox, the photo folder `fha process` files into (`photos_filing_folder:`, so a photo filed since the last scan is found), and the rest of the photo library. The originals kept in `inbox/processed/` and `.ingested/` do not count, because they do not show that the archive still holds the file. They are a lead: when the file matches one, the files that source records list under that name are compared too, wherever they were filed and however long it takes. The name counts with its number (`scan-003`); only when no record has it does the name without the number do. A file still not found comes in again, and the output says it came in before. When a file that a record lists under that name is not there now, such as on a drive that is not plugged in, the output names it. It says no copy was found only when everything was looked at; otherwise it says a filed copy may be there and to run `fha photoindex`. A duplicate that another program has open stays where it is, with no copy made, and the output says to close that program. Two files match when their bytes match, when a JPEG or PNG has the same picture data (so a keyword or caption changes nothing), or when a filed PDF is exactly the dropped one's bytes with only exiftool's own update after them (a keyword is added at a PDF's end, between `%BeginExifToolUpdate` and `%EndExifToolUpdate` with the size before it). Other programs save changed pages and filled-in forms at the end too, so a filed PDF with anything else added is not a copy: the dropped one comes in, and the output names the filed one to look at. What the archive leaves out is not compared, in the folders or in the photo catalog's rows: photos under `photos_ignore:`, `_set-aside/` in the documents folder, and `_TEMPLATE` files. A file a source record names still counts wherever it lies.
- **What it costs.** Only a file whose size fits is opened. The folder of a filed source is opened only when the index says one of its files may be the same, so a large archive takes no longer than a small one (TOOLING §6 "How a copy is looked for", which also names the copies that can be missed). Similar-sized pictures whose fingerprint the index does not have yet are read for at most 30 seconds a run (exact copies are always compared). Outside the filing folder, the photo library is looked up in the photo catalog (`fha photoindex`), and only a photo the catalog or a source record points to is read, to see that it still is. The output gives the catalog's date. When there is no catalog, or the photo library or documents folder cannot be found (a drive not plugged in), it says that place was not checked.
- **What it can miss.** A TIFF, HEIC or WebP is matched only byte for byte, so one whose filed copy carries a keyword is not recognised; when it came in before, the output names each filed file that may be the copy. A photo added to the library or changed there since the catalog was made can be missed as well. Each comes in as a second item, never lost.

`--dry-run` reports which bundles, which recipe each matched and which stub each would become, and writes nothing. A bundle already in `.ingested/` is skipped, so re-running after an interruption is safe. A malformed bundle (nothing in it to file, unreadable `capture.json`, a listed asset missing, a file still locked by the browser) is reported with its fix and left in place; one bundle's failure never stops the others. Other commands have a turn between two bundles or files (TOOLING §1, "A long command lets others in"). A capture of a photo shared to someone's Ancestry tree that holds no picture is never filed; it is set aside once in `fha-inbox/.not-filed/` and said so.

Because nothing sweeps automatically, **`fha doctor` reminds the human**: when the staging folder holds un-ingested bundles or loose photos and PDFs it reports `staged captures: N item(s) … waiting  next: run \`fha capture --ingest\``. It speaks only when the staging folder exists.

**Working copy (SPEC §12.4):** `--ingest` writes only to `inbox/` and reads no originals, so it works on a `WORKING_COPY` machine; captures made while travelling sweep into the inbox to carry back.

---

## 7. Privacy, safety, and what intake must never do

These bind every front end and the engine alike:

- **Fetching happens in the human's session, on the human's action.** Nothing logs in, stores a credential, or fetches in the background; a front end fetches only what the human's session can already open, when the human asks (§2.4).
- **No local absolute paths leak.** Stubs store alias-form paths; `capture.json` carries the page URL, not a disk path. The one exception is `asset_path_absolute` on a `--path` stub, which never reaches the record (§1.2).
- **Everything enters as pre-source.** No s-id, no accepted claim, no person resolution at intake; all of it is the processing pass's job, gated by human review.
- **Living/restricted decisions wait for processing.** A stub carries a `restricted:` hint at most; the record is where the decision is made.
- **Only the human deletes.** Ingested bundles move to `.ingested/`, processed inbox originals to `inbox/processed/`; nothing is hard-deleted.

---

## 8. Build status

| Piece | Status |
|---|---|
| Inbox contract read by `fha process` (§1) | **built** ([`tools/process.py`](tools/process.py) `_read_sidecar`, `_bundle_file_hints`, `process_pointer_only`, `process_bundle`) |
| Engine `fha capture` (paste, recipes, generic, stub, search log) | **built** ([`tools/capture.py`](tools/capture.py)) |
| `fha capture --path` (§2.6) | **built** (`run_capture_path`; `fha process` reads `asset_path`) |
| Recipes: Ancestry, FamilySearch, Newspapers.com, West Virginia Archives, WikiTree, Find a Grave, Internet Archive + generic | **built** ([`tools/capture_recipes/`](tools/capture_recipes/)) |
| `fha capture --ingest` (§6), loose files, and the `fha doctor` nudge | **built** (`run_ingest`, `_ingest_loose_files`; [`tools/doctor.py`](tools/doctor.py)) |
| Browser companion (§5) | **built** ([`browser-companion/`](browser-companion/)); copied into every archive at `.fha/browser-companion/` |
| Native-messaging host (§5.7) | **built** (`fha capture --host` / `--install-host`; off by default in the extension) |
| Seen It (§5.8) | **built** ([`seen-it/`](seen-it/)) |

Build order: the engine, then `--ingest` (it makes any staged bundle useful), then the extension, then the native host. TOOLING.md §15 (layer 9) lists the tests that show it is done.

---

## 9. Open questions

- **The provisional flag in the stub.** `assets[].provisional` reaches review only as the `[provisional image - …]` line the companion adds to `notes`. A stub frontmatter flag review could filter on would need ingest to read the field.
- **How much a snapshot inlines.** Images and stylesheets are inlined; fonts, web components and lazy-loaded media are not. Inlining more makes the snapshot larger, so the inliner stays minimal until a capture needs more.
