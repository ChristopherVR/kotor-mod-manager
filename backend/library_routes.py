"""
Mod-manager (Library) API routes.

Wraps installer.mod_manager: list installed mods, enable/disable/uninstall,
compute conflicts, import an arbitrary local mod, and reorder load order.
Mounted in server.py via include_router(library_router).
"""

import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

import config as cfg
from backend.models import (
    BulkModRequest,
    ClearCacheRequest,
    ResolveConflictsRequest,
    ImportFolderRequest,
    ImportRequest,
    ReorderRequest,
    UninstallRequest,
    installed_mod_to_dict,
)
from installer import mod_manager
from installer.detector import InstallMethod
from installer.download_paths import download_folder_name
from installer.mod_ids import current_id, slugify

library_router = APIRouter(prefix="/api", tags=["library"])

# Set by server.py so we can resolve game paths + publish ws events.
_state = None


def bind_state(state) -> None:
    global _state
    _state = state


def _resolve(game: str = "KOTOR1", profile: str = "", override: Optional[str] = None):
    """
    Resolve a request to (scope, root_path, game_type).
    `scope` is the manifest key (profile id, or the game for the default profile).
    """
    if profile:
        prof = cfg.get_profile(profile)
        if prof:
            raw = override or prof.get("path", "")
            return profile, (Path(raw) if raw else None), prof.get("game", game)
    conf = cfg.load()
    key = "kotor1_path" if game == "KOTOR1" else "kotor2_path"
    raw = override or conf.get(key, "")
    return game, (Path(raw) if raw else None), game


def _publish(event: dict) -> None:
    if _state is not None:
        _state.hub.publish(event)


def _download_dir() -> Path:
    return cfg.download_dir()


def _source_folder(mod, download_dir: Optional[Path] = None) -> Optional[Path]:
    """Resolve the on-disk folder a library mod was installed from, if known.

    - import mods: source_ref is the archive/folder path the user imported.
    - build/deadlystream mods: the download folder under download_dir, named
      "<file_id>_<slug[:30]>" (see installer.pipeline).
    """
    if mod.source_type == "import":
        return Path(mod.source_ref) if mod.source_ref else None
    if not mod.source_ref:
        return None
    return (download_dir or _download_dir()) / download_folder_name(
        mod.source_ref, mod.source_slug or "")


def _build_entry(build_key: Optional[str], file_id: str) -> Optional[tuple[str, str]]:
    """(host, url) of a mod in a build list: the loaded one, else the cached one."""
    if not build_key:
        return None
    for m in (getattr(_state, "loaded_mods", {}) or {}).get(build_key, []):
        if m.file_id == file_id:
            return m.source_host, m.url
    try:
        import json
        with open(cfg.CONFIG_DIR / "cache" / "build_lists.json", encoding="utf-8") as f:
            entry = json.load(f).get(build_key, {}).get("data", [])
        for m in entry:
            if current_id(m.get("file_id", ""), m.get("name", "")) == file_id:
                return m.get("source_host", ""), m.get("url", "")
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _source_of(mod) -> tuple[str, str]:
    """Where an installed mod came from. Mods installed before the host was
    recorded are worked out: a numeric id is DeadlyStream, and a guide: id is
    looked up in its build list (empty when that is not available)."""
    if mod.source_host:
        return mod.source_host, mod.source_url
    if mod.source_type != "build" or not mod.source_ref:
        return "", ""
    if str(mod.source_ref).isdigit():
        return "deadlystream", ""
    return _build_entry(mod.build_key, mod.source_ref) or ("", "")


def _mod_dict(mod, conflict_count: int = 0, download_dir: Optional[Path] = None) -> dict:
    folder = _source_folder(mod, download_dir)
    exists = bool(folder and folder.exists())
    return installed_mod_to_dict(mod, conflict_count, source_exists=exists,
                                 source=_source_of(mod))


# ---------------------------------------------------------------------------
# Library listing
# ---------------------------------------------------------------------------

