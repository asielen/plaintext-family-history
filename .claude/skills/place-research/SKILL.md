---
name: place-research
description: >
  Run when the human says "fill in Suwałki's history" / "what was this town like then?" / "flesh out this
  place". Pulls the place's neighborhood, drafts dated `history:` entries, a short registry note and
  longer prose for the place's page (context prose, loose citations OK, AI-DRAFT marked), links
  `[[l-…]]`/`[[p-…]]`, and proposes registry entries for `fha confirm place` to write. Never edits
  `places.yaml` coordinates without human confirmation, and never writes inside a page's generated lists.
---

# place-research

Places carry history (a town is renamed, a county forms, a parish splits), and that context makes the family story easier to follow. Place background is *context*, unlike a vital fact, so **loose citations are acceptable here** (AGENTS.md workflow note): a bare fact still wants a source, but the dated history of a town is background, not a claim. This skill drafts that history and proposes clean registry entries for the deterministic tool to write. See [`../_STANDARD.md`](../_STANDARD.md).

## When this runs

"Fill in Fairview's history", "what was this town called back then?", "flesh out this place", "should these three 'Fairview City' mentions be one place?" When he wants the archive's place names sorted out in general, or asks why two records disagree about a place that is really one, that is `normalize-places`.

## The contract for this skill (state it before you start)

- **Never edit `places.yaml` coordinates without explicit human confirmation** (AGENTS.md §"Don'ts"). Coordinates anchor a place's identity: you draft history and notes, and you don't move the pin.
- **Registry writes go through `fha confirm place`, not by hand.** Minting or merging an `l-id` and relinking claims is the deterministic tool's job.
- **Context prose reads as context.** Loose citations are fine for a town's background; a bare vital fact still needs a source. Write history so a reader sees it as background.
- **Long prose goes on the place's page, in AI-DRAFT markers.** The registry's `notes:` holds a line or two; anything longer (what the town was, the story of the house) goes on the place's page (SPEC §15), which the human accepts with `fha confirm draft <l-id>`. A place with no page gets one only on his yes.
- **The page's generated parts are the tools'.** Never write between a `<!-- GENERATED-BEGIN … -->` and its `<!-- GENERATED-END … -->` (the facts under the title, and the lists under `## Who was here`, `## Through the years` and `## Sources`), and leave the purpose block at the top as it is.
- **Respect privacy** on any person you cross-link into place notes or a page.
- **A place's `kind:` comes from the list and from context.** No tool assigns one: you propose it from what the records say about the place, never from the name alone, and write it only on his yes. Use one word from SPEC §15's list of place kinds, or from the owner's `place_kinds:` in `fha.yaml`. On his yes, write it with `fha places set <l-id> --kind WORD`, never by hand; the command refuses a word that is not on the list. When none fits, propose the word you would add and why, and add it to `place_kinds:` in `fha.yaml` only on his yes (no command writes that list yet). Never invent a kind and never change one he wrote.

## Flow

1. **Pull the place's neighborhood.**
   ```
   fha find --related <l-id>          # the place's world: claims naming it, people associated,
                                      #   micro-places (within: children), existing history:
   fha find <l-id>                    # the registry entry + every reference
   ```
   Read what's already in `places.yaml` for this `l-id` (its `hierarchy`, `alt_names`, `kind`, existing `history:` entries) so you extend it and never overwrite it.

