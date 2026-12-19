#!/usr/bin/env python3
"""Desk · Shelf · Bin as three buttons on every conversation (issue #505;
webapp/components/place-buttons.js, docs/dashboard.md "Desk · Shelf · Bin on
every conversation"). Pins, under Node with a scripted DOM:

- the shared group: three icon buttons labelled Desk, Shelf and Bin, the
  current one marked (aria-current, aria-pressed) and disabled, any other
  place the host turns off disabled too; placeOfFlags reads `binned_at`
  before `archived`;
- a thread with Ara (conversation.js): the bar carries the group in place of
  the old Archive pill, the current place marked; a chat's companion carries
  none, in either bar;
- each move sends what the gateway takes: Shelf POST …/archive (from the Bin
  …/flags {archived: true, binned: false}), Desk …/flags {archived: false,
  muted: false, binned: false}, Bin …/flags {binned: true}; the thread takes
  the answer's flags and the host hears retinue-archived {id, archived,
  binned}; the current place sends nothing.

Standalone like the rest of the suite. Needs `node` on PATH; without it the
test reports a skip and passes.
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

// ── A scripted DOM: just enough for the element module to load ───────────────
const registry = new Map();
class FakeElement {
  constructor() { this._attrs = new Map(); this.shadowRoot = null; this.isConnected = true; this.style = {}; }
  attachShadow() { this.shadowRoot = { innerHTML: '', querySelector() { return null; }, querySelectorAll() { return []; } }; return this.shadowRoot; }
  addEventListener() {}
  removeEventListener() {}
  dispatchEvent() { return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) { this._attrs.delete(n); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = {
  addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector() { return null; }, getElementById() { return null; },
  hidden: false, visibilityState: 'visible', body: { appendChild() {} },
  documentElement: { dataset: {} },
};
globalThis.window = globalThis;
globalThis.innerHeight = 800;
globalThis.location = { hash: '', pathname: '/', search: '', href: 'http://dash/' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.history = { length: 1, pushState() {}, replaceState() {}, back() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
globalThis.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
globalThis.sessionStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', mediaDevices: null }, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; } };
globalThis.fetch = () => new Promise(() => {});

const posts = [];
let answer = {};
globalThis.fetch = (url, init = {}) => {
  if (init.method === 'POST') {
    posts.push({ url: String(url), body: init.body ? JSON.parse(init.body) : null });
    return Promise.resolve({ ok: true, status: 200, json: async () => answer });
  }
  return new Promise(() => {});
};

const P = await import('./place-buttons.js');
await import('./conversation.js');
const Conv = registry.get('retinue-conversation');

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }
const buttons = (html) => [...html.matchAll(/<button type="button" class="place-btn ([a-z]+)[^"]*"[^>]*>/g)]
  .map((m) => ({ place: m[1], current: m[0].includes('aria-current="true"'),
    pressed: m[0].includes('aria-pressed="true"'), disabled: / disabled>$/.test(m[0]),
    label: (m[0].match(/aria-label="([^"]+)"/) || [])[1] }));

await ok('the group: Desk, Shelf, Bin; the current one marked and disabled', () => {
  const html = P.placeButtonsHtml('shelf', { label: 'Place of X', disabled: ['bin'] });
  assert.ok(html.startsWith('<span class="place-group" role="group" aria-label="Place of X" data-place-group>'), html);
  const b = buttons(html);
  assert.deepEqual(b.map((x) => x.label), ['Desk', 'Shelf', 'Bin']);
  assert.deepEqual(b.map((x) => x.current), [false, true, false]);
  assert.deepEqual(b.map((x) => x.pressed), [false, true, false]);
  assert.deepEqual(b.map((x) => x.disabled), [false, true, true], 'current, and what the host turns off');
  assert.ok(html.includes('<svg'), 'icons inline');
  assert.equal(P.placeOfFlags({ archived: true, binned_at: 'x' }), 'bin');
  assert.equal(P.placeOfFlags({ archived: true }), 'shelf');
  assert.equal(P.placeOfFlags({}), 'desk');
  const esc = P.placeButtonsHtml('desk', { titles: { bin: 'a "quoted" <b>' } });
  assert.ok(esc.includes('title="a &quot;quoted&quot; &lt;b&gt;"'), 'titles are escaped');
});

await ok('bindPlaceButtons: a click on another place acts; the current one does not', () => {
  const acted = [];
  const mk = (place, current) => {
    const h = {};
    return { disabled: current, getAttribute: (n) => (n === 'data-place-to' ? place : (n === 'aria-current' && current ? 'true' : null)),
      addEventListener: (t, f) => { h[t] = f; }, click: () => h.click() };
  };
  const els = [mk('desk', true), mk('shelf', false), mk('bin', false)];
  P.bindPlaceButtons({ querySelectorAll: () => els }, (p) => acted.push(p));
  els.forEach((e) => e.click());
  assert.deepEqual(acted, ['shelf', 'bin']);
});

const CID = 'c'.repeat(32);
const mkEl = (thread, attrs = {}) => {
  const el = new Conv();
  el._id = CID;
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el._thread = { id: CID, title: 'T', messages: [], ...thread };
  el._partialUpdate = () => {};
  el._poll = () => {};
  el._stopPolling = () => {};
  el.render = () => {};
  el.emitted = [];
  el._emit = (type, detail) => el.emitted.push({ type, detail });
  return el;
};

await ok('a thread\'s bar: the three buttons in place of Archive; none for a companion', () => {
  const html = mkEl({})._barHtml();
  assert.ok(!html.includes('data-archive') && !html.includes('data-unarchive'), 'no Archive pill');
  assert.ok(html.includes('aria-label="Place of this conversation"'), html);
  const b = buttons(html);
  assert.deepEqual(b.map((x) => [x.place, x.current, x.disabled]),
    [['desk', true, true], ['shelf', false, false], ['bin', false, false]]);
  assert.ok(html.indexOf('data-place-group') > html.indexOf('class="bar-thread"'), 'with the thread\'s own actions');
  assert.ok(buttons(mkEl({ archived: true })._barHtml())[1].current);
  assert.ok(buttons(mkEl({ archived: true, binned_at: '2026-12-01T00:00:00Z' })._barHtml())[2].current);
  assert.ok(mkEl({ starred: true })._barHtml().includes('(unstars it)'), 'binning a starred thread says it unstars');
  assert.ok(!mkEl({ kind: 'companion' })._barHtml().includes('data-place-group'), 'a companion: none');
  assert.ok(!mkEl({}, { bar: 'actions' })._barHtml().includes('data-place-group'), 'the actions-only bar: none');
});

await ok('the moves: Shelf archives, Desk restores, Bin bins; the host hears each', async () => {
  let el = mkEl({});
  posts.length = 0;
  answer = { archived: true, muted: false, starred: false, binned_at: null };
  await el._moveTo('shelf');
  assert.deepEqual(posts, [{ url: `/conversations/${CID}/archive`, body: null }]);
  assert.equal(el._thread.archived, true);
  assert.deepEqual(el.emitted, [{ type: 'retinue-archived', detail: { id: CID, archived: true, binned: false } }]);
  // The current place sends nothing.
  posts.length = 0;
  await el._moveTo('shelf');
  assert.deepEqual(posts, []);
  // Desk: out of the Bin, unarchived, unmuted.
  el = mkEl({ archived: true, muted: true, binned_at: '2026-12-01T00:00:00Z' });
  answer = { archived: false, muted: false, starred: false, binned_at: null };
  await el._moveTo('desk');
  assert.deepEqual(posts, [{ url: `/conversations/${CID}/flags`, body: { archived: false, muted: false, binned: false } }]);
  assert.equal(el._thread.binned_at, null);
  assert.equal(el._thread.muted, false);
  // Shelf from the Bin: the flags, so it leaves the Bin as well.
  posts.length = 0;
  el = mkEl({ archived: true, binned_at: '2026-12-01T00:00:00Z' });
  answer = { archived: true, muted: false, starred: false, binned_at: null };
  await el._moveTo('shelf');
  assert.deepEqual(posts, [{ url: `/conversations/${CID}/flags`, body: { archived: true, binned: false } }]);
  // Bin: archived and unstarred, the host hears binned.
  posts.length = 0;
  el = mkEl({ starred: true });
  answer = { archived: true, muted: false, starred: false, binned_at: '2026-12-19T10:00:00Z', shred_at: '2027-01-18T10:00:00Z' };
  await el._moveTo('bin');
  assert.deepEqual(posts, [{ url: `/conversations/${CID}/flags`, body: { binned: true } }]);
  assert.equal(el._thread.starred, false);
  assert.equal(el._thread.binned_at, '2026-12-19T10:00:00Z');
  assert.deepEqual(el.emitted, [{ type: 'retinue-archived', detail: { id: CID, archived: true, binned: true } }]);
  // A companion is never moved from here.
  posts.length = 0;
  await mkEl({ kind: 'companion' })._moveTo('bin');
  assert.deepEqual(posts, []);
});

console.log(`${passed} place button checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the place buttons test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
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
            print("FAIL: place buttons test")
            return 1
    print("PASS: place buttons test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
