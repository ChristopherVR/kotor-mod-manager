"""
Persistent KOTOR mod manager: tracks installed mods per game so installs are
reversible (enable/disable/uninstall) and conflicts are computable.

Two install classes:
  - LOOSE  (Override/Modules/Movies copies, dialog.tlk): a finite, known file
    set - fully reversible by moving files in/out of the game tree.
  - BAKED  (TSLPatcher/HoloPatcher): the patcher mutates shared files in place.
    Captured via a before/after snapshot delta; recorded but not cleanly
    toggleable (removal would need a full backup/restore).

State lives under ~/.kotor_mod_installer/:
  library/<GAME>.json     manifest
  disabled/<GAME>/<id>/   files moved out of the game tree while disabled
  backups/<GAME>/<run>/   files a mod replaced that no other mod can supply

When several enabled mods have the same loose file, the one with the highest
load_order (the last one installed) is the one in the game. Taking it out puts
the next one's copy back, or the file that was there before any of them.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

import config as cfg
from installer.pathcase import resolve_ci
from installer.download_paths import download_folder_name
from installer.mod_ids import current_id, slugify

MANIFEST_SCHEMA_VERSION = 1
_MANIFEST_LOCK = threading.RLock()

# Areas a patcher may touch (relative to game root).
SNAPSHOT_DIRS = ["Override", "Modules"]
SNAPSHOT_FILES = ["dialog.tlk"]


class ModManagerError(Exception):
    pass


class ModNotToggleableError(ModManagerError):
    pass


class DeployKind(str, Enum):
    LOOSE = "loose"
    BAKED = "baked"


class ModState(str, Enum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    BAKED = "baked"
    BROKEN = "broken"


class SourceType(str, Enum):
    BUILD = "build"
    DEADLYSTREAM = "deadlystream"
    IMPORT = "import"


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class DeployedFile:
    rel_path: str
    sha256: str
    size: int
    overwrote: bool = False
    # What this file replaced, under backups/<GAME>/, when no mod can supply it.
    backup_rel: Optional[str] = None
    # The unpacked copy it was installed from, to put it back from later.
    source: str = ""


@dataclass
class BakedFile:
    rel_path: str
    post_sha256: str
    pre_sha256: Optional[str] = None
    created: bool = False


@dataclass
class InstalledMod:
    id: str
    name: str
    game: str
    source_type: str
    source_ref: str
    install_method: str
    deploy_kind: str
    state: str
    enabled: bool
    load_order: int
    install_ts: float = field(default_factory=time.time)
    build_key: Optional[str] = None
    option_hint: str = ""
    source_slug: str = ""
    category: str = ""
    # Where the mod was downloaded from, so the Library can link to its real
    # page. Empty on mods installed by older versions.
    source_host: str = ""
    source_url: str = ""
    deployed_files: list[DeployedFile] = field(default_factory=list)
    baked_files: list[BakedFile] = field(default_factory=list)
    # Files of other mods taken out because this mod has the same texture in
    # another format: {path: backup}. They come back when this mod goes.
    set_aside: dict[str, str] = field(default_factory=dict)
    # The patcher options that were run, by name. None: not known (installed by
    # an older version of the app). Other mods' patches can depend on them.
    options: Optional[list[str]] = None
    # The patches that were run: {"id", "files", "order"}. See applied_patches.
    patches: list[dict] = field(default_factory=list)
    # What the patches put inside files the whole game shares, see
    # patch_presence.brought. None: not known (an older version of the app).
    inside: Optional[list[str]] = None
    # Incompatibilities the mod declares about ITSELF (parsed from its readme).
    incompatibilities: list[str] = field(default_factory=list)
    notes: str = ""

    @property
    def toggleable(self) -> bool:
        return self.deploy_kind == DeployKind.LOOSE.value


@dataclass
class GameManifest:
    schema_version: int = MANIFEST_SCHEMA_VERSION
    game: str = "KOTOR1"
    mods: list[InstalledMod] = field(default_factory=list)
    next_load_order: int = 0
    # Conflict ids the player has reviewed and chosen to hide. A finished build
    # legitimately reports hundreds of intentional file overlaps, so without
    # this the list stays permanently noisy and real problems get lost in it.
    dismissed_conflicts: list[str] = field(default_factory=list)

    def find(self, mod_id: str) -> Optional[InstalledMod]:
        return next((m for m in self.mods if m.id == mod_id), None)


# ---------------------------------------------------------------------------
# Storage roots
# ---------------------------------------------------------------------------

def _library_dir() -> Path:
    d = cfg.CONFIG_DIR / "library"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _manifest_path(game: str) -> Path:
    return _library_dir() / f"{game}.json"


def _disabled_root(game: str, mod_id: str) -> Path:
    return cfg.CONFIG_DIR / "disabled" / game / mod_id


def _backup_root(game: str, mod_id: str) -> Path:
    return cfg.CONFIG_DIR / "backups" / game / mod_id


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------

def _mod_from_dict(d: dict) -> InstalledMod:
    d = dict(d)
    d["deployed_files"] = [DeployedFile(**f) for f in d.get("deployed_files", [])]
    d["baked_files"] = [BakedFile(**f) for f in d.get("baked_files", [])]
    # tolerate unknown/missing keys
    known = InstalledMod.__dataclass_fields__.keys()
    d = {k: v for k, v in d.items() if k in known}
    mod = InstalledMod(**d)
    mod.source_ref = current_id(str(mod.source_ref or ""), mod.name)
    return mod


def load_manifest(game: str) -> GameManifest:
    path = _manifest_path(game)
    if not path.exists():
        return GameManifest(game=game)
    import json
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return GameManifest(game=game)
    mods = [_mod_from_dict(m) for m in raw.get("mods", [])]
    return GameManifest(
        schema_version=raw.get("schema_version", MANIFEST_SCHEMA_VERSION),
        game=raw.get("game", game),
        mods=mods,
        next_load_order=raw.get("next_load_order", len(mods)),
        dismissed_conflicts=raw.get("dismissed_conflicts", []) or [],
    )


def save_manifest(m: GameManifest) -> None:
    import json
    path = _manifest_path(m.game)
    tmp = path.with_suffix(".json.tmp")
    data = {
        "schema_version": m.schema_version,
        "game": m.game,
        "next_load_order": m.next_load_order,
        "dismissed_conflicts": list(m.dismissed_conflicts or []),
        "mods": [{**vars(mod),
                  "deployed_files": [vars(f) for f in mod.deployed_files],
                  "baked_files": [vars(f) for f in mod.baked_files]} for mod in m.mods],
    }
    # Written after every mod, and thousands of files long by the end of a build:
    # indenting it made each save several times slower.
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_joiner(root: Path):
    """_safe_join for many paths: each folder is looked up on disk only once."""
    root_r = root.resolve()
    folders: "dict[Path, Path]" = {}

    def join(rel: str) -> Path:
        p = root / rel
        if p.name in ("", ".."):
            p = p.resolve()
        else:
            if p.parent not in folders:
                folders[p.parent] = p.parent.resolve()
            p = folders[p.parent] / p.name
            if p.is_symlink():
                p = p.resolve()
        if p != root_r and root_r not in p.parents:
            raise ModManagerError(f"unsafe path escapes game root: {rel}")
        return p
    return join


def _safe_join(root: Path, rel: str) -> Path:
    return _safe_joiner(root)(rel)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_all(paths: "list[Path]") -> "list[str]":
    """
    The checksums of many files. Virus scanners look at each new file the first
    time it is opened, and that wait, not the reading, is nearly all of the time
    this takes, so a few files are done at once.
    """
    if len(paths) < 2:
        return [_sha256(p) for p in paths]
    with ThreadPoolExecutor(max_workers=min(4, len(paths))) as pool:
        return list(pool.map(_sha256, paths))


def _rel_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


import re

# Phrases a mod readme uses to declare it conflicts with another mod.
_INCOMPAT_PATTERNS = [
    r"incompatible with[:\s]+([^\n.;()]+)",
    r"not compatible with[:\s]+([^\n.;()]+)",
    r"do(?:es)?\s*n[o']t\s+work\s+with[:\s]+([^\n.;()]+)",
    r"conflicts?\s+with[:\s]+([^\n.;()]+)",
    r"do not (?:use|install)\s+(?:this\s+)?with[:\s]+([^\n.;()]+)",
]


def parse_incompatibilities(readme_text: str) -> list[str]:
    """
    Extract declared-incompatibility keywords from a mod's own readme so the
    manager can flag conflicts the mod itself warns about. Heuristic: capture
    the phrase after common 'incompatible with X' wordings.
    """
    if not readme_text:
        return []
    found: list[str] = []
    low = readme_text
    for pat in _INCOMPAT_PATTERNS:
        for m in re.finditer(pat, low, re.IGNORECASE):
            name = m.group(1).strip(" \t-–-\"'")
            # Trim trailing connective words and over-long captures.
            name = re.split(r"\b(?:and|or|but|because|since|as|if|when)\b", name, 1)[0].strip()
            name = name[:80].strip()
            if not _looks_like_a_mod_name(name):
                continue
            if len(name) >= 4 and name.lower() not in (x.lower() for x in found):
                found.append(name)
    return found[:20]


# Openings that mean the readme is describing a CATEGORY of mods rather than
# naming one, e.g. "incompatible with any mods that alter the laser visual
# effects for blasters". Matching those against the library is meaningless:
# the phrase shares words with half the mod list, so it fuzzy-matches an
# unrelated mod and reports a conflict that does not exist.
_GENERIC_INCOMPAT_STARTS = (
    "any ", "all ", "other ", "another ", "most ", "some ", "many ",
    "anything ", "everything ", "mods that", "mod that", "any mods",
    "similar ", "the same ", "each other", "one another",
)
# A capture consisting only of these carries no identifying information.
_GENERIC_INCOMPAT_WORDS = {
    "mod", "mods", "other", "others", "any", "all", "them", "these", "those",
    "this", "that", "it", "one", "ones", "version", "versions", "file", "files",
}


def _looks_like_a_mod_name(text: str) -> bool:
    """
    Whether a captured incompatibility phrase actually names a mod.

    Readmes mix specific names ("incompatible with TSLRCM") with category
    descriptions ("incompatible with any mods that alter the laser visual
    effects"). Only the former can be matched against the installed library;
    the latter matches on shared words and invents conflicts.
    """
    t = _normalize(text)
    if not t:
        return False
    if any(t.startswith(p.strip()) for p in _GENERIC_INCOMPAT_STARTS):
        return False
    words = [w for w in t.split() if w not in _GENERIC_INCOMPAT_WORDS]
    if not words:
        return False
    # A real title is short. Anything rambling is prose describing a category.
    return len(t.split()) <= 8


def snapshot_targets(game_root: Path) -> dict[str, str]:
    """
    Cheap signature snapshot of patch-target areas: rel_posix -> "size:mtime_ns".
    Used to compute the touched-file delta around a patcher run without hashing
    everything up front.
    """
    sig: dict[str, str] = {}

    def scan(folder: str, rel: str) -> None:
        # os.scandir hands over each file's size and date with the listing, so
        # nothing has to be opened. This runs twice for every patcher mod.
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            return
        for e in entries:
            try:
                if e.is_dir():
                    scan(e.path, f"{rel}/{e.name}")
                elif e.is_file():
                    st = e.stat()
                    sig[f"{rel}/{e.name}"] = f"{st.st_size}:{st.st_mtime_ns}"
            except OSError:
                continue

    for d in SNAPSHOT_DIRS:
        base = resolve_ci(game_root, d)
        scan(str(base), _rel_posix(base, game_root))
    for f in SNAPSHOT_FILES:
        p = resolve_ci(game_root, f)
        if p.is_file():
            st = p.stat()
            sig[_rel_posix(p, game_root)] = f"{st.st_size}:{st.st_mtime_ns}"
    return sig


def _name_key(name: str) -> str:
    """Same name test the Library uses to flag a duplicate."""
    return (name or "").strip().lower()


def _same_origin(a: "InstalledMod", b: "InstalledMod") -> bool:
    """Same name and recorded from the very same download."""
    return (_name_key(a.name) == _name_key(b.name)
            and a.source_type == b.source_type
            and str(a.source_ref) == str(b.source_ref))


def _same_content(a: "InstalledMod", b: "InstalledMod") -> bool:
    """Whether two records installed exactly the same mod, file for file.

    The same mod fetched from two places writes the same files. Two unrelated
    mods that share a name, or two versions of one mod, do not. Both records
    must list exactly the same files, and the loose ones must have identical
    checksums. Patcher-written files are compared by name only, because a
    patcher edits shared game files and their checksums depend on what else
    was installed."""
    pa = {f.rel_path.lower() for f in a.deployed_files} | {f.rel_path.lower() for f in a.baked_files}
    pb = {f.rel_path.lower() for f in b.deployed_files} | {f.rel_path.lower() for f in b.baked_files}
    if not pa or pa != pb:
        return False
    sa = {f.rel_path.lower(): f.sha256 for f in a.deployed_files}
    sb = {f.rel_path.lower(): f.sha256 for f in b.deployed_files}
    return all(sa[k] == sb[k] for k in sa.keys() & sb.keys())


def _same_mod(a: "InstalledMod", b: "InstalledMod") -> bool:
    if _name_key(a.name) != _name_key(b.name) or not _name_key(a.name):
        return False
    return _same_origin(a, b) or _same_content(a, b)


def _fold_into(keeper: InstalledMod, other: InstalledMod) -> None:
    """Move everything `other` deployed onto `keeper` (same name, kind, state).
    The newer record wins for a file both list, since it wrote last."""
    keeper.load_order = max(keeper.load_order, other.load_order)
    # A patch can spell the same texture differently from the base download.
    # Merge old duplicates too, so only the last copy is tracked on uninstall.
    files = {}
    for f in [*keeper.deployed_files, *other.deployed_files]:
        key = f.rel_path.lower()
        old = files.get(key)
        if old is not None:
            # Keep the memory of a displaced original from the first install.
            f.overwrote = f.overwrote or old.overwrote
            f.backup_rel = f.backup_rel or old.backup_rel
        files[key] = f
    keeper.deployed_files = list(files.values())
    if other.deploy_kind != keeper.deploy_kind:
        # A patcher part and a loose-file part of the same mod. The patcher
        # part cannot be undone cleanly, so the whole entry behaves like one.
        keeper.deploy_kind = DeployKind.BAKED.value
        keeper.state = ModState.BAKED.value
        keeper.enabled = True
    had_patches = bool(keeper.baked_files)
    baked = {f.rel_path: f for f in keeper.baked_files}
    for f in other.baked_files:
        old = baked.get(f.rel_path)
        if old is not None:
            f.pre_sha256 = f.pre_sha256 or old.pre_sha256
            f.created = f.created or old.created
        baked[f.rel_path] = f
    keeper.baked_files = list(baked.values())
    keeper.set_aside = {**other.set_aside, **keeper.set_aside}
    if other.options is not None:
        keeper.options = list(dict.fromkeys([*(keeper.options or []), *other.options]))
    if other.inside is not None and (keeper.inside is not None or not had_patches):
        keeper.inside = list(dict.fromkeys([*(keeper.inside or []), *other.inside]))
    new = {p["id"] for p in other.patches}
    keeper.patches = [p for p in keeper.patches if p["id"] not in new] + other.patches
    for inc in other.incompatibilities:
        if inc not in keeper.incompatibilities:
            keeper.incompatibilities.append(inc)
    keeper.source_host = keeper.source_host or other.source_host
    keeper.source_url = keeper.source_url or other.source_url
    keeper.category = keeper.category or other.category


def _fold_disabled_store(game: str, keeper_id: str, other_id: str) -> None:
    """A disabled loose mod keeps its files in a side folder; carry them over."""
    src_root = _disabled_root(game, other_id)
    if not src_root.exists():
        return
    dst_root = _disabled_root(game, keeper_id)
    for f in [p for p in src_root.rglob("*") if p.is_file()]:
        dst = dst_root / f.relative_to(src_root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), str(dst))
    shutil.rmtree(src_root, ignore_errors=True)


def _clusters(mods: list) -> list[list]:
    """Group records that are the same mod (transitively), per on/off state."""
    clusters: list[list[InstalledMod]] = []
    for m in sorted(mods, key=lambda x: x.load_order):
        home = [c for c in clusters
                if c[0].enabled == m.enabled and any(_same_mod(x, m) for x in c)]
        if not home:
            clusters.append([m])
            continue
        home[0].append(m)
        for extra in home[1:]:      # m bridged several clusters: join them
            home[0].extend(extra)
            clusters.remove(extra)
    return clusters


def mergeable_count(mods: list) -> int:
    """How many entries dedupe() would merge away right now."""
    return sum(len(c) - 1 for c in _clusters(mods))


def unmergeable_duplicates(mods: list) -> set[str]:
    """Ids of mods that share a name with another entry but cannot be merged
    with it, so the player needs to look at them (they may be two different
    mods, or two versions of one)."""
    by_name: dict[str, int] = {}
    members: dict[str, list[str]] = {}
    for c in _clusters(mods):
        k = _name_key(c[0].name)
        by_name[k] = by_name.get(k, 0) + 1
        members.setdefault(k, []).extend(m.id for m in c)
    return {i for k, n in by_name.items() if n > 1 and k for i in members[k]}


def dedupe(game: str) -> dict:
    """
    Fold mods that share a name into one entry, without touching game files.

    Duplicates arise as several records for one mod (see record_install), so
    uninstalling the extras would delete files the surviving entry still needs.
    Instead the extras' file lists are merged into the earliest entry and the
    extra entries are dropped. Mods are only merged when they were installed
    the same on/off state and came from the same download or wrote the same files (see
    _same_content), so unrelated mods that share a name are left alone. A mod with both a patcher part and a loose-file part
    becomes one patcher-style entry.
    """
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        clusters = _clusters(manifest.mods)
        drop: set[str] = set()
        names: list[str] = []
        for mods in clusters:
            if len(mods) < 2:
                continue
            mods.sort(key=lambda x: x.load_order)
            keeper = mods[0]
            for other in mods[1:]:
                disabled_loose = (keeper.deploy_kind == DeployKind.LOOSE.value
                                  and not keeper.enabled)
                _fold_into(keeper, other)
                if disabled_loose:
                    _fold_disabled_store(game, keeper.id, other.id)
                drop.add(other.id)
            names.append(keeper.name)
        if drop:
            manifest.mods = [m for m in manifest.mods if m.id not in drop]
            save_manifest(manifest)
        left = [m for m in manifest.mods if m.id in unmergeable_duplicates(manifest.mods)]
        return {"removed": len(drop), "mods": names, "remaining": len(left)}


# ---------------------------------------------------------------------------
# Files that mods replace
# ---------------------------------------------------------------------------

Log = Optional[Callable[[str], None]]


def _plain(path: "Path | str | None") -> str:
    """A path as text, without the prefix used for very long Windows paths."""
    text = str(path or "")
    return text[4:] if text.startswith("\\\\?\\") else text


def _long(path: "Path | str") -> Path:
    from installer.extractor import _unc
    return _unc(Path(path))


def _owners(manifest: GameManifest) -> "dict[str, list[tuple[InstalledMod, DeployedFile]]]":
    """Enabled mods' loose files by path. The last owner is the one in the game."""
    out: dict[str, list] = {}
    for m in sorted(manifest.mods, key=lambda x: (x.load_order, x.install_ts)):
        if m.enabled:
            for f in m.deployed_files:
                out.setdefault(f.rel_path.lower(), []).append((m, f))
    return out


def _stored_copy(game: str, mod: InstalledMod, df: DeployedFile) -> "Path | None":
    """A copy of a mod's file outside the game folder, if there still is one."""
    for p in (_disabled_root(game, mod.id) / df.rel_path, df.source):
        if p:
            try:
                if _long(p).is_file() and _long(p).stat().st_size == df.size:
                    return _long(p)
            except OSError:
                continue
    return None


def _is_copy(dest: Path, df: DeployedFile, stored: "Path | None") -> bool:
    """Whether the file in the game is still the one this mod installed."""
    try:
        st = dest.stat()
        if st.st_size != df.size:
            return False
        # Copies keep the date of what they were copied from, which saves
        # reading through gigabytes of textures.
        if stored and st.st_mtime_ns == stored.stat().st_mtime_ns:
            return True
        return _sha256(dest) == df.sha256
    except OSError:
        return False


def keep_displaced(game: str, game_root: Path, rels, name: str = "",
                   source_ref: str = "") -> dict[str, str]:
    """
    Before a mod's loose files go in, set aside the files they would replace.

    Another mod's file needs no copy while that mod's own unpacked files are
    there to put it back from, which is what keeps this small for texture packs.
    Returns {path: backup}, for record_install.
    """
    owners = _owners(load_manifest(game))
    saved: dict[str, str] = {}
    run = uuid.uuid4().hex
    join = _safe_joiner(game_root)
    for rel in dict.fromkeys(rels):
        dest = join(rel)
        if not dest.is_file():
            continue
        have = owners.get(rel.lower(), [])
        # Installing a mod again replaces its own files.
        if any(_name_key(m.name) == _name_key(name) and str(m.source_ref) == str(source_ref)
               for m, _ in have):
            continue
        if have:
            mod, df = have[-1]
            stored = _stored_copy(game, mod, df)
            if stored and _is_copy(dest, df, stored):
                continue
        backup = _backup_root(game, run) / rel
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_long(dest), _long(backup))
        saved[rel] = f"{run}/{rel}"
    return saved


