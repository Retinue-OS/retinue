#!/usr/bin/env python3
"""Zero-credit gate for agent self-review of their own open projects.

The problem this closes: every other scheduled job is *reactive* — it fires on
inbound mail, an inbound message, or a calendar date. Nothing wakes an agent to
work down projects where the ball is already in *its* court, so such a project
stays invisible until a human pokes it. (A real card sat 11 days for exactly
this reason.)

This runs as a scheduler `command` job, so the scheduler spends no Claude
credits to invoke it. The gate itself is a plain SPARQL SELECT against the life
store — also free. Only when it finds at least one project pending on an AI
agent does it spawn a single `claude -p` session, handing it the already-fetched
tuples so the agent does not re-query. An empty backlog costs nothing beyond one
HTTP round-trip.

"Is an AI agent" is a store-native fact: discover-agents.py types each agent URI
`kb:AiAgent`, so human/external actors (reto, iv-stelle, a correspondent) simply
never match — the join lives in the store, not in a list maintained here.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_models  # noqa: E402
import claude_auth  # noqa: E402
import session_env  # noqa: E402
import project_places  # noqa: E402

KB = "https://w3id.org/retinue/kb#"
ENDPOINT = os.environ.get("SPARQL_ENDPOINT_LIFE", "http://qlever-life:7001")
CHAMBERS_ROOT = Path(os.environ.get("CHAMBERS_ROOT", "/workspace/chambers"))
# The prefix of every chamber file's named graph in the life store, as the
# web gateway reads it (QLEVER_GRAPH_BASE, default ``file:``).
GRAPH_BASE = os.environ.get("QLEVER_GRAPH_BASE", "file:")
# Self-review is supervision — an Ara senior job — so the frontier tier wins
# when the deployment declares one (docs/model-routing.md).
CLAUDE_MODEL = (
    os.environ.get("RETINUE_FRONTIER_MODEL", "").strip()
    or os.environ.get("RETINUE_CLAUDE_MODEL", "").strip()
)
PERMISSION_MODE = os.environ.get("CLAUDE_PERMISSION_MODE", "acceptEdits")

# One query answers the whole gate: unresolved, unpaused projects whose current
# actor is typed as an AI agent. FILTER NOT EXISTS handles projects with no
# `resolved` triple at all (the common case) as well as `resolved = false`, and
# the same for `paused` -- a project explicitly parked with `paused: true`
# (recurring-projects.py's resting state) is not the sweep's business either.
#
# A project the user put on the Shelf (`shelved_at`, issue #505) is theirs to
# take back, so it is not swept either — until its date brings it back to the
# Desk (project_places.shelf_return), which may be before recurring-projects.py
# has cleared `shelved_at`. That date (a cadence, or `expected_by` less
# `remind_before`) is the file's to tell, so the store does not filter
# shelved projects out: the file, read for every row (keep_row), decides,
# and is the authority anyway, since a chamber's own converter need not map
# `shelved_at` or `binned_at`. A binned project never comes back by itself:
# the store filter on `binnedAt` is the fast half of the same answer.
QUERY = f"""
PREFIX kb: <{KB}>
SELECT ?project ?g ?actor ?actorName ?title ?nextAction ?waitingSince WHERE {{
  GRAPH ?g {{
    ?project a kb:Project ;
             kb:currentActor ?actor ;
             kb:title ?title .
    OPTIONAL {{ ?project kb:currentNextAction ?nextAction }}
    OPTIONAL {{ ?project kb:waitingSince ?waitingSince }}
    FILTER NOT EXISTS {{ ?project kb:resolved true }}
    FILTER NOT EXISTS {{ ?project kb:paused true }}
    FILTER NOT EXISTS {{ ?project kb:binnedAt ?binned }}
  }}
  ?actor a kb:AiAgent .
  OPTIONAL {{ ?actor kb:name ?actorName }}
}}
ORDER BY ?actor ?project
"""


def query(sparql: str) -> list[dict]:
    data = urllib.parse.urlencode({"query": sparql}).encode()
    req = urllib.request.Request(
        ENDPOINT,
        data=data,
        headers={
            "Accept": "application/sparql-results+json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    rows = []
    for b in payload.get("results", {}).get("bindings", []):
        rows.append({k: v["value"] for k, v in b.items()})
    return rows


def keep_row(row: dict, today: dt.date | None = None) -> bool:
    """Whether the sweep takes this project: False when its file says the
    user binned it, or shelved it and its date has not brought it back
    (project_places.place_of). A file that cannot be read is kept — the
    store's own filters already applied."""
    graph = row.get("g") or ""
    if not GRAPH_BASE or not graph.startswith(GRAPH_BASE):
        return True
    base = CHAMBERS_ROOT.resolve()
    path = (base / graph[len(GRAPH_BASE):].lstrip("/")).resolve()
    if base not in path.parents:
        return True
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return True
    fm = project_places.read_frontmatter(text)
    if str(fm.get("binned_at") or "").strip():
        return False
    if not str(fm.get("shelved_at") or "").strip():
        return True
    back = project_places.shelf_return(fm)
    return back is not None and (today or dt.date.today()) >= back


