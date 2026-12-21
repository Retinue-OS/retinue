#!/usr/bin/env python3
"""Behavioural tests for the rules component (webapp/components/chat-rules.js,
docs/chat-rules.md), driven under Node with a scripted DOM and fetch. Pins:

  * the pure helpers: a form's request body per kind (and what is missing),
    which kinds are guarded, which rules concern a contact, a rule in words;
  * the list: every rule with its moved count, Remove, and "Restore what it
    moved" only where it moved something; Remove and Restore post to the
    rule's endpoints and reload;
  * the form: Create is disabled until a preview of the rule as it stands;
    the preview shows the count and examples, and for a subject rule the
    conversations with people apart, with an "include them" checkbox that
    Create sends as include_protected; changing the value asks for a new
    preview; Create sends `apply`;
  * text in the rules and previews is escaped;
  * on a contact card: only that person's rules, no Restore, and "Bin
    everything from them" opens a contact rule and previews it at once;
  * every text field takes dictation or says why not.

Standalone. Needs `node` on PATH; without it the test reports a skip.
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

const registry = new Map();
class FakeShadow {
  constructor() { this.innerHTML = ''; this.activeElement = null; }
  addEventListener() {}
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
class FakeElement {
  constructor() { this.shadowRoot = null; this._attrs = {}; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener() {}
  removeEventListener() {}
  getAttribute(n) { return n in this._attrs ? this._attrs[n] : null; }
  setAttribute(n, v) { this._attrs[n] = String(v); }
}
globalThis.HTMLElement = FakeElement;
globalThis.customElements = { define: (n, c) => registry.set(n, c), get: (n) => registry.get(n) };
globalThis.document = { addEventListener() {}, removeEventListener() {} };
globalThis.window = globalThis;
globalThis.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };

const wire = [];
globalThis.fetch = (url, init = {}) => new Promise((resolve) => {
  wire.push({
    url: String(url), method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null,
    answer: (doc, status = 200) => resolve({ ok: status < 400, status, json: async () => doc }),
  });
});
const settle = () => new Promise((r) => setTimeout(r, 0));
const take = (pred, what) => {
  const i = wire.findIndex(pred);
  assert.ok(i >= 0, `expected ${what} on the wire, saw ${JSON.stringify(wire.map((w) => [w.method, w.url]))}`);
  return wire.splice(i, 1)[0];
};

const { ruleBody, guardedKind, rulesForContact, describeRule, KINDS } = await import('./chat-rules.js');
const Rules = registry.get('retinue-chat-rules');
assert.ok(Rules, 'the element registered itself');

let passed = 0;
async function ok(name, fn) { await fn(); passed += 1; console.log('  ok  ' + name); }

const target = (attrs, value = '', checked = false) => ({
  value, checked, closest: () => ({ value, checked, getAttribute: (n) => (n in attrs ? attrs[n] : null) }),
});
const click = (el, act, extra = {}) => el._onClick({ target: target({ 'data-act': act, ...extra }) });
const type = (el, set, value) => el._onInput({ type: 'input', target: target({ 'data-set': set }, value) });
const tick = (el, set, checked) => el._onInput({ type: 'change', target: target({ 'data-set': set }, '', checked) });
const html = (el) => el.shadowRoot.innerHTML;

const RULES = () => ({ rules: [
  { id: 'r-000000000001', match: { sender: 'news@example.org' }, target: 'bin', include_protected: false,
    created_at: '2026-11-01T00:00:00Z', moved: 3, describe: 'everything from news@example.org → the Bin' },
  { id: 'r-000000000002', match: { subject: '<b>promo</b>' }, target: 'shelf', include_protected: false,
    created_at: '2026-11-02T00:00:00Z', moved: 0 },
  { id: 'r-000000000003', match: { contact: 'anna', messengers: false }, target: 'shelf', moved: 1,
    describe: 'everything from contact anna (mail) → the Shelf' },
] });

async function mount(attrs = {}) {
  wire.length = 0;
  const el = new Rules();
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.connectedCallback();
  take((w) => w.url === '/chats/rules' && w.method === 'GET', 'GET /chats/rules').answer(RULES());
  await settle();
  return el;
}

await ok('helpers', async () => {
  assert.equal(KINDS.length, 5);
  assert.deepEqual(ruleBody({ kind: 'sender', sender: ' a@b.org ', target: 'bin' }).body,
    { match: { sender: 'a@b.org' }, target: 'bin', include_protected: false });
  assert.deepEqual(ruleBody({ kind: 'contact', contact: 'x', messengers: true, target: 'shelf', includeProtected: true, note: ' hi ' }).body,
    { match: { contact: 'x', messengers: true }, target: 'shelf', include_protected: true, note: 'hi' });
  assert.deepEqual(ruleBody({ kind: 'sender_subject', sender: 'a@b.org', subject: 'Rechnung', target: 'bin' }).body.match,
    { sender: 'a@b.org', subject: 'Rechnung' });
  assert.ok(ruleBody({ kind: 'sender_subject', sender: 'a@b.org', target: 'bin' }).error);
  assert.ok(ruleBody({ kind: 'domain', domain: '', target: 'bin' }).error);
  assert.ok(ruleBody({ kind: 'sender', sender: 'a@b.org', target: 'desk' }).error);
  assert.ok(ruleBody({ kind: 'regex', target: 'bin' }).error);
  assert.ok(guardedKind('subject') && guardedKind('domain') && !guardedKind('sender') && !guardedKind('contact'));
  const rs = RULES().rules;
  assert.deepEqual(rulesForContact(rs, 'anna', []).map((r) => r.id), ['r-000000000003']);
  assert.deepEqual(rulesForContact(rs, 'bob', ['News@Example.org']).map((r) => r.id), ['r-000000000001']);
  assert.match(describeRule(rs[1]), /promo.*the Shelf/);
});

await ok('the list, remove and restore', async () => {
  const el = await mount();
  const h = html(el);
  assert.match(h, /Rules · 3/);
  assert.match(h, /everything from news@example\.org → the Bin/);
  assert.match(h, /3 moved/);
  assert.ok(!h.includes('<b>promo</b>') && h.includes('&lt;b&gt;promo&lt;/b&gt;'), 'escaped');
  // Restore only where something was moved.
  assert.ok(h.includes('data-act="restore" data-id="r-000000000001"'));
  assert.ok(!h.includes('data-act="restore" data-id="r-000000000002"'));
  click(el, 'restore', { 'data-id': 'r-000000000001' });
  const r = take((w) => w.url === '/chats/rules/r-000000000001/restore' && w.method === 'POST', 'restore');
  r.answer({ id: 'r-000000000001', restored: 3, chats: [] });
  await settle();
  take((w) => w.url === '/chats/rules', 'reload').answer(RULES());
  await settle(); await settle();
  assert.match(html(el), /3 conversations back on the Desk/);
  click(el, 'remove', { 'data-id': 'r-000000000002' });
  take((w) => w.url === '/chats/rules/r-000000000002/delete' && w.method === 'POST', 'delete').answer({ removed: 'r-000000000002' });
  await settle();
  take((w) => w.url === '/chats/rules', 'reload').answer(RULES());
  await settle(); await settle();
  assert.match(html(el), /nothing was moved back/);
});

await ok('the form: preview before create, protected apart, include them', async () => {
  const el = await mount();
  click(el, 'new');
  assert.match(html(el), /data-act="create"[^>]*disabled/, 'no create before a preview');
  type(el, 'kind', 'subject');
  el._onInput({ type: 'change', target: target({ 'data-set': 'kind' }, 'subject') });
  assert.match(html(el), /data-dictate-field="chat-rule-subject"/);
  type(el, 'subject', 'Weekly digest');
  click(el, 'preview');
  const p = take((w) => w.url === '/chats/rules/preview', 'preview');
  assert.deepEqual(p.body, { match: { subject: 'Weekly digest' }, target: 'bin', include_protected: false });
  p.answer({ count: 2, examples: [{ id: 'email:a', name: 'Your <i>weekly</i> digest', last: { text: 'hi', sender_name: 'News' } },
    { id: 'email:b', name: 'Weekly digest #2', last: {} }], protected_count: 1,
    protected_examples: [{ id: 'email:c', name: 'Anna’s weekly digest', last: {} }], guarded: true, starred_count: 1 });
  await settle();
  let h = html(el);
  assert.match(h, /2 conversations on the Desk or the Shelf match now/);
  assert.ok(h.includes('Your &lt;i&gt;weekly&lt;/i&gt; digest'), 'escaped example');
  assert.ok(!h.includes('matched '), 'a subject rule matches by no address');
  assert.match(h, /1 more is a conversation with people/);
  assert.match(h, /data-set="include"/);
  assert.match(h, /1 starred stays/);
  assert.ok(!/data-act="create"[^>]*disabled/.test(h), 'create once previewed');
  tick(el, 'include', true);
  click(el, 'create');
  const c = take((w) => w.url === '/chats/rules' && w.method === 'POST', 'create');
  assert.deepEqual(c.body, { match: { subject: 'Weekly digest' }, target: 'bin', include_protected: true, apply: true });
  c.answer({ rule: { id: 'r-000000000009' }, moved: 3 });
  await settle();
  take((w) => w.url === '/chats/rules', 'reload').answer(RULES());
  await settle(); await settle();
  assert.match(html(el), /Rule made; 3 conversations moved/);
});

await ok('a changed value needs a new preview; refusals are shown', async () => {
  const el = await mount();
  click(el, 'new');
  type(el, 'sender', 'a@example.org');
  click(el, 'target', { 'data-v': 'shelf' });
  click(el, 'preview');
  take((w) => w.url === '/chats/rules/preview', 'preview').answer({ count: 0, examples: [], protected_count: 0, protected_examples: [] });
  await settle();
  type(el, 'sender', 'b@example.org');
  click(el, 'create');
  const again = take((w) => w.url === '/chats/rules/preview', 'a fresh preview, not a create');
  assert.equal(again.body.match.sender, 'b@example.org');
  assert.equal(again.body.target, 'shelf');
  again.answer({ error: 'not a sender address or handle' }, 400);
  await settle();
  assert.match(html(el), /No preview \(not a sender address or handle\)/);
  assert.ok(!wire.some((w) => w.url === '/chats/rules' && w.method === 'POST'), 'nothing created');
});

await ok('on a contact card', async () => {
  const el = await mount({ contact: 'anna', 'contact-name': 'Anna <Muster>' });
  el.handles = ['news@example.org'];
  let h = html(el);
  assert.ok(h.includes('everything from contact anna'));
  assert.ok(h.includes('everything from news@example.org'), 'a sender rule on one of their handles');
  assert.ok(!h.includes('promo'), 'other rules are not shown');
  assert.ok(!h.includes('data-act="restore"'), 'read-only but Remove');
  assert.match(h, /Bin everything from them/);
  click(el, 'from-contact', { 'data-v': 'bin' });
  const p = take((w) => w.url === '/chats/rules/preview', 'a preview at once');
  assert.deepEqual(p.body, { match: { contact: 'anna', messengers: false }, target: 'bin', include_protected: false });
  p.answer({ count: 4, examples: [{ id: 'email:x', name: 'Invoice', last: {}, matched: 'anna@example.org' }],
    protected_count: 0, protected_examples: [] });
  await settle();
  h = html(el);
  assert.match(h, /4 conversations/);
  assert.ok(h.includes('matched anna@example.org'), 'the example says which address matched');
  assert.ok(h.includes('Anna &lt;Muster&gt;'), 'the name, escaped');
  assert.ok(!h.includes('data-set="kind"'), 'the kind is the contact');
  // Re-connecting (the card re-slots it) does not fetch again.
  wire.length = 0;
  el.connectedCallback();
  assert.equal(wire.length, 0);
});

console.log(`${passed} checks passed`);
process.exit(0);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the rules component test needs it")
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
            print("FAIL: rules component test")
            return 1
    print("PASS: rules component test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
