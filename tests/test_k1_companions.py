"""KOTOR 1 companion textures and portraits (issue 162)."""

from dataclasses import replace

import pytest

from installer import mod_manager
from installer.detector import InstallMethod, InstallPlan, NamespaceOption
from installer.mod_ids import guide_id
from installer.pipeline import ModStatus, Pipeline
from scraper import hosts, nexus
from scraper.deadlystream import DeadlyStreamClient
from tests.test_download_pause_resume import FakeResp
from tests.test_install_flow_bugs import archive, mod, put

FEN_ID = guide_id("Fen's Jolee")
FEN_DEFAULT = "Fen's - Jolee-1192-1.zip"
FEN_ICONIC = "Fen's - Jolee Iconic Colors-1192-1.zip"


@pytest.fixture(params=["k1_full", "k1_spoilerfree"])
def build(request):
    return request.param


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    (root / "Override").mkdir(parents=True)
    return root


def install(game, entry, *downloads):
    """Use small archives with the same names inside as the real downloads."""
    p = Pipeline([entry], game, game.parent / "dl", None, game_key="KOTOR1")
    pm = p.mods[0]
    pm.archive_paths = [archive(game.parent, f"{entry.slug}-{i}", files)
                        for i, files in enumerate(downloads)]
    p._extract_and_install(pm)
    assert pm.status == ModStatus.DONE, pm.error
    p._run_texture_cleanup()
    return set(mod_manager.loose_files_of("KOTOR1", entry.name, entry.file_id))


def test_fen_adds_only_jolees_head_over_the_hd_body_and_portraits(game, build):
    override = game / "Override"
    put(override / "PO_pjolee.tpc", "HD portrait")
    put(override / "po_pjolee3.tga", "party selection")
    body = {f"p_jolee{part}01.{ext}": "HD" for part in ("ba", "bb") for ext in ("tga", "txi")}
    install(game, mod("Jolee Bindo HD", file_id="1935", host="deadlystream", build=build), body)
    fen = mod("Fen's Jolee", file_id=FEN_ID, host="nexus", build=build,
              instructions="Download the default, not the iconic recolor. "
                           "Move ONLY P_joleeh01.tga and P_joleeh01.txi to your override.")
    names = ["P_joleeh01.tga", "P_joleeh01.txi", "P_JoleeBB01.tga", "P_JoleeBB01.txi",
             "PO_pjolee.tga", "po_pjolee3.tga"]
    files = install(game, fen, {f"Fens - Jolee/Fens - Jolee/{n}": "Fen" for n in names})
    assert files == {"Override/P_joleeh01.tga", "Override/P_joleeh01.txi"}
    assert (override / "P_joleeh01.tga").read_text() == "Fen"
    assert all((override / n).read_text() == "HD" for n in body)
    assert (override / "PO_pjolee.tpc").read_text() == "HD portrait"
    assert (override / "po_pjolee3.tga").read_text() == "party selection"


def test_an_extra_archive_without_the_head_cannot_replace_jolees_clothes(game, build):
    clothes = put(game / "Override/p_joleebb01.tga", "HD")
    fen = mod("Fen's Jolee", file_id=FEN_ID, host="nexus", build=build)
    files = install(game, fen, {"p_joleebb01.tga": "other clothes"},
                    {"P_JoleeH01.TGA": "head", "P_joleeh01.txi": "settings"})
    assert files == {"Override/P_JoleeH01.TGA", "Override/P_joleeh01.txi"}
    assert clothes.read_text() == "HD"


def test_missing_head_is_reported_and_leaves_the_game_alone(game, build):
    fen = mod("Fen's Jolee", file_id=FEN_ID, host="nexus", build=build)
    p = Pipeline([fen], game, game.parent / "dl", None, game_key="KOTOR1")
    pm = p.mods[0]
    pm.archive_paths = [archive(game.parent, "clothing", {"p_joleebb01.tga": "wrong"})]
    p._extract_and_install(pm)
    assert pm.status == ModStatus.ERROR and "P_joleeh01.tga" in pm.error
    assert not list((game / "Override").iterdir())
    assert not mod_manager.load_manifest("KOTOR1").mods


