#!/usr/bin/env python3
"""The public static server: chamber public folders on a host of their own.

Serves ``GET/HEAD /<public_name>/<path>`` from the public folder a chamber
declares in chambers.json (scripts/public_folders.py), read-only, with no
sign-in. It runs as the ``public`` compose service on its own host
(``public.<RETINUE_DOMAIN>`` by default), so nothing served here shares an
origin — cookies, storage, service worker — with the dashboard.

What it deliberately does not do: list directories, run code, accept uploads
or any method but GET/HEAD, follow a symlink out of the public folder, serve a
dotfile, or say which chambers exist (every miss is the same plain 404).
A request for a directory serves its ``index.html`` if there is one, after a
redirect to the trailing-slash form so relative links in a small web app work.

Which folders are published is read from ``PUBLIC_PUBLICATIONS`` (default
``/chambers/_generated/public/publications.json``), which the retinue
entrypoint writes from chambers.json at start; the file is re-read when it
changes. Each entry is checked again here.

Configuration (environment):
    PUBLIC_CHAMBERS_DIR   where the chambers are mounted (default /chambers)
    PUBLIC_PUBLICATIONS   the publications file (see above)
    PUBLIC_PORT           HTTP port (default 8080)

Stdlib only.
"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_folders  # noqa: E402

CHAMBERS_DIR = Path(os.environ.get("PUBLIC_CHAMBERS_DIR") or "/chambers")
PUBLICATIONS = Path(os.environ.get("PUBLIC_PUBLICATIONS")
                    or CHAMBERS_DIR / "_generated" / "public" / "publications.json")
PORT = int(os.environ.get("PUBLIC_PORT") or "8080")
CHUNK = 256 * 1024

ROBOTS = b"User-agent: *\nDisallow: /\n"
NOT_FOUND = b"Not found\n"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}

_cache: dict = {"mtime": None, "pubs": {}}


def publications() -> dict[str, public_folders.Publication]:
    """``{public_name: Publication}``, re-read when the file changes. An
    unreadable or absent file publishes nothing."""
    try:
        mtime = PUBLICATIONS.stat().st_mtime_ns
    except OSError:
        _cache.update(mtime=None, pubs={})
        return {}
    if mtime != _cache["mtime"]:
        pubs: dict[str, public_folders.Publication] = {}
        try:
            rows = json.loads(PUBLICATIONS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows = []
        seen: set[str] = set()
        dup: set[str] = set()
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            name, chamber = row.get("name"), row.get("chamber")
            folder = public_folders.check_folder(row.get("folder"))
            if not (isinstance(name, str) and isinstance(chamber, str) and folder
                    and public_folders.NAME_RE.match(name)
                    and public_folders.NAME_RE.match(chamber)
                    and name.lower() not in public_folders.RESERVED_NAMES):
                continue
            if name in seen:
                dup.add(name)
            seen.add(name)
            pubs[name] = public_folders.Publication(chamber, name, folder)
        for name in dup:
            pubs.pop(name, None)
        _cache.update(mtime=mtime, pubs=pubs)
    return _cache["pubs"]


def resolve(url_path: str) -> tuple[str, Path | None]:
    """``("file", path)``, ``("redirect", None)`` for a directory asked for
    without its trailing slash, or ``("missing", None)``."""
    if "\x00" in url_path or "\\" in url_path:
        return "missing", None
    segments = url_path.split("/")[1:]  # url_path starts with '/'
    if not segments or not segments[0]:
        return "missing", None
    pub = publications().get(segments[0])
    if pub is None:
        return "missing", None
    rest = segments[1:]
    if any(s in ("..", ".") or s.startswith(".") for s in rest if s):
        return "missing", None
    try:
        root = (CHAMBERS_DIR / pub.chamber / pub.folder).resolve(strict=True)
        chamber_root = (CHAMBERS_DIR / pub.chamber).resolve(strict=True)
    except (OSError, RuntimeError):
        return "missing", None
    # The folder itself must lie inside its chamber, symlinks resolved.
    if chamber_root not in root.parents or not root.is_dir():
        return "missing", None
    target = root.joinpath(*[s for s in rest if s])
    try:
        real = target.resolve(strict=True)
    except (OSError, RuntimeError):
        return "missing", None
    if real != root and root not in real.parents:
        return "missing", None  # a symlink out of the folder
    if real.is_dir():
        # A directory is served only through its index.html, so a directory
        # without one is a miss like any other — with or without the slash.
        index = real / "index.html"
        try:
            real_index = index.resolve(strict=True)
        except (OSError, RuntimeError):
            return "missing", None
        if root not in real_index.parents or not real_index.is_file():
            return "missing", None
        if not rest or rest[-1] != "":
            return "redirect", None
        return "file", real_index
    if not real.is_file():
        return "missing", None
    return "file", real


class Handler(BaseHTTPRequestHandler):
    server_version = "retinue-public"
    sys_version = ""

    def log_message(self, fmt, *args):  # one line per request, no query strings
        sys.stderr.write("[public] %s %s\n" % (self.command, self.path.split("?", 1)[0]))

    def _headers(self, status: int, ctype: str, length: int, extra: dict | None = None):
        self.send_response(status)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _small(self, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8",
               extra: dict | None = None):
        self._headers(status, ctype, len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve(self):
        raw_path = urllib.parse.urlsplit(self.path).path
        path = urllib.parse.unquote(raw_path)
        if path == "/robots.txt":
            return self._small(200, ROBOTS)
        kind, file = resolve(path)
        if kind == "redirect":
            return self._small(301, b"", extra={"Location": raw_path + "/"})
        if kind != "file" or file is None:
            return self._small(404, NOT_FOUND)
        ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json",
                                                    "image/svg+xml"):
            ctype += "; charset=utf-8"
        try:
            fh = file.open("rb")
        except OSError:
            return self._small(404, NOT_FOUND)
        with fh:
            size = os.fstat(fh.fileno()).st_size
            self._headers(200, ctype, size, {"Cache-Control": "no-cache"})
            if self.command == "HEAD":
                return
            while chunk := fh.read(CHUNK):
                self.wfile.write(chunk)

    def do_GET(self):  # noqa: N802
        self._serve()

    def do_HEAD(self):  # noqa: N802
        self._serve()

    def _refuse(self):
        self._small(405, b"Method not allowed\n", extra={"Allow": "GET, HEAD"})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse  # noqa: N815


def main() -> int:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[public] serving chamber public folders on :{PORT} from {CHAMBERS_DIR}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
