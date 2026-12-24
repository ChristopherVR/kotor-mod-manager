"""
The only way this app sends a player's Nexus credentials over the network.

Requests that carry the access token, a sign-in code or a refresh token go
through `open_approved`, which refuses any address that is not on the short list
of Nexus endpoints the app uses. Redirects are held to the same list and must
stay on the same origin, so an `Authorization` header can never follow one to
another site. File downloads come from CDN links, carry no credentials, and do
not go through here.
"""

from __future__ import annotations

import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

_GAME = r"games/(?:kotor|kotor2)/mods"
_APPROVED = re.compile(
    r"https://api\.nexusmods\.com/(?:"
    r"v1/users/validate\.json"
    rf"|v1/{_GAME}/[0-9]+/files\.json"
    rf"|v1/{_GAME}/[0-9]+/files/[0-9]+\.json"
    rf"|v1/{_GAME}/[0-9]+/files/[0-9]+/download_link\.json(?:\?[^#\s]*)?"
    rf"|v1/{_GAME}/md5_search/[0-9a-fA-F]{{32}}\.json"
    r"|v2/graphql"
    r")"
    r"|https://users\.nexusmods\.com/oauth/(?:token|revoke|discovery/keys)")


class UnapprovedEndpoint(urllib.error.URLError):
    """A request, or a redirect, pointed somewhere credentials must not go."""


def is_approved(url: str) -> bool:
    return _APPROVED.fullmatch(url) is not None


def _refuse(url: str) -> UnapprovedEndpoint:
    host = urllib.parse.urlsplit(url).hostname or "an unknown address"
    return UnapprovedEndpoint(f"not an approved Nexus Mods address ({host})")


class _ApprovedRedirects(urllib.request.HTTPRedirectHandler):
    """urllib copies every header onto a redirect, so check where it leads."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if (old.scheme, old.netloc) != (new.scheme, new.netloc) or not is_approved(newurl):
            raise _refuse(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_ssl_context: Optional[ssl.SSLContext] = None


def tls() -> ssl.SSLContext:
    """Trust the certificates shipped with the app as well as the computer's own.

    Windows only fetches some root certificates when a browser first needs them,
    so on some PCs its list lacks the one Nexus uses. The computer's list is still
    needed for antivirus tools and networks that add their own certificate.
    """
    global _ssl_context
    if _ssl_context is None:
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx.load_verify_locations(cafile=certifi.where())
        except (ImportError, OSError):
            pass
        _ssl_context = ctx
    return _ssl_context


def _handlers() -> list:
    return [urllib.request.HTTPSHandler(context=tls()), _ApprovedRedirects()]


def open_approved(req: urllib.request.Request, timeout: float = 10):
    """Send a request to an approved Nexus endpoint, or raise UnapprovedEndpoint."""
    if not is_approved(req.full_url):
        raise _refuse(req.full_url)
    return urllib.request.build_opener(*_handlers()).open(req, timeout=timeout)
