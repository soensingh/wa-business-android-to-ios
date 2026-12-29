"""The guided move: 12 resumable steps. Runs in the terminal (`wamigrate start`) or in the app window (`wamigrate app`)."""
import datetime as dt
import json
import os
import shutil
import sys
import time

from . import __version__
from .decrypt import clean_key, decrypt_crypt15, describe_msgstore
from .devices import OPTIONAL, Android, IPhone, download_adb, install_hint, missing_tools
from .iosbackup import Backup
from .migrate import DOMAINS, make_logger, own_identity, run as run_migration
from .osutil import free_bytes, human
from .ui import Quit, TerminalUI, UI

REPO = "https://github.com/soensingh/wa-business-android-to-ios"
TESTED = {"smb": "2.26.49"}

STEPS = [
    ("tools", "Check this computer"),
    ("android", "Connect the Android"),
    ("android_backup", "Android: make a fresh backup and copy it"),
    ("decrypt", "Unlock the backup with your 64-digit key"),
    ("media", "Copy photos, videos and voice notes"),
    ("android_offline", "Put the Android in Airplane mode"),
    ("iphone", "Connect the iPhone"),
    ("iphone_prepare", "iPhone: register WhatsApp and get it ready"),
    ("iphone_backup", "Back up the iPhone"),
    ("convert", "Convert your chats into the backup"),
    ("restore", "Restore the iPhone"),
    ("finish", "Afterwards"),
]
STEP_IDS = [s for s, _ in STEPS]


