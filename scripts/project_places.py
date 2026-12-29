#!/usr/bin/env python3
"""Where a project is: Desk, Shelf or Bin (issue #505) — read, never stored.

A project's place follows from the frontmatter it already carries, so no
project file needs rewriting for it; the only new keys are the user's own
acts (``shelved_at``, ``binned_at``) and an agent's proposal
(``bin_proposed``):

======================================  =====  ============
frontmatter                             place  shelf_reason
======================================  =====  ============
``binned_at``                           bin    —
``resolved: true`` / ``status: done``   shelf  done
``paused: true``                        shelf  paused
``shelved_at`` (the user's Shelve)      shelf  shelved
``current_actor`` another person        shelf  waiting
anything else (the owner, an agent)     desk   —
======================================  =====  ============

The checks run in that order. Two of them end by a date:

- **waiting** — ``expected_by`` acts as the chats' ``expect_by``: once the
  day has passed with the project still waiting, it is back on the Desk.
- **shelved** — the user's Shelve holds until the user takes the project
  back, or until its date comes (``next_due`` for a cadence, else
  ``expected_by`` less its ``remind_before``), the way
  ``recurring-projects`` wakes a paused one. A date that had already passed
  when the project was shelved does not bring it straight back: the user
  shelved it knowing, so it then waits for the due date itself, or — with
  that gone too — for the user.

``scripts/recurring-projects.py`` clears ``shelved_at`` when its date comes;
the dashboard classifies by the same rule meanwhile, so both agree whichever
runs first. Pure and stdlib-only: the gateway and the job both import it.
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
import re

_LEAD_RE = re.compile(r"^(\d+)\s*([dwm])?$", re.IGNORECASE)
CADENCES = ("monthly", "quarterly")
DONE_STATUSES = ("done", "resolved")
SHELF_REASONS = ("waiting", "paused", "done", "shelved")


def as_bool(raw) -> bool:
    """The converters' truthiness (md2ttl.py, recurring-projects.py)."""
    return str(raw if raw is not None else "").strip().lower() in ("true", "yes", "1")


def as_date(raw) -> dt.date | None:
    """A ``YYYY-MM-DD`` date, or the date part of an ISO stamp; None else."""
    text = str(raw or "").strip()
    if len(text) < 10:
        return None
    try:
        return dt.date.fromisoformat(text[:10])
    except ValueError:
        return None


def parse_lead(spec) -> tuple[str, int] | None:
    """A lead time (``10``, ``10d``, ``2w``, ``3m``) as ``(unit, count)``;
    no lead is ``("d", 0)``, a malformed one None."""
    s = str(spec or "").strip().lower()
    if not s:
        return ("d", 0)
    m = _LEAD_RE.match(s)
    if not m:
        return None
    return (m.group(2) or "d", int(m.group(1)))


def minus_lead(due: dt.date, unit: str, count: int) -> dt.date:
    """``due`` less a lead time; months are calendar months, clamped."""
    if unit == "d":
        return due - dt.timedelta(days=count)
    if unit == "w":
        return due - dt.timedelta(weeks=count)
    index = (due.year * 12 + due.month - 1) - count
    year, month = divmod(index, 12)
    month += 1
    return dt.date(year, month, min(due.day, calendar.monthrange(year, month)[1]))


def wake_dates(p: dict) -> tuple[dt.date, dt.date] | None:
    """``(wake_on, due_on)`` of a project that rests until a date — a cadence
    by ``next_due``, else ``expected_by`` less ``remind_before`` (a malformed
    lead counts as none) — or None without a date."""
    if str(p.get("recurring") or "").strip().lower() in CADENCES:
        due = as_date(p.get("next_due"))
        return (due, due) if due else None
    due = as_date(p.get("expected_by"))
    if due is None:
        return None
    lead = parse_lead(p.get("remind_before")) or ("d", 0)
    return minus_lead(due, *lead), due


def shelf_return(p: dict) -> dt.date | None:
    """The day a project the user shelved comes back to the Desk by itself,
    or None: no date, or none left after the day it was shelved."""
    dates = wake_dates(p)
    shelved_on = as_date(p.get("shelved_at"))
    if dates is None:
        return None
    wake_on, due_on = dates
    if shelved_on is None or wake_on > shelved_on:
        return wake_on
    if due_on > shelved_on:
        return due_on
    return None


