#!/usr/bin/env python3
"""POST /keyboard/process: the Android keyboard's "Process" button
(ara-android#32).

The draft goes to one tool-less, session-less model call and the result comes
back as {"text"}; nothing becomes a thread. Covers: the reply, the spawn's
shape (no tools, no MCP, no persistence, allowlisted environment, away from
/workspace), the model fallback chain, the refusals (empty, too long,
cross-site) and a failed run answered 502 so the keyboard keeps its draft.

    python3 tests/test_web_gateway_keyboard_process.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_web_gateway_claude_spawn as base  # noqa: E402
from test_web_gateway_shell_actions import _http  # noqa: E402


def _serve(wg):
    server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _thread_count(wg) -> int:
    d = Path(wg.CONVERSATIONS_DIR)
    return len(list(d.rglob("*.json"))) if d.exists() else 0


def test_process_returns_the_rewritten_draft(wg):
    spawns = base._capture_spawns(wg, json.dumps({"result": "  Yes, Thursday works for me.  "}))
    wg._dictation_names = lambda: ["Mara"]
    before = _thread_count(wg)
    server, url = _serve(wg)
    try:
        # The gateway daemon's own environment (mailbox passwords and all):
        # none of it may reach the spawned session.
        with base._daemon_environment():
            status, body = _http(url, "POST", "/keyboard/process",
                                 {"text": "answer mara: yes thursday works"})
    finally:
        server.shutdown()
    assert status == 200 and body == {"text": "Yes, Thursday works for me.", "mode": "insert"}, (status, body)
    assert len(spawns) == 1
    cmd, kwargs = spawns[0]
    assert cmd[:2] == ["claude", "-p"]
    assert "--no-session-persistence" in cmd
    assert cmd[cmd.index("--allowed-tools") + 1] == ""
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--model") + 1] == wg._keyboard_process_model()
    prompt = cmd[-1]
    assert "answer mara: yes thursday works" in prompt and "Mara" in prompt
    assert kwargs["cwd"] != "/workspace"
    base._assert_allowlisted(kwargs["env"])
    assert _thread_count(wg) == before, "Process left a thread behind"
    print("ok: the draft is rewritten by one tool-less call, no thread")


def test_field_lets_the_draft_edit_it(wg):
    """With the app's field sent along, the draft may be an instruction about
    it: the model's first line says replace or insert, and that line never
    reaches the keyboard. Without the line, nothing is overwritten."""
    spawns = base._capture_spawns(wg, json.dumps({"result": "[replace]\nThe meeting is on Thursday."}))
    server, url = _serve(wg)
    try:
        status, body = _http(url, "POST", "/keyboard/process",
                             {"text": "delete the last two words",
                              "field": "The meeting is on Thursday. asdf qwer"})
        assert status == 200 and body == {"text": "The meeting is on Thursday.", "mode": "replace"}, body
        cmd = spawns[-1][0]
        assert "The field (all of its text):\nThe meeting is on Thursday. asdf qwer" in cmd[-1]
        assert "[replace]" in cmd[cmd.index("--system-prompt") + 1]

        base._capture_spawns(wg, json.dumps({"result": "[insert]\nSee you then!"}))
        status, body = _http(url, "POST", "/keyboard/process",
                             {"text": "add: see you then", "field": "x", "field_scope": "selection"})
        assert body == {"text": "See you then!", "mode": "insert"}, body

        # The marker on the text's own line, after a blank line: still read.
        assert wg._keyboard_split_mode("\n[Replace] Hi there") == ("Hi there", "replace")
        assert wg._keyboard_split_mode("[insert]") == ("", "insert")

        # No marker line: inserted, never a replacement.
        base._capture_spawns(wg, json.dumps({"result": "Plain text"}))
        status, body = _http(url, "POST", "/keyboard/process", {"text": "hi", "field": "x"})
        assert body == {"text": "Plain text", "mode": "insert"}, body

        # Without a field the field prompt is not used and a marker-like line stays text.
        spawns = base._capture_spawns(wg, json.dumps({"result": "[replace]\nz"}))
        status, body = _http(url, "POST", "/keyboard/process", {"text": "hi", "field": "  "})
        assert body["mode"] == "insert" and body["text"].startswith("[replace]"), body
        assert "[replace]" not in spawns[-1][0][spawns[-1][0].index("--system-prompt") + 1]

        assert _http(url, "POST", "/keyboard/process", {"text": "hi", "field": 3})[0] == 400
        assert _http(url, "POST", "/keyboard/process",
                     {"text": "hi", "field": "x", "field_scope": "line"})[0] == 400
        assert _http(url, "POST", "/keyboard/process",
                     {"text": "hi", "field": "a" * (wg.KEYBOARD_PROCESS_MAX_CHARS + 1)})[0] == 413
    finally:
        server.shutdown()
    print("ok: with the field sent, the draft can edit it and the reply says replace")


def test_an_edit_without_the_field_is_refused(wg):
    """No field came (the keyboard could not read it): a draft that only
    edits the field's text is answered 422, never handed back as the text."""
    spawns = base._capture_spawns(wg, json.dumps({"result": " [no-field] "}))
    server, url = _serve(wg)
    try:
        status, body = _http(url, "POST", "/keyboard/process",
                             {"text": "Delete everything in the text field except the last sentence."})
        assert status == 422 and body == {"error": "field not readable"}, (status, body)
        assert "[no-field]" in spawns[-1][0][spawns[-1][0].index("--system-prompt") + 1]
        # With a field the no-field rule is not in the prompt, and the marker is plain text.
        spawns = base._capture_spawns(wg, json.dumps({"result": "[no-field]"}))
        status, body = _http(url, "POST", "/keyboard/process", {"text": "hi", "field": "x"})
        assert status == 200 and body == {"text": "[no-field]", "mode": "insert"}, (status, body)
        assert "[no-field]" not in spawns[-1][0][spawns[-1][0].index("--system-prompt") + 1]
        # The marker opening the reply counts too, never typed into the app.
        for reply in ("[no-field].", "`[no-field]`", "[no-field]\nThe field was not sent."):
            base._capture_spawns(wg, json.dumps({"result": reply}))
            assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 422, reply
        # Anywhere else it is just text.
        base._capture_spawns(wg, json.dumps({"result": "Note: [no-field] is a marker"}))
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 200
    finally:
        server.shutdown()
    print("ok: an edit of a field that was not sent is a 422")


