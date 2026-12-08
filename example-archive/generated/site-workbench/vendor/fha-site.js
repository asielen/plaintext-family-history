/* fha-site.js: the print helper every site page loads.
 *
 * For someone printing a page: a "Print this page" button where a page
 * offers one, and charts and sections folded shut on screen are opened so
 * they reach the paper, a family tree wider than the paper is scaled to fit, and a chart zoomed or dragged on screen prints whole.
 * Both are put back afterwards. The interactive descendant explorer is left
 * alone: it draws itself only when opened on screen, so it is not printed.
 * No network, no storage; it only reads and sets attributes on this page. */
(function () {
  var opened = [];
  var fitted = [];
  // A family tree wider than the paper is scaled down to fit, never cut at
  // the edge. The paper's width is the narrower of A4 and Letter less the
  // print margins, in CSS pixels, and the print stylesheet sets the root
  // text size to PRINT_ROOT_PX, which the tree's sizes follow.
  var PRINT_WIDTH_PX = 680;
  var PRINT_ROOT_PX = 13;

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

  window.addEventListener('beforeprint', function () {
    opened = [];
    document.querySelectorAll('details:not([open])').forEach(function (d) {
      if (d.closest('.fha-tree-explorer')) return;
      d.open = true;
      opened.push(d);
    });
    fitted = [];
    var root = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    document.querySelectorAll('.ftree-scroll').forEach(function (s) {
      var w = contentWidth(s) * PRINT_ROOT_PX / root;
      if (w > PRINT_WIDTH_PX) {
        s.style.zoom = (PRINT_WIDTH_PX / w).toFixed(3);
        fitted.push(s);
      }
    });
    document.querySelectorAll('svg[data-fha-viewbox]').forEach(function (s) {
      s.setAttribute('data-fha-viewbox-screen', s.getAttribute('viewBox') || '');
      s.setAttribute('viewBox', s.getAttribute('data-fha-viewbox'));
    });
  });

  window.addEventListener('afterprint', function () {
    opened.forEach(function (d) { d.open = false; });
    opened = [];
    fitted.forEach(function (s) { s.style.zoom = ''; });
    fitted = [];
    document.querySelectorAll('svg[data-fha-viewbox-screen]').forEach(function (s) {
      s.setAttribute('viewBox', s.getAttribute('data-fha-viewbox-screen'));
      s.removeAttribute('data-fha-viewbox-screen');
    });
  });
})();
