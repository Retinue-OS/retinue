#!/usr/bin/env python3
"""The user's rules (scripts/chat_rules.py, docs/chat-rules.md), without a
gateway:

- a match is one of five kinds and nothing else; values are normalized
  (an address lowercased, a phone number in E.164, a domain without `@`/`*.`),
  and what is no address, no domain or too short a phrase is refused;
- sender: exact and case-insensitive; domain: the domain and below, never a
  look-alike (`notexample.org`); subject: a phrase anywhere, any script,
  Unicode case folding (ß/SS, Greek sigma), whitespace-insensitive;
  sender + subject: both;
- a messenger chat is matched by sender rules only (sender, contact with
  `messengers`), never by a subject or a domain;
- a contact rule asks `owns` and catches nothing without it;
- the guard: a subject or domain rule skips a protected chat unless it
  includes them; a sender or contact rule names the person and applies;
- several rules: the Shelf before the Bin, then the older;
- placement and restore bookkeeping;
- the store: atomic, ids, no duplicates, removal, a broken file reads as no
  rules.

Standalone:

    python3 tests/test_chat_rules.py
"""
import importlib.util
import json
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("chat_rules", REPO_ROOT / "scripts" / "chat_rules.py")
cr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cr)


def raises(fn, *args, contains=""):
    try:
        fn(*args)
    except ValueError as exc:
        assert contains in str(exc), (contains, str(exc))
        return
    raise AssertionError(f"no ValueError for {args!r}")


def mail(sender, subject=""):
    return {"channel": "email", "mail": True, "sender": sender, "subject": subject}


def msgr(key, channel="signal"):
    return {"channel": channel, "mail": False, "sender": key}


def rule(match, target="bin", include=False, rid="r-00000001", at="2026-01-01T00:00:00Z"):
    return {"id": rid, "match": cr.clean_match(match), "target": target,
            "include_protected": include, "created_at": at}


def test_clean():
    assert cr.clean_match({"sender": "  Ann@Example.ORG "}) == {"sender": "ann@example.org"}
    assert cr.clean_match({"sender": "mailto:ann@example.org"}) == {"sender": "ann@example.org"}
    assert cr.clean_match({"sender": "0041 79 123 45 67"}) == {"sender": "+41791234567"}
    assert cr.clean_match({"sender": "41791234567@s.whatsapp.net"}) == {"sender": "+41791234567"}
    assert cr.clean_match({"domain": "@Example.org"}) == {"domain": "example.org"}
    assert cr.clean_match({"domain": "*@example.org"}) == {"domain": "example.org"}
    assert cr.clean_match({"domain": "*.shop.example.org"}) == {"domain": "shop.example.org"}
    assert cr.clean_match({"contact": "abc"}) == {"contact": "abc", "messengers": False}
    assert cr.clean_match({"contact": "abc", "messengers": True}) == {"contact": "abc",
                                                                      "messengers": True}
    assert cr.clean_match({"subject": "  Your   weekly\tdigest "}) == {"subject": "Your weekly digest"}
    assert cr.clean_match({"sender": "a@example.org", "subject": "Rechnung"}) == {
        "sender": "a@example.org", "subject": "Rechnung"}
    raises(cr.clean_match, {}, contains="one of")
    raises(cr.clean_match, {"sender": "a@x.org", "domain": "x.org"}, contains="one of")
    raises(cr.clean_match, {"domain": "x.org", "subject": "hello"}, contains="one of")
    raises(cr.clean_match, {"sender": "a b@x.org"}, contains="not a sender")
    raises(cr.clean_match, {"domain": "ann@example.org"}, contains="address")
    raises(cr.clean_match, {"domain": "com"}, contains="domain")
    raises(cr.clean_match, {"domain": "ex*ample.org"}, contains="domain")
    raises(cr.clean_match, {"subject": "a"}, contains="at least")
    raises(cr.clean_match, {"subject": "x" * 201}, contains="at most")
    raises(cr.clean_match, {"sender": "a@x.org", "messengers": True}, contains="contact only")
    raises(cr.clean_match, {"regex": ".*"}, contains="unknown")
    raises(cr.clean_match, {"sender": 3}, contains="string")
    raises(cr.clean_match, "a@x.org", contains="object")
    # A rule.
    assert cr.clean_rule({"match": {"sender": "a@x.org"}, "target": "shelf"}) == {
        "match": {"sender": "a@x.org"}, "target": "shelf", "include_protected": False}
    assert cr.clean_rule({"match": {"subject": "promo"}, "target": "bin",
                          "include_protected": True, "note": " the user's  word "})["note"] == \
        "the user's word"
    raises(cr.clean_rule, {"match": {"sender": "a@x.org"}, "target": "desk"}, contains="target")
    raises(cr.clean_rule, {"match": {"sender": "a@x.org"}, "target": "bin",
                           "include_protected": "yes"}, contains="boolean")


