"""Generate WhatsApp-style .thumb files (small JPEGs) for images and videos, in parallel.

Images use macOS `sips` when available, otherwise ffmpeg (Windows / Linux). Videos always use ffmpeg."""
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from .osutil import IS_MAC, PORTABLE

MAX_SIDE = 240
USE_SIPS = IS_MAC and not PORTABLE and shutil.which("sips") is not None


def thumb_cmd(src: str, dst: str, kind: str) -> list:
    if kind == "video":
        return ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", "0", "-i", src,
                "-frames:v", "1", "-vf", f"scale='min({MAX_SIDE},iw)':-2", "-f", "image2",
                "-c:v", "mjpeg", "-q:v", "5", dst]
    if USE_SIPS:   # image / sticker / gif-as-image
        return ["sips", "-s", "format", "jpeg", "-s", "formatOptions", "70",
                "-Z", str(MAX_SIDE), src, "--out", dst]
    return ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", src, "-frames:v", "1",
            "-vf", f"scale='min({MAX_SIDE},iw)':'min({MAX_SIDE},ih)':force_original_aspect_ratio=decrease,"
                   "format=yuvj420p",
            "-f", "image2", "-c:v", "mjpeg", "-q:v", "5", dst]


def make_thumb(src: str, dst: str, kind: str) -> bool:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        return True
    try:
        subprocess.run(thumb_cmd(src, dst, kind), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       stdin=subprocess.DEVNULL, timeout=60, check=True)
        return os.path.exists(dst) and os.path.getsize(dst) > 0
    except Exception:
        if os.path.exists(dst):
            os.remove(dst)
        return False


def make_all(jobs, out_root: str, workers: int = 8):
    """jobs: iterable of (rel_thumb_path, src, kind). Returns {rel: ok}."""
    jobs = list(jobs)
    with ThreadPoolExecutor(workers) as ex:
        results = ex.map(lambda j: (j[0], make_thumb(j[1], os.path.join(out_root, j[0]), j[2])), jobs)
        return dict(results)
