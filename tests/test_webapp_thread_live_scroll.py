#!/usr/bin/env python3
"""A thread keeps the reader's place while a turn over ACP writes its reply
(webapp/components/conversation.js, _partialUpdate; docs/dashboard.md, "Turns
over ACP").

Each poll of a running turn redraws its live reply, which grows, and may
shrink when the text so far is rewritten. The redraw used to keep the
reader's distance to the bottom of the thread, so a reader far up saw the
whole thread jump with every poll. These checks pin, under Node with a
scripted DOM that lays messages out:

- a reader far up stays exactly where they are while the live reply grows
  and shrinks, and when the final reply replaces it;
- the message they read stays put when one above it changes height, and a
  message gone from the thread leaves the scroll position as it was; a
  message without a time is passed over for the next; a reader inside the
  live reply stays put as it grows;
- a reader at the bottom still follows the reply as it is written.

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


await import('./conversation.js');
const Conv = registry.get('retinue-conversation');
assert.ok(Conv, 'the element registered itself');

// ── A thread scroller with a layout: every message 200px tall, the live reply
// as tall as its text is long, the status line 60px; replacing innerHTML
// keeps scrollTop (as a browser does when only the content changes).
class FakeThread {
  constructor() { this.scrollTop = 0; this.clientHeight = 500; this.items = []; }
  set innerHTML(html) {
    this.items = [];
    const re = /<div class="msg ([^"]*)"( data-ts="([^"]*)")?/g;
    let m;
    while ((m = re.exec(html))) {
      const live = m[1].includes('live-msg');
      let h = 200;
      if (live) h = Number((html.match(/live-msg"><div class="bubble"><span data-len="(\d+)"/) || [])[1]) || 0;
      else if (m[1].includes('pending-msg')) h = 60;
      else h = 190 + Number((html.slice(m.index).match(/data-len="(\d+)"/) || [])[1] || 0) * 5;
      this.items.push({ ts: m[3] || null, h });
    }
    this.scrollTop = Math.min(this.scrollTop, Math.max(0, this.scrollHeight - this.clientHeight));
  }
  get scrollHeight() { return this.items.reduce((a, i) => a + i.h, 0); }
  getBoundingClientRect() { return { top: 0 }; }
  querySelectorAll() {
    let y = 0;
    return this.items.map((it) => {
      const top = y - this.scrollTop; y += it.h;
      return it.ts == null ? null : {
        getAttribute: (n) => (n === 'data-ts' ? it.ts : null),
        getBoundingClientRect: () => ({ top, bottom: top + it.h }),
      };
    }).filter(Boolean);
  }
}
const threadEl = new FakeThread();
const el = new Conv();
const CID = 'c'.repeat(32);
el._id = CID;
el._poll = () => {};
el._stopPolling = () => {};
el._watchSeen = () => {};
el._updatePendingStatus = () => {};
el._syncPicker = () => {};
el.shadowRoot = { querySelector: (s) => (s === '.thread' ? threadEl : (s === '.composer' ? {} : null)),
  querySelectorAll() { return []; } };
// The live reply's length stands in for its rendered height.
el._renderBubble = (text) => `<span data-len="${String(text || '').length}"></span>`;

const messages = Array.from({ length: 10 }, (_, i) => ({
  role: i % 2 ? 'ara' : 'user', text: 'm' + i, ts: `2026-12-12T10:${String(i).padStart(2, '0')}:00Z` }));
const at = (live) => ({ id: CID, title: 't', pending: true, pending_since: 'x', messages, live_text: live });
function show(t) { el._thread = t; el._partialUpdate(); }
const top = (ts) => threadEl.querySelectorAll().find((m) => m.getAttribute('data-ts') === ts).getBoundingClientRect().top;

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }

await ok('a reader far up does not move while the live reply grows and shrinks', () => {
  show(at('x'.repeat(100)));
  threadEl.scrollTop = 450;                // message 2 first in view
  const before = top(messages[2].ts);
  for (const n of [400, 900, 300, 1500, 50]) {
    const h0 = threadEl.scrollHeight;
    show(at('x'.repeat(n)));
    assert.notEqual(threadEl.scrollHeight, h0, 'the live reply changed height');
    assert.equal(threadEl.scrollTop, 450, `live reply of ${n}`);
    assert.equal(top(messages[2].ts), before);
  }
});

await ok('nor when the turn ends and the reply replaces the live text', () => {
  show({ id: CID, title: 't', pending: false, messages: [...messages,
    { role: 'ara', text: 'done', ts: '2026-12-12T11:00:00Z' }] });
  assert.equal(threadEl.scrollTop, 450);
});

await ok('a reader keeps their message in place when one above it changes height', () => {
  const longer = messages.map((m, i) => (i === 0 ? { ...m, text: 'm0 — and a good deal more' } : m));
  show(at('x'.repeat(100)));
  threadEl.scrollTop = 650;
  const before = top(messages[3].ts);
  show({ ...at('x'.repeat(300)), messages: longer });
  assert.equal(top(messages[3].ts), before);
  assert.notEqual(threadEl.scrollTop, 650, 'the thread scrolled by what grew above');
  show(at('x'.repeat(300)));                // and back
  assert.equal(top(messages[3].ts), before);
});

await ok('a reader whose message is gone stays where the thread was', () => {
  show(at('x'.repeat(100)));
  threadEl.scrollTop = 650;                  // message 3 is first in view
  show({ ...at('x'.repeat(100)), messages: messages.filter((_, i) => i !== 3) });
  assert.equal(threadEl.scrollTop, 650);
});

await ok('a reader inside the live reply stays where they are as it grows', () => {
  show(at('x'.repeat(900)));
  threadEl.scrollTop = 2100;                 // past the last message, in the reply
  show(at('x'.repeat(1400)));
  assert.equal(threadEl.scrollTop, 2100);
});

await ok('a message without a time is passed over for the next one in view', () => {
  const old = messages.map((m, i) => (i === 2 ? { ...m, ts: '' } : m));
  show({ ...at('x'.repeat(100)), messages: old });
  threadEl.scrollTop = 450;                  // the untimed message 2 is first in view
  const before = top(messages[3].ts);
  const longer = old.map((m, i) => (i === 0 ? { ...m, text: 'm0 — and a good deal more' } : m));
  show({ ...at('x'.repeat(100)), messages: longer });
  assert.equal(top(messages[3].ts), before);
});

await ok('a reader at the bottom follows the reply as it is written', () => {
  show(at('x'.repeat(100)));
  threadEl.scrollTop = threadEl.scrollHeight - threadEl.clientHeight;
  for (const n of [300, 800, 1200]) {
    show(at('x'.repeat(n)));
    assert.equal(threadEl.scrollTop, threadEl.scrollHeight, `follows to ${n}`);
  }
});

console.log(`${passed} live-reply scroll checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the live-reply scroll test needs it")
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
            print("FAIL: live-reply scroll test")
            return 1
    print("PASS: live-reply scroll test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
