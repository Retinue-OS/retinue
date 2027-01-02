#!/usr/bin/env python3
"""Checks for the chamber public folders (docs/public-folders.md).

  * scripts/public_folders.py reads only declared folders from chambers.json,
    defaults public_name to the chamber's name, and refuses names and paths
    that are not plain, leave the chamber, or are claimed twice;
  * scripts/public-server.py serves files from a declared folder only, with
    its security headers; every miss (unknown name, traversal, dotfile,
    directory without index, symlink out of the folder) is the same 404;
    no listing; GET/HEAD only;
  * the edge route has no sign-in and render.sh renders it with the profile;
  * docker-compose.yml keeps the server read-only and on its own network.

    python3 tests/test_public_folders.py
"""
import http.client
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
EDGE = REPO_ROOT / "deploy" / "traefik" / "edge"
sys.path.insert(0, str(SCRIPTS))

import public_folders as pf  # noqa: E402


def _manifest(tmp: Path, chambers: list) -> Path:
    p = tmp / "chambers.json"
    p.write_text(json.dumps({"chambers": chambers}))
    return p


def test_load():
    with tempfile.TemporaryDirectory() as d:
        m = _manifest(Path(d), [
            {"name": "plazi", "public": "public/"},
            {"name": "studio", "public": "./out//site/", "public_name": "demo"},
            {"name": "health"},                                   # not opted in
            {"name": "a", "public": "../elsewhere"},
            {"name": "b", "public": "/etc"},
            {"name": "c", "public": "."},
            {"name": "d", "public": ".git"},
            {"name": "e", "public": "x/.retinue/y"},
            {"name": "f", "public": "p", "public_name": "bad/name"},
            {"name": "g", "public": "p", "public_name": "robots.txt"},
            {"name": "h", "public": True},
            {"name": "x1", "public": "p", "public_name": "same"},
            {"name": "x2", "public": "p", "public_name": "same"},
        ])
        pubs, problems = pf.load(m)
        assert set(pubs) == {"plazi", "demo"}, pubs
        assert pubs["plazi"] == pf.Publication("plazi", "plazi", "public")
        assert pubs["demo"] == pf.Publication("studio", "demo", "out/site")
        joined = "\n".join(problems)
        for name in ("'a'", "'b'", "'c'", "'d'", "'e'", "'f'", "'g'", "'h'", "'same'"):
            assert name in joined, (name, joined)
        assert "health" not in joined
    print("ok: only declared folders are published; bad names, paths and clashes are refused")


def test_url_and_write():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        m = _manifest(tmp, [{"name": "plazi", "public": "public"}])
        old = dict(os.environ)
        try:
            os.environ.update(CHAMBERS_MANIFEST=str(m), CHAMBERS_DIR=str(tmp / "ch"),
                              RETINUE_DOMAIN="r.example.org")
            for k in ("RETINUE_PUBLIC_HOST", "RETINUE_PUBLIC_BASE_URL"):
                os.environ.pop(k, None)
            pub = pf.load()[0]["plazi"]
            assert pf.url_for(pub, "k3y/a b.pdf") == "https://public.r.example.org/plazi/k3y/a%20b.pdf"
            assert pf.url_for(pub, "public/x.html") == "https://public.r.example.org/plazi/x.html"
            os.environ["RETINUE_PUBLIC_HOST"] = "files.example.net"
            assert pf.url_for(pub) == "https://files.example.net/plazi/"
            os.environ["RETINUE_PUBLIC_BASE_URL"] = "http://localhost:8099/"
            assert pf.url_for(pub, "x") == "http://localhost:8099/plazi/x"
            assert pf.write() == 1
            out = tmp / "ch" / "_generated" / "public" / "publications.json"
            assert json.loads(out.read_text()) == [
                {"name": "plazi", "chamber": "plazi", "folder": "public"}]
        finally:
            os.environ.clear()
            os.environ.update(old)
    print("ok: links follow the public host settings; the publications file is written")


