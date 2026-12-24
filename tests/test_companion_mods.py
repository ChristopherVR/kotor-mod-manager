"""Mods that depend on which other mods the player has, and mods that come in
several versions (issues 147, 148 and 149)."""

import json
import threading
from pathlib import Path

import pytest

from installer import cleanlist, mod_manager
from installer.build_directives import Directives, parse_directives, select_paths
from installer.detector import InstallMethod, InstallPlan, ModFileMapping
from installer.mod_matching import KnownMod, find, unwanted_folder, wanted_patches
from installer.pipeline import ModStatus, Pipeline
from scraper.build_scraper import BuildMod
from scraper.deadlystream import DeadlyStreamClient
from scraper.nexus import pick_files
from scraper.variants import families, one_per_family, recommended

REDROB = ["Upscale+ Character Fixes - KotOR V0.52 (4x tga).7z",
          "Upscale+ Character Fixes - KotOR V0.52 (4x tpc).7z",
          "Upscale+ Character Fixes - KotOR V0.52 (2x tpc).7z"]
UCO = {
    "jc": "JC's Minor Fixes - Compatibility Patch-1282-4-1-1629713341.rar",
    "k1cp": "KOTOR 1 Community Patch - Compatibility Patch-1282-4-1-1629713397.rar",
    "heads": "Better Twi'lek Male Heads - Compatibility Patch-1282-4-1-1629713230.rar",
    "mando": "JC's Mandalorian Armor - Compatibility Patch-1282-4-1-1629713289.rar",
    "misc": "Miscellaneous Compatibility Patches-1282-4-1-1629713437.rar",
    "shade": "Republic Soldier's New Shade - Compatibility Patch-1282-4-1-1629713494.rar",
}
UCO_GUIDE = (
    "Download Instructions Skip the compatch for Better Twi'lek Male Heads if you chose to "
    "use Leilukin's Male Twi'lek NPC Diversity. Installation Instructions Scroll down to the "
    "\"optional files\" section of the mod page. In order, install the compatch for JC's Minor "
    "Fixes (delete N_CommM02 - N_CommM08 from the Aesthetics Improvements folder before moving "
    "to override, if using Dark Hope's male clothing upscale), the K1CP (delete "
    "\"PLC_SSldCrps.tpc\". Additionally delete N_CommM01 - 06, plus N_CommM08, if using Dark "
    "Hope's male clothing upscale, both before moving to override), and then all remaining "
    "content that matches content you chose to use from the builds (skipping Better Twi'lek "
    "Male Heads, if using Leilukin's male Twi'lek mod, as well as skipping the compatch for "
    "Republic Soldier's New Shade). I also recommend against using the patch for JC's "
    "Mandalorian Armor, as there are better options (in my opinion) in Character Textures & "
    "Model Fixes below. If using Thigh-High Boots for Twi'lek, move both the files within the "
    "NPC Replacement folder but exclude the files in the Optional folder therein.")
K1CP = KnownMod("KOTOR Community Patch", "Various Authors")
JC = KnownMod("JC's Minor Fixes", "JCarter426")
HEADS = KnownMod("Better Twi'lek Heads", "Ashton Scorpius")
DIVERSITY = KnownMod("KOTOR 1 Twi'lek Male NPC Diversity", "Leilukin")
MANDO = KnownMod("JC's Mandalorian Armor", "JCarter426")
SHADE = KnownMod("Republic Soldier's New Shade", "ebmar")


def _mod(name="Mod", file_id="1", author="", instructions="", host="deadlystream"):
    return BuildMod(install_order=1, file_id=file_id, slug="mod", name=name, url="u",
                    game="KOTOR1", section="", category="", note="", option_hint="",
                    install_method_hint="", build_key="k1_full", instructions=instructions,
                    author=author, source_host=host)


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr(mod_manager, "_library_dir", lambda: tmp_path / "library")
    (tmp_path / "library").mkdir()
    (tmp_path / "game" / "Override").mkdir(parents=True)
    return tmp_path / "game"


def _pipeline(mods, game, tmp_path, log=None):
    return Pipeline(mods, game, tmp_path / "dl", client=None, game_key="KOTOR1",
                    on_log=(lambda m, t="": log.append(m)) if log is not None else None)


# -- One version of the same content ---------------------------------------

def test_the_recommended_version_is_the_only_one_kept():
    dirs = parse_directives("Download Instructions Strongly recommend the 2x .tpc version; "
                            "the fidelity loss for 2x is minimal.")
    assert dirs.download_variant == ["2x", "tpc"]
    assert one_per_family(REDROB, dirs.download_variant) == [REDROB[2]]


