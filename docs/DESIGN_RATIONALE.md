# Design rationale

Why the archive is shaped the way it is.

`SPEC.md` says what the rules are. This document says why, and which alternatives it turns down. It is written for a later maintainer who wants to know what a rule protects before changing it.

Each topic has three parts: the rule, why, and what was rejected. When this document and `SPEC.md` disagree, `SPEC.md` wins and this document is out of date.

Contents:

1. Files, not a database
2. Scope: what Plaintext is not
3. The relationship model
4. Status, confidence, and the research ladder
5. The derivation principle
6. Events earn a record; organizations stay values
7. Ideas turned down: fixity checksums, privacy tiers, source-debt IDs
8. The workbench: a local browser page
9. Capture: one record, on the user's click
10. Working in Obsidian
11. Geocoding: one table, one yes
12. Merging two sources
13. Linking place text: the hierarchy rule
14. One vendored D3 for interactive charts
15. Dates that cannot all be true
16. Search links on the workbench person page
17. Sounds-alike search
18. Site search: a script, not a data file
19. Calendar conversion is a tool
20. The tree fades a weak line, from the tie outward
21. Importing a newer download of the same tree
22. Surname pages: feminine forms join only when the masculine form is there
23. A recording plays on the shared site only on an explicit yes
24. The family map draws its own outline
25. A journey stop is ordered by the middle of its date and prints the years it states
26. A family in the tree data is its parent pair
27. Every tree sits in one frame that never catches the page's scroll
28. Records to get: one hand-kept list, and the index entries computed
29. A newspaper names its paper in a field of its own
30. Who shares records: left out, not greyed out
31. The family tree's step-family comes from the parent ties
32. New photos go into one folder of the library
33. A person with no photo gets a drawn picture, chosen from the ID
34. Drawn symbols mark the kind of page, record and event
35. The shared site writes dates in words

---

## 1. Files, not a database

**The rule.** The archive is a folder of plain files: Markdown records with YAML at the top, a YAML place list, and the original scans, photos and recordings. The files are the record. The search index is a SQLite file under `.cache/`, rebuilt from the files whenever it is stale. Delete it and nothing is lost.

**Why.** For most of the history of genealogy, research lived in filing cabinets, and anyone could open the drawer. No login, no subscription, no schema migration. A century later a descendant could still pull the folder and read it. Software keeps losing that: when a program goes away, the research inside it can go too. So the files must work with no tools at all, by hand, and every tool is a replaceable convenience laid on top.

**The archive test.** Every tool that touches the archive must pass six checks:

1. **Originals untouched.** The tool never turns a scan, photo or recording into a lossy copy and keeps the copy instead. The picture is the evidence.
2. **Rebuildable.** Anything it generates can be rebuilt from the files.
3. **Links to stable IDs**, or at least does not block adding them later.
4. **Plain export.** No knowledge is trapped in a store only the tool can read.
5. **Privacy-aware.** It respects the `living` and `restricted` flags.
6. **Disposable.** If the tool dies, the archive survives without it.

A tool that fails 1, 2 or 6 may never own part of the archive itself. It may still serve as an editor, an index, or a way to publish. The short form of the test: can data get in and out with a small script, or does the tool want to be the center?

The same test explains why IDs are random and need no registry (`SPEC.md` §10). Sequential IDs would need a counter kept somewhere, and that counter would be a database the archive depends on. With random IDs the archive itself is the registry: walk the files and you have every ID in use.

**Rejected.**

- **A database-first genealogy program as the core** (Gramps Web, webtrees). These keep the truth in a database behind a web server. That is the exact inverse of files as the truth. Adopting one would replace the archive, not serve it. Their page layouts are still useful references, and a GEDCOM export can feed one if a family ever wants a hosted tree.
- **A hosted AI notebook as the working model** (NotebookLM). It is not self-hosted, not files-first, and offers no durable export of the reasoning. At most it is a reading aid, never part of the archive.
- **A converter that turns everything into Markdown.** Converting a web page or a transcript to clean text is useful. Converting a scan or a photo is not: for documents and photos the image is the evidence, so a text conversion fails check 1.
- **A prompt-first research system with no claim records.** Several projects keep genealogy in Markdown and drive an AI with good research prompts. They are useful playbooks for how to search. But without a claim record, a status and an index, they cannot keep an AI's suggestion apart from a fact a person checked, and "every fact traces to a source" stays a habit rather than a rule the tools enforce.

The AI working environment follows the same rule. One agent harness is the current choice, but nothing in the archive depends on it: the agent instructions (`AGENTS.md`) and skills are open text files, and switching harness is meant to cost an afternoon.

---

## 2. Scope: what Plaintext is not

**The rule.** Plaintext is the home for the evidence you find and the memory of what you have already searched. It files records, keeps them traceable, and lets an AI help with the labor of reading what you have already captured.

It is **not a record finder.** It does not search Ancestry, FamilySearch or any other site for you. It does not offer "hints" pointing at other people's trees or records. The connections it suggests come only from your own archive (two people who keep turning up in the same sources, a place named the same way in many claims), and each one waits for your yes or no.

It is **not a DNA match workbench.** It stores DNA *conclusions*, as claims and proof arguments, always kept private. Match lists, shared centimorgans and triangulation belong in the tools built for them.

It does **not restore or colorize photos.** Tools never alter pixels.

It is **not a website builder.** `fha site` renders the archive as a static snapshot that can be rebuilt at any time. Every customization is a plain file a person can edit in a text editor (`custom.css`, `notes/home.md`, the `site:` block in `fha.yaml`), and the generator never reads the HTML it wrote, so the same inputs always give the same site. A hand-edited page is folded back into those files by the edit-site-page skill rather than by the generator.

**Why.** A blind sample of about 3,000 posts from a large online genealogy forum, gathered with no search terms, sorted like this:

| What the post wanted | Share |
|---|---|
| Help finding, getting or reading a record (a brick wall, a transcription, a DNA match) | about 69% |
| Mentioned an unusual family situation (adoption, misattributed parentage, naming, several marriages) | about 5% |
| Asked how to *record* or represent something | about 0.2% |

Most of what genealogists struggle with is the labor of research, and the big record sites already exist to do the finding. Plaintext deliberately does not compete there.

What the sample does show Plaintext answering well: the dated research log, which records empty searches so a dead collection is not searched again; name variants and birth surnames; two people with the same name kept apart by ID; and conflicting records kept as a citable state rather than a mistake to hide.

The small 5% still shapes the data model. It is where the relationship nature field (topic 3), the enslaver and enslaved relationship types, the translation file role, the "left out by request" privacy marker, and the rule for one person who sits at two places in the pedigree all come from.

**Rejected.** Logging in to record sites, paging through results, or downloading in bulk on the tool's own initiative (see topic 9). Building DNA match management. Building a search engine over other people's trees. A page builder, themes beyond `custom.css`, user-defined page types, WYSIWYG editing, plugins, or a live server for the shared site.

---

## 3. The relationship model

**The rule.** A relationship is a claim, like a birth or a residence. It lives in the record of the source that states it. The claim names the people in `persons:` and says what each one is in a `roles:` map (`child`, `parent`, `spouse`, and so on). A separate field, `subtype`, says what *kind* of bond it is: `biological` (the default), `adoptive`, `step`, `foster`, `guardian`, the surrogacy and donor kinds, `social`, and the non-family ties (`enslaver` and `enslaved-by`, `employer`, `member-of`, `friend`, `associate`, `neighbor`).

Role and nature are two different questions. The role says where the person sits ("Robert is the parent"). The nature says what kind of parent ("adoptive").

A person's record may also carry a `relationships:` list. This is a working surface, written by hand or by the tools. A *sourced* entry points at the claim that backs it, and the linter checks the two agree and that the other person's record has the mirror entry. An *unsourced* entry is marked `status: hypothesis`: a guess you are building on (topic 4). The claim is always the durable record. Delete the list and a reindex rebuilds every sourced edge from the claims.

Family trees are never stored. They are drawn from accepted relationship claims each time. The pedigree numbers (Ahnentafel) follow only genetic parent edges. Adoptive, step and foster parents are shown, clearly marked, but not numbered into the pedigree.

**Why.**

- **Two true parents are not a conflict.** Without a nature field, an adoptive father and a biological father are both just "parent". The only way to relate two such claims would be `contradicts`, which calls two true things a conflict. The same problem hits misattributed parentage (a DNA father and the father who raised the child, both real), donor conception and surrogacy. With `subtype`, each is a separate, equally valid edge.
- **Most of what you know starts as a guess.** A name an aunt mentioned, a father a DNA match implies: you know these long before you find a record. The person's `relationships:` list lets you write that down honestly, marked as a guess, and it graduates when the source turns up. This is the same pattern as the provisional `birth:` and `death:` dates on a person record.
- **Tools never rewrite a guess.** A guess is your own lines, often with a comment or a note on why you believed it. When a source proves the tie, the tools add the sourced entry beside the guess and leave the guess alone. Lint then names the leftover guess, and you fold it in yourself: delete the guess, move anything you want to keep onto the sourced entry, and keep its `hypothesis: h-…` line as the record of which working answer was settled.
- **Accepting a claim fills in the list, but only where a list is kept.** Writing the same tie by hand on two records per claim is exactly the edit that goes wrong, so `fha claim` writes the entries when you accept a relationship, marriage or birth claim, and takes the claim back out when you reject it. It never starts a list on a record that has none: once a record has a list, the linter expects it to hold every tie, so starting one would turn a single accept into a page of warnings about ties you never chose to write down.
- **A correction removes only what the tool itself wrote.** When an accepted birth turns out to be John's and not Ada's, the parents the tool wrote on Ada's record have to go. But a tie you typed yourself, long before, gains the claim when it is accepted, and would read from then on exactly like the tool's. So the two are written differently: the tool puts the claims of its own entries on one line, and under an entry of yours it lists them, one to a line. An entry goes only when it is, line for line, exactly what the tool writes. A list of claims, two lines in another order, or a name you spelled your own way means a person has been there: that entry stays, without the claim, and you are shown the command that removes it. An editor that rewrites the header can only turn the tool's form into yours, so the mistake it can cause is to keep a tie, never to lose one. An older version of the tool wrote both on one line, and nothing in a file tells those apart, so whenever an entry goes you are asked to type a tie of your own in again.
- **The claim is the unit of traceability.** Supersession, corroboration, contradiction and the index all hang off claims. Keeping relationships as claims keeps them traceable to evidence.
- **Kinship words never guess past the record.** "Half" needs both other parents recorded and different, or a source that says so; with a parent missing, the tool keeps the full word and says it may be half. A father's later wife is a stepmother only when the dates show the marriage overlapped the child's life; when they show it ended before the birth she is the father's earlier wife, when they show it began after the child died she is the father's later wife, and when they are missing or too vague ("190X") the tool says which it might be. A confident wrong word is repeated in the family as fact, and the plain chain is always available instead.
- **Blood wins over marriage.** A cousin who married into the family is told "cousin", not "brother-in-law", and an adoptive or step parent never makes anyone a blood relative. The marriage still shows on the path line. Showing both words side by side would mean ranking two different kinds of tie, and the blood word is the one a DNA match or a pedigree depends on. The exception is a husband, wife or close in-law who is also a distant cousin (beyond a first cousin, common in a deep tree): they are called a wife or a father-in-law, and the cousin tie follows ("also seventh cousin once removed"), because nobody calls their own wife a seventh cousin.
- **Roles are a fixed list, kept in the spec.** Tools build tree edges only from a closed list of roles, plus six kin synonyms (`mother` and `father` read as `parent`, and so on). Any other word (`sibling`, `godparent`, `witness`) is valid and places the person on the claim, but builds no edge. The list is not configurable per archive: a meaning stored in one archive's settings would be lost the moment a record left that archive.
- **The tool prints its guess at who is who, and never writes it.** When `fha claim` refuses a birth or a death for want of roles, it shows the whole `--role` command with the likeliest parts filled in and the names beside them, because typing p-ids into a blank command is where people give up. It stops there: which of three people was the child is the record's to say. The workbench fills the same guess into the lists beside the names, and there too nothing is written until you have seen the preview and applied it. When you give a part to somebody new and that leaves someone else with none, the first command it shows is the correction, with that person giving the part up, because the usual reason to type a part again is that it was wrong. When the record can hold both (a second parent, one more witness) the second command keeps everybody. When it cannot, there is a command for each person who could be the wrong one, since only the record can say which. No command it shows ever marries three people or gives one birth two children. The line above a command says who loses a part, and it is worked out by trying the command, never written beside it by hand: "to add the mother", over a command that also takes the father off, would be believed and pasted, and the father would be gone from the tree with nobody the wiser. The one part it writes unasked is the couple on a marriage naming two people, because that is nearly always who the two are. The exception is a record that names the bride and her father while the groom is not in the archive yet: taken for the couple, she is married to her own father in the tree, on the site and in every export. So the tool first looks at what the archive already says the two are to each other, and asks when they are parent and child, or brother and sister. With no up to date index to look in it still writes the couple, because holding up every marriage until the index is rebuilt would cost more than the rare mistake, and it says that it could not check.

**Rejected.**

- **A generated, read-only relationship list on the person record.** It could not be written by hand, and it could not hold a guess at all, since generated views show only accepted claims.
- **Making the person record the owner of relationships**, with the source as a pointer. It is the tidiest single surface, but it would weaken the claim as the unit everything else rests on.
- **Reading meaning from the order of `persons:`** ("the first person is the child"). Order is a habit, not a contract. It is too fragile for exporters and tree building. Order never carries meaning on any claim.
- **A per-archive list of roles** (see above).
- **A separate "legal" flag on adoptions.** The subtype and the claim's notes carry it for now.
- **Graduating a guess automatically**, turning it into the sourced entry when the evidence arrives. That means deleting the owner's lines, and their notes and comments go with them. Leaving the guess beside its evidence costs only one lint warning.

---

## 4. Status, confidence, and the research ladder

**The rule.** A claim has two separate dials.

- **Status** is the review state: `suggested`, then `accepted`, `disputed`, `rejected` or `superseded`. Nothing reaches `accepted` without a person's decision.
- **Confidence** is the quality of the evidence: `high`, `medium` or `low`.

A family story can be `accepted` (yes, this is what an aunt said) and `low` confidence (but it may not be what happened). Shared output shows only accepted claims, and marks the low-confidence ones.

There is no "possible" or "maybe" status. The two cases people reach for are already covered:

- "I'm building on this, but I'm not certain": `accepted` with `confidence: low`.
- "I looked at this and can't decide yet": leave it `suggested` and add the `reviewed:` date. A dated suggested claim reads "checked, still open". An undated one reads "not looked at yet".

Everything not yet proved climbs one ladder, written in one place, the question entry (`SPEC.md` §17):

1. **Question.** Something not known.
2. **Working answer.** The same entry, with a guess, the reason for it, and what would settle it. It gains an `h-` id so other records can point at it.
3. **Build on it.** A guessed relationship may go on the person's `relationships:` list marked `status: hypothesis`, so research can carry on past it. The tree and the site draw it as a guess. Exports leave it out.
4. **Settle.** A source says it (a normal claim). Or the pieces add up, and the reasoning is written as a proof-argument source that the claim cites. Or it is wrong: the guess is ruled out. Its lines leave the entry, and one dated `context:` line records `ruled out h-…` and why, so nobody makes the same guess again. The question stays open, and the next guess gets a new `h-` id. There is no "abandoned" status, because the status belongs to the question, and a wrong guess does not answer the question.