def undo_displaced(game: str, game_root: Path, saved: dict[str, str]) -> None:
    """Put the files back after an install that failed part way."""
    for rel, backup in saved.items():
        _move_back(game, game_root, rel, backup)


def _move_back(game: str, game_root: Path, rel: str, backup_rel: str) -> bool:
    src = cfg.CONFIG_DIR / "backups" / game / backup_rel
    dest = _safe_join(game_root, rel)
    try:
        if not _long(src).is_file():
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_long(src), _long(dest))
        _drop_backup(game, backup_rel)
        return True
    except OSError:
        return False


def set_aside(game: str, game_root: Path, rels) -> dict[str, str]:
    """Take files out of the game, keeping a copy. Returns {path: backup}, for
    record_install. A file that cannot be moved stays, and is not in the result."""
    run = uuid.uuid4().hex
    saved: dict[str, str] = {}
    for rel in rels:
        src = _safe_join(game_root, rel)
        backup = _backup_root(game, run) / rel
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_long(src), _long(backup))
            src.unlink()
        except OSError:
            _drop_backup(game, f"{run}/{rel}")
            continue
        saved[rel] = f"{run}/{rel}"
    return saved


def _bring_back(game: str, game_root: Path, mod: InstalledMod,
                unless: "frozenset[str]" = frozenset()) -> None:
    """Put back what a mod had set aside, except textures it still supplies (given
    as lower case paths without the extension). A newer copy is left alone."""
    for rel, backup in list(mod.set_aside.items()):
        if rel.lower().rsplit(".", 1)[0] in unless:
            continue
        if _safe_join(game_root, rel).exists():
            _drop_backup(game, backup)
        elif not _move_back(game, game_root, rel, backup):
            continue
        del mod.set_aside[rel]