def test_without_advice_the_smaller_tpc_version_is_used():
    assert one_per_family(REDROB) == [REDROB[2]]


def test_tga_is_used_when_the_guide_asks_for_it():
    dirs = parse_directives("Download Instructions For this mod, download the .tga filetype "
                            "version (not the .tpc).")
    assert dirs.download_variant == ["tga"]
    assert one_per_family(["Sand People tga.7z", "Sand People tpc.7z"], ["tga"]) \
        == ["Sand People tga.7z"]


def test_different_content_is_never_dropped():
    names = ["Part One.7z", "Part Two.7z", "Extras 2x.7z", "Skyboxes 1920x1080.7z",
             "Skyboxes 2560x1440.7z"]
    assert one_per_family(names) == names


def test_file_names_and_free_choices_are_not_read_as_advice():
    assert not parse_directives("Move w_lghtsbr_001.tga from the download to your override "
                                "after installing the base version.").download_variant
    assert not parse_directives("Download the mod. Whether you use the 1k version is your "
                                "choice.").download_variant


def test_nexus_takes_the_recommended_version_over_the_primary_file():
    files = [dict(file_id=1, name="UCO TGA Version", file_name="UCO-1282-4-1-1628534742.rar",
                  category_name="MAIN", is_primary=True, uploaded_timestamp=9),
             dict(file_id=2, name="UCO 2x TPC Version", file_name="UCO-1282-4-1-1628534743.rar",
                  category_name="MAIN", uploaded_timestamp=1)]
    assert [f["file_id"] for f in pick_files(files, variant=["tpc", "2x"])] == [2]
    assert [f["file_id"] for f in pick_files(files)] == [1]


@pytest.mark.parametrize("names,wanted,best", [
    (["Skyboxes M.zip", "Skyboxes S.zip", "Skyboxes XL.zip", "Skyboxes L.zip"], [], 0),
    (["Skyboxes S.zip", "Skyboxes XL.zip", "Skyboxes L.zip"], ["l"], 2),
    (["Sand People.rar", "Sand People TPC version.zip"], ["tga"], 0),
    (["Sand People.rar", "Sand People TPC version.zip"], [], 1),
    (["Darth sapiens Nihilus.rar", "Sapiens Nihilus TPC.7z"], ["tpc"], 1),
    (["hd_npc_portraits-v1.1.7z", "hd_npc_portraits-v2.0.7z"], ["v2"], 1),
    (["HQSkyboxesII_TSL_1k.7z", "HQSkyboxesII_TSL.7z"], [], 1),
])
def test_versions_are_recognised_by_the_names_mods_really_use(names, wanted, best):
    assert families(names) == [names]
    assert recommended(names, wanted) == names[best]


@pytest.mark.parametrize("names", [
    ["NPC clothing M.rar", "txi.rar"],
    ["Malak.rar", "N_DarthMalak01.tga"],
    ["Mod.rar", "Mod TPC patch.rar"],
    ["KioskHD.rar", "Kiosk HD 15.03.2024.rar"],
])
def test_other_files_are_not_mistaken_for_versions(names):
    assert families(names) == []


def _asking(mod, game, tmp_path, answer):
    """A pipeline whose window answers with answer(options)."""
    asked = []

    def on_confirm(request_id, title, body, options):
        asked.append((title, body, options))
        threading.Timer(0.02, lambda: p.answer_confirm(request_id, answer(options))).start()
    p = Pipeline([mod], game, tmp_path / "dl", client=DeadlyStreamClient(), on_confirm=on_confirm)
    return p, asked


def _serve(p, names):
    fetched = []
    p._client.list_download_records = lambda *a, **k: [
        {"name": n, "url": n, "record_id": n, "size": ""} for n in names]

    def download(url, dest_dir, file_id, **kw):
        fetched.append(url)
        (dest_dir / url).write_bytes(b"x")
        return dest_dir / url
    p._client._download_from_url = download
    return fetched


ADVICE = "Download Instructions Strongly recommend the 2x .tpc version."


@pytest.mark.parametrize("answer,expected", [
    (lambda o: o[0], REDROB[2]),                                   # the recommended one
    (lambda o: next(x for x in o if "4x tga" in x), REDROB[0]),    # the player's own pick
    (lambda o: "", REDROB[2]),                                     # closed the window
])
def test_the_player_picks_the_version(game, tmp_path, answer, expected):
    p, asked = _asking(_mod(instructions=ADVICE), game, tmp_path, answer)
    fetched = _serve(p, REDROB)
    p._download_mod(p.mods[0])
    assert fetched == [expected]
    assert len(asked) == 1
    assert asked[0][2][0] == REDROB[2] + " - recommended" and len(asked[0][2]) == 3


