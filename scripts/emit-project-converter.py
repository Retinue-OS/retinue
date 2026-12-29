#!/usr/bin/env python3
"""Install the project converter at the root of the chambers volume, at boot.

There is one project format for every chamber (docs/projects.md) and one
converter for it, scripts/md2ttl.py. qlever-dir takes a file's converter from
the nearest `.qlever/converters.json` walking up to its data root, which is
the chambers volume — so a `.qlever/` at that root reaches every chamber's
Markdown without the chamber declaring anything. This script puts it there:

    chambers/.qlever/converters.json   {"md": "md2ttl.py"}
    chambers/.qlever/md2ttl.py         a copy of scripts/md2ttl.py

The volume root belongs to no chamber's git repository, like
`chambers/_generated/`, so the copy is framework output, never edited by
hand: it is rewritten whenever this checkout's converter changes.

A chamber's own `.qlever/converters.json` that declares `md` still wins for
its subtree (nearest config wins). Until a chamber is migrated
(scripts/migrate-projects.py) its old converter copy keeps working; the
migration removes it. A chamber converter for another extension (`csv`,
`json`, …) declares no `md` and does not shadow this one.

Write-if-changed: an unchanged converter touches nothing, so qlever-dir does
not rebuild for nothing (a changed converters.json is a structural change for
it and does schedule one full rebuild).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

CHAMBERS_DIR = Path(os.environ.get("CHAMBERS_DIR") or "/workspace/chambers")
SOURCE = Path(__file__).resolve().parent / "md2ttl.py"
CONVERTERS = {"md": "md2ttl.py"}


def write_if_changed(path: Path, content: str, mode: int) -> bool:
    try:
        if path.read_text(encoding="utf-8") == content:
            if path.stat().st_mode & 0o777 != mode:
                path.chmod(mode)
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.chmod(mode)
    os.replace(tmp, path)
    return True


def install(chambers: Path = CHAMBERS_DIR, source: Path = SOURCE) -> list[Path]:
    """Install the converter under ``chambers``; the files it (re)wrote."""
    if not chambers.is_dir():
        raise FileNotFoundError(f"no chambers directory at {chambers}")
    target = chambers / ".qlever"
    written = []
    # The script before its config, so the config never names a missing file.
    if write_if_changed(target / "md2ttl.py", source.read_text(encoding="utf-8"), 0o755):
        written.append(target / "md2ttl.py")
    config = json.dumps(CONVERTERS, indent=2, sort_keys=True) + "\n"
    if write_if_changed(target / "converters.json", config, 0o644):
        written.append(target / "converters.json")
    return written


def main() -> int:
    try:
        written = install()
    except OSError as exc:
        print(f"[emit-project-converter] {exc}", file=sys.stderr)
        return 1
    verb = "installed " + ", ".join(p.name for p in written) if written else "unchanged"
    print(f"[emit-project-converter] {verb} in {CHAMBERS_DIR / '.qlever'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
