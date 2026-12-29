/* fha-results.js: the search page (search.html) of the family site.
 *
 * What a cousin typed (the box in any page's header sends it as
 * "search.html?q=", and the page keeps it as "#q=" after that) is looked up
 * in the site's own lists, window.FHA_SEARCH (people, places, events) and
 * window.FHA_SOURCES (records), with the same rules as the header box
 * (vendor/fha-search.js: spelling variants, married names, occupations), then
 * nicknames and near spellings under "Close matches", below everything else
 * and out of the count: ten of them under other results, with a line that
 * shows the rest.
 * The matches are one list of rows, each with a face, a drawn charm, a
 * record's tag or its scan's small picture, a line saying what kind of thing
 * it is, and the words that matched in bold. Kind pills, with their counts,
 * narrow the list to people, places, records or events; "Show 50 more" grows
 * it. The box, pills and rows are the shared parts of _parts.html run by
 * FhaIndex.lister (docs/DESIGN.md, "Building a list"). Rows are built with
 * text nodes, never as HTML. Nothing is fetched or stored but the parts of a
 * long site's lists (vendor/fha-parts.js). */
(function () {
  'use strict';
  if (typeof window === 'undefined' || typeof document === 'undefined' || !window.FhaIndex) return;
  var Fi = window.FhaIndex;

  var KINDS = ['people', 'places', 'sources', 'events', 'organizations', 'pages'];
  var WORDS = { people: 'Person', places: 'Place', sources: 'Record', events: 'Event',
                organizations: 'Organization', pages: 'Page' };
  var ICONS = { people: 'person', places: 'place', sources: 'source', events: 'event',
                organizations: 'source', pages: 'source' };
  var CHARMS = { places: 'place', events: 'event', organizations: 'organization', pages: 'page' };

  function text(tag, cls, words) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (words) n.textContent = words;
    return n;
  }

  /* `words` set into `node` with the matched ones in <b>. */
  function lit(node, words, query, table, near) {
    var api = window.FhaSearch;
    node.textContent = '';
    (api ? api.matchSegments(words, query, table, near) : [{ text: words, hit: false }]).forEach(function (seg) {
      if (seg.hit) node.appendChild(text('b', null, seg.text));
      else node.appendChild(document.createTextNode(seg.text));
    });
  }

  function searchPage(root) {
    // A long site's lists come in parts; `find` then has the spelling
    // table, the faces and the tags the two whole files would.
    var find = window.FHA_FIND;
    var parts = find && find.parts && window.FhaParts;
    var names = parts ? find : window.FHA_SEARCH;
    var records = parts ? find : window.FHA_SOURCES;
    if (!names) {
      var missing = document.getElementById('search-missing');
      if (missing) missing.hidden = false;
      return;
    }
    var api = window.FhaSearch;
    var table = names.fold;
    var pills = root.querySelector('.fbar-pills');
    var iconBox = root.querySelector('[data-kind-icons]');
    function charm(kind) { return root.getAttribute('data-charm-' + CHARMS[kind]) || ''; }
    var tags = (records && records.tags) || [];

    // An old "search.html?q=hartley" link, or the header box's Enter, lands
    // as "#q=hartley".
    var asked = new URLSearchParams(window.location.search).get('q');
    if (asked && window.location.hash.indexOf('q=') < 0) {
      var keep = window.location.hash.replace(/^#/, '');
      window.history.replaceState(null, '', window.location.pathname + '#q=' + encodeURIComponent(asked) +
        (keep && keep.indexOf('=') > 0 ? '&' + keep : ''));
    }

    var rows = [];
    if (parts) rows = KINDS.filter(function (kind) { return find.kinds[kind]; });
    else KINDS.forEach(function (kind) {
      var list = kind === 'sources' ? (records && records.sources) : names[kind];
      (list || []).forEach(function (e) { rows.push({ kind: kind, e: e }); });
    });
    if (!rows.length) return;

    function lists(list) {
      var data = { fold: table };
      KINDS.forEach(function (k) { data[k] = []; });
      list.forEach(function (r) { data[r.kind].push(r.e); });
      return data;
    }
    function wrap(found, close) {
      var out = [];
      KINDS.forEach(function (kind) {
        (found[kind] || []).forEach(function (e) { out.push({ kind: kind, e: e, close: close }); });
      });
      return out;
    }

    var cfg = {
      filters: { kind: function (row, v) { return row.kind === v; } },
      facet: { kind: function (row) { return row.kind; } },
      query: function (list, q) {
        if (!api) return [];
        var data = lists(list);
        var found = api.search(data, q);
        return wrap(found, false).concat(wrap(api.closeMatches(data, q, found), true));
      },
      // Nicknames and near spellings stand apart, under their own heading.
      close: { is: function (row) { return row.close; }, first: 10, noun: ['close match', 'close matches'] },
      groupWords: true,
      group: function () { return function (row) { return row.close ? api.CLOSE_TITLE : ''; }; },
      render: function (row) { return resultRow(row, Fi.parseHash(window.location.hash).q || ''); },
      noun: ['result', 'results'],
      idle: function (state, act) {
        var short = !state.q || !api || !api.longEnough(state.q, table);
        if (!act) return short;
        var listEl = root.querySelector('[data-index-list]');
        while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
        if (pills) pills.hidden = true;
        var more = root.querySelector('[data-index-more]');
        if (more) more.hidden = true;
        var count = root.querySelector('[data-index-count]');
        if (count) {
          count.textContent = state.q ? 'Type at least two letters.'
            : 'Type a name, a place, a record or an event.';
        }
        var clear = root.querySelector('[data-index-clear]');
        if (clear) clear.hidden = !state.q;
        return true;
      },
      after: function (state, list, counts) {
        if (pills) {
          // With close matches alone there is no kind to choose between.
          pills.hidden = !counts.kind[''] && !state.kind;
          // A kind with no results ("Places 0") is not offered: a pill
          // that can only open an empty list is noise. One already chosen
          // stays, so it can be let go of.
          pills.querySelectorAll('[data-value]').forEach(function (p) {
            if (p.getAttribute('data-value')) p.hidden = p.classList.contains('is-empty');
          });
        }
      }
    };

    /* The same page over the parts: a row is {kind, key, close}, and its
     * entry is fetched when it is shown. */
    function inParts(cfg) {
      var drawRow = cfg.render;
      cfg.parts = parts;
      cfg.files = parts.files;
      var last = {};
      cfg.query = function (list, q) {
        // The list is asked for several times as it is drawn; the order
        // within a part can still change until that part is in.
        var held = Object.keys(parts.got).length;
        if (last.q !== q || last.held !== held) {
          var out = [];
          KINDS.forEach(function (kind) { out = out.concat(parts.matches(kind, q)); });
          ['people', 'places'].forEach(function (kind) { out = out.concat(parts.near(kind, q)); });
          last = { q: q, held: Object.keys(parts.got).length, rows: out };
        }
        return last.rows;
      };
      cfg.render = function (row) {
        var q = Fi.parseHash(window.location.hash).q || '';
        return drawRow({ kind: row.kind, e: parts.entries([row], q)[0] || parts.changed(), close: row.close });
      };
    }

    /* One result as a row: the shared person row, its picture in the face
     * place, then what kind of thing it is, with the matched words bold. */
    function resultRow(row, query) {
      var e = row.e, kind = row.kind, p, thumb = false;
      if (kind === 'people') {
        p = Fi.entryPerson(e, names, '');
      } else if (kind === 'sources') {
        var src = Fi.sourceRowData(e, names, tags);
        p = { href: e.href, name: e.title, years: src.date, line: [src.kind, src.held].filter(Boolean).join(' · ') };
        if (src.thumb) { p.face = src.thumb; thumb = true; } else if (src.tag) p.charm = src.tag;
      } else {
        p = { href: e.href, name: e.name || e.title, charm: charm(kind),
              years: kind === 'events' ? e.year || '' : '',
              line: kind === 'places' ? e.within || '' : kind === 'organizations' || kind === 'pages' ? e.line || '' : '' };
      }
      var li = Fi.personRow(p);
      if (thumb) li.querySelector('.prow-face').classList.add('is-thumb');
      var a = li.querySelector('.prow-main a');
      if (a) lit(a, p.name, query, table, e.near);
      var small = li.querySelector('.prow-main small');
      if (!small) { small = text('small'); li.querySelector('.prow-main').appendChild(small); }
      var kindLine = text('span', 'kind-line');
      var icon = iconBox && iconBox.querySelector('[data-kind="' + ICONS[kind] + '"] svg');
      if (icon) kindLine.appendChild(icon.cloneNode(true));
      kindLine.appendChild(text('span', null, WORDS[kind]));
      var rest = small.textContent;
      small.textContent = '';
      small.appendChild(kindLine);
      if (rest) small.appendChild(document.createTextNode(' \u00b7 ' + rest));
      return li;
    }

    if (parts) inParts(cfg);
    var made = Fi.lister(root, rows, cfg);
    var input = root.querySelector('[data-index-q]');
    if (input && !input.value && window.matchMedia && window.matchMedia('(min-width: 40.01rem)').matches) {
      input.focus({ preventScroll: true });
    }
    return made;
  }

  window.FhaIndex.pages.search = searchPage;
})();
