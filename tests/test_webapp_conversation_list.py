#!/usr/bin/env python3
"""Behavioural tests for the conversation list (webapp/components/conversations.js).

The card polls `/conversations` every four seconds while the user is inside a
thread, so an archive always races an answer that is already on the wire. This
test drives the element under Node with a scripted DOM and a scripted fetch —
the test decides when each request is answered — and pins what the user sees:
an archived thread leaves the list at once and stays gone, even when the poll
that predates the archive answers afterwards. Before the epoch guard that
answer put the row back, and opening it showed an Unarchive button. The same
guard covers every other change made from this side — a scope switch, a
thread created from the composer, a message sent — so those are pinned too.

A second stage runs where Playwright and its Chromium are installed (the
runtime image, a dev machine; not CI): the real component in Chromium on a
wide viewport, with more threads than fit the list's scroller. The tiles keep
their natural height and the list scrolls — auto grid rows used to squeeze
them into the visible height as thin bars, because a swipe wrapper clips and
so has no minimum height. Without Playwright the stage is skipped and says so.

Standalone like the rest of the suite. Needs `node` on PATH (GitHub's runners
have it); without it the test reports a skip and passes, so the Python-only
suite is never blocked by it.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENTS = os.path.join(HERE, "..", "webapp", "components")

HARNESS = r"""
import assert from 'node:assert/strict';