**The test between a weak source and a working answer.** If anyone or anything other than the researcher says it (a family story, an index entry, another researcher's tree), it is a source, with a low-confidence claim. If only the researcher says it, it is a working answer. A guess is never a claim, because a claim needs a source.

**Why.**

- **Review and evidence quality are different questions.** Folding them into one status list would lose one of them. A "possible" status would mix "has a person looked?" with "how good is the record?".
- **One ladder instead of five mechanisms.** Open questions, separate hypothesis records, a "needs review" status, accepted-but-low claims and guessed tree edges are the same idea. Spread across five places, a reader would have to learn five things. One entry that grows as the research does is one thing to learn.
- **An `h-` id never becomes a `c-` id.** IDs are typed for life. Settling a working answer creates a new claim from the source that proves it. Both records stay, and the claim may point back at the working answer.
- **Who can answer a question is a field on the question.** A question only a living relative can settle carries `ask:` with her name, and how much it matters carries `priority:`. A separate follow-up list for the next call drifts away from the questions it copies; a field on each entry is found with one search and closes when the question does. The human sets both, as he sets `share:`, because whom to ask and what matters most are his judgement, and neither is shared because `ask:` often names someone living.
- **Gaps a tool can compute are never written as questions.** "No birth date" or "no parents" is worked out by the tools and shown by `fha report`. A written copy would only go stale. A question is written down only when a person asks it or two claims conflict.
- **A birth year worked out from relatives stops at 1935 and rests on accepted facts only.** The report's loose-ends section can say "her husband was born in 1840 and her eldest child in 1871, so she was probably born between 1832 and 1848" and hand over the `fha person estimate` command, but a guessed birth year for someone who may be alive is the kind of detail the privacy rules keep close, so no range ending after 1935 is offered, and nobody marked `living: true`. A relative's birth counts only from an accepted claim, never a suggested claim or a provisional estimate (which may be a guess this same report offered), so a guess is never built on another guess. A relative's vague date stays a span, so "born 1840/1860" never reads as "born in 1850"; a baptism counts only as "born by then", because an adult baptism says little of age. A brother or sister with a different recorded father or mother is left out, since a half-sister from a second marriage can be twenty years younger, and the person's own records cap the range: a woman who died in 1866 was born by 1866. Relatives that disagree give no range at all; that is a lint question, not a guess to offer.

**Rejected.** A separate `needs-review` status (a dated `suggested` claim says the same thing). A "possible" or "uncertain" status. Hypotheses as a separate kind of record apart from questions.

---

## 5. The derivation principle

**The rule.** Tools derive trees, timelines, completeness and exports from claims. They follow one rule: **honor what the record actually says, refuse to guess where it is silent, and make the refusal visible.**

Some examples from `SPEC.md` §8.3:

- A birth claim gives a parent edge only when its `roles:` map names a `child` and a `parent`. With no map, it gives no parent edge, even if the claim names three people.
- A marriage claim that names exactly two people and no other roles reads as that couple, because marriage is symmetric and two people admit only one answer. Parentage is directed, so there is no such fallback for births.
- A death ends only the dead person's own marriages, never the marriage of someone else the record names.
- A role word that is plainly a misspelt derivation role (`parnet:`) is reported, not quietly treated as a description.

Each refusal is reported. The linter lists every accepted claim that names several people and yields no answer, so the owner can add the missing role.

**Why.** A false edge is read back as fact by everything downstream: the relationship calculator, the tree views, the report and the GEDCOM export. A false parent drags a whole ancestral line with it. A missing edge is merely missing. **Silence is recoverable; a false fact is not.** So the tools derive nothing they cannot read off the record, and say so.

Two refinements keep this honest:

- **A warning must be clearable.** A claim whose roles place everyone has said all its record says, and is not reported. A warning that nothing could clear short of inventing a role would teach the owner to ignore the real ones.
- **One rule, one place.** Every tool that derives an edge imports the same shared rule. A rule implemented twice drifts, and two tools then disagree about the same family.

The same ordering guides which problems get fixed first: a confident wrong answer with no error ranks above a loud failure, because the archive's whole promise is to be the trustworthy record.

**Rejected.** Guessing parentage from the order of names. Pairing off everyone a marriage record names (that would make a man his father-in-law's husband). Silent fallbacks that produce an answer when the record gave none.

### Completeness metrics

**The rule.** `fha metrics` scores each person on five checks (birth record, censuses, parents, marriage records, death) and computes them fresh every run. It counts accepted claims by default and counts suggested claims too on request (`--include-suggested`). A death is asked of everyone marked `living: false`, and of anyone whose status is unknown only once they were born more than 130 years ago. Census years are asked in each country the person's own records place them, from birth (or their first record there) to death; with no death year the check is never met.

**Why.** Accepted-only is the standard view because it matches what the archive has settled, and SPEC's own vital completeness reads it that way. The include-suggested view exists because a score that only rises when claims are accepted rewards accepting, which is the habit the review contract exists to slow down. Both views come from one engine, so neither can drift from the other. Past 130 years there is no doubt a person has died, so a missing death is a real gap; short of that, a missing death may be a living person, and asking for it would fill the list with people nobody can do anything about. `living: false` is the owner saying the person has died, so their death is owed at any age, the same rule lint W101 applies; one archive must not get two answers to that question. The census rule is deliberately simple: a person is in one census on a census night, so each year is asked only in the country their latest dated record places them in, and an emigrant is not sent back to search the country he left. Only a record that says when moves someone: a stay abroad nothing dates still shows as a gap the owner can see and judge, because a confident wrong "complete" is the worst thing this check can say, and an unknown death year means later censuses may still be out there. A move to a country with no census table does not end the old country's years, since a place ending in an abbreviation ("KS") or a name left out on purpose cannot be told from a foreign country. A place whose hierarchy stops at a U.S. state or Canadian province still names its country, read from a fixed list of full names; a name that is also a foreign country or province (Georgia, Florida, Maine, Maryland, Montana) or was its own country during the table's years (Hawaii, Newfoundland) is left off it, because each could put a census in the wrong country's table. Where records disagree, the safer reading wins: the latest of birth readings that roughly agree decides whether a death is owed (someone who may be 126 may be living), and the best-dated death decides which censuses they lived through (an exact date over a recollected one).

**Rejected.** A `living_confirmed:` date on the person record, so an owner could record when someone was last known alive. It would be a new field to maintain for a check that the 130-year rule answers without one. Inferring a person's country from free-text places: the census check reads only the place registry, and says "can't tell" rather than guess. Modelling migration beyond the dated records (reading an immigration claim's arrival, or a gap between two countries' records, as the date of a move): every rule for arrivals, returns and deaths abroad opens a new way to hide a real gap behind a "complete", and none of them can be stated in a sentence. A dated record of where the person was is evidence of that night; an inferred move date is not.

### Family rows and ages

**The rule.** A person page's timeline shows the births, marriages and deaths of parents, spouses, children and siblings that fall inside the person's recorded life, and each line says how old the person was. Nothing is stored: every row is worked out from accepted claims at build time. An age is shown only when the records pin it within one year ("5 or 6"); a wider range shows no age.

**Why.** "Her father died when she was 6" is the line a reader remembers, and the claims already hold it. Storing it would make a second copy that can go stale when a date is corrected. A vague age reads as fact: "about 9" from an "about 1840" birth is a guess wearing a number, so the page says nothing instead. The life stops at the last record, because a woman whose death nobody found did not live to 100.

**Rejected.** Using a baptism as the birth for ages (wrong for an adult baptism). Showing a living relative as a "Living Person" row: the tie itself is personal.

### One timeline line per fact

**The rule.** The private timeline view (`fha views timeline`) shows one line for each of a person's births, baptisms, deaths, burials and marriages (one per couple), folding the records that agree by `fha compare`'s rule and citing every source with a count. A record that disagrees keeps its own line. Residence and occupation records in a row that say the same thing become one span ("1870 to 1880"), and a move is the gap between two spans. Nothing is stored.

**Why.** A well-documented person's timeline ran to hundreds of lines, most of them the same birth or census seen again. Folding by the compare rule means the timeline and `fha compare` cannot disagree about whether two records are one event, and a conflict is never folded out of sight. Every source stays on the line, so nothing the owner had is lost.

**Rejected.** Folding by `corroborates:` links: in a real archive about a third of linked clusters hold records whose years cannot overlap, so the links would hide conflicts (lint W174 reports them). Storing a "move" record: no source states a move, so it would be a fact with no evidence.

### The home banner waits for the words

**The rule.** The home page's banner photo is asked for only after the page is laid out, at low priority. A screen up to 600px wide, which is every phone whatever its pixel density, takes a phone copy: the smallest copy at least 800 pixels wide and 432 tall (the banner's 9rem, 144px, least height at three times the pixels), made only when it has at most half the pixels of the usual copy, so a long thin, an upright or a small photo keeps one copy. A wider screen keeps the usual 1200px copy. The space shows a plain grey until the picture arrives.

**Why.** The banner is decoration (it carries no words and is hidden from screen readers), and fetched with the page it shares a slow phone line with the stylesheet the words wait for, which holds the first words back by about two seconds. Waiting for layout keeps the picture off the line until the stylesheet is in. The phone copy is chosen by the screen's width, since a choice by pixel density sends most phones, at three times the pixels, the full copy. It is tall enough that a long thin photo is not stretched at the banner's least height, and an ordinary photo's phone copy is under half the bytes.

**Rejected.** A stronger JPEG compression for every picture: it changes every saved picture in every archive, which then has to be made again from the originals. Leaving the banner off phones: the banner is the welcome the owner chose. Choosing the copy by pixel density (`srcset` with `sizes`): most phones take the full copy.

### One shared timeline line when records spell a name differently

**The rule.** On the shared site, two lines in a row on a person's timeline that look the same, record numbers aside, and are about the same people in the same roles are one line with each record's number. How the sentence writes the name it opens with does not keep them apart, when that name is one of the line's own people as their record gives it: "Thomas Hartley born about 1840 in New York" from one census and "Thomas E. Hartley born about 1840 in New York" from another are one line, numbered 1 and 2. This is the owner's decision. The line shows the wording of the first record that writes the person's name as the page title does, and otherwise the first record's wording. The owner's preview and the workbench keep one line per record.

**Why.** Records spell a name the way the clerk heard it, and a relative reading two lines that differ only by a middle initial sees the same fact twice. The people on the claim decide who the name means, so two different people with similar names never share a line: a name counts only when it opens the sentence and is one of that person's own recorded names as written: a first name or its capital initial, then given names or initials, each recorded word once, ending at the first surname written out. A word after the name, such as a lower-case trade that happens to be the surname, stays in the sentence. The wording shown is always one record's own, never a sentence the site put together.

**Rejected.** Matching names by how alike they look: two cousins whose names differ by one letter are two people. Rewriting the merged line with the page title's name: it would show words no record holds. Setting aside every name in the sentence: a name later in a sentence may be a parent or a witness the claim does not list, so two records naming different fathers would read as one line.

### Which record a page leads with

**The rule.** When a person's accepted records of one fact disagree, every page, chart, view and export leads with the version the records best support, counted the way "how firmly a fact is known" counts them (SPEC §8.5), with a record that fits two versions counted for both. A version that gives a date always leads one that gives only a place. The more exact date decides only between records that agree, or between versions of equal weight. The owner's ruling needs no step of its own: a record he set aside is no longer accepted.

**Why.** The headline is what a relative copies down, and it sets the years under the name, the ages and the charts. The most exact record is often the weakest: an obituary's exact day written decades later, or a family story, against two censuses that agree. The page's note on the fact still lists every version.

**Rejected.** Exactness first: it put one low-confidence record ahead of several that agree. Confidence first: tried on a real archive, it mostly swapped an exact month for a year range from the same kind of record. A proof argument as a ruling: it counts as support, and only setting a version aside settles a fact.

---

### Two places written in words can be "not compared"

**The rule.** Two places agree, disagree, or are not compared (TOOLING §7d). A pair that is not compared gets no mark on a record page, no "records differ", and no weight as support for the place. A dated record still counts toward the date, as one that gives no place does.

**Why.** "Breton County, Kansas" and "Fairview, Kans." may be one place or two, and the words do not say. A warning sends the reader looking for a conflict that may not exist, and a tick says a check was made that was not.

**Why a disagreement needs both sides to name the level.** "The records disagree" on a family page tells a relative that something is wrong, so a false one costs more than a missing mark. When a part could be a town or its county, or a name stands alone, the tools say nothing.

**Rejected.** A list of words that name buildings, to tell "Lakeside Farm" from a town: it would never be complete, and linking the claim to a registered place already settles it. Reading "Marsh" as "Marsh County" wherever it stands: many counties share a town's name, or a state's. Guessing the town's county from the registry when the record does not name a registered place: two towns of one name are common, and the owner settles that by linking the claim to its place.

## 6. Events earn a record; organizations stay values

**The rule.** An event is a claim type, and an event record is optional. An organization is a value.

- **Events.** A birth, a census, a wedding is a *claim type*, and a happening shared by several people is one claim that names them all, with a `roles:` map. When several records describe one happening (a wedding known from a license, a notice and a family bible), the owner may promote it to an **event record** (SPEC §15a): an `e-` id, a file in `events/`, its member claims and sources, and its story told once. It holds no fact of its own and is never cited as evidence.
- **Organizations.** A regiment, a lodge, an employer, a tribe is a *value* in a claim. A person's membership is a `relationship` claim with `subtype: member-of` or `employer`. The optional `value_org` field (Appendix A.5) lets views group "everyone in Company K". There is no organization record and no `org-` id.

**Why events have a record.** In a well-documented archive, about half the people with a recorded birth have more than one record of it, the most documented person's timeline runs to hundreds of lines, and the story of one wedding has to be copied onto both spouses' pages. Grouping by `corroborates:` alone is not clean enough: corroboration says two records support the same assertion, while an event's members are different assertions about one day (a license issued, the ceremony, "both of Fairview"), and real corroboration clusters mix claim types and years that cannot overlap. Many photos carry no claims at all, so an event has to be able to hold a source directly.

**Why it stays optional and holds no fact.** An event promoted the way a place is (detected, confirmed, written by a tool) keeps hand work in step with curiosity. Keeping every fact on its claims means deleting every event file loses only groupings and stories, and no tool has to reconcile two copies of a date.

**Why privacy turns on `subjects:`.** A guest list nearly always includes someone living. If any living or restricted person on an event withheld it, almost no event would ever be shared, so the event follows the prose rule (linked names anonymized) and only the people whose event it is decide whether it ships. A blank `subjects:` withholds, since silence is not a statement that the event belongs to everyone.

**The tripwire for organizations.** An organization becomes a record only when cross-referencing organizations needs more structure than a shared name in `value_org` can give.

**Rejected.** Making every event claim an event record (the born-minimal rule of SPEC §4 keeps most happenings as claims). Treating an event as a source (it would be cited as evidence it does not hold). Nested events (a long episode is a narrative linking several). An owner switch to loosen the event privacy rules (loosening later breaks nothing; tightening after a site has been shared cannot be undone). An organization object.

---

## 7. Ideas turned down: fixity checksums, privacy tiers, source-debt IDs

**The report reads a kept check.** *The rule:* `fha report` and `fha doctor` show what the last whole check found, with its age, and leave out what it said about records changed since. An archive that is checked in seconds is checked each time. *Why:* a report that takes hours is not opened in the morning, and most records have not changed since yesterday. *Rejected:* checking only the changed records again, because the checks weigh records against each other and need them all read; showing the old findings with a warning, because a gap he closed an hour ago would still be on his list; and starting the check in the background when the report asks, because he would read the report before the check is done.

**Fixity checksums in the archive.** *The rule:* the archive does not store a checksum for every file, and the linter does not check for silent corruption. *Why:* detecting bit rot or silent file changes is a preservation concern, and it belongs to the backup strategy, outside the archive format. An optional checksum check in `fha doctor` could be added later without making checksums part of the research model. Checksums are used in one place: `fha update-tools` compares them to tell which tool files the owner has customized, so an update never overwrites the owner's changes.

**Privacy tiers.** *The rule:* two flags, no tier system. `living` (`true`, `false` or `unknown`) drives redaction, and `unknown` counts as living, so a newly created person is private until someone says otherwise. `restricted` marks a source, a claim, a person, a single name or a place to keep out of what leaves the archive. On a place it hides the place: shared output names the nearest public place above it instead (the town, not the house) and gives it no page, links or map pin. A place is matched by its id or its whole written path, never by a name alone, and words the owner typed that spell no registered place print as written, since a human's typing is taken as meant. Two restricted types can never be overridden by a flag: `dna` (only with `--include-dna` on top of `--include-restricted`) and `by-request` (a person who asked to be left out). *Why:* a flag appears only where it applies, on the exact thing it protects. Uncertainty is safe by default. *Rejected:* a ladder of privacy levels, and choosable privacy modes on family packets. Public output follows one fixed rule set, and a family packet follows its own fixed rules.

**Source-debt IDs.** *The rule:* a useful sentence still waiting for its source is marked `(TODO: import source)`. The linter lists every marker. *Why:* a marked sentence is uncited, and uncited prose already reads as story or context, never fact. So the marker needs no ID. The family site leaves it out, because a relative has no use for a note to the researcher, and the owner's preview keeps it so he sees what is still owed. *Rejected:* giving each missing source its own ID to track.

---

## 8. The workbench: a local browser page

**The rule.** `fha serve` starts a small web server on the owner's own computer. It shows the archive as web pages, with a review queue and an inbox, and lets the owner make the same decisions the commands make: accept a claim, fix a date, mark someone living or dead, confirm a suggested connection.

Its rules:

- **Every button is a documented command.** The page calls the same engine the terminal command calls, and shows the command it ran. It holds no logic of its own.
- **Preview, then confirm.** Every change is shown before it is written.
- **It owns nothing.** Its only state is the folder `.cache/serve/`. Stop it, delete that folder, and nothing is lost. The static site never depends on it.
- **Local only, started by hand.** It listens only on the computer it runs on, and runs only while the owner has it open. It never starts itself, never watches files, never sweeps.
- **It is the owner's private view.** It shows what his own terminal shows: the completeness ring on every person page with what would fill each gap, and this week's family events with living relatives named, as `fha report` does. The `site:` switches are for pages other people read, so they do not apply here. A living person still gets no ring, as on every page.

**Why.** The owner this is built for is comfortable clicking around a website and does not want a terminal. Adding a note or dropping a scan into the inbox already works with a file browser. What is hard is the structured decisions, above all accepting a claim, which by hand means editing a status inside a block of YAML, the edit most likely to break a file. Those decisions are already commands. What the owner needs is a gentler door to them.

A local page served by Python's standard library has almost no upkeep: no packaging, no code signing, no app store review, no framework to chase. If it is ever abandoned, it fails cleanly. The commands, the AI and the files all still work; only a web address stops answering.

**Rejected.**

- **A desktop app (Electron, Tauri).** It buys a dock icon at the price of per-system builds, code signing, an auto-updater and a framework that moves every few months. For one maintainer that is how a convenience becomes a liability, and an abandoned app leaves users with a broken program rather than a page that stopped loading. The local server is already the backend such an app would need, so one could be added later without rework.
- **An Obsidian plugin as the main front door.** Claims sit in fenced YAML that plugins do not parse, so a plugin would have to reimplement the careful edit logic in a second language (two copies that drift) or call Python from inside Obsidian (fragile, desktop-only, two runtimes). And the owner this serves does not use Obsidian. A plugin remains possible later for people who do.
- **Turning the capture browser add-on into an editor.** A browser add-on cannot read or write the archive's files without a privileged local pipe, it would need a second copy of the claim logic, and capture happens on other people's websites while editing happens at the desk. The add-on stays an intake tool.

---

## 9. Capture: one record, on the user's click

**The rule.** `fha capture`, and the browser add-on that feeds it, turn the record page the owner is looking at into a rough source waiting in the inbox. It reads only the open page, in the owner's own logged-in session. It does not log in, page through results, or download behind a login on its own initiative. Everything it produces is a suggestion until reviewed.

Two narrow exceptions fire only on the owner's own Capture click, one record at a time: on an Ancestry image page it makes the same single download request Ancestry's own Download button makes, and on an open-standard (IIIF) archive it fetches the one full-size image, with no login.

**Why.** Capture exists to file the record you are already looking at, not to harvest a site. Fetching the one image on screen, when you click, is no different from clicking the site's own button. Bulk-download tools for such sites break when the site's private interfaces change, and they run against its terms; the one-record rule avoids both.

**How the site readers work.**

- **The browser stays simple; the Python recipe decides.** The add-on fills in only obvious hints (title, address, date). The per-site reading of a census table or an index entry happens in Python, at ingest, from the saved page. Two copies of the same parsing, one in each language, would drift apart. Where one small rule must run in both places (the record type and date hints), both copies are held to one shared table of test cases.
- **Always keep the raw page.** The page's HTML is saved in every capture. A wrong guess in the browser then costs nothing: the recipe corrects it at ingest, and the owner's own typed corrections win over both. A photo or PDF that arrives with no page is still accepted, because the file is the evidence; no recipe runs on it, so its details are only what came with it.
- **Field labels are not people.** Sites lay out records as label and value. Without a guard, labels like "Birth Date" end up in the list of names. One shared guard keeps them out for every site.
- **Sites fall into tiers.** Pages that publish standard metadata need only a light recipe. The big record sites, which build their pages in script with no metadata, need table readers. Public archives using the IIIF image standard are the easiest and cleanest.
- **Never claim a better copy than you have.** A screenshot is labelled provisional. A citation with no file is labelled "held elsewhere". A saved page says it is a copy of the page, not the original record. A site's own index of a record is filed as site data, never as a transcript.
- **Searchable is not the same as transcribed.** `fha find --text` reads a saved page by what it shows and a site's data by its values, so a name on the page is found. Beside a record image, neither counts as the record's own words: lint keeps asking for a transcript of the image, because the site's index is the site's reading, and a misreading there would otherwise pass as evidence. Site data alone is the same. A source that is only a saved page has no picture behind it to read, and the search already reads the page, so it is not sent to the backlog. A family tree exported as a GEDCOM is the evidence itself, so it counts as its own words too.
- **Do not invent what the page does not say.** A memorial site gives a death date but no burial date; capture does not make one up. A volunteer's compilation is filed as a website, a derivative source, not as a vital record, so its claims do not default to high confidence.
- **Image tiles only when there is no other way.** Where a site hands over the assembled full image, stitching tiles is rejected: it is heavier and more plainly working around the site. It is used only where the site offers no full-size image, one tile at a time, slowing down when the site asks.
- **Nothing is thrown away.** Ingested bundles move to a holding folder; they are never deleted by the tool.

**Rejected.** Bulk or automated downloading. Logging in for the user. Per-site parsing in the browser. A capture that writes a finished record rather than a stub for review. Counting a saved page or a site's data as the transcript of a record image filed beside it. Asking for a transcript of a saved page that is the whole of a source.

---

## 10. Working in Obsidian

**The rule.** An archive is an Obsidian vault as it stands: Markdown files, YAML frontmatter, and `[[ ]]` links. Point Obsidian at the folder and it opens, with no import. Links are written `[[id|Name]]`: the double brackets mark a link in any editor, the ID inside keeps the link stable across renames, and the name after the bar is only for display. The tools resolve a link by ID, by file name (a record's file name ends in its ID, which is what the tools read, so a link left with an old file name still resolves), or by name through each record's `aliases:`. Obsidian resolves a link by file name only, so it shows an ID link as unresolved; the file name ends in the ID, so searching the ID finds the record. Each person's `aliases:` lists their ID, name and public other names (variants, nicknames, birth and married names), which Obsidian offers while you type `[[`; picking one writes a link to the file, which Obsidian follows.

**Obsidian link mode.** `links: obsidian` in `fha.yaml` makes the tools write a link's target as the record's file name, which ends in its ID, so Obsidian follows it and the tools still read the ID. It is opt-in because the ID form is the shorter, plainer text in any other editor, and an archive that never opens Obsidian gains nothing from long file names in its prose. A source link shows its ID (`[[letter_s-…|s-…]]`), so a citation still reads as one; a claim link names its source's file at `#Claims` with the claim ID as the display, because a claim has no file and all of a source's claims share one YAML fence, where a per-claim block link would mean one fence per claim. Links inside a fence stay in the ID form, since Obsidian follows none there. A place link names its place note, one generated file per place that `fha views places` writes from places.yaml in this mode, because Obsidian's graph and backlinks work per file: each place is one node, and its backlinks pane lists what mentions it, which is why the note carries no people or sources list of its own. The note is a view, never read back, so places.yaml stays the single record and a rename is followed by regenerating rather than by editing two files. A single generated `places.md` with one `^l-…` block per place was set aside: it would make every place one graph node and lose the per-place backlinks. A verb that renames a record file rewrites the links to that record in the same run, because in this mode a stale file name is a link Obsidian can no longer follow; it runs the rewrite normalize-links runs, limited to the renamed record, so the two never disagree. An `![[…]]` embed of a record is a link like any other, since its file name names the record and goes stale the same way; an embed of a picture or other file ends in a file extension rather than an ID, which is how the tools tell the two apart without a list of file types. A source embed written by ID (`![[s-…|caption]]`) is the one record embed left in the ID form: it is how a photo goes into the writing for the family site, which reads the ID, and an owner who wrote it that way meant the picture, not the source's note. *Rejected:* naming files by bare ID (unreadable folders), and a community plugin that resolves aliases (load-bearing behaviour in a third-party plugin, against SPEC §2).

Claims sit in a fenced YAML block under `## Claims` in their source's record.

**Why the fence.** A claim belongs beside the evidence it rests on, in that source's own file. An unfenced YAML list renders as garbled Markdown, so the claims block is fenced to stay readable in any viewer.

**What the fence costs.** Obsidian's query plugins (Dataview, Bases) read frontmatter, not the inside of a fenced block, so they cannot query claims. Claims are queried through the `fha` tools and the index instead. The person record's frontmatter (the `relationships:` list, flags such as `living:` and `tier:`, and any estimated `birth:`/`death:`) is ordinary frontmatter and answers the common questions ("everyone whose living status is unknown"). Sourced vitals are claims, so they are queried through the tools. In the tools a link to a single claim resolves to its source's record, not the claim itself.

Other limits:

- Two people with the same name both appear in Obsidian's `[[` list under that name, told apart only by their file names. `fha lint` reports the clash; a shared name is then pinned to its ID.
- With a couple of thousand people, the global graph is an unreadable tangle, as in any large vault. The useful view is the local graph around one person.
- The privacy flags protect what the tools export. Publishing or syncing the raw vault to a public place bypasses them.
- On a phone the archive is for reading and jotting. Processing happens at the desk.

**Rejected.**

- **Name-only links.** A link by name breaks when the name changes and is ambiguous when two people share it. The ID inside the brackets fixes both.
- **A generated "claim mirror" note** that copies claims into queryable frontmatter. It would duplicate every claim and add a file to keep in sync, and the person frontmatter already answers the common questions.
- **Making Obsidian, or any one editor, required.** It is one good way to read and write the files. The archive works the same in a plain text editor.

---

## 11. Geocoding: one table, one yes

**The rule.** `fha places geocode` fills in coordinates from GeoNames, the free world gazetteer, saved once into `.cache/geonames/` (only the countries the registry names). It proposes a match only when exactly one GeoNames entry fits every part of the place's hierarchy, shows every proposal in one table, and asks once. A yes writes them all in one rewrite of `places.yaml`. A match also fills in a missing county, state or country, but never changes words already in the hierarchy. A place that could be more than one entry is listed with the exact command that settles each candidate. A country, state or historic region gets no coordinates at all: it is specific enough as it is. A state that is also a city (Berlin, Hamburg, New York) is the city. Churches and cemeteries are matched too, but only when their town, county and state agree, and never in place of a town of the same name.

**Why.** Coordinates anchor a place's identity, so a human still says yes before any are written. One question per place made a registry of a few hundred places a few hundred prompts, so it was never run. A table read once and answered once is a real review, and the all-or-nothing write means a refused or failed run leaves the registry as it was. Matching on the whole hierarchy, not the name alone, is what makes the single yes safe: two towns called Fairview stay a question for the human, never a guess. Per-country dumps carry the villages, counties and states a genealogist names, where a list of large cities carries only cities; downloading only the named countries keeps the download small.

**Rejected.**

- **Filling the hierarchy of a place in with no question, since its coordinates are his.** The nearest town can lie across a county line, so he sees the town and the distance and says yes.
- **Rewriting a second spelling of a county when lint finds one.** Which name to use is his choice (SPEC §2, principle 6). Lint counts the uses, and a new place is held until he picks.
- **A live geocoding API.** It needs the network on every run, rate limits and accounts, and its answers change over time. A saved dump answers the same way every run, offline.
- **The worldwide `allCountries` dump.** Hundreds of megabytes to download, and over a gigabyte unpacked, for an archive that names a handful of countries.
- **Writing coordinates when `fha confirm place` mints a place.** Its yes is about the claims and the name, not coordinates the tool inferred. It names the geocode command to run next, so the coordinates get their own table and yes.
- **Guessing between candidates** (largest population, nearest to other places). A confident wrong pin is worse than an empty one the human can fill with one command. For the same reason a place that names no country is never a confident match, even when one entry fits.
- **A pin for every place.** A country or a region like Prussia has no one point that means it; a pin in its middle would look precise and say nothing.

---

## 12. Merging two sources

**The rule.** When two source records prove to be one piece of evidence, `fha source merge` folds one into the other. The kept record takes the other's files, claims (ids unchanged), notes and links, keeps its id in `aliases:`, and records what moved in `merged_from:`; the other record file is removed. The merge is refused when both records hold accepted claims and no person is named in both.

**Why.** An index entry and the document it indexes are one source, and so are two captures of one record, so a merge is a routine step. By hand it means clearing embedded keywords and staging files under neutral names, which loses the original filename. The `merged_from:` entry exists because `fha undo` reaches recent changes only, and an older merge with no record of what moved could not be undone. The people check uses the claims a human has already accepted: two records whose confirmed facts share no one are almost always two records, and a wrong merge is far harder to see than a refusal.

**Rejected.**

- **A tombstone record for the merged source**, as persons have. A merged source's files all move to the survivor, so nothing would be left for the tombstone to describe; the alias and `merged_from:` carry what it would.
- **Guessing "different people" from names or dates in the text.** The accepted claims already say who each record is about; anything looser would grow exceptions.
- **Counting a book's pages as separate sources.** One author repeating themselves would make a fact look well supported. One volume of one edition is one source, and `--same-book` is how pages saved apart become one. It is a flag he gives, not a guess from titles: a second edition or volume has much the same title, and only he can say.
- **Filing a new page straight into the held source.** The match rests on a title, a year and a website's item number, and only he knows that two are one volume. Filing says which source holds it and gives the command, and lint W223 finds the pair again later.
- **Pairing two items of one website by title.** The volumes of a set often share a title and a year.
- **An `unmerge` verb now.** `fha undo` takes back a recent merge, and `merged_from:` makes it possible by hand for an older one; a verb waits until one is needed.

**Finding one record saved from two sites (W162).** The same record set often sits on Ancestry and FamilySearch under different collection numbers, and the batch downloads save a person's sources from both. `fha lint` reports two sources from different sites whose collections are one set in `tools/record_collections.json` (WikiTree Sourcer's map, MIT), that are the same person's entry (the subject each site's saved data names), that name a person in common and whose dates agree. It reports and never merges: which copy to keep is the owner's call. A source's collection comes from the structured data it carries (Ancestry's record address, FamilySearch's saved site data), never from its title.

