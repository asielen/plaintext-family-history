/* fha-facts.js: the small pop-up for a person page's fact notes (#705).
 *
 * For a relative reading Key facts: pointing at (or tabbing to) the small
 * letter after a fact shows its note, how firmly the fact is known and the
 * records that say so, without leaving the facts. A click or tap, and every
 * visit without script or on paper, follows the letter's plain link down to
 * "Notes on the facts", which links back up.
 * No network, no storage; it only reads and adds elements on this page. */
(function () {
  var pop = null;
  var owner = null;

  function close() {
    if (pop) { pop.remove(); }
    pop = null;
    owner = null;
  }

  function open(link) {
    var id = (link.getAttribute('href') || '').slice(1);
    var note = id && document.getElementById(id);
    if (!note) return;
    close();
    pop = document.createElement('div');
    pop.className = 'fact-pop';
    pop.setAttribute('role', 'note');
    Array.prototype.forEach.call(note.children, function (el) {
      if (el.classList.contains('fact-note-key')) return;
      var copy = el.cloneNode(true);
      copy.querySelectorAll('.fact-note-back').forEach(function (b) { b.remove(); });
      copy.querySelectorAll('[id]').forEach(function (e) { e.removeAttribute('id'); });
      pop.appendChild(copy);
    });
    document.body.appendChild(pop);
    var r = link.getBoundingClientRect();
    var width = pop.offsetWidth;
    var left = Math.max(8, Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - width - 8));
    pop.style.left = left + 'px';
    pop.style.top = (window.scrollY + r.bottom + 6) + 'px';
    owner = link;
  }

  document.querySelectorAll('.fact-ref a').forEach(function (link) {
    link.addEventListener('mouseenter', function () { open(link); });
    link.addEventListener('focus', function () { open(link); });
    link.addEventListener('blur', function () {
      setTimeout(function () { if (pop && !pop.contains(document.activeElement)) close(); }, 0);
    });
    // A click or tap follows the link down to the note, as without script.
  });
  // A note's "set aside" link opens the folded list under Sources.
  function openFold() {
    if (location.hash === '#set-aside') {
      var fold = document.getElementById('set-aside');
      if (fold) fold.open = true;
    }
  }
  window.addEventListener('hashchange', openFold);
  openFold();

  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
  document.addEventListener('click', function (e) {
    if (pop && !pop.contains(e.target) && !(owner && owner.contains(e.target))) close();
  });
  document.addEventListener('mouseover', function (e) {
    if (pop && !pop.contains(e.target) && !(owner && owner.contains(e.target))) close();
  });
})();
