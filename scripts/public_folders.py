#!/usr/bin/env python3
"""Chamber public folders: which chamber folders are published, and where.

A chamber opts in through its entry in ``chambers.json``::

    {"name": "plazi", "url_env": "PLAZI_URL", "public": "public/"}
    {"name": "studio", "path": "...", "public": "out/site", "public_name": "demo"}

``public`` is a directory relative to the chamber root; ``public_name`` the
URL segment it is served under. The chamber's name is used if and only if
no ``public_name`` is set: a chamber is reachable under exactly one name. The static
server (scripts/public-server.py, the `public` compose profile) serves
``https://<RETINUE_PUBLIC_HOST>/<public_name>/<path>`` from that folder. A
chamber without ``public`` publishes nothing, whatever its folders are called.

This module is the one place the declarations are read and checked, shared by
the server, the CLI below and the tests. Checks:

- ``public_name`` (or the chamber name standing in for it) is one URL-safe
  path segment (:data:`NAME_RE`) and not a reserved one (``robots.txt`` …);
- ``public`` is a relative path that stays inside the chamber, is not the
  chamber root, and has no segment starting with a dot (``.git``,
  ``.retinue``);
- a ``public_name`` claimed by two chambers is served for neither.

A refused declaration is reported (:func:`load` returns it among the
problems) and simply not served.

CLI (in a Retinue session)::

    python3 scripts/public_folders.py list
    python3 scripts/public_folders.py url <chamber> [<path inside the folder>]
    python3 scripts/public_folders.py write [<file>]   # the entrypoint's step

``url`` prints the public link to a file in a chamber's public folder (the
path may be given relative to the folder or to the chamber root), built from
:func:`base_url`. ``write`` renders the publications file the server reads. Publishing is an outward-facing act: write
into a public folder only on the user's word (CLAUDE.md, "Chambers").

Stdlib only.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

# One path segment: letters, digits, '-', '_', '.', starting with a letter or
# digit (so never '.', '..' or a dotfile).
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# Top-level paths the server answers itself, or that clients ask for by
# convention: no chamber may be published under them.
RESERVED_NAMES = frozenset({"robots.txt", "favicon.ico", ".well-known"})


@dataclass(frozen=True)
class Publication:
    chamber: str   # the chamber's name (its directory under CHAMBERS_DIR)
    name: str      # the URL segment it is served under
    folder: str    # the public folder, relative to the chamber root


def _entries(manifest: Path) -> list[dict]:
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = data.get("chambers") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, dict) and e.get("name")]


def check_folder(value) -> str | None:
    """The normalised relative folder, or None when the declaration is not
    one this mechanism serves."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw or raw.startswith("/") or "\\" in raw or "\x00" in raw:
        return None
    parts = [p for p in PurePosixPath(raw).parts if p not in ("", ".")]
    if not parts:
        return None  # the chamber root itself
    if any(p == ".." or p.startswith(".") for p in parts):
        return None
    return "/".join(parts)


def load(manifest: str | Path | None = None) -> tuple[dict[str, Publication], list[str]]:
    """``({public_name: Publication}, [problem, …])`` from chambers.json."""
    manifest = Path(manifest or os.environ.get("CHAMBERS_MANIFEST", "/workspace/chambers.json"))
    found: dict[str, list[Publication]] = {}
    problems: list[str] = []
    seen_chambers: set[str] = set()
    for entry in _entries(manifest):
        if "public" not in entry:
            continue
        chamber = str(entry["name"])
        if chamber in seen_chambers:
            problems.append(f"chamber {chamber!r} is listed twice; only its first entry counts")
            continue
        seen_chambers.add(chamber)
        if not NAME_RE.match(chamber):
            problems.append(f"chamber {chamber!r}: not a plain directory name; not published")
            continue
        folder = check_folder(entry.get("public"))
        if folder is None:
            problems.append(f"chamber {chamber!r}: public {entry.get('public')!r} is not a relative "
                            "folder inside the chamber (no root, no '..', no dot-folders); not published")
            continue
        name = entry.get("public_name", chamber)
        if not isinstance(name, str) or not NAME_RE.match(name) or name.lower() in RESERVED_NAMES:
            problems.append(f"chamber {chamber!r}: public_name {name!r} is not a plain URL segment "
                            "or is reserved; not published")
            continue
        found.setdefault(name, []).append(Publication(chamber, name, folder))
    out: dict[str, Publication] = {}
    for name, pubs in found.items():
        if len(pubs) > 1:
            problems.append(f"public_name {name!r} is claimed by "
                            f"{', '.join(p.chamber for p in pubs)}; served for none")
            continue
        out[name] = pubs[0]
    return out, problems


