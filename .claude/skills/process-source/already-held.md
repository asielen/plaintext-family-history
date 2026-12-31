# Is this already in the archive?

Read this when an item might be a record the archive already holds: the search in step 0 found something close, or the item is a photo, a screenshot or a clipping **of** a record. Two source records for one piece of paper make one piece of evidence look like two that agree.

## Look for it

Filing one file compares it with nothing, and filing many at once leaves out only an exact copy of a file already here. Neither notices a different picture of the same paper, so look by what is printed on it:

| The item | Look for |
|---|---|
| a newspaper piece | the paper's name and the date, then a phrase from it |
| a census page | the year, the place, the roll or sheet, and the head of the household |
| a certificate | its number, and the person with the year |
| a register entry | the church or office, and the book, page or entry number |
| a gravestone | the person and the cemetery |
| an index entry | the person and year, for the record it indexes |

```
fha brief --who "Thomas Hartley" "Margaret Cole" --kind marriage --year 1871   # records of this event, and of that year about them (--page with an address)
fha find <p-id>                              # every record that names him, those with no date or another year too
fha find --json "Marriage notice" --kind source  # words that stand together in a record's title
fha find --text "Plains Junction"            # one short phrase at a time; reads every text, minutes in a large archive
fha photoindex find --text "obituary"        # one that was filed as a family photo
```

Then open both pictures and look at them side by side. A title is not enough to decide on.

## Are they the same paper?

Ask whether both pictures show **the same sheet, or the same line of the same sheet**.

**The same piece of evidence:**
- the same article, in the same paper, on the same day, however it was clipped, photographed or printed out;
- the same census sheet, from any website, and a household that runs over onto the next page;
- the same certificate or the same register entry, one of them a phone photo of the other;
- an index entry for a document the archive already has;
- a photo of a gravestone and an online memorial for that grave.

**One record, held twice.** Two sources that count as one:
- a county's copy and a state's copy of one certificate;
- a certificate written out from a register, and the entry in the register;
- the document itself, where the archive has only an index entry or an abstract of it.

**Two pieces of evidence, kept apart:**
- one story printed in two papers, or in one paper on two days;
- two census years, or two photos of one person.

Only these last may back each other up with `corroborates:`, and not when one was copied from the other.

**Not sure?** Then they stay apart. Tell him what you compared and the one thing that would settle it, such as the page number cut off the clipping.

## Another person on a census page the archive holds

The capture add-on downloads a census page once. When he captures another person on it, `fha process` finds the source that has the page and adds that person's entry to it: the preview says so and names the source. Let it. The entry can say more than the head's table does (a birthplace, a birth date), so read its data file and draft what is new, on that source. Add `attach_to: none` just below the first `---` line of the folder's `notes.md`, never above it, only when he wants a source of its own. When the output says two sources have the page, show him both: they may need merging first.

On any other shared page (a parish register, a newspaper) each entry gets a source of its own, because two baptisms or two obituaries are two records. Leave them apart. Only when he says that the two are one record, add the `attach_to: s-…` line the preview gives, in the same place. An entry more restricted than the source is kept apart too; never change a mark to make them fit. One that is less restricted takes on the source's mark: pass that line on to him. An entry of another household on the same census sheet joins the same source, and `attach_to: none` keeps one apart. When the output says that a source has this entry already, he captured it twice: tell him, and delete the folder only on his yes.

## The same record from another website

`fha process` says "This looks like s-…, saved from FamilySearch" (or Ancestry) when the archive holds what looks like this record from the other site. It files the capture all the same. Before you draft anything, open both and compare them, tell him, and on his yes join them as under "Both are filed already" below. Keep the one with the picture of the record: when that is the new one, swap the two ids in the command. When they are two records, leave them and carry on. When it says "one of 2 records" (or more), open each one and compare: people can share a name and an age. Show him what tells them apart, and let him say which it is, if any.

## If the archive holds it already

Show him both, say why they are the same, and ask. Nothing below happens without his yes.

- **The new item is not filed yet.** Attach it to the source that is there, so the record has both pictures:
  ```
  fha process <s-id> --more <the new file> record:photographed --dry-run
  fha process <s-id> --more <the new file> record:photographed
  ```
  The word after the colon says which copy it is.
- **Both are filed already.** Fold one into the other. Keep the record's own capture (the full scan, with its citation), and fold in the photo of it:
  ```
  fha source merge <keep> <fold in> --dry-run
  fha source merge <keep> <fold in>
  ```
  It refuses when the two hold accepted facts about different people. That is a sign they are not the same paper, or that one was put on the wrong person: stop and show him.
- **It is another copy, held on its own** (the state's, where the archive has the county's). File it as a source of its own that names the first in its frontmatter, `copy_of: s-…` (SPEC A.6). Draft only what it says that the first does not.
- **It is the document itself, and the archive has only the index entry** (the certificate he sent for has come). File it as a source of its own and draft from it in full. The index entry names it, `obtained: s-…` under its `original:`, and it leaves his list of records to get ([`questions.md`](questions.md)).

In the last two, the two sources are one piece of evidence, and their claims never back each other up.

**The same item at another address** (a copy someone attached to an online tree, the same clipping on another site): record that address on the source that is there, so Seen It and the capture add-on show it as held the next time he meets it. The address is in the new capture's notes file, or he gives it to you. Do this whether or not there is a new picture to attach.
```
fha source set <s-id> --add-link "<address>" --dry-run
fha source set <s-id> --add-link "<address>"
```

Afterwards, look for anything one picture shows that the other does not (a margin note, the back, a line cut off) and add it to the transcript or `## Notes`. Claims that now say the same thing twice from one record are his to settle in `review-claims`.

## If it is a picture of a record the archive does not hold

File the picture as the source, with the record's own kind for its type. Its notes say it is a photo of the record. If the record itself could be had (the paper's archive, the county clerk), offer to put it on his list of records to get.
