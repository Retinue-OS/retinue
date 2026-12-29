#!/usr/bin/env python3
"""Move a chamber's projects to the one project format (docs/projects.md).

The legacy layout kept a project as a directory:

    projects/<slug>/overview.md   frontmatter with `slug:` and no `type:`
    projects/<slug>/log.md        `# Log`, then `## <date>` entries
    projects/<slug>/…             anything else (links.ttl, drafts, documents)

The format keeps it as one file, with its log inside and its other material
in a companion directory of the same name:

    projects/<slug>.md            `type: project`, `id: <slug>`, body, `## Log`
    projects/<slug>/…             the rest, untouched (removed when empty)

Per project this

- renames the frontmatter key `slug` to `id` in place and puts `type:
  project` first — no other line of the frontmatter is touched, so the
  subject IRI (urn:retinue:project:<slug>) and every link to it stay;
- appends log.md as the file's `## Log` section: its `# Log` title dropped,
  its headings one level down (`## 2026-12-12` -> `### 2026-12-12`), so the
  section stays one section for scripts/project_places.py's append_log_note;
- moves overview.md with `git mv` (history follows the file) and removes
  log.md.

Relative links to a moved overview.md or log.md are re-pointed, in the moved
files and anywhere else in the chamber.

Then the chamber's own `.qlever/` converter for `md`: removed when it
indexes nothing the framework's converter at the chambers root
(scripts/emit-project-converter.py) does not — decided by running both over
the chamber's Markdown, not by reading the script — and otherwise moved down
into the one folder that still needs it (Markdown contacts, say), so it no
longer shadows the framework's converter for the chamber's projects; kept
and reported when there is no such single folder.

A project with uncommitted or untracked files is skipped before anything is
touched (exit 1), so a git mv / git rm cannot fail halfway.

Goals in the legacy layout (`goals/<slug>.md` with `slug:`) get the same
frontmatter treatment (`type: goal`, `id`).

Dry run by default: prints the plan. `--apply` writes it into the working
tree; committing is left to the caller, so the change can be reviewed with
`git diff` first. The chamber's own branch policy decides whether that commit
needs a PR (a folder reorganisation usually does).

    python3 scripts/migrate-projects.py /workspace/chambers/<name>
    python3 scripts/migrate-projects.py /workspace/chambers/<name> --apply
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

_FM_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(\n|\Z)", re.DOTALL)
_SKIP_DIRS = {".git", ".qlever", ".trash", "node_modules", "_generated"}


def migrate_frontmatter(text: str, kind: str) -> str | None:
    """``text`` with `slug:` renamed `id:` and `type: <kind>` first; None
    when it has no frontmatter, already declares a type, or has no slug."""
    m = _FM_RE.match(text)
    if not m:
        return None
    lines = m.group(1).split("\n")
    if any(re.match(r"^type:", x) for x in lines):
        return None
    idx = next((i for i, x in enumerate(lines) if re.match(r"^slug:", x)), None)
    if idx is None:
        return None
    lines[idx] = "id:" + lines[idx][len("slug:"):]
    head = "---\n" + "\n".join([f"type: {kind}"] + lines) + "\n---"
    return head + m.group(2) + text[m.end():]


def log_section(log_text: str) -> str:
    """log.md as a `## Log` section: title dropped, headings demoted."""
    lines = log_text.replace("\r\n", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and re.match(r"^#\s", lines[0]):
        lines.pop(0)
    out, fence = [], False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and re.match(r"^#{1,5}\s", line):
            line = "#" + line
        out.append(line)
    body = "\n".join(out).strip("\n")
    return "## Log\n\n" + body + "\n" if body else ""


def merge(overview: str, log_text: str | None) -> str:
    out = overview.rstrip("\n") + "\n"
    if log_text is None:
        return out
    if re.search(r"^##\s+Log\s*$", overview, re.M | re.I):
        raise ValueError("overview.md already has a ## Log section")
    section = log_section(log_text)
    return out + ("\n" + section if section else "")


def md_converter(qlever_dir: Path) -> Path | None:
    """The script of the `md` converter declared in ``qlever_dir``, if any."""
    try:
        mapping = json.loads((qlever_dir / "converters.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    cmd = mapping.get("md") or mapping.get(".md")
    return qlever_dir / cmd.split()[0] if cmd else None


def converter_extra(qlever_dir: Path, scope: Path) -> list[Path]:
    """The Markdown files under ``scope`` the chamber's `md` converter turns
    into triples while the framework's converter does not — what would leave
    the store if it were removed. Found by running both, not by reading the
    script: a converter's kinds are whatever it emits."""
    script = md_converter(qlever_dir)
    if script is None:
        return []
    ours = Path(__file__).resolve().parent / "md2ttl.py"
    extra = []
    for path in sorted(scope.rglob("*.md")):
        if _SKIP_DIRS & set(path.relative_to(scope).parts):
            continue
        theirs = subprocess.run([sys.executable, str(script), str(path)],
                                capture_output=True, text=True)
        if not theirs.stdout.strip():
            continue
        mine = subprocess.run([sys.executable, str(ours), str(path)],
                              capture_output=True, text=True)
        if not mine.stdout.strip():
            extra.append(path)
    return extra


