---
name: review-claims
description: >
  "Review the census claims", "let's go through what you drafted", "Margaret's birth date is wrong, it should be 1849", "correct a fact". Shows each drafted fact with its evidence and writes his decision. When a fact is wrong, shows what each record says and puts it right with him. Only he accepts.
---

# review-claims

Stage C of the pipeline, and the **only** path a drafted claim takes to `accepted`. The deterministic half is `fha claim`: it moves a claim's status and stamps `reviewed:`, one claim at a time or several c-ids in one status-only batch. This skill adds *presentation and capture*: it shows each suggested claim with its evidence so the human can decide quickly, and turns his stated decision into the right tool call. Every skill that ends in review (`process-source`, `mine-transcript`) hands off here. See [`../_STANDARD.md`](../_STANDARD.md).

## When this runs

"Review the census claims", "review this source", "let's go through the Hartley notes", or automatically as the last stage of `process-source` / `mine-transcript`. Always scoped to **one source at a time**, because a source's claims share evidence. **A pile of sources is reviewed one after the other and closed out once:** steps 1 to 4 and his decisions for each source, then the one list of questions when `process-source` filed them (its step 9), then the cross-check, the views and the check (steps 5 to 7) once for all of them, also when he stops before the pile is done. The one exception to one source at a time: a GEDCOM-import source (`fha gedcom import`) can hold thousands of claims and is reviewed **person-by-person or family-by-family** ("review the Hartleys"), never front-to-back. `fha claim list --around <p-id> <p-id>` lists only the open facts of the people asked about. Leave the rest until he asks.

**"What is still open?"** `fha claim list` shows every open fact at any time, record by record, and `--around <p-id>` or `<s-id>` those of one person or one record. The workbench's Review page shows the same. Never set him a time to come back.

**If an earlier session broke off, its close-out is still owed.** Nothing in the archive says that a close-out was run, and neither `fha report` nor `fha lint` names two accepted facts that contradict each other. So look once at the start of a session, before new work, without asking him:

1. Every decision writes its day on the fact. Search the files in `sources/` for `reviewed:` and find the newest day. Every source with a fact reviewed on that day or in the seven days before it goes on the list.
2. Run steps 5 and 6 for all of them together: `fha xref --around` with those sources, then one `fha views refresh --around` with the people those facts name. Where the close-out was run after all, this changes nothing.
3. Their check is step 7, once, at the end of today's work. Run it now when no other work follows. If Git no longer lists one of those source files as changed, it was committed since, and `fha lint --changed` does not see it: use plain `fha lint`.

Tell him only what it turned up ("Last time two births of Frank Odell were accepted, about 1840 and about 1850. Both can't be right."), then go on. Skip a pair that a note in the source's record names as compared and left open (step 5).

## The contract for this skill (state it before you start)

- **The human is the only gate to `accepted`.** The skill presents; the human decides. **Never** set `status: accepted` without an explicit decision the human stated *this session*: no accepting on his behalf, no inferring a yes from silence, no batch-accepting "the obvious ones." Grouping is **presentation and capture, never judgment**: a batched reply ("accept 1–4") states one decision per numbered claim, and a claim his reply doesn't cover stays `suggested`.
- **`accepted` is written only through `fha claim <c-id> [<c-id> …] --status accepted`,** which stamps `reviewed:` (lint E006 fails on an accepted claim with no `reviewed:` date). Directing that tool *is* his accept. Whether it carries one c-id or several, the decision behind each is his.
- **Translate, don't quiz** (_STANDARD.md §4): show each claim as a sentence with its evidence, not as a YAML blob. Never say "c-id" or "EDTF" to him without a plain gloss.

## Flow

