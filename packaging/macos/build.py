"""Build wamigrate.app and a .dmg for macOS (Apple Silicon).

    brew install libimobiledevice
    python -m pip install pyinstaller pywebview .
    python packaging/macos/build.py

Bundles the libimobiledevice tools (with their libraries, relinked so they work without Homebrew). adb is not
bundled (Google's license doesn't allow redistribution); the app downloads it from Google when first needed.
Also writes the source code of every bundled GPL/LGPL component next to the .dmg, for the release.
The app is ad-hoc signed, not notarized."""
import argparse
import glob
import importlib.metadata as md
import json
import tarfile
import os
import re
import shutil
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build", "mac")
DIST = os.path.join(ROOT, "dist")
IDEVICE_TOOLS = ["idevice_id", "ideviceinfo", "idevicepair", "idevicebackup2"]
SYSTEM_PREFIXES = ("/usr/lib/", "/System/")


def sh(*cmd, **kw) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw).stdout


def version() -> str:
    with open(os.path.join(ROOT, "wamigrate", "__init__.py"), encoding="utf-8") as f:
        return re.search(r'__version__ = "([^"]+)"', f.read()).group(1)


def deps(path: str) -> list:
    """Non-system libraries a Mach-O file links to (as written in its load commands)."""
    out = []
    for line in sh("otool", "-L", path).splitlines()[1:]:
        dep = line.strip().split(" (compatibility")[0]
        if dep and not dep.startswith(SYSTEM_PREFIXES):
            out.append(dep)
    return out


def bundle_idevice_tools(dest: str, lic: str) -> list:
    """Copy the libimobiledevice tools plus every Homebrew library they need, rewriting the load paths.
    Returns the Homebrew formula names that were bundled."""
    prefix = sh("brew", "--prefix", "libimobiledevice").strip()
    lib = os.path.join(dest, "lib")
    os.makedirs(lib, exist_ok=True)
    done, todo = {}, []
    for t in IDEVICE_TOOLS:
        dst = os.path.join(dest, t)
        shutil.copyfile(os.path.realpath(os.path.join(prefix, "bin", t)), dst)
        os.chmod(dst, 0o755)
        todo.append((dst, True))
    while todo:
        path, is_exe = todo.pop()
        for dep in deps(path):
            if dep.startswith("@"):
                if dep.startswith(("@executable_path/lib/", "@loader_path/")):
                    continue
                raise SystemExit(f"unexpected relative dependency {dep} in {path}")
            name = os.path.basename(dep)
            if name not in done:
                target = os.path.join(lib, name)
                shutil.copyfile(os.path.realpath(dep), target)
                os.chmod(target, 0o644)
                sh("install_name_tool", "-id", f"@loader_path/{name}", target)
                done[name] = dep
                todo.append((target, False))
            new = f"@executable_path/lib/{name}" if is_exe else f"@loader_path/{name}"
            sh("install_name_tool", "-change", dep, new, path)
    for f in glob.glob(os.path.join(lib, "*")) + [os.path.join(dest, t) for t in IDEVICE_TOOLS]:
        sh("codesign", "--force", "--sign", "-", f)
        leftovers = [d for d in deps(f) if not d.startswith("@")]
        if leftovers:
            raise SystemExit(f"{f} still links to {leftovers}")
    # licenses of everything bundled (GPL / LGPL / Apache): copy from the Homebrew kegs
    formulas = []
    for name, dep in list(done.items()) + [("libimobiledevice", prefix + "/lib/x")]:
        keg = os.path.realpath(dep).split("/lib/")[0]
        pkg = os.path.basename(os.path.dirname(keg))
        if pkg not in formulas:
            formulas.append(pkg)
        for f in glob.glob(os.path.join(keg, "*")):
            if re.match(r"(COPYING|LICENSE|NOTICE|AUTHORS)", os.path.basename(f), re.I) and os.path.isfile(f):
                os.makedirs(os.path.join(lic, pkg), exist_ok=True)
                shutil.copyfile(f, os.path.join(lic, pkg, os.path.basename(f)))
    print(f"   bundled {len(IDEVICE_TOOLS)} iPhone tools and {len(done)} libraries from {', '.join(formulas)}")
    return formulas


def python_licenses(lic: str):
    """License files of every Python distribution in the build environment (they end up inside the app)."""
    n = 0
    for dist in md.distributions():
        name = dist.metadata["Name"]
        for f in dist.files or []:
            if re.search(r"(LICEN[CS]E|COPYING|NOTICE)", f.name, re.I):
                src = dist.locate_file(f)
                if os.path.isfile(src):
                    os.makedirs(os.path.join(lic, "python", name), exist_ok=True)
                    shutil.copyfile(src, os.path.join(lic, "python", name, f.name))
                    n += 1
    pylic = os.path.join(sys.base_prefix, "lib", f"python{sys.version_info.major}.{sys.version_info.minor}",
                         "LICENSE.txt")
    if os.path.isfile(pylic):
        os.makedirs(os.path.join(lic, "python", "Python"), exist_ok=True)
        shutil.copyfile(pylic, os.path.join(lic, "python", "Python", "LICENSE.txt"))
    print(f"   collected {n} Python license files")


