"""The problems found while reviewing how builds are installed, one test each."""

import sys
import textwrap
import threading
import time
import zipfile

import pytest

import config as cfg
from installer import mod_manager as mm, pipeline as plmod
from installer.detector import InstallMethod, detect
from installer.pipeline import ModStatus, Pipeline
from installer.runner import PatcherCancelled, PatcherError, _stream_output
from scraper.build_scraper import BuildMod


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    (root / "Override").mkdir(parents=True)
    (root / "Modules").mkdir()
    (root / "dialog.tlk").write_bytes(b"VANILLA")
    (root / "chitin.key").write_bytes(b"k")
    return root


def put(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def archive(tmp_path, name, files):
    path = tmp_path / "in" / f"{name}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for rel, data in files.items():
            z.writestr(rel, data)
    return path


def mod(name, url="", file_id="", build="", host="local", instructions="", order=1, **kw):
    return BuildMod(install_order=order, file_id=file_id or f"local:{name.lower().replace(' ', '-')}",
                    slug=name.lower().replace(" ", "-"), name=name, url=str(url), game="KOTOR1",
                    section="", category="", note="", option_hint="", install_method_hint="",
                    build_key=build, instructions=instructions, source_host=host, guide_index=order,
                    **kw)


def run(mods, game, tmp_path, answer=None, **kw):
    """Install through the whole pipeline. Returns it and its log."""
    log, holder = [], {}

    def on_confirm(rid, title, body, options):
        threading.Timer(0.01, lambda: holder["p"].answer_confirm(rid, answer(title, options))).start()

    p = holder["p"] = Pipeline(mods, game, tmp_path / "dl", None, game_key="KOTOR1",
                               on_log=lambda m, tag="": log.append(m),
                               on_confirm=on_confirm if answer else None, **kw)
    p._run()
    return p, "\n".join(log)


def rec(name):
    return next(m for m in mm.load_manifest("KOTOR1").mods if m.name == name)


# 1. The chosen copy of the game ------------------------------------------------

def test_the_install_goes_to_the_active_copy_of_the_game(tmp_path, monkeypatch):
    from backend import server
    from backend.models import StartInstallRequest
    cfg.load(), cfg.load()      # as at startup: the second read adds the default copies
    second = cfg.add_profile("Second copy", "KOTOR1", str(tmp_path / "second"))
    other_game = cfg.add_profile("KOTOR 2 copy", "KOTOR2", str(tmp_path / "k2"))
    for d in ("second", "k2", "first"):
        put(tmp_path / d / "chitin.key"), put(tmp_path / d / "swkotor.exe")
    cfg.update_profile("KOTOR1", path=str(tmp_path / "first"))
    made = []

    class Fake:
        def __init__(self, **kw):
            made.append(kw)
            self.mods, self._thread, self.is_running = [], None, False

        def start(self):
            pass

    monkeypatch.setattr(server, "Pipeline", Fake)
    monkeypatch.setattr("installer.game_validate.is_kotor_install", lambda p: True)
    monkeypatch.setitem(server.state.loaded_mods, "k1_full", [mod("A", host="mega")])
    monkeypatch.setattr(server.state, "pipeline", None)

    def start(profile, path=None):
        r = server.install_start(StartInstallRequest(build_key="k1_full", profile=profile, game_path=path))
        assert r["ok"], r
        return made[-1]["game_key"], made[-1]["game_path"].name

    assert start(second["id"]) == (second["id"], "second")
    # A copy of the other game is never a target for this build.
    assert start(other_game["id"]) == ("KOTOR1", "first")
    # A folder picked for the second copy is saved there, not on the first.
    (tmp_path / "moved").mkdir()
    start(second["id"], str(tmp_path / "moved"))
    assert cfg.get_profile(second["id"])["path"] == str(tmp_path / "moved")
    assert cfg.get_profile("KOTOR1")["path"] == str(tmp_path / "first")


def test_a_second_copy_does_not_borrow_the_first_ones_library(game, tmp_path):
    run([mod("Base", archive(tmp_path, "base", {"a.tga": "a"}), file_id="1378")], game, tmp_path)
    p = Pipeline([], game, tmp_path, None, game_key="other-copy", game_type="KOTOR1")
    assert p._installed_ids() == set()


# 2. Which patcher folder ---------------------------------------------------------

def test_the_main_patcher_wins_over_one_in_a_patch_folder(tmp_path):
    for d in ("Compatibility Patch", "Zed Mod"):
        put(tmp_path / "m" / d / "tslpatchdata" / "changes.ini", "[Settings]")
        put(tmp_path / "m" / d / "TSLPatcher.exe")
    plan = detect(tmp_path / "m")
    assert plan.method is InstallMethod.TSLPATCHER
    assert plan.tslpatchdata.parent.name == plan.tslpatcher_exe.parent.name == "Zed Mod"


# 3 and 4. Which mods, in which order ---------------------------------------------

def test_two_alternatives_never_cancel_each_other(game, tmp_path):
    a = mod("Alpha Patcher", rules={"skip_if": ["Beta Patcher"]})
    b = mod("Beta Patcher", rules={"skip_if": ["Alpha Patcher"]}, order=2)
    c = mod("Gamma", rules={"skip_if": ["Beta Patcher"]}, order=3)
    p = Pipeline([a, b, c], game, tmp_path, None)
    p._resolve_skip_constraints()
    # Beta is out because of Alpha, so Beta is no reason to leave Gamma out.
    assert [m.status.name for m in p.mods] == ["PENDING", "SKIPPED", "PENDING"]


def test_an_installed_alternative_counts_too(game, tmp_path):
    run([mod("Beta Patcher", archive(tmp_path, "b", {"b.tga": "b"}))], game, tmp_path)
    log = []
    p = Pipeline([mod("Alpha", rules={"skip_if": ["Beta Patcher"]})], game, tmp_path, None,
                 game_key="KOTOR1", on_log=lambda m, t="": log.append(m))
    p._resolve_skip_constraints()
    assert p.mods[0].status is ModStatus.SKIPPED and "already installed" in log[0]


def test_only_the_layered_build_is_sorted_by_layer(game, tmp_path):
    names = [m.build_mod.name for m in _ordered(
        [mod("First", file_id="1", build="k1_full"),
         mod("Shared rule with a layer", file_id="guide:taris-reskin", build="k1_full", order=2),
         mod("Last", file_id="2", build="k1_full", order=3)], game, tmp_path)]
    assert names == ["First", "Shared rule with a layer", "Last"]


def test_a_mod_goes_after_the_one_it_needs(game, tmp_path):
    ids = [m.build_mod.file_id for m in _ordered(
        [mod("Tailor", file_id="1477", rules={"requires": ["1378"]}), mod("Other", file_id="5", order=2),
         mod("Robes", file_id="1378", order=3)], game, tmp_path)]
    assert ids == ["1378", "1477", "5"]


def _ordered(mods, game, tmp_path):
    p = Pipeline(mods, game, tmp_path, None)
    p._apply_layer_order()
    return p.mods


# 5 and 6. Taking mods out again ----------------------------------------------------

def test_removing_a_mod_brings_back_what_it_replaced(game, tmp_path):
    tex = put(game / "Override" / "tex.tga", "the player's own")
    for name in ("one", "two", "three"):
        run([mod(name, archive(tmp_path, name, {"tex.tga": name}))], game, tmp_path)
    assert tex.read_text() == "three"
    mm.disable("KOTOR1", game, rec("three").id)
    assert tex.read_text() == "two"
    mm.enable("KOTOR1", game, rec("three").id)
    assert tex.read_text() == "three"
    # Taking out one that is not on top changes nothing in the game.
    mm.uninstall("KOTOR1", game, rec("one").id)
    assert tex.read_text() == "three"
    mm.uninstall("KOTOR1", game, rec("three").id)
    assert tex.read_text() == "two"
    mm.uninstall("KOTOR1", game, rec("two").id)
    assert tex.read_text() == "the player's own"
    assert not [p for p in (cfg.CONFIG_DIR / "backups").rglob("*") if p.is_file()]


def test_switching_on_an_earlier_mod_leaves_the_later_ones_file(game, tmp_path):
    for name in ("one", "two"):
        run([mod(name, archive(tmp_path, name, {"tex.tga": name, f"{name}.tga": name}))], game, tmp_path)
    mm.disable("KOTOR1", game, rec("one").id)
    mm.enable("KOTOR1", game, rec("one").id)
    assert (game / "Override" / "tex.tga").read_text() == "two"
    assert (game / "Override" / "one.tga").read_text() == "one"


def test_the_last_installed_mod_is_named_as_the_winner(game, tmp_path):
    for name in ("one", "two"):
        run([mod(name, archive(tmp_path, name, {"tex.tga": name}))], game, tmp_path)

    def winner():
        c = next(c for c in mm.compute_conflicts("KOTOR1") if "tex.tga" in c["resource"].lower())
        return next(p["mod_name"] for p in c["participants"] if p["mod_id"] == c["winner_mod_id"])

    assert winner() == "two"
    run([mod("one", tmp_path / "in" / "one.zip")], game, tmp_path)      # installed again
    assert winner() == "one" == (game / "Override" / "tex.tga").read_text()


def test_reordering_swaps_the_file_in_the_game(game, tmp_path):
    for name in ("one", "two"):
        run([mod(name, archive(tmp_path, name, {"tex.tga": name}))], game, tmp_path)
    mm.reorder("KOTOR1", [rec("two").id, rec("one").id], game)
    assert (game / "Override" / "tex.tga").read_text() == "one"


def test_a_file_that_cannot_come_back_is_reported(game, tmp_path):
    import shutil
    for name in ("one", "two"):
        run([mod(name, archive(tmp_path, name, {"tex.tga": name}))], game, tmp_path)
    shutil.rmtree(tmp_path / "dl")
    said = []
    mm.disable("KOTOR1", game, rec("two").id, on_log=said.append)
    assert "one" in said[0] and "could not be put back" in said[0]


def test_a_failed_copy_puts_the_old_file_back(game, tmp_path, monkeypatch):
    put(game / "Override" / "tex.tga", "before")
    from installer.installer import InstallError

    def broken(plan, root, cb=None, **kw):
        (root / "Override" / "tex.tga").write_text("half")
        raise InstallError("disk trouble")
    monkeypatch.setattr(plmod, "install", broken)
    p, _ = run([mod("one", archive(tmp_path, "one", {"tex.tga": "one"}))], game, tmp_path)
    assert p.mods[0].status is ModStatus.ERROR
    assert (game / "Override" / "tex.tga").read_text() == "before"


# 7. Prerequisites ------------------------------------------------------------------

def _pair(tmp_path, first):
    needs = mod("Tailor", archive(tmp_path, "tailor", {"t.tga": "t"}), order=2,
                rules={"requires": [first.file_id]})
    return [first, needs]


def test_a_prerequisite_that_failed_holds_the_mod_back(game, tmp_path):
    p, log = run(_pair(tmp_path, mod("Robes", tmp_path / "gone.zip")), game, tmp_path)
    assert [m.status.name for m in p.mods] == ["ERROR", "SKIPPED"]
    assert "it needs Robes, which did not install" in log


def test_a_prerequisite_switched_off_in_the_library_does_not_count(game, tmp_path):
    robes = mod("Robes", archive(tmp_path, "robes", {"r.tga": "r"}), file_id="1378", host="local")
    run([robes], game, tmp_path)
    m = rec("Robes")
    p = Pipeline([mod("Tailor", rules={"requires": [m.source_ref]})], game, tmp_path, None, game_key="KOTOR1")
    assert p._unmet_requirements(p.mods[0]) == []
    mm.disable("KOTOR1", game, m.id)
    assert p._unmet_requirements(p.mods[0]) == [m.source_ref]


@pytest.mark.parametrize("answer,status", [(0, "DONE"), (1, "SKIPPED")])
def test_the_player_says_whether_a_manual_prerequisite_is_in(game, tmp_path, answer, status):
    first = mod("By hand", archive(tmp_path, "hand", {"notes.xyz": "do this"}))
    p, _ = run(_pair(tmp_path, first), game, tmp_path, answer=lambda t, o: o[answer])
    assert [m.status.name for m in p.mods] == ["MANUAL", status]


# 8. Imports --------------------------------------------------------------------------

def test_importing_waits_for_a_running_install(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend import library_routes as lr
    from backend.models import ImportFolderRequest, ImportRequest
    monkeypatch.setattr(lr, "_state", SimpleNamespace(pipeline=SimpleNamespace(is_running=True)))
    for r in (lr.import_mod(ImportRequest(game="KOTOR1", path=str(tmp_path))),
              lr.import_folder(ImportFolderRequest(game="KOTOR1", path=str(tmp_path)))):
        assert r.status_code == 409


def test_an_imported_file_is_installed_recorded_and_can_be_undone(game, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend import library_routes as lr
    from backend.models import ImportRequest
    events = []
    state = SimpleNamespace(pipeline=None, client=None, loaded_mods={},
                            hub=SimpleNamespace(publish=events.append))
    monkeypatch.setattr(lr, "_state", state)
    cfg.save({**cfg.load(), "download_dir": str(tmp_path / "dl")})
    put(game / "Override" / "tex.tga", "before")
    src = archive(tmp_path, "mine", {"tex.tga": "mine"})
    r = lr.import_mod(ImportRequest(game="KOTOR1", path=str(src), game_path=str(game)))
    assert r.status_code == 202
    deadline = time.time() + 10
    while not any(e.get("event") == "imported" for e in events) and time.time() < deadline:
        time.sleep(0.02)
    m = rec("mine")
    assert (m.source_type, m.source_ref) == ("import", str(src))
    assert [e["event"] for e in events if e["type"] == "pipeline"] == ["started", "finished"]
    # Its unpacked files count as in use, so "clear downloads" spares them.
    assert mm.cache_stats(tmp_path / "dl", mm.cache_refs("KOTOR1"))["entries"][0]["in_use"]
    mm.uninstall("KOTOR1", game, m.id)
    assert (game / "Override" / "tex.tga").read_text() == "before"
    assert sorted(p.name for p in src.parent.iterdir()) == ["mine.zip"]


# 9. Stopping a patcher ----------------------------------------------------------------

def _silent(tmp_path):
    """A program that starts another one, which writes a file a little later."""
    import os
    import subprocess
    marker = tmp_path / "still-running"
    child = f"import time; time.sleep(2.5); open({str(marker)!r}, 'w').close()"
    code = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    return marker, subprocess.Popen([sys.executable, "-c", textwrap.dedent(code)],
                                    stdout=subprocess.PIPE, text=True,
                                    start_new_session=os.name != "nt")


@pytest.mark.parametrize("stopped", [True, False])
def test_a_silent_patcher_can_be_stopped_and_times_out(tmp_path, stopped):
    marker, proc = _silent(tmp_path)
    stop = threading.Event()
    if stopped:
        threading.Timer(0.6, stop.set).start()
    began = time.monotonic()
    with pytest.raises(PatcherCancelled if stopped else PatcherError):
        _stream_output(proc, lambda line: None, 30 if stopped else 0.6, stop)
    assert time.monotonic() - began < 2.4
    time.sleep(2.6)
    assert not marker.exists(), "the program doing the work was left running"


def test_stopping_does_not_try_the_next_way_of_installing(tmp_path, monkeypatch):
    from installer import patcher_strategy as ps
    tried = []
    monkeypatch.setattr(ps, "get_execution_config",
                        lambda _: {"strategies": ["holopatcher_shim", "gui_manual"]})

    def shim(*a, **k):
        tried.append("shim")
        raise PatcherCancelled("stopped")
    monkeypatch.setattr(ps, "_try_holopatcher_shim", shim)
    monkeypatch.setattr(ps, "_try_gui_manual", lambda *a, **k: tried.append("gui"))
    with pytest.raises(PatcherCancelled):
        ps.run_tslpatcher_cascade(tmp_path, None, tmp_path)
    assert tried == ["shim"]


# Found while fixing the above -----------------------------------------------------------

def test_files_a_mod_leaves_out_are_not_recorded_as_its_own(game, tmp_path):
    run([mod("one", archive(tmp_path, "one", {"icon.tga": "one"}))], game, tmp_path)
    run([mod("two", archive(tmp_path, "two", {"icon.tga": "two", "new.tga": "n"}),
             rules={"no_overwrite": True})], game, tmp_path)
    assert [f.rel_path for f in rec("two").deployed_files] == ["Override/new.tga"]
    mm.uninstall("KOTOR1", game, rec("two").id)
    assert (game / "Override" / "icon.tga").read_text() == "one"


def test_clearing_downloads_spares_installed_mods_from_every_site(tmp_path):
    from installer.download_paths import download_folder_name
    refs = {"guide:ultimate-taris", "1258"}
    for r in (*refs, "guide:unused"):
        put(tmp_path / download_folder_name(r, "slug") / "a.zip")
    mm.clear_cache(tmp_path, keep_refs=refs)
    assert len(list(tmp_path.iterdir())) == 2


def test_downloads_from_older_versions_are_found_again(tmp_path):
    from installer.download_paths import adopt_old_folder, download_folder_name
    put(tmp_path / "guide%3A16_ultimate-character-overhaul" / "a.zip")
    adopt_old_folder(tmp_path, "guide:ultimate-character-overhaul", "ultimate-character-overhaul")
    name = download_folder_name("guide:ultimate-character-overhaul", "ultimate-character-overhaul")
    assert (tmp_path / name / "a.zip").exists()


def test_a_library_from_an_older_version_gets_the_lasting_ids(game, tmp_path):
    run([mod("Ultimate Character Overhaul", archive(tmp_path, "u", {"u.tga": "u"}))], game, tmp_path)
    m = mm.load_manifest("KOTOR1")
    m.mods[0].source_ref = "guide:16"
    mm.save_manifest(m)
    assert mm.load_manifest("KOTOR1").mods[0].source_ref == "guide:ultimate-character-overhaul"


# How mods are laid out -------------------------------------------------------------------

def test_the_player_picks_between_folders_with_the_same_files(game, tmp_path):
    files = {f"{c}/robe.tga": c for c in ("Blue", "Green", "Red")}
    asked = []

    def answer(title, options):
        asked.append(options)
        return "Green"
    run([mod("Robes", archive(tmp_path, "robes", files))], game, tmp_path, answer=answer)
    assert asked == [["Blue", "Green", "Red"]]
    assert (game / "Override" / "robe.tga").read_text() == "Green"


def test_an_official_build_does_not_stop_to_ask(game, tmp_path):
    files = {f"{c}/robe.tga": c for c in ("Blue", "Red")}
    _, log = run([mod("Robes", archive(tmp_path, "robes", files), build="k1_full")], game, tmp_path,
                 answer=lambda t, o: pytest.fail("asked"))
    assert "Red is used" in log


def test_game_folders_beside_override_are_installed(game, tmp_path):
    run([mod("Mix", archive(tmp_path, "mix", {
        "Mod/Override/a.tga": "a", "Mod/Movies/b.bik": "b", "Mod/StreamMusic/c.wav": "c",
        "Mod/Override/readme.txt": "r"}))], game, tmp_path)
    got = {p.relative_to(game).as_posix() for p in game.rglob("*") if p.is_file()}
    assert {"Override/a.tga", "Movies/b.bik", "StreamMusic/c.wav"} <= got
    assert "Override/readme.txt" not in got


# Speed and space ---------------------------------------------------------------------------

def test_mods_are_unpacked_ahead_but_installed_in_order(game, tmp_path, monkeypatch):
    unpacking, installed = {}, []
    real_unpack, real_install = Pipeline._unpack, Pipeline._install_one

    def unpack(self, pm):
        unpacking[pm.build_mod.name] = time.monotonic()
        real_unpack(self, pm)

    def install(self, pm, plan):
        installed.append((pm.build_mod.name, time.monotonic()))
        time.sleep(0.2)
        real_install(self, pm, plan)
    monkeypatch.setattr(Pipeline, "_unpack", unpack)
    monkeypatch.setattr(Pipeline, "_install_one", install)
    mods = [mod(f"m{i}", archive(tmp_path, f"m{i}", {"same.tga": str(i)}), order=i) for i in range(12)]
    p, _ = run(mods, game, tmp_path)
    assert [n for n, _ in installed] == [f"m{i}" for i in range(12)]
    assert unpacking["m2"] < installed[1][1], "nothing was unpacked ahead"
    assert unpacking["m11"] > installed[2][1], "everything was unpacked at once"
    assert (game / "Override" / "same.tga").read_text() == "11"
    assert all(m.status is ModStatus.DONE for m in p.mods)


def test_a_full_drive_is_noticed_before_anything_is_written(game, tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(plmod.shutil, "disk_usage", lambda p: SimpleNamespace(free=1024))
    p, _ = run([mod("Big", archive(tmp_path, "big", {"a.tga": "a"}))], game, tmp_path)
    assert p.mods[0].status is ModStatus.ERROR and "Not enough free space" in p.mods[0].error
    assert not list((game / "Override").iterdir())


def test_a_mod_can_never_write_or_remove_outside_the_game_folder(game, tmp_path):
    import os
    put(tmp_path / "outside" / "x.tga")
    join = mm._safe_joiner(game)
    assert join("Override/a.tga") == (game / "Override" / "a.tga").resolve()
    bad = ["../outside/x.tga", "Override/../../outside/x.tga", "..", "Override/../..", str(tmp_path / "outside" / "x.tga")]
    try:
        os.symlink(tmp_path / "outside" / "x.tga", game / "Override" / "link.tga")
        bad.append("Override/link.tga")
    except OSError:
        pass        # Windows without the right to make links
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(tmp_path / "outside"), str(game / "Linked"))
        bad.append("Linked/x.tga")
    for rel in bad:
        with pytest.raises(mm.ModManagerError):
            join(rel)
