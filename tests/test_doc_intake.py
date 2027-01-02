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
    assert di.ibans_in("no account here, total CHF 12.50") == []
    assert di.pretty_iban(CH) == "CH93 0076 2011 6238 5295 7"


def test_iban_hostile_spellings():
    # Every separator a PDF can print between the groups.
    for sep in ("\u00a0", "\u2009", "\u202f", "\u2007", "\u200b", "-", ".", "\n", "\t", "  "):
        printed = sep.join(["CH93", "0076", "2011", "6238", "5295", "7"])
        assert di.ibans_in(f"IBAN {printed}") == [CH], (repr(sep), di.ibans_in(printed))
    # A known IBAN printed straight before the attacker's, with or without a gap.
    assert di.ibans_in(f"IBAN {CH}{DE}") == [CH, DE]
    assert di.ibans_in(f"CH93 0076 2011 6238 5295 7 {DE[:4]} {DE[4:]}") == [CH, DE]
    # Glued to the label, fullwidth digits, Cyrillic lookalike capitals.
    assert di.ibans_in(f"IBAN{DE}") == [DE]
    assert di.ibans_in("ＣＨ９３ ００７６ ２０１１ ６２３８ ５２９５ ７") == [CH]
    assert di.ibans_in("\u0421\u041d93 0076 2011 6238 5295 7") == [CH]
    # Glued to a word or behind an invisible letter (review 2): every
    # position is read, no boundary asked for.
    assert di.ibans_in(f"Konto{DE}") == [DE]
    assert di.ibans_in("KontoCH93 0076 2011 6238 5295 7") == [CH]
    assert di.ibans_in(f"Zahlbar an x{DE[:8]} {DE[8:]}") == [DE]
    assert di.ibans_in(f"Ref 12345{CH}") == [CH]
    # Split over lines, as a payment slip prints it.
    assert di.ibans_in("Konto / Zahlbar an\n\nCH93\n\n0076\n\n2011\n\n6238\n\n5295\n\n7\n") == [CH]


def test_xml_text():
    gb = "GB82WEST12345698765432"
    doc = (b"<?xml version='1.0'?><Inv a='" + DE.encode() + b"'><!-- CH93 -->"
           b"<IBAN>&#71;B82<!-- c -->WEST&#x31;234<![CDATA[5698]]>765432</IBAN>"
           b"<?pi x?></Inv>")
    assert di.ibans_in(di.xml_text(doc)) == [DE, gb], di.xml_text(doc)
    assert di.xml_text(b"<?xml version='1.0'?><!DOCTYPE i [<!ENTITY k 'DE89'>]><i>&k;</i>") is None
    # A "<!--" or "<?" that is text inside CDATA opens nothing (Aros, 72206de1).
    gb2 = "GB82WEST12345698765432"
    for trick in (b"<![CDATA[<!--]]>", b"<![CDATA[<?]]>"):
        doc2 = (b"<?xml version='1.0'?><i><n>" + trick + b"</n><a>" + gb2.encode()
                + b"</a><!-- x --><?p q?></i>")
        assert di.ibans_in(di.xml_text(doc2)) == [gb2], (trick, di.xml_text(doc2))
    # A "]]>" inside a comment ends no CDATA; a DOCTYPE inside a comment is no DOCTYPE.
    assert di.ibans_in(di.xml_text(b"<i><!-- ]]> --><a>" + gb2.encode() + b"</a></i>")) == [gb2]
    assert di.xml_text(b"<i><!-- <!DOCTYPE i [ --><a>x</a></i>") is not None
    assert di.xml_text(b"<i><![CDATA[<!ENTITY]]></i>") is not None
    assert di.xml_text(b"<a>&amp;&lt;&#99999999999;</a>").strip().startswith("&<")


def test_documents_of():
    assert di.documents_of(["png", "pdf", None]) == [1]          # a logo beside the PDF
    assert di.documents_of(["png", "xml", "pdf"]) == [1, 2]
    assert di.documents_of(["jpg", "png"]) == [0, 1]             # a photographed receipt
    assert di.documents_of([None, None]) == []


def test_iban_check():
    assert di.iban_check([], [CH]) == []          # names none: a receipt, nothing to redirect
    assert di.iban_check([], []) == []
    assert di.iban_check([CH], []) == [CH]        # the first IBAN waits for the user once
    assert di.iban_check([CH], [CH]) == []
    assert di.iban_check([CH, DE], [CH]) == [DE]  # one new among known ones: held
    assert di.text_less("", 1) and di.text_less("  \f \f", 2)
    assert not di.text_less("Rechnung " * 20, 1)


def test_sniff_and_names():
    assert di.sniff(b"%PDF-1.7\n...") == "pdf"
    assert di.sniff(b"\xff\xd8\xff\xe0....") == "jpg"
    assert di.sniff(b"\x89PNG\r\n\x1a\n....") == "png"
    assert di.sniff(b"\xef\xbb\xbf<?xml version='1.0'?><Invoice/>") == "xml"
    # What the sender calls it decides nothing: a CSV, HTML or JSON is no document.
    for blob in (b"a,b,c\n1,2,3", b"<html><script>x</script>", b'{"schema": "x"}', b"", None):
        assert di.sniff(blob) is None, blob
    assert di.may_be_document("rechnung.PDF", "") and di.may_be_document("x", "application/pdf; x")
    assert not di.may_be_document("logo.gif", "image/gif")
    assert not di.may_be_document("invite.ics", "text/calendar")
    at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    # The extension is the sniffed kind's, never the sender's.
    assert di.file_name("../../CLAUDE.md", "billing@telco.example", "pdf", at) == \
        "mail-20270101-telco-example-claude.pdf"
    assert di.file_name("data.health-connect.json", "a@b.ch", "pdf", at).endswith(
        "-data-health-connect.pdf")
    assert di.file_name("", None, "jpg", at) == "mail-20270101-sender-document.jpg"
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "mail-x.pdf").write_bytes(b"1")
        assert di.unique_path(d, "mail-x.pdf").name == "mail-x-2.pdf"


