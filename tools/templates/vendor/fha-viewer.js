/* fha-viewer.js: the picture viewer (tools/templates/_viewer.html).
 *
 * A picture on a dark table, with its tools on it, arrows at its edges and
 * a strip of its versions (or a record's pages) along the bottom. The page
 * is complete without this file: the first picture shows, the strip is
 * links to each picture, and every part marked for one version shows with
 * its name. This file adds, for every [data-viewer] root on the page:
 *
 *   - Stepping: the arrows, the strip and the left and right arrow keys
 *     show one item at a time; the chip says which ("Back · 3 of 3"); the
 *     full-size button opens the one in view; every part of the root marked
 *     `data-viewer-for="1 3"` shows only while item 1 or 3 is in view.
 *     The root hears `fha:viewer` (detail {index, label}) on each change.
 *   - Zoom: the zoom buttons, the + and - keys (0 fits it back), the mouse
 *     wheel with Ctrl (or Cmd) held, and two fingers on a phone. Zoomed in,
 *     the picture moves by dragging, by one finger or by the scroll bars;
 *     a plain wheel or swipe scrolls the page as always, so the viewer
 *     never holds the page still.
 *   - Faces: boxes drawn over the picture as fractions of it, each name
 *     placed where it covers no face and no other name (below the box
 *     first, then above, then to the side). The face-tag button hides
 *     them; pointing at a face, or at a name in the root's list
 *     (`data-face`), still shows that one and lights its name.
 *
 * `window.FhaViewer.setup(root)` runs one more root added later. Nothing
 * is fetched or stored. Also loadable from node (module.exports), so the
 * build's tests can check the zoom steps and the label places. */
