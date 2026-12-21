#!/usr/bin/env python3
"""Ask-Ara: an MCP server that lets an outside Claude client consult Ara.

Retinue's knowledge — the chambers, the life store, the projects, the running
state of the system — lives inside this container. A Claude client working
somewhere else (a local cowork session, the desktop app, another agent) has none
of it, so it has to interrupt the user for facts the user has already told Ara.
This server closes that gap: the outside client asks Ara, and only falls back to
asking the human when Ara cannot answer.

It speaks MCP over Streamable HTTP (JSON-RPC 2.0 on ``POST /mcp``, JSON
responses, no server-initiated stream) and is stateless: no session id, so any
request stands on its own and a reconnecting client loses nothing.

Read-only by intent
-------------------
The tools answer questions and read project files. None of them sends a message,
commits, or edits anything: an outside client can learn what Retinue knows, not
act as it. The things that leave a mark are ``tell_ara``, which drops a note
into the dashboard for the user to read, and ``handle_notices``, which marks a
group of the notice board handled (docs/notices.md) — one narrow write, done
by this server itself through notices.py, never by the answering session.

What a client *states* is a different matter from what it asks. A cowork session
that has just filed a tax return, and says so, carries a fact Retinue should
keep — but an answering session that recorded it would let any holder of the
connector's credential write into the memory every agent reads. So the session
records nothing; when it judges that something the client stated is new and
worth keeping, it appends a confirmation block to its reply, and the server
lifts that block out and opens a dashboard thread of its own asking the user to
confirm it. The user's reply there is an ordinary turn, with an ordinary
session's write access — that is where the fact gets stored. The same review
runs, in the background, over every ``tell_ara`` note, and appends its question
to the note's own thread. Nothing is recorded without the user's say-so, and
the quiet cowork audit thread, which the user rarely reads, is never where the
question lands.

That intent is enforced in depth, not by hope: ``Write``/``Edit``/``NotebookEdit``
are removed from the answering session outright, and it runs in the CLI's default
(ask) permission mode, where ``claude -p`` auto-denies anything the settings
allowlist does not already permit. ``Bash`` stays available — without it Ara
cannot query the life store or read the system's own state, which is most of her
value — so the boundary is the settings allowlist plus the prompt, not a
hermetic sandbox. Treat the credential accordingly.

Authentication
--------------
None of its own. Like the web gateway, it is published only through Traefik,
whose ``forwardAuth`` middleware calls the gateway's ``/auth`` before any request
reaches this process. Give the connector its own htpasswd user and scope that
user to this host with ``GATEWAY_BASIC_AUTH_SCOPES`` (see scripts/gateway_auth.py)
so the credential opens the MCP router and nothing else. A second token here
would be unusable anyway — a client can only send one ``Authorization`` header,
and Traefik already claims it.

More than one instance
----------------------
A client can attach several Retinue deployments at once — a private one and a
company one, say. They share no data, and the client namespaces the tools by
connector, so nothing collides technically. What does collide is meaning: two
servers introducing themselves in identical words leave the model to pick one at
random, and the wrong instance answers plausibly from its own, unrelated data
rather than admitting the question is not its own. ``ARA_MCP_IDENTITY`` and
``ARA_MCP_SCOPE_HINT`` give each instance a name and a remit, in the handshake,
in the tool descriptions and in the answering prompt, so the choice is made on
subject matter instead of order.

Configuration (environment):
    ARA_MCP_IDENTITY          what this instance calls itself (default "Ara",
                              or "Ara (<RETINUE_INSTANCE_NAME>)" when set)
    ARA_MCP_SCOPE_HINT        one line on what it covers, for clients with
                              several instances attached (default: unset)
    ARA_MCP_PORT              listen port (default 8110)
    ARA_MCP_WORKDIR           cwd for the answering session (default /workspace)
    ARA_MCP_MODEL             --model for the answering session (default: unset)
    ARA_MCP_TIMEOUT           seconds before an answering session is killed (600)
    ARA_MCP_SYNC_WAIT         seconds to wait before handing back a job handle (60)
    ARA_MCP_MAX_CONCURRENCY   concurrent answering sessions (2)
    ARA_MCP_RATE_LIMIT        max questions per rate-limit window (30)
    ARA_MCP_RATE_WINDOW       rate-limit window in seconds (3600)
    ARA_MCP_AUDIT             0 disables the cowork audit trail (default on)
    ARA_MCP_STATE_DIR         where the audit thread id is remembered
    WEB_GATEWAY_PORT          the local web gateway, for project reads (8080)
    CONVERSATION_BACKEND_TOKEN / CONVERSATION_BASE_URL  as for conversation-push.py
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_models  # noqa: E402
import claude_auth  # noqa: E402
import instance_branding  # noqa: E402
import notices  # noqa: E402
import session_env  # noqa: E402


def current_identity() -> str:
    """What this instance calls itself: ARA_MCP_IDENTITY, else "Ara (<instance name>)" for an
    instance named on the dashboard's Settings page or by RETINUE_INSTANCE_NAME
    (scripts/instance_branding.py), else "Ara". Read per call: the dashboard's name can change
    while the server runs."""
    explicit = os.environ.get("ARA_MCP_IDENTITY", "").strip()
    if explicit:
        return explicit
    label = instance_branding.instance_name()
    return f"Ara ({label})" if label else "Ara"


# The identity at start: what the module-level texts (tool list, server info)
# were rendered with. Handlers that can, ask current_identity() instead.
IDENTITY = current_identity()
SCOPE_HINT = os.environ.get("ARA_MCP_SCOPE_HINT", "").strip()
PORT = int(os.environ.get("ARA_MCP_PORT", "8110"))
WORKDIR = os.environ.get("ARA_MCP_WORKDIR", "/workspace")
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "claude")
# The answering session is Ara at the door: an explicit ARA_MCP_MODEL wins,
# else the router tier answers (Ara junior) and may escalate to the frontier
# tier (docs/model-routing.md). Unset everything = untiered, as before.
MODEL = (os.environ.get("ARA_MCP_MODEL", "").strip()
         or os.environ.get("RETINUE_ROUTER_MODEL", "").strip())
FRONTIER_MODEL = os.environ.get("RETINUE_FRONTIER_MODEL", "").strip()
TIMEOUT = float(os.environ.get("ARA_MCP_TIMEOUT", "600"))
SYNC_WAIT = float(os.environ.get("ARA_MCP_SYNC_WAIT", "60"))
MAX_CONCURRENCY = int(os.environ.get("ARA_MCP_MAX_CONCURRENCY", "2"))
RATE_LIMIT = int(os.environ.get("ARA_MCP_RATE_LIMIT", "30"))
RATE_WINDOW = float(os.environ.get("ARA_MCP_RATE_WINDOW", "3600"))
AUDIT = os.environ.get("ARA_MCP_AUDIT", "1").strip() not in ("0", "false", "no")
STATE_DIR = Path(os.environ.get("ARA_MCP_STATE_DIR", "/root/.retinue/ara-mcp"))
JOB_RETENTION_SECONDS = int(os.environ.get("ARA_MCP_JOB_RETENTION", "3600"))

_GW_PORT = os.environ.get("WEB_GATEWAY_PORT", "8080")
GATEWAY_URL = os.environ.get("ARA_MCP_GATEWAY_URL", f"http://localhost:{_GW_PORT}")
CONVERSATION_TOKEN = os.environ.get("CONVERSATION_BACKEND_TOKEN", "").strip()
CONVERSATION_BASE_URL = os.environ.get("CONVERSATION_BASE_URL", "").rstrip("/")

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = PROTOCOL_VERSIONS[0]
VERSION = "1.2.0"


def _slug(name: str) -> str:
    """A protocol-safe server name derived from the identity."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "ara"


