"""Put a converted ChatStorage.sqlite + media + thumbnails into an unencrypted iOS backup (in place)."""
import os
import shutil
import sqlite3
import time

from .iosbackup import FLAG_DIR, FLAG_FILE, Backup
from .ios_writer import APPLE_EPOCH
from .thumbs import make_all

SMB_DOMAIN = "AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared"
WA_DOMAIN = "AppDomainGroup-group.net.whatsapp.WhatsApp.shared"


def templates(bk: Backup, domain: str):
    f = bk.db.execute("SELECT file FROM Files WHERE domain=? AND flags=1 AND relativePath='ChatStorage.sqlite'",
                      (domain,)).fetchone()
    if f is None:
        f = bk.db.execute("SELECT file FROM Files WHERE domain=? AND flags=1 LIMIT 1", (domain,)).fetchone()
    d = bk.db.execute("SELECT file FROM Files WHERE domain=? AND flags=2 AND relativePath='Message'",
                      (domain,)).fetchone()
    if d is None:
        d = bk.db.execute("SELECT file FROM Files WHERE domain=? AND flags=2 LIMIT 1", (domain,)).fetchone()
    if f is None or d is None:
        raise SystemExit(f"backup has no file/dir rows for {domain} - is the app installed and opened?")
    return f[0], d[0]


def add_lid_pairs(lid_db: str, pairs: dict, log=print):
    """Add lid<->phone pairs to LID.sqlite ZWAZACCOUNT (skips ones iOS already knows)."""
    db = sqlite3.connect(lid_db)
    db.execute("PRAGMA journal_mode=DELETE")
    ent, zmax = db.execute("SELECT Z_ENT, Z_MAX FROM Z_PRIMARYKEY WHERE Z_NAME='WAZAccount'").fetchone()
    known = {r[0] for r in db.execute("SELECT ZIDENTIFIER FROM ZWAZACCOUNT")}
    now = time.time() - APPLE_EPOCH
    n = 0
    for lid, pn in pairs.items():
        if lid in known or not pn:
            continue
        zmax += 1
        db.execute("INSERT INTO ZWAZACCOUNT (Z_PK, Z_ENT, Z_OPT, ZCURRENTPHONENUMBERSHARINGSTATE, ZSTATE, ZUSERTYPE,"
                   " ZCREATEDAT, ZIDENTIFIER, ZPHONENUMBER) VALUES (?,?,1,0,1,0,?,?,?)",
                   (zmax, ent, now, lid, pn.split("@")[0]))
        n += 1
    db.execute("UPDATE Z_PRIMARYKEY SET Z_MAX=? WHERE Z_NAME='WAZAccount'", (zmax,))
    db.commit()
    db.close()
    log(f"LID.sqlite: +{n} lid/phone pairs")


def inject(backup_dir: str, domain: str, chatstorage: str, placer, thumb_blobs, staging: str,
           lid_pairs: dict | None = None, drop_search_index: bool = True, calls=None, log=print):
    """calls: optional callable(path) that fills an extracted CallHistory.sqlite"""
    bk = Backup(backup_dir)
    ftpl, dtpl = templates(bk, domain)

    # 1. thumbnails
    tdir = os.path.join(staging, "thumbs")
    t = time.time()
    res = make_all(placer.thumbs, tdir, workers=os.cpu_count() or 8,
                   progress=lambda d, n: log(f"thumbnails: {d:,}/{n:,}"))
    ok = sum(res.values())
    log(f"thumbnails: {ok}/{len(res)} generated in {time.time()-t:.0f}s")
    for rel, data in thumb_blobs:
        p = os.path.join(tdir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        res[rel] = True

    # 2. media + thumbs (hard links: no extra disk space)
    dirs = set()
    n = 0
    for rel, src in placer.files:
        d = "Message/" + rel.rsplit("/", 1)[0]
        if d not in dirs:
            bk.ensure_dir(domain, d, dtpl)
            dirs.add(d)
        bk.put_file(domain, "Message/" + rel, src, ftpl, hardlink=True, mtime=int(os.path.getmtime(src)))
        n += 1
    for rel, good in res.items():
        if not good:
            continue
        d = "Message/" + rel.rsplit("/", 1)[0]
        if d not in dirs:
            bk.ensure_dir(domain, d, dtpl)
            dirs.add(d)
        bk.put_file(domain, "Message/" + rel, os.path.join(tdir, rel), ftpl, hardlink=True)
    log(f"media: {n} files + {ok + len(thumb_blobs)} thumbnails placed in {len(dirs)} folders")

    # 3. databases
    bk.put_file(domain, "ChatStorage.sqlite", chatstorage, ftpl)
    for suffix in ("-wal", "-shm"):
        r = bk.row(domain, "ChatStorage.sqlite" + suffix)
        if r is not None:
            bk.db.execute("DELETE FROM Files WHERE fileID=?", (r["fileID"],))
            try:
                os.remove(bk.blob_path(r["fileID"]))
            except FileNotFoundError:
                pass
    if lid_pairs:
        lid_tmp = os.path.join(staging, "LID.sqlite")
        if bk.extract(domain, "LID.sqlite", lid_tmp):
            add_lid_pairs(lid_tmp, lid_pairs, log)
            bk.put_file(domain, "LID.sqlite", lid_tmp, ftpl)
    if calls is not None:
        ch_tmp = os.path.join(staging, "CallHistory.sqlite")
        if bk.extract(domain, "CallHistory.sqlite", ch_tmp):
            calls(ch_tmp)
            bk.put_file(domain, "CallHistory.sqlite", ch_tmp, ftpl)
        else:
            log("no CallHistory.sqlite in backup - Calls tab not filled")
    if drop_search_index:
        for r in bk.files(domain, "fts/%"):
            bk.db.execute("DELETE FROM Files WHERE fileID=?", (r["fileID"],))
            if r["flags"] == FLAG_FILE:
                try:
                    os.remove(bk.blob_path(r["fileID"]))
                except FileNotFoundError:
                    pass
        log("search index removed (WhatsApp rebuilds it)")
    bk.commit()
    log("Manifest.db updated")
