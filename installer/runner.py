"""
Low-level patcher runners.
- HoloPatcher: fully headless via CLI flags
- TSLPatcher: GUI launch with game path pre-filled (user clicks Install once)
"""
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

ProgressCallback = Callable[[str], None]


class PatcherError(Exception):
    pass


class PatcherCancelled(PatcherError):
    """The player pressed Stop. Never a reason to try another way of installing."""


def _log(msg: str, cb: Optional[ProgressCallback]) -> None:
    if cb:
        cb(msg)


# HoloPatcher (and the pykotor engine it wraps) reports fatal problems in its
# output but can still exit 0/1, so a clean exit code is NOT proof of success.
# Treat any of these signatures in stdout/stderr as a hard failure.
_HOLO_ERROR_MARKERS = (
    "is not a valid installation",
    "[error]",
    "traceback (most recent call last)",
    "runtimeerror:",
    "filenotfounderror:",
    "permissionerror:",
    "cannot initialize modinstaller",
    "failed to install",
    "installation failed",
)

# Lines matching these are noise even though they contain a marker substring
# (e.g. a summary line reporting "0 errors").
_HOLO_ERROR_IGNORE = (
    "0 errors",
    "no errors",
    "errors: 0",
)


def _scan_patcher_output(text: str) -> Optional[str]:
    """Return the first meaningful error line in patcher output, else None."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if any(ok in low for ok in _HOLO_ERROR_IGNORE):
            continue
        if any(marker in low for marker in _HOLO_ERROR_MARKERS):
            return line
    return None


def _kill_tree(proc: subprocess.Popen) -> None:
    """End a patcher and whatever it started. HoloPatcher is a self-unpacking
    program: the process we launch only waits for the one doing the work, and
    ending just the first leaves the second changing the game."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=15,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _stream_output(proc: subprocess.Popen, on_line: ProgressCallback, quiet_limit: float,
                   stop_event: Optional[threading.Event]) -> None:
    """
    Pass a patcher's output on, line by line, until it ends.

    Reading happens on another thread, because a read blocks until there is
    something to read: a patcher that hung without a word could be neither
    stopped nor timed out. quiet_limit is seconds without any output, so a big
    mod that is still reporting progress is never cut off.
    """
    lines: "queue.Queue[Optional[str]]" = queue.Queue()

    def read() -> None:
        try:
            for line in proc.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    threading.Thread(target=read, name="patcher-output", daemon=True).start()
    heard = time.monotonic()
    while True:
        if stop_event and stop_event.is_set():
            _kill_tree(proc)
            raise PatcherCancelled("Installation cancelled.")
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            if time.monotonic() - heard > quiet_limit:
                _kill_tree(proc)
                raise PatcherError(f"HoloPatcher timed out: nothing happened for "
                                   f"{quiet_limit:.0f} seconds.")
            continue
        if line is None:
            return
        heard = time.monotonic()
        on_line(line)


# ------------------------------------------------------------------
# HoloPatcher - fully headless
# ------------------------------------------------------------------

def _ensure_info_rtf(tslpatchdata_dir: Path) -> None:
    """HoloPatcher shows a modal "No info.rtf" error box for a mod that has no
    info.rtf, then waits for a click nobody is there to give. Give it a blank one
    (in the app's own extracted copy of the mod) so it carries on."""
    try:
        if any(p.name.lower() == "info.rtf" for p in tslpatchdata_dir.iterdir()):
            return
        (tslpatchdata_dir / "info.rtf").write_text("{\\rtf1\\ansi }", encoding="ascii")
    except OSError:
        pass