def place_of(p: dict, *, owner: str, agents, today: dt.date) -> dict:
    """The place of one project.

    ``p`` holds the frontmatter's words under their frontmatter names
    (``paused``, ``resolved``, ``status``, ``shelved_at``, ``binned_at``,
    ``recurring``, ``next_due``, ``expected_by``, ``remind_before``) plus
    ``actor``, the ``current_actor`` as an actor IRI (or None). ``owner`` is
    the owner's actor IRI, ``agents`` the IRIs typed ``kb:AiAgent``.

    Returns ``{place, shelf_reason, until, actor_kind}``: ``until`` the ISO
    day the project comes back to the Desk by itself (None: only by hand, or
    not on the Shelf); ``actor_kind`` owner | agent | other | none."""
    actor = (p.get("actor") or "").strip()
    kind = ("none" if not actor else "owner" if actor == owner
            else "agent" if actor in (agents or ()) else "other")
    out = {"place": "desk", "shelf_reason": None, "until": None, "actor_kind": kind}
    if str(p.get("binned_at") or "").strip():
        out["place"] = "bin"
        return out
    if (as_bool(p.get("resolved"))
            or str(p.get("status") or "").strip().lower() in DONE_STATUSES):
        out.update(place="shelf", shelf_reason="done")
        return out
    if as_bool(p.get("paused")):
        dates = wake_dates(p)
        out.update(place="shelf", shelf_reason="paused",
                   until=dates[0].isoformat() if dates else None)
        return out
    if str(p.get("shelved_at") or "").strip():
        back = shelf_return(p)
        if back is None or today < back:
            out.update(place="shelf", shelf_reason="shelved",
                       until=back.isoformat() if back else None)
            return out
    if kind == "other":
        # ``until`` is the day expected — once it has passed, the Desk.
        expected = as_date(p.get("expected_by"))
        if expected is None or today <= expected:
            out.update(place="shelf", shelf_reason="waiting",
                       until=expected.isoformat() if expected else None)
            return out
    return out


# ── Frontmatter, read and changed as text ───────────────────────────────────

ACTOR_PREFIX = "urn:retinue:actor:"
_FM_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(\n|\Z)", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z0-9_]+):[ \t]*(.*)$")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def read_frontmatter(text: str) -> dict:
    """A file's top-level frontmatter: scalars as strings (quotes stripped,
    folded ``>``/literal ``|`` blocks joined), block lists as lists of
    strings. Nested maps are not read. ``{}`` without a frontmatter block."""
    m = _FM_RE.match(text or "")
    if not m:
        return {}
    out: dict = {}
    key = None
    mode = None  # "block" (>, |), "list" or None
    folded = True
    lines: list[str] = []

    def end() -> None:
        nonlocal mode, lines
        if mode == "block" and key is not None:
            out[key] = (" ".join(x for x in lines if x) if folded else "\n".join(lines)).strip()
        mode, lines = None, []

    for raw in m.group(1).split("\n"):
        if mode == "block" and (raw.startswith((" ", "\t")) or not raw.strip()):
            lines.append(raw.strip())
            continue
        if mode == "list":
            item = re.match(r"^\s*-\s+(.*)$", raw)
            if item:
                out[key].append(_unquote(item.group(1).strip()))
                continue
            if raw.startswith((" ", "\t")) or not raw.strip():
                continue
        end()
        km = _KEY_RE.match(raw)
        if not km:
            continue
        key, value = km.group(1), km.group(2).strip()
        if re.fullmatch(r"[>|][+-]?", value):
            mode, folded, lines = "block", value[0] == ">", []
        elif value == "":
            out[key] = []
            mode = "list"
        else:
            out[key] = _unquote(value)
    end()
    return out


# What may not start a plain YAML scalar (an indicator character), and what
# may not stand inside one (": " starts a mapping, " #" a comment).
_PLAIN_FIRST_BAD = set("-?:,[]{}#&*!|>'\"%@`")


def yaml_scalar(value: str) -> str:
    """``value`` as one YAML scalar that reads back as the same text: as is
    where it is a safe plain scalar (a stamp, ``true``, a slug, most
    prose), otherwise quoted — double quotes where nothing in it needs an
    escape, single quotes where it holds a double quote or a backslash but
    no single quote, JSON's escaped double quotes else. Read back by
    read_frontmatter and the converters' readers, which strip the quotes,
    and by any YAML parser alike. One line only (the caller checks)."""
    text = str(value)
    plain = (text != "" and text == text.strip() and text[0] not in _PLAIN_FIRST_BAD
             and ": " not in text and " #" not in text and not text.endswith(":")
             and "\t" not in text)
    if plain:
        return text
    if '"' not in text and "\\" not in text:
        return f'"{text}"'
    if "'" not in text:
        return f"'{text}'"
    return json.dumps(text, ensure_ascii=False)


def frontmatter_update(text: str, changes: dict) -> str | None:
    """``text`` with each top-level frontmatter key of ``changes`` set to its
    value — a plain scalar, written as is — or, for None, removed together
    with the indented lines that continue it (a folded note, a list). A key
    that is set replaces its old lines where they were; a new one is added
    at the end. None where the file has no frontmatter block."""
    m = _FM_RE.match(text or "")
    if m is None:
        return None
    pending = dict(changes)
    kept: list[str] = []
    skipping = False
    for raw in m.group(1).split("\n"):
        # The removed key's own continuation: indented lines, and the items
        # of a block list (written flush with its key or indented).
        if skipping and (raw.startswith((" ", "\t")) or raw.startswith("- ")):
            continue
        skipping = False
        km = _KEY_RE.match(raw)
        if km and km.group(1) in changes:
            skipping = True
            value = pending.pop(km.group(1), None)
            if value is not None:
                kept.append(f"{km.group(1)}: {value}")
            continue
        kept.append(raw)
    for key, value in pending.items():
        if value is not None:
            kept.append(f"{key}: {value}")
    return "---\n" + "\n".join(kept) + "\n---" + m.group(2) + text[m.end():]


