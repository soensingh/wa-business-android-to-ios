"""Fill iOS CallHistory.sqlite (the Calls tab) from Android call_log."""
import sqlite3

from .ios_writer import apple_ts

# ZWACDCALLEVENT.ZOUTCOME as seen on iOS: 0 connected, 1 missed, 2 failed, 4 rejected
def outcome(result, duration):
    if result == 5 or (result == 7 and (duration or 0) > 0):
        return 0
    if result == 4:
        return 4
    if result == 3:
        return 2
    return 1


def fill(path: str, store, pref, own_lid: str, log=print):
    """store: AndroidStore with jids loaded; pref: jid -> preferred (lid) form."""
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=DELETE")
    ent = {r[1]: [r[0], r[2] or 0] for r in db.execute("SELECT Z_ENT, Z_NAME, Z_MAX FROM Z_PRIMARYKEY")}
    known = {r[0] for r in db.execute("SELECT ZCALLIDSTRING FROM ZWACDCALLEVENT WHERE ZCALLIDSTRING IS NOT NULL")}

    def nxt(name):
        ent[name][1] += 1
        return ent[name][0], ent[name][1]

    n = 0
    for r in store.db.execute("""select from_me, call_id, timestamp, video_call, duration, call_result,
                                        bytes_transferred, jid_row_id, group_jid_row_id
                                 from call_log where timestamp > 0 order by timestamp"""):
        cid = (r["call_id"] or "").replace("call:", "")
        if not cid or cid in known:
            continue
        known.add(cid)
        peer = pref(store.jid(r["jid_row_id"])) if r["jid_row_id"] else None
        if not peer:
            continue
        out = outcome(r["call_result"], r["duration"])
        date = apple_ts(r["timestamp"])
        incoming = 0 if r["from_me"] else 1
        missed = 1 if (incoming and out != 0) else None
        e, apk = nxt("WAAggregateCallEvent")
        db.execute("INSERT INTO ZWAAGGREGATECALLEVENT (Z_PK, Z_ENT, Z_OPT, ZINCOMING, ZMISSED, ZMISSEDREASON, ZVIDEO,"
                   " ZFIRSTDATE) VALUES (?,?,1,?,?,1,?,?)", (apk, e, incoming, missed, r["video_call"] or None, date))
        e, cpk = nxt("WACDCallEvent")
        bytes_ = r["bytes_transferred"] or 0
        db.execute("INSERT INTO ZWACDCALLEVENT (Z_PK, Z_ENT, Z_OPT, ZOUTCOME, Z1CALLEVENTS, Z_FOK_1CALLEVENTS, ZDATE,"
                   " ZDURATION, ZBYTESRECEIVED, ZBYTESSENT, ZCALLIDSTRING, ZGROUPCALLCREATORUSERJIDSTRING,"
                   " ZGROUPJIDSTRING) VALUES (?,?,1,?,?,2048,?,?,?,?,?,?,?)",
                   (cpk, e, out or None, apk, date, float(r["duration"] or 0) if out == 0 else None,
                    bytes_ // 2 or None, bytes_ - bytes_ // 2 or None, cid, own_lid if r["from_me"] else peer,
                    store.jid(r["group_jid_row_id"]) if r["group_jid_row_id"] else None))
        e, ppk = nxt("WACDCallEventParticipant")
        db.execute("INSERT INTO ZWACDCALLEVENTPARTICIPANT (Z_PK, Z_ENT, Z_OPT, ZOUTCOME, Z1PARTICIPANTS,"
                   " Z_FOK_1PARTICIPANTS, ZJIDSTRING) VALUES (?,?,1,?,?,2048,?)", (ppk, e, out or None, cpk, peer))
        n += 1
    for name, (_, mx) in ent.items():
        db.execute("UPDATE Z_PRIMARYKEY SET Z_MAX=? WHERE Z_NAME=?", (mx, name))
    db.commit()
    ok = db.execute("PRAGMA integrity_check").fetchone()[0]
    db.close()
    log(f"CallHistory.sqlite: +{n} calls (integrity {ok})")
    return n
