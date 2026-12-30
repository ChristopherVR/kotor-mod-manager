"""
Which options of a patcher mod are run, and that no patch is ever run twice.

The patcher here is a stand-in that does what makes the real one dangerous to run
again: it ADDS a line to a file the whole game shares.
"""
import struct
import threading
import zipfile
from pathlib import Path

import pytest

from installer import mod_manager as mm
from installer import patch_options, patch_presence, patcher_strategy as ps, pipeline as plmod
from installer.build_directives import Directives, match_option_index, parse_directives
from installer.detector import _parse_namespaces
from installer.patch_guard import PatchGuard
from installer.patch_presence import GameBefore, looks_installed
from installer.pipeline import ModStatus, Pipeline
from installer.runner import PatcherCancelled, PatcherError
from scraper.build_scraper import BuildMod

AREA = "Modules/danm13.mod"

ROBES = [("k_bbb", "100% Brown"), ("k_bbb_ng", "100% Brown (No Gloves)"),
         ("k_brb", "Brown-Red-Blue"), ("k_brb-a", "Brown-Red-Blue Alternative")]
ROBES_GUIDE = ("Installation Instructions When installing, use the screenshots provided to determine "
               "which robe style you would like to use. Aesthetically, I strongly recommend the "
               "Brown-Red-Blue Alternative.")
TAILOR = [("basic", "JC's Jedi Tailor for K1 - Basic Installation"),
          ("comp_100brown", "100% Brown Compatibility Patch",
           "This is a compatibility patch for the 100% Brown option of my Cloaked Jedi Robes mod.")]
TAILOR_GUIDE = ("Installation Instructions If you use Cloaked Jedi Robes's 100% Brown option, make "
                "sure to install the 100% Brown compatibility patch after the main mod installation "
                "(re-run the executable).")
SLAVES = [("Massage Removal", "No Flirting with Davik's Slaves"),
          ("Massage DS Points", "Dark Side Points for Massage Request")]


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    (root / "Override").mkdir(parents=True)
    (root / "Modules").mkdir()
    (root / AREA).write_text("area\n")
    (root / "dialog.tlk").write_text("talk")
    return root


@pytest.fixture
def patcher(monkeypatch):
    """Adds "<option>" to the area. `fail` holds options that then report an error."""
    class Fake:
        runs, fail, stop = [], set(), set()

        def __call__(self, exe, game_dir, data, index=0, cb=None, **_):
            options = _parse_namespaces(data / "namespaces.ini")
            name = options[index].name if options else "only"
            self.runs.append(name)
            with open(game_dir / AREA, "a") as f:
                f.write(name + "\n")
            (game_dir / "Override" / "new.2da").write_text(name)
            if name in self.stop:
                raise PatcherCancelled("Installation cancelled.")
            if name in self.fail:
                raise PatcherError("[Error] it broke")
    fake = Fake()
    fake.runs, fake.fail, fake.stop = [], set(), set()
    monkeypatch.setattr(plmod, "run_holopatcher", fake)
    monkeypatch.setattr(ps, "run_holopatcher", fake)
    monkeypatch.setattr(ps, "find_system_holopatcher", lambda: Path("HoloPatcher.exe"))
    monkeypatch.setattr(ps, "get_execution_config", lambda _: {})
    return fake


def _mod(tmp_path, name, options=(), guide="", build="k1_full", file_id="", exe="TSLPatcher.exe",
         files=None):
    path = tmp_path / "in" / f"{name}.zip"
    path.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for rel, data in (files or {}).items():
            z.writestr(rel, data)
        if not files:
            z.writestr(exe, "MZ")
            z.writestr("tslpatchdata/changes.ini", f"; {name}\nFile0=danm13.mod\nFile1=new.2da")
        if options:
            z.writestr("tslpatchdata/namespaces.ini", "[Namespaces]\n" + "".join(
                f"Namespace{i}={o[0]}\n" for i, o in enumerate(options, 1)) + "".join(
                f"\n[{o[0]}]\nIniName={o[0]}.ini\nName={o[1]}\nDescription={(*o, '')[2]}\n"
                for o in options))
            for o in options:
                z.writestr(f"tslpatchdata/{o[0]}.ini", f"; {name} {o[0]}\nFile0=danm13.mod\nFile1=new.2da")
    return BuildMod(install_order=1, file_id=file_id or f"local:{name.lower().replace(' ', '-')}",
                    slug=name.lower().replace(" ", "-"), name=name, url=str(path), game="KOTOR1",
                    section="", category="", note="", option_hint="", install_method_hint="",
                    build_key=build, instructions=guide, source_host="local")


def _run(mods, game, tmp_path, answer=None, **kw):
    log, asked, holder = [], [], {}

    def on_confirm(rid, title, body, options):
        asked.append((title, options))
        reply = answer(title, options) if callable(answer) else answer
        threading.Timer(0.01, lambda: holder["p"].answer_confirm(rid, reply)).start()
    p = holder["p"] = Pipeline(mods, game, tmp_path / "dl", None, game_key="KOTOR1",
                               auto_unattended=True, on_log=lambda m, t="": log.append(m),
                               on_confirm=on_confirm if answer is not None else None, **kw)
    p._run()
    return p, "\n".join(log), asked


def _area(game):
    return (game / AREA).read_text().splitlines()[1:]


def _tailor(tmp_path, **kw):
    return _mod(tmp_path, "JC's Jedi Tailor", TAILOR, TAILOR_GUIDE, **kw)


def _robes(tmp_path, **kw):
    return _mod(tmp_path, "Cloaked Jedi Robes", ROBES, ROBES_GUIDE, **kw)


