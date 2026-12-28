"""
Patcher execution strategy cascade.

For a TSLPatcher-style mod we try a sequence of strategies, falling through to
the next whenever one is unavailable or fails:

  1. holopatcher_shim     - run a system HoloPatcher.exe headlessly against the
                            mod's tslpatchdata/ (HoloPatcher is a headless
                            reimplementation of TSLPatcher and reads the exact
                            same changes.ini / namespaces.ini format). This is
                            the "dynamic patcher": one universal engine that
                            installs ANY TSLPatcher mod - old or new - with no
                            GUI and no per-mod clicking.
  2. win32_automation     - drive the real TSLPatcher.exe GUI via raw Win32 API
                            (ctypes): fill the path field, click Install, watch
                            the log, dismiss the completion dialog.
  3. pywinauto_automation - same idea via pywinauto (handles .NET / UIA GUIs).
  4. gui_manual           - launch the GUI, copy the path to clipboard, and let
                            the user click once (the original behaviour).

Everything is configured from installer_config.json so new patcher quirks /
versions can be supported without code changes.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from installer.config_loader import (
    find_system_holopatcher,
    get_strategy_config,
    get_execution_config,
)
from installer.runner import (PatcherCancelled, PatcherError, run_holopatcher,
                              run_tslpatcher)
from installer import ui_automation
from installer.detector import (_parse_namespaces, find_tslpatchdata, ini_section,
                                namespace_keys)

ProgressCallback = Callable[[str], None]


@dataclass
class StrategyResult:
    success: bool
    strategy: str
    needs_user_gui: bool = False   # True only for gui_manual fallback
    message: str = ""


def _log(msg: str, cb: Optional[ProgressCallback]) -> None:
    if cb:
        cb(msg)


# ---------------------------------------------------------------------------
# tslpatchdata / namespace resolution
# ---------------------------------------------------------------------------

def _find_tslpatchdata(mod_root: Path, exe: Optional[Path]) -> Optional[Path]:
    """Locate the tslpatchdata directory for a mod."""
    # Next to the exe is the common case
    if exe:
        candidate = exe.parent / "tslpatchdata"
        if candidate.is_dir():
            return candidate
    # Search the mod tree
    found = find_tslpatchdata(mod_root)
    if found:
        return found
    # Some very old mods put changes.ini at root with no tslpatchdata folder
    if (mod_root / "changes.ini").exists():
        return mod_root
    return None


def _parse_namespace_options(tslpatchdata: Path) -> list[tuple[str, str]]:
    """
    Return [(key, name), ...] from namespaces.ini, in declared order.
    Empty list means a single default install (changes.ini).
    """
    return [(ns.key, ns.name) for ns in _parse_namespaces(tslpatchdata / "namespaces.ini")]


def _normalize_namespaces_ini(tslpatchdata: Path,
                              cb: Optional[ProgressCallback] = None) -> None:
    """
    Add missing IniName=/InfoName= lines to each namespace section of
    namespaces.ini.

    The original TSLPatcher treats both as optional (defaulting to changes.ini
    and info.rtf inside the section's DataPath), and some mods rely on that
    (e.g. JC's Mandalorian Armor). HoloPatcher requires the keys and crashes
    with a KeyError while opening the mod, so fill in the defaults before
    handing the folder to the shim.
    """
    ns_ini = tslpatchdata / "namespaces.ini"
    if not ns_ini.exists():
        return
    try:
        text = ns_ini.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return

    _DEFAULTS = {"IniName": "changes.ini", "InfoName": "info.rtf"}
    changed = False
    for key in namespace_keys(text):
        section = ini_section(text, key)
        if not section:
            continue
        missing = [
            f"{k}={v}" for k, v in _DEFAULTS.items()
            if not re.search(rf"^\s*{k}\s*=", section.group(2), re.M | re.I)
        ]
        if not missing:
            continue
        text = text.replace(
            section.group(1),
            section.group(1) + "".join(f"{line}\n" for line in missing), 1)
        changed = True

    if changed:
        try:
            ns_ini.write_text(text, encoding="utf-8")
            _log("    Fixed namespaces.ini (added default IniName/InfoName entries)", cb)
        except OSError:
            pass


def resolve_namespace_index(tslpatchdata: Path, option_hint: str = "",
                            cb: Optional[ProgressCallback] = None,
                            directives=None) -> int:
    """
    Choose a namespace index from the build-guide directives (which option to
    pick, e.g. the community-patch-compatible one) and/or a legacy hint. Returns
    0 (default) when there is no match or only a single option.
    """
    from installer.build_directives import Directives, match_option_index

    options = _parse_namespace_options(tslpatchdata)
    if len(options) <= 1:
        return 0
    dirs = directives if directives is not None else Directives()
    names = [f"{key} {name}" for key, name in options]
    matched = match_option_index(names, dirs, option_hint)
    if matched is not None:
        _log(f"    Namespace match: '{options[matched][1]}' (index {matched})", cb)
        return matched
    _log(f"    Namespace: '{options[0][1]}' (default, {len(options)} options)", cb)
    return 0


# ---------------------------------------------------------------------------
# Individual strategies
# ---------------------------------------------------------------------------

def _try_holopatcher_shim(
    mod_root: Path,
    exe: Optional[Path],
    game_dir: Path,
    option_hint: str,
    cb: Optional[ProgressCallback],
    directives=None,
    stop_event=None,
    option_key: str = "",
) -> StrategyResult:
    holo = find_system_holopatcher()
    if not holo:
        raise PatcherError("No system HoloPatcher available for shim")

    tslpatchdata = _find_tslpatchdata(mod_root, exe)
    if not tslpatchdata:
        raise PatcherError("No tslpatchdata/ found for HoloPatcher shim")

    _normalize_namespaces_ini(tslpatchdata, cb)
    keys = [key for key, _name in _parse_namespace_options(tslpatchdata)]
    ns_index = (keys.index(option_key) if option_key in keys
                else resolve_namespace_index(tslpatchdata, option_hint, cb, directives))
    _log(f"  [shim] Using headless HoloPatcher: {holo.name}", cb)
    run_holopatcher(holo, game_dir, tslpatchdata, ns_index, cb, stop_event=stop_event)
    return StrategyResult(True, "holopatcher_shim")


def _try_win32_automation(
    exe: Path,
    game_dir: Path,
    cb: Optional[ProgressCallback],
) -> StrategyResult:
    cfg = get_strategy_config("tslpatcher", "win32_automation")
    if not cfg.get("enabled", True):
        raise PatcherError("win32_automation disabled in config")
    if not exe or not exe.exists():
        raise PatcherError("TSLPatcher.exe not found for win32 automation")
    ui_automation.automate_win32(exe, game_dir, cfg, cb)
    return StrategyResult(True, "win32_automation")


def _try_pywinauto_automation(
    exe: Path,
    game_dir: Path,
    cb: Optional[ProgressCallback],
) -> StrategyResult:
    cfg = get_strategy_config("tslpatcher", "pywinauto_automation")
    if not cfg.get("enabled", True):
        raise PatcherError("pywinauto_automation disabled in config")
    if not ui_automation.PYWINAUTO_AVAILABLE:
        raise PatcherError("pywinauto not installed")
    if not exe or not exe.exists():
        raise PatcherError("TSLPatcher.exe not found for pywinauto automation")
    ui_automation.automate_pywinauto(exe, game_dir, cfg, cb)
    return StrategyResult(True, "pywinauto_automation")


def _try_gui_manual(
    exe: Path,
    game_dir: Path,
    cb: Optional[ProgressCallback],
    on_waiting: Optional[Callable[[], None]],
    stop_event=None,
) -> StrategyResult:
    if not exe or not exe.exists():
        raise PatcherError("TSLPatcher.exe not found for manual GUI")
    run_tslpatcher(exe, game_dir, cb, on_waiting, stop_event)
    return StrategyResult(True, "gui_manual", needs_user_gui=True)


# ---------------------------------------------------------------------------
# Cascade orchestrator
# ---------------------------------------------------------------------------

_STRATEGY_ORDER_DEFAULT = [
    "holopatcher_shim",
    "win32_automation",
    "pywinauto_automation",
    "gui_manual",
]


# Ways of running a patcher that press its Install button without picking an
# option first, so they can only ever install the first one.
_FIRST_OPTION_ONLY = {"win32_automation", "pywinauto_automation"}


def run_tslpatcher_cascade(
    mod_root: Path,
    exe: Optional[Path],
    game_dir: Path,
    option_hint: str = "",
    directives=None,
    cb: Optional[ProgressCallback] = None,
    on_waiting: Optional[Callable[[], None]] = None,
    allow_manual: bool = True,
    stop_event=None,
    option_key: str = "",
    guard=None,
) -> StrategyResult:
    """
    Execute a TSLPatcher mod using the configured strategy cascade.

    A patch adds to the game's files, so a way that failed half way is undone
    before the next one is tried. If it cannot be undone, no other is.

    mod_root:   extracted mod directory
    exe:        the mod's own TSLPatcher.exe (may be None for shim-only installs)
    game_dir:   KOTOR install root
    option_hint: legacy build-page hint for namespace selection
    directives: parsed build-guide directives (preferred namespace selection)
    on_waiting: called if we fall back to gui_manual (UI shows a banner)
    allow_manual: if False, never fall back to the GUI (fully unattended runs)
    stop_event: when set, ends the patcher and raises PatcherCancelled
    option_key: the exact option to run, over any hint
    guard: a PatchGuard made before this call, to undo a failed attempt with

    Returns the StrategyResult of the first strategy that succeeds.
    Raises PatcherError if every strategy fails.
    """
    order = get_execution_config("tslpatcher").get("strategies", _STRATEGY_ORDER_DEFAULT)

    options = _parse_namespace_options(data) if (data := _find_tslpatchdata(mod_root, exe)) else []
    option = next((o for o in options[1:] if o[0] == option_key), None)
    expects_error = getattr(directives, "tolerate_patcher_errors", False)

    def failed(strategy: str, why: str, error: Exception) -> None:
        errors.append(f"{strategy}: {error}")
        _log(f"  ✗ {strategy} {why}: {error}", cb)
        if guard is None or not guard.changed():
            return
        if expects_error:       # it did its work, and the error is a known one
            raise PatcherError(str(error))
        if not guard.undo():
            raise PatcherError(f"{error}\nThe patcher stopped half way, and what it had "
                               f"already changed could not all be put back.")
        _log("    Undid what it had changed so far.", cb)

    errors: list[str] = []
    for strategy in order:
        if strategy == "gui_manual" and not allow_manual:
            continue
        if option and strategy in _FIRST_OPTION_ONLY:
            errors.append(f"{strategy}: cannot pick the option '{option[1]}'")
            continue
        if option and strategy == "gui_manual":
            _log(f"  In the patcher window, first pick '{option[1]}' from the list.", cb)
        if stop_event and stop_event.is_set():
            raise PatcherCancelled("Installation cancelled.")
        try:
            _log(f"  → Strategy: {strategy}", cb)
            if strategy == "holopatcher_shim":
                return _try_holopatcher_shim(mod_root, exe, game_dir, option_hint, cb,
                                            directives, stop_event, option_key)
            elif strategy == "win32_automation":
                return _try_win32_automation(exe, game_dir, cb)
            elif strategy == "pywinauto_automation":
                return _try_pywinauto_automation(exe, game_dir, cb)
            elif strategy == "gui_manual":
                return _try_gui_manual(exe, game_dir, cb, on_waiting, stop_event)
            else:
                _log(f"  Unknown strategy '{strategy}' - skipping", cb)
        except PatcherCancelled:
            raise
        except ui_automation.AutomationError as e:
            failed(strategy, "failed", e)
        except PatcherError as e:
            failed(strategy, "did not work", e)
        except Exception as e:
            failed(strategy, "error", e)

    raise PatcherError(
        "All TSLPatcher strategies failed:\n  " + "\n  ".join(errors)
    )
