/* fha-photo.js: a photo's own page (photos/photo-*.html).
 *
 * The page is complete without this file: every version is a link to its
 * picture, and the "Face tags" box shows and hides the face boxes with no
 * script. This file adds three things on top:
 *
 *   - Versions: clicking Front, Back, Restored or Cropped shows that
 *     version in the large picture, with its own face boxes, and points
 *     "Full size" at it. "View this side" under "Written on it" does the
 *     same; the caption follows the version shown, and its writing is lit.
 *   - Zoom: "Zoom in" and "Zoom out" make the picture larger or smaller
 *     inside its frame (the frame scrolls); the face boxes grow with it,
 *     since they are drawn as fractions of the picture.
 *   - Faces: pointing at a name in "People in this photo" outlines that
 *     face, and pointing at a face outlines the name.
 *
 * Nothing is fetched or stored. Also loadable from node (module.exports),
 * so the build's tests can check the zoom steps. */
(function () {
  'use strict';

  var STEPS = [1, 1.5, 2, 3, 4];

  /* The next zoom step from `current` in direction `dir` (+1 in, -1 out),
   * held between the smallest and the largest step. */
  function nextZoom(current, dir) {
    var at = STEPS.indexOf(current);
    if (at < 0) at = 0;
    return STEPS[Math.max(0, Math.min(STEPS.length - 1, at + dir))];
  }

  /* Which caption lines to show under version `index`, given each line's
   * versions ("1 3"): every line that belongs to it (two photos on one scan
   * have two), none when none does; a photo with one line always shows it. */
  function shownCaptions(fors, index) {
    if (fors.length < 2) return fors.map(function () { return true; });
    return fors.map(function (f) { return (' ' + f + ' ').indexOf(' ' + index + ' ') >= 0; });
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { nextZoom: nextZoom, shownCaptions: shownCaptions, STEPS: STEPS };
    return;
  }

  function setup(page) {
    var viewport = page.querySelector('[data-photo-viewport]');
    var full = page.querySelector('[data-full-size]');
    var zoom = 1;

    function shown() {
      return page.querySelector('.photo-version:not([hidden])');
    }

    function applyZoom() {
      var version = shown();
      if (!version || !viewport) return;
      var img = version.querySelector('img');
      if (zoom === 1 || !img.naturalWidth) {
        img.style.width = '';
        viewport.classList.remove('is-zoomed');
      } else {
        // The picture as it fits the page, times the zoom.
        var fit = Math.min(viewport.clientWidth, img.naturalWidth);
        img.style.width = Math.round(fit * zoom) + 'px';
        viewport.classList.add('is-zoomed');
      }
    }

    function showVersion(index) {
      var target = page.querySelector('.photo-version[data-version="' + index + '"]');
      if (!target) return false;
      page.querySelectorAll('.photo-version').forEach(function (v) {
        v.hidden = v !== target;
      });
      page.querySelectorAll('.photo-versions [data-show-version]').forEach(function (a) {
        if (a.getAttribute('data-show-version') === String(index)) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
      if (full) full.href = target.querySelector('img').getAttribute('src');
      zoom = 1;
      applyZoom();
      showWords(String(index));
      return true;
    }

    /* The caption line of the version on screen (a back shows its own
     * print's line; the page says which line goes with which version), or
     * none; and its block under "Written on it" lit, or a word that nothing
     * is written on this side. */
    var captions = Array.prototype.slice.call(page.querySelectorAll('[data-caption-for]'));
    var written = Array.prototype.slice.call(page.querySelectorAll('[data-written-for]'));
    var none = page.querySelector('[data-written-none]');
    function owns(el, attr, index) {
      return (' ' + el.getAttribute(attr) + ' ').indexOf(' ' + index + ' ') >= 0;
    }
    var fors = captions.map(function (c) { return c.getAttribute('data-caption-for'); });
    function showWords(index) {
      var show = shownCaptions(fors, index);
      captions.forEach(function (c, n) { c.hidden = !show[n]; });
      var lit = false;
      written.forEach(function (w) {
        var on = owns(w, 'data-written-for', index);
        w.classList.toggle('is-lit', on);
        lit = lit || on;
      });
      // A page's words are its caption: it is not "nothing written".
      var ownLine = fors.length > 1 && show.some(Boolean);
      if (none) none.hidden = lit || ownLine || index === '1';
    }
    showWords('1');

    page.querySelectorAll('[data-show-version]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        if (showVersion(a.getAttribute('data-show-version'))) {
          ev.preventDefault();
          if (viewport && viewport.scrollIntoView && a.closest('[data-written]')) {
            viewport.scrollIntoView({ block: 'nearest' });
          }
        }
      });
    });

    page.querySelectorAll('[data-zoom]').forEach(function (button) {
      button.addEventListener('click', function () {
        zoom = nextZoom(zoom, button.getAttribute('data-zoom') === 'in' ? 1 : -1);
        applyZoom();
      });
    });
    page.querySelectorAll('[data-zoom-tools]').forEach(function (t) { t.hidden = false; });

    // A face and its name light up together.
    function light(face, on) {
      page.querySelectorAll('[data-face]').forEach(function (el) {
        if (el.getAttribute('data-face') === face) el.classList.toggle('is-lit', on);
      });
    }
    page.querySelectorAll('[data-face]').forEach(function (el) {
      var face = el.getAttribute('data-face');
      el.addEventListener('mouseenter', function () { light(face, true); });
      el.addEventListener('mouseleave', function () { light(face, false); });
      el.addEventListener('focusin', function () { light(face, true); });
      el.addEventListener('focusout', function () { light(face, false); });
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('[data-photo-page]').forEach(setup);
  });
})();
