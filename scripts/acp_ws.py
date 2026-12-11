#!/usr/bin/env python3
"""WebSocket transport for the Agent Client Protocol, both ends, stdlib only.

ACP is JSON-RPC over an agent's stdio, one message per line. An ACP client
(an editor, a script) therefore starts a *command* — and the agent it wants
runs in a Retinue container it cannot start a command in. This module is the
wire between the two:

- **Server side** (`accept`): the web gateway upgrades `GET /acp` to a
  WebSocket and carries one ACP message per text frame to and from an agent
  it starts itself (web-gateway.py, `_handle_acp_endpoint`).
- **Client side** (`python3 acp_ws.py --url wss://<dashboard>/acp …`): the
  command an ACP client is configured to start. It connects to that endpoint
  — through the deployment's edge, with the same client certificate or
  password the dashboard asks for — and bridges its own stdin/stdout to it.
  Copy this one file to the machine the client runs on; it needs nothing but
  Python 3.8+.

      python3 acp_ws.py --url wss://dash.example.org/acp \\
          --cert ~/.config/retinue/client.pem --key ~/.config/retinue/client.key

  Every option also reads an environment variable (RETINUE_ACP_URL, …_CERT,
  …_KEY, …_CAFILE, …_BASIC), so a client's agent entry can be the bare
  command.

Only what ACP needs of RFC 6455: text frames (a fragmented message is put
back together), ping/pong, close. No extensions, no compression.

Design, and what the endpoint lets a client do: docs/dashboard.md, "The ACP
endpoint".
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.parse

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE_BYTES = 64 * 1024 * 1024   # a prompt may carry an image
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class Closed(Exception):
    """The peer closed the connection, or broke the protocol."""


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()


class WebSocket:
    """One open connection. `reader` has `read(n)`, `writer` has `write` and
    `flush`; `mask` is True for the client end, which must mask what it sends.
    Sends are serialized, so a pinger thread may share the connection."""

    def __init__(self, reader, writer, *, mask: bool):
        self._reader, self._writer, self._mask = reader, writer, mask
        self._send_lock = threading.Lock()
        self.closed = False
        # When the peer was last heard from (any frame, a pong included): what
        # tells a quiet connection from one whose other end is gone.
        self.last_heard = time.monotonic()

    def _read_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            try:
                chunk = self._reader.read(n - len(data))
            except (OSError, ValueError) as exc:
                raise Closed(str(exc)) from exc
            if not chunk:
                raise Closed("connection lost")
            data += chunk
        return data

    def _send_frame(self, opcode: int, payload: bytes, *, wait: bool = True) -> None:
        head = bytes([0x80 | opcode])
        size = len(payload)
        flag = 0x80 if self._mask else 0
        if size < 126:
            head += bytes([flag | size])
        elif size < 65536:
            head += bytes([flag | 126]) + struct.pack(">H", size)
        else:
            head += bytes([flag | 127]) + struct.pack(">Q", size)
        if self._mask:
            key = os.urandom(4)
            head += key
            payload = _xor(payload, key)
        if not self._send_lock.acquire(blocking=wait):
            return
        try:
            self._writer.write(head + payload)
            self._writer.flush()
        except (OSError, ValueError) as exc:
            self.closed = True
            raise Closed(str(exc)) from exc
        finally:
            self._send_lock.release()

    def send_text(self, text: str) -> None:
        self._send_frame(OP_TEXT, text.encode("utf-8"))

    def ping(self) -> None:
        """A ping, unless a send is under way: that one may be stuck on a
        peer that stopped reading, and a pinger must never wait behind it."""
        self._send_frame(OP_PING, b"", wait=False)

    def recv_text(self) -> str:
        """The next message; raises Closed when the peer is gone."""
        parts: list[bytes] = []
        total = 0
        while True:
            first, second = self._read_exact(2)
            opcode, fin = first & 0x0F, bool(first & 0x80)
            masked, size = bool(second & 0x80), second & 0x7F
            # RFC 6455 5.1-5.5: a client masks every frame and a server none;
            # no extension is negotiated, so the RSV bits are 0; a control
            # frame is final and at most 125 bytes; a continuation continues a
            # message and only a continuation does. Checked before any payload
            # is read, so a bad frame costs nothing.
            control = opcode >= 0x8
            if (masked == self._mask or first & 0x70
                    or (control and (not fin or size > 125))
                    or (not control and (opcode == OP_CONT) != bool(parts))):
                self.close(1002)
                raise Closed("protocol error")
            if size == 126:
                size = struct.unpack(">H", self._read_exact(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._read_exact(8))[0]
            if size > MAX_MESSAGE_BYTES:
                self.close(1009)
                raise Closed("message too large")
            key = self._read_exact(4) if masked else b""
            payload = self._read_exact(size)
            self.last_heard = time.monotonic()
            if masked:
                payload = _xor(payload, key)
            if opcode == OP_PING:
                self._send_frame(OP_PONG, payload)
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                self.close()
                raise Closed("closed by peer")
            if opcode in (OP_TEXT, OP_BINARY, OP_CONT):
                total += len(payload)
                if total > MAX_MESSAGE_BYTES:
                    self.close(1009)
                    raise Closed("message too large")
                parts.append(payload)
                if fin:
                    try:
                        return b"".join(parts).decode("utf-8")
                    except UnicodeDecodeError as exc:
                        self.close(1007)
                        raise Closed("not UTF-8") from exc
                continue
            self.close(1002)
            raise Closed(f"unknown opcode {opcode}")

    def close(self, code: int = 1000) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._send_frame(OP_CLOSE, struct.pack(">H", code))
        except Closed:
            pass


def _xor(data: bytes, key: bytes) -> bytes:
    if not data:
        return data
    repeated = (key * (len(data) // 4 + 1))[:len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(repeated, "big")).to_bytes(len(data), "big")


def is_upgrade(headers) -> bool:
    """Whether request headers ask for a WebSocket, of the one version there
    is (13, RFC 6455 4.2.1); anything else is answered 426."""
    connection = (headers.get("Connection") or "").lower()
    return ("upgrade" in connection
            and (headers.get("Upgrade") or "").lower() == "websocket"
            and bool(headers.get("Sec-WebSocket-Key"))
            and (headers.get("Sec-WebSocket-Version") or "").strip() == "13")


def accept(handler) -> WebSocket:
    """Answer a BaseHTTPRequestHandler's upgrade request and return the open
    connection. The caller has checked `is_upgrade(handler.headers)` and
    everything about who is asking."""
    key = handler.headers.get("Sec-WebSocket-Key").strip()
    handler.wfile.write((
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n").encode("ascii"))
    handler.wfile.flush()
    handler.close_connection = True
    return WebSocket(handler.rfile, handler.wfile, mask=False)


# ── The client end ───────────────────────────────────────────────────────────

def connect(url: str, *, cert: str | None = None, key: str | None = None,
            cafile: str | None = None, basic: str | None = None,
            timeout: float = 30.0) -> WebSocket:
    """Open a WebSocket to `url` (ws:// or wss://). `cert`/`key` are a client
    certificate and its key in PEM form, `basic` a `user:password` for an edge
    that asks for one. Raises Closed with the server's status line when the
    upgrade is refused."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("ws", "wss") or not parts.hostname:
        raise Closed(f"not a ws:// or wss:// URL: {url}")
    port = parts.port or (443 if parts.scheme == "wss" else 80)
    raw = socket.create_connection((parts.hostname, port), timeout=timeout)
    if parts.scheme == "wss":
        context = ssl.create_default_context(cafile=cafile)
        if cert:
            context.load_cert_chain(cert, key)
        raw = context.wrap_socket(raw, server_hostname=parts.hostname)
    raw.settimeout(None)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    nonce = base64.b64encode(os.urandom(16)).decode()
    host = parts.hostname if port in (80, 443) else f"{parts.hostname}:{port}"
    lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket",
             "Connection: Upgrade", f"Sec-WebSocket-Key: {nonce}",
             "Sec-WebSocket-Version: 13"]
    if basic:
        lines.append("Authorization: Basic " + base64.b64encode(basic.encode()).decode())
    raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
    reader = raw.makefile("rb")
    status = reader.readline().decode("latin-1").strip()
    headers = {}
    while True:
        line = reader.readline().decode("latin-1")
        if line in ("\r\n", "\n", ""):
            break
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    if " 101 " not in f"{status} ":
        length = int(headers.get("content-length") or 0)
        body = reader.read(min(length, 2000)).decode("utf-8", "replace") if length else ""
        raw.close()
        raise Closed(f"the server refused the connection: {status} {body}".strip())
    if headers.get("sec-websocket-accept") != accept_key(nonce):
        raw.close()
        raise Closed("the server's handshake does not match")
    return WebSocket(reader, raw.makefile("wb"), mask=True)


