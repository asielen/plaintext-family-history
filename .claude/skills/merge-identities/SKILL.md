---
name: merge-identities
description: >
  "Are these the same person?", "merge these two", "this record looks like two people", "is all of this really Thomas?", "these people aren't our family, take them out". Lays out the evidence on who is who. Merges, splits or sets people aside only on his yes.
---

# merge-identities

Genealogy keeps asking "are these two records the same human?" or "is this one record actually two people?" The answer needs judgment over the person's neighborhood (shared sources, overlapping vitals, co-occurrence, existing relationship paths), and the stakes are high: a bad merge corrupts the graph, and a bad split scatters a person across two records. So this is a **frontier-tier** skill, and it **always** ends at a human confirmation. The skill lays out the evidence and proposes; it never merges on its own. See [`../_STANDARD.md`](../_STANDARD.md).

## When this runs

"Are these the same person?", "this looks like two people", "the report flagged a possible duplicate" (a pair from `fha report` section 4b, possible duplicate people), "did Thomas Hartley and Thos. Hartley get entered twice?", "these people aren't our family" (step 4c).

"Is all of this really Thomas?", or "I think two Mary Coles got mixed together", is one person's records, checked one by one: read [`same-name.md`](same-name.md) first. It reports, and what he confirms comes back here. `process-source` and `review-claims` use its step 2 before a death, burial or marriage is attached to anyone.

Two *source* records that are one piece of evidence (an index entry and the document it indexes, one record saved from two sites) are not this skill. They merge with `fha source merge <keep> <other>`: run it with `--dry-run`, show the human what moves, and run it for real only on his yes. It refuses when the two sources' accepted claims are about different people, unless they are two pages of one volume of one book: then add `--same-book`, which labels each page picture and claim with its page (`--keeper-page` and `--page` give a page the record does not say). Different volumes and editions stay separate sources.

## The contract for this skill (state it before you start)

- **Human-confirmed only.** No `merged_into` is ever written without an explicit human decision, naming the specific survivor and the specific merge, stated *this session*. The skill lays out evidence, proposes, and stops until the human confirms.
- **Evidence before any proposal.** Never propose a merge or split before showing the neighborhood evidence for **and against**. The human sees the case before he decides.
- **The mechanical write belongs to the tool.** A confirmed merge is enacted by `fha confirm merge`, with a dry-run preview first, and a confirmed split by `fha person split`, with its plan first. Never hand-edit the records. The skill supplies the judgment and the human's reason, the tool performs SPEC §9 exactly, and the skill invents nothing.
- **Merged persons are never referenced anew.** After a merge, lint must show no new **W107** (a claim or a prose link still naming a merged p-id; it counts for the survivor, but it is cleanup left undone).

## Flow

1. **Pull both persons' neighborhoods.**
   ```
   fha compare <p-a> <p-b>            # the two side by side: what cannot both be true, what agrees, what only one has
   fha find --related <p-a>          # A's world: sources, vitals, co-occurring people, places, edges
   fha find --related <p-b>          # B's world
   fha cooccur                        # shared-source signal (do they keep appearing together?)
   fha relate <p-a> <p-b>             # is there already a blood, marriage or social tie between them?
   fha find --sounds-like "<surname>"  # a third record, spelled differently, that belongs in the comparison?
   fha report --section possible-duplicates  # why the report flagged them, when it did
   fha lint                           # dates that cannot all be true (W163 to W170); once a session, before the first pair
   ```
   **Check that joining them would not make an impossible person, and stop if it would.** Put each record's birth, death and marriages beside the other's and beside the births of each one's children: one dying before the other married, had a child, or turns up in a later record means two people (a widower's two wives of one name look exactly like this). `fha report` already keeps such pairs off its list and counts them as "cannot be one person", and `fha lint` names any such date already on either record. If the report or lint says merging would make an impossible person, or the dates side by side show it, say so and do not propose the merge.
   Start with `fha compare <p-a> <p-b>`: it sets the two side by side, what cannot both be true of one person first, then what agrees, then what only one of them has, and says when there is too little to tell. Open the two records only for what it does not show (notes, stories, `named_as:`). A name that only sounds alike is a reason to look, never evidence for the merge.