def test_sender_domain_subject():
    r = rule({"sender": "news@example.org"})
    assert cr.matches(r, mail("News@Example.org"))
    assert not cr.matches(r, mail("news@example.org.evil.test"))
    assert not cr.matches(r, mail(""))
    d = rule({"domain": "example.org"})
    assert cr.matches(d, mail("a@example.org"))
    assert cr.matches(d, mail("a@mail.example.org"))
    assert not cr.matches(d, mail("a@notexample.org"))
    assert not cr.matches(d, mail("example.org"))
    s = rule({"subject": "Weekly Digest"})
    assert cr.matches(s, mail("x@y.org", "Re: Your weekly   digest #42"))
    assert not cr.matches(s, mail("x@y.org", "Weekly report"))
    # Any script, Unicode case folding.
    assert cr.matches(rule({"subject": "STRASSE"}), mail("x@y.org", "Neue Straße"))
    assert cr.matches(rule({"subject": "ΟΔΌΣ"}), mail("x@y.org", "νέα οδός"))
    assert cr.matches(rule({"subject": "請求書"}), mail("x@y.org", "【重要】請求書のお知らせ"))
    # Fullwidth letters fold to their ASCII under NFKC.
    assert cr.matches(rule({"subject": "sale"}), mail("x@y.org", "ＳＡＬＥ now"))
    # No regular expressions: a dot is a dot.
    assert not cr.matches(rule({"subject": "a.c"}), mail("x@y.org", "abc"))
    both = rule({"sender": "billing@example.org", "subject": "reminder"})
    assert cr.matches(both, mail("billing@example.org", "Payment reminder"))
    assert not cr.matches(both, mail("billing@example.org", "Invoice"))
    assert not cr.matches(both, mail("other@example.org", "Payment reminder"))
    # Several subjects (a mail's own and its thread's): any.
    assert cr.matches(s, {"mail": True, "sender": "x@y.org", "subject": ["Hi", "weekly digest"]})
    # Several senders: any.
    assert cr.matches(r, {"mail": True, "senders": ["x@y.org", "news@example.org"]})


def test_messengers():
    phone = rule({"sender": "+41 79 123 45 67"})
    assert cr.matches(phone, msgr("+41791234567"))
    assert cr.matches(phone, msgr("41791234567@s.whatsapp.net", "whatsapp"))
    # Subject and domain rules never catch a messenger chat.
    assert not cr.matches(rule({"subject": "promo"}),
                          {"channel": "telegram", "mail": False, "sender": "1", "subject": "promo"})
    assert not cr.matches(rule({"domain": "example.org"}), msgr("a@example.org", "whatsapp"))
    assert not cr.matches(rule({"sender": "+41791234567", "subject": "x y"}), msgr("+41791234567"))
    # A contact: their addresses, and messenger chats only with `messengers`.
    owns = lambda cid, channel, sender: cid == "p1" and sender in ("ann@example.org", "+41791234567")
    c = rule({"contact": "p1"})
    assert cr.matches(c, mail("ann@example.org"), owns)
    assert not cr.matches(c, mail("bob@example.org"), owns)
    assert not cr.matches(c, msgr("+41791234567"), owns)
    assert not cr.matches(c, mail("ann@example.org"))  # no owns, no match
    cm = rule({"contact": "p1", "messengers": True})
    assert cr.matches(cm, msgr("+41791234567"), owns)
    assert cr.matches(cm, mail("ann@example.org"), owns)


