# Session memory

Every Retinue turn is a fresh `claude -p`. Whatever a session learned — a
decision, a user preference, the outcome of an errand, a system quirk — dies
with it unless it is written down. `scripts/memory.py` is the writing-down: it
stores memory entries as N-Triples in the life store and recalls them,
prompt-ready, so a dispatched subagent that cannot query the store still gets
what matters joined into its briefing.

This document is the design. The operator-facing digest is CLAUDE.md, section
"Memory"; the command-line reference is the module docstring of
`scripts/memory.py`.

## Why it changed: five weeks in production

The first version stored and recalled, and nothing else. After five weeks one
deployment held about 650 entries — some 27 a day, 2.7 MB — and the log was
getting worse at its one job, putting the right memories into a prompt:

- **Relevance discriminated nothing.** 99.8% of entries declared one, the
  median was 0.75. A number every writer sets high carries no information.
- **Tags fragmented.** 443 distinct tags, 40% of them used exactly once — an
  entry filed under a tag nobody will ever recall by is as good as lost.
- **Rules were re-stored, not reinforced.** Four entries were ever reinforced,
  while standing rules reappeared as fresh entries, each copy competing with
  the original for recall's limit.
- **Most volume was episodic residue.** Fixed bugs, "mail queued" followed
  days later by "mail sent", one-off triage incidents, near-duplicates stored
  within the same second. 12% of all entries were already corrected or
  superseded.
- **One model, three stamps.** `anthropic/claude-opus-5`, `claude-opus-5` and
  `opus` for the same model, depending on which spawner set the variable.
- **Recall cut the wrong end.** It orders newest first with a limit of 20, so
  on a broad tag the old durable rules were exactly what got cut — and only
  the triage skill recalled explicitly at all.

Memory v2 answers each of these: entries about pending states expire, the
store refuses near-duplicates and new tags from sessions that should reuse
what exists, model stamps are normalized to one spelling (a bare tier alias
such as `opus`, which only its spawner could resolve, stays as written), and a
compaction pass folds old entries into topic summaries that recall puts
first.

## Data model

A memory entry is a resource, not a bare fact. Namespaces: `kb:` is
`https://w3id.org/retinue/kb#`, `xsd:` the XML Schema datatypes.

```ntriples
<urn:retinue:memory:20260912T081500Z-3fa9c1> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://w3id.org/retinue/kb#Memory> .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#content> "Reply to the insurer queued for approval on /sends; waiting for the user." .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#tag> "insurance" .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#recordedAt> "2026-09-12T08:15:00Z"^^<http://www.w3.org/2001/XMLSchema#dateTime> .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#actor> <urn:retinue:actor:ara> .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#relevance> "0.3"^^<http://www.w3.org/2001/XMLSchema#decimal> .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#expires> "2026-09-19T08:15:00Z"^^<http://www.w3.org/2001/XMLSchema#dateTime> .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#session> "triage-2026-09-12" .
<urn:retinue:memory:20260912T081500Z-3fa9c1> <https://w3id.org/retinue/kb#model> "claude-sonnet-5" .
```

| Predicate | Meaning |
|---|---|
| `a kb:Memory` | the type every entry and every summary carries |
| `kb:content` | what to remember, as one self-contained statement |
| `kb:tag` | a topic, slugged (lowercase, `[a-z0-9-]`); repeatable, at least one |
| `kb:recordedAt` | when it was stored (`xsd:dateTime`, UTC) |
| `kb:actor` | the recording agent, `urn:retinue:actor:<basename>` — the agent registry's convention, so memories join with the `kb:AiAgent` roster |
| `kb:relevance` | optional, 0..1: expected durability (see the writing rules) |
| `kb:expires` | optional: after this time the entry is no longer relevant, whatever happens later |
| `kb:session` | optional session label; entries sharing it share a file |
| `kb:model` | the model that wrote it, normalized: lowercase, provider prefix up to the first `/` dropped |

