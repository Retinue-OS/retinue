#!/usr/bin/env python3
"""One project format for every chamber (docs/projects.md).

- scripts/md2ttl.py reads the format's frontmatter as the dashboard does
  (scripts/project_places.py's read_frontmatter: block lists, folded
  scalars), and the legacy layout (`slug:`, kind from the path) to the same
  subject IRI;
- it emits valid Turtle for awkward values: a goal written as prose, an id
  no IRI can carry, a file with no frontmatter;
- scripts/emit-project-converter.py installs it at the chambers root,
  write-if-changed;
- scripts/migrate-projects.py turns a legacy project directory into one file
  with its log as `## Log`, keeps companion files, drops a chamber converter
  that only handled projects and keeps one that does more.

    python3 tests/test_project_format.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import md2ttl  # noqa: E402
import project_places  # noqa: E402

failures: list[str] = []


def check(label: str, got, want) -> None:
    if got == want:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}: got {got!r}, want {want!r}")
        failures.append(label)


def load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def triples(path: Path) -> set[tuple[str, str, str]]:
    """Converter output for ``path``, parsed by rdflib when available, else
    by a line reader good enough for this converter's own output."""
    out = subprocess.run([sys.executable, str(SCRIPTS_DIR / "md2ttl.py"), str(path)],
                         capture_output=True, text=True, check=True).stdout
    if not out:
        return set()
    import rdflib  # the CI installs it (tests.yml)
    g = rdflib.Graph()
    g.parse(data=out, format="turtle")
    return {(str(s), str(p).rsplit("#", 1)[-1], str(o)) for s, p, o in g}


FORMAT = """---
type: project
id: demo-project
title: "Demo: a project"
goal: demo-goal
current_actor: ara
current_next_action: >-
  Wait for the reply,
  then file it.
tags:
  - alpha
  - beta
stakeholders:
  - owner
links:
  - https://example.org/a
  - not a link
emails:
  - "[[mail-note-2026-12-01]]"
paused: false
---

Body.

## Log

- 2026-12-01 — started.
"""

LEGACY = """---
slug: demo-project
title: "Demo: a project"
current_actor: owner
current_next_action: >-
  Do it.
---
"""


