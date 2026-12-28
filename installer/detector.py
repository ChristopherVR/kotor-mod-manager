"""Detect the installation method required for an extracted KOTOR mod."""

import filecmp
import os
import re
import sys
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

_UNC_PREFIX = "\\\\?\\"


def _long(p: Path) -> Path:
    """
    UNC-prefixed copy of a path so traversal is not capped at MAX_PATH.

    Windows silently stops enumerating below 260 characters rather than
    erroring, so a mod wrapped in a few deeply-named folders looks empty and
    gets reported as needing a manual install. Effixian's Qel-Droma Robes is
    triple-nested under a 60-character folder name and its textures sit at 287
    characters, which is exactly what this hides.
    """
    if sys.platform != "win32":
        return p
    try:
        resolved = str(p.resolve())
    except OSError:
        return p
    if resolved.startswith("\\\\"):
        return p
    return Path(_UNC_PREFIX + resolved)


def _short(p: Path) -> Path:
    """Strip the UNC prefix again so callers see ordinary paths."""
    s = str(p)
    return Path(s[len(_UNC_PREFIX):]) if s.startswith(_UNC_PREFIX) else p


class ModTree:
    """
    One listing of a mod folder, shared by every lookup made while detecting it.

    Detection asks a dozen questions of the same folder (is there a readme, a
    patcher, an Override folder...). Walking the disk again for each one took
    most of a second on a large texture mod.

    Entries are in the order files are copied: everything in a folder, by name,
    before anything in its subfolders. When two files share a name, the later one
    is the one that ends up in the game.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.dirs: list[tuple[Path, tuple[str, ...]]] = []
        self.files: list[tuple[Path, tuple[str, ...]]] = []
        self._scan(str(_long(self.root)), ())

    def _scan(self, folder: str, parts: "tuple[str, ...]") -> None:
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name.upper())
        except OSError:
            return
        below = []
        for e in entries:
            rel = (*parts, e.name)
            try:
                if e.is_dir():
                    self.dirs.append((self.root.joinpath(*rel), rel))
                    if not e.is_symlink():
                        below.append((e.path, rel))
                elif e.is_file():
                    self.files.append((self.root.joinpath(*rel), rel))
            except OSError:
                continue
        for path, rel in below:
            self._scan(path, rel)

    def find_dirs(self, name: str) -> "list[Path]":
        """Folders with this name, the mod's main one first."""
        name = name.lower()
        return _main_first([(p, r) for p, r in self.dirs if r[-1].lower() == name])

    def find_files(self, *names: str) -> "list[Path]":
        """Files with any of these names, the mod's main one first."""
        wanted = {n.lower() for n in names}
        return _main_first([(p, r) for p, r in self.files if r[-1].lower() in wanted])

    def find_exes(self) -> "list[Path]":
        return _main_first([(p, r) for p, r in self.files if r[-1].lower().endswith(".exe")])


# Folder names that mark an add-on to the mod rather than the mod itself.
_SIDE_WORDS = {"patch", "patches", "compat", "compatch", "compatches", "compatibility",
               "hotfix", "addon", "addons", "optional", "extra", "extras"}


def _is_side_folder(name: str) -> bool:
    low = name.lower()
    if "community patch" in low:
        return False
    return any(w in _SIDE_WORDS for w in re.split(r"[^a-z0-9]+", low))


def _main_first(found: list) -> "list[Path]":
    """
    Order matches so the mod's own comes before those in its add-on folders.

    "First by name" is not enough: "Compatibility Patch" sorts ahead of
    "tslpatchdata", so a mod that ships both had only its patch installed.
    """
    return [p for p, _ in sorted(
        found, key=lambda f: (any(_is_side_folder(d) for d in f[1][:-1]), len(f[1])))]


def _tree(root) -> ModTree:
    return root if isinstance(root, ModTree) else ModTree(root)


def find_tslpatchdata(root) -> "Path | None":
    """The tslpatchdata folder of the mod itself, not of a bundled patch."""
    return next(iter(_tree(root).find_dirs("tslpatchdata")), None)


