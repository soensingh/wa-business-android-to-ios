"""Convert an Android msgstore into iOS WhatsApp (Business) data inside an unencrypted iPhone backup.

    wamigrate convert --msgstore msgstore.db --media <folder with Media/> \\
        --backup <backup dir>/<UDID> --work <work dir> [--app smb|wa] [--dry-run]

(`python -m wamigrate.migrate ...` works too.) Most people should use the guided `wamigrate start` instead.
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
from .osutil import setup_console, snapshot

DOMAINS = {"smb": SMB_DOMAIN, "wa": WA_DOMAIN}


def own_identity(bk: Backup, domain: str, work: str):
    """Read the iPhone account's own phone jid and lid from WhatsApp's shared preferences in the backup."""
    group = domain.split("-", 1)[1]                      # group.net.whatsapp.WhatsAppSMB.shared
    tmp = os.path.join(work, "prefs.plist")
    os.makedirs(work, exist_ok=True)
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


def make_logger(work: str, echo=True):
    os.makedirs(work, exist_ok=True)
    logf = open(os.path.join(work, "migrate.log"), "a", encoding="utf-8")

    def log(msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        if echo:
            print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()
    return log


def run(msgstore: str, media: str, backup: str, work: str, app: str = "smb", own_pn=None, own_lid=None,
        keep_search_index=False, dry_run=False, only=None, take_snapshot=True, log=None) -> dict:
    """Convert and (unless dry_run) write into the backup. Returns a summary dict."""
    for p in (msgstore, media, os.path.join(backup, "Manifest.db")):
        if not os.path.exists(p):
            raise SystemExit(f"not found: {p}")
    domain = DOMAINS[app]
    log = log or make_logger(work)

    bk = Backup(backup)
    pn, lid = own_identity(bk, domain, work)
    own_pn, own_lid = own_pn or pn, own_lid or lid
    if not own_pn or not own_lid:
        raise SystemExit("Could not read your own number/lid from the backup: register the app on the iPhone, "
                         "back up again, or pass --own-pn and --own-lid")
    log(f"own account: {own_pn.split('@')[0][:4]}... / lid {own_lid.split('@')[0][:4]}...")
    target = os.path.join(work, "ChatStorage.sqlite")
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
    conv = Converter(AndroidStore(msgstore), cs, media, own_pn, own_lid,
                     staging=os.path.join(work, "staging"), log=log, only_keys=only)
    conv.run()
    cs.finish()
    ents = {"ZWAMESSAGE": "WAMessage", "ZWACHATSESSION": "WAChatSession", "ZWAMEDIAITEM": "WAMediaItem",
            "ZWAGROUPMEMBER": "WAGroupMember", "ZWAGROUPINFO": "WAGroupInfo", "ZWAMESSAGEINFO": "WAMessageInfo"}
    n = fill_defaults(cs.db, {t: f"Z_PK<={pre_max.get(e, 0)}" for t, e in ents.items()}, log)
    cs.db.commit()
    cs.db.close()
    log(f"defaults: {n} NULL numeric fields set to 0 (as CoreData does)")
    db = sqlite3.connect(target)
    ok = db.execute("PRAGMA integrity_check").fetchone()[0]
    after = db.execute("SELECT (SELECT count(*) FROM ZWACHATSESSION), (SELECT count(*) FROM ZWAMESSAGE)").fetchone()
    db.execute("VACUUM")
    db.close()
    log(f"converted: {after[0]} chats / {after[1]} messages, integrity={ok}")
    summary = dict(chats_before=before[0], messages_before=before[1], chats_after=after[0],
                   messages_after=after[1], integrity=ok, stats=dict(conv.stats), skipped=dict(conv.skipped),
                   media_files=len(conv.placer.files), snapshot=None)
    if ok != "ok":
        raise SystemExit("integrity check failed - not touching the backup")
    if dry_run:
        log("dry run: backup untouched")
        return summary
    snap = os.path.join(work, "backup-before-import")
    if take_snapshot and not os.path.exists(snap):
        how = snapshot(backup, snap, log)
        log(f"rollback copy of the untouched backup ({how}): {snap}")
    if os.path.exists(snap):
        summary["snapshot"] = snap
    inject(backup, domain, target, conv.placer, conv.thumb_blobs, os.path.join(work, "staging"),
           lid_pairs=conv.lid_pairs, drop_search_index=not keep_search_index,
           calls=lambda p: fill_calls(p, conv.st, conv.pref, own_lid, log), log=log)
    log("backup ready to restore")
    return summary


def add_arguments(ap: argparse.ArgumentParser):
    ap.add_argument("--msgstore", required=True, help="decrypted Android msgstore.db")
    ap.add_argument("--media", required=True, help="folder that contains the Android 'Media' folder")
    ap.add_argument("--backup", required=True, help="unencrypted iPhone backup folder (the one with Manifest.db)")
    ap.add_argument("--work", required=True, help="scratch folder for the converted database and logs")
    ap.add_argument("--app", choices=["smb", "wa"], default="smb", help="smb = WhatsApp Business (default), wa = WhatsApp")
    ap.add_argument("--own-pn", help="your jid, e.g. 15551234567@s.whatsapp.net (default: read from the backup)")
    ap.add_argument("--own-lid", help="your lid, e.g. 123456789012345@lid (default: read from the backup)")
    ap.add_argument("--keep-search-index", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="convert only, do not touch the backup")
    ap.add_argument("--no-snapshot", action="store_true", help="don't keep a rollback copy of the backup")
    ap.add_argument("--only", nargs="*", help="trial: only these chat jids (iOS form, e.g. 1203...@g.us or NNN@lid)")


def run_from_args(a):
    run(a.msgstore, a.media, a.backup, a.work, app=a.app, own_pn=a.own_pn, own_lid=a.own_lid,
        keep_search_index=a.keep_search_index, dry_run=a.dry_run, only=a.only, take_snapshot=not a.no_snapshot)


def main():
    setup_console()
    ap = argparse.ArgumentParser(description="Move Android WhatsApp (Business) chats into an iPhone backup.")
    add_arguments(ap)
    run_from_args(ap.parse_args())


if __name__ == "__main__":
    main()