def test_quanon_keeps_canderous_clothes_patch_and_portrait(game, build):
    override = game / "Override"
    put(override / "PO_pcanderous.tpc", "HD portrait")
    body = {"p_CandBA01.tga": "body", "p_CandBA01.txi": "settings", "P_CandBB01.tga": "clothes"}
    patch = {"P_CandBB01.txi": "patch"}
    install(game, mod("HD Canderous Ordo", file_id="1123", host="deadlystream", build=build),
            body, patch)
    head = mod("Quanon's Canderous Ordo", file_id="941", host="deadlystream", build=build,
               instructions="Move only P_CandH01.tga to your override.")
    files = install(game, head, {f"Quanon_CandOrdo_Reskin/{n}": "Quanon"
                                 for n in [*body, *patch, "P_CandH01.tga", "PO_pcanderous.tga"]})
    assert files == {"Override/P_CandH01.tga"}
    assert (override / "P_CandH01.tga").read_text() == "Quanon"
    for n, data in {**body, **patch, "PO_pcanderous.tpc": "HD portrait"}.items():
        assert (override / n).read_text() == data


@pytest.mark.parametrize("file_id,portrait,keep", [
    ("1001", "PO_phk47.tga", ["p_hk47_01.tga", "p_hk47_01.txi"]),
    ("1894", "po_pt3m33.tga", ["P_t3m3_01.tga", "PO_pt3m3.tga", "PO_pt3m32.tga"]),
    ("1133", "PO_pcarth3.tga", ["P_CarthBA01.tga", "P_CarthBB01.tga", "P_CarthBB01.txi"]),
    ("2031", "po_pzaalbar3.tga", ["P_Zaalbar02.tga", "PO_pzaalbar.tga", "PO_pzaalbar2.tga"]),
])
def test_leave_out_the_downloads_portrait_without_deleting_an_earlier_one(
        game, build, file_id, portrait, keep):
    existing = put(game / "Override" / portrait, "earlier portrait")
    entry = mod("Reskin", file_id=file_id, host="deadlystream", build=build,
                instructions=f"Delete {portrait} before moving the other files to the override.")
    files = install(game, entry, {n: "reskin" for n in [portrait.lower(), *keep]})
    assert files == {f"Override/{n}" for n in keep}
    assert existing.read_text() == "earlier portrait"


@pytest.mark.parametrize("file_id,wanted,others", [
    ("1133", "Carth Onasi (new clothes).rar",
     ["Carth Onasi.rar", "P_Carth  (Vurt's KotOR Visual Resurgence) 2026.rar"]),
    ("1123", "Canderous OrdoHD (new clothes).rar",
     ["Canderous Ordo.rar", "P_Cand  (Vurt's KotOR Visual Resurgence) 2026.rar"]),
    ("2031", "ZaalbarHD.rar", ["ZaalbarHD (Vurt's KotOR Visual Resurgence).rar"]),
    (FEN_ID, FEN_DEFAULT, [FEN_ICONIC]),
])
def test_only_the_recommended_download_and_its_patch_are_reused(game, build, file_id, wanted, others):
    entry = mod("Reskin", file_id=file_id, host="nexus" if file_id == FEN_ID else "deadlystream",
                build=build,
                patch_urls=["https://mega.nz/file/patch"] if file_id == "1123" else [])
    p = Pipeline([entry], game, game.parent / "dl", None)
    pm = p.mods[0]
    folder = p._mod_dir(pm)
    paths = [put(folder / n) for n in [wanted, *others]]
    patches = [put(folder / "_linked_patch_1/Canderous Patch.rar")] if entry.patch_urls else []
    p._write_cache_manifest(folder, paths + patches, sources=p._cache_sources(pm))
    assert p._cached_for(pm, folder) == [paths[0], *patches]

    # A finished download from an older build can hold just the wrong version.
    # Its linked patch alone would also leave Canderous without his clothes.
    for old in paths[1:]:
        p._write_cache_manifest(folder, [old, *patches], sources=p._cache_sources(pm))
        assert p._cached_for(pm, folder) == []


