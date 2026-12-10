/* fha-search.js: the search box of the family site.
 *
 * A cousin types a name, a place or a record title in the box at the top of
 * any page and sees suggestions as she types, grouped as People, Places,
 * Records and Events; Enter on the words alone opens the search page with
 * every match. It works from a USB stick with no internet: the words to
 * search are in data/search-data.js (window.FHA_SEARCH: people, places,
 * events) and data/sources-data.js (window.FHA_SOURCES: records), written by
 * fha site from the pages this site already shows. The header box loads
 * them with a <script> tag the first time it is used, so a page that is only
 * read never downloads them, and nothing is fetched or stored.
 *
 * The suggestion list (combobox()) is shared with the person, place and
 * record boxes on the index pages (vendor/fha-index.js).
 *
 * Spelling: the query is folded by the same rule the build used for the
 * names (fold(), driven by the table in the data file), so "Kowalsky" finds
 * Kowalski. Every word typed must start some word of an entry; a person can
 * also be found by a married partner's surname, ranked below a match on
 * their own names. When that finds nothing at all, nearMatches() looks for
 * people and places a slip of the keys away ("Hartly", "Margret Cole") and
 * the page offers them under "Did you mean Hartley?". Results are built
 * with text nodes only, never as HTML.
 *
 * Also loadable from node (module.exports), so the build's tests can check
 * that fold() and search() agree with the Python side. */
