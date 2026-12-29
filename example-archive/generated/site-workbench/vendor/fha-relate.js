/* fha-relate.js: the "How are two people related?" page of the family site
 * (related.html).
 *
 * A relative picks two people, or three, and reads how they are related in
 * the words `fha relate` uses ("Thomas Hartley is Alex Bradford's
 * great-great-grandfather"), with a tree of only the people who connect
 * them, drawn in the Charts page's boxes. A 2,000-person family has two
 * million pairs, so no answer is written ahead: the browser works it out.
 *
 * The rules are `fha relate`'s (tools/_lib.py, the "Kinship" section), the
 * same steps in the same order: blood lines through common ancestors
 * (`bloodRoutes`, `bloodAnswer`), then a tie through a marriage or a parent
 * who is not a birth parent (`marriageRanked`), then the shortest chain of
 * family ties (`kinshipPath`). The words are in one table, WORDS, beside
 * _lib's own, typed with the curly apostrophe every page prints ("Alex
 * Bradford’s"). tests/test_site_related.py runs this file and _lib over the
 * same graphs, every pair, and fails on any word that differs.
 *
 * Data. The page loads data/chart-data.js (window.FHA_CHART, the Charts
 * page's file: everyone with parents and husbands or wives) and
 * data/related-data.js (window.FHA_RELATE: birth and death days, marriage
 * days and half-sibling records, for named people only). Both have been
 * through the site's privacy rules: a living relative is a "Private" card
 * under a key like "x3" with nothing else, and anyone the site leaves out
 * is not in them. A Private card is never named: a sentence that has to
 * mention one says "a living relative", and the tree draws "Private".
 *
 * How they are connected. When no family tie joins two people the page
 * loads data/connect-data.js (window.FHA_CONNECT: the records and the
 * friend, associate, neighbor and power ties that join people, through the
 * same privacy rules) and lists `fha relate`'s Connected chain under the
 * family answer ("No family tie is recorded"), step by step: "Thomas Hartley is named with Ida Castle in
 * 1900 census, Fairview". The search is `_lib.connection_path`'s
 * (`connectSearch`), and data/sources-data.js is loaded only when a chain
 * names a record, for its title. A Private card is passed only along a
 * family tie, as "a living relative"; no record step or tie touches one,
 * because the file never names one. The tree keeps drawing family only.
 *
 * Nothing is stored. The pure functions are exported for node.
 *
 * CODE MAP
 *   Words and helpers   WORDS, cmp, pick, sexed, hopLabel, socialWord
 *   The graph           buildGraph, ancestors, geneticChildren, parentsOf
 *   Naming              kinshipWord (lineal, collateral)
 *   Blood               lineChildren, halfState, separateLines, bloodRoutes,
 *                       bloodAnswer
 *   By marriage         kinBounds, lifeReader, stepState, marriageRanked,
 *                       marriageAnswer, kinshipAnswer
 *   Chain               kinshipPath, pathHop
 *   Through records     connectGraph, connectLinks, connectSearch,
 *                       connectionPath, connectedLines, connectedHtml
 *   The page's answer   describe, sentencesHtml
 *   The tree            connectionEdges, layout, treeSvg
 *   The page            parseState, hashFor, page, init
 */
