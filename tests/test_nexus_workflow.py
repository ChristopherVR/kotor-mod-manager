"""Check the names and descriptions sent to Nexus for both platforms."""

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml"
).read_text(encoding="utf-8")
NAMES = re.findall(r"^\s+nexus_name: (.+)$", WORKFLOW, re.MULTILINE)


def test_both_platforms_have_distinct_nexus_names():
    assert len(NAMES) == 2
    assert len(set(NAMES)) == 2
    assert any("Windows" in name for name in NAMES)
    assert any("Linux" in name for name in NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_names_match_nexus_create_file_version_schema(name):
    # https://api.nexusmods.com/openapi.yaml, CreateModFileVersionRequest.name
    assert 1 <= len(name) <= 50
    assert re.fullmatch(r"[a-zA-Z0-9 _'().-]+", name)


def test_upload_uses_the_validated_name_without_appending_version():
    assert "NEXUS_DISPLAY_NAME: ${{ matrix.nexus_name }}" in WORKFLOW
    assert "display_name: ${{ env.NEXUS_DISPLAY_NAME }}" in WORKFLOW
    assert '${#NEXUS_DISPLAY_NAME}" -gt 50' in WORKFLOW


@pytest.mark.skipif(sys.platform != "linux", reason="The upload step runs on Ubuntu")
@pytest.mark.parametrize("filename,ending", [("description.txt", ""), ("description-linux.txt", "\n")])
def test_description_ends_before_the_actions_delimiter(tmp_path, filename, ending):
    step = WORKFLOW.split("id: description", 1)[1].split("run: |", 1)[1].split("\n\n", 1)[0]
    notes = "KOTOR Mod Installer\n\nFixed mod downloads."
    (tmp_path / "nexus").mkdir()
    (tmp_path / "nexus" / filename).write_text(notes + ending, encoding="utf-8")
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", textwrap.dedent(step)], cwd=tmp_path, check=True,
        env={**os.environ, "DESCRIPTION_FILE": filename, "GITHUB_OUTPUT": str(output)},
    )
    header, body = output.read_text(encoding="utf-8").split("\n", 1)
    assert header.startswith("body<<")
    assert body == f"{notes}\n{header.removeprefix('body<<')}\n"
