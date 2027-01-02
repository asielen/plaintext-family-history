# Customizing your family site

`fha site` turns your archive into a website you can open in any browser, put on a USB stick or give to a relative. This guide covers making it your family's site (its name, its welcome, its look) without breaking anything.

## Edit the source files, not the web pages

The site is **built from your archive every time you run `fha site`.** The tool reads your records and a few settings files and writes the web pages, the same way each time. Plain `fha site` rewrites only the pages your changes reach; `fha site --full` writes every page from scratch. Either way the same files give the same site. That's why you can rebuild it safely after any change, and why you never edit the web pages themselves.

> If you open one of the generated `.html` files and change it by hand, your change disappears when the page is next built. The tool makes every page from your files and never reads what was there before; a folder with a hand-edited page gets every page built again.

To customize the site, change the **source**: the few plain files below that the tool reads. Change one, run `fha site`, and the new pages include your change every time.

Not sure which file a part of a page comes from? Ask the site itself: `fha site trace persons/p-0f3a9c.html "a few words from the page"` names the file and line the words are written in (or the fact and the record behind it), and ends with the command or file to change. `fha site trace p-0f3a9c` on its own lists every part of that person's page and what each is made from. It only reads; it changes nothing.

If you've already edited a page by hand and want to keep the change, see [Keeping a change you made to a page](#keeping-a-change-you-made-to-a-page) at the end.

## What you can change, and where

There are six places. All are plain files you edit in a normal text editor (Notepad or TextEdit, not Word), or ask the assistant to edit for you.

### 1. The homepage welcome: `notes/home.md`

Your archive comes with a `notes/home.md` file holding one starter sentence. Rewrite it in your own words: who the archive is for, where the family comes from, what a visitor is looking at. It's ordinary Markdown, so you can use headings, links and paragraphs, and you can put a **photo** in the text (see below). Whatever you write here appears on the homepage under the title, beside the featured ancestor, photo and all. A few paragraphs fill that column nicely; with only a line or two the featured ancestor's picture is shown a little smaller so the two sides still end together. The page's title is already above it, so it needs no heading of its own, and a photo in it shows at about half the column's width beside your words. An older `home.md` may link to parts of the homepage that are now pages of their own, such as `[family tree](#tree)`, `[people](#people)` or `[sources](#sources)`. Those links go nowhere now; `fha site` and `fha lint` say which ones, and you point them at `charts.html`, `people.html` or `sources.html` instead.

You can change the words from the command line instead of opening the file: `fha site home --show` prints them, `fha site home --text "Welcome to the Hartley family archive."` replaces them, and `fha site home --file welcome.txt` takes them from a text file. Add `--dry-run` to see what would change first. Each change prints the old words and the command that puts them back.

The assistant can draft or polish it with you. It's the first thing a visitor reads, so put it in your own voice.

### 2. The name and the homepage banner: `fha.yaml`

Your archive's settings file, `fha.yaml`, holds the site's name and the banner across the top of the homepage. You can change a setting without opening the file. Ask the assistant, or type it yourself:

```
fha site set hero.focus "center 30%"
fha site set calendar true
fha site unset calendar
fha site set --list
```

`fha site set` checks the name and the value before it writes anything. If you misspell a name it says which one you probably meant ("Did you mean `fan_degrees`?"), and it refuses a value the site would ignore, such as a fan of 90 degrees. It leaves every note and blank line in your file where it was, and it tells you what the setting was before, with the one command that puts it back. Add `--dry-run` to see the change without making it. `fha site unset` takes a setting out, and the site goes back to its own choice. `fha site set --list` shows every setting, its value now, and what it does. Neither command builds the site: run `fha index`, then `fha site`, afterwards to see the change. When a full build (`fha site --full`, or the first one) leaves out the family map, the calendar, the statistics, the "What's new" page or the questions page, `fha site` says so at the end under "Pages not built", with one line for each and the command that brings it, such as `fha site set statistics true`. The map has no setting: it appears once an accepted fact is at a place with a map position, and until then every build that changes the site says so. These lines are only for your information, so you can leave any of the pages off. `fha lint` also tells you about a name in `fha.yaml` that the site does not read.

You can still edit `fha.yaml` like any text file. This is what the settings look like there:

```yaml
site:
  archive_name: "The Hartley Family Archive"   # the name shown across the top of every page
  hero:
    title: "The Hartley and Bradford families"  # the homepage's big title; without it, the archive's name is
    tagline: "Six generations in Breton County, Ohio, 1798 to today"
    image: s-ea61339378          # a photo to feature in the banner (by its source ID)
    focus: center 30%            # which part of that photo stays in view (optional)
    portrait_size: medium        # how big the featured ancestor's picture is: small, medium or large
  home:
    sections: [this-week, home-stories, family-lines, family-trees, places, own-pages, recently-added]
    headings:
      places: "Where they lived"         # your own words for a section's heading
  home_person: p-de957bcda1            # who the family tree chart is centered on
  home_pedigree_generations: 5         # generations in the family chart shown without JavaScript
  featured_person: p-de957bcda1        # the "Featured ancestor" on the homepage (none unless you set it)
  fan_degrees: 180                     # how far the Charts page's fan opens: 180, 270 or 360
  fan_generations: 5                   # how many generations the Charts page opens on (3 to 6)
  picture_workers: auto                # how many web pictures to make at once
  completeness_rings: true             # changes nothing on the shared site; the ring is in your workbench
  calendar: true                       # "This week in the family" on the homepage, and the family calendar
  calendar_box_years: 150              # how many years back the calendar's day squares go (0 for no limit)
  questions_page: true                 # a "Questions for the family" page
  search: true                         # the search box on every page (on unless set to false)
  contact_email: me@example.com        # "Tell me what you know" links on the Questions and Records differ pages
  ancestry_tree: "382013742308"        # your Ancestry tree's number, for the "Elsewhere" links
  base_path: /family/                  # only if the site lives in a folder of its web address
  whats_new: true                      # a "What's new" page for relatives who come back (off unless set to true)
  surname_pages: true                  # a page for each family name (on unless set to false)
  statistics: true                     # a "Family statistics" page (off unless set to true)
  timeline_record_pictures: true       # a record's small scan, or drawn tag, on its timeline line (off unless set to true)
  photos: marked                       # which other photos the shareable site shows: marked or all
  albums: [Reunions, The Farm]         # the photo albums the shareable site shows
```

