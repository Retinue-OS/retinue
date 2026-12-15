#!/usr/bin/env python3
"""Checks for the Ask-Ara MCP server's protocol handling and tool boundary.

The answering session (a `claude -p` subprocess) is stubbed throughout — these
checks are about the JSON-RPC surface an outside client sees, the read-only
boundary, and the rate limit, none of which should need a model to verify.

    python3 tests/test_ara_mcp_server.py
"""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"

# Import-time env: a tiny sync window keeps the tests fast, and a state dir in
# /tmp keeps them off the real one.
_TMP = tempfile.mkdtemp(prefix="ara-mcp-test-")
os.environ["ARA_MCP_SYNC_WAIT"] = "5"
os.environ["ARA_MCP_STATE_DIR"] = _TMP
os.environ["ARA_MCP_AUDIT"] = "0"
os.environ.setdefault("ARA_MCP_RATE_LIMIT", "30")

spec = importlib.util.spec_from_file_location(
    "ara_mcp_server", SCRIPTS_DIR / "ara-mcp-server.py"
)
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)


def call(method, params=None, rid=1):
    msg = {"jsonrpc": "2.0", "method": method}
    if rid is not None:
        msg["id"] = rid
    if params is not None:
        msg["params"] = params
    return mcp.handle_rpc(msg)


def tool(name, args=None):
    """Call a tool and return its decoded payload."""
    reply = call("tools/call", {"name": name, "arguments": args or {}})
    content = reply["result"]["content"]
    assert content[0]["type"] == "text"
    return json.loads(content[0]["text"]), reply["result"].get("isError", False)


def test_initialize_carries_instructions():
    """The instructions field is the whole point: it retrains the client to ask
    Ara before interrupting the user."""
    res = call("initialize", {"protocolVersion": "2025-06-18",
                              "clientInfo": {"name": "test"}})["result"]
    assert res["protocolVersion"] == "2025-06-18"
    assert res["serverInfo"]["name"] == "ara"
    assert "tools" in res["capabilities"]
    instructions = res["instructions"]
    assert "ask_ara" in instructions
    # It must say to fall back to the user, not to stop.
    assert "user" in instructions.lower()
    print("ok: initialize returns capabilities and client instructions")


def test_identity_defaults_to_ara_and_is_configurable():
    """A deployment names its own instance; the default is unchanged.

    Two instances attached to one client are namespaced by the client, so the
    tools never collide — what collides is meaning, and that is fixed here.
    """
    assert mcp.IDENTITY == "Ara"
    assert mcp._server_info() == {"name": "ara", "title": "Ask Ara",
                                  "version": mcp.VERSION}
    info = mcp._server_info("Ara (work)")
    assert info["title"] == "Ask Ara (work)"
    # The name goes on the wire, so it must survive any identity a deployment
    # picks — punctuation, spaces, case.
    assert info["name"] == "ara-work"
    assert mcp._slug("  !!  ") == "ara"
    print("ok: the instance identity defaults to Ara and yields a safe slug")


def test_instructions_disambiguate_several_instances():
    """The handshake text has to name this instance and admit to the others."""
    raw = mcp._instructions("Ara (work)", "invoices, the board, staff")
    # The text is wrapped on render, so read it as prose, not as lines.
    text = " ".join(raw.split())
    assert "Ara (work) coordinates Retinue" in text
    assert "It covers: invoices, the board, staff." in text
    # Without this, a misrouted question is answered plausibly and wrongly.
    assert "several Retinue instances" in text
    assert "not held here" in text
    assert "ask_ara" in text and "user" in text.lower()
    # An instance with no declared remit says nothing about one.
    assert "It covers:" not in mcp._instructions("Ara", "")
    print("ok: the instructions name this instance and route questions by remit")


def test_the_remit_reaches_the_answering_session():
    """Saying "not mine" is only possible if the session knows its own remit."""
    scoped = mcp._build_prompt("Which invoices are open?", "",
                               identity="Ara (work)", scope="the company")
    assert "You are Ara (work)" in scoped and "the company" in scoped
    assert "outside your remit" in scoped
    # Unscoped deployments — the single-instance case — get the prompt they had.
    plain = mcp._build_prompt("Which invoices are open?", "", scope="")
    assert "outside your remit" not in plain
    assert "read-only" in plain.lower()
    print("ok: a declared remit reaches the answering prompt, and only then")


