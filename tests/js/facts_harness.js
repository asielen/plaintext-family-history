/*
 * facts_harness.js - runs the open/close rules of a person page's fact
 * pop-up (vendor/fha-facts.js `reduce`) outside a browser, for
 * tests/test_site_fact_notes.py. Each case is a list of events; the
 * harness prints one JSON object: case name -> the state after each event.
 *
 *   node tests/js/facts_harness.js
 */
'use strict';
const path = require('path');
const facts = require(path.join(__dirname, '..', '..', 'tools', 'templates', 'vendor', 'fha-facts.js'));

const cases = {
  mouse_crosses_the_gap: [
    {type: 'enter', id: 'note-birth', pointer: 'mouse'},
    {type: 'leave', pointer: 'mouse'},
    {type: 'enter', id: 'note-birth', pointer: 'mouse'},
    {type: 'timer'},
  ],
  mouse_leaves: [
    {type: 'enter', id: 'note-birth', pointer: 'mouse'},
    {type: 'leave', pointer: 'mouse'},
    {type: 'timer'},
  ],
  tap_opens_then_outside_closes: [
    {type: 'enter', id: 'note-birth', pointer: 'touch'},
    {type: 'activate', id: 'note-birth'},
    {type: 'leave', pointer: 'touch'},
    {type: 'timer'},
    {type: 'outside'},
  ],
  escape_returns_focus: [
    {type: 'activate', id: 'note-death'},
    {type: 'escape'},
  ],
  focus_leaves: [
    {type: 'activate', id: 'note-death'},
    {type: 'blur'},
  ],
};

const out = {};
for (const [name, events] of Object.entries(cases)) {
  let state = {open: null, closing: false};
  out[name] = events.map(ev => {
    state = facts.reduce(state, ev);
    return state;
  });
}
out.delay = facts.CLOSE_DELAY_MS;
process.stdout.write(JSON.stringify(out));
