#!/usr/bin/env python3
"""The home's attention list keeps its scroll position across a re-render
(webapp/components/attention.js).

Every render replaces the list's markup, its scroller included. A row swiped
done far down the list re-renders it, and so used to throw the list back to
its top: swiping several items one after the other meant scrolling back down
before each.

Two stages:

  * under Node, with a scripted DOM whose every render builds a fresh list
    element at scrollTop 0 (as a browser's innerHTML does): a list scrolled
    down stays there through a row marked done, a poll that changes the
    rows and a plain re-render; the Home press (rest()) still goes back to
    the top; and an unscrolled list stays at the top. Needs only `node`, so
    it runs in CI; without node it reports a skip and passes.
  * where Playwright and its Chromium are installed (the runtime image, a
    dev machine; not CI), the real component in Chromium against a mocked
    /attention: the list scrolled down, three rows swiped done one after the
    other, and the list never moves. Without Playwright this stage is
    skipped and says so.

Standalone like the rest of the suite.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WEBAPP = os.path.join(HERE, "..", "webapp")

HARNESS = r"""
import assert from 'node:assert/strict';

// ── A scripted DOM: each render builds a fresh list, at scrollTop 0 ──────────
// That is what replacing innerHTML does in a browser, and what threw the list
// back to its top; nothing else of the DOM matters here.
const registry = new Map();
class FakeShadow {
  constructor() { this._html = ''; this.list = null; this.lists = 0; }
  set innerHTML(html) {
    this._html = html;
    this.list = html.includes('class="list"') ? { scrollTop: 0, n: ++this.lists } : null;
  }
  get innerHTML() { return this._html; }
  addEventListener() {}
  querySelector(sel) { return sel === '.list' ? this.list : null; }
  querySelectorAll() { return []; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this.shadowRoot = null; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener() {}
  removeEventListener() {}
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = {
  addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector() { return null; }, visibilityState: 'visible', body: new FakeElement(),
};
globalThis.window = globalThis;
globalThis.location = { hash: '', search: '', pathname: '/', href: 'http://dash/' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.dispatchEvent = () => true;
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
globalThis.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; } };

// ── A scripted gateway: /attention and marking an item done ──────────────────
let items = Array.from({ length: 30 }, (_, i) =>
  ({ id: 't' + i, kind: 'thread', title: 'Item ' + i, actor: 'you', importance: 2 }));
globalThis.fetch = async (url, opts = {}) => {
  if (url === '/attention') {
    return { ok: true, json: async () => ({ sections: { now: items, next: [] },
      mode: { current: { id: 'chores', name: 'Chores' } } }) };
  }
  if (url === '/attention/items/done') {
    const { id } = JSON.parse(opts.body);
    items = items.filter((r) => r.id !== id);
    return { ok: true, json: async () => ({}) };
  }
  return { ok: false, status: 404, json: async () => ({}) };
};
const settle = () => new Promise((r) => setTimeout(r, 0));

await import('./attention.js');
const Card = registry.get('retinue-attention');
assert.ok(Card, 'the element registered itself');

const card = new Card();
card.connectedCallback();
await settle();
const root = card.shadowRoot;
assert.ok(root.list && root.innerHTML.includes('Item 29'), 'the list rendered from /attention');

let passed = 0;
const ok = (name) => { passed++; console.log('  ok  ' + name); };

root.list.scrollTop = 900;
let before = root.list;
const li = { dataset: { id: 't5' }, classList: { remove() {}, toggle() {} },
             querySelector: () => ({ style: {} }) };
await card._markDone(li);
assert.ok(!root.innerHTML.includes('data-id="t5"') && root.innerHTML.includes('data-id="t4"') && root.innerHTML.includes('Marked done'),
  'the row swiped done left the list, with the Undo toast');
assert.notEqual(root.list, before, 'the list was rebuilt');
assert.equal(root.list.scrollTop, 900, 'a row marked done leaves the list where it was scrolled to');
ok('a row marked done keeps the scroll position');

await card._markDone({ ...li, dataset: { id: 't6' } });
await card._markDone({ ...li, dataset: { id: 't7' } });
assert.equal(root.list.scrollTop, 900, 'three in a row, still there');
ok('several rows marked done one after the other keep it');

items = items.filter((r) => r.id !== 't20');
before = root.list;
await card.load();
assert.notEqual(root.list, before, 'a poll with new rows rebuilt the list');
assert.equal(root.list.scrollTop, 900, 'a poll leaves the list where it was');
card.render();
assert.equal(root.list.scrollTop, 900, 'so does any other re-render');
ok('a poll and a plain re-render keep it');

card.rest();
assert.equal(root.list.scrollTop, 0, 'the Home press goes back to the top');
card.render();
assert.equal(root.list.scrollTop, 0, 'and an unscrolled list stays at the top');
ok('the Home press still returns to the top');

card.disconnectedCallback();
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
    const page = await browser.newPage({ viewport: { width: 390, height: 700 } });
    let items = Array.from({ length: 30 }, (_, i) =>
      ({ id: 't' + i, kind: 'thread', title: 'Item ' + i, actor: 'you', importance: 2 }));
    await page.route('**/*', async (route) => {
      const u = new URL(route.request().url());
      if (u.pathname === '/attention') {
        return route.fulfill({ json: { sections: { now: items, next: [] },
          mode: { current: { id: 'chores', name: 'Chores' } } } });
      }
      if (u.pathname === '/attention/items/done') {
        const id = JSON.parse(route.request().postData()).id;
        items = items.filter((r) => r.id !== id);
        return route.fulfill({ json: {} });
      }
      if (u.pathname === '/test.html') {
        return route.fulfill({ contentType: 'text/html', body:
          '<!doctype html><body style="margin:0;height:100vh;display:flex">' +
          '<retinue-attention style="flex:1;min-height:0;display:flex;flex-direction:column"></retinue-attention>' +
          '<script type="module" src="/components/attention.js"></script></body>' });
      }
      const f = path.join(WEB, u.pathname);
      if (fs.existsSync(f) && fs.statSync(f).isFile()) {
        return route.fulfill({ path: f, contentType: f.endsWith('.js') ? 'text/javascript' : undefined });
      }
      return route.fulfill({ status: 404, body: '' });
    });
    await page.goto('http://localhost/test.html');
    const root = 'document.querySelector("retinue-attention").shadowRoot';
    await page.waitForFunction(`${root}.querySelectorAll('.swipe').length === 30`);
    const scrollTop = () => page.evaluate(`${root}.querySelector('.list').scrollTop`);
    await page.evaluate(`${root}.querySelector('.list').scrollTop = 900`);
    const start = await scrollTop();
    if (start < 500) throw new Error(`list did not scroll (scrollTop ${start})`);
    for (let k = 0; k < 3; k++) {
      const at = await page.evaluate(`(() => {
        const list = ${root}.querySelector('.list');
        const top = list.getBoundingClientRect().top;
        const row = [...list.querySelectorAll('.swipe .row')].find((r) => r.getBoundingClientRect().top > top + 200);
        const b = row.getBoundingClientRect();
        return { x: b.left + 20, y: b.top + b.height / 2 };
      })()`);
      await page.mouse.move(at.x, at.y);
      await page.mouse.down();
      for (let i = 1; i <= 10; i++) await page.mouse.move(at.x + i * 25, at.y);
      await page.mouse.up();
      await page.waitForFunction(`${root}.querySelectorAll('.swipe').length === ${29 - k}`);
      const now = await scrollTop();
      if (now !== start) throw new Error(`swipe ${k + 1}: list scrolled from ${start} to ${now}`);
    }
    console.log(`list stayed at scrollTop ${start} through three swipes`);
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e.message || e); process.exit(1); });
"""


def _node_stage(node: str) -> bool:
    with tempfile.TemporaryDirectory() as tmp:
        # The components are ESM and import each other by relative path; Node
        # treats a bare .js as CommonJS unless the directory says otherwise.
        components = os.path.join(WEBAPP, "components")
        for name in os.listdir(components):
            if name.endswith(".js"):
                shutil.copy(os.path.join(components, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True,
                              timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: the attention list lost its scroll position on a re-render")
            return False
    return True


def _browser_stage(node: str) -> bool:
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True)
    if probe.returncode != 0:
        print("SKIP (browser stage): Playwright is not installed")
        return True
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "check.cjs")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(BROWSER)
        proc = subprocess.run([node, script, os.path.abspath(WEBAPP)], capture_output=True, text=True,
                              timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: in Chromium, the attention list lost its scroll position on a swipe")
            return False
    return True


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the attention scroll test needs it")
        return 0
    if not (_node_stage(node) and _browser_stage(node)):
        return 1
    print("PASS: attention list keeps its scroll position")
    return 0


if __name__ == "__main__":
    sys.exit(main())
