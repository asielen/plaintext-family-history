# Cheat Sheet

Print this and keep it by the keyboard. You talk to the **AI assistant** in plain English and it runs the commands. The command names are here so you can see what it's doing.

---

## The daily loop

**Capture, file and process, review, report.**

| Step | What you say to the assistant | What it runs for you |
|---|---|---|
| **Capture** | "Save this page", "Pull this record into my inbox" (or drop a scan in `inbox/`) | `fha capture` |
| **File and process** | "File this", or "File all the scans in my inbox" | `fha process` |
| **Review** | "The name and date are right; leave the place as a suggestion" | `fha claim` (you decide; it records the decision) |
| **Report** | "What should I look at today?" | `fha report` |

A family tree file from another program is one sentence too: "Import my Ancestry tree." It shows you the plan before it writes anything.

You never have to type a command.

---

## Typing fha

`fha` is a small launcher file in your archive folder (and in your copy of the project). It finds the tools for you. How you type it depends on which terminal you use:

| Where you are | Type |
|---|---|
| Windows, PowerShell | `.\fha <command>` |
| macOS or Linux | `./fha <command>` |

On Windows, use PowerShell. To open it in your archive folder, open the folder in File Explorer, click the address bar, type `powershell` and press Enter. The commands the tools print are written for PowerShell, so you can copy and paste them as they are. Command Prompt (where you type `fha <command>`) runs most commands too, but it can garble a name that has quotation marks or symbols in it.