def test_refusals_and_failure(wg):
    spawns = base._capture_spawns(wg, json.dumps({"result": "x"}))
    server, url = _serve(wg)
    try:
        assert _http(url, "POST", "/keyboard/process", {"text": "   "})[0] == 400
        assert _http(url, "POST", "/keyboard/process", {"text": 7})[0] == 400
        assert _http(url, "POST", "/keyboard/process", {})[0] == 400
        too_long = "a" * (wg.KEYBOARD_PROCESS_MAX_CHARS + 1)
        assert _http(url, "POST", "/keyboard/process", {"text": too_long})[0] == 413
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"},
                     {"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert spawns == [], "a refused request reached the model"

        # A failed run, then an empty result: 502, so the keyboard keeps the draft.
        def failing(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
        wg.subprocess.run = failing
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 502
        base._capture_spawns(wg, json.dumps({"result": "   "}))
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 502
    finally:
        server.shutdown()
    print("ok: empty, too long, cross-site refused; a failed run is a 502")


def test_busy_is_a_429_and_frees_nothing(wg):
    """Process has slots of its own: dashboard turns holding every
    _worker_pool slot do not delay it, and with its own slots taken a request
    is answered 429 after the capped wait instead of queueing."""
    spawns = base._capture_spawns(wg, json.dumps({"result": "ok"}))
    wg.KEYBOARD_PROCESS_WAIT = 0.2
    server, url = _serve(wg)
    held_workers = []
    try:
        # Every dashboard slot taken: Process still runs.
        while wg._worker_pool.acquire(blocking=False):
            held_workers.append(1)
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 200
        for _ in held_workers:
            wg._worker_pool.release()
        held_workers.clear()
        # Its own slots taken: 429 at once, nothing spawned.
        held = 0
        while wg._keyboard_pool.acquire(blocking=False):
            held += 1
        spawns.clear()
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 429
        assert spawns == []
        for _ in range(held):
            wg._keyboard_pool.release()
        # And the slot is given back after a run, failed or not.
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 200
        assert wg._keyboard_pool.acquire(blocking=False)
        wg._keyboard_pool.release()
    finally:
        for _ in held_workers:
            wg._worker_pool.release()
        server.shutdown()
    print("ok: Process does not wait behind dashboard turns; busy is a 429")


def test_model_setting(wg):
    """The default is Sonnet (the offered Sonnet id, else the alias),
    KEYBOARD_PROCESS_MODEL replaces it, and the dashboard's choice wins over
    both; a model off the offered list is refused."""
    offered = [{"id": "claude-opus-5-5", "label": "Opus"},
               {"id": "claude-sonnet-5", "label": "Sonnet"}]
    wg._conversation_models = lambda force=False: offered
    wg._model_offered = lambda mid, refresh=False: mid in {m["id"] for m in offered}
    wg.KEYBOARD_PROCESS_MODEL = ""
    assert wg._keyboard_process_model() == "claude-sonnet-5"
    wg._conversation_models = lambda force=False: [{"id": "ollama/qwen3:8b", "label": "q"}]
    assert wg._keyboard_process_model() == "sonnet"
    wg._conversation_models = lambda force=False: offered
    wg.KEYBOARD_PROCESS_MODEL = "claude-haiku-4-5"
    assert wg._keyboard_process_model() == "claude-haiku-4-5"

    spawns = base._capture_spawns(wg, json.dumps({"result": "ok"}))
    server, url = _serve(wg)
    try:
        status, body = _http(url, "GET", "/keyboard/settings")
        assert status == 200 and body["process_model"] == "" \
            and body["default_model"] == "claude-haiku-4-5" and body["models"] == offered, body
        assert _http(url, "POST", "/keyboard/settings", {"process_model": "gpt-x"})[0] == 400
        assert _http(url, "POST", "/keyboard/settings", {})[0] == 400
        assert _http(url, "POST", "/keyboard/settings", {"process_model": "claude-opus-5-5"},
                     {"Sec-Fetch-Site": "cross-site"})[0] == 403
        status, body = _http(url, "POST", "/keyboard/settings", {"process_model": "claude-opus-5-5"})
        assert status == 200 and body["process_model"] == "claude-opus-5-5", body
        assert json.loads(wg.KEYBOARD_SETTINGS_FILE.read_text())["process_model"] == "claude-opus-5-5"
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 200
        assert spawns[-1][0][spawns[-1][0].index("--model") + 1] == "claude-opus-5-5"
        # Back to the default.
        status, body = _http(url, "POST", "/keyboard/settings", {"process_model": ""})
        assert status == 200 and body["process_model"] == ""
        assert wg._keyboard_process_model() == "claude-haiku-4-5"
    finally:
        server.shutdown()
    print("ok: Process runs on Sonnet by default, the env and the dashboard choose otherwise")


def test_target_and_corrections_reach_the_model(wg):
    """The keyboard says where the text goes (app, field label, kind): it rides
    along as context with its own prompt part. The base prompt tells the model
    that a correction of its last result ("X is the name") is applied, never
    kept, and that a listed name wins over a near miss."""
    spawns = base._capture_spawns(wg, json.dumps({"result": "Cooking with Mara"}))
    server, url = _serve(wg)
    try:
        status, body = _http(url, "POST", "/keyboard/process", {
            "text": "cooking with marra",
            "target": {"app": "Calendar", "package": "com.example.calendar",
                       "field_hint": "  Title\n", "field_kind": "text", "extra": 1}})
        assert status == 200 and body == {"text": "Cooking with Mara", "mode": "insert"}, body
        cmd = spawns[-1][0]
        system = cmd[cmd.index("--system-prompt") + 1]
        assert "Where it goes" in system and "is the name" in system, system
        assert ("Where it goes:\nApp: Calendar (com.example.calendar)\n"
                "Field label: Title\nField kind: text") in cmd[-1], cmd[-1]

        # Without a target, no target prompt; corrections are always covered.
        _http(url, "POST", "/keyboard/process", {"text": "hi"})
        cmd = spawns[-1][0]
        system = cmd[cmd.index("--system-prompt") + 1]
        assert "Where it goes" not in system and "is the name" in system

        # Malformed targets are refused before any model runs.
        spawns.clear()
        assert _http(url, "POST", "/keyboard/process", {"text": "hi", "target": "Calendar"})[0] == 400
        assert _http(url, "POST", "/keyboard/process", {"text": "hi", "target": {"app": 3}})[0] == 400
        assert spawns == []
        # Long values are cut; an empty target is no target.
        assert wg._keyboard_target({"target": {"app": "x" * 500}})["app"] == "x" * wg.KEYBOARD_TARGET_MAX_CHARS
        assert wg._keyboard_target({"target": {"app": "  "}}) is None
    finally:
        server.shutdown()
    print("ok: the target app and field reach the model; corrections are covered")


def test_style_rules_ride_along(wg):
    """Standing writing rules (memories of relevance 1.0 under
    KEYBOARD_STYLE_TAGS) come along with their own prompt part; read once and
    cached; a failing read costs only the rules."""
    calls = []
    rows = [{"content": "Never sign off with  'herzlich'."}, {"content": ""}]

    def fake_run(cmd, **kwargs):
        if any(str(c).endswith("memory.py") for c in cmd):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(rows), stderr="")
        spawns.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"result": "ok"}), stderr="")

    spawns = []
    wg.subprocess.run = fake_run
    wg.KEYBOARD_STYLE_TAGS = ["style", "secretary"]
    wg._keyboard_style_cache = None
    server, url = _serve(wg)
    try:
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 200
        assert _http(url, "POST", "/keyboard/process", {"text": "ho"})[0] == 200
        assert len(calls) == 1, "the rules were not cached"
        recall = calls[0]
        assert recall[recall.index("--min-relevance") + 1] == "1"
        assert recall.count("--tag") == 2 and "secretary" in recall
        # Compacted rules still count (memory-compact has no relevance exemption).
        assert "--include-compacted" in recall, recall
        cmd = spawns[-1][0]
        assert "The user's writing rules:\n- Never sign off with 'herzlich'." in cmd[-1], cmd[-1]
        assert "writing rules" in cmd[cmd.index("--system-prompt") + 1]

        # A failed read: no rules, no rules prompt, Process still answers.
        def broken(cmd, **kwargs):
            if any(str(c).endswith("memory.py") for c in cmd):
                raise OSError("no store")
            spawns.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"result": "ok"}), stderr="")
        wg.subprocess.run = broken
        wg._keyboard_style_cache = None
        assert _http(url, "POST", "/keyboard/process", {"text": "hi"})[0] == 200
        assert "writing rules" not in spawns[-1][0][-1]
    finally:
        wg.KEYBOARD_STYLE_TAGS = []
        wg._keyboard_style_cache = None
        server.shutdown()
    print("ok: standing writing rules ride along, cached, fail-open")


def main():
    with tempfile.TemporaryDirectory() as td:
        # Process's settings file in the sandbox, never /root/.retinue.
        wg = base._load_gateway(Path(td) / "a",
                                {"KEYBOARD_SETTINGS_FILE": str(Path(td) / "keyboard-settings.json"),
                                 # No memory read in the spawn-counting tests.
                                 "KEYBOARD_STYLE_TAGS": ""})
        test_process_returns_the_rewritten_draft(wg)
        test_field_lets_the_draft_edit_it(wg)
        test_an_edit_without_the_field_is_refused(wg)
        test_target_and_corrections_reach_the_model(wg)
        test_style_rules_ride_along(wg)
        test_refusals_and_failure(wg)
        test_busy_is_a_429_and_frees_nothing(wg)
        test_model_setting(wg)
    print("all web-gateway keyboard-process tests passed")


if __name__ == "__main__":
    main()