def build_prompt(rows: list[dict]) -> str:
    """Hand the agent the fetched tuples so it need not re-query."""
    by_actor: dict[str, list[dict]] = {}
    for r in rows:
        by_actor.setdefault(r.get("actorName") or r["actor"], []).append(r)

    lines = [
        "You are running the scheduled agent self-review. Open projects exist "
        "where the ball is in an AI agent's court and no inbound event will ever "
        "surface them. Work each one down.",
        "",
        "For each project below:",
        "  - Read its source file (resolve the project URI to its file via the "
        "life store's named graph, as the dashboard does).",
        "  - If you can complete the next action now, do it and update the "
        "project file (set current_actor away from the agent, or resolved: true "
        "when done).",
        "  - If it needs the owner's input, open a dashboard conversation with a "
        "concrete proposal (conversation-push.py). Do not nag: no thread for "
        "work you can simply do.",
        "  - If a project has lost its use — superseded by another project, or "
        "obsolete — PROPOSE the Bin in its frontmatter (bin_proposed: "
        "superseded|obsolete, superseded_by, bin_proposed_note, bin_proposed_at, "
        "bin_proposed_by: <your basename>; docs/dashboard.md, \"Desk, Shelf and "
        "Bin\"). Never set binned_at or shelved_at: binning and shelving are "
        "the owner's. A project that is simply done gets resolved: true.",
        "  - Route each project to its owning agent: handle Ara's directly; "
        "dispatch the owning chamber subagent for theirs and "
        "relay/escalate as usual.",
        "",
        "Projects pending on an AI agent:",
    ]
    for actor, items in sorted(by_actor.items()):
        lines.append(f"\n## {actor}")
        for r in items:
            lines.append(f"- **{r['title']}**")
            lines.append(f"  - project: {r['project']}")
            if r.get("waitingSince"):
                lines.append(f"  - waiting since: {r['waitingSince']}")
            if r.get("nextAction"):
                lines.append(f"  - next action: {r['nextAction']}")
    return "\n".join(lines)


def main() -> int:
    try:
        rows = query(QUERY)
    except Exception as e:  # store slow/down -> skip this tick, never crash
        print(f"[agent-self-review] gate query failed, skipping: {e}",
              file=sys.stderr)
        return 0

    rows = [r for r in rows if keep_row(r)]
    if not rows:
        print("[agent-self-review] no projects pending on an AI agent; "
              "nothing spawned", file=sys.stderr)
        return 0

    print(f"[agent-self-review] {len(rows)} project(s) pending on an AI agent; "
          "spawning session", file=sys.stderr)
    cmd = ["claude", "-p", "--output-format=json",
           "--permission-mode", PERMISSION_MODE, build_prompt(rows)]
    if CLAUDE_MODEL:
        cmd[2:2] = ["--model", CLAUDE_MODEL]
    # Per-agent model overrides for the subagents this session dispatches
    # (scripts/agent_models.py); [] when none is set.
    cmd[-1:-1] = agent_models.cli_args()
    # The allowlisted environment (scripts/session_env.py), never a copy of
    # this process's own: under the scheduler that is already clean, but run
    # by hand from a session it would not be. It also stamps the session's
    # model so memory entries can record it (scripts/memory.py); no --model,
    # no stamp — never an inherited one.
    env = session_env.build(model=CLAUDE_MODEL)
    # Refresh an access token about to expire before the session starts —
    # once, under the lock every framework spawner shares (docs/claude-auth.md).
    claude_auth.ensure_fresh_credentials(
        log=lambda msg: print(f"[agent-self-review] {msg}", file=sys.stderr))
    result = subprocess.run(cmd, cwd="/workspace", env=env)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
