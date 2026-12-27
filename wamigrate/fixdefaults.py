"""CoreData always writes 0 (never NULL) into non-optional numeric attributes. WhatsApp's fetches filter on
some of them (e.g. ZMESSAGEERRORSTATUS == 0), so imported rows with NULL there are invisible.

fill(db): for every numeric, non-relationship column that is never NULL in rows WhatsApp itself created,
replace NULL with 0 in all rows. Relationship (foreign key) columns are left alone.
"""
import sqlite3

TABLES = ["ZWAMESSAGE", "ZWACHATSESSION", "ZWAMEDIAITEM", "ZWAGROUPMEMBER", "ZWAGROUPINFO", "ZWAMESSAGEINFO",
          "ZWAPROFILEPUSHNAME", "ZWACHATPROPERTIES"]
# columns where NULL legitimately means "not set yet" for WhatsApp (search indexer picks these up)
KEEP_NULL = {("ZWAMESSAGE", "ZDOCID")}


def fk_columns(db, table):
    """CoreData creates an index '<TABLE>_<COLUMN>_INDEX' for every to-one relationship."""
    out = set()
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?", (table,)):
        if name.startswith(table + "_") and name.endswith("_INDEX"):
            out.add(name[len(table) + 1:-len("_INDEX")])
    return out


def fill(db: sqlite3.Connection, native_where: dict, log=print):
    """native_where: {table: SQL condition selecting rows WhatsApp created itself}"""
    total = 0
    for t in TABLES:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
            continue
        fks = fk_columns(db, t)
        cond = native_where.get(t)
        for cid, col, ctype, *_ in db.execute(f"PRAGMA table_info({t})").fetchall():
            if ctype not in ("INTEGER", "FLOAT") or col in ("Z_PK", "Z_ENT", "Z_OPT") or col in fks \
                    or (t, col) in KEEP_NULL:
                continue
            if cond:
                n_native, n_null = db.execute(f"SELECT count(*), sum({col} IS NULL) FROM {t} WHERE {cond}").fetchone()
                if not n_native or (n_null or 0) > 0:
                    continue   # WhatsApp itself leaves this NULL sometimes -> optional, don't touch
            cur = db.execute(f"UPDATE {t} SET {col}=0 WHERE {col} IS NULL")
            if cur.rowcount:
                log(f"   {t}.{col}: {cur.rowcount} NULL -> 0")
                total += cur.rowcount
    # a group's subject time: use its creation time (WhatsApp always has one)
    cur = db.execute("UPDATE ZWAGROUPINFO SET ZSUBJECTTIMESTAMP=coalesce(ZCREATIONDATE, 0) WHERE ZSUBJECTTIMESTAMP IS NULL")
    total += cur.rowcount
    return total