def test_the_recommended_version_is_used_when_nobody_can_answer(game, tmp_path):
    p = Pipeline([_mod(instructions=ADVICE)], game, tmp_path / "dl", client=DeadlyStreamClient())
    fetched = _serve(p, REDROB)
    p._download_mod(p.mods[0])
    assert fetched == [REDROB[2]]


def test_a_version_the_guide_does_not_name_can_still_be_picked(game, tmp_path):
    names = ["HQSkyboxesII_K1_Yavin4.7z", "HQSkyboxesII_K1.7z", "HQSkyboxesII_K1_1k.7z"]
    mod = _mod(instructions="Download Instructions Download just the main 'HQSkyboxesII_K1.7z' file.")
    p, asked = _asking(mod, game, tmp_path, lambda o: o[1])
    fetched = _serve(p, names)
    p._download_mod(p.mods[0])
    assert asked[0][2] == ["HQSkyboxesII_K1.7z - recommended", "HQSkyboxesII_K1_1k.7z"]
    assert fetched == ["HQSkyboxesII_K1_1k.7z"]


def test_versions_already_downloaded_are_asked_about_once(game, tmp_path):
    p, asked = _asking(_mod(instructions=ADVICE), game, tmp_path, lambda o: o[0])
    folder = p._mod_dir(p.mods[0])
    folder.mkdir(parents=True)
    for n in REDROB:
        (folder / n).write_bytes(b"x")
    for _ in range(2):
        p._download_mod(p.mods[0])
        assert [a.name for a in p.mods[0].archive_paths] == [REDROB[2]]
    assert len(asked) == 1


def test_nexus_versions_are_offered_too(game, tmp_path, monkeypatch):
    from scraper import nexus
    files = [dict(file_id=i, name=n, file_name=f"UCO-1282-4-1-162853474{i}.rar",
                  category_name="MAIN", is_primary=i == 1)
             for i, n in enumerate(["UCO TGA Version", "UCO 4x TPC Version", "UCO 2x TPC Version"], 1)]
    monkeypatch.setattr(nexus, "list_files", lambda *a: files)
    mod = _mod(instructions="I recommend the 2x version. MAKE SURE it is the .tpc file version!",
               host="nexus")
    p, asked = _asking(mod, game, tmp_path, lambda o: o[1])
    chosen = [f["file_id"] for f in p._nexus_chosen(p.mods[0], 1282, "key")]
    assert asked[0][2][0] == "UCO 2x TPC Version - recommended"
    assert len(chosen) == 1 and chosen != [3]
    assert [f["file_id"] for f in p._nexus_chosen(p.mods[0], 1282, "key")] == chosen
    assert len(asked) == 1


# -- NPC Clothing M ---------------------------------------------------------

def test_ignore_named_archive_is_understood():
    assert parse_directives("Download Instructions Ignore the txi.rar file. Installation "
                            "Instructions Delete n_commm07.tga.").download_ignore == ["txi.rar"]
    assert not parse_directives("Download all files, unless NOT using TSLRCM (in which case, "
                                "skip relightingtsl_1.0.zip).").download_ignore


@pytest.mark.parametrize("shipped,copy", [
    (["N_CommM0801.txi", "N_CommM0801.tga"], "N_CommM08.tga"),
    (["N_CommM0801.txi"], None),
    (["N_CommM0801.tpc"], "N_CommM08.tpc"),
])
def test_a_renamed_copy_is_always_the_right_type(game, tmp_path, shipped, copy):
    """A 24 byte .txi copied over N_CommM08.tga turned the clothing black."""
    plan = InstallPlan(method=InstallMethod.DIRECT_COPY, mod_root=tmp_path, file_mappings=[
        ModFileMapping(tmp_path / n, f"Override/{n}") for n in shipped])
    _pipeline([_mod()], game, tmp_path)._apply_renames(
        plan, Directives(rename_copies=[("N_CommM0801", "N_CommM08.tga")]))
    added = plan.file_mappings[len(shipped):]
    assert [m.dest_relative for m in added] == ([f"Override/{copy}"] if copy else [])
    assert all(m.source.suffix == Path(m.dest_relative).suffix for m in added)


# -- Patches for other mods -------------------------------------------------

