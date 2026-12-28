"""
Spot a patch that is in the game without the app knowing about it.

The library only knows what the app itself installed. A mod the player installed
by hand, or with a version of the app that kept no record of patches, would be
patched in a second time. Most patches also bring files of their own, and those
are looked for here: in the game's folders, inside its module archives, and as
texts in dialog.tlk.

This is strong evidence, not proof (two mods can share files), so the player is
asked. Only what was there before the run began counts: everything else was put
there by the app a moment ago.
"""
import os
import re
import struct
from pathlib import Path
from typing import Optional

from installer.detector import ini_section
from installer.pathcase import resolve_ci

_ARCHIVES = (".mod", ".erf", ".rim")
# How a patch adds something, rather than copying a file or changing a value.
_ADDS = re.compile(r"^[ \t]*(?:AddField|AddRow|CopyRow|AddColumn|StrRef)\d*[ \t]*=", re.M | re.I)
_LONG_TEXT = 40     # shorter ones ("Jedi Robe") are in the game already


def _entries(path: Path) -> dict[str, list[tuple[int, int]]]:
    """What a module archive holds: name without its type -> [(offset, size)]."""
    out: dict[str, list[tuple[int, int]]] = {}
    with open(path, "rb") as f:
        head = f.read(160)
        if head[:4] == b"RIM ":
            count, at = struct.unpack_from("<II", head, 12)
            f.seek(at)
            rows = [struct.unpack("<16sIIII", f.read(32)) for _ in range(count)]
            found = [(r[0], r[3], r[4]) for r in rows]
        else:
            count, _, keys, sizes = struct.unpack_from("<IIII", head, 16)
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
    out = []
    for i in range(min(count, limit) if limit is not None else count):
        offset, size = struct.unpack_from("<II", data, 20 + i * 40 + 28)
        out.append(data[start + offset:start + offset + size])
    return out


class GameBefore:
    """What was in the game when a run began. Only names and sizes are read."""

    def __init__(self, game: Path):
        self.game = game
        self.loose: dict[str, int] = {}                     # path -> size
        self.inside: dict[str, dict[str, set[int]]] = {}    # archive -> name -> sizes
        self.texts = 0
        self._long_texts: Optional[set[bytes]] = None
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

    def has_text(self, text: bytes) -> bool:
        if self._long_texts is None:
            # Patches only add to the end, so the first ones are what was there.
            self._long_texts = {t for t in _texts(resolve_ci(self.game, "dialog.tlk"), self.texts)
                                if len(t) >= _LONG_TEXT} if self.texts else set()
        return text in self._long_texts


def _values(text: str, section: str) -> list[str]:
    found = ini_section(text, section)
    return [v.strip() for v in re.findall(r"^[ \t]*[^;!=\s][^=\n]*=(.*)$", found.group(2), re.M)
            ] if found else []


def _pairs(text: str, section: str) -> list[tuple[str, str]]:
    found = ini_section(text, section)
    return [(k.strip(), v.strip()) for k, v in re.findall(
        r"^[ \t]*([^;!=\s][^=\n]*)=(.*)$", found.group(2), re.M)] if found else []


def looks_installed(ini: Optional[Path], before: GameBefore,
                    others: "frozenset[str] | set[str]" = frozenset()) -> Optional[bool]:
    """
    Whether this patch seems to be in the game already. None: it brings nothing
    that could tell. False as well for a patch that only copies files or changes
    values, because running that one again does no harm.

    `others` are paths other mods in the library put there: no evidence for this one.
    """
    try:
        text = ini.read_bytes().decode("utf-8", errors="replace") if ini else ""
    except OSError:
        return None
    if not _ADDS.search(text):
        return False
    here = ini.parent
    same = missing = different = 0

    for key, folder in _pairs(text, "InstallList"):
        folder = folder.replace("\\", "/").strip("/").lower()
        archive = folder.endswith(_ARCHIVES)
        if not archive and folder not in ("override", "modules"):
            continue
        entries: dict[str, list[tuple[int, int]]] = {}
        if archive and folder in before.inside:
            try:
                entries = _entries(resolve_ci(before.game, folder))
            except (OSError, struct.error):
                continue
        for name in _values(text, key):
            source = resolve_ci(here, name)
            rel = f"{folder}/{name.lower()}"
            if rel in others:
                continue
            try:
                size = source.stat().st_size
                if archive:
                    stem = Path(name).stem.lower()
                    old = before.inside.get(folder, {}).get(stem)
                    if not old:
                        missing += 1
                        continue
                    found = False
                    if size in old:
                        data = source.read_bytes()
                        with open(resolve_ci(before.game, folder), "rb") as f:
                            for offset, length in entries.get(stem, []):
                                f.seek(offset)
                                found = found or length == size and f.read(length) == data
                else:
                    if rel not in before.loose:
                        missing += 1
                        continue
                    found = (before.loose[rel] == size and
                             resolve_ci(before.game, rel).read_bytes() == source.read_bytes())
            except OSError:
                continue
            same, different = same + found, different + (not found)

    if _values(text, "TLKList"):
        try:
            for t in {t for t in _texts(resolve_ci(here, "append.tlk")) if len(t) >= _LONG_TEXT}:
                if before.has_text(t):
                    same += 1
                else:
                    missing += 1
        except (OSError, struct.error):
            pass

    if not same + missing + different:
        return None
    # A file that differs may have been replaced since, by a texture pack for
    # example, so on its own it says little either way.
    return same > missing and same * 4 >= same + missing + different