- **`archive_name`** is the title at the top of every page ("Family History Archive" unless you set it).
- **`hero`** is the welcome at the top of the homepage: a photo across the top as a banner, then on the page your family line above the site's name (the `title`, such as "The Hartley and Bradford families") and one sentence under it (the `tagline`). Leave any of them out and that part is left off. `hero` can also be just the photo (`hero: s-ea61339378`), and a photo the build cannot find or publish leaves the homepage with no banner photo, which the build tells you. The shareable site usually makes two copies of the banner photo, a full one for computer screens and a smaller one for phones (a very long and thin, an upright or a small photo gets just one), and asks for it only after the page's words, so a relative on a slow phone line can start reading before the photo arrives. Your own photo is never changed. A photo at least 1200 pixels wide fills a wide screen best. The photo is the top of the white page, from edge to edge, as tall as its shape allows up to about a third of the screen; a tall photo is trimmed to fit. `focus` says which part to keep in view when it is trimmed, the way a picture framer would: `center 30%` keeps the part 30% of the way down, `center top` the top, `left center` the left side. Leave it out and the middle stays in view. A photo taller than wide would show only a thin slice across a computer screen, so it is shown whole instead, narrower and centred, and the build tells you so; a photo wider than tall fills the top best. `portrait_size` sets how wide the featured ancestor's picture stands beside the title: `small`, `medium` (the default) or `large`. The picture keeps its own shape, so a tall studio portrait shows the whole head and shoulders; only a very tall or very wide one is trimmed, around the faces marked on it.
- **`home`** sets what comes under the welcome on the homepage. `sections` is the order; leave a name out and that section is not shown. `headings` gives a section your own words. The names, with the heading each has unless you change it:
  - `this-week`: "This week in the family" (on the family site only with `calendar` on)
  - `home-stories`: "A story"
  - `family-lines`: "Explore a family line"
  - `family-trees`: "Explore the family trees"
  - `places`: "Explore the places"
  - `own-pages`: "More pages", the cards of pages you added yourself
  - `recently-added`: "Recently added"

  From the command line: `fha site set home.sections "this-week, family-lines, places"` and `fha site set home.headings.places "Where they lived"`. To go back to all of them in the usual order: `fha site unset home.sections`. The welcome always comes first. This week and the story stand with it when you list them before the others: on a wide screen with no featured ancestor, the first of the two is at the right and the second under your words. Lower down, each takes the width of the page. A section with nothing to show is left out even when it is listed. Leaving a section out only takes it off the homepage: the places, the charts and the calendar keep their own pages. If your welcome words link to a section you left out, the site shows those words with no link, and the build tells you. Your workbench's homepage follows the same settings.
