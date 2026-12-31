"""HD Darth Malak: the guide lets the player pick red or blue eyes."""

import pytest

from installer.pipeline import ModStatus
from tests.test_install_flow_bugs import archive, mod
from tests.test_patch_options import _run

EYES = ["Malak (Blue Eyes)", "Malak (Red Eyes)"]
HEADS = ("N_DarthMalakh01.tga", "N_JediMalekH02.tga")
GUIDE = ("Download Instructions Do not download the .tga file. Installation Instructions If intending to "
         "use CineMalak below (recommended!), select your preferred head texture from the Malak (Red Eyes) "
         "or Malak (Blue Eyes) folders and move the files within to your override. You can ignore "
         "N_DarthMalak01.tga, unless you do not want to use CineMalak, in which case you should also move "
         "it to your override.")


@pytest.mark.parametrize("build", ["k1_full", "k1_spoilerfree"])
@pytest.mark.parametrize("answer, used", [(EYES[0], EYES[0]), (EYES[1], EYES[1]), ("", EYES[1])],
                         ids=["blue", "red", "question closed"])
def test_the_player_picks_the_eye_colour(tmp_path, build, answer, used):
    game = tmp_path / "game"
    (game / "Override").mkdir(parents=True)
    # Laid out like the real download.
    files = {f"{eyes}/{head}": eyes for eyes in EYES for head in HEADS} | {"N_DarthMalak01.tga": "body"}
    entry = mod("HD Darth Malak", url=archive(tmp_path, "Malak", files), file_id="980", build=build,
                instructions=GUIDE, install_method="Loose-File Mod")
    p, log, asked = _run([entry], game, tmp_path, answer)
    assert p.mods[0].status == ModStatus.DONE, log
    assert [options for _, options in asked] == [EYES]
    assert {(game / "Override" / head).read_text() for head in HEADS} == {used}
    # The spoiler-free build takes the body from CineMalak, the next mod.
    assert (game / "Override" / "N_DarthMalak01.tga").exists() == (build == "k1_full")