def enabled() -> bool:
    """Whether this deployment runs the public server (the `public` profile)."""
    profiles = os.environ.get("RETINUE_PROFILES") or ""
    return "public" in [p.strip() for p in profiles.split(",")]


def base_url() -> str:
    """``RETINUE_PUBLIC_BASE_URL``, else ``https://`` + ``RETINUE_PUBLIC_HOST``,
    else ``https://public.<RETINUE_DOMAIN>``; empty when none is set."""
    explicit = (os.environ.get("RETINUE_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    host = (os.environ.get("RETINUE_PUBLIC_HOST") or "").strip()
    if not host and (os.environ.get("RETINUE_DOMAIN") or "").strip():
        host = "public." + os.environ["RETINUE_DOMAIN"].strip()
    return f"https://{host}" if host else ""


def write(target: str | Path | None = None) -> int:
    """Write the publications file the server reads (write-if-changed);
    returns the number of published folders."""
    chambers_dir = Path(os.environ.get("CHAMBERS_DIR", "/workspace/chambers"))
    target = Path(target or chambers_dir / "_generated" / "public" / "publications.json")
    pubs, problems = load()
    for p in problems:
        print(f"[public] {p}", file=sys.stderr)
    rows = [{"name": p.name, "chamber": p.chamber, "folder": p.folder}
            for p in sorted(pubs.values(), key=lambda p: p.name)]
    text = json.dumps(rows, indent=2) + "\n"
    try:
        if target.read_text(encoding="utf-8") == text:
            return len(rows)
    except OSError:
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return len(rows)


def url_for(pub: Publication, path: str = "") -> str:
    base = base_url()
    if not base:
        raise SystemExit("no public host known: set RETINUE_DOMAIN (the host is then "
                         "public.<domain>), RETINUE_PUBLIC_HOST or RETINUE_PUBLIC_BASE_URL.")
    rel = path.strip().lstrip("/")
    prefix = f"{pub.folder}/"
    if rel.startswith(prefix):
        rel = rel[len(prefix):]  # a path given relative to the chamber root
    quoted = "/".join(urllib.parse.quote(p) for p in rel.split("/")) if rel else ""
    return f"{base}/{urllib.parse.quote(pub.name)}/{quoted}"


def main(argv: list[str]) -> int:
    if argv[:1] == ["write"]:
        n = write(argv[1] if len(argv) > 1 else None)
        print(f"[public] {n} chamber public folder(s) declared.")
        return 0
    pubs, problems = load()
    for p in problems:
        print(f"[public] {p}", file=sys.stderr)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.split("CLI (in a Retinue session)::")[1].split("Stdlib only.")[0].strip())
        return 0 if argv else 2
    cmd = argv[0]
    if cmd == "list":
        for pub in sorted(pubs.values(), key=lambda p: p.name):
            try:
                link = url_for(pub)
            except SystemExit:
                link = f"/{pub.name}/"
            print(f"{pub.chamber}\t{pub.folder}/\t{link}")
        return 0
    if cmd == "url" and len(argv) in (2, 3):
        chamber = argv[1]
        pub = next((p for p in pubs.values() if p.chamber == chamber), None)
        if pub is None:
            print(f"chamber {chamber!r} publishes nothing (no valid \"public\" in chambers.json)",
                  file=sys.stderr)
            return 1
        if not enabled():
            print("warning: the `public` profile is not in RETINUE_PROFILES; "
                  "nothing is served yet", file=sys.stderr)
        rel = argv[2] if len(argv) == 3 else ""
        link = url_for(pub, rel)
        chambers_dir = Path(os.environ.get("CHAMBERS_DIR", "/workspace/chambers"))
        folder = chambers_dir / pub.chamber / pub.folder
        stripped = rel.strip().lstrip("/")
        if stripped.startswith(pub.folder + "/"):
            stripped = stripped[len(pub.folder) + 1:]
        target = folder / stripped if stripped else folder
        if not (target.is_file() or (target / "index.html").is_file()):
            print(f"warning: {target} does not exist (or is a directory without "
                  "index.html); the link would answer 404", file=sys.stderr)
        print(link)
        return 0
    print("usage: public_folders.py list | url <chamber> [<path>]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