- **`home_person`** chooses who the Charts page (linked from "Explore the family trees" on the homepage) opens on. It also decides whose relative each person's page says they are ("Thomas Hartley's great-grandmother"), next to their number in the family numbering when they are a direct ancestor. That number counts from the same person, so it matches your folders when the home person is your root person. If the home person is still living, the shareable version names their nearest ancestor who has died instead, and counts from them. Leave it out and the site uses the "root person" you named when you set up the archive. If that person is still living, the shareable version still starts with them, on a card that just says "Private". Relatives see both sides of the family behind it. Living adults in the chart show the same way, with no name, dates or photo, and living children are left out entirely. A living person counts as an adult when they have a child in the archive, or when their recorded birth was 18 or more years ago. If the archive can't tell that the home person is an adult, the chart starts with their nearest ancestor who has died instead. People who have died show in full.
- **`home_pedigree_generations`** sets how many generations of ancestors the family chart shows (5 by default: parents, grandparents, great-grandparents and two more; at most 8). That chart is what the Charts page shows when a visitor's browser has JavaScript turned off, and what prints from it then; with JavaScript the Charts page draws its own charts, 3 to 6 generations deep, from `fan_generations`. In the family chart you can click any ancestor's card to open their page. Everyone the shared site may show has a page, even an ancestor known only by a name and a family tie; a living or private person shows as "Private" with no link.
- **`featured_person`** (optional) is the person in the homepage's "Featured ancestor" box: their portrait, their years and the one-line `summary:` from their record. Leave it out and the homepage has no featured ancestor: nothing on the homepage depends on who your root person or home person is. Someone living, someone you marked private, or someone who has no page of their own yet is never featured: the build says so and the homepage has no featured ancestor.
- **`featured_article_min_words`** is not used now. The homepage no longer features a newspaper article; the family calendar lists the articles printed on each day (see `calendar`). An older fha.yaml that sets it still reads.
- **`fan_degrees`** and **`fan_generations`** shape the Charts page. `fan_degrees` sets how far its fan opens: 180 (the default) is a half circle, and 270 or 360 suit a poster. `fan_generations` sets how many generations the fan and the pedigree open on (1 to 6, 5 unless you set it; below 3 opens on 3). Descendants opens on 3, and so does every chart on a phone. A visitor can still choose 3 to 6.
- **`picture_workers`** is how many web-sized photo copies the site makes at once. The first build of a large archive spends most of its time on those copies, so by default it makes several at a time, as many as your computer's processors and free memory allow. You can leave this out. Set it to `1` to make them one at a time (slower, but easier on an older computer); the site comes out the same either way.
- **`completeness_rings`** changes nothing on the family site, and the build says so once if it is set. The "how well documented" ring (a birth record, the censuses they lived through, their parents, their marriage records, and a death or burial) is shown on every person's page in your workbench (`fha serve`), never on the shared site.
- **`calendar`** (off unless set to `true`) adds "This week in the family" to the homepage: the births, baptisms, marriages, deaths, burials and arrivals recorded to the month or the day, each name linked to that person's page. The home page lists five dates from the week around today (three days before to seven days after): today's first, then the nearest days, and the most recent years first within a day, so a relative sees people they may have known. Dates older than `calendar_box_years` show only when there are not five newer ones. The visitor's browser chooses them. Under them, "Explore the family calendar" opens the month's page at today, or at the nearest day with something on it, and when your newspaper records are dated to the day, a line such as "26 newspaper articles were printed in this week" opens it at the nearest day with an article; a visitor whose browser runs no scripts sees only a link to the whole year. It stands near the top of the page, beside your welcome on a computer and under it on a phone. It uses accepted facts only, and leaves out a living person's own birth, marriage or death, anything naming a private person, and anything resting on a private record. A grandfather's death stays when his living son reported it; the son is not named. It also builds the family calendar, which opens on today's month: a wall-calendar grid with every event listed day by day under it, newest first, and links to the other months and to a page of all twelve. The grid is laid out for whatever year you are looking at (this one unless you step to another), so the site does not need rebuilding each January. "Ancestors of" takes a name and leaves only that person and the people they descend from, on screen and on paper. The squares of the grid show birthdays and wedding anniversaries of the last 150 years, newest first and up to four a day, each with a small drawing for a birth or a wedding. Clicking a day opens it in the list, where the deaths, baptisms, burials, arrivals and older events are. When a newspaper record is dated to the day, that day in the list (in any year's calendar) ends with a line such as "2 newspaper articles printed on 31 December", which opens to show the paper, the year and a link to each record, and a small newspaper in the day's square leads there. Some articles are left out, here and from the home page's count: private records, and any that name a living or private person. A month page can be printed, without the newspaper articles. It has each ancestor's portrait photo beside their name when you have chosen one (`profile_photo:`), or else the person's face cut from a photo where it is named (a group photo, only when nobody living is in it; the page says "From a group photo"); it follows the same rules, so nobody living or private is named on it (a portrait you chose shows even if someone living is in the photo; the build warns) and it never says how many events were left off. The private workbench (`fha serve`) shows "This week in the family" on its home page instead, living relatives included.
- **`calendar_box_years`** (150 unless you set it) is how many years back the squares of the family calendar go, counted back from the year the calendar is showing. "This week in the family" on the homepage takes its dates from the same years first. With 150, the calendar for 2026 shows birthdays and wedding anniversaries from 1876 on in its squares. A smaller number suits a large tree whose squares are still full; `0` shows them however old they are. Left blank it is 150. The list under the grid has every event whatever you set: `fha site set calendar_box_years 100`.
- **`questions_page`** (off unless set to `true`) adds a "Questions for the family" page to the shareable site, so relatives can see what you are still trying to find out. Only the questions you mark yourself appear: add the line `- share: family` to a question that is still open. The page shows the question's heading and who it is about, never your guess, your reasons, your notes, who you mean to ask (`ask:`) or how much it matters to you (`priority:`). A question is left off if it is about someone living, someone whose living status is unknown, or someone you marked private; an ancestor who has died and has no page of their own yet is named in plain words. Each question left off gets one note when you build, saying which and why; it is only a note, so the build still finishes without a warning. The menu shows "Questions" only when at least one question is on the page.
- **`search`** (on unless set to `false`) puts a search box at the top of every page, the homepage included (beside the menu on a computer, above it on a phone), that suggests people, places, records and events as you type. It forgives the usual spelling differences in old records (Kowalski, Kowalsky), finds a woman by her married name, and finds people by the work their page says they did ("bookkeeper"). Nicknames and near spellings ("Tom" for Thomas, "Hartly") come below the exact matches, under "Close matches". It only knows what the site already shows: nobody living, nothing private. It works from a USB stick with no internet. Turned off, the box goes, and so do the name box on the People page and the person and place boxes on the Sources page; the People page then lists family names only, and the Sources page still filters by type and decade.
- **`contact_email`** (optional) puts a "Tell me what you know" link under each question on the Questions page and each person on the "Where the records differ" page of the shareable site. Person pages and photo pages never ask the reader for anything: they show what is known. It opens an email to this address with the person's name and record number filled in, and a few questions to answer. Anyone who has a copy of the site can read the address, and spammers collect addresses from public web pages. Use a separate address made for this (a free one is fine), not your everyday one, and expect to see it exposed once the site is shared. The private preview and the workbench don't show the link. When a relative writes back, save the reply into your `inbox` folder as a `.notes.md` file (and put any photo they attached beside it) and process it like any other note.
- **`ancestry_tree`** (optional) is the number of your family tree on Ancestry: the digits after `/tree/` in the address when you open the tree there. A person's page links to their own page on WikiTree, FamilySearch, Find a Grave and Ancestry under "Elsewhere", from the ids in their record's `external_ids:` lines. An Ancestry person can only be opened with the tree they are in, so a capture from an Ancestry person page writes both numbers (`ancestry: "382013742308/192837465"`). An id that is the person's number alone (older captures kept only that) links the tree of the Ancestry page it was captured from, when a record still holds that page's address, and otherwise this tree. Leave it out and those people get no Ancestry link; a value that is not a number warns when you build.
- **`base_path`** (optional) is only for a site that lives in a folder of its web address, such as `https://you.github.io/family/`. Give that folder (`/family/`). A mistyped address on your site then shows the site's own "Page not found" page with the menu and search, and its links go to the right folder with no further help. Leave it out for a site at the top of its address, or if you open the site from a folder on your computer. Without it, the "Page not found" page still finds its folder when the host lets it ask (it looks for the site's stylesheet), so the setting is the answer for a visitor with scripts off.
- **`whats_new`** (off unless set to `true`) adds a "What's new" page, linked from the homepage, that lists what was added, month by month, using the date each fact was accepted, so relatives who come back can see what is new. It lists new facts by person, people who got a page, new records and your dated discoveries, newest month first, up to the last twelve months. With it on, the homepage's "Recently added" list also says the month each item was added, unless they were all added in the same month; with it off, that list names the items without the month. It lists only what the shareable site already shows: nothing about a living person, a private record or a fact you marked private, and no count of what was left out.
- **`surname_pages`** (on unless set to `false`) gives each family name its own page, reached from the People page: the people who carried it in order of birth, a married woman as "Edith Louise (Hartley) Bradford" and each with where they were born, from the first year to the last, the places they are most often found, and the records that mention them. A Polish or Czech feminine form (Kowalska, Nováková) shares the page of the masculine form when that form is on the site too. A name only living or private people carry gets no page, and no page says how many people are left out. Turned off, the homepage has no "Explore a family line" either, since each line opens its name's page.
- **`photos`** and **`albums`** decide which photos the shareable site shows, beyond your records' own photos. See "Which photos the family site shows" below. `fha site set albums "Reunions, The Farm"` takes album names separated by commas, so an album whose own name has a comma in it has to be written in `fha.yaml` by hand.
- **`statistics`** (off unless set to `true`) adds a "Family statistics" page, linked from the homepage. It starts with the record holders (the longest life, the oldest parent, the largest family, the year most of the family were alive, the most common birthday, and the day and month most weddings fell on), then a chart of every day of the year showing how many birthdays fall on it, and weddings by day of the week and by month. It also shows how many of the family were alive in each year and, for every fifty years, how long they lived, how many died before age 5 or reached 80 (these only for years long enough ago that everyone born then would be 90), how old they were when they married and when their children were born, and how many children families had. A section on couples gives the years between their ages, how long marriages lasted and how many married more than once, and two of the record cards name the longest marriage and the widest age gap. After the commonest first names and surnames come the names of each half-century, how many children were named for a parent, and how many records you have from each decade. When the family calendar is also on, each day on the birthday chart that has something on the calendar links to it. It uses the middle figure (the median), not an average, so one very long life doesn't skew it, and it counts only dates known to within a couple of years. A part with too few people to say anything is left off, and a single line of a table may read "Too few to say." Living relatives and anyone you marked private are never counted, even in the private preview.
- **`timeline_record_pictures`** (off unless set to `true`) puts a small picture of a record's scan right after the words of the line on a person's timeline that the record supports, so a relative can see the census page or the certificate behind a date at a glance. A record with no scan the site may show gets its small drawn tag there instead, the same tag its row in Records shows. Each record shows once, on the first line it supports. It is a trial: try it and leave it on if you like it. The person page's Records list shows the same small pictures whatever you set.

The photo you name in `image` gets a web-sized copy with its hidden location and camera data removed. Because you chose it, it goes on the shareable version even if it shows someone living or comes from a private record; the build warns you when it does, so you can pick another.

### 3. The look: `.fha/design/custom.css`

**The quick way: the dials.** You do not have to write any CSS to change the common things. One command changes each of them and says what it did:

```
fha site look text-size larger
fha site look page "#f5efe0"
fha site look accent "#3e4a3a" --dark "#9fc29a"
fha site look portrait-size large
fha site look --list
fha site look --reset text-size
```

