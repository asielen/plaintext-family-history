/* fha-charts.js: the Charts page of the family site (charts.html).
 *
 * A relative chooses a chart (Fan, Pedigree or Descendants), the person it
 * starts from and how many generations it shows, and prints it for a
 * reunion or saves it as a picture. Clicking anyone in a chart selects them:
 * a line above the chart gives their name and years, a link to their page,
 * and "Start the chart from here".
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

  /* The state a page opens in: the address first, then the data's defaults. */
  function initialState(data, hash) {
    var h = parseHash(hash);
    var start = String(h.start || '').toLowerCase();
    var gen = parseInt(h.gen, 10);
    return {
      root: data.people[start] && !data.people[start].pv ? start : data.start,
      type: TYPES.indexOf(h.type) >= 0 ? h.type : 'pedigree',   // the chart the page shows without script
      gen: gen >= 3 && gen <= 6 ? gen : (data.generations || 4),
      // "Hide living people" (owner's preview only) starts off.
      dates: true, hide: false, shade: true, walls: true,
      preview: false, paper: 'letter', orient: 'landscape', tiles: 1, sel: null
    };
  }

  function hashFor(state) {
    return 'start=' + encodeURIComponent(state.root) + '&type=' + state.type + '&gen=' + state.gen;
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
   * oldest first (by birth year, a Private card last, then by key). */
  function childrenIndex(data) {
    var kids = {};
    Object.keys(data.people).sort().forEach(function (key) {
      (data.people[key].p || []).forEach(function (t) {
        (kids[t[0]] = kids[t[0]] || []).push([key, t[1], t[2]]);
      });
    });
    Object.keys(kids).forEach(function (k) {
      kids[k].sort(function (a, b) {
        var ba = (data.people[a[0]] || {}).b || 99999, bb = (data.people[b[0]] || {}).b || 99999;
        return ba - bb || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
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
  function newMarks() { return { side: false, empty: false, priv: false, weak: false, guess: false }; }

  /* One person's attributes: the selectable group a click or Enter acts on. */
  function nodeAttrs(data, key, state, extra, marks, flags) {
    var priv = isPrivate(data, key, state);
    var cls = 'chart-node' + (extra ? ' ' + extra : '');
    if (priv) { cls += ' chart-private'; marks.priv = true; }
    if (flags && flags.weak && !priv) { cls += ' chart-weak'; marks.weak = true; }
    if (flags && flags.guess && !priv) { cls += ' chart-guess'; marks.guess = true; }
    var label = priv ? 'Private' : data.people[key].n + (data.people[key].y ? ', ' + data.people[key].y : '');
    return 'class="' + cls + '" data-id="' + esc(key) + '" tabindex="0" role="button" aria-label="' + esc(label) + '"';
  }

  function yearsOf(data, key, state) {
    return state.dates && !isPrivate(data, key, state) ? (data.people[key].y || '') : '';
  }

  /* The fan: the start person at the hub and the ancestors in rings, over
   * the angle the archive's fan_degrees sets (180, 270 or 360). Inner
   * rings write the name along the ring; a ring whose cells are too short
   * for that writes it outward along the radius. Every label stays upright:
   * on the lower half of a wide fan the text is turned the other way. */
  function fanSvg(data, state, marks) {
    var G = state.gen;
    var span = (data.fan_degrees || 180) * Math.PI / 180;
    var s = slots(data, state.root, G);
    var r0 = 62;
    var rings = [];
    var r = r0;
    for (var g = 1; g < G; g++) {
      var arcAtMid = (r + 32) * span / Math.pow(2, g);
      var mode = arcAtMid >= 72 ? 'arc' : 'radial';
      var w = mode === 'arc' ? 64 : 100;
      rings.push({ mode: mode, rin: r, rout: r + w });
      r += w;
    }
    var R = r, pad = 12;
    var cx = R + pad, cy = R + pad;
    var top = Math.PI / 2 + span / 2;
    var bottom = cy + R * Math.max(0, -Math.cos(span / 2));
    var W = 2 * (R + pad), H = Math.max(bottom, cy + (span > Math.PI ? 0 : 4)) + pad;
    function pt(rad, a) { return (cx + rad * Math.cos(a)).toFixed(1) + ' ' + (cy - rad * Math.sin(a)).toFixed(1); }
    var out = [];
    var fs = [13, 12, 11, 10, 9.5, 9];
    for (g = 1; g < G; g++) {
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
        var side = state.shade ? sideOf(n) : 0;
        if (side) marks.side = true;
        var am = (a1 + a2) / 2, rm = (ring.rin + ring.rout) / 2, deg = am * 180 / Math.PI;
        var x = cx + rm * Math.cos(am), y = cy - rm * Math.sin(am);
        var rot, room;
        if (ring.mode === 'arc') {
          rot = 90 - deg;
          if (Math.sin(am) < -1e-9) rot += 180;
          room = rm * (a1 - a2) - 8;
        } else {
          rot = -deg;
          if (Math.cos(am) < -1e-9) rot = 180 - deg;
          room = ring.rout - ring.rin - 10;
        }
        var size = fs[Math.min(g - 1, fs.length - 1)];
        var chars = Math.floor(room / (size * 0.56));
        if (!key) {
          marks.empty = true;
          out.push('<g class="chart-empty"><path d="' + d + '"/>' + (ring.mode === 'arc' && chars >= 12 ?
            '<text class="chart-empty-text" transform="translate(' + x.toFixed(1) + ' ' + y.toFixed(1) +
            ') rotate(' + rot.toFixed(1) + ')" text-anchor="middle" dy="4" font-size="' + size + '">Not recorded</text>' : '') + '</g>');
          continue;
        }
        var name = fit(nameOf(data, key, state), chars);
        var yrs = fit(yearsOf(data, key, state), chars);
        var cls = side ? 'chart-side-' + side : '';
        out.push('<g ' + nodeAttrs(data, key, state, cls, marks, { weak: s.weak[n], guess: s.guess[n] }) +
          '><path d="' + d + '"/><text transform="translate(' + x.toFixed(1) + ' ' + y.toFixed(1) +
          ') rotate(' + rot.toFixed(1) + ')" text-anchor="middle" font-size="' + size + '">' +
          '<tspan x="0" dy="' + (yrs ? '-2' : '4') + '">' + esc(name) + '</tspan>' +
          (yrs ? '<tspan class="chart-years" x="0" dy="' + (size + 1) + '" font-size="' + (size - 1.5) + '">' + esc(yrs) + '</tspan>' : '') +
          '</text></g>');
      }
    }
    var hub = span > Math.PI * 1.01 ?
      '<circle cx="' + cx + '" cy="' + cy + '" r="' + r0 + '"/>' :
      '<path d="M' + (cx - r0) + ' ' + cy + 'A' + r0 + ' ' + r0 + ' 0 0 1 ' + (cx + r0) + ' ' + cy + 'Z"/>';
    var hy = span > Math.PI * 1.01 ? cy : cy - 24;
    var rootYears = yearsOf(data, state.root, state);
    out.push('<g ' + nodeAttrs(data, state.root, state, 'chart-hub', marks) + '>' + hub +
      '<text x="' + cx + '" y="' + hy + '" text-anchor="middle" font-size="12" font-weight="700">' +
      esc(fit(nameOf(data, state.root, state), 16)) + '</text>' +
      (rootYears ? '<text x="' + cx + '" y="' + (hy + 14) + '" text-anchor="middle" font-size="10">' + esc(rootYears) + '</text>' : '') + '</g>');
    return '<svg class="family-chart chart-fan' + (state.shade ? ' chart-shaded' : '') + '" viewBox="0 0 ' +
      W.toFixed(0) + ' ' + H.toFixed(0) + '" role="img" aria-label="Fan chart of the ancestors of ' +
      esc(nameOf(data, state.root, state)) + '">' + out.join('') + '</svg>';
  }

  /* The pedigree: the start person on the left and each generation of
   * ancestors in a column to the right, father above mother. */
  function pedigreeSvg(data, state, marks) {
    var G = state.gen, s = slots(data, state.root, G);
    var bw = 180, bh = 40, cw = 212;
    var H = Math.max(Math.pow(2, G - 1) * 48, 240), W = 20 + (G - 1) * cw + bw;
    var out = [];
    for (var g = 0; g < G; g++) {
      var cells = Math.pow(2, g);
      for (var i = 0; i < cells; i++) {
        var n = cells + i, key = s.ids[n];
        var known = g > 0 && s.ids[n >> 1] && !isPrivate(data, s.ids[n >> 1], state);
        if (!key && !(state.walls && known)) continue;
        var x = 10 + g * cw, y = H * (i + 0.5) / cells;
        if (g > 0) {
          var py = H * ((i >> 1) + 0.5) / (cells / 2);
          out.push('<path class="chart-line' + (s.weak[n] ? ' chart-line-weak' : '') + (s.guess[n] ? ' chart-line-guess' : '') +
            '" d="M' + (x - cw + bw) + ' ' + py.toFixed(1) + 'H' + (x - 16) + 'V' + y.toFixed(1) + 'H' + x + '"/>');
        }
        var rect = '<rect x="' + x + '" y="' + (y - bh / 2).toFixed(1) + '" width="' + bw + '" height="' + bh + '" rx="6"/>';
        if (!key) {
          marks.empty = true;
          out.push('<g class="chart-empty">' + rect + '<text x="' + (x + 10) + '" y="' + (y + 4).toFixed(1) +
            '" font-size="12" class="chart-empty-text">Not recorded</text></g>');
          continue;
        }
        var side = state.shade ? sideOf(n) : 0;
        if (side) marks.side = true;
        var yrs = yearsOf(data, key, state);
        out.push('<g ' + nodeAttrs(data, key, state, (g === 0 ? 'chart-root' : '') + (side ? ' chart-side-' + side : ''),
          marks, { weak: s.weak[n], guess: s.guess[n] }) + '>' + rect +
          '<text x="' + (x + 10) + '" y="' + (y + (yrs ? -2 : 4)).toFixed(1) + '" font-size="12"' +
          (g === 0 ? ' font-weight="700"' : '') + '>' + esc(fit(nameOf(data, key, state), 26)) + '</text>' +
          (yrs ? '<text class="chart-years" x="' + (x + 10) + '" y="' + (y + 13).toFixed(1) + '" font-size="10">' + esc(yrs) + '</text>' : '') + '</g>');
      }
    }
    return '<svg class="family-chart chart-pedigree' + (state.shade ? ' chart-shaded' : '') + '" viewBox="0 0 ' +
      W + ' ' + H + '" role="img" aria-label="Pedigree chart of ' + esc(nameOf(data, state.root, state)) + '">' +
      out.join('') + '</svg>';
  }

  /* Descendants, as an indented list of boxes: each person, their husbands
   * or wives beside them, and their children under them, for `gen`
   * generations. Stepchildren are not descendants and are left out; an
   * adopted or foster child is labelled so. Nothing is drawn under a
   * Private card. */
  function descendantRows(data, state) {
    var kids = childrenIndex(data);
    var rows = [];
    var seen = {};
    function walk(key, depth, nature, mark) {
      var row = { key: key, depth: depth, nature: nature || '', mark: mark || '', spouses: [] };
      rows.push(row);
      if (isPrivate(data, key, state) || seen[key]) return row;
      seen[key] = true;
      row.spouses = (data.people[key].sp || []).map(function (sp) { return sp[0]; });
      if (depth >= state.gen - 1) return row;
      (kids[key] || []).forEach(function (k) {
        if (k[1] === 'step') return;
        row.children = true;
        walk(k[0], depth + 1, k[1], k[2]);
      });
      return row;
    }
    walk(state.root, 0, '', '');
    return rows;
  }

  function descendantsSvg(data, state, marks) {
    var rows = descendantRows(data, state);
    var bw = 200, bh = 36, rh = 48, ind = 40;
    var out = [], W = 0, parentAt = [];
    rows.forEach(function (row, i) {
      var x = 10 + row.depth * ind, y = 10 + i * rh;
      parentAt[row.depth] = { x: x, y: y };
      if (row.depth > 0) {
        var p = parentAt[row.depth - 1];
        out.push('<path class="chart-line' + (row.mark === 'w' ? ' chart-line-weak' : '') + (row.mark === 'h' ? ' chart-line-guess' : '') +
          '" d="M' + (p.x + 16) + ' ' + (p.y + bh) + 'V' + (y + bh / 2) + 'H' + x + '"/>');
      }
      var yrs = yearsOf(data, row.key, state);
      var label = nameOf(data, row.key, state);
      var note = row.nature && !isPrivate(data, row.key, state) ? ' (' + (row.nature === 'adoptive' ? 'adopted' : row.nature) + ')' : '';
      // The name is shortened to fit, never the word for the tie.
      out.push('<g ' + nodeAttrs(data, row.key, state, row.depth === 0 ? 'chart-root' : '', marks,
        { weak: row.mark === 'w', guess: row.mark === 'h' }) + '><rect x="' + x + '" y="' + y + '" width="' + bw +
        '" height="' + bh + '" rx="6"/><text x="' + (x + 10) + '" y="' + (y + (yrs ? 15 : 22)) + '" font-size="12"' +
        (row.depth === 0 ? ' font-weight="700"' : '') + '>' + esc(fit(label, 28 - note.length) + note) + '</text>' +
        (yrs ? '<text class="chart-years" x="' + (x + 10) + '" y="' + (y + 29) + '" font-size="10">' + esc(yrs) + '</text>' : '') + '</g>');
      var sx = x + bw + 10;
      row.spouses.forEach(function (sp, j) {
        var tie = (data.people[row.key].sp || [])[j] || [];
        var text = (j === 0 ? 'm. ' : '') + nameOf(data, sp, state);
        var year = state.dates && !isPrivate(data, sp, state) && !isPrivate(data, row.key, state) ?
          tie[1] : '';
        if (year) text += ' (' + year + ')';
        if (j < row.spouses.length - 1) text += ',';
        // An unsourced guess at a marriage reads as one.
        out.push('<g ' + nodeAttrs(data, sp, state, 'chart-spouse', marks, { guess: tie[2] === 'h' }) +
          '><text x="' + sx + '" y="' + (y + 22) +
          '" font-size="12">' + esc(text) + '</text></g>');
        sx += text.length * 6.2 + 8;
      });
      W = Math.max(W, sx + 10);
    });
    var H = 20 + rows.length * rh;
    return '<svg class="family-chart chart-descendants" viewBox="0 0 ' + Math.ceil(W) + ' ' + H +
      '" role="img" aria-label="Descendants of ' + esc(nameOf(data, state.root, state)) + '">' + out.join('') + '</svg>';
  }

  /* The chart for the state, and what it drew (for the legend). */
  function draw(data, state) {
    var marks = newMarks();
    var fn = state.type === 'pedigree' ? pedigreeSvg : state.type === 'descendants' ? descendantsSvg : fanSvg;
    return { svg: fn(data, state, marks), marks: marks };
  }

  /* "Ancestors of Warren Hartley, 4 generations". */
  function chartTitle(data, state) {
    return TITLES[state.type] + ' ' + nameOf(data, state.root, state) + ', ' + state.gen + ' generations';
  }

  /* The legend names only what the chart drew. */
  function legend(marks, state) {
    var out = [];
    if (marks.side && state.type !== 'descendants') out.push('Blue: father’s side. Lilac: mother’s side.');
    if (marks.empty) out.push('Dashed: a parent not recorded yet.');
    if (marks.priv) out.push('Private: a living relative.');
    if (marks.weak) out.push('Faded: a tie that rests on weak proof, such as a family story.');
    if (marks.guess) out.push('Dotted: an unsourced guess, not yet backed by a record.');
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

  /* The line above the chart for the selected person. */
  function selectionHtml(data, key, state) {
    if (isPrivate(data, key, state)) {
      return '<b>Private</b> <span class="note">A living relative. Nothing more is shown.</span>';
    }
    var p = data.people[key];
    var pron = p.s === 'm' ? 'his' : p.s === 'f' ? 'her' : 'their';
    var out = '<b>' + esc(p.n) + '</b>' + (p.y ? ' <span class="note">' + esc(p.y) + '</span>' : '');
    if (key === state.root) out += ' <span class="note">(the chart starts here)</span>';
    out += p.u ? ' <a href="' + esc(p.u) + '">Open ' + pron + ' page</a>' :
      ' <span class="note">No page of ' + pron + ' own yet.</span>';
    if (key !== state.root) {
      out += ' <button type="button" class="chart-link" data-chart-reroot="' + esc(key) + '">Start the chart from here</button>';
    }
    return out;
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

  /* A file name from the chart's title, never an id. */
  function slug(text) {
    return String(text).normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase()
      .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'family-chart';
  }

  function dateWords(d) {
    return d.getDate() + ' ' + MONTHS[d.getMonth()] + ' ' + d.getFullYear();
  }

  var api = { parseHash: parseHash, initialState: initialState, hashFor: hashFor, slots: slots,
    birthParents: birthParents, childrenIndex: childrenIndex, sideOf: sideOf, fanSvg: fanSvg,
    pedigreeSvg: pedigreeSvg, descendantRows: descendantRows, descendantsSvg: descendantsSvg,
    draw: draw, chartTitle: chartTitle, legend: legend, selectionHtml: selectionHtml, tiles: tiles,
    printLines: printLines, tileLines: tileLines,
    slug: slug, chartFileName: chartFileName, isPrivate: isPrivate, dateWords: dateWords,
    // The box parts the relationship page (fha-relate.js) draws with.
    esc: esc, fit: fit, nameOf: nameOf, yearsOf: yearsOf };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (!global.document) return;
  global.FhaCharts = api;

  /* The page. */
  function page(root) {
    var data = global.FHA_CHART;
    if (!data || !data.people || !data.people[data.start]) return;
    var doc = global.document;
    var body = doc.body;
    var state = initialState(data, global.location.hash);
    var q = function (sel) { return root.querySelector(sel); };
    var holder = q('[data-chart-body]'), sheet = q('[data-chart-sheet]');
    var bar = q('[data-chart-selection]'), msg = q('[data-chart-msg]');
    var archive = root.getAttribute('data-archive') || '';

    function render() {
      var drawn = draw(data, state);
      holder.innerHTML = drawn.svg;
      var svg = holder.querySelector('svg');
      var title = chartTitle(data, state);
      if (svg) {
        svg.setAttribute('data-fha-chart', chartFileName(data, state));
        // The chart's own size on screen (it scrolls on a phone).
        var vb = (svg.getAttribute('viewBox') || '').split(/\s+/);
        if (vb.length === 4) { svg.setAttribute('width', vb[2]); svg.setAttribute('height', vb[3]); }
      }
      var lines = printLines(data, state, drawn.marks, archive, new Date());
      q('[data-chart-title]').textContent = lines[0];
      q('[data-chart-legend]').textContent = lines[1];
      q('[data-chart-from]').textContent = lines[2];
      sheet.classList.toggle('chart-preview', state.preview);
      body.setAttribute('data-paper', state.paper);
      body.setAttribute('data-orient', state.orient);
      body.classList.toggle('chart-tiled', state.tiles > 1);
      var note = q('[data-chart-paper-note]');
      note.hidden = !state.preview;
      note.textContent = 'Shown on ' + ({ letter: 'Letter', a4: 'A4', tabloid: 'Tabloid', a3: 'A3' })[state.paper] +
        ' paper, ' + state.orient + (state.tiles > 1 ? ', across ' + state.tiles + ' pages' : ', on one page') +
        '. Your browser’s print window has the last word: choose the same paper and orientation there.';
      Array.prototype.forEach.call(root.querySelectorAll('[data-chart-type]'), function (b) {
        b.setAttribute('aria-pressed', String(b.getAttribute('data-chart-type') === state.type));
      });
      Array.prototype.forEach.call(root.querySelectorAll('[data-chart-orient]'), function (b) {
        b.setAttribute('aria-pressed', String(b.getAttribute('data-chart-orient') === state.orient));
      });
      var picker = q('#chart-start');
      if (picker && doc.activeElement !== picker) picker.value = nameOf(data, state.root, state);
      buildTiles(svg, drawn.marks);
      select(state.sel && data.people[state.sel] ? state.sel : state.root);
    }

    function buildTiles(svg, marks) {
      var box = q('[data-chart-tiles-print]');
      box.innerHTML = '';
      if (!svg || state.tiles < 2) return;
      var vb = (svg.getAttribute('viewBox') || '').split(/\s+/).map(Number);
      tiles(vb, state.tiles).forEach(function (t, i, all) {
        var div = doc.createElement('div');
        div.className = 'chart-tile';
        var copy = svg.cloneNode(true);
        copy.removeAttribute('data-fha-chart');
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

    function select(key) {
      state.sel = key;
      bar.innerHTML = selectionHtml(data, key, state);
      bar.hidden = false;
      Array.prototype.forEach.call(holder.querySelectorAll('.chart-node'), function (n) {
        n.classList.toggle('chart-selected', n.getAttribute('data-id') === key);
      });
    }

    function reroot(key) {
      if (!data.people[key] || isPrivate(data, key, state)) return;
      state.root = key;
      state.sel = null;
      global.location.hash = hashFor(state);
    }

    function remember() {
      try { global.history.replaceState(null, '', '#' + hashFor(state)); } catch (e) { /* file:// may refuse */ }
    }

    holder.addEventListener('click', function (ev) {
      var n = ev.target.closest && ev.target.closest('.chart-node');
      if (n) select(n.getAttribute('data-id'));
    });
    holder.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Enter' && ev.key !== ' ') return;
      var n = ev.target.closest && ev.target.closest('.chart-node');
      if (n) { ev.preventDefault(); select(n.getAttribute('data-id')); }
    });
    bar.addEventListener('click', function (ev) {
      var b = ev.target.closest && ev.target.closest('[data-chart-reroot]');
      if (b) reroot(b.getAttribute('data-chart-reroot'));
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-type]'), function (b) {
      b.addEventListener('click', function () { state.type = b.getAttribute('data-chart-type'); remember(); render(); });
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-orient]'), function (b) {
      b.addEventListener('click', function () { state.orient = b.getAttribute('data-chart-orient'); render(); });
    });
    Array.prototype.forEach.call(root.querySelectorAll('[data-chart-opt]'), function (box) {
      var k = box.getAttribute('data-chart-opt');
      box.checked = !!state[k];
      box.addEventListener('change', function () { state[k] = box.checked; render(); });
    });
    var gen = q('[data-chart-gen]');
    gen.value = String(state.gen);
    gen.addEventListener('change', function () { state.gen = parseInt(gen.value, 10) || 4; remember(); render(); });
    q('[data-chart-paper]').addEventListener('change', function (ev) { state.paper = ev.target.value; render(); });
    q('[data-chart-tiles]').addEventListener('change', function (ev) { state.tiles = parseInt(ev.target.value, 10) || 1; render(); });
    global.addEventListener('hashchange', function () {
      var next = initialState(data, global.location.hash);
      state.root = next.root; state.type = next.type; state.gen = next.gen; state.sel = null;
      gen.value = String(state.gen);
      render();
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
        (what === 'png' ? saver.savePng : saver.saveSvg)(svg.getAttribute('data-fha-chart'), say);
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
    q('[data-chart-tools]').hidden = false;
    q('[data-chart-links]').hidden = false;
    render();
  }

  function init() {
    var root = global.document.querySelector('.chart-page');
    if (root) page(root);
  }
  if (global.document.readyState === 'loading') global.document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : this);
