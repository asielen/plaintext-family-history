/* fha-gallery.js: a photo gallery of the family site (galleries/*.html).
 *
 * A person, place or event may have hundreds of photos, so the gallery page
 * holds only its first 60 tiles; the whole list is the gallery's own data
 * file (data/gallery-{id}.js, window.FHA_GALLERY), written by fha site with
 * one entry per physical photo:
 *   h  the photo's own page      t  its small picture
 *   c  its caption               y  its year, d its decade (when dated)
 *   a  the albums it is in       n  "Front + back", "4 versions"
 *
 * This file adds, on top of the page: filters by album and by decade, a
 * sort (oldest first, newest first, by album), the tile size (small,
 * medium, large: one small picture drawn at three sizes) and "Show 60
 * more". The filters, the sort and the paging are the index pages' lister
 * (vendor/fha-index.js), so the gallery keeps what she chose after the # in
 * the address like every index. Tiles are built with text nodes only.
 *
 * Nothing is fetched or stored. Also loadable from node (module.exports),
 * so the build's tests can check the filters and the sort. */
(function () {
  'use strict';

  function yearOf(row, none) {
    var y = parseInt(row.y, 10);
    return isNaN(y) ? none : y;
  }

  function firstAlbum(row) {
    return (row.a && row.a[0]) || '';
  }

  /* The lister's settings for a gallery: its filters, sorts and headings.
   * `row.i` is the row's place in the data file (oldest first), the tie
   * break that keeps one order on every reload. */
  function galleryConfig() {
    return {
      filters: {
        album: function (row, v) { return !!row.a && row.a.indexOf(v) >= 0; },
        decade: function (row, v) {
          return v === 'undated' ? row.d === undefined : String(row.d) === v;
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

  if (typeof module === 'object' && module.exports) {
    module.exports = { galleryConfig: galleryConfig, numbered: numbered };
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
    var img = el('img');
    img.src = row.t;
    img.alt = row.c || 'Photo';
    img.width = 160;
    img.height = 160;
    img.loading = 'lazy';
    a.appendChild(img);
    li.appendChild(a);
    if (row.n) li.appendChild(el('span', 'tile-note', row.n));
    li.appendChild(el('span', 'tile-caption', [row.c, row.y].filter(Boolean).join(', ')));
    return li;
  }

  function setup(root) {
    var data = window.FHA_GALLERY;
    var index = window.FhaIndex;
    if (!data || !data.items || !index || !index.lister) return;
    var cfg = galleryConfig();
    cfg.render = tile;
    index.lister(root, numbered(data.items), cfg);

    // The tile size: one small picture, drawn at three sizes. Kept after
    // the # like the filters, so a bookmark keeps it.
    var grid = root.querySelector('[data-index-list]');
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
    window.addEventListener('hashchange', showSize);
    showSize();
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.gallery-page[data-gallery]').forEach(setup);
  });
})();
