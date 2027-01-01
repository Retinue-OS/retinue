#!/usr/bin/env python3
"""Document intake as the web gateway runs it (docs/doc-intake.md), over the
loader and SPARQL mock of tests/test_chat_mail.py, with the mail and the
attachment bytes stubbed:

- a portal notice goes on the notice board and the chat is proposed for the
  Bin; a second sorting of the same message files nothing twice;
- a bill from a sender nobody approved is not filed: it waits, as action,
  with Ara's note and three chips in the companion;
- a bill from an approved sender lands in the letterbox under a `mail-` name
  and its IBAN is learned; the next one naming another IBAN waits instead;
- a mail with no gate sender cannot be approved;
- POST /internal/chats/<id>/intake is refused without the user-turn proof
  and from an arrival turn, and with the proof files the documents and
  approves the sender (a contact created where there is none).

Standalone:

    python3 tests/test_doc_intake_gateway.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "scripts"))

import test_chat_mail as mail  # noqa: E402

CH = "CH9300762011623852957"
DE = "DE89370400440532013000"
CHAT = "email:~me@owner.example:root-1@telco.example"


def main() -> int:
    sparql = mail._serve(mail._MockSparql)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        mail.STATE["ledger"] = tmp / "ledger"
        mail._build_ledger(mail.STATE["ledger"])
        wg = mail._load_gateway(tmp, sparql.server_address[1])
        wg.push_notify.enabled = lambda: False
        wg.contacts_mod.commit = lambda *a, **k: None
        box = tmp / "letterbox"
        wg.letterbox.LETTERBOX_DIR = box
        wg.notices_mod.notices_dir = lambda: tmp / "notices"

        state = {"mail": None, "blobs": {}}
        wg._intake_newest_mail = lambda chat_id: state["mail"]
        wg._intake_fetch = lambda chat_id, ref: state["blobs"].get(ref)
        wg._intake_text = lambda blob, name, ctype: blob.decode()
        asked = []
        wg._intake_ask = lambda chat_id, reason, m, person, new=None: asked.append((reason, new))

        def bill(seq, sender, text, mid):
            state["mail"] = {"message_id": mid, "gate_sender": sender, "sender": sender or "x@y",
                             "sender_name": "", "ts": "2027-01-01T09:00:00Z",
                             "files": [{"ref": f"urn:retinue:media:email:{mid}",
                                        "name": "Rechnung.pdf", "type": "application/pdf"}]}
            state["blobs"] = {f"urn:retinue:media:email:{mid}": text.encode()}
            return wg._intake_on_doc(CHAT, {"doc": "bill", "bucket": "action"}, {"seq": seq})

        # A portal notice: on the board, proposed for the Bin, once.
        entry = {"doc": "notice", "bucket": "archive",
                 "notice": {"source": "Example Bank", "account": "me", "line": "Statement 2026"}}
        got = wg._intake_on_doc(CHAT, entry, {"seq": 1})
        assert got["bucket"] == "delete" and got["intake"]["state"] == "notice", got
        again = wg._intake_on_doc(CHAT, entry, {"seq": 1})
        assert again == got
        notices, _ = wg.notices_mod.load()
        assert len(notices) == 1 and notices[0]["content"] == "Statement 2026", notices

        # A bill from a stranger: waits, with the chips.
        got = bill(2, "billing@telco.example", f"IBAN {CH}", "m2")
        assert got["bucket"] == "action" and got["intake"]["reason"] == "unknown", got
        assert asked[-1] == ("unknown", None) and not box.exists()

        # A mail with no gate sender: it waits too, and cannot be approved.
        got = bill(3, "", f"IBAN {CH}", "m3")
        assert got["intake"]["reason"] == "nobody", got
        assert wg._intake_user_action(CHAT, "file", approve=True)[0] == 400

        # The endpoint: the user's word only.
        server = ThreadingHTTPServer(("127.0.0.1", 0), wg.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def post(body, **headers):
            req = urllib.request.Request(
                f"{base}/internal/chats/{urllib.parse.quote(CHAT, safe='')}/intake",
                data=json.dumps(body).encode(), method="POST",
                headers={"Content-Type": "application/json",
                         "X-Conversation-Backend-Token": "agent-token", **headers})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read() or b"{}")

        got = bill(4, "billing@telco.example", f"IBAN {CH}", "m4")
        assert got["intake"]["state"] == "waiting"
        assert post({"action": "file"})[0] == 403
        token = wg._user_turn_begin()
        try:
            assert post({"action": "file"}, **{"X-User-Turn": token,
                                               "X-Arrival-Turn": "x"})[0] == 403
            status, body = post({"action": "file", "approve": True},
                                **{"X-User-Turn": token})
            assert status == 400 and "chamber" in body["error"], body
            status, body = post({"action": "file", "approve": True, "chamber": "private"},
                                **{"X-User-Turn": token})
            assert status == 200 and body["approved"] and body["files"], body
            assert all(n.startswith("mail-") for n in body["files"])
            assert post({"action": "file"}, **{"X-User-Turn": token})[0] == 409
        finally:
            wg._user_turn_end(token)
        person = wg._CONTACTS.find("email", "billing@telco.example")
        assert person and person["file_documents"], person
        assert sorted(p.name for p in box.iterdir()) == body["files"]

        # Approved now: the next bill is filed directly, the same IBAN is fine.
        got = bill(5, "billing@telco.example", f"Zahlbar auf {CH}", "m5")
        assert got["bucket"] == "archive" and got["intake"]["state"] == "filed", got
        assert len(list(box.iterdir())) == 2

        # Another IBAN from the same sender: not filed, the user is asked.
        got = bill(6, "billing@telco.example", f"Neu: {DE}", "m6")
        assert got["bucket"] == "action" and got["intake"]["reason"] == "iban", got
        assert asked[-1] == ("iban", [DE]) and len(list(box.iterdir())) == 2
        # Approving a new IBAN means filing this one, never a blanket approval.
        assert wg._intake_user_action(CHAT, "file", approve=True)[0] == 400
        assert wg._intake_user_action(CHAT, "ignore")[0] == 200
        assert len(list(box.iterdir())) == 2

        # Switched off: the sorting's word stands, nothing is done.
        wg.DOC_INTAKE = False
        assert bill(7, "billing@telco.example", f"{CH}", "m7") is None
        server.shutdown()
    print("all doc-intake gateway tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