# Two of the same tailor (#157) ---------------------------------------------------------

@pytest.mark.parametrize("exe", ["TSLPatcher.exe", "HoloPatcher.exe"])
@pytest.mark.parametrize("build", ["k1_full", ""])
def test_a_re_run_for_an_option_that_does_not_apply_never_repeats_the_main_one(
        game, tmp_path, patcher, build, exe):
    p, log, asked = _run([_tailor(tmp_path, build=build, exe=exe)], game, tmp_path, "")
    assert p.mods[0].status is ModStatus.DONE, p.mods[0].error
    assert _area(game) == [TAILOR[0][1]] and not asked


def test_a_named_option_the_mod_lacks_is_left_out_and_reported(game, tmp_path, patcher):
    guide = "Install the main mod, then re-run the patcher and select the K1CP compatibility install option."
    _, log, _ = _run([_mod(tmp_path, "Voices", [("a", "Main"), ("b", "Extra Voices")], guide)],
                     game, tmp_path)
    assert _area(game) == ["Main"]
    assert "no option called 'K1CP compatibility'" in log


def test_a_version_for_the_community_patch_is_not_put_on_top_of_the_basic_one(game, tmp_path, patcher):
    guide = ("If running the Community Patch, install the Community Patch-Compatible install option; "
             "otherwise, select Basic. For other outfits re-run the patcher.")
    _run([_mod(tmp_path, "Back in Black", [("a", "Basic"), ("b", "Community Patch Compatible")], guide)],
         game, tmp_path)
    assert _area(game) == ["Community Patch Compatible"]


# Add-ons that depend on another mod ----------------------------------------------------------

@pytest.mark.parametrize("picked,expected", [
    ("100% Brown", [t[1] for t in TAILOR]),
    ("100% Brown (No Gloves)", [t[1] for t in TAILOR]),
    ("Brown-Red-Blue", [TAILOR[0][1]]),
])
def test_the_brown_patch_follows_the_robes_the_player_picked(game, tmp_path, patcher, picked, expected):
    _, _, asked = _run([_robes(tmp_path), _tailor(tmp_path)], game, tmp_path, picked)
    assert _area(game) == [picked, *expected] and len(asked) == 1


def test_the_picked_robes_are_remembered_for_a_later_install(game, tmp_path, patcher):
    _run([_robes(tmp_path)], game, tmp_path, "100% Brown")
    _, _, asked = _run([_tailor(tmp_path)], game, tmp_path, "")
    assert _area(game)[1:] == [t[1] for t in TAILOR] and not asked


@pytest.mark.parametrize("yes", [True, False])
def test_robes_from_an_older_version_of_the_app_are_asked_about(game, tmp_path, patcher, yes):
    _run([_robes(tmp_path)], game, tmp_path, "100% Brown")
    m = mm.load_manifest("KOTOR1")
    m.mods[0].options = None
    mm.save_manifest(m)
    _, _, asked = _run([_tailor(tmp_path)], game, tmp_path, lambda t, o: o[0 if yes else 1])
    assert len(asked) == 1
    assert _area(game)[1:] == [t[1] for t in TAILOR[:2 if yes else 1]]


@pytest.mark.parametrize("build,file_id", [("k1_full", "x"), ("k1_spoilerfree", "2303")])
@pytest.mark.parametrize("picked,icons", [("100% Brown", "All Brown"), ("Brown-Red-Blue", "Brown-Red-Blue"),
                                          ("Brown-Red-Blue Alternative - recommended",
                                           "Brown-Red-Blue Alternative")])
def test_icons_match_the_robes(game, tmp_path, patcher, picked, icons, build, file_id):
    folders = ("All Brown", "Brown-Red-Blue", "Brown-Red-Blue Alternative")
    icon_mod = _mod(tmp_path, "HD Robe Icons for JC's Cloaked Jedi Robes", build=build, file_id=file_id,
                    files={f"JC's Cloaked Jedis/{f}/ia_robe.tga": f for f in folders})
    _run([_robes(tmp_path, build=build, file_id="1378"), icon_mod], game, tmp_path, picked)
    assert (game / "Override" / "ia_robe.tga").read_text() == icons


# Asking instead of taking the first (#158) -------------------------------------------------------

def test_a_choice_the_guide_leaves_to_the_player_is_asked(game, tmp_path, patcher):
    _, _, asked = _run([_robes(tmp_path)], game, tmp_path, "100% Brown (No Gloves)")
    title, options = asked[0]
    assert options[0] == "Brown-Red-Blue Alternative - recommended" and len(options) == 4
    assert _area(game) == ["100% Brown (No Gloves)"]


@pytest.mark.parametrize("answer", ["", None])
def test_the_recommended_option_is_used_when_nobody_answers(game, tmp_path, patcher, answer):
    _run([_robes(tmp_path)], game, tmp_path, answer)
    assert _area(game) == ["Brown-Red-Blue Alternative"]


def test_options_nothing_is_said_about_are_asked_in_an_official_build(game, tmp_path, patcher):
    _, _, asked = _run([_mod(tmp_path, "Mystery", [("a", "Red"), ("b", "Blue")])], game, tmp_path, "Blue")
    assert _area(game) == ["Blue"] and asked[0][1] == ["Red", "Blue"]


def test_a_retry_does_not_ask_again(game, tmp_path, patcher):
    patcher.fail = {"100% Brown"}
    p, _, asked = _run([_robes(tmp_path)], game, tmp_path, "100% Brown")
    assert p.mods[0].status is ModStatus.ERROR
    patcher.fail = set()
    p.retry_failed()
    p._run()
    assert _area(game) == ["100% Brown"] and len(asked) == 1