class InstallMethod(Enum):
    TSLPATCHER    = auto()   # tslpatchdata/ + TSLPatcher.exe
    HOLOPATCHER   = auto()   # tslpatchdata/ + HoloPatcher.exe (supports namespaces.ini)
    TLK_REPLACE   = auto()   # Contains dialog.tlk → copy to game root
    OVERRIDE_COPY = auto()   # Has Override/ folder → copy contents
    DIRECT_COPY   = auto()   # Loose KOTOR files → copy to Override/
    MULTI_VARIANT = auto()   # Sub-folders each with a variant (user must pick one)
    MULTIPLE      = auto()   # Multiple distinct sub-mods, each needs its own install
    GAME_PATCHER  = auto()   # Standalone exe that patches the game binary (no mod files)
    MANUAL        = auto()   # Unknown - show readme to user


OVERRIDE_EXTENSIONS = {
    ".utc", ".uti", ".utd", ".utp", ".uts", ".utt", ".utn", ".utw",
    ".dlg", ".2da", ".nss", ".ncs", ".tga", ".tpc", ".dds", ".mdl", ".mdx",
    ".wav", ".mp3", ".ogg", ".flac", ".bik", ".lip", ".gui", ".are", ".git",
    ".ifo", ".mod", ".jrl", ".itp", ".lyt", ".vis", ".txi", ".pth", ".gff",
    ".bic", ".fac", ".ptt",
}

MODULE_EXTENSIONS = {".mod", ".sav", ".rim", ".erf"}
MOVIE_EXTENSIONS  = {".bik", ".avi", ".mpg", ".mp4", ".wmv"}
# Files that belong in the GAME ROOT (next to swkotor.exe), not Override -
# e.g. Miles Sound System fixes for the Amazon/modern releases.
ROOT_EXTENSIONS   = {".asi", ".flt", ".m3d"}
ROOT_FILENAMES    = {"swkotor.ini", "swkotor2.ini", "miles32.dll", "mss32.dll",
                     "binkw32.dll", "eax.dll", "dsound.dll"}


@dataclass
class NamespaceOption:
    key: str
    name: str
    description: str
    ini_path: Path


@dataclass
class ModFileMapping:
    source: Path
    dest_relative: str  # relative to game root


@dataclass
class InstallPlan:
    method: InstallMethod
    mod_root: Path
    tslpatcher_exe: "Path | None" = None
    holopatcher_exe: "Path | None" = None
    tslpatcher_ini: "Path | None" = None
    namespaces: list[NamespaceOption] = field(default_factory=list)
    file_mappings: list[ModFileMapping] = field(default_factory=list)
    tlk_variants: list[tuple[str, Path]] = field(default_factory=list)  # (label, dialog.tlk path)
    readme_text: str = ""
    warnings: list[str] = field(default_factory=list)
    sub_plans: list["InstallPlan"] = field(default_factory=list)
    # The tslpatchdata folder a patcher mod runs from.
    tslpatchdata: "Path | None" = None
    # Set once the files to copy have been settled (see Pipeline._prepare).
    prepared: bool = False


def _find_file(root, name: str) -> "Path | None":
    return next(iter(_tree(root).find_files(name)), None)


def _find_dir(root, name: str) -> "Path | None":
    return next(iter(_tree(root).find_dirs(name)), None)


def _read_readme(root) -> str:
    root = _tree(root)
    readme_names = [
        "readme.txt", "readme.md", "readme.rtf", "readme.html",
        "install.txt", "installation.txt", "instructions.txt",
        "read me.txt", "read_me.txt",
    ]
    for name in readme_names:
        match = _find_file(root, name)
        if match:
            try:
                return _long(match).read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
    return ""


def ini_section(text: str, name: str) -> "re.Match | None":
    """A section of an ini file: group 1 is its header line, group 2 what follows.
    It ends at the next header line, as a '[' can also appear inside a text."""
    return re.search(rf"^([ \t]*\[{re.escape(name)}\][^\n]*(?:\n|\Z))(.*?)(?=^[ \t]*\[|\Z)",
                     text, re.M | re.S | re.I)