Later events are written as new triples **about the old subject**, into the
current session's file. RDF merges triples by subject across named graphs, so
the original file is never edited ("subject-merge"):

| Predicate (subject: the old entry) | Written by | Meaning |
|---|---|---|
| `kb:reiteratedAt` `xsd:dateTime` | `reinforce` | the user restated it; recall counts these |
| `kb:correctedBy` `<new>` | `store --corrects` | it was plainly false; the new entry says what is true |
| `kb:supersededBy` `<new>` | `store --supersedes` | the world changed; the new entry holds now |
| `kb:questionedBy` `<new>` | `store --questions` | new evidence puts it in doubt; recall flags it |
| `kb:compactedInto` `<summary>` | `compact` | a summary carries it forward, or retired it |

A **summary** is written by `compact`. It is an ordinary memory — content,
tags, recordedAt, actor, relevance, model — that is also a `kb:MemorySummary`
and records what it was made from:

```ntriples
<urn:retinue:memory:20261005T120000Z-c0ffee> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://w3id.org/retinue/kb#Memory> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://w3id.org/retinue/kb#MemorySummary> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#content> "Ludmila: reach her on Signal, never e-mail (standing rule since 2026-08-30, restated 3x). Prefers voice notes for anything longer than two lines. Open: the photo album she asked for on 2026-09-18." .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#tag> "ludmila" .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#tag> "signal" .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#recordedAt> "2026-10-05T12:00:00Z"^^<http://www.w3.org/2001/XMLSchema#dateTime> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#actor> <urn:retinue:actor:ara> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#relevance> "0.8"^^<http://www.w3.org/2001/XMLSchema#decimal> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#model> "claude-opus-5" .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#generation> "1"^^<http://www.w3.org/2001/XMLSchema#integer> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#coversFrom> "2026-08-30T09:12:44Z"^^<http://www.w3.org/2001/XMLSchema#dateTime> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#coversTo> "2026-09-20T17:03:10Z"^^<http://www.w3.org/2001/XMLSchema#dateTime> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#summarizes> <urn:retinue:memory:20260830T091244Z-1a2b3c> .
<urn:retinue:memory:20261005T120000Z-c0ffee> <https://w3id.org/retinue/kb#retires> <urn:retinue:memory:20260902T140501Z-4d5e6f> .
<urn:retinue:memory:20260830T091244Z-1a2b3c> <https://w3id.org/retinue/kb#compactedInto> <urn:retinue:memory:20261005T120000Z-c0ffee> .
<urn:retinue:memory:20260902T140501Z-4d5e6f> <https://w3id.org/retinue/kb#compactedInto> <urn:retinue:memory:20261005T120000Z-c0ffee> .
```

| Predicate (subject: the summary) | Meaning |
|---|---|
| `a kb:MemorySummary` | made by compaction; always alongside `kb:Memory` |
| `kb:generation` `xsd:integer` | 1 for a summary of raw entries only; otherwise 1 + the highest generation among its members |
| `kb:coversFrom`, `kb:coversTo` | the span of what it carries: the earliest and latest member timestamps (a member summary contributes its own coverage, not its compaction time), or the span the plan states |
| `kb:summarizes` `<member>` | a member whose substance the summary carries forward |
| `kb:retires` `<member>` | a member judged obsolete and dropped — the **only** trace of a dropped entry; nothing else is written for it |

Every member, kept or retired, gets `kb:compactedInto` back to its summary in
the same compaction file. **Nothing is ever deleted.** A summary that turns out
wrong is corrected like any memory (`store --corrects <summary>`); a corrected
summary stops hiding its members, so they reappear in recall — that is the
undo. Superseding a summary (`store --supersedes <summary>`) is different on
purpose: it says the world moved on and the new entry is the current picture,
so the members — older still — stay hidden under the superseded summary
(`--include-compacted` shows them). Only a correction says the summary
misrepresented what it carried. After rolling consolidation a member sits
under a chain of summaries (`A → S1 → S2`); recall shows the nearest standing
one, so correcting `S2` brings `S1` back as the summary that carries `A`, and
a challenge to `A` questions every standing summary above it, `S2` included.

