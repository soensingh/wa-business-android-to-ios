"""Decrypt WhatsApp's Android .crypt15 backup with the 64-digit end-to-end backup key (via wa-crypt-tools)."""
import re
import sqlite3
import zlib

from .osutil import sqlite_ro_uri


def clean_key(text: str) -> str | None:
    """Accept the key as shown by WhatsApp (groups of digits/letters with spaces). Returns 64 hex chars or None."""
    k = re.sub(r"[\s-]", "", text or "").lower()
    return k if re.fullmatch(r"[0-9a-f]{64}", k) else None


def decrypt_crypt15(src: str, dst: str, hexkey: str):
    try:
        from wa_crypt_tools.lib.db.dbfactory import DatabaseFactory
        from wa_crypt_tools.lib.key.keyfactory import KeyFactory
    except ImportError:
        raise SystemExit("wa-crypt-tools is missing: pip install wa-crypt-tools")
    key = KeyFactory.from_hex(hexkey)
    with open(src, "rb") as f:
        db = DatabaseFactory.from_file(f)
        data = db.decrypt(key, f.read())
    try:
        z = zlib.decompressobj()
        out = z.decompress(data)
        if not z.eof:
            raise ValueError("the backup file is truncated")
    except zlib.error:
        raise ValueError("decryption failed - the key doesn't match this backup")
    if not out.startswith(b"SQLite format 3\0"):
        raise ValueError("decryption failed - the result is not a database")
    with open(dst, "wb") as f:
        f.write(out)


def describe_msgstore(path: str) -> dict:
    db = sqlite3.connect(sqlite_ro_uri(path), uri=True)
    try:
        ok = db.execute("PRAGMA quick_check").fetchone()[0]
        chats = db.execute("SELECT count(*) FROM chat").fetchone()[0]
        msgs, last = db.execute("SELECT count(*), max(timestamp) FROM message WHERE timestamp > 0").fetchone()
    finally:
        db.close()
    return dict(ok=ok, chats=chats, messages=msgs, last_ms=last)
