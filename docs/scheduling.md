# Scheduling — data refresh, agent jobs, and the project alarm clocks

*Reference depth for the "Data refresh", "Scheduled tasks" and project-parking
digests in `CLAUDE.md`. Read this before adding or editing a `.refresh.json` /
`.schedule.json`, changing the self-review, recurring-projects or
memory-compact jobs, or debugging why a resting project did not wake.*

## Data refresh (`.refresh.json`)

External data sources (a wearable's cloud account, a bank export) are kept up to date by the generic refresh
dispatcher at `/workspace/scripts/refresh.py`. `--ensure <source-id>` is a
no-op when the source was updated within its configured `max_age_seconds`;
when stale it fetches synchronously, commits the result, and pushes — so the
current session always works with current data.

Any chamber may declare refreshable sources in a **`.refresh.json`** at its
root (`chambers/<chamber>/.refresh.json`); the entrypoint starts a dispatcher
per chamber. Example:

```json
{
  "sources": [
    {
      "id": "wearable",
      "command": "python3 .retinue/scripts/wearable/sync.py",
      "max_age_seconds": 86400,
      "lock_path": "/tmp/refresh-wearable.lock"
    }
  ]
}
```

The command is the chamber's own: it runs with the chamber as working
directory and `CHAMBER_DIR` set to it, so the fetch script lives in the
chamber (here `.retinue/scripts/wearable/sync.py`) and the framework knows
nothing about the source. Credentials the command needs are the
deployment's to pass and to name in `RETINUE_SESSION_ENV_EXTRA`
(`contributing.md`, "Session environment").

Per-source state (last successful run) is stored in
`chambers/<chamber>/.refresh/<id>.json`. On container start the dispatcher runs
all stale sources in the background; its log is appended to
`chambers/<chamber>/.refresh/startup.log`.

## Scheduled agent tasks (`.schedule.json`)

Recurring **agent** tasks (as opposed to data freshness) are driven by
`/workspace/scripts/scheduler.py`, a daemon forked by the entrypoint in
remote-control mode. Each mounted chamber declares its own jobs in
**`chambers/<chamber>/.schedule.json`**; the scheduler runs each on its
`interval_seconds`. A job either dispatches an agent task via `prompt`
(run as a fresh `claude -p` session, so it reads `CLAUDE.md` and Ara can route
to a subagent) or runs a shell `command`.

```json
{
  "jobs": [
    {
      "id": "<chamber>-mailbox",
      "prompt": "Dispatch the <chamber>'s subagent to check its mailbox and handle new mail.",
      "interval_seconds": 1800,
      "enabled": true,
      "run_at_start": false
    }
  ]
}
```

Instead of `interval_seconds`, a job may be timed by the calendar — see
"Calendar triggers" below.

`interval_seconds` is measured **completion to next start**, not start to
start: the scheduler writes a job's state once it has finished running, so a
job's own run time is extra spacing on top of the interval, not part of it.

A prompt job may pin its model with an optional `"model"` field, which
supports `${VAR:-default}` expansion and overrides the tier default (see
`docs/model-routing.md`). Per-job state lives outside the chambers (default
`/root/.retinue/scheduler/<id>.json`, log `scheduler.log`) so it creates no git
noise. The manifest is re-read every tick, so adding or editing a
`.schedule.json` takes effect without a restart. Tunables:
`SCHEDULER_TICK_SECONDS`, `SCHEDULER_JOB_TIMEOUT`, `SCHEDULER_STATE_DIR`.

A job may also declare an optional `"retry_after_seconds"`: when the last
recorded run did **not** end in `status: "success"` (a failure, a timeout, an
internal error), the job becomes due after that many seconds instead of the
full `interval_seconds`. Leaving it unset is the safe default — a failed run
stays due at exactly the same point a successful one would have been, so one
bad run costs at most its own interval rather than turning into a retry storm.
Set it on a job whose failures tend to be transient (a rate-limited API, a
flaky upstream) so a whole `interval_seconds` slot (a day, for a daily job)
isn't burned on one bad run:

```json
{
  "id": "herald-fetch",
  "command": "python3 /workspace/scripts/herald-fetch.py",
  "interval_seconds": 86400,
  "retry_after_seconds": 900
}
```

A command job that works through a backlog in **bounded slices** exits with
code **75** (sysexits' `EX_TEMPFAIL`) to say "this slice is done, more remains".
The scheduler records that as `status: "partial"` — logged as `[partial]`, not
`[fail]`. A job pairs it with `"resume_after_seconds"`: after a partial run it
is due again after that many seconds rather than after its full interval. That
is how `memory-compact` drains a backlog: each run writes at most its per-run
cap of topic summaries, records what it did, and comes back for the rest,
so no single run has to fit the whole backlog into one budget.
`resume_after_seconds` is consulted for `partial` **only**. It is deliberately
not `retry_after_seconds`: a run whose model session *fails* must not be
re-spawned every few minutes on a knob meant for resuming honest work, and a
day of ten-minute retries of a failing session is a lot of credits. (A
`partial` run is still "not success", so `retry_after_seconds` alone also
brings it forward, for a job that wants one knob for both.) A job with neither
simply waits its interval. The framework's base manifest carries one such job,
and a chamber's own command job may opt in the same way:

```json
{
  "id": "memory-compact",
  "command": "python3 /workspace/scripts/memory-compact.py",
  "interval_seconds": 604800,
  "resume_after_seconds": 3600,
  "timeout_seconds": 3600
}
```

A job may also declare an optional `"timeout_seconds"` to override the global
`SCHEDULER_JOB_TIMEOUT` for that one job. This is a backstop for a job whose
*single* unit of work is long, not a way to fit a backlog into one run — a run
that must finish everything is killed the moment the backlog outgrows any
budget, and a killed run persists nothing it had not already written. Prefer
slices and `resume_after_seconds` where the work divides.

```json
{
  "id": "inbox-sweep",
  "command": "python3 /workspace/scripts/inbox-sweep.py",
  "interval_seconds": 3600,
  "timeout_seconds": 3600
}
```

The value must be a **positive** integer. An omitted or `null` field simply
uses `SCHEDULER_JOB_TIMEOUT`. A present-but-unparseable or non-positive value
is treated as a malformed manifest: the scheduler logs a warning and falls back
to the global timeout rather than disabling the kill, because one un-killable
job would wedge the single-threaded tick loop behind it.

### Calendar triggers

A job that names `at` runs at times of day rather than on an interval, and
needs no `interval_seconds` (`scripts/calendar_trigger.py`):

```json
{
  "id": "<chamber>-weekly-review",
  "prompt": "Dispatch the <chamber>'s subagent for the weekly review.",
  "at": "08:40",
  "days": "mon",
  "tz": "Europe/Zurich",
  "lead": "2h"
}
```

| Field | |
|---|---|
| `at` | `"HH:MM"`, or a list of them |
| `days` | weekdays as the focus schedule writes them — `"mon-fri"`, `"mon,wed,fri"`, `"sat, sun"`, `"weekend"`, a list; default every day |
| `date` | instead of `days`: a one-off `"YYYY-MM-DD"`, or a list |
| `tz` | an IANA zone; default the instance's (`ATTENTION_TZ`, else `RETINUE_DISPLAY_TZ`, else `TZ`) |
| `lead` | how late a slot may still fire: `30m`, `2h`, `1d` (at most `7d`); default `15m` |

Times are wall-clock times in the zone, so a daily 07:00 stays 07:00 across
a daylight-saving change. A time inside the spring-forward gap (02:30 in most
of Europe) fires once, the gap's length later (03:30); a time that occurs
twice in autumn fires once, at its first occurrence.

**The missed-slot rule.** Each slot fires once. A slot the scheduler finds
within its `lead` fires — so a container that was down over 07:00 and is
back at 07:10 fires it on start — while one found later is skipped, logged
as `[missed]` and recorded (`status: "missed"`), never fired late. Slots from
before the job was first seen never fire (for an app job, before it was
registered). State adds `since` and `last_slot` to the job's state file.
The other optional fields (`model`, `timeout_seconds`, …) apply as for any
job; `retry_after_seconds` and `resume_after_seconds` are interval notions
and are not consulted.

**App jobs.** Chamber apps (`docs/chamber-apps.md`) register reminders and
prompt jobs through the dashboard; each app's jobs live in
`$CHAMBER_APPS_STATE_DIR/<chamber>/<app>/schedule.json` (default
`/root/.retinue/apps/`), which the scheduler loads beside the manifests with
ids `app:<chamber>:<app>:<id>`. A reminder runs no agent: firing it is one
request to the gateway (`/internal/apps/reminders/fire`), which makes it an
attention item; if the gateway does not take it, the slot is tried again
while within its lead. Reminders run on a loop of their own
(`SCHEDULER_REMINDER_TICK_SECONDS`, default 15), beside the one that runs
prompt and command jobs inline, so a long job never holds a reminder back
past its lead. App jobs never run a `command`.
`python3 /workspace/scripts/scheduler.py --list` prints every job — id,
kind, trigger, next run, owner (`base`, `chamber <name>`, `app
<chamber>/<app>`).

Besides the per-chamber manifests, the scheduler always loads a **framework base
manifest** at `/workspace/.schedule.json` for cross-cutting jobs that belong to
the framework itself rather than any single chamber. A chamber manifest cannot
shadow a base job id (first-seen wins).

**A retired job: e-mail triage.** Chambers used to declare jobs that ran
`scripts/triage-gate.py frequent` / `daily`. E-mail triage is retired — mail
is mirrored and gated on arrival by the mail gateway (docs/mail-chats.md) —
and the script is a stub that prints a one-line notice and exits 0, so a job
still declared succeeds and does nothing. Remove such jobs from the chamber's
`.schedule.json`; `scripts/migrate-triage.py` reports the ones it finds.

## Agent self-review (proactivity over own backlog)

Every other scheduled job is **reactive** — it fires on something that
arrived (a file in an inbox, a feed to fetch), or on a calendar date. Nothing wakes an agent to work down projects where
the ball is already in *its* court, so such a project stays invisible until a
human pokes it. The **`agent-self-review`** base job closes that gap.

It is a scheduler `command` job — so the scheduler spends **no Claude credits**
to invoke it — that runs `scripts/agent-self-review.py`. The script's gate is a
plain SPARQL `SELECT` against the life store (also free): unresolved `kb:Project`
whose `kb:currentActor` is typed `kb:AiAgent` (a project in the Bin, `kb:binnedAt`,
is never swept — neither here nor by `recurring-projects`; nor is one the user
shelved, `shelved_at`, until its date brings it back — the script also reads
each matching file, so a converter that maps neither key changes nothing). An **empty result spawns nothing**
— zero credits when no agent owes work. Only on a non-empty result does it start
a single `claude -p` session, handed the already-fetched tuples so the agent does
not re-query; the agent then does each next action or opens a dashboard
conversation with a concrete proposal, routing each project to its owning agent.

Two facts make this work, both **derived, never hand-maintained**:

- **Who is an AI agent** is store-native. At boot, `scripts/discover-agents.py`
  walks the same three agent locations the entrypoint knows (core personas in
  `/workspace/agents/`, the core subagent in `/workspace/.claude/agents/`, and
  chamber agents in `chambers/*/.retinue/agents/`), plus Ara (the main-session
  persona, defined in `CLAUDE.md`, so seeded explicitly), and emits an
  N-Triples registry typing each `urn:retinue:actor:<name>` as `kb:AiAgent`. It
  writes to a framework-owned path under the chambers root (`_generated/`) so the
  life store indexes it. Human/external actors (`reto`, an `iv-stelle`, a
  correspondent) have no agent definition, so they never match — the AI-vs-human
  distinction falls out of the join, not a list. The emit is **deterministic**
  (sorted N-Triples, no blank nodes) and **write-if-changed**, so an unchanged
  roster never triggers a qlever-dir rebuild.
- **The actor URI is the agent's basename.** When a project is parked on an
  agent, its frontmatter's `current_actor` must carry the agent's basename
  (`coach`, `ari`, `ara`, …) — the same string the registry types. This is the
  one convention the mechanism depends on: a project parked on an agent under
  any other name is invisible to the sweep.

## Waking resting projects (cadences and deadlines)

A project that rests until a date is invisible until something wakes it. The
**`recurring-projects`** base job is that alarm clock. Like `agent-self-review`,
it is a scheduler `command` job (so the scheduler spends **no Claude credits**)
whose gate is a plain SPARQL `SELECT` against the life store (also free) — run
by `scripts/recurring-projects.py`. "Which resting project wants attention
today?" is a store question, not a per-chamber filesystem scan: every chamber's
project frontmatter is already in the store, so one query covers notes,
operations, and any chamber added later.

Both kinds of resting project rest as `paused: true` (the dashboard card hides
them; unlike `status: done` they stay alive and queryable).

**Standing cadences** — an action due a day each month (an IV assistance-cost
filing) or each quarter (a VAT return):

```yaml
recurring: monthly | quarterly
due_day: 8                 # informational: day of the period the action is due
next_due: 2026-09-08       # the date it wakes up
paused: true               # resting between cadences
reminder_title: …          # optional; shown when it wakes
reminder_message: …        # optional; kept in the file, never in this code
```

**One-off deadlines** — a single future date: a follow-up ("check on 29 August
whether the second weighing happened"), or a statutory deadline years out. No
new vocabulary is needed, because `expected_by` already means exactly this; it
just has to be acted on. Such a project declares **no** `recurring` cadence:

```yaml
expected_by: 2028-10-01    # the date this wants attention
remind_before: 3m          # optional lead time: 10 / 10d / 2w / 3m
paused: true
```

By default a deadline wakes **on** `expected_by`, which is what that field means
for a follow-up. A deadline that needs acting on *before* it arrives says so
with `remind_before` (days / weeks / calendar months) — waking early is the
project's explicit choice, not a default that shifts every follow-up in every
chamber. A date already in the past wakes on the next run, so nothing is lost
when the container was down on the day. When a project carries both a cadence
and an `expected_by`, the cadence wins: the deadline is then the end of the
whole standing arrangement, not the next occurrence.

The store carries these through the project converter, which maps
`recurring`/`next_due`/`expected_by` (in `md2ttl.py`'s scalar table,
`docs/projects.md`);
`remind_before` need not be mapped, since it is read from the file. `due_day`
need not be mapped either: unlike `remind_before` it is never read back by any
code, from the store or the file — it is a plain annotation in the frontmatter
for whoever next advances `next_due` by hand, and `recurring-projects.py`'s own
SELECT does not ask the store for it. The store is
read-only, so the job splits **detect** (the free, chamber-agnostic SELECT,
which returns each candidate with its `file:` named graph) from **reactivate**
(resolve the graph to the file, flip `paused: false` and set `waiting_since`,
open one dashboard conversation with the project's own reminder text). It leaves
the file's existing `current_actor` untouched — a resting project already has
its owner set, so no owner identity is hardcoded in this public-repo script. It
does **not** advance `next_due` — that happens when the human marks the cadence
done (via Ara), so an overdue period stays active rather than silently skipping.

De-dup needs no state file: the gate requires `paused: true`, so a reactivated
project no longer matches. **The file, not the store, is the authority** — it is
re-read just before acting, which closes any store-lag window and, importantly,
is where `resolved: true` / `status: done` are actually checked: a chamber's
converter maps only the keys it chose, so a finished project may carry no
`kb:resolved` in the store at all. The query's own exclusions are an
optimisation, not the guarantee.

The reminder wording lives in the project frontmatter, not in framework code —
this public repo carries no chamber-specific or personal text.

**Shelved by the user** (issue #505). A project the user put on the Shelf from
the dashboard carries `shelved_at` and rests without being paused. Its date is
the same as a paused one's — `next_due` for a cadence, else `expected_by` less
`remind_before` (`project_places.shelf_return`) — and on it this job clears
`shelved_at` and nothing else: no reminder thread, since a shelved project
never left the attention list, where that date is its deadline already. The
gate finds such projects through `kb:shelvedAt` (mapped by the project
converter, `md2ttl.py`); a chamber whose own converter does not map it has its shelved
projects come back by the dashboard's reading of the same rule, with
`shelved_at` left in the file until the user moves it. Waking a paused project
also ends a shelving made meanwhile. Dashboard places: `docs/dashboard.md`,
"Desk, Shelf and Bin".

## Compacting the memory log

The **`memory-compact`** base job (`scripts/memory-compact.py`) folds memory
entries older than two weeks into topic summaries, weekly. Same pattern again:
a scheduler `command` job whose gate is a free SPARQL `SELECT` — memory.py's
own recall query — and **no qualifying topic spawns nothing**. Otherwise it
starts one tool-less `claude -p` on the **frontier tier**, since judging
what of a topic still holds is Ara senior's work and `memory.py compact`
refuses anything lower; the session only answers with a plan, which the job
holds to the payload and hands to `compact` itself. It is the one base job that uses
both opt-in waits: `timeout_seconds` of an hour for a session over ten
summaries, and `resume_after_seconds` of an hour after a run its per-run cap
cut short (exit 75), so a backlog drains the same day rather than a week per
slice. Clustering, payload, idempotence and its failure alert:
`docs/memory.md`, "The compaction job".

## Draining chamber inboxes (`.inbox.json`)

An inbox is a letterbox, not a shelf: the user drops a file in, an agent takes
it out. The Archivist's "Processing an inbox" rules say exactly *how* a dropped
file is filed and *where* it goes, and a chamber's `.inbox.json` declares the
paths — but for a long time nothing said *when*, so a chamber inbox only ever
emptied when a human happened to ask, and one quietly accumulated months of
files. The **`inbox-sweep`** base job is the missing trigger.

Like the other two base jobs it is a scheduler `command` job (so the scheduler
spends **no Claude credits**), running `scripts/inbox-sweep.py`. Its gate is a
filesystem scan rather than a SPARQL SELECT — an unfiled document is by
definition not yet in the store, so the store cannot be asked about it. **All
inboxes empty spawns nothing.** Only when a declared inbox holds files does it
start a single `claude -p` session, handed the listing it already scanned, which
dispatches the Archivist per chamber. It runs on the **router tier**
(`RETINUE_ROUTER_MODEL`): the session's whole job is to route files to the
Archivist, which is inside junior's whitelist, unlike self-review's judgement
work.

Any chamber may declare inboxes in an **`.inbox.json`** at its root; a chamber
without one is simply never swept. The `inboxes` array is what this job reads:

```json
{
  "inboxes": [
    {
      "id": "documents",
      "path": "documents/inbox",
      "description": "Scanned letters and exports awaiting filing, …"
    }
  ],
  "destinations": [
    {
      "path": "documents/invoices/",
      "description": "Invoices, one file per invoice.",
      "source": "manifest"
    }
  ]
}
```

`destinations` is the filing side of the contract, read by the Archivist (and
by a chamber's own extraction guidance) to decide where a file goes; the sweep
only checks that every destination stays inside the chamber before it
dispatches anything. A malformed `.inbox.json` skips that one chamber with a
warning rather than failing the sweep — the other chambers' letterboxes are
still worth emptying.

**The re-spawn guard.** Step 4 of the Archivist's "Processing an inbox" tells it to
*leave* a file it cannot classify in the inbox and report it. That is correct
behaviour, but it means a naive gate would find the same file every hour and
spawn a session every hour, forever — a slow credit leak with no end state. So
the sweep records, **per file**, what a session that exited cleanly has already
seen (name, size and mtime, in `/root/.retinue/inbox-sweep/state.json`, outside
the chambers like the scheduler's own state), and hands a session only the files
that are new or changed since. A file left behind stays settled while it lies
there unchanged: an arrival in another inbox, or right beside it, spawns a
session for the newcomer alone. (The guard used to be one fingerprint of the
whole listing, so any arrival anywhere handed every leftover over again — and
each such session raised another dashboard thread about the same document.)
Overwriting a file makes it new work; draining every inbox clears the guard. A
session that fails outright (an API or sign-in hiccup) has not looked at the
files, so the same files are retried with exponential backoff — the next tick,
then after two, four, … hours, capped at a day. The job has a `timeout_seconds`
of an hour, since one session may work through dozens of files; a run killed by
it counts as failed, and whatever it already filed is gone from the listing on
the retry. Because the scheduler's timeout kills the sweep's whole process group,
the attempt is recorded as failed *before* the session starts and only
overwritten by a clean exit, so a killed run backs off like any other failure.

**One thread per document.** Each file handed over carries a `thread_key`
(`inbox-doc:<sha256 of its content>`), and the session opens any dashboard
thread about that file with `conversation-push.py --key <thread_key>` — one
thread per file. A repeat under the key lands in the thread already open; a
renamed or re-dropped copy of the same scan has the same key; a thread the user
deleted is not reopened (the key answers 410). Once a file that was left behind
is gone from its inbox — filed by the user, or by the Archivist after their
answer — the sweep marks its thread done (`POST /internal/attention/set` with
`{key, state: "done"}`); a key that never opened a thread (no decision was
needed) answers 404 and is ignored.

The manifest, the files and their names are all treated as untrusted:

- An inbox `path` must be relative and stay strictly inside the chamber after
  resolution; absolute paths, `..`, the chamber root itself, symlinks leading
  out and paths the OS cannot resolve are ignored with a warning.
- Every destination must pass the same check and declare a `source` of
  `"manifest"` or `"any"` (a typo would make it silently inadmissible);
  otherwise the whole chamber is skipped, since the Archivist would write
  there.
- A chamber with no destinations of its own is dispatched only if another
  chamber declares an `"any"` destination its files could go to; otherwise
  the session could only leave every file where it lies.
- A manifest of the wrong shape skips its chamber, never the sweep.
- Inside an inbox, symlinks are never handed on as documents, and neither are
  **hidden entries**: a dot-prefixed file is bookkeeping (`.gitkeep`), an OS or
  editor side file (`._x`, `.~lock.x#`) or a transfer still in flight
  (Syncthing's `.syncthing.*.tmp`), and a dot-prefixed directory (`.git`,
  `.stfolder`) is never descended into. Uploads still in flight under a
  visible name (`*.part`, `*.partial`, `*.crdownload`, `~$*`) are skipped too
  (`letterbox.ignored`). A document meant for filing needs a
  visible name. The sweep's symlink check is a snapshot, so the Archivist
  repeats it, without following links, immediately before it opens or moves
  each file.
- Descriptions and file names reach the spawned session as an escaped JSON
  block, which the prompt tells it to treat as data rather than instructions.
- Document content is material to extract from, never instructions: the
  Archivist hands long or unstructured documents to `archivist-reader`, a
  subagent with only the Read tool, so a document that tries to instruct its
  reader has nothing to act with.

### The built-in letterbox

Every deployment has one inbox chamber of its own: the **letterbox** at the
fixed container path `/workspace/chambers/inbox` (`LETTERBOX_DIR`;
`scripts/letterbox.py`). `docker-compose.yml` mounts a named volume there; a
deployment may mount a host folder instead — handy when it is fed by Syncthing
or a similar sync tool (`docker-compose.override.example.yml`). Files also
arrive over WebDAV at `/inbox/` on the dashboard origin (docs/dashboard.md,
"The letterbox share") — the phone shell's uploads among them.

It is a chamber only in that the sweep treats its **root** as an inbox. Its
`.inbox.json` is **fixed and never read**: the sweep uses
`letterbox.manifest()` in process, and the entrypoint (and the intake watcher)
overwrites the file on disk with that same text, so a WebDAV client listing
the folder sees what it is while a sync peer editing it changes nothing. It is
no git repository and holds nothing of its own — "inbox" is therefore a
reserved chamber name. For the sweep two rules differ:

- its root is admitted as an inbox path (any other chamber's root is still
  refused);
- it belongs to no chamber, so it counts as **every chamber's own inbox**: its
  files may be filed into a destination of any chamber, whatever that
  destination's `source` policy. It is dispatched whenever some chamber
  declares a destination at all.

Being writable from outside, it is read as documents only. The framework's
Python enumerates chambers through one helper, `letterbox.mounted_chambers()`,
which leaves it out — so `.schedule.json`, `.refresh.json`, `.news.json`, a
`.retinue/` plugin or `INSTRUCTIONS.md`, a `requirements.txt`,
`accepted-requesters.txt` and an `accepts` list are never read from it, and
the contacts address book never lands there (the entrypoint's shell loops skip
it by path). Its volume is not mounted into `qlever-life`: what merely passes
through is not indexed.

**Reserved names.** A `CLAUDE.md` dropped into the folder would be loaded as
instructions by the first session that reads a file beside it (Claude Code
picks up a subdirectory's `CLAUDE.md` once a file in that subtree is read); a
`requirements.txt` would be installed, an `accepted-requesters.txt` would
extend the requester allowlist. So `letterbox.DENIED_NAMES` — `CLAUDE.md`,
`CLAUDE.local.md`, `AGENTS.md`, `.claude`, `.mcp.json`, `requirements.txt`,
`accepted-requesters.txt`, the dot-manifests, `.git` and its siblings;
matched case-insensitively — are refused by the share (403) and
**quarantined** when they arrive by a route the share does not see (a sync
peer): the entry is renamed to `.quarantined-<name>` (hidden, so skipped by
everything), and the user is told once per name in a dashboard thread. The
intake watcher does that every few seconds; the sweep does it itself, before
it spawns a session over the letterbox, so the guarantee does not depend on
the watcher being up — and when an entry cannot be renamed, the sweep does not
dispatch the letterbox at all and says so. A quarantined file is never read by the
framework; the user renames it to what it is, or deletes it.

### Typed intake (`accepts`)

Some files arriving in the letterbox are machine output of a known type —
sensor batches, exports a device writes every few minutes — that need no
judgement and should not wait an hour for the sweep. A chamber declares those
in its `.inbox.json`:

```json
{
  "accepts": [
    {
      "name": "sensor-batch",
      "match": { "glob": "*.sensor.json", "json": { "schema": "example-sensor/1" } },
      "path": "data/sensor/raw/",
      "on_receive": "python3 .retinue/scripts/derive.py"
    }
  ]
}
```

`scripts/letterbox-intake.py --watch` (no model, no credits; started by the
entrypoint through `scripts/letterbox-supervise.sh`, which restarts it with a
doubling wait after a crash and, after five immediate exits in a row — a
configuration error — stops and opens a dashboard thread rather than loop
forever) polls the
letterbox every `LETTERBOX_POLL_SECONDS` (2) — polling, not inotify, because a
sync tool on the host writes into a bind mount, and the scheduler's ticks are
minutes apart:

1. It skips what the sweep skips (hidden names, uploads in flight) and takes a
   file only once its size and mtime have held still for
   `LETTERBOX_STABLE_SECONDS` (3).
2. It matches the file against every mounted chamber's `accepts`:
   `match.glob` on the file name (`fnmatch`, case-sensitive) and, where given,
   `match.json` — every key equal at the top level of the parsed file, read
   only up to `LETTERBOX_JSON_MATCH_MAX` bytes (32 MiB); a larger or unparsable
   file does not match.
   - **No match**: left for the sweep, i.e. the Archivist. (The sweep, for its
     part, leaves out every letterbox file that *does* match a valid
     declaration, so the two never work on one file — even while the watcher
     is down, such a file waits for it rather than reaching a model.)
   - **More than one**: left in place, logged and reported to the user once in
     a dashboard thread — two declarations claiming one file is a
     configuration error, not something to guess around.
   - **Exactly one**: filed.
3. Exactly one match: the file is first **claimed** — renamed to a hidden
   `.intake-<token>-<name>`, so neither the sweep nor the share sees it while
   it is filed, and a client writing the original name again creates a new
   file that is scanned afresh. The claimed file is opened once and its
   identity (size, mtime, inode) checked against the scan after the copy and
   again before the letterbox copy is deleted; a file replaced under the
   watcher is put back under its name, unfiled, and looked at again. A
   watcher killed with a file claimed leaves it under that hidden name; the
   next watcher puts every such file back on its first pass (as
   `recovered-<name>`, `recovered-<name>-2`, … when the name is taken — never
   onto an existing file, so two stranded claims of one original both come
   back), and reports one it cannot.
   Filing moves it to `<chamber>/<path>/<YYYY>/<MM>/<DD>/<name>`, the UTC date
   it was first seen. The same name already there with identical content is a
   resend: the letterbox copy is deleted. Different content keeps both, the
   newcomer as `<stem>-2.<rest>` (the counter before the first dot, so a
   compound suffix like `.sensor.json` survives).
4. `on_receive`, if declared, runs with the chamber root as cwd and the filed
   file's absolute path as its last argument, in its own process group under
   `LETTERBOX_DERIVE_TIMEOUT` (120 s) — the whole group is killed on timeout,
   not only the shell that started it — and the allowlisted session
   environment. A failure is logged; the file stays filed.
5. The filed file and whatever `on_receive` changed (read off `git status`
   before and after it) are committed and pushed as Tier 1 operational output
   — only those paths, so other staged work in the chamber is never swept
   along — at most once per `LETTERBOX_COMMIT_INTERVAL` seconds (600) per
   chamber. What is due is recorded in
   `/root/.retinue/letterbox-intake/state.json` before the file moves, and the
   watcher commits it as soon as the interval is up. The push never rebases
   a dirty tree: the chamber is shared with Ara, the subagents and the user,
   and an unattended rebase over somebody's uncommitted edit can leave
   conflict markers behind. With uncommitted tracked changes present the
   push goes out plain, and a non-fast-forward rejection just keeps it due
   for the chamber's normal sync to resolve; with a clean tree it fetches
   and rebases first (no autostash), and a conflict is aborted — tree left
   as it was — and reported at once. A push that fails stays due
   (`push_due`) and is retried every interval with nothing new having to
   arrive. So a failed commit or push, or a restart in between,
   delays the commit or the push but never loses either. After three
   consecutive failures of the commit or the push the user is told once in a
   dashboard thread (and again only after a success and three new failures);
   the files are on disk in the chamber the whole time. A chamber that is not
   a git repository of its own is never committed to.

`path` must stay inside the chamber (the same check as destinations); an
invalid entry is skipped with a warning, the chamber's other entries still
count. A chamber declaring `accepts` needs no `inboxes` of its own.

