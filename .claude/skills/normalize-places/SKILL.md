---
name: normalize-places
description: >
  "Clean up my place names", "are these the same town?", "I spell this county three ways", "clean up the places on Walter's page". Finds place names that mean the same place and settles them under one, on his yes. Every record keeps its own wording.
---

# normalize-places

One town turns up as "Fairview, Kans.", "Fairview City" and "Fairview, Breton County, Kansas". Until the archive knows these are one place, a page can say "The records disagree" about a burial when both records name the same cemetery. This skill settles which names mean the same place. See [`../_STANDARD.md`](../_STANDARD.md).

It settles names only. A place's own history, its `notes:`, `kind:` and page belong to `place-research`.

## When this runs

"Clean up the place names", "are these two the same cemetery?", "should these three 'Fairview City' mentions be one place?", "the site says these records disagree, but it's the same town", "her page shows two homes, but it was one house". For one name in one record he is already looking at, `process-source` or `review-claims` links it on the spot.

## The contract for this skill (state it before you start)

- **`place_text` is what the record says and is never changed**, not even to fix a misspelling. A link says which place the words mean.
- **Nothing is written without his yes**, and each write is previewed first.
- **Never add a name that fits two registered places.** An alternate name joins two places on every page at once. When the evidence is thin, ask him or leave the name unlinked.
- **A name or county with known dates goes in `history:`**, not in `alt_names:`.
- **No coordinates change without his yes** to the match shown.
- **Online, send only the place name and the period**, never a person's name. Never look up a living person's home address or a place marked `restricted:`.

## Flow

1. **Gather.** Read what he already declined first: the `## Q:` entries in `notes/questions.md` that ask whether a name is a place, with `status: closed (not pursuing)`. Do not raise those again unless a new record bears on them, and say which one.
   ```
   fha places candidates --unsettled    # every unlinked name, one-offs too (--all prints a long last section whole)
   ```
   Work in the order it prints: names the records disagree over, names that could not be compared, then the rest by count. The first two show the person and the other record, so you can open both. Real disagreements are in the first list too: a birth in Easton, New York and a birth in Millbrook, Kansas are two places, and `weigh-evidence` takes those.

   **When he names one person**, start from that person's page instead:
   ```
   fha places candidates --person <p-id>    # the places on one person's facts, in date order; writes nothing
   ```
   It lists the pairs that may be one place, with the reason. A reason is a lead, and nothing more. Open the records behind each pair and say which of these it is:
   - **One place with two names.** Link the facts, and propose the alternate name if it is likely to come up again.
   - **One home that a record describes loosely**, such as a newspaper that names the next town over. Link that fact alone. Never add the loose name as an alternate name: somebody else may really have lived there.
   - **Two real places.** Leave both, and tell him what shows it.

   Then offer the same repair to the other people it lists. A fact that names several people is settled for all of them by one link. For other people's facts with the same words, or in the same record, open each record and propose those links by name, each on its own evidence: "Margaret's 1910 census says the same as Walter's. Shall I link hers too?" When two places are both on the list of places already, moving a fact from one to the other is a correction, so show him both entries first.

2. **Look in the archive first.**
   ```
   fha places link                      # names that already fit exactly one registered place; writes nothing
   ```
   Then compare each remaining name with every entry in `places/places.yaml`: its `name:`, `alt_names:`, `hierarchy:`, `history:` and `within:`. `fha places link` also lists the names that fit two places. If two entries turn out to be one place, propose which to keep, link the other's claims to it with `fha confirm place … --into`, and tell him the other entry stays, since no command removes one. Open the source record behind the name: the county, the parish or the neighbours it gives often settle it.

   Then `fha places lint --all` for the other half of the job: a county or country written two ways in the `hierarchy:` lines (PL008), and places that say no country and have no coordinates (PL007).

3. **Research what is left.** For each name decide which it is: the same place spelled another way, an older name, a county or state that changed, a misspelling, or a different place with a similar name. Note where each answer came from (the record, a gazetteer, a county history) and mark anything from memory "(check this)". Log an online search in `notes/research-log.md` (SPEC §17c).

