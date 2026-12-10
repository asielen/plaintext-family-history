/* fha-photo.js: a photo's own page (photos/photo-*.html), on top of the
 * viewer (vendor/fha-viewer.js), which shows the versions, zooms and draws
 * the face boxes.
 *
 * The page is complete without this file. It adds two things:
 *
 *   - Previous and Next photo: the page lists every gallery the photo is
 *     in, with the photos either side of it there. The address's `#in=`
 *     names the gallery the reader came from (the pop-up, and these links,
 *     carry it), so Previous and Next step through that gallery; with none,
 *     the page's own choice stays (its first album, else its first
 *     gallery).
 *     When the reader came from a filtered or re-sorted gallery, the
 *     address also carries her choices (`&by=decade%3D1880`, from the
 *     pop-up): this file then loads that gallery's data file with the
 *     gallery's own filters (vendor/fha-index.js, vendor/fha-gallery.js)
 *     and steps through the photos exactly as the gallery showed them.
 *   - What is written on it: the block of the side in view is lit, and
 *     choosing a side under "Written on it" shows it in the picture above.
 *
 * Nothing is fetched or stored. Also loadable from node (module.exports),
 * so the build's tests can check which gallery the address picks. */
(function () {
  'use strict';

  /* The gallery the address names (`#in=album-...`), else the first. */
  function pickTrail(trails, hash) {
    var m = /(?:^#|&)in=([^&]+)/.exec(hash || '');
    var want = m ? decodeURIComponent(m[1]) : '';
    for (var i = 0; i < trails.length; i++) {
      if (trails[i].id === want) return trails[i];
    }
    return trails[0] || null;
  }

  /* The gallery choices the address carries (`by=`), as text, or ''. */
  function orderOf(hash) {
    var m = /(?:^#|&)by=([^&]*)/.exec(hash || '');
    if (!m) return '';
    try { return decodeURIComponent(m[1]); } catch (e) { return ''; }
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { pickTrail: pickTrail, orderOf: orderOf };
    return;
  }

  /* Load the scripts at `srcs` one after another, then run `done`. */
  function load(srcs, done) {
    if (!srcs.length) { done(); return; }
    var s = document.createElement('script');
    s.src = srcs[0];
    s.onload = function () { load(srcs.slice(1), done); };
    document.head.appendChild(s);
  }

  /* Previous and Next through the gallery as the reader had it filtered
   * and sorted (`by=` in the address). */
  function ordered(nav, t, by) {
    var base = t.href.replace(/galleries\/[^/]*$/, '');
    var need = [];
    if (!window.FHA_GALLERY) need.push(base + 'data/gallery-' + t.id + '.js');
    if (!window.FhaIndex || !window.FhaIndex.select) need.push(base + 'vendor/fha-index.js');
    if (!window.FhaGallery) need.push(base + 'vendor/fha-gallery.js');
    load(need, function () {
      var idx = window.FhaIndex, gal = window.FhaGallery, data = window.FHA_GALLERY;
      if (!idx || !gal || !data || !data.items) return;
      var page = window.location.pathname.split('/').pop();
      var got = gal.trailOf(gal.numbered(data.items), idx.parseHash(by), gal.galleryConfig(),
                            idx.select, page);
      if (!got) return;
      var tail = '#in=' + encodeURIComponent(t.id) + '&by=' + encodeURIComponent(by);
      var prev = nav.querySelector('[data-trail-prev]');
      var next = nav.querySelector('[data-trail-next]');
      var gallery = nav.querySelector('[data-trail-gallery]');
      var where = nav.querySelector('[data-trail-at]');
      if (prev) { prev.hidden = !got.prev; if (got.prev) prev.href = got.prev + tail; }
      if (next) { next.hidden = !got.next; if (got.next) next.href = got.next + tail; }
      if (gallery) gallery.href = t.href + '#' + by;
      if (where) where.textContent = got.at + ' of ' + got.count;
    });
  }

  function trail(page) {
    var nav = page.querySelector('[data-photo-trail]');
    var data = page.querySelector('[data-photo-trails]');
    if (!nav || !data) return;
    var trails;
    try { trails = JSON.parse(data.textContent); } catch (e) { return; }
    var t = pickTrail(trails, window.location.hash);
    if (!t) return;
    var prev = nav.querySelector('[data-trail-prev]');
    var next = nav.querySelector('[data-trail-next]');
    var gallery = nav.querySelector('[data-trail-gallery]');
    var where = nav.querySelector('[data-trail-at]');
    if (prev) { prev.hidden = !t.prev; if (t.prev) prev.href = t.prev; }
    if (next) { next.hidden = !t.next; if (t.next) next.href = t.next; }
    if (gallery) { gallery.textContent = t.title; gallery.href = t.href; }
    if (where) where.textContent = t.at + ' of ' + t.count;
    nav.setAttribute('aria-label', 'Other photos in ' + t.title);
    var by = orderOf(window.location.hash);
    if (by) ordered(nav, t, by);
  }

  function written(page) {
    var root = page.querySelector('[data-viewer]');
    var blocks = Array.prototype.slice.call(page.querySelectorAll('[data-written-for]'));
    function lit(index) {
      blocks.forEach(function (b) {
        var on = (' ' + b.getAttribute('data-written-for') + ' ').indexOf(' ' + index + ' ') >= 0;
        b.classList.toggle('is-lit', on);
      });
    }
    if (!root) return;
    root.addEventListener('fha:viewer', function (ev) { lit(ev.detail.index); });
    lit(1);
    // A side's name under "Written on it" is a `data-viewer-show` link:
    // the viewer shows that side.
  }

  function setup(page) {
    trail(page);
    written(page);
  }

  function start() {
    document.querySelectorAll('[data-photo-page]').forEach(setup);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
  window.addEventListener('hashchange', function () {
    document.querySelectorAll('[data-photo-page]').forEach(trail);
  });
})();