- **Pairing two sources from one site.** `fha process` puts every entry on one census sheet into the source that has the sheet (below). Two sources from one site that share a page are two records on it (two baptisms, two obituaries) or two the owner keeps apart, and a warning would ask him again on every run.
- **Pairing on a person in common alone.** A census page lists the whole household, so a husband's entry and his wife's name the same people; only the record's subject tells two entries apart.
- **Matching on titles or collection names.** Sites word them differently and change them; the collection number is what the record itself carries.
- **Writing our own collection map.** Sourcer's is maintained and covers the sites the archive uses; `build_record_collections.py` refreshes our copy from it.

**Said at filing too.** `fha process` gives the same finding in one line when the second copy is filed, because that is when he has the record in hand and no facts are drafted from it yet; lint finds a pair whenever it looks, whichever way the two came in. Filing never waits for an answer and joins nothing. A person in common is not asked for there, since a new capture often names nobody by id.

- **Joining the copy by itself, as an entry on the same sheet is.** The page image's number proves that two entries are on one sheet. A name, an age and a year only make it likely that two websites show one record.
- **A column in the index for the collection and whose entry it is.** It would save reading the site data of one year's sources, a fraction of a second, and cost every archive a full rebuild of its index.
- **Picking one when several match.** Two men of one name and age are on one census, and a merge command for the wrong one is worse than none.

