/* fha-charts.js: the Charts page of the family site (charts.html).
 *
 * A relative chooses a chart (Fan, Pedigree or Descendants), the person it
 * starts from and how many generations it shows, and prints it for a
 * reunion or saves it as a picture. The chart sits in the site's one tree
 * frame (vendor/fha-frame.js), to drag and zoom like a map. Clicking anyone
 * opens a small card beside their box: their name and years, a button to
 * their page and "Start here". On Descendants a minus beside a couple folds
 * their family away, and "+ 14 below" says how many people that hides.
 *
 * Every chart is drawn here from data/chart-data.js (window.FHA_CHART),
 * written by fha site: everyone a chart may draw, with their parents and
 * husbands or wives. The file has already been through the site's privacy
 * rules. A living relative is in it only as a "Private" card under a key
 * like "x3", with no name, years, sex or link, and anyone the site leaves
 * out is not in it at all, so nothing here has to decide what is private.
 * In the owner's own preview the file marks who the shared site would hold
 * back ("l"), and "Hide living people" draws them as Private cards.
 *
 * Data, per person key: n name, y years, s sex ('m', 'f' or ''), u page
 * link, b birth year, pv a Private card, l living (preview only), p parents
 * [[key, nature, mark]], sp husbands or wives [[key, marriage year]]. A
 * nature is '' for a birth tie, else its word (step, adoptive, foster ...);
 * a mark is 'w' for a tie resting on weak proof, 'h' for an unsourced guess.
 *
 * Charts are SVG built as text (every name escaped), so a chart saves and
 * prints as drawn (vendor/fha-save-chart.js). Nothing is fetched or stored.
 * The pure functions are exported for node so the tests can run them. */