def triples_of(path: Path, text: str) -> set:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return triples(path)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        S = md2ttl.PROJECT_PREFIX + "demo-project"

        print("the format")
        f = tmp / "projects" / "demo-project.md"
        f.parent.mkdir()
        f.write_text(FORMAT)
        t = triples(f)
        check("typed kb:Project", (S, "type", md2ttl.KB + "Project") in t, True)
        check("folded next action joined",
              (S, "currentNextAction", "Wait for the reply, then file it.") in t, True)
        check("block-list tags", {o for s, p, o in t if p == "tag"}, {"alpha", "beta"})
        check("stakeholder as actor IRI",
              (S, "stakeholder", md2ttl.ACTOR_PREFIX + "owner") in t, True)
        check("links: IRI for an address, string otherwise",
              {o for s, p, o in t if p == "link"}, {"https://example.org/a", "not a link"})
        check("emails: wiki-link target",
              {o for s, p, o in t if p == "email"}, {"mail-note-2026-12-01"})
        check("goal slug as goal IRI", (S, "goal", md2ttl.GOAL_PREFIX + "demo-goal") in t, True)

        fm_conv = md2ttl.parse_frontmatter(FORMAT)
        fm_dash = project_places.read_frontmatter(FORMAT)
        check("converter reads the frontmatter exactly as the dashboard does",
              fm_conv, fm_dash)

        print("\nthe legacy layout")
        d = tmp / "legacy" / "projects" / "demo-project"
        d.mkdir(parents=True)
        (d / "overview.md").write_text(LEGACY)
        t = triples(d / "overview.md")
        check("same subject IRI as the format", (S, "type", md2ttl.KB + "Project") in t, True)
        (tmp / "legacy" / "notes.md").write_text(LEGACY)
        check("slug outside projects/ or goals/: nothing", triples(tmp / "legacy" / "notes.md"),
              set())

        print("\nawkward values")
        odd = tmp / "projects" / "odd.md"
        odd.write_text("---\ntype: project\nid: odd\ngoal: Get the ring replaced.\n"
                       "current_actor: owner\nwaiting_since: soon\n---\n")
        t = triples(odd)
        g = md2ttl.PROJECT_PREFIX + "odd"
        check("prose goal kept as text", (g, "goal", "Get the ring replaced.") in t, True)
        check("a non-date waiting_since stays a string", (g, "waitingSince", "soon") in t, True)
        bad = tmp / "projects" / "bad.md"
        bad.write_text("---\ntype: project\nid: has space\n---\n")
        check("an id no IRI can carry: nothing", triples(bad), set())
        plain = tmp / "plain.md"
        plain.write_text("# Just a note\n")
        check("no frontmatter: nothing", triples(plain), set())

        print("\nthe installer")
        emit = load("emit_project_converter", "emit-project-converter.py")
        chambers = tmp / "chambers"
        chambers.mkdir()
        written = emit.install(chambers)
        check("first run writes both files", sorted(p.name for p in written),
              ["converters.json", "md2ttl.py"])
        check("converters.json maps md", json.loads(
            (chambers / ".qlever" / "converters.json").read_text()), {"md": "md2ttl.py"})
        check("the copy is the converter",
              (chambers / ".qlever" / "md2ttl.py").read_text(),
              (SCRIPTS_DIR / "md2ttl.py").read_text())
        check("second run writes nothing", emit.install(chambers), [])

        print("\nthe migration")
        mig = load("migrate_projects", "migrate-projects.py")
        ch = tmp / "chamber"
        p = ch / "projects" / "demo-project"
        p.mkdir(parents=True)
        (p / "overview.md").write_text(LEGACY + "\nBody.\n")
        (p / "log.md").write_text("# Log — demo\n\n## 2026-12-01\n- started.\n"
                                  "```\n# not a heading\n```\n")
        (p / "links.ttl").write_text("")
        q = ch / "projects" / "other"
        q.mkdir()
        (q / "overview.md").write_text(LEGACY.replace("demo-project", "other"))
        # A project directory that only empties out once moved:
        e = ch / "projects" / "empty"
        e.mkdir()
        (e / "overview.md").write_text(LEGACY.replace("demo-project", "empty"))
        (ch / ".qlever").mkdir()
        (ch / ".qlever" / "converters.json").write_text('{"md": "md2ttl.py"}')
        (ch / ".qlever" / "md2ttl.py").write_text('kind = "project"\n')
        # A sub-chamber whose converter also indexes contacts: narrowed to
        # the contacts folder, so its projects reach the framework's.
        sub = ch / "private"
        (sub / ".qlever").mkdir(parents=True)
        (sub / ".qlever" / "converters.json").write_text('{"md": "conv.py"}')
        (sub / ".qlever" / "conv.py").write_text(
            "import sys\n"
            "if '/contacts/' in sys.argv[1]:\n"
            "    print('<urn:x:c> a <urn:x:Contact> .')\n")
        (sub / "contacts").mkdir()
        (sub / "contacts" / "mara.md").write_text("---\ntype: contact\nid: mara\n---\n")
        (q / "notes.md").write_text("See [the log](../demo-project/log.md) and "
                                     "[overview](overview.md) and [web](https://x.org/a).\n")

        mig.plan_and_apply(ch, apply=False)
        check("dry run changes nothing", (p / "overview.md").exists(), True)
        code = mig.plan_and_apply(ch, apply=True)
        check("exit 0", code, 0)
        out = (ch / "projects" / "demo-project.md").read_text()
        check("type first, slug renamed id", out.startswith("---\ntype: project\nid: demo-project\n"),
              True)
        check("log merged as ## Log, headings demoted",
              "## Log\n\n### 2026-12-01\n- started." in out, True)
        check("a heading inside a code fence is left alone", "# not a heading" in out
              and "## not a heading" not in out, True)
        check("companion files stay", (p / "links.ttl").exists(), True)
        check("overview.md and log.md are gone",
              ((p / "overview.md").exists(), (p / "log.md").exists()), (False, False))
        check("companion notes stay", (q / "notes.md").exists(), True)
        check("links to a moved log and overview re-pointed, others kept",
              (q / "notes.md").read_text(),
              "See [the log](../demo-project.md#log) and [overview](../other.md) and "
              "[web](https://x.org/a).\n")
        check("the project-only chamber converter is removed", (ch / ".qlever").exists(), False)
        check("a converter that does more is narrowed to where it is needed",
              ((sub / ".qlever").exists(), (sub / "contacts" / ".qlever" / "conv.py").exists()),
              (False, True))
        t = triples(ch / "projects" / "demo-project.md")
        check("migrated file converts to the same subject",
              (S, "type", md2ttl.KB + "Project") in t, True)
        check("the dashboard's log writer appends inside the merged section",
              project_places.append_log_note(out, "- 2026-12-02 — more.").rstrip()
              .endswith("- 2026-12-02 — more."), True)
        check("an emptied directory is removed", e.exists(), False)
        check("a second run finds nothing left", mig.find_legacy(ch), ([], []))

        print("\nthe migration in a git repository")
        g = tmp / "gitchamber"
        for name in ("clean", "edited", "new"):
            (g / "projects" / name).mkdir(parents=True)
            (g / "projects" / name / "overview.md").write_text(LEGACY.replace("demo-project", name))
            (g / "projects" / name / "log.md").write_text("# Log\n\n## 2026-12-01\n- x\n")
        run = lambda *a: subprocess.run(["git", "-C", str(g), *a], check=True,
                                        capture_output=True)
        run("init", "-q")
        run("-c", "user.email=t@t", "-c", "user.name=t", "add", "projects/clean", "projects/edited")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x")
        (g / "projects" / "edited" / "log.md").write_text("# Log\n\n## 2026-12-02\n- y\n")
        code = mig.plan_and_apply(g, apply=True)
        check("exit 1 when a project was skipped", code, 1)
        check("a clean project moves", (g / "projects" / "clean.md").exists(), True)
        check("an edited one is left whole",
              ((g / "projects" / "edited.md").exists(),
               (g / "projects" / "edited" / "log.md").exists()), (False, True))
        check("an untracked one is left whole",
              ((g / "projects" / "new.md").exists(),
               (g / "projects" / "new" / "overview.md").exists()), (False, True))

        print("\nthe review's cases (#543)")
        check("a log starting with an entry keeps it",
              mig.log_section("# 2026-12-01\n- a\n"), "## Log\n\n### 2026-12-01\n- a\n")
        check("an entry titled # Log <date> keeps its date",
              mig.log_section("# Log 2026-12-01\n- a\n"), "## Log\n\n### Log 2026-12-01\n- a\n")
        check("# Log over # entries: entries become ###",
              mig.log_section("# Log\n\n# 2026-12-01\n- a\n## detail\n"),
              "## Log\n\n### 2026-12-01\n- a\n#### detail\n")
        check("a slug in a companion file is no project",
              triples_of(tmp / "legacy" / "projects" / "demo-project" / "post.md",
                         "---\nslug: my-post\n---\n"), set())

        def chamber_with(conv_json, files):
            c = Path(tempfile.mkdtemp(dir=tmp))
            (c / ".qlever").mkdir()
            (c / ".qlever" / "converters.json").write_text(json.dumps(conv_json))
            for rel, text in files.items():
                (c / rel).parent.mkdir(parents=True, exist_ok=True)
                (c / rel).write_text(text)
            return c

        contact = {"contacts/mara.md": "---\ntype: contact\nid: mara\n---\n"}
        # A converter that fails is kept, not removed.
        c = chamber_with({"md": "conv.py"}, {".qlever/conv.py": "import nosuchmodule\n", **contact})
        check("a failing converter: exit 1", mig.plan_and_apply(c, apply=True), 1)
        check("a failing converter is kept", (c / ".qlever" / "conv.py").exists(), True)
        # An executable shell converter runs as declared, arguments included.
        c = chamber_with({"md": "conv.sh --flag"}, {
            ".qlever/conv.sh": "#!/bin/sh\n[ \"$1\" = --flag ] || exit 3\n"
                               "case \"$2\" in */contacts/*) echo '<urn:x:c> a <urn:x:C> .';; esac\n",
            **contact})
        os.chmod(c / ".qlever" / "conv.sh", 0o755)
        mig.plan_and_apply(c, apply=True)
        check("a shell converter with args is run as declared and narrowed",
              (c / "contacts" / ".qlever" / "conv.sh").exists(), True)
        # A mixed mapping is never narrowed.
        c = chamber_with({"md": "conv.py", "csv": "s.py"}, {
            ".qlever/conv.py": "import sys\nif '/contacts/' in sys.argv[1]: print('<urn:x:c> a <urn:x:C> .')\n",
            ".qlever/s.py": "", **contact})
        mig.plan_and_apply(c, apply=True)
        check("a converter that also maps csv stays where it is",
              ((c / ".qlever" / "s.py").exists(), (c / "contacts" / ".qlever").exists()),
              (True, False))
        # An extra predicate on a project file keeps the converter.
        budget = {
            ".qlever/conv.py": "import sys\nprint('<urn:retinue:project:x> <urn:x:budget> \"5\" .')\n",
            "projects/x.md": "---\ntype: project\nid: x\n---\n"}
        c = chamber_with({"md": "conv.py"}, budget)
        mig.plan_and_apply(c, apply=True)
        check("a converter stating an extra predicate is not removed",
              (c / ".qlever" / "conv.py").exists(), True)
        # Without rdflib that comparison cannot run: kept, not removed.
        c = chamber_with({"md": "conv.py"}, budget)
        had = sys.modules.get("rdflib")
        sys.modules["rdflib"] = None  # makes `import rdflib` fail
        try:
            code = mig.plan_and_apply(c, apply=True)
        finally:
            if had is None:
                del sys.modules["rdflib"]
            else:
                sys.modules["rdflib"] = had
        check("without rdflib: exit 1 and the converter is kept",
              (code, (c / ".qlever" / "conv.py").exists()), (1, True))

    if failures:
        print(f"\n{len(failures)} check(s) FAILED")
        return 1
    print("\nall project-format checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
