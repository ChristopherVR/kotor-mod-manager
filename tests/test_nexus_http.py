"""The player's Nexus sign-in is only ever sent to approved Nexus endpoints."""

import email.message
import io
import json
import urllib.request
import urllib.response

import pytest

from scraper import nexus, nexus_http

API = "https://api.nexusmods.com"
FILES = f"{API}/v1/games/kotor/mods/12/files.json"


@pytest.mark.parametrize("url", [
    f"{API}/v1/users/validate.json",
    FILES,
    f"{API}/v1/games/kotor2/mods/12/files/34.json",
    f"{API}/v1/games/kotor/mods/12/files/34/download_link.json?key=a-b&expires=1",
    f"{API}/v1/games/kotor/mods/md5_search/{'a' * 32}.json",
    f"{API}/v2/graphql",
    "https://users.nexusmods.com/oauth/token",
    "https://users.nexusmods.com/oauth/revoke",
    "https://users.nexusmods.com/oauth/discovery/keys",
])
def test_endpoints_the_app_uses_are_approved(url):
    assert nexus_http.is_approved(url)


@pytest.mark.parametrize("url", [
    "http://api.nexusmods.com/v1/users/validate.json",
    "https://api.nexusmods.com:8443/v1/users/validate.json",
    "https://api.nexusmods.com.evil.example/v1/users/validate.json",
    "https://api.nexusmods.com@evil.example/v1/users/validate.json",
    "https://evil.example/v1/users/validate.json",
    "https://search.nexusmods.com/mods?terms=x",
    "https://www.nexusmods.com/kotor/mods/1",
    f"{API}/v1/users/validate.json?x=1",
    f"{API}/v1/users/validate.json#x",
    f"{API}/v1/games/skyrim/mods/12/files.json",
    f"{API}/v1/games/kotor/mods/../../users/files.json",
    f"{API}/v1/user/endorsements.json",
])
def test_anything_else_is_refused_before_the_sign_in_is_read(url):
    class Untouched(nexus.OAuthCredential):
        def headers(self):
            pytest.fail("must not read the token")

    assert not nexus_http.is_approved(url)
    with pytest.raises(nexus_http.UnapprovedEndpoint):
        nexus._get_json(url, Untouched())
    with pytest.raises(nexus_http.UnapprovedEndpoint):
        nexus_http.open_approved(urllib.request.Request(url))


@pytest.fixture
def redirecting(monkeypatch):
    """Answer the first request with a redirect; record everything sent."""
    sent = []

    def setup(target, code=302):
        class FakeNexus(urllib.request.HTTPSHandler):
            def https_open(self, req):
                sent.append((req.full_url, req.get_header("Authorization")))
                headers = email.message.Message()
                first = len(sent) == 1
                if first:
                    headers["Location"] = target
                r = urllib.response.addinfourl(io.BytesIO(b'{"files": []}'), headers,
                                               req.full_url, code if first else 200)
                r.msg = "Found" if first else "OK"
                return r
        monkeypatch.setattr(nexus_http, "_handlers",
                            lambda: [FakeNexus(), nexus_http._ApprovedRedirects()])
        return sent
    return setup


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("target", [
    "https://evil.example/v1/users/validate.json",
    "http://api.nexusmods.com/v1/users/validate.json",
    "https://users.nexusmods.com/oauth/token",
    "/v1/user/endorsements.json",
])
def test_a_redirect_never_takes_the_token_elsewhere(redirecting, target, code):
    sent = redirecting(target, code)
    with pytest.raises(nexus_http.UnapprovedEndpoint):
        nexus._get_json(FILES, "secret")
    assert sent == [(FILES, "Bearer secret")]


def test_a_redirect_within_the_approved_api_still_works(redirecting):
    target = f"{API}/v1/games/kotor/mods/99/files.json"
    sent = redirecting(target)
    assert nexus._get_json(FILES, "secret") == {"files": []}
    assert [u for u, _ in sent] == [FILES, target]


def _search(monkeypatch, *found):
    asked = []

    def answer(req, timeout=0):
        asked.append(req)
        reply = io.BytesIO(json.dumps({"data": {"mods": {"nodes": [
            {"modId": i, "name": n} for i, n in found]}}}).encode())
        reply.headers = {}
        return reply
    monkeypatch.setattr(nexus_http, "open_approved", answer)
    return asked


def test_name_search_uses_the_public_api_without_the_sign_in(monkeypatch):
    asked = _search(monkeypatch, (5, "Sky Boxes HD"), (7, "sky boxes"))
    assert nexus.search_by_name("Sky Boxes", "KOTOR1") == "https://www.nexusmods.com/kotor/mods/7"
    assert asked[0].full_url == f"{API}/v2/graphql"
    assert asked[0].get_header("Authorization") is None


def test_name_search_does_not_guess(monkeypatch):
    _search(monkeypatch, (5, "Sky Boxes HD"), (7, "Sky Boxes II"))
    assert nexus.search_by_name("Sky Boxes", "KOTOR1") is None
    _search(monkeypatch)
    assert nexus.search_by_name("Sky Boxes", "KOTOR1") is None
