/* fha-site.js: the print helper every site page loads.
 *
 * For someone printing a page: a "Print this page" button where a page
 * offers one, and charts and sections folded shut on screen are opened so
 * they reach the paper, a family tree wider than the paper is scaled to
 * fit, and a chart zoomed or dragged on screen prints whole. All of it is
 * put back afterwards. The interactive descendant explorer is left
 * alone: it draws itself only when opened on screen, so it is not printed.
 * No network, no storage; it only reads and sets attributes on this page. */
(function () {
  var opened = [];
  var fitted = [];
  // A family tree wider than the paper gets narrower boxes
  // (.ftree-print-compact) and is then scaled down to fit, never cut at the
  // edge, but never below MIN_ZOOM, so names stay readable; a tree still too
  // wide then wraps onto more lines (.ftree-print-wrap). The
  // paper's width is the narrower of A4 and Letter less the print margins,
  // in CSS pixels.
  var PRINT_WIDTH_PX = 680;
  var MIN_ZOOM = 0.8;

  function contentWidth(el) {
    var lo = Infinity, hi = -Infinity;
    el.querySelectorAll('.ftree-node, .ftree-mline, .ftree-caption').forEach(function (n) {
      var r = n.getBoundingClientRect();
      if (!r.width) return;
      lo = Math.min(lo, r.left);
      hi = Math.max(hi, r.right);
    });
    return hi > lo ? hi - lo : 0;
  }

  // "Print this page" (person page): shown only here, where it can work.
  document.querySelectorAll('[data-fha-print]').forEach(function (b) {
    var row = b.closest('[hidden]');
    if (row) row.hidden = false;
    b.addEventListener('click', function () { window.print(); });
  });

  // The foot of a printed sheet (.print-foot) keeps with the page's last
  // lines only from inside the same block, so while printing it moves into
  // the last block of the page and back afterwards.
  var foot = document.querySelector('main > .print-foot');
  var footMoved = false;

  function restore() {
    if (footMoved) {
      foot.parentNode.removeChild(foot);
      document.querySelector('main').appendChild(foot);
      footMoved = false;
    }
    opened.forEach(function (d) { d.open = false; });
    opened = [];
    fitted.forEach(function (s) {
      s.style.zoom = '';
      s.classList.remove('ftree-print-compact', 'ftree-print-wrap');
    });
    fitted = [];
    document.querySelectorAll('svg[data-fha-viewbox-screen]').forEach(function (s) {
      s.setAttribute('viewBox', s.getAttribute('data-fha-viewbox-screen'));
      s.removeAttribute('data-fha-viewbox-screen');
    });
  }

  window.addEventListener('beforeprint', function () {
    // A second beforeprint with no afterprint between (a print dialog
    // opened twice) starts from the screen's state, not the printed one.
    restore();
    var last = foot && foot.previousElementSibling;
    while (last && /^(SCRIPT|TEMPLATE|STYLE)$/.test(last.tagName)) last = last.previousElementSibling;
    if (last && /^(ARTICLE|SECTION|DIV)$/.test(last.tagName)) {
      last.appendChild(foot);
      footMoved = true;
    }
    document.querySelectorAll('details:not([open])').forEach(function (d) {
      if (d.closest('.fha-tree-explorer')) return;
      d.open = true;
      opened.push(d);
    });
    document.querySelectorAll('.ftree-scroll').forEach(function (s) {
      var w = contentWidth(s);
      if (w > PRINT_WIDTH_PX) {
        // Narrower boxes first; only then shrink, and wrap past the floor.
        s.classList.add('ftree-print-compact');
        w = contentWidth(s);
        var z = Math.min(1, PRINT_WIDTH_PX / w);
        s.style.zoom = Math.max(z, MIN_ZOOM).toFixed(3);
        if (z < MIN_ZOOM) s.classList.add('ftree-print-wrap');
        fitted.push(s);
      }
    });
    document.querySelectorAll('svg[data-fha-viewbox]').forEach(function (s) {
      s.setAttribute('data-fha-viewbox-screen', s.getAttribute('viewBox') || '');
      s.setAttribute('viewBox', s.getAttribute('data-fha-viewbox'));
    });
  });

  window.addEventListener('afterprint', restore);
})();
