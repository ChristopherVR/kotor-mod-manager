"""Republic Soldier Fix and New Shade (issues 152 and 153)."""
import pytest

from installer import mod_manager, pipeline
from installer.build_directives import Directives, match_option_index
from installer.patcher_strategy import StrategyResult
from installer.pipeline import ModStatus, Pipeline
from scraper.build_scraper import BuildMod

FIX_GUIDE = (
    "Installation Instructions Move the files from the mod's Override folder to your game's "
    "override folder. For compatibility, you will need to only install the player clothing "
    "texture replacement for Soldier-class characters: move all files beginning \"PFBBL\" and "
    "\"PMBBL\" from the mod's Player Clothing folder to your override.")
# As listed on the mod's page. The guide writes "Option 3".
OPTIONS = ["Main", "Option-1", "Option-2", "Option-3", "Option-4", "Option-5"]
BUILDS = ["k1_full", "k1_spoilerfree"]


def _mod(file_id, name, build, instructions=""):
    return BuildMod(install_order=1, file_id=file_id, slug="mod", name=name, url="u",
                    game="KOTOR1", section="", category="", note="", option_hint="",
                    install_method_hint="", build_key=build, instructions=instructions)


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr(mod_manager, "_library_dir", lambda: tmp_path / "library")
    (tmp_path / "library").mkdir()
    (tmp_path / "game" / "Override").mkdir(parents=True)
    return tmp_path / "game"


def _touch(root, *names):
    for n in names:
        (root / n).parent.mkdir(parents=True, exist_ok=True)
        (root / n).write_bytes(n.encode())
    return root


def _soldier_fix(tmp_path):
    return _touch(tmp_path / "fix" / "KOTOR1-Republic-Soldier_v1.4.0",
                  "Override/n_repsold.mdl", "Override/N_RepSold_F01.tpc",
                  "Player Clothing/PFBBL.mdl", "Player Clothing/PFBBL01.tpc",
                  "Player Clothing/PMBBL01.tpc", "Player Clothing/PFBBM01.tpc",
                  "Player Clothing/PMBBS01.tpc").parent


def _install(p, pm, root):
    pm.archive_paths = [root]
    p._extract_and_install(pm)
    assert pm.status == ModStatus.DONE, pm.error


@pytest.mark.parametrize("build", BUILDS)
def test_only_the_soldier_clothing_is_installed_with_the_fix(game, tmp_path, build):
    p = Pipeline([_mod("1180", "Republic Soldier Fix", build, FIX_GUIDE)], game,
                 tmp_path / "dl", client=None, game_key="KOTOR1")
    _install(p, p.mods[0], _soldier_fix(tmp_path))
    names = {"n_repsold.mdl", "N_RepSold_F01.tpc", "PFBBL.mdl", "PFBBL01.tpc", "PMBBL01.tpc"}
    assert {f.name for f in (game / "Override").iterdir()} == names
    # Recorded too, so uninstalling removes the clothing as well.
    files = mod_manager.load_manifest("KOTOR1").mods[0].deployed_files
    assert len(files) == len(names)


def test_a_changed_archive_layout_is_reported(game, tmp_path):
    log = []
    p = Pipeline([_mod("1180", "Republic Soldier Fix", "k1_full")], game, tmp_path / "dl",
                 client=None, game_key="KOTOR1", on_log=lambda m, t="": log.append((m, t)))
    _install(p, p.mods[0], _touch(tmp_path / "fix", "Override/n_repsold.mdl"))
    assert any("Could not find the extra files" in m and t == "warning" for m, t in log)


def _shade_runs(p, pm, tmp_path, monkeypatch):
    inis = [f"tslpatchdata/{name}.ini" for name in OPTIONS]
    root = _touch(tmp_path / "shade", *inis)
    for ini in inis:
        (root / ini).write_text(f"; {ini}")
    (root / "tslpatchdata" / "namespaces.ini").write_text("[Namespaces]\n" + "".join(
        f"Namespace{i}={name}\n" for i, name in enumerate(OPTIONS, 1)) + "".join(
        f"[{name}]\nIniName={name}.ini\nName={name}\n" for name in OPTIONS))
    runs = []

    def cascade(option_key, **_):
        runs.append(option_key)
        return StrategyResult(success=True, strategy="fake")
    monkeypatch.setattr(pipeline, "run_tslpatcher_cascade", cascade)
    _install(p, pm, root)
    return runs


@pytest.mark.parametrize("build", BUILDS)
def test_shade_uses_the_options_made_for_the_fix(game, tmp_path, monkeypatch, build):
    p = Pipeline([_mod("1180", "Republic Soldier Fix", build, FIX_GUIDE),
                  _mod("1365", "Republic Soldier's New Shade", build)], game,
                 tmp_path / "dl", client=None, game_key="KOTOR1")
    _install(p, p.mods[0], _soldier_fix(tmp_path))
    assert _shade_runs(p, p.mods[1], tmp_path, monkeypatch) == ["Option-3", "Option-5"]


@pytest.mark.parametrize("build", BUILDS)
def test_shade_without_the_fix_uses_the_main_files(game, tmp_path, monkeypatch, build):
    p = Pipeline([_mod("1365", "Republic Soldier's New Shade", build)], game,
                 tmp_path / "dl", client=None, game_key="KOTOR1")
    assert _shade_runs(p, p.mods[0], tmp_path, monkeypatch) == ["Main", "Option-2"]


def test_option_numbers_are_matched_whole():
    names = ["Option-10", "Option_1"]
    assert match_option_index(names, Directives(namespace_preferences=["Option 1"])) == 1
