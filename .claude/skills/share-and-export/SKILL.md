---
name: share-and-export
description: >
  Run when the human wants family material to leave the archive or be kept safe: "export this
  for my aunt", "share the tree with my family", "send grandma's file to my cousin", "make a
  packet for Thomas", "publish this to WikiTree", "give me something for a USB stick", "back
  everything up", "move my tree to RootsMagic / another program", "upload my tree to MyHeritage
  for my DNA matches". Picks the right export tool for the person and medium (packet / gedcom /
  site / wikitree / backup), explains the privacy defaults in plain words BEFORE running,
  previews first, and reports exactly what went out and what stayed home. It writes only export artifacts and backups, never archive records.
  Importing a tree INTO the archive is not this skill (that is a gedcom-import / migration
  conversation).
---

# share-and-export

This skill handles the moment family material leaves the archive: a packet for a relative, a GEDCOM for another program, a public WikiTree profile, a browsable site on a USB stick, or a safety copy that stays home. Each of those is a deterministic `fha` tool. Every export tool except `backup` withholds private records by default; `backup` is a full copy for the owner and redacts nothing. This skill adds the judgment a tool can't make: which export fits the ask, saying the privacy defaults out loud *before* anything runs, previewing, confirming, and then reporting plainly what went out and what was held back. See [`../_STANDARD.md`](../_STANDARD.md).

## When this runs

Any of: "export this for my aunt", "share the tree with my family", "send grandma's file to my cousin", "make a packet for Thomas", "publish this to WikiTree", "give me something for a USB stick", "back everything up", "move my tree to RootsMagic / another program", "upload my tree to MyHeritage for my DNA matches". It does **not** run for "import my Ancestry tree into here" (see Guardrails).

## The contract for this skill

- Rules 1–4 (suggested-only claims, human-gated `accepted`, `ai_passes:`, draft markers) barely apply: **this skill drafts no claims, writes no records, and adds no `ai_passes:` entry.** It reads the archive through the export tools and writes only export artifacts (a packet zip, a `.ged`/wiki text file, a site folder, a backup zip). It never writes anything under `people/`, `sources/`, `places/`, or `notes/`, so there is nothing to log under SPEC §14.
- **Rule 5** (never edit below `<!-- GENERATED … -->`, never hand-edit generated output) applies to the output: a built site, a packet, a GEDCOM file, and a backup zip are all generated artifacts. Fix the source and re-export; never patch the export itself.
- **Rule 6 (privacy) is the one this skill exists to serve.** The tools themselves enforce `living`, `restricted`, `restricted: dna`, and `restricted: by-request`. This skill says what that means in plain words *before* running. It never works around the tools and never reaches for an override flag the human didn't ask for by name or clear intent.

## Flow

1. **Figure out who it's for and what medium.** Ask one plain question only if it's unclear ("Is this for one person to read, or to load into another genealogy program?"), then route:

   | The ask sounds like… | Tool |
   |---|---|
   | Everything about one person, for a relative to read | `fha packet <p-id>` |
   | Loading into another genealogy program (Ancestry, RootsMagic, Gramps…) | `fha gedcom [--all \| <p-id> --mode descendants\|ancestors\|connected] --out FILE` |
   | Uploading a tree to a DNA site (MyHeritage, Ancestry DNA, FamilyTreeDNA…) so it can compare matches | `fha gedcom --basic [--all \| <p-id> --mode ancestors] --out FILE` |
   | A page to print for a relative without a computer (a couple, their parents, their children, each fact numbered to its record) | `fha views family-sheet <p-id> [--spouse <p-id>] --format html` (open it in a browser and print or Save as PDF) |
   | A printed list of someone's ancestors, numbered the way genealogy books do it (1 the person, 2 the father, 3 the mother…) | `fha views ahnentafel <p-id> [--generations N] --format html` |
   | A printed list of everyone descended from one ancestor, numbered 1, 1.1, 1.1.1 so a reader can find any branch | `fha views descendants <p-id> [--generations N] --format html` |
   | A printed book-style list of everyone descended from one ancestor, as genealogy journals print it (each family a short paragraph, children with Roman numerals) | `fha views register <p-id> [--generations N] --format html` |
   | Browsing on a computer, a USB stick, or "the family website" | `fha site --full` (the shareable site, every page built) |
   | A wall calendar of family birthdays, weddings and deaths to print for relatives | the shared site's own wall calendar (`calendar.html`, built when `site: calendar: true` is set in `fha.yaml`); `fha calendar --format html` is the private one and names living relatives |
   | Publishing one ancestor's profile publicly | `fha wikitree <p-id> [--out FILE]` |
   | A safety copy, nothing leaves home | `fha backup` |
   | "Import my Ancestry tree" / "move my tree INTO here" | **Not this skill** (see Guardrails) |

