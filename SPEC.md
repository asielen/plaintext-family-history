# SPEC.md: Plaintext Family History

*The specification for a durable, file-first family-history archive.*

**Who this is for:** people defining or auditing the archive rules (spec authors, implementers, and anyone checking whether a tool or record conforms). To use the archive, start with `GETTING_STARTED.md` in the archive's `docs/` folder.

**Version 2.104, 2026-12-28**

This document is the source of truth for the archive: its philosophy, its data model, and its physical format. Its companion, **`TOOLING.md`**, is the design document for every supporting script, deep enough that all tooling can be rebuilt from scratch, in any language, from the two documents together. When a tool and the spec disagree, the spec wins. When the spec and the files disagree, fix one, and record the decision in the commit that fixes it.

This spec describes a **target system**. Normative language (*must*, *should*, *is to be*) defines what the archive and its tools are required to do, whether or not they exist yet. The T.E. Hartley pilot is the first conforming material.

**How to read this document.** Part I is the philosophy: why the system is shaped this way. Part II is the data model: what exists. Part III is the physical format: how it lives on disk. Part IV states the requirements every tool must meet (the *what*; `TOOLING.md` is the *how*). Appendix A defines the optional extensions: fields that are valid and fully specified but that most archives never use. A record that uses none of them is complete.

**Governance.** Normative changes to this document are proposed to the archive's owner and approved before they are merged; each one bumps the version above. The document states the current rules in the present tense, with a design reason beside a rule where the reason explains it. The history of a change lives in git and the issue tracker, never here.

---

# Part I: Philosophy

## 1. What this is

For most of the history of genealogy, research lived in filing cabinets: the document in the drawer, the note stuck to the document, the binder of typed family sheets, the shoebox of labeled photographs. **Anyone could open the drawer**, with no login, subscription or schema migration, and a descendant could still pull the folder and read it a century later.

This project keeps that property. It grounds research in a plain file system and stacks three layers *on top of it*, never in place of it: a 20th-century layer (durable digital formats, embedded metadata), a 21st-century layer (search, structured claims, generated indexes) and an AI layer (assisted extraction, research feeds). Strip away every layer above the files and the archive still works.

The archive comes first. It *may* use genealogy software, but genealogy software never holds the archive. The deliverable is **this written spec** and **a kit of small, replaceable scripts**. There is no app. The format and the process are what lasts; every tool is a borrowed engine or regenerable glue.

The standard is *good-enough* research practice, kept maintainable and searchable for future generations: research that someone can pick up in fifty years, on whatever computers look like then, and continue.

## 2. Guiding principles

1. **The archive is the source of truth; tools are replaceable.**
2. **Durable, plain formats.** First tier: `.txt`, `.md`, `.csv`, `.jsonl`, `.yaml`, `.jpg`, `.tiff`, embedded IPTC/XMP. Second tier (acceptable): static HTML/CSS/JS, PDF. Everything else (audio, video, raw DNA, tool exports) only when necessary.
3. **Every important fact is traceable to a source.**
4. **Folder location is for human browsing; metadata carries meaning.** Folder trees are projections: regenerable, rearrangeable, never the only carrier of a relationship.
5. **Stay light.** Long-term durability beats short-term interface convenience. The right answer is usually simple and boring at the archive layer, with optional sophistication above it.
6. **A human's change is intentional.** When a person changes something by hand (a record, a keyword, a photo placed on a page), the tools take it as meant: they check it, flag what looks wrong, and do not undo it. Two things stay the tools': the regions they generate and the summary block, which they rebuild (§15, §16, §21b), and a wrongly embedded keyword, which only a tool corrects (§20 rule 7). Every privacy rule still applies to what a person types, with one exception: a picture a person placed by hand shows where it was placed, with a warning (§21). A link is the tools' reference, not the person's words: a link to a living or restricted person reads "Living Person" or "Restricted Person" on shared output, while a name typed as plain text is published as written.

## 3. The four layers

The system is built around four layers, starting from the source material and working up to what gets shared with the world. Each layer may only depend on the layers below it, and nothing above the first layer is ever allowed to become the truth. This document defines layer 1 precisely and constrains how the other three are permitted to behave.

1. **Durable archive layer:** files, folders, embedded metadata, markdown records, YAML blocks, stable IDs. *(Parts II-III.)*
2. **Working interface layer:** optional editors and apps over the files, such as Obsidian or the like for notes, photo management software (like Lightroom), an AI session for research, a genealogy app fed by export. **The working or ingesting interface is never the truth.** Tooling that supports research or ingestion exists only for those purposes and is never load-bearing: it owns no data, and the archive must not notice if it disappears.
3. **Generated intelligence layer:** the index, full-text search, generated views (timelines, sources-indexes, family trees), AI-built caches. Fully rebuildable from layer 1, on demand, every time.
4. **Publication/export layer:** the static HTML explorer, person packets, profile exports, share packages. Derived outputs, never stored objects.

## 4. From file to fact: the processing path

All documents, photos, recordings, and scans start as just that: **a file in a file system**. Most of them stay that way forever, identified by their filename and embedded metadata, browsable in their folders, and that is a complete, legitimate, permanent state, not a backlog.

A file earns more structure only when it earns attention:

- When a file turns out to carry evidence (names on the back of a photo, a household in a census page), it should be **processed** into a Source: it is assigned an ID, and a source record is created describing what it is, where it came from, and how to cite it (§14).
- The next level connects the dots between the file and the research. This is done through **Claims**: a claim is a single fact supported by the source, such as a birth, a residence, a marriage, a relationship. Claims should be created *inside the source record*, parallel to the evidence they rest on (§8).
- Once a fact exists as a claim, it can be **cited in research**: a person's profile states the fact in prose and cites the source, so any reader can walk from the sentence to the evidence (§18).

The same born-minimal pattern governs everything else. A **person** mentioned in a census enters as a stub (an ID and a name) and graduates to curated only when actively researched; expect dozens of curated profiles among ~2,000 stubs. An **assertion** in an interview transcript stays as searchable text in the preserved transcript until it is substantive enough to be processed into a claim. In observed collections, roughly 1 photo in 50 carries evidence for a source record. A **happening** several records describe (a wedding, a funeral, a reunion) stays as the claims those records make until the owner wants it in one place, with its story told once; then it is promoted to an event record (§15a). Hand-labor scales with *curiosity*, not with the size of the family; that is what makes a 2,000-person, 10,000-photo archive maintainable by one person.

## 5. Tooling philosophy

Own the format and the glue; borrow the hard engines (exiftool, OCR, transcription, SQLite). Specifics:

1. **Nothing generated is load-bearing.** Indexes, search, caches, generated views, embeddings: all rebuildable from the archive. Delete any of them and the next run restores them. (The undo history of rule 6 is not restored, and nothing in the archive needs it.)
2. **The spec is the source of truth for tooling.** Every script is an executable copy of rules written in these documents; if a script cannot be regenerated from the spec, the spec is incomplete. If Python fades or every script dies, the archive remains fully usable **by hand**: a person names a file, fills in the template that comes with the archive (`archive-template/`), and links to it by name (`[[grandpas-letter]]`), with no software at all. The machine IDs are a convenience the tools add and maintain; a human never has to create one.
3. **Python is preferred** for scripts, minimal dependencies, small and single-purpose. No script may be *required*. The preferred language may change in the future.
4. **Tools report by default** and modify only when explicitly asked.
5. **The tools are a headless core.** Each tool is an engine that computes and returns a structured result; rendering that result for a human is a separate, replaceable layer. Whatever drives the tools (a terminal command, an AI agent shelling out, a batch pipeline, a click in a UI) calls the same engine and reads the same result, so a deterministic write-back behaves the same whichever interface runs it (§6).
6. **What a tool changed, a tool can take back.** Every command that changes the archive, and every action in the workbench, is remembered while it runs, and `fha undo` puts each file it touched back as it was: all of them or none, and never over a change made since (§2 principle 6). The history covers recent changes only, and it is a convenience: git and backups remain the lasting ones. It lives in `.cache/undo/`, so deleting `.cache/` loses nothing of the archive, only the chance to take those changes back. It is as private as the archive itself and never goes into a site, a packet or a backup.

**The archive test.** Any tool that touches the archive must pass:

1. **Original content untouched.** Tools never alter pixels, audio, scan content, or document text. Five sanctioned, controlled operations exist: processing renames a *documents-root* file (filename only, never content; photos are never renamed while they live in the photos root), tools move a source's documents-root files into its own folder within that root (§12.1: on filing, `--more` and retyping, and `fha reorganize` for older archives), `fha process refile` moves a misfiled original across the two asset roots (§12.1's narrow correction, with the rename handled at the crossing, §13), `fha set-aside` moves the documents-root files of a source the owner sets aside into that root's `_set-aside/` folder and `fha set-aside --undo` moves them back (§9, §12.1), and tools may write the spec'd non-destructive embedded metadata (§20: `SOURCE:` source keywords, bare `p-id` person keywords, date-confidence keywords, the family-site keywords `PUBLISH:`, `RELATED:` and `ALBUM:`, captions, AI markers), which are preservation operations, not content edits.
2. **Rebuildable.** Anything the tool generates can be rebuilt from the archive.
3. **Links to stable IDs:** or at minimum does not block adding them later.
4. **Plain export.** No knowledge trapped in an opaque store.
5. **Privacy-aware.** Can respect the `living`/`restricted` flags (§19).
6. **Disposable.** If the tool dies, the archive survives without it.

A tool failing 1, 2, or 6 cannot own any part of the durable layer.

Tool Evaluation Rule of Thumb: *can data get in and out with a small script, or does the tool want to be the center?*

## 6. Working with AI

AI can do the most for this archive and the most damage to it, so it gets its own rules.

**The AI contract.** Any AI (any model, any harness, any vendor) that touches the archive must honor:

1. **AI suggestions are not facts.** Every AI-derived assertion enters the claim lifecycle at `status: suggested` and reaches `accepted` only through human review. AI-written text is marked as AI wherever it is stored (keywords, marker blocks, §16c); human-written content is never overwritten. The review gate is the human's *decision*, not any one editing method: a tool may perform the actual status change deterministically, but it does so only because a human directed it. Whatever issues that confirmation (a typed instruction, a click) is the gate; the tool never moves a claim to `accepted` on its own.
2. **AI sessions are an interface, never memory.** No conversation, chat history, or agent state is ever the store of record. Anything worth keeping is written into the archive in the formats of this spec, where it is reviewable, diffable, and durable.
3. **Extraction is indexing, not preservation.** Originals (transcripts especially) are preserved verbatim in the archive, so AI mining can be selective and can be *re-run* anytime as models improve. Each extraction pass over a source is recorded in that source's frontmatter `ai_passes:` list (who, when, what, §14).
4. AI tooling passes the archive test like everything else.

The day-to-day research workbench is an **agentic CLI harness opened on the archive root**: an AI that reads and edits the files directly, runs the `fha` tools as its hands, and sits beside a plain text editor so human and AI work the same files in the same place. **Claude Code is the current operating choice; it is not a required one.** Vendor lock-in is prevented structurally: the harness configuration lives in open formats at the archive root (`AGENTS.md` as the canonical agent instructions, with `CLAUDE.md` deferring to it; skills in the portable SKILL.md standard), no harness-only state is ever load-bearing, and any agent harness honoring the contract above is an acceptable drop-in. Harness configuration and the workflow skills are specified in `TOOLING_INTERFACE.md` (summarized in `TOOLING.md` §16). Other modes keep their own surfaces: chat projects for thought-partnership, headless pipelines for batch work, Obsidian/Lightroom/the generated site for human browsing.

---

# Part II: The Data Model

## 7. Record types and what each ID is for

| Concept | What it is | Identity |
|---|---|---|
| **Person** | A human, living or dead. | `p-` id |
| **Source** | An evidence-bearing item: a record, document, photo-as-evidence, interview, letter, clipping. | `s-` id |
| **Claim** | A single sourced assertion: a date, place, relationship, event, attribute. The heart of traceability. | `c-` id |
| **Place** | A location referenced by claims. | `l-` id |
| **Event** | One happening that several records describe (a wedding, a funeral, a reunion): the claims and sources of that happening grouped, with its story. Optional, and never evidence (§15a). | `e-` id, given when the owner promotes or writes one |
| **Working answer** | A question the researcher has answered with a guess but not yet proved, never a fact. It is the same entry as the question, with the guess written in (§17). | `h-` id, given when the guess is written in |
| **Asset** | An actual file on disk (photo, scan, recording, transcript). | **Shares its source's `s-` id** once processed, carried in the filename (documents) or embedded keyword (photos); *no ID before processing* |

**Assets share their source's identity.** All files of a processed source (fronts, backs, copy B, negatives, pages, transcripts) are *copies and facets of one piece of evidence*, so they all carry the source's ID: in their filenames for documents-root files (§13), in embedded keywords for photos-root files (§20, never renamed). Searching a cited ID in filenames+keywords surfaces the record *and* the files together. Unprocessed files (most photos) are **not** auto-assigned IDs: renaming ten thousand files would buy nothing, since filename plus embedded metadata already identifies them completely. IDs are assigned at processing, on need: the processing path (§4) applied to identity itself.

**What each ID is for:** the usage map that justifies each one's existence:

- **`s-` ids** are the *citation and retrieval unit*: prose cites them (§18), filenames carry them, embedded keywords repeat them. A reader of the archive needs only s-ids.
- **`c-` ids** are the *assertion unit*, used almost entirely by tooling and active research: claim-to-claim links (`corroborates`, `contradicts`, supersession), review tracking and backlogs, the linter's cross-checks (summary block ↔ accepted claims), generated timelines, and the rare precision citation `[[c-…]]` for one disputed assertion. Readers never need them; the system does.
- **`p-` ids** make people unambiguously linkable across name changes, spelling variants, and duplicate names, in claims' `persons:` lists, in profile cross-links and in photo keywords (§20). That is why a human-typed name resolves to a person only when it is unambiguous, and a shared name (two `John Smith`s) is pinned to its ID.
- **`l-` ids** keep places stable across renamings and spelling variants in claims.
- **`e-` ids** give an event record a stable handle: prose and a person's page cross-link it with `[[e-…]]`, which is never a citation (§18), and its page on a shared site is addressed by the ID alone (§21a).
- **`h-` ids** give working answers a stable handle: `fha find h-…` locates one, the report counts the open ones per person, and a claim that settles one may point back to it (Appendix A.4). **An h-id never converts to a c-id**: IDs are immutable and typed for life. Settling a working answer mints a *new* claim from the source that proves it; the entry records the source that settled it (§17), and both persist.

A relationship is a **claim type** (§8.2), sourced like any other fact, never a record of its own. An event *claim* (an `event`, a birth, a marriage, a death) is still a claim on its source. An **event record** (§15a) groups the claims and sources of one happening and holds its story; it states no fact of its own. Organizations are claim values, not a dedicated record type: an organization's name lives in a claim's `value` (grouping by organization is Appendix A.5), never in an `Org-` record. A person's **membership** in one (a tribe, a military unit, a lodge, an employer, a church) is a structured `relationship` claim (`subtype: member-of` or `employer`, §8.2), sourced like any fact or held as a working answer until it is, so the belonging edge is queryable while the organization stays a value.

## 8. Claims

A claim is a single sourced assertion. Claims live in a fenced YAML list under the `## Claims` heading of their source's record: one Markdown file per source, frontmatter (the source's identity) on top, then the claims it supports (the full file layout is §14, Part III; this section defines the claims themselves). A claim belongs to the *source*, never to an individual file copy: the back of copy B supports the same source's claims as the front of copy A.

### 8.1 Three orthogonal axes

**type:** *what* is asserted. Controlled vocabulary (§8.2).

**status:** *how reviewed*. The fact-safety lifecycle:

```
suggested → accepted | disputed | rejected | superseded
```

Nothing reaches `accepted` without human review. AI-generated claims always enter at `suggested`. `superseded` claims are kept, pointing forward via `notes`. A reviewer who has looked at a claim and cannot yet settle it leaves it `suggested` and writes the `reviewed:` date. So a suggested claim with a `reviewed:` date has been looked at and is still open; one with no date has not been looked at yet. (A source that says something only weakly is the other axis: `accepted` + low confidence, §8.5. A guess no source states is not a claim at all; it is a working answer, §17.)

**significance:** *how much it defines a complete record*. Set by the claim's type (§8.2), never per claim.

### 8.2 Type vocabulary and significance table

This table is the spec's own and editable; editing it is a spec change (see Governance), never a per-claim choice.

| Significance | Types | Role |
|---|---|---|
| **vital** | `birth`, `death`, `marriage` (+ `baptism`, `burial` where they stand in for vital records) | Defines completeness: a person's record is complete when each applicable vital type has ≥1 `accepted` claim. *Applicability:* `death` is inapplicable while `living: true|unknown`; `marriage` is satisfied by a `no_known_marriages` flag or a `negated: true` marriage claim (Appendix A.2); a confirmed absence counts complete, not missing. |
| **substantive** | `residence`, `census`, `occupation`, `education`, `military`, `immigration`, `divorce`, `name`, `relationship` | Enriches the record; recurring; not required for completeness. `relationship` carries a **`subtype` naming the nature of the bond**, drawn from a standardized vocabulary. *Kin-nature:* `biological` (the default for an unqualified parent or child edge), `adoptive`, `step`, `foster`, `guardian`, `surrogate-gestational`, `surrogate-genetic`, `donor-sperm`, `donor-egg`, `social`, and for siblings `half` (one parent shared; `half-sibling` is read as the same word). *Non-kin and power ties:* `enslaver`, `enslaved-by`, `employer`, `employee`, `member-of`, and the social ties `friend`, `associate`, `neighbor`. The latter, when sourced (a hunting-party clipping, a unit roster), is how the FAN network is built; unsourced ties live as working answers (§17). Two parents of differing nature (a biological and an adoptive father) are two co-valid edges, never a contradiction. The list is mostly closed: an unlisted nature lands in `subtype` free text, so no relationship stalls for lack of a word. A word that is not a nature does not belong there: a role (`mother`, `child`, `witness`) goes in `roles:`, a record's wording (`survived-by`, `nickname`) in the claim's `notes:`, and a degree of kinship (`cousin`, `uncle-nephew`, `grandparent-grandchild`) in a descriptive role such as `grandchild:`. Tooling reports such a subtype, since every view reads it as the nature of the tie. |
| **incidental** | `event`, `note` | Preserved, never scored: anecdotes, one-off moments. `subtype` free text carries detail. On an `event` claim, spell these common subtypes one way, lowercase with hyphens: `anniversary`, `birthday`, `graduation`, `confirmation`, `bar-mitzvah`, `bat-mitzvah`, `funeral`, `memorial`, `reunion`, `party`, `visit`, `trip`, `voyage`, `illness`, `accident`, `award`, `ordination`, `retirement`, `social-security-application`, `authorship` (who made a creative work, §14). Any other word is still valid. |

The vocabulary is mostly closed: new normalized types are added here deliberately; everything else lands in `event`/`note` + `subtype`, so no fact ever stalls for lack of a category.

When a claim's type is corrected, its `subtype` stays where the new type can have it: on a `relationship` it is the nature of the tie, on a `birth` the nature of the parents' tie, and on any other type a word of its own (`deacon` on an `occupation`). Otherwise it comes off, and the tool says which word it was. Left on, `civil`, from a record first typed as a marriage, would read as how the parents on a birth are related to the child. A nature stays only on those two types, and a word listed above for an `event` only on an `event` or a `note`.

### 8.3 Multi-subject claims and roles

A claim may name several people. **`persons:` lists who the claim is about; the optional `roles:` map says what each of them is.** `roles:` is **required on `relationship` claims**, and the order of `persons:` never carries meaning on any claim: positional convention is too fragile for exporters and tree regeneration.

**An event claim says whose event it is.** A `birth`, `baptism`, `death`, `burial`, `marriage` or `divorce` claim that names two or more people gives **every** person on it a role, and the event's own people carry its subject role: `child` (birth, baptism), `deceased` (death, burial), `spouse` (marriage, divorce). The others get the part they played: `parent`, `spouse`, `informant`, `witness`, or a descriptive word.

Why: records of these events name the people around them as a matter of course, and a claim that names them all without saying who is who is how a son's death is read as his father's, a bride's father as her husband, or a mother's obituary filed under her son.

The readers below keep their fallbacks so older records still read. The linter reports any gap (an error on an accepted claim, a warning on a suggested one). `fha claim` will not accept such a claim, nor a death or burial whose deceased is marked living until the human has checked that the record really is theirs and says so; then the one accept also marks them no longer living. Correcting an accepted death or burial onto somebody marked living asks the same. Saying who is who never needs the file opened: `fha claim` writes the `roles:` map from the command line, on a new claim or an existing one. When it refuses, it prints each likely answer as a whole command, the correction first: on a marriage, a new name under `spouse:` most often means that one of the two was wrong, not that three people married. The line above each command says who gets a part and who gives one up, and a command that would itself be refused is not printed. A marriage or divorce that names exactly two people, neither of them given another part, is written with both under `spouse:` without asking, unless the archive already records the two as parent and child, or as brother and sister: a record that names the bride and her father, with the groom not in the archive yet, names two people as well. Then the tool says what is recorded and asks who married.

**Every other claim naming two or more people gives everyone a role too**: the person whose fact it is as `subject:` (a residence, an occupation, a military record, or `head` / `household_member` on a census), the others by their part (`spouse`, `child`, `parent`, `employer`, `witness`, a descriptive word). When nobody is primary (a party they all attended, a household that moved together), `subject:` lists everyone, and that is the human's answer, not a default. A father's occupation that names his son, unroled, shows on the son's timeline as the son's job. The linter warns on the gap; it does not block an accept, since these claims make no one born, dead or married.

**Role words.** The `roles:` keys this section gives a meaning to form one closed list: the derivation roles `child`, `parent`, `spouse`, `head`, `household_member`, `enslaved`, `enslaver`, `employer`, `employee`, `member`, `deceased`, with the social-tie parties `friend`, `associate`, `neighbor` (the §8.2 subtypes of the same name, which name their own parties); and the people a record names who are not parties to the event, `informant`, `witness`, `midwife`, `physician`. A word outside the list is a **descriptive role**: valid and never rejected, it places the person on the claim and derives nothing. Spell the common ones one way: `subject` (whose fact the claim is, on a claim that is not an event), `sibling`, `grandparent`, `grandchild`, `godparent`, `grantor`, `grantee`, `officiant`, `named_for` (the person a child was named after, on a birth, baptism or `name` claim). A word that is plainly a derivation role misspelt or in the plural (`parents:`, `parnet:`) is reported rather than read as a description, since reading it that way would keep that person out of the tree with nothing said.

**Synonyms.** Six kin words are read exactly as the role they name: `mother` and `father` as `parent`, `son` and `daughter` as `child`, `husband` and `wife` as `spouse`.

Tools build edges only from the derivation roles and their synonyms. Neither list is configured per archive: a meaning kept in one archive's settings would be lost the moment a record left that archive. A new derivation role or synonym joins the list here, deliberately, the way a new claim type joins §8.2.

The directional pairs (`enslaved`/`enslaver`, `employer`/`employee`) and `member` exist so an exporter never confuses victim and perpetrator, or guesses a direction the source made explicit.

**Repeated roles and several roles.**

- A tie needs both its sides: a `parent` needs a `child` on the same claim, and a `sibling` tie names both people under `sibling:` (`sibling: [p-a, p-b]`, with `subtype: half` for half-siblings). A couple is read by "Who married" below, so two people named with one of them under `spouse:` are already the couple. A claim from which no tie at all can be read, because it names one side only, records nothing, and tooling reports it.
- A claim records every tie its roles name. "Edith, daughter of Clara, married George" (`parent: [Clara]`, `child: [Edith]`, `spouse: [Edith, George]`) gives the tree both the parent tie and the marriage, and Edith's `relationships:` list (§9) owes an entry for each.
- A `relationship` claim may repeat a role with distinct subtypes: a child can carry several `parent` edges (`subtype: biological`, `adoptive`, `surrogate-gestational`, `donor-egg`), each a separate, equally valid bond rather than a conflict.
- A person may carry several roles on one claim, and every one of them counts: the mother who was also the informant on her child's birth certificate is listed under `informant:` and under `parent:`, and she is a parent of the child whichever line is written first. Order in the `roles:` map never decides a role.
- The one contradiction a map can hold is a person listed as both the `child` and a `parent` of the same record. Nobody is their own parent and the record is about the child, so that person counts as the `child` only, and tooling reports the claim.

**Who married (`marriage`, `divorce`).** The couple is:

1. the people under `roles: spouse:`, when it names two or more (three or more is the serial case, one claim recording successive marriages, and every pairing derives; it is read where someone wrote it by hand, and `fha claim` writes each marriage as its own claim); otherwise
2. the two people named, when exactly two distinct people are named and neither carries only roles other than `spouse` (a spouse who was also the informant is still a spouse); otherwise
3. nobody. Tooling reports a claim that resolves two or more people and yields no couple, rather than guessing.

Why: a marriage certificate ordinarily names the couple *and* both sets of parents, and listing all six in `persons:` is correct, since `persons:` is who the claim is about. Pairing everyone off would make a man his own father-in-law's husband, and on a `divorce` claim it would end other people's real marriages. Case 2 keeps the ordinary hand-written claim working without ceremony. What its role test excludes is the claim that answered the question and said no: `roles: {spouse: [p-a], parent: [p-b]}` calls p-b a parent, so pairing them would contradict the claim in its own words.

**Who was born to whom (`birth`).** A `roles:` map naming a `child` and a `parent` on a `birth` claim records parentage exactly as a `relationship` claim does: one fact, two ways of writing it, one edge in the tree. The map is the only thing that says so. A `birth` claim with no usable map yields **no** parent edge, and there is no two-person fallback as there is for marriage.

Why: `persons: [child, father, mother]` is a habit, not a contract; `persons: [p-a, p-b]` does not say which of them was born; and the second name on a birth register is as often an informant, a midwife, or the attending physician as a parent. Marriage is symmetric, so two people and no map read the same whichever is named first; parentage is directed, and getting it backwards makes a newborn her own mother's parent. A false parent edge is read back as fact by every view, export and relationship calculation, and drags a whole ancestral line with it.

The silence is never left unsaid: tooling reports every accepted birth claim that names two or more people, yields no parentage, and either names nobody as the `child` or leaves someone unplaced (a person with no role at all). A claim whose map places everyone has said all its record says and is not reported: the child and the informant who reported the birth, or two people's own births copied from their son's certificate, which names no parents of theirs. A warning that nothing could clear short of inventing a role would teach the owner to ignore the real cases.

**Who was baptised (`baptism`).** The subject is the person under `roles: child:`, as on a birth claim, or the one person left unroled when everyone else carries a role. A baptism records no parentage: a parent named on it is placed on the claim and derives no edge.

