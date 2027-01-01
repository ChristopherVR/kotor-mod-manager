"""The details a player reported after a full playthrough (#167), and the mobile builds."""
from pathlib import Path

import pytest

from backend import server
from installer import build_overrides, mod_manager as mm, pathcase
from installer.build_directives import Directives
from installer import pipeline as plmod
from installer.pipeline import ModStatus
from scraper.build_scraper import BUILD_GAME, BUILD_URLS, MOBILE_BUILDS
from tests.test_install_flow_bugs import archive, mod
from tests.test_patch_options import _mod, _run, game, patcher  # noqa: F401 (fixtures)

PC = ["k1_full", "k1_spoilerfree"]
MOBILE = sorted(b for b in MOBILE_BUILDS if b.startswith("k1"))
MOBILE_2 = sorted(MOBILE_BUILDS - set(MOBILE))
K1 = PC + MOBILE


# Revamped FX or the two effect mods before it -----------------------------------------

BEAM = {"fx_beam01.tga": "beam", "Fx_Drain.tga": "beam", "Fx_Lightning.tga": "beam"}
FIRE = {"fx_flame.tga": "fire", "fx_fireball.tga": "fire"}
REVAMPED = {"To Override/fx_drain.tga": "revamped", "To Override/fx_lightning.tpc": "revamped",
            "To Override/fx_flame.tga": "revamped", "To Override/fx_fireball.tpc": "revamped",
            "To Override/fx_ring.tga": "revamped", "Optional/LSF_sky01.tpc": "sky"}


@pytest.fixture
def by_id(monkeypatch):
    """The library knows the mods by their id, as it does for downloaded ones."""
    monkeypatch.setattr(plmod, "_library_ref", lambda m: m.file_id)


def _effects(tmp_path, build, which=("260", "455", "2581")):
    every = {"260": ("Hi-Res Beam Effects", BEAM), "455": ("HD Fire and Ice", FIRE),
             "2581": ("Revamped FX", REVAMPED)}
    return [mod(every[i][0], url=archive(tmp_path, f"fx{i}", every[i][1]), file_id=i, build=build,
                order=n, install_method="Loose-File Mod") for n, i in enumerate(which, 1)]


def _override(game):
    return {f.name.lower(): f.read_text() for f in (game / "Override").iterdir()}


def _keep(title, options):
    return options[1] if "whose effects" in title else ""


THEIRS = {k.lower(): v for k, v in {**BEAM, **FIRE}.items()}
ALL_REVAMPED = {"fx_beam01.tga": "beam", "fx_drain.tga": "revamped", "fx_lightning.tpc": "revamped",
                "fx_flame.tga": "revamped", "fx_fireball.tpc": "revamped", "fx_ring.tga": "revamped"}


@pytest.mark.parametrize("build", PC)
@pytest.mark.parametrize("answer, expected", [
    (_keep, {**THEIRS, "fx_ring.tga": "revamped"}), ("", ALL_REVAMPED)], ids=["keep", "closed"])
def test_the_player_picks_whose_effects_win(by_id, game, tmp_path, build, answer, expected):
    p, log, asked = _run(_effects(tmp_path, build), game, tmp_path, answer)
    assert all(m.status is ModStatus.DONE for m in p.mods), log
    assert [o for t, o in asked if "whose effects" in t] == [
        ["Use Revamped FX", "Keep Hi-Res Beam Effects and HD Fire and Ice"]]
    # Never both formats of one texture, and nothing from the Optional folder.
    assert _override(game) == expected


def test_no_question_without_the_other_effects(by_id, game, tmp_path):
    p, _, asked = _run(_effects(tmp_path, "k1_full", ["2581"]), game, tmp_path, "")
    assert p.mods[0].status is ModStatus.DONE and not asked
    assert "lsf_sky01.tpc" not in _override(game)


def _revamped_id():
    return next(m.id for m in mm.load_manifest("KOTOR1").mods if m.name == "Revamped FX")


