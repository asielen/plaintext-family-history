// login-values.js - takes a sign-in out of the addresses a capture saves.
//
// Some sites put a value tied to the reader's login in the addresses of their
// pictures (`…/0_0.jpg?ctx=…&session=…`), or sign an address so that whoever
// holds it can open it. A saved page would keep that value in the archive for
// good. This is the one list of what is taken out, for every site.
//
// The browser-side content.js cannot import this file: it carries a copy of the
// block between the FHA-SYNC marks, and tests/test-sync.js fails if the two
// drift. The panel loads this file itself (window.FHA.loginValues).
//
// What is NOT taken out, because a citation may need it: `key`, `sid`, `policy`
// and `page_token` (record keys, source ids, pages of a list), a `session` or
// `token` that is only a short number or years (`session=1881-1882`, a court's
// or parliament's session), and a `signature` that does not look computed (in
// many archives a signature is a shelf mark).

'use strict';

// FHA-SYNC-BEGIN login-values
// Names that are always a login, or the secret half of a signed address.
const LOGIN_PARAM_RE = new RegExp('^(?:' + [
  // The site's own login or session.
  'session_?(?:id|token)', 'fssessionid', 'jsessionid', 'phpsessid', 'sessid', 'cftoken', 'access[_-]?token', 'id_?token', 'refresh_?token', 'auth_?token', 'security_?token',
  // Signed addresses: Amazon's two forms, and Google's.
  'x-(?:amz|goog)-(?:credential|security-token|signature)', 'awsaccesskeyid',
].join('|') + ')$', 'i');
// Names that are a login unless the value is an ordinary short setting.
const LOGIN_PARAM_MAYBE_RE = /^(?:session|token|auth)$/i;
const LOGIN_ORDINARY_VALUE_RE = /^(?:[\d-]{0,9}|true|false|yes|no)$/i;
const SIGNATURE_PARAM_RE = /^(?:sig|signature)$/i;
// A signed pass (a JSON web token), wherever it is written. Its first part is
// short; the limit keeps a page holding a big block of base64 quick to clean.
const SIGNED_PASS_RE = /eyJ[\w-]{1,2000}\.eyJ[\w-]+\.[\w-]+/g;

// A signature a computer worked out, not a shelf mark. It is long, and all
// hex, or ends in `=`, or a jumble: capitals, small letters and digits change
// places every letter or two. A shelf mark is whole words and numbers (`HO_107_1234_folio_12`).
function isComputedSignature(value) {
  const v = value.replace(/%(?:25)*(?:2B|2F|3D)|\\{1,7}(?:u002[bf]|u003d|\/)/gi, (m) => (/3d$/i.test(m) ? '=' : '/'));
  if (!/^[\w+/=~-]{20,}$/.test(v)) return false;
  if (/^[\da-f]+$/i.test(v)) return /[a-f]/i.test(v);
  if (/=$/.test(v)) return true;
  const changes = v.match(/[a-z](?=[A-Z\d])|[A-Z](?=[a-z\d])|\d(?=[A-Za-z])/g) || [];
  return changes.length * 3 >= v.replace(/[^A-Za-z\d]/g, '').length;
}

function isLoginParam(name, value) {
  if (LOGIN_PARAM_RE.test(name)) return true;
  if (LOGIN_PARAM_MAYBE_RE.test(name)) return !LOGIN_ORDINARY_VALUE_RE.test(value);
  if (SIGNATURE_PARAM_RE.test(name)) return isComputedSignature(value);
  // A signed pass (a JSON web token), whatever its name.
  return /^eyJ[\w-]+\.[\w-]+\.[\w-]+/.test(value);
}

/**
 * `text` with no login value in any address in it.
 *
 * `text` is an address, or any text holding some: HTML (attributes, srcset,
 * styles), JSON, Markdown, plain notes. An address may be plain, written with
 * `&amp;`, escaped for JSON, or percent-encoded inside another, and any of these
 * twice over (`&amp;amp;` in a page inside a page). Only the login's own `name=value` goes; everything else stays as written. The same value
 * anywhere else in the text goes too, as does `known`, the page's own login.
 */
function stripLoginValues(text, known) {
  let s = String(text == null ? '' : text);
  // Taken out wherever it is only when long and with a digit in it, so no
  // ordinary word is ever cut from a page.
  const found = new Set();
  const note = (v) => {
    if (v && v.length >= 16 && /\d/.test(v)) found.add(v);
  };
  if (known) {
    note(known);
    note(encodeURIComponent(known));
  }
  const GONE = '\u0001';
  const drop = (keepsStart) => (whole, sep, name, value) => {
    if (!isLoginParam(name, value)) return whole;
    // A signature is never looked for outside its address: it may be a shelf mark.
    if (!SIGNATURE_PARAM_RE.test(name)) note(value);
    return keepsStart.test(sep) ? sep + GONE : '';
  };
  // An `&` or `=` as written, escaped any number of times.
  const and = '(?:&|\\\\{1,7}u0026)(?:amp;|#38;|#x26;)*';
  const eq = '(?:=|\\\\{1,7}u003d|&(?:amp;)*#(?:61|x3d);)';
  s = s.replace(new RegExp('([?#]|' + and + ')([A-Za-z][\\w.-]*)' + eq + '((?:\\\\{1,7}/|\\\\{1,7}u002[bf]|\\\\{1,7}u003d|[^&?"\'`\\s<>()#\\\\,;])*)', 'gi'),
    drop(/^[?#]$/));
  s = s.replace(new RegExp('[?#]' + GONE + '(?:(?:' + and + ')|)', 'gi'), (m) => (m.length > 2 ? m[0] : ''));
  // An address inside another address, up to three deep: `%26`, `%2526`, `%252526`.
  // Its `=` may be left plain.
  for (const p of ['%', '%25', '%2525']) {
    s = s.replace(new RegExp('(' + p + '(?:3F|23|26))([A-Za-z][\\w.-]*)(?:' + p + '3D|=)((?:' + p + '(?:25|2B|2F)|[^%&?"\'`\\s<>()#\\\\,;])*)', 'gi'),
      drop(/(?:3F|23)$/i));
    s = s.replace(new RegExp('(' + p + '(?:3F|23))' + GONE + '(' + p + '26)?', 'gi'), (m, start, next) => (next ? start : ''));
  }
  s = s.replace(/;jsessionid=[\w.!-]+/gi, '');
  s = s.replace(SIGNED_PASS_RE, '');
  for (const v of found) s = s.split(v).join('');
  return s;
}
// FHA-SYNC-END login-values

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { stripLoginValues };
} else if (typeof window !== 'undefined') {
  window.FHA = window.FHA || {};
  window.FHA.loginValues = { stripLoginValues };
}
