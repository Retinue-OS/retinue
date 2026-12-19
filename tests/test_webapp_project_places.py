#!/usr/bin/env python3
"""Behavioural tests for Desk, Shelf and Bin on the project pages (issue #505):
webapp/components/projects.js and project-page.js.

Under Node with a scripted DOM and fetch:

- the home page's projects card (no `full`) reads GET /projects exactly as
  before — no query string — and renders the same two groups, "Your move"
  and "Waiting on others", whatever place fields the items now carry; no
  swipe rows, no Shelf box, no Bin button;
- the full page shows the Desk (the owner's move first, then an agent's),
  mixes the Shelf in only with the Shelf box ticked (asked for with
  ?shelf=1, remembered on the device), subdued and with its reason; the Bin
  button lists the Bin (?bin=1) with Restore and a two-tap Shred;
- every row swipes: right shelves a Desk row / takes a Shelf row back to
  the Desk, left bins it; a committed swipe posts /projects/place, re-places
  the row from the answer and offers Undo, which posts the `previous` back;
- a project's page says where it is and why ("On the Shelf — waiting on Anna
  Muster until …"), offers the moves that fit, and an agent's Bin proposal
  with Bin it / Keep it.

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

const registry = new Map();
class FakeShadow {
  constructor() { this.innerHTML = ''; this._l = new Map(); }
  addEventListener(t, f) { if (!this._l.has(t)) this._l.set(t, []); this._l.get(t).push(f); }
  // The Undo toast wires its button; nothing else here looks anything up.
  querySelector() { return { addEventListener() {} }; }
  querySelectorAll() { return []; }
}
class FakeElement {
  constructor() { this._attrs = new Map(); this._l = new Map(); this.shadowRoot = null; }
  attachShadow() { this.shadowRoot = new FakeShadow(); return this.shadowRoot; }
  addEventListener(t, f) { if (!this._l.has(t)) this._l.set(t, []); this._l.get(t).push(f); }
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
const toasts = [];
globalThis.document = {
  addEventListener() {}, removeEventListener() {},
  createElement: () => { const e = new FakeElement(); e.isConnected = true; return e; },
  querySelector() { return null; }, hidden: false, visibilityState: 'visible',
  body: { appendChild(el) { toasts.push(el); } },
};
globalThis.window = globalThis;
globalThis.location = { hash: '', pathname: '/', href: 'http://dash/', search: '' };
globalThis.addEventListener = () => {};
globalThis.removeEventListener = () => {};
globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
const ls = new Map();
globalThis.localStorage = { getItem: (k) => (ls.has(k) ? ls.get(k) : null), setItem: (k, v) => ls.set(k, String(v)), removeItem: (k) => ls.delete(k) };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', mediaDevices: null }, configurable: true });
globalThis.performance = globalThis.performance || { now: () => Date.now() };

const wire = [];
globalThis.fetch = (url, opts = {}) => new Promise((resolve) => {
  wire.push({ url, opts, answer: (body, status = 200) => resolve({ ok: status < 300, status, json: async () => body }) });
});
const settle = () => new Promise((r) => setTimeout(r, 0));

await import('./projects.js');
const Projects = registry.get('retinue-projects');
const OWNER = { actor_kind: 'owner' };
const item = (id, extra = {}) => ({ id: `urn:retinue:project:${id}`, title: id[0].toUpperCase() + id.slice(1), next: `Next for ${id}`, ...extra });
const data = (extra = {}) => ({
  generated: new Date().toISOString(),
  mine: [item('roof', { place: 'desk', shelf_reason: null, ...OWNER }),
         item('garden', { place: 'shelf', shelf_reason: 'shelved', until: null, ...OWNER })],
  waiting: [item('quote', { place: 'shelf', shelf_reason: 'waiting', until: '2099-01-03', waitingOn: 'Anna Muster', actor_kind: 'other' }),
            item('report', { place: 'desk', actor_kind: 'agent', waitingOn: 'Coach' })],
  ...extra,
});

async function mount(full) {
  wire.length = 0;
  const el = new Projects();
  if (full) el.setAttribute('full', '');
  el.connectedCallback();
  return el;
}

let passed = 0;
async function ok(name, fn) { await fn(); passed++; console.log('  ok  ' + name); }

await ok('the home card reads /projects as before and renders the same two groups', async () => {
  const card = await mount(false);
  assert.equal(wire.length, 1);
  assert.equal(wire[0].url, '/projects', 'no query string for the card');
  wire.shift().answer(data());
  await settle();
  const html = card.shadowRoot.innerHTML;
  // The card's own markup, as before: both groups, every row (place or not),
  // no swipe rows, no places controls.
  assert.ok(html.includes('<div class="group-label">Your move</div>'));
  assert.ok(html.includes('<div class="group-label">Waiting on others</div>'));
  for (const t of ['Roof', 'Garden', 'Quote', 'Report']) assert.ok(html.includes(`<span class="title">${t}</span>`), t);
  assert.ok(html.includes('<li class="mine"><a href="/project.html?id=urn%3Aretinue%3Aproject%3Aroof">'));
  assert.ok(html.includes('Waiting on Anna Muster'));
  assert.ok(!/class="swipe|data-shelf|data-binview|class="reason"/.test(html), 'nothing of the full page');
  assert.ok(html.includes('All projects &rarr;'));
  // The same markup as for a payload without any place fields.
  const bare = data();
  for (const g of ['mine', 'waiting']) bare[g] = bare[g].map(({ id, title, next, expected, waitingOn, since }) => ({ id, title, next, expected, waitingOn, since }));
  const again = await mount(false);
  wire.shift().answer(bare);
  await settle();
  assert.equal(again.shadowRoot.innerHTML.replace(/<time>.*?<\/time>/, ''), html.replace(/<time>.*?<\/time>/, ''),
    'the card renders exactly as for the old payload');
});

await ok('the full page: the Desk only, owner first, then an agent; the Shelf box off', async () => {
  ls.clear();
  const page = await mount(true);
  assert.equal(wire[0].url, '/projects');
  wire.shift().answer(data());
  await settle();
  const html = page.shadowRoot.innerHTML;
  assert.ok(html.includes('data-shelf') && !html.includes('data-shelf checked'), 'the Shelf box, unticked');
  assert.ok(html.includes('data-binview'));
  const ids = [...html.matchAll(/<li class="swipe [^"]*" data-id="([^"]+)"/g)].map((m) => m[1].split(':').pop());
  assert.deepEqual(ids, ['roof', 'report'], 'the Desk: the owner\'s move, then the agent\'s');
  assert.ok(html.includes('data-quick="shelve" data-quick-left="bin"'), 'right shelves, left bins');
  assert.ok(html.includes('With Coach'));
});

await ok('the Shelf box mixes the Shelf in, subdued, with its reasons, and is remembered', async () => {
  const page = await mount(true);
  wire.shift().answer(data());
  await settle();
  page.shadowRoot._l.get('change')[0]({ target: { matches: (s) => s === '[data-shelf]', checked: true } });
  assert.equal(ls.get('retinue.view.projects-shelf'), '1', 'kept on the device');
  assert.equal(wire[0].url, '/projects?shelf=1');
  wire.shift().answer(data({ shelf: [item('taxes', { place: 'shelf', shelf_reason: 'done', ...OWNER }),
                                     item('ring', { place: 'shelf', shelf_reason: 'paused', until: '2099-02-01', ...OWNER })] }));
  await settle();
  const html = page.shadowRoot.innerHTML;
  const ids = [...html.matchAll(/<li class="swipe ([a-z]+) [^"]*" data-id="([^"]+)"/g)].map((m) => `${m[1]}:${m[2].split(':').pop()}`);
  assert.deepEqual(ids, ['desk:roof', 'desk:report', 'shelf:garden', 'shelf:quote', 'shelf:ring', 'shelf:taxes']);
  assert.ok(html.includes('<span class="reason">Waiting on Anna Muster until 3 Jan 2099</span>'), html);
  assert.ok(html.includes('<span class="reason">Paused until 1 Feb 2099</span>'));
  assert.ok(html.includes('<span class="reason">Done</span>'));
  assert.ok(html.includes('<span class="reason">Shelved</span>'));
  assert.ok(html.includes('data-quick="desk" data-quick-left="bin"'), 'a Shelf row swipes back to the Desk');
  const again = await mount(true);
  assert.equal(wire[0].url, '/projects?shelf=1', 'the next visit asks for the Shelf at once');
  wire.length = 0;
});

await ok('a swipe right shelves, re-places the row, and Undo writes the previous back', async () => {
  ls.clear();
  const page = await mount(true);
  wire.shift().answer(data());
  await settle();
  page._place('urn:retinue:project:roof', 'shelve');
  assert.equal(wire.length, 1);
  assert.equal(wire[0].url, '/projects/place');
  assert.deepEqual(JSON.parse(wire[0].opts.body), { id: 'urn:retinue:project:roof', action: 'shelve' });
  wire.shift().answer({ id: 'urn:retinue:project:roof', place: 'shelf', shelf_reason: 'shelved', until: null,
                        actor_kind: 'owner', previous: { shelved_at: null, binned_at: null } });
  await settle();
  assert.ok(!page.shadowRoot.innerHTML.includes('urn:retinue:project:roof"'), 'off the Desk at once (Shelf box off)');
  const toast = toasts[toasts.length - 1].shadowRoot.innerHTML;
  assert.ok(toast.includes('Shelved · Roof') && toast.includes('Undo'), toast);
  assert.equal(wire[0].url, '/projects', 'the list is read again');
  wire.shift().answer(data());
  await settle();
  // Undo: the previous fields, back.
  page._place('urn:retinue:project:roof', 'shelve', null, { undo: { shelved_at: null, binned_at: null } });
  assert.deepEqual(JSON.parse(wire[0].opts.body),
    { id: 'urn:retinue:project:roof', action: 'undo', fields: { shelved_at: null, binned_at: null } });
  wire.shift().answer({ id: 'urn:retinue:project:roof', place: 'desk', previous: {} });
  await settle();
  wire.length = 0;
});

await ok('a refused move leaves the row and says why', async () => {
  // A notice waits for an Undo toast still up (swipe-rows.js): let it go.
  (await import('./swipe-rows.js')).dismissUndo();
  const page = await mount(true);
  wire.shift().answer(data());
  await settle();
  page._place('urn:retinue:project:roof', 'bin');
  wire.shift().answer({ error: 'cross-site request rejected' }, 403);
  await settle(); await settle();
  assert.ok(page.shadowRoot.innerHTML.includes('urn:retinue:project:roof"'), 'still on the Desk');
  const toast = toasts[toasts.length - 1].shadowRoot.innerHTML;
  assert.ok(toast.includes('Not changed: cross-site request rejected'), toast);
  wire.length = 0;
});

await ok('the Bin view: ?bin=1, Restore and a two-tap Shred that names the git history', async () => {
  const page = await mount(true);
  wire.shift().answer(data());
  await settle();
  page.shadowRoot._l.get('click')[1]({ target: { closest: (s) => (s === '[data-binview]' ? {} : null) } });
  assert.equal(wire[0].url, '/projects?bin=1');
  wire.shift().answer(data({ bin: [item('old', { place: 'bin', binned_at: '2026-12-02T08:00:00Z', shred_at: '2027-01-01T08:00:00Z', ...OWNER })] }));
  await settle();
  const html = page.shadowRoot.innerHTML;
  const ids = [...html.matchAll(/<li class="swipe [^"]*" data-id="([^"]+)"/g)].map((m) => m[1].split(':').pop());
  assert.deepEqual(ids, ['old'], 'only the Bin');
  assert.ok(html.includes('data-act="unbin"') && html.includes('data-act="delete"'));
  assert.ok(html.includes('data-confirm="Shred? Stays in git history"'));
  assert.ok(html.includes('data-quick="unbin">') && !html.includes('data-quick-left'), 'right restores; no left swipe');
  assert.ok(html.includes('In the Bin since'));
  page._place('urn:retinue:project:old', 'shred');
  assert.deepEqual(JSON.parse(wire[0].opts.body), { id: 'urn:retinue:project:old', action: 'shred' });
  wire.shift().answer({ id: 'urn:retinue:project:old', shredded: true, history: true });
  await settle();
  assert.ok(!page.shadowRoot.innerHTML.includes('urn:retinue:project:old"'));
  assert.ok(toasts[toasts.length - 1].shadowRoot.innerHTML.includes("git history"));
  wire.length = 0;
});

await ok('an agent\'s Bin proposal shows on the row', async () => {
  const page = await mount(true);
  wire.shift().answer(data({ mine: [item('roof', { place: 'desk', ...OWNER,
    bin_proposal: { reason: 'superseded', superseded_by: 'roof-2027', by: 'coach', note: 'Merged.' } })] }));
  await settle();
  assert.ok(page.shadowRoot.innerHTML.includes('Coach proposes the Bin: superseded by roof-2027 — Merged.'));
  wire.length = 0;
});

// ── The project's own page ───────────────────────────────────────────────────
await import('./project-page.js');
const Page = registry.get('retinue-project-page');
const fm = (extra = '') => `---\ntype: project\nid: quote\ntitle: Quote\ncurrent_actor: anna-muster\n${extra}---\nNotes\n`;
const pageWith = (place, extra = '') => {
  const p = new Page();
  p._item = { id: 'urn:retinue:project:quote', title: 'Quote', path: 'ops/projects/quote.md', markdown: fm(extra), place };
  p._id = p._item.id;
  return p;
};
const fields = (extra = '') => new Map([['binned_at', /binned_at: (.*)/.exec(extra)?.[1] || undefined]].filter(([, v]) => v));

const placeBtns = (html) => Object.fromEntries([...html.matchAll(/<button type="button" class="place-btn ([a-z]+)[^"]*"[^>]*>/g)]
  .map((m) => [m[1], { current: m[0].includes('aria-current="true"'), disabled: / disabled>$/.test(m[0]) }]));
await ok('the page says where the project is and why, with Desk · Shelf · Bin, the current one marked', async () => {
  const shelf = pageWith({ place: 'shelf', shelf_reason: 'waiting', until: '2099-01-03', waitingOn: 'Anna Muster' })._placeHtml(fields());
  assert.ok(shelf.includes('On the Shelf — waiting on Anna Muster until 3 Jan 2099'), shelf);
  assert.ok(shelf.includes('aria-label="Place of this project"'), shelf);
  let b = placeBtns(shelf);
  assert.deepEqual(Object.keys(b), ['desk', 'shelf', 'bin']);
  assert.ok(b.shelf.current && b.shelf.disabled && !b.desk.disabled && !b.bin.disabled, JSON.stringify(b));
  const desk = pageWith({ place: 'desk', shelf_reason: null })._placeHtml(fields());
  assert.ok(desk.includes('On the Desk'), desk);
  b = placeBtns(desk);
  assert.ok(b.desk.current && b.desk.disabled && !b.shelf.disabled && !b.bin.disabled);
  const done = pageWith({ place: 'shelf', shelf_reason: 'done' })._placeHtml(fields());
  assert.ok(done.includes('On the Shelf — done'), done);
  const bin = pageWith({ place: 'bin', binned_at: '2026-12-02T08:00:00Z', shred_at: '2027-01-01T08:00:00Z' })._placeHtml(fields());
  assert.ok(bin.includes('In the Bin since 2026-12-02') && bin.includes('data-place="shred"'), bin);
  b = placeBtns(bin);
  assert.ok(b.bin.current && !b.desk.disabled && !b.shelf.disabled, 'out of the Bin by Desk or Shelf');
  // An older gateway sends no place: binned_at decides, as before.
  const old = pageWith(undefined, 'binned_at: 2026-12-02\n')._placeHtml(fields('binned_at: 2026-12-02\n'));
  assert.ok(old.includes('In the Bin since 2026-12-02'), old);
  assert.ok(placeBtns(old).bin.current);
});

await ok('the place buttons send what /projects/place takes: desk, shelve, bin', async () => {
  for (const [place, action] of [['desk', 'desk'], ['shelf', 'shelve'], ['bin', 'bin']]) {
    const p = pageWith({ place: place === 'desk' ? 'shelf' : 'desk' });
    p.render = () => {};
    p.load = async () => {};
    const handlers = [];
    const btn = { disabled: false, getAttribute: (n) => (n === 'data-place-to' ? place : null),
      addEventListener: (t, f) => handlers.push(f) };
    const placebar = { querySelectorAll: (sel) => (sel === '[data-place-to]' ? [btn] : []) };
    p.shadowRoot = { querySelector: (sel) => (sel === '.placebar' ? placebar : null), querySelectorAll: () => [] };
    p._wire();
    assert.equal(handlers.length, 1, 'the page binds its place buttons');
    handlers[0]();
    assert.deepEqual(JSON.parse(wire[0].opts.body), { id: 'urn:retinue:project:quote', action });
    wire.shift().answer({ id: 'urn:retinue:project:quote', place });
    await new Promise((r) => setTimeout(r, 0));
  }
});

await ok('an agent\'s Bin proposal: Bin it / Keep it', async () => {
  const p = pageWith({ place: 'desk', bin_proposal: { reason: 'obsolete', note: 'The goal was dropped.', by: 'ara' } });
  const html = p._placeHtml(fields());
  assert.ok(html.includes('Ara proposes the Bin: no longer of use — The goal was dropped.'), html);
  assert.ok(html.includes('data-place="bin"') && html.includes('Bin it') && html.includes('data-place="keep"') && html.includes('Keep it'));
  p.render = () => {};
  p.load = async () => {};
  const done = p._place('keep');
  assert.deepEqual(JSON.parse(wire[0].opts.body), { id: 'urn:retinue:project:quote', action: 'keep' });
  wire.shift().answer({ id: 'urn:retinue:project:quote', place: 'desk' });
  await done;
});

await ok('a refusal on the page stays there, with the reason', async () => {
  const p = pageWith({ place: 'desk' });
  p.render = () => {};
  const done = p._place('shelve');
  wire.shift().answer({ error: 'the project file has no frontmatter' }, 409);
  await done;
  assert.equal(p._placeNote, 'Not changed: the project file has no frontmatter');
  assert.ok(p._placeHtml(fields()).includes('role="alert"'));
});

console.log(`${passed} checks passed`);
"""


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the project places webapp test needs it")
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
            print("FAIL: project places webapp test")
            return 1
    print("PASS: project places webapp test")
    return 0


if __name__ == "__main__":
    sys.exit(main())
