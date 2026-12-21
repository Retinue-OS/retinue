#!/usr/bin/env python3
"""Desk, Shelf and Bin for projects (issue #505): scripts/project_places.py
and the two project sweeps that honour it.

- where a project is, read from the frontmatter it already carries: the
  owner's or an agent's move on the Desk; waiting on someone else, paused,
  done or shelved by the user on the Shelf (with the day it returns); the
  Bin for binned_at;
- the frontmatter reader and writer the dashboard moves projects with
  (a removed key takes its folded lines and list items with it);
- an agent's Bin proposal (flat keys) read back;
- links between projects (superseded_by, wiki links) and the log note a
  shred leaves;
- agent-self-review skips a project the user shelved until its date;
  recurring-projects clears shelved_at on that date, and leaves it before.

    python3 tests/test_project_places.py
"""
import datetime as dt
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import project_places as pp  # noqa: E402

OWNER = "urn:retinue:actor:owner-fixture"
AGENT = "urn:retinue:actor:coach"
OTHER = "urn:retinue:actor:anna-muster"
TODAY = dt.date(2026, 12, 18)

failures: list[str] = []


def check(label, got, want):
    if got == want:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}: got {got!r}, want {want!r}")
        failures.append(label)


def where(**p):
    out = pp.place_of(p, owner=OWNER, agents={AGENT}, today=TODAY)
    return out["place"], out["shelf_reason"], out["until"]


def test_place_of():
    print("place_of")
    check("the owner's move: Desk", where(actor=OWNER), ("desk", None, None))
    check("an agent's move: Desk", where(actor=AGENT), ("desk", None, None))
    check("no actor: Desk", where(), ("desk", None, None))
    check("actor kind", pp.place_of({"actor": AGENT}, owner=OWNER, agents={AGENT},
                                    today=TODAY)["actor_kind"], "agent")
    check("waiting on someone else: Shelf", where(actor=OTHER), ("shelf", "waiting", None))
    check("waiting, expected_by ahead: until that day",
          where(actor=OTHER, expected_by="2027-01-03"), ("shelf", "waiting", "2027-01-03"))
    check("waiting, expected_by today: still waiting",
          where(actor=OTHER, expected_by="2026-12-18"), ("shelf", "waiting", "2026-12-18"))
    check("waiting, expected_by passed: back on the Desk",
          where(actor=OTHER, expected_by="2026-12-17"), ("desk", None, None))
    check("paused: Shelf, until its wake date",
          where(actor=OWNER, paused="true", recurring="monthly", next_due="2027-01-08"),
          ("shelf", "paused", "2027-01-08"))
    check("paused with a lead", where(paused="true", expected_by="2027-03-31", remind_before="1m"),
          ("shelf", "paused", "2027-02-28"))
    check("paused without a date", where(paused="true"), ("shelf", "paused", None))
    check("paused: false is no rest", where(actor=OWNER, paused="false"), ("desk", None, None))
    check("resolved: done", where(actor=AGENT, resolved="true"), ("shelf", "done", None))
    check("status done: done", where(actor=OWNER, status="done"), ("shelf", "done", None))
    check("done wins over paused", where(paused="true", status="done")[1], "done")
    check("binned: Bin", where(actor=OWNER, binned_at="2026-12-01T00:00:00Z")[0], "bin")
    check("binned wins over done", where(status="done", binned_at="x")[0], "bin")

    print("shelved by the user")
    check("shelved, no date: until taken back",
          where(actor=OWNER, shelved_at="2026-12-10T09:00:00Z"), ("shelf", "shelved", None))
    check("shelved an agent's project too",
          where(actor=AGENT, shelved_at="2026-12-10T09:00:00Z"), ("shelf", "shelved", None))
    check("shelved until expected_by",
          where(actor=OWNER, shelved_at="2026-12-10T09:00:00Z", expected_by="2027-01-03"),
          ("shelf", "shelved", "2027-01-03"))
    check("shelved until expected_by less remind_before",
          where(shelved_at="2026-12-10T09:00:00Z", expected_by="2027-01-20", remind_before="2w"),
          ("shelf", "shelved", "2027-01-06"))
    check("shelved until next_due for a cadence",
          where(shelved_at="2026-12-10", recurring="quarterly", next_due="2026-12-31",
                expected_by="2030-01-01"), ("shelf", "shelved", "2026-12-31"))
    check("its date came: back on the Desk",
          where(actor=OWNER, shelved_at="2026-11-01", expected_by="2026-12-18"), ("desk", None, None))
    check("its lead date passed before shelving: waits for the due date",
          where(shelved_at="2026-12-10", expected_by="2027-01-05", remind_before="1m"),
          ("shelf", "shelved", "2027-01-05"))
    check("shelved past every date: until taken back",
          where(shelved_at="2026-12-10", expected_by="2026-12-01"), ("shelf", "shelved", None))
    check("shelved a waiting project: shelved wins",
          where(actor=OTHER, shelved_at="2026-12-10")[1], "shelved")
    check("shelved and its date came, still waiting on someone",
          where(actor=OTHER, shelved_at="2026-11-01", expected_by="2026-12-18"),
          ("shelf", "waiting", "2026-12-18"))


