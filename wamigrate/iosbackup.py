"""Read and modify an unencrypted iOS backup made by idevicebackup2 / Finder.

Layout: <backup>/Manifest.db (sqlite, table Files) + <backup>/<id[:2]>/<id> blobs,
where id = sha1("<domain>-<relativePath>"). Each Files row carries an
NSKeyedArchiver plist (MBFile) with size / mode / timestamps / inode.
"""
import copy
import hashlib
import os
import plistlib
import shutil
import sqlite3
import time

FLAG_FILE, FLAG_DIR, FLAG_LINK = 1, 2, 4


def file_id(domain: str, rel: str) -> str:
    return hashlib.sha1(f"{domain}-{rel}".encode("utf-8")).hexdigest()


class Backup:
    def __init__(self, path: str):
        self.path = path
        self.db = sqlite3.connect(os.path.join(path, "Manifest.db"))
        self.db.row_factory = sqlite3.Row
        self._next_inode = None

    # ---------- reading ----------
    def blob_path(self, fid: str) -> str:
        return os.path.join(self.path, fid[:2], fid)

    def row(self, domain: str, rel: str):
        return self.db.execute(
            "SELECT * FROM Files WHERE domain=? AND relativePath=?", (domain, rel)
        ).fetchone()

    def files(self, domain: str, like: str = "%", flags: int | None = None):
        q = "SELECT * FROM Files WHERE domain=? AND relativePath LIKE ?"
        args = [domain, like]
        if flags is not None:
            q += " AND flags=?"
            args.append(flags)
        return self.db.execute(q, args).fetchall()

    def extract(self, domain: str, rel: str, dest: str) -> bool:
        r = self.row(domain, rel)
        if r is None or r["flags"] != FLAG_FILE:
            return False
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        shutil.copyfile(self.blob_path(r["fileID"]), dest)
        return True

    @staticmethod
    def load_meta(blob: bytes) -> dict:
        return plistlib.loads(blob)

    @staticmethod
    def mbfile(meta: dict) -> dict:
        root = meta["$top"]["root"]
        return meta["$objects"][root.data if isinstance(root, plistlib.UID) else root]

    # ---------- writing ----------
    def _alloc_inode(self) -> int:
        if self._next_inode is None:
            hi = 0
            for (blob,) in self.db.execute("SELECT file FROM Files"):
                try:
                    hi = max(hi, int(self.mbfile(self.load_meta(blob)).get("InodeNumber", 0)))
                except Exception:
                    pass
            self._next_inode = hi + 1000
        self._next_inode += 1
        return self._next_inode

    def _make_meta(self, template_blob: bytes, rel: str, size: int, mtime: int) -> bytes:
        meta = copy.deepcopy(self.load_meta(template_blob))
        mb = self.mbfile(meta)
        objs = meta["$objects"]
        # point RelativePath at a fresh string object
        objs.append(rel)
        mb["RelativePath"] = plistlib.UID(len(objs) - 1)
        mb["Size"] = size
        for k in ("LastModified", "LastStatusChange", "Birth"):
            if k in mb:
                mb[k] = mtime
        mb["InodeNumber"] = self._alloc_inode()
        # drop per-file extras that would be wrong for a new file
        for k in ("ExtendedAttributes", "Digest", "EncryptionKey"):
            mb.pop(k, None)
        return plistlib.dumps(meta, fmt=plistlib.FMT_BINARY)

    def put_file(self, domain: str, rel: str, src: str, template_blob: bytes,
                 hardlink: bool = False, mtime: int | None = None) -> str:
        """Add or replace a file. `template_blob` = MBFile plist of a similar file."""
        fid = file_id(domain, rel)
        dst = self.blob_path(fid)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            os.remove(dst)
        if hardlink:
            try:
                os.link(src, dst)
            except OSError:          # different volume / no hard links: fall back to a copy
                shutil.copyfile(src, dst)
        else:
            shutil.copyfile(src, dst)
        size = os.path.getsize(dst)
        mtime = int(mtime if mtime is not None else time.time())
        existing = self.row(domain, rel)
        base = existing["file"] if existing is not None else template_blob
        blob = self._make_meta(base, rel, size, mtime)
        self.db.execute(
            "INSERT OR REPLACE INTO Files(fileID, domain, relativePath, flags, file) VALUES (?,?,?,?,?)",
            (fid, domain, rel, FLAG_FILE, blob),
        )
        return fid

    def ensure_dir(self, domain: str, rel: str, template_dir_blob: bytes):
        """Create directory rows for rel and all its parents."""
        parts = rel.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if self.row(domain, d) is None:
                blob = self._make_meta(template_dir_blob, d, 0, int(time.time()))
                self.db.execute(
                    "INSERT INTO Files(fileID, domain, relativePath, flags, file) VALUES (?,?,?,?,?)",
                    (file_id(domain, d), domain, d, FLAG_DIR, blob),
                )

    def commit(self):
        self.db.commit()