@library_router.get("/library")
def get_library(game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    scope, _root, game_type = _resolve(game, profile)
    manifest = mod_manager.load_manifest(scope)
    conflicts = mod_manager.compute_conflicts(scope)
    counts = mod_manager.conflict_counts_by_mod(conflicts)
    mods = sorted(manifest.mods, key=lambda m: m.load_order)
    dl = _download_dir()
    unmerge = mod_manager.unmergeable_duplicates(mods)
    out = []
    for m in mods:
        d = _mod_dict(m, counts.get(m.id, 0), dl)
        d["duplicate_unmergeable"] = m.id in unmerge
        out.append(d)
    return {"game": game_type, "profile": scope, "mods": out,
            "mergeable_duplicates": mod_manager.mergeable_count(mods)}


# Registered before /library/{mod_id}, which would otherwise match "baseline".
@library_router.get("/library/baseline")
def baseline_status(game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    """Whether a clean snapshot exists to reset back to."""
    scope, root, _gt = _resolve(game, profile)
    return {"has_baseline": mod_manager.has_baseline(scope, root),
            "game_path": str(root) if root else ""}


@library_router.get("/library/{mod_id}")
def get_library_mod(mod_id: str, game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    from dataclasses import asdict
    scope, _root, _gt = _resolve(game, profile)
    manifest = mod_manager.load_manifest(scope)
    mod = manifest.find(mod_id)
    if not mod:
        return JSONResponse(status_code=404, content={"ok": False, "error": "not_found"})
    d = _mod_dict(mod)
    d["deployed_files"] = [asdict(f) for f in mod.deployed_files]
    d["baked_files"] = [asdict(f) for f in mod.baked_files]
    return d


@library_router.post("/library/{mod_id}/open-folder")
def open_mod_folder(mod_id: str, game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    """Open the folder a mod was installed from in the OS file manager."""
    from backend.fsutil import reveal_path
    scope, _root, _gt = _resolve(game, profile)
    manifest = mod_manager.load_manifest(scope)
    mod = manifest.find(mod_id)
    if not mod:
        return JSONResponse(status_code=404, content={"ok": False, "error": "not_found"})
    folder = _source_folder(mod)
    if not folder or not folder.exists():
        return JSONResponse(status_code=404, content={"ok": False, "error": "source_unavailable"})
    select = folder.is_file()
    if not reveal_path(folder, select=select):
        return JSONResponse(status_code=500, content={"ok": False, "error": "open_failed"})
    return {"ok": True, "path": str(folder)}


# ---------------------------------------------------------------------------
# Enable / disable / uninstall
# ---------------------------------------------------------------------------

def _warn(message: str) -> None:
    _publish({"type": "log", "message": message, "tag": "warning"})


def _guard_not_running():
    if _state and _state.pipeline and _state.pipeline.is_running:
        return JSONResponse(status_code=409, content={"ok": False, "error": "install_running"})
    return None


def _clear_duplicate_textures(root: Path) -> None:
    """
    Remove .tga/.tpc pairs from Override after mods are switched on or off.

    Enabling a mod puts its textures back next to ones from other mods, and a
    pair of the same name in two formats can crash the game. The installer does
    the same sweep at the end of every install.
    """
    from installer import texture_dedupe
    from installer.pathcase import resolve_ci
    try:
        result = texture_dedupe.dedupe(resolve_ci(root, "Override"))
    except OSError as e:
        _publish({"type": "log", "message": f"Could not check for duplicate textures: {e}",
                  "tag": "warning"})
        return
    if result.removed:
        _publish({"type": "log", "tag": "muted",
                  "message": f"Removed {len(result.removed)} duplicate texture file(s) "
                             "that could crash the game."})
    if result.failed:
        _publish({"type": "log", "tag": "warning",
                  "message": f"{len(result.failed)} duplicate texture file(s) could not be "
                             "removed. Check that the game's Override folder is not read-only."})


def _toggle(mod_id: str, game: str, profile: str, action: str):
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, _gt = _resolve(game, profile)
    if not root or not root.exists():
        return JSONResponse(status_code=400, content={"ok": False, "error": "game_path_required"})
    try:
        fn = mod_manager.enable if action == "enable" else mod_manager.disable
        mod = fn(scope, root, mod_id, on_log=_warn)
    except mod_manager.ModNotToggleableError as e:
        return JSONResponse(status_code=409, content={"ok": False, "error": "not_toggleable", "message": str(e)})
    except mod_manager.ModManagerError as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})
    _clear_duplicate_textures(root)
    conflicts = mod_manager.compute_conflicts(scope)
    counts = mod_manager.conflict_counts_by_mod(conflicts)
    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, "mod": _mod_dict(mod, counts.get(mod.id, 0)), "conflicts": conflicts}


# NOTE: these must be declared before the "/library/{mod_id}/..." routes.
# FastAPI matches in declaration order, so with the parameterised route
# first, a request to /library/bulk/uninstall binds mod_id="bulk" and
# fails with "Mod bulk not found" instead of reaching this handler.
@library_router.get("/cache")
def get_cache(game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    """What the downloaded-mod cache currently holds."""
    scope, _root, _gt = _resolve(game, profile)
    return mod_manager.cache_stats(_download_dir(), in_use_refs=mod_manager.cache_refs(scope))


@library_router.post("/cache/open")
def open_cache(name: str = Query(""), game: str = Query("KOTOR1"),
               profile: str = Query("")) -> dict:
    """
    Open the downloads folder in the file manager.

    name selects one cached mod's folder; without it the downloads root opens.
    Useful for the mods the app cannot fetch itself - a player can drop the
    archive straight into the right folder and the installer will pick it up.
    """
    from backend.fsutil import reveal_path
    base = _download_dir()
    target = base
    if name:
        # Never let a name walk out of the downloads folder.
        candidate = (base / name).resolve()
        try:
            if candidate.is_relative_to(base.resolve()) and candidate.is_dir():
                target = candidate
        except (OSError, ValueError):
            pass
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return JSONResponse(status_code=404,
                            content={"ok": False, "error": "download_unavailable"})
    if not reveal_path(target):
        return JSONResponse(status_code=500,
                            content={"ok": False, "error": "open_failed"})
    return {"ok": True, "path": str(target)}


@library_router.post("/cache/clear")
def clear_cache(req: ClearCacheRequest, game: str = Query("KOTOR1"),
                profile: str = Query("")) -> dict:
    """
    Delete cached downloads.

    keep_installed spares the archives belonging to mods that are still
    installed, so a later repair or reinstall does not have to fetch them again.
    """
    busy = _guard_not_running()
    if busy:
        return busy
    scope, _root, _gt = _resolve(game, profile)
    keep = mod_manager.cache_refs(scope) if req.keep_installed else set()

    _publish({"type": "log", "message": "Clearing cached downloads…",
              "tag": "info"})
    result = mod_manager.clear_cache(
        _download_dir(), keep_refs=keep, names=req.names or None,
        on_log=lambda m: _publish({"type": "log", "message": m, "tag": "muted"}))
    mb = result["freed_bytes"] / (1024 * 1024)
    _publish({"type": "log",
              "message": f"Removed {len(result['removed'])} cached download(s), "
                         f"freeing {mb:.0f} MB.",
              "tag": "success" if result["removed"] else "muted"})
    return {"ok": True, **result}


@library_router.post("/library/baseline/capture")
def baseline_capture(game: str = Query("KOTOR1"), profile: str = Query(""),
                     force: bool = Query(False)) -> dict:
    """
    Record the game's clean state so it can be restored later.

    Only meaningful on an unmodded install: capturing over a modded one would
    save the mods as the "clean" reference, so an existing snapshot is never
    replaced unless explicitly forced.
    """
    scope, root, _gt = _resolve(game, profile)
    if not root or not root.exists():
        return JSONResponse(status_code=400,
                            content={"ok": False, "error": "game_path_required"})
    return mod_manager.capture_baseline(scope, root, force=force)


@library_router.post("/library/baseline/reset")
def baseline_reset(game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    """
    Put the game back to its clean snapshot and empty the library.

    This is the only reliable undo for a build full of patcher mods, which
    rewrite shared game files in place and so cannot be removed one at a time.
    """
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, _gt = _resolve(game, profile)
    if not root or not root.exists():
        return JSONResponse(status_code=400,
                            content={"ok": False, "error": "game_path_required"})

    _publish({"type": "log", "message": "Resetting the game to its clean state…",
              "tag": "info"})
    try:
        result = mod_manager.reset_to_vanilla(
            scope, root,
            on_log=lambda m: _publish({"type": "log", "message": m, "tag": "muted"}))
    except mod_manager.ModManagerError as e:
        _publish({"type": "log", "message": str(e), "tag": "error"})
        return JSONResponse(status_code=409,
                            content={"ok": False, "error": "no_baseline",
                                     "message": str(e)})
    _publish({"type": "log",
              "message": f"Game reset. Removed {result['override_removed']} "
                         f"Override file(s) and {result['modules_removed']} module(s).",
              "tag": "success"})
    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, **result}


@library_router.post("/library/bulk/uninstall")
def bulk_uninstall(req: BulkModRequest,
                   game: str = Query("KOTOR1"),
                   profile: str = Query("")) -> dict:
    """
    Uninstall many mods in one go.

    Removing a 178-mod build one dialog at a time is not realistic, so this
    takes a list. Each mod is attempted independently: one that cannot be
    removed (a patcher mod with no backup, unless force is set) is reported in
    `failed` and the rest still come out.
    """
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, _gt = _resolve(game, profile)
    if not root or not root.exists():
        return JSONResponse(status_code=400,
                            content={"ok": False, "error": "game_path_required"})

    manifest = mod_manager.load_manifest(scope)
    names = {m.id: m.name for m in manifest.mods}
    removed, failed = [], []
    # Reverse load order: later mods overwrote earlier ones, so undoing them
    # last-first restores the files the earlier mods had displaced.
    order = {m.id: m.load_order for m in manifest.mods}
    targets = sorted(set(req.mod_ids or []),
                     key=lambda i: order.get(i, 0), reverse=True)
    total = len(targets)
    # Removing a large build takes a while, so report each mod as it goes
    # rather than leaving the window silent until the whole batch finishes.
    _publish({"type": "log",
              "message": f"Uninstalling {total} mod(s)…", "tag": "info"})
    for i, mod_id in enumerate(targets, 1):
        name = names.get(mod_id, mod_id)
        # Two channels on purpose: the log line is the permanent record on the
        # Activity tab, the progress event drives the live counter on whatever
        # screen the player is actually looking at.
        _publish({"type": "library", "event": "bulk_progress", "action": "uninstall",
                  "current": i, "total": total, "mod": name})
        _publish({"type": "log",
                  "message": f"[{i}/{total}] Removing {name}…", "tag": "muted"})
        try:
            mod_manager.uninstall(scope, root, mod_id, force=req.force, on_log=_warn,
                                  also_removing=frozenset(targets[i:]))
            removed.append(name)
        except mod_manager.ModManagerError as e:
            failed.append({"mod": name, "reason": str(e)[:160]})
            _publish({"type": "log",
                      "message": f"Could not remove {name}: {str(e)[:120]}",
                      "tag": "warning"})
        except Exception as e:
            failed.append({"mod": name, "reason": str(e)[:160]})
            _publish({"type": "log",
                      "message": f"Could not remove {name}: {str(e)[:120]}",
                      "tag": "warning"})
    _publish({"type": "library", "event": "bulk_progress", "action": "uninstall",
              "current": total, "total": total, "mod": "", "done": True})
    _publish({"type": "log",
              "message": f"Removed {len(removed)} of {total} mod(s).",
              "tag": "success" if removed else "warning"})

    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, "removed": removed, "failed": failed,
            "requested": len(set(req.mod_ids or []))}


@library_router.post("/library/dedupe")
def dedupe_library(game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    """Merge mods listed more than once into a single entry. Game files are
    not touched, so this is safe while the game is closed or open."""
    scope, _root, _gt = _resolve(game, profile)
    result = mod_manager.dedupe(scope)
    if result["removed"]:
        _publish({"type": "log",
                  "message": f"Merged {result['removed']} duplicate entr"
                             f"{'y' if result['removed'] == 1 else 'ies'} "
                             f"across {len(result['mods'])} mod(s).",
                  "tag": "success"})
        _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, **result}


@library_router.post("/library/bulk/toggle")
def bulk_toggle(req: BulkModRequest, action: str = Query("disable"),
                game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    """Enable or disable many mods at once."""
    busy = _guard_not_running()
    if busy:
        return busy
    if action not in ("enable", "disable"):
        raise HTTPException(status_code=400, detail="action must be enable or disable")
    scope, root, _gt = _resolve(game, profile)
    if not root or not root.exists():
        return JSONResponse(status_code=400,
                            content={"ok": False, "error": "game_path_required"})

    manifest = mod_manager.load_manifest(scope)
    names = {m.id: m.name for m in manifest.mods}
    fn = mod_manager.enable if action == "enable" else mod_manager.disable
    changed, failed = [], []
    # Oldest first when switching on, newest first when switching off, so the file
    # left in the game is always the one the install order asks for.
    order = {m.id: m.load_order for m in manifest.mods}
    targets = sorted(set(req.mod_ids or []), key=lambda i: order.get(i, 0),
                     reverse=action == "disable")
    total = len(targets)
    _publish({"type": "log",
              "message": f"{action.capitalize()[:-1]}ing {total} mod(s)…",
              "tag": "info"})
    for i, mod_id in enumerate(targets, 1):
        name = names.get(mod_id, mod_id)
        try:
            fn(scope, root, mod_id, on_log=_warn)
            changed.append(name)
            _publish({"type": "library", "event": "bulk_progress", "action": action,
                      "current": i, "total": total, "mod": name})
            if total > 20 and i % 10 == 0:
                _publish({"type": "log",
                          "message": f"[{i}/{total}] {action}d so far…",
                          "tag": "muted"})
        except mod_manager.ModManagerError as e:
            failed.append({"mod": name, "reason": str(e)[:160]})
    if changed:
        _clear_duplicate_textures(root)
    _publish({"type": "library", "event": "bulk_progress", "action": action,
              "current": total, "total": total, "mod": "", "done": True})
    _publish({"type": "log",
              "message": f"{action.capitalize()}d {len(changed)} of {total} mod(s)."
                         + (f" {len(failed)} could not be changed." if failed else ""),
              "tag": "success" if changed else "warning"})

    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, "action": action, "changed": changed, "failed": failed}


@library_router.post("/library/{mod_id}/enable")
def enable_mod(mod_id: str, game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    return _toggle(mod_id, game, profile, "enable")


@library_router.post("/library/{mod_id}/disable")
def disable_mod(mod_id: str, game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    return _toggle(mod_id, game, profile, "disable")


@library_router.post("/library/{mod_id}/uninstall")
def uninstall_mod(mod_id: str, req: UninstallRequest,
                  game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, _gt = _resolve(game, profile)
    if not root or not root.exists():
        return JSONResponse(status_code=400, content={"ok": False, "error": "game_path_required"})
    try:
        mod_manager.uninstall(scope, root, mod_id, force=req.force, on_log=_warn)
    except mod_manager.ModManagerError as e:
        return JSONResponse(status_code=409, content={"ok": False, "error": "baked_no_backup", "message": str(e)})
    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True}


@library_router.post("/library/reorder")
def reorder_mods(req: ReorderRequest, profile: str = Query("")) -> dict:
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, _gt = _resolve(req.game, profile)
    manifest = mod_manager.reorder(scope, req.ordered_ids,
                                   root if root and root.exists() else None)
    conflicts = mod_manager.compute_conflicts(scope)
    counts = mod_manager.conflict_counts_by_mod(conflicts)
    mods = sorted(manifest.mods, key=lambda m: m.load_order)
    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, "mods": [_mod_dict(m, counts.get(m.id, 0)) for m in mods], "conflicts": conflicts}


# ---------------------------------------------------------------------------
# Conflicts
# ---------------------------------------------------------------------------

@library_router.get("/conflicts")
def get_conflicts(game: str = Query("KOTOR1"), profile: str = Query("")) -> dict:
    scope, _root, _gt = _resolve(game, profile)
    return {"conflicts": mod_manager.compute_conflicts(scope)}


@library_router.post("/conflicts/resolve")
def resolve_conflicts(req: ResolveConflictsRequest,
                      game: str = Query("KOTOR1"),
                      profile: str = Query("")) -> dict:
    """
    Apply one action to many conflicts at once.

    A completed build reports hundreds of intentional file overlaps, so the list
    is only usable if it can be cleared in bulk. Pass ids explicitly, or set
    all_of_severity to sweep everything at one level (typically "info").
    """
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, _gt = _resolve(game, profile)

    ids = list(req.conflict_ids or [])
    if req.all_of_severity:
        ids += [c["id"] for c in mod_manager.compute_conflicts(scope)
                if c["severity"] == req.all_of_severity]
    if not ids:
        return {"ok": True, "action": req.action, "requested": 0,
                "disabled": [], "skipped": [], "dismissed": 0}

    try:
        result = mod_manager.resolve_conflicts(
            scope, sorted(set(ids)), req.action, game_path=root)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    _publish({"type": "library", "event": "changed", "profile": scope})
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# Import arbitrary local mods (a single archive/folder, or a folder of archives)
# ---------------------------------------------------------------------------

_ARCHIVE_EXTS = (".zip", ".7z", ".rar", ".7zip")


def _import_job(game_type: str, src: Path, name: str = "", option_hint: str = ""):
    """A file or folder of the player's, as a mod the installer can take."""
    from scraper.build_scraper import BuildMod
    name = name or (src.name if src.is_dir() else src.stem)
    slug = slugify(name)
    return BuildMod(
        install_order=1, file_id=f"local:{slug or 'mod'}", slug=slug, name=name, url=str(src),
        game=game_type, section="", category="", note="", option_hint=option_hint,
        install_method_hint="", build_key="", source_host="local")


def _start_import(scope: str, root: Path, game_type: str, jobs: list, unattended: bool,
                  on_finished, unpacked: "tuple | None" = None) -> None:
    """
    Install the player's own files the same way as a build.

    Going through the pipeline gives them its checks and its record keeping, and
    means nothing else can change the game at the same time. unpacked: (folder,
    plan) of a single job that was examined already.
    """
    from installer import screen_size
    from installer.pipeline import ModStatus, Pipeline

    def on_status(file_id: str, st, detail: str) -> None:
        _publish({"type": "status", "file_id": file_id, "status": st.name,
                  "status_label": st.value, "detail": detail})

    conf = cfg.load()
    pipeline = Pipeline(
        mods=jobs, game_path=root, download_dir=_download_dir(),
        client=getattr(_state, "client", None), on_status=on_status,
        on_log=lambda m, tag: _publish({"type": "log", "message": m, "tag": tag}),
        on_manual=lambda file_id, name, folder, readme: _publish({
            "type": "manual", "file_id": file_id, "name": name, "folder": folder,
            "readme": readme[:4000]}),
        on_confirm=lambda rid, title, body, options: _publish({
            "type": "confirm", "id": rid, "title": title, "body": body, "options": options}),
        auto_unattended=unattended, game_key=scope, game_type=game_type,
        language=conf.get("language", "en"),
        screen_resolution=screen_size.choose(conf.get("preferred_resolution", "")))
    if unpacked:
        pm = pipeline.mods[0]
        pm.extracted_paths, pm.plans, pm.unpacked = [unpacked[0]], [unpacked[1]], True
    if _state is not None:
        _state.pipeline = pipeline
    pipeline.start()
    _publish({"type": "pipeline", "event": "started", "build_key": "", "total": len(jobs)})

    def watch() -> None:
        pipeline._thread.join()
        statuses = [pm.status for pm in pipeline.mods]
        _publish({"type": "pipeline", "event": "finished", "total": len(statuses),
                  "done": sum(s in (ModStatus.DONE, ModStatus.SKIPPED) for s in statuses),
                  "errors": statuses.count(ModStatus.ERROR),
                  "manual": statuses.count(ModStatus.MANUAL)})
        for pm in pipeline.mods:
            if pm.status == ModStatus.DONE:
                rec = next((m for m in mod_manager.load_manifest(scope).mods
                            if m.source_ref == pm.build_mod.url), None)
                _publish({"type": "library", "event": "imported", "profile": scope,
                          "mod": installed_mod_to_dict(rec) if rec else None})
            elif pm.status == ModStatus.ERROR:
                _publish({"type": "library", "event": "import_failed", "error": pm.error})
        on_finished(pipeline)

    threading.Thread(target=watch, name="import-watch", daemon=True).start()


@library_router.post("/library/import")
def import_mod(req: ImportRequest) -> dict:
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, game_type = _resolve(req.game, req.profile, req.game_path)
    if not root or not root.exists():
        return JSONResponse(status_code=400, content={"ok": False, "error": "game_path_required", "game": req.game})

    src = Path(req.path)
    if not src.exists():
        return JSONResponse(status_code=400, content={"ok": False, "error": "path_not_found"})

    job = _import_job(game_type, src, req.name or "", req.option_hint)
    # Detect synchronously so the client learns the method (and manual case) up front.
    try:
        extracted, plan = mod_manager.detect_import(
            src, _download_dir() / download_folder_name(job.file_id, job.slug) / src.stem)
    except Exception as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": f"detect_failed: {e}"})
    if plan.method == InstallMethod.MANUAL:
        return {"ok": False, "error": "manual",
                "readme": plan.readme_text[:4000], "mod_root": str(plan.mod_root)}

    # Unpacking can take a while, and an install may have been started meanwhile.
    busy = _guard_not_running()
    if busy:
        return busy
    _start_import(scope, root, game_type, [job], req.unattended, lambda _pl: None,
                  (extracted, plan))
    return JSONResponse(status_code=202, content={"ok": True, "detected_method": plan.method.name})


@library_router.post("/library/import-folder")
def import_folder(req: ImportFolderRequest) -> dict:
    """Batch-import every mod archive in a folder (drag-and-drop a folder of zips)."""
    busy = _guard_not_running()
    if busy:
        return busy
    scope, root, game_type = _resolve(req.game, req.profile, req.game_path)
    if not root or not root.exists():
        return JSONResponse(status_code=400, content={"ok": False, "error": "game_path_required", "game": req.game})

    folder = Path(req.path)
    if not folder.exists() or not folder.is_dir():
        return JSONResponse(status_code=400, content={"ok": False, "error": "not_a_folder"})

    archives = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in _ARCHIVE_EXTS
    )
    if not archives:
        return JSONResponse(status_code=400, content={"ok": False, "error": "no_archives_found"})

    from installer.pipeline import ModStatus
    from scraper.build_scraper import _make_ids_unique
    jobs = [_import_job(game_type, arc) for arc in archives]
    for i, job in enumerate(jobs, 1):
        job.install_order = i
    _make_ids_unique(jobs)

    def finished(pipeline) -> None:
        done = sum(pm.status == ModStatus.DONE for pm in pipeline.mods)
        _publish({"type": "library", "event": "import_folder_done", "profile": scope,
                  "count": done})

    _publish({"type": "log", "message": f"Importing {len(jobs)} mod(s) from {folder.name}...",
              "tag": "info"})
    _start_import(scope, root, game_type, jobs, req.unattended, finished)
    return JSONResponse(status_code=202, content={"ok": True, "count": len(archives)})
