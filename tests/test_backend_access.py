"""Only the app's own window may use the local backend."""

import asyncio

import pytest

from backend import security, server

TOKEN = server._API_TOKEN
APP = "http://tauri.localhost"


def call(path, method="GET", headers=None, kind="http", subprotocols=()):
    """Drive the real app through ASGI. Returns the messages it sent."""
    headers = {"host": "127.0.0.1:8756", **(headers or {})}
    scope = {"type": kind, "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8756)}
    if kind == "http":
        scope["method"] = method
        incoming = [{"type": "http.request", "body": b"", "more_body": False}]
    else:
        scope["subprotocols"] = list(subprotocols)
        incoming = [{"type": "websocket.connect"}, {"type": "websocket.disconnect", "code": 1000}]
    sent = []

    async def receive():
        return incoming.pop(0) if incoming else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(server.app(scope, receive, send))
    return sent


def status(*args, **kwargs):
    return call(*args, **kwargs)[0]["status"]


def test_app_window_is_let_in():
    sent = call("/api/builds", headers={"X-KMI-Token": TOKEN, "Origin": APP})
    assert sent[0]["status"] == 200
    assert dict(sent[0]["headers"])[b"access-control-allow-origin"] == APP.encode()


@pytest.mark.parametrize("headers", [{}, {"X-KMI-Token": ""}, {"X-KMI-Token": "wrong"},
                                     {"Origin": APP}, {"X-KMI-Token": "caf\u00e9"}])
@pytest.mark.parametrize("path", ["/api/status", "/api/settings", "/api/nexus/oauth", "/openapi.json"])
def test_requests_without_the_token_are_refused(path, headers):
    assert status(path, headers=headers) == 401


def test_another_program_cannot_start_a_nexus_sign_in(monkeypatch):
    monkeypatch.setattr(server._nexus_oauth, "begin", lambda: pytest.fail("must not start"))
    assert status("/api/nexus/oauth/start", method="POST") == 401


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:9999"])
def test_other_web_pages_are_refused_even_with_the_token(origin):
    sent = call("/api/builds", headers={"X-KMI-Token": TOKEN, "Origin": origin})
    assert sent[0]["status"] == 403
    assert b"access-control-allow-origin" not in dict(sent[0]["headers"])


def test_preflight_only_passes_for_the_app():
    ask = {"Access-Control-Request-Method": "POST",
           "Access-Control-Request-Headers": "content-type,x-kmi-token"}
    assert status("/api/login", method="OPTIONS", headers={**ask, "Origin": APP}) == 200
    assert status("/api/login", method="OPTIONS",
                  headers={**ask, "Origin": "https://evil.example"}) == 400


def test_other_host_names_are_refused():
    assert status("/api/builds", headers={"X-KMI-Token": TOKEN, "host": "evil.example:8756"}) == 400


def test_sign_in_callback_works_without_the_token_but_needs_the_state():
    sent = call(server._nexus_oauth.CALLBACK_PATH)
    assert sent[0]["status"] == 400
    assert b"out of date" in sent[1]["body"]
    assert status(server._nexus_oauth.CALLBACK_PATH, method="POST") == 401


def test_websocket_needs_the_token():
    good = call("/ws", kind="websocket", subprotocols=["kmi", TOKEN], headers={"Origin": APP})
    assert good[0]["type"] == "websocket.accept" and good[0]["subprotocol"] == "kmi"
    for offered, origin in ((["kmi"], APP), (["kmi", "wrong"], APP), ([], APP),
                            (["kmi", TOKEN], "https://evil.example")):
        sent = call("/ws", kind="websocket", subprotocols=offered, headers={"Origin": origin})
        assert [m["type"] for m in sent] == ["websocket.close"]


def test_token_is_not_passed_on_to_programs_the_backend_starts(monkeypatch):
    monkeypatch.setenv(security.TOKEN_ENV, "from-the-shell")
    assert security.take_token() == ("from-the-shell", True)
    assert security.TOKEN_ENV not in security.os.environ
    made, given = security.take_token()
    assert len(made) >= 32 and not given


def test_packaged_app_does_not_trust_the_dev_server(monkeypatch):
    monkeypatch.delenv(security.DEV_ORIGINS_ENV, raising=False)
    monkeypatch.setattr(security.sys, "frozen", True, raising=False)
    assert security.allowed_origins() == ["http://tauri.localhost", "tauri://localhost"]