def bridge(ws: WebSocket, stdin=None, stdout=None) -> int:
    """Carry lines from `stdin` to the connection and messages from it to
    `stdout`, until either side ends. What an ACP client talks to."""
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout.buffer

    def outbound() -> None:
        try:
            for line in stdin:
                text = line.decode("utf-8", "replace").strip()
                if text:
                    ws.send_text(text)
        except Closed:
            pass
        ws.close()

    threading.Thread(target=outbound, daemon=True).start()
    try:
        while True:
            message = ws.recv_text()
            stdout.write(message.replace("\n", " ").encode("utf-8") + b"\n")
            stdout.flush()
    except Closed:
        return 0
    except (OSError, ValueError):
        return 0


def main(argv: list[str] | None = None) -> int:
    env = os.environ
    ap = argparse.ArgumentParser(
        description="Bridge an ACP client's stdio to a Retinue dashboard's /acp endpoint.")
    ap.add_argument("--url", default=env.get("RETINUE_ACP_URL"),
                    help="wss://<dashboard host>/acp (or RETINUE_ACP_URL)")
    ap.add_argument("--cert", default=env.get("RETINUE_ACP_CERT"),
                    help="client certificate, PEM (or RETINUE_ACP_CERT)")
    ap.add_argument("--key", default=env.get("RETINUE_ACP_KEY"),
                    help="its private key, PEM, when not in the same file (or RETINUE_ACP_KEY)")
    ap.add_argument("--cafile", default=env.get("RETINUE_ACP_CAFILE"),
                    help="CA bundle for a dashboard with a private CA (or RETINUE_ACP_CAFILE)")
    ap.add_argument("--basic", default=env.get("RETINUE_ACP_BASIC"),
                    help="user:password where the edge asks for one (or RETINUE_ACP_BASIC; "
                         "prefer the variable: a command line is visible to other users)")
    args = ap.parse_args(argv)
    if not args.url:
        ap.error("--url (or RETINUE_ACP_URL) is required")
    try:
        ws = connect(args.url, cert=args.cert, key=args.key, cafile=args.cafile,
                     basic=args.basic)
    except (Closed, OSError, ssl.SSLError) as exc:
        print(f"acp_ws: {exc}", file=sys.stderr)
        return 1
    return bridge(ws)


if __name__ == "__main__":
    sys.exit(main())
