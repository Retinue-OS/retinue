#!/usr/bin/env python3
"""Checks a dashboard thread's turn over the Agent Client Protocol.

With RETINUE_THREAD_BACKEND=acp a turn the user started is driven as an ACP
client (scripts/acp_turn.py) instead of `claude -p`: the same session, but the
turn can ask before a tool call and shows its reply while it is written. The
agent here is tests/fixtures/fake_acp_agent.py, which speaks the protocol and
does what the prompt's keywords say.

Covers, for the module: the envelope is `claude -p`'s (reply = the text after
the last tool call, cumulative cost and per-model usage on top of the
baseline); a resume the agent refuses reads as the refusal the gateway
restarts on; a permission request is answered with the once-only options,
never the agent's "always"; an agent that dies or cannot start is a failed
turn, not a hang. For the gateway: only a user's own thread turn takes the
backend, and only when it is switched on and the agent is installed; the
session the turn used is recorded and resumed; a question shows on the thread,
is answered through the edge-only endpoint, is a no after the wait, ends the
turn when the user writes instead, is never shown for junior (who escalates),
and "allow in this thread" is stored on the thread and never offered for a
shell command.

    python3 tests/test_web_gateway_acp_turn.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
FAKE_AGENT = [sys.executable, str(REPO_ROOT / "tests" / "fixtures" / "fake_acp_agent.py")]

sys.path.insert(0, str(SCRIPTS_DIR))
import acp_turn  # noqa: E402


def _load_gateway(tmp: Path, env: dict[str, str] | None = None):
    for var in ("RETINUE_CONVERSATION_MODELS", "RETINUE_LITELLM_URL", "ANTHROPIC_BASE_URL",
                "ANTHROPIC_CUSTOM_HEADERS", "RETINUE_CLAUDE_MODEL", "RETINUE_ROUTER_MODEL",
                "RETINUE_FRONTIER_MODEL", "RETINUE_DASHBOARD_MODEL", "RETINUE_THREAD_BACKEND",
                "RETINUE_ACP_AGENT_COMMAND", "RETINUE_ACP_PERMISSION_WAIT_SECONDS",
                "EDGE_PROXY_PEERS"):
        os.environ.pop(var, None)
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state" / "state.json")
    (tmp / "chambers").mkdir(parents=True, exist_ok=True)
    os.environ.update(env or {})
    if "markdown_it" not in sys.modules:
        try:
            import markdown_it  # noqa: F401
        except ImportError:
            stub = types.ModuleType("markdown_it")
            stub.MarkdownIt = object
            sys.modules["markdown_it"] = stub
    spec = importlib.util.spec_from_file_location(
        f"web_gateway_acp_under_test_{tmp.name}", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # No sign-in to refresh in a test, and no /workspace outside the image.
    mod.claude_auth.ensure_fresh_credentials = lambda **kwargs: None
    mod.SESSION_CWD = str(tmp)
    return mod


def _turn(tmp: Path, prompt: str, **kwargs):
    env = {"PATH": os.environ.get("PATH", ""), **kwargs.pop("env", {})}
    result = acp_turn.run_turn(command=FAKE_AGENT, cwd=str(tmp), env=env, prompt=prompt, **kwargs)
    data = json.loads(result.stdout) if result.stdout else {}
    return result, data


# ── scripts/acp_turn.py ──────────────────────────────────────────────────────

def check_envelope_is_claude_p_shaped(tmp: Path):
    statuses, texts = [], []
    result, data = _turn(tmp, "hello", on_status=statuses.append, on_text=texts.append)
    assert result.returncode == 0, result.stderr
    # "Let me look." preceded a tool call: narration, not the reply.
    assert data["result"] == "Done.", data
    assert data["session_id"] == "new-session"
    assert data["total_cost_usd"] == 0.5
    # The turn's cost goes to the model that wrote the most.
    assert data["modelUsage"]["big"] == {"outputTokens": 40, "canonicalModel": "big",
                                         "costUSD": 0.5}, data["modelUsage"]
    assert data["modelUsage"]["small"]["outputTokens"] == 3
    assert "costUSD" not in data["modelUsage"]["small"]
    assert statuses == ["Terminal", "ls /tmp"], statuses
    assert texts[0] == "Let me look. " and "" in texts and texts[-1] == "Done.", texts
    print("PASS the envelope carries the last message, the cost and the per-model usage")


def check_resumed_turn_is_cumulative(tmp: Path):
    """The agent reports the session's cost so far; the per-model entries
    continue from the baseline the gateway stored, so its subtraction yields
    this turn's share."""
    baseline = {"total_cost_usd": 0.25, "models": {"big": {"costUSD": 0.25, "outputTokens": 10}}}
    result, data = _turn(tmp, "again", resume_id="s1", baseline=baseline,
                         env={"FAKE_ACP_SESSIONS": "s1"})
    assert result.returncode == 0, result.stderr
    assert data["session_id"] == "s1"
    assert data["total_cost_usd"] == 0.5
    assert data["modelUsage"]["big"]["outputTokens"] == 50
    assert abs(data["modelUsage"]["big"]["costUSD"] - 0.5) < 1e-9, data["modelUsage"]
    print("PASS a resumed turn reports cumulative usage on top of the baseline")