# The option the guide recommends (#156) ------------------------------------------------------------

@pytest.mark.parametrize("build,file_id", [("k1_full", ""), ("k1_spoilerfree", "2214"), ("", "")])
def test_option_2_is_the_second_one_even_with_spaces_in_its_key(game, tmp_path, patcher, build, file_id):
    guide = "Installation Instructions I personally recommend option 2."
    _, _, asked = _run([_mod(tmp_path, "Slaves", SLAVES, guide, build=build, file_id=file_id)],
                       game, tmp_path, "")
    assert _area(game) == [SLAVES[1][1]] and not asked


def test_option_numbers():
    d = Directives(namespace_preferences=["option 2"])
    assert match_option_index(["a", "b", "c"], d) == 1
    assert match_option_index(["Option 1", "Option 20", "Option 2"], d) == 2
    assert match_option_index(["Option 1", "Option 3"], d) is None, "the mod numbers its own"
    assert match_option_index(["a"], d) is None


@pytest.mark.parametrize("text,prefs,choice", [
    ("I personally recommend option 2.", ["option 2"], False),
    ("My personal recommendation would be option 2 or 3 (if using X).", ["option 2"], True),
    ("If using Options 2 or 3 of Multifire, I would recommend the full version.", [], False),
    ("Do not use option 3.", [], False),
    ("Which of the three versions is used is up to your preference.", [], True),
    ("If you would like to use the alternate heads, copy them.", [], False),
])
def test_what_the_guide_says_about_options(text, prefs, choice):
    d = parse_directives(text)
    assert [p for p in d.namespace_preferences if p.startswith("option ")] == prefs
    assert d.player_choice is choice


@pytest.mark.parametrize("guide,expected", [
    ("Aesthetically, I strongly recommend the Brown-Red-Blue Alternative.", 3),
    ("I recommend Brown-Red-Blue.", 2),
    ("If you like it plain, use 100% Brown.", None),
    ("I recommend 100% Brown and Brown-Red-Blue.", None),
    ("I do not recommend Brown-Red-Blue.", None),
])
def test_an_option_recommended_by_name(guide, expected):
    assert patch_options.recommended([o[1] for o in ROBES], guide) == expected


# A patch that failed or is there already ---------------------------------------------------------------

def test_a_failed_patcher_is_undone_before_the_next_way_is_tried(game, tmp_path, patcher, monkeypatch):
    patcher.fail = {"only"}
    monkeypatch.setattr(ps, "_try_win32_automation", lambda exe, g, cb: (
        (g / AREA).write_text((g / AREA).read_text() + "by hand\n"), ps.StrategyResult(True, "win32"))[1])
    p, _, _ = _run([_mod(tmp_path, "Plain")], game, tmp_path)
    assert p.mods[0].status is ModStatus.DONE and _area(game) == ["by hand"]


def test_an_error_the_guide_expects_does_not_install_the_mod_again(game, tmp_path, patcher, monkeypatch):
    patcher.fail = {"only"}
    monkeypatch.setattr(ps, "_try_win32_automation", lambda *a: pytest.fail("patched twice"))
    p, _, _ = _run([_mod(tmp_path, "HQ Blasters", build="k1_spoilerfree", file_id="861")], game, tmp_path)
    assert p.mods[0].status is ModStatus.DONE and _area(game) == ["only"]


def test_nothing_is_left_of_a_patch_that_failed(game, tmp_path, patcher, monkeypatch):
    """Not even the first step, when the second one is what failed."""
    patcher.fail = {TAILOR[1][1]}
    monkeypatch.setattr(ps, "_try_win32_automation", lambda *a: pytest.fail("cannot pick an option"))
    p, _, _ = _run([_robes(tmp_path), _tailor(tmp_path)], game, tmp_path, "100% Brown")
    assert p.mods[1].status is ModStatus.ERROR
    assert _area(game) == ["100% Brown"]
    assert (game / "Override" / "new.2da").read_text() == "100% Brown"
    patcher.fail = set()
    p.retry_failed()
    p._run()
    assert _area(game) == ["100% Brown", *(t[1] for t in TAILOR)]


def test_stopping_a_patcher_undoes_it(game, tmp_path, patcher):
    patcher.stop = {"only"}
    p, _, _ = _run([_mod(tmp_path, "Plain")], game, tmp_path)
    assert _area(game) == [] and "were undone" in p.mods[0].error
    assert not (game / "Override" / "new.2da").exists()


def test_installing_a_mod_again_does_not_patch_it_in_twice(game, tmp_path, patcher):
    plain, other = _mod(tmp_path, "Plain"), _mod(tmp_path, "Other")
    _run([plain, other], game, tmp_path)
    for _ in range(3):
        p, log, _ = _run([plain], game, tmp_path)
        assert p.mods[0].status is ModStatus.DONE and "already in your game" in log
    assert _area(game) == ["only", "only"], "one line for each of the two mods"


def test_a_clean_copy_of_the_game_is_patched_again(game, tmp_path, patcher):
    a, b = _mod(tmp_path, "Plain"), _mod(tmp_path, "Other")
    _run([a, b], game, tmp_path)
    (game / AREA).write_text("area\n")
    (game / "Override" / "new.2da").unlink()
    _run([b], game, tmp_path)
    assert _area(game) == ["only"]
    _run([a, b], game, tmp_path)
    assert _area(game).count("only") == 2


