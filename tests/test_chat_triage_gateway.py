#!/usr/bin/env python3
"""Chat triage as the web gateway serves it (docs/chat-triage.md): GET and
POST /chats/triage over the real handler, the ledger and SPARQL mock of
tests/test_chat_mail.py, a fake `claude` for the sorting pass and a stub
`send_message` for the follow-up turns. Pins:

- a press sweeps exactly the Desk — read chats too, never a starred one —
  in one tool-less call of the triage model (no tools, no MCP server, no
  session, away from /workspace), with every chat's text inside its own
  <chat> element; GET /chats/triage says when sweeps run (`sweep`);
- what the answer said lands per chat with the chat's `inbound_seq`;
- an action chat gets a follow-up turn in its companion thread, on the
  follow-up model, which pushes nothing, and its reply lands on the entry;
- a second press sorts nothing that is still fresh; `again` sorts all;
- a cross-site press is refused, and so is any press with triage off;
- the sweep (docs/chat-triage.md, "When it runs"): the sorting model is the
  frontier tier, never the router tier; a scheduled slot with nothing new
  makes no model call, one with something new sorts it; an urgent arrival
  turn (a VIP's) that completes starts a sweep, which resets the clock; an
  instructed sender whose instruction is timed `sweep` buys no turn on
  arrival — the arrival waits, durably, and the next sweep runs its turn by
  the instruction, with its verdict and triage word, and starts no further
  sweep.

Standalone (stdlib + the gateway module's own deps):

    python3 tests/test_chat_triage_gateway.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))

import test_chat_mail as mail  # noqa: E402  (the web gateway's loader, the SPARQL mock)

CALLS: list = []
TURNS: list = []


def fake_claude(cmd, **kwargs):
    """The sorting pass: every chat whose name sorts first is action, the
    rest archive — enough to tell the buckets apart."""
    CALLS.append({"cmd": cmd, **kwargs})
    prompt = cmd[-1]
    found = re.findall(r'<chat n="(\d+)"', prompt)
    chats = [{"n": int(n), "bucket": "action" if i == 0 else "archive",
              "note": f"note {n}", "reply": i == 0} for i, n in enumerate(found)]
    return subprocess.CompletedProcess(cmd, 0, json.dumps(
        {"type": "result", "subtype": "success", "is_error": False,
         "result": json.dumps({"chats": chats})}), "")


def wait_for(fn, what, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def main() -> int:
    sparql = mail._serve(mail._MockSparql)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        mail.STATE["ledger"] = tmp / "ledger"
        mail._build_ledger(mail.STATE["ledger"])
        # Both tiers named, no CHAT_TRIAGE_MODEL: the sorting is the
        # frontier's (issue #505: no fast model sorts).
        os.environ.pop("CHAT_TRIAGE_MODEL", None)
        os.environ["RETINUE_ROUTER_MODEL"] = "router-model"
        os.environ["RETINUE_FRONTIER_MODEL"] = "frontier-tier"
        try:
            wg = mail._load_gateway(tmp, sparql.server_address[1])
        finally:
            os.environ.pop("RETINUE_ROUTER_MODEL", None)
            os.environ.pop("RETINUE_FRONTIER_MODEL", None)
        assert wg.CHAT_TRIAGE_MODEL == "frontier-tier", wg.CHAT_TRIAGE_MODEL
        wg.push_notify.enabled = lambda: False
        wg._run_claude = fake_claude
        wg.send_message = lambda *a, **k: TURNS.append((a, k)) or {
            "response": "Pay the invoice by Friday; I staged a short reply.",
            "model_name": "stub", "cost_usd": 0.0}
        # Another turn's reply lands in the companion right after the
        # follow-up's own: the triage entry must keep the follow-up's.
        real_add = wg._conv_add_message

        def add_then_another(cid, role, text, **kw):
            conv = real_add(cid, role, text, **kw)
            if role == "assistant" and text.startswith("Pay the invoice"):
                real_add(cid, "assistant", "Some other turn's reply.", unread=True)
            return conv

        wg._conv_add_message = add_then_another
        wg.CHAT_TRIAGE_MODEL = "fast-model"
        wg.CHAT_TRIAGE_FOLLOWUP_MODEL = "frontier-model"
        # Follow-ups are off by default; this test opts in to exercise them.
        assert wg.CHAT_TRIAGE_FOLLOWUPS == 0 and wg._TRIAGE.followup_max == 0
        wg._TRIAGE.followup_max = 20
        # Only the user's own newest message (author user/device, not a
        # failed send) makes a sorting stale; Ara's ("agent") does not.
        ts = "2026-11-21T10:00:00Z"
        out = lambda **kw: {"last": {"ts": ts, "direction": "out", **kw}}
        assert wg._triage_replied(out(author="user")) == ts
        assert wg._triage_replied(out(author="device")) == ts
        assert wg._triage_replied(out(author="agent")) is None
        assert wg._triage_replied(out(author="user", failed=True)) is None
        assert wg._triage_replied({"last": {"ts": ts, "direction": "in"}}) is None
        assert wg._triage_replied({"last": None}) is None
        wg.contacts_mod.commit = lambda *a, **k: None
        server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            chats = list(mail._chats(base).values())
            unread = [c for c in chats if c["list_group"] == "unread"]
            assert len(unread) >= 3, "the fixture ledger has unread chats"
            # A read chat is on the Desk and swept as well (issue #505: the
            # scope is the Desk, no longer the Unread tab) ...
            read_id = unread[-1]["id"]
            status, _ = mail._http(base, "POST", "/chats/" + mail._quote(read_id) + "/read",
                                   {"seen": unread[-1]["inbound_seq"]})
            assert status == 200, status
            # ... a starred one never: it stands outside the sorting.
            starred_id = unread[0]["id"]
            status, _ = mail._http(base, "POST", "/chats/" + mail._quote(starred_id) + "/flags",
                                   {"starred": True})
            assert status == 200, status
            chats = list(mail._chats(base).values())
            assert {c["id"]: c for c in chats}[read_id]["list_group"] == "read"
            # (still named `unread`: the chats a sweep sorts — the Desk.)
            unread = {c["id"]: c for c in chats
                      if c["list_group"] in ("unread", "read") and not c["starred"]}
            assert read_id in unread and starred_id not in unread

            status, doc = mail._http(base, "GET", "/chats/triage")
            assert status == 200 and doc["enabled"] and doc["run"] is None and doc["entries"] == {}, doc
            # When sweeps run: the default schedule, none run yet.
            sw = doc["sweep"]
            assert sw["running"] is False and sw["last_at"] is None, sw
            assert sw["schedule"] == wg.chat_sweep.DEFAULT_SCHEDULE and sw["next_at"], sw
            assert sw["waiting"] == [], sw

            status, doc = mail._http(base, "POST", "/chats/triage", {},
                                     {"Sec-Fetch-Site": "cross-site"})
            assert status == 403, (status, doc)
            assert not CALLS, "a refused press spends nothing"

            status, doc = mail._http(base, "POST", "/chats/triage", {})
            assert status == 202 and doc["started"] and doc["total"] == len(unread), doc
            wg._TRIAGE.join(15)
            doc = mail._http(base, "GET", "/chats/triage")[1]
            assert doc["run"]["state"] == "done", doc["run"]
            assert doc["sweep"]["last_at"], "a press is a sweep, and resets its clock"
            entries = doc["entries"]
            assert set(entries) == set(unread), (set(entries), set(unread))
            for cid, e in entries.items():
                assert e["seq"] == unread[cid]["inbound_seq"], e
                assert e["bucket"] in ("action", "archive"), e

            # The sorting pass: tool-less, no session, the triage model.
            assert len(CALLS) == 1, "every unread chat in one batch"
            call = CALLS[0]
            cmd = call["cmd"]
            assert cmd[cmd.index("--model") + 1] == "fast-model"
            assert cmd[cmd.index("--allowed-tools") + 1] == ""
            assert "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd
            assert not str(call["cwd"]).startswith("/workspace")
            assert cmd[-1].count("<chat n=") == len(unread)

            # The action chat's follow-up: one companion turn on the follow-up
            # model, its reply on the entry.
            action = [cid for cid, e in entries.items() if e["bucket"] == "action"]
            assert len(action) == 1, entries
            done = wait_for(lambda: (mail._http(base, "GET", "/chats/triage")[1]["entries"]
                                     [action[0]].get("followup", {}).get("state") == "done"),
                            "the follow-up")
            assert done
            fu = mail._http(base, "GET", "/chats/triage")[1]["entries"][action[0]]["followup"]
            assert fu["text"].startswith("Pay the invoice"), fu
            assert len(TURNS) == 1, TURNS
            _args, kwargs = TURNS[0]
            assert kwargs.get("model") == "frontier-model", kwargs
            companion = wg._CHAT_STATE.get(action[0]).get("companion")
            assert companion, "the follow-up runs in the chat's companion"
            conv = wg._load_conv(companion)
            assert conv["messages"][-1]["role"] == "assistant"
            assert "archive" not in [e["bucket"] for e in [entries[action[0]]]]

            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"],
                     "the follow-ups to be over")
            # A second press: everything is fresh, nothing is sorted again.
            status, doc = mail._http(base, "POST", "/chats/triage", {})
            assert status == 202 and doc["total"] == 0 and doc["skipped"] == len(unread), doc
            assert len(CALLS) == 1
            # `again` sorts them all.
            status, doc = mail._http(base, "POST", "/chats/triage", {"again": True})
            assert status == 202 and doc["total"] == len(unread), doc
            wg._TRIAGE.join(15)
            assert len(CALLS) == 2

            # Feedback: saved, quoted into the next run, and that run sorts
            # every unread chat again.
            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"],
                     "the run to be over")
            status, doc = mail._http(base, "POST", "/chats/triage", {"feedback": ""})
            assert status == 400, (status, doc)
            calls_null = len(CALLS)
            for bad in (None, 3, ["x"]):
                status, doc = mail._http(base, "POST", "/chats/triage", {"feedback": bad})
                assert status == 400, (bad, status, doc)
            assert len(CALLS) == calls_null and not wg._TRIAGE.busy, "a bad feedback starts no run"
            status, doc = mail._http(base, "POST", "/chats/triage",
                                     {"feedback": "x"}, {"Sec-Fetch-Site": "cross-site"})
            assert status == 403
            # The store down: the press fails, and the note is not saved
            # either — or the page, keeping the words, would save it twice.
            real_payload = wg._chats_payload

            def down():
                raise RuntimeError("life store down")

            wg._chats_payload = down
            status, doc = mail._http(base, "POST", "/chats/triage", {"feedback": "kept out"})
            wg._chats_payload = real_payload
            assert status == 502, (status, doc)
            assert mail._http(base, "GET", "/chats/triage")[1]["notes"] == []
            calls_before = len(CALLS)
            status, doc = mail._http(base, "POST", "/chats/triage",
                                     {"feedback": "Mails from Zoe are never to be deleted."})
            assert status == 202 and doc["started"] and doc["total"] == len(unread), doc
            assert [n["text"] for n in doc["notes"]] == ["Mails from Zoe are never to be deleted."]
            wg._TRIAGE.join(15)
            assert len(CALLS) == calls_before + 1
            assert "- Mails from Zoe are never to be deleted." in CALLS[-1]["cmd"][-1]
            note_id = doc["notes"][0]["id"]
            status, _ = mail._http(base, "POST", "/chats/triage/notes", {"remove": "nope"})
            assert status == 404
            status, doc = mail._http(base, "POST", "/chats/triage/notes", {"remove": note_id})
            assert status == 200 and doc["notes"] == [], doc
            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"],
                     "the follow-ups to be over")

            # An arrival turn's triage word (docs/chat-triage.md, "Arrival
            # turns"): any arrival turn may give it, the importance verdict
            # stays an instructed turn's; the word is written when the turn
            # completes, for the message count it judged, and no press sorts
            # that chat again until a newer message arrives.
            target = next(iter(unread))
            seq = unread[target]["inbound_seq"]
            vurl = "/internal/chats/" + mail._quote(target) + "/verdict"
            agent = {"X-Conversation-Backend-Token": "agent-token"}
            status, _ = mail._http(base, "POST", vurl, {"triage": "archive"}, agent)
            assert status == 409, "no turn running"
            record = {"chat": target, "jobs": {"j"}, "names": {target}, "token": "j",
                      "mids": ["m-worked"], "seqs": [seq], "instructed": False, "verdict": None,
                      "flags": set(), "asked": False, "epoch": None}
            wg._RUNNING_TURNS[target] = [record]
            try:
                status, body = mail._http(base, "POST", vurl, {"triage": "nope"}, agent)
                assert status == 400, body
                status, body = mail._http(base, "POST", vurl, {"importance": 3}, agent)
                assert status == 409, "a VIP's turn gives no importance verdict"
                status, body = mail._http(base, "POST", vurl, {}, agent)
                assert status == 400, body
                for bad in (False, 0, [], None):
                    status, body = mail._http(base, "POST", vurl,
                                              {"triage": "archive", "triage_note": bad}, agent)
                    assert status == 400 and "triage_note" in body["error"], (bad, body)
                status, body = mail._http(base, "POST", vurl,
                                          {"triage": "archive", "triage_note": " A  receipt. "}, agent)
                assert status == 200 and body["triage"] == {"bucket": "archive", "note": "A receipt."}, body
                record["instructed"] = True
                status, body = mail._http(base, "POST", vurl, {"triage": "action"}, agent)
                assert status == 400 and "importance" in body["error"], body
            finally:
                wg._RUNNING_TURNS.pop(target, None)
            record["instructed"] = False
            # Merged away while the turn ran, and its message placed by no id:
            # no word — the next press judges the chat rather than trusting a
            # count that may now name another message.
            moved = dict(record, names={"email:~gone"})
            wg._triage_from_arrival(target, moved, "x")
            assert target not in mail._http(base, "GET", "/chats/triage")[1]["entries"] or \
                mail._http(base, "GET", "/chats/triage")[1]["entries"][target].get("source") != "arrival"
            # Part of a batch too big to quote whole: no word.
            wg._triage_from_arrival(target, record, "x", partial=True)
            got = mail._http(base, "GET", "/chats/triage")[1]["entries"].get(target) or {}
            assert got.get("source") != "arrival", got
            wg._triage_from_arrival(target, record, "Ara's  note.")
            e = mail._http(base, "GET", "/chats/triage")[1]["entries"][target]
            assert e["source"] == "arrival" and e["seq"] == seq and e["bucket"] == "archive", e
            assert e["followup"]["text"] == "Ara's note.", e
            # An older turn's word (an earlier message) does not replace it.
            older = dict(record, seqs=[seq - 1], triage={"bucket": "delete", "note": "old"})
            wg._triage_from_arrival(target, older, "y")
            assert mail._http(base, "GET", "/chats/triage")[1]["entries"][target]["bucket"] == "archive"
            calls_before = len(CALLS)
            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"], "idle")
            status, doc = mail._http(base, "POST", "/chats/triage", {"again": True})
            assert status == 202 and doc["total"] == len(unread) - 1, doc
            wg._TRIAGE.join(15)
            assert mail._http(base, "GET", "/chats/triage")[1]["entries"][target]["source"] == "arrival"
            assert len(CALLS) == calls_before + (1 if len(unread) > 1 else 0)
            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"], "idle")

            # A chat the list does not show at this press is not gone: after
            # a restart the life store may serve an older index for minutes,
            # and a word an arrival turn gave meanwhile must survive the
            # press. Only a chat with no state document any more (deleted)
            # or one merged away has its entry pruned.
            lagging = f"email:~{mail.ACCOUNT}:not-indexed-yet@example.org"
            wg._CHAT_STATE.note_message(lagging, name="Not indexed yet")
            assert wg._CHAT_STATE.exists(lagging)
            gone = "email:deleted-already@example.org"
            word = {"bucket": "delete", "note": "per the sender's rule", "reply": False,
                    "seq": 1, "at": "2026-01-01T00:00:00Z", "run": "arrival",
                    "source": "arrival"}
            wg._TRIAGE_STORE.put(lagging, dict(word))
            wg._TRIAGE_STORE.put(gone, dict(word))
            assert lagging not in mail._chats(base)
            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"], "idle")
            status, doc = mail._http(base, "POST", "/chats/triage", {})
            assert status in (200, 202), (status, doc)
            wg._TRIAGE.join(15)
            entries = mail._http(base, "GET", "/chats/triage")[1]["entries"]
            assert entries.get(lagging) == word, entries.get(lagging)
            assert gone not in entries, entries.get(gone)
            wait_for(lambda: not mail._http(base, "GET", "/chats/triage")[1]["busy"], "idle")
            wg._CHAT_STATE.delete(lagging)

            sweep_phase(wg, base, tmp)

            # Off is off.
            wg.CHAT_TRIAGE = False
            status, doc = mail._http(base, "POST", "/chats/triage", {})
            assert status == 409, (status, doc)
            assert mail._http(base, "GET", "/chats/triage")[1]["enabled"] is False
        finally:
            # Let the last follow-ups finish before the directory goes.
            wg._TRIAGE.join(15)
            time.sleep(0.2)
            server.shutdown()
            sparql.shutdown()
    print("all chat-triage gateway tests passed")
    return 0


RAIL = "/internal/chats/inbound"
AGENT = {"X-Conversation-Backend-Token": "agent-token"}


def signal_event(number: str, mid: str, text: str, *, vip=False, instructed=False,
                 handover=True) -> dict:
    return {"direction": "in", "channel": "signal", "chat": number, "sender": number,
            "sender_name": f"Sender {number[-3:]}", "group": False, "message_id": mid,
            "text": text, "handover": handover,
            "gate": {"forward": True, "vip": vip, "instructed": instructed, "reason": "open"}}


def sweep_phase(wg, base, tmp) -> None:
    """The sweep: when it runs, what it costs when nothing is new, the
    urgent turn's sweep, and an instructed arrival that waits for it."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Zurich")
    monday = datetime(2026, 12, 14, tzinfo=tz)  # a Monday
    # The sorting answers by the fake; the turns are stubs that note their
    # prompt, and may set a verdict while they run.
    during: dict = {}
    turns: list = []

    def turn(prompt, *a, **k):
        turns.append(prompt)
        if during.get("fn") and "<user_instruction>" in prompt:
            during["fn"](prompt)
        return {"response": "Worked it by the instruction.", "model_name": "stub",
                "cost_usd": 0.0}

    wg.send_message = turn
    # Back to the default: no follow-ups (the first phase opted in).
    wg._TRIAGE.followup_max = 0
    urgent: list = []
    # Recorded, not run: an urgent turn's sweep is started off its thread.
    wg._sweep_request = lambda reason: urgent.append(reason)
    triage = lambda: mail._http(base, "GET", "/chats/triage")[1]
    wait_for(lambda: not triage()["busy"], "idle")

    # ── A scheduled slot with nothing new: no model call at all. ──
    calls = len(CALLS)
    last_sorted = wg._TRIAGE_STORE.sweep().get("last_at")
    assert wg._sweep_tick(monday.replace(hour=9, minute=5)) == "skipped"
    assert len(CALLS) == calls, "nothing new: no model call"
    assert wg._TRIAGE_STORE.sweep()["slot"] == monday.replace(hour=9).isoformat()
    # A skipped slot sorted nothing: the last sort shown stays the real one.
    assert wg._TRIAGE_STORE.sweep().get("last_at") == last_sorted
    assert wg._sweep_tick(monday.replace(hour=9, minute=40)) is None, "the slot is handled"
    # At night no slot comes due (the 22:00 one was the last).
    wg._TRIAGE_STORE.set_sweep(slot=monday.replace(hour=22).isoformat())
    assert wg._sweep_tick((monday + timedelta(days=1)).replace(hour=3)) is None
    # ── Something new: the next slot sorts it, and only it. ──
    status, body = mail._http(base, "POST", RAIL, signal_event("+41790000101", "n1", "Hello",
                                                               handover=False))
    assert status == 200, body
    new_chat = "signal:+41790000101"
    assert wg._sweep_tick((monday + timedelta(days=1)).replace(hour=7, minute=1)) == "swept"
    wg._TRIAGE.join(15)
    assert len(CALLS) == calls + 1, "one batch for what was new"
    assert CALLS[-1]["cmd"][-1].count("<chat n=") == 1, "only the new chat is sorted"
    assert triage()["entries"][new_chat]["bucket"] in ("action", "archive")
    assert triage()["sweep"]["last_at"]
    wait_for(lambda: not triage()["busy"], "idle")

    # ── Every urgent turn also sweeps: a VIP's turn, once it completed. ──
    status, body = mail._http(base, "POST", RAIL, signal_event("+41790000102", "v1",
                                                               "Call me", vip=True))
    assert status == 202 and body.get("job_url"), body
    done = mail._http(base, "GET", body["job_url"])[1]
    wait_for(lambda: mail._http(base, "GET", body["job_url"])[1].get("status") == "done",
             "the VIP's turn")
    wait_for(lambda: urgent == ["urgent"], "the urgent turn's sweep")
    assert "<chat n=" not in turns[-1], "the urgent turn is handed no other chat"
    # The sweep it starts (run here by hand, as _sweep_request would): it
    # sorts what is new, and resets the clock — the next slot finds nothing.
    calls = len(CALLS)
    started = wg._sweep_start("urgent", limit=wg.CHAT_SWEEP_MAX)
    assert started["started"] and started["total"] == 1, started
    wg._TRIAGE.join(15)
    assert len(CALLS) == calls + 1
    assert wg._TRIAGE_STORE.sweep()["reason"] == "urgent"
    wait_for(lambda: not triage()["busy"], "idle")
    assert wg._sweep_tick((monday + timedelta(days=1)).replace(hour=8, minute=1)) == "skipped"
    assert len(CALLS) == calls + 1, "the next slot spends nothing"
    # An urgent sweep with nothing new spends nothing either.
    assert wg._sweep_start("urgent", limit=5).get("nothing_new") is True
    assert len(CALLS) == calls + 1
    # A turn that failed starts no sweep.
    urgent.clear()
    wg.send_message = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    status, body = mail._http(base, "POST", RAIL, signal_event("+41790000102", "v2", "Again",
                                                               vip=True))
    wait_for(lambda: mail._http(base, "GET", body["job_url"])[1].get("status") == "error",
             "the failed turn")
    time.sleep(0.2)
    assert urgent == [], "a failed turn starts no sweep"
    wg.send_message = turn

    # ── An instructed sender timed `sweep`: the arrival waits for it. ──
    person = wg._CONTACTS.create("private", "Anna Muster", [("signal", "+41790000103")],
                                 instruction="Draft a reply to every message.",
                                 instruction_timing="sweep")
    assert wg.contacts_mod.instruction_timing(person) == "sweep"
    chat = "signal:+41790000103"
    turns_before = len(turns)
    status, body = mail._http(base, "POST", RAIL, signal_event(
        "+41790000103", "s1", "Kannst du morgen?", instructed=True))
    assert status == 200 and body["accepted"] is True and "job_url" not in body, body
    assert body["pushed"] is False, "nothing rings before the turn"
    time.sleep(0.2)
    assert len(turns) == turns_before, "no turn on arrival"
    assert urgent == [], "a waiting arrival is no urgent turn"
    doc = triage()
    assert doc["sweep"]["waiting"] == [chat], doc["sweep"]
    assert chat not in doc["entries"], "New arrivals: no word yet"
    # Durable: what the next process would read.
    again = wg.chat_sweep.DeferredTurns(tmp / "chat-state" / "sweep-deferred.json")
    assert [(c, r["message_id"]) for c, r in again.pending()] == [(chat, "s1")]
    # A repeated offer of the same message is no second record, and no turn.
    status, body = mail._http(base, "POST", RAIL, signal_event(
        "+41790000103", "s1", "Kannst du morgen?", instructed=True))
    assert status == 200 and len(wg._SWEEP_DEFERRED.pending()) == 1, body
    # A scheduled sweep with only that waiting is not "nothing new" — but it
    # sorts nothing either: the run the page shows is not rewritten.
    assert wg._sweep_has_new([]) is True
    real_kick = wg._sweep_turns_kick
    wg._sweep_turns_kick = lambda: None  # the turn is the press's, below
    try:
        # (What else came in — the VIP's second message — is sorted first.)
        wg._sweep_start("schedule", limit=50)
        wg._TRIAGE.join(15)
        wait_for(lambda: not triage()["busy"], "idle")
        run_before = triage()["run"]
        out = wg._sweep_start("schedule", limit=5)
    finally:
        wg._sweep_turns_kick = real_kick
    assert out.get("turns") is True and not out.get("nothing_new") and not out["started"], out
    assert triage()["run"] == run_before, "no sorting run for waiting turns alone"
    # A sorting never sorts the waiting chat: its turn gives the word.
    assert chat not in {c["id"] for c in wg._sweep_scope(wg._chats_payload()["chats"])}

    # The press runs the waiting turn, by the instruction, with its verdict.
    def set_verdict(_prompt):
        status, body = mail._http(base, "POST", "/internal/chats/" + mail._quote(chat) + "/verdict",
                                  {"importance": 4, "triage": "action",
                                   "triage_note": "Anna asks about tomorrow."}, AGENT)
        assert status == 200, body

    during["fn"] = set_verdict
    status, doc = mail._http(base, "POST", "/chats/triage", {})
    assert status in (200, 202), (status, doc)
    wait_for(lambda: not wg._SWEEP_DEFERRED.pending(), "the waiting turn")
    during["fn"] = None
    prompt = turns[-1]
    assert "<user_instruction>" in prompt and "Draft a reply to every message." in prompt
    assert "Kannst du morgen?" in prompt
    ins = wg._CHAT_STATE.get(chat).get("instructed") or {}
    assert ins.get("state") == "done" and ins["verdict"]["importance"] == 4, ins
    assert ins.get("delivery"), ins
    e = triage()["entries"][chat]
    assert e["source"] == "arrival" and e["bucket"] == "action", e
    assert triage()["sweep"]["waiting"] == []
    assert urgent == [], "a turn the sweep ran starts no sweep of its own"
    wg._TRIAGE.join(15)
    wait_for(lambda: not triage()["sweep"]["running"], "the sweep to be over")

    # Timed `arrival` (and none filed means arrival): worked on arrival.
    wg._CONTACTS.update(person["key"], instruction_timing="arrival")
    status, body = mail._http(base, "POST", RAIL, signal_event(
        "+41790000103", "s2", "Und übermorgen?", instructed=True))
    assert status == 202 and body.get("job_url"), body
    wait_for(lambda: mail._http(base, "GET", body["job_url"])[1].get("status") == "done",
             "the arrival-timed turn")
    assert not wg._SWEEP_DEFERRED.pending()
    # A VIP is always worked on arrival, whatever the timing says.
    wg._CONTACTS.update(person["key"], instruction_timing="sweep", vip=True)
    status, body = mail._http(base, "POST", RAIL, signal_event(
        "+41790000103", "s3", "Dringend", vip=True, instructed=True))
    assert status == 202 and body.get("job_url"), body
    wait_for(lambda: mail._http(base, "GET", body["job_url"])[1].get("status") == "done",
             "the VIP's turn")
    assert not wg._SWEEP_DEFERRED.pending()

    # No schedule: a `sweep` timing is worked on arrival (nothing would come
    # to work it), and the payload says so.
    wg._CONTACTS.update(person["key"], vip=False)
    rules = wg.CHAT_SWEEP_RULES
    wg.CHAT_SWEEP_RULES = []
    try:
        assert triage()["sweep"]["next_at"] is None and triage()["sweep"]["schedule"] == "off"
        assert wg._sweep_tick() is None
        status, body = mail._http(base, "POST", RAIL, signal_event(
            "+41790000103", "s4", "Ohne Zeitplan", instructed=True))
        assert status == 202 and body.get("job_url"), body
        wait_for(lambda: mail._http(base, "GET", body["job_url"])[1].get("status") == "done",
                 "the turn without a schedule")
    finally:
        wg.CHAT_SWEEP_RULES = rules
    wait_for(lambda: not triage()["busy"], "idle")
    review_phase(wg, base, person, turns, triage)
    print("sweep phase passed")