def _drop_backup(game: str, backup_rel: "str | None") -> None:
    if not backup_rel:
        return
    root = cfg.CONFIG_DIR / "backups" / game
    p = root / backup_rel
    try:
        _long(p).unlink(missing_ok=True)
        for d in p.parents:
            if d == root:
                break
            d.rmdir()
    except OSError:
        pass    # still holds other files


def _give_back(game: str, game_root: Path, manifest: GameManifest, leaving: InstalledMod,
               rels: "list[str]", on_log: Log = None, skip: "frozenset[str]" = frozenset()) -> None:
    """
    Fill the gaps a mod left behind: what it replaced, else the next mod's copy,
    else what was there before any mod. skip: mods about to be removed as well.
    """
    owners = _owners(manifest)
    lost: dict[str, int] = {}
    for rel in rels:
        key = rel.lower()
        mine = next((f for f in leaving.deployed_files if f.rel_path.lower() == key), None)
        if mine and mine.backup_rel:
            backup, mine.backup_rel = mine.backup_rel, None
            if _move_back(game, game_root, rel, backup):
                continue
        others = [(m, f) for m, f in owners.get(key, []) if m is not leaving]
        if any(m.id in skip for m, _ in others):
            others = [(m, f) for m, f in others if m.id not in skip]
        placed = False
        for m, f in reversed(others):
            stored = _stored_copy(game, m, f)
            try:
                if stored and _sha256(stored) == f.sha256:
                    dest = _safe_join(game_root, rel)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(stored, _long(dest))
                    placed = True
                    break
            except OSError:
                pass
            lost[m.name] = lost.get(m.name, 0) + 1
        if placed:
            continue
        for m in sorted(manifest.mods, key=lambda x: x.load_order):
            f = next((f for f in m.deployed_files
                      if f.rel_path.lower() == key and f.backup_rel), None)
            if m is not leaving and f and m.id not in skip:
                backup, f.backup_rel = f.backup_rel, None
                if _move_back(game, game_root, rel, backup):
                    break
    if on_log:
        for name, n in lost.items():
            on_log(f"{n} file(s) of \"{name}\" could not be put back because its download "
                   f"was cleared. Install that mod again to get them back.")