def test_a_patch_is_run_again_when_another_mod_replaced_the_file(game, tmp_path, patcher):
    plain = _mod(tmp_path, "Plain")
    whole = _mod(tmp_path, "Whole Area", files={"Modules/danm13.mod": "new area\n"})
    _run([plain], game, tmp_path)
    _run([whole, plain], game, tmp_path)
    assert _area(game) == ["only"]


def test_every_listed_option_keeps_its_number(tmp_path):
    ini = tmp_path / "namespaces.ini"
    ini.write_text("[Namespaces]\r\nNamespace1=No Section\r\nNamespace2=Two Words \r\n\r\n"
                   "[Two Words]\r\nName=Second\r\nDescription=See [readme] first\r\nIniName=b.ini\r\n")
    got = _parse_namespaces(ini)
    assert [(o.key, o.name, o.ini_path.name) for o in got] == [
        ("No Section", "No Section", "changes.ini"), ("Two Words", "Second", "b.ini")]
    assert got[1].description == "See [readme] first"


def test_a_compiled_script_is_put_back(game):
    ini = game.parent / "changes.ini"
    ini.write_text("[CompileList]\nFile0=talk.nss\n")
    script = game / "Override" / "talk.ncs"
    script.write_text("old")
    guard = PatchGuard(game, ini)
    script.write_text("newer")
    assert guard.undo() and script.read_text() == "old"
    guard.close()


def test_a_file_that_cannot_be_put_back_is_admitted(game):
    guard = PatchGuard(game, None)
    (game / AREA).write_text("something else")
    assert not guard.undo()


# In the game, but not through this app --------------------------------------------------------------

LEAVE, AGAIN = "Leave it as it is", "Install it anyway"


def _erf(members):
    """A module archive holding these files."""
    names, data = list(members), list(members.values())
    keys = 160
    sizes = keys + 24 * len(names)
    at = sizes + 8 * len(names)
    head = struct.pack("<4s4sIIIIII", b"MOD ", b"V1.0", 0, 0, len(names), 160, keys, sizes)
    out = head.ljust(160, b"\0")
    out += b"".join(n.encode().ljust(16, b"\0") + struct.pack("<IHH", i, 2027, 0)
                    for i, n in enumerate(names))
    for d in data:
        out += struct.pack("<II", at, len(d))
        at += len(d)
    return out + b"".join(data)


def _tlk(*texts):
    out, at = struct.pack("<4s4sIII", b"TLK ", b"V3.0", 0, len(texts), 20 + 40 * len(texts)), 0
    for t in texts:
        out += struct.pack("<I16sIIIIf", 7, b"", 0, 0, at, len(t), 0.0)
        at += len(t)
    return out + "".join(texts).encode()


def _seller(tmp_path, name="Seller", files=("seller.utc", "seller.dlg", "seller.tga"), **kw):
    return _mod(tmp_path, name, files={
        "TSLPatcher.exe": "MZ",
        "tslpatchdata/changes.ini": f"; {name}\n[InstallList]\nfolder0=Override\n[folder0]\n" + "".join(
            f"File{i}={f}\n" for i, f in enumerate(files)) + "[GFFList]\nFile0=danm13.mod\n[danm13.mod]\nAddField0=x\n",
        **{f"tslpatchdata/{f}": f"{name if 'shared' not in f else ''} {f}" for f in files}}, **kw)


def _by_hand(game, name="Seller", files=("seller.utc", "seller.dlg", "seller.tga")):
    for f in files:
        (game / "Override" / f).write_text(f"{name} {f}")


@pytest.mark.parametrize("answer,runs", [(LEAVE, 0), ("", 0), (None, 0), (AGAIN, 1)])
def test_a_mod_installed_by_hand_is_not_added_twice_without_asking(game, tmp_path, patcher, answer, runs):
    _by_hand(game)
    p, log, asked = _run([_seller(tmp_path)], game, tmp_path, answer)
    assert p.mods[0].status is ModStatus.DONE, p.mods[0].error
    assert len(_area(game)) == runs and len(asked) == (answer is not None)
    assert ("looks like it is in your game already" in log) is (not runs)


def test_a_new_mod_is_installed_without_a_question(game, tmp_path, patcher):
    _, log, asked = _run([_seller(tmp_path)], game, tmp_path, LEAVE)
    assert _area(game) == ["only"] and not asked and "twice" not in log


def test_one_answer_can_cover_every_mod_like_it(game, tmp_path, patcher):
    for n in ("One", "Two", "Three"):
        _by_hand(game, n, (f"{n}.utc", f"{n}.dlg"))
    mods = [_seller(tmp_path, n, (f"{n}.utc", f"{n}.dlg")) for n in ("One", "Two", "Three")]
    _, _, asked = _run(mods, game, tmp_path, lambda t, o: o[2])
    assert not _area(game) and len(asked) == 1


def test_a_mod_from_an_older_version_of_the_app_is_recognised(game, tmp_path, patcher):
    """Its library entry says nothing about patches."""
    _run([_seller(tmp_path)], game, tmp_path)
    _by_hand(game)
    m = mm.load_manifest("KOTOR1")
    m.mods[0].patches, m.mods[0].options = [], None
    mm.save_manifest(m)
    _, _, asked = _run([_seller(tmp_path)], game, tmp_path, LEAVE)
    assert _area(game) == ["only"] and len(asked) == 1


def test_files_another_mod_of_the_run_brought_are_no_evidence(game, tmp_path, patcher):
    shared = ("shared.utc", "shared.dlg")
    first = _mod(tmp_path, "Shared", files={f"Override/{f}": f" {f}" for f in shared})
    second = _seller(tmp_path, files=shared)
    _, _, asked = _run([first, second], game, tmp_path, LEAVE)
    assert _area(game) == ["only"] and not asked
    # Nor in a later run, when the library knows whose they are.
    third = _seller(tmp_path, "Third", shared)
    _, _, asked = _run([third], game, tmp_path, LEAVE)
    assert _area(game) == ["only"] * 2 and not asked


