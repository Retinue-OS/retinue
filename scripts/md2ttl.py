#!/usr/bin/env python3
"""The project converter: Markdown project and goal files -> Turtle.

There is one project format for every chamber (docs/projects.md), and this is
its one converter. The framework installs it at the root of the chambers
volume (`chambers/.qlever/`, by scripts/emit-project-converter.py at boot), so
qlever-dir's nearest-config-wins lookup hands every chamber's `.md` files to
it without the chamber declaring anything. A chamber no longer ships a copy of
its own: copies drifted apart (three of them, each reading a slightly
different dialect), and a project in a chamber without one never reached the
dashboard at all.

The contract with qlever-dir is the usual one: invoked as `md2ttl.py
<input-file>`, emit Turtle on stdout; the source file keeps its own
path-derived named graph. A Markdown file that is not a project or goal yields
no output and exit 0, so it is simply not indexed.

The vocabulary is the one the framework's consumers query —
`scripts/web-gateway.py` (projects card, attention list), `scripts/agent-
self-review.py`, `scripts/recurring-projects.py` — `https://w3id.org/retinue/kb#`
and `urn:retinue:actor:<slug>`, the shape `scripts/discover-agents.py` gives
every AI agent (the two disagreeing was retinue-os/retinue#1; a field missing
from the map below was retinue-os/retinue#23). tests/test_project_vocabulary.py
cross-checks it against those queries.

What is read:

- **The format** (docs/projects.md): frontmatter with `type: project` (or
  `type: goal`) and `id: <slug>`; scalars, YAML block lists (`- item`), inline
  lists (`[a, b]`) and folded/literal scalars (`>-`, `|`) — the same reading
  as scripts/project_places.py's `read_frontmatter`, which the dashboard edits
  project files with (a test holds the two to agreement). Self-contained on
  purpose: this file runs inside the qlever-life container, which has
  python3's standard library and nothing from this repository.
- **The legacy layout**, until a chamber is migrated with
  scripts/migrate-projects.py: no `type`, `slug: <slug>` instead of `id`, the
  kind taken from the path (`/projects/` -> project, `/goals/` -> goal). Same
  subject IRI either way, so migrating a project keeps every link to it.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

KB = "https://w3id.org/retinue/kb#"
XSD = "http://www.w3.org/2001/XMLSchema#"
PROJECT_PREFIX = "urn:retinue:project:"
GOAL_PREFIX = "urn:retinue:goal:"
# Same shape scripts/discover-agents.py assigns every AI agent
# (<urn:retinue:actor:NAME>, derived from the agent definition's basename) —
# `current_actor` in a project's frontmatter is expected to name one of those,
# or a human/external actor slug in the same shape (e.g. `owner`).
ACTOR_PREFIX = "urn:retinue:actor:"

# frontmatter key -> (predicate local name, datatype).
# Datatype: None plain string, "boolean", "date" (an xsd:date, or xsd:dateTime
# for a full stamp; anything else falls back to a plain string), "goal" (an
# IRI for a slug, a string for prose).
# This is the field map the whole converter mechanism turns on: a key missing
# here is silently dropped, which is exactly how retinue-os/retinue#23 (the
# documented `resolved: true` escape hatch emitting no triple) happened.
SCALAR_FIELDS: dict[str, tuple[str, str | None]] = {
    "title": ("title", None),
    "goal": ("goal", "goal"),
    "current_next_action": ("currentNextAction", None),
    "waiting_since": ("waitingSince", "date"),
    "waiting_ended": ("waitingEnded", "date"),
    "expected_by": ("expectedBy", "date"),
    "started": ("started", "date"),
    "closed": ("closed", "date"),
    "paused": ("paused", "boolean"),
    "recurring": ("recurring", None),
    "next_due": ("nextDue", "date"),
    "status": ("status", None),
    "goal_status": ("goalStatus", None),
    "resolved": ("resolved", "boolean"),
    "category": ("category", None),
    # The Bin (issue #505): when the user threw the project out. Hidden from
    # every list and sweep; the Shredder deletes the file after the grace
    # period. A plain string: the stamp as written.
    "binned_at": ("binnedAt", None),
    # The Shelf (issue #505): when the user shelved a project that would
    # otherwise be on the Desk; it returns on its date (project_places.py).
    # And an agent's proposal to bin it: the reason (superseded | obsolete),
    # when, and the successor a superseded project names. Plain strings.
    "shelved_at": ("shelvedAt", None),
    "bin_proposed": ("binProposed", None),
    "bin_proposed_at": ("binProposedAt", None),
    "superseded_by": ("supersededBy", None),
    # The attention model's project properties (docs/attention-model.md): how
    # much it matters, where it belongs, what kind of thing it is, and the
    # lead time before its deadline. Plain strings; the dashboard parses them.
    "importance": ("importance", None),
    "sphere": ("sphere", None),
    "kind": ("kind", None),
    "remind_before": ("remindBefore", None),
}
# `due_day` is deliberately absent: docs/scheduling.md documents it as
# informational frontmatter nothing reads back (tests/test_project_vocabulary).

# frontmatter key -> (predicate local name, object kind) for list fields.
# "str" a string per entry, "actor" an actor IRI per slug, "link" an IRI for
# an absolute address and a string otherwise, "wiki" the target of a
# `[[wiki link]]` as a string.
LIST_FIELDS_TYPED: dict[str, tuple[str, str]] = {
    "tags": ("tag", "str"),
    "stakeholders": ("stakeholder", "actor"),
    "links": ("link", "link"),
    "emails": ("email", "wiki"),
}
# key -> predicate, the shape tests/test_project_vocabulary.py reads.
LIST_FIELDS: dict[str, str] = {k: v[0] for k, v in LIST_FIELDS_TYPED.items()}

KINDS = {"project": ("Project", PROJECT_PREFIX), "goal": ("Goal", GOAL_PREFIX)}

_FM_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(\n|\Z)", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z0-9_]+):[ \t]*(.*)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$")
_SLUG_RE = re.compile(r"^\w[\w.-]*$")  # Unicode word characters: an IRI may carry them
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse_frontmatter(text: str) -> dict:
    """A file's top-level frontmatter: scalars as strings (quotes stripped,
    folded ``>``/literal ``|`` blocks joined), block lists as lists of
    strings. Nested maps are not read. ``{}`` without a frontmatter block.

    The same reading as scripts/project_places.py's read_frontmatter (kept a
    copy, not an import: this file runs in the qlever-life container)."""
    m = _FM_RE.match(text or "")
    if not m:
        return {}
    out: dict = {}
    key = None
    mode = None  # "block" (>, |), "list" or None
    folded = True
    lines: list[str] = []

    def end() -> None:
        nonlocal mode, lines
        if mode == "block" and key is not None:
            out[key] = (" ".join(x for x in lines if x) if folded else "\n".join(lines)).strip()
        mode, lines = None, []

    for raw in m.group(1).split("\n"):
        if mode == "block" and (raw.startswith((" ", "\t")) or not raw.strip()):
            lines.append(raw.strip())
            continue
        if mode == "list":
            item = re.match(r"^\s*-\s+(.*)$", raw)
            if item:
                out[key].append(_unquote(item.group(1).strip()))
                continue
            if raw.startswith((" ", "\t")) or not raw.strip():
                continue
        end()
        km = _KEY_RE.match(raw)
        if not km:
            continue
        key, value = km.group(1), km.group(2).strip()
        if re.fullmatch(r"[>|][+-]?", value):
            mode, folded, lines = "block", value[0] == ">", []
        elif value == "":
            out[key] = []
            mode = "list"
        else:
            out[key] = _unquote(value)
    end()
    return out


def as_bool(raw: str) -> bool:
    """Same truthiness rule as recurring-projects.py's and project_places.py's
    `as_bool`, so a file reads the same way whichever side is looking."""
    return str(raw).strip().lower() in ("true", "yes", "1")


def as_list(raw) -> list[str]:
    """A list value -> its entries: a block list as read, or an inline `[a, b]`
    / `a, b`; each entry stripped of whitespace and quotes, empties dropped."""
    if isinstance(raw, list):
        items = raw
    else:
        text = str(raw or "").strip()
        if text.startswith("[") and text.endswith("]") and not text.startswith("[["):
            text = text[1:-1]
        items = text.split(",") if text else []
    out = []
    for part in items:
        part = str(part).strip().strip("'\"").strip()
        if part:
            out.append(part)
    return out


def actor_iri(raw: str) -> str:
    """`current_actor` frontmatter value -> its actor IRI.

    A bare slug (the common case: `current_actor: coach`) gets the standard
    prefix, matching discover-agents.py exactly. A value that already looks
    like an absolute IRI (a scheme, or an existing `urn:...`) is passed
    through unchanged rather than double-wrapped, so a project file that
    already spells out the full URI keeps working.
    """
    if _SCHEME_RE.match(raw):
        return raw
    return ACTOR_PREFIX + raw


def turtle_string(value: str) -> str:
    """Escape a Python string as a Turtle short string literal (RDF 1.1 §19.8,
    the same escaping N-Triples uses)."""
    out = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{out}"'


def turtle_iri(value: str) -> str | None:
    """`<value>`, or None for a value no IRI may carry (space, `<>"{}|^\\`)."""
    if not value or re.search(r'[\s<>"{}|^`\\]', value):
        return None
    return f"<{value}>"


def _wiki_target(value: str) -> str:
    m = re.fullmatch(r"\[\[(.*)\]\]", value.strip())
    return (m.group(1).split("|", 1)[0].strip() if m else value.strip())


def kind_of(fm: dict, path: str) -> str | None:
    """`project`, `goal` or None. `type` decides; without one, the legacy
    layout's path decides — but only for a file that carries a `slug`."""
    declared = fm.get("type")
    if isinstance(declared, str) and declared.strip():
        kind = declared.strip().lower()
        return kind if kind in KINDS else None
    if not isinstance(fm.get("slug"), str) or not fm["slug"].strip():
        return None
    low = "/" + path.replace("\\", "/").lower()
    if "/goals/" in low:
        return "goal"
    # A legacy project is its folder's overview.md (docs/projects.md); any
    # other file with a `slug:` under projects/ (a blog draft in a companion
    # folder) is no project.
    if "/projects/" in low and low.endswith("/overview.md"):
        return "project"
    return None


