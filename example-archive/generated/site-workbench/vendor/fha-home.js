/* fha-home.js: the home page's two small helpers (TOOLING 12, "Home").
 * Loaded once the page's words are on the screen (vendor/fha-site.js).
 *
 * The featured newspaper article: the build writes every article that
 * qualifies into the page as JSON (#fha-featured-data) and shows the
 * oldest one, so the page is whole without this script and in print. This
 * script shows one picked at random each time the page opens, and "Show
 * another" picks a different one. Each article: {href, title, date, where,
 * opening, words, thumb, people}.
 *
 * "Are you family?": two name boxes that suggest people from the site's
 * search file (vendor/fha-search.js), and a button that opens the
 * How-related page with both chosen (related.html#a=...&b=...).
 *
 * Plain script, no network beyond the site's own files. Text is set with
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

  /* The person id in a search-file link ("persons/p-de957bcda1.html"). */
  function idOf(href) {
    var m = /([a-z]-[0-9a-z]+)\.html$/i.exec(String(href || ''));
    return m ? m[1].toLowerCase() : '';
  }

  /* The How-related page's address for two people. */
  function relatedHref(a, b) {
    return 'related.html#a=' + encodeURIComponent(a) + '&b=' + encodeURIComponent(b);
  }

  function show(box, a) {
    function set(name, text) {
      var el = box.querySelector('[data-f="' + name + '"]');
      if (el) el.textContent = text;
      return el;
    }
    set('where', a.where ? ' · ' + a.where : '');
    set('date', a.date ? ' · ' + a.date : '');
    var title = set('title', a.title);
    if (title) title.setAttribute('href', a.href);
    set('opening', a.opening);
    set('words', words(a.words));
    var people = set('people', a.people || '');
    if (people) people.hidden = !a.people;
    ['read', 'pic'].forEach(function (name) {
      var link = box.querySelector('[data-f="' + name + '"]');
      if (link) link.setAttribute('href', a.href);
    });
    var img = box.querySelector('[data-f="thumb"]');
    if (img && a.thumb) img.setAttribute('src', a.thumb);
  }

  function featured() {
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
    another.addEventListener('click', function () {
      current = pick(list.length, current);
      show(box, list[current]);
    });
  }

  // The quiet line under the pickers when they cannot help yet: a name
  // that matches no one, or the same person chosen twice.
  function familyNote(a, b, noneA, noneB) {
    if (noneA || noneB) return 'No one by that name';
    if (a && b && a === b) return 'Pick two different people';
    return '';
  }

  function family() {
    var box = document.querySelector('[data-family]');
    var search = root.FhaSearch;
    var go = box && box.querySelector('[data-family-go]');
    if (!box || !go) return;
    if (!search || !search.combobox) {
      // The search script is still on its way: try once more when the
      // page has finished loading.
      if (document.readyState !== 'complete') root.addEventListener('load', family);
      return;
    }
    var chosen = { a: '', b: '' };
    var none = { a: false, b: false };
    var note = box.querySelector('[data-family-note]');
    function update() {
      go.disabled = !(chosen.a && chosen.b && chosen.a !== chosen.b);
      if (note) note.textContent = familyNote(chosen.a, chosen.b, none.a, none.b);
    }
    ['a', 'b'].forEach(function (key) {
      var input = box.querySelector('[data-picker="' + key + '"]');
      if (!input) return;
      var ready = false;
      search.combobox(input, {
        focus: function (render) {
          search.load('.', ['search-data.js'], function () {
            ready = true;
            if (document.activeElement === input && input.value) render();
          });
        },
        options: function (query) {
          if (!ready) return [];
          var data = search.collect(root);
          var wasNone = none[key];
          none[key] = false;
          if (!data || !search.longEnough(query, data.fold)) {
            if (wasNone) update();
            return [];
          }
          var found = search.search(data, query).people;
          none[key] = !found.length;
          if (none[key] !== wasNone) update();
          return found.slice(0, 8).map(function (e) {
            return { text: e.name, detail: search.detailOf(e, 'people'), kind: 'people',
                     id: idOf(e.href) };
          });
        },
        choose: function (opt) {
          input.value = opt.text;
          chosen[key] = opt.id;
          update();
        }
      });
      input.addEventListener('input', function () { chosen[key] = ''; update(); });
    });
    go.addEventListener('click', function () {
      if (chosen.a && chosen.b) root.location.href = relatedHref(chosen.a, chosen.b);
    });
    box.hidden = false;
    var fallback = document.querySelector('[data-family-fallback]');
    if (fallback) fallback.hidden = true;
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { pick: pick, words: words, idOf: idOf, relatedHref: relatedHref,
                       familyNote: familyNote };
  }
  if (typeof document !== 'undefined') {
    var start = function () { featured(); family(); };
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', start);
    } else {
      start();
    }
  }
})(this);
