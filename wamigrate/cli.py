"""Command line: `wamigrate start` (guided) plus the individual steps for advanced use."""
import argparse
import os
import shutil
import sys

from . import __version__
from .osutil import setup_console

APPS = {"business": "smb", "personal": "wa"}


def cmd_start(a):
    from .wizard import main as wizard
    wizard(a.work, APPS[a.app], redo=a.redo)


def cmd_check(a):
    from .devices import TOOLS, Android, IPhone, install_hint
    ok = True
    print(f"wamigrate {__version__}, Python {sys.version.split()[0]}")
    for t, why in TOOLS.items():
        found = shutil.which(t)
        ok &= bool(found)
        print(f"  {'✓' if found else '✗'} {t:<15} {why}")
    if not ok:
        print("\nInstall the missing tools:\n  " + install_hint())
        return 1
    try:
        import wa_crypt_tools  # noqa: F401
        print("  ✓ wa-crypt-tools  decrypts the Android backup")
    except ImportError:
        print("  ✗ wa-crypt-tools  missing: pip install wa-crypt-tools")
    print("\nAndroid: " + (", ".join(f"{s} ({st})" for s, st in Android.list_devices()) or "none connected"))
    print("iPhone:  " + (", ".join(IPhone.list_devices()) or "none connected"))
    return 0


def cmd_decrypt(a):
    import getpass
    from .decrypt import clean_key, decrypt_crypt15, describe_msgstore
    key = clean_key(getpass.getpass("64-digit key (hidden): "))
    if not key:
        raise SystemExit("That isn't a 64-digit key.")
    decrypt_crypt15(a.backup, a.out, key)
    info = describe_msgstore(a.out)
    print(f"ok: {info['chats']} chats, {info['messages']} messages -> {a.out}")


def cmd_media(a):
    from .devices import Android
    ready = [s for s, st in Android.list_devices() if st == "device"]
    if len(ready) != 1:
        raise SystemExit("Connect exactly one Android with USB debugging allowed.")
    total, copied = Android(ready[0], APPS[a.app]).sync_media(a.dest)
    print(f"files on phone: {total}, copied now: {copied}")


def cmd_convert(a):
    from .migrate import run_from_args
    run_from_args(a)


def main(argv=None):
    setup_console()
    ap = argparse.ArgumentParser(
        prog="wamigrate",
        description="Move WhatsApp Business chats from Android to iPhone (unofficial, offline). "
                    "Start with: wamigrate start")
    ap.add_argument("--version", action="version", version=f"wamigrate {__version__}")
    sub = ap.add_subparsers(dest="cmd", metavar="COMMAND")

    p = sub.add_parser("start", help="guided move, step by step (recommended)")
    p.add_argument("--work", default=os.path.join("~", "wamigrate"),
                   help="folder for backups and temporary files (default: ~/wamigrate)")
    p.add_argument("--app", choices=list(APPS), default="business",
                   help="which WhatsApp to move (default: business; personal is untested)")
    p.add_argument("--redo", metavar="STEP", help="redo from this step, e.g. --redo iphone_backup")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("check", help="check installed tools and connected phones")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("decrypt", help="decrypt an Android msgstore.db.crypt15 with your 64-digit key")
    p.add_argument("backup", help="msgstore.db.crypt15")
    p.add_argument("out", help="where to write msgstore.db")
    p.set_defaults(func=cmd_decrypt)

    p = sub.add_parser("media", help="copy WhatsApp media from the Android (only new files on later runs)")
    p.add_argument("dest", help="destination folder (a 'Media' folder is created inside)")
    p.add_argument("--app", choices=list(APPS), default="business")
    p.set_defaults(func=cmd_media)

    from .migrate import add_arguments
    p = sub.add_parser("convert", help="convert a decrypted msgstore into an iPhone backup (advanced)")
    add_arguments(p)
    p.set_defaults(func=cmd_convert)

    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 0
    return a.func(a) or 0


if __name__ == "__main__":
    sys.exit(main())