def namespace_keys(text: str) -> list[str]:
    """The options a namespaces.ini lists, in order. A key can contain spaces."""
    listed = ini_section(text, "Namespaces")
    return [k.strip() for k in re.findall(r"^[ \t]*Namespace\d+[ \t]*=[ \t]*(\S.*?)[ \t\r]*$",
                                          listed.group(2), re.M | re.I)] if listed else []


def _parse_namespaces(namespaces_ini: Path) -> list[NamespaceOption]:
    """
    Parse a namespaces.ini to get install options.

    Every listed option is returned, even one without a section of its own: the
    patcher is told which to run by its number in this list.
    """
    try:
        text = namespaces_ini.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    options = []
    for key in namespace_keys(text):
        section = ini_section(text, key)
        body = section.group(2) if section else ""
        ini_name  = re.search(r"^\s*IniName\s*=\s*(.+)$",   body, re.M | re.I)
        data_path = re.search(r"^\s*DataPath\s*=\s*(.*)$",   body, re.M | re.I)
        name      = re.search(r"^\s*Name\s*=\s*(.+)$",       body, re.M | re.I)
        desc      = re.search(r"^\s*Description\s*=\s*(.+)$", body, re.M | re.I)

        # IniName defaults to changes.ini; DataPath may be empty (= tslpatchdata root)
        ini_file = ini_name.group(1).strip() if ini_name else "changes.ini"
        sub_path = data_path.group(1).strip() if data_path else ""
        ini_path = namespaces_ini.parent / sub_path / ini_file
        options.append(NamespaceOption(
            key=key,
            name=(name.group(1).strip() if name else key),
            description=(desc.group(1).strip()[:200] if desc else ""),
            ini_path=ini_path,
        ))
    return options


# Folders that hold material for mod authors, not files for the game: reference
# normal maps, script source, screenshots. Copying these into Override can break
# the game (a reference bump map as .tga beats the real .tpc and is rejected).
_REFERENCE_DIR_PREFIXES = (
    "additional files", "reference", "extras", "screenshots", "source",
    "sources", "src", "_source", "script source", "script_source",
)


def _is_reference_dir(name: str) -> bool:
    n = name.lower().strip()
    return any(n == p or n.startswith(p + " ") or n.startswith(p + "_")
               or n.startswith(p + "-") for p in _REFERENCE_DIR_PREFIXES)


# Game folders other than Override that a mod can bring its own copy of.
_GAME_DIRS = {
    "modules": "Modules", "movies": "Movies", "lips": "Lips",
    "streammusic": "StreamMusic", "streamsounds": "StreamSounds",
    "streamvoice": "StreamVoice", "streamwaves": "StreamWaves",
    "texturepacks": "TexturePacks",
}

# Never of any use to the game, wherever a mod's author left them.
_NOT_GAME_FILES = {".txt", ".rtf", ".pdf", ".doc", ".docx", ".odt", ".md", ".html",
                   ".htm", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".psd", ".url",
                   ".lnk", ".db"}


def _game_dir_dest(parts: "tuple[str, ...]") -> "str | None":
    """Where a file inside a folder named like one of the game's own goes."""
    if os.path.splitext(parts[-1])[1].lower() in _NOT_GAME_FILES:
        return None
    for i, part in enumerate(parts[:-1]):
        folder = _GAME_DIRS.get(part.lower())
        if folder in ("Modules", "Movies"):
            return f"{folder}/{parts[-1]}"      # the game reads these without subfolders
        if folder:
            return "/".join((folder, *parts[i + 1:]))
    return None


