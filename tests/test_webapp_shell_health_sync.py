#!/usr/bin/env python3
"""The page's side of the per-message health sync (webapp/components/shell.js,
RetinueShell/8): outside the shell, or in an older one, nothing is asked and
nothing sent; a started sync yields an id for the message and is kept in
sessionStorage; a skipped one yields none; a final `health-sync` event for a
pending id is relayed to POST /shell-health-sync/<id> once (retried while the
gateway does not know the id yet), then dropped; events for other ids, and
`started`, are not relayed. And the send paths put the id in the message.

Standalone like the rest of the suite. Needs `node` on PATH; without it the
behaviour part reports a skip and passes.

    python3 tests/test_webapp_shell_health_sync.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENTS = os.path.join(HERE, "..", "webapp", "components")

HARNESS = r"""
import assert from 'node:assert/strict';

const target = new EventTarget();
globalThis.window = globalThis;
globalThis.addEventListener = target.addEventListener.bind(target);
globalThis.removeEventListener = target.removeEventListener.bind(target);
globalThis.dispatchEvent = target.dispatchEvent.bind(target);
const store = new Map();
globalThis.sessionStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => { store.set(k, String(v)); },
  removeItem: (k) => { store.delete(k); },
};
const posted = [];
let answer = () => ({ ok: true, status: 200 });
globalThis.fetch = async (url, opts) => { posted.push([url, JSON.parse(opts.body)]); return answer(); };

const shell = await import('./shell.js');
const KEY = 'retinue.shellHealthSync.pending';
const pending = () => JSON.parse(store.get(KEY) || '{}');
const fire = (detail) => dispatchEvent(new CustomEvent('retinue-shell', { detail: { type: 'health-sync', ...detail } }));
const settle = () => new Promise((r) => setTimeout(r, 5));

// No shell, an older shell: nothing.
assert.equal(shell.requestMessageHealthSync(), null);
globalThis.RetinueShell = { healthSync() {} };
assert.equal(shell.canHealthSyncForMessage(), false);
assert.equal(shell.requestMessageHealthSync(), null);
assert.equal(store.size, 0);

// A shell that starts it.
const calls = [];
let reply = 'started';
globalThis.RetinueShell = { healthSyncForMessage(opts) { calls.push(JSON.parse(opts)); return reply; } };
const id = shell.requestMessageHealthSync();
assert.ok(/^[A-Za-z0-9._:-]{1,64}$/.test(id), id);
assert.deepEqual(calls, [{ id }]);
assert.ok(id in pending());

// Skipped, or a call that throws: no id, nothing kept.
reply = 'skipped:disabled';
assert.equal(shell.requestMessageHealthSync(), null);
globalThis.RetinueShell.healthSyncForMessage = () => { throw new Error('x'); };
assert.equal(shell.requestMessageHealthSync(), null);
assert.deepEqual(Object.keys(pending()), [id]);

// `started` and other ids are not relayed.
fire({ state: 'started', id });
fire({ state: 'done', count: 3, id: 'someone-else' });
fire({ state: 'done', count: 3 });
await settle();
assert.deepEqual(posted, []);

// The final event is relayed once, then dropped.
fire({ state: 'done', count: 3, id });
await settle();
assert.deepEqual(posted, [[`/shell-health-sync/${id}`, { state: 'done', count: 3 }]]);
assert.ok(!(id in pending()));
fire({ state: 'done', count: 3, id });
await settle();
assert.equal(posted.length, 1);

// A 404 (the message is not at the gateway yet) is tried again.
posted.length = 0;
store.set(KEY, JSON.stringify({ 'hs-2': Date.now() }));
let n = 0;
answer = () => (++n < 3 ? { ok: false, status: 404 } : { ok: true, status: 200 });
const waits = [];
const ok = await shell.relayHealthSync({ type: 'health-sync', state: 'skipped', reason: 'no-permission', id: 'hs-2' },
  globalThis.fetch, async (ms) => { waits.push(ms); });
assert.equal(ok, true);
assert.equal(posted.length, 3);
assert.deepEqual(posted[0], ['/shell-health-sync/hs-2', { state: 'skipped', reason: 'no-permission' }]);
assert.deepEqual(waits, [1000, 3000]);
assert.equal(store.get(KEY), undefined);

// An error outcome carries its error; an old pending entry expires.
posted.length = 0;
answer = () => ({ ok: true, status: 200 });
store.set(KEY, JSON.stringify({ 'hs-3': Date.now(), 'hs-old': Date.now() - 11 * 60 * 1000 }));
assert.equal(await shell.relayHealthSync({ type: 'health-sync', state: 'error', error: 'timeout', id: 'hs-3' }), true);
assert.deepEqual(posted, [['/shell-health-sync/hs-3', { state: 'error', error: 'timeout' }]]);
assert.equal(await shell.relayHealthSync({ type: 'health-sync', state: 'done', id: 'hs-old' }), false);
console.log('shell health-sync checks passed');
"""


def check_send_paths() -> None:
    """Both message posts that start a turn ask for the sync and send its id."""
    for name, marker in (("conversation.js", "async function sendMessage("),
                         ("project-page.js", "async _sendCommand(")):
        with open(os.path.join(COMPONENTS, name), encoding="utf-8") as fh:
            src = fh.read()
        assert "requestMessageHealthSync" in src.split(marker, 1)[0], f"{name}: not imported"
        body = src.split(marker, 1)[1][:3000]
        assert re.search(r"const sync = requestMessageHealthSync\(\);\s*"
                         r"if \(sync\) body\.shell_health_sync = \{ id: sync \};", body), name
    print("ok: the send paths put the sync's id in the message")


def main() -> int:
    check_send_paths()
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the shell health-sync behaviour test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(os.path.join(COMPONENTS, "shell.js"), os.path.join(tmp, "shell.js"))
        with open(os.path.join(tmp, "package.json"), "w", encoding="utf-8") as fh:
            fh.write('{"type":"module"}')
        with open(os.path.join(tmp, "harness.mjs"), "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        proc = subprocess.run([node, "harness.mjs"], cwd=tmp, capture_output=True, text=True)
    sys.stdout.write(proc.stdout)
    if proc.returncode != 0:
        sys.stdout.write(proc.stderr)
        print("FAIL: shell health-sync behaviour")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
