/* fha-source.js: the scan viewer and the citation button on a source page.
 *
 * For a relative reading a record: the scan at the top zooms in and out
 * with two buttons or the + and - keys (0 puts it back), and a record of
 * several pages pages through them from the small pictures under it, or
 * with the left and right arrow keys. "Copy the citation" puts the
 * citation on the clipboard. On a census page, opening a person's answers
 * from the household table unfolds them.
 *
 * Without this script the page is complete: the picture and each page link
 * to their full-size copies, the zoom buttons stay hidden, and every
 * person's answers are on the page. No network, no storage, no library.
 */
(function () {
  var ZOOMS = [1, 1.5, 2, 3, 4];

  function viewer(fig) {
    var view = fig.querySelector('[data-scan-view]');
    var img = fig.querySelector('[data-scan-img]');
    var tools = fig.querySelector('[data-scan-tools]');
    var pages = Array.prototype.slice.call(fig.querySelectorAll('[data-scan-page]'));
    var fulls = fig.querySelectorAll('[data-scan-full]');
    var count = fig.querySelector('[data-scan-count]');
    var step = 0;
    var current = 0;
    if (!view || !img) return;
    if (tools) tools.hidden = false;

    function zoom(to) {
      step = Math.max(0, Math.min(ZOOMS.length - 1, to));
      img.style.width = (ZOOMS[step] * 100) + '%';
      img.style.maxWidth = step ? 'none' : '';
      view.classList.toggle('is-zoomed', step > 0);
    }

    function show(i) {
      if (!pages.length) return;
      current = (i + pages.length) % pages.length;
      var a = pages[current];
      img.src = a.getAttribute('data-src');
      img.alt = a.querySelector('img') ? a.querySelector('img').alt : img.alt;
      fulls.forEach(function (f) { f.href = a.href; });
      pages.forEach(function (p, n) {
        if (n === current) p.setAttribute('aria-current', 'true');
        else p.removeAttribute('aria-current');
      });
      if (count) count.textContent = 'Page ' + (current + 1) + ' of ' + pages.length;
      zoom(0);
    }

    fig.querySelectorAll('[data-zoom]').forEach(function (b) {
      b.addEventListener('click', function () {
        zoom(step + (b.getAttribute('data-zoom') === 'in' ? 1 : -1));
      });
    });
    pages.forEach(function (a, n) {
      a.addEventListener('click', function (e) { e.preventDefault(); show(n); });
    });
    view.addEventListener('keydown', function (e) {
      if (e.key === '+' || e.key === '=') { zoom(step + 1); e.preventDefault(); }
      else if (e.key === '-' || e.key === '_') { zoom(step - 1); e.preventDefault(); }
      else if (e.key === '0') { zoom(0); e.preventDefault(); }
      else if (e.key === 'ArrowRight' && pages.length && !step) { show(current + 1); e.preventDefault(); }
      else if (e.key === 'ArrowLeft' && pages.length && !step) { show(current - 1); e.preventDefault(); }
    });
    // Zoomed in, a click on the picture zooms; not zoomed, it opens the
    // full-size copy as the link says.
    view.querySelector('a').addEventListener('click', function (e) {
      if (step) { e.preventDefault(); }
    });
  }

  function citation() {
    var box = document.querySelector('[data-cite-copy]');
    var text = document.querySelector('[data-cite-text]');
    if (!box || !text || !navigator.clipboard) return;
    box.hidden = false;
    var said = box.querySelector('.cite-copied');
    box.querySelector('button').addEventListener('click', function () {
      navigator.clipboard.writeText(text.textContent.trim()).then(function () {
        if (said) said.textContent = 'Copied.';
      }, function () {
        if (said) said.textContent = 'Select the citation and copy it.';
      });
    });
  }

  function answers() {
    function open(id) {
      var d = id && document.getElementById(id);
      if (d && d.tagName === 'DETAILS') d.open = true;
    }
    document.querySelectorAll('tr[data-answers]').forEach(function (tr) {
      tr.addEventListener('click', function (e) {
        if (e.target.closest('a') && !e.target.closest('.household-open')) return;
        var id = tr.getAttribute('data-answers');
        open(id);
        var d = document.getElementById(id);
        if (d) { e.preventDefault(); d.scrollIntoView({block: 'start'}); history.replaceState(null, '', '#' + id); }
      });
    });
    open(location.hash.slice(1));
    window.addEventListener('hashchange', function () { open(location.hash.slice(1)); });
  }

  function start() {
    document.querySelectorAll('[data-scan]').forEach(viewer);
    citation();
    answers();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