(function () {
  'use strict';

  var MIN_LETTERS = 2;     // a shorter query shows nothing
  var GROUP_LIMIT = 25;    // results shown per group before "Show all"
  var DEBOUNCE_MS = 150;

  /* The search words of `text`: accents folded (table.chars, then NFKD with
   * every mark dropped), lower case, table.pairs replaced in order, doubled
   * letters once, split on anything that is not a-z or 0-9. The same steps
   * as site.py's _search_fold. */
  function fold(text, table) {
    return finish(plain(text, table), table);
  }

  /* The first steps of fold(): accents folded, lower case. */
  function plain(text, table) {
    var chars = (table && table.chars) || {};
    var s = '';
    for (var ch of String(text == null ? '' : text)) {
      s += Object.prototype.hasOwnProperty.call(chars, ch) ? chars[ch] : ch;
    }
    return s.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase();
  }

  /* The rest of fold(): the pairs in order, doubled letters once, split. */
  function finish(s, table) {
    var pairs = (table && table.pairs) || [];
    for (var i = 0; i < pairs.length; i++) {
      s = s.split(pairs[i][0]).join(pairs[i][1]);
    }
    s = s.replace(/([a-z])\1+/g, '$1');
    return s.split(/[^a-z0-9]+/).filter(Boolean);
  }

  /* The query as a list of words, each a list of the folded forms that may
   * start a word of an entry. The box searches as she types, so a word can
   * stop partway through a spelling the fold rewrites: "Step" is on its way
   * to "Stephen", shipped as "stefen". Such a word also tries each way of
   * finishing that spelling ("Steph" -> "stef"), so it keeps finding the
   * name while she types. These forms only add matches, never lose one.
   * A word of two letters or more that folds to one ("Yi" -> "i", "Ll")
   * is marked `whole`: it finds only that one-letter word, not every name
   * starting with the letter. */
  function queryWords(query, table) {
    var pairs = (table && table.pairs) || [];
    return plain(query, table).split(/[^a-z0-9]+/).filter(Boolean).map(function (raw) {
      var forms = [];
      var add = function (text) {
        var f = finish(text, table);
        if (f.length === 1 && forms.indexOf(f[0]) < 0) forms.push(f[0]);
      };
      add(raw);
      forms.whole = raw.length >= MIN_LETTERS && forms[0].length < MIN_LETTERS;
      pairs.forEach(function (pair) {
        for (var n = 1; n < pair[0].length; n++) {
          if (raw.slice(-n) === pair[0].slice(0, n)) add(raw + pair[0].slice(n));
        }
      });
      return forms;
    });
  }

  function tokensOf(t) {
    return t ? t.split(' ') : [];
  }

  /* How well one entry matches the query words (from queryWords()): 3 for
   * each word that is a whole word of the entry, 2 for each that starts
   * one, 1.5 for one found only by finishing a folded spelling (so "Mart"
   * lists Martin above Marchetti, and Enter opens Martin), 1 for each found
   * only in a married surname. 0 when any word matches nothing. */
  function score(words, entry) {
    var own = tokensOf(entry.t);
    var total = 0;
    var married = null;
    for (var i = 0; i < words.length; i++) {
      var forms = words[i];
      var best = 0;
      for (var j = 0; j < own.length && best < 3; j++) {
        for (var f = 0; f < forms.length && best < 3; f++) {
          if (own[j].indexOf(forms[f]) !== 0) continue;
          if (own[j] === forms[f] && f === 0) best = 3;
          else if (!forms.whole) best = Math.max(best, f === 0 ? 2 : 1.5);
        }
      }
      if (!best && entry.m) {
        for (var k = 0; k < entry.m.length && !best; k++) {
          var mt = tokensOf(entry.m[k].t);
          for (var n = 0; n < mt.length && !best; n++) {
            for (var g = 0; g < forms.length; g++) {
              if (forms.whole ? mt[n] === forms[g] : mt[n].indexOf(forms[g]) === 0) {
                best = 1; married = married || entry.m[k].label; break;
              }
            }
          }
        }
      }
      if (!best) return { score: 0 };
      total += best;
    }
    return { score: total, married: married };
  }

  /* Every match in one list, best first; equal scores keep the list's own
   * (alphabetical) order. */
  function rank(words, list, isPerson) {
    var hits = [];
    (list || []).forEach(function (entry, order) {
      var r = score(words, entry);
      if (!r.score) return;
      var out = {};
      for (var key in entry) {
        if (key !== 't' && key !== 'm') out[key] = entry[key];
      }
      if (isPerson && r.married) out.married = r.married;
      hits.push({ score: r.score, order: order, entry: out });
    });
    hits.sort(function (a, b) { return (b.score - a.score) || (a.order - b.order); });
    return hits.map(function (h) { return h.entry; });
  }

  /* Whether `query` is long enough to search: two letters or digits as
   * typed, before the fold ("Yi" folds to one letter and still counts). */
  function longEnough(query, table) {
    return plain(query, table).replace(/[^a-z0-9]+/g, '').length >= MIN_LETTERS;
  }

  /* {people, places, sources, events}: the matches for `query` in `data`
   * (window.FHA_SEARCH). Fewer than two letters finds nothing. */
  function search(data, query) {
    var table = data && data.fold;
    var words = queryWords(query, table);
    if (!words.length || !longEnough(query, table)) {
      return { people: [], places: [], sources: [], events: [], organizations: [] };
    }
    return {
      people: rank(words, data.people, true),
      places: rank(words, data.places, false),
      sources: rank(words, data.sources, false),
      events: rank(words, data.events, false),
      organizations: rank(words, data.organizations, false)
    };
  }

  /* How many one-letter slips (a letter added, dropped or changed, or two
   * letters side by side swapped) turn `a` into `b`; max + 1 as soon as it
   * is plainly more than `max`. */
  function slips(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    var before = null;
    var prev = [];
    for (var j = 0; j <= b.length; j++) prev.push(j);
    for (var i = 1; i <= a.length; i++) {
      var cur = [i];
      var low = i;
      for (j = 1; j <= b.length; j++) {
        var v = Math.min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (before && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          v = Math.min(v, before[j - 2] + 1);
        }
        cur.push(v);
        if (v < low) low = v;
      }
      if (low > max) return max + 1;
      before = prev;
      prev = cur;
    }
    return prev[b.length];
  }

  /* How many slips a typed word may carry: one in a word of five letters
   * or more, two in one of eight or more, none in a shorter word, where one
   * letter makes a different name ("Mary" is not a slip for "May"). */
  function slipsAllowed(word) {
    return word.length >= 8 ? 2 : (word.length >= 5 ? 1 : 0);
  }

  /* The word of `name` as it is written that folds to `token`, so "Did you
   * mean" shows "Hartley", not the folded "hartlei". */
  function writtenWord(name, token, table) {
    var parts = String(name || '').split(/[\s,()]+/);
    for (var i = 0; i < parts.length; i++) {
      var f = fold(parts[i], table);
      if (f.length === 1 && f[0] === token) return parts[i];
    }
    return null;
  }

  /* When search() finds nothing at all: the people and places whose names
   * are a slip or two from what was typed, so "Hartly" finds the Hartleys
   * and "Margret Cole" finds Margaret Cole. Every word typed must start a
   * word of the name or be that close to one. Nearest first, then in the
   * list's own order. `words` is the query as the best match spells it
   * ("Hartley"), for "Did you mean Hartley?". Null when nothing is that
   * close. It runs only after a search that found nothing, so a search that
   * finds something costs nothing more. */
  function nearMatches(data, query) {
    var table = data && data.fold;
    if (!data || !longEnough(query, table)) return null;
    var typed = plain(query, table).split(/[^a-z0-9]+/).filter(Boolean);
    var words = queryWords(query, table).map(function (forms) { return forms[0]; });
    if (!words.length || words.length !== typed.length ||
        words.some(function (w) { return !w; })) return null;
    var spelled = null;
    function near(list) {
      var hits = [];
      (list || []).forEach(function (entry, order) {
        var own = tokensOf(entry.t);
        var total = 0;
        var fixes = [];
        for (var i = 0; i < words.length; i++) {
          var max = slipsAllowed(words[i]);
          var best = max + 1;
          var bestTok = null;
          for (var j = 0; j < own.length && best > 0; j++) {
            var d = own[j].indexOf(words[i]) === 0 ? 0 : slips(words[i], own[j], max);
            if (d < best) { best = d; bestTok = own[j]; }
          }
          if (best > max) return;
          total += best;
          fixes.push(bestTok);
        }
        if (!total) return;
        var out = {};
        for (var key in entry) {
          if (key !== 't' && key !== 'm') out[key] = entry[key];
        }
        hits.push({ total: total, order: order, entry: out, fixes: fixes });
      });
      hits.sort(function (a, b) { return (a.total - b.total) || (a.order - b.order); });
      if (hits.length && (!spelled || hits[0].total < spelled.total)) {
        var first = hits[0];
        // The word may be in the name only as written in full: "Bradford"
        // in "Edith Louise (Hartley) Bradford", shown as Edith Louise Hartley.
        spelled = { total: first.total, text: typed.map(function (w, i) {
          return (first.fixes[i] && (writtenWord(first.entry.name, first.fixes[i], table) ||
                                     writtenWord(first.entry.full, first.fixes[i], table))) || w;
        }).join(' ') };
      }
      return hits.map(function (h) { return h.entry; });
    }
    var found = { people: near(data.people), places: near(data.places),
                  sources: [], events: [], organizations: [] };
    if (!found.people.length && !found.places.length) return null;
    found.words = spelled.text;
    return found;
  }

  /* The site's lists as one object for search(): the names, places and
   * events of data/search-data.js (window.FHA_SEARCH) and the records of
   * data/sources-data.js (window.FHA_SOURCES), whichever have loaded.
   * Null when the name list is missing. */
  function collect(win) {
    var names = win && win.FHA_SEARCH;
    if (!names) return null;
    var records = win.FHA_SOURCES;
    return {
      fold: names.fold, people: names.people || [], places: names.places || [],
      events: names.events || [], organizations: names.organizations || [],
      sources: (records && records.sources) || []
    };
  }

  /* The suggestions under the header box: a few of each kind, grouped as
   * on the search page. */
  var SUGGEST_LIMITS = { people: 5, places: 3, sources: 3, events: 3, organizations: 3 };
  var GROUP_TITLES = { people: 'People', places: 'Places', sources: 'Records', events: 'Events',
                       organizations: 'Organizations' };
  var KINDS = ['people', 'places', 'sources', 'events', 'organizations'];

  function suggestions(data, query) {
    if (!data || !longEnough(query, data.fold)) return [];
    var found = search(data, query);
    // Nothing found: offer the names a slip away, with "Did you mean ...?"
    // above the first group (its own line, so the group keeps its heading).
    var near = KINDS.some(function (kind) { return found[kind].length; })
      ? null : nearMatches(data, query);
    if (near) found = near;
    var out = [];
    KINDS.forEach(function (kind) {
      found[kind].slice(0, SUGGEST_LIMITS[kind]).forEach(function (entry, i) {
        out.push({ kind: kind, group: i === 0 ? GROUP_TITLES[kind] : null,
                   lead: near && !out.length ? 'Did you mean ' + near.words + '?' : null,
                   text: entry.name || entry.title, detail: detailOf(entry, kind),
                   href: entry.href });
      });
    });
    return out;
  }

  /* The short grey words after a match, so two people of one name can be
   * told apart: a person's years and how they are related (or where they
   * were born), a place's larger place, a record's or an event's year when
   * its title does not already say it. */
  function detailOf(entry, kind) {
    var parts = [];
    if (kind === 'people') {
      if (entry.years) parts.push(entry.years);
      if (entry.married) parts.push(entry.married);
      else if (entry.line) parts.push(entry.line);
    } else if (kind === 'places') {
      if (entry.within) parts.push(entry.within);
    } else if (kind === 'organizations') {
      if (entry.line) parts.push(entry.line);
    } else if (entry.year && String(entry.title).indexOf(entry.year) < 0) {
      parts.push(entry.year);
    }
    return parts.join(', ');
  }

  var api = { fold: fold, search: search, nearMatches: nearMatches, collect: collect,
              suggestions: suggestions, detailOf: detailOf, longEnough: longEnough };
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  window.FhaSearch = api;

  // The page.

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  /* Load the site's list files (data/search-data.js, data/sources-data.js)
   * by adding <script> tags, which works from a USB stick where fetch()
   * does not. Each file is asked for once per page, and not at all when the
   * page already loaded it with its own <script> tag (search.html, the
   * index pages); `done` runs when every file named has loaded or failed. */
  var requested = {};
  var GLOBAL_OF = { 'search-data.js': 'FHA_SEARCH', 'sources-data.js': 'FHA_SOURCES' };
  function load(root, files, done) {
    var waiting = 0;
    var finished = false;
    function one() {
      waiting -= 1;
      if (waiting <= 0 && !finished) { finished = true; if (done) done(); }
    }
    files.forEach(function (name) {
      var state = requested[name];
      if (GLOBAL_OF[name] && window[GLOBAL_OF[name]]) state = requested[name] = 'done';
      if (state === 'done') return;
      waiting += 1;
      if (state) { state.push(one); return; }
      var queue = requested[name] = [one];
      var tag = document.createElement('script');
      tag.src = root + '/data/' + name;
      tag.onload = tag.onerror = function () {
        requested[name] = 'done';
        queue.forEach(function (fn) { fn(); });
      };
      document.head.appendChild(tag);
    });
    if (!waiting && !finished) { finished = true; if (done) done(); }
  }

  /* The small drawing beside each suggestion, so a person, a place and a
   * record of one name are told apart at a glance: the same drawings as
   * the site's icons (_icons.html), drawn in the text's colour. Hidden from
   * a screen reader, which hears the group's heading instead. */
  var KIND_ICONS = {
    people: 'M12.5 6.5A2.5 2.5 0 1 1 7.5 6.5A2.5 2.5 0 1 1 12.5 6.5ZM4.5 17C4.5 13.6 7 11.5 10 11.5S15.5 13.6 15.5 17',
    places: 'M10 17.5C10 17.5 15 12.5 15 8A5 5 0 0 0 5 8C5 12.5 10 17.5 10 17.5ZM11.5 8A1.5 1.5 0 1 1 8.5 8A1.5 1.5 0 1 1 11.5 8Z',
    sources: 'M5 2.5H12L15 5.5V17.5H5ZM12 2.5V5.5H15M7.5 9H12.5M7.5 12H12.5M7.5 15H10.5',
    events: 'M10 3L11.8 7.6L16.5 7.8L12.8 10.8L14.1 15.5L10 12.8L5.9 15.5L7.2 10.8L3.5 7.8L8.2 7.6Z',
    organizations: 'M13 7A3 3 0 1 1 7 7A3 3 0 1 1 13 7ZM7.8 9.2L6.5 17L10 15L13.5 17L12.2 9.2'
  };
  function kindIcon(d) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'icon combo-icon');
    svg.setAttribute('viewBox', '0 0 20 20');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.5');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    var path = document.createElementNS(ns, 'path');
    path.setAttribute('d', d);
    svg.appendChild(path);
    return svg;
  }

  /* A text box that suggests as she types: the header search box, and the
   * person, place and record boxes on the index pages (vendor/fha-index.js).
   * opts.options(query) gives [{text, detail, group, lead, kind, face}],
   * `lead` a line above the group ("Did you mean Hartley?"), `kind` the
   * search file's list it came from (people, places, ...), which draws its
   * icon (KIND_ICONS), and `face` a picture's address drawn small beside
   * the words in place of the icon; opts.choose(option) runs on
   * Enter or a click. Up and Down move through the list; Enter
   * takes the highlighted one, or with none highlighted runs opts.enter()
   * (when given) or takes the first; Escape closes the list, and a second
   * Escape runs opts.clear(). Every suggestion is built with text nodes,
   * never as HTML. */
  var comboCount = 0;
  function combobox(input, opts) {
    comboCount += 1;
    var listId = 'fha-combo-' + comboCount;
    var list = el('ul', 'combo-list');
    list.id = listId;
    list.setAttribute('role', 'listbox');
    list.hidden = true;
    input.parentNode.insertBefore(list, input.nextSibling);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-controls', listId);
    var items = [];
    var active = -1;
    var timer = null;

    function close() {
      list.hidden = true;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      active = -1;
    }

    function highlight(i) {
      if (active >= 0 && items[active]) items[active].node.setAttribute('aria-selected', 'false');
      active = i;
      if (active >= 0 && items[active]) {
        items[active].node.setAttribute('aria-selected', 'true');
        input.setAttribute('aria-activedescendant', items[active].node.id);
        if (items[active].node.scrollIntoView) items[active].node.scrollIntoView({ block: 'nearest' });
      } else {
        input.removeAttribute('aria-activedescendant');
      }
    }

    function render() {
      while (list.firstChild) list.removeChild(list.firstChild);
      items = [];
      active = -1;
      input.removeAttribute('aria-activedescendant');
      (opts.options(input.value) || []).forEach(function (opt, i) {
        if (opt.lead) {
          var lead = el('li', 'combo-group combo-lead', opt.lead);
          lead.setAttribute('role', 'presentation');
          list.appendChild(lead);
        }
        if (opt.group) {
          var head = el('li', 'combo-group', opt.group);
          head.setAttribute('role', 'presentation');
          list.appendChild(head);
        }
        var li = el('li', 'combo-option' + (opt.extra ? ' combo-extra' : ''));
        li.id = listId + '-' + i;
        li.setAttribute('role', 'option');
        li.setAttribute('aria-selected', 'false');
        if (opt.face) {   // a face beside a name (the family map's person picker)
          var face = el('img', 'combo-face');
          face.setAttribute('src', opt.face);
          face.setAttribute('alt', '');
          face.setAttribute('width', '28');
          face.setAttribute('height', '28');
          li.appendChild(face);
        } else if (opt.kind && KIND_ICONS[opt.kind]) {
          li.appendChild(kindIcon(KIND_ICONS[opt.kind]));
        }
        li.appendChild(el('span', 'combo-text', opt.text));
        if (opt.detail) li.appendChild(el('span', 'combo-detail', opt.detail));
        li.addEventListener('mousedown', function (ev) {
          ev.preventDefault();
          take(opt);
        });
        list.appendChild(li);
        items.push({ node: li, opt: opt });
      });
      var open = list.firstChild !== null;
      list.hidden = !open;
      input.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    function take(opt) {
      close();
      opts.choose(opt);
    }

    input.addEventListener('input', function () {
      // The words changed, so the suggestions on show are stale: forget
      // the highlighted one at once, or an Enter before the list redraws
      // would open the old one.
      clearTimeout(timer);
      highlight(-1);
      items = [];
      timer = setTimeout(render, 60);
    });
    input.addEventListener('focus', function () {
      if (opts.focus) opts.focus(render);
    });
    input.addEventListener('blur', function () { setTimeout(close, 150); });
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        if (list.hidden) render();
        if (!items.length) return;
        ev.preventDefault();
        var step = ev.key === 'ArrowDown' ? 1 : -1;
        highlight((active + step + items.length) % items.length);
      } else if (ev.key === 'Enter') {
        clearTimeout(timer);
        if (active >= 0 && items[active]) {
          ev.preventDefault();
          take(items[active].opt);
        } else if (opts.enter) {
          close();
          opts.enter(ev);
        } else {
          render();
          ev.preventDefault();
          if (items.length) take(items[0].opt);
        }
      } else if (ev.key === 'Escape') {
        if (!list.hidden) { ev.preventDefault(); close(); }
        else if (opts.clear) { ev.preventDefault(); opts.clear(); }
      }
    });
    return { refresh: render, close: close };
  }
  api.load = load;
  api.combobox = combobox;

  /* The box in every page's header: the first time it is used it loads
   * the site's lists, then suggests people, places, records and events as
   * she types. Enter on a suggestion opens its page; Enter on the words
   * alone opens the search page with every match, as it does with no
   * script at all. */
  function header(form) {
    var input = form.querySelector('input[type="search"]');
    if (!input) return;
    var root = form.getAttribute('data-root') || '.';
    var ready = false;
    combobox(input, {
      focus: function (render) {
        load(root, ['search-data.js', 'sources-data.js'], function () {
          ready = true;
          if (document.activeElement === input && input.value) render();
        });
      },
      options: function (query) {
        if (!ready) return [];
        var data = collect(window);
        if (!data || !longEnough(query, data.fold)) return [];
        var found = suggestions(data, query);
        found.push({ extra: true, search: true, text: found.length
          ? 'Every match for "' + query.trim() + '"'
          : 'Nothing here matches "' + query.trim() + '". Open the search page' });
        return found;
      },
      choose: function (opt) {
        if (opt.search) { form.submit(); return; }
        window.location.href = root + '/' + opt.href;
      },
      enter: function () { /* the form sends the words to search.html */ }
    });
  }

  function resultItem(entry, kind) {
    var li = el('li');
    var a = el('a', null, (kind === 'sources' || kind === 'events') ? entry.title : entry.name);
    a.href = entry.href;
    li.appendChild(a);
    var extra = '';
    if (kind === 'people') {
      if (entry.years) extra += ' (' + entry.years + ')';
      if (entry.married) extra += ', ' + entry.married;
      else if (entry.line) extra += ', ' + entry.line;
    } else if (kind === 'places') {
      if (entry.within) extra += ', ' + entry.within;
    } else if (kind === 'organizations') {
      if (entry.line) extra += ', ' + entry.line;
    } else if (entry.year && entry.title.indexOf(entry.year) < 0) {
      extra += ' (' + entry.year + ')';
    }
    if (extra) li.appendChild(document.createTextNode(extra));
    return li;
  }

  function group(title, list, kind) {
    var section = el('section', 'search-group');
    section.appendChild(el('h2', null, title));
    var ul = el('ul', 'search-list');
    list.forEach(function (entry, i) {
      var li = resultItem(entry, kind);
      if (i >= GROUP_LIMIT) li.hidden = true;
      ul.appendChild(li);
    });
    section.appendChild(ul);
    if (list.length > GROUP_LIMIT) {
      var more = el('button', 'btn search-more', 'Show all ' + list.length);
      more.type = 'button';
      more.addEventListener('click', function () {
        ul.querySelectorAll('li[hidden]').forEach(function (li) { li.hidden = false; });
        more.remove();
      });
      section.appendChild(more);
    }
    return section;
  }

  function show(box, results, data, query) {
    while (results.firstChild) results.removeChild(results.firstChild);
    if (!data) {
      // search.html carries the message, with the People page link and the fix.
      var missing = document.getElementById('search-missing');
      if (missing) missing.hidden = false;
      return;
    }
    if (!longEnough(query, data.fold)) return;
    var found = search(data, query);
    var any = false;
    KINDS.forEach(function (kind) {
      if (!found[kind].length) return;
      any = true;
      results.appendChild(group(GROUP_TITLES[kind], found[kind], kind));
    });
    var near = any ? null : nearMatches(data, query);
    if (near) {
      // A slip of the keys: say what she probably meant, then show it.
      var guess = el('p', 'search-near');
      guess.appendChild(document.createTextNode('Nothing on this site is spelled "' +
        query.trim() + '". Did you mean '));
      var again = el('a', null, near.words);
      again.href = 'search.html?q=' + encodeURIComponent(near.words);
      guess.appendChild(again);
      guess.appendChild(document.createTextNode('?'));
      results.appendChild(guess);
      KINDS.forEach(function (kind) {
        if (near[kind].length) results.appendChild(group(GROUP_TITLES[kind], near[kind], kind));
      });
      return;
    }
    if (!any) {
      var p = el('p', 'empty');
      p.appendChild(document.createTextNode('Nothing on this site matches "' + query.trim() +
        '". Try fewer letters, or just the surname. Everyone on the site is also listed by family name on the '));
      var people = el('a', null, 'People page');
      people.href = 'people.html';
      p.appendChild(people);
      p.appendChild(document.createTextNode('.'));
      results.appendChild(p);
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('form.site-search').forEach(header);
    var box = document.getElementById('search-q');
    var results = document.getElementById('search-results');
    if (!box || !results) return;
    var data = collect(window);
    var timer = null;
    function run() {
      clearTimeout(timer);
      show(box, results, data, box.value);
    }
    box.value = new URLSearchParams(window.location.search).get('q') || '';
    run();
    box.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(run, DEBOUNCE_MS);
    });
    box.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Enter') return;
      ev.preventDefault();
      run();
      var first = results.querySelector('.search-list a');
      if (first) window.location.href = first.href;
    });
  });
})();
