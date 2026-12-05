#!/usr/bin/env python3
"""email_client.py's IMAP socket timeout (EMAIL_IMAP_TIMEOUT_SECONDS): read
safely from the environment, passed to every connection, and a server that
does not answer surfaces as an EmailError — the error every caller (the CLI,
the web gateway's /sends handlers) already handles — not a bare OSError."""

import importlib.util
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_email_client():
    spec = importlib.util.spec_from_file_location(
        "email_client", SCRIPTS_DIR / "email_client.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Cfg:
    imap_host, imap_port, user, password = "imap.example.org", 993, "u", "p"


def test_timeout_from_the_environment(ec):
    for value, want in (("", 60.0), ("30", 30.0), (" 90 ", 90.0), ("0", 5.0),
                        ("nonsense", 60.0)):
        os.environ["EMAIL_IMAP_TIMEOUT_SECONDS"] = value
        assert ec._imap_timeout() == want, (value, ec._imap_timeout())
    os.environ.pop("EMAIL_IMAP_TIMEOUT_SECONDS", None)
    assert ec._imap_timeout() == 60.0
    print("PASS EMAIL_IMAP_TIMEOUT_SECONDS is read safely")


def test_a_server_that_does_not_answer_is_an_email_error(ec):
    real = ec.imaplib.IMAP4_SSL
    seen = {}

    def hangs(*args, **kwargs):
        seen.update(kwargs)
        raise TimeoutError("timed out")

    class LoginHangs:
        def __init__(self, *args, **kwargs):
            pass

        def login(self, user, password):
            raise TimeoutError("timed out")

    try:
        ec.imaplib.IMAP4_SSL = hangs
        try:
            ec.imap_connect(_Cfg())
            raise AssertionError("no error")
        except ec.EmailError as exc:
            assert "imap.example.org" in str(exc), exc
        assert seen.get("timeout") == ec.IMAP_TIMEOUT_SECONDS, seen
        ec.imaplib.IMAP4_SSL = LoginHangs
        try:
            ec.imap_connect(_Cfg())
            raise AssertionError("no error")
        except ec.EmailError as exc:
            assert "login" in str(exc), exc
    finally:
        ec.imaplib.IMAP4_SSL = real
    print("PASS a hanging IMAP server is an EmailError")


def main():
    ec = _load_email_client()
    test_timeout_from_the_environment(ec)
    test_a_server_that_does_not_answer_is_an_email_error(ec)
    print("all email IMAP timeout tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