def collect_sources(formulas: list, out: str):
    """Source code of the bundled copyleft components (GPL/LGPL), published next to the .dmg."""
    work = os.path.join(BUILD, "sources")
    os.makedirs(work, exist_ok=True)
    info = json.loads(sh("brew", "info", "--json=v2", *formulas))["formulae"]
    for f in info:
        url = f["urls"]["stable"]["url"]
        if f["license"] and re.search(r"GPL", str(f["license"])):
            dst = os.path.join(work, os.path.basename(url.split("?")[0]))
            print(f"   source: {url}")
            urllib.request.urlretrieve(url, dst)
    subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "--no-binary", ":all:", "-d", work,
                    f"wa-crypt-tools=={md.version('wa-crypt-tools')}"], check=True, capture_output=True)
    with tarfile.open(out, "w:gz") as t:
        t.add(work, arcname="third-party-sources")
    print(f"   sources: {out}")


def min_macos(folder: str) -> str:
    """Highest 'minos' among the bundled Mach-O files: Homebrew builds for the macOS it runs on, so the app can't
    claim to support anything older than that."""
    best = (12, 0)
    for root, _, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            r = subprocess.run(["vtool", "-show-build", p], capture_output=True, text=True)
            for m in re.finditer(r"minos (\d+)\.(\d+)", r.stdout):
                best = max(best, (int(m.group(1)), int(m.group(2))))
    return f"{best[0]}.{best[1]}"


def make_icns(png: str, out: str):
    iconset = os.path.join(BUILD, "wamigrate.iconset")
    shutil.rmtree(iconset, ignore_errors=True)
    os.makedirs(iconset)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = size * scale
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            sh("sips", "-z", str(px), str(px), png, "--out", os.path.join(iconset, name))
    sh("iconutil", "-c", "icns", iconset, "-o", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-sources", action="store_true", help="skip downloading third-party sources")
    a = ap.parse_args()
    ver = version()
    print(f"building wamigrate {ver} for macOS")
    shutil.rmtree(BUILD, ignore_errors=True)
    os.makedirs(BUILD)
    tools = os.path.join(BUILD, "tools")
    lic = os.path.join(BUILD, "licenses")
    os.makedirs(tools)
    formulas = bundle_idevice_tools(tools, lic)
    python_licenses(lic)
    shutil.copyfile(os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"), os.path.join(lic, "THIRD_PARTY_NOTICES.md"))
    shutil.copyfile(os.path.join(ROOT, "LICENSE"), os.path.join(lic, "wamigrate-LICENSE.txt"))
    icns = os.path.join(BUILD, "wamigrate.icns")
    make_icns(os.path.join(HERE, "icon.png"), icns)

    app = os.path.join(DIST, "wamigrate.app")
    shutil.rmtree(app, ignore_errors=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "wamigrate",
        "--icon", icns, "--osx-bundle-identifier", "io.github.soensingh.wamigrate",
        "--distpath", DIST, "--workpath", os.path.join(BUILD, "pyinstaller"), "--specpath", BUILD,
        "--add-data", f"{os.path.join(ROOT, 'wamigrate', 'web')}:wamigrate/web",
        "--collect-submodules", "wa_crypt_tools", "--collect-data", "wa_crypt_tools",
        os.path.join(ROOT, "packaging", "app_main.py")], check=True)

    # programs next to the Python runtime (sys._MEIPASS = Contents/Frameworks), license texts in Resources
    shutil.copytree(tools, os.path.join(app, "Contents", "Frameworks", "tools"), symlinks=True)
    shutil.copytree(lic, os.path.join(app, "Contents", "Resources", "licenses"))
    plist = os.path.join(app, "Contents", "Info.plist")
    minos = min_macos(tools)
    print(f"   needs macOS {minos} or newer")
    for key, val in (("CFBundleShortVersionString", ver), ("CFBundleVersion", ver),
                     ("LSMinimumSystemVersion", minos), ("NSHumanReadableCopyright",
                      "MIT License. Unofficial; not affiliated with WhatsApp or Meta.")):
        subprocess.run(["plutil", "-replace", key, "-string", val, plist], check=True)
    sh("codesign", "--force", "--sign", "-", app)
    sh("codesign", "--verify", "--deep", "--strict", app)
    print(f"   app: {app}")

    stage = os.path.join(BUILD, "dmg")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    shutil.copytree(app, os.path.join(stage, "wamigrate.app"), symlinks=True)
    os.symlink("/Applications", os.path.join(stage, "Applications"))
    dmg = os.path.join(DIST, "wamigrate-mac-apple-silicon.dmg")   # fixed name: .../releases/latest/download/<name>
    if os.path.exists(dmg):
        os.remove(dmg)
    sh("hdiutil", "create", "-volname", f"wamigrate {ver}", "-srcfolder", stage, "-ov", "-format", "UDZO", dmg)
    print(f"   dmg: {dmg} ({os.path.getsize(dmg) / 1e6:.0f} MB)")
    if not a.no_sources:
        collect_sources(formulas, os.path.join(DIST, f"wamigrate-{ver}-third-party-sources.tar.gz"))


if __name__ == "__main__":
    main()