**Another entry on a page he has (`same_image_as`).** A website gives everyone on a census sheet an index entry of their own, and every entry names one page image. When the sheet is in a source here already, `fha process` adds the entry to that source and makes no second one. This holds for census sheets only, where both the entry and the source are of type `census`: one sheet, one date, one place. Entries of another household on the same sheet join the same source too (SPEC §7, §14: one sheet, one source), and `attach_to: none` keeps one apart. The sheet is one piece of evidence (SPEC §7): a source for each person on it counts that evidence once for each of them, gives the family several citations of one page, and leaves the owner to notice and merge them. The entry itself is never dropped, because it can hold what the head's household table does not (a birthplace, a birth date). Its site data and page copy are filed under names of their own, its address goes into `external_links:`, its citation and notes go into `## Notes`, and nothing the source said changes, so each entry can still be cited and opened by itself. The source is found by the page image's number in the site data of both. When no source has the page, or two do, the entry gets a source of its own and the output says why. So does an entry that is more restricted than the source: a source has one mark for all its files, and a `by-request` entry inside a `restricted: true` source would leave the archive with `--include-restricted`, which SPEC §21 forbids. An entry that is less restricted joins, takes on the source's mark, and the owner is told. The order (no mark, then `true` and other words, then `dna`, then `by-request`) is not stated by SPEC; it is read from the export rules of §19 and §21. `dna` joins only `dna`, because it also names the kind of evidence. `attach_to: none`, just below the first `---` line of its notes, always gives it one, and `attach_to: s-…` joins two entries on another kind of page when he knows that they are one record.

- **A source for each entry.** It keeps the entries' citations and addresses apart, and so does one source that lists them all.
- **Dropping the second entry because the page is held.** It would lose the only copy of what that entry says.
- **Trusting where the capture says the page was.** `same_image_as` is written on the day of the capture; by the time it is filed the source may be merged, or the page still in the inbox. The image number does not change.
- **Joining on a title, a household or a person in common.** None of them says that two entries are on one sheet.
- **Joining two memorials that share a photo.** A husband's and a wife's memorials are two records, though one gravestone photo shows both, so only a record's own page image counts.
- **Joining the entries of any shared page.** A register page can hold two baptisms years apart and a newspaper page two obituaries. In one source the second would stand under the first one's title, date and citation, so a fact about Mary would be cited as John's baptism. SPEC §14 says it of clippings: separately published items each remain their own source. The page image is then named by both, and saved with one.
- **Joining only under equal marks.** It keeps the next film image of a restricted deed out of that deed's source, though nothing would be less private there.
- **Filing the same entry a second time.** An entry captured twice has one record number on the website, so the second is refused and nothing is lost: he deletes the folder, or files it by itself with `attach_to: none`.

**Possible duplicate people (report §4b).** After an Ancestry or FamilySearch import the same grandmother is often in the tree twice. `fha report` lists pairs whose first given name and surname match on some recorded name, after folding case and accents, or are close spellings ("Hartley" and "Hartly"). A pair is never listed when anything says they are two people: a different recorded sex, Jr against Sr, a parent, child, spouse or ancestor tie between them, his own "not the same person", or birth or death dates that cannot be one life. Two exact dates that differ are a hard stop because a child who died young often had the name given again to the next one; approximate dates get two years of grace because a census age drifts. What the pair shares (birth, death, a parent, a spouse, a birthplace) adds weight, and a pair is listed only past a bar a bare name match does not reach: one import can hold dozens of undated namesakes, and listing them would bury the real duplicates. He sees "strong" or "worth a look" and the reasons in words, never the points: a number would claim a precision this guess does not have. The scan reads the index; `fha gedcom import` keeps its own check against the tree on disk, because an import can run before any index exists.

- **An edit-distance score on the whole name.** Rearranged and short names give false matches; comparing the given name and the surname separately does not.
- **Nickname tables.** The list never ends (Peggy, Polly, Molly for Margaret and Mary), and each entry is an edge case to defend. A recorded `name_variants` entry already matches.
- **Soundex.** It is built for English spellings and folds Polish, German and Italian names into the wrong groups.

**Two people side by side (`fha compare P1 P2`).** What cannot both be true of one person comes first, because one real impossibility settles the question and ten agreements do not. Only what one person cannot have is called a clash; everything else that differs is shown as a difference, so a second baptism, a drifting census age or a birthday copied from the old calendar never reads as proof of two people. A place is always a difference: a man born at Suwałki is "born in Russia" in one census and "born in Poland" in the next, and no list of old borders is long enough to tell that from two men, so his birthplaces come first among the differences and he judges. The page gives no verdict and no score, and says when there is too little to tell: joining two people who were not one is the mistake that is hardest to see afterwards, so the ruling is his. Agreement that rests on one record is marked, since an index and the record it was made from agree because one copied the other.

**What a merge of two people leaves behind (`merge_moved:`).** After a merge the claims name only the survivor, so the one thing a wrong merge needs, which claims were whose, is in none of the records. The merged person's record keeps it. The tool compares each file before and after, so the note cannot forget a kind of change that a later version of the merge starts to make. Most lines come back by writing the old id where the survivor's is, so for those the note names only the claim. A claim that named both keeps its words, since an id alone cannot say which entry was whose. The note also lists each line and link that took the survivor's id, with its words. Without that, a role or a link written about the survivor after the merge reads exactly like one the merge changed; with it, whatever is not listed was never the other man's.

- **Only the claim ids.** They say whose a claim was, and cannot put back a claim that named both, a name filed into another field, or two relationship entries folded into one.
- **A copy of each file as it was.** The old record would carry whole census pages, and putting a copy back would lose whatever was added to the file since the merge.
- **A note kept outside the record.** Nothing in `.cache/` is kept for good, and the person who opens the old record is the one asking what happened to it.

**Taking a merge apart (`fha confirm unmerge`).** A claim goes back only where the note proves whose it was. The note lists every line and link the merge changed, and each is found again by its words, because a number is wrong as soon as a line is added above it. Where a fact or a list named both men, the words are not enough: a father and a son of one name leave two lines that read the same, and if one is deleted the words find the other. There the number has to fit as well, so an edit above such a line stops the command, unless the line is of a form that can stand there only once. What is not listed stays with the kept person. The facts and records added since are shown to him, because only he knows whose they are, and one moves only when he says so (`--give`). A record he gives takes along the facts he was shown; an older fact about the kept person has to be given by itself. There is one exception. A tie in the tree that rests on a fact going back would show a child as the wrong man's son. If the tools wrote it from that fact, it goes with the fact; if he had a hand in it, it stays and is named. Where a listed line reads differently now, he changed it, so it is his: it stays, the rest comes apart, and he is shown the line before the merge, as the merge wrote it and as it stands. A refusal there would mean that one corrected spelling keeps two men in one record. The fact with that line stays whole, so no fact is half one man's. Where more lines read the same than the note has, or where a place that named both men has changed, nothing is written. A fact left on the wrong one of two men reads like any other fact, so nobody would find a wrong guess, while a refusal names the file and leaves the archive as it was. An older note names the claims and not the lines, so there the names on a link, the claims under a tie and the parts of a fact have to show whose a line is, and a line that shows a sign of being the kept person's is refused. Four things can go back from such a note with neither proof nor sign: a family tie with no claim of its own to show whose it is, a source's list of people, a link in a story whose words name neither man, and a part in a claim (`roles:`) written as a bare ID, because the note lists the claim and not its parts. Refusing those would refuse merges nothing has touched, so they go back. The first three are named for him to check. The parts are only counted, because nearly every merge has them, and a warning for each would bury the ones that matter. A name in a story that will lead to another person, or to nobody, is named too. Merges that share a file come apart last first, because each note counts lines as its own merge left them.

- **Leaving a changed line with nothing said.** Two men would each hold some of the other's facts, with nothing to say which. So every line left alone is named, with what to do about it.

**One record taken out by itself (`fha set-aside --alone`).** The plan calls a fact safe only when another record says at least as much: the same date, as exact, and the same place or one inside it. Agreeing is not enough. A census that says "about 1849" agrees with a register that says 12 March 1849 at Fairview, and with the register gone the page says "about 1849". Everything else counts as lost, with what the nearest other record says beneath it. Told wrongly that a fact is safe, he would take the page out and lose the only evidence without hearing of it; told wrongly that it is lost, he reads one line more. A private record that says the same does not make a fact safe: his own page keeps it, and the page his cousins read loses it. The record goes whole and no claim moves to another record, because a claim is what one record says. The people stay even when no other record names them: whether someone is family is a ruling of its own, with its own checks. A citation comes out of its sentence instead of turning into the record's title: on the page it was a small number, and a title in its place reads "their daughters Ethel and Frances 1880 U.S. Census - Hartley household". What the sentence loses is a record, not a word, so the plan shows it as it will read and says how many records are still behind it. When a record that stays lists the same photo or document the plan says so first and gives the command that joins the two, since a merge keeps the links and captions that setting one aside takes off. It does not refuse: only he can say whether two records that share a photo are records of one thing. A portrait stays when a record that stays lists the same photo: taking out one of two records of a photo is the everyday case, the photo still has a record that says it is of him, and he chose it. The shared site goes by the same rule: the photo still carries the code of the record that went, and that code alone does not take it off the page of the record that stays. With no other record the photo leaves the shared site with the record. A photo that record kept off stays off, since taking a record out must never be what publishes a photo, and so does one with the code of a record found nowhere, which may be a private one. A record that names anyone who may be living, or anyone with no record here any more, counts as one that kept its photos home. That is sometimes too careful, and he sees the photo missing from a page; the other mistake would put a living person's photo on the site and tell nobody.

**A photo that a living person kept home stays home once they are set aside.** With them gone, the records that stay no longer name them, so the next build would publish their photos. Their own record in the folder still says that they are living, and a photo that carries their id is kept home by that. But most photos carry no id, and no later build could work out who is in those: what tied them to a photo may be the very name that setting them aside took off its record. So it is worked out once, while everything is still there, and written down. The folder's `MANIFEST.md` lists each photo and scan that they kept home, and the shared site keeps those back while the folder stands, even when he drags the person's file back by hand: the records that named them still do not, so nothing else would say who is in the photo. A photo that somebody else keeps home too is on the list. That person may die, or a private record may be opened, years later, and by then nothing would say who else is in the photo. So is a photo that nobody has marked for the site. He may mark it a year later, and nothing would tell him then why it had stayed home. A photo he moves later is known by its file name, as `fha reconcile` knows a moved file. So once a listed photo is gone from its place, every photo with that name is held: one photo too many at home is a smaller mistake than a photo of somebody living let out. The build gives him the lines to paste, so he can correct the list and let the others show again. A line that fits no photo at all keeps none home, and a path typed by hand is easily cut short (YAML reads `photos/Album #3/picnic.jpg` as `photos/Album`), so the build says that too. He can read the list, take a photo off it, or put the folder back with `--undo`, and then the records decide again.

---

## 13. Linking place text: the hierarchy rule

**The rule.** A claim's place text links to a registered place when it fits exactly one: it equals a name or alt name, or its first part names the place and every other part is in the place's hierarchy, "County" and the country optional after the first part. The same rule runs when a claim is written, over claims written earlier (`fha places link`, a dry run until `--apply`), and when a backlog of recurring place texts is registered at once (`fha places candidates --register`, one list and one yes). The place text itself is never changed.

**Why.** Records name a place at whatever depth the clerk wrote: "Chicago", "Chicago, Cook, Illinois", "Chicago, Cook Co., Illinois, USA". Requiring the exact registered wording leaves many mentions unlinked although the place is registered (a third of them in one large archive), and the place page then shows a fraction of the family's life there. Every part of the text still has to agree with the place's hierarchy, so a text that names a different county or state never links, and a text that two places could answer to goes to the human. Registering one cluster per command turns a backlog of hundreds of place names into hundreds of commands; one reviewed list makes it one decision. The `--register` list shows each new place's coordinates, so its yes covers them, which `fha confirm place` (whose yes is about claims and a name) cannot.

**Rejected.**

- **Linking on the first part alone.** "Springfield" names a dozen towns; the other parts are what tell them apart.
- **A "County" part matching any level of the hierarchy.** "Jackson, Jackson County" would then fit the Jackson in Hinds County by its own name, "Jackson, Mississippi County" Jackson by its state, and "Brooklyn, New York County" Brooklyn by its state. A County part names the county level: an explicitly written county, or, when no level is written as a county, a level above the place other than the hierarchy's last two. Those two may be a state and a country, and countries are spelled too many ways ("U.S.", "Kingdom of Prussia", "Sverige") for a list of names to tell them apart, so neither is ever taken for a county. The cost is that "Chicago, Cook County, Illinois" does not link to a Chicago registered as "Chicago, Cook, Illinois"; it goes to the human, which is the safe direction.
- **Merging spellings in the order the clusters come.** "Fairview, Kansas" joining "Fairview, Breton County, Kansas" only when the longer one happened to be bigger made two places or one by chance; the labels decide alone.
- **"County" optional in the first part too.** A county and its seat often share a name, so "Breton, Kansas" would fit both the town and Breton County and link neither, and "Breton County, Kansas" would link to the town.
- **Breaking a tie by population or by the family's other places.** A confident wrong link is worse than an unlinked text the report keeps showing.
- **Rewriting `place_text` to the registered name.** It records what the source says, which is evidence; the link is the interpretation.
- **Downloading GeoNames data during `--register`.** It stays a quick, offline review; `fha places geocode` is the command that fetches and asks.

## 14. One vendored D3 for interactive charts

**The rule.** The interactive charts load one pinned copy of D3 7.9.0 from `templates/vendor/d3.min.js`, with a plain `<script>` tag. Its licence (ISC) sits beside it in `templates/vendor/licenses/`. There is no bundler, no npm step and no CDN, so every chart works from a file opened off the disk.

**Why.** The map needs geographic projections and the shared-records picture needs a force layout; D3 provides both. D3 v7's browser build is one file that loads from `file://` and works offline, and its licence is permissive. The static charts (family chart, home pedigree, fan) are still drawn on the server, so printing and reading without scripts never depend on the library.

**Rejected.**

- **A bundler or npm at build time.** It would break the "no build step" rule that every other tool in the archive keeps.
- **Several D3 module files.** More files to pin and check, and nothing gained for a page that loads them all.
- **Loading D3 from a CDN.** It fails offline and on a machine without a network.
- **Drawing the interactive charts without a library.** The layout and projection maths would be code to maintain by hand.

## 15. Dates that cannot all be true

**The rule.** `fha lint` warns when one person's own accepted dates cannot all be true: a death before the birth, a lifespan over 120 years, a residence or census record after the death or before the birth. Every accepted claim of one fact for one person is merged into one range, from its earliest start to its latest end, and a warning fires only when the conflict holds for every date that range allows. An open side (the start of "before 1890") is unknown and never fires one. The rules live in one `_lib` engine that lint and other tools call, and each message names every claim involved and the file it sits in.

Across a family it also warns when a marriage falls before a spouse's birth or after their death, a child is born after the mother died, a parent's age at a birth cannot be right, two births by one mother are a few months apart, or someone is recorded as their own ancestor. Ages and deaths are read over birth ties only: an adoptive or step parent can be younger than the child, or dead before the child joined the family. A parent whose `sex:` is not recorded gets the father's rule, the more generous one (a child born up to a year after the death, a parent up to 80), so a missing field never makes a correct family look wrong.