def test_initialize_negotiates_protocol_version():
    """An older client gets its own version back; an unknown one gets ours."""
    assert call("initialize", {"protocolVersion": "2024-11-05"})["result"][
        "protocolVersion"] == "2024-11-05"
    assert call("initialize", {"protocolVersion": "1999-01-01"})["result"][
        "protocolVersion"] == mcp.DEFAULT_PROTOCOL
    assert call("initialize", {})["result"][
        "protocolVersion"] == mcp.DEFAULT_PROTOCOL
    print("ok: protocol version negotiation")


def test_notifications_get_no_reply():
    """A JSON-RPC notification has no id and must not be answered."""
    assert mcp.handle_rpc({"jsonrpc": "2.0",
                           "method": "notifications/initialized"}) is None
    assert mcp.handle_rpc({"jsonrpc": "2.0", "method": "ping"}) is None
    print("ok: notifications produce no response")


def test_ping_and_unknown_method():
    assert call("ping")["result"] == {}
    err = call("does/not/exist")["error"]
    assert err["code"] == -32601
    print("ok: ping answers, unknown method is -32601")


def test_tools_list_is_read_only():
    """No tool may send, commit, or edit. tell_ara writes a note and
    handle_notices closes a notice-board group; they are the only ones that
    leave a mark, and must not claim to be read-only."""
    names = [t["name"] for t in call("tools/list")["result"]["tools"]]
    assert names == ["ask_ara", "get_answer", "list_projects",
                     "get_project", "tell_ara", "list_notices",
                     "handle_notices"], names
    for t in call("tools/list")["result"]["tools"]:
        assert t["description"] and t["inputSchema"]["type"] == "object"
        expected = t["name"] not in ("tell_ara", "handle_notices")
        assert t["annotations"]["readOnlyHint"] is expected, t["name"]
    print("ok: the tool list is the read-only set, the two writers flagged correctly")


def _capture_session(prompt):
    """Run ``_run_claude`` up to the exec, returning its (argv, kwargs)."""
    captured = {}

    def fake_run(cmd, **kw):
        captured["call"] = (cmd, kw)
        raise RuntimeError("stop before exec")

    real = mcp.subprocess.run
    mcp.subprocess.run = fake_run
    try:
        mcp._run_claude(prompt)
    finally:
        mcp.subprocess.run = real
    return captured["call"]


def test_forbidden_tools_are_stripped_from_the_session():
    """File mutation is removed from the answering session outright."""
    for name in ("Write", "Edit", "NotebookEdit"):
        assert name in mcp.FORBIDDEN_TOOLS
    cmd, _ = _capture_session("hello")
    for name in mcp.FORBIDDEN_TOOLS:
        assert "--disallowed-tools" in cmd and name in cmd, name
    # No permission-mode override: `claude -p` then auto-denies anything the
    # settings allowlist does not already permit.
    assert "--permission-mode" not in cmd
    assert "--dangerously-skip-permissions" not in cmd
    print("ok: the answering session cannot write, edit, or skip permissions")


def test_the_prompt_is_fed_on_stdin_not_as_an_argument():
    """--disallowed-tools is variadic, so a trailing prompt is read as a tool.

    A positional prompt after it never reaches the session; the CLI aborts with
    "Input must be provided either through stdin or as a prompt argument".
    """
    cmd, kw = _capture_session("what is the GV date?")
    assert "what is the GV date?" not in cmd
    assert kw.get("input") == "what is the GV date?"
    # Nothing positional at all: every argument is a flag or a flag's value.
    assert cmd[-1] in mcp.FORBIDDEN_TOOLS or cmd[-1].startswith("-")
    print("ok: the prompt reaches the session on stdin")