def _load_server(chambers: Path):
    os.environ["PUBLIC_CHAMBERS_DIR"] = str(chambers)
    os.environ.pop("PUBLIC_PUBLICATIONS", None)
    spec = importlib.util.spec_from_file_location("public_server", SCRIPTS / "public-server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _request(port: int, method: str, path: str, headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, headers=headers or {})
    res = conn.getresponse()
    body = res.read()
    conn.close()
    return res.status, dict(res.getheaders()), body


def test_server():
    with tempfile.TemporaryDirectory() as d:
        ch = Path(d) / "chambers"
        pub = ch / "plazi" / "public"
        (pub / "k3y").mkdir(parents=True)
        (pub / "k3y" / "report.pdf").write_bytes(b"%PDF-1")
        (pub / "app").mkdir()
        (pub / "app" / "index.html").write_text("<h1>app</h1>")
        (pub / "bare").mkdir()
        (pub / "bare" / "x.txt").write_text("x")
        (pub / ".env").write_text("SECRET")
        (ch / "plazi" / "private.txt").write_text("private")
        (ch / "plazi" / ".git").mkdir()
        (ch / "other").mkdir()
        (ch / "other" / "secret.txt").write_text("other")
        (Path(d) / "outside.txt").write_text("outside")
        (pub / "leak").symlink_to(ch / "plazi" / "private.txt")
        (pub / "leakdir").symlink_to(ch / "other")
        (pub / "inside").symlink_to(pub / "k3y" / "report.pdf")
        (ch / "undeclared").mkdir()
        (ch / "undeclared" / "public").mkdir()
        (ch / "undeclared" / "public" / "f.txt").write_text("nope")
        gen = ch / "_generated" / "public"
        gen.mkdir(parents=True)
        (gen / "publications.json").write_text(json.dumps([
            {"name": "plazi", "chamber": "plazi", "folder": "public"},
            # Hand-edited nonsense is checked again by the server:
            {"name": "evil", "chamber": "plazi", "folder": "../other"},
            {"name": "root", "chamber": "other", "folder": "."},
        ]))
        mod = _load_server(ch)
        server = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            st, hd, body = _request(port, "GET", "/plazi/k3y/report.pdf")
            assert st == 200 and body == b"%PDF-1", (st, body)
            assert hd["Content-Type"] == "application/pdf", hd
            assert hd["X-Content-Type-Options"] == "nosniff"
            assert hd["Referrer-Policy"] == "no-referrer"
            assert hd["X-Robots-Tag"] == "noindex, nofollow"
            st, hd, body = _request(port, "HEAD", "/plazi/k3y/report.pdf")
            assert st == 200 and body == b"" and hd["Content-Length"] == "6", (st, hd)
            st, _, body = _request(port, "GET", "/plazi/inside")
            assert st == 200 and body == b"%PDF-1", "a symlink inside the folder is served"
            st, hd, _ = _request(port, "GET", "/plazi/app")
            assert st == 301 and hd["Location"] == "/plazi/app/", (st, hd)
            st, hd, _ = _request(port, "GET", "/plazi/app?x=1&y=2")
            assert st == 301 and hd["Location"] == "/plazi/app/?x=1&y=2", (st, hd)
            st, _, body = _request(port, "GET", "/plazi/app/")
            assert st == 200 and body == b"<h1>app</h1>"
            # Ranges and validators.
            st, hd, body = _request(port, "GET", "/plazi/k3y/report.pdf", {"Range": "bytes=1-3"})
            assert st == 206 and body == b"PDF" and hd["Content-Range"] == "bytes 1-3/6", (st, hd, body)
            st, hd, body = _request(port, "GET", "/plazi/k3y/report.pdf", {"Range": "bytes=-2"})
            assert st == 206 and body == b"-1", (st, body)
            st, hd, body = _request(port, "GET", "/plazi/k3y/report.pdf", {"Range": "bytes=4-"})
            assert st == 206 and body == b"-1", (st, body)
            st, hd, _ = _request(port, "GET", "/plazi/k3y/report.pdf", {"Range": "bytes=9-"})
            assert st == 416 and hd["Content-Range"] == "bytes */6", (st, hd)
            st, hd, _ = _request(port, "GET", "/plazi/k3y/report.pdf", {"Range": "bytes=0-1,3-4"})
            assert st == 416, st
            st, hd, _ = _request(port, "GET", "/plazi/k3y/report.pdf", {"Range": "bytes=" + "9" * 5000 + "-"})
            assert st == 416, st
            st, hd, _ = _request(port, "GET", "/plazi/k3y/report.pdf")
            assert hd["Accept-Ranges"] == "bytes" and "Last-Modified" in hd, hd
            st, _, body = _request(port, "GET", "/plazi/k3y/report.pdf",
                                   {"If-Modified-Since": hd["Last-Modified"]})
            assert st == 304 and body == b"", st
            st, _, body = _request(port, "GET", "/plazi/k3y/report.pdf",
                                   {"Range": "bytes=1-3", "If-Range": hd["Last-Modified"]})
            assert st == 206 and body == b"PDF", st
            st, _, body = _request(port, "GET", "/plazi/k3y/report.pdf",
                                   {"Range": "bytes=1-3", "If-Range": "Thu, 01 Jan 1970 00:00:00 GMT"})
            assert st == 200 and body == b"%PDF-1", "a stale If-Range gets the whole file"
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/plazi/app/index.html",
                         headers={"If-Modified-Since": "Fri, 01 Jan 2100 00:00:00 GMT"})
            res = conn.getresponse(); res.read(); conn.close()
            assert res.status == 304 and res.getheader("Content-Length") is None \
                and res.getheader("Content-Type") is None, res.getheaders()
            # A malformed request line is logged, not a traceback.
            import contextlib  # noqa: PLC0415
            import io  # noqa: PLC0415
            import socket  # noqa: PLC0415
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                    sock.sendall(b"a b c d\r\n\r\n")
                    reply = sock.recv(256)
            assert b"400" in reply and "Traceback" not in err.getvalue(), (reply, err.getvalue())
            st, _, body = _request(port, "GET", "/plazi/k3y/report.pdf",
                                   {"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"})
            assert st == 200 and body == b"%PDF-1", st
            st, _, body = _request(port, "GET", "/robots.txt")
            assert st == 200 and body == b"User-agent: *\nDisallow: /\n"
            misses = ["/", "/plazi", "/plazi/", "/plazi/bare", "/plazi/bare/", "/plazi/k3y/", "/plazi/.env",
                      "/plazi/leak", "/plazi/leakdir/secret.txt", "/plazi/../private.txt",
                      "/plazi/%2e%2e/private.txt", "/plazi/k3y/..%2f..%2fprivate.txt",
                      "/plazi/..%5cprivate.txt", "/plazi/nope", "/other/secret.txt",
                      "/undeclared/public/f.txt", "/evil/secret.txt", "/root/secret.txt",
                      "/_generated/public/publications.json", "/plazi/k3y/report.pdf%00",
                      "/plazi/k3y/report.pdf/"]
            for path in misses:
                st, _, body = _request(port, "GET", path)
                assert st == 404 and body == b"Not found\n", (path, st, body)
            st, hd, _ = _request(port, "POST", "/plazi/k3y/report.pdf")
            assert st == 405 and hd["Allow"] == "GET, HEAD", (st, hd)
            st, _, _ = _request(port, "PUT", "/plazi/new.txt")
            assert st == 405 and not (pub / "new.txt").exists()
            # The list is re-read when it changes: unpublishing takes effect.
            (gen / "publications.json").write_text("[]")
            os.utime(gen / "publications.json", ns=(1, 1))
            st, _, _ = _request(port, "GET", "/plazi/k3y/report.pdf")
            assert st == 404, st
        finally:
            server.shutdown()
            server.server_close()
    print("ok: the server serves declared folders only, with its headers; every miss is a 404")


