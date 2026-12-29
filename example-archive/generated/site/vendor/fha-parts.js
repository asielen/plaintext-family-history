/* fha-parts.js: the lists of a large family site, fetched a part at a time.
 *
 * On a phone the Records page and the search box of a site with 100,000
 * records answer after about a megabyte. The list files are cut into small
 * parts (tools/site_parts.py says what each holds); this script works out
 * which parts an answer needs, loads those, and gives the same answer the
 * whole list would (tests/test_site_parts.py asks both and compares). A
 * site with a short list has no parts and never loads this file.
 *
 * How a part arrives: as a <script> tag, which works from a USB stick
 * (file://) as on the web. It calls FHA_PART(name, data).
 *
 * How the code asks: everything here is written as if the parts were all in
 * hand. get() and all() throw `Need` for one that is not; work() catches it,
 * loads what was missing and runs the same function again from the start.
 * So a function given to work() must change nothing on the page until it has
 * asked for all it needs.
 *
 * Loaded by search.html, sources.html and related.html of such a site, and
 * by the header's search box the first time it is used. Also loadable from
 * node (module.exports) for the tests. */
(function () {
  'use strict';

  // A page that reads its list from the parts already has this script when the
  // header's search box asks for it. A second copy would take the parts that
  // arrive away from the page's own.
  if (typeof module !== 'object' && window.FhaParts) return;

  var hasPage = typeof window !== 'undefined' && typeof document !== 'undefined';
  var B64 = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_';
  var DIGIT = {};
  B64.split('').forEach(function (c, i) { DIGIT[c] = i; });
  var CODE = 5;            // letters in a part's code
  var MARK = 5;            // letters in a file's mark
  var SLOTS = 4096;        // two letters name an entry within its part
  var OWN_WORDS = ['people', 'places', 'sources', 'events', 'organizations', 'pages'];

  // Loading.

  var got = {};            // name -> data
  var waiting = {};        // name -> functions to call when it is in, or has failed
  var api = { root: '.', got: got, OWN_WORDS: OWN_WORDS };

  function Need(names) { this.names = names; }

  /* The site was published again since this page was opened: what arrives now
   * belongs to another list. Such a file is not used, and the page says so
   * with a button that opens it afresh (`stale`). `wanted` has the mark each
   * file of the Records page has in this list (`stamp` in site_parts.py). */
  var wanted = {};
  api.stale = false;
  function Changed() {}
  api.changed = function () { throw new Changed(); };

  api.register = function (name, data) {
    if (wanted[name] && data.h !== wanted[name]) { api.stale = true; return; }
    got[name] = data;
  };
  if (typeof window !== 'undefined') window.FHA_PART = api.register;

  /* With the build's own mark, so that a copy the browser kept from the last
   * build is never read with this one. */
  function address(name) {
    var list = name.indexOf('records/') === 0 ? got['records/index'] : find();
    return api.root + '/data/' + name + '.js' + (list && list.at ? '?v=' + list.at : '');
  }

  /* Fetch one part; the node tests put their own here. A part that failed is
   * forgotten, so the next thing the reader does asks for it again. */
  api.fetch = function (name, done) {
    var tag = document.createElement('script');
    tag.src = address(name);
    tag.onload = tag.onerror = function () { tag.remove(); done(); };
    document.head.appendChild(tag);
  };

  function fetchAll(names, done) {
    var left = names.length;
    names.forEach(function (name) {
      function one() { left -= 1; if (!left) done(names.every(function (n) { return n in got; })); }
      if (name in got) { one(); return; }
      if (waiting[name]) { waiting[name].push(one); return; }
      waiting[name] = [one];
      api.fetch(name, function () {
        var queue = waiting[name];
        delete waiting[name];
        queue.forEach(function (fn) { fn(); });
      });
    });
  }

  /* Paper cannot wait: the browser takes the page as soon as `beforeprint`
   * ends. On the web a part can still be read at once; from a folder it
   * cannot, and the list has been loading quietly for that (`quietly`). */
  var atOnce = false;
  function fetchNow(name) {
    if (!hasPage || !/^http/.test(window.location.protocol)) return;
    try {
      var ask = new XMLHttpRequest();
      ask.open('GET', address(name), false);
      ask.send();
      if (ask.status === 200) (new Function(ask.responseText))();
    } catch (e) { /* the paper shows what is here */ }
  }

  function all(names) {
    var missing = names.filter(function (n) { return !(n in got); });
    if (missing.length && atOnce) {
      missing.forEach(fetchNow);
      missing = missing.filter(function (n) { return !(n in got); });
    }
    if (missing.length) throw new Need(missing);
    return names.map(function (n) { return got[n]; });
  }
  function get(name) { return all([name])[0]; }
  api.all = all;
  api.get = get;

  /* Run `fn`, loading what it needs, until it gets to its end. `failed` runs
   * when a part does not arrive. Gives {waiting, stop()}. */
  api.work = function (fn, failed) {
    var job = { waiting: false, stop: function () { stopped = true; } };
    var stopped = false;
    (function go() {
      if (stopped) return;
      try {
        fn();
        job.waiting = false;
      } catch (e) {
        if (e instanceof Changed) {
          api.stale = true;
          job.waiting = false;
          if (failed) failed();
          return;
        }
        if (!(e instanceof Need)) throw e;
        job.waiting = true;
        fetchAll(e.names, function (ok) {
          if (stopped) return;
          if (ok) go(); else if (failed) failed();
        });
      }
    })();
    return job;
  };

  /* `fn` with every part read at once; false when it could not finish. */
  api.now = function (fn) {
    atOnce = true;
    try { fn(); return true; } catch (e) {
      if (!(e instanceof Need || e instanceof Changed)) throw e;
      return false;
    } finally { atOnce = false; }
  };

  /* What `fn` gives, or null while its parts are on their way; `again` runs
   * when they are in. For a box that suggests as she types. */
  api.ask = function (fn, again) {
    var out = null;
    var inHand = true;
    api.work(function () { out = fn(); if (!inHand) again(); });
    inHand = false;
    return out;
  };

  /* From a folder or a stick there is nothing to download, and paper can
   * only show what is in: load the rest of a list one part at a time while
   * the reader reads. `list` gives the parts' names; the newest list asked for
   * replaces the one before. */
  var quiet = 0;
  api.quietly = function (list) {
    var mine = ++quiet;
    if (!hasPage || window.location.protocol !== 'file:') return;
    var names = list();
    var i = 0;
    (function next() {
      if (mine !== quiet) return;
      while (i < names.length && names[i] in got) i += 1;
      if (i < names.length) fetchAll([names[i]], function () { i += 1; setTimeout(next, 0); });
    })();
  };

  // Reading what a part holds.

  /* Numbers from site_parts.pack. */
  function unpack(p) {
    var out = new Array(p.s.length / p.w);
    for (var i = 0, at = 0; i < out.length; i++) {
      var n = 0;
      for (var j = 0; j < p.w; j++) n = n * 64 + DIGIT[p.s.charAt(at++)];
      out[i] = n;
    }
    return out;
  }
  api.unpack = unpack;

  function slotAt(s, at) { return DIGIT[s.charAt(at)] * 64 + DIGIT[s.charAt(at + 1)]; }

  function find() { return typeof window !== 'undefined' ? window.FHA_FIND : null; }

  /* A kind's parts: {codes, start (each part's first place in the whole
   * list), at (code -> which part)}. */
  function partsOf(codeText, sizes) {
    var t = { codes: [], start: [0], at: {} };
    unpack(sizes).forEach(function (n, i) {
      var code = codeText.substr(i * CODE, CODE);
      t.codes.push(code);
      t.at[code] = i;
      t.start.push(t.start[i] + n);
    });
    return t;
  }
  var tables = {};
  function table(kind) {
    var k = find().kinds[kind];
    if (!k) return null;
    return tables[kind] || (tables[kind] = partsOf(k.c, k.m));
  }

  /* An entry's key: which part it is in and its slot there, as one number,
   * so keys of different parts are already in the list's order. */
  function eachKey(refs, t, fn, unknown) {
    if (!refs) return;
    refs.split(' ').forEach(function (one) {
      var base = t.at[one.slice(0, CODE)] * SLOTS;
      if (isNaN(base)) { if (unknown) unknown(); return; }     // a part of a newer list
      for (var i = CODE; i < one.length; i += 2) fn(base + slotAt(one, i));
    });
  }

  function partName(kind, key) { return 'find/' + kind + '-' + table(kind).codes[Math.floor(key / SLOTS)]; }

  /* Where a loaded part keeps each slot. */
  function placesIn(part) {
    if (!part.places) {
      part.places = {};
      for (var i = 0; i < part.e.length; i++) part.places[slotAt(part.s, i * 2)] = i;
    }
    return part.places;
  }

  function entryAt(kind, key) {
    var part = get(partName(kind, key));
    return part.e[placesIn(part)[key % SLOTS]];
  }

  /* Best first; equals in the list's own order. Within a part that is not
   * here yet the order is not known, and does not matter: showing one of its
   * entries loads it, and the list is put in order again. */
  function inOrder(kind, hits) {
    var order = {};
    hits.forEach(function (h) {
      var part = got[partName(kind, h.key)];
      order[h.key] = part ? Math.floor(h.key / SLOTS) * SLOTS + (placesIn(part)[h.key % SLOTS] || 0) : h.key;
    });
    return hits.sort(function (a, b) { return (b.score - a.score) || (order[a.key] - order[b.key]); });
  }

  // The site search (vendor/fha-search.js has its rules).

  function searchApi() {
    return typeof window !== 'undefined' && window.FhaSearch ? window.FhaSearch : require('./fha-search.js');
  }

  /* The word files that can hold a word starting with one of `forms`. A
   * word of one letter that is on its way to more ("J Hartley") is any word
   * starting with it. */
  function filesFor(group, forms) {
    var there = (find()[group] || '').split(' ');
    var out = [];
    forms.forEach(function (f) {
      there.forEach(function (start) {
        var fits = f.length > 1 ? start === f.slice(0, 2) : forms.whole ? start === f : start.charAt(0) === f;
        var name = 'find/' + group + '-' + start;
        if (start && fits && out.indexOf(name) < 0) out.push(name);
      });
    });
    return out;
  }

  function groupOf(kind) { return kind === 'sources' ? 'titles' : 'names'; }

  /* Every entry of `kind` that every word finds, as Map(key -> score): the
   * scores search() gives. */
  function scores(kind, words) {
    var S = searchApi();
    var t = table(kind);
    var total = null;
    if (!t) return new Map();
    // Ask for every word's files together, not one word after another.
    var files = words.map(function (forms) { return filesFor(groupOf(kind), forms); });
    all(Array.prototype.concat.apply([], files));
    words.forEach(function (forms, i) {
      var found = new Map();
      function take(list, value) {
        Object.keys(list || {}).forEach(function (token) {
          var v = value(token);
          if (v) eachKey(list[token], t, function (key) { if (!(found.get(key) >= v)) found.set(key, v); });
        });
      }
      all(files[i]).forEach(function (file) {
        take(file[kind], function (token) { return S.wordValue(forms, token); });
        take(file[kind + '~'], function (token) { return S.asideFits(forms, token) ? 1 : 0; });
      });
      if (total) {
        found.forEach(function (v, key) {
          if (total.has(key)) found.set(key, v + total.get(key)); else found.delete(key);
        });
      }
      total = found;
    });
    return total || new Map();
  }

  function wordsOf(query) {
    var S = searchApi();
    return S.longEnough(query) ? S.queryWords(query, find().fold) : [];
  }

  /* The matches of one kind, best first: [{kind, key, score}]. */
  function matches(kind, query) {
    var hits = [];
    var words = wordsOf(query);
    if (words.length) scores(kind, words).forEach(function (v, key) { hits.push({ kind: kind, key: key, score: v }); });
    return inOrder(kind, hits);
  }
  api.matches = matches;

  /* The people or places close to what was typed, nearest first, without
   * those `matches` finds: closeMatches() over the word files. `score` is
   * the distance, below nought so the nearest sorts first. */
  function near(kind, query) {
    var S = searchApi();
    var t = table(kind);
    var words = wordsOf(query);
    if (!t || !words.length || words.some(function (f) { return !f[0]; })) return [];
    var tokens = (get('find/near')[kind] || '').split(' ');
    var far = false;
    var wanted = [];
    var closeTo = words.map(function (forms) {
      var nicks = kind === 'people' ? S.nicknamesOf(forms[0], find().fold) : null;
      var out = {};
      tokens.forEach(function (token) {
        var d = S.distance(forms[0], token, nicks);
        if (d === Infinity) return;
        out[token] = d;
        if (d) far = true;
        wanted.push(token);
      });
      return out;
    });
    if (!far) return [];     // everything is spelled as it was typed
    var files = [];
    wanted.forEach(function (w) {
      var name = 'find/names-' + w.slice(0, 2);
      if (files.indexOf(name) < 0) files.push(name);
    });
    words.forEach(function (forms) {
      filesFor('names', forms).forEach(function (n) { if (files.indexOf(n) < 0) files.push(n); });
    });
    all(files);
    var total = null;
    words.forEach(function (forms, i) {
      var found = new Map();
      Object.keys(closeTo[i]).forEach(function (token) {
        var file = got['find/names-' + token.slice(0, 2)];
        var d = closeTo[i][token];
        eachKey(file && file[kind] && file[kind][token], t, function (key) {
          if (!(found.get(key) <= d)) found.set(key, d);
        });
      });
      filesFor('names', forms).forEach(function (name) {
        var asides = got[name][kind + '~'] || {};
        Object.keys(asides).forEach(function (token) {
          if (S.asideFits(forms, token)) eachKey(asides[token], t, function (key) { if (!found.has(key)) found.set(key, 0); });
        });
      });
      if (total) {
        found.forEach(function (v, key) {
          if (total.has(key)) found.set(key, v + total.get(key)); else found.delete(key);
        });
      }
      total = found;
    });
    var exact = scores(kind, words);
    var hits = [];
    total.forEach(function (d, key) { if (d && !exact.has(key)) hits.push({ kind: kind, key: key, score: -d, close: true }); });
    return inOrder(kind, hits);
  }
  api.near = near;

  /* The entries behind `hits`, as search() and closeMatches() give them
   * (with the married name or the near word that found each). One that a
   * newer list no longer has is left out. */
  function entries(hits, query) {
    var S = searchApi();
    all(files(hits));
    return hits.map(function (h) {
      var data = { fold: find().fold };
      var entry = entryAt(h.kind, h.key);
      if (!entry) return null;
      data[h.kind] = [entry];
      return (h.close ? S.closeMatches(data, query, {}) : S.search(data, query))[h.kind][0];
    }).filter(Boolean);
  }
  api.entries = entries;

  /* The parts that hold `hits`. */
  function files(hits) {
    var seen = {};
    hits.forEach(function (h) { seen[partName(h.kind, h.key)] = true; });
    return Object.keys(seen);
  }
  api.files = files;

  /* The header box's suggestions: suggestions() over the parts. */
  api.suggestions = function (query) {
    var S = searchApi();
    var top = {};
    var close = { people: [], places: [] };
    var hits = [];
    OWN_WORDS.forEach(function (kind) {
      top[kind] = matches(kind, query).slice(0, S.SUGGEST_LIMITS[kind]);
      hits = hits.concat(top[kind]);
    });
    close.people = near('people', query).slice(0, S.CLOSE_LIMIT);
    close.places = near('places', query).slice(0, S.CLOSE_LIMIT - close.people.length);
    all(files(hits.concat(close.people, close.places)));
    OWN_WORDS.forEach(function (kind) { top[kind] = entries(top[kind], query); });
    return S.suggested(top, { people: entries(close.people, query), places: entries(close.places, query) });
  };

  /* A picker's choices of one kind: pickerOptions() over the parts. */
  api.choices = function (kind, query, limit) {
    return entries(matches(kind, query).slice(0, limit), query);
  };

  /* The record at place `at` of the whole list, for a script that names
   * records by position (data/connect-data.js). */
  api.sourceAt = function (at) {
    var t = table('sources');
    if (!t || !(at >= 0) || at >= t.start[t.codes.length]) return null;
    var i = partHolding(t, at);
    return get('find/sources-' + t.codes[i]).e[at - t.start[i]] || null;
  };

  function partHolding(t, at) {
    var lo = 0, hi = t.codes.length - 1;
    while (lo < hi) {
      var mid = (lo + hi + 1) >> 1;
      if (t.start[mid] <= at) lo = mid; else hi = mid - 1;
    }
    return lo;
  }

  // The Records page. A row is a number: the record's place in the list the
  // page opens on, oldest first. What a list needs to know of every record
  // (its kind, its year) is in "records/index"; the rest is loaded when a
  // choice asks for it.

  function plain(text) {
    return (typeof window !== 'undefined' && window.FhaFold ? window.FhaFold : require('./fha-fold.js')).fold(text);
  }

  /* The word file a word is in: `word_key` in site_parts.py. */
  function wordKey(word) { return word.replace(/[^a-z0-9]+/g, '').slice(0, 2) || '_'; }

  /* Does `word` answer to what was typed? Four letters or more are found
   * anywhere in a word, as in every list; fewer must start one ("co" is
   * Cole, not Scott), or each letter typed would call for half the files. */
  function wordHas(word, typed) {
    var at = word.indexOf(typed);
    if (at < 0 || typed.length > 3) return at >= 0;
    for (; at >= 0; at = word.indexOf(typed, at + 1)) {
      if (!at || !/[\p{L}\p{N}]/u.test(word.charAt(at - 1))) return true;
    }
    return false;
  }

  api.records = function () {
    var index = get('records/index');
    var kindOf = unpack(index.k);
    var parts = partsOf(index.c, index.m);
    parts.codes.forEach(function (code, i) { wanted['records/' + code] = index.h.substr(i * MARK, MARK); });
    Object.keys(index.f).forEach(function (name) { wanted[name] = index.f[name]; });
    var years = [];
    index.years.forEach(function (y) { for (var i = 0; i < y[1]; i++) years.push(y[0]); });
    var rows = kindOf.map(function (_k, i) { return i; });

    function once(make) {
      var made;
      return function () { return made || (made = make()); };
    }
    // The search box's order, and where in it each record of a word file is.
    var found = once(function () {
      var f = get('records/found');
      if (f.f !== find().kinds.sources.h) api.changed();
      var t = table('sources');
      var at = unpack(f.at);
      var row = new Map();
      var rank = [];
      var part = 0;
      at.forEach(function (pos, i) {
        while (i >= t.start[part + 1]) part += 1;
        row.set(part * SLOTS + slotAt(f.s, i * 2), pos);
        rank[pos] = i;
      });
      return { row: row, rank: rank };
    });
    var byTitle = once(function () {
      var rank = [];
      unpack(get('records/by-title')).forEach(function (pos, i) { rank[pos] = i; });
      return rank;
    });
    var held = once(function () {
      var h = get('records/by-held');
      return { at: unpack(h.i), rank: h.rank, held: h.held };
    });
    function heldRank(row) { var h = held(); return h.rank[h.at[row]] || Infinity; }

    // A record this list does not have: the file is of a newer site, and a
    // count made with it would be neither site's.
    function rowAt(f, key) { return f.row.has(key) ? f.row.get(key) : api.changed(); }
    function rowsOf(refs) {
      var out = new Set();
      var f = found();
      eachKey(refs, table('sources'), function (key) { out.add(rowAt(f, key)); }, api.changed);
      return out;
    }
    var whoRows = {};
    function rowsNaming(id) {
      if (!whoRows[id]) {
        var one = get('records/who-' + id.slice(-1))[id];
        whoRows[id] = one ? rowsOf(one[1]) : new Set();
      }
      return whoRows[id];
    }
    // With search off the site has no words or names to find a record by, and
    // the page no box for them: an old address that holds some shows them all.
    function naming(row, id) { return !find() || /^[pl]-[0-9a-z]+$/.test(id) && rowsNaming(id).has(row); }

    /* The records the words find, best first: by title as the site search
     * does, then by any word of the title, the holder or the people. */
    var last = { q: null, rows: null };
    function finds(q) {
      if (last.q === q) return last.rows;
      var f = found();
      var words = plain(q).split(/\s+/).filter(Boolean);
      var also = [];
      if (words.length) {
        var known = get('records/words').w.split(' ');
        var hit = words.map(function (typed) { return known.filter(function (w) { return wordHas(w, typed); }); });
        var need = {};
        hit.forEach(function (list) { list.forEach(function (w) { need['records/w-' + wordKey(w)] = true; }); });
        var titles = wordsOf(q);
        titles.forEach(function (forms) { filesFor('titles', forms).forEach(function (n) { need[n] = true; }); });
        all(Object.keys(need));
      }
      var score = words.length || wordsOf(q).length ? titleScores(q) : new Map();
      var out = Array.from(score.keys()).sort(function (a, b) { return (score.get(b) - score.get(a)) || (f.rank[a] - f.rank[b]); });
      if (words.length) {
        var both = null;
        hit.forEach(function (list) {
          var some = new Set();
          list.forEach(function (w) {
            rowsOf(got['records/w-' + wordKey(w)][w]).forEach(function (row) { if (!both || both.has(row)) some.add(row); });
          });
          both = some;
        });
        also = Array.from(both).filter(function (row) { return !score.has(row); })
          .sort(function (a, b) { return f.rank[a] - f.rank[b]; });
      }
      last = { q: q, rows: out.concat(also) };
      return last.rows;
    }
    function titleScores(q) {
      var f = found();
      var out = new Map();
      var words = wordsOf(q);
      if (words.length) scores('sources', words).forEach(function (v, key) { out.set(rowAt(f, key), v); });
      return out;
    }

    function yearOf(row, none) { return years[row] || none; }
    function compareTitle(a, b) { var r = byTitle(); return r[a] - r[b]; }
    function decade(row) { return years[row] ? Math.floor(years[row] / 10) * 10 : null; }
    function part(row) { return 'records/' + parts.codes[partHolding(parts, row)]; }
    function partFiles(some) {
      var seen = {};
      some.forEach(function (row) { seen[part(row)] = true; });
      return Object.keys(seen);
    }

    return {
      rows: rows,
      // Everything the list's order and filters need, loaded before a sort
      // starts: a sort stopped half way would start again from nothing.
      ready: function (state) {
        if (state.sort === 'title') byTitle();
        if (state.sort === 'pub') held();
      },
      files: partFiles,
      row: function (row) {
        var i = partHolding(parts, row);
        var r = get(part(row)).rows[row - parts.start[i]];
        return { href: r.href, title: r.title, date: r.date || '', kind: r.kind || '', held: r.held || '',
                 people: r.people || '', facts: r.facts || 0, differ: r.differ || 0, thumb: r.thumb || '',
                 note: r.note || '', tag: r.tag || '' };
      },
      /* The rules sourceConfig() has for a whole list, over these rows. */
      cfg: {
        filters: {
          type: function (row, v) { return index.kinds[kindOf[row]] === v; },
          decade: function (row, v) { return v === 'undated' ? !years[row] : String(decade(row)) === v; },
          person: naming,
          place: naming
        },
        facet: { type: function (row) { return index.kinds[kindOf[row]]; } },
        query: function (list, q) {
          if (!find()) return list;
          var keep = new Set(list);
          return finds(q).filter(function (row) { return keep.has(row); });
        },
        // Oldest first, then by title, is the order of the numbers themselves.
        sorts: {
          old: function (a, b) { return a - b; },
          'new': function (a, b) { return yearOf(b, -1) - yearOf(a, -1) || a - b; },
          type: function (a, b) { return kindOf[a] - kindOf[b] || a - b; },
          title: compareTitle,
          pub: function (a, b) { var x = heldRank(a), y = heldRank(b); return x === y ? a - b : x - y; }
        },
        sortDefault: 'old',
        group: function (sort) {
          if (sort === 'old' || sort === 'new') {
            return function (row) { return years[row] ? decade(row) + 's' : 'Undated'; };
          }
          if (sort === 'type') return function (row) { return index.kinds[kindOf[row]]; };
          if (sort === 'pub') {
            var named = {};     // however it is spelled, the first met names it
            return function (row) {
              var h = held();
              var k = h.rank[h.at[row]];
              if (!k) return 'Not recorded';
              return named[k] || (named[k] = h.held[h.at[row]]);
            };
          }
          return null;
        },
        noun: ['record', 'records']
      },
      /* A chosen person's or place's name, for the picker's box. */
      nameOf: function (id) {
        if (!find() || !/^[pl]-[0-9a-z]+$/.test(id)) return '';
        var one = get('records/who-' + id.slice(-1))[id];
        return one ? one[0] : '';
      }
    };
  };

  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.FhaParts = api;
})();