def _collect_loose_files(root) -> list[ModFileMapping]:
    mappings = []
    for p, parts in _tree(root).files:
        ext = p.suffix.lower()
        parts_lower = [x.lower() for x in parts]
        # Skip files inside tslpatchdata or backup folders
        if "tslpatchdata" in parts_lower or "backup" in parts_lower:
            continue
        # Skip author-only material (reference maps, script source, extras).
        if any(_is_reference_dir(d) for d in parts[:-1]):
            continue

        in_game_dir = _game_dir_dest(parts)
        if in_game_dir and "override" not in parts_lower[:-1]:
            mappings.append(ModFileMapping(source=p, dest_relative=in_game_dir))
        elif ext in MODULE_EXTENSIONS:
            mappings.append(ModFileMapping(source=p, dest_relative=f"Modules/{p.name}"))
        elif ext in MOVIE_EXTENSIONS:
            mappings.append(ModFileMapping(source=p, dest_relative=f"Movies/{p.name}"))
        elif ext in ROOT_EXTENSIONS or p.name.lower() in ROOT_FILENAMES:
            # Game-root files (Miles sound fixes, ini/dll patches).
            mappings.append(ModFileMapping(source=p, dest_relative=p.name))
        elif ext in OVERRIDE_EXTENSIONS:
            mappings.append(ModFileMapping(source=p, dest_relative=f"Override/{p.name}"))
    return mappings


def _collect_override(tree: ModTree, override_dir: Path) -> list[ModFileMapping]:
    """A mod laid out like the game folder: its Override folder, plus the Movies,
    Modules, StreamMusic... folders that belong with it."""
    base = override_dir.relative_to(tree.root).parts
    mappings = []
    for p, parts in tree.files:
        if parts[:len(base)] == base:
            if p.suffix.lower() not in _NOT_GAME_FILES:
                mappings.append(ModFileMapping(source=p, dest_relative=f"Override/{p.name}"))
        elif (parts[:len(base) - 1] == base[:-1]
                and not any(_is_side_folder(d) or _is_reference_dir(d) or d.lower() == "backup"
                            for d in parts[len(base) - 1:-1])):
            dest = _game_dir_dest(parts[len(base) - 1:])
            if dest:
                mappings.append(ModFileMapping(source=p, dest_relative=dest))
    return mappings


@dataclass
class FolderChoice:
    """Folders in a mod that hold different versions of the same files."""
    parent: "tuple[str, ...]"   # folder they sit in, from the mod's root
    names: list[str]            # in the order they would be copied


def _same_file(a: Path, b: Path) -> bool:
    try:
        return (_long(a).stat().st_size == _long(b).stat().st_size
                and filecmp.cmp(_long(a), _long(b), shallow=False))
    except OSError:
        return False


def _rel_parts(m: ModFileMapping, root: Path) -> "tuple[str, ...]":
    try:
        return m.source.relative_to(root).parts
    except ValueError:
        return (m.source.name,)


def folder_choices(plan: InstallPlan) -> list[FolderChoice]:
    """
    Sets of folders that offer the same files in different versions, such as a
    robe mod with Blue, Green and Red folders. Copying them all leaves whichever
    came last, which is nobody's choice.
    """
    by_dest: dict[str, list[ModFileMapping]] = {}
    for m in plan.file_mappings:
        by_dest.setdefault(m.dest_relative.lower(), []).append(m)
    groups: dict[tuple, list[str]] = {}
    for clash in by_dest.values():
        if len(clash) < 2:
            continue
        for first, second in zip(clash, clash[1:]):
            a, b = _rel_parts(first, plan.mod_root), _rel_parts(second, plan.mod_root)
            i = 0
            while i < min(len(a), len(b)) - 1 and a[i] == b[i]:
                i += 1
            # Both must be inside a folder: a loose file next to a folder is a base
            # version with an extra over it, not a choice between two folders.
            if i >= len(a) - 1 or i >= len(b) - 1:
                continue
            names = groups.get(a[:i], [])
            if a[i] in names and b[i] in names:
                continue
            if _same_file(first.source, second.source):
                continue
            groups[a[:i]] = [*names, *(n for n in (a[i], b[i]) if n not in names)]
    return [FolderChoice(parent, sorted(names, key=str.upper))
            for parent, names in groups.items()]


def use_folder(plan: InstallPlan, choice: FolderChoice, name: str) -> None:
    """Keep only the chosen folder's files, plus everything outside the choice."""
    depth = len(choice.parent)
    others = {n for n in choice.names if n != name}

    def wanted(m: ModFileMapping) -> bool:
        parts = _rel_parts(m, plan.mod_root)
        return not (parts[:depth] == choice.parent and len(parts) > depth + 1
                    and parts[depth] in others)

    plan.file_mappings = [m for m in plan.file_mappings if wanted(m)]


