"""Checking the Nexus sign-in: each kind of failure gets its own reason."""
import json
import socket
import ssl
import urllib.error

import pytest

from scraper import nexus


@pytest.mark.parametrize("failure, reason", [
    (urllib.error.HTTPError("u", 401, "Unauthorized", {}, None), "rejected"),
    (urllib.error.HTTPError("u", 403, "Forbidden", {}, None), "nexus_unavailable"),
    (urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None), "rate_limited"),
    (urllib.error.HTTPError("u", 503, "Unavailable", {}, None), "nexus_unavailable"),
    (urllib.error.URLError(ssl.SSLCertVerificationError("no issuer")), "certificate"),
    (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "connection"),
    (TimeoutError("timed out"), "connection"),
    (json.JSONDecodeError("not json", "<html>", 0), "nexus_unavailable"),
])
def test_each_failure_has_its_own_reason(monkeypatch, failure, reason):
    def fail(*a, **k):
        raise failure
    monkeypatch.setattr(nexus.nexus_http, "open_approved", fail)
    assert nexus.validate("token")["error"] == reason


def test_not_signed_in_is_not_sent(monkeypatch):
    monkeypatch.setattr(nexus.nexus_http, "open_approved",
                        lambda *a, **k: pytest.fail("should not contact Nexus"))
    assert nexus.validate(None) == {"ok": False, "error": "not_signed_in"}


def test_bundled_certificates_cover_a_computer_without_its_own(monkeypatch):
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", lambda *a, **k: None)
    monkeypatch.setattr(nexus.nexus_http, "_ssl_context", None)
    ctx = nexus.nexus_http.tls()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert any("ISRG Root X1" in str(c["subject"]) for c in ctx.get_ca_certs())