def test_removing_revamped_fx_brings_the_other_effects_back(by_id, game, tmp_path):
    _run(_effects(tmp_path, "k1_full"), game, tmp_path, "")
    mm.uninstall("KOTOR1", game, _revamped_id())
    assert _override(game) == THEIRS


def test_switching_revamped_fx_off_brings_the_other_effects_back(by_id, game, tmp_path):
    _run(_effects(tmp_path, "k1_full"), game, tmp_path, "")
    mm.disable("KOTOR1", game, _revamped_id())
    assert _override(game) == THEIRS


def test_the_answer_can_be_changed_by_installing_again(by_id, game, tmp_path):
    mods = _effects(tmp_path, "k1_full")
    _run(mods, game, tmp_path, "")
    _run(mods[2:], game, tmp_path, _keep)
    assert _override(game) == {**THEIRS, "fx_ring.tga": "revamped"}
    _run(mods[2:], game, tmp_path, "")
    assert _override(game) == ALL_REVAMPED


# Options that were asked badly, or not at all ------------------------------------------

BLACK = [("basic", "Basic Installation"),
         ("k1cp", "KOTOR Community Patch-Compatible Installation"),
         ("tariga", "Tariga Male Option", "Run this if you use another mod that fixes this, after "
                                          "installing the rest of Back in Black."),
         ("uniform", "Uthar Uniform Option", "Run this after installing the rest of the mod."),
         ("armor", "Uthar Armor Option", "Run this after installing the rest of the mod."),
         ("yuthura", "Yuthura Uniform Option", "Run this after installing the rest of the mod.")]
BLACK_GUIDE = ("Installation Instructions Use the K1CP-compatible installation option. Optionally, "
               "re-run the installer for the unique outfits for the academy's leadership.")


def _black(tmp_path, build):
    return _mod(tmp_path, "Korriban: Back in Black".replace(":", ""), BLACK, BLACK_GUIDE,
                build=build, file_id="1293")


@pytest.mark.parametrize("build", K1)
@pytest.mark.parametrize("uthar, yuthura, extras", [
    (0, 0, []), (1, 1, ["Uthar Uniform Option", "Yuthura Uniform Option"]),
    (2, 0, ["Uthar Armor Option"])])
def test_each_leader_of_the_academy_gets_one_outfit(game, tmp_path, patcher, monkeypatch, build,
                                                    uthar, yuthura, extras):
    # Its prerequisite (the Community Patch) is not part of this test.
    monkeypatch.setitem(build_overrides.BUILD_OVERRIDES[build], "1293", build_overrides.K1_BACK_IN_BLACK)
    p, log, asked = _run([_black(tmp_path, build)], game, tmp_path,
                         lambda t, o: o[uthar if "Uthar" in t else yuthura])
    assert p.mods[0].status is ModStatus.DONE, log
    assert len(asked) == 2 and not any("Tariga" in o for _, options in asked for o in options)
    assert patcher.runs[1:] == extras and len(patcher.runs) == 1 + len(extras)


SWOOPS = [("a", "K2 Swoop skin 1"), ("b", "K1 Vanilla with K2 shield"), ("c", "K2 Swoop skin 2")]


@pytest.mark.parametrize("build", K1)
def test_the_kotor_2_swoop_is_not_the_usual_choice(game, tmp_path, patcher, build):
    entry = _mod(tmp_path, "K2 Swoops to K1", SWOOPS, build=build, file_id="2729")
    _, _, asked = _run([entry], game, tmp_path, "")
    assert asked[0][1][0] == "K1 Vanilla with K2 shield - recommended"
    assert patcher.runs == ["K1 Vanilla with K2 shield"]


NECKS = [("slim", "Option A - Slim Necks"), ("orig", "Option B - Original Necks")]


@pytest.mark.parametrize("build", K1)
@pytest.mark.parametrize("pick", [0, 1])
def test_the_player_picks_the_twilek_necks(game, tmp_path, patcher, build, pick):
    entry = _mod(tmp_path, "Better Twi'lek Heads", NECKS, build=build, file_id="1430")
    _, _, asked = _run([entry], game, tmp_path, lambda t, o: o[pick])
    assert len(asked) == 1 and patcher.runs == [NECKS[pick][1]]