def render(fm: dict, fallback_id: str, path: str = "") -> str:
    """Render a project's or goal's frontmatter as Turtle. Returns "" when
    the file is neither, or carries no usable id."""
    kind = kind_of(fm, path)
    if kind is None:
        return ""
    cls, prefix = KINDS[kind]
    ident = ""
    for key in ("id", "slug"):
        value = fm.get(key)
        if isinstance(value, str) and value.strip():
            ident = value.strip()
            break
    if not ident:
        # No id: the file's name — or, for a legacy `<dir>/overview.md`, the
        # directory's, so two such files never share `urn:…:overview`.
        p = Path(path) if path else None
        if p is not None and p.stem.lower() in ("overview", "index", "readme"):
            ident = p.parent.name
        else:
            ident = fallback_id
    subj = turtle_iri(prefix + ident) if ident and _SLUG_RE.match(ident) else None
    if subj is None:
        return ""
    predicates = [f"a kb:{cls}"]

    current_actor = fm.get("current_actor")
    if isinstance(current_actor, str) and current_actor.strip():
        iri = turtle_iri(actor_iri(current_actor.strip()))
        if iri:
            predicates.append(f"kb:currentActor {iri}")

    for key, (name, datatype) in SCALAR_FIELDS.items():
        raw = fm.get(key)
        if not isinstance(raw, str) or raw == "":
            continue
        raw = raw.strip()
        if datatype == "boolean":
            literal = "true" if as_bool(raw) else "false"
            predicates.append(f'kb:{name} "{literal}"^^xsd:boolean')
        elif datatype == "date" and _DATE_RE.match(raw):
            predicates.append(f'kb:{name} "{raw}"^^xsd:date')
        elif datatype == "date" and _STAMP_RE.match(raw):
            predicates.append(f'kb:{name} "{raw}"^^xsd:dateTime')
        elif datatype == "goal" and _SLUG_RE.match(raw):
            predicates.append(f"kb:{name} <{GOAL_PREFIX}{raw}>")
        else:
            predicates.append(f"kb:{name} {turtle_string(raw)}")

    for key, (name, how) in LIST_FIELDS_TYPED.items():
        for entry in as_list(fm.get(key)):
            obj = None
            if how == "actor" and _SLUG_RE.match(entry):
                obj = turtle_iri(actor_iri(entry))
            elif how == "link" and _SCHEME_RE.match(entry):
                obj = turtle_iri(entry)
            elif how == "wiki":
                entry = _wiki_target(entry)
            if obj is None and entry:
                obj = turtle_string(entry)
            if obj:
                predicates.append(f"kb:{name} {obj}")

    body = " ;\n    ".join(predicates)
    return f"{subj}\n    {body} .\n"


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: md2ttl.py <input.md>", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    try:
        with path.open(encoding="utf-8") as fh:
            if fh.read(3) != "---":
                return 0  # no frontmatter: the common case, answered cheaply
            text = "---" + fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"md2ttl.py: {exc}", file=sys.stderr)
        return 1

    fm = parse_frontmatter(text)
    triples = render(fm, fallback_id=path.stem, path=str(path))
    if not triples:
        return 0  # not a project or goal (or no id) -> no triples, not an error

    sys.stdout.write(f"@prefix kb: <{KB}> .\n@prefix xsd: <{XSD}> .\n\n")
    sys.stdout.write(triples)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