def test_fen_picks_the_default_on_nexus_even_if_the_recolor_is_newer(game, build, monkeypatch):
    fen = mod("Fen's Jolee", file_id=FEN_ID, host="nexus", build=build)
    default = {"file_name": FEN_DEFAULT, "category_name": "MAIN"}
    iconic = {"file_name": FEN_ICONIC, "category_name": "MAIN",
              "is_primary": True, "uploaded_timestamp": 2}
    monkeypatch.setattr(nexus, "list_files", lambda *a: [iconic, default])
    p = Pipeline([fen], game, game.parent / "dl", None)
    assert p._nexus_chosen(p.mods[0], 1192, "test") == [default]


def test_a_fresh_download_gets_the_new_clothes_and_the_linked_patch(game, build, monkeypatch):
    hd = mod("HD Canderous Ordo", file_id="1123", host="deadlystream", build=build,
             patch_urls=["https://mega.nz/file/patch"])
    client = DeadlyStreamClient()
    p = Pipeline([hd], game, game.parent / "dl", client)
    pm = p.mods[0]
    wanted = "Canderous OrdoHD (new clothes).rar"
    # DeadlyStream can reveal each file's name only in the download headers.
    names = ["Canderous Ordo.rar", wanted, "P_Cand  (Vurt's KotOR Visual Resurgence) 2026.rar"]
    client.list_download_records = lambda *a: [{"name": "Download", "url": n} for n in names]
    client._get = lambda name, **kw: FakeResp(
        b"clothes", 200, {"Content-Disposition": f'attachment; filename="{name}"'})
    monkeypatch.setattr(hosts, "download_from_host",
                        lambda host, url, folder, *a: [put(folder / "Canderous Patch.rar")])
    p._download_mod(pm)
    assert [f.name for f in pm.archive_paths] == [wanted, "Canderous Patch.rar"]
    assert p._cached_for(pm, p._mod_dir(pm)) == pm.archive_paths


def test_reinstalling_the_pair_repairs_an_older_full_build(game):
    hd = mod("Jolee Bindo HD", file_id="1935", host="deadlystream", build="k1_full")
    fen = mod("Fen's Jolee", file_id=FEN_ID, host="nexus", build="k1_full")
    body = {"p_joleebb01.tga": "HD"}
    head = {"p_joleeh01.tga": "head", "p_joleeh01.txi": "settings"}
    old = {**head, "p_joleebb01.tga": "Fen", "PO_pjolee.tga": "extra portrait"}
    install(game, hd, body)
    install(game, replace(fen, rules={"file_only": []}), old)
    assert (game / "Override/p_joleebb01.tga").read_text() == "Fen"

    install(game, hd, body)
    assert install(game, fen, old) == {f"Override/{name}" for name in head}
    assert (game / "Override/p_joleebb01.tga").read_text() == "HD"
    assert not (game / "Override/PO_pjolee.tga").exists()
    record = next(m for m in mod_manager.load_manifest("KOTOR1").mods if m.name == fen.name)
    mod_manager.uninstall("KOTOR1", game, record.id)
    assert (game / "Override/p_joleebb01.tga").read_text() == "HD"
    assert not (game / "Override/p_joleeh01.tga").exists()


