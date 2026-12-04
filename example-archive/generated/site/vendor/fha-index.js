/* fha-index.js: the index pages of the family site, and the boxes that pick
 * a person, a place or a record.
 *
 * An archive can hold 2,000 people and 10,000 records, so no index page
 * lists everything at once. Every index has the same parts in the same
 * order: a title, a line saying what is listed, a search box, filters as
 * plain links, a sort, a count ("Showing 50 of 9,812"), the list, and "Show
 * 50 more". The page is built complete for a reader with no script (its
 * first 50 rows, or its family names); this file adds the box, the filters,
 * the sort and the paging on top. What she has chosen is kept after the #
 * in the address ("sources.html#type=census&decade=1880"), so a filtered
 * list can be bookmarked and the Back button undoes a filter.
 *
 * The pages (each <article class="index-page" data-index="...">):
 *   people   - people.html: nobody is listed until she types a name; the
 *              family names below are plain links with JavaScript off.
 *   sources  - sources.html: every record, from data/sources-data.js,
 *              narrowed by type, decade, person and place.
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

  /* The line under a record's title: its type, where it is held or
   * published, up to three of the people it names, and how many facts its
   * page gives. The same words as `_source_card_line` in site.py. */
  function cardLine(row, names) {
    var parts = [row.type || ''];
    if (row.r) parts.push(row.r);
    var who = (row.p || []).map(function (i) { return names && names.people[i] && names.people[i].name; })
      .filter(Boolean);
    if (who.length) {
      parts.push(who.slice(0, 3).join(', ') + (who.length > 3 ? ' and ' + (who.length - 3) + ' more' : ''));
    }
    if (row.n) parts.push(row.n + (row.n === 1 ? ' fact' : ' facts'));
    return parts.filter(Boolean).join('. ');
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
      query: function (rows, q) {
        var api = searchApi();
        if (!api || !names) return rows;
        return api.search({ fold: names.fold, sources: rows }, q).sources;
      },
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
              countText: countText, groupCounts: groupCounts, sourceConfig: sourceConfig,
              peopleConfig: peopleConfig, pickerOptions: pickerOptions, idOf: idOf,
              placeMatches: placeMatches, cardLine: cardLine, heldKey: heldKey,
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
   * in step with the address. `cfg.render(row)` builds one row. */
  function lister(root, rows, cfg) {
    var listEl = root.querySelector('[data-index-list]');
    var countEl = root.querySelector('[data-index-count]');
    var moreEl = root.querySelector('[data-index-more]');
    var qEl = root.querySelector('[data-index-q]');
    var size = parseInt(root.getAttribute('data-page-size'), 10) || PAGE_SIZE;
    var state = {};
    var timer = null;

    function apply() {
      state = currentState();
      stateSort = state.sort || '';
      // The box shows the words in the address: an A to Z link (no words
      // after #) empties it, as it empties the list.
      if (qEl && document.activeElement !== qEl) qEl.value = state.q || '';
      if (cfg.idle && cfg.idle(state)) {
        cfg.idle(state, true);
        return;
      }
      var list = select(rows, state, cfg);
      var shown = Math.max(size, parseInt(state.show, 10) || size);
      var group = !state.q && cfg.group && cfg.group(state.sort || cfg.sortDefault);
      var counts = group ? groupCounts(list, group) : null;
      while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
      var last = null;
      list.slice(0, shown).forEach(function (row) {
        if (group) {
          var label = group(row);
          if (label !== last) {
            var head = el('li', 'index-group');
            head.appendChild(el('span', 'index-group-name', label));
            head.appendChild(el('span', 'index-group-count', number(counts[label])));
            listEl.appendChild(head);
            last = label;
          }
        }
        listEl.appendChild(cfg.render(row));
      });
      if (countEl) countEl.textContent = countText(Math.min(shown, list.length), list.length, cfg.noun);
      if (moreEl) moreEl.hidden = list.length <= shown;
      if (qEl && document.activeElement !== qEl) qEl.value = state.q || '';
      root.querySelectorAll('[data-filter]').forEach(function (group) {
        var key = group.getAttribute('data-filter');
        group.querySelectorAll('[data-value]').forEach(function (a) {
          var on = (state[key] || '') === a.getAttribute('data-value');
          if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
        });
      });
      root.querySelectorAll('[data-sort]').forEach(function (a) {
        var on = (state.sort || cfg.sortDefault || '') === a.getAttribute('data-sort');
        if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
      });
      if (cfg.after) cfg.after(state, list);
    }

    root.querySelectorAll('[data-filter]').forEach(function (group) {
      var key = group.getAttribute('data-filter');
      group.querySelectorAll('[data-value]').forEach(function (a) {
        a.addEventListener('click', function (ev) {
          ev.preventDefault();
          var next = currentState();
          next[key] = a.getAttribute('data-value');
          delete next.show;
          setState(next);
        });
      });
    });
    root.querySelectorAll('[data-sort]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        ev.preventDefault();
        var next = currentState();
        next.sort = a.getAttribute('data-sort') === cfg.sortDefault ? '' : a.getAttribute('data-sort');
        delete next.show;
        setState(next);
      });
    });
    if (qEl) {
      qEl.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(function () {
          var next = currentState();
          next.q = qEl.value.trim();
          delete next.show;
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

  /* A record's row: year, type, title linked, and the people it names. */
  function sourceRow(row, names) {
    var li = el('li', 'index-row');
    li.appendChild(el('span', 'index-year', row.year || ''));
    var main = el('span', 'index-main');
    var a = el('a', null, row.title);
    a.href = row.href;
    main.appendChild(a);
    var line = cardLine(row, names);
    if (line) main.appendChild(el('span', 'index-line', line));
    li.appendChild(main);
    return li;
  }

  /* A person's row: years, the name as the family knew her ("Edith Louise
   * (Hartley) Haines"), and how she is related. */
  function personRow(row) {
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

  function sourcesPage(root) {
    var names = window.FHA_SEARCH || null;
    var records = window.FHA_SOURCES;
    if (!records) return;
    var cfg = sourceConfig(names);
    cfg.render = function (row) { return sourceRow(row, names); };
    var view = lister(root, records.sources, cfg);
    root.querySelectorAll('[data-picker]').forEach(function (input) {
      var key = input.getAttribute('data-picker');
      var kind = key === 'place' ? 'places' : 'people';
      if (!names) { input.closest('[data-picker-wrap]').hidden = true; return; }
      var list = names[kind];
      var chosen = list.filter(function (e) { return idOf(e.href) === currentState()[key]; })[0];
      if (chosen) input.value = chosen.name;
      picker(input, names, list, kind, {
        choose: function (id) {
          var next = currentState();
          next[key] = id;
          delete next.show;
          setState(next);
        },
        clear: function () {
          var next = currentState();
          if (!next[key]) return;
          delete next[key];
          delete next.show;
          setState(next);
        }
      });
      window.addEventListener('hashchange', function () {
        var id = currentState()[key];
        var entry = list.filter(function (e) { return idOf(e.href) === id; })[0];
        if (document.activeElement !== input) input.value = entry ? entry.name : '';
      });
    });
    return view;
  }

  function peoplePage(root) {
    var names = window.FHA_SEARCH;
    var browse = root.querySelector('[data-index-browse]');
    var results = root.querySelector('[data-index-results]');
    if (!names) return;
    var cfg = peopleConfig(names);
    cfg.render = personRow;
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