1. **Locate the source, list its suggested claims, and hand him the evidence itself.**
   ```
   fha find <s-id>        # record path, asset files, claim counts by status
   ```
   Skip the command when the source was filed this session and the command that made it printed its record path and files. (If the human named the source in words, such as "the 1880 census", resolve it first with `fha find --json "1880 U.S. Census" --kind source`, which looks for words that stand together in its title and lists 20 at most (when a NOTE beside the list says it stops there, add `--limit 500` or use more exact words), or with `fha find <p-id>` on a person it names, then confirm you've got the right one.) Then **relay the paths** so he can look at the actual evidence while you talk: the source record's path and each asset file's on-disk path, as clickable paths in plain words: "The census scan is at `documents/census/1880-census-hartley.jpg`. Open it alongside and we'll go through what it says." He should never have to review a claim about a document he can't see. Open the source `.md` and read its `## Claims` block; the ones with `status: suggested` are the backlog. A suggested claim that already carries a `reviewed:` date was parked in an earlier session ("checked, still open", SPEC §8.1). Say so when you reach it, so he knows he has seen it before.

2. **Offer the three review styles, let him choose** (AGENTS.md §"Review claims with the human"):
   - **Guided, one-by-one**: you walk each claim in turn (the default; best for a handful, or when he wants your read on the evidence).
   - **Batched**: you present the claims in **numbered groups of about five, grouped by person**, each claim as a one-line sentence plus its anchor, a confidence flag when the evidence is shaky, and its source link (step 3). He replies with one grouped decision ("accept 1–4, edit 5: the date was June 1923"). Every number is one claim, so each claim still gets an **individually stated human decision** with less typing. **Offer Batched proactively** whenever a source has more than about six suggested claims; one-by-one pacing on a forty-claim census wears him out.
   - **Self-serve skim**: you open the source file and let him skim the whole `## Claims` block himself, then tell you the decisions. Offer this for a long backlog or when he'd rather drive.

3. **Every claim shown, in any style, carries its evidence link.** Present, in plain language:
   - the claim as a **sentence** ("Thomas Hartley, occupation bookkeeper, Plains Junction Railroad, about 1880"),
   - for a birth, baptism, death, burial, marriage or divorce, **whose event it is**, by name and separately from who else it names: "this records the DEATH of Ethel Hartley; it also names her son Calvin Hartley (as a survivor)". This is where a record put on the wrong person (a mother's obituary filed under her living son) is caught, before it becomes fact,
   - for a death, burial or marriage, in any review style, batched included, **whether someone else in the archive has the same name** in the same years and region. Run the neighbour check of `merge-identities` ([`same-name.md`](../merge-identities/same-name.md), step 2) before he decides: search the first given name and surname only (a middle name shuts out the record that has none) and the surname alone. `fha brief --who "<first given name> <surname>" "<surname>" --kind death --year 1915` runs both searches and also reads private names. The drafts under review are in its answer too, and prove nothing about themselves. When the check was already run for this record earlier in the session, use what it found and do not search again. When there is a neighbour, name that person and say what separates the two people, so the death of one is never accepted onto the other,
   - for **any other claim naming several people** (a residence, an occupation, an event, a note) that does not already say whose fact it is, **ask him before he decides**: "This names Charles, Mary and Paul. Is it about one of them, a few of them, or all of them equally, like a party they all went to?" His answer goes in with his decision: `fha claim <c-id> --role subject:p-… --role witness:p-… --status accepted`, with `subject` for the one(s) it is about and the others by their part (`spouse`, `child`, `witness`, a plain word), or everyone under `subject` when he says it belongs to all of them. Never pick "everyone" for him: an unroled son on his father's job reads as the son's job on his timeline (SPEC §8.3, lint W149),
   - when the source's `named_as:` has an entry for a person the claim names, **how the record names them and what tied it**: "printed as T. E. Hartley, Clerk; identified by initials and place". A claim resting on a tie weaker than a full name says so before he decides; the entry is his to correct, and a missing one is offered, never written without his yes.
   - its **evidence context**: the `anchor:` (the exact spot in the source: a page, a line, a timestamp) and, where the source is a transcript or note, the quoted span it was drawn from,
   - its **source link**: the anchored source file path (the asset file the claim's anchor points into when you can identify it, else the record `.md`; `fha find <c-id>` prints `source: <path>:<line>`), followed by the `[[s-id]]` token in parentheses. Path first, because that is what he clicks; the token is for search. Example: "`documents/census/1880-census-hartley.jpg`, page 2, line 31 (`[[s-fa1234567b]]`)".
   - the **source, date, and place** as written,
   - the **Mills fields** in plain terms when they matter ("this is *secondary* evidence, worked out from the age column rather than a birth record"), so a shaky inference reads as shaky.
   - for a **claim built on absence** (`evidence: negative`, or `negated: true`, such as "no marriage found"), what the searches behind it covered before he decides: the research log entries it rests on, their collections and years, and whether that record would have been made and kept for that place and time. One empty index search is not enough. If the coverage is not shown, offer to park it with a question about what would settle it.

   When he asks whether another record already backs a drafted fact, run `fha xref --around <c-id> --include-suggested`, which also compares facts nobody has reviewed yet. A pair marked "not settled" is a lead to tell him about, never a confirmation: record no link from it until he has decided on every fact in it that is marked "not yet reviewed".

   While you're reading a claim's `value:` aloud, also check whether the draft (yours or a hand-typed one) wandered into the archive's own bookkeeping instead of the family's story: which transcription pass produced a reading, who verified something and when, a first-person note about the research process (AGENTS.md §"Speculation and storytelling" → "Keep the archive's own paperwork out of the family's story"). That content belongs in `notes:`, not `value:`. An **edit** (below) moves it there before you accept, so it never lands on the Timeline a family member reads.

   **A claim whose evidence is a photo or scan that is not a source yet** (its `notes:` name a photos-root path, `fha lint` W137 lists it, or it says "a photograph shown in the interview"): before he accepts it, offer to make the photo a source with `fha process <path> --type photo` (add `--variants one` for a front and its back), so the claim can be drafted on that photo's own record and this one linked to it with `fha confirm xref <c-a> <c-b> --as corroborates` (SPEC §8.4). His no is fine; the claim stays reviewable.

   Then ask for his decision: **accept / dispute / edit / reject / park**, plus any claim he wants to *add* by hand that the draft missed.

4. **Write each decision with `fha claim` (preview, then apply).** Run every preview yourself. He has just told you the decision, so show him the preview only when it says something he has not heard: a corrected value or date, a claim held back, a person or a tie it would change (_STANDARD.md §8).
   - **A grouped same-status decision** ("accept 1–4", "reject all three of those") is written with the batch form, one preview for the whole group, then one apply:
     ```
     fha claim c-a c-b c-c --status accepted --dry-run
     fha claim c-a c-b c-c --status accepted
     ```
     (This stamps `reviewed:` on each. Every review status batches the same way, so batch-reject and batch-park are as legitimate as batch-accept.) The tool validates every id before writing anything, so a mistyped id refuses the whole batch cleanly.
     **A batch accept may hold a claim back.** A birth, death, burial or marriage claim that an open question already says may belong to a different person of the same name (its `refs:` name the person and the claim or its record) is left out of a batch accept, and `fha claim` prints a warning naming the question and the single-claim command that would accept it anyway. The rest of the batch is written. His yes to the batch is not a yes to that claim: never run the printed command on it. Show him the question and the claim, and ask again. Run the single accept below only if he then says yes to that claim by itself.
   - **A single accept:**
     ```
     fha claim <c-id> --status accepted --dry-run
     fha claim <c-id> --status accepted
     ```
   - **Edit then accept**: correct a value, a date or who is on it in his words, translating to stored form yourself ("he says it was really June 1923" → `--date 1923-06`; `--persons` for who is on it, `--role` for who is who). A field edit is **always an individual `fha claim <c-id> …` call**. The tool refuses field flags on a batch by design, because a correction states a new fact about one particular claim. **Preview first**, so an edited value or date never lands stamped `reviewed:` before the human has seen exactly what will be written:
     ```
     fha claim <c-id> --status accepted --value "…" --date 1923-06 --dry-run
     fha claim <c-id> --status accepted --value "…" --date 1923-06
     ```
     **Removing a field** ("there was no place on that record", "drop that note") is `--clear FIELD`, repeatable, for the optional fields only: `place`, `place_text`, `date`, `information`, `evidence`, `anchor`, `notes`. Never pass an empty value (`--place-text ""`) to mean "remove"; the tool refuses it and points at `--clear`. `value`, `type`, `persons`, `status` and `confidence` are required on every claim and cannot be cleared; correct them with their own flag. Preview first, as always:
     ```
     fha claim <c-id> --clear place_text --dry-run
     fha claim <c-id> --clear place_text
     ```
   - **Dispute** (keep it, mark it contested): `--status disputed`, with the same `--dry-run` first, then apply.
   - **Reject** (wrong, but the trail is kept; never delete): `--status rejected`, preview, then apply.
   - **Park** (looked at, not settled yet): the claim stays `suggested` and gets today's `reviewed:` date, which reads "checked, still open" (SPEC §8.1). Preview first too:
     ```
     fha claim <c-id> --status suggested --dry-run
     fha claim <c-id> --status suggested
     ```
     If `fha claim` refuses `--status suggested` (tools older than SPEC 2.1), leave the claim exactly as it is and record the look with `fha source note <s-id> --text "reviewed <c-id> <date>: still open, <why>"`. Never use another status to stand in for it. When he parks a claim, **offer to record what would settle it, and never write it unasked**: "Want me to jot down what would settle this, so it comes back up when that record shows up?" On his yes, read [`parking.md`](parking.md) for the question entry it becomes. No is a fine outcome too, and nothing is written.
   - **A manual addition** he dictates is drafted into the source's `## Claims` as a new `status: suggested` claim. Use `fha claim new --source <s-id> --type … --value "…" --status suggested` with `--persons`, or `--role PART:p-…` when it names several people, plus the Mills `--information`/`--evidence` and an `--anchor` to where in the source it comes from. Then review it like the rest; it does **not** go straight to `accepted`.

5. **Close out, once for every source reviewed this session.** After each source, tell him, in plain words, every line `fha claim` printed about a person: an accepted `death` or `burial` marks the person who died as no longer living ("shared exports and the site may now include her"), and an accepted relationship, marriage or birth adds the tie to the records it connects. The accept did that work; do not ask again, and never run `set-living` or edit `relationships:` by hand for it.

   **When `fha claim` refuses an accept, or warns about a person or a tie, nothing more is written until he answers.** Read [`refusals.md`](refusals.md). `--confirm-deceased` for someone marked living, `--keep-living`, putting a flag back to unknown and removing a tie each need his own yes to that very thing.

   Each `fha claim` write brings the index up to date itself and says so ("The search index is up to date with this change."). Reindex only when a write said otherwise: after "the index catches up when you run `fha index --changed`" (another fha command was busy), run `fha index --changed`; after a "run `fha index`" reminder (no index yet, or `fha places candidates --register`), run `fha index`. If you or he edited a record by hand this session (a story or an AI pass typed into it counts), run `fha index --changed`.

   Then, once, name every source reviewed today:
   ```
   fha xref --around <s-id> <s-id> …   # what these records agree with or contradict, contradictions first
   ```
   For a family tree's source, name the people reviewed (their p-ids) instead of the source. Never run plain `fha xref` here: it lists the whole archive. "No candidate pairs found" means there is nothing to link; a line counting suggested claims left out is not something to fix. If it proposes a link, present it plainly ("This now agrees with the 1871 marriage notice. Want to record that they back each other up?") and act on his pick. When it lists a pair as `may disagree`, the dates agree but the words can't say whether the two places are one ("Breton County" beside "Fairview, Kansas"): show him both places and ask whether both can be right, such as a town and the county it is in. If yes, record `--as corroborates`; if no, `--as contradicts`; when he isn't sure, leave it. For every pair he leaves unlinked, write down that he looked, so that no later session asks him again: `fha source note <s-id> --text "Compared <c-a> with <c-b> on <date>: left open."`

   Before offering `corroborates`, check the two sources are independent. An index and the record it indexes, two online trees, or two copies of one census page agree because one came from the other. Say so ("these two agree because one copied the other, so they count as one") and, for one record saved twice, offer `fha source merge <keep> <other> --dry-run` instead of a corroboration link. Two copies each held on its own (a county's and a state's of one certificate) stay two sources: offer `copy_of: <the other s-id>` in one's frontmatter (SPEC A.6). This check is for `corroborates` only: a copy that disagrees with its record is still a contradiction worth linking.
   ```
   fha confirm xref <c-a> <c-b> --as corroborates --dry-run   # preview first (writes both sources)
   fha confirm xref <c-a> <c-b> --as corroborates             # or: --as contradicts
   ```
   A `--as contradicts` confirm automatically spawns the open question that keeps lint **E009** satisfied ("a `contradicts:` link with no open question"), so you don't hand-write that question. When he wants help deciding which of the two is right, hand off to `weigh-evidence`. `fha confirm xref` brings the index up to date with both sources itself, under the same rule as `fha claim` above.

6. **Refresh the touched people's views quietly, once, without asking.** The session changed what the generated views show: an accepted claim leaves the timeline's "unreviewed" tail and joins the draft-queue's writing backlog. Name **every** person in a claim decided this session, curated or still a stub, in one run:
   ```
   fha views refresh --around <p-id> <p-id> …
   ```
   For each of them, and their close family, it writes what a full refresh would: a curated person's timeline and draft-queue (a stub has none, SPEC §16), and everyone's own `## Sources` section and Born/Died/Married/Parents/Children lines (a stub's too, so its sources list is current the moment it later graduates). Keep the default one step: a timeline shows the births, marriages and deaths of parents, spouses, children, brothers and sisters, so an accepted birth for one sister changes her brother's timeline too. A view whose content did not change is left as it is, date included, so the wider reach makes no git noise. One run checks the index once, which on a large archive saves most of the time. Never a plain `fha views refresh` (no `--around`) here: it regenerates *every* person's views. (A successful view write exits `0` and prints a "run `fha index` when convenient" nudge; that is advice, not a warning.) If a `relationship` claim was accepted, also run `fha views brackets` (report mode) and relay anything it flags in plain words. Applying `--fix` renames folders and moves person files, so that stays the human's explicit call.

7. **Finish with the done-gate, once, and report it plainly.**
   ```
   fha lint --changed     # plain `fha lint` in an archive without Git
   ```
   Translate the result: "All good. Three facts accepted, the census agrees with the marriage notice, and nothing is left flagged." If lint flags something, name the fix in plain words (_STANDARD.md §4) instead of pasting the code.

   Run it before anything is committed. When one of the sources reviewed is already committed, run plain `fha lint` instead, because `--changed` no longer sees that source. `--changed` reports on the files changed since the last commit and the records they link to (plus anything wrong with the scans and photos on disk, and everything when `fha.yaml` or `places/places.yaml` changed), which keeps a long-standing backlog of warnings elsewhere out of the answer. Plain `fha lint` also stays the check before anything is shared or published and after `fha update-tools`.

8. **At most one offer, then stop.** It comes last, once for the whole session, and never repeats a question from the list `process-source` asked (its step 8), whatever he answered there. Once the facts are settled, one more thing may be worth doing:
   - several facts accepted today are about one day (a wedding, a funeral, a reunion), which could have one record;
   - someone decided on today has no page of his own and is in the direct line, or now has five accepted facts;
   - a place in today's facts is not linked and 10 or more facts name it (`fha places candidates`).

   When one of these is true, read [`offers.md`](offers.md), make the **one** most useful offer, and write only on his explicit yes. The rest are not lost and need no mention, because `fha report` lists people, days and places like these. Never guess whose event it is, and never say a place "isn't on the list" without looking it up.

## When he says a fact is wrong

"Margaret's birth date is wrong, it should be 1849." Put every record about that fact in front of him first, then ask one question: how does he know?

```
fha compare <p-id> --fact birth
```

- **The record says 1849 and the draft or the accepted fact misread it.** Look at the picture with him, then correct that one claim with the "edit then accept" call in step 4. The `--status accepted` in the same call is what gives the correction today's review date; `--value` or `--date` alone would leave his old date on words he has not seen.
- **Another record says 1849.** Never rewrite a claim to say what its record does not say. Accept the better record's claim, and mark the other `disputed` or leave it standing beside it, as he decides. If he is not sure which is right, go to `weigh-evidence`.
- **He knows it himself, or someone told him.** That is evidence too, and it has no record yet. Offer to save it as a source of its own through `process-source` ("your own recollection, written down today"), and draft the claim there.

Afterwards close out as in steps 5 to 8, and tell him if his written biography still gives the old date: `fha find --text "1848"` shows where (it reads every text, which takes minutes in a large archive), and his own prose changes only on his yes.

## Guardrails

- **Never** `--status accepted` without an explicit human decision recorded in the session. If he didn't say yes to *this* claim, it stays `suggested`. A batched reply counts exactly as far as its numbers reach: "accept 1–4" decides claims 1 through 4 and nothing else.
- Every accepted claim carries `reviewed:`. That is `fha claim`'s job; never hand-edit a status in the file.
- Every claim presented, in any style, carries its source link (the anchored file path, then the `[[s-id]]` token).
- **Rejected is not deleted.** Prefer `--status rejected`/`superseded` and keep the claim; the research trail matters (AGENTS.md §"Don'ts").
- A contradiction always ends with an open question (E009-clean). Let `fha confirm xref … --as contradicts` spawn it.
- Two sources that copy one record never corroborate each other, and a claim built on absence is shown with the coverage of the searches behind it.
- The park offer and the one closing offer are **offers**: they write (a `## Q:` entry, `fha person promote`, `fha event add`/`new`, `fha confirm event`, `fha confirm place`) only on the human's explicit yes. No yes, no write: silence or a hedge is not a yes.
- One offer ends a review, never two, and it is not repeated once declined.
- An event's `subjects:` comes only from his answer to "whose event is it?"; never fill it in from the claims' roles or your own reading.
- A place offer names one place, looked up first (`fha find --json … --kind place`), so an already-registered town is offered as a link and never registered a second time. A name he declined is never linked: never run `fha places link --apply` while a name he declined is on its list.
- A yes to an offer **reopens the close-out**, since it writes after the done-gate: `fha lint --changed` again (plain `fha lint` without Git), with `fha places lint` before it for a place. Read that one for what the write *added*; an older finding elsewhere is not this session's to chase.
- Record no separate `ai_passes:` entry here *unless* you drafted a new claim in this session (a manual addition you formatted). Plain acceptance of existing drafts is the human's pass, not the AI's.
- Any record ID you write into prose (a note, a spawned question, a story) is `[[ ]]`-wrapped, `[[id|Name]]` preferred; bare IDs belong only inside claims-block YAML fields and tool arguments (_STANDARD.md §11).
- Prose written into a note, a spawned question or a story keeps each paragraph on one line, with a blank line between paragraphs: never hard-wrapped at a column and never one sentence per line (_STANDARD.md §4).
