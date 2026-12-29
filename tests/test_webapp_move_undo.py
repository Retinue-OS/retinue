#!/usr/bin/env python3
"""The Bin on a conversation's own page can be undone, like a swipe in the
list (webapp/components/move-undo.js; docs/dashboard.md "Desk · Shelf · Bin
on every conversation"). Pins, under Node with a scripted DOM:

- offerMoveUndo shows the Undo toast at once and keeps the offer in
  sessionStorage; its Undo POSTs exactly the flags it was given back to the
  item's flags URL and forgets the offer;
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

await ok('the page offers Undo at once and keeps it for its list', async () => {
  offerMoveUndo({ url: '/conversations/abc/flags', before, text: 'Moved to the Bin · Plan' });
  assert.ok(root().html.includes('Moved to the Bin · Plan'));
  assert.ok(root().button, 'an Undo button');
  assert.ok(mem.has(MOVE_UNDO_KEY));
});

await ok('its Undo writes the flags back and forgets the offer', async () => {
  let done = null;
  offerMoveUndo({ url: '/chats/x%40y/flags', before, text: 'Moved to the Bin · Mara' }, (r) => { done = r; });
  root().button.click();
  await tick();
  assert.deepEqual(posts.pop(), { url: '/chats/x%40y/flags', body: before });
  assert.equal(done, true);
  assert.ok(!mem.has(MOVE_UNDO_KEY));
});

await ok('the list takes up a kept offer once, and its Undo puts it back', async () => {
  offerMoveUndo({ url: '/conversations/abc/flags', before, text: 'Moved to the Bin · Plan' });
  dismissUndo(); // the page left
  let reloaded = 0;
  assert.equal(adoptMoveUndo(() => { reloaded += 1; }), true);
  assert.ok(root().html.includes('Moved to the Bin · Plan'));
  assert.equal(adoptMoveUndo(), false, 'only once');
  root().button.click();
  await tick();
  assert.deepEqual(posts.pop(), { url: '/conversations/abc/flags', body: before });
  assert.equal(reloaded, 1);
});

await ok('a page that leaves at once only keeps it for its list', async () => {
  dismissUndo();
  const shown = roots.length ? root().html : '';
  offerMoveUndo({ url: '/chats/m/flags', before, text: 'Moved to the Bin · Leaving', here: false });
  assert.equal(roots.length ? root().html : '', shown, 'no toast here');
  assert.equal(adoptMoveUndo(), true);
  assert.ok(root().html.includes('Leaving'));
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
