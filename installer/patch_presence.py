"""
Spot a patch that is in the game without the app knowing about it.

The library only knows what the app itself installed. A mod the player installed
by hand, or with a version of the app that kept no record of patches, would be
patched in a second time.

A patch counts as installed only when everything it does can be found: every file
it brings (in the game's folders, inside its module archives, as texts in
dialog.tlk) and every name it writes into files the whole game shares. Mods often
come with some of the same files, but not with each other's edits.

The player is still asked. Only what was there before the run began counts:
everything else was put there by the app a moment ago.
"""
import hashlib
import os
import re
import struct
from pathlib import Path
from typing import Optional

from installer.pathcase import resolve_ci

_ARCHIVES = (".mod", ".erf", ".rim")
# How a patch adds something, rather than copying a file or changing a value.
_ADDS = re.compile(r"^[ \t]*(?:AddField|AddRow|CopyRow|AddColumn|StrRef)\d*[ \t]*=", re.M | re.I)
# One file alone says nothing: in the official builds, Thematic The One and the
# KOTOR Community Patch come with the same one.
_ENOUGH = 2
# Often replaced later by a texture pack or another mod, so a different one says
# nothing either way. It does have to be there.
_REPLACED_LATER = {".tga", ".tpc", ".txi", ".dds", ".mdl", ".mdx", ".wav", ".mp3", ".lip",
                   ".mod", ".erf", ".rim"}
_LONG_NAME = 5      # shorter ones turn up in any file by chance
_LONG_TEXT = 40     # shorter ones ("Jedi Robe") are in the game already


def _entries(path: Path) -> dict[str, list[tuple[int, int]]]:
    """What a module archive holds: name without its type -> [(offset, size)].
    Raises struct.error for a damaged one, whose counts can be in the billions."""
    out: dict[str, list[tuple[int, int]]] = {}
    room = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(160)
        if head[:4] == b"RIM ":
            count, at = struct.unpack_from("<II", head, 12)
            if at + count * 32 > room:
                raise struct.error("damaged archive")
            f.seek(at)
            rows = [struct.unpack("<16sIIII", f.read(32)) for _ in range(count)]
            found = [(r[0], r[3], r[4]) for r in rows]
        else:
            count, _, keys, sizes = struct.unpack_from("<IIII", head, 16)
            if head[4:8] != b"V1.0" or max(keys + count * 24, sizes + count * 8) > room:
                raise struct.error("damaged archive")
            f.seek(keys)
            names = [f.read(24)[:16] for _ in range(count)]
            f.seek(sizes)
            found = [(n, *struct.unpack("<II", f.read(8))) for n in names]
    for name, offset, size in found:
        key = name.split(b"\0")[0].decode("ascii", "replace").lower()
        out.setdefault(key, []).append((offset, size))
    return out


def _texts(path: Path, limit: Optional[int] = None) -> list[bytes]:
    """The texts in a .tlk file, or only the first `limit` of them."""
    data = path.read_bytes()
    if data[:4] != b"TLK ":
        return []
    count, start = struct.unpack_from("<II", data, 12)
    if 20 + count * 40 > len(data):
        raise struct.error("damaged file")
    out = []
    for i in range(min(count, limit) if limit is not None else count):
        offset, size = struct.unpack_from("<II", data, 20 + i * 40 + 28)
        out.append(data[start + offset:start + offset + size])
    return out


def _long_texts(path: Path, limit: Optional[int] = None) -> set[bytes]:
    return {t for t in _texts(path, limit) if len(t) >= _LONG_TEXT}


def _text_id(text: bytes) -> str:
    return "dialog.tlk|" + hashlib.sha256(text).hexdigest()[:12]


def brought(rel: str, old: Optional[Path], new: Path) -> list[str]:
    """
    What a patch put inside this shared file: "file|name" for each thing, or
    "file|*" for all of it when there was no such file before.

    Kept in the library, so that one mod's files are never taken for a sign that
    another mod, which happens to come with the same ones, is installed.
    """
    rel = rel.lower()
    talk = rel == "dialog.tlk"
    if not talk and not rel.endswith(_ARCHIVES) or not new.is_file():
        return []
    try:
        if old is None:
            return [f"{rel}|*"]
        if talk:
            return sorted(_text_id(t) for t in _long_texts(new) - _long_texts(old))
        had, has = _entries(old), _entries(new)
        return [f"{rel}|{name}" for name in has
                if sorted(s for _, s in has[name]) != sorted(s for _, s in had.get(name, []))]
    except (OSError, struct.error):
        return [f"{rel}|*"]


