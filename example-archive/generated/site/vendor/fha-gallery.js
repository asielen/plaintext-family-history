/* fha-gallery.js: a photo gallery of the family site (galleries/*.html).
 *
 * A person, place or event may have hundreds of photos, so the gallery page
 * holds only its first 60 tiles; the whole list is the gallery's own data
 * file (data/gallery-{id}.js, window.FHA_GALLERY), written by fha site with
 * one entry per physical photo:
 *   h  the photo's own page      t  its small picture
 *   w  its web picture
 *   c  its caption               y  its year, d its decade (when dated)
 *   a  the albums it is in       n  "Front + back", "4 versions"
 *   l  where it was taken: positions in the file's `places` list
 *   dt its date in words         v  its versions, [[label, picture], ...]
 *   p  the people in it          pl where it was taken, each [[name, page]]
 * and `places`, the places with a page and a map position that a photo is
 * tied to: {n name, h page, la latitude, lo longitude}.
 *
 * This file adds, on top of the page:
 *   - filters by album and by decade, a sort (oldest first, newest first,
 *     by album), the tile size (small, medium, large: one small picture
 *     drawn at three sizes) and "Show 60 more". The filters, sort and
 *     paging are the index pages' lister (vendor/fha-index.js), so the
 *     gallery keeps what she chose after the # in the address.
 *   - a Map view: the photos pinned where they were taken, over the
 *     family map's own world outline (vendor/fha-map.js, no internet).
 *     Pins closer than CLUSTER_PX on screen are drawn as one pin with the
 *     total. Choosing a pin shows that place's photos; a line under the
 *     map counts the photos with no known place and shows them.
 *   - the photo pop-up (vendor/fha-popup.js): a click on a tile opens the
 *     photo large, with Previous and Next through the photos as listed,
 *     its caption, date, versions, people and place, and a button to its
 *     page.
 *
 * Text from the data goes in as text nodes and attributes, never as HTML.
 * Nothing is fetched or stored. Also loadable from node (module.exports),
 * so the build's tests can check the filters, the sort and the clusters. */