def check_refused_resume_reads_as_the_gateways_refusal(tmp: Path):
    result, _ = _turn(tmp, "again", resume_id="gone")
    assert result.returncode == 1
    assert "no conversation found with session id" in result.stderr.lower(), result.stderr
    print("PASS a session the agent no longer has is the refusal the gateway restarts on")


def check_permission_answers(tmp: Path):
    asked = []

    def allow(question):
        asked.append(question)
        return acp_turn.ALLOW

    _, data = _turn(tmp, "ASK please", ask_permission=allow)
    # Never the agent's own "always": where that rule would be stored is the
    # agent's choice (possibly settings every other session reads).
    assert data["result"] == "Done (allow-once).", data
    assert asked[0]["tool"] == "Bash" and asked[0]["detail"] == "rm -rf /tmp/x", asked
    assert asked[0]["reason"] == "what it is for"
    _, data = _turn(tmp, "ASK please", ask_permission=lambda q: acp_turn.DENY)
    assert data["result"] == "Done (reject).", data
    _, data = _turn(tmp, "ASK please")          # nobody to ask
    assert data["result"] == "Done (reject).", data

    def broken(question):
        raise RuntimeError("boom")

    _, data = _turn(tmp, "ASK please", ask_permission=broken)
    assert data["result"] == "Done (reject).", data
    print("PASS a permission request is answered once-only; no answer is a no")


def check_cancel_ends_the_turn(tmp: Path):
    """CANCEL withdraws the question and cancels the prompt: the agent stops
    rather than carrying on without the tool, and the turn ends as a finished
    one whose session goes on."""
    log = tmp / "cancel.log"
    result, data = _turn(tmp, "ASK please", ask_permission=lambda q: acp_turn.CANCEL,
                         env={"FAKE_ACP_LOG": str(log)})
    assert result.returncode == 0, result.stderr
    assert data["cancelled"] is True and data["stop_reason"] == "cancelled", data
    assert data["session_id"] == "new-session" and data["result"] == "", data
    cancels = [json.loads(line) for line in log.read_text().splitlines()
               if json.loads(line)["method"] == "session/cancel"]
    assert [c["params"]["sessionId"] for c in cancels] == ["new-session"], cancels
    print("PASS a cancelled question ends the turn, which keeps its session")


def check_mode_and_model_and_options_reach_the_agent(tmp: Path):
    log = tmp / "agent.log"
    _turn(tmp, "hello", model="some-model", mode="dontKnowThisMode",
          options={"additionalDirectories": ["/x"]}, env={"FAKE_ACP_LOG": str(log)})
    lines = [json.loads(line) for line in log.read_text().splitlines()]
    by_method = {entry["method"]: entry for entry in lines}
    assert by_method["session/new"]["model"] == "some-model"
    assert by_method["session/new"]["params"]["_meta"] == {
        "claudeCode": {"options": {"additionalDirectories": ["/x"]}}}
    # A mode the agent does not offer falls back to "default" (asks more).
    assert by_method["session/set_mode"]["params"]["modeId"] == "default"
    print("PASS model, session options and the permission mode reach the agent")


def check_dead_agent_is_a_failed_turn(tmp: Path):
    result, _ = _turn(tmp, "CRASH now")
    assert result.returncode == 1 and "agent exited" in result.stderr, result.stderr
    result = acp_turn.run_turn(command=["/nonexistent/acp-agent"], cwd=str(tmp), env={},
                               prompt="x")
    assert result.returncode == 127 and "could not start" in result.stderr
    print("PASS an agent that dies or cannot start fails the turn")