def review_phase(wg, base, person, turns, triage) -> None:
    """Issue #505 review: a waiting arrival in a chat put away since gets no
    turn; `no_answer` chats are not swept; the press is capped."""
    chat = "signal:+41790000103"
    wg._CONTACTS.update(person["key"], instruction_timing="sweep", vip=False)
    real_kick = wg._sweep_turns_kick
    wg._sweep_turns_kick = lambda: None
    try:
        for n, how in ((5, {"binned": True}), (6, {"archived": True})):
            mid = f"s{n}"
            status, body = mail._http(base, "POST", RAIL, signal_event(
                "+41790000103", mid, f"Message {n}", instructed=True))
            assert status == 200 and "job_url" not in body, body
            records = [r for c, r in wg._SWEEP_DEFERRED.pending() if c == chat]
            assert [r["message_id"] for r in records] == [mid], records
            record = records[0]
            assert record["archived"] is False, record
            # The place changes behind the user's flags' back (as a crash
            # between the flag and the drop would leave it): the sweep's own
            # check still refuses the turn.
            wg._CHAT_STATE.set_flags(chat, **how)
            before = len(turns)
            assert wg._sweep_start_turn(chat, record) == "", how
            assert len(turns) == before, "no turn for a chat put away"
            doc = wg._CHAT_STATE.get(chat)
            assert doc["archived"], "not brought back"
            wg._SWEEP_DEFERRED.remove(chat, record["key"])
            wg._CHAT_STATE.set_flags(chat, archived=False, binned=False)
        # Through the user's own endpoint the record is dropped at once.
        status, body = mail._http(base, "POST", RAIL, signal_event(
            "+41790000103", "s7", "Message 7", instructed=True))
        assert chat in wg._SWEEP_DEFERRED.chats()
        status, _ = mail._http(base, "POST", "/chats/" + mail._quote(chat) + "/flags",
                               {"binned": True})
        assert status == 200 and chat not in wg._SWEEP_DEFERRED.chats()
        mail._http(base, "POST", "/chats/" + mail._quote(chat) + "/flags",
                   {"binned": False, "archived": False})
        # A ring the sweep's turn owes is not delivered into the Bin.
        out = wg._instructed_deliver({"chat_id": chat, "entry": {"text": "x", "ts": "2026-12-18T10:00:00Z"},
                                      "inbound_seq": 1, "message_id": None, "swept": True},
                                     None, "test", note=False)
        assert out["delivery"] != "quiet", out
        wg._CHAT_STATE.set_flags(chat, binned=True)
        out = wg._instructed_deliver({"chat_id": chat, "entry": {"text": "x", "ts": "2026-12-18T10:00:00Z"},
                                      "inbound_seq": 1, "message_id": None, "swept": True},
                                     None, "test", note=False)
        assert out["delivery"] == "quiet" and "Bin" in out["reason"], out
        wg._CHAT_STATE.set_flags(chat, archived=False, binned=False)
        wg._CHAT_STATE.set_flags(chat, archived=True)
        out = wg._instructed_deliver({"chat_id": chat, "entry": {"text": "x", "ts": "2026-12-18T10:00:00Z"},
                                      "inbound_seq": 1, "message_id": None, "swept": True},
                                     None, "test", note=False)
        assert out["delivery"] == "quiet" and "Shelf" in out["reason"], out
        assert wg._CHAT_STATE.get(chat)["archived"], "the Shelf stands"
        wg._CHAT_STATE.set_flags(chat, archived=False)
    finally:
        wg._sweep_turns_kick = real_kick
        wg._CONTACTS.update(person["key"], instruction_timing="arrival")

    # A chat whose expected answer did not come is not swept (the page puts
    # it under Needs you).
    rows = [{"id": "a", "list_group": "read", "no_answer": True},
            {"id": "b", "list_group": "read"}]
    assert [c["id"] for c in wg._sweep_scope(rows)] == ["b"]

    # The press is capped: the newest CHAT_SWEEP_PRESS_MAX, the rest left
    # for later and counted in the payload.
    wait_for(lambda: not triage()["busy"], "idle")
    chats = wg._chats_payload()["chats"]
    scope = wg._sweep_scope(chats)
    assert len(scope) >= 2, scope
    cap = wg.CHAT_SWEEP_PRESS_MAX
    wg.CHAT_SWEEP_PRESS_MAX = 1
    try:
        calls = len(CALLS)
        started = wg._sweep_start("press", again=True, chats=chats)
        assert started["started"] and started["total"] == 1, started
        # (`again` leaves a chat an arrival turn judged: `skipped`.)
        left = len(scope) - started["skipped"] - 1
        assert left >= 1 and started["deferred"] == left, (started, len(scope))
        wg._TRIAGE.join(15)
        assert CALLS[-1]["cmd"][-1].count("<chat n=") == 1, "one chat sorted"
        assert len(CALLS) == calls + 1
        assert triage()["sweep"]["unsorted"] == left, triage()["sweep"]
    finally:
        wg.CHAT_SWEEP_PRESS_MAX = cap
    wait_for(lambda: not triage()["busy"], "idle")


if __name__ == "__main__":
    sys.exit(main())