def test_guard_and_order():
    s = rule({"subject": "promo"})
    assert cr.guarded(s) and cr.guarded(rule({"domain": "x.org"}))
    assert not cr.guarded(rule({"sender": "a@x.org"})) and not cr.guarded(rule({"contact": "p"}))
    f = mail("friend@x.org", "promo for you")
    assert cr.applies(s, f, protected=False)
    assert not cr.applies(s, f, protected=True)
    asked = []
    assert not cr.applies(s, f, protected=lambda: asked.append(1) or True)
    assert asked == [1]
    # Not asked where it does not matter.
    assert cr.applies(rule({"sender": "friend@x.org"}), f, protected=lambda: 1 / 0)
    assert cr.applies(rule({"subject": "promo"}, include=True), f, protected=True)
    # Shelf before Bin, then the older; protection asked once.
    rules = [rule({"subject": "promo"}, "bin", rid="r-00000001", at="2026-01-01T00:00:00Z"),
             rule({"sender": "friend@x.org"}, "bin", rid="r-00000002", at="2026-01-02T00:00:00Z"),
             rule({"domain": "x.org"}, "shelf", include=True, rid="r-00000003",
                  at="2026-01-03T00:00:00Z")]
    calls = []
    hit = cr.first_applying(rules, f, lambda: calls.append(1) or True)
    assert hit["id"] == "r-00000003" and len(calls) == 1, (hit, calls)
    hit = cr.first_applying(rules[:2], f, lambda: False)
    assert hit["id"] == "r-00000001"
    assert cr.first_applying(rules[:1], f, True) is None
    assert cr.first_applying([], f, True) is None


def test_placement():
    r = rule({"sender": "a@x.org"}, "bin", rid="r-0000000a")
    placed = cr.placement(r, at="2026-02-01T00:00:00Z")
    assert placed == {"id": "r-0000000a", "at": "2026-02-01T00:00:00Z", "target": "bin"}
    assert cr.still_placed(placed, "r-0000000a", archived=True, binned=True)
    assert cr.still_placed(placed, None, archived=True, binned=True)
    assert not cr.still_placed(placed, "r-0000000b", archived=True, binned=True)
    assert not cr.still_placed(placed, "r-0000000a", archived=True, binned=False)
    shelf = cr.placement({**r, "target": "shelf"})
    assert cr.still_placed(shelf, None, archived=True, binned=False)
    assert not cr.still_placed(shelf, None, archived=False, binned=False)
    assert not cr.still_placed(shelf, None, archived=True, binned=True)
    assert not cr.still_placed(None, None, archived=True, binned=True)
    assert cr.RESTORE_FLAGS == {"archived": False, "binned": False}
    assert "→ the Bin" in cr.describe(r)
    assert "people included" in cr.describe(rule({"subject": "promo"}, include=True))


def test_store():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sub" / "rules.json"
        store = cr.RulesStore(path)
        assert store.all() == []
        a = store.add(cr.clean_rule({"match": {"sender": "A@x.org"}, "target": "bin"}))
        assert cr.RULE_ID_RE.match(a["id"]) and a["created_at"].endswith("Z")
        again = store.add(cr.clean_rule({"match": {"sender": "a@x.org"}, "target": "bin"}))
        assert again["id"] == a["id"], "the same rule is not stored twice"
        b = store.add(cr.clean_rule({"match": {"subject": "promo"}, "target": "shelf"}))
        assert [r["id"] for r in store.all()] == [a["id"], b["id"]]
        assert store.get(b["id"])["target"] == "shelf"
        # Another store on the same file reads the same (a restart).
        assert [r["id"] for r in cr.RulesStore(path).all()] == [a["id"], b["id"]]
        assert json.loads(path.read_text())["rules"][0]["match"] == {"sender": "a@x.org"}
        assert not list(path.parent.glob("*.tmp")), "no temporary file left behind"
        assert store.remove(a["id"])["id"] == a["id"]
        assert store.remove(a["id"]) is None
        assert [r["id"] for r in store.all()] == [b["id"]]
        # A broken or foreign file is no rules; entries that are no rules are skipped.
        path.write_text("{not json")
        assert store.all() == []
        path.write_text(json.dumps({"rules": [{"id": "x", "match": {}, "target": "bin"},
                                              {"id": "r-0000000c", "match": {"sender": "a@x.org"},
                                               "target": "bin"}]}))
        assert [r["id"] for r in store.all()] == ["r-0000000c"]


def main() -> int:
    for fn in (test_clean, test_sender_domain_subject, test_messengers, test_guard_and_order,
               test_placement, test_store):
        fn()
        print(f"ok  {fn.__name__}")
    print("PASS: chat rules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
