/* fha-index.js: the index pages of the family site, and the boxes that pick
 * a person, a place or a record.
 *
 * An archive can hold 2,000 people and 10,000 records, so no index page
 * lists everything at once. A list has a title, a line saying what is
 * listed, the controls, a count ("Showing 1 to 50 of 9,812"), the list, and
 * either pages (Previous, "Page 2 of 5", Next) or "Show 50 more". The
 * controls are the shared parts of _parts.html (docs/DESIGN.md, "Shared
 * parts"): the filter bar's pills, pickers, drop-downs, joined switches and
 * search field, which `lister` runs; an older page may still use the plain
 * filter and sort links of _index.html, which it runs too. The page is
 * built complete for a reader with no script (its first 50 rows, or its
 * family names); this file adds the controls and the paging on top. What
 * she has chosen is kept after the # in the address
 * ("sources.html#type=Census&decade=1880&page=2"), so a filtered list can
 * be bookmarked or sent to a cousin, and the Back button undoes a choice.
 *
 * Also here for every page's lists: recordRow() and personRow(), the record
 * and person rows of _parts.html built in the browser, and bindPickers().
 *
 * The pages (each <article class="index-page" data-index="...">):
 *   people   - people.html: nobody is listed until she types a name; the
 *              family names below are plain links with JavaScript off.
 *   sources  - sources.html: every record, from data/sources-data.js (a
 *              long list from its parts, vendor/fha-parts.js), in
 *              the filter bar's reference form: kind pills, person and
 *              place pickers, decade and order drop-downs, search, pages.
 *   places   - places.html: a tree from the country down, already in the
 *              page; a search, a kind or a sort shows a flat list instead.
 *   any other word (events, surname, a person's records): a list
 *              already in the page, run from its rows' data-f-* / data-s-* /
 *              data-text (domPage). A page with its own data file adds
 *              its word to FhaIndex.pages (docs/DESIGN.md, "Building a
 *              list").
 *
 * The picker (picker()) is the box that chooses one person, place or
 * record: it suggests as she types, with each person's years and one line
 * that tells two people of one name apart. Up, Down, Enter and Escape work,
 * and there is no drop-down of everyone.
 *
 * Nothing is fetched: the lists are the <script> files the page loads
 * (data/search-data.js, data/sources-data.js), written by fha site from what
 * the site already shows. The one thing kept is which levels of the Places
 * tree are open (their anchor ids, in this tab's sessionStorage). Rows are
 * built with text nodes only, never as HTML. Also loadable from node
 * (module.exports) for the tests. */
