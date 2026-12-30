#!/usr/bin/env python3
"""The Bin on a conversation's own page can be undone, like a swipe in the
list (webapp/components/move-undo.js; docs/dashboard.md "Desk · Shelf · Bin
on every conversation"). Pins, under Node with a scripted DOM:

- offerMoveUndo on a page that stays shows the Undo toast and keeps
  nothing; on a page that leaves (here: false) it keeps the offer in
  sessionStorage and draws nothing — or, storage blocked, offers it there;
  Undo POSTs exactly the flags it was given back and reports the list row;
  a failed Undo shows a notice;
- adoptMoveUndo (the list the page left for) offers a kept offer within its
  window, and only once; an offer older than UNDO_MS is dropped unoffered;
- the thread page (conversation.js) and the chat page (chat-page.js) offer
  it on their Bin, and the Conversations list (chats.js) takes it up;
- the Bin stands apart from Desk and Shelf in PLACE_CSS.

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

class ToastRoot {
  constructor() { this.html = ''; this.button = null; }
  set innerHTML(h) {
    this.html = h;
    this.button = h && h.includes('<button') ? { l: [], addEventListener(t, f) { this.l.push(f); }, click() { this.l.forEach((f) => f()); } } : null;
  }
  get innerHTML() { return this.html; }
  querySelector(sel) {
    if (sel === 'button') return this.button;
    if (sel === '.toast') return this.html ? { addEventListener() {} } : null;
    return null;
  }
}
const roots = [];
globalThis.document = {
  visibilityState: 'visible', hidden: false,
  addEventListener() {}, removeEventListener() {},
  createElement() { return { isConnected: true, setAttribute() {}, attachShadow() { this.shadowRoot = new ToastRoot(); roots.push(this.shadowRoot); return this.shadowRoot; } }; },
  body: { appendChild() {} },
};
globalThis.window = { addEventListener() {} };
const mem = new Map();
globalThis.sessionStorage = {
  getItem: (k) => (mem.has(k) ? mem.get(k) : null),
  setItem: (k, v) => mem.set(k, String(v)),
  removeItem: (k) => mem.delete(k),
};
globalThis.HTMLElement = class {};
const posts = [];
globalThis.fetch = async (url, init) => { posts.push({ url, body: JSON.parse(init.body) }); return { ok: true, json: async () => ({}) }; };
const tick = () => new Promise((r) => setTimeout(r, 0));

const { offerMoveUndo, adoptMoveUndo, MOVE_UNDO_KEY } = await import('./move-undo.js');
const { dismissUndo, UNDO_MS } = await import('./swipe-rows.js');
const { PLACE_CSS } = await import('./place-buttons.js');
const root = () => roots[roots.length - 1];
let n = 0;
const ok = async (name, fn) => { await fn(); n += 1; console.log('  ok ', name); };

const before = { archived: false, muted: false, binned: false, starred: true };

await ok('a page that stays offers Undo at once and keeps nothing', async () => {
  offerMoveUndo({ url: '/conversations/abc/flags', before, text: 'Moved to the Bin · Plan' });
  assert.ok(root().html.includes('Moved to the Bin · Plan'));
  assert.ok(root().button, 'an Undo button');
  assert.ok(!mem.has(MOVE_UNDO_KEY), 'no second offer for another page');
});

await ok('its Undo writes the flags back and reports the row', async () => {
  let done = null;
  offerMoveUndo({ url: '/chats/x%40y/flags', before, row: 'x@y', text: 'Moved to the Bin · Mara' }, (ok, row) => { done = [ok, row]; });
  root().button.click();
  await tick();
  assert.deepEqual(posts.pop(), { url: '/chats/x%40y/flags', body: before });
  assert.deepEqual(done, [true, 'x@y']);
});

await ok('a page that leaves keeps it for its list, which offers it once', async () => {
  dismissUndo();
  const shown = root().html;
  assert.equal(offerMoveUndo({ url: '/conversations/abc/flags', before, row: 'ara:abc', text: 'Moved to the Bin · Leaving', here: false }), true);
  assert.equal(root().html, shown, 'no toast on the page that leaves');
  let got = null;
  assert.equal(adoptMoveUndo((ok, row) => { got = [ok, row]; }), true);
  assert.ok(root().html.includes('Leaving'));
  assert.equal(adoptMoveUndo(), false, 'only once');
  root().button.click();
  await tick();
  assert.deepEqual(posts.pop(), { url: '/conversations/abc/flags', body: before });
  assert.deepEqual(got, [true, 'ara:abc']);
});

await ok('a failed Undo says so', async () => {
  const realFetch = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: false, status: 403 });
  let got = null;
  offerMoveUndo({ url: '/chats/m/flags', before, text: 'Moved to the Bin · M' }, (ok) => { got = ok; });
  root().button.click();
  await tick(); await tick();
  globalThis.fetch = realFetch;
  assert.equal(got, false);
  assert.ok(/Not restored/.test(root().html), 'a notice');
  dismissUndo();
});

await ok('storage blocked: the page that leaves offers it itself', async () => {
  const real = globalThis.sessionStorage;
  globalThis.sessionStorage = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); }, removeItem() {} };
  assert.equal(offerMoveUndo({ url: '/chats/m/flags', before, text: 'Moved to the Bin · Blocked', here: false }), false);
  globalThis.sessionStorage = real;
  assert.ok(root().html.includes('Blocked'));
  dismissUndo();
});

await ok('an offer past its window is not offered', async () => {
  mem.set(MOVE_UNDO_KEY, JSON.stringify({ url: '/conversations/abc/flags', before, text: 'x', at: Date.now() - UNDO_MS - 1 }));
  assert.equal(adoptMoveUndo(), false);
  assert.ok(!mem.has(MOVE_UNDO_KEY));
});

await ok('the Bin stands apart from Desk and Shelf', async () => {
  assert.match(PLACE_CSS, /\.place-btn\.bin \{[^}]*margin-left/);
});

console.log(`${n} move-undo checks passed`);
process.exit(0);
"""


def main() -> int:
    checks = {
        "conversation.js": ["offerMoveUndo(", "from './move-undo.js'"],
        "chat-page.js": ["offerMoveUndo(", "from './move-undo.js'"],
        "chats.js": ["adoptMoveUndo(", "from './move-undo.js'"],
    }
    for name, needles in checks.items():
        with open(os.path.join(COMPONENTS, name), encoding="utf-8") as fh:
            src = fh.read()
        for needle in needles:
            if needle not in src:
                print(f"FAIL: {name} lacks {needle!r}")
                return 1
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the move-undo test needs it")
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
            print("FAIL: move-undo test")
            return 1
    print("PASS: move-undo test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