How many entries each standing summary carries, as the store sees it:

```sparql
PREFIX kb: <https://w3id.org/retinue/kb#>

# Memory summaries, highest generation first: the span each covers and how
# many older entries it carries forward or retired.
SELECT ?summary ?gen ?from ?to (COUNT(DISTINCT ?kept) AS ?summarized)
       (COUNT(DISTINCT ?dropped) AS ?retired) WHERE {
  ?summary a kb:MemorySummary ;
           kb:generation ?gen .
  OPTIONAL { ?summary kb:coversFrom ?from }
  OPTIONAL { ?summary kb:coversTo ?to }
  OPTIONAL { ?summary kb:summarizes ?kept }
  OPTIONAL { ?summary kb:retires ?dropped }
  FILTER NOT EXISTS { ?summary kb:correctedBy ?undone }
} GROUP BY ?summary ?gen ?from ?to
ORDER BY DESC(?gen) DESC(?to)
```

## File layout

Entries live in one flat directory, `chambers/_generated/memory/` (override:
`RETINUE_MEMORY_DIR`), which the life store indexes like any chamber data.
Entries from one session share a file when a session label is known
(`--session` or `RETINUE_MEMORY_SESSION`; appending to an `.nt` is an ordinary
incremental store update, made under an exclusive lock because concurrent
sessions share files); without a label each entry gets its own file. One
compaction run writes one `compaction-<timestamp>-<hex>.nt`, written under a
`.tmp` name and renamed into place, so the store never indexes a half-written
summary that already hides members it does not yet carry.

The directory is deliberately **flat**: a subdirectory created at runtime is
invisible to the store's inotify watches until a rebuild (qlever-dir#10, see
docs/triple-stores.md), so per-month folders would silently delay a whole
month of memories.

## Writing rules

- **Reinforce, don't duplicate.** When the user restates something on record,
  `reinforce <id>` appends a `kb:reiteratedAt`; recall reports how often and
  how recently. A fresh copy instead splits the signal and crowds recall.
- **Challenge, don't edit.** When an entry stops holding, store what is known
  now with `--corrects` (it was false), `--supersedes` (the world changed) or
  `--questions` (in doubt). Never edit or delete an entry file.
- **Pending states expire.** A memory about a pending state, a deadline or an
  in-flight process ("mail queued for approval", "waiting for the insurer")
  gets `--expires` — a date (relevant through the end of that day, UTC), a
  dateTime, or a duration from now in the syntax projects use for
  `remind_before`: `10` or `10d` days, `2w` weeks, `3m` calendar months. A
  rule, preference, lesson or decision **never** expires; it is challenged
  when it stops holding.
- **Relevance is expected durability**, not importance — importance was set
  high by every writer and meant nothing. Three anchors: **1.0** a standing
  rule or preference; **0.7** a decision or a lesson; **0.3** an incident or a
  status. Compaction uses it to tell what to carry forward.