def test_frontmatter():
    print("frontmatter")
    text = ("---\ntype: project\nid: roof\ntitle: \"Fix the roof\"\ncurrent_actor: anna-muster\n"
            "current_next_action: >-\n  Ask for the quote\n  and the date.\ntags:\n  - house\n  - repair\n"
            "paused: false\n---\n\n## Log\n\n- 2026-12-01 — Started.\n")
    fm = pp.read_frontmatter(text)
    check("quoted scalar", fm["title"], "Fix the roof")
    check("folded scalar", fm["current_next_action"], "Ask for the quote and the date.")
    check("block list", fm["tags"], ["house", "repair"])
    check("no frontmatter", pp.read_frontmatter("Just notes\n"), {})
    changed = pp.frontmatter_update(text, {"shelved_at": "2026-12-18T10:00:00Z", "paused": "true",
                                           "current_next_action": None, "tags": None})
    fm2 = pp.read_frontmatter(changed)
    check("a key set in place", fm2["paused"], "true")
    check("a new key added", fm2["shelved_at"], "2026-12-18T10:00:00Z")
    check("a removed folded key takes its lines", "Ask for the quote" in changed, False)
    check("a removed list takes its items", "- house" in changed, False)
    check("the rest untouched", (fm2["title"], fm2["current_actor"]), ("Fix the roof", "anna-muster"))
    check("the body untouched", changed.endswith("## Log\n\n- 2026-12-01 — Started.\n"), True)
    check("removing an absent key changes nothing",
          pp.frontmatter_update(text, {"binned_at": None}), text)
    check("no frontmatter: None", pp.frontmatter_update("x\n", {"a": "b"}), None)
    flush = "---\nid: a\nlinks:\n- one\n- two\ntitle: A\n---\n"
    check("a flush block list goes whole",
          pp.frontmatter_update(flush, {"links": None}), "---\nid: a\ntitle: A\n---\n")
    # yaml_scalar: plain where that reads back as the same text, else quoted.
    for plain in ("2026-12-18T10:00:00Z", "true", "anna-muster", "Folded into mine.", "obsolete"):
        check(f"yaml_scalar plain: {plain}", pp.yaml_scalar(plain), plain)
    check("yaml_scalar ': '", pp.yaml_scalar("Replaced: see mine"), '"Replaced: see mine"')
    check("yaml_scalar ' #'", pp.yaml_scalar("see #3"), '"see #3"')
    check("yaml_scalar leading quote", pp.yaml_scalar('"x" it said'), "'\"x\" it said'")
    check("yaml_scalar both quotes", pp.yaml_scalar("it's \"x\": y"), '"it\'s \\"x\\": y"')
    check("yaml_scalar leading indicator", pp.yaml_scalar("[draft]"), '"[draft]"')
    check("yaml_scalar empty", pp.yaml_scalar(""), '""')
    for value in ("Replaced: see mine", "[draft]", '"x" it said', "a: b #c"):
        written = pp.frontmatter_update("---\nid: a\n---\n", {"note": pp.yaml_scalar(value)})
        check(f"yaml_scalar reads back: {value}", pp.read_frontmatter(written)["note"], value)
    check("actor_iri: slug", pp.actor_iri("anna-muster"), OTHER)
    check("actor_iri: IRI kept", pp.actor_iri(AGENT), AGENT)
    check("actor_iri: empty", pp.actor_iri(""), None)
    check("place_fields", pp.place_fields({"current_actor": "coach", "paused": "true", "tags": []})["actor"],
          AGENT)


