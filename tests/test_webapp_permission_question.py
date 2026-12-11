#!/usr/bin/env python3
"""Behavioural tests for a running turn's question and live reply in a thread
(webapp/components/conversation.js; docs/dashboard.md, "Turns over ACP").

A turn over ACP may stop to ask before a tool call, and shows its reply while
it is written. These checks pin, under Node with a scripted DOM:

- a pending thread with `live_text` shows that text as Ara's bubble above the
  status line; one without shows the status alone, as before;
- a `permission` shows the tool and the detail in full, escaped, with Allow
  once and Deny — and "Allow <tool> in this thread" only where the gateway
  offers a thread rule;
- a new question or more live text changes the thread's signature, so a poll
  redraws it;
- an answer is posted once to /conversations/<id>/permission with the
  question's id, and the buttons are disabled meanwhile; a failed post
  enables them again.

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
let failNext = false;
globalThis.fetch = (url, init = {}) => {
  if (init.method === 'POST' && String(url).endsWith('/permission')) {
    posts.push({ url: String(url), body: JSON.parse(init.body) });
    if (failNext) { failNext = false; return Promise.reject(new Error('offline')); }
    return Promise.resolve({ ok: true, status: 200, json: async () => ({ status: 'ok' }) });
  }
  return new Promise(() => {});
};

await import('./conversation.js');
const Conv = registry.get('retinue-conversation');
assert.ok(Conv, 'the element registered itself');
const el = new Conv();
const CID = 'c'.repeat(32);
el._id = CID;
el._partialUpdate = () => {};
el._poll = () => {};
el._stopPolling = () => {};

const base = { id: CID, title: 't', pending: true, pending_since: new Date().toISOString(),
  messages: [{ role: 'user', text: 'look it up', ts: '2026-12-10T10:00:00Z' }] };
const Q = { id: 'q'.repeat(32), tool: 'WebSearch', title: 'Search "x"', reason: 'to answer you',
  detail: 'weather <b>in</b> Bern', thread_rule: true };

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }

await ok('a pending thread shows the status alone, or the reply so far above it', () => {
  const plain = el._messagesHtml(base);
  assert.ok(plain.includes('pending-msg') && !plain.includes('live-msg'), plain);
  assert.ok(plain.includes('pending-help'));
  const live = el._messagesHtml({ ...base, live_text: 'So far so good' });
  assert.ok(live.indexOf('live-msg') < live.indexOf('pending-msg') && live.indexOf('live-msg') > 0, live);
  assert.ok(live.includes('So far so good'));
  // Nothing of a finished turn's leftovers on a thread that is not pending.
  assert.ok(!el._messagesHtml({ ...base, pending: false, live_text: 'x' }).includes('live-msg'));
});

await ok('a question shows the tool and the detail, escaped, with its answers', () => {
  const html = el._messagesHtml({ ...base, permission: Q });
  assert.ok(html.includes('<b>WebSearch</b>'), html);
  assert.ok(html.includes('weather &lt;b&gt;in&lt;/b&gt; Bern'), 'the detail is text, never markup');
  assert.ok(html.includes('to answer you'));
  const answers = [...html.matchAll(/data-permission="([a-z_]+)"/g)].map((m) => m[1]);
  assert.deepEqual(answers, ['allow', 'allow_thread', 'deny']);
  assert.ok(html.includes('Allow WebSearch in this thread'));
  assert.ok(!html.includes('pending-help'), 'the question replaces the waiting hint');
  const shell = el._messagesHtml({ ...base, permission: { ...Q, tool: 'Bash', thread_rule: false } });
  assert.deepEqual([...shell.matchAll(/data-permission="([a-z_]+)"/g)].map((m) => m[1]), ['allow', 'deny']);
});

await ok('a question or more live text changes the signature a poll compares', () => {
  const a = el._signature(base);
  assert.notEqual(a, el._signature({ ...base, permission: Q }));
  assert.notEqual(a, el._signature({ ...base, live_text: 'So' }));
  assert.notEqual(el._signature({ ...base, live_text: 'So' }), el._signature({ ...base, live_text: 'So far' }));
});

await ok('an answer is posted once, with the question id; the buttons wait meanwhile', async () => {
  el._thread = { ...base, permission: Q };
  const first = el._answerPermission('allow_thread');
  assert.ok(el._messagesHtml(el._thread).includes('disabled'), 'disabled while the answer is out');
  el._answerPermission('deny');            // a second tap changes nothing
  await first;
  assert.deepEqual(posts, [{ url: `/conversations/${CID}/permission`,
    body: { id: Q.id, decision: 'allow_thread' } }]);
});

await ok('a post that failed enables the buttons again', async () => {
  posts.length = 0;
  el._permissionSent = null;
  failNext = true;
  await el._answerPermission('allow');
  assert.equal(posts.length, 1);
  assert.ok(!el._messagesHtml(el._thread).includes('disabled'));
  await el._answerPermission('allow');
  assert.equal(posts.length, 2);
});

console.log(`${passed} permission question checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the permission question test needs it")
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
            print("FAIL: permission question test")
            return 1
    print("PASS: permission question test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