# ── the gateway ──────────────────────────────────────────────────────────────

class _Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _acp_gateway(tmp: Path, **env):
    gw = _load_gateway(tmp, {"RETINUE_THREAD_BACKEND": "acp",
                             "RETINUE_ACP_AGENT_COMMAND": " ".join(FAKE_AGENT), **env})
    printed = []
    gw._run_claude = lambda cmd, **kwargs: (printed.append(cmd), _Result(
        stdout=json.dumps({"session_id": "print-session", "result": "printed"})))[1]
    return gw, printed


def check_only_the_users_thread_turn_takes_acp(tmp: Path):
    gw, printed = _acp_gateway(tmp / "route")
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    cid = conv["id"]
    key = gw.CONV_SESSION_KEY_PREFIX + cid

    out = gw.send_message("hello", session_key=key, thread_id=cid, user_turn="proof")
    assert out.get("response") == "Done." and not printed, (out, printed)
    assert out["cost_usd"] == 0.5 and out["session_id"] == "new-session", out
    assert gw._get_session_entry(key)["session_id"] == "new-session"

    # A turn nobody attends: an arrival, a message from inside the container.
    out = gw.send_message("hello", session_key="conv:other", thread_id=cid)
    assert out.get("response") == "printed" and len(printed) == 1, out
    # No thread at all (POST /message).
    out = gw.send_message("hello", session_key="signal:+41000000000", user_turn="proof")
    assert out.get("response") == "printed" and len(printed) == 2, out
    print("PASS only a turn the user started in a thread runs over ACP")


def check_switch_off_and_missing_agent_fall_back(tmp: Path):
    gw = _load_gateway(tmp / "off")
    assert gw.THREAD_BACKEND == "print" and gw._acp_backend_ready() is False
    gw = _load_gateway(tmp / "missing", {"RETINUE_THREAD_BACKEND": "acp",
                                         "RETINUE_ACP_AGENT_COMMAND": "no-such-acp-agent-binary"})
    calls = []
    gw._run_claude = lambda cmd, **kwargs: (calls.append(cmd), _Result(
        stdout=json.dumps({"session_id": "p", "result": "printed"})))[1]
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    out = gw.send_message("hello", session_key="conv:" + conv["id"], thread_id=conv["id"],
                          user_turn="proof")
    assert out.get("response") == "printed" and len(calls) == 1, out
    print("PASS off by default; a missing agent command falls back to claude -p")


def check_session_is_resumed_and_refusal_restarts(tmp: Path):
    log = tmp / "resume.log"
    gw, printed = _acp_gateway(tmp / "resume")
    os.environ["FAKE_ACP_LOG"], os.environ["FAKE_ACP_SESSIONS"] = str(log), "known"
    gw.session_env.build = lambda **kwargs: {
        "PATH": os.environ["PATH"], "FAKE_ACP_LOG": str(log), "FAKE_ACP_SESSIONS": "known",
        "RETINUE_THREAD_ID": kwargs.get("thread_id") or ""}
    try:
        conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
        cid = conv["id"]
        key = gw.CONV_SESSION_KEY_PREFIX + cid
        gw._update_session_entry(key, {"session_id": "known", "last_activity": gw._now_ts()})
        out = gw.send_message("new part", session_key=key, thread_id=cid, user_turn="p",
                              restart_message="whole thread")
        assert out["session_action"] == "resumed" and out["session_id"] == "known", out
        entries = [json.loads(line) for line in log.read_text().splitlines()]
        assert [e["method"] for e in entries][:2] == ["initialize", "session/resume"], entries
        assert entries[1]["thread"] == cid, "the session sees the thread's environment"
        opts = entries[1]["params"]["_meta"]["claudeCode"]["options"]
        assert str(gw.CONVERSATION_ATTACHMENTS_DIR) in opts["additionalDirectories"], opts

        # A session the agent no longer has: a fresh one, with the whole thread.
        log.write_text("")
        gw._update_session_entry(key, {"session_id": "gone", "last_activity": gw._now_ts()})
        out = gw.send_message("new part", session_key=key, thread_id=cid, user_turn="p",
                              restart_message="whole thread")
        assert out["session_action"] == "restarted" and out["session_id"] == "new-session", out
        prompts = [json.loads(line)["params"]["prompt"][0]["text"]
                   for line in log.read_text().splitlines()
                   if json.loads(line)["method"] == "session/prompt"]
        assert prompts == ["whole thread"], prompts
        assert not printed
    finally:
        os.environ.pop("FAKE_ACP_LOG", None)
        os.environ.pop("FAKE_ACP_SESSIONS", None)
    print("PASS the thread's session is resumed over ACP; a refused resume restarts")


