"""Generate WhatsApp-style .thumb files (small JPEGs) for images and videos, in parallel."""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

MAX_SIDE = 240


def make_thumb(src: str, dst: str, kind: str) -> bool:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        return True
    try:
        if kind == "video":
            cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", "0", "-i", src,
                   "-frames:v", "1", "-vf", f"scale='min({MAX_SIDE},iw)':-2", "-f", "image2",
                   "-c:v", "mjpeg", "-q:v", "5", dst]
        else:  # image / sticker / gif-as-image
            cmd = ["sips", "-s", "format", "jpeg", "-s", "formatOptions", "70",
                   "-Z", str(MAX_SIDE), src, "--out", dst]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=True)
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
