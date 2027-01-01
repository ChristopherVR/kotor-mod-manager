"""The KOTOR 2 mobile builds: they start from an empty folder that Mobile TSLRCM fills."""
import json

import pytest

from backend import server
from installer import pipeline as plmod
from installer.game_validate import is_phone_folder
from installer.pipeline import ModStatus
from installer.runner import PatcherError
from scraper import build_scraper
from tests.test_install_flow_bugs import archive, mod
from tests.test_patch_options import _mod, _run, game, patcher  # noqa: F401 (fixtures)

BUILDS = ["k2_full_mobile", "k2_spoilerfree_mobile"]
TSLRCM = {f"dlc/mods_{lang}/{rel}": lang for lang in ("english", "german", "spanish")
          for rel in ("dialog.tlk", "modules/101per.mod", "override/a.2da", "streamvoice/503/x/y.wav")}
TSLRCM["dlc/readme.txt"] = "read me"


def _tslrcm(tmp_path, build):
    return mod("Mobile TSLRCM", url=archive(tmp_path, "mtslrcm", TSLRCM), file_id="1801", build=build)


@pytest.mark.parametrize("build", BUILDS)
@pytest.mark.parametrize("language, folder", [("en", "english"), ("de", "german"), ("pl", "english")])
def test_mobile_tslrcm_fills_an_empty_folder(tmp_path, build, language, folder):
    phone = tmp_path / "dlc" / "mods_x"
    phone.mkdir(parents=True)
    assert is_phone_folder(phone, empty_ok=True) and not is_phone_folder(phone, empty_ok=False)
    p, log, _ = _run([_tslrcm(tmp_path, build)], phone, tmp_path, language=language)
    assert p.mods[0].status is ModStatus.DONE, log
    found = {f.relative_to(phone).as_posix().lower(): f.read_text() for f in phone.rglob("*") if f.is_file()}
    assert found == {rel: folder for rel in (
        "dialog.tlk", "modules/101per.mod", "override/a.2da", "streamvoice/503/x/y.wav")}
    assert is_phone_folder(phone, empty_ok=False)       # more mods can be added later


def test_a_computer_game_is_never_used_for_the_phone(tmp_path):
    (tmp_path / "chitin.key").write_text("x")
    (tmp_path / "modules").mkdir()
    (tmp_path / "dialog.tlk").write_text("x")
    assert not is_phone_folder(tmp_path, empty_ok=True)
    assert not is_phone_folder(tmp_path / "missing", empty_ok=True)


@pytest.mark.parametrize("has_game", [True, False])
def test_starting_in_the_wrong_folder_says_what_is_needed(tmp_path, monkeypatch, has_game):
    (tmp_path / ("chitin.key" if has_game else "holiday.jpg")).write_text("x")
    entry = _tslrcm(tmp_path / "dl", BUILDS[0])
    monkeypatch.setitem(server.state.loaded_mods, BUILDS[0], [entry])
    monkeypatch.setattr(server.state, "game_path_for", lambda *a: tmp_path)
    monkeypatch.setattr(server, "_profile_for", lambda *a: None)
    monkeypatch.setattr(server, "Pipeline", lambda **k: pytest.fail("started"))
    r = server.install_start(server.StartInstallRequest(build_key=BUILDS[0]))
    assert r.status_code == 400 and json.loads(r.body)["error"] == "phone_folder_needed"


def test_the_setup_links_become_one_entry(monkeypatch):
    page = """<main><p>You can install just <a href="https://deadlystream.com/files/file/1801-mobile/">MTSLRCM</a>
      on your device.</p><h2>Mod List</h2><div><h3>TSLRCM</h3>
      <p><strong>Name:</strong> <a href="https://deadlystream.com/files/file/1801-mobile/">Mobile TSLRCM</a> and
      <a href="https://mega.nz/file/abc#key"><strong>PATCH</strong></a></p>
      <p><strong>Author:</strong> zbyl2</p>
      <div>Installation Instructions <p>Download <a
      href="https://deadlystream.com/files/file/1321-kotor-2-editable-executable/">this file</a>.</p></div></div>
      <div><h3>Next</h3><p><strong>Name:</strong>
      <a href="https://deadlystream.com/files/file/296-tweak/">Tweak Pack</a></p></div></main>"""

    class Session:
        headers = {}

        def get(self, *a, **k):
            return type("R", (), {"text": page, "encoding": "utf-8", "raise_for_status": lambda s: None})()
    mods = build_scraper.scrape_build(BUILDS[0], session=Session())
    assert [m.file_id for m in mods] == ["1801", "296"]
    assert mods[0].name.startswith("Mobile TSLRCM") and mods[0].patch_urls == ["https://mega.nz/file/abc#key"]


