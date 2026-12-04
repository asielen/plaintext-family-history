/* fha-photo.js: a photo's own page (photos/photo-*.html).
 *
 * The page is complete without this file: every version is a link to its
 * picture, and the "Face tags" box shows and hides the face boxes with no
 * script. This file adds three things on top:
 *
 *   - Versions: clicking Front, Back, Restored or Cropped shows that
 *     version in the large picture, with its own face boxes, and points
 *     "Full size" at it. "View the back" does the same for the back.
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

  if (typeof module === 'object' && module.exports) {
    module.exports = { nextZoom: nextZoom, STEPS: STEPS };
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
      return true;
    }

    page.querySelectorAll('[data-show-version]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        if (showVersion(a.getAttribute('data-show-version'))) {
          ev.preventDefault();
          if (viewport && viewport.scrollIntoView && a.closest('.photo-back')) {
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