2. **Lay out the evidence for and against, plainly.** Give the human a two-column read he can judge:
   - **For same-person:** at least two independent facts beyond the name that agree (the same birth year and place, the same parents, spouse or children, shared sources naming both, the same associates), and no relationship path that would make them distinct (you don't merge a father into his son). A matching name alone never makes the case. Count each fact by where it came from: an index and the record it indexes, or two online trees, agree because one copied the other, and that is one fact.
   - **How each record ties to them:** a source's `named_as:` entry (SPEC §14) gives the name as the record prints it and what tied it to this person. List the records whose tie has no `full-name` (initials, a surname only), since those are the ties most likely to be wrong; a merge resting on them alone needs the other facts.
   - **Against:** conflicting vitals (two different death dates), sources that place them in different places at the same time, an existing relationship edge between them. When the case turns on two records that disagree about one fact, `weigh-evidence` lays them side by side.
   - **What blocks a merge:** an impossibility that joining the two records would create in one life, until someone explains it. A child born after the mother's death, or more than about nine months after the father's; a parent younger than about 12 at a child's birth; a record of the person alive dated after their own burial; one person in two places on the same census day. Say what it is plainly and do not propose the merge. A softer oddity (census ages a few years apart, a household member who appears once and is gone) is something to weigh, never a block.
   - **Not evidence against:** a different name (married name, later spelling, nickname, a translated or anglicized form, a clerk's misspelling), and a will, probate or burial-permit date that differs from the death date. Both are normal in one life; compare the other facts instead.
   - **For a split (one record, two people):** claims that don't fit one life (two incompatible birth years, two occupations one person couldn't hold, sources that clearly describe different individuals), each with its date, place and record. Which claims belong to which person is his to say (step 4b).

3. **Propose, then wait.** State your read as a recommendation with its confidence ("These look like the same person: the same 1840 birth in New York, both in the 1880 Fairview household, and nothing in the records separating them. I'd fold the newer short record into Thomas's full page. Shall I?"), and **wait for explicit confirmation.** Do nothing to the records until he says yes to a specific decision. If he's unsure, leave both records as they are; not merging is always safe.

   When the case rests on a few agreeing facts, also name the one record most likely to show they are two people, so he can check it before he says yes.

3b. **On a confirmed NOT THE SAME PERSON, remember it.** When he says they are two people, run `fha confirm dismiss <p-a> <p-b> --not-same-person --dry-run`, show him what it will record, and run it live on his yes. Tell him the report will not list the pair again, and that `fha confirm undismiss <p-a> <p-b> --not-same-person` takes it back if he changes his mind.

4a. **On a confirmed MERGE, enact it with the verb (SPEC §9).** The **survivor** is the one that keeps the canonical home (prefer the curated record over a stub; the lower-numbered couple folder when both are placed). Then run the deterministic write. Never hand-edit the records:
   ```
   fha confirm merge <p-old> --into <p-survivor> --reason "<the human's stated reason>" --dry-run
   ```
   Walk the preview with the human (it shows every file edit as a diff plus the pending rename). When it matches the confirmed decision, run it live:
   ```
   fha confirm merge <p-old> --into <p-survivor> --reason "<the human's stated reason>"
   ```
   The verb performs the full SPEC §9 write in one pass:
   - the tombstone fields (`status: merged`, `merged_into:`, `merge_reason:`, `merged_date:`), and `merge_moved:`, the note of every claim, list and line the merge changed. If he later finds the merge was wrong, the merge comes apart from that note ("When a merge proves wrong", below);
   - the `MERGED-INTO-p-survivor__` rename (the file **persists forever** and is never deleted);
   - the folds: names by kind (a birth or married name fills the survivor's empty field, and goes into `name_variants` when the survivor already has a different one; the preview says which, so walk those lines with him), other names, name variants (restricted mapping forms preserved), external IDs, and `relationships:` entries, deduped, with the tombstone's frontmatter stripped of what folded and its `aliases:` reduced to the bare p-id;
   - the relinks: every claim naming `p-old` *whatever its status* (W107 lists claims of every status), other profiles' `relationships:` edges (stale ones trip W115), source `people:` lists, and event records' `subjects:` and `people:` lists (a wedding the duplicate was on now names the survivor).

   Loose *prose* `[[p-old]]` mentions are left on purpose. They resolve *through* `merged_into` and appear on lint's W107 gradual-cleanup list, which is expected and not an error. When `fha.yaml` says `links: obsidian`, the merge itself points those links at the survivor's file and says how many it changed, so fewer are left. **Read the verb's warnings and judge each one; don't suppress them:**
   - a line saying *the survivor now has 2 pages there* means the two records point at different WikiTree/Ancestry profiles. Both are kept, the survivor's as the main page and the other under `external_duplicates:`. Tell him: he may want to merge the two on that site (`fha find --duplicate-pages` lists them), or make the other one the main page (`fha person set-external-id <p-id> SITE ID --replace`);
   - an *existing relationship edge between the two* is evidence they may be two different people. The tool warns and proceeds (the decision was the human's), but reopen the conversation if he didn't know about the edge;
   - a *W115 heads-up* means the survivor's opted-in `relationships:` block should take the relinked accepted kin claims. Show him `fha lint --fix-applied --dry-run`, and on his yes run `fha lint --fix-applied` to write those entries. **Never create a new claim on the merged p-id** (that is exactly what W107 reports).

   **When a merge proves wrong**, take it apart with the verb, on his yes this session. Name the old record, the one whose file starts with `MERGED-INTO-`:
   ```
   fha confirm unmerge <p-old> --dry-run
   ```
   Walk the preview with him: which facts and ties go back to whom. The preview also lists the facts and records about the survivor that were added since the merge, or that have no date to show they are older. Read them to him and ask whose each one is. Never choose for him; one he is not sure of stays with the survivor. For each one that is the other person's add `--give <c-id>:<p-old>` to the command, or `--give <s-id>:<p-old>` for a record with the facts in it that the preview lists (an older fact about the survivor stays, and is named), and show him the preview again. Then run it without `--dry-run`. A line he changed since the merge stays as he left it, and "Please check" shows it before the merge, as the merge wrote it and now. When it is in a fact, the whole fact stays with the survivor: ask whose it is, and give it the same way if it is the other person's. A family tie the tools wrote since from a fact that goes back goes with it, and the preview says so. An older note has no such list (`lines:`), and there the command may count roles that go back with the facts: ask whether he has given anybody a role (`roles:`) on this person's facts since the merge; if he may have, add `--list-parts` to the preview and look at those with him. Go through every "Please check" line with him: a name in a story that will lead to someone else, or to nobody, a family tie that rests on a fact going back and that he typed or changed himself (it gives the commands that move it), and with an older note a family tie, a link in a story or a list of people that goes back with nothing to show whose it is. A role or a tie he typed since is not in the list, so ask about those too, and move what belongs to the other person as in step 4b. Then run the `fha confirm dismiss … --not-same-person` it prints, also on his yes (step 3b). When it refuses, it has written nothing. Tell him why in plain words: a later merge has to come apart first (it names which), a line has changed and another merge was made the same day (it shows the lines and names that merge, and cannot say which came last, so ask him whether the change is his), a line in a fact or a list that named both people has changed or moved (it shows which), it cannot tell which of several lines that read the same the merge wrote, or whose a tie, a part in a fact or a link is, or a fact names somebody by a name that would lead to someone else or to nobody. For that last one, ask him which of the two he means, and do what the message says: write that person's ID in place of the name, or take the name out and write it again afterwards. Never edit the files in any other way, or the note, to get past a refusal. When the old record has no note, or a changed line cannot be put back, split the kept record with `--as` as in step 4b, with him naming the facts to move. That makes a new record for the other person: the old one stays marked as merged, and a fact put on it still counts for the survivor.

4b. **When one record holds two people, split it with the verb (SPEC §9).** A father and a son of one name are the usual case.
   - **Lay out why it looks like two.** `fha find <p-id>` and `fha compare <p-id>` (then `--fact birth`, `--fact death` and the like) show which records disagree (`--json` with `--fact` gives each fact's ID and record), and `fha find --related <p-id>` lists the family and places behind them.
   - **Look for the second person first**, with `fha brief --who "<name>"` and again with the surname alone, as `process-source` step 5 does. When they have a record already, use `--to <p-id>`. `--as "Name"` makes a new record, and the two may have the same name.
   - **He names what moves.** Never choose for him. You may suggest, and say it is a suggestion: "My suggestion is that the 1902 death record is the father's. Which ones are his?" A record that could be either stays where it is.
   - **Run the plan.** It changes nothing:
     ```
     fha person split <p-id> --to <p-id2> --sources <s-id>,<s-id> --reason "<why, in his words>" --photos
     fha person split <p-id> --as "Name" --claims <c-id>,<c-id> --reason "<why, in his words>" --photos
     ```
     `--sources` moves every fact about the first person in those records, `--claims` single facts, and the two can be given together. Exit code 1 means the plan has things for him to look at. When the command refuses, tell him why in plain words. An index older than the records takes `fha index --changed`, then the same command. A fact that names both of them cannot be moved this way: name the other facts of that record with `--claims`. If it is right as it stands (a father and son on one record), leave it; if one of the two does not belong on it, see "One fact at a time" below. `--confirm-deceased` goes on only when he says the death really is the second person's. When the plan says there is no photo list yet, run `fha photoindex` and the plan again now, before `--apply`: the same split cannot be planned again once it is made.
   - **Show him the plan in plain words.** First whatever it puts under LOOK FIRST (if the facts all came in with one merge, taking the merge apart may be better). Then any dates that cannot be one life ("as divided, the son would have died before the 1900 census that lists him"), then the two lives, what would move, and what stays for him. A date clash does not stop the split, and one record may simply have a wrong date. If he changes what moves, run the plan again.
   - **Apply only on his yes to that plan.** Run the same command, `--photos` and all, with `--apply` added. It writes all of the plan or none of it, records the two as different people, and notes the split and his reason on both records. Exit code 1 here means the split is done and something is left to look at.
   - **Read out what is left**, from what the command printed: lines he keeps at the top of a page (`**Born:**`, `**Parents:**` and the like), which are his and stay as written, so `fha lint` may name them until he changes them; story and note lines; the portrait, pages on other sites, estimates, summary and tags still on the first record; facts that point at each other and are now about two people; ties with no fact behind them; folder names that are out of date; a living mark to settle; a `restricted:` mark carried to the new record; dates that still do not fit. Run a command it prints only on his yes.
   - **Photos.** The split never changes a photo. With `--photos` it lists the ones marked with the first person that are likely the second one's, each with its commands. After the split, run those commands as printed, the `photoindex` line first, only for the photos he says show the second person and only on his yes, which also answers each command's `[y/N]`. Photos it lists without commands, and names on faces, stay as they are unless he says one is the second person.
   - **Say it can be taken back.** `fha undo` takes back the whole split. Anything run since is a change of its own and goes back first, newest first: the refresh in step 5, each photo command, any command from the list above. `fha undo --list` shows them.

   **One fact at a time**, when the split refuses a fact or one tie alone is wrong. Each needs his yes, previewed first:
   ```
   fha claim <c-id> --persons p-… --dry-run
   fha source set <s-id> --remove-person <p-wrong> --add-person <p-right> --dry-run
   fha person relate <p-wrong> --remove <p-id> --dry-run
   ```
   `--persons` names everyone who belongs on the claim. When the claim also says who is who, the command refuses and prints itself again with each person's part: go through those parts with him, then run that one. A claim he had already accepted takes `--status accepted` too, so it carries the date of this decision. `fha source set` says so when a claim still names the wrong one, and a record about both people keeps both. A family tie that was only a guess has no claim to move, so it comes off with `fha person relate` and goes on the right person with `--parent`, `--child`, `--sibling` or `--spouse`.

4c. **When a whole branch is wrong, not one person.** Sometimes the trouble is not two records of one person but a family that was never his: an online tree's parents tied to his by a link later disproved, with their children, spouses and records behind them. Don't merge or split them one by one. Show him `fha set-aside --group-of <p-id> --reason "<his reason>"`, a preview that lists every person, record and line it would move or change, and any tie to his tree that stops it. On his yes, run it again with `--apply`. Nothing is deleted: the branch goes into a dated folder under `set-aside/` with a MANIFEST.md, `fha set-aside --list` shows it, and `fha set-aside --undo <folder> --apply` puts it back (TOOLING §3g, SPEC §9 "Setting aside"). Never set aside without his explicit yes this session.

5. **Verify, once after the last merge or split of the session.**
   ```
   fha index --changed                         # only when something was edited by hand; the commands above keep the index current
   fha views refresh --around <p-id> <p-id> …  # every survivor of a merge, and both people of every split or merge taken apart
   fha lint --changed                          # plain `fha lint` in an archive without Git
   ```
   Name them all in the one refresh, those of the first merge of the session too: a merge moves a whole life onto the survivor, and the timeline and the list of sources show it only after a refresh. It works for a stub as well. Confirm **no new W107** beyond the expected gradual-cleanup list (no claim names the merged person directly, because the relink moved every one, and only the loose prose mentions remain), and **no new W115** (a `relationships:` entry stranded on the tombstone, or a folded kin edge missing from the survivor's block). Report plainly: "I merged the duplicate into Thomas's record. His file is the one home for him, the old file is kept and marked as merged, and nothing new points at the old ID."

## Guardrails

- **Human-confirmed only.** No `merged_into` (or split reassignment) without an explicit decision in the transcript.
- Evidence for **and against** is laid out before any proposal.
- A name match alone is never the case for a merge, and an unexplained impossibility always blocks one.
- Never record "not the same person" (`fha confirm dismiss --not-same-person`) without his explicit statement this session.
- The merge write belongs to `fha confirm merge` alone (SPEC §9 exactly: tombstone rename, four fields, folds, relinks), and taking one apart to `fha confirm unmerge`, always dry-run first. A split belongs to `fha person split`, plan first. The skill never hand-edits a merge or a split and invents no mechanics.
- Post-merge lint is clean of **new** W107/W115; merged files are renamed and kept, never deleted.
- Any record ID written into prose (a split note on a record, a reason narrated into `## Notes`) is `[[ ]]`-wrapped, `[[id|Name]]` preferred; bare IDs only in structured fields and tool arguments (_STANDARD.md §11).
- A split note or merge reason written into a record's `## Notes` keeps each paragraph on one line, with a blank line between paragraphs: never hard-wrapped at a column and never one sentence per line (_STANDARD.md §4).
