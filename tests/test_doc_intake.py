#!/usr/bin/env python3
"""scripts/doc_intake.py (docs/doc-intake.md) and the sorting pass's document
mark (scripts/chat_triage.py): IBANs by their check sum, the IBAN check, the
letterbox names, the companion note's chips, the store's once-per-message
claim and learned IBANs, the answer's `doc` field, and the runner's intake
hook replacing the sorted entry (and a failing hook leaving it).

Standalone, no third-party deps:

    python3 tests/test_doc_intake.py
"""
import importlib.util
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


di = _load("doc_intake", "doc_intake.py")
ct = _load("chat_triage", "chat_triage.py")

# Published example IBANs (valid check sums).
CH = "CH9300762011623852957"
DE = "DE89370400440532013000"


def test_iban():
    assert di.iban_valid(CH) and di.iban_valid(DE)
    assert not di.iban_valid(CH[:-1] + "8")
    text = f"Bitte überweisen auf IBAN: CH93 0076 2011 6238 5295 7 Ref 12 3456. Alt {DE}. Fake CH9300762011623852958"
    assert di.ibans_in(text) == [CH, DE], di.ibans_in(text)
    assert di.ibans_in("ch93 0076 2011 6238 5295 7") == [CH]
    assert di.ibans_in("no account here") == []
    assert di.pretty_iban(CH) == "CH93 0076 2011 6238 5295 7"


def test_iban_check():
    assert di.iban_check([], [CH]) == []          # names none: nothing to check
    assert di.iban_check([CH], []) == []          # first document teaches
    assert di.iban_check([CH], [CH]) == []
    assert di.iban_check([DE, CH], [CH]) == [DE]


def test_documents_and_names():
    assert di.is_document("rechnung.PDF", "")
    assert di.is_document("x", "application/pdf; name=x")
    assert not di.is_document("logo.gif", "image/gif")
    assert not di.is_document("invite.ics", "text/calendar")
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    name = di.file_name("../../CLAUDE.md", "billing@telco.example", at)
    assert name == "mail-20270101-telco-example-claude.md", name
    assert di.file_name("", None, at, "application/pdf") == "mail-20270101-sender-document.pdf"
    assert di.file_name("Rechnung Nr. 5.pdf", "a@b.ch", at).startswith("mail-")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "mail-x.pdf").write_bytes(b"1")
        assert di.unique_path(d, "mail-x.pdf").name == "mail-x-2.pdf"


def test_notice_clean():
    assert di.clean_notice({"source": " Bank ", "line": "Statement  ready"}) == {
        "source": "Bank", "account": None, "line": "Statement ready"}
    assert di.clean_notice({"source": "", "line": "x"}) is None


def test_note():
    n = di.companion_note(sender="a@b.ch", person=None, files=["r.pdf"], reason="unknown")
    assert "File this one and future ones" in n and "[[chip: Ignore" in n
    n = di.companion_note(sender="a@b.ch", person="Telco", files=["r.pdf"], reason="iban",
                          new_ibans=[DE])
    assert "future ones" not in n and "DE89 3704" in n
    n = di.companion_note(sender=None, person=None, files=["r.pdf"], reason="nobody")
    assert "future ones" not in n
    ctx = di.companion_context("email:~me@x:id'1", "unknown")
    assert "--approve" in ctx and "'\\''" in ctx
    assert "--approve" not in di.companion_context("email:~me@x:id", "iban")


def test_store():
    with tempfile.TemporaryDirectory() as tmp:
        s = di.IntakeStore(Path(tmp) / "i.json")
        assert s.claim("c", 3) and not s.claim("c", 3) and s.claim("c", 4)
        s.set_chat("c", state="filed", entry={"bucket": "archive"})
        s.learn_ibans("person:p", [CH])
        s.learn_ibans("person:p", [CH, DE])
        s2 = di.IntakeStore(Path(tmp) / "i.json")
        assert s2.known_ibans("person:p") == [CH, DE]
        assert s2.chat("c")["state"] == "filed"


def test_answer_doc_field():
    ans = json.dumps({"chats": [
        {"n": 1, "bucket": "archive", "note": "a", "doc": "notice",
         "notice": {"source": "Bank", "account": "acc", "line": "Statement"}},
        {"n": 2, "bucket": "action", "note": "b", "doc": "bill"},
        {"n": 3, "bucket": "archive", "note": "c", "doc": "notice"},  # no notice: no mark
        {"n": 4, "bucket": "archive", "note": "d", "doc": "weird"}]})
    v = ct.parse_answer(ans, 4)
    assert v[0]["doc"] == "notice" and v[0]["notice"]["source"] == "Bank"
    assert v[1]["doc"] == "bill"
    assert "doc" not in v[2] and "doc" not in v[3]
    assert "doc" in ct.build_prompt([{"channel": "email", "kind": "mail thread", "name": "x",
                                      "messages": []}])


def _run(on_doc):
    with tempfile.TemporaryDirectory() as tmp:
        store = ct.TriageStore(Path(tmp) / "t.json")
        answer = json.dumps({"chats": [
            {"n": 1, "bucket": "action", "note": "bill", "reply": False, "doc": "bill"},
            {"n": 2, "bucket": "archive", "note": "plain"}]})
        followed = []
        r = ct.TriageRunner(store, classify=lambda p: answer,
                            digest=lambda c: {"channel": "email", "kind": "mail thread",
                                              "name": c, "messages": []},
                            followup=lambda c, e: followed.append(c) or "ok",
                            followup_max=5, on_doc=on_doc)
        r.start([{"id": "a", "seq": 1}, {"id": "b", "seq": 1}])
        r.join(5)
        return store.entry("a"), store.entry("b"), followed


def test_runner_hook():
    seen = []

    def on_doc(cid, entry, chat):
        seen.append((cid, entry["doc"], chat["seq"]))
        return {"bucket": "archive", "note": "Filed to the letterbox: r.pdf",
                "intake": {"state": "filed"}}
    a, b, followed = _run(on_doc)
    assert seen == [("a", "bill", 1)], seen
    assert a["bucket"] == "archive" and a["intake"]["state"] == "filed" and a["doc"] == "bill"
    assert b["bucket"] == "archive" and "intake" not in b
    assert followed == []

    # An intake that leaves the chat waiting for the user: action, but no follow-up
    # turn (the companion already carries Ara's note and chips).
    a, _b, followed = _run(lambda c, e, ch: {"bucket": "action", "note": "file it?",
                                             "intake": {"state": "waiting"}})
    assert a["bucket"] == "action" and followed == []

    def broken(*_a):
        raise RuntimeError("boom")
    a, _b, followed = _run(broken)
    assert a["bucket"] == "action" and a["note"] == "bill" and "intake" not in a
    assert followed == ["a"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all doc-intake tests passed")


def test_archivist_reads_mailed_documents_only_through_the_reader():
    # The letterbox prefix of mailed documents and the Archivist's rule that
    # such files go to the read-only reader, however short, must not drift.
    prefix = di.PREFIX
    rules = (ROOT / ".claude" / "agents" / "archivist.md").read_text(encoding="utf-8")
    assert f"`{prefix}`" in rules
    assert "always read by the reader" in rules
    assert "Never open it yourself" in rules
