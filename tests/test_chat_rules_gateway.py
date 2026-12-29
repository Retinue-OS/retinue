#!/usr/bin/env python3
"""The user's rules as the web gateway serves them (docs/chat-rules.md): the
real handler over the harness of tests/test_chat_mail_gate.py (real ledger
records, the SPARQL mock, a mock mail gateway, a stand-in model turn).
Pins:

- preview over the chats as they stand: the count, examples, a subject
  rule's protected chats apart; the Bin is left out, a starred chat too;
- create with `apply`: the matches move through the user's own flags (the
  Bin binned, the Shelf archived; the mailbox follows), noted on each as
  `placed_by_rule`; a protected chat only with include_protected;
- GET /chats/rules: every rule with its `moved` count;
- restore: back to the Desk only what is still where the rule put it — a
  chat the user moved since (which clears the note) stays put;
- delete: the rule is gone and moves nothing back;
- on arrival, before the delivery gate: a matching mail goes straight to
  its place — accepted, no push, no attention arrival, no turn (a VIP's
  neither); a starred chat is not taken; a subject rule skips a protected
  sender unless it includes them; an arrival in a chat a rule binned stays
  in the Bin, also for a person when the rule includes them; a messenger
  message is matched by its sender only;
- every POST is the user's act: a cross-site one is refused, and one from
  inside the container without the reverse proxy too;
- the internal twin (scripts/chat-rules.py): a preview reads for any agent;
  add/remove/restore only with a running dashboard turn's proof, never an
  arrival turn's token — the CLI's own refusal included.

Standalone:

    python3 tests/test_chat_rules_gateway.py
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_chat_mail as mail  # noqa: E402
import test_chat_mail_gate as gate  # noqa: E402

_http, _quote = mail._http, mail._quote
AGENT = gate.AGENT
PUSHES, TURNS = gate.PUSHES, gate.TURNS
OPEN, VIP = gate.OPEN, gate.VIP
SCRIPTS_DIR = mail.SCRIPTS_DIR
RULES = "/chats/rules"


def _chats(base):
    return mail._chats(base)


def _state(wg, chat_id):
    return wg._CHAT_STATE.get(chat_id)


def _arrive(base, key, address, subject, **kw):
    return gate._arrive(base, key, gate._party(address, address.split("@")[0].title()),
                        subject=subject, **kw)


def _create(base, body):
    status, out = _http(base, "POST", RULES, body)
    assert status == 200, (status, out)
    return out


def test_preview_and_apply(base, wg):
    # Three mail threads from a shop, one with a person the user wrote to
    # and whose subject happens to say "offer" too. (Being in the address
    # book alone protects nothing.)
    shop1, shop2, friend = "shop-1@shop.example", "shop-2@shop.example", "f-1@friends.example"
    _arrive(base, shop1, "deals@shop.example", "Special offer this week", gate=gate.QUIETED)
    _arrive(base, shop2, "deals@news.shop.example", "Last chance: offer ends", gate=gate.QUIETED)
    gate._person(wg, "Anna Muster", "anna@friends.example")
    _arrive(base, friend, "anna@friends.example", "My offer for the bike", gate=gate.QUIETED)
    mail._mail(friend, "f-reply@example.org", gate.NOW - 100, out=True, text="Sounds good")
    wg._chats_cache_clear()
    c1, c2, cf = gate._chat_id(shop1), gate._chat_id(shop2), gate._chat_id(friend)
    chats = _chats(base)
    assert chats[cf]["protected"] and not chats[c1]["protected"], (chats[cf], chats[c1])
    assert chats[c1]["protected"] is False

    rule = {"match": {"subject": "OFFER"}, "target": "bin"}
    status, prev = _http(base, "POST", RULES + "/preview", rule)
    assert status == 200, prev
    assert prev["count"] == 2 and {e["id"] for e in prev["examples"]} == {c1, c2}, prev
    assert prev["protected_count"] == 1 and prev["protected_examples"][0]["id"] == cf, prev
    assert prev["guarded"] is True
    assert all(set(e) >= {"id", "name", "last"} for e in prev["examples"])
    # Nothing moved by a preview.
    assert not _state(wg, c1)["binned_at"]

    # A domain rule covers the subdomain; a sender rule is exact.
    status, prev = _http(base, "POST", RULES + "/preview",
                         {"match": {"domain": "shop.example"}, "target": "shelf"})
    assert prev["count"] == 2, prev
    status, prev = _http(base, "POST", RULES + "/preview",
                         {"match": {"sender": "deals@shop.example"}, "target": "shelf"})
    assert prev["count"] == 1 and prev["examples"][0]["id"] == c1, prev
    assert prev["guarded"] is False and prev["protected_count"] == 0
    # The example says which address it matched by (on the list: the shown
    # peer); a subject rule's examples match by no address.
    assert prev["examples"][0]["matched"] == "deals@shop.example", prev
    status, prev = _http(base, "POST", RULES + "/preview", rule)
    assert all(e["matched"] == "" for e in prev["examples"]), prev
    # A thread whose peer the gate did not take its mail for (peer_vouched
    # false: no gate sender) is matched by no address, as on arrival.
    wg._CHAT_STATE._write({**_state(wg, c1), "peer_vouched": False})
    status, prev = _http(base, "POST", RULES + "/preview",
                         {"match": {"sender": "deals@shop.example"}, "target": "shelf"})
    assert prev["count"] == 0, prev
    wg._CHAT_STATE._write({**_state(wg, c1), "peer_vouched": True})
    # Bad bodies.
    assert _http(base, "POST", RULES + "/preview", {"match": {"regex": "x"}, "target": "bin"})[0] == 400
    assert _http(base, "POST", RULES + "/preview", {"match": {"sender": "a@b.c"}, "target": "desk"})[0] == 400

    # Create without include_protected, and apply: the two shop threads go to
    # the Bin, the friend's stays.
    out = _create(base, {**rule, "apply": True})
    rid = out["rule"]["id"]
    assert out["moved"] == 2, out
    for cid in (c1, c2):
        doc = _state(wg, cid)
        assert doc["binned_at"] and doc["archived"], doc
        assert doc["placed_by_rule"]["id"] == rid and doc["placed_by_rule"]["target"] == "bin"
    assert not _state(wg, cf)["binned_at"] and not _state(wg, cf)["archived"]
    # The mailbox followed (the same hook as the user's archive).
    wg._mailbox_wait()
    assert any(b.get("chat") == shop1 for b in gate._hooks("/chats/archive")), gate.GW["requests"]
    chats = _chats(base)
    assert chats[c1]["list_group"] == "bin"
    # Listed with its moved count.
    status, listing = _http(base, "GET", RULES)
    assert status == 200 and [r["id"] for r in listing["rules"]] == [rid], listing
    assert listing["rules"][0]["moved"] == 2 and "describe" in listing["rules"][0]
    # The same rule again is the one there.
    assert _create(base, rule)["rule"]["id"] == rid
    # A preview leaves the Bin out.
    assert _http(base, "POST", RULES + "/preview", rule)[1]["count"] == 0

    # The user moves one chat themselves: the note is gone, and restore
    # leaves it where the user put it.
    status, _ = _http(base, "POST", f"/chats/{_quote(c2)}/flags", {"binned": False, "archived": True})
    assert status == 200
    assert _state(wg, c2)["placed_by_rule"] is None
    assert _http(base, "GET", RULES)[1]["rules"][0]["moved"] == 1
    status, out = _http(base, "POST", f"{RULES}/{rid}/restore", {})
    assert status == 200 and out["restored"] == 1 and out["chats"] == [c1], out
    assert not _state(wg, c1)["binned_at"] and not _state(wg, c1)["archived"]
    assert _state(wg, c1)["placed_by_rule"] is None
    assert _state(wg, c2)["archived"] and not _state(wg, c2)["binned_at"], "the user's move stands"
    # Delete: gone, moves nothing.
    _http(base, "POST", f"/chats/{_quote(c1)}/flags", {"binned": True})
    status, out = _http(base, "POST", f"{RULES}/{rid}/delete", {})
    assert status == 200 and out["removed"] == rid
    assert _http(base, "GET", RULES)[1]["rules"] == []
    assert _http(base, "POST", f"{RULES}/{rid}/delete", {})[0] == 404
    assert _state(wg, c1)["binned_at"]

    # With include_protected, the person's thread goes too.
    out = _create(base, {"match": {"subject": "offer"}, "target": "shelf",
                         "include_protected": True, "apply": True})
    assert _state(wg, cf)["archived"] and _state(wg, cf)["placed_by_rule"]["target"] == "shelf"
    # Not the binned one: it is further away already.
    assert _state(wg, c1)["binned_at"]
    _http(base, "POST", f"{RULES}/{out['rule']['id']}/restore", {})
    assert not _state(wg, cf)["archived"]
    _http(base, "POST", f"{RULES}/{out['rule']['id']}/delete", {})


def test_arrival(base, wg):
    out = _create(base, {"match": {"sender": "promo@ads.example"}, "target": "bin"})
    rid = out["rule"]["id"]
    PUSHES.clear()
    TURNS.clear()
    # A VIP mark on the gate changes nothing: the rule comes first.
    key = "ads-1@ads.example"
    chat = gate._chat_id(key)
    status, body, mid, ts = _arrive(base, key, "promo@ads.example", "Big sale", gate=VIP)
    assert status == 200 and body["accepted"] is True and body["pushed"] is False, body
    assert body["rule"] == rid and "job_url" not in body, body
    doc = _state(wg, chat)
    assert doc["binned_at"] and doc["placed_by_rule"]["id"] == rid
    assert doc["inbound_seq"] == 1, "the mail is counted: the chat has it"
    assert not doc.get("attention"), "no attention arrival"
    assert not PUSHES and not TURNS
    # Offered again: still no turn.
    status, body = gate._again(base, key, gate._party("promo@ads.example"), mid, ts,
                               subject="Big sale", gate=VIP)
    assert status == 200 and body.get("rule") == rid and "job_url" not in body, body
    # A second mail in the binned thread stays in the Bin.
    status, body, _m, _t = _arrive(base, key, "promo@ads.example", "Re: Big sale", gate=OPEN)
    assert body.get("rule") == rid
    assert _state(wg, chat)["binned_at"] and not PUSHES and not TURNS

    # A starred chat is not taken: delivered as ever.
    skey = "ads-2@ads.example"
    schat = gate._chat_id(skey)
    _arrive(base, skey, "someone@else.example", "first")
    _http(base, "POST", f"/chats/{_quote(schat)}/flags", {"starred": True})
    status, body, _m, _t = _arrive(base, skey, "promo@ads.example", "more")
    assert "rule" not in body and not _state(wg, schat)["archived"], body
    _http(base, "POST", f"{RULES}/{rid}/delete", {})

    # A subject rule skips a person (one the user wrote to; an address-book
    # entry alone protects nothing) …
    gate._person(wg, "Beat Beispiel", "beat@people.example")
    out = _create(base, {"match": {"subject": "newsletter"}, "target": "bin"})
    pkey = "p-1@people.example"
    pchat = gate._chat_id(pkey)
    mail._mail(pkey, "p-reply@example.org", gate.NOW - 4000, out=True, text="Hi Beat")
    wg._chats_cache_clear()
    status, body, _m, _t = _arrive(base, pkey, "beat@people.example", "Our club newsletter")
    assert "rule" not in body and not _state(wg, pchat)["binned_at"], body
    # … but takes a stranger.
    nkey = "n-1@list.example"
    status, body, _m, _t = _arrive(base, nkey, "info@list.example", "Monthly NEWSLETTER")
    assert body.get("rule") == out["rule"]["id"] and _state(wg, gate._chat_id(nkey))["binned_at"]
    _http(base, "POST", f"{RULES}/{out['rule']['id']}/delete", {})
    # Including protected chats: a person's thread a rule binned stays in the
    # Bin when they write again (without a rule a person's message would
    # bring it back: _chat_bin_returns).
    out = _create(base, {"match": {"subject": "newsletter"}, "target": "bin",
                         "include_protected": True, "apply": True})
    assert _state(wg, pchat)["binned_at"]
    status, body, _m, _t = _arrive(base, pkey, "beat@people.example", "Re: Our club newsletter")
    assert body.get("rule") == out["rule"]["id"] and _state(wg, pchat)["binned_at"], body
    _http(base, "POST", f"{RULES}/{out['rule']['id']}/delete", {})
    # Without the rule, the person's message brings it back, as before.
    _arrive(base, pkey, "beat@people.example", "Re: Our club newsletter (2)")
    assert not _state(wg, pchat)["binned_at"]

    # A messenger message: by its sender; a subject rule never.
    out = _create(base, {"match": {"sender": "+41 79 000 11 22"}, "target": "shelf"})
    sub = _create(base, {"match": {"subject": "hello"}, "target": "bin",
                         "include_protected": True})
    rail = "/internal/chats/inbound"
    event = {"direction": "in", "channel": "signal", "chat": "+41790001122",
             "sender": "+41790001122", "sender_name": "X", "group": False, "message_id": "s-1",
             "text": "hello", "handover": True, "gate": dict(OPEN)}
    PUSHES.clear()
    status, body = _http(base, "POST", rail, event)
    assert status == 200 and body.get("rule") == out["rule"]["id"], body
    doc = _state(wg, "signal:+41790001122")
    assert doc["archived"] and not doc["binned_at"] and not PUSHES
    event2 = dict(event, chat="+41790009999", sender="+41790009999", message_id="s-2")
    status, body = _http(base, "POST", rail, event2)
    assert "rule" not in body, body
    for r in (out, sub):
        _http(base, "POST", f"{RULES}/{r['rule']['id']}/delete", {})


def test_review_fixes(base, wg):
    """Issue #505 review: a muted chat stays the user's; every writer of the
    place clears `placed_by_rule`; a rule's move drops what waited for the
    sweep; with the arrival turns off a messenger's rule arrival is not
    accepted (the switch hands every message back)."""
    rail = "/internal/chats/inbound"

    def sig(number, mid, text="hi"):
        return {"direction": "in", "channel": "signal", "chat": number, "sender": number,
                "sender_name": "X", "group": False, "message_id": mid, "text": text,
                "handover": True, "gate": dict(OPEN)}

    # A muted chat: no rule moves it (not even a Bin rule), so no restore
    # can leave it unarchived but muted.
    mkey = "+41790003301"
    mchat = "signal:" + mkey
    assert _http(base, "POST", rail, sig(mkey, "m-1"))[0] == 200
    _http(base, "POST", f"/chats/{_quote(mchat)}/flags", {"muted": True})
    out = _create(base, {"match": {"sender": mkey}, "target": "bin", "apply": True})
    rid = out["rule"]["id"]
    assert out["moved"] == 0, out
    doc = _state(wg, mchat)
    assert doc["muted"] and doc["archived"] and not doc["binned_at"] and not doc["placed_by_rule"]
    status, body = _http(base, "POST", rail, sig(mkey, "m-2"))
    assert body.get("rule") == rid and not _state(wg, mchat)["binned_at"], body
    # Muted after a rule's move: restore leaves it where it is, muted.
    _http(base, "POST", f"/chats/{_quote(mchat)}/flags", {"muted": False})
    assert _http(base, "POST", f"/chats/{_quote(mchat)}/flags",
                 {"archived": False})[0] == 200
    assert _create(base, {"match": {"sender": mkey}, "target": "bin", "apply": True})["moved"] == 1
    doc = wg._CHAT_STATE.get(mchat)
    wg._CHAT_STATE._write({**doc, "muted": True})  # as a mute that kept the note would
    status, out2 = _http(base, "POST", f"{RULES}/{rid}/restore", {})
    assert out2["restored"] == 0, out2
    doc = _state(wg, mchat)
    assert doc["muted"] and doc["archived"], doc
    _http(base, "POST", f"{RULES}/{rid}/delete", {})

    # Every other writer of the place clears the note: the attention timer's
    # archive, a turn's archive, a merge that changes the place.
    akey = "+41790003302"
    achat = "signal:" + akey
    _http(base, "POST", rail, sig(akey, "a-1"))
    out = _create(base, {"match": {"sender": akey}, "target": "shelf", "apply": True})
    assert _state(wg, achat)["placed_by_rule"]
    _http(base, "POST", f"/chats/{_quote(achat)}/flags", {"archived": False})
    doc = wg._CHAT_STATE.get(achat)
    wg._CHAT_STATE._write({**doc, "placed_by_rule": {"id": out["rule"]["id"], "at": "x",
                                                     "target": "shelf"},
                           "attended_seq": doc.get("inbound_seq")})
    wg._CHAT_STATE.archive_unless_arrived(achat)
    assert _state(wg, achat)["archived"] and _state(wg, achat)["placed_by_rule"] is None
    _http(base, "POST", f"/chats/{_quote(achat)}/flags", {"archived": False})
    doc = wg._CHAT_STATE.get(achat)
    wg._CHAT_STATE._write({**doc, "placed_by_rule": {"id": out["rule"]["id"], "at": "x",
                                                     "target": "shelf"}})
    wg._CHAT_STATE.archive_through(achat, int(doc.get("inbound_seq") or 0))
    assert _state(wg, achat)["placed_by_rule"] is None
    _http(base, "POST", f"{RULES}/{out['rule']['id']}/delete", {})
    # The merge: a survivor a rule shelved, merged with a Desk half, is on
    # the Desk — no rule put the whole there.
    s_id, g_id = "signal:+41790003303", "signal:+41790003304"
    for n, cid in (("+41790003303", s_id), ("+41790003304", g_id)):
        _http(base, "POST", rail, sig(n, "mg-" + n))
    wg._CHAT_STATE.set_flags(s_id, archived=True,
                             placed={"id": "r-000000000001", "at": "x", "target": "shelf"})
    survivor, _gone = wg._CHAT_STATE.merge(g_id, s_id)
    assert not survivor["archived"] and survivor["placed_by_rule"] is None, survivor

    # A rule's move drops the arrival that waited for the sweep's turn.
    wkey = "+41790003305"
    wchat = "signal:" + wkey
    _http(base, "POST", rail, sig(wkey, "w-0"))
    wg._SWEEP_DEFERRED.add(wchat, {"message_id": "w-1", "entry": {"text": "later"}, "seq": 1,
                                   "read_seq": 0, "ring": True, "told": False, "mail": False})
    assert wchat in wg._SWEEP_DEFERRED.chats()
    out = _create(base, {"match": {"sender": wkey}, "target": "shelf", "apply": True})
    assert out["moved"] == 1 and wchat not in wg._SWEEP_DEFERRED.chats()
    # … and on arrival too.
    wg._SWEEP_DEFERRED.add(wchat, {"message_id": "w-2", "entry": {"text": "later"}, "seq": 2,
                                   "read_seq": 0, "ring": True, "told": False, "mail": False})
    status, body = _http(base, "POST", rail, sig(wkey, "w-3"))
    assert body.get("rule") == out["rule"]["id"] and wchat not in wg._SWEEP_DEFERRED.chats()
    # The user's own archive drops it as well.
    _http(base, "POST", f"{RULES}/{out['rule']['id']}/delete", {})
    _http(base, "POST", f"/chats/{_quote(wchat)}/flags", {"archived": False})
    wg._SWEEP_DEFERRED.add(wchat, {"message_id": "w-4", "entry": {"text": "later"}, "seq": 3,
                                   "read_seq": 0, "ring": True, "told": False, "mail": False})
    _http(base, "POST", f"/chats/{_quote(wchat)}/flags", {"archived": True})
    assert wchat not in wg._SWEEP_DEFERRED.chats()

    # Binning by the agent door (POST /internal/chats/<id>/flags) needs the
    # proof of a dashboard turn the user started: without it, 403.
    bkey = "+41790003307"
    bchat = "signal:" + bkey
    _http(base, "POST", rail, sig(bkey, "b-1"))
    flags = "/internal/chats/" + _quote(bchat) + "/flags"
    status, body = _http(base, "POST", flags, {"binned": True}, AGENT)
    assert status == 403 and "user" in body["error"], body
    assert not _state(wg, bchat)["binned_at"]
    status, body = _http(base, "POST", flags, {"binned": True},
                         dict(AGENT, **{"X-User-Turn": "invented"}))
    assert status == 403, body
    # Archiving needs no proof, as before.
    assert _http(base, "POST", flags, {"archived": True}, AGENT)[0] == 200
    _http(base, "POST", f"/chats/{_quote(bchat)}/flags", {"archived": False})

    def bin_it():
        return _http(base, "POST", flags, {"binned": True},
                     dict(AGENT, **{"X-User-Turn": gate._TURN.user}))

    (status, body), _proof = gate._as_the_user(base, wg, bin_it, "Bin that chat.")
    assert status == 200 and body["binned_at"], body

    # With the arrival turns off, a messenger's rule arrival is not accepted
    # (its gateway forwards it, as the switch means); a mail's still is.
    tkey = "+41790003306"
    out = _create(base, {"match": {"sender": tkey}, "target": "shelf"})
    wg.CHAT_ARRIVAL_TURNS = False
    try:
        status, body = _http(base, "POST", rail, sig(tkey, "t-1"))
        assert status == 200 and body.get("rule") == out["rule"]["id"], body
        assert "accepted" not in body, body
        mrule = _create(base, {"match": {"sender": "off@turns.example"}, "target": "shelf"})
        status, body, _m, _t = _arrive(base, "off-1@turns.example", "off@turns.example", "x")
        assert body.get("rule") == mrule["rule"]["id"] and body.get("accepted") is True, body
    finally:
        wg.CHAT_ARRIVAL_TURNS = True
    status, body = _http(base, "POST", rail, sig(tkey, "t-2"))
    assert body.get("accepted") is True, body
    for r in (out, mrule):
        _http(base, "POST", f"{RULES}/{r['rule']['id']}/delete", {})


def test_contact_rule(base, wg):
    person = wg._CONTACTS.create("private", "Carla Contact",
                                 [("email", "carla@c.example"), ("telegram", "777123")])
    pid = person["key"]
    out = _create(base, {"match": {"contact": pid}, "target": "shelf"})
    key = "c-1@c.example"
    status, body, _m, _t = _arrive(base, key, "carla@c.example", "Hi")
    assert body.get("rule") == out["rule"]["id"], body
    assert _state(wg, gate._chat_id(key))["archived"]
    # Messenger chats only with `messengers`.
    event = {"direction": "in", "channel": "telegram", "chat": "777123", "sender": "777123",
             "group": False, "message_id": "t-1", "text": "yo", "handover": True,
             "gate": dict(OPEN)}
    status, body = _http(base, "POST", "/internal/chats/inbound", event)
    assert "rule" not in body, body
    both = _create(base, {"match": {"contact": pid, "messengers": True}, "target": "shelf"})
    status, body = _http(base, "POST", "/internal/chats/inbound", dict(event, message_id="t-2"))
    assert body.get("rule") == both["rule"]["id"], body
    for r in (out, both):
        _http(base, "POST", f"{RULES}/{r['rule']['id']}/delete", {})


def test_user_act_only(base, wg):
    rule = {"match": {"sender": "x@y.example"}, "target": "bin"}
    cross = {"Sec-Fetch-Site": "cross-site"}
    for path in (RULES, RULES + "/preview", RULES + "/r-0123456789ab/delete",
                 RULES + "/r-0123456789ab/restore"):
        status, out = _http(base, "POST", path, rule, cross)
        assert status == 403 and "cross-site" in out["error"], (path, status, out)
    assert _http(base, "GET", RULES)[1]["rules"] == []
    # From inside the container without the reverse proxy: refused.
    saved = wg._EDGE_PEER_NETS
    wg._EDGE_PEER_NETS = wg._parse_edge_peers("10.9.9.9")
    try:
        status, out = _http(base, "POST", RULES, rule)
        assert status == 403 and "remedy" in out, out
    finally:
        wg._EDGE_PEER_NETS = saved
    assert _http(base, "GET", RULES)[1]["rules"] == []


def _cli(base, *args, env=None):
    full = dict(os.environ, CONVERSATION_BACKEND_TOKEN="agent-token",
                CHAT_RULES_BACKEND_URL=f"{base}/internal/chats/rules")
    full.pop("RETINUE_USER_TURN", None)
    full.pop("RETINUE_ARRIVAL_TURN", None)
    full.update(env or {})
    return subprocess.run([sys.executable, str(SCRIPTS_DIR / "chat-rules.py"), *args],
                          capture_output=True, text=True, env=full, timeout=60)


def test_internal_and_cli(base, wg):
    internal = "/internal/chats/rules"
    body = {"match": {"sender": "spam@junk.example"}, "target": "bin"}
    # Token-gated.
    assert _http(base, "POST", internal + "/preview", body,
                 {"X-Conversation-Backend-Token": "wrong"})[0] == 403
    assert _http(base, "GET", internal, None, {"X-Conversation-Backend-Token": "wrong"})[0] == 403
    # A preview reads for any agent.
    status, out = _http(base, "POST", internal + "/preview", body, AGENT)
    assert status == 200 and "count" in out, out
    # No proof: refused.
    status, out = _http(base, "POST", internal, body, AGENT)
    assert status == 403, out
    # An arrival turn's token: refused, even with a proof beside it.
    status, out = _http(base, "POST", internal, body, dict(AGENT, **{"X-Arrival-Turn": "t"}))
    assert status == 403 and "arrival turn" in out["error"], out
    # A proof that names no running turn: refused.
    status, out = _http(base, "POST", internal, body, dict(AGENT, **{"X-User-Turn": "stale"}))
    assert status == 403, out
    assert _http(base, "GET", RULES)[1]["rules"] == []

    # The CLI: list and preview read; add from an arrival turn is refused.
    proc = _cli(base, "list")
    assert proc.returncode == 0 and json.loads(proc.stdout)["rules"] == [], proc
    proc = _cli(base, "preview", "--sender", "spam@junk.example", "--target", "bin")
    assert proc.returncode == 0 and json.loads(proc.stdout)["count"] == 0, proc
    proc = _cli(base, "add", "--sender", "spam@junk.example", "--target", "bin",
                env={"RETINUE_ARRIVAL_TURN": "some-arrival-token"})
    assert proc.returncode == 1 and "arrival turn" in proc.stderr, proc
    proc = _cli(base, "add", "--sender", "spam@junk.example", "--target", "bin")
    assert proc.returncode == 1 and "403" in proc.stderr, proc
    assert _http(base, "GET", RULES)[1]["rules"] == []

    # Inside a dashboard thread's turn the user started: taken.
    def add():
        user = gate._TURN.user
        proc = _cli(base, "add", "--sender", "spam@junk.example", "--target", "bin", "--apply",
                    env={"RETINUE_USER_TURN": user})
        assert proc.returncode == 0, proc
        rid = json.loads(proc.stdout)["rule"]["id"]
        rest = _cli(base, "restore", rid, env={"RETINUE_USER_TURN": user})
        assert rest.returncode == 0 and json.loads(rest.stdout)["restored"] == 0, rest
        gone = _cli(base, "remove", rid, env={"RETINUE_USER_TURN": user})
        assert gone.returncode == 0, gone
        return rid

    rid, proof = gate._as_the_user(base, wg, add, "Bin everything from spam@junk.example.")
    assert rid.startswith("r-")
    # The proof is dead once its turn is over.
    status, out = _http(base, "POST", internal, body, dict(AGENT, **{"X-User-Turn": proof}))
    assert status == 403, out
    assert _http(base, "GET", RULES)[1]["rules"] == []


def main():
    sparql = mail._serve(mail._MockSparql)
    mail_gw = mail._serve(gate._MailGateway)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        mail.STATE["ledger"] = tmp / "ledger"
        mail._build_ledger(mail.STATE["ledger"])
        os.environ.pop("ATTENTION_PUSH_GATE", None)
        os.environ.pop("CHAT_ARRIVAL_TURNS", None)
        os.environ["MAILBOX_RETRY_SECONDS"] = "0"
        wg = mail._load_gateway(tmp, sparql.server_address[1])
        gate.GW["url"] = f"http://127.0.0.1:{mail_gw.server_address[1]}"
        wg._CHANNEL_GATEWAYS = {mail.MAIL_SLUG: {
            "base_url": gate.GW["url"], "token": "mail-secret", "label": "E-mail",
            "channel": "email"}}
        wg._gw_identity.clear()
        wg.push_notify.enabled = lambda: True
        wg.push_notify.notify_async = lambda *a, **k: PUSHES.append((a, k))
        wg.send_message = gate._stub_send_message
        wg.contacts_mod.commit = lambda *a, **k: None
        wg.ATTENTION_PUSH_GATE = True
        assert wg._RULES.path == tmp / "chat-state" / "rules.json"
        server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            for fn in (test_preview_and_apply, test_arrival, test_review_fixes, test_contact_rule,
                       test_user_act_only, test_internal_and_cli):
                fn(base, wg)
                print(f"ok  {fn.__name__}")
        finally:
            server.shutdown()
    sparql.shutdown()
    mail_gw.shutdown()
    print("PASS: chat rules gateway")


if __name__ == "__main__":
    main()
