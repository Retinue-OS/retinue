#!/usr/bin/env python3
"""The home's attention list keeps its scroll position across a re-render
(webapp/components/attention.js).

Every render replaces the list's markup, its scroller included. A row swiped
done far down the list re-renders it, and so used to throw the list back to
its top: swiping several items one after the other meant scrolling back down
before each. This drives the real component in Chromium against a mocked
/attention, scrolls the list down, swipes three rows done one after the other
and checks the list stays where it was scrolled to.

Standalone like the rest of the suite. Needs `node` and Playwright (with its
Chromium); without them the test reports a skip and passes.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WEBAPP = os.path.join(HERE, "..", "webapp")

SCRIPT = r"""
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


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("SKIP: node is not installed; the attention scroll test needs it")
        return 0
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, text=True)
    if probe.returncode != 0:
        print("SKIP: Playwright is not installed; the attention scroll test needs it")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        script = os.path.join(tmp, "check.cjs")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(SCRIPT)
        proc = subprocess.run([node, script, os.path.abspath(WEBAPP)], capture_output=True, text=True,
                              timeout=120)
        sys.stdout.write(proc.stdout)
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr)
            print("FAIL: the attention list lost its scroll position on a swipe")
            return 1
    print("PASS: attention list keeps its scroll position")
    return 0


if __name__ == "__main__":
    sys.exit(main())