def explained_by(mods: list) -> set[str]:
    """Everything these library entries put in the game, as looks_installed wants it."""
    out: set[str] = set()
    for m in mods:
        for f in m.deployed_files:
            out.add(f.rel_path.lower())
            out.add(f.rel_path.lower() + "|*")
        out.update(b.rel_path.lower() for b in m.baked_files)
        if m.inside is None:    # an older version of the app did not keep track
            out.update(b.rel_path.lower() + "|*" for b in m.baked_files)
        else:
            out.update(m.inside)
    return out


class GameBefore:
    """What was in the game when a run began. Only names and sizes are read."""

    def __init__(self, game: Path):
        self.game = game
        self.loose: dict[str, int] = {}                     # path -> size
        self.inside: dict[str, dict[str, set[int]]] = {}    # archive -> name -> sizes
        self.texts = 0
        self._known_texts: Optional[set[bytes]] = None
        self._archive: tuple = ()       # the one read last: (path, date), entries
        for folder in ("Override", "Modules"):
            try:
                with os.scandir(resolve_ci(game, folder)) as it:
                    files = [e for e in it if e.is_file()]
            except OSError:
                continue
            for e in files:
                rel = f"{folder}/{e.name}".lower()
                self.loose[rel] = e.stat().st_size
                if folder == "Modules" and rel.endswith(_ARCHIVES):
                    try:
                        self.inside[rel] = {n: {size for _, size in at}
                                            for n, at in _entries(Path(e.path)).items()}
                    except (OSError, struct.error):
                        pass
        try:
            with open(resolve_ci(game, "dialog.tlk"), "rb") as f:
                head = f.read(20)
            if head[:4] == b"TLK ":
                self.texts = struct.unpack_from("<I", head, 12)[0]
        except (OSError, struct.error):
            pass

    def _read(self, item: str, size: Optional[int] = None) -> Optional[list[bytes]]:
        """The contents of "override/x.utc" or "modules/y.mod|x", None when it was not
        there. With a size, only what has that size (and had it before the run)."""
        rel, _, name = item.partition("|")
        path = resolve_ci(self.game, rel)
        if not name:
            if rel not in self.loose:
                return None
            return [path.read_bytes()] if size in (None, self.loose[rel]) else []
        had = self.inside.get(rel, {}).get(name)
        if had is None:
            return None
        if size is not None and size not in had:
            return []
        stamp = (rel, path.stat().st_mtime_ns)
        if not self._archive or self._archive[0] != stamp:
            self._archive = (stamp, _entries(path))
        out = []
        with open(path, "rb") as f:
            for offset, length in self._archive[1].get(name, []):
                if size in (None, length):
                    f.seek(offset)
                    out.append(f.read(length))
        return out

    def same(self, item: str, source: Path) -> Optional[bool]:
        """Whether this file of the mod is in the game. None: nothing of that name is."""
        found = self._read(item, source.stat().st_size)
        return None if found is None else bool(found) and source.read_bytes() in found

    def holds(self, item: str, names: set[bytes]) -> bool:
        """Whether all these names are written somewhere in this file."""
        found = [data.lower() for data in self._read(item) or []]
        return all(any(name in data for data in found) for name in names)

    def has_text(self, text: bytes) -> bool:
        if self._known_texts is None:
            # Patches only add to the end, so the first ones are what was there.
            self._known_texts = _long_texts(resolve_ci(self.game, "dialog.tlk"),
                                            self.texts) if self.texts else set()
        return text in self._known_texts


