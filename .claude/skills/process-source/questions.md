# The short list of questions at the end of filing

Read this when the claims are drafted and something about the item is still open.

Ask only what applies, together, in one numbered list, one plain sentence each. He may answer some and skip the rest. A question he skips or declines is not asked again this session, and **nothing below is written without his yes to that question**.

## Who has the paper original?

For a scan of something on paper filed in the documents root (a letter, a certificate, a page from a family Bible), not a page saved from a website: "Who has the original of this now?" The scan is a copy, and the original may be what a later researcher needs (SPEC A.6). Write his answer in the source's frontmatter:

```yaml
physical_location:
  holder: Aunt Ruth
```

`fha process` asks this itself only at a terminal, never through you, and takes the answer as `--physical-location "Aunt Ruth"` when he gives it before filing. If he does not know, write nothing.

## Is there a fuller record to send for?

An index entry, an abstract or a transcription with no image of the original ("Index only: no image", a death index line, a marriage index card) names a record held somewhere else: a county clerk, a state office, a court, a film. Say where it is held, and ask whether to record that on the source so it lands on his list of records to get (SPEC §17d): an `original:` block in the frontmatter, after any `physical_location:`, with `repository:` named the way he would address the envelope and `locator:` (certificate number, film, volume and page) and `cost:` when the index or `fha repositories` gives them ("(check this)" on a cost you have not confirmed). Write it only on his yes. `fha report` then lists the source under that repository until the original arrives and `obtained: s-…` is added. Never copy it into `notes/records-to-get.md` as well; that file holds what no source can say. When the item you are processing **is** such an original arriving (the certificate an index source pointed at, or a record on his list), offer to add `obtained: s-…` (the new source) to that index source's `original:`, and hand off to `records-to-get` to stamp its line `DONE`; both on his yes.

## Does it belong with a wedding, a funeral or a reunion?

A wedding notice, a funeral card, a reunion photo or a letter describing one day may belong with an **event record** (SPEC §15a): one file that gathers the records of a wedding or a funeral and tells its story once. Look for one that already exists, by the kind and a surname:
```
fha find --json "wedding" --kind event     # or "funeral", "Hartley", "reunion"
fha find <e-id>                            # its title, date, whose event it is, its sources
```
- **An event that fits already exists** → offer once, in one sentence: "The archive already has a record of the Hartley-Cole wedding. Shall I add this notice to it?" Only on his yes, preview and apply:
  ```
  fha event add <e-id> --source <s-id> --dry-run
  fha event add <e-id> --source <s-id>
  ```
  A source may belong to several events (an obituary covers the death and the funeral). Its claims join the event later, in `review-claims`, once he has looked at them. After a pile he has looked at them already, so add the accepted ones about that day in the same command, with `--claim <c-id>` for each.
- **No event exists, but several of the claims you drafted are about one day** (the license, the ceremony and the witnesses of one wedding) → say so in the hand-off and leave the offer to `review-claims`, which makes it once those claims are accepted. Never start an event here from claims nobody has reviewed. After a pile, leave it off this list too: it is the review's closing offer.

Never write an event's `subjects:` (whose event it is) from your own reading; that question goes to him in `review-claims`.

## A place many facts name

Look at this once per item, for a town you could not link in step 5:

```
fha places candidates   # place wordings many accepted facts share and no place is linked to, largest first
```

Match your town to a group **by town, not by string equality**: a group is shown under its commonest wording. Below **10 claims**, ask nothing; an unlinked place is a fine permanent state (SPEC §15), and `place-research` can pick it up later. Skip a name he already declined (a closed question in `notes/questions.md` asks whether it is a place).

**Look the group up before you ask**, by its own town and its obvious variant (drop "City" or "Township", spell out an abbreviation), with `fha find --json "San Diego" --kind place`. That reads the whole list of places, so `[]` is a real answer; a note it may print about sources with no searchable text is about text search and changes nothing here. That the claims carry no `place:` says nothing about what the list holds.

- **No hit** → "'San Diego, California' now appears in 12 facts and isn't on the archive's list of places yet. Want me to add it?"
- **One hit whose `detail` is the same town** → "'San Diego, California' turns up in 12 facts that aren't linked to the San Diego already on the list. Want me to link them?" Never add a second place for one town (`fha places lint` reports it as PL002).
- **Several hits, or one in another county or state** → show the candidates and let him pick.

On his yes, give the command the group's own `claim_ids` list and the claims you drafted for that town, so all of them are linked (`fha index --changed` first if you typed one of those claims into the record yourself). Never write `places.yaml` by hand. Show him the `--dry-run` first: this is the one write here that reaches past the item in hand, into other sources' records.

```
fha confirm place <c-id> <c-id> … --into <l-id> --dry-run                # already on the list
fha confirm place <c-id> <c-id> … --name "San Diego" --hierarchy "San Diego, California, USA" --dry-run
fha confirm place <c-id> <c-id> … --name "San Diego" --hierarchy "San Diego, California, USA"
fha places lint
```

**Give a new place its whole modern location**, from the town up to the country (`San Diego, San Diego County, California, USA`), or look up its coordinates afterwards with `fha places geocode`; a county or country name it had in the past goes in `history:`. The preview also checks whether the archive already writes one of those names another way. When it stops with two commands, read him both spellings and run the one he picks: the first uses the archive's, `--keep-spelling` keeps the new one.

A new place gets a fresh `l-…` on each run, so the one the preview shows is not the one that is written. Run `fha index` only if the write says to.

When several such groups are waiting and he would rather settle them all, hand him to `normalize-places` or `place-research` after this item, and never run `fha places link --apply` while a name he declined is on its list: link the others with `fha confirm place <c-id> --into <l-id>`.

## A WikiTree page of someone already here

For a captured WikiTree page of someone he has confirmed is already in the archive (the source's notes carry the line "Site id of the person this page is about (Name): wikitree: Cole-1234", which `fha process` copies from the capture, and he has confirmed which archive person that page is): offer once, in one sentence, to record it, for example "WikiTree calls her Cole-1234; shall I note that on her record?". On his yes only, run `fha person set-external-id <p-id> wikitree <ID> --dry-run`, show it, then run it without `--dry-run`. If the person already has a different WikiTree ID the tool says so: tell him both and let him choose. The new one is right and the old one wrong: `--replace`. Both pages are this person, made twice on WikiTree: `--duplicate`, which keeps both. If the page is already on another person's record, main page or extra, the tool names that person: stop and tell him. Never run it unasked.
