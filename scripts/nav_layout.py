#!/usr/bin/env python3
"""The order of the dashboard's navigation row, and which of its tabs are hidden.

The row at the top of every page (webapp/components/nav.js) carries the
places of the dashboard as text tabs: Home, Conversations, Projects,
Contacts, News, Apps. Which of them come first, and which are shown at all,
is a setting of the instance, the same on every device — Settings › This
instance › Navigation writes it, and the Android app shows the same card in
its own settings page (settings-instance.html).

    RETINUE_NAV_FILE (default /root/.retinue/nav.json, the persistent volume)
        {"order": ["conversations", "home", …], "hidden": ["apps"]}

The **first visible tab is the default page**: `/` — the installed app's
start_url, the Android shell's Home press, every back link to the home —
opens it (nav.js does the going, on the client, so it works offline from the
service worker's cache too). The attention list itself, the tab labelled Zen
(id `home`), always has the address `/zen`.

The outbox and the gear at the row's right end are not tabs and are always
there: the settings must stay reachable to undo a choice. A hidden tab's page
is still served — hiding takes it out of the row, nothing more.

The layout in force reaches the row without a request of its own: the gateway
writes it into nav.js as it serves the file (inject()), and its signature
joins the service worker's shell hash, so a saved change reaches every client
as a changed shell file would. Everything here works on the response only:
the baked nav.js is never mutated.

Validation is forgiving rather than strict, so a layout written for an older
or newer dashboard still works: unknown ids are dropped, duplicates keep their
first place, tabs the stored order does not name keep their default place
relative to their neighbours, and at least one tab is always visible.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from pathlib import Path

DEFAULT_SETTINGS_FILE = "/root/.retinue/nav.json"

# The tabs in their default order — ids as nav.js names them. The address
# book comes before News and Apps: it is browsed as often as the chats.
DEFAULT_ORDER = ["home", "conversations", "projects", "contacts", "news", "apps"]
LABELS = {
    "home": "Zen",
    "conversations": "Conversations",
    "projects": "Projects",
    "contacts": "Contacts",
    "news": "News",
    "apps": "Apps",
}

# The pages the tabs open (nav.js's PAGES); the home's is its own address.
HREFS = {
    "home": "/zen",
    "conversations": "/chats.html",
    "projects": "/projects.html",
    "contacts": "/contacts.html",
    "news": "/news.html",
    "apps": "/apps.html",
}

# The placeholders inject() fills: nav.js's layout, root.js's first tab.
_MARKER_RE = re.compile(r"/\*__NAV_LAYOUT__\*/null")
_FIRST_RE = re.compile(r"/\*__NAV_FIRST__\*/null")

_STORED_CACHE: list = [(None, {})]
_WRITE_LOCK = threading.Lock()


def settings_path() -> Path:
    """Where the layout lives (RETINUE_NAV_FILE, read per call so tests can point elsewhere)."""
    return Path(os.environ.get("RETINUE_NAV_FILE") or DEFAULT_SETTINGS_FILE)


def _file_key(path: Path) -> tuple:
    try:
        st = path.stat()
        return (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), None, None, None)


def stored() -> dict:
    """The stored layout as written, {} when none (or unreadable). Cached by the file's identity and mtime."""
    path = settings_path()
    key = _file_key(path)
    cached_key, cached = _STORED_CACHE[0]
    if cached_key == key:
        return cached
    data: dict = {}
    if key[1] is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
        except (OSError, ValueError):
            data = {}
    _STORED_CACHE[0] = (key, data)
    return data


def _ids(raw) -> list[str]:
    """[raw] as a list of known tab ids, unknown ones and repeats dropped."""
    out: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item in LABELS and item not in out:
                out.append(item)
    return out


def normalize(order=None, hidden=None) -> dict:
    """A complete, valid layout from a possibly partial or stale one.

    Every known tab appears exactly once in `order`. One the given order does
    not name is put right after the tab that precedes it by default (or first,
    when nothing does), so a tab added by a later dashboard lands where its
    default would put it. `hidden` names only known tabs, and never all of
    them: when it would, the first tab of the order is shown again."""
    named = _ids(order)
    full = list(named)
    for i, tab in enumerate(DEFAULT_ORDER):
        if tab in full:
            continue
        before = [t for t in DEFAULT_ORDER[:i] if t in full]
        full.insert(full.index(before[-1]) + 1 if before else 0, tab)
    hide = [t for t in full if t in _ids(hidden)]
    if len(hide) == len(full):
        hide.remove(full[0])
    return {"order": full, "hidden": hide}


def layout() -> dict:
    """The layout in force: the stored one, completed, or the default."""
    data = stored()
    return normalize(data.get("order"), data.get("hidden"))


def default_page() -> str:
    """The id of the first visible tab — the page the start address opens."""
    lay = layout()
    return next(t for t in lay["order"] if t not in lay["hidden"])


def customized() -> bool:
    return layout() != normalize(DEFAULT_ORDER, [])


def status() -> dict:
    """What the Settings › Navigation card shows: the tabs in force, in order, and the default."""
    lay = layout()
    return {
        "order": lay["order"],
        "hidden": lay["hidden"],
        "tabs": [{"id": t, "label": LABELS[t], "hidden": t in lay["hidden"]} for t in lay["order"]],
        "default_order": list(DEFAULT_ORDER),
        "default_page": default_page(),
        "customized": customized(),
    }


def write_setting(order=None, hidden=None, reset: bool = False) -> dict:
    """Store a layout: a key given replaces the stored one, None leaves it alone;
    `reset` removes the stored layout, so the default is in force again. The
    stored document is always the completed one (normalize()). Atomic and
    serialised like the instance branding. Returns status(). Raises ValueError
    for an order or hidden list that is not a list; OSError when the file
    cannot be written."""
    for name, value in (("order", order), ("hidden", hidden)):
        if value is not None and not isinstance(value, list):
            raise ValueError(f"{name} must be a list of tab ids")
    with _WRITE_LOCK:
        path = settings_path()
        if reset:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            _STORED_CACHE[0] = (_file_key(path), {})
            return status()
        current = layout()
        data = normalize(current["order"] if order is None else order,
                         current["hidden"] if hidden is None else hidden)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".nav-", suffix=".json", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        _STORED_CACHE[0] = (_file_key(path), data)
    return status()


def signature() -> str:
    """A token that changes with the layout — "" for the default, so a deployment
    that never touches it keeps the shell hash it always had."""
    if not customized():
        return ""
    lay = layout()
    return ",".join(lay["order"]) + "|" + ",".join(lay["hidden"])


def inject_root(raw: bytes) -> bytes:
    """Return root.js with the first visible tab's address in place of its
    placeholder — only while that tab is not Zen; otherwise as baked."""
    page = default_page()
    if page == "home":
        return raw
    value = json.dumps(HREFS[page])
    return _FIRST_RE.sub(lambda _m: value, raw.decode("utf-8"), count=1).encode("utf-8")


def inject(raw: bytes) -> bytes:
    """Return nav.js with the layout in force in place of its placeholder.

    Only ids from LABELS reach the file, serialised as JSON, so nothing stored
    can become script. The default layout leaves the file as baked."""
    if not customized():
        return raw
    lay = layout()
    value = json.dumps({"order": lay["order"], "hidden": lay["hidden"]})
    return _MARKER_RE.sub(lambda _m: value, raw.decode("utf-8"), count=1).encode("utf-8")