(function () {
  'use strict';

  var STEPS = [1, 1.5, 2, 3, 4, 6];
  var MAX = STEPS[STEPS.length - 1];
  var GAP = 3;   // pixels between a face's box and its name

  /* The next zoom step from `current` in direction `dir` (+1 in, -1 out),
   * held between the smallest and the largest; `current` may sit between
   * steps after a pinch. */
  function nextZoom(current, dir) {
    var i;
    if (dir > 0) {
      for (i = 0; i < STEPS.length; i++) if (STEPS[i] > current + 0.001) return STEPS[i];
      return MAX;
    }
    for (i = STEPS.length - 1; i >= 0; i--) if (STEPS[i] < current - 0.001) return STEPS[i];
    return 1;
  }

  function clampZoom(z) { return Math.max(1, Math.min(MAX, z)); }

  /* Does a `data-viewer-for` list ("1 3") hold item `index`? */
  function owns(list, index) {
    return (' ' + list + ' ').indexOf(' ' + index + ' ') >= 0;
  }

  function overlap(a, b) {
    var w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    var h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }

  /* Where each face's name goes, on a picture `width` by `height` pixels.
   * `faces` are {x, y, w, h, lw, lh}: the box and the name's size. Each
   * name tries below its box, above it, then right and left, and takes the
   * first place that covers no face, no name already placed, and stays on
   * the picture; failing all, the place that covers least. Returns
   * [{side, x, y}], the name's corner on the picture. */
  function placeLabels(faces, width, height) {
    var placed = [];
    return faces.map(function (f, n) {
      var cx = f.x + f.w / 2, cy = f.y + f.h / 2;
      function along(x) { return Math.max(0, Math.min(width - f.lw, x)); }
      var tries = [
        { side: 'below', x: along(cx - f.lw / 2), y: f.y + f.h + GAP },
        { side: 'above', x: along(cx - f.lw / 2), y: f.y - GAP - f.lh },
        { side: 'right', x: f.x + f.w + GAP, y: cy - f.lh / 2 },
        { side: 'left', x: f.x - GAP - f.lw, y: cy - f.lh / 2 }
      ];
      var best = null;
      tries.forEach(function (t) {
        var r = { x: t.x, y: t.y, w: f.lw, h: f.lh };
        var cost = 0;
        faces.forEach(function (o, m) { if (m !== n) cost += overlap(r, o); });
        placed.forEach(function (p) { cost += overlap(r, p); });
        var out = Math.max(0, -r.x) + Math.max(0, r.x + r.w - width) +
                  Math.max(0, -r.y) + Math.max(0, r.y + r.h - height);
        cost += out * (r.h + r.w);
        if (!best || cost < best.cost) best = { side: t.side, x: t.x, y: t.y, cost: cost };
      });
      placed.push({ x: best.x, y: best.y, w: f.lw, h: f.lh });
      return { side: best.side, x: best.x, y: best.y };
    });
  }

  if (typeof module === 'object' && module.exports) {
    module.exports = { nextZoom: nextZoom, clampZoom: clampZoom, owns: owns,
                       placeLabels: placeLabels, STEPS: STEPS };
    return;
  }

  function setup(root) {
    if (root.__fhaViewer) return root.__fhaViewer;
    var items = Array.prototype.slice.call(root.querySelectorAll('[data-viewer-item]'));
    if (!items.length) return null;
    var viewport = root.querySelector('[data-viewer-viewport]');
    var chip = root.querySelector('[data-viewer-chip]');
    var full = root.querySelector('[data-viewer-full]');
    var facesButton = root.querySelector('[data-viewer-faces]');
    var zoomButtons = Array.prototype.slice.call(root.querySelectorAll('[data-viewer-zoom]'));
    var arrows = Array.prototype.slice.call(root.querySelectorAll('[data-viewer-step]'));
    var count = items.length;
    var at = 1;
    var zoom = 1;
    root.setAttribute('data-viewer-on', '');

    function current() { return items[at - 1]; }
    function img() { return current().querySelector('img'); }
    function label(i) { return items[i - 1].getAttribute('data-label') || String(i); }

    // The tools that need script show now; the full-size link needed none.
    zoomButtons.concat(arrows).forEach(function (b) { b.hidden = false; });
    if (facesButton) facesButton.hidden = false;

    /* Each name where it covers no face and no other name. */
    function layoutFaces() {
      var item = current();
      var frame = item.querySelector('.ws-frame');
      var boxes = Array.prototype.slice.call(item.querySelectorAll('.face-box'));
      if (!frame || !boxes.length || !frame.clientWidth) return;
      var faces = boxes.map(function (b) {
        var name = b.querySelector('.face-name');
        return { x: b.offsetLeft, y: b.offsetTop, w: b.offsetWidth, h: b.offsetHeight,
                 lw: name ? name.offsetWidth : 0, lh: name ? name.offsetHeight : 0 };
      });
      placeLabels(faces, frame.clientWidth, frame.clientHeight).forEach(function (p, n) {
        var name = boxes[n].querySelector('.face-name');
        if (!name) return;
        name.style.left = Math.round(p.x - faces[n].x) + 'px';
        name.style.top = Math.round(p.y - faces[n].y) + 'px';
        name.setAttribute('data-side', p.side);
      });
    }

    function setTools() {
      zoomButtons.forEach(function (b) {
        var what = b.getAttribute('data-viewer-zoom');
        b.disabled = what === 'in' ? zoom >= MAX : zoom <= 1;
      });
      arrows.forEach(function (b) {
        var d = parseInt(b.getAttribute('data-viewer-step'), 10);
        b.disabled = (d < 0 && at <= 1) || (d > 0 && at >= count);
      });
    }

    /* Zoom to `z`, keeping the point (`px`, `py`, on the screen) still. */
    function setZoom(z, px, py) {
      z = clampZoom(z);
      var picture = img();
      if (!picture || !viewport) return;
      if (!picture.naturalWidth) {
        picture.addEventListener('load', function again() {
          picture.removeEventListener('load', again);
          setZoom(z, px, py);
        });
        return;
      }
      var box = viewport.getBoundingClientRect();
      if (px === undefined) { px = box.left + box.width / 2; py = box.top + box.height / 2; }
      var before = picture.getBoundingClientRect();
      var fx = before.width ? (px - before.left) / before.width : 0.5;
      var fy = before.height ? (py - before.top) / before.height : 0.5;
      zoom = z;
      if (z <= 1) {
        picture.style.width = '';
        viewport.classList.remove('is-zoomed');
      } else {
        if (!viewport.classList.contains('is-zoomed')) {
          // The width it fits at, measured before the size is let go.
          picture.setAttribute('data-fit', String(before.width));
        }
        var fit = parseFloat(picture.getAttribute('data-fit')) || before.width;
        viewport.classList.add('is-zoomed');
        picture.style.width = Math.round(fit * z) + 'px';
        var after = picture.getBoundingClientRect();
        viewport.scrollLeft += (after.left + fx * after.width) - px;
        viewport.scrollTop += (after.top + fy * after.height) - py;
      }
      setTools();
      layoutFaces();
    }

    function show(index) {
      index = Math.max(1, Math.min(count, index));
      if (zoom !== 1) setZoom(1);
      at = index;
      items.forEach(function (it, n) { it.hidden = n !== at - 1; });
      root.querySelectorAll('[data-viewer-for]').forEach(function (el) {
        el.hidden = !owns(el.getAttribute('data-viewer-for'), at);
      });
      root.querySelectorAll('[data-viewer-show]').forEach(function (a) {
        if (a.getAttribute('data-viewer-show') === String(at)) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
      if (chip) chip.textContent = label(at) + ' · ' + at + ' of ' + count;
      if (full) full.href = img().getAttribute('src');
      setTools();
      var picture = img();
      if (picture.complete) layoutFaces();
      else picture.addEventListener('load', layoutFaces);
      var ev;
      try {
        ev = new CustomEvent('fha:viewer', { detail: { index: at, label: label(at) } });
      } catch (e) {
        ev = document.createEvent('CustomEvent');
        ev.initCustomEvent('fha:viewer', false, false, { index: at, label: label(at) });
      }
      root.dispatchEvent(ev);
    }

    arrows.forEach(function (b) {
      b.addEventListener('click', function () {
        show(at + parseInt(b.getAttribute('data-viewer-step'), 10));
      });
    });
    root.querySelectorAll('[data-viewer-show]').forEach(function (a) {
      a.addEventListener('click', function (ev) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button) return;
        ev.preventDefault();
        show(parseInt(a.getAttribute('data-viewer-show'), 10));
      });
    });
    zoomButtons.forEach(function (b) {
      b.addEventListener('click', function () {
        var what = b.getAttribute('data-viewer-zoom');
        setZoom(what === 'fit' ? 1 : nextZoom(zoom, what === 'in' ? 1 : -1));
      });
    });
    if (facesButton) {
      facesButton.addEventListener('click', function () {
        var on = facesButton.getAttribute('aria-pressed') !== 'true';
        facesButton.setAttribute('aria-pressed', on ? 'true' : 'false');
        facesButton.setAttribute('title', on ? 'Face tags: shown' : 'Face tags: hidden');
        root.classList.toggle('faces-off', !on);
      });
    }

    // Keys: anywhere in the viewer, never while typing.
    root.addEventListener('keydown', function (ev) {
      var t = ev.target;
      if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
      if (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
      if (ev.key === '+' || ev.key === '=') { ev.preventDefault(); setZoom(nextZoom(zoom, 1)); }
      else if (ev.key === '-' || ev.key === '_') { ev.preventDefault(); setZoom(nextZoom(zoom, -1)); }
      else if (ev.key === '0') { ev.preventDefault(); setZoom(1); }
      else if ((ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') && zoom === 1 && count > 1) {
        ev.preventDefault();
        show(at + (ev.key === 'ArrowLeft' ? -1 : 1));
      }
    });

    if (viewport) {
      // The wheel zooms only with Ctrl or Cmd held; otherwise it scrolls.
      viewport.addEventListener('wheel', function (ev) {
        if (!ev.ctrlKey && !ev.metaKey) return;
        ev.preventDefault();
        setZoom(zoom * Math.exp(-ev.deltaY * 0.0025), ev.clientX, ev.clientY);
      }, { passive: false });

      // Two fingers zoom; one finger, or the mouse, moves a zoomed picture.
      var pointers = {};
      var pinch = null, drag = null;
      function list() { return Object.keys(pointers).map(function (k) { return pointers[k]; }); }
      function spread(ps) { return Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y); }
      viewport.addEventListener('pointerdown', function (ev) {
        pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
        var ps = list();
        if (ps.length === 2) {
          pinch = { d: spread(ps), z: zoom };
          drag = null;
        } else if (ps.length === 1 && zoom > 1 && ev.pointerType === 'mouse' && ev.button === 0) {
          drag = { x: ev.clientX, y: ev.clientY, l: viewport.scrollLeft, t: viewport.scrollTop };
          viewport.classList.add('is-dragging');
          if (viewport.setPointerCapture) viewport.setPointerCapture(ev.pointerId);
          ev.preventDefault();
        }
      });
      viewport.addEventListener('pointermove', function (ev) {
        if (!pointers[ev.pointerId]) return;
        pointers[ev.pointerId] = { x: ev.clientX, y: ev.clientY };
        var ps = list();
        if (pinch && ps.length === 2) {
          var d = spread(ps);
          if (pinch.d > 0) {
            setZoom(pinch.z * d / pinch.d, (ps[0].x + ps[1].x) / 2, (ps[0].y + ps[1].y) / 2);
          }
        } else if (drag) {
          viewport.scrollLeft = drag.l - (ev.clientX - drag.x);
          viewport.scrollTop = drag.t - (ev.clientY - drag.y);
        }
      });
      function end(ev) {
        delete pointers[ev.pointerId];
        if (list().length < 2) pinch = null;
        if (drag) { drag = null; viewport.classList.remove('is-dragging'); }
      }
      viewport.addEventListener('pointerup', end);
      viewport.addEventListener('pointercancel', end);
      viewport.addEventListener('pointerleave', function (ev) { if (ev.pointerType === 'mouse') end(ev); });
    }

    // A face and its name light up together, tags on or off.
    function light(face, on) {
      root.querySelectorAll('[data-face]').forEach(function (el) {
        if (el.getAttribute('data-face') === face) el.classList.toggle('is-lit', on);
      });
    }
    root.querySelectorAll('[data-face]').forEach(function (el) {
      var face = el.getAttribute('data-face');
      el.addEventListener('mouseenter', function () { light(face, true); });
      el.addEventListener('mouseleave', function () { light(face, false); });
      el.addEventListener('focusin', function () { light(face, true); });
      el.addEventListener('focusout', function () { light(face, false); });
    });

    var resizing = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizing);
      resizing = setTimeout(function () {
        if (zoom !== 1) setZoom(1);
        layoutFaces();
      }, 120);
    });

    show(1);
    var api = { show: show, zoom: setZoom, at: function () { return at; } };
    root.__fhaViewer = api;
    return api;
  }

  window.FhaViewer = { setup: setup };
  function start() { document.querySelectorAll('[data-viewer]').forEach(setup); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
