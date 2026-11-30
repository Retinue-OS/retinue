#!/usr/bin/env python3
"""Checks for the shipped edge (Traefik) and Git host (Forgejo).

  * deploy/traefik/edge/render.sh renders the right route files for the
    domain and the active profiles, and refuses a missing or odd domain;
  * the Forgejo router strips a client's X-WEBAUTH-USER before the sign-in
    and copies only /auth's answer;
  * docker-compose.yml keeps the invariants the sign-in relies on: Traefik
    has no Docker socket, and Forgejo is reachable only through the two
    proxies that strip the sign-in header;
  * scripts/forgejo-chambers.py picks only chambers that are repositories of
    their own with a commit and no remote.

    python3 tests/test_edge_forge.py
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EDGE = REPO_ROOT / "deploy" / "traefik" / "edge"


def _sh() -> str | None:
    return shutil.which("sh")


def render(tmp: Path, env: dict, with_ca: bool = False) -> subprocess.CompletedProcess:
    out = tmp / "out"
    tls = tmp / "tls"
    tls.mkdir(exist_ok=True)
    if with_ca:
        (tls / "retinue-client-ca.crt").write_text("CA\n")
        shutil.copy(REPO_ROOT / "deploy" / "traefik" / "dynamic" / "retinue-mtls.yml", tls)
    stub = tmp / "bin"
    stub.mkdir(exist_ok=True)
    (stub / "traefik").write_text("#!/bin/sh\necho started \"$@\"\n")
    (stub / "traefik").chmod(0o755)
    full = {
        "PATH": f"{stub}{os.pathsep}{os.environ.get('PATH', '')}",
        "EDGE_TEMPLATES": str(EDGE),
        "EDGE_TLS_SOURCE": str(tls),
        "EDGE_OUT": str(out),
        **env,
    }
    return subprocess.run([_sh(), str(EDGE / "render.sh"), "--ping=true"],
                          env=full, capture_output=True, text=True)


def test_render():
    if not _sh():
        print("skip: no sh")
        return
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        res = render(tmp, {"RETINUE_DOMAIN": "203-0-113-7.nip.io",
                           "RETINUE_PROFILES": "edge,forge",
                           # COMPOSE_PROFILES is not what render.sh reads.
                           "COMPOSE_PROFILES": "sms"})
        assert res.returncode == 0, res.stderr
        assert "started --ping=true" in res.stdout, res.stdout
        files = sorted(p.name for p in (tmp / "out").iterdir())
        assert files == ["forgejo.yml", "routers.yml"], files
        routers = (tmp / "out" / "routers.yml").read_text()
        assert "Host(`203-0-113-7.nip.io`)" in routers
        assert "@RETINUE_DOMAIN@" not in routers and 'options: "default"' in routers
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        res = render(tmp, {"RETINUE_DOMAIN": "r.example.org",
                           "RETINUE_PROFILES": "edge,sms", "ARA_MCP_ENABLED": "1"},
                     with_ca=True)
        assert res.returncode == 0, res.stderr
        files = sorted(p.name for p in (tmp / "out").iterdir())
        assert files == ["ara.yml", "retinue-client-ca.crt", "retinue-mtls.yml",
                         "routers.yml", "sms.yml"], files
        assert 'options: "retinue-mtls"' in (tmp / "out" / "routers.yml").read_text()
    print("ok: render.sh renders the files the profiles and settings call for")


def test_render_refuses_bad_domain():
    if not _sh():
        print("skip: no sh")
        return
    for domain in ("", "a.example.org/evil", "x`y.org", "a.example.org\n", ".org",
                   "org.", "a..example.org", "-a.example.org", "a-.example.org",
                   "localhost", "x" * 64 + ".org", ("a" * 60 + ".") * 5 + "org"):
        with tempfile.TemporaryDirectory() as d:
            res = render(Path(d), {"RETINUE_DOMAIN": domain})
            assert res.returncode != 0, (domain, res.stdout)
            assert "started" not in res.stdout, domain
    print("ok: render.sh refuses a missing or odd RETINUE_DOMAIN")


def test_forgejo_router_strips_then_copies():
    import yaml  # noqa: PLC0415
    doc = yaml.safe_load((EDGE / "forgejo.yml").read_text())["http"]
    router = doc["routers"]["forgejo"]
    assert router["middlewares"][0] == "forgejo-strip-user", router
    strip = doc["middlewares"]["forgejo-strip-user"]["headers"]["customRequestHeaders"]
    assert strip["X-WEBAUTH-USER"] == "" and set(strip.values()) == {""}, strip
    auth = doc["middlewares"]["forgejo-auth"]["forwardAuth"]
    assert auth["authResponseHeaders"] == ["X-WEBAUTH-USER"], auth
    # The dashboard's password stops at /auth: removed after the sign-in.
    assert router["middlewares"].index("forgejo-strip-credential") \
        > router["middlewares"].index("forgejo-auth"), router
    cred = doc["middlewares"]["forgejo-strip-credential"]["headers"]["customRequestHeaders"]
    assert cred == {"Authorization": ""}, cred
    # Every other router has no reason to receive the header.
    for name in ("routers.yml", "ara.yml", "sms.yml"):
        assert "authResponseHeaders" not in (EDGE / name).read_text(), name
    print("ok: the Forgejo router strips the client's header and copies /auth's")


def test_compose_invariants():
    import yaml  # noqa: PLC0415
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    svc = compose["services"]
    traefik = svc["traefik"]
    assert traefik["profiles"] == ["edge"]
    assert not any("docker.sock" in v for v in traefik.get("volumes", [])), traefik["volumes"]
    env = svc["forgejo"]["environment"]
    assert "FORGEJO__service__ENABLE_REVERSE_PROXY_AUTO_REGISTRATION=false" in env
    assert "FORGEJO__service__DISABLE_REGISTRATION=true" in env
    assert svc["forgejo"]["profiles"] == ["forge"] == svc["forgejo-init"]["profiles"]
    retinue_env = svc["retinue"]["environment"]
    no_proxy = next(e for e in retinue_env if e.startswith("NO_PROXY="))
    assert ",forgejo-git," in no_proxy, no_proxy
    assert "forgejo-token:/run/forgejo:ro" in svc["retinue"]["volumes"]
    # Forgejo takes X-WEBAUTH-USER from whoever connects, so it must be on the
    # `forge` network alone, and that network must hold nothing but the two
    # proxies that strip the header. With the profiles off no service joins
    # it, and Compose does not create it.
    assert list(svc["forgejo"]["networks"]) == ["forge"], svc["forgejo"]["networks"]
    assert "ports" not in svc["forgejo"], svc["forgejo"]["ports"]
    on_forge = sorted(name for name, conf in svc.items()
                      if "forge" in (conf.get("networks") or []))
    assert on_forge == ["forgejo", "forgejo-git", "traefik"], on_forge
    route = yaml.safe_load((EDGE / "forgejo.yml").read_text())
    url = route["http"]["services"]["forgejo"]["loadBalancer"]["servers"][0]["url"]
    assert url == "http://forgejo:3000", url
    # forgejo-git: every request it passes on has lost the sign-in header.
    hop = svc["forgejo-git"]
    assert hop["profiles"] == ["forge"] and "ports" not in hop, hop
    assert not any("docker.sock" in v for v in hop["volumes"]), hop["volumes"]
    assert "./deploy/forgejo/internal.yml:/etc/traefik/internal.yml:ro" in hop["volumes"]
    internal = yaml.safe_load(
        (REPO_ROOT / "deploy" / "forgejo" / "internal.yml").read_text())["http"]
    assert list(internal["routers"]) == ["forgejo"], internal["routers"]
    hop_router = internal["routers"]["forgejo"]
    assert hop_router["middlewares"] == ["forgejo-strip-sign-in"], hop_router
    assert f"--entrypoints.{hop_router['entryPoints'][0]}.address=:3000" in hop["command"]
    hop_strip = internal["middlewares"]["forgejo-strip-sign-in"]["headers"]["customRequestHeaders"]
    assert hop_strip["X-WEBAUTH-USER"] == "" and set(hop_strip.values()) == {""}, hop_strip
    fc = _load_forgejo_chambers()
    assert fc.FORGEJO_URL == "http://forgejo-git:3000", fc.FORGEJO_URL
    # forgejo-init and the gateway agree on the owner when it is unset.
    owner = "FORGEJO_OWNER_USER=${FORGEJO_OWNER_USER:-owner}"
    assert owner in retinue_env, [e for e in retinue_env if "OWNER" in e]
    assert owner in svc["forgejo-init"]["environment"]
    print("ok: compose keeps Traefik socket-free and Forgejo behind the stripping proxies")


def _load_forgejo_chambers():
    spec = importlib.util.spec_from_file_location(
        "forgejo_chambers", REPO_ROOT / "scripts" / "forgejo-chambers.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(repo: Path, *args: str):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def test_needs_remote():
    if not shutil.which("git"):
        print("skip: no git")
        return
    fc = _load_forgejo_chambers()
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        fc.LETTERBOX_DIR = root / "inbox"

        def repo(name: str, commit: bool = True, remote: bool = False) -> Path:
            p = root / name
            p.mkdir()
            _git(p, "init", "-q")
            if commit:
                (p / "f.txt").write_text("x")
                _git(p, "add", "f.txt")
                _git(p, "commit", "-q", "-m", "c")
            if remote:
                _git(p, "remote", "add", "origin", "https://example.org/x.git")
            return p

        assert fc.needs_remote(repo("plain"), set())
        # A chambers.json `path` entry, kept as a directory by the entrypoint.
        manifest = root / "chambers.json"
        manifest.write_text('{"chambers": [{"name": "linked", "path": "examples/x"},'
                            ' {"name": "plain", "url": "https://example.org/p.git"}]}')
        linked = fc.linked_chambers(manifest)
        assert linked == {"linked"}, linked
        assert not fc.needs_remote(repo("linked"), linked)
        assert fc.needs_remote(root / "plain", linked)
        assert fc.linked_chambers(root / "missing.json") == set()
        assert not fc.needs_remote(repo("empty", commit=False))
        assert not fc.needs_remote(repo("github", remote=True))
        assert not fc.needs_remote(repo("inbox"))
        assert not fc.needs_remote(repo("_generated"))
        plain_dir = root / "notarepo"
        plain_dir.mkdir()
        assert not fc.needs_remote(plain_dir)
        # A directory inside another repository is not a repository of its own.
        nested = root / "plain" / "sub"
        nested.mkdir()
        assert not fc.needs_remote(nested)
    print("ok: only own repositories with a commit and no remote get Forgejo")


def test_unreachable_forgejo_is_not_ready():
    """A refused connection reads as "not ready" (0), not as an exception."""
    fc = _load_forgejo_chambers()
    fc.FORGEJO_URL = "http://127.0.0.1:9"  # discard port: nothing listens
    assert fc._api("GET", "/user", "t") == 0
    print("ok: an unreachable Forgejo reads as not ready")


def test_failed_first_push_removes_remote():
    if not shutil.which("git"):
        print("skip: no git")
        return
    fc = _load_forgejo_chambers()
    fc._api = lambda *a, **k: 201  # the repository "exists"
    fc.FORGEJO_URL = "http://127.0.0.1:9"  # but the push cannot reach it
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "c"
        p.mkdir()
        _git(p, "init", "-q")
        (p / "f.txt").write_text("x")
        _git(p, "add", "f.txt")
        _git(p, "commit", "-q", "-m", "c")
        fc.LETTERBOX_DIR = Path(d) / "inbox"
        assert not fc.attach(p, "t")
        assert fc.needs_remote(p), "the chamber must be attached again next time"
    print("ok: a failed first push takes the remote back off")


def test_existing_repository_reused_only_when_safe():
    """A 409 (retinue/<name> exists) is pushed to only if that repository is
    private, owned by `retinue` and empty."""
    if not shutil.which("git"):
        print("skip: no git")
        return
    fc = _load_forgejo_chambers()
    fc._api = lambda *a, **k: 409
    fc.FORGEJO_URL = "http://127.0.0.1:9"
    good = {"owner": {"login": "retinue"}, "private": True, "empty": True}
    cases = [
        ((404, None), False),
        ((200, dict(good, private=False)), False),
        ((200, dict(good, owner={"login": "owner"})), False),
        ((200, dict(good, empty=False)), False),
        ((200, good), True),
    ]
    for answer, ok in cases:
        fc._api_json = lambda *a, _r=answer, **k: _r
        assert fc.reusable("c", "t")[0] is ok, answer
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "c"
        p.mkdir()
        _git(p, "init", "-q")
        (p / "f.txt").write_text("x")
        _git(p, "add", "f.txt")
        _git(p, "commit", "-q", "-m", "c")
        fc.LETTERBOX_DIR = Path(d) / "inbox"
        fc._api_json = lambda *a, **k: (200, dict(good, private=False))
        assert not fc.attach(p, "t")
        remotes = subprocess.run(["git", "-C", str(p), "remote"],
                                 capture_output=True, text=True).stdout
        assert not remotes.strip(), "a refused reuse must not add the remote"
    print("ok: an existing repository is reused only when private, ours and empty")


def main():
    test_render()
    test_render_refuses_bad_domain()
    test_forgejo_router_strips_then_copies()
    test_compose_invariants()
    test_needs_remote()
    test_unreachable_forgejo_is_not_ready()
    test_failed_first_push_removes_remote()
    test_existing_repository_reused_only_when_safe()
    print("\nAll edge and Forgejo checks passed.")


if __name__ == "__main__":
    sys.exit(main())