def when(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d %b %Y, %H:%M")


class Wizard:
    def __init__(self, work: str, app: str = "smb", ui: UI | None = None):
        self.ui = ui or TerminalUI()
        self.work = os.path.abspath(os.path.expanduser(work))
        self.app = app
        self.state_path = os.path.join(self.work, "state.json")
        self.st = {"app": app, "done": []}
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.st = json.load(f)
            self.app = self.st.get("app", app)
        self.android_dir = os.path.join(self.work, "android")
        self.ios_dir = os.path.join(self.work, "ios-backup")
        self.convert_dir = os.path.join(self.work, "convert")

    # ---------------- state ----------------
    def save(self):
        os.makedirs(self.work, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.st, f, indent=1)
        os.replace(tmp, self.state_path)

    def done(self, step):
        if step not in self.st["done"]:
            self.st["done"].append(step)
        self.save()

    def redo_from(self, step):
        i = STEP_IDS.index(step)
        self.st["done"] = [s for s in self.st["done"] if STEP_IDS.index(s) < i]
        self.save()

    @property
    def msgstore(self):
        return os.path.join(self.android_dir, "msgstore.db")

    @property
    def backup(self):
        return os.path.join(self.ios_dir, self.st["udid"]) if self.st.get("udid") else None

    def live(self):
        """Callback for long-running tool output, if the front end shows it (the app does, the terminal inherits)."""
        return self.ui.progress if getattr(self.ui, "live_output", False) else None

    # ---------------- flow ----------------
    def run(self):
        ui = self.ui
        ui.welcome(__version__, self.work)
        if not self.st["done"]:
            self.intro()
        else:
            ui.overview(STEPS, self.st["done"])
        for i, (sid, title) in enumerate(STEPS, 1):
            if sid in self.st["done"]:
                continue
            ui.step(i, len(STEPS), sid, title)
            getattr(self, f"step_{sid}")()
            self.done(sid)
            ui.step_done(sid)
        ui.finished()

    def intro(self):
        ui = self.ui
        ui.text("This guides you through the whole move. It takes about an hour, mostly waiting.")
        ui.instructions([
            "This tool is unofficial and not made or approved by WhatsApp or Meta.",
            "WhatsApp may temporarily restrict your account after the move. It happened once, for 24 hours.",
            "At the end, your WHOLE iPhone is restored from a backup. A new iPhone is best.",
            "Your Android stays untouched as a fallback. Don't reset it until you're happy.",
            "Everything stays on this computer. Nothing is uploaded anywhere.",
        ], title="Please read this first:")
        ui.text("You need: both phones charged, both USB cables, and USB debugging turned on on the Android.\n"
                "If you stop at any point, you can continue later where you left off.")
        if not ui.confirm("I understand the risks and want to continue.", yes="I understand, start", no="Cancel"):
            raise Quit()
        self.save()

    # ---- 1 ----
    def step_tools(self):
        ui = self.ui
        if shutil.which("adb") is None:
            ui.text("To talk to the Android, this needs Google's free adb tool. Its license doesn't allow including "
                    "it here, so it's downloaded once, directly from Google (dl.google.com, about 15 MB).")
            if not ui.confirm("Download adb from Google now?", yes="Download", no="Stop"):
                raise Quit()
            try:
                download_adb(progress=ui.progress)
                ui.ok("adb downloaded")
            except Exception as e:
                raise SystemExit(f"Couldn't download adb ({e}). Check the internet connection and try again.")
        missing = missing_tools()
        if missing:
            ui.error("These programs are missing: " + ", ".join(missing))
            ui.text("Install them with:\n" + install_hint())
            raise SystemExit("Install the missing programs, then start again.")
        ui.ok("the phone tools are ready")
        if any(t in OPTIONAL for t in missing_tools(include_optional=True)):
            ui.info("ffmpeg isn't installed; video thumbnails will be made with macOS QuickLook instead")
        free = free_bytes(self.work)
        ui.ok(f"free space here: {human(free)}")
        if free < 20 * 1024 ** 3:
            ui.warn("You'll need roughly: your WhatsApp media + a full iPhone backup + a few GB.")
            if not ui.confirm("Continue anyway?", yes="Continue", no="Stop"):
                raise Quit()

    # ---- 2 ----
    def step_android(self):
        def check():
            devs = Android.list_devices()
            ready = [s for s, state in devs if state == "device"]
            if len(ready) == 1:
                return ready[0], None
            if any(state == "unauthorized" for _, state in devs):
                return None, "The Android is asking for permission: tap 'Allow' on the 'Allow USB debugging?' popup."
            if len(ready) > 1:
                return None, "More than one Android is connected. Unplug the others."
            return None, ("Looking for the Android… Connect it with a USB cable, unlock it, and turn on USB debugging\n"
                          "(Settings → About phone → tap 'Build number' 7 times, then Developer options → USB debugging).")
        a = Android(self.ui.wait_for(check), self.app)
        if not a.has_app():
            raise SystemExit(f"WhatsApp Business ({a.package}) isn't installed on this Android.")
        ver = a.app_version()
        self.st.update(android_serial=a.serial, android_app_version=ver)
        self.ui.ok(f"found {a.describe()}, WhatsApp Business {ver or '?'}")
        if ver and TESTED.get(self.app) and ver != TESTED[self.app]:
            self.ui.info(f"tested with version {TESTED[self.app]}. Other versions may work; the dry run will tell.")

    def android(self) -> Android:
        def check():
            ready = [s for s, state in Android.list_devices() if state == "device"]
            if self.st.get("android_serial") in ready:
                return Android(self.st["android_serial"], self.app), None
            return None, "The Android isn't connected. Plug it in and unlock it."
        return self.ui.wait_for(check)

    # ---- 3 ----
    def step_android_backup(self):
        ui = self.ui
        a = self.android()
        ui.instructions([
            "Settings → Chats → Chat backup → End-to-end encrypted backup → Turn on",
            'Choose "Use 64-digit encryption key instead" and write the key down\n'
            "(if it's already on with a 64-digit key, just keep your key handy)",
            'Back on the Chat backup screen, tap "Back up" and wait until it finishes',
        ], title="On the Android, in WhatsApp Business:")
        started = time.time()
        ui.pause("Backup finished")
        while True:
            s = a.stat(a.backup_path())
            if s is None:
                ui.warn("No backup file found on the phone yet. Make sure the backup finished.")
            else:
                mtime, size = s
                ui.info(f"backup on the phone: {when(mtime)}, {human(size)}")
                if mtime >= started - 3600 or ui.confirm("That backup isn't from just now. Use it anyway?",
                                                         yes="Use it", no="Check again"):
                    break
                ui.text("Tap 'Back up' again in WhatsApp Business and wait for it to finish.")
            ui.pause("Check again")
        dst = os.path.join(self.android_dir, "msgstore.db.crypt15")
        ui.progress("copying the backup…")
        a.pull(a.backup_path(), dst)
        ui.ok("backup copied to this computer")

    # ---- 4 ----
    def step_decrypt(self):
        ui = self.ui
        src = os.path.join(self.android_dir, "msgstore.db.crypt15")
        ui.text("Type or paste your 64-digit key (spaces are fine). It isn't shown or saved anywhere.")
        for attempt in range(5):
            key = clean_key(ui.secret("64-digit key:"))
            if key is None:
                ui.error("That isn't 64 digits/letters (0-9, a-f). Try again.")
                continue
            try:
                ui.progress("unlocking…")
                decrypt_crypt15(src, self.msgstore, key)
                break
            except Exception as e:
                ui.error(str(e))
        else:
            raise SystemExit("Couldn't unlock the backup. Check the key and try again.")
        info = describe_msgstore(self.msgstore)
        if info["ok"] != "ok":
            raise SystemExit("The unlocked database is damaged. Make a new backup on the Android and try again.")
        last = when(info["last_ms"] / 1000) if info["last_ms"] else "?"
        ui.ok(f"unlocked: {info['chats']:,} chats, {info['messages']:,} messages, newest from {last}")

    # ---- 5 ----
    def step_media(self):
        a = self.android()
        self.ui.progress("listing the media files on the phone…")
        total, copied = a.sync_media(self.android_dir, log=lambda m: self.ui.info(m.strip()),
                                     progress=self.ui.progress)
        self.ui.ok(f"{total:,} media files on the phone, {copied:,} copied now")

    # ---- 6 ----
    def step_android_offline(self):
        self.ui.text("Turn on Airplane mode on the Android now (and keep Wi-Fi off).\n"
                     "From here on, new messages wait on WhatsApp's servers and arrive on the iPhone after the move "
                     "instead of on the old phone.")
        self.ui.pause("Android is in Airplane mode")

    # ---- 7 ----
    def step_iphone(self):
        ui = self.ui

        def check():
            devs = IPhone.list_devices()
            if len(devs) == 1:
                return devs[0], None
            if len(devs) > 1:
                return None, "More than one iPhone is connected. Unplug the others."
            return None, "Looking for the iPhone… Connect it with a cable and unlock it."
        ip = IPhone(ui.wait_for(check))

        def paired():
            if ip.paired() or ip.pair()[0]:
                return True, None
            return None, "On the iPhone: tap 'Trust' on the 'Trust This Computer?' popup and enter your passcode."
        ui.wait_for(paired)
        self.st["udid"] = ip.udid
        ui.ok(f"found {ip.describe()}")

    def iphone(self) -> IPhone:
        def check():
            if self.st.get("udid") in IPhone.list_devices():
                return IPhone(self.st["udid"]), None
            return None, "The iPhone isn't connected. Plug it in and unlock it."
        return self.ui.wait_for(check)

    # ---- 8 ----
    def step_iphone_prepare(self):
        ui = self.ui
        ip = self.iphone()
        ui.instructions(["Install WhatsApp Business from the App Store, open it and register your SAME number.\n"
                         "Skip any restore it offers. (This signs the Android out. Don't open WhatsApp Business "
                         "on the Android again.)"], title="On the iPhone:")
        ui.pause("Registered")
        ui.instructions(["As soon as you see the (empty) chat list, turn on Airplane mode.\n"
                         "Don't use WhatsApp on the iPhone until the end: anything that happens on the iPhone after "
                         "the next step's backup is replaced by the restore."])
        ui.pause("iPhone is in Airplane mode")
        ui.instructions(["Turn off Find My: Settings → your name → Find My → Find My iPhone → Off.\n"
                         "(A restore is refused while it's on. Turn it back on at the end.)"])
        ui.pause("Find My is off")
        while True:
            enc = ip.backup_encrypted()
            if enc is False:
                ui.ok("iPhone backups are not encrypted (good: needed for this)")
                break
            if enc is None:
                ui.warn("Couldn't read the iPhone's backup setting. Continuing; the backup step will tell.")
                break
            ui.text("iPhone backups are encrypted with a password (set earlier in Finder or iTunes). This tool needs "
                    "an unencrypted backup; encryption can be turned back on later.\nNote: unencrypted backups don't "
                    "include Health data, saved passwords or Wi-Fi settings, so after the restore those may be "
                    "missing until iCloud syncs them back.")
            if not ui.confirm("Turn backup encryption off now?", yes="Turn it off", no="Stop"):
                raise Quit()
            ok, msg = ip.encryption_off(ui.secret("iPhone backup password:"))
            if not ok:
                ui.error(f"That didn't work: {msg}")

    # ---- 9 ----
    def step_iphone_backup(self):
        ui = self.ui
        ip = self.iphone()
        snap = os.path.join(self.convert_dir, "backup-before-import")
        if os.path.exists(snap):
            ui.info("removing the rollback copy from an earlier run (a new backup replaces it)")
            shutil.rmtree(snap)
        self.st.pop("converted", None)
        try:
            used = int(ip.info("TotalDataCapacity", "com.apple.disk_usage")) - \
                int(ip.info("TotalDataAvailable", "com.apple.disk_usage"))
            free = free_bytes(self.work)
            ui.info(f"the iPhone has about {human(used)} of data; free here: {human(free)}")
            if free < used * 1.1 and not ui.confirm("That may not fit. Try anyway?", yes="Try anyway", no="Stop"):
                raise Quit()
        except (TypeError, ValueError):
            pass
        ui.text("Backing up the iPhone. Keep it connected and unlocked; this can take a while.")
        while True:
            rc = ip.backup(self.ios_dir, on_line=self.live())
            if rc == 0 and os.path.exists(os.path.join(self.backup, "Manifest.db")):
                break
            ui.error("The backup didn't finish. Keep the iPhone unlocked and connected.")
            if not ui.confirm("Try again?", yes="Try again", no="Stop", default=True):
                raise Quit()
        bk = Backup(self.backup)
        domain = DOMAINS[self.app]
        has_data = bk.row(domain, "ChatStorage.sqlite") is not None
        pn, lid = own_identity(bk, domain, self.work) if has_data else (None, None)
        bk.db.close()
        if not has_data or not pn or not lid:
            self.redo_from("iphone_prepare")
            raise SystemExit("WhatsApp Business isn't fully set up in this backup. Finish registering WhatsApp "
                             "Business on the iPhone (until you see the chat list), then continue.")
        ui.ok("backup done, WhatsApp Business data found")

    # ---- 10 ----
    def step_convert(self):
        ui = self.ui
        if self.st.get("converted"):
            ui.info("This backup is already converted, nothing to do here.")
            ui.text("To convert again from scratch, start again from a new iPhone backup (step 9).")
            return
        ui.text("First a dry run: everything is converted, but nothing is changed yet.")
        logfile = make_logger(self.convert_dir, echo=False)

        def log(msg):
            logfile(msg)
            if msg.startswith("thumbnails: ") and "/" in msg and " in " not in msg:
                ui.progress(msg)
            elif "NULL -> 0" not in msg and not msg.startswith(("stats:", "skipped:")):
                ui.log(msg)
        ui.progress("converting… (about a minute per 100,000 messages)")
        s = run_migration(self.msgstore, self.android_dir, self.backup, self.convert_dir, app=self.app,
                          dry_run=True, log=log)
        sk = s["skipped"]
        ui.ok(f"ready: {s['chats_after']:,} chats, {s['messages_after']:,} messages "
              f"({s['messages_before']:,} were already on the iPhone)")
        ui.ok(f"media files: {s['media_files']:,}, calls in chats: {s['stats'].get('itype:59', 0):,}")
        if sk.get("chat:no_real_messages"):
            ui.info(f"skipped on purpose: {sk['chat:no_real_messages']:,} chats with no real messages "
                    "(only an encryption notice), to lower the risk of a restriction")
        not_moved = sum(sk.get(k, 0) for k in ("chat:newsletter", "chat:broadcast", "chat:bot", "chat:status"))
        if not_moved:
            ui.info(f"not moved: {not_moved:,} channels / broadcast lists / bot chats")
        ui.info(f"full details: {os.path.join(self.convert_dir, 'migrate.log')}")
        if not ui.confirm("Write this into the iPhone backup now? A rollback copy of the backup is kept.",
                          yes="Write into the backup", no="Stop"):
            raise Quit()
        ui.progress("writing into the backup…")
        run_migration(self.msgstore, self.android_dir, self.backup, self.convert_dir, app=self.app, log=log)
        self.st["converted"] = True
        self.save()
        ui.ok("the backup now contains your chats")

    # ---- 11 ----
    def step_restore(self):
        ui = self.ui
        ip = self.iphone()
        ui.text("Last step. This replaces EVERYTHING on the iPhone with the backup from step 9, now including your "
                "chats. Anything done on the iPhone since that backup is lost.")
        ui.instructions(["Find My must be off",
                         "Keep the cable connected and the iPhone unlocked; it restarts at the end"])
        if not ui.type_to_confirm("Type RESTORE to start", "RESTORE"):
            raise Quit()
        while True:
            ui.progress("restoring the iPhone…")
            rc = ip.restore(self.ios_dir, on_line=self.live())
            if rc == 0:
                break
            ui.error("The restore didn't finish. Common causes: Find My is still on, or the iPhone locked or was "
                     "disconnected. Your iPhone keeps its current data in that case.")
            if not ui.confirm("Try again?", yes="Try again", no="Stop", default=True):
                raise Quit()
        ui.ok("restore finished; the iPhone restarts now")

    # ---- 12 ----
    def step_finish(self):
        ui = self.ui
        ui.instructions([
            "Unlock it, turn off Airplane mode and open WhatsApp Business. Leave it open for a while: it downloads "
            "waiting messages and rebuilds search.",
            "Turn Find My back on.",
            "For the next few days: don't message lots of new people, send broadcasts or re-register, and don't "
            "open WhatsApp Business on the old Android.",
        ], title="When the iPhone has restarted:")
        ui.text("If something looks wrong, roll back with the copy of the untouched backup:\n"
                f"{os.path.join(self.convert_dir, 'backup-before-import')}\n(see \"To roll back\" in the README).")
        ui.text(f"Your work folder holds your unlocked chats and backups:\n{self.work}\n"
                "Keep it for a few days as a fallback, then delete it.")
        ui.text("Did it work? Please tell others which versions you used (no personal data):\n"
                f"{REPO}/issues/new?template=works-for-me.yml")


def run_wizard(w: Wizard) -> str:
    """Run until finished, stopped or failed. Returns 'done', 'stopped' or the error message."""
    try:
        w.run()
        return "done"
    except (Quit, KeyboardInterrupt):
        if os.path.isdir(w.work):
            w.save()
        return "stopped"
    except SystemExit as e:
        return str(e.code) if e.code not in (None, 0) else "stopped"


def main(work: str, app: str, redo: str | None = None):
    w = Wizard(work, app)
    if redo:
        if redo not in STEP_IDS:
            raise SystemExit(f"--redo must be one of: {', '.join(STEP_IDS)}")
        w.redo_from(redo)
    result = run_wizard(w)
    if result == "done":
        return
    if result != "stopped":
        print(f"   ✗ {result}")
    print("\nStopped. Run `wamigrate start` again to continue where you left off.")
    sys.exit(1)
