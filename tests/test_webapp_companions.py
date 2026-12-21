#!/usr/bin/env python3
"""Behavioural tests for <retinue-companions> (webapp/components/companions.js):
the side panel of conversations with Ara about a dashboard thread (issue #505).

One open conversation; a cross closes it to a summary line in a list above,
most recently closed first; a click on a line opens that one again. The
panel reads GET /conversations/<id>/companion and writes POST …/close and
…/open; the open conversation is minted by the conversation element through
its `create-url` on the first question.

    python3 tests/test_webapp_companions.py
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

class FakeElement {
  constructor() { this._attrs = new Map(); this.shadowRoot = null; this.style = {}; this.dataset = {}; this._listeners = {}; }
  attachShadow() {
    const host = this;
    this.shadowRoot = {
      _html: '', set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html; },
      querySelector(sel) { return host._query ? host._query(sel) : null; },
      querySelectorAll() { return []; },
    };
    return this.shadowRoot;
  }
  addEventListener(t, f) { (this._listeners[t] = this._listeners[t] || []).push(f); }
  removeEventListener() {}
  dispatchEvent() { return true; }
  getAttribute(n) { return this._attrs.has(n) ? this._attrs.get(n) : null; }
  setAttribute(n, v) { this._attrs.set(n, String(v)); }
  hasAttribute(n) { return this._attrs.has(n); }
  removeAttribute(n) { this._attrs.delete(n); }
  toggleAttribute(n, on) { if (on) this._attrs.set(n, ''); else this._attrs.delete(n); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  get isConnected() { return true; }
}
const registry = new Map();
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = { addEventListener() {}, removeEventListener() {}, createElement: () => new FakeElement(),
  querySelector() { return null; }, getElementById() { return null; }, hidden: false, visibilityState: 'visible',
  body: { appendChild() {} }, documentElement: { dataset: {} }, activeElement: null };
globalThis.window = globalThis;
globalThis.location = { hash: '', pathname: '/conversations.html', search: '', href: 'http://dash/conversations.html' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.history = { length: 1, pushState() {}, replaceState() {}, back() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.sessionStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', mediaDevices: null }, configurable: true });
globalThis.CustomEvent = class { constructor(t, i = {}) { this.type = t; this.detail = i.detail; } };

const wire = [];
globalThis.fetch = (url, init = {}) => {
  const req = { url: String(url), method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null };
  return new Promise((resolve) => {
    req.answer = (doc, status = 200) => resolve({ ok: status < 400, status, json: async () => doc });
    wire.push(req);
  });
};
const settle = () => new Promise((r) => setTimeout(r, 0));
const take = (pred, what) => {
  const i = wire.findIndex(pred);
  assert.ok(i >= 0, `expected ${what}, saw ${JSON.stringify(wire.map((w) => [w.method, w.url]))}`);
  return wire.splice(i, 1)[0];
};

await import('./companions.js');
const Panel = registry.get('retinue-companions');
const P = 'p'.repeat(32).replace(/p/g, '1');
const A = 'a'.repeat(32), B = 'b'.repeat(32);

let passed = 0;
async function ok(name, fn) { await fn(); passed += 1; console.log('  ok  ' + name); }

await ok('one open conversation; nothing closed, no list; the first question mints it', async () => {
  const el = new Panel();
  el.setAttribute('parent', P);
  el.connectedCallback();
  take((w) => w.url === `/conversations/${P}/companion` && w.method === 'GET', 'the panel').answer({ companion: null, companions_closed: [] });
  await settle();
  assert.equal(el.closedHtml(), '');
  const conv = el.conversationHtml();
  assert.ok(conv.includes(`create-url="/conversations/${P}/companion"`), conv);
  assert.ok(/slot="bar-end" class="close" data-close[^>]*hidden/.test(conv), 'no cross before anything is said');
  el._listeners['retinue-created'][0]({ detail: { id: A } });
  assert.equal(el._open, A);
});

await ok('the cross closes to a summary above; a click opens one again; the list is of limited height', async () => {
  const el = new Panel();
  el.setAttribute('parent', P);
  const comp = new FakeElement();
  comp.setAttribute('conversation-id', A);
  el._query = (sel) => (sel === 'retinue-conversation' ? comp : null);
  el.connectedCallback();
  take((w) => w.method === 'GET', 'the panel').answer({ companion: A, companions_closed: [] });
  await settle();
  assert.ok(el.conversationHtml().includes(`conversation-id="${A}"`));
  const closing = el.place('close');
  const post = take((w) => w.method === 'POST', 'the close');
  assert.equal(post.url, `/conversations/${P}/companion/close`);
  post.answer({ companion: null, companions_closed: [{ id: A, summary: 'Why two hours?', unread: false }] });
  await closing;
  assert.ok(!comp.hasAttribute('conversation-id') && comp.getAttribute('create-url') === `/conversations/${P}/companion`,
    'a fresh conversation, as before anything is said');
  el._closed = [{ id: B, summary: 'Why that proposal?', unread: true }, { id: A, summary: 'Why two hours?' }];
  const rows = [...el.closedHtml().matchAll(/data-open="([a-z0-9]+)"/g)].map((m) => m[1]);
  assert.deepEqual(rows, [B, A], 'most recently closed first');
  assert.ok(/class="row unread" data-open="b+"/.test(el.closedHtml()));
  const opening = el.place('open', A);
  const op = take((w) => w.method === 'POST', 'the open');
  assert.ok(op.url.endsWith('/companion/open') && op.body.id === A);
  op.answer({ companion: A, companions_closed: [{ id: B, summary: 'Why that proposal?' }] });
  await opening;
  assert.equal(comp.getAttribute('conversation-id'), A);
  assert.ok(!comp.hasAttribute('create-url'));
  const src = (await import('node:fs')).readFileSync(new URL('./companions.js', import.meta.url), 'utf8');
  assert.ok(/\.closed \{[^}]*max-height:[^}]*overflow-y: auto/.test(src), 'limited height, scrolls');
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        for name in os.listdir(COMPONENTS):
            if name.endswith(".js"):
                shutil.copy(os.path.join(COMPONENTS, name), os.path.join(tmp, name))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True, timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: companions panel test")
            return 1
    print("PASS: companions panel test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
