"""
The player's own mod builds.

A custom build is a recipe: any of the official builds, a guide page, or both,
plus mods the player added, minus mods they took out, with their own install
choices per mod. resolve() turns it into the same ordered list of mods that an
official build has, so everything after this point treats them alike.

    {"key", "label", "game", "url",         a guide page, or ""
     "sources": ["k1_full", ...],           official builds, first one leads
     "added":   [{"id", "name", "url", "after"}], url may be a file on this computer
     "removed": [file_id, ...],
     "rules":   {file_id: {...}}}           see clean_rules
"""

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Callable

from installer import build_overrides
from installer.mod_ids import guide_id, slugify
from scraper.build_scraper import BUILD_GAME, DS_RE, BuildMod, _slug_to_name, host_of

ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar", ".exe")
FILE_SUFFIX = ".kotorbuild.json"
_FORMAT = 1
_MAX_FILE = 2 * 1024 * 1024


class BuildError(ValueError):
    """A recipe that cannot be used. code is for the window, the text for people."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


# What a player may set for a mod, and the install directive it becomes.
_LIST_RULES = {
    "file_only": "file_only",               # copy only these files or folders
    "file_except": "file_except",           # leave these out
    "delete_before": "pre_install_delete",  # clear these from the game first
    "delete_after": "post_install_delete",  # and these once it is in
}


def clean_rules(raw: dict) -> dict:
    """Keep the settings we know, in the shape we expect. Build files come from
    other people, so nothing else in them may reach the installer."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key in _LIST_RULES:
        value = raw.get(key)
        items = [str(v).strip()[:200] for v in value if str(v).strip()] \
            if isinstance(value, list) else []
        if key.startswith("delete"):    # plain file names, never a path
            items = [i for i in items if not re.search(r'[\\/:*?"<>|]|\.\.', i)]
        if items:
            out[key] = list(dict.fromkeys(items))[:500]
    if isinstance(raw.get("option"), str) and raw["option"].strip():
        out["option"] = raw["option"].strip()[:200]
    if raw.get("no_overwrite") is True:
        out["no_overwrite"] = True
    return out


def _directives(rules: dict) -> dict:
    out = {field: rules[key] for key, field in _LIST_RULES.items() if rules.get(key)}
    if rules.get("no_overwrite"):
        out["no_overwrite"] = True
    if rules.get("option"):
        # The player named one option, so the guide's own picks no longer apply.
        out.update(namespace_preferences=[rules["option"]], prefer_compatible=False,
                   player_choice=False,
                   multi_run=False, multi_run_options=[], options_without=())
    return out


def _id_for(url: str, name: str, taken) -> str:
    ds = DS_RE.search(url)
    if ds:
        return ds[1]
    base = (guide_id(name) if re.match(r"https?://", url, re.I)
            else f"local:{slugify(name) or 'mod'}")
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    return out


def new_mod(url: str, name: str = "", after: str = "", taken=()) -> dict:
    """Check a link or a file the player wants to add, and describe it. taken:
    the ids already in the build."""
    url, name = url.strip().strip('"'), " ".join(name.split())[:120]
    if re.match(r"https?://", url, re.I):
        if not name and not DS_RE.search(url):
            tail = re.sub(r"\.\w{2,4}$", "", url.split("?")[0].split("#")[0].rstrip("/").split("/")[-1])
            nexus = re.search(r"nexusmods\.com/.*/mods/(\d+)", url, re.I)
            name = f"Nexus mod {nexus[1]}" if nexus else _slug_to_name(tail)[:120]
        if host_of(url) == "deadlystream" and not DS_RE.search(url):
            raise BuildError("not_a_mod_link", "That DeadlyStream link is not a mod's own page.")
    else:
        path = Path(url)
        if not path.is_absolute() or not path.exists():
            raise BuildError("path_not_found", "That file is not there.")
        if path.is_file() and path.suffix.lower() not in ARCHIVE_SUFFIXES:
            raise BuildError("not_an_archive", "Pick a .zip, .7z or .rar file, or a folder.")
        name = name or (path.stem if path.is_file() else path.name)
    file_id = _id_for(url, name, taken)
    if file_id in taken:
        raise BuildError("already_in_build", "That mod is already in this build.")
    return {"id": file_id, "name": name or _slug_to_name(DS_RE.search(url)[2]),
            "url": url, "after": after}


def _added_mod(build: dict, item: dict) -> BuildMod:
    url, name = item["url"], item["name"]
    ds = DS_RE.search(url)
    slug = ds[2] if ds else slugify(name)
    if ds:
        url = f"https://deadlystream.com/files/file/{ds[1]}-{slug}/"
    return BuildMod(
        install_order=0, file_id=item["id"], slug=slug, name=name, url=url,
        game=build["game"], section="Added by you", category="", note="", option_hint="",
        install_method_hint="", build_key=build["key"],
        source_host=host_of(url) if re.match(r"https?://", url, re.I) else "local")