def _exe_for(tree: ModTree, exes: "list[Path]", data: "Path | None") -> "Path | None":
    """The patcher program that goes with this tslpatchdata folder. One sitting
    beside a different tslpatchdata would install that one instead."""
    if data is None:
        return exes[0] if exes else None
    beside = [e for e in exes if e.parent == data.parent]
    others = {d.parent for d in tree.find_dirs("tslpatchdata") if d != data}
    return next(iter(beside or [e for e in exes if e.parent not in others]), None)


def _find_holopatcher(root, data: "Path | None" = None) -> "Path | None":
    tree = _tree(root)
    return _exe_for(tree, [p for p in tree.find_exes()
                           if "holopatcher" in p.name.lower() or "holocron" in p.name.lower()],
                    data)


def _tslpatcher_exe_names() -> set:
    """Known patcher exe names (current + legacy), sourced from config."""
    try:
        from installer.config_loader import legacy_tslpatcher_exe_names
        return {n.lower() for n in legacy_tslpatcher_exe_names()}
    except Exception:
        return {"tslpatcher.exe", "patcher.exe", "installer.exe"}


def _find_tslpatcher(root, data: "Path | None" = None) -> "Path | None":
    tree = _tree(root)
    names = _tslpatcher_exe_names()
    exes = tree.find_exes()
    # Exact name match is most reliable
    known = [p for p in exes if p.name.lower() in names]
    # Heuristic fallback for oddly-named patchers that still ship tslpatchdata,
    # avoiding uninstallers / unrelated tools
    likely = [p for p in exes
              if any(w in p.name.lower() for w in ("patch", "install", "modder"))
              and "uninstall" not in p.name.lower()]
    return _exe_for(tree, known, data) or _exe_for(tree, likely, data)


def _find_standalone_patcher(root) -> "Path | None":
    """Find a standalone game-binary patcher exe (no KOTOR mod files, no tslpatchdata)."""
    root = _tree(root)
    if _find_dir(root, "tslpatchdata"):
        return None
    if _collect_loose_files(root):
        return None
    _KEYWORDS = {"patch", "patcher", "fix", "fixer", "repair"}
    for p in root.find_exes():
        low = p.name.lower()
        if "uninstall" in low:
            continue
        if any(kw in low for kw in _KEYWORDS):
            return p
    return None


def _find_tlk_variants(root) -> list[tuple[str, Path]]:
    """Find dialog.tlk files. Returns (label, path) pairs."""
    tree = _tree(root)
    variants = []
    for p in tree.find_files("dialog.tlk"):
        # Label = parent folder name, or "Default" if at root
        label = p.parent.name if p.parent != tree.root else "Default"
        variants.append((label, p))
    return variants