2. **Say the privacy defaults BEFORE running, in the recipient's terms,** so nothing is a surprise:
   - **packet**: "Anything you've marked private stays out unless you tell me otherwise, and DNA material stays out unless you ask for private material and DNA both. A note you've fenced off as private always stays out. A packet is only made for someone who has passed away, so for a living person the tool declines. If someone still living is mentioned inside, the packet's README points that out as a caution; it does not remove them. A family recording goes in only under the site's rule: you've said yes in its record and everyone heard on it, and everyone it names, has died; it goes as a copy without the place and phone it was recorded with, which needs ffmpeg installed. Any other recording stays home, and the README lists it as kept in the archive. It also carries the weddings, funerals and other events on file for that person, with their stories, in `events.md`; anyone private on one is left off its list of people and reads as '[Restricted Person]' in its story."
   - **family-sheet**: "This is a printed page for a relative. Anyone still living, or not yet recorded as having died, is never named: a living parent or spouse shows as 'Living Person' and a living child is only counted ('and 2 living children'). Anything private stays out and isn't counted. Every date and place has a little number that points to the record it came from, listed at the bottom. It's made only for someone who has passed away." If the person is living the tool declines; say why in plain words, and offer `fha person set-living <p-id> false` only if they have in fact died.
   - **ahnentafel**: "Same rules as the family sheet: anyone still living, or not yet recorded as having died, shows only as 'A living relative (not named)', and anything private stays out, along with everyone above it. Unlike the family sheet, it can be made for someone living, yourself included: number 1 is then that label and the ancestors who have died follow. It follows birth parents only."
   - **descendants**: "Same rules as the family sheet: anyone still living, or not yet recorded as having died, is only counted under their parent ('and 2 living children'), and nobody below them is listed or counted at all. Anything private stays out. It's made only for someone who has passed away."
   - **register**: "Same rules as the family sheet: it can only be made for someone who has died. Living descendants are only counted under their parent ('and 2 living children (not named)'), never named, and their own children are left out. Anything private stays out."
   - **gedcom**: "Living people go in as 'Living', with their dates and details withheld, so the shape of the tree survives but their information stays home. Anything private or DNA-backed is left out entirely, and there's no switch to include it."
   - **gedcom --basic** (a DNA site): "A DNA site only needs names, birth, death and marriage dates and places, and who is whose parent, to compare your matches. This version sends just that: none of your source titles, notes or the archive's own reference numbers go with it, and living people are still 'Living'." Use `--basic` for every DNA-site upload, without waiting to be asked: a full export carries every source's title, and a title such as an interview or a cousin's letter can name a living relative the export otherwise hides.
   - **site --standalone**: "This build leaves out private and living people's details, so it's safe to hand to family or carry on a drive. A family recording plays on it only if you have said yes in its record (`recording_ok: true` under `rights:`) and everyone heard on it, and everyone it names, has died; otherwise the page just says a recording is kept in the archive. A wedding, funeral or reunion you've given its own event record gets its own page only when the people it belongs to have all died (for a reunion that belongs to everyone there, when at least one person on it has died), it isn't marked private, and at least one of its records can go on the site; otherwise it leaves no trace, and its records show on their own. A living or private guest is left off its list of people, and where the story links one by name it reads '[Living Person]' or '[Restricted Person]'. A name typed into the story without a link prints as written, so check the story first. (There's also a `--linked` preview that shows everything, but that one is only for checking your own work on this computer. Don't share it.)" Never add `recording_ok` yourself; it is his yes alone. If he asks about the optional pages (a "Questions for the family" page, a "What's new" page, family statistics, the "Tell me what you know" email link), point him to the `site:` settings in `docs/CUSTOMIZING_SITE.md` and let him switch them on.
   - **wikitree**: "This goes on a public website. The tool won't publish a living person, and it won't publish a profile whose story relies on a private source; you'd need to fix the story first. Notes you've fenced off as private are never published." `fha wikitree` exits 1 when it left something out, which is normal for a page with a picture: read him the list it prints and carry on.
   - **backup**: "Nothing is left out of this one. It's your own safety copy, kept outside the archive folder, and it stays with you. Photos and documents are only included if you ask for them (`--include-assets`), since they're often huge."

   The override flags belong to specific tools: `--include-restricted` and `--include-dna` to `packet`, `--include-living` to `gedcom`. DNA material, and an event marked `restricted: dna`, goes into a packet only with **both** packet flags; neither one alone opens it (SPEC §21). Name one only if the human asks why something is missing or clearly wants it included on purpose; never offer them up front. `restricted: by-request` is never overridden by any flag; say so plainly if it comes up.