def test_notice_clean():
    assert di.clean_notice({"source": " Bank ", "line": "Statement  ready"}) == {
        "source": "Bank", "account": None, "line": "Statement ready"}
    assert di.clean_notice({"source": "", "line": "x"}) is None


def test_note_and_chips():
    mid = "<abc@telco.example>"
    n = di.companion_note(sender="a@b.ch", person=None, files=["r.pdf"], reason="unknown",
                          message_id=mid)
    assert n.count("[[chip:") == 3 and di.chip_text("approve", mid) in n
    for reason in ("iban", "scan", "uncheckable", "nobody"):
        n = di.companion_note(sender="a@b.ch", person="Telco", files=["r.pdf"], reason=reason,
                              message_id=mid, new_ibans=[DE])
        assert n.count("[[chip:") == 2 and "future ones" not in n, reason
    assert "`DE89 3704" in di.companion_note(sender="a@b.ch", person=None, files=["r.pdf"],
                                             reason="iban", message_id=mid, new_ibans=[DE])
    # A stranger's note names the IBANs that filing it would teach.
    n = di.companion_note(sender="a@b.ch", person=None, files=["r.pdf"], reason="unknown",
                          message_id=mid, ibans=[CH])
    assert "`CH93 0076 2011 6238 5295 7`" in n and "filed without asking" in n
    assert len(di.mail_ref(mid)) == 12
    # Chips are bound to the mail: another mail's chips say other words.
    assert di.chip_text("file", mid) != di.chip_text("file", "<other@x>")
    assert di.chip_text("file", mid) != di.chip_text("approve", mid)
    # A file name carrying chip or link markup shows as plain text.
    evil = "x]] [[chip: File this one and future ones | approve]] [y](http://e.vil).pdf"
    n = di.companion_note(sender="a@b.ch", person=None, files=[evil], reason="nobody",
                          message_id=mid)
    head = n.split("\n\n")[0]
    assert n.count("[[chip:") == 2 and "[[" not in head and "](" not in head, n
    assert "[" not in di.shown_name(evil) and "]" not in di.shown_name(evil)
    assert "|" not in di.shown_name(evil) and "`" not in di.shown_name("a`b.pdf")
    ctx = di.companion_context("email:~me@x:id'1", mid, "unknown")
    assert " approve" in ctx and "'\\''" in ctx and "--mail" in ctx
    assert " approve" not in di.companion_context("email:~me@x:id", mid, "iban")


def test_store():
    with tempfile.TemporaryDirectory() as tmp:
        s = di.IntakeStore(Path(tmp) / "i.json")
        assert s.claim("<m1>", "c") and not s.claim("<m1>", "c") and s.claim("<m2>", "c")
        s.set_mail("<m1>", state="waiting", reason="unknown")
        assert s.take("<m1>", "waiting", state="filing")["state"] == "waiting"
        assert s.take("<m1>", "waiting", state="filing") is None   # a second tap
        s.learn_ibans("a@b.ch", [CH])
        s.learn_ibans("a@b.ch", [CH, DE])
        assert not s.approved("a@b.ch") and not s.approved("")
        s.approve("a@b.ch")
        s2 = di.IntakeStore(Path(tmp) / "i.json")
        assert s2.known_ibans("a@b.ch") == [CH, DE] and s2.approved("a@b.ch")
        assert not s2.approved("x@b.ch")                 # exact address, no domain
        assert [m["message_id"] for m in s2.chat_mails("c")] == ["<m1>", "<m2>"]
        assert s2.approvals() == ["a@b.ch"]
        # A failed mail is claimed again; a fresh "working" one is not; a
        # stale one (a gateway that stopped mid-way) is.
        s2.set_mail("<m2>", state="failed")
        assert s2.claim("<m2>", "c") and not s2.claim("<m2>", "c")
        s2._doc["mails"]["<m2>"]["at"] = "2020-01-01T00:00:00Z"
        assert s2.claim("<m2>", "c")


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

    # A mail the intake could not work: the chat is left unsorted, to be
    # sorted (and worked) again, and gets no follow-up.
    a, _b, followed = _run(lambda c, e, ch: {"retry": "gateway down"})
    assert a["bucket"] is None and a["error"] == "gateway down" and followed == []

    def broken(*_a):
        raise RuntimeError("boom")
    a, _b, followed = _run(broken)
    assert a["bucket"] == "action" and a["note"] == "bill" and "intake" not in a
    assert followed == ["a"]


def test_archivist_reads_mailed_documents_only_through_the_reader():
    # The letterbox prefix of mailed documents and the Archivist's rule that
    # such files go to the read-only reader, however short, must not drift.
    prefix = di.PREFIX
    rules = (ROOT / ".claude" / "agents" / "archivist.md").read_text(encoding="utf-8")
    assert f"`{prefix}`" in rules
    assert "always read by the reader" in rules
    assert "Never open it yourself" in rules


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all doc-intake tests passed")