def _plan_for_root(mod_root: Path) -> InstallPlan:
    tree = ModTree(mod_root)
    readme = _read_readme(tree)
    data = find_tslpatchdata(tree)

    # 1. HoloPatcher (must check before TSLPatcher since it also has tslpatchdata/)
    holopatcher_exe = _find_holopatcher(tree, data)
    if holopatcher_exe:
        namespaces: list[NamespaceOption] = []
        if data and (data / "namespaces.ini").exists():
            namespaces = _parse_namespaces(data / "namespaces.ini")
        return InstallPlan(
            method=InstallMethod.HOLOPATCHER,
            mod_root=mod_root,
            holopatcher_exe=holopatcher_exe,
            tslpatcher_ini=_find_file(tree, "changes.ini") if not namespaces else None,
            namespaces=namespaces,
            readme_text=readme,
            tslpatchdata=data,
        )

    # 2. TSLPatcher (handled headlessly via the HoloPatcher shim cascade - the
    #    mod's own .exe is optional; tslpatchdata + an ini is enough).
    tslpatcher_exe = _find_tslpatcher(tree, data)
    if data and (
        tslpatcher_exe
        or (data / "changes.ini").exists()
        or (data / "namespaces.ini").exists()
    ):
        changes_ini = data / "changes.ini"
        namespaces_ini = data / "namespaces.ini"
        return InstallPlan(
            method=InstallMethod.TSLPATCHER,
            mod_root=mod_root,
            tslpatcher_exe=tslpatcher_exe,
            tslpatcher_ini=changes_ini if changes_ini.exists() else None,
            namespaces=_parse_namespaces(namespaces_ini) if namespaces_ini.exists() else [],
            readme_text=readme,
            tslpatchdata=data,
        )

    override_dirs = tree.find_dirs("override")

    # 3. dialog.tlk replacement
    tlk_variants = _find_tlk_variants(tree)
    if tlk_variants:
        # A single dialog.tlk beside an Override folder: the mod is both.
        both = len(tlk_variants) == 1 and len(override_dirs) == 1
        return InstallPlan(
            method=InstallMethod.TLK_REPLACE,
            mod_root=mod_root,
            tlk_variants=tlk_variants,
            file_mappings=_collect_override(tree, override_dirs[0]) if both else [],
            readme_text=readme,
        )

    # 4. Override folder present
    if override_dirs:
        warnings = []
        if len(override_dirs) > 1:
            used, *rest = [d.relative_to(mod_root).as_posix() for d in override_dirs]
            warnings.append(f"This mod has {len(override_dirs)} Override folders. Installed "
                            f"'{used}', not {', '.join(repr(r) for r in rest)}.")
        return InstallPlan(
            method=InstallMethod.OVERRIDE_COPY,
            mod_root=mod_root,
            file_mappings=_collect_override(tree, override_dirs[0]),
            readme_text=readme,
            warnings=warnings,
        )

    # 5. Loose KOTOR files in the root
    mappings = _collect_loose_files(tree)
    if mappings:
        return InstallPlan(
            method=InstallMethod.DIRECT_COPY,
            mod_root=mod_root,
            file_mappings=mappings,
            readme_text=readme,
        )

    # 6. Standalone game-binary patcher (e.g. 3C-FD Patcher, fog fixes) -
    #    an exe that patches the game's own executable rather than installing mod files.
    game_patcher = _find_standalone_patcher(tree)
    if game_patcher:
        return InstallPlan(
            method=InstallMethod.GAME_PATCHER,
            mod_root=mod_root,
            tslpatcher_exe=game_patcher,
            readme_text=readme,
        )

    return InstallPlan(
        method=InstallMethod.MANUAL,
        mod_root=mod_root,
        readme_text=readme,
        warnings=["Could not determine installation method automatically."],
    )


def detect(extracted_dir: Path) -> InstallPlan:
    """Analyse an extracted mod directory and return an install plan."""
    plan = _plan_for_root(extracted_dir)
    if plan.method != InstallMethod.MANUAL:
        return plan

    # Sub-folders might each be a variant or separate sub-mod
    sub_dirs = [d for d in extracted_dir.iterdir() if d.is_dir()
                and d.name.lower() not in ("__macosx", ".ds_store", "backup")]

    if not sub_dirs:
        return plan

    # Check if this looks like a multi-variant (same type of content in each sub-dir)
    # e.g. Dialogue Fixes with "Corrections only/" and "PC Response Moderation version/"
    all_contain_tlk = all(_find_tlk_variants(d) for d in sub_dirs)
    if all_contain_tlk and len(sub_dirs) > 1:
        # Each sub-folder is a variant of the same mod - user picks one
        all_variants = []
        for d in sub_dirs:
            for label, path in _find_tlk_variants(d):
                all_variants.append((d.name, path))
        return InstallPlan(
            method=InstallMethod.MULTI_VARIANT,
            mod_root=extracted_dir,
            tlk_variants=all_variants,
            readme_text=_read_readme(extracted_dir),
        )

    # Each sub-folder is a distinct sub-mod
    sub_plans = []
    for sub in sub_dirs:
        sp = _plan_for_root(sub)
        sub_plans.append(sp)

    if any(sp.method != InstallMethod.MANUAL for sp in sub_plans):
        return InstallPlan(
            method=InstallMethod.MULTIPLE,
            mod_root=extracted_dir,
            sub_plans=sub_plans,
            readme_text=_read_readme(extracted_dir),
        )

    return plan