// ── A scripted DOM, small enough to see through ──────────────────────────────
const registry = new Map();
class FakeShadow {
  constructor() { this.innerHTML = ''; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this._l = new Map(); this.shadowRoot = null; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener(t, f) { if (!this._l.has(t)) this._l.set(t, []); this._l.get(t).push(f); }
  removeEventListener() {}
  dispatchEvent(ev) { for (const f of this._l.get(ev.type) || []) f(ev); return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) { this._attrs.delete(n); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
const winListeners = new Map();
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = {
  addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector() { return null; }, hidden: false, visibilityState: 'visible', body: new FakeElement(),
};
globalThis.window = globalThis;
globalThis.location = { hash: '', pathname: '/', href: 'http://dash/' };
globalThis.addEventListener = (t, f) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(f); };
globalThis.removeEventListener = () => {};
const fire = (type) => { for (const f of winListeners.get(type) || []) f({ type }); };
globalThis.history = {
  pushState(_s, _t, url) { location.hash = String(url).startsWith('#') ? String(url) : ''; },
  replaceState(_s, _t, url) { location.hash = String(url).startsWith('#') ? String(url) : ''; },
  // The browser moves the address bar, then tells the page — as the card expects.
  back() { location.hash = ''; fire('popstate'); },
};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
const _ls = new Map();
globalThis.localStorage = { getItem: (k) => (_ls.has(k) ? _ls.get(k) : null), setItem: (k, v) => _ls.set(k, String(v)), removeItem: (k) => _ls.delete(k) };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', mediaDevices: null }, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; this.bubbles = !!i.bubbles; } };

// ── A scripted /conversations ────────────────────────────────────────────────
// Requests queue up unanswered; the test answers them, in whatever order the
// race it is describing would have them answered in.
const wire = [];
globalThis.fetch = (url) => new Promise((resolve) => {
  wire.push({ url, answer: (list, extra = {}) => resolve({ ok: true, json: async () => ({ conversations: list, ...extra }) }) });
});
const pending = (n) => { assert.equal(wire.length, n, `expected ${n} request(s) on the wire, saw ${wire.length}`); };
const settle = () => new Promise((r) => setTimeout(r, 0));

await import('./conversations.js');
const Card = registry.get('retinue-conversations');
assert.ok(Card, 'the element registered itself');

const A = 'a'.repeat(32);
const B = 'b'.repeat(32);
const thread = (id, extra = {}) => ({ id, title: 'T' + id.slice(0, 1), updated: 1, unread: 0, ...extra });
const ids = (card) => card._threads.map((t) => t.id);

// A mounted card with the list already loaded. Renders are counted, not done:
// the shadow DOM is not what this test is about.
async function mount({ full = false, threads = [thread(A), thread(B)] } = {}) {
  location.hash = '';
  wire.length = 0;
  const card = new Card();
  card.render = function () { this._renders = (this._renders || 0) + 1; };
  if (full) card.setAttribute('full', '');
  card.connectedCallback();
  pending(1);
  wire.shift().answer(threads);
  await settle();
  assert.deepEqual(ids(card), threads.map((t) => t.id), 'the first answer lands');
  return card;
}

let passed = 0;
function ok(name, fn) { return Promise.resolve().then(fn).then(() => { passed++; console.log('  ok  ' + name); }); }

// ── The archive race ─────────────────────────────────────────────────────────
await ok('an archive drops the poll that was already on the wire', async () => {
  const card = await mount();
  card._openThread(A);
  assert.equal(card._active, A);

  card.refresh();                       // the four-second poll, issued pre-archive
  pending(1);
  const stale = wire.shift();

  card.dispatchEvent(new CustomEvent('retinue-archived', { detail: { id: A, archived: true } }));
  assert.deepEqual(ids(card), [B], 'the row is gone before any answer comes back');
  assert.equal(card._active, null, 'and the list is what is shown');

  stale.answer([thread(A, { archived: true }), thread(B)]);   // the list as it was
  await settle();
  assert.deepEqual(ids(card), [B], 'the stale answer does not put the archived thread back');

  pending(1);
  wire.shift().answer([thread(B)]);      // the list as it now is
  await settle();
  assert.deepEqual(ids(card), [B]);
  card.disconnectedCallback();
});

await ok('an unarchive takes the thread out of the archived scope', async () => {
  const card = await mount({ full: true });
  card._setScope('archived');
  pending(1);
  wire.shift().answer([thread(A, { archived: true })]);
  await settle();
  card._openThread(A);

  card.refresh();
  const stale = wire.shift();
  card.dispatchEvent(new CustomEvent('retinue-archived', { detail: { id: A, archived: false } }));
  assert.deepEqual(ids(card), [], 'restored: out of the archived list at once');
  stale.answer([thread(A, { archived: true })]);
  await settle();
  assert.deepEqual(ids(card), [], 'and the answer from before the restore is dropped');
  card.disconnectedCallback();
});

await ok('a scope switch drops the answer meant for the scope left behind', async () => {
  const card = await mount({ full: true });
  card.refresh();
  const stale = wire.shift();
  card._setScope('archived');
  assert.deepEqual(ids(card), [], 'the old scope is cleared on the spot');
  stale.answer([thread(A), thread(B)]);  // active threads, answering into the archived view
  await settle();
  assert.deepEqual(ids(card), [], 'the other scope\'s threads never show');
  pending(1);
  assert.ok(wire[0].url.includes('archived=1'), 'the new scope is what is being fetched');
  wire.shift().answer([thread(A, { archived: true })]);
  await settle();
  assert.deepEqual(ids(card), [A]);
  card.disconnectedCallback();
});

await ok('a thread created from the composer is not hidden by the poll before it', async () => {
  const card = await mount({ threads: [thread(B)] });
  card._openComposer();
  card.refresh();
  const stale = wire.shift();
  card.dispatchEvent(new CustomEvent('retinue-created', { detail: { id: A } }));
  assert.equal(card._active, A, 'the element went on as the new thread');
  pending(1);
  const fresh = wire.shift();
  stale.answer([thread(B)]);                 // from before the thread existed
  fresh.answer([thread(A), thread(B)]);      // asked for after it did
  await settle();
  assert.deepEqual(ids(card), [A, B], 'the answer from before the create is dropped');
  card.disconnectedCallback();
});

await ok('a send drops the poll from before it', async () => {
  const card = await mount({ threads: [thread(A, { preview: 'old' })] });
  card._openThread(A);
  card.refresh();
  const stale = wire.shift();
  card.dispatchEvent(new CustomEvent('retinue-sent', { detail: { id: A } }));
  pending(1);
  const fresh = wire.shift();
  fresh.answer([thread(A, { preview: 'new' })]);
  await settle();
  stale.answer([thread(A, { preview: 'old' })]);
  await settle();
  assert.equal(card._threads[0].preview, 'new', 'the list keeps the answer from after the send');
  card.disconnectedCallback();
});

// ── And the ordinary case still works ────────────────────────────────────────
await ok('an uncontested refresh lands as before', async () => {
  const card = await mount();
  card.refresh();
  wire.shift().answer([thread(B), thread(A)]);
  await settle();
  assert.deepEqual(ids(card), [B, A], 'order and content follow the gateway');
  card.refresh();
  wire.shift().answer('not a list');
  await settle();
  assert.deepEqual(ids(card), [], 'a malformed answer empties rather than throws');
  card.disconnectedCallback();
});

await ok('an archive event without an id changes no rows but still shows the list', async () => {
  const card = await mount();
  card._openThread(A);
  card.dispatchEvent(new CustomEvent('retinue-archived', { detail: {} }));
  assert.deepEqual(ids(card), [A, B]);
  assert.equal(card._active, null);
  card.disconnectedCallback();
});

// ── The Archived tab, a page at a time ───────────────────────────────────────
// It grows with every archived thread, so it asks for a page, ends in "Load
// more" while the gateway says there is more, and polls at a slower pace.
await ok('the archived tab asks for a page and offers more while there is more', async () => {
  const card = await mount({ full: true });
  card._setScope('archived');
  pending(1);
  const first = wire.shift();
  assert.ok(first.url.includes('archived=1') && first.url.includes('limit=50'), first.url);
  first.answer([thread(A, { archived: true })], { has_more: true });
  await settle();
  assert.ok(card._moreHtml().includes('data-more'), 'the button is there while there is more');
  card._loadMore();
  pending(1);
  const next = wire.shift();
  assert.ok(next.url.includes('limit=100'), 'Load more widens the window by a page: ' + next.url);
  next.answer([thread(A, { archived: true }), thread(B, { archived: true })], { has_more: false });
  await settle();
  assert.deepEqual(ids(card), [A, B]);
  assert.equal(card._moreHtml(), '', 'no button at the end');

  card._setScope('active');
  pending(1);
  const act = wire.shift();
  assert.ok(!act.url.includes('limit'), 'the active list is not paged: ' + act.url);
  act.answer([thread(A)], { has_more: true });
  await settle();
  assert.equal(card._moreHtml(), '', 'and never offers more');
  card._setScope('archived');
  pending(1);
  assert.ok(wire[0].url.includes('limit=50'), 'a new visit starts at one page again');
  wire.shift().answer([]);
  await settle();
  card.disconnectedCallback();
});

await ok('the archived tab polls at its own pace, a change still at once', async () => {
  const card = await mount({ full: true });
  card._poll();
  pending(1);                              // the active list: every tick
  wire.shift().answer([thread(A), thread(B)]);
  await settle();
  card._setScope('archived');
  pending(1);
  wire.shift().answer([thread(A, { archived: true })], { has_more: false });
  await settle();
  card._poll();
  pending(0);                              // archived: not on the next tick
  card._lastFetch -= 31000;
  card._poll();
  pending(1);                              // but once its own interval passed
  wire.shift().answer([thread(A, { archived: true })]);
  await settle();
  card._changed();
  pending(1);                              // and at once after a change made here
  wire.shift().answer([]);
  await settle();
  card.disconnectedCallback();
});

// ── The tile's markup ────────────────────────────────────────────────────────
// A thread's project has its own ellipsized line below the subject. In the
// meta line (sender · age, which never wraps) a long project title widened
// the grid's auto column until the subject collapsed to nothing and the tile
// ran past the page edge.
await ok('a thread\'s project is its own line, not part of the meta', async () => {
  const long = 'A project title long enough to have pushed the subject out <b>&</b> ' + 'x'.repeat(80);
  const card = await mount({ threads: [thread(A, { title: 'Subject', project_title: long }), thread(B)] });
  const html = card._tabsHtml();
  const tiles = html.split('<button ').slice(1);
  assert.equal(tiles.length, 2);
  const [withProject, without] = tiles;
  const proj = withProject.match(/<small class="t-proj">(.*?)<\/small>/);
  assert.ok(proj, 'the project is a .t-proj line');
  assert.equal(proj[1], long.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'), 'escaped');
  const meta = withProject.match(/<small class="t-meta">(.*?)<\/small>/)[1];
  assert.ok(!meta.includes('x'.repeat(20)), 'the meta line carries no project title');
  assert.ok(meta.startsWith('You'), 'the meta still names the sender: ' + meta);
  assert.ok(withProject.indexOf('class="t-meta"') < withProject.indexOf('class="t-proj"'),
    'the project line follows the meta');
  assert.ok(withProject.includes('<span class="t-name">Subject</span>'), 'the subject is still there');
  assert.ok(!without.includes('t-proj'), 'a thread without a project has no project line');
  card.disconnectedCallback();
});

// ── Star and swipe ───────────────────────────────────────────────────────────
// A starred thread leads its list (each group still newest first, as the API
// sends it), and carries the mark; the full page's tiles swipe, with the tray
// the row's own state calls for — the chats page's words.
await ok('starred threads lead the list, and wear the star', async () => {
  const C = 'c'.repeat(32);
  const card = await mount({ threads: [thread(A), thread(B, { starred: true }), thread(C)] });
  const html = card._tabsHtml();
  const order = [...html.matchAll(/data-open="([0-9a-f]{32})"/g)].map((m) => m[1]);
  assert.deepEqual(order, [B, A, C]);
  const tiles = html.split('<button ').slice(1);
  assert.ok(tiles[0].includes('aria-label="Starred"'), 'the starred tile carries the mark');
  assert.ok(!tiles[1].includes('aria-label="Starred"'), 'the others do not');
  card.disconnectedCallback();
});

await ok('the full page\'s tiles swipe, each with its own state\'s tray', async () => {
  const card = await mount({ full: true, threads: [
    thread(A), thread(B, { archived: true, muted: true, starred: true })] });
  const html = card._tabsHtml();
  const rows = html.split('<div class="swipe" ').slice(1);
  assert.equal(rows.length, 2, 'every tile is a swipe row');
  const [active, archived] = [rows.find((r) => r.includes(A)), rows.find((r) => r.includes(B))];
  assert.ok(active.includes('data-quick="archive"') && archived.includes('data-quick="restore"'),
    'a swipe right archives an active thread and restores an archived one');
  const acts = (r) => [...r.matchAll(/data-act="(\w+)"/g)].map((m) => m[1]);
  assert.deepEqual(acts(active), ['star', 'archive', 'mute', 'bin']);
  assert.deepEqual(acts(archived), ['unstar', 'restore', 'unmute'], 'a starred thread is never binned; nothing shreds off the Shelf');
  assert.ok(!active.includes('data-open'), 'a tap reaches the thread through the gesture, not data-open');
  assert.ok(archived.includes('muted'), 'the tile says it is muted');
  card.disconnectedCallback();
});

await ok('the Bin (issue #505): Restore and Shred there only; no Bin for a companion', async () => {
  const C = 'c'.repeat(32);
  const card = await mount({ full: true, threads: [
    thread(A, { archived: true, binned_at: '2026-12-01T00:00:00Z', shred_at: '2026-12-31T00:00:00Z' }),
    thread(B, { kind: 'companion' }), thread(C, { archived: true })] });
  const html = card._tabsHtml();
  const rows = html.split('<div class="swipe" ').slice(1);
  const rowOf = (id) => rows.find((r) => r.includes(id)) || '';
  const acts = (r) => [...r.matchAll(/data-act="(\w+)"/g)].map((m) => m[1]);
  assert.deepEqual(acts(rowOf(A)), ['unbin', 'delete'], 'in the Bin: Restore and Shred');
  assert.ok(rowOf(A).includes('data-quick="unbin"'), 'a swipe right takes it out of the Bin');
  assert.ok(!acts(rowOf(B)).includes('bin'), 'a companion goes with its chat');
  assert.deepEqual(acts(rowOf(C)), ['star', 'restore', 'mute', 'bin'], 'the Shelf offers the Bin');
  card.disconnectedCallback();
});


await ok('the full page\'s thread carries "About this"; the panel shows beside it, remembered on the device', async () => {
  const card = await mount({ full: true });
  card._active = A;
  localStorage.removeItem && localStorage.removeItem('retinue.threads.about');
  let html = card._threadView();
  assert.ok(/<retinue-conversation conversation-id="a+" [^>]*\babout\b/.test(html), html);
  assert.ok(!html.includes('<retinue-companions'), 'hidden until asked for');
  localStorage.setItem('retinue.threads.about', '1');
  html = card._threadView();
  assert.ok(html.includes(`<retinue-companions class="about-panel" parent="${A}">`), html);
  assert.ok(/\babout-open\b/.test(html) && html.includes('thread-wrap with-about'));
  localStorage.setItem('retinue.threads.about', '0');
  const card2 = await mount({ full: false });
  card2._active = A;
  assert.ok(!/\babout\b/.test(card2._threadView().replace('thread-wrap', '')), 'the dashboard card offers none');
  card.disconnectedCallback();
  card2.disconnectedCallback();
});

console.log(`${passed} checks passed`);
process.exit(0);
"""

BROWSER = r"""
const { chromium } = require('playwright');
const path = require('path'), fs = require('fs');
const WEB = process.argv[2];
(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 676 } });
    const conversations = Array.from({ length: 60 }, (_, i) => ({
      id: 't' + i, title: 'Thread ' + i, initiator: 'ara', updated: '2026-01-01T00:00:00Z',
      last_preview: 'A preview line for thread ' + i, archived: true }));
    await page.route('**/*', async (route) => {
      const u = new URL(route.request().url());
      if (u.pathname === '/conversations') {
        return route.fulfill({ json: { conversations, has_more: true } });
      }
      if (u.pathname === '/test.html') {
        return route.fulfill({ contentType: 'text/html', body:
          '<!doctype html><body style="margin:0;height:100vh;display:flex;flex-direction:column">' +
          '<retinue-conversations full style="flex:1;min-height:0"></retinue-conversations>' +
          '<script type="module" src="/components/conversations.js"></script></body>' });
      }
      const f = path.join(WEB, u.pathname);
      if (fs.existsSync(f) && fs.statSync(f).isFile()) {
        return route.fulfill({ path: f, contentType: f.endsWith('.js') ? 'text/javascript' : undefined });
      }
      return route.fulfill({ status: 404, body: '' });
    });
    await page.goto('http://localhost/test.html');
    const root = 'document.querySelector("retinue-conversations").shadowRoot';
    await page.waitForFunction(`${root} && ${root}.querySelector('[data-scope="archived"]')`);
    await page.evaluate(`${root}.querySelector('[data-scope="archived"]').click()`);
    await page.waitForFunction(`${root}.querySelectorAll('.swipe').length === 60 && ${root}.querySelector('.more')`);
    const m = await page.evaluate(`(() => {
      const tabs = ${root}.querySelector('.tabs');
      const tile = ${root}.querySelector('.swipe');
      const tab = tile.querySelector('.tab');
      return { tile: tile.offsetHeight, content: tab.scrollHeight,
               scroll: tabs.scrollHeight, client: tabs.clientHeight };
    })()`);
    if (m.tile < m.content || m.tile < 40) {
      throw new Error(`tiles are squeezed: ${m.tile}px high for ${m.content}px of content`);
    }
    if (m.scroll <= m.client) throw new Error('60 tiles fit the scroller: the list does not scroll');
    console.log(`tiles keep their height (${m.tile}px) and the list scrolls (${m.scroll} > ${m.client})`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message || e); process.exit(1); });
"""


def _browser_stage(node: str) -> bool:
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True)
    if probe.returncode != 0:
        print("SKIP (browser stage): Playwright is not installed")
        return True
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "check.cjs")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(BROWSER)
        webapp = os.path.abspath(os.path.join(COMPONENTS, ".."))
        proc = subprocess.run([node, script, webapp], capture_output=True, text=True, timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: in Chromium, the thread tiles were squeezed instead of the list scrolling")
            return False
    return True


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the conversations.js behaviour test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        # The components are ESM and import each other by relative path; Node
        # treats a bare .js as CommonJS unless the directory says otherwise.
        for name in os.listdir(COMPONENTS):
            if name.endswith(".js"):
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: conversations.js behaviour test")
            return 1
    if not _browser_stage(node):
        return 1
    print("PASS: conversations.js behaviour test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