def test_lip_files_the_patcher_cannot_place_are_copied(game, tmp_path, patcher):
    patcher.fail = {"only"}
    files = {"TSLPatcher.exe": "MZ", "tslpatchdata/changes.ini": "File0=danm13.mod",
             "tslpatchdata/701KO_INTRO004.lip": "lip", "tslpatchdata/kor_int.dlg": "dlg"}
    entry = _mod(tmp_path, "Extended Korriban Arrival", build=BUILDS[0], file_id="250", files=files)
    p, log, _ = _run([entry], game, tmp_path)
    assert p.mods[0].status is ModStatus.DONE, log
    assert (game / "Override/701KO_INTRO004.lip").read_text() == "lip"
    assert not (game / "Override/kor_int.dlg").exists()


def test_luxa_gets_the_texture_the_guide_recommends(game, tmp_path, patcher):
    """It is a loose file beside two patchers that each bring a texture with its name."""
    body = "2 - Body Options/"
    files = {"1 - Head Fix/TSLPatcher.exe": "MZ", "1 - Head Fix/tslpatchdata/changes.ini": "a"}
    for option in ("1 - Narrow Waist", "2 - Regular Waist"):
        files |= {f"{body}{option}/TSLPatcher.exe": "MZ",
                  f"{body}{option}/tslpatchdata/changes.ini": option,
                  f"{body}{option}/tslpatchdata/N_Lala_XuA01.tga": option}
    files[body + "3 - Alternate Texture/N_Lala_XuA01.tga"] = "alternate"
    p, log, _ = _run([_mod(tmp_path, "Luxa Hair Fix", build=BUILDS[0], file_id="452", files=files)],
                     game, tmp_path)
    assert p.mods[0].status is ModStatus.DONE, log
    assert (game / "Override/N_Lala_XuA01.tga").read_text() == "alternate"


@pytest.mark.parametrize("fails", [False, True])
def test_the_community_patch_models_stay(game, tmp_path, patcher, monkeypatch, fails):
    """And the skyboxes install, although one area they change is not in Mobile TSLRCM."""
    kept = game / "Override" / "231teld.mdl"
    kept.write_text("community patch")

    def overwrite(*a, **k):
        kept.write_text("skybox")
        if fails:
            raise PatcherError("[Error] it broke")
    monkeypatch.setattr(plmod, "run_holopatcher", overwrite)
    monkeypatch.setattr("installer.patcher_strategy.run_holopatcher", overwrite)
    monkeypatch.setattr("installer.patcher_strategy._try_win32_automation", lambda *a: pytest.fail("window"))
    p, log, _ = _run([_mod(tmp_path, "HQ Skyboxes II", build=BUILDS[0], file_id="1793")], game, tmp_path)
    assert p.mods[0].status is ModStatus.DONE, log
    assert kept.read_text() == "community patch"


@pytest.mark.parametrize("build, file_id", [(BUILDS[0], "428"), (BUILDS[1], "guide:ee")])
def test_phones_get_the_mobile_version_of_extended_enclave(game, tmp_path, patcher, build, file_id):
    options = [("a", "TSLRCM Standalone"), ("b", "TSLRCM Standalone (mobile)"), ("c", "M4-78 Compatibility patch")]
    guide = ("Installation Instructions Make SURE to install the mobile TSLRCM version, your game will "
             "crash if using the main install option.")
    _run([_mod(tmp_path, "Extended Enclave", options, guide, build=build, file_id=file_id)], game, tmp_path, "")
    assert patcher.runs == ["TSLRCM Standalone (mobile)"]