The dials are `page` (the colour behind the page), `paper` (the page itself), `ink` (the words), `accent` (links and pins), `links` (links alone), `heading-font` and `body-font` (the two typefaces), `text-size`, `spacing`, `portrait-size` (the portrait on a person's page) and `tile-size` (the picture tiles on lists of people and records; a photo gallery keeps its own Small, Medium and Large buttons). A size can be a word, like `larger`, or a number, like `120%` or `11rem`; `fha site look --list` shows what each one accepts and what it is set to now. A colour can be a code like `#f5efe0` or a plain name like `ivory`. Add `--dark` with a second colour for people whose phone or computer is set to dark mode; without it, dark screens keep the design's own dark colours, and the command tells you so. If your colours would be hard to read together, the command says so, but it still makes the change.

Every change prints what it replaced and the exact command that puts it back, and `fha site look --reset` with no name puts every dial back. The command only edits `custom.css` and never builds the site. Add `--dry-run` to see the change without making it. It keeps the dials in a short block at the very top of the file, marked with `fha:look`. Do not edit inside the block. Anything you write below it is yours, is never touched, and wins over the dials. A dial change is a quick build: run `fha site` and it shows up in about the time of any small change.

For anything the dials do not cover, write CSS below the block, as described next.

If you (or a helper) know a little CSS, one stylesheet restyles the **entire** site (colours, fonts, spacing, every page and the family tree) from one file. Most changes are a line or two:

```css
:root {
  --page:   #eef1f4;    /* the grey behind the white page */
  --accent: #3e4a3a;    /* bottle-green links             */
}
```

You don't need to touch this file to have a good-looking site. It comes with a complete design: a white page topped by your banner photograph, an italic serif title, black text and red links, in Playfair Display and Lato, which ship with the site so it looks the same with no internet (see [`DESIGN.md`](https://github.com/asielen/plaintext-family-history/blob/master/docs/DESIGN.md) if you're curious). `custom.css` is for when you want to change it. It's loaded last, so whatever you put here takes priority.

The names you can change are listed in DESIGN.md under "Tokens". The main ones: `--paper` is the white page itself, `--page` the grey around it, `--ink` the text, `--accent` the links, and `--font-serif` and `--font-sans` the two typefaces (headings and stories, then facts and lists).

**Dark screens.** On a phone or computer set to dark mode, the site turns dark by itself, and your colours from `:root { … }` are set aside there so the page stays readable. To pick a colour for dark screens too, add a second block like this one, with `html:root` (not `:root`) inside it:

```css
@media (prefers-color-scheme: dark) {
  html:root { --accent: #9fc29a; }   /* a lighter green for dark screens */
}
```

**If your `custom.css` already sets things.** Colours set with `--paper`, `--accent`, `--ink`, `--muted` and the other names in DESIGN.md work as they say. `--paper` is the white page itself, so a cream `--paper` gives a cream page (on light screens; dark mode keeps its own dark page). A printed page always comes out on white paper with black ink; to change a printed colour, put it in `@media print { html:root { … } }`, with `html:root` as for dark screens. A rule that names a typeface the site does not ship (Fraunces or Literata, for example) falls back to Georgia unless that font is installed on the reader's computer; set `--font-serif` and `--font-sans` instead.

**Where to find it.** In an archive set up with `fha install`, the site design lives in the hidden `.fha/` folder with the tools, so the file is `.fha/design/custom.css`. (An archive whose tools sit at the top level instead has it at `design/custom.css`.) An update never overwrites it.

- **Mac / Linux:** the leading dot makes `.fha` hidden. In Finder, press `Cmd-Shift-.` to show hidden folders (press it again to hide them), or use *Go*, then *Go to Folder…*, and paste the path.
- **Windows:** `fha install` marks the folder hidden, so tick *Hidden items* on the *View* tab in File Explorer to see it. On some drives (a USB stick or a network folder) the hidden mark doesn't stick and the folder is visible anyway; that's fine.

Or ask your assistant to open the stylesheet for you.

**More than one file.** If you would rather keep your changes in separate pieces (one for colours, one for the printed page, say), put each piece in its own file ending in `.css` in a folder called `css` beside `custom.css`: `.fha/design/css/`. Create the folder if it is not there. Every build copies those files into the site and every page uses them, after `custom.css`, in the order of their file names. To control the order, start the names with numbers: `1-colours.css`, then `2-print.css`. Delete a file and its changes are gone from the next build. An update never touches this folder either.

**Pointing a rule at one part of a page.** Every page says what it is, and every part of a page that has its own heading has a name that stays the same after an update. The page's `<body>` is `class="page page-person"` on a person's page, `page-source` on a source, `page-place`, `page-event`, `page-photo`, `page-family`, `page-story`, `page-home` and so on, and on a page that is one record's it also carries that record's ID (`id="p-0f3a9c"`), so a rule can aim at one person. A part is a `<section>` with the name as its id and as a class, `section-` and the name, and its heading has the class `section-heading`. The life map on a person's page is `section-life-map`:

```css
.page-person .section-life-map { display: none; }          /* no map on person pages */
#p-0f3a9c .section-friends { display: none; }              /* no friends list on this one person */
.page-place .section-heading { font-size: 1.4rem; }        /* smaller headings on place pages */
.page-source .section-says { background: #f7f2e4; }        /* a tint behind "What this record says" */
```

The whole list is the table "Section names" in TOOLING 12 (`TOOLING.md`, or `docs/TOOLING.md` in an installed archive); the ones you will use most are `key-facts`, `timeline`, `life-story`, `photos`, `stories`, `family`, `friends` and `records` on a person's page (`photos`, `stories` and `records` are also on place and event pages), and `says`, `people-named` and `transcription` on a source. Hiding a part with CSS only hides it on screen; the words are still in the page. Where a part had a class of its own before it was given a name, that class stays beside the new ones for one release, so a rule you wrote earlier keeps working; move it to the new name in that time.

**When an update renames a part.** A rule you wrote against a part of a page keeps working only while that name does. After `fha update-tools`, and whenever you run `fha lint`, each rule in `custom.css` (below the block the dials write) or in a file in `css` that names a class or an id the site no longer writes is listed with its file and line, and with the new name when there is one: "custom.css line 14: `.section-lifemap` matches nothing on the site any more. The section is now called `section-life-map`." A part's old class still works for one release, and the list says "will stop matching after the next release" about it; move the rule to the new name in that time. The check only reads; it never changes your file. The lint code is W208.

**Seeing a page before and after.** `fha site snapshot p-0f3a9c` takes a picture of that person's built page at phone width and at desktop width, using the Chrome or Edge already on your computer, and prints where the pictures are (under `.cache/site-snapshots/`). Add `--dark` to see the page on a dark screen, and `--out` with a folder to keep one set apart from the next. It only photographs a page that is already built.

**How fast a change shows.** A change to `custom.css`, or to a file in `css`, shows up at the next `fha site` in about the time of any small change, not the long wait of a full build. Adding or removing a file in `css` takes a little longer, because every page has to learn about it; the build does that for you without rebuilding the pages. Only a change to the stock design files in `.fha/design/` (the ones an update brings) makes the next build a full one.

If you run `fha site` when nothing has changed since the last build (no record, no setting, no style sheet, no photo, and nothing in the site folder itself), it takes a few seconds and says so in one line: "Nothing has changed since the last build on 11 December 2026 at 14:05; the site is up to date." It writes nothing. If the folder is marked not ready to share, it says again to run `fha site --full` before you share it. On a new day the build runs as usual, because the calendar and "what's new" pages depend on the date.

### 4. The facts themselves: your records

Most of the site shows your archive as it is. To change what a person's page *says*, improve that person's record: accept a claim, write a biography paragraph, choose their portrait photo, add a place's history (a person who lived there while it changed hands gets a grey "Place history" line on their timeline). That's ordinary genealogy work, and the site shows it the next time you build. There is no separate website content to maintain.

