"""The player's own builds: official ones combined, with mods added and removed."""

import json

import pytest

import config as cfg
from installer import build_overrides, build_plan
from installer.build_plan import BuildError
from scraper.build_scraper import BuildMod


def m(file_id, build, order, name=""):
    return BuildMod(install_order=order, file_id=file_id, slug="s", name=name or f"Mod {file_id}",
                    url="https://deadlystream.com/files/file/1-s/", game="KOTOR1", section="",
                    category="", note="", option_hint="", install_method_hint="", build_key=build,
                    guide_index=order)


FULL = [m(i, "k1_full", n) for n, i in enumerate(["1", "2", "3", "4"], 1)]
SPOILER_FREE = [m(i, "k1_spoilerfree", n) for n, i in enumerate(["0", "2", "2b", "4", "5"], 1)]
LISTS = {"k1_full": FULL, "k1_spoilerfree": SPOILER_FREE}


def build(**kw):
    return {"key": "custom_x", "label": "Mine", "game": "KOTOR1", "url": "", **kw}


def ids(b):
    return [x.file_id for x in build_plan.resolve(b, LISTS.__getitem__)]


def test_two_builds_combine_without_repeats_and_keep_both_orders():
    got = ids(build(sources=["k1_full", "k1_spoilerfree"]))
    assert got == ["0", "1", "2", "2b", "3", "4", "5"]


def test_each_mod_keeps_the_rules_of_the_build_it_came_from():
    mods = build_plan.resolve(build(sources=["k1_full", "k1_spoilerfree"]), LISTS.__getitem__)
    assert {x.file_id: x.build_key for x in mods}["2b"] == "k1_spoilerfree"
    assert {x.file_id: x.build_key for x in mods}["2"] == "k1_full"
    assert [x.install_order for x in mods] == list(range(1, 8))
    assert FULL[2].install_order == 3, "the official list itself was changed"


def test_mods_can_be_taken_out_and_added_anywhere(tmp_path):
    a = build_plan.new_mod("https://www.nexusmods.com/kotor/mods/1282", "My Mod", after="1")
    f = tmp_path / "Cool Robes.zip"
    f.write_bytes(b"PK")
    b = build_plan.new_mod(str(f))
    b_ = build(sources=["k1_full"], removed=["3"], added=[a, b])
    assert ids(b_) == ["1", "guide:my-mod", "2", "4", "local:cool-robes"]
    mine = build_plan.resolve(b_, LISTS.__getitem__)
    assert [x.source_host for x in mine if x.section == "Added by you"] == ["nexus", "local"]


def test_adding_is_checked(tmp_path):
    ds = "https://deadlystream.com/files/file/2-some-mod/"
    assert build_plan.new_mod(ds)["name"].lower() == "some mod"
    for url, code in ((ds, "already_in_build"), ("https://deadlystream.com/forum/", "not_a_mod_link"),
                      ("C:\\nowhere\\a.zip", "path_not_found"), (str(tmp_path / "x.txt"), "not_an_archive")):
        (tmp_path / "x.txt").write_text("")
        with pytest.raises(BuildError) as e:
            build_plan.new_mod(url, taken={"2"})
        assert e.value.code == code
    again = build_plan.new_mod("https://mega.nz/file/b#c", "My Mod", taken={"guide:my-mod"})
    assert again["id"] == "guide:my-mod-2"


def test_the_players_rules_win_over_the_guide():
    b = build(sources=["k1_spoilerfree"], rules={"2": {
        "option": "Brown robes", "file_except": ["Extras"], "delete_after": ["old.tga"]}})
    d = next(x for x in build_plan.resolve(b, LISTS.__getitem__) if x.file_id == "2").directives
    assert d.namespace_preferences == ["Brown robes"] and not d.multi_run and not d.prefer_compatible
    assert d.file_except == ["Extras"] and d.post_install_delete == ["old.tga"]


def test_rules_only_allow_what_the_window_offers():
    assert build_plan.clean_rules({
        "tool_step": "laa", "delete_before": ["..\\..\\x.exe", "C:\\x", "ok.tga"], "file_only": "no",
        "no_overwrite": "yes", "option": "  A "}) == {"delete_before": ["ok.tga"], "option": "A"}


def test_a_shared_build_opens_the_same_and_tells_nothing_about_the_computer(tmp_path):
    secret = tmp_path / "Private Folder" / "robes.zip"
    secret.parent.mkdir()
    secret.write_bytes(b"PK")
    b = build(sources=["k1_full"], removed=["3"], rules={"2": {"option": "A"}},
              added=[build_plan.new_mod(str(secret), after="1"),
                     build_plan.new_mod("https://mega.nz/file/a#b", "M")])
    path = build_plan.export_file(b, tmp_path / "out")
    assert "Private Folder" not in path.read_text(encoding="utf-8")
    got = build_plan.read_file(path)
    assert got["added"][0]["url"] == ""                     # the file is not here
    (tmp_path / "out" / "robes.zip").write_bytes(b"PK")
    got = build_plan.read_file(path)
    assert got["added"][0]["url"] == str(tmp_path / "out" / "robes.zip")
    assert ids({**got, "key": "custom_y"}) == ids(b)
    assert got["rules"] == b["rules"] and got["label"] == "Mine"