def test_bin_proposal():
    print("bin proposals")
    check("none", pp.bin_proposal({}), None)
    check("false is none", pp.bin_proposal({"bin_proposed": "false"}), None)
    check("superseded, with successor",
          pp.bin_proposal({"bin_proposed": "superseded", "superseded_by": "[[roof-2027]]",
                           "bin_proposed_note": "Merged.", "bin_proposed_at": "2026-12-18",
                           "bin_proposed_by": "ara"}),
          {"reason": "superseded", "superseded_by": "[[roof-2027]]", "note": "Merged.",
           "at": "2026-12-18", "by": "ara"})
    check("an unknown reason reads as obsolete",
          pp.bin_proposal({"bin_proposed": "moot"})["reason"], "obsolete")


def test_links():
    print("links and the shred note")
    names = pp.project_names("urn:retinue:project:project-roof", "notes/projects/project-roof.md")
    check("names of a file project", names, {"project-roof"})
    names2 = pp.project_names("urn:retinue:project:roof", "ops/projects/roof/overview.md")
    check("names of a directory project", names2, {"roof"})
    check("link_name strips wiki, alias, path and .md",
          pp.link_name("[[projects/Project-Roof.md|the roof]]"), "project-roof")
    a = "---\nid: b\nsuperseded_by: project-roof\n---\nSee [[other]].\n"
    b = "---\nid: c\n---\nFollows on [[project-roof|the roof]].\n"
    c = "---\nid: d\n---\nNothing here, [[roof]] is another note.\n"
    check("superseded_by", pp.links_to(a, names), ["superseded_by"])
    check("wiki link", pp.links_to(b, names), ["link"])
    check("no link", pp.links_to(c, names), [])
    check("a log section gets the note at its end",
          pp.append_log_note("# X\n\n## Log\n\n- one\n\n## Next\n\nx\n", "- two"),
          "# X\n\n## Log\n\n- one\n- two\n\n## Next\n\nx\n")
    check("no log section: one is added",
          pp.append_log_note("Body\n", "- two"), "Body\n\n## Log\n\n- two\n")


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_agent_self_review(tmp: Path):
    print("agent-self-review")
    os.environ["CHAMBERS_ROOT"] = str(tmp)
    asr = load("asr_under_test", "agent-self-review.py")
    asr.CHAMBERS_ROOT = tmp
    (tmp / "ops").mkdir(parents=True, exist_ok=True)

    def row(name, fm):
        (tmp / "ops" / f"{name}.md").write_text(f"---\ntype: project\nid: {name}\ncurrent_actor: coach\n{fm}---\n")
        return {"g": f"file:ops/{name}.md", "project": f"urn:retinue:project:{name}"}
    check("an agent's project is swept", asr.keep_row(row("live", ""), TODAY), True)
    check("one the user shelved is not",
          asr.keep_row(row("shelved", "shelved_at: 2026-12-10T08:00:00Z\n"), TODAY), False)
    check("until its date brings it back",
          asr.keep_row(row("back", "shelved_at: 2026-12-10\nexpected_by: 2026-12-18\n"), TODAY), True)
    check("a binned one is not (whatever the converter mapped)",
          asr.keep_row(row("binned", "binned_at: 2026-12-10\n"), TODAY), False)
    check("an unreadable file is kept", asr.keep_row({"g": "file:ops/missing.md"}, TODAY), True)
    # The store does not filter shelved projects out: one whose date has come
    # is reviewed before recurring-projects clears its shelved_at.
    check("the store leaves shelved projects to the file", "kb:shelvedAt" in asr.QUERY, False)
    check("the store filters binned ones", "kb:binnedAt" in asr.QUERY, True)
    # The graph base is the configured one, not a hardcoded "file:".
    asr.GRAPH_BASE = "https://example.org/graph/"
    check("a configured graph base is read",
          asr.keep_row({"g": "https://example.org/graph/ops/shelved.md"}, TODAY), False)
    check("a graph outside it is kept (the store's filters apply)",
          asr.keep_row({"g": "file:ops/shelved.md"}, TODAY), True)
    asr.GRAPH_BASE = "file:"