(function (global) {
  'use strict';

  var TYPES = ['fan', 'pedigree', 'descendants'];
  var TITLES = { fan: 'Ancestors of', pedigree: 'Pedigree of', descendants: 'Descendants of' };
  var MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
    'September', 'October', 'November', 'December'];

  function esc(text) {
    return String(text == null ? '' : text).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /* The part of the address after #: "start=p-...&type=fan&gen=4". */
  function parseHash(hash) {
    var out = {};
    String(hash || '').replace(/^#/, '').split('&').forEach(function (pair) {
      var at = pair.indexOf('=');
      if (at <= 0) return;
      try { out[decodeURIComponent(pair.slice(0, at))] = decodeURIComponent(pair.slice(at + 1)); } catch (e) { /* skip */ }
    });
    return out;
  }

  /* The state a page opens in: the address first, then the data's defaults.
   * `chosen`: the reader picked the number of generations; until then each
   * kind of chart opens at its own. */
  function initialState(data, hash, narrow) {
    var h = parseHash(hash);
    var start = String(h.start || '').toLowerCase();
    var gen = parseInt(h.gen, 10);
    var type = TYPES.indexOf(h.type) >= 0 ? h.type : 'pedigree';   // the chart the page shows without script
    var chosen = gen >= 3 && gen <= 6;
    return {
      root: data.people[start] && !data.people[start].pv ? start : data.start,
      type: type,
      gen: chosen ? gen : fanGen(type, data.generations || 4, narrow), chosen: chosen,
      // "Hide living people" (owner's preview only) starts off.
      dates: true, hide: false, shade: true, walls: true,
      // The families the reader folded away (false) or opened (true) on
      // Descendants; any other follows the generations setting.
      folds: {}, narrow: !!narrow,
      preview: false, paper: 'letter', orient: 'landscape', tiles: 1,
      turned: false    // has the reader chosen the orientation?
    };
  }

  /* The generations a chart opens at when the reader has not chosen: the
   * site's own number, but at most 3 on a phone, so the first screen shows
   * the person it starts from and both parents, with little to pan.
   * Descendants opens three everywhere, with the rest folded under them. */
  function fanGen(type, gen, narrow) {
    return narrow || type === 'descendants' ? Math.min(gen, 3) : gen;
  }

  function hashFor(state) {
    return 'start=' + encodeURIComponent(state.root) + '&type=' + state.type + (state.chosen ? '&gen=' + state.gen : '');
  }

  /* Is this person drawn as a Private card? Always for a card the shared
   * site made Private; in the owner's preview also for anyone it would
   * hold back, while "Hide living people" is ticked. */
  function isPrivate(data, key, state) {
    var p = data.people[key];
    return !p || !!p.pv || !!(p.l && state.hide);
  }

  function nameOf(data, key, state) {
    return isPrivate(data, key, state) ? 'Private' : data.people[key].n;
  }

  /* A person's birth parents for a pedigree or fan: [father, mother], each
   * [key, mark] or null. A parent of unrecorded sex fills whichever place
   * is empty, father's first. Step, adoptive and other ties are left out:
   * a pedigree is the birth line. */
  function birthParents(data, key) {
    var p = data.people[key];
    var out = [null, null];
    var loose = [];
    ((p && p.p) || []).forEach(function (t) {
      if (t[1]) return;
      // A Private card has no sex; its tie says which place it fills.
      var sex = (data.people[t[0]] || {}).s || t[3];
      if (sex === 'm' && !out[0]) out[0] = [t[0], t[2]];
      else if (sex === 'f' && !out[1]) out[1] = [t[0], t[2]];
      else loose.push([t[0], t[2]]);
    });
    loose.forEach(function (t) {
      if (!out[0]) out[0] = t; else if (!out[1]) out[1] = t;
    });
    return out;
  }

  /* The Ahnentafel slots for `gen` generations: ids[1] is the start
   * person, ids[2n] and ids[2n+1] the father and mother of ids[n]. The walk
   * carries on through a Private card, so the ancestors behind a living
   * relative still draw. weak[n] and guess[n] say whether the line from
   * the start person to slot n rests on weak proof or on a guess. */
  function slots(data, root, gen) {
    var size = Math.pow(2, gen);
    var ids = new Array(size).fill(null);
    var weak = new Array(size).fill(false);
    var guess = new Array(size).fill(false);
    ids[1] = root;
    for (var n = 1; n < size / 2; n++) {
      if (!ids[n]) continue;
      var two = birthParents(data, ids[n]);
      for (var k = 0; k < 2; k++) {
        if (!two[k]) continue;
        ids[2 * n + k] = two[k][0];
        weak[2 * n + k] = weak[n] || two[k][1] === 'w';
        guess[2 * n + k] = guess[n] || two[k][1] === 'h';
      }
    }
    return { ids: ids, weak: weak, guess: guess };
  }

  /* Children of everyone, from the parent lists: {parent: [[child, nature, mark]]},
   * oldest first (by `o`, the undated after them by name, a Private card
   * last, then by key). */
  function childrenIndex(data) {
    var kids = {};
    Object.keys(data.people).sort().forEach(function (key) {
      (data.people[key].p || []).forEach(function (t) {
        (kids[t[0]] = kids[t[0]] || []).push([key, t[1], t[2]]);
      });
    });
    Object.keys(kids).forEach(function (k) {
      // The person page's own order (`_by_life`): the earliest day the
      // birth allows (`o`, "about 1880" begins in 1879), the undated after
      // them, then the name, so one family reads in one order on every chart.
      kids[k].sort(function (a, b) {
        var pa = data.people[a[0]] || {}, pb = data.people[b[0]] || {};
        var oa = pa.o || '￿', ob = pb.o || '￿', na = pa.n || '', nb = pb.n || '';
        if (pa.pv !== pb.pv) return pa.pv ? 1 : -1;
        return (oa < ob ? -1 : oa > ob ? 1 : 0) || (na < nb ? -1 : na > nb ? 1 : 0) ||
          (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
      });
    });
    return kids;
  }

  /* Which side of the start person's family slot n sits on: 1 for the
   * father's side, 2 for the mother's, 0 for the start person. */
  function sideOf(n) {
    if (n < 2) return 0;
    while (n > 3) n = n >> 1;
    return n === 2 ? 1 : 2;
  }

  function fit(text, chars) {
    text = String(text || '');
    if (chars < 2) return '';
    return text.length <= chars ? text : text.slice(0, Math.max(1, chars - 1)) + '…';
  }

  /* What a chart drew, for its legend. */
  function newMarks() {
    return { sex: false, empty: false, priv: false, weak: false, guess: false, step: false, short: false, more: 0 };
  }

  /* One person's attributes: the selectable group a click or Enter acts on. */
  function nodeAttrs(data, key, state, extra, marks, flags) {
    var priv = isPrivate(data, key, state);
    var cls = 'chart-node' + (extra ? ' ' + extra : '');
    if (priv) { cls += ' chart-private'; marks.priv = true; }
    if (flags && flags.weak && !priv) { cls += ' chart-weak'; marks.weak = true; }
    if (flags && flags.guess && !priv) { cls += ' chart-guess'; marks.guess = true; }
    // Boxes coloured by the record's sex (every chart and the person
    // page's family tree); a Private card carries no colour.
    var sex = !priv && state.sexes ? (data.people[key] || {}).s : '';
    if (sex === 'm' || sex === 'f') { cls += ' chart-sex-' + sex; marks.sex = true; }
    var label = priv ? 'Private' : data.people[key].n + (data.people[key].y ? ', ' + wordYears(data.people[key].y) : '');
    return 'class="' + cls + '" data-id="' + esc(key) + '" tabindex="0" role="button" aria-haspopup="dialog" aria-label="' + esc(label) + '"';
  }

  /* A person's box as an opening and closing tag. On the Charts page a click
   * or Enter opens the person's card; the box is still a link, so a middle
   * click or Ctrl and a click opens their page in a new tab as any link
   * does. On a person page (state.links, the path from that page to the
   * site's top) it is a plain link to the person's own page, and a box with
   * no page is a plain group no key reaches. */
  function nodeTags(data, key, state, extra, marks, flags) {
    var attrs = nodeAttrs(data, key, state, extra, marks, flags);
    var p = data.people[key];
    // On a printed page a box is only a box.
    if (state.plain) return ['<g ' + attrs.replace(' tabindex="0" role="button" aria-haspopup="dialog"', '') + '>', '</g>'];
    if (state.links == null) {
      return p && p.u && !isPrivate(data, key, state) ? ['<a href="' + esc(p.u) + '" ' + attrs + '>', '</a>'] : ['<g ' + attrs + '>', '</g>'];
    }
    attrs = attrs.replace(' tabindex="0" role="button" aria-haspopup="dialog"', '');
    // The person whose page it is: their own box, no link to where the
    // reader already is.
    if (key === state.root) return ['<g ' + attrs + ' aria-current="page">', '</g>'];
    if (p && p.u && !isPrivate(data, key, state)) {
      return ['<a href="' + esc(state.links + p.u) + '" ' + attrs + '>', '</a>'];
    }
    return ['<g ' + attrs.replace(/ aria-label="[^"]*"/, '') + '>', '</g>'];
  }

  /* A name in a box `width` wide, on one line or broken at a space onto
   * two, each line shortened to fit. */
  function nameLines(name, width, size) {
    var chars = Math.floor((width - 14) / (size * 0.55));
    name = String(name || '');
    if (name.length <= chars) return [name];
    var cut = name.lastIndexOf(' ', chars);
    if (cut <= 0) return [fit(name, chars)];
    return [name.slice(0, cut), fit(name.slice(cut + 1), chars)];
  }

  /* The double line of a marriage from x1 to x2 at height y, its label
   * ("m. 1871", or its lines) above it, and on the person page the small family group
   * sheet symbol on it. Returns the lines' markup, the symbol's apart (a
   * link, placed after the couple's boxes so the keyboard reaches it after
   * them), and where the line to the children starts (below the lines, or
   * below the symbol). */
  function marriageMark(x1, x2, y, label, opts) {
    opts = opts || {};
    var cls = 'chart-marriage' + (opts.dashed ? ' chart-marriage-step' : '') + (opts.weak ? ' chart-line-weak' : '') +
      (opts.guess ? ' chart-line-guess' : '');
    var mid = (x1 + x2) / 2;
    var out = '<path class="' + cls + '" d="M' + x1 + ' ' + (y - 1.5) + 'H' + x2 + 'M' + x1 + ' ' + (y + 1.5) + 'H' + x2 + '">' +
      (opts.title ? '<title>' + esc(opts.title) + '</title>' : '') + '</path>';
    // Over the lines, and clear of the symbol when there is one.
    [].concat(label || []).forEach(function (text, i, all) {
      out += '<text class="chart-marriage-label" x="' + mid + '" y="' + (y - (opts.sheet || opts.raise ? 13 : 7) - 11 * (all.length - 1 - i)) +
        '" text-anchor="middle" font-size="10.5">' + esc(text) + '</text>';
    });
    var below = y + 1.5, sheet = '';
    if (opts.sheet) {
      // A small sheet of paper in a ring, on the line: it opens the
      // couple's family group sheet. An unseen larger circle under it gives
      // a finger room to tap.
      sheet = '<a class="chart-sheet-link" href="' + esc(opts.sheet.href) + '" aria-label="' + esc(opts.sheet.title) + '">' +
        '<title>' + esc(opts.sheet.title) + '</title>' +
        '<circle class="chart-sheet-hit" cx="' + mid + '" cy="' + y + '" r="14"/>' +
        '<circle class="chart-sheet-ring" cx="' + mid + '" cy="' + y + '" r="9"/>' +
        '<path d="M' + (mid - 3.5) + ' ' + (y - 4.5) + 'h7v9h-7zM' + (mid - 1.8) + ' ' + (y - 1.5) + 'h3.6M' +
        (mid - 1.8) + ' ' + (y + 1.2) + 'h3.6"/></a>';
      below = y + 9;
    }
    return { svg: out, sheet: sheet, below: below };
  }

  function yearsOf(data, key, state) {
    return state.dates && !isPrivate(data, key, state) ? wordYears(data.people[key].y || '') : '';
  }

  /* A chart's years in words, as the person page says them, in every box,
   * the line above the chart and the related page: "1876 to 1914", "born
   * about 1840", "born 1918 to 1920, died 1990"; never a dash and never
   * "b. abt.". The data file keeps the short forms (_chart_year);
   * `_chart_years_words` in site.py is the same rule. A fan cell too narrow
   * for the words keeps the short form (fanYears below). */
  function wordYears(y) {
    y = String(y || '').trim();
    var spelled = /^[bd]\. /.test(y);
    y = y.replace(/\babt\. /g, 'about ').replace(/\bbef\. /g, 'before ').replace(/\baft\. /g, 'after ')
      .replace(/^b\. /, 'born ').replace(/(^|, )d\. /, '$1died ');
    return spelled ? y.replace(/\s*–\s*/g, ' to ') : y.replace(/\s*–\s*/, ' to ');
  }

  /* A fan cell's years in `chars` letters: the plain words when they fit
   * ("about 1850 to 1903", "born about 1840"), else "about 1840" without
   * "born" for a birth alone, else the chart's short form ("abt. 1850-1903",
   * "b. abt. 1840"), which the legend then spells out once (marks.short). */
  function fanYears(data, key, state, chars, marks) {
    if (!state.dates || isPrivate(data, key, state)) return '';
    var raw = String(data.people[key].y || '');
    if (!raw) return '';
    var words = wordYears(raw);
    if (words.length <= chars) return words;
    var bare = /^born /.test(words) && words.indexOf(', died') < 0 ? words.slice(5) : '';
    if (bare && bare.length <= chars) return bare;
    var short = raw.replace(/(\d)\s*–\s*(?=(?:abt\. |bef\. |aft\. )?\d)/, '$1-');
    if (/\b(?:b|d|abt|bef|aft)\. /.test(short)) marks.short = true;
    return fit(short, chars);
  }

  /* About how wide a line of the chart's text is, in the drawing's units:
   * a Lato letter averages a little over half its size across, a bold one
   * a little more. On the generous side, so a name judged to fit does. */
  function textWidth(text, size, bold) {
    return String(text || '').length * size * (bold ? 0.6 : 0.56);
  }

  /* How wide each letter of Lato is, in hundredths of the type's size. An
   * accented letter is as wide as its plain one, a figure is 58, and a
   * letter from another alphabet counts as a wide one. */
  var LETTERS = {};
  ('A68B65C67D76E58F57G73H76I28J42K66L51M93N76O80P60Q80R63S54T59U74V68W104X65Y62Z60' +
    'a50b56c48d56e53f35g52h56i24j24k51l24m82n56o57p56q56r36s43t36u56v52w79x50y52z45' +
    " 26'20’22.24,23-37(27)27/45+58").replace(/(\D)(\d+)/g, function (all, letter, wide) { LETTERS[letter] = +wide; });

  /* How wide a line of the chart's text is, letter by letter, for boxes
   * drawn no wider than their names (Descendants). */
  function nameWidth(text, size, bold) {
    var sum = 0;
    String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').split('').forEach(function (c) {
      sum += /\d/.test(c) ? 58 : LETTERS[c] || (c > '\u2e80' ? 100 : 78);
    });
    return sum / 100 * size * (bold ? 1.04 : 1.01);
  }

  /* `text` on as many lines as keep each within `room`: broken between
   * words, inside brackets only when they are wider than the room by
   * themselves ("(shown above)" stays together), and after a hyphen only
   * when the word is. A line broken between words keeps its space, so the
   * lines read as one name. */
  function wrapLines(text, room, size, bold) {
    var lines = [''];
    function add(part, space) {
      var at = lines.length - 1;
      if (!lines[at]) lines[at] = part;
      else if (nameWidth(lines[at] + space + part, size, bold) <= room) lines[at] += space + part;
      else { lines[at] += space; lines.push(part); }
    }
    // Each piece whole when it fits a line, else in the next smaller pieces.
    function lay(pieces, space, rest) {
      pieces.forEach(function (piece, i) {
        if (rest && nameWidth(piece, size, bold) > room) rest(piece);
        else add(piece, i ? space : ' ');
      });
    }
    function byHyphen(word) { lay(word.match(/[^-]+-*|-+/g) || [], ''); }
    function byWord(part) { lay(part.split(/\s+/), ' ', byHyphen); }
    lay(String(text || '').trim().split(/\s+(?![^(]*\))/), ' ', byWord);
    return lines;
  }

  /* The ways to set a name on one to `most` lines, in the order tried:
   * whole, then the given names over the family name, then the other
   * breaks between words. */
  function nameSplits(name, most) {
    var words = String(name || '').trim().split(/\s+/).filter(Boolean);
    var out = [[words.join(' ')]];
    var k, j;
    if (most >= 2) {
      for (k = words.length - 1; k >= 1; k--) out.push([words.slice(0, k).join(' '), words.slice(k).join(' ')]);
    }
    if (most >= 3) {
      for (k = words.length - 1; k >= 2; k--) {
        for (j = k - 1; j >= 1; j--) {
          out.push([words.slice(0, j).join(' '), words.slice(j, k).join(' '), words.slice(k).join(' ')]);
        }
      }
    }
    return out;
  }

  /* Lines of the given sizes set one under another as a block centred on
   * 0: each line's baseline, and the block's height. */
  function stackLines(sizes) {
    var total = 0;
    sizes.forEach(function (sz, i) { total += i < sizes.length - 1 ? sz * 1.15 : sz; });
    var at = -total / 2, out = [];
    sizes.forEach(function (sz) { out.push(at + 0.8 * sz); at += sz * 1.15; });
    return { base: out, height: total };
  }

  /* A fan cell's name: whole on as few lines as hold it, at most `most`.
   * `roomFor(n)` gives each line's room when the cell holds n name lines
   * (a cell's lines are shorter at its narrow end). A name no split can
   * hold takes the split that needs least, and only then is a line cut. */
  function cellName(name, size, most, roomFor) {
    var splits = nameSplits(name, most);
    var best = null, bestOver = Infinity;
    for (var i = 0; i < splits.length; i++) {
      var rooms = roomFor(splits[i].length);
      var over = 0;
      splits[i].forEach(function (line, k) { over = Math.max(over, textWidth(line, size) / Math.max(rooms[k], 1)); });
      if (over <= 1) return splits[i];
      if (over < bestOver) { bestOver = over; best = splits[i]; }
    }
    var rooms2 = roomFor(best.length);
    return best.map(function (line, k) { return fit(line, Math.floor(rooms2[k] / (size * 0.56))); });
  }

  // The rings of a phone's fan, from the thinnest tried to the usual.
  var RINGS = { least: 40, usual: 72, step: 4 };

  /* The fan as the frame shows it. In a narrow one, at the three
   * generations a phone opens at, the rings are only as thick as the names
   * on them need, at the usual size: the start person, at the foot, is then
   * on the first screen, with nearly all of the fan across it. No name says
   * less than on the usual rings. */
  function fanSvg(data, state, marks) {
    var tries = [], thick = null;
    if (isSlim(state) && state.gen === 3) {
      for (var a = RINGS.least; a <= RINGS.usual; a += RINGS.step) {
        for (var b = RINGS.least; b <= RINGS.usual; b += RINGS.step) tries.push([a, b]);
      }
      // The lowest fan first, and of two as low the one with its rings alike.
      tries.sort(function (p, q) { return p[0] + p[1] - q[0] - q[1] || Math.abs(p[0] - p[1]) - Math.abs(q[0] - q[1]); });
      var usual = drawFan(data, state, newMarks()).cut;
      tries.some(function (t) { thick = t; return drawFan(data, state, newMarks(), t).cut === usual; });
    }
    return drawFan(data, state, marks, thick).svg;
  }

  /* The fan: the start person at the hub and the ancestors in rings, over
   * the angle the archive's fan_degrees sets (180, 270 or 360). Inner
   * rings write the name along the ring; a ring whose cells are too short
   * for that writes it outward along the radius. Every label stays upright:
   * on the lower half of a wide fan the text is turned the other way. A
   * name reads whole wherever its cell has room: on one line, else the
   * given names over the family name; only a cell of the outer rings too
   * small for either cuts it. The hub grows to hold the start person's
   * name whole, and the drawing ends at the last ring with anyone in it,
   * so a fan of three generations fills its frame. `thick` gives the rings
   * another thickness than the usual. Returns the drawing, and what each
   * cell too small for its name or its years says instead (`cut`). */
  function drawFan(data, state, marks, thick) {
    var G = state.gen, cut = '';
    var span = (data.fan_degrees || 180) * Math.PI / 180;
    var s = slots(data, state.root, G);
    var full = span > Math.PI * 1.01;
    // The hub: the start person's name, on as few lines as keep the hub
    // small, and their years under it.
    var HUB = 13, HUB_YEARS = 10.5;
    var rootName = nameOf(data, state.root, state);
    var rootYears = yearsOf(data, state.root, state);
    function hubLayout(lines) {
      var sizes = lines.map(function () { return HUB; });
      if (rootYears) sizes.push(HUB_YEARS);
      var texts = lines.concat(rootYears ? [rootYears] : []);
      var st = stackLines(sizes);
      // A half hub stands its block on the flat edge; a whole one centres it.
      var shift = full ? 0 : -(st.height / 2 + 9);
      var need = 0;
      texts.forEach(function (t, i) {
        var sz = sizes[i], base = st.base[i] + shift;
        var far = Math.max(Math.abs(base - 0.8 * sz), Math.abs(base + 0.2 * sz));
        var half = textWidth(t, sz, i < lines.length) / 2 + 6;
        need = Math.max(need, Math.sqrt(half * half + far * far));
      });
      return { lines: lines, texts: texts, sizes: sizes, base: st.base.map(function (b) { return b + shift; }),
               r: Math.max(62, Math.ceil(need + 2)) };
    }
    // The smallest hub, but the usual break (given names over the family
    // name) when it needs little more room than the smallest.
    var hubSet = null;
    var hubTries = nameSplits(rootName, 3).map(hubLayout);
    var least = Math.min.apply(null, hubTries.map(function (l) { return l.r; }));
    hubTries.forEach(function (l) { if (!hubSet && l.r <= least * 1.2) hubSet = l; });
    var r0 = hubSet.r;
    var rings = [];
    var r = r0;
    for (var g = 1; g < G; g++) {
      var arcAtMid = (r + 32) * span / Math.pow(2, g);
      var mode = arcAtMid >= 72 ? 'arc' : 'radial';
      // An arc ring holds a name on two or three lines and its years.
      var w = mode === 'arc' ? (thick ? thick[g - 1] : RINGS.usual) : 120;
      rings.push({ mode: mode, rin: r, rout: r + w });
      r += w;
    }
    // The drawing's size comes from the last ring with anything in it.
    var last = 0;
    for (g = 1; g < G; g++) {
      for (var j = Math.pow(2, g); j < Math.pow(2, g + 1); j++) {
        var parentKnown = s.ids[j >> 1] && !isPrivate(data, s.ids[j >> 1], state);
        if (s.ids[j] || (state.walls && parentKnown)) { last = g; break; }
      }
    }
    var R = last ? rings[last - 1].rout : r0, pad = thick ? SLIM.edge : 12;
    var cx = R + pad, cy = R + pad;
    var top = Math.PI / 2 + span / 2;
    var bottom = cy + R * Math.max(0, -Math.cos(span / 2));
    var W = 2 * (R + pad), H = Math.max(bottom, cy + (span > Math.PI ? 0 : 4)) + pad;
    function pt(rad, a) { return (cx + rad * Math.cos(a)).toFixed(1) + ' ' + (cy - rad * Math.sin(a)).toFixed(1); }
    var out = [];
    // Names at 12 or more in the drawing's units, so no name is under 12px
    // on the screen at the size the fan opens at (the frame's `open`).
    var fs = [14, 13, 12.5, 12, 12, 12];
    var smallest = HUB;
    for (g = 1; g <= last; g++) {
      var ring = rings[g - 1];
      var cells = Math.pow(2, g);
      for (var i = 0; i < cells; i++) {
        var n = cells + i;
        var key = s.ids[n];
        var known = s.ids[n >> 1] && !isPrivate(data, s.ids[n >> 1], state);
        if (!key && !(state.walls && known)) continue;
        var a1 = top - i * span / cells, a2 = top - (i + 1) * span / cells;
        var large = (a1 - a2) > Math.PI ? 1 : 0;
        var d = 'M' + pt(ring.rin, a1) + 'L' + pt(ring.rout, a1) + 'A' + ring.rout + ' ' + ring.rout +
          ' 0 ' + large + ' 1 ' + pt(ring.rout, a2) + 'L' + pt(ring.rin, a2) + 'A' + ring.rin + ' ' +
          ring.rin + ' 0 ' + large + ' 0 ' + pt(ring.rin, a1) + 'Z';
        if (!key) {
          marks.empty = true;
          out.push('<g class="chart-empty"><path d="' + d + '"/><title>Not recorded yet</title></g>');
          continue;
        }
        var am = (a1 + a2) / 2, rm = (ring.rin + ring.rout) / 2, deg = am * 180 / Math.PI;
        var x = cx + rm * Math.cos(am), y = cy - rm * Math.sin(am);
        var size = fs[Math.min(g - 1, fs.length - 1)], ysz = size - 1.5;
        smallest = Math.min(smallest, size);
        var hasYears = state.dates && !isPrivate(data, key, state) && !!data.people[key].y;
        var rot, roomFor, most, yearsRoom;
        var spanA = a1 - a2;
        if (ring.mode === 'arc') {
          rot = 90 - deg;
          var flip = Math.sin(am) < -1e-9;
          if (flip) rot += 180;
          // A line set straight across the cell at its own distance from
          // the centre: as long as the cell's sides and outer edge allow.
          var lineRoom = function (base, sz) {
            var mid = base - 0.35 * sz;
            var rad = flip ? rm + mid : rm - mid;
            var half = Math.sqrt(Math.max(0, Math.pow(ring.rout - 1, 2) - Math.pow(rad + 0.5 * sz, 2)));
            if (spanA < Math.PI) half = Math.min(half, (rad - 0.5 * sz) * Math.tan(spanA / 2) - 3);
            return 2 * half - 4;
          };
          most = 1;
          while (most < 3 && stackLines(sizesFor(most + 1)).height <= ring.rout - ring.rin - 6) most++;
          roomFor = function (k) {
            var st = stackLines(sizesFor(k));
            return st.base.slice(0, k).map(function (b) { return lineRoom(b, size); });
          };
          yearsRoom = function (k) {
            var st = stackLines(sizesFor(k));
            return lineRoom(st.base[k], ysz);
          };
        } else {
          rot = -deg;
          if (Math.cos(am) < -1e-9) rot = 180 - deg;
          var along = ring.rout - ring.rin - 10;
          // Lines side by side across the cell, as many as its narrow inner
          // end holds.
          var across = spanA < Math.PI ? 2 * (ring.rin + 5) * Math.tan(spanA / 2) - 2 : Infinity;
          most = 1;
          while (most < 3 && stackLines(sizesFor(most + 1)).height <= across) most++;
          roomFor = function (k) { var a = []; for (var q = 0; q < k; q++) a.push(along); return a; };
          yearsRoom = function () { return along; };
        }
        // `most` counts the name's lines, the years' line (when shown)
        // already set under them.
        var name = nameOf(data, key, state);
        var lines = cellName(name, size, most, roomFor);
        var yrs = hasYears ? fanYears(data, key, state, Math.floor(yearsRoom(lines.length) / (ysz * 0.56)), marks) : '';
        if (lines.join(' ') !== nameSplits(name, 1)[0][0] || yrs !== yearsOf(data, key, state)) cut += n + ' ' + lines.join(' ') + ' ' + yrs + '|';
        var st2 = stackLines(sizesFor(lines.length, !!yrs));
        var body = lines.map(function (line, k) {
          return '<tspan x="0" y="' + st2.base[k].toFixed(1) + '">' + esc(line) + '</tspan>';
        }).join('');
        if (yrs) {
          body += '<tspan class="chart-years" x="0" y="' + st2.base[lines.length].toFixed(1) + '" font-size="' + ysz + '">' +
            esc(yrs) + '</tspan>';
        }
        var tags = nodeTags(data, key, state, '', marks, { weak: s.weak[n], guess: s.guess[n] });
        out.push(tags[0] + '<path d="' + d + '"/><text transform="translate(' + x.toFixed(1) + ' ' + y.toFixed(1) +
          ') rotate(' + rot.toFixed(1) + ')" text-anchor="middle" font-size="' + size + '">' + body + '</text>' + tags[1]);
      }
    }
    // The sizes of a cell's lines: k name lines, and the years when shown.
    function sizesFor(k, withYears) {
      var a = [];
      for (var q = 0; q < k; q++) a.push(size);
      if (withYears !== false && (withYears || hasYears)) a.push(ysz);
      return a;
    }
    var hub = full ?
      '<circle cx="' + cx + '" cy="' + cy + '" r="' + r0 + '"/>' :
      '<path d="M' + (cx - r0) + ' ' + cy + 'A' + r0 + ' ' + r0 + ' 0 0 1 ' + (cx + r0) + ' ' + cy + 'Z"/>';
    var hubText = hubSet.texts.map(function (t, k) {
      var isName = k < hubSet.lines.length;
      return '<text' + (isName ? '' : ' class="chart-years"') + ' x="' + cx + '" y="' + (cy + hubSet.base[k]).toFixed(1) +
        '" text-anchor="middle" font-size="' + hubSet.sizes[k] + '"' + (isName ? ' font-weight="700"' : '') + '>' +
        esc(t) + '</text>';
    }).join('');
    var hubTags = nodeTags(data, state.root, state, 'chart-hub', marks);
    out.push(hubTags[0] + hub + hubText + hubTags[1]);
    return { cut: cut, svg: '<svg class="family-chart chart-fan' + (state.sexes ? ' chart-sexes' : '') + '" data-name-size="' +
      smallest + '" viewBox="0 0 ' +
      W.toFixed(0) + ' ' + H.toFixed(0) + '" role="group" aria-label="Fan chart of the ancestors of ' +
      esc(nameOf(data, state.root, state)) + '">' + out.join('') + '</svg>' };
  }

  /* The pedigree: the start person on the left and each generation of
   * ancestors in a column to the right, father above mother. Each person
   * sits midway between their parents, and a person with no parents drawn
   * takes a row of their own, so a tree with few lines known stays short;
   * the drawing ends at the last generation with anyone in it. In a narrow
   * frame (`isSlim`) its boxes are a phone's.
   * `opts.paper` draws the printed sheet's boxes; `opts.half` (1 or 2)
   * only the start person and the father's or the mother's side, for a
   * chart printed on two sheets. `opts.bw` widens the boxes (and their
   * columns) where the sheet has room, so a long name prints whole. */
  function pedigreeSvg(data, state, marks, opts) {
    opts = opts || {};
    var s = slots(data, state.root, state.gen);
    function shown(n) {
      if (n === 1) return true;
      if (n >= Math.pow(2, state.gen) || (opts.half && sideOf(n) !== opts.half)) return false;
      var known = s.ids[n >> 1] && !isPrivate(data, s.ids[n >> 1], state);
      return !!(s.ids[n] || (state.walls && known));
    }
    var set = (!opts.paper && isSlim(state) ? slimPedigree : widePedigree)(data, state, s, shown, opts);
    var out = [], bw = set.bw, gap = set.gap;
    set.boxes.forEach(function (b, n) {
      var key = s.ids[n];
      if (n > 1) {
        out.push('<path class="chart-line' + (s.weak[n] ? ' chart-line-weak' : '') + (s.guess[n] ? ' chart-line-guess' : '') +
          '" d="M' + (b.x - gap) + ' ' + set.boxes[n >> 1].y.toFixed(1) + 'H' + (b.x - gap / 2) + 'V' + b.y.toFixed(1) + 'H' + b.x + '"/>');
      }
      var rect = '<rect x="' + b.x + '" y="' + (b.y - b.h / 2).toFixed(1) + '" width="' + bw + '" height="' + b.h + '" rx="6"/>';
      if (!key) {
        marks.empty = true;
        // A dashed outline. The Charts page's key says what it is once; a
        // person page's key names "Not recorded", so its box says so too.
        var says = opts.words ? '<text class="chart-empty-text" x="' + (b.x + bw / 2) + '" y="' + (b.y + 4).toFixed(1) +
          '" text-anchor="middle" font-size="12">Not recorded</text>' : '';
        out.push('<g class="chart-empty">' + rect + says + '<title>Not recorded yet</title></g>');
        return;
      }
      var tags = nodeTags(data, key, state, n === 1 ? 'chart-root' : '', marks, { weak: s.weak[n], guess: s.guess[n] });
      out.push(tags[0] + rect + b.words + tags[1]);
    });
    return '<svg class="family-chart chart-pedigree' + (state.sexes ? ' chart-sexes' : '') + '" viewBox="0 0 ' +
      set.W + ' ' + +set.H.toFixed(1) + '" role="group" aria-label="Pedigree chart of ' +
      esc(nameOf(data, state.root, state)) + (opts.half ? (opts.half === 1 ? ': the father’s side' : ': the mother’s side') : '') + '">' +
      out.join('') + '</svg>';
  }

  /* The pedigree's boxes: on a wide screen, and the tighter set a printed
   * sheet takes (boxes closer together, narrower columns, the years a size
   * larger), so five generations print on one sheet with names at 8 points
   * or more. `pitch` is the room each box of the last column takes. */
  var PED = { bw: 180, bh: 40, cw: 212, pitch: 48, years: 10.5, chars: 26 };
  var PED_PAPER = { bw: 168, bh: 30, cw: 180, pitch: 33, years: 11, chars: 23 };

  /* Where the boxes of a pedigree go, and their words, on a wide screen and
   * on paper: {W, H, bw, gap (between two columns), boxes}, `boxes` by the
   * number of each person (`slots`), each {x, y (its middle), h, words}. */
  function widePedigree(data, state, s, shown, opts) {
    var geo = opts.paper ? PED_PAPER : PED;
    var bw = Math.max(geo.bw, opts.bw || 0), bh = geo.bh, cw = geo.cw + (bw - geo.bw);
    var chars = geo.chars + Math.floor((bw - geo.bw) / (12 * 0.56));
    var ys = {}, rows = 0, last = 0;
    (function place(n, g) {
      last = Math.max(last, g);
      var up = [2 * n, 2 * n + 1].filter(shown);
      if (!up.length) { ys[n] = (rows + 0.5) * geo.pitch; rows += 1; return; }
      up.forEach(function (k) { place(k, g + 1); });
      ys[n] = (ys[up[0]] + ys[up[up.length - 1]]) / 2;
    })(1, 0);
    var H = Math.max(rows * geo.pitch, opts.paper ? 2 * geo.pitch : 240), W = 20 + last * cw + bw;
    var shift = (H - rows * geo.pitch) / 2;
    // A name too long for its box takes two lines when the boxes above
    // and below leave room for a taller box, on screen as on paper; only
    // in a packed column (the last of a full chart) is a name still cut.
    var TALL = bh + 13;
    function roomFor(n, g) {
      var lo = 0, hi = H - 2 * shift, y = ys[n];
      for (var k = Math.pow(2, g); k < Math.pow(2, g + 1); k++) {
        if (k === n || ys[k] == null) continue;
        if (ys[k] < y) lo = Math.max(lo, ys[k] + bh / 2); else hi = Math.min(hi, ys[k] - bh / 2);
      }
      return Math.min(y - lo, hi - y) * 2 >= TALL + 6;
    }
    var boxes = [];
    for (var g = 0; g <= last; g++) {
      var cells = Math.pow(2, g);
      for (var i = 0; i < cells; i++) {
        var n = cells + i, key = s.ids[n];
        if (ys[n] == null) continue;
        var x = 10 + g * cw, y = ys[n] + shift;
        var name = key ? nameOf(data, key, state) : '';
        var lines = [fit(name, chars)];
        if (name.length > chars && roomFor(n, g)) {
          var two = nameSplits(name, 2).slice(1).filter(function (l) { return l[0].length <= chars && l[1].length <= chars; });
          lines = two.length ? two[0] : [fit(nameSplits(name, 2)[1] ? nameSplits(name, 2)[1][0] : name, chars),
                                         fit(nameSplits(name, 2)[1] ? nameSplits(name, 2)[1][1] : '', chars)];
        }
        var yrs = key ? yearsOf(data, key, state) : '';
        var above = opts.paper ? -4 : -2, below = opts.paper ? 10 : 13;
        if (lines.length > 1) { above = yrs ? -10 : -3; below = 16; }
        var named = lines.map(function (line, li) {
          return '<text x="' + (x + 10) + '" y="' + (y + (yrs || lines.length > 1 ? above : 4) + li * 13).toFixed(1) + '" font-size="12"' +
            (g === 0 ? ' font-weight="700"' : '') + '>' + esc(line) + '</text>';
        }).join('');
        boxes[n] = { x: x, y: y, h: lines.length > 1 ? TALL : bh, words: named +
          (yrs ? '<text class="chart-years" x="' + (x + 10) + '" y="' + (y + below).toFixed(1) + '" font-size="' + geo.years + '">' +
            esc(yrs) + '</text>' : '') };
      }
    }
    return { W: W, H: H, bw: bw, gap: cw - bw, boxes: boxes };
  }

  /* The same in a narrow frame, so that a phone's first screen shows a
   * person and both parents whole: boxes as wide as the names need, up to
   * what sets two columns side by side, each as tall as its own words, so no
   * name is cut. */
  function slimPedigree(data, state, s, shown) {
    var gap = SLIM.col, edge = SLIM.edge, words = [], ys = [], gens = [], next = 5;
    for (var n = 1; n < Math.pow(2, state.gen); n++) {
      if (shown(n) && s.ids[n]) {
        words[n] = { name: nameOf(data, s.ids[n], state), years: yearsOf(data, s.ids[n], state), bold: n === 1 };
      }
    }
    var bw = setWords(words, SLIM.bw, Math.min(SLIM.most, Math.floor((state.room - 2 * edge - gap) / 2)), SLIM.pad);
    function tall(n) { return Math.max(ROW.bh, (words[n] ? words[n].tall : 0) + 9); }
    /* Place a person, after everyone above them, from `next` down; returns
     * the numbers placed. */
    function place(n, g) {
      gens[n] = g;
      var from = next, up = [2 * n, 2 * n + 1].filter(shown), all = [n];
      up.forEach(function (k) { all = all.concat(place(k, g + 1)); });
      ys[n] = up.length ? (ys[up[0]] + ys[up[up.length - 1]]) / 2 : from + tall(n) / 2;
      // A box taller than those it stands between moves them down.
      var over = Math.max(0, from - (ys[n] - tall(n) / 2));
      all.forEach(function (k) { ys[k] += over; });
      next = Math.max(next + over, ys[n] + tall(n) / 2 + SLIM.row);
      return all;
    }
    place(1, 0);
    var W = 0, boxes = ys.map(function (y, n) {
      var x = edge + gens[n] * (bw + gap), h = tall(n);
      W = Math.max(W, x + bw + edge);
      return { x: x, y: y, h: h, words: words[n] ? writeWords(words[n], x + SLIM.pad, y - h / 2, h) : '' };
    });
    return { W: W, H: next - SLIM.row + 5, bw: bw, gap: gap, boxes: boxes };
  }

  /* Descendants, as an indented list of boxes, for `gen` generations. Each
   * marriage is a row of its own: the husband or wife in a box joined to
   * the person by the double line, and that marriage's children under it.
   * The first marriage sits beside the person; each later one, in date
   * order, is a row after the children of the one before, joined to the
   * person's line. A child whose other parent is known but was never
   * recorded married to the person has a row of its own too: the two
   * parents joined by the same double line with no "m.", the child under
   * them, in its place among the marriages by the year of their first
   * child, so the pedigree, this chart and the family sheet name the same
   * mother and no child hangs under a later wife. Only a child with no
   * other parent recorded hangs from the person directly, before any
   * union row, and the first union then has a row of its own too.
   * Stepchildren are not descendants and are left out (owner's call); an
   * adopted or foster child is labelled so. Nothing is drawn under a
   * Private card.
   *
   * Rows: {kind: 'person', key, depth, nature, mark, from, knot, beside} and
   * {kind: 'wed', key (the husband, wife or other parent), depth, owner,
   * from, year, tie, unwed}; `from` is the row of the person whose line
   * the row hangs from, `knot` the row of the marriage a child hangs from
   * (-1 for a child who hangs from the person's own box), `beside` the
   * first union when it sits on the person's own row; `unwed` marks
   * parents never recorded married.
   *
   * A person met a second time (cousins who married are both on the chart
   * already) is marked `again`, and a couple's children are drawn once: the
   * second box says "shown above", so two boxes never read as two people. */
  function pair(a, b) { return a < b ? a + '|' + b : b + '|' + a; }

  /* The other parent a child's own record names with the same kind of tie as
   * this person's (the birth mother beside the birth father, the adoptive
   * mother beside the adoptive father), never a step-parent: their tie, or
   * null when the record names no such parent, or more than one. `k` is the
   * child's entry under `key` in childrenIndex. */
  function otherParent(data, key, k) {
    var same = ((data.people[k[0]] || {}).p || []).filter(function (t) {
      return t[0] !== key && t[1] !== 'step' && (t[1] || '') === (k[1] || '');
    });
    return same.length === 1 && data.people[same[0][0]] ? same[0] : null;
  }

  /* How many people a folded family hides: `list` (its children) and
   * everyone under them the chart could draw, with their husbands, wives
   * and other parents, each person once however many lines reach them (two
   * cousins who married are two, and so is each of their children once).
   * `known` are the people already beside the fold. Nothing under a
   * Private card is counted, as nothing under one is ever drawn. */
  function countBelow(data, state, kids, list, known) {
    var seen = {}, n = 0, open = [];
    known.forEach(function (k) { seen[k] = true; });
    function add(key) {
      if (seen[key]) return;
      seen[key] = true; n++;
    }
    var walked = {};
    function go(l) { l.forEach(function (k) { add(k[0]); open.push(k[0]); }); }
    go(list);
    while (open.length) {
      var key = open.pop();
      if (walked[key] || isPrivate(data, key, state)) continue;
      walked[key] = true;
      (data.people[key].sp || []).forEach(function (sp) { add(sp[0]); });
      var mine = (kids[key] || []).filter(function (k) { return k[1] !== 'step'; });
      mine.forEach(function (k) { var o = otherParent(data, key, k); if (o) add(o[0]); });
      go(mine);
    }
    return n;
  }

  function descendantRows(data, state) {
    var kids = childrenIndex(data);
    var folds = state.folds;
    var rows = [];
    var seen = {};
    var boxed = {}, familyDrawn = {};
    // Is this the person's second box? A Private card says nothing of who it is.
    function again(key) {
      if (isPrivate(data, key, state)) return false;
      if (boxed[key]) return true;
      boxed[key] = true;
      return false;
    }
    function marriage(owner, sp) {
      var shown = state.dates && !isPrivate(data, sp[0], state) && !isPrivate(data, owner, state);
      // The year to order by, read out of the label whatever its words
      // ("about 1872", "before 1872", "1871 to 1872" all sort as their first year).
      var y = /\d{4}/.exec(String(sp[1] || ''));
      return { key: sp[0], year: shown ? (sp[1] || '') : '', tie: sp[2] || '', when: y ? +y[0] : 0 };
    }
    function walk(key, depth, nature, mark, from, knot) {
      var row = { kind: 'person', key: key, depth: depth, nature: nature || '', mark: mark || '',
                  from: from, knot: knot == null ? -1 : knot, beside: null, again: again(key) };
      var at = rows.length;
      rows.push(row);
      // The line of a child of a couple starts at their knot: tell the
      // marriage a child hangs from it.
      if (row.knot >= 0) {
        var union = rows[row.knot];
        (union.kind === 'wed' ? union : union.beside).hang = true;
      }
      if (isPrivate(data, key, state) || seen[key]) return row;
      seen[key] = true;
      var spouses = (data.people[key].sp || []).map(function (sp) { return marriage(key, sp); });
      // With no folds (a person page) the last generation ends there.
      var mine = !folds && depth >= state.gen - 1 ? [] : (kids[key] || []).filter(function (k) { return k[1] !== 'step'; });
      var groups = spouses.map(function () { return []; });
      var direct = [];
      var others = {};    // other parent never recorded married: key -> union
      mine.forEach(function (k) {
        var ties = ((data.people[k[0]] || {}).p || []).filter(function (t) { return t[0] !== key && t[1] !== 'step'; });
        var parents = ties.map(function (t) { return t[0]; });
        for (var i = 0; i < spouses.length; i++) {
          if (parents.indexOf(spouses[i].key) >= 0) { groups[i].push(k); return; }
        }
        // Where the ties do not say who the couple is, the child hangs from
        // this person alone.
        var other = otherParent(data, key, k);
        if (!other) { direct.push(k); return; }
        var u = others[other[0]];
        if (!u) {
          var born = (data.people[k[0]] || {}).b || 99999;
          // The other parent's own tie to the child carries its mark ('w'
          // weak proof, 'h' a guess) onto that parent's box and the
          // couple's line.
          u = others[other[0]] = { key: other[0], year: '', tie: other[2] || '', unwed: true,
                                   first: born, when: born, kids: [] };
        }
        u.kids.push(k);
      });
      // Each unwed couple takes its place among the marriages by the year
      // its first child was born.
      Object.keys(others).sort(function (a, b) { return others[a].first - others[b].first || (a < b ? -1 : 1); })
        .forEach(function (ok) {
          var u = others[ok];
          var at = spouses.length;
          for (var i = 0; i < spouses.length; i++) {
            if (spouses[i].when && spouses[i].when > u.first) { at = i; break; }
          }
          spouses.splice(at, 0, u);
          groups.splice(at, 0, u.kids);
        });
      var first = 0;
      if (!direct.length && spouses.length) { row.beside = spouses[0]; row.beside.again = again(spouses[0].key); first = 1; }
      // The children of a couple already drawn from the other partner's side
      // are above: not drawn a second time.
      groups = groups.map(function (list, i) {
        var both = pair(key, spouses[i].key);
        if (familyDrawn[both] || !list.length) return [];
        // Folded or not, the family belongs to the couple's first place:
        // one mark for it, and one count.
        familyDrawn[both] = true;
        spouses[i].fold = fold(both, list, [key, spouses[i].key]);
        return spouses[i].fold && !spouses[i].fold.open ? [] : list;
      });
      if (direct.length) {
        row.fold = fold(key, direct, [key]);
        if (row.fold && !row.fold.open) direct = [];
      }
      // A family's fold: open or not, and how many people it hides.
      function fold(id, list, known) {
        if (!folds) return null;
        var open = folds[id] == null ? depth < state.gen - 1 : folds[id];
        var count = open ? 0 : countBelow(data, state, kids, list, known);
        return { id: id, open: open || !count, count: count };
      }
      function under(list, knot) { list.forEach(function (k) { walk(k[0], depth + 1, k[1], k[2], at, knot); }); }
      under(row.beside ? groups[0] : direct, row.beside ? at : -1);
      for (var i = first; i < spouses.length; i++) {
        rows.push({ kind: 'wed', key: spouses[i].key, depth: depth, owner: key, from: at,
                    year: spouses[i].year, tie: spouses[i].tie, unwed: !!spouses[i].unwed, again: again(spouses[i].key), fold: spouses[i].fold });
        under(groups[i], rows.length - 1);
      }
      return row;
    }
    walk(state.root, 0, '', '', -1);
    return rows;
  }

  // The sizes of the Descendants chart, in its own units: names are 12 and
  // years 10.5. A box is as wide as the longest name in the chart, from `bw`
  // up to `most`; a name longer than that goes on to a second line and makes
  // its row taller, so no name is ever cut. `pad` is the room at a box's
  // sides, `ind` the step from one generation to the next, `edge` the room at
  // the drawing's sides. `mw` is the least a marriage line is long; its words
  // (`cw` a letter, and a margin) lengthen every marriage line in the chart to
  // the longest, so the husbands' and wives' boxes stay in one column and no
  // words run into a box. `trunk` is the line down the left of a person's
  // children and `rail` the marriage line that drops from his box to a later
  // wife's row.
  var DESC = { bw: 200, most: 300, pad: 10, ind: 40, edge: 10, mw: 56, cw: 6.2, trunk: 24, rail: 11 };
  // A frame narrower than `under` (three generations of the usual boxes) is
  // drawn so that a couple is seen together, names at their usual size:
  // narrow steps, and boxes as wide as the names need up to what leaves room
  // for the deepest couple side by side. That room never takes a box under
  // `keep`. A marriage line's words wider than `label` go on to a second
  // line. The pedigree has the same boxes there, `col` between its columns
  // and `row` between two boxes in one.
  var SLIM = { under: 556, bw: 96, keep: 106, most: 137, pad: 7, ind: 16, edge: 3, mw: 40, label: 45, trunk: 11, rail: 4.5, col: 16, row: 8 };
  // A row is `bh` tall with one line of name and one of years. `gap` is
  // between two rows, `name` and `years` from one line of each to the next.
  var ROW = { bh: 36, gap: 12, name: 14, years: 13 };

  /* Does the frame a chart opens in call for a phone's boxes? `state.room`
   * is its width in the drawing's units (none: a wide one). */
  function isSlim(state) { return state.room > 0 && state.room < SLIM.under; }

  /* Set the words of a chart's boxes ({name, years, bold} each) in boxes of
   * one width: as wide as they need, from `least` up to `most`, and a longer
   * name on more lines. One word too long for a line makes every box wider.
   * Leaves each with its `lines` of name and of years and how `tall` they
   * stand, and returns the width. */
  function setWords(list, least, most, pad) {
    var wide = least, room = most - 2 * pad;
    list.forEach(function (w) {
      w.lines = [wrapLines(w.name, room, 12, w.bold), w.years ? wrapLines(w.years, room, 10.5) : []];
      w.tall = w.lines[0].length * ROW.name + w.lines[1].length * ROW.years;
      w.lines[0].forEach(function (t) { wide = Math.max(wide, Math.ceil(nameWidth(t.trim(), 12, w.bold) + 2 * pad)); });
      w.lines[1].forEach(function (t) { wide = Math.max(wide, Math.ceil(nameWidth(t.trim(), 10.5) + 2 * pad)); });
    });
    return wide > most ? setWords(list, least, wide, pad) : wide;
  }

  /* The words of a box `h` tall with its top at `y`, in the middle of it. */
  function writeWords(w, x, y, h) {
    var top = Math.round(y + (h - w.tall) / 2 + 10.5);
    // One text in several lines, so a name reads as one.
    function write(texts, from, step, attrs) {
      return '<text' + attrs + ' x="' + x + '" y="' + from + '">' + (texts.length > 1 ? texts.map(function (t, i) {
        return '<tspan x="' + x + '" y="' + (from + i * step) + '">' + esc(t) + '</tspan>';
      }).join('') : esc(texts[0])) + '</text>';
    }
    return write(w.lines[0], top, ROW.name, ' font-size="12"' + (w.bold ? ' font-weight="700"' : '')) +
      (w.lines[1].length ? write(w.lines[1], top + w.lines[0].length * ROW.name, ROW.years, ' class="chart-years" font-size="10.5"') : '');
  }

  function descendantsSvg(data, state, marks, opts) {
    return descendantsDrawing(data, state, marks, opts).svg();
  }

  /* The chart measured and drawn once: {rows, W, H, cut(i), svg(from, to)},
   * where svg() is the whole of it, svg(from, to) only those rows, for one
   * printed page, and cut(i) the height a page is cut at over row i.
   * `opts` (paper only): {ind, bw}, a narrower step and narrower boxes, when
   * the paper has no room for the usual ones. */
  function descendantsDrawing(data, state, marks, opts) {
    var rows = descendantRows(data, state);
    var slim = !opts && isSlim(state);
    var size = slim ? SLIM : DESC, ind = (opts && opts.ind) || size.ind, mw = size.mw;
    var least = size.bw, most = size.most;
    // Each piece with the first and last row it touches.
    var lines = [], boxes = [], W = 0, now = 0;
    function line(text, a, b) { lines.push([a, b, text]); }
    function put(text) { boxes.push([now, now, text]); }
    function wedOf(row) { return row.kind === 'wed' ? row : row.beside; }
    function foldWords(f) { return f.open ? '' : '+ ' + f.count + (slim ? '' : ' below'); }
    function foldWide(f) { return f.open ? 22 : Math.ceil(slim ? nameWidth(foldWords(f), 12, true) + 16 : textWidth(foldWords(f), 12, true) + 18); }

    // The marriage lines first: the boxes share what they leave.
    var deepest = 0;
    rows.forEach(function (row) {
      var m = wedOf(row);
      if (!m) return;
      deepest = Math.max(deepest, row.depth);
      var words = m.year ? 'm. ' + wordYears(m.year) : '';
      m.words = slim ? wrapLines(words, size.label, 10.5).map(function (t) { return t.trim(); }) : [words];
      m.words.forEach(function (t) { mw = Math.max(mw, Math.ceil(slim ? nameWidth(t, 10.5) + 6 : t.length * size.cw + 10)); });
      m.sheet = row.depth === 0 && state.sheets ? state.sheets[m.key] : null;
      if (slim && m.fold) mw = Math.max(mw, foldWide(m.fold) + 4);
    });
    if (slim) {
      var beside = function (depth) { return Math.floor((state.room - 2 * size.edge - depth * ind - mw) / 2); };
      most = Math.min(most, Math.max(beside(deepest), Math.min(size.keep, beside(0)), least));
    }
    if (opts && opts.bw) { least = Math.min(least, opts.bw); most = opts.bw; }

    /* What a box says. */
    function say(key, note, again, bold) {
      var yrs = yearsOf(data, key, state);
      return { name: nameOf(data, key, state) + note, years: again ? (yrs ? yrs + ' (shown above)' : 'shown above') : yrs, bold: bold };
    }
    var words = [];
    rows.forEach(function (row) {
      var m = wedOf(row);
      if (row.kind === 'person') {
        var note = row.nature && !isPrivate(data, row.key, state) ? ' (' + (row.nature === 'adoptive' ? 'adopted' : row.nature) + ')' : '';
        words.push(row.said = say(row.key, note, row.again, row.depth === 0));
      }
      if (m) words.push(m.said = say(m.key, '', m.again));
    });
    var bw = setWords(words, least, most, size.pad);
    // As tall as the taller of its boxes: nine units round its lines.
    rows.forEach(function (row) {
      row.h = Math.max(ROW.bh, Math.max(row.said.tall, row.beside ? row.beside.said.tall : 0) + 9);
    });
    var y = slim ? 8 : size.edge;
    rows.forEach(function (row, i) {
      row.x = size.edge + row.depth * ind;
      // Words of two lines over a marriage line can need more than the gap.
      var m = wedOf(row), over = m && slim ? Math.ceil((m.fold || m.sheet ? 17 : 11) + 11 * (m.words.length - 1) - row.h / 2) : 0;
      y = i ? y + Math.max(0, over) : Math.max(y, over + 9);
      row.y = y;
      y += row.h + ROW.gap;
    });
    // The marriage lines' columns: where a husband's or wife's box starts.
    function wedX(x) { return x + bw + mw; }

    /* The mark that folds a family, right of the couple (or of a person
     * whose children have no other parent here): a minus in a ring while it
     * is open, "+ 14 below" while it is folded. On a phone a couple fills
     * the screen's width, so it sits on their marriage line. */
    function fold(f, row, right, who) {
      if (!f || (opts && f.open)) return;    // nothing to press on paper
      if (slim && !f.open) marks.more = marks.more || f.count;
      var words = foldWords(f), w = foldWide(f), cy = row.y + row.h / 2;
      var left = slim ? row.x + bw + mw / 2 - w / 2 : right + 10;
      var label = f.open ? 'Fold away the family of ' + who :
        'Show the family of ' + who + ', ' + (f.count === 1 ? '1 person' : f.count + ' people') + ' below';
      put('<g class="chart-fold' + (f.open ? ' chart-fold-open' : '') + '" data-fold="' + esc(f.id) +
        (opts ? '">' : '" tabindex="0" role="button" aria-expanded="' + f.open + '" aria-label="' + esc(label) + '">') +
        '<rect class="chart-fold-hit" x="' + (left - 4) + '" y="' + (cy - 18) + '" width="' + (w + 8) + '" height="36"/>' +
        '<rect class="chart-fold-mark" x="' + left + '" y="' + (cy - 11) + '" width="' + w + '" height="22" rx="11"/>' +
        (f.open ? '<path d="M' + (left + 7) + ' ' + cy + 'h8"/>' :
          '<text x="' + (left + w / 2) + '" y="' + (cy + 4.2) + '" text-anchor="middle" font-size="12" font-weight="700">' + words + '</text>') +
        '</g>');
      W = Math.max(W, left + w + size.edge);
    }
    function couple(a, b) {
      return [a, b].map(function (k) { return isPrivate(data, k, state) ? 'a living relative' : nameOf(data, k, state); }).join(' and ');
    }
    function box(key, x, row, said, extra, flags) {
      var tags = nodeTags(data, key, state, extra, marks, flags);
      if (flags.again) tags[0] = tags[0].replace(/ aria-label="([^"]*)"/, ' aria-label="$1, shown above"');
      put(tags[0] + '<rect x="' + x + '" y="' + row.y + '" width="' + bw + '" height="' + row.h + '" rx="6"/>' +
        writeWords(said, x + size.pad, row.y, row.h) + tags[1]);
      W = Math.max(W, x + bw + size.edge);
    }
    function wed(owner, m, row) {
      // The double line from the person's box edge to the husband's or
      // wife's box, "m. 1898" over it. The children of the couple hang from
      // its knot: the middle of the line, below it, along the gap under the
      // row and over to the line down the left of the children.
      var x = row.x;
      var mark = marriageMark(x + bw, wedX(x), row.y + row.h / 2, m.words.filter(Boolean),
        { weak: m.tie === 'w', guess: m.tie === 'h', sheet: m.sheet, raise: slim && !!m.fold });
      line(mark.svg, now, now);
      if (m.hang) {
        line('<path class="chart-line" d="M' + (x + bw + mw / 2) + ' ' + mark.below +
          'V' + (row.y + row.h + ROW.gap / 2) + 'H' + (x + size.trunk) + '"/>', now, now);
      }
      box(m.key, wedX(x), row, m.said, 'chart-spouse', { weak: m.tie === 'w', guess: m.tie === 'h', again: m.again });
      if (mark.sheet) put(mark.sheet);
      fold(m.fold, row, wedX(x) + bw, couple(owner, m.key));
    }
    // A later husband or wife has a row of her own, joined to the person by
    // the marriage line alone: two lines drop from the left of his box, clear
    // of his children's line, to each such row in turn and run along it to
    // her box. The children's line never comes near.
    var later = {};
    rows.forEach(function (row, i) { if (row.kind === 'wed') (later[row.from] = later[row.from] || []).push(i); });
    Object.keys(later).forEach(function (from) {
      var p = rows[from], r = p.x + size.rail, xe = p.x + bw, inner = p.y + p.h, outer = p.y + p.h, last = later[from].length - 1;
      // One path for each wife, drawn as her marriage is (a weak proof is
      // dashed, a guess dotted), so a long line to a guessed wife never
      // reads as a recorded one.
      later[from].forEach(function (j, n) {
        var w = rows[j], y = w.y + w.h / 2;
        var d = 'M' + (r + 1.5) + ' ' + inner + 'V' + (y - 1.5) + 'H' + xe;
        d += 'M' + (r - 1.5) + ' ' + outer + 'V' + (y + 1.5);
        d += n < last ? 'M' + (r + 1.5) + ' ' + (y + 1.5) + 'H' + xe : 'H' + xe;
        line('<path class="chart-marriage chart-marriage-rail' + (w.tie === 'w' ? ' chart-line-weak' : '') +
          (w.tie === 'h' ? ' chart-line-guess' : '') + '" d="' + d + '"/>', n ? later[from][n - 1] : +from, j);
        inner = outer = y + 1.5;
      });
    });
    rows.forEach(function (row, i) {
      now = i;
      if (row.kind === 'wed') { wed(row.owner, row, row); return; }
      if (row.from >= 0) {
        // A child's line runs down the left of the person it hangs from to
        // the child's box. It starts at the knot between the child's parents
        // when both are on the chart (`wed` draws that far), else at the
        // box of the one parent the chart has.
        var p = rows[row.from], knot = rows[row.knot], start = knot ? knot.y + knot.h + ROW.gap / 2 : p.y + p.h;
        line('<path class="chart-line' + (row.mark === 'w' ? ' chart-line-weak' : '') + (row.mark === 'h' ? ' chart-line-guess' : '') +
          '" d="M' + (p.x + size.trunk) + ' ' + start + 'V' + (row.y + row.h / 2) + 'H' + row.x + '"/>',
          row.knot >= 0 ? row.knot : row.from, i);
      }
      box(row.key, row.x, row, row.said, row.depth === 0 ? 'chart-root' : '', { weak: row.mark === 'w', guess: row.mark === 'h', again: row.again });
      fold(row.fold, row, row.x + bw, nameOf(data, row.key, state));
      if (row.beside) wed(row.key, row.beside, row);
    });
    var end = rows[rows.length - 1], H = end.y + end.h + ROW.gap + 10;
    W = Math.ceil(W);
    // Where a page is cut: over row i's box, under the line that leaves the
    // knot of the row above it.
    function cut(i) { return i <= 0 ? 0 : i >= rows.length ? H : rows[i].y - 3; }
    return { rows: rows, W: W, H: H, cut: cut, svg: function (from, to) {
      if (from == null) { from = 0; to = rows.length; }
      function part(list) {
        return list.filter(function (p) { return p[0] < to && p[1] >= from; }).map(function (p) { return p[2]; }).join('');
      }
      return '<svg class="family-chart chart-descendants' + (state.sexes ? ' chart-sexes' : '') + '" viewBox="0 ' + cut(from) + ' ' + W + ' ' +
        (cut(to) - cut(from)) + '" role="group" aria-label="Descendants of ' + esc(nameOf(data, state.root, state)) + '">' +
        part(lines) + part(boxes) + '</svg>';
    } };
  }

  /* How Descendants goes to paper: {orient, scale, width, pages: [{svg,
   * share, title, note}]}. On one sheet when its names hold 8 points
   * there; else on as many as it needs, cut between two rows, each under
   * the start person's name and a line that says whose children or
   * marriages the page goes on with. The reader's orientation stands; when
   * they chose none (`state.turned` is false) one sheet is turned the way
   * the chart prints larger, and several are upright, or on their side when
   * the chart is too wide to stand. `share` is the drawing's width as a
   * part of the paper's. */
  var PAGE_WORDS = 150;    // the room for the title and the key, in pixels

  function descendantsPages(data, state, marks) {
    marks = marks || newMarks();
    var own = shaded(state), floor = PRINT_NAME_PT * 4 / 3 / 12, years = PRINT_YEARS_PT * 4 / 3 / 10.5;
    own.plain = true;
    floor = Math.max(floor, years);
    function sheet(orient) {
      // A sheet stands as high as it is wide when turned.
      return [paperRoom(state.paper, orient)[0], paperRoom(state.paper, orient === 'portrait' ? 'landscape' : 'portrait')[0] - PAGE_WORDS];
    }
    var ways = state.turned ? [state.orient] : ['landscape', 'portrait'];
    var usual = descendantsDrawing(data, own, marks, {}), best = null;
    ways.forEach(function (o) {
      var s = sheet(o), scale = Math.min(s[0] / usual.W, s[1] / usual.H, 1.4);
      if (scale >= floor && (!best || scale > best.scale)) best = { orient: o, scale: scale, drawn: usual, tall: Infinity };
    });
    if (!best) {
      // Narrower steps, then narrower boxes, before the type gets too small.
      var tries = [{}, { ind: 30 }], tight = [{ ind: 22 }, { ind: 14 }, { ind: 14, bw: 200 }, { ind: 12, bw: 150 }];
      if (!state.turned) ways = ['portrait', 'landscape'];
      ways.forEach(function (o, n) {
        var s = sheet(o);
        tries.concat(n === ways.length - 1 ? tight : []).forEach(function (t, k, all) {
          if (best) return;
          var d = k ? descendantsDrawing(data, own, newMarks(), t) : usual;
          var scale = Math.min(1, s[0] / d.W);
          if (scale < floor && !(n === ways.length - 1 && k === all.length - 1)) return;
          best = { orient: o, scale: scale, drawn: d, tall: s[1] / scale };
        });
      });
    }
    var rows = best.drawn.rows, pages = [], wide = sheet(best.orient)[0];
    function who(key) { return isPrivate(data, key, state) ? 'a living relative' : nameOf(data, key, state); }
    /* Whose family a page goes on with, from its first row. */
    function goesOn(i) {
      var row = rows[i];
      if (row.kind === 'wed') {
        var p = data.people[row.owner], yrs = wordYears(yearsOf(data, row.owner, state));
        return who(row.owner) + (yrs ? ', ' + yrs : '') + ', ' + (p.s === 'm' ? 'his' : p.s === 'f' ? 'her' : 'their') + ' marriages continued';
      }
      var union = row.knot >= 0 ? rows[row.knot] : null;
      var parents = !union ? who(rows[row.from].key) :
        union.kind === 'wed' ? who(union.owner) + ' and ' + who(union.key) : who(union.key) + ' and ' + who(union.beside.key);
      var earlier = rows.slice(0, i).some(function (r) { return r.kind === 'person' && r.from === row.from && r.knot === row.knot; });
      return 'Children of ' + parents + (earlier ? ', continued' : '');
    }
    for (var i = 0, next; i < rows.length; i = next) {
      // As many whole rows as the sheet is tall.
      for (next = i + 1; next < rows.length && rows[next].y + rows[next].h + 3 - best.drawn.cut(i) <= best.tall;) next++;
      pages.push({ svg: best.drawn.svg(i, next), share: best.scale * best.drawn.W / wide,
                   title: i ? TITLES.descendants + ' ' + nameOf(data, state.root, state) + ', continued' : chartTitle(data, state),
                   note: i ? goesOn(i) : '' });
    }
    return { orient: best.orient, scale: best.scale, pages: pages };
  }

  /* The hourglass of a person page: the parents above the person, joined
   * by the double line and centred as a pair over the person, with one
   * line from the middle of theirs down to the person; then the person's
   * marriages in one line, left to right in date order with the person in
   * the middle, each joined by the double line with "m. 1871" over it and,
   * where the couple has one, the family group sheet symbol on it; each
   * marriage's children hang from a line dropped from the middle of the
   * marriage below both lines. A marriage with more children than fit
   * across the reader's screen hangs them in rows. Children with no
   * marriage recorded hang from the person, and the groups the line has no
   * place for (stepchildren, a middle husband's other children) sit under
   * it with their words.
   *
   * `model` is the page's own hourglass, worked out by fha site under the
   * site's privacy rules (each box already Private, left out or shown):
   * {name, parents: [box], line: [cell], extra: [cell]}; a cell is
   * {type: 'box', box, stepfam} or {type: 'union', kind ('marriage' for a
   * marriage), short ("m. 1871"), label (said in full), children: [box],
   * caption, stepfam, sheet: {href, title}}; a box is {kind (shown, stub,
   * private, empty), name, url, years, me, step, stepfam, sex, hypothesis}.
   * `opts.width` is the room on the screen, `opts.step` false leaves the
   * step-family out.
   *
   * A person married three times or more (#773): in one line a wife sat
   * between two husbands, or a husband between two wives, and read as
   * married to both. Then `model.stack` holds every marriage but the one in
   * the line, each a marriage cell with its `spouse`, its `order` (its
   * number in marriage order, shown before "m. 1881" when `numbered`) and
   * its children, which are not drawn: the stack sits on the person's
   * left, each husband or wife on a double line of their own from a short
   * stem at the person's side, joined to the person and nobody else. One
   * with children carries a "Show 2 children" link (`show`, the marriage's
   * number) that draws the hourglass again from `model.swap[show]`, that
   * marriage in the line (`opts.main`). */
  var HG = { bw: 150, bh: 50, mw: 56, gap: 16, kgap: 24, up: 34, down: 34, drop: 12, rowGap: 24,
             stem: 20, sw: 124, srow: 82, link: 18, sclear: 20 };

  /* The hourglass to draw: the page's own, or the way `main` (a
   * marriage's number) names in its `swap`. */
  function hgModel(model, main) {
    var way = main && model && model.swap ? model.swap[main] : null;
    if (!way) return model || {};
    var out = {};
    Object.keys(model).forEach(function (k) { out[k] = model[k]; });
    out.line = way.line; out.extra = way.extra; out.stack = way.stack;
    return out;
  }

  /* The words over a marriage's double line: "m. 1881", and its number
   * first ("2. m. 1881") when the stacked hourglass numbers its marriages. */
  function hgWords(c) {
    return c.short ? (c.numbered && c.order ? c.order + '. ' : '') + c.short : '';
  }

  /* Paper: the width of a printed page's text in CSS pixels (A4 or Letter
   * with the site's 1.5cm margins), and the smallest the tree may be
   * shrunk to fit it and still be read. Past that the page prints the
   * family as the plain list the page carried before the drawing. The
   * drawing must also fit one sheet's height (Letter, the shorter, less
   * the "Family" heading kept with it): a drawing cannot break between
   * its boxes, and one taller than a sheet would be cut through them. */
  var PRINT_WIDTH = 680, MIN_PRINT_SCALE = 0.8, PRINT_HEIGHT = 880;

  /* What a drawing of `width` CSS pixels shrinks to on paper. */
  function printScale(width) { return Math.min(1, PRINT_WIDTH / Math.max(width, 1)); }

  function svgWidth(svg) {
    var m = /viewBox="0 0 ([\d.]+) /.exec(svg || '');
    return m ? parseFloat(m[1]) : 0;
  }

  function svgHeight(svg) {
    var m = /viewBox="0 0 [\d.]+ ([\d.]+)"/.exec(svg || '');
    return m ? parseFloat(m[1]) : 0;
  }

  /* Whether a drawing prints readably on one sheet. */
  function fitsPaper(svg) {
    var scale = printScale(svgWidth(svg));
    return scale >= MIN_PRINT_SCALE && svgHeight(svg) * scale <= PRINT_HEIGHT;
  }

  /* A view of the person page's tree drawn for the paper: at the paper's
   * width; when the hourglass is still too wide to read once shrunk to the
   * page, without the step-family, and then with each marriage on its own
   * row; null when even that is too wide (the page then prints its plain
   * list). `note` says when the step-family was left off. */
  function paperView(cfg, view, step, main) {
    var fits = function (d) { return fitsPaper(d.svg); };
    // Paper has no "Show" link: a stack hiding children prints with each
    // marriage on its own row, every marriage's children under it.
    var hidden = view === 'hourglass' && (hgModel(cfg.hourglass, main).stack || []).some(function (s) {
      return (s.children || []).length;
    });
    if (hidden) {
      var rows = personView(cfg, view, PRINT_WIDTH, step, true, main);
      if (!fits(rows)) return null;
      if (step && personView(cfg, view, PRINT_WIDTH, step, false, main).marks.step) rows.note = 'Step-family left off to fit the page.';
      return rows;
    }
    var full = personView(cfg, view, PRINT_WIDTH, step, false, main);
    if (fits(full) || view !== 'hourglass') return fits(full) ? full : null;
    var tries = [personView(cfg, view, PRINT_WIDTH, false, false, main), personView(cfg, view, PRINT_WIDTH, false, true, main)];
    for (var i = 0; i < tries.length; i++) {
      if (!fits(tries[i])) continue;
      if (step && full.marks.step && !tries[i].marks.step) tries[i].note = 'Step-family left off to fit the page.';
      return tries[i];
    }
    return null;
  }


  /* A child who is not the person's by birth: the word after the name
   * ("Arno Hartley (adopted)"), as Descendants writes it. A long name is
   * shortened, never the word. */
  function hgLines(b, text) {
    if (!b.tie) return nameLines(text, HG.bw, 12);
    var note = '(' + b.tie + ')', chars = Math.floor((HG.bw - 14) / (12 * 0.55));
    var lines = nameLines(text, HG.bw, 12);
    var last = lines[lines.length - 1];
    if (last.length + 1 + note.length <= chars) lines[lines.length - 1] = last + ' ' + note;
    else if (lines.length < 2) lines.push(note);
    else lines[1] = fit(last, chars - note.length - 1) + ' ' + note;
    return lines;
  }

  function hgBox(b, x, y, marks) {
    var cls = 'chart-node';
    var text = b.name || '';
    if (b.kind === 'private') { cls += ' chart-private'; marks.priv = true; text = 'Private'; }
    else if (b.kind === 'empty') { cls = 'chart-empty'; marks.empty = true; text = 'Not recorded'; }
    else {
      if (b.sex === 'm' || b.sex === 'f') { cls += ' chart-sex-' + b.sex; marks.sex = true; }
      if (b.hypothesis) { cls += ' chart-guess'; marks.guess = true; }
    }
    if (b.me) cls += ' chart-root';
    if (b.step) { cls += ' chart-step'; marks.step = true; }
    var link = b.kind === 'shown' && b.url && !b.me;
    var lines = b.kind === 'shown' || b.kind === 'stub' ? hgLines(b, text) : [text];
    var yrs = b.kind === 'shown' || b.kind === 'stub' ? (b.years || '') : '';
    var n = lines.length + (yrs ? 1 : 0);
    var cx = x + HG.bw / 2;
    var ty = y + HG.bh / 2 - (n - 1) * 7 + 4;
    var body = '<rect x="' + x + '" y="' + y + '" width="' + HG.bw + '" height="' + HG.bh + '" rx="6"/>';
    lines.forEach(function (line, i) {
      body += '<text x="' + cx + '" y="' + (ty + i * 14) + '" text-anchor="middle" font-size="12"' +
        (b.me ? ' font-weight="700"' : '') + (b.kind === 'empty' ? ' class="chart-empty-text"' : '') + '>' + esc(line) + '</text>';
    });
    if (yrs) {
      body += '<text class="chart-years" x="' + cx + '" y="' + (ty + lines.length * 14) + '" text-anchor="middle" font-size="10.5">' +
        esc(yrs) + '</text>';
    }
    if (b.kind === 'empty') body += '<title>Not recorded yet</title>';
    if (b.hypothesis) body += '<title>An unsourced hypothesis</title>';
    var label = text + (b.tie ? ' (' + b.tie + ')' : '') + (yrs ? ', ' + yrs : '');
    if (link) return '<a href="' + esc(b.url) + '" class="' + cls + '" aria-label="' + esc(label) + '">' + body + '</a>';
    return '<g class="' + cls + '"' + (b.me ? ' aria-current="page"' : '') + '>' + body + '</g>';
  }

  /* How many children go across in one row: as many as fit the screen,
   * shared between the marriages that have children, and an even number
   * when there is more than one row, so the line down to the next row
   * runs between two boxes. */
  function hgColumns(count, width, groups) {
    var across = Math.max(2, Math.floor(((width || 900) + HG.gap) / (HG.bw + HG.gap)));
    var cap = Math.max(2, Math.floor(across / Math.max(groups, 1)));
    if (count <= cap) return count;
    return Math.max(2, cap - cap % 2);
  }

  function hgBlockWidth(cols) { return cols * HG.bw + (cols - 1) * HG.gap; }

  /* Children hung in rows of `cols`, the rows centred on `centre` (cx when
   * not given), under the point (cx, from): a line down from there to a bar
   * over each row, a short drop to each child. Each box goes into
   * out.items with its place, for the reading order. */
  function hgKids(kids, cols, cx, from, top, dashed, marks, out, centre) {
    var line = 'chart-line' + (dashed ? ' chart-line-step' : '');
    var mid = centre == null ? cx : centre;
    var rows = Math.ceil(kids.length / cols);
    var lastBar = top - HG.drop;
    var left = Infinity, right = -Infinity, bottom = top;
    for (var r = 0; r < rows; r++) {
      var row = kids.slice(r * cols, (r + 1) * cols);
      var w = hgBlockWidth(row.length);
      var x0 = mid - w / 2;
      var y = top + r * (HG.bh + HG.rowGap);
      var bar = y - HG.drop;
      lastBar = bar;
      var first = x0 + HG.bw / 2, last = x0 + w - HG.bw / 2;
      // Only the first bar reaches over to the marriage: the rows below it
      // hang from the middle of the block, between two boxes, so no line runs
      // through a child and makes the next row look like their children.
      var tie = from != null && r === 0 ? cx : mid;
      out.lines.push('<path class="' + line + '" d="M' + Math.min(first, tie) + ' ' + bar + 'H' + Math.max(last, tie) + '"/>');
      row.forEach(function (b, i) {
        var bx = x0 + i * (HG.bw + HG.gap);
        out.lines.push('<path class="' + line + '" d="M' + (bx + HG.bw / 2) + ' ' + bar + 'V' + y + '"/>');
        out.items.push({ y: y, x: bx, svg: hgBox(b, bx, y, marks) });
      });
      left = Math.min(left, x0); right = Math.max(right, x0 + w); bottom = y + HG.bh;
    }
    var firstBar = top - HG.drop;
    if (from != null) {
      out.lines.push('<path class="' + line + '" d="M' + cx + ' ' + from + 'V' + (mid === cx ? lastBar : firstBar) + '"/>');
      if (mid !== cx && lastBar > firstBar) out.lines.push('<path class="' + line + '" d="M' + mid + ' ' + firstBar + 'V' + lastBar + '"/>');
    }
    return { left: left, right: right, bottom: bottom };
  }

  /* The hourglass read (and tabbed through) a family at a time, the
   * drawing unchanged: after the parents, each marriage in line order with
   * its two partners, its sheet and its children row by row; the person's
   * children with no marriage recorded follow the person's first family. */
  function hgReadingOrder(cells, parts, mine, items) {
    var done = [], meDone = false, mineDone = false;
    function emit(i) {
      if (i < 0 || i >= cells.length || done[i]) return;
      done[i] = true;
      Array.prototype.push.apply(items, parts[i].items);
      if (cells[i].type === 'box' && cells[i].box && cells[i].box.me) meDone = true;
    }
    function emitMine() {
      if (meDone && !mineDone) { mineDone = true; Array.prototype.push.apply(items, mine.items); }
    }
    cells.forEach(function (c, i) {
      if (c.type !== 'union') return;
      emit(i - 1); emit(i + 1); emit(i);
      emitMine();
    });
    cells.forEach(function (c, i) { emit(i); emitMine(); });
    if (!mineDone) Array.prototype.push.apply(items, mine.items);
  }

  /* The hourglass for a narrow sheet of paper, each marriage on its own
   * row as in Descendants: the parents over the person, the first marriage
   * beside the person, each later one tied to a line down the person's
   * left, each marriage's children in rows of up to three under it, and
   * the person's children with no marriage recorded hung from that line
   * last. The step-family is left out. Read a family at a time. */
  function hgStackedSvg(model, opts, marks) {
    var cells = (model.line || []).filter(function (c) { return !c.stepfam; });
    var parents = model.parents || [];
    var lines = [], items = [];
    var minX = Infinity, maxX = -Infinity, maxY = 0;
    function span(l, r, b) { minX = Math.min(minX, l); maxX = Math.max(maxX, r); maxY = Math.max(maxY, b); }
    var isMe = function (c) { return c && c.type === 'box' && c.box && c.box.me; };
    var me = null, unions = [], meKids = [], used = [];
    cells.forEach(function (c, i) {
      if (isMe(c)) { me = c.box; return; }
      if (c.type !== 'union') return;
      if (c.kind !== 'marriage') { meKids = meKids.concat(c.children || []); return; }
      var at = [i - 1, i + 1].filter(function (j) {
        return cells[j] && cells[j].type === 'box' && !isMe(cells[j]) && !used[j];
      })[0];
      if (at != null) used[at] = true;
      unions.push({ c: c, spouse: at != null ? cells[at].box : null });
    });
    (model.extra || []).forEach(function (c) {
      if (!c.stepfam && c.type === 'union' && c.kind === 'other') meKids = meKids.concat(c.children || []);
    });
    // The stacked marriages, each in its place in marriage order.
    (model.stack || []).forEach(function (s) { unions.push({ c: s, spouse: s.spouse }); });
    if (model.stack) unions.sort(function (a, b) { return (a.c.order || 0) - (b.c.order || 0); });
    var trunk = 16, kidsLeft = trunk + HG.kgap;
    var top = parents.length ? HG.bh + HG.up : 0;
    var meCx = HG.bw / 2;
    if (parents.length) {
      var pw = parents.length * HG.bw + (parents.length - 1) * HG.mw;
      var px = meCx - pw / 2;
      parents.forEach(function (b, i) { items.push(hgBox(b, px + i * (HG.bw + HG.mw), 0, marks)); });
      var from = HG.bh;
      if (parents.length === 2) {
        var pm = marriageMark(px + HG.bw, px + HG.bw + HG.mw, HG.bh / 2, '', {});
        lines.push(pm.svg);
        from = pm.below;
      }
      lines.push('<path class="chart-line" d="M' + meCx + ' ' + from + 'V' + top + '"/>');
      span(px, px + pw, HG.bh);
    }
    if (me) items.push(hgBox(me, 0, top, marks));
    span(0, HG.bw, top + HG.bh);
    var trunkEnd = null;
    // Up to three across in one row; more go in rows of two, so the line
    // down to the next row runs between two boxes.
    var colsFor = function (n) { return n <= 3 ? n : 2; };
    unions.forEach(function (u, k) {
      var kids = u.c.children || [];
      var cols = kids.length ? colsFor(kids.length) : 0;
      var half = cols ? hgBlockWidth(cols) / 2 : 0;
      // Room for the words over the line, "3. m. about 1909" the longest.
      var mw = Math.max(HG.mw, 2 * (kidsLeft + half - HG.bw), hgWords(u.c).length * 5.8 + 14);
      var y = k === 0 ? top : maxY + HG.rowGap + 16;
      if (k > 0) {
        lines.push('<path class="chart-line" d="M' + trunk + ' ' + (y + HG.bh / 2) + 'H' + HG.bw + '"/>');
        trunkEnd = y + HG.bh / 2;
      }
      var m = marriageMark(HG.bw, HG.bw + mw, y + HG.bh / 2, hgWords(u.c), { title: u.c.label, sheet: u.c.sheet });
      lines.push(m.svg);
      if (u.spouse) items.push(hgBox(u.spouse, HG.bw + mw, y, marks));
      if (m.sheet) items.push(m.sheet);
      span(HG.bw, HG.bw + mw + HG.bw, y + HG.bh);
      if (kids.length) {
        var out = { lines: lines, items: [] };
        var kb = hgKids(kids, cols, HG.bw + mw / 2, m.below, y + HG.bh + HG.down, false, marks, out);
        out.items.forEach(function (it) { items.push(it.svg); });
        span(kb.left, kb.right, kb.bottom);
      }
    });
    for (var r = 0; r < meKids.length; r += 3) {
      var row = meKids.slice(r, r + 3);
      var y = maxY + HG.rowGap + HG.drop;
      var bar = y - HG.drop;
      var last = kidsLeft + (row.length - 1) * (HG.bw + HG.gap) + HG.bw / 2;
      lines.push('<path class="chart-line" d="M' + trunk + ' ' + bar + 'H' + last + '"/>');
      trunkEnd = bar;
      row.forEach(function (b, i) {
        var bx = kidsLeft + i * (HG.bw + HG.gap);
        lines.push('<path class="chart-line" d="M' + (bx + HG.bw / 2) + ' ' + bar + 'V' + y + '"/>');
        items.push(hgBox(b, bx, y, marks));
        span(bx, bx + HG.bw, y + HG.bh);
      });
    }
    if (trunkEnd != null) lines.push('<path class="chart-line" d="M' + trunk + ' ' + (top + HG.bh) + 'V' + trunkEnd + '"/>');
    var pad = 12, ty = 16;
    var W = Math.ceil(maxX - minX + 2 * pad), H = Math.ceil(maxY + ty + pad);
    return '<svg class="family-chart chart-hourglass chart-stacked" viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H +
      '" role="group" aria-label="' + esc('Family tree of ' + (model.name || '') + ': parents, marriages and children') + '">' +
      '<g transform="translate(' + (pad - minX) + ' ' + ty + ')">' + lines.join('') + items.join('') + '</g></svg>';
  }

  function hourglassSvg(model, opts, marks) {
    opts = opts || {};
    marks = marks || newMarks();
    model = hgModel(model, opts.main);
    if (opts.stack) return hgStackedSvg(model, opts, marks);
    var showStep = opts.step !== false;
    var keep = function (c) { return showStep || !c.stepfam; };
    var cells = (model.line || []).filter(keep);
    var parents = model.parents || [];
    var out = { lines: [], items: [] };
    var minX = Infinity, maxX = -Infinity, maxY = 0, minY = 0;
    function span(l, r, b) { minX = Math.min(minX, l); maxX = Math.max(maxX, r); maxY = Math.max(maxY, b); }

    // The person's own children with no marriage recorded hang from the
    // person, as in Descendants; the step-family groups the line has no
    // place for sit under it with their words.
    var meKids = [];
    var own = function (c) { return c.type === 'union' && c.kind === 'other'; };
    cells = cells.filter(function (c) {
      if (c.type === 'union' && c.kind !== 'marriage') { meKids = meKids.concat(c.children || []); return false; }
      return true;
    });
    (model.extra || []).filter(keep).forEach(function (c) { if (own(c)) meKids = meKids.concat(c.children || []); });
    var extra = (model.extra || []).filter(keep).filter(function (c) {
      return !own(c) && (c.children || []).length;
    });
    var groups = cells.filter(function (c) { return c.type === 'union' && (c.children || []).length; }).length +
      (meKids.length ? 1 : 0);
    var meCols = meKids.length ? hgColumns(meKids.length, opts.width, groups) : 0;
    var meHalf = meKids.length ? hgBlockWidth(meCols) / 2 : 0;

    // Left to right: each box its width, each marriage at least the
    // double line's, widened when its children would run into the
    // children before them. The person's own children sit under the
    // person, pushed to the left of the person's box when a marriage on
    // the right has children of its own.
    var lineY = parents.length ? HG.bh + HG.up : 0;
    var kidsTop = lineY + HG.bh + HG.down;
    var x = 0, prevRight = -Infinity, meAt = null, meCentre = null;
    var pos = [];
    // The stacked marriages (the person first in the line, at 0): rows
    // centred on the person's, the top one kept under the parents' boxes so
    // its words clear them. When the stack reaches down to the children,
    // they keep to the right of its lines.
    var stack = model.stack || [], sk = stack.length;
    var stackTop = lineY - (sk - 1) / 2 * HG.srow;
    if (parents.length) stackTop = Math.max(stackTop, HG.bh + HG.sclear);
    var stackYs = stack.map(function (s, j) { return stackTop + j * HG.srow; });
    var stackRight = -(HG.stem + HG.sw);
    if (sk) {
      var stackBottom = stackYs[sk - 1] + HG.bh + (stack[sk - 1].show ? HG.link : 0);
      if (stackBottom > kidsTop - HG.drop - HG.gap) prevRight = -HG.stem;
    }
    cells.forEach(function (c, i) {
      var p = { x: x, w: HG.bw };
      if (c.type === 'union') {
        // Room for its words over the line ("1. m. about 1909").
        p.w = Math.max(HG.mw, hgWords(c).length * 5.8 + 14);
        var kids = c.children || [];
        if (kids.length) {
          p.cols = hgColumns(kids.length, opts.width, groups);
          var half = hgBlockWidth(p.cols) / 2;
          var need = prevRight + HG.kgap - (x + p.w / 2 - half);
          if (need > 0) p.w += 2 * need;
          prevRight = x + p.w / 2 + half;
        }
      } else if (c.box && c.box.me) {
        meAt = p;
        if (meKids.length) {
          var next = cells[i + 1];
          var rightKids = next && next.type === 'union' && (next.children || []).length;
          // One row may sit to the left; several rows stay centred, so the
          // line down to the next row runs between two boxes.
          var oneRow = meKids.length <= meCols;
          var centre = rightKids && oneRow ? Math.min(x + HG.bw / 2, x + HG.bw - meHalf) : x + HG.bw / 2;
          var room = prevRight + HG.kgap - (centre - meHalf);
          var before = pos[i - 1];
          if (room > 0 && before && before.w != null && cells[i - 1].type === 'union') {
            // Widen the marriage on the left: its middle moves half as far
            // as the person does.
            before.w += 2 * room;
            x += 2 * room; p.x = x; centre += 2 * room;
          } else if (room > 0) {
            centre += room;    // clear of the stacked marriages
          }
          meCentre = centre;
          prevRight = centre + meHalf;
        }
      }
      x += p.w;
      pos.push(p);
    });
    if (!meAt) meAt = { x: 0, w: HG.bw };
    var meCx = meAt.x + HG.bw / 2;
    if (meCentre == null) meCentre = meCx;

    if (parents.length) {
      var pw = parents.length * HG.bw + (parents.length - 1) * HG.mw;
      var px = meCx - pw / 2;
      parents.forEach(function (b, i) {
        var bx = px + i * (HG.bw + HG.mw);
        out.items.push({ y: 0, x: bx, svg: hgBox(b, bx, 0, marks) });
      });
      var from = HG.bh;
      if (parents.length === 2) {
        var pm = marriageMark(px + HG.bw, px + HG.bw + HG.mw, HG.bh / 2, '', {});
        out.lines.push(pm.svg);
        from = pm.below;
      }
      out.lines.push('<path class="chart-line" d="M' + meCx + ' ' + from + 'V' + lineY + '"/>');
      span(px, px + pw, HG.bh);
    }

    // What each cell put in the drawing, read in family order below.
    var parts = [];
    cells.forEach(function (c, i) {
      var p = pos[i];
      var part = parts[i] = { items: [] };
      if (c.type === 'box') {
        part.items.push({ svg: hgBox(c.box, p.x, lineY, marks) });
        span(p.x, p.x + HG.bw, lineY + HG.bh);
        return;
      }
      var cx = p.x + p.w / 2;
      var m = marriageMark(p.x, p.x + p.w, lineY + HG.bh / 2, hgWords(c),
        { dashed: c.stepfam, title: c.label, sheet: c.sheet });
      out.lines.push(m.svg);
      if (m.sheet) part.items.push({ svg: m.sheet });
      var kids = c.children || [];
      if (kids.length) {
        var k = hgKids(kids, p.cols, cx, m.below, kidsTop, c.stepfam, marks, { lines: out.lines, items: part.items });
        span(k.left, k.right, k.bottom);
        if (c.stepfam && c.caption) {
          out.lines.push('<text class="chart-caption" x="' + cx + '" y="' + (k.bottom + 15) + '" text-anchor="middle" font-size="11">' +
            esc(c.caption) + '</text>');
          span(cx, cx, k.bottom + 20);
        }
      }
    });
    var mine = { items: [] };
    if (meKids.length) {
      var mk = hgKids(meKids, meCols, meCx, lineY + HG.bh, kidsTop, false, marks, { lines: out.lines, items: mine.items }, meCentre);
      span(mk.left, mk.right, mk.bottom);
    }
    hgReadingOrder(cells, parts, mine, out.items);

    // The stack, read after the marriage beside the person: from the
    // person's side a short stem to a line down the stack, and from that
    // each marriage's own double line to its husband or wife.
    if (sk) {
      var meMid = lineY + HG.bh / 2;
      var bus = meAt.x - HG.stem, boxR = meAt.x + stackRight, boxX = boxR - HG.bw;
      out.lines.push('<path class="chart-line" d="M' + meAt.x + ' ' + meMid + 'H' + bus + '"/>');
      var head = Math.min(meMid, stackYs[0] + HG.bh / 2), foot = Math.max(meMid, stackYs[sk - 1] + HG.bh / 2);
      if (foot > head) out.lines.push('<path class="chart-line" d="M' + bus + ' ' + head + 'V' + foot + '"/>');
      stack.forEach(function (s, j) {
        var y = stackYs[j];
        var m = marriageMark(boxR, bus, y + HG.bh / 2, hgWords(s), { title: s.label, sheet: s.sheet });
        out.lines.push(m.svg);
        out.items.push({ svg: hgBox(s.spouse, boxX, y, marks) });
        if (m.sheet) out.items.push({ svg: m.sheet });
        var bottom = y + HG.bh;
        var n = (s.children || []).length;
        if (s.show && n) {
          var words = 'Show ' + n + (n === 1 ? ' child' : ' children');
          var who = s.spouse && (s.spouse.kind === 'shown' || s.spouse.kind === 'stub') && s.spouse.name ? ', with ' + s.spouse.name : '';
          out.items.push({ svg: '<a class="chart-swap" href="#" role="button" data-hg-main="' + esc(s.show) +
            '" aria-label="' + esc(words + who) + '"><rect class="chart-swap-hit" x="' + boxX + '" y="' + (bottom + 1) +
            '" width="' + HG.bw + '" height="' + HG.link + '"/><text x="' + (boxX + HG.bw / 2) + '" y="' + (bottom + 14) +
            '" text-anchor="middle" font-size="11">' + esc(words) + '</text></a>' });
          bottom += HG.link;
        }
        span(boxX, boxR, bottom);
        minY = Math.min(minY, y);
      });
    }

    var y = maxY + 30;
    extra.forEach(function (c) {
      out.lines.push('<text class="chart-caption" x="' + meCx + '" y="' + y + '" text-anchor="middle" font-size="11">' +
        esc(c.caption || '') + '</text>');
      var k = hgKids(c.children, hgColumns(c.children.length, opts.width, 1), meCx, null, y + 10 + HG.drop, c.stepfam, marks, out);
      span(k.left, k.right, k.bottom);
      y = k.bottom + 30;
    });

    if (minX === Infinity) { minX = 0; maxX = HG.bw; }
    var pad = 12, top = 16;
    var W = Math.ceil(maxX - minX + 2 * pad), H = Math.ceil(maxY - minY + top + pad);
    return '<svg class="family-chart chart-hourglass" viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H +
      '" role="group" aria-label="' + esc('Family tree of ' + (model.name || '') + ': parents, marriages and children') + '">' +
      '<g transform="translate(' + (pad - minX) + ' ' + (top - minY) + ')">' + out.lines.join('') +
      out.items.map(function (it) { return it.svg; }).join('') + '</g></svg>';
  }

  /* The scale a chart opens at (TOOLING 12, "Charts page"): `width` the
   * drawing's own width, `room` the frame's less its buttons, `name` the
   * size its smallest names are drawn at. It fills the room (never more
   * than 1.4 times its size), but never so small that a name is under
   * MIN_NAME_PX: past that it opens at that size and the reader drags it. */
  var MIN_NAME_PX = 14;
  // A box chart's names are 12 in the drawing's own units.
  var BOX_SCALE = MIN_NAME_PX / 12;
  function openScale(width, room, name) {
    return Math.max(MIN_NAME_PX / (name || 12), Math.min(room && width ? room / width : 1, 1.4));
  }

  /* The state a chart is drawn in, on the screen and on paper. */
  function shaded(state) {
    // "Shade" colours each box by the person's sex on every chart, as the
    // person page's family tree does: blue a man, lilac a woman. Blue and
    // lilac never mean the father's and mother's side; on a pedigree or a
    // fan the father's side is already where it is drawn.
    var own = {};
    for (var k in state) { if (state.hasOwnProperty(k)) own[k] = state[k]; }
    own.sexes = !!state.shade;
    return own;
  }

  /* The chart for the state, and what it drew (for the legend). `wide`: as
   * a wide screen has it, whatever the frame, for paper. */
  function draw(data, state, wide) {
    var marks = newMarks();
    var fn = state.type === 'pedigree' ? pedigreeSvg : state.type === 'descendants' ? descendantsSvg : fanSvg;
    state = shaded(state);
    if (wide) state.room = 0;
    return { svg: fn(data, state, marks), marks: marks };
  }

  /* A printed chart's room in CSS pixels (96 to the inch): the sheet's
   * width less its 1cm margins, and the height the print style sheet
   * leaves the drawing (its --chart-h, in inches here, less the 1in kept
   * for the title and key under it). */
  var PAPER_ROOM = {
    letter: { landscape: [11, 6.6], portrait: [8.5, 9.1] },
    a4: { landscape: [297 / 25.4, 160 / 25.4], portrait: [210 / 25.4, 245 / 25.4] },
    tabloid: { landscape: [17, 9.1], portrait: [11, 15.1] },
    a3: { landscape: [420 / 25.4, 245 / 25.4], portrait: [297 / 25.4, 368 / 25.4] }
  };

  function paperRoom(paper, orient) {
    var p = (PAPER_ROOM[paper] || PAPER_ROOM.letter)[orient === 'portrait' ? 'portrait' : 'landscape'];
    return [(p[0] - 2 / 2.54) * 96, (p[1] - 1) * 96];
  }

  /* The smallest type a printed pedigree may have, in points: names at 8
   * and years at 7, which a reader of 75 can still read. */
  var PRINT_NAME_PT = 8, PRINT_YEARS_PT = 7;

  /* The least a printed pedigree's drawing may be shrunk. */
  function pedigreeFloor() {
    return Math.max(PRINT_NAME_PT * 4 / 3 / 12, PRINT_YEARS_PT * 4 / 3 / PED_PAPER.years);
  }

  /* What a drawing shrinks to on a sheet of this paper, or on `n` sheets
   * put together (`tiles`). */
  function paperScale(svg, paper, orient, n) {
    var m = /viewBox="([-\d.]+) ([-\d.]+) ([\d.]+) ([\d.]+)"/.exec(svg || '');
    if (!m) return 1;
    var room = paperRoom(paper, orient), part = tiles([0, 0, parseFloat(m[3]), parseFloat(m[4])], n || 1)[0];
    return Math.min(room[0] / part[2], room[1] / part[3]);
  }

  /* The two ways a sheet can lie, the reader's first. */
  function bothWays(state) { return state.orient === 'portrait' ? ['portrait', 'landscape'] : ['landscape', 'portrait']; }

  /* How a pedigree goes to paper: on one sheet in the reader's orientation
   * when its names keep to the floor there, else turned the other way,
   * else the father's side and the mother's side on a sheet each (the
   * start person on both), rather than shrink the type below the floor.
   * {orient, halves, bw}; when nothing holds the floor, one sheet in the
   * orientation that shrinks it least. */
  function pedigreePrintPlan(data, state) {
    var plan = pedigreeSheets(data, state);
    plan.bw = printedBox(data, state, plan.orient, 1, plan.halves ? [1, 2] : [0]);
    return plan;
  }

  /* The width of a printed pedigree's boxes: the narrowest that prints
   * every name whole (the type stays as large as it can); failing that, the
   * widest the floor allows, for a name is cut only when its box truly
   * cannot hold it. `halves` are the sides of the family drawn (0: both),
   * each over `n` sheets. */
  function printedBox(data, state, orient, n, halves) {
    var s = slots(data, state.root, state.gen), longest = 0, best = PED_PAPER.bw, floor = pedigreeFloor() - 1e-6;
    for (var i = 1; i < s.ids.length; i++) {
      if (s.ids[i]) longest = Math.max(longest, textWidth(nameOf(data, s.ids[i], state), 12, i === 1));
    }
    for (var bw = PED_PAPER.bw; bw <= Math.max(PED_PAPER.bw, Math.ceil(longest + 22)); bw += 4) {
      var svgs = halves.map(function (h) { return pedigreeSvg(data, state, newMarks(), { paper: true, half: h, bw: bw }); });
      if (!svgs.every(function (v) { return paperScale(v, state.paper, orient, n) >= floor; })) break;
      best = bw;
      if (!svgs.some(function (v) { return v.indexOf('…') >= 0; })) break;
    }
    return best;
  }

  /* A chart the reader spreads over two or four sheets (`state.tiles`):
   * {orient, svg}, the whole drawing, for `tiles` to cut. A fan is as a wide
   * screen has it, the way the reader chose. So is a pedigree whose names
   * keep to the floor there; else it takes the paper's tighter boxes, or is
   * turned. null when none of that is enough (six full generations on two
   * sheets side by side). */
  function spread(data, state) {
    var wide = draw(data, state, true).svg, found = null;
    if (state.type === 'fan') return { orient: state.orient, svg: wide };
    bothWays(state).forEach(function (o) {
      var bw = printedBox(data, state, o, state.tiles, [0]);
      [wide, pedigreeSvg(data, shaded(state), newMarks(), { paper: true, bw: bw })].forEach(function (svg) {
        if (!found && paperScale(svg, state.paper, o, state.tiles) >= pedigreeFloor() - 1e-6) found = { orient: o, svg: svg };
      });
    });
    return found;
  }

  /* How the chart goes to paper: {orient, sheets}, `sheets` how many, and
   * what its kind needs: the `pages` of Descendants (descendantsPages), the
   * `svg` of a chart spread over sheets put together (spread), or `halves`
   * and `bw` for a pedigree (pedigreePrintPlan), a side of the family on
   * each of two sheets also when side by side is not enough. */
  function paperPlan(data, state, marks) {
    var plan = state.type === 'descendants' ? descendantsPages(data, state, marks) : state.tiles > 1 && spread(data, state);
    plan = plan || (state.type === 'fan' ? { orient: state.orient } : pedigreePrintPlan(data, state));
    plan.sheets = plan.pages ? plan.pages.length : plan.svg ? state.tiles : plan.halves ? 2 : 1;
    return plan;
  }

  /* Why the paper is not as the reader asked, or ''. */
  function whyNot(plan, state) {
    var out = [];
    if (state.turned && plan.orient !== state.orient) {
      out.push('In ' + state.orient + ' the names would print too small to read, so the chart prints in ' + plan.orient + '.');
    }
    if (state.tiles > 1 && plan.halves) {
      out.push('Side by side the names would print too small to read, so each side of the family has a page of its own.');
    }
    return out.join(' ');
  }

  function pedigreeSheets(data, state) {
    var floor = pedigreeFloor() - 1e-6, orients = bothWays(state);
    var whole = pedigreeSvg(data, state, newMarks(), { paper: true });
    var i;
    for (i = 0; i < 2; i++) {
      if (paperScale(whole, state.paper, orients[i]) >= floor) return { orient: orients[i], halves: false };
    }
    var halves = [1, 2].map(function (h) { return pedigreeSvg(data, state, newMarks(), { paper: true, half: h }); });
    for (i = 0; i < 2; i++) {
      var o = orients[i];
      if (Math.min(paperScale(halves[0], state.paper, o), paperScale(halves[1], state.paper, o)) >= floor) {
        return { orient: o, halves: true };
      }
    }
    var best = paperScale(whole, state.paper, orients[1]) > paperScale(whole, state.paper, orients[0]) ? orients[1] : orients[0];
    return { orient: best, halves: false };
  }

  /* "Ancestors of Warren Hartley, 4 generations". A Descendants chart with
   * families folded or opened by hand counts the generations it draws. */
  function chartTitle(data, state) {
    var gen = state.gen, folded = state.folds && Object.keys(state.folds).length;
    if (state.type === 'descendants' && folded) {
      gen = 1 + Math.max.apply(null, descendantRows(data, state).map(function (r) { return r.depth; }));
    }
    return TITLES[state.type] + ' ' + nameOf(data, state.root, state) + ', ' + gen + (gen === 1 ? ' generation' : ' generations');
  }

  /* The words beside the Shade box: every chart is shaded by man and
   * woman. (Kept a function of the chart type for the page's controller.) */
  function shadeWords(type) {
    return 'Shade men and women';
  }

  /* The legend names only what the chart drew. */
  function legend(marks, state) {
    var out = [];
    if (marks.sex) out.push('Blue: a man. Purple: a woman.');
    if (marks.step) out.push('Dashed: a stepchild, or a husband’s or wife’s other family.');
    if (marks.empty) out.push('Dashed: a parent not recorded yet.');
    if (marks.priv) out.push('Private: a living relative.');
    if (marks.weak) out.push('Faded: a tie that rests on weak proof, such as a family story.');
    if (marks.guess) out.push('Dotted: an unsourced guess, not yet backed by a record.');
    if (marks.short) out.push('In the narrow cells: b. = born, d. = died, abt. = about, bef. = before, aft. = after.');
    // A phone's mark on a marriage line has room for the number alone.
    if (marks.more) out.push('+ ' + marks.more + ': ' + marks.more + ' more ' + (marks.more === 1 ? 'person' : 'people') + ' below. Press it to see them.');
    return out.join(' ');
  }

  /* The lines printed under the chart: its title, its key, and where and
   * when it was printed. */
  function printLines(data, state, marks, archive, when) {
    return [chartTitle(data, state), legend(marks, state),
      (archive ? archive + '. ' : '') + 'Printed ' + dateWords(when) + '.'];
  }

  /* The same lines under page i (from 0) of n print tiles, with the page. */
  function tileLines(data, state, marks, archive, when, i, n) {
    var lines = printLines(data, state, marks, archive, when);
    lines[2] += ' Page ' + (i + 1) + ' of ' + n + '.';
    return lines;
  }

  /* "grandmother", "great-grandson", "3rd great-grandfather": the word for
   * somebody `up` generations above (or, below 0, under) a person. */
  function lineWord(up, sex) {
    var n = Math.abs(up), at = sex === 'm' ? 0 : sex === 'f' ? 1 : 2;
    var word = (up > 0 ? ['father', 'mother', 'parent'] : ['son', 'daughter', 'child'])[at];
    if (n === 1) return word;
    var greats = n - 2;
    var lead = greats > 2 ? greats + (greats === 3 ? 'rd' : 'th') + ' great-' : ['', 'great-', 'great-great-'][greats];
    return lead + 'grand' + word;
  }

  /* Who a person on the chart is to the one it starts from ("Ira Hartley's
   * grandmother"), or who they married; '' for the start person, and
   * wherever the line between them is not all birth ties on good proof: the
   * card says nothing the chart itself hedges. */
  function relationWords(data, state, key) {
    var root = state.root;
    if (key === root || isPrivate(data, key, state) || isPrivate(data, root, state)) return '';
    var sex = data.people[key].s;
    function of(who, word) { return nameOf(data, who, state) + '’s ' + word; }
    if (state.type !== 'descendants') {
      var s = slots(data, root, state.gen);
      for (var n = 2; n < s.ids.length; n++) {
        if (s.ids[n] === key && !s.weak[n] && !s.guess[n]) return of(root, lineWord(Math.floor(Math.log(n) / Math.LN2 + 1e-9), sex));
      }
      return '';
    }
    var rows = descendantRows(data, state), i;
    function sure(row) { return !row.nature && !row.mark && (row.from < 0 || sure(rows[row.from])); }
    for (i = 0; i < rows.length; i++) {
      if (rows[i].kind === 'person' && rows[i].key === key && sure(rows[i])) return of(root, lineWord(-rows[i].depth, sex));
    }
    for (i = 0; i < rows.length; i++) {
      var m = rows[i].kind === 'wed' ? rows[i] : rows[i].beside, owner = rows[i].kind === 'wed' ? rows[i].owner : rows[i].key;
      if (m && m.key === key && !m.unwed && !m.tie && !isPrivate(data, owner, state)) {
        return of(owner, sex === 'm' ? 'husband' : sex === 'f' ? 'wife' : 'husband or wife');
      }
    }
    return '';
  }

  /* The card beside a box: who it is, and the two things to do next. */
  function cardHtml(data, key, state) {
    var shut = '<button type="button" class="chart-card-close" data-chart-card-close aria-label="Close">×</button>';
    if (isPrivate(data, key, state)) {
      return shut + '<p class="chart-card-name">Private</p><p class="chart-card-line">A living relative. Nothing more is shown.</p>';
    }
    var p = data.people[key], words = relationWords(data, state, key);
    var about = [p.y ? wordYears(p.y) : '', words].filter(Boolean).map(function (t) {
      return esc(t.charAt(0).toUpperCase() + t.slice(1)) + '.';
    }).join(' ');
    var page = p.s === 'm' ? 'His page' : p.s === 'f' ? 'Her page' : 'Their page';
    return shut + '<p class="chart-card-name">' + esc(p.n) + '</p>' +
      (about ? '<p class="chart-card-line">' + about + '</p>' : '') +
      '<p class="chart-card-do">' +
      (p.u ? '<a class="ctl" href="' + esc(p.u) + '">' + page + '</a>' : '<span class="note">No page yet.</span>') +
      (key === state.root ? '<span class="note">The chart starts here.</span>' :
        '<button type="button" class="ctl" data-chart-reroot="' + esc(key) + '">Start here</button>') + '</p>';
  }

  /* Print tiles: the chart's drawing split into `n` pages (2 side by side,
   * or 4, two by two), each [x, y, w, h] in the drawing's own units. */
  function tiles(vb, n) {
    var cols = n >= 2 ? 2 : 1, rows = n >= 4 ? 2 : 1;
    var w = vb[2] / cols, h = vb[3] / rows, out = [];
    for (var r = 0; r < rows; r++) {
      for (var c = 0; c < cols; c++) out.push([vb[0] + c * w, vb[1] + r * h, w, h]);
    }
    return out;
  }

  /* The saved file's name: the chart's title, with "fan" added to tell
   * a fan from a pedigree of the same ancestors. Never an id. */
  function chartFileName(data, state) {
    return slug(chartTitle(data, state) + (state.type === 'fan' ? ' fan' : ''));
  }

  /* A file name from the chart's title, never an id, its letters and marks
   * read as every box on the site reads them (vendor/fha-fold.js). */
  function slug(text) {
    var folding = global.FhaFold || require('./fha-fold.js');
    return folding.fold(text).replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'family-chart';
  }

  function dateWords(d) {
    return d.getDate() + ' ' + MONTHS[d.getMonth()] + ' ' + d.getFullYear();
  }

  /* The words under a person page's family tree, naming only what it drew. */
  function personKey(marks) {
    var out = [];
    if (marks.sex) out.push('Blue boxes are men and purple boxes women.');
    if (marks.step) out.push('A dashed box is a stepchild or a husband’s or wife’s other family.');
    if (marks.priv) out.push('“Private” is a relative who is living, or whose living status is not known.');
    if (marks.empty) out.push('“Not recorded” is a parent or partner the records do not name yet.');
    if (marks.weak) out.push('A faded box rests on weak proof, such as a family story.');
    if (marks.guess) out.push('A dotted box is an unsourced guess, not yet backed by a record.');
    return out.join(' ');
  }

  /* The state a person page draws its Ancestors and Descendants in: the
   * Charts page's own pedigree and descendants, three generations from
   * the person (two above, or children and grandchildren), each box
   * coloured by sex and a link to that person's page. */
  function personState(cfg) {
    return { root: cfg.start, gen: 3, dates: true, hide: false, shade: false, walls: true,
             sexes: true, links: cfg.prefix || '', sheets: cfg.sheets || null };
  }

  /* One view of a person page's family tree, and what it drew. `width` is
   * the room the hourglass sets its children across, and `room` the frame's
   * (none on paper), which tells Descendants how wide its boxes may be. */
  function personView(cfg, view, width, step, stack, main, room) {
    var marks = newMarks();
    var data = { start: cfg.start, people: cfg.people || {} };
    var state = personState(cfg);
    state.room = room;
    var svg = view === 'hourglass' ? hourglassSvg(cfg.hourglass || {}, { width: width, step: step, stack: stack, main: main }, marks)
      : view === 'ancestors' ? pedigreeSvg(data, state, marks, { words: true })
      : descendantsSvg(data, state, marks);
    return { svg: svg, marks: marks, key: personKey(marks) };
  }

  var api = { parseHash: parseHash, initialState: initialState, fanGen: fanGen, hashFor: hashFor, slots: slots,
    birthParents: birthParents, childrenIndex: childrenIndex, sideOf: sideOf, fanSvg: fanSvg,
    pedigreeSvg: pedigreeSvg, pedigreePrintPlan: pedigreePrintPlan, paperPlan: paperPlan, paperScale: paperScale, pedigreeFloor: pedigreeFloor,
    descendantRows: descendantRows, countBelow: countBelow, descendantsPages: descendantsPages, descendantsSvg: descendantsSvg,
    hourglassSvg: hourglassSvg, personView: personView, personKey: personKey,
    printScale: printScale, paperView: paperView, openScale: openScale, MIN_NAME_PX: MIN_NAME_PX, BOX_SCALE: BOX_SCALE, shadeWords: shadeWords, wordYears: wordYears, PRINT_WIDTH: PRINT_WIDTH, MIN_PRINT_SCALE: MIN_PRINT_SCALE, PRINT_HEIGHT: PRINT_HEIGHT,
    draw: draw, chartTitle: chartTitle, legend: legend, cardHtml: cardHtml, relationWords: relationWords, lineWord: lineWord, tiles: tiles,
    printLines: printLines, tileLines: tileLines,
    slug: slug, chartFileName: chartFileName, isPrivate: isPrivate, dateWords: dateWords,
    // The box parts the relationship page (fha-relate.js) draws with.
    esc: esc, fit: fit, nameOf: nameOf, yearsOf: yearsOf, nameLines: nameLines };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (!global.document) return;
  global.FhaCharts = api;

  /* The page. */
  function page(root) {
    var data = global.FHA_CHART;
    if (!data || !data.people || !data.people[data.start]) return;
    var doc = global.document;
    var body = doc.body;
    var narrow = !!(global.matchMedia && global.matchMedia('(max-width: 40rem)').matches);
    var state = initialState(data, global.location.hash, narrow);
    var q = function (sel) { return root.querySelector(sel); };
    var holder = q('[data-chart-body]'), sheet = q('[data-chart-sheet]');
    var msg = q('[data-chart-msg]');
    var archive = root.getAttribute('data-archive') || '';
    var frame = global.FhaFrame.make(holder, {
      open: function (width, room) {
        // A list of families reads down the page, so it is never blown up
        // to fill the width; a pedigree or a fan is.
        if (state.type === 'descendants') return BOX_SCALE;
        return openScale(width, room, parseFloat(holder.querySelector('svg').getAttribute('data-name-size')) || 12);
      },
      onchange: function () { placeCard(); }
    });

    /* Draw the chart: a new one opens at its opening size on the start
     * person; with `hold` (a selector) it is the same chart with an option
     * changed, and the reader keeps their place and zoom. The print preview
     * puts their drawing aside until it goes. */
    var fresh = false;    // a new chart chosen while the preview is up
    function render(hold) {
      closeCard();
      if (state.preview) { frame.putAside(); fresh = fresh || !hold; }
      else if (fresh) { hold = null; fresh = false; }
      // Descendants has print pages of its own, and the preview shows them.
      var paged = state.type === 'descendants', leavesUp = state.preview && paged;
      // How it will print is worked out only while something needs it.
      var marks = newMarks();
      var plan = state.preview || printMenu.open || (state.tiles > 1 && !paged) ? paperPlan(data, state, marks) : null;
      // The frame as this drawing will have it, before its width is read.
      sheet.classList.toggle('chart-preview', state.preview && !paged);
      sheet.hidden = leavesUp;
      if (frame.wrap.clientWidth) state.room = frame.room() / BOX_SCALE;
      var drawn = draw(data, state, state.preview && !paged);
      var svg = state.preview ? frame.forPaper(drawn.svg) :
        frame.show(drawn.svg, { start: '.chart-root, .chart-hub', cap: state.type !== 'descendants', hold: hold });
      if (svg) svg.setAttribute('data-fha-chart', chartFileName(data, state));
      var lines = printLines(data, state, drawn.marks, archive, new Date());
      q('[data-chart-title]').textContent = lines[0];
      q('[data-chart-legend]').textContent = lines[1];
      q('[data-chart-from]').textContent = lines[2];
      // The same key on screen, under the chart; the preview shows it on
      // the sheet instead.
      var key = q('[data-chart-key]');
      if (key) { key.textContent = lines[1]; key.hidden = !lines[1] || state.preview; }
      body.setAttribute('data-paper', state.paper);
      body.setAttribute('data-orient', plan ? plan.orient : state.orient);
      body.classList.toggle('chart-tiled', !!(plan && plan.svg));
      body.classList.toggle('chart-leaves', leavesUp);
      q('[data-chart-across]').hidden = paged;
      q('[data-chart-paper-note]').hidden = !state.preview;
      if (plan) tellPaper(plan);
      Array.prototype.forEach.call(root.querySelectorAll('[data-chart-type]'), function (b) {
        b.setAttribute('aria-pressed', String(b.getAttribute('data-chart-type') === state.type));
      });
      var shadeLabel = q('[data-chart-shade-label]');
      if (shadeLabel) shadeLabel.textContent = shadeWords(state.type);
      var picker = q('#chart-start');
      if (picker && doc.activeElement !== picker) picker.value = nameOf(data, state.root, state);
      q('[data-chart-tiles-print]').setAttribute('aria-hidden', String(!leavesUp));
      q('[data-chart-tiles-print]').innerHTML = '';
      if (leavesUp) leaves(plan, marks);
      else if (plan && plan.svg) buildTiles(plan.svg, drawn.marks);
    }

    /* The controls and the preview's note say how the chart will print: the
     * orientation that looks pressed is the one it has on paper, with the
     * reason when that is not the one the reader chose. */
    var printMenu = q('.chart-panel-print').parentNode;
    function tellPaper(plan) {
      Array.prototype.forEach.call(root.querySelectorAll('[data-chart-orient]'), function (b) {
        b.setAttribute('aria-pressed', String(b.getAttribute('data-chart-orient') === plan.orient));
      });
      var why = q('[data-chart-why]');
      why.textContent = whyNot(plan, state);
      why.hidden = !why.textContent;
      q('[data-chart-paper-note]').textContent = 'Shown on ' + ({ letter: 'Letter', a4: 'A4', tabloid: 'Tabloid', a3: 'A3' })[state.paper] +
        ' paper, ' + plan.orient + (plan.svg ? ', across ' + plan.sheets + ' pages' : plan.sheets === 1 ? ', on one page' :
          ', on ' + plan.sheets + ' pages' + (plan.halves ? ', one for each side of the family' : '')) +
        '. Your browser’s print window has the last word: choose the same paper and orientation there.';
    }
    printMenu.addEventListener('toggle', function () { if (printMenu.open) tellPaper(paperPlan(data, state)); });

    /* The printed pages of Descendants, for the preview and the paper. */
    function leaves(plan, marks) {
      var n = plan.pages.length;
      q('[data-chart-tiles-print]').innerHTML = plan.pages.map(function (page, i) {
        var foot = tileLines(data, state, marks, archive, new Date(), i, n);
        return '<div class="chart-leaf"><p class="chart-leaf-title">' + esc(page.title) + '</p>' +
          (page.note ? '<p class="chart-leaf-note">' + esc(page.note) + '</p>' : '') +
          '<div class="chart-leaf-body" style="width: ' + (100 * page.share).toFixed(2) + '%">' + page.svg + '</div>' +
          '<div class="chart-leaf-foot"><p>' + esc(foot[1]) + '</p><p>' + esc(foot[2]) + '</p></div></div>';
      }).join('');
    }

    /* A pedigree or a fan over two or four sheets put together, cut from
     * the whole drawing `text` (spread): a phone's boxes and the reader's
     * zoom stay on the screen. */
    function buildTiles(text, marks) {
      var box = q('[data-chart-tiles-print]'), whole = doc.createElement('div');
      whole.innerHTML = text;
      var svg = whole.firstChild;
      var vb = (svg.getAttribute('viewBox') || '').split(/\s+/).map(Number);
      tiles(vb, state.tiles).forEach(function (t, i, all) {
        var div = doc.createElement('div');
        div.className = 'chart-tile';
        var copy = svg.cloneNode(true);
        copy.setAttribute('viewBox', t.map(function (v) { return v.toFixed(1); }).join(' '));
        div.appendChild(copy);
        // Every sheet carries the title, the key and where it came from.
        var head = doc.createElement('div');
        head.className = 'chart-print-head';
        tileLines(data, state, marks, archive, new Date(), i, all.length).forEach(function (text, k) {
          var line = doc.createElement('p');
          line.className = ['chart-print-title', 'chart-print-legend', 'chart-print-from'][k];
          line.textContent = text;
          head.appendChild(line);
        });
        div.appendChild(head);
        box.appendChild(div);
      });
    }

    // ---- the card beside a box ----
    var card = doc.createElement('div'), cardFor = null;
    card.className = 'chart-card';
    card.setAttribute('role', 'dialog');
    card.hidden = true;
    frame.wrap.appendChild(card);

    /* Under its box, or over it when the window has no room under it; it
     * moves with the chart, and goes when its box leaves the frame. */
    function placeCard() {
      if (!cardFor || !frame.svg()) return;    // (none while the frame holds the paper's drawing)
      var b = cardFor.getBoundingClientRect(), f = holder.getBoundingClientRect(), w = card.offsetWidth, h = card.offsetHeight;
      if (b.right < f.left || b.left > f.right || b.bottom < f.top || b.top > f.bottom) { closeCard(); return; }
      var under = b.bottom + 8 + h <= frame.foot() || b.top - 8 - h < 0;
      card.style.left = Math.max(8, Math.min(b.left - f.left, f.width - w - 8)) + 'px';
      card.style.top = ((under ? b.bottom + 8 : b.top - 8 - h) - f.top) + 'px';
    }

    function closeCard(back) {
      if (!cardFor) return;
      var box = cardFor;
      cardFor = null;
      card.hidden = true;
      box.classList.remove('chart-selected');
      if (back) box.focus({ preventScroll: true });
    }

    function openCard(box, byKey) {
      var again = cardFor === box;
      closeCard();
      if (again && !byKey) return;    // a second click on the box shuts its card
      var key = box.getAttribute('data-id');
      card.innerHTML = cardHtml(data, key, state);
      card.setAttribute('aria-label', nameOf(data, key, state));
      card.hidden = false;
      cardFor = box;
      box.classList.add('chart-selected');
      placeCard();
      if (byKey) {
        var first = card.querySelector('a, .chart-card-do button') || card.querySelector('button');
        first.focus({ preventScroll: true });
        card.scrollIntoView({ block: 'nearest', behavior: 'instant' });
      }
    }

    // "Escape" and a click anywhere else shut the card and the two menus.
    doc.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Escape') return;
      if (cardFor) { closeCard(true); return; }
      Array.prototype.forEach.call(root.querySelectorAll('.chart-menu[open]'), function (m) {
        m.open = false;
        m.querySelector('summary').focus();
      });
    });
    doc.addEventListener('click', function (ev) {
      if (cardFor && !card.contains(ev.target) && !cardFor.contains(ev.target)) closeCard();
      Array.prototype.forEach.call(root.querySelectorAll('.chart-menu[open]'), function (m) {
        if (!m.contains(ev.target)) m.open = false;
      });
    });

    var hand = false;    // the next chart takes the keyboard

    function reroot(key, fromCard) {
      if (!data.people[key] || isPrivate(data, key, state)) return;
      state.root = key;
      hand = !!fromCard;
      global.location.hash = hashFor(state);
      // Low in a long chart, the new one starts above the window.
      if (frame.wrap.getBoundingClientRect().top < 0) frame.wrap.scrollIntoView({ block: 'start', behavior: 'instant' });
    }

    function remember() {
      try { global.history.replaceState(null, '', '#' + hashFor(state)); } catch (e) { /* file:// may refuse */ }
    }

    /* Fold a family away, or open it again, the mark staying where it is. */
    function toggle(mark) {
      var id = mark.getAttribute('data-fold');
      state.folds[id] = mark.getAttribute('aria-expanded') !== 'true';
      render('[data-fold="' + id + '"]');
    }
    function foldOf(ev) { return ev.target.closest && ev.target.closest('[data-fold]'); }
    function boxOf(ev) { return ev.target.closest && ev.target.closest('.chart-node'); }
    holder.addEventListener('click', function (ev) {
      if (foldOf(ev)) { toggle(foldOf(ev)); return; }
      var n = boxOf(ev);
      if (!n || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;    // a new tab, as for any link
      ev.preventDefault();
      openCard(n, ev.detail === 0);    // 0: the Enter key, not a press
    });
    holder.addEventListener('keydown', function (ev) {
      if (foldOf(ev) && (ev.key === ' ' || ev.key === 'Enter')) { ev.preventDefault(); toggle(foldOf(ev)); return; }
      var n = boxOf(ev);
      if (!n || (ev.key !== ' ' && (ev.key !== 'Enter' || n.nodeName.toLowerCase() === 'a'))) return;
      ev.preventDefault();
      openCard(n, true);
    });
    card.addEventListener('click', function (ev) {
      var b = ev.target.closest && ev.target.closest('button');
      if (!b) return;
      if (b.hasAttribute('data-chart-card-close')) closeCard(true);
      else reroot(b.getAttribute('data-chart-reroot'), true);
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-type]'), function (b) {
      b.addEventListener('click', function () {
        state.type = b.getAttribute('data-chart-type');
        if (!state.chosen) { state.gen = fanGen(state.type, data.generations || 4, narrow); gen.value = String(state.gen); }
        remember(); render();
      });
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-orient]'), function (b) {
      b.addEventListener('click', function () { state.orient = b.getAttribute('data-chart-orient'); state.turned = true; render('.chart-root, .chart-hub'); });
    });
    // The options are pills that stay pressed; the page knows them by aria-pressed.
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-opt]'), function (box) {
      var k = box.getAttribute('data-chart-opt');
      box.setAttribute('aria-pressed', String(!!state[k]));
      box.addEventListener('click', function () {
        state[k] = !state[k];
        box.setAttribute('aria-pressed', String(!!state[k]));
        render('.chart-root, .chart-hub');
        // The menu would lie over the page it just showed.
        if (k === 'preview' && state.preview) {
          var menu = box.closest('.chart-menu');
          menu.open = false;
          menu.querySelector('summary').focus({ preventScroll: true });
        }
      });
    });
    var gen = q('[data-chart-gen]');
    gen.value = String(state.gen);
    gen.addEventListener('change', function () { state.gen = parseInt(gen.value, 10) || 4; state.folds = {}; state.chosen = true; remember(); render(); });
    q('[data-chart-paper]').addEventListener('change', function (ev) { state.paper = ev.target.value; render('.chart-root, .chart-hub'); });
    q('[data-chart-tiles]').addEventListener('change', function (ev) { state.tiles = parseInt(ev.target.value, 10) || 1; render('.chart-root, .chart-hub'); });
    global.addEventListener('hashchange', function () {
      var next = initialState(data, global.location.hash, narrow);
      state.root = next.root; state.type = next.type; state.gen = next.gen; state.chosen = next.chosen; state.folds = {};
      gen.value = String(state.gen);
      render();
      // The card with "Start here" is gone: the keyboard goes to the person.
      if (hand) holder.querySelector('.chart-root, .chart-hub').focus({ preventScroll: true });
      hand = false;
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-do]'), function (b) {
      b.addEventListener('click', function () {
        msg.textContent = '';
        var what = b.getAttribute('data-chart-do');
        if (what === 'print' || what === 'pdf') {
          if (what === 'pdf') msg.textContent = 'In the print window, choose “Save as PDF” as the printer.';
          global.print();
          return;
        }
        var saver = global.FhaSaveChart;
        var svg = holder.querySelector('svg[data-fha-chart]');
        if (!saver || !svg) { msg.textContent = 'This browser cannot save the chart. Print it instead.'; return; }
        var say = function (t) { msg.textContent = t; };
        // The saved picture carries the chart's title and the archive's
        // name under it, as the printed chart does.
        var caption = [chartTitle(data, state), archive ? 'From ' + archive + '.' : ''];
        (what === 'png' ? saver.savePng : saver.saveSvg)(svg.getAttribute('data-fha-chart'), say, caption);
      });
    });

    // The person picker, from the site's search list (fha-index.js).
    var input = q('#chart-start');
    if (input && global.FhaIndex && global.FHA_SEARCH && global.FHA_SEARCH.people) {
      q('[data-chart-picker]').hidden = false;
      global.FhaIndex.picker(input, global.FHA_SEARCH, global.FHA_SEARCH.people, 'people', {
        choose: function (id) {
          if (data.people[id] && !isPrivate(data, id, state)) reroot(id);
          else msg.textContent = 'That person has no family recorded for a chart yet.';
        }
      });
    }
    // A narrow frame has boxes sized to it: they are drawn again when a phone
    // is turned, but never while the chart is up as it prints.
    var settle = null, printing = false, lay = '';    // (`lay`: data-orient before the print)
    function refit() {
      if (settle) global.clearTimeout(settle);
      settle = global.setTimeout(function () {
        if (state.preview || printing || body.classList.contains('chart-leaves')) return;
        var room = frame.room() / BOX_SCALE;
        if (Math.min(room, state.room) < SLIM.under && Math.abs(room - state.room) > 20) render('.chart-root, .chart-hub');
      }, 150);
    }
    global.addEventListener('resize', refit);
    // Descendants prints on as many pages as its names need (leaves), the
    // chart on the screen staying as the reader left it.
    global.addEventListener('beforeprint', function () {
      if (state.type !== 'descendants' || state.preview) return;
      var marks = newMarks(), plan = paperPlan(data, state, marks);
      leaves(plan, marks);
      lay = body.getAttribute('data-orient');
      body.setAttribute('data-orient', plan.orient);
      body.classList.add('chart-leaves');
    });
    global.addEventListener('afterprint', function () {
      if (state.type !== 'descendants' || state.preview) return;
      body.classList.remove('chart-leaves');
      body.setAttribute('data-orient', lay);
      q('[data-chart-tiles-print]').innerHTML = '';
    });
    // A fan is drawn again for the paper as a wide screen has it, and a
    // pedigree in tighter boxes, turned to the other orientation or split
    // over two sheets when that is what keeps its names at 8 points
    // (pedigreePrintPlan). The reader's own drawing comes back afterwards
    // as they left it.
    global.addEventListener('beforeprint', function () {
      var plan = state.type === 'descendants' ? null : paperPlan(data, state);
      if (!plan || plan.svg) return;    // (its pages, or its sheets put together, are ready)
      printing = true;
      lay = body.getAttribute('data-orient');
      if (state.type === 'fan') { frame.forPaper(draw(data, state, true).svg); return; }
      var marks = newMarks(), paperState = shaded(state);
      frame.forPaper(pedigreeSvg(data, paperState, marks, { paper: true, half: plan.halves ? 1 : 0, bw: plan.bw }));
      body.setAttribute('data-orient', plan.orient);
      if (plan.halves) {
        var box = q('[data-chart-tiles-print]');
        box.innerHTML = '<div class="chart-tile">' + pedigreeSvg(data, paperState, newMarks(), { paper: true, half: 2, bw: plan.bw }) +
          '<div class="chart-print-head"><p class="chart-print-title">' + esc(chartTitle(data, state)) +
          ', continued: the mother’s side</p></div></div>';
        body.classList.add('chart-halves');
        q('[data-chart-title]').textContent = chartTitle(data, state) + '. The father’s side; the mother’s side is on the next sheet.';
      }
    });
    global.addEventListener('afterprint', function () {
      if (!printing) return;
      printing = false;
      body.classList.remove('chart-halves');
      if (state.preview) { render('.chart-root, .chart-hub'); return; }
      frame.fromPaper();
      body.setAttribute('data-orient', lay);
      q('[data-chart-title]').textContent = chartTitle(data, state);
      q('[data-chart-tiles-print]').innerHTML = '';
      refit();
    });
    q('[data-chart-tools]').hidden = false;
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-how]'), function (el) { el.hidden = false; });
    // On a phone the chart comes first and the words about it after it.
    if (narrow) root.appendChild(q('.chart-lede'));
    render();
  }

  /* A person page's Family section: this file arrives once the page's
   * words are on the screen (vendor/fha-site.js), and draws the view the
   * reader picks in place of the plain list the page carries until then
   * (the room for the drawing is kept from the start, so nothing below
   * moves). The browser keeps the file, so the next person page and the
   * Charts page draw with no wait. For printing the tree is drawn again
   * for the paper's width, and the reader's own comes back afterwards. */
  function personTree(root) {
    var holder = root.querySelector('script.ptree-data');
    var body = root.querySelector('[data-ptree-body]');
    var keyLine = root.querySelector('[data-ptree-key]');
    var cfg;
    if (!holder || !body || !keyLine) return;
    try { cfg = JSON.parse(holder.textContent); } catch (e) { return; }
    var plain = body.innerHTML;
    var buttons = root.querySelectorAll('[data-ptree-view]');
    var stepBtn = root.querySelector('[data-ptree-step]');
    var view = cfg['default'];
    var step = true;
    var main = null;     // the marriage a "Show" link put beside the person
    var drawnWidth = 0;
    var key = '';        // the words under the tree on the screen
    var printing = false;
    // Names open at 14px, as on the Charts page; wider than that the tree
    // is dragged, and it opens on the person.
    var frame = global.FhaFrame.make(body, { open: function () { return BOX_SCALE; } });

    function render(hold) {
      drawnWidth = frame.wrap.clientWidth || 900;
      // As many children across as fit at that size with the frame's buttons
      // beside them, on every screen: fha site keeps the room for that many.
      var drawn = personView(cfg, view, Math.floor((drawnWidth - global.FhaFrame.GUTTER - 2) / BOX_SCALE), step, false, main,
                             frame.room() / BOX_SCALE);
      frame.show(drawn.svg, { start: '.chart-root', hold: hold });
      keyLine.textContent = key = drawn.key;
      Array.prototype.forEach.call(buttons, function (b) {
        b.setAttribute('aria-pressed', String(b.getAttribute('data-ptree-view') === view));
      });
      if (stepBtn) {
        stepBtn.hidden = view !== 'hourglass';
        stepBtn.setAttribute('aria-pressed', String(step));
      }
    }

    function forPaper() {
      printing = true;
      var drawn = paperView(cfg, view, step, main);
      if (drawn) {
        var svg = frame.forPaper(drawn.svg), vb = svg.getAttribute('viewBox').split(/\s+/);
        svg.setAttribute('width', vb[2]); svg.setAttribute('height', vb[3]);
        // One small line under the tree when the step-family had no room.
        keyLine.textContent = (drawn.note ? drawn.note + ' ' : '') + drawn.key;
        return;
      }
      // Too wide to read once shrunk to the page: the plain list.
      frame.forPaper(plain);
      keyLine.textContent = '';
    }

    // The first drawing keeps the room the page held for it, so nothing
    // below moves when it arrives; a drawing the reader asks for takes its
    // own height.
    function free() { root.classList.add('ptree-free'); }

    Array.prototype.forEach.call(buttons, function (b) {
      b.addEventListener('click', function () { view = b.getAttribute('data-ptree-view'); free(); render(); });
    });
    // The same tree with or without the step-family, at the reader's zoom.
    if (stepBtn) stepBtn.addEventListener('click', function () { step = !step; free(); render('.chart-root'); });
    // "Show 2 children" under a stacked husband or wife (a click, Enter or
    // Space): their marriage swaps in beside the person, and the keyboard
    // lands on the link that swaps the one it replaced back, or on the
    // first such link when that marriage has none.
    function swapTo(link) {
      var was = (hgModel(cfg.hourglass, main).line || []).filter(function (c) {
        return c.type === 'union' && c.order;
      })[0];
      main = link.getAttribute('data-hg-main');
      free(); render();
      var back = (was && body.querySelector('[data-hg-main="' + was.order + '"]')) ||
        body.querySelector('[data-hg-main]');
      if (back && back.focus) back.focus({ preventScroll: true });    // the person stays in view
    }
    function swapLink(e) { return e.target.closest ? e.target.closest('[data-hg-main]') : null; }
    body.addEventListener('click', function (e) {
      var link = swapLink(e);
      if (!link) return;
      e.preventDefault();
      swapTo(link);
    });
    body.addEventListener('keydown', function (e) {
      var link = swapLink(e);
      if (!link || (e.key !== ' ' && e.key !== 'Spacebar')) return;
      e.preventDefault();      // not a scroll of the page
      swapTo(link);
    });
    // The hourglass fits its rows of children to the screen: drawn again
    // when the screen's width changes by more than a little.
    var timer = null;
    function refit() {
      if (timer) global.clearTimeout(timer);
      timer = global.setTimeout(function () {
        if (!printing && Math.abs(frame.wrap.clientWidth - drawnWidth) > 40) { free(); render('.chart-root'); }
      }, 150);
    }
    global.addEventListener('resize', refit);
    global.addEventListener('beforeprint', forPaper);
    global.addEventListener('afterprint', function () {
      printing = false;
      frame.fromPaper();
      keyLine.textContent = key;
      refit();
    });
    root.classList.add('ptree-live');
    render();
  }

  function init() {
    var root = global.document.querySelector('.chart-page');
    if (root) page(root);
    Array.prototype.forEach.call(global.document.querySelectorAll('[data-ptree]'), personTree);
  }
  if (global.document.readyState === 'loading') global.document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : this);
