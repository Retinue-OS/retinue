// Where an address of `/` goes, decided before anything on the home runs.
//
// `/` is the first visible tab of the navigation row (scripts/nav_layout.py,
// components/nav.js); the home itself, the Zen tab, is always `/zen`. While
// Zen is first, `/` is the home and nothing moves. Otherwise a bare `/` —
// the installed app's start_url, the Android shell's Home press, a back link
// — goes to the first tab. A link to one thread or to the composer (only a
// #conversation-… or #new hash) goes to the thread's own page,
// /conversations.html, which closes back to where the user came from or to
// the first tab — never to a Zen the user hid or moved. Any other deep link
// (?item=, ?digest=, ?wake=1) is the attention list's: to `/zen`, intact.
// The referrer `/` had is kept for the next page (sessionStorage
// `retinue-root-hop`; nav.js openedFromApp reads it).
//
// A classic script loaded first in index.html's <head>, not a module: it
// runs before the home's modules start, and it marks the page as being left
// (window.RETINUE_LEAVING), so they do not act on a deep link — open a
// thread, start the microphone for a wake — on a page about to be replaced,
// and again on /zen. A file rather than inline, for the
// Content-Security-Policy (docs/dashboard.md). The gateway writes the first
// tab's address into FIRST as it serves the file; null (as baked) is Zen.
(function () {
  var FIRST = /*__NAV_FIRST__*/null;
  if (!FIRST) return;
  var path = location.pathname;
  if (path !== '/' && path !== '/index.html') return;
  var search = location.search || '';
  var hash = location.hash || '';
  var thread = !search && /^#(conversation-[0-9a-f]{32}|new(\?.*)?)$/.test(hash);
  var to = thread ? '/conversations.html' + hash : (search || hash) ? '/zen' + search + hash : FIRST;
  window.RETINUE_LEAVING = true;
  // The next page's referrer will be this `/`, which is no page of the app
  // the user saw: keep the one it had, so a thread there can still tell a
  // link from outside (go home) from one inside the app (go back).
  try {
    sessionStorage.setItem('retinue-root-hop', JSON.stringify({
      to: to.split(/[?#]/)[0], ref: document.referrer || '', at: Date.now() }));
  } catch (_e) { /* no storage: the page treats a referrer of / as cold */ }
  location.replace(to);
})();
