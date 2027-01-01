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
- the gateway serves the home at `/zen` as at `/`, serves nav.js with the
  layout in it, and refuses a cross-site POST /nav-layout (and /instance);
- root.js, before any module of the home: as baked (Zen first) it moves
  nothing; with another tab first the gateway writes that tab into it, a
  bare `/` goes there, a link to a thread to conversations.html, any other
  deep link to `/zen` intact, and the page is marked
  as being left so the home's modules act on nothing (run under Node);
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


def _load_gateway():
    import importlib.util
    import types
    tmp = _TMP / "gw"
    for name, sub in (("CONVERSATIONS_DIR", "convs"), ("CONVERSATION_DIR", "convlog"),
                      ("CHAMBERS_DIR", "chambers"), ("WEB_GATEWAY_STATE", "state.json"),
                      ("RETINUE_INSTANCE_FILE", "instance.json")):
        os.environ[name] = str(tmp / sub)
    os.environ["WEBAPP_DIR"] = str(REPO_ROOT / "webapp")
    (tmp / "chambers").mkdir(parents=True, exist_ok=True)
    if "markdown_it" not in sys.modules:
        try:
            import markdown_it  # noqa: F401
        except ImportError:
            stub = types.ModuleType("markdown_it")
            stub.MarkdownIt = object
            sys.modules["markdown_it"] = stub
    spec = importlib.util.spec_from_file_location("web_gateway_nav_layout_under_test",
                                                  REPO_ROOT / "scripts" / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _handler(gw, path, method="GET", headers=None, body=b""):
    import io
    out = {"status": None, "headers": {}}
    h = object.__new__(gw.Handler)
    h.path, h.command = path, method
    h.headers = {"Content-Length": str(len(body)), **(headers or {})}
    h.rfile, h.wfile = io.BytesIO(body), io.BytesIO()
    h.send_response = lambda code, message=None: out.__setitem__("status", code)
    h.send_header = lambda name, value: out["headers"].__setitem__(name, value)
    h.end_headers = lambda: None
    return h, out


def test_gateway():
    _clear()
    gw = _load_gateway()
    pages = {}
    for path in ("/", "/zen"):
        h, out = _handler(gw, path)
        assert h._maybe_serve_dashboard(), f"{path} not served"
        assert out["status"] == 200
        pages[path] = h.wfile.getvalue()
    assert pages["/"] == pages["/zen"], "/zen is the home page"
    nl.write_setting(order=FULL, hidden=["apps"])
    h, out = _handler(gw, "/components/nav.js")
    assert h._maybe_serve_dashboard()
    assert b'const LAYOUT = {"order": ["news"' in h.wfile.getvalue()
    h, out = _handler(gw, "/root.js")
    assert h._maybe_serve_dashboard()
    assert b'var FIRST = "/news.html";' in h.wfile.getvalue()
    _clear()
    for path, handle in (("/nav-layout", "_handle_nav_layout_write"), ("/instance", "_handle_instance_write")):
        body = json.dumps({"order": FULL} if path == "/nav-layout" else {"name": "Evil"}).encode()
        h, out = _handler(gw, path, "POST", {"Sec-Fetch-Site": "cross-site"}, body)
        getattr(h, handle)()
        assert out["status"] == 403, f"{path}: cross-site POST answered {out['status']}"
    assert nl.status()["customized"] is False and not (_TMP / "gw" / "instance.json").exists()
    h, out = _handler(gw, "/nav-layout", "POST", {"Sec-Fetch-Site": "same-origin"},
                      json.dumps({"order": FULL}).encode())
    h._handle_nav_layout_write()
    assert out["status"] == 200 and nl.status()["order"] == FULL
    _clear()
    print("ok: the gateway serves /zen, injects the layout, and refuses cross-site writes")


def test_root_js():
    _clear()
    raw = (REPO_ROOT / "webapp" / "root.js").read_bytes()
    assert nl.inject_root(raw) == raw, "Zen first: root.js as baked"
    nl.write_setting(order=FULL, hidden=["news"])
    assert nl.default_page() == "contacts"
    filled = nl.inject_root(raw)
    assert b'var FIRST = "/contacts.html";' in filled
    node = shutil.which("node")
    if node:
        script = _TMP / "root-run.mjs"
        cases = [
            (raw, "/", "", "", None),
            (filled, "/", "", "", "/contacts.html"),
            (filled, "/index.html", "", "", "/contacts.html"),
            (filled, "/", "?wake=1", "", "/zen?wake=1"),
            (filled, "/", "", "#conversation-a", "/zen#conversation-a"),
            (filled, "/", "", "#conversation-cccccccccccccccccccccccccccccccc", "/conversations.html#conversation-cccccccccccccccccccccccccccccccc"),
            (filled, "/", "", "#new?project=p1", "/conversations.html#new?project=p1"),
            (filled, "/", "?wake=1", "#conversation-cccccccccccccccccccccccccccccccc", "/zen?wake=1#conversation-cccccccccccccccccccccccccccccccc"),
            (filled, "/zen", "?item=x", "", None),
            (filled, "/projects.html", "", "", None),
        ]
        runner = [
            "import vm from 'node:vm';",
            f"const cases = {json.dumps([[c[0].decode(), c[1], c[2], c[3], c[4]] for c in cases])};",
            "for (const [src, pathname, search, hash, want] of cases) {",
            "  let got = null;",
            "  const store = new Map();",
            "  const win = { location: { pathname, search, hash, replace: (u) => { got = u; } },",
            "    document: { referrer: 'https://elsewhere.example/' },",
            "    sessionStorage: { setItem: (k, v) => store.set(k, v) } };",
            "  win.window = win;",
            "  vm.runInNewContext(src, win);",
            "  if (got !== want) { console.error(JSON.stringify({pathname, search, hash, got, want})); process.exit(1); }",
            "  if (!!win.RETINUE_LEAVING !== (want !== null)) { console.error('leaving flag', pathname); process.exit(1); }",
            "  if (want !== null) {",
            "    const hop = JSON.parse(store.get('retinue-root-hop') || 'null');",
            "    if (!hop || hop.to !== want.split(/[?#]/)[0] || hop.ref !== 'https://elsewhere.example/') { console.error('hop record', JSON.stringify(hop)); process.exit(1); }",
            "  } else if (store.size) { console.error('a record without a hop'); process.exit(1); }",
            "}",
        ]
        script.write_text("\n".join(runner))
        res = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, res.stderr
    _clear()
    print("ok: root.js sends / on before the home runs" + ("" if node else " (node not on PATH: run skipped)"))


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        fn()
    shutil.rmtree(_TMP, ignore_errors=True)
