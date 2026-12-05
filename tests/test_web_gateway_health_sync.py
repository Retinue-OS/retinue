#!/usr/bin/env python3
"""The phone's health sync with a message, in the gateway: a message that
names one (`shell_health_sync: {id}`) gets a record and its turn the id in
its environment; an invalid id is dropped, never an error; the outcome
endpoint takes a final outcome for a known id only, through the reverse
proxy and from the dashboard's own origin; a turn answering a message
without one gets no id.

Standalone like the rest of the suite:

    python3 tests/test_web_gateway_health_sync.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_web_gateway_claude_spawn as base  # noqa: E402
from test_web_gateway_shell_actions import _http  # noqa: E402


def test_http_message_records_and_outcome(wg):
    started = []
    wg._start_conv_turn = started.append
    server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    store = wg.shell_health_sync
    d = wg.SHELL_HEALTH_SYNC_DIR
    try:
        wg._EDGE_PEER_NETS = wg._parse_edge_peers("127.0.0.1")
        # A new thread whose first message names a sync.
        status, conv = _http(url, "POST", "/conversations",
                             {"message": "How did I sleep?", "shell_health_sync": {"id": "hs-1"}})
        assert status == 201, (status, conv)
        cid = conv["id"]
        first = wg._load_conv(cid)["messages"][0]
        assert first["shell_health_sync"] == "hs-1"
        rec = store.load(d, "hs-1")
        assert rec and rec["thread"] == cid and rec["message"] == first["id"] \
            and rec["state"] == "requested", rec
        # A reply naming another; an invalid one is dropped, the message kept.
        status, _ = _http(url, "POST", f"/conversations/{cid}/messages",
                          {"message": "And my pulse?", "shell_health_sync": {"id": "hs-2"}})
        assert status == 200 and store.load(d, "hs-2")["message"] == \
            wg._load_conv(cid)["messages"][-1]["id"]
        for bad in ({"id": "../../etc"}, {"id": "x" * 65}, "hs-3", {"id": 7}):
            status, _ = _http(url, "POST", f"/conversations/{cid}/messages",
                              {"message": "again", "shell_health_sync": bad})
            assert status == 200, bad
            assert "shell_health_sync" not in wg._load_conv(cid)["messages"][-1], bad
        assert len(list(d.glob("*.json"))) == 2
        assert started == [cid] * 6

        # The outcome: unknown id 404, invalid 400, cross-site 403.
        status, _ = _http(url, "POST", "/shell-health-sync/nobody", {"state": "done", "count": 1})
        assert status == 404
        status, _ = _http(url, "POST", "/shell-health-sync/hs-1", {"state": "started"})
        assert status == 400
        status, _ = _http(url, "POST", "/shell-health-sync/a%20b", {"state": "done"})
        assert status == 400
        status, _ = _http(url, "POST", "/shell-health-sync/hs-1", {"state": "done", "count": 4},
                          {"Sec-Fetch-Site": "cross-site"})
        assert status == 403 and store.load(d, "hs-1")["state"] == "requested"
        status, body = _http(url, "POST", "/shell-health-sync/hs-1", {"state": "done", "count": 4},
                             {"Sec-Fetch-Site": "same-origin"})
        assert status == 200 and body["changed"] is True, body
        rec = store.load(d, "hs-1")
        assert rec["state"] == "done" and rec["count"] == 4
        # The first outcome stands.
        status, body = _http(url, "POST", "/shell-health-sync/hs-1", {"state": "error", "error": "x"})
        assert status == 200 and body["changed"] is False and store.load(d, "hs-1")["state"] == "done"
        status, _ = _http(url, "POST", "/shell-health-sync/hs-2",
                          {"state": "skipped", "reason": "disabled"})
        assert status == 200 and store.load(d, "hs-2")["reason"] == "disabled"
        # An in-container caller is not the page.
        wg._EDGE_PEER_NETS = []
        store.record_request(d, "hs-9", cid, "m")
        status, _ = _http(url, "POST", "/shell-health-sync/hs-9", {"state": "done"})
        assert status == 403 and store.load(d, "hs-9")["state"] == "requested"
    finally:
        wg._EDGE_PEER_NETS = []
        server.shutdown()
    print("ok: a message records its sync, the outcome endpoint updates it")


def test_turn_gets_the_id_of_the_message_it_answers(wg):
    spawns = base._capture_spawns(wg, json.dumps({"result": "Slept well.", "session_id": "s-h"}))
    wg._lint_presentation = lambda text, **kw: text
    conv = wg._new_conv("user", "reto", "t", "user", "How did I sleep?", via_edge=True,
                        shell_health_sync_id="hs-turn")
    cid = conv["id"]
    with base._daemon_environment():
        assert wg._conv_worker(cid, f"conv:{cid}", push=False)
    env = spawns[0][1]["env"]
    assert env["RETINUE_SHELL_HEALTH_SYNC"] == "hs-turn", env.get("RETINUE_SHELL_HEALTH_SYNC")
    assert env["RETINUE_SHELL_HEALTH_SYNC_DIR"] == str(wg.SHELL_HEALTH_SYNC_DIR)
    # The next message carries none: its turn gets none either.
    spawns.clear()
    wg._conv_add_message(cid, "user", "Thanks", via_edge=True)
    with base._daemon_environment():
        assert wg._conv_worker(cid, f"conv:{cid}", push=False)
    env = spawns[0][1]["env"]
    assert "RETINUE_SHELL_HEALTH_SYNC" not in env and "RETINUE_SHELL_HEALTH_SYNC_DIR" not in env
    # A turn answering two messages at once waits on the newest one's sync.
    spawns.clear()
    wg._conv_add_message(cid, "user", "Steps?", via_edge=True, shell_health_sync_id="hs-a")
    wg._conv_add_message(cid, "user", "And pulse?", via_edge=True, shell_health_sync_id="hs-b")
    with base._daemon_environment():
        assert wg._conv_worker(cid, f"conv:{cid}", push=False)
    assert spawns[0][1]["env"]["RETINUE_SHELL_HEALTH_SYNC"] == "hs-b"
    print("ok: the turn is handed the sync of the message it answers, and only that")


def main():
    with tempfile.TemporaryDirectory() as td:
        wg = base._load_gateway(Path(td) / "a", {})
        test_http_message_records_and_outcome(wg)
        test_turn_gets_the_id_of_the_message_it_answers(wg)
    print("all web-gateway health-sync tests passed")


if __name__ == "__main__":
    main()
