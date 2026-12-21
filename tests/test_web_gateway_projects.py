#!/usr/bin/env python3
"""Focused checks for the web gateway's project pages and edit-conversations.

Covers the pure logic behind the new endpoints without running an HTTP server
or a SPARQL store: project-URI -> source-file resolution (including the path
guards), the optimistic-concurrency file write, conversation kind/project
storage and list filtering, the project context injected into Ara's engage
prompt, and the RETINUE_OWNER_ACTOR-driven mine/waiting split _fetch_projects()
feeds the dashboard's projects card.

    python3 tests/test_web_gateway_projects.py
"""
import hashlib
import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_gateway(tmp: Path):
    """Load scripts/web-gateway.py with sandboxed state/data directories."""
    os.environ["CONVERSATIONS_DIR"] = str(tmp / "convs")
    os.environ["CONVERSATION_DIR"] = str(tmp / "convlog")
    os.environ["CHAMBERS_DIR"] = str(tmp / "chambers")
    os.environ["WEB_GATEWAY_STATE"] = str(tmp / "state.json")
    (tmp / "chambers").mkdir(parents=True, exist_ok=True)
    # markdown_it is present in the runtime image but not necessarily where the
    # tests run; the module only uses it for the per-day log pages.
    if "markdown_it" not in sys.modules:
        try:
            import markdown_it  # noqa: F401
        except ImportError:
            stub = types.ModuleType("markdown_it")
            stub.MarkdownIt = object
            sys.modules["markdown_it"] = stub
    sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(
        "web_gateway_under_test", SCRIPTS_DIR / "web-gateway.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_resolve_project_source(wg, chambers: Path):
    proj = chambers / "ops" / "projects" / "roof.md"
    proj.parent.mkdir(parents=True, exist_ok=True)
    proj.write_text("---\nid: roof\ntitle: Fix the roof\n---\nBody\n")

    calls = []

    def fake_bindings(query):
        calls.append(query)
        return [{"g": {"value": "file:ops/projects/roof.md"},
                 "title": {"value": "Fix the roof"}}]

    wg._sparql_bindings = fake_bindings
    rel, full, title = wg._resolve_project_source("urn:retinue:project:roof")
    assert rel == "ops/projects/roof.md", rel
    assert full == proj.resolve(), full
    assert title == "Fix the roof", title
    assert "<urn:retinue:project:roof>" in calls[0]

    # Malformed ids never reach the store (also the SPARQL injection guard).
    for bad in ("", "no-scheme", "urn:retinue:project:x> } ",
                "urn:retinue:evil>", "urn:sp ace", "x" * 600):
        calls.clear()
        assert wg._resolve_project_source(bad) is None, bad
        assert not calls, f"store queried for malformed id {bad!r}"

    # A graph outside the chambers base URI is not a file we may touch.
    wg._sparql_bindings = lambda q: [{"g": {"value": "https://elsewhere/x.md"}}]
    assert wg._resolve_project_source("urn:retinue:project:roof") is None

    # Path traversal via a hostile graph name must be contained.
    wg._sparql_bindings = lambda q: [{"g": {"value": "file:../../etc/passwd"}}]
    assert wg._resolve_project_source("urn:retinue:project:roof") is None

    # Unknown project: no bindings.
    wg._sparql_bindings = lambda q: []
    assert wg._resolve_project_source("urn:retinue:project:ghost") is None
    print("ok: resolve_project_source")


def test_item_payload_and_write(wg, chambers: Path):
    proj = chambers / "ops" / "projects" / "roof.md"
    original = proj.read_text()
    wg._sparql_bindings = lambda q: [{"g": {"value": "file:ops/projects/roof.md"},
                                      "title": {"value": "Fix the roof"}}]
    # Committing is exercised only as "does not blow up" — the temp chamber is
    # not a git repo, and failure there is by design non-fatal.
    item = wg._project_item_payload("urn:retinue:project:roof")
    assert item["markdown"] == original
    assert item["path"] == "ops/projects/roof.md"
    assert item["sha256"] == hashlib.sha256(original.encode()).hexdigest()

    # Stale base_sha -> 409 carrying the current state, file untouched.
    status, body = wg._write_project_file(
        "urn:retinue:project:roof", "new content\n", base_sha="0" * 64)
    assert status == 409, (status, body)
    assert body["markdown"] == original
    assert proj.read_text() == original

    # Matching base_sha -> the write lands.
    status, body = wg._write_project_file(
        "urn:retinue:project:roof", "---\nid: roof\n---\nNew body\n",
        base_sha=item["sha256"])
    assert status == 200, (status, body)
    assert proj.read_text() == "---\nid: roof\n---\nNew body\n"
    assert body["sha256"] == hashlib.sha256(proj.read_bytes()).hexdigest()

    # No base_sha -> unconditional write (used after a deliberate overwrite).
    status, _ = wg._write_project_file("urn:retinue:project:roof", original, None)
    assert status == 200
    assert proj.read_text() == original

    # Oversized content is rejected before touching the file.
    status, _ = wg._write_project_file(
        "urn:retinue:project:roof", "x" * (wg.MAX_PROJECT_FILE_BYTES + 1), None)
    assert status == 413
    assert proj.read_text() == original

    wg._sparql_bindings = lambda q: []
    status, _ = wg._write_project_file("urn:retinue:project:ghost", "x", None)
    assert status == 404
    print("ok: item payload + optimistic write")


def test_conversation_kinds(wg):
    chat = wg._new_conv("user", "Web", None, "user", "hello there")
    edit = wg._new_conv("user", "Web", "Edit: Roof", "user", "mark it paused",
                        kind="edit", project="urn:retinue:project:roof",
                        project_title="Fix the roof")
    linked = wg._new_conv("user", "Web", None, "user", "let's discuss the roof",
                          project="urn:retinue:project:roof",
                          project_title="Fix the roof")

    # Default listing: edit threads are invisible.
    ids = {c["id"] for c in wg._list_convs()}
    assert chat["id"] in ids and linked["id"] in ids and edit["id"] not in ids

    # kind=edit shows only them; kind=all shows everything.
    ids = {c["id"] for c in wg._list_convs("active", "edit")}
    assert ids == {edit["id"]}
    ids = {c["id"] for c in wg._list_convs("active", "all")}
    assert {chat["id"], edit["id"], linked["id"]} <= ids

    # The project filter collects a project's threads across kinds.
    ids = {c["id"] for c in wg._list_convs("active", "all", "urn:retinue:project:roof")}
    assert ids == {edit["id"], linked["id"]}

    # Summaries carry the marker; threads from before this feature (no "kind"
    # key at all) must read as plain chats.
    summary = wg._conv_summary(edit)
    assert summary["kind"] == "edit"
    assert summary["project_title"] == "Fix the roof"
    legacy = dict(chat)
    legacy.pop("kind", None)
    assert wg._conv_summary(legacy)["kind"] == "chat"
    print("ok: conversation kinds + filtering")


def test_engage_prompt_context(wg, chambers: Path):
    wg._sparql_bindings = lambda q: [{"g": {"value": "file:ops/projects/roof.md"},
                                      "title": {"value": "Fix the roof"}}]
    edit = wg._new_conv("user", "Web", "Edit: Roof", "user", "mark it paused",
                        kind="edit", project="urn:retinue:project:roof",
                        project_title="Fix the roof")
    prompt = wg._conv_engage_prompt(edit, fresh=False)
    assert "Fix the roof" in prompt
    assert "ops/projects/roof.md" in prompt
    assert "quick edit command" in prompt
    assert "mark it paused" in prompt

    chat = wg._new_conv("user", "Web", None, "user", "just chatting")
    prompt = wg._conv_engage_prompt(chat, fresh=False)
    assert "quick edit command" not in prompt and "[Context:" not in prompt

    # Life store down: the note degrades to title+id instead of failing the turn.
    def boom(q):
        raise OSError("store down")
    wg._sparql_bindings = boom
    prompt = wg._conv_engage_prompt(edit, fresh=False)
    assert "Fix the roof" in prompt and "source file" not in prompt
    print("ok: engage prompt context")


def test_fetch_projects_owner_binding(tmp: Path):
    """RETINUE_OWNER_ACTOR (PR #224 review, finding 3) drives _fetch_projects()'s
    mine/waiting split for the dashboard's projects card -- previously untested:
    tests/test_project_vocabulary.py only compares the module's vocabulary
    constants and never calls _fetch_projects() or sets this variable.

    `_OWNER_ACTOR` is read once at import time (`os.environ.get(...)` at module
    scope), so each case here loads its own fresh copy of the module -- same
    sandboxing recipe as `_load_gateway` -- with the owner variable set, or
    deliberately absent, *before* the module executes, matching how the real
    process boots.
    """
    def bindings(owner: str, other: str) -> list[dict]:
        return [
            {"p": {"value": "urn:retinue:project:mine"},
             "title": {"value": "Mine"},
             "actor": {"value": owner}},
            {"p": {"value": "urn:retinue:project:theirs"},
             "title": {"value": "Theirs"},
             "actor": {"value": other}},
        ]

    owner = "urn:retinue:actor:owner-fixture"
    someone_else = "urn:retinue:actor:someone-else"

    # Explicit owner set: the project whose currentActor matches lands in
    # "mine", the other in "waiting on <them>".
    os.environ["RETINUE_OWNER_ACTOR"] = owner
    try:
        wg = _load_gateway(tmp / "explicit")
    finally:
        os.environ.pop("RETINUE_OWNER_ACTOR", None)  # never leak into the next load
    assert wg._OWNER_ACTOR == owner, wg._OWNER_ACTOR
    wg._sparql_bindings = lambda q: bindings(owner, someone_else)
    result = wg._fetch_projects()
    assert [i["id"] for i in result["mine"]] == ["urn:retinue:project:mine"], result["mine"]
    assert [i["id"] for i in result["waiting"]] == ["urn:retinue:project:theirs"], result["waiting"]
    assert result["waiting"][0]["waitingOn"] == "Someone Else", result["waiting"]

    # Variable unset: fails safe into "everything is waiting on someone else",
    # per .env.example's own documented contract. The two bindings are
    # unchanged from above -- one of them is even the *same* actor string the
    # explicit-owner case above just matched on -- so this also pins that only
    # an explicit RETINUE_OWNER_ACTOR match ever populates "mine", never the
    # module's own internal fallback constant leaking a false positive.
    wg2 = _load_gateway(tmp / "unset")
    assert wg2._OWNER_ACTOR == "urn:retinue:actor:owner", wg2._OWNER_ACTOR
    wg2._sparql_bindings = lambda q: bindings(owner, someone_else)
    result2 = wg2._fetch_projects()
    assert result2["mine"] == [], result2["mine"]
    assert {i["id"] for i in result2["waiting"]} == {
        "urn:retinue:project:mine", "urn:retinue:project:theirs"}, result2["waiting"]
    print("ok: fetch_projects owner binding (explicit match + unset fail-safe)")


def test_projects_query_reads_source_graph_only(wg):
    """Every project field comes from the graph holding the project's rdf:type
    triple -- its converted frontmatter file. The gateway's own attention emit
    (_generated/attention/items.nt) states currentActor for the same project
    IRI; read back unscoped, it handed a project a second actor, and the
    humanized label it carries (the owner's name) fed itself back as the actor on every
    emit. Checked structurally, as the CI has no SPARQL engine: the type
    triple and every OPTIONAL sit inside one GRAPH block."""
    q = wg._PROJECTS_SPARQL
    start = q.index("GRAPH ?g {")
    depth, i = 0, q.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(q[i], 0)
        if depth == 0:
            break
        i += 1
    inside, outside = q[start:i + 1], q[:start] + q[i + 1:]
    assert "rdf:type k:Project" in inside, inside
    assert inside.count("OPTIONAL") == q.count("OPTIONAL") > 0, q
    assert "OPTIONAL" not in outside and "k:currentActor" not in outside, outside
    print("ok: projects query reads the source graph only")


def test_project_bin(wg, chambers: Path):
    """Issue #505: a project is binned and restored through its frontmatter
    (indexed as kb:binnedAt, off every list and sweep), and shredded by
    deleting its file — its content stays in the chamber's git history."""
    set_ = wg._frontmatter_set
    assert set_("---\nid: a\n---\nBody\n", "binned_at", "2026-12-01T00:00:00Z") == \
        "---\nid: a\nbinned_at: 2026-12-01T00:00:00Z\n---\nBody\n"
    assert set_("---\nid: a\nbinned_at: x\n---\nBody\n", "binned_at", None) == "---\nid: a\n---\nBody\n"
    assert set_("No frontmatter\n", "binned_at", "x") is None

    proj = chambers / "ops" / "projects" / "shed.md"
    proj.write_text("---\nid: shed\ntitle: Paint the shed\n---\nNotes\n")
    wg._sparql_bindings = lambda q: [{"g": {"value": "file:ops/projects/shed.md"},
                                      "title": {"value": "Paint the shed"}}]
    status, body = wg._project_place("urn:retinue:project:shed", "bin")
    assert status == 200 and body["binned_at"] and body["shred_at"], (status, body)
    assert f"binned_at: {body['binned_at']}" in proj.read_text(), proj.read_text()
    status, body = wg._project_place("urn:retinue:project:shed", "unbin")
    assert status == 200 and body["binned_at"] is None, body
    assert "binned_at" not in proj.read_text()
    # Only a project in the Bin is shredded — by the file's own word.
    status, body = wg._project_place("urn:retinue:project:shed", "shred")
    assert status == 409 and "not in the Bin" in body["error"], (status, body)
    assert proj.exists()
    # The Shredder over a store that still reads the old Bin (it lags the
    # file by seconds): a project restored since stays, and one binned anew
    # waits out its own grace period, counted from the file's stamp.
    from datetime import datetime, timedelta, timezone
    long_ago = "2020-01-01T00:00:00Z"
    real_binned, wg._binned_projects = wg._binned_projects, lambda: [
        {"id": "urn:retinue:project:shed", "binned_at": long_ago,
         "shred_at": wg._bin_shred_at(long_ago)}]
    real_convs = wg.CONVERSATIONS_DIR
    wg.CONVERSATIONS_DIR = chambers / "no-convs"
    try:
        assert "urn:retinue:project:shed" not in wg._bin_shred_due(), "restored: not shredded"
        assert proj.exists()
        status, body = wg._project_place("urn:retinue:project:shed", "bin")
        assert status == 200
        assert "urn:retinue:project:shed" not in wg._bin_shred_due(), "binned anew: not due yet"
        assert proj.exists()
        later = datetime.now(timezone.utc) + timedelta(days=wg.CHAT_BIN_DAYS + 1)
        assert "urn:retinue:project:shed" in wg._bin_shred_due(later), "its own days over"
        assert not proj.exists()
    finally:
        wg._binned_projects, wg.CONVERSATIONS_DIR = real_binned, real_convs
    proj.write_text("---\nid: shed\ntitle: Paint the shed\nbinned_at: 2026-12-01T00:00:00Z\n---\nNotes\n")
    status, body = wg._project_place("urn:retinue:project:shed", "shred")
    assert status == 200 and body == {"id": "urn:retinue:project:shed",
                                      "shredded": True, "history": True}, body
    assert not proj.exists()
    wg._sparql_bindings = lambda q: []
    status, _ = wg._project_place("urn:retinue:project:ghost", "bin")
    assert status == 404

    # The store: binned projects are off the list, the Shredder finds them.
    assert "k:binnedAt" in wg._PROJECTS_SPARQL and "FILTER NOT EXISTS" in wg._PROJECTS_SPARQL
    wg._sparql_bindings = lambda q: [{"p": {"value": "urn:retinue:project:old"},
                                      "binned": {"value": "2026-11-01T00:00:00Z"}}]
    binned = wg._binned_projects()
    assert binned and binned[0]["id"] == "urn:retinue:project:old" and binned[0]["shred_at"], binned
    for script in ("agent-self-review.py", "recurring-projects.py"):
        text = (SCRIPTS_DIR / script).read_text()
        assert "binnedAt" in text, f"{script} sweeps binned projects"
    sys.path.insert(0, str(SCRIPTS_DIR))
    import md2ttl  # noqa: E402
    assert md2ttl.SCALAR_FIELDS.get("binned_at", (None,))[0] == "binnedAt"
    print("ok: project Bin (bin, restore, shred, store and sweeps)")


def test_project_places(wg, chambers: Path):
    """Issue #505: Desk, Shelf and Bin for projects. GET /projects keeps the
    card's shape and adds each item's place; ?shelf=1 and ?bin=1 add the
    lists the card leaves out; POST /projects/place shelves and takes back,
    answers an agent's Bin proposal, undoes; a shred notes the projects that
    link to the shredded one."""
    owner = "urn:retinue:actor:owner-fixture"
    wg._OWNER_ACTOR, wg._OWNER_ACTOR_SET = owner, True
    wg._ai_agents_cache.update(at=0.0, agents=None)
    root = chambers / "pl" / "projects"
    root.mkdir(parents=True, exist_ok=True)
    files = {
        "mine": "current_actor: owner-fixture\n",
        "agent": "current_actor: coach\n",
        "shelved": "current_actor: owner-fixture\nshelved_at: 2026-12-01T08:00:00Z\n",
        "waiting": "current_actor: anna-muster\nexpected_by: 2099-01-03\n",
        "late": "current_actor: anna-muster\nexpected_by: 2000-01-03\n",
        "paused": "current_actor: owner-fixture\npaused: true\nrecurring: monthly\nnext_due: 2099-02-01\n",
        "done": "current_actor: owner-fixture\nstatus: done\n",
        "binned": "current_actor: owner-fixture\nbinned_at: 2026-12-02T08:00:00Z\n",
        "proposed": ("current_actor: coach\nbin_proposed: superseded\nsuperseded_by: mine\n"
                    "bin_proposed_note: Folded into mine.\nbin_proposed_by: coach\n"),
    }
    for name, fm in files.items():
        (root / f"{name}.md").write_text(f"---\ntype: project\nid: {name}\ntitle: {name.title()}\n{fm}---\nNotes\n")
    graph = lambda name: {"value": f"file:pl/projects/{name}.md"}  # noqa: E731
    pid = lambda name: f"urn:retinue:project:{name}"  # noqa: E731
    # What the store says: the card's query (no paused/done/binned, as its
    # filters drop them), every project, the AI agents, one project's graph.
    actors = {"mine": owner, "agent": "urn:retinue:actor:coach", "shelved": owner,
              "waiting": "urn:retinue:actor:anna-muster", "late": "urn:retinue:actor:anna-muster",
              "paused": owner, "done": owner, "binned": owner, "proposed": "urn:retinue:actor:coach"}
    card_rows = ["mine", "agent", "shelved", "waiting", "late", "proposed"]

    def row(name):
        return {"p": {"value": pid(name)}, "g": graph(name), "title": {"value": name.title()},
                "actor": {"value": actors[name]}}

    def store(q):
        if "k:AiAgent" in q:
            return [{"a": {"value": "urn:retinue:actor:coach"}}]
        if "LIMIT 1" in q:  # _resolve_project_source
            name = q.split("urn:retinue:project:", 1)[1].split(">", 1)[0]
            return [{"g": graph(name), "title": {"value": name.title()}}] if (root / f"{name}.md").exists() else []
        if "?importance" in q:  # the card's query
            return [row(n) for n in card_rows if (root / f"{n}.md").exists()]
        return [row(n) for n in files if (root / f"{n}.md").exists()]
    wg._sparql_bindings = store

    # The card: the same two lists as ever, each item with its place added.
    plain = wg._fetch_projects()
    card = wg._fetch_projects(places=True)
    assert set(card) == {"generated", "mine", "waiting"}, card.keys()
    strip = lambda items: [{k: v for k, v in i.items() if k in ("id", "title", "next", "expected", "waitingOn", "since")} for i in items]  # noqa: E731
    assert strip(card["mine"]) == plain["mine"] and strip(card["waiting"]) == plain["waiting"], (card, plain)
    places = {i["id"].rsplit(":", 1)[1]: (i["place"], i["shelf_reason"])
              for g in ("mine", "waiting") for i in card[g]}
    assert places == {"mine": ("desk", None), "agent": ("desk", None), "shelved": ("shelf", "shelved"),
                      "waiting": ("shelf", "waiting"), "late": ("desk", None),
                      "proposed": ("desk", None)}, places
    waiting = next(i for i in card["waiting"] if i["id"] == pid("waiting"))
    assert waiting["until"] == "2099-01-03" and waiting["waitingOn"] == "Anna Muster", waiting
    proposed = next(i for i in card["waiting"] if i["id"] == pid("proposed"))
    assert proposed["bin_proposal"] == {"reason": "superseded", "superseded_by": "mine",
                                        "note": "Folded into mine.", "by": "coach"}, proposed
    # A places failure never costs the card its lists.
    real = wg._fetch_projects_places
    wg._fetch_projects_places = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    assert strip(wg._fetch_projects(places=True)["mine"]) == plain["mine"]
    wg._fetch_projects_places = real

    # The full page: the rest of the Shelf, and the Bin, only when asked.
    full = wg._fetch_projects(places=True, shelf=True, bin_=True)
    assert [(i["id"].rsplit(":", 1)[1], i["shelf_reason"]) for i in full["shelf"]] == \
        [("done", "done"), ("paused", "paused")], full["shelf"]
    assert next(i for i in full["shelf"] if i["id"] == pid("paused"))["until"] == "2099-02-01"
    assert [i["id"] for i in full["bin"]] == [pid("binned")], full["bin"]
    assert full["bin"][0]["binned_at"] and full["bin"][0]["shred_at"], full["bin"]
    assert "bin" not in wg._fetch_projects(places=True, shelf=True)

    # Shelve and back to the Desk, each with its Undo.
    status, body = wg._project_place(pid("mine"), "shelve")
    assert status == 200 and body["place"] == "shelf" and body["shelf_reason"] == "shelved", body
    assert body["previous"] == {"shelved_at": None, "binned_at": None}, body
    assert "shelved_at: " in (root / "mine.md").read_text()
    status, body = wg._project_place(pid("mine"), "undo", body["previous"])
    assert status == 200 and body["place"] == "desk", body
    assert "shelved_at" not in (root / "mine.md").read_text()
    status, body = wg._project_place(pid("shelved"), "desk")
    assert status == 200 and body["place"] == "desk", body
    assert "shelved_at" not in (root / "shelved.md").read_text()
    # Back to the Desk ends a rest, reopens a done project, makes a waiting
    # one the owner's move.
    status, body = wg._project_place(pid("paused"), "desk")
    assert status == 200 and body["place"] == "desk" and "paused: false" in (root / "paused.md").read_text(), body
    status, body = wg._project_place(pid("done"), "desk")
    assert status == 200 and body["place"] == "desk" and "status: active" in (root / "done.md").read_text(), body
    status, body = wg._project_place(pid("waiting"), "desk")
    assert status == 200 and body["place"] == "desk", body
    assert "current_actor: owner-fixture" in (root / "waiting.md").read_text()
    assert body["previous"]["current_actor"] == "anna-muster", body
    # Who the agents are unknown (the store down): no actor is rewritten.
    cache = dict(wg._ai_agents_cache)
    wg._ai_agents_cache.update(at=0.0, agents=None)
    real_store, wg._sparql_bindings = wg._sparql_bindings, lambda q: (_ for _ in ()).throw(OSError("down")) \
        if "k:AiAgent" in q else real_store(q)
    (root / "quote.md").write_text("---\ntype: project\nid: quote\ncurrent_actor: coach\n---\n")
    status, body = wg._project_place(pid("quote"), "desk")
    assert status == 503 and "current_actor: coach" in (root / "quote.md").read_text(), (status, body)
    (root / "quote.md").unlink()
    wg._sparql_bindings = real_store
    wg._ai_agents_cache.update(cache)
    wg._OWNER_ACTOR_SET = False
    status, body = wg._project_place(pid("late"), "shelve")
    assert status == 200
    (root / "late.md").write_text((root / "late.md").read_text().replace("2000-01-03", "2099-01-01"))
    status, body = wg._project_place(pid("late"), "desk")
    assert status == 409 and "RETINUE_OWNER_ACTOR" in body["error"], (status, body)
    wg._OWNER_ACTOR_SET = True
    # Undo writes only place fields, one line each.
    assert wg._project_place(pid("mine"), "undo", {"title": "x"})[0] == 400
    assert wg._project_place(pid("mine"), "undo", {"status": "a\nb: c"})[0] == 400
    assert wg._project_place(pid("mine"), "undo", None)[0] == 400
    # Plain one-line scalars only: no line break of any kind, no control
    # character, no YAML block scalar.
    before = (root / "mine.md").read_text()
    for bad in ("a\u2028b: c", "a\x85b: c", "a\x0bb", "a\x0cb", "a\x1eb", "a\u2029b",
                "active\r", "x\x00", "| bin", "> active", "  |", "a\tb"):
        status, body = wg._project_place(pid("mine"), "undo", {"status": bad})
        assert status == 400, (bad, status, body)
    assert (root / "mine.md").read_text() == before, "nothing written"
    assert wg._project_place(pid("mine"), "undo", {"status": "active"})[0] == 200

    # An agent's Bin proposal: Keep drops it; Bin settles it (Undo restores it).
    status, body = wg._project_place(pid("proposed"), "keep")
    assert status == 200 and "bin_proposal" not in body, body
    text = (root / "proposed.md").read_text()
    assert "bin_proposed" not in text and "superseded_by: mine" in text, text
    (root / "proposed.md").write_text(text.replace("---\nNotes", "bin_proposed: obsolete\n---\nNotes"))
    status, body = wg._project_place(pid("proposed"), "bin")
    assert status == 200 and body["place"] == "bin" and body["previous"]["bin_proposed"] == "obsolete", body
    assert "bin_proposed" not in (root / "proposed.md").read_text()
    status, body = wg._project_place(pid("proposed"), "undo", body["previous"])
    assert status == 200 and body["place"] == "desk" and body["bin_proposal"]["reason"] == "obsolete", body
    # A value that was quoted in the file goes back quoted: `previous` is
    # read with its quotes stripped, and a note with ": " in it written bare
    # would be a mapping, not a note.
    text = (root / "proposed.md").read_text()
    (root / "proposed.md").write_text(text.replace(
        "---\nNotes", 'bin_proposed_note: "Replaced: see mine"\n---\nNotes'))
    status, body = wg._project_place(pid("proposed"), "bin")
    assert status == 200 and body["previous"]["bin_proposed_note"] == "Replaced: see mine", body
    status, body = wg._project_place(pid("proposed"), "undo", body["previous"])
    assert status == 200, body
    text = (root / "proposed.md").read_text()
    assert 'bin_proposed_note: "Replaced: see mine"' in text, text
    try:
        import yaml  # noqa: PLC0415 — only to read it as a YAML parser would
    except ImportError:
        yaml = None
    if yaml is not None:
        fm = yaml.safe_load(text.split("---\n")[1])
        assert fm["bin_proposed_note"] == "Replaced: see mine", fm

    # The item payload carries the place for the project page.
    item = wg._project_item_payload(pid("waiting"))
    assert item["place"]["place"] == "desk", item["place"]
    item = wg._project_item_payload(pid("paused"))
    assert item["place"] == {"place": "desk", "shelf_reason": None, "until": None, "actor_kind": "owner"}, item

    # A shred notes every project that links to the shredded one.
    (root / "agent.md").write_text("---\ntype: project\nid: agent\nsuperseded_by: binned\n---\nNotes\n")
    (root / "done.md").write_text("---\ntype: project\nid: done\n---\nSee [[binned|the old one]].\n\n## Log\n\n- one\n")
    # A delete that fails notes nothing: the notes are written only once
    # the file is gone.
    agent_before = (root / "agent.md").read_text()
    real_unlink = Path.unlink

    def failing_unlink(self, *a, **k):
        if self.name == "binned.md":
            raise OSError("read-only file system")
        return real_unlink(self, *a, **k)

    Path.unlink = failing_unlink
    try:
        status, body = wg._project_place(pid("binned"), "shred")
    finally:
        Path.unlink = real_unlink
    assert status == 500, (status, body)
    assert (root / "agent.md").read_text() == agent_before, "no note before the file is gone"
    # The notes go through the editor's own write (its sha guard and commit).
    writes = []
    real_write = wg._write_project_file
    wg._write_project_file = lambda p_, c_, sha_: writes.append((p_, sha_)) or real_write(p_, c_, sha_)
    try:
        status, body = wg._project_place(pid("binned"), "shred")
    finally:
        wg._write_project_file = real_write
    assert {p_ for p_, _sha in writes} == {pid("agent"), pid("done")}, writes
    assert all(sha_ for _p, sha_ in writes), "written against the sha read"
    assert status == 200 and sorted(body["noted"]) == ["pl/projects/agent.md", "pl/projects/done.md"], body
    agent_text = (root / "agent.md").read_text()
    assert "## Log" in agent_text and "`binned` (Binned)" in agent_text and "`superseded_by`" in agent_text, agent_text
    assert "git history" in agent_text, agent_text
    done_text = (root / "done.md").read_text()
    assert done_text.index("- one") < done_text.index("was shredded"), done_text
    assert "mine.md" not in str(body["noted"])
    print("ok: project places (Desk, Shelf, Bin, proposals, undo, shred notes)")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        wg = _load_gateway(tmp)
        chambers = tmp / "chambers"
        test_resolve_project_source(wg, chambers)
        test_item_payload_and_write(wg, chambers)
        test_conversation_kinds(wg)
        test_engage_prompt_context(wg, chambers)
        test_projects_query_reads_source_graph_only(wg)
        test_project_bin(wg, chambers)
        test_project_places(wg, chambers)
        test_fetch_projects_owner_binding(tmp)
    print("all web-gateway project tests passed")


if __name__ == "__main__":
    main()