3. **Preview before writing.** `packet` and `site` take `--dry-run`: use it, and read the human the plan (what's included, what's withheld, where it would land) before the real run. `gedcom` and `wikitree` have no `--dry-run`. Their default is to print to stdout, and that output **is** the preview: run it unredirected first, summarize it in plain words (how many people, who came out as "Living" or was left off and why), and only add `--out FILE` once the human confirms. `backup --dry-run` prints the full plan (destination, what's included) and writes nothing.

   **A site that leaves the house comes from a full build.** Plain `fha site` is a quick update for looking at your own work: it rebuilds only what the edits reach and can leave some pages for the next full build, and a privacy change (someone marked living or private, a record or claim restricted, a setting in `fha.yaml`) waits for one too. Before handing a site folder over, run `fha site --full`, and say why: "I'll build every page of the site before you share it, so nothing is left out of date." A full build removes the file named `NOT READY TO SHARE - run fha site --full.txt` that a quick update leaves in the folder while anything waits, and clears W204 in `fha lint`. If that file is in a folder he is about to hand over, never hand it over as it is.

4. **Confirm, then run the real command, and echo it first.** State the exact command you're about to run (§8 execution hygiene) before running it, so nothing happens the human didn't see coming. Unless the human names their own destination, steer file output to `out/` by convention. `packet` already defaults there; suggest an `out/…` path for `gedcom --out` and `wikitree --out` too (e.g. `out/family.ged`, `out/thomas-hartley.wiki`) rather than leaving a file at the archive root or in stdout history.

5. **Report where it landed and what's in and out.** After a `site` build, a line saying some photos were left out because nobody marked them is not an error: the shareable site shows a photo that is not a record only when it is marked for the family site (SPEC §21). Offer `fha photoindex publish` for the ones to share, or `site: photos: all` in `fha.yaml` for every photo with a place on the site. Give the exact path (`out/packet_…zip`, `out/family.ged`, `generated/site/`, the backup zip's folder), a one-breath contents summary (how many people, sources, photos), and restate the exclusions as reassurance rather than as an error: *"Your uncle is in there as 'Living' with no dates. That's the privacy setting doing its job."* End with one concrete next step: how to hand it over (email, USB, upload), or "Want a backup too, since a copy is about to leave the house?"

