"""Talk to the phones: Android via adb, iPhone via libimobiledevice (idevice_id, ideviceinfo, idevicebackup2)."""
import os
import re
import shutil
import subprocess
import threading
import time

from .osutil import IS_MAC, IS_WINDOWS

ANDROID_APPS = {
    "smb": ("com.whatsapp.w4b", "/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business"),
    "wa": ("com.whatsapp", "/sdcard/Android/media/com.whatsapp/WhatsApp"),
}

TOOLS = {
    "adb": "Android: copies the backup and media from the phone",
    "idevice_id": "iPhone: finds the connected iPhone",
    "ideviceinfo": "iPhone: reads backup settings",
    "idevicepair": "iPhone: pairs with this computer",
    "idevicebackup2": "iPhone: backup and restore",
    "ffmpeg": "makes video thumbnails" + ("" if IS_MAC else " and photo thumbnails"),
}
OPTIONAL = {"ffmpeg"} if IS_MAC else set()     # macOS falls back to QuickLook for video thumbnails


def install_hint() -> str:
    if IS_MAC:
        return "brew install libimobiledevice android-platform-tools ffmpeg   (https://brew.sh)"
    if IS_WINDOWS:
        return ("adb: https://developer.android.com/tools/releases/platform-tools  |  "
                "libimobiledevice tools for Windows (e.g. MSYS2: pacman -S mingw-w64-x86_64-libimobiledevice) "
                "plus Apple's 'Apple Devices' app or iTunes for the USB driver  |  ffmpeg: winget install Gyan.FFmpeg")
    return "sudo apt install adb libimobiledevice-utils usbmuxd ffmpeg   (or your distro's equivalent)"


ADB_URL = "https://dl.google.com/android/repository/platform-tools-latest-{}.zip"


def download_adb(progress=None) -> str:
    """Download Google's platform-tools (adb) into the app's data folder. adb's license doesn't allow bundling it,
    so the app fetches it straight from Google once. Returns the folder that holds adb."""
    import sys
    import urllib.request
    import zipfile
    from .osutil import data_dir, human
    plat = "darwin" if IS_MAC else "windows" if IS_WINDOWS else "linux"
    base = data_dir()
    os.makedirs(base, exist_ok=True)
    tmp = os.path.join(base, "platform-tools.zip.part")

    def hook(blocks, bs, total):
        if progress and total > 0:
            progress(f"downloading adb from Google: {human(min(blocks * bs, total))} of {human(total)}")
    urllib.request.urlretrieve(ADB_URL.format(plat), tmp, hook)
    shutil.rmtree(os.path.join(base, "platform-tools"), ignore_errors=True)
    with zipfile.ZipFile(tmp) as z:
        z.extractall(base)
    os.remove(tmp)
    folder = os.path.join(base, "platform-tools")
    if not IS_WINDOWS:
        os.chmod(os.path.join(folder, "adb"), 0o755)
    if folder not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] += os.pathsep + folder
    if shutil.which("adb") is None:
        raise RuntimeError("adb was downloaded but can't be run")
    return folder


def missing_tools(include_optional=False) -> list:
    return [t for t in TOOLS if shutil.which(t) is None and (include_optional or t not in OPTIONAL)]


def run(cmd, timeout=120, check=False) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, stdin=subprocess.DEVNULL)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return r


def stream(cmd, on_line=None) -> int:
    """Run a long command. Without on_line its output goes straight to the terminal; with on_line every output
    line (progress bars split on carriage returns too) is passed to on_line."""
    if on_line is None:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL).wait()
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""
    while True:
        chunk = p.stdout.read1(4096) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts.pop()
        for line in parts:
            text = line.decode("utf-8", "replace").strip()
            if text:
                on_line(text)
    if buf.strip():
        on_line(buf.decode("utf-8", "replace").strip())
    return p.wait()


def watch_folder_size(folder: str, total: int, progress, stop: threading.Event):
    """Report how much of `total` bytes has arrived in `folder`, every 2 seconds, until stop is set."""
    from .osutil import human, tree_size
    while not stop.wait(2):
        done = tree_size(folder) if os.path.isdir(folder) else 0
        progress(f"{human(done)} of {human(total)} ({min(100, int(done * 100 / max(total, 1)))}%)")