def test_edge_route():
    import yaml  # noqa: PLC0415
    doc = yaml.safe_load((EDGE / "public.yml").read_text())["http"]
    router = doc["routers"]["public"]
    assert "middlewares" not in router, "the public host has no sign-in"
    assert router["rule"] == "Host(`@PUBLIC_HOST@`)", router  # 405s come from the server
    assert doc["services"]["public"]["loadBalancer"]["servers"] == [{"url": "http://public:8080"}]
    sh = shutil.which("sh")
    if not sh:
        print("skip: no sh")
        return
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        stub = tmp / "bin"
        stub.mkdir()
        (stub / "traefik").write_text("#!/bin/sh\necho started\n")
        (stub / "traefik").chmod(0o755)
        (tmp / "tls").mkdir()
        base = {"PATH": f"{stub}{os.pathsep}{os.environ.get('PATH', '')}",
                "EDGE_TEMPLATES": str(EDGE), "EDGE_TLS_SOURCE": str(tmp / "tls"),
                "EDGE_OUT": str(tmp / "out"), "RETINUE_DOMAIN": "r.example.org"}

        def run(**env):
            return subprocess.run([sh, str(EDGE / "render.sh")], env={**base, **env},
                                  capture_output=True, text=True)
        res = run(RETINUE_PROFILES="edge")
        assert res.returncode == 0, res.stderr
        assert not (tmp / "out" / "public.yml").exists()
        res = run(RETINUE_PROFILES="edge,public")
        assert res.returncode == 0, res.stderr
        assert "Host(`public.r.example.org`)" in (tmp / "out" / "public.yml").read_text()
        res = run(RETINUE_PROFILES="edge,public", RETINUE_PUBLIC_HOST="files.example.net")
        assert res.returncode == 0, res.stderr
        assert "Host(`files.example.net`)" in (tmp / "out" / "public.yml").read_text()
        res = run(RETINUE_PROFILES="edge,public", RETINUE_PUBLIC_HOST="x`)||Host(`y")
        assert res.returncode != 0 and "RETINUE_PUBLIC_HOST" in res.stderr, res.stderr
    print("ok: the public route has no sign-in and renders with the profile only")


def test_compose():
    import yaml  # noqa: PLC0415
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    svc = compose["services"]
    public = svc["public"]
    assert public["profiles"] == ["public"]
    assert list(public["networks"]) == ["public"], public["networks"]
    assert "ports" not in public
    assert "chambers:/chambers:ro" in public["volumes"], public["volumes"]
    assert all(v.endswith(":ro") for v in public["volumes"]), public["volumes"]
    assert public.get("read_only") is True and public.get("cap_drop") == ["ALL"]
    on_public = sorted(n for n, c in svc.items() if "public" in (c.get("networks") or []))
    assert on_public == ["public", "traefik"], on_public
    print("ok: the public server is read-only and shares its network with Traefik only")


def main():
    test_load()
    test_url_and_write()
    test_server()
    test_edge_route()
    test_compose()
    print("\nAll public folder checks passed.")


if __name__ == "__main__":
    sys.exit(main())