def _wait_for(predicate, what: str, seconds: float = 10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def _run_in_background(gw, cid: str, prompt: str):
    out = {}
    conv_key = gw.CONV_SESSION_KEY_PREFIX + cid
    gw._conv_set_flags(cid, pending=True)

    def run():
        out.update(gw.send_message(prompt, session_key=conv_key, thread_id=cid, user_turn="p"))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return out, thread


def check_question_shows_and_is_answered(tmp: Path):
    gw, _ = _acp_gateway(tmp / "ask")
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    cid = conv["id"]

    out, thread = _run_in_background(gw, cid, "ASK first")
    view = _wait_for(lambda: gw._conv_with_live(gw._load_conv(cid)).get("permission") and
                     gw._conv_with_live(gw._load_conv(cid)), "the question")
    question = view["permission"]
    assert question["tool"] == "Bash" and question["detail"] == "rm -rf /tmp/x", question
    assert question["thread_rule"] is False, "a shell command gets no thread-wide rule"
    assert view["pending_status"] == "Ara is waiting for your permission"
    assert "permission" not in gw._load_conv(cid), "the question is never stored"
    # The worker slot is free while the question waits.
    assert gw._worker_pool.acquire(blocking=False)
    assert gw._worker_pool.acquire(blocking=False)
    gw._worker_pool.release()
    gw._worker_pool.release()
    assert gw._conv_answer_permission(cid, "f" * 32, "allow") is False, "wrong id"
    # "allow_thread" where no thread rule is offered is a plain allow.
    assert gw._conv_answer_permission(cid, question["id"], "allow_thread") is True
    assert gw._conv_answer_permission(cid, question["id"], "deny") is False, "answered once"
    thread.join(10)
    assert out.get("response") == "Done (allow-once).", out
    assert not gw._load_conv(cid).get("allowed_tools")
    assert "permission" not in gw._conv_with_live(gw._load_conv(cid))
    print("PASS a question shows on the thread, frees the worker slot and takes one answer")


def check_allow_in_thread_is_remembered(tmp: Path):
    gw, _ = _acp_gateway(tmp / "rule")
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    cid = conv["id"]
    out, thread = _run_in_background(gw, cid, "ASKWEB first")
    question = _wait_for(lambda: gw._conv_with_live(gw._load_conv(cid)).get("permission"),
                         "the question")
    assert question["thread_rule"] is True and question["tool"] == "WebSearch"
    assert gw._conv_answer_permission(cid, question["id"], "allow_thread") is True
    thread.join(10)
    assert out.get("response") == "Done (allow-once).", out
    assert gw._load_conv(cid)["allowed_tools"] == ["WebSearch"]
    # The next turn in this thread is not asked again …
    out = gw.send_message("ASKWEB again", session_key="conv:" + cid, thread_id=cid, user_turn="p")
    assert out.get("response") == "Done (allow-once).", out
    # … another thread is.
    other = gw._new_conv("user", "owner", "t2", "user", "hello", via_edge=True)["id"]
    out2, thread2 = _run_in_background(gw, other, "ASKWEB there")
    question = _wait_for(lambda: gw._conv_with_live(gw._load_conv(other)).get("permission"),
                         "the other thread's question")
    gw._conv_answer_permission(other, question["id"], "deny")
    thread2.join(10)
    assert out2.get("response") == "Done (reject).", out2
    print("PASS 'allow in this thread' is stored on the thread and holds only there")


def check_no_answer_and_words_instead_are_a_no(tmp: Path):
    gw, _ = _acp_gateway(tmp / "timeout", RETINUE_ACP_PERMISSION_WAIT_SECONDS="0.2")
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    cid = conv["id"]
    out = gw.send_message("ASK please", session_key="conv:" + cid, thread_id=cid, user_turn="p")
    assert out.get("response") == "Done (reject).", out

    gw, _ = _acp_gateway(tmp / "words")
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    cid = conv["id"]
    out, thread = _run_in_background(gw, cid, "ASK please")
    _wait_for(lambda: gw._conv_with_live(gw._load_conv(cid)).get("permission"), "the question")
    gw._conv_drop_permission(cid)       # what a message from the dashboard does
    thread.join(10)
    # Not a no the turn carries on from: the turn ends, says why, and its
    # session is kept for the turn the user's message starts.
    assert out.get("response") == gw.ACP_CANCELLED_NOTE, out
    assert "error" not in out, out
    assert gw._get_session_entry("conv:" + cid)["session_id"] == "new-session"
    print("PASS an unanswered question is a no; a message written instead ends the turn")


def check_junior_escalates_instead_of_asking(tmp: Path):
    """A junior turn never shows a question: the yes would be discarded with
    her reply. The gateway escalates for her and cancels the turn."""
    gw, _ = _acp_gateway(tmp / "junior")
    conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
    cid = conv["id"]
    flag = tmp / "junior" / "escalate.flag"
    pushed = []
    gw._push_conv_notification = lambda *a, **k: pushed.append(a)
    got = gw._acp_ask_permission(cid, {"tool": "WebSearch"}, escalate_file=str(flag))
    assert got == acp_turn.CANCEL and flag.exists(), got
    assert not pushed and "permission" not in gw._conv_with_live(gw._load_conv(cid))
    # A tool this thread already allows needs no escalation.
    gw._conv_set_flags(cid, allowed_tools=["WebSearch"])
    flag.unlink()
    assert gw._acp_ask_permission(cid, {"tool": "WebSearch"},
                                  escalate_file=str(flag)) == acp_turn.ALLOW
    assert not flag.exists()
    # A cancelled junior turn is passed on untouched (its reply is discarded).
    res = acp_turn.Result(0, json.dumps({"result": "", "cancelled": True}))
    assert gw._acp_cancelled_reply(res, str(flag)) is res
    print("PASS junior escalates instead of asking the user")


def _http(base_url: str, path: str, body):
    req = urllib.request.Request(base_url + path, method="POST", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def check_only_the_edge_may_answer(tmp: Path):
    """Over a real socket: the turn that asks runs in this container, and
    nothing in here may answer for the user."""
    gw, _ = _acp_gateway(tmp / "edge")
    gw._start_conv_turn = lambda cid: None
    server = ThreadingHTTPServer(("127.0.0.1", 0), gw.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        conv = gw._new_conv("user", "owner", "t", "user", "hello", via_edge=True)
        cid = conv["id"]
        out, thread = _run_in_background(gw, cid, "ASK please")
        question = _wait_for(lambda: gw._conv_with_live(gw._load_conv(cid)).get("permission"),
                             "the question")
        answer = {"id": question["id"], "decision": "allow"}
        status, body = _http(url, f"/conversations/{cid}/permission", answer)
        assert status == 403, (status, body)
        # A message posted from inside the container does not answer it either.
        status, _ = _http(url, f"/conversations/{cid}/messages", {"message": "yes do it"})
        assert status == 200 and not thread.join(0.3) and thread.is_alive()

        gw._EDGE_PEER_NETS = gw._parse_edge_peers("127.0.0.1")
        status, body = _http(url, f"/conversations/{cid}/permission",
                             {"id": question["id"], "decision": "always"})
        assert status == 400, (status, body)
        status, body = _http(url, f"/conversations/{cid}/permission", answer)
        assert status == 200, (status, body)
        thread.join(10)
        assert out.get("response") == "Done (allow-once).", out
        status, body = _http(url, f"/conversations/{cid}/permission", answer)
        assert status == 409, (status, body)
    finally:
        server.shutdown()
    print("PASS the answer is taken only through the reverse proxy")


def main() -> int:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        check_envelope_is_claude_p_shaped(tmp)
        check_resumed_turn_is_cumulative(tmp)
        check_refused_resume_reads_as_the_gateways_refusal(tmp)
        check_permission_answers(tmp)
        check_cancel_ends_the_turn(tmp)
        check_mode_and_model_and_options_reach_the_agent(tmp)
        check_dead_agent_is_a_failed_turn(tmp)
        check_only_the_users_thread_turn_takes_acp(tmp)
        check_switch_off_and_missing_agent_fall_back(tmp)
        check_session_is_resumed_and_refusal_restarts(tmp)
        check_question_shows_and_is_answered(tmp)
        check_allow_in_thread_is_remembered(tmp)
        check_no_answer_and_words_instead_are_a_no(tmp)
        check_junior_escalates_instead_of_asking(tmp)
        check_only_the_edge_may_answer(tmp)
    print("\nAll ACP turn checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