def test_reinstalling_canderous_records_the_linked_patch_once(game):
    # The old download and the patch spell the same file differently.
    hd = mod("HD Canderous Ordo", file_id="1123", host="deadlystream", build="k1_full")
    install(game, replace(hd, slug="canderous-ordo"),
            {"p_candbb01.txi": "old", "P_CandH01.tga": "wrong head"})
    files = install(game, hd, {"P_CandBB01.tga": "clothes"}, {"P_CandBB01.txi": "patch"})
    assert sorted(f.lower() for f in files) == ["override/p_candbb01.tga", "override/p_candbb01.txi"]
    assert (game / "Override/p_candbb01.txi").read_text() == "patch"
    record, = mod_manager.load_manifest("KOTOR1").mods
    mod_manager.uninstall("KOTOR1", game, record.id)
    assert not list((game / "Override").iterdir())


def test_juhani_leaves_the_head_to_real_cathar_head(game, build):
    full = build == "k1_full"
    entry = mod("Juhani Appearance Overhaul" if full else "JAO and Patch",
                file_id="1669" if full else "guide:jao", build=build,
                host="deadlystream" if full else "mega",
                instructions="Use the Body & Lightsaber version." if full else "")
    options = [("juh_all", "All-in-one"), ("juh_head", "Head only"),
               ("juh_bodysaber", "Body and lightsaber"), ("juh_headsaber", "Head and lightsaber")]
    plan = InstallPlan(method=InstallMethod.TSLPATCHER, mod_root=game,
                       namespaces=[NamespaceOption(k, n if full or i == 2 else "DO NOT USE", "",
                                                   game / f"{k}.ini")
                                   for i, (k, n) in enumerate(options)])
    head = mod("Juhani Real Cathar Head", file_id="702", host="deadlystream", build=build, order=2)
    p = Pipeline([entry, head], game, game.parent / "dl", None)
    p._apply_layer_order()
    assert [pm.build_mod for pm in p.mods] == [entry, head]
    assert p._patch_runs(p.mods[0], plan, entry.directives, ask=False) == [2]


def test_bastila_uses_regular_install_without_offering_the_unsafe_options(game, build, monkeypatch):
    full = build == "k1_full"
    entry = mod("Bastila's Dark Bodysuit" if full else "BDB", build=build,
                file_id="1006" if full else "guide:bdb", host="deadlystream" if full else "mega",
                instructions="Use the regular install." if full else "")
    labels = (["Regular Install", "[OPTIONAL] Replace Standard Clothing", "[OPTIONAL] Gain on Taris"]
              if full else ["USE THIS ONE", "DO NOT USE", "DO NOT USE"])
    plan = InstallPlan(method=InstallMethod.TSLPATCHER, mod_root=game,
                       namespaces=[NamespaceOption(k, n, "", game / f"{k}.ini")
                                   for k, n in zip(("Regular", "Replace", "Taris"), labels)])
    p = Pipeline([entry], game, game.parent / "dl", None)
    monkeypatch.setattr(p, "_pick_option", lambda *a: pytest.fail("The guide chose Regular"))
    assert p._patch_runs(p.mods[0], plan, entry.directives) == [0]


def test_full_build_keeps_the_players_portraits(game):
    entry = mod("Stylized Portraits by Tinman888", file_id="1929", host="deadlystream",
                build="k1_full")
    portrait = put(game / "Override/PO_PMHA1.tga", "player")
    files = install(game, entry, {"NPCs/PO_pJolee.tga": "party", "PCs/Male/PO_PMHA1.tga": "PC"})
    assert files == {"Override/PO_pJolee.tga"}
    assert portrait.read_text() == "player"


@pytest.mark.parametrize("file_id,wanted,other", [
    ("1929", "Stylized_Portraits_KOTOR_Light.7z", "Stylized Portraits by Tinman888.zip"),
    ("1909", "Random HD UI Elements.zip", "T3M4 Request.zip"),
])
def test_full_build_skips_optional_portrait_downloads(game, file_id, wanted, other):
    entry = mod("Portraits", file_id=file_id, host="deadlystream", build="k1_full")
    p = Pipeline([entry], game, game.parent / "dl", None)
    assert p._filter_cached([game / other, game / wanted], entry) == [game / wanted]
    assert p._filter_cached([game / other], entry) == []