def test_the_answering_session_inherits_no_secret():
    """The server holds whatever .env put into the container; the session it
    spawns gets the allowlist (scripts/session_env.py), not a copy of that.

    An outside client's question is untrusted input, so of all sessions this
    one must not carry the mailbox password or the model-gateway keys."""
    secrets = {"EMAIL_PASS": "mail-pw", "LITELLM_MASTER_KEY": "sk-master",
               "RETINUE_LITELLM_KEY": "sk-picker", "OPENROUTER_API_KEY": "sk-or",
               "TRAEFIK_BASIC_AUTH_USERS": "u:$apr1$h", "GITHUB_TOKEN": "ghp_x"}
    needed = {"EMAIL_BACKEND_TOKEN": "email-cap", "ANTHROPIC_API_KEY": "sk-ant",
              "CONVERSATION_BACKEND_TOKEN": "conv-cap", "WEB_GATEWAY_PORT": "8080",
              "RETINUE_SESSION_MODEL": "stale-stamp"}
    saved = {k: os.environ.get(k) for k in {**secrets, **needed}}
    os.environ.update(secrets)
    os.environ.update(needed)
    real_model, real_frontier = mcp.MODEL, mcp.FRONTIER_MODEL
    try:
        # Router tier below a configured frontier: junior gets her escape hatch.
        mcp.MODEL, mcp.FRONTIER_MODEL = "haiku", "opus"
        _, kw = _capture_session("what is the GV date?")
        env = kw["env"]
        for name in secrets:
            assert name not in env, f"{name} inherited by the answering session"
        for name in ("EMAIL_BACKEND_TOKEN", "ANTHROPIC_API_KEY",
                     "CONVERSATION_BACKEND_TOKEN"):
            assert env[name] == needed[name], name
        assert env["EMAIL_BACKEND_URL"] == "http://localhost:8080/internal/email"
        assert env["RETINUE_SESSION_MODEL"] == "haiku", "stamped per spawn"
        assert env["RETINUE_ESCALATE_FILE"].startswith(
            str(mcp.Path(mcp.tempfile.gettempdir())))
        # Senior has nobody to escalate to: no flag, and the stamp follows.
        mcp.MODEL = "opus"
        _, kw = _capture_session("again")
        assert "RETINUE_ESCALATE_FILE" not in kw["env"]
        assert kw["env"]["RETINUE_SESSION_MODEL"] == "opus"
        # No model at all: no stamp — never the stale inherited one.
        mcp.MODEL, mcp.FRONTIER_MODEL = "", ""
        assert "RETINUE_SESSION_MODEL" not in _capture_session("x")[1]["env"]
    finally:
        mcp.MODEL, mcp.FRONTIER_MODEL = real_model, real_frontier
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print("ok: the answering session gets the allowlisted environment, no secret")


