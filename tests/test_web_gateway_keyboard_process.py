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
    assert status == 200 and body == {"text": "Yes, Thursday works for me."}, (status, body)
    assert len(spawns) == 1
    cmd, kwargs = spawns[0]
    assert cmd[:2] == ["claude", "-p"]
    assert "--no-session-persistence" in cmd
    assert cmd[cmd.index("--allowed-tools") + 1] == ""
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--model") + 1] == wg.KEYBOARD_PROCESS_MODEL
    prompt = cmd[-1]
    assert "answer mara: yes thursday works" in prompt and "Mara" in prompt
    assert kwargs["cwd"] != "/workspace"
    base._assert_allowlisted(kwargs["env"])
    assert _thread_count(wg) == before, "Process left a thread behind"
    print("ok: the draft is rewritten by one tool-less call, no thread")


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


def test_model_chain():
    cases = [
        ({}, "sonnet"),
        ({"RETINUE_CLAUDE_MODEL": "qwen3.5"}, "qwen3.5"),
        ({"RETINUE_CLAUDE_MODEL": "qwen3.5", "RETINUE_FRONTIER_MODEL": "opus"}, "opus"),
        ({"RETINUE_FRONTIER_MODEL": "opus", "KEYBOARD_PROCESS_MODEL": "haiku"}, "haiku"),
        ({"RETINUE_FRONTIER_MODEL": "opus", "KEYBOARD_PROCESS_MODEL": "  "}, "opus"),
    ]
    for i, (env, want) in enumerate(cases):
        os.environ.pop("KEYBOARD_PROCESS_MODEL", None)
        with tempfile.TemporaryDirectory() as td:
            wg = base._load_gateway(Path(td) / str(i), env)
            assert wg.KEYBOARD_PROCESS_MODEL == want, (env, wg.KEYBOARD_PROCESS_MODEL)
    print("ok: explicit model, then frontier tier, then RETINUE_CLAUDE_MODEL, then sonnet")


def main():
    with tempfile.TemporaryDirectory() as td:
        wg = base._load_gateway(Path(td) / "a", {})
        test_process_returns_the_rewritten_draft(wg)
        test_refusals_and_failure(wg)
    test_model_chain()
    print("all web-gateway keyboard-process tests passed")


if __name__ == "__main__":
    main()
