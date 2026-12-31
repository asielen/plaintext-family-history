# The one offer at the end of a review

Read this when the review is settled and today's claims point at a person with no page yet, a day worth one record, or a place many facts name.

**Make one offer, the most useful one, and no second.** When more than one fits, take them in this order: the wedding, funeral or reunion he has just been reading about, because he has the day in his head now; then a page for a person; then a place. Say nothing about the others: `fha report` lists people, days and places like these ("Promotion candidates", "Event candidates" and its place list), and they keep. Leave out anything `process-source` already asked in its list of questions (its step 8), whatever he answered. He says no, or nothing: write nothing and do not offer again this session. The one offer waits for his explicit yes, and a hedge is not a yes.

## One record for a wedding, a funeral or a reunion

Several of the claims he just accepted are about one happening: a wedding day (the license, the ceremony, the witnesses), a funeral, a reunion. An event record (SPEC §15a) gathers them into one file with the story told once, and the timeline then shows the day as one line. First check whether the happening already has one, and whether the report already offers it:
```
fha find --json "wedding" --kind event     # an existing event: by kind, or by a surname
fha report                                 # section 6c, "Event candidates", prints a ready line per candidate
```
- **The event exists** → "These go with the Hartley-Cole wedding record. Shall I add them?" On his yes: `fha event add <e-id> --claim c-a --claim c-b --dry-run`, then without `--dry-run`. The tool adds each claim's people and source with it, and refuses a claim already on another event, naming it (a claim belongs to one event only).
- **The report lists it as a candidate** (by its day, `YYYY-MM-DD`, or by one claim) → offer once: "Three of these records are about one day, 15 February 1871. Want to make it one record of the wedding?" Then **ask whose event it is**: "Is it Thomas and Margaret's wedding, or a day that belongs to everyone there, like a reunion?" and what to call it. Write his answer as `--subjects` (people's codes, or `none` only when he says it belongs to everyone; a wedding, funeral, baptism, birthday, graduation or anniversary always belongs to someone, and the tool refuses `none` on those):
  ```
  fha confirm event 1871-02-15 --title "Hartley-Cole wedding" --kind wedding --subjects p-de957bcda1,p-cd795c61e0 --dry-run
  fha confirm event 1871-02-15 --title "Hartley-Cole wedding" --kind wedding --subjects p-de957bcda1,p-cd795c61e0
  ```
  If he says it was not one event, `fha confirm event <key> --dismiss --dry-run`, then apply, and the report stops offering it.
- **Neither**, but the claims clearly fit one happening → the same offer and the same question, written with `fha event new --title … --kind … --subjects … --claim c-a --claim c-b --dry-run`, then without `--dry-run`.

**Never guess `subjects:`.** Whose event it is decides whether a shared site may show it at all (SPEC §21a), so it comes from his answer and nothing else. This write lands after the done-gate, so a yes reopens the close-out: `fha lint --changed` again, or plain `fha lint` without Git (it checks the event's date and place against its claims). An event holds no fact of its own, so a "no" loses nothing: the claims stay as they are.

## A page for someone who has earned one

For anyone decided on this session who has earned a real page: is any such person a **direct-line stub** (`fha views brackets`, which only reports, names them), or holding accepted claims at or over the promotion threshold (`fha.yaml`'s `promotion:` → `claims_threshold`, default 5 when the key is absent; read the file directly)? If so, word the offer for which kind of person this is. For a **direct-line** stub: "Frank S. Bradford has 9 accepted facts and no full page of his own yet. Want me to give him one and draft a short biography?" Only on his explicit yes, run `fha person promote <p-id>` and hand off to `write-biography`. For a **non-direct** person crossing the threshold, offer the connections form instead: "Frank keeps turning up: 5 accepted facts, though he's not in your direct line. Want me to give him a page with the family's other connections and draft a short biography?" Only on his explicit yes, run `fha person promote <p-id> --into connections/` (SPEC §12.3, no numbering) before the same `write-biography` hand-off.

## A place many facts name

The list reads the index the writes in step 5 kept up to date, and it counts exactly the statuses this pass just moved: the detector groups `accepted` claims only, so what he accepted a moment ago is in the list and anything still `suggested` is not.
```
fha places candidates   # ranked unlinked place-text clusters (default threshold 3), sorted largest first
```
Offer a place only for a cluster **this pass moved** (its printed `claim_ids` list holds a claim decided on in this session), at **10 or more claims**, and of those only the **largest**. A session remembers nothing (`_STANDARD.md` §7), so an offer about the archive's largest cluster would come back every time. The others belong to report §6b and `place-research`.

Skip a cluster he already declined: a closed question in `notes/questions.md` asks whether that name is a place. Before offering, look up that cluster's **town name**. The offer is about to tell him the place isn't on the archive's list of places, so check that it isn't. Unlinked does not mean unregistered: the claims carry no `place:`, which says nothing about what `places.yaml` holds.
```
fha find --json "San Diego" --kind place   # the town alone: --kind place matches name:/alt_names:
                                           # and never hierarchy:, so the cluster's full wording
                                           # returns [] even for a town already registered
```
Search the cluster's own town and its obvious variant (drop a "City"/"Township" suffix, expand an abbreviation). A cluster prints under whichever wording is commonest, which may not be the one you searched first. `--kind place` reads the registry tables whole, so `[]` here is a real answer. If the archive holds sources with no searchable text, this command also prints the D14 coverage caveat on stderr; that caveat is about *text* search across the archive and says nothing about the registry or this result, so don't let it turn a clean `[]` into a hedge. Then make **one** offer, naming that one cluster only, and say which case it is:
- **No hit** → "'San Diego, California' appears in 22 facts, and it isn't on the archive's list of places yet. Want me to add it, so those facts point to one place?"
- **One hit whose `detail` (that place's `hierarchy:`) is the same town** → "'San Diego, California' turns up in 22 facts that aren't tied to the San Diego already on the archive's list of places. Want me to tie them to it?"
- **Several hits, or one whose hierarchy is a different county or state** → put the candidates to him and let him pick, exactly as for an ambiguous person name. A bare town name is not an identification.

**Only on his explicit yes**, write it the way `place-research` does (never hand-write `places.yaml`): merge into the place that is already there, else mint one, with the settlement as `--name` and its whole modern location, up to the country, as `--hierarchy` (when the county or country is not known, run `fha places geocode --place <l-id>` afterwards). When the preview stops because the archive already writes the county another way, read him both spellings and run the command he picks. A second `l-id` for one town is the duplicate `fha places lint` reports as **PL002**.
```
fha confirm place <c-id> <c-id> … --into <l-id> --dry-run                # already registered: merge
fha confirm place <c-id> <c-id> … --name "…" --hierarchy "…" --dry-run   # new place
fha confirm place <c-id> <c-id> … --name "…" --hierarchy "…"
```
(The cluster's own `claim_ids` list, printed by `fha places candidates`, is the id list to pass. Show him the `--dry-run` before applying, because those claims reach past this session's source into every record holding one. A **minted** place gets a fresh random `l-…` on each run, so the real id is the one the **apply** run printed, never the dry-run's; a `--into` merge mints nothing and keeps the id you passed.) This write lands *after* the review's check, so a yes here reopens the close-out. `fha confirm place` brings the index up to date itself, so run `fha index` only if the write says to:
```
fha places lint          # registry hygiene: orphan l-ids, duplicate names, dangling within: links
fha lint --changed       # the done-gate again, now covering the last write (plain `fha lint` without Git)
```
(Left alone on purpose: a relinked claim's place shows as a clickable `[[l-…]]` in an affected person's timeline only after that person's next `fha views timeline <p-id>`.)

**If he asks to settle all of them**, not just this one, two commands do it in one reviewed step each, and the close-out reopens the same way afterwards (`--register` asks for `fha index` when it finishes; run that first). `fha places link` lists every claim whose place text already fits a registered place (its first part names the place and the rest is in its hierarchy); on his yes, `fha places link --apply` writes them. But never run `fha places link --apply` while a name he declined is on its list (a closed question in `notes/questions.md` says so): link the others with `fha confirm place <c-id> --into <l-id>`. `fha places candidates --register --dry-run` lists a new place for every cluster with none; on his yes to that list, `echo y | fha places candidates --register` writes it (it asks one `[y/N]`).