def _merge(base: list[BuildMod], extra: list[BuildMod]) -> None:
    """Add the mods only `extra` has, each right after the mod it follows there.
    Both builds rely on their order, and shared mods tie the two together."""
    at = {m.file_id: i for i, m in enumerate(base)}
    follow: dict[int, list[BuildMod]] = {}
    here = -1
    for m in extra:
        if m.file_id in at:
            here = max(here, at[m.file_id])
        else:
            follow.setdefault(here, []).append(m)
    out = list(follow.get(-1, []))
    for i, m in enumerate(base):
        out += [m, *follow.get(i, [])]
    base[:] = out


def resolve(build: dict, load: Callable[[str], list[BuildMod]]) -> list[BuildMod]:
    """The build's mods in install order. load(key) reads an official build, or
    the custom build's own guide page when given its key."""
    keys = [*(build.get("sources") or []), *([build["key"]] if build.get("url") else [])]
    mods: list[BuildMod] = []
    for key in keys:
        source = list(load(key))
        if key in build_overrides.LAYERED_BUILDS:
            source.sort(key=build_overrides.layer_position)
        if mods:
            _merge(mods, source)
        else:
            mods = source

    removed = set(build.get("removed") or [])
    mods = [m for m in mods if m.file_id not in removed]
    for item in build.get("added") or []:
        ids = [m.file_id for m in mods]
        if item["id"] in ids:
            continue            # the guide has since gained this mod itself
        spot = ids.index(item["after"]) if item.get("after") in ids else len(ids) - 1
        mods.insert(spot + 1, _added_mod(build, item))

    rules = build.get("rules") or {}
    out = []
    for i, m in enumerate(mods, 1):
        own = clean_rules(rules.get(m.file_id, {}))
        # A copy: the official list this came from is shared and stays as it is.
        out.append(replace(m, install_order=i, rules=_directives(own),
                           option_hint=own.get("option") or m.option_hint))
    return out


# ---------------------------------------------------------------------------
# Sharing a build
# ---------------------------------------------------------------------------

def export_file(build: dict, folder: Path) -> Path:
    """Write a build to a file for someone else. Files on this computer are named,
    without the folder they are in."""
    added = []
    for item in build.get("added") or []:
        url = str(item.get("url") or "")
        entry = {k: item.get(k, "") for k in ("id", "name", "after")}
        if re.match(r"https?://", url, re.I):
            added.append({**entry, "url": url})
        else:
            added.append({**entry, "file": item.get("file") or _file_name(url)})
    data = {"kotor_build": _FORMAT, "label": build.get("label", ""), "game": build.get("game", ""),
            "url": build.get("url", ""), "sources": build.get("sources") or [], "added": added,
            "removed": build.get("removed") or [], "rules": build.get("rules") or {}}
    folder.mkdir(parents=True, exist_ok=True)
    stem = slugify(build.get("label", "")) or "my-build"
    path, n = folder / f"{stem}{FILE_SUFFIX}", 2
    while path.exists():
        path, n = folder / f"{stem}-{n}{FILE_SUFFIX}", n + 1
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _file_name(path: str) -> str:
    return re.split(r"[\\/]", path.rstrip("\\/"))[-1]


def read_file(path: Path) -> dict:
    """Read a build someone shared. Raises BuildError when it is not one."""
    bad = BuildError("not_a_build_file", "That file is not a KOTOR build.")
    try:
        if path.stat().st_size > _MAX_FILE:
            raise bad
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise bad from e
    if not isinstance(data, dict) or "kotor_build" not in data \
            or data.get("game") not in ("KOTOR1", "KOTOR2"):
        raise bad
    if not isinstance(data["kotor_build"], int) or data["kotor_build"] > _FORMAT:
        raise BuildError("newer_build_file", "This build was made with a newer version of the "
                                             "app. Update the app, then import it again.")

    def web(value) -> str:
        text = str(value or "").strip()
        return text if re.match(r"https?://", text, re.I) else ""

    def items(key) -> list:
        return data[key] if isinstance(data.get(key), list) else []

    added: list[dict] = []
    for item in items("added"):
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        name, link = str(item["name"]).strip()[:120], web(item.get("url"))
        taken = {a["id"] for a in added}
        file_id = str(item.get("id") or "")
        if DS_RE.search(link) or file_id in taken \
                or not re.fullmatch(r"(?:guide|local):[a-z0-9-]{1,80}", file_id) \
                or file_id.startswith("local:") == bool(link):
            file_id = _id_for(link, name, taken)
        if file_id in taken:
            continue
        entry = {"id": file_id, "name": name, "after": str(item.get("after") or "")}
        if link:
            added.append({**entry, "url": link})
        elif item.get("file"):
            # A file the sender had. Use the copy beside the build file, if any.
            name = _file_name(str(item["file"]))
            beside = path.parent / name
            found = name not in ("", ".", "..") and beside.exists()
            added.append({**entry, "file": name, "url": str(beside) if found else ""})
    rules = data.get("rules") if isinstance(data.get("rules"), dict) else {}
    return {
        "label": str(data.get("label") or path.name.removesuffix(FILE_SUFFIX))[:120],
        "game": data["game"], "url": web(data.get("url")),
        "sources": [s for s in items("sources") if BUILD_GAME.get(str(s)) == data["game"]],
        "added": added,
        "removed": [str(r) for r in items("removed")],
        "rules": {str(k): c for k, v in rules.items() if (c := clean_rules(v))},
    }
