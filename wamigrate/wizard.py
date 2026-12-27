"""`wamigrate start`: a guided, resumable walk through the whole move, one step at a time."""
import datetime as dt
import getpass
import json
import os
import shutil
import sys
import time

from . import __version__
from .decrypt import clean_key, decrypt_crypt15, describe_msgstore
from .devices import Android, IPhone, install_hint, missing_tools, run as run_cmd
from .iosbackup import Backup
from .migrate import DOMAINS, make_logger, own_identity, run as run_migration
from .osutil import free_bytes, human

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


class Quit(Exception):
    pass


# ---------------- small UI helpers ----------------
def say(text=""):
    print(text, flush=True)


def header(i, title):
    say()
    say(f"── Step {i} of {len(STEPS)} · {title} " + "─" * max(3, 60 - len(title)))


def ask(prompt: str) -> str:
    try:
        return input(f"{prompt} ").strip()
    except EOFError:
        raise Quit()


def pause(prompt="Press Enter when done (or type q to stop)."):
    if ask(f"  → {prompt}").lower() in ("q", "quit", "exit"):
        raise Quit()


def confirm(prompt: str, default=False) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        a = ask(f"  → {prompt} {hint}").lower()
        if a in ("q", "quit"):
            raise Quit()
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False


def secret(prompt: str) -> str:
    try:
        return getpass.getpass(f"  → {prompt} ")
    except EOFError:
        raise Quit()


def bullet(text):
    say(f"   • {text}")