def _pass_on_backups(game: str, manifest: GameManifest, leaving: InstalledMod) -> None:
    """A removed mod may hold the only copy of an original that a later mod's
    file still covers. Hand it to that mod."""
    for f in leaving.deployed_files:
        if not f.backup_rel:
            continue
        heirs = [g for m in sorted(manifest.mods, key=lambda x: (not x.enabled, x.load_order))
                 if m is not leaving for g in m.deployed_files
                 if g.rel_path.lower() == f.rel_path.lower() and not g.backup_rel]
        if heirs:
            heirs[0].backup_rel = f.backup_rel
        else:
            _drop_backup(game, f.backup_rel)
        f.backup_rel = None


# ---------------------------------------------------------------------------
# Recording installs
# ---------------------------------------------------------------------------

def record_install(
    game: str,
    game_root: Path,
    *,
    name: str,
    install_method: str,
    source_type: str,
    source_ref: str,
    deploy_kind: str,
    plan_file_mappings: Optional[list[tuple[str, Path]]] = None,
    pre_existing: Optional[set[str]] = None,
    snapshot_before: Optional[dict[str, str]] = None,
    snapshot_after: Optional[dict[str, str]] = None,
    build_key: Optional[str] = None,
    option_hint: str = "",
    readme_text: str = "",
    game_type: str = "",
    source_slug: str = "",
    category: str = "",
    source_host: str = "",
    source_url: str = "",
    displaced: Optional[dict[str, str]] = None,
    set_aside: Optional[dict[str, str]] = None,
    options: Optional[list[str]] = None,
    patches: Optional[list[dict]] = None,
    inside: Optional[list[str]] = None,
) -> InstalledMod:
    """
    Record a completed install into the per-game manifest.

    Loose installs: pass plan_file_mappings [(dest_relative, source_path)] and
    optionally pre_existing (set of dest_relative that already existed) and
    displaced (what keep_displaced set aside).
    Baked installs: pass snapshot_before/after signature dicts, the names of the
    options that were run, and the patches as {"id", "files"}.
    """
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        mod_id = uuid.uuid4().hex
        load_order = manifest.next_load_order

        deployed: list[DeployedFile] = []
        baked: list[BakedFile] = []
        pre_existing = pre_existing or set()

        if deploy_kind == DeployKind.LOOSE.value and plan_file_mappings:
            # A path listed twice was written twice; the last copy is the one there.
            last = {rel.lower(): (rel, src) for rel, src in plan_file_mappings}
            join = _safe_joiner(game_root)
            there = [(rel, src, join(rel)) for rel, src in last.values()]
            there = [t for t in there if t[2].is_file()]
            sums = _sha256_all([dest for _, _, dest in there])
            for (dest_rel, src, dest), digest in zip(there, sums):
                overwrote = dest_rel in pre_existing
                deployed.append(DeployedFile(
                    rel_path=dest_rel,
                    sha256=digest,
                    size=dest.stat().st_size,
                    overwrote=overwrote,
                    backup_rel=(displaced or {}).get(dest_rel),
                    source=_plain(src),
                ))

        elif deploy_kind == DeployKind.BAKED.value:
            before = snapshot_before or {}
            after = snapshot_after or {}
            changed = [(rel, resolve_ci(game_root, rel)) for rel, sig in after.items()
                       if before.get(rel) != sig]
            changed = [(rel, p) for rel, p in changed if p.is_file()]
            for (rel, _), digest in zip(changed, _sha256_all([p for _, p in changed])):
                baked.append(BakedFile(
                    rel_path=rel,
                    post_sha256=digest,
                    pre_sha256=None,
                    created=rel not in before,
                ))

        if deploy_kind == DeployKind.BAKED.value:
            state = ModState.BAKED.value
            enabled = True
        else:
            state = ModState.ENABLED.value
            enabled = True

        mod = InstalledMod(
            id=mod_id, name=name, game=(game_type or game),
            source_type=source_type, source_ref=source_ref,
            install_method=install_method, deploy_kind=deploy_kind,
            state=state, enabled=enabled, load_order=load_order,
            build_key=build_key, option_hint=option_hint, source_slug=source_slug,
            category=category, source_host=source_host, source_url=source_url,
            deployed_files=deployed, baked_files=baked,
            set_aside=dict(set_aside or {}),
            incompatibilities=parse_incompatibilities(readme_text),
            options=options,
            inside=inside,
            patches=[{**p, "order": load_order} for p in patches or []],
        )
        # One mod can be recorded several times: once per component of a
        # multi-part install, and again every time a build is re-run. Fold
        # those into the entry already there instead of listing the mod twice.
        existing = next(
            (m for m in manifest.mods
             if _same_mod(m, mod) and m.enabled), None)
        if existing is not None:
            # It wrote last, so its files are the ones in the game now.
            manifest.next_load_order += 1
            _fold_into(existing, mod)
            save_manifest(manifest)
            return existing
        manifest.next_load_order += 1
        manifest.mods.append(mod)
        save_manifest(manifest)
        return mod


def applied_patches(game: str, game_root: Path, only: "Optional[set[str]]" = None) -> set[str]:
    """
    The patches (by id) that are certainly in the game as it is now.

    Being in the library is not enough: the player may have put a clean copy of
    the game back. A patch counts only when every file it added to is still the
    one the app left there, and no mod has replaced that file as a whole since.
    `only` limits the check to these ids, as it has to read the files.
    """
    mods = [m for m in load_manifest(game).mods if m.enabled]
    known = [p for m in mods for p in m.patches if p.get("files")
             and (only is None or p.get("id") in only)]
    if not known:
        return set()
    written: dict[str, list] = {}       # path -> [(install order, checksum)]
    replaced: dict[str, int] = {}       # path -> when a whole copy last went in
    for m in mods:
        for b in m.baked_files:
            written.setdefault(b.rel_path.lower(), []).append((m.load_order, b.post_sha256))
        for f in m.deployed_files:
            rel = f.rel_path.lower()
            replaced[rel] = max(replaced.get(rel, -1), m.load_order)
    sums: dict[str, str] = {}

    def intact(rel: str, order: int) -> bool:
        low = rel.lower()
        if replaced.get(low, -1) > order:
            return False
        if low not in sums:
            path = resolve_ci(game_root, rel)
            sums[low] = _sha256(path) if path.is_file() else ""
        return bool(sums[low]) and any(
            at >= order and sha == sums[low] for at, sha in written.get(low, []))

    return {p["id"] for p in known
            if all(intact(rel, p.get("order", 0)) for rel in p["files"])}


def forget_patches(game: str, keep: set[str]) -> None:
    """
    Drop every record of a patch except these.

    Called with what applied_patches found, before an install changes anything. A
    patch that is not in the game now must not seem to be there later, once other
    patches have been written to the same files.
    """
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        stale = False
        for m in manifest.mods:
            kept = [p for p in m.patches if p.get("id") in keep]
            stale = stale or len(kept) < len(m.patches)
            m.patches = kept
        if stale:
            save_manifest(manifest)


def loose_files_of(game: str, name: str, source_ref: str) -> dict[str, str]:
    """{path: checksum} of the loose files recorded for a mod, {} when none."""
    return {f.rel_path: f.sha256 for m in load_manifest(game).mods
            if m.enabled and _name_key(m.name) == _name_key(name)
            and str(m.source_ref) == str(source_ref)
            for f in m.deployed_files}