- **Tags: reuse first.** `memory.py tags` lists the tags in use with their
  counts (`--prefix`, `--contains` to narrow); pick an existing one before
  coining a new one. An identifier tag names one sender
  (`sender:<address or handle>`, slugged to `sender-…`) and files what is
  *known* about them; a chat's companion turn recalls by it. What the user
  wants *done* with a sender's messages is not a memory: that is the
  instruction on the contact (docs/contacts.md, "The instruction"), which
  briefs the turn that works them. E-mail triage used to keep such rules as
  `sender:` memories; `scripts/migrate-triage.py` moved those recorded before
  it first ran — and only those that state a rule, in the memory's own words —
  onto the contacts, and superseded each with a memory that says where the
  rule lives now. A fact about a sender stays a memory, and a `sender:` memory
  stored after that cutoff is never moved (docs/mail-chats.md, "The
  migration").
- **Name the actor.** A subagent's session inherits the `ara` default, so a
  dispatch prompt that asks a subagent to store must say `--actor <its
  basename>` explicitly.
- **Any agent may store, junior included.** The trust signal is the model
  stamp on the entry, not a gate on who may write: a reader (and compaction)
  can weigh a router-tier decision differently from a frontier one.
- Not a memory: data that already enters the store through a chamber, small
  talk, and never secrets — the store is readable by every agent.

## The store guards

`store` runs two checks after validating its arguments and before writing
anything: tags first, then duplicates. How strict they are depends on the
session's tier, derived from the environment:

- No `RETINUE_FRONTIER_MODEL` and no `RETINUE_ROUTER_MODEL`: the deployment is
  untiered, one model does everything, and every session counts as
  **frontier**.
- Otherwise a session is frontier iff its normalized stamp
  (`RETINUE_SESSION_MODEL`, which the spawner sets and the session cannot
  change; `--model` adjusts the recorded stamp only) equals the normalized
  frontier model
  (`RETINUE_FRONTIER_MODEL`, falling back to `RETINUE_CLAUDE_MODEL` as the
  spawners do). The router model, a scheduled job's own model and a missing
  stamp are all **lower** tier: unknown is not trusted.

**New tags.** The guard fetches the distinct tags in the store. While there
are fewer than 20 it is off — a fresh deployment has no vocabulary to reuse
and must be able to start. Beyond that, a tag no memory uses yet is refused
with the closest existing tags as a hint (fuzzy matches and tags that contain
it or are contained in it). Identifier tags (`sender-…`) are exempt: one per
sender is their design, not drift. A tag coined in the last ten minutes counts
as in use before the store has indexed it.

**Duplicates.** The guard queries every *live* entry (see recall) sharing at
least one of the new entry's tags — with no time cutoff, because the entries
most worth reinforcing are the oldest standing rules — and computes the word
overlap with each: Jaccard similarity over the lowercase words of three or
more letters, any script. An overlap of **0.6** or more is a near-duplicate;
**0.3** or more is merely similar, printed as a warning while the store
proceeds. A near-duplicate that this very call challenges (`--supersedes`,
`--corrects`, `--questions`) is intended — a successor resembles what it
replaces — and does not count, and neither do the standing summaries that
carry the challenged entry, which the call is about to question. The guard also reads the entries *recorded* in
the last ten minutes in the memory directory's files — skipping any that has
expired or that a local link has already corrected, superseded or compacted —
which the store,
indexing a few seconds behind, may not return yet: the production duplicates
were stored seconds apart by one session.

| | lower tier | frontier |
|---|---|---|
| unlinked near-duplicate | refused: reinforce it, challenge it, or escalate to Ara senior | refused unless `--duplicate-ok` |
| linked near-duplicate | stored | stored |
| similar entry (≥ 0.3) | stored, with a warning | stored, with a warning |
| new tag (≥ 20 tags in the store) | refused, closest tags listed | refused unless `--new-tag`; the hint is printed as a warning |

A refusal lists the matched ids with an excerpt of each and the ways out. The
existing `--force` keeps its one meaning — skip the existence check of
challenged ids — and overrides neither guard. Guards and write run under the memory
directory's one lock file, shared with `compact`, so two sessions storing at
once cannot both pass; the store is queried before the lock is taken, so a
store that is down delays its own caller only.
A store that cannot be reached never blocks a write: the guards then only
warn, from the recent local files, and the existence check proceeds
unverified, as it always has.

**The guards are advisory.** The tier is read from the environment the
spawner set, and a session controls the environment of the commands it runs
itself, so a session could name the frontier model to its own `store` call;
a subagent likewise inherits the environment of the session that spawned it,
`RETINUE_SESSION_MODEL` included, so a subagent that Ara senior dispatches on
a smaller pinned model stores with senior's stamp and senior's latitude.
Both are accepted: the guards are a nudge toward the right operation
(reinforce, challenge, reuse a tag), not a security boundary; the frontier
flags still have to be passed deliberately, and the stamp an entry carries is
what a reader judges it by. A spawner-controlled capability would make the
tier enforceable and is not in scope here.

## Recall

`recall` returns live entries by default, leaving out:

| Excluded by default | Lifted by | Shown as |
|---|---|---|
| corrected or superseded (no longer true) | `--include-superseded` | `CORRECTED by …`, `SUPERSEDED by …` |
| past `kb:expires` (no longer relevant) | `--include-expired` | `EXPIRED <date>` |
| compacted into a summary that is not itself corrected | `--include-compacted` | `COMPACTED into <id>` |

Questioned entries stay in, flagged, until a summary carries them — doubt is
a signal, not a verdict — and then the doubt moves with them: `compact`
copies a kept member's `kb:questionedBy` links onto the summary, so recall
flags the summary, whose text states the doubt. Challenging a member a
standing summary already carries (`--corrects`, `--supersedes` or
`--questions` on a compacted id) questions that summary the same way: recall
flags it next to the new entry, and the next compaction re-plans it.
The current time is injected into the query as a literal rather than read
from `NOW()`, so a query is reproducible. The same liveness definition serves
the duplicate guard and `tags`.

Filters (`--tag` any-of, `--actor`, `--since`, `--until`, `--min-relevance`)
work as before. The order is **summaries first, highest generation first,
then single entries newest first**, and the two halves are **limited
separately**: `--summary-limit` (default 10) caps the summaries, `--limit`
(default 20) the single entries. One shared limit let summaries crowd out
everything else: once a weekly compaction had produced twenty of them, a
recall `--since` a week back listed nothing but summaries and hid every newer
entry. `--summary-limit 0` lists single entries only, `--limit 0` summaries
only. Both halves take the same filters, so `--since` also selects summaries
by their own recording time. A summary row reads

```text
- 2026-10-05 12:00:00Z (ara; ludmila, signal; relevance 0.8; SUMMARY gen 1 of 12 entries, 4 retired, covers 2026-08-30..2026-09-20; via claude-opus-5) [20261005T120000Z-c0ffee]
  Ludmila: reach her on Signal, never e-mail (standing rule since 2026-08-30, restated 3x). …
```

where "of 12 entries" counts every member, kept and retired.
`recall --expand <summary>` lists that summary's members regardless of any
exclusion, each labeled `kept` or `retired`, in the same row format (no limit
unless `--limit` is given); it does not combine with the filter flags or
`--summary-limit`.
`--json` returns the same rows as objects, including `expires`, `summary`,
`generation`, `covers_from`, `covers_to`, `summarizes`, `retires` and
`compacted_into` (and `role` under `--expand`). `compacted_into` and the
`COMPACTED into` label name standing summaries only: once a summary is
corrected, its members are live again and carry no such label.

## Compaction

`compact --plan PATH` (or `-` for stdin) writes summaries from a plan that a
frontier session drew up after reading the entries. The plan is one JSON
object or a list of them:

```json
{"topic": "ludmila", "content": "Ludmila: reach her on Signal, never e-mail …",
 "tags": ["ludmila", "signal"], "relevance": 0.8,
 "summarizes": ["20260830T091244Z-1a2b3c", "…"], "retires": ["20260902T140501Z-4d5e6f", "…"],
 "covers_from": "optional date or dateTime", "covers_to": "optional"}
```

Everything is validated before anything is written, and every error is
reported at once: non-empty content; at least one tag (the topic always joins
the tags — it is the tag recall finds the summary by); relevance within 0..1;
`summarizes` and `retires` disjoint and together non-empty; syntactically
valid ids; each entry in at most one summary of the plan; each member present
in the store (this existence check alone may be skipped with `--force`);
every member indexed, so its `recordedAt` and generation are known
(`--force` does not lift this: the index lags a few seconds after a store,
and a summary over a member it cannot see would guess both); and no member
already compacted into a summary that stands. The generation and coverage
come from the store, and so does the check that no kept member has been
challenged meanwhile; an unreachable store therefore **aborts** compaction
with nothing written, unlike `store`, which only loses its guards. The whole plan becomes
one `compaction-*.nt`; the summary ids are printed on stdout, one per line.
The store guards do not apply, but `compact` refuses a lower-tier session
outright: compaction hides entries from every recall and is frontier work.
`compact` queries the store first, then holds the same lock file as `store`
(one per memory directory, which the store ignores) while it re-reads the
local files and writes, so no correction lands in between; the local files
hold the compaction claims and challenge links written in the last ten
minutes, which the store may not have indexed yet. A bound the plan states is
checked against the members' span once the other bound is filled in, so no
inverted coverage reaches the file. So two runs cannot
claim the same members, and a kept member that was corrected or superseded
after the plan was drawn up refuses the plan: re-plan, retiring it or carrying
the correction.

### The compaction scheme

What the scheduled compaction job does — the mechanism above is its writing
half, the next section its mechanics:

- **Topic-scoped summaries.** Entries are grouped by tag; a summary is the
  current consolidated knowledge about one topic.
- **Eligibility.** An entry is eligible when it is not compacted (into a
  standing summary) and older than a **freeze age of 14 days**, so recent
  entries stay verbatim while they are still in play.
- **One cluster per entry.** Each eligible entry joins the tag cluster with
  the most eligible members, so it is compacted exactly once even when it
  carries several tags. Precisely: the clusters are built greedily, largest
  first, and counted again after each (see the job below) — the
  implementation's reading of "most members". Identifier tags (`sender-…`)
  never form a cluster.
- **Sizes.** A cluster needs at least **5** members to be worth a summary; a
  summary takes at most **40** members per batch.
- **Cadence and tier.** Weekly, in a frontier-tier session.
- **Rolling consolidation.** A summary older than the freeze age is an
  ordinary member of its topic, so the next run folds it into a new
  generation, and each topic converges on one current document instead of a
  pile of summaries.
- **Tags.** A summary's tags are the cluster tag plus every tag of every
  member it keeps. Recall finds a compacted entry only through its summary,
  so a summary missing one of those tags would hide the entry from
  `recall --tag`: what is known about one sender, recalled by a `sender-…`
  tag that typically occurs once in a cluster,
  and as well any entry filed under a tag no other member shares — many are,
  since tags are coined freely. (The scheme first carried only the tags
  occurring at least twice; the job showed that this hides exactly those.)
  A retired member's tags are not carried: it is obsolete.
- **What to keep.** Corrected, superseded and expired members are retired,
  with the outcome kept in one clause when it matters ("the August filing
  arrangement was voided"). A questioned member is kept with its doubt
  stated, or retired. Standing rules are kept with their dates and
  restatement counts. Chains collapse to their terminal state ("queued",
  "approved", "sent" becomes "sent on …"). Identifiers — ids, addresses,
  numbers, file names — are kept verbatim. Open items stay explicit.

**Status:** both halves ship. `compact` stays runnable by hand with a plan
written by Ara senior; the weekly job below is what normally runs it.

### The compaction job

`scripts/memory-compact.py`, the `memory-compact` job of the framework base
manifest (`.schedule.json`): weekly, not at start, with a timeout of an hour.
Like `agent-self-review` and `news-curate` it is a scheduler **command** job
behind a free gate, so a week with nothing to compact costs one SPARQL query
and no Claude credits.

**The gate** is `memory.py`'s own recall query, so there is one definition of
a memory row. It selects every `kb:Memory` — summaries included — recorded
before the freeze age and not compacted into a summary that stands. Unlike
recall it keeps corrected, superseded and expired entries: they are exactly
what a summary retires, with the outcome in one clause.

**Clustering**, over the eligible entries:

1. Count, per topic tag, the unassigned entries carrying it. Identifier tags
   (`sender-…`) are not counted: they never form a cluster, and an entry
   tagged only with identifiers waits.
2. The tag with the most of them (ties: alphabetical) becomes a cluster and
   takes all of them; repeat from 1 without them.
3. Stop once no tag has the minimum (5) left; the rest waits.

Counting again after each cluster is what makes "joins the cluster with the
most members" precise: assigning every entry by the raw counts would let a
tag's count include entries a larger tag then takes, so a cluster could win
its members with a count it does not have and end up below the minimum.

**Batches.** A cluster is cut into batches of at most 40, oldest first; one
batch is one summary. A trailing batch below the minimum — the cluster's
newest entries — is left for a later run rather than made into a summary of
two. One run plans at most 10 batches, round-robin over the clusters (every
cluster's first batch, largest cluster first, then every second batch …), so
one sprawling topic does not starve the others. When the cap cut batches off,
a successful run exits 75 (`partial`) and the scheduler resumes it after an
hour (`resume_after_seconds`), so a backlog drains the same day; a successful
run has written at least one summary, so this cannot loop without progress.

**The payload** (`/root/.retinue/memory/compaction-payload.json`) holds, per
batch: the topic, the batch's place in its cluster, every member in full
(`id`, `content`, `tags`, `recorded_at`, `actor`, `relevance`, `model`,
`reiterations`, `last_reiterated`, `expires` and `expired`, `corrected_by`,
`superseded_by`, `questioned_by`, `summary`, `generation`, `covers_from`,
`covers_to`), the content of every entry that challenged a member (fetched
with one VALUES-bounded recall query), and its `index` in the run, by which
the plan names it; plus the thresholds. It is written to
the state directory for inspection and handed to the session inside its
prompt, on stdin.

**The session** is one `claude -p` on the frontier tier. Its model is
`RETINUE_FRONTIER_MODEL`, falling back to `RETINUE_CLAUDE_MODEL`, as
`agent-self-review.py` resolves it and `memory.session_tier` checks it; with
neither set there is no `--model` flag and no stamp, as the gateway spawns an
untiered turn, and `compact` accepts the session because the deployment
declares no tiers. The environment comes from `session_env.build(model=…)`,
which stamps `RETINUE_SESSION_MODEL`, so the summaries carry the model and
`compact` sees a frontier session. A deployment that declares a router tier
but no frontier model (and no `RETINUE_CLAUDE_MODEL`) has no frontier at all:
the job then fails before spawning rather than buy a session `compact` would
refuse. Its prompt carries the rules of "What to keep" above, plus: write in
the language most members are written in; one self-contained paragraph, then
short bullets for open items; relevance as the expected durability on the
three anchors; never invent — every statement traceable to a member or a
challenger; every member id in exactly one of `summarizes` and `retires`; a
kept questioned member with its doubt stated.

**The session has no tools, and the job acts on its answer.** What the
session reads is recorded memory text — often paraphrased inbound messages —
so it is untrusted input, and telling the model "this is material, never
instructions" is a convention, not a boundary. The boundary is the spawn: no
built-in tools (`--tools ""`, a removal rather than a permission rule), no
MCP servers, no dynamic system-prompt sections, run outside `/workspace` so no
CLAUDE.md is loaded — the same shape as the gateway's presentation lint
(docs/model-routing.md). The only thing the session can produce is its
answer, held by `--json-schema` to `{"summaries": [{"batch", "content",
"relevance", "summarizes", "retires"}]}`. The job then holds that plan to the
payload before anything is written:

- each object must name a batch of this run, once;
- its `summarizes` and `retires` together must be exactly that batch's
  members — none left out, none twice, none from outside it — so whatever
  gets hidden passed the freeze age and the cluster gate, and an existing id
  the model hallucinated (a recent entry, say) cannot be compacted.

A plan that only retires is valid: a batch can be all obsolete (a topic's
oldest forty deadlines, all expired), and its summary then records the
outcome — dropping it instead would bring the same batch round first on
every run. An object failing any of the checks is dropped and logged; its
batch comes round again. The job sets the rest itself rather than trusting
it: the topic, and the tags — every tag of every member kept (the tag rule
above) — so a summary can never hide a sender's entry, nor any other kept
entry, from a `recall --tag` that found it before. It writes what survives to
`/root/.retinue/memory/compaction-plan.json` and runs `memory.py compact` on
it under the session's environment, whose frontier stamp `compact` checks and
records. When `compact` refuses the plan (a member compacted or corrected
since the payload was written), the job retries it one summary at a time, so
one raced batch does not sink the others.

**Idempotence.** `compact` writes a plan's file atomically or not at all, and
each run recomputes the clusters from the store, so a crashed or killed
session leaves nothing half-done; the next run sees the same entries again.
The job learns what was written from the new `compaction-*.nt` files, not
from `compact`'s output. A run fails — exit non-zero, which the scheduler
records — when the gate or challenger query fails, when no frontier model is
resolvable, when the session exits non-zero or answers with no plan, when no
plan object survives the scope check, or when `compact` writes no summary.

**The failure alert.** Routine failures are only logged. The job counts
consecutive failed runs in `/root/.retinue/memory/state.json` — incremented
*before* the session starts, because the scheduler's timeout kills the job
together with its session and the next run must still see that run as
failed — and any clean run clears the count, one with nothing to do
included. On the third failure in a row it opens one dashboard thread
through `conversation-push.py` ("Memory compaction failing", importance 4):
one per streak, retried on the next failure if the push itself failed. Its
`--key` is the streak's start, recorded with the streak's first failure and
cleared with the state by the next clean run — stable across every retry, so a
push that landed despite reporting an error cannot open a second thread.

| Variable | Default | Effect |
|---|---|---|
| `RETINUE_MEMORY_FREEZE_DAYS` | 14 | entries younger than this stay verbatim |
| `RETINUE_MEMORY_MIN_CLUSTER` | 5 | members a cluster, and a batch, needs at least |
| `RETINUE_MEMORY_BATCH` | 40 | members per summary at most |
| `RETINUE_MEMORY_MAX_BATCHES` | 10 | summaries one run plans at most |
| `RETINUE_MEMORY_ALERT_AFTER` | 3 | consecutive failed runs before the alert |
| `RETINUE_MEMORY_STATE_DIR` | `/root/.retinue/memory` | payload, plan and failure counter — outside the chambers, like the scheduler's own state |

`python3 scripts/memory-compact.py --dry-run` prints the payload the gate
would hand over and spawns nothing.

## Environment

| Variable | Effect |
|---|---|
| `RETINUE_MEMORY` | `0`/`false`/`off`/`no` disables writing: `store`, `reinforce` and `compact` become successful no-ops (recall still works), and the compaction job spawns nothing |
| `RETINUE_MEMORY_FREEZE_DAYS`, `_MIN_CLUSTER`, `_BATCH`, `_MAX_BATCHES`, `_ALERT_AFTER`, `_STATE_DIR` | the compaction job's knobs (see "The compaction job") |
| `RETINUE_MEMORY_DIR` | where entries are written (default `$CHAMBERS_DIR/_generated/memory`) |
| `RETINUE_MEMORY_SESSION` | default session label for `store` |
| `RETINUE_MEMORY_ACTOR` | default actor (default `ara`) |
| `RETINUE_SESSION_MODEL` | the session's model, set by the spawner; stamped as `kb:model` and used for the tier |
| `RETINUE_FRONTIER_MODEL`, `RETINUE_ROUTER_MODEL`, `RETINUE_CLAUDE_MODEL` | the tiers (docs/model-routing.md); with neither of the first two set every session is frontier |
| `SPARQL_ENDPOINT_LIFE` | the life store endpoint |

Claude Code's built-in auto memory is disabled deployment-wide: this store is
the system's only memory.