def when(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d %b %Y, %H:%M")


# ---------------- the wizard ----------------
class Wizard:
    def __init__(self, work: str, app: str):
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

    # state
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

    # flow
    def start(self):
        say(f"wamigrate {__version__} — move WhatsApp Business chats from Android to iPhone")
        say(f"Work folder: {self.work}")
        if not self.st["done"]:
            self.intro()
        else:
            say("\nWelcome back. Progress so far:")
            for i, (sid, title) in enumerate(STEPS, 1):
                say(f"   {'✓' if sid in self.st['done'] else ' '} {i:>2}. {title}")
        for i, (sid, title) in enumerate(STEPS, 1):
            if sid in self.st["done"]:
                continue
            header(i, title)
            getattr(self, f"step_{sid}")()
            self.done(sid)

    def intro(self):
        say("""
This guides you through the whole move. It takes about an hour, mostly waiting.

Please read this first:
   • This tool is unofficial and not made or approved by WhatsApp or Meta.
   • WhatsApp may temporarily restrict your account after the move (it happened
     once, for 24 hours). Details: """ + REPO + """#account-restriction
   • At the end, your WHOLE iPhone is restored from a backup. A new iPhone is best.
   • Your Android stays untouched as a fallback. Don't reset it until you're happy.
   • Everything stays on this computer. Nothing is uploaded anywhere.

You need: both phones charged, both USB cables, and USB debugging turned on
on the Android (Settings → Developer options). If you stop at any point, run
`wamigrate start` again and it continues where it left off.""")
        if not confirm("I understand the risks and want to continue."):
            raise Quit()
        self.save()

    # ---- 1 ----
    def step_tools(self):
        missing = missing_tools()
        if missing:
            say("   These programs are missing: " + ", ".join(missing))
            say("   Install them with:\n     " + install_hint())
            say("   Then run `wamigrate start` again.")
            raise Quit()
        bullet("adb, libimobiledevice and ffmpeg are installed")
        free = free_bytes(self.work)
        bullet(f"free space here: {human(free)}")
        if free < 20 * 1024 ** 3:
            say("   ⚠ You'll need roughly: your WhatsApp media + a full iPhone backup + a few GB.")
            if not confirm("Continue anyway?"):
                raise Quit()

    # ---- 2 ----
    def step_android(self):
        while True:
            devs = Android.list_devices()
            ready = [s for s, state in devs if state == "device"]
            if len(ready) == 1:
                break
            if any(state == "unauthorized" for _, state in devs):
                say("   The Android is asking for permission: tap 'Allow' on the 'Allow USB debugging?' popup.")
            elif len(ready) > 1:
                say("   More than one Android is connected. Unplug the others.")
            else:
                say("   No Android found. Connect it with a USB cable, unlock it, and make sure USB debugging is on")
                say("   (Settings → About phone → tap 'Build number' 7 times, then Developer options → USB debugging).")
            pause("Press Enter to look again (or q to stop).")
        a = Android(ready[0], self.app)
        if not a.has_app():
            raise SystemExit(f"   WhatsApp Business ({a.package}) isn't installed on this Android.")
        ver = a.app_version()
        self.st.update(android_serial=a.serial, android_app_version=ver)
        bullet(f"found {a.describe()}, WhatsApp Business {ver or '?'}")
        if ver and TESTED.get(self.app) and ver != TESTED[self.app]:
            bullet(f"note: tested with version {TESTED[self.app]}. Other versions may work; the dry run will tell.")

    def android(self) -> Android:
        while True:
            ready = [s for s, state in Android.list_devices() if state == "device"]
            if self.st.get("android_serial") in ready:
                return Android(self.st["android_serial"], self.app)
            say("   The Android isn't connected. Plug it in and unlock it.")
            pause("Press Enter to try again (or q to stop).")

    # ---- 3 ----
    def step_android_backup(self):
        a = self.android()
        say("""   On the Android, in WhatsApp Business:
     1. Settings → Chats → Chat backup → End-to-end encrypted backup → Turn on
     2. Choose "Use 64-digit encryption key instead" and write the key down
        (if it's already on with a 64-digit key, just keep your key handy)
     3. Back on the Chat backup screen, tap "Back up" and wait until it finishes""")
        started = time.time()
        pause()
        while True:
            s = a.stat(a.backup_path())
            if s is None:
                say("   No backup file found on the phone yet. Make sure the backup finished.")
            else:
                mtime, size = s
                say(f"   Backup on the phone: {when(mtime)}, {human(size)}")
                if mtime >= started - 3600 or confirm("That backup isn't from just now. Use it anyway?"):
                    break
                say("   Tap 'Back up' again in WhatsApp Business and wait for it to finish.")
            pause("Press Enter to check again (or q to stop).")
        dst = os.path.join(self.android_dir, "msgstore.db.crypt15")
        a.pull(a.backup_path(), dst)
        bullet("backup copied to this computer")

    # ---- 4 ----
    def step_decrypt(self):
        src = os.path.join(self.android_dir, "msgstore.db.crypt15")
        say("   Type or paste your 64-digit key (spaces are fine). It isn't shown or saved anywhere.")
        for attempt in range(5):
            key = clean_key(secret("64-digit key:"))
            if key is None:
                say("   That isn't 64 digits/letters (0-9, a-f). Try again.")
                continue
            try:
                decrypt_crypt15(src, self.msgstore, key)
                break
            except Exception as e:
                say(f"   ✗ {e}")
        else:
            raise SystemExit("   Couldn't unlock the backup. Check the key and run `wamigrate start` again.")
        info = describe_msgstore(self.msgstore)
        if info["ok"] != "ok":
            raise SystemExit("   The unlocked database is damaged. Make a new backup on the Android and try again.")
        last = when(info["last_ms"] / 1000) if info["last_ms"] else "?"
        bullet(f"unlocked: {info['chats']:,} chats, {info['messages']:,} messages, newest from {last}")

    # ---- 5 ----
    def step_media(self):
        a = self.android()
        total, copied = a.sync_media(self.android_dir, log=say)
        bullet(f"{total:,} media files on the phone, {copied:,} copied now")

    # ---- 6 ----
    def step_android_offline(self):
        say("""   Turn on Airplane mode on the Android now (and keep Wi-Fi off).
   From here on, new messages wait on WhatsApp's servers and arrive on the
   iPhone after the move instead of on the old phone.""")
        pause()

    # ---- 7 ----
    def step_iphone(self):
        while True:
            devs = IPhone.list_devices()
            if len(devs) == 1:
                break
            if len(devs) > 1:
                say("   More than one iPhone is connected. Unplug the others.")
            else:
                say("   No iPhone found. Connect it with a cable and unlock it.")
            pause("Press Enter to look again (or q to stop).")
        ip = IPhone(devs[0])
        while not ip.paired():
            ok, msg = ip.pair()
            if ok:
                break
            say("   On the iPhone: tap 'Trust' on the 'Trust This Computer?' popup and enter your passcode.")
            pause("Press Enter when done (or q to stop).")
        self.st["udid"] = ip.udid
        bullet(f"found {ip.describe()}")

    def iphone(self) -> IPhone:
        while self.st.get("udid") not in IPhone.list_devices():
            say("   The iPhone isn't connected. Plug it in and unlock it.")
            pause("Press Enter to try again (or q to stop).")
        return IPhone(self.st["udid"])

    # ---- 8 ----
    def step_iphone_prepare(self):
        ip = self.iphone()
        say("""   On the iPhone:
     1. Install WhatsApp Business from the App Store, open it and register
        your SAME number. Skip any restore it offers. (This signs the Android
        out. Don't open WhatsApp Business on the Android again.)""")
        pause()
        say("""     2. As soon as you see the (empty) chat list, turn on Airplane mode.
        Don't use WhatsApp on the iPhone until the end: anything that happens
        on the iPhone after the next step's backup is replaced by the restore.""")
        pause()
        say("""     3. Turn off Find My: Settings → your name → Find My → Find My iPhone → Off.
        (A restore is refused while it's on. Turn it back on at the end.)""")
        pause()
        while True:
            enc = ip.backup_encrypted()
            if enc is False:
                bullet("iPhone backups are not encrypted (good: needed for this)")
                break
            if enc is None:
                say("   ⚠ Couldn't read the iPhone's backup setting. Continuing; the backup step will tell.")
                break
            say("""   iPhone backups are encrypted with a password (set earlier in Finder or iTunes).
   This tool needs an unencrypted backup. Encryption can be turned back on later
   in Finder/iTunes. Note: unencrypted backups don't include Health data, saved
   passwords or Wi-Fi settings, so after the restore those may be missing until
   iCloud syncs them back.""")
            if not confirm("Turn backup encryption off now?"):
                raise Quit()
            ok, msg = ip.encryption_off(secret("iPhone backup password:"))
            if not ok:
                say(f"   ✗ That didn't work: {msg}")

    # ---- 9 ----
    def step_iphone_backup(self):
        ip = self.iphone()
        snap = os.path.join(self.convert_dir, "backup-before-import")
        if os.path.exists(snap):
            say("   Removing the rollback copy from an earlier run (a new backup replaces it)...")
            shutil.rmtree(snap)
        self.st.pop("converted", None)
        try:
            used = int(ip.info("TotalDataCapacity", "com.apple.disk_usage")) - \
                   int(ip.info("TotalDataAvailable", "com.apple.disk_usage"))
            free = free_bytes(self.work)
            bullet(f"the iPhone has about {human(used)} of data; free here: {human(free)}")
            if free < used * 1.1 and not confirm("That may not fit. Try anyway?"):
                raise Quit()
        except (TypeError, ValueError):
            pass
        say("   Backing up the iPhone (keep it connected and unlocked; this can take a while)...")
        while True:
            rc = ip.backup(self.ios_dir)
            if rc == 0 and os.path.exists(os.path.join(self.backup, "Manifest.db")):
                break
            say("   ✗ The backup didn't finish. Keep the iPhone unlocked and connected.")
            if not confirm("Try again?", default=True):
                raise Quit()
        bk = Backup(self.backup)
        domain = DOMAINS[self.app]
        if bk.row(domain, "ChatStorage.sqlite") is None:
            self.redo_from("iphone_prepare")
            raise SystemExit("   WhatsApp Business data isn't in the backup. Finish registering WhatsApp Business on "
                             "the iPhone (until you see the chat list), then run `wamigrate start` again.")
        pn, lid = own_identity(bk, domain, self.work)
        bk.db.close()
        if not pn or not lid:
            self.redo_from("iphone_prepare")
            raise SystemExit("   Couldn't find your registered number in the iPhone backup. Finish registering "
                             "WhatsApp Business on the iPhone, then run `wamigrate start` again.")
        bullet("backup done, WhatsApp Business data found")

    # ---- 10 ----
    def step_convert(self):
        if self.st.get("converted"):
            say("   This backup is already converted, nothing to do here.")
            say("   (To convert again from scratch, start from a new iPhone backup: wamigrate start --redo iphone_backup)")
            return
        say("   First a dry run (nothing is changed yet)...")
        logfile = make_logger(self.convert_dir, echo=False)

        def log(msg):
            logfile(msg)
            if "NULL -> 0" not in msg and not msg.startswith(("stats:", "skipped:")):
                say(f"   {msg}")
        s = run_migration(self.msgstore, self.android_dir, self.backup, self.convert_dir, app=self.app,
                          dry_run=True, log=log)
        sk = s["skipped"]
        say("")
        bullet(f"ready: {s['chats_after']:,} chats, {s['messages_after']:,} messages "
               f"({s['messages_before']:,} were already on the iPhone)")
        bullet(f"media files: {s['media_files']:,}, calls in chats: {s['stats'].get('itype:59', 0):,}")
        if sk.get("chat:no_real_messages"):
            bullet(f"skipped on purpose: {sk['chat:no_real_messages']:,} chats with no real messages "
                   "(only an encryption notice), to lower the risk of a restriction")
        skipped_kinds = sum(sk.get(k, 0) for k in ("chat:newsletter", "chat:broadcast", "chat:bot", "chat:status"))
        if skipped_kinds:
            bullet(f"not moved: {skipped_kinds} channels / broadcast lists / bot chats")
        bullet(f"full details: {os.path.join(self.convert_dir, 'migrate.log')}")
        if not confirm("Write this into the iPhone backup now? (A rollback copy of the backup is kept.)"):
            raise Quit()
        run_migration(self.msgstore, self.android_dir, self.backup, self.convert_dir, app=self.app, log=log)
        self.st["converted"] = True
        self.save()

    # ---- 11 ----
    def step_restore(self):
        ip = self.iphone()
        say("""   Last step. This replaces EVERYTHING on the iPhone with the backup from step 9,
   now including your chats. Anything done on the iPhone since that backup is lost.
     • Find My must be off
     • Keep the cable connected and the iPhone unlocked; it restarts at the end""")
        if ask("  → Type RESTORE to start (anything else stops here):") != "RESTORE":
            raise Quit()
        while True:
            rc = ip.restore(self.ios_dir)
            if rc == 0:
                break
            say("""   ✗ The restore didn't finish. Common causes: Find My is still on, the iPhone
     locked or was disconnected. Your iPhone keeps its current data in that case.""")
            if not confirm("Try again?", default=True):
                raise Quit()
        bullet("restore finished; the iPhone restarts now")

    # ---- 12 ----
    def step_finish(self):
        say(f"""   When the iPhone has restarted:
     1. Unlock it, turn off Airplane mode and open WhatsApp Business. Leave it open
        for a while: it downloads waiting messages and rebuilds search.
     2. Turn Find My back on.
     3. For the next few days: don't message lots of new people, send broadcasts
        or re-register, and don't open WhatsApp Business on the old Android.

   If something looks wrong, roll back with the copy of the untouched backup:
     {os.path.join(self.convert_dir, 'backup-before-import')}
   (see "To roll back" in the README).

   Your work folder holds your unlocked chats and backups:
     {self.work}
   Keep it for a few days as a fallback, then delete it.

   Did it work? Please tell others which versions you used (no personal data):
     {REPO}/issues/new?template=works-for-me.yml""")


def main(work: str, app: str, redo: str | None = None):
    w = Wizard(work, app)
    if redo:
        if redo not in STEP_IDS:
            raise SystemExit(f"--redo must be one of: {', '.join(STEP_IDS)}")
        w.redo_from(redo)
    try:
        w.start()
        say("\nAll done. 🎉")
    except (Quit, KeyboardInterrupt):
        if os.path.isdir(w.work):
            w.save()
        say("\nStopped. Run `wamigrate start` again to continue where you left off.")
        sys.exit(1)
