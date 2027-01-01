# Something Went Wrong

Nothing here is a disaster. Your archive is plain files, you have backups, and most fixes are one command or one sentence to the assistant. Find your problem, read the cause, do the fix.

> **Start with `fha doctor`.** Ask the assistant to run it, or run it yourself. It's the archive's health check: it looks at the things on this page and tells you which one is wrong.
>
> Commands on this page are written bare and run from inside your archive folder. On macOS or Linux type `./fha doctor`, and in Windows PowerShell `.\fha doctor`. The [cheat sheet](CHEATSHEET.md#typing-fha) has the table.

---

## Search or the timeline looks wrong, stale or incomplete

**What happened.** Search, trees and reports read from an *index*, a copy the tools build from your files. The tools' own changes keep it up to date as they are made; if you edited records by hand, or another fha command was busy at the time, the index can fall behind.

**Fix.** Ask: *"Rebuild the index."* (Or run `fha index`.) The index is rebuilt from your files, so nothing is lost and you can do it as often as you like. `fha doctor` tells you when the index is out of date. To have it catch up by itself, see the next section.

---

## Have the slow work done ahead (optional)

**Why.** In a big archive some commands make you wait, because they first look for what you changed. `fha helper` does much of that ahead, while you are not waiting for it. Nothing needs it: without it everything works the same, only slower.

**Turn it on.** In your archive folder, run:

```
fha helper on
```

From then on your computer starts a short round every 15 minutes. It takes up the records you changed by hand (in Notepad, Obsidian or a file browser), so that search and the timelines know of them. Once a day it also brings the whole index up to date, checks every record, so that `fha report` has a new check to show you, and refreshes the photo catalog and your private preview if you have them. It does that after 1 a.m., once you have run no `fha` command for ten minutes and, on Windows, not touched the computer for as long. It never changes a record, and no window opens. When you start something yourself, the helper stops within a moment. It tries again after 15 minutes, then after an hour, then after four hours, and then the next night.

**See that it runs.** Run `fha helper`. It says when the last round was and what it did, what the last whole check found, and what went wrong if something did. The first round comes within 15 minutes. To see one at once, run `fha helper round`, or `fha helper round --long` for the whole daily part. On a laptop with Windows it waits while you are on battery. On a Mac, an archive in Documents or on the Desktop may need Full Disk Access for Python (System Settings, Privacy & Security, Full Disk Access).

If you move the archive or install another Python, run `fha helper on` again. That puts it right.

**When a drive is away.** The daily part waits until your documents and photos can be reached, so that the check does not call every file on a missing drive lost. `fha helper` names the folder. Connect the drive, and the helper goes on by itself. Meanwhile the short rounds still take up the records you edit, and search keeps what it had from that drive. A full `fha index` is different: run without the drive, it leaves out everything on it, and says so. Connect the drive and run `fha report`, and search finds it all again.

**When you emptied the folder yourself.** An empty folder looks just like a drive that is not plugged in, so the daily part waits, and `fha helper` asks you to connect it. Put any file in the folder, a short note for example. The helper then goes on, and the next `fha report` takes the old files as deleted. If you moved the files to another folder, put its new place under `roots:` in `fha.yaml` instead.

**Turn it off.** Run `fha helper off`.

**Before you delete an archive folder,** run `fha helper off` in it. Otherwise the entry stays in your computer's scheduler. It does no harm there, since it stops at once when the archive is gone. To remove it later, open **Task Scheduler** on Windows and delete the task whose name begins with `Family archive helper`. On a Mac, delete the file whose name begins with `Family-archive-helper` in the `Library/LaunchAgents` folder of your home folder. On Linux, run `crontab -e` and delete the line with `fha helper` in it.

**If you once set up a nightly task by hand,** it goes on working, and the helper does all of it and more, so you can delete it. On Windows, open **Task Scheduler** from the Start menu, click **Task Scheduler Library**, right-click your task (`Refresh family archive index`, if you used the name we suggested), and choose **Delete**. On a Mac or Linux, run `crontab -e` and delete the line with `fha index` in it.

**If you corrected a transcript by hand,** search finds the new words after the next daily part. To have them now, run `fha index s-<id>` for its source, or `fha report --live`, which looks through everything.

**When the report is slow again.** `fha report` tells you when the daily look through your document folders last finished, if that is more than two days ago or a folder could not be reached since. It then looks through them itself, which takes longer. Run `fha helper`. It says when the last round was, and names a drive that is away. To have the look now, run `fha index --catch-up`. If it finishes without a complaint, the report is quick again.

---

## I renamed or moved a photo and now it seems disconnected

**What happened.** A photo's ID is stored inside the file as a keyword, not in its name or folder, so you can reorganize your library. After a big move, the photo index needs to find the files in their new places.

**Fix.** Ask: *"Reconcile the photo index."* (Or run `fha photoindex reconcile`.) It re-finds a moved photo when exactly one photo has its name and carries its ID, and a renamed one when the picture itself is unchanged. A different file carrying the same ID, such as an `-Edit` copy, is listed as a possible match and never re-linked on its own. Any file it can't find is listed so you can point it out. If a photo still won't reconnect, it may have been saved by an editor that stripped the hidden information; tell the assistant and it will tag it again. (`fha doctor` checks whether the photo index has fallen behind the photos folder, so it often catches this first.)

If source records now point at photos or documents that moved, see [I reorganized my documents or photos folder](#i-reorganized-my-documents-or-photos-folder) below.

---

## I filed something in the wrong place

**What happened.** You processed a scan as a document but it belongs in your photo library, or a photo turned out to be a record. Don't drag it across yourself: the source record (and, for photos, your photo program's catalog) needs updating with it.

**Fix.** One command does the whole correction. Preview it first:

```
fha process refile s-xxxxxxxxxx --to photos --dest 1880s --dry-run
fha process refile s-xxxxxxxxxx --to photos --dest 1880s
```

`--dest` names the folder in your photo library where it belongs; that choice is always yours. Leave it off and the photo goes into `_from-archive`, the folder kept for photos the archive files, to sort from there. Going the other way (`--to documents`), it asks first, because your photo program (Lightroom, say) will show the photo as missing afterward. Remove it from the catalog yourself; the tools never touch the catalog. Either way the file is renamed the way its new place expects, the source record is updated, and a dated note records the move. Afterward, run `fha photoindex`.

Moving files around within the documents or photos folder is a different thing: do that freely and see [I reorganized my documents or photos folder](#i-reorganized-my-documents-or-photos-folder).

---

## The computer went off while my scans were being filed

**What happened.** The scans filed before that are in the archive, and the ones after it are still in your inbox. Only the one that was being filed can be half done: the scan itself in `inbox/processed/`, a copy of it in your library, and no record yet.

**Fix.** Run `fha doctor`. It names that scan and the command that puts it back, such as `fha undo 412`. Run that one, and on your yes the scan is in your inbox again as it was, with its notes and its back. The scans filed before it stay filed. Then run your first command again, and it files the rest. It's the same for one scan or one folder that you filed by itself, and when you closed the window in the middle.

The answer may name a copy of the photo in `.cache/undo/earlier`. You need that only if you had already written something into the photo in your library, a caption for instance.

You don't have to remember any of this: `fha process` names the scan and the command too, until you have done it. Until then nothing of that scan is filed, so its back never becomes a source of its own.

If `fha undo` says that a photo may be damaged, see the next section.

---

## A file beside my photo ends in `_exiftool_tmp`

**What happened.** The computer went off, or a window was closed, while a keyword or a caption was being written into the photo. The new photo is written to a second file first (`farm.jpg_exiftool_tmp`) and then copied over the old one. Cut off during that copy, the photo itself is damaged. So fha changes neither, and says so when you next use that photo.

**Fix.** fha keeps each photo as it was until the writing into it is over. Run `fha undo --list` and look for the change that was cut off (it's marked "cut short"). `fha undo` with its number puts the photo back as it was, and then you can do again what you were doing.

If there is no such change, another program may have been writing into the photo, or it was too long ago. Then look at the two files yourself. If fha says that they are the same, the copy was finished: delete the file that ends in `_exiftool_tmp`. Otherwise don't delete it before you have looked at both:

1. Copy it out of the archive, to your desktop for instance, and rename that copy to the photo's own name, `farm.jpg`.
2. Look at the copy and the photo side by side. Both may open, so look at the lower part of the picture (in a PDF, the last pages). Grey, smeared or missing means that one is damaged.
3. If the photo is the damaged one, put the good copy in its place.
4. Move the file that ends in `_exiftool_tmp` out of the archive too, and do again what you were doing.

If neither is whole, take the photo from your backup, or from the folder `originals_backup:` names in `fha.yaml` if you set one: it holds each photo as it was before fha first wrote into it.

---

## I edited a record and now something's broken (bad YAML)

**What happened.** The top of each record is structured text called YAML. A stray quote, a tab or a missing colon can make a record unreadable. It's easy to do and easy to undo.

**Fix.** Ask: *"Lint my archive and help me fix the errors."* (Or run `fha lint`.) It names the exact file and line. Open that file in a plain text editor, fix the spot it names and save. (`fha doctor` includes a lint summary, so it flags this too.) If you can't see what's wrong, paste the error to the assistant. Still stuck? Undo your edit from a backup or with git; see [Undoing a change](#undoing-a-change).

---

## A date won't take, or it gets rejected

**What happened.** Dates are written in a form that can hold uncertainty, so "about 1880" is a valid date (`1880~`). A typo like `18800`, or `March 1871` written out in words, doesn't fit that form.

**Fix.** Tell the assistant the date in plain words (*"about 1880," "the 1880s," "February or March 1871"*) and let it write the formal version. The table is on the [cheat sheet](CHEATSHEET.md#how-to-write-an-uncertain-date). You never have to learn the codes.

---

## The AI misread a document

**What happened.** The assistant *drafts* facts, and sometimes it misreads faded handwriting or a poor scan. That's expected, and it's why nothing it produces is a fact until you approve it.

**Fix.** Tell it: *"That birth year is wrong, it's 1898, not 1893,"* or *"reject that place, the document doesn't say that."* A corrected fact keeps its source. A rejected one is marked rejected rather than deleted, so there's a record of the decision.

---

## I accepted a claim by mistake

**What happened.** You marked a suggested fact as **accepted**, but it shouldn't be.

**Fix.** Tell the assistant: *"Undo that claim, I'm not sure about it yet"* (it goes back to suggested, dated today), or *"reject the death-date claim on that source."* A claim's review status can move backward; it doesn't have to be erased. To throw away the whole edit instead, see [Undoing a change](#undoing-a-change).

---

## Two records turned out to be the same person

**What happened.** You researched "John Hartley" twice before realizing they're one man, and now he has two `p-` records.

**Fix.** Tell the assistant: *"These two people are the same, merge them,"* and name the two records. It walks you through the merge: one record is kept, the other's claims, sources and relationships move onto it, and the old ID is left pointing at the new one so nothing that linked to it breaks. Review the result before you accept it. Let the assistant do this rather than editing the two files by hand.

**If the merge was the mistake.** The old record, whose file name now starts with `MERGED-INTO-`, lists everything the merge moved under `merge_moved:`: which claims were his, which named both men, and each line and link it changed. Tell the assistant: *"That merge was wrong, take it apart."* It shows you first what goes back where (`fha confirm unmerge p-… --dry-run`, with the ID of the old record), and on your yes both people have their own facts and their own record again. You can do this weeks later. The assistant lists the facts and records about the man you kept that were added since the merge, and asks whose each one is. What you say is the other man's goes to him, and the rest stays. A family tie the tools wrote from a fact that goes back goes with that fact; one you typed or changed yourself stays, and is named for you to check. When you have changed one of the listed lines since the merge, your line stays as you wrote it, and you are shown how it read before the merge, what the merge wrote and how it reads now, with what to do if it is the other man's. The command changes nothing at all when a fact or a list named both men and its lines have changed or moved, because then nothing says which line was whose. When another merge came on top of it, it says which merge to take apart first. When another merge was made the same day and one of the lines has changed, it cannot tell your change from that merge's, so it changes nothing, shows you the lines and names the other merge. A merge with no `merge_moved:` list on the old record is taken apart with `fha person split` on the record you kept: you name the facts that were the other man's, the assistant shows you the plan, and it makes the change on your yes.

**Not sure they are one man?** Run `fha compare P-… P-…` with both IDs, or ask the assistant *"are these the same person?"* It sets the two side by side: first what cannot both be true of one person, then what the records agree on, then what only one of them has. If they turn out to be two men, the last line gives the command that notes it, and the report stops offering them as one.

---

## The same document was filed twice

**What happened.** One record became two sources: an index entry and the document it indexes, the same record saved from two websites, or a better scan processed on its own before anyone noticed.

**Fix.** Tell the assistant: *"These two sources are the same record, merge them,"* and say which one to keep. It runs `fha source merge <keep> <other> --dry-run` first and shows you what will move, then merges on your yes. The other source's files join the kept one (documents are renamed for it; photos keep their names and only the hidden source tag inside them changes), its facts and notes move over, and its record file is removed. Its old ID still finds the kept source, so nothing that linked to it breaks, and the kept record notes what was merged and when. If the two sources' accepted facts are about different people, the merge is refused: check that they really are the same record. Pages of one book are the exception. Say they are the same book, and it runs the merge with `--same-book`, which marks each picture and fact with its page number.

---

## A record turned out to be someone else's

**What happened.** You filed a census page or a newspaper notice for Thomas, and it proves to be another Thomas's, no relation. Its facts are on his page, and his life story may cite it.

**Fix.** Tell the assistant: *"That census page is another man's, take it out,"* or run `fha set-aside S-… --alone --reason "another man's page"`. It writes nothing yet. It shows which facts and family ties no other record gives as fully, with what the nearest other record says instead, so you see what each page would lose, then every place that mentions the record and what happens there: a citation comes out of its sentence, which you see as it will read, with how many records are still behind it; any other link becomes plain words; and an entry in a list comes off. A question you marked answered from it is named too, for you to open again if the answer went with it. If his portrait is a photo from that record, it comes off his page, unless another record has the same photo. The photo itself is never changed, so one that carries his code still counts as a photo of him, and the plan gives you the command that takes the code off. Add `--apply` to do it. The record and its files move to a dated folder, everyone it names stays, and `fha set-aside --undo` with that folder's name puts everything back.

If another record in the archive has the same photo or document, the plan names that record first, with the command that joins the two. When they are two records of one thing, that is the better way: every link and caption stays.

If only one fact on the record is wrong, leave the record in and reject that fact instead: [I accepted a claim by mistake](#i-accepted-a-claim-by-mistake).

---

## My GEDCOM won't import, or the imported tree isn't showing up

**It refuses the file.** `fha gedcom import` reads modern (UTF-8) GEDCOM files. If it says the file is **ANSEL** or **UTF-16**, it came from an older program: open the file in that program, export or save it again as UTF-8 (Ancestry's downloads already are), and run the import again. If it says the file was **already imported**, it's stopping you from adding the same tree twice. If you've downloaded a newer copy of your tree since, run the import on that file: it shows a plan of only what changed since the earlier download (new people, new statements, and anything the newer file says differently). Run it again with `--apply` and only those are added. Nothing you reviewed or edited is changed, and anything that disagrees with what you had becomes an open question for you.

**It says some people were "not matched for certain".** The newer file gave them a different record number, or a different name at the same number, so the tools can't be sure who they are and add nothing for them. If the plan names one likely person for each and you agree, run the same command with `--confirm-matches`: it shows the list and asks for your yes.

**It imported, but trees and timelines look empty.** Everything from a GEDCOM arrives as *suggested* facts, and the family tree, timelines and exports only show facts you've accepted. Your people are all there (look in `people/stubs/`, each with the birth and death dates your tree carried), and the statements wait in the review queue (`fha report` shows them). Review them a family at a time (*"review the claims about Grandma Rose"*) and the tree fills in as you accept. You never have to review them all.

---

## My photos or documents drive is offline

**What happened.** Your `fha.yaml` points the archive at an external drive or a network folder that isn't plugged in or connected. The text records are fine; the tools just can't reach the files they describe.

**Fix.** Plug the drive back in (on a Mac, check that it shows under `/Volumes`; on Windows, that it has its usual drive letter). Run `fha doctor`: it checks that every folder named in `fha.yaml` can be reached and tells you which one can't. If the drive's letter or path changed, update the path in `fha.yaml` to match, always with forward slashes, even on Windows. Your records were never on that drive, so nothing was lost.

---

## Building the website failed, or the site has no photos

**What happened.** Building the family website (`fha site`) needs a free helper called Jinja2, and photos in the shareable version need a second one called Pillow. If a message says the site needs Jinja2, it isn't installed. If the site builds but no photos show up in the shareable version, Pillow is missing.

**Fix.** Run `fha doctor`; near the top it reports both, with the exact install command. Both are in the tools' requirements file, so this installs them in one go from inside your archive folder:

```
python -m pip install -r .fha/tools/requirements.txt
```

(In your copy of the project, the file is `tools/requirements.txt`.) The website is rebuilt from your records each time, so nothing in your archive changed. Without Pillow the shareable site leaves photos out rather than copying the originals, so a photo's hidden location data never ends up in something you give a relative.

---

## The install says the archive already has the tools

**What happened.** `fha install` is the first-time setup: it copies the tools, the rule documents and the manual into a new archive folder and stamps it. Run a second time on the same folder, it stops ("already has the plaintext tools installed") so it can't overwrite an archive you've been working in.

**Fix.** To start fresh, run `fha install` from your copy of the project and name a folder that doesn't exist yet; it creates it. To get the newest tools into an archive you already have, use `fha update-tools` instead (next section). If `install` says Python is too old, install Python 3.14 or later from python.org. If it warns that exiftool is missing, install still finishes, and the photo features work once you add exiftool from exiftool.org. Install works from an unzipped download too, with no GitHub account; use `--repo` to name the folder that contains `manifest.json`.

---

## After updating the tools, there's a .plaintext-backup folder

**What happened.** `fha update-tools` brings in new tools without overwriting your work. If you had edited one of the tool or rule files, it moved *your* version into `.plaintext-backup/{date}/` before putting in the new one, and told you so. A file the project retired goes there too. Nothing is deleted.

**Fix.** Nothing is required; the new tools are already working. When you have a moment, open the backed-up file beside the current one, copy over any change of yours you want to keep, then delete the `.plaintext-backup` folder. `fha doctor` reminds you it's there until you do. (`fha.yaml` and `places.yaml` are never touched by an update, so your photo locations and place list stay as you left them.) If `update-tools` says it can't find your tools, add `--repo PATH` naming the folder that holds `manifest.json`. If it says "this does not look like an archive," run it from inside your archive folder. The full steps are in [UPDATING.md](UPDATING.md).

---

## I reorganized my documents or photos folder

**What happened.** You moved filed documents or photos into new folders, which is fine. Each source record remembers where its files were, so `fha lint` reports files it can't find ("Inventory file not found on disk").

**Fix.** One command re-links them. Preview first:

```
fha reconcile --dry-run --with-exif   # preview what will be re-linked
fha reconcile --with-exif             # apply, then run fha index and fha photoindex
```

A filed document carries its ID in its file name, so it's found wherever you put it. A photo is re-linked only when the match is certain: exactly one photo with the same file name, carrying the source ID written inside it when it was processed. `--with-exif` lets reconcile read that ID out of photos the photo index hasn't seen yet; it needs exiftool (`fha doctor` checks). If you ran `fha photoindex` after moving the photos, plain `fha reconcile` is enough. The checker's message tells you which applies to your archive.

Anything less certain is listed rather than guessed, for example two copies with the same name, or a photo renamed along the way:

```
portrait.md: 'photos/portrait.jpg' is missing from disk and was not re-tied.
Possible matches, most likely first: ... Edit the `file: photos/portrait.jpg` line ...
```

Look at the photos it lists, then edit that `file:` line to point at the right one. If it finds no candidate, the photo has left the photos folder (or sits in a folder `photos_ignore:` skips): bring it back, or note in the record that it's lost. For documents, "in more than one place" means two copies of the same file: move or rename the extra one and run it again.

---

## Loose files at the top of my documents folder

**What happened.** The tools file each new document into a folder for its type, and a record with two or more files into a folder of its own. Files can still end up loose: ones processed by an older version of the tools, ones left behind in the old type's folder when a record's type was changed, ones dropped in by hand, or ones brought over from another archive.

**Fix.** Ask the assistant to tidy them up, or run `fha reorganize`. It proposes the whole tidy-up at once and shows you the plan first, changing nothing; add `--apply` to do it (it asks you to confirm). A record with two or more files gets a folder of its own, named after the record. It only moves files sitting loose, at the top of the documents folder or directly in a type folder, and a record's own folder left in the old type's folder after its type was changed (the empty folder is then removed). Anything you've put in a folder of your own is left alone. The record's type decides where its folder lives: if you drag a record's folder into another type's folder, the next tidy-up moves it back, so change the record's type instead. A file several records share stays where it is, and nothing is ever written over: if a file with the same name is already where one would go, that one is skipped and named. Each record's list of files is updated in the same step as the move, so nothing points at the wrong place. Photos are never moved.

---

## A change I made (or the assistant made) has vanished

**What happened.** Two editors saved the same file. The `fha` commands wait for each other, but they can't see a file you have open in an editor, or another computer. If your archive folder syncs continuously (Dropbox, iCloud Drive, OneDrive) and a sync happened in the middle of a save, or an assistant was working while you hand-edited the same files, whichever save came last replaced the other without warning. Nothing is damaged (it's still plain text you can open), but the earlier edit is gone. With one person at one keyboard this is unlikely; with a syncing folder or a second editor working at the same time it's much more likely.

**Fix.** If an `fha` command wrote over it, `fha undo` puts the file back. Otherwise restore the missing edit from your latest `fha backup` zip or from git (see [Undoing a change](#undoing-a-change)), then make it again. To prevent it, finish one session, yours or the assistant's, before starting the next, and if the folder is in Dropbox, iCloud or OneDrive, pause syncing (or don't open the folder on a second device) while you work. Nothing watches for this in the background, so the habit is the protection.

---

## A command says another fha command is still working

**What happened.** Only one command at a time may change your records, so that no edit is lost. The one that waits says which one is at work and since when, and starts by itself when that is done. In a big archive that can take minutes, so it says once a minute that it still waits. A long one, such as filing hundreds of scans, lets the others in between two scans, so yours has to wait only a few seconds for that. Yours stops, without having changed anything, only when the other one has been waiting for an answer for over a minute, because nobody may be there to give it. A button in the workbench always answers after a minute.

**Fix.** Usually nothing: let it wait, or press Ctrl+C and run it again later. In the workbench, press "Try again" later: what you typed is still there. If the message says that the other command is waiting for an answer, find the window where it asks and answer it there, then run yours again. If you can't find that window, close the ones you don't need: a command that is closed lets go at once. If the other command hangs (it started long ago, and nothing happens in its window), press Ctrl+C there. When it has no window, use the command that the message gives you to end it. After that, `fha undo` puts back what it left half done.

---

## Undoing a change

**What a command just did.** A command that changed something ends with the line that takes it back, such as `To undo: .\fha undo 412`. Copy what comes after the colon and run it, or tell the assistant *"undo that"*. In the workbench that line is at the foot of the page after each change. `fha undo` by itself takes back the last change. It shows what that change did and what happens to each file, and asks before it does anything. Run it again to go back one more. `fha undo --list` shows the last 20 changes with their numbers, `fha undo 412` takes back number 412, and `fha undo --redo` makes the change again that you just took back. What you did in the workbench counts too, and so does a command that was cut off half way, by a power cut or a closed window (`fha doctor` tells you when the last one was). After a power cut it may not know what a record said before the last two seconds: that record is whole, and `fha undo` names it for you to look at. A command that stops half way with an error tells you itself which `fha undo` puts back what it had changed.

Every file goes back, or none does. If you've changed one of them since, `fha undo` leaves everything alone, names that file and says where its earlier text is, so you can copy from it. If a newer command changed it, `fha undo` lists what to take back first. What you wrote with those commands goes too, so copy the words you want to keep out of the records that it names before you start. If you've moved or renamed one, it says where that one is now: move it back, then run the undo again. If you've deleted one that the command had made, it names that one and puts the rest back. If you've deleted a scan from `inbox/processed/` since it was filed, it says where you may get that back from. It only knows what `fha` commands did, not what you typed in an editor, and only the recent ones: the last 50, and any from the last 30 days. For anything else, use one of these.

**Without git.** Restore the file (or the whole folder) from your latest backup zip, the one `fha backup` writes into the folder beside your archive (and that [SETUP_FROM_ZIP](SETUP_FROM_ZIP.md#backups) suggests you also copy to a separate drive or cloud folder). Unzip it somewhere handy and copy the good version over the broken one. Run `fha backup` before any big editing session and you'll always have a version to go back to; `fha doctor` tells you how long it's been.

**With git.** Ask the assistant to "show me what changed and undo my last edit," or run `git restore <file>` to drop changes you haven't committed (or `git revert` a bad commit). Git keeps the full history, so any earlier version can be recovered.

**A text you don't want kept.** So that a change can be taken back, fha keeps the text that a record had before it, also of a record you've deleted since, for as long as that change is among the last 50 or less than 30 days old. No command removes a single one. To be rid of them all, run `fha doctor` and settle anything it says was cut off, then delete the folder `.cache/undo` in your archive. Your records stay as they are, but `fha undo` can't take back anything from before that. Your backups and git may still hold the text too.

---

## fha backup refused the folder I pointed it at

**What happened.** The backup was aimed at a folder *inside* your archive (or inside your photo or document folders). A zip stored there would be swept into the next backup, and the backups would keep growing, so the command refuses.

**Fix.** Point it somewhere outside: `fha backup --to D:/ArchiveBackups`, or leave out `--to` and let it use the folder it creates beside your archive. To make your choice permanent, put it in `fha.yaml`:

```yaml
backup:
  path: D:/ArchiveBackups
```

---

## A backup failed partway

**What happened.** `fha backup` couldn't finish writing the zip, or the finished zip failed its check. A full disk or a file another program has open are the usual causes. The half-written zip has already been deleted, so there's nothing to clean up.

**Fix.** Read the message; it names the cause. Free up disk space (or close the program holding a file open, or pick a different `--to` folder), then run `fha backup` again. Backup only reads your archive, so the archive itself wasn't touched.

---

*Still stuck after `fha doctor`? Paste its full output to the assistant; it's written for the assistant to read and act on.*