**Who died (`death`, `burial`).** `roles: deceased:` names the subject, and may name several people who died in one event (a shipwreck, a house fire): `roles: {deceased: [p-a, p-b]}`. Without it, the person the claim leaves unroled is the subject (or the people left unroled, when everyone else present carries some other role). A death or burial record routinely names more than the deceased (the surviving spouse, the informant, the children who reported it), so this is the ordinary shape. A claim naming two or more people with **no role on anyone at all** yields no subject rather than a guess, and tooling reports it; `roles: deceased:` is how an owner answers that silence when the death was, in fact, shared.

**What ends a marriage.** An accepted, non-negated `death` claim ends the deceased's own spouse edges on the death date, and never the marriage of anyone else the record names (the widow's son who reported the death keeps his). A `divorce` ends the edge between the couple the "Who married" rule finds on it, and no other.

### 8.4 Claim field reference

```yaml
- value: bookkeeper, Plains Junction Railroad   # required, FIRST - the human-skimmable
                                 #   summary of the assertion; a claims block is read by value
  id: c-90ad2e11b7              # required; §10
  type: occupation               # required; §8.2 vocabulary
  persons:                       # required; one or more people (§8.7 for the written form)
    - "[[p-de957bcda1|Thomas Edward Hartley]]"
  date: 1869/1874                # EDTF (§11); omit only if truly undatable
  place: l-baba9801fa            # optional; l-id
  status: accepted               # required; §8.1 lifecycle
  confidence: high               # required; high | medium | low (§8.5). Tooling defaults by
                                 #   source_type (vital-record → high) and asks only when unclear
  reviewed: 2026-06-10           # date of the decision. Required on accepted, disputed,
                                 #   rejected and superseded; optional on suggested (a dated
                                 #   suggested claim means "looked at, still open", §8.1)
  reviewed_by: human             # optional; who made that decision - `human`, which a tool
                                 #   recording the decision writes by default, or a researcher's name when the archive
                                 #   has several. When an agent accepts or reviews a claim (under
                                 #   the owner's standing rule) it writes its name followed by
                                 #   `(agent)`, e.g. `claude (agent)`; a tool never shows
                                 #   such a review as a person's, and the site gives only the
                                 #   days a person checked. Never guessed: an older claim
                                 #   without it simply does not say
  notes: >                       # optional but EXPECTED - the context/detail behind the claim,
                                 #   2-3 sentences typically, a "novel" if the claim is dense;
                                 #   tooling warns when a non-vital/low-confidence claim
                                 #   lacks it. Provenance remarks, supersession pointers go here too.
    Listed as book-keeper for the Plains Junction RR in the 1874 directory; the 1869
    Champion item places him there from the railroad's early days.
  # ---- other optional fields, present only when used ----
  subtype: biological            # the NATURE of a relationship (kin: biological [default] | adoptive |
                                 #   step | foster | guardian | surrogate-gestational | surrogate-genetic |
                                 #   donor-sperm | donor-egg | social; sibling: half; non-kin: enslaver | enslaved-by |
                                 #   employer | employee | member-of | friend | associate | neighbor);
                                 #   also free-text refinement on event/note. Unlisted natures: free text.
  roles:                         # explicit semantics for multi-subject claims;
    child: p-de957bcda1          #   REQUIRED for type: relationship; repeated roles with distinct
    parent: [p-aaaaaaaaaa]       #   subtypes are valid (multiple parents of differing nature).
                                 #   Role words: §8.3. On a type: birth claim, child:/parent:
                                 #   records parentage exactly as a relationship claim does, and
                                 #   is the ONLY thing that does - persons: order never stands in
                                 #   for it (§8.3).
  restricted: true               # optional; keeps this single claim out of public output and out of
                                 #   packets unless --include-restricted (§19). A free-text type
                                 #   (restricted: by-request) marks a no-override exclusion
                                 #   (§19; a picture the owner placed on the site still shows, §21).
  place_text: "Fairview City, Breton Co., Kansas"   # the place AS WRITTEN in the source;
                                 #   `place:` is the normalized l-id interpretation
  anchor: "00:14:32"             # position inside the source: timestamp, page, or line
  corroborates: [c-xxxxxxxxxx]   # this claim independently supports those
  contradicts: [c-xxxxxxxxxx]    # conflict - tooling spawns an open question
  # ---- optional extensions (Appendix A) ----
  # negated (A.2) · information, evidence (A.3) · hypothesis (A.4) · value_org (A.5)
```

**Evidence a claim rests on is a source.** A photo or scan that a claim rests on, or that a record refers to as evidence, must have a source ID. When the evidence is in a photo (an inscription, a caption on the mount, a sign or a date visible in the image), the claim lives on that photo's own source record (processed `--type photo`, a front and its back as one source), with a transcript of what is written on it attached. A claim on another source that only *reports* the photo (an interview where someone reads the inscription aloud) stays where it is as a secondary reading, linked to the photo's claim with `corroborates:`. Prose that points at a photo or scan as evidence cites `[[s-…]]`, never a bare photos-root or documents-root path: a path breaks silently when a library is reorganised, and only a source can hold the evidence's citation, analysis fields and transcript. Tooling warns on a path no source owns.

### 8.5 Confidence, distinct from status

Status is *review state*; confidence is *evidence quality*, **required on every claim**. A hearsay claim can be `accepted` (as what was said) while remaining `low` confidence (as what happened). Rubric: `high` = first-person/primary with specific date and place, ideally corroborated · `medium` = single source with moderate specificity · `low` = hearsay, vague time/place, or unresolved speaker. **Tooling defaults confidence from `source_type`** (vital-record → high, census/newspaper → medium, interview hearsay → low) and only asks the human when the source class is ambiguous; the human can always override. Tentative identification ("a John Smith who may be ours") is expressed as low confidence + a working answer (§17), never a separate mechanism.

The full evidence-analysis vocabulary of the field (Mills, *Evidence Explained*) is an optional extension: Appendix A.3.

**How firmly a key fact is known is worked out, never stored.** For a person's birth, baptism, death, burial and marriage, tools read the accepted claims for the fact together, holding each against every other with `fha compare`'s rule (TOOLING §7d), and say which of five it is: *records disagree* (the claims make more than one version), *settled* (one version, and a version that disagreed is now `disputed` or `superseded`), *well supported* (one `high` claim from an `original` source, or agreeing claims from independent sources worth two between them), *one record*, or *records agree* (several, not enough to be well supported). A claim with neither a date nor a place mentions the fact without confirming it and counts for nothing. Sources are independent unless they are one source, an index, abstract or transcription and the original its `original.obtained:` names, or copies of one record joined by `copy_of:` (Appendix A.6); each of these counts as one. A `derivative` source whose original is not in hand counts half, and a `low` claim adds nothing: other people's trees copy each other. A proof argument (§14) counts as support; only a version set aside settles a fact. Nothing is entered for this; the answer always names the records it rests on, so a reader can judge them. The shared site says it only on a person's Key facts, and only where it matters: a word after the fact's record numbers, "records differ" or "settled", opening a note on the versions and the ruling. The life story, timeline, roles and stories carry no word. One page of the site, "Where the records differ", lists every fact whose records differ, by person, with its versions and records, so a relative can see where help is needed.

### 8.6 Confirmed absences

Negative facts ("we researched and it did not happen") are an optional extension: `negated: true` claims and the person flags `no_known_marriages` / `no_known_children`, defined in Appendix A.2. Every derivation in this document reads accepted, **non-negated** claims.

### 8.7 Claims are a background layer

A human reading the archive never needs claims: prose cites *sources*, and the reader's path is profile → source record → file. Claims exist to power tooling: timelines, completeness checks, sources-indexes, exports, review workflows, contradiction detection. The source file is each claim's durable, human-readable home; all *querying* happens against the generated index, rebuilt from disk on demand. Tooling must abstract claims away from readers while depending on them completely; the full design implications live in `TOOLING.md`. The cost of files-as-truth (edit, then reindex) is accepted.

Claims live in a fenced ` ```yaml ` block. The parser does not need the fence; it helps markdown tooling render the claims as a block instead of as loose text, and keeps a value's stray `#` or `*` literal. (Frontmatter needs no fence only because it is treated as a special entity by markdown editors such as Obsidian, which is also why frontmatter links can be clickable and a fenced block's cannot, and why the cross-linking lives in the frontmatter `people:` / `places:` fields (§14), not the claims block.) Inside the claims block, **`persons:` is written one person per line as a quoted, pinned link with the name beside it** (`- "[[p-…|Margaret Cole]]"`), so a reader with no tools sees who the claim is about. The ID is what is read; the name is for the human and may go stale after a rename without breaking anything. `roles:` and `place:` stay **bare IDs** (`roles: {child: p-…}`, `place: l-…`): they repeat people already named in `persons:` a few lines above, and `place_text` already carries the place's name. Readers are forgiving in `persons:` and `roles:` alike: a bare ID, `[[ID]]`, `[[ID|Name]]`, or a name that resolves unambiguously (§18) all name the same person. Claims written by hand without the `yaml` fence are still read under `## Claims`, and the linter adds the fence later.

## 9. Persons

Two tiers (§4): **stub** (script-mintable in bulk, a permanent legitimate state) and **curated** (actively researched, the full file set of §16). **Rule:** every `p-id` referenced anywhere must resolve to at least a stub, or to a person set aside (below).

Stub and curated are the same file shape (§16): the same frontmatter, the same scaffolded body sections, present from the moment a record is minted. Only the `tier:` flag, the couple-folder placement, and how much of the body a human has actually written distinguish one from the other; promoting a stub to curated never creates a section that was not already there, only moves the file, flips the flag, and fills in whatever the stub had left empty, including any scaffolded section a stub minted under an older shape lacks.

**Merging and separating identities.** When two person records prove to be one human: choose a survivor; the other record gains `status: merged`, `merged_into: p-survivor`, `merge_reason:`, `merged_date:` and `merge_moved:` (what moved, below), and its file **persists forever, renamed with a `MERGED-INTO-p-survivor__` prefix** (e.g. `MERGED-INTO-p-de957bcda1__hartley__thomas_p-old.md`) so the tombstone is obvious on disk; IDs never die and every old reference still resolves through the pointer. Name variants, and the person's pages on other sites, each with the day it was last looked at (Appendix A.7), fold into the survivor. Tools resolve references *through* `merged_into`: a claim whose `persons:` or `roles:` still names the merged record counts for the survivor in every derivation, view and export. The linter warns on such a claim, and lists remaining direct references, for gradual cleanup: a warning, not an error, because nothing is lost while the pointer resolves. When one record proves to be two people (conflation): mint a new p-id and reassign each claim's `persons:`/`roles:` entries deliberately (a guided human task, since dividing an identity is research judgment), with both records noting the split and date. **Merged sources.** When two source records prove to be one piece of evidence (a duplicate capture, a better scan processed separately), the survivor keeps the other's s-id in its `aliases:`, the other's files are attached to the survivor, and the other record is removed. Its claims move to the survivor with their ids unchanged, its notes and links are added to the survivor's, and the survivor's `merged_from:` (§14) records what moved, so a merge too old for the undo history (§5 rule 6) can be undone by hand. Two records whose accepted claims are about different people are not one piece of evidence, and are not merged. A citation, a question's `refs:` or a filename carrying the old s-id still resolves to the survivor through that alias, and the linter lists such a citation for gradual cleanup. The asymmetry with persons is deliberate: a merged source's files all move to the survivor, so nothing is left for its record to describe, while a merged person's tombstone still carries the merge reason and what moved.

**What a merge moved.** `merge_moved:` on the merged person's record notes every change the merge made, so a merge that proves wrong can be taken apart from that record alone. It has one entry per file, under the path the file had: `claims` (the ids of the claims that named the merged person), `fields` (the header lists that did: `people`, `subjects`, `relationships`) and `named_both` (which of those named the survivor too). In a claim (its `persons:` and `roles:`) or field that is not in `named_both`, writing the merged person's id where the survivor's is gives back the text as it was. What that does not give back is kept word for word under `changed`: the claim or field it is `in`, its `line` in the file as the merge left it, what it `was`, and what it is `now` (`now` is left out for lines the merge took away, `was` for lines it added). With `links: obsidian` (§18), `links` lists the other lines where a link to the merged person was pointed at the survivor. The names, pages and relationships folded into the survivor, and the lines the merged record itself lost, are entries like any other; the merged record's lines are counted without the five merge fields. The tool that merges writes the note. It quotes other records, so it is never read as a link or a citation, and a record merged without one lacks nothing else.

```yaml
merge_moved:
  - file: sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md
    claims: [c-a63ebf9152, c-d22ce0ac77, c-1b9d4e7a30]   # these named the merged person
    fields: [people]             # and so did this list
    named_both: [c-a63ebf9152]   # this one named both, so its lines are kept
    changed:
      - in: c-a63ebf9152
        line: 54
        was: '    head: p-old'
        now: '    head: p-de957bcda1'
```

