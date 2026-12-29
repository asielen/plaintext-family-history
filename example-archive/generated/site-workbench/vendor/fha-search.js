/* fha-search.js: the search box of the family site.
 *
 * A cousin types a name, a place or a record title in the box at the top of
 * any page and sees suggestions as she types, grouped as People, Places,
 * Records and Events; Enter on the words alone opens the search page with
 * every match (that page's list is vendor/fha-results.js). It works from a
 * USB stick with no internet: the words to search are in data/search-data.js
 * (window.FHA_SEARCH: people, places, events) and data/sources-data.js
 * (window.FHA_SOURCES: records), written by fha site from the pages this
 * site already shows. The header box loads them with a <script> tag the
 * first time it is used, so a page that is only read never downloads them,
 * and nothing is fetched or stored. On a site with a long list those two
 * files are megabytes, so the words come in small parts instead
 * (vendor/fha-parts.js); data/find.js, asked for first, says which.
 *
 * The suggestion list (combobox()) is shared with the person, place and
 * record boxes on the index pages (vendor/fha-index.js).
 *
 * Spelling: the query is folded by the same rule the build used for the
 * names (fold(): marks, accents and case as every box on the site reads them,
 * vendor/fha-fold.js, then the spellings in the data file's table), so
 * "Kowalsky" finds Kowalski. Every word typed must start some word of an
 * entry; a person can also be found by a married partner's surname or by an
 * occupation their page gives, ranked below a match on their own names.
 * closeMatches() adds the people a nickname or an old short form away ("Tom
 * Hartley" for Thomas, "Wm" for William) and the people and places a slip of
 * the keys away ("marget", "Hartly"), always in a group of their own, "Close
 * matches", below everything spelled as it was typed. Results are built with
 * text nodes only, never as HTML.
 *
 * Also loadable from node (module.exports), so the build's tests can check
 * that fold() and search() agree with the Python side. */