(function () {
  'use strict';

  var CLUSTER_PX = 28;   // pins closer than this on the map's drawing are one pin

  function yearOf(row, none) {
    var y = parseInt(row.y, 10);
    return isNaN(y) ? none : y;
  }

  function firstAlbum(row) {
    return (row.a && row.a[0]) || '';
  }

  /* The lister's settings for a gallery: its filters, sorts and headings.
   * `row.i` is the row's place in the data file (oldest first), the tie
   * break that keeps one order on every reload. The place filter is a
   * comma-separated list of positions in `places` (one pin may be several
   * places), or "none" for the photos with no known place. */
  function galleryConfig() {
    return {
      filters: {
        album: function (row, v) { return !!row.a && row.a.indexOf(v) >= 0; },
        decade: function (row, v) {
          return v === 'undated' ? row.d === undefined : String(row.d) === v;
        },
        place: function (row, v) {
          if (v === 'none') return !row.l || !row.l.length;
          var want = String(v).split(',');
          return !!row.l && row.l.some(function (p) { return want.indexOf(String(p)) >= 0; });
        }
      },
      sorts: {
        old: function (a, b) { return yearOf(a, 9999) - yearOf(b, 9999) || a.i - b.i; },
        'new': function (a, b) { return yearOf(b, -1) - yearOf(a, -1) || a.i - b.i; },
        album: function (a, b) {
          var x = firstAlbum(a), y = firstAlbum(b);
          if (x !== y) {
            if (!x) return 1;
            if (!y) return -1;
            return x.localeCompare(y);
          }
          return yearOf(a, 9999) - yearOf(b, 9999) || a.i - b.i;
        }
      },
      sortDefault: 'old',
      group: function (sort) {
        if (sort === 'album') return function (row) { return firstAlbum(row) || 'No album'; };
        return function (row) { return row.d === undefined ? 'Undated' : row.d + 's'; };
      },
      noun: ['photo', 'photos']
    };
  }

  /* Number each row by its place in the data file. */
  function numbered(items) {
    return items.map(function (row, i) {
      var out = {};
      Object.keys(row).forEach(function (k) { out[k] = row[k]; });
      out.i = i;
      return out;
    });
  }

  /* How many of `rows` were taken at each place (by position in the
   * places list), and how many at no known place. */
  function placeCounts(rows) {
    var counts = {};
    var none = 0;
    rows.forEach(function (row) {
      if (!row.l || !row.l.length) { none += 1; return; }
      row.l.forEach(function (p) { counts[p] = (counts[p] || 0) + 1; });
    });
    return { counts: counts, none: none };
  }

  /* Pins for the map: `points` are {place, x, y, count} on the drawing.
   * Each pin takes the points within `radius` of the first point not yet
   * taken, biggest first, so a town of many photos keeps its own pin and
   * the farms around it join it. Returns {places, x, y, count} per pin,
   * the position of its biggest point. */
  function clusterPins(points, radius) {
    var order = points.slice().sort(function (a, b) { return b.count - a.count || a.place - b.place; });
    var taken = order.map(function () { return false; });
    var pins = [];
    order.forEach(function (p, i) {
      if (taken[i]) return;
      taken[i] = true;
      var pin = { places: [p.place], x: p.x, y: p.y, count: p.count };
      for (var j = i + 1; j < order.length; j++) {
        if (taken[j]) continue;
        var q = order[j];
        var dx = q.x - p.x, dy = q.y - p.y;
        if (dx * dx + dy * dy <= radius * radius) {
          taken[j] = true;
          pin.places.push(q.place);
          pin.count += q.count;
        }
      }
      pins.push(pin);
    });
    return pins;
  }

  /* Does every pin show its name? With up to `labelAll` pins (the family
   * map's own limit) the names fit; past that a name shows on the pin
   * pointed at or chosen. */
  function labelsAll(pins, labelAll) {
    return pins <= (labelAll || 12);
  }

  /* A tile's line: the caption and the year, the year left off when the
   * caption already ends with it ("circa 1895", not "circa 1895, 1895"). */
  function captionLine(caption, year) {
    caption = String(caption || '').trim();
    year = String(year || '').trim();
    var end = caption.replace(/[^0-9A-Za-z]+$/, '');
    var before = end.charAt(end.length - year.length - 1);
    if (year && end.slice(-year.length) === year && !/[0-9A-Za-z]/.test(before)) {
      return caption;
    }
    return [caption, year].filter(Boolean).join(', ');
  }

  /* One gallery row as the photo pop-up (vendor/fha-popup.js) shows it. */
  function popupItem(row) {
    return { h: row.h, w: row.w || row.t, c: row.c, d: row.dt || row.y,
             v: row.v, p: row.p, l: row.pl };
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { galleryConfig: galleryConfig, numbered: numbered,
                       placeCounts: placeCounts, clusterPins: clusterPins,
                       captionLine: captionLine, popupItem: popupItem,
                       labelsAll: labelsAll,
                       CLUSTER_PX: CLUSTER_PX };
    return;
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function tile(row) {
    var li = el('li', 'gallery-tile');
    var a = el('a');
    a.href = row.h;
    a.setAttribute('data-row', String(row.i));
    var img = el('img');
    img.src = row.t;
    img.alt = row.c || 'Photo';
    img.width = 160;
    img.height = 160;
    img.loading = 'lazy';
    a.appendChild(img);
    li.appendChild(a);
    if (row.n) li.appendChild(el('span', 'tile-note', row.n));
    li.appendChild(el('span', 'tile-caption', captionLine(row.c, row.y)));
    return li;
  }

  /* The address after #, with `changes` made: a new history entry, so the
   * Back button undoes a change of view or place. */
  function go(index, changes) {
    var state = index.parseHash(window.location.hash);
    Object.keys(changes).forEach(function (k) {
      if (changes[k] === '' || changes[k] === null) delete state[k];
      else state[k] = changes[k];
    });
    delete state.show;
    var text = index.hashOf(state);
    if (text) window.location.hash = text;
    else {
      try { window.history.pushState(null, '', window.location.pathname + window.location.search); } catch (e) { /* ignore */ }
      window.dispatchEvent(new Event('hashchange'));
    }
  }

  /* The Map view: the world outline from fha-map.js, a pin per place (or
   * cluster) for the photos as filtered, sized by count. */
  function mapView(root, data, index, listed) {
    var box = root.querySelector('[data-gallery-map]');
    var note = root.querySelector('[data-gallery-unplaced]');
    var api = window.FhaMap;
    if (!box || !api || !window.d3 || !window.topojson || !window.FHA_WORLD || !data.places) return null;
    var d3 = window.d3;
    var places = data.places.map(function (p) { return { lat: p.la, lon: p.lo }; });
    var view = null;

    function draw() {
      var state = index.parseHash(window.location.hash);
      var rows = listed(true);
      var tally = placeCounts(rows);
      if (!view) {
        view = api.worldView(d3, window.topojson, window.FHA_WORLD, places, box);
        // A name near the right edge goes left of its pin, as on the
        // family map, so a phone never cuts it short.
        if (view.onFit && api.sideLabels) {
          view.onFit(function () { api.sideLabels(view.pins.selectAll('text.map-label'), view.width); });
        }
      }
      view.pins.selectAll('*').remove();
      var points = Object.keys(tally.counts).map(function (p) {
        var xy = view.projection([data.places[p].lo, data.places[p].la]);
        return { place: +p, x: xy[0], y: xy[1], count: tally.counts[p] };
      });
      var pins = clusterPins(points, CLUSTER_PX);
      // Few pins: each shows its name, as on the family map (map-few).
      view.svg.classed('map-few', labelsAll(pins.length, api.LABEL_ALL));
      pins.forEach(function (pin) {
        var names = pin.places.map(function (p) { return data.places[p].n; });
        var label = names.length > 1 ? names[0] + ' and ' + (names.length - 1) + ' more' : names[0];
        var key = pin.places.slice().sort(function (a, b) { return a - b; }).join(',');
        var g = view.pins.append('g').attr('class', 'map-pin' + (state.place === key ? ' is-active' : ''))
          .attr('tabindex', 0).attr('role', 'button')
          .attr('aria-label', label + ': ' + pin.count + (pin.count === 1 ? ' photo' : ' photos'))
          .attr('transform', 'translate(' + pin.x + ',' + pin.y + ')');
        g.append('circle').attr('r', api.pinRadius(pin.count));
        g.append('text').attr('class', 'map-label').attr('x', api.pinRadius(pin.count) + 3)
          .attr('data-gap', api.pinRadius(pin.count) + 3)
          .attr('dy', '0.35em').text(label + ' (' + pin.count + ')');
        function choose() { go(index, { place: state.place === key ? '' : key }); }
        g.on('click', choose);
        g.on('keydown', function (event) {
          if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); choose(); }
        });
      });
      if (api.sideLabels) api.sideLabels(view.pins.selectAll('text.map-label'), view.width);
      if (note) {
        while (note.firstChild) note.removeChild(note.firstChild);
        if (state.place) {
          var all = el('a', null, 'Show every place');
          all.href = '#';
          all.addEventListener('click', function (ev) { ev.preventDefault(); go(index, { place: '' }); });
          note.appendChild(all);
          note.appendChild(document.createTextNode(' '));
        }
        if (tally.none) {
          var none = el('a', null, tally.none + (tally.none === 1 ? ' photo has' : ' photos have') +
                        ' no known place');
          none.href = '#';
          none.addEventListener('click', function (ev) { ev.preventDefault(); go(index, { place: 'none' }); });
          note.appendChild(none);
        }
      }
    }
    return { draw: draw };
  }

  function setup(root) {
    var data = window.FHA_GALLERY;
    var index = window.FhaIndex;
    if (!data || !data.items || !index || !index.lister) return;
    var rows = numbered(data.items);
    var cfg = galleryConfig();
    var current = rows;
    cfg.render = tile;
    cfg.after = function (state, list) { current = list; };
    index.lister(root, rows, cfg);

    // The rows for the map: the filters she chose, except the place.
    function listed(withoutPlace) {
      if (!withoutPlace) return current;
      var state = index.parseHash(window.location.hash);
      delete state.place;
      return index.select(rows, state, cfg);
    }

    var grid = root.querySelector('[data-index-list]');
    // A tile opens in the photo pop-up, through the photos as listed.
    grid.addEventListener('click', function (ev) {
      var a = ev.target.closest && ev.target.closest('a[data-row], .gallery-tile a');
      if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button || !window.FhaPopup) return;
      var tiles = Array.prototype.slice.call(grid.querySelectorAll('.gallery-tile a'));
      var at = tiles.indexOf(a);
      if (at < 0) return;
      ev.preventDefault();
      window.FhaPopup.open(function () { return current.map(popupItem); }, at, a, {
        title: root.getAttribute('data-gallery-title') || '',
        gallery: root.getAttribute('data-gallery') || ''
      });
    });

    var map = mapView(root, data, index, listed);
    var mapBox = root.querySelector('[data-gallery-map]');
    function showView() {
      var state = index.parseHash(window.location.hash);
      var onMap = state.view === 'map' && !!map;
      if (mapBox) mapBox.hidden = !onMap;
      root.querySelectorAll('[data-gallery-unplaced]').forEach(function (n) { n.hidden = !onMap; });
      root.querySelectorAll('[data-view]').forEach(function (a) {
        if ((a.getAttribute('data-view') === 'map') === onMap) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
      if (onMap) map.draw();
    }
    root.querySelectorAll('[data-view]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        ev.preventDefault();
        var v = a.getAttribute('data-view');
        go(index, v === 'map' ? { view: 'map' } : { view: '', place: '' });
      });
    });
    function showViews() {
      root.querySelectorAll('[data-gallery-views]').forEach(function (n) { n.hidden = !map; });
    }
    showViews();
    // The map's scripts load after the page's words are on the screen
    // (fha-site.js), so the Map view joins when they arrive.
    if (!map && !window.FHA_LAZY_LOADED) {
      document.addEventListener('fha:lazy-loaded', function () {
        map = mapView(root, data, index, listed);
        showViews();
        if (map) showView();
      });
    }

    // The tile size: one small picture, drawn at three sizes. Kept after
    // the # like the filters, so a bookmark keeps it.
    function showSize() {
      var size = index.parseHash(window.location.hash).size || 'm';
      if (['s', 'm', 'l'].indexOf(size) < 0) size = 'm';
      grid.setAttribute('data-tiles', size);
      root.querySelectorAll('[data-tile-size]').forEach(function (a) {
        if (a.getAttribute('data-tile-size') === size) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
    }
    root.querySelectorAll('[data-tile-size]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        ev.preventDefault();
        var state = index.parseHash(window.location.hash);
        var size = a.getAttribute('data-tile-size');
        if (size === 'm') delete state.size; else state.size = size;
        var text = index.hashOf(state);
        try {
          window.history.replaceState(null, '', text ? '#' + text
            : window.location.pathname + window.location.search);
        } catch (e) { window.location.hash = text; }
        showSize();
      });
    });
    window.addEventListener('hashchange', function () { showSize(); showView(); });
    showSize();
    showView();
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.gallery-page[data-gallery]').forEach(setup);
  });
})();