@pytest.mark.parametrize("data", ["[]", "{", '{"kotor_build": 1, "game": "KOTOR3"}', '{"game": "KOTOR1"}'])
def test_other_files_are_refused(tmp_path, data):
    f = tmp_path / "x.json"
    f.write_text(data)
    with pytest.raises(BuildError):
        build_plan.read_file(f)


def test_a_shared_build_cannot_point_at_files_or_odd_links(tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"kotor_build": 1, "game": "KOTOR1", "label": "x", "url": "file:///c:/x",
                             "sources": ["k2_full", "k1_full"], "added": [
                                 {"id": "local:x", "name": "A", "url": "C:\\Windows\\x.exe"},
                                 {"id": "guide:b", "name": "B", "file": "..\\..\\b.zip"}]}))
    got = build_plan.read_file(f)
    assert got["url"] == "" and got["sources"] == ["k1_full"]
    assert [(a["name"], a["url"]) for a in got["added"]] == [("B", "")]


def test_rules_shared_by_all_builds_reach_a_custom_one():
    assert build_overrides.lookup("custom_x", "861").get("rename_after")
    assert "requires" not in build_overrides.lookup("custom_x", "1477")


def test_the_whole_edit_flow_through_the_backend(tmp_path, monkeypatch):
    from backend import server
    from backend.models import (AddBuildModRequest, AddBuildRequest, BuildModRequest,
                                BuildModRulesRequest)
    monkeypatch.setattr(server, "scrape_build", lambda key, **kw: list(LISTS[key]))
    monkeypatch.setattr(server.state, "pipeline", None)
    key = server.add_build(AddBuildRequest(label="Mine", game="KOTOR1", sources=["k1_full"]))["build"]["key"]

    def listed():
        r = server.load_build(key)
        return [x["file_id"] for x in r["mods"]]

    assert listed() == ["1", "2", "3", "4"]
    server.remove_build_mod(key, BuildModRequest(file_id="2"))
    assert listed() == ["1", "3", "4"]
    r = server.add_build_mod(key, AddBuildModRequest(url="https://mega.nz/file/a#b", name="Extra", after="1"))
    assert listed() == ["1", r["file_id"], "3", "4"]
    server.set_build_mod_rules(key, BuildModRulesRequest(file_id="3", rules={"no_overwrite": True}))
    assert next(x for x in server.state.loaded_mods[key] if x.file_id == "3") is not None
    listed()
    assert next(x for x in server.state.loaded_mods[key] if x.file_id == "3").directives.no_overwrite
    server.restore_build_mods(key)
    assert "2" in listed()
    # Not a build of the player's own.
    assert server.remove_build_mod("k1_full", BuildModRequest(file_id="1")).status_code == 400
    assert cfg.get_custom_build(key)["sources"] == ["k1_full"]


def test_a_saved_list_from_an_older_version_still_opens_offline(monkeypatch):
    from backend import server
    server._write_json_cache(server._BUILD_LIST_CACHE, "k1_full", [
        {**vars(m("guide:7", "k1_full", 7, "Ultimate Taris High Resolution and Patch")), "patch_urls": []}])

    def offline(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(server, "scrape_build", offline)
    mods = server.load_build("k1_full")["mods"]
    assert [x["file_id"] for x in mods] == ["guide:ultimate-taris-high-resolution"]


def test_a_plain_list_of_links_is_read_as_a_build():
    from types import SimpleNamespace
    from scraper.build_scraper import scrape_build
    page = """<main><h2>Core</h2><ul>
      <li><a href="https://deadlystream.com/files/file/1258-kotor-community-patch/">K1CP</a>
          (<a href="https://mega.nz/file/a#b">mirror</a>)</li>
      <li>Overhaul: <a href="https://www.nexusmods.com/kotor/mods/1282">Nexus</a></li>
      <li><a href="https://mega.nz/file/z#k">Cool Robes</a> only move the Blue folder</li>
      <li><a href="https://www.nexusmods.com/">Nexus home page</a></li></ul></main>"""
    session = SimpleNamespace(headers={}, get=lambda u, timeout=0: SimpleNamespace(
        raise_for_status=lambda: None, encoding="utf-8", text=page))
    got = scrape_build("custom_x", session, url="https://example.com", game="KOTOR1")
    assert [(x.file_id, x.source_host) for x in got] == [
        ("1258", "deadlystream"), ("guide:overhaul", "nexus"), ("guide:cool-robes", "mega")]