# ---------------- Android ----------------
class Android:
    def __init__(self, serial: str, app: str = "smb"):
        self.serial, self.app = serial, app
        self.package, self.root = ANDROID_APPS[app]

    @staticmethod
    def list_devices() -> list:
        """-> [(serial, state)], state is 'device', 'unauthorized', 'offline', ..."""
        r = run(["adb", "devices"], timeout=30)
        out = []
        for line in r.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                out.append((parts[0], parts[1]))
        return out

    def adb(self, *args, timeout=120, check=False):
        return run(["adb", "-s", self.serial, *args], timeout=timeout, check=check)

    def shell(self, command: str, timeout=120) -> str:
        return self.adb("shell", command, timeout=timeout).stdout.replace("\r", "")

    def has_app(self) -> bool:
        return f"package:{self.package}" in self.shell(f"pm list packages {self.package}").split()

    def describe(self) -> str:
        model = self.shell("getprop ro.product.model").strip()
        ver = self.shell("getprop ro.build.version.release").strip()
        return f"{model} (Android {ver})"

    def app_version(self) -> str | None:
        for line in self.shell(f"dumpsys package {self.package}").splitlines():
            line = line.strip()
            if line.startswith("versionName="):
                return line.split("=", 1)[1]
        return None

    def backup_path(self) -> str:
        return f"{self.root}/Databases/msgstore.db.crypt15"

    def stat(self, path: str):
        """-> (mtime_seconds, size) or None"""
        out = self.shell(f"stat -c '%Y %s' \"{path}\" 2>/dev/null").strip().split()
        if len(out) == 2 and out[0].isdigit():
            return int(out[0]), int(out[1])
        return None

    def pull(self, remote: str, local: str, timeout=3600):
        os.makedirs(os.path.dirname(os.path.abspath(local)) or ".", exist_ok=True)
        self.adb("pull", remote, local, timeout=timeout, check=True)

    def media_listing(self) -> dict:
        """{relative path under Media/: size}"""
        remote = f"{self.root}/Media"
        out = self.shell(f"cd \"{remote}\" && find . -type f -exec stat -c '%s|%n' {{}} +", timeout=600)
        files = {}
        for line in out.splitlines():
            if "|" not in line:
                continue
            size, rel = line.split("|", 1)
            if size.isdigit():
                files[rel[2:] if rel.startswith("./") else rel] = int(size)
        return files

    def sync_media(self, dest: str, log=print, progress=None) -> tuple:
        """Copy the Media folder into dest/Media. First run: one bulk copy. Later runs: only new/changed files.
        progress(text) gets "x GB of y GB" updates during the bulk copy."""
        remote = f"{self.root}/Media"
        local = os.path.join(dest, "Media")
        listing = self.media_listing()
        if not os.path.isdir(local) or not any(os.scandir(local)):
            from .osutil import human
            total = sum(listing.values())
            log(f"   copying {len(listing):,} files ({human(total)}) in one go...")
            os.makedirs(dest, exist_ok=True)
            stop = threading.Event()
            if progress:
                threading.Thread(target=watch_folder_size, args=(local, total, progress, stop), daemon=True).start()
            try:
                self.adb("pull", remote, dest, timeout=24 * 3600, check=True)
            finally:
                stop.set()
            return len(listing), len(listing)
        todo = []
        for rel, size in listing.items():
            p = os.path.join(local, *rel.split("/"))
            if not os.path.isfile(p) or os.path.getsize(p) != size:
                todo.append(rel)
        t = time.time()
        for i, rel in enumerate(todo, 1):
            p = os.path.join(local, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            self.adb("pull", f"{remote}/{rel}", p, timeout=3600, check=True)
            if time.time() - t > 5:
                log(f"   {i}/{len(todo)} new files copied")
                t = time.time()
        return len(listing), len(todo)


# ---------------- iPhone ----------------
class IPhone:
    def __init__(self, udid: str):
        self.udid = udid

    @staticmethod
    def list_devices() -> list:
        r = run(["idevice_id", "-l"], timeout=30)
        return [l.strip() for l in r.stdout.splitlines() if l.strip()]

    def info(self, key: str, domain: str | None = None) -> str | None:
        cmd = ["ideviceinfo", "-u", self.udid, "-k", key] + (["-q", domain] if domain else [])
        r = run(cmd, timeout=30)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None

    def describe(self) -> str:
        return f"{self.info('DeviceName') or 'iPhone'} (iOS {self.info('ProductVersion') or '?'})"

    def paired(self) -> bool:
        return run(["idevicepair", "-u", self.udid, "validate"], timeout=30).returncode == 0

    def pair(self) -> tuple:
        r = run(["idevicepair", "-u", self.udid, "pair"], timeout=60)
        return r.returncode == 0, (r.stdout + r.stderr).strip()

    def backup_encrypted(self) -> bool | None:
        v = self.info("WillEncrypt", "com.apple.mobile.backup")
        return None if v is None else v.lower() == "true"

    def encryption_off(self, password: str) -> tuple:
        r = run(["idevicebackup2", "-u", self.udid, "encryption", "off", password], timeout=300)
        return r.returncode == 0, (r.stdout + r.stderr).strip()[-400:]

    def backup(self, folder: str, on_line=None) -> int:
        os.makedirs(folder, exist_ok=True)
        return stream(["idevicebackup2", "-u", self.udid, "backup", "--full", folder], on_line)

    def restore(self, folder: str, on_line=None) -> int:
        return stream(["idevicebackup2", "-u", self.udid, "restore", "--system", "--settings", folder], on_line)
