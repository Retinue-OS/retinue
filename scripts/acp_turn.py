#!/usr/bin/env python3
"""One conversation turn over the Agent Client Protocol (ACP).

The web gateway's other way to run a dashboard thread's turn. The default is
`claude -p`: a process that reads a prompt, runs to the end and prints one
JSON envelope — nobody can be asked anything while it runs, so a tool call the
allowlist does not cover is simply denied. Here the turn is driven as an ACP
client instead (https://agentclientprotocol.com): the agent — Claude Code
behind the `claude-agent-acp` adapter, or any other ACP agent — runs as a
subprocess speaking JSON-RPC 2.0 over stdio, one message per line, and while
the turn runs it

- reports what it is doing (`session/update`: text chunks, tool calls, usage),
- and *asks* before a tool call that needs permission
  (`session/request_permission`), which the caller answers.

The process lives for one turn. The session outlives it: a session id is
Claude Code's own (the same transcript `claude -p --resume` reads), so a turn
here can resume a session `claude -p` started and the other way round. That is
what lets the gateway switch backends per turn and fall back at any time.

`run_turn` returns what the gateway reads of a finished `claude -p`: a
return code, stderr, and on stdout the envelope `{"result", "session_id",
"total_cost_usd", "modelUsage"}` — cumulative over the session like the
original, so the gateway's per-turn arithmetic is unchanged.

Design and the gateway side: docs/dashboard.md, "Turns over ACP".
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from typing import Callable, Mapping

PROTOCOL_VERSION = 1
# What the gateway's resume-refusal check looks for (web-gateway.py,
# _RESUME_REFUSED_SIGNATURES): a session the agent no longer has makes the
# gateway start a fresh one with the whole thread, exactly as with `claude -p`.
RESUME_REFUSED = "No conversation found with session ID"
START_TIMEOUT_SECONDS = 120.0
STDERR_TAIL_BYTES = 4000

ALLOW = "allow"
DENY = "deny"
# Not an answer to the question but the end of the turn: the question is
# withdrawn (outcome "cancelled") and the prompt is cancelled (`session/cancel`),
# so the agent stops instead of carrying on without the tool. The turn still
# ends as a finished one (return code 0, `stop_reason` "cancelled",
# `cancelled` true) with whatever it had written: its session is the thread's
# and goes on with the next turn.
CANCEL = "cancel"


class Result:
    """The subset of subprocess.CompletedProcess the gateway reads."""

    def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _AgentGone(Exception):
    """The agent closed its stdout, or did not answer in time."""


class _Agent:
    """The agent subprocess and the JSON-RPC exchange with it."""

    def __init__(self, command: list[str], cwd: str, env: Mapping[str, str]):
        self._stderr = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            command, cwd=cwd, env=dict(env), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self._stderr, text=True, bufsize=1)
        self._inbox: "queue.Queue[dict | None]" = queue.Queue()
        self._next_id = 0
        self._write_lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue  # not protocol: an agent's stray print
                if isinstance(msg, dict):
                    self._inbox.put(msg)
        except (OSError, ValueError):
            pass
        self._inbox.put(None)

    def send(self, msg: dict) -> None:
        with self._write_lock:
            try:
                self.proc.stdin.write(json.dumps(msg) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise _AgentGone(f"agent stdin closed: {exc}") from exc

    def call(self, method: str, params: dict, on_incoming: Callable[[dict], None],
             timeout: float | None = None) -> dict:
        """Send a request and return its response message, handing every
        notification and agent-side request that arrives meanwhile to
        `on_incoming`. `timeout` None waits as long as the agent lives."""
        self._next_id += 1
        mine = self._next_id
        self.send({"jsonrpc": "2.0", "id": mine, "method": method, "params": params})
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            wait = None if deadline is None else max(0.0, deadline - time.monotonic())
            try:
                msg = self._inbox.get(timeout=wait)
            except queue.Empty:
                raise _AgentGone(f"no answer to {method} within {timeout:.0f}s") from None
            if msg is None:
                raise _AgentGone(f"agent exited during {method}")
            if msg.get("id") == mine and "method" not in msg:
                return msg
            on_incoming(msg)

    def stderr_tail(self) -> str:
        try:
            self._stderr.seek(0, os.SEEK_END)
            size = self._stderr.tell()
            self._stderr.seek(max(0, size - STDERR_TAIL_BYTES))
            return self._stderr.read().decode("utf-8", "replace").strip()
        except (OSError, ValueError):
            return ""

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        try:
            self._stderr.close()
        except OSError:
            pass


def tool_name(tool_call: Mapping) -> str:
    """The tool a `toolCall` names: Claude Code's own name where the adapter
    passes it (`_meta.claudeCode.toolName`), else the protocol's."""
    meta = tool_call.get("_meta")
    if isinstance(meta, dict):
        claude = meta.get("claudeCode")
        if isinstance(claude, dict) and claude.get("toolName"):
            return str(claude["toolName"])
    return str(tool_call.get("name") or tool_call.get("kind") or "tool")