Two parts of a person's page are only there when you ask for them on that person's record, because most people's records are too thin to fill them. Add a line to the top of the record, `page_sections: map, roles`, with either or both:

- **`map`** draws a small map under "Life at a glance" with a numbered pin at each place their accepted records put them, in the order of their life, joined by a line, and the same places as a numbered list under it. It needs at least two places with a map position. A place you marked private shows as the town it is in.
- **`roles`** adds a panel beside the Key facts of what they did: their schooling, military service, work and memberships (a lodge, a church), each with its years, from the accepted claims of those kinds. A claim you marked private never shows there.

Either one is left off when there is nothing to put in it. `fha lint` tells you if the line names something it does not know (a misspelt `maps`).

Four more lines at the top of a record have a command, so you never have to type them:

- `fha person tag p-2b3c4d5e6f --add "Civil War veteran"` adds a label under a person's name. Each label links to a page of everyone who has it, so the command uses the spelling your archive already has, and warns you when a new one is close to an old one. `--list` shows the labels in use.
- `fha person aka p-2b3c4d5e6f --add "Ned"` adds a nickname or other spelling to a person (add `--field married_name` or `--field name_at_birth` for those), and keeps the line that lets a `[[Ned]]` link find them in step. Add `--private` for a name you do not want on the shared site: it is written as private and left off every shared page. `--remove "Ned"` takes one off, `--list` shows them all, and each change prints the command that undoes it.
- `fha person note p-2b3c4d5e6f --section questions --text "- Where was she born?"` adds a line to the Open Questions list on a person's page, which the page shows (the first four lines) beside Research notes, above Records. Nothing shows when the file has none. The list is made in the right place the first time. Add `--first` to put the line at the top, above the ones you wrote. `--section research` does the same for the Research notes box.
- `fha places set l-7c1a9f4e22 --kind cemetery` says what a place is, which shows on its page and in the Places list. The words are on the list in the guide; add your own with `place_kinds:` in `fha.yaml`.
- `fha source set-title s-2b3c4d5e6f "1880 census, Fairview"` changes a record's title.
- A record's title is written for you while filing ("Potentially T.E. reciting poetry (check)"). Two optional lines at the top of a record say what a relative reads instead (`fha source set-display-title s-2b3c4d5e6f "Recites at the church social, March 1879"` and `fha source set-display-note s-2b3c4d5e6f "Reported in the Easton paper the week after."` write them, `--clear` takes one off, and the edit-site-page skill can propose them for a batch of records): `display_title: Recites at the church social, March 1879` replaces the title on the site (your own title, the file name and the citation do not change), and `display_note: Reported in the Easton paper the week after.` puts a sentence or two under it, on the record's page and under its name in lists. Leave doubt out of both: how sure you are belongs on the fact. A record linked to no one reads "Kept as a lead. Not linked to anyone in this family." (or, for background reading you filed as `ephemera`, "Background reading. Not about anyone in this family."); a `display_note:` can say why you kept it. Your notes under `## Notes` stay private.
- `fha person restrict p-2b3c4d5e6f` and `fha source restrict s-2b3c4d5e6f` keep one person or record out of the shared site. This is a privacy change: run `fha site --full` before you share the site again, because the site you built earlier still shows them. A quick `fha site` marks the folder NOT READY TO SHARE until then. Add `--off` to take it back.

Each one shows the change first with `--dry-run`, and prints the command that undoes it.

**Leaving a part off one page.** If a page is busier than you like (the map on a grandfather's page says little, or a place's links to other websites are not wanted), name the parts to leave off: `fha site hide p-2b3c4d5e6f life-map timeline`. It writes `site:` and `hide:` in that person's record, and the next `fha site` leaves those parts off that one page, heading and all. It works the same for a source (`s-…`) and for a place that has a page of its own (`l-…`; `fha places page l-…` makes one). `fha site hide p-2b3c4d5e6f` on its own lists what is left off now and the names of the parts, `fha site unhide p-2b3c4d5e6f life-map` puts one back, and `--dry-run` shows the change first. The names are in TOOLING's "Section names" table; `fha lint` tells you about one it does not know. This changes how a page looks and is not a way to keep something private: the words stay in your archive, and the workbench still shows every part. To keep a person or a record off the family site, use `fha person restrict`.

The lighter lines on a person's timeline come from the records too: when a parent, husband or wife, child, brother or sister was born, married or died during that person's life, with how old the person was then. Accept the relative's claim and the line appears; there is no setting to turn on. A relative who may be living never appears on the shared site.

### 5. A page about a family name: `notes/surnames/`

To add your own words to a family name's page, make a file named for the name in plain lowercase letters, such as `notes/surnames/kowalski.md`, and write about the name: where it comes from, how it was spelled, what the family says about it. To put other spellings on the same page, add a line at the top between two `---` lines:

```
---
also: [Kowalsky, Kovalski]
---
The name comes from *kowal*, the Polish word for smith.
```

Private paragraphs and unaccepted drafts stay off the shared site, as everywhere else. If no one who may be shown carries the name, the file is left unused.

For a name written in another alphabet (Иванов, 李), name the file after its page instead: the last part of the page's address, such as `name-1a2b3c4d` in `surnames/name-1a2b3c4d.html`, gives `notes/surnames/name-1a2b3c4d.md`. The same goes for a name Windows keeps for itself, such as Con or Nul: its page is `con-family.html`, so its note is `notes/surnames/con-family.md`.

### 6. Add a page of your own

If you have a web page of your own (a chart you drew, a page a cousin made for the reunion), the site can carry it and link to it. It is copied as it is.

**Add it.**

1. Save the page as one `.html` file and put it in the folder `notes/site-pages/` of your archive. Make the folder if it is not there.
2. In the same folder, make a text file named `pages.yaml` and write a few lines about the page:

   ```yaml
   pages:
     - slug: lines-to-america
       title: Every line reaches America
       file: lines-to-america.html
       summary: Where each family line landed, and when.
       show_in: [menu, home]
   ```

3. Run `fha site --linked` and look at it. Its address is `pages/`, then the `slug`, then `.html`.

`slug`, `title` and `file` are needed. The slug uses small letters, digits and hyphens. `summary` is the line on a card. For another page, add another `- slug:` with its own lines.

**Choose which site has it.** A page is on your own full site only, unless you add the line `sites: both`. That puts it on the site you share too. It is your word that the page is safe to share: the tools leave living people out of the pages they write, but they cannot do that to a page of yours. They do look for the names of people and records the shared site keeps private, and tell you how many they found. That is a help and no guarantee. A picture, a nickname or a first name alone gets past it, so read the page yourself first.

**Choose where it is linked** with `show_in:`, one or more of these:

- `menu`: the menu on top of every page. One page has its title there. Two or more share one item, "More pages", which opens a list of them. The menu holds seven items; when it is full, the link is at the foot of every page.
- `home`: a card on the home page.
- `charts`: a card under the chart on the Charts page.
- `stories`: a card at the end of the Stories & events page.
- `footer`: a link at the foot of every page.

With no `show_in:` the page is on the site and the search box finds it. You can also link it in your own writing: `[the lines](pages/lines-to-america.html)` in `notes/home.md`, and `[the lines](../pages/lines-to-america.html)` in a story.

