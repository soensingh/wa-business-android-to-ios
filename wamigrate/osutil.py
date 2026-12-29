"""Small cross-platform helpers (macOS is the tested platform; Windows and Linux are experimental)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

IS_MAC = sys.platform == "darwin"
IS_WINDOWS = os.name == "nt"
# set WAMIGRATE_PORTABLE=1 to use the Windows/Linux code paths on a Mac (for testing)
PORTABLE = bool(os.environ.get("WAMIGRATE_PORTABLE"))


def setup_console():
    """Never crash on emoji / non-ASCII output (Windows consoles, redirected output)."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def setup_tool_path():
    """Make bundled tools (inside the app) and common install folders findable.

    Order: $WAMIGRATE_TOOLS_DIR (for testing), tools bundled in the app, then the normal PATH, then Homebrew
    (apps started from Finder don't get Homebrew's folder in their PATH)."""
    first = []
    if os.environ.get("WAMIGRATE_TOOLS_DIR"):
        first.append(os.environ["WAMIGRATE_TOOLS_DIR"])
    if getattr(sys, "frozen", False):
        first.append(os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), "tools"))
    # adb downloaded by the app goes last, so an adb the person already has wins (two adb versions fight)
    last = (["/opt/homebrew/bin", "/usr/local/bin"] if IS_MAC else []) + [os.path.join(data_dir(), "platform-tools")]
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    os.environ["PATH"] = os.pathsep.join(first + [p for p in parts if p not in first] +
                                         [p for p in last if p not in parts])


def data_dir() -> str:
    """Per-user folder for things the app downloads (not chats: those go in the work folder)."""
    if IS_MAC:
        return os.path.expanduser("~/Library/Application Support/wamigrate")
    if IS_WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "wamigrate")
    return os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "wamigrate")


def resource(*parts) -> str:
    """Path to a file shipped inside the package (works from source and inside the frozen app)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "wamigrate", *parts)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)


def sqlite_ro_uri(path) -> str:
    """Read-only, no-locking SQLite URI that also works with Windows paths and spaces."""
    return Path(path).resolve().as_uri() + "?immutable=1"


def free_bytes(path) -> int:
    p = Path(path).resolve()
    while not p.exists():
        p = p.parent
    return shutil.disk_usage(p).free


def tree_size(path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def snapshot(src: str, dst: str, log=print) -> str:
    """Copy a backup folder as a rollback point. Returns the method used.

    macOS (APFS): instant clone that takes no extra space. Elsewhere: a full copy, after checking free space."""
    if IS_MAC and not PORTABLE:
        r = subprocess.run(["cp", "-c", "-R", src, dst], capture_output=True)
        if r.returncode == 0:
            return "clone"
        shutil.rmtree(dst, ignore_errors=True)
        log("   (instant clone not possible here, making a full copy instead)")
    need = tree_size(src)
    have = free_bytes(dst)
    if have < need + 1024 ** 3:
        raise SystemExit(f"Not enough free space for the rollback copy of the backup: need {human(need)}, "
                         f"have {human(have)}. Free up space or pass --no-snapshot (not recommended).")
    shutil.copytree(src, dst)
    return "copy"