def describe_permission(params: Mapping) -> dict:
    """What a permission question shows: the tool, a one-line title, and the
    detail worth reading before saying yes (a command, a path, a URL)."""
    call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    raw = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else {}
    detail = ""
    for key in ("command", "file_path", "path", "url", "query", "pattern", "prompt"):
        if isinstance(raw.get(key), str) and raw[key].strip():
            detail = raw[key].strip()
            break
    if not detail and raw:
        detail = json.dumps(raw, ensure_ascii=False)
    reason = raw.get("description") if isinstance(raw.get("description"), str) else ""
    return {"tool": tool_name(call), "title": str(call.get("title") or "").strip(),
            "detail": detail, "reason": reason.strip(), "input": raw}


def _pick_option(options: list, kinds: tuple[str, ...]) -> str | None:
    for kind in kinds:
        for opt in options:
            if isinstance(opt, dict) and opt.get("kind") == kind and opt.get("optionId"):
                return str(opt["optionId"])
    return None


def _envelope(session_id: str, text: str, cost_total, turn_models: dict,
              baseline: Mapping | None) -> dict:
    """The `claude -p` envelope for this turn, cumulative over the session.

    The agent reports the session's cost so far and this turn's tokens per
    model. `modelUsage` is rebuilt from the baseline the gateway stored after
    the turn before: its entries, plus this turn's output tokens per model,
    with the turn's cost put on the model that wrote the most."""
    base_models = (baseline or {}).get("models") or {}
    base_total = (baseline or {}).get("total_cost_usd")
    usage = {mid: {k: v for k, v in entry.items() if k in ("costUSD", "outputTokens")}
             for mid, entry in base_models.items() if isinstance(entry, dict)}
    for mid, tokens in turn_models.items():
        entry = usage.setdefault(mid, {})
        entry["outputTokens"] = (entry.get("outputTokens") or 0) + tokens
        entry.setdefault("canonicalModel", mid)
    if isinstance(cost_total, (int, float)) and turn_models:
        spent = cost_total - base_total if isinstance(base_total, (int, float)) else cost_total
        lead = max(turn_models, key=lambda m: turn_models[m])
        usage[lead]["costUSD"] = (usage[lead].get("costUSD") or 0) + max(0.0, spent)
    return {"result": text, "session_id": session_id, "backend": "acp",
            "total_cost_usd": cost_total if isinstance(cost_total, (int, float)) else None,
            "modelUsage": usage}