def dirty(chamber: Path, *paths: Path) -> list[str]:
    """Uncommitted or untracked entries under ``paths`` (git status)."""
    out = subprocess.run(["git", "-C", str(chamber), "status", "--porcelain",
                          "--untracked-files=all", "--", *map(str, paths)],
                         capture_output=True, text=True)
    return [x for x in out.stdout.splitlines() if x.strip()]


_LINK_RE = re.compile(r"(\]\()([^)\s]+)(\))")


def rewrite_links(text: str, old_dir: Path, new_dir: Path, moved: dict[Path, Path]) -> str:
    """Relative Markdown links in ``text`` (a file that was in ``old_dir`` and
    is now in ``new_dir``) re-pointed: a target resolved from the old place,
    mapped through ``moved`` (old file -> new file; a log.md maps to the
    merged file's `#log`), and written relative to the new place."""
    def fix(m: re.Match) -> str:
        target = m.group(2)
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:|^[#/]", target):
            return m.group(0)
        path, _, frag = target.partition("#")
        old = (old_dir / path).resolve()
        new = moved.get(old)
        if new is None and old_dir.resolve() == new_dir.resolve():
            return m.group(0)  # neither end moved
        if new is None:
            new = old
        elif isinstance(new, tuple):  # a log.md: the merged file's section
            new, frag = new[0], "log"
        rel = os.path.relpath(new, new_dir.resolve())
        if path.endswith("/") and not rel.endswith("/"):
            rel += "/"
        return m.group(1) + rel + (f"#{frag}" if frag else "") + m.group(3)
    return _LINK_RE.sub(fix, text)


def find_legacy(chamber: Path) -> tuple[list[Path], list[Path]]:
    """(overview.md files of legacy project directories, legacy goal files)."""
    projects, goals = [], []
    for path in sorted(chamber.rglob("overview.md")):
        if _SKIP_DIRS & set(path.relative_to(chamber).parts):
            continue
        if path.parent.parent.name == "projects":
            text = path.read_text(encoding="utf-8")
            if migrate_frontmatter(text, "project") is not None:
                projects.append(path)
    for path in sorted(chamber.rglob("*.md")):
        rel = path.relative_to(chamber).parts
        if _SKIP_DIRS & set(rel) or "goals" not in rel[:-1]:
            continue
        if migrate_frontmatter(path.read_text(encoding="utf-8"), "goal") is not None:
            goals.append(path)
    return projects, goals


def git(chamber: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(chamber), *args], check=True,
                   stdout=subprocess.DEVNULL)


def is_git(chamber: Path) -> bool:
    return subprocess.run(["git", "-C", str(chamber), "rev-parse", "--git-dir"],
                          capture_output=True).returncode == 0