4. **Propose in batches** of about five places, in plain words, each with its reason and its source. Give one proposal per name:

   | What you found | What you propose |
   |---|---|
   | It is a registered place | Link the claims to it |
   | Another name or spelling for one, likely to come up again | Add it as an alternate name, then link |
   | An older name or county, with dates | Add it as a dated older name, and link the claims |
   | A real place that is not registered | Register it and link the claims |
   | One county or country written two ways (PL008) | The spelling most places use, in every `hierarchy:` |
   | A place that says no country (PL007) | Its whole modern hierarchy, or coordinates for `geocode` to work from |
   | It fits two places, or the evidence is thin | Leave it alone, and say what would settle it |

   "Walter's two burial records say Elm Hill Cemetery in Fairview and Elm Hill Cemetery in Breton. Fairview is in Breton County, so I think they are one cemetery. It isn't on your list of places. Shall I add it and link both records?"

5. **Write only what he approved.** Run each command with `--dry-run` first (`fha places link` previews on its own), check the preview, then run it for real.
   ```
   fha places link --apply                                   # the whole list, when he approved every name on it
   fha confirm place <c-id> <c-id> --into <l-id> --dry-run   # link these claims to a registered place
   fha confirm place <c-id> <c-id> --name "Elm Hill Cemetery" --hierarchy "Elm Hill Cemetery, Fairview, Breton County, Kansas, USA" --dry-run
   fha places set <l-id> --aka "Fairview City" --aka "Fairvue" --dry-run
   fha places set <l-id> --history "1858/1861 | Fairview, Breton Co., Kansas Territory, USA" --dry-run
   fha places geocode --place <l-id> --dry-run               # a new town or cemetery with no coordinates
   ```
   - **`--aka` and `--history` replace the whole list.** Read the entry's present values in `places/places.yaml` and pass every one again, word for word, with the new one. If the preview removes a name, a comment, a `source:` or a `note:`, stop and ask him. If it warns that the name is another place's, do not add it.
   - `fha places link --apply` links every name on its list, so never run `fha places link --apply` while a name he declined is on its list, or one he has not approved. Link the others with `fha confirm place … --into`.
   - After adding an alternate name, run `fha places link` again: it shows which other claims the new name now reaches. If one of them is a different place, put the old list back (`--aka -` when there was none).
   - Before a place is registered, the `--name` preview checks whether the archive writes its county or country another way. When it stops with two commands, read him both spellings and run the one he picks. Every new place gets a hierarchy up to the country, or coordinates.
   - No command changes the words of a `hierarchy:` line. Once he has picked a spelling, edit only those lines in `places/places.yaml`, for the places PL008 lists, then run `fha index --changed` and `fha places lint` again.
   - A `--name` preview shows a made-up l-id. The real one is in the output of the write; use that for `geocode` and for his notes.

   Each command says when the index is up to date; run `fha index` only if one asks for it. Then, once after the last batch:
   ```
   fha places lint                      # one name on two places shows here
   fha lint --changed                   # reports on everything when places.yaml changed; plain `fha lint` without Git
   fha compare <p-id> --accepted-only   # for a person whose records disagreed: do they agree now?
   ```

   **Remember what he declined.** Append an entry to `notes/questions.md` (SPEC §17b), with his reason in his words:
   ```markdown
   ## Q: Is "Lakeside, Kansas" the same place as Lakeside, Marsh County, Kansas?
   - origin: agent
   - status: closed (not pursuing)
   - refs: [l-…, c-…]
   - context:
     - 2026-07-01 (human): no, he thinks this is the farm, not the town
   ```
   When he does not know and wants it kept in view, write the same entry with `status: open`.

   The site shows the change after `fha site page <p-id>` for a few people, or `fha site` for many.

   Close by saying which names were joined, whose pages changed, which disagreements went away, and what is still open. When a place has a history worth telling (a renamed town, a county that split), offer `place-research` for it.

## Guardrails

- `place_text` never changes; every link is a `place:` line the commands write.
- Two places with one name stay two places. A name that fits both is linked claim by claim, only when its own record says which.
- `places/places.yaml` is written by the commands, never by hand, except the spelling of a level in a `hierarchy:` line he has approved.
- An alternate name is never removed to add another.
- Record IDs in prose are `[[ ]]`-wrapped (_STANDARD.md §11), and prose follows _STANDARD.md §4.