**Take it off.** Delete its lines from `pages.yaml`, or change `sites: both` to `sites: full` to take it off the shared site only. Then build the site again. The copy you already sent someone does not change.

**Good to know.**

- The page must hold everything it needs. Pictures, style sheets or scripts in files beside it are not copied. Most programs can save a page as a single file.
- If one entry has a mistake, the build and `fha lint` say which and what to do. The other pages go on as usual.
- The site never replaces a file you put in the site's `pages` folder yourself. If it has the name of a page you list, the build tells you and keeps yours.

## What the site builds with no setting

Some pages and charts need no switch. They appear once your records hold what they draw, and they follow the same privacy rules as the rest of the site.

- **The homepage** offers ways in rather than long lists. Under your banner photo come the title, your one-sentence tagline if you wrote one (the site never writes one for you), and your own words from `notes/home.md`, beside the featured ancestor if you chose one, then this week in the family (when `calendar` is on) and one story. On a computer this week stands at the right of your words and the story under them; with a featured ancestor beside your words, both come under the two. On a phone this week comes before the story. Then come three bands, each with a link to the whole list at the right of its heading. "Explore a family line" has the four family names with the most people on the site (equal counts A to Z), each with the places the family lived in the order they got there and the earliest year, opening that name's page. "Explore the family trees" has a card for the family tree, the fan chart, the descendants and "How are two people related?" (that one only while `search` is on). "Explore the places" is the map from the Places page, or a short list of places when fewer than two have a map position. Your own pages with `show_in: [home]` come next, and "Recently added" is last. A part with nothing to show is left off. People by time (linked from the People page), Graves to visit and the discoveries have pages of their own and are not on the homepage. The full lists of people, places and records are on the People, Places and Sources pages. Nobody living or private is named or counted anywhere on it.
- **Story pages** (`stories/…html`, "Stories & events" in the menu): each story you write in `notes/narratives/` with `share: true` in its top lines gets a page of its own (the shareable site leaves the others, and any marked `restricted: true`, at home; your private preview shows them all). The page shows your title, your one-line `summary:`, a byline when you add an `author:` line (`author: Alex Bradford`, or a `[[p-…]]` link to the writer, which reads `[Living Person]` on the shareable site while they are living), the years in its `date:`, and your writing, with each `[[s-…]]` citation numbered and listed under Sources at the foot. A photo you put in with `![[s-…|caption]]` shows as a numbered figure ("Fig. 1.") that opens the photo's own page. Beside the writing, "In this story" lists the people, places, events and records it mentions, from your `people:`, `places:`, `events:` and `sources:` lines and the links in the text. Each person, place and event page it mentions lists the story too, under Stories. A draft you have not accepted and anything you fenced private stay home; a living or private relative you linked reads `[Living Person]` or `[Restricted Person]`, while a name you typed without a link shows as typed, so use the private fence for a sentence about someone living. If a draft marker in the story is broken, none of it goes out until you fix it, and the build says which file. The Stories & events page lists your stories as picture cards, the newest written first by the day on their `created:` line (`created: 2026-12-04`; stories without one come after, by the years they cover). Each card shows the story's first photo; a story with no photo gets one of three drawings (letters, a book, a lamp), always the same one for that story. Under the stories come your events (weddings, funerals and the like, each with the story that tells of it) and then the newspaper records on the site as "Short newspaper stories". A section of more than twelve gets search and filter buttons. The old Events page address still works: it opens this page at the events. The homepage shows the first story in that list as a small card near the top, with an "All stories & events" link.
  You can write and set up a story without opening its file: `fha story new --title "How the Hartleys came to Fairview"` starts one, `fha story note NAME --text "..."` adds a paragraph, `fha story edit-note NAME --old-text "..." --text "..."` fixes one, and `fha story set NAME --share true` puts it on the shareable site (it first tells you who the story links). A new story is not shared until you say so. `--restricted true` keeps one off every public output, `--title`, `--summary`, `--author` and `--date` change the top lines, and each change prints the command that undoes it. These commands never write inside an AI draft.
