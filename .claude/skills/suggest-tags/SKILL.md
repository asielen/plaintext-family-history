---
name: suggest-tags
description: >
  Run when the human says "suggest tags for Thomas" / "what labels fit this person?" / "tag the veterans".
  Reads one person's accepted claims and proposes `tags:` for the person file's front matter (a trade, a
  war, a lodge, an office, a long life), each with the record that supports it, preferring tags the archive
  already uses over a new spelling. Each tag links, on the site, to everyone who carries it. Writes the
  `tags:` line only on his yes; a tag is his label, never a fact, and never a research status.
---

# suggest-tags

The family site shows a person's `tags:` under their name, and each tag opens a page listing everyone who carries it (SPEC §9; TOOLING §12, "Person, head of the page"). That page is only as good as the spellings behind it: "Civil War veteran" on one person and "Civil War Vet" on another make two pages. This skill reads a person's accepted claims, proposes the labels they support, and keeps the spelling the archive already uses. See [`../_STANDARD.md`](../_STANDARD.md).

## When this runs

"Suggest tags for Thomas", "what would you label Caleb?", "tag everyone who served in the war." Always asked for, one person at a time (several people are the same steps in a row, one confirmation each). It never runs on its own.

## The contract for this skill (state it before you start)

- **Facts only from `accepted` claims.** A `suggested` claim is not yet a fact, so no tag rests on one. If the record is thin because claims wait for review, say so and offer `review-claims` first.
- **A tag is a label, not a fact.** It groups people on the site (a trade, a war, a lodge, an office held, a long life). It states nothing a claim does not already say, and every tag you propose names the accepted record behind it.
- **Never a research status.** "brick-wall", "todo", "needs-review", "priority" and the like belong under `## Research Notes`; the site leaves them off the family site. Do not propose one.
- **Prefer a tag already in use.** Match the archive's spelling, case and wording before inventing a new one.
- **Never overwrite his tags.** Add to the list; leave every tag he wrote exactly as it is. Removing one is his edit.
- **Privacy.** A living, unknown or restricted person gets no suggestions: their page stays private, and a label such as a health condition or a military record is the kind of detail that stays home (SPEC §19). Say so in one plain line and stop.
- **Only on his yes.** Show the proposal and the exact new `tags:` line; write nothing before he agrees.

## Flow

1. **Read the person's accepted facts.**
   ```
   fha find <p-id>                   # the record, its claims by type and status, its tier
   fha views timeline <p-id>         # the life in date order, with ages
   fha views draft-queue <p-id>      # accepted claims by source, for the roles the profile has not told yet
   ```
   If the person is a stub or the claims are not accepted yet, say so and stop. The kinds of fact that earn a tag come from claim types the archive has (SPEC §8.2): `occupation` (a trade or profession), `military` (a war, a branch, a rank), `education` (a school), a `relationship` of nature `member-of` (a lodge, church, club, union), an `occupation`, `event` or `note` claim that names an office held or an election won (there is no claim type of its own for an office), and the person's own years. Read the claim's words, not just its type.
2. **Find what the archive already calls it.** One command lists this person's tags and every tag the archive already uses, with how many people carry each:
   ```
   fha person tag <p-id> --list
   ```
   Spellings that differ only in capitals, hyphens or spacing ("Civil War veteran", "civil-war-veteran") are one tag, and the list shows the spelling most people carry (the site gives them one page). Use that spelling for a match. Propose a new spelling only when nothing in use fits, and write it the way the existing tags read: short, sentence case, a noun phrase ("Railroad worker", "Elected official", "Freemason").
3. **Propose, each with its record.** For each tag, one line in the conversation: the tag, whether it is **already in use** (by how many people) or **new**, and the accepted fact behind it with its source named in words ("the 1880 census lists him as a bookkeeper for the Plains Junction Railroad", "the 1882 lodge roster lists him as a member"). Examples of what a record can support:
   - an `occupation` claim, a trade tag: "Railroad worker", "Farmer", "Teacher";
   - a `military` claim, a service tag by war or branch: "Civil War veteran", "World War II veteran";
   - a `member-of` claim, a membership tag: "Freemason", "Odd Fellow";
   - an accepted claim naming an office held, an office tag: "Elected official", "Postmaster";
   - **Centenarian**, from birth and death records that accepted claims date to the day or the year and that put the age at 100 or more. The timeline says "aged 100" when the dates allow it. A birth or death only estimated in the front matter, or dates too loose to prove it ("aged 100 or 101"), earn no tag.
   - Propose at most six, the ones that say the most. The site shows six and puts the rest behind "+N".
   Leave out anything a single weak record hints at (`confidence: low`), and anything already in his `tags:`.
4. **Show what will be written.** Read his current tags from `fha person tag <p-id> --list` and show the list as it will read, his tags first and yours after, and name which are new to the archive: `Railroad worker, Freemason, Civil War veteran`. The command handles the quoting (a comma, a colon or a `#` in a tag), the list's shape and where the line sits in the record, so you never type the YAML yourself. `--dry-run` shows the exact line change and writes nothing.
5. **Write only on his yes.** Run one command with every approved tag:
   ```
   fha person tag <p-id> --add "Civil War veteran" --add "Freemason"
   ```
   It keeps his tags as written and in order, adds yours at the end, writes the one `tags:` line and nothing else in the record, and brings the index up to date. If it says a new tag is close to one the archive already uses, read that line to him and offer the swap it prints. It refuses a research-status word. Its last lines give the command that undoes the change. Removing a tag is his edit: run `--remove "Tag"` only when he asks.
6. **Check.**
   ```
   fha lint
   fha person tag <p-id> --list
   ```
   Confirm no new warning and that the tags read back exactly as he approved. The family site picks the new tags up the next time it is built (`fha site`); say so in one line.
7. **Close with one next step**, in plain words: another person who carries the same record, or "Want me to look at Caleb next?"

## Guardrails

- No tag from a `suggested` claim, an estimate in the front matter, or memory.
- No research-status tag; none for a living, unknown or restricted person.
- Existing spelling over a new one; his tags stay as written, in their order.
- Nothing is written before he says yes, and only the `tags:` line changes, through `fha person tag`: a skill never edits the line by hand.
- A skill records no AI pass for this: a tag is his label and the proposal names its record in the conversation, so there is no source to log it on.
- Prose and spoken lines follow _STANDARD.md §4: plain words, no dashes, no slogans, present tense.

## Done when

- On `example-archive`, suggesting tags for Thomas Hartley proposes only labels each backed by an accepted record named in words, shows "Railroad worker" and "Freemason" as already in use (and his own, so not proposed again), and writes nothing before his yes.
- After a yes, written with `fha person tag`, only the person file's `tags:` line differs, his earlier tags are unchanged and in order, and `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9).
- A living person gets no suggestions, and a research-status word is never proposed as a tag.
