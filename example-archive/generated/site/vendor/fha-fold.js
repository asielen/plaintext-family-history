/* fha-fold.js: one way of reading what is typed, for every box on the site.
 *
 * The pages print Mary O’Brien with a curly mark, her keyboard types O'Brien
 * with a straight one, and her phone may type either. A list that compared
 * the two letter for letter would say that nothing matches. So every box
 * reads both sides here first: the search box (vendor/fha-search.js), the
 * lists and their pickers (vendor/fha-index.js) and the map's "Follow one
 * person's moves" (vendor/fha-map.js). The Latin letters in the name of a
 * saved chart's file are read the same way (vendor/fha-charts.js). Loaded by
 * every page before the scripts that use it; a new box uses it too, never a
 * rule of its own (tests/test_site_every_box.py types a name into every box
 * on the site).
 *
 * MARKS and LETTERS are the build's own (`_FOLD_MARKS` in site.py and
 * `ACCENT_FOLD` in _lib.py), and the build sorts its lists by the same steps
 * (`_index_plain`). Also loadable from node (module.exports). */
(function () {
  'use strict';

  // Every apostrophe, quotation mark and prime a keyboard, a phone or a page
  // may put in or around a word.
  var MARKS = '\'"`´‘’‚‛“”„‟′″ʹʺʻʼʽ＇＂';
  var MARK = new RegExp('[' + MARKS + ']', 'g');

  // The letters that are one letter with a stroke or a join in it, which
  // taking the accents off leaves whole.
  var LETTERS = {
    'ł': 'l', 'Ł': 'L', 'ø': 'o', 'Ø': 'O', 'æ': 'ae', 'Æ': 'AE', 'ß': 'ss',
    'đ': 'd', 'Đ': 'D',
    'ð': 'd', 'Ð': 'D', 'þ': 'th', 'Þ': 'TH', 'ı': 'i', 'œ': 'oe', 'Œ': 'OE',
    'ħ': 'h', 'Ħ': 'H', 'ŧ': 't', 'Ŧ': 'T', 'ŋ': 'n', 'Ŋ': 'N'
  };
  var LETTER = new RegExp('[' + Object.keys(LETTERS).join('') + ']', 'g');

  // Plain English letters and no mark: only the case to fold. Most titles
  // are, and a list of 10,000 records folds them over and over as it sorts.
  var PLAIN = /^[^'"`\u0080-\uffff]*$/;

  /* `text` as a box compares it: accents off, lower case, and every mark
   * taken out, so O'Brien, O’Brien and OBrien are one word. With `mark` (a
   * space) each mark gives way to it instead, so the name is also found by
   * the part after the mark ("o brien"). */
  function fold(text, mark) {
    var s = String(text === null || text === undefined ? '' : text);
    if (PLAIN.test(s)) return s.toLowerCase();
    return s.replace(MARK, mark || '')
      .replace(LETTER, function (ch) { return LETTERS[ch]; })
      .normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase();
  }

  function words(folded) {
    return folded.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  }

  /* Does every word of `query` start a word of `text`? For a short list of
   * names, with no spelling rule: "tho har" is Thomas Hartley, and Mary
   * O'Brien is found by O'Brien, OBrien and Brien. An empty query is true. */
  function starts(text, query) { return startsAny(read(text), query); }

  /* `starts` in two steps, for a long list searched at every letter typed:
   * read each name once with `read`, then ask `startsAny` of what it gave. */
  function read(text) {
    var whole = fold(text), apart = fold(text, ' ');
    return words(whole === apart ? whole : whole + ' ' + apart);
  }

  function startsAny(have, query) {
    return words(fold(query)).every(function (w) {
      return have.some(function (h) { return h.indexOf(w) === 0; });
    });
  }

  var api = { fold: fold, starts: starts, read: read, startsAny: startsAny, MARKS: MARKS, LETTERS: LETTERS };
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.FhaFold = api;
})();
