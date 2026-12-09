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
 *   sources  - sources.html: every record, from data/sources-data.js, in
 *              the filter bar's reference form: kind pills, person and
 *              place pickers, decade and order drop-downs, search, pages.
 *   events   - events.html: every event, filtered by kind and decade.
 *   places   - places.html: places as a tree, with a box that finds one.
 *   surname  - surnames/{name}.html: the people, 50 at a time.
 *
 * The picker (picker()) is the box that chooses one person, place or
 * record: it suggests as she types, with each person's years and one line
 * that tells two people of one name apart. Up, Down, Enter and Escape work,
 * and there is no drop-down of everyone.
 *
 * Nothing is fetched or stored: the lists are the <script> files the page
 * loads (data/search-data.js, data/sources-data.js), written by fha site
 * from what the site already shows. Rows are built with text nodes only,
 * never as HTML. Also loadable from node (module.exports) for the tests. */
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

  /* Letters as the search box compares them: accents off, lower case. A
   * plain substring test for the short lists (events, places), where the
   * spelling rule of the full search would be more than they need. */
  function plain(text) {
    return String(text == null ? '' : text).normalize('NFKD').replace(/\p{M}/gu, '')
      .toLowerCase();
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
      out = cfg.query(out, state.q);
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

  /* "Showing 50 of 9,812 records", or every row when they all fit. */
  function countText(shown, total, noun) {
    var word = total === 1 ? noun[0] : noun[1];
    if (!total) return 'Nothing matches. Try fewer words, or clear a filter.';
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
      query: function (rows, q) {
        var api = searchApi();
        if (!api || !names) return [];
        var found = api.search({ fold: names.fold, people: rows }, q).people;
        if (stateSort === 'born') found.sort(function (a, b) { return bornOf(a) - bornOf(b); });
        return found;
      },
      sorts: {},
      noun: ['person', 'people']
    };
  }
  var stateSort = '';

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

  /* Which places of the tree to show for the words typed. `nodes` are
   * {name, page, parent} in page order (parent another node, or null). A
   * place whose name holds every word is shown with the larger places
   * around it opened, and so is everything under it: searching "Breton"
   * shows Breton County and the towns in it. With no words everything
   * shows. `places` and `total` count only places with a page, never the
   * headings that are only words of a place's name. */
  function placeMatches(nodes, query) {
    var words = plain(query || '').split(/\s+/).filter(Boolean);
    var visible = nodes.map(function () { return !words.length; });
    var open = nodes.map(function () { return false; });
    var index = new Map();
    nodes.forEach(function (n, i) { index.set(n, i); });
    var hit = nodes.map(function (n) {
      var name = plain(n.name);
      return words.length > 0 && words.every(function (w) { return name.indexOf(w) >= 0; });
    });
    nodes.forEach(function (n, i) {
      if (!words.length) return;
      for (var up = n.parent; up; up = up.parent) {
        if (hit[index.get(up)]) { visible[i] = true; break; }
      }
      if (!hit[i]) return;
      visible[i] = true;
      for (var anc = n.parent; anc; anc = anc.parent) {
        var j = index.get(anc);
        visible[j] = true;
        open[j] = true;
      }
      open[i] = true;
    });
    var total = nodes.filter(function (n) { return n.page; }).length;
    var places = nodes.filter(function (n, i) { return n.page && (words.length ? visible[i] : true); }).length;
    return { visible: visible, open: open, places: places, total: total, words: words };
  }

  /* What a picker suggests for `query` among `list` (people, places or
   * records from data/search-data.js and data/sources-data.js): the best
   * matches first, at most eight, each with its years or larger place and
   * one line that tells two of one name apart. */
  function pickerOptions(names, list, kind, query) {
    var api = searchApi();
    if (!api || !names || !api.longEnough(query, names.fold)) return [];
    var data = { fold: names.fold };
    data[kind] = list;
    var found = api.search(data, query)[kind].slice(0, PICKER_LIMIT);
    return found.map(function (entry) {
      return { text: entry.name || entry.title, detail: api.detailOf(entry, kind),
               value: idOf(entry.href), entry: entry };
    });
  }

  var api = { parseHash: parseHash, hashOf: hashOf, select: select, plain: plain,
              countText: countText, rangeText: rangeText, groupCounts: groupCounts,
              sourceConfig: sourceConfig, peopleConfig: peopleConfig,
              pickerOptions: pickerOptions, idOf: idOf, placeMatches: placeMatches,
              peopleWords: peopleWords, heldKey: heldKey, facets: facets,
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

  function currentState() {
    return parseHash(window.location.hash);
  }

  /* Change the address after # to `state`: a new history entry for a
   * filter or a sort (so Back undoes it), the same entry for typing and
   * for "Show 50 more". */
  function setState(state, replace) {
    var text = hashOf(state);
    var target = text ? '#' + text : window.location.pathname + window.location.search;
    if (replace) {
      try { window.history.replaceState(null, '', text ? '#' + text : target); return; } catch (e) { /* fall through */ }
    }
    if (text) window.location.hash = text;
    else {
      try { window.history.pushState(null, '', target); } catch (e) { window.location.hash = ''; }
      window.dispatchEvent(new Event('hashchange'));
    }
  }

  /* The picker: a box that chooses one person, place or record. `list` is
   * the people, places or records to choose from; `opts.choose(id)` runs
   * with the chosen one's id, and `opts.clear()` when she empties the box. */
  function picker(input, names, list, kind, opts) {
    var search = window.FhaSearch;
    if (!search || !search.combobox) return null;
    var box = search.combobox(input, {
      options: function (query) { return pickerOptions(names, list, kind, query); },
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
  api.picker = picker;

  /* One index list: the filters, sort, count and paging over `rows`, kept
   * in step with the address. `cfg.render(row)` builds one row.
   *
   * The controls it runs are the shared parts (_parts.html; docs/DESIGN.md,
   * "Shared parts"), found by their data- attributes inside `root`:
   *   [data-filter=key] [data-value]   pills (buttons, aria-pressed) or
   *                                    plain links (aria-current)
   *   [data-pill-more]                 the "More" fold of rare pills
   *   [data-select=key]                a drop-down; key "sort" picks a sort
   *   [data-switch=key] [data-value]   a joined switch; key "size" is the
   *                                    rows on each page
   *   [data-picker=key]                a person or place picker (bindPickers)
   *   [data-index-q]                   the search field
   *   [data-index-count]               the count line
   *   [data-index-clear]               "Clear filters"
   *   [data-fbar-toggle]               "Filters", on a phone
   *   [data-index-pager]               Previous, "Page 2 of 5", Next; without
   *                                    one the list grows by "Show 50 more"
   *                                    ([data-index-more]) instead
   * Every choice is a key after # in the address; `page` and `size` are the
   * pager's. `cfg.filters[key](row, value)` tests a row; `cfg.facet[key](row)`
   * gives a row's value for a key whose pills count what each would show;
   * `cfg.after(state, list)` runs after each redraw, for a page's own keys
   * (a Grid / Map switch). */
  var KEPT = { sort: true, size: true, page: true, show: true };

  function chosenKeys(state) {
    return Object.keys(state).filter(function (k) { return !KEPT[k] && state[k]; });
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
      var tally = { '': base.length };
      base.forEach(function (row) {
        var v = cfg.facet[key](row);
        tally[v] = (tally[v] || 0) + 1;
      });
      counts[key] = tally;
      if (list === null) {
        var test = cfg.filters && cfg.filters[key];
        list = state[key] && test ? base.filter(function (row) { return test(row, state[key]); }) : base;
      }
    });
    return { list: list === null ? select(rows, state, cfg) : list, counts: counts };
  }

  function lister(root, rows, cfg) {
    var listEl = root.querySelector('[data-index-list]');
    var countEl = root.querySelector('[data-index-count]');
    var moreEl = root.querySelector('[data-index-more]');
    var pagerEl = root.querySelector('[data-index-pager]');
    var clearEl = root.querySelector('[data-index-clear]');
    var bar = root.querySelector('[data-fbar]');
    var qEl = root.querySelector('[data-index-q]');
    var size0 = parseInt(root.getAttribute('data-page-size'), 10) || PAGE_SIZE;
    var timer = null;
    var at = { page: 1, pages: 1 };

    function sizeOf(state) {
      var s = parseInt(state.size, 10);
      return s > 0 ? Math.min(s, 500) : size0;
    }

    function apply() {
      var state = currentState();
      stateSort = state.sort || '';
      // The box shows the words in the address: an A to Z link (no words
      // after #) empties it, as it empties the list.
      if (qEl && document.activeElement !== qEl) qEl.value = state.q || '';
      if (cfg.idle && cfg.idle(state)) {
        cfg.idle(state, true);
        return;
      }
      var done = facets(rows, state, cfg);
      var list = done.list;
      var size = sizeOf(state);
      var first = 0;
      var last;
      if (pagerEl) {
        at.pages = Math.max(1, Math.ceil(list.length / size));
        at.page = Math.min(Math.max(1, parseInt(state.page, 10) || 1), at.pages);
        first = (at.page - 1) * size;
        last = Math.min(list.length, first + size);
      } else {
        last = Math.min(list.length, Math.max(size, parseInt(state.show, 10) || size));
      }
      var group = !state.q && cfg.group && cfg.group(state.sort || cfg.sortDefault);
      var groups = group ? groupCounts(list, group) : null;
      while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
      var previous = null;
      list.slice(first, last).forEach(function (row) {
        if (group) {
          var label = group(row);
          if (label !== previous) {
            var head = el('li', 'index-group');
            head.appendChild(el('span', 'index-group-name', label));
            head.appendChild(el('span', 'index-group-count', number(groups[label])));
            listEl.appendChild(head);
            previous = label;
          }
        }
        listEl.appendChild(cfg.render(row));
      });
      if (countEl) {
        countEl.textContent = pagerEl ? rangeText(first + 1, last, list.length, rows.length, cfg.noun)
                                      : countText(last, list.length, cfg.noun);
      }
      if (moreEl) moreEl.hidden = !!pagerEl || list.length <= last;
      if (pagerEl) {
        pagerEl.hidden = at.pages <= 1;
        var where = pagerEl.querySelector('[data-page-at]');
        if (where) where.textContent = 'Page ' + number(at.page) + ' of ' + number(at.pages);
        pagerEl.querySelectorAll('[data-page-step]').forEach(function (b) {
          var step = parseInt(b.getAttribute('data-page-step'), 10);
          b.disabled = step < 0 ? at.page <= 1 : at.page >= at.pages;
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
      var set = chosenKeys(state).length;
      if (clearEl) clearEl.hidden = !set;
      root.querySelectorAll('[data-fbar-set]').forEach(function (n) {
        n.textContent = set ? ' (' + set + ')' : '';
      });
      if (cfg.after) cfg.after(state, list);
    }

    /* A new choice: a new history entry (so Back undoes it), back to the
     * first page. */
    function choose(change) {
      var next = currentState();
      change(next);
      delete next.page;
      delete next.show;
      setState(next);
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
          choose(function (next) { next[key] = v === dflt ? '' : v; });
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
          more.open = false;
          var summary = more.querySelector('summary');
          if (summary) summary.focus();
        }
      });
    });
    if (clearEl) {
      clearEl.addEventListener('click', function () {
        var now = currentState();
        var next = {};
        ['sort', 'size'].forEach(function (k) { if (now[k]) next[k] = now[k]; });
        setState(next);
      });
    }
    if (bar) {
      var toggle = bar.querySelector('[data-fbar-toggle]');
      if (toggle) {
        toggle.addEventListener('click', function () {
          var open = !bar.classList.contains('is-open');
          bar.classList.toggle('is-open', open);
          toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        });
      }
    }
    if (pagerEl) {
      pagerEl.querySelectorAll('[data-page-step]').forEach(function (b) {
        b.addEventListener('click', function () {
          var next = currentState();
          var page = at.page + parseInt(b.getAttribute('data-page-step'), 10);
          if (page < 1 || page > at.pages) return;
          if (page === 1) delete next.page; else next.page = String(page);
          setState(next);
          // Back to the top of the list, below the bar that stays in view.
          var top = listEl.getBoundingClientRect().top - (bar ? bar.offsetHeight : 0) - 8;
          if (top < 0 && window.scrollBy) window.scrollBy(0, top);
        });
      });
    }
    if (qEl) {
      qEl.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(function () {
          var next = currentState();
          next.q = qEl.value.trim();
          delete next.show;
          delete next.page;
          setState(next, true);
          apply();
        }, 120);
      });
      if (qEl.form) qEl.form.addEventListener('submit', function (ev) { ev.preventDefault(); });
    }
    if (moreEl) {
      moreEl.addEventListener('click', function (ev) {
        ev.preventDefault();
        var next = currentState();
        var size = sizeOf(next);
        next.show = String(Math.max(size, parseInt(next.show, 10) || size) + size);
        setState(next, true);
        apply();
      });
    }
    if (!rows.length) return { apply: function () {} };   // the page says why it is empty
    window.addEventListener('hashchange', apply);
    root.querySelectorAll('[data-index-tools]').forEach(function (t) { t.hidden = false; });
    apply();
    return { apply: apply };
  }
  api.lister = lister;

  /* The person and place pickers of a filter bar ([data-picker=person] or
   * [data-picker=place]): choosing one sets that key in the address,
   * emptying the box clears it. `names` is data/search-data.js; without it
   * the pickers hide. */
  function bindPickers(root, names) {
    root.querySelectorAll('[data-picker]').forEach(function (input) {
      var key = input.getAttribute('data-picker');
      var kind = key === 'place' ? 'places' : 'people';
      var wrap = input.closest('[data-picker-wrap]');
      if (!names || !names[kind]) { if (wrap) wrap.hidden = true; return; }
      var list = names[kind];
      function show() {
        var id = currentState()[key];
        var entry = list.filter(function (e) { return idOf(e.href) === id; })[0];
        if (document.activeElement !== input) input.value = entry ? entry.name : '';
      }
      show();
      picker(input, names, list, kind, {
        choose: function (id) {
          var next = currentState();
          next[key] = id;
          delete next.show;
          delete next.page;
          setState(next);
        },
        clear: function () {
          var next = currentState();
          if (!next[key]) return;
          delete next[key];
          delete next.show;
          delete next.page;
          setState(next);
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
   * href, title, date, kind, held, people, facts, differ, thumb, tag, and on
   * a person's page num, id and age. */
  function recordRow(r) {
    var li = el('li', 'rrow');
    if (r.id) li.id = r.id;
    var pic = el('span', 'rrow-pic' + (r.thumb ? '' : ' is-tag'));
    pic.setAttribute('aria-hidden', 'true');
    if (r.thumb) {
      pic.appendChild(picture('rrow-thumb', r.thumb, 48, 48));
      if (r.tag) pic.appendChild(picture('rrow-badge', r.tag, 17, 22));
    } else if (r.tag) {
      pic.appendChild(picture('rrow-tag', r.tag, 34, 44));
    }
    li.appendChild(pic);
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
    li.appendChild(main);
    var n = el('span', 'rrow-n', r.facts ? r.facts + (r.facts === 1 ? ' fact' : ' facts') : '');
    if (r.differ) {
      var mark = el('span', 'rrow-differ', '⚠ ' + r.differ);
      mark.title = r.differ + (r.differ === 1 ? ' fact here differs' : ' facts here differ') +
        " from what a person's page says";
      mark.appendChild(el('span', 'visually-hidden', (r.differ === 1 ? ' differs' : ' differ') +
        " from a person's page"));
      if (r.facts) n.appendChild(document.createTextNode(' '));
      n.appendChild(mark);
    }
    li.appendChild(n);
    return li;
  }
  api.recordRow = recordRow;

  /* A person row (`person_row` in _parts.html): `p` has href, name, years,
   * line, face and drawn. */
  function personRow(p) {
    var li = el('li', 'prow');
    var face = el('span', 'prow-face' + (p.drawn ? ' is-drawn' : ''));
    face.setAttribute('aria-hidden', 'true');
    if (p.face) face.appendChild(picture(null, p.face, 40, 40));
    li.appendChild(face);
    var main = el('span', 'prow-main');
    var a = el('a', null, p.name);
    a.href = p.href;
    main.appendChild(a);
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
      kind: row.type || '', held: row.r || '', people: peopleWords(row, names),
      facts: row.n || 0, differ: row.x || 0, thumb: row.th || '',
      tag: tags && row.g !== undefined ? tags[row.g] || '' : ''
    };
  }
  api.sourceRowData = sourceRowData;

  function sourcesPage(root) {
    var names = window.FHA_SEARCH || null;
    var records = window.FHA_SOURCES;
    if (!records) return;
    var cfg = sourceConfig(names);
    cfg.render = function (row) { return recordRow(sourceRowData(row, names, records.tags)); };
    var view = lister(root, records.sources, cfg);
    bindPickers(root, names);
    return view;
  }

  /* A row of the People page's results: years, the name as the family knew
   * her ("Edith Louise (Hartley) Bradford"), and how she is related. */
  function peopleIndexRow(row) {
    var li = el('li', 'index-row');
    li.appendChild(el('span', 'index-year', row.years || ''));
    var main = el('span', 'index-main');
    var a = el('a', null, row.full || row.name);
    a.href = row.href;
    main.appendChild(a);
    var line = row.married || row.line;
    if (line) main.appendChild(el('span', 'index-line', line));
    li.appendChild(main);
    return li;
  }

  function peoplePage(root) {
    var names = window.FHA_SEARCH;
    var browse = root.querySelector('[data-index-browse]');
    var results = root.querySelector('[data-index-results]');
    if (!names) return;
    var cfg = peopleConfig(names);
    cfg.render = peopleIndexRow;
    cfg.idle = function (state, act) {
      if (!act) return !state.q;
      if (browse) browse.hidden = false;
      if (results) results.hidden = true;
      return true;
    };
    cfg.after = function () {
      if (browse) browse.hidden = true;
      if (results) results.hidden = false;
    };
    return lister(root, names.people, cfg);
  }

  /* A list already on the page (events, a surname's people): the filters
   * read each row's data-f-* words, the sorts its data-s-* numbers, and the
   * box its text. */
  function domPage(root) {
    var listEl = root.querySelector('[data-index-list]');
    if (!listEl) return null;
    var rows = Array.prototype.slice.call(listEl.children).map(function (li, i) {
      return { el: li, order: i, text: plain(li.getAttribute('data-text') || li.textContent) };
    });
    var filters = {};
    root.querySelectorAll('[data-filter]').forEach(function (group) {
      var key = group.getAttribute('data-filter');
      filters[key] = function (row, v) { return row.el.getAttribute('data-f-' + key) === v; };
    });
    var sorts = {};
    var sortDefault = root.getAttribute('data-sort-default') || '';
    root.querySelectorAll('[data-sort]').forEach(function (a) {
      var key = a.getAttribute('data-sort');
      var desc = a.getAttribute('data-desc') === 'true';
      sorts[key] = function (x, y) {
        var a1 = parseFloat(x.el.getAttribute('data-s-' + key.replace(/^-/, '')));
        var b1 = parseFloat(y.el.getAttribute('data-s-' + key.replace(/^-/, '')));
        if (isNaN(a1)) a1 = desc ? -Infinity : Infinity;
        if (isNaN(b1)) b1 = desc ? -Infinity : Infinity;
        return (desc ? b1 - a1 : a1 - b1) || x.order - y.order;
      };
    });
    return lister(root, rows, {
      filters: filters, sorts: sorts, sortDefault: sortDefault,
      query: function (list, q) {
        var words = plain(q).split(/\s+/).filter(Boolean);
        return list.filter(function (row) {
          return words.every(function (w) { return row.text.indexOf(w) >= 0; });
        });
      },
      render: function (row) { return row.el; },
      noun: [root.getAttribute('data-noun-one') || 'entry', root.getAttribute('data-noun') || 'entries']
    });
  }

  /* The places tree: the box shows the places whose name holds the words,
   * with the larger places around them opened; the sort puts the places
   * with the most people first at every level. */
  function placesPage(root) {
    var tree = root.querySelector('[data-place-tree]');
    var qEl = root.querySelector('[data-index-q]');
    var countEl = root.querySelector('[data-index-count]');
    if (!tree) return;
    var items = Array.prototype.slice.call(tree.querySelectorAll('li[data-name]'));
    var nodes = items.map(function (li) {
      return { el: li, name: li.getAttribute('data-name'), page: li.hasAttribute('data-page') };
    });
    nodes.forEach(function (n) {
      var up = n.el.parentElement && n.el.parentElement.closest('li[data-name]');
      n.parent = up ? nodes[items.indexOf(up)] : null;
    });
    var original = new Map();
    // The tree's own list too, so the sort reorders the countries as well
    // as the places inside them.
    [tree].concat(Array.prototype.slice.call(tree.querySelectorAll('ul'))).forEach(function (ul) {
      original.set(ul, Array.prototype.slice.call(ul.children));
    });

    function apply() {
      var state = currentState();
      var seen = placeMatches(nodes, state.q);
      nodes.forEach(function (n, i) {
        n.el.hidden = !seen.visible[i];
        if (seen.open[i]) {
          var details = n.el.querySelector(':scope > details');
          if (details) details.open = true;
        }
      });
      var words = seen.words;
      var shown = seen.places;
      var total = seen.total;
      original.forEach(function (children, ul) {
        var order = children.slice();
        if (state.sort === 'people') {
          order.sort(function (a, b) {
            return (parseInt(b.getAttribute('data-people'), 10) || 0) -
                   (parseInt(a.getAttribute('data-people'), 10) || 0);
          });
        }
        order.forEach(function (li) { ul.appendChild(li); });
      });
      if (countEl) {
        countEl.textContent = words.length
          ? (shown ? countText(shown, shown, ['place matches', 'places match'])
                   : 'No place matches. Try fewer letters.')
          : countText(total, total, ['place', 'places']);
      }
      if (qEl && document.activeElement !== qEl) qEl.value = state.q || '';
      root.querySelectorAll('[data-sort]').forEach(function (a) {
        var on = (state.sort || 'name') === a.getAttribute('data-sort');
        if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
      });
    }

    root.querySelectorAll('[data-sort]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        ev.preventDefault();
        var next = currentState();
        next.sort = a.getAttribute('data-sort') === 'name' ? '' : a.getAttribute('data-sort');
        setState(next);
      });
    });
    var timer = null;
    if (qEl) {
      qEl.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(function () {
          var next = currentState();
          next.q = qEl.value.trim();
          setState(next, true);
          apply();
        }, 120);
      });
      if (qEl.form) qEl.form.addEventListener('submit', function (ev) { ev.preventDefault(); });
    }
    window.addEventListener('hashchange', apply);
    root.querySelectorAll('[data-index-tools]').forEach(function (t) { t.hidden = false; });
    apply();
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.index-page[data-index]').forEach(function (root) {
      var kind = root.getAttribute('data-index');
      if (kind === 'sources') sourcesPage(root);
      else if (kind === 'people') peoplePage(root);
      else if (kind === 'places') placesPage(root);
      else domPage(root);
    });
  });
})();