def _server_info(identity: str | None = None) -> dict:
    name = identity or current_identity()
    return {"name": _slug(name), "title": f"Ask {name}", "version": VERSION}

# Tools the answering session may never have. Bash is deliberately not on this
# list — see the module docstring for why, and what the real boundary is.
FORBIDDEN_TOOLS = ("Write", "Edit", "NotebookEdit")

# Handed to the client on initialize and, for most clients, injected into its
# system context. This is the whole point of the connector: it changes the
# client's default from "interrupt the human" to "ask Ara, then the human".
# Written around the configured identity rather than a fixed name, and without a
# pronoun for it: a deployment names its own instance, and nothing here should
# decide what that name should be called.

def _instructions(identity: str | None = None, scope: str | None = None) -> str:
    name = identity or current_identity()
    scope = SCOPE_HINT if scope is None else scope.strip()
    remit = f" It covers: {scope}." if scope else ""
    paragraphs = [
        f"{name} coordinates Retinue, the user's personal agent system, and has "
        "what you do not: the user's projects and their current state, their "
        "calendar and correspondence, the mounted chambers and their data, the "
        "life triple store, and the history of decisions already taken.",

        "When something about the user's situation, data, history, or "
        "preferences is unclear — before you guess, and before you interrupt "
        f"the user — ask {name} with `ask_ara`. Ask in plain prose, the way you "
        "would ask a colleague who has been in every previous meeting; include "
        "what you are trying to do, so the answer can address the question "
        f"behind the question. Only put it to the user if {name} answers that "
        "this is not known here, or if the decision is genuinely theirs to make "
        "(a preference, an approval, a commitment on their behalf).",

        f"{name} answers, and does not act: no message will be sent, no code "
        "committed, no file changed on your behalf. If something needs doing, "
        "you will be told what and by whom, and you or the user carry it out.",

        "This client may have several Retinue instances attached at once, each "
        "holding different data and each presenting these tools under its own "
        f"connector prefix. This one is {name}.{remit} They share nothing, so a "
        "question that belongs to another instance has to go to that one: "
        f"{name} will tell you it is not held here rather than answer from "
        "unrelated data of its own. Pick the connector whose remit fits the "
        "question, and if none plainly does, ask the user which.",

        "Also available: `list_projects` and `get_project` read the user's "
        "project files directly — cheaper and more precise than asking when you "
        "already know which project you mean. `tell_ara` leaves the user a note "
        "in their dashboard; use it to report something worth their attention "
        "rather than to ask a question. `list_notices` shows the notice board "
        "(portal notifications that can wait, grouped by source and account), "
        "and `handle_notices` marks a group handled once the user has dealt "
        "with it — only on the user's word.",

        "When something has happened in your work that the user's records "
        "should reflect — a form filed, a decision taken, a date moved — say "
        "so plainly, in the `ask_ara` context or a `tell_ara` note. "
        f"{name} records nothing on a client's word, but puts such facts to "
        "the user to confirm, and keeps them once they do.",
    ]
    # Wrapped on render, not in the source: the identity is substituted in, so
    # hand-wrapped lines would go ragged for any name but the default.
    return "\n\n".join(textwrap.fill(p, 79) for p in paragraphs) + "\n"


