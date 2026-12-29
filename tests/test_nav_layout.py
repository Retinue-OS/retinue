#!/usr/bin/env python3
"""Checks for the navigation row's layout (scripts/nav_layout.py).

What these pin down:

- the default order puts Contacts before News and Apps, with the home first;
- with nothing stored, nav.js is served as baked and the signature is empty,
  so an untouched deployment keeps its shell hash;
- a stored layout is completed: unknown ids and repeats are dropped, a tab the
  order does not name keeps its default place after its default predecessor,
  and at least one tab stays visible;
- the first visible tab is the default page;
- a write is partial (a key left out stays), reset brings the default back,
  and a non-list is refused;
- inject() writes the layout as JSON into nav.js's placeholder, only known
  ids, and the result is still a module nav.js's own arrangeTabs() reads
  (checked under Node when it is on PATH).

    python3 tests/test_nav_layout.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

_TMP = Path(tempfile.mkdtemp(prefix="nav-layout-test-"))
os.environ["RETINUE_NAV_FILE"] = str(_TMP / "nav.json")

import nav_layout as nl  # noqa: E402

NAV_JS = REPO_ROOT / "webapp" / "components" / "nav.js"
FULL = ["news", "contacts", "home", "conversations", "projects", "apps"]


def _clear():
    nl.write_setting(reset=True)


def test_default_order():
    _clear()
    st = nl.status()
    assert st["order"] == ["home", "conversations", "projects", "contacts", "news", "apps"]
    assert st["order"].index("contacts") < st["order"].index("news") < st["order"].index("apps")
    assert st["hidden"] == [] and st["default_page"] == "home" and st["customized"] is False
    assert nl.signature() == ""
    raw = NAV_JS.read_bytes()
    assert b"/*__NAV_LAYOUT__*/null" in raw, "nav.js carries the placeholder"
    assert nl.inject(raw) == raw, "the default leaves nav.js as baked"
    print("ok: default order, nav.js untouched")


def test_normalize():
    n = nl.normalize(["news", "bogus", "home", "news"], ["apps", "nope"])
    assert n["order"] == ["news", "apps", "home", "conversations", "projects", "contacts"]
    assert n["hidden"] == ["apps"]
    # A tab added by a later dashboard lands after its default predecessor.
    n = nl.normalize(["projects", "home", "conversations", "news", "apps"], [])
    assert n["order"] == ["projects", "contacts", "home", "conversations", "news", "apps"]
    every = list(nl.DEFAULT_ORDER)
    assert nl.normalize(every, every)["hidden"] == every[1:], "one tab always stays"
    assert nl.normalize("junk", 5) == nl.normalize(nl.DEFAULT_ORDER, [])
    print("ok: layouts are completed and kept valid")


def test_write_and_reset():
    _clear()
    st = nl.write_setting(order=["conversations", "home", "projects", "contacts", "news", "apps"])
    assert st["order"][:2] == ["conversations", "home"] and st["default_page"] == "conversations"
    assert st["customized"] is True and nl.signature() != ""
    st = nl.write_setting(hidden=["conversations", "apps"])
    assert st["order"][:2] == ["conversations", "home"], "order left alone"
    assert st["default_page"] == "home", "the first *visible* tab is the default"
    stored = json.loads(nl.settings_path().read_text())
    assert stored == {"order": st["order"], "hidden": ["conversations", "apps"]}
    for bad in ({"order": "home"}, {"hidden": {"a": 1}}):
        try:
            nl.write_setting(**bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad}")
    st = nl.write_setting(reset=True)
    assert not nl.settings_path().exists() and st["customized"] is False
    print("ok: partial writes, reset, refusal of non-lists")


def test_inject():
    _clear()
    nl.write_setting(order=FULL, hidden=["apps"])
    out = nl.inject(NAV_JS.read_bytes()).decode("utf-8")
    assert "/*__NAV_LAYOUT__*/" not in out
    assert 'const LAYOUT = {"order": ["news", "contacts", "home"' in out
    sig = nl.signature()
    nl.write_setting(hidden=[])
    assert nl.signature() != sig, "the signature moves with the layout"
    node = shutil.which("node")
    if node:
        nl.write_setting(order=FULL, hidden=["apps"])
        mod = _TMP / "nav.mjs"
        # nav.js imports base.js and shell.js next to it: copy it beside them.
        comp = _TMP / "components"
        shutil.copytree(NAV_JS.parent, comp, dirs_exist_ok=True)
        (comp / "nav.js").write_bytes(nl.inject(NAV_JS.read_bytes()))
        mod.write_text(
            "globalThis.HTMLElement = class {};\n"
            "globalThis.customElements = { define() {} };\n"
            "const nav = await import('./components/nav.js');\n"
            "console.log(JSON.stringify(nav.arrangeTabs().map((p) => p.id)));\n")
        res = subprocess.run([node, str(mod)], capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, res.stderr
        assert json.loads(res.stdout.strip().splitlines()[-1]) == \
            ["news", "contacts", "home", "conversations", "projects"], res.stdout
    _clear()
    print("ok: the layout reaches nav.js" + ("" if node else " (node not on PATH: module run skipped)"))


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
    shutil.rmtree(_TMP, ignore_errors=True)
