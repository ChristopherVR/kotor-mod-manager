"""
Keeps the local backend private to the app's own window.

Anything on the computer, web pages included, can reach a port on 127.0.0.1. So
every request must carry the access token that the desktop shell makes at each
launch and shares only with its own window and this process:

* REST calls send it in the `X-KMI-Token` header.
* The WebSocket cannot send headers from a browser, so it offers the token as a
  subprotocol. It is never put in a URL, where it could end up in a log.

Requests from a web page that is not the app, or addressed to another host name
(DNS rebinding), are refused as well. The one open path is the Nexus sign-in
callback, which the player's browser visits; it is protected by its one-time
`state` value instead.
"""

from __future__ import annotations

import hmac
import os
import secrets
import sys
from typing import Iterable

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

TOKEN_ENV = "KMI_API_TOKEN"
DEV_ORIGINS_ENV = "KMI_DEV_ORIGINS"
TOKEN_HEADER = "X-KMI-Token"
WS_PROTOCOL = "kmi"

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
# Where the packaged app's window is served from (Windows, then Linux/macOS).
_APP_ORIGINS = ["http://tauri.localhost", "tauri://localhost"]
# The Vite dev server, only for a backend run from source or by `tauri dev`.
_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def take_token() -> tuple[str, bool]:
    """(token, given): the shell's token, or a fresh one if none was passed.

    It is removed from the environment so the patchers and mod installers this
    process starts do not inherit it."""
    given = os.environ.pop(TOKEN_ENV, "").strip()
    return (given, True) if given else (secrets.token_urlsafe(32), False)


def allowed_origins() -> list[str]:
    dev = os.environ.get(DEV_ORIGINS_ENV) == "1" or not getattr(sys, "frozen", False)
    return _APP_ORIGINS + (_DEV_ORIGINS if dev else [])


class RequireAppToken:
    """ASGI middleware refusing HTTP and WebSocket calls that are not the app's."""

    def __init__(self, app, token: str, origins: Iterable[str],
                 open_paths: Iterable[str] = ()) -> None:
        if not token:
            raise ValueError("an access token is required")
        self.app = app
        self._token = token.encode("utf-8")
        self._origins = frozenset(origins)
        self._open_paths = frozenset(open_paths)

    def _token_ok(self, value: str) -> bool:
        return hmac.compare_digest(value.encode("utf-8"), self._token)

    def _refusal(self, scope) -> tuple[int, str] | None:
        headers = Headers(scope=scope)
        if scope["type"] == "http" and scope["method"] == "GET" \
                and scope["path"] in self._open_paths:
            return None
        origin = headers.get("origin")
        if origin is not None and origin not in self._origins:
            return 403, "origin_not_allowed"
        if scope["type"] == "websocket":
            offered = scope.get("subprotocols") or []
            ok = len(offered) == 2 and offered[0] == WS_PROTOCOL and self._token_ok(offered[1])
        else:
            ok = self._token_ok(headers.get(TOKEN_HEADER, ""))
        return None if ok else (401, "not_authorized")

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        refusal = self._refusal(scope)
        if refusal is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 1008})
        else:
            code, error = refusal
            await JSONResponse({"ok": False, "error": error}, status_code=code)(
                scope, receive, send)
