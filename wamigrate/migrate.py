"""End-to-end: Android msgstore -> iOS WhatsApp (Business) inside an unencrypted iPhone backup.

    python -m wamigrate.migrate --msgstore msgstore.db --media <folder with Media/> \
        --backup <backup dir>/<UDID> --work <work dir> [--app smb|wa] [--dry-run]
"""
import argparse
import os
import plistlib
import shutil
import sqlite3
import time

from .android import AndroidStore
from .callhistory import fill as fill_calls
from .convert import Converter
from .fixdefaults import fill as fill_defaults
from .inject import SMB_DOMAIN, WA_DOMAIN, inject
from .iosbackup import Backup
from .ios_writer import ChatStorage


def own_identity(bk: Backup, domain: str, work: str):
    """Read the iPhone account's own phone jid and lid from WhatsApp's shared preferences in the backup."""
    group = domain.split("-", 1)[1]                      # group.net.whatsapp.WhatsAppSMB.shared
    tmp = os.path.join(work, "prefs.plist")
    if not bk.extract(domain, f"Library/Preferences/{group}.plist", tmp):
        return None, None
    try:
        with open(tmp, "rb") as f:
            prefs = plistlib.load(f)
    finally:
        os.remove(tmp)
    pn, lid = prefs.get("OwnJabberID"), prefs.get("lid")
    pn = pn if isinstance(pn, str) and pn.endswith("@s.whatsapp.net") else None
    lid = lid if isinstance(lid, str) and lid.endswith("@lid") else None
    return pn, lid


def main():
    ap = argparse.ArgumentParser(description="Move Android WhatsApp (Business) chats into an iPhone backup.")
    ap.add_argument("--msgstore", required=True, help="decrypted Android msgstore.db")
    ap.add_argument("--media", required=True, help="folder that contains the Android 'Media' folder")
    ap.add_argument("--backup", required=True, help="unencrypted iPhone backup folder (the one with Manifest.db)")
    ap.add_argument("--work", required=True, help="scratch folder for the converted database and logs")
    ap.add_argument("--app", choices=["smb", "wa"], default="smb", help="smb = WhatsApp Business (default), wa = WhatsApp")
    ap.add_argument("--own-pn", help="your jid, e.g. 15551234567@s.whatsapp.net (default: read from the backup)")
    ap.add_argument("--own-lid", help="your lid, e.g. 123456789012345@lid (default: read from the backup)")
    ap.add_argument("--keep-search-index", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="convert only, do not touch the backup")
    ap.add_argument("--only", nargs="*", help="trial: only these chat jids (iOS form, e.g. 1203...@g.us or NNN@lid)")
    a = ap.parse_args()
    for p in (a.msgstore, a.media, os.path.join(a.backup, "Manifest.db")):
        if not os.path.exists(p):
            raise SystemExit(f"not found: {p}")

    domain = SMB_DOMAIN if a.app == "smb" else WA_DOMAIN
    os.makedirs(a.work, exist_ok=True)
    logf = open(os.path.join(a.work, "migrate.log"), "a")

    def log(msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    bk = Backup(a.backup)
    pn, lid = own_identity(bk, domain, a.work)
    a.own_pn, a.own_lid = a.own_pn or pn, a.own_lid or lid
    if not a.own_pn or not a.own_lid:
        raise SystemExit("Could not read your own number/lid from the backup: register the app on the iPhone, "
                         "back up again, or pass --own-pn and --own-lid")
    log(f"own account: {a.own_pn.split('@')[0][:4]}... / lid {a.own_lid.split('@')[0][:4]}...")
    target = os.path.join(a.work, "ChatStorage.sqlite")
    for sfx in ("", "-wal", "-shm"):
        p = target + sfx
        if os.path.exists(p):
            os.remove(p)
    if not bk.extract(domain, "ChatStorage.sqlite", target):
        raise SystemExit(f"No ChatStorage.sqlite in {domain}: register/open the app on the iPhone, then back up again")
    bk.extract(domain, "ChatStorage.sqlite-wal", target + "-wal")
    db = sqlite3.connect(target)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.execute("PRAGMA journal_mode=DELETE")
    before = db.execute("SELECT (SELECT count(*) FROM ZWACHATSESSION), (SELECT count(*) FROM ZWAMESSAGE)").fetchone()
    db.close()
    shutil.copyfile(target, target + ".orig")
    log(f"target {domain}: {before[0]} chats / {before[1]} messages before import")

    cs = ChatStorage(target)
    pre_max = {n: (cs.next_pk[n] - 1) for n in cs.next_pk}
    conv = Converter(AndroidStore(a.msgstore), cs, a.media, a.own_pn, a.own_lid,
                     staging=os.path.join(a.work, "staging"), log=log, only_keys=a.only)
    conv.run()
    cs.finish()
    ents = {"ZWAMESSAGE": "WAMessage", "ZWACHATSESSION": "WAChatSession", "ZWAMEDIAITEM": "WAMediaItem",
            "ZWAGROUPMEMBER": "WAGroupMember", "ZWAGROUPINFO": "WAGroupInfo", "ZWAMESSAGEINFO": "WAMessageInfo"}
    n = fill_defaults(cs.db, {t: f"Z_PK<={pre_max.get(e, 0)}" for t, e in ents.items()}, log)
    cs.db.commit()
    log(f"defaults: {n} NULL numeric fields set to 0 (as CoreData does)")
    db = sqlite3.connect(target)
    ok = db.execute("PRAGMA integrity_check").fetchone()[0]
    after = db.execute("SELECT (SELECT count(*) FROM ZWACHATSESSION), (SELECT count(*) FROM ZWAMESSAGE)").fetchone()
    db.execute("VACUUM")
    db.close()
    log(f"converted: {after[0]} chats / {after[1]} messages, integrity={ok}")
    if ok != "ok":
        raise SystemExit("integrity check failed - not touching the backup")
    if a.dry_run:
        log("dry run: backup untouched")
        return
    snap = os.path.join(a.work, "backup-before-import")
    if not os.path.exists(snap):
        # APFS clone: instant, uses no extra disk; this is the rollback point
        rc = os.system(f'cp -c -R "{a.backup}" "{snap}"')
        if rc != 0:
            raise SystemExit("could not snapshot the backup (cp -c needs --work on the same APFS volume as "
                             "--backup) - aborting before any change")
        log(f"rollback snapshot: {snap}")
    inject(a.backup, domain, target, conv.placer, conv.thumb_blobs, os.path.join(a.work, "staging"),
           lid_pairs=conv.lid_pairs, drop_search_index=not a.keep_search_index,
           calls=lambda p: fill_calls(p, conv.st, conv.pref, a.own_lid, log), log=log)
    log("backup ready to restore")


if __name__ == "__main__":
    main()