(function () {
  'use strict';

  var PAGE_SIZE = 50;
  var PICKER_LIMIT = 8;

  /* What she has chosen, from the part of the address after #. A plain
   * anchor ("#letter-h") is not a choice and gives {}. */
  function parseHash(hash) {
    var text = String(hash || '').replace(/^#/, '');
    var out = {};
    if (text.indexOf('=') < 0) return out;
    text.split('&').forEach(function (pair) {
      var at = pair.indexOf('=');
      if (at <= 0) return;
      // A hand-typed or cut-off address ("#q=50%") is read as far as it
      // makes sense; a part that will not decode is left out.
      var key, value;
      try {
        key = decodeURIComponent(pair.slice(0, at));
        value = decodeURIComponent(pair.slice(at + 1).replace(/\+/g, ' '));
      } catch (e) {
        return;
      }
      if (value) out[key] = value;
    });
    return out;
  }

  /* The choices as the part after #, keys in a fixed order so one choice
   * always has one address. */
  function hashOf(state) {
    return Object.keys(state).sort().filter(function (k) {
      return state[k] !== undefined && state[k] !== null && state[k] !== '';
    }).map(function (k) {
      return encodeURIComponent(k) + '=' + encodeURIComponent(state[k]);
    }).join('&');
  }

  /* How every box on the site reads typed words (vendor/fha-fold.js), asked
   * for when it is needed. */
  function folding() {
    return typeof window !== 'undefined' && window.FhaFold ? window.FhaFold : require('./fha-fold.js');
  }

  /* Words as the lists compare them: accents off, lower case, and no mark
   * in them, so O'Brien typed with either apostrophe is found. The lists look
   * for each word anywhere in a row's words; the spelling rule of the full
   * search would be more than they need. */
  function plain(text) {
    return folding().fold(text);
  }

  /* The rows to show for `state`: every filter that has a value narrows
   * the list, then the words typed (cfg.query, best match first, or in
   * the sort she chose), else the chosen sort. Returns a new array; `rows`
   * is left as it was. */
  function select(rows, state, cfg) {
    var out = rows.slice();
    Object.keys(cfg.filters || {}).forEach(function (key) {
      if (state[key] === undefined || state[key] === '') return;
      var test = cfg.filters[key];
      out = out.filter(function (row) { return test(row, state[key]); });
    });
    if (state.q && cfg.query) {
      // Best match first, unless she chose a sort: "Newest first" still
      // holds after she types a word.
      out = cfg.query(out, state.q, state);
      if (state.sort && cfg.sorts && cfg.sorts[state.sort]) out.sort(cfg.sorts[state.sort]);
      return out;
    }
    var sort = cfg.sorts && (cfg.sorts[state.sort] || cfg.sorts[cfg.sortDefault]);
    if (sort) out.sort(sort);
    return out;
  }

  /* How many rows fall under each group heading, over the whole list (not
   * only the part shown), so "1880s, 312" stays true as she pages. */
  function groupCounts(list, group) {
    var counts = {};
    list.forEach(function (row) {
      var label = group(row);
      counts[label] = (counts[label] || 0) + 1;
    });
    return counts;
  }

  function number(n) {
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  /* "Showing 50 of 9,812 records", or every row when they all fit. With
   * `noWords` (a list with no search box) the empty line does not ask for
   * fewer words. */
  function countText(shown, total, noun, noWords) {
    var word = total === 1 ? noun[0] : noun[1];
    if (!total) return noWords ? 'Nothing matches. Try clearing a filter.'
                               : 'Nothing matches. Try fewer words, or clear a filter.';
    if (shown >= total) return number(total) + ' ' + word;
    return 'Showing ' + number(shown) + ' of ' + number(total) + ' ' + word;
  }

  /* The count line over a paged list: "Showing 1 to 50 of 104 records",
   * with "(filtered from 9,812)" when a choice has narrowed it. The same
   * words as `_index_range_text` in site.py. */
  function rangeText(first, last, total, everything, noun) {
    var word = total === 1 ? noun[0] : noun[1];
    if (!total) return 'Nothing matches. Try fewer words, or clear a filter.';
    var text = first === last ? 'Showing ' + number(first) + ' of ' + number(total) + ' ' + word
      : 'Showing ' + number(first) + ' to ' + number(last) + ' of ' + number(total) + ' ' + word;
    if (everything > total) text += ' (filtered from ' + number(everything) + ')';
    return text;
  }

  /* A year's decade as a heading, or "Undated". */
  function decadeLabel(decade) {
    return decade === null || decade === undefined || decade === '' ? 'Undated' : decade + 's';
  }

  var sourceSorts = {
    old: function (a, b) { return yearOf(a, 9999) - yearOf(b, 9999) || compare(a.title, b.title); },
    'new': function (a, b) { return yearOf(b, -1) - yearOf(a, -1) || compare(a.title, b.title); },
    type: function (a, b) { return compare(a.type, b.type) || yearOf(a, 9999) - yearOf(b, 9999) || compare(a.title, b.title); },
    title: function (a, b) { return compare(a.title, b.title); },
    // By where it is held, case and spacing aside; none recorded, or
    // "unknown", last.
    pub: function (a, b) {
      var x = heldKey(a), y = heldKey(b);
      return (x ? 0 : 1) - (y ? 0 : 1) || (x < y ? -1 : x > y ? 1 : 0) ||
        yearOf(a, 9999) - yearOf(b, 9999) || compare(a.title, b.title);
    }
  };

  /* Where a record is held, folded for sorting and grouping: case, accents
   * and spacing aside, so "FamilySearch" and "familysearch " sort as one;
   * '' when none is recorded or it says "unknown". */
  function heldKey(row) {
    var k = plain(row.r || '').replace(/\s+/g, ' ').trim();
    return k === 'unknown' ? '' : k;
  }

  /* The people a record names, for its row: up to three, then how many
   * more. The same words as `_people_words` in site.py. */
  function peopleWords(row, names) {
    var who = (row.p || []).map(function (i) { return names && names.people[i] && names.people[i].name; })
      .filter(Boolean);
    if (!who.length) return '';
    return who.slice(0, 3).join(', ') + (who.length > 3 ? ' and ' + (who.length - 3) + ' more' : '');
  }

  function yearOf(row, none) {
    var y = parseInt(row.year, 10);
    return isNaN(y) ? none : y;
  }

  function compare(a, b) {
    a = plain(a); b = plain(b);
    return a < b ? -1 : a > b ? 1 : 0;
  }

  /* The index-page rules for records, shared by the page and the tests:
   * filters by type, decade, person and place, the words typed through the
   * site's search (spelling variants match), and four sorts. `people` and
   * `places` are the lists in data/search-data.js; a record's `p` and `l`
   * point into them by position. */
  function sourceConfig(names) {
    var people = (names && names.people) || [];
    var places = (names && names.places) || [];
    var personAt = {};
    people.forEach(function (p, i) { personAt[idOf(p.href)] = i; });
    var placeAt = {};
    places.forEach(function (p, i) { placeAt[idOf(p.href)] = i; });
    return {
      filters: {
        type: function (row, v) { return row.type === v; },
        decade: function (row, v) { return String(row.d === undefined ? '' : row.d) === v || (v === 'undated' && row.d === undefined); },
        person: function (row, v) { return !!row.p && row.p.indexOf(personAt[v]) >= 0; },
        place: function (row, v) { return !!row.l && row.l.indexOf(placeAt[v]) >= 0; }
      },
      // The words typed find a record by its title (spelling variants
      // match, best match first), then by where it is held or the people
      // it names (every word somewhere in those), after the title matches.
      query: function (rows, q) {
        var api = searchApi();
        var found = api && names ? api.search({ fold: names.fold, sources: rows }, q).sources.slice() : [];
        var words = plain(q).split(/\s+/).filter(Boolean);
        if (!words.length) return found;
        var seen = new Set(found.map(function (row) { return row.href; }));
        rows.forEach(function (row) {
          if (seen.has(row.href)) return;
          var text = alsoText(row, people);
          if (words.every(function (w) { return text.indexOf(w) >= 0; })) found.push(row);
        });
        return found;
      },
      // Each kind pill counts the records it would show.
      facet: { type: function (row) { return row.type; } },
      sorts: sourceSorts,
      sortDefault: 'old',
      group: function (sort) {
        if (sort === 'old' || sort === 'new') return function (row) { return decadeLabel(row.d); };
        if (sort === 'type') return function (row) { return row.type; };
        if (sort === 'pub') {
          // One heading per place however it is spelled: the first spelling met names it.
          var named = {};
          return function (row) {
            var k = heldKey(row);
            if (!k) return 'Not recorded';
            if (!named[k]) named[k] = row.r.replace(/\s+/g, ' ').trim();
            return named[k];
          };
        }
        return null;
      },
      noun: ['record', 'records']
    };
  }

  /* The words a record is also found by: its title, where it is held and
   * the people it names, folded as the box folds them, worked out once per
   * record. */
  var alsoCache = typeof WeakMap === 'function' ? new WeakMap() : null;
  function alsoText(row, people) {
    if (alsoCache && alsoCache.has(row)) return alsoCache.get(row);
    var text = plain([row.title, row.r].concat((row.p || []).map(function (i) {
      return people[i] ? people[i].name : '';
    })).join(' '));
    if (alsoCache) alsoCache.set(row, text);
    return text;
  }

  /* The people-page rules: a name typed through the site's search, best
   * match first, or by year of birth. */
  function peopleConfig(names) {
    return {
      filters: {},
      query: function (rows, q, state) {
        var api = searchApi();
        if (!api || !names) return [];
        var found = api.search({ fold: names.fold, people: rows }, q).people;
        if (state && state.sort === 'born') found.sort(function (a, b) { return bornOf(a) - bornOf(b); });
        return found;
      },
      sorts: {},
      noun: ['person', 'people']
    };
  }

  function bornOf(row) {
    var y = parseInt(row.born, 10);
    return isNaN(y) ? 9999 : y;
  }

  function idOf(href) {
    var m = /([a-z]-[0-9a-z]{10})\.html$/i.exec(String(href || ''));
    return m ? m[1].toLowerCase() : '';
  }

  function searchApi() {
    if (typeof window !== 'undefined' && window.FhaSearch) return window.FhaSearch;
    if (typeof module === 'object' && module.exports && typeof require === 'function') {
      try { return require('./fha-search.js'); } catch (e) { return null; }
    }
    return null;
  }

  /* What a picker suggests for `query` among `list` (people, places or
   * records from data/search-data.js and data/sources-data.js): the best
   * matches first, at most eight, each with its years or larger place and
   * one line that tells two of one name apart. */
  function pickerOptions(names, list, kind, query) {
    var api = searchApi();
    if (!api || !names || !api.longEnough(query)) return [];
    var data = { fold: names.fold };
    data[kind] = list;
    return asOptions(api.search(data, query)[kind].slice(0, PICKER_LIMIT), kind);
  }

  function asOptions(found, kind) {
    var api = searchApi();
    return found.map(function (entry) {
      return { text: entry.name || entry.title, detail: api.detailOf(entry, kind),
               value: idOf(entry.href), entry: entry };
    });
  }

  /* A list's own keys in the address. Two lists on one page (a person's
   * Records and Photos) keep apart by a short prefix: "rec.type=Census"
   * belongs to the list whose namespace is "rec"; a key with no dot to the
   * list with none. `scoped` takes one list's keys out of the whole
   * address, `unscoped` puts them back beside the other lists' keys. */
  function scoped(full, ns) {
    var p = ns ? ns + '.' : '';
    var out = {};
    Object.keys(full).forEach(function (k) {
      if (p) { if (k.indexOf(p) === 0) out[k.slice(p.length)] = full[k]; }
      else if (k.indexOf('.') < 0) out[k] = full[k];
    });
    return out;
  }

  function unscoped(full, ns, local) {
    var p = ns ? ns + '.' : '';
    var out = {};
    Object.keys(full).forEach(function (k) {
      var mine = p ? k.indexOf(p) === 0 : k.indexOf('.') < 0;
      if (!mine) out[k] = full[k];
    });
    Object.keys(local).forEach(function (k) { out[p + k] = local[k]; });
    return out;
  }

  /* What the text after # says: choices ("type=Census&page=2") or an
   * anchor ("main", "rec-27"). An anchor keeps `last`, the choices made
   * before it, so "Skip to the page" or a footnote does not wipe the
   * filters: {choices, anchor}. */
  function readAddress(hash, last) {
    var text = String(hash || '').replace(/^#/, '');
    if (text && text.indexOf('=') < 0) {
      var id = text;
      try { id = decodeURIComponent(text); } catch (e) { /* keep it as typed */ }
      return { choices: last || '', anchor: id };
    }
    return { choices: text, anchor: '' };
  }

  /* What a picker suggests from choices the page gives itself (a gallery's
   * "Any person" over the people in it): `list` is [{value, text, detail}];
   * every word typed must start a word of the text; at most eight. */
  function localOptions(list, query) {
    if (plain(query).replace(/\s+/g, '').length < 2) return [];
    var out = [];
    (list || []).some(function (o) {
      if (folding().starts(o.text, query)) {
        out.push({ text: o.text, detail: o.detail || '', value: o.value });
      }
      return out.length >= PICKER_LIMIT;
    });
    return out;
  }

  var api = { parseHash: parseHash, hashOf: hashOf, select: select, plain: plain,
              countText: countText, rangeText: rangeText, groupCounts: groupCounts,
              sourceConfig: sourceConfig, peopleConfig: peopleConfig,
              pickerOptions: pickerOptions, idOf: idOf,
              peopleWords: peopleWords, sourceRowData: sourceRowData, heldKey: heldKey, facets: facets,
              scoped: scoped, unscoped: unscoped, readAddress: readAddress,
              localOptions: localOptions, chosenKeys: chosenKeys,
              keepOnClear: keepOnClear, pageHolding: pageHolding,
              PAGE_SIZE: PAGE_SIZE };
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  window.FhaIndex = api;

  // The pages.

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null && text !== '') node.textContent = text;
    return node;
  }

  /* The whole address's choices. An anchor after # ("#main", a footnote's
   * "#rec-27") keeps the last choices (`readAddress`). */
  var lastChoices = '';
  function addressState() {
    var read = readAddress(window.location.hash, lastChoices);
    if (!read.anchor) lastChoices = read.choices;
    return parseHash(read.choices);
  }

  function addressAnchor() {
    return readAddress(window.location.hash, lastChoices).anchor;
  }

  /* Change the address after # to `state` (every list's keys): a new
   * history entry for a filter or a sort (so Back undoes it), the same
   * entry for typing, for "Show 50 more" and for finding an anchor. */
  function setState(state, replace) {
    var text = hashOf(state);
    lastChoices = text;
    var target = text ? '#' + text : window.location.pathname + window.location.search;
    if (replace) {
      try { window.history.replaceState(null, '', target); return; } catch (e) { /* fall through */ }
    }
    if (text) window.location.hash = text;
    else {
      try { window.history.pushState(null, '', target); } catch (e) { window.location.hash = ''; }
      window.dispatchEvent(new Event('hashchange'));
    }
  }

  /* Put one list back to its start: drop its address keys (order, filters,
   * search, page) except the names in `keep` ("size"), as a new history
   * entry, and leave every other list's keys alone. For a link elsewhere on
   * the page that means "all of it, from the top". */
  api.clearNs = function (ns, keep) {
    var full = addressState();
    var p = ns ? ns + '.' : '';
    var out = {};
    Object.keys(full).forEach(function (k) {
      if (!p || k.indexOf(p) !== 0 || (keep || []).indexOf(k.slice(p.length)) >= 0) out[k] = full[k];
    });
    setState(out, false);
  };

  /* A list's namespace: data-ns on its root, else on its filter bar. */
  function nsOf(root) {
    var bar = root.querySelector('[data-fbar]');
    return root.getAttribute('data-ns') || (bar && bar.getAttribute('data-ns')) || '';
  }

  /* One list's view of the address: its own keys in, its own keys out. */
  function addressView(ns) {
    return {
      get: function () { return scoped(addressState(), ns); },
      set: function (local, replace) { setState(unscoped(addressState(), ns, local), replace); }
    };
  }

  /* The picker: a box that chooses one person, place or record. `options`
   * is function(query) giving [{text, detail, value}]; `opts.choose(id)`
   * runs with the chosen one's id, and `opts.clear()` when she empties the
   * box. */
  function comboPicker(input, options, opts) {
    var search = window.FhaSearch;
    if (!search || !search.combobox) return null;
    var box = search.combobox(input, {
      options: options,
      choose: function (opt) {
        input.value = opt.text;
        opts.choose(opt.value, opt.entry);
      },
      clear: function () {
        input.value = '';
        if (opts.clear) opts.clear();
      }
    });
    input.addEventListener('input', function () {
      if (!input.value.trim() && opts.clear) opts.clear();
    });
    return box;
  }

  /* The picker over the search file's people, places or records. */
  function picker(input, names, list, kind, opts) {
    return comboPicker(input, function (query) { return pickerOptions(names, list, kind, query); }, opts);
  }
  api.picker = picker;

  /* Keys that are not filters: the sort, the page and its size, "Show 50
   * more", and the list's display keys (a Grid / Map switch, the tile
   * size). They are kept by "Clear filters" and never counted as a filter. */
  function chosenKeys(state, display) {
    var KEPT = { sort: true, size: true, page: true, show: true, close: true };
    return Object.keys(state).filter(function (k) {
      return !KEPT[k] && !(display && display.indexOf(k) >= 0) && state[k];
    });
  }

  /* What "Clear filters" leaves: the sort, the page size and the display
   * keys (the page starts again at 1). */
  function keepOnClear(state, display) {
    var out = {};
    Object.keys(state).forEach(function (k) {
      if (k === 'sort' || k === 'size' || (display && display.indexOf(k) >= 0)) out[k] = state[k];
    });
    return out;
  }

  /* The page of `size` rows that holds row number `index` (from 0). */
  function pageHolding(index, size) {
    return Math.floor(Math.max(0, index) / Math.max(1, size)) + 1;
  }

  function without(state, key) {
    var out = {};
    Object.keys(state).forEach(function (k) { if (k !== key) out[k] = state[k]; });
    return out;
  }

  /* The rows for `state`, and for each faceted key (`cfg.facet`) how many
   * rows each of its values would show with the other choices kept, so a
   * pill's count is what pressing it would show: {list, counts}. */
  function facets(rows, state, cfg) {
    var counts = {};
    var list = null;
    Object.keys(cfg.facet || {}).forEach(function (key) {
      var base = select(rows, without(state, key), cfg);
      var tally = { '': 0 };
      base.forEach(function (row) {
        if (cfg.close && cfg.close.is(row)) return;   // counted apart
        tally[''] += 1;
        // A row may have several values (a photo in two albums): it counts
        // once under each.
        var v = cfg.facet[key](row);
        (Array.isArray(v) ? v : [v]).forEach(function (one) {
          tally[one] = (tally[one] || 0) + 1;
        });
      });
      counts[key] = tally;
      if (list === null) {
        var test = cfg.filters && cfg.filters[key];
        list = state[key] && test ? base.filter(function (row) { return test(row, state[key]); }) : base;
      }
    });
    return { list: list === null ? select(rows, state, cfg) : list, counts: counts };
  }

  /* One list (docs/DESIGN.md, "Shared parts" and "Building a list"): the
   * filters, sort, count and paging over `rows`, kept in step with the
   * address. The controls are the shared parts, found by their data-
   * attributes inside `root`:
   *   [data-filter=key] [data-value]   pills (buttons, aria-pressed) or
   *                                    plain links (aria-current)
   *   [data-pill-more]                 the "More" fold of rare pills
   *   [data-select=key]                a drop-down; key "sort" picks a sort
   *   [data-switch=key] [data-value]   a joined switch; key "size" is the
   *                                    rows on each page
   *   [data-picker=key]                a picker (bindPickers)
   *   [data-index-q]                   the search field
   *   [data-index-count]               the count line
   *   [data-index-clear]               "Clear filters"
   *   [data-fbar-toggle]               "Filters", on a phone
   *   [data-fbar-done]                 "Show 12 records", which closes it
   *   [data-index-pager]               Previous, "Page 2 of 5", Next
   *   [data-index-more]                "Show 60 more" (data-step; with
   *                                    data-more-auto it also loads as the
   *                                    reader scrolls to it)
   * cfg (every field but render optional):
   *   render(row)          the row's element
   *   filters[key](row, v) does the row pass choice v of key
   *   facet[key](row)      the row's value for key (or a list of them),
   *                        so its pills count
   *   query(rows, q, state) the rows the words find, best first
   *   sorts[key](a, b)     a sort; sortDefault the one used with none
   *   group(sort, state, list) function(row) giving its heading ('' for
   *                         none), or null; left out while words are typed
   *                         unless groupWords is true
   *   anchor(row, id)      does the row hold the element #id
   *   close                {is(row), first, noun}: the rows that only come
   *                        close to the words typed. The query puts them
   *                        last; no count holds them, and under other rows
   *                        only the first few show, with a line to show
   *                        the rest (on paper, a line that counts them)
   *   display              keys that change how the list looks, not
   *                        which rows (kept by Clear, never counted)
   *   idle(state, act)     true when the list should not show (People
   *                        before a name is typed); with act, show the rest
   *   after(state, list, counts) runs after each redraw
   *   noun                 ['record', 'records']
   *   emptyText            the sentence when nothing matches
   *   parts                a list that comes in parts (vendor/fha-parts.js:
   *                        FhaParts). filters, sorts, query and render may
   *                        then ask for a part that is not in; the list is
   *                        drawn when it is, and the old rows stay until
   *                        then. ready(state) asks for what the choices
   *                        need, files(rows) names the parts of some rows
   * The root may set data-ns (its address keys' prefix), data-page-size
   * and data-display ("view tiles"); the filter bar's own data-ns,
   * data-page-size and data-display count the same. */
  function lister(root, rows, cfg) {
    var listEl = root.querySelector('[data-index-list]');
    var countEl = root.querySelector('[data-index-count]');
    var moreEl = root.querySelector('[data-index-more]');
    var pagerEl = root.querySelector('[data-index-pager]');
    var clearEl = root.querySelector('[data-index-clear]');
    var nothingShown = false;   // the empty block is showing
    var bar = root.querySelector('[data-fbar]');
    var doneEl = root.querySelector('[data-fbar-done]');
    var qEl = root.querySelector('[data-index-q]');
    var ns = nsOf(root);
    var view = addressView(ns);
    function attr(name) {
      return root.getAttribute(name) || (bar && bar.getAttribute(name)) || '';
    }
    var size0 = parseInt(attr('data-page-size'), 10) || PAGE_SIZE;
    var step = (moreEl && parseInt(moreEl.getAttribute('data-step'), 10)) || size0;
    var display = (cfg.display || []).concat(attr('data-display').split(/\s+/).filter(Boolean));
    if (!cfg.noun) cfg.noun = [attr('data-noun-one') || 'entry', attr('data-noun') || 'entries'];
    var timer = null;
    var printing = false;   // paper holds the whole list, not the page the screen shows
    var at = { page: 1, pages: 1, first: 0, list: [], closeLeft: 0 };
    var emptyEl = root.querySelector('[data-index-empty]');
    var leftOutEl = null;   // paper's line on the close matches it leaves out

    function sizeOf(state) {
      var s = parseInt(state.size, 10);
      return s > 0 ? Math.min(s, 500) : size0;
    }

    function nothingText() {
      return cfg.emptyText || attr('data-empty-text') || 'Nothing here matches these choices.';
    }

    /* The block in the list's place when nothing matches: the page's
     * charm, one plain sentence and "Clear filters". */
    function empty() {
      if (emptyEl || !listEl) return emptyEl;
      emptyEl = el('div', 'list-empty');
      emptyEl.setAttribute('data-index-empty', '');
      var charm = root.querySelector('.page-symbol') || document.querySelector('h1 .page-symbol');
      if (charm) {
        var img = el('img', 'list-empty-charm');
        img.src = charm.getAttribute('src');
        img.alt = '';
        img.setAttribute('aria-hidden', 'true');
        emptyEl.appendChild(img);
      }
      emptyEl.appendChild(el('p', null, nothingText()));
      var again = el('button', 'ctl', 'Clear filters');
      again.type = 'button';
      again.addEventListener('click', clear);
      emptyEl.appendChild(again);
      emptyEl.hidden = true;
      listEl.parentNode.insertBefore(emptyEl, listEl.nextSibling);
      return emptyEl;
    }

    /* Draw the list for the choices in the address: at once, or when the
     * parts it needs are in. Only the newest choice is ever drawn. */
    var job = null;
    var slow = null;
    var stuckEl = null;
    var tried = false;
    function apply() {
      if (!cfg.parts) { draw(); return; }
      if (job) job.stop();
      clearTimeout(slow);
      if (stuckEl) stuckEl.hidden = true;
      job = cfg.parts.work(function () {
        draw();
        clearTimeout(slow);
        listEl.removeAttribute('aria-busy');
        tried = false;
        started();
        cfg.parts.quietly(function () { return cfg.files(at.list.slice(0, at.paper)); });
      }, stuck);
      if (job.waiting) {
        listEl.setAttribute('aria-busy', 'true');
        slow = setTimeout(function () { if (countEl) countEl.textContent = 'Getting the list…'; }, 400);
      }
    }

    /* A part did not arrive (a phone that lost its signal). Never a wrong
     * count: the list says so, with a button that fetches it again. */
    function stuck() {
      clearTimeout(slow);
      listEl.removeAttribute('aria-busy');
      if (countEl) {
        countEl.textContent = cfg.parts.stale ? 'The list has changed since this page was opened.'
          : 'This part of the list did not arrive.';
      }
      if (!stuckEl) {
        stuckEl = el('p', 'list-stuck');
        var again = el('button', 'ctl', 'Load it again');
        again.type = 'button';
        again.addEventListener('click', function () {
          // Asked for twice in vain: the site may have been published again
          // without that part, and the page has to be read afresh. With no
          // signal that would lose the rows still on the screen.
          if (navigator.onLine !== false && (cfg.parts.stale || tried)) { window.location.reload(); return; }
          tried = true;
          apply();
          toTheList();
        });
        stuckEl.appendChild(again);
        listEl.parentNode.insertBefore(stuckEl, listEl);
      }
      stuckEl.hidden = false;
    }

    function draw() {
      var state = view.get();
      if (qEl && document.activeElement !== qEl) qEl.value = state.q || '';
      if (cfg.idle && cfg.idle(state)) {
        cfg.idle(state, true);
        if (emptyEl) emptyEl.hidden = true;
        return;
      }
      if (cfg.ready) cfg.ready(state);
      var done = facets(rows, state, cfg);
      var list = done.list;
      var size = sizeOf(state);
      var first = 0;
      var last;
      // The rows found, then the close matches: under others only the first
      // few of those, until she asks for the rest (`state.close`).
      var own = cfg.close ? list.filter(function (row) { return !cfg.close.is(row); }).length : list.length;
      var whole = own && !state.close && cfg.close ? Math.min(list.length, own + cfg.close.first) : list.length;
      if (printing) {
        last = cfg.printLimit ? Math.min(list.length, cfg.printLimit) : whole;
      } else if (pagerEl) {
        at.pages = Math.max(1, Math.ceil(list.length / size));
        at.page = Math.min(Math.max(1, parseInt(state.page, 10) || 1), at.pages);
        first = (at.page - 1) * size;
        last = Math.min(list.length, first + size);
      } else {
        last = Math.min(own || whole, Math.max(size, parseInt(state.show, 10) || size));
        if (last === own) last = whole;
      }
      at.paper = cfg.printLimit ? Math.min(list.length, cfg.printLimit) : whole;
      if (cfg.parts) cfg.parts.all(cfg.files(list.slice(first, last)));
      at.closeLeft = own && last >= own ? list.length - last : 0;
      at.first = first;
      at.list = list;
      var group = (!state.q || cfg.groupWords) && cfg.group && cfg.group(state.sort || cfg.sortDefault, state, list);
      var groups = group ? groupCounts(list, group) : null;
      // "Show more" (or loading as the reader scrolls) with the same
      // choices only adds the next rows: the rows already drawn stay as
      // they are, so a keyboard reader keeps their place and nothing on
      // the screen moves.
      var same = {};
      Object.keys(state).forEach(function (k) { if (k !== 'show' && k !== 'close') same[k] = state[k]; });
      var sig = hashOf(same) + '|' + list.length;
      var from = first;
      var previous = null;
      if (!pagerEl && at.drawn && at.drawn.sig === sig && last >= at.drawn.last) {
        from = at.drawn.last;
        previous = at.drawn.previous;
      } else {
        while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
      }
      list.slice(from, last).forEach(function (row) {
        if (group) {
          var label = group(row);
          if (label && label !== previous) {
            var head = el('li', 'index-group');
            head.appendChild(el('span', 'index-group-name', label));
            head.appendChild(el('span', 'index-group-count', number(groups[label])));
            listEl.appendChild(head);
            previous = label;
          }
        }
        listEl.appendChild(cfg.render(row));
      });
      at.drawn = { sig: sig, last: last, previous: previous };
      if (leftOutEl) leftOutEl.parentNode.removeChild(leftOutEl);
      leftOutEl = null;
      if (printing && at.closeLeft) {
        leftOutEl = el('p', 'note', number(at.closeLeft) + ' more ' + (at.closeLeft === 1
          ? cfg.close.noun[0] + ' is' : cfg.close.noun[1] + ' are') + ' on the site.');
        listEl.parentNode.insertBefore(leftOutEl, listEl.nextSibling);
      }
      var nothing = !list.length && rows.length > 0;
      if (nothing) empty();
      if (emptyEl) emptyEl.hidden = !nothing;
      listEl.hidden = nothing;
      root.querySelectorAll('.fbar-size').forEach(function (n) { n.hidden = nothing; });
      nothingShown = nothing;
      if (countEl) {
        // The empty block below says "nothing matches" and offers the one
        // "Clear filters"; the bar's count line says nothing then.
        countEl.textContent = nothing ? ''
          : pagerEl ? rangeText(first + 1, last, list.length, rows.length, cfg.noun)
          : own || !list.length ? countText(Math.min(last, own), own, cfg.noun, !qEl) : nothingText();
      }
      if (moreEl) {
        moreEl.hidden = !!pagerEl || list.length <= last;
        if (at.closeLeft) {
          moreEl.textContent = 'Show the other ' + (at.closeLeft === 1 ? cfg.close.noun[0]
            : number(at.closeLeft) + ' ' + cfg.close.noun[1]);
        } else if (moreEl.hasAttribute('data-step')) {
          moreEl.textContent = 'Show ' + number(Math.min(step, (own || list.length) - last)) + ' more';
        }
      }
      if (pagerEl) {
        pagerEl.hidden = at.pages <= 1;
        var where = pagerEl.querySelector('[data-page-at]');
        if (where) where.textContent = 'Page ' + number(at.page) + ' of ' + number(at.pages);
        pagerEl.querySelectorAll('[data-page-step]').forEach(function (b) {
          var by = parseInt(b.getAttribute('data-page-step'), 10);
          b.disabled = by < 0 ? at.page <= 1 : at.page >= at.pages;
        });
      }
      root.querySelectorAll('[data-filter]').forEach(function (box) {
        var key = box.getAttribute('data-filter');
        var tally = done.counts[key];
        var folded = '';
        box.querySelectorAll('[data-value]').forEach(function (a) {
          var v = a.getAttribute('data-value');
          var on = (state[key] || '') === v;
          if (a.tagName === 'BUTTON') a.setAttribute('aria-pressed', on ? 'true' : 'false');
          else if (on) a.setAttribute('aria-current', 'true');
          else a.removeAttribute('aria-current');
          if (tally) {
            var n = a.querySelector('[data-count]');
            if (n) n.textContent = number(tally[v] || 0);
            a.classList.toggle('is-empty', !tally[v] && !on);
          }
          if (on && v && a.closest && a.closest('[data-pill-more]')) folded = a.getAttribute('data-label') || v;
        });
        var more = box.querySelector('[data-pill-more]');
        if (more) {
          more.classList.toggle('is-on', !!folded);
          var word = more.querySelector('[data-more-label]');
          if (word) word.textContent = folded || 'More';
        }
      });
      root.querySelectorAll('[data-sort]').forEach(function (a) {
        var on = (state.sort || cfg.sortDefault || '') === a.getAttribute('data-sort');
        if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
      });
      root.querySelectorAll('[data-select]').forEach(function (s) {
        var key = s.getAttribute('data-select');
        var v = state[key] || (key === 'sort' ? cfg.sortDefault || '' : '');
        s.value = v;
        if (s.value !== v) s.value = '';    // a value no option has: show "Any"
      });
      root.querySelectorAll('[data-switch]').forEach(function (g) {
        var key = g.getAttribute('data-switch');
        var v = state[key] || g.getAttribute('data-default') || (key === 'size' ? String(size0) : '');
        g.querySelectorAll('[data-value]').forEach(function (b) {
          b.setAttribute('aria-pressed', b.getAttribute('data-value') === v ? 'true' : 'false');
        });
      });
      // A display key's value on the root ("data-view-tile=s"), for the
      // style sheet: the tile size, Grid or Map.
      display.forEach(function (k) {
        var g = root.querySelector('[data-switch="' + k + '"]');
        var v = state[k] || (g && g.getAttribute('data-default')) || '';
        if (v) root.setAttribute('data-view-' + k, v); else root.removeAttribute('data-view-' + k);
      });
      var set = chosenKeys(state, display).length;
      if (clearEl) clearEl.hidden = !set || nothingShown;
      root.querySelectorAll('[data-fbar-set]').forEach(function (n) {
        n.textContent = set ? ' (' + set + ')' : '';
      });
      if (doneEl) {
        var showing = own || list.length;
        var named = own || !showing ? cfg.noun : cfg.close.noun;
        doneEl.textContent = 'Show ' + number(showing) + ' ' + named[showing === 1 ? 0 : 1];
      }
      if (cfg.after) cfg.after(state, list, done.counts);
    }

    // Back to the first rows of the list.
    function fromTheTop(next) {
      delete next.page;
      delete next.show;
      delete next.close;
    }

    /* A new choice: a new history entry (so Back undoes it), back to the
     * first page. */
    function choose(change) {
      var next = view.get();
      change(next);
      fromTheTop(next);
      view.set(next);
    }

    function clear() {
      view.set(keepOnClear(view.get(), display));
    }

    /* An anchor after # names an element the list may hold on another page
     * (a footnote's "#rec-27"): find the page that holds it, show that
     * page, then scroll to it. Anything else on the page is left to the
     * browser. */
    function reveal(id) {
      if (!id || cfg.parts || document.getElementById(id)) return false;
      var holds = cfg.anchor || function (row) { return row && row.id === id; };
      var state = view.get();
      var list = facets(rows, state, cfg).list;
      var index = -1;
      list.some(function (row, i) { if (holds(row, id)) { index = i; return true; } return false; });
      if (index < 0) {
        // Not under the choices made: look in the whole list.
        var all = keepOnClear(state, display);
        var full = facets(rows, all, cfg).list;
        full.some(function (row, i) { if (holds(row, id)) { index = i; return true; } return false; });
        if (index < 0) return false;
        state = all;
      }
      var size = sizeOf(state);
      if (pagerEl) {
        var page = pageHolding(index, size);
        if (page > 1) state.page = String(page); else delete state.page;
      } else if (index >= size) {
        state.show = String(pageHolding(index, step) * step);
      }
      view.set(state, true);
      apply();
      var target = document.getElementById(id);
      if (target) {
        if (target.scrollIntoView) target.scrollIntoView({ block: 'center' });
        target.classList.add('is-found');
      }
      // The address now names the page, not the row, so say which row it
      // was: a script that shows more about the row (a person page's "What
      // this record says") listens for this, or reads the mark if it came
      // late.
      root.setAttribute('data-revealed', id);
      if (root.dispatchEvent && typeof Event === 'function') {
        root.dispatchEvent(new Event('fha-list-revealed', { bubbles: true }));
      }
      return true;
    }

    function closeSheet(focusList) {
      if (!bar || !bar.classList.contains('is-open')) return;
      bar.classList.remove('is-open');
      var toggle = bar.querySelector('[data-fbar-toggle]');
      if (toggle) toggle.setAttribute('aria-expanded', 'false');
      if (focusList) toTheList();
      else if (toggle) toggle.focus();
    }

    /* Focus the count line and bring the list's top into view, below the
     * bar that stays at the top. */
    function toTheList() {
      if (countEl) {
        if (!countEl.hasAttribute('tabindex')) countEl.setAttribute('tabindex', '-1');
        try { countEl.focus({ preventScroll: true }); } catch (e) { countEl.focus(); }
      }
      if (listEl.hidden) return;   // nothing drawn to scroll to (the Places tree is in its place)
      var top = listEl.getBoundingClientRect().top - (bar ? bar.offsetHeight : 0) - 8;
      if (window.scrollBy && (top < 0 || top > window.innerHeight * 0.6)) window.scrollBy(0, top);
    }

    root.querySelectorAll('[data-filter]').forEach(function (box) {
      var key = box.getAttribute('data-filter');
      box.querySelectorAll('[data-value]').forEach(function (a) {
        a.addEventListener('click', function (ev) {
          ev.preventDefault();
          var more = a.closest && a.closest('[data-pill-more]');
          if (more) more.open = false;
          choose(function (next) { next[key] = a.getAttribute('data-value'); });
        });
      });
    });
    root.querySelectorAll('[data-sort]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        ev.preventDefault();
        choose(function (next) {
          next.sort = a.getAttribute('data-sort') === cfg.sortDefault ? '' : a.getAttribute('data-sort');
        });
      });
    });
    root.querySelectorAll('[data-select]').forEach(function (s) {
      var key = s.getAttribute('data-select');
      s.addEventListener('change', function () {
        choose(function (next) { next[key] = key === 'sort' && s.value === cfg.sortDefault ? '' : s.value; });
      });
    });
    root.querySelectorAll('[data-switch]').forEach(function (g) {
      var key = g.getAttribute('data-switch');
      g.querySelectorAll('[data-value]').forEach(function (b) {
        b.addEventListener('click', function () {
          var v = b.getAttribute('data-value');
          var dflt = g.getAttribute('data-default') || (key === 'size' ? String(size0) : '');
          var next = view.get();
          next[key] = v === dflt ? '' : v;
          if (key === 'size') {
            // Keep her place: the page that holds the first row she saw.
            var page = pageHolding(at.first, sizeOf(next));
            if (page > 1) next.page = String(page); else delete next.page;
            delete next.show;
          } else if (display.indexOf(key) < 0) {
            fromTheTop(next);
          }
          view.set(next);
        });
      });
    });
    // "More" closes when she clicks elsewhere or presses Escape.
    root.querySelectorAll('[data-pill-more]').forEach(function (more) {
      document.addEventListener('click', function (ev) {
        if (more.open && !more.contains(ev.target)) more.open = false;
      });
      more.addEventListener('keydown', function (ev) {
        if (ev.key === 'Escape' && more.open) {
          ev.stopPropagation();
          more.open = false;
          var summary = more.querySelector('summary');
          if (summary) summary.focus();
        }
      });
    });
    if (clearEl) clearEl.addEventListener('click', clear);
    if (bar) {
      var toggle = bar.querySelector('[data-fbar-toggle]');
      if (toggle) {
        toggle.addEventListener('click', function () {
          var open = !bar.classList.contains('is-open');
          bar.classList.toggle('is-open', open);
          toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        });
      }
      bar.addEventListener('keydown', function (ev) {
        if (ev.key === 'Escape') closeSheet(false);
      });
    }
    if (doneEl) doneEl.addEventListener('click', function () { closeSheet(true); });
    if (pagerEl) {
      pagerEl.querySelectorAll('[data-page-step]').forEach(function (b) {
        b.addEventListener('click', function () {
          var next = view.get();
          var page = at.page + parseInt(b.getAttribute('data-page-step'), 10);
          if (page < 1 || page > at.pages) return;
          if (page === 1) delete next.page; else next.page = String(page);
          view.set(next);
          toTheList();
        });
      });
    }
    if (qEl) {
      // The shorter placeholder ("Search records") wherever the long one
      // would be cut off: on a phone, or a field squeezed beside pickers.
      var short = qEl.getAttribute('data-short-placeholder');
      var long = qEl.getAttribute('placeholder');
      var pen = short && document.createElement('canvas').getContext &&
                document.createElement('canvas').getContext('2d');
      if (pen) {
        var fit = function () {
          if (!qEl.clientWidth) return;
          pen.font = window.getComputedStyle(qEl).font;
          qEl.setAttribute('placeholder', pen.measureText(long).width <= qEl.clientWidth - 4 ? long : short);
        };
        var resized = null;
        window.addEventListener('resize', function () {
          clearTimeout(resized);
          resized = setTimeout(fit, 100);
        });
        setTimeout(fit, 0);
        // The page's own font changes the words' width when it arrives:
        // measure again then, so a long placeholder is never left cut off.
        if (document.fonts && document.fonts.ready && document.fonts.ready.then) {
          document.fonts.ready.then(fit);
        }
      }
      qEl.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(function () {
          var next = view.get();
          next.q = qEl.value.trim();
          fromTheTop(next);
          view.set(next, true);
          apply();
        }, 120);
      });
      if (qEl.form) qEl.form.addEventListener('submit', function (ev) { ev.preventDefault(); });
    }
    if (moreEl) {
      var grow = function () {
        var next = view.get();
        var size = sizeOf(next);
        if (at.closeLeft) next.close = 'all';
        else next.show = String(Math.max(size, parseInt(next.show, 10) || size) + step);
        view.set(next, true);
        apply();
      };
      moreEl.addEventListener('click', function (ev) {
        ev.preventDefault();
        grow();
      });
      if (moreEl.hasAttribute('data-more-auto') && typeof IntersectionObserver === 'function') {
        new IntersectionObserver(function (seen) {
          if (seen.some(function (e) { return e.isIntersecting; }) && !moreEl.hidden) grow();
        }, { rootMargin: '400px 0px' }).observe(moreEl);
      }
    }
    if (!rows.length) return { apply: function () {}, view: view };   // the page says why it is empty
    window.addEventListener('hashchange', function () {
      var id = addressAnchor();
      if (id) { reveal(id); return; }
      apply();
    });
    // Paper gets every row the list holds, not the 50 the screen shows, so a
    // printed period or family never stops short without saying so. A list
    // of pictures says cfg.printAll false (a gallery): pictures not yet
    // fetched would print as empty boxes, so paper shows the tiles drawn.
    if (cfg.printAll !== false) {
      var shortEl = null;
      window.addEventListener('beforeprint', function () {
        printing = true;
        // Paper cannot wait for a part: it is read at once where the browser
        // can, else the paper holds the rows on the screen and says so. (The
        // bar with the count is not printed.)
        if (!cfg.parts) { apply(); return; }
        if (cfg.parts.now(draw) || shortEl) return;
        shortEl = document.createElement('p');
        shortEl.className = 'print-short';
        shortEl.textContent = (countEl ? countEl.textContent.replace(/\.?$/, '. ') : '') +
          'Only the rows that were on the screen are printed here, because the rest of the list had not been ' +
          'read yet. For the whole list, wait a minute and print again.';
        listEl.parentNode.insertBefore(shortEl, listEl);
      });
      window.addEventListener('afterprint', function () {
        printing = false;
        if (shortEl) { shortEl.remove(); shortEl = null; }
        apply();
      });
    }
    root.querySelectorAll('[data-index-tools]').forEach(function (t) {
      t.hidden = false;
      t.removeAttribute('inert');
      // The controls held back until now (a bar drawn with `wake`).
      t.querySelectorAll('[inert]').forEach(function (n) { n.removeAttribute('inert'); });
    });
    // A box that already holds what the reader typed while the scripts were
    // on their way: search it once, and keep it.
    if (qEl && qEl.value.trim() && !view.get().q) {
      var typed = view.get();
      typed.q = qEl.value.trim();
      view.set(typed, true);
    }
    apply();
    var start = addressAnchor();
    if (start) reveal(start);
    if (!cfg.parts) started();
    // The first view is on the screen, after the address's page, filter and
    // footnote have all had their say: a script that waits to act on the rows
    // shown (a person page's "What this record says") listens for this, or
    // reads the mark if it came late.
    function started() {
      if (root.hasAttribute && root.hasAttribute('data-drawn')) return;
      root.setAttribute('data-drawn', '');
      if (root.dispatchEvent && typeof Event === 'function') {
        root.dispatchEvent(new Event('fha-list-drawn', { bubbles: true }));
      }
    }
    return { apply: apply, view: view, reveal: reveal };
  }
  api.lister = lister;

  /* The pickers of a filter bar ([data-picker=key]): choosing one sets that
   * key in the list's address, emptying the box clears it. The choices are
   * the page's own when it gives them (a <script type="application/json"
   * data-picker-options="key"> of [{value, text, detail}] inside `root`,
   * matched by `localOptions`), else the search file's people (or places,
   * for key "place"), else `parts` (FhaParts and the Records page's
   * `nameOf`), on a site whose lists are in parts. With none of them the
   * picker hides. */
  function bindPickers(root, names, ns, parts) {
    var view = addressView(ns === undefined ? nsOf(root) : ns);
    root.querySelectorAll('[data-picker]').forEach(function (input) {
      var key = input.getAttribute('data-picker');
      var wrap = input.closest('[data-picker-wrap]');
      var given = root.querySelector('script[data-picker-options="' + key + '"]');
      var local = null;
      if (given) {
        try { local = JSON.parse(given.textContent || '[]'); } catch (e) { local = null; }
      }
      var kind = key === 'place' ? 'places' : 'people';
      var list = local || (names && names[kind]);
      if (!list && !parts) { if (wrap) wrap.hidden = true; return; }
      function nameOf(id) {
        if (local) {
          var o = local.filter(function (x) { return x.value === id; })[0];
          return o ? o.text : '';
        }
        var entry = list.filter(function (e) { return idOf(e.href) === id; })[0];
        return entry ? entry.name : '';
      }
      function show() {
        if (document.activeElement === input) return;
        var id = view.get()[key];
        if (list || !id) { input.value = id ? nameOf(id) : ''; return; }
        parts.api.work(function () {
          var name = parts.nameOf(id);
          if (view.get()[key] === id && document.activeElement !== input) input.value = name;
        });
      }
      show();
      var options = local ? function (query) { return localOptions(local, query); }
                  : list ? function (query) { return pickerOptions(names, list, kind, query); }
                  : function (query, again) {
                    return parts.api.ask(function () {
                      return asOptions(parts.api.choices(kind, query, PICKER_LIMIT), kind);
                    }, again);
                  };
      comboPicker(input, options, {
        choose: function (id) {
          var next = view.get();
          next[key] = id;
          delete next.show;
          delete next.page;
          view.set(next);
        },
        clear: function () {
          var next = view.get();
          if (!next[key]) return;
          delete next[key];
          delete next.show;
          delete next.page;
          view.set(next);
        }
      });
      window.addEventListener('hashchange', show);
    });
  }
  api.bindPickers = bindPickers;

  function picture(cls, src, w, h) {
    var img = el('img', cls);
    img.src = src;
    img.alt = '';
    img.width = w;
    img.height = h;
    img.loading = 'lazy';
    return img;
  }

  /* A record row (`record_row` in _parts.html, the same markup): `r` has
   * href, title, note, date, kind, held, people, facts, differ, thumb, tag, and on
   * a person's page num, id and age. */
  function recordRow(r) {
    var li = el('li', 'rrow' + (r.thumb || r.tag ? '' : ' no-pic'));
    if (r.id) li.id = r.id;
    if (r.thumb || r.tag) {
      var pic = el('span', 'rrow-pic' + (r.thumb ? '' : ' is-tag'));
      pic.setAttribute('aria-hidden', 'true');
      if (r.thumb) {
        pic.appendChild(picture('rrow-thumb', r.thumb, 48, 48));
        if (r.tag) pic.appendChild(picture('rrow-badge', r.tag, 17, 22));
      } else {
        pic.appendChild(picture('rrow-tag', r.tag, 34, 44));
      }
      li.appendChild(pic);
    }
    var date = el('span', 'rrow-date');
    if (r.num) date.appendChild(el('span', 'rrow-num', String(r.num)));
    date.appendChild(el('b', null, r.date || ''));
    if (r.age) date.appendChild(el('small', null, r.age));
    li.appendChild(date);
    var main = el('span', 'rrow-main');
    var a = el('a', null, r.title);
    a.href = r.href;
    main.appendChild(a);
    var line = [r.kind, r.held, r.people].filter(Boolean).join(' · ');
    if (line) main.appendChild(el('small', 'rrow-line', line));
    if (r.note) main.appendChild(el('small', 'rrow-note', r.note));
    li.appendChild(main);
    if (!r.facts && !r.differ) return li;   // no empty column
    var n = el('span', 'rrow-n', r.facts ? r.facts + (r.facts === 1 ? ' fact' : ' facts') : '');
    if (r.differ) {
      var mark = el('span', 'rrow-differ', '⚠ ' + r.differ);
      mark.title = r.differ + (r.differ === 1 ? ' fact here differs' : ' facts here differ') +
        " from what a person’s page says";
      mark.appendChild(el('span', 'visually-hidden', (r.differ === 1 ? ' differs' : ' differ') +
        " from a person’s page"));
      if (r.facts) n.appendChild(document.createTextNode(' '));
      n.appendChild(mark);
    }
    li.appendChild(n);
    return li;
  }
  api.recordRow = recordRow;

  /* The small drawn person (`icon('person')` in _parts.html), for a row
   * with no picture. */
  function personIcon() {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    var attrs = {'class': 'icon icon-person', viewBox: '0 0 20 20', width: '18', height: '18',
      'aria-hidden': 'true', focusable: 'false', fill: 'none', stroke: 'currentColor',
      'stroke-width': '1.5', 'stroke-linecap': 'round', 'stroke-linejoin': 'round'};
    Object.keys(attrs).forEach(function (k) { svg.setAttribute(k, attrs[k]); });
    var path = document.createElementNS(ns, 'path');
    path.setAttribute('d', 'M12.5 6.5A2.5 2.5 0 1 1 7.5 6.5A2.5 2.5 0 1 1 12.5 6.5ZM4.5 17C4.5 13.6 7 11.5 10 11.5S15.5 13.6 15.5 17');
    svg.appendChild(path);
    return svg;
  }

  /* A person row (`person_row` in _parts.html): `p` has href, name, years,
   * line, face and drawn, or for a place, an event or the like `pic` (a photo
   * of its own) or `charm` (a drawn charm's address). With no href the name is plain
   * words (someone the tree has no page for); with no face the drawn person
   * stands in. */
  function personRow(p) {
    var li = el('li', 'prow');
    var face = el('span', 'prow-face' + (p.pic ? ' is-pic' : p.charm ? ' is-charm' : p.drawn ? ' is-drawn' : ''));
    face.setAttribute('aria-hidden', 'true');
    if (p.pic || p.charm || p.face) {
      var img = picture(null, p.pic || p.charm || p.face, 40, 40);
      if (p.focus && !p.pic && !p.charm) img.style.objectPosition = p.focus;
      face.appendChild(img);
    }
    else face.appendChild(personIcon());
    li.appendChild(face);
    var main = el('span', 'prow-main');
    if (p.href) {
      var a = el('a', null, p.name);
      a.href = p.href;
      main.appendChild(a);
    } else {
      main.appendChild(el('span', 'prow-name', p.name));
    }
    if (p.line) main.appendChild(el('small', null, p.line));
    li.appendChild(main);
    li.appendChild(el('span', 'prow-years', p.years || ''));
    return li;
  }
  api.personRow = personRow;

  /* One record of data/sources-data.js as a record row on the Sources
   * page: the people it names from the name list, its tag from the file's
   * own list of tags. */
  function sourceRowData(row, names, tags) {
    return {
      href: row.href, title: row.title, date: row.dt || row.year || '',
      kind: row.k || row.type || '', held: row.r || '', people: peopleWords(row, names),
      facts: row.n || 0, differ: row.x || 0, thumb: row.th || '', note: row.nt || '',
      tag: tags && row.g !== undefined ? tags[row.g] || '' : ''
    };
  }
  /* The Records page of a site whose list is in parts: the same page, its
   * rows fetched as they are shown (vendor/fha-parts.js, api.records). */
  function sourcesInParts(root) {
    var parts = window.FhaParts;
    var list = parts.records();
    var cfg = list.cfg;
    cfg.parts = parts;
    cfg.ready = list.ready;
    cfg.files = list.files;
    cfg.render = function (row) { return recordRow(list.row(row)); };
    var view = lister(root, list.rows, cfg);
    bindPickers(root, null, undefined, window.FHA_FIND ? { api: parts, nameOf: list.nameOf } : null);
    return view;
  }

  function sourcesPage(root) {
    if (window.FhaParts && window.FhaParts.got['records/index']) return sourcesInParts(root);
    var names = window.FHA_SEARCH || null;
    var records = window.FHA_SOURCES;
    if (!records) return;
    var cfg = sourceConfig(names);
    cfg.render = function (row) { return recordRow(sourceRowData(row, names, records.tags)); };
    var view = lister(root, records.sources, cfg);
    bindPickers(root, names);
    return view;
  }

  /* An entry of data/search-data.js as the dict a person row draws: the
   * name as the family knew her ("Edith Louise (Hartley) Bradford"), how
   * she is related (or the married name a search found her by), her years as
   * exact as known (`yx`, else `years` in the row's words) and her small
   * round face: the portrait `f`, else one of the drawn pictures `faces[x]`.
   * `prefix` is the way from the page to the site's root ('' on a page at
   * the root); an address that is already absolute is left as it is. */
  function listYears(years) {
    var y = String(years || '');
    if (/^b\. /.test(y)) return 'born ' + y.slice(3);
    if (/^d\. /.test(y)) return 'died ' + y.slice(3);
    return y.replace('-', ' to ');
  }
  function fromRoot(path, prefix) {
    if (!path) return '';
    return /^(\/|[a-z][a-z0-9+.-]*:)/i.test(path) ? path : (prefix ? prefix + '/' : '') + path;
  }
  function entryPerson(e, names, prefix) {
    var drawn = e.f === undefined;
    var face = drawn ? ((names && names.faces && e.x !== undefined && names.faces[e.x]) || '')
      : (e.f === 1 ? 'media/faces-row/' + idOf(e.href) + '.jpg' : e.f);
    return { href: fromRoot(e.href, prefix), name: e.full || e.name,
             years: e.yx !== undefined ? e.yx : listYears(e.years),
             line: e.married || e.line || '', face: fromRoot(face, prefix), drawn: drawn,
             focus: e.fp || '' };
  }
  api.entryPerson = entryPerson;
  api.listYears = listYears;

  /* The people of one family name (or of none: the entries with no `s`),
   * in birth order, as the page builds them. */
  function peopleOf(names, slug) {
    var out = names.people.filter(function (e) { return (e.s || '_none') === slug; });
    out.sort(function (a, b) {
      return bornOf(a) - bornOf(b) || compare(a.name, b.name) || (a.href < b.href ? -1 : 1);
    });
    return out;
  }
  api.peopleOf = peopleOf;

  /* The People page: a search box, then each family name as a row that
   * opens in place. The page holds the names, the largest one's first rows
   * and the people with no family name; the rest come from the search file
   * as a row is opened. Which are open is kept in the address
   * ("#open=hartley,cole"; none given means the largest only). */
  function peoplePage(root) {
    var names = window.FHA_SEARCH;
    var browse = root.querySelector('[data-index-browse]');
    var results = root.querySelector('[data-index-results]');
    var sortBox = root.querySelector('[data-people-sort]');
    if (!names) return;
    var cfg = peopleConfig(names);
    cfg.render = function (row) { return personRow(entryPerson(row, names, '')); };
    cfg.sortDefault = 'best';
    var groups = [];
    var largest = '';
    var shownNames = 0;
    var total = names.people.length;
    var view = null;

    function setOpen(g, open) {
      g.li.classList.toggle('is-open', open);
      if (g.toggle) g.toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (g.body) g.body.hidden = !open;
    }

    /* "Show 50 more" under a row's people, when the search file holds more
     * than are drawn. */
    function addRest(g) {
      var list = peopleOf(names, g.slug);
      if (g.rest) { g.rest.remove(); g.rest = null; }
      if (list.length <= g.shown) return;
      g.rest = el('p', 'sgroup-rest');
      var more = el('button', 'ctl', 'Show ' + number(Math.min(PAGE_SIZE, list.length - g.shown)) + ' more');
      more.type = 'button';
      more.addEventListener('click', function () {
        var was = g.shown;
        fill(g, was + PAGE_SIZE);
        var link = g.ul.children[was] && g.ul.children[was].querySelector('a');
        if (link) link.focus({ preventScroll: true });
      });
      g.rest.appendChild(more);
      g.body.appendChild(g.rest);
    }

    /* A row's people from the search file, `n` of them. */
    function fill(g, n) {
      var list = peopleOf(names, g.slug);
      if (!g.body) {
        g.body = el('div', 'sgroup-body');
        g.body.id = 'sg-' + g.slug;
        g.ul = el('ul', 'prows');
        g.body.appendChild(g.ul);
        g.li.appendChild(g.body);
        g.toggle.setAttribute('aria-controls', g.body.id);
      }
      while (g.ul.firstChild) g.ul.removeChild(g.ul.firstChild);
      list.slice(0, n).forEach(function (e) { g.ul.appendChild(personRow(entryPerson(e, names, ''))); });
      g.shown = Math.min(n, list.length);
      addRest(g);
    }

    function openSlugs(state) {
      if (state.open === undefined) return [largest];
      return state.open === 'none' ? [] : state.open.split(',');
    }

    function sync(state) {
      var open = openSlugs(state);
      groups.forEach(function (g) {
        var want = open.indexOf(g.slug) >= 0;
        if (want && !g.body) fill(g, PAGE_SIZE);
        setOpen(g, want);
      });
    }

    function toggled() {
      var state = view.get();
      var open = groups.filter(function (g) { return g.li.classList.contains('is-open'); })
        .map(function (g) { return g.slug; });
      var same = open.length === 1 && open[0] === largest;
      if (same) delete state.open; else state.open = open.length ? open.join(',') : 'none';
      view.set(state, true);
    }

    // The page's plain lines for paper with no script: the script prints
    // the full rows itself (beforeprint, below).
    root.querySelectorAll('.sgroup-paper').forEach(function (ul) { ul.remove(); });
    root.querySelectorAll('.sgroup').forEach(function (li) {
      var g = { li: li, slug: li.getAttribute('data-slug'), body: li.querySelector('.sgroup-body'),
                ul: null, rest: null, shown: 0, toggle: null };
      g.ul = g.body && g.body.querySelector('.prows');
      g.shown = g.ul ? g.ul.children.length : 0;
      if (g.slug !== '_none' && li.classList.contains('is-open')) largest = g.slug;
      var head = li.querySelector('.sgroup-head');
      var nameEl = li.querySelector('.sgroup-name');
      var count = li.querySelector('.sgroup-n');
      var page = nameEl && nameEl.tagName === 'A' ? nameEl.getAttribute('href') : '';
      var toggle = el('button', 'sgroup-toggle');
      toggle.type = 'button';
      toggle.appendChild(el('span', 'sgroup-chev'));
      toggle.lastChild.setAttribute('aria-hidden', 'true');
      toggle.appendChild(el('span', 'sgroup-name', nameEl ? nameEl.textContent : ''));
      if (count) toggle.appendChild(count);
      toggle.setAttribute('aria-expanded', li.classList.contains('is-open') ? 'true' : 'false');
      if (g.body) {
        g.body.id = 'sg-' + g.slug;
        toggle.setAttribute('aria-controls', g.body.id);
      }
      head.textContent = '';
      head.appendChild(toggle);
      if (page) {
        var about = el('a', 'sgroup-page', 'About the name');
        about.href = page;
        about.setAttribute('aria-label', 'The ' + toggle.querySelector('.sgroup-name').textContent + ' page');
        head.appendChild(about);
      }
      g.toggle = toggle;
      // The page's "All 138 on the Hartley page" link gives way to a
      // button, now that the script has the rest of the people.
      var rest = g.body && g.body.querySelector('.sgroup-rest');
      if (rest) rest.remove();
      toggle.addEventListener('click', function () {
        var open = !li.classList.contains('is-open');
        if (open && !g.body) fill(g, PAGE_SIZE);
        setOpen(g, open);
        toggled();
      });
      if (g.body && g.slug !== '_none') addRest(g);
      groups.push(g);
      if (g.slug !== '_none') shownNames += 1;
    });

    cfg.idle = function (state, act) {
      if (!act) return !state.q;
      if (browse) browse.hidden = false;
      if (results) results.hidden = true;
      if (sortBox) sortBox.hidden = true;
      var countEl = root.querySelector('[data-index-count]');
      if (countEl) {
        countEl.textContent = shownNames ? number(total) + (total === 1 ? ' person' : ' people') +
          ' in ' + number(shownNames) + (shownNames === 1 ? ' family name' : ' family names')
          : number(total) + (total === 1 ? ' person' : ' people');
      }
      sync(state);
      return true;
    };
    cfg.after = function () {
      if (browse) browse.hidden = true;
      if (results) results.hidden = false;
      if (sortBox) sortBox.hidden = false;
    };
    cfg.display = ['open'];
    var made = lister(root, names.people, cfg);
    view = made.view;
    // On paper every family name is open and lists all of its people, so
    // the printed People list names everyone the page holds; the screen's
    // choices come back after.
    var kept = null;
    window.addEventListener('beforeprint', function () {
      kept = groups.map(function (g) { return { shown: g.shown, open: g.li.classList.contains('is-open') }; });
      groups.forEach(function (g) {
        fill(g, 1e9);
        setOpen(g, true);
      });
    });
    window.addEventListener('afterprint', function () {
      if (!kept) return;
      groups.forEach(function (g, i) {
        fill(g, kept[i].shown || PAGE_SIZE);
        setOpen(g, kept[i].open);
      });
      kept = null;
    });
    // The A to Z strip's "No family name" lands on a row that opens.
    window.addEventListener('hashchange', function () {
      var m = /^#name-(.+)$/.exec(window.location.hash);
      if (!m) return;
      groups.forEach(function (g) {
        if (g.slug === m[1] || (m[1] === 'none' && g.slug === '_none')) {
          if (!g.li.classList.contains('is-open')) { g.toggle.click(); }
        }
      });
    });
    // The no-script page shows the people of no family name; with script
    // they open like the others, closed to start.
    sync(view.get());
    return made;
  }

  /* People by when they were born: everyone the search file gives a birth
   * year, a period (the bar across the top) at a time, searched and sorted
   * in the browser. The bar's links, which go to a complete list for a
   * reader with no script, become buttons. */
  function timePage(root) {
    var names = window.FHA_SEARCH;
    if (!names) return;
    var years = parseInt(root.getAttribute('data-years'), 10) || 50;
    root.querySelectorAll('.period-bar a[data-value]').forEach(function (a) {
      var b = el('button', a.className);
      b.type = 'button';
      Array.prototype.forEach.call(a.attributes, function (at) {
        if (at.name !== 'href' && at.name !== 'class') b.setAttribute(at.name, at.value);
      });
      while (a.firstChild) b.appendChild(a.firstChild);
      b.setAttribute('aria-pressed', 'false');
      a.parentNode.replaceChild(b, a);
    });
    var rows = names.people.filter(function (e) { return /^\d+$/.test(String(e.born || '')); });
    function start(row) { return String(Math.floor(parseInt(row.born, 10) / years) * years); }
    var view = null;
    var cfg = {
      filters: { when: function (row, v) { return start(row) === v; } },
      facet: { when: start },
      query: function (list, q) {
        var api = searchApi();
        return api ? api.search({ fold: names.fold, people: list }, q).people : [];
      },
      sorts: {
        old: function (a, b) { return bornOf(a) - bornOf(b) || compare(a.name, b.name); },
        'new': function (a, b) { return bornOf(b) - bornOf(a) || compare(a.name, b.name); },
        name: function (a, b) { return compare(a.name, b.name) || bornOf(a) - bornOf(b); }
      },
      sortDefault: 'old',
      group: function (sort) {
        if (view && view.view.get().when) return null;
        if (sort === 'name') return null;
        return function (row) { var s = parseInt(start(row), 10); return s + ' to ' + (s + years - 1); };
      },
      render: function (row) { return personRow(entryPerson(row, names, '')); },
      noun: ['person', 'people']
    };
    view = lister(root, rows, cfg);
    return view;
  }

  /* A list already on the page (events, a surname's people, a person's
   * records): every row is in the HTML, and the shared parts around it work
   * on the rows' own attributes (docs/DESIGN.md, "Building a list"):
   *   pills [data-filter=key], drop-downs [data-select=key]
   *                       keep rows whose data-f-key is the value chosen
   *   pickers [data-picker=key]
   *                       keep rows whose data-f-key holds the chosen id
   *                       among its words ("p-0001 p-0002")
   *   the sort drop-down  each <option value=key> sorts by the rows'
   *                       data-s-{data-by or key} number, highest first
   *                       with data-desc="true"; sort links [data-sort] too
   *   the search field    every word typed in the row's data-text, else
   *                       its text
   * The first sort option is the order with none chosen, unless the root
   * says data-sort-default.
   * A root with data-grouped keeps its rows under group headings (the
   * Photos page's "Albums"): each row's data-group is its heading and
   * data-group-order the heading's place in the list. The first sort keeps
   * the headings, sorting inside each group; any other sort ("Most
   * people") ranks every row as one list without headings. The headings
   * the page was built with (li.index-group, for a reader with no script)
   * are dropped and drawn again with the counts of what shows; words typed
   * in the search field list the matches without headings, in the first
   * sort's order over the whole list (A to Z), so they read in an order
   * the reader can see. `after` runs after each redraw (the lister's
   * cfg.after). */
  function domPage(root, after) {
    var listEl = root.querySelector('[data-index-list]');
    if (!listEl) return null;
    // A row's attributes are on its <li>, or on the card link inside it.
    function own(li, name) {
      var v = li.getAttribute(name);
      if (v === null && li.firstElementChild) v = li.firstElementChild.getAttribute(name);
      return v;
    }
    var grouped = root.hasAttribute('data-grouped');
    var rows = Array.prototype.slice.call(listEl.children).filter(function (li) {
      return !li.classList.contains('index-group');
    }).map(function (li, i) {
      return { el: li, order: i, text: plain(own(li, 'data-text') || li.textContent),
               group: grouped ? own(li, 'data-group') || '' : '',
               gorder: grouped ? parseFloat(own(li, 'data-group-order')) || 0 : 0 };
    });
    function word(row, key) { return own(row.el, 'data-f-' + key) || ''; }
    var filters = {};
    var facet = {};
    root.querySelectorAll('[data-filter]').forEach(function (group) {
      var key = group.getAttribute('data-filter');
      filters[key] = function (row, v) { return word(row, key) === v; };
      if (group.querySelector('[data-count]')) facet[key] = function (row) { return word(row, key); };
    });
    root.querySelectorAll('select[data-select]').forEach(function (s) {
      var key = s.getAttribute('data-select');
      if (key === 'sort' || key === 'size') return;
      filters[key] = function (row, v) { return word(row, key) === v; };
    });
    root.querySelectorAll('[data-picker]').forEach(function (input) {
      var key = input.getAttribute('data-picker');
      filters[key] = function (row, v) { return word(row, key).split(/\s+/).indexOf(v) >= 0; };
    });
    var sorts = {};
    var flat = {};
    function bySort(key, field, desc) {
      flat[key] = function (x, y) {
        var a1 = parseFloat(own(x.el, 'data-s-' + field));
        var b1 = parseFloat(own(y.el, 'data-s-' + field));
        if (isNaN(a1)) a1 = desc ? -Infinity : Infinity;
        if (isNaN(b1)) b1 = desc ? -Infinity : Infinity;
        return (desc ? b1 - a1 : a1 - b1) || x.order - y.order;
      };
      sorts[key] = function (x, y) {
        var a1 = parseFloat(own(x.el, 'data-s-' + field));
        var b1 = parseFloat(own(y.el, 'data-s-' + field));
        if (isNaN(a1)) a1 = desc ? -Infinity : Infinity;
        if (isNaN(b1)) b1 = desc ? -Infinity : Infinity;
        // Only the first order keeps the headings; "Most people" ranks
        // every row, so the busiest places come first wherever they are.
        var held = key === sortDefault ? (x.gorder - y.gorder) : 0;
        return held || (desc ? b1 - a1 : a1 - b1) || x.order - y.order;
      };
    }
    var sortDefault = root.getAttribute('data-sort-default') || '';
    root.querySelectorAll('[data-sort]').forEach(function (a) {
      var key = a.getAttribute('data-sort');
      bySort(key, a.getAttribute('data-by') || key.replace(/^-/, ''), a.getAttribute('data-desc') === 'true');
    });
    var sortBox = root.querySelector('select[data-select="sort"]');
    if (sortBox) {
      Array.prototype.forEach.call(sortBox.options, function (o, i) {
        if (!o.value) return;
        bySort(o.value, o.getAttribute('data-by') || o.value, o.getAttribute('data-desc') === 'true');
        if (!sortDefault && i === 0) sortDefault = o.value;
      });
    }
    var view = lister(root, rows, {
      printLimit: parseInt(root.getAttribute('data-print-limit'), 10) || 0,
      filters: filters, facet: facet, sorts: sorts, sortDefault: sortDefault,
      group: grouped ? function (key) {
        return key === sortDefault ? function (row) { return row.group; } : null;
      } : null,
      query: function (list, q) {
        var words = plain(q).split(/\s+/).filter(Boolean);
        var found = list.filter(function (row) {
          return words.every(function (w) { return row.text.indexOf(w) >= 0; });
        });
        // A grouped list drops its headings while searching, so the matches
        // follow the first sort over the whole list, not the hidden groups.
        if (grouped && flat[sortDefault]) found.sort(flat[sortDefault]);
        return found;
      },
      anchor: function (row, id) {
        return row.el.id === id || !!row.el.querySelector('[id="' + id.replace(/["\\]/g, '') + '"]');
      },
      render: function (row) { return row.el; },
      after: after,
      noun: [root.getAttribute('data-noun-one') || 'entry', root.getAttribute('data-noun') || 'entries']
    });
    bindPickers(root, window.FHA_SEARCH || null);
    return view;
  }

  /* The Places page: a tree of countries, states, counties and towns that
   * opens and closes by itself ([data-place-tree]). A search, a kind or any
   * order but the first ("By area") shows the places as one flat list in
   * its place, each row saying where it is; clearing them brings the tree
   * back as she left it. The flat rows are made here from the tree's own:
   * a copy of each place's row, and a row for each level that is a place
   * (its link carries what the row shows). */
  function placesPage(root) {
    var tree = root.querySelector('[data-place-tree]');
    var listEl = root.querySelector('[data-index-list]');
    var pagerEl = root.querySelector('[data-index-pager]');
    var countEl = root.querySelector('[data-index-count]');
    if (!tree || !listEl) return domPage(root);
    function flatRow(from) {
      if (from.tagName !== 'A') {
        var copy = from.cloneNode(true);
        var main = copy.querySelector('.prow-main');
        var small = main.querySelector('small') || main.appendChild(el('small'));
        small.textContent = from.getAttribute('data-line');
        if (!small.textContent) main.removeChild(small);
        return copy;
      }
      var li = personRow({ href: from.getAttribute('href'), name: from.textContent,
                           line: from.getAttribute('data-line'), years: from.getAttribute('data-years'),
                           pic: from.getAttribute('data-pic'), charm: from.getAttribute('data-charm') });
      Array.prototype.forEach.call(from.attributes, function (at) {
        if (/^data-(f-|s-|text$)/.test(at.name)) li.setAttribute(at.name, at.value);
      });
      return li;
    }
    function rank(li) { return parseInt(li.getAttribute('data-s-name'), 10); }
    Array.prototype.map.call(tree.querySelectorAll('[data-place]'), flatRow)
      .sort(function (a, b) { return rank(a) - rank(b); })
      .forEach(function (li) { listEl.appendChild(li); });
    var total = listEl.children.length;
    // Paper shows every level, whatever is open on the screen.
    var closed = null;
    window.addEventListener('beforeprint', function () {
      if (closed) return;
      closed = Array.prototype.filter.call(tree.querySelectorAll('details'), function (d) { return !d.open; });
      closed.forEach(function (d) { d.open = true; });
    });
    window.addEventListener('afterprint', function () {
      (closed || []).forEach(function (d) { d.open = false; });
      closed = null;
    });
    // Which levels are open is kept for this tab, so Back from a place's page
    // (or a reload) finds the tree as she left it. Only the levels' own spot
    // ids are stored. Where the browser gives a page no storage (some do for
    // a file opened from disk, or in a private window) nothing is kept and
    // nothing else changes.
    var openKey = 'fha-places-open:' + window.location.pathname;
    function spotsOf(details) {
      return Array.prototype.filter.call(details.children, function (c) {
        return c.classList.contains('plevel-at');
      }).map(function (c) { return c.id; });
    }
    function keepOpen() {
      if (closed) return;   // printing has opened every level for the paper
      var ids = [];
      tree.querySelectorAll('details[open]').forEach(function (d) { ids = ids.concat(spotsOf(d)); });
      try { window.sessionStorage.setItem(openKey, JSON.stringify(ids)); } catch (e) { /* not kept */ }
    }
    function reopen() {
      var ids;
      try { ids = JSON.parse(window.sessionStorage.getItem(openKey)); } catch (e) { return; }
      if (!Array.isArray(ids)) return;
      tree.querySelectorAll('details').forEach(function (d) {
        if (spotsOf(d).some(function (id) { return ids.indexOf(id) >= 0; })) d.open = true;
      });
    }
    reopen();
    tree.addEventListener('toggle', keepOpen, true);   // "toggle" does not bubble
    window.addEventListener('pagehide', keepOpen);
    var tools = root.querySelector('[data-tree-tools]');
    if (tools) {
      tools.querySelectorAll('[data-tree-all]').forEach(function (b) {
        b.addEventListener('click', function () {
          var open = b.getAttribute('data-tree-all') === 'open';
          tree.querySelectorAll('details').forEach(function (d) { d.open = open; });
          keepOpen();
        });
      });
    }
    var sortBox = root.querySelector('select[data-select="sort"]');
    var areaSort = sortBox && sortBox.querySelector('option[value="area"]');
    // A place's page links a level's own spot in the tree. A browser that
    // does not open the levels around it for the link has them opened here,
    // and the level's name comes to rest just below the bar, which is one
    // row or more by the width of the window. The room is left on the spot
    // itself, so the browser's own scroll to it stops at the same place.
    function toSpot() {
      var id = addressAnchor();
      var at = id && document.getElementById(id);
      if (!at || !tree.contains(at)) return;
      for (var up = at.parentNode; up !== tree; up = up.parentNode) {
        if (up.tagName === 'DETAILS') up.open = true;
      }
      var bar = root.querySelector('[data-fbar]');
      var over = bar && window.getComputedStyle(bar).position === 'sticky' ? bar.offsetHeight : 0;
      var line = at.parentNode.querySelector('summary');
      at.style.scrollMarginTop = (over + line.offsetHeight + 8) + 'px';
      if (at.scrollIntoView) at.scrollIntoView();
    }
    window.addEventListener('hashchange', toSpot);
    var view = domPage(root, function (state) {
      var narrowed = chosenKeys(state).length > 0;
      var byArea = !narrowed && (!state.sort || state.sort === 'area');
      tree.hidden = !byArea;
      if (tools) tools.hidden = !byArea;
      // Words or a kind always give a flat list, so "By area" cannot be had
      // then: the menu names the order the list is really in.
      if (areaSort) {
        areaSort.disabled = narrowed;
        if (narrowed && (!state.sort || state.sort === 'area')) sortBox.value = 'name';
      }
      if (!byArea) return;
      listEl.hidden = true;
      if (pagerEl) pagerEl.hidden = true;
      root.querySelectorAll('.fbar-size').forEach(function (n) { n.hidden = true; });
      if (countEl) countEl.textContent = number(total) + (total === 1 ? ' place' : ' places');
    });
    toSpot();
    return view;
  }

  /* What runs each list root (`.index-page[data-index=kind]`): a page with
   * a list from its own data file adds its kind here, in a script loaded
   * after this one (FhaIndex.pages.photos = function (root) {...}); any
   * other kind is a list already in the page (domPage). */
  var pages = { sources: sourcesPage, people: peoplePage, time: timePage, places: placesPage };
  api.pages = pages;
  api.domPage = domPage;

  function start() {
    document.querySelectorAll('.index-page[data-index]').forEach(function (root) {
      var own = pages[root.getAttribute('data-index')];
      if (own) own(root); else domPage(root);
    });
  }
  // How this script was loaded decides when the lists start. In the page
  // (plain or deferred), they wait for DOMContentLoaded, when every other
  // script of the page has run (the person page's records script gives each
  // row its search words and its facts button first). Added by the site's
  // lazy loader (not parser-inserted, not deferred), the page is already
  // read, so they start at once, whether or not `load` has come: printing
  // during load starts the loader early.
  var me = document.currentScript;
  var inPage = !!(me && (me.defer || document.readyState === 'loading'));
  if (document.readyState === 'loading' || (inPage && document.readyState === 'interactive')) {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})();
