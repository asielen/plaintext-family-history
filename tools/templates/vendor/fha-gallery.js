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
 *   bk 1: one of its files is a back
 *   rc 1: it is a record with a page of its own
 *   ls 1: it sits in the life story of the person whose gallery this is
 *   wh its small picture's width and height
 *   s  the grid rows its tile spans (40 to a column's width, plus one for
 *      the gap: the photo's own shape, between 1:2 and 2:1)
 *   f  where a cropped picture sits (a CSS object-position, around faces)
 *   ct 1: its faces sit low, so the caption goes over the top edge
 *   l  where it was taken: positions in the file's `places` list
 *   dt its date in words         v  its versions, [[label, picture], ...]
 *   p  the people in it          pl where it was taken, each [[name, page]]
 * and `places`, the places with a page and a map position that a photo is
 * tied to: {n name, h page, la latitude, lo longitude}.
 *
 * The page is a wall of equal columns, each tile as tall as its photo's
 * shape makes it: the tile's <li> spans `s` rows of a grid whose rows are a
 * fortieth of a column's width (design/styles.css, "A gallery wall"), so
 * the browser lays it out in reading order with no script and nothing moves
 * as pictures arrive. This file adds, on top of the page:
 *   - the shared filter bar's lister (vendor/fha-index.js) over the whole
 *     list: album pills with counts, person and place pickers, decade, with
 *     a back or several versions, order, Grid or Map, the tile size, and
 *     "Show 60 more" as she scrolls, all kept after the # in the address.
 *   - even column ends: at the end of each decade the last photo of a
 *     shorter column grows a little (a crop of at most BALANCE_CROP of its
 *     height, around its faces) when that brings its column level with the
 *     longest; otherwise the column is left short rather than cut more.
 *   - a Map view: the photos pinned where they were taken, over the family
 *     map's own world outline (vendor/fha-map.js, no internet). Pins closer
 *     than CLUSTER_PX on screen are drawn as one pin with the total.
 *     Choosing a pin narrows the wall to that place's photos; "Not on the
 *     map" shows those with no place on the map.
 *   - the photo pop-up (vendor/fha-popup.js): a tile opens its photo large,
 *     Previous and Next running through the photos as filtered and sorted;
 *     "See the photo's page" carries the gallery and the choices
 *     (`#in=...&by=...`), so the photo page's Previous and Next follow the
 *     same order (vendor/fha-photo.js).
 *
 * Text from the data goes in as text nodes and attributes, never as HTML.
 * Nothing is fetched or stored. Also loadable from node (module.exports),
 * so the build's tests can check the filters, the sort, the wall and the
 * clusters. */
(function () {
  'use strict';

  var CLUSTER_PX = 28;     // pins closer than this on the map's drawing are one pin
  var UNITS = 40;          // grid rows to a column's width (site.py _TILE_UNITS)
  var BALANCE_CROP = 0.2;  // the most of a tile that evening a column may crop
  var EAGER = 6;           // tiles whose pictures load with the page
  var NO_DATE = 'No date yet';
  var NO_ALBUM = 'No album';
  // Keys that change how the wall looks, not which photos: left out of the
  // order the photo page follows.
  var LOOK = { view: true, tile: true, show: true, page: true };

  function yearOf(row, none) {
    var y = parseInt(row.y, 10);
    return isNaN(y) ? none : y;
  }

  function firstAlbum(row) {
    return (row.a && row.a[0]) || '';
  }

  /* A person's or place's id from the address of their page. */
  function idOf(href) {
    var m = /(?:^|[^0-9a-z])([pl]-[0-9a-z]{10})\.html/i.exec(String(href || ''));
    return m ? m[1].toLowerCase() : '';
  }

  function idsOf(pairs) {
    return (pairs || []).map(function (pair) { return idOf(pair[1]); }).filter(Boolean);
  }

  /* The lister's settings for a gallery: its filters, sorts and headings.
   * `row.i` is the row's place in the data file (oldest first), the tie
   * break that keeps one order on every reload. The place filter is a
   * comma-separated list of place ids (one pin may be several places), or
   * "none" for the photos with no place on the map. */
  function galleryConfig() {
    return {
      filters: {
        album: function (row, v) { return !!row.a && row.a.indexOf(v) >= 0; },
        decade: function (row, v) {
          return v === 'undated' ? row.d === undefined : String(row.d) === v;
        },
        person: function (row, v) { return idsOf(row.p).indexOf(String(v).toLowerCase()) >= 0; },
        place: function (row, v) {
          if (v === 'none') return !row.l || !row.l.length;
          var want = String(v).toLowerCase().split(',');
          return idsOf(row.pl).some(function (id) { return want.indexOf(id) >= 0; });
        },
        has: function (row, v) {
          if (v === 'back') return !!row.bk;
          if (v === 'versions') return !!row.n && row.n !== 'Front + back';
          return true;
        }
      },
      facet: { album: function (row) { return row.a || []; } },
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
        if (sort === 'album') return function (row) { return firstAlbum(row) || NO_ALBUM; };
        return function (row) { return row.d === undefined ? NO_DATE : row.d + 's'; };
      },
      display: ['view', 'tile'],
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
    if (endsWithYear(caption, year)) return caption;
    return [caption, year].filter(Boolean).join(', ');
  }

  function endsWithYear(caption, year) {
    if (!year) return false;
    var end = caption.replace(/[^0-9A-Za-z]+$/, '');
    var before = end.charAt(end.length - year.length - 1);
    return end.slice(-year.length) === year && !/[0-9A-Za-z]/.test(before);
  }

  /* What a tile draws, as `_gallery_tile` in site.py does: the caption, the
   * date (left off when the caption already ends with the year), the
   * badges and the one name a screen reader hears for the whole tile. */
  function tileModel(row, kind) {
    var caption = row.c || 'Photo';
    var date = row.dt || row.y || '';
    if (date && endsWithYear(caption, String(row.y || date))) date = '';
    var badges = [];
    if (row.n) {
      badges.push({ label: row.bk && row.n !== 'Front + back' ? row.n + ', with the back' : row.n,
                    icon: row.bk ? 'swap' : 'photo' });
    }
    if (row.ls && kind === 'person') badges.push({ label: 'In the life story', icon: 'story' });
    if (row.rc) badges.push({ label: 'Record', icon: 'source' });
    var name = [caption, date].filter(Boolean).join(', ');
    if (badges.length) {
      name += '. ' + badges.map(function (b) { return b.label.replace('+', 'and'); }).join('. ');
    }
    return { caption: caption, date: date, badges: badges, name: name,
             span: row.s || Math.round(UNITS * 3 / 4) + 1, size: row.wh || [320, 240],
             focus: row.f || '', capTop: !!row.ct };
  }

  /* Where the browser puts each tile of one stretch of the wall (between
   * two headings), given the rows each spans and the number of columns:
   * the CSS grid's own placement, which keeps reading order (each tile
   * goes to the first column, from where the last one went, that is free
   * at that height). Returns {col, row} per tile and each column's foot. */
  function wallPlaces(spans, cols) {
    cols = Math.max(1, cols | 0);
    var foot = [];
    for (var k = 0; k < cols; k++) foot.push(0);
    var r = 0, c = -1;
    var out = spans.map(function (span) {
      for (;;) {
        c += 1;
        if (c >= cols) {
          c = 0;
          r = Math.max(r + 1, Math.min.apply(null, foot));
        }
        if (r >= foot[c]) break;
      }
      foot[c] = r + span;
      return { col: c, row: r };
    });
    return { places: out, foot: foot };
  }

  /* Rows to add to (or, below zero, take from) the last tile of each
   * column of one stretch so the columns end level. Each last tile may
   * lose at most `most` of what shows of it to the crop, whether it grows
   * (cropping its sides) or shrinks (cropping its top and foot), so the level
   * chosen is the one the most columns can reach, the lowest of those
   * that the fewest tiles are changed for; a column that cannot reach it
   * is left as it is. Nothing changes when the change would move any tile
   * to another column. Returns the rows per tile (0 for most). */
  function wallEven(spans, cols, most) {
    var limit = most === undefined ? BALANCE_CROP : most;
    var placed = wallPlaces(spans, cols);
    var extra = spans.map(function () { return 0; });
    if (spans.length < 2) return extra;
    var last = {};
    placed.places.forEach(function (p, i) { last[p.col] = i; });
    var ends = Object.keys(last).map(function (col) {
      var i = last[col], drawn = spans[i] - 1, foot = placed.foot[col];
      // Shrinking by d crops d / drawn; growing by d crops d / (drawn + d).
      return { i: i, foot: foot, lo: foot - Math.floor(drawn * limit),
               hi: foot + Math.floor(drawn * limit / (1 - limit)) };
    });
    var best = null;
    ends.forEach(function (e) {
      [e.lo, e.foot, e.hi].forEach(function (level) {
        var reach = 0, moved = 0;
        ends.forEach(function (f) {
          if (f.lo <= level && level <= f.hi) {
            reach += 1;
            if (f.foot !== level) moved += 1;
          }
        });
        if (!best || reach > best.reach || (reach === best.reach && (moved < best.moved ||
            (moved === best.moved && level < best.level)))) {
          best = { level: level, reach: reach, moved: moved };
        }
      });
    });
    ends.forEach(function (e) {
      if (e.lo <= best.level && best.level <= e.hi) extra[e.i] = best.level - e.foot;
    });
    var after = wallPlaces(spans.map(function (n, i) { return n + extra[i]; }), cols).places;
    var same = after.every(function (p, i) { return p.col === placed.places[i].col; });
    return same ? extra : spans.map(function () { return 0; });
  }

  /* Which headings of the wall to keep, given each group's {label,
   * count} in order and the wall's columns: neighbouring groups too small
   * to fill three rows are read as one stretch under one heading, so a
   * decade of three photos leaves no band of empty columns beside it.
   * "No date yet" and "No album" stand alone. A stretch still short at
   * the end joins the one before. Returns one {from, to, label, count} per stretch
   * (from and to index the groups). */
  function joinGroups(groups, cols) {
    var enough = 3 * Math.max(1, cols | 0);
    var alone = function (g) { return g.label === NO_DATE || g.label === NO_ALBUM; };
    var out = [];
    groups.forEach(function (g, i) {
      var open = out[out.length - 1];
      if (open && open.count < enough && !alone(g) && !alone(groups[open.from])) {
        open.to = i;
        open.count += g.count;
      } else {
        out.push({ from: i, to: i, count: g.count });
      }
    });
    // A stretch still short (the last, or one before "No date yet") joins the one before.
    for (var k = out.length - 1; k > 0; k--) {
      var run = out[k], before = out[k - 1];
      if (run.count < enough && !alone(groups[run.from]) && !alone(groups[before.to])) {
        before.to = run.to;
        before.count += run.count;
        out.splice(k, 1);
      }
    }
    out.forEach(function (run) {
      var names = groups.slice(run.from, run.to + 1).map(function (g) { return g.label; });
      if (names.length === 1) run.label = names[0];
      else if (/^\d{4}s$/.test(names[0])) run.label = names[0] + ' to ' + names[names.length - 1];
      else run.label = names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
    });
    return out;
  }

  /* The choices that decide which photos show and in what order, as the
   * text after `by=` on the photo page: filters, words and sort, never the
   * look of the wall (Grid or Map, tile size, how many are shown). */
  function orderKey(state, hashOf) {
    var keep = {};
    Object.keys(state || {}).forEach(function (k) { if (!LOOK[k] && state[k]) keep[k] = state[k]; });
    return hashOf(keep);
  }

  /* The photo page's Previous and Next through a gallery under the
   * choices `state`: {at, count, prev, next} for the page named `page`
   * (its file name), or null when the photo is not among them. */
  function trailOf(rows, state, cfg, select, page) {
    var list = select(rows, state, cfg);
    var at = -1;
    list.some(function (row, i) {
      if (String(row.h).split('/').pop().split('#')[0] === page) { at = i; return true; }
      return false;
    });
    if (at < 0) return null;
    return { at: at + 1, count: list.length,
             prev: at > 0 ? list[at - 1].h : '', next: at + 1 < list.length ? list[at + 1].h : '' };
  }

  /* One gallery row as the photo pop-up (vendor/fha-popup.js) shows it. */
  function popupItem(row) {
    return { h: row.h, w: row.w || row.t, c: row.c, d: row.dt || row.y,
             v: row.v, p: row.p, l: row.pl };
  }

  var api = { galleryConfig: galleryConfig, numbered: numbered,
              placeCounts: placeCounts, clusterPins: clusterPins,
              captionLine: captionLine, popupItem: popupItem,
              labelsAll: labelsAll, tileModel: tileModel, idOf: idOf,
              wallPlaces: wallPlaces, wallEven: wallEven, joinGroups: joinGroups, orderKey: orderKey,
              trailOf: trailOf, CLUSTER_PX: CLUSTER_PX, UNITS: UNITS,
              BALANCE_CROP: BALANCE_CROP };
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
    return;
  }
  window.FhaGallery = api;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  /* A tile, as `tile` in _parts.html draws it. */
  function tileOf(row, kind, icons, eager) {
    var t = tileModel(row, kind);
    var li = el('li', 'ptile');
    li.style.setProperty('--span', String(t.span));
    li.setAttribute('data-span', String(t.span));
    var a = el('a', 'pcard is-overlay is-tile' + (t.capTop ? ' cap-top' : ''));
    a.href = row.h;
    a.setAttribute('data-row', String(row.i));
    a.setAttribute('aria-label', t.name);
    var pic = el('span', 'pcard-pic');
    var img = el('img');
    img.src = row.t;
    img.alt = '';
    img.width = t.size[0];
    img.height = t.size[1];
    if (!eager) img.loading = 'lazy';
    if (t.focus) img.style.objectPosition = t.focus;
    pic.appendChild(img);
    if (t.badges.length) {
      var marks = el('span', 'pcard-badges');
      marks.setAttribute('aria-hidden', 'true');
      t.badges.forEach(function (b) {
        var badge = el('span', 'pcard-badge');
        var drawn = icons[b.icon];
        if (drawn) badge.appendChild(drawn.cloneNode(true));
        badge.appendChild(el('span', 'pcard-badge-words', b.label));
        marks.appendChild(badge);
      });
      pic.appendChild(marks);
    }
    a.appendChild(pic);
    var body = el('span', 'pcard-body');
    body.setAttribute('aria-hidden', 'true');
    body.appendChild(el('span', 'pcard-title', t.caption));
    if (t.date) body.appendChild(el('span', 'pcard-sub', t.date));
    a.appendChild(body);
    li.appendChild(a);
    return li;
  }

  /* Join the wall's small groups under one heading (`joinGroups`) and even
   * the column ends of each stretch (`wallEven`), for the columns the wall
   * has at its width now. */
  function evenWall(list, more) {
    var cols = window.getComputedStyle(list).gridTemplateColumns.split(' ').filter(Boolean).length;
    var heads = [], runs = [[]];
    Array.prototype.forEach.call(list.children, function (li) {
      if (li.classList.contains('index-group')) {
        var name = li.querySelector('.index-group-name');
        var count = li.querySelector('.index-group-count');
        if (!li.hasAttribute('data-label')) {
          li.setAttribute('data-label', name ? name.textContent : '');
          li.setAttribute('data-count', count ? count.textContent : '');
        }
        heads.push(li);
        runs.push([]);
      } else if (li.hasAttribute('data-span')) runs[runs.length - 1].push(li);
    });
    // Tiles before the first heading (none in practice) stand as their own stretch.
    var stretches = [runs[0]];
    if (heads.length) {
      var groups = heads.map(function (li, n) {
        return { label: li.getAttribute('data-label'), count: runs[n + 1].length };
      });
      joinGroups(groups, cols).forEach(function (run) {
        var first = heads[run.from];
        first.hidden = false;
        first.querySelector('.index-group-name').textContent = run.label;
        first.querySelector('.index-group-count').textContent =
          run.from === run.to ? first.getAttribute('data-count') : run.count.toLocaleString();
        var tiles = [];
        for (var n = run.from; n <= run.to; n++) {
          if (n > run.from) heads[n].hidden = true;
          tiles = tiles.concat(runs[n + 1]);
        }
        stretches.push(tiles);
      });
    }
    stretches.forEach(function (run, n) {
      var spans = run.map(function (li) { return parseInt(li.getAttribute('data-span'), 10) || 1; });
      // The last stretch goes on when more photos are still to come.
      var extra = n === stretches.length - 1 && more ? spans.map(function () { return 0; })
        : wallEven(spans, cols);
      run.forEach(function (li, i) {
        li.style.setProperty('--span', String(spans[i] + extra[i]));
        li.classList.toggle('is-evened', extra[i] !== 0);
      });
    });
  }

  /* The address after #, with `changes` made: a new history entry, so the
   * Back button undoes a change of place. */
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
        var key = pin.places.map(function (p) { return idOf(data.places[p].h); })
          .filter(Boolean).sort().join(',');
        var g = view.pins.append('g').attr('class', 'map-pin' + (state.place === key ? ' is-active' : ''))
          .attr('tabindex', 0).attr('role', 'button')
          .attr('aria-pressed', state.place === key ? 'true' : 'false')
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
          var all = el('button', 'ctl', 'Every place');
          all.type = 'button';
          all.addEventListener('click', function () { go(index, { place: '' }); });
          note.appendChild(all);
        }
        if (tally.none) {
          var none = el('button', 'ctl', 'Not on the map ' + tally.none);
          none.type = 'button';
          none.setAttribute('aria-pressed', state.place === 'none' ? 'true' : 'false');
          none.addEventListener('click', function () { go(index, { place: state.place === 'none' ? '' : 'none' }); });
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
    var kind = root.getAttribute('data-gallery-kind') || '';
    var rows = numbered(data.items);
    var cfg = galleryConfig();
    var current = rows;
    var grid = root.querySelector('[data-index-list]');
    var moreEl = root.querySelector('[data-index-more]');
    var icons = {};
    var holder = root.querySelector('template[data-gallery-icons]');
    if (holder && holder.content) {
      Array.prototype.forEach.call(holder.content.querySelectorAll('[data-icon]'), function (n) {
        icons[n.getAttribute('data-icon')] = n.firstElementChild;
      });
    }
    var drawn = 0;
    cfg.render = function (row) { drawn += 1; return tileOf(row, kind, icons, drawn <= EAGER); };
    cfg.after = function (state, list) {
      current = list;
      drawn = 0;
      evenWall(grid, moreEl && !moreEl.hidden);
    };
    var view = index.lister(root, rows, cfg);
    index.bindPickers(root);

    // Even the wall again when the window's width changes its columns.
    var cols = 0;
    var resized = null;
    window.addEventListener('resize', function () {
      clearTimeout(resized);
      resized = setTimeout(function () {
        var now = window.getComputedStyle(grid).gridTemplateColumns.split(' ').length;
        if (now !== cols) { cols = now; evenWall(grid, moreEl && !moreEl.hidden); }
      }, 150);
    });
    cols = window.getComputedStyle(grid).gridTemplateColumns.split(' ').length;

    // The rows for the map: the filters she chose, except the place.
    function listed(withoutPlace) {
      if (!withoutPlace) return current;
      var state = view.view.get();
      delete state.place;
      return index.select(rows, state, cfg);
    }

    // A tile opens in the photo pop-up, through the photos as listed.
    grid.addEventListener('click', function (ev) {
      var a = ev.target.closest && ev.target.closest('a[data-row]');
      if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button || !window.FhaPopup) return;
      var i = parseInt(a.getAttribute('data-row'), 10);
      var at = -1;
      current.some(function (row, n) { if (row.i === i) { at = n; return true; } return false; });
      if (at < 0) return;
      ev.preventDefault();
      window.FhaPopup.open(function () { return current.map(popupItem); }, at, a, {
        title: root.getAttribute('data-gallery-title') || '',
        gallery: root.getAttribute('data-gallery') || '',
        by: orderKey(view.view.get(), index.hashOf)
      });
    });

    var map = mapView(root, data, index, listed);
    var mapBox = root.querySelector('[data-gallery-map]');
    var viewSwitch = root.querySelector('[data-switch="view"]');
    function showView() {
      var state = view.view.get();
      var onMap = state.view === 'map' && !!map;
      if (mapBox) mapBox.hidden = !onMap;
      root.querySelectorAll('[data-gallery-unplaced]').forEach(function (n) { n.hidden = !onMap; });
      if (onMap) map.draw();
    }
    function showViews() {
      if (viewSwitch) viewSwitch.hidden = !map;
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
    window.addEventListener('hashchange', showView);
    showView();
  }

  if (window.FhaIndex && window.FhaIndex.pages) window.FhaIndex.pages.gallery = setup;
})();