# Word for word from the two guides.
DIVERSITY_GUIDE = {
    "k1_spoilerfree":
        "Installation Instructions Run the installer and install the Main Installation first. Once the main "
        "install is completed, select the optional upscaled textures install option and install it, if desired. "
        "If using the original necks option of Ashton Scorpius's Better Twi'lek Males mod, also ensure to run "
        'the "[Optional] Original Necks" install option. Finally, if using the Senni Vek Mod, ensure to also '
        "re-run the installer and select the compatibility patch for whichever version of that mod you've "
        "chosen to use (Senni Vek's Ambush or Senni Vek Restoration).",
    "k1_spoilerfree_mobile":
        "Installation Instructions Run the installer first. Once completed, move the upscaled textures to "
        "override (if desired). If using the original necks option of Ashton Scorpius's Better Twi'lek Males "
        'mod, also ensure to move the files in the "Optional - Original Necks" folder. If using the Senni Vek '
        "Mod, ensure to also re-run the installer and select the compatibility patch (use the patch for Senni "
        "Vek Restoration, NOT Senni Vek's Ambush; that is a different mod version).",
}
FIRST = " NOTE: You MUST install the main part of my mod before installing this patch!"
DIVERSITY = [
    ("Main", "Main Installation", "Main part of the mod."),
    ("Resto", "RC-K1CP/Senni Vek Restoration Compatibility",
     "Compatibility patch for N-DReW25's Restored Content for K1CP (RC-K1CP) or Senni Vek Mod's "
     '"Senni Vek Restoration" version.' + FIRST),
    ("Ambush", "Senni Vek's Ambush Compatibility",
     'Compatibility patch for the "Senni Vek\'s Ambush" version of N-DReW25\'s Senni Vek Mod.' + FIRST),
    ("Necks", "[Optional] Original Necks",
     'Make the unique Twi\'lek male NPCs have the "blubber" necks of Twi\'lek men in the vanilla game.'
     + FIRST)]


@pytest.mark.parametrize("build", list(DIVERSITY_GUIDE))
@pytest.mark.parametrize("senni_vek", [True, False])
@pytest.mark.parametrize("pick", [0, 1])
def test_the_npc_patches_follow_the_necks_and_the_senni_vek_mod(
        by_id, game, tmp_path, patcher, build, senni_vek, pick):
    mods = [_mod(tmp_path, "Better Twi'lek Heads", NECKS, build=build, file_id="1430")]
    if senni_vek:
        mods.append(_mod(tmp_path, "Senni Vek Restoration", build=build, file_id="guide:senni-vek-restoration"))
    mods.append(_mod(tmp_path, "KOTOR 1 Twi'lek Male NPC Diversity", DIVERSITY, DIVERSITY_GUIDE[build],
                     build=build, file_id="2228"))
    p, log, _ = _run(mods, game, tmp_path, lambda t, o: o[pick])
    assert p.mods[-1].status is ModStatus.DONE, log
    ran = [r for r in patcher.runs if r in [o[1] for o in DIVERSITY]]
    assert ran == [DIVERSITY[0][1]] + [DIVERSITY[1][1]] * senni_vek + [DIVERSITY[3][1]] * pick


def test_a_texture_that_cannot_be_set_aside_stays(game, monkeypatch):
    for name in ("a.tga", "b.tga"):
        (game / "Override" / name).write_text(name)
    real = mm.shutil.copy2
    monkeypatch.setattr(mm.shutil, "copy2", lambda s, d, **k: (_ for _ in ()).throw(OSError("in use"))
                        if str(s).endswith("a.tga") else real(s, d, **k))
    done = mm.set_aside("KOTOR1", game, ["Override/a.tga", "Override/b.tga"])
    assert list(done) == ["Override/b.tga"] and list(_override(game)) == ["a.tga"]