**Why.** A warning against a correct record teaches him to ignore lint, and then he misses the real ones. The real conflicts come from imports that attach the wrong record and from merges of two people with one name, and those are certain: a death in 1850 and a birth in 1871 cannot both be one woman's. Two disagreeing readings of one birth are a different question, answered by `fha xref`'s contradiction pass, so merging them into one range keeps the two tools from reporting the same thing twice.

**Rejected.**

- **Point estimates** ("about 1870" read as the middle of 1870). They fire on correct records whenever the truth sits at the edge of the range.
- **"Two siblings share a given name."** Reusing a dead child's name was normal.
- **A list of dismissed warnings.** A rule a correct record can trip is the bug to fix, not a warning to hide.
- **Reading a record's role words for a parent's sex.** `sex:` is the one structured place it lives.
- **Naming the likely sex from a first name as a warning, or setting it.** `sex:` is birth-assigned where a record states it (SPEC §9), and a name is a statistic, not a record. The lead (see TOOLING §3, Leads to check) only counts his own archive and sends him to find the record; it never writes.

**Probably not living (W173).** Lint also names someone still marked `living: unknown` whose records put their birth more than 110 years ago: their own records, their children's births (a parent is at least 12), or a parent's death. The cutoff is 110, not the 130 that `fha metrics` uses, because the two answer different questions. 130 decides on its own that a missing death is a gap, so it has to be certain. 110 only asks: the message names `fha person set-living … false` and he runs it, so his yes is the gate. 110 is also the age `fha gedcom import` already uses for the same flag, so one archive gives one answer. At 130, most undated great-grandparents would stay hidden as "Living Person" on the site. Rejected: flipping the flag automatically, because SPEC §19 keeps `unknown` as the safe default so a mistake over-hides and never shows a living person; and a `living_confirmed:` field, turned down under §5.

**Calendar gap (W172).** A date inside 5 to 14 October 1582 or 3 to 13 September 1752 is flagged unless the claim shows it was converted. `date:` is always today's calendar, so a correctly converted day can land in the gap (25 August 1752 old style is 5 September 1752). The signs are structural: the record's own old-calendar day in `value` that converts to `date:`, a double year (1751/52), or an Old Style, O.S. or Julian marker. Those are what SPEC §11 already asks him to record. Any other note does not quiet it, since a note alone does not show the day was converted (owner, 2026-11-24). Rejected: any note silencing it, which let an unconverted day hide behind an unrelated remark; and reading free text beyond those markers.

**Linked records (W174).** Records joined by `corroborates:` say they support one assertion, so two of the same kind whose dates cannot be one day, or two people's births or burials, mean a link is on the wrong claim. A chain of links passes only between records of the same kind of event: a birth and its baptism, a death and its burial, a marriage and its banns or licence, a census and another census. A birth linked to a census household, an arrival or a household tie supports that record, and each spouse's death linked to their marriage supports the marriage; none of that makes the births or the deaths one event. Lasting states (a home, a job, a household tie) and notes join nothing. Two people's same-kind records that are linked, such as a shared gravestone's two burials, still show. Rejected: following every link, which flagged each well-linked family's children as one person's birth; and passing through any one-day record, which still joined siblings through their census household and spouses through their marriage (owner, 2026-12-01: same kind of event).

## 16. Search links on the workbench person page

**The rule.** The `fha serve` person page lists links that open other genealogy websites' own searches, filled in from what the archive knows. The links are built in Python when the snapshot is built, and only in the workbench. A living or unknown person goes into a link as a name and nothing else; a restricted or by-request person gets no links; a parent or spouse is named only if their record says they have died and is not restricted. A date or place from a claim or source marked restricted stays out too, as it does on the shared site.

**Why.** Opening a relative and wondering whether she is on FamilySearch or has a grave listed meant retyping her name, years and parents into each site. The archive's knowledge now goes into the search, not the other way round. A click is the only thing that sends anything to a website, and the server fetches nothing.

**Sources.** The address shapes come from WikiTree's research tool and RootsDev's gensearch (MIT) and from WikiTree Sourcer's Find a Grave and Geneteka builders (MIT); the notices sit above the code in `_lib.py`.

**Rejected.**

- **Links on the shared site.** A relative's name and dates would go to third parties from a page meant for reading.
- **A JavaScript port.** Two copies of every address, and none of it testable from Python.
- **Affiliate links.** Ancestry's address is returned as the search itself, with no redirect through an affiliate network.
- **Putting living relatives' names in a link.** A click would send a living person's name to a company that was never asked.

## 17. Sounds-alike search

**The rule.** `fha find --sounds-like NAME` lists the people whose public names sound like NAME, grouped by spelling. Two words sound alike when their Daitch-Mokotoff codes share one; every word typed must sound like a word of one of the person's names, and a known given name also matches its forms in other languages (Jan, John, Johann, Иван). A Cyrillic name is compared through its passport, German and Polish spellings. The output says that sounding alike is only a hint, and nothing is written.

**Why.** A family's name drifts across records: a census taker hears Hartly, a Polish priest writes Kowalska for a wife, an emigrant's papers say Kovalsky. A search for one spelling misses the rest, and those misses look like absence. Daitch-Mokotoff is the code JewishGen and the Eastern European indexes use, so the codes in the header also search those sites, and its rules were made for the Slavic and Yiddish spellings these families carry. The census Soundex code is printed beside it because the 1880-1930 census cards are filed under it. Matching every typed word, in any order, finds "Jan Kowalski" written "Kowalski, John" without matching every Jan in the archive.

The D-M coder is written from Gary Mokotoff's published chart, and its tests pin the codes JewishGen, Wikipedia, Avotaynu and the National Archives publish. The transliteration tables and given-name rows come from genealogy-mcp (MIT, Igor Melnikov), with its notice above them in `_lib.py`.

**Rejected.**

- **American Soundex as the matcher.** It keeps only the first letter and three sounds and splits Slavic spellings D-M keeps together (Moskowitz M232, Moskovitz M213); it is printed for the census cards, not used to match.
- **Edit distance (fuzzy spelling).** It groups names that look alike, not names that sound alike (Hart and Hurt), and its threshold has no right value.
- **Rewriting or normalising names.** A name stays as each record wrote it; the spelling is evidence. The search reads the spellings and changes none.
- **One-click normalising of a spelling group.** `fha find --spelling-groups` lists the surnames that sound alike (grouped by the first D-M code, so groups do not chain) and stops there. Grouping is advisory: names stay as the source wrote them, and the researcher decides which spellings are one family.
- **Showing names straight from the index.** The index keeps private prior names beside the public ones, and an older copy of a name made private can linger in `aliases:`; the index only narrows the search, and each match is checked against the public names in the person's own record, so a private name is never shown.

---

## 18. Site search: a script, not a data file

**The rule.** The search box on the family site looks names up in two scripts that each set one global: `data/search-data.js` (`window.FHA_SEARCH`: people, places, events) and `data/sources-data.js` (`window.FHA_SOURCES`: the records). The search page, the People index and the Sources index load them with a plain `<script>` tag; the box in every page's header adds the tags the first time it is focused, so a page that is only read downloads neither. `fha site` writes them from the pages the build already publishes, and they hold names, years, titles and the positions that tie a record to the shown people and places. The spelling rule (`_search_fold`) is written once in `site.py`; the file carries its table, so the browser folds a query the same way the build folded the names.

**Why two files.** On an archive of 2,000 people and 10,000 records, the records are four fifths of the bytes. The person and place pickers need only the names, so the names load alone, quickly; the records load where they are listed or searched.

**Why parts on a long site.** At 100,000 records the two files are about 40 MB, which on a phone is a box that never answers. Past 2,000 entries the search box and the Records page fetch small parts instead (TOOLING §12, "Long lists in parts"), still as scripts. A short site keeps the two files: one download is quicker than several, and it is under a megabyte.

**Why.** A page opened from a USB stick (`file://`) may load a script beside it, but browsers refuse to `fetch()` a local data file. Every visitor downloads the whole file, so it can hold only what a shared page already shows: a name kept out of the file is a name nobody can take back from a cousin's computer.

**Rejected.**

- **A JSON file fetched at search time.** It fails from `file://`, which is how the site is shared.
- **Parts of so many entries each, and entries named by their position.** One new record would move every entry after it, so each quick build would rewrite, and each copy of the site send again, every part.
- **The data inline in every page.** Every page would carry every name, for a box most visits never use.
- **One list file loaded by every page.** The suggestions need it, but most visits read one page and never type; loading it when the box is first used costs a fraction of a second once.
- **A file per first letter.** It cuts each download but splits one person's spellings across files (Kowalski under K, Wiśniewski under W), and the fold rule decides the letter only after the query is typed.
- **A second copy of the spelling rule in the script.** Two copies drift; the file carries the table instead, and a test checks that both halves fold a list of names alike.

---

## 19. Calendar conversion is a tool

**The rule.** A date the record gives in another calendar (the old Julian calendar, an Orthodox register, a feast day, a Hebrew date) is converted by `fha date`, never by the AI in its head. The command prints the same day in today's calendar, its weekday, and the claim's `date:` and `notes:` lines; the claim's `value` keeps the record's own words. Feast names are matched exactly, and plain "Adar" in a Hebrew leap year prints both readings.

**Why.** The old calendar ran 10 to 13 days behind today's depending on the century, Easter follows a different rule in each church, and a Hebrew year can have 12 or 13 months. A model doing this arithmetic gets the shift or the Easter wrong with no sign that it did, and the wrong day then sits on the timeline looking right. Arithmetic is what a small tested function does best. The Easter and Hebrew calendar code and the Orthodox feast table come from genealogy-mcp (MIT, Igor Melnikov), with its notice above them in `tools/dates.py`; the tests pin dates published elsewhere (the 1582, 1752 and 1918 switch days, Easter tables, hebcal.com).

**Rejected.**

- **Fuzzy feast matching.** The nearest name to a typo is a confident wrong day; an unknown name is refused with the list instead.
- **Guessing the old-style year.** Before 1752 an English January to March date may belong to the next year. The command says so once and asks for the record's double year (1731/32) rather than choosing.
- **Keeping the record's own day in `date:` and fixing only the year** (`1732-02-11` for "11 Feb 1731/32"). Many genealogists write old-style English dates this way, but it mixes two calendars in one field, so a Russian register's birth would read 12 days early against a Polish one, and every age, order and anniversary check compares `date:` across people. SPEC §11 keeps `date:` in today's calendar and the record's words in `value`.
- **The French Republican and other calendars.** No branch of the archive needs them yet; each is one more table when one does.

---

## 20. The tree fades a weak line, from the tie outward

**The rule.** The tree data rates every parent and child tie by the best confidence among the claims behind it (SPEC §8.5), and gives each person a `line_confidence`: the weakest rated tie on their strongest route back to the person the chart is drawn around. A spouse tie is never rated. On the shared site only claims a visitor could see count.

**Why.** When the only thing linking Grandpa Thomas to his parents is a family story, everyone above Thomas rests on that story, however good their own records are. A chart that shows only each tie's own strength draws his great-grandparents as solid. Taking the strongest route means a person reached two ways, as in a cousin marriage, is as well tied as the better way allows. A doubtful marriage says the couple may not have married, not that the wife belongs to another family, so an in-law takes the line of the person they married. A sealed certificate cannot lift a shared family story: the shared site would then tell visitors that stronger evidence exists and is being kept from them.

**Rejected.**

- **Each tie's own confidence only.** It fades the one weak tie and leaves everyone beyond it looking proven.
- **The weakest tie on any route.** A person reached through both a story and a certificate would fade although the certificate settles them.
- **Rating spouse ties.** It fades a wife for a doubtful wedding record, which says nothing about whose child she is.
- **Averaging or counting claims.** Ten copies of one family story are still one story; the best claim decides a tie.

**How it is drawn.** Only `low` fades (medium is the ordinary single-source case, and fading it would fade most of most trees). Fading alone cannot be the signal: a faded card prints as a grey one and is lost to a colour-blind reader, so the faded card also gets a dotted outline, and the tie is thin and dash-dot (the charts already use solid, dashes and dots for the kinds of tie). A key sentence under the chart says what it means, and appears only when something is faded. A Private card is never faded, and its ties count as unrated, so nobody behind it fades because of them: either would tell a visitor something about a living person's records.

---

## 21. Importing a newer download of the same tree

**The rule.** `fha gedcom import` on a newer download of a tree already imported adds only what changed. People are matched to the records the first import made. A statement the newer file words as the earlier file did is never added again, whatever has since been done to its claim. A statement the tree changed is compared with the archive as it reads now: it is added as a new suggested claim, and when it cannot be true together with an earlier claim it `contradicts:` that claim and gets an open question. No existing record is edited. The one file added to is `notes/questions.md`.

**Why.** A tree on Ancestry keeps growing, and the owner will download it again. Importing the newer file from scratch would make every person a second time. Overwriting the earlier claims would undo his review. Keeping both versions and asking is the only choice that loses nothing.

**Matching is strict, and he can overrule it.** A wrong match attaches one person's facts to another, and that is hard to see later. So a person is matched only on a record number with the name behind it, or the program's own id. Everyone else is listed with the reason and gets nothing written. Where the plan names exactly one likely person, `--confirm-matches` shows the list and takes one yes. That covers a program that renumbers everyone on export.

**The record-number list lives in `notes/gedcom-imports/`.** A person with a name and nothing else has no claim that says which record they became, so that fact cannot be read back from the records. Kept only in `.cache`, it was lost with the cache or on a new computer. The list is plain CSV, one per import, written once.

**Rejected.**

- **Editing the earlier claim to the newer value.** It would overwrite dates he corrected by hand and hide that the tree ever said otherwise.
- **Matching by name and birth year alone.** Two cousins of one name are common in a family tree; the result would be a silent wrong merge.
- **A question for every place that gained a county.** A winter of tidying place names would raise hundreds. A place that only gains parts is more detail, the same as a date that becomes exact.
- **Writing record numbers into `external_ids:`.** A record number is a handle inside one file, and another program may reuse it for someone else.

---

## 22. Surname pages: feminine forms join only when the masculine form is there

**The rule.** The family site gives each family name a page. Accent and case spellings share one page (Müller, Muller). A Polish feminine form (Kowalska, Wiśniewska) or a Czech one (Nováková) joins the masculine page only when the masculine form is also carried by someone the site shows. A note's `also:` list merges any other spelling.

**Why.** Kowalska and Kowalski are one family name in two grammatical forms, so a relative looking for the family wants both on one page. But a tree that holds only Kowalskas should not have its page renamed after a man who is not in it, and a guess about which spellings are "the same" stays out of the rule: anything else is merged by hand, in the human's own note. A name carried only by people the shared site hides gets no page at all, because an empty page would tell visitors the name exists, and so that a living person carries it.

**Rejected.**

- **Always merging by ending.** A tree with only Kowalska would get a Kowalski page.
- **Sound-alike merging.** It joins names a family would keep apart; the search box already finds those.
- **"N more people with this name are not shown".** It tells a visitor that living people carry the name.

---

## 23. A recording plays on the shared site only on an explicit yes

**The rule.** A recording plays on the shared site only when the owner wrote `rights: recording_ok: true` on its source, everyone heard on it is listed in `speakers:` and has died, and nobody else the source names is living, unknown or private. Anything else shows "a recording, kept in the archive", with no file name. The site plays a copy ffmpeg makes with every tag dropped, never the original.

**Why.** A name on a page can be left out; a voice on a tape cannot. An hour-long interview with a grandfather names his living children and grandchildren, their towns and their troubles, and no tool can hear which minutes are safe. So the deceased-speaker test is not enough by itself: the owner has listened, and says so per source. A file name such as `margaret-1998.m4a` names the person interviewed, so a recording held back is not named either. A phone writes the place and the device into a recording, as a camera does into a photo, so only a stripped copy leaves.

