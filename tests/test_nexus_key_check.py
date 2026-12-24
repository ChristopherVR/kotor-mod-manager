"""Checking a Nexus key: each kind of failure gets its own reason, and stray
characters from copying the key do not break it."""
import io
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
    assert nexus.validate("KEY")["error"] == reason


def test_unusable_keys_are_not_sent(monkeypatch):
    monkeypatch.setattr(nexus.nexus_http, "open_approved",
                        lambda *a, **k: pytest.fail("should not contact Nexus"))
    assert nexus.validate(" \n\u200b")["error"] == "no_key"
    assert nexus.validate("caf\u00e9") == {"ok": False, "error": "bad_characters"}


def test_stray_characters_are_removed_before_sending(monkeypatch):
    class Reply(io.BytesIO):
        headers = {}
    sent = []

    def answer(req, timeout=0, context=None):
        sent.append(req.get_header("Apikey"))
        return Reply(b'{"name": "Player"}')

    monkeypatch.setattr(nexus.nexus_http, "open_approved", answer)
    assert nexus.validate("\ufeff ab+/\r\ncd\u200b--ef==\u00a0")["ok"]
    assert sent == ["ab+/cd--ef=="]


def test_saving_settings_cleans_the_key(monkeypatch):
    from backend import server
    from backend.models import SettingsModel
    saved = {}
    monkeypatch.setattr(server.cfg, "load", dict)
    monkeypatch.setattr(server.cfg, "save", saved.update)
    server.set_settings(SettingsModel(nexus_api_key="ab\ncd\u200b"))
    assert saved["nexus_api_key"] == "abcd"


def test_bundled_certificates_cover_a_computer_without_its_own(monkeypatch):
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", lambda *a, **k: None)
    monkeypatch.setattr(nexus.nexus_http, "_ssl_context", None)
    ctx = nexus.nexus_http.tls()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert any("ISRG Root X1" in str(c["subject"]) for c in ctx.get_ca_certs())


def test_a_new_key_does_not_show_the_previous_accounts_allowance(monkeypatch):
    from backend import server
    from backend.models import SettingsModel
    saved = {"nexus_api_key": "first"}
    monkeypatch.setattr(server.cfg, "load", lambda: dict(saved))
    monkeypatch.setattr(server.cfg, "save", saved.update)
    monkeypatch.setattr(nexus, "_limits", {"daily_remaining": "3"})
    server.set_settings(SettingsModel(nexus_api_key="first", language="de"))
    assert nexus.rate_limits() == {"daily_remaining": 3}
    server.set_settings(SettingsModel(nexus_api_key="second"))
    assert nexus.rate_limits() == {}


def test_a_busy_nexus_leaves_the_saved_key_alone(monkeypatch):
    from backend import server
    monkeypatch.setattr(server.cfg, "load", lambda: {"nexus_api_key": "KEY"})
    monkeypatch.setattr(server.cfg, "save", lambda c: pytest.fail("must not change settings"))

    def busy(*a, **k):
        raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
    monkeypatch.setattr(nexus.nexus_http, "open_approved", busy)
    assert server.nexus_validate()["error"] == "rate_limited"
    assert server._nexus_key_set()


def test_settings_asks_nexus_about_a_key_only_once(monkeypatch):
    from backend import server
    conf = {"nexus_api_key": "first"}
    replies = {"first": {"ok": True, "name": "Revan", "is_premium": True},
               "second": {"ok": True, "name": "Bastila", "is_premium": False}}
    asked = []
    monkeypatch.setattr(server.cfg, "load", lambda: dict(conf))
    monkeypatch.setattr(server, "_nexus_account", {})
    monkeypatch.setattr(nexus, "_limits", {})
    monkeypatch.setattr(nexus, "validate", lambda key: asked.append(key) or replies[key])

    revan = {"ok": True, "name": "Revan", "is_premium": True, "limits": {}}
    for _ in range(3):
        assert server.nexus_validate() == revan
    assert asked == ["first"]
    # Saving checks again, but a busy Nexus does not undo an accepted key.
    replies["first"] = {"ok": False, "error": "rate_limited"}
    assert server.nexus_validate(refresh=True) == revan
    # Another key is another account.
    conf["nexus_api_key"] = "second"
    assert server.nexus_validate()["name"] == "Bastila"
    # A refused key is never remembered.
    replies["second"] = {"ok": False, "error": "rejected"}
    assert server.nexus_validate(refresh=True)["error"] == "rejected"
    assert server.nexus_validate()["error"] == "rejected"
    assert asked == ["first", "first", "second", "second", "second"]
