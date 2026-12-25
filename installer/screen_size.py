"""Read a screen size typed by the player, and find the size of their screen."""

import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT = "1920x1080"
_SIZE_RE = re.compile(r"\s*(\d{3,5})\s*[x*\u00d7]\s*(\d{3,5})\s*", re.I)


def normalize(value: str) -> str:
    """"1280*800" or "1280 X 800" as "1280x800", or "" when it is not a size."""
    m = _SIZE_RE.fullmatch(value or "")
    return f"{int(m[1])}x{int(m[2])}" if m else ""


def _landscape(width: int, height: int) -> str:
    # Handhelds such as the Steam Deck report their built-in screen on its side
    # (800x1280). The game is always played in landscape.
    return f"{max(width, height)}x{min(width, height)}"


def parse_xrandr(text: str) -> str:
    """The primary screen in `xrandr --query` output, else the first connected one."""
    modes = re.findall(r"^\S+ connected( primary)? (\d+)x(\d+)\+", text, re.M)
    modes.sort(key=lambda m: not m[0])
    return _landscape(int(modes[0][1]), int(modes[0][2])) if modes else ""


def _host_env() -> dict:
    """The environment for the system's own programs. The packaged app points
    LD_LIBRARY_PATH at its bundled libraries, which can stop them from starting."""
    env = dict(os.environ)
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is not None:
        env["LD_LIBRARY_PATH"] = original
    elif getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
    return env


def from_drm(root: Path = Path("/sys/class/drm")) -> str:
    """The best mode of a connected screen, as the Linux kernel lists it. Works
    without xrandr. An external screen comes before a built-in one (eDP)."""
    try:
        connectors = sorted(root.glob("card*-*"), key=lambda p: ("-eDP-" in p.name, p.name))
    except OSError:
        return ""
    for connector in connectors:
        try:
            if (connector / "status").read_text().strip() != "connected":
                continue
            m = re.match(r"(\d+)x(\d+)", (connector / "modes").read_text())
        except OSError:
            continue
        if m:
            return _landscape(int(m[1]), int(m[2]))
    return ""


def detect() -> str:
    """The primary display's size, or a common one when it cannot be read."""
    if sys.platform == "win32":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass
            w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            if w and h:
                return f"{w}x{h}"
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        found = ""
        try:
            found = parse_xrandr(subprocess.run(
                ["xrandr", "--query"], capture_output=True, text=True,
                timeout=3, env=_host_env()).stdout)
        except Exception:
            pass
        found = found or from_drm()
        if found:
            return found
    return DEFAULT


def choose(preferred: str) -> str:
    """The size set by the player, or the size of their screen."""
    return normalize(preferred) or detect()