(function (global) {
  'use strict';

  var Charts = (typeof module !== 'undefined' && module.exports && typeof require === 'function') ?
    require('./fha-charts.js') : global.FhaCharts;

  // ── Words and helpers ─────────────────────────────────────────────────────

  /* Every word the page writes about a relationship, kept as _lib keeps
   * them (_KIN_ORDINALS, _KIN_TIMES, _KIN_HOP_WORDS, _KIN_SOCIAL_PARENT_WORDS,
   * _KIN_SIBLING_PREFIX, _KIN_SIBLING_WORDS, _KIN_STEP_HEDGE, and the tie
   * words `_kin_hop_label` adds). '' is the word for a person whose sex is
   * not recorded as M or F. Any other tie (friend, associate, neighbor,
   * employer) reads as itself. */
  var WORDS = {
    ordinals: ['zeroth', 'first', 'second', 'third', 'fourth', 'fifth', 'sixth',
      'seventh', 'eighth', 'ninth', 'tenth'],
    times: ['', 'once', 'twice', 'three times', 'four times', 'five times'],
    hop: {
      parent: { M: 'father', F: 'mother', '': 'parent' },
      child: { M: 'son', F: 'daughter', '': 'child' },
      spouse: { M: 'husband', F: 'wife', '': 'spouse' },
      sibling: { M: 'brother', F: 'sister', '': 'sibling' }
    },
    // A tie whose word is not the rel itself: "his grandfather's enslaved person".
    tie: { enslaved: 'enslaved person' },
    lineal: {
      up: { M: 'father', F: 'mother', '': 'parent' },
      upGrand: { M: 'grandfather', F: 'grandmother', '': 'grandparent' },
      down: { M: 'son', F: 'daughter', '': 'child' },
      downGrand: { M: 'grandson', F: 'granddaughter', '': 'grandchild' }
    },
    collateral: {
      up: { M: ['uncle'], F: ['aunt'], '': ['aunt', 'uncle'] },
      down: { M: ['nephew'], F: ['niece'], '': ['niece', 'nephew'] }
    },
    social: {
      step: [{ M: 'stepfather', F: 'stepmother', '': 'step-parent' },
        { M: 'stepson', F: 'stepdaughter', '': 'stepchild' }],
      adoptive: [{ M: 'adoptive father', F: 'adoptive mother', '': 'adoptive parent' },
        { M: 'adopted son', F: 'adopted daughter', '': 'adopted child' }],
      foster: [{ M: 'foster father', F: 'foster mother', '': 'foster parent' },
        { M: 'foster son', F: 'foster daughter', '': 'foster child' }],
      guardian: [{ '': 'guardian' }, { '': 'ward' }],
      'surrogate-gestational': [{ '': 'gestational surrogate' },
        { '': 'child carried as a surrogate' }],
      social: [{ M: 'social father', F: 'social mother', '': 'social parent' },
        { M: 'social son', F: 'social daughter', '': 'social child' }]
    },
    siblingPrefix: { adoptive: 'adoptive ', foster: 'foster ', step: 'step' },
    siblings: { M: 'brother', F: 'sister', '': 'sibling' },
    stepHedge: 'The marriage and birth dates that would settle this aren’t all recorded',
    privateName: 'a living relative',
    // A record whose title did not load.
    aRecord: 'a record'
  };
  // The parent kinds that are not by birth (SOCIAL_PARENT_SUBTYPES).
  var SOCIAL_KINDS = { adoptive: 1, step: 1, foster: 1, guardian: 1, 'surrogate-gestational': 1, social: 1 };

  function has(obj, key) { return !!obj && Object.prototype.hasOwnProperty.call(obj, key); }

  function keys(obj) { return obj ? Object.keys(obj) : []; }

  function sortedKeys(obj) { return keys(obj).sort(cmp); }

  /* Python's ordering: numbers by value, strings by character, lists item
   * by item. The tie-breaks in the rules depend on it. */
  function cmp(a, b) {
    if (Array.isArray(a)) {
      for (var i = 0; i < Math.min(a.length, b.length); i++) {
        var c = cmp(a[i], b[i]);
        if (c) return c;
      }
      return a.length - b.length;
    }
    if (typeof a === 'number') return a < b ? -1 : a > b ? 1 : 0;
    return a < b ? -1 : a > b ? 1 : 0;
  }

  /* The first item `cmp` puts lowest (Python's `min`, which keeps the first
   * of equals). */
  function least(list, keyOf) {
    var best = null;
    list.forEach(function (item) {
      if (best === null || cmp(keyOf(item), keyOf(best)) < 0) best = item;
    });
    return best;
  }

  function pick(words, sex, fallback) {
    var s = String(sex || '').toUpperCase();
    return has(words, s) ? words[s] : fallback;
  }

  function sexed(words, sex) { return pick(words, sex, words['']); }

  function repeat(text, n) { var out = ''; for (var i = 0; i < n; i++) out += text; return out; }

  function hopLabel(rel, sex) {
    if (has(WORDS.hop, rel)) return sexed(WORDS.hop[rel], sex);
    return has(WORDS.tie, rel) ? WORDS.tie[rel] : rel;
  }

  function socialWord(kind, sex, parent) {
    var pair = WORDS.social[kind];
    if (!has(WORDS.social, kind)) return hopLabel(parent ? 'parent' : 'child', sex);
    return sexed(pair[parent ? 0 : 1], sex);
  }

  function inLaw(word) { return word + '-in-law'; }

  function pairKey(a, b) { return a < b ? a + '|' + b : b + '|' + a; }

  function isGenetic(subtype) {
    return !has(SOCIAL_KINDS, String(subtype || '').trim().toLowerCase());
  }

  // ── The graph ─────────────────────────────────────────────────────────────

  /* The family graph from the page's two data files, built as
   * `relate_kin_graph` builds it (tests/test_site_related.py) and read by the rules of
   * `_kinship_graph_from_rows`: rows in index order (person, kind of tie,
   * other person), a tie seen twice is one hop, a parent tie of an
   * unlisted kind counts as by birth, and two people with a parent in
   * common are joined as siblings. An unsourced guess (mark 'h') is left
   * out. The rows and the sibling pairs are kept (`rows`, `sibs`), so
   * `connectGraph` can sort the ties in among them as `kin_graph` does. */
  function buildGraph(chart, extra) {
    var people = (chart && chart.people) || {};
    extra = extra || {};
    var dates = {};
    (extra.marriages || []).forEach(function (m) {
      dates[pairKey(m[0], m[1])] = [[m[2], m[3]], [m[4], m[5]]];
    });
    var rows = [];
    keys(people).forEach(function (key) {
      var p = people[key];
      (p.p || []).forEach(function (t) {
        if (t[2] === 'h') return;
        var sub = t[1] || null;
        rows.push([key, 'parent', t[0], sub, null, null]);
        rows.push([t[0], 'child', key, sub, null, null]);
      });
      (p.sp || []).forEach(function (t) {
        if (t[2] === 'h') return;
        var d = dates[pairKey(key, t[0])] || [null, null];
        rows.push([key, 'spouse', t[0], null, d[0], d[1]]);
      });
    });
    rows = rows.filter(function (r) { return has(people, r[0]) && has(people, r[2]); });
    rows.sort(function (x, y) { return cmp([x[0], x[1], x[2]], [y[0], y[1], y[2]]); });

    var g = { people: {}, gp: {}, op: {}, spouses: {}, adj: {}, half: {}, ancMemo: {}, kids: null,
      rows: rows, sibs: [] };
    keys(people).forEach(function (key) {
      var p = people[key];
      g.people[key] = { name: p.pv ? WORDS.privateName : (p.n || key),
        sex: p.pv ? '' : String(p.s || '').toUpperCase(), pv: !!p.pv };
    });
    var parentsAny = {};
    var seen = {};
    rows.forEach(function (r) {
      var pid = r[0], rel = r[1], other = r[2], sub = r[3];
      var tag = pid + '\u0000' + rel + '\u0000' + other;
      if (!seen[tag]) {
        seen[tag] = true;
        (g.adj[pid] = g.adj[pid] || []).push([other, rel, sub]);
      }
      if (rel === 'parent') {
        (parentsAny[pid] = parentsAny[pid] || {})[other] = true;
        if (isGenetic(sub)) (g.gp[pid] = g.gp[pid] || {})[other] = true;
        else {
          var o = g.op[pid] = g.op[pid] || {};
          if (!has(o, other)) o[other] = String(sub).trim().toLowerCase();
        }
      } else if (rel === 'spouse') {
        var s = g.spouses[pid] = g.spouses[pid] || {};
        if (!has(s, other)) s[other] = [r[4], r[5]];
      }
    });
    var childrenOf = {};
    keys(parentsAny).forEach(function (child) {
      keys(parentsAny[child]).forEach(function (par) {
        (childrenOf[par] = childrenOf[par] || {})[child] = true;
      });
    });
    sortedKeys(childrenOf).forEach(function (par) {
      var kids = sortedKeys(childrenOf[par]);
      kids.forEach(function (a) {
        kids.forEach(function (b) {
          if (a !== b) {
            (g.adj[a] = g.adj[a] || []).push([b, 'sibling', null]);
            g.sibs.push([a, b]);
          }
        });
      });
    });
    (extra.half || []).forEach(function (pr) { g.half[pairKey(pr[0], pr[1])] = true; });
    return g;
  }

  /* {ancestor: generations above pid}, pid itself at 0, nearest distance. */
  function ancestors(g, pid) {
    if (has(g.ancMemo, pid)) return g.ancMemo[pid];
    var dist = {};
    dist[pid] = 0;
    var queue = [pid];
    for (var i = 0; i < queue.length; i++) {
      var cur = queue[i];
      keys(g.gp[cur]).forEach(function (par) {
        if (!has(dist, par)) { dist[par] = dist[cur] + 1; queue.push(par); }
      });
    }
    g.ancMemo[pid] = dist;
    return dist;
  }

  function geneticChildren(g, pid) {
    if (!g.kids) {
      g.kids = {};
      keys(g.gp).forEach(function (child) {
        keys(g.gp[child]).forEach(function (par) { (g.kids[par] = g.kids[par] || {})[child] = true; });
      });
    }
    return g.kids[pid] || {};
  }

  /* Every parent of any kind. */
  function parentsOf(g, p) {
    var out = {};
    keys(g.gp[p]).forEach(function (k) { out[k] = true; });
    keys(g.op[p]).forEach(function (k) { out[k] = true; });
    return out;
  }

  function intersects(a, b) {
    return keys(a).some(function (k) { return has(b, k); });
  }

  // ── Naming (kinship_word) ─────────────────────────────────────────────────

  function ordinal(n) { return n >= 0 && n < WORDS.ordinals.length ? WORDS.ordinals[n] : n + 'th'; }

  function timesRemoved(n) {
    return (n < WORDS.times.length ? WORDS.times[n] : n + ' times') + ' removed';
  }

  function greats(n) { return repeat('great-', n); }

  function lineal(gens, sex, up) {
    var base = sexed(up ? WORDS.lineal.up : WORDS.lineal.down, sex);
    if (gens === 1) return base;
    return greats(gens - 2) + sexed(up ? WORDS.lineal.upGrand : WORDS.lineal.downGrand, sex);
  }

  function collateral(nGreats, sex, up, half) {
    var table = up ? WORDS.collateral.up : WORDS.collateral.down;
    return pick(table, sex, table['']).map(function (word) {
      word = greats(nGreats) + word;
      if (half) word = (nGreats ? 'half ' : 'half-') + word;
      return word;
    }).join(' or ');
  }

  /* A is B's <word>, from each one's generations to the common ancestor;
   * `sex` is A's. */
  function kinshipWord(ga, gb, sex, half, dbl) {
    if (ga === 0 && gb === 0) return 'the same person';
    if (ga === 0) return lineal(gb, sex, true);
    if (gb === 0) return lineal(ga, sex, false);
    if (ga === 1 && gb === 1) {
      var word = sexed(WORDS.siblings, sex);
      return half ? 'half-' + word : word;
    }
    if (ga === 1) return collateral(gb - 2, sex, true, half);
    if (gb === 1) return collateral(ga - 2, sex, false, half);
    var name = ordinal(Math.min(ga, gb) - 1) + ' cousin';
    var removal = Math.abs(ga - gb);
    if (removal) name += ' ' + timesRemoved(removal);
    if (half) return 'half ' + name;
    if (dbl) return 'double ' + name;
    return name;
  }

  // ── Blood ─────────────────────────────────────────────────────────────────

  function lineChildren(g, c, anc) {
    var out = {};
    keys(geneticChildren(g, c)).forEach(function (k) {
      if (has(anc, k) && anc[k] === anc[c] - 1) out[k] = true;
    });
    return out;
  }

  function halfState(g, group, ancA, ancB, lines) {
    if (group.length > 1) return false;
    var c = group[0];
    if (ancA[c] === 0 || ancB[c] === 0) return false;
    var ca = sortedKeys(lines[0])[0], cb = sortedKeys(lines[1])[0];
    if (g.half[pairKey(ca, cb)] && ca !== cb) return true;
    var otherA = keys(g.gp[ca]).filter(function (k) { return k !== c; });
    var otherB = keys(g.gp[cb]).filter(function (k) { return k !== c; });
    if (otherA.length && otherB.length) {
      return !otherA.some(function (k) { return otherB.indexOf(k) >= 0; });
    }
    return null;
  }

  function separateLines(g, d, a, b, ancA, ancB) {
    var kidsA = {}, kidsB = {};
    keys(geneticChildren(g, d)).forEach(function (k) {
      if (has(ancA, k)) kidsA[k] = true;
      if (has(ancB, k)) kidsB[k] = true;
    });
    var both = {};
    keys(kidsA).concat(keys(kidsB)).forEach(function (k) { both[k] = true; });
    if (keys(both).length < 2) return null;

    function onLine(k, anc) {
      var out = {};
      keys(anc).forEach(function (n) { if (has(ancestors(g, n), k)) out[n] = true; });
      return out;
    }
    function steps(k, target, anc, avoid) {
      var seen = {};
      seen[k] = true;
      var todo = [[k, 0]];
      for (var i = 0; i < todo.length; i++) {
        var n = todo[i][0], dist = todo[i][1];
        if (has(avoid, n) || !has(anc, n)) continue;
        if (n === target) return dist;
        keys(geneticChildren(g, n)).forEach(function (child) {
          if (!seen[child]) { seen[child] = true; todo.push([child, dist + 1]); }
        });
      }
      return null;
    }
    var found = [];
    sortedKeys(kidsA).forEach(function (ka) {
      var line = onLine(ka, ancA);
      sortedKeys(kidsB).forEach(function (kb) {
        if (kb === ka) return;
        var n = steps(kb, b, ancB, line);
        if (n !== null) {
          var ga = ancA[ka] + 1, gb = n + 1;
          found.push([Math.max(ga, gb), ga + gb, ka, kb, ga, gb]);
        }
      });
    });
    sortedKeys(kidsB).forEach(function (kb) {
      var line = onLine(kb, ancB);
      sortedKeys(kidsA).forEach(function (ka) {
        if (ka === kb) return;
        var n = steps(ka, a, ancA, line);
        if (n !== null) {
          var ga = n + 1, gb = ancB[kb] + 1;
          found.push([Math.max(ga, gb), ga + gb, ka, kb, ga, gb]);
        }
      });
    });
    if (!found.length) return null;
    var best = least(found, function (f) { return f; });
    return [best[2], best[3], best[4], best[5]];
  }

  /* Every separate blood line between A and B, nearest first, as A is B's
   * <relationship> (`blood_routes`). Each route also carries `_lines`, the
   * children each line leaves the common ancestor through, for the tree. */
  function bloodRoutes(g, a, b) {
    var ancA = ancestors(g, a), ancB = ancestors(g, b);
    var common = keys(ancA).filter(function (k) { return has(ancB, k); });
    if (!common.length) return [];
    var covered = {};
    common.forEach(function (d) {
      keys(ancestors(g, d)).forEach(function (up) { if (up !== d) covered[up] = true; });
    });
    var lines = {}, gens = {};
    common.forEach(function (c) {
      if (has(covered, c)) return;
      lines[c] = [lineChildren(g, c, ancA), lineChildren(g, c, ancB)];
      gens[c] = [ancA[c], ancB[c]];
    });
    common.forEach(function (d) {
      if (!has(covered, d)) return;
      var split = separateLines(g, d, a, b, ancA, ancB);
      if (split) {
        var la = {}, lb = {};
        la[split[0]] = true;
        lb[split[1]] = true;
        lines[d] = [la, lb];
        gens[d] = [split[2], split[3]];
      }
    });
    var minimal = sortedKeys(lines);
    var root = {};
    minimal.forEach(function (c) { root[c] = c; });
    function find(c) { while (root[c] !== c) c = root[c]; return c; }
    for (var i = 0; i < minimal.length; i++) {
      for (var j = i + 1; j < minimal.length; j++) {
        var c1 = minimal[i], c2 = minimal[j];
        if (cmp(gens[c1], gens[c2]) === 0 && intersects(lines[c1][0], lines[c2][0]) &&
            intersects(lines[c1][1], lines[c2][1])) {
          var r1 = find(c1), r2 = find(c2);
          if (r1 !== r2) {
            if (r1 > r2) root[r1] = r2; else root[r2] = r1;
          }
        }
      }
    }
    var order = [], groups = {};
    minimal.forEach(function (c) {
      var r = find(c);
      if (!has(groups, r)) { groups[r] = []; order.push(r); }
      groups[r].push(c);
    });
    var sex = (g.people[a] || {}).sex || '';
    var routes = order.map(function (r) {
      var group = groups[r];
      var ga = gens[group[0]][0], gb = gens[group[0]][1];
      var half = halfState(g, group, ancA, ancB, lines[group[0]]);
      return {
        relationship: kinshipWord(ga, gb, sex, half === true),
        common_ancestors: group.slice().sort(cmp),
        gens_a: ga,
        gens_b: gb,
        half: half,
        half_relationship: half === null ? kinshipWord(ga, gb, sex, true) : null,
        _lines: [sortedKeys(lines[group[0]][0]), sortedKeys(lines[group[0]][1])]
      };
    });
    var certainty = function (h) { return h === false ? 0 : h === null ? 1 : 2; };
    var keyOf = function (r) {
      return [Math.max(r.gens_a, r.gens_b), r.gens_a + r.gens_b, certainty(r.half), r.common_ancestors];
    };
    routes.sort(function (x, y) { return cmp(keyOf(x), keyOf(y)); });
    return routes;
  }

  function copyRoute(r) {
    var out = {};
    keys(r).forEach(function (k) { out[k] = Array.isArray(r[k]) ? r[k].slice() : r[k]; });
    return out;
  }

  /* A's nearest blood relationship to B, with every route, the double word
   * and the may-be-half note (`blood_answer`); null with no blood line. */
  function bloodAnswer(g, a, b) {
    var routes = bloodRoutes(g, a, b);
    if (!routes.length) return null;
    var answer = copyRoute(routes[0]);
    answer.note = null;
    var first = routes[0];
    var same = function (r) { return r.gens_a === first.gens_a && r.gens_b === first.gens_b; };
    var dbl = routes.length >= 2 && routes[0].half === false && routes[1].half === false &&
      same(routes[1]) && !routes.slice(2).some(same) && Math.min(first.gens_a, first.gens_b) >= 2;
    if (dbl) answer.relationship = kinshipWord(first.gens_a, first.gens_b, (g.people[a] || {}).sex || '', false, true);
    answer.double = dbl;
    answer.routes = routes.map(copyRoute);
    if (answer.half === null) {
      var aName = (g.people[a] || {}).name || a, bName = (g.people[b] || {}).name || b;
      var why = answer.gens_a === 1 && answer.gens_b === 1 ?
        'Only one parent is recorded for at least one of them' :
        'A parent on the line that connects them isn’t recorded';
      answer.note = why + ', so ' + aName + ' may be ' + bName + '’s ' + answer.half_relationship + '.';
    }
    return answer;
  }

  // ── By marriage ───────────────────────────────────────────────────────────

  /* (earliest, latest) days; the index's stand-ins for no bound read as none. */
  function kinBounds(pair) {
    if (!pair) return [null, null];
    var lo = pair[0] || null, hi = pair[1] || null;
    if (lo && /^(0001|9999)/.test(String(lo))) lo = null;
    if (hi && /^(0001|9999)/.test(String(hi))) hi = null;
    return [lo, hi];
  }

  /* life(key) as [[born earliest, born latest], [died earliest, died latest] or null]. */
  function lifeReader(life) {
    return function (key) {
      var got = life && has(life, key) ? life[key] : null;
      if (!got) return [[null, null], null];
      var born = kinBounds([got[0], got[1]]);
      var died = got.length > 2 ? kinBounds([got[2], got[3]]) : null;
      return [born, died && (died[0] !== null || died[1] !== null) ? died : null];
    };
  }

  function stepState(marriage, child, lifeOf) {
    var l = lifeOf(child), bLo = l[0][0], bHi = l[0][1], died = l[1];
    if (bLo === null && bHi === null) return 'open';
    var s = kinBounds(marriage[0]), e = kinBounds(marriage[1]);
    var sLo = s[0], sHi = s[1], eLo = e[0], eHi = e[1];
    if (eHi !== null && bLo !== null && eHi < bLo) return 'not';
    if (died !== null && sLo !== null && died[1] !== null && sLo > died[1]) return 'after';
    var ranTo = [eLo, sLo].filter(Boolean);
    var beganBy = [sHi, eHi].filter(Boolean);
    var surelyRanTo = ranTo.length ? ranTo.sort(cmp)[ranTo.length - 1] : null;
    var surelyBeganBy = beganBy.length ? beganBy.sort(cmp)[0] : null;
    var ranAfterBirth = !!(bHi && surelyRanTo && surelyRanTo >= bHi);
    var beganBeforeDeath = died === null || !!(died[0] && surelyBeganBy && surelyBeganBy <= died[0]);
    return ranAfterBirth && beganBeforeDeath ? 'step' : 'open';
  }

  /* The winning tie by marriage, [cost, rank, gens, via, answer], or null
   * (`_marriage_ranked`). The seven kinds are tried in _lib's order. */
  function marriageRanked(g, a, b, life) {
    if (a === b) return null;
    var lifeOf = lifeReader(life);
    function hasDeath(p) { return lifeOf(p)[1] !== null; }
    function name(p) { return (g.people[p] || {}).name || p; }
    function sex(p) { return (g.people[p] || {}).sex || ''; }
    function answer(relationship, kind, path, via, opts) {
      opts = opts || {};
      return { relationship: relationship, kind: kind,
        certain: opts.certain === undefined ? true : opts.certain,
        hedge: opts.hedge === undefined ? null : opts.hedge,
        explain: opts.explain === undefined ? null : opts.explain,
        via: via.slice(), path: path };
    }
    function genetic(child, par) { return has(g.gp[child], par); }
    function otherKind(child, par) { return has(g.op[child], par) ? g.op[child][par] : null; }
    function parentWord(child, par) {
      if (!genetic(child, par)) {
        var kind = otherKind(child, par);
        if (kind) return socialWord(kind, sex(par), true);
      }
      return hopLabel('parent', sex(par));
    }
    function childWord(par, child) {
      if (!genetic(child, par)) {
        var kind = otherKind(child, par);
        if (kind) return socialWord(kind, sex(child), false);
      }
      return hopLabel('child', sex(child));
    }
    var aName = name(a), bName = name(b);
    var cands = [];
    var kind, word;

    // 1. A recorded parent tie that is not by birth, between A and B themselves.
    kind = otherKind(b, a);
    if (kind && !genetic(b, a)) {
      word = socialWord(kind, sex(a), true);
      cands.push([1, 0, [0, 1], [], answer(word, kind, word, [])]);
    }
    kind = otherKind(a, b);
    if (kind && !genetic(a, b)) {
      word = socialWord(kind, sex(a), false);
      cands.push([1, 0, [1, 0], [], answer(word, kind, word, [])]);
    }

    // 2. Married to each other.
    if (has(g.spouses[a], b)) {
      word = hopLabel('spouse', sex(a));
      cands.push([1, 1, [0, 0], [], answer(word, 'spouse', word, [])]);
    }

    // 3. Children of one parent, at least one of them not by birth.
    var pa = parentsOf(g, a), pb = parentsOf(g, b);
    keys(pa).filter(function (p) { return has(pb, p); }).sort(cmp).forEach(function (p) {
      var ka = genetic(a, p) ? null : otherKind(a, p);
      var kb = genetic(b, p) ? null : otherKind(b, p);
      var kinds = {};
      if (ka) kinds[ka] = true;
      if (kb) kinds[kb] = true;
      if (keys(kinds).length !== 1) return;
      var k = keys(kinds)[0];
      if (!has(WORDS.siblingPrefix, k) || (k === 'step' && ka && kb)) return;
      var w = WORDS.siblingPrefix[k] + sexed(WORDS.siblings, sex(a));
      var path = parentWord(b, p) + '’s ' + childWord(p, a);
      cands.push([2, 2, [1, 1], [p], answer(w, k, path, [p], { explain: bName + '’s ' + path })]);
    });

    // 4. A is the spouse of R, a blood relative of B.
    var spouseWordA = hopLabel('spouse', sex(a));
    sortedKeys(g.spouses[a]).forEach(function (r) {
      if (r === b) return;
      var br = bloodAnswer(g, r, b);
      if (!br) return;
      var ga = br.gens_a, gb = br.gens_b;
      var path = br.relationship + '’s ' + spouseWordA;
      var explain = bName + '’s ' + path;
      var ans, rel;
      if (ga === 0 && gb === 1) {
        var state = stepState(g.spouses[a][r], b, lifeOf);
        if (state === 'not') {
          rel = br.relationship + '’s earlier ' + spouseWordA;
          ans = answer(rel, 'by-marriage', rel, [r], { explain: 'married to ' + name(r) + ' before ' + bName + ' was born' });
        } else if (state === 'after') {
          rel = br.relationship + '’s later ' + spouseWordA;
          ans = answer(rel, 'by-marriage', rel, [r], { explain: 'married to ' + name(r) + ' after ' + bName + ' died' });
        } else {
          var orAfter = hasDeath(b) ? ' or only after ' + bName + ' died' : '';
          var hedge = state === 'step' ? null : WORDS.stepHedge + ', so ' + aName +
            ' may instead have been ' + name(r) + '’s ' + spouseWordA + ' only before ' + bName +
            ' was born' + orAfter + '.';
          ans = answer(socialWord('step', sex(a), true), 'step', path, [r],
            { explain: explain, certain: state === 'step', hedge: hedge });
        }
      } else if (ga === 0) {
        ans = answer(path, 'by-marriage', path, [r]);
      } else if (ga === 1 && gb === 1) {
        ans = answer(inLaw(sexed(WORDS.siblings, sex(a))), 'in-law', path, [r], { explain: explain });
      } else if (gb === 0) {
        ans = answer(inLaw(lineal(ga, sex(a), false)), 'in-law', path, [r], { explain: explain });
      } else {
        ans = answer(kinshipWord(ga, gb, sex(a)) + ' by marriage', 'by-marriage', path, [r], { explain: explain });
      }
      cands.push([ga + gb + 1, 3, [ga, gb], [r], ans]);
    });

    // 5. A is a blood relative of S, B's spouse.
    sortedKeys(g.spouses[b]).forEach(function (s) {
      if (s === a) return;
      var bs = bloodAnswer(g, a, s);
      if (!bs) return;
      var ga = bs.gens_a, gb = bs.gens_b;
      var spouseWordS = hopLabel('spouse', sex(s));
      var path = spouseWordS + '’s ' + bs.relationship;
      var explain = bName + '’s ' + path;
      var ans, rel;
      if (ga === 1 && gb === 0) {
        var state = stepState(g.spouses[b][s], a, lifeOf);
        if (state === 'not') {
          rel = 'earlier ' + spouseWordS + '’s ' + bs.relationship;
          ans = answer(rel, 'by-marriage', rel, [s], { explain: 'born after ' + name(s) + '’s marriage to ' + bName + ' ended' });
        } else if (state === 'after') {
          rel = 'later ' + spouseWordS + '’s ' + bs.relationship;
          ans = answer(rel, 'by-marriage', rel, [s], { explain: 'died before ' + name(s) + '’s marriage to ' + bName });
        } else {
          var orDied = hasDeath(a) ? ', or have died before ' + name(s) + ' married ' + bName : '';
          var hedge = state === 'step' ? null : WORDS.stepHedge + ', so ' + aName +
            ' may instead have been born after ' + name(s) + '’s marriage to ' + bName + ' ended' + orDied + '.';
          ans = answer(socialWord('step', sex(a), false), 'step', path, [s],
            { explain: explain, certain: state === 'step', hedge: hedge });
        }
      } else if (gb === 0) {
        ans = answer(path, 'by-marriage', path, [s]);
      } else if (ga === 1 && gb === 1) {
        ans = answer(inLaw(sexed(WORDS.siblings, sex(a))), 'in-law', path, [s], { explain: explain });
      } else if (ga === 0) {
        ans = answer(inLaw(lineal(gb, sex(a), true)), 'in-law', path, [s], { explain: explain });
      } else {
        ans = answer(kinshipWord(ga, gb, sex(a)) + ' by marriage', 'by-marriage', path, [s], { explain: explain });
      }
      cands.push([ga + gb + 1, 3, [ga, gb], [s], ans]);
    });

    // 6. Co-in-laws: A's spouse R and B's spouse S are brother and sister.
    sortedKeys(g.spouses[a]).forEach(function (r) {
      sortedKeys(g.spouses[b]).forEach(function (s) {
        if (r === b || r === s || s === a) return;
        if (intersects(g.gp[r] || {}, g.gp[s] || {})) {
          var path = hopLabel('spouse', sex(s)) + '’s ' + hopLabel('sibling', sex(r)) + '’s ' + spouseWordA;
          cands.push([3, 4, [1, 1], [s, r], answer(inLaw(sexed(WORDS.siblings, sex(a))), 'in-law', path,
            [s, r], { explain: bName + '’s ' + path })]);
        }
      });
    });

    // 7. Step-siblings: A is the child of Q, who married P, B's parent.
    if (!intersects(pa, pb)) {
      sortedKeys(g.gp[b]).forEach(function (p) {
        sortedKeys(g.spouses[p]).forEach(function (q) {
          if (has(pb, q) || !genetic(a, q)) return;
          var marriage = g.spouses[p][q];
          var states = {};
          states[stepState(marriage, a, lifeOf)] = true;
          states[stepState(marriage, b, lifeOf)] = true;
          if (states.not || states.after) return;
          var certain = keys(states).length === 1 && !!states.step;
          var path = hopLabel('parent', sex(p)) + '’s ' + hopLabel('spouse', sex(q)) + '’s ' + hopLabel('child', sex(a));
          var hedge = certain ? null : WORDS.stepHedge + ', so the marriage of ' + name(p) + ' and ' + name(q) +
            ' may have ended before ' + aName + ' or ' + bName + ' was born' +
            (hasDeath(a) || hasDeath(b) ? ' or begun after one of them died.' : '.');
          cands.push([3, 5, [1, 1], [p, q], answer('step' + sexed(WORDS.siblings, sex(a)), 'step', path, [p, q],
            { explain: bName + '’s ' + path, certain: certain, hedge: hedge })]);
        });
      });
    }
    if (!cands.length) return null;
    return least(cands, function (c) { return c.slice(0, 4); });
  }

  function marriageAnswer(g, a, b, life) {
    if (a === b || bloodAnswer(g, a, b)) return null;
    var ranked = marriageRanked(g, a, b, life);
    return ranked ? ranked[4] : null;
  }

  /* A husband, wife or close in-law who is also a distant blood relative
   * (beyond a first cousin) keeps the marriage tie in front, the blood word
   * second (`_kin_marriage_over_blood`). */
  function marriageOverBlood(g, a, b, blood, life) {
    var ga = blood.gens_a, gb = blood.gens_b;
    if (Math.min(ga, gb) < 1) return null;
    if ((ga <= 2 && gb <= 2)) return null;
    var ranked = marriageRanked(g, a, b, life);
    if (ranked && (ranked[4].kind === 'spouse' || (ranked[4].kind === 'in-law' && ranked[0] <= 3))) {
      return ranked[4];
    }
    return null;
  }

  /* Both answers `fha relate` prints: by marriage only with no blood line,
   * except a husband, wife or close in-law who is also a distant cousin. */
  function kinshipAnswer(g, a, b, life) {
    var blood = bloodAnswer(g, a, b);
    if (blood) return { blood: blood, by_marriage: marriageOverBlood(g, a, b, blood, life) };
    var ranked = marriageRanked(g, a, b, life);
    return { blood: blood, by_marriage: ranked ? ranked[4] : null };
  }

  // ── Chain ─────────────────────────────────────────────────────────────────

  function pathHop(g, x, y, rel) {
    var sex = (g.people[y] || {}).sex || '';
    if (rel === 'parent' && !has(g.gp[x], y)) {
      if (has(g.op[x], y)) return socialWord(g.op[x][y], sex, true);
    } else if (rel === 'child' && !has(g.gp[y], x)) {
      if (has(g.op[y], x)) return socialWord(g.op[y][x], sex, false);
    }
    return hopLabel(rel, sex);
  }

  /* The shortest chain of family ties from A to B, as B seen from A
   * (`kinship_path`): the first chain the search meets, so the order the
   * graph keeps its ties in decides between two of one length. */
  function kinshipPath(g, a, b) {
    if (a === b) return { path: [], rendered: 'the same person' };
    var prev = {}, visited = {};
    visited[a] = true;
    var queue = [a];
    for (var i = 0; i < queue.length; i++) {
      var cur = queue[i];
      if (cur === b) break;
      (g.adj[cur] || []).forEach(function (edge) {
        if (!visited[edge[0]]) {
          visited[edge[0]] = true;
          prev[edge[0]] = [cur, edge[1]];
          queue.push(edge[0]);
        }
      });
    }
    if (!has(prev, b)) return null;
    var chain = [], node = b;
    while (node !== a) {
      chain.push([prev[node][0], node, prev[node][1]]);
      node = prev[node][0];
    }
    chain.reverse();
    var path = chain.map(function (c) {
      return { from: c[0], to: c[1], rel: c[2], label: pathHop(g, c[0], c[1], c[2]) };
    });
    return { path: path, rendered: 'your ' + path.map(function (h) { return h.label; }).join('’s ') };
  }

  // ── Through records ───────────────────────────────────────────────────────

  /* A power tie read from the other side (b is a's employer, so a is b's
   * employee), and the index's own rel behind each word, the person's own
   * role (`_POWER_TIE_OTHER_ROLE` the other way round), so the ties sort
   * in among the family rows as `kin_graph` sorts them. */
  var TIE_BACK = { employer: 'employee', employee: 'employer', enslaver: 'enslaved', enslaved: 'enslaver' };
  var TIE_RAW = { employer: 'employee', employee: 'employer', enslaver: 'enslaved-by', enslaved: 'enslaver' };
  var FAMILY_RELS = { parent: 1, child: 1, spouse: 1, sibling: 1 };

  /* The connection graph `fha relate`'s Connected answer searches
   * (`_lib.connection_graph`), from the family graph and
   * data/connect-data.js (window.FHA_CONNECT). Family and tie links per
   * person in `kin_graph`'s order: every row sorted by (person, the
   * index's rel, other person), a tie seen twice is one link, then the
   * derived sibling links. Records keep the file's order, which is
   * `connection_graph`'s best-first order (fewest people named, then
   * oldest, then lowest s-id), the records over the cap after the rest. */
  function connectGraph(g, connect) {
    connect = connect || {};
    var names = connect.people || [];
    var rows = (g.rows || []).map(function (r) { return [r[0], r[1], r[2], r[1]]; });
    (connect.ties || []).forEach(function (t) {
      var a = names[t[0]], b = names[t[1]], word = t[2];
      var back = has(TIE_BACK, word) ? TIE_BACK[word] : word;
      rows.push([a, has(TIE_RAW, word) ? TIE_RAW[word] : word, b, word]);
      rows.push([b, has(TIE_RAW, back) ? TIE_RAW[back] : back, a, back]);
    });
    rows = rows.filter(function (r) { return has(g.people, r[0]) && has(g.people, r[2]); });
    rows.sort(function (x, y) { return cmp([x[0], x[1], x[2]], [y[0], y[1], y[2]]); });
    var cg = { g: g, cap: connect.cap || 0, adj: {}, recs: [], personRecs: {}, personWide: {}, anyWide: false };
    var seen = {};
    rows.forEach(function (r) {
      var tag = r[0] + '\u0000' + r[3] + '\u0000' + r[2];
      if (seen[tag]) return;
      seen[tag] = true;
      (cg.adj[r[0]] = cg.adj[r[0]] || []).push([r[2], has(FAMILY_RELS, r[3]) ? 'family' : 'tie', r[3]]);
    });
    (g.sibs || []).forEach(function (pr) {
      (cg.adj[pr[0]] = cg.adj[pr[0]] || []).push([pr[1], 'family', 'sibling']);
    });
    function addRecord(at, positions, wide) {
      var i = cg.recs.length;
      var people = positions.map(function (n) { return names[n]; });
      cg.recs.push({ at: at, people: people });
      var into = wide ? cg.personWide : cg.personRecs;
      people.forEach(function (p) { (into[p] = into[p] || []).push(i); });
      if (wide) cg.anyWide = true;
    }
    (connect.records || []).forEach(function (positions, i) { addRecord((connect.src || [])[i], positions, false); });
    (connect.wide || []).forEach(function (w) { addRecord(w[0], w.slice(1), true); });
    return cg;
  }

  /* Every link out of `pid` as [other, kind, rel, record] (`_connection_links`):
   * family and tie links first, then one record link per person reached,
   * through the best record naming both; with `wide`, records over the
   * cap too, after the rest. */
  function connectLinks(cg, pid, wide) {
    var out = (cg.adj[pid] || []).map(function (l) { return [l[0], l[1], l[2], null]; });
    var recs = (cg.personRecs[pid] || []).concat(wide ? cg.personWide[pid] || [] : []);
    var reached = {};
    recs.forEach(function (i) {
      cg.recs[i].people.forEach(function (other) {
        if (other !== pid && !has(reached, other)) {
          reached[other] = true;
          out.push([other, 'record', null, i]);
        }
      });
    });
    return out;
  }

  /* A small binary heap, lowest `cmp` key first (Python's heapq). */
  function heapPush(heap, item) {
    heap.push(item);
    for (var i = heap.length - 1; i > 0;) {
      var up = (i - 1) >> 1;
      if (cmp(heap[i][0], heap[up][0]) >= 0) break;
      var t = heap[i]; heap[i] = heap[up]; heap[up] = t;
      i = up;
    }
  }

  function heapPop(heap) {
    var top = heap[0], last = heap.pop();
    if (heap.length) {
      heap[0] = last;
      for (var i = 0; ;) {
        var l = 2 * i + 1, r = l + 1, m = i;
        if (l < heap.length && cmp(heap[l][0], heap[m][0]) < 0) m = l;
        if (r < heap.length && cmp(heap[r][0], heap[m][0]) < 0) m = r;
        if (m === i) break;
        var t = heap[i]; heap[i] = heap[m]; heap[m] = t;
        i = m;
      }
    }
    return top;
  }

  /* The best chain from a to b as [[from, to, kind, rel, record]], or null
   * (`_connection_search`): a Dijkstra over (steps, record steps, tie
   * steps), the first chain met winning among equals. With `maxSteps`, a
   * longer chain is not looked for. */
  function connectSearch(cg, a, b, wide, maxSteps) {
    var best = {}, prev = {}, done = {}, heap = [], order = 0;
    best[a] = [0, 0, 0];
    heapPush(heap, [[0, 0, 0, order++], a]);
    while (heap.length) {
      var item = heapPop(heap), cost = item[0], node = item[1];
      if (has(done, node)) continue;
      done[node] = true;
      if (node === b) {
        var chain = [];
        while (has(prev, node)) {
          var p = prev[node];
          chain.push([p[0], node, p[1], p[2], p[3]]);
          node = p[0];
        }
        return chain.reverse();
      }
      connectLinks(cg, node, wide).forEach(function (link) {
        var other = link[0];
        if (has(done, other)) return;
        var step = [cost[0] + 1, cost[1] + (link[1] === 'record' ? 1 : 0), cost[2] + (link[1] === 'tie' ? 1 : 0)];
        if (maxSteps !== null && step[0] > maxSteps) return;
        if (!has(best, other) || cmp(step, best[other]) < 0) {
          best[other] = step;
          prev[other] = [node, link[1], link[2], link[3]];
          heapPush(heap, [step.concat([order++]), other]);
        }
      });
    }
    return null;
  }

  /* The shortest chain of family, tie and record links from a to b
   * (`connection_path`): {steps, record_steps, tie_steps, path,
   * skipped_wide}, each step {from, to, kind, rel, label, source}, source
   * the record's position in FHA_SOURCES.sources. path is null when only a
   * record over the cap joins them; skipped_wide names the records over
   * the cap a shorter chain would have used. null when nothing joins them. */
  function connectionPath(cg, a, b) {
    if (a === b) return { steps: 0, record_steps: 0, tie_steps: 0, path: [], skipped_wide: null };
    var chain = connectSearch(cg, a, b, false, null);
    var wideChain = null;
    if (cg.anyWide && (chain === null || chain.length > 1)) {
      wideChain = connectSearch(cg, a, b, true, chain === null ? null : chain.length - 1);
    }
    if (chain === null && wideChain === null) return null;
    var skipped = null;
    if (wideChain !== null) {
      var listed = {}, sources = [];
      wideChain.forEach(function (c) {
        if (c[2] !== 'record') return;
        var rec = cg.recs[c[4]];
        if (cg.cap && rec.people.length > cg.cap && !has(listed, c[4])) {
          listed[c[4]] = true;
          sources.push({ source: rec.at, named: rec.people.length });
        }
      });
      skipped = { steps: wideChain.length, sources: sources };
    }
    if (chain === null) return { steps: null, record_steps: 0, tie_steps: 0, path: null, skipped_wide: skipped };
    var path = chain.map(function (c) {
      return { from: c[0], to: c[1], kind: c[2], rel: c[3],
        label: c[3] ? pathHop(cg.g, c[0], c[1], c[3]) : null,
        source: c[2] === 'record' ? cg.recs[c[4]].at : null };
    });
    var count = function (kind) { return path.filter(function (h) { return h.kind === kind; }).length; };
    return { steps: path.length, record_steps: count('record'), tie_steps: count('tie'), path: path,
      skipped_wide: skipped };
  }

  function stepsWord(n) { return n === 1 ? '1 step' : n + ' steps'; }

  /* The Connected answer in `fha relate`'s words (`relate._connected_lines`),
   * each line a list of parts: text, or {text, href} for a record's title.
   * A record is named by its title alone, with no s-id, and the line about
   * a record over the cap gives no command to run. A Private card is "a
   * living relative", set off by a comma when it ends a step. `recordOf(at)`
   * gives a record's {title, href}, or null when the titles did not load. */
  function connectedLines(g, found, cap, recordOf) {
    function name(k) { return nameOf(g, k); }
    function record(at) {
      var r = recordOf ? recordOf(at) : null;
      return r && r.title ? { text: r.title, href: r.href || '' } : WORDS.aRecord;
    }
    var path = found ? found.path : null, wide = found ? found.skipped_wide : null;
    if (path === null && !wide) return [['nothing in the records joins them']];
    var lines = [];
    if (path === null) lines.push(['no chain through records that name ' + cap + ' people or fewer']);
    else {
      var head = stepsWord(found.steps), k = found.record_steps;
      if (k) head += k === 1 ? ', 1 through a record' : ', ' + k + ' through records';
      lines.push([head]);
      path.forEach(function (h) {
        if (h.kind === 'record') {
          lines.push([name(h.from) + ' is named with ' + name(h.to) + ' in ', record(h.source)]);
        } else if (h.kind === 'tie' && h.rel === 'enslaver') {
          lines.push([name(h.from) + ' was enslaved by ' + name(h.to)]);
        } else if (h.kind === 'tie' && h.rel === 'enslaved') {
          lines.push([name(h.from) + ' enslaved ' + name(h.to)]);
        } else {
          var priv = (g.people[h.to] || {}).pv;
          lines.push([name(h.from) + '’s ' + h.label + (priv ? ', ' : ' ') + name(h.to)]);
        }
      });
    }
    if (wide) {
      var n = wide.sources.length;
      var line = ['Not used: ' + (n === 1 ? '1 record that names' : n + ' records that name') +
        ' more than ' + cap + ' people ('];
      wide.sources.forEach(function (s, i) {
        if (i) line.push('; ');
        line.push(record(s.source));
      });
      line.push(') would give a chain of ' + stepsWord(wide.steps) + '.');
      lines.push(line);
    }
    return lines;
  }

  function lineText(line) {
    return line.map(function (part) { return typeof part === 'string' ? part : part.text; }).join('');
  }

  function lineHtml(line) {
    var esc = Charts.esc;
    var html = line.map(function (part) {
      if (typeof part === 'string') return esc(part);
      return part.href ? '<a href="' + esc(part.href) + '">' + esc(part.text) + '</a>' : esc(part.text);
    }).join('');
    return html.charAt(0).toUpperCase() + html.slice(1);
  }

  /* What follows the family sentence for a pair with no family tie. With
   * a chain: "How they are connected", the count, the steps as a list, and
   * the line about a record over the cap. With only a record over the cap
   * joining them: that line alone. With nothing: nothing, since the family
   * sentence already says no connection is recorded. */
  function connectedHtml(g, a, b, found, cap, recordOf, canPick) {
    if (!found || (!found.path && !found.skipped_wide)) return '';
    var lines = connectedLines(g, found, cap, recordOf);
    var steps = found.path ? found.path.length : 0;
    if (!steps) return '<p class="note">' + lineHtml(lines[lines.length - 1]) + '</p>';
    var out = '<section class="relate-connected" data-relate-connected><h2>How they are connected' +
      (canPick ? '' : ': ' + Charts.esc(nameOf(g, b)) + ' and ' + Charts.esc(nameOf(g, a))) + '</h2>';
    out += '<p>' + lineHtml(lines[0]) + '</p><ol class="relate-routes relate-steps">';
    for (var i = 1; i <= steps; i++) out += '<li>' + lineHtml(lines[i]) + '</li>';
    out += '</ol>';
    for (var j = steps + 1; j < lines.length; j++) out += '<p class="note">' + lineHtml(lines[j]) + '</p>';
    return out + '</section>';
  }

  /* Does the answer name a record, so the titles are needed? */
  function namesRecord(found) {
    if (!found) return false;
    return !!(found.skipped_wide || (found.path || []).some(function (h) { return h.kind === 'record'; }));
  }

  // ── The page's answer ─────────────────────────────────────────────────────

  /* How `b` is related to `a`, as the page says it: "b is a's ...". The
   * blood answer first, else the tie by marriage, else the shortest chain
   * of family ties, else none. */
  function describe(g, a, b, life) {
    if (a === b) return { kind: 'same' };
    var ans = kinshipAnswer(g, b, a, life);
    if (ans.blood && ans.by_marriage) {
      return { kind: 'marriage', marriage: ans.by_marriage, also: ans.blood.relationship, alsoNote: ans.blood.note,
               alsoBlood: ans.blood };
    }
    if (ans.blood) return { kind: 'blood', blood: ans.blood };
    if (ans.by_marriage) return { kind: 'marriage', marriage: ans.by_marriage };
    var path = kinshipPath(g, a, b);
    if (path) return { kind: 'path', path: path };
    return { kind: 'none' };
  }

  /* One further line's word, "second cousin or half second cousin" when it may be half. */
  function routeWord(route) {
    var word = route.relationship;
    if (route.half === null && route.half_relationship) word += ' or ' + route.half_relationship;
    return word;
  }

  function nameOf(g, key) { return (g.people[key] || {}).name || key; }

  function listNames(g, group) {
    var names = group.map(function (k) { return nameOf(g, k); });
    return names.length < 2 ? names.join('') : names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
  }

  /* Every blood line as a list when there is more than one, nearest first. */
  function routesHtml(g, A, routes, shown, canPick) {
    var esc = Charts.esc;
    if (routes.length < 2) return '';
    var out = '<p>They are related in more than one way, nearest first:</p><ol class="relate-routes">';
    routes.forEach(function (r, i) {
      var label = r.common_ancestors.length === 1 ? 'common ancestor ' : 'common ancestors ';
      var tail = '';
      if (i === shown) tail = ' <span class="note">(shown in the tree)</span>';
      else if (canPick) {
        tail = ' <button type="button" class="chart-link" data-relate-route="' + i + '">Show in the tree</button>';
      }
      out += '<li>' + A + '’s ' + esc(routeWord(r)) + ' <span class="note">(' + label +
        esc(listNames(g, r.common_ancestors)) + ')</span>' + tail + '</li>';
    });
    return out + '</ol>';
  }

  /* The answer for one pair as HTML: the sentence, the note or hedge, and
   * every blood line when there is more than one. `shown` is the route the
   * tree draws; with `canPick` each other line has "Show in the tree". */
  function sentencesHtml(g, a, b, d, shown, canPick) {
    var esc = Charts.esc;
    var A = esc(nameOf(g, a)), B = esc(nameOf(g, b));
    if (d.kind === 'same') return '<p>Pick two different people.</p>';
    if (d.kind === 'none') {
      // With three people the sentence names the pair it is about. When a
      // chain of ties or records joins them (`d.chain`, listed below it),
      // only the family tie is missing.
      return '<p class="relate-words">' + (d.chain ? 'No family tie' : 'No connection') + ' is recorded between ' +
        (canPick ? 'these two people' : B + ' and ' + A) + '.</p>';
    }
    var out = '';
    if (d.kind === 'blood') {
      var bl = d.blood;
      out += '<p class="relate-words"><b>' + B + '</b> is ' + A + '’s <b>' + esc(bl.relationship) + '</b>.</p>';
      if (bl.note) out += '<p class="note">' + esc(bl.note) + '</p>';
      out += routesHtml(g, A, bl.routes, shown, canPick);
    } else if (d.kind === 'marriage') {
      var m = d.marriage;
      out += '<p class="relate-words"><b>' + B + '</b> is ' + A + '’s <b>' + esc(m.relationship) + '</b>' +
        (m.explain && m.explain !== m.relationship ? ' (' + esc(m.explain) + ')' : '') + '.</p>';
      if (m.hedge) out += '<p class="note">' + esc(m.hedge) + '</p>';
      if (d.also) out += '<p class="note">They are also ' + esc(d.also) + ' by blood.' +
        (d.alsoNote ? ' ' + esc(d.alsoNote) : '') + '</p>';
      // The tree draws the marriage, so its cousin lines are listed, not pickable.
      if (d.alsoBlood) out += routesHtml(g, A, d.alsoBlood.routes, -1, false);
    } else {
      out += '<p class="relate-words"><b>' + B + '</b> is ' + A + '’s ' +
        esc(d.path.path.map(function (h) { return h.label; }).join('’s ')) + '.</p>' +
        '<p class="note">They are not related by blood or through one marriage. This is the shortest chain of family ties between them.</p>';
    }
    return countedGreats(out);
  }

  /* "great-great-great-great-grandson" is hard to count: past
   * great-great, the page says "4th great-grandson" (the 4 is how many
   * greats). Great and great-great stay spelled out. Only the page's words
   * change; kinshipWord keeps fha relate's own. */
  function countedGreats(text) {
    return String(text).replace(/((?:great-){3,})/g, function (run) {
      var n = run.length / 6;
      var tail = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' })[n % 10] || 'th';
      return n + tail + ' great-';
    });
  }

  // ── The tree ──────────────────────────────────────────────────────────────

  function tieNature(g, par, child) {
    return has(g.gp[child], par) ? '' : (has(g.op[child], par) ? g.op[child][par] : '');
  }

  /* The genetic line from `start` up to its ancestor `top`, lowest key at
   * each step when two parents are equally near. */
  function climb(g, start, top) {
    var line = [start];
    while (line[line.length - 1] !== top) {
      var here = line[line.length - 1];
      var need = ancestors(g, here)[top] - 1;
      var next = sortedKeys(g.gp[here]).filter(function (p) { return ancestors(g, p)[top] === need; })[0];
      if (next === undefined) break;
      line.push(next);
    }
    return line;
  }

  /* Adds to `acc` ({nodes: [], edges: []}) the people and ties of one blood
   * route between x and y: each one's line up to the child the route
   * leaves the common ancestors through, and the ancestors over it. */
  function addRoute(g, acc, x, y, route) {
    var apexes = route.common_ancestors;
    var sides = [[x, route._lines[0]], [y, route._lines[1]]];
    var tops = [];
    sides.forEach(function (side, i) {
      var person = side[0];
      if (apexes.indexOf(person) >= 0) { tops[i] = null; return; }
      var k = side[1][0];
      var line = climb(g, person, k);
      tops[i] = line;
    });
    function addLine(line) {
      for (var i = 0; i < line.length; i++) addNode(acc, line[i]);
      for (var j = 0; j + 1 < line.length; j++) addEdge(acc, ['p', line[j + 1], line[j], tieNature(g, line[j + 1], line[j])]);
    }
    if (tops[0]) addLine(tops[0]);
    apexes.forEach(function (ap) { addNode(acc, ap); });
    for (var i = 0; i + 1 < apexes.length; i++) {
      addEdge(acc, [has(g.spouses[apexes[i]], apexes[i + 1]) ? 's' : 'c', apexes[i], apexes[i + 1]]);
    }
    [tops[0], tops[1]].forEach(function (line, side) {
      var person = side === 0 ? x : y;
      if (!line) { addNode(acc, person); return; }
      var k = line[line.length - 1];
      apexes.forEach(function (ap) {
        if (has(g.gp[k], ap)) addEdge(acc, ['p', ap, k, '']);
      });
    });
    if (tops[1]) {
      var down = tops[1].slice().reverse();
      for (var n = 0; n < down.length; n++) addNode(acc, down[n]);
      for (var m = 0; m + 1 < down.length; m++) addEdge(acc, ['p', down[m], down[m + 1], tieNature(g, down[m], down[m + 1])]);
    }
  }

  function addNode(acc, key) {
    if (!has(acc.seen, key)) { acc.seen[key] = true; acc.nodes.push(key); }
  }

  function addEdge(acc, edge) {
    var tag = edge.slice(0, 3).join('|');
    if (edge[0] !== 'p') tag = edge[0] + '|' + pairKey(edge[1], edge[2]);
    if (!has(acc.seenEdge, tag)) { acc.seenEdge[tag] = true; acc.edges.push(edge); }
  }

  /* The people and ties between two people next to each other on a chain
   * (a tie by marriage or the shortest chain): married, parent and child,
   * a blood line, or two children of one parent. */
  function addStep(g, acc, u, v) {
    addNode(acc, u);
    if (has(g.spouses[u], v)) { addNode(acc, v); addEdge(acc, ['s', u, v]); return; }
    if (has(parentsOf(g, u), v)) { addNode(acc, v); addEdge(acc, ['p', v, u, tieNature(g, v, u)]); return; }
    if (has(parentsOf(g, v), u)) { addNode(acc, v); addEdge(acc, ['p', u, v, tieNature(g, u, v)]); return; }
    var routes = bloodRoutes(g, u, v);
    if (routes.length) { addRoute(g, acc, u, v, routes[0]); return; }
    var pu = parentsOf(g, u), pv = parentsOf(g, v);
    var shared = keys(pu).filter(function (p) { return has(pv, p); }).sort(cmp)[0];
    if (shared !== undefined) {
      addNode(acc, shared);
      addNode(acc, v);
      addEdge(acc, ['p', shared, u, tieNature(g, shared, u)]);
      addEdge(acc, ['p', shared, v, tieNature(g, shared, v)]);
      return;
    }
    addNode(acc, v);
  }

  /* Everyone the tree draws for one pair, added to `acc`: the blood route
   * the page shows, the chain of a tie by marriage, or the shortest chain. */
  function connectionEdges(g, acc, a, b, d, routeIndex) {
    if (d.kind === 'blood') {
      // The routes are b's (b is a's ...); drawn with a on the left.
      var r = d.blood.routes[Math.min(routeIndex || 0, d.blood.routes.length - 1)];
      addRoute(g, acc, a, b, { common_ancestors: r.common_ancestors, _lines: [r._lines[1], r._lines[0]] });
    } else if (d.kind === 'marriage') {
      var chain = [a].concat(d.marriage.via, [b]);
      for (var i = 0; i + 1 < chain.length; i++) addStep(g, acc, chain[i], chain[i + 1]);
    } else if (d.kind === 'path') {
      var hops = d.path.path;
      for (var j = 0; j < hops.length; j++) addStep(g, acc, hops[j].from, hops[j].to);
    } else {
      addNode(acc, a);
      addNode(acc, b);
    }
  }

  function newAcc() { return { nodes: [], edges: [], seen: {}, seenEdge: {} }; }

  var BOX_W = 176, BOX_H = 44, GAP = 28, SPOUSE_GAP = 16, ROW = 100, PAD = 12;

  /* Where each box goes. Each person gets a generation row (a child one
   * below a parent, a husband or wife beside), people joined by a marriage
   * stand together as one group, groups are placed under their parents
   * from the top down, then parents are centred over their children from
   * the bottom up. Returns {pos: {key: [x, y]}, w, h}. */
  function layout(acc) {
    var nodes = acc.nodes, edges = acc.edges;
    var order = {};
    nodes.forEach(function (k, i) { order[k] = i; });
    var near = {};
    edges.forEach(function (e) {
      var up = e[0] === 'p' ? 1 : 0;
      (near[e[1]] = near[e[1]] || []).push([e[2], up]);
      (near[e[2]] = near[e[2]] || []).push([e[1], -up]);
    });
    var level = {};
    nodes.forEach(function (start) {
      if (has(level, start)) return;
      level[start] = 0;
      var queue = [start];
      for (var i = 0; i < queue.length; i++) {
        (near[queue[i]] || []).forEach(function (n) {
          if (!has(level, n[0])) { level[n[0]] = level[queue[i]] + n[1]; queue.push(n[0]); }
        });
      }
    });
    var low = Math.min.apply(null, nodes.map(function (k) { return level[k]; }));
    nodes.forEach(function (k) { level[k] -= low; });

    // Groups: people joined by a marriage, or two parents of one line.
    var root = {};
    nodes.forEach(function (k) { root[k] = k; });
    function find(k) { while (root[k] !== k) k = root[k]; return k; }
    edges.forEach(function (e) {
      if (e[0] !== 'p' && level[e[1]] === level[e[2]]) {
        var r1 = find(e[1]), r2 = find(e[2]);
        if (r1 !== r2) { if (order[r1] < order[r2]) root[r2] = r1; else root[r1] = r2; }
      }
    });
    var groups = [], groupOf = {};
    nodes.forEach(function (k) {
      var r = find(k);
      if (!has(groupOf, r)) { groupOf[r] = { members: [], level: level[k], first: order[k] }; groups.push(groupOf[r]); }
      groupOf[r].members.push(k);
      groupOf[k] = groupOf[r];
    });
    groups.forEach(function (gr) {
      gr.width = gr.members.length * BOX_W + (gr.members.length - 1) * SPOUSE_GAP;
      gr.parents = [];
      gr.children = [];
    });
    edges.forEach(function (e) {
      if (e[0] !== 'p') return;
      var up = groupOf[e[1]], down = groupOf[e[2]];
      if (up !== down) {
        if (down.parents.indexOf(up) < 0) down.parents.push(up);
        if (up.children.indexOf(down) < 0) up.children.push(down);
      }
    });
    var depth = Math.max.apply(null, groups.map(function (gr) { return gr.level; }));
    var rows = [];
    for (var L = 0; L <= depth; L++) rows.push(groups.filter(function (gr) { return gr.level === L; }));
    function centre(gr) { return gr.x + gr.width / 2; }
    function mean(list) { return list.reduce(function (s, gr) { return s + centre(gr); }, 0) / list.length; }
    function pack(row, wanted) {
      var right = -Infinity;
      row.forEach(function (gr) {
        var x = wanted(gr) - gr.width / 2;
        gr.x = right === -Infinity ? x : Math.max(x, right + GAP);
        right = gr.x + gr.width;
      });
    }
    rows.forEach(function (row, L) {
      row.forEach(function (gr) {
        var placed = gr.parents.filter(function (p) { return p.x !== undefined; });
        gr.want = placed.length ? mean(placed) : gr.first * (BOX_W + GAP);
      });
      row.sort(function (x, y) { return cmp([x.want, x.first], [y.want, y.first]); });
      pack(row, function (gr) { return gr.want; });
    });
    for (var up = depth - 1; up >= 0; up--) {
      pack(rows[up], function (gr) { return gr.children.length ? mean(gr.children) : centre(gr); });
    }
    var minX = Math.min.apply(null, groups.map(function (gr) { return gr.x; }));
    var maxX = Math.max.apply(null, groups.map(function (gr) { return gr.x + gr.width; }));
    var pos = {};
    groups.forEach(function (gr) {
      gr.members.forEach(function (k, i) {
        pos[k] = [PAD + gr.x - minX + i * (BOX_W + SPOUSE_GAP), PAD + gr.level * ROW];
      });
    });
    return { pos: pos, w: Math.ceil(maxX - minX + 2 * PAD), h: (depth + 1) * ROW - (ROW - BOX_H) + 2 * PAD };
  }

  /* The tree as SVG text, in the Charts page's boxes: the chosen people
   * outlined in ink, a Private card blank with "Private", every named box
   * a link to that person's page when there is one. Returns {svg, marks}. */
  function treeSvg(chart, g, acc, chosen, label) {
    var esc = Charts.esc;
    var state = { hide: false, dates: true };
    var lay = layout(acc), pos = lay.pos;
    var marks = { priv: false, other: false, sex: false };
    var out = [];
    var parentsDrawn = {};
    acc.edges.forEach(function (e) {
      if (e[0] === 'p') (parentsDrawn[e[2]] = parentsDrawn[e[2]] || []).push(e[1]);
    });
    // Only a recorded marriage draws the line between two boxes. Two
    // parents of one line with no marriage recorded (or two Private cards,
    // whose marriage the data never carries) stand side by side, each with
    // its own line down to their child.
    var married = {};
    acc.edges.forEach(function (e) {
      if (e[0] === 's') married[pairKey(e[1], e[2])] = true;
    });
    acc.edges.forEach(function (e) {
      if (e[0] !== 's') return;
      var p1 = pos[e[1]], p2 = pos[e[2]];
      var left = p1[0] < p2[0] ? p1 : p2, right = p1[0] < p2[0] ? p2 : p1;
      var y = left[1] + BOX_H / 2;
      // The close double line that means a marriage on every chart.
      out.push('<path class="chart-marriage relate-couple" d="M' + (left[0] + BOX_W) + ' ' + (y - 1.5) + 'H' + right[0] +
        'M' + (left[0] + BOX_W) + ' ' + (y + 1.5) + 'H' + right[0] + '"/>');
    });
    var drawnFrom = {};
    acc.edges.forEach(function (e) {
      if (e[0] !== 'p') return;
      var par = pos[e[1]], kid = pos[e[2]];
      var both = parentsDrawn[e[2]] || [];
      var sx = par[0] + BOX_W / 2, sy = par[1] + BOX_H;
      // Two parents side by side: one line from between them.
      var other = both.filter(function (p) { return p !== e[1] && pos[p][1] === par[1] && Math.abs(pos[p][0] - par[0]) <= BOX_W + SPOUSE_GAP + 1; })[0];
      var coparents = other !== undefined && !married[pairKey(e[1], other)];
      if (other !== undefined && !coparents) {
        var tag = e[2] + '|' + pairKey(e[1], other);
        if (drawnFrom[tag] && !e[3]) return;
        drawnFrom[tag] = true;
        sx = (par[0] + pos[other][0]) / 2 + BOX_W / 2;
        sy = par[1] + BOX_H / 2 + 1.5;   // below the double line
      }
      var mid = kid[1] - (ROW - BOX_H) / 2;
      var cls = 'chart-line' + (e[3] ? ' chart-line-other' : '') + (coparents ? ' relate-coparents' : '');
      if (e[3]) marks.other = true;
      out.push('<path class="' + cls + '" d="M' + sx + ' ' + sy + 'V' + mid + 'H' + (kid[0] + BOX_W / 2) + 'V' + kid[1] + '"/>');
    });
    acc.nodes.forEach(function (key) {
      var p = pos[key], person = chart.people[key] || {};
      var priv = Charts.isPrivate(chart, key, state);
      if (priv) marks.priv = true;
      var cls = 'chart-node' + (chosen.indexOf(key) >= 0 ? ' chart-root' : '') + (priv ? ' chart-private' : '');
      // Blue a man, lilac a woman, as on every other chart.
      if (!priv && (person.s === 'm' || person.s === 'f')) { cls += ' chart-sex-' + person.s; marks.sex = true; }
      var name = Charts.nameOf(chart, key, state), yrs = Charts.yearsOf(chart, key, state);
      // A long name takes a second line before it is cut.
      var lines = Charts.nameLines(name, BOX_W, 12), top = p[1] + (yrs ? 18 : 27) - (lines.length > 1 ? (yrs ? 4 : 7) : 0);
      var box = '<g class="' + cls + '" data-id="' + esc(key) + '"><rect x="' + p[0] + '" y="' + p[1] + '" width="' + BOX_W +
        '" height="' + BOX_H + '" rx="6"/>' + lines.map(function (text, i) {
          return '<text x="' + (p[0] + 10) + '" y="' + (top + i * 13) + '" font-size="12"' +
            (chosen.indexOf(key) >= 0 ? ' font-weight="700"' : '') + '>' + esc(text) + '</text>';
        }).join('') +
        (yrs ? '<text class="chart-years" x="' + (p[0] + 10) + '" y="' + (p[1] + (lines.length > 1 ? 39 : 34)) + '" font-size="10.5">' + esc(yrs) + '</text>' : '') + '</g>';
      out.push(!priv && person.u ? '<a href="' + esc(person.u) + '">' + box + '</a>' : box);
    });
    return {
      svg: '<svg class="family-chart chart-relate" viewBox="0 0 ' + lay.w + ' ' + lay.h + '" width="' + lay.w +
        '" height="' + lay.h + '" role="group" aria-label="' + esc(label) + '">' + out.join('') + '</svg>',
      marks: marks
    };
  }

  /* The key under the tree names only what it drew. */
  function keyLine(marks, direct) {
    var out = [];
    if (direct) out.push('A direct line.');
    if (marks.sex) out.push('Blue: a man. Purple: a woman.');
    if (marks.priv) out.push('Private: a living relative.');
    if (marks.other) out.push('Dashed line: a step, adoptive or foster tie.');
    return out.join(' ');
  }

  // ── The page ──────────────────────────────────────────────────────────────

  function usable(chart, key) {
    return !!key && has(chart.people, key) && !chart.people[key].pv;
  }

  /* The people the page opens on, from the address: #a=…&b=…&c=…&r=…; the
   * first person is the home person when the address names nobody. */
  function parseState(chart, extra, hash) {
    var h = Charts.parseHash(hash);
    var pick1 = function (k) { k = String(k || '').toLowerCase(); return usable(chart, k) ? k : ''; };
    var a = pick1(h.a);
    if (!a && !h.a && extra && usable(chart, extra.home)) a = extra.home;
    var r = parseInt(h.r, 10);
    return { a: a, b: pick1(h.b), c: pick1(h.c), r: r >= 0 ? r : 0, third: !!pick1(h.c) };
  }

  function hashFor(state) {
    var parts = [];
    ['a', 'b', 'c'].forEach(function (k) { if (state[k]) parts.push(k + '=' + encodeURIComponent(state[k])); });
    if (state.r) parts.push('r=' + state.r);
    return parts.join('&');
  }

  /* Everything the page shows for a state: the answer HTML, the tree and
   * its key. Pure, so the tests can read it.
   *
   * `conn` is what the page has of the files loaded on demand: {cg: the
   * connection graph (`connectGraph`), undefined before
   * data/connect-data.js is asked for (the sentence then says only that no
   * family tie is recorded), false when it did not load (the same, with a
   * note to reload);
   * sources: window.FHA_SOURCES, undefined before data/sources-data.js is
   * asked for, null when it did not load; on a site whose lists are in parts
   * {at: function giving one record}}. A pair with no family tie gets
   * "How they are connected" once `cg` is there, and once the titles are
   * there when its answer names a record. `needConnect` and
   * `needSources` say which file the page should load next. */
  function render(chart, extra, g, state, conn) {
    conn = conn || {};
    var people = [state.a, state.b, state.c].filter(Boolean);
    if (people.length < 2) {
      return { html: '<p class="note">' + (people.length ? 'Pick a second person.' : 'Pick two people.') + '</p>', svg: '', key: '' };
    }
    var life = (extra && extra.life) || {};
    var pairs = [[state.a, state.b]];
    if (state.c) {
      pairs = [];
      if (state.a && state.b) pairs.push([state.a, state.b]);
      if (state.a) pairs.push([state.a, state.c]);
      if (state.b) pairs.push([state.b, state.c]);
    }
    var acc = newAcc(), html = '', direct = false, any = false;
    var needConnect = false, needSources = false;
    var recordOf = conn.sources ? conn.sources.at || function (at) { return (conn.sources.sources || [])[at] || null; } : null;
    pairs.forEach(function (pair, i) {
      var d = describe(g, pair[0], pair[1], life);
      var shown = i === 0 && !state.c ? state.r : 0;
      if (d.kind === 'blood') shown = Math.min(shown, d.blood.routes.length - 1);
      var below = '';
      if (d.kind === 'none') {
        // Until the connections file is in, only the missing family tie is
        // known: the page never says "No connection" without having looked.
        if (conn.cg === undefined) { needConnect = true; d.chain = true; }
        else if (conn.cg === false) {
          d.chain = true;
          below = '<p class="note">Other connections, through friends, neighbors, work or records, ' +
            'could not be loaded. Reload the page to look again.</p>';
        }
        else {
          var found = connectionPath(conn.cg, pair[0], pair[1]);
          d.chain = !!(found && found.path && found.path.length);
          if (namesRecord(found) && conn.sources === undefined) needSources = true;
          else below = connectedHtml(g, pair[0], pair[1], found, conn.cg.cap, recordOf, !state.c);
        }
      }
      html += sentencesHtml(g, pair[0], pair[1], d, shown, !state.c) + below;
      if (d.kind === 'same' || d.kind === 'none') return;
      any = true;
      connectionEdges(g, acc, pair[0], pair[1], d, shown);
      if (pairs.length === 1 && d.kind === 'blood') {
        var route = d.blood.routes[shown];
        direct = route.gens_a === 0 || route.gens_b === 0;
      }
    });
    if (!any) return { html: html, svg: '', key: '', needConnect: needConnect, needSources: needSources };
    var label = 'How ' + people.map(function (k) { return nameOf(g, k); }).join(' and ') + ' are related';
    var drawn = treeSvg(chart, g, acc, people, label);
    return { html: html, svg: drawn.svg, key: keyLine(drawn.marks, direct), nodes: acc.nodes.slice(),
      needConnect: needConnect, needSources: needSources };
  }

  var api = { WORDS: WORDS, cmp: cmp, buildGraph: buildGraph, ancestors: ancestors, kinshipWord: kinshipWord,
    bloodRoutes: bloodRoutes, bloodAnswer: bloodAnswer, marriageAnswer: marriageAnswer,
    kinshipAnswer: kinshipAnswer, kinshipPath: kinshipPath, hopLabel: hopLabel, TIE_BACK: TIE_BACK, TIE_RAW: TIE_RAW,
    connectGraph: connectGraph, connectionPath: connectionPath, connectedLines: connectedLines, lineText: lineText,
    describe: describe, sentencesHtml: sentencesHtml, countedGreats: countedGreats,
    connectionEdges: connectionEdges, newAcc: newAcc, layout: layout, treeSvg: treeSvg, keyLine: keyLine,
    parseState: parseState, hashFor: hashFor, render: render };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (!global.document) return;
  global.FhaRelate = api;

  function page(root) {
    var chart = global.FHA_CHART, extra = global.FHA_RELATE || {};
    if (!chart || !chart.people) return;
    var doc = global.document;
    var g = buildGraph(chart, extra);
    var state = parseState(chart, extra, global.location.hash);
    var q = function (sel) { return root.querySelector(sel); };
    var answer = q('[data-relate-answer]'), tree = q('[data-relate-tree]'), keyEl = q('[data-relate-key]');
    var frame = global.FhaFrame.make(tree, { open: function () { return Charts.BOX_SCALE; } });
    var msg = q('[data-relate-msg]');
    var inputs = { a: q('#relate-a'), b: q('#relate-b'), c: q('#relate-c') };
    q('[data-relate-fallback]').hidden = true;
    q('[data-relate-tools]').hidden = false;

    // The files a pair with no family tie needs, loaded when one is first
    // asked about (`render`'s needConnect and needSources).
    var conn = {};
    if (global.FHA_CONNECT) conn.cg = connectGraph(g, global.FHA_CONNECT);
    if (global.FHA_SOURCES) conn.sources = global.FHA_SOURCES;
    var parts = global.FHA_FIND && global.FHA_FIND.parts && global.FhaParts;
    if (parts) conn.sources = { at: parts.sourceAt };
    var asked = {};
    function load(name, done) {
      if (asked[name]) return;
      asked[name] = true;
      var tag = doc.createElement('script');
      tag.src = 'data/' + name;
      tag.onload = tag.onerror = function () { done(); show(); };
      doc.head.appendChild(tag);
    }

    /* The answer; on a site whose lists are in parts, once the titles it
     * names are in. */
    var job = null;
    function show() {
      if (!parts) { draw(render(chart, extra, g, state, conn)); return; }
      if (job) job.stop();
      job = parts.work(function () { draw(render(chart, extra, g, state, conn)); }, function () {
        draw(render(chart, extra, g, state, { cg: conn.cg, sources: null }));
      });
    }

    function draw(out) {
      if (out.needConnect) {
        load('connect-data.js', function () {
          conn.cg = global.FHA_CONNECT ? connectGraph(g, global.FHA_CONNECT) : false;
        });
      }
      if (out.needSources) load('sources-data.js', function () { conn.sources = global.FHA_SOURCES || null; });
      answer.innerHTML = out.html;
      frame.show(out.svg, { start: '.chart-root' });
      keyEl.textContent = out.key;
      ['a', 'b', 'c'].forEach(function (k) {
        var input = inputs[k];
        if (input && doc.activeElement !== input) input.value = state[k] ? chart.people[state[k]].n : '';
      });
      Array.prototype.forEach.call(root.querySelectorAll('[data-relate-pair]'), function (b) {
        var ids = (b.getAttribute('data-relate-pair') || '').split(' ');
        b.setAttribute('aria-pressed', String(!state.third && state.a === ids[0] && state.b === ids[1]));
      });
      q('[data-relate-third]').hidden = !state.third;
      q('[data-relate-add]').hidden = state.third;
      q('[data-relate-remove]').hidden = !state.third;
    }

    function remember() {
      var text = hashFor(state);
      try { global.history.replaceState(null, '', text ? '#' + text : global.location.pathname); } catch (e) { global.location.hash = text; }
    }

    function change() { msg.textContent = ''; remember(); show(); }

    answer.addEventListener('click', function (ev) {
      var b = ev.target.closest && ev.target.closest('[data-relate-route]');
      if (!b) return;
      state.r = parseInt(b.getAttribute('data-relate-route'), 10) || 0;
      change();
    });
    q('[data-relate-swap]').addEventListener('click', function () {
      var a = state.a;
      state.a = state.b;
      state.b = a;
      state.r = 0;
      change();
    });
    // A ready pair: one click sets both people.
    Array.prototype.forEach.call(root.querySelectorAll('[data-relate-pair]'), function (b) {
      b.addEventListener('click', function () {
        var ids = (b.getAttribute('data-relate-pair') || '').split(' ');
        if (!usable(chart, ids[0]) || !usable(chart, ids[1])) return;
        state.a = ids[0]; state.b = ids[1]; state.c = ''; state.third = false; state.r = 0;
        change();
      });
    });
    q('[data-relate-add]').addEventListener('click', function () {
      state.third = true;
      show();
      if (inputs.c) inputs.c.focus();
    });
    q('[data-relate-remove]').addEventListener('click', function () {
      state.third = false;
      state.c = '';
      change();
    });
    global.addEventListener('hashchange', function () {
      var next = parseState(chart, extra, global.location.hash);
      state.a = next.a; state.b = next.b; state.c = next.c; state.r = next.r; state.third = next.third || state.third;
      show();
    });

    var search = global.FHA_SEARCH;
    if (global.FhaIndex && global.FhaSearch && search && search.people) {
      ['a', 'b', 'c'].forEach(function (k) {
        if (!inputs[k]) return;
        global.FhaIndex.picker(inputs[k], search, search.people, 'people', {
          choose: function (id) {
            if (usable(chart, id)) {
              state[k] = id;
              state.r = 0;
              change();
            } else {
              msg.textContent = 'No family is recorded for that person yet, so this page cannot place them.';
            }
          },
          clear: function () { state[k] = ''; state.r = 0; remember(); show(); }
        });
      });
    } else {
      Array.prototype.forEach.call(root.querySelectorAll('[data-relate-pick]'), function (input) { input.disabled = true; });
      msg.textContent = 'This site was built without its list of names, so no one can be picked here.';
    }
    show();
  }

  function init() {
    var root = global.document.querySelector('[data-relate-page]');
    if (root) page(root);
  }
  if (global.document.readyState === 'loading') global.document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof window !== 'undefined' ? window : this);
