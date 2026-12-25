"""The screen size used for widescreen mods (issue 151)."""
import pytest

from installer import screen_size

DECK = """Screen 0: minimum 320 x 200, current 800 x 1280, maximum 16384 x 16384
eDP connected primary 800x1280+0+0 right (normal left inverted right x axis y axis) 100mm x 150mm
   800x1280      60.00*+
"""


@pytest.mark.parametrize("typed", ["1280x800", "1280*800", " 1280 X 800 ", "1280\u00d7800"])
def test_common_ways_to_type_a_size_are_understood(typed):
    assert screen_size.normalize(typed) == "1280x800"


@pytest.mark.parametrize("typed", ["", None, "big", "1280", "1280x", "0x0", "1280x800x3"])
def test_text_that_is_not_a_size_is_not_used(typed):
    assert screen_size.normalize(typed) == ""


def test_the_players_size_wins_over_the_detected_one(monkeypatch):
    monkeypatch.setattr(screen_size, "detect", lambda: "3440x1440")
    assert screen_size.choose("1280*800") == "1280x800"
    assert screen_size.choose("") == "3440x1440"


def test_a_handheld_screen_on_its_side_is_read_as_landscape():
    assert screen_size.parse_xrandr(DECK) == "1280x800"


def test_the_primary_screen_is_preferred():
    out = ("HDMI-1 connected 3440x1440+0+0 (normal)\n"
           "eDP-1 connected primary 1920x1200+3440+0 (normal)\n")
    assert screen_size.parse_xrandr(out) == "1920x1200"
    assert screen_size.parse_xrandr("") == ""


def _connector(root, name, status, modes):
    (root / name).mkdir()
    (root / name / "status").write_text(status + "\n")
    (root / name / "modes").write_text(modes)


def test_the_screen_is_found_without_xrandr(tmp_path, monkeypatch):
    _connector(tmp_path, "card0-eDP-1", "connected", "800x1280\n")
    _connector(tmp_path, "card0-HDMI-A-1", "disconnected", "")
    assert screen_size.from_drm(tmp_path) == "1280x800"
    _connector(tmp_path, "card0-DP-1", "connected", "2560x1440\n1920x1080\n")
    assert screen_size.from_drm(tmp_path) == "2560x1440"

    def missing(*a, **k):
        raise FileNotFoundError("xrandr")
    monkeypatch.setattr(screen_size.sys, "platform", "linux")
    monkeypatch.setattr(screen_size.subprocess, "run", missing)
    monkeypatch.setattr(screen_size, "from_drm", lambda: "1280x800")
    assert screen_size.detect() == "1280x800"


def test_the_saved_size_is_kept_in_a_form_the_installer_reads(monkeypatch):
    from backend import server
    from backend.models import SettingsModel
    saved = {}
    monkeypatch.setattr(server.cfg, "load", lambda: dict(saved))
    monkeypatch.setattr(server.cfg, "save", saved.update)
    server.set_settings(SettingsModel(preferred_resolution="1280*800"))
    assert server.get_settings()["preferred_resolution"] == "1280x800"