SERVER_INFO = _server_info()
SERVER_INSTRUCTIONS = _instructions()

def _tools(name: str) -> list:
    """The tool list, worded around the identity [name] (see current_identity())."""
    return [
        {
            "name": "ask_ara",
            "title": f"Ask {name}",
            "description": (
                f"Ask {name} — the user's personal agent"
                + (f", covering {SCOPE_HINT}" if SCOPE_HINT else "")
                + " — a question about the user's "
                "projects, data, correspondence, schedule, preferences, or the state "
                "of their system. Use this instead of asking the user whenever the "
                f"answer is something {name} would already know. If several "
                "Retinue connectors are attached, pick the one whose remit fits the "
                "question. Answers can take a "
                "while: if this returns status \"pending\", poll get_answer with the "
                "returned job_id."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question, in plain prose.",
                    },
                    "context": {
                        "type": "string",
                        "description": (
                            "What you are working on and why you are asking. Lets "
                            "Ara answer the question behind the question."
                        ),
                    },
                },
                "required": ["question"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        {
            "name": "get_answer",
            "title": "Get a pending answer",
            "description": (
                "Retrieve the answer to an earlier ask_ara call that returned "
                "status \"pending\". Poll every few seconds; status is one of "
                "pending, done, error."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"job_id": {"type": "string"}},
                "required": ["job_id"],
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "list_projects",
            "title": "List the user's projects",
            "description": (
                "List the user's active projects with their status, current actor "
                "and next action. Cheap and immediate — prefer it over ask_ara when "
                "you only need the project list."
            ),
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "get_project",
            "title": "Read one project",
            "description": (
                "Read one project's full source (frontmatter and body) as Markdown. "
                "Takes the project id/URI as returned by list_projects."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "tell_ara",
            "title": "Leave the user a note",
            "description": (
                f"Leave a note for the user in the {name} dashboard — something "
                "they should know or decide about, arising from the work you are "
                "doing. Not for questions you need answered now; use ask_ara for "
                "those. Returns a link to the thread."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "note": {"type": "string", "description": "The note, in prose."},
                    "title": {"type": "string", "description": "Short thread title."},
                },
                "required": ["note"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False},
        },
        {
            "name": "list_notices",
            "title": "Read the notice board",
            "description": (
                "List the open groups of the user's notice board: portal "
                "notifications that can wait (new documents, logged hours, "
                "statements), one group per source and account, with how many "
                "are waiting since when and any deadline. Cheap and immediate."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "group": {"type": "string",
                              "description": "Only this group, as list_notices names it."},
                },
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "handle_notices",
            "title": "Mark notices handled",
            "description": (
                "Mark one group of the notice board handled, up to now — what "
                "the user does after reading the portal or checking the hours. "
                "Notices arriving later open the group again. Call it only when "
                "the user says they have dealt with the group."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "group": {"type": "string",
                              "description": "The group key, as list_notices names it."},
                },
                "required": ["group"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": False,
                            "idempotentHint": True},
        },
    ]


# The tool list as rendered at start; tools/list renders it afresh.
TOOLS = _tools(IDENTITY)

_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_worker_pool = threading.BoundedSemaphore(MAX_CONCURRENCY)
_rate_hits: deque = deque()
_rate_lock = threading.Lock()
_audit_lock = threading.Lock()


def log(msg: str) -> None:
    print(f"[ara-mcp] {msg}", flush=True)


# ── Rate limiting ─────────────────────────────────────────────────────────────
# One credential drives this connector, so a single global bucket is the right
# granularity: it caps what a leaked or looping client can spend, which is the
# thing worth capping.

def _rate_ok() -> bool:
    if RATE_LIMIT <= 0:
        return True
    now = time.time()
    with _rate_lock:
        while _rate_hits and _rate_hits[0] < now - RATE_WINDOW:
            _rate_hits.popleft()
        if len(_rate_hits) >= RATE_LIMIT:
            return False
        _rate_hits.append(now)
        return True


# ── Job store ─────────────────────────────────────────────────────────────────

def _prune_jobs() -> None:
    cutoff = time.time() - JOB_RETENTION_SECONDS
    with _jobs_lock:
        for jid in [j for j, job in _jobs.items()
                    if job["status"] != "pending" and job.get("finished", 0) < cutoff]:
            _jobs.pop(jid, None)


def _finish_job(job_id: str, status: str, answer: str) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(status=status, answer=answer, finished=time.time())
            job["event"].set()


# ── Facts put to the user for confirmation ────────────────────────────────────
# The answering session may not record anything, so a fact the client states is
# lost unless someone who may write picks it up. The session marks such facts in
# a delimited block at the end of its reply; the server strips the block from
# what the client sees and opens a dashboard thread with it. Whether there is
# anything worth recording is the session's judgement, not the server's — the
# server only moves text.

CONFIRM_OPEN = "<<<confirm"
CONFIRM_CLOSE = "confirm>>>"
_CONFIRM_RE = re.compile(
    rf"^[ \t]*{re.escape(CONFIRM_OPEN)}[ \t]*\n(.*?)\n[ \t]*{re.escape(CONFIRM_CLOSE)}[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
_TITLE_RE = re.compile(r"^\s*Title:\s*(.+?)\s*$", re.IGNORECASE)
# How a confirmation presents itself to the dashboard's attention model
# (docs/attention-model.md) — in a thread of its own (ask_ara) or appended to
# a tell_ara note's thread. It wants an answer, but not this minute:
# importance 4 makes it active — carried by the next digest and listed under
# Held meanwhile — where a thread that declares nothing is passive, listed
# on the home and never pushed, not even in a digest.
CONFIRM_ATTENTION = {"importance": 4, "sphere": "admin", "kind": "confirmation"}


def _confirm_instructions(own_thread: bool) -> list[str]:
    """How the session asks the user to confirm stated facts.

    ``own_thread``: the block becomes a new thread (ask_ara), so it needs a
    title and must stand alone; otherwise it is appended under the note that
    carried the facts (tell_ara), which the user reads right above it.
    """
    where = (
        "It opens a dashboard thread of its own, so it must stand alone: the "
        "user reads it without this exchange."
        if own_thread else
        "It is appended to the thread that already shows the note, right "
        "below it, so it need not repeat the note."
    )
    title = ["Title: <short thread title, in the user's language>"] if own_thread else []
    return [
        "You must not record anything yourself. But you can ask the user to "
        "confirm what the client stated, so that it is recorded once they do. "
        "Only if the client stated something about the user's situation that "
        "is new to Retinue and worth keeping — a step done, a decision taken, "
        "a date or amount changed; not the client's working notes, not what "
        "the records already say, not your own answer — add, on lines of "
        "their own:",
        "",
        CONFIRM_OPEN,
        *title,
        "<message to the user>",
        CONFIRM_CLOSE,
        "",
        "The message is addressed to the user in their language. It names the "
        "outside client as the source, lists each fact as the client stated "
        "it, says where each would be recorded (a memory; which project file "
        "and field), and ends with dashboard reply chips — "
        "`[[chip: Label | prefill]]` — to confirm all, to correct, and to "
        f"discard. {where} It is removed before the client sees your reply. "
        "Leave it out entirely when there is nothing worth recording, which is "
        "the usual case.",
    ]


def _split_confirmation(text: str) -> tuple[str, str | None, str | None]:
    """Lift the confirmation block out of a reply: ``(rest, title, message)``.

    ``title`` and ``message`` are None when there is no block, or when the
    block is empty; ``rest`` is the reply without it either way.
    """
    m = _CONFIRM_RE.search(text or "")
    if not m:
        return text, None, None
    rest = (text[:m.start()] + text[m.end():]).strip()
    lines = m.group(1).strip().splitlines()
    title = None
    if lines:
        t = _TITLE_RE.match(lines[0])
        if t:
            title, lines = t.group(1), lines[1:]
    message = "\n".join(lines).strip() or None
    return rest, (title if message else None), message


def _confirmation_thread(title: str | None, message: str) -> dict:
    """Open a confirmation thread — never quiet: it wants an answer."""
    try:
        return _gateway_post("/internal/conversations",
                             {"title": title, "message": message,
                              "attention": dict(CONFIRM_ATTENTION)}) or {}
    except Exception as exc:  # noqa: BLE001 — the answer must still reach the client
        log(f"confirm: could not open the thread: {exc}")
        return {}


# ── The answering session ─────────────────────────────────────────────────────

def _build_prompt(question: str, context: str, identity: str | None = None,
                  scope: str | None = None) -> str:
    name = identity or current_identity()
    scope = SCOPE_HINT if scope is None else scope.strip()
    parts = [
        "An outside Claude client is working with the user and has consulted "
        "you through the Ask-Ara MCP connector. Answer from what Retinue knows: "
        "the chambers, the life store, the project files, the system's own state.",
        "",
    ]
    if scope:
        # Several instances may be attached to the same client, and the client
        # can misroute. Saying "not mine" is then the useful answer: it sends
        # the client to the instance that holds it, where a confident answer
        # from adjacent local data would send it nowhere.
        parts += [
            f"You are {name}, the Retinue instance covering: {scope}. The client "
            "may have other Retinue instances attached, holding data you do not. "
            "If this question falls outside your remit, say so plainly in one "
            "sentence and name what it would belong to — do not answer it from "
            "adjacent data of your own.",
            "",
        ]
    parts += [
        "This is an advisory, read-only query. Do not send messages, do not "
        "commit, do not modify any file, do not store memories. If something "
        "needs doing, say what and by whom — the client or the user will carry "
        "it out.",
        "",
        *_confirm_instructions(own_thread=True),
        "",
        "Answer in prose, directly and concretely, and cite the file or source "
        "you took each fact from. If you do not know, say so plainly in one "
        "sentence — the client will then ask the user, which is the correct "
        "fallback. Do not speculate to fill the gap.",
        "",
        f"Question: {question}",
    ]
    if context:
        parts += ["", f"What the client is working on: {context}"]
    return "\n".join(parts)


def _run_once(prompt: str, model: str,
              escalate_flag: Path | None) -> tuple[str, str]:
    """One `claude -p` answering run on `model`. Returns ``(status, text)``."""
    # stream-json (which -p requires --verbose for) rather than json: a
    # session killed at TIMEOUT leaves the events it got out, so an answer it
    # had already given can still be returned.
    cmd = [CLAUDE_BIN, "-p", "--output-format=stream-json", "--verbose"]
    if model:
        cmd += ["--model", model]
    # Per-agent model overrides for the subagents the answer may dispatch
    # (scripts/agent_models.py); [] when none is set.
    cmd += agent_models.cli_args()
    for tool in FORBIDDEN_TOOLS:
        cmd += ["--disallowed-tools", tool]
    # The session's environment comes from the allowlist in
    # scripts/session_env.py, never from a copy of this daemon's (which holds
    # whatever .env carries). RETINUE_SESSION_MODEL advertises the model this
    # session runs on (for memory stamping), set per spawn so a stale value
    # never mislabels a session; RETINUE_ESCALATE_FILE is junior's escape
    # hatch.
    env = session_env.build(model=model, escalate_file=escalate_flag)
    # The prompt goes on stdin, never as a trailing argument: --disallowed-tools
    # is variadic, so a positional prompt after it is swallowed as one more tool
    # name and the session dies with "Input must be provided either through
    # stdin or as a prompt argument when using --print".
    # Refresh an access token about to expire before the session starts —
    # once, under the lock every framework spawner shares (docs/claude-auth.md).
    claude_auth.ensure_fresh_credentials(log=log)
    # A Bash call that outlives its own timeout is moved to the background by
    # default, and `claude -p` then does not exit until that job ends: a
    # session that had written its answer sat out the whole TIMEOUT behind a
    # stray `grep -r /`. With background tasks disabled the call is killed at
    # its timeout instead, and the session ends with its answer.
    env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] = "1"
    try:
        proc = subprocess.run(cmd, cwd=WORKDIR, input=prompt, capture_output=True,
                              text=True, timeout=TIMEOUT, env=env)
    except subprocess.TimeoutExpired as exc:
        # The session may have answered and then hung on something else; the
        # stream so far still holds that answer, so it is not thrown away.
        salvaged = _final_text(_stream_events(exc.stdout))
        if salvaged:
            log(f"answering session killed after {int(TIMEOUT)}s; "
                "returning the answer it had already given")
            return "done", salvaged
        return "error", f"Ara did not answer within {int(TIMEOUT)}s."
    except Exception as exc:  # noqa: BLE001 — surfaced to the caller as-is
        return "error", f"Could not start the answering session: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-800:]
        return "error", f"The answering session failed: {detail or 'no output'}"
    events = _stream_events(proc.stdout)
    result = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if result is not None:
        text = (result.get("result") or "").strip()
    elif events:
        text = _final_text(events)
    else:
        text = (proc.stdout or "").strip()
    return ("done", text) if text else ("error", "Ara returned an empty answer.")


def _stream_events(output: "str | bytes | None") -> list[dict]:
    """Parse `--output-format=stream-json` output (one JSON event per line).

    Lines that are not JSON objects are skipped: a killed session can leave
    a truncated last line. TimeoutExpired carries bytes even with text=True.
    """
    if isinstance(output, bytes):
        output = output.decode("utf-8", "replace")
    events = []
    for line in (output or "").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _final_text(events: list[dict]) -> str:
    """The text of the session's last assistant message, if it was final.

    The CLI emits one `assistant` event per content block, so blocks are
    grouped by message id. A message that also calls a tool is a progress
    note ("searching the messages…"), not an answer: it yields "".
    Events of a subagent the session dispatched (`parent_tool_use_id` set)
    are skipped: their text is the subagent's, not the session's answer.
    """
    last_id, blocks = None, []
    for event in events:
        if event.get("type") != "assistant" or event.get("parent_tool_use_id"):
            continue
        message = event.get("message") or {}
        content = message.get("content")
        if not isinstance(content, list):
            continue
        mid = message.get("id")
        if mid is None or mid != last_id:
            last_id, blocks = mid, []
        blocks += [b for b in content if isinstance(b, dict)]
    if any(b.get("type") == "tool_use" for b in blocks):
        return ""
    return "\n\n".join(b.get("text", "").strip() for b in blocks
                       if b.get("type") == "text" and b.get("text", "").strip())


def _run_claude(prompt: str) -> tuple[str, str]:
    """Run one answering session, escalating junior to senior when signalled.

    Below the frontier tier the session gets RETINUE_ESCALATE_FILE; if it
    creates that file the junior answer is discarded and the same prompt is
    re-run on the frontier tier. The existing slow-answer/job-id flow absorbs
    the extra latency of an escalated answer.
    """
    escalatable = bool(FRONTIER_MODEL) and MODEL != FRONTIER_MODEL
    flag = (Path(tempfile.gettempdir()) / f"ara-mcp-escalate-{uuid.uuid4().hex}"
            if escalatable else None)
    try:
        status, text = _run_once(prompt, MODEL, flag)
        if flag is not None and flag.exists():
            print(f"[ara-mcp] junior escalated — re-running on {FRONTIER_MODEL}",
                  file=sys.stderr, flush=True)
            flag.unlink(missing_ok=True)
            status, text = _run_once(prompt, FRONTIER_MODEL, None)
        return status, text
    finally:
        if flag is not None:
            flag.unlink(missing_ok=True)


def _answer_worker(job_id: str, question: str, context: str) -> None:
    with _worker_pool:
        status, text = _run_claude(_build_prompt(question, context))
    title = message = None
    if status == "done":
        text, title, message = _split_confirmation(text)
    # The thread is opened before the job is published: "done" promises the
    # client that everything this answer set in motion has happened.
    confirm = _confirmation_thread(title, message) if message else {}
    _finish_job(job_id, status, text)
    _audit(question, context, status, text, confirm)


# ── Reviewing tell_ara notes ──────────────────────────────────────────────────
# A note is delivered verbatim and at once — the client asked for exactly that.
# The review runs afterwards, in the background, and only speaks up when the
# note carries facts worth recording.

def _build_note_prompt(note: str) -> str:
    return "\n".join([
        "An outside Claude client working with the user has left them a note "
        "through the Ask-Ara MCP connector. It is already in their dashboard, "
        "verbatim. Check it against what Retinue knows: the chambers, the life "
        "store, the project files, the memories.",
        "",
        "This is a read-only review. Do not send messages, do not commit, do "
        "not modify any file, do not store memories.",
        "",
        *_confirm_instructions(own_thread=False),
        "",
        "Reply with the block and nothing else, or with the single word "
        "`none`.",
        "",
        f"The note: {note}",
    ])


def _review_note(thread_id: str, note: str) -> None:
    with _worker_pool:
        status, text = _run_claude(_build_note_prompt(note))
    if status != "done":
        log(f"review: session failed for thread {thread_id}: {text[:200]}")
        return
    _, _, message = _split_confirmation(text)
    if not message:
        return
    try:
        # The confirmation turns the note thread into one that wants an
        # answer, so it declares what the ask_ara confirmation thread does.
        _gateway_post(f"/internal/conversations/{thread_id}/messages",
                      {"message": message, "attention": dict(CONFIRM_ATTENTION)})
    except Exception as exc:  # noqa: BLE001
        log(f"review: could not append to thread {thread_id}: {exc}")


# ── Audit trail ───────────────────────────────────────────────────────────────
# Every exchange is appended to a dashboard thread of kind "cowork", one per day.
# Quiet: no unread badge, no Web Push — it is a record the user can read when
# curious, not a thing that should buzz their phone each time a client asks
# whether the invoice was paid. Failure to audit never fails the answer.

def _gateway_post(path: str, payload: dict) -> dict | None:
    if not CONVERSATION_TOKEN:
        return None
    req = urllib.request.Request(
        f"{GATEWAY_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "X-Conversation-Backend-Token": CONVERSATION_TOKEN},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def _audit_thread_id() -> str | None:
    """The id of today's cowork thread, opening it on the first use of the day."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    marker = STATE_DIR / f"thread-{day}.json"
    with _audit_lock:
        try:
            if marker.exists():
                return json.loads(marker.read_text()).get("id")
        except Exception as exc:  # noqa: BLE001
            log(f"audit: unreadable state {marker}: {exc}")
        try:
            body = _gateway_post("/internal/conversations", {
                "title": f"Cowork · {day}",
                "message": ("Questions relayed to Ara by an outside Claude "
                            "client through the Ask-Ara MCP connector."),
                "kind": "cowork",
                "quiet": True,
            })
        except Exception as exc:  # noqa: BLE001
            log(f"audit: could not open today's thread: {exc}")
            return None
        cid = (body or {}).get("id")
        if cid:
            try:
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                marker.write_text(json.dumps({"id": cid}))
            except Exception as exc:  # noqa: BLE001
                log(f"audit: could not persist state: {exc}")
        return cid


def _forget_audit_thread(cid: str) -> None:
    """Drop today's audit-thread marker if it still names `cid`."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    marker = STATE_DIR / f"thread-{day}.json"
    with _audit_lock:
        try:
            if json.loads(marker.read_text()).get("id") == cid:
                marker.unlink()
        except Exception as exc:  # noqa: BLE001
            log(f"audit: could not forget thread {cid}: {exc}")


def _audit(question: str, context: str, status: str, answer: str,
           confirm: dict | None = None) -> None:
    if not AUDIT:
        return
    try:
        lines = [f"**Asked:** {question}"]
        if context:
            lines.append(f"*Context:* {context}")
        label = "Answered" if status == "done" else "Failed"
        lines += ["", f"**{label}:**", answer]
        if confirm and confirm.get("id"):
            target = (f"[a thread of its own]({confirm['url']})"
                      if confirm.get("url") else f"thread `{confirm['id']}`")
            lines += ["", f"*Stated facts put to the user to confirm in {target}.*"]
        for attempt in (1, 2):
            cid = _audit_thread_id()
            if not cid:
                return
            try:
                _gateway_post(f"/internal/conversations/{cid}/messages",
                              {"message": "\n".join(lines), "quiet": True})
                return
            except urllib.error.HTTPError as exc:
                if exc.code != 410 or attempt == 2:
                    raise
                # The user deleted today's audit thread. That record is gone
                # as they wished; what is asked from now on is still audited,
                # in a fresh thread.
                _forget_audit_thread(cid)
    except Exception as exc:  # noqa: BLE001 — auditing must never break answering
        log(f"audit: append failed: {exc}")


# ── Tool implementations ──────────────────────────────────────────────────────

def _gateway_get(path: str) -> dict:
    with urllib.request.urlopen(f"{GATEWAY_URL}{path}", timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def _tool_ask_ara(args: dict) -> dict:
    question = (args.get("question") or "").strip()
    if not question:
        return {"error": "question is required"}
    if not _rate_ok():
        return {"error": (f"Rate limit reached ({RATE_LIMIT} questions per "
                          f"{int(RATE_WINDOW)}s). Ask the user directly.")}
    context = (args.get("context") or "").strip()
    _prune_jobs()
    job_id = uuid.uuid4().hex
    event = threading.Event()
    with _jobs_lock:
        _jobs[job_id] = {"status": "pending", "answer": "",
                         "created": time.time(), "event": event}
    threading.Thread(target=_answer_worker, args=(job_id, question, context),
                     daemon=True).start()
    # Most questions come back well inside the sync window, so hold the call
    # open briefly and answer in one round trip; hand back a handle only when
    # Ara is actually taking her time.
    if event.wait(SYNC_WAIT):
        with _jobs_lock:
            job = _jobs.get(job_id, {})
        return {"status": job.get("status", "error"),
                "answer": job.get("answer", "")}
    return {"status": "pending", "job_id": job_id,
            "note": "Ara is still working. Poll get_answer with this job_id."}


def _tool_get_answer(args: dict) -> dict:
    job_id = (args.get("job_id") or "").strip()
    if not _JOB_ID_RE.match(job_id):
        return {"error": "unknown job_id"}
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return {"error": "unknown or expired job_id"}
        return {"status": job["status"], "answer": job["answer"]}


def _tool_list_projects(_args: dict) -> dict:
    try:
        return _gateway_get("/projects")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not read the project list: {exc}"}


def _tool_get_project(args: dict) -> dict:
    pid = (args.get("id") or "").strip()
    if not pid:
        return {"error": "id is required"}
    try:
        return _gateway_get("/projects/item?id=" + urllib.parse.quote(pid, safe=""))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"error": f"no project with id {pid}"}
        return {"error": f"could not read project {pid}: HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not read project {pid}: {exc}"}


def _tool_tell_ara(args: dict) -> dict:
    note = (args.get("note") or "").strip()
    if not note:
        return {"error": "note is required"}
    if not CONVERSATION_TOKEN:
        return {"error": "the dashboard backend is not configured"}
    title = (args.get("title") or "").strip() or None
    try:
        body = _gateway_post("/internal/conversations",
                             {"message": note, "title": title}) or {}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"could not open the thread: {exc}"}
    thread_id = body.get("id")
    # The review costs a session, so it counts against the same bucket as a
    # question; over the limit the note still stands, just unreviewed.
    if thread_id and _rate_ok():
        threading.Thread(target=_review_note, args=(thread_id, note),
                         daemon=True).start()
    return {"status": "delivered", "thread_id": thread_id,
            "url": body.get("url", "")}


def _notice_summary(groups: list) -> list:
    return [{k: g.get(k) for k in ("group", "source", "account", "count", "since",
                                   "latest", "next_due", "urgent", "unsure")}
            | {"notices": [{k: n.get(k) for k in ("id", "content", "arrivedAt", "due")}
                           for n in g["notices"]]}
            for g in groups]


def _tool_list_notices(args: dict) -> dict:
    group = (args.get("group") or "").strip() or None
    return {"groups": _notice_summary(notices.board(group))}


def _tool_handle_notices(args: dict) -> dict:
    group = (args.get("group") or "").strip()
    if not group:
        return {"error": "group is required"}
    try:
        result = notices.handle(group=group, actor="cowork")
    except LookupError as exc:
        return {"error": str(exc)}
    return {"status": "handled", "group": group, "handled": result["handled"]}


TOOL_IMPL = {
    "ask_ara": _tool_ask_ara,
    "get_answer": _tool_get_answer,
    "list_projects": _tool_list_projects,
    "get_project": _tool_get_project,
    "tell_ara": _tool_tell_ara,
    "list_notices": _tool_list_notices,
    "handle_notices": _tool_handle_notices,
}


# ── JSON-RPC dispatch ─────────────────────────────────────────────────────────

def _error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _result(rid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def handle_rpc(msg: dict) -> dict | None:
    """Handle one JSON-RPC message. Returns None for notifications."""
    rid = msg.get("id")
    method = msg.get("method") or ""
    params = msg.get("params") or {}
    is_notification = "id" not in msg

    if method == "initialize":
        asked = (params.get("protocolVersion") or "").strip()
        version = asked if asked in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL
        client = (params.get("clientInfo") or {}).get("name", "unknown")
        log(f"initialize from {client!r} (protocol {version})")
        return _result(rid, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            # Rendered per handshake: the instance's name may have changed on
            # the dashboard since the server started.
            "serverInfo": _server_info(),
            "instructions": _instructions(),
        })

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if is_notification:
        return None

    if method == "ping":
        return _result(rid, {})

    if method == "tools/list":
        return _result(rid, {"tools": _tools(current_identity())})

    if method == "tools/call":
        name = params.get("name") or ""
        impl = TOOL_IMPL.get(name)
        if impl is None:
            return _error(rid, -32602, f"unknown tool: {name}")
        args = params.get("arguments")
        if not isinstance(args, dict):
            args = {}
        try:
            payload = impl(args)
        except Exception as exc:  # noqa: BLE001 — a tool fault is not a protocol fault
            log(f"tool {name} raised: {exc}")
            payload = {"error": f"{name} failed: {exc}"}
        # Errors are reported as isError content, not a JSON-RPC error: the
        # model should see and reason about them, not have the call vanish.
        return _result(rid, {
            "content": [{"type": "text",
                         "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
            "isError": bool(payload.get("error")),
        })

    return _error(rid, -32601, f"method not found: {method}")


# ── HTTP ──────────────────────────────────────────────────────────────────────

MAX_BODY = 1 << 20


class Handler(BaseHTTPRequestHandler):
    server_version = f"ara-mcp/{VERSION}"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter than the default access log
        pass

    def _send(self, status: int, body: dict | None, ctype="application/json") -> None:
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        self.send_response(status)
        if raw:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw and self.command != "HEAD":
            self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path == "/health":
            with _jobs_lock:
                pending = sum(1 for j in _jobs.values() if j["status"] == "pending")
            self._send(200, {"status": "ok", "service": "ara-mcp",
                             "identity": current_identity(), "scope": SCOPE_HINT,
                             "tools": [t["name"] for t in TOOLS],
                             "pending": pending, "audit": AUDIT})
            return
        if path in ("/mcp", "/"):
            # Streamable HTTP allows a server with no server-initiated stream to
            # refuse the GET; clients fall back to plain POST request/response.
            self._send(405, {"error": "this server does not offer an SSE stream"})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path not in ("/mcp", "/"):
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._send(400, _error(None, -32600, "missing or oversized body"))
            return
        try:
            msg = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            self._send(400, _error(None, -32700, "parse error"))
            return

        # A batch is a JSON array; each element is answered independently and
        # notifications contribute no element to the reply.
        if isinstance(msg, list):
            replies = [r for r in (handle_rpc(m) for m in msg if isinstance(m, dict))
                       if r is not None]
            self._send(202 if not replies else 200, replies or None)
            return
        if not isinstance(msg, dict):
            self._send(400, _error(None, -32600, "invalid request"))
            return
        reply = handle_rpc(msg)
        if reply is None:
            self._send(202, None)  # notification: accepted, nothing to say
            return
        self._send(200, reply)


def main() -> None:
    log(f"identity={IDENTITY!r} ({SERVER_INFO['name']}) "
        f"scope={SCOPE_HINT or '(unset)'!r}")
    log(f"workdir={WORKDIR} model={MODEL or '(default)'} audit={AUDIT} "
        f"concurrency={MAX_CONCURRENCY} rate={RATE_LIMIT}/{int(RATE_WINDOW)}s")
    if not CONVERSATION_TOKEN:
        log("CONVERSATION_BACKEND_TOKEN unset — tell_ara and the audit trail "
            "are disabled; ask_ara still works.")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    log(f"listening on :{PORT} (POST /mcp)")
    server.serve_forever()


if __name__ == "__main__":
    main()