def run_holopatcher(
    exe: Path,
    game_dir: Path,
    tslpatchdata_dir: Path,
    namespace_index: int = 0,
    cb: Optional[ProgressCallback] = None,
    timeout: int = 600,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """
    Run HoloPatcher headlessly, streaming its output line by line to cb.
    namespace_index: 0-based index into namespaces.ini options.
    timeout: seconds the patcher may go without any output before it is ended.
    stop_event: when set, ends the patcher and raises PatcherCancelled.
    """
    # A mod's own HoloPatcher.exe is a Windows program: it cannot run here. The
    # app ships the same engine for this system, so use that instead.
    if sys.platform != "win32" and exe.suffix.lower() == ".exe":
        from installer.config_loader import find_system_holopatcher
        own = find_system_holopatcher()
        if own is None or own.suffix.lower() == ".exe":
            raise PatcherError(
                f"{exe.name} is a Windows program and cannot run here, and the "
                f"app's own HoloPatcher was not found.")
        _log(f"[HoloPatcher] using the app's own HoloPatcher instead of {exe.name}", cb)
        exe = own

    if not exe.exists():
        raise PatcherError(f"HoloPatcher not found: {exe}")

    _ensure_info_rtf(tslpatchdata_dir)

    cmd = [
        str(exe),
        "--game-dir", str(game_dir),
        "--tslpatchdata", str(tslpatchdata_dir),
        "--install",
    ]
    if namespace_index > 0:
        cmd += ["--namespace-option-index", str(namespace_index)]

    _log(f"[HoloPatcher] {exe.name} --game-dir \"{game_dir}\" --install", cb)
    if namespace_index > 0:
        _log(f"  namespace index: {namespace_index}", cb)

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(exe.parent),
            stdin=subprocess.DEVNULL,  # HoloPatcher shells out to nwnnsscomp.exe,
            # which inherits our stdin handle; an unset/invalid one here causes
            # "OSError: [WinError 6] The handle is invalid" in that grandchild.
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # merge stderr so one stream to read
            text=True,
            errors="replace",
            start_new_session=sys.platform != "win32",  # so its children end with it
        )
    except FileNotFoundError:
        raise PatcherError(f"Could not launch HoloPatcher: {exe}")

    all_lines: list[str] = []

    def on_line(raw: str) -> None:
        stripped = raw.rstrip()
        if stripped:
            _log(f"  {stripped}", cb)
            all_lines.append(stripped)

    try:
        _stream_output(proc, on_line, timeout, stop_event)
        proc.wait(timeout=max(1, timeout))
    except PatcherError:
        raise
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        raise PatcherError(f"HoloPatcher timed out after {timeout}s")
    except Exception as e:
        _kill_tree(proc)
        raise PatcherError(f"Error reading HoloPatcher output: {e}") from e

    combined = "\n".join(all_lines)

    # A non-zero (other than 1 = "completed with warnings") exit is a failure.
    if proc.returncode not in (0, 1):
        raise PatcherError(
            f"HoloPatcher exited with code {proc.returncode}.\n"
            f"{combined[-400:]}"
        )

    # Even on a 0/1 exit, HoloPatcher may have logged a fatal error (e.g. an
    # invalid game directory). Surface it instead of falsely reporting success.
    err_line = _scan_patcher_output(combined)
    if err_line:
        raise PatcherError(f"HoloPatcher reported an error: {err_line}")

    _log("[HoloPatcher] Complete.", cb)


# ------------------------------------------------------------------
# TSLPatcher - GUI (unavoidable), game path pre-filled + clipboard
# ------------------------------------------------------------------

def run_tslpatcher(
    exe: Path,
    game_dir: Path,
    cb: Optional[ProgressCallback] = None,
    on_waiting: Optional[Callable[[], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """
    Launch TSLPatcher.exe and wait for it to close.
    Copies game_dir to clipboard so user can paste into the path field.
    on_waiting: called once the process is running (use to show a UI banner).
    """
    if not exe.exists():
        raise PatcherError(f"TSLPatcher.exe not found: {exe}")

    # Copy game path to clipboard so user can paste
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["powershell", "-Command", f"Set-Clipboard '{game_dir}'"],
                capture_output=True, timeout=5
            )
    except Exception:
        pass

    # TSLPatcher.exe accepts the game path as first positional argument
    # (pre-fills the path field in the GUI, but still requires user to click Install)
    cmd = [str(exe), str(game_dir)]

    _log(f"[TSLPatcher] Launching {exe.name}...", cb)
    _log(f"  Game path copied to clipboard: {game_dir}", cb)
    _log(f"  Click 'Install Mod' in the patcher window, then close it.", cb)

    try:
        proc = subprocess.Popen(cmd, cwd=str(exe.parent))
    except FileNotFoundError:
        raise PatcherError(f"Could not launch TSLPatcher: {exe}")

    if on_waiting:
        on_waiting()

    while True:
        try:
            proc.wait(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if stop_event and stop_event.is_set():
                # The player is at this window, so leave closing it to them.
                raise PatcherCancelled("Installation cancelled.")
    _log(f"[TSLPatcher] Closed (exit {proc.returncode}).", cb)
