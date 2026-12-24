"""The "View on Nexus Mods" link comes from the Nexus API, never from reading web pages."""

import urllib.request

import pytest
import requests

from backend import server
from scraper import nexus

SEARCH = "https://www.nexusmods.com/kotor/search/?gsearch=Sky+Boxes&gsearchtype=mods"


@pytest.fixture(autouse=True)
def no_web_pages(monkeypatch):
    monkeypatch.setattr(server, "_NEXUS_CACHE", {})
    monkeypatch.setattr(server, "_write_json_cache", lambda *a: None)
    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: pytest.fail("read a web page"))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("read a web page"))


def test_a_failed_search_links_to_the_search_page_and_is_tried_again(monkeypatch):
    def offline(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(nexus.nexus_http, "open_approved", offline)
    assert server._resolve_nexus_url("Sky Boxes", "KOTOR1") == SEARCH
    monkeypatch.setattr(nexus, "search_by_name", lambda *a: "https://www.nexusmods.com/kotor/mods/7")
    assert server._resolve_nexus_url("Sky Boxes", "KOTOR1").endswith("/mods/7")


def test_a_match_is_remembered(monkeypatch):
    calls = []
    monkeypatch.setattr(nexus, "search_by_name",
                        lambda *a: calls.append(a) or "https://www.nexusmods.com/kotor/mods/7")
    for _ in range(2):
        assert server._resolve_nexus_url("Sky Boxes", "KOTOR1").endswith("/mods/7")
    assert len(calls) == 1


def test_a_mod_without_a_name_links_to_the_mod_list():
    assert server._resolve_nexus_url("", "KOTOR1") == "https://www.nexusmods.com/kotor/mods/"
