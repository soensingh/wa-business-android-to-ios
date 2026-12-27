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
