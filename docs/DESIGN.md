# Design guide

The visual language for everything the archive renders as HTML: the generated site (person, source, place, event, index and discoveries pages), the family tree, and exported reports and packets. This document explains *what the language is* and *why*, so any change can be checked against it.

The canonical implementation is `design/styles.css`. This document describes it; the stylesheet is the source of truth. A live specimen of every rule is `design/design-system.html`; open it in a browser to see the guide rendered.

Where those two files sit depends on which copy you're in. In the project repo they're at `design/` off the root. In an **installed archive** the design package is vendored with the rest of the machinery, so they're at `.fha/design/styles.css` and `.fha/design/design-system.html`. (Your own overrides go in `.fha/design/custom.css`, which no update touches; see Customizing below.)

---

## The reference

**One person's family history, laid out like a good personal website.** The models are two hand-made family history sites. Both lay a white page over a photograph and put a centred italic serif title over a row of serif links. Headings are bookish, facts are plain with small line icons beside them, and scans are shown large with captions. Biography sites add two habits: family written as sentences, and a short summary panel beside the text.

The test for any new element is whether a careful person building their own family's website would do it. App vocabulary fails that test: stamps, filled badges, drop shadows, monospace labels, dashboards. Relatives should read the page as a family's history, not as a database. The one place the site looks like a tool is where it is one: anything that changes what a list shows is a real control (a pill with a pressed state, a drop-down, a picker, a joined switch), so a reader can see it is something to press and which choice is on. A link to another page stays a link.

Colour is black, white and one red.

The site's principles, which every page follows:

1. Conclusions sit on the surface and the evidence sits one click underneath.
2. A page opens with the few facts that matter; the full list comes further down or on its own page.
3. A page with only facts looks finished. A section with nothing in it is left out, never shown empty.
4. Dense, with no padding for its own sake.
5. Every name, place and record is a link.
6. Every page stands alone as a reference and prints cleanly.

---

## Where it lives, and how pages use it

```
design/
  styles.css          the whole system, the source of truth
  custom.css          local overrides (linked last; wins)
  fonts/              self-hosted woff2 (Playfair Display + Lato, latin + latin-ext)
  fonts/licenses/     the SIL Open Font License for each face, and which file is which
  placeholders/       the pictures shown for a person with no photo (five designs,
                      each for a man, a woman and a sex not recorded)
  design-system.html  the rendered specimen / reference
  view.css            the inline stylesheet for single-file views (system fonts)
  symbols/            the drawn symbols: one per kind of page, one tag per kind of
                      record, twelve life-event marks, and five rules and a
                      curtain (unused for now)
tools/templates/
  _icons.html         the site's icons, one Jinja macro
  _page.html          the parts record pages share: Key facts, menu, photo
                      strip, Sources list, citation line
  _person_records.html  a person page's Records list, its "What this record
                      says" panel, and the record pictures on its timeline
  _parts.html         the shared parts every page builds lists and controls
                      from: breadcrumb, filter bar, joined switch, icon button,
                      picture card, record row, person row (see Shared parts)
```

Generated pages link the stylesheet, then the override:

```html
<link rel="stylesheet" href="{root}/assets/styles.css">
<link rel="stylesheet" href="{root}/assets/custom.css">
```

`custom.css` comes last on purpose: a CSS-literate user restyles the whole archive from that one file without touching templates or code. Because pages link one shared stylesheet, there is a single place to change anything.

The built site's `assets/styles.css` is `design/styles.css` without its `/* … */` notes (`_css_without_comments` in `site.py`; quoted strings and `url(…)` are copied as written), headed by one line saying where the notes are. The notes are about a quarter of the file, and a relative on a slow line waits for the whole stylesheet before a page shows. The workbench copy keeps them, and `custom.css` is copied as written.

Portable single-file exports (a family sheet, a gallery, a research packet meant to be emailed) inline `design/view.css`, a small subset with the same colour tokens and system fonts, so they embed no fonts and make no requests.

Everything works offline from `file://`: self-hosted fonts, no CDN, no build step, no JavaScript framework.

A page's words come before its charts. The big chart and map scripts (the family tree's drawing, D3, the world outline, the swarm and map drawings) are listed as `<script type="fha/lazy" data-src="…" data-near="…">`, which a browser neither fetches nor runs; `vendor/fha-site.js` loads them, in the order listed, when a section named in `data-near` comes within a screen of view or once the page has finished loading and is idle, so a chart is drawn before the reader reaches it or prints. Printing starts them too, but a browser takes its picture of the page at once, so a page printed with the browser's own Print before they arrive prints the lists; the person page's "Print this page" button waits for them, saying "Getting the map and charts ready to print…". Without script the page shows its lists, as before.

A long word never pushes a page sideways on a phone: the sheet and headings use `overflow-wrap: break-word`, so only a word longer than its whole line breaks ("Chastina" stays whole), and index lines and leader rows let a long title or surname wrap inside the screen.

---

## Tokens

All visual decisions are CSS custom properties in the `:root` block at the top of `styles.css`. Override them in `custom.css`; don't edit the stylesheet. The values below are the current defaults, and `styles.css` is authoritative if they drift.

### Colour

| Token | Light | Dark | Role |
|---|---|---|---|
| `--page` | `#f2f1ee` | `#101010` | behind the sheet |
| `--paper` | `#ffffff` | `#1a1a1a` | the sheet |
| `--ink` | `#111111` | `#eeeeee` | text, thick rules |
| `--ink-soft` | `#3d4044` | `#c8c8c8` | secondary text |
| `--muted` | `#62666b` | `#a6a6a6` | captions, labels |
| `--rule` | `#dcdcda` | `#343434` | row dividers |
| `--rule-strong` | `#b8b8b4` | `#5a5a58` | outlines, chart connectors |
| `--surface` | `#f6f5f2` | `#232323` | panels: open questions, claims; tree boxes |
| `--surface-sunken` | `#dcd9d3` | `#343230` | where a photo or scan is missing |
| `--accent` / `--link` | `#b3261e` | `#ff8f85` | links, map pins, conflict marks |
| `--tree-blue` | `#e3ecf6` | `#22303f` | chart boxes on the father's side |
| `--tree-lilac` | `#eee5f4` | `#33283d` | chart boxes on the mother's side |
| `--status-accepted-fg` | `#2e7d4f` | `#86c7a3` | agreeing and accepted claims |

**The red is the only accent.** It carries links, map pins and conflict marks. Don't add a second.

**Chart categories.** `--branch-1..7` (drawn from `--clay --sage --ochre --navy --rose --crimson --warm-grey`) colour the ancestor fan's grandparent lines. They are not a general palette and appear nowhere else.

**Shared-records groups.** `--swarm-immediate`, `--swarm-close`, `--swarm-family` and `--swarm-other` fill the bubbles of the person page's "Who shares records" chart by group. On a light page they point at `--accent`, `--ochre`, `--sage` and `--navy`, so a retint of those carries through; dark mode gives them lighter values of their own (`#e0695f`, `#d1ad62`, `#93a37c`, `#8b9bb6`), because the dark named colours are too dark against the dark sheet. The chart always has a key and the relationship in words beside the colour.

**Status inks** (`--status-accepted-fg`, `--status-review-fg`, `--status-suggested-fg`, `--status-rejected-fg`) colour status words. A status is always a word as well as a colour, never a filled pill.

### Type

| Use | Face | Weight and size | Token |
|---|---|---|---|
| Site title | Playfair Display italic | 400, 32 to 50px | `--font-display` |
| Page title (`h1`) | Playfair Display | 900, 34 to 48px | `--font-display`, `--text-3xl` |
| Section heading (`h2`) | Playfair Display | 700, 34px | `--font-serif`, `--text-2xl` |
| Chapter heading (`h3`), chart titles | Playfair Display | 700, 26px | `--font-serif`, `--text-xl` |
| Narrative (biography, stories, notes, home intro) | Playfair Display | 400, 19px, leading 1.75 | `--font-serif`, `--text-lg` |
| Facts, lists, tables, body | Lato | 400, 17px | `--font-sans`, `--text-base` |
| Small heading over a rule (`h4`, "Parents") | Lato | 700, 17px | `--font-sans` |
| Captions, page type, notes | Lato italic | 13 to 15px | `--text-xs`, `--text-sm` |

The size scale is 13, 15, 17, 19, 26, 34, and 34 to 48 for the page title (`--text-xs` to `--text-3xl`).

### Spacing, shape and layout

- Spacing: `--space-1 … --space-8` on a 4px base (4, 8, 12, 16, 24, 32, 56, 72px). `--space-7`, 56px, is the gap between sections.
- `--radius-md` (6px) rounds image cards and tree boxes, and nothing else. `--radius-sm` (2px) is for inputs and code.
- `--rule-heavy` is the 3px ink rule a small heading sits on.
- `--content-max` (1180px) is the sheet. `--measure` (68ch) holds facts and lists; `--measure-prose` (780px) holds narrative; `--figure-max` (640px) holds a centred figure.
- `--sheet-pad-top` (32px) and `--sheet-pad-x` (`clamp(1rem, 5vw, 4rem)`) are the sheet's padding above its first line and at its sides; the home page's banner photo reaches out through them to the sheet's edges.
- `--shadow-photo` is `none`. Nothing floats.

---

## Layout

