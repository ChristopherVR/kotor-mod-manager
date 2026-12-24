"""
Apply the build guides' "cleanlist" for big texture packs.

Character Textures & Model Fixes replaces nearly every character, so the guides
ship a script (cleaner.bat) that asks "are you using mod X?" thirty times and
deletes the files mod X already covers. The app knows which mods the player
has, so it reads the same list and answers for them.

Each line is: <mod name>,<file>,<file>,...
"""
import requests

from installer.mod_matching import KnownMod, find

_BASE = "https://raw.githubusercontent.com/KOTOR-Community-Portal/mod-builds/main/scripts/"


def fetch(filename: str) -> str:
    r = requests.get(_BASE + filename, timeout=30)
    r.raise_for_status()
    return r.content.decode("utf-8", errors="replace")


def parse(text: str) -> list[tuple[str, list[str]]]:
    out = []
    for line in text.lstrip("\ufeff").splitlines():
        name, *files = [p.strip() for p in line.split(",")]
        files = [f for f in files if f]
        if name and files:
            out.append((name, files))
    return out


def files_to_skip(entries: list[tuple[str, list[str]]],
                  mods: list[KnownMod]) -> tuple[list[str], list[str]]:
    """(files to leave out, list entries that applied) for the player's mods."""
    skip: list[str] = []
    applied: list[str] = []
    for name, files in entries:
        if name.lower().startswith("mandatory") or find(name, mods):
            skip += files
            applied.append(name)
    return skip, applied