def plan_and_apply(chamber: Path, apply: bool) -> int:
    projects, goals = find_legacy(chamber)
    use_git = is_git(chamber)
    problems = 0

    # 1. Plan, and refuse up front: nothing is touched when a project cannot
    #    move cleanly (target taken, a ## Log already there, uncommitted or
    #    untracked files a half-done git mv / git rm would strand).
    moves = []  # (dir, overview, target, log or None, new content, rest)
    for overview in projects:
        d = overview.parent
        target = d.parent / f"{d.name}.md"
        log = d / "log.md"
        rel = target.relative_to(chamber)
        reason = None
        if target.exists():
            reason = f"{rel} exists already"
        elif use_git and dirty(chamber, d):
            reason = "uncommitted or untracked files: " + "; ".join(dirty(chamber, d))
        if reason is None:
            try:
                content = merge(migrate_frontmatter(overview.read_text(encoding="utf-8"), "project"),
                                log.read_text(encoding="utf-8") if log.exists() else None)
            except ValueError as exc:
                reason = str(exc)
        if reason:
            print(f"  SKIP {d.relative_to(chamber)}: {reason}")
            problems += 1
            continue
        rest = sorted(p.name for p in d.iterdir() if p.name not in ("overview.md", "log.md"))
        moves.append((d, overview, target, log if log.exists() else None, content, rest))
        keep = f"; keeps {d.name}/ for {', '.join(rest)}" if rest else ""
        print(f"  {d.relative_to(chamber)}/ -> {rel}{' + log' if log.exists() else ''}{keep}")
    for goal in goals:
        print(f"  {goal.relative_to(chamber)}: type: goal, slug -> id")

    # Relative links into or out of a moved file: every Markdown file of the
    # chamber that points at a moved overview.md or log.md, and the moved
    # files themselves (they sit one level up now).
    moved: dict = {}
    for d, overview, target, log, _, _ in moves:
        moved[overview.resolve()] = target.resolve()
        if log is not None:
            moved[log.resolve()] = (target.resolve(),)
    relinks: dict[Path, str] = {}
    for d, overview, target, log, content, _ in moves:
        relinks[target] = rewrite_links(content, d, target.parent, moved)
        if relinks[target] != content:
            print(f"  relink {target.relative_to(chamber)}")
    for path in sorted(chamber.rglob("*.md")):
        if _SKIP_DIRS & set(path.relative_to(chamber).parts) or path.resolve() in moved:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        new = rewrite_links(text, path.parent, path.parent, moved)
        if new != text:
            relinks[path] = new
            print(f"  relink {path.relative_to(chamber)}")

    # Converter copies the framework's root converter replaces — unless
    # removing one would take something out of the store.
    removals = []
    narrowings = []  # (qlever dir, its new place)
    for qlever_dir in sorted(chamber.rglob(".qlever")):
        if ".git" in qlever_dir.parts or not qlever_dir.is_dir() or md_converter(qlever_dir) is None:
            continue
        rel = qlever_dir.relative_to(chamber)
        extra = converter_extra(qlever_dir, qlever_dir.parent)
        if extra:
            names = ", ".join(str(p.relative_to(chamber)) for p in extra[:3])
            more = f" and {len(extra) - 3} more" if len(extra) > 3 else ""
            # Narrow it to the one folder that still needs it, when there is
            # one: nearest config wins, so everywhere else the framework's
            # converter then takes over.
            common = Path(os.path.commonpath([str(p.parent) for p in extra]))
            dest = common / ".qlever"
            if common != qlever_dir.parent and not dest.exists():
                print(f"  NARROW {rel}/ -> {dest.relative_to(chamber)}/: its md converter "
                      f"also indexes {names}{more}, which the framework's does not")
                narrowings.append((qlever_dir, dest))
            else:
                print(f"  KEEP {rel}/: its md converter also indexes {names}{more}, "
                      "which the framework's does not")
            continue
        print(f"  REMOVE {rel}/ md converter (the framework's at the chambers root takes over)")
        removals.append(qlever_dir)

    if not projects and not goals:
        print("  nothing in the legacy layout")
    if not apply:
        return 1 if problems else 0

    # 2. Apply.
    for d, overview, target, log, content, _ in moves:
        if use_git:
            git(chamber, "mv", str(overview), str(target))
        else:
            overview.rename(target)
        target.write_text(relinks.get(target, content), encoding="utf-8")
        if log is not None:
            if use_git:
                git(chamber, "rm", "-q", str(log))
            else:
                log.unlink()
        # git rm takes an emptied directory with it; a plain tree keeps it.
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    for path, text in relinks.items():
        if path.exists() and path not in {m[2] for m in moves}:
            path.write_text(text, encoding="utf-8")
    for goal in goals:
        goal.write_text(migrate_frontmatter(goal.read_text(encoding="utf-8"), "goal"),
                        encoding="utf-8")
    for src, dest in narrowings:
        if use_git:
            git(chamber, "mv", str(src), str(dest))
        else:
            src.rename(dest)
    for qlever_dir in removals:
        cfg = qlever_dir / "converters.json"
        mapping = json.loads(cfg.read_text(encoding="utf-8"))
        script = (mapping.get("md") or mapping.get(".md")).split()[0]
        mapping.pop("md", None)
        mapping.pop(".md", None)
        still_used = any(str(v).split()[0] == script for v in mapping.values())
        if mapping:
            cfg.write_text(json.dumps(mapping, indent=2) + "\n", encoding="utf-8")
            paths = [] if still_used else [qlever_dir / script]
        else:
            paths = [qlever_dir]
        for p in paths:
            if use_git:
                git(chamber, "rm", "-r", "-q", "--ignore-unmatch", str(p))
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
    return 1 if problems else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("chamber", type=Path, help="the chamber's directory")
    ap.add_argument("--apply", action="store_true", help="write the plan (default: dry run)")
    args = ap.parse_args()
    chamber = args.chamber.resolve()
    if not chamber.is_dir():
        print(f"error: no directory {chamber}", file=sys.stderr)
        return 2
    print(f"{'Migrating' if args.apply else 'Plan for'} {chamber}:")
    code = plan_and_apply(chamber, args.apply)
    if not args.apply:
        print("dry run — rerun with --apply to write it")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