def test_a_patch_the_app_knows_is_gone_is_run_again_without_asking(game, tmp_path, patcher):
    seller = _seller(tmp_path)
    whole = _mod(tmp_path, "Whole Area", files={"Modules/danm13.mod": "new area\n"})
    _run([seller], game, tmp_path)
    _by_hand(game)
    _, _, asked = _run([whole, seller], game, tmp_path, LEAVE)
    assert _area(game) == ["only"] and not asked


def _presence(game, tmp_path, ini, files, others=()):
    data = tmp_path / "patch"
    data.mkdir(exist_ok=True)
    for name, content in files.items():
        (data / name).write_bytes(content)
    (data / "changes.ini").write_text(ini)
    return looks_installed(data / "changes.ini", GameBefore(game), set(others))


def test_files_inside_a_module_are_recognised(game, tmp_path):
    ini = ("[InstallList]\nf0=modules\\danm13.mod\n[f0]\nFile0=jc_tailor.utc\nFile1=jc_tail.dlg\n"
           "[GFFList]\nFile0=m13aa.git\n[m13aa.git]\nAddField0=x\n")
    files = {"jc_tailor.utc": b"tailor", "jc_tail.dlg": b"hello"}
    (game / AREA).write_bytes(_erf({"jc_tailor": b"tailor", "jc_tail": b"hello", "other": b"x"}))
    assert _presence(game, tmp_path, ini, files) is True
    assert _presence(game, tmp_path, ini, {**files, "jc_tailor.utc": b"Tailor"}) is False
    (game / AREA).write_bytes(_erf({"other": b"x"}))
    assert _presence(game, tmp_path, ini, files) is False


def test_a_mod_without_files_is_recognised_by_its_texts(game, tmp_path):
    texts = [f"A long description of item {i} that only this one mod has." for i in range(2)]
    ini = "[TLKList]\nStrRef0=0\n[2DAList]\nTable0=baseitems.2da\n[baseitems.2da]\nAddRow0=x\n"
    append = {"append.tlk": _tlk("Robe", *texts)}
    (game / "dialog.tlk").write_bytes(_tlk("Robe"))
    assert _presence(game, tmp_path, ini, append) is False
    (game / "dialog.tlk").write_bytes(_tlk("Robe", *texts))
    assert _presence(game, tmp_path, ini, append) is True
    assert _presence(game, tmp_path, ini, {"append.tlk": _tlk("Robe")}) is None, "too short to tell"


def test_one_shared_file_is_not_enough(game, tmp_path):
    """Thematic The One and the KOTOR Community Patch, in the KOTOR 1 build."""
    ini = "[InstallList]\nf0=Override\n[f0]\nFile0=a.utc\n[GFFList]\nFile0=b.git\n[b.git]\nAddField0=x\n"
    (game / "Override" / "a.utc").write_bytes(b"same")
    assert _presence(game, tmp_path, ini, {"a.utc": b"same"}) is None


def test_what_does_and_does_not_count_as_installed(game, tmp_path):
    ini = "[InstallList]\nf0=Override\n[f0]\n" + "".join(f"File{i}={i}.tga\n" for i in range(8))
    adds = ini + "[2DAList]\nTable0=appearance.2da\n[appearance.2da]\nCopyRow0=x\n"
    files = {f"{i}.tga": b"mine" for i in range(8)}
    for i in range(8):
        (game / "Override" / f"{i}.tga").write_bytes(b"mine" if i < 3 else b"a texture pack")
    assert _presence(game, tmp_path, adds, files) is True, "the rest was replaced since"
    assert _presence(game, tmp_path, ini, files) is False, "only copies files, so it can run again"
    changes = ini + "[2DAList]\nTable0=appearance.2da\n[appearance.2da]\nChangeRow0=x\n"
    assert _presence(game, tmp_path, changes, files) is False, "changing a value twice is harmless"
    assert _presence(game, tmp_path, adds, files, [f"override/{i}.tga" for i in range(3)]) is None
    (game / "Override" / "7.tga").unlink()
    assert _presence(game, tmp_path, adds, files) is False, "one file is not there"


def test_a_modded_game_is_pointed_out_when_a_mod_cannot_be_recognised(game, tmp_path, patcher):
    plain = _mod(tmp_path, "Plain", files={"TSLPatcher.exe": "MZ", "tslpatchdata/changes.ini":
                                           "[GFFList]\nFile0=danm13.mod\n[danm13.mod]\nAddField0=x\n"})
    for i in range(30):
        (game / "Override" / f"old{i}.tga").write_text("x")
    _, log, asked = _run([plain], game, tmp_path, "")
    assert _area(game) == ["only"] and not asked
    assert "30 mod files this app did not install" in log and "Could not tell" in log


# Official builds have mods that come with the same files -------------------------------------------------

TEXT = "A long description that two mods of the same author both come with."