def _stream(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


def _assistant(mid, *blocks):
    return {"type": "assistant", "message": {"id": mid, "content": list(blocks)}}


def _with_fake_run(fake):
    real_run = mcp.subprocess.run
    real_fresh = mcp.claude_auth.ensure_fresh_credentials
    mcp.subprocess.run = fake
    mcp.claude_auth.ensure_fresh_credentials = lambda **kw: None
    try:
        return mcp._run_once("q", "", None)
    finally:
        mcp.subprocess.run = real_run
        mcp.claude_auth.ensure_fresh_credentials = real_fresh


def test_the_session_cannot_park_a_command_in_the_background():
    """A backgrounded Bash job keeps `claude -p` alive until TIMEOUT."""
    cmd, kw = _capture_session("hello")
    assert kw["env"].get("CLAUDE_CODE_DISABLE_BACKGROUND_TASKS") == "1"
    assert "--output-format=stream-json" in cmd and "--verbose" in cmd
    print("ok: the answering session runs without background tasks, streaming")


def test_the_answer_is_read_from_the_result_event():
    out = _stream({"type": "system", "subtype": "init"},
                  _assistant("m1", {"type": "text", "text": "Looking."},
                             {"type": "tool_use", "name": "Bash", "input": {}}),
                  _assistant("m2", {"type": "text", "text": "The GV is on 29 August."}),
                  {"type": "result", "subtype": "success",
                   "result": "The GV is on 29 August."})

    class Proc:
        returncode, stdout, stderr = 0, out, ""

    assert _with_fake_run(lambda cmd, **kw: Proc()) == (
        "done", "The GV is on 29 August.")
    print("ok: the answer comes from the stream's result event")


def test_a_session_killed_after_answering_keeps_its_answer():
    """The session answered, then hung; the kill must not discard the answer."""
    out = _stream(_assistant("m1", {"type": "tool_use", "name": "Bash", "input": {}}),
                  _assistant("m2", {"type": "text", "text": "Anouk wants gyoza."}),
                  _assistant("m2", {"type": "text", "text": "Andrea wants a bowl."}))
    out = out.encode() + b'{"type": "assist'  # truncated by the kill

    def fake(cmd, **kw):
        raise mcp.subprocess.TimeoutExpired(cmd, kw["timeout"], output=out)

    status, text = _with_fake_run(fake)
    assert status == "done", text
    assert text == "Anouk wants gyoza.\n\nAndrea wants a bowl."
    print("ok: an answer given before the kill is returned")


def test_a_session_killed_mid_work_is_still_an_error():
    """A progress note next to a tool call is not an answer."""
    out = _stream(_assistant("m1", {"type": "text", "text": "Searching the messages."},
                             {"type": "tool_use", "name": "Bash", "input": {}}))

    def fake(cmd, **kw):
        raise mcp.subprocess.TimeoutExpired(cmd, kw["timeout"], output=out.encode())

    status, text = _with_fake_run(fake)
    assert status == "error" and "did not answer within" in text, text
    assert _with_fake_run(lambda cmd, **kw: (_ for _ in ()).throw(
        mcp.subprocess.TimeoutExpired(cmd, 1, output=None)))[0] == "error"
    print("ok: a session killed while still working reports the timeout")


def test_a_subagents_text_is_not_salvaged_as_the_answer():
    """Killed while a dispatched subagent works: its text is not the answer."""
    sub = _assistant("s1", {"type": "text", "text": "Draft: Dear Anouk, ..."})
    sub["parent_tool_use_id"] = "toolu_1"
    out = _stream(_assistant("m1", {"type": "tool_use", "id": "toolu_1",
                                    "name": "Agent", "input": {}}), sub)

    def fake(cmd, **kw):
        raise mcp.subprocess.TimeoutExpired(cmd, kw["timeout"], output=out.encode())

    status, text = _with_fake_run(fake)
    assert status == "error" and "did not answer within" in text, text
    print("ok: a subagent's text is not taken for the session's answer")


def test_ask_ara_returns_the_answer_synchronously():
    real = mcp._run_claude
    mcp._run_claude = lambda prompt: ("done", "The GV is on 29 August.")
    try:
        payload, is_error = tool("ask_ara", {"question": "When is the GV?"})
    finally:
        mcp._run_claude = real
    assert is_error is False
    assert payload["status"] == "done"
    assert "29 August" in payload["answer"]
    print("ok: a fast answer comes back in one round trip")


def test_ask_ara_hands_back_a_job_when_slow():
    """A slow answer must not hang the call; the client polls get_answer."""
    import threading
    release = threading.Event()

    def slow(prompt):
        release.wait(10)
        return "done", "eventually"

    real, real_wait = mcp._run_claude, mcp.SYNC_WAIT
    mcp._run_claude, mcp.SYNC_WAIT = slow, 0.2
    try:
        payload, _ = tool("ask_ara", {"question": "something slow"})
        assert payload["status"] == "pending", payload
        job_id = payload["job_id"]
        assert tool("get_answer", {"job_id": job_id})[0]["status"] == "pending"
        release.set()
        job = mcp._jobs[job_id]
        assert job["event"].wait(10)
        assert tool("get_answer", {"job_id": job_id})[0]["answer"] == "eventually"
    finally:
        release.set()
        mcp._run_claude, mcp.SYNC_WAIT = real, real_wait
    print("ok: a slow answer yields a job handle that get_answer resolves")


def test_ask_ara_reports_a_failed_session_as_an_error():
    real = mcp._run_claude
    mcp._run_claude = lambda prompt: ("error", "boom")
    try:
        payload, _ = tool("ask_ara", {"question": "x"})
    finally:
        mcp._run_claude = real
    assert payload["status"] == "error" and payload["answer"] == "boom"
    print("ok: a failed answering session is reported, not swallowed")


def test_prompt_states_the_read_only_contract():
    prompt = mcp._build_prompt("When is the GV?", "drafting the agenda")
    low = prompt.lower()
    assert "read-only" in low
    assert "do not send" in low and "do not commit" in low
    # The "say you don't know" instruction is what makes the client's fallback
    # to the user correct rather than a guess dressed up as an answer.
    assert "do not know" in low
    assert "When is the GV?" in prompt and "drafting the agenda" in prompt
    print("ok: the answering prompt states the read-only, no-guessing contract")


def test_bad_arguments_are_reported_as_tool_errors():
    """A tool fault is content with isError, not a JSON-RPC error — the model
    should see it and react."""
    payload, is_error = tool("ask_ara", {"question": "   "})
    assert is_error is True and "required" in payload["error"]
    payload, is_error = tool("get_answer", {"job_id": "not-a-job"})
    assert is_error is True
    payload, is_error = tool("get_answer", {"job_id": "0" * 32})
    assert is_error is True and "expired" in payload["error"]
    payload, is_error = tool("tell_ara", {"note": ""})
    assert is_error is True
    print("ok: bad arguments surface as isError content")


def test_unknown_tool_is_a_protocol_error():
    err = call("tools/call", {"name": "rm_rf", "arguments": {}})["error"]
    assert err["code"] == -32602 and "rm_rf" in err["message"]
    print("ok: an unknown tool name is rejected")


def test_a_raising_tool_does_not_break_the_protocol():
    real = mcp.TOOL_IMPL["list_projects"]
    mcp.TOOL_IMPL["list_projects"] = lambda args: (_ for _ in ()).throw(
        RuntimeError("gateway down"))
    try:
        payload, is_error = tool("list_projects")
    finally:
        mcp.TOOL_IMPL["list_projects"] = real
    assert is_error is True and "gateway down" in payload["error"]
    print("ok: a raising tool becomes an error result, not a dropped call")


def test_rate_limit_refuses_and_points_at_the_user():
    real_limit, real_hits = mcp.RATE_LIMIT, list(mcp._rate_hits)
    mcp.RATE_LIMIT = 2
    mcp._rate_hits.clear()
    real = mcp._run_claude
    mcp._run_claude = lambda prompt: ("done", "ok")
    try:
        assert tool("ask_ara", {"question": "a"})[0]["status"] == "done"
        assert tool("ask_ara", {"question": "b"})[0]["status"] == "done"
        payload, is_error = tool("ask_ara", {"question": "c"})
        assert is_error is True
        assert "Rate limit" in payload["error"]
        # It must tell the client what to do instead of just failing.
        assert "user" in payload["error"]
    finally:
        mcp._run_claude = real
        mcp.RATE_LIMIT = real_limit
        mcp._rate_hits.clear()
        mcp._rate_hits.extend(real_hits)
    print("ok: the rate limit refuses and redirects the client to the user")


def test_job_pruning_keeps_pending_work():
    real_retention = mcp.JOB_RETENTION_SECONDS
    mcp.JOB_RETENTION_SECONDS = 0
    try:
        with mcp._jobs_lock:
            mcp._jobs.clear()
            mcp._jobs["a" * 32] = {"status": "done", "answer": "x",
                                   "created": 0, "finished": 0,
                                   "event": mcp.threading.Event()}
            mcp._jobs["b" * 32] = {"status": "pending", "answer": "",
                                   "created": 0,
                                   "event": mcp.threading.Event()}
        mcp._prune_jobs()
        assert "a" * 32 not in mcp._jobs
        assert "b" * 32 in mcp._jobs, "a pending job must never be pruned"
    finally:
        mcp.JOB_RETENTION_SECONDS = real_retention
        with mcp._jobs_lock:
            mcp._jobs.clear()
    print("ok: finished jobs expire, pending ones survive")


REPLY_WITH_FACTS = """The declaration is due on 21 September.

<<<confirm
Title: Steuererklärung eingereicht?
Die Cowork-Sitzung meldet: eingereicht am 20.09.
[[chip: Stimmt | Ja, übernehmen.]] · [[chip: Verwerfen | Nein, verwerfen.]]
confirm>>>
"""


def test_the_prompts_ask_for_confirmation_instead_of_recording():
    """Stated facts are put to the user, never stored by the session."""
    for prompt in (mcp._build_prompt("Is it filed?", "I just filed it"),
                   mcp._build_note_prompt("Filed the return today.")):
        low = prompt.lower()
        assert "do not store memories" in low
        assert mcp.CONFIRM_OPEN in prompt and mcp.CONFIRM_CLOSE in prompt
        assert "[[chip:" in prompt
    assert "Title:" in mcp._build_prompt("q", "c")
    assert "Title:" not in mcp._build_note_prompt("n")
    print("ok: both prompts ask for a confirmation block, not a recording")


def test_split_confirmation():
    rest, title, message = mcp._split_confirmation(REPLY_WITH_FACTS)
    assert rest == "The declaration is due on 21 September.", rest
    assert title == "Steuererklärung eingereicht?"
    assert message.startswith("Die Cowork-Sitzung meldet")
    assert "[[chip: Stimmt" in message and mcp.CONFIRM_CLOSE not in message
    # No block: the reply passes through untouched.
    assert mcp._split_confirmation("Just an answer.") == ("Just an answer.", None, None)
    # An empty block is stripped but opens nothing.
    rest, title, message = mcp._split_confirmation(
        f"Answer.\n{mcp.CONFIRM_OPEN}\nTitle: x\n{mcp.CONFIRM_CLOSE}")
    assert (rest, title, message) == ("Answer.", None, None)
    # A note review answers the block alone, without a title.
    rest, title, message = mcp._split_confirmation(
        f"{mcp.CONFIRM_OPEN}\nBitte bestätigen.\n{mcp.CONFIRM_CLOSE}")
    assert (rest, title, message) == ("", None, "Bitte bestätigen.")
    print("ok: the confirmation block is lifted out cleanly")


def _capture_gateway():
    posts = []

    def fake_post(path, payload):
        posts.append((path, payload))
        return {"id": "t-%d" % len(posts), "url": "https://dash/c/t-%d" % len(posts)}
    return posts, fake_post


def test_ask_ara_opens_a_confirmation_thread_and_hides_the_block():
    posts, fake_post = _capture_gateway()
    real_run, real_post = mcp._run_claude, mcp._gateway_post
    mcp._run_claude = lambda prompt: ("done", REPLY_WITH_FACTS)
    mcp._gateway_post = fake_post
    try:
        payload, _ = tool("ask_ara", {"question": "Is it filed?",
                                      "context": "I filed it yesterday"})
    finally:
        mcp._run_claude, mcp._gateway_post = real_run, real_post
    assert payload["answer"] == "The declaration is due on 21 September."
    assert mcp.CONFIRM_OPEN not in payload["answer"]
    threads = [pl for path, pl in posts if path == "/internal/conversations"]
    assert len(threads) == 1, posts
    assert threads[0]["title"] == "Steuererklärung eingereicht?"
    # Never quiet, and never the cowork audit thread.
    assert not threads[0].get("quiet") and threads[0].get("kind") != "cowork"
    # It declares how much it matters: undeclared, the attention model would
    # list it as passive and never push it.
    assert threads[0].get("attention") == mcp.CONFIRM_ATTENTION, threads[0]
    assert threads[0]["attention"]["importance"] >= 3.5, "active needs importance 3.5+"
    print("ok: stated facts open a thread of their own; the client never sees the block")


def test_ask_ara_opens_the_thread_before_answering():
    """A slow gateway must not let "done" overtake the confirmation thread."""
    import time
    posts = []

    def slow_post(path, payload):
        time.sleep(0.3)
        posts.append((path, payload))
        return {"id": "t-1", "url": "https://dash/c/t-1"}
    real_run, real_post = mcp._run_claude, mcp._gateway_post
    mcp._run_claude = lambda prompt: ("done", REPLY_WITH_FACTS)
    mcp._gateway_post = slow_post
    try:
        payload, _ = tool("ask_ara", {"question": "Is it filed?"})
        opened = [pl for path, pl in posts if path == "/internal/conversations"]
    finally:
        mcp._run_claude, mcp._gateway_post = real_run, real_post
    assert payload["status"] == "done", payload
    assert len(opened) == 1, posts
    print("ok: the confirmation thread exists by the time the answer is done")


def test_ask_ara_without_facts_opens_nothing():
    posts, fake_post = _capture_gateway()
    real_run, real_post = mcp._run_claude, mcp._gateway_post
    mcp._run_claude = lambda prompt: ("done", "Nothing new here.")
    mcp._gateway_post = fake_post
    try:
        payload, _ = tool("ask_ara", {"question": "When is the GV?"})
    finally:
        mcp._run_claude, mcp._gateway_post = real_run, real_post
    assert payload["answer"] == "Nothing new here." and posts == [], posts
    print("ok: an answer without stated facts opens no thread")


def test_tell_ara_review_appends_to_the_note_thread():
    import threading
    posts, fake_post = _capture_gateway()
    reviewed = threading.Event()
    block = f"{mcp.CONFIRM_OPEN}\nBitte bestätigen.\n{mcp.CONFIRM_CLOSE}"

    def fake_run(prompt):
        assert "Filed the return today." in prompt
        return "done", block

    real_run, real_post, real_token = mcp._run_claude, mcp._gateway_post, mcp.CONVERSATION_TOKEN
    real_review = mcp._review_note

    def review(thread_id, note):
        try:
            real_review(thread_id, note)
        finally:
            reviewed.set()
    mcp._run_claude, mcp._gateway_post = fake_run, fake_post
    mcp.CONVERSATION_TOKEN, mcp._review_note = "test-token", review
    try:
        payload, _ = tool("tell_ara", {"note": "Filed the return today."})
        assert payload["status"] == "delivered" and payload["thread_id"] == "t-1"
        assert reviewed.wait(10)
    finally:
        mcp._run_claude, mcp._gateway_post = real_run, real_post
        mcp.CONVERSATION_TOKEN, mcp._review_note = real_token, real_review
    assert posts[0] == ("/internal/conversations",
                        {"message": "Filed the return today.", "title": None}), posts
    assert posts[1] == ("/internal/conversations/t-1/messages",
                        {"message": "Bitte bestätigen.",
                         "attention": mcp.CONFIRM_ATTENTION}), posts
    assert len(posts) == 2
    print("ok: a tell_ara note is delivered at once and its review lands in the same thread")


def test_tell_ara_review_that_finds_nothing_stays_silent():
    import threading
    posts, fake_post = _capture_gateway()
    reviewed = threading.Event()
    real_run, real_post, real_token = mcp._run_claude, mcp._gateway_post, mcp.CONVERSATION_TOKEN
    real_review = mcp._review_note

    def review(thread_id, note):
        try:
            real_review(thread_id, note)
        finally:
            reviewed.set()
    mcp._run_claude, mcp._gateway_post = (lambda prompt: ("done", "none")), fake_post
    mcp.CONVERSATION_TOKEN, mcp._review_note = "test-token", review
    try:
        tool("tell_ara", {"note": "FYI, the build is green."})
        assert reviewed.wait(10)
    finally:
        mcp._run_claude, mcp._gateway_post = real_run, real_post
        mcp.CONVERSATION_TOKEN, mcp._review_note = real_token, real_review
    assert len(posts) == 1, posts
    print("ok: a note with nothing to record gets no follow-up")


def main():
    test_initialize_carries_instructions()
    test_identity_defaults_to_ara_and_is_configurable()
    test_instructions_disambiguate_several_instances()
    test_the_remit_reaches_the_answering_session()
    test_initialize_negotiates_protocol_version()
    test_notifications_get_no_reply()
    test_ping_and_unknown_method()
    test_tools_list_is_read_only()
    test_forbidden_tools_are_stripped_from_the_session()
    test_the_prompt_is_fed_on_stdin_not_as_an_argument()
    test_the_answering_session_inherits_no_secret()
    test_the_session_cannot_park_a_command_in_the_background()
    test_the_answer_is_read_from_the_result_event()
    test_a_session_killed_after_answering_keeps_its_answer()
    test_a_session_killed_mid_work_is_still_an_error()
    test_a_subagents_text_is_not_salvaged_as_the_answer()
    test_ask_ara_returns_the_answer_synchronously()
    test_ask_ara_hands_back_a_job_when_slow()
    test_ask_ara_reports_a_failed_session_as_an_error()
    test_prompt_states_the_read_only_contract()
    test_bad_arguments_are_reported_as_tool_errors()
    test_unknown_tool_is_a_protocol_error()
    test_a_raising_tool_does_not_break_the_protocol()
    test_rate_limit_refuses_and_points_at_the_user()
    test_job_pruning_keeps_pending_work()
    test_the_prompts_ask_for_confirmation_instead_of_recording()
    test_split_confirmation()
    test_ask_ara_opens_a_confirmation_thread_and_hides_the_block()
    test_ask_ara_opens_the_thread_before_answering()
    test_ask_ara_without_facts_opens_nothing()
    test_tell_ara_review_appends_to_the_note_thread()
    test_tell_ara_review_that_finds_nothing_stays_silent()
    print("\nAll Ask-Ara MCP server checks passed.")


if __name__ == "__main__":
    sys.exit(main())
