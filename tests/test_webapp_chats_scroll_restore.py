#!/usr/bin/env python3
"""The Conversations page comes back where it was left
(webapp/components/chats.js).

A row opens its chat as a page of its own; the way back (the back gesture,
the chat's back button) reloads the list, which arrives after the browser has
given up restoring the scroll — so the user landed at the top of the list
every time, which hurts most after a chat opened by accident while scrolling.

Under Node, with a scripted DOM whose rows sit 70 px apart on a page scroller:

  * leaving (pagehide) stamps the history entry with the row at the top of
    the view, its offset and the raw scrollTop; a tap on a row does too;
  * a page loaded on that entry puts the same row back at the same offset
    with the first render that has rows — the loading render does not use
    the stamp up — also when rows arrived above it meanwhile;
  * a stamped row gone from the list falls back to the raw offset;
  * a fresh visit (no stamp, or a stamp at the top) leaves the list alone;
  * the browser's own scroll restoration is turned off on the full page.

And the three cases the review of #529 found:

  * back from the back-forward cache, the place held is the one the user is
    at when the list re-renders — not the stamp, which would pull them back
    after scrolling on, also when the first fetch fails and a later poll
    renders;
  * the chat just opened is no anchor: reading it moves it down its section
    (unread sort first), and the list must not follow it;
  * the stamp keeps the view (Desk or Bin) and the search, and a page loaded
    on it comes back to them — a Bin's place is never applied to the Desk.

And the two the review of #530 found:

  * back from the back-forward cache at the top of the list, it stays at the
    top, so chats that arrived meanwhile are in view;
  * a Bin's place still pending (the Bin came back empty) is dropped on the
    switch to the Desk.

Needs only `node`; without it the test reports a skip and passes.
Standalone like the rest of the suite.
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

// ── A scripted DOM: rows 70 px apart, the page as the scroller ───────────────
const ROW = 70;
const page = { scrollTop: 0, scrollHeight: 100000, clientHeight: 700 };
class FakeRow {
  constructor(id, i) { this.id = id; this.i = i; this.tagName = 'LI'; }
  getAttribute(n) { return n === 'data-id' ? this.id : null; }
  getBoundingClientRect() {
    const top = 200 + this.i * ROW - page.scrollTop;
    return { top, bottom: top + ROW };
  }
}
const registry = new Map();
class FakeShadow {
  constructor() { this._h = ''; this.rows = []; }
  set innerHTML(h) {
    this._h = h;
    this.rows = [...h.matchAll(/<li class="swipe[^"]*" data-id="([^"]+)"/g)].map((m, i) => new FakeRow(m[1], i));
  }
  get innerHTML() { return this._h; }
  querySelector(sel) { return sel === 'li[data-id]' ? this.rows[0] || null : null; }
  querySelectorAll(sel) { return sel === 'li[data-id]' ? this.rows : []; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this.shadowRoot = null; this.listeners = {}; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  removeEventListener() {}
  dispatchEvent() { return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) { this._attrs.delete(n); }
  get isConnected() { return true; }
  // The element itself does not scroll on the phone layout.
  get scrollHeight() { return 0; }
  get clientHeight() { return 0; }
}
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.getComputedStyle = () => ({ overflowY: 'visible' });
globalThis.document = {
  addEventListener() {}, removeEventListener() {},
  createElement: () => new FakeElement(),
  querySelector() { return null; }, hidden: false, visibilityState: 'visible',
  body: { appendChild() {} },
  scrollingElement: page, documentElement: page,
};
globalThis.window = globalThis;
globalThis.location = { hash: '', pathname: '/chats.html', search: '', href: 'http://dash/chats.html' };
const winListeners = {};
globalThis.addEventListener = (t, f) => { (winListeners[t] ||= []).push(f); };
globalThis.removeEventListener = (t, f) => { winListeners[t] = (winListeners[t] || []).filter((g) => g !== f); };
const fireWin = (t, e = {}) => { for (const f of [...(winListeners[t] || [])]) f({ type: t, ...e }); };
globalThis.history = {
  scrollRestoration: 'auto',
  stack: [null],
  get state() { return this.stack[this.stack.length - 1]; },
  pushState(st) { this.stack.push(st); },
  replaceState(st) { this.stack[this.stack.length - 1] = st; },
  back() {}, go() {},
};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
const stored = new Map();
globalThis.localStorage = { getItem: (k) => (stored.has(k) ? stored.get(k) : null), setItem: (k, v) => stored.set(k, String(v)), removeItem: (k) => stored.delete(k) };
globalThis.sessionStorage = { getItem: () => null, setItem() {}, removeItem() {} };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node' }, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; } };

const wire = [];
globalThis.fetch = (url, init = {}) => new Promise((resolve) => {
  wire.push({ url: String(url), method: init.method || 'GET',
    answer: (doc, status = 200) => resolve({ ok: status < 400, status, json: async () => doc }) });
});
const settle = () => new Promise((r) => setTimeout(r, 0));
const answer = (url, doc, status = 200) => {
  const i = wire.findIndex((w) => w.method === 'GET' && w.url === url);
  if (i >= 0) wire.splice(i, 1)[0].answer(doc, status);
};

await import('./chats.js');
const List = registry.get('retinue-chats');

const chat = (id, min) => ({
  id, channel: 'signal', account: '+41000', key: id, name: 'N' + id, group: false,
  unread: 0, inbound_seq: 5, archived: false, muted: false, starred: false, list_group: 'read',
  last: { ts: new Date(Date.UTC(2026, 10, 20, 10, 0) - min * 60000).toISOString(), direction: 'in', kind: 'text', text: 'hi' },
  draft: null, companion: null, messages: `/chats/${id}/messages`,
});
const rows = (ids) => ({ chats: ids.map((id, i) => chat(id, i + 10)), counts: null });
const IDS = Array.from({ length: 40 }, (_, i) => 'c' + i);

// Mount a fresh page (a load on the current history entry); `beforeList`
// runs between the loading render and the list's answer.
async function mount(doc, beforeList) {
  wire.length = 0;
  for (const k of Object.keys(winListeners)) delete winListeners[k];
  page.scrollTop = 0;
  const el = new List();
  el.setAttribute('full', '');
  el.setAttribute('heading', 'Conversations');
  el.connectedCallback();
  clearInterval(el._timer);
  if (beforeList) beforeList(el);
  answer('/chats', doc);
  await settle();
  answer('/chats/compose', { channels: [] });
  answer('/chats/triage', { enabled: true, entries: {} });
  await settle();
  await settle();
  return el;
}
// The row at the top of the view, and how far below the top it sits.
const topRow = (el) => {
  const r = el.shadowRoot.rows.find((x) => x.getBoundingClientRect().bottom > 1);
  return [r.id, Math.round(r.getBoundingClientRect().top)];
};

let passed = 0;
async function ok(name, fn) { await fn(); passed += 1; console.log('  ok  ' + name); }

await ok('a fresh visit leaves the list at the top and turns browser restoration off', async () => {
  history.stack = [null];
  const el = await mount(rows(IDS));
  assert.ok(el.shadowRoot.rows.length >= 30, 'rows rendered');
  assert.equal(page.scrollTop, 0);
  assert.equal(history.scrollRestoration, 'manual');
});

let left;
await ok('leaving stamps the entry with the row at the top', async () => {
  history.stack = [{ other: 1 }];
  const el = await mount(rows(IDS));
  page.scrollTop = 1500;
  left = topRow(el);
  fireWin('pagehide');
  const at = history.state.chatsScroll;
  assert.equal(history.state.other, 1, 'the entry keeps what else it had');
  assert.equal(at.y, 1500);
  assert.equal(at.anchors[0].id, left[0]);
  assert.equal(Math.round(at.anchors[0].offset), left[1]);
  assert.ok(at.anchors.length > 1, 'a few rows, not one');
  assert.equal(at.scope, 'desk');
  assert.equal(at.query, '');
});

await ok('a tap on a row stamps the entry too', async () => {
  history.stack = [null];
  const el = await mount(rows(IDS));
  page.scrollTop = 900;
  const row = { tagName: 'A', classList: { contains: (c) => c === 'row' } };
  for (const f of el.listeners.click || []) f({ composedPath: () => [row, el] });
  assert.equal(history.state.chatsScroll.y, 900);
});

await ok('back on the page: the same row at the same place, after the loading render', async () => {
  history.stack = [{ chatsScroll: { y: 1500, anchors: [{ id: left[0], offset: left[1] }] } }];
  let afterLoading = null;
  const el = await mount(rows(IDS), (e) => { afterLoading = e._restoreScroll; });
  assert.ok(afterLoading, 'the loading render does not use the stamp up');
  assert.deepEqual(topRow(el), left);
  assert.equal(page.scrollTop, 1500);
  assert.equal(el._restoreScroll, null, 'applied once');
});

await ok('rows that arrived above it meanwhile do not move it', async () => {
  history.stack = [{ chatsScroll: { y: 1500, anchors: [{ id: left[0], offset: left[1] }] } }];
  const el = await mount({ chats: [chat('n1', 1), chat('n2', 2), ...rows(IDS).chats], counts: null });
  assert.deepEqual(topRow(el), left);
  assert.equal(page.scrollTop, 1500 + 2 * 70);
});

await ok('a row gone from the list falls back to the raw offset', async () => {
  history.stack = [{ chatsScroll: { y: 1200, anchors: [{ id: 'gone', offset: 10 }] } }];
  await mount(rows(IDS));
  assert.equal(page.scrollTop, 1200);
});

await ok('a stamp at the top restores nothing', async () => {
  history.stack = [{ chatsScroll: { y: 0, anchors: [{ id: 'c0', offset: 200 }] } }];
  const el = await mount(rows(IDS));
  assert.equal(el._restoreScroll, null);
  assert.equal(page.scrollTop, 0);
});

await ok('a stamp from before #529 review (one anchor) still restores', async () => {
  history.stack = [{ chatsScroll: { y: 1500, anchor: left[0], offset: left[1] } }];
  const el = await mount(rows(IDS));
  assert.deepEqual(topRow(el), left);
});

// ── Review case 1: the back-forward cache ────────────────────────────────────
// The page was never unloaded: the rows are still on screen and scrollable
// when pageshow (persisted) fires, and the list re-renders when /chats answers.
const bfcacheReturn = async () => {
  history.stack = [null];
  const el = await mount(rows(IDS));
  page.scrollTop = 1500;
  fireWin('pagehide');
  fireWin('pageshow', { persisted: true });
  return el;
};
const sameRows = (el) => el.shadowRoot.rows.map((r) => r.id);

await ok('bfcache: scrolling on before the list answers is not undone', async () => {
  const el = await bfcacheReturn();
  page.scrollTop = 2400;
  const here = topRow(el);
  answer('/chats', { chats: [chat('n1', 1), ...rows(IDS).chats], counts: null });
  await settle(); await settle();
  assert.equal(sameRows(el)[0], 'n1', 'the list re-rendered with the new row');
  assert.deepEqual(topRow(el), here, 'the row the user scrolled to stays put');
  assert.equal(page.scrollTop, 2400 + 70);
});

await ok('bfcache: a failed fetch leaves nothing to pull the user back later', async () => {
  const el = await bfcacheReturn();
  answer('/chats', null, 500);
  await settle(); await settle();
  page.scrollTop = 2200;
  const here = topRow(el);
  el.load();   // the next poll
  answer('/chats', { chats: [chat('n1', 1), ...rows(IDS).chats], counts: null });
  await settle(); await settle();
  assert.equal(sameRows(el)[0], 'n1');
  assert.deepEqual(topRow(el), here);
  assert.notEqual(page.scrollTop, 1500);
});

// ── Review case 2: the anchor row is the chat opened ─────────────────────────
// Five unread chats above the read ones (New arrivals sorts unread first);
// the second is at the top of the view and is opened, then read.
const unreadFirst = (readIds) => ({
  chats: [
    ...['u0', 'u1', 'u2', 'u3', 'u4'].map((id, i) => ({ ...chat(id, i + 1), unread: readIds.includes(id) ? 0 : 2,
      list_group: readIds.includes(id) ? 'read' : 'unread' })),
    ...rows(IDS).chats,
  ],
  counts: null,
});
const tapRow = (el, id) => {
  const li = el.shadowRoot.rows.find((r) => r.id === id);
  const a = { tagName: 'A', classList: { contains: (c) => c === 'row' } };
  for (const f of el.listeners.click || []) f({ composedPath: () => [a, li, el] });
};

await ok('the chat opened is no anchor: reading it does not drag the list down', async () => {
  history.stack = [null];
  const el = await mount(unreadFirst([]));
  const order = sameRows(el);
  assert.deepEqual(order.slice(0, 5), ['u0', 'u1', 'u2', 'u3', 'u4'], 'unread first');
  page.scrollTop = 275;            // u1 at the top of the view
  assert.equal(topRow(el)[0], 'u1');
  const u2At = Math.round(el.shadowRoot.rows.find((r) => r.id === 'u2').getBoundingClientRect().top);
  tapRow(el, 'u1');
  const at = history.state.chatsScroll;
  assert.equal(at.opened, 'u1');
  assert.ok(!at.anchors.some((a) => a.id === 'u1'), 'the opened row is not stamped');
  // Back, with u1 read: it moved down past the unread ones.
  const back = await mount(unreadFirst(['u1']));
  assert.notEqual(sameRows(back).indexOf('u1'), 1, 'u1 moved in the list');
  const rowTop = (e, id) => Math.round(e.shadowRoot.rows.find((r) => r.id === id).getBoundingClientRect().top);
  assert.equal(rowTop(back, 'u2'), u2At, 'the next row holds the place');
  assert.ok(page.scrollTop < 275, `no jump past the unread chats (scrollTop ${page.scrollTop})`);
});

await ok('bfcache: the chat opened is no anchor either', async () => {
  history.stack = [null];
  const el = await mount(unreadFirst([]));
  page.scrollTop = 275;
  tapRow(el, 'u1');
  fireWin('pagehide');
  const u2Before = Math.round(el.shadowRoot.rows.find((r) => r.id === 'u2').getBoundingClientRect().top);
  fireWin('pageshow', { persisted: true });
  answer('/chats', unreadFirst(['u1']));
  await settle(); await settle();
  assert.equal(Math.round(el.shadowRoot.rows.find((r) => r.id === 'u2').getBoundingClientRect().top), u2Before);
  assert.ok(page.scrollTop < 275);
});

// ── Review case 3: the view and the search ───────────────────────────────────
const binned = (id, min) => ({ ...chat(id, min), binned_at: '2026-11-19T10:00:00Z', list_group: 'bin' });
const withBin = () => ({
  chats: [...rows(IDS).chats, ...Array.from({ length: 30 }, (_, i) => binned('b' + i, i + 100))],
  counts: null,
});

await ok('leaving from the Bin comes back to the Bin, at its place', async () => {
  history.stack = [null];
  const el = await mount(withBin());
  el._setScope('bin');
  assert.equal(sameRows(el)[0], 'b0', 'the Bin view');
  page.scrollTop = 1000;
  const here = topRow(el);
  fireWin('pagehide');
  assert.equal(history.state.chatsScroll.scope, 'bin');
  const back = await mount(withBin());
  assert.equal(back._scope, 'bin');
  assert.equal(sameRows(back)[0], 'b0');
  assert.deepEqual(topRow(back), here);
});

await ok('a search is back on with the place it was left at', async () => {
  history.stack = [null];
  const el = await mount(withBin());
  el._setQuery('Nc');
  el._setSearchBin(true);
  page.scrollTop = 700;
  fireWin('pagehide');
  const at = history.state.chatsScroll;
  assert.equal(at.query, 'Nc');
  assert.equal(at.searchBin, true);
  const back = await mount(withBin());
  assert.equal(back._query, 'Nc');
  assert.equal(back._searchBin, true);
  assert.equal(back._scope, 'desk');
});

await ok('a stamp at the top still brings its view back', async () => {
  history.stack = [{ chatsScroll: { y: 0, anchors: [], scope: 'bin', query: '', searchBin: false } }];
  const el = await mount(withBin());
  assert.equal(el._scope, 'bin');
  assert.equal(page.scrollTop, 0);
});

// ── The two cases the review of #530 found ───────────────────────────────────
await ok('bfcache: at the top of the list, new chats appear there', async () => {
  history.stack = [null];
  const el = await mount(rows(IDS));
  tapRow(el, 'c1');
  fireWin('pagehide');
  fireWin('pageshow', { persisted: true });
  answer('/chats', { chats: [chat('n1', 1), chat('n2', 2), ...rows(IDS).chats], counts: null });
  await settle(); await settle();
  assert.deepEqual(sameRows(el).slice(0, 2), ['n1', 'n2'], 'the list re-rendered with the new rows');
  assert.equal(page.scrollTop, 0);
  // Used up: a later poll, scrolled down, is an ordinary one.
  assert.equal(el._holdPlace, null);
  assert.equal(el._opened, null);
});

await ok('a Bin stamp still pending does not reach the Desk', async () => {
  history.stack = [{ chatsScroll: { y: 1000, anchors: [{ id: 'b9', offset: 0 }], scope: 'bin', query: '', searchBin: false } }];
  const el = await mount(rows(IDS));   // the Bin was emptied meanwhile
  assert.equal(el._scope, 'bin');
  assert.equal(sameRows(el).length, 0, 'an empty Bin');
  el._setScope('desk');
  assert.ok(sameRows(el).length >= 30, 'the Desk has rows');
  assert.equal(page.scrollTop, 0);
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the scroll restore test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        for name in os.listdir(COMPONENTS):
            if name.endswith(".js"):
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True,
                              text=True, timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: chats scroll restore test")
            return 1
    print("PASS: chats scroll restore test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