@pytest.fixture
def sharing(game, monkeypatch):
    """Two mods that add the same file to an area and the same text to the game."""
    (game / AREA).write_bytes(_erf({"door": b"d"}))
    (game / "dialog.tlk").write_bytes(_tlk("Robe"))
    runs = []

    def patch(exe, game_dir, data, index=0, cb=None, **_):
        n = len(runs)
        runs.append(data.parent.name)
        old = {k: (game_dir / AREA).read_bytes()[at[0][0]:at[0][0] + at[0][1]]
               for k, at in patch_presence._entries(game_dir / AREA).items()}
        (game_dir / AREA).write_bytes(_erf({**old, "merchant": b"same", f"own{n}": b"o"}))
        texts = [t.decode() for t in patch_presence._texts(game_dir / "dialog.tlk")]
        (game_dir / "dialog.tlk").write_bytes(_tlk(*texts, TEXT))
    monkeypatch.setattr(plmod, "run_holopatcher", patch)
    monkeypatch.setattr(ps, "run_holopatcher", patch)
    monkeypatch.setattr(ps, "find_system_holopatcher", lambda: Path("HoloPatcher.exe"))
    monkeypatch.setattr(ps, "get_execution_config", lambda _: {})
    return runs


def _sharer(tmp_path, name):
    return _mod(tmp_path, name, build="k1_full", files={
        "TSLPatcher.exe": "MZ", "tslpatchdata/merchant.utc": "same",
        "tslpatchdata/append.tlk": _tlk(TEXT),
        "tslpatchdata/changes.ini": f"; {name}\n[TLKList]\nStrRef0=0\n[InstallList]\nf0=Modules\\danm13.mod\n"
                                    "[f0]\nFile0=merchant.utc\n[GFFList]\nFile0=danm13.mod\n"
                                    "[danm13.mod]\nAddField0=x\n"})


def test_a_build_finished_in_two_sittings_is_not_asked_about(game, tmp_path, sharing):
    """What the first mod put in the area and in the texts says nothing about the second."""
    _run([_sharer(tmp_path, "First")], game, tmp_path)
    _, _, asked = _run([_sharer(tmp_path, "First"), _sharer(tmp_path, "Second")], game, tmp_path, LEAVE)
    assert len(sharing) == 2 and not asked
    inside = {m.name: set(m.inside) for m in mm.load_manifest("KOTOR1").mods}
    assert "modules/danm13.mod|merchant" in inside["First"]
    assert "modules/danm13.mod|own1" in inside["Second"]
    assert any(i.startswith("dialog.tlk|") for i in inside["First"])


def test_nor_when_an_older_version_of_the_app_installed_the_first_one(game, tmp_path, sharing):
    _run([_sharer(tmp_path, "First")], game, tmp_path)
    m = mm.load_manifest("KOTOR1")
    m.mods[0].inside, m.mods[0].patches, m.mods[0].options = None, [], None
    mm.save_manifest(m)
    _, _, asked = _run([_sharer(tmp_path, "Second")], game, tmp_path, LEAVE)
    assert len(sharing) == 2 and not asked
    # The one it did install is still recognised.
    _, _, asked = _run([_sharer(tmp_path, "First")], game, tmp_path, LEAVE)
    assert len(sharing) == 2 and len(asked) == 1


def test_the_same_mod_put_in_by_hand_is_still_recognised(game, tmp_path, sharing):
    (game / AREA).write_bytes(_erf({"door": b"d", "merchant": b"same"}))
    (game / "dialog.tlk").write_bytes(_tlk("Robe", TEXT))
    _, _, asked = _run([_sharer(tmp_path, "First")], game, tmp_path, LEAVE)
    assert not sharing and len(asked) == 1


@pytest.mark.parametrize("damaged", [b"", b"MOD V1.0", b"MOD V1.0" + b"\xff" * 200, b"RIM V1.0" + b"\xff" * 200,
                                     b"plain text that is no archive" * 9])
def test_a_damaged_file_in_the_game_does_not_hold_up_the_install(game, tmp_path, patcher, damaged):
    (game / "Modules" / "broken.mod").write_bytes(damaged)
    (game / "dialog.tlk").write_bytes(b"TLK V3.0" + b"\xff" * 100)
    p, _, asked = _run([_seller(tmp_path)], game, tmp_path, LEAVE)
    assert p.mods[0].status is ModStatus.DONE and _area(game) == ["only"] and not asked


@pytest.mark.parametrize("old", [True, False])
def test_only_records_of_an_older_version_leave_room_for_doubt(game, tmp_path, patcher, old):
    """A new version of a mod, or its second part, has a patch the library does not list."""
    def bare(note):
        return _mod(tmp_path, "Bare", files={"TSLPatcher.exe": "MZ", "tslpatchdata/changes.ini":
                    f"; {note}\n[GFFList]\nFile0=danm13.mod\n[danm13.mod]\nAddField0=x\n"})
    _run([bare("one")], game, tmp_path)
    if old:
        m = mm.load_manifest("KOTOR1")
        m.mods[0].inside, m.mods[0].patches = None, []
        mm.save_manifest(m)
    import shutil
    shutil.rmtree(tmp_path / "dl", ignore_errors=True)
    _, _, asked = _run([bare("two")], game, tmp_path, LEAVE)
    assert len(asked) == old and len(_area(game)) == (1 if old else 2)


