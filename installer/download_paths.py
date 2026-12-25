"""Shared Windows-safe folder names for downloaded build mods."""

import hashlib
import re
from pathlib import Path
from urllib.parse import quote

from installer.mod_ids import is_position_id


def download_folder_name(file_id: str, slug: str = "") -> str:
    """Keep logical IDs intact while encoding characters Windows rejects.

    External hosts use IDs such as ``guide:9``. Percent-encoding avoids both
    invalid paths and collisions with otherwise-valid IDs such as ``guide-9``.
    Existing numeric DeadlyStream IDs keep their original folder names.
    """
    if file_id.startswith("guide:") and not is_position_id(file_id):
        # The id is the mod's name already. Kept short: mods nest deep folders, and
        # Windows limits the whole path. The hash tells long names apart.
        name = file_id[len("guide:"):]
        short = re.sub(r"[^\w-]+", "_", name[:32]).rstrip("-_")
        return f"guide_{short}-{hashlib.sha1(name.encode()).hexdigest()[:6]}"
    reference = quote(file_id, safe="")
    safe_slug = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", slug[:30]).rstrip(" .")
    return f"{reference}_{safe_slug}"


def adopt_old_folder(download_dir: Path, file_id: str, slug: str) -> None:
    """
    Keep using what an older version downloaded for this mod.

    Mods that are not on DeadlyStream used to have their guide position in the
    folder name. Without this the app would fetch them all again, some of them
    many gigabytes.
    """
    if not file_id.startswith("guide:") or is_position_id(file_id) or not slug:
        return
    target = download_dir / download_folder_name(file_id, slug)
    if target.exists():
        return
    old = re.compile(r"guide%3A\d+_" + re.escape(
        download_folder_name("0", slug).partition("_")[2]))
    try:
        found = [d for d in download_dir.iterdir() if d.is_dir() and old.fullmatch(d.name)]
        if found:
            max(found, key=lambda d: d.stat().st_mtime).rename(target)
    except OSError:
        pass
