"""
Make a patcher run all or nothing.

A patcher ADDS things to files the whole game shares: a line in a .2da table, a
person in an area. Run twice, it adds them twice, and the player meets two of the
same merchant. So before anything runs a patch again (another way of running the
patcher, or the player pressing Retry), what the failed run left behind has to go.

PatchGuard keeps a copy of the files a patch names before it runs, and can put
them back. It also fingerprints a patch, so one that is already in the game can
be recognised later (see mod_manager.applied_patches).
"""
import hashlib
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from installer import patch_presence
from installer.mod_manager import snapshot_targets
from installer.pathcase import resolve_ci

# Copying one of these again gives the same game. Everything else (tables, areas,
# dialogue, module archives) can be added to.
_COPIED_WHOLE = {
    ".tga", ".tpc", ".txi", ".dds", ".mdl", ".mdx", ".wav", ".mp3", ".lip", ".ncs", ".nss",
    ".bik", ".lyt", ".vis", ".ltr", ".wok", ".pwk", ".dwk", ".txt", ".rtf",
}
_FILE_RE = re.compile(r"[^\\/=\r\n\[\]\"|]+\.[a-z0-9]{2,4}\b", re.I)


def adds_to(rel_path: str) -> bool:
    """Whether patching this file twice could add something twice."""
    return Path(rel_path).suffix.lower() not in _COPIED_WHOLE


def fingerprint(ini: Optional[Path]) -> str:
    """The same for the same patch wherever it was unpacked, "" when unreadable."""
    try:
        data = ini.read_bytes() if ini else b""
    except OSError:
        return ""
    return hashlib.sha256(data).hexdigest() if data.strip() else ""


class PatchGuard:
    """What the game looked like before one patcher run."""

    def __init__(self, game: Path, ini: Optional[Path]):
        self._game = game
        self._before = snapshot_targets(game)
        self._store: Optional[Path] = None
        self._saved: dict[str, Path] = {}
        names = {"dialog.tlk"}
        try:
            text = ini.read_bytes().decode("utf-8", errors="replace") if ini else ""
            names |= {m.strip().lower() for m in _FILE_RE.findall(text)}
            # A script is listed as its source, and compiled into the game.
            names |= {n[:-4] + ".ncs" for n in names if n.endswith(".nss")}
        except OSError:
            pass
        try:
            for rel in self._before:
                if rel.rsplit("/", 1)[-1].lower() in names:
                    self._store = self._store or Path(tempfile.mkdtemp(prefix="kotor-patch-"))
                    copy = self._store / str(len(self._saved))
                    shutil.copy2(resolve_ci(game, rel), copy)
                    self._saved[rel] = copy
        except OSError:
            pass    # undo() says so when a file it needs is missing

    def changed(self) -> list[str]:
        """Files the run changed, added or removed."""
        now = snapshot_targets(self._game)
        return [rel for rel in {**self._before, **now} if self._before.get(rel) != now.get(rel)]

    def brought(self) -> list[str]:
        """What the run put inside files the whole game shares."""
        return [item for rel in self.changed()
                for item in patch_presence.brought(
                    rel, self._saved.get(rel), resolve_ci(self._game, rel))]

    def undo(self) -> bool:
        """Put the game back as it was. False when some of it could not be."""
        complete = True
        for rel in self.changed():
            target = resolve_ci(self._game, rel)
            try:
                if rel not in self._before:
                    target.unlink()
                elif rel in self._saved:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(self._saved[rel], target)
                else:
                    complete = False
            except OSError:
                complete = False
        return complete

    def close(self) -> None:
        if self._store:
            shutil.rmtree(self._store, ignore_errors=True)
            self._store, self._saved = None, {}
