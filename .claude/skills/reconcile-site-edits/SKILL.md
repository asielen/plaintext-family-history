---
name: reconcile-site-edits
description: >
  Run when the human says "regenerate the site but keep my manual edits" / "I edited the site's HTML by
  hand, don't lose it" / "fold my page changes back in". `fha site` is deterministic and never reads its
  own output, so a hand-edited HTML file is overwritten on the next build. This skill reads the edited
  HTML, diffs it against a pristine `fha site` baseline to recover the human's intent, folds that intent
  into the correct SOURCE (styling → `.fha/design/custom.css`, homepage copy → `notes/home.md`, person prose →
  that person's record, title/hero → `fha.yaml` `site:`), then re-runs the deterministic build so the edit
  survives cleanly. Every source write is human-confirmed first.
---

# reconcile-site-edits

The recovery path for the one thing the source-first model forbids: hand-editing a generated HTML file. `fha site` compiles archive data plus a few human-editable source files into HTML and **never reads the generated HTML back** (TOOLING §12). That is what makes regeneration safe and repeatable, and it is also why a hand-edit of the output is lost on the next build. This skill leaves that alone. `fha site` stays deterministic, and the fuzzy reconciliation lives **only here**: the skill reads the human's edited HTML, works out what he meant, folds it into the right *source* layer, and lets the deterministic build carry it forward. See [`../_STANDARD.md`](../_STANDARD.md) and [`docs/CUSTOMIZING_SITE.md`](../../../docs/CUSTOMIZING_SITE.md).

## When this runs

Invoked only. Triggers: "regenerate the site keeping my manual edits", "I tweaked the site's HTML, don't lose it", "make my page change stick", "fold my edits back into the source". It never runs on its own, and it never runs as part of a routine `fha site`; a clean rebuild has no edits to reconcile.

## The contract for this skill (state it before you start)

- **`fha` stays deterministic; the judgment lives here.** This skill never teaches `fha site` to read its output. It reads the edited HTML *itself*, decides intent, and writes source. The generator only ever runs in its normal, deterministic mode.
- **Never keep the edit in the HTML.** The generated file is not a source. The fix is always a change to a source layer that the next `fha site` reads; folding the intent into source and re-running the build is the only change that lasts.
- **Every source write is previewed and human-confirmed first.** Reconciliation is inference, and inference can be wrong. Show the human the exact source change you propose, in plain language, and apply it only on his say-so, one confirmation per change. Silence is not consent (_STANDARD.md §3).
- **Never overwrite human-written text, never edit below a `<!-- GENERATED … -->` header** (_STANDARD.md §3). A homepage or person edit is *merged into* existing prose, not pasted over it. If the human's HTML edit landed on a `GENERATED` block (a timeline row, the sources index), that content is not hand-editable: say so and route the real fix to its source (a claim, a record) instead of folding it anywhere.
- **Facts still need sources.** A factual sentence a hand-edit added to a person page is a claim, not styling. Route it through the normal gate (draft it `suggested` and hand to `review-claims` / `write-biography`); never slip an unsourced fact into a record as accepted prose (_STANDARD.md §3.1).
- **Respect privacy on rebuild.** The re-run is a normal `fha site --standalone`, so living/unknown and `restricted` redaction still applies; a hero image or embedded photo the human added gets the same EXIF-stripping as every other site image, and because the human placed it, it ships even when it shows someone living or comes from a private record; the build warns, so read the warning back to the human (SPEC §21, TOOLING §12).

## Flow

### 1. Find the edited output and confirm the intent is real

Ask the human which generated file(s) he changed, or locate the edited site folder. Confirm you are looking at a *generated* site (an `fha site` output dir), not a source file; reconciliation only makes sense for hand-edits of the output.

### 2. Rebuild a pristine baseline to diff against

`fha site` is a pure function of the source, so a full build **into a scratch folder** reproduces exactly what the generator last produced from the current sources, without touching the human's edited copy:

```
fha site --out .cache/site-baseline --standalone --full
```

The difference between his edited HTML and this pristine HTML **is** his intent. Diff the edited file against its baseline twin; the delta is what to reconcile. (If the sources changed since he edited, the diff may also show real data updates. Separate those from his hand-edit before folding anything.)

### 3. Classify each delta by the source layer it belongs to

For every change in the diff, decide which source owns it:

| The hand-edit changed… | It belongs in source layer… |
|---|---|
| A colour, typeface, text size, spacing, portrait size or tile size that matches a dial | `fha site look NAME VALUE` (see the Styling step below); never a hand edit of the dial block |
| Any other CSS / inline style | `.fha/design/custom.css`, below the dial block |
| Homepage welcome/intro copy (prose in the home intro region) | `notes/home.md`, written with `fha site home` |
| A part of one person, source or place page deleted by hand (the map, the timeline, a record's files list) | that record's `site: hide:`, written with `fha site hide ID NAME...` (names in TOOLING 12 "Section names"); a look choice, not privacy |
| A person's biography or story prose on their page | that person's curated `people/…` record |
| The masthead archive name, or the homepage hero title / tagline / image | `fha.yaml` `site:` (`site.archive_name`, `site.hero`), written with `fha site set` |
| Who the homepage's "Featured ancestor" is, or how long a featured newspaper article must be | `fha.yaml` `site:` (`site.featured_person`, `site.featured_article_min_words`), written with `fha site set` |
| The one line under the featured ancestor's name | that person's `summary:` line in their `people/…` record |
| A generated fact block (timeline row, sources index, claims table) | **None: it's `GENERATED`.** The real fix is upstream: a claim, a vital, a record. Say so; don't fold it. |

An edit can span layers (a restyled *and* reworded homepage). Split it: the colour goes to `custom.css`, the words go to `notes/home.md`.

> **Finding `custom.css`.** The stylesheet always sits **beside the tools that build the site**: `site.py` resolves its design package as its own folder's sibling. An installed archive keeps its tools and design package under the hidden `.fha/` folder, so the file `fha site` reads is `.fha/design/custom.css`. An archive whose tools sit at the root uses `design/custom.css`. Check which `tools/` directory exists and write `custom.css` next to it. Writing the other path creates a file the build never loads, and the styling is lost on the next rebuild without any warning.

### 4. Propose each source change in plain language, and confirm

For each classified delta, show the human the precise source edit you intend (the file, and the before and after in words a text-editor user understands) and get his yes before writing:

- **Styling that matches a dial → `fha site look`.** The dials are `page`, `paper`, `ink`, `accent`, `links`, `heading-font`, `body-font`, `text-size`, `spacing`, `portrait-size` and `tile-size` (`fha site look --list` shows them and what each accepts). When his edit is one of these, propose the command and run it on his yes: *"You made the writing bigger. I'll run `fha site look text-size larger`. OK?"* The verb checks the value, prints what it replaced and the command that undoes it, and builds nothing; then run `fha site`, a quick build. For a colour he wants on dark screens too, add `--dark VALUE`. Never write into the `fha:look` block at the top of `custom.css` by hand; the verb owns it. Only what no dial covers goes into `custom.css` as below.
- **Other styling → `.fha/design/custom.css`.** Translate the inline HTML style into a token override or rule appended to `custom.css` (`.fha/docs/DESIGN.md` in an installed archive, "Customizing"): *"You made the links green in the HTML. I'll add `:root { --accent: #3e4a3a; }` to `.fha/design/custom.css` so every page picks it up. OK?"* Prefer a token override to a brittle selector; append to his existing `custom.css` (below the `fha:look` block if there is one) instead of rewriting it. A `:root` override changes the light page only: a phone or computer set to dark mode keeps the site's own dark colours, so it stays readable. If he wants his colour on dark screens too, propose a second, lighter value in its own block, `@media (prefers-color-scheme: dark) { html:root { --accent: #9fc29a; } }`, and say what it is for.
- **Homepage copy → `notes/home.md`.** Merge the reworded prose into `home.md`, keeping his existing words around it, then write the merged text with `fha site home --file PATH` (read the current words first with `fha site home --show`; `--dry-run` shows the change; the old words come back with the undo line it prints). Never edit `notes/home.md` with a text editor tool. Photo embeds stay in Obsidian embed form (`![[s-id|caption]]`), not raw `<img>`; the build renders the derivative and caption from that (docs/CUSTOMIZING_SITE.md, "Putting a photo in your writing").
- **Person prose → the record.** Fold the edited biography or story text into that person's `people/…` file, merged around existing prose, never over it. If the edit is a **fact**, stop and route it as a `suggested` claim through `review-claims` (or draft it with `write-biography`'s marker rules): a factual sentence needs a `[[s-…]]` citation, and only the human moves it to accepted.
- **Title / hero / featured ancestor → `fha.yaml` `site:`, through `fha site set`.** Do not edit the YAML yourself. Preview with `fha site set archive_name "The Hartley Family" --dry-run` (the same verb for `hero.title`, `hero.tagline`, `hero.image`, `hero.focus`, `featured_person`, and every other `site:` setting; `fha site set --list` shows them), show him the old and new value it prints, and on his yes run it again without `--dry-run`. It keeps the comments in his file, refuses a misspelt name or a value the site would ignore, and prints the command that puts the old value back. If the verb refuses and says to edit the line by hand (a `site:` written on one line, or a key it cannot safely rewrite), show him the exact line to change in `fha.yaml` and what it should become, and let him make that edit himself.

Apply each confirmed change to source. Leave anything he does not confirm unwritten and say what you skipped.

### 5. Re-run the deterministic build and verify the edit survived

With the intent in source, rebuild the real site the normal way:

```
fha index                                                     # freshness covers home.md / records / fha.yaml
fha site --out generated/site --standalone --full --dry-run   # preview the rebuild (generated/site is the default)
fha site --out generated/site --standalone --full
```

Open the regenerated page and confirm the human's change is present *because it comes from source*, which shows it will survive every future build. Then remove the scratch baseline (`.cache/site-baseline`). Tell the human, in plain words, which source file holds his edit, so next time he can edit that file directly instead of the HTML.

## Guardrails

- **Never** patch or preserve the generated HTML as the fix. The source is the fix; the HTML is rebuilt.
- **Never** teach or trick `fha site` into reading its own output; the diff-against-baseline reconciliation is this skill's alone.
- **Never** write a source change without showing it and getting an explicit yes: one confirmation per change, and silence accepts nothing.
- Any record ID folded into prose (a person record, `notes/home.md`, free text routed to a source) is `[[ ]]`-wrapped, `[[id|Name]]` preferred; bare IDs only in structured fields and tool arguments (_STANDARD.md §11).
- **Never** overwrite the human's existing `custom.css`, `home.md`, or record prose (append and merge around it), and **never** edit below a `GENERATED` header; route a fix that landed on a generated block to its upstream record instead.
- **Never** fold an unsourced *fact* from a hand-edit straight into a record as accepted prose. It goes through the claim gate like any other fact.
- Respect privacy on the rebuild: it is a standalone snapshot, so redaction, EXIF-stripping, and living-co-depiction drops all still apply to anything the human added.
- Prose folded into a person record or `notes/home.md` keeps each paragraph on one line, with a blank line between paragraphs: never hard-wrapped at a column and never one sentence per line (_STANDARD.md §4).

## Done when

- A hand-edited generated HTML page is reconciled by diffing it against a pristine `fha site` baseline, classifying each delta to its source layer, and (on the human's per-change confirmation) folding it into `.fha/design/custom.css` / `notes/home.md` / the person record / `fha.yaml` `site:`. The generated HTML itself is rebuilt, never patched.
- A re-run of `fha site` reproduces the human's edit **from source**, showing it survives regeneration, and the human is told which source file holds it.
- Any factual hand-edit is routed through the claim gate (`suggested` → `review-claims`), never written as accepted fact; no human prose is overwritten and nothing below a `GENERATED` header is touched.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9); the skill introduced nothing new.