- **The family tree chart** (`charts.html`, under "Explore the family trees" on the homepage): the home person's ancestors, generation by generation (`home_pedigree_generations`), with their brothers and sisters, husband or wife and children beside them.
- **The family map** (`map.html`, "Map" on the Places page) puts a pin at each place an accepted record puts someone, draws each person's moves from record to record, and has a year slider that shows where the family had got to by a given year. A place is on the map only once it has a map position: ask the assistant to fill in the places' coordinates, or see `fha places geocode` and `fha places set` in [COMMANDS.md](COMMANDS.md). Places with records but no position are listed under the map. It needs no internet.
- **Graves to visit** (`graves.html`, linked from the Places page) lists the family's graves by burial place, from accepted burial records, and each of those people's pages says where they are buried.
- **Where the records differ** (`records-differ.html`, "Records differ" in the menu) lists every birth, baptism, marriage, death or burial whose accepted records still disagree, by person: each version with the records that give it, and a link to the note on the person's page. It is the list of facts whose Key facts line says "records differ", so a relative can see where help is needed. A fact you settled (by marking the version you ruled out `disputed` or `superseded`) leaves it, and drafts you have not reviewed never put a fact on it. With nothing unsettled the page says so, and the menu leaves "Records differ" out.
<<<<<<< HEAD
- **The Family section of a person's page** is one family tree with views to choose from. It is drawn by the same code as the Charts page, so it looks like the charts. Ancestors shows grandparents, parents and the person. Hourglass shows the parents above the person, joined by a double line, and the marriages left to right in date order, the person in the middle (a first husband on the left, a second on the right), each marriage a double line marked "m. 1902" with its children under it; a second husband's children by his first wife hang off his far side as "Her stepchildren". Descendants is the Charts page's descendants chart for three generations: each marriage its own row, with its children under it. A "Step-family" button shows or hides the stepchildren and the other marriages. Boxes are blue for men and purple for women. A stepchild is a dashed box, a living relative a box reading "Private", and a parent not yet recorded a dashed "Not recorded" box. Above it, beside the Key facts, the family is written out in sentences ("Son of …", "Wife of … (first marriage; he died) and … (second marriage)"), with the children under them in small boxes, one branch for each husband, wife or partner, and then the brothers and sisters in the same boxes; until the drawing arrives, and with script off, the Family section lists the family in plain lines with links to the family group sheets. Printed, the tree is drawn to fit the paper: a wide one leaves off the step-family, with a line saying so, and then puts each marriage on its own row. A small sheet symbol on a marriage opens that couple's family group sheet, and "Explore other charts →" under the tree opens the Charts page on that person. Below them, "Who shares records with …" draws a bubble for everyone named in the same records or photographs as the person: the bigger the bubble, the more they share (a fact naming both counts more than a mention in a long interview), and the colour says how close the family tie is (immediate family, close family, other family, or none). The names of the ten who share most open under the bubbles. Its colours are the tokens `--swarm-immediate`, `--swarm-close`, `--swarm-family` and `--swarm-other`, which `custom.css` can change. A person's page has no other chart.
=======
- **The Family section of a person's page** is one family tree with views to choose from. It is drawn by the same code as the Charts page, so it looks like the charts. Ancestors shows grandparents, parents and the person. Hourglass shows the parents above the person, joined by a double line, and the marriages left to right in date order, the person in the middle (a first husband on the left, a second on the right), each marriage a double line marked "m. 1902" with its children under it; a second husband's children by his first wife hang off his far side as "Her stepchildren". Descendants is the Charts page's descendants chart for three generations: each marriage its own row, with its children under it. A "Step-family" button shows or hides the stepchildren and the other marriages. Boxes are blue for men and purple for women. A stepchild is a dashed box, a living relative a box reading "Private", and a parent not yet recorded a dashed "Not recorded" box. Above it, beside the Key facts, the family is written out in sentences ("Son of …", "Half-sister of …", "Wife of … (first marriage; he died) and … (second marriage)"), with the children under them in small boxes, one branch for each husband, wife or partner; until the drawing arrives, and with script off, the Family section lists the family in plain lines with links to the family group sheets. Printed, the tree is drawn to fit the paper: a wide one leaves off the step-family, with a line saying so, and then puts each marriage on its own row. A small sheet symbol on a marriage opens that couple's family group sheet, and "Explore other charts →" under the tree opens the Charts page on that person. Below them, "Who shares records with …" draws a bubble for everyone named in the same records or photographs as the person: the bigger the bubble, the more they share (a fact naming both counts more than a mention in a long interview), and the colour says how close the family tie is (immediate family, close family, other family, or none). The names of the ten who share most open under the bubbles. Its colours are the tokens `--swarm-immediate`, `--swarm-close`, `--swarm-family` and `--swarm-other`, which `custom.css` can change. A person's page has no other chart.
>>>>>>> plaintext-family-history/master
- **A person with little recorded** (fewer accepted facts than `promotion: claims_threshold` in `fha.yaml`, 5 unless you set it) gets a shorter page: no "Life at a glance" that would only repeat the one line in Key facts (the menu at the top still shows whenever the page has three sections or more). Nothing is added to fill the room. The sections run Key facts, Family in brief, Roles, Family, Life at a glance, Life story, Stories ("Other stories" when there is a Life story), Photos & media, Friends & associates, Who shares records, Research notes, Open questions, Records; a section with nothing in it is left out. A newspaper clipping shows under Stories when its transcript has 60 words or more; shorter ones stay in Records. Records that only name the person fold under "Also linked".
- **A family group page** (one per married couple) shows the couple side by side with their parents, the marriage, and their children in a table with who each child married and a link to that child's own family. It prints as a family group sheet. A marriage to a living or private person has no page, and a living child is a "Private" row (a living child under 18 is left out).
- **The Charts page** ("Charts" in the menu) draws a fan, a pedigree or the descendants of anyone in the family. Choose the person with "Start from", or click anyone in a chart: a small card beside them offers their page ("Her page") and "Start here". Drag the chart to move it, and zoom with the buttons in its corner (on a phone, across the bottom of the screen), two fingers, or Ctrl and the mouse wheel. Every family tree on the site works the same way. Descendants opens three generations; the minus beside a couple folds their family away, and "+ 14 below" says how many people are hidden there and opens them. "Options" and "Print or save" hold the rest. Print preview shows every page that will print, on Letter, A4, Tabloid or A3 paper, with a title and a key, and a fan or a pedigree can print across two or four pages for a wall chart. Descendants prints on as many pages as it takes to keep the names readable, each page with the person's name at the top. Living relatives are "Private" boxes, as everywhere on the shared site. The `fan_degrees` and `fan_generations` settings shape it.
- **How are two people related?** (`related.html`, linked from the Charts page, the People page and the homepage when the site has its search box): a relative picks two people, or three, and reads how they are related in the words `fha relate` uses, with a tree of only the people who connect them. When no family tie joins two people, the page lists how the records do, step by step, as `fha relate` does ("Thomas Hartley is named with Ida Castle in 1900 census, Fairview"), taking friend, associate and neighbor ties as steps too. No other page says how someone is related to your home person: the answer is here, when a reader asks for it. On the shareable site a living relative on the way is a "Private" box with nothing else, and living people cannot be picked.
- **A place's page** looks like a person's page. Above its name, a small grey trail says where the place sits (Home, Places, USA, Kansas, Breton County), as on every page but the home page. Under the name comes, when you gave the place a page of its own (`fha places page`), the first paragraph of its Description as a one-line summary (a photo or heading above it stays in the History), and how many years the records make it home ("The records place the family here for 56 years in all"). Key facts say when the family was there and who. They also list the organizations its records name (each opens the search for that name), its events, how many records name it, its other names and a map link, with the map beside them. "Who was here, when" draws one row per person on one line of years: a bar for the years the records place them there and a dot for a single record, the same marks their own page draws under "Where they lived", with the years and what tied them there written at the end of the row. Someone known to have been there with no date yet gets a dashed row. Those rows are the people the records place living, working, born, married, dying or buried there; anyone else a record there is about (a visitor, a funeral guest, a traveller passing through) is named on one "Also here" line under the chart, by surname, the first 12 and then "and N more". The Timeline keeps everything that happened there, but leaves a visitor's visit, and a visitor's undated record, to that line. Someone a record only mentions is not listed at all, and that record is not a line on their own page either. "Places inside this one" leads from a country to its states and towns, and from a town to its cemetery and addresses, with the family's years and people at each; a long list shows a dozen, then "and N more", which opens that spot in the Places list. The Timeline lists what happened there by decade, a wedding or funeral you made an event record for as one line, and "Show town history" mixes in the town's old names (ticked, it reads "Hide town history"). History holds the rest of your Description, your Biography and the place's notes, then come Stories, the photos and one numbered list of every record about the place, as on a person's page. Your Research Notes stay at home, as do a draft you have not accepted and anything you fenced private; a living or private relative you linked reads `[Living Person]` or `[Restricted Person]`. If a draft marker on the page is broken, none of its writing goes out until you fix it, and the build says which file. A place kept off the site (a private address) has no page there, so nothing you wrote about it goes out, and its records count for the town around it. Nobody living or private is drawn, named or counted, a photo with a living person in it is left off, and a record kept off the site is not listed. A place with little known shows only its name, map, who was there and its records.
- **An event's page** (`events/e-….html`): a wedding, funeral or reunion you made an event record for gets a page laid out like a person's page: "Event, Wedding" over the title, the one-line `summary:` you write on the event record (none when you have not), Key facts saying when, where, who and how many records, then a table of who was there (their part in it and their age), its story, its photos and the records of it. Events you gave the same `series:` ("Bradford and Hartley reunions") list one another in date order on each of their pages; an event the site does not show is left out of the list without a gap. The people it is about show one line for it on their timeline, and guests an "attended" line, each linking the page; its records, its place's page, "What's new", the search box and the calendar link it too. A living or private guest is left off the list, and a linked name in the story reads `[Living Person]` or `[Restricted Person]`; a name you typed without a link shows as you typed it. An event about someone living or private, or with no record the site can show, gets no page and leaves no trace: its records show as their own timeline lines, and a link to it in your writing reads as the words you gave the link, or nothing. The page's look comes from the same stylesheet as every other page.

## Putting a photo in your writing

In `notes/home.md` (and other writing), you can place a specific photo using the same double-bracket style the archive uses everywhere, with a `!` in front to mean "show the picture here":