def test_the_edits_have_to_be_there_too(game, tmp_path):
    """Another mod can come with all the same files, but not with the same edits."""
    ini = ("[InstallList]\nf0=Override\n[f0]\nFile0=a.utc\nFile1=b.utc\n"
           "[2DAList]\nTable0=appearance.2da\n[appearance.2da]\nAddRow0=row\n"
           "[row]\nlabel=My_Tailor\nstrref=32115\nmodel=2DAMEMORY1\n"
           "[GFFList]\nFile0=area.git\n[area.git]\n!Destination=Modules\\danm13.mod\nAddField0=spot\n"
           "[spot]\nFieldType=Struct\nAddField0=ref\n[ref]\nFieldType=ResRef\nValue=My_Trigger\n")
    files = {"a.utc": b"a", "b.utc": b"b"}
    for name, data in files.items():
        (game / "Override" / name).write_bytes(data)
    table = game / "Override" / "appearance.2da"
    table.write_bytes(b"2DA V2.b my_tailor\0")
    (game / AREA).write_bytes(_erf({"area": b"GIT ... my_trigger ..."}))
    assert _presence(game, tmp_path, ini, files) is True
    (game / AREA).write_bytes(_erf({"area": b"GIT ... ..."}))
    assert _presence(game, tmp_path, ini, files) is False
    (game / AREA).write_bytes(_erf({"area": b"GIT ... my_trigger ..."}))
    table.write_bytes(b"2DA V2.b\0")
    assert _presence(game, tmp_path, ini, files) is False


def test_the_question_can_be_switched_off(game, tmp_path, patcher):
    _by_hand(game)
    _, log, asked = _run([_seller(tmp_path)], game, tmp_path, LEAVE, ask_if_installed=False)
    assert _area(game) == ["only"] and not asked and "twice" not in log
    # What the app itself patched in is still never added twice.
    _run([_seller(tmp_path)], game, tmp_path, LEAVE, ask_if_installed=False)
    assert _area(game) == ["only"]


def test_the_switch_is_saved():
    from backend import server
    from backend.models import SettingsModel
    assert server.get_settings()["ask_if_installed"] is True
    server.set_settings(SettingsModel(**{**server.get_settings(), "ask_if_installed": False}))
    assert server.get_settings()["ask_if_installed"] is False

# Choices a guide words as advice (#164) --------------------------------------------------------------

SENNI = [("1", "Senni Vek Restoration"), ("2", "Senni Vek's Ambush")]
SENNI_GUIDE = ("Installation Instructions For realism I personally recommend the \"Senni Vek's Ambush\" "
               "install, but if you'd like to remain as close to vanilla as possible, choose the Senni "
               "Vek Restoration instead.")
FIRST = "NOTE: You MUST install the main part of my mod before installing this patch!"
TWILEK = [("Main", "Main Installation"),
          ("svr", "RC-K1CP/Senni Vek Restoration Compatibility", FIRST),
          ("sva", "Senni Vek's Ambush Compatibility", FIRST),
          ("up", "[Optional] Upscaled Textures", FIRST),
          ("necks", "[Optional] Original Necks", FIRST)]
TWILEK_GUIDE = (
    "Installation Instructions Run the installer and install the Main Installation first. Once the main "
    "install is completed, select the optional upscaled textures install option and install it, if "
    "desired. If using the original necks option of Ashton Scorpius's Better Twi'lek Males mod, also "
    "ensure to run the \"[Optional] Original Necks\" install option. Finally, if using the Senni Vek Mod, "
    "ensure to also re-run the installer and select the compatibility patch for whichever version of "
    "that mod you've chosen to use (Senni Vek's Ambush or Senni Vek Restoration).")
NECKS = [("Option 1", "Option A - Slim Necks"), ("Option 2", "Option B - Original Necks")]


@pytest.mark.parametrize("answer,installed", [
    ("Senni Vek Restoration", "Senni Vek Restoration"), ("", "Senni Vek's Ambush"),
    (None, "Senni Vek's Ambush")])
def test_a_recommendation_with_an_alternative_is_asked(game, tmp_path, patcher, answer, installed):
    _, _, asked = _run([_mod(tmp_path, "Senni Vek Mod", SENNI, SENNI_GUIDE)], game, tmp_path, answer)
    assert _area(game) == [installed]
    if answer is not None:
        assert [o for _, o in asked] == [["Senni Vek's Ambush - recommended", "Senni Vek Restoration"]]


@pytest.mark.parametrize("picked,patch", [("Senni Vek Restoration", TWILEK[1][1]),
                                          ("Senni Vek's Ambush - recommended", TWILEK[2][1])])
def test_a_patch_follows_the_version_picked_and_never_replaces_the_mod(game, tmp_path, patcher, picked, patch):
    _run([_mod(tmp_path, "Senni Vek Mod", SENNI, SENNI_GUIDE),
          _mod(tmp_path, "Twi'lek Male NPC Diversity", TWILEK, TWILEK_GUIDE)], game, tmp_path, picked)
    assert _area(game)[1:] == ["Main Installation", patch]


def test_the_patch_is_left_out_without_the_mod_it_is_for(game, tmp_path, patcher):
    _run([_mod(tmp_path, "Twi'lek Male NPC Diversity", TWILEK, TWILEK_GUIDE)], game, tmp_path, "")
    assert _area(game) == ["Main Installation"]


@pytest.mark.parametrize("picked,expected", [(NECKS[0][1], []), (NECKS[1][1], [TWILEK[4][1]])])
def test_an_extra_follows_an_option_picked_in_another_mod(game, tmp_path, patcher, picked, expected):
    guide = "Choose whether to use the slim or original necks; your preference."
    _run([_mod(tmp_path, "Better Twi'lek Heads", NECKS, guide),
          _mod(tmp_path, "Twi'lek Male NPC Diversity", TWILEK, TWILEK_GUIDE)], game, tmp_path, picked)
    assert _area(game)[1:] == ["Main Installation", *expected]


