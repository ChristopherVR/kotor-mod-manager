"""
Mod installation pipeline: parallel downloads, sequential installs.
For each mod in build order: download (up to 3 at once) → extract → detect → install.

- Up to 3 mods download concurrently; extraction and install stay sequential so
  patchers never clobber each other.
- Multi-file submissions are downloaded and installed in order.
- TSLPatcher mods go through the strategy cascade (headless HoloPatcher shim →
  Win32 automation → pywinauto → manual GUI) so almost nothing needs a click.
- Install-phase progress is reported so the UI can show live status.
"""
import copy
import heapq
import json
import re
import shutil
import threading
import time
import zipfile
from urllib.parse import unquote
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from installer.build_directives import _COMPAT_TOKENS, _path_matches, match_option_index
from installer.detector import (InstallMethod, InstallPlan, ModFileMapping,
                                _collect_loose_files, detect, find_tslpatchdata,
                                _rel_parts, folder_choices, use_folder)
from installer.extractor import ExtractionError, extract
from installer.download_paths import adopt_old_folder, download_folder_name
from installer.installer import InstallError, install
from installer import (build_overrides, cleanlist, mod_matching, patch_guard, patch_options,
                       patch_presence, texture_dedupe)
from installer.pathcase import CaseResolver, lowercase_names, resolve_ci, rglob_ci
from installer.patcher_strategy import run_tslpatcher_cascade
from installer.runner import PatcherCancelled, PatcherError, run_holopatcher
from scraper.build_scraper import BuildMod
from scraper.deadlystream import DeadlyStreamClient, DownloadError
from scraper.variants import families, one_per_family, with_versions


def _dedupe_keep_order(seq: list) -> list:
    out: list = []
    seen: set = set()
    for s in seq:
        k = str(s).lower().strip()
        if k and k not in seen:
            seen.add(k)
            out.append(s)
    return out


def _unique(names: list[str]) -> list[str]:
    """Tell equal labels apart, so an answer always points at one option."""
    out: list[str] = []
    for n in names:
        i, label = 2, n
        while label in out:
            label, i = f"{n} ({i})", i + 1
        out.append(label)
    return out


class ModStatus(Enum):
    PENDING          = "Pending"
    DOWNLOADING      = "Downloading"
    EXTRACTING       = "Extracting"
    READY            = "Ready"
    INSTALLING       = "Installing"
    WAITING_PATCHER  = "Waiting for patcher..."
    DONE             = "Done"
    SKIPPED          = "Skipped"
    MANUAL           = "Manual install needed"
    ERROR            = "Error"


# Downloads run side by side across sites, each with its own limit. Nexus is
# one at a time because a free account needs a click per mod; MEGA and Google
# Drive ration bandwidth per connection.
_HOST_LIMITS = {"deadlystream": 3, "nexus": 1, "mega": 1, "googledrive": 1,
                "github": 2, "direct": 2, "local": 2}
_DEFAULT_HOST_LIMIT = 1
# How long one "Mod manager download" click is waited for before giving up.
_NXM_CLICK_TIMEOUT = 900
# How long a mod the app cannot download waits for the player to add its file.
_DROP_WAIT_SECONDS = 900
_DROP_POLL_SECONDS = 1.0
# When DeadlyStream keeps refusing a mod, the whole mod is tried again after these
# pauses (seconds) before it is reported as failed.
_MOD_RETRY_WAITS = (45, 90)
# A file counts as finished once its size has not changed for this long.
_DROP_SETTLE_SECONDS = 2.5
_DROP_ARCHIVES = (".zip", ".7z", ".rar")
# One worker per download that can run at once, plus spares for the sites that
# fall back to the default limit. Downloads are not held back while earlier mods
# wait (a Nexus click, say): installs run in build order, but every other download
# carries on, and the archives stay on disk either way.
_DOWNLOAD_WORKERS = sum(_HOST_LIMITS.values()) + 2 * _DEFAULT_HOST_LIMIT


# Mods unpacked while earlier ones install, and how far ahead that may get.
_UNPACK_WORKERS = 2
_UNPACK_AHEAD = 6
# Free space to leave on a drive, on top of what a mod itself needs.
_SPACE_MARGIN = 200 * 1024 * 1024
# Movie packs whose files are chosen by asking (installer/cutscene_options.py).
_CUTSCENE_IDS = ("2380", "2503")
# The folders of Mobile TSLRCM ("mods_german") for the languages of the app.
_MOBILE_LANGUAGES = {"de": "german", "es": "spanish"}
_TEXTURES = {".tga", ".tpc", ".dds", ".txi"}
_ARCHIVE_SUFFIXES = {".zip", ".rar", ".7z", ".exe"}


def _check_space(folder: Path, need: int, name: str) -> None:
    """Stop before a drive fills up: a file cut short can crash the game later."""
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    if free < need + _SPACE_MARGIN:
        raise InstallError(
            f"Not enough free space on {folder.anchor or folder} for {name}: it needs about "
            f"{(need + _SPACE_MARGIN) / 1024 ** 3:.1f} GB and {free / 1024 ** 3:.1f} GB is free. "
            f"Free up some space, then press Install again.")


# This many Override files the app knows nothing of: mods were installed another way.
# The game itself comes with few or none.
_MODDED_BY_HAND = 25


def _library_ref(mod: BuildMod) -> str:
    """How the library knows a mod: by its id, or by the file the player added."""
    return mod.url if mod.source_host == "local" else mod.file_id


def _unpacked_size(archive: Path) -> int:
    """Exact for a .zip. Other kinds are at least as big as the archive."""
    try:
        if archive.suffix.lower() == ".zip":
            with zipfile.ZipFile(archive) as z:
                return sum(i.file_size for i in z.infolist())
        return archive.stat().st_size
    except (OSError, zipfile.BadZipFile):
        return 0


def _download_host(pm) -> str:
    return getattr(pm.build_mod, "source_host", "") or "deadlystream"


class ManualInstallRequired(Exception):
    """
    Raised when a mod can only be installed by hand (no recognised auto-install
    method). Not a failure - it carries the extracted folder and any readme so
    the UI can guide the player through finishing it.
    """
    def __init__(self, mod_root: Path, readme: str = ""):
        self.mod_root = mod_root
        self.readme = readme
        super().__init__(f"Manual install required: {mod_root}")


@dataclass
class PipelineMod:
    build_mod: BuildMod
    status: ModStatus = ModStatus.PENDING
    archive_paths: list[Path] = field(default_factory=list)
    extracted_paths: list[Path] = field(default_factory=list)
    plans: list[InstallPlan] = field(default_factory=list)
    error: str = ""
    download_progress: float = 0.0   # 0.0–1.0
    download_kb: int = 0
    download_total_kb: int = 0
    strategy_used: str = ""
    # Files to leave out because of the player's other mods.
    extra_except: list[str] = field(default_factory=list)
    # Other mods' textures to take out, because this mod has them in another format.
    replaces: list[str] = field(default_factory=list)
    # Patcher options to run instead of the guide's usual ones, or None.
    run_options: Optional[list[str]] = None
    # The patcher options that were run, by name. None until it is installed.
    options_run: Optional[list[str]] = None
    # The patches run for the part being installed, for the library.
    patches: list[dict] = field(default_factory=list)
    inside: list[str] = field(default_factory=list)
    # Unpacked and examined, but not installed yet. What went wrong is kept, and
    # the log lines too, so both appear at the mod's own turn.
    unpacked: bool = False
    unpack_error: str = ""
    unpack_log: list[tuple[str, str]] = field(default_factory=list)

    # Back-compat single-value accessors
    @property
    def archive_path(self) -> Optional[Path]:
        return self.archive_paths[0] if self.archive_paths else None

    @property
    def extracted_path(self) -> Optional[Path]:
        return self.extracted_paths[0] if self.extracted_paths else None

    @property
    def plan(self) -> Optional[InstallPlan]:
        return self.plans[0] if self.plans else None


# Callbacks
StatusCallback   = Callable[[str, ModStatus, str], None]  # (file_id, status, detail)
LogCallback      = Callable[[str, str], None]              # (message, tag)
ProgressCB       = Callable[[str, float, int, int], None]  # (file_id, pct, kb, total_kb)
InstallProgressCB = Callable[[str, float, str], None]      # (file_id, pct, label)
ManualCB         = Callable[[str, str, str, str], None]     # (file_id, name, folder, readme)
ConfirmCB        = Callable[[str, str, str, list], None]    # (request_id, title, body, options)


class _UnpackAhead:
    """
    Unpacks downloaded mods while earlier ones install, nearest turn first.

    Unpacking only touches the downloads folder, so it can overlap an install;
    the installs themselves stay strictly one after another.
    """

    def __init__(self, unpack: Callable[["PipelineMod"], None], pause: threading.Event):
        self._unpack = unpack
        self._pause = pause
        self._cond = threading.Condition()
        self._queue: list = []
        self._claimed: dict[int, threading.Event] = {}
        self._waiting = 0       # unpacked, or being unpacked, and not installed yet
        self._closed = False
        self._threads = [threading.Thread(target=self._work, name=f"mod-unpack-{i}", daemon=True)
                         for i in range(_UNPACK_WORKERS)]
        for t in self._threads:
            t.start()

    def add(self, turn: int, pm: "PipelineMod") -> None:
        with self._cond:
            heapq.heappush(self._queue, (turn, id(pm), pm))
            self._cond.notify()

    def finish(self, pm: "PipelineMod") -> None:
        """Return once pm is unpacked, doing it here if no worker has begun."""
        with self._cond:
            done = self._claimed.get(id(pm))
            if done is None:
                self._claimed[id(pm)] = threading.Event()
        if done is None:
            if not pm.unpacked:
                self._unpack(pm)
            return
        done.wait()
        with self._cond:
            self._waiting -= 1
            self._cond.notify()

    def _work(self) -> None:
        while True:
            while not self._pause.wait(0.25):
                if self._closed:
                    return
            with self._cond:
                while not self._closed and (not self._queue or self._waiting >= _UNPACK_AHEAD):
                    self._cond.wait()
                if self._closed:
                    return
                _turn, key, pm = heapq.heappop(self._queue)
                if key in self._claimed:
                    continue
                done = self._claimed[key] = threading.Event()
                self._waiting += 1
            try:
                self._unpack(pm)
            finally:
                done.set()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        for t in self._threads:
            t.join()


