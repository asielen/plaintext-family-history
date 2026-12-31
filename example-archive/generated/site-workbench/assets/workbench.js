/* workbench.js - the real client for `fha serve`.
 *
 * Adapted from the wireframe's assets/workbench.js. The wireframe faked every
 * write in-page; this version talks to the running server:
 *   - every mutation is a two-step POST /api/run: dry_run:true (preview) then
 *     dry_run:false (apply), with the per-process CSRF token in X-FHA-CSRF.
 *   - the preview step renders the SERVER's own messages (the engines' plain
 *     diffs and next-steps) plus the cli_echo (the exact fha command the button
 *     equals - the parity rule made visible).
 *   - after a live apply the page reloads (refresh-on-use: serve invalidated the
 *     snapshot, so the next GET rebuilds it fresh), and says once at its foot
 *     how to undo that.
 *   - the search box and the in-modal lookups call GET /api/find (debounced).
 *
 * Kept from the wireframe: template cloning, data-wb-fill prefill, the step
 * wizard, showif conditional fields, Escape/overlay close, the copy-echo button,
 * the review re-parent toggle, insert-at-cursor for prose links, the drop zone.
 * Nothing writes without the human clicking Apply on a real dry-run preview.
 */
(function () {
  'use strict';

  var overlay = null;
  var openerBtn = null;
  /* Set instead of an immediate reload when a successful result still carries
     a warning (e.g. the asset saved but its note sidecar did not) - reloading
     right away would erase the warning before the human can read or copy it.
     closeModal() honors this the moment they dismiss the modal themselves. */
  var reloadOnClose = false;

  function csrfToken() {
    var m = document.querySelector('meta[name="fha-csrf"]');
    return m ? m.getAttribute('content') : '';
  }

  /* Which vitals get a provisional (unsourced) slot - read once at startup
     from the <meta name="fha-provisional"> tag site.py renders from
     _lib.PROVISIONAL_VITAL_FIELDS, so this list cannot drift from the
     server's copy. Falls back to the historical birth/death pair when the
     meta tag is missing (a non-workbench page, or an older build) so the
     milestone router still degrades safely. */
  var PROVISIONAL_FIELDS = (function () {
    var m = document.querySelector('meta[name="fha-provisional"]');
    var content = m ? m.getAttribute('content') : '';
    var fields = (content || '').trim().split(/\s+/).filter(function (s) { return s; });
    return fields.length ? fields : ['birth', 'death'];
  })();

  function $all(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }

  function esc(s) {
    // Every call site splices this into HTML - some (the lookup-result
    // buttons) into double-quoted attributes via innerHTML. Without
    // escaping '"' too, a label carrying one (`John "Jack" Smith`) closes
    // the attribute early and lets the rest of the label - or a crafted
    // archive label - inject new attributes into the element.
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  /* Insert text at a textarea/input caret (or append if unfocused). */
  function insertAtCursor(el, text) {
    var s = el.selectionStart, e = el.selectionEnd;
    if (typeof s === 'number') {
      el.value = el.value.slice(0, s) + text + el.value.slice(e);
      el.selectionStart = el.selectionEnd = s + text.length;
    } else {
      el.value += text;
    }
    el.focus();
  }

  /* A dropped `[` or `]` turns a `[[S-id|caption]]` link or `![[S-id]]`
     photo embed into text the site renderer no longer recognizes at all -
     it falls back to literal escaped text with no error shown anywhere. A
     live count-mismatch warning here is the earliest point a human can
     catch that, well before Preview/Apply. Purely advisory - it never
     blocks submission, since a `[[`/`]]` can legitimately appear unbalanced
     mid-edit (e.g. while typing a new link). */
  function updateBracketWarning(el) {
    var field = el.closest('.wb-field');
    var warn = field && field.querySelector('.wb-bracket-warn');
    if (!warn) return;
    var opens = (el.value.match(/\[\[/g) || []).length;
    var closes = (el.value.match(/\]\]/g) || []).length;
    if (opens === closes) { warn.hidden = true; return; }
    warn.hidden = false;
    warn.textContent = 'Heads up: ' + opens + ' "[[" but ' + closes + ' "]]" - a missing '
      + 'bracket will make a link or photo show as raw text instead.';
  }

  /* Copy form-control values into any [data-wb-sub="<name>"] placeholder.
     [data-wb-sub-stem] is the same but strips the extension - the upload
     modal's sidecar preview needs the STEM (photo.jpg -> photo.notes.md,
     process.py's pairing rule), not the full name. */
  function substitute(modal) {
    function readField(name) {
      var val = null;
      $all('[name="' + name + '"]', modal).forEach(function (c) {
        if (c.type === 'radio') { if (c.checked) val = c.value; }
        else val = c.value;
      });
      return val;
    }
    $all('[data-wb-sub]', modal).forEach(function (el) {
      var val = readField(el.getAttribute('data-wb-sub'));
      if (val !== null) el.textContent = val;
    });
    $all('[data-wb-sub-stem]', modal).forEach(function (el) {
      var val = readField(el.getAttribute('data-wb-sub-stem'));
      if (val !== null) el.textContent = val.replace(/\.[^.\/]+$/, '');
    });
  }

  /* Show one `.wb-step` and hide the rest. `target` is either a zero-based
     wizard-step index (the static form steps) or the step element itself
     (the server-rendered preview/apply/error result, built on the fly by
     ensurePreviewStep - it has no fixed index to name). */
  function showStep(modal, target) {
    $all('.wb-step', modal).forEach(function (s, i) {
      s.hidden = (typeof target === 'number') ? (i !== target) : (s !== target);
    });
    modal.scrollIntoView({ block: 'nearest' });
  }

  /* Show a field only when another control has a given value:
     data-wb-showif="mtype:Married"  (hidden fields are cleared so they don't submit). */
  function updateShowIf(modal) {
    $all('[data-wb-showif]', modal).forEach(function (el) {
      var spec = el.getAttribute('data-wb-showif').split(':');
      var ctrl = modal.querySelector('[name="' + spec[0] + '"]');
      var show = ctrl && ctrl.value === spec[1];
      el.hidden = !show;
      if (!show) $all('input, textarea, select', el).forEach(function (i) { i.value = ''; });
    });
  }

  function closeModal() {
    if (overlay && overlay.firstChild._busy) return;   /* see setBusy */
    if (overlay) {
      overlay.remove();
      overlay = null;
      openerBtn = null;
      document.body.style.overflow = '';
    }
    if (reloadOnClose) {
      reloadOnClose = false;
      location.reload();
    }
  }

  /* The "confirmed absence" (negated) toggle for the add-a-claim modal.
     It rides on the claim.new form so the browser can author a SPEC 8.6
     negative fact - "we researched and it did not happen" - the same
     `fha claim new ... --negated` the CLI already offers. collect() turns any
     checkbox into a real boolean arg by name, so wiring is just this control:
     checked sends negated:true (schema keeps it a bool, echo appends --negated
     and run_claim_new writes `negated: true` + `evidence: negative`), unchecked
     sends negated:false and mints an ordinary positive claim. Scoped to
     tpl-add-claim so the milestone/add-event flows keep their own shape. */
  function addNegatedToggle(modal, tpl) {
    if (!tpl || tpl.id !== 'tpl-add-claim') return;
    var step = modal.querySelector('.wb-step');
    if (!step) return;
    var field = document.createElement('div');
    field.className = 'wb-field';
    var label = document.createElement('label');
    var box = document.createElement('input');
    box.type = 'checkbox';
    box.name = 'negated';
    label.appendChild(box);
    label.appendChild(document.createTextNode(' Confirmed absence (this did NOT happen, after research)'));
    var hint = document.createElement('p');
    hint.className = 'wb-hint';
    hint.textContent = 'Records a negative fact - e.g. type "marriage" with this checked = '
      + 'confirmed never married. Writes negated: true and evidence: negative.';
    field.appendChild(label);
    field.appendChild(hint);
    var foot = step.querySelector('.wb-modal-foot');
    if (foot) step.insertBefore(field, foot);
    else step.appendChild(field);
  }

  function openModal(btn, tplId) {
    var tpl = document.getElementById(tplId || btn.getAttribute('data-wb-open'));
    if (!tpl) return null;
    if (overlay) closeModal();   /* no stacking */
    if (overlay) return null;    /* that one still waits for an answer */
    openerBtn = btn;
    overlay = document.createElement('div');
    overlay.className = 'wb-overlay';
    var modal = document.createElement('div');
    modal.className = 'wb-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.appendChild(tpl.content.cloneNode(true));
    addNegatedToggle(modal, tpl);
    overlay.appendChild(modal);
    document.body.appendChild(overlay);
    document.body.style.overflow = 'hidden';

    /* Carry the verb/build + any fixed args onto the modal so the two-step
       runner can read them. A template declares its own default verb/build; the
       opener may override the verb and always supplies the fixed args (the
       C-id/P-id/S-id the button acts on). */
    var verb = btn.getAttribute('data-wb-verb') || tpl.getAttribute('data-wb-verb');
    var build = btn.getAttribute('data-wb-build') || tpl.getAttribute('data-wb-build');
    if (verb) modal.setAttribute('data-wb-verb', verb);
    if (build) modal.setAttribute('data-wb-build', build);
    if (btn.getAttribute('data-wb-args')) modal.setAttribute('data-wb-args', btn.getAttribute('data-wb-args'));
    var applyLabel = btn.getAttribute('data-wb-apply-label') || tpl.getAttribute('data-wb-apply-label');
    if (applyLabel) modal.setAttribute('data-wb-apply-label', applyLabel);
    /* Opener-supplied heading (e.g. the co-occurrence pair's names) - the
       modal must say WHO it acts on, not just what it does. */
    var title = btn.getAttribute('data-wb-title');
    if (title) { var h3 = modal.querySelector('h3'); if (h3) h3.textContent = title; }

    /* opener may inject a filename (drop zone) or a person name (mint "+") */
    var fname = btn.getAttribute('data-wb-file-name');
    if (fname) { var fi = modal.querySelector('[name="filename"]'); if (fi) fi.value = fname; }
    var pname = btn.getAttribute('data-wb-name');
    if (pname) { var ni = modal.querySelector('[name="name"]'); if (ni) ni.value = pname; }

    /* generic field prefill: data-wb-fill="field=value|field2=value2".
       A radio GROUP shares one `name` across several inputs - querySelector
       would grab only the first of them and stomp its OWN value attribute
       (silently turning "deceased" into whatever value was being prefilled,
       still unchecked) rather than checking the one that actually matches.
       querySelectorAll + per-element handling covers both shapes; every
       existing single-target usage (a <select> or plain <input>) still has
       exactly one match, so this is a no-op behavior change for those. */
    var fill = btn.getAttribute('data-wb-fill');
    if (fill) {
      fill.split('|').forEach(function (pair) {
        var i = pair.indexOf('=');
        if (i < 0) return;
        var val = pair.slice(i + 1);
        $all('[name="' + pair.slice(0, i) + '"]', modal).forEach(function (c) {
          if (c.type === 'radio') c.checked = (c.value === val);
          else c.value = val;
        });
      });
    }
    /* Same idea as data-wb-fill, but for values that may themselves contain
       '|' or '=' (a claim's free-text value/place) - JSON has no delimiter
       to collide with. data-wb-fill stays as the simple string form for
       fixed short values (a status literal); this is for "prefill this
       modal with a specific record's current data". */
    var prefill = btn.getAttribute('data-wb-prefill');
    if (prefill) {
      try {
        var pf = JSON.parse(prefill);
        $all('[data-wb-parts]', modal).forEach(function (box) {
          box._type = pf.claim_type || '';
          box._opened = readParts(pf.roles);
          box._kept = readParts(pf.roles);
        });
        for (var pkey in pf) {
          var pval = pf[pkey];
          $all('[name="' + pkey + '"]', modal).forEach(function (c) {
            if (c.type === 'radio') c.checked = (c.value === pval);
            else c.value = pval;
          });
        }
      } catch (e) { /* malformed prefill JSON - leave fields as authored */ }
    }
    substitute(modal);
    updateShowIf(modal);
    showStep(modal, 0);
    $all('textarea[name="text"]', modal).forEach(updateBracketWarning);
    /* a prefilled ID field (Edit & accept's People list) resolves to names
       right away, so the human reviews people, not Crockford strings */
    $all('input[data-wb-refmode="id"]', modal).forEach(renderIdNames);

    /* A "direct" modal (no input form - e.g. Accept as-is, Dispute) jumps
       straight to a real dry-run preview. Remember it on the modal: its step 0
       is an empty shell, so the preview foot must not offer a Back button
       into nothing (wireframe: single-step modals foot Cancel + Apply only). */
    if (btn.hasAttribute('data-wb-direct')) { modal.setAttribute('data-wb-direct', ''); runPreview(modal); }
    else {
      var focusable = modal.querySelector('input, textarea, select, button');
      if (focusable) try { focusable.focus(); } catch (e) {}
    }
    return modal;
  }

  /* --- the two-step /api/run flow ------------------------------------------ */

  /* Gather {verb, args} from a modal. Fixed args (from data-wb-args JSON) seed
     args FIRST; named form fields are read after and OVERRIDE them when the
     field has a non-blank value, so a form control that shares a fixed arg's
     name (e.g. relation_type on tpl-add-family, prefilled by the opener but
     still a live <select> the human can change) reflects what is actually on
     screen. A blank field never overrides a fixed arg - it is simply dropped,
     same as before - so person_id/claim_id/source_id/path style fixed args
     (which have no same-named form control) are unaffected either way. */
  function collect(modal) {
    var verb = modal.getAttribute('data-wb-verb');
    var args = {};
    var fixed = modal.getAttribute('data-wb-args');
    if (fixed) { try { var f = JSON.parse(fixed); for (var k in f) args[k] = f[k]; } catch (e) {} }
    $all('[name]', modal).forEach(function (c) {
      var name = c.getAttribute('name');
      if (!name) return;
      if (c.type === 'radio') { if (c.checked) args[name] = c.value; return; }
      if (c.type === 'checkbox') { args[name] = c.checked; return; }
      var v = c.value;
      /* data-wb-allowempty: a whole-list REPLACE field (the aka/history
         textareas) where blank is a real value - "clear the list" - not an
         untouched field to drop. Everything else keeps the blank-means-
         omitted rule (a blank field never overrides a fixed arg). P2 codex
         finding, round 3, PR #31: deleting every line used to submit
         nothing, so the engine refused "nothing to change". */
      if (v !== null && (String(v).trim() !== '' || c.hasAttribute('data-wb-allowempty'))) {
        args[name] = v;
      }
    });
    /* A hidden `data-wb-idfield="otherName"` control (set by the lookup
       click handler below when a result is picked by id) names the
       plain-text field it supersedes: when both are non-blank, drop the
       plain-text one so the resolved id travels alone (e.g. a claim's
       `place` L-id instead of a `place_text` wording). The server treats
       the two as INDEPENDENT keys (SPEC 15 - they legally coexist and an
       unsent key is left untouched), so the drop exists to keep a pick
       from dragging a stale copy of its display label in as `place_text` -
       not because the pair would be refused. Typing in the visible field
       clears the paired id (the input handler below), so fresh human text
       always outranks a stale pick; `data-wb-keeppair` opts a pair out
       when its builder routes the two values to different verbs. A
       manually typed plain-text field with no lookup pick is unaffected:
       the idfield stays blank and collect() already dropped it above. */
    $all('[data-wb-idfield]', modal).forEach(function (idEl) {
      var idName = idEl.getAttribute('name');
      var pairName = idEl.getAttribute('data-wb-idfield');
      /* data-wb-keeppair: keep the visible text BESIDE the resolved id -
         for a builder that routes to different verbs wanting different
         representations (the milestone modal: a claim wants the L-id, a
         provisional estimate wants the human-readable place text). */
      if (idEl.hasAttribute('data-wb-keeppair')) return;
      if (idName && pairName && args[idName] !== undefined) delete args[pairName];
    });
    /* Who is who: only the parts of the people being sent. */
    var parts = modal.querySelector('[data-wb-parts]');
    if (parts) addParts(args, parts);
    /* A per-modal builder can rewrite (verb, args) - milestone routing, the
       sex/gender selector, the multi-field name lists. */
    var build = modal.getAttribute('data-wb-build');
    if (build && BUILDERS[build]) {
      var out = BUILDERS[build](args, modal);
      if (out && out.verb) verb = out.verb;
      if (out && out.args) args = out.args;
    }
    return { verb: verb, args: args };
  }

  /* A non-2xx JSON payload (the normal "engine refused this" shape) still
     flows through as a resolved result - callers already check result.ok /
     result._http. But a non-2xx response that is NOT JSON (a CSRF or Host-
     header check failing before the request ever reaches the engine, which
     answers with a plain-text or HTML refusal) used to hit r.json()'s parse
     failure and get swallowed by the generic "Could not reach fha serve"
     catch-all - hiding the one message ("reload the page you opened") that
     would actually get the human unstuck. Read that body as text instead and
     reject with it tagged, so the .catch handlers below can tell a real
     network failure from a readable server refusal and show the right one.
     Shared by apiRun (JSON body) and the upload handler (multipart body) -
     both hit the same CSRF/Host gate ahead of their own handler, which
     answers with this same plain-text shape either way. */
  function fetchJsonOrRefusal(url, opts) {
    return fetch(url, opts).then(function (r) {
      var ctype = r.headers.get('content-type') || '';
      if (!r.ok && ctype.indexOf('application/json') === -1) {
        return r.text().then(function (text) {
          var err = new Error(text.trim() || ('The server refused this request (status ' + r.status + ').'));
          err.wbServerText = true;
          throw err;
        });
      }
      return r.json().then(function (j) { j._http = r.status; return j; });
    });
  }

  function apiRun(verb, args, dryRun) {
    return fetchJsonOrRefusal('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-FHA-CSRF': csrfToken() },
      body: JSON.stringify({ verb: verb, args: args, dry_run: dryRun })
    });
  }

  /* A unified-diff/YAML line is classified independent of its message's
     `level` - the engine emits every diff line (added or removed) as one
     'info' message each, so coloring by level alone painted removed lines
     the same green as added ones. */
  function classifyDiffLine(line) {
    if (/^@@.*@@/.test(line)) return 'wb-diff-hunk';
    if (/^--- /.test(line) || /^\+\+\+ /.test(line)) return 'wb-diff-file';
    if (/^\+(?!\+\+)/.test(line)) return 'add';
    if (/^-(?!--)/.test(line)) return 'del';
    return null;
  }

  /* Bolds a leading `key:` (YAML frontmatter shape) so a preview reads as
     field/value pairs rather than a wall of text. Deliberately narrow -
     the key token allows only word chars/hyphens, so an ordinary prose
     sentence with a colon in it ("Born: ...") can't get misread since a
     real prose line has a space before the colon's subject, not right
     after it. */
  var YAML_KEY_RE = /^(\s*(?:[+-]\s*)?)([A-Za-z_][\w-]*)(:)(\s.*|)$/;
  function highlightYamlKey(line) {
    var m = YAML_KEY_RE.exec(line);
    if (!m) return esc(line);
    return esc(m[1]) + '<span class="wb-yaml-key">' + esc(m[2]) + '</span>' + esc(m[3]) + esc(m[4]);
  }

  function renderMessages(result) {
    var out = '';
    (result.messages || []).forEach(function (m) {
      var baseCls = m.level === 'error' ? 'del' : (m.level === 'warning' ? 'ctx' : 'add');
      (m.text || '').split('\n').forEach(function (line) {
        var diffCls = classifyDiffLine(line);
        var cls = diffCls || baseCls;
        var html = (diffCls === 'wb-diff-hunk' || diffCls === 'wb-diff-file')
          ? esc(line) : highlightYamlKey(line);
        out += '<span class="' + cls + '">' + (html || '&nbsp;') + '</span>';
      });
      if (m.next_step) out += '<span class="ctx">  next: ' + esc(m.next_step) + '</span>';
    });
    return out || '<span class="ctx">(no changes)</span>';
  }

  function cliBlock(label, command) {
    if (!command) return '';
    return '<p class="wb-cli-label">' + label + '</p>' +
      '<div class="wb-cli"><code>' + esc(command) + '</code>' +
      '<button type="button" class="btn btn-sm" data-wb-copy>copy</button></div>';
  }

  /* A change is made: load the page again, to show it. A warning is to be read
     first, so then that waits until he closes the dialog. The dialog says how
     to undo the change, and is gone before he has read that, so the new page
     says it once more, along its foot, until he closes that or goes on. */
  function loadAgain(result) {
    try { sessionStorage.setItem('wb-undo', result.undo || ''); } catch (e) { /* the dialog has said it */ }
    var hasWarning = (result.messages || []).some(function (m) { return m.level === 'warning'; });
    if (hasWarning) reloadOnClose = true;
    else setTimeout(function () { location.reload(); }, 700);
  }
  (function () {
    var undo = '';
    try { undo = sessionStorage.getItem('wb-undo'); sessionStorage.removeItem('wb-undo'); } catch (e) { /* nothing kept */ }
    if (!undo) return;
    var line = document.createElement('div');
    line.className = 'wb-undo';
    line.setAttribute('role', 'status');
    line.innerHTML = cliBlock('To undo what you just did:', undo) +
      '<button type="button" class="btn btn-sm">Close</button>';
    line.lastChild.addEventListener('click', function () { line.remove(); });
    document.body.appendChild(line);
  })();

  /* The shared body of the two-step /api/run flow. `dryRun` picks which of
     the two calls this is and, since the two calls differ only in wording
     and which buttons/follow-up appear (never in the request/response
     handling), also picks the right copy and footer for the result:
       preview (dryRun=true)  - collects fresh args every time, refuses a
         blank or '__unwritable__' verb before ever calling the server, and
         stashes the collected {verb, args} on the modal (`modal._run`) so
         the apply step reuses exactly what was previewed rather than
         re-reading the form (which may have changed under the human's
         cursor while the request was in flight).
       apply (dryRun=false)   - reuses `modal._run` when present (falling
         back to a fresh collect only if apply is somehow invoked without a
         prior preview), and reloads the page on success so the rebuilt
         snapshot (serve invalidates it after any write) is what the human
         sees next.
     `override` (optional) is a {verb, args} to preview instead of a fresh
     collect - the "create a separate record anyway" button re-runs the SAME
     preview with args.force set, so the form is not re-read. */
  function runVerb(modal, dryRun, override) {
    if (dryRun && !override && (askForTheKind(modal) || askForTheWord(modal))) return;
    var c = override || (dryRun ? collect(modal) : (modal._run || collect(modal)));
    if (dryRun) {
      if (!c.verb) return;
      if (c.verb === '__unwritable__') {
        var host0 = ensurePreviewStep(modal);
        var body0 = (c.args && c.args.reason === 'married-dated')
          ? '<p class="wb-kicker">The date and place need a source</p>' +
            '<h3>An unsourced marriage records only the spouse tie</h3>' +
            '<pre class="wb-diff"><span class="ctx">Without a source there is nowhere to keep a marriage date or ' +
            'place - applying would silently drop what you typed. Pick a source above (the marriage becomes a ' +
            'claim carrying the date and place), or clear the Date/Place fields to record just the spouse as an ' +
            'unsourced family-tie belief.</span></pre>'
          : '<p class="wb-kicker">No provisional slot</p>' +
            '<h3>This one needs a source</h3>' +
            '<pre class="wb-diff"><span class="ctx">An unsourced baptism or burial has no summary slot (owner decision). ' +
            'Record it with a source (it becomes a claim), or leave it as a research note ' +
            'until a record backs it.</span></pre>';
        host0.innerHTML = body0 +
          '<div class="wb-modal-foot"><button type="button" class="btn" data-wb-back>&larr; Back</button>' +
          '<button type="button" class="btn btn-primary" data-wb-close>Close</button></div>';
        showStep(modal, host0);
        return;
      }
    }
    if (dryRun) clearNotes(modal);
    setBusy(modal, true);
    apiRun(c.verb, c.args, dryRun).then(function (result) {
      setBusy(modal, false);
      if (dryRun) {
        modal._run = c;
        /* A minting verb's dry run draws a REAL id (mint_ids picks randomly
           on every call, by design - see person.run_new/claim.run_claim_new)
           and shows it in the preview diff. Thread that id back into the
           args Apply will send, so the record Apply actually creates is the
           SAME one the human just approved, not a second independently-
           minted id (P2 codex finding, round 5, PR #30). */
        if (result.ok && result.data) {
          if (c.verb === 'person.new' && result.data.person_id) {
            modal._run.args.person_id = result.data.person_id;
          } else if (c.verb === 'person.add_family' && result.data.new_person_id) {
            modal._run.args.new_person_id = result.data.new_person_id;
          } else if (c.verb === 'claim.new' && result.data.claim_id) {
            modal._run.args.claim_id = result.data.claim_id;
          } else if (c.verb === 'process.file' && result.data.source_id) {
            modal._run.args.source_id = result.data.source_id;
          }
        }
      }
      if (dryRun && result.ok === false && result.data && result.data.who_is_who &&
          askWhoIsWho(modal, c, result)) return;
      var host = ensurePreviewStep(modal);
      var ok = result.ok !== false && (result._http === 200);
      /* On a clean preview or a completed apply, most humans want the plain-
         English summary, not the raw diff - so the diff collapses behind a
         <details> and a one-line explainer takes its place. A failure (can't
         apply / nothing written) is the one thing worth reading immediately,
         so that case stays expanded with no explainer standing in front of it. */
      var explain = dryRun
        ? (ok ? '<p class="wb-preview-explain">Below is what the file will look like after this change. '
              + 'Click <strong>Apply</strong> to write it - your archive updates and the page refreshes.</p>' : '')
        : (ok ? '<p class="wb-preview-explain">Written to your archive. The page refreshes in a moment.</p>' : '');
      /* A warning (e.g. "this estimate is superseded by an existing accepted
         claim, so it will not show anywhere") describes something that will
         surprise the human even though the write itself succeeded - it must
         not be buried inside the collapsed technical diff below, or the one
         write-succeeded-but-nothing-visible-changed case this exists to
         explain goes right on looking like silent failure. */
      var warnings = (result.messages || []).filter(function (m) { return m.level === 'warning'; });
      var warnHtml = warnings.length
        ? '<div class="wb-warn-callout">' + warnings.map(function (m) {
            return '<p>' + esc(m.text) + '</p>';
          }).join('') + '</div>'
        : '';
      /* The family ties a claim makes: who will be listed as whose father, and
         whose record stays as it is. It is the part of the preview he can check
         against the paper, so it stands open. The server gives each as a
         sentence (`data.ties`). */
      var ties = (dryRun && ok && result.data && result.data.ties) || [];
      var gone = ties.filter(function (t) { return /^(no-longer|still)-lists$/.test(t.record); }).length;
      var none = ties.filter(function (t) { return t.tie === 'none'; }).length;
      var tiesHead = none === ties.length ? 'This ties nobody together yet:' :
        gone + none === ties.length ? 'What becomes of the ties this claim made:' :
          gone ? 'The ties this changes, person by person:' : 'The ties this makes, person by person:';
      var tiesHtml = ties.length
        ? '<div class="wb-ties"><strong>' + tiesHead + '</strong><ul>' +
          ties.map(function (t) { return '<li>' + esc(t.text) + '</li>'; }).join('') + '</ul></div>'
        : '';
      /* A name that already has a record (person.run_new's 'duplicate-name'
         refusal, issue #282) is a question, not a dead end: two people can
         share a name (a father and son). Say so in plain words and offer
         the --force path as a button, instead of a bare "Cannot apply". */
      var dupOffer = dryRun && !ok && result.data && result.data.status === 'duplicate-name';
      /* The page builds its own wording from data.duplicates (id, name,
         path, the alias that matched) rather than showing the engine's
         message, whose "run again with --force" sentence is CLI advice and
         would sit next to the button that does it. */
      var dupHtml = dupOffer
        ? '<p class="wb-preview-explain">This name already has a record in your archive:</p><ul>' +
          (result.data.duplicates || []).map(function (m) {
            var who = (m.id || 'a record with no ID yet') + (m.name ? ' - ' + m.name : '');
            if (m.field && m.field !== 'name' && m.matched) who += ' (also known as "' + m.matched + '")';
            return '<li>' + esc(who) + ' <span class="note">' + esc(m.path || '') + '</span></li>';
          }).join('') + '</ul>' +
          '<p class="wb-preview-explain">It is most likely the same person: close this and use that ' +
          'record. Only if you know this is someone else who shares the name (a father and son, say), ' +
          'create a separate record.</p>'
        : '';
      /* The death of someone marked as living: the engine refuses it, and only
         then does the page offer to say yes. Ticking previews again with the
         yes (`--confirm-deceased`); the box stays so he can take it back.
         It has no `name`, so Back and a new Preview start without it. */
      var confirmed = !!(c.args && c.args.confirm_deceased);
      var tickHtml = (result.data && result.data.confirm_deceased_offer) || (dryRun && confirmed)
        ? '<p class="wb-preview-explain"><label><input type="checkbox" data-wb-confirm-death'
          + (confirmed ? ' checked' : '') + '> <strong>Yes, this is their death</strong></label><br>'
          + 'Tick this only if you have checked the record. Apply then marks them as no longer living.</p>'
        : '';
      var diffHtml = dupOffer ? '' : '<pre class="wb-diff">' + renderMessages(result) + '</pre>';
      if (ok) diffHtml = '<details class="wb-diff-details"><summary>Show the technical preview</summary>' + diffHtml + '</details>';
      host.innerHTML =
        '<p class="wb-kicker">' + (dryRun ? 'Dry run - nothing written yet' : (ok ? 'Applied' : 'Not applied')) + '</p>' +
        '<h3>' + (dryRun ? (ok ? 'Preview' : 'Cannot apply yet') : (ok ? 'Done' : 'Nothing was written')) + '</h3>' +
        explain + dupHtml + tiesHtml + warnHtml + diffHtml + tickHtml +
        cliBlock('This button is exactly:', result.cli_echo) + cliBlock('To undo:', result.undo) +
        /* data-wb-apply-label lets a verb name its own apply action
           ('Rebuild' for publish). */
        (dryRun
          ? footer(modal, 'Cancel',
             (ok ? '<button type="button" class="btn btn-primary" data-wb-apply-run>'
                   + esc(modal.getAttribute('data-wb-apply-label') || 'Apply') + '</button>' : '') +
             (dupOffer ? '<button type="button" class="btn btn-primary" data-wb-force-run>'
                   + 'Create a separate record anyway</button>' : ''))
          : ok ? DONE : notDone(modal, 'data-wb-apply-run'));
      showStep(modal, host);
      if (!dryRun && ok) loadAgain(result);
    }).catch(function (e) {
      setBusy(modal, false);
      showError(modal, (e && e.wbServerText && e.message) || 'Could not reach fha serve - is it still running?',
                dryRun ? 'data-wb-preview' : 'data-wb-apply-run');
    });
  }

  /* The foot of a result. No Back on a direct modal - its step 0 is an empty
     shell, so Back would land on a blank dead-end (wireframe: single-step
     modals foot Cancel + Apply only). */
  function footer(modal, leave, more) {
    return '<div class="wb-modal-foot">' +
      (modal.hasAttribute('data-wb-direct') ? '' :
        '<button type="button" class="btn" data-wb-back>&larr; Back</button>') +
      '<button type="button" class="btn" data-wb-close>' + leave + '</button>' + (more || '') + '</div>';
  }
  var DONE = '<div class="wb-modal-foot"><button type="button" class="btn btn-primary" data-wb-close>Done</button></div>';

  /* And of something that was not done. What he typed is still in the form:
     he can go back to it, or try once more as it is (`again` is what the
     button that did it carries). */
  function notDone(modal, again) {
    return (modal.hasAttribute('data-wb-direct') ? '' :
        '<p class="wb-preview-explain">What you typed is still here.</p>') +
      footer(modal, 'Close', again && '<button type="button" class="btn btn-primary" ' + again + '>Try again</button>');
  }

  function runPreview(modal) { runVerb(modal, true); }
  function runApply(modal) { runVerb(modal, false); }

  function ensurePreviewStep(modal) {
    var host = modal.querySelector('.wb-step-dynamic');
    if (!host) {
      host = document.createElement('div');
      host.className = 'wb-step wb-step-dynamic';
      modal.appendChild(host);
    }
    return host;
  }
  /* Until the answer to a request is there the buttons are grey and the
     dialog stays open: closed, it would take what he typed with it, and nobody
     would see how it ended. An answer can be long in coming while another fha
     command works in the archive; then a line above the buttons says so. */
  function setBusy(modal, busy) {
    var mine = modal._busy = busy ? {} : null;
    /* The death tick box too: unticked while Apply saves, it would take
       nothing back, and its new preview would cover the answer. */
    $all('button, [data-wb-confirm-death]', modal).forEach(function (b) { b.disabled = busy; });
    var line = modal.querySelector('.wb-waiting');
    if (line) line.remove();
    if (!busy) return;
    line = document.createElement('div');
    line.className = 'wb-warn-callout wb-waiting';
    line.setAttribute('role', 'status');
    line.hidden = true;
    line.appendChild(document.createElement('p'));
    var foot = $all('.wb-modal-foot', modal).filter(function (f) { return f.offsetParent; })[0];
    if (foot) foot.parentNode.insertBefore(line, foot);
    else modal.appendChild(line);
    setTimeout(function ask() {
      if (modal._busy !== mine) return;
      fetch('/api/waiting').then(function (r) { return r.json(); }).then(function (j) {
        line.firstChild.textContent = j.text || '';
        line.hidden = !j.text;
      }).catch(function () {}).then(function () { setTimeout(ask, 2000); });
    }, 1500);
  }
  function showError(modal, msg, again) {
    var host = ensurePreviewStep(modal);
    host.innerHTML = '<p class="wb-kicker">Error</p><h3>Something went wrong</h3>' +
      '<pre class="wb-diff"><span class="del">' + esc(msg) + '</span></pre>' + notDone(modal, again);
    showStep(modal, host);
  }

  /* --- who is who on a claim ----------------------------------------------- */

  /* Beside each person on a claim, a list of the parts they can have had on the
     record, in plain words over the words the archive keeps (SPEC 8.3). It
     never guesses: "no part chosen" sends nothing for that person, and the
     engine asks when the claim needs it. */
  var PARTS = [['child', 'child'], ['parent', 'parent'], ['spouse', 'husband or wife'],
               ['deceased', 'the one who died'], ['informant', 'gave the information'],
               ['head', 'head of the household'], ['household_member', 'household member'],
               ['witness', 'witness']];
  /* The parts of the other ties, listed on a relationship only. */
  var TIE_PARTS = [['sibling', 'brother or sister'], ['friend', 'friend'], ['associate', 'associate'],
                   ['neighbor', 'neighbor'], ['employee', 'employee'], ['employer', 'employer'],
                   ['enslaver', 'enslaver'], ['enslaved', 'the person enslaved'], ['member', 'member']];
  /* These tie people only on a claim that says its kind, so a form that cannot
     give one ("Correct the claim") has them only when the claim does already. */
  var NEED_A_KIND = ['friend', 'associate', 'neighbor', 'member'];
  var OTHER_PART = '__other__';
  /* The parts most likely on each kind of claim stand first in the list. */
  var LIKELY_PARTS = {
    birth: ['child', 'parent'], baptism: ['child', 'parent'],
    marriage: ['spouse'], divorce: ['spouse'],
    death: ['deceased', 'informant'], burial: ['deceased', 'informant'],
    census: ['head', 'household_member'], residence: ['head', 'household_member'],
    relationship: ['child', 'parent', 'sibling', 'spouse']
  };

  /* A part as the engine writes it. A colon would end the word in "part:p-id". */
  function partWord(text) {
    return String(text || '').replace(/:/g, ' ').trim().toLowerCase().replace(/[\s-]+/g, '_');
  }

  /* ["child:p-a", "parent:p-b,p-c"] -> {"p-a": ["child"], ...} */
  function readParts(lines) {
    var of = {};
    (lines || []).forEach(function (line) {
      var at = line.indexOf(':');
      line.slice(at + 1).split(',').forEach(function (pid) {
        pid = pid.trim().toLowerCase();
        (of[pid] = of[pid] || []).push(line.slice(0, at));
      });
    });
    return of;
  }

  function peopleField(box) { return box.closest('.wb-field').querySelector('input[name="persons"]'); }

  function peopleIn(box) {
    return peopleField(box).value.split(',').map(function (t) { return t.trim().toLowerCase(); })
      .filter(function (t, i, all) { return /^p-[0-9a-z]{4,}$/.test(t) && all.indexOf(t) === i; });
  }

  function claimType(box) {
    var select = box.closest('.wb-modal').querySelector('[name="claim_type"]');
    return (select && select.value) || box._type || '';
  }

  /* What the lists of parts are for: the type of the claim, and on a
     relationship the parts its kind is recorded with ("relationship:child,parent"),
     so another kind draws them again. On a form with no list of kinds it is
     "relationship/" with the parts that claim already has of those that need one. */
  function listsFor(box) {
    var type = claimType(box);
    if (type !== 'relationship') return type;
    var kind = box.closest('.wb-modal').querySelector('select[name="subtype"]');
    if (!kind) {
      var has = [].concat.apply([], Object.keys(box._opened || {}).map(function (p) { return box._opened[p]; }));
      return type + '/' + NEED_A_KIND.filter(function (w) { return has.indexOf(w) >= 0; }).join();
    }
    var needs = kind && kind.selectedOptions[0] && kind.selectedOptions[0].getAttribute('data-wb-needs');
    return needs ? type + ':' + needs : type;
  }
  function likelyParts(lists) {
    var needs = lists.split(':')[1];
    return needs ? needs.split(',') : (LIKELY_PARTS[lists.split('/')[0]] || []);
  }
  /* Whether a part can stay when the kind of relationship changes. A witness
     goes with any kind; a parent does not go with friends. */
  function partFits(lists, word) {
    var ties = PARTS.slice(0, 3).concat(TIE_PARTS).map(function (p) { return p[0]; });
    return lists.indexOf(':') < 0 || likelyParts(lists).indexOf(word) >= 0 || ties.indexOf(word) < 0;
  }
  /* Friends, sisters, a couple: everyone has the same part, so choosing the kind
     has said it, and it is filled in. Who is the child is his to choose. */
  function sharedPart(lists) {
    return lists.indexOf(':') > 0 && likelyParts(lists).length === 1 ? likelyParts(lists)[0] : '';
  }

  /* One list of parts. A word the claim already has that is not in it (mother,
     godparent) is offered as it is, so saving never changes it. */
  function fillPartList(select, type, chosen) {
    var likely = likelyParts(type), all = PARTS.concat(TIE_PARTS);
    var known = all.map(function (p) { return p[0]; });
    var held = type.split('/')[1];
    var listed = (/^relationship/.test(type) ? all : PARTS).map(function (p) { return p[0]; })
      .filter(function (w) { return held === undefined || NEED_A_KIND.indexOf(w) < 0 || held.split(',').indexOf(w) >= 0; });
    var words = likely.concat(listed.filter(function (w) { return likely.indexOf(w) < 0; }));
    if (chosen && chosen !== OTHER_PART && words.indexOf(chosen) < 0) words.unshift(chosen);
    select.innerHTML = '<option value="">(no part chosen)</option>' + words.map(function (w) {
      var i = known.indexOf(w);
      return '<option value="' + esc(w) + '">' + esc(i < 0 ? w.replace(/_/g, ' ') : all[i][1]) + '</option>';
    }).join('') + '<option value="' + OTHER_PART + '">other&hellip;</option>';
    select.value = chosen || '';
  }

  function addPartList(row, type, word) {
    var slot = document.createElement('span');
    slot.className = 'wb-part';
    slot.innerHTML = '<select data-wb-part></select>' +
      '<input type="text" data-wb-part-word placeholder="one word, such as godparent" hidden>';
    fillPartList(slot.firstChild, type, word);
    row.querySelector('.wb-part-lists').appendChild(slot);
    labelPartLists(row);
    return slot.firstChild;
  }

  /* A list read aloud says whose part it is. */
  function labelPartLists(row) {
    var name = row.querySelector('.wb-part-who').textContent;
    $all('[data-wb-part]', row).forEach(function (s) { s.setAttribute('aria-label', 'What part did ' + name + ' have?'); });
    $all('[data-wb-part-word]', row).forEach(function (i) { i.setAttribute('aria-label', 'The part ' + name + ' had, in one word'); });
  }

  function setPersonParts(row, type, words) {
    row.querySelector('.wb-part-lists').innerHTML = '';
    (words && words.length ? words : ['']).forEach(function (w) { addPartList(row, type, w); });
  }

  /* What is chosen in one person's lists, each part once. */
  function chosenParts(row) {
    return $all('.wb-part', row).map(function (slot) {
      var v = slot.firstChild.value;
      return v === OTHER_PART ? partWord(slot.lastChild.value) : v;
    }).filter(function (w, i, all) { return w && all.indexOf(w) === i; });
  }

  /* One row for each person in the People field. Somebody taken off takes
     their part with them, and has it again when put back. */
  function renderParts(box) {
    var type = listsFor(box), pids = peopleIn(box), rows = {};
    var shared = sharedPart(type), filled = box._shared || '';
    box._kept = box._kept || {};
    $all('.wb-part-row', box).forEach(function (row) {
      var pid = row.getAttribute('data-pid');
      box._kept[pid] = chosenParts(row);
      if (pids.indexOf(pid) < 0) row.remove(); else rows[pid] = row;
    });
    if (!box.firstChild) {
      box.innerHTML = '<p class="wb-hint">What part did each person have on this record? ' +
        '<span data-wb-couple>Two people on a marriage or divorce are the couple: choose a part only if one of them is not.</span></p>';
    }
    pids.forEach(function (pid) {
      var row = rows[pid];
      if (!row) {
        row = document.createElement('div');
        row.className = 'wb-part-row';
        row.setAttribute('data-pid', pid);
        row.innerHTML = '<span class="wb-part-who"></span><span class="wb-part-lists"></span>' +
          '<button type="button" class="wb-lookuptoggle" data-wb-more-parts>+ another part</button>';
        var kept = (box._kept[pid] || []).filter(function (w) { return partFits(type, w); });
        setPersonParts(row, type, kept.length || (box._kept[pid] && !shared) ? kept : [shared]);
      } else if (box._shownType !== type) {
        /* What another kind filled in goes with that kind, and so does a part he
           chose that the new one does not have. */
        var were = chosenParts(row).join();
        $all('[data-wb-part]', row).forEach(function (s) { fillPartList(s, type, partFits(type, s.value) ? s.value : ''); });
        if (were === filled || (were && !chosenParts(row).length)) setPersonParts(row, type, [shared]);
      }
      var name = idNameCache[pid] || pid;
      if (row.firstChild.textContent !== name) {
        row.firstChild.textContent = name;
        row.firstChild.title = pid;
        labelPartLists(row);
      }
      if (box.children[pids.indexOf(pid) + 1] !== row) box.insertBefore(row, box.children[pids.indexOf(pid) + 1] || null);
    });
    box._shownType = type;
    box._shared = shared;
    box.querySelector('[data-wb-couple]').hidden =
      !(pids.length === 2 && (type === 'marriage' || type === 'divorce'));
    box.hidden = !pids.length;
  }

  /* `roles` for the request, as `--role` takes it: "parent:p-a,p-b" for each
     part. When he changed none, the server is told so (`roles_as_opened`) and
     leaves the claim's own alone, so a correction of the date rewrites nothing
     else. Once the engine has asked who is who, what the form shows is his
     answer, changed or not. */
  function addParts(args, box) {
    var opened = box._opened || {}, lines = {}, now = [], before = [], newcomer = false;
    $all('.wb-part-row', box).forEach(function (row) {
      var pid = row.getAttribute('data-pid'), words = chosenParts(row);
      words.forEach(function (w) { (lines[w] = lines[w] || []).push(pid); now.push(w + ':' + pid); });
      if (!opened[pid] && !words.length) newcomer = true;
    });
    Object.keys(opened).forEach(function (pid) {
      opened[pid].forEach(function (w) { before.push(w + ':' + pid); });
    });
    var roles = Object.keys(lines).map(function (w) { return w + ':' + lines[w].join(','); });
    if (!box._asked && now.sort().join() === before.sort().join()) {
      if (roles.length) { args.roles = roles; args.roles_as_opened = true; }
      return;
    }
    /* He put one person in place of another and chose nothing: nobody has said
       what part the new one has, so the engine is left to ask. */
    if (newcomer && !box._touched) return;
    if (box.querySelector('.wb-part-row')) args.roles = roles;
  }

  /* A relationship says what kind it is: with none, a parent and child would be
     recorded as by birth without his having said so. True when it stops to ask. */
  function askForTheKind(modal) {
    var kind = modal.querySelector('[data-wb-showif="claim_type:relationship"] select[name="subtype"]');
    var box = modal.querySelector('[data-wb-parts]');
    if (!kind || !box || kind.closest('.wb-field').hidden || kind.selectedIndex > 0) return false;
    noteAbove(box, ['What kind of relationship is it? Choose one from the list under "Kind of relationship".']);
    kind.focus();
    return true;
  }

  /* "other" with nothing typed is no answer: sent as none, two people on a
     marriage would both be written as the couple. True when it stops here to
     ask for the word. */
  function askForTheWord(modal) {
    var box = modal.querySelector('[data-wb-parts]');
    if (!box) return false;
    renderParts(box);
    var empty = $all('.wb-part', box).filter(function (slot) {
      return slot.firstChild.value === OTHER_PART && !partWord(slot.lastChild.value);
    })[0];
    if (!empty) return false;
    noteAbove(box, ['What part did ' + empty.closest('.wb-part-row').querySelector('.wb-part-who').textContent +
      ' have? Type it in the box under "other", or choose another word from the list.']);
    empty.lastChild.focus({ preventScroll: true });
    return true;
  }

  /* What there is to answer, above the People field. */
  function noteAbove(box, lines) {
    var modal = box.closest('.wb-modal'), field = box.closest('.wb-field');
    clearNotes(modal);
    var note = document.createElement('div');
    note.className = 'wb-warn-callout wb-parts-asked';
    note.setAttribute('role', 'status');
    lines.forEach(function (line) { note.appendChild(document.createElement('p')).textContent = line; });
    field.parentNode.insertBefore(note, field);
    showStep(modal, 0);
    note.scrollIntoView({ block: 'nearest' });
  }
  function clearNotes(modal) { $all('.wb-parts-asked', modal).forEach(function (n) { n.remove(); }); }

  /* The engine will not take the claim until it says who is who. Show the form
     with its question above the names and the likeliest parts filled in, for a
     yes or a change; nothing is written until he previews that and applies.
     Each person's part is proposed once: what he then leaves or changes is his
     answer, "no part chosen" too, and is not filled in over.
     "Accept as-is" and a milestone have no such form, so the one to correct
     the claim, or to add it, opens in their place. */
  function askWhoIsWho(modal, c, result) {
    var ask = result.data.who_is_who;
    var form = modal.querySelector('[data-wb-parts]') ? modal : openPartsForm(c, ask.claim_id);
    if (!form) return false;
    var box = form.querySelector('[data-wb-parts]');
    var likely = readParts(ask.roles), type = listsFor(box), filled = false, kept = false;
    renderParts(box);
    box._offered = box._offered || {};
    $all('.wb-part-row', box).forEach(function (row) {
      var pid = row.getAttribute('data-pid'), words = likely[pid];
      if (!words || words.join() === chosenParts(row).join()) return;
      if (box._offered[pid] === type) { kept = true; return; }
      setPersonParts(row, type, words);
      filled = true;
    });
    Object.keys(likely).forEach(function (pid) { box._offered[pid] = type; });
    box._touched = box._asked = true;
    var lines = [];
    result.messages.filter(function (m) { return m.level === 'error'; }).forEach(function (m) {
      lines = lines.concat(m.text.split('\n'));
    });
    if (filled) lines.push('The likeliest parts are filled in there: check them against the record.');
    if (kept) lines.push('Your own choices are left as they are, but the claim cannot be recorded with them. ' +
      'Choose a part for everyone, or "other" to type the word the record uses, or take the person off the list.');
    noteAbove(box, lines);
    var first = box.querySelector('[data-wb-part]');
    if (first) first.focus({ preventScroll: true });
    return true;
  }

  function openPartsForm(c, claimId) {
    if (c.verb === 'claim.review') {
      var opener = $all('[data-wb-open="tpl-claim-edit"]').filter(function (b) {
        try { return JSON.parse(b.getAttribute('data-wb-args')).claim_id.toLowerCase() === claimId.toLowerCase(); }
        catch (e) { return false; }
      })[0];
      var form = opener && openModal(opener);
      if (form && c.args.status) form.querySelector('[name="status"]').value = c.args.status;
      return form;
    }
    if (c.verb !== 'claim.new') return null;
    var btn = document.createElement('button'), filled = {};
    ['claim_type', 'value', 'date', 'place', 'place_text', 'persons', 'status'].forEach(function (k) {
      if (c.args[k] !== undefined) filled[k] = c.args[k];
    });
    btn.setAttribute('data-wb-args', JSON.stringify({ source_id: c.args.source_id }));
    btn.setAttribute('data-wb-prefill', JSON.stringify(filled));
    return openModal(btn, 'tpl-add-claim');
  }

  /* --- per-modal (verb, args) builders ------------------------------------ */

  /* Map the Unknown/Male/Female/Intersex/Other sex selector to sex/gender
     (owner decision 2026-07-11). Applies to person.new and add-family. */
  function applySexGender(args) {
    var s = args.sex; delete args.sex;
    var other = args.gender_other; delete args.gender_other;
    if (s === 'M' || s === 'Male') args.sex = 'M';
    else if (s === 'F' || s === 'Female') args.sex = 'F';
    else if (s === 'Intersex') args.sex = 'intersex';
    else if (s === 'Other' && other) args.gender = other;
    /* Unknown -> omit both */
    return args;
  }

  var BUILDERS = {
    /* person.new: name + optional sex/gender + provisional birth/death */
    person_new: function (args) {
      applySexGender(args);
      return { verb: 'person.new', args: args };
    },

    /* Milestone routing (contract SS6): the modal chooses the verb from the
       milestone type and whether a source was given.
         Born/Died  + no source -> person.estimate
         Married    + no source -> person.relate --spouse (hypothesis)
         Baptized/Buried + no source -> NOT writable (explained in modal)
         any vital  + source    -> claim.new with that --type, status accepted  */
    milestone: function (args) {
      var mtype = (args.mtype || '').toLowerCase(); delete args.mtype;
      var source = args.msource; delete args.msource;
      var pastedId = args.msource_id; delete args.msource_id;
      if (source === '__paste__') source = (pastedId || '').trim();
      var date = args.mdate; delete args.mdate;
      var place = args.mplace; delete args.mplace;
      var placeId = args.mplace_id; delete args.mplace_id;
      var spouse = args.mspouse; delete args.mspouse;
      var subject = args.person_id;
      var typeMap = { born: 'birth', died: 'death', married: 'marriage',
                      baptized: 'baptism', buried: 'burial' };
      var claimType = typeMap[mtype] || mtype;
      if (source) {
        var people = [subject];
        if (mtype === 'married' && spouse) people.push(spouse);
        var out = { source_id: source, claim_type: claimType,
                    value: (args.mvalue || claimType + ' of ' + (args.subject_name || subject)),
                    status: 'accepted' };
        if (date) out.date = date;
        /* placeId is set only when the lookup resolved a place (collect()
           drops the paired mplace text arg in that case - see the
           data-wb-idfield handling there); a plain-typed L-id (any case,
           no lookup used) is accepted too, since a human copy-pasting one
           from elsewhere types it in whatever case they found it. Anything
           else is prose - "the old farmhouse" - never a wikilink: the
           lookup no longer inserts one into this field. */
        if (placeId) out.place = placeId;
        else if (place) { if (/^l-/i.test(place)) out.place = place; else out.place_text = place; }
        out.persons = people.join(',');
        return { verb: 'claim.new', args: out };
      }
      /* Provisional (unsourced) slot: driven by PROVISIONAL_FIELDS (the meta
         tag mirroring _lib.PROVISIONAL_VITAL_FIELDS), not a hardcoded
         born/died literal - a policy change on the server side (e.g. adding
         a provisional field some day) needs no matching edit here. */
      if (PROVISIONAL_FIELDS.indexOf(claimType) !== -1) {
        var e = { person_id: subject };
        if (date) e[claimType] = date;
        /* The place travels too (wireframe: the unsourced summary line is
           '**Born:** <date> - <place>') - as the provisional
           birth_place/death_place frontmatter beside the date. These fields
           are FREE TEXT rendered literally, so the human-readable label wins
           over a picked L-id (which would show as 'L-...' on the summary
           row - P2 codex finding, round 5, PR #31); the id alone is the
           fallback when there is no label to prefer. */
        if (place || placeId) e[claimType + '_place'] = place || placeId;
        return { verb: 'person.estimate', args: e };
      }
      if (mtype === 'married') {
        /* An unsourced marriage records ONLY the spouse hypothesis -
           person.relate has no date/place slot, so a typed Date/Place would
           silently vanish on apply (P2 codex finding, round 6, PR #31).
           Refuse with the honest explanation instead of dropping the
           human's data. */
        if (date || place || placeId) {
          return { verb: '__unwritable__', args: { reason: 'married-dated' } };
        }
        return { verb: 'person.relate',
                 args: { person_id: subject, relation_type: 'spouse', target_id: spouse } };
      }
      /* Baptized/Buried unsourced: no provisional slot (owner decision). Signal
         a no-op the preview explains. */
      return { verb: '__unwritable__', args: { mtype: mtype } };
    },

    /* add-family: the combined mint+link verb. A lookup pick fills the hidden
       target_id (collect() then drops the visible name) -> the server just
       relates. A typed name with no pick -> the server mints a stub AND
       relates in one apply, echoing both commands (wireframe person.html
       dry-run). Vitals fields only matter on the mint path; the server
       ignores them when target_id is set. */
    add_family: function (args) {
      applySexGender(args);
      return { verb: 'person.add_family', args: args };
    },

    /* add-event: fold the cited-sources <select> + its "another source"
       escape hatch into claim.new's single source_id key. */
    add_event: function (args) {
      var pick = args.source_pick; delete args.source_pick;
      var manual = args.source_manual; delete args.source_manual;
      args.source_id = (pick === '__other__') ? (manual || '').trim() : (pick || '');
      return { verb: 'claim.new', args: args };
    }
  };

  /* --- review page: regroup queue items by source / by person -------------- */
  function setReviewView(view) {
    $all('.wb-toggle button[data-wb-view]').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-wb-view') === view);
    });
    $all('.wb-group').forEach(function (g) {
      g.hidden = g.getAttribute('data-wb-groupview') !== view;
    });
    $all('.queue-item[data-group-' + view + ']').forEach(function (item) {
      var slot = document.querySelector(item.getAttribute('data-group-' + view));
      if (slot) slot.appendChild(item);
    });
  }

  /* --- GET /api/find lookups ---------------------------------------------- */
  function debounce(fn, ms) {
    var t = null;
    return function () { var a = arguments, self = this;
      clearTimeout(t); t = setTimeout(function () { fn.apply(self, a); }, ms); };
  }

  function runLookup(input, listEl, opts) {
    var q = input.value.trim();
    if (!q) { listEl.innerHTML = ''; return; }
    var url = '/api/find?q=' + encodeURIComponent(q) + '&limit=8';
    if (opts && opts.kind) url += '&kind=' + encodeURIComponent(opts.kind);
    /* A short word can take longer to answer than the name typed after it:
       an answer for words no longer in the box is let go. */
    fetch(url).then(function (r) { return r.json(); }).then(function (j) {
      if (input.value.trim() !== q) return;
      var rows = (j.results || []).map(function (hit) {
        /* A full-text hit is a snippet, not a record - it has no page to
           navigate to and no id worth inserting; render it as a plain note
           (wireframe: text hits are non-clickable snippets). */
        if (hit.type === 'text') {
          /* `unchecked` (present only when true) means these words were read
             by a machine and nobody has compared them to the
             record (TOOLING §4a D15). The CLI writes "[unchecked AI transcript]"
             on the result line; here the same fact is a chip beside the kind
             chip, which is this UI's own idiom for a status word. */
          var flag = hit.unchecked
            ? ' <span class="wb-unchecked" title="A computer wrote these words; no one has checked them yet.">' +
              'unchecked AI transcript</span>'
            : '';
          return '<li><span class="note"><span class="wb-kind">text</span>' + flag + ' ' +
            esc(hit.label || '') + (hit.detail ? ' <span class="note">' + esc(hit.detail) + '</span>' : '') +
            '</span></li>';
        }
        var wikilink = '[[' + hit.id + '|' + (hit.label || hit.id) + ']]';
        return '<li><button type="button" class="wb-hit"' +
          ' data-wb-ref="' + esc(wikilink) + '"' +
          ' data-wb-ref-plain="' + esc(hit.label || '') + '"' +
          ' data-wb-ref-id="' + esc(hit.id) + '">' +
          '<span class="wb-kind">' + esc(hit.type) + '</span> ' +
          esc(hit.label || hit.id) + ' <span class="wb-mono">' + esc(hit.id) + '</span>' +
          /* The disambiguating detail line ('b. 1840~ New York', 'stub',
             a place hierarchy) - fha find computes it for exactly this,
             so two same-named people are tellable apart (wireframe). */
          (hit.detail ? ' <span class="note">' + esc(hit.detail) + '</span>' : '') +
          '</button></li>';
      }).join('');
      /* Person lookups end with a real '+ create' row (wireframe: typeahead-
         with-create) - it opens the mint modal with the query as the name.
         The old no-match copy referenced a control that didn't exist.
         EXCEPT under data-wb-nocreate (the add-family lookup): opening the
         standalone mint modal would close the relation modal and create a
         stub with no tie recorded - there, creation IS the modal's own
         typed-name path, so the fallback note points back at it (P2 codex
         finding, round 3, PR #31). */
      var createRow = '';
      if (opts && opts.kind === 'person' && q && !opts.nocreate) {
        createRow = '<li><button type="button" class="wb-hit" data-wb-open="tpl-mint" ' +
          'data-wb-name="' + esc(q) + '">+ create "' + esc(q) + '" - mint a stub</button></li>';
      }
      var emptyNote = (opts && opts.nocreate)
        ? '<li><span class="note">no match - leave the name typed above and Apply will create them and record the tie</span></li>'
        : '<li><span class="note">no matches - type more, or check the spelling</span></li>';
      listEl.innerHTML = (rows + createRow) || emptyNote;
      /* The search BAR (no kind) gets the wireframe's CLI-parity footer:
         the search is exactly `fha find --text "<q>"`, said so and copyable. */
      if ((!opts || !opts.kind) && listEl.closest('.wb-search-results')) {
        /* And it gets what that command would also have said: how many of this
           archive's sources hold no text any search can read (TOOLING §4a
           D14). It sits under the results and above the CLI echo, which on a
           search that found NOTHING puts it directly under the "no matches"
           line - the moment the #46 mistake gets made, where a null result is
           read as "this name is in no source". Rendered only for the
           whole-archive search bar: a person/place picker is asking "which
           record do you mean", not "what does the archive say". */
        if (j.coverage) {
          listEl.innerHTML += '<li class="wb-coverage"><span class="note">' +
            esc(j.coverage) + '</span></li>';
        }
        listEl.innerHTML += '<li class="wb-search-echo"><code>fha find --text "' + esc(q) + '"</code>' +
          '<button type="button" class="btn btn-sm" data-wb-copy>copy</button></li>';
      }
    }).catch(function () {
      if (input.value.trim() === q) listEl.innerHTML = '<li><span class="note">lookup failed</span></li>';
    });
  }
  var debouncedLookup = debounce(runLookup, 150);

  /* --- resolve raw IDs to names under ID-mode fields ----------------------- */
  /* A field that holds bare IDs (a claim's People list, a spouse pick, a
     photo S-id) is unreviewable as "P-6f7g8h9jka" - the human should see WHO
     that is. This renders a "Name (P-id) · Name (P-id)" line under any
     [data-wb-refmode="id"] input, resolving each ID through /api/find's
     bare-ID path (one small GET per unseen ID, cached for the page's life).
     Non-ID tokens (a typed name) are simply skipped, and the line hides when
     nothing resolves - purely advisory, never blocks submission. */
  var idNameCache = {};   /* lowercased id -> label; null while in flight */
  /* e- too: an event code typed in a field shows the event's title. */
  var ID_TOKEN_RE = /^[pslche]-[0-9a-z]{4,}$/i;

  function renderIdNames(input) {
    if (!input || !document.body.contains(input)) return;
    var field = input.closest('.wb-field');
    if (!field) return;
    /* On a claim the names stand beside their parts instead. */
    var box = field.querySelector('[data-wb-parts]');
    var out = box ? null : field.querySelector('[data-wb-idnames]');
    var ids = input.value.split(',').map(function (t) { return t.trim(); })
      .filter(function (t) { return ID_TOKEN_RE.test(t); });
    if (!ids.length) {
      if (out) { out.hidden = true; out.textContent = ''; }
      if (box) renderParts(box);
      return;
    }
    if (box) renderParts(box);
    if (!box && !out) {
      out = document.createElement('p');
      out.className = 'wb-id-names';
      out.setAttribute('data-wb-idnames', '');
      input.insertAdjacentElement('afterend', out);
    }
    if (out) {
      out.hidden = false;
      out.textContent = ids.map(function (id) {
        var label = idNameCache[id.toLowerCase()];
        return label ? (label + ' (' + id + ')') : (id + ' …');
      }).join('  ·  ');
    }
    ids.forEach(function (id) {
      var key = id.toLowerCase();
      if (idNameCache[key] !== undefined) return;   /* cached or in flight */
      idNameCache[key] = null;
      fetch('/api/find?q=' + encodeURIComponent(id) + '&limit=1')
        .then(function (r) { return r.json(); })
        .then(function (j) {
          var hit = (j.results || [])[0];
          idNameCache[key] = (hit && hit.label) ? hit.label : '(no record with this ID)';
          renderIdNames(input);
        })
        .catch(function () { delete idNameCache[key]; });
    });
  }
  var debouncedIdNames = debounce(renderIdNames, 200);

  /* --- global click handling ---------------------------------------------- */
  document.addEventListener('click', function (e) {
    var t;
    if ((t = e.target.closest('[data-wb-view]'))) { setReviewView(t.getAttribute('data-wb-view')); return; }
    if ((t = e.target.closest('[data-wb-reindex]'))) {
      e.preventDefault();
      apiRun('index.rebuild', {}, false).then(function (result) {
        var ok = result.ok !== false && result._http === 200;
        if (ok) {
          location.reload();
        } else {
          alert((result.messages && result.messages[0] && result.messages[0].text) || 'Could not rebuild the index.');
        }
      }).catch(function (e2) {
        alert((e2 && e2.wbServerText && e2.message) || 'Could not reach fha serve - is it still running?');
      });
      return;
    }
    if ((t = e.target.closest('[data-wb-open]'))) { e.preventDefault(); openModal(t); return; }
    if ((t = e.target.closest('[data-wb-preview]'))) {
      var m1 = t.closest('.wb-modal'); substitute(m1); runPreview(m1); return;
    }
    if (e.target.closest('[data-wb-apply-run]')) { runApply(e.target.closest('.wb-modal')); return; }
    if (e.target.closest('[data-wb-force-run]')) {
      /* Re-preview the exact args the refused preview sent, now with force:
         the human said "this is someone else", so the name check is skipped
         and Apply then carries force (and the newly minted id) too. */
      var mf = e.target.closest('.wb-modal');
      if (mf && mf._run) {
        mf._run.args.force = true;
        runVerb(mf, true, mf._run);
      }
      return;
    }
    if ((t = e.target.closest('[data-wb-more-parts]'))) {
      addPartList(t.closest('.wb-part-row'), listsFor(t.closest('[data-wb-parts]')), '').focus();
      return;
    }
    if (e.target.closest('[data-wb-back]')) { showStep(e.target.closest('.wb-modal'), 0); return; }

    /* inline reference lookup: toggle the panel that lives in the same .wb-field */
    if ((t = e.target.closest('[data-wb-lookuptoggle]'))) {
      e.preventDefault();
      var lfield = t.closest('.wb-field');
      var panel = lfield && lfield.querySelector('.wb-lookup');
      if (panel) { panel.hidden = !panel.hidden;
        if (!panel.hidden) { var qi = panel.querySelector('.wb-lookup-q'); if (qi) qi.focus(); } }
      return;
    }
    /* pick a result: insert the ref (wikilink for prose, plain/id for structured) */
    if ((t = e.target.closest('[data-wb-ref]'))) {
      e.preventDefault();
      var rfield = t.closest('.wb-field') || t.closest('.wb-search');
      var ctrl = rfield && rfield.querySelector('textarea, input.wb-target');
      if (ctrl) {
        var mode = ctrl.getAttribute('data-wb-refmode');   /* 'id' | 'plain' | (wikilink) */
        /* wb-plain without an explicit refmode means plain too (wireframe
           rule): a visible place/name field shows the human-readable label,
           never a raw [[L-...|...]] wikilink - the paired hidden idfield
           carries the resolved id. */
        if (!mode && ctrl.classList.contains('wb-plain')) mode = 'plain';
        var ins = mode === 'id' ? t.getAttribute('data-wb-ref-id')
                : mode === 'plain' ? (t.getAttribute('data-wb-ref-plain') || t.getAttribute('data-wb-ref'))
                : t.getAttribute('data-wb-ref');
        if (ctrl.tagName === 'TEXTAREA') insertAtCursor(ctrl, ins);
        else if (ctrl.classList.contains('wb-multi') && ctrl.value.trim())
          ctrl.value = ctrl.value.replace(/\s*,?\s*$/, '') + ',' + ins;
        else ctrl.value = ins;
        /* keep a parallel id field in sync when the visible field shows a name */
        var idTarget = rfield.querySelector('input[data-wb-idfield]');
        if (idTarget) idTarget.value = t.getAttribute('data-wb-ref-id');
        /* a pick sets .value programmatically (no native input event), so
           refresh the names-under-the-field line here */
        if (ctrl.getAttribute && ctrl.getAttribute('data-wb-refmode') === 'id') renderIdNames(ctrl);
      }
      /* a search-bar hit is a navigation, not an insert */
      if (t.closest('.wb-search-results') && t.getAttribute('data-wb-ref-id')) {
        location.href = hitUrl(t.getAttribute('data-wb-ref-id'));
        return;
      }
      var rpanel = t.closest('.wb-lookup'); if (rpanel) rpanel.hidden = true;
      return;
    }
    if (e.target.closest('[data-wb-close]')) { closeModal(); return; }
    if (overlay && e.target === overlay) { closeModal(); return; }
    if ((t = e.target.closest('[data-wb-copy]'))) {
      var code = t.parentElement.querySelector('code');
      if (code && navigator.clipboard) navigator.clipboard.writeText(code.textContent);
      t.textContent = 'copied';
      setTimeout(function () { t.textContent = 'copy'; }, 1200);
      return;
    }
  });

  function hitUrl(id) {
    var pfx = (id || '').charAt(0).toLowerCase();
    var dir = pfx === 'p' ? 'persons' : pfx === 's' ? 'sources' : pfx === 'l' ? 'places' : null;
    if (!dir) return '/index.html';
    return '/' + dir + '/' + id.toLowerCase() + '.html';
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { closeModal(); return; }
    /* A non-native opener carrying role=button (the pedigree's empty ancestor
       slots) must honor its own ARIA promise: Enter/Space activates it. */
    if (e.key === 'Enter' || e.key === ' ') {
      var t = e.target.closest && e.target.closest('[data-wb-open][role="button"]');
      if (t) { e.preventDefault(); openModal(t); }
    }
  });

  document.addEventListener('change', function (e) {
    var m = e.target.closest && e.target.closest('.wb-modal');
    if (m) updateShowIf(m);
    var parts = m && m.querySelector('[data-wb-parts]');
    if (parts && (e.target.name === 'claim_type' || e.target.name === 'subtype')) renderParts(parts);
    if (parts && parts.contains(e.target)) {
      parts._touched = true;
      if (e.target.hasAttribute('data-wb-part')) {
        var word = e.target.nextSibling;
        word.hidden = e.target.value !== OTHER_PART;
        if (!word.hidden) word.focus();
      }
    }
    if (m && m._run && !m._busy && e.target.hasAttribute('data-wb-confirm-death')) {
      m._run.args.confirm_deceased = e.target.checked;
      runVerb(m, true, m._run);
    }
  });

  /* lookup typing (delegated so it works inside cloned modals) */
  document.addEventListener('input', function (e) {
    var q = e.target.closest('.wb-lookup-q');
    if (q) {
      var panel = q.closest('.wb-lookup');
      var list = panel && panel.querySelector('.wb-lookup-results');
      if (list) debouncedLookup(q, list, { kind: q.getAttribute('data-wb-kind'),
                                           nocreate: q.hasAttribute('data-wb-nocreate') });
      return;
    }
    /* A genuine user edit to a lookup-backed field invalidates whatever id a
       PRIOR pick resolved to - clear the paired hidden idfield so collect()
       doesn't override the human's just-typed text with a stale selection.
       Only fires on real typing/paste: setting `.value =` from the pick
       handler itself does not dispatch a native `input` event, so this
       never fights the pick that just happened. */
    if (e.target.classList && e.target.classList.contains('wb-target')) {
      var wbField = e.target.closest('.wb-field');
      var idEl = wbField && wbField.querySelector('input[data-wb-idfield]');
      if (idEl && idEl.value) idEl.value = '';
    }
    if (e.target.matches && e.target.matches('textarea[name="text"]')) updateBracketWarning(e.target);
    if (e.target.matches && e.target.matches('input[data-wb-refmode="id"]')) debouncedIdNames(e.target);
    /* typing a new landing name updates the '-> inbox/...' preview live */
    if (e.target.matches && e.target.matches('input[name="filename"]')) {
      var fm = e.target.closest('.wb-modal'); if (fm) substitute(fm);
    }
    var sb = e.target.closest('.wb-search input[name="wbq"]');
    if (sb) {
      var form = sb.closest('.wb-search');
      var res = form.querySelector('.wb-search-results');
      var ul = res && res.querySelector('.wb-lookup-results');
      if (ul) { res.hidden = false; debouncedLookup(sb, ul, {}); }
    }
  });

  /* the search box submits to /api/find; block the default GET navigation */
  document.addEventListener('submit', function (e) {
    var form = e.target.closest('form.wb-search');
    if (form) {
      e.preventDefault();
      var sb = form.querySelector('input[name="wbq"]');
      var res = form.querySelector('.wb-search-results');
      var ul = res && res.querySelector('.wb-lookup-results');
      if (sb && ul) { res.hidden = false; runLookup(sb, ul, {}); }
    }
  });

  /* default review view */
  if (document.querySelector('.wb-toggle [data-wb-view]')) setReviewView('source');

  /* --- inbox drop zone: upload real bytes via POST /api/upload ------------- */
  var drop = document.getElementById('wb-drop');
  if (drop) {
    var fileInput = document.getElementById('wb-file');
    var pending = null;
    var openUpload = function (file) {
      pending = file;
      var m = openModal(drop, drop.getAttribute('data-wb-drop-open'));
      if (m) {
        var fi = m.querySelector('[name="filename"]'); if (fi) fi.value = file ? file.name : '';
        substitute(m);   /* refresh the '-> inbox/...' destination preview */
      }
    };
    drop.addEventListener('click', function () { if (fileInput) fileInput.click(); });
    if (fileInput) fileInput.addEventListener('change', function () {
      if (fileInput.files.length) openUpload(fileInput.files[0]);
      fileInput.value = '';
    });
    ['dragover', 'dragenter'].forEach(function (ev) {
      drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add('wb-over'); });
    });
    ['dragleave', 'drop'].forEach(function (ev) {
      drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove('wb-over'); });
    });
    drop.addEventListener('drop', function (e) {
      var f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) openUpload(f);
    });

    /* the upload modal's Apply button does a multipart POST, not /api/run */
    document.addEventListener('click', function (e) {
      var b = e.target.closest('[data-wb-upload-apply]');
      if (!b) return;
      var modal = b.closest('.wb-modal');
      if (!pending) { showError(modal, 'No file chosen. Close and drop a file again.'); return; }
      var fd = new FormData();
      fd.append('file', pending, pending.name);
      /* The File field is editable (wireframe): the name left in it is the
         name that lands in inbox/ - server-side sanitized like any other. */
      var fname = modal.querySelector('[name="filename"]');
      if (fname && fname.value.trim() && fname.value.trim() !== pending.name) {
        fd.append('filename', fname.value.trim());
      }
      var what = modal.querySelector('[name="what"]'); if (what && what.value.trim()) fd.append('what', what.value);
      var who = modal.querySelector('[name="who"]'); if (who && who.value.trim()) fd.append('who', who.value);
      setBusy(modal, true);
      fetchJsonOrRefusal('/api/upload', { method: 'POST', headers: { 'X-FHA-CSRF': csrfToken() }, body: fd })
        .then(function (result) {
          setBusy(modal, false);
          var host = ensurePreviewStep(modal);
          var ok = result.ok !== false && result._http === 200;
          host.innerHTML = '<p class="wb-kicker">' + (ok ? 'In the inbox' : 'Not added') + '</p>' +
            '<h3>' + (ok ? 'Added' : 'Upload refused') + '</h3>' +
            '<pre class="wb-diff">' + renderMessages(result) + '</pre>' + cliBlock('To undo:', result.undo) +
            (ok ? DONE : notDone(modal, 'data-wb-upload-apply'));
          showStep(modal, host);
          if (ok) loadAgain(result);
        }).catch(function (e) {
          setBusy(modal, false);
          showError(modal, (e && e.wbServerText && e.message) || 'Upload failed - is fha serve still running?',
                    'data-wb-upload-apply');
        });
    });
  }

  /* "browse for the file..." - fha serve opens the OS's own file-picker
     window (a browser page cannot read a local file's full path) and the
     chosen path lands in the named field. Nothing is moved or registered by
     the pick itself; Preview/Apply still gate the actual write. */
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-wb-pickfile]');
    if (!b) return;
    e.preventDefault();
    var modal = b.closest('.wb-modal');
    var target = modal && modal.querySelector('[name="' + b.getAttribute('data-wb-pickfile') + '"]');
    if (!target) return;
    var orig = b.textContent;
    b.disabled = true;
    b.textContent = 'a picker window is open - it may be behind this one…';
    fetchJsonOrRefusal('/api/pickfile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-FHA-CSRF': csrfToken() },
      body: '{}'
    }).then(function (j) {
      b.disabled = false;
      b.textContent = orig;
      if (j.ok === false) {
        alert((j.messages && j.messages[0] && j.messages[0].text) || 'Could not open a file picker - type the path instead.');
        return;
      }
      var path = j.data && j.data.path;
      if (path) target.value = path;   /* cancel leaves the field as it was */
    }).catch(function (err) {
      b.disabled = false;
      b.textContent = orig;
      alert((err && err.wbServerText && err.message) || 'Could not reach fha serve - is it still running?');
    });
  });

  /* "Look for her on other websites": the link opens the other site's own
     search in a new tab (the browser does that; nothing is prevented). When he
     comes back, a short line asks how it went, so a search that found nothing
     is filed in the research log and is not repeated next session.
     "Nothing found" opens the usual preview/confirm for `confirm.search`.
     "Found something" only points him to the capture add-on, which files the
     record; the record itself is the finding, so nothing is logged here. */
  document.addEventListener('click', function (e) {
    var link = e.target.closest('a[data-wb-search]');
    if (!link) return;
    var li = link.closest('li') || link.parentNode;
    var old = li.querySelector('.wb-search-back');
    if (old) old.remove();
    var box = document.createElement('span');
    box.className = 'wb-search-back';
    var ask = document.createElement('span');
    ask.textContent = 'Back from ' + link.textContent + '? ';
    box.appendChild(ask);
    function button(label, attrs) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-sm';
      b.textContent = label;
      Object.keys(attrs || {}).forEach(function (k) { b.setAttribute(k, attrs[k]); });
      box.appendChild(b);
      box.appendChild(document.createTextNode(' '));
      return b;
    }
    button('Nothing found', {
      'data-wb-open': 'tpl-confirm', 'data-wb-verb': 'confirm.search', 'data-wb-direct': '',
      'data-wb-args': link.getAttribute('data-wb-search-args') || '{}'
    });
    var found = button('Found something');
    var done = button('Not finished');
    found.addEventListener('click', function () {
      ask.textContent = 'Save the record with the capture add-on, then process it from the inbox. ';
      Array.prototype.slice.call(box.querySelectorAll('button')).forEach(function (b) {
        if (b !== done) b.remove();
      });
    });
    done.addEventListener('click', function () { box.remove(); });
    li.appendChild(box);
  });

  /* open a file in the OS editor via POST /api/open (buttons with data-wb-open-file) */
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-wb-open-file]');
    if (!b) return;
    e.preventDefault();
    var path = b.getAttribute('data-wb-open-file');
    fetchJsonOrRefusal('/api/open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-FHA-CSRF': csrfToken() },
      body: JSON.stringify({ path: path })
    }).then(function (j) {
      if (j.ok === false) alert((j.messages && j.messages[0] && j.messages[0].text) || 'Could not open the file.');
    }).catch(function (e) {
      alert((e && e.wbServerText && e.message) || 'Could not reach fha serve.');
    });
  });
})();