@pytest.mark.parametrize("wanted", [[], ["OPTION: Glow"], ["OPTION: Glow", "OPTION: Smoke"]])
def test_extras_are_one_question_until_the_player_has_enough(game, tmp_path, patcher, wanted):
    guide = "Install the main option. If you would like more effects, re-run the installer for them."
    options = [("m", "Main Installation"), ("g", "OPTION: Glow"), ("s", "OPTION: Smoke")]
    todo = list(wanted)
    _, _, asked = _run([_mod(tmp_path, "Effects", options, guide)], game, tmp_path,
                       lambda t, o: todo.pop(0) if todo else o[0])
    assert _area(game) == ["Main Installation", *wanted]
    assert len(asked) == min(len(wanted) + 1, 2)


@pytest.mark.parametrize("names,guide,expected", [
    (["Standard", "Standard + Assassin"],
     "If you would like her to be an assassin, install the \"Standard + Assassin\" option. "
     "Otherwise, simply install \"Standard.\"", (True, 0)),
    (["Standard", "No Force Rating"], "First choose your base install option, either Standard or No "
     "Force Rating.", (True, None)),
    (["Basic Installation", "Community Patch-Compatible Installation"],
     "If running the Community Patch, install the Community Patch-Compatible install option; otherwise, "
     "select Basic.", (False, None)),
    (["Red Robes", "Blue Robes"], "I recommend Red Robes. Do not use Blue Robes.", (False, None)),
])
def test_when_a_guide_offers_more_than_one_option(names, guide, expected):
    assert patch_options.offered(names, guide) == expected


@pytest.mark.parametrize("text,choice", [
    ("The choice of which version to use is up to you; I recommend A.", True),
    ("Recommend the version without overlays, but it's personal preference.", True),
    ("If you don't like the changes, install the latter; otherwise, install the former.", True),
    ("Apply it after running the main install option of your choice, if using it.", True),
    ("If you would like her to wear an outfit instead of robes, re-run the patcher.", False),
    ("If using the Community Patch, install that option; otherwise, select Basic.", False),
    ("If you want both the fix and the model, download just the second file.", False),
])
def test_wording_that_leaves_a_choice_to_the_player(text, choice):
    assert parse_directives(text).player_choice is choice


@pytest.mark.parametrize("name,guide,advice", [
    ("ADD-ON: Party Item", "Select the default install, not M4-78, then select the \"ADD-ON: Party Item\" "
     "install option, and install that as well.", "add"),
    ("Optional - Mines on Dxun", "Recommend running all three options, the main install first.", "add"),
    ("[Optional] Upscaled Textures", "The use of the upscaled textures or not is your preference, though "
     "I recommend them.", "suggest"),
    ("[Optional] Extra Textures", "I recommend NOT re-running the patcher to install the extra textures.", ""),
    ("OPTION: Hideout Only", "Use the compatible install option.", ""),
])
def test_what_the_guide_says_about_an_extra(name, guide, advice):
    assert patch_options.extra_advice(name, guide) == advice


def test_the_guides_short_name_finds_the_patch(game, tmp_path, patcher):
    options = [("a", "Main Mod Installation"), ("b", "KOTOR 1 Community Patch Compatibility Patch")]
    _run([_mod(tmp_path, "KOTOR Community Patch", build="k1_spoilerfree", file_id="1258"),
          _mod(tmp_path, "Voices", options, build="k1_spoilerfree", file_id="1426")], game, tmp_path)
    assert _area(game) == ["only", *(o[1] for o in options)]


@pytest.mark.parametrize("screen,installed", [("1920x1080", "16:9 Display"), ("1024x768", "4:3 Display")])
def test_an_option_made_for_the_shape_of_the_screen(game, tmp_path, patcher, screen, installed):
    options = [("a", "4:3 Display"), ("b", "16:9 Display")]
    _run([_mod(tmp_path, "Ending", options)], game, tmp_path, screen_resolution=screen)
    assert _area(game) == [installed]


def test_an_uninstall_option_is_never_offered(game, tmp_path, patcher):
    options = [("a", "INSTALL: Blade"), ("b", "UNINSTALL: Blade"), ("c", "Red Blade")]
    _, _, asked = _run([_mod(tmp_path, "Blade", options)], game, tmp_path, "Red Blade")
    assert asked[0][1] == ["INSTALL: Blade", "Red Blade"] and _area(game) == ["Red Blade"]


@pytest.mark.parametrize("answer,text", [("Corrections only", b"plain"), ("", b"moderated")])
def test_the_games_text_is_asked_about_when_it_is_up_to_the_player(game, tmp_path, answer, text):
    guide = ("The choice of which version to use is up to you; I recommend PC Response Moderation, but "
             "if you prefer only bugfixes it is compatible.")
    mod = _mod(tmp_path, "Dialogue Fixes", guide=guide, files={
        "Corrections only/dialog.tlk": "plain", "PC Response Moderation version/dialog.tlk": "moderated"})
    _, _, asked = _run([mod], game, tmp_path, answer)
    assert (game / "dialog.tlk").read_bytes() == text
    assert asked[0][1] == ["PC Response Moderation version - recommended", "Corrections only"]


@pytest.mark.parametrize("build", ["k1_full", "k1_spoilerfree"])
def test_a_part_the_guide_wants_alone_is_installed_alone(game, tmp_path, patcher, build):
    options = [("a", "INSTALL: Lamps Fix"), ("b", "OPTIONAL: Rune Covered Pillars Facing"),
               ("c", "UNINSTALL: Rune Covered Pillars Facing")]
    _, _, asked = _run([_mod(tmp_path, "KOTOR Community Patch", build=build, file_id="1258"),
                        _mod(tmp_path, "Missing Lamps Fix", options, build=build, file_id="1545")],
                       game, tmp_path, "")
    assert _area(game) == ["only", options[1][1]] and not asked
