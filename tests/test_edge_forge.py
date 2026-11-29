#!/usr/bin/env python3
"""Checks for the shipped edge (Traefik) and Git host (Forgejo).

  * deploy/traefik/edge/render.sh renders the right route files for the
    domain and the active profiles, and refuses a missing or odd domain;
  * the Forgejo router strips a client's X-WEBAUTH-USER before the sign-in
    and copies only /auth's answer;
  * docker-compose.yml keeps the invariants the sign-in relies on: Traefik
    has no Docker socket, Forgejo trusts exactly Traefik's fixed address;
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
    assert strip == {"X-WEBAUTH-USER": ""}, strip
    auth = doc["middlewares"]["forgejo-auth"]["forwardAuth"]
    assert auth["authResponseHeaders"] == ["X-WEBAUTH-USER"], auth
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
    ip = traefik["networks"]["edge"]["ipv4_address"]
    env = svc["forgejo"]["environment"]
    trusted = [e for e in env if e.startswith("FORGEJO__security__REVERSE_PROXY_TRUSTED_PROXIES=")]
    assert trusted == [f"FORGEJO__security__REVERSE_PROXY_TRUSTED_PROXIES={ip}/32"], trusted
    assert "FORGEJO__service__ENABLE_REVERSE_PROXY_AUTO_REGISTRATION=false" in env
    assert "FORGEJO__service__DISABLE_REGISTRATION=true" in env
    assert svc["forgejo"]["profiles"] == ["forge"] == svc["forgejo-init"]["profiles"]
    retinue_env = svc["retinue"]["environment"]
    no_proxy = next(e for e in retinue_env if e.startswith("NO_PROXY="))
    assert ",forgejo," in no_proxy, no_proxy
    assert "forgejo-token:/run/forgejo:ro" in svc["retinue"]["volumes"]
    # The edge network joins only the two profiled services, so Compose does
    # not create it (and cannot clash on its subnet) with the profiles off.
    on_edge = sorted(name for name, conf in svc.items()
                     if "edge" in (conf.get("networks") or {}))
    assert on_edge == ["forgejo", "traefik"], on_edge
    assert svc["forgejo"]["networks"]["edge"]["aliases"] == ["forgejo-edge"]
    route = yaml.safe_load((EDGE / "forgejo.yml").read_text())
    url = route["http"]["services"]["forgejo"]["loadBalancer"]["servers"][0]["url"]
    assert url == "http://forgejo-edge:3000", url
    # forgejo-init and the gateway agree on the owner when it is unset.
    owner = "FORGEJO_OWNER_USER=${FORGEJO_OWNER_USER:-owner}"
    assert owner in retinue_env, [e for e in retinue_env if "OWNER" in e]
    assert owner in svc["forgejo-init"]["environment"]
    print("ok: compose keeps Traefik socket-free and Forgejo's trust to Traefik's address")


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


def main():
    test_render()
    test_render_refuses_bad_domain()
    test_forgejo_router_strips_then_copies()
    test_compose_invariants()
    test_needs_remote()
    test_unreachable_forgejo_is_not_ready()
    test_failed_first_push_removes_remote()
    print("\nAll edge and Forgejo checks passed.")


if __name__ == "__main__":
    sys.exit(main())