1b. **Say what the place is, if it has no `kind:`.** Pick the word from the list (`country`, `state`, `county`, `township`, `district`, `town`, `neighborhood`, `address`, `farm`, `cemetery`, `church`, `school`, `hospital`, `institution`, `military`, `station`, `park`, `business`, plus any in `fha.yaml`'s `place_kinds:`) from what the archive says about the place: its name, and also its `notes:`, `history:`, page, and the claims and sources step 1 pulled. No tool picks a kind; you propose one with its reason: "Fairview Cemetery is a cemetery: the 1948 obituary buries Louisa there. Shall I write that?" On his yes, run `fha places set <l-id> --kind cemetery` (add `--dry-run` first to show him the line); the command puts the line under `name:`, keeps every comment in the file, and prints the command that puts the old kind back. Never guess from the name alone when the records do not back it: "Fort Scott" may be a town and "Oak Park" a village, so ask him instead. When no word fits (a mill, a ferry), say which word you would add to `place_kinds:` and why, and add it there and on the place only on his yes.

2. **Draft dated `history:` entries and place notes.** Add to the place's `history:` list the dated name and jurisdiction changes, each as a period plus what it was called or governed by:
   ```yaml
   history:
     - {period: "1858/1861", hierarchy: "Fairview, Breton Co., Kansas Territory, USA"}
     - {period: "1861/..",   hierarchy: "Fairview, Breton County, Kansas, USA"}
   ```
   Translate the human's plain words into EDTF periods yourself ("became a state in 1861" → the interval boundary). A line or two of background (when the town was laid out, the parish it belonged to) can go in the place's `notes:` with `fha places note <l-id> --text "…" --dry-run`, then without `--dry-run` on his yes. Longer context prose goes on the place's page (step 2b). Cross-link `[[l-…]]` for related or parent places and `[[p-…]]` where a person belongs in the story. A loose citation (a county history, a general reference) is acceptable for context; a hard fact still wants its `[[s-…]]`.

2b. **Write the longer prose on the place's page.** The page is `places/{slug}_{l-id}.md`. `fha places page <l-id> --dry-run` tells you which case you are in: it says "already has a page" and names the file, or it previews making one. If there is none, say what you would write and ask whether to make one; on his yes:
   ```
   fha places page <l-id>
   ```
   In an archive with `links: obsidian` this turns the place's generated note into the page under the same file name, so existing links still open it. Then write under the page's own sections, whichever fits:
   - `## Description`: what the place is or was, in a short paragraph or two.
   - `## Stories`: a family story set there, only from what the archive holds (a Story block, a transcript, an anecdote he told).
   - `## Biography`: the place's own history in order, when there is enough for it. It is not scaffolded; add the heading above `## Stories`.
   - `## Research Notes`: your working notes (what you checked, which reference you used, what is still unclear). This section never publishes.

   A section that holds only `*(none yet)*` is empty: replace that line with your text. Leave any paragraph he wrote exactly as it is and add yours before or after it. Wrap everything you write (Research Notes included) in a marker placed at the end of the block, as `write-biography` does:
   ```markdown
   <!-- AI-DRAFT 2026-07-01 {your-model-id} - place description drafted from the county history and accepted claims -->
   ```
   Background prose cites loosely (a county history, a general reference); a fact about the family still cites its `[[s-…]]` from an accepted claim. Show him the text, then offer `fha confirm draft <l-id> --dry-run` and run it without `--dry-run` only when he accepts. Never edit the marker by hand.

   The site leaves a draft out together with an unmarked paragraph directly above it, until he accepts it (`write-biography` guardrails), so keep the marker tight against your own block and write around his paragraphs rather than in the middle of them.

   **A restricted place** can have a page like any other. A place marked `restricted:` in its registry entry, or one inside such a place, gets no page on the family site, so say plainly that what you write on it stays at home. A place the site leaves off only because nothing published is recorded there (an address where only living or private people are recorded) is different: once a published record lands there, its page and its accepted prose go on the site. Say so, keep living relatives' names out of the prose, and if he wants the place kept home for good, tell him to add `restricted: true` to its entry in `places/places.yaml`. Never add or remove `restricted:` yourself.

3. **Where a recurring unlinked place-text needs a registry entry, propose it and let the tool write it.**
   ```
   fha places candidates              # recurring unlinked place_text clusters (≥3) + GPS clusters
   ```
   When a cluster (e.g. three claims all saying "Fairview City, Breton Co.") needs its own `l-id`, or should merge into an existing place, present it plainly and act on the human's pick:
   ```
   fha confirm place <c-id> <c-id> --name "Fairview" --hierarchy "Fairview, Breton County, Kansas, USA" \
     --dry-run
   # or merge the cluster into an existing place:
   fha confirm place <c-id> <c-id> --into <l-id> --dry-run
   ```
   This mints (or merges) the `l-id` in `places.yaml` **and** relinks the named claims' `place:`, so the cluster stops showing up as unlinked. Preview first, then apply. You never hand-write the registry entry or hand-relink the claims.

4. **Lint both surfaces, with the index current.** `fha confirm place` brings the index up to date itself and says so ("The search index is up to date with this change."); run a full `fha index`, which is slow on a big archive, only when a command tells you to. A `history:` or page text edited by hand is not in the index yet, so pick it up first with `fha index --changed`, or `fha places lint` checks the old entry.
   ```
   fha index --changed                # only after a hand edit (history:, a page's text)
   fha lint
   fha places lint                    # registry hygiene: orphan l-ids, duplicates, dangling within: links
   ```
   Then run `fha views places`. In an archive whose `fha.yaml` says `links: obsidian` it rebuilds the place's Obsidian note from the new `history:` and `notes:` and gives a new place its note; in either link mode it brings each place page's facts and lists up to date. If you wrote links by hand on a page in an Obsidian-mode archive, run `fha normalize-links --write` first (_STANDARD.md §11).
5. **If a specific place (a town, village, church or cemetery) has no coordinates, offer to look them up.** A country, state or historic region ("Prussia") needs none; leave it as it is.
   ```
   fha places geocode --place <l-id> --dry-run   # what GeoNames found: coordinates, missing county/state/country
   ```
   Show the human the match in plain words. Only on their yes to that match, run it without `--dry-run` and answer the tool's `[y/N]` with their yes (in a shell that cannot type, `echo y | fha places geocode --place <l-id>`). If it lists several candidates, read them out and let the human pick; the tool prints the `fha places set <l-id> --coords "LAT, LON"` for each, and you run the one they chose. You never type coordinates of your own into the registry.

   Report plainly: "I added Fairview's history from territory to statehood and joined the three loose 'Fairview City' census mentions into one place. I left the map coordinates as they were." (Cosmetic: a relinked claim's place shows as a clickable `[[l-…]]` in an affected person's timeline only after that person's next `fha views timeline <p-id>`. The label text is unchanged until then, and a later `review-claims` or `write-biography` pass picks it up; regenerate now only if you want the link live.)

## Guardrails

- **No coordinate in `places.yaml` is changed without an explicit human confirmation.**
- Registry entries are minted or merged via `fha confirm place`, never by hand-editing `places.yaml`.
- Dated `history:`, place notes and page prose read as context; a bare fact still carries a source.
- A place page is made only on the human's yes (`fha places page`). Everything written on it sits in AI-DRAFT markers until `fha confirm draft <l-id>`, and nothing is written inside its GENERATED regions or its purpose block.
- Extend existing registry entries; never overwrite a human's `hierarchy`/`alt_names`/`notes`/`kind`.
- A `kind:` is a word from the list or from `place_kinds:`; a new word is proposed, never invented.
- Any record ID written into place notes or history prose is `[[ ]]`-wrapped, `[[id|Name]]` preferred; bare IDs only in structured registry fields and tool arguments (_STANDARD.md §11).
- Place notes, page prose and `history:` prose keep each paragraph on one line, with a blank line between paragraphs: never hard-wrapped at a column and never one sentence per line (_STANDARD.md §4).

## Done when

- Researching a place in a session on `example-archive` drafts dated `history:` with `[[l-…]]` links and proposes any registry write via `fha confirm place`.
- Longer prose lands on the place's page inside `<!-- AI-DRAFT … -->` markers, the page made only on the human's yes, and the page's GENERATED regions are byte for byte as `fha views places` wrote them.
- **No** coordinate in `places.yaml` is changed without an explicit human confirmation.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9), and `fha places lint` stays clean.