**Rejected.**

- **Playing every recording whose speakers have died.** It would publish what they said about the living.
- **Cutting the living out of a recording.** No tool can find every mention by ear, and a cut tape misleads.
- **Copying the original file.** It carries the phone's location and device tags.

---

## 24. The family map draws its own outline

**The rule.** The family map (`map.html`) draws Natural Earth's 1:110m country outline, shipped with the tools as `vendor/fha-world.js`, with the vendored D3 and topojson-client. It fetches nothing, so it works from a USB stick. Pins go only where a registered place has coordinates, its own or those of the place it is `within:`; a place without them is listed under the map. A claim places only the people it is about.

**Why.** The site's promise is that it opens from a disk with no internet, and a map that goes blank offline breaks it. Street detail is one click away: each pin's panel links to the place page, which has the OpenStreetMap link. A guessed position (the middle of a county, a geocoder's best match) looks exactly like a checked one once it is a dot on a map, so the map shows only what was registered. A child named on his father's census line is not placed there by that line in his own right.

**Rejected.**

- **Map tiles (Leaflet with OpenStreetMap).** They need the network, and OpenStreetMap's tile policy expects a referring web address that a page opened from disk does not send.
- **The 1:50m outline.** Seven times the size in every copy of the site, for a coastline sharper than pins placed by town need.
- **US state outlines.** A second data file, left until a family needs it.
- **The outline as a separate JSON file.** Browsers refuse to fetch a file from disk, so it ships as a script.

---

## 25. A journey stop is ordered by the middle of its date and prints the years it states

**The rule.** On the family map, each stop on a person's journey line is ordered by the middle of its date, and prints the years the date states. The order: "about 1840" sits at 1840, "186X" at 1865, "1870/1880" at 1875, and an open-ended date ("before 1895") at the year it names. The printed years: "1989/1993" reads "1989 to 1993", "about 1840" reads "about 1840", "186X" runs 1860 to 1869, and no line prints a year the record does not state. Records on the same date keep the timeline's order. Only people whose record says `living: false` have a line, and a record the shared site withholds is not a stop.

**Why.** The index widens a vague date both ways, so "about 1840" starts in 1839. Ordered by its first day, a burial "about 1901" would come before a death on 30 December 1900, and the line would visit the cemetery before the deathbed. The middle is where a vague date most likely falls, so it orders the line. It must not be printed: a trip dated 1989/1993 (two visits) printed as "1991" names a year nobody recorded. Ordering by a span's start was tried and rejected too: a residence "1881/1895" would come before a wedding in February 1881, and a birth would be followed back by the span that began with it. A line drawn through a withheld record would show where it was, so the line runs straight past it.

**Rejected.**

- **The timeline's order (first day).** It keeps a vague date's earliest edge, which suits a list read top to bottom and misleads on a route drawn across a map.
- **Drawing undated records somewhere.** A guessed position in time looks like a known one once it is a line, so they are counted under the map instead.
- **Lines for living people in the private preview.** A drawn route of everywhere a living relative has lived is the most revealing thing the map could show, and a preview is often read over someone's shoulder.

---

## 26. A family in the tree data is its parent pair

**The rule.** Every parent, child and spouse tie in the data `fha views tree` writes names the family it belongs to: `fam:` and the parents' ids, sorted. A child's birth parents are one family. A step or adoptive parent joins the parent they married. A spouse tie names the couple, children or not. The site's charts go by the same pair, read from each child's own parents, and on the shared site a co-parent the site does not show is not among them.

**Why.** A man with three wives has children by two of them, and a chart has to know which child goes under which wife. A marriage record cannot say: plenty of couples never married, and plenty of weddings were never found, yet their children are still theirs. The parent pair is in every child's record already, so the key needs nothing new, and a reader can work it out by hand. Leaving a withheld partner out, instead of writing a blank or a count, means the child simply sits in the shown parent's family, so a chart never tells a visitor that someone is missing.

**Rejected.**

- **Keying on the marriage claim.** It loses every unmarried couple and every wedding not yet found, and splits one couple into two families when two marriage records disagree.
- **Guessing a pairing when three birth parents are recorded.** That is a conflict still under review; each parent stands alone until it is settled.
- **A placeholder for a withheld co-parent** ("unknown partner 1"). It tells a visitor there is a partner the site is keeping back, which is the thing being withheld.

---

## 27. Every tree sits in one frame that never catches the page's scroll

**The rule.** Every family tree on the site sits in the frame of `vendor/fha-frame.js`: drag to move, two fingers or Ctrl and the wheel to zoom at the pointer, three buttons in the corner. The buttons are on the screen whenever the chart is, and never lie over a person: a wide drawing stops beside them, and on a phone they are a strip across the bottom of the screen that comes after the chart's last row. A plain wheel, and one finger until the chart is zoomed in, always scroll the page. A sideways swipe on the chart never leaves the page; on the words around it, it is the browser's own "Back". A chart on paper is the whole chart, never the part on the screen, and afterwards the screen is as the reader left it.

**Why.** A relative who learns one tree has learned them all. A chart that takes the wheel traps a reader halfway down the page, and an older reader does not know why the page stopped. The frame moves the browser's own scroll position and the drawing's size, not the drawing's `viewBox`, so a box the keyboard reaches is brought into view by the browser, and a saved picture needs nothing put back. For paper a chart may be drawn another way; the reader's own drawing waits, whole, until the printing is done.

**Rejected.**

- **A chart library with its own pan and zoom** (family-chart, topola, or D3's zoom). Each brings its own data shape or a build step, and the charts already draw what our data says: two mothers, an adoptive father, a Private card, a tie on weak proof.
- **A full-screen explorer with its own page of controls.** It is one more thing to learn and to get out of, and it shows nothing the framed charts do not.
- **Zooming on the plain wheel.** The map learned the same lesson: the page must win.
- **Buttons over the drawing, as on a map.** A map has sea to spare. A family tree has a name wherever a button would be, and on a phone the three of them hide one on the first screen.

---

## 28. Records to get: one hand-kept list, and the index entries computed

**The rule.** Records known to exist and not yet held go on `notes/records-to-get.md`, one fixed-shape line each under the office they go to, stamped `REQUESTED` and `DONE` and never deleted (SPEC §17d). A source held only as an index entry says where its original is with `original:` (SPEC A.6), and `fha report` lists those by repository; they are never copied onto the list. The report section is the only command: there is no separate `fha todo` verb.

**Why.** Without a home, each session invents one, and an archive collects overlapping hand-kept lists, duplicates and items already done but still listed. A question is something not known and the log records searches run, so neither fits a known record not yet ordered. An index entry already knows where its original is, so a copy on the list could only go stale; the report computes that half fresh. A fixed line shape lets a tool and a skill read the list while the owner still edits it by hand. One report section answers "what is still to get" where the owner already looks at the start of a session, so a second command would only be another name to learn.

**Rejected.**

- **A question per record.** It buries the real questions under orders, and SPEC §17b keeps computable gaps out of the question file.
- **A structured file (YAML or a table).** Harder to edit by hand, and a missed indent loses a line; a one-line list item is readable in any editor and lint names a line it cannot read.
- **Deleting a line when the record arrives.** The list is also the record of what was tried and paid for.
- **An `fha todo records` command.** It would print the report's section under a second name.

---

## 29. A newspaper names its paper in a field of its own

**The rule.** A newspaper source names the paper it was printed in as `newspaper:` (SPEC §14). `repository:` stays where the clipping is kept or was found, and the citation still names the paper in its own words. A capture from a newspaper site writes `newspaper:` when the site names the paper. The home page card and the Stories list show `newspaper:`, and fall back to `repository:` for a newspaper source without one.

**Why.** "From the newspapers" on the home page should say which paper an article came from, and `repository:` cannot: for most clippings it says "family collection" or "Newspapers.com". The citation does name the paper, but it is free text written in many styles, and a tool that took the paper out of it would guess wrong with no sign that it had. Captures made before the field existed wrote the paper's name into `repository:`, and an archive may hold hundreds of them; the fallback keeps their paper on the page with nothing for the owner to edit, and the record keeps saying what it said.

**Rejected.**

- **Reading the paper out of the citation.** A guess from free text where a field can say it directly.
- **Reading the paper only from `repository:`.** On a clipping kept at home it names the scrapbook, so the card would print "family collection" as if it were a paper. It is only the fallback.
- **Rewriting older captures to move the paper into `newspaper:`.** A tool would have to guess which `repository:` values are papers.

---

## 30. Who shares records: left out, not greyed out

**The rule.** The person page's chart of who shares records with the person draws only people the shared site would draw on its other charts. A living, unknown, restricted or by-request person is not a bubble at all, and nothing counts them. The groups come from `fha relate`'s own reading of the family, and in-laws count as close family only one marriage away.

**Why.** A bubble says that someone is close to the person and shares many of their records, which is the tie the shared site keeps private even when no name is printed. Leaving the person out says nothing. Reading the groups from `fha relate` keeps the chart's words the same as the answers on the relationship page.

**Rejected.**

- **A grey "Private" bubble.** Its size and colour would tell a visitor that a close relative shares the person's records.
- **Grouping by the words alone** ("-in-law" means close). "Grandson-in-law" and "spouse's cousin" read as in-laws too; the chart counts the marriage steps instead.

---

## 31. The family tree's step-family comes from the parent ties

**The rule.** On a person page's family tree, a stepchild is a husband's or wife's child by birth who is not the person's own, or a child the records tie to the person as step. A child the dates show was born after the marriage ended, or died before it began, is left out (`_lib._kin_step_state`, the step-parent date rule `fha relate` uses); a child the dates cannot place stays. In the hourglass the outermost husband's or wife's other family hangs off their far side, grouped by the child's other parent by birth, and a child with no other parent recorded hangs under a "Not recorded" box. A Private husband or wife brings no step-family. Neither does a partner no record says the person married: their other children never had the person as a step-parent on record.

**Why.** Few records say "stepdaughter"; the parent ties are already there, so the tree reads the step-family from them and needs nothing new in the records. Grouping by the other parent by birth draws a widower's first family as one marriage even when the first wife was never written down, which is the commonest case. Drawing it on the far side keeps the line in date order and leaves the person in the middle. A Private husband's or wife's other family would name their children and partners beside a box that names nobody, so it is left out.

**Rejected.**

- **Only children the dates prove were alive during the marriage**, the rule the family sentences use for "Stepmother of". Most children in a young archive have no dates, so the tree would leave out a widower's children; the tree draws the family, and the dashed boxes say how it is joined. It leaves out only a child the dates rule out.
- **A middle husband's or wife's other family in the line.** Between two marriages it would read as part of the next one, so it sits in the row under the line.

---

## 32. New photos go into one folder of the library

**The rule.** A photo the archive files into the photo library with no folder named goes into one folder, `_from-archive/` unless `fha.yaml`'s `photos_filing_folder:` names another (SPEC §12.1). `--dest` still chooses any folder, and a `--more` photo joins its primary's folder. A bad setting refuses the filing and names the fix. Tools never move a photo within the library once it is filed (refile's correction across the roots aside).

**Why.** The library is the owner's, arranged in a photo program. Photos filed at its top pile up among the folders he made and are hard to tell apart from his own; one folder shows him what the archive added and leaves the top as he keeps it. He sorts from there in his photo program, and `fha reconcile` re-ties what he moves.

**Rejected.**

- **The library's top.** Loose photos pile up there with nothing to show which the archive filed.
- **A folder per year or per inbox folder.** That invents an arrangement of a library the owner arranges himself.
- **Moving the photos already at the top.** Tools never move a filed photo within the library; the owner moves them in his photo program.
- **Falling back to the top when the setting is bad.** A photo filed somewhere he did not expect is harder to find than a refusal is to fix.

---

## 33. A person with no photo gets a drawn picture, chosen from the ID

**The rule.** A person page with no portrait shows one of eight ready-drawn pictures that ship with the tools, in the version for the recorded sex (M or F) or the version for a sex not recorded. The SHA-1 of the person's ID modulo five picks one of the first five designs. Each design added since then takes one person in N, where N is the number of designs with it counted: the SHA-1 of its name and the ID, modulo N, is zero. So every design has an equal share, and adding one moves only the people who get it. A shared build gives a person it withholds the version for a sex not recorded. The picture is linked as an image file with empty alt text, and only the pictures the pages use are copied into the site. The tree squares and the calendar keep their monograms and plain names.

**Why.** For most ancestors there is no photo, and a page of blank boxes reads as missing people. A picture worked out from the ID looks random across a family and stays the same for one person on every build and machine, with nothing to store. A picture tells no more than the page does. An image file keeps each drawing's internal ids (its clip paths and patterns) out of the page, where they could clash with other ids.

**Rejected.**

- **A picture drawn per person** (a birth-month mark, family colours). That is new drawing work and its own decision.
- **Choosing by name, or by position in the tree.** A name changes with a correction and a position with a new relative, and the picture would change with them.
- **The ID modulo the number of designs.** Going from five designs to eight would change the picture of about seven people in eight, most of them from one old picture to another. The rule above changes three in eight, and each of those gets a new design.
- **New designs only for people added later.** Nobody already in the archive would ever show one, and the tools would have to record who was there before.
- **Inlining the SVG.** The same drawing twice on one page repeats its ids, and an id that clashes sends a clip path or pattern to the wrong element.
- **The pictures in the 38px tree square.** They do not read at that size.

---

## 34. Drawn symbols mark the kind of page, record and event

**The rule.** A kind of page shows a small drawn charm beside its title, a source page the tag for its `source_type`, or for the kind of record its `subtype:` names when that is one of a short list of exact words, and a person's timeline a mark in place of the bullet on a line whose claim type or event kind has one; Key facts and Roles show the same mark beside that event's label. The home page and a person's own page have none. The drawings ship as SVG files in `design/symbols/`; a page links each as an image with its size set, empty alt text and `aria-hidden`, and a build copies in only the ones its pages show. A charm or tag shows at every width, a phone included, and always in line with the page's text: before the title's first word, or, where the page names its kind over the title and the screen is 40rem or wider, beside those two lines together, on the text's own left edge, with both lines set clear of it. Charms, tags and timeline marks stay off paper, and none is in the menu; the marks in Key facts and Roles print, like the icons they stand in for.

**Why.** A relative opening a page should see at a glance what kind of page it is, without reading the small print, and a column of bare dates reads faster with a birth, a wedding and a death marked. The words stay the same and stay where they were, so a screen reader, a printout, a phone and a reader who ignores the drawings lose nothing. One picture per event means a reader learns it once. A mapping from the controlled vocabularies (page template, `source_type`, claim type, the event kinds SPEC asks to be spelled one way) needs no new field and no guessing from free text. Linked files keep each drawing's internal ids out of the page.

**Rejected.**

- **Inlining the SVG.** The person and family frames clip their pictures by id, and the same drawing twice on one page would repeat those ids.
- **Working out the kind of record from its title, its filename or part of a subtype.** That is guessing: "obituary index" is not an obituary. A tag changes only on a whole `subtype:` that is one of the words SPEC §14 fixes, and only on a type that can hold that kind; an `other` record may also name a source type (`letter`). Any other subtype keeps the type's own tag.
- **Symbols in the menu.** Eleven more pictures widen the menu, which on a phone wraps to another line and pushes the page down.
- **A mark on every timeline line.** A line with no mark keeps its bullet, and the lighter family rows keep the hollow bullet that tells them apart without colour. A residence gets no "moved" mark: it says where someone lived, not that they moved.
- **A charm hung in the sheet's margin.** It kept a title's line breaks as they were without it, but it stood against the edge of the sheet, away from every other line on the page, and the owner found it looked tacked on. A picture that belongs to the title stands with the title, and a long name that wraps a word sooner costs less than a drawing that belongs to nothing.
- **The same place beside both lines on a phone.** It takes about a sixth of the width, so a long record title runs a line further and pushes the scan down.
- **A charm on a person's page.** Beside a real portrait the framed figure reads as "photo missing", and beside a drawn placeholder it is a second likeness.
- **A drawn rule in a transcription.** A transcription is evidence, so its `---` stays a plain line. The rules ship unused until authored prose can draw one.

## 35. The shared site writes dates in words

**The rule.** Every date a record gives reads in words on a shared build: "about 1840", "February or March 1871", "June 1880", "12 May 1842". The site reads dates with site.py's `_humanize_edtf`, which is the archive's one reader (`_lib.humanize_edtf`, which `fha views`, reports and the other tools use) plus four things only a reader of the site needs: two months of one year said the short way ("February or March 1871"), an open bound on a day that says it includes that day (`[1880-09-30..]` is "on or after 30 September 1880", SPEC §11; a year or month keeps "after 1920"), "about 1850 (unconfirmed)" for a date both approximate and uncertain, and a date that is not valid EDTF ("1850-02-30", "12/25/1880") shown as typed rather than reworded. The place timeline, the person timeline, the roles panel and every other date on a site page go through it, so one wedding is worded one way across the site. The stored form stays in the page's markup, and `dates.html` still explains it. The owner's own builds (the linked preview and the workbench) print the stored form, which is what he types and edits. The person header's years ("b. abt. 1840") come from the charts' lifespan reader (`_chart_lifespan`), which already wrote years in words.

**Why.** The relatives reading the site never learned the archive's notation. "1840~" as the first fact on a page reads as a typing error, and a screen reader says "tilde". The same page already said "b. abt. 1840" in its header, so one fact was written two ways a few lines apart, which makes a careful reader think the records disagree. SPEC §11 governs how a record stores a date, not how a page shows it.

**Rejected.**

- **The stored form everywhere, with the "How to read the dates" page beside it.** It asks every relative to learn a notation to read a birth year, and the explanation is a click away from the fact it explains.
- **The four additions in `_lib.humanize_edtf` itself.** They would rewrite the archive's own generated pages (`fha views places` writes a place's "Through the years" with that reader), which the owner reads and edits beside his records, for no gain to him: he reads the stored form fluently. The site's wording can be fuller than the archive's ("on or after 30 September 1880" where a view says "after 30 September 1880") but never says a different date, and every other date it leaves to the shared reader, so the two do not drift apart.

---

## 36. A page's words come before its charts

**The rule.** The person, family map and gallery pages list their chart and map scripts (on a person page the family tree's drawing first, then D3, topojson-client, the world outline, the swarm and map drawings) as `<script type="fha/lazy">` tags. `vendor/fha-site.js`, which every page loads, adds them in the order listed when a section they draw comes within a screen of view, or once the page has finished loading and the browser is idle. The built stylesheet leaves out its notes (`/* … */`), a quarter of its size; `design/styles.css` keeps them, and the copy says where they are.

**Why.** Those scripts are about 450 KB, three times the stylesheet. Loaded with the page, they share a slow line with the stylesheet, which holds every word off the screen until it arrives: a person page at 400 kbit/s stays blank for about eleven seconds instead of five. `defer` changes when a script runs, not when it downloads. A browser does not fetch a script of a type it does not know, so the words paint first, and plain script tags added later still work from `file://`. Loading on idle as well as on approach means a chart is drawn before most readers reach it or print, without their doing anything.

**Rejected.**

- **`defer` or `async` alone.** Both still download at once and compete with the stylesheet.
- **Loading the charts only when scrolled to.** A reader who prints straight away would get the lists, not the charts.
- **A module loader or `import()`.** Module scripts are refused from `file://`, where a USB-stick copy of the site lives.
- **Shipping the stylesheet with its notes.** Every word waits for the stylesheet, and its notes are a quarter of it. A future reader with only a shared site loses the notes, but the archive that built it has them in `design/styles.css`, and the built copy's first line says so. (The owner chose this in December 2026.)
- **Minifying the stylesheet further.** Taking out spaces and line breaks too would save little more once a server compresses it, and would leave a reader of the built copy a wall of text.
- **Printing only when the charts are in.** A browser's own Print takes its picture of the page as soon as `beforeprint` ends, and no page can make it wait; so `beforeprint` starts the scripts and the person page's own Print button waits for them, saying so. It waits at most about eight seconds, then prints what has arrived, and a second press while it waits does nothing more; its label always comes back. A page printed from the browser's menu in the first seconds on a slow line still prints the lists.

---

## 37. Every person the shared site may show has a page

**The rule.** The shared site (`fha site --standalone`) gives a page to every person in the index it may show, stub or curated, and the owner's linked preview gives one to everyone, as it always has for curated people. Who the shared site may show is decided once, by the same test for both tiers (`_person_is_redacted`, SPEC §21): a living, unknown, restricted or by-request person has no page, no link and no search entry and is in no total of people, and a merged duplicate shows its survivor (a family group page still lists a living adult child as a numbered "Private" row, as it did before). What the page holds follows what the record holds, under the three page states of the person-page design: a written biography gives the full page, facts and records give the ordinary page, and a name with a family tie gives the thin page. The thin page shows the header, Key facts when there are any, the family sentences, the family tree, the chart of who shares records, and the records that name the person, with no line about how little there is (the page just shows what there is). Any story, clipping, photograph, recording, place or dated line lifts a page out of the thin state. An undated line tying the person to a relative the family sentences name does not, and the thin page leaves off the timeline those lines would make; an undated tie of another kind (enslaved by, an employer) is a fact the family sentences do not show, so it counts and stays. This completes what the person-page redesign specified, whose example pages included a stub.

**Why.** Most people in an archive are stubs: the wife, the parents and the children of the people someone has written up. A relative who reads "Son of Caleb Hartley and Chastina Reed" expects to click the names, and a cousin who searches for a great-grandmother expects to find her. With stubs left out, those names went nowhere, search found nothing, and the home page's family lines counted one person each. A stub is an unfinished record, not a private one; privacy already has its own rules, and they apply to a stub exactly as they apply to a curated person. Deciding the page's shape from its contents keeps one template and one set of rules, and the thin page says plainly that little is known instead of showing empty headings. A tree brought in from another program gives most people nothing but undated relationship lines, which repeat the family sentences, so they count as nothing more.

**Rejected.**

- **A separate stub template, or a layout chosen by `tier:`.** The tier records how much work the owner has done, not what the page can show: a stub with a dated birth record has facts worth showing, and a curated person with nothing written yet is as thin as a stub.
- **A setting to turn stub pages off.** Every person page follows the same privacy rules, so there is nothing a switch would protect; the owner keeps someone off the site with `restricted:`.
- **Leaving the family tree off the thin page.** It would save some build time on an archive of thousands of stubs, but the tree is how a reader moves from a thinly known person to the rest of the family; the time is won back instead by working out each person's close family once per build.

### Person and photo pages present; they do not ask

**The rule (owner decision, 2026-12-08).** A person page and a photo page show what is known and ask the reader for nothing: no "Know a date, a place or a story?", no "Tell me what you know" at the foot of a person page, no "I know who this is" under an unidentified face. The thin page's line only says that almost nothing is recorded yet. The asks live on the two pages made for them, the Questions page and "Where the records differ", which keep their "Tell me what you know" links to `site: contact_email`.

**Why.** A page that keeps asking reads as unfinished and puts the reader to work before it has shown them anything. Gathering the asks on pages that are about what is still unknown lets a relative who wants to help find every open question in one place, and lets everyone else simply read.

---

## 38. Seven menu items, and the rest in the footer

**The rule.** The menu holds at most seven items: Home, People, Places, Sources, Photos, Charts and Stories & events, each only when its page is built. Stories and events are one page (decision 15), with the short newspaper stories as its third section, and `events.html` stays as a page that sends the reader on to its section. The family map is reached from the Places page and the home page, graves and the family calendar from the home page, and Discoveries, What's new, Questions and "Where the records differ" from the footer: Discoveries always, the others only while their page has something on it. The footer is one centred row. Its counts of people, places, records and photos are on the home page only, and no page prints the day the site was made.

**Why.** Twelve items wrapped to three lines on a phone and pushed every page's words down, and a relative could not tell the main ways in from the small pages. Seven fit on two short lines and name what a reader came for. Every page still has a way in. The counts are on the home page alone because a quick build (`--changed`) rebuilds only the pages its edits reach: a count on every page would leave old numbers on the rest. A build date would make two builds of one archive differ, which breaks the check that the published example matches its archive, and the date a reader needs ("what is new") is on What's new.

**Rejected.**

- **Map, Events and Discoveries kept in the menu.** Each is one click from a page in the menu, and the menu is on every page.
- **The build date in the footer.** It changes every page on every build, so a quick build could not leave a page alone and the example site could never be checked against its archive. If the owner wants it, it belongs on the home page only, read from the newest `reviewed:` day rather than the clock.

## 39. The home page's first words stay as fast as before

**The rule.** The home page does not load the chart-saving script, loads its own script (`vendor/fha-home.js`) only once the words are on the screen, and lets every picture below the first screen (family line drawings, the clipping) wait until it is near (`loading="lazy"`). The featured newspaper article needs a scan, so its card shows the real clipping. The Stories & events page's filter bars show only past twelve rows; a shorter list is a plain list.

**Why.** On a slow line every byte that downloads beside the stylesheet holds the words back. With these, the new home page, longer than the old, paints its first words no later than the old one did (about 4.6 seconds against 4.7 at 400 kbit/s on a phone). A clipping the reader can see tells her at once that this is a real page from the past; an article with only typed words does not, and its page is a click away from the Stories list. A filter bar over five rows is more control than list.

**Rejected.**

- **A drawn stand-in for an article with no scan.** It would look like a clipping and is not one.
- **The filter bar on every list.** On the example's two events it was taller than the list.

## 40. One title and each face once on the home page

**The rule.** The home page shows one title: the family line (`hero.title`) as its h1 when there is one, with the archive's name in the masthead; else the archive's name as the h1, and the masthead leaves it out on that page only. A photograph shows once: a block lower down passes over a picture already used above it (compared by the original file, so a portrait and a small copy of the same scan count as one) and takes the next picture, or a drawing chosen by the name. "Recently added" says the month an item was added only when What's new is on.

**Why.** The owner saw his archive's name twice at the top of the home page, six lines of the same words with a long name, and the same cabinet card of Thomas three times down the page. Each repeat pushes something new off the screen. The months in "Recently added" are the days the owner did his work, which the site shows only when he turns What's new on.

**Rejected.**

- **Hiding the repeated name with CSS.** A screen reader still reads it twice, and it prints.
- **The family charm on every line with no portrait.** Three identical boxes read as "no picture"; a drawing per name tells the lines apart.

## 41. The banner photo is the top of the sheet

**The rule.** The home page's banner photo is the top of the white sheet itself: as wide as the sheet, edge to edge, as tall as its shape gives at that width between 9rem and the smaller of 30% of the screen and 20rem, cut around `site.hero.focus` when it is taller. No band sits behind it and nothing overlaps it; with no photo the sheet starts with its title. No drawing hangs over the title. The featured ancestor's picture keeps its own shape in a column of the owner's width (`site.hero.portrait_size`): whole from 2:3 upright to 3:2 across, and cut to that limit around the marked faces past it.

**Why.** The owner, looking at the page at about 1100 wide: "This hero section looks awkward." The photo was a full-width band, the white sheet rode up over its lower half, and grey showed left and right below it: three layers that did not line up, with a drawn swag over the title on top. A tall cabinet portrait was cut to a landscape box that lost the head or the shoulders, and portraits are more often tall than wide.

**Rejected.**

- **Keeping the band, with the sheet only touching it.** The band is still wider than the sheet on a wide screen, and two edges still fail to meet.
- **Another drawing in the curtain's place.** The photo and the title are the welcome; anything over them competes with both.
- **A fixed portrait box for the featured ancestor.** Any one shape cuts most pictures; the column's width is fixed and the height follows the picture.

## 42. A place page names its visitors on one line

**The rule.** A place page's "Who was here" draws a person in its chart when a record at the place is theirs and is a residence, census, occupation, education or military record, or their own birth, baptism, marriage, death or burial; anyone else a record there is about is named, by surname, on one "Also here" line after it. The timeline keeps a line for everything that happened at the place, whoever it is about, except a visitor's visit (an event or note whose subtype or words say visit, trip, journey, voyage, holiday or tour) and a visitor's undated record. A person a record names only as `mentioned` is placed nowhere by it, is never "with" anyone, and gets no line on their own timeline from it.

**Why.** On a real archive two descendants who once searched a courthouse were listed among the people who lived in the town, and the timeline line said the ancestors they were looking for came along. The owner: "Visitors, also here is fine. Not on the timeline just as also here." The claim type and the roles already say which records are a life lived at the place, so the rule reads them and nothing else.

**Rejected.**

- **Deciding by how many records or how many years.** A family that went to the same church fair every summer is still visiting, and a man born in a town and gone the next year still began his life there; a count would need a threshold the owner would have to tune.
- **Taking every visitor's record off the timeline.** A church would lose its funerals, a port its arrivals and a park its reunions: those happened there, whoever came.
- **A separate "Visitors" section.** A second named section for a line of names adds a heading, a menu item and a section name to learn, for less than one line.

## 43. A transcript's working notes end at one heading

**The rule.** A transcript keeps notes about the work under `## Transcriber's notes` (or `## Notes on this transcript`), as its last section. Everything from that heading to the end of the file stays off every shared copy; the owner's preview shows it after the words, labelled as not part of the record. `fha lint` (W211) points at notes kept under any other heading, or a claim id in the printed words.

**Why.** Transcripts were ending with sections about the work: claim ids, a correction history, remarks comparing one person's page with another's, at times a living relative's name. The site printed them as the record's words. One fixed heading lets a person and an agent both write notes beside the words, and lets every tool cut them with one rule that fits in a sentence.

**Rejected.**

- **Ending the notes at the next heading.** A heading inside the notes would then print the rest of them; cutting to the end of the file fails closed, and the notes go last.
- **Guessing notes from their words (ids, "corrected", dates).** A guess either prints notes it missed or cuts the record's own words. The guess is lint's job, as a warning the owner reads, not the site's.
- **Requiring a private fence around the notes.** A fence also keeps them home, but one missing its `-->` hides everything after it, and an agent writing notes forgets the fence more easily than a heading.

## 44. Links between records read what the records say about one person

**The rule.** Three links between records weigh what the records say. "Same place and time" on a source page leaves out a fact whose dates span more than ten years, lists the record written nearest in time first, and calls a record written more than 25 years apart "Same place" only. "Earlier record" and "Later record" step through the records of the page's main person, the one most of its facts are about. The chart of who shares records counts a fact naming both people in full, counts a record that only names them both for less when it names more than ten people, and draws nobody tied only by such a record to a person whose life did not overlap theirs.

**Why.** On a real archive a four-line notice of 1853 listed a 1936 reminiscence as "Same place and time", because one of its facts spanned a whole decade at the town; the previous and next links stepped from a birth certificate to a stranger's enlistment; and a minor person's chart drew thirty-five people from one long interview, one of them dead before the person was born. Each link read a record as one block. A fact, a person and the number of people named say how close two records or two people are.

**Rejected.**

- **Dropping every record that names many people.** A census of a large household or a long letter can name a dozen family members, all close; counting such a record for less keeps them on the chart, smaller.
- **Relabelling a wide fact "Same place".** The section would fill with every record at the town; a fact that covers a decade relates nothing in time.
- **Dropping people whose lives did not overlap even when a fact names both.** "Named for his grandfather" is a real tie, and a father who died months before his son's birth shares the birth record.

## 45. A connection through records counts steps, with a cap on a record's size

**The rule.** Two people with no family tie are connected through the records by the shortest chain of steps, where a step is a family tie, an accepted friend, associate, neighbor or power tie, or two people named in one source. A source naming more than 15 people gives no step. Among chains of one length, the one with fewer record steps wins, then fewer tie steps. When a source over the cap would have given a shorter chain, the answer names it.

**Why.** A chain of steps can be said in a sentence and checked against the records it names. Without a cap, one cemetery list or compiled tree puts everyone in it one step from everyone else, and the answer says nothing. A household census page fits under 15; a list of a whole town does not. Naming the capped source keeps the shorter chain in view instead of hiding it.

**Rejected.**

- **Weighting a record step by how many people the record names.** A weighted answer cannot be explained in a sentence: "3 steps, 1 through a record" can, "a score of 2.4" cannot.
- **Storing every pair of people who share a record.** 2,000 people make two million pairs. The search reads who a record names when it reaches someone in it.
- **Counting two people at one place in one year as a step.** That is a lead for the report, too loose to call a connection.

---

## 46. The index keeps a list of the names each file uses

**The rule.** While a file is read into the index, every name and id it asks about is noted, whether it leads to a record or not. When a name comes to mean someone else (Margaret Cole is renamed, or a second Thomas Hartley is added), the quick update asks that list which files to read again.

**Why.** On a hard disk, opening a file for the first time takes up to a twentieth of a second, so looking through 100,000 files for one name takes most of an hour. A list made from the questions themselves cannot miss a way of typing a name: it does not look for names in the text, it notes what the reader asked. A name that leads nowhere is kept too, because the next new person may be the one it means.

**Rejected.**

- **Searching the archive's full text.** The search table holds the prose, not the fields and claims where most names are, and indexing the whole of every file a second time would add far more to the index than the names do.
- **One list for both uses.** A source must be read again whole, while a note only has its links checked. Two small tables say which is which without a column to explain.
- **A fallback that opens every file when the list is missing.** The list is part of the index's schema, so an index without it is an old one, and the full rebuild it gets reads every file anyway.

---

## 47. The index is rebuilt after an update only when its own code changed

**The rule.** The tools work out from their own source which code decides the rows of the search index, and a hash of that code is stored in the index. After an update of the tools the index is kept while the hash is the same (TOOLING §2).

**Why.** A full rebuild of a large archive takes from minutes to most of an hour, and most updates change the site, the views or a command. The answer is worked out when the tools are packed, so no command waits for it, and it holds only for the very files it was made from, so an edited or half-updated tool still means a rebuild.

**Rejected.**

- **A number a developer raises when the rows change.** The day it is forgotten, an old index answers with old rules, and one of those rules says who is private.
- **Moving the index's code into a file of its own.** The same functions serve every tool, and a file kept pure by habit is a rule somebody has to remember.
- **Keeping the answer in `manifest.json`.** An installed archive has the tools and no manifest. A file beside the tools arrives with them.
- **Following the code while it runs, to list what it calls.** A run sees only what one archive needs. It is the test of the list, not the list.

---

## 48. A search asks the folders which files have changed, not each file

**The rule.** A text search compares the size and time of every file with those it kept, and takes both from the listing of the folder (TOOLING §4a). Only a link, or a name the folder does not list as written, is asked about by itself.

**Why.** On a Windows PC with a hard disk, asking for 100,000 files one by one takes a quarter to half a minute, at every search, while the listing that finds new files already carries the answer. The index and the other kept lists read it there too.

**Rejected.**

- **Asking about each file that may be out of date.** Windows can give the old size and time while another program has the file open for writing, and for a file with two names. The listing does not say which files those are, so all of them would have to be asked. The first kind puts itself right when the program closes the file.
- **Trusting the index's last run.** A letter corrected a minute ago would not be found until the next `fha index`.

---

## 49. A new id is checked against the index, a given id against the files

**The rule.** A random new id is checked against the search index alone. An id somebody hands over, and the file a fact stands in, are settled by a file: the index says which one to open, and when the id is not in it every folder is looked through.

**Why.** On a hard disk with 100,000 sources, looking through every folder keeps the owner waiting for each new person and each accepted fact. There are 32 to the power of ten ids, about 1.1 x 10^15. With 600,000 facts one new fact in about two billion draws an id in use, and the index knows nearly all of those, so an index that is a little behind changes nothing the owner could ever meet. `fha lint` reports two records with one id. A handed-over id has no such odds: it may have been filed a moment ago from the same preview. The place of a fact steers a write, and a claim can be moved to another source by hand at any time, so the file has the last word.

**Rejected.**

- **The walk for every id.** It is exact, and it makes each new record slower as the archive grows, to rule out something that does not happen.
- **A second list of ids on disk.** It would have to be kept right beside the index, and the index already holds the ids.
- **Believing a current index that a given id is free.** The index does not read a record that was set aside, a note in the inbox, a text file among the documents or fha.yaml, and an id in any of them is in use. Finding out that the index is current also lists every record folder, as the walk does.

---

## 50. What goes round the whole archive happens at night

**The rule.** One nightly job, which the helper runs (§51), goes round the whole archive. It looks through every document folder, reads a thirtieth of the records again and compares them with the index, and checks every record. `fha report` then leaves the document folders alone for two days, and says when they were last looked through (TOOLING §2).

**Why.** On a hard disk, listing 100,000 folders takes about half an hour, and "What should I work on?" is asked every morning. A correction typed into a transcript by hand can wait a night, as long as the report says from when its answer is. Two days let one night with the computer off pass unnoticed.

A drive that is not plugged in says nothing about the files on it. The index keeps what it had from there, because losing the words of every transcript for a loose cable is worse than an answer that is a few days old, and the job and the report both name the drive.

**Rejected.**

- **Counting the report's own look, or a full rebuild's.** Somebody without the nightly job would then see his correction one day and not the next, for no reason he could tell. Without the job the report looks each time.
- **Choosing the thirtieth by the date.** A computer that is off every Sunday would never reach the same files. The rounds done are counted instead.
- **Cutting the list of files into thirty pieces.** Every new file would move others from one piece to the next, and some would be passed over. A checksum of its path keeps each file where it is.
- **Running it when the report asks.** That is the wait this takes away.
- **Counting the end of a round, without when its parts were read.** A job that runs once a week ends a round every 210 days, and the reminder about a full rebuild would keep silent for records that nobody has read again in half a year.
- **Keeping rows in a full rebuild too.** A full rebuild is what the files say and nothing else, so that an index can always be thrown away. The nightly job waits with one until the drive is back.

---

## 51. One helper may work ahead, and nothing needs it

**The rule.** `fha helper on` puts one entry in the computer's own scheduler. Every 15 minutes it starts a short round, and once a day a long one, and each round ends when its work is done. It writes only what can be made again, it stops within about two seconds when anyone wants the archive, and every command gives the same answer without it (TOOLING §13g).

**Why.** In an archive of 100,000 sources on a hard disk, a command first has to look for what changed, and the owner sits waiting for that. The same looking costs nobody anything while he is asleep or reading. Setting up a nightly task by hand took nine steps, so few would do it. One entry that does several things is one thing to turn on, to look at and to turn off.

Because nothing depends on it, a helper that stopped working weeks ago is no danger: the answers stay right and only come later. That is why the report speaks of it only after a week.

**Rejected.**

- **A program that stays in memory.** It holds memory all day, has to be started again after a crash or an update of the tools, and can hang without anyone noticing. A round that ends starts fresh every time, and the scheduler, which every computer has, does the waiting.
- **A watcher on the folders.** Windows drops notices when many files change at once, a network or USB drive may send none, and what changed while the watcher was off is never told. A look at the times of the files finds everything, so the look would have to stay beside the watcher.
- **One task per chore.** Five entries are five things to set up, to check and to remember on the next computer, and they would have to be kept from running over each other.
- **Letting the owner's command wait its turn.** The helper would then cost him the time it is meant to save. Its work is always cheaper to do again than his minute.
- **Trying again at every round after a stop.** The check and the photo scan begin anew each time, so on a day of steady work the computer would be busy without end and nothing would get done.
- **Doing the long work without the drive that is away.** The day would count as done, with a check that calls every file there missing.
- **Ending it straight from the command that wants the archive.** An assistant often runs under an account that may write in the archive but may not end another program. A note in `.cache/` works for both.
- **Turning it on at install.** It changes his computer, not only his archive, so it is his to ask for.

---

## 52. A slip in one value costs that value, not the record

**The rule.** `read_record` leaves out a value that holds the wrong kind of thing (`files: 1`, `title: [Letter]`), says which one, and reads the rest. Text YAML itself cannot read still costs the whole block between the `---` lines (TOOLING §1).

**Why.** Many commands walk the same fields. A check beside each walk is forgotten at the next one, and one forgotten check stops the search for the whole archive. One reader that never hands on such a value needs no checks elsewhere.

**Rejected.**

- **Reading what he probably meant.** `title: [Letter]` may be a supplied title or a list begun by mistake. A tool that picks one prints its guess on the family site, and nobody is told.
- **Leaving `roots:` out like any other value.** Every photo and document would then look lost at once, which is a worse message than a refusal that names `fha.yaml`.
- **Passing over a privacy value like any other.** Silence there means "may be shared". So `living:`, `restricted:` and `publication_ok:` take the careful answer. Words that say something else do not: `rights: Public domain` names no rule for sharing. Neither does an entry under `people:` that is no name, such as a note an assistant wrote into the wrong list. Hiding the record for it would take a page off the site for a slip that `fha lint` names anyway.

---

## 53. A plain name counts as everyone it can mean

**The rule.** When a claim or a source's `people:` gives only a name, and it means no one person, a shared copy treats the record as naming each person of that name it withholds (TOOLING §1, SPEC §21).

**Why.** Nobody can tell from "Calvin Hartley" whether a birth in 1951 is the living man's, and a birthday that is out cannot be called back. A withheld fact costs one edit: writing his number.

**Rejected.**

- **Choosing by the dates.** A birth in 1951 looks like the younger man's, until a register was typed with the wrong year. The rule would be right most of the time and wrong without a word.
- **Keeping the possible people in the index.** The list would be out of date as soon as somebody of that name was added, renamed or marked living. The index keeps the name, and who goes by it is asked each time.

## 54. An undo is kept by watching the files, and stops at a later edit

**The rule.** `fha undo` puts back every file a command changed, or none (SPEC §5 rule 6). No tool reports what it writes. While a command runs, Python announces each file that is about to be written, copied, renamed or deleted, and the undo history keeps what was there. When a file has been changed since, the undo stops before its first write, names the file and says where the earlier text is.

**Why.** An undo that misses one file is worse than none: the record goes back and the photo stays renamed, and he finds out months later. About sixty places in the tools write, and the next one will be added by somebody who isn't thinking about undo. A report can be forgotten and an announcement can't. A test runs every command, takes it back and compares the whole archive, so the promise is checked and not only made. Stopping at a later edit costs him a minute of copying; writing over it would cost him words that nothing else holds.

**Rejected.**

- **Git.** Many archives have none, the photos and documents are never in it, and it goes back to a commit, not to the moment before one command.
- **Each tool lists what it wrote.** Several do, to clean up after a failure halfway. Each list knows its own writes and not those of the helpers, the index or the next feature.
- **A copy of the archive before every command.** Complete and simple, but copying thousands of records takes longer than most commands do, and the photos wouldn't fit.
- **Taking back the files that are unchanged and leaving the rest.** Half of a merge or a rename taken back is a worse archive than either whole.
- **Working around the later edit.** `fha set-aside --undo` does that for the one change whose files are known. For any change at all it would have to guess which lines are his.

---

## 55. A long command lets others in between two things, and a file that two changed by turns is settled by hand

**The rule.** One command at a time changes the archive. A long one (a filing of many scans, an ingest, a refresh of every page) gives whoever waits a turn every five seconds, when one thing is finished and the next is not looked at yet, and also while it only looks, asks or updates the index. When the long one changed a file, the other changed it too and then the long one again, `fha undo` takes neither of the two back, and names the file.

**Why.** Forty scans would keep a note of one line waiting for most of a minute, and three hundred for ten, while the workbench refuses every save. He would think that the archive hangs, or do the same thing twice. Between two scans nothing is half done, so somebody else can write there. The price is that two changes can meet in one file, and there an undo of the long one would take the other one's words with it, which nothing else holds. That is rare, and settling it by hand takes a minute.

**Rejected.**

- **Letting others write at any moment.** The long one reads a record, somebody changes it, and the long one writes the old text back. The turn is there to prevent that.
- **A turn after every scan.** Whoever waits needs a fifth of a second to notice that the archive is free. After every scan that makes a filing a quarter longer, and once in five seconds it is hardly felt.
- **A change of its own for every scan.** He filed them with one yes, and would have to take them back forty times.
- **An undo that takes the two apart, line by line.** It would have to guess which lines are whose, as with an edit made later (§54).

---

## 56. A page of the owner's own is shared only on his word, and is checked by counting

**The rule.** A finished HTML page of the owner's is on his own site unless its entry says `sites: both`. The tools copy a page and never change it. On a shared page they count the names and links the shared site does not have, and say the number.

**Why.** The tools keep a living cousin out of the pages they write because they know which record each word came from. A finished page is only text and pictures, so nothing they do could make the same promise. The default has to be the site that stays at home, and sharing has to be his own word. The count goes into a build log that gets pasted into questions, so it never says who.

The site folder's `pages/` may already hold pages he copied there himself, so the build owns only the files it wrote, by a list kept in the folder.

**Rejected.**

- **Leaving names out of his page.** A chart with a name cut from its middle is wrong without saying so.
- **Refusing to share a page with a private name on it.** Many families have two people of one name. He can see which one is meant, and the tools cannot.
- **A menu item for each page.** The menu holds seven items so that it stays on one line. Two or more pages share one item, and a full menu sends it to the foot of the page.
- **Copying the files beside a page.** The tools would have to guess what a page needs, and could put a private picture on the shared site.

---

## 57. A day square on the family calendar shows whom to remember, and the list has the rest

**The rule.** On the family site a day's square shows births and marriages of the last 150 years, newest first, at most four. The list under the grid has every event of the day, newest first. The day's number links it there and the square says nothing about how much more there is. The private printed calendar shows the first three events of the day, whatever they are.

**Why.** A relative opens the month to see whose birthday or anniversary is coming. In a tree of eleven thousand events the oldest came first, so a square held three people of the 1600s and his grandmother was behind a link. The owner can move the limit (`calendar_box_years`), since a young tree and a deep one need different years.

**Rejected.**

- **"2 more on this day" in the square.** It was on nearly every day of a large tree, so it told nothing and crowded the names.
- **Every kind of event in the square, newest first.** A day's deaths and burials would still push a birthday behind the link.
- **Leaving old events off the page.** They are part of the family's record. The list has room for them.
- **Changing the printed calendar too.** Paper has no link to follow, and the owner prints his own with living relatives on it.

---

## 58. A printed month of the family calendar is one sheet, and its list is asked for

**The rule.** Printing a month gives the grid alone on one sheet on its side, its type as large as fits. The day-by-day list follows only when the reader ticks "Also print the full list". A month with nothing in its squares prints its list unless the reader says otherwise, and a list narrowed by choices says which.

**Why.** The sheet goes on a wall or a refrigerator. A busy month's list runs to many sheets that nobody asked for. A month whose events are all from before the squares' first year would print as an empty calendar, and some of a list would pass for all of it once it is on paper.

**Rejected.**

- **One size of small type for every month.** A quiet month would be hard to read across a room for the sake of a full one.
- **Cutting off what does not fit a square.** A birthday would be missing with nothing to say so.

---

---

## 59. The family calendar is drawn for the year the reader is in

**The rule.** The month pages hold each event once, under its month and day. The browser lays out the grid for today's year, or any year asked for. The calendar opens on today's month. A reader may narrow it to one person's ancestors; no one is chosen to begin with.

**Why.** The site is a snapshot, and a calendar printed from last year's build has every date on the wrong weekday. The events do not change from year to year, so only the layout has to. A cousin printing a wall calendar wants their own line on it, not the whole tree.

**Rejected.**

- **A rebuild each January.** The owner would have to remember, and a copy already sent to a relative could not be updated.
- **One page for all twelve months.** A page a month stays small, old links keep working, and without script each still shows its month.
