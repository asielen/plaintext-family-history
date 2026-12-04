/* fha-home.js: the home page's featured newspaper article (TOOLING 12,
 * "Home"). The build writes every article that qualifies into the page as
 * JSON (#fha-featured-data) and shows the oldest one, so the page is whole
 * without this script and in print. This script shows one picked at random
 * each time the page opens, and "Show another" picks a different one.
 * Plain script, no network: the list is in the page itself.
 *
 * Each article: {href, title, date, where, opening, words}. Text is set with
 * textContent, never as HTML. */
(function (root) {
  'use strict';

  /* A random index into a list of `n`, never `avoid` when there is another
   * to choose. `random` is Math.random, or a stand-in for tests. */
  function pick(n, avoid, random) {
    if (n < 1) return -1;
    if (n === 1) return 0;
    var r = random || Math.random;
    var i = Math.floor(r() * n);
    if (i >= n) i = n - 1;
    if (i === avoid) i = (i + 1) % n;
    return i;
  }

  function words(n) {
    return Number(n).toLocaleString('en-US') + (n === 1 ? ' word' : ' words');
  }

  function show(box, a) {
    function set(name, text) {
      var el = box.querySelector('[data-f="' + name + '"]');
      if (el) el.textContent = text;
      return el;
    }
    set('where', a.where ? ' · ' + a.where : '');
    set('date', a.date ? ' · ' + a.date : '');
    set('title', a.title).setAttribute('href', a.href);
    set('opening', a.opening);
    set('words', words(a.words));
    var read = box.querySelector('[data-f="read"]');
    if (read) read.setAttribute('href', a.href);
  }

  function start() {
    var box = document.querySelector('[data-featured]');
    var data = document.getElementById('fha-featured-data');
    if (!box || !data) return;
    var list;
    try { list = JSON.parse(data.textContent); } catch (e) { return; }
    if (!list || !list.length) return;
    var current = pick(list.length, -1);
    show(box, list[current]);
    var another = box.querySelector('[data-featured-another]');
    if (!another || list.length < 2) return;
    another.hidden = false;
    another.querySelector('a').addEventListener('click', function (ev) {
      ev.preventDefault();
      current = pick(list.length, current);
      show(box, list[current]);
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { pick: pick, words: words };
  }
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', start);
    } else {
      start();
    }
  }
})(this);