(function () {
  'use strict';

  var MIN_LETTERS = 2;     // a shorter query shows nothing
  var GROUP_LIMIT = 25;    // results shown per group before "Show all"
  var DEBOUNCE_MS = 150;

  /* How every box on the site reads typed words (vendor/fha-fold.js), asked
   * for when it is needed: the 404 page loads its scripts in any order. */
  function folding() {
    return typeof window !== 'undefined' && window.FhaFold ? window.FhaFold : require('./fha-fold.js');
  }

  /* The search words of `text`: accents and case folded (plain()),
   * table.pairs replaced in order, doubled letters once, split on anything
   * that is not a-z or 0-9. The same steps as site.py's _search_fold. */
  function fold(text, table) {
    return finish(plain(text), table);
  }

  /* The first steps of fold(). A mark in a word parts it ("o brien"); the
   * entries also carry the word without it, so OBrien is found too. */
  function plain(text) {
    return folding().fold(text, ' ');
  }

  /* The rest of fold(): the pairs in order, doubled letters once, split. */
  function finish(s, table) {
    var pairs = (table && table.pairs) || [];
    for (var i = 0; i < pairs.length; i++) {
      s = s.split(pairs[i][0]).join(pairs[i][1]);
    }
    s = s.replace(/([a-z])\1+/g, '$1');
    return s.split(/[^a-z0-9]+/).filter(Boolean);
  }

  /* The query as a list of words, each a list of the folded forms that may
   * start a word of an entry. The box searches as she types, so a word can
   * stop partway through a spelling the fold rewrites: "Step" is on its way
   * to "Stephen", shipped as "stefen". Such a word also tries each way of
   * finishing that spelling ("Steph" -> "stef"), so it keeps finding the
   * name while she types. These forms only add matches, never lose one.
   * A word of two letters or more that folds to one ("Yi" -> "i", "Ll")
   * is marked `whole`: it finds only that one-letter word, not every name
   * starting with the letter. */
  function queryWords(query, table) {
    var pairs = (table && table.pairs) || [];
    return plain(query).split(/[^a-z0-9]+/).filter(Boolean).map(function (raw) {
      var forms = [];
      var add = function (text) {
        var f = finish(text, table);
        if (f.length === 1 && forms.indexOf(f[0]) < 0) forms.push(f[0]);
      };
      add(raw);
      forms.whole = raw.length >= MIN_LETTERS && forms[0].length < MIN_LETTERS;
      pairs.forEach(function (pair) {
        for (var n = 1; n < pair[0].length; n++) {
          if (raw.slice(-n) === pair[0].slice(0, n)) add(raw + pair[0].slice(n));
        }
      });
      return forms;
    });
  }

  function tokensOf(t) {
    return t ? t.split(' ') : [];
  }

  /* What one word of an entry is worth to a typed word (its `forms`): the
   * 3, 2 and 1.5 of score(), or 0. */
  function wordValue(forms, token) {
    var best = 0;
    for (var f = 0; f < forms.length; f++) {
      if (token.indexOf(forms[f]) !== 0) continue;
      if (token === forms[f] && f === 0) return 3;
      if (!forms.whole) best = Math.max(best, f === 0 ? 2 : 1.5);
    }
    return best;
  }

  /* Does a word of a married surname or an occupation answer to a typed word? */
  function asideFits(forms, token) {
    return forms.some(function (f) { return forms.whole ? token === f : token.indexOf(f) === 0; });
  }

  /* How well one entry matches the query words (from queryWords()): 3 for
   * each word that is a whole word of the entry, 2 for each that starts
   * one, 1.5 for one found only by finishing a folded spelling (so "Mart"
   * lists Martin above Marchetti, and Enter opens Martin), 1 for each found
   * only in a married surname or an occupation. 0 when any word matches
   * nothing. `note` is the surname's or the occupation's own words, for the
   * line beside the name that says why the person is listed. */
  function score(words, entry) {
    var own = tokensOf(entry.t);
    var total = 0;
    var note = null;
    for (var i = 0; i < words.length; i++) {
      var forms = words[i];
      var best = 0;
      for (var j = 0; j < own.length && best < 3; j++) best = Math.max(best, wordValue(forms, own[j]));
      if (!best) {
        var aside = asideOf(forms, entry.m) || asideOf(forms, entry.o);
        if (aside) { best = 1; note = note || aside; }
      }
      if (!best) return { score: 0 };
      total += best;
    }
    return { score: total, note: note };
  }

  /* The label of the first of `list` ({t, label}: married surnames, or
   * occupations) with a word that starts with one of `forms`. */
  function asideOf(forms, list) {
    for (var k = 0; list && k < list.length; k++) {
      var tokens = tokensOf(list[k].t);
      for (var n = 0; n < tokens.length; n++) {
        if (asideFits(forms, tokens[n])) return list[k].label;
      }
    }
    return null;
  }

  /* An entry as a result: its own keys but the search words, and `note` (as
   * `married`, the key a row shows in place of its usual line). */
  function result(entry, note) {
    var out = {};
    for (var key in entry) {
      if (key !== 't' && key !== 'm' && key !== 'o') out[key] = entry[key];
    }
    if (note) out.married = note;
    return out;
  }

  /* Every match in one list, best first; equal scores keep the list's own
   * (alphabetical) order. */
  function rank(words, list, isPerson) {
    var hits = [];
    (list || []).forEach(function (entry, order) {
      var r = score(words, entry);
      if (!r.score) return;
      hits.push({ score: r.score, order: order, entry: result(entry, isPerson ? r.note : null) });
    });
    hits.sort(function (a, b) { return (b.score - a.score) || (a.order - b.order); });
    return hits.map(function (h) { return h.entry; });
  }

  /* Whether `query` is long enough to search: two letters or digits as
   * typed, before the fold ("Yi" folds to one letter and still counts). */
  function longEnough(query) {
    return plain(query).replace(/[^a-z0-9]+/g, '').length >= MIN_LETTERS;
  }

  /* {people, places, sources, events}: the matches for `query` in `data`
   * (window.FHA_SEARCH). Fewer than two letters finds nothing. */
  function search(data, query) {
    var table = data && data.fold;
    var words = queryWords(query, table);
    if (!words.length || !longEnough(query)) {
      return { people: [], places: [], sources: [], events: [], organizations: [], pages: [] };
    }
    return {
      people: rank(words, data.people, true),
      places: rank(words, data.places, false),
      sources: rank(words, data.sources, false),
      events: rank(words, data.events, false),
      organizations: rank(words, data.organizations, false),
      pages: rank(words, data.pages, false)
    };
  }

  /* How many one-letter slips (a letter added, dropped or changed, or two
   * letters side by side swapped) turn `a` into `b`; max + 1 as soon as it
   * is plainly more than `max`. */
  function slips(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    var before = null;
    var prev = [];
    for (var j = 0; j <= b.length; j++) prev.push(j);
    for (var i = 1; i <= a.length; i++) {
      var cur = [i];
      var low = i;
      for (j = 1; j <= b.length; j++) {
        var v = Math.min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        if (before && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          v = Math.min(v, before[j - 2] + 1);
        }
        cur.push(v);
        if (v < low) low = v;
      }
      if (low > max) return max + 1;
      before = prev;
      prev = cur;
    }
    return prev[b.length];
  }

  /* How many slips a typed word may carry: one in a word of five letters
   * or more, two in one of eight or more, none in a shorter word, where one
   * letter makes a different name ("Mary" is not a slip for "May"). */
  function slipsAllowed(word) {
    return word.length >= 8 ? 2 : (word.length >= 5 ? 1 : 0);
  }

  /* First names and the short forms people and old records use for them. One
   * family of names to a line, the full name first: a search for any of them
   * offers the others as close matches. Records shorten names too ("Wm",
   * "Thos", "Margt"). A short form shared by two names ("Bert") is on both
   * lines, and does not join them. */
  var NICKNAMES = [
    'abigail abby gail', 'abraham abram abe', 'adelaide addie adele della', 'agnes aggie nessie nancy',
    'albert al bert bertie', 'alexander alexandra alex alec aleck sandy sandie sasha', 'alfred alf al fred',
    'alice allie elsie', 'amanda mandy', 'amelia emelia amy millie milly', 'andrew andy drew',
    'angelina angela angie lina', 'ann anne anna annie hannah nan nancy nannie', 'anthony antonio tony anton',
    'archibald archie', 'arthur art artie', 'augusta augustus august gus gussie', 'barbara barb babs bobbie',
    'bartholomew bart', 'beatrice bea trixie', 'benjamin ben bennie benny benj', 'bernard bernie barney',
    'bertha bertie', 'bridget bridie biddy delia', 'calvin cal', 'caroline carolyn carrie lina callie',
    'catherine katherine kathryn katharine catharine kathleen kate katie katy kitty kit cathy kathy kay cassie',
    'cecilia cecelia celia sis', 'charles charley charlie chas chuck chick', 'charlotte lottie charlie lotta',
    'christian christopher chris kit christy', 'christina christine tina chrissie christy', 'clara clare claire',
    'clarence clare', 'clement clem', 'cornelius neil con connie', 'cynthia cindy', 'daniel dan danny danl',
    'david dave davy davey', 'deborah debby debbie deb', 'dennis denis denny', 'dominic dominick dom nick',
    'donald don donnie', 'dorothy dorothea dolly dot dottie dora', 'douglas doug', 'edith edie', 'edmund ed ned eddie',
    'edward edwd ed eddie ned ted teddy', 'edwin ed eddie', 'eleanor elinor ellen nell nellie nora lenora',
    'elizabeth elisabeth eliza beth betsy betsey bess bessie betty bettie lizzie liz libby lisa elsie elspeth lily',
    'emily emma em emmie', 'ephraim eph', 'ernest ernie', 'esther hester hettie essie', 'eugene gene',
    'evelyn eva eve evie', 'ezekiel zeke', 'florence flo flossie florrie', 'frances fanny fannie francie fran frankie',
    'francis frank franklin frankie', 'frederick frederic fred freddie fritz fredk', 'gabriel gabe',
    'genevieve jennie jenny', 'george georgie geo', 'gerald gerard gerry jerry', 'gertrude gertie trudy',
    'gilbert gil bert', 'gregory greg', 'harold hal harry', 'harriet harriett hattie hatty',
    'helen helena ellen nell nellie lena', 'henrietta etta hettie hetty', 'henry harry hank hal', 'herbert herb bert',
    'herman hermann manny', 'hiram hi', 'horace horatio', 'hubert hugh bert', 'ignatius iggy nace', 'isaac ike',
    'isabella isabel isabelle bella belle', 'jacob jake jacobus', 'james jas jim jimmy jimmie jamie',
    'jane jean janet jennie jenny janie', 'jeremiah jerry jere', 'jerome jerry',
    'john jno jack johnny johnnie jock ian', 'jonathan jon nathan jonny', 'joseph jos joe joey', 'josephine josie jo',
    'joshua josh', 'judith judy', 'julia juliet julie', 'julius jule', 'katrina trina kate', 'kenneth ken kenny',
    'lawrence laurence larry lon', 'leonard leo len lenny', 'leroy roy lee', 'letitia lettie letty tish',
    'lewis louis lew lou louie', 'lillian lily lilly lil', 'louisa louise lou lulu', 'lucille lucy lucinda cindy',
    'lucretia crecy', 'lydia lyddie', 'magdalena magdalene lena maggie', 'margaret margarita margaretha margt marget '
      + 'maggie madge meg peg peggy marge margie margery marjorie daisy greta gretchen rita',
    'martha mattie marty patsy patty', 'martin marty', 'mary marie maria mae may mamie molly mollie polly minnie',
    'matilda mathilda tillie tilly mattie maud', 'matthew mathew matt', 'maurice morris morrie', 'maxwell maximilian max',
    'mehitable mehitabel hitty', 'melissa lissa missy', 'michael mike mick mickey micky', 'mildred millie milly',
    'minerva minnie nerva', 'moses mose', 'nathaniel nathan nate nat nathl', 'nicholas nick nicky claus klaus',
    'oliver ollie', 'olive olivia ollie livvy', 'oscar ozzie', 'pamela pam', 'patricia pat patsy patty trish',
    'patrick pat paddy patk', 'penelope penny', 'peter pete', 'philip phillip phil', 'philomena mena minnie',
    'priscilla cilla prissy', 'prudence prue', 'rachel rachael rae', 'ralph rafe', 'raymond ray', 'rebecca becky reba',
    'reginald reg reggie', 'richard dick rich rick richie dickie richd', 'robert rob bob bobby robbie robt bert robin',
    'roderick rod', 'roger hodge', 'roland rollie', 'ronald ron ronnie', 'rosanna roseanna rosa rose rosie roxanna',
    'rudolph rudolf rudy', 'russell russ rusty', 'samuel sam sammy saml', 'samantha sam', 'sarah sara sally sallie sadie',
    'sebastian bastian', 'silas si', 'simeon simon sim', 'solomon sol solly', 'sophia sophie sophy fia', 'stanley stan',
    'stephen steven steve', 'susan susanna susannah suzanne sue susie suzie sukey', 'sylvester vester syl',
    'thaddeus thad', 'theodore theo ted teddy', 'theodora theo dora', 'theresa teresa tess tessie terry tracy',
    'thomas thos tom tommy tommie thom', 'timothy tim timmy', 'tobias toby', 'ursula ursie', 'victor vic',
    'victoria vicky vickie tory', 'vincent vince vinnie', 'virginia ginny ginnie jennie', 'walter walt wally watt',
    'wilfred wilfrid will fred', 'wilhelmina minnie mina billie willa',
    'william wm will willie willy bill billy billie liam', 'winifred winnie freda', 'zachariah zachary zach zack'
  ];

  /* {folded first name: {other folded names of its lines: true}}, worked out
   * the first time it is asked for. */
  var nickMap = null;
  function nicknamesOf(word, table) {
    if (!nickMap) {
      nickMap = new Map();
      NICKNAMES.forEach(function (line) {
        var names = line.split(' ').map(function (n) { return fold(n, table)[0]; });
        names.forEach(function (a) {
          var set = nickMap.get(a) || new Set();
          names.forEach(function (b) { if (b !== a) set.add(b); });
          nickMap.set(a, set);
        });
      });
    }
    return nickMap.get(word) || null;
  }

  /* Is `word` this name with one or two letters left out and nothing else
   * wrong ("marget" for margaret)? */
  function leftOut(word, name) {
    if (word.length < 6 || name.length <= word.length || name.length > word.length + 2) return false;
    for (var i = 0, j = 0; j < name.length && i < word.length; j++) {
      if (name[j] === word[i]) i++;
    }
    return i === word.length;
  }

  /* How far the typed `word` is from a name's word `token`: 0 when it starts
   * it, 0.5 for a nickname, else the number of slips; more than two slips,
   * or more than its length allows, is Infinity (not close). */
  function distance(word, token, nicks) {
    if (token.indexOf(word) === 0) return 0;
    if (nicks && nicks.has(token)) return 0.5;
    var max = slipsAllowed(word);
    var d = max ? slips(word, token, max) : max + 1;
    return d <= max ? d : (leftOut(word, token) ? 2 : Infinity);
  }

  /* The people and places whose names are close to what was typed and that
   * `found` (search()'s answer to the same query) does not already hold:
   * every word typed starts a word of the name, is a nickname for one (people
   * only) or is a slip away from one ("Hartly"). A married surname or an occupation counts
   * too, so "Peggy Hartley" finds Margaret Cole who married a Hartley and "Tom
   * bookkeeper" finds Thomas who kept the books. Nearest first, then
   * in the list's own order. Each result carries `near`, the words of the
   * name it was found by, for setting them in bold. A name's words repeat
   * all through a big family, so each is measured against a typed word once,
   * however many people carry it. */
  function closeMatches(data, query, found) {
    var none = { people: [], places: [] };
    var table = data && data.fold;
    if (!data || !longEnough(query)) return none;
    var words = queryWords(query, table).map(function (forms) {
      return { text: forms[0], forms: forms, nicks: nicknamesOf(forms[0], table) };
    });
    if (!words.length || words.some(function (w) { return !w.text; })) return none;
    // Only people have nicknames: Molly is Mary, and never St. Mary's.
    function near(list, had, nicknamed) {
      var seen = words.map(function () { return new Map(); });
      var skip = new Set((had || []).map(function (e) { return e.href; }));
      var hits = [];
      (list || []).forEach(function (entry, order) {
        if (skip.has(entry.href)) return;
        var own = tokensOf(entry.t);
        var total = 0;
        var by = [];
        var note = null;
        for (var i = 0; i < words.length; i++) {
          var w = words[i];
          var best = Infinity;
          var at = null;
          for (var j = 0; j < own.length && best > 0; j++) {
            var d = seen[i].get(own[j]);
            if (d === undefined) {
              d = distance(w.text, own[j], nicknamed ? w.nicks : null);
              seen[i].set(own[j], d);
            }
            if (d < best) { best = d; at = own[j]; }
          }
          if (best === Infinity) {
            var aside = asideOf(w.forms, entry.m) || asideOf(w.forms, entry.o);
            if (!aside) return;
            best = 0;
            note = note || aside;
          }
          total += best;
          if (at) by.push(at);
        }
        if (!total) return;
        var out = result(entry, note);
        out.near = by;
        hits.push({ total: total, order: order, entry: out });
      });
      hits.sort(function (a, b) { return (a.total - b.total) || (a.order - b.order); });
      return hits.map(function (h) { return h.entry; });
    }
    return { people: near(data.people, found && found.people, true), places: near(data.places, found && found.places) };
  }

  /* The site's lists as one object for search(): the names, places and
   * events of data/search-data.js (window.FHA_SEARCH) and the records of
   * data/sources-data.js (window.FHA_SOURCES), whichever have loaded.
   * Null when the name list is missing. */
  function collect(win) {
    var names = win && win.FHA_SEARCH;
    if (!names) return null;
    var records = win.FHA_SOURCES;
    return {
      fold: names.fold, people: names.people || [], places: names.places || [],
      events: names.events || [], organizations: names.organizations || [],
      pages: names.pages || [],
      sources: (records && records.sources) || []
    };
  }

  /* The suggestions under the header box: a few of each kind, grouped as
   * on the search page. */
  var SUGGEST_LIMITS = { people: 5, places: 3, sources: 3, events: 3, organizations: 3, pages: 3 };
  var GROUP_TITLES = { people: 'People', places: 'Places', sources: 'Records', events: 'Events',
                       organizations: 'Organizations', pages: 'Pages' };
  var KINDS = ['people', 'places', 'sources', 'events', 'organizations', 'pages'];
  var CLOSE_TITLE = 'Close matches';
  var CLOSE_LIMIT = 5;     // people and places together

  function suggestions(data, query) {
    if (!data || !longEnough(query)) return [];
    var found = search(data, query);
    return suggested(found, closeMatches(data, query, found));
  }

  /* The suggestions for what was found: the first few of each kind. */
  function suggested(found, close) {
    var out = [];
    function add(kind, group) {
      return function (entry, i) {
        out.push({ kind: kind, group: i === 0 ? group : null, text: entry.name || entry.title,
                   detail: detailOf(entry, kind), href: entry.href });
      };
    }
    KINDS.forEach(function (kind) {
      found[kind].slice(0, SUGGEST_LIMITS[kind]).forEach(add(kind, GROUP_TITLES[kind]));
    });
    // Nicknames and near spellings, under what was spelled as typed.
    var people = close.people.slice(0, CLOSE_LIMIT);
    people.forEach(add('people', CLOSE_TITLE));
    close.places.slice(0, CLOSE_LIMIT - people.length).forEach(add('places', people.length ? null : CLOSE_TITLE));
    return out;
  }

  /* A person's years in the lists' words ("1902 to 1909", "born 1840"),
   * the same as vendor/fha-index.js's `listYears`, so a suggestion and the
   * row it leads to read alike. `yx`, where the entry has it, says more
   * ("1902 to about 1909") and is used as it stands. */
  function listYears(years) {
    var y = String(years || '');
    if (/^b\. /.test(y)) return 'born ' + y.slice(3);
    if (/^d\. /.test(y)) return 'died ' + y.slice(3);
    return y.replace('-', ' to ');
  }

  /* The short grey words after a match, so two people of one name can be
   * told apart: a person's years and how they are related (or where they
   * were born), a place's larger places, a record's kind and date, an event's year when
   * its title does not already say it. */
  function detailOf(entry, kind) {
    var parts = [];
    if (kind === 'people') {
      var years = entry.yx !== undefined ? entry.yx : listYears(entry.years);
      if (years) parts.push(years);
      if (entry.married) parts.push(entry.married);
      else if (entry.line) parts.push(entry.line);
    } else if (kind === 'places') {
      if (entry.within) parts.push(entry.within);
    } else if (kind === 'organizations' || kind === 'pages') {
      if (entry.line) parts.push(entry.line);
    } else if (kind === 'sources') {
      // What kind of record, and when, so two of one title are told apart.
      if (entry.type) parts.push(entry.type);
      if (entry.dt || entry.year) parts.push(entry.dt || entry.year);
    } else if (entry.year && String(entry.title).indexOf(entry.year) < 0) {
      parts.push(entry.year);
    }
    return parts.join(', ');
  }

  /* `text` cut into [{text, hit}] so the words the query found can be set
   * in bold: a word of the text is a hit when it starts with one of the
   * query's words, spelled as the box folds them ("Kowalsky" lights
   * "Kowalski"), or for a close match with one of `near`, the folded words
   * it was found by. Spaces and punctuation stay between the words, unmarked. */
  function matchSegments(text, query, table, near) {
    var words = near ? near.map(function (w) { return [w]; }) : queryWords(query, table);
    var out = [];
    String(text == null ? '' : text).split(/([^\s,()]+)/).forEach(function (part, i) {
      if (!part) return;
      var hit = false;
      if (i % 2 === 1) {
        var folded = fold(part, table);
        hit = words.length > 0 && folded.some(function (f) {
          return words.some(function (forms) {
            return forms.some(function (form) { return f.indexOf(form) === 0; });
          });
        });
      }
      var last = out[out.length - 1];
      if (last && last.hit === hit) last.text += part; else out.push({ text: part, hit: hit });
    });
    return out;
  }

  var api = { fold: fold, search: search, closeMatches: closeMatches, collect: collect,
              CLOSE_TITLE: CLOSE_TITLE,
              suggestions: suggestions, suggested: suggested, SUGGEST_LIMITS: SUGGEST_LIMITS,
              CLOSE_LIMIT: CLOSE_LIMIT, queryWords: queryWords, wordValue: wordValue, asideFits: asideFits,
              nicknamesOf: nicknamesOf, distance: distance, detailOf: detailOf, longEnough: longEnough,
              matchSegments: matchSegments };
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  window.FhaSearch = api;

  // The page.

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  /* Load the site's list files (data/search-data.js, data/sources-data.js)
   * by adding <script> tags, which works from a USB stick where fetch()
   * does not. Each file is asked for once per page, and not at all when the
   * page already loaded it with its own <script> tag (search.html, the
   * index pages); `done` runs when every file named has loaded or failed.
   * A name with a folder in it ("vendor/fha-parts.js") is taken from the
   * site's root, any other from data/. */
  var requested = {};
  var GLOBAL_OF = { 'find.js': 'FHA_FIND', 'search-data.js': 'FHA_SEARCH', 'sources-data.js': 'FHA_SOURCES' };
  function load(root, files, done) {
    var waiting = 0;
    var finished = false;
    function one() {
      waiting -= 1;
      if (waiting <= 0 && !finished) { finished = true; if (done) done(); }
    }
    files.forEach(function (name) {
      var state = requested[name];
      if (GLOBAL_OF[name] && window[GLOBAL_OF[name]]) state = requested[name] = 'done';
      if (state === 'done') return;
      waiting += 1;
      if (state) { state.push(one); return; }
      var queue = requested[name] = [one];
      var tag = document.createElement('script');
      tag.src = root + (name.indexOf('/') < 0 ? '/data/' : '/') + name;
      tag.onload = tag.onerror = function () {
        requested[name] = 'done';
        queue.forEach(function (fn) { fn(); });
      };
      document.head.appendChild(tag);
    });
    if (!waiting && !finished) { finished = true; if (done) done(); }
  }

  /* The small drawing beside each suggestion, so a person, a place and a
   * record of one name are told apart at a glance: the same drawings as
   * the site's icons (_icons.html), drawn in the text's colour. Hidden from
   * a screen reader, which hears the group's heading instead. */
  var KIND_ICONS = {
    people: 'M12.5 6.5A2.5 2.5 0 1 1 7.5 6.5A2.5 2.5 0 1 1 12.5 6.5ZM4.5 17C4.5 13.6 7 11.5 10 11.5S15.5 13.6 15.5 17',
    places: 'M10 17.5C10 17.5 15 12.5 15 8A5 5 0 0 0 5 8C5 12.5 10 17.5 10 17.5ZM11.5 8A1.5 1.5 0 1 1 8.5 8A1.5 1.5 0 1 1 11.5 8Z',
    sources: 'M5 2.5H12L15 5.5V17.5H5ZM12 2.5V5.5H15M7.5 9H12.5M7.5 12H12.5M7.5 15H10.5',
    events: 'M10 3L11.8 7.6L16.5 7.8L12.8 10.8L14.1 15.5L10 12.8L5.9 15.5L7.2 10.8L3.5 7.8L8.2 7.6Z',
    organizations: 'M13 7A3 3 0 1 1 7 7A3 3 0 1 1 13 7ZM7.8 9.2L6.5 17L10 15L13.5 17L12.2 9.2',
    pages: 'M4 4H16V16H4ZM4 7.5H16M7 10.5H13M7 13H11'
  };
  function kindIcon(d) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'icon combo-icon');
    svg.setAttribute('viewBox', '0 0 20 20');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.5');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    var path = document.createElementNS(ns, 'path');
    path.setAttribute('d', d);
    svg.appendChild(path);
    return svg;
  }

  /* A text box that suggests as she types: the header search box, and the
   * person, place and record boxes on the index pages (vendor/fha-index.js).
   * opts.options(query, again) gives [{text, detail, group, kind, face}], or
   * null while the list is on its way: it then calls `again` when it is in.
   * In each choice, `text` and `detail` are its words,
   * `group` the heading above it, `kind` the search file's list it came from (people, places, ...), which draws its
   * icon (KIND_ICONS), and `face` a picture's address drawn small beside
   * the words in place of the icon; opts.choose(option) runs on
   * Enter or a click. Up and Down move through the list; Enter
   * takes the highlighted one, or with none highlighted runs opts.enter()
   * (when given) or takes the first; Escape closes the list, and a second
   * Escape runs opts.clear(). Every suggestion is built with text nodes,
   * never as HTML. */
  var comboCount = 0;
  function combobox(input, opts) {
    comboCount += 1;
    var listId = 'fha-combo-' + comboCount;
    var list = el('ul', 'combo-list');
    list.id = listId;
    list.setAttribute('role', 'listbox');
    list.hidden = true;
    input.parentNode.insertBefore(list, input.nextSibling);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-controls', listId);
    var items = [];
    var active = -1;
    var timer = null;

    function close() {
      list.hidden = true;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      active = -1;
    }

    function highlight(i) {
      if (active >= 0 && items[active]) items[active].node.setAttribute('aria-selected', 'false');
      active = i;
      if (active >= 0 && items[active]) {
        items[active].node.setAttribute('aria-selected', 'true');
        input.setAttribute('aria-activedescendant', items[active].node.id);
        if (items[active].node.scrollIntoView) items[active].node.scrollIntoView({ block: 'nearest' });
      } else {
        input.removeAttribute('aria-activedescendant');
      }
    }

    function render() {
      while (list.firstChild) list.removeChild(list.firstChild);
      items = [];
      active = -1;
      input.removeAttribute('aria-activedescendant');
      // The answer to words that have changed since is not shown.
      var asked = input.value;
      var found = opts.options(asked, function () {
        if (document.activeElement === input && input.value === asked) render();
      });
      (found || []).forEach(function (opt, i) {
        if (opt.group) {
          var head = el('li', 'combo-group', opt.group);
          head.setAttribute('role', 'presentation');
          list.appendChild(head);
        }
        var li = el('li', 'combo-option' + (opt.extra ? ' combo-extra' : ''));
        li.id = listId + '-' + i;
        li.setAttribute('role', 'option');
        li.setAttribute('aria-selected', 'false');
        if (opt.face) {   // a face beside a name (the family map's person picker)
          var face = el('img', 'combo-face');
          face.setAttribute('src', opt.face);
          face.setAttribute('alt', '');
          face.setAttribute('width', '28');
          face.setAttribute('height', '28');
          li.appendChild(face);
        } else if (opt.kind && KIND_ICONS[opt.kind]) {
          li.appendChild(kindIcon(KIND_ICONS[opt.kind]));
        }
        li.appendChild(el('span', 'combo-text', opt.text));
        if (opt.detail) li.appendChild(el('span', 'combo-detail', opt.detail));
        li.addEventListener('mousedown', function (ev) {
          ev.preventDefault();
          take(opt);
        });
        list.appendChild(li);
        items.push({ node: li, opt: opt });
      });
      var open = list.firstChild !== null;
      list.hidden = !open;
      input.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    function take(opt) {
      close();
      opts.choose(opt);
    }

    input.addEventListener('input', function () {
      // The words changed, so the suggestions on show are stale: forget
      // the highlighted one at once, or an Enter before the list redraws
      // would open the old one.
      clearTimeout(timer);
      highlight(-1);
      items = [];
      timer = setTimeout(render, 60);
    });
    input.addEventListener('focus', function () {
      if (opts.focus) opts.focus(render);
    });
    input.addEventListener('blur', function () { setTimeout(close, 150); });
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        if (list.hidden) render();
        if (!items.length) return;
        ev.preventDefault();
        var step = ev.key === 'ArrowDown' ? 1 : -1;
        highlight((active + step + items.length) % items.length);
      } else if (ev.key === 'Enter') {
        clearTimeout(timer);
        if (active >= 0 && items[active]) {
          ev.preventDefault();
          take(items[active].opt);
        } else if (opts.enter) {
          close();
          opts.enter(ev);
        } else {
          render();
          ev.preventDefault();
          if (items.length) take(items[0].opt);
        }
      } else if (ev.key === 'Escape') {
        if (!list.hidden) { ev.preventDefault(); close(); }
        else if (opts.clear) { ev.preventDefault(); opts.clear(); }
      }
    });
    return { refresh: render, close: close };
  }
  api.load = load;
  api.combobox = combobox;

  /* The box in every page's header: the first time it is used it loads
   * the site's lists, then suggests people, places, records and events as
   * she types. Enter on a suggestion opens its page; Enter on the words
   * alone opens the search page with every match, as it does with no
   * script at all. */
  function header(form) {
    var input = form.querySelector('input[type="search"]');
    if (!input) return;
    var root = form.getAttribute('data-root') || '.';
    var ready = false;
    var parts = null;
    combobox(input, {
      focus: function (render) {
        load(root, ['find.js'], function () {
          var cut = !!(window.FHA_FIND && window.FHA_FIND.parts);
          load(root, cut ? ['vendor/fha-parts.js'] : ['search-data.js', 'sources-data.js'], function () {
            parts = (cut && window.FhaParts) || null;
            if (parts) parts.root = root;
            ready = true;
            if (document.activeElement === input && input.value) render();
          });
        });
      },
      options: function (query, again) {
        if (!ready || !longEnough(query)) return [];
        var data = parts ? null : collect(window);
        if (!parts && !data) return [];
        var found = parts ? parts.ask(function () { return parts.suggestions(query); }, again) : suggestions(data, query);
        if (!found) return null;
        found.push({ extra: true, search: true, text: found.length
          ? 'Every match for “' + query.trim() + '”'
          : 'Nothing here is spelled like that. Open the search page' });
        return found;
      },
      choose: function (opt) {
        if (opt.search) { form.submit(); return; }
        window.location.href = root + '/' + opt.href;
      },
      enter: function () { /* the form sends the words to search.html */ }
    });
  }

  // Started at once when the page is already loaded (the 404 page puts this
  // script back in after it has found its folder), else when it is.
  function start() { document.querySelectorAll('form.site-search').forEach(header); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
