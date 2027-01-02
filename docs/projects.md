# Projects — one format for every chamber

*Read this before creating a project, changing how projects are stored, or
moving a chamber's projects. The fields the scheduler, the dashboard and the
attention model act on are explained where they act (`scheduling.md`,
`dashboard.md`, `attention-model.md`); this file is the format they share.*

A project is **one Markdown file** in a chamber's `projects/` folder. Every
chamber uses the same format, and one converter — the framework's — turns
every chamber's project files into the life store's `kb:Project` resources.
A chamber does not declare a converter for it and does not ship a copy.

## The file

```markdown
---
type: project
id: thermostat-bluetooth
title: Understand the smart thermostat's Bluetooth protocol
status: active
goal: thermostat-documented
current_actor: manufacturer
current_next_action: >-
  Wait for the manufacturer's answer about the pairing handshake,
  then repeat the capture.
waiting_since: 2026-06-20
expected_by: 2026-07-05
started: 2026-06-01
tags:
  - hardware
stakeholders:
  - owner
links:
  - https://example.org/thermostat-manual.pdf
---

What the project is, its state, what was decided — prose for people and
agents. Free structure (`## Background`, `## Open items`, …).

## Log

### 2026-06-20
- Asked the manufacturer about the handshake; capture saved under
  `thermostat-bluetooth/capture-2026-06-20.pcapng`.
```

- **Path:** `<chamber>/projects/<id>.md` (a chamber may group projects in
  subfolders under `projects/`). The file name is the `id`.
- **Material** that belongs to the project — drafts, documents, data,
  `.ttl` files — goes in a **companion folder** next to the file,
  `projects/<id>/`. The project file is always the `.md` beside it, never a
  file inside it.
- **The log** is the file's last section, `## Log`: dated entries, newest
  last, each a `### <date>` heading or a `- <date> — …` list item. The
  dashboard writes its own notes there (`project_places.append_log_note`)
  and a shredded project leaves a line in the logs of the projects linking to
  it, so keep it the last `##` section.
- **Which chamber:** the one whose remit the work belongs to — a company's
  work in that company's chamber, the owner's private matters in the
  owner's private chamber. A chamber's `INSTRUCTIONS.md` says what it holds;
  when two could fit, ask rather than guess.

## Frontmatter

Written as plain YAML: scalars, block lists (`- item`), inline lists
(`[a, b]`) and folded or literal text (`>-`, `|`). Nested maps are not read.

| key | meaning | in the store |
|---|---|---|
| `type` | `project` (required; `goal` for a goal file) | `rdf:type kb:Project` |
| `id` | stable kebab-case slug, the file name (required) | subject `urn:retinue:project:<id>` |
| `title` | one line | `kb:title` |
| `status` | `active`, `idea`, `done`, … — `done` takes it off the Desk | `kb:status` |
| `goal` | a goal's id, or one sentence of prose | `kb:goal` (IRI for an id, text for prose) |
| `current_actor` | who has the next move: `owner`'s slug, an agent's basename, a person's slug | `kb:currentActor` |
| `current_next_action` | what that move is | `kb:currentNextAction` |
| `waiting_since`, `expected_by` | dates of a wait | `kb:waitingSince`, `kb:expectedBy` |
| `started`, `closed` | dates | `kb:started`, `kb:closed` |
| `paused`, `recurring`, `next_due`, `remind_before`, `due_day`, `reminder_title`, `reminder_message` | resting and waking (`scheduling.md`) | `kb:paused`, `kb:recurring`, `kb:nextDue`, `kb:remindBefore` |
| `resolved` | `true` once done | `kb:resolved` |
| `importance`, `sphere`, `kind` | the attention model (`attention-model.md`) | same names |
| `shelved_at`, `binned_at`, `bin_proposed…`, `superseded_by` | Desk, Shelf and Bin (`dashboard.md`) | same names |
| `category`, `tags` | free grouping | `kb:category`, `kb:tag` |
| `stakeholders` | slugs of the people involved | `kb:stakeholder` (actor IRIs) |
| `links` | addresses (`https://…`, `gmail:…`) | `kb:link` |
| `emails` | wiki links to filed mails | `kb:email` |

A key not in the table stays in the file and reaches no query; add it to
`scripts/md2ttl.py` (and a consumer) when something should read it.

## Goals

Same format, `type: goal`, in a `goals/` folder: `id`, `title`,
`goal_status`, body. A project's `goal:` names a goal's id.

## The converter

`scripts/md2ttl.py` is the only project converter. At boot,
`scripts/emit-project-converter.py` installs a copy in
`chambers/.qlever/` (the root of the chambers volume, in no chamber's
repository) with `converters.json` `{"md": "md2ttl.py"}`. qlever-dir takes
each file's converter from the nearest `.qlever/converters.json` walking up to
that root, so every chamber's Markdown reaches it. A Markdown file that is no
project or goal yields nothing and is not indexed.

A chamber's own `.qlever/converters.json` that declares `md` still wins for
its folder and below, so keep one only for Markdown the framework's converter
does not cover (Markdown contacts, say), and **place it in that folder only**
(`contacts/.qlever/`), never at the chamber's root, where it would shadow the
framework's converter for the chamber's projects. Converters for other
extensions (`csv`, `json`) do not interfere: the lookup walks past a config
that declares no `md`.

**A converter change reaches existing files at the next full rebuild** of
the store (a restart of `qlever-life`, or a structural change), or when each
file is next edited: qlever-dir notices a changed source file, not a changed
converter.

**The legacy layout** — a folder per project with `overview.md` (`slug:`
instead of `id:`, no `type:`, kind from the path) and a separate `log.md` —
is still read (only `overview.md` itself: another file with a `slug:` under
`projects/`, a draft in a companion folder, is no project), to the same subject IRI, until the chamber is migrated.

## Migrating a chamber

```bash
python3 /workspace/scripts/migrate-projects.py /workspace/chambers/<name>          # plan
python3 /workspace/scripts/migrate-projects.py /workspace/chambers/<name> --apply  # write
```

Per project it renames `slug` to `id`, adds `type: project`, appends
`log.md` as `## Log` (a `# Log` title dropped, headings shifted so the
highest becomes `###`), moves `overview.md` to
`projects/<slug>.md` with `git mv`, and leaves anything else in the folder,
which becomes the companion folder. It re-points relative links
to a moved `overview.md` or `log.md` (from anywhere in the chamber), and the
moved file's own links. It removes the chamber's own `md` converter when that
converter indexes nothing the framework's does not — found by running both
over the chamber's Markdown, the chamber's as declared (arguments included),
and comparing the predicates each states per file — and otherwise moves it
down into the one folder that still needs it (`NARROW`, only when its
`converters.json` maps `md` alone), or keeps it and says so (`KEEP`). A
converter that fails on a file, or states a predicate the framework's does not
for a file both convert, is kept and the run exits 1: removing it could lose
data, and only a person can split it. The comparison needs `rdflib` (in the
image); where it is missing, the converter is kept too. Before touching anything it skips (and
reports) a project with uncommitted or untracked files, and leaves it whole —
its links are not rewritten either; it exits 1 then. A legacy project in a
subfolder (`projects/<group>/<slug>/overview.md`) and an `id` that differs
from its folder name are reported (`NOTE`) for a hand move. It does not commit: review with `git diff`, then
commit per the chamber's branch policy (a folder reorganisation is Tier 3
there, so a PR).
