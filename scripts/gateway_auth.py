#!/usr/bin/env python3
"""
Authentication helpers for the web gateway's Traefik forward-auth endpoint.

The public ``agents`` router accepts EITHER of two credentials, as alternatives:

  1. A TLS **client certificate** (mutual TLS). Traefik terminates TLS and, when
     configured with an optional ``clientAuth`` (``VerifyClientCertIfGiven``)
     against our client CA, verifies any presented certificate at the handshake.
     A certificate that reaches the backend is therefore already CA-verified, so
     the ``passTLSClientCert`` middleware forwarding it is sufficient proof.
  2. HTTP **basic auth** (the existing ``htpasswd`` users), as a fallback for
     browsers/devices without the certificate installed.

Traefik enforces this for the whole router via a ``forwardAuth`` middleware that
calls ``GET /auth`` on this gateway. ``decide()`` returns the HTTP status (and,
on failure, a ``WWW-Authenticate`` challenge) that Traefik relays to the client:
a 401 makes the browser show its password prompt, a 2xx lets the request through.

Internal container-to-container traffic never passes through Traefik, so it is
unaffected by this — only the public edge is gated.

**Host scoping.** Several routers share this one ``/auth`` endpoint (the
dashboard, the model-gateway admin UI, the MCP connector, …), so a credential
that is valid anywhere was, until now, valid *everywhere*. That is wrong for a
credential handed to a third party — an MCP connector token should open the MCP
router and nothing else. ``GATEWAY_BASIC_AUTH_SCOPES`` restricts a basic-auth
user to named hosts::

    GATEWAY_BASIC_AUTH_SCOPES=ara-mcp:ara.example.com

A user **not named** in that variable keeps unrestricted access, so existing
deployments are unaffected and scoping is strictly opt-in per credential. A user
that *is* named may authenticate only on a listed host; anywhere else it gets a
403 rather than a 401, because re-prompting for a password that is correct but
out of scope only loops the browser. Client certificates are the owner's own
credential and are never scoped.

Password verification is pure standard library (no third-party dependency): the
Apache ``$apr1$`` MD5 format produced by ``htpasswd -nb`` is implemented here and
checked in constant time. ``{SHA}`` and plaintext are also supported, plus
``$5$``/``$6$`` (crypt) and bcrypt when those are available.
"""

import base64
import hashlib
import hmac
import os

_ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _to64(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(_ITOA64[value & 0x3F])
        value >>= 6
    return "".join(out)


def apr1_crypt(password: str, salt: str) -> str:
    """Compute the Apache ``$apr1$`` (MD5) crypt hash for ``password``+``salt``.

    Mirrors ``openssl passwd -apr1`` / ``htpasswd -m``. Pure stdlib.
    """
    pw = password.encode("utf-8") if isinstance(password, str) else password
    sp = salt.encode("ascii") if isinstance(salt, str) else salt
    magic = b"$apr1$"

    ctx = hashlib.md5(pw + magic + sp)
    alt = hashlib.md5(pw + sp + pw).digest()
    i = len(pw)
    while i > 0:
        ctx.update(alt[:i] if i < 16 else alt)
        i -= 16
    i = len(pw)
    while i:
        ctx.update(b"\x00" if (i & 1) else pw[:1])
        i >>= 1
    final = ctx.digest()
    for r in range(1000):
        c = hashlib.md5()
        c.update(pw if (r & 1) else final)
        if r % 3:
            c.update(sp)
        if r % 7:
            c.update(pw)
        c.update(final if (r & 1) else pw)
        final = c.digest()

    out = _to64((final[0] << 16) | (final[6] << 8) | final[12], 4)
    out += _to64((final[1] << 16) | (final[7] << 8) | final[13], 4)
    out += _to64((final[2] << 16) | (final[8] << 8) | final[14], 4)
    out += _to64((final[3] << 16) | (final[9] << 8) | final[15], 4)
    out += _to64((final[4] << 16) | (final[10] << 8) | final[5], 4)
    out += _to64(final[11], 2)
    return magic.decode() + salt + "$" + out


def verify_password(password: str, stored: str) -> bool:
    """Constant-time check of ``password`` against one ``htpasswd`` hash."""
    if not stored:
        return False
    if stored.startswith("$apr1$"):
        parts = stored.split("$")
        # ["", "apr1", salt, hash]
        if len(parts) < 4:
            return False
        salt = parts[2]
        return hmac.compare_digest(apr1_crypt(password, salt), stored)
    if stored.startswith("{SHA}"):
        digest = base64.b64encode(hashlib.sha1(password.encode("utf-8")).digest()).decode()
        return hmac.compare_digest("{SHA}" + digest, stored)
    if stored.startswith(("$2y$", "$2a$", "$2b$")):
        # bcrypt — only if a library is available; never silently pass.
        try:
            import bcrypt  # type: ignore

            return bcrypt.checkpw(password.encode("utf-8"), stored.encode("utf-8"))
        except Exception:
            try:
                from passlib.hash import bcrypt as _pb  # type: ignore

                return bool(_pb.verify(password, stored))
            except Exception:
                return False
    if stored.startswith(("$5$", "$6$", "$1$")):
        try:
            import crypt  # deprecated but present on 3.12

            return hmac.compare_digest(crypt.crypt(password, stored), stored)
        except Exception:
            return False
    # Plaintext ``user:password`` entry (discouraged, but supported).
    return hmac.compare_digest(password, stored)


def load_users(raw: str) -> dict:
    """Parse an ``htpasswd``-style ``user:hash`` blob into a dict.

    Entries may be separated by newlines and/or commas (Traefik's
    ``basicauth.users`` uses commas; ``htpasswd`` files use newlines). The first
    colon splits user from hash, so hashes containing ``$`` and ``/`` are safe.
    """
    users = {}
    if not raw:
        return users
    for chunk in raw.replace("\r", "\n").replace(",", "\n").split("\n"):
        entry = chunk.strip()
        if not entry or entry.startswith("#") or ":" not in entry:
            continue
        user, _, h = entry.partition(":")
        user = user.strip()
        if user:
            users[user] = h.strip()
    return users


def load_scopes(raw: str) -> dict:
    """Parse ``user:host`` entries into ``{user: {host, ...}}``.

    Same separators as :func:`load_users` (newlines and/or commas). A user may
    appear more than once to allow several hosts. Hosts are lowercased and
    compared without their port. The literal host ``*`` allows any host, which
    makes an entry explicit-but-unrestricted rather than a silent no-op.
    """
    scopes: dict[str, set] = {}
    if not raw:
        return scopes
    for chunk in raw.replace("\r", "\n").replace(",", "\n").split("\n"):
        entry = chunk.strip()
        if not entry or entry.startswith("#") or ":" not in entry:
            continue
        user, _, host = entry.partition(":")
        user, host = user.strip(), _normalize_host(host)
        if user and host:
            scopes.setdefault(user, set()).add(host)
    return scopes


def _normalize_host(host: str) -> str:
    """Lowercase a Host/X-Forwarded-Host value and strip its port."""
    host = (host or "").strip().lower()
    # Only the first entry of a comma-joined X-Forwarded-Host chain is the
    # client-facing host; the rest are proxy hops.
    host = host.split(",")[0].strip()
    if host.startswith("["):  # bracketed IPv6 literal, optionally :port
        return host.partition("]")[0] + "]"
    return host.partition(":")[0]


def host_allowed(user: str, host: str, scopes: dict) -> bool:
    """True if ``user`` may authenticate against ``host``.

    Users absent from ``scopes`` are unrestricted (opt-in scoping).
    """
    allowed = scopes.get(user)
    if not allowed:
        return True
    if "*" in allowed:
        return True
    return _normalize_host(host) in allowed


def check_basic_auth(authorization: str, users: dict):
    """Verify an ``Authorization: Basic`` header against the configured users.

    Returns the authenticated user name, or ``None`` when the header is absent,
    malformed, or the password does not match. The name is what lets the caller
    apply per-user host scoping.
    """
    if not authorization or not users:
        return None
    try:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "basic" or not token:
            return None
        decoded = base64.b64decode(token).decode("utf-8")
        user, _, password = decoded.partition(":")
    except Exception:
        return None
    stored = users.get(user)
    if stored is None:
        return None
    return user if verify_password(password, stored) else None


def _cn_matches(info_header: str, allowed_cn: str) -> bool:
    """Best-effort CN check against Traefik's passTLSClientCert *info* header."""
    if not allowed_cn:
        return True
    if not info_header:
        return False
    # Traefik renders subject info as e.g. Subject="CN=reto,O=Retinue";...
    needle = f"CN={allowed_cn}"
    return needle in info_header


def cert_fingerprint(cert_header_value: str) -> str:
    """SHA-256 fingerprint (lowercase hex) of the first certificate Traefik's
    passTLSClientCert forwarded (``pem: true``: URL-escaped base64 DER without
    the PEM delimiters, several certificates comma-separated). Empty when the
    value does not decode."""
    from urllib.parse import unquote

    first = unquote(cert_header_value or "").split(",")[0]
    body = "".join(
        line for line in first.replace("\r", "").split("\n") if line and not line.startswith("-----")
    ).strip().replace(" ", "")
    try:
        der = base64.b64decode(body + "=" * (-len(body) % 4), validate=True)
    except (ValueError, TypeError):
        return ""
    return hashlib.sha256(der).hexdigest() if der else ""


class RevokedCerts:
    """The revoked client certificates: a file of SHA-256 fingerprints, one
    per line (hex, colons allowed, anything after the first blank a comment;
    ``#`` starts a comment line). The bootstrapper writes it when a device is
    revoked; it is re-read whenever its mtime changes, so a revocation takes
    effect on the next request without a restart. Traefik itself checks no
    revocation lists. A missing file revokes nothing; a file that cannot be
    read keeps the last list read."""

    def __init__(self, path: str):
        self.path = path
        self._mtime = None
        self._set = frozenset()

    def _load(self):
        try:
            mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            self._mtime, self._set = None, frozenset()
            return
        if mtime == self._mtime:
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            return
        found = set()
        for line in lines:
            word = line.strip().split(" ")[0] if line.strip() else ""
            if word and not word.startswith("#"):
                found.add(word.replace(":", "").lower())
        self._mtime, self._set = mtime, frozenset(found)

    def __contains__(self, fingerprint) -> bool:
        self._load()
        return bool(fingerprint) and fingerprint in self._set


def decide(headers, users, *, cert_header: str, cert_info_header: str,
           allowed_cn: str = "", realm: str = "Retinue",
           scopes: dict | None = None,
           host_header: str = "X-Forwarded-Host",
           owner_header: str = "", owner_user: str = "",
           revoked=None):
    """Forward-auth decision.

    ``headers`` is a mapping-like object (case-insensitive ``.get``) of the
    incoming request headers that Traefik forwarded.

    Returns ``(status, response_headers)``. ``status`` 200 authorizes the
    request; 401 (with a ``WWW-Authenticate`` challenge) makes the browser prompt
    for a password — preserving basic auth as the fallback when no certificate is
    installed; 403 rejects a credential that is valid but not for this host (see
    ``scopes``) or a certificate whose CN is not allowed.

    ``owner_header``/``owner_user`` name the owner to a service that signs its
    user in from a proxy header (the shipped Forgejo: ``X-WEBAUTH-USER``). On
    a 200 for an *owner* credential (a client certificate, or a basic-auth user
    with no host scope) the response carries ``owner_header: owner_user``;
    Traefik copies it onto the request (``authResponseHeaders``). A scoped
    user, whatever host it is allowed on, never gets it: a password handed to
    a connector or a scanner must not open the owner's repositories. Both
    empty (the default) adds nothing.

    ``revoked`` (a ``RevokedCerts`` or any container of fingerprints) refuses
    a certificate whose fingerprint it holds, with 403.
    """
    owner = {owner_header: owner_user} if owner_header and owner_user else {}
    # 1. Client certificate (already CA-verified by Traefik if present).
    #
    # SECURITY: we trust the mere presence of this header. That is safe because
    # (a) Traefik's entrypoint strips X-Forwarded-Tls-Client-Cert(-Info) from any
    # request whose remote address it doesn't trust — by default, for every
    # client. That is entrypoint behaviour (forwardedHeaders), not something the
    # passTLSClientCert middleware does: the middleware only *adds* the header
    # when a certificate was actually presented, it never removes one. Never set
    # forwardedHeaders.insecure on the entrypoint serving this router, and if
    # forwardedHeaders.trustedIPs names an upstream proxy, that proxy must itself
    # drop these two headers from client traffic. (b) /auth is reachable only
    # through Traefik on the internal network (never published), so a client
    # cannot inject the header by calling /auth directly. The gateway cannot
    # re-prove private-key possession from a forwarded PEM, so this edge
    # guarantee is the boundary.
    cert = headers.get(cert_header, "") or ""
    if cert.strip():
        info = headers.get(cert_info_header, "") or ""
        if revoked is not None and cert_fingerprint(cert) in revoked:
            return 403, {}
        if _cn_matches(info, allowed_cn):
            return 200, dict(owner)
        # A certificate was presented but its CN is not allowed: reject outright
        # rather than fall back to a password prompt.
        return 403, {}

    # 2. Basic auth fallback, restricted to the user's allowed hosts.
    user = check_basic_auth(headers.get("Authorization", ""), users)
    if user is not None:
        host = headers.get(host_header, "") or headers.get("Host", "") or ""
        if host_allowed(user, host, scopes or {}):
            return 200, ({} if (scopes or {}).get(user) else dict(owner))
        # Correct password, wrong router. A 401 would only make the browser
        # re-offer the same credential, so refuse outright.
        return 403, {}

    return 401, {"WWW-Authenticate": f'Basic realm="{realm}"'}


def config_from_env() -> dict:
    """Build the auth configuration from environment variables."""
    raw_users = (
        os.environ.get("GATEWAY_BASIC_AUTH_USERS")
        or os.environ.get("TRAEFIK_BASIC_AUTH_USERS")
        or ""
    )
    return {
        "users": load_users(raw_users),
        "scopes": load_scopes(os.environ.get("GATEWAY_BASIC_AUTH_SCOPES", "")),
        "host_header": os.environ.get(
            "GATEWAY_FORWARDED_HOST_HEADER", "X-Forwarded-Host"
        ),
        "cert_header": os.environ.get(
            "GATEWAY_CLIENT_CERT_HEADER", "X-Forwarded-Tls-Client-Cert"
        ),
        "cert_info_header": os.environ.get(
            "GATEWAY_CLIENT_CERT_INFO_HEADER", "X-Forwarded-Tls-Client-Cert-Info"
        ),
        "allowed_cn": os.environ.get("GATEWAY_CLIENT_CERT_CN", ""),
        "realm": os.environ.get("GATEWAY_AUTH_REALM", "Retinue"),
        # The shipped Forgejo's owner (deploy/traefik/edge/forgejo.yml). The
        # header is only ever copied onto Forgejo's router; elsewhere Traefik
        # drops it with the rest of /auth's answer.
        "owner_header": "X-WEBAUTH-USER" if os.environ.get("FORGEJO_OWNER_USER") else "",
        "owner_user": os.environ.get("FORGEJO_OWNER_USER", ""),
        # Written by the bootstrapper's Devices card into the deployment
        # checkout, which this container mounts at /workspace/deployment.
        "revoked": RevokedCerts(os.environ.get(
            "GATEWAY_CLIENT_CERT_REVOKED_FILE",
            "/workspace/deployment/deploy/traefik/dynamic/revoked-client-certs.txt",
        )),
    }
