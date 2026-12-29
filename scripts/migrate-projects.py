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
import shlex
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
    # Only a title is dropped (`# Log`, `# Log — demo`); a first heading that
    # is an entry (`# 2026-12-01`, `# Log 2026-12-01`) is kept.
    if lines and re.match(r"^#\s+log\b(?!.*\b\d{4}\b)", lines[0], re.I):
        lines.pop(0)
    # Demote so the highest remaining heading becomes `###`: an entry that
    # came out as `##` would end the `## Log` section, and the dashboard's
    # log writer would append above the old entries.
    levels, fence = [], False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = re.match(r"^(#{1,6})\s", line)
        if not fence and m:
            levels.append(len(m.group(1)))
    shift = 3 - min(levels) if levels else 0
    out, fence = [], False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = re.match(r"^(#{1,6})(\s.*)$", line)
        if not fence and m and shift > 0:
            line = "#" * min(6, len(m.group(1)) + shift) + m.group(2)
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


def _mapping(qlever_dir: Path) -> dict:
    try:
        mapping = json.loads((qlever_dir / "converters.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return mapping if isinstance(mapping, dict) else {}


def _md_command(qlever_dir: Path) -> list[str] | None:
    cmd = _mapping(qlever_dir).get("md") or _mapping(qlever_dir).get(".md")
    return shlex.split(cmd) if isinstance(cmd, str) and cmd.strip() else None


def md_converter(qlever_dir: Path) -> Path | None:
    """The script of the `md` converter declared in ``qlever_dir``, if any."""
    cmd = _md_command(qlever_dir)
    return qlever_dir / cmd[0] if cmd else None


def _argv(qlever_dir: Path, cmd: list[str], path: Path) -> list[str]:
    """The declared command with its arguments, run the way qlever-dir runs
    it (`<converter> <input-file>`): an executable directly, a Python script
    without the executable bit through this interpreter."""
    script = qlever_dir / cmd[0]
    head = [str(script)]
    if not os.access(script, os.X_OK):
        head = [sys.executable, str(script)] if script.suffix == ".py" else ["sh", str(script)]
    return head + cmd[1:] + [str(path)]


def _predicates(turtle: str, path: Path) -> set[str]:
    import rdflib  # noqa: PLC0415 - converter_extra checks that it is there
    g = rdflib.Graph()
    g.parse(data=turtle, format="turtle", publicID=path.as_uri())
    return {str(p) for p in g.predicates()}


def converter_extra(qlever_dir: Path, scope: Path) -> tuple[list[Path], list[str]]:
    """(the Markdown files under ``scope`` the chamber's `md` converter turns
    into triples while the framework's converter does not, problems) — what
    would leave the store if it were removed. Found by running both, not by
    reading the script: a converter's kinds are whatever it emits. A file
    both convert counts as extra when the chamber's converter states a
    predicate the framework's does not (a `budget`, say). A run that fails, or
    output that does not parse, is a problem: the converter is then kept,
    never judged by an empty stdout. So is a missing rdflib, once there is a
    file whose predicates have to be compared."""
    cmd = _md_command(qlever_dir)
    if cmd is None:
        return [], []
    ours = Path(__file__).resolve().parent / "md2ttl.py"
    extra: list[Path] = []
    problems: list[str] = []
    for path in sorted(scope.rglob("*.md")):
        if _SKIP_DIRS & set(path.relative_to(scope).parts):
            continue
        try:
            theirs = subprocess.run(_argv(qlever_dir, cmd, path),
                                    capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            problems.append(f"{path.name}: {exc}")
            continue
        if theirs.returncode != 0:
            err = (theirs.stderr.strip().splitlines() or ["no message"])[-1]
            problems.append(f"{path.name}: exit {theirs.returncode} ({err})")
            continue
        if not theirs.stdout.strip():
            continue
        mine = subprocess.run([sys.executable, str(ours), str(path)],
                              capture_output=True, text=True, timeout=60)
        if not mine.stdout.strip():
            extra.append(path)
            continue
        try:
            import rdflib  # noqa: F401, PLC0415 - only this comparison needs it
        except ImportError as exc:
            # Not to be mistaken for output that does not parse, below.
            problems.append("cannot compare what the two converters state: "
                            f"rdflib is not importable ({exc})")
            return extra, problems
        try:
            stated = _predicates(theirs.stdout, path)
        except Exception:  # noqa: BLE001 - rapper rejects it the same way
            continue  # never reached the store: nothing to lose
        try:
            lost = stated - _predicates(mine.stdout, path) - DELIBERATELY_DROPPED
        except Exception as exc:  # noqa: BLE001 - ours must parse
            problems.append(f"{path.name}: the framework's output does not parse ({exc})")
            continue
        if lost:
            # Not something narrowing can fix: the file is one the
            # framework's converter takes too, so it must decide by hand.
            problems.append(f"{path.relative_to(scope)}: only the chamber's converter states "
                            + ", ".join(sorted(lost)))
    return extra, problems


def dirty(chamber: Path, *paths: Path) -> list[str]:
    """Uncommitted or untracked entries under ``paths`` (git status)."""
    out = subprocess.run(["git", "-C", str(chamber), "status", "--porcelain",
                          "--untracked-files=all", "--", *map(str, paths)],
                         capture_output=True, text=True)
    return [x for x in out.stdout.splitlines() if x.strip()]


# Predicates the framework's converter leaves out on purpose (md2ttl.py says
# why); a chamber converter stating them is no reason to keep it.
DELIBERATELY_DROPPED = {"https://w3id.org/retinue/kb#dueDay"}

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
        if "projects" in path.relative_to(chamber).parts[:-2] and \
                path.parent.parent.name != "projects":
            if migrate_frontmatter(path.read_text(encoding="utf-8"), "project") is not None:
                print(f"  NOTE {path.relative_to(chamber)}: a grouped legacy project — "
                      "not migrated; move it by hand")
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
    skipped: list[Path] = []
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
            skipped.append(d.resolve())
            problems += 1
            continue
        slug = re.search(r"^id:\s*['\"]?([^'\"\n]+?)['\"]?\s*$", content, re.M)
        if slug and slug.group(1) != d.name:
            print(f"  NOTE {d.relative_to(chamber)}: its id is {slug.group(1)!r}; the file is "
                  f"named after the folder — rename both by hand if that matters")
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
        if any(path.resolve().is_relative_to(d) for d in skipped):
            continue  # a skipped project is left whole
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
        extra, errors = converter_extra(qlever_dir, qlever_dir.parent)
        if errors:
            print(f"  KEEP {rel}/: removing its md converter could lose data — "
                  + "; ".join(errors[:3]) + (f" and {len(errors) - 3} more" if len(errors) > 3 else ""))
            problems += 1
            continue
        if extra:
            names = ", ".join(str(p.relative_to(chamber)) for p in extra[:3])
            more = f" and {len(extra) - 3} more" if len(extra) > 3 else ""
            # Narrow it to the one folder that still needs it, when there is
            # one: nearest config wins, so everywhere else the framework's
            # converter then takes over.
            common = Path(os.path.commonpath([str(p.parent) for p in extra]))
            dest = common / ".qlever"
            others = sorted(k for k in _mapping(qlever_dir) if k not in ("md", ".md"))
            if others:
                # Moving the folder would take the converters for these
                # extensions away from the data they index.
                print(f"  KEEP {rel}/: its md converter also indexes {names}{more}, and it "
                      f"converts {', '.join(others)} too — split it by hand")
            elif common != qlever_dir.parent and not dest.exists():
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