def remove_leftovers(game: str, game_root: Path, name: str, source_ref: str,
                     before: dict[str, str], now: set[str]) -> list[str]:
    """
    After a mod is installed again, delete the Override files its earlier
    install put there and this one no longer does (another version of the mod, or
    files that should never have been copied). Left behind, an old .tga would
    keep winning over the new .tpc.

    Only untouched copies are deleted. Where another mod has the same file, that
    mod's copy is put back instead.
    `before` is what loose_files_of returned before the install, `now` the paths
    just installed.
    """
    current = {p.lower() for p in now}
    stale = {p: sha for p, sha in before.items()
             if p.lower() not in current and p.lower().startswith("override/")}
    if not stale:
        return []
    removed: list[str] = []
    gone: list[str] = []
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        own = [m for m in manifest.mods if _name_key(m.name) == _name_key(name)
               and str(m.source_ref) == str(source_ref)]
        patched = {f.rel_path.lower() for m in manifest.mods for f in m.baked_files}
        shared: dict[str, set[str]] = {}
        for m in manifest.mods:
            for f in m.deployed_files if m not in own else ():
                shared.setdefault(f.rel_path.lower(), set()).add(f.sha256)
        returned: list[str] = []
        for rel, sha in stale.items():
            if rel.lower() in patched:
                continue
            target = _safe_join(game_root, rel)
            if rel.lower() in shared:
                try:
                    if (sha not in shared[rel.lower()] and target.is_file()
                            and _sha256(target) == sha):
                        returned.append(rel)
                except OSError:
                    pass
                continue
            try:
                if target.is_file() and _sha256(target) == sha:
                    target.unlink()
                    removed.append(target.name)
                    gone.append(rel)
            except OSError:
                continue
        supplied = frozenset(p.rsplit(".", 1)[0] for p in current)
        for m in own:
            _give_back(game, game_root, manifest, m, [
                f.rel_path for f in m.deployed_files if f.rel_path in (*gone, *returned)])
            _bring_back(game, game_root, m, unless=supplied)
            m.deployed_files = [f for f in m.deployed_files if f.rel_path not in stale]
        save_manifest(manifest)
    return removed


# ---------------------------------------------------------------------------
# Enable / disable / uninstall
# ---------------------------------------------------------------------------

def disable(game: str, game_root: Path, mod_id: str, on_log: Log = None) -> InstalledMod:
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        mod = manifest.find(mod_id)
        if not mod:
            raise ModManagerError(f"Mod {mod_id} not found")
        if not mod.toggleable:
            raise ModNotToggleableError(
                f"'{mod.name}' was installed by a patcher and cannot be toggled; "
                "uninstall/reinstall the game's affected files instead."
            )
        if mod.state == ModState.DISABLED.value:
            return mod

        store = _disabled_root(game, mod_id)
        gone: list[str] = []
        for df in mod.deployed_files:
            src = _safe_join(game_root, df.rel_path)
            if not src.exists():
                continue  # already gone (a later mod may own it)
            # Only move files we still own (hash matches).
            try:
                if _sha256(src) != df.sha256:
                    continue  # overwritten by a later mod; leave it
            except OSError:
                continue
            dst = store / df.rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            gone.append(df.rel_path)

        mod.state = ModState.DISABLED.value
        mod.enabled = False
        _give_back(game, game_root, manifest, mod, gone, on_log)
        _bring_back(game, game_root, mod)
        save_manifest(manifest)
        return mod


