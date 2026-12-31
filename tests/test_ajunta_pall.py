"""Ajunta Pall Unique Appearance: pick a skin, and the Sith eyes if wanted (issue 166)."""

from pathlib import Path

import pytest

from installer import patcher_strategy as ps, pipeline as plmod
from installer.pipeline import ModStatus
from tests.test_install_flow_bugs import archive, mod
from tests.test_patch_options import _run

HEAD, BODY = "N_DeadeyeH01d.tga", "N_JediMemM08.tga"
SKINS = ("Non-Transparent Skins", "Transparent Skins")
GUIDE = ("Installation Instructions For this specific mod only , the patch is actually run first! Run "
         "the patch and apply its changes, then open the main mod file. ONLY look at the "
         "Transparent/Non-Transparent folders within the main file; move your preferred textures from "
         "one of those folders to your override, and optionally also move the contents of the "
         "sub-folders for Sith eyes if desired. You will be prompted to overwrite, and this is normal. "
         "Do NOT move any of the files in the main mod folder!")
# Laid out like the real download.
MAIN = {n: "2007" for n in ("appearance.2da", "heads.2da", "clear_effects.ncs", "kor37_freedon.utc",
                            "kor37_freedonnad.dlg", "Source Scripts/clear_effects.nss")}
for _skin in SKINS:
    MAIN |= {f"{_skin}/{HEAD}": f"{_skin} head", f"{_skin}/{BODY}": f"{_skin} body",
             f"{_skin}/Sith Eyes/{HEAD}": f"{_skin} sith"}
PATCH = {"tslpatchdata/changes.ini": "[Settings]\n", "TSLPatcher.exe": "x"}


@pytest.fixture
def game(tmp_path):
    (tmp_path / "game" / "Override").mkdir(parents=True)
    return tmp_path / "game"


@pytest.fixture(autouse=True)
def patcher(monkeypatch):
    def fake(exe, game_dir, data, *_, **__):
        for name in ("appearance.2da", HEAD, BODY):
            (game_dir / "Override" / name).write_text("patch")
    monkeypatch.setattr(plmod, "run_holopatcher", fake)
    monkeypatch.setattr(ps, "run_holopatcher", fake)
    monkeypatch.setattr(ps, "find_system_holopatcher", lambda: Path("HoloPatcher.exe"))
    monkeypatch.setattr(ps, "get_execution_config", lambda _: {})


def _install(game, tmp_path, build, answer, monkeypatch):
    entry = mod("Ajunta Pall Unique Appearance and Patch", file_id="824", build=build,
                instructions=GUIDE, install_method="Loose-File Mod, TSLPatcher Patch")
    files = [archive(tmp_path, "main", MAIN), archive(tmp_path, "patch", PATCH)]

    def download(self, pm):
        pm.archive_paths = files
        pm.status = ModStatus.READY
    monkeypatch.setattr(plmod.Pipeline, "_download_mod", download)
    p, log, asked = _run([entry], game, tmp_path, answer)
    assert p.mods[0].status == ModStatus.DONE, log
    return {f.name: f.read_text() for f in (game / "Override").iterdir()}, asked


@pytest.mark.parametrize("build", ["k1_full", "k1_spoilerfree"])
@pytest.mark.parametrize("skin", SKINS)
@pytest.mark.parametrize("eyes", [True, False])
def test_only_the_picked_skin_and_eyes_are_installed(game, tmp_path, monkeypatch, build, skin, eyes):
    def answer(title, options):
        return skin if skin in options else options[int(eyes)]
    files, asked = _install(game, tmp_path, build, answer, monkeypatch)
    # The patch's appearance.2da is still there, and none of the loose files are.
    assert files == {"appearance.2da": "patch", BODY: f"{skin} body",
                     HEAD: f"{skin} {'sith' if eyes else 'head'}"}
    assert [options for _, options in asked] == [list(SKINS), ["No, leave it out", "Yes, add it"]]


@pytest.mark.parametrize("answer", [None, ""], ids=["nobody to ask", "questions closed"])
def test_without_an_answer_the_sith_eyes_are_left_out(game, tmp_path, monkeypatch, answer):
    files, _ = _install(game, tmp_path, "k1_full", answer, monkeypatch)
    assert files == {"appearance.2da": "patch", BODY: "Transparent Skins body",
                     HEAD: "Transparent Skins head"}


def test_a_players_own_build_asks_about_the_eyes_too(game, tmp_path, monkeypatch):
    files, asked = _install(game, tmp_path, "custom_mine", lambda t, o: o[0], monkeypatch)
    assert len(asked) == 2
    assert files[HEAD] == "Non-Transparent Skins head"