- **Masthead** (`.site-header`): white, centred. The archive's name in Playfair Display italic (left out on the home page when its h1 is the archive's name, so the page says it once), then a centred row of serif menu links on a hairline (`.site-nav`): at most seven, Home, People, Places, Sources, Photos, Charts and Stories & events, the page she is on in bold with an underline (`aria-current`). Every other page is reached from one of them, the home page or the footer. The search box sits at the top right, its right edge on the sheet's (`.site-search`), its text at least 16px so a phone does not zoom in on it. The first thing on every page is "Skip to the page" (`.skip-link`), a link to the sheet (`main#main`) that shows only while it has keyboard focus and never prints. Every page's tab title is the page's name, a spaced hyphen, then the archive's name ("Family map - The Hartley Family Archive"); the home page's is the archive's name alone. The tab's picture (`<link rel="icon">`) is the home page's framed charm, `page-home.svg`.
- **Banner** (`.home-hero`, a `<figure>` at the top of the home page's `<article>`): the home page's photograph from `site.hero`, the top of the white sheet itself. It reaches out through the sheet's padding (negative margins of `--sheet-pad-top` and `--sheet-pad-x`) so it is exactly the sheet's width, edge to edge, with no band behind it and nothing overlapping it; the grey page runs unbroken from the menu down to the sheet. Its height comes from the photo's shape at that width, at most `min(30vh, 20rem)` and at least 9rem, with `object-fit: cover` cutting it around `site.hero.focus` (a CSS position such as `center 30%`, written as the image's `object-position`; anything else is left out with a warning). An upright photo (taller than wide, `.home-hero.is-upright`) would be cut to a thin strip across a wide screen, so from 40rem up it shows whole at a set height, `min(30vh, 20rem)`, centred on the sheet, so nothing moves when it arrives, and the build says a photo wider than tall fills the top. Other pages have none. With no photograph set the sheet starts with the welcome. The banner carries no words; the family line, title and tagline sit on the sheet. The picture is decoration and never holds up the words: it loads after the page is laid out (`loading="lazy"`, `fetchpriority="low"`), and a screen up to 600px wide, every phone whatever its density, takes the phone copy through a `<picture>` `<source media>` while a wider screen keeps the usual 1200px one. The phone copy is at least 800px wide and 432px tall (the 9rem least height at three times the pixels); a long thin, upright or small photo has no phone copy and every screen takes its one copy. The space shows `--surface-sunken` until the picture arrives, and the banner is left off paper.
- **Sheet** (`main`): one white sheet, up to 1180px, on the grey `--page`, 24px below the menu on every page.
- **Sections** are 56px apart. No rule separates them; the large serif heading does.
- **A small heading sits on a 3px black rule**, and the rows under it are divided by light rules. Key facts, the family groups, tables, search results and research notes all use it.
- **Figures** are centred, up to 640px wide, with an italic caption beneath (`figure.embed`).
- **Footer** (`.site-footer`, `.footer-row`, `.footer-line`, `.footer-item`): muted small text on the grey page, under the sheet, in up to three centred lines (`.footer-line`), not capped at the reading measure: on a screen 48rem wide or more each line stays whole and its items are joined by a middle dot (`::after` on every item but the line's last), so no line starts or ends with one; narrower, the items wrap whole with space between them and no dots at all. The lines are: on the home page the counts ("42 people · 2 places · 13 records · 6 photos", each linking its list); then Discoveries (always), What's new, Questions and "Where the records differ" when their pages have something on them, "How to read the dates" (`.date-notation-link`, linking `dates.html`, where the full explanation of `~`, `?`, `X`, `/` and `[..1920]` sits under its own heading); then the line saying what this copy leaves out (`.footer-note`). The counts are on the home page only, so a quick build never leaves an old count on a page it did not rebuild; no build date is printed, so two builds stay identical.

---

## Component conventions

- **Key facts** (`dl.summary`, `dl.meta`): a label and its value per row, the label muted with a small icon before it, rows on light rules, the block under the thick rule. On a phone each label sits over its value.
- **Family tree** (`.family-tree`, `.ptree-tools`, `.ptree-body`, `.ptree-key`, and the chart classes of `.family-chart`): the Family section of a person page, drawn by the Charts page's renderer in the same style as the charts. Boxes have 6px corners and a grey outline, pale blue (`--tree-blue`) for a man and lilac (`--tree-lilac`) for a woman, the person's own box with a 2px ink outline. Up to three views (Ancestors, Hourglass, Descendants) are switched by the joined text switch (`.text-switch`); the chosen one is pressed. A marriage is two thin ink lines 3px apart (`.chart-marriage`) with "m. 1871" in small muted type above, and a child's line drops from its middle, below both lines. The parents sit joined by the double line, centred over the person, with one stem down. A marriage with a family group page carries a small sheet of paper in a ring on its line (`.chart-sheet-link`). Wider than the screen, the tree scrolls sideways in its own box. A stepchild and a husband's or wife's other family are dashed (boxes and lines, `.chart-step`, `.chart-marriage-step`), a parent not yet recorded a dashed "Not recorded", and a living relative a muted "Private". A "Step-family" toggle (`.toggle`) hides everything step. Under it, "Explore other charts →" in small type (`.ptree-charts`). Until the drawing arrives the section holds the family as a short plain list in small muted type (`.ptree-plain`) at the top of room kept for the drawing, the switch and key waiting unseen below it, so nothing below moves when it appears; its "Family group sheet" links (`.ptree-sheet`) are left off paper.
- **Who shares records** (`.swarm`, `.swarm-node`, `.swarm-hub`, `.swarm-key`, `vendor/fha-swarm.js`): under the family tree, a bubble for each person named in the same records or photographs as the person, grouped as immediate family (parents, grandparents, husband or wife, brothers and sisters, children and grandchildren, adoptive, foster and step ones included), close family, other family and other connections, the person themselves an ink circle in the middle with their name in the paper colour, and dashed `--rule-strong` rings by group. A bubble's size says how much they share and its fill says the group, from four tokens: `--swarm-immediate` (`--accent`), `--swarm-close` (`--ochre`), `--swarm-family` (`--sage`) and `--swarm-other` (`--navy`), lighter on a dark screen. Colour is never the only cue: the key names the groups, and hover or focus gives the relationship in words in a small box with a hairline border (`.swarm-tip`). A bubble with no page is faded; a big one carries the first name in small text with a paper halo. On a wide screen the chart sits at the left with the description, key and size note beside it (`.swarm-body`, `.swarm-side`); on a phone the words come first, then the chart. Without script the same people are a plain list (`.swarm-list`).
- **Family group page** (`.family-group`, `families/*.html`): "Family group" in muted italic over the couple's names, Key facts for the marriage and the number of children, the husband and wife side by side (`.family-couple`, one column on a phone) each with their own Key facts, then the children as a ledger table (`table.family-children`). A living child is "Private" in muted small capitals. The citation line is a muted note at the foot. It prints as a family group sheet with the couple still side by side.
- **Life at a glance** (`.life-tl`, `ul.tl`, `.tl-place`): one short line per dated happening on a thin rail, the date in bold at the left and the words after it, verb first; a family line is italic and lighter. Where the person lived runs down the left edge: a box per stay at a home round the lines of that stay (a stay is opened by a residence, census, birth or death record, or by a run of records at one place over two or more years, judged run by run, and every record in the run belongs to it; a one-year job or an event in another town during a stay sits inside it, saying its own town; a line at another home, or outside every stay, sits between boxes; a home with no line of its own is a plain line, "1850 Living in Easton", never an empty box), the name and years written sideways, a span in the ink rule and a single record in a hairline, so the two differ without colour. On paper each place prints as a plain bold line over the lines of its years, so a long timeline runs on to the next sheet, and lines outside every stay open with a short rule and a gap, so they never read as lines of the place above. On the shared site lines several records give that look the same on the page (every visible part but the record numbers: date, words, place, age, flags, links) and are about the same people in the same roles are one line with each record's number once ("1, 2"). How a sentence writes the name it opens with does not count, when the name is one of the line's own people as their record gives it: "Thomas Hartley born about 1840 in New York" and "Thomas E. Hartley born about 1840 in New York" are one line. The line keeps the wording of the first record that writes the page's person as the page title does, and otherwise the first record's wording. Lines a reader could tell apart, by a cause of death, a parent, a church or cemetery, stay separate, and so do two deaths one man reported, so a disagreement always shows.
- **Record page head** (`.crumbs`, `.page-kind`, `.record-summary`, `.record-top`, `.record-rail`): a place or an event page opens like a person page. The breadcrumb ("Home › USA › Kansas", see Shared parts), the page type in muted italic, the name, the summary in the serif at 19px, then Key facts with the map beside them on a wide screen (`.record-top-rail`) and under them on a phone. The parts come from `tools/templates/_page.html`, which the person page shares for its citation line.
- **Who was here, when** (`.who-chart`, `.who-row`, `.who-face`, `.who-bar`, `.who-mark`): a place page's people on one year axis under the thick rule, a row each on light rules: a small face (portrait or drawn picture) and the name, the track, then the years and ties in words. A span is a thick rounded bar and a single record a dot, in the colour of the person's family name (`--who`, one of the seven `--branch-N`, numbered by first appearance on the page), drawn with borders so they print. Who the person was to the family (`.who-ties`) shows when the row is pointed at or reached by keyboard on a screen that can point, and always on a touch screen, to a screen reader and on paper. A person with no dates is a dashed track with a muted italic note. Colour is never the only cue, since every bar's years are written beside it. On a phone each row stacks and the axis is left off.
- **Place page head** (`.place-top`, `.place-rail`, `.elsewhere`): Key facts at the left; at the right the map, stretched to the facts' height, and under it "Elsewhere", a short list of links on the thick rule (OpenStreetMap, Directions, "On the family map" which opens the family map at this pin by `#place=`). On paper the map and Elsewhere are left off.
- **Place timeline** (`.place-tl`): the person page's lines (`life_line_html` and friends): the drawn mark, the date once in its column, a short line naming who, linked ("Louisa May Denton buried at Fairview Cemetery", "Thomas Edward Hartley married Margaret A. Cole"), with no place unless it is one within this one, and the footnote. A record that says more keeps its own words, less its date and this place's name. Past 80 lines the rest wait under "Show N more" (`.tl-more`); the town-history switch is a `.toggle`.
- **Photo strip** on place and event pages: the person page's strip (`photo_strip` in `_page.html`, the Picture card's `strip=True`), the same tiles in their own shapes between 1:2 and 2:1, each opening the photo pop-up, with "All N photos" beside the heading; here each picture also has one line of its caption under it (`.has-caps`, `.pcard-cap`: no wider than the picture, cut with an ellipsis, and kept empty for a photo with no caption so the row stays one height), and a photo with no caption is named as the pop-up names it ("Photo taken in Fairview"). The person page's strip has no caption lines.
- **Graves to visit** (`.graves`, `.grave-place`): a wide drawn map of the burial places, then a block per place with its name, where it is, Directions and "Print this list" (prints that block alone), its graves as person rows with the gravestone photo (only a photo of the burial's own record, or of a record naming a cemetery it is buried in; never a photo from a town's records) or the buried mark. One burial place draws no map. On paper each row gets a box to tick.
- **Place timeline** (`.place-timeline`, `.tl-toggle`): the person page's timeline, with the people of each line muted after it (`.tl-people`). "Show town history" is a plain underlined word over a hidden checkbox, bold and reading "Hide town history" when on; the town's old names (`li.tl-context`) and a decade holding only them hide until it is ticked.
- **Family sentences** (`.family-sentences`): a person's family written out ("Son of …", "Half-sister of …", "Wife of … (first marriage; he died) and … (second marriage)"), one sentence a line under a small "Family" heading on the thick rule. On a wide screen it sits beside Key facts (`.person-facts`, a two-column grid); on a phone it follows them.
- **Icons** (`.icon`, from `tools/templates/_icons.html`): small line drawings on a 20-unit grid, one 1.5 stroke, drawn in `currentColor`. Each sits beside a word that says the same thing and is `aria-hidden`, so the page reads the same without it. `icon(name)` draws one by name; `label_icon(label)` draws the one that belongs to a label such as "Born", and nothing for a label it doesn't know. The set: born, baptized, married, people, person, home, work, died, buried, date, place, source, archive, research, photo, map, name, event, education, military, membership, story, chart, chart-fan, chart-descendants, chart-related, grave, filter, sort, grid, list, map-view, zoom, zoom-out, fit, full-size, faces, copy, swap, prev, next, down and close. A control may show an icon alone when its words are its accessible name and tooltip (the icon button, see Shared parts). No icon library is used.
- **Symbols** (`.page-symbol`, `.tl-mark`, `.icon-mark`; files in `design/symbols/`): small drawings in the hand and palette of the portraits, shipped as static SVG files. A kind of page has a framed charm (`page-*.svg`), the title's first child, that hangs in the sheet's left margin centred on the title's first line, in a 2.6rem square box, so the title wraps exactly as it would without it. The title that holds one is marked `has-symbol` by its template (no `:has()`, which older browsers lack). Charms and tags show at every width. Where the sheet's side padding is at its full 4rem, room for the widest of them, the 3rem tag, its 0.5rem gap and 0.5rem of paper to its left (the padding is 5vw up to 4rem, so 80rem, in rem so larger text counts), they hang in the margin; on a narrower screen, a phone included, the charm sits inline before the title's first word at 0.85em and a tag at 1.15em. In a record row a record with no scan shows its tag as its picture, and one with a scan shows the scan's small copy with the tag as a corner badge. A list page shows the charm of what it lists (People the person's, Sources the source's), the Charts and "How are two people related?" pages the trees', the wall calendar the "on this day" one, "Where the records differ" the questions' and the old Family names address the surnames'. A person's own page has none: beside a portrait the framed figure reads as a missing photo, and beside a drawn placeholder as a second likeness. The home page has none (the owner found the curtain once hung over its title awkward; it ships unused), a photo's page has the photo beside its title, and the note on how dates are written (`dates.html`) has none. A source page shows a paper tag for its `source_type` instead, 3rem by 3.9rem and hung from the top of the title's first line, half as tall again as a charm so a census and a newspaper can be told apart (`record-*.svg`: census, birth-marriage-death for a vital record, newspaper, photograph, interview, letter, military, will-or-deed for land and probate records, book for a book or directory, keepsake for an artifact, proof-argument, other, and passenger-list for `other` with `subtype: immigration`), and the general source charm for a type with no tag (dna, website, ephemera). On a person's timeline, a line whose claim type has a mark shows it in the bullet's place, 0.9em wide with its left edge on the bullets' (`mark-*.svg`: birth, baptism, marriage, immigration, occupation, census, military, death, burial; a residence has none, as it says where someone lived, not that they moved), and an event's line shows the mark for its `kind:` (wedding, baptism, voyage, funeral). A `relationship` line takes the mark its Roles row shows, by the same rule: a `member-of` tie on which the person is the member has `mark-joined`, an employer or employee tie on which they are the employee `mark-worked`; any other tie keeps its bullet. A line with no mark keeps its bullet, and the lighter family rows keep their hollow one. Since the mark or the line's own words say what happened, no line opens with the archive's type word ("occupation:", "event:"); only a line with neither keeps it. Key facts and Roles show the same mark beside a label for that event (Born, Married, Occupation, Military and the rest) in place of its line icon, so each event has one picture across the site; Roles' Education and Membership have marks of their own (`mark-studied`, `mark-joined`, also on an education line in the timeline), so the list never mixes drawings with line icons. A family group page's "Married" shows the rings too; its "Children", with no drawn mark, keeps its line icon. A place page's Key facts keep line icons throughout: its rows say who was there and what it holds, not a life event. The marks are inverted on a dark screen; a charm or tag keeps its colours and gets a thin light edge so its outline reads. Both rules are for a screen only, so a page printed from a dark screen has its marks in ink. Every symbol is decoration: no words inside, an image with its width and height set (so nothing moves when it loads), empty alt text and `aria-hidden`, beside words that say the same, linked as a file so the ids inside one drawing never clash with another's. Charms, tags and timeline marks stay off paper (a printed timeline line gets its bullet back); the marks in Key facts and Roles print, like the line icons they stand in for, so a handout's facts keep their pictures. Each file is one line with no line ending, so no checkout can rewrite its bytes. The menu carries no symbols: eleven more pictures would widen it onto another line on a phone. A rule in a transcription stays a plain line, because a transcription is evidence; the five drawn rules and the curtain ship for later use, as do the gravestone and church-record tags, which no `source_type` names yet. A build copies only the symbols its pages show into `assets/symbols/`.
- **Narrative** (`.prose`, `.home-intro`): biography, stories, notes and an event's story read in Playfair Display at 19px on a 780px line. Quotes in narrative are large italic serif with no bar.
- **Controls** (`.pill`, `.ctl`, `.seg`, `.ib`; see Shared parts): anything that changes what a page shows is a real button, drop-down, picker or joined switch with a hairline border (a pill fully rounded, the others with 6px corners), the chosen one filled ink with paper-coloured words and `aria-pressed="true"`, so the state is a shape and a word, not colour alone. A link to another page stays a link. Older controls still drawn as underlined words (`.btn`, the fan's line switch `.fan-mode + label`, `.chart-save`, the gallery's and the other index pages' filters) move to the shared parts page by page.
- **Home page** (`index.html`, `.home`): after the banner photo, one grid (`.home-top`), its two columns lined up at the top: the welcome takes what the featured ancestor leaves (`.home-welcome`: one visible title as the h1, the family line when `hero.title` is set and else the archive's name, a one-sentence lede, the 48px boxed search field `.home-search` with the magnifier inside and an ink Search button, and "Try:" words as small pills `.home-examples`, then the owner's words, `.home-intro` from `notes/home.md`, so the two columns end near each other) and the featured ancestor a column of the owner's width (`.home-ancestor`; `site.hero.portrait_size` small, medium or large, `.home-top.portrait-*`, sets `--portrait-w` to 11rem, 15rem or 19rem, never more than 40% of the sheet): the portrait with 6px corners in its own shape, as tall as the column's width makes it, its `width` and `height` from the picture so nothing moves as it loads; a picture between 2:3 upright and 3:2 across shows whole, and one past that is cut to the limit (an inline `aspect-ratio`) around the faces marked on the photo, else near the top of a tall one; with no portrait the drawn picture the person's own page shows; then "Featured ancestor", the name and years in serif (a size down, `--text-lg`, in the small column) and the summary line. On a phone the welcome takes the width and the ancestor sits under it, the picture narrower (`--portrait-w-phone`, 6.5rem, 8rem or 10rem) beside the words. A photo placed in the owner's words stands at about half the welcome column (`min(50%, 22rem)`), floated right beside the words, and takes the width above them on a phone. With no home text, or under 60 words and no photo (`intro_long` false, `.home-top.is-short`), the featured picture is held lower in its own shape, at a set height that grows with the size (`--short-h`, 12rem, 15rem or 18rem for small, medium or large, so large is never smaller than small), and the column narrows to the picture's drawn width, at least 11rem (the builder writes the picture's shape as `--portrait-ratio` on the grid), so no hole opens under the search box and none beside the picture. "From the newspapers" (`.featured-article`) sits under the thick rule: the clipping's small picture on the left (`.featured-pic`, cropped from the top), then the muted kind line with where and when, the headline as a section heading, the opening lines in the narrative serif (`.featured-opening`), who it is about (`.featured-people`), "Read it" in bold, the word count muted and "Show another" as a real button. The family lines are picture cards (`ul.pcards.home-lines`, Shared parts): the line's oldest portrait, else its oldest photo, else a drawing chosen by the name (`.is-drawn`), none repeating a picture higher on the page, the name, its places joined by arrows and from when, and its count. "Or explore another way" (`.home-ways`) is two columns that stack on a phone, each small heading on the thick rule: the wide one (`.home-ways-main`) holds the drawn map at the column's full width and the period bar (each segment at least 6rem, so its years stay on one line, and on a phone at least a quarter of the bar, so four periods share a line); the narrow one (`.home-ways-side`) stacks By chart, small bordered buttons each with its chart's drawing and its word on one line (`ul.home-charts`, icons chart, chart-fan, chart-descendants and chart-related), Graves to visit with the graves charm and its count, and "Are you family?" in a soft `--surface` box (`.home-family-box`) with two pickers, each the box's full width with short words in them ("A name", "Another name"), a "Show how" button and one quiet line when they cannot help (`.home-family-note`). A part with nothing in it is left out; with one column left it takes the width (`.is-one`). Stories (`.home-stories`) puts the first story as the wide picture card (`ul.pcards.is-wide`) with the newest newspaper stories as record rows under it, so no blank opens beside one card. The foot (`.home-foot`) is three columns: Recently added (`ul.home-recent`, each line its kind's icon, its link and a muted kind word, with the month only when What's new is on), This month in the family (each line with its life mark, `.cal-mark`, inverted on a dark screen like the timeline's) and Discoveries (small discovery cards). No chart sits on the home page.
- **Story pages** (`story.html`, `.story-page`): "Story" and its places in muted italic over the title, the summary as a lede (`.story-summary`), the byline when there is one, small and muted (`.story-byline`), the years in muted italic (`.story-years`), then the narrative (`.story-body`, the `.prose` serif on its 780px line) with "In this story" beside it on a wide screen and under it on a phone (`.story-panel`, a small heading on the thick rule over a `dl.meta`). A figure in a story carries its number in bold before the caption (`.fig-num`) and its picture links the photo page. The Stories & events page (`stories.html`) lists the written stories as picture cards (`ul.pcards.story-pcards`, `data-size="l"`): the story's first picture, cropped a little above centre, or with none one of three drawn stand-ins in the placeholders' hand (`design/placeholders/story-letters.svg`, `story-book.svg`, `story-lamp.svg`; `.pcard-pic.is-drawn`, shown whole on the soft ground), then the title, the summary (`.pcard-text`), the years and reading time, and "Tells of:" its events. Events and the short newspaper stories are record rows (Shared parts): an event row shows its drawn life mark (`.rrow-mark`) and "Story:" the story that tells of it. A section's filter bar shows only past twelve rows. A place or event page lists its stories plainly (`ul.story-list`); a person page keeps its story cards (`ul.story-cards`, `.story-card`).
- **Drawn map** (`drawn_map(map, label, fallback=...)` in `tools/templates/_figures.html`, `_drawn_map(places, max_pins=60)` in `tools/site.py`, `.drawn-map`, `.dm-*`): a small map made when the site is built, as an inline SVG of real links, with no network request and no script. Hand `_drawn_map` a list of `{name, href, count, lat, lon}` that the page has already filtered by the site's own rules for which places may be shown (the map draws exactly what it is given), then `{{ drawn_map(m, 'Places where the family lived', fallback=short_list) }}`. It returns `drawn`, `more` (places beyond `max_pins`, which keeps the ones with the most people; the home page passes 12 and its "All N places" link goes to the rest), `left_out` (places with no coordinates, which are not drawn) and the layouts. The macro's note counts both under the picture ("2 places are not on the map. 48 more places are not shown."). With nothing to draw, `fallback` (a list of `{name, href, count}`) is shown as the short named list instead, so the block is never blank. It chooses its own extent from the pins, never under about 0.4 degrees (40 km) across, so a family in one county fills the picture, two towns in one state are not drawn on a world map and pins on two continents are. A wide extent (about 24 degrees or more) gets the land outline, read at build time from the family map's own Natural Earth file `vendor/fha-world.js` (no new data, nothing fetched), cut to the picture, thinned and written as whole-number steps (about 2 to 5 KB a layout); a narrow one gets only the soft ground and a faint graticule, because a 1:110m coast would misdraw a state. A pin's area follows its count, its link is named "Fairview, 1,234 people" and its tap area is at least 24px; its label is the whole name (a name over 18 letters is cut with an ellipsis) on the first free side (right, left, above, below), and a pin whose label fits nowhere has none and shows its name as a tooltip, never another name. It is laid out twice (320 and 480 units wide) because an SVG scales its words with its picture, and the style sheet shows the one that fits the box it sits in (container query at 25rem), so labels stay about 11 to 15px from 300px up to the figure's 36rem limit. `_drawn_map(places, wide=True)` adds a third layout, 960 wide and short (`.dm-xl`), for a map across the top of a list page (the Places list, Graves to visit); the figure is then `.dm-wide`, as wide as the list under it (60rem at most) and shows that layout from a 40rem box up. On every drawn map no pin sits over part of a name: the names are drawn after all the pins, with the paper-coloured halo, and placed biggest place first, each on a free side, else a little further out joined to its pin by a thin leader line (`.dm-leader`). The three busiest places (`_DM_ALWAYS_NAMED`) are always named, as a last resort over a smaller place's pin, which then lies under the name; any other name with no room is left off (the pin keeps it as a tooltip). Those list pages draw no map for fewer than two pins. On a 60-place archive the home page's twelve pins add about 7 KB without a land outline and about 10 KB with one (2 KB or less compressed). Ground, land, graticule, pins and words use tokens, so dark mode follows and paper prints in ink.
- **Period bar** (`period_bar(segments, label)` in `_figures.html`, `_period_bar(periods)` in `tools/site.py`, `.period-bar`, `.pb-*`): a joined bar (shared borders, no gaps, like the mock-up's `.seg`) with a segment per period, each a link showing its count in bold over the period. Hand `_period_bar` `[{label, href, count}]` in the order to show; it adds `share` (each segment's percentage of the people), `count_text` (with its thousands separator) and leaves out a period with no people. A segment's width is its share: `flex-grow` is the count (never under 1, so a wrapped line of small periods still fills the width) on a zero basis. A small period is kept readable by `min-width: 3rem`, which takes only what it needs and leaves the rest dividing the line by share, however many periods there are; when they cannot all fit on one line the bar wraps rather than hide one, and widths still mean something within each line. Hover fills a segment with ink; focus has the ring. Its name for a screen reader is "1850 to 1899, 6 people". The home page's "By time" and, later, the People by time page use it.
- **Index pages** (`.index-page`, `people.html`, `places.html`, `sources.html`): the same parts in the same order on each: title, a line saying what is listed (`.index-lede`), then the list's controls and the list. The Sources list uses the shared filter bar over record rows in pages of 25, 50 or 100 (see Shared parts). The others still show the box (`.index-search`), filters and sort as plain words with a muted italic label (`.index-filter`, `.index-sort`; the chosen one bold), the count (`.index-count`), the list, and "Show 50 more" as an underlined word. Rows (`ul.index-rows`, `.index-row`) sit under the thick rule on light rules: the year in bold, then the title or name with one muted line under it (`.index-line`). Group headings in the list (`.index-group`, "1880s 312") are bold with a muted count. Family names use the dotted-leader index; places are a nested list (`ul.place-tree`) whose headings without a page are bold.
- **Search boxes and pickers** (`.site-search`, `.search-form`, `.index-search`, `.index-picker`): one control everywhere, a borderless field on a hairline that darkens on focus. Its suggestions (`.combo-list`) hang under it on the white sheet with a hairline border: small bold group headings (`.combo-group`), each suggestion the small icon of its kind (`.combo-icon`: person, place, record, event, organization) and a red name with a muted line under it (`.combo-detail`), the highlighted one tinted `--surface`. No shadow.
- **Tables** (`table.claims`): under the thick rule, rows on light rules, bold sentence-case headers, tabular figures. A date column (`.date-cell`: a source's Date, a family's Lived) stays on one line and the text columns wrap instead. A wide table scrolls sideways inside its own box (`.table-scroll`), and on a phone the table itself does.
- **Source pages** (`.source-frame`, `.source-head`, `.source-record`, `.source-facts`, `.source-reads`, `.reads-scroll`, `.transcript`, `.page-kind`): two columns in one frame: the title (26px), Key facts, the citation, "What this record says" and "People named" at the right while they are short (5 claims or people at most; longer, they go under the frame at full width) (the title first in the page), the scan at the left from 48rem; with a typed text, "What it reads" (`.source-reads`) takes the right column under the citation and the facts go under the frame, full width. Section headings (`h2`) are 19px, a step under the title at every width, and the lists end where the facts and citation end. The citation is a soft `--surface` box (`.cite-box`) with a small copy icon button. The left column holds the scan on the Viewer (below): the dark table, its icon tools, arrows, the chip ("Page 2 of 5"), the record's name for the page under the table and a strip of small pages for a longer record; the zoom stays as the pages turn, a turn applies to every page, and the page in view is kept in the address (`#page-2`). "What it reads" is in Playfair Display, its lines kept as written, in a box about as tall as the table (`.reads-scroll`, scrolling inside itself from 48rem with a soft shadow at the edge that has more, focusable for the keyboard, with no cap on a phone or on paper); turning the scan moves it to that page's part and reading it turns the scan; the transcriber's marks (`.tr-mark`, `.tr-blank`, `.tr-time`) are small muted sans, a page heading (`.tr-page`) a small line on a thin rule with "See this page" after it; "Follow along" (`.follow-along`) is a bar held at the foot of the screen, its checkbox, label and Play button (`.follow-play`, bordered) at body size. What is being read or heard now (the page `.is-reading`, the passage `.is-spoken`, a photo's lit side `.photo-written li.is-lit`) has the same calm mark in both themes: a 12% `--accent` tint and a 3px `--accent` bar at its leading edge (in the text drawn just outside the words, so lighting a passage never re-wraps it). The Transcription / Translation switch (`.text-switch`) is two buttons in one bordered box, the pressed one bold on `--surface`; A switch that shows when it is on (`.toggle`, the person page's step-family switch) is a rounded button with a dot that fills with `--accent`. "Back to the words" (`.follow-back`) appears in the Follow along bar once the reader has scrolled away. In a right-to-left text each line, item and cell takes its direction from its own first letter (`unicode-bidi: plaintext`). "Source, Census" sits over the title in muted italic. A census household (`.household-table`) is a ledger table; each person's answers (`details.household-answers`, `dl.answers`) sit under small headings on the thick rule, the answer bold, what a code means in italic and the fact it supports in the accepted ink after an arrow. A dot (`.not-typed`) marks an answer not typed in yet. "What this record says" is `table.claims.says`: three parts per row on light rules under a heavy one (the header row is for a screen reader alone when only the three show), a differing row followed by what the person's page has instead (`.say-instead`). Each claim's mark (`td.claim-mark`) is a bold symbol in the first column: ✓ in the accepted ink (`.mark-agrees`), ~ muted (`.mark-less`), ⚠ in the red (`.mark-conflicts`), with its words hidden beside it for a screen reader and a legend under the table. "People named" are person rows and "Related sources" record rows; the records before and after in date order sit at the foot (`.source-step`).
- **Files list** (`ul.files`, on a source page): each of the record's files by what it is, in words from its `role:` ("Front", "Page 2", "Transcript, copy b"), or with no role by its type ("Picture", "PDF", "Text", "Recording"), numbered when several share one ("Picture 1", "Picture 2"), with its date as a muted note. The family site never shows a file name, which carries the record's id, or the `role:` key itself; the owner's linked preview keeps the file name, to find the file by. A picture's description is the record's title and what the file is ("1880 census (page 2)"). A picture's tile carries the width and height it is drawn at (inside 10rem) and loads only as it nears the screen, so the list does not jump as pictures arrive.
- **Wall calendar** (`calendar.html`, `.wall-calendar`): each month a grid of day squares, a name and a small face in each square. On a phone (under 40rem) the grid gives way to the same month as a list of dated lines (`ul.wall-list`, the day in bold), since a square there is too narrow to read a name in; the grid's own "All of" list (`.wall-all`) hides with it, so no line shows twice. Paper keeps the grid. A month with no dated day shows no empty grid on the screen (`.wall-no-days`), and a month with nothing on file is one quiet line (`.wall-nothing`); paper keeps every month's grid.
- **Statuses** (`.status-*`): a leading dot and the state's word in the state's ink. No fills.
- **The owner's labels** (`.tag-pill`) and **subjects** (`.tag`): italic words between middots. The owner's tags under a person's name are links, each to the page of everyone carrying that tag, on every build. At most six show; a seventh and more sit behind "+N" (`.tag-more`, a plain `<details>`), so a long list never pushes the page down. The shared site leaves off the research-status words an old template put in tags, and only those: the fixed list `RESEARCH_STATUS_TAGS` in `tools/site.py` (brick-wall, brickwall, priority, high-priority, low-priority, todo, to-do, needs-review, needs-research, needs-work, needs-source, needs-sources, research, in-progress, wip, follow-up, followup, unverified, unsourced, incomplete, check), in any case and with hyphens, spaces or underscores. Any other tag publishes, hyphens and all (civil-war-veteran).
- **Citations** (`blockquote.citation`): a hanging italic serif quote with a plain `<cite>` line.
- **Research notes and Open questions** (`.notes-pair`): two short lists side by side near the foot of a person page, the questions in a soft box (`.notes-questions`), one over the other on a phone. The workbench's question log keeps `.callout`: a small bold heading on the thick rule.
- **Friends & associates** (`.friends`, `dl.friends-list`): a ruled list beside the Family section on a wide screen (`.family-pair`), each name over how they knew the person in small muted type. When the box is wide enough (a container query on `.friends`, 26rem), the name and the tie sit in two columns; on a phone they stack.
- **A story photo** (`figure.embed a`): opens the photo's page; pointing at it brightens it a little and shows a small arrow chip in its corner, left off paper, with no fade under reduced motion.
- **Source citations** (`.fn-ref` + `ol.footnotes`): the reading view never shows a backend id. A cited source is a small superscript number (`.fn-ref`) that jumps to a numbered Sources list at the foot of the page (`ol.footnotes`; on a person page, the row of the same number in Records), where each source is named and linked. Repeated citations of one source share a number. Each number's link is named for a screen reader as "Source 1:" and the record's title, as the Sources list names it, and its tap area is at least 24px square, padding pulled back by an equal margin so the line does not move. The area reaches back only 0.2em before the number, less than the space after the word before it, so it never covers that word's link (often a place), and runs on to the right. Numbers side by side are one run with commas (`.fn-sep`, "1, 2"), each starting 24px after the one before, the least that keeps two 24px tap areas apart. Withheld sources collapse to a **single shared "Restricted" footnote** (their count and identity never leak, and the label never repeats inline). A source the author named in prose (`[[s-id|text]]`) stays a plain link; a claim reference (`[c-id]`) cites its backing source; a dangling id renders nothing.
- **Names with no page** (`.stub-ref`): a person named who has no page of their own gets a dotted underline (no link), matching the tree's dotted node. Everyone the site may show has a page, however little is recorded about them, so this is rare. A person with a page is an ordinary link.
- **A page with almost nothing on it** (`.thin-invite`): a person known by little more than a name and a family tie gets a short page: the header, the family sentences, the family tree, the records that name them, and one plain line on a pale panel (`--surface`) saying almost nothing is recorded yet. It asks the reader nothing: person and photo pages present what is known, and the asks ("Tell me what you know") live on the Questions and "Where the records differ" pages. Sections with nothing in them are left out, heading and all, so the short page looks finished rather than broken.
- **Links** are red with a quiet underline. The red against black text is under 3:1, so the underline is what marks a link for a reader who can't tell the two apart.
- **Pictures** (`.person-portrait`, `.scan-view`, `img.thumb`, the photo strip) have 6px corners and no border or shadow; a missing picture shows the `--surface-sunken` placeholder colour. A strip or Files tile carries the width and height it is drawn at, so the page keeps its place while pictures load.
- **Photo page** (`photo.html`, `.photo-page`): a workshop, not a page with a photo on it. The title alone over the box, with no kind line (the box's top line already names the gallery): the caption, else the photo's title, else its record's, else "Photo of" who is in it, else "Photo taken in Fairview" with the year when known, else "Photo". Under it one bordered box (`.ws`): along its top, Previous photo and Next photo through the gallery the reader came from, its name and "3 of 12" between them (`.ws-top`; the gallery is the one in the address, `#in=album-…`, else the first that holds the photo, `vendor/fha-photo.js`); then the picture on its dark table (the Viewer below, with Rotate) with the inspector beside it (`.insp`, 17 to 23rem); the row is as tall as the taller of the two, the inspector capped at `min(70vh, 40rem)` and the picture centred in the taller table, and past the cap the inspector scrolls inside itself, takes focus for the keyboard and shows a soft shadow at the edge that has more; then the strip of versions across the foot. The inspector is a `dl` of rows (`.insp-row`, the label muted on the left), in the owner's order: Title and Caption ("-" when blank), Notes (the words a person wrote in the file's comment, in paragraphs, left out when none; in the owner's preview also the AI summary, each part under a small italic mark, `.insp-mark`), Location and Date taken ("Unknown" when blank; the date says how it is known in small italic, `.insp-how`), Keywords as chips (`.insp-chips`, left out when none), and Written on it (`.insp-written`, for every version: each block a quotation, `.photo-inscription`, naming the side it was read from as a link that shows that side in the picture, the shown side's block lit); then "People 2" under a small capital heading on the thick rule (`.insp-h`), as person rows; then "This version · Back" with what that version is, and its file: Date created, Source ("Unknown" when blank), Copyright and Creator (left out when blank), Dimensions with the file's size on the same line, and the record it is. On the shared site a Source or Creator that is a folder on a disk is left out, row and all, rather than called "Unknown". A value that differs between versions is given once per version with `data-viewer-for`, so the inspector always describes the version in view; without script each shows, named (`.insp-of`). Under the box: "What it shows as evidence", and "Where this photo appears" in groups side by side (`.appears-groups`: People, Places, Events, Albums and stories, each a small heading on the thick rule over person rows; a person's row reads "Caleb's page · Caleb's photos"; a place, event, album or story row shows its drawn charm, `.prow-face.is-charm`, outlined in the dark theme). On a phone the box is one column: the picture, the strip, then the inspector. On paper the box prints white, the picture whole, with no tools, arrows, strip or Previous and Next.
- **Galleries** (`photo-gallery.html`, `.gallery-grid`): square tiles with 6px corners in a grid, 10rem wide by default (`data-tiles="s"` 6.5rem, `"l"` 15rem), each one small picture cropped to a square by `object-fit`, with a muted italic caption and, for a photo with more files, a small note ("Front + back"). Decade headings span the row, bold over the thick rule with a muted count. The filters, sort and size are the index pages' plain words (`.index-filter`, `.index-sort`). The breadcrumb names the page whose photos the gallery holds ("Home › Photos › Margaret Cole"). Under a place or event page's photo strip, "See all 46 photos" ("See the photo" for one) is a plain link (`.photo-strip-more`); a person page's "Photos & media" strip is picture cards (`strip=True`) ending in a "+39 more" tile, with "All 46 photos →" beside its heading (`.sect-more`). Each of its photos opens the photo pop-up, as a gallery tile does; the "+39 more" tile and "All 46 photos" open the gallery. The strip shows each photo's small gallery copy, loaded as the reader scrolls to it. The Map view (`.gallery-map`) uses the family map's pins. A tile opens the photo pop-up (Shared parts) through the photos the filters show; a tile's line never says the year twice ("circa 1895", not "circa 1895, 1895").
- **Event page** (`.event-series`, `.series-list`, `table.event-people`): Key facts beside a rail holding "Part of a series" under the thick rule, its events on light rules with their dates muted above them and this one in bold, with no fill. "Who was there" is a ledger table (`table.claims`); a person with no page reads "(no page yet)" after the relationship, or "No page yet" when there is none, in the muted italic of `.empty`. "What the records say" is a plain list (`.event-claims`).

Coloured left edges are kept for marks that carry a meaning: the pedigree cards' paternal or maternal tint (`.ped-node.ped-branch-1/2`), the not-for-publication banner on single-file views (`.view-banner` in `design/view.css`), and the workbench's warning callout (`.wb-warn-callout` in `tools/templates/workbench/workbench.css`).

---

## Shared parts

Every list and control on the site is built from one set of parts, so the site reads as one site and a reader learns each part once. The markup is Jinja macros in `tools/templates/_parts.html`, the look is the "Shared parts" block of `design/styles.css`, and what they do in the browser is `vendor/fha-index.js`. Import them with `{% import "_parts.html" as parts %}`. Do not draw a second version of a part on one page: add what the page needs to the part.

Every part works by keyboard and with a screen reader: real `<button>`s with `aria-pressed`, a label on every field, the browser's focus ring. Without script the rows and cards are plain links and every row of the first page is there; the bar, the switches and the pager stay hidden, since without script they would do nothing. The bar, the pager and "Show more" stay off paper, and so does the picture column of the record rows; the rows print.

**Breadcrumb** (`.crumbs`). The trail over every page's title but the home page's: Home, then each larger page this one sits in, in small muted type with no underline until the pointer or the keyboard reaches a step, the `›` hidden from a screen reader. `base.html` draws it from the page's `crumbs` (`_page_crumbs` in `site.py`), so a template does nothing. A person's trail runs through their family name, a record's through the Sources list narrowed to its kind and then its kind and decade, a place's through its larger places, a gallery's to the page whose photos it holds.

```jinja
{{ parts.breadcrumb([{'label': 'Home', 'href': '../index.html'},
                     {'label': 'Sources', 'href': '../sources.html'},
                     {'label': 'Census'}]) }}
```

**Filter bar** (`.fbar`). The bar over a list, held at the top of the screen as the list scrolls. Its first line holds the kind pills with a count on each (the rare kinds fold under "More", which then names the one chosen), the page's pickers and drop-downs, and the search field. Its second line says what is shown ("Showing 26 to 50 of 122 records", "(filtered from 122)" when a choice narrows it), then "Clear filters" when anything is chosen, then the page size. On a phone (under 40rem) the bar folds to the search field (with a shorter placeholder, `search.short`, so it is not cut off) and a "Filters" button that opens the rest and says how many are set ("Filters (2)"); at the foot of the open sheet "Show 15 records" closes it and goes to the list, and Escape closes it too. Every choice is kept in the address after `#` (`type=Census&decade=1880&page=2`), so Back undoes it and a copied link opens the same view. Each pill counts the rows it would show with the other choices kept, and a pill with none is dashed. When nothing matches, the list's place shows the page charm, one plain sentence and "Clear filters", and the page size hides. Previous and Next move the focus to the count line; a new page size keeps the page holding the first row she was reading. `size` is the list's page size, given here once; `pager()` goes under the list, or `more(step)` under a list that grows.

```jinja
<article class="index-page" data-index="sources">
  {% call parts.filter_bar('Choose which records to show',
        search={'label': 'Search the records', 'placeholder': 'Search titles, where held, people',
                'short': 'Search records'},
        pills={'key': 'type', 'label': 'Kind of record', 'options': types, 'all_count': total},
        sizes=[25, 50, 100], size=50, count=count_text) %}
    {{ parts.picker('person', 'Person', 'Any person') }}
    {{ parts.dropdown('decade', 'Decade', decades, any='Any decade', icon_name='date') }}
    {{ parts.dropdown('sort', 'Order', sorts, icon_name='sort') }}
  {% endcall %}
  <ul class="rrows" data-index-list>…</ul>
  {{ parts.pager() }}
</article>
```

`options` are `{'value', 'label', 'count'}`, most used first. A list of a few hundred rows uses pages of 25, 50 or 100; a person page's Records table uses 10, 25 or 50. The script draws only the page shown, so a list of 10,000 records stays quick.

Two lists on one page (a person's Records and Photos) each take a namespace, `ns='ph'`: that list's address keys become `ph.type=Portrait` and its ids `phindex-q`, so a choice in one never resets the other and no id repeats. A page's only list leaves `ns` out, and its addresses stay as they are. Keys that change how a list looks rather than which rows show (Grid or Map, the tile size) are display keys, `display='view tile'`: "Clear filters" keeps them and "Filters (1)" does not count them. A display key's value also sits on the list root as `data-view-tile="s"`, for the style sheet.

**Show more** (`.list-more`). `parts.more(60)` under a list that grows instead of paging, as a gallery does: "Show 60 more", then "Show 14 more" for the last few. `auto=true` also loads the next ones as she scrolls to it; the button stays for a keyboard.

**Pill** (`.pill`). One choice among several, fully rounded on a hairline border, the chosen one filled ink with `aria-pressed="true"`. Only a control is a pill: never a label, a status or a tag.

**Picker** (`.ctl-picker`). Choose one person or place by typing: suggestions with years and a line under each, from the search list. The chosen id goes in the address. A page that knows its own choices gives them as `options`, `[{'value', 'text', 'detail'}]` (a gallery's "Any person" over the people in it), and the picker then needs no search file; each word typed must start a word of a name.

```jinja
{{ parts.picker('place', 'Place', 'Any place', icon_name='place') }}
{{ parts.picker('person', 'Person', 'Any person', options=gallery_people) }}
```

**Drop-down** (`.ctl-select`). A native `<select>` in a control box with its own arrow, for a decade or an order. On a list already in the page a sort option says which number it sorts on: `by` names the rows' `data-s-{by}` (else the option's value), and `desc=True` puts the highest first.

```jinja
{{ parts.dropdown('sort', 'Order', [{'value': 'old', 'label': 'Oldest first', 'by': 'year'},
                                     {'value': 'new', 'label': 'Newest first', 'by': 'year', 'desc': True}],
                  icon_name='sort') }}
```

**Joined switch** (`.seg`). Two to four buttons in one bordered box, one pressed: Grid or Map, Small, Medium or Large, the page size. `value` is the one pressed when the address says nothing, and the address leaves it out. A switch that changes the look, not the rows, is a display key on its bar.

```jinja
{{ parts.switch('view', 'Show as', [{'value': 'grid', 'label': 'Grid', 'icon': 'grid'},
                                    {'value': 'map', 'label': 'Map', 'icon': 'map-view'}], 'grid') }}
```

**View switch** (`.seg.seg-links`). The same joined box made of links, for two views that are two pages: the Places list and the family map. The page she is on is filled and carries `aria-current="page"`; each half is a plain link, so it works with no script and a copied link opens that view. Beside it in a `.view-row` goes any sister page as a control link (`a.ctl.ctl-link`, "Graves to visit"), never as one word in a sentence.

```jinja
<div class="view-row">
  {{ parts.view_switch('Places as a list or on the family map', [
       {'value': 'list', 'href': 'places.html', 'label': 'List', 'icon': 'list'},
       {'value': 'map', 'href': 'map.html', 'label': 'Map', 'icon': 'map-view'}], 'list') }}
  <a class="ctl ctl-link" href="graves.html">{{ parts.kind_icon('grave') }}Graves to visit</a>
</div>
```

**Icon button** (`.ib`). A square button showing one icon, for zoom, rotate, copy and the like. Its words are its accessible name and its tooltip. `pressed` makes it a toggle; `tone='dark'` is for one over a photo (dark glass, white when pressed). With `href` it is a link drawn the same (the viewer's "Open the picture at full size"); `hidden=True` hides one that only works with script until the script shows it. Under a finger the photo tools grow to 44 pixels.

```jinja
{{ parts.icon_button('zoom', 'Zoom in', data={'zoom': 'in'}) }}
{{ parts.icon_button('copy', 'Copy the citation') }}
{{ parts.icon_button('full-size', 'Open the picture at full size', tone='dark', href=src) }}
```

**Picture card** (`.pcard`, in a `ul.pcards`). A card with its picture over its title and one muted line: a gallery, an album, and the photo tile too, one part. With no picture it shows the page charm for its kind, large on the soft `--surface` ground, so no card is a blank box. `badges` are a few words each in the picture's top corner (`[{'label': '3 people', 'icon': 'people'}, {'label': 'Portrait'}]`; `badge` and `badge_icon` give one). `overlay=True` makes a photo tile: a square picture with the caption and year over its bottom edge on a dark fade. `fit='whole'` shows the whole picture on the soft ground instead of cropping it to the square (a tall letter, a panorama). The tiles' width is `--card-min` on the list: `data-size="s"`, `"m"` (the default) or `"l"` on the `ul.pcards`, or a display key `tile` on the bar. `attrs` adds attributes to the link, as on a row. `strip=True` makes a tile of a page's photo strip (`ul.pcards.pcards-strip`): the picture alone, one row tall (9rem, 6.5rem on a phone) and as wide as its own shape, so a portrait keeps its heads. `size` is the (width, height) it is drawn at, 144 tall, from the picture's real shape (`_strip_tile_shape`), written as the `<img>`'s width, height and aspect-ratio so nothing moves while it loads. A shape past 1:2 or 2:1 (a long strip, a panorama) is clamped there and cropped to fill (`cropped=True`, `.is-cropped`); `focus` (a CSS object-position) then centres the crop on the photo's marked faces, or on the most of them that fit whole when they cannot all show, else on the first face; a face is never cut at the crop's edge to fit another in. Its title is the link's name and tooltip; it is a little brighter with a small ↗ in the corner on hover or focus. With no picture it is the words alone on the soft ground ("+39 more"), as tall as the row; with `charm` and no picture it is that drawing as a square tile (a photo whose file cannot be read as a picture gets `symbol('page-photo')`, never a broken image). `ul.pcards.is-wide` makes each card one wide row, the picture at the left (40%) and the words beside it, stacking on a phone: the home page's story and a lone story on the Stories & events page.

```jinja
<ul class="pcards">
  <li>{{ parts.card('galleries/hartley.html', 'Hartley', '46 photos',
                    picture=cover_href, charm=symbol('page-gallery'), badge='46', badge_icon='photo') }}</li>
</ul>
<ul class="pcards" data-size="s">
  <li>{{ parts.card(photo.href, photo.caption, photo.year, picture=photo.thumb, overlay=True,
                    badges=[{'label': '3 people', 'icon': 'people'}]) }}</li>
</ul>
```

**Record row** (`.rrow`, in a `ul.rrows`). One record in a list: its picture, its date as exact as known, its title as a link with a muted line under it (kind · where it is held · who it names), and on the right how many facts its page gives, with ⚠ and a count when some differ from a person's page (the words are there for a screen reader too). The picture is the record's scan as a small square copy with its record tag as a corner badge, or with no scan the tag alone. The small copy is made once per build into `media/thumbs/`, as a photo's gallery tile is, and only when the record's own page shows that scan. `_record_row` in `site.py` gives the dict and `recordRow` in `vendor/fha-index.js` draws the same markup; a person page adds `num`, `id` and `age`, and its ⚠ then says the fact differs from "this page"; `named` ("Named in this record") takes the last column, in italic, for a record that names the person but says nothing about them (an informant, a witness). An undated record's date reads "No date". A record with no page here (no `href`) keeps its title, unlinked. Called with `{% call %}`, the block's contents end the row: a person page puts there the versions set aside and the `<template>` its "What this record says" panel shows (`_person_records.html`, `vendor/fha-records.js`). A record with no facts has no last column, and the title takes its room; a row with neither a scan nor a tag (`no-pic`) has no picture column. On a phone the row takes two lines; on paper it drops the picture column, and a person's paged Records list prints every row (`vendor/fha-records.js` puts them all back before printing). On a person's timeline, with `timeline_record_pictures`, the same small copy, or the drawn tag, sits right after the line's words (`.tl-thumb`, `.tl-thumb.is-tag`). The second argument adds attributes to the row, for a list already in the page (below).

```jinja
<ul class="rrows">{% for r in rows %}{{ parts.record_row(r) }}{% endfor %}</ul>
```

**Person row** (`.prow`, in a `ul.prows`). One person in a list: a small round portrait, or the drawn placeholder their own page shows, the name as a link with how they are related (or where they were born) under it, and their years on the right. `_person_row` in `site.py` gives the dict, and gives None for anyone without a page of their own (a living relative, a withheld person), so a list that forgets to check still names nobody it should not; skip the None. A list that names people the tree has no record for (a source's "People named") builds the dict itself with an empty `href` and `face`: the name then reads as plain words, not a link, and a small drawn person stands where the portrait would be. It only ever does this for a name the record itself gives. `personRow` in `vendor/fha-index.js` draws it. It takes `attrs` as the record row does. A row for a place, an event, an album or a story uses the same part with `charm` (the drawn charm's address) in place of the portrait, square and uncropped, or `pic` (a place's first photo, a gravestone) in a rounded square; a row with no `href` shows its name as plain words (a face nobody has named). The Places list, the family map's lists and the graves page are all person rows.

```jinja
<ul class="prows">{% for p in people %}{{ parts.person_row(p) }}{% endfor %}</ul>
```

**Viewer** (`_viewer.html`, `vendor/fha-viewer.js`, `.ws-table`, `.ws-stage`, `.ws-film`). Any list of labelled pictures on the dark table: a photo's versions, a record's scans. The table is dark in both themes (`--table`, warm near-black) and white on paper. It takes the shape of the picture in view (`--ar`, from each item's `size`, so it holds its shape before the picture loads), as wide as its column and no taller than about 70% of the screen (at least 16rem), so a wide photo does not float in an empty table. On it, top right, the tools as dark icon buttons (Face tags when the pictures have faces, Rotate when asked for, Zoom out, Zoom in, Fit to the frame, Open the picture at full size); at its edges two small arrows through the pictures; at the bottom left a chip saying which is in view ("Back · 3 of 3"). Under the table, inside the same dark frame, an optional caption line (`.ws-caption`): an item's `caption`, shown while it is in view. Under that the strip (`.ws-film`): each item's `thumb` with its label, the one in view outlined in white; an item with no `thumb` shows its label alone over a blank tile, never the full picture, so a strip of large scans loads nothing large. Zoom goes in steps (1, 1.5, 2, 3, 4 and 6 times) by the buttons, by `+`, `-` and `0` on the picture, by Ctrl or Command with the mouse wheel, and by pinching on a phone. A plain wheel or a one-finger swipe over the picture always scrolls the page, zoomed or not: the table never scrolls by itself (it hides its overflow) and so never holds the page at its edges; a zoomed picture moves only when it is dragged (mouse or finger) or by the arrow keys. Rotate (the button, or `R` on the picture) turns the picture a quarter turn clockwise for reading; the table turns its shape with it, and each picture keeps its own turn, unless the root carries `data-viewer-keep-turn` (a sideways ledger read page after page), when every picture turns together. The left and right arrow keys move a zoomed picture across until its edge, then step to the next picture; up and down move it up and down; unzoomed, left and right step through the pictures. Each picture opens fitted, unless the root carries `data-viewer-keep-zoom` (pages of one record read at one size), when the zoom stays as the reader turns the page. With `data-viewer-remember` the picture in view and its turn are written into the address (`#page-2`, `#page-2-turn-1`, replacing the address so Back is unchanged) and read back on a reload, a link or a hand-edited address. The chip reads "Page 2 of 5" for a record's pages (label "Page N"), "Back · 3 of 3" otherwise. Every picture prints, one under another and upright, and the small pictures are fetched when the sheet is asked for. A face (`.face-box`) is a thin white frame with a dark hairline, its name on a dark tag placed under, over or beside it so no name covers a face or another name; without script each name sits centred under its own box, wrapping only between words, up to twice the box's width (at least 7rem). A face nobody has named is dashed and reads "Not identified", in the box and in the list. Pointing at a face lights it and its row in the page (`[data-face]`), and the reverse. Face tags off hides the frames until one is pointed at. Without script the first picture shows, the strip is links to each picture and every `data-viewer-for` part shows.

```jinja
{% import "_viewer.html" as viewer %}
<div class="ws" data-viewer data-viewer-keep-zoom data-viewer-keep-turn>
  {{ viewer.stage(items, noun='page', label='The record', rotate=true) }}
  <p data-viewer-for="2">Shown only while page 2 is in view.</p>
  {{ viewer.film(items, label='Pages of this record') }}
</div>
<script src="{{ root_prefix }}/vendor/fha-viewer.js" defer></script>
```

`items` are `[{'index', 'src', 'label', 'alt', 'thumb', 'size', 'caption', 'faces'}]`, `index` counting from 1, `thumb` a small copy for the strip (None for none), `size` the picture's `(width, height)`, `caption` words for the caption line, `faces` the boxes in percent of the picture (`[{'face', 'label', 'unknown', 'left', 'top', 'width', 'height'}]`). `noun` names one picture for the arrows ("Next page"); `rotate=true` draws the Rotate button and turns on `R`. Anything inside the root marked `data-viewer-for="1 3"` shows only while picture 1 or 3 is in view, a link marked `data-viewer-show="2"` shows picture 2, and the root hears `fha:viewer` (`detail: {index, label}`) each time the picture changes. `FhaViewer.setup(root)` runs one added after the page loaded and returns `{show, zoom, rotate}`; the box around it (`.ws`) is optional.

**Photo pop-up** (`vendor/fha-popup.js`, `.popup`). A thumbnail anywhere opens its photo over the page: the picture large on the dark table with arrows beside it (never over it) through the list it was opened from and a chip for its versions; beside it (under it on a phone) a panel with the caption as a heading, the date, one button "See the photo's page", the versions as a joined switch, and the people and place as links. The whole pop-up is dark in both themes, like the table. Its bar ("3 of 14 · Old Fairview" with Previous, Next and Close as icon buttons) sits at the top of the panel, and on a phone at the top of the pop-up, pinned, so it never moves between photos. The left and right arrow keys move, Escape closes, Tab stays inside and focus goes back to the thumbnail after. Opening it adds a step to the browser's history, so Back (a phone's Back button, or the browser's) closes it rather than leaving the page; closing it with Escape, Close or a click outside takes that step off again, and so does following a link inside it (the photo's page, a person, a place): the step comes off first and the new page opens after, so Back from there returns to this page in one press. The page behind is dimmed and does not scroll. The pop-up shows the picture fitted, with no zoom: the page's own viewer builds its picture from markup, and the pop-up draws its own in script, so sharing the zoom would mean rebuilding one of them; "See the photo's page" is one press away for that. Its markup contract: a list marked `data-popup-group` (`data-popup-title` names it, `data-popup-gallery` gives the gallery whose Previous and Next the photo page should follow) whose links carry `data-popup` with one photo as JSON; a plain click opens it, Ctrl, Shift or the middle button follow the link. `_photo_popup_item(key, page_dir, gallery=...)` in `site.py` gives that JSON: `{h, w, c, d, v, p, l}`, the photo's page, its picture, caption, date in words, versions `[[label, picture]]`, people and places `[[name, page]]`. A page that builds its list in script calls `FhaPopup.open(items, at, opener, {title, gallery})`, where `items` may be a function giving the current list (a gallery's filters change it). The links work as plain links without script.

```jinja
<div class="photo-strip" data-popup-group data-popup-title="{{ person.name }}" data-popup-gallery="{{ gallery_id }}">
  <a href="{{ p.page_href }}" data-popup='{{ p.popup | tojson }}'><img src="{{ p.thumb }}" alt="{{ p.alt }}"></a>
</div>
<script src="{{ root_prefix }}/vendor/fha-popup.js" defer></script>
```

**Kind icon.** `parts.kind_icon(kind)` draws the small icon for a person, place, event, record, photo or story in a mixed list, beside its word.

**Discovery card** (`.disc-card`, in a `ul.disc-cards`; `discovery_card(d)` in `tools/templates/_discovery.html`). One discovery: the picture of the record that proves it (its scan's small copy, else its record tag) on the left, then the day in muted words, the headline in serif, the sentences and "See:" with its links. `_discovery_cards` in `site.py` gives the dicts. The Discoveries page shows the owner's introduction (`.disc-intro`, what he wrote above the first entry), then every entry, newest first and undated last, under year headings once the log spans more than one year; the home page's foot shows the newest three with `small=true`.

### Building a list

A list is an `<article class="index-page" data-index="...">` holding a filter bar, a `ul` marked `data-index-list`, and a pager or "Show more". `vendor/fha-index.js` finds every such root when the page loads and runs it. What `data-index` says decides how:

- `sources`, `people`: the site's own index pages, each set up in `fha-index.js`. The Places list is a list already in the page (`places`, grouped).
- a kind a page script has added to `FhaIndex.pages`: that script runs the list, from its own data file (below).
- any other word (`records`, `events`, `surname`, `photos`): a list already in the page, every row in the HTML. The parts work on the rows' own attributes, with no script of the page's own.

**The row attributes**, read from the `<li>` or the card link inside it:

- `data-f-{key}`: the row's value for filter `key`. A pill or a drop-down keeps rows whose value is the one chosen; a picker keeps rows whose value holds the chosen id among its words (`data-f-person="p-0001 p-0002"`).
- `data-s-{name}`: a number the sorts read (`data-s-year="1880"`); a row without one goes last.
- `data-text`: the words the search field looks in, when the row's own text is not the right words.
- `id`: an anchor. An address naming a row on another page (`#rec-27`, from a footnote) opens the page that holds it and scrolls to it, even under a filter that left it out.

A list under headings (the Places list's "USA › Kansas") marks its root `data-grouped` and gives each row `data-group` (its heading) and `data-group-order` (the heading's place); the page draws each heading as `parts.list_group(label, count)` for a reader with no script. The first sort keeps the headings, sorting inside each; any other sort, and words typed in the search field, rank every row as one list.

On the root: `data-noun` and `data-noun-one` (the count line's words, "records" and "record"), `data-empty-text` (the sentence when nothing matches), `data-sort-default` (else the sort drop-down's first option), and `data-ns` when the bar does not carry it. On the bar, from `filter_bar`: `data-page-size`, `data-ns`, `data-display`. An anchor after `#` that is not a choice ("Skip to the page") leaves the choices as they were.

**A list already in the page**, worked through: a person's records, ten a page, with kind pills, a person picker over the people they name, a decade and an order. This is the whole page part; nothing else is needed. `tests/fixtures/shared-parts/list-page.html` is this example in full, with a photo grid beside it in namespace `ph`.

```jinja
<article class="index-page" data-index="records" data-noun-one="record" data-noun="records"
         data-empty-text="No record matches these choices.">
  {% call parts.filter_bar('Choose which records to show',
        search={'label': 'Search the records', 'placeholder': 'Search titles and people',
                'short': 'Search records'},
        pills={'key': 'type', 'label': 'Kind of record', 'options': kinds, 'all_count': records | length},
        sizes=[10, 25, 50], size=10, ns='rec', count=count_text) %}
    {{ parts.picker('person', 'Person', 'Any person', options=named, ns='rec') }}
    {{ parts.dropdown('decade', 'Decade', decades, any='Any decade', icon_name='date') }}
    {{ parts.dropdown('sort', 'Order', [{'value': 'old', 'label': 'Oldest first', 'by': 'year'},
                                        {'value': 'new', 'label': 'Newest first', 'by': 'year', 'desc': True}],
                      icon_name='sort') }}
  {% endcall %}
  <ul class="rrows" data-index-list>
    {% for r in records %}
    {{ parts.record_row(r, {'data-f-type': r.kind, 'data-f-decade': r.decade, 'data-f-person': r.pids,
                            'data-s-year': r.year, 'data-text': r.title ~ ' ' ~ r.people}) }}
    {% endfor %}
  </ul>
  {{ parts.pager() }}
</article>
```

A kind pill shows its count when its option has one (`{'value': 'Census', 'label': 'Census', 'count': 15}`), and the script keeps the counts true as other choices change.

**A list from a data file**, for a list too long to put in the page (a gallery of 3,000 photos). The page builds its first rows in the HTML for a reader with no script, loads its data file, then a small script of its own hands the rows to `FhaIndex.lister`:

```html
<article class="index-page" data-index="photos" data-noun-one="photo" data-noun="photos">
  {% call parts.filter_bar('Choose which photos to show', pills=kind_pills, size=60, display='tile') %}
    {{ parts.picker('person', 'Person', 'Any person', options=gallery_people) }}
    {{ parts.switch('tile', 'Tile size', sizes, 'm') }}
  {% endcall %}
  <ul class="pcards" data-index-list>…the first 60 tiles…</ul>
  {{ parts.more(60, auto=True) }}
</article>
<script src="data/gallery-data.js"></script>
<script src="vendor/fha-index.js"></script>
<script src="vendor/fha-gallery.js"></script>
```

```js
// vendor/fha-gallery.js
FhaIndex.pages.photos = function (root) {
  var rows = window.FHA_GALLERY.photos;          // [{id, href, title, year, kind, people: [...]}]
  FhaIndex.lister(root, rows, {
    render: function (row) { /* the tile's <li>, from createElement and text nodes, never HTML */ },
    filters: {
      kind: function (row, v) { return row.kind === v; },
      person: function (row, v) { return row.people.indexOf(v) >= 0; }
    },
    facet: { kind: function (row) { return row.kind; } },
    sorts: { old: function (a, b) { return a.year - b.year; },
             new: function (a, b) { return b.year - a.year; } },
    sortDefault: 'old',
    noun: ['photo', 'photos']
  });
  FhaIndex.bindPickers(root);
};
```

`FhaIndex.lister(root, rows, cfg)` runs every part inside `root` and keeps them in step with the address. `rows` is any array; `cfg` says what a row means:

- `render(row)`: the row's element. The only field a list must give.
- `filters[key](row, value)`: does the row pass choice `value` of `key`. One per pill group, drop-down and picker key.
- `facet[key](row)`: the row's value for `key`, so that key's pills show counts.
- `query(rows, words, state)`: the rows the search words find, best first. Without it the search field does nothing.
- `sorts[key](a, b)` and `sortDefault`: the orders, and the one used when the address names none.
- `group(sort)`: a function giving a row's heading ("1880s") under that sort, or null for no headings.
- `anchor(row, id)`: does the row hold the element `#id`; without it, `row.id === id`.
- `display`: display keys, beside the bar's `data-display`.
- `idle(state, act)`: true when the list should not show yet (People, before a name is typed); called again with `act` true to show the page's other content instead.
- `after(state, list)`: runs after each redraw, with the rows chosen.
- `noun`: `['photo', 'photos']`, for the count line and "Show 15 photos".
- `emptyText`: the sentence when nothing matches, beside the root's `data-empty-text`.

It returns `{apply, view, reveal}`: `apply()` redraws, `view.get()` and `view.set(state)` read and write this list's keys only, `reveal(id)` opens the page holding a row.

`FhaIndex.bindPickers(root, names)` runs the pickers in `root`. A picker with page-given `options` needs nothing more; one without reads people or places (key `place`) from `names`, the site's search file (`window.FHA_SEARCH`), and hides when there is neither. A list already in the page calls it for itself.

---

### Lists of people, and the pages built on them

Every person in every list is the same row (`parts.person_row`, and `personRow` in `fha-index.js` for rows made in the browser): a round picture, the name as her page gives it, one line that says how she is related, and her years as exactly as they are known ("1872 to 1950", "born 1898"). The picture is her portrait cut to 96 px (`media/faces-row/{p-id}.jpg`), else the drawn stand-in her page shows. Lists that come from `data/search-data.js` find the same things in the entry: `yx` (exact years), `f` or `x` (picture), `s` (family name).

- **People** (`data-index="people"`): a boxed search, the sort drop-down only while there are search results, then one row per family name. A name opens in place (`.sgroup`, a toggle button with `aria-expanded`); the largest is open to start, and its first rows are in the page so nothing needs a script. "No family name recorded" is the last group. Charts, How are two people related? and People by when they were born are buttons (`.index-actions`).
- **A family name's page**: a facts row with icons (`.surname-facts`) beside a small drawn map, then the people and the records that mention them. Each list has a filter bar once it passes a dozen rows.
- **People by time** (`data-index="time"`): the period bar as a switch (`period_switch` in `_figures.html`, a `data-filter="when"` segment per half century with its count), the choice kept in the address. `born/{start}.html` is the same period as a plain list, for paper and for no script; with a script it forwards here.
- **Search** (`data-index="search"`, `fha-results.js`): kind pills with counts and a result row per match, with a kind line, a thumbnail, tag or drawn charm, and the matched word in bold.
- **A soft box** (`.soft-box`) says that a list or page has nothing to show, in one quiet panel, never a bare heading over nothing.
- **A table of marks** (`table.date-marks`, "How to read the dates"): three columns, what you see, what it means, an example; on a phone each row stacks into a card.

On paper the buttons, chevrons and filter bars are left off and an open family name runs across pages.

## Genealogy patterns

These are the details specific to family history. They are where the design is allowed to be bold; everything else stays plain so they stand out.

- **Generation numerals** (`.gen-num`): a large oldstyle numeral (Ahnentafel or generation number) in the accent. A person page's own family-tree number is the small `.ahnentafel-no` tag in the relationship line (`.kin-line`) under the name.
- **Dotted-leader indexes** (`ul.leaders`): surname and place indexes with dotted leaders and tabular counts.
- **Portraits**: a person's chosen `profile_photo` (SPEC person field) sits at the head of their record (`.person-portrait`, floated right; on a screen under 22.5rem it sits above the name, so a long name has the whole line) and appears as the small tree square. It is a filename, path or s-id resolved through the photo index and made into the same stripped web copy as the photo strip. Because the owner chose it, it shows on the shared snapshot even when it also shows a living person, and the build warns (SPEC §21). With no photo, the record's head, and the home page's featured ancestor card when it features that person, shows a ready-drawn picture instead (`.portrait-placeholder`, from `design/placeholders/`): five engraved-style designs (a wall map, an astrolabe, a cut-paper silhouette, a toy theatre, an embroidery hoop), picked from the person's ID so one person always gets the same one, each in a version for a man, a woman and a person whose sex is not recorded, the last drawn unfinished on purpose. It has no text, is skipped by a screen reader, is shown whole (`object-fit: contain`) and stays off paper. The tree square shows a monogram placeholder, never a broken image; the pictures do not read at 38px.
- **Ancestor fan chart** (`.fan-chart`, `.fan-seg`, `.fan-label`, `.fan-years`): a static, print-friendly pedigree fan, five generations deep (the Charts page's view without script when no home person is set), with the subject at the hub and ancestors fanning up a 180° semicircle by generation (`site.fan_degrees` can open it to 270° or a full 360° circle for a poster: on the lower half the curved text runs the other way so every name stays upright, a half-circle parent cell reads level, and the hub becomes a sector or a whole disk with the given name over the surname). Each segment's fill is a grandparent-line branch colour lightened outward by generation, set inline as `--seg-color` and `--gen-fade` and composed in the stylesheet, so `custom.css` can retint the whole chart. A ring whose arc is long enough keeps its labels curved along the ring: the name on one line, or given names and surname on two, with the years (`1840-1941`, `b. 1840`) on a smaller `.fan-years` line under it. A qualified date keeps its meaning in short form, on the fan and the family chart alike: `bef. 1920`, `aft. 1920`, `abt. 1850`, `1850s` for a decade, `1918–1920` for a range (with a range on either side the line spells out `b. 1918–1920, d. 1990`, so a range never reads as a birth and a death). A long years line shrinks toward the 8px floor before it is left off; the tooltip always has it. The outer rings, where a curved line would be too short, are thicker and run the name and years outward along the radius, upright on both sides. Each line is sized to fit its own cell, and that size ships as an SVG `font-size` attribute on the text. To change the default size, set a font-size on `.fan-chart` (it is inherited, and a label's own attribute still wins). Never set it on `.fan-label` or `.fan-years`, which would flatten every label to one size and clip the long names. An ancestor who fills two places (cousins married) gets `.fan-seg-repeat` on both cells: the same `--branch-N` colour (numbered by lowest slot), a dashed ink edge and a lettered `.fan-repeat-mark` badge, so colour is never the only signal; the tooltip adds "Also no. 12 on this chart", and the higher slot adds where their ancestors are drawn. Cells on the straight father's-father or mother's-mother line carry `.fan-line-paternal` / `.fan-line-maternal` (only when each step's sex is recorded), and three `.fan-mode` radio buttons placed before `.chart-body` fade the rest with no script. Their labels are plain words, the chosen one bold and underlined; they are hidden in print, which keeps the chosen view. In a shared site a living adult's cell is a neutral `.fan-seg-private` reading "Private" (`.fan-label-private`), with no tooltip or link. Rendered server-side as inline SVG, so it prints cleanly; once opened, `fha-tree.js`'s `wrapStatic()` adds pan and zoom.
- **Pedigree and family chart** (`.pedigree`, `.ped-node`, `.ped-link`): a static, server-rendered SVG box chart (children | subject + spouse(s) | ancestor generations, stepping right). Boxes have 6px corners and a grey outline on `--surface`; the subject's box has a 2px ink outline and a bold name. It is the Charts page's view without script (`charts.html`, `.pedigree-home`), at a configurable depth. An unresearched ancestor slot with a known child draws a faint dashed `.ped-empty` "Unknown" placeholder; in a shared site a living adult ancestor draws a `.tree-card-private` card reading "Private" (no name, dates, link or line tint) and a living person not known to be an adult is left out. The family chart page also tints each ancestor card's left edge by paternal (`.ped-branch-1`) or maternal (`.ped-branch-2`) line, using the same `--branch-1`/`--branch-2` tokens as the fan chart and family tree, recovered from Ahnentafel parity with no extra data. It shows the hub's own siblings (`.ped-sibling`) stacked above the subject in one lightly dotted `.ped-link-sibling` group. No JavaScript is required; `fha-tree.js`'s `wrapStatic()` adds the family tree's pan and zoom viewport on top for a deep chart.
- **Charts page** (`charts.html`, `.chart-page`, `svg.family-chart`, `vendor/fha-charts.js`): the fan, pedigree and descendants in one style. A person is a tree box (`.chart-node`, 6px corners on `--surface`, a grey outline); with "Shade by branch" the father's side is `--tree-blue` and the mother's `--tree-lilac` (`.chart-side-1`, `.chart-side-2`), the only place those two colours appear besides the family trees. The start person has a 2px ink outline, or is the ink hub of the fan with the name in the paper colour. A Private card is blank paper with "Private" in muted small capitals; a parent not recorded is a dashed outline (`.chart-empty`); a line resting on weak proof is faded with a dashed outline (`.chart-weak`) and an unsourced guess dotted and italic (`.chart-guess`). The selected box has a red outline, and the line above the chart (`.chart-selection`) sits on the thick rule. The chart type, orientation and the Print, Save PDF, Save picture and Save SVG links are plain underlined words (`.chart-word`, `.chart-link`), the chosen one bold. The print preview draws an outline of the paper (`.chart-preview`), its proportions from `data-paper` and `data-orient` on the page, with the title, legend, archive name and date printed in small type on a hairline under the chart (`.chart-print-head`); the same pair names an `@page` in print.
- **Relationship page** (`related.html`, `.relate-page`, `svg.family-chart.chart-relate`, `vendor/fha-relate.js`): two pickers with "Swap" and "Add a third person" as underlined words, the answer in serif at 26px (`.relate-words`, the relationship in bold), a hedge or note in muted italic, and every blood line as a numbered list (`.relate-routes`) with "Show in the tree". The tree is the Charts page's boxes in generation rows with no fill behind them: the chosen people outlined in ink, a husband and wife side by side on one line with their children's line dropping from between them (two parents with no marriage recorded stand side by side with no line between them, each with its own line down), a tie that is not by birth dashed (`.chart-line-other`), a Private card blank with "Private". Each named box is a link; hover and focus outline it in red. The relationship line on a person page ends in a small "See how" link (`.kin-see-how`).
- **Family map** (`.map-layout`, `.map-land`, `.map-pin`, `.map-label`, `.map-panel`, `.map-journey`, `.map-years`): `map.html`, drawn by `vendor/fha-map.js` from a world outline that ships with the site, so it works offline. Land is `--surface-sunken` with `--rule-strong` borders; a pin is a red `--accent` dot that names its place and count in text, so colour is never the only cue. Each person's moves are faint `--muted` lines, and the one being followed turns `--accent` with numbered stops (`.map-stop-number`) and an arrow on each move. The year slider (`.map-years`) hides what is later than its year (`.is-later`) and always writes the year beside it. All colours come from tokens, so `custom.css` retints the map.

The home page's chart sits in a native `<details>` section (`details.chart`) whose title is a 26px serif heading, with "Save as a picture (PNG)" and "Save as a drawing (SVG)" under it (`vendor/fha-save-chart.js`), as two underlined words. Pictures of people are left out of the saved file, and so are links and page data; a private card stays "Private". The saved chart is the whole chart, not the zoomed view, on the white sheet it sits on. On a dark screen the chart is copied in the print colours (the page is marked `data-fha-light` while it is copied, and unmarked before anything is drawn), so a saved picture is always white paper with dark ink, ready to print.

---

## The family tree

Explorer nodes read like **index entries**: a bottom hairline, the name in Playfair Display with the **branch category shown as a coloured underline**. The branch colour is driven by a `data-branch="1".."7"` attribute mapping to `--branch-1..7`, so the whole categorical scheme lives in one place.

Each node (200×64) also carries a **small fixed-size portrait square** (`.fha-portrait`, 38px) to the left of the name: the person's `profile_photo` if set, otherwise a **monogram placeholder** (`.fha-portrait-empty`, their initial). The portrait size is locked so it never changes the card geometry; the name **wraps to two lines** (clamped) so ordinary full names fit without truncating. A person with no page gets a dotted name underline. See Portraits under Genealogy patterns.

**Edge kinds** are told apart by **dash pattern** (legible in print and for colourblind viewers), not by colour alone:

| Kind | Line | Meaning | Class |
|---|---|---|---|
| Genetic | solid | parent and child by blood | `.fha-tree-edge` |
| Legal | long dash | adoptive / step / foster / guardian / in-law | `.fha-tree-edge-legal` |
| Other | dotted | friend / coworker / associate (affiliations) | `.fha-tree-edge-other` |

A tie rated low is drawn thin and dash-dot (`.fha-tree-edge-weak`), and a person linked to the subject only through one is faded to about half strength with a dotted outline (`.fha-node-weak` on the explorer, `.ped-weak` on the family chart, `.fan-seg-weak` on the fan). The broken outline is there so the cue does not rest on fading alone. A key line (`.fha-weak-key`, `.fan-key`) under the chart says what it means.

**Couples.** In the explorer a husband and wife stand side by side, joined by a short line (`.fha-tree-couple`); their children hang from the middle of it. A person's later marriages sit to their right, each spouse joined to them by a dotted line (`.fha-tree-couple-later`, the explorer's version of the family chart's `ped-link-later`). A person met a second time is a smaller dashed card (`.fha-node-repeat`) whose button (`.fha-repeat-link`) reads "Already in the tree: go there"; a husband or wife also drawn elsewhere carries the same link (`.fha-also-shown`). On the shared site a living adult is a `.fha-node-private` card: "Private" in small capitals, a blank portrait, no line colour.

The stylesheet also keeps `.fha-tree-edge-social` as an alias for `-legal`. The legal/other split is a drawing distinction: the data model (SPEC §12.2) numbers only genetic parent edges into the pedigree and marks the rest, and "other" overlaps the affiliations model.

---

## Dark mode

The site follows the reader's device: on a device set to dark, the same page appears in the dark values in the Colour table. Only colour tokens change (`@media (prefers-color-scheme: dark)` in `styles.css` section 2), so nothing moves. The drawn symbols, which carry their own colours, are adjusted with a CSS filter instead (see Symbols). There is no switch on the page.

The dark values are set on `html:root`, one step stronger than a plain `:root`. So a colour set in `custom.css` the usual way (`:root { … }`) changes the light page only, and dark mode stays readable: a cream page or a dark green link chosen for white paper never ends up behind light dark-mode text. To choose a colour for dark screens as well, `custom.css` repeats the media query with the same selector, `@media (prefers-color-scheme: dark) { html:root { … } }` (see Customizing). Printing sets white paper and black ink the same way, whatever the screen's theme, and an owner's print colour goes in `@media print { html:root { … } }`. Every colour token is named in the dark block, including those that only point at another (`--link`, `--branch-1..7`), so none of an owner's light colours carries into dark mode.

---

## Print

Every site page has print styles (`styles.css` section 10), so a relative can print a page and get the page. Paper is white with black ink whatever the screen's theme. The banner, menu, search box, zoom buttons, save buttons and every other control are left off the paper, and so are the workbench's bar and its edit and add links. The sheet runs the full width of the paper, and links print as plain black text. Charts and lists folded shut on screen are opened for the printer (the calendar's whole year prints under its "All months" heading), and a chart zoomed or dragged on screen prints whole (`vendor/fha-site.js` does both, then puts the page back). Colours that carry meaning, such as the branch colours on the family chart, print. A census household's table wraps its columns to fit the paper. Links and notes that only work on a screen stay off it too: "See all 46 photos", the "who shares records" bubbles, the note on how solid a fact's labels are, and the skip link. A line at the foot says which site the page was printed from. Single-file views (`view.css`) print on white with the private banner kept, so a printed copy left on a table still says it is private.

---

## Accessibility floor

Do not regress these:

- **AA contrast** for every text token on the sheet, in both modes. Re-measure after any palette change rather than judging by eye. Current values on white: `--muted` 5.8:1, `--accent` 6.5:1, `--status-accepted-fg` 5.0:1, `--ink` far above. On the dark sheet: `--muted` 7.1:1, `--accent` 7.9:1.
- **Distinguish by more than colour.** Links are underlined and tree edges use dash patterns. Statuses carry a word as well as a hue, tree boxes carry a name, and every icon has a word beside it.
- `:focus-visible` styling, the `.visually-hidden` utility and `font-display: swap` stay.
- Self-hosted fonts, latin **and** latin-ext subsets, so European names keep their diacritics (Wróblewska, Šerban, Ólafur). Any replacement face is fetched, subset to the same unicode ranges, dropped into `design/fonts/` the same way, and its licence added to `design/fonts/licenses/` with a line in that folder's README.

---

## Customizing

Put overrides in `custom.css` (`.fha/design/custom.css` in an installed archive; linked after `styles.css`, so it wins). Most restyles are a few tokens:

```css
:root {
  --page:   #eef1f4;                                /* cooler grey behind the page */
  --accent: #3e4a3a;                                /* bottle-green links          */
  --font-serif: "Iowan Old Style", Georgia, serif;  /* your own heading face       */
}
@media (prefers-color-scheme: dark) {
  html:root { --accent: #9fc29a; }                      /* the same green, for dark    */
}

h2 { font-weight: 900; }                            /* reach past tokens if needed */
```

The archive's **name** (masthead and page titles) is not a CSS concern. Set it in `fha.yaml` under `site:` as `archive_name:` (a top-level `archive_name:` is also read); it defaults to "Family History Archive". `docs/CUSTOMIZING_SITE.md` covers the other `site:` settings.

---

## Do and don't

**Do:** keep one red accent; put a small heading on the thick rule and divide its rows with light rules; let space and a large heading separate sections; build controls from the shared parts, one version of each; put a word beside every icon, or make the word the icon button's name; name things plainly.

**Don't:** add stamps, filled badges, drop shadows, gradients or monospace labels, or a pill that is not a control; draw a second version of a shared part; round anything but image cards, controls and tree boxes; add a second accent or spread the chart colours across the interface; set small labels in letterspaced capitals; draw an icon with no word beside it (an icon button's word is its name and tooltip) or pull in an icon library; load web fonts from a CDN, add a JavaScript framework or a build step; or write copy that describes the design's own "warmth."

**Not part of this design:** square corners on everything; a thick-and-thin double rule under the masthead; a heavy rule under every section heading; small uppercase letterspaced labels on table headers and notes; a paper-coloured page with a brown accent; the Fraunces and Literata faces; a ban on icons. An agent or contributor working from an older copy of this guide may meet any of them; none belongs back.
