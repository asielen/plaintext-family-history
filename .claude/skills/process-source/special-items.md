# Items that need special care

Read this when an item asserts nothing checkable, was made by someone, was kept although it was rejected, arrived titled after the wrong person, describes another photo or document, or came without its picture.

## Nothing to draft

That is a complete outcome. Some items are part of the family record without asserting a checkable fact: a scenic photo, a keepsake, an item that's about someone without evidencing anything checkable about them. A source with no claims is valid (the source template says so). Give it a way to be found instead: link who it is about (`fha source set <s-id> --add-person p-…`), name a registered place under `places:` in its frontmatter, write a note saying what it is and why it was kept (`fha source note <s-id> --text "…"`; notes are full-text searched, so this is where "keywords" go), delete the empty `## Claims` block or leave it out, record the AI pass with a `note:` saying no claims were drafted (step 7b), and **skip the `review-claims` hand-off**, since there is nothing to review. Close with `fha index --changed` and `fha lint --changed` (plain `fha lint` without Git) yourself, once after the last item, because the review close-out won't run. An item that names no one at all is a different case, `source_type: ephemera`, described in the next section. There `people:` must stay empty; `places:` is a separate, optional cross-link (SPEC §14) and should still be filled in when the source is tied to a registered place.

## A clipping that names no one in the archive

A clipping like this (period news, local color, general history kept on purpose for texture or a future biography rather than as evidence about anyone) is `source_type: ephemera` (SPEC §14), not `newspaper`/`other`. The test is whether the source links to an archive person at all, not whether any name appears in the prose. A period mayor or a neighbor mentioned in passing, with no record of their own and no reason to mint one just for this, does **not** disqualify it, and naming such a person is not a reason to create a stub for them. Ephemera is the one type where `people:` must stay strictly **empty**, and an empty `## Claims` is its expected shape. A piece that turns out to name someone who already has an archive record, or who clearly warrants one on their own merits, is not ephemera: give it the type that fits and link that person. `fha source set <s-id> --type newspaper --add-person p-… --dry-run` shows both and the folder it moves to; then run it for real. `places:` carries no such restriction; fill it in as usual when the source is tied to a registered place. Because it has no `people:` link, it won't appear on anyone's profile, source list or packet (those are all reached by following a person's links) **as long as `## Claims` also stays empty**. A stray claim naming someone (`persons:`) would still surface the source on their page even with `people:` empty. Find it again via the generated site's homepage Sources list (grouped by decade) or full-text search over its `## Notes`.

## Something a person made

A thing made for its own sake (a poem, a song, a story, an essay, a drawing, a painting, needlework) is `source_type: creative-work` (SPEC §14), with `subtype:` naming the form (`poem`, `drawing`). Offer that type when the item is one (`fha source set <s-id> --type creative-work` once it is filed); a made object kept as an object (a quilt, a medal) stays `artifact`. It is evidence that its maker made it, and of little else, so draft one claim naming the maker: `fha claim new --source <s-id> --type event --subtype authorship --value 'wrote the poem "The Fall of Troy"' --persons p-… --confidence medium --status suggested`, with `--date` when the work is dated. A family fact the work states outright (a dedication "for Margaret on our wedding day") is an ordinary claim beside it.

## Kept although it was rejected

Material can be kept because it was investigated and rejected: a debunked lineage pamphlet, a mail-order surname history or a disproven family legend. The record's title and Notes say it is not evidence, and that verdict is the human's research conclusion. **A later pass never re-reads such a source and drafts claims from it**, because that would graft the rejected material back onto the tree. If new evidence reopens the question, that is the human's call, recorded in the Notes before any claim is drafted.

## Titled after the wrong person

Index collections (Ancestry's obituary, cemetery and death indexes) file one record under every name in it, so a capture can arrive titled after a survivor: "Calvin Hartley - U.S., Obituary Collection" is his mother's obituary. Before drafting, retitle it after the deceased and link her: `fha source set-title <s-id> "Margaret Cole: obituary (indexed under son Calvin Hartley)"`, then `fha source set <s-id> --add-person p-…`. `fha lint` W148 flags a title that names someone the death or burial record is not about. Never draft a death, burial or vital for a person only because the title names them.

## A passage that describes another photo or document

A passage can read out or describe one particular photo or document (the inscription on the back of a print, a letter held up to the recorder). The real evidence is that object. Look it up first with `fha photoindex find --text "<words from it>"` (and `fha find --text` for a scan in the documents root). Found but unprocessed → offer `fha process <path> --type photo` (`--variants one` files a front and its back as one source) and draft the claim on **that** source; this one keeps only a secondary reading, linked on his yes with `fha confirm xref <c-a> <c-b> --as corroborates`. Not found → tell the human, and record it on this source with `fha source note <s-id> --text "…"`; it becomes a `## Q:` only if he asks for one (SPEC §17b). Never cite the object by its folder path in `notes:`; cite `[[s-…]]` (SPEC §8.4; `fha lint` W137 flags a path).

## A capture that came without its picture

A captured record whose image failed to download says so in its data (`record.imageSaved: false` with an `imageId` and no `same_image_as`, or a memorial photo with no `file` and no `same_image_as`). Tell the human the image is missing and how to fetch it (download it from the site and drop it into the capture panel, or attach it with `fha process <s-id> --more <the-image-file> record`); do not treat the page as enough.

## A postcard, and other things that could go either way

Many border cases need no choice at all: a postcard and its transcription can share one source record, whichever root the owner keeps postcards in. Some owners keep every postcard with the records, others keep real-photo cards in the photo library. Ask once, then record the answer as a standing rule, an `intake_defaults:` entry such as `- match: "Postcards/**"` / `source_type: letter`, so the next batch is filed the same way without anyone remembering `--type`.

If a past run filed something in the wrong root outright, `fha process refile <s-id> --to photos|documents` is the sanctioned cross-root correction: it moves the file, handles the rename or keyword at the crossing, and updates the record (preview with `--dry-run` first).