def run_turn(*, command: list[str], cwd: str, env: Mapping[str, str], prompt: str,
             resume_id: str | None = None, model: str = "", mode: str = "default",
             baseline: Mapping | None = None, options: Mapping | None = None,
             ask_permission: Callable[[dict], str] | None = None,
             on_status: Callable[[str], None] | None = None,
             on_text: Callable[[str], None] | None = None) -> Result:
    """Run one turn and return it shaped like a finished `claude -p`.

    `command` starts the agent. `model` reaches Claude Code as ANTHROPIC_MODEL
    (any id the model endpoint in `env` serves). `mode` is the permission mode
    asked for; one the agent does not offer falls back to "default", which
    asks more, never less. `options` are Claude Code session options the
    adapter takes at session start (`_meta.claudeCode.options`:
    `additionalDirectories`, `extraArgs`); another agent ignores them.
    `ask_permission` gets `describe_permission()`'s
    dict and returns ALLOW, DENY or CANCEL — it may block for as long as the
    answer takes; without it every request is denied. CANCEL ends the turn
    (see CANCEL); every later question of the same turn is withdrawn unasked. `on_status` hears each tool
    call's title, `on_text` the reply so far whenever it grows.
    """
    run_env = dict(env)
    if model:
        run_env["ANTHROPIC_MODEL"] = model
    try:
        agent = _Agent(command, cwd, run_env)
    except OSError as exc:
        return Result(127, stderr=f"could not start the ACP agent {command[0]!r}: {exc}")

    state = {"text": "", "cost": None, "models": {}, "session_id": "", "cancelled": False}
    start: dict = {"cwd": cwd, "mcpServers": []}
    if options:
        start["_meta"] = {"claudeCode": {"options": dict(options)}}

    def notify(callback, value) -> None:
        if callback is None:
            return
        try:
            callback(value)
        except Exception as exc:  # noqa: BLE001 - a display hook never fails a turn
            print(f"[acp-turn] status hook failed: {exc!r}", flush=True)

    def on_incoming(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "session/update":
            update = params.get("update") if isinstance(params.get("update"), dict) else {}
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = update.get("content")
                if isinstance(content, dict) and content.get("type") == "text":
                    state["text"] += str(content.get("text") or "")
                    notify(on_text, state["text"])
            elif kind in ("tool_call", "tool_call_update"):
                if kind == "tool_call" and state["text"]:
                    # What `claude -p` returns is the last assistant message:
                    # words said before a tool call are narration, not the reply.
                    state["text"] = ""
                    notify(on_text, "")
                title = str(update.get("title") or "").strip()
                if title:
                    notify(on_status, title)
            elif kind == "usage_update":
                cost = update.get("cost")
                if isinstance(cost, dict) and isinstance(cost.get("amount"), (int, float)):
                    state["cost"] = cost["amount"]
            return
        if method == "session/request_permission" and "id" in msg:
            options = params.get("options") if isinstance(params.get("options"), list) else []
            decision = CANCEL if state["cancelled"] else DENY
            if ask_permission is not None and not state["cancelled"]:
                try:
                    decision = ask_permission(describe_permission(params))
                except Exception as exc:  # noqa: BLE001 - an unanswerable question is a no
                    print(f"[acp-turn] permission hook failed: {exc!r}", flush=True)
            if decision == CANCEL:
                # The question is withdrawn and the turn cancelled: the agent
                # stops here, rather than going on without the tool and
                # perhaps asking the next question.
                agent.send({"jsonrpc": "2.0", "id": msg["id"],
                            "result": {"outcome": {"outcome": "cancelled"}}})
                if not state["cancelled"]:
                    state["cancelled"] = True
                    agent.send({"jsonrpc": "2.0", "method": "session/cancel",
                                "params": {"sessionId": state["session_id"]
                                           or params.get("sessionId") or ""}})
                return
            # Never the agent's own "always" option: where it stores the rule
            # (the session, or the working directory's local settings every
            # other session reads) is the agent's choice, not the caller's.
            option = (_pick_option(options, ("allow_once",)) if decision == ALLOW
                      else _pick_option(options, ("reject_once", "reject_always")))
            outcome = ({"outcome": "selected", "optionId": option} if option
                       else {"outcome": "cancelled"})
            agent.send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": outcome}})
            return
        if method and "id" in msg:
            # A client capability this client did not announce (files, terminals).
            agent.send({"jsonrpc": "2.0", "id": msg["id"],
                        "error": {"code": -32601, "message": f"method not supported: {method}"}})

    def failed(reply: dict) -> str:
        err = reply.get("error")
        if isinstance(err, dict):
            return f"{err.get('message') or 'error'} (code {err.get('code')})"
        return ""

    try:
        reply = agent.call("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                   "terminal": False}}, on_incoming, START_TIMEOUT_SECONDS)
        if failed(reply):
            return Result(1, stderr=f"ACP initialize failed: {failed(reply)}")
        if resume_id:
            reply = agent.call("session/resume", {"sessionId": resume_id, **start},
                               on_incoming, START_TIMEOUT_SECONDS)
            if failed(reply):
                return Result(1, stderr=f"{RESUME_REFUSED}: {resume_id} ({failed(reply)})")
            session_id = resume_id
        else:
            reply = agent.call("session/new", start,
                               on_incoming, START_TIMEOUT_SECONDS)
            if failed(reply):
                return Result(1, stderr=f"ACP session/new failed: {failed(reply)}")
            session_id = str((reply.get("result") or {}).get("sessionId") or "")
            if not session_id:
                return Result(1, stderr="ACP session/new returned no session id")
        state["session_id"] = session_id
        modes = (reply.get("result") or {}).get("modes")
        offered = [m.get("id") for m in (modes or {}).get("availableModes", [])
                   if isinstance(m, dict)]
        wanted = mode if mode in offered else "default"
        if wanted in offered and (modes or {}).get("currentModeId") != wanted:
            reply = agent.call("session/set_mode", {"sessionId": session_id, "modeId": wanted},
                               on_incoming, START_TIMEOUT_SECONDS)
            if failed(reply):
                return Result(1, stderr=f"ACP session/set_mode failed: {failed(reply)}")

        reply = agent.call("session/prompt", {
            "sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]},
            on_incoming, None)
        if failed(reply):
            return Result(1, stdout=json.dumps({"session_id": session_id,
                                                "result": failed(reply)}),
                          stderr=f"ACP session/prompt failed: {failed(reply)}")
        result = reply.get("result") if isinstance(reply.get("result"), dict) else {}
        quota = (result.get("_meta") or {}).get("quota") if isinstance(
            result.get("_meta"), dict) else None
        for entry in (quota or {}).get("model_usage") or []:
            if isinstance(entry, dict) and entry.get("model"):
                tokens = (entry.get("token_count") or {}).get("outputTokens")
                if isinstance(tokens, (int, float)) and tokens:
                    state["models"][str(entry["model"])] = tokens
        stop = result.get("stopReason")
        envelope = _envelope(session_id, state["text"].strip(), state["cost"],
                             state["models"], baseline if resume_id else None)
        envelope["stop_reason"] = stop
        if state["cancelled"]:
            # Cancelled by the caller (CANCEL): a turn that ended as asked,
            # not a failure. Whatever stop reason the agent gave, the turn
            # is over and its session is kept.
            envelope["stop_reason"] = "cancelled"
            envelope["cancelled"] = True
            return Result(0, stdout=json.dumps(envelope))
        if stop == "cancelled":
            return Result(1, stdout=json.dumps({**envelope, "result": "the turn was cancelled"}),
                          stderr="the turn was cancelled")
        return Result(0, stdout=json.dumps(envelope))
    except _AgentGone as exc:
        tail = agent.stderr_tail()
        return Result(1, stderr=f"{exc}" + (f"\n{tail}" if tail else ""))
    finally:
        agent.close()
