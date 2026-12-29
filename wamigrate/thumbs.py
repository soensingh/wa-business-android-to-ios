"""Generate WhatsApp-style .thumb files (small JPEGs) for images and videos, in parallel.

macOS: images with `sips`, videos with ffmpeg if installed, otherwise with QuickLook (`qlmanage`), so the Mac app
needs no extra tools. Windows / Linux: ffmpeg for both."""
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .osutil import IS_MAC, PORTABLE

MAX_SIDE = 240
USE_SIPS = IS_MAC and not PORTABLE and shutil.which("sips") is not None


def have_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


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


def _run(cmd):
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                   timeout=60, check=True)


def _quicklook_video(src: str, dst: str):
    """macOS without ffmpeg: QuickLook renders a frame as PNG, sips turns it into a JPEG."""
    with tempfile.TemporaryDirectory() as tmp:
        _run(["qlmanage", "-t", "-s", str(MAX_SIDE), "-o", tmp, src])
        png = os.path.join(tmp, os.path.basename(src) + ".png")
        _run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "70", png, "--out", dst])


def make_thumb(src: str, dst: str, kind: str) -> bool:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        return True
    try:
        if kind == "video" and USE_SIPS and not have_ffmpeg():
            _quicklook_video(src, dst)
        else:
            _run(thumb_cmd(src, dst, kind))
        return os.path.exists(dst) and os.path.getsize(dst) > 0
    except Exception:
        if os.path.exists(dst):
            os.remove(dst)
        return False


def make_all(jobs, out_root: str, workers: int = 8, progress=None):
    """jobs: iterable of (rel_thumb_path, src, kind). Returns {rel: ok}. progress(done, total) every few seconds."""
    jobs = list(jobs)
    results, t = {}, time.time()
    with ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(make_thumb, src, os.path.join(out_root, rel), kind): rel for rel, src, kind in jobs}
        for i, f in enumerate(as_completed(futs), 1):
            results[futs[f]] = f.result()
            if progress and (time.time() - t > 3 or i == len(jobs)):
                progress(i, len(jobs))
                t = time.time()
    return results