def enable(game: str, game_root: Path, mod_id: str, on_log: Log = None) -> InstalledMod:
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        mod = manifest.find(mod_id)
        if not mod:
            raise ModManagerError(f"Mod {mod_id} not found")
        if not mod.toggleable:
            raise ModNotToggleableError(f"'{mod.name}' cannot be toggled (baked install).")
        if mod.state == ModState.ENABLED.value:
            return mod

        store = _disabled_root(game, mod_id)
        owners = _owners(manifest)
        lost = 0
        for df in mod.deployed_files:
            others = owners.get(df.rel_path.lower(), [])
            if others and others[-1][0].load_order > mod.load_order:
                continue    # a later mod's copy is in the game, and stays there
            src = store / df.rel_path
            dst = _safe_join(game_root, df.rel_path)
            if not src.is_file():
                # It was not in the game when the mod was switched off: a later
                # mod had replaced it. Put it in only where that is safe, never
                # over a file a patcher has changed since.
                copy = _stored_copy(game, mod, df)
                if copy is None:
                    lost += not dst.exists()
                    continue
                if dst.exists() and not (others and _is_copy(
                        dst, others[-1][1], _stored_copy(game, *others[-1]))):
                    continue
                src = copy
            saved = keep_displaced(game, game_root, [df.rel_path])
            _drop_backup(game, df.backup_rel if saved else None)
            df.backup_rel = saved.get(df.rel_path, df.backup_rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(_long(src), _long(dst))
            if src == store / df.rel_path:
                src.unlink()
        _remove_empty_dirs(store)
        if lost and on_log:
            on_log(f"{lost} file(s) of \"{mod.name}\" could not be put back because its "
                   f"download was cleared. Install the mod again to get them back.")

        mod.state = ModState.ENABLED.value
        mod.enabled = True
        save_manifest(manifest)
        return mod


def _remove_empty_dirs(root: Path) -> None:
    if not root.exists():
        return
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass


def uninstall(game: str, game_root: Path, mod_id: str, *, force: bool = False,
              on_log: Log = None, also_removing: "frozenset[str]" = frozenset()) -> None:
    """also_removing: other mods going in the same batch, whose files there is no
    point in putting back first."""
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        mod = manifest.find(mod_id)
        if not mod:
            raise ModManagerError(f"Mod {mod_id} not found")

        if mod.deploy_kind == DeployKind.BAKED.value and not force:
            raise ModManagerError(
                f"'{mod.name}' was installed by a patcher (TSLPatcher/HoloPatcher) "
                "and modified shared game files in place; it can't be cleanly "
                "removed. Pass force=true to drop the record (patched files "
                "remain - a clean reinstall/verify of the game is recommended)."
            )

        # Loose files can sit on a patcher-style entry too (a mod with both
        # parts), so clean them up whatever the entry's kind is.
        if mod.state != ModState.DISABLED.value:
            gone: list[str] = []
            for df in mod.deployed_files:
                p = _safe_join(game_root, df.rel_path)
                try:
                    if p.exists():
                        if _sha256(p) != df.sha256:
                            continue
                        p.unlink()
                    gone.append(df.rel_path)
                except OSError:
                    pass
            mod.enabled = False
            _give_back(game, game_root, manifest, mod, gone, on_log, also_removing)
            _bring_back(game, game_root, mod)
        shutil.rmtree(_disabled_root(game, mod_id), ignore_errors=True)

        _pass_on_backups(game, manifest, mod)
        manifest.mods = [m for m in manifest.mods if m.id != mod_id]
        save_manifest(manifest)


def reorder(game: str, ordered_ids: list[str],
            game_root: "Path | None" = None) -> GameManifest:
    """Change which mod wins. With game_root, files whose winner changed are
    swapped in the game too."""
    with _MANIFEST_LOCK:
        manifest = load_manifest(game)
        before = {k: v[-1] for k, v in _owners(manifest).items() if len(v) > 1}
        index = {mid: i for i, mid in enumerate(ordered_ids)}
        for m in manifest.mods:
            if m.id in index:
                m.load_order = index[m.id]
        manifest.mods.sort(key=lambda m: m.load_order)
        manifest.next_load_order = max(
            [manifest.next_load_order, *(m.load_order + 1 for m in manifest.mods)])
        after = _owners(manifest) if game_root else {}
        for key, (old, old_file) in before.items():
            new, new_file = after.get(key, [(old, old_file)])[-1]
            stored = _stored_copy(game, new, new_file)
            dest = _safe_join(game_root, old_file.rel_path) if game_root else None
            if new is not old and stored and _is_copy(
                    dest, old_file, _stored_copy(game, old, old_file)):
                shutil.copy2(stored, _long(dest))
        save_manifest(manifest)
        return manifest


# ---------------------------------------------------------------------------
# Conflict detection
# ---------------------------------------------------------------------------

def _conflict_explanation(
    ctype: str, kinds: set, winner: str, losers: list[str], same_build: bool = False,
    build_managed: bool = False,
) -> tuple[str, str]:
    """Return (description, recommendation) explaining a file conflict in plain terms."""
    others = ", ".join(f'"{n}"' for n in losers) or "another mod"
    if kinds == {"baked"}:
        return (
            f"Both are patcher mods that modify this file. TSLPatcher/HoloPatcher "
            f"usually merge their changes - this is almost always fine.",
            "No action needed. Patcher mods are designed to merge, not overwrite.",
        )
    if same_build:
        return (
            f"Both mods are from the same curated build and write to the same file. "
            f"The build was designed this way - \"{winner}\" takes priority by install "
            f"order, which is intentional.",
            "No action needed. File sharing between mods in the same build is expected.",
        )
    if build_managed:
        return (
            f"Both mods came from curated builds, which are designed to layer over "
            f"each other. \"{winner}\" provides the version the install order picked, "
            f"and {others} supplies the same file earlier in the order.",
            "No action needed. Later mods replacing an earlier mod's textures is "
            "how these builds are meant to work.",
        )
    base = {
        "2da": (
            f"Both mods ship a copy of this 2DA table. Only one can be active, "
            f"so \"{winner}\" wins and the changes from {others} are shadowed."
        ),
        "dialog": (
            f"Both mods provide a dialog.tlk (the game's string table). Only "
            f"one can be active - \"{winner}\" wins and {others}'s text is not used."
        ),
        "module": (
            f"Both mods change the same module/area file. \"{winner}\" takes priority; "
            f"{others} may not apply its changes."
        ),
        "override": (
            f"Both mods install a file of the same name into Override. \"{winner}\" "
            f"wins and the version from {others} is shadowed."
        ),
    }.get(ctype, f"\"{winner}\" and {others} both write the same file; one overrides the other.")
    rec = ("If this causes problems, check which mod should provide this file "
           "and disable the other, or install the one you want to win last.")
    return base, rec


def _resource_type(rel_lower: str) -> str:
    if rel_lower.endswith("dialog.tlk"):
        return "dialog"
    if rel_lower.endswith(".2da"):
        return "2da"
    if rel_lower.endswith((".mod", ".rim", ".erf")) or rel_lower.startswith("modules/"):
        return "module"
    return "override"


def _logical_id(mod: "InstalledMod") -> str:
    """Conflict-grouping identity.

    Multiple manifest entries that share a source_ref (e.g. the two records
    written for a MULTIPLE-type mod whose main plan and patch plan each call
    record_install) must NOT conflict with each other - they are the same
    logical mod installed in stages.

    The name is the primary identity rather than source_ref, because the SAME
    mod can legitimately carry different refs: installed once as part of one
    build and again as part of another, or obtained from DeadlyStream in one
    run and from a mirror in the next. Keying on source_ref alone made those
    records look like two different mods, so a mod ended up conflicting with
    itself - hence reports like 'Blaster Visual Effects is incompatible with
    Blaster Visual Effects'.
    """
    norm = _normalize(mod.name or "")
    if norm:
        return f"name:{norm}"
    if mod.source_ref:
        return f"{mod.source_type}:{mod.source_ref}"
    return mod.id


def compute_conflicts(game: str, include_info: bool = False) -> list[dict]:
    """
    Compute file-level conflicts across ENABLED mods. Returns UI-shaped dicts:
    {id, resource, type, severity, participants:[{mod_id,mod_name,enabled}],
     winner_mod_id}.

    include_info: whether to return the overlaps a curated build settles by
    install order. Those are not conflicts - the guide chose these mods
    together and the later one is meant to win - and on a finished build there
    are hundreds of them, which buries the handful that do need attention. They
    are excluded by default and available for anyone who wants the full
    picture.
    """
    manifest = load_manifest(game)
    # rel_lower -> list of (load_order, mod, kind)
    owners: dict[str, list[tuple[int, InstalledMod, str]]] = {}
    display: dict[str, str] = {}

    for mod in manifest.mods:
        if not mod.enabled:
            continue
        # A mod with a patcher part and a loose-file part has both lists.
        for files, kind in ((mod.deployed_files, "loose"), (mod.baked_files, "baked")):
            for f in files:
                key = f.rel_path.lower()
                display.setdefault(key, f.rel_path)
                owners.setdefault(key, []).append((mod.load_order, mod, kind))

    conflicts: list[dict] = []
    for key, parts in owners.items():
        # Deduplicate by logical identity before checking for real conflicts.
        distinct_logical = {_logical_id(m) for _, m, _ in parts}
        if len(distinct_logical) < 2:
            continue
        parts_sorted = sorted(parts, key=lambda t: (t[0], t[1].install_ts))
        kinds = {k for _, _, k in parts}

        # Decide severity. Curated-build conflicts are expected by design:
        # the build author intentionally included both mods and the install
        # order is the compatibility layer. Show these as informational only.
        build_keys_present = {m.build_key for _, m, _ in parts_sorted if m.build_key}
        same_build = (
            len(build_keys_present) == 1
            and all(m.build_key for _, m, _ in parts_sorted)
        )
        # Every participant came from a curated build, so the overlap is the
        # build's own design: the guide chose these mods together and its
        # install order decides which one wins. That is true whether they came
        # from the same guide or two guides applied to one game, so it is
        # reported for information rather than as something to fix. Only an
        # overlap involving a hand-imported mod is a genuine surprise.
        all_curated = all(m.build_key for _, m, _ in parts_sorted)
        if kinds == {"baked"} or same_build or all_curated:
            severity = "info"
        else:
            severity = "warning"

        winner = parts_sorted[-1][1]        # the last one installed wrote over the rest
        seen_logical: set[str] = set()
        participants = []
        for _, m, _k in parts_sorted:
            lid = _logical_id(m)
            if lid in seen_logical:
                continue
            seen_logical.add(lid)
            participants.append({
                "mod_id": m.id,
                "mod_name": m.name,
                "enabled": m.enabled,
                "build_key": m.build_key,
                "logical_id": lid,
                # Patcher mods bake their changes into shared files, so they
                # cannot be switched off. The UI needs this to avoid offering a
                # Disable button that can only ever fail with not_toggleable.
                "toggleable": m.toggleable,
            })
        ctype = _resource_type(key)
        # Losers are the OTHER logical mods. Filtering on the raw record id let
        # the winner's own name back into the list (it has several records), and
        # repeated names made messages read
        # '"KOTOR Community Patch" wins and the version from "KOTOR Community
        # Patch", "KOTOR Community Patch", ... is shadowed'.
        winner_lid = _logical_id(winner)
        loser_names: list[str] = []
        for p in participants:
            if p["logical_id"] == winner_lid:
                continue
            if p["mod_name"] not in loser_names:
                loser_names.append(p["mod_name"])
        desc, rec = _conflict_explanation(
            ctype, kinds, winner.name, loser_names, same_build=same_build,
            build_managed=all_curated,
        )
        conflicts.append({
            "id": key,
            "resource": display[key],
            "type": ctype,
            "severity": severity,
            "same_build": same_build,
            "participants": participants,
            "winner_mod_id": winner.id,
            "description": desc,
            "recommendation": rec,
        })

    # ---- Declared incompatibilities (from the mods' own readmes) ----
    enabled_mods = [m for m in manifest.mods if m.enabled]

    def _files_of(logical: str) -> set[str]:
        """Every file the given logical mod installs, across all its records."""
        out: set[str] = set()
        for m in enabled_mods:
            if _logical_id(m) != logical:
                continue
            out |= {d.rel_path for d in (m.deployed_files or [])}
            out |= {b.rel_path for b in (m.baked_files or [])}
        return out

    seen_pairs: set[tuple[str, str]] = set()
    for a in enabled_mods:
        if not a.incompatibilities:
            continue
        for b in enabled_mods:
            # Same logical mod (two records of one install, or the same mod
            # picked up by two builds) can never be incompatible with itself.
            if _logical_id(a) == _logical_id(b):
                continue
            if not _name_matches(b.name, a.incompatibilities):
                continue
            # An add-on names the mod it extends: "HD Robe Icons for JC's
            # Cloaked Jedi Robes" contains "Cloaked Jedi Robes". The readme
            # scanner reads that as a declared incompatibility, when the
            # relationship is the opposite - one exists to replace the other's
            # files. Treat name containment as a companion, not a clash.
            if _is_addon_of(a.name, b.name):
                continue
            pair = tuple(sorted((_logical_id(a), _logical_id(b))))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            # Check if both mods came from the same curated build.
            ab_same_build = bool(
                a.build_key and b.build_key and a.build_key == b.build_key
            )
            # Which files the two actually both touch. A declared
            # incompatibility with no shared files is usually a readme talking
            # about behaviour rather than a real file clash, and showing the
            # overlap (or its absence) is what lets a player judge it.
            shared = sorted(_files_of(_logical_id(a)) & _files_of(_logical_id(b)))
            conflicts.append({
                "id": f"declared:{pair[0]}:{pair[1]}",
                "resource": f"{a.name}  ↔  {b.name}",
                "type": "declared",
                "severity": "error",
                "same_build": ab_same_build,
                "shared_files": shared[:50],
                "shared_file_count": len(shared),
                "participants": [
                    {"mod_id": a.id, "mod_name": a.name, "enabled": a.enabled,
                     "build_key": a.build_key, "logical_id": _logical_id(a),
                     "toggleable": a.toggleable, "install_method": a.install_method,
                     "files": sorted(_files_of(_logical_id(a)))[:12],
                     "file_count": len(_files_of(_logical_id(a)))},
                    {"mod_id": b.id, "mod_name": b.name, "enabled": b.enabled,
                     "build_key": b.build_key, "logical_id": _logical_id(b),
                     "toggleable": b.toggleable, "install_method": b.install_method,
                     "files": sorted(_files_of(_logical_id(b)))[:12],
                     "file_count": len(_files_of(_logical_id(b)))},
                ],
                "winner_mod_id": None,
                "description": (
                    f"\"{a.name}\" states in its own readme that it is "
                    f"incompatible with \"{b.name}\". "
                    + (
                        "Both are part of the same curated build, so a compatibility "
                        "patch may already resolve this. If the game is working correctly, "
                        "you can likely leave both enabled."
                        if ab_same_build else
                        "Running both enabled may cause crashes, missing content, or broken scripting."
                    )
                ),
                "recommendation": (
                    "Monitor your game for issues. If something looks broken, try disabling one of these mods."
                    if ab_same_build else
                    "If you're experiencing problems, disable one of these mods."
                ),
            })

    dismissed = set(manifest.dismissed_conflicts or [])
    if dismissed:
        for c in conflicts:
            c["dismissed"] = c["id"] in dismissed
        conflicts = [c for c in conflicts if not c["dismissed"]]

    if not include_info:
        conflicts = [c for c in conflicts if c["severity"] != "info"]

    sev_rank = {"error": 0, "warning": 1, "info": 2}
    conflicts.sort(key=lambda c: (sev_rank.get(c["severity"], 3), c["resource"]))
    return conflicts


def conflict_summary(game: str) -> dict:
    """Counts by severity, including the informational overlaps. Used to report
    an install's outcome in the activity log without listing every overlap."""
    from collections import Counter
    counts = Counter(c["severity"] for c in compute_conflicts(game, include_info=True))
    return {"error": counts.get("error", 0), "warning": counts.get("warning", 0),
            "info": counts.get("info", 0)}


# ---------------------------------------------------------------------------
# Download cache
# ---------------------------------------------------------------------------

_CACHE_MANIFEST = ".downloads.json"


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for f in path.rglob("*"):
            if f.is_file():
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def cache_refs(game: str) -> set[str]:
    """What the download folders of the mods in a library are named after. A mod
    added from a file is recorded by that file's path, not by its folder."""
    return {f"local:{slugify(m.name) or 'mod'}" if m.source_type == "import" else str(m.source_ref)
            for m in load_manifest(game).mods if m.source_ref}


def _cache_in_use(folder: str, refs: set) -> bool:
    """Whether a download folder ("<source_ref>_<slug>") belongs to one of these mods."""
    return any(folder.startswith(download_folder_name(r)) for r in refs if r)


def cache_stats(download_dir: Path, in_use_refs: "Optional[set]" = None) -> dict:
    """
    Summarise the downloaded-mod cache.

    Reinstalling a build re-uses these archives instead of downloading gigabytes
    again, so the cache is worth keeping - but a K1 build runs to tens of GB and
    a cutscene pack alone is 15 GB, so it also has to be possible to see what is
    there and reclaim the space.

    in_use_refs: source_refs of currently-installed mods. Folders matching those
    are reported separately so clearing can spare anything still installed.
    """
    entries: list[dict] = []
    if not download_dir.is_dir():
        return {"path": str(download_dir), "total_bytes": 0, "entries": [],
                "count": 0, "in_use_bytes": 0}

    in_use_refs = in_use_refs or set()
    total = in_use_bytes = 0
    for d in sorted(download_dir.iterdir()):
        if not d.is_dir():
            continue
        size = _dir_size(d)
        used = _cache_in_use(d.name, in_use_refs)
        total += size
        if used:
            in_use_bytes += size
        entries.append({"name": d.name, "bytes": size, "in_use": used,
                        "files": sum(1 for f in d.iterdir()
                                     if f.is_file() and f.name != _CACHE_MANIFEST)})
    entries.sort(key=lambda e: e["bytes"], reverse=True)
    return {"path": str(download_dir), "total_bytes": total, "entries": entries,
            "count": len(entries), "in_use_bytes": in_use_bytes}


def clear_cache(download_dir: Path, keep_refs: "Optional[set]" = None,
                names: "Optional[list[str]]" = None,
                on_log: "Optional[Callable[[str], None]]" = None) -> dict:
    """
    Delete cached downloads.

    names: only these folders. Otherwise everything except keep_refs, which is
    how "clear everything I am not currently using" is expressed - re-downloading
    an installed mod's archive is wasted bandwidth if the mod is staying put.
    """
    removed, freed, failed = [], 0, []
    if not download_dir.is_dir():
        return {"removed": [], "freed_bytes": 0, "failed": []}

    keep_refs = keep_refs or set()
    wanted = set(names or [])
    for d in sorted(download_dir.iterdir()):
        if not d.is_dir():
            continue
        if wanted:
            if d.name not in wanted:
                continue
        elif _cache_in_use(d.name, keep_refs):
            continue
        size = _dir_size(d)
        try:
            shutil.rmtree(d)
            removed.append(d.name)
            freed += size
            if on_log:
                on_log(f"Removed cached download: {d.name}")
        except OSError as e:
            failed.append({"name": d.name, "reason": str(e)[:160]})
    return {"removed": removed, "freed_bytes": freed, "failed": failed}


# ---------------------------------------------------------------------------
# Vanilla baseline: the only reliable way back from a patcher-heavy build
# ---------------------------------------------------------------------------

# Files a patcher rewrites in place, which therefore cannot be restored by
# removing anything - only by putting the original back.
_BASELINE_FILES = ("dialog.tlk", "chitin.key", "swkotor.exe", "swkotor2.exe")


def _baseline_dir(game: str) -> Path:
    return cfg.CONFIG_DIR / "baseline" / game


def has_baseline(game: str, game_root: "Path | None" = None) -> bool:
    """
    Whether there is a clean snapshot. With game_root, one taken of a different
    folder does not count, unless mods are installed: then the player most likely
    moved the game, and a new snapshot would record those mods as "clean".
    """
    path = _baseline_dir(game) / "manifest.json"
    if not path.exists():
        return False
    if game_root is None or load_manifest(game).mods:
        return True
    import json
    try:
        taken_of = json.loads(path.read_text(encoding="utf-8")).get("game_root", "")
        return not taken_of or Path(taken_of).resolve() == Path(game_root).resolve()
    except (OSError, ValueError):
        return True


def capture_baseline(game: str, game_root: Path, force: bool = False) -> dict:
    """
    Record what the game looks like before any mods, so it can be restored later.

    Patcher mods edit dialog.tlk and the .2da tables in place. There is no undo
    for that per mod, which is why uninstalling a build of them removes nothing.
    Keeping a copy of the handful of rewritten files, plus a listing of the
    stock Override and Modules contents, is enough to put the install back.

    Refuses to overwrite an existing baseline unless force is set - capturing a
    second time over a modded install would bake the mods into the "clean"
    reference and make it worthless.
    """
    import json

    root = _baseline_dir(game)
    if (root / "manifest.json").exists() and not force:
        return {"ok": False, "error": "baseline_exists",
                "captured_at": json.loads((root / "manifest.json").read_text(
                    encoding="utf-8")).get("captured_at")}

    root.mkdir(parents=True, exist_ok=True)
    saved = []
    for name in _BASELINE_FILES:
        src = resolve_ci(game_root, name)
        if src.is_file():
            shutil.copy2(src, root / name)
            saved.append(name)

    def _listing(sub: str) -> list[str]:
        d = resolve_ci(game_root, sub)
        return sorted(f.name for f in d.iterdir() if f.is_file()) if d.is_dir() else []

    data = {
        "captured_at": time.time(),
        "game_root": str(game_root),
        "files": saved,
        "override": _listing("Override"),
        "modules": _listing("Modules") or _listing("modules"),
    }
    (root / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "files": saved,
            "override": len(data["override"]), "modules": len(data["modules"])}


def reset_to_vanilla(game: str, game_root: Path,
                     on_log: "Optional[Callable[[str], None]]" = None) -> dict:
    """
    Put the game back to its captured baseline and empty the mod library.

    This is what the build guides mean by "reinstall the game", done without a
    redownload: anything added to Override or Modules since the baseline is
    removed, and the files patchers rewrote are restored from their copies.
    """
    import json

    root = _baseline_dir(game)
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        raise ModManagerError(
            "No clean snapshot was taken for this game, so there is nothing to "
            "restore to. Snapshots are captured before the first install.")

    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    result = {"override_removed": 0, "modules_removed": 0, "restored": []}

    for sub, key in (("Override", "override"), ("Modules", "modules")):
        d = resolve_ci(game_root, sub)
        if not d.is_dir():
            continue
        keep = set(data.get(key, []))
        for f in sorted(d.iterdir()):
            if f.is_file() and f.name not in keep:
                try:
                    f.unlink()
                    result["override_removed" if key == "override"
                           else "modules_removed"] += 1
                except OSError as e:
                    log(f"Could not remove {sub}/{f.name}: {e}")

    _restore_originals(game, game_root, data)

    for name in data.get("files", []):
        src = root / name
        if src.is_file():
            try:
                shutil.copy2(src, resolve_ci(game_root, name))
                result["restored"].append(name)
            except OSError as e:
                log(f"Could not restore {name}: {e}")

    # The widescreen patches keep the player's own swkotor.exe as swkotor.exe.bak;
    # putting it back also clears the patch record.
    try:
        from installer import exe_setup
        if exe_setup.restore_original(game_root, game):
            result["restored"].append("swkotor.exe")
            shutil.rmtree(cfg.CONFIG_DIR / "exe_patch" / f"{game}-gui-backup", ignore_errors=True)
    except OSError as e:
        log(f"Could not restore the original swkotor.exe: {e}")

    manifest = GameManifest(game=game)
    save_manifest(manifest)
    for sub in ("disabled", "backups"):
        shutil.rmtree(cfg.CONFIG_DIR / sub / game, ignore_errors=True)

    log(f"Removed {result['override_removed']} file(s) from Override and "
        f"{result['modules_removed']} from Modules; restored "
        f"{', '.join(result['restored']) or 'nothing'}.")
    return result


def _restore_originals(game: str, game_root: Path, baseline: dict) -> None:
    """Undo what mods did to files the baseline only knows by name (modules) or
    not at all (movies, music): remove theirs, put back what they replaced."""
    listed = {f"{sub}/{n}".lower() for sub in ("override", "modules") for n in baseline.get(sub, [])}
    first: dict[str, str] = {}
    for m in sorted(load_manifest(game).mods, key=lambda x: x.load_order):
        for f in m.deployed_files:
            key = f.rel_path.lower()
            if f.backup_rel:
                first.setdefault(key, f.backup_rel)
            if m.enabled and not key.startswith(("override/", "modules/")) and "/" in key:
                p = _safe_join(game_root, f.rel_path)
                try:
                    if p.is_file() and _sha256(p) == f.sha256:
                        p.unlink()
                except OSError:
                    pass
    for key, backup in first.items():
        if key in listed or not key.startswith(("override/", "modules/")):
            _move_back(game, game_root, key if "/" not in key else backup.split("/", 1)[1], backup)


BULK_ACTIONS = ("dismiss", "undismiss", "disable_losers")


def resolve_conflicts(game: str, conflict_ids: list[str], action: str,
                      game_path: "Path | None" = None) -> dict:
    """
    Apply one action to many conflicts at once.

    A finished build reports hundreds of file overlaps that are working as
    intended, so clearing them one at a time is not realistic. Actions:

      dismiss         - hide these conflicts from the list. Nothing on disk
                        changes; it only records that they have been reviewed.
      undismiss       - bring them back.
      disable_losers  - for file overlaps, turn off every mod whose version is
                        being shadowed, leaving the winner active. Declared
                        incompatibilities are skipped, because which side to
                        keep is a judgement call the player has to make.

    Returns {action, requested, dismissed?, disabled:[names], skipped:[...]}.
    """
    if action not in BULK_ACTIONS:
        raise ValueError(f"Unknown bulk action: {action}")

    manifest = load_manifest(game)
    wanted = set(conflict_ids or [])
    result: dict = {"action": action, "requested": len(wanted),
                    "disabled": [], "skipped": [], "dismissed": 0}

    if action in ("dismiss", "undismiss"):
        current = set(getattr(manifest, "dismissed_conflicts", []) or [])
        current = (current | wanted) if action == "dismiss" else (current - wanted)
        manifest.dismissed_conflicts = sorted(current)
        save_manifest(manifest)
        result["dismissed"] = len(manifest.dismissed_conflicts)
        return result

    # disable_losers
    conflicts = {c["id"]: c for c in compute_conflicts(game)}
    to_disable: dict[str, str] = {}   # mod_id -> name
    for cid in wanted:
        c = conflicts.get(cid)
        if not c:
            result["skipped"].append({"id": cid, "reason": "not found"})
            continue
        if c["type"] == "declared":
            result["skipped"].append(
                {"id": cid, "reason": "declared incompatibility needs a manual choice"})
            continue
        winner_lid = next((p["logical_id"] for p in c["participants"]
                           if p["mod_id"] == c.get("winner_mod_id")), None)
        for p in c["participants"]:
            if p["logical_id"] != winner_lid and p["enabled"]:
                to_disable[p["mod_id"]] = p["mod_name"]

    for mod_id, name in to_disable.items():
        try:
            disable(game, game_path, mod_id)
            result["disabled"].append(name)
        except Exception as e:
            result["skipped"].append({"id": mod_id, "reason": str(e)[:120]})
    return result


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _is_addon_of(name_a: str, name_b: str) -> bool:
    """
    Whether one of these mods is an add-on for the other, judged by its name.

    Mods that extend another routinely say so in the title - "HD Robe Icons for
    JC's Cloaked Jedi Robes", "Ebon Hawk Repairs Patch for Hi-Res Ebon Hawk".
    Whole-word containment of the shorter name inside the longer one is a
    reliable signal of that, and it means the two are meant to be used
    together: the add-on replacing the base mod's files is the point of it, not
    a conflict.
    """
    a, b = _normalize(name_a), _normalize(name_b)
    if not a or not b or a == b:
        return False
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    # Require a few real words, so a one-word name does not swallow everything.
    if len([w for w in shorter.split() if len(w) > 2]) < 2:
        return False
    return f" {shorter} " in f" {longer} "


def _name_matches(name: str, keywords: list[str]) -> bool:
    """True if any declared-incompatibility keyword refers to `name`."""
    nn = _normalize(name)
    if not nn:
        return False
    for kw in keywords:
        nk = _normalize(kw)
        if len(nk) < 4:
            continue
        if nk in nn or nn in nk:
            return True
        # token overlap: most significant words shared
        ntoks = {t for t in nn.split() if len(t) > 3}
        ktoks = {t for t in nk.split() if len(t) > 3}
        if ntoks and ktoks and len(ntoks & ktoks) >= 2:
            return True
    return False


def conflict_counts_by_mod(conflicts: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for c in conflicts:
        for p in c["participants"]:
            counts[p["mod_id"]] = counts.get(p["mod_id"], 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Import any local mod (archive or folder)
# ---------------------------------------------------------------------------

def detect_import(archive_or_dir: Path, dest: "Path | None" = None):
    """Extract (if needed) + detect. Returns (extracted_dir, InstallPlan). dest is
    where to unpack an archive; beside it when left out."""
    from installer.detector import detect
    from installer.extractor import extract

    p = Path(archive_or_dir)
    if p.is_file():
        extracted = extract(p, dest)
    else:
        extracted = p
    return extracted, detect(extracted)