# The mobile builds -----------------------------------------------------------------------

def test_the_mobile_builds_are_offered():
    assert len(MOBILE) == len(MOBILE_2) == 2
    for key in MOBILE_BUILDS:
        assert BUILD_URLS[key].endswith("_mobile")
        assert BUILD_GAME[key] == ("KOTOR1" if key in MOBILE else "KOTOR2")
        assert "Mobile" in server.BUILD_LABELS[key]
        assert build_overrides.BUILD_OVERRIDES[key]
    listed = {b["key"]: b for b in server._all_builds() if not b["custom"]}
    assert {k for k, b in listed.items() if b["mobile"]} == MOBILE_BUILDS


@pytest.mark.parametrize("build", MOBILE + MOBILE_2)
def test_mobile_rules_do_not_wait_for_mods_the_build_lacks(build):
    assert not [i for i in build_overrides.BUILD_OVERRIDES[build]
                if build_overrides.apply(Directives(), build, i).requires]


@pytest.mark.parametrize("build", K1)
def test_the_hangar_textures_are_the_size_the_build_uses(game, tmp_path, patcher, monkeypatch, build):
    monkeypatch.setitem(build_overrides.BUILD_OVERRIDES[build], "2068", {
        k: v for k, v in build_overrides.BUILD_OVERRIDES[build]["2068"].items() if k != "requires"})
    entry = _mod(tmp_path, "Yavin Station Hangar", build=build, file_id="2068")
    import zipfile
    with zipfile.ZipFile(entry.url, "a") as z:
        for size in ("512x512 (S)", "1024x1024 (M)", "1536x1536 (L)", "2048x2048 (XL)"):
            z.writestr(f"HQ Cockpit Skybox Textures/{size}/ebo_yab.tpc", size)
            z.writestr(f"Option - Alternate Airlock Door (v1_0)/HQ/{size}/ebo_yaf.tpc", size)
    p, log, _ = _run([entry], game, tmp_path, "")
    assert p.mods[0].status is ModStatus.DONE, log
    assert (game / "Override/ebo_yab.tpc").read_text() == (
        "512x512 (S)" if build in MOBILE else "1024x1024 (M)")
    assert not (game / "Override/ebo_yaf.tpc").exists()


CASE_FIX = "guide:case-sensitivity-fix-or-terminal-line-commands-for-non-windo"


@pytest.mark.parametrize("pick, status, name", [
    (0, ModStatus.SKIPPED, "FX_Ring.TGA"), (1, ModStatus.DONE, "fx_ring.tga")], ids=["android", "iphone"])
def test_file_names_are_made_lower_case_for_iphones_only(game, tmp_path, pick, status, name):
    fix = mod("Case Sensitivity Fix", url="https://example.com/fix", file_id=CASE_FIX,
              build="k1_full_mobile", order=1)
    other = mod("Some Effects", url=archive(tmp_path, "some", {"FX_Ring.TGA": "x"}),
                build="k1_full_mobile", order=2, install_method="Loose-File Mod")
    p, log, asked = _run([fix, other], game, tmp_path, lambda t, o: o[pick])
    # Even the mod after it in the list is done by then.
    assert [m.status for m in p.mods] == [status, ModStatus.DONE], log
    assert len(asked) == 1
    assert name in [f.name for f in game.rglob("*")]


def test_lower_case_names_never_replace_another_file(tmp_path, monkeypatch):
    (tmp_path / "Sub").mkdir()
    (tmp_path / "Sub" / "A.TGA").write_text("a")
    real = pathcase.os.walk
    # A case-sensitive disk can hold both names.
    monkeypatch.setattr(pathcase.os, "walk", lambda *a, **k: (
        (d, s, [*f, "a.tga"] if Path(d).name == "Sub" else f) for d, s, f in real(*a, **k)))
    renamed, failed = pathcase.lowercase_names(tmp_path)
    assert renamed == 1 and len(failed) == 1
    assert [f.name for f in (tmp_path / "sub").iterdir()] == ["A.TGA"]