@pytest.mark.parametrize("mods,expected", [
    ([JC, K1CP, HEADS], ["jc", "k1cp", "heads", "misc"]),
    ([JC, K1CP, HEADS, DIVERSITY], ["jc", "k1cp", "misc"]),
    ([K1CP, MANDO, SHADE], ["k1cp", "misc"]),
    ([], ["misc"]),
])
def test_only_patches_for_the_players_mods_are_chosen(mods, expected):
    dirs = parse_directives(UCO_GUIDE)
    assert dirs.companion_files
    assert wanted_patches([*reversed(UCO.values()), "UCO Lite.rar"], dirs.companion_skip,
                          mods, dirs.raw) == [UCO[k] for k in expected]


def test_the_patches_entry_never_downloads_the_main_file_again(game, tmp_path, monkeypatch):
    """Doing so put the overhaul's textures back over Better Twi'lek Heads."""
    from scraper import nexus
    files = [dict(file_id=1, file_name="UCO (FULL)-1282-4-1-1628534742.rar",
                  category_name="MAIN", is_primary=True),
             *(dict(file_id=i, file_name=n, category_name="OPTIONAL")
               for i, n in enumerate(UCO.values(), 2))]
    monkeypatch.setattr(nexus, "list_files", lambda *a: files)
    p = _pipeline([_mod("Ultimate Character Overhaul Patches", "guide:182",
                        instructions=UCO_GUIDE, host="nexus"),
                   _mod("KOTOR Community Patch", "1258")], game, tmp_path)
    chosen = p._nexus_chosen(p.mods[0], 1282, "key")
    assert [f["file_name"] for f in chosen] == [UCO["k1cp"], UCO["misc"]]


def test_mixed_patch_folders_follow_the_players_mods():
    skips = parse_directives(UCO_GUIDE).companion_skip
    mods = [HEADS, DIVERSITY, KnownMod("Thigh-High Boots for Twi'lek", "DarthParametric")]
    assert not unwanted_folder("Thigh-High Boots for Twi'lek/NPC Replacement/a.tpc", skips, mods)
    assert unwanted_folder("Better Twi'lek Male Heads/a.tpc", skips, mods)
    assert unwanted_folder("HD Carth Onasi/a.tpc", skips, mods)
    assert not unwanted_folder("Override/a.tpc", skips, mods)


def test_files_are_left_out_only_when_the_other_mod_is_used(game, tmp_path):
    patches = _mod("Ultimate Character Overhaul Patches", "guide:182", instructions=UCO_GUIDE)
    clothing = _mod("NPC Clothing M", "2516", author="Dark Hope")
    paths = ["Aesthetic Improvements/N_CommM07.tpc", "N_CommM07.tpc", "N_CommM05.tpc",
             "PLC_SSldCrps.tpc", "N_CommF01.tpc", "NPC Replacement/Optional/x.tpc"]

    def kept(mods):
        p = _pipeline(mods, game, tmp_path)
        pm, dirs = p.mods[0], p.mods[0].build_mod.directives
        assert p._leave_out_covered_files(pm, dirs)
        dirs.file_except = [*dirs.file_except, *pm.extra_except]
        return select_paths(paths, dirs)[0]

    assert kept([patches, clothing]) == ["N_CommM07.tpc", "N_CommF01.tpc"]
    assert kept([patches]) == [paths[0], "N_CommM07.tpc", "N_CommM05.tpc", "N_CommF01.tpc"]


def test_patch_deletions_never_touch_what_other_mods_installed():
    dirs = parse_directives(
        "Scroll down to the \"optional files\" section of the mod page and install the "
        "compatches: The K2CP, ensuring to delete C_DrdAstro01.tga and p_hk47_01.tga before "
        "moving to your override. If utilizing Darth Sapiens's HD Visas mod, also delete "
        "P_VisasH01.tga and P_VisasHD01.tga.")
    assert dirs.pre_install_delete == []
    assert dirs.file_except == ["C_DrdAstro01.tga", "p_hk47_01.tga"]
    assert dirs.file_except_if == [("Darth Sapiens's HD Visas mod",
                                    ["P_VisasH01.tga", "P_VisasHD01.tga"])]


# -- The guide's cleanup list ----------------------------------------------

CLEANLIST = """Mandatory Deletions: click Y to delete,P_BastilaH04.tpc
HD Male Clothing by Dark Hope,N_CommM01.tpc,N_CommM02.tpc
HD Malak and/or Cinemalak by Dark Hope/PoopaPoppaPalpatine,N_DarthMalak01.tpc
KOTOR 1 Community Patch,L_Alien02.mdl
HD Cleaning Droids by Dark Hope,N_astromech01.tpc
"""


