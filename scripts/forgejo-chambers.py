#!/usr/bin/env python3
"""Give every chamber without a remote a repository in the shipped Forgejo.

Runs in the background from the entrypoint when the `forge` compose profile
is on (the token file exists or appears). For each chamber that is a git
repository of its own, has at least one commit and has **no remote at all**,
it creates a private repository under the `retinue` account, adds it as
`origin` and pushes the current branch with upstream tracking. From then on
the existing commit-and-push sites (refresh.py, contacts.py, the dashboard's
project edits, the letterbox) push there like to any other remote.

A chamber that already has a remote (GitHub, Codeberg, …) is left alone, as
are linked chambers (a `path` entry in chambers.json, symlinked or not), the
letterbox and the generated stores under `_generated/`.

It also configures git for Forgejo: the token as a stored credential for the
Forgejo URL, and no egress proxy for it (the global http.proxy routes every
other remote through egress-audit).

    forgejo-chambers.py [--once] [--wait SECONDS]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FORGEJO_URL = os.environ.get("FORGEJO_URL", "http://forgejo-git:3000").rstrip("/")
TOKEN_FILE = Path(os.environ.get("FORGEJO_TOKEN_FILE", "/run/forgejo/token"))
CHAMBERS_DIR = Path(os.environ.get("CHAMBERS_DIR", "/workspace/chambers"))
LETTERBOX_DIR = Path(os.environ.get("LETTERBOX_DIR", "/workspace/chambers/inbox"))
CHAMBERS_MANIFEST = Path(os.environ.get("CHAMBERS_MANIFEST", "/workspace/chambers.json"))
BOT_USER = "retinue"


def log(msg: str) -> None:
    print(f"[forgejo] {msg}", file=sys.stderr, flush=True)


def _git(repo: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=timeout)


def linked_chambers(manifest: Path | None = None) -> set:
    """Names of the chambers chambers.json declares with a `path`.

    The entrypoint links those, but keeps a directory already present at the
    chamber's place as it is, so a linked chamber is not always a symlink:
    the manifest is what says it belongs to someone else's checkout. An
    unreadable manifest yields an empty set; the symlink check still applies.
    """
    try:
        data = json.loads((manifest or CHAMBERS_MANIFEST).read_text(encoding="utf-8"))
        return {c["name"] for c in data.get("chambers", [])
                if isinstance(c, dict) and c.get("name") and c.get("path")}
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def needs_remote(chamber: Path, linked: set | None = None) -> bool:
    """True for a chamber this script should give a Forgejo repository."""
    name = chamber.name
    if name.startswith(("_", ".")) or chamber.is_symlink() or not chamber.is_dir():
        return False
    if name in (linked if linked is not None else linked_chambers()):
        return False
    try:
        if chamber.resolve() == LETTERBOX_DIR.resolve():
            return False
    except OSError:
        return False
    top = _git(chamber, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != chamber.resolve():
        return False  # not a repository of its own
    if _git(chamber, "rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        return False  # no commit yet: nothing to push
    remotes = _git(chamber, "remote")
    return remotes.returncode == 0 and not remotes.stdout.strip()


def _api_json(method: str, path: str, token: str,
              body: dict | None = None) -> tuple:
    """(HTTP status, decoded JSON body or None). The status is 0 when Forgejo
    cannot be reached at all (refused, not resolvable yet, timed out): on a
    restart the token is already there while Forgejo is still starting, and
    that must read as "not ready"."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{FORGEJO_URL}/api/v1{path}", data=data, method=method)
    req.add_header("Authorization", f"token {token}")
    req.add_header("Content-Type", "application/json")
    # Internal service: never through the egress proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (urllib.error.URLError, OSError):
        return 0, None
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


def _api(method: str, path: str, token: str, body: dict | None = None) -> int:
    """The HTTP status alone (see _api_json)."""
    return _api_json(method, path, token, body)[0]