6. **After a `fha site` build for the family, offer the invite note once.** Ask: "Would you like a short note to send with it, asking for photos and stories?" On a yes, fill in and show this note, and let him edit it before he sends it himself (this skill sends nothing):

   ```
   Hello everyone,

   I've been putting our family history together, and I've made a small website of it that you can open on your own computer: [how you're sharing it: the attached folder, a USB stick, or a link].

   If you have old photos, letters or papers, or you remember a story about someone in it, I would love to hear about it. The site has a page of questions we are still trying to answer, and a page of facts where our records disagree; each has a "Tell me what you know" link that starts an email to me. You can also just reply to this email.

   If someone in the family tells a good story, record it on your phone and send me the recording. Their voice is worth keeping too.

   Nothing you send changes anything by itself. I look at everything first.

   Thank you,
   [your name]
   ```

   The sentence about the links is kept only when `site: contact_email` is set in `fha.yaml` and the site has a Questions page (`site: questions_page: true`) or a "Where the records differ" page with something on it; name only the pages the site has. Otherwise the paragraph ends "You can reply to this email with anything you know." When `contact_email` is not set, mention once that it would add "Tell me what you know" links to those two pages (`docs/CUSTOMIZING_SITE.md`); person and photo pages never carry one. A reply that comes back is saved into `inbox/` as a `.notes.md` file and goes to `process-source`.

## Guardrails

- **Private pages stay home.** `fha calendar --birthdays` and `fha calendar --format html` name living relatives, and every `generated/views/` page except the family sheet, ahnentafel, descendants list and register carries a not-for-publication banner. Never hand one of those over as a share; the shareable versions come from `fha site`.
- **Never pass `--include-restricted`, `--include-dna`, `--include-living`, or `--linked` without the human's explicit, informed ask in this session.** Don't offer them proactively, and don't reach for one just because an export came back smaller than expected.
- **`restricted: by-request` is never overridden, no matter what is asked.** No flag lifts it; say so if the human pushes on it. The one thing that shows on the family site is a picture the human placed there by hand (in writing, as a portrait, as the banner): the build warns about it, and you read that warning back so the human can take the picture out (SPEC §21).
- **Never work around a refusal by hand-editing output.** A packet's living-subject refusal, a wikitree living-subject or broken-citation refusal, a gedcom/site redaction: each is the tool working as designed. Fix the underlying record (mark someone `living: false` only if that's actually true, resolve the citation) and re-export; never patch the export file to add back what was withheld.
- **A packet re-run for the same person on the same day refuses by default** because its output already exists. This is the routine case, not a privacy refusal: name `--overwrite` as the fix and confirm the human wants the old packet replaced before adding it, as with any other flag here.
- **Import is not this skill.** "Import my Ancestry tree" / "move my tree into here" hands off to the `fha gedcom import` path, run as an AGENTS.md **migration-mode** conversation (PLAN → DRY-RUN → human approval → bounded batches). A single loose file (a document, a photo, a note) goes to `process-source` instead. Say this plainly the moment an import-shaped request appears, so the wrong skill doesn't fire in either direction.
- **Never hand-edit anything under `generated/` or an export artifact** (packet zip, `.ged` file, wikitree text, site HTML, backup zip). The fix is always upstream: the source record, then re-export. A hand-edited site goes to `reconcile-site-edits`, never to a raw HTML patch here.
- **This skill writes no claims, no records, no `ai_passes:` entry.** It reads and exports; there is nothing to record under SPEC §14, and no session should invent a pass entry for a run of this skill.

## Done when

- Each trigger phrase (packet / gedcom / site / wikitree / backup) routes to the right tool on `example-archive/`, with the privacy script spoken in plain words before any run.
- A packet request for a living or unknown subject is declined, and the decline is explained in plain language, not worked around.
- A dry-run or stdout preview precedes every write; the final report names the artifact's path and restates what was excluded and why.
- No override flag (`--include-restricted`, `--include-dna`, `--include-living`, `--linked`) appears in any transcript unless the human asked for it by name or clear intent; `restricted: by-request` is never overridden.
- An "import my tree" request is met with a hand-off, not an export.
- The invite note is offered once after a site build for the family, and never sent by the skill.
- `fha lint --root example-archive` still exits 1 with only the documented baseline warnings (`_STANDARD.md` §9). Export artifacts land under `out/` or `generated/`, outside the record trees, so nothing new is flagged.