class Pipeline:
    def __init__(
        self,
        mods: list[BuildMod],
        game_path: Path,
        download_dir: Path,
        client: DeadlyStreamClient,
        on_status: Optional[StatusCallback] = None,
        on_log: Optional[LogCallback] = None,
        on_progress: Optional[ProgressCB] = None,
        on_install_progress: Optional[InstallProgressCB] = None,
        on_manual: Optional[ManualCB] = None,
        on_confirm: Optional[ConfirmCB] = None,
        auto_unattended: bool = False,
        game_key: str = "",
        game_type: str = "",
        record_to_library: bool = True,
        language: str = "en",
        ask_if_installed: bool = True,
        screen_resolution: str = "1920x1080",
        gamefront_browser: bool = False,
    ):
        self._mods = [PipelineMod(m) for m in mods]
        self._game_path = game_path
        self._download_dir = download_dir
        self._client = client
        self._on_status = on_status
        self._on_log = on_log
        self._on_progress = on_progress
        self._on_install_progress = on_install_progress
        self._on_manual = on_manual
        self._on_confirm = on_confirm
        self._gamefront_browser = gamefront_browser
        self._gamefront_lock = threading.Lock()
        self.gamefront_request = None
        # Open questions for the player: request id -> (event, answer holder).
        self._confirms: dict[str, tuple[threading.Event, list[str]]] = {}
        # Downloads run side by side, and the window shows one question at a time.
        self._confirm_lock = threading.Lock()
        # Mods the player chose not to download when asked which version to get.
        self._variant_skipped: set = set()
        # Versions picked this run: (mod, versions offered) -> file name.
        self._versions: dict = {}
        self._choice_locks: dict = {}
        # Patcher options picked this run, so a retry does not ask again.
        self._options_picked: dict = {}
        # Patches that are in the game (see patch_guard.fingerprint), and those
        # of them that were already there when this run began.
        self._applied: set[str] = set()
        self._applied_before: set[str] = set()
        # Patches the app knows it has to run again, so there is nothing to ask.
        self._applied_lost: set[str] = set()
        # The game when this run began, to spot patches the app has no record of.
        self._game_before: "Optional[patch_presence.GameBefore]" = None
        self._leave_all_present = False
        self._foreign_files = False
        # Patcher mods in the library since a version that kept no record of patches.
        self._old_records: set[str] = set()
        self._ask_if_installed = ask_if_installed      # the player can switch this off
        # When True, never fall back to a manual GUI click (fully unattended).
        self._auto_unattended = auto_unattended
        # Mod-manager recording. game_key is the manifest scope (profile id or
        # game); game_type is the actual game ("KOTOR1"/"KOTOR2"). Empty key
        # disables recording.
        self._game_key = game_key
        self._game_type = game_type or game_key
        self._record_to_library = record_to_library and bool(game_key)
        # Player's game language: bundled translation patches for other
        # languages are skipped at download AND at install (stale caches).
        self._language = language or "en"
        # Used for the widescreen patches, and shown to the player when a mod
        # ships per-resolution packs and they are asked which one to get.
        self._screen_resolution = screen_resolution

        self._stop_event = threading.Event()
        # Free Nexus accounts: the clicks are collected ahead of the downloads.
        self._nexus_lock = threading.Lock()
        self._nexus_chosen_cache: dict = {}
        # Set once Nexus refuses for being over its limit; the rest of the Nexus
        # mods then wait for a later run instead of each asking and failing.
        self._nexus_limit_msg = ""
        self._nxm_links: dict = {}            # (game, mod, file) -> link clicked ahead
        self._nxm_pending_mods: set = set()   # mods the click queue still means to ask about
        self._nxm_queue_done = threading.Event()
        self._nxm_queue_done.set()            # no queue running
        self._dl_started: set = set()         # mods whose download has begun
        self._pause_event = threading.Event()
        self._pause_event.set()  # not paused initially
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._manual_left: list[tuple[str, str]] = []
        # Mods that edit the game's program file; handled together at the end.
        self._tool_mods: list[PipelineMod] = []
        # The guide's "Remove Duplicate TGA/TPC" entries; the app does it itself.
        self._cleanup_mods: list[PipelineMod] = []
        # The guide's "Case Sensitivity Fix" entry (mobile builds), done last of all.
        self._lowercase_mods: list[PipelineMod] = []
        self._current: Optional[PipelineMod] = None
        self._unpacker: Optional[_UnpackAhead] = None    # while a run is going

    @property
    def mods(self) -> list[PipelineMod]:
        return self._mods

    def start(self) -> None:
        if self._running:
            return
        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def confirm(self, title: str, body: str, options: Optional[list[str]] = None) -> str:
        """
        Ask the player a question and wait for the answer.

        Returns the chosen option, or "" when nobody can answer: no window to
        ask in (a headless run) or the run being stopped. Callers treat "" as
        "no", so nothing is ever changed without an explicit yes. The app's
        "unattended" flag only means "no manual GUI clicks", and does not stop
        a question appearing in the app's own window.
        """
        options = options or ["continue", "skip"]
        if not self._on_confirm:
            return ""
        with self._confirm_lock:
            if self._stop_event.is_set():
                return ""
            request_id = f"c{int(time.time() * 1000)}"
            event, answer = threading.Event(), []
            self._confirms[request_id] = (event, answer)
            try:
                self._on_confirm(request_id, title, body, options)
                while not event.wait(0.25):
                    if self._stop_event.is_set():
                        return ""
                return answer[0] if answer else ""
            finally:
                self._confirms.pop(request_id, None)

    def answer_confirm(self, request_id: str, choice: str) -> bool:
        """Deliver the player's answer to a waiting confirm(). False if none waits."""
        entry = self._confirms.get(request_id)
        if not entry:
            return False
        entry[1].append(choice)
        entry[0].set()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._pause_event.set()

    def pause(self) -> None:
        self._pause_event.clear()

    def resume(self) -> None:
        self._pause_event.set()

    def retry_failed(self) -> None:
        """Reset errored mods to pending so a fresh start() re-attempts them."""
        for pm in self._mods:
            if pm.status == ModStatus.ERROR:
                pm.status = ModStatus.PENDING
                pm.error = ""

    @property
    def is_running(self) -> bool:
        return self._running

    # ------------------------------------------------------------------

    def _set_status(self, mod: PipelineMod, status: ModStatus, detail: str = "") -> None:
        mod.status = status
        if self._on_status:
            self._on_status(mod.build_mod.file_id, status, detail)

    def _log(self, msg: str, tag: str = "") -> None:
        """
        Emit a log line, swallowing any failure in the consumer's callback.

        This runs inside the per-mod install try block, so an exception raised by
        a caller's logging code would mark the mod itself as failed. That is a
        real trap on Windows: the pipeline logs box-drawing characters and mod
        names with curly quotes, and printing those to a cp1252 console raises
        UnicodeEncodeError. Losing a log line is acceptable; losing an install
        because of one is not.
        """
        if not self._on_log:
            return
        try:
            self._on_log(msg, tag)
        except Exception:
            pass

    def _install_progress(self, mod: PipelineMod, pct: float, label: str) -> None:
        if self._on_install_progress:
            self._on_install_progress(mod.build_mod.file_id, pct, label)

    def _run(self) -> None:
        try:
            self._run_mods()
        finally:
            self._running = False

    def _run_mods(self) -> None:
        self._capture_baseline_once()
        self._load_applied()
        self._look_at_game()
        self._apply_layer_order()
        pending = [pm for pm in self._mods if pm.status not in (ModStatus.DONE, ModStatus.SKIPPED)]
        self._resolve_skip_constraints()
        self._check_dependencies()
        self._start_click_queue(pending)
        unpacker = self._unpacker = _UnpackAhead(self._unpack, self._pause_event)
        turns = {id(pm): i for i, pm in enumerate(pending)}
        try:
            with ThreadPoolExecutor(max_workers=_DOWNLOAD_WORKERS, thread_name_prefix="mod-dl") as pool:
                futures: dict = {}   # Future -> PipelineMod, until its install turn
                queue = list(pending)
                active: dict = {}    # site -> downloads running right now
                # Guards queue, futures and active. Re-entrant: a download that
                # finishes instantly runs its done-callback inside submit().
                lock = threading.RLock()
                freed = threading.Event()   # a site has a free slot again

                def finished(host: str, pm: PipelineMod) -> None:
                    with lock:
                        active[host] -= 1
                    freed.set()
                    if self._worth_unpacking(pm):
                        unpacker.add(turns[id(pm)], pm)

                def fill_pool() -> None:
                    """Start the earliest queued mods whose site has a free slot,
                    so one site's backlog (a Nexus click, a MEGA quota) never
                    holds up downloads from the others."""
                    with lock:
                        i = 0
                        while i < len(queue) and not self._stop_event.is_set():
                            host = _download_host(queue[i])
                            if active.get(host, 0) >= _HOST_LIMITS.get(host, _DEFAULT_HOST_LIMIT):
                                i += 1
                                continue
                            active[host] = active.get(host, 0) + 1
                            pm = queue.pop(i)
                            fut = pool.submit(self._download_mod, pm)
                            fut.add_done_callback(lambda _f, h=host, m=pm: finished(h, m))
                            futures[fut] = pm

                def dispatch() -> None:
                    """Keep downloads starting for as long as there are any to
                    start. This runs on its own thread, because the thread that
                    installs mods can be busy for minutes at a time (a patcher, a
                    large extraction), and downloads must not wait for it."""
                    while not self._stop_event.is_set():
                        freed.clear()
                        fill_pool()
                        with lock:
                            if not queue:
                                return
                        # Straight on to the next: mods already on disk take no
                        # time at all, and there can be hundreds of them.
                        freed.wait(0.5)

                threading.Thread(target=dispatch, name="mod-dispatch", daemon=True).start()

                for pm in pending:
                    # Installs stay in build order: wait for this mod's own
                    # download while the dispatcher keeps the others going.
                    # _download_mod never raises; errors are stored on
                    # pm.status / pm.error instead.
                    f = None
                    while not self._stop_event.is_set():
                        with lock:
                            f = next((k for k, v in futures.items() if v is pm), None)
                        if f is None:
                            self._stop_event.wait(0.25)     # not started yet
                            continue
                        wait([f], timeout=0.5)
                        if f.done():
                            break
                    if self._stop_event.is_set():
                        break

                    try:
                        f.result()
                    except Exception as e:
                        self._log(f"  Unexpected pipeline error: {e}", "error")
                        pm.status = ModStatus.ERROR
                        pm.error = str(e)
                    with lock:
                        del futures[f]

                    if pm.status == ModStatus.ERROR:
                        continue

                    self._pause_event.wait()
                    self._current = pm
                    self._extract_and_install(pm)
        except Exception as e:
            self._log(f"Pipeline crashed unexpectedly: {e}", "error")
        finally:
            unpacker.close()
            self._unpacker = None
            self._current = None
            self._run_exe_tools()
            self._run_texture_cleanup()
            self._run_lowercase_names()
            self._log_manual_summary()
            self._log_overlap_summary()

    def _run_texture_cleanup(self) -> None:
        """
        Remove textures that sit in Override in two formats, as the last step.

        The game can crash when a .tga and a .tpc of the same name disagree, and
        stacking texture packs creates these pairs. The build guides make clearing
        them a mandatory final step, so it runs after every install that changed
        something, whether or not the guide's own entry was selected.
        """
        steps, self._cleanup_mods = self._cleanup_mods, []
        installed = any(pm.status == ModStatus.DONE for pm in self._mods)
        if self._stop_event.is_set() or not (installed or steps):
            return
        override = resolve_ci(self._game_path, "Override")
        if not override.is_dir():
            return
        self._log("\n── Duplicate textures")
        result = texture_dedupe.dedupe(override, on_log=lambda m: self._log("  " + m, "muted"))
        for pm in steps:
            self._apply_post_delete(pm.build_mod.directives)
            if result.ok:
                self._set_status(pm, ModStatus.DONE)
            else:
                reason = (f"{len(result.failed)} duplicate texture(s) could not be removed. "
                          f"Check that the game's Override folder is not read-only.")
                self._set_status(pm, ModStatus.MANUAL, reason)
                self._manual_left.append((pm.build_mod.name, reason))
        if result.failed:
            self._log("  Some duplicates could not be removed, and they can crash the game.",
                      "warning")

    def _run_lowercase_names(self) -> None:
        """Make all file names lower case, for players who use an iPhone or iPad."""
        mods, self._lowercase_mods = self._lowercase_mods, []
        if not mods or self._stop_event.is_set():
            return
        self._log("\n── File names for iPhone and iPad")
        yes = "Yes, iPhone or iPad"
        if self.confirm("Will you play on an iPhone or iPad?",
                        "The game only finds the mods there when every file name is in lower case. "
                        "The app can rename the files in this copy of the game for you. Android "
                        "does not need this. If you close this, nothing is renamed.",
                        ["No, Android", yes]) != yes:
            self._log("  Left the file names as they are.", "muted")
            for pm in mods:
                self._set_status(pm, ModStatus.SKIPPED)
            return
        renamed, failed = lowercase_names(self._game_path)
        self._log(f"  Renamed {renamed} file(s) and folder(s) to lower case.", "success")
        reason = (f"{len(failed)} file(s) could not be renamed to lower case: "
                  f"{', '.join(failed[:5])}. Close the game and anything else that uses this "
                  f"folder, then install this step again.")
        for pm in mods:
            self._set_status(pm, ModStatus.MANUAL if failed else ModStatus.DONE,
                             reason if failed else "")
            if failed:
                self._manual_left.append((pm.build_mod.name, reason))

    def _run_exe_tools(self) -> None:
        """Patch swkotor.exe once for every mod that asked for it, after asking."""
        mods, self._tool_mods = self._tool_mods, []
        if not mods or self._stop_event.is_set():
            return
        from installer import exe_setup
        self._log("\n── Game program file (swkotor.exe)")
        steps = {m.build_mod.directives.tool_step for m in mods}
        if "hrmenus" in steps:
            steps.add("uniws")           # the menus patch needs the widescreen patch first

        def finish(ok: bool, reason: str) -> None:
            for m in mods:
                if ok:
                    self._set_status(m, ModStatus.DONE)
                else:
                    self._set_status(m, ModStatus.MANUAL, reason)
                    self._manual_left.append((m.build_mod.name, reason))

        game = self._game_type or "KOTOR1"
        skipped = ("The game program file was not patched, so widescreen will not work "
                   "yet. Run the install again and choose Continue when asked.")
        try:
            if game != "KOTOR1":
                finish(False, "The program file patches are only automated for KOTOR 1.")
                return
            ini = ""
            if "uniws" in steps:
                ini = self._fetch_uniws_ini()
                if not ini:
                    finish(False, "Could not download the widescreen patch data. Check your "
                                  "connection and run the install again.")
                    return
            ok = exe_setup.run(
                self._game_path, sorted(steps), self._screen_resolution, ini,
                confirm=lambda t, b: self.confirm(t, b) == "continue",
                fetch_base=lambda: exe_setup.fetch_editable_exe(
                    self._client, self._download_dir / "_editable_exe", self._log),
                log=self._log, game=game)
            if ok:
                from installer import game_settings
                w, h = (int(x) for x in self._screen_resolution.lower().split("x"))
                if game_settings.set_resolution(self._game_path, w, h):
                    self._log(f"  Set the game's screen size to {w}x{h} in swkotor.ini.", "success")
                for m in mods:
                    if m.build_mod.directives.tool_step == "hrmenus" and m.extracted_paths:
                        exe_setup.copy_gui_set(m.extracted_paths[0], self._game_path,
                                               self._screen_resolution, game, self._log)
            finish(ok, skipped)
        except Exception as e:
            self._log(f"  The program file patches failed: {e}", "error")
            finish(False, skipped)

    def _fetch_uniws_ini(self) -> str:
        """patches.ini from the Universal Widescreen Patcher download."""
        from installer import exe_setup
        from scraper import hosts as _hosts
        dest = self._download_dir / "_uniws"
        try:
            dest.mkdir(parents=True, exist_ok=True)
            cached = dest / "uniws.zip"
            if not cached.is_file():
                s = _hosts._session()
                s.headers["Referer"] = "https://www.wsgf.org/"   # the site refuses requests without it
                cached = _hosts.download_direct("https://www.wsgf.org/downloads/uniws.zip", dest, session=s)
            return exe_setup.load_uniws_ini(cached)
        except Exception as e:
            self._log(f"  Could not get the widescreen patch data: {e}", "warning")
            return ""

    def _log_manual_summary(self) -> None:
        """
        Repeat the steps left for the player, in order, once the run ends.

        The per-mod warning scrolls past among hundreds of log lines, and a
        skipped step (such as the widescreen executable patches) leaves the
        game visibly broken, so the list closes the log where it is seen.
        """
        if not self._manual_left:
            return
        self._log("", "")
        self._log("Steps still left for you to do (in this order):", "warning")
        for i, (name, reason) in enumerate(self._manual_left, 1):
            self._log(f"  {i}. {name}: {reason}", "warning")
        self._manual_left = []

    def _log_overlap_summary(self) -> None:
        """
        Report file overlaps once, in the activity log, rather than as conflicts.

        A curated build produces hundreds of them by design - the guide picked
        these mods together and the install order decides which wins - so
        listing them as conflicts buries the few that matter. Recording the
        count here keeps the information without the false alarm.
        """
        if not self._game_key:
            return
        try:
            from installer import mod_manager
            s = mod_manager.conflict_summary(self._game_key)
            if s["info"]:
                self._log(
                    f"{s['info']} file(s) are provided by more than one mod. The "
                    f"build's install order decides which one wins, so no action "
                    f"is needed.", "muted")
            if s["error"] or s["warning"]:
                self._log(
                    f"{s['error'] + s['warning']} conflict(s) need a look - see "
                    f"the Conflicts tab.", "warning")
        except Exception:
            pass

    def _mod_dir(self, pm: PipelineMod) -> Path:
        mod = pm.build_mod
        adopt_old_folder(self._download_dir, mod.file_id, mod.slug)
        return self._download_dir / download_folder_name(mod.file_id, mod.slug)

    def _library(self) -> list:
        """The mods recorded for this copy of the game. Another copy (profile) of
        the same game has a library of its own, which says nothing about this one."""
        try:
            from installer.mod_manager import load_manifest
            return load_manifest(self._game_key or self._game_type).mods
        except Exception:
            return []

    def _present_mods(self, pm: PipelineMod) -> list:
        """The player's other mods: in this run, or installed earlier."""
        present = [mod_matching.KnownMod(o.build_mod.name, o.build_mod.author, o.build_mod.slug)
                   for o in self._mods
                   if o is not pm and o.status not in (ModStatus.SKIPPED, ModStatus.ERROR)]
        return present + [mod_matching.KnownMod(im.name) for im in self._library()
                          if im.enabled and im.name != pm.build_mod.name]

    def _cache_sources(self, pm: PipelineMod) -> list[str]:
        """What a finished download was made from. The patches in a companion
        entry depend on the player's mods, so another set needs a new download."""
        sources = [pm.build_mod.url, *pm.build_mod.patch_urls]
        if pm.build_mod.directives.companion_files:
            sources += sorted({"for:" + m.name.strip().lower() for m in self._present_mods(pm)})
        return sources

    def _cached_for(self, pm: PipelineMod, dest_dir: Path) -> list:
        """Complete archives already on disk for this mod, or []."""
        if not dest_dir.exists():
            return []
        self._migrate_encoded_cache_names(dest_dir)
        if pm.build_mod.patch_urls or pm.build_mod.directives.companion_files:
            try:
                metadata = json.loads((dest_dir / self._CACHE_MANIFEST).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return []
            if metadata.get("sources") != self._cache_sources(pm):
                return []  # old versions could cache only the patch as the whole mod
        cached = self._cached_archives(dest_dir)
        companions = pm.build_mod.directives.resolution_companions
        if cached and companions:
            # Old releases could save only the add-on, or only the main pack.
            from scraper.deadlystream import records_for_resolution
            records = [{"name": c.name, "path": c} for c in cached]
            mains = [r for r in records if not any(s.lower() in r["name"].lower() for s in companions)]
            if not mains:
                return []
            try:
                for main in mains:
                    records_for_resolution(records, main, companions)
            except DownloadError:
                return []
            if len(mains) == 1:
                cached = [r["path"] for r in records_for_resolution(records, mains[0], companions)]
        # An interrupted download leaves some of a mod's files and no record of a
        # finished one. If the guide names the exact file it wants and that file is
        # not among them, these are leftovers, not the mod: download it properly.
        keep = pm.build_mod.directives.download_only
        if (cached and keep and not (dest_dir / self._CACHE_MANIFEST).exists()
                and all(Path(k).suffix.lower() in _DROP_ARCHIVES for k in keep)):
            from scraper.deadlystream import exact_keep_matches
            if not exact_keep_matches([c.name for c in cached], keep):
                return []
        # Honour the guide's download filters on cache reuse too - an old cache
        # may hold every variant of a submission (e.g. HQ Skyboxes' per-mod
        # editions) when the guide wants just one.
        if cached and (keep or pm.build_mod.directives.download_ignore or pm.build_mod.patch_urls):
            patches = [c for c in cached if c.parent != dest_dir]
            main = self._filter_cached([c for c in cached if c.parent == dest_dir], pm.build_mod)
            # An old download may contain only an excluded version. Fetch the
            # right one before installing any of its linked patches.
            cached = main + patches if main else []
        return cached

    def _ask_variant(self, pm: PipelineMod, variants: list[dict]) -> "dict | None":
        """
        A mod that comes in several screen sizes (and sometimes frame rates):
        ask the player which one they want. The app never picks for them, as
        each one can be 15+ GB. Returns the chosen entry of `variants`, or None
        when the player skips the mod or nobody is there to answer.
        """
        from scraper.deadlystream import variant_labels
        mod = pm.build_mod
        labels = variant_labels(variants)
        body = (f"{mod.name} comes in {len(variants)} versions and you only need "
                f"one. Pick the one closest to your screen"
                + (f" (yours is {self._screen_resolution.replace('x', ' x ')})"
                   if self._screen_resolution else "")
                + ". Nothing is downloaded until you choose.")
        note = build_overrides.lookup(mod.build_key, mod.file_id).get("note")
        if note:
            body += f"\n\nFrom the build guide: {note}"
        if mod.directives.resolution_companions:
            body += "\n\nThe matching add-on archive will also be downloaded."
        self._set_status(pm, ModStatus.DOWNLOADING, "Waiting for you to pick a version")
        answer = self.confirm(f"Which version of {mod.name}?", body, [*labels, "skip"])
        if answer in labels:
            self._log(f"  You chose: {answer}")
            self._set_status(pm, ModStatus.DOWNLOADING)
            return variants[labels.index(answer)]
        if self._stop_event.is_set():
            return None
        self._variant_skipped.add(mod.file_id)
        if answer == "skip":
            self._log("  Skipped: you chose not to download any version.", "muted")
        else:
            self._log("  Skipped: this mod comes in several versions and there was "
                      "no window to ask which one you want.", "warning")
        self._set_status(pm, ModStatus.SKIPPED)
        return None

    def _choose_version(self, pm: PipelineMod, sizes: "dict[str, str] | None" = None):
        """
        A function that asks the player which version of a mod to use (2x or 4x,
        .tga or .tpc, S, M or L). The recommended one is first, and is used when
        the question is closed or there is no window to ask in.
        """
        mod = pm.build_mod

        def choose(versions: list[str], best: str) -> "str | None":
            memo = (mod.file_id, frozenset(versions))
            if memo in self._versions:
                return self._versions[memo]
            ordered = [best, *(v for v in versions if v != best)]
            labels = [v + (f" ({sizes[v]})" if sizes and sizes.get(v) else "")
                      + (" - recommended" if v == best else "") for v in ordered]
            why = ("The first one is what the build guide recommends."
                   if mod.directives.download_variant or mod.directives.download_only
                   else "The first one is a safe choice for most computers.")
            before = pm.status
            self._set_status(pm, ModStatus.DOWNLOADING, "Waiting for you to pick a version")
            answer = self.confirm(
                f"Which version of {mod.name}?",
                f"{mod.name} comes in {len(versions)} versions and you only need one. "
                f"{why} Close this window to use it.", labels)
            if self._stop_event.is_set():
                return None
            picked = ordered[labels.index(answer)] if answer in labels else best
            self._versions[memo] = picked
            self._log(f"  Version: {picked}"
                      + (" (recommended)" if picked == best else " (your choice)"))
            self._set_status(pm, before)
            return picked
        return choose

    def _settle_cached_variants(self, pm: PipelineMod, cached: list, dest_dir: Path) -> list:
        """An older version of the app could leave several screen sizes of one
        mod in its folder. Ask which to use instead of installing all of them.
        Returns [] when the player skips the mod."""
        from scraper.deadlystream import resolution_variants, records_for_resolution
        dirs = pm.build_mod.directives
        names = [c.name for c in cached]
        if families(names):
            from scraper.deadlystream import select_keep_matches
            sizes = {c.name: f"{c.stat().st_size / 1024 ** 2:.1f} MB" for c in cached}
            single = one_per_family(names, dirs.download_variant,
                                    select_keep_matches(names, dirs.download_only),
                                    self._choose_version(pm, sizes))
            cached = [c for c in cached if c.name in single]
            if not cached:
                return []
            self._write_cache_manifest(dest_dir, cached, sources=self._cache_sources(pm))
        if pm.build_mod.directives.download_only:
            return cached
        records = [{"name": c.name, "path": c,
                    "size": f"{c.stat().st_size / 1024 ** 3:.2f} GB"}
                   for c in cached]
        companions = pm.build_mod.directives.resolution_companions
        variants = resolution_variants(records, companions)
        if not variants:
            return cached
        chosen = self._ask_variant(pm, variants)
        if chosen is None:
            return []
        kept = [r["path"] for r in records_for_resolution(records, chosen, companions)]
        # Remember the answer, so pressing Install again does not ask again.
        self._write_cache_manifest(dest_dir, kept, sources=self._cache_sources(pm))
        return kept

    def _finish_download(self, pm: PipelineMod, archives: list, dest_dir: Path) -> None:
        pm.archive_paths = archives
        self._write_cache_manifest(dest_dir, archives, sources=self._cache_sources(pm))
        if len(archives) > 1:
            self._log(f"  Downloaded {len(archives)} files.")
        for a in archives:
            self._log(f"  Downloaded: {a.name} ({a.stat().st_size // 1024} KB)")
        # Installs run in build order, so a finished download can wait a while
        # for the mods ahead of it. Say so rather than still "Downloading".
        self._set_status(pm, ModStatus.READY, "Downloaded, waiting for earlier mods")

    # Files the player adds by hand --------------------------------------------

    @staticmethod
    def _name_score(filename: str, name: str) -> int:
        words = {w for w in re.split(r"[^a-z0-9]+", name.lower()) if len(w) > 2}
        return sum(1 for w in words if w in filename.lower())

    @staticmethod
    def _settled(p: Path, seen: dict) -> bool:
        """True once a file has existed with an unchanging size for a while."""
        try:
            size = p.stat().st_size
        except OSError:
            return False
        now = time.monotonic()
        last, since = seen.get(p, (None, now))
        if size != last:
            since = now
        seen[p] = (size, since)
        return size > 0 and now - since >= _DROP_SETTLE_SECONDS

    def _dropped_archive(self, pm: PipelineMod, dest_dir: Path, seen: dict) -> "list[Path] | None":
        """An archive the player put in this mod's folder, or loose in the mod
        folder root. Only finished files count: one must stop growing first."""
        cached = self._cached_for(pm, dest_dir)
        if not cached and pm.build_mod.patch_urls and dest_dir.exists():
            # A browser download placed in this mod's folder has no complete
            # multi-source manifest yet. Accept new arrivals, but never promote
            # the old patch-only cache that caused the download to be retried.
            started = seen.setdefault("_started", time.time())
            cached = [f for f in dest_dir.iterdir() if f.is_file()
                      and f.suffix.lower() in _DROP_ARCHIVES
                      and f.stat().st_mtime >= started]
        if cached and all(self._settled(f, seen) for f in cached):
            return cached
        return self._loose_download(pm, dest_dir, seen)

    def _loose_download(self, pm: PipelineMod, dest_dir: Path, seen: dict) -> "list[Path] | None":
        """A finished archive named like this mod, loose in the Downloads folder."""
        try:
            loose = [p for p in self._download_dir.iterdir()
                     if p.is_file() and not p.name.startswith(".")
                     and p.suffix.lower() in _DROP_ARCHIVES]
        except OSError:
            return None
        ready = [p for p in loose if self._settled(p, seen)]
        if not ready:
            return None
        # Take only a file named like this mod. Taking a lone unrelated file
        # handed one mod's archive to whichever manual mod happened to wait first.
        ready.sort(key=lambda p: self._name_score(p.name, pm.build_mod.name), reverse=True)
        if self._name_score(ready[0].name, pm.build_mod.name) == 0:
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / ready[0].name
        shutil.move(str(ready[0]), str(target))
        return [target]

    def _await_dropped_file(self, pm: PipelineMod, dest_dir: Path, why: str):
        """The app cannot fetch this mod. Wait for the player to add the file to
        the mod folder (or drop it loose in the root) and carry on with it."""
        if pm.build_mod.source_host == "gamefront" and self._gamefront_browser:
            # One persistent browser navigates one download at a time. Waiting
            # jobs remain cancellable and cannot steal another mod's archive.
            while not self._stop_event.is_set():
                if self._gamefront_lock.acquire(timeout=0.25):
                    break
            else:
                return None
            try:
                if self._stop_event.is_set():
                    return None
                import uuid
                dest_dir.mkdir(parents=True, exist_ok=True)
                self.gamefront_request = {
                    "id": uuid.uuid4().hex, "url": pm.build_mod.url,
                    "destination": str(dest_dir.resolve()), "name": pm.build_mod.name,
                }
                self._log("  Opening your saved GameFront browser session. "
                          "Sign in or complete verification if GameFront asks.")
                self._set_status(pm, ModStatus.DOWNLOADING,
                                 "GameFront browser: sign in or complete verification if asked")
                # Only this mod's folder is eligible for this browser request.
                seen = {"_started": time.time()}
                deadline = time.monotonic() + _DROP_WAIT_SECONDS
                while time.monotonic() < deadline and not self._stop_event.is_set():
                    cached = self._cached_for(pm, dest_dir)
                    if not cached:
                        cached = [p for p in dest_dir.iterdir() if p.is_file()
                                  and p.suffix.lower() in _DROP_ARCHIVES
                                  and p.stat().st_mtime >= seen["_started"]]
                    if cached:
                        # Native browser promotes files only on successful
                        # completion. Existing cache validation still applies.
                        return cached
                    # Fallback for when the built-in window fails: a matching
                    # archive the player saved with their regular browser.
                    try:
                        found = self._loose_download(pm, dest_dir, seen)
                    except OSError:
                        found = None
                    if found:
                        return found
                    self._stop_event.wait(_DROP_POLL_SECONDS)
                return None
            finally:
                self.gamefront_request = None
                self._gamefront_lock.release()
        if pm.build_mod.source_host == "gamefront":
            why = ("GameFront needs a browser download. Complete any browser check, "
                   "then click Download on the mod page.")
            if self._on_confirm:  # an interactive app session, not a headless job
                import webbrowser
                try:
                    webbrowser.open(pm.build_mod.url)
                except Exception:
                    self._log(f"  Open {pm.build_mod.url} in your browser.", "warning")
        self._log(f"  {why} Save the file in {self._download_dir} and the app "
                  f"carries on by itself.", "warning")
        self._set_status(pm, ModStatus.DOWNLOADING, "Add the file to your Downloads folder (Settings>General)")
        seen: dict = {}
        seen["_started"] = time.time()
        deadline = time.monotonic() + _DROP_WAIT_SECONDS
        while time.monotonic() < deadline and not self._stop_event.is_set():
            found = self._dropped_archive(pm, dest_dir, seen)
            if found:
                return found
            self._stop_event.wait(_DROP_POLL_SECONDS)
        return None

    def _download_mod(self, pm: PipelineMod) -> None:
        """Download all files for a mod. Called concurrently; never raises."""
        if self._stop_event.is_set():
            return

        mod = pm.build_mod
        self._dl_started.add(mod.file_id)
        self._log(f"\n── [{mod.install_order:3d}] {mod.name}")

        if texture_dedupe.is_cleanup_step(mod.name):
            self._log("  Nothing to download: the app removes duplicate textures itself "
                      "when the install finishes.", "muted")
            self._cleanup_mods.append(pm)
            self._set_status(pm, ModStatus.READY, "Done when the install finishes")
            return

        if mod.directives.tool_step == "lowercase":
            self._log("  Nothing to download: the app renames the files itself when the "
                      "install finishes, if you play on an iPhone or iPad.", "muted")
            self._lowercase_mods.append(pm)
            self._set_status(pm, ModStatus.READY, "Done when the install finishes")
            return

        if mod.directives.tool_step == "laa":
            self._log("  Nothing to download: the app makes this change itself, together "
                      "with the other game program file patches at the end.", "muted")
            self._set_status(pm, ModStatus.READY, "Done with the program file patches")
            return

        if mod.source_host == "local":
            src = Path(mod.url)
            if not mod.url or not src.exists():
                pm.error = (f"{src} is not there any more. Add the file again." if mod.url else
                            "This mod is a file from the computer the build was made on. Take it "
                            "out of the build, then add your own copy.")
                self._set_status(pm, ModStatus.ERROR, pm.error)
                self._log(f"  {pm.error}", "error")
                return
            pm.archive_paths = [src]
            self._set_status(pm, ModStatus.READY, "Waiting for earlier mods")
            return

        try:
            dest_dir = self._mod_dir(pm)

            # If complete archives are already on disk, skip re-downloading.
            # This makes pressing Install again (or Retry) resumable without
            # restarting every download from zero.
            cached = self._cached_for(pm, dest_dir)
            if len(cached) > 1:
                cached = self._settle_cached_variants(pm, cached, dest_dir)
                if not cached:
                    return
            if cached:
                pm.archive_paths = cached
                total_kb = sum(f.stat().st_size for f in cached) // 1024
                for a in cached:
                    self._log(f"  Cached: {a.name} ({a.stat().st_size // 1024} KB)")
                if self._on_progress:
                    self._on_progress(mod.file_id, 1.0, total_kb, total_kb)
                return

            # Hosts with no downloader (GameFront, unknown) have no
            # DeadlyStream page to fetch either.
            from scraper import hosts as _hosts
            if mod.source_host not in ("deadlystream", "nexus") \
                    and not _hosts.can_download(mod.source_host):
                from scraper.build_scraper import HOST_LABELS
                site = HOST_LABELS.get(mod.source_host, mod.source_host)
                archives = self._await_dropped_file(
                    pm, dest_dir, f"The app cannot download from {site} ({mod.url}).")
                if not archives:
                    pm.error = (f"Download this one yourself from {site}"
                                + (f" ({mod.url})" if mod.url else "")
                                + f", save it in {self._download_dir}, then press Install again.")
                    self._set_status(pm, ModStatus.ERROR, pm.error)
                    self._log(f"  {pm.error}", "warning")
                    return
                archives += self._download_linked_patches(pm, dest_dir)
                self._finish_download(pm, archives, dest_dir)
                return

            self._set_status(pm, ModStatus.DOWNLOADING)
            dest_dir.mkdir(parents=True, exist_ok=True)

            shown = [0.0]
            sized: set = set()

            def dl_progress(downloaded: int, total: int, filename: str) -> None:
                if total and filename not in sized:
                    sized.add(filename)
                    _check_space(dest_dir, total - downloaded, mod.name)
                # Several times a second is plenty; every block swamps the window.
                now = time.monotonic()
                if downloaded < (total or downloaded + 1) and now - shown[0] < 0.25:
                    return
                shown[0] = now
                kb = downloaded // 1024
                total_kb = total // 1024 if total else 0
                pct = downloaded / total if total else 0
                pm.download_kb = kb
                pm.download_total_kb = total_kb
                pm.download_progress = pct
                if self._on_progress:
                    self._on_progress(mod.file_id, pct, kb, total_kb)

            keep_names = mod.directives.download_only
            ignore_names = mod.directives.download_ignore
            if keep_names:
                self._log(
                    f"  Build guide: downloading only {', '.join(keep_names)} "
                    f"(ignoring the other files in this submission).")
            if ignore_names:
                self._log(
                    f"  Build guide: skipping download of {', '.join(ignore_names)}.")
            if mod.source_host == "nexus":
                archives = self._download_from_nexus(
                    pm, dest_dir, dl_progress, keep_names, ignore_names)
                if archives is None:
                    return
            elif _hosts.can_download(mod.source_host):
                try:
                    archives = _hosts.download_from_host(
                        mod.source_host, mod.url, dest_dir, dl_progress,
                        self._stop_event, self._pause_event)
                except _hosts.HostDownloadError as e:
                    self._set_status(pm, ModStatus.ERROR, str(e))
                    self._log(f"  Download failed: {e}", "error")
                    pm.error = str(e)
                    return
            else:
                import requests
                for attempt in range(len(_MOD_RETRY_WAITS) + 1):
                    try:
                        archives = self._client.download_all_files(
                            file_id=mod.file_id,
                            slug=mod.slug,
                            dest_dir=dest_dir,
                            progress_callback=dl_progress,
                            cancel_event=self._stop_event,
                            pause_event=self._pause_event,
                            keep_names=keep_names,
                            ignore_names=ignore_names,
                            language=self._language,
                            choose_variant=lambda v: self._ask_variant(pm, v),
                            resolution_companions=mod.directives.resolution_companions,
                            variant=mod.directives.download_variant,
                            choose_version=self._choose_version(pm),
                        )
                        break
                    except requests.HTTPError as e:
                        code = getattr(e.response, "status_code", 0)
                        if (code not in (403, 429, 502, 503, 504)
                                or attempt == len(_MOD_RETRY_WAITS)
                                or self._stop_event.is_set()):
                            raise
                        wait = _MOD_RETRY_WAITS[attempt]
                        self._log(f"  DeadlyStream is refusing for now (HTTP {code}); "
                                  f"trying this mod again in {wait} seconds.", "warning")
                        self._set_status(pm, ModStatus.DOWNLOADING,
                                         "DeadlyStream is busy, trying again shortly")
                        self._stop_event.wait(wait)
                        if self._stop_event.is_set():
                            raise
                        self._set_status(pm, ModStatus.DOWNLOADING)
            # Names are not always known before the download.
            single = one_per_family([a.name for a in archives], mod.directives.download_variant,
                                    choose=self._choose_version(pm))
            archives = [a for a in archives if a.name in single]
            pm.archive_paths = archives
            if not archives and (mod.file_id in self._variant_skipped
                                 or self._stop_event.is_set()):
                return
            if not archives:
                # Everything was filtered out: an over-broad "do not download"
                # instruction. Without this check the mod would sail through
                # the install loop and be reported as installed with nothing
                # on disk.
                self._set_status(pm, ModStatus.ERROR,
                                 "No files were downloaded for this mod.")
                pm.error = ("No files were downloaded for this mod (the build "
                            "guide's download filter matched nothing).")
                self._log(f"  {pm.error}", "error")
                return
            archives += self._download_linked_patches(pm, dest_dir, dl_progress)
            self._finish_download(pm, archives, dest_dir)

        except DownloadError as e:
            self._set_status(pm, ModStatus.ERROR, str(e))
            self._log(f"  Download failed: {e}", "error")
            pm.error = str(e)
        except Exception as e:
            self._set_status(pm, ModStatus.ERROR, str(e))
            self._log(f"  Unexpected download error: {e}", "error")
            pm.error = str(e)

    def _download_linked_patches(self, pm: PipelineMod, dest_dir: Path, progress=None) -> list[Path]:
        from scraper import hosts
        from scraper.build_scraper import host_of
        archives = []
        for i, url in enumerate(pm.build_mod.patch_urls, 1):
            if self._stop_event.is_set():
                raise hosts.HostDownloadError("Download cancelled.")
            self._log(f"  Downloading linked patch {i}/{len(pm.build_mod.patch_urls)}")
            host = host_of(url)
            if not hosts.can_download(host):
                raise hosts.HostDownloadError(f"Download the linked patch manually: {url}")
            # Isolate each payload: different authors can use the same filename.
            archives += hosts.download_from_host(host, url, dest_dir / f"_linked_patch_{i}",
                                                  progress, self._stop_event, self._pause_event)
        return archives

    def _nexus_key(self) -> str:
        import config as cfg
        from scraper import nexus
        return nexus.load_api_key(cfg.load().get("nexus_api_key", ""))

    @staticmethod
    def _nexus_mod_id(mod) -> "int | None":
        m = re.search(r"/mods/(\d+)", mod.url or "")
        return int(m.group(1)) if m else None

    def _nexus_chosen(self, pm: PipelineMod, mod_id: int, key: str) -> list:
        """The Nexus files to fetch for a mod, asked for once per run."""
        # The click queue and the download both need this, and it may ask the
        # player a question, so only one of them may work it out.
        with self._nexus_lock:
            lock = self._choice_locks.setdefault(pm.build_mod.file_id, threading.Lock())
        with lock:
            return self._pick_nexus_files(pm, mod_id, key)

    def _pick_nexus_files(self, pm: PipelineMod, mod_id: int, key: str) -> list:
        from scraper import nexus
        mod = pm.build_mod
        with self._nexus_lock:
            hit = self._nexus_chosen_cache.get(mod.file_id)
        if hit is not None:
            return hit
        files = nexus.list_files(mod.game, mod_id, key)
        dirs = mod.directives
        if dirs.companion_files:
            offered = {f.get("file_name") or f.get("name") or "": f for f in files
                       if (f.get("category_name") or "").upper()
                       in ("OPTIONAL", "UPDATE", "MISCELLANEOUS")}
            wanted = mod_matching.wanted_patches(
                list(offered), dirs.companion_skip, self._present_mods(pm), dirs.raw)
            wanted = one_per_family(wanted, dirs.download_variant,
                                    choose=self._choose_version(pm))
            chosen = [offered[n] for n in wanted]
            for n in offered:
                if n not in wanted:
                    self._log(f"  Not needed for your mods: {n}", "muted")
        else:
            chosen = nexus.pick_files(files, dirs.download_only, dirs.download_ignore,
                                      dirs.download_variant, self._choose_version(pm))
        with self._nexus_lock:
            self._nexus_chosen_cache[mod.file_id] = chosen
        return chosen

    # Free Nexus accounts ---------------------------------------------------
    #
    # Nexus hands a free account a download link only when its "Mod manager
    # download" button is pressed, so each Nexus mod needs a click. They are
    # collected in a queue that runs AHEAD of the downloads: the pages open one
    # after another as each click lands, and the downloads then run unattended.

    def _start_click_queue(self, pending: list) -> None:
        targets = [pm for pm in pending
                   if pm.build_mod.source_host == "nexus"
                   and not self._cached_for(pm, self._mod_dir(pm))]
        if not targets:
            return
        with self._nexus_lock:
            self._nxm_pending_mods = {pm.build_mod.file_id for pm in targets}
        self._nxm_queue_done.clear()
        threading.Thread(target=self._run_click_queue, args=(targets,),
                         name="nexus-clicks", daemon=True).start()

    def _run_click_queue(self, targets: list) -> None:
        from scraper import nexus
        try:
            key = self._nexus_key()
            if not key:
                return
            check = nexus.validate(key)
            # Premium needs no clicks, and a failed check leaves each download
            # to explain the problem itself.
            if not check.get("ok") or check.get("is_premium"):
                return
            skip = (ModStatus.DONE, ModStatus.SKIPPED, ModStatus.ERROR)
            with nexus.NXM.hold():
                for pm in targets:
                    mod = pm.build_mod
                    try:
                        if self._stop_event.is_set():
                            return
                        mod_id = self._nexus_mod_id(mod)
                        if self._nexus_limit_msg:
                            return
                        if mod_id is None or pm.status in skip:
                            continue
                        try:
                            chosen = self._nexus_chosen(pm, mod_id, key)
                        except nexus.NexusRateLimited as e:
                            self._pause_nexus(str(e))
                            return
                        except Exception:
                            continue  # the download reports the real problem
                        for f in chosen:
                            link = self._await_nxm_click(pm, mod, mod_id, f["file_id"],
                                                         ahead=True)
                            if link is None:
                                if not self._stop_event.is_set():
                                    self._log(
                                        "Nexus: no click came in time, so the rest will "
                                        "ask when their turn comes.", "warning")
                                return
                            with self._nexus_lock:
                                self._nxm_links[(nexus.GAME_DOMAIN.get(mod.game, "kotor"),
                                                 mod_id, f["file_id"])] = link
                    finally:
                        with self._nexus_lock:
                            self._nxm_pending_mods.discard(mod.file_id)
        except Exception as e:
            self._log(f"Nexus click queue stopped: {e}", "warning")
        finally:
            with self._nexus_lock:
                self._nxm_pending_mods.clear()
            self._nxm_queue_done.set()

    def _link_for(self, pm: PipelineMod, mod, mod_id: int, file_id: int):
        """A Nexus link for this file: one clicked ahead, else wait for the
        queue to reach it, else ask now. None if stopped or not clicked."""
        from scraper import nexus
        k = (nexus.GAME_DOMAIN.get(mod.game, "kotor"), mod_id, file_id)
        announced = False
        while not self._stop_event.is_set():
            with self._nexus_lock:
                link = self._nxm_links.pop(k, None)
                queued = (not self._nxm_queue_done.is_set()
                          and mod.file_id in self._nxm_pending_mods)
            if link is not None:
                if announced:
                    # Clear "Waiting for your click": the download starts now.
                    self._set_status(pm, ModStatus.DOWNLOADING)
                return link
            if not queued:
                break
            if not announced:
                self._set_status(pm, ModStatus.DOWNLOADING, "Waiting for your click on Nexus")
                announced = True
            self._stop_event.wait(0.5)
        if self._stop_event.is_set():
            return None
        return self._await_nxm_click(pm, mod, mod_id, file_id)

    def _await_nxm_click(self, pm: PipelineMod, mod, mod_id: int, file_id: int,
                         ahead: bool = False, expired: bool = False):
        """Open the mod's Nexus page and wait for the player to click "Mod manager
        download", which hands the app an nxm:// link. `ahead` means the click
        is being collected before this mod's download has started."""
        import webbrowser
        from scraper import nexus
        url = nexus.nxm_page_url(mod.game, mod_id, file_id)
        if ahead:
            self._log(
                f"Nexus: a page for \"{mod.name}\" is opening in your browser. "
                f"Click \"Mod manager download\" there; it downloads by itself later.",
                "warning")
        else:
            self._log(
                f"  Nexus free account: a page for \"{mod.name}\" is opening in your "
                f"browser. Click \"Mod manager download\" there and this will carry on "
                f"by itself.", "warning")
        self._log(f"  {url}", "muted")

        def open_page() -> None:
            try:
                webbrowser.open(url)
            except Exception:
                pass

        # The badge would otherwise read "Downloading" for up to 15 minutes.
        if not ahead or pm.status == ModStatus.PENDING:
            self._set_status(pm, ModStatus.DOWNLOADING,
                             "Nexus link expired, click again" if expired
                             else "Waiting for your click on Nexus")
        # The page opens only once the app holds nxm:// links, so the click works.
        link = nexus.NXM.wait(nexus.GAME_DOMAIN.get(mod.game, "kotor"), mod_id, file_id,
                              timeout=_NXM_CLICK_TIMEOUT, stop_event=self._stop_event,
                              on_waiting=open_page)
        if ahead:
            # Not downloading yet: put the badge back.
            if mod.file_id not in self._dl_started and pm.status == ModStatus.DOWNLOADING:
                self._set_status(pm, ModStatus.PENDING)
        elif link is not None:
            self._set_status(pm, ModStatus.DOWNLOADING)
        return link

    def _download_from_nexus(self, pm: PipelineMod, dest_dir: Path, progress,
                             keep_names, ignore_names) -> "list[Path] | None":
        """Download a Nexus Mods file. Returns None after flagging the mod failed."""
        import urllib.error
        import config as cfg
        from scraper import nexus

        mod = pm.build_mod

        def fail(msg: str) -> None:
            pm.error = msg
            self._set_status(pm, ModStatus.ERROR, msg)
            self._log(f"  {msg}", "error")
            return None

        if self._nexus_limit_msg:
            pm.error = self._nexus_limit_msg
            self._set_status(pm, ModStatus.ERROR, "Paused: Nexus limit reached, press Install later")
            return None
        mod_id = self._nexus_mod_id(mod)
        if mod_id is None:
            return fail(f"Could not find this mod's Nexus page ({mod.url or 'no link'}).")
        key = self._nexus_key()
        if not key:
            return fail("This mod is on Nexus Mods. Add your Nexus API key in "
                        "Settings so the app can download it.")
        try:
            chosen = self._nexus_chosen(pm, mod_id, key)
            if not chosen and self._stop_event.is_set():
                return None
            if not chosen and mod.directives.companion_files:
                self._set_status(pm, ModStatus.SKIPPED)
                self._log("  Skipped: none of these patches are for mods you use.", "muted")
                return None
            if not chosen:
                return fail("Nexus lists no downloadable file for this mod.")
            archives = []
            for f in chosen:
                self._log(f"  Nexus: {f.get('file_name') or f.get('name')}")
                args = dict(progress_callback=progress, cancel_event=self._stop_event,
                            pause_event=self._pause_event)
                try:
                    archives.append(nexus.download_file(
                        mod.game, mod_id, f["file_id"], dest_dir, key, **args))
                except nexus.NexusAuthError as e:
                    if not e.free_account:
                        raise
                    timed_out = ("Waiting for the Nexus download button timed out "
                                 "(or the install was stopped). Press Install to try again.")
                    link = self._link_for(pm, mod, mod_id, f["file_id"])
                    if link is None:
                        return fail(timed_out)
                    try:
                        archives.append(nexus.download_file(
                            mod.game, mod_id, f["file_id"], dest_dir, key,
                            nxm_key=link.key, nxm_expires=link.expires, **args))
                    except nexus.NexusAuthError as e2:
                        if not e2.free_account:
                            raise
                        # A link clicked ahead can expire before its turn.
                        self._log("  That Nexus link expired before its turn, so "
                                  "asking again.", "warning")
                        link = self._await_nxm_click(pm, mod, mod_id, f["file_id"],
                                                     expired=True)
                        if link is None:
                            return fail(timed_out)
                        archives.append(nexus.download_file(
                            mod.game, mod_id, f["file_id"], dest_dir, key,
                            nxm_key=link.key, nxm_expires=link.expires, **args))
            return archives
        except nexus.NexusAuthError as e:
            return fail(str(e))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                return fail("Nexus rejected your API key. Check it in Settings.")
            return fail(f"Nexus returned an error (HTTP {e.code}).")
        except nexus.NexusRateLimited as e:
            self._pause_nexus(str(e))
            return fail(str(e))
        except (nexus.NexusDownloadError, urllib.error.URLError, OSError) as e:
            return fail(f"Nexus download failed: {e}")

    def _pause_nexus(self, msg: str) -> None:
        """Nexus said the account is over its limit: stop asking it for more this
        run. Other sites carry on, and the paused mods download on the next Install."""
        with self._nexus_lock:
            if self._nexus_limit_msg:
                return
            self._nexus_limit_msg = msg
        self._log(f"Nexus: {msg} The other downloads carry on; the remaining "
                  f"Nexus mods are paused until then.", "warning")

    # Cache bookkeeping for downloaded archives -------------------------------

    _CACHE_MANIFEST = ".downloads.json"

    def _write_cache_manifest(self, dest_dir: Path, archives: list[Path], sources=None) -> None:
        """Record which files make up a completed download, in page order."""
        try:
            (dest_dir / self._CACHE_MANIFEST).write_text(
                json.dumps({"files": [a.relative_to(dest_dir).as_posix() for a in archives],
                            "sources": sources}),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _cached_archives(self, dest_dir: Path) -> list[Path]:
        """
        Return the cached archives for a mod, or [] when the cache must not be
        trusted (missing/partial files) so the download runs again.

        With a manifest the exact recorded set is required, in page order - a
        multi-file download that failed halfway is re-fetched instead of being
        silently installed incomplete. Without a manifest (downloads from
        older versions) fall back to "every complete file in the folder".
        """
        manifest = dest_dir / self._CACHE_MANIFEST
        if manifest.exists():
            try:
                names = json.loads(manifest.read_text(encoding="utf-8")).get("files", [])
            except (OSError, ValueError):
                names = []
            files = [dest_dir / n for n in names]
            if files and all(f.is_file() and f.stat().st_size > 0 for f in files):
                return files
            return []
        # Legacy cache (no manifest). Only files count as archives: a big
        # extracted folder can have a non-zero st_size on NTFS, so a size
        # check alone would treat it as an archive and later fail with
        # Permission denied.
        return sorted(
            [f for f in dest_dir.iterdir()
             if f.is_file() and not f.name.startswith(".")
             and not f.name.endswith(".part") and f.stat().st_size > 0],
            key=lambda f: f.name,
        )

    def _filter_cached(self, cached: list[Path], mod: BuildMod) -> list[Path]:
        """Apply the guide's keep/ignore download filters to cached archives."""
        from scraper.deadlystream import (download_name_excluded,
                                          select_keep_matches)
        dirs = mod.directives
        names = [c.name for c in cached]
        # Other versions of a file the guide names stay on offer.
        keep = set(with_versions(select_keep_matches(names, dirs.download_only) or names, names))
        out = []
        for c in cached:
            if c.name not in keep:
                self._log(f"  Cached {c.name} skipped (build guide keeps "
                          f"{', '.join(dirs.download_only)})", "muted")
                continue
            if dirs.download_ignore and download_name_excluded(
                    c.name, dirs.download_ignore):
                self._log(f"  Cached {c.name} skipped (build guide says not "
                          f"to download it)", "muted")
                continue
            out.append(c)
        return out

    def _migrate_encoded_cache_names(self, dest_dir: Path) -> None:
        """
        Rename percent-encoded leftovers from older versions (e.g.
        'HR%20Menu%20Patch.zip') to their decoded names. Those names broke
        build-guide file matching and inflated nested paths; new downloads are
        decoded, but cached files kept the old names forever.
        """
        try:
            entries = list(dest_dir.iterdir())
        except OSError:
            return
        for f in entries:
            if not f.is_file() or "%" not in f.name:
                continue
            decoded = unquote(f.name)
            if decoded == f.name:
                continue
            decoded = re.sub(r'[<>:"/\\|?*]', "_", decoded)
            target = f.with_name(decoded)
            try:
                if target.exists():
                    # A decoded copy was downloaded next to the stale encoded
                    # one; keep the decoded file, drop the duplicate.
                    f.unlink()
                else:
                    f.rename(target)
            except OSError:
                continue

    def _worth_unpacking(self, pm: PipelineMod) -> bool:
        return bool(pm.archive_paths and not pm.unpacked and not self._stop_event.is_set()
                    and pm.status not in (ModStatus.ERROR, ModStatus.SKIPPED)
                    and pm.build_mod.directives.tool_step != "laa")

    def _unpack(self, pm: PipelineMod) -> None:
        """Unpack a mod's downloads and work out how each installs. Changes nothing
        in the game and never raises, so it can run ahead of the mod's turn."""
        mod = pm.build_mod
        pm.extracted_paths, pm.plans = [], []
        pm.unpack_error, pm.unpack_log = "", []

        def log(msg: str, tag: str = "") -> None:
            pm.unpack_log.append((msg, tag))

        try:
            # Stale caches may still hold bundled translation patches for other
            # languages (new downloads already filter them). Never install those:
            # e.g. K1CP's Russian patch would overwrite an English game's credits
            # font, and Manaan Fast Travel would be patched in five languages.
            if len(pm.archive_paths) > 1:
                from scraper.deadlystream import is_other_language_file
                keep = [a for a in pm.archive_paths
                        if not is_other_language_file(a.name, self._language)]
                if keep and len(keep) < len(pm.archive_paths):
                    for a in pm.archive_paths:
                        if a not in keep:
                            log(f"  Skipped {a.name} (translation patch for "
                                f"another language)", "muted")
                    pm.archive_paths = keep

            # A companion entry is all patches, already in the guide's order.
            if not mod.directives.companion_files:
                self._order_main_before_patch(pm, log)

            loose_files: list[Path] = []
            for archive in pm.archive_paths:
                if archive.is_dir():
                    pm.extracted_paths.append(archive)      # added by the player as a folder
                elif archive.suffix.lower() in _ARCHIVE_SUFFIXES:
                    # A file the player added stays where it is; only its unpacked
                    # copy goes in the downloads folder.
                    dest = (self._mod_dir(pm) / unquote(archive.stem)
                            if mod.source_host == "local" else None)
                    if not (dest or archive.parent / unquote(archive.stem)).exists():
                        _check_space(dest or archive.parent, _unpacked_size(archive), mod.name)
                    extracted = extract(archive, dest) if dest else extract(archive)
                    pm.extracted_paths.append(extracted)
                    log(f"  Extracted: {extracted.name}")
                else:
                    # Loose mod file distributed without an archive wrapper (e.g. a
                    # .tga texture). Queue it for direct copy rather than extraction.
                    loose_files.append(archive)

            if loose_files:
                loose_dir = (self._mod_dir(pm) if mod.source_host == "local"
                             else pm.archive_paths[0].parent) / "_loose"
                loose_dir.mkdir(parents=True, exist_ok=True)
                for f in loose_files:
                    shutil.copy2(f, loose_dir / f.name)
                pm.extracted_paths.append(loose_dir)
                log(f"  Loose files: {', '.join(f.name for f in loose_files)}")

            if not self._asks_for_cutscenes(pm):
                pm.plans = [self._game_base_plan(pm, ep) or detect(ep)
                            for ep in pm.extracted_paths]
        except Exception as e:
            pm.unpack_error = str(e) or type(e).__name__
        pm.unpacked = True

    def _game_base_plan(self, pm: PipelineMod, root: Path) -> Optional[InstallPlan]:
        """The plan for a download that holds a whole game folder (Mobile TSLRCM):
        that folder's files go to the same place in the game. None for any other."""
        base = pm.build_mod.directives.game_base
        if not base:
            return None
        for language in (_MOBILE_LANGUAGES.get(self._language[:2].lower(), "english"), "english"):
            folder = resolve_ci(root, base.format(language=language))
            if folder.is_dir():
                files = sorted(f for f in folder.rglob("*") if f.is_file())
                return InstallPlan(InstallMethod.DIRECT_COPY, folder, file_mappings=[
                    ModFileMapping(f, f.relative_to(folder).as_posix()) for f in files])
        return None

    @staticmethod
    def _asks_for_cutscenes(pm: PipelineMod) -> bool:
        return (pm.build_mod.file_id in _CUTSCENE_IDS
                and pm.build_mod.source_host == "deadlystream")

    def _extract_and_install(self, pm: PipelineMod) -> None:
        """Extract downloaded archives then detect and install the mod. Called sequentially."""
        if self._stop_event.is_set() or pm.status == ModStatus.SKIPPED:
            return

        if texture_dedupe.is_cleanup_step(pm.build_mod.name):
            return          # handled by _run_texture_cleanup at the end of the run

        if pm.build_mod.directives.tool_step == "lowercase":
            return          # handled by _run_lowercase_names, after everything else

        if pm.build_mod.directives.tool_step == "laa":
            self._tool_mods.append(pm)
            return

        if not pm.unpacked:
            self._set_status(pm, ModStatus.EXTRACTING)
        if self._unpacker:
            self._unpacker.finish(pm)       # also frees its place in the queue
        elif not pm.unpacked:
            self._unpack(pm)
        pm.unpacked = False         # a retry starts from the archives again
        for msg, tag in pm.unpack_log:
            self._log(msg, tag)
        if pm.unpack_error:
            pm.error = pm.unpack_error
            self._set_status(pm, ModStatus.ERROR, pm.error[:1500])
            self._log(f"  Extraction failed: {pm.error}", "error")
            return

        if self._stop_event.is_set():
            return

        # ---- Detect + install each extracted payload ----
        if self._asks_for_cutscenes(pm):
            from installer.cutscene_options import prepare_cutscenes
            def ask(title, body, options):
                self._set_status(pm, ModStatus.READY, "Waiting for your cutscene options")
                return self.confirm(f"{pm.build_mod.name}: {title}", body, options)
            try:
                payloads = [(root, "_mods_" in archive.name.lower())
                            for root, archive in zip(pm.extracted_paths, pm.archive_paths)]
                plan = prepare_cutscenes(payloads, ask)
            except ValueError as e:
                self._flag_manual(pm, ManualInstallRequired(pm.extracted_paths[0], str(e)))
                return
            if plan is None:
                self._set_status(pm, ModStatus.SKIPPED)
                return
            pm.plans = [plan]

        if not pm.plans:
            pm.error = "There was nothing to install in this mod's download."
            self._set_status(pm, ModStatus.ERROR, pm.error)
            self._log(f"  {pm.error}", "error")
            return

        # Honour build-guide nuance: re-order so a "run the patch first" mod
        # applies its patcher before its loose files, and surface the steps we
        # can't safely automate (multi-run, required external patches).
        dirs = pm.build_mod.directives

        # A mod whose prerequisite is genuinely absent installs wrongly rather
        # than failing loudly (patches land on files that aren't there, options
        # get picked for a mod that isn't installed), so hold it back instead.
        unmet = self._unmet_requirements(pm)
        if unmet and not self._done_by_hand(pm, unmet):
            self._set_status(pm, ModStatus.SKIPPED)
            for reason in self._why_unmet(unmet):
                self._log(f"  Held back '{pm.build_mod.name}': {reason} "
                          f"Install that first, then run this mod again.", "warning")
            return

        # Edits of the game's program file run together at the end, in order.
        if dirs.tool_step:
            self._tool_mods.append(pm)
            self._set_status(pm, ModStatus.READY, "Done with the program file patches")
            return

        # Some steps genuinely cannot be automated (interactive .bat files, a
        # patcher that would break a Steam executable). Say so rather than
        # doing something destructive.
        if getattr(dirs, "manual_only", False):
            reason = getattr(dirs, "manual_reason", "") or "This mod needs manual steps."
            self._log(f"  '{pm.build_mod.name}' needs a manual step: {reason}", "warning")
            self._manual_left.append((pm.build_mod.name, reason))
            self._flag_manual(pm, ManualInstallRequired(
                pm.plans[0].mod_root if pm.plans else pm.extracted_paths[0],
                reason))
            return

        if not self._leave_out_covered_files(pm, dirs):
            return

        dirs = self._options_for_present_mods(pm, dirs)
        self._add_extra_files(pm, dirs)
        self._apply_build_guide_order(pm, dirs)
        self._log_build_guide_notes(pm, dirs)
        self._apply_pre_delete(pm, dirs)
        self._apply_pre_patch_delete(pm, dirs)

        self._set_status(pm, ModStatus.INSTALLING)
        total = len(pm.plans)
        any_succeeded = False
        earlier_files = self._earlier_files(pm, dirs)
        manual: Optional[ManualInstallRequired] = None
        try:
            for i, plan in enumerate(pm.plans, 1):
                if total > 1:
                    self._log(f"  Component {i}/{total}: {plan.method.name}", "muted")
                else:
                    self._log(f"  Method: {plan.method.name}", "muted")
                self._install_progress(pm, (i - 1) / total, f"{plan.method.name} ({i}/{total})")
                self._prepare(pm, plan)
                if (dirs.only_named_files and not dirs.no_overwrite
                        and plan.method in (InstallMethod.OVERRIDE_COPY, InstallMethod.DIRECT_COPY,
                                            InstallMethod.MULTIPLE) and not loose_mappings(plan)):
                    if i == total and not any_succeeded:
                        raise InstallError("Could not find any of these files in the download: "
                                           + ", ".join(dirs.file_only))
                    continue
                pre = self._pre_install_snapshot(plan, pm)
                pm.patches, pm.inside = [], []
                kept = self._read_kept_files(dirs)
                try:
                    try:
                        self._install_one(pm, plan)
                    finally:
                        self._put_kept_files_back(kept)
                    any_succeeded = True
                except PatcherCancelled:
                    raise
                except PatcherError as e:
                    # A few mods are documented as reporting an error that is
                    # harmless (High Quality Blasters warns you to expect
                    # exactly one). Only those are allowed through; every other
                    # patcher failure still fails the mod.
                    if not getattr(dirs, "tolerate_patcher_errors", False):
                        raise
                    self._log(
                        f"  The installer reported an error that is expected for "
                        f"this mod: {str(e)[:200]}",
                        "muted")
                    any_succeeded = True
                except ManualInstallRequired as m:
                    if any_succeeded:
                        # Core mod already installed. This is a supplementary component
                        # (e.g. an optional language pack) - log a note but don't block.
                        name = plan.mod_root.name if plan.mod_root else f"component {i}"
                        self._log(
                            f"  Optional component '{name}' needs a manual step "
                            f"- skip it if it is a language pack or variant you do not need.",
                            "muted",
                        )
                    else:
                        manual = m
                    self._undo_displaced(pre)
                    continue
                except Exception:
                    self._undo_displaced(pre)
                    raise
                self._copy_after(plan, dirs)
                self._apply_rename_after(dirs)
                self._apply_post_delete(dirs)
                self._set_aside_twins(pm, plan, pre)
                self._record_install(pm, plan, pre)
                self._install_progress(pm, i / total, "Done")

            if manual is not None:
                self._flag_manual(pm, manual)
            else:
                self._remove_leftovers(pm, earlier_files)
                pm.options_run = pm.options_run or []
                self._set_status(pm, ModStatus.DONE)
                note = f" via {pm.strategy_used}" if pm.strategy_used else ""
                self._log(f"  Installed.{note}", "success")
        except InstallError as e:
            self._set_status(pm, ModStatus.ERROR, str(e)[:1500])
            self._log(f"  Install error: {e}", "error")
            pm.error = str(e)
        except PatcherCancelled as e:
            pm.error = ("You stopped the install while this mod was changing the game, so its "
                        "changes were undone. It is not installed."
                        if getattr(e, "undone", False) else
                        "You stopped the install while this mod was changing the game, so it "
                        "is only partly installed. Install it again before you play.")
            self._set_status(pm, ModStatus.ERROR, pm.error)
            self._log(f"  {pm.error}", "warning")
        except PatcherError as e:
            self._set_status(pm, ModStatus.ERROR, str(e)[:1500])
            self._log(f"  Patcher error: {e}", "error")
            pm.error = str(e)
        except Exception as e:
            self._set_status(pm, ModStatus.ERROR, str(e)[:1500])
            self._log(f"  Unexpected install error: {e}", "error")
            pm.error = str(e)

    def _options_for_present_mods(self, pm: PipelineMod, dirs):
        """Switch to the options for players who lack the mod the usual ones need."""
        pm.run_options = None
        if not dirs.options_without or dirs.options_without[0] in self._installed_ids():
            return dirs
        dirs = copy.copy(dirs)
        dirs.multi_run_options = pm.run_options = list(dirs.options_without[1])
        return dirs

    def _add_extra_files(self, pm: PipelineMod, dirs) -> None:
        """Add the files the guide wants from folders next to the mod's Override
        folder. Done before the install is recorded, so an uninstall removes them."""
        if not dirs.also_copy:
            return
        added = []
        for plan in pm.plans:
            for p in [plan, *plan.sub_plans]:
                if p.method not in (InstallMethod.OVERRIDE_COPY, InstallMethod.DIRECT_COPY):
                    continue
                known = {m.source for m in p.file_mappings}
                for m in _collect_loose_files(p.mod_root):
                    rel = m.source.relative_to(p.mod_root).as_posix()
                    if any(_path_matches(rel, e) for e in dirs.also_copy):
                        if m.source not in known:
                            p.file_mappings.append(m)
                        added.append(m.source.name)
        if added:
            self._log(f"  Build guide: also installing {', '.join(added)}", "muted")
        else:
            self._log(f"  Could not find the extra files the build guide asks for in "
                      f"'{pm.build_mod.name}' ({', '.join(dirs.also_copy)}).", "warning")

    def _leave_out_covered_files(self, pm: PipelineMod, dirs) -> bool:
        """
        Work out which of this mod's files the player's other mods already cover,
        so it does not replace them. Returns False when that cannot be known:
        installing anyway would undo those other mods.
        """
        pm.extra_except = []
        if not (dirs.cleanlist or dirs.file_except_if):
            return True
        present = self._present_mods(pm)
        for condition, files in dirs.file_except_if:
            if mod_matching.find(condition, present):
                pm.extra_except += files
        if dirs.cleanlist:
            try:
                entries = cleanlist.parse(cleanlist.fetch(dirs.cleanlist))
            except Exception as e:
                entries = []
                self._log(f"  Could not read the build guide's list: {e}", "muted")
            if not entries:
                pm.error = ("Could not get the build guide's list of files your other mods "
                            "already cover. Check your internet connection, then press "
                            "Install again.")
                self._set_status(pm, ModStatus.ERROR, pm.error)
                self._log(f"  {pm.error}", "error")
                return False
            skip, applied = cleanlist.files_to_skip(entries, present)
            pm.extra_except += skip
            self._log(f"  Build guide: leaving out {len(skip)} file(s) that these already "
                      f"cover: {'; '.join(applied)}", "muted")
        return True

    def _earlier_files(self, pm: PipelineMod, dirs) -> dict:
        """Loose files an earlier install of this mod left in the game."""
        # A mod that never overwrites skips its own files the second time, and
        # patchers do not list what they copy, so neither can be compared.
        if (not self._record_to_library or dirs.no_overwrite
                or any(self._is_patcher_plan(p) for plan in pm.plans
                       for p in [plan, *plan.sub_plans])):
            return {}
        from installer import mod_manager
        try:
            return mod_manager.loose_files_of(self._game_key, pm.build_mod.name,
                                              _library_ref(pm.build_mod))
        except Exception:
            return {}

    def _remove_leftovers(self, pm: PipelineMod, earlier: dict) -> None:
        now = {rel for plan in pm.plans for rel, _src in loose_mappings(plan)}
        if not earlier or not now:
            return
        from installer import mod_manager
        try:
            removed = mod_manager.remove_leftovers(
                self._game_key, self._game_path, pm.build_mod.name,
                _library_ref(pm.build_mod), earlier, now)
        except Exception as e:   # tidying up must never fail an install
            self._log(f"    (could not tidy up the earlier install: {e})", "muted")
            return
        if removed:
            self._log(f"    Removed {len(removed)} file(s) left by an earlier install of "
                      f"this mod: {', '.join(removed[:5])}"
                      + (f" +{len(removed) - 5} more" if len(removed) > 5 else ""), "muted")

    def _drop_patches_for_absent_mods(self, pm: PipelineMod, plan: InstallPlan, dirs) -> None:
        """In an archive of mixed patches, keep the folders for the player's mods."""
        if mod_matching.patch_subject(plan.mod_root.name):
            return      # a patch for one mod, chosen before the download
        present = self._present_mods(pm)
        for p in [plan, *plan.sub_plans]:
            keep, dropped = [], set()
            for m in p.file_mappings:
                try:
                    rel = m.source.relative_to(plan.mod_root).as_posix()
                except ValueError:
                    rel = m.source.name
                if mod_matching.unwanted_folder(rel, dirs.companion_skip, present):
                    dropped.add(rel.rsplit("/", 1)[0])
                else:
                    keep.append(m)
            p.file_mappings = keep
            for folder in sorted(dropped):
                self._log(f"    Not needed for your mods: {folder}", "muted")

    def _flag_manual(self, pm: PipelineMod, manual: ManualInstallRequired) -> None:
        """Mark a mod as needing a manual install and hand the UI the details."""
        mod = pm.build_mod
        folder = str(manual.mod_root) if manual.mod_root else ""
        self._set_status(pm, ModStatus.MANUAL, folder)
        self._log(
            f"  This mod can't be installed automatically - it needs a few manual "
            f"steps. Its files are ready in: {folder}", "warning")
        if manual.readme:
            self._log("  Follow the mod's own instructions (readme shown in the app).", "muted")
        if self._on_manual:
            self._on_manual(mod.file_id, mod.name, folder, manual.readme or "")

    def _install_one(self, pm: PipelineMod, plan: InstallPlan) -> None:
        game_path = self._game_path
        mod = pm.build_mod
        dirs = self._directives_for(pm)
        self._prepare(pm, plan)

        def log_cb(msg: str) -> None:
            self._log(f"    {msg}", "muted")

        method = plan.method

        # ---- Patchers: the options are settled first, then run one by one ----
        if self._is_patcher_plan(plan):
            self._run_patches(pm, plan, self._patch_runs(pm, plan, dirs), dirs, log_cb)
            self._apply_compat_patches(pm, plan)

        # ---- TLK replacement / multi-variant ----
        elif method in (InstallMethod.TLK_REPLACE, InstallMethod.MULTI_VARIANT):
            self._log(f"    TLK variant: {plan.tlk_variants[0][0]}", "muted")
            install(plan, game_path, log_cb)
            pm.strategy_used = "tlk_copy"

        # ---- Override / Direct copy / Multiple ----
        elif method in (InstallMethod.OVERRIDE_COPY, InstallMethod.DIRECT_COPY, InstallMethod.MULTIPLE):
            install(plan, game_path, log_cb)
            self._remove_dds_conflicts(plan)
            # Apply any patcher-based compat patches in subfolders (e.g. Ebon Hawk K1
            # "Compatibility Patches" folder). Loose-file subfolders are already
            # included by _collect_loose_files and don't need a separate pass.
            self._apply_compat_patches(pm, plan, patcher_only=True)
            pm.strategy_used = "file_copy"

        # ---- Standalone game-binary patcher (e.g. 3C-FD Patcher, fog fixes) ----
        elif method == InstallMethod.GAME_PATCHER:
            import subprocess
            exe = plan.tslpatcher_exe
            if not exe or not exe.exists():
                raise ManualInstallRequired(plan.mod_root, plan.readme_text)
            # Put game folder on clipboard so user can paste it when prompted.
            try:
                subprocess.run(
                    ["clip"], input=str(self._game_path),
                    text=True, check=False, capture_output=True,
                )
            except Exception:
                pass
            self._set_status(pm, ModStatus.WAITING_PATCHER)
            self._log(
                f"  [Game Patcher] Opening {exe.name} to apply game-level patches.\n"
                f"    Your game folder is on the clipboard: {self._game_path}\n"
                f"    Select your game executable in the patcher window and apply the patches.",
                "warning",
            )
            subprocess.Popen([str(exe)], cwd=str(exe.parent))
            raise ManualInstallRequired(plan.mod_root, plan.readme_text)

        # ---- Manual ----
        elif method == InstallMethod.MANUAL:
            raise ManualInstallRequired(plan.mod_root, plan.readme_text)

    @staticmethod
    def _directives_for(pm: PipelineMod):
        """The guide's instructions for a mod, adjusted to the player's other mods."""
        dirs = pm.build_mod.directives
        if pm.extra_except or pm.run_options is not None:
            dirs = copy.copy(dirs)
            if pm.extra_except:
                dirs.file_except = _dedupe_keep_order([*dirs.file_except, *pm.extra_except])
            if pm.run_options is not None:
                dirs.multi_run_options = pm.run_options
        return dirs

    @staticmethod
    def _patch_data(plan: InstallPlan, exe: "Path | None") -> "Path | None":
        """The tslpatchdata folder a patcher plan runs from."""
        if plan.tslpatchdata and plan.tslpatchdata.is_dir():
            return plan.tslpatchdata
        return find_tslpatchdata(exe.parent) if exe else None

    def _prepare(self, pm: PipelineMod, plan: InstallPlan) -> None:
        """
        Settle which files a loose-file mod copies.

        This comes before the install is recorded. Otherwise files the guide
        leaves out would be listed as this mod's, and removing the mod would
        delete another mod's copy of them.
        """
        if plan.prepared:
            return
        plan.prepared = True
        dirs = self._directives_for(pm)
        if plan.method in (InstallMethod.TLK_REPLACE, InstallMethod.MULTI_VARIANT):
            self._choose_tlk(pm, plan, dirs)
        elif plan.method not in (InstallMethod.OVERRIDE_COPY, InstallMethod.DIRECT_COPY,
                                 InstallMethod.MULTIPLE):
            return
        if dirs.companion_files:
            self._drop_patches_for_absent_mods(pm, plan, dirs)
        self._apply_file_selection(plan, dirs)
        self._choose_folders(pm, plan)
        self._choose_extra_folders(pm, plan, dirs)
        self._choose_between_mods(pm, plan, dirs)
        self._apply_renames(plan, dirs)
        skipped = self._apply_no_overwrite(plan, dirs, self._game_path)
        if skipped:
            self._log(f"    Left {skipped} existing file(s) alone (this mod must not "
                      f"overwrite).", "muted")

    # Choices the build guide does not make ------------------------------------

    @staticmethod
    def _is_players_own(mod: BuildMod) -> bool:
        """A mod the player added, so there is no guide entry checked by hand. In the
        official builds a question is only asked when the guide leaves it to them."""
        return mod.build_key not in build_overrides.BUILD_OVERRIDES

    def _pick(self, pm: PipelineMod, what: str, body: str, options: list[str]) -> "int | None":
        """Ask which of a mod's options to use. None when the question is closed."""
        before = pm.status
        self._set_status(pm, ModStatus.READY, "Waiting for you to pick an option")
        answer = self.confirm(f"{pm.build_mod.name}: {what}", body, options)
        self._set_status(pm, before)
        if answer not in options:
            return None
        self._log(f"    You chose: {answer}")
        return options.index(answer)

    def _choose_folders(self, pm: PipelineMod, plan: InstallPlan) -> None:
        for p in [plan, *plan.sub_plans]:
            for choice in folder_choices(p):
                picked = self._follow_choice(pm, choice.names)
                if picked is not None:
                    use_folder(p, choice, choice.names[picked])
                    self._log(f"    Using {choice.names[picked]}, to match the option you "
                              f"picked earlier.", "muted")
                elif self._is_players_own(pm.build_mod) or pm.build_mod.directives.player_choice:
                    picked = self._pick(
                        pm, "which version?",
                        "These folders in the mod hold different versions of the same files. "
                        "Pick the one you want. If you close this, the last one is used.",
                        choice.names)
                    if picked is not None:
                        use_folder(p, choice, choice.names[picked])
                if picked is None:
                    self._log(f"    {', '.join(choice.names)} hold versions of the same "
                              f"files. Where they clash, {choice.names[-1]} is used.", "muted")

    def _choose_extra_folders(self, pm: PipelineMod, plan: InstallPlan, dirs) -> None:
        """Ask about the mod's optional folders, and leave out the unwanted ones."""
        plans = [plan, *plan.sub_plans]
        for folder in dirs.optional_folders:
            def inside(p: InstallPlan, m: ModFileMapping) -> bool:
                return folder.lower() in [d.lower() for d in _rel_parts(m, p.mod_root)[:-1]]
            if not any(inside(p, m) for p in plans for m in p.file_mappings):
                continue
            wanted = self._pick(
                pm, f"add the optional {folder} folder?",
                f"The {folder} folder is an optional extra. The mod itself is installed "
                f"either way. If you close this, it is left out.",
                ["No, leave it out", "Yes, add it"]) == 1
            if not wanted:
                for p in plans:
                    p.file_mappings = [m for m in p.file_mappings if not inside(p, m)]
                self._log(f"    Left out the optional {folder} folder.", "muted")

    def _textures_of(self, refs: list[str]) -> dict[str, tuple[str, list[str]]]:
        """{texture, without its format: (mod, [paths])} that these mods have in the game."""
        out: dict[str, tuple[str, list[str]]] = {}
        for im in self._library():
            if not im.enabled or str(im.source_ref) not in refs:
                continue
            for f in im.deployed_files:
                path = Path(f.rel_path.lower())
                if path.suffix in _TEXTURES:
                    _, paths = out.setdefault(path.with_suffix("").as_posix(), (im.name, []))
                    paths.append(f.rel_path)
        return out

    def _choose_between_mods(self, pm: PipelineMod, plan: InstallPlan, dirs) -> None:
        """
        Ask whose textures to keep when this mod is an alternative to earlier ones.

        The same texture can be a .tga in one mod and a .tpc in the other. Those do
        not replace each other, and the clean-up at the end keeps the .tga whoever
        made it, so without this the result is a mix that nobody picked.
        """
        pm.replaces = []
        theirs = self._textures_of(dirs.alternative_to) if dirs.alternative_to else {}

        def key(m: ModFileMapping) -> str:
            return Path(m.dest_relative.lower()).with_suffix("").as_posix()
        plans = [plan, *plan.sub_plans]
        mine = {key(m) for p in plans for m in p.file_mappings
                if Path(m.dest_relative).suffix.lower() in _TEXTURES}
        shared = sorted(mine & set(theirs))
        if not shared:
            return
        others = " and ".join(dict.fromkeys(theirs[s][0] for s in theirs if s in mine))
        memo = (pm.build_mod.file_id, "alternative")
        if memo not in self._options_picked:        # a retry does not ask again
            self._options_picked[memo] = self._pick(
                pm, "whose effects do you want?",
                f"{pm.build_mod.name} has its own version of {len(shared)} effect(s) you already "
                f"have from {others}. Everything else in it is added either way. If you close "
                f"this, {pm.build_mod.name} is used.",
                [f"Use {pm.build_mod.name}", f"Keep {others}"]) or 0
        if self._options_picked[memo] == 1:
            for p in plans:
                p.file_mappings = [m for m in p.file_mappings if key(m) not in shared]
            self._log(f"    Kept {len(shared)} effect(s) from {others}.", "muted")
        else:
            now = {m.dest_relative.lower() for p in plans for m in p.file_mappings}
            pm.replaces = [rel for s in shared for rel in theirs[s][1] if rel.lower() not in now]
            self._log(f"    Replacing {len(shared)} effect(s) from {others}.", "muted")

    def _set_aside_twins(self, pm: PipelineMod, plan: InstallPlan, pre: dict) -> None:
        """Take out the other mod's textures this mod has in another format. They are
        kept, and come back when this mod is removed."""
        if not pm.replaces or not pre or pre.get("baked"):
            return
        from installer import mod_manager
        twins = [r for r in pm.replaces if resolve_ci(self._game_path, r).is_file()]
        pm.replaces = []
        done = pre["set_aside"] = mod_manager.set_aside(self._game_key, self._game_path, twins)
        left = [Path(r).name for r in twins if r not in done]
        if left:
            self._log(f"    Could not take out {len(left)} texture(s) this mod replaces: "
                      f"{', '.join(left)}", "warning")

    def _follow_choice(self, pm: PipelineMod, names: list[str]) -> "int | None":
        """The one of these that goes with an option picked in a mod this one is for,
        such as the icons for the robe colour the player chose."""
        about = f"{pm.build_mod.name}. {pm.build_mod.directives.raw}"
        for name, chosen in self._other_choices(pm):
            if chosen and patch_options.mentions(about, name):
                picked = patch_options.same_choice(names, chosen)
                if picked is not None:
                    return picked
        return None

    def _choose_tlk(self, pm: PipelineMod, plan: InstallPlan, dirs) -> None:
        """Keep only the dialog.tlk to install, so the library knows which it was."""
        if len(plan.tlk_variants) < 2:
            return
        names = [label for label, _ in plan.tlk_variants]
        best = match_option_index(names, dirs, pm.build_mod.option_hint)
        if best is None:
            best = patch_options.recommended(names, dirs.raw)
        picked = best
        if dirs.player_choice or (best is None and self._is_players_own(pm.build_mod)):
            order = [best or 0, *(i for i in range(len(names)) if i != (best or 0))]
            labels = [names[i] for i in order]
            why = "If you close this, the first one is used."
            if best is not None:
                labels[0] += " - recommended"
                why = ("The first one is what the build guide recommends, and is used if you "
                       "close this.")
            at = self._pick(pm, "which version?", "This mod has several versions of the game's "
                            f"text. Pick the one you want. {why}", labels)
            picked = order[at or 0]
        plan.tlk_variants = [plan.tlk_variants[picked or 0]]

    # Which patcher options to run --------------------------------------------------

    def _patch_runs(self, pm: PipelineMod, plan: InstallPlan, dirs, ask: bool = True) -> list[int]:
        """
        The options of a patcher mod to run, in order, each at most once.

        A patch adds to the game's files, so running one twice adds everything
        twice. An option the guide names but the mod does not have is therefore
        left out: it never turns into another run of the first one.
        """
        options = plan.namespaces
        if len(options) < 2:
            return [0]
        hint = pm.build_mod.option_hint

        def find(d, legacy: str = "") -> "int | None":
            found = match_option_index([f"{ns.key} {ns.name}" for ns in options], d, legacy)
            return found if found is not None else match_option_index(
                [f"{ns.name} {ns.description}" for ns in options], d, legacy)

        # The guide lists the runs ("" is the main option).
        if dirs.multi_run_options:
            runs = []
            for name in dirs.multi_run_options:
                d = copy.copy(dirs)
                d.prefer_compatible, d.namespace_preferences = False, [name]
                at = find(d) if name else 0
                if at is None:      # "K1CP" in the guide, "KOTOR 1 Community Patch" in the mod
                    same = [i for i, ns in enumerate(options)
                            if mod_matching.words(name) == mod_matching.words(ns.name) != set()]
                    at = same[0] if len(same) == 1 else None
                if at is None:
                    self._log(f"    This mod has no option called '{name}', so that step was "
                              f"left out.", "warning")
                elif at not in runs:
                    runs.append(at)
            if runs:
                return runs

        usable = [i for i, ns in enumerate(options) if not patch_options.is_uninstall(ns.name)]
        addons = [i for i in usable
                  if patch_options.is_addon(options[i].name, options[i].description)]
        main = [i for i in usable if i not in addons]
        if not main:
            main, addons = usable or list(range(len(options))), []

        def by_name(advice):
            return advice([options[i].name for i in main], dirs.raw)

        rule = build_overrides.lookup(pm.build_mod.build_key, pm.build_mod.file_id)
        named = find(dirs, hint)
        if named in addons and rule.get("namespace_preferences") and rule.get("multi_run") is False:
            self._log(f"    Option: only {options[named].name}, as the build guide says", "muted")
            return [named]
        best = named if named in main else None
        if best is None:
            at = by_name(patch_options.recommended)
            best = None if at is None else main[at]
        # Asked when the guide leaves it to the player, in so many words or by
        # offering another option to those who like it better. A rule checked by
        # hand can say that a pick is settled, because other mods build on it.
        choice = dirs.player_choice
        if rule.get("player_choice") is not False:
            both, usual = by_name(patch_options.offered)
            choice = choice or both
            if usual is not None:
                best = main[usual]
        screen = patch_options.for_screen([options[i].name for i in main], self._screen_resolution)

        if len(main) == 1:
            first = main[0]
        elif screen is not None:
            first = main[screen]
        elif best is None and (dirs.multi_run or named in addons) and not choice:
            first = main[0]     # "install the main option, then ..."
        elif ask and (best is None or choice):
            first = self._pick_option(pm, plan, main, best)
        else:
            first = main[0] if best is None else best
        # "Install the main option, then re-run for X": X is the second step, and
        # fails on its own. A version made for the community patch is not one.
        for_patch = dirs.prefer_compatible and best is not None and any(
            t in options[best].name.lower() for t in _COMPAT_TOKENS)
        runs = []
        if dirs.multi_run and best == first != main[0] and not for_patch and not choice:
            self._log(f"    Build guide: installing the main option first, then "
                      f"re-running for '{options[first].name}'.", "muted")
            first, runs = main[0], [first]

        served: set[str] = set()    # one mod can have extras in several versions
        taste: dict[int, str] = {}
        asked = self._ask_option_questions(pm, plan, addons, dirs) if ask else None
        if asked is not None:
            runs += asked
        handled = {name.lower() for _, _, answers in dirs.option_questions for _, name in answers}
        handled |= {name.lower() for name in dirs.option_except}
        for i in sorted(addons, key=lambda i: i != named):
            if options[i].name.lower() in handled:
                continue
            takes = self._takes_addon(pm, options[i], dirs, ask, i == named, served)
            if takes is True:
                runs.append(i)
            elif takes and asked is None:
                taste[i] = takes
        runs = sorted(runs + self._pick_extras(pm, plan, taste))
        out = [first, *(i for i in runs if i != first)]
        self._log(f"    Option: {', then '.join(options[i].name for i in out)}", "muted")
        left = [options[i].name for i in addons if i not in out]
        if left and ask:
            self._log(f"    Not added: {', '.join(left)}", "muted")
        return out

    def _takes_addon(self, pm: PipelineMod, option, dirs, ask: bool, named: bool,
                     served: "set[str]") -> "bool | str":
        """Whether to run an option that goes on top of the main one, or "ask" or
        "suggest" when that is for the player to say. `named`: it is the one the
        guide's instructions point at."""
        if not ask:
            return named
        own = self._is_players_own(pm.build_mod)
        if patch_options.is_patch(option.name, option.description):
            if dirs.multi_run or own:
                return self._wants_addon(pm, option, dirs) or (
                    named and patch_options.recommended([option.name], dirs.raw) == 0)
            return named
        if self._follows_choice(pm, option, dirs)[0]:
            return True
        other = self._extra_for(pm, option) if dirs.multi_run or own else ""
        if other:
            new = other not in served
            served.add(other)
            return new
        advice = patch_options.extra_advice(option.name, dirs.raw)
        return True if advice == "add" else advice or ("ask" if own else False)

    def _pick_extras(self, pm: PipelineMod, plan: InstallPlan, taste: "dict[int, str]") -> list[int]:
        """Ask which optional extras to add: one question, repeated only while the
        player keeps adding. One the guide recommends is added unless they say no."""
        if not taste:
            return []
        memo = (pm.build_mod.file_id, "extras", patch_guard.fingerprint(
            plan.namespaces[min(taste)].ini_path))
        if memo in self._options_picked:
            return self._options_picked[memo]       # a retry does not ask again
        out: list[int] = []
        left = sorted(i for i, advice in taste.items() if advice == "ask")

        def about(among: list[int]) -> str:
            return "".join(f"\n\n{plan.namespaces[i].name}: {plan.namespaces[i].description}"
                           for i in among if plan.namespaces[i].description)
        for i in sorted(set(taste) - set(left)):
            answer = self._pick(pm, "add this optional extra?",
                                f"The build guide recommends {plan.namespaces[i].name}. It is "
                                f"added if you close this.{about([i])}",
                                ["Yes, add it - recommended", "No, leave it out"])
            if answer != 1:
                out.append(i)
        while left:
            none = "No, nothing else" if out else "No extras"
            answer = self._pick(pm, "add an optional extra?",
                                "The mod itself is installed either way. Pick an extra to add "
                                f"it. If you close this, nothing more is added.{about(left)}",
                                [none, *_unique([plan.namespaces[i].name for i in left])])
            if not answer:
                break
            out.append(left.pop(answer - 1))
        self._options_picked[memo] = out
        return out

    def _ask_option_questions(self, pm: PipelineMod, plan: InstallPlan, addons: list[int],
                              dirs) -> "list[int] | None":
        """The extras picked in the questions written for this mod. None when it has
        none of those questions, or its installer no longer has the options."""
        at = {plan.namespaces[i].name.lower(): i for i in addons}
        questions = [(what, usual, [(label, at[name.lower()]) for label, name in answers
                                    if name.lower() in at])
                     for what, usual, answers in dirs.option_questions]
        questions = [q for q in questions if q[2]]
        if not questions:
            return None
        out: list[int] = []
        for what, usual, answers in questions:
            memo = (pm.build_mod.file_id, what)
            if memo not in self._options_picked:    # a retry does not ask again
                picked = self._pick(pm, what, f"If you close this: {usual[0].lower()}{usual[1:]}.",
                                    [usual, *(label for label, _ in answers)])
                self._options_picked[memo] = picked or 0
            if self._options_picked[memo]:
                out.append(answers[self._options_picked[memo] - 1][1])
        return out

    def _pick_option(self, pm: PipelineMod, plan: InstallPlan, among: list[int],
                     best: "int | None") -> int:
        """Ask which of a mod's alternatives to install, the recommended one first."""
        memo = (pm.build_mod.file_id, patch_guard.fingerprint(plan.namespaces[among[0]].ini_path))
        if memo in self._options_picked:
            return self._options_picked[memo]       # a retry does not ask again
        order = [best, *(i for i in among if i != best)] if best in among else list(among)
        labels = _unique([plan.namespaces[i].name for i in order])
        about = "\n".join(f"{label}: {plan.namespaces[i].description}" for label, i
                          in zip(labels, order) if plan.namespaces[i].description)
        why = "If you close this, the first one is used."
        if best in among:
            labels[0] += " - recommended"
            why = "The first one is what the build guide recommends, and is used if you close this."
        picked = self._pick(pm, "which option?",
                            f"This mod's installer has several options. Pick the one you want. {why}"
                            + (f"\n\n{about}" if about else ""), labels)
        self._options_picked[memo] = order[picked or 0]
        return order[picked or 0]

    def _other_choices(self, pm: PipelineMod) -> "list[tuple[str, Optional[list[str]]]]":
        """The player's other mods with the options picked in each, None when unknown."""
        patchers = {InstallMethod.TSLPATCHER.name, InstallMethod.HOLOPATCHER.name}
        out = {im.name: im.options if im.options or im.install_method in patchers else []
               for im in self._library() if im.enabled and im.name != pm.build_mod.name}
        for o in self._mods:
            if o is not pm and o.status not in (ModStatus.SKIPPED, ModStatus.ERROR):
                if o.options_run is not None or o.build_mod.name not in out:
                    out[o.build_mod.name] = o.options_run
        return list(out.items())

    def _follows_choice(self, pm: PipelineMod, option, dirs) -> "tuple[bool, str, set[str]]":
        """
        Whether an add-on is for an option picked in another mod ("100% Brown
        Compatibility Patch"). Also gives a mod it depends on whose pick is not
        known, and the mods it mentions where something else was picked.
        """
        subjects = patch_options.addon_subjects(option.name)
        about = f"{dirs.raw} {option.name}. {option.description}"
        unknown, settled = "", set()
        for name, chosen in self._other_choices(pm):
            mentioned = patch_options.mentions(about, name)
            if chosen is None:
                unknown = name if mentioned else unknown
                continue
            for s in subjects:
                if (mentioned or patch_options.mentions(dirs.raw, f"{s} option")) \
                        and patch_options.same_choice([s], chosen) is not None:
                    return True, "", set()
            if chosen and mentioned:
                settled.add(name)
        return False, unknown, settled

    def _extra_for(self, pm: PipelineMod, option) -> str:
        """The player's mod that an optional extra is made for, or ""."""
        for subject in patch_options.addon_subjects(option.name):
            words = mod_matching.words(subject)
            for m in self._present_mods(pm):
                name = mod_matching.words(m.name)
                if (len(name) > 1 and name <= words) or (
                        words & mod_matching.words(m.author) and mod_matching.find(subject, [m])):
                    return m.name
        return ""

    def _wants_addon(self, pm: PipelineMod, option, dirs) -> bool:
        """
        Whether a patch fits the player's other mods: it is for one of them, or for
        the option picked in one. When that was picked before the app kept track,
        only the player knows.
        """
        follows, unknown, settled = self._follows_choice(pm, option, dirs)
        if follows:
            return True
        for subject in patch_options.addon_subjects(option.name):
            # A patch for "Some Mod's Red Version" is not for a player who picked blue.
            others = [m for m in self._present_mods(pm) if not (
                m.name in settled and mod_matching.words(m.name) < mod_matching.words(subject))]
            if mod_matching.find(mod_matching.patch_subject(option.name) if "/" not in option.name
                                 else subject, others):
                return True
        if not unknown:
            return False
        yes = f"Yes, add {option.name}"
        return self.confirm(
            f"{pm.build_mod.name}: add {option.name}?",
            f"This depends on the option you picked for {unknown}."
            + (f"\n\n{option.description}" if option.description else ""),
            [yes, "No, leave it out"]) == yes

    # Running them -------------------------------------------------------------------

    def _run_patches(self, pm: PipelineMod, plan: InstallPlan, runs: list[int], dirs,
                     log_cb) -> None:
        """
        Run these options of a patcher mod, all or none of them.

        When one fails, everything this plan did is undone, so pressing Retry
        starts from a clean slate instead of adding the first part again.
        """
        exe = plan.holopatcher_exe if plan.method == InstallMethod.HOLOPATCHER else plan.tslpatcher_exe
        data = self._patch_data(plan, exe) or find_tslpatchdata(plan.mod_root)
        if plan.method == InstallMethod.HOLOPATCHER and not (exe and data):
            raise PatcherError("Cannot find HoloPatcher.exe or tslpatchdata/")
        steps = []
        for i in runs:
            option = plan.namespaces[i] if i < len(plan.namespaces) else None
            ini = option.ini_path if option else (resolve_ci(data, "changes.ini") if data else None)
            key = patch_guard.fingerprint(ini) or f"{data}#{i}"
            steps.append((i, option, ini, key))
        self._check_applied({key for *_, key in steps})
        present = self._already_there(pm, steps)

        guards: list[patch_guard.PatchGuard] = []
        done: list[dict] = []
        try:
            for i, option, ini, key in steps:
                name = option.name if option else "This patch"
                if key in present:
                    self._log(f"    {name}: looks like it is in your game already. Left as it is.",
                              "warning")
                    continue
                if key in self._applied:
                    self._log(f"    {name}: already in your game. Left as it is, because running "
                              f"it again would add everything twice.", "muted")
                    continue
                guard = patch_guard.PatchGuard(self._game_path, ini)
                guards.append(guard)
                if len(steps) > 1:
                    self._log(f"    Run {steps.index((i, option, ini, key)) + 1}/{len(steps)}: "
                              f"{name}", "muted")
                self._run_patch(pm, plan, i, option, exe, data, dirs, guard, log_cb)
                self._applied.add(key)
                done.append({"id": key, "files": [
                    rel for rel in guard.changed() if patch_guard.adds_to(rel)]})
        except Exception as e:
            if not (getattr(dirs, "tolerate_patcher_errors", False)
                    and not isinstance(e, PatcherCancelled)):
                self._applied -= {d["id"] for d in done}
                undone = all([g.undo() for g in reversed(guards)])
                if isinstance(e, PatcherCancelled):
                    e.undone = undone
                elif not undone:
                    raise PatcherError(
                        f"{e}\nThe patcher stopped half way, and what it had already changed "
                        f"could not all be put back.") from e
                raise
            # The guide expects an error from this mod: its work stays.
            files = guards[-1].changed() if guards else []
            if files:
                self._applied.add(key)
                done.append({"id": key, "files": [r for r in files if patch_guard.adds_to(r)]})
            raise
        finally:
            pm.patches += done
            for g in guards:
                pm.inside = _dedupe_keep_order([*pm.inside, *g.brought()])
                g.close()
        pm.options_run = _dedupe_keep_order(
            [*(pm.options_run or []), *(o.name for _, o, _, _ in steps if o)])

    def _run_patch(self, pm: PipelineMod, plan: InstallPlan, index: int, option, exe, data,
                   dirs, guard, log_cb) -> None:
        if plan.method == InstallMethod.HOLOPATCHER:
            run_holopatcher(exe, self._game_path, data, index, log_cb,
                            stop_event=self._stop_event)
            pm.strategy_used = "holopatcher"
            return

        def on_waiting() -> None:
            self._set_status(pm, ModStatus.WAITING_PATCHER)
            pick = f"pick '{option.name}', " if option and index else ""
            self._log(
                f"  [TSLPatcher] Manual step for: {pm.build_mod.name}\n"
                f"    Game path is on your clipboard - {pick}paste it, click Install, close the window.",
                "warning"
            )

        result = run_tslpatcher_cascade(
            mod_root=plan.mod_root,
            exe=exe,
            game_dir=self._game_path,
            option_hint=pm.build_mod.option_hint,
            directives=dirs,
            cb=log_cb,
            on_waiting=on_waiting,
            allow_manual=not self._auto_unattended,
            stop_event=self._stop_event,
            option_key=option.key if option else "",
            guard=guard,
        )
        pm.strategy_used = result.strategy
        if pm.status == ModStatus.WAITING_PATCHER:
            self._set_status(pm, ModStatus.INSTALLING)

    def _check_applied(self, keys: set) -> None:
        """
        Of the patches found in the game when this run began, drop those that a
        mod installed since has replaced files of. They have to be run again.
        """
        earlier = keys & self._applied_before
        if earlier:
            from installer import mod_manager
            still = mod_manager.applied_patches(self._game_key, self._game_path, earlier)
            self._applied -= earlier - still
            self._applied_before -= earlier - still
            self._applied_lost |= earlier - still

    def _already_there(self, pm: PipelineMod, steps: list) -> set:
        """
        The patches to leave alone because they seem to be in the game already,
        put there by hand, by another tool or by an older version of this app.
        """
        before = self._game_before
        if before is None:
            return set()
        ref = str(_library_ref(pm.build_mod))
        others = patch_presence.explained_by(
            [m for m in self._library() if str(m.source_ref) != ref])
        # An older version of the app installed it, and nothing in the game can tell.
        recorded = ref in self._old_records
        found, names = set(), []
        for _i, option, ini, key in steps:
            if key in self._applied or key in self._applied_lost:
                continue
            try:
                there = patch_presence.looks_installed(ini, before, others)
            except Exception as e:      # a file it cannot read must not stop the install
                self._log(f"    (could not check whether this is in your game: {e})", "muted")
                continue
            if there or there is None and recorded:
                found.add(key)
                names.append(option.name if option else pm.build_mod.name)
            elif there is None and self._foreign_files:
                self._log("    Could not tell whether this mod is in your game already. If you "
                          "installed it yourself before, this adds its changes a second time.", "warning")
        if not found or self._leave_all_present:
            return found
        leave, again, leave_all = ("Leave it as it is", "Install it anyway",
                                   "Leave this and any others like it as they are")
        what = f" ({', '.join(names)})" if len(steps) > 1 else ""
        self._set_status(pm, ModStatus.READY, "Waiting for your answer")
        answer = self.confirm(
            f"{pm.build_mod.name}: already in your game?",
            f"This mod{what} looks like it is in your game already, but not in a way this app has "
            f"a record of. You may have installed it yourself, or with an older version of this "
            f"app.\n\nInstalling it again could add everything twice, such as two of the same "
            f"character. If you close this, it is left as it is.",
            [leave, again, leave_all])
        self._set_status(pm, ModStatus.INSTALLING)
        self._leave_all_present = answer == leave_all
        return set() if answer == again else found

    def _look_at_game(self) -> None:
        """Remember what is in the game before this run changes anything."""
        self._game_before, self._foreign_files = None, False
        if not self._ask_if_installed:
            return
        self._old_records = {str(m.source_ref) for m in self._library()
                             if m.enabled and m.baked_files and m.inside is None and not m.patches}
        try:
            self._game_before = before = patch_presence.GameBefore(self._game_path)
            known = {f.rel_path.lower() for m in self._library()
                     for f in (*m.deployed_files, *m.baked_files)}
            strangers = sum(rel.startswith("override/") and rel not in known for rel in before.loose)
            self._foreign_files = strangers >= _MODDED_BY_HAND
            if self._foreign_files:
                self._log(f"  Your game has {strangers} mod files this app did not install. A mod "
                          f"that seems to be in there already is not added twice without asking. "
                          f"A few mods cannot be recognised, so leave out those you know you "
                          f"installed yourself.", "warning")
        except Exception as e:      # without this, patches run as they always did
            self._log(f"  (could not check which mods are in the game: {e})", "muted")

    def _load_applied(self) -> None:
        """What earlier runs patched into the game. Read before anything changes:
        only then does a file that differs mean the game itself was replaced."""
        self._applied, self._applied_before, self._applied_lost = set(), set(), set()
        if not self._record_to_library:
            return
        try:
            from installer import mod_manager
            self._applied_before = mod_manager.applied_patches(self._game_key, self._game_path)
            self._applied = set(self._applied_before)
            self._applied_lost = {p["id"] for m in self._library() if m.enabled
                                  for p in m.patches} - self._applied
            mod_manager.forget_patches(self._game_key, self._applied)
        except Exception as e:      # without this, patches run as they always did
            self._log(f"  (could not check which patches are in the game: {e})", "muted")

    @staticmethod
    def _is_patcher_plan(plan: InstallPlan) -> bool:
        return plan.method in (InstallMethod.TSLPATCHER, InstallMethod.HOLOPATCHER)

    # ------------------------------------------------------------------
    # Compat-patch subfolder handling
    # ------------------------------------------------------------------

    def _compat_folder_matches_batch(self, folder_name: str) -> str:
        """
        Returns the name of the first mod in the batch whose name/slug contains
        all significant keywords from the folder name. Used for log context only;
        compat patches are applied regardless of match result.
        """
        _SKIP = {"patch", "compat", "compatibility", "fix", "fixes", "for", "and",
                 "with", "the", "install", "mod", "option", "ver", "version"}
        tokens = [w for w in re.findall(r'[a-z0-9]{2,}', folder_name.lower())
                  if w not in _SKIP]
        if not tokens:
            return ""
        for pm_check in self._mods:
            nm = pm_check.build_mod.name.lower()
            sl = (pm_check.build_mod.slug or "").lower()
            haystack = f"{nm} {sl}"
            if all(t in haystack for t in tokens):
                return pm_check.build_mod.name
        return ""

    def _install_sub_plan(self, pm: PipelineMod, sub_plan: InstallPlan) -> None:
        """Execute a single compat-patch sub-plan without full directive processing."""
        game_path = self._game_path
        method = sub_plan.method

        def log_cb(msg: str) -> None:
            self._log(f"      {msg}", "muted")

        if self._is_patcher_plan(sub_plan):
            # The guide's "option 2" and its re-runs are about the mod itself.
            dirs = copy.copy(self._directives_for(pm))
            dirs.multi_run, dirs.multi_run_options = False, []
            dirs.player_choice = False
            dirs.namespace_preferences = [
                p for p in dirs.namespace_preferences if not p.lower().startswith("option ")]
            runs = self._patch_runs(pm, sub_plan, dirs, ask=False)
            self._run_patches(pm, sub_plan, runs, dirs, log_cb)

        elif method == InstallMethod.MULTIPLE:
            # Recursively handle each sub-plan, respecting file_except exclusions.
            dirs = pm.build_mod.directives
            for sp in sub_plan.sub_plans:
                sp_name = sp.mod_root.name if sp.mod_root else ""
                if dirs.file_except and sp_name and any(
                    e.lower().strip() in sp_name.lower() for e in dirs.file_except
                ):
                    self._log(f"      Skipped: {sp_name} (excluded by build guide)", "muted")
                    continue
                self._install_sub_plan(pm, sp)

        elif method in (InstallMethod.OVERRIDE_COPY, InstallMethod.DIRECT_COPY):
            unwanted = pm.build_mod.directives.file_except
            if unwanted:
                sub_plan.file_mappings = [
                    m for m in sub_plan.file_mappings
                    if not any(_path_matches(str(m.source.relative_to(sub_plan.mod_root)), e)
                               for e in unwanted if m.source.is_relative_to(sub_plan.mod_root))]
            install(sub_plan, game_path, log_cb)

    def _apply_compat_patches(self, pm: PipelineMod, plan: InstallPlan,
                              patcher_only: bool = False) -> None:
        """
        After an install, scan for compat-patch subfolders and apply them.
        In a curated build every bundled compat patch is intentional, so we apply
        all of them except those explicitly excluded by file_except.

        patcher_only: when True (used after DIRECT_COPY/OVERRIDE_COPY installs),
        only run patcher-based sub-plans - loose-file subfolders are already
        included by _collect_loose_files and do not need a second pass.
        """
        dirs = pm.build_mod.directives
        # source/src variants hold the mod's script SOURCE code (.nss), which
        # detection would otherwise happily copy into Override.
        _SKIP_NAMES = {"tslpatchdata", "backup", "__macosx", ".ds_store",
                       "data", "docs", "documentation", "readme",
                       "source", "sources", "src", "_source", "script source",
                       "script_source", "scripts source", "screenshots"}
        _PATCHER_METHODS = {InstallMethod.TSLPATCHER, InstallMethod.HOLOPATCHER,
                            InstallMethod.MULTIPLE}
        try:
            subdirs = sorted(
                [d for d in plan.mod_root.iterdir()
                 if d.is_dir() and d.name.lower() not in _SKIP_NAMES],
                key=lambda d: d.name.lower(),
            )
        except OSError:
            return

        if not subdirs:
            return

        # Locations belonging to the install that JUST ran. Many archives wrap
        # the whole mod in one top-level folder (ModName/tslpatchdata/...); that
        # wrapper is a subdir of mod_root, so without this check the sweep
        # would re-detect it and run the same patcher a second time, writing
        # duplicate 2DA rows and TLK entries into the game.
        own_patch_locations = [
            p for p in (
                plan.tslpatcher_ini.parent if plan.tslpatcher_ini else None,
                plan.tslpatcher_exe,
                plan.holopatcher_exe,
            ) if p is not None
        ]
        if self._is_patcher_plan(plan):
            own_td = plan.tslpatchdata or find_tslpatchdata(plan.mod_root)
            if own_td:
                own_patch_locations.append(own_td)

        def _is_own_install(d: Path) -> bool:
            for loc in own_patch_locations:
                try:
                    if loc.resolve().is_relative_to(d.resolve()):
                        return True
                except OSError:
                    continue
            return False

        applied = 0
        for sub_dir in subdirs:
            folder_name = sub_dir.name
            folder_low = folder_name.lower()

            if _is_own_install(sub_dir):
                continue

            # Per-language variant folders (Deutsch/, Français/, ...) are not
            # compat patches; only the player's language belongs in the game.
            from scraper.deadlystream import is_other_language_file
            if is_other_language_file(folder_name, self._language):
                self._log(
                    f"    Compat skipped: {folder_name} (another language)", "muted")
                continue

            # Respect explicit build-guide exclusions.
            if dirs.file_except and any(
                e.lower().strip() == folder_low or e.lower().strip() in folder_low
                for e in dirs.file_except
            ):
                self._log(
                    f"    Compat skipped: {folder_name} (excluded by build guide)", "muted")
                continue

            sub_plan = detect(sub_dir)
            if sub_plan.method in (InstallMethod.MANUAL, InstallMethod.GAME_PATCHER):
                continue
            if patcher_only and sub_plan.method not in _PATCHER_METHODS:
                continue

            matched = self._compat_folder_matches_batch(folder_name)
            if matched:
                self._log(f"    Compat: {folder_name} (for {matched})", "muted")
            else:
                self._log(f"    Compat: {folder_name}", "muted")

            try:
                self._install_sub_plan(pm, sub_plan)
                applied += 1
            except ManualInstallRequired:
                self._log(f"    Compat {folder_name}: needs manual step", "warning")
            except PatcherCancelled:
                raise
            except (PatcherError, InstallError) as e:
                self._log(f"    Compat {folder_name} failed: {e}", "warning")
            except Exception as e:
                self._log(f"    Compat {folder_name} failed: {e}", "warning")
            if self._stop_event.is_set():
                break

        if applied:
            self._log(f"    Applied {applied} compat patch(es).", "muted")

    # ------------------------------------------------------------------
    # Post-install cleanup
    # ------------------------------------------------------------------

    def _remove_dds_conflicts(self, plan: InstallPlan) -> None:
        """
        Remove .tpc / .tga files from Override when a .dds with the same stem was
        just installed. Some engine versions prefer .tpc over .dds, so the old
        files must be gone for HD textures to take effect.
        """
        override_dir = resolve_ci(self._game_path, "Override")
        if not override_dir.exists():
            return
        dds_stems = {
            fm.source.stem.lower()
            for fm in plan.file_mappings
            if fm.source.suffix.lower() == ".dds"
            and fm.dest_relative.lower().startswith("override/")
        }
        if not dds_stems:
            return
        removed: list[str] = []
        # One pass over the folder: looking up each name on its own lists the whole
        # folder again every time, which took most of a minute for a big pack.
        for f in list(override_dir.iterdir()):
            if f.suffix.lower() in (".tpc", ".tga") and f.stem.lower() in dds_stems:
                try:
                    f.unlink()
                    removed.append(f.name)
                except OSError as e:
                    self._log(f"    Could not remove {f.name}: {e}", "warning")
        if removed:
            n = len(removed)
            listed = ", ".join(removed[:5])
            extra = f" +{n - 5} more" if n > 5 else ""
            self._log(f"    Removed {n} outdated file(s): {listed}{extra}", "muted")

    @staticmethod
    def _safe_delete_target(game_path: Path, subdir: str, fn: str) -> "Path | None":
        """Return a validated path for a build-guide delete directive, or None if unsafe.

        Rejects filenames containing path separators or '..' components so a
        crafted build guide cannot traverse outside the intended subdirectory.
        """
        p = Path(fn)
        # Reject multi-component paths and any '..' traversal attempt.
        if len(p.parts) != 1 or ".." in p.parts:
            return None
        # Also reject embedded separators that Path() might not split on Windows.
        if "/" in fn or "\\" in fn:
            return None
        target = resolve_ci(game_path, f"{subdir}/{fn}")
        allowed_root = resolve_ci(game_path, subdir).resolve()
        try:
            if not target.resolve().is_relative_to(allowed_root):
                return None
        except (OSError, ValueError):
            return None
        return target

    def _apply_post_delete(self, dirs) -> None:
        """Delete files from Override per explicit build-guide post-install directives."""
        filenames = getattr(dirs, "post_install_delete", [])
        if not filenames:
            return
        for fn in filenames:
            for subdir in ("Override", "Modules"):
                target = self._safe_delete_target(self._game_path, subdir, fn)
                if target and target.exists():
                    try:
                        target.unlink()
                        self._log(
                            f"    Cleaned up {subdir}/{fn} (per build guide)", "muted")
                    except OSError as e:
                        self._log(f"    Could not clean up {fn}: {e}", "warning")

    def _apply_pre_delete(self, pm: PipelineMod, dirs) -> None:
        """Delete stale files from Override/Modules before installing this mod.

        Build guides say "delete X before install" to clear old texture versions
        that would otherwise shadow the replacement from this mod.
        """
        filenames = getattr(dirs, "pre_install_delete", [])
        if not filenames:
            return
        deleted: list[str] = []
        for fn in filenames:
            for subdir in ("Override", "Modules"):
                target = self._safe_delete_target(self._game_path, subdir, fn)
                if target is None:
                    continue
                if not target.exists():
                    parent = resolve_ci(self._game_path, subdir)
                    if parent.is_dir():
                        for f in parent.iterdir():
                            if f.name.lower() == fn.lower():
                                target = f
                                break
                if target.exists():
                    try:
                        target.unlink()
                        deleted.append(f"{subdir}/{fn}")
                    except OSError as e:
                        self._log(f"    Could not remove {subdir}/{fn}: {e}", "warning")
        if deleted:
            n = len(deleted)
            listed = ", ".join(deleted[:5])
            extra = f" +{n - 5} more" if n > 5 else ""
            self._log(f"  Pre-install: removed {n} outdated file(s): {listed}{extra}", "muted")

    def _resolve_skip_constraints(self) -> None:
        """Mark mods as SKIPPED when a mutex alternative is in the same batch.

        Handles build-guide notes like 'skip if using 3C-FD Patcher' so the
        pipeline never installs two mutually-exclusive mods at once.
        """
        def clash(pm: PipelineMod, name: str, slug: str = "") -> "str | None":
            for skip_name in getattr(pm.build_mod.directives, "skip_if", []):
                sn = skip_name.lower().strip()
                if len(sn) >= 3 and name.lower() != pm.build_mod.name.lower() \
                        and (sn in name.lower() or sn in slug.lower()):
                    return skip_name
            return None

        def skip(pm: PipelineMod, reason: str) -> None:
            self._set_status(pm, ModStatus.SKIPPED)
            self._log(f"  [{pm.build_mod.name}] Skipped - {reason}", "muted")

        library = [im for im in self._library() if im.enabled]
        have = {im.name.lower() for im in library}
        batch = [pm for pm in self._mods if pm.status not in (ModStatus.SKIPPED, ModStatus.ERROR)]
        blockers: dict[int, list[PipelineMod]] = {}
        for pm in batch:
            if pm.status != ModStatus.PENDING:
                continue
            against = [o for o in batch if o is not pm
                       and clash(pm, o.build_mod.name, o.build_mod.slug or "")]
            in_run = {o.build_mod.name.lower() for o in batch}
            installed = next((im for im in library if im.name.lower() not in in_run
                              and clash(pm, im.name, im.source_slug or "")), None)
            if installed and pm.build_mod.name.lower() not in have:
                skip(pm, f"not needed with '{installed.name}', which is already installed. "
                         f"To use this one instead, remove that one in the Library first.")
            elif against:
                blockers[id(pm)] = against

        # Two mods can each say "skip if using the other". Settle them one at a
        # time, earliest in the build first, so exactly one of them is kept.
        kept = {id(pm) for pm in batch
                if id(pm) not in blockers and pm.status != ModStatus.SKIPPED}
        undecided = [pm for pm in batch if id(pm) in blockers]
        while undecided:
            pm = next((p for p in undecided if any(id(b) in kept for b in blockers[id(p)])), None)
            if pm:
                other = next(b for b in blockers[id(pm)] if id(b) in kept)
                skip(pm, f"not needed when '{other.build_mod.name}' is also being installed.")
            else:
                pm = next((p for p in undecided if not any(
                    b in undecided for b in blockers[id(p)])), undecided[0])
                kept.add(id(pm))
            undecided.remove(pm)

    def _capture_baseline_once(self) -> None:
        """
        Snapshot the clean game before the first mod goes in.

        Patcher mods rewrite dialog.tlk and the .2da tables in place, so once a
        build is installed there is no way to work out what the game looked like
        beforehand. Without this there is no undo for a whole build - which is
        exactly the hole that left a half-removed install with no way back.
        """
        if not self._game_key:
            return
        try:
            from installer import mod_manager
            if mod_manager.has_baseline(self._game_key, self._game_path):
                return
            result = mod_manager.capture_baseline(self._game_key, self._game_path)
            if result.get("ok"):
                self._log(
                    f"  Saved a snapshot of your clean game ({result['override']} "
                    f"Override file(s), {result['modules']} module(s)) so this "
                    f"build can be undone later.", "muted")
        except Exception as e:
            # Never block an install over the snapshot.
            self._log(f"  (could not snapshot the clean game: {e})", "muted")

    def _apply_layer_order(self) -> None:
        """
        Sort the batch into the build guide's install layers.

        The guide's own numbering already runs roughly in layer order, but a
        player can select a subset in any order, and a few mods (the duplicate
        texture cleanup, the widescreen work) must run at a fixed point
        regardless of where they sit in the list. Sorting by layer and then by
        the mod's position on the page preserves the guide's sequence within a
        layer while pinning those to the right place.
        """
        before = list(self._mods)
        keys = {pm.build_mod.build_key for pm in self._mods}
        # Only a build whose every entry has a layer can be sorted by them. A mix
        # of builds was put in order when it was made.
        if len(keys) == 1 and keys <= build_overrides.LAYERED_BUILDS:
            self._mods.sort(key=lambda pm: build_overrides.layer_position(pm.build_mod))
        # Whatever the order, a mod never goes before one it needs.
        for pm in list(self._mods):
            for ref in getattr(pm.build_mod.directives, "requires", []):
                need = next((o for o in self._mods if o.build_mod.file_id == ref), None)
                if need and self._mods.index(need) > self._mods.index(pm):
                    self._mods.remove(need)
                    self._mods.insert(self._mods.index(pm), need)
        if self._mods != before:
            self._log("Ordered the mods into the build guide's install order.", "muted")

    def _installed_ids(self) -> set:
        """Ids of mods already installed - this run plus the recorded library."""
        done = {pm.build_mod.file_id for pm in self._mods
                if pm.status == ModStatus.DONE}
        return done | {str(im.source_ref) for im in self._library()
                       if im.source_ref and im.enabled}

    def _unmet_requirements(self, pm: PipelineMod) -> list[str]:
        """
        Which of this mod's prerequisites are not installed and not coming up
        later in this run. A prerequisite still queued is fine - layer ordering
        puts it first - so only genuinely absent ones are reported.
        """
        required = getattr(pm.build_mod.directives, "requires", [])
        if not required:
            return []
        available = self._installed_ids()
        for other in self._mods:
            if other is not pm and other.status not in (
                    ModStatus.SKIPPED, ModStatus.ERROR, ModStatus.MANUAL):
                available.add(other.build_mod.file_id)
        return [r for r in required if r not in available]

    def _done_by_hand(self, pm: PipelineMod, unmet: list[str]) -> bool:
        """When all that is missing are mods the player installs by hand, only the
        player knows whether that has happened."""
        manual = [o for o in self._mods if o.build_mod.file_id in unmet
                  and o.status == ModStatus.MANUAL]
        if len(manual) < len(unmet):
            return False
        names = ", ".join(o.build_mod.name for o in manual)
        yes = "Yes, it is installed"
        return self.confirm(
            f"{pm.build_mod.name} needs {names}",
            f"{names} has to be installed by hand, and {pm.build_mod.name} only works after "
            f"that. Have you installed it?", [yes, "No, leave this mod out"]) == yes

    def _why_unmet(self, unmet: list[str]) -> list[str]:
        """One sentence for each missing prerequisite."""
        out = []
        for ref in unmet:
            other = next((o for o in self._mods if o.build_mod.file_id == ref), None)
            if other is None:
                known = next((im.name for im in self._library() if im.source_ref == ref), None)
                name = known or (f"DeadlyStream mod {ref}" if ref.isdigit()
                                 else ref.removeprefix("guide:").replace("-", " "))
                out.append(f"it needs {name}, which is "
                           + ("switched off in your Library." if known else "not installed."))
            else:
                state = {ModStatus.ERROR: "did not install",
                         ModStatus.MANUAL: "still has to be installed by hand"}
                out.append(f"it needs {other.build_mod.name}, which "
                           f"{state.get(other.status, 'was skipped')}.")
        return out

    # Filename markers for the secondary/patch half of a multi-archive mod.
    _PATCH_NAME_TOKENS = ("patch", "compatch", "compat", "hotfix", "fix",
                          "addon", "add-on", "update", "replacement")

    @classmethod
    def _looks_like_patch(cls, name: str) -> bool:
        low = re.sub(r"[^a-z0-9]+", " ", name.lower())
        return any(f" {t} " in f" {low} " or low.endswith(f" {t}")
                   for t in cls._PATCH_NAME_TOKENS)

    def _order_main_before_patch(self, pm: PipelineMod, log: Optional[LogCallback] = None) -> None:
        """
        Within one mod, install the base archive before its patch archive.

        A submission split across several downloads (main mod + compatibility
        patch) has no reliable ordering: the download order is whatever order the
        guide happened to list the links in. Getting it backwards is not a
        cosmetic problem - JAO's saber replacement patches Juhani's .utc, so
        running it before the main mod means the file it edits does not exist yet
        and the patcher fails outright.

        Only reorders when the mod has both kinds, so a submission whose files
        are all patches (or all main) keeps its given order.
        """
        if len(pm.archive_paths) < 2:
            return
        patches = [p for p in pm.archive_paths if self._looks_like_patch(p.stem)]
        mains = [p for p in pm.archive_paths if p not in patches]
        if not patches or not mains:
            return
        reordered = [*mains, *patches]
        if reordered == pm.archive_paths:
            return
        pm.archive_paths = reordered
        (log or self._log)(
            f"  Installing the main download before its patch: "
            f"{', '.join(p.name for p in reordered)}", "muted")

    def _apply_pre_patch_delete(self, pm: PipelineMod, dirs) -> None:
        """
        Remove files from the mod's OWN tslpatchdata before its patcher runs.

        High Quality Blasters ships keblastore.utm, which conflicts with this
        build; the guide says to delete it from the mod folder before running
        the installer, not from the game afterwards.
        """
        names = getattr(dirs, "pre_patch_delete", [])
        if not names or not pm.extracted_paths:
            return
        removed: list[str] = []
        for root in pm.extracted_paths:
            for name in names:
                if "/" in name or "\\" in name or ".." in name:
                    continue
                for found in rglob_ci(root, name):
                    try:
                        found.unlink()
                        removed.append(found.name)
                    except OSError as e:
                        self._log(f"    Could not remove {found.name}: {e}", "warning")
        if removed:
            self._log(f"  Build guide: removed {', '.join(removed)} from the mod "
                      f"before running its installer.", "muted")

    def _read_kept_files(self, dirs) -> dict[Path, bytes]:
        """The files an earlier mod put in Override that this one must not replace."""
        override = resolve_ci(self._game_path, "Override")
        found = [resolve_ci(override, name) for name in dirs.keep_existing]
        return {f: f.read_bytes() for f in found if f.is_file()}

    def _put_kept_files_back(self, kept: dict[Path, bytes]) -> None:
        for f, data in kept.items():
            if not f.is_file() or f.read_bytes() != data:
                f.write_bytes(data)
                self._log(f"    Kept the earlier {f.name} (per build guide)", "muted")

    def _copy_after(self, plan: InstallPlan, dirs) -> None:
        """Copy files the patcher leaves to the player to Override, as the guide says."""
        if not dirs.copy_after:
            return
        override = resolve_ci(self._game_path, "Override")
        override.mkdir(exist_ok=True)
        found = ((f, f.relative_to(plan.mod_root)) for f in sorted(plan.mod_root.rglob("*")))
        files = [f for f, rel in found if f.is_file()
                 and "backup" not in (part.lower() for part in rel.parts)
                 and any(_path_matches(rel.as_posix(), e) for e in dirs.copy_after)]
        for f in files:
            shutil.copy2(f, resolve_ci(override, f.name))
        if files:
            self._log(f"    Copied {len(files)} file(s) to Override (per build guide)", "muted")
        else:
            self._log(f"  Could not find the extra files the build guide asks for "
                      f"({', '.join(dirs.copy_after)}).", "warning")

    def _apply_rename_after(self, dirs) -> None:
        """
        Rename files inside Override after a mod installs.

        Distinct from post_install_delete: the guide sometimes wants a file kept
        under a different name (HQ Blasters' w_ionrfl_04 -> w_ionrfl_004).
        Deleting it instead, which is how the free-text parser used to read the
        sentence, loses the model entirely.
        """
        pairs = getattr(dirs, "rename_after", [])
        if not pairs:
            return
        for src_name, dst_name in pairs:
            for subdir in ("Override", "Modules"):
                src = self._safe_delete_target(self._game_path, subdir, src_name)
                dst = self._safe_delete_target(self._game_path, subdir, dst_name)
                if src is None or dst is None or not src.exists():
                    continue
                try:
                    from installer.fs_retry import with_lock_retry
                    import os as _os
                    with_lock_retry(lambda: _os.replace(src, dst))
                    self._log(f"    Renamed {subdir}/{src_name} -> {dst_name} "
                              f"(per build guide)", "muted")
                except OSError as e:
                    self._log(f"    Could not rename {src_name}: {e}", "warning")

    @staticmethod
    def _apply_no_overwrite(plan: InstallPlan, dirs, game_path: Path) -> int:
        """
        Drop mappings whose destination already exists.

        "Pretty Good! Icons" is explicit that you must not overwrite when
        prompted - its icons are meant to fill gaps, not replace icons an
        earlier mod supplied. Returns how many files were skipped.
        """
        if not getattr(dirs, "no_overwrite", False):
            return 0
        skipped = 0
        for p in [plan, *plan.sub_plans]:
            keep = []
            for fm in p.file_mappings:
                if resolve_ci(game_path, fm.dest_relative).exists():
                    skipped += 1
                    continue
                keep.append(fm)
            p.file_mappings = keep
        return skipped

    def _check_dependencies(self) -> None:
        """Warn when mods that need a community patch don't have it in the batch."""
        pending = [pm for pm in self._mods if pm.status == ModStatus.PENDING]
        if not pending:
            return
        compat_needers = [
            pm for pm in pending
            if getattr(pm.build_mod.directives, "prefer_compatible", False)
        ]
        if not compat_needers:
            return
        haystack = " ".join(
            f"{pm.build_mod.name.lower()} {(pm.build_mod.slug or '').lower()}"
            for pm in pending
        )
        # The community patch is often installed in an earlier run and deselected
        # this time round. Count anything already recorded in the library as
        # present so we don't warn about a patch the player already has.
        for im in self._library():
            haystack += f" {im.name.lower()} {(im.source_slug or '').lower()}"
        _CP_TOKENS = [
            "k1cp", "k2cp", "tslrcm", "community patch",
            "kotor-1-community-patch", "kotor-2-community-patch",
            "tsl-restored", "sith-lords-restored",
        ]
        if any(tok in haystack for tok in _CP_TOKENS):
            return
        names = ", ".join(f"'{pm.build_mod.name}'" for pm in compat_needers[:3])
        extra = f" and {len(compat_needers) - 3} more" if len(compat_needers) > 3 else ""
        self._log(
            f"Warning: {names}{extra} need a community patch (K1CP / TSLRCM / K2CP) "
            f"that isn't in the selected mods. They may not install correctly without it.",
            "warning",
        )

    def _apply_build_guide_order(self, pm: PipelineMod, dirs) -> None:
        """
        For a "the patch is run first" mod, make the patcher run before the
        loose-file copy (the opposite of our default). Applies both across this
        mod's components and within a MULTIPLE plan's sub-plans.
        """
        if not dirs.patch_first:
            return
        before = [p.method.name for p in pm.plans]
        pm.plans.sort(key=lambda p: 0 if self._is_patcher_plan(p) else 1)
        for p in pm.plans:
            if p.sub_plans:
                p.sub_plans.sort(key=lambda sp: 0 if self._is_patcher_plan(sp) else 1)
        after = [p.method.name for p in pm.plans]
        if before != after:
            self._log("  Build guide: applying the patch first, as instructed.", "muted")

    def _log_build_guide_notes(self, pm: PipelineMod, dirs) -> None:
        """
        Surface the build-guide steps we deliberately do NOT guess at - extra
        patcher runs and required external patches - so the player can finish
        them. Guessing which optional re-runs to apply could change the game
        beyond the build's baseline, so we tell the user instead.
        """
        mod = pm.build_mod
        if dirs.requires_patch:
            self._log(
                f"  Heads up for '{mod.name}': the build guide says a patch must be "
                f"installed for this mod. If it was bundled it has been applied; if it "
                f"links an external patch, install that too.", "warning")
        if dirs.multi_run:
            if dirs.multi_run_options:
                opts_list = ", ".join(f'"{o or "main (default)"}"' for o in dirs.multi_run_options)
                self._log(
                    f"  '{mod.name}': running the patcher {len(dirs.multi_run_options)} times "
                    f"in order: {opts_list}.",
                    "muted")
            else:
                self._log(
                    f"  Heads up for '{mod.name}': this mod has extra options, and the ones that "
                    f"fit your other mods are added. Run its installer yourself for any others "
                    f"you want.", "warning")
            if mod.instructions:
                self._log(f"    Guide: {mod.instructions[:400]}", "muted")
        for note in dirs.manual_notes[:3]:
            self._log(f"  Note for '{mod.name}': {note}", "warning")

    def _apply_file_selection(self, plan: InstallPlan, dirs) -> None:
        """
        Drop or keep loose files per the build guide's "only move X" / "move all
        EXCEPT Y" / "ignore the Z folder" instructions, so we don't copy files
        the guide says to leave out (which would create conflicts a later mod
        handles). Applied to the plan and any sub-plans (MULTIPLE).
        """
        from installer.build_directives import select_paths

        # "Delete X before moving to override" means the mod's OWN copy of X must
        # not be installed. Clearing X from Override beforehand does nothing on
        # its own, because the very next step copies the mod's copy straight back
        # in. So a pre-install delete also excludes that file from this mod's
        # payload; the delete still runs, to clear a copy an earlier mod left.
        pre_delete = list(getattr(dirs, "pre_install_delete", []))
        if pre_delete:
            dirs = copy.copy(dirs)
            dirs.file_except = _dedupe_keep_order(
                [*dirs.file_except, *pre_delete])

        if not dirs.file_only and not dirs.file_except:
            return
        for p in [plan, *plan.sub_plans]:
            if not p.file_mappings:
                continue
            rels = []
            for m in p.file_mappings:
                try:
                    rels.append(str(m.source.relative_to(p.mod_root)).replace("\\", "/"))
                except ValueError:
                    rels.append(m.source.name)
            kept, dropped = select_paths(rels, dirs)
            if not dropped:
                continue
            keptset = set(kept)
            p.file_mappings = [m for m, r in zip(p.file_mappings, rels) if r in keptset]
            self._log(
                f"    Build guide: copying {len(p.file_mappings)} of {len(rels)} "
                f"file(s); skipped {len(dropped)} per the install instructions.",
                "muted",
            )
            for d in dropped[:6]:
                self._log(f"      skipped: {d}", "muted")

    def _apply_renames(self, plan: InstallPlan, dirs) -> None:
        """Add copy-under-new-name mappings from the build guide's rename directives."""
        rename_copies = getattr(dirs, "rename_copies", [])
        rename_base = getattr(dirs, "rename_base_copies", "")
        if not rename_copies and not rename_base:
            return

        new_mappings: list[ModFileMapping] = []

        def add_copy(p: InstallPlan, fm: ModFileMapping, name: str) -> None:
            folder = fm.dest_relative.rpartition("/")[0]
            p.file_mappings.append(ModFileMapping(
                source=fm.source, dest_relative=f"{folder}/{name}" if folder else name))
            self._log(f"    Rename copy: {fm.source.name} -> {name}", "muted")

        for src_name, dst_name in rename_copies:
            for p in [plan, *plan.sub_plans]:
                named = {fm.source.name.lower(): fm for fm in p.file_mappings}
                if "." in src_name:
                    found = named.get(src_name.lower())
                else:
                    # The guide left the type out. Take the file of the same type
                    # as the copy: N_CommM0801.txi must never become
                    # N_CommM08.tga. Failing that, a texture keeps its own type.
                    wanted = Path(dst_name).suffix.lower()
                    found = next((named[src_name.lower() + ext]
                                  for ext in dict.fromkeys((wanted, ".tga", ".tpc"))
                                  if src_name.lower() + ext in named), None)
                    if found is not None:
                        dst_name = Path(dst_name).stem + (
                            Path(dst_name).suffix if found.source.suffix.lower() == wanted
                            else found.source.suffix)
                if found is not None:
                    add_copy(p, found, dst_name)
                    break

        if rename_base:
            for fm in plan.file_mappings:
                suffix = fm.source.suffix.lower()
                dst_name = f"{rename_base}{suffix}"
                parts = fm.dest_relative.rsplit("/", 1)
                dst_rel = f"{parts[0]}/{dst_name}" if len(parts) > 1 else dst_name
                if dst_rel != fm.dest_relative:
                    new_mappings.append(ModFileMapping(source=fm.source, dest_relative=dst_rel))
                    self._log(f"    Rename copy: {fm.source.name} -> {dst_name}", "muted")

        if new_mappings:
            plan.file_mappings.extend(new_mappings)

    # ------------------------------------------------------------------
    # Mod-manager recording
    # ------------------------------------------------------------------

    @staticmethod
    def _is_baked(plan: InstallPlan) -> bool:
        return plan.method in (InstallMethod.TSLPATCHER, InstallMethod.HOLOPATCHER)

    def _undo_displaced(self, pre: dict) -> None:
        if pre.get("displaced"):
            from installer import mod_manager
            mod_manager.undo_displaced(self._game_key, self._game_path, pre["displaced"])

    def _pre_install_snapshot(self, plan: InstallPlan, pm: PipelineMod) -> dict:
        """Capture pre-install state needed to record this plan after success, and
        set aside the files it is about to replace."""
        if not self._record_to_library:
            return {}
        from installer import mod_manager
        if self._is_baked(plan):
            return {"baked": True, "before": mod_manager.snapshot_targets(self._game_path)}
        # Record the spelling the installer will write. On Linux a replacement
        # keeps the original's case, even if its archive uses a different one.
        resolver = CaseResolver(self._game_path)
        mappings, pre_existing = [], set()
        for rel, src in loose_mappings(plan):
            dest = resolver.resolve(rel)
            rel = dest.relative_to(self._game_path).as_posix()
            mappings.append((rel, src))
            if dest.exists():
                pre_existing.add(rel)
        displaced = {}
        try:
            displaced = mod_manager.keep_displaced(
                self._game_key, self._game_path, sorted(pre_existing),
                pm.build_mod.name, _library_ref(pm.build_mod))
        except OSError as e:
            self._log(f"    Could not keep a copy of the files this mod replaces, so removing "
                      f"it later will not bring them back: {e}", "warning")
        return {"baked": False, "mappings": mappings, "pre_existing": pre_existing,
                "displaced": displaced}

    def _is_recorded(self, pm: PipelineMod) -> bool:
        ref = str(_library_ref(pm.build_mod))
        return any(m.enabled and str(m.source_ref) == ref for m in self._library())

    def _record_install(self, pm: PipelineMod, plan: InstallPlan, pre: dict) -> None:
        if not self._record_to_library or not pre:
            return
        from installer import mod_manager
        mod = pm.build_mod
        try:
            if pre.get("baked"):
                after = mod_manager.snapshot_targets(self._game_path)
                if after == pre.get("before") and self._is_recorded(pm):
                    return      # every patch was in the game already
                mod_manager.record_install(
                    self._game_key, self._game_path,
                    name=mod.name, install_method=plan.method.name,
                    source_type="import" if mod.source_host == "local" else "build",
                    source_ref=_library_ref(mod),
                    deploy_kind=mod_manager.DeployKind.BAKED.value,
                    snapshot_before=pre.get("before"), snapshot_after=after,
                    options=pm.options_run or [], patches=pm.patches,
                    inside=pm.inside,
                    build_key=mod.build_key, option_hint=mod.option_hint,
                    readme_text=plan.readme_text, game_type=self._game_type,
                    source_slug=mod.slug, category=getattr(mod, "category", "") or "",
                    source_host=mod.source_host, source_url=mod.url,
                )
            else:
                mod_manager.record_install(
                    self._game_key, self._game_path,
                    name=mod.name, install_method=plan.method.name,
                    source_type="import" if mod.source_host == "local" else "build",
                    source_ref=_library_ref(mod),
                    deploy_kind=mod_manager.DeployKind.LOOSE.value,
                    plan_file_mappings=pre.get("mappings"),
                    pre_existing=pre.get("pre_existing"),
                    displaced=pre.get("displaced"),
                    set_aside=pre.get("set_aside"),
                    build_key=mod.build_key, option_hint=mod.option_hint,
                    readme_text=plan.readme_text, game_type=self._game_type,
                    source_slug=mod.slug, category=getattr(mod, "category", "") or "",
                    source_host=mod.source_host, source_url=mod.url,
                )
        except Exception as e:  # recording must never fail an install
            self._log(f"    (library record skipped: {e})", "muted")


def loose_mappings(plan: InstallPlan) -> list[tuple[str, "Path | None"]]:
    """
    Collect (dest_relative, source) for a loose plan, recursing into sub-plans.
    TLK plans deploy dialog.tlk at game root.
    """
    out: list[tuple[str, "Path | None"]] = []
    for fm in plan.file_mappings:
        out.append((fm.dest_relative, fm.source))
    for sub in plan.sub_plans:
        out.extend(loose_mappings(sub))
    if plan.method in (InstallMethod.TLK_REPLACE, InstallMethod.MULTI_VARIANT):
        if not any(rel.lower() == "dialog.tlk" for rel, _ in out):
            out.append(("dialog.tlk", plan.tlk_variants[0][1] if plan.tlk_variants else None))
    return out
