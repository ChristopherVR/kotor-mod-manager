"""Keep every test away from the real settings and mod library of whoever runs it."""

import pytest

import config as cfg


@pytest.fixture(autouse=True)
def _own_settings_folder(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("settings")
    monkeypatch.setattr(cfg, "CONFIG_DIR", folder)
    monkeypatch.setattr(cfg, "CONFIG_FILE", folder / "config.json")