```
![[s-ea61339378|Margaret and the children on the porch, about 1901]]
```

The part before the `|` is the photo's source ID; the part after is the caption. When you build, the site shows the photo with that caption. Like the banner photo, it gets a web-sized copy with the hidden data removed, and because you placed it, it shows even if someone living is in it or its record is private. The build and `fha lint` warn you when that happens. The photo still opens nothing else: no page, name or link for anyone the site keeps private. If you don't know a photo's ID, ask the assistant: "put the porch photo on the homepage" is enough.

## Which photos the family site shows

A photo you used as a record (one with a source ID) and every scanned document go on the shareable site by themselves, under the usual privacy rules. So do the photos you chose yourself: one put in your writing, the banner photo, a person's portrait (`profile_photo:`). Choosing them was the decision.

Every other photo in your library stays home until you mark it for the family site. That keeps a snapshot of a cousin's wedding off the site just because Grandma is in it. To mark photos, ask the assistant ("put the Hartley reunion photos on the family site"), or run:

```
fha photoindex publish photos/1950s/reunion --album Reunions
```

It takes one photo or several, or a whole folder (add `--recursive` for the folders inside it). It shows you what it will write and asks before writing. It writes the keyword `PUBLISH: Family Site` into each photo, where Lightroom and other photo programs see it too, so you can also add the keyword there yourself.

A marked photo shows where it has a place:

- on the page of each person tagged in it;
- on the page of a person, event or place you tie it to with `--related` (for example `--related p-de957bcda1` for a photo Thomas took, or the house he built). On a person's page those come after the photos of him, and one without a caption is named "Connected to Thomas", so nobody reads it as a photo of him;
- in a photo album, when the photo carries `ALBUM: Reunions` and `Reunions` is listed under `albums:` above. Any other `ALBUM:` keyword you use means nothing to the site. Each listed album is a gallery of its own, listed on the site's Photos page.

A marked photo with none of these has nowhere to go, so it stays home and `fha lint` tells you. A photo with a living or private person in it stays home whatever it is marked, and still does if you set that person aside: `MANIFEST.md` in their `set-aside/` folder lists the photos they keep home, whoever else keeps them home too. One tied with `--related` to a living or private person stays out of the photo strips too. A photo you placed yourself (in your writing, as a portrait, as the banner) always goes where you put it; the build and `fha lint` warn you when it shows or is tied to someone living or private, so you can decide. To take a mark off, run the same command with `--remove`.

Each shared photo has a page of its own, with what the photo's file says about it beside the picture: its title, caption, notes, place, date, keywords, what is written on it, the date the file was made, its source, copyright and creator, as written in your photo program. The notes are the words you typed in the file's comment; the AI summary that follows them shows only in your own preview. The family site leaves off any keyword that starts with a word in capitals and a colon (the codes the tools write, such as `PUBLISH:`, `ALBUM:`, `SOURCE:`, `PERSON:`, `FACE:`) and any keyword with a record number in it, shows a Lightroom keyword such as `Places|Fairview` as `Fairview`, and leaves off a keyword that is the name of someone living or private, or the name on a face the page does not name. A source or creator that is a folder on your computer (`C:\Scans\box 3`) is left off too. To change what a photo page says, change it in your photo program and run `fha photoindex`.

If you would rather share every photo that has a place on the site, set `photos: all` under `site:` in `fha.yaml`. The privacy rules still apply. After a build, the site says how many photos it left out because nobody marked them.

## Recordings on the site

A family recording can play on its interview's page, with a "play from 14:32" link beside each fact taken from it. Your own preview (`fha serve`, or `fha site --linked`) plays every recording. The safe-to-share site plays one only when all of this is true:

- you said yes, by adding `recording_ok: true` under `rights:` in the source record. No tool adds it for you.
- the record's `speakers:` line lists everyone heard on the recording, and every one of them has died and is not marked private.
- nobody else the record names is living, of unknown status, or marked private.

Otherwise the recording is left off the shared page, and so is the file's name, because it often names the person interviewed. A voice cannot be blurred the way a name can be left out, so the rule waits for everyone on the tape.

The shared site never carries your original file. It plays a copy with the hidden details removed (a phone writes where and on what a recording was made, as a camera does into a photo). The free program **ffmpeg** makes that copy; `fha doctor` tells you whether it is installed. Without it, recordings stay off the shared site and the build says so.

Each person heard on a recording that plays also gets it on their own page, under **Recordings**, and a "listen" link beside each fact on their timeline that was said on it. If the record keeps a short quote from them (a `quotes:` line), the first one shows under their name. A quote is printed words, not a voice, so it does not need your `recording_ok` yes, but it waits for the same rule about who is living.

## Building the site after a change

Whenever you've changed any of the above, rebuild. Run these from your archive folder, one after the other (commands are written bare; the [cheat sheet](CHEATSHEET.md#typing-fha) shows the `./fha` or `.\fha` form your terminal needs):

```
fha index
fha site
```

`fha index` updates the archive index so the build sees your edits to `notes/home.md`, `fha.yaml` and any records; `fha site` then brings the site up to date (by default in `generated/site/`), rewriting only the pages your changes reach, or every page when it has to, and it says why. Open its `index.html` in a browser to see your change. You can build as often as you like; the same files always produce the same site.

The site `fha site` builds is the **safe-to-share** version by default: living people and anything you've marked private are left out. Share that folder, not your archive. Before you share it, run the full build:

```
fha site --full
```

A quick update can leave some pages for the full build (a change to `fha.yaml` always does, since its settings can reach every page). While anything waits, the folder holds a file named `NOT READY TO SHARE - open this to see why.txt`, and `fha site` ends by saying so. The full build removes that file.

Your own private preview, the copy that shows everything, is built with `fha site --linked` into `generated/site-linked/`. To bring both up to date in one go, run:

```
fha site --both
```

It builds the safe-to-share site first, then your preview, and each folder comes out exactly as if you had built it on its own. Add `--full` before sharing, as above, or `--background` to keep using the window while it runs. When a page shows nothing private, it is worked out once and used for both sites; any page where the two sites could differ is worked out separately for your preview, so nothing private ever moves into the shareable copy. The build ends by saying how many pages it worked out once.

## Keeping a change you made to a page

If you edited a generated page (some wording, a colour) and then remembered the change will be lost on the next build, you don't have to redo it. Ask the assistant:

> "Regenerate the site but keep the edit I made to that page."

It runs the **edit-site-page** skill: it reads your edited page, works out what you changed, and moves that change into the right source file (a colour into `.fha/design/custom.css`, homepage words into `notes/home.md`, a person's biography into that person's record, a title or banner into `fha.yaml`). It shows you each change and asks before saving it. Then it rebuilds the site the normal way, so your edit comes from the source and stays through every future build. (If your edit was a new *fact* about a person, it goes through the usual review so it gets a source like any other fact.)

Next time you'll know which file that kind of change belongs in and can edit it there directly.

## What the site doesn't do

The site is an offline copy of your archive, not a website builder. There's no page designer, no plugins, no server and no theme store. Everything you customize stays a plain file you can read and edit, and the site stays something you can rebuild, carry on a USB stick and open with no internet.