def test_recurring_projects(tmp: Path):
    print("recurring-projects")
    os.environ["CHAMBERS_ROOT"] = str(tmp)
    rp = load("rp_under_test", "recurring-projects.py")
    rp.CHAMBERS_ROOT = tmp
    proj = tmp / "ops"
    proj.mkdir(parents=True, exist_ok=True)
    due = proj / "due.md"
    early = proj / "early.md"
    due.write_text("---\ntype: project\nid: due\ncurrent_actor: coach\nshelved_at: 2026-12-01T08:00:00Z\n"
                   "expected_by: 2026-12-18\n---\nBody\n")
    early.write_text("---\ntype: project\nid: early\nshelved_at: 2026-12-01\nexpected_by: 2027-01-03\n---\n")
    rows = [{"project": "urn:retinue:project:due", "g": "file:ops/due.md", "expectedBy": "2026-12-18"},
            {"project": "urn:retinue:project:early", "g": "file:ops/early.md", "expectedBy": "2027-01-03"}]
    rp.query = lambda q: rows
    pushed = []
    rp.push_conversation = lambda *a, **k: pushed.append(a) or True
    rp.attention_cli.spheres = lambda: None
    sys.argv = ["recurring-projects.py", "--today", "2026-12-18"]
    rp.main()
    check("on its date shelved_at is cleared", "shelved_at" in due.read_text(), False)
    check("nothing else changes", due.read_text(),
          "---\ntype: project\nid: due\ncurrent_actor: coach\nexpected_by: 2026-12-18\n---\nBody\n")
    check("before its date it stays", "shelved_at: 2026-12-01" in early.read_text(), True)
    check("no reminder thread for a shelved project", pushed, [])
    q = rp.build_query(TODAY)
    check("the gate also finds shelved projects", "kb:shelvedAt" in q, True)
    # A paused project woken also ends a shelving made meanwhile.
    paused = proj / "paused.md"
    paused.write_text("---\ntype: project\nid: paused\npaused: true\nshelved_at: 2026-12-01\n"
                      "expected_by: 2026-12-18\n---\n")
    rp.query = lambda q: [{"project": "urn:retinue:project:paused", "g": "file:ops/paused.md"}]
    rp.main()
    text = paused.read_text()
    check("a paused project wakes as before", "paused: false" in text, True)
    check("and its shelving ends with it", "shelved_at" in text, False)
    check("its reminder thread opens", len(pushed), 1)


def main():
    test_place_of()
    test_frontmatter()
    test_bin_proposal()
    test_links()
    with tempfile.TemporaryDirectory() as tmp:
        test_agent_self_review(Path(tmp) / "a")
        test_recurring_projects(Path(tmp) / "r")
    if failures:
        print(f"\n{len(failures)} check(s) failed: {', '.join(failures)}")
        return 1
    print("\nall project-places checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
