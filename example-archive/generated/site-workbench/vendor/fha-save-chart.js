/* fha-save-chart.js: "Save this chart" for the family charts on the site.
 *
 * For a relative who wants the family chart on paper or in an email: under a
 * chart there are two buttons, one that saves a picture (PNG) and one that
 * saves a drawing (SVG) that stays sharp at poster size. The saved file is
 * a copy of the chart as the page shows it (a private card stays "Private"),
 * with the links, page data and pictures of people left out. Nothing is
 * fetched, stored or sent; the file is made in the browser and downloaded.
 *
 * Page contract: the chart's root <svg> carries data-fha-chart="{name}" and a
 * <div class="chart-save" data-for="{name}"> sits under it. The buttons look
 * the chart up when clicked, so a chart drawn later (the descendant explorer)
 * works too. The chart's full size comes from data-fha-viewbox (the static
 * charts, set by fha-tree.js's wrapStatic) or data-fha-save-viewbox (the
 * explorer), so a chart zoomed on screen still saves whole.
 *
 * Approach adapted from topola-viewer, Apache License 2.0 (its
 * copyComputedStyles in src/chart/chart_export.ts): copy the computed styles
 * onto the copy, because the saved file cannot carry the site's stylesheet.
 * This code is written fresh for this site. */
(function (global) {
  'use strict';

  var SVGNS = 'http://www.w3.org/2000/svg';
  var XHTMLNS = 'http://www.w3.org/1999/xhtml';
  // The saved file is drawn in the screen's own letters: its font-family
  // is copied as computed. A file opened where the site's own font is not
  // installed falls back along the same list, to Helvetica or Arial.
  var CAPTION_FONT = "'Lato', 'Helvetica Neue', Arial, sans-serif";
  var BTN_PNG = 'Save as a picture (PNG)';
  var BTN_SVG = 'Save as a drawing (SVG)';
  var NO_PICS = 'Pictures of people are left out of the saved chart.';
  var FAILED = 'This browser would not make a picture of this chart. ' +
    'Try "Save as a drawing (SVG)", or print the page and choose Save as PDF.';

  // The computed styles that make a chart look the same outside the site.
  // (Reading document.styleSheets is not an option: Chrome blocks it for
  // file:// stylesheets.)
  var STYLE_PROPS = [
    'fill', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-dasharray', 'stroke-opacity',
    'stroke-linecap', 'opacity', 'visibility', 'font-family', 'font-size', 'font-weight',
    'font-style', 'letter-spacing', 'text-anchor', 'dominant-baseline', 'color',
    'background-color', 'border-top', 'border-right', 'border-bottom', 'border-left',
    'border-radius', 'padding', 'margin', 'display', 'text-decoration', 'text-align',
    'text-overflow', 'line-height', 'white-space', 'overflow', 'box-sizing',
    '-webkit-line-clamp', '-webkit-box-orient', 'flex-direction', 'align-items',
    'justify-content', 'gap'
  ];

  // The picture is made at least twice the size (and about 2400 px on its long side, so a small chart still prints sharp), but never past what a browser
  // canvas can hold (32767 px a side, 268,435,456 px in all).
  function pngScale(w, h) {
    if (!(w > 0 && h > 0)) return 1;
    var want = Math.max(2, 2400 / Math.max(w, h));   // sharp enough to print
    return Math.min(want, 32767 / w, 32767 / h, Math.sqrt(268435456 / (w * h)));
  }

  function viewBoxOf(live) {
    var raw = live.getAttribute('data-fha-viewbox') || live.getAttribute('data-fha-save-viewbox') ||
              live.getAttribute('viewBox') || '';
    var vb = raw.split(/\s+/).map(Number);
    if (vb.length !== 4 || vb.some(function (n) { return !isFinite(n); }) || vb[2] <= 0 || vb[3] <= 0) {
      return null;
    }
    return vb;
  }

  // Copy the computed styles from the live element onto its copy, walking
  // both trees side by side. Whatever the page hides (display: none) is
  // dropped from the copy, so the file shows what the page shows.
  function inlineStyles(live, copy, drop) {
    var cs = global.getComputedStyle(live);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') {
      drop.push(copy); return;   // what the page hides stays out of the file
    }
    var tag = (live.localName || '').toLowerCase();
    if (tag !== 'title' && tag !== 'desc' && tag !== 'defs' && tag !== 'style') {
      for (var i = 0; i < STYLE_PROPS.length; i++) {
        var p = STYLE_PROPS[i];
        var v = cs.getPropertyValue(p);
        if (v) copy.style.setProperty(p, v);
      }
      if (live.namespaceURI === XHTMLNS && cs.display !== 'inline') {
        copy.style.setProperty('width', cs.width);
        copy.style.setProperty('height', cs.height);
      }
    }
    var kids = live.children, copies = copy.children;
    for (var k = 0; k < kids.length && k < copies.length; k++) inlineStyles(kids[k], copies[k], drop);
  }

  // Links, pictures and page data stay out of the saved file. A link is
  // unwrapped (its text stays); a picture is removed (a file saved from
  // the site cannot load other files, and a drawn photo would block the PNG).
  function cleanCopy(root) {
    var all = Array.prototype.slice.call(root.querySelectorAll('*'));
    all.unshift(root);
    // Tooltips (<title>, <desc>), comments, scripts and styles are not part of
    // the picture; an id stays only where the drawing points at it (the fan's
    // curved names ride on paths by id).
    Array.prototype.slice.call(root.querySelectorAll('title, desc, script, style, metadata')).forEach(function (el) {
      if (el.parentNode) el.parentNode.removeChild(el);
    });
    (function stripComments(node) {
      Array.prototype.slice.call(node.childNodes).forEach(function (c) {
        if (c.nodeType === 8) node.removeChild(c);
        else if (c.nodeType === 1) stripComments(c);
      });
    })(root);
    var wanted = {};
    all.forEach(function (el) {
      var h = el.getAttribute('href') || el.getAttribute('xlink:href') || '';
      if (h.charAt(0) === '#') wanted[h.slice(1)] = true;
    });
    all.forEach(function (el) {
      Array.prototype.slice.call(el.attributes).forEach(function (a) {
        var n = a.name.toLowerCase();
        if (n.indexOf('data-') === 0 || n.indexOf('on') === 0 || n === 'aria-describedby' ||
            n === 'aria-labelledby' || n === 'tabindex' ||
            (el !== root && n === 'aria-label') ||
            (n === 'id' && !wanted[a.value]) ||
            ((n === 'href' || n === 'xlink:href') && a.value.charAt(0) !== '#')) {
          el.removeAttribute(a.name);
        }
      });
    });
    Array.prototype.slice.call(root.querySelectorAll('img, image')).forEach(function (el) {
      if (el.parentNode) el.parentNode.removeChild(el);
    });
    Array.prototype.slice.call(root.querySelectorAll('a')).forEach(function (el) {
      var parent = el.parentNode;
      if (!parent) return;
      while (el.firstChild) parent.insertBefore(el.firstChild, el);   // unwrap
      parent.removeChild(el);
    });
  }

  // The colour the chart is drawn on: the nearest box around it that has a
  // background of its own (the page's white sheet), so the saved picture
  // looks like the chart on the page rather than the grey around the sheet.
  function backgroundUnder(el, styleOf) {
    styleOf = styleOf || function (n) { return global.getComputedStyle(n); };
    for (var node = el; node && node.nodeType === 1; node = node.parentNode) {
      var bg = styleOf(node).backgroundColor;
      if (bg && bg !== 'transparent' && !/rgba\(.*,\s*0\)$/.test(bg)) return bg;
    }
    return '#ffffff';
  }

  function darkScreen() {
    return !!(global.matchMedia && global.matchMedia('(prefers-color-scheme: dark)').matches);
  }

  // Put the page in its light colours (styles.css, html:root[data-fha-light])
  // and return the function that takes it back out. A page already marked is
  // left as it is.
  function setLight(root) {
    if (!root || root.hasAttribute('data-fha-light')) return null;
    root.setAttribute('data-fha-light', '');
    return function () { root.removeAttribute('data-fha-light'); };
  }

  /* Lines under the saved chart (the Charts page passes its title and the
   * archive's name), so a picture sent on by email still says what it is
   * and where it came from: a band added below the drawing, its first line
   * in bold. A chart narrower than its lines (one person with no family on
   * file) is widened to hold them, the drawing centred in the wider sheet,
   * so no line is cut off at the edge. */
  function addCaption(copy, vb, lines) {
    lines = (lines || []).filter(function (s) { return s; });
    if (!lines.length) return vb;
    var size = Math.max(12, Math.min(18, vb[2] / 60));
    var gap = size * 1.5, top = vb[1] + vb[3] + size * 0.8;
    // A generous width per letter (bold, wide letters), so the line fits
    // in whatever font the file is opened with.
    var need = lines.reduce(function (most, line) { return Math.max(most, String(line).length * size * 0.62); }, 0) + 2 * size;
    if (need > vb[2]) vb = [vb[0] - (need - vb[2]) / 2, vb[1], need, vb[3]];
    lines.forEach(function (line, i) {
      var text = global.document.createElementNS(SVGNS, 'text');
      text.setAttribute('x', String(vb[0] + size));
      text.setAttribute('y', String(top + size + i * gap));
      text.setAttribute('font-family', CAPTION_FONT);
      text.setAttribute('font-size', String(i ? size * 0.85 : size));
      if (!i) text.setAttribute('font-weight', '700');
      text.setAttribute('fill', i ? '#555555' : '#1a1a1a');
      text.textContent = line;
      copy.appendChild(text);
    });
    return [vb[0], vb[1], vb[2], vb[3] + size * 0.8 + lines.length * gap + size * 0.5];
  }

  /* The box the reader picked on the Charts page (its red outline) is
   * the screen's state, not part of the chart: it is set aside while the
   * copy is made, so a saved picture carries no selection. Returns the
   * function that puts it back. */
  function setAsideSelection(live) {
    var picked = Array.prototype.slice.call(live.querySelectorAll('.chart-selected'));
    picked.forEach(function (n) { n.classList.remove('chart-selected'); });
    return function () { picked.forEach(function (n) { n.classList.add('chart-selected'); }); };
  }

  function buildCopy(live, caption) {
    var vb = viewBoxOf(live);
    if (!vb) return null;
    var drop = [];
    // On a dark screen, copy the chart in the light print colours, so the
    // saved picture is a white sheet with dark ink, ready to print. The
    // attribute and the selection are set aside and put back before the
    // browser paints, so the page itself never changes on screen.
    var lightOn = darkScreen() ? setLight(global.document.documentElement) : null;
    var putBack = setAsideSelection(live);
    var copy = live.cloneNode(true);
    var bg;
    try {
      inlineStyles(live, copy, drop);
      bg = backgroundUnder(live);
    } finally {
      if (lightOn) lightOn();
      putBack();
    }
    drop.forEach(function (el) { if (el.parentNode) el.parentNode.removeChild(el); });
    cleanCopy(copy);
    copy.removeAttribute('style');
    vb = addCaption(copy, vb, caption);
    copy.setAttribute('xmlns', SVGNS);
    copy.setAttribute('viewBox', vb.join(' '));
    copy.setAttribute('width', String(Math.ceil(vb[2])));
    copy.setAttribute('height', String(Math.ceil(vb[3])));
    var rect = global.document.createElementNS(SVGNS, 'rect');
    rect.setAttribute('x', String(vb[0]));
    rect.setAttribute('y', String(vb[1]));
    rect.setAttribute('width', String(vb[2]));
    rect.setAttribute('height', String(vb[3]));
    rect.setAttribute('fill', bg);
    copy.insertBefore(rect, copy.firstChild);
    return { svg: copy, width: Math.ceil(vb[2]), height: Math.ceil(vb[3]) };
  }

  function svgText(copy) {
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + new global.XMLSerializer().serializeToString(copy);
  }

  function download(blob, filename) {
    var url = global.URL.createObjectURL(blob);
    var a = global.document.createElement('a');
    a.href = url;
    a.download = filename;
    global.document.body.appendChild(a);
    a.click();
    global.document.body.removeChild(a);
    global.setTimeout(function () { global.URL.revokeObjectURL(url); }, 4000);
  }

  function findChart(name) {
    var all = global.document.querySelectorAll('svg[data-fha-chart]');
    for (var i = 0; i < all.length; i++) {
      if (all[i].getAttribute('data-fha-chart') === name) return all[i];
    }
    return null;
  }

  function saveSvg(name, say, caption) {
    var live = findChart(name);
    var built = live && buildCopy(live, caption);
    if (!built) { say(FAILED); return; }
    download(new global.Blob([svgText(built.svg)], { type: 'image/svg+xml' }), name + '.svg');
  }

  function savePng(name, say, caption) {
    var live = findChart(name);
    var built = live && buildCopy(live, caption);
    if (!built) { say(FAILED); return; }
    var scale = pngScale(built.width, built.height);
    var img = new global.Image();
    img.onload = function () {
      try {
        var canvas = global.document.createElement('canvas');
        canvas.width = Math.max(1, Math.floor(built.width * scale));
        canvas.height = Math.max(1, Math.floor(built.height * scale));
        var ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(function (blob) {
          if (!blob) { say(FAILED); return; }
          download(blob, name + '.png');
        }, 'image/png');
      } catch (e) { say(FAILED); }
    };
    img.onerror = function () { say(FAILED); };
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgText(built.svg));
  }

  function attach(holder) {
    var name = holder.getAttribute('data-for');
    if (!name || holder.querySelector('button')) return;
    var msg = global.document.createElement('span');
    msg.className = 'chart-save-msg';
    msg.setAttribute('role', 'status');
    function say(text) { msg.textContent = text; }
    function mk(label, fn) {
      var b = global.document.createElement('button');
      b.type = 'button';
      b.className = 'btn chart-save-btn';
      b.textContent = label;
      b.title = NO_PICS;
      b.onclick = function () {
        say('');
        try { fn(name, say); } catch (e) { say(FAILED); }
      };
      return b;
    }
    holder.appendChild(mk(BTN_PNG, savePng));
    holder.appendChild(mk(BTN_SVG, saveSvg));
    holder.appendChild(msg);
  }

  function init() {
    Array.prototype.forEach.call(global.document.querySelectorAll('.chart-save[data-for]'), attach);
  }

  // svgFor is also how a check can read exactly what would be saved.
  function svgFor(name, caption) {
    var live = findChart(name);
    var built = live && buildCopy(live, caption);
    return built ? svgText(built.svg) : null;
  }

  // savePng and saveSvg also serve a page with its own quiet links (the
  // Charts page), which passes the chart's name and a function that shows
  // a message.
  var api = { attach: attach, pngScale: pngScale, svgFor: svgFor, backgroundUnder: backgroundUnder,
              setLight: setLight, savePng: savePng, saveSvg: saveSvg };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (global.document) {
    global.FhaSaveChart = api;
    if (global.document.readyState === 'loading') {
      global.document.addEventListener('DOMContentLoaded', init);
    } else {
      init();
    }
  }
})(typeof window !== 'undefined' ? window : this);