def actor_iri(raw) -> str | None:
    """``current_actor`` as the converters make it an IRI: a bare slug gets
    the actor prefix, an absolute IRI is kept; None when empty."""
    value = str(raw or "").strip()
    if not value or isinstance(raw, list):
        return None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*:", value):
        return value
    return ACTOR_PREFIX + value


def place_fields(fm: dict) -> dict:
    """What place_of reads, from a file's frontmatter."""
    p = {k: fm.get(k) for k in ("paused", "resolved", "status", "shelved_at", "binned_at",
                                "recurring", "next_due", "expected_by", "remind_before")}
    p = {k: (v if isinstance(v, str) else None) for k, v in p.items()}
    p["actor"] = actor_iri(fm.get("current_actor"))
    return p


# ── Bin proposals (agents propose; the user bins or keeps) ──────────────────

BIN_PROPOSAL_REASONS = ("superseded", "obsolete")
BIN_PROPOSAL_KEYS = ("bin_proposed", "bin_proposed_note", "bin_proposed_at", "bin_proposed_by")


def bin_proposal(fm: dict) -> dict | None:
    """An agent's proposal to bin the project, read from its flat keys —
    ``bin_proposed: superseded|obsolete`` (the reason), the successor in
    ``superseded_by``, ``bin_proposed_note``, ``bin_proposed_at`` and
    ``bin_proposed_by`` (the agent) — or None. A reason outside the two is
    read as ``obsolete``: the proposal stands, its wording is the agent's."""
    reason = fm.get("bin_proposed")
    if not isinstance(reason, str) or not reason.strip() or reason.strip().lower() in ("false", "no"):
        return None
    reason = reason.strip().lower()
    out = {"reason": reason if reason in BIN_PROPOSAL_REASONS else "obsolete"}
    for key, name in (("superseded_by", "superseded_by"), ("bin_proposed_note", "note"),
                      ("bin_proposed_at", "at"), ("bin_proposed_by", "by")):
        value = fm.get(key)
        if isinstance(value, str) and value.strip():
            out[name] = value.strip()
    return out


# ── Links between projects (the shred note) ─────────────────────────────────

_WIKI_RE = re.compile(r"\[\[([^\]\n]+)\]\]")


def link_name(raw: str) -> str:
    """A link target reduced to the name it names: ``[[a/b|x]]`` -> ``b``,
    ``urn:retinue:project:b`` -> ``b``, ``b.md#h`` -> ``b``; lower case."""
    value = str(raw or "").strip()
    w = re.fullmatch(r"\[\[(.*)\]\]", value)
    if w:
        value = w.group(1)
    value = value.split("|", 1)[0].split("#", 1)[0].strip()
    value = value.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    if value.lower().endswith(".md"):
        value = value[:-3]
    return value.strip().lower()


def project_names(pid: str, rel: str) -> set[str]:
    """The names other projects may link to a project by: its id's tail,
    its file's stem, and — for a project kept as ``<dir>/overview.md`` (or
    ``index.md``/``README.md``) — its directory's name."""
    names = {link_name(pid)}
    parts = [x for x in str(rel or "").split("/") if x]
    if parts:
        stem = parts[-1][:-3] if parts[-1].lower().endswith(".md") else parts[-1]
        names.add(stem.lower())
        if stem.lower() in ("overview", "index", "readme") and len(parts) > 1:
            names.add(parts[-2].lower())
    names.discard("")
    names -= {"overview", "index", "readme"}
    return names


def links_to(text: str, names: set[str]) -> list[str]:
    """How ``text`` (a project file) links to one of ``names``: ``superseded_by``
    in its frontmatter, and wiki links ``[[…]]`` anywhere. [] when it does not."""
    how = []
    fm = read_frontmatter(text)
    sup = fm.get("superseded_by")
    for value in (sup if isinstance(sup, list) else [sup]):
        if isinstance(value, str) and link_name(value) in names:
            how.append("superseded_by")
            break
    if any(link_name(m.group(1)) in names for m in _WIKI_RE.finditer(text or "")):
        how.append("link")
    return how


def append_log_note(text: str, line: str) -> str:
    """``text`` with ``line`` (one Markdown list item) added to its ``## Log``
    section — at the end of it — or, without one, under a new ``## Log`` at
    the end of the file."""
    lines = (text or "").split("\n")
    start = next((i for i, x in enumerate(lines) if re.fullmatch(r"##\s+Log\s*", x.strip(), re.I)), None)
    if start is None:
        body = (text or "").rstrip("\n")
        return f"{body}\n\n## Log\n\n{line}\n"
    # The section ends at the next heading of level 1 or 2 — not at a line
    # inside a code fence that only looks like one (a shell comment, say).
    end, fence = len(lines), False
    for i in range(start + 1, len(lines)):
        if lines[i].lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and re.match(r"^#{1,2}\s", lines[i]):
            end = i
            break
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    lines[end:end] = [line]
    out = "\n".join(lines)
    return out if out.endswith("\n") else out + "\n"