def reusable(name: str, token: str) -> tuple:
    """(ok, reason) for pushing a chamber into an already existing
    `retinue/<name>`.

    The repository may predate this run for a harmless reason (an earlier
    first push failed, the remote was taken back off), but it may also have
    been made public since, or hold someone else's history. A chamber is
    pushed there only if the repository is private, owned by the agents'
    account and still empty; anything else is left for the user to sort out.
    """
    status, repo = _api_json("GET", f"/repos/{BOT_USER}/{name}", token)
    if status != 200 or not isinstance(repo, dict):
        return False, f"cannot inspect the existing repository (HTTP {status})"
    owner = (repo.get("owner") or {}).get("login", "")
    if owner != BOT_USER:
        return False, f"the existing repository belongs to {owner or 'someone else'!r}"
    if repo.get("private") is not True:
        return False, "the existing repository is not private"
    if repo.get("empty") is not True:
        return False, "the existing repository already has content"
    return True, ""


def configure_git(token: str) -> None:
    """Credential and proxy settings for the Forgejo URL, idempotently."""
    _git(Path.home(), "config", "--global", f"http.{FORGEJO_URL}/.proxy", "")
    helper = _git(Path.home(), "config", "--global", "credential.helper")
    if helper.stdout.strip() != "store":
        _git(Path.home(), "config", "--global", "credential.helper", "store")
    creds = Path.home() / ".git-credentials"
    scheme, _, host = FORGEJO_URL.partition("://")
    line = f"{scheme}://{BOT_USER}:{token}@{host}"
    lines = creds.read_text().splitlines() if creds.exists() else []
    # Drop a stale entry for this host (a reissued token), keep everything else.
    kept = [l for l in lines if not l.endswith(f"@{host}")]
    if kept + [line] != lines:
        creds.write_text("\n".join(kept + [line]) + "\n")
        creds.chmod(0o600)


def attach(chamber: Path, token: str) -> bool:
    name = chamber.name
    status = _api("POST", "/user/repos", token,
                  {"name": name, "private": True, "auto_init": False})
    if status not in (201, 409):
        log(f"{name}: creating the repository failed (HTTP {status}).")
        return False
    if status == 409:
        ok, why = reusable(name, token)
        if not ok:
            log(f"{name}: not attached: {why}. Delete {BOT_USER}/{name} in "
                f"Forgejo, or add a remote to the chamber by hand.")
            return False
    url = f"{FORGEJO_URL}/{BOT_USER}/{name}.git"
    res = _git(chamber, "remote", "add", "origin", url)
    if res.returncode != 0:
        log(f"{name}: adding the remote failed: {res.stderr.strip()}")
        return False
    try:
        res = _git(chamber, "push", "-u", "origin", "HEAD", timeout=600)
        pushed = res.returncode == 0
        detail = res.stderr.strip()[-300:]
    except subprocess.TimeoutExpired:
        pushed, detail = False, "timed out"
    if not pushed:
        # Take the remote back off: with it in place needs_remote() would skip
        # the chamber on every later run, and the attachment would never be
        # retried. Without it the next start attaches again (the repository
        # already exists then, a 409, which is fine).
        _git(chamber, "remote", "remove", "origin")
        log(f"{name}: first push failed, remote removed again; the next start "
            f"retries: {detail}")
        return False
    log(f"{name}: now pushes to {url}.")
    return True


def wait_ready(wait: float) -> str | None:
    """The token, once both it and the Forgejo API are there; None on timeout."""
    deadline = time.monotonic() + wait
    while True:
        token = TOKEN_FILE.read_text().strip() if TOKEN_FILE.is_file() else ""
        if token and _api("GET", "/user", token) == 200:
            return token
        if time.monotonic() >= deadline:
            return None
        time.sleep(10)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--wait", type=float, default=600,
                        help="seconds to wait for the token and the API")
    parser.add_argument("--once", action="store_true", help="do not wait at all")
    args = parser.parse_args()
    token = wait_ready(0 if args.once else args.wait)
    if token is None:
        log("No Forgejo token or API reachable; chambers keep their remotes as they are.")
        return 1
    configure_git(token)
    ok = True
    linked = linked_chambers()
    for chamber in sorted(CHAMBERS_DIR.iterdir()) if CHAMBERS_DIR.is_dir() else []:
        if needs_remote(chamber, linked):
            ok = attach(chamber, token) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