def _sections(text: str) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    at: list[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and "]" in line:
            at = out.setdefault(line[1:line.index("]")].strip().lower(), [])
        elif "=" in line and not line.startswith(";"):
            key, _, value = line.partition("=")
            at.append((key.strip(), value.strip()))
    return out


def _place(folder: str, name: str) -> str:
    """Where a file of a patch ends up, the way GameBefore names it."""
    folder = folder.replace("\\", "/").strip("/").lower() or "override"
    return (f"{folder}|{Path(name).stem.lower()}" if folder.endswith(_ARCHIVES)
            else f"{folder}/{name.lower()}")


def _is_name(value: str) -> bool:
    """A name the mod made up, not a number or something worked out while patching."""
    return (len(value) >= _LONG_NAME and any(c.isalpha() for c in value) and value.isascii()
            and not re.match(r"(?:strref|2damemory|high\(|\*{4})", value, re.I))


def _edits(ini: dict[str, list[tuple[str, str]]]) -> dict[str, set[bytes]]:
    """The names a patch writes into shared files: {place: names}."""
    out: dict[str, set[bytes]] = {}
    for _, table in ini.get("2dalist", []):
        for key, row in ini.get(table.lower(), []):
            if re.match(r"(?:add|copy)row\d", key, re.I):
                out.setdefault(_place("", table), set()).update(
                    value.lower().encode() for column, value in ini.get(row.lower(), [])
                    if _is_name(value) and not column.lower().startswith(
                        ("exclusivecolumn", "2damemory", "strref", "rowindex", "rowlabel",
                         "newrowlabel", "labelindex")))
    for _, name in ini.get("gfflist", []):
        fields = ini.get(name.lower(), [])
        special = {k.lower(): v for k, v in fields if k.startswith("!")}
        words: set[bytes] = set()
        todo, seen = list(fields), set()
        while todo:
            key, section = todo.pop()
            if not re.match(r"addfield\d", key, re.I) or section.lower() in seen:
                continue
            seen.add(section.lower())
            inner = ini.get(section.lower(), [])
            todo += inner
            about = {k.lower(): v for k, v in inner}
            if about.get("fieldtype", "").lower() in ("resref", "exostring") \
                    and _is_name(about.get("value", "")):
                words.add(about["value"].lower().encode())
        if words:
            target = special.get("!saveas") or special.get("!filename") or name
            out.setdefault(_place(special.get("!destination", ""), target), set()).update(words)
    return {place: names for place, names in out.items() if names}


def looks_installed(path: Optional[Path], before: GameBefore,
                    others: "frozenset[str] | set[str]" = frozenset()) -> Optional[bool]:
    """
    Whether this patch seems to be in the game already. None: it brings too little
    to tell. False as well for a patch that only copies files or changes values,
    because running that one again does no harm.

    `others` is what other mods in the library put there (see explained_by): no
    evidence for this one.
    """
    try:
        text = path.read_bytes().decode("utf-8", errors="replace") if path else ""
    except OSError:
        return None
    if not _ADDS.search(text):
        return False
    here, ini = path.parent, _sections(text)
    edits = _edits(ini)
    patched = {name.lower() for section in ("2dalist", "gfflist", "ssflist", "hacklist")
               for _, name in ini.get(section, [])}
    same = different = 0

    for key, folder in ini.get("installlist", []):
        whole = _place(folder, "x").rpartition("|")[0] or folder.replace("\\", "/").strip("/").lower()
        if not whole.endswith(_ARCHIVES) and whole not in ("override", "modules") \
                or f"{whole}|*" in others:
            continue
        for option, name in ini.get(key.lower(), []):
            source, place = resolve_ci(here, name), _place(folder, name)
            if option.startswith("!") or place in others:
                continue
            try:
                found = before.same(place, source)
            except (OSError, struct.error):
                continue        # not in the mod after all, or not readable
            if found is None:
                return False
            if found:
                same += 1
            elif name.lower() not in patched and Path(name).suffix.lower() not in _REPLACED_LATER:
                different += 1

    if ini.get("tlklist") and "dialog.tlk|*" not in others:
        try:
            for t in _long_texts(resolve_ci(here, "append.tlk")):
                if _text_id(t) not in others:
                    if not before.has_text(t):
                        return False
                    same += 1
        except (OSError, struct.error):
            pass

    try:
        if not all(before.holds(place, names) for place, names in edits.items()):
            return False
    except (OSError, struct.error):
        return None
    if same + different < _ENOUGH:
        return None
    return same >= _ENOUGH and same > different
