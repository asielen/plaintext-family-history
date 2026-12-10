/* fha-facts.js: the Key facts' notes and the Sources filter on a person page (#705).
 *
 * For a relative reading Key facts: a fact whose records differ, or whose
 * differing version was set aside, ends in a word ("records differ",
 * "settled"). Pointing at the word, tapping it or pressing Enter on it
 * opens a small pop-up with the fact's note just after the word, so Tab
 * reaches its links; "Read the full note" goes down to "Notes on the
 * facts". The pop-up stays open while the pointer is over the word or the
 * pop-up, and closes a moment after it leaves, on a tap elsewhere, or on
 * Esc (which puts focus back on the word). Without script, or on paper,
 * the word is a plain link to the note, and the note links back.
 *
 * The Records switch ("Used on this page" / "Including set aside") shows
 * the versions the owner set aside under their record. A note's link to
 * them turns it on.
 *
 * The open/close rules are the pure `reduce` below, so tests can run them
 * without a browser. No network, no storage; it only reads and adds
 * elements on this page. */
(function (factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof document !== 'undefined' && typeof window !== 'undefined') api.start(document, window);
})(function () {
  'use strict';

  var CLOSE_DELAY_MS = 300;

  /* The pop-up's state: which note is open (`open`, a note id or null) and
   * whether a close is waiting on the timer (`closing`). `refocus` names
   * the word focus goes back to after Esc. Events:
   *   enter {id, pointer}  the pointer moved onto a word or its pop-up
   *   leave {pointer}      the pointer left the word or its pop-up
   *   timer                the close delay ran out
   *   activate {id}        a click, tap or Enter on a word
   *   outside              a tap or click anywhere else
   *   blur                 focus left both the word and its pop-up
   *   escape               the Esc key */
  function reduce(state, ev) {
    var s = {open: state.open, closing: !!state.closing, refocus: null};
    switch (ev.type) {
      case 'enter':
        if (ev.pointer !== 'mouse') return s;   // a tap is handled as activate
        s.open = ev.id; s.closing = false; return s;
      case 'leave':
        if (ev.pointer !== 'mouse' || s.open === null) return s;
        s.closing = true; return s;
      case 'timer':
        if (s.closing) { s.open = null; s.closing = false; }
        return s;
      case 'activate':
        s.open = ev.id; s.closing = false; return s;
      case 'outside':
      case 'blur':
        s.open = null; s.closing = false; return s;
      case 'escape':
        if (s.open !== null) s.refocus = s.open;
        s.open = null; s.closing = false; return s;
      default:
        return s;
    }
  }

  function buildPop(doc, word, note) {
    var pop = doc.createElement('div');
    pop.className = 'fact-pop';
    pop.id = 'pop-' + note.id;
    pop.setAttribute('role', 'group');
    pop.setAttribute('aria-label', word.textContent);
    Array.prototype.forEach.call(note.children, function (el) {
      if (el.classList.contains('fact-note-back')) return;
      var copy = el.cloneNode(true);
      Array.prototype.forEach.call(copy.querySelectorAll('[id]'), function (e) { e.removeAttribute('id'); });
      pop.appendChild(copy);
    });
    var more = doc.createElement('a');
    more.className = 'fact-pop-more';
    more.href = '#' + note.id;
    more.textContent = 'Read the full note';
    pop.appendChild(more);
    return pop;
  }

  function place(win, word, pop) {
    pop.style.left = '0px';
    pop.style.top = '0px';
    var parent = pop.offsetParent || win.document.body;
    var pr = parent.getBoundingClientRect();
    var wr = word.getBoundingClientRect();
    var width = pop.offsetWidth;
    var vw = win.document.documentElement.clientWidth;
    var left = Math.max(8, Math.min(wr.left, vw - width - 8));
    pop.style.left = (left - pr.left) + 'px';
    pop.style.top = (wr.bottom - pr.top + 4) + 'px';
  }

  function start(doc, win) {
    var words = Array.prototype.slice.call(doc.querySelectorAll('a.fact-word[data-fact-note]'));
    var state = {open: null, closing: false};
    var timer = null;
    var pop = null;

    function wordFor(id) {
      for (var i = 0; i < words.length; i++) if (words[i].getAttribute('data-fact-note') === id) return words[i];
      return null;
    }

    function render(next) {
      if (next.open !== state.open) {
        if (pop) { pop.remove(); pop = null; }
        words.forEach(function (w) { w.setAttribute('aria-expanded', 'false'); });
        var word = next.open && wordFor(next.open);
        var note = next.open && doc.getElementById(next.open);
        if (word && note) {
          pop = buildPop(doc, word, note);
          word.insertAdjacentElement('afterend', pop);
          word.setAttribute('aria-expanded', 'true');
          pop.addEventListener('pointerenter', function (e) { dispatch({type: 'enter', id: next.open, pointer: e.pointerType}); });
          pop.addEventListener('pointerleave', function (e) { dispatch({type: 'leave', pointer: e.pointerType}); });
          pop.addEventListener('focusout', onFocusOut);
          pop.querySelectorAll('a[href="#set-aside"]').forEach(function (a) {
            a.addEventListener('click', function () { showSetAside(true); });
          });
          place(win, word, pop);
        } else {
          next.open = null;
        }
      }
      if (timer) { win.clearTimeout(timer); timer = null; }
      if (next.closing) timer = win.setTimeout(function () { dispatch({type: 'timer'}); }, CLOSE_DELAY_MS);
      if (next.refocus) { var back = wordFor(next.refocus); if (back) back.focus(); }
      state = {open: next.open, closing: next.closing};
    }

    function dispatch(ev) { render(reduce(state, ev)); }

    function inside(node) {
      if (!node) return false;
      if (pop && pop.contains(node)) return true;
      return words.some(function (w) { return w.contains(node); });
    }

    function onFocusOut() {
      win.setTimeout(function () {
        if (state.open !== null && !inside(doc.activeElement)) dispatch({type: 'blur'});
      }, 0);
    }

    words.forEach(function (word) {
      var id = word.getAttribute('data-fact-note');
      word.setAttribute('aria-expanded', 'false');
      word.setAttribute('aria-controls', 'pop-' + id);
      word.addEventListener('pointerenter', function (e) { dispatch({type: 'enter', id: id, pointer: e.pointerType}); });
      word.addEventListener('pointerleave', function (e) { dispatch({type: 'leave', pointer: e.pointerType}); });
      word.addEventListener('click', function (e) { e.preventDefault(); dispatch({type: 'activate', id: id}); });
      word.addEventListener('focusout', onFocusOut);
    });
    doc.addEventListener('pointerdown', function (e) {
      if (state.open !== null && !inside(e.target)) dispatch({type: 'outside'});
    });
    doc.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && state.open !== null) dispatch({type: 'escape'});
    });

    // The Records switch ("Used on this page" / "Including set aside"), a
    // joined switch in the list's bar or over a short list. Hidden without
    // script, where the fold stands in.
    var filter = doc.querySelector('[data-aside-switch]');
    function showSetAside(on) {
      if (!filter) return;
      doc.body.classList.toggle('show-set-aside', !!on);
      Array.prototype.forEach.call(filter.querySelectorAll('button[data-aside]'), function (b) {
        b.setAttribute('aria-pressed', (b.getAttribute('data-aside') === 'all') === !!on ? 'true' : 'false');
      });
      if (on) {
        var heading = doc.getElementById('records');
        if (heading) heading.scrollIntoView();
      }
    }
    if (filter) {
      filter.hidden = false;
      filter.addEventListener('click', function (e) {
        var b = e.target.closest && e.target.closest('button[data-aside]');
        if (b) showSetAside(b.getAttribute('data-aside') === 'all');
      });
      doc.querySelectorAll('a[href="#set-aside"]').forEach(function (a) {
        a.addEventListener('click', function () { showSetAside(true); });
      });
      if (win.location.hash === '#set-aside') showSetAside(true);
    }
  }

  return {reduce: reduce, start: start, CLOSE_DELAY_MS: CLOSE_DELAY_MS};
});