def test_the_cleanup_list_is_answered_from_the_players_mods():
    mods = [KnownMod("NPC Clothing M", "Dark Hope"), K1CP]
    skip, applied = cleanlist.files_to_skip(cleanlist.parse(CLEANLIST), mods)
    assert skip == ["P_BastilaH04.tpc", "N_CommM01.tpc", "N_CommM02.tpc", "L_Alien02.mdl"]
    assert len(applied) == 3


@pytest.mark.parametrize("text", [None, "", "not a list"])
def test_no_cleanup_list_means_no_install(game, tmp_path, monkeypatch, text):
    """Without the list this mod would replace files of thirty other mods."""
    def fetch(_name):
        if text is None:
            raise OSError("offline")
        return text
    monkeypatch.setattr(cleanlist, "fetch", fetch)
    p = _pipeline([_mod(instructions="place cleanlist_k1.txt in the folder")], game, tmp_path)
    assert not p._leave_out_covered_files(p.mods[0], p.mods[0].build_mod.directives)
    assert p.mods[0].status == ModStatus.ERROR


@pytest.mark.parametrize("reference,name,author", [
    ("HD Astromechs by Dark Hope", "HD Astromech Droids", "Dark Hope"),
    ("HD Cleaning Droids by Dark Hope", "AstromechHD", "Dark Hope"),
    ("HQ Blasters by Sithspecter OR Droid Animations Fix by Zobizob",
     "High Quality Blasters", "Sithspecter"),
    ("K2CP by various authors", "K2 Community Patch", "Multiple; A Future Pilot"),
    ("JC's Mandalorians by JCarter426", "JC's Mandalorian Armor", "JCarter426"),
    ("The \"Saedhe's Head\" module of the TSLRCM Tweak Pack", "TSLRCM Tweak Pack", "Pavijan357"),
])
def test_loose_mod_references_are_recognised(reference, name, author):
    assert find(reference, [KnownMod(name, author)])


@pytest.mark.parametrize("reference,name,author", [
    ("HD Male Clothing by Dark Hope", "NPC Clothing F", "Dark Hope"),
    ("HD Male Clothing by Dark Hope", "PMHA05 HD", "Dark Hope"),
    ("HD War Droids by Dark Hope", "HD Astromech Droids", "Dark Hope"),
    ("Better Twi'lek Male Heads", "HD Twi'lek Females", "Dark Hope"),
    ("Republic Soldier's New Shade", "Republic Soldier Fix", "JCarter426"),
])
def test_similar_mods_are_not_confused(reference, name, author):
    assert find(reference, [KnownMod(name, author)]) is None


def test_every_guide_cleanup_entry_names_a_mod_in_that_guide():
    """Data check on the real names the guides use."""
    root = Path(__file__).resolve().parent
    data = json.loads((root / "data" / "cleanlist_names.json").read_text(encoding="utf-8"))
    for build, entry in data.items():
        mods = [KnownMod(*m) for m in entry["mods"]]
        assert [n for n in entry["cleanlist"] if not find(n, mods)] == [], build


# -- Installing again after a bad install -----------------------------------

def _record(game, name, ref, files):
    for rel, text in files.items():
        (game / rel).write_text(text)
    mod_manager.record_install(
        "KOTOR1", game, name=name, install_method="DIRECT_COPY", source_type="build",
        source_ref=ref, deploy_kind="loose",
        plan_file_mappings=[(rel, game / rel) for rel in files])


def test_installing_again_removes_only_its_own_untouched_leftovers(game):
    _record(game, "Fixes", "2659", {f"Override/{n}": n for n in
                                    ("old.tga", "shared.tga", "edited.tga", "same.tpc")})
    _record(game, "Other", "9", {"Override/shared.tga": "shared.tga"})
    (game / "Override" / "edited.tga").write_text("changed by the player")
    before = mod_manager.loose_files_of("KOTOR1", "Fixes", "2659")
    removed = mod_manager.remove_leftovers("KOTOR1", game, "Fixes", "2659", before,
                                           {"Override/same.tpc"})
    assert removed == ["old.tga"]
    assert sorted(f.name for f in (game / "Override").iterdir()) == \
        ["edited.tga", "same.tpc", "shared.tga"]
    assert list(mod_manager.loose_files_of("KOTOR1", "Fixes", "2659")) == ["Override/same.tpc"]