The other guides write commands bare (`fha doctor`); add the `./` or `.\` your terminal needs. Putting the folder on your PATH once makes a bare `fha <command>` work everywhere.

## The commands, if you want them

Run these from inside your archive folder. From anywhere else, add `--root` and the path to your archive.

```
fha process "inbox/the-file-you-added.jpg"   # file one new inbox item
fha process "inbox/Trip/IMG_0001.jpg" --type photo --dest "Trip"   # a photo, into a folder of your photo library (left off: _from-archive)
fha process "inbox/scans/*"   # many at once: one preview, one question, then every file is filed
fha report                    # the review queue and research leads
fha report --section questions-to-ask   # before a call or visit: your open questions, by who to ask (their ask: line), most important first
fha claim list                # every drafted fact still waiting for your yes or no
fha find --text "Rose Hartley"   # search everything
fha find --sounds-like "Hartley"   # names that sound alike, every spelling
fha brief --who "Thomas Hartley" --place Fairview --year 1871   # before filing a record: who this may be, what is said already
fha find --spelling-groups         # surnames that probably belong together
fha find --not-looked-at-since 2026-06-01 --site wikitree   # whose WikiTree page to look at again
fha find --duplicate-pages --site wikitree   # who has two WikiTree pages, to merge there
fha doctor                    # health check: run this when stuck
fha lint                      # "is my archive shaped right?"
fha lint --changed            # quick check before a commit: only what changed since the last one
fha reconcile --dry-run       # after reorganizing documents or photos: preview the re-links, run without --dry-run to apply
fha reorganize                # preview giving each multi-file source its own documents folder; add --apply --yes to do it
fha undo                      # take back the last change a command made: it shows you first, then asks
fha undo --list               # the last 20 changes (--list 60 for more); fha undo 412 takes back number 412
fha undo --redo               # make the change again that you just took back
fha backup                    # dated zip beside the archive; to restore, unzip it
fha helper on                 # have the slow work done ahead by one small background task; `fha helper` says how it is going, `fha helper off` stops it
fha update-tools --dry-run --repo PATH-TO-PROJECT   # preview a tools update (docs/UPDATING.md)
fha relate p-aaaa p-bbbb      # how are these two related?
fha relate p-aaaa p-bbbb --connections   # how do the records join these two, step by step?
fha relate p-aaaa --all       # everyone related to this person
fha relate --cm 450           # which relationships fit 450 cM of shared DNA?
fha set-aside p-aaaa p-bbbb --reason "the online tree's link was wrong"   # preview taking a family that is not yours out of the archive; add --apply to do it
fha set-aside s-aaaa --alone --reason "another man's census page"   # preview taking out one record filed by mistake; the people it names stay
fha set-aside --list          # everything you set aside, and the command that puts each back
fha set-aside --undo 2026-12-14_pryor   # preview putting one back; add --apply to do it
fha metrics                   # who still lacks a birth, census or marriage record?
fha metrics "Ann Smith"       # one person's checks in detail, by name or p-id
fha compare p-aaaa --fact birth   # every record about his birth side by side, to see where they disagree
fha compare p-aaaa p-bbbb     # is this the same Thomas? two people side by side, what cannot both be true first
fha repositories --place Fairview --year 1860 --record birth   # which archives and record sites hold it, with cost
fha source clear-needs-info s-aaaa   # its file name says enough: stop listing it as needing details
fha source new --type proof-argument --title "When Thomas was born"   # start a written proof argument
fha event new --title "Hartley-Cole wedding" --kind wedding --subjects p-aaaa,p-bbbb --claim c-aaaa --dry-run   # gather one wedding's records into one event (subjects: whose event it is)
fha event add e-aaaa --source s-aaaa   # add another record of that day to the event
fha places page l-aaaa        # give a place (the family farm, a cemetery) a page of its own to write in
fha confirm draft l-aaaa      # accept what the assistant drafted on that page (also works for a person: p-aaaa)
fha calendar today            # who in the family was born, married or died on this day?
fha calendar --format html     # a printable wall calendar for this year (lands in generated/views/; names living relatives, so keep it private)
fha calendar --birthdays      # living relatives' birthdays in the next 30 days, for you only
fha date convert "11 Feb 1731/32" --from julian   # an old-calendar date as today's day (also feasts: fha date feast Michaelmas 1850)
fha person new "Ann Smith" --sex F   # add one new person (refuses a name already on file)
fha person new --from-file people.tsv   # add a list at once: name, sex, surname per line, tab-separated
fha person set-external-id p-aaaa wikitree Hartley-6084   # note which WikiTree (or ancestry, familysearch) profile is this person's
fha person set-external-id p-aaaa wikitree Hartley-7001 --duplicate   # they have a second page there too (--remove once the site merges them)
fha person set-external-reviewed p-aaaa wikitree   # I looked at their WikiTree page today (or --from-file looks.csv for a whole list)
fha views timeline p-aaaa --format html   # a printable one-page timeline (lands in generated/views/)
fha views family-sheet p-aaaa --format html   # a family group sheet to print for a relative (lands in generated/views/)
fha views ahnentafel p-aaaa --format html   # a numbered list of his ancestors to print (lands in generated/views/)
fha views descendants p-aaaa --format html  # everyone descended from one ancestor, numbered 1, 1.1, 1.1.1 (lands in generated/views/)
fha views register p-aaaa --format html   # a book-style list of his descendants to print (lands in generated/views/)
fha photoindex gallery --person p-aaaa    # a clickable page of someone's photos; double-click to open (lands in generated/gallery/)
```

---

## How to write an uncertain date

You don't need exact dates. Say it the way you'd say it out loud, and the assistant writes it down in this form:

| You say | It is written |
|---|---|
| "about 1880" | `1880~` |
| "the 1880s" | `188X` |
| "sometime in 1898" | `1898` |
| "before 1920" | `[..1920]` |
| "after 1920" (a burial known only from the death date) | `[1920..]` |
| "February or March 1871" | `1871-02/1871-03` |
| "no idea" | nothing; leave it blank |

A guess marked as a guess is better than a wrong exact date. It's fine to write down a birth or death date before you've found the record; the assistant keeps it on a "still to source" list until the evidence turns up.

**One source, several dates?** One source is one piece of evidence, but it can span dates: a letter written over several days, or a ledger whose entries run for months. Give the source's date as a range, earliest first, like `1916-02/1916-06`. Tell the assistant the earliest and latest dates you can see and it writes the range. If a range comes out backwards (`1950/1940`), the tools ask which year you meant.

---

## How to link to a source or person

Write the name in **double brackets**:

| You write | It links to |
|---|---|
| `[[Grandpa Joe]]` | the person named Grandpa Joe (a nickname is fine) |
| `[[Hartley family bible]]` | that source record |
| `born in [[Fairview]]` | the place |
| `[[Caleb Hartley]]` in a person's relationships | his parent, spouse or child, with the kind of tie noted |
| `[[e-5h4rq3mh5j\|the wedding]]` | an event's record, by its code (the assistant looks it up for you). It is a link, not a citation: a fact about the day still names its source |

Don't worry about IDs. Name your file something sensible and link to it by name; `fha lint --fix-ids` (or the assistant) adds the permanent IDs and keeps your name links working.

Relationships work the same way: under a person, list who they connect to and how (a parent, a spouse, an adoptive parent) by name. Give a tie you're sure of the source that proves it, or write it down as a guess; the assistant keeps the unproved ones on the "still to source" list.

---

## The six kinds of record and their ID letters

| | What it is |
|---|---|
| **`p-`** Person | One human: their names, story and ties to other people. |
| **`s-`** Source | One piece of evidence: a record, document, photo or interview. |
| **`c-`** Claim | One statement from a source, kept inside that source's record. *Suggested* until you accept it. |
| **`l-`** Place | A location, with coordinates and its names over time. |
| **`h-`** Working answer | Your best guess at an open question. Never a fact until a source proves it. |
| **`e-`** Event | One wedding, funeral or reunion, with its records gathered and its story told once. Optional, and never evidence by itself. |

---

## Where things live

| Folder | What's in it |
|---|---|
| `inbox/` | New material waiting to be processed: your to-file pile. |
| `sources/` | One record per piece of evidence (a document, photo, interview). |
| `people/` | The people in your tree, in numbered family-couple folders. |
| `places/` | The list of places, with their locations (`places.yaml`), and a page for each place you chose to write about. |
| `events/` | A record for each wedding, funeral or reunion you chose to gather into one, with its story. Appears once you make the first. |
| `set-aside/` | People and records you took out because they do not belong (not family after all, or a record filed by mistake), one dated folder each, with a MANIFEST.md saying why. Nothing in it is on your site or in your counts; `fha set-aside --undo` puts a folder back. Keep a folder whose MANIFEST.md lists photos that stay home: without it these photos can show. Appears once you set something aside. |
| `notes/` | Research in progress and your running questions. `notes/records-to-get.md` is your list of records to order or visit, by where you send for them; it never leaves the archive. |
| `fha.yaml` | The one settings file: where your photos and documents live. If you point one outside the archive, its empty folder inside the archive is removed. |
| `.fha/` | The program, its site design and the browser add-on. Hidden; you never edit it. |
| `generated/` | Things the tools build: website, printable views, galleries. All rebuildable. |

Everything is plain text or standard image files. Open any of it with Notepad, TextEdit or a photo viewer. It also opens in **Obsidian** as it is.

A clipping that names nobody in your family is filed as `ephemera`: kept and searchable, but on nobody's page. See the [FAQ](FAQ.md#does-every-photo-or-document-need-to-become-a-source).

---

## Three rules that keep you safe

1. **Nothing becomes a fact until *you* accept it.** The assistant only suggests.
2. **Photos are never renamed in your library.** Drop them in as they are; their ID is stored inside the file.
3. **Mark anything private with `restricted`.** A person, a fact, a source, an event or an old name marked restricted stays in your archive and is left out of anything you share. A place marked restricted (a relative's current address) is never named on the family website or in a GEDCOM or WikiTree export: a record there shows the town it sits in, and the place gets no page or map pin. Words you typed that do not spell out the whole registered place show as you typed them, and so does a fact whose own wording names the house ("lived at 214 North 5th Street"): reword that fact to keep the address home. An address entered inside its town (`within:`) where only living or private people are recorded is kept off the same way with no marker, for as long as that is all it holds; `restricted: true` is the only sure way to keep a place off. Write `restricted: false` on a town's entry if it was caught by mistake.

---

*Stuck? See [TROUBLESHOOTING.md](TROUBLESHOOTING.md). New here? [GETTING_STARTED.md](GETTING_STARTED.md) is beside this page. Every term is defined in [GLOSSARY.md](GLOSSARY.md).*
