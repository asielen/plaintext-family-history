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

  if (typeof module === 'object' && module.exports) {
    module.exports = { pickTrail: pickTrail };
    return;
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
