"""Write converted chats/messages into an iOS WhatsApp ChatStorage.sqlite (CoreData store)."""
import base64
import os
import sqlite3
import uuid as uuidlib

APPLE_EPOCH = 978307200  # 2001-01-01 in unix seconds


def apple_ts(ms: int | None):
    return None if ms is None else ms / 1000.0 - APPLE_EPOCH


def varint(n: int) -> bytes:
    out = bytearray()
    n &= (1 << 64) - 1
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def pb_field(num: int, value) -> bytes:
    """Encode one protobuf field. int -> varint, bytes/str -> length-delimited."""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        return varint(num << 3 | 0) + varint(value)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return varint(num << 3 | 2) + varint(len(value)) + value


def pb(*fields) -> bytes:
    return b"".join(pb_field(n, v) for n, v in fields if v is not None)


class ChatStorage:
    """Thin layer over ChatStorage.sqlite: PK allocation + row inserts."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=DELETE")
        self.ent, self.next_pk = {}, {}
        for r in self.db.execute("SELECT Z_ENT, Z_NAME, Z_MAX FROM Z_PRIMARYKEY"):
            self.ent[r["Z_NAME"]] = r["Z_ENT"]
            self.next_pk[r["Z_NAME"]] = (r["Z_MAX"] or 0) + 1
        self.cols = {t: [c[1] for c in self.db.execute(f"PRAGMA table_info({t})")]
                     for t in ("ZWACHATSESSION", "ZWAMESSAGE", "ZWAMEDIAITEM", "ZWAGROUPINFO",
                               "ZWAGROUPMEMBER", "ZWAMESSAGEINFO", "ZWAPROFILEPUSHNAME")}
        self.next_docid = (self.db.execute("SELECT MAX(ZDOCID) FROM ZWAMESSAGE").fetchone()[0] or 0) + 1

    def alloc(self, entity: str) -> int:
        pk = self.next_pk[entity]
        self.next_pk[entity] = pk + 1
        return pk

    def insert(self, table: str, entity: str, values: dict) -> int:
        pk = self.alloc(entity)
        row = {"Z_PK": pk, "Z_ENT": self.ent[entity], "Z_OPT": 1}
        row.update({k: v for k, v in values.items() if k in self.cols[table]})
        keys = ",".join(row)
        self.db.execute(f"INSERT INTO {table} ({keys}) VALUES ({','.join('?' * len(row))})",
                        list(row.values()))
        return pk

    def insert_with_pk(self, table: str, entity: str, pk: int, values: dict) -> int:
        """Insert a row whose Z_PK was reserved earlier with alloc()."""
        row = {"Z_PK": pk, "Z_ENT": self.ent[entity], "Z_OPT": 1}
        row.update({k: v for k, v in values.items() if k in self.cols[table]})
        self.db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                        list(row.values()))
        return pk

    def update(self, table: str, pk: int, values: dict):
        sets = ",".join(f"{k}=?" for k in values)
        self.db.execute(f"UPDATE {table} SET {sets} WHERE Z_PK=?", [*values.values(), pk])

    def finish(self):
        for name, nxt in self.next_pk.items():
            self.db.execute("UPDATE Z_PRIMARYKEY SET Z_MAX=? WHERE Z_NAME=?", (nxt - 1, name))
        self.db.commit()


class MediaPlacer:
    """Decides iOS media paths and remembers which local files go where in the backup."""

    def __init__(self, staging: str | None = None):
        self.files = []        # (relative path under Message/, source file)
        self.thumbs = []       # (relative path under Message/, source media, kind)
        self.staging = staging  # where generated files (e.g. merged .vcf) are written

    def place(self, chat_jid: str, src: str, ext: str) -> str:
        u = str(uuidlib.uuid4())
        rel = f"Media/{chat_jid}/{u[0]}/{u[1]}/{u}.{ext}"
        self.files.append((rel, src))
        return rel

    def place_bytes(self, chat_jid: str, data: bytes, ext: str) -> str:
        u = str(uuidlib.uuid4())
        rel = f"Media/{chat_jid}/{u[0]}/{u[1]}/{u}.{ext}"
        src = os.path.join(self.staging, "generated", f"{u}.{ext}")
        os.makedirs(os.path.dirname(src), exist_ok=True)
        with open(src, "wb") as f:
            f.write(data)
        self.files.append((rel, src))
        return rel

    def thumb_for(self, rel_media: str, src: str, kind: str) -> str:
        rel = rel_media.rsplit(".", 1)[0] + ".thumb"
        self.thumbs.append((rel, src, kind))
        return rel


def b64(v):
    if v is None:
        return None
    return base64.b64encode(v).decode() if isinstance(v, (bytes, bytearray)) else v


def ext_for(mime: str | None, path: str | None) -> str:
    if path and "." in os.path.basename(path):
        return path.rsplit(".", 1)[1].lower()
    m = (mime or "").split(";")[0].strip()
    return {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "video/mp4": "mp4",
            "audio/ogg": "opus", "audio/mpeg": "mp3", "audio/mp4": "m4a", "application/pdf": "pdf",
            "text/vcard": "vcf", "text/x-vcard": "vcf"}.get(m, "bin")