**Setting aside.** A person or source the owner finds does not belong in the archive (a branch from an online tree that proved false, a census page that is another man's) is set aside, never deleted. Its record moves to `set-aside/{yyyy-mm-dd}_{slug}/` at the archive root, under the path it had, with a `MANIFEST.md` that gives the reason and every change made, so it can be undone. A person tied to `root_person`'s family by an accepted relationship is not set aside unless the owner overrides. A source goes only with everyone it names, unless the owner takes it out on its own because it was filed by mistake: then it goes with the claims in it, everyone it names stays, and he is shown first each fact and tie no other record gives as fully, with what the nearest other record says. When a record that stays lists the same photo or document he is told so, since two records of one thing are merged, not one of them set aside. When people are set aside, a record that stays loses them from its claims and lists; a claim keeps its place without them when it is a staying person's own life fact (a birth, a death, a census entry) or also ties two people who stay; a claim whose subject goes, or that ties a set-aside person to one who stays, leaves with them, into the manifest. In the records that stay, a sentence that links to it still reads. A citation the site shows as a small number (a `[[s-…]]` with no words of its own on the page of a person, an event, a place or a story, and any link to a claim) comes out with the space before it, and the sentence has one record fewer behind it. A link that shows as words keeps its words; where the site shows the record's title (a proof, a note, a question) the title stays as plain words, in brackets at the end of a sentence; a link to a person becomes the name; a picture of the record comes out with its caption. A question marked `answered` from the record stays `answered`: the tool names it, and he reopens it if the answer went with the record (§17b). A list entry or field that named it (an event's `sources:`, a relationship's `source:`, `copy_of:`, `profile_photo:`) comes off; so does a `profile_photo:` that names one of its photos by the file. A portrait stays when a record that stays lists the same photo: one that names the file is left alone, and one given as the record's ID becomes the file. The photo files are never changed: one that carries the `p-` ID of a person who stays still shows as theirs until the owner takes the ID off it. A photo that somebody living, unknown or restricted keeps off the shared site stays off it when they are set aside, whoever else keeps it off too, and the manifest lists it (§21). A set-aside ID is never reused, and a reference to one is reported, never resolved to a new stub.

```yaml
id: p-de957bcda1                 # required
aliases:                         # link-resolution handles, tool-maintained: the ID first, then
  - p-de957bcda1                 #   the name and the public other names (so [[Thomas Edward
  - Thomas Edward Hartley        #   Hartley]] resolves in the tools, and Obsidian suggests this
  - T. E. Hartley                #   record as you type [[Thomas or [[Ned), plus any human stem
  - Ned                          #   you like. Distinct in purpose from name_variants (display):
                                 #   see §18.
name: Thomas Edward Hartley     # required; preferred display name (convention: the name at birth)
surname: Hartley                 # optional; the sort name, only when chosen by hand (§13)
name_variants: [T. E. Hartley]    # optional; display variants
# name_at_birth: Margaret A. Cole   # optional; birth / maiden name, when it differs from name
# married_name: Margaret Hartley     # optional; a married or later name (his wife's record shows both)
also_known_as: [Ned]             # optional; nicknames, other spellings
                                 #   name_variants, name_at_birth, married_name and also_known_as
                                 #   all resolve [[name]] links to this person; their public
                                 #   values are mirrored into aliases
face_tags: ["Thomas Edward Hartley"]   # optional: EXACT face/people-tag strings meaning
                                 # this person in the photo library (§20) - the durable
                                 # name→p-id resolution; one line here vs retagging photos
profile_photo: hartley-portrait-1895.jpg   # optional; the person's main portrait - shown on their
                                 # profile page and as a small square in the family tree. A filename,
                                 # path, or the photo's s-id, resolved leniently through the photo
                                 # index (§20) so it survives Lightroom moves. Choosing it is the
                                 # owner's decision: it needs no `PUBLISH:` keyword, and public output
                                 # shows it on this person's page and cards even when it shows a living
                                 # person or comes from a withheld source, with a build warning (§21,
                                 # "Photos the owner placed by hand"). A living person has no page there.
sex: M                           # optional; birth-assigned where a record states it; M | F | intersex | unknown
                                 #   (write `unknown` to say it is not known)
living: false                    # required; true | false | unknown - drives export redaction (§19)
birth: 1840~                     # optional PROVISIONAL estimate (unsourced); EDTF; superseded by a
birth_place: Easton, New York    #   birth/death claim. Linter tracks these toward a source.
death: 1941                      #   birth_place / death_place: optional, as written, unsourced,
death_place: Riverton, California   # going with the estimate beside them
tags: [Railroad worker]          # optional; the owner's own labels for grouping people (a trade,
                                 #   a lodge, a project) - never facts; the site shows them under the
                                 #   name, each linking to a page of everyone carrying it, so research
                                 #   status belongs in ## Research Notes, not here
summary: Railroad bookkeeper who raised three children in Fairview.   # optional; who this person
                                 #   was, in one sentence of the owner's words; reads as story (below)
page_sections: map, roles        # optional; extra parts of THIS person's site page the owner
                                 #   turns on (below); one line separated by commas, or a list
site:                            # optional; parts of THIS person's site page to leave off (below)
  hide: [life-map, timeline]
restricted: false                # optional; keeps this person out of public output, and out of packets
                                 #   unless --include-restricted. A type (restricted: by-request) is
                                 #   a no-override exclusion honored by every export path (§19);
                                 #   a picture the owner placed on the site still shows, warned (§21).
relationships:                   # optional; the working surface where relationship claims are
  - to: "[[p-075114a0f8|Caleb Comstock Hartley]]"   # forgiving target: name, [[name]], or [[p-id]]
    type: parent                 #   the ROLE; subtype names the NATURE (§8.2)
    subtype: biological          #   omit for biological (the default)
    claims: ["[[c-90ad2e11b7]]", "[[c-4b1e07d2a9]]"]   # every claim that backs this tie (preferred)
                                 #   or source: [[s-…]]; optional to write, required for the entry to
                                 #   count complete. No link = a belief. One entry per person and role.
  - to: "[[Walter Doe]]"         # an unsourced belief: jotted before evidence is filed
    type: parent                 #   linter lists it as needing a source, never rejects it
    status: hypothesis           #   a working answer built on: drawn as a guess, never exported (§17)
    hypothesis: h-4f20aa91c3     #   optional; the working answer it rests on - the question entry
                                 #   saying why it is believed and what would settle it (§17a)
created: 2026-06-10
tier: curated                    # stub | curated
# ---- optional extensions (Appendix A) ----
# no_known_marriages, no_known_children (A.2) · gender, external_ids, external_reviewed, external_duplicates (A.7)
```

The person record is identity, flags, and prose; sourced facts live with evidence, as claims. Tools write the frontmatter keys in the order shown above (`id`, `aliases`, `name`, `surname`, …, `created`, `tier`); a reader must not depend on order.

**Provisional vital estimates.** The record may carry optional **provisional** `birth:` / `death:` estimates: the unsourced date the researcher knows before finding the record, which most genealogists expect to record as a core data point. They are assertions of current knowledge, not sourced facts, and recording what is known before it can be proved is a legitimate starting state, not an error. Like any fact they want a source: add a `birth`/`death` claim tagged to the person, and that sourced claim supersedes the frontmatter estimate. When run, the linter matches the provisional `birth:`/`death:` values against sourced birth/death claims to keep them aligned, and lists any still needing a source.

**The summary line.** `summary:` is one sentence saying who the person was ("Railroad bookkeeper who raised three children in Fairview"), in the owner's words. It reads as story, never as fact (§18): it carries no citation, and no tool reads a fact out of it. It always holds the owner's own text: an AI may talk about who the person was, but the line stored is one the owner writes himself, so the field never holds AI-drafted text (§6). No tool writes it, and a shared build never makes one up. The site shows it under the person's name; a living, unknown or restricted person's summary never appears in public output (§21). It is not the generated summary lines under a profile's H1 (§16), which are facts with citations. A place's summary is the first paragraph of its page's `## Description` (§15), and an event's is its own `summary:` line (§15a), never cut from its story, each read after `AI-DRAFT` spans and private fences are dropped (§16c). A person, place or event with none shows none.

**Leaving a part off a page.** `site: hide:` lists parts of this one page to leave out of the site, by the names in TOOLING §12 ("Section names"): `site: {hide: [life-map, timeline]}` leaves out the life map and the timeline, heading, box and link in the page's own menu, in every build of the site. A source record (§14) and a place's page (§15) take the same key, with that page's own names. It is how the page looks, not privacy: the words stay in the archive and the workbench still shows every part, and whatever §19 and §21 keep off the shared site stays off it whether or not it is listed. A name that page does not have, or a `site:` that is not a block holding `hide:` as a list of words, is reported and changes nothing on the page. `fha site hide` writes it.

**Optional page sections.** `page_sections:` turns on parts of this one person's site page (in every build of the site) that most pages do without, because most people's records hold too little to fill them: `map`, under the timeline, a map of the registered places of the accepted claims about them that the page shows, each at its coordinates (or those of the first place it is `within:` that has some), numbered in date order, with undated claims left off; and `roles`, a panel beside the key facts of what they did, from their `education`, `military` and `occupation` claims and their `relationship` claims of subtype `member-of`, `employer` or `employee` on which they are the member or the employee. It is written as one line with the names separated by commas (`page_sections: map, roles`) or as a list, in upper or lower case. A part shows only when it is turned on and has something in it: a role from an accepted claim the page may show, or at least two different places with coordinates on the map. Neither part shows anything the rest of the page could not: on the shared site a restricted place (§15) is pinned as the nearest place above it that is not restricted, and left off when there is none, and no role comes from a restricted claim or record (§19). There is no archive-wide setting: each person's line is the owner's choice for that person. A name the tools do not know is reported and changes nothing on the page; new names join the list here, the way a claim type joins §8.2.

A person's `name` and each public value of their other-name fields (`name_variants`, `name_at_birth`, `married_name`, `also_known_as`) are mirrored into `aliases:`, after the ID, so a `[[Thomas Edward Hartley]]` link resolves to that person in the tools without the unique ID, and an editor that reads `aliases:` (Obsidian) suggests the record when the name, a nickname, a birth name or a married name is typed after `[[`. Every tool that writes a name keeps the mirror in step; the linter reports a record whose mirror is behind (TOOLING §3). People can share a name, though: if two `John Smith`s exist, the linter flags an **alias clash**, and the clashing name is pinned to its ID (`[[p-…|John Smith]]`). The link keeps both the stable unique ID and an easy-to-read name. An entry in any of those fields may be written as a `{value:, restricted: true}` mapping rather than a bare string when the name should stay private: a prior name someone no longer uses, for instance. It still resolves internally (so existing links keep working) and is redacted on export (§18, §19). It is never mirrored into `aliases:`, where it would sit as plain text with nothing marking it private, and a public entry with the same text is not mirrored either; the tools take a restricted name out of `aliases:` when they find it there. It is the general `restricted` marker (§19) applied to a name, not a separate mechanism.

The optional `relationships:` block is the human-writable surface where relationship claims are applied to the lives they concern. Each entry names the other person the forgiving way (a name, a `[[name]]` tag, or a pinned `[[p-id|Name]]`, settled by the tools), a `type` (the role: parent, child, spouse, sibling, …), and a `subtype` (the nature of the bond, §8.2). A **sourced** entry links its backing with `claims: ["[[c-…]]", …]` (every claim that backs the tie) or `source: [[s-…]]`; the link is optional to write, required for the entry to count complete, and the linter reconciles each linked claim against the tie it is the durable home of. **One entry per person and role:** a second record proving the same tie adds its claim to that entry's `claims:` list, never a second entry, so the block lists each person once however much evidence stands behind them. An **unsourced** entry carries `status: hypothesis`: a guess the researcher is building on before it can be cited (step 3 of the research ladder, §17a). It is listed as needing a source, never an error; the tree and the site draw it as a guess, and exports leave it out. It may name the working answer it rests on with `hypothesis: h-…`, so the reason for the guess and what would settle it are one link away from the tie they concern; a link to an `h-` id no question entry defines (the guess was ruled out, or the id is mistyped) is reported. This mirrors the provisional `birth:`/`death:` pattern above: most of what is known about a person begins as an unsourced jotting and graduates when the source is found and mints the claim. **Graduating is the same entry, not a second one:** once the tie is sourced, the guess and the sourced entry are one tie (one entry per person and role), so the claims join that entry, `status: hypothesis` goes, and a `hypothesis:` link stays as the record of which working answer the evidence settled, as it does on a claim (Appendix A.4). Tools never make that change themselves, since the guess is the owner's own lines and often carries a note on why it was believed: a guess left beside an entry citing an accepted claim for the same person, role and nature is reported, for the owner to fold in.

Two parents of differing nature sit side by side as equally valid edges (a biological and an adoptive father, a gestational and a genetic and an intended mother), never a contradiction. The claim stays canonical: delete the block and a reindex rebuilds every sourced edge from claims, while the unsourced guesses stay here. The linter records the reciprocal edge on the other person automatically (a `child` edge here implies a `parent` edge there, pointing at the same claim) and offers to add a missing mirror rather than asking the human to write both ends by hand. Accepting a kin claim applies it: the tools add each entry it owes (or add the claim to the entry already there for that person and role) on each person it connects whose record keeps the block, and never start a block on a record without one, since a block, once there, is expected to list every tie. An entry citing the claim's source with `source:` already applies it. Correcting a claim that stays accepted (who is on it, their parts, its type or subtype) undoes only what the claim itself made: it leaves an entry's `claims:` list when it made that tie as it read before and does not as corrected, and joins the entries it owes now. Where another accepted claim makes the same tie, the entry stays and cites that one. Otherwise it is removed with the claim only when its text is, line for line, exactly what a tool writes for that tie. Any other entry is the owner's: the claim comes out of it and every other line stays, and when it is left citing no evidence it is named, with the command that takes it away. An entry that cites the claim for a tie the claim never made (a census cited on a tie the owner typed) is left as it is, and named the same way. Disputing, rejecting or superseding the claim, or moving it from accepted back to suggested, takes it out of every `claims:` list, with another accepted claim that makes the tie cited in its place, and never removes an entry: one left citing no evidence is named for the owner to keep or delete. An empty `relationships: []` is still a list the person keeps.

## 10. Identifiers

The system does not expect a human to create an ID. A person references records by **filename and name**; the **ID is the machine identity**, assigned by tools, not by people. A hand-written record may carry no ID until a tool first touches it, a valid pre-machine state (§4); on contact a tool mints the ID, records the filename/name as an alias so existing name-links keep resolving, and maintains it thereafter.

The ID is the more durable identity. A filename is mutable and can collide; an ID is immutable and unique (format below), so machine references hold across renames, spelling changes, and duplicate names. Name-based references work while names stay unique; IDs are stronger, which is why tools assign one to every record.

```
{type}-{10 random Crockford Base32 characters}   e.g.  p-3kq9v8x2m1, s-7n4hp0wztb
```

- **Written all lowercase, matched without regard to case.** The canonical form is lowercase, prefix included (`p-`, `s-`, `c-`, `l-`, `h-`, `e-`), and every tool writes it that way. Every reader matches IDs case-insensitively, so a human who types `p-3KQ9V8X2M1` is never wrong, and an asset filename or embedded keyword written with an uppercase prefix by an older tool needs no repair.
- The type prefix (`p`/`s`/`c`/`l`/`h`/`e`) is the **only** meaning an ID carries, safe because a record never changes type. Nothing else is ever encoded: no dates, names, or sequence. Anything correctable (in genealogy: everything) lives in metadata.
- **Alphabet:** Crockford Base32, `0123456789abcdefghjkmnpqrstvwxyz` (the letters `i l o u` are deliberately omitted to avoid confusion with `1 0` and accidental words). Because matching ignores case, an ID can never collide with itself across a case-insensitive filesystem (macOS, Windows).
- 10 Base32 chars ≈ 32¹⁰ ≈ 1.1 × 10¹⁵ values (~50 bits): collision probability at family scale is vanishingly small, and the linter checks for duplicate IDs anyway, so a rare collision is caught.
- **IDs are immutable:** never changed, never reused, including for deleted records.
- **No registry.** IDs are random, so no counter or ID database exists. **The archive itself is the registry**: every record carries its ID, so the set of used IDs is always derivable by walking the tree. Minting tools generate a candidate and check existence (against the tree, or the rebuildable index as a cache). Two machines mint independently. Sequential IDs are rejected precisely because they would require the registry this design avoids.
- IDs are assigned **on need** (at processing), never in bulk to unprocessed files (§7).
- **Minting is the machine's job.** `fha id mint` (or any tool, on first contact with an id-less record) generates a candidate and checks it appears nowhere in the tree. A human may mint one by hand (ten characters from the alphabet above, checked absent), but nothing requires it.

## 11. Dates: EDTF everywhere

All dates in archive records use **EDTF (ISO 8601-2)**:

| Need | EDTF |
|---|---|
| Known year | `1850` |
| Circa | `1850~` |
| Decade | `185X` |
| Year + month | `1850-05` |
| Month approximate | `1850-~05` or `1850-05~` (tilde before or after month; both valid EDTF Level 1) |
| Day approximate | `1850-05-~20`; `1850-05-20~` makes the whole date approximate |
| Uncertain | `1850?` |
| Before | `[..1920]` |
| After (on or after) | `[1920..]` |
| Interval | `1871-02/1871-03` |

Each meaning has one spelling, in one bracket convention. `[1920..]` is the mirror of `[..1920]`: a burial record that gives only the death date ("buried on or after 30 Sep 1880") is `[1880-09-30..]`, which neither drops the date nor invents an upper bound. The EDTF Level 1 open interval `1920/..` is deliberately **not** accepted as a synonym, to keep the archive's date dialect small.

The one exception is embedded photo metadata, which cannot hold partial dates; §20 defines the bidirectional mapping to the keyword-pattern system used there.

**Calendar quirks.** `date:` is always a date in today's (Gregorian) calendar, the calendar EDTF is defined in. `value` keeps the record's own words: a double date like "11 Feb 1731/32", an Old Style or Orthodox register date, a regnal year, a feast day or a Hebrew date. When the record used another calendar, convert it: an Old Style day becomes the same day in today's calendar (10 to 13 days later since 1582, by century: "11 Feb 1731/32" is 1732-02-22), a double-dated year is read as the later year, and a feast or Hebrew date becomes its day. Before 1752 England, Ireland and the British colonies began the year on 25 March (Scotland from 1600 began it on 1 January), so a date or a feast from 1 January to 24 March written with one year usually belongs to the next year by today's count: when the record counts years that way (an English parish register usually does), convert it as the double year it stands for, or give `fha date feast` the later year (`notes` says the record wrote one year), and when that is unclear, keep the year as written and say so in `notes`. `notes` says which calendar the record used and that `date:` was converted. An Old Style month alone is written as the record gives it (with the same 25 March rule for January to March), since converting it would only move its edges by days; a year alone is written as the record gives it too, though where the year began on 25 March it reached into the next one. A Hebrew month or year alone covers parts of two of today's months or years, so `date:` is the interval from its first day to its last, each converted on its own ("1 Tishrei 5650" and "29 Elul 5650" give 1889-09-26/1890-09-14). When a conversion has two answers (a Western feast between 1582 and 1752, plain Adar in a Hebrew leap year), the record's place or context picks one, and when nothing does, the human is asked. Every tool compares `date:` values across people (ages, order, the family calendar, the plausibility checks), so they must all be in one calendar. `fha date convert` and `fha date feast` do the conversion (TOOLING §4b); never convert a date in your head.

---

# Part III: Physical Format

## 12. The on-disk tree

```
family_archive/              ← the root (default name; rename freely - nothing parses it)
  START_HERE.md              ← the first page for anyone who opens the folder, written for a
                                 reader with no tools: who the family is, how to read a
                                 record. The owner's file once written (no README.md here)
  fha.yaml                   ← config + root mapping (§12.4)
  AGENTS.md  CLAUDE.md       ← agent operating instructions (harnesses look for them here)
  fha  fha.cmd  serve.cmd    ← the launchers
  docs/                      ← every other document: SPEC.md and TOOLING.md (the archive
                                 carries its own spec), GETTING_STARTED.md (the owner's
                                 first day), CHEATSHEET.md, and the rest of the manual
  ── plain-text core (git-versioned) ──────────────────────────
  sources/{type}/            ← RECORDS: one .md per source (census/, newspaper/, photos/, …)
  people/
    NNN <Couple folders>/    ← direct line, Ahnentafel-numbered (§12.2)
    connections/             ← everyone else, anchor-numbered (§12.3)
    stubs/                   ← holding pen for people not yet placed
  places/places.yaml         ← single-file place registry (§15)
  places/{slug}_{l-id}.md    ←   a place's page (human-owned, once asked for) or its generated
                                 note (Obsidian link mode only) (§15)
  events/{slug}_{e-id}.md    ← RECORDS: one .md per event record (§15a); none until one is promoted
  notes/                     ← general research workspace (§17)
  notes/obsidian/*.base      ←   ready-made Obsidian tables (Bases), Obsidian link mode only; written once, then the owner's
  notes/obsidian/canvas/*.canvas ←   generated family canvases, Obsidian link mode only; rebuilt each run
  set-aside/                 ← records the owner set aside, one dated folder each with its
                                 MANIFEST.md (§9); none until something is set aside
  ── assets (mappable elsewhere via fha.yaml; not git-pushed if local) ──
  photos/                    ← ASSET TREE: the photo library, arranged by its owner (§12.4, often
                                 external); photos the archive files land in _from-archive/ (§12.1)
  documents/{type}/          ← ASSET TREE: scans, clippings, recordings, transcripts; one
                                 `{slug}_{s-id}/` folder per multi-file source (§12.1)
  inbox/                     ← STAGING: new scans/downloads before filing (§12.1; mappable)
    processed/               ←   originals of items already filed, kept for a look before deleting
  ── machinery and disposable output (never the truth) ──
  .fha/                      ← the vendored tools and site design; refreshed by `fha update-tools`
  .cache/                    ← tool caches (index.sqlite, photos.sqlite), rebuilt from the records,
                                 and the undo history (§5), which is not; leave it to the tools
  generated/                 ← built output (the site, standalone views, galleries); regenerable
```

**Source record folders.** A source record's folder is named for its `source_type` value (`sources/newspaper/`, `sources/vital-record/`, `sources/census/`), with two exceptions: `photo` records live in `sources/photos/` and `proof-argument` records in `sources/proofs/`. Tools file new records this way. A record in any other folder is still valid (folders are a projection (§2)) and is read the same.

**Files in `notes/` that tools read.** Besides the research workspace of §17:

- `notes/narratives/{slug}.md`: the owner's write-ups of stories (§17e); `fha site` gives each one marked `share: true` a page.
- `notes/site-pages/pages.yaml` and the `.html` files beside it: finished web pages of the owner's own, which `fha site` copies onto the site as they are (§12.5).
- `notes/home.md`: the site homepage's introduction, plain markdown written by the human (or drafted by an AI and accepted); `fha site` shows it when present.
- `notes/discoveries.md`: the log of research wins, appended by `fha confirm discovery`.
- `notes/cooccur_dismissed.json`: pairs of people the human has said are *not* connected, and pairs he has said are *not the same person*, written by `fha confirm dismiss` and taken back by `fha confirm undismiss`, and event candidates he has said are *not one event* (§15a), written and taken back by `fha confirm event`, so the report stops suggesting them.
- `notes/gedcom-imports/{slug}_{s-id}.csv`: one per `fha gedcom import`, saying which person record each person in the imported file became, so a newer download of the same tree finds the same people (TOOLING §13a2).
- `notes/research-log.md`: the research log of every search, by hand or by `fha capture` (§17).
- `notes/questions.md`: open questions and working answers (§17).
- `notes/records-to-get.md`: the records known to exist and not yet in hand, by where they are ordered or seen (§17d).
- `notes/surnames/{surname}.md`: notes about one family name, plain markdown written by the human (or drafted by an AI and accepted). `{surname}` is the name folded to plain lowercase letters, digits and hyphens (`kowalski.md`), or for a name in another alphabet the file name of its site page. `fha site` shows the text on that surname's page; an optional `also:` list in its frontmatter names other spellings that belong on the same page.
- `notes/obsidian/People.base`, `Sources.base`, `Places.base`, `Events.base`: ready-made Obsidian tables (Bases) of the people, sources, places and event records, written by `fha views places` and `fha views refresh` only with `links: obsidian` (§18), and only when `notes/obsidian/` does not yet exist; an archive already in Obsidian mode gets `Events.base` once, the same write-once way (TOOLING §3e). They own no data (§3, the working interface is never the truth): each reads what the records already say, so deleting one loses nothing. Obsidian saves the owner's column and sort changes into them, so after the first write no tool rewrites or removes them. They sit outside `people/`, `sources/`, `places/` and `events/`, so no record tree holds a file that is not a record. `fha views canvas` (and `fha views refresh`, with `links: obsidian`) also writes one JSON Canvas file per direct-line family into `notes/obsidian/canvas/`. A canvas names files and holds no data (§3), so it is rebuilt on every run and deleting one loses nothing; a file there that the tool did not write is never touched, and nothing reads a canvas back.

Each is optional; a missing file means "nothing recorded yet".

The **plain-text core** (records, people, places, notes, the docs) is small and designed to be **git-versioned**; that is the change log. **Assets** (photos, documents, inbox) are large and binary; they may live inside the root (then git-ignored) or, more often, on a separate drive mapped via `fha.yaml` (§12.4). The root's default name is `family_archive`; rename it freely; no tool parses the root's name.

### 12.1 Assets and records are fully separated

**No asset ever lives inside a record folder.** All original files live in the asset trees; source records reference them in place by path. Subdividing asset trees (by type, then decade) is free; folders are projection.

**Staging and filing.** New material (scanner output, downloads) lands in `inbox/`. **Filing** (taking a file from `inbox/` into the right asset tree) is the one sanctioned *move* of a file, performed by human or agent at intake. When `fha process` files an item it copies the file, byte for byte, into its asset tree and then moves the inbox original to `inbox/processed/`, under the same relative path it had in the inbox (less a leading triage folder named in `fha.yaml`'s `inbox_triage_dirs:`, §12.4). When the last file of a bundle folder is attached to an existing source, the folder's `notes.md` is parked with them, so one capture never ends up in two folders. Nothing is deleted: removing the parked originals is the human's decision, made after a look. The "originals never move" rule applies from the moment a file is filed, except for the moves that keep a source's files in its own folder and the move of a set-aside source's files (below). One narrow correction is likewise sanctioned: **`fha process refile`** moves an already-filed original **across** the two asset roots when the original filing decision was wrong (a scan processed as a document that belongs in the photo library, or the reverse), updating the record's `files:` inventory and `## Notes` in the same transaction. It is a correction of filing, not a reorganization tool; moves *within* a root remain free (folders are projection) and are healed by `fha reconcile`.

**Where a filed photo goes.** The photo library is arranged by its owner, usually in a photo tool such as Lightroom. A photo the archive files into it (out of the inbox, or by `fha process refile`) goes into the folder the human names (`--dest`), or else into one folder of the library kept for the purpose: `_from-archive/`, or the folder `fha.yaml`'s `photos_filing_folder:` names (§12.4). One folder keeps the library's top clean and shows the owner what the archive has added. A photo filed beside a source's photo (`--more`) goes into that photo's folder. Tools never move a photo within the library after it is filed (refile's correction across the roots aside); the owner may move it anywhere, and `fha reconcile` re-ties the record.

**Source stubs (the half-formed middle state).** Between "raw file in the inbox" and "fully processed Source" sits a deliberate intermediate: a **source stub**, an asset (or no asset at all) paired with rough, unprocessed notes capturing *why this matters and what it is*. A stub has two equally first-class origins: **created by hand** (the human drops a scan in the inbox and writes a plain notes file beside it ("Grandma's photo, that's her brother on the left, probably 1925, from Aunt Mary's album"), or jots a note with no asset yet at all) or **pre-filled by capture** (the browser companion; TOOLING.md §13b, designed in full in TOOLING_INGESTION.md). The format is identical; the only difference is who typed the notes.

A stub is a plain Markdown notes file:

- **Lone sidecar** for a single asset: `photo.jpg` + `photo.notes.md` beside it (paired by basename).
- **Bundle folder** the moment there's **more than one file** (or none): `inbox/hartley-interview-2024/` holding `interview.mp3`, `interview-transcript.md`, and `notes.md`, or `inbox/2026-06-12-ancestry-census/`, or `inbox/grandmas-album-scan/`. A multi-version item (a recording plus its transcript, a document plus a translation, a photo plus its back) is **always a bundle folder in the inbox**, never a naming convention, because a stub has no s-id yet and the folder is the only thing grouping the files. The single `notes.md` is the stub for the whole bundle.

The notes file is **freeform-first**: the body is whatever the human wants to say, and a *light, optional* YAML frontmatter holds any structured hints that happen to exist (a captured recipe's citation fields, a parsed person, a source-type guess, and (for a bundle) optional per-file role hints like `recording` / `transcript`). A notes file written by hand may skip the frontmatter entirely and hold only prose; capture fills more in. Notes made for a bare file say `needs_info: true` (§14), which passes to the source record. It carries **no s-id**: a stub is *pre-source*, exactly as an untagged photo is pre-source; processing is what mints the ID and promotes the stub into a real source record (§14). Either way, **processing reads the stub as its starting point** rather than working from a blank page: the human's notes and any person/vital hints become `suggested` claims and scaffolding for review, never accepted facts.

**At processing the bundle folder dissolves:** one s-id is minted for the source; each file is filed into its asset tree carrying that shared s-id via the `[-role]` filename grammar (documents root, §13) or its `SOURCE:` keyword (photos root); the files' roles populate the source record's `files:` inventory; and the stub's notes flow into the record's `## Notes`. **Identity moves from the folder to the shared ID** (§14). An unworked stub is a legitimate resting state, like any inbox item: "captured or jotted, not yet processed."

**A source with more than one documents-root file has its own folder.** Its files live together in `documents/{type}/{slug}_{s-id}/` (`{type}` the record's `source_type` folder, as under `sources/`; `{slug}_{s-id}` the record's own file stem), so a person opening the drive in a file browser sees where one record ends and the next begins (§1). A source with a single documents-root file may stay flat in `documents/{type}/`. The rule holds for the life of the source:

- **Filing:** a bundle, or a document with a back, files into its source folder. A file attached with `--more` to a flat single-file source creates the folder and moves the first file into it beside the new one.
- **Retyping:** when a record's `source_type` changes, its documents-root files move to the new type's folder with it.
- **Shared files:** a file that several source records list (one DNA inventory covering several kits) belongs to none of them alone; it stays flat in its type folder.
- **Interview sessions** follow the same rule under their long-standing name, `documents/interviews/{interviewee}-{yyyy-mm-dd}/`. A session can hold many recordings, and its folder is how a listener finds the parts of one conversation in order.

The folder is still projection: the s-id in each filename stays the identity, a human who moves or renames the folder breaks nothing, and `fha reconcile` re-ties the paths. `fha reorganize` brings an archive filed under the older flat rule into line.

**Set-aside files.** A set-aside source's documents-root files sit in `_set-aside/{yyyy-mm-dd}_{slug}/` inside their root, under the paths they had (§9). They stay on the same drive and in the same backup as the rest of the root, and the tools that walk the root for documents skip `_set-aside/`. Photos never move when their source is set aside; the manifest lists them.

**Processing** = creating a source record for a file, the operation `fha process`. Identity marking depends on the root:
- **Documents root:** the original is renamed to append `_{s-id}`, the one sanctioned *rename* of a filed original: *its filename only, never its picture, sound or text* (where the file sits is §12.1's source-folder rule, not the rename's). Prior name preserved as `original_filename` (provenance). A file whose format holds embedded metadata (TIFF, JPEG, PNG, WebP, PDF) also carries the `SOURCE:` keyword (§20 rule 3): a metadata write of the kind §5 rule 1 sanctions, not a content edit, and the third carrier, which survives a sync tool, an export or a rename that changes the filename.
- **Photos root: files are NEVER renamed while they live there**, because renames break the Lightroom catalog (links, edits, collections); the lone exception is the rename at the crossing when `fha process refile` carries a file OUT of the photos root (§12.1). A JPEG saved as `.jfif` or `.jpe`, names photo programs pass over, gets its `.jpg` name before it enters, as its copy is filed (`original_filename` keeps the old one). Identity carriers for photos are the embedded `SOURCE: s-xxxx` keyword (written via exiftool during processing, into every keyword field a photo manager reads, §20 rule 3, so the photo library can read it in) and the source record's `files:` inventory: two carriers instead of three; keyword search (photo index, Lightroom itself) replaces filename search for photos.

Reorganizing or rescanning assets must never orphan a source or claim; the record, not the path, is the identity.

### 12.2 People: Ahnentafel couple folders

**Folders.**

- One folder per **direct-line ancestral couple**, numbered with the even (male-partner) Ahnentafel number; the wife's number is the folder's plus one (a child at position n has father 2n and mother 2n+1, so folder 040 holds positions 40 and 41). Root: **#1 = the children, collectively**, valid because full siblings share one ancestor tree. (#2 their father, #4 his father, … T.E. Hartley = 040.)
- Folder names are free-form human convenience (spaces, `+`, bracketed child lists): `040 Thomas Hartley + Margaret Cole [Ethel + Frances + Calvin + Edward]`. **Folder names carry no machine meaning**; scripts never parse them (files inside are self-identifying). Bracket lists (and the `+ second spouse` half of the name) may drift until a tool refreshes them from relationship claims (a tool-created folder starts with one partner's name; the refresh adds the other once both are curated there).
- A couple folder contains both partners' person files and the stub/person files of their **non-direct children**: that is where a human looks for an ancestor's siblings.
- Direct-line children get their own numbered folder, never a subfolder.
- **A direct ancestor's non-ancestral marriages** get suffix folders sorting beside the ancestral one: `040b Thomas Hartley + (second spouse) [children]`. Occupants beyond the ancestor are connections-tier people; half-siblings of the line live here.
- Ahnentafel's even/odd convention is a sorting convenience, not an assumption; use one partner's even number consistently; nothing in the model requires opposite-sex couples.
- A person who occupies **multiple Ahnentafel positions** (cousin marriage, endogamy, pedigree collapse) **homes to the lowest position number**; their files live in that one couple folder, and every higher position carries a cross-link entry in its folder's bracket list (`Thomas Hartley (also no. 128 - see 040)`). The lowest-number rule is deterministic, so placement and bracket refreshes are stable across runs. The folder is a projection, so the cross-link lives in the regenerated bracket text, not in an extra file.

**Numbering.** The whole tree is a projection, regenerable from the claims that record parentage; Ahnentafel numbers are derivable, never stored in records.

- **The anchor.** `fha.yaml`'s `root_person` (§12.4) names **the person this archive is centred on**, not necessarily #1 itself. `root_generation` says which position they occupy:
  - **`self`** (the default; omitting the key means this) puts `root_person` at #1.
  - **`children`** puts `root_person` at #2, leaving #1 to `root_person`'s own children, collectively. This is the way for a researcher who is the anchor but is not the youngest person on the direct line to be numbered without naming a child as `root_person`, and the only way for a childless researcher to be numbered at all.
  - Any other value is rejected by the same tools that check the anchor (`fha lint`, `fha views brackets`), never silently read as `self`.
- **Anchor `self` at the youngest generation.** Under `root_generation: self`, any full sibling works as `root_person`, since siblings share one ancestor tree. A `root_person` who has a child in the archive is one rung up from #1, and every ancestral couple below then derives one generation high. The folders cannot show that mistake, because placement checks only ask whether a folder's number matches the number this same walk produced, so an archive numbered wrong throughout matches itself. The tools therefore check the anchor itself and report a `root_person` with a child on record while `root_generation` is `self` (`fha lint` and `fha views brackets`). It is a **warning, never an error**: a researcher anchoring at themselves with `root_generation` left at `self` is making a legitimate choice, and so is re-anchoring downward later. The warning is silent under `root_generation: children`, which says outright that a child on record is the intended shape.
- **Re-anchoring.** Either edit moves every number: pointing `root_person` at a descendant re-anchors the whole tree down a generation (the researcher's children become #1, researcher and spouse #2/#3, and every ancestral couple's number doubles), and setting `root_generation: children` shifts the same generation without renaming `root_person`. After either edit, one previewed pass realigns the already-promoted folders: `fha index`, then `fha views brackets --realign` (TOOLING §7). The reindex comes first because `fha.yaml` is part of what decides whether the index is stale, and the realign refuses to rename folders from stale data.
- **Which edges number.** Tools compute every ancestral couple's Ahnentafel number by following only the **genetic** parent edges among accepted, non-negated claims (`subtype: biological`, which is the default, and `surrogate-genetic`, `donor-sperm`, `donor-egg`). A parent edge comes from a `relationship` claim or from the `roles:` map of a `birth` claim, which are the same fact written two ways and reach the pedigree as one (§8.3). Social and legal parent edges (`adoptive`, `step`, `foster`, `guardian`, `surrogate-gestational`, `social`) are shown in the folder's bracket list and the relationship views, clearly marked, but are not numbered into the pedigree.
- Tools also verify and correct folder placement (see `fha views brackets`, `TOOLING.md §7`).

### 12.3 Connections (everyone beyond)

Ancestor siblings' lines, in-laws, and non-family (friends, associates, neighbors: the genealogical "FAN club", since researching the people *around* a family often gets past a brick wall) live flat in `people/connections/`, as ordinary **§13 person files**:

```
cole__susan_p-s5a8g87at3.md          Margaret's sister - anchors through couple 040
layng__charley_p-ajnng40q36.md       Thomas's lodge brother - anchors through couple 040
```

The **anchor** is the nearest direct-line couple: every non-direct person anchors to the *family member they connect through*. A friend of Thomas Hartley anchors through Thomas's couple; Margaret's sister's husband anchors through Margaret's. The anchor is **derived, never encoded in the filename**: it follows from the person's relationship claims, and tooling answers "everyone around couple 040" as a query (`fha find --related`), not a filename prefix. A file may carry the anchor as a plain comment for the browsing human, the way the example archive's connections do. One filename grammar everywhere means connections sort by surname beside every other person file, survive the same renames, and need no second dialect for tools or search to learn.

### 12.4 Asset roots (the records/assets split)

The plain-text core and the asset libraries are **physically separable by design**. The photo library especially predates the archive, is managed by an external photo library tool (such as Lightroom), and warrants its own backup/sync policy; documents and the intake staging area may likewise live elsewhere. Roots are configured in `fha.yaml`, never hard-coded:

```yaml
# fha.yaml - plain, hand-editable archive configuration
root_person: p-xxxxxxxxxx    # the person this archive is centred on. Enables folder-number
                              # verification and person placement via `fha views brackets`.
                              # Omit to disable Ahnentafel tooling.
root_generation: self         # self (the default, also when omitted) = root_person is #1,
                              # father #2, mother #3, … - any full sibling works here, since
                              # siblings share one tree.
                              # children = root_person is #2; #1 is root_person's own children,
                              # collectively (§12.2) - anchor at root_person's own generation
                              # without naming a child as root_person.
roots:
  photos: C:/Photos          # absolute path (external library), or "photos" to keep it internal
  documents: documents       # relative → under the archive root
  inbox: C:/Photos/_inbox    # staging may sit inside the photo library's own workflow
backup:                      # optional: where `fha backup` writes its dated zips (absolute, or
  path: D:/ArchiveBackups    # relative to the archive root - same tolerance as roots: values).
                              # Default: a "{root-folder-name}-backups" folder beside the archive.
                              # Must resolve outside the archive and its asset roots (TOOLING §13e).
photos_ignore:               # optional: fnmatch patterns, relative to the photos root, that the
  - Flickr Export            # photo catalog (`fha photoindex`, TOOLING §9) skips entirely - for
  - '*.tif'                  # material inside the library that is not the archive's subject.
photos_filing_folder: _from-archive   # optional: the folder of the photo library a photo is filed
                              # into when no folder is named (§12.1). A path relative to the photos
                              # root, inside it, not a folder photos_ignore: skips; the default is
                              # _from-archive. A value that breaks these rules stops photo filing
                              # until it is fixed.
```

The other keys, all optional:

```yaml
inbox_triage_dirs: [review, already-existing]   # sorting folders inside the inbox; left out of
                              # the path an original is parked under in inbox/processed/. Names only.
intake_defaults:              # standing rules: what an item filed from an inbox folder is. First
  - match: "Postcards/**"     #   match wins; an explicit --type or a notes source_type: overrides.
    source_type: letter       #   Patterns as photos_ignore:, relative to the inbox. Never "photo".
originals_backup: D:/PhotoOriginals   # one untouched copy of each photo or scanned record is kept
                              # here BEFORE fha first writes metadata into it. Must be outside the
                              # archive and its asset roots; if the copy cannot be made, the write
                              # is refused.
capture_staging: C:/Users/me/Downloads/fha-inbox   # where the browser add-on drops captures for
                              # `fha capture --ingest`; not an archive root.
browser_extensions: extensions   # folder where `fha update-tools` keeps the optional Seen It add-on
                              # current; `none` = the owner declined it.
biography:
  style: chronicle            # chronicle (fact-forward, the default) | narrative (story-driven)
links: id                     # id (the default) | obsidian: how tools write a link (§18)
place_kinds: [mill, ferry]    # words added to the list of place kinds (§15); the built-in
                              # words still count. `place_kinds: mill, ferry` is the same list
promotion:
  claims_threshold: 5         # accepted facts on a stub before tools suggest curating it (default 5)
views:
  completeness_line: false    # true adds the Records line to each profile's summary lines (§16)
site:                         # `fha site` presentation
  archive_name: The Hartley Family Archive   # site title (default "Family History Archive")
  hero: hartley-portrait-1895.jpg   # homepage banner: a photo reference, or a mapping
                              #   {image:, title:, tagline:, focus:, portrait_size:}; focus is the
                              #   part of the photo kept in view ("center 30%"), portrait_size how
                              #   wide the featured ancestor's picture stands (small | medium |
                              #   large, default medium); with no photo, or one that cannot be
                              #   published, the homepage has no banner photo
  home_person: p-xxxxxxxxxx   # whose pedigree the family chart page shows (default: root_person)
  home_pedigree_generations: 5   # generations of that pedigree (default 5, at most 8)
  featured_person: p-xxxxxxxxxx   # the homepage's featured ancestor (default: none; nothing on the
                              #   homepage is chosen by who the root or home person is)
  featured_article_min_words: 150   # no longer used (the homepage features no article); still
                              #   read so an older fha.yaml raises no warning
  ancestry_tree: "382013742308"   # the owner's Ancestry tree number: a person whose
                              #   external_ids ancestry: is a person number alone is linked
                              #   there (A.7); without it such a person gets no Ancestry link
  base_path: /family/         # only for a site kept in a folder of its web address: the
                              #   folder, so the 404.html page's links start there (TOOLING §12);
                              #   without it that page still looks for its folder with a script
  fan_degrees: 180            # how far the Charts page's fan opens: 180 (the default), 270 or 360
  fan_generations: 5          # how many generations the Charts page opens on (1 to 6, default 5)
  picture_workers: auto       # web pictures made at once while building (auto, or a whole number)
  completeness_rings: false   # no effect on the shared site; the workbench shows the ring (TOOLING §12)
  calendar: false             # "This month in the family" on the homepage (TOOLING §12; default off)
  search: true                # a search box on every page (TOOLING §12; default on)
  questions_page: false       # a "Questions for the family" page of the questions marked
                              #   `share: family` (TOOLING §12; default off)
  contact_email: name@example.com   # the address behind the "Tell me what you know" links on the
                              #   Questions and Records differ pages; anyone with a copy of the site
                              #   can read it (TOOLING §12; default: no links)
  surname_pages: true         # a page for each family name (TOOLING §12; default on)
  timeline_record_pictures: false   # a record's small scan, or its drawn tag, on the timeline line it
                              #   supports (TOOLING §12; default off)
  whats_new: false            # a "What's new" page for returning relatives (TOOLING §12; default off)
  statistics: false           # a "Family statistics" page (TOOLING §12; default off)
  photos: marked              # which photos that are not sources a shared site shows (§21):
                              #   marked (the default) = only those marked `PUBLISH: Family Site`;
                              #   all = every photo with a place on the site
  albums: [Reunions, The Farm]   # the `ALBUM:` names the site's gallery shows as albums (§20 rule 9);
                              #   any other `ALBUM:` keyword means nothing to the site
```

**How a path resolves.** Every record path keeps the alias form (`photos/1880/…`); tools resolve the first segment through the mapping (absolute → used as-is, relative → joined to the archive root, missing → an internal folder of that name). Moving a library is a one-line edit and **no record changes**. The spec's internal structure (`documents/{type}`, the photo library's `_from-archive/`) describes the tree *under each root*, wherever it lives; the rest of the photo library is the owner's own arrangement.

- **Exclude with `photos_ignore:`, not by narrowing a root.** Alias paths are relative to the root, so narrowing `roots: photos` to a subfolder makes every `files:` entry already filed under that alias stop resolving. `photos_ignore:` excludes without moving the root. `fha lint`, `fha doctor` and `fha index` warn when a `roots:` change has orphaned filed entries (TOOLING §3).
- **An external root has no internal placeholder.** An alias whose `roots:` value resolves outside the archive folder gets no internal `documents:`/`photos:`/`inbox:` folder, since it would never hold anything: `fha install` does not create one, and `fha update-tools` removes an installed one once the root goes external, but only while it is still empty (nothing inside but the scaffolding's own placeholder files, TOOLING §13c). A `roots:` value that renames the internal folder but keeps it inside the archive (`documents: archive-docs`) still names a real internal folder.

The design fact this establishes: **the archive is a records core plus mapped asset libraries.** The git-versioned core travels as plain text; the assets are referenced wherever they live. Exports (packets, site) copy resolved files so *outputs* stay self-contained, and the backup policy must cover both the core and the mapped roots. A human learns where assets live by reading `fha.yaml`.

**Working copies (the `WORKING_COPY` marker).** The records core may be synced to a second machine, typically a git working copy carrying `sources/`, `people/`, `places.yaml`, `notes/`, and `fha.yaml` but **not** the binary assets (they are git-ignored or live on a drive that does not travel). Such a copy is flagged by a file named **`WORKING_COPY`** at the archive root, declaring the asset roots **populated elsewhere, not missing**.

- **A file, not an `fha.yaml` key.** Working-copy status is a fact about *this copy on this machine*, not about the archive, so it must never travel: the marker is **git-ignored** (it can never be committed and synced back to flip the main archive into working-copy mode) and **machine-local**.
- **Human-managed and visible.** The human opts this copy in, and opts out by removing it, so it is a visible file at the root (found by opening the folder in any file browser), carrying a plain-language explanation inside. Only its *existence* matters to the tools, not its content.
- How the tools switch the mode on and off (`fha working-copy`), and what each tool does while it is on: TOOLING §13d.

In this mode tools *must* treat absent assets as present-but-unavailable rather than lost:
- asset-on-disk checks are suppressed: a missing original is not flagged as an error;
- asset caches are never pruned for files that are simply not on this machine (a working copy must not be able to empty the photo catalogue);
- operations that need the originals (processing a new asset, embedding photo keywords, building an export packet) refuse with a plain pointer to the main archive rather than acting on absence.

The plain-text surface stays fully usable: rebuilding the query index from records, search, views, reports, narrative drafting against existing accepted claims, and adding new material to `inbox/` to carry back all work normally. Every command announces the mode, so behaviour stays obvious and nothing is silently rebuilt over absence. The round trip is safe by construction: `.cache/` and the `WORKING_COPY` marker are never synced, so a working copy's caches and mode flag cannot reach the main archive, and the return path is the ordinary `inbox/` workflow. Because a working copy never needs to edit `fha.yaml` (it ignores the asset roots), `fha.yaml` may itself keep syncing without conflict. (Tooling design: `TOOLING.md` §13d.)

### 12.5 The owner's own site pages

The owner can put finished HTML pages of his own on the site: a chart he drew, a page a cousin made. Each is one self-contained `.html` file, kept in `notes/site-pages/` or elsewhere inside the archive, and named in the registry `notes/site-pages/pages.yaml`:

```yaml
pages:
  - slug: lines-to-america      # required; its address, pages/lines-to-america.html
    title: Every line reaches America    # required; the words on every link to it
    file: lines-to-america.html # required; in this folder, or a path from the archive's top
    summary: Where each family line landed, and when.   # optional; the words on a card
    sites: full                 # full (the default) | both
    show_in: [menu, home]       # optional; any of menu, charts, stories, home, footer
```

- **`slug`** is small letters, digits and hyphens, starting with a letter or digit, at most 80, used once. `index` is kept for the site's list of these pages, and a name Windows keeps for a device (`con`, `nul`, `com1`) cannot be used.
- **`sites`** says which site has the page. `full` is the owner's own site and workbench only. `both` puts it on the shared site too, and is his word that the page is safe to share, since no tool can read a finished page for living people as it reads the records (§21). A missing, empty or unknown value is `full`, and so is a page two entries disagree about. An entry with the same line twice is not used until one is gone.
- **`show_in`** says where it is linked. With no place it is still found by the site's search.
- The page is copied byte for byte. Its links are its own, and other files it needs are not copied.
- A tool that cannot use an entry says which and why, leaves that page off, and goes on with the others.
- The site folder's `pages/` can hold files of the owner's. A tool replaces or removes there only files it put there itself.

## 13. Filenames

Every record file is **self-identifying**: its ID is in its filename, so files survive separation from their folders, and searching an ID finds everything carrying it.

The ID-in-filename is the **formalized** form, maintained by tools. A record a person creates by hand may be named however they like (`john-smith.md`, `grandpas-letter.md`) with no ID suffix, a valid pre-machine state (§10): the human identifies it by name. On first tool contact the file is renamed to the grammar below, with the original name preserved both as the mutable `slug` and as an alias, so existing `[[name]]` links keep resolving. From then on the filename carries the ID and the self-identifying invariant holds.

The deliberate style difference (person files underscored, source files hyphenated) instantly distinguishes record kinds in search results.

### Source records

`{slug}_{s-id}.md`: slug lowercase hyphenated, accented letters written as their base letters, mutable; ID immutable.

### Event records

`events/{slug}_{e-id}.md`: the same grammar as a source record. The slug is made from the event's `title` (lowercase letters, digits and hyphens) and is mutable; the ID is immutable.

### Place files

`places/{slug}_{l-id}.md`: the slug is the place's `name` folded to lowercase letters, digits and hyphens. The file is either the place's generated note or its page (§15), never both; a page is renamed with its place.

### Source files (documents root)

`{slug}[-{copy}][-{role}]_{s-id}.{ext}`: the *source's* ID, shared by all versions. Rarely more than ~3 versions; skimmable by design. (The photo pipeline propagates text between versions with "text from alternate version" tags, so any copy reveals the others.)

**Photos-root files are never renamed by the tools** (§12.1). Another system (eg Lightroom, a cleanup pass) may rename or move them, so the filename is **not** a reliable identifier for photos. The durable identity is the embedded `SOURCE:` keyword; the record inventory stores the last-known path as a hint, reconciled by `fha reconcile` (which runs `fha photoindex reconcile` for the photo catalog, TOOLING §9) when files move.

- A photo gone from its recorded path is re-tied, on its source record and in the photo catalog alike, only to the one photo under the photos root with its exact filename, and only when that photo carries the source's `SOURCE:` keyword and no other source's. A same-named photo carrying only another source's keyword is not a candidate.
- Anything else (a keyword match under another name, such as an edited copy, a back scan or an export; several candidates; keywords not yet read) is reported for the owner to decide, and the record is left as it is.
- The photo catalog alone may still re-tie its own entry when exactly one new file under the photos root holds the vanished photo's picture data byte for byte (its content fingerprint) and no other catalogued photo holds that picture. For a source's photo it does so only under `--with-exif` and only to a file carrying the same source.

**Refile exception (§12.1).** When `fha process refile` carries a file across the roots, the rename happens **at the crossing**, before the file becomes a file of its destination root. A document entering the photos root sheds its `_{s-id}` name (the recorded `original_filename` restored when known), the last legal rename it will ever get; a photo entering the documents root is renamed **into** this grammar at the same moment. Neither case renames a file within its root.

**Roles.** The role list is open: no tool rejects a role it does not know, and a role is filed as the `-{role}` suffix like any other. The roles with a defined meaning:

| Role | Meaning |
|---|---|
| `front`, `back` | the two faces of a photo, card or page |
| `page-N` | the Nth page of a multi-page document |
| `clipping` | a cut newspaper item |
| `recording` (also `audio`), `transcript`, `translation` | an audio/video recording, a text transcript of it or of a document, an English rendering of a non-English original (`transcription` is an older spelling of `transcript` and means the same) |
| `extracted-text` | the text layer a tool dumped out of a PDF, page-marked (`fha source extract`) |
| `webpage` | the saved copy of a web page itself, a copy of what the site showed, never the original record |
| `record` | the record's own image or scan, fetched from a site |
| `site-data` | a site's index or data for the record, kept as `.json`, the site's reading, never a transcript |
| `page` | the whole newspaper page a clipping was cut from, one page, distinct from `page-N` |
| `annotated` | that page with the item boxed, a capture-time derivative, never the newspaper |
| `{kind}-N` | a grave memorial's photos, numbered per kind: `grave-1`, `person-1`, `family-1`, `document-1`, `flowers-1`, `cemetery-1`, `other-1`, `photo-1` |

**A text role makes a source searchable.** A source is searchable by its words only when one of its files carries a text role (`transcript`, or `transcription`, or `extracted-text`) or is itself a text file (`.md`, `.txt`, `.ged`; a family tree exported as a GEDCOM is the evidence itself). A source whose evidence is only images, scans or recordings is invisible to text search until such a companion is attached. Text search also reads two other kinds of file:

- A `site-data` file is read by text search but never makes a source searchable by its words: it is the site's reading of the record.
- A saved `webpage` copy (`.html`, `.htm`, `.xhtml`) is read by text search too. Beside a record image it does not stand in for a transcript of that image. A source whose files are only saved page copies (with or without site data) is searchable by its words, because the page is all the evidence there is and the search already reads it.

**Copies and derivatives.**

- Copies: `b`, `c`, `negative`….
- `-crop` stacks on any other suffix (`front-crop`, `back-crop`, `negative-crop`), marking supplementary detail images, never independent sources.
- `-negative` is mutually exclusive with `-front`, `-back`, and `-pageN`: it is the physical film or glass-plate source material for the root image.
- **Things kept with the photo** and scanned on their own group with it, so whoever looks at the portrait also sees the studio folder whose imprint says where it was taken. Only these words do it, as the name's last word in any capitals: `-cover` (a studio folder's or album's cover), `-folder` (a studio folder, inside or out), `-mount` (the card mount, scanned apart from the print), `-envelope` (the envelope or sleeve it was kept in), `-sleeve` (a negative or print sleeve), `-note` or `-note-N` (a note clipped or stuck to it). Each may be followed by `-back` or `-front` and by `-crop` (`-envelope-back` is the envelope's back, never the photo's). They sort after the photo's own back and are never its main image. Any other trailing word is part of the photo's name. Writing on the photo itself is still `-back`; a loose letter that came with it is its own item.
- Suffix parsing priority: `-crop` stripped first; then a kept-with word, with any `-back` or `-front` after it; else the part-kind (`-pageN`, `-negative`, `-back`, `-front`, `-bw`); then a trailing copy letter. The remaining stem is the base id (see `TOOLING.md` §6 for the full algorithm).

### Person files

`{primary_sort_name}__{given_names}[_{kind}]_{p-id}.md`: **double underscore** after the sort name (families sort together), underscores within given names.

- **The primary sort name** is the birth surname when there is one (keeping women findable under the name in their early records; matching WikiTree practice).
- **No surname.** Where a person has no surname (a mononym, an enslaved ancestor recorded by given name, a patronymic, a foundling), the slot is empty and the filename **leads with the double underscore** (`__caesar_p-….md`, `__jon_thorsson_p-….md`), a distinct no-surname sort group.
- **Surname not known.** "Not known" and "none" stay different: a name of one word says nothing about a surname, so tools file it under `unknown` (`unknown__caesar_p-….md`), and write the empty slot only when told the person has no surname (`surname: ""`).
- **Other naming systems.** Two-surname systems put the paternal (or chosen sort) surname in the slot and the full `Apellido1 Apellido2` form in `name`; surname-first cultures sort by the surname slot and display in cultural order via `name`. The full cultural name always lives in `name` / `name_variants` (§9); the filename is only a sort handle.
- **Letters and digits only.** Accented letters are written as their base letters (`wisniewska__halina_p-….md` for Halina Wiśniewska) while `name` keeps the full spelling.
- **`kind`** ∈ `research` | `timeline` | `draft-queue`. The two **generated** kinds (`timeline`, `draft-queue`) carry a `view_` marker immediately before the kind word: `{primary_sort_name}__{given_names}_view_{kind}_{p-id}.md`, e.g. `hartley__thomas_edward_view_timeline_p-de957bcda1.md`, because `view` sorts after both the bare profile filename and `research`, so a folder listing reads profile, then `research`, then the generated companions together, below both. Without it the kind word alone would decide the order and put the disposable `draft-queue` cache ahead of the person's own record. `research` carries no marker (it is hand-authored, not generated) and is the sole OPTIONAL member of this grammar (§16): most people never have one on disk at all.

**Reading a surname.** A tool that needs a person's surname reads it from the record, never from the filename: the `surname:` line when present, else the last word of `name` once a generational or regnal suffix is set aside. When a person's sort name was chosen by hand rather than read from `name` (a surname the automatic split would get wrong, such as a capitalised `XI` after a given name), the record may carry that optional `surname:` line naming it; `surname: ""` (empty) records that the person has no surname, matching a filename that leads with the double underscore. Tools write it when told the surname explicitly (or told there is none) and read it where the filename alone cannot say whether the slot was chosen or guessed. Deleting the line returns the record to the automatic reading. Because the record, not the filename, is read, a file named under an older rule needs no repair to be read right: "Jinping XI" filed under `xi__` on purpose and "Henry VII" filed under `vii__` by mistake look identical on disk, and only the record can tell them apart.

## 14. The source record

**One source = one file**: `sources/{type}/{slug}_{s-id}.md`. Frontmatter carries metadata and the file inventory; `## Claims` carries all of this source's claims; `## Stories` (interviews especially) carries mined narrative chunks; `## Notes` carries prose. **Never one file per claim**: a rich interview yielding 50-100 claims in one block is expected; it is queried through the index and reviewed in filtered passes, never read linearly.

```markdown
---
id: s-b237895f31
aliases:                       # link-resolution handles for the tools: the ID first, then any
  - s-b237895f31               #   human stem you used before processing (e.g. the inbox filename)
title: Campaign card for T. E. Hartley, Clerk of the District Court, 1880
display_title: Campaign card for the 1880 election   # optional; the title relatives read (below)
display_note: …                 # optional; a sentence or two a relative reads under the title
source_type: photo            # census | vital-record | photo | interview | letter | newspaper | …
source_date: 1880-11~         # EDTF; the date OF the source itself
source_class: original        # original | derivative | authored; tools write it on every record
                              #   (original unless known otherwise; proofs: authored). Appendix A.3
subtype: campaign card        # optional free text refining source_type, chiefly when it is `other`
original_language: de         # optional; language of the evidence itself, only when not English (BCP-47/ISO-639)
repository: family collection  # where the evidence came from / lives
newspaper: Fairview Champion  # optional; on a newspaper source, the paper it was printed in
citation: >
  Campaign card for T. E. Hartley, candidate for Clerk of the District
  Court, Fairview, Kansas, circa November 1880.
people:                        # who this source involves/depicts - the human cross-link surface,
  - "[[p-…|Thomas Hartley]]"    #   link-valued so the tools read it as a link; hand-editable by
  - "[[p-…|Margaret Cole]]"     #   name ([[Margaret Cole]]), settled to [[p-…|Name]] by the tools
places:                        # optional; where the source is set - same link form; may be
  - "[[l-…|Fairview]]"          #   hand-added or synced from the claims' place: fields
named_as:                      # optional; how the record names a person (below)
  - person: "[[p-de957bcda1|Thomas Edward Hartley]]"
    as_written: "T. E. Hartley, Clerk"      # the name exactly as the record prints it
    identified_by: [initials, place]        # what ties the printed name to this person
restricted: true              # only when applicable (§19); DNA always
site:                         # optional; parts of this source's site page to leave off (§9)
  hide: [household]
provenance: "Robert Hartley's collection, acquired 2025"   # optional: where the original came from
external_links:               # optional: where the evidence is online
  - url: https://www.wikitree.com/photo.php/f/f6/Hartley-6084-1.jpg
    accessed: 2026-06-10      #   the day it was seen there (a bare URL string is also read)
files:                        # inventory: roles + provenance
  - file: photos/1880/Hartley-6084-1.jpg          # PHOTOS ROOT: never renamed
    role: front                                   #   identity = SOURCE: keyword + this inventory
    is_primary: true          # the source's main file; exactly one entry carries it
    date: 1880-11~             # optional EDTF; THIS file's own date, for a source whose files
                               #   weren't all created the same day
  - file: photos/1880/Hartley-6084-1-back.jpg
    role: back
    copy: b                   # optional; which print or copy this file is, when there are several
    note: "pencil on the back, in Margaret's hand"   # optional; a remark about THIS file
  - file: documents/interviews/…-transcript_s-….md  # DOCUMENTS ROOT: renamed at processing
    role: transcript
    original_filename: hartley-interview.txt   # the name it had before processing renamed it
    derived: true             # hand-corrected derivative; an original in its own right
  - file: documents/interviews/…-translation_s-….md
    role: translation         # an English rendering of a non-English original
    derived: true             # a derivative, an original in its own right
ai_passes:                    # present once an AI has extracted from this source (AI contract rule 3)
  - {date: 2026-06-11, by: claude-opus-4, task: claims}
merged_from:                  # present once another source was merged into this one (§9)
  - source: s-7q2x9c4m1k      #   the merged source's id (also kept in aliases:)
    title: Campaign card, second scan
    date: 2026-11-20          #   the day of the merge
    files:                    #   each file that moved: its name before and after
      - from: photos/1880/Hartley-6084-1-large.jpg
        to: photos/1880/Hartley-6084-1-large.jpg   # photos keep their names
    claims: [c-…]             #   the claims that moved, ids unchanged
    pictures:                 #   the picture each id showed on that day, when there is more than one
      s-7q2x9c4m1k: photos/1880/Hartley-6084-1-large.jpg
      s-b237895f31: photos/1880/Hartley-6084-1.jpg
needs_info: true              # only on a source filed from a bare file and not described yet
needs_info_reason: "filed from a bare file; no title, date or people recorded"
created: 2026-06-10
# ---- optional extensions (Appendix A) ----
# rights, physical_location, original, copy_of (A.6) ·
# tested_person, provider, test_type on DNA sources (A.8) ·
# speakers, quotes (A.10)
---

> Purpose block (§16a): a short visible blockquote, not an HTML comment,
> stating what this file is and who writes it. Every tool-scaffolded document
> opens with one.

## Summary
(optional; a reader's introduction to a long source, with a ### Chapters list)

## Claims
(fenced YAML block - §8.4 schema)

## Other headings
(optional; a human may add any `##` section of their own - tools read the
named sections above and leave the rest alone)

## Stories
(narrative chunks mined from the source, each with topics + [[p-…]] refs - feedstock
for profile Stories sections)

## Notes
(free prose: context, verification TODOs)
```

Tools write the frontmatter keys in the order shown above (`id`, `aliases`, `title`, `display_title`, `display_note`, `source_type`, `source_date`, `source_class`, `repository`, `newspaper`, `citation`, `people`, …, `files`, `ai_passes`, `merged_from`, `needs_info`, `needs_info_reason`, `created`); a reader must not depend on order.

**AI passes.** `ai_passes:` records each time an AI read this source to extract from it (AI contract rule 3), so a later reader knows what was mined, by what, and when, and can re-run it with a better model. One entry per pass: `date`, `by` (the model, and the harness when it matters), `task` (`claims`, `transcript`, `stories`, or a short phrase), and an optional `note`. A tool or skill appends the entry when the pass ends; a human never has to. Who *accepted* a claim is recorded on the claim (`reviewed`, `reviewed_by`, §8.4), never on the pass.

**Merged sources.** `merged_from:` records each source merged into this one (§9), one entry per merge: `source` (the merged id, which also stays in `aliases:`), its `title`, the `date` of the merge, `files` (each file that moved, as `from` and `to`, its alias-form path before and after; a photo's two are the same, since photos are never renamed), `claims` (the ids that moved, unchanged) and, when there is more than one picture between the two, `pictures` (for the merged id and for this source's own, the picture that a photo placed by that id was showing, by its path after the merge). The tool that merges writes it. It is what an undo by hand reads, and `pictures` keeps a photo placed by either id the photo it was, under the caption it was given, for as long as the source lists it.

**Sources needing details.** A photo or PDF that came in with nothing but a file name is filed under that name, so it is kept and can be found, and its record is marked `needs_info: true` with one line of text in `needs_info_reason:` saying why. A tool sets the mark; nothing else about the file is guessed. `fha lint` lists the marked sources for information, never as an error, and `fha report` lists them while there are any. A source leaves both lists by itself once its title is no longer the file name and it has a date or at least one claim. `fha source clear-needs-info` removes the mark when the file name says enough. The mark is the owner's reminder to himself: it is not shown on the shared site and is left out of packets and every other export.

The `files:` inventory documents roles and provenance for humans. Each entry's keys are written `file`, `role`, `copy`, `is_primary`, `original_filename`, then any others. **The main file.** Exactly one entry carries `is_primary: true`: the file a reader should open first (a photo's front, a letter's first page, a single-file source's one file). It is the only way a record says which file is main; `role:` says what a file *is* (`front`, `page-2`, `transcript`) and is omitted when there is nothing to say. `fha source set-primary` moves the mark. Each file may carry an optional `status:`, omitted means present; **`missing-fixture`** marks a deliberately absent placeholder, allowed **only** under `example-archive/` and `tests/fixtures/` (warning-level there); a `missing` file in a real archive is an error. For documents-root files the link has three carriers (filename, inventory, and the embedded `SOURCE:` keyword where the format holds metadata: TIFF, JPEG, PNG, PDF); for photos-root files, two (inventory + keyword, since photos-root filenames never change). Tooling verifies the carriers agree.

**Newspapers.** A newspaper source may name the paper it was printed in as `newspaper:`, one line of text (`newspaper: Fairview Champion`). `repository:` stays where the clipping is kept or was found (a family scrapbook, a library, a website), and the citation still names the paper in its own words; the tools read the paper's name from `newspaper:` and never take it out of the citation. The family site shows it on the source's page and wherever it lists the article; where it lists the article, a newspaper source with no `newspaper:` shows its `repository:` instead, since a capture made before the field existed wrote the paper there. `repository:` keeps its meaning, and a capture that knows the paper writes `newspaper:`.

**Reader titles and notes.** A source may carry `display_title:`, one line written for a relative rather than for the researcher. The shared site, printed reports and packets show it wherever they show the source's title, and fall back to `title:` when it is absent. `title:`, the citation, the file name and `aliases:` keep their meaning and never change because of it. Doubt about the record does not belong in either title: it is the claims' confidence and status (§8.5). A source may also carry `display_note:`, a sentence or two written for a relative: what the record has to do with the family, or why it is kept. The shared site shows it under the source's title. Both are published as written, like `title:`. A source that links nobody (no `people:` and no claim naming anyone) is labelled on its page as kept as a lead and not linked to anyone in the family, or for `ephemera` as background reading; `display_note:` can say why. The source's `## Notes` stay private.

**Names as written.** A source may say, in `named_as:`, how it writes a person's name and what ties that name to the person: one entry per person, with `person:` (the `people:` link form, naming someone the source already links in `people:` or a claim's `persons:`), `as_written:` (the name exactly as the record prints it) and `identified_by:` (a list of words: `full-name`, `initials`, `surname-only`, `place`, `date`, `age`, `occupation`, `relative`, `household`, `handwriting`, `face`, `family`; another word is valid). It is the person's counterpart of a claim's `place_text:` (§8.4). It records what the match rests on, not how sure it is: a doubtful identification is still low confidence and a working answer (§8.5, §17). The shared site shows it beside the person's name on the source's page and marks a match made without the full name on the person's page; an entry for a person public output withholds is withheld with them (§21). A census source needs none: its `## Household` rows keep the names as written.

**Summary.** `## Summary` (optional) is a reader's introduction to a long source, such as a recording session: prose saying who speaks with whom and on what occasion, and under `### Chapters` one list line per part, `- Part 2, 00:14:32: The wedding` (part N is the Nth recording in `files:` order, left out when the source has one; the time is written as in an `anchor:`). It is prose (§18): AI-DRAFT and private markers work as in §16c, and public output shows it above the claims with a linked living or unknown person anonymized, as an event's story is (§21a). It retells the source's words, so it is withheld wherever they are: a source whose recording the shared output may not play (§19) shows neither its transcript nor its summary there. Quotes stay in `quotes:` (A.10).

**Languages.** A source whose evidence is not in English carries `original_language:` (BCP-47 / ISO-639: `de`, `la`). It tells a reader the original needs reading in that language, says which language a `transcript` is written in (a transcript is always in the original language), and marks the source as wanting a `translation`, an English rendering filed as a derivative beside the original, the same way a corrected transcript is. A file's role says its language, so `files:` entries carry none.

**Photo versions.** A photograph's files say what each one is by role: `front` (the picture itself, usually the main file), `back` (its reverse, where writing often is), and the other scans the photo index groups as one photo: a negative, a black-and-white copy, numbered pages, a crop of the back, or something kept with it such as an envelope (TOOLING §6). Two roles name **versions** of the picture itself: `restored` (a cleaned or repaired copy of the front) and `crop` (a part of the front, such as one face from a group). A version is the same physical photo, never a second one: the photo index counts it once with the rest of its group (Part IV, the photo index row), and a page shows the versions together under the front. Several prints of one photo are told apart by `copy:`, and each print may have its own back, restored copy or crop.

**Per-file dates.** Each `files:` entry may carry an optional `date:` (EDTF), that file's own date, distinct from the source's own `source_date:`, for a source whose files are facets of one piece of evidence (§7) but were not all created on the same day: a multi-page letter written across several sittings, a ledger whose entries span months. It is optional and human-paced, never required, even when a source has more than one dated file.

- It does not license bundling separately published items (several newspaper clippings about one event) under a shared s-id because they share a date range; each remains its own source, per §7.
- Omitted, a file is undated at the per-file level and the page falls back to `source_date:` alone.
- When a source's files carry different dates and `source_date:` is a single point, giving `source_date:` an EDTF interval (`1916-02/1916-06`) is the recommended zero-code fallback (CHEATSHEET.md) rather than leaving the page with no date signal at all.

The frontmatter `people:` / `places:` are the human cross-link surface: link-valued so someone working only in an editor can cross-link by name, hand-editable, normalized to the stable `[[p-…|Name]]` / `[[l-…|Name]]` form by the tools. The claims block (§8) is structured data in a fenced block, and its links are not clickable there; its written forms are §8.7's (`persons:` as pinned links with the name beside them, `roles:` and `place:` as bare IDs). `places:` is optional and may be hand-added or linter-synced from the claims' `place:` fields.

**Source type vocabulary** (controlled, expandable by spec change; same pattern as claim types): `census` · `vital-record` · `newspaper` · `photo` · `interview` · `letter` · `military-record` · `land-record` · `probate` · `directory` · `dna` · `book` · `website` · `artifact` · `creative-work` · `proof-argument` · `ephemera` · `other` (+ free-text `subtype` when nothing fits). On a source, spell these common subtypes one way, lowercase: `immigration`, `naturalization`, `passport`, `draft card`, `school record`, `yearbook`, `church register`, `family bible`, `gravestone`, `obituary`, `postcard`, `map`, `audio recording`, `home movie`. Any other word is allowed too. A passenger list or other record of an arrival, when it is not itself a vital record, is `other` with `subtype: immigration`; a naturalization paper is `other` with `subtype: naturalization`.

*Why these words are fixed.* The site shows each of these kinds of record with its own drawn tag, so a relative scanning a long list can tell a passport from a postcard, and a tool cannot do that from words that vary. The page and the lists say the same kind in words. A type that cannot hold the kind keeps its own tag (a census with `subtype: yearbook` is still shown as a census). A record with any other subtype shows the tag for its `source_type`, except that an `other` record whose subtype is itself a source type (`letter`) shows that type's tag. The word refines the type and never replaces it: an obituary cut from a paper is still `newspaper`, a postcard is still `letter` or `photo`, a draft card is still `military-record`.

**Proof-argument sources.** A conclusion resting on indirect or negative evidence is written as an **authored source**: `sources/proofs/{slug}_{s-id}.md`, `source_type: proof-argument`, `source_class: authored` (Appendix A.3). The body *is* the argument, citing the contributing claims and sources with normal `[[c-…]]`/`[[s-…]]` links (the linter verifies them); the concluded claim(s) live in the proof's own `## Claims` block (the proof is their source), typically with `evidence: indirect`. Biographies then cite the proof like any source.

**Ephemera sources.** `source_type: ephemera` is contextual or scene-setting material (period news, local color, general history), read, evaluated, and kept on purpose for texture or a future biography, that **links to no archive person**.

- `people:` stays **strictly empty** (not a research gap waiting to be filled, and not merely small), and `## Claims` is expected to stay empty too: the source exists for its `## Notes`/`## Stories` context value, not fact-claiming.
- The boundary is whether the source links to an archive person at all, not whether a name appears in its prose. A period mayor or a neighbor mentioned in passing, with no record of their own and none worth minting on this mention alone, does not disqualify it.
- The moment a source names someone who already has an archive record, or clearly warrants one on the mention's own merits, it no longer qualifies: it is re-typed to whatever fits (`newspaper`, `book`, …) and picks up that person's link like any other source. A source may be re-typed into or out of `ephemera` (`fha source set --type`).
- A keepsake or scenic photo that is not proof of anything but is still linked to who it is about is an ordinary source with an optional, empty `## Claims` block, not `ephemera`: it belongs to the person it names and appears on their page as usual.

*Where ephemera shows up.* A person's profile source list, packet, timeline, and draft queue all select a source the way `fha views sources-index` does (§16): by the frontmatter `people:` link **or** by any claim's own `persons:`. So an ephemera source with empty `people:` and empty claims (the ordinary case) is unreachable from every person-scoped surface, while one that still carries a claim naming a person (an occasional contextual claim) reaches that person's surfaces. Tooling checks only the `people:` half of that pair. Either way it is not lost: `fha site` gives it its own source page and lists it, alongside every other source, on the homepage's general Sources index (grouped by decade), and its `## Notes` prose is full-text searched.

**Creative works.** `source_type: creative-work` is something a person made for its own sake (a poem, song, story, essay, drawing, painting, needlework), with `subtype:` naming the form. It is evidence that its maker made it, and of little else: who made it is an `event` claim on the source with `subtype: authorship`, and a family fact the work states is a claim like any other. Public output presents it as the work, by its maker, and never describes it as an account told by witnesses. A made object kept as an object is an `artifact`.

**DNA sources.** `source_type: dna`, **always** `restricted: true`; raw files live in `documents/dna/`. The fields that describe the test are an extension (Appendix A.8). Export rule: DNA is excluded from every packet, site, and export by default, and `--include-restricted` alone does **not** include it; a packet includes DNA only when `--include-dna` is passed as well as `--include-restricted` (§21).

**Census households.** A census page answers the same questions for everyone in a household, and the claims carry only what matters as facts (a birth year, a residence, an occupation). The page's full answers may be kept in a `## Household` section of the census source, as one fenced YAML block:

````markdown
## Household

```yaml
columns: [Name, Relation, Sex, Age, Occupation, Birthplace, Father's birthplace, Mother's birthplace]
rows:
  - person: "[[p-de957bcda1|Thomas Edward Hartley]]"
    answers: ["Hartley, Thomas", "", M, 40, "Book Keeper, Plains Junction RR", New York, New York, New York]
  - person: "[[p-cd795c61e0|Margaret A. Cole]]"
    answers: ["---, Margaret", Wife, F, 29, Keeping house, New York, New York, Vermont]
  - person: "[[p-c4b26bb4bc|Ethel Hartley]]"
    answers: ["---, Ethel", Daughter, F, 7, At school, Kansas, New York, New York]
```
````

- `columns:` are the census's own column headings, as the form prints them, in the form's order. A column left blank on the page is still listed.
- Each row is one person on the page: `person:` (a link in the source's `people:` form, resolved like any link (§18), or the name as written when the person has no record), the optional `line:` number on the page, and `answers:`, one per column in the same order, written as the enumerator wrote them (spelling kept, `Yes` and `010` kept as text; `""` for a blank answer).
- The block is a transcription, never a fact: claims stay the facts, and a household answer becomes a fact only by a claim drafted and accepted like any other (§8). The block may hold answers no claim uses.
- An AI that fills the block from the page images marks the section with `<!-- AI-DRAFT … -->` until a human has checked it against the page, as for a transcript (§16c); unlike a transcript, which is published, public output leaves an unchecked household block out.
- Public output applies the claim rules of §21 row by row. A row whose person is living, unknown or restricted, or does not resolve to a person (which counts as living, as everywhere in §21), shows nothing of them: no name, link, answers or line number, and no placeholder or count, so a reader cannot tell that a row was left out.

**Draft-prose markers.** `(TODO: import source)` is the recognized marker for useful factual prose awaiting its source; the linter lists every one. A marked sentence is uncited, so it already reads as story or context (§18). The family site leaves the marker out (any `(TODO …)` parenthetical with TODO in capitals; a lowercase "todo" in brackets is ordinary text), and the owner's own preview shows it, so he can see what still needs a source.

## 15. Places

A single `places/places.yaml` holds all places and every structured fact about them; they are tiny and number in the hundreds. A place that gathers prose may also have a **place page** (below), which holds the prose and never the facts. The place notes Obsidian link mode generates (below) are views of this file, not records.

**One record per physical location.** Names and jurisdictions change over time; the physical location does not. `coords` anchor a place's identity (one l-id per physical place, forever), and a dated `history:` (Appendix A.9) carries what it was called and governed by over time. Claims always reference the single l-id (recording the source's wording in the claim's own `place_text`); the claim's date lets tools render the period-correct jurisdiction.

```yaml
- id: l-baba9801fa
  name: Fairview                     # modern/common name
  kind: town                         # optional; one word from the list below
  coords: [39.5631, -95.1216]        # lat, lon - the identity anchor; tooling backfills
  hierarchy: Fairview, Breton County, Kansas, USA   # modern hierarchy
  alt_names: [Fairview City]
  notes: Laid out in 1855 on the Kansas River; county seat from 1857.   # optional
  # ---- optional extensions (Appendix A.9): history, within ----
```

`notes:` is optional and written only when there is something to say about the place: a brief history, with loose citations (Wikipedia) acceptable, since places are reference data, not genealogical conclusions. A new place carries none.

**`kind:`** is optional and says what the place is now, as `name:` gives its modern name (what it was before belongs in `history:` or `notes:`). It is one word from a fixed list, so that one cemetery is not a "graveyard" and the next a "burial ground", and places can be gathered by kind. Unlike an event's free-text `kind:` (§15a), the list is closed, and only the owner extends it:

| Word | Meaning |
|---|---|
| `country` | a country |
| `state` | a state, province or region |
| `county` | a county, or a parish as a civil division |
| `township` | a township |
| `district` | a civil or magisterial district |
| `town` | a city, town or village |
| `neighborhood` | a part of a town |
| `address` | a street address: a house, apartment or lot |
| `farm` | a farm or homestead |
| `cemetery` | a cemetery, memorial park or mausoleum |
| `church` | a church, chapel, parish church or synagogue |
| `school` | a school, college or university |
| `hospital` | a hospital or sanitarium |
| `institution` | a soldiers' home, asylum, orphanage or prison |
| `military` | a fort, camp or base |
| `station` | a railway depot or station |
| `park` | a park |
| `business` | a store, factory or office |

- The owner may add words with `place_kinds:` in `fha.yaml` (§12.4). The owner's words add to the list and never replace it.
- Words compare without regard to case or extra spaces, so `Cemetery` matches and is not flagged. The list is written lowercase.
- A place with no kind is complete. Nothing requires one, and nothing is inferred from its absence.
- A word on neither list, or a value that is not a single word of text (a list, a number), is the owner's to keep or change: the linter warns about it, names the place and the word, and rewrites nothing. The site shows a word as written.
- No tool assigns a kind. The owner writes it, or an AI proposes one from what the archive says about the place (its name, notes, history, claims and sources, never the name alone) and writes it only on the owner's yes. When no word fits, the AI proposes a word for `place_kinds:` and does not write one of its own.
- A kind does not change whether a place is restricted (§19). The derived address rule above reads `within:` and what is recorded there, never `kind:`, and `restricted: false` is still the way to turn it off.
- The site shows the kind on the place's page with the two places nearest above it: the places it sits `within:`, then the parts of the outermost one's `hierarchy:` above that place's own name ("Cemetery, Fairview, Breton County" for a cemetery `within:` Fairview; "Cemetery, Breton County, Kansas" for one registered by its hierarchy alone). The Places index lets the reader narrow it to one kind: one choice per word in use, the most used first, then the places with no kind.

**Place notes (Obsidian link mode).** With `links: obsidian` (§18), `fha views places` (and `fha views refresh`) writes one generated note per registered place: `places/{slug}_{l-id}.md`, the slug being the place's `name` folded to lowercase letters, digits and hyphens. The note exists so a place link has a file Obsidian can follow and each place is one node in its graph. It opens with frontmatter whose `aliases:` hold the place's ID, `name` and `alt_names`, and, for a place with coords, `location: [lat, lon]`, the property Obsidian's map views read; then the `<!-- GENERATED … -->` header and the purpose block (§16a), then what the registry says: the hierarchy, the place it sits `within`, the coords, the other names, the dated `history:` and the `notes:`. Every registered place without a page gets one. It lists no people or sources: Obsidian's backlinks show what mentions the place. `places.yaml` stays the only truth: the note is rebuilt from it and never read back, a change is made in `places.yaml`, and a place renamed there gets a note under its new name while the old note is removed and links naming the old file are pointed at the new one. A file in `places/` without the header is the human's: it is never overwritten or removed, and it is a link target only when it is that place's page (below). `fha views clean` removes the notes and never a page, and in `id` mode no notes are written. The note adds nothing an export can carry: `fha site` builds its place pages from the registry, the index and the place's page, and no export copies `places/`.

**Place pages.** A place that earns prose (the house a family held for forty years, the cemetery with six relatives in it) may have a page: a human-owned file at the note's own name, `places/{slug}_{l-id}.md`, in either link mode. It exists only once asked for: `fha places page <l-id>` scaffolds it, or turns the place's generated note into it. Nothing else creates one, and a place without one is complete, as with the research file (§16b). Deleting the page undoes it: in Obsidian link mode the next `fha views places` writes the generated note again. A file in `places/` is the place's page when it bears the place's note name, its frontmatter `aliases:` begin with the place's ID, and it has no whole-file `GENERATED` header. The page's frontmatter may also carry `site: hide:` (§9), parts of the place's site page to leave off; a place with no page cannot.

```markdown
---
aliases:                       # tool-maintained: the ID first, then name and alt_names
  - l-9e2210ab44
  - "214 N 5th St"
location: [39.5644, -95.1209]  # tool-maintained, when the place has coords
---

# 214 N 5th St

> purpose block (§16a)

<!-- GENERATED-BEGIN facts … -->   the registry's lines, as on the generated note
<!-- GENERATED-END facts -->

## Description        what the place is or was; photos may be embedded
## Biography          optional, never scaffolded: the place's own history in order
## Stories
## Research Notes     working notes, never published
## Who was here       generated region: people, their tie and years, with sources
## Through the years  generated region: one dated list of what happened there
## Sources            generated region: every source about the place
```

- **The registry stays the truth.** A name, a coordinate, a hierarchy, the `within:` link and the `notes:` lines live in `places.yaml` (edited there, or with `fha places set` and `fha places note`). The page shows them only inside its `facts` region.
- **The generated regions** (§21b) are rebuilt by `fha views places` (and `fha views refresh`) in either link mode, from **accepted** claims and the event records that are not marked `restricted` and say whose event they are (§15a `subjects:`) at the place and at every place `within:` it. `## Who was here` lists each person an accepted claim there is about (a witness or a parent named on someone else's record is not listed), what ties them (lived, born, married, died, buried, or the claim's type), the span of years and the sources. `## Through the years` is one dated list, each line citing its source. `## Sources` lists every source with an accepted claim there or naming the place in its `places:`, with a claim count and its photos under their own label. The lines between each list's markers belong to the tools; prose goes in the sections above them. A list section whose markers are gone and that still holds lines is left as written and named in the run's output, never replaced. A region whose content has not changed is not rewritten.
- **The prose** is prose like any other: every factual sentence cites its sources (§18), uncited prose reads as story, and AI drafts and private fences work as in a profile (§16c), accepted with `fha confirm draft <l-id>`. `## Description` is the short answer to "what is this place"; `## Biography` is the long one, chaptered by era when it is long.
- **Renames and removals.** A place renamed in `places.yaml` has its page file renamed by the next `fha views places` (or `fha views refresh`), never removed and rewritten, its `aliases:` updated and its links pointed at the new name (§18). When another file already holds the new name, the page stays where it is and the run names both files. The H1 stays the human's; lint notes when it no longer matches the name. A page whose place is gone from the registry is never removed, and lint names it, as it does two pages for one place.

**Restricted places.** A registry entry may carry `restricted` (§19). Public output never names a restricted place as a claim's place. A claim at it shows the nearest place above it (by `within:`) that is not restricted, so a birth at the family's private house reads "Fairview". With no such place, the claim shows no place. Public output gives a restricted place no page, no link, no map pin, no search entry and no list that gathers people at it, and uses none of its coordinates: a person's pin falls to the first place above it that is not restricted and has coordinates. On the page of a place that contains it, its line is shown at that place. A link to it in prose (`[[l-…]]`) reads as that same place above it. A place `within:` a restricted place is restricted too.

A claim is at a place when its `place:` names it, or when it has no `place:` and its `place_text` spells that one registered place's whole path: the place's name, the names of the registered places it sits `within:`, then the `hierarchy:` above the top one ("9 Hidden Lane, Fairview, Breton County, Kansas, USA"). A name alone never matches, since a public town may share its name with a private farmhouse. Words that spell no registered place's whole path ("9 Hidden Lane" alone) are the owner's typing and are published as written (§2, principle 6), as are a claim's wording, a source's title and a transcript. So a fact whose own wording spells out the house ("lived at 214 North 5th Street") still shows the address: the owner rewords that fact to keep it home.

An **address**, a place that sits `within:` another and has no place inside it, is also restricted with no marker when nothing tied to it may be published: none of the claims at it, and none of the sources naming it in `places:`. So an address where only living or restricted people are recorded stays off a shared site by itself. Written words alone never put a claim at a place this rule holds back, since the rule holds it back only because no published record is linked to it. The test cannot tell a house from a town entered with a `within:` link (which Appendix A.9 says to leave out) and nothing inside it yet, so `restricted: false` on the entry turns the derived rule off for that one place. It does not lift a restriction inherited from the place it sits `within:`. A place that holds other places is never restricted this way.

```yaml
- id: l-9e2210ab44
  name: 214 N 5th St
  within: l-baba9801fa
  restricted: true          # or false, to keep the derived rule off a town
```

One shared reader decides whether a place is restricted and which place public output names instead. Every surface that shows a place asks it, as for events (§21a): every page and list file of the shared site, a GEDCOM file and a WikiTree profile. A packet and a printed report name places as recorded. The owner's own working copies (the linked site preview and `fha serve`) show every place by its own name, marked restricted with the reason.

Most addresses never become places at all: they live as `place_text` on claims. A micro-place (house, address, cemetery, church, building) earns an l-record by the processing path like everything else: when it recurs and matters (the family home across decades of claims; the cemetery holding six relatives). **Recurrence is detected, not remembered:** the report surfaces unlinked `place_text` values that cluster past a threshold (and photo-GPS clusters near no known place) as place candidates; confirmed elevation mints the l-id and guides per-claim backfill of `place:`; `place_text` itself is never altered.

**Write-time resolution.** A claim's `place_text` is also checked against the registry at the moment it is written (`fha claim new`/`fha claim <c-id>`), and `place:` is attached automatically when the text fits exactly one registered place. It fits a place when it equals the place's name or one of its `alt_names` (case, spacing and punctuation aside), or when it agrees with the place's hierarchy: its first comma part names the place (the first part of its name or of an alt name) and every other part names a division above it in the place's `hierarchy:` (never the place's own name). Parts compare with case, accents and punctuation folded. A later part written plainly may name any level, and the text need not name every level, so "Chicago, Cook, Illinois" fits Chicago whose hierarchy is "Chicago, Cook County, Illinois, USA", with or without the country, while "Chicago, Ohio" does not. A later part that says it is a county ("County", "Co.", "Parish", "parafia", "gmina", "powiat") names the county level: an explicitly written county, or, when no level is written as a county, a level above the place other than the hierarchy's last two (which may be a state and a country, however the country is spelled). So "Chicago, Cook County, Illinois" fits a Chicago registered as "Chicago, Cook, Illinois, USA" but not one registered as "Chicago, Cook, Illinois", which goes to the human, while "Jackson, Jackson County" does not fit the Jackson in Hinds County, "Jackson, Mississippi County" does not fit Jackson, Mississippi, USA, and "Brooklyn, New York County" does not fit Brooklyn in Kings, New York. In the first part every word counts ("Co." reads as "County"), so "Breton County, Kansas" never fits a town called Breton, nor "Breton, Kansas" the county. A text that fits two or more places is left for the human, and nothing else (population, nearness) breaks the tie. A near match (word order, an abbreviation) is surfaced as a note only, never auto-attached: a wrong `place_id` is worse than an unlinked `place_text` the recurrence-detection pass above will still catch. The same rule links claims written before their place was registered (`fha places link`), and `place_text` is never altered.

## 15a. Events

An **event record** gathers one happening that several records describe (a wedding known from a license, a newspaper notice and a family bible; a funeral; a reunion) into one file: whose event it is, who was there, the claims and sources that record it, and its story, told once. It is not a source and is never cited as evidence (§18). Its story cites sources like any prose.

**Events are optional and promoted, like places (§15).** Most happenings stay as the claims that report them, and nothing requires a claim to belong to an event. Recurrence is detected, not remembered: the report lists candidates (happenings that name several people, or a day several sources share; TOOLING §3e), the owner confirms one, and a tool writes the file. An owner may also write one by hand. An event file has no status of its own: it exists only once the owner has confirmed or written it.

**Not an event.** A census is a source reporting a state, never an event. A move is the gap between two residences, which no source states, so it is never stored. One birth and one death per person, and one marriage per couple, are already brought together from their claims by the rules that compare records of one fact (TOOLING §7d); they get an event record only when they earn a story or photos. Residence and occupation records are drawn as spans on the timeline, with no file written. A life story someone else wrote is a source (§14); the owner's own write-up across several events is a narrative (§17).

```markdown
---
id: e-5h4rq3mh5j                 # required; §10
aliases:                         # link-resolution handles, tool-maintained: the ID first
  - e-5h4rq3mh5j
title: Hartley-Cole wedding      # required; the owner's name for the happening
kind: wedding                    # required; free text, suggested words below
date: 1871-02/1871-03            # optional; EDTF (§11), may be an interval (a voyage,
                                 #   a three-day reunion); the settled answer
place: "[[l-7c1a9f4e22|Fairview]]"   # optional; one place link; the settled answer
subjects:                        # required; whose event it is: people, or the word none
  - "[[p-de957bcda1|Thomas Edward Hartley]]"
  - "[[p-cd795c61e0|Margaret A. Cole]]"
people:                          # everyone there, subjects included; hand-editable
  - "[[p-de957bcda1|Thomas Edward Hartley]]"
  - "[[p-cd795c61e0|Margaret A. Cole]]"
  - "[[p-075114a0f8|Caleb Comstock Hartley]]"
sources:                         # the sources that record it; hand-editable
  - "[[s-ea61339378|Marriage notice, Fairview Champion]]"
claims:                          # the assertions that are part of the happening
  - "[[c-60730c8524]]"
summary: Thomas and Margaret marry in Fairview early in 1871.   # optional; one line (below)
series: Hartley reunions         # optional; free text naming a run of events (below)
restricted: true                 # only when applicable (§19)
created: 2026-11-28              # required
---

> Purpose block (§16a).

## Story
(prose, one paragraph per line; every factual sentence cites [[s-…]], and uncited
prose is story, §18; AI-DRAFT and private markers work as in §16c)

## Notes
(working notes; never published)
```

Tools write the frontmatter keys in the order shown; a reader must not depend on order. A human may add any other `##` section; tools read the two above and leave the rest alone.

**The fields.**

- `id`, `title`, `kind`, `subjects` and `created` are required.
- `subjects:` says whose event it is: a list of people, or the word `none` for a group event that belongs to nobody in particular (a hundred-person reunion). `none` is a statement, so a blank or missing `subjects:` is not the same as `none`: it says nothing, and the event stays out of public output (§21a). A kind that always belongs to someone (`birthday`, `wedding`, `funeral`, `baptism`, `graduation`, `anniversary`, compared without regard to case) may not say `none`; the linter warns, and the event stays out of public output.
- `kind:` is free text. Spell these one way: the six above, and `reunion`, `party`, `memorial`, `visit`, `trip`, `voyage`, `celebration`, `ceremony`.
- `date:` and `place:` store the settled answer, the way a place stores its name and coordinates. The linter checks them against the member claims and reports a stored date that cannot overlap an accepted member claim's date, or a stored place that is not the place of any accepted member claim that has one (nor contains it through `within`, Appendix A.9). It never rewrites them.
- `people:` and `sources:` are the hand-editable cross-link surface, in the link form of a source's `people:` (§14). Tools add the people and the source of each member claim and never remove an entry a human added, except that setting a person or source aside takes it off the lists of the events that stay (§9).
- `claims:` lists the assertions that are part of the happening, as `[[c-…]]` links. This is **membership**, which differs from `corroborates:` (§8.4): a license being issued, the ceremony and "both of Fairview" are three different assertions about one day, and none of them corroborates another. A claim belongs to at most one event. A source may belong to several (an obituary records a death and a funeral).
- `summary:` is one sentence saying what the happening was, in the owner's words, as a person's is (§9): one line of text, never a list. It reads as story. A citation link written in it is tolerated and shows as a footnote, as in the story. The site shows it under the title; an event with none shows none, and no tool makes one from the story. A linked person the copy does not show reads as in the title (§21a).
- `series:` names a run of related events in the owner's words ("Hartley reunions", "Christmas at the farm"). Events whose `series:` match, case, spacing and punctuation aside, are one series, listed in date order on each of their pages. A series is only that shared text: there is no series file, and an event belongs to at most one. Each event in it is published or withheld on its own (§21a), so a series on a shared site lists only its public events and never says how many are left out.
- A person or source named on an event that was merged resolves through `merged_into` and `aliases:` (§9), as everywhere else.

**The event holds no fact of its own.** Its facts are its member claims, on their sources. Deleting every event file loses the groupings and the stories, and changes no claim and no completeness score.

**Events do not nest.** An event names no other event. A long episode (war service, an emigration) is a narrative linking several events (§17).

## 16. The curated person files

Per the filename grammars of §13, a person, stub or curated alike (§9), has, in their folder:

| File (`{surname}__{given}…`) | Nature |
|---|---|
| `…_p-xxxx.md` | **Profile:** the "hand this to grandma" document. One shape at either tier: a stub and a curated profile scaffold the same sections (§9); only the folder and the `tier:` flag differ, and how much of the body a human has filled in. |
| `…_research_p-xxxx.md` | **OPTIONAL working file:** this person's open questions and working answers (§17) and a `## Research Notes` of its own. It exists only once something is written in it (§16b); most people never have one. |
| `…_view_timeline_p-xxxx.md` | **Generated** from claims, EDTF-sorted. Never hand-edited. |
| `…_view_draft-queue_p-xxxx.md` | **Generated** uncited-claim backlog; consumed by write-biography. Never hand-edited. |

**Events on the timeline.** An event record (§15a) is one line on the timeline of each person it lists, in place of its member claims' own lines: its title, date and place, linking the event, for a person in `subjects:`, and an "attended" line for anyone else in `people:` (everyone listed, on a `subjects: none` event). A member claim is not shown again as a line of its own. On shared output, an event that is withheld (§21a) leaves its member claims to show as their own lines under their own rules.

**Profile structure:** frontmatter (§9), then:

```markdown
# Thomas Edward Hartley (1840-1941)

> **This person's record - yours to write.** The main page for this person:
> summary, biography, relationships. The summary lines under this note and
> the `## Sources` list are generated; everything else here is yours.

<!-- GENERATED-BEGIN summary by fha views summary on 2026-11-17 -->

*(Written by `fha views summary` from accepted claims. To write these lines by hand, delete the two marker comments around them.)*

**Born:** 3 March 1840 - Easton, Carrow Co., New York [[s-xxxx]]
**Died:** 19 January 1941 - Riverton, California [[s-xxxx]]
**Married:** [[p-cd795c61e0|Margaret A. Cole]] - February 1871, Fairview, Kansas [[s-ea61339378]]
**Parents:** [[p-075114a0f8|Caleb Comstock Hartley]] [[s-xxxx]] · [[p-d00c678c1a|Chastina Augusta Reed]] [[s-xxxx]]
**Children:** [[p-c4b26bb4bc|Ethel]] [[s-xxxx]] · [[p-83e768cacb|Frances]] [[s-xxxx]] · [[p-fa7541e871|Calvin]] [[s-xxxx]]

<!-- GENERATED-END summary -->

## Sources
(generated region, §21b - every source touching this person, from cited claims)

## Biography
(chaptered by era/place)

## Stories
(the incidental long tail, each linking its source)

## Research Notes
(hunches, leads, brick walls - see §16b; a question goes in the research file or `notes/questions.md`, §17b)

## Open Questions
(optional, never scaffolded: a short list of what the family still wonders about this person, for relatives to read - see §16b)

## Friends & Family
(non-relative connections and context - the FAN club)
```

**Citation density:** in the summary block, **one citation per line** is sufficient; it is a curated overview. In the body sections, factual statements should carry **all relevant citations** (every source that supports the fact), since the body is where corroboration is shown. (Tooling may suggest missing citations by matching prose against claims; see `TOOLING.md`.)

**The summary lines** say who the person was in a few plain lines a reader with no tools sees first: `Born`, `Died`, `Married`, `Parents`, `Children`, each fact citing its source, people as `[[p-…|Name]]` links (zero-hop, since person filenames carry IDs, so searching the link's ID finds the person). Tools write them from **accepted** claims only, as a generated region (§21b) right after the H1 and its purpose block: `fha views summary` (and `fha views refresh`) rewrites the region in place, so it is plain text on disk, readable with no tools, and stale only until the next refresh. A line with nothing accepted behind it is left out; a birth or death known only from a baptism or burial says so (`baptized …`, `buried …`). `Married` lists each wedding in date order, a divorce right after the marriage it ended: a couple who married, divorced and married again shows both weddings. Records of one couple's marriage are one wedding unless a divorce falls between them. With `views: completeness_line: true` in `fha.yaml` (§12.4), tools add one last line, `Records`, the person's completeness (TOOLING §7a): it is generated like the rest of the region and, like the region, never exported. **Hand curation stays possible:** delete the two marker comments and the lines become the human's: tools never rewrite summary lines that carry no markers, and the linter cross-checks such hand-written lines against accepted claims and flags drift.

### 16a. The purpose block

Every document a tool writes or scaffolds (a profile, a source record, a generated view, the optional research file, a place page) opens its body with a short, **visible** purpose blockquote: real markdown, never an HTML comment, stating what the file is, who writes it, and where to work instead if it isn't the reader. It answers the question a `<!-- GENERATED … -->` header cannot, because an HTML comment is invisible in Obsidian preview, the generated site, and GitHub, exactly where the warning is most needed. The block is scaffolding for the working archive, not content for the family: `fha site` and `fha packet` strip it from anything they render or copy (§21b).

### 16b. `## Research Notes` and the optional research file

Every profile carries its own `## Research Notes` section (above): free prose for hunches, leads and brick walls, the lightweight default home for working notes on this person.

A research file holds what outgrows that: `## Research Notes` (the overflow, not a duplicate of the profile's section) and `## Open Questions` (this person's questions and working answers, in the §17b entry form). **It exists only once something is written in it.** No tool scaffolds an empty one: `fha person new`, `fha stubs` and `fha person promote` never create it, and a tool that writes this person's first question or overflow note creates the file at that moment. A research file holding nothing but its scaffold is clutter and may be deleted. A person with both keeps the profile's `## Research Notes` as the short version; tooling never reconciles the two.

A profile may also carry a short `## Open Questions` list of its own: plain lines a relative can read (`- When and where did he die?`), not §17b entries. No tool reads it as a question or scaffolds it empty; `fha person edit|note|edit-note --section questions` writes to it on the owner's word and makes the heading in its §9 place the first time. The site shows the profile's `## Research Notes` and `## Open Questions` together at the foot of the person page, at most four lines of each (list items, or paragraphs when there is no list), private and AI-draft text withheld as anywhere else (§16c); a section the profile does not have shows nothing.

The `## Sources` section is never hand-maintained; it is generated from cited claims (§21b).

### 16c. Marked prose: AI drafts and private notes

Three HTML-comment markers change what happens to prose when it is published. They are plain comments, invisible in a rendered page and readable in any text editor.

- **`<!-- AI-DRAFT … -->`** marks prose an AI drafted that no human has accepted. The marker sits at the **end** of the span it covers; the span begins at the previous AI marker of either kind or the previous `#`/`##` heading, whichever is nearer. The text inside the marker is free provenance (model, date, task). Publication drops the whole span, marker included. In a transcript companion, one `AI-DRAFT` marker anywhere says the text is an unreviewed machine reading of the images. That marker cuts nothing there: the words are published, the page does not say how they were made, and no marker line is ever printed. Each marker is one comment, usually one line, and may span lines, and then its `-->` ends the line: a single marker, or an opening line closed by `<!-- /AI-DRAFT -->` (the closing line may carry a note; one pair for each page is fine).
- **`<!-- AI-ACCEPTED … -->`** is the same marker after a human accepted the span (`fha confirm draft` rewrites it in place, appending `(accepted DATE)`, so the provenance is kept). Publication keeps the prose and drops the marker. In a transcript with no `AI-DRAFT` marker left, it says a human checked the text against the images; a transcript with neither marker makes no claim either way. An opening `<!-- AI-ACCEPTED … -->` in a transcript may be closed with `<!-- /AI-ACCEPTED -->` or a leftover `<!-- /AI-DRAFT -->`.
- **`<!-- private -->` … `<!-- /private -->`** fences prose that stays in the working archive. Every shared copy drops the fenced text: a standalone `fha site` build, `fha wikitree`, and `fha packet` (the profile, a research file copied with `--include-research`, source records, and a source's typed text files alike). The owner's own working copies keep it: the linked site preview, `fha serve`, the standalone HTML views, and backups. Fences nest, so a fence wrapped around a section that already holds one ends only at its own closer. A person named only inside a fence is not named in what ships.

**A transcript's working notes.** A transcript companion (any text file a source page prints the words of: a `transcript`, `extracted-text` or `translation`, or a typed record) keeps notes about the work (a correction history, the claims it touched, a research remark) under one heading, `## Transcriber's notes` or `## Notes on this transcript`, as the last section of the file. Any line that holds only those words counts as the heading, however it is written: a heading at any level (`#` to `######`), a plain line (with or without a `---` or `===` underline), bold or italic, in square brackets, with a trailing colon, full stop or dash, or a parenthesis (`(2025)`), in any case, with a straight or curly apostrophe; "Transcriber", "Transcribers'" and "Transcription" count for "Transcriber's", "note" for "notes", and "transcription" for "transcript". A bare `Notes` heading does not count: a document may have its own. Everything from the first such heading to the end of the file, a later heading included, is notes, not the record's words: every shared copy leaves it out (the standalone site's record page and home page, and the copy of any `.md` or `.txt` file of a source in `fha packet`), and the linked preview shows it after the words under a label saying it is not part of the record. The heading is found on the file as written, before fences and markers are read, so one inside a private fence still ends the words (fail closed). A draft marker anywhere in the file, notes included, still labels the words unchecked. A notes heading above the record's words (a title at most above it) leaves the page with no words; the site build warns, and lint names the file.

All three markers fail closed, and drafts and fences are judged together on the text as written, so neither can hide the other's boundary. A damaged AI marker (an unterminated `<!-- AI-DRAFT`, a stray marker word) anywhere in a person's record withholds all of that person's published prose rather than risk publishing a draft: the site drops Biography, Stories and Research Notes, and `fha packet` and `fha wikitree` refuse the profile. A place page (§15) takes the same markers, and a damaged one withholds all of the page's published prose. A damaged marker in a transcript (a stray `AI-DRAFT` word, an opening never closed with `-->`, a closing line with nothing to close) leaves that transcription off the record's page. An unterminated `<!-- private -->` hides everything after it.

## 17. Notes and the research ladder

`notes/` is the **general** workspace: research strategy, todos, surname studies, multi-person narratives.

- `notes/research/`: working notes spanning people or topics.
- `notes/narratives/`: the owner's write-ups of stories that span people, places or events (§17e); every factual sentence cites a source or reads as story; a narrative marked `share: true` has a page on the shared site. A narrative may link event records (`[[e-…]]`, §15a), and it is the home for a write-up that spans several of them (a war service, an emigration), since events do not nest.
- `notes/site-pages/`: web pages of the owner's own for the site, and the list of them (§12.5).
- `notes/questions.md`: the questions and working answers that span people or concern no one person (§17b). A question about one person may instead live under `## Open Questions` in that person's research file (§16b); the format is the same and tools read both.
- `notes/research-log.md`: the research log (§17c).
- `notes/records-to-get.md`: records to order, request or visit (§17d).

Notes connect to the core elements through ID links in their text, and linked frontmatter `persons:` / `sources:` / `places:` lists. **A script reading only the IDs those links resolve to must be able to reconstruct every connection**: the bare ID is the load-bearing part; the double brackets are durable plain-text delimiters, and the editor's *resolution and graphing* of them is an editor convenience, never load-bearing.

### 17a. The research ladder

Everything not yet proved climbs one ladder, written in one place: the question entry (§17b).

1. **Question:** something not known. "Who were Margaret Cole's parents?"
2. **Working answer:** the same entry, with a guess, the reason for it, and what would settle it. A guess is not a separate object: answering a question without proof is adding those lines, and the entry gains an `h-` id so it can be referred to.
3. **Build on it:** research may continue past a guess. A guessed relationship may be entered on the person's `relationships:` with `status: hypothesis` and `hypothesis: h-…` naming this entry (§9), so the tree can be followed past it and anyone reading the tie can find why it is believed; the tree and the site draw it as a guess, and exports leave it out. A guess is taken away as easily as it was made; a tie a claim proves is changed in that claim.
4. **Settle:** one of three ways:
   - a source says it: process the source, and its claim carries the fact like any other;
   - the pieces add up: write the reasoning as a proof-argument source (§14), a short write-up of why the evidence, taken together, proves it, whose claim cites the evidence;
   - it is wrong: the guess is ruled out. Its lines leave the entry and one dated `context:` line records it (`ruled out h-…: Daniel Cole - his daughter Margaret died in 1852`), so the same guess is not made again. The question stays open for the next guess, which gets a new `h-` id.

**Weak source or working answer?** If anyone or anything other than the researcher says it (a family story, an index entry, another researcher's tree), it is a source, processed with a low-confidence claim (§8.5). If only the researcher says it, it is a working answer. A guess is never a claim, since a claim requires a source.

### 17b. The question entry

An entry is an `## Q:` heading, then one markdown list line per field. The `- ` at the start of each field line is part of the format: tools find the fields by it.

```markdown
## Q: Who were Margaret Cole's parents?
- origin: human
- status: open
- refs: [p-cd795c61e0]
- ask: Aunt Rose
- priority: high
- id: h-4f20aa91c3
- guess: Daniel Cole and Ruth Ames of Easton, New York
- basis: the only Cole household in Easton in 1850 with a Margaret of the right age
- verify: Margaret's death certificate, or Daniel Cole's will
- context:
  - 2026-06-12 (human): 1850 census checked; Margaret, 9, in Daniel's household
```

- `origin:`: `human` | `tool` | `agent`; machine questions are marked at birth.
- `status:`: `open` · `answered [[s-…]]` · `resolved` · `closed (not pursuing)`. `answered` and `resolved` mean the same, and either may carry the link that settled it. Closing without an answer is a legitimate, recordable research outcome. The status is the question's; a guess that proved wrong is recorded in `context:` (§17a), not here.
- `refs:`: a bracketed list of bare IDs, `[p-…, c-…]`, naming who and what the question is about.
- `ask:`: optional; who can answer it, as a name or a person ID (`Aunt Rose`, `p-…`, `owner`). A question only a living relative can settle is put to her on the next call or visit, and a search for `- ask: Aunt Rose` (and her person ID, when she has one) lists what to ask her.
- `priority:`: optional; `high` | `normal` | `low`. Absent means `normal`.
- `id:`, `guess:`, `basis:`, `verify:`: present once the question has a working answer (step 2 of the ladder). The `h-` id is added with the guess and never changes or is reused; the people in `refs:` are the people the working answer is about.
- `context:`: dated, origin-attributed findings indented beneath it and appended over time.
- `share:`: optional; `family` marks a question the human is willing to show relatives (the shared site's questions page, `TOOLING.md` §12). Only its heading and `refs:` are shared; the working answer and `context:` never leave the archive. Absent means the question stays in the working archive. Like `status:`, it is the human's to set.

`ask:`, `priority:` and `share:` are the human's to set. Tooling may propose a value for one of them in a `context:` line, and writes the field only when he says so. `ask:` often names a living relative, so neither it nor `priority:` leaves the archive: the questions page shows only a question's heading and `refs:`. A tool that reads questions may ignore both.

Tooling may propose answers and closures and append context; status changes require human confirmation.

**What belongs here.** A question is written down when a person asks it, or when two claims conflict (a `contradicts:` pair, §8.4). A gap a tool can compute (no birth date, no parents, no source for a provisional date) is never written as a question: the tools work it out from the records, `fha report` shows it from the last whole check, and a written copy would only go stale.

### 17c. The research log

`notes/research-log.md` records searches performed (including empty ones) so no collection is fruitlessly re-searched, and so "reasonably exhaustive" is demonstrable. It is the one search log: hand searches, executed `research-next` plans and every `fha capture` append to it.

```markdown
- date: 2026-06-12
  question: "[[h-4f20aa91c3]] parents of [[p-cd795c61e0|Margaret Cole]]"
  repository: Ancestry
  collection: "Kansas State Census, 1875"
  years: 1875
  terms: "Hartley, Breton Co."
  result: nil

- date: 2026-07-09
  question: "death of [[p-de957bcda1|Thomas Edward Hartley]]"
  repository: Breton County clerk
  collection: "Death register"
  years: 1911/1925
  terms: "Hartley"
  result: unavailable (the clerk's office holds no registers before 1930; they went to the state archive)
```

One entry per search: a markdown list item whose other fields sit on two-space-indented lines below it. `date` (required); `question` (the objective, free text, which may link a question, a working answer or a person; a person ID there makes the search count for that person); `repository`; `collection`; `years` (optional: the years of records the search covered, in EDTF, such as `1875` or `1911/1925`; with no `years`, the search covered whatever the collection holds); `terms`; `result`, one of:

- `nil`: searched, and nothing was found in what the entry says was searched;
- `found [[s-…]]`: found, and processed as that source;
- `partial (note)`: something found, the note says what;
- `staged inbox/…`: captured into the inbox, not yet processed;
- `requested (note)`: asked for by letter, email or form, and no answer yet;
- `unavailable (note)`: could not be searched at all (the office was closed, the records are lost or closed to the public, the site was down); the note says why.

`fha capture` appends exactly this shape, one entry per capture, with `result: staged` and the inbox path.

**A nil says what one search covered.** It is not on its own evidence that the record was never made: it supports a negative finding (Appendix A.2) only together with what shows the record would have been made, survives for those years and that place, and could have been found by that search, and that reasoning is written in a proof-argument source (§14). An `unavailable` or `requested` entry is no evidence either way: the search is still to be done.

Entries are **dated** because collections grow: a nil from 2024 is worth re-running in 2027. `research-next` and the report **check the log first**: "already searched (date)" is surfaced before any lead is proposed. An `unavailable` or `requested` entry is shown as still to do, never as already searched.

**Search history is optional.** The log is useful when present and never needed to understand or operate the archive. Being a durable record, it lives under `notes/`, never in `.cache/`.

### 17d. Records to get

`notes/records-to-get.md` lists records known to exist and not yet in hand: a certificate to order, a file to request, a film image shown only at a FamilySearch Center, a page behind a subscription, a book to borrow or buy. A question (§17b) is something not known; a record to get is known, and only not held. A search already run belongs in the log (§17c).

```markdown
## Kansas State Vital Records Office

- Thomas Edward Hartley: death certificate (about 1915, Breton County, Kansas). Order by letter or online. Cost not known. Refs: p-de957bcda1
- Ethel Hartley: death certificate (1931, Fairview, Kansas). Order by letter. $15. Refs: p-c4b26bb4bc REQUESTED 2026-11-22

## FamilySearch Center

- Thomas Edward Hartley: 1850 census page (1850, Easton, New York). Film image at a center. Free. Refs: s-7k2m9q4w1e, p-de957bcda1 DONE 2026-06-12 (s-7k2m9q4w1e)
```

- **Groups.** Each `## ` heading names where the owner sends or goes: a county or state office, Social Security, a national archive, a court, a church or archive, a FamilySearch Center, a subscription, a library. A line belongs under one.
- **One line per record**, a markdown list item at the start of the line (`-`, `*`, `+` or a number): `- Person: record wanted (date, place). Where and how. Cost if known. Refs: …`. The person comes before the first colon; the record runs to the first sentence end outside brackets. `Refs:` lists bare IDs (sources, people, a working answer's `h-`). Indented lines, prose, headings and comments are not records.
- **Stamps** go at the end of the line: `REQUESTED yyyy-mm-dd` when it is asked for, then `DONE yyyy-mm-dd (s-…)` when it arrives, the brackets naming the source it was processed as, or saying in words what came back. A line is never deleted: done lines show what was tried and paid for. Asking also logs `requested (note)` in the research log (§17c), and the reply is processed as a source like any other.
- **Computed, not copied.** A source held only as an index entry, an abstract or a transcription says where its original is with `original:` (Appendix A.6), so those need no line here. The file holds only what no record says: a book, a subscription page, a record not yet indexed anywhere, a request sent.
- **Private.** The file itself stays in the archive: no public output, packet or export reads it (a backup copies it like every record). It may name living people and what was paid. A story (§17e) listing the records still wanted can be written from it, only on the owner's yes; that story leaves out living and restricted people (apart from the contact he names for the page), costs and request stamps, and is published as any story is.
- Optional: a missing file, or one with no list items, means nothing recorded yet.

### 17e. Narratives

A narrative is the owner's own write-up of a story that spans people, places or events: the move west, a war service, how the farm was lost. It lives at `notes/narratives/{slug}.md`, one file per story, named by the owner (any lowercase slug), and is what the family site's story pages are made from.

```markdown
---
title: How the Hartleys came to Fairview          # required; the story's name
summary: Thomas and Margaret leave New York for a railroad town in Kansas.   # optional; one sentence
author: Alex Bradford                             # optional; who wrote it: a name, or a [[p-…]] link
date: 1868/1871                                   # optional; EDTF (§11): the years the story covers
share: true                                       # optional; true gives it a page on the shared site
people:                                           # optional link lists, in a source's form (§14):
  - "[[p-de957bcda1|Thomas Edward Hartley]]"      #   who, where and which happenings it is about
places:
  - "[[l-7c1a9f4e22|Fairview]]"
events:
  - "[[e-5h4rq3mh5j|Hartley-Cole wedding]]"
restricted: true                                  # only when applicable (§19)
created: 2026-12-03                               # optional; the day it was written down
---

# How the Hartleys came to Fairview

(prose, one paragraph per line; every factual sentence cites [[s-…]] (§18) and uncited prose
reads as story; people, places and events linked by ID; photos embedded with ![[s-…|caption]];
AI-DRAFT and private markers work as in §16c)
```

- `title` is required; everything else is optional. `date:` says what period the story covers; it asserts no fact. `created:` is the day the story was written down (`YYYY-MM-DD`), as on a person, source or event record, and a tool that writes a narrative stamps it; lists of stories put the newest written first, and a story with no `created:` after those, by the period it covers. The `people:` list is read the way other notes' `persons:` is (§17).
- `author:` is the byline, shown only when given: one line, a name typed as plain text or a `[[p-…]]` link to the writer's person record. It is published as the prose is (below), so a typed name prints as written and a linked living author reads `[Living Person]` (§2, principle 6).
- **Sharing is a choice.** A narrative appears on a shared site only with `share: true`; without it, it stays in the archive and on the owner's own working copies. `share:` is a choice to publish, not a privacy flag (§19): a narrative carrying `restricted` stays out of every public output and every packet, whatever `share:` says. Of everything that leaves the archive, only `fha site` reads narratives; packets, GEDCOM, WikiTree and the printed reports leave them out.
- **Published like an event's story** (§21a): `AI-DRAFT` spans and private fences are dropped and fail closed as in §16c, and a story left with nothing but headings once they are dropped has no page and no link until some of it is accepted; a linked living or unknown person reads `[Living Person]` and a linked restricted person `[Restricted Person]`; a photo embed follows the photo's own rule (an embed is placed by hand, §21); a link to an event, place or source that may not be published shows its words with no link; a name typed as plain text is published as written, and the private fence (§16c) is the owner's tool for a sentence about someone living. A narrative is not a source and is never cited as evidence; it cites sources.
- The `people:`, `places:` and `events:` lists are cross-links for finding the story ("Stories about Thomas"). On a shared site a living or restricted person in `people:` is left off it with no placeholder and no count; a narrative is not withheld because someone living is in it.
- Research notes, questions and the logs in `notes/` are never published; §12 lists the other files there that the site reads.

## 18. Citations and linking

Double-bracket ID links, greppable and tool-verifiable:

- **`[[s-xxxx]]` is the standard citation** on factual statements in any narrative body. It matches natural research practice (footnotes cite evidence) and is zero-hop: searching the ID surfaces the source record *and* its files together (the bare `s-xxxx` is a substring of the link). The double brackets are durable delimiters: plain text in any editor, and a link in every tool and export that reads the archive. Obsidian resolves a link by file name only, never through `aliases:`, so it shows an ID link as unresolved; searching the ID there finds the record, whose file name ends in it.
- The link always carries the **immutable ID**, so a citation survives a record rename. The target is the bare ID or the record's **file stem**, which always ends in its ID (§13): `[[hartley__thomas_edward_p-de957bcda1]]` is the same link as `[[p-de957bcda1]]`. A stem resolves by the ID at its end and nothing else, so a stem whose leading part no longer matches the file's name (the record was renamed since) still resolves. An optional display follows a pipe: `[[p-xxxx|Margaret Cole]]` reads as the name and links by ID.
- `[[c-xxxx]]` is permitted when claim-level precision matters (one disputed assertion and its status), the exception; it resolves to the claim's source record (§8.7). A claim has no file of its own, so its stem form names the source and puts the claim ID as the display: `[[source_stem|c-xxxx]]` or `[[source_stem#Claims|c-xxxx]]`. A link to a source whose display is exactly a claim ID is a link to that claim.
- `[[p-xxxx]]` cross-links people; `[[l-xxxx]]` a place. Both zero-hop via the record's ID/alias.
- `[[e-xxxx]]` cross-links an event record (§15a), as a person link does. It is **never a citation**: an event holds no evidence of its own, so a sentence that links only an event is uncited, and reads as story or context. A fact about the event cites its sources.
- **Link mode.** `fha.yaml`'s `links:` says how tools *write* a link; every reader accepts both forms whatever it says. `id`, the default, writes the ID as the target: `[[p-xxxx|Margaret Cole]]`, `[[s-xxxx]]`, `[[c-xxxx]]`. `obsidian` writes the record's file stem, so Obsidian, which follows a link by file name only, can follow it: a person `[[cole__margaret_a_p-xxxx|Margaret Cole]]`, a source `[[letter_s-xxxx|s-xxxx]]`, a claim `[[letter_s-xxxx#Claims|c-xxxx]]` (its source's stem, opened at the Claims section; an event's `claims:` entries take this form too, so the event is joined to each claim's source), an event `[[hartley-cole-wedding_e-xxxx|Hartley-Cole wedding]]`, a place `[[fairview_l-xxxx|Fairview]]` (the stem of its place note or place page, §15). Display text already written is kept; a link with none gets the person's or place's `name`, the event's `title` or the source's ID. Inside a Markdown table the display follows `\|` (`[[cole__margaret_a_p-xxxx\|Margaret Cole]]`), as Obsidian writes it there, and every reader takes `\|` as the separator in either mode. A link to a merged person or source is written to the record it was merged into. A place link takes the stem form once its place note or page exists and keeps the ID form until then. Two kinds of link keep the ID form in both modes: a link inside a fenced block such as the claims YAML, which Obsidian does not follow; and a claim link with display text of its own, which the stem form cannot carry. With `obsidian` set, `fha lint` warns about a person, source, event or claim link, or a place link whose note or page exists, with an ID target or a stem that no longer matches its file, and `fha normalize-links --obsidian` rewrites both; the same command converts an archive when the mode is first turned on. A file name changes when its record is renamed, so in `obsidian` mode every tool that renames or removes a record file (a person rename, the tombstone a person merge leaves, a source merge, `fha lint --fix-ids`, an event rename, a place page renamed with its place) points the person, source, event, claim and place links to that record at its current file in the same run, in event records and place pages as in every other file: a merged record's links at the record it was merged into, a moved claim's at its new source, and a plain `[[old name]]` link that Obsidian followed by a file name `--fix-ids` replaces at the new file, its words kept as the display. The tool says how many links in how many files it changed, `--dry-run` shows the same count, and a failure or an interruption puts those files back with the rest of the run; a file that cannot be put back is named, never reported as undone. `--fix-ids` is the one exception: it keeps the IDs and file names it gave even when the links cannot be updated, since every tool still finds the old name in `aliases:`, puts the link files back, and names `fha normalize-links --obsidian --write` to finish. It also leaves a `[[old name]]` link as written, and says so, when another file in the archive carries the same name, since the link may mean that file. Moving a record to another folder keeps its file name and changes no link. In `id` mode a rename changes no link, since an ID never changes. A value other than `id` or `obsidian` reads as `id`, and lint names it. A link whose display is exactly its own ID reads as the same link with no display. The mode changes only how a link is written, never what any export withholds (§19): an export that copies a record's text reads its file-name links back to the ID form, since a file name carries the record's name.
- **Embeds.** An Obsidian embed of a record, `![[hartley__thomas_edward_p-xxxx]]` or `![[p-xxxx]]`, shows that record inside another note and is a link to it under every rule in this section: a rename or merge points it at the current file, an export that copies a record's text reads it back to the ID form, and lint checks it, always keeping its `!` and the display it was written with (a tool adds no name to it; a claim embed takes the claim form, `![[letter_s-xxxx#Claims|c-xxxx]]`). An embed or a link naming a person's research notes or one of their views by file name (`![[hartley__thomas_edward_research_p-xxxx]]`) stays on that file, and a person rename points it at the file's new name. Two kinds keep the form they were written in: a photo put in the writing by its source's ID, `![[s-xxxx|Margaret on the porch]]`, from which the site shows the source's picture, stays as it was written in both modes, through a merge of its source too (the kept source says which picture that ID shows, `merged_from:` in §14), and draws no lint warning; and an embed of a picture, a scan, a recording or any other file that is not a record (`![[1880-census_s-xxxx.jpg]]`) is never changed. `fha normalize-links` leaves an embed written by name as it is, since Obsidian finds an embed by its file name only.
- **Forgiving by default.** A hand-typed single-bracket `[s-xxxx]`, a bare `s-xxxx`, a human alias (`[[grandmas-album]]`), or an Obsidian fragment (`[[s-xxxx#Notes]]`) all still resolve, and nothing rejects them. On request, `fha normalize-links` rewrites a single-bracket `[s-xxxx]` to `[[s-xxxx]]` and a resolved name or hand-made stem link to `[[id|name]]`, keeping the human's text as the display; a file-stem link already carries its ID and is left as written. It leaves a fully bare ID in prose alone, since it cannot tell a citation from a mention, and never guesses an ambiguous name.
- **Uncited prose is by definition story/context, never fact.**
- Exporters swap links for refs; the WikiTree exporter renders `[[s-…]]` as `<ref>` blocks from the source's `citation` field, and redacts the display name of any `living`/`unknown` person (§19).

**Resolution and the alias surface.** A `[[ ]]` link's target may be an ID, a record's file stem, or a name/stem; a file stem resolves by the ID it ends in, and anything else resolves to a canonical ID through the record's `aliases:`. A `#Heading` or `#^block` suffix on the target (`[[s-xxxx#Claims]]`) is ignored for resolution. Three related fields stay distinct in purpose so they never conflate: **`aliases:`** are link-resolution handles, namely the canonical ID, any human stems, and (for persons *and* places) the `name` plus its public other names mirrored in (a person's `name_variants`, `name_at_birth`, `married_name` and `also_known_as`, a place's `alt_names`), so a name-link resolves; **`name_variants:` / `alt_names:`** are the display/genealogical name variants a human curates, the *source* the tool mirrors into `aliases:`; **`face_tags:`** are exact photo people-tag strings (§20). The human edits `name` / `name_variants` / `alt_names`; the tool keeps `aliases:` in sync. Because mirrored names can collide (two `Springfield`s, two `John Smith`s), the alias-clash check (`TOOLING.md` §3) governs all of them, and a clashing name resolves only when pinned to its ID (§7). In Obsidian, `aliases:` only helps find a note while typing `[[`: picking a suggestion writes the file name as the link's target and the alias as its display, and the tools follow that link by the ID the file name ends in. A name marked `restricted` (an entry in a person's other-name fields carrying `restricted: true`) still resolves through the alias surface internally, since the tools read it from the field it sits in and never mirror it into `aliases:` (§9), so links and search keep working, but its display is redacted in any external export: the same internal-resolves / external-redacts rule that governs a `living` person's name (§19).

## 19. Privacy

Two privacy flags; no tier system. Flags appear only where they apply.

- `living: true | false | unknown` (Person): drives redaction in any external export, packet, or publication. **`unknown` is treated as living** for all external-facing output; stubs default to `unknown` (uncertainty is safe by default).
- `restricted`: a marker placed on whatever should stay out of public output: a **source**, a single **claim**, a whole **person**, a **name** (an entry in any of a person's name fields, `name_variants`, `name_at_birth`, `married_name` or `also_known_as`, written as `{value:, restricted: true}`, how a private prior name is recorded), an **event** record (§15a), which then stays out whole (§21a), a **narrative** (§17e), which then stays out of every public output and packet, or a **place** in the registry, which then has no page, link or pin in public output, where a claim at it shows the nearest public place above it instead (§15). An address whose every tie stays out is restricted with no marker, and `restricted: false` turns that off (§15). A restricted place changes nothing in a packet or a printed report, which name places as recorded. On the other kinds, plain `restricted: true` is excluded from public output and from packets unless `--include-restricted` is passed. It may carry a free-text **type** instead (`restricted: dna`, `restricted: by-request`, …) when types must be told apart; two are **no-override**: `dna` (always restricted; a packet includes it only when `--include-dna` is passed as well as `--include-restricted`, §21) and `by-request` (a person who asked to be left out, honored by every export path with no opt-in). The one exception is a picture the owner placed by hand on the shared site, which shows where it was placed with a build warning (§21, principle 6); no flag opens either type. The marker keeps material in the archive and out of what leaves it; nothing is deleted, and a restricted name still resolves internally (§18).

**Recordings.** A voice cannot be redacted the way a name can, and a recording often names people who are still alive. A recording is any audio or video file on a source, whatever role its entry gives it. A source's `speakers:` (Appendix A.10) lists who is heard on its recordings. Public output plays or copies a recording only when all of these hold:

- the source says `rights: recording_ok: true` (A.6);
- `speakers:` lists at least one person, and every speaker is `living: false` and not restricted;
- no one else the source names (its `people:` and its claims) is living, unknown or restricted, and a name there that does not resolve to a person counts as living;
- the source itself may be shared under §21.

Any other recording stays in the archive: public output plays nothing and does not give the file's name, which often names the person interviewed. A packet carries a recording only when it would play in public output. The owner's own working copies (the linked site preview and `fha serve`, which are not public output) play every recording.

## 20. Embedded metadata

An AI photo-categorization pipeline (a separate tool, not part of this kit) is a curation-layer adapter writing IPTC/XMP: keywords, verbatim transcriptions, AI captions, date-confidence tags. Embedded metadata is part of the durable layer; it travels with the bytes. Integration rules:

1. **Date mapping is bidirectional.** Photo metadata cannot hold partial dates, so a photo's date is two parts: the **digits** live in EXIF `DateTimeOriginal` (a forced full `YYYY-MM-DD`, rule 2), and a keyword **`DATE: {pattern}`** says how much of them to believe. The pattern is letters only: `Y`, then optionally `M`, then optionally `D`, each followed by `!` confident, `~` best guess, or `?`/nothing unknown; trailing time letters (`H`, `M`, `S`) are allowed and ignored. Building the date stops at the first component that is unknown, so a pattern with no confident or best-guess component gives no date; a best-guess year followed by a confident month (`Y~M!`) also gives none, since EDTF cannot say it. Only a photo carrying a `DATE:` keyword has an archive date: its presence is what says a human reviewed it, since EXIF alone is often the scan's own date. A `DATE:` keyword holding digits (`DATE: 1880`) is not this grammar and gives no date; tools report how many photos carry one.

   | Keyword pattern | EDTF |
   |---|---|
   | `Y!M!D!` (1942-11-25) | `1942-11-25` |
   | `Y!M!` (1960-05) | `1960-05` |
   | `Y!M~` | `1960-~05` |
   | `Y!` | `1960` ( This is the same as Y!M?D? )|
   | `Y~` | `1960~` (circa) |

   A keyword pattern cannot say "the 1960s"; a decade belongs in a claim's `date:` as `196X` (§11). (`19XX` is a century in EDTF, not a decade.)

2. **`import_date` never becomes truth.** The forced full `YYYY-MM-DD` written for EXIF compatibility is a technical workaround; only the EDTF value flows into archive records.
3. **On processing, the source ID is embedded as a keyword:** `SOURCE: s-xxxxxxxxxx`. Third redundant carrier of the source↔file link: in a photo, and in a documents-root file whose format holds metadata. **Every keyword the tools add or remove goes into all three keyword fields photo managers read** (IPTC `Keywords`, XMP `dc:subject` and Lightroom's `lr:hierarchicalSubject`) in one write, and keywords are read as the union of the three; IPTC is left out only where a format has no standard IPTC block (PNG, GIF, HEIC, WebP, PDF). Lightroom reads and saves the XMP lists, so a keyword written to IPTC alone would be invisible there and could be erased by its next metadata save.
4. **People in photos: bare `p-xxxxxxxxxx` ID keywords + the `face_tags:` map.** Each person record's `face_tags:` (plus `name`/`name_variants`) maps the library's existing face/people-tag strings to the p-id, the resolution layer, one durable line per person, no *name* double-tagging. On top of that, tagging tooling writes a **bare `p-id` keyword** onto the photo (in the rule-3 fields) for each identified person (e.g. keyword `p-de957bcda1`): an in-file, unambiguous marker that survives any catalog and settles same-name collisions outright. Always previewed; `fha photoindex tag-person` applies them across a face-tag match or to specific photos.
5. **AI output stays marked as AI** (analysis keywords, marker blocks); human captions are preserved.
6. AI-derived assertions raised into claims enter at `status: suggested`.
7. **A wrongly-embedded keyword is cleared or corrected only through `fha source clear-keyword`, never by hand**: the same durable-layer discipline as every other write in this section; the stray value comes out of every keyword field and a correction goes into all of them (rule 3). Scope is documents-root only (photos-root person-keyword correction is a separate, undesigned decision); `fha lint --with-exif` is what finds the candidates. A family-site keyword (rule 9: `PUBLISH:`, `RELATED:`, `ALBUM:`) is the owner's own mark, not a record's identity, and is corrected with `fha photoindex publish --remove`, or in a photo manager.
8. **Face regions are read, never written.** A photo manager that marks faces (Lightroom, digiKam, Picasa, Apple Photos on export) stores each as a named box in the photo's XMP (the Metadata Working Group `mwg-rs:Regions` list). The photo index reads those boxes and keeps each as its name and its position as fractions of the picture's width and height, in its cache (`.cache/photos.sqlite`), never in a record. A box's name resolves to a person the way a face tag does (rule 4, `face_tags:`); one that resolves to no one is an unidentified face. No tool writes, moves or removes a region: they are the photo manager's, and the cache is rebuilt from the photos. Public output follows the photo's own rule (§21): a photo showing a living person stays withheld, so no living person's box ever ships (except on a photo the owner placed by hand, §21, which still never names them), and a box that resolves to no one ships, where the photo does, labelled "Not identified". A box whose name could be a living, unknown or restricted person withholds the photo the same way, even when the name is shared by several people and so resolves to none of them: such a face is never shown as "Not identified". A face tag settles the name: when a person's `face_tags:` carries it, only the tagged people count, and a bare `p-` keyword on the photo (what `fha photoindex tag-person` writes) narrows a shared name to the person it names. This hold applies wherever the site picks a photo itself (strips, galleries, photo pages, a source's own page, an event's photos, an automatic portrait); a photo the owner placed by hand still shows where it was placed, with the usual build warning and lint W197 (§21). While a photo is held for a shared name, the build closes with a note naming the photo, never the person, and how to settle the face. A box whose name is shared only by people who are not private is not drawn, since it cannot say which of them it is.
9. **Photos marked for the family site.** Three keywords say what the shared family site does with a photo that is not a source. `fha photoindex publish` writes each into all three keyword fields (rule 3); a photo manager can add them by hand. Case and spacing do not matter. Like every keyword, they count for the whole physical photo: marking the front marks its back.
   - **`PUBLISH: Family Site`** marks the photo for the site. It is the one switch: without it, a photo that is not a source stays off a shared site (§21), whatever else it carries.
   - **`RELATED: p-…`**, **`RELATED: e-…`**, **`RELATED: l-…`** tie the photo to a person, an event or a place it belongs with but does not show: a photo the person took, their house, the hall where the reunion was held. A bare `p-` keyword (rule 4) still means the person is in the photo; `RELATED:` never does, so it adds no one to a face count or to a packet's "photos of them".
   - **`ALBUM: name`** is an ordinary keyword the owner may use for anything. The site reads it only for album names listed under `site: albums:` in `fha.yaml` (§12); there it puts a marked photo into that album, which the site shows as a gallery of its own.

## 21. Publication and export

Generated output that leaves the archive falls into two categories with different binding privacy rules: **public output**, meant for redistribution beyond the family, and **private export**, a family-facing copy that stays within the family but is gathered outside the archive's own access controls.

**Public output, living-person redaction (mandatory):**
- Any person whose `living` flag is `true` or `unknown` is redacted: their name is replaced with "Living Person" (never with a surname, which says who they are related to), and the photos naming them are withheld (except a photo the owner placed by hand, below).
- A recording plays only under §19's rule: the owner said yes, and everyone heard on it or named by its source has died and is not restricted. Every other recording is withheld.
- A claim naming a living person is withheld when it is that person's own event, since its date and place are their birthday or wedding: the `child` on a birth or baptism, the `deceased` on a death or burial, a `spouse` on a marriage or divorce (§8.3), and on such a claim anyone named with no role. It is also withheld when it is a `relationship` claim, or when everyone it is about is living: the people under `subject`, `head` or `household_member`, or everyone it names when it names none of those.
- Any other claim naming a living person is kept, since it may be central to a deceased person's story: a baptism with a living godparent, a census of a household with a living child. Its kind, date and place are shown with the deceased people it is about. The living people are not named, linked, listed or labelled on it, and its own wording, which usually names everyone on the record, is not shown. It adds no one to a chart, the family tree, the calendar, or any list of the family.
- The source of a kept claim keeps its page and its citation. Its page may show the record's own words and images, which can print a living person's name, but never lists, links or labels that person. The rule that a living person's birth date is never in public output covers what the tools write (facts, lists, data, and the record's own date when it is the record of that person's birth or baptism, which then shows as a year, as do the dates of the other facts on it), not the record's own words or images. A record names everyone in its `people:`, its claims' `persons:` and `roles:`, its recordings' `speakers:` and the face tags on its pictures. A plain name in `people:`, `persons:` or `roles:` that two people go by, with no link to say which, names each of them. A transcript an AI read from the images and no one has checked (§16c) is shown like any other, and the file keeps its marker; AI-drafted prose in a profile, place, event or story is not shown (§16c). A source naming a living person and carrying no kept claim stays out, and its citation reads as withheld.
- `unknown` is treated as living. Stubs default to `unknown`.
- A `p-id` with no person record is withheld everywhere in this section as a living person is, but is never counted or drawn as Private. One that was set aside (§9) is judged by the record in its folder.
- A living person's birth date or birthday is never in public output, not even as a day and month with no year: not on a page or calendar, in the search file, in the family-tree data, or in any export. The owner's private list of living relatives' coming birthdays (`fha calendar --birthdays`, TOOLING §7b) prints only to his own terminal, and no public output reads it.
- In a shared site's family trees, a living or unknown adult is drawn as a card reading "Private" with nothing else on it, so the tree keeps its shape; a living person not known to be an adult is left out. The family-tree number and the relationship page's answer may be worked out through ties to people the page does not show; those people are never named.
- A chain of connections on a shared site takes a record step only between two people it shows, through a record it shows, and passes a living person only along a family tie it draws, as "a living relative".

**Public output, claims by review status.** A shared site states only `accepted` claims as facts. A version the owner reviewed and set aside (`disputed` or `superseded`) about a person is listed under its record in that person's sources, shown only when the reader asks for every record, with the day it was ruled on, so a relative can see it was already weighed; it never stands next to the facts, and every rule in this section applies to it as to any claim. One whose record the shared site withholds is left out. A `suggested` claim, reviewed or not, is never published.

**Public output, restricted material (mandatory):**
- Anything carrying `restricted` (a source, a claim, a person, a name, or an event record) is never included in any public output, except that a photo the owner placed by hand still shows where it was placed (below). A restricted source's claim contributions (dates, vitals) may appear only if an unrestricted co-source also establishes the same fact independently; a restricted claim, person, or name is withheld (a restricted name is rendered as the person's unrestricted display name). A claim naming a restricted person in any part is withheld whole, whatever else it names.
- A narrative (§17e) is published only when it says `share: true` and carries no `restricted`, and then under the prose rule of §21a: linked living and restricted people are anonymized, drafts and private fences dropped.
- A restricted place (§15) is never named as a claim's place. A claim at it shows the nearest place above it that is not restricted, or no place when there is none. Public output gives it no page, link, map pin, search entry or list of the people at it, and uses none of its coordinates. Words that spell no registered place's whole path, and a claim's own wording, are published as written, so a fact whose wording names the address shows it.
- DNA evidence always carries `restricted: true`. No DNA-derived conclusions appear in public output without an additional, independent non-DNA source establishing the same fact. A picture of DNA evidence the owner placed by hand on the shared site shows there, with a build warning, and nothing else of the record does (below).

**Public output, which photos the family site shows (mandatory):** a photo that is not evidence is a choice, and the owner makes it, so a snapshot of a cousin's wedding never goes out only because the grandmother is in it.
- A photo used as a source, and every document, is shown under the rules above. It needs no mark. A photo is a source's when it carries that source's `SOURCE:` keyword or is the file the source's `files:` lists (the same file on disk), never by file name alone, and what holds one version of a physical photo back holds every version. A photo keeps the keyword of a record that was set aside (§9). When a record that stays lists the photo too, that record and the people in the photo decide. When none does, the photo stays off. Taking a record out never puts a photo on the shared site that was not there before: a photo that the record set aside lists, or that carries its keyword, stays off when that record had no page there itself, for the sake of somebody it names or for any other reason, or when it names someone with no record in the archive. Whoever its `people:` lists are still taken to be in each photo that carries its keyword: someone living, unknown or restricted among them keeps the photo off, page or not, and a record that stays and lists the photo still names them. Nor does taking out somebody living, unknown or restricted: a photo or scan that they keep off (they are in it, it is `RELATED:` to them, a face in it has a name that can be theirs, or its record names them and has no page there) stays off once they are set aside, whoever else keeps it off too and even when it is marked for the site later. The folder's `MANIFEST.md` lists it, until the set-aside is undone or the owner takes its line out; then the records decide again. Moving somebody's file back by hand does not end the list, since the records that named them do not name them again by that.
- A photo put into a page's writing (`![[s-…]]`, or the picture's own file name) or chosen in `fha.yaml` or a record (`site: hero`, `profile_photo:`) is shown where it was put. Choosing it is the mark, and the next paragraph says what else choosing it decides.
- Any other photo is shown only when it is marked `PUBLISH: Family Site` (§20 rule 9), and only where it has a place: the page of a person in it (a bare `p-` keyword or a face tag), a "Connected to" group on the page of a person it is `RELATED:` to, the page of an event or place it is `RELATED:` to, or an album listed in `site: albums:`, which has a gallery of its own. A marked photo with none of these is not shown, and lint says so. Every photo the site picks itself has a page of its own and is in the gallery of each person, place, event and album it belongs to.
- An automatic portrait, a face cut from a photo when no `profile_photo:` is chosen, is cut only from a photo the site may show.
- A photo marked `RELATED:` to a living, unknown or restricted person is withheld wherever the site picks photos itself (strips, galleries, an automatic portrait, a source's own page, an event's or place's photos), as a photo showing them is: the keyword names them.
- `site: photos: all` in `fha.yaml` (§12) shows every photo that has a place, marked or not; every other rule in this section still applies.

**Photos the owner placed by hand (the owner's choice).** A photo the owner placed, by embedding it in a page's writing (`![[s-…]]` or the picture's own file name), as a person's `profile_photo:`, or as `site: hero`, shows there on the shared site even when it shows a living, unknown or restricted person, is marked `RELATED:` to one, or comes from a source the site withholds. Placing it is the decision, and a human's change is taken as meant (§2, principle 6). This covers a picture of a person who asked to be left out (`by-request`) and a picture of DNA evidence too; it covers no packet, GEDCOM or WikiTree export. The exception is the picture alone, in the place it was put, as the usual web copy with its hidden location and camera data removed: it opens no page, name, link, list or count for anyone or anything the rules above withhold, and the photo's caption on the page is the one the owner wrote. Every such photo gets a build warning that names the photo, where it was placed and why it would otherwise be held back, never the person, and lint warns too (W197), so the owner can take it out. Every photo the site picks itself keeps every rule above.

**Public output, the owner's own pages:** a page of §12.5 is in public output only when its entry says `sites: both`. One that is not leaves nothing there: no file, title, search entry, or link of the tools' making. A link the owner wrote to it in a shared story or the home page words stays as he wrote it, with a warning. The tools warn when a shared page has the name or ID of a person or record this section keeps private, or links a record page the shared site does not have, by the page and a count, never by the name. The warning is a help and no guarantee: a picture, a nickname or a first name alone is not noticed.

**Scope (what "public output" covers):**
- `fha site`: the static HTML snapshot (not its `--linked` local preview).
- Any other public-publication export path (GEDCOM, WikiTree, etc.) unless that path has an explicit `--include-living` / `--include-restricted` opt-in documented in its TOOLING entry.

**Private export (`fha packet`), its own rules, per TOOLING §8:**
- `fha packet` is a family/private export, not public output, and is not subject to the redaction rules above. A packet may include `living: false` people's full prose and cite other people who are still living, with a README caution rather than redaction.
- The packet *subject* is held to a stricter rule than the cited-other-people case: `living: true` and `living: unknown` subjects are refused before any output is written, with no opt-in.
- Anything `restricted` except a place (§15) is excluded by default (restricted sources named by ID only in the README); `--include-restricted` overrides, except the **no-override** types: `restricted: dna` stays excluded until `--include-dna` is also passed, and `restricted: by-request` is never included by any flag. A `restricted: by-request` *person* vanishes from packet content.

**Printed reports (`fha views family-sheet` and the other printed reports), their own rules, per TOOLING §7:**
- A printed report is made to hand to relatives, so it follows the public-output rules for evidence: only `accepted` claims; no `restricted` claim, person, name or source; no DNA source; no claim naming a living person. A source withheld only because it names a living person is cited by a shared placeholder, never by its title.
- A person whose `living` flag is `true` or `unknown` is never named: a living parent or spouse appears only as "Living Person", with none of their own facts, and a living child is counted ("and 2 living children"). A living person's own descendants are neither named nor counted. A `restricted` person is left out and not counted.
- A report about a living or unknown subject is refused, except the Ahnentafel report, which shows a living subject as "a living relative" and continues with the deceased ancestors (an Ahnentafel of one's own line is the common use); a `restricted` subject is refused without printing the name.
- Reports are written under `generated/views/` with the GENERATED marker and are swept by `fha views clean`. They carry a banner saying living relatives are counted, not named.

**Generated views and the site snapshot.** Both are derived from the index and the person files and are fully rebuildable, so deleting them loses nothing durable. A generated file is recognised only by its `GENERATED` header (TOOLING §1). How `fha site` reads its data and stays fresh is in TOOLING §12; how `fha views clean` decides what to delete is in TOOLING §7.

### 21a. Events in public output and packets

An event record (§15a) follows the **prose rule** (§18, with linked names redacted), not the **claim rule** above that withholds a claim naming a restricted person in any part. A living or restricted person among an event's `people:`, or linked in its story, never withholds the event: that person is left out of it and anonymized. Only `subjects:` decides whether the event is about someone who must stay private.

**Four invariants.**

1. **An event never widens what ships.** No claim, source, photo or name becomes public because it is on an event.
2. **Whole or fallback.** A withheld event leaves no trace in public output: no page, no line, no link, no count. Its member claims show as their own timeline lines under their own rules.
3. **One shared reader decides.** One reader decides whether an event is public and builds its public view, and every surface that shows an event calls it; no surface decides for itself.
4. **Of everything that leaves the archive, only `fha site` and `fha packet` read events.** GEDCOM, WikiTree and the printed reports ignore them.

**An event is withheld whole when:**

- it carries `restricted`, of any type;
- anyone in `subjects:` is living, unknown or restricted (a name there that does not resolve to a person counts as living);
- `subjects:` is blank or missing;
- `subjects:` is `none` on a kind that always has a subject (§15a);
- `subjects:` is `none` and the event names no deceased person;
- it has no accepted member claim and no member source that may be published;
- its file cannot be read.

**A public event shows:**

| Part | Rule |
|---|---|
| Title, kind, date, place | Shown as written. |
| People | Deceased people named and linked. Living, unknown and restricted people are left out, with no placeholder and no count. |
| Story | Shown, minus `AI-DRAFT` spans and private fences, failing closed as in §16c (a damaged marker withholds the story). A linked living or unknown person reads `[Living Person]`, and a linked restricted person, `by-request` included, reads `[Restricted Person]`, unnumbered. The brackets are part of the text, marking where a name was taken out of the prose. |
| Photos, sources, claims | Each by its own existing rule (§19, §21). A photo showing a living person stays withheld, except a photo the owner placed by hand in the event's story (§21). |

Only linked names are anonymized. A name typed as plain text is published as written, as in a biography (§18): the private fence (§16c) is the owner's tool for a sentence that names or describes a living person, and the linter warns, never blocks, when the full name of a living or restricted person on the event appears unlinked in its title or story, and when its story links a `restricted: by-request` person, so the owner can read the paragraph.

Every derived surface that can show an event goes through the shared reader: the event's own page, person timelines on the site, the search file, the what's-new page, the calendar panel, place pages and source pages. An event's page on a shared site is addressed by its ID alone, since its file name carries the title. No setting or flag loosens these rules for public output.

**Packets.** A packet carries the events that list its subject and follows the packet rules above, not the public ones: an event carrying `restricted` is left out unless `--include-restricted` is passed, with the no-override types of §21 as above: `restricted: dna` also needs `--include-dna`, and `restricted: by-request` is never included. A restricted person on a packed event is left off its people list and reads `[Restricted Person]` in its story unless `--include-restricted` is passed; a `restricted: by-request` person always is, as on the site.

### 21b. Purpose blocks and generated regions in publication

Two conventions sit *inside* an otherwise human-owned file rather than replacing it, and neither is publication content:

- **The purpose block** (§16a) is the first thing in the body of every document `fha` writes or scaffolds: a visible blockquote, distinct from the whole-file `GENERATED` header above and not consumed by `fha views clean`. `fha site` never reaches it: every prose section it publishes is read by a specific `## Heading` match that starts capturing strictly after that heading line, and the purpose block always sits before the first `##` heading, right after the H1. `fha packet` reaches the block structurally (a profile or source record is read as one string before it is copied), so it strips the block explicitly before any copy ships.
- **A GENERATED-BEGIN/END region** is a third generated-content convention, distinct from both the whole-file header and the purpose block. A profile has two: its `## Sources` section and its summary lines under the H1 (§16). A place page (§15) has four: `facts` under its H1, and the list in each of its `## Who was here`, `## Through the years` and `## Sources` sections. Paired `<!-- GENERATED-BEGIN name by cmd on date -->` / `<!-- GENERATED-END name -->` markers rewrite one named part of an otherwise human-owned file in place, never the whole file. `fha views clean` never touches it (there is no whole file to delete); the view command that owns it rewrites it in place instead (`fha views sources-index`, `fha views summary`, `fha views places`). `fha site` never reads it (TOOLING §12). `fha packet` drops both entirely from the profile copy it packs, and `fha wikitree` drops the summary, rather than including them verbatim; a packet carries no place page (§15). Each is read from the index with none of the export's own privacy filtering (the summary names every child, living or not; the sources list names sources by archive-relative path), so the copy ships without a substitute rather than with a stale or unfiltered one.

Neither convention changes what "generated" means for §5's disposability rule: both are fully rebuildable, and deleting either loses nothing durable.

---

# Part IV: Tooling requirements

This part states **what** every tool must do: the binding requirements. **How** each is built (schemas, algorithms, CLI design, libraries, error handling) is specified in **`TOOLING.md`**, which is part of this spec for governance purposes: changes to its design follow the same governance as this document.

Invariants for all tools: generated artifacts are disposable caches (the undo history of §5 is not one); tools report by default and modify only on explicit command; every tool is regenerable from the two documents; generated `.md` views written into the tree carry a `GENERATED - do not edit` header (a generated *region* inside an otherwise human-owned file, e.g. a profile's `## Sources`, §21b, carries the equivalent paired marker instead, since there is no whole file to header).

| Tool | Requirement (the *what*) |
|---|---|
| **Index builder** | Rebuild, from scratch on demand, a queryable SQLite index of all persons, sources, claims, places, event records (with the people, sources and claims each lists), files, citations, plus full-text search over transcripts, notes, event stories and the prose of place pages (never their generated regions). Never authoritative, never appended. |
| **Linter** | Walk the archive; verify every rule in this spec (IDs, filenames, schemas, references, statuses, dates, inventory/keyword agreement, summary-block drift); report vitals gaps and suggested-claim backlogs; spawn questions for contradictions on request; reconcile each sourced person-doc `relationships:` entry against its accepted `relationship` claim (pair, role, subtype) and check reciprocity, offering to add a missing mirror edge. For event records (§15a): the required fields, links that do not resolve, a claim listed on two events, a stored date or place that disagrees with the member claims, `subjects: none` on a kind that always has a subject, and the two privacy warnings of §21a. For place pages (§15): two pages for one place, a page whose place is not registered, an H1 unlike the place's name, `aliases:` out of step with the registry, and the link checks every record's prose gets. |
| **ID mint** | Generate spec-conformant IDs of every type (§10) with existence checking; batch capable. |
| **Stub minter** | Create person stubs in bulk from claims that reference unresolved people. |
| **Processing assistant** | Given a file or folder: mint s-id, mark identity (documents: rename, plus the keyword where the format holds metadata; photos: keyword only, never rename under Lightroom), scaffold the source record; folder mode triages candidates first. |
| **View generators** | Per-person timelines, one line per event record in place of its member claims (§16); each person's own inline `## Sources` region (a couple folder has no separate sources index: its two profiles already list their sources); refreshed folder bracket lists; the generated regions of each place page (§15); **relationship views** (ancestor / descendant / FAN trees for any person) all derived from accepted claims, never stored; **printed reports** (a family group sheet, and the other printed reports) for relatives, every fact cited, living relatives never named (§21). |
| **Relationship calculator** | For any two persons, derive the **blood relationship** (the cousin/removal/great-grandparent name, via the lowest common ancestors over genetic edges, saying *half* only when the record shows it and saying when an unrecorded parent leaves it open, and naming every separate route when two people are related more than one way), the **tie by marriage** when there is no blood tie (spouse, in-law, step, adoptive and the other recorded kinds of parent, "by marriage"; a step-parent worked out from a marriage is stated only when the dates show the marriage overlapped the child's life, and is hedged when they are missing), the **shortest social path** (a readable chain of role-named hops over all relationship edges), and, when no relationship edge joins them, the **shortest connection through records**: the same chain with a step allowed between two people named in one source (by an accepted claim or the source's `people:` list), leaving out a source that names more people than a set limit, and a family step preferred to a record step in a chain of equal length. All are worked out at query time, from accepted `relationship` claims (and, for the connection through records, the sources that name people), never stored. An adoptive, step or other non-genetic parent never makes a blood relationship, and an in-law or step word is never given for two people related by blood. Returns a structured result; the text form renders the sentence. |
| **GEDCOM exporter** | Derive a standard GEDCOM (relationships + vitals) for a person or the whole tree, at export time, from relationship/vital claims. For exchange with genealogy apps only: never the corpus, never re-imported as truth. |
| **GEDCOM importer** | File a *foreign* GEDCOM (an Ancestry download, another program's export) as ONE source record whose every assertion enters as a `suggested` claim with a line anchor, plus a person stub per individual (provisional vitals, safe `living:` defaults). Plan-then-apply with a one-shot re-run guard and full rollback; the archive's own export is refused (one-way bridge, no round-trip); duplicates are reported, never auto-merged. Writes only forms §8/§9/§14 already define; no schema additions. |
| **Person packet** | Gather everything about a person (profile, claims, sources, files, *and all photos of them*, found by bare `p-id` keywords + `face_tags:` resolution) into a zip of copies, clearly labeled as a derived export, honoring `living`/`restricted`; the event records that list the person, under the packet rules of §21a. |
| **Photo metadata index** | Scrape embedded metadata of the entire photo library into a fast, disposable search catalog (so finding photos never requires opening Lightroom); incremental rescan; powers the packet's photo gathering. **Variation-aware:** versions of one physical photo (fronts/backs/copies/negatives) are grouped as one logical photo, returned once; per-variant date tags are resolved to one best-confidence group date, and cross-variant date disagreements are surfaced as a report. |
| **Place geocoder** | Backfill `coords`, missing hierarchy levels (county, state, country) and `alt_names` in `places.yaml` from an offline gazetteer, never rewriting what is there, with human confirmation. |
| **Interview converter** | Migrate the prior transcript-mining output (T###/R###/Q### records) into conformant sources, `suggested` claims with anchors, stories, and questions. |
| **Static site generator** | Render the archive as a **self-contained static HTML snapshot**: its own web-optimized asset derivatives, only publication-eligible material (living/unknown redacted, restricted/DNA excluded; a photo the owner placed by hand shows where it was placed, with a warning, §21), built from accepted `relationship` claims, its social and adoptive edges drawn distinctly from the genetic line (§12.2). The home page carries a **marriage-aware ancestor pedigree** (a server-rendered, self-contained SVG, no script required) centered on a configured person and reaching back a configurable number of generations, with that person's own spouse(s)/children/siblings alongside it and a redaction-safe fallback for a living seed; each curated person's page carries, for a direct-line ancestor, their Ahnentafel number counted from the person the home page is centred on, worked out at build time from ties the page may show; how a person is related to that person is shown only on the relationship page, when a reader asks for it; the family in sentences; and one family tree of boxes (ancestors, the person's marriages with their children, and grandchildren), drawn with no script, every box under the shared-site rules of §21. Each public event record gets a page with its story, people, sources and photos, and every page, list and data file that shows an event takes it from the one shared reader of §21a. Each place that is not restricted (§15) gets a page: its names over time, its registry `notes:`, its map, who was there with their tie and years, what happened there in date order, the sources and photos that name it, and, for a place with a page, its `## Description`, `## Biography` and `## Stories` (read by heading match, private fences and AI drafts dropped, a linked living or restricted person anonymized as in an event's story, §21a); `## Research Notes` stays in the archive. The structured parts come from the index, never from the page's generated regions. A restricted place gets no page, link, pin or search entry, and every surface takes that decision from the one shared reader of §15. No server, no accounts, no dependency on the archive once generated; works from a USB stick; embeds in packets. One sanctioned exception to the no-external-dependency rule: a place page with coordinates embeds an OpenStreetMap view (plain iframe, no library) that degrades to an empty frame offline while the ordinary map link beside it always works; the snapshot never *depends* on it. Visual design is built live, not specified here; the JSON data contract is. |
| **WikiTree exporter** | Render a curated profile to WikiTree markup; `[[s-…]]` links → `<ref>` citations. |
| **Doctor** | One health command: root + `fha.yaml` + mapped roots reachable; exiftool/Python present; index & photoindex freshness; lint summary; inbox aging; restricted/living/unknown counts; agent-instruction drift (stale command or skill names in AGENTS/skills). |
| **Formatter** | Conservative normalization as a lint feature (`--format-check/--format-write`): key order, ID casing (lowercase, §10), blank lines, record section order, `value` first in each claim, final newline; never rewrites prose. |
| **Web capture** | Turn an open record page into an inbox source stub: scrape citation info from the HTML, accept a dropped/fetched asset (or store the page itself as an HTML asset when the page *is* the record), write a research-log entry, and stage for the processing pipeline. Site recipes for common sources; generic scrape as default. Sits on the open page, no credentialed scraping. A sibling mode, `--path`, registers a file that must never move (no page, no asset copy, a pointer stub only). Full design: TOOLING_INGESTION.md. |
| **Deterministic write-backs** | Human-directed, surgical edits to a record's own fields, the review/minting gesture behind every "confirm" click: move a claim's `status:`/correct its fields, or mint a brand-new claim onto a source (`fha claim`); set a person's `living:` flag, mint a new person stub, jot an unsourced relationship belief, write a provisional vitals estimate, or edit/append a curated profile's prose section, or rewrite one existing note entry named by its exact text (`fha person`); append a note to (or rewrite one note on) a source's own `## Notes`, correct its date, type, citation, repository, people or web links (a new type moves the record and its own documents-root files to that type's folders, §12.1; photos never move), or merge two records of one piece of evidence into one (§9: a merge moves the files, claims and notes it names and refuses before any write when the two records' accepted claims are about different people) (`fha source`); set a registry place's coordinates/alt-names/dated history or append a dated place research note (`fha places set`/`note`); write a new event record, add or remove its members, or edit its story (`fha event`, `fha confirm event`). Every edit is bounded to the field/section named, previewed before writing, and never moves a claim to `accepted` except by direct human instruction (§6). Full design: TOOLING.md §3b/§3c/§3d/§3e/§10. |
| **Undo** | Take back the last change that a command or a workbench action made, or an earlier one by its number, and make the change again that was just taken back; previewed first, and done on the human's yes. Every file goes back byte for byte, or none does. Refused, naming the file or record, when a file was changed since (by hand, by another program, or by newer commands, which are then all named, to be taken back first) and when another record names what the change made. What a command writes is seen as it writes it, so a command added later is covered without doing anything for it, and a test holds every command that writes to it. A command that was killed can be taken back too; one that does many separate things in a row is then taken back to the last one it finished. A photo that was half written when the command was cut off goes back whole, from the copy kept until that writing is done, and so does one that was finished just after that, of which a copy stays, because somebody may have added to it. When no whole one is left, or somebody may have changed the photo later, it is left alone, with the way to settle it. A file that may be the only whole copy of a photo is never deleted. Not covered: what is made again from the records (the index, the site, reports, exports), backups, `fha install`, `fha update-tools`, and `fha capture --ingest`, which moves files in from the downloads folder. Full design: TOOLING.md §3h. |
| **Research workbench** | A human-started, local, browser-based way to run the same headless tool engines every terminal command drives (§5). It adds no capability. Every action previews before it writes and is gated by the same human decision §6 requires; nothing it does is undocumented (every action names its equivalent command). Not a daemon, no accounts, no network beyond the machine it runs on; disposable by construction (§5). Full design: TOOLING_INTERFACE.md §1b. |
| **Citation assistant** *(proposed)* | Suggest missing `[[s-…]]` citations by matching uncited prose against accepted claims. |

---

# Appendix A: Optional extensions

Every field here is valid and fully defined, and most archives never use any of them. (There is no A.1: section numbers here never change, so a reference to one stays right.) A record without them is complete; a reader can skip this appendix until a record carries one. Each extension keeps the meaning it would have in the core.

### A.2 Confirmed absences (negative facts)

Some of the most important genealogical findings are *absences*: a person who never married, had no children, or (for someone still living) has no death record. "We researched and it did not happen" is a real, citable conclusion, represented two ways:

- **Negative-fact claim** (the researched case): a normal claim of the relevant `type` with **`negated: true`** and `evidence: negative`, e.g. `type: marriage, negated: true, value: "no marriage found", confidence: medium` citing the searches that justify it, with what they covered (§17c). It sits in the source's claims list like any claim and is fully sourced, typically by a proof-argument source (§14) assembling the negative searches.
- **Person-level convenience flags** (the common, low-ceremony case): optional booleans on the person record (`no_known_marriages: true`, `no_known_children: true`) for quickly recording a settled judgment without authoring a claim. They are *assertions of current knowledge*, not sourced facts; tooling treats them as "stop flagging this person's missing marriage/children in vitals gaps," and a later contradicting claim supersedes them.

```yaml
  negated: true                  # on a claim: confirmed ABSENCE; pairs with evidence: negative
no_known_marriages: false        # on a person: confirmed-absence convenience flag
no_known_children: false         # on a person: confirmed-absence convenience flag
```

A negated claim asserts an absence, so it **never derives a relationship edge, and never ends one**: a negated `marriage` must not put a couple in the tree, and a negated `relationship` or `birth` claim must not put a parent there, since reading either as a bond would record the opposite of what the research concluded. It is an accepted, sourced finding for every other purpose (it satisfies completeness, it is searchable, it is cited like any claim); it simply is not evidence *for* the thing it denies. Every derivation in the toolchain reads accepted, **non-negated** claims for this reason, and so must every check written against those derivations: a linter that reads a negated claim as an edge asks the human to record the bond the research ruled out.

This keeps completeness honest: a person isn't "missing" a marriage once research has confirmed there wasn't one. **Living persons** (`living: true|unknown`) are likewise never flagged for a missing death: the vitals-completeness check (§8.2) treats death as inapplicable while living.

### A.3 Evidence analysis (Mills)

The full analytical vocabulary of the field (Mills, *Evidence Explained*) is available as optional fields, never required of a human: `source_class` on sources (original | derivative | authored), and `information` (primary | secondary | undetermined, judged per informant per assertion) and `evidence` (direct | indirect | negative, relative to the question) on claims. **AI-assisted research populates these by default**; the linter's informational pass pings accepted claims missing them so cleanup sessions can backfill.

```yaml
source_class: original           # on a source: original | derivative | authored (proofs: authored)
  information: primary           # on a claim: primary | secondary | undetermined
  evidence: direct               # on a claim: direct | indirect | negative
```

### A.4 Claim back-pointer: `hypothesis`

```yaml
  hypothesis: h-xxxxxxxxxx       # the working answer this claim settled (§7, §17a)
```

### A.5 Organizations: `value_org`

```yaml
  value_org: "Cherokee Nation"   # the organization a member-of/employer relationship names,
                                 #   as a string (no record type) - lets views group "everyone in Co. K"
```

The organization stays a value (§7); `value_org` only groups claims that name the same one.

### A.6 Source publication and custody

```yaml
rights:                          # optional publication metadata
  holder: family collection      #   who owns/holds copyright
  publication_ok: false          #   false keeps the source out of the site and every export
  recording_ok: true             #   the owner agrees the source's recordings may play in public output (§19)
physical_location:               # optional: where the PHYSICAL original lives (changes over time)
  holder: Sam Rivera
  as_of: 2025-05
original:                        # optional: this source is an index entry, abstract or transcription;
  repository: Breton County clerk  #   where the original record is held (required when present)
  locator: "death register vol. 3, p. 12"   # optional: certificate, film, volume and page
  cost: "$10 by letter"          #   optional: what it costs to get, as known
  obtained: s-7k2m9q4w1e         #   optional: the source the original was filed as, once in hand
copy_of: s-4n8r2t6w0y            # optional: another copy of the same record, filed as its own source
```

- **`rights`:** `publication_ok: false` means the source may not be shared: `fha site` and every export leave it out, exactly as they leave out a `restricted` source, and its claims' contributions follow the same rule (§21). Absent or `true`, the source is shared under the ordinary rules.
- **`recording_ok`:** `true` says the owner has listened to the source's recordings and that `speakers:` names everyone heard on them, background voices included. It lets them play in public output, under §19's rule. Absent or anything else, they stay in the archive. A tool never sets it on its own.
- **`physical_location`:** who holds the physical original, and since when. It matters for anything that was scanned: the scan is a copy, and the original may be the evidence a future researcher needs. `fha process` asks for it when it processes a scan and records the answer; leaving it blank is fine.
- **`original`:** the source in hand is an index entry, an abstract or a transcription, and the record it was made from is held elsewhere. `repository` names where, as the owner would send for it; `locator` and `cost` help him order it. A bare string (`original: Breton County clerk`) is the repository. Until `obtained` names the source the original was filed as (or says in words that it arrived), the source counts as a record still to get (§17d). The field is kept once the original arrives, as the record of where it came from. It is private like the list: what leaves the archive leaves it out.
- **`copy_of`:** the same record exists as two or more items, each filed as its own source because each is held and cited on its own (a county clerk's and a state copy of one certificate, two prints of one register entry). One source names the other (one s-id or a list); the link is read both ways, and sources joined through links are one group. A merged-away id is read as the source it was merged into (§9). The group is one piece of evidence (§8.5): agreement between copies counts once, and a page counting records counts the group once. Each source's page names the other copies.

### A.7 Person: `gender`, `external_ids`, `external_reviewed` and `external_duplicates`

A person may carry `gender:` beside `sex:` (§9): identity, free text with suggested values; omit unless there is something to record. Its one use is pronouns in drafted prose: a biography takes them from `gender` when present, else from `sex`, and leaves them neutral when neither says.

External profile IDs are fields on the person: the person's own page on that site. The keys the tools know are `wikitree` (the profile name, `Hartley-6084`), `familysearch` (the tree person id, `KWCD-4PQ`), `findagrave` (the memorial number, `"900000001"`) and `ancestry` (below); any other key is kept as written. Two ids that differ only in capitals are the same page. Web capture writes the id it already knows from the page it captured, and on a merge they fold into the survivor (§9): two different values under one key are two pages, and both are kept (`external_duplicates`, below). The family site links the person's page on each of the four known sites whose value has the form given here, under the person's key facts.

An Ancestry person lives inside one family tree, and its page can only be opened with both numbers, so the value is `"<tree>/<person>"`, which is what capture writes. A person number alone is also valid. Its tree is, in order: the tree in an Ancestry address for that person number that a source record holds (the page it was captured from, in its `external_links:` or notes; for the shared site, only a record it may publish, outside private fences and its claims), else the tree `site: ancestry_tree:` names (§12.4); with neither it makes no link. A person from any other tree is written with its tree number. The two forms of the same person number are the same profile (Ancestry numbers a person once across all its trees), so a merge keeps the one that names the tree.

`external_reviewed:` holds, under the same site keys, the day someone last looked at the person's page on that site, as a whole day (`YYYY-MM-DD`), so the next pass skips a page just read and returns to one that has had time to gain records and hints. A site may have a day and no id in `external_ids`: someone looked and found no page. Such a day is never a look at a page: once a page is on record, whether an id is added later or comes from the other record in a merge, that day is dropped, and the page has its own day or none. Otherwise the newest look is the only one kept, so a tool never replaces a day with an older one, and on a merge a page both records have keeps the newer day.

`external_duplicates:` holds the person's other pages on a site, when there is more than one: someone made two WikiTree profiles for one ancestor. `external_ids` keeps the main page, the one links and exports use, and `external_reviewed` is that page's day. Each other page is listed here under its site with its `id` and, optionally, its own `reviewed` day, because each page has its own records and hints and a look at one says nothing about the other. Anything else written in an entry, such as a `note:` or a `# comment` beside it, is about that page alone: a tool never moves it to another page and never drops it without saying so. On a merge of two records with different pages, the survivor's page stays the main one and the other comes here with its own day. A page is never listed twice, and never as both main and extra. A page here belongs to this person as fully as the main one, so no other person may hold it. More than one page is usually a mistake on the public site, to be merged there; Ancestry is the exception, since each family tree there keeps its own page for the same ancestor. Two pages in one tree are still a mistake, and a person number with no tree counts as in the tree `site: ancestry_tree:` names.

Both fields are research notes, not evidence: no claim backs them, and they never leave the archive. The family site, packets and every export leave them out.

```yaml
gender: man                      # optional; identity, free text with suggested values
external_ids:                    # optional
  wikitree: Hartley-6084
  familysearch: KWCD-4PQ
  findagrave: "900000001"
  ancestry: "382013742308/192837465"   # tree/person; a person number alone also works (§12.4)
external_reviewed:               # optional; the day each site was last looked at
  wikitree: 2026-11-03
  geni: 2026-12-21               # no id above: looked, found no page
external_duplicates:             # optional; other pages for the same person on a site
  wikitree:
    - {id: Hartley-7001, reviewed: 2026-12-01}
```

### A.8 DNA test fields

A DNA source (§14) describes the test with these fields: `tested_person:` (p-id), `provider:` (AncestryDNA, FamilyTreeDNA, …), `test_type:` (`autosomal` | `y-dna` | `mtdna`), optional kit notes. The core rule stands whether or not these are present: a DNA source is always restricted.

### A.9 Places: `history` and `within`

A dated `history:` carries a place's past names and jurisdictions, so a claim's date lets tools render the period-correct one (§15):

```yaml
  history:                           # optional, dated jurisdiction/name changes
    - {period: "1855/1861", hierarchy: "Fairview, Breton Co., Kansas Territory, USA"}
```

**Containment: physical links, political strings.** A micro-place (house, address, cemetery, church, building) may carry one optional `within: l-xxxx` link to the settlement physically containing it, which is stable because physical containment does not change. Settlement→county→state is **never** linked: that is *jurisdiction*, which drifts, and it lives only in the dated `history:` strings. Tooling recurses `within` so "claims in Fairview" includes its houses and cemeteries; coords serve proximity even without links.

```yaml
- id: l-9e2210ab44
  name: Hartley family home, 214 N 5th St
  within: l-baba9801fa               # physically inside Fairview; one hop
  coords: [39.5644, -95.1209]
```

### A.10 Recordings: who is heard, and quotes

A source holding a recording may say who speaks on it, and keep short quotes from them:

```yaml
speakers: [p-de957bcda1, p-cd795c61e0]   # bare IDs of the people heard on the recordings
quotes:                                  # optional
  - {speaker: p-de957bcda1, text: "We never locked the door, not once.", anchor: "00:14:32"}
```

`speakers:` holds bare IDs, as `roles:` does (§8.7): everyone heard, interviewer included, and nobody who is only talked about (they belong on `people:`). Only a speaker the human has confirmed is written to it. A speaker ID that does not resolve to a readable person record counts as living. A merged-away ID is read as the person it was merged into (§9); a merged-away record marked `living: true` or restricted still holds the recording back.

A quote is the speaker's own words exactly as the transcript gives them, at most forty words, with the `anchor` where they are said (§8.4). A quote that names or describes a living, unknown or restricted person is not written; tools do not read a quote's words, so this is for whoever drafts it and the owner to check. Public output shows a quote only when its speaker is on `speakers:`, is `living: false` and not restricted, and the source may be shared; otherwise the quote is withheld whole, never shown under "Living Person". Unlike the recording, a quote does not need `recording_ok`.
