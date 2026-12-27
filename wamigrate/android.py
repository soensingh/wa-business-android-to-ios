"""Load a decrypted Android WhatsApp / WhatsApp Business msgstore.db into plain records."""
import base64
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from .osutil import sqlite_ro_uri

# Android message_type values (modern schema)
A_TEXT, A_IMAGE, A_AUDIO, A_VIDEO, A_VCARD, A_LOCATION = 0, 1, 2, 3, 4, 5
A_SYSTEM, A_DOCUMENT, A_GIF, A_VCARD_MULTI, A_REVOKED = 7, 9, 13, 14, 15
A_LIVE_LOCATION, A_STICKER = 16, 20
A_VIEW_ONCE_IMAGE, A_VIEW_ONCE_VIDEO, A_VIEW_ONCE_AUDIO = 42, 43, 82
A_POLL, A_POLL_VOTE, A_VIDEO_NOTE = 66, 67, 81
A_CALL, A_GROUP_CALL = 90, 92


@dataclass
class Chat:
    id: int
    jid: str                 # raw jid string as on Android (pn, lid, g.us, ...)
    server: str
    subject: str | None
    created_ms: int | None
    archived: bool
    hidden: bool
    unread: int
    ephemeral: int | None
    lid: str | None = None   # resolved @lid jid (if known)
    pn: str | None = None    # resolved @s.whatsapp.net jid (if known)

    @property
    def is_group(self):
        return self.server == "g.us"


@dataclass
class Media:
    path: str | None
    mime: str | None
    size: int | None
    width: int | None
    height: int | None
    duration: int | None
    name: str | None
    caption: str | None
    file_hash: str | None     # base64 sha256 of plaintext
    enc_hash: str | None
    media_key: bytes | None
    direct_path: str | None
    url: str | None
    page_count: int | None
    thumbnail: bytes | None = None
    media_key_ts: int | None = None   # ms


@dataclass
class Quote:
    key_id: str
    from_me: bool
    sender: str | None
    text: str | None
    type: int


@dataclass
class Message:
    id: int
    chat_id: int
    from_me: bool
    key_id: str
    sender: str | None        # group sender raw jid
    ts_ms: int
    recv_ms: int | None
    type: int
    text: str | None
    status: int
    starred: bool
    media: Media | None = None
    quote: Quote | None = None
    location: dict | None = None
    vcards: list = field(default_factory=list)
    revoked: bool = False
    edited: bool = False
    view_once: bool = False
    call: dict | None = None
    poll: dict | None = None
    system_action: int | None = None
    link: dict | None = None
    reactions: list = field(default_factory=list)   # (sender_jid|None if me, emoji, ts_ms, reaction_key_id)
    original_key_id: str | None = None   # edited messages: stanza id the other side knows
    edit_key_id: str | None = None       # edited messages: stanza id of the edit
    edited_ms: int | None = None
    edit_display: int | None = None      # 1 = automatic (link preview attached), not a user edit
    revoked_key_id: str | None = None
    revoked_by: str | None = None
    template: dict | None = None         # {'body','footer','buttons':[...]}
    invite: dict | None = None           # {'group_name','code'}
    forwarded: bool = False
    broadcast: bool = False


def _b64(v):
    if v is None:
        return None
    if isinstance(v, (bytes, bytearray)):
        return base64.b64encode(v).decode()
    return v


class AndroidStore:
    def __init__(self, msgstore_path: str):
        self.db = sqlite3.connect(sqlite_ro_uri(msgstore_path), uri=True)
        self.db.row_factory = sqlite3.Row
        self.jids: dict[int, sqlite3.Row] = {}
        self.lid_to_pn: dict[str, str] = {}
        self.pn_to_lid: dict[str, str] = {}

    def tables(self):
        return {r[0] for r in self.db.execute("select name from sqlite_master where type='table'")}

    # ---------- jids ----------
    def load_jids(self):
        for r in self.db.execute("select _id, user, server, device, raw_string from jid"):
            self.jids[r["_id"]] = r
        for r in self.db.execute("select lid_row_id, jid_row_id from jid_map"):
            lid, pn = self.jids.get(r[0]), self.jids.get(r[1])
            if lid and pn:
                self.lid_to_pn[lid["raw_string"]] = pn["raw_string"]
                self.pn_to_lid[pn["raw_string"]] = lid["raw_string"]

    def jid(self, row_id):
        r = self.jids.get(row_id)
        return r["raw_string"] if r else None

    # ---------- chats ----------
    def load_chats(self) -> dict[int, Chat]:
        chats = {}
        for r in self.db.execute("""select c._id, c.jid_row_id, c.subject, c.created_timestamp, c.archived,
                                           c.hidden, c.unseen_message_count, c.ephemeral_expiration
                                    from chat c"""):
            j = self.jids.get(r["jid_row_id"])
            if j is None:
                continue
            raw = j["raw_string"]
            ch = Chat(id=r["_id"], jid=raw, server=j["server"], subject=r["subject"],
                      created_ms=r["created_timestamp"], archived=bool(r["archived"]),
                      hidden=bool(r["hidden"]), unread=r["unseen_message_count"] or 0,
                      ephemeral=r["ephemeral_expiration"])
            if j["server"] == "lid":
                ch.lid, ch.pn = raw, self.lid_to_pn.get(raw)
            elif j["server"] == "s.whatsapp.net":
                ch.pn, ch.lid = raw, self.pn_to_lid.get(raw)
            chats[ch.id] = ch
        return chats

    def group_participants(self):
        """{group_jid: [(member_jid, rank)]} — rank 0 member, 1 admin, 2 superadmin."""
        out = defaultdict(list)
        if "group_participant_user" not in self.tables():
            return out
        for r in self.db.execute("select group_jid_row_id, user_jid_row_id, rank from group_participant_user"):
            g, u = self.jid(r[0]), self.jid(r[1])
            if g and u:
                out[g].append((u, r[2] or 0))
        return out

    # ---------- messages ----------
    def load_messages(self, chat_ids=None):
        t = self.tables()
        side = {}

        def load(name, sql):
            d = {}
            if name.split()[0] in t:
                for r in self.db.execute(sql):
                    d[r[0]] = r
            side[name] = d

        load("message_media", """select message_row_id, file_path, mime_type, file_size, width, height,
                 media_duration, media_name, media_caption, file_hash, enc_file_hash, media_key,
                 direct_path, message_url, page_count, media_key_timestamp from message_media""")
        load("message_quoted", """select message_row_id, key_id, from_me, sender_jid_row_id, text_data,
                 message_type from message_quoted""")
        load("message_location", """select message_row_id, latitude, longitude, place_name,
                 place_address, url from message_location""")
        load("message_revoked", "select message_row_id, revoked_key_id, admin_jid_row_id from message_revoked")
        load("message_edit_info", "select message_row_id, original_key_id, edited_timestamp, display_type from message_edit_info")
        load("message_template", "select message_row_id, content_text_data, footer_text_data from message_template")
        load("message_group_invite", "select message_row_id, group_name, invite_code from message_group_invite")
        load("message_forwarded", "select message_row_id from message_forwarded")
        load("message_system", "select message_row_id, action_type from message_system")
        load("message_thumbnail", "select message_row_id, thumbnail from message_thumbnail")
        load("message_text", "select message_row_id, description, page_title, url from message_text")
        load("message_view_once_media", "select message_row_id, state from message_view_once_media")
        load("message_call_log", """select mcl.message_row_id, cl.video_call, cl.duration, cl.call_result,
                 cl.from_me, cl.call_id, cl.timestamp, cl.bytes_transferred, cl.group_jid_row_id, cl.jid_row_id
                 from message_call_log mcl join call_log cl on cl._id = mcl.call_log_row_id""")
        vcards = defaultdict(list)
        if "message_vcard" in t:
            for r in self.db.execute("select message_row_id, vcard from message_vcard order by _id"):
                vcards[r[0]].append(r[1])
        buttons = defaultdict(list)
        if "message_template_button" in t:
            for r in self.db.execute("select message_row_id, text_data from message_template_button order by _id"):
                if r[1]:
                    buttons[r[0]].append(r[1])
        ui = {}
        if "message_ui_elements" in t:
            for r in self.db.execute("""select message_row_id, element_content, footer_text, button_text
                                        from message_ui_elements order by _id"""):
                ui.setdefault(r[0], r)
        polls = {}
        if "message_poll_option" in t:
            for r in self.db.execute("select message_row_id, option_name, vote_total from message_poll_option order by _id"):
                polls.setdefault(r[0], []).append((r[1], r[2]))
        reactions = defaultdict(list)
        if "message_add_on_reaction" in t:
            for r in self.db.execute("""select a.parent_message_row_id, a.from_me, a.sender_jid_row_id,
                         r.reaction, a.timestamp, a.key_id from message_add_on a
                         join message_add_on_reaction r on r.message_add_on_row_id = a._id
                         where r.reaction is not null and r.reaction <> ''"""):
                reactions[r[0]].append((None if r[1] else self.jid(r[2]), r[3], r[4], r[5]))

        q = """select _id, chat_row_id, from_me, key_id, sender_jid_row_id, timestamp, received_timestamp,
                      message_type, text_data, status, starred, broadcast
               from message where timestamp > 0"""
        if chat_ids is not None:
            q += f" and chat_row_id in ({','.join(str(int(c)) for c in chat_ids)})"
        q += " order by chat_row_id, sort_id, _id"
        for r in self.db.execute(q):
            mid = r["_id"]
            m = Message(id=mid, chat_id=r["chat_row_id"], from_me=bool(r["from_me"]), key_id=r["key_id"],
                        sender=self.jid(r["sender_jid_row_id"]) if r["sender_jid_row_id"] else None,
                        ts_ms=r["timestamp"], recv_ms=r["received_timestamp"], type=r["message_type"],
                        text=r["text_data"], status=r["status"] or 0, starred=bool(r["starred"]))
            mm = side["message_media"].get(mid)
            if mm is not None:
                m.media = Media(path=mm["file_path"], mime=mm["mime_type"], size=mm["file_size"],
                                width=mm["width"], height=mm["height"], duration=mm["media_duration"],
                                name=mm["media_name"], caption=mm["media_caption"],
                                file_hash=_b64(mm["file_hash"]), enc_hash=_b64(mm["enc_file_hash"]),
                                media_key=mm["media_key"], direct_path=mm["direct_path"],
                                url=mm["message_url"], page_count=mm["page_count"],
                                media_key_ts=mm["media_key_timestamp"])
                th = side["message_thumbnail"].get(mid)
                if th is not None:
                    m.media.thumbnail = th["thumbnail"]
            qq = side["message_quoted"].get(mid)
            if qq is not None:
                m.quote = Quote(key_id=qq["key_id"], from_me=bool(qq["from_me"]),
                                sender=self.jid(qq["sender_jid_row_id"]) if qq["sender_jid_row_id"] else None,
                                text=qq["text_data"], type=qq["message_type"])
            loc = side["message_location"].get(mid)
            if loc is not None:
                m.location = dict(lat=loc["latitude"], lon=loc["longitude"], name=loc["place_name"],
                                  address=loc["place_address"], url=loc["url"])
            m.vcards = vcards.get(mid, [])
            rv = side["message_revoked"].get(mid)
            m.revoked = rv is not None or r["message_type"] in (A_REVOKED, 64)
            if rv is not None:
                m.revoked_key_id = rv["revoked_key_id"]
                m.revoked_by = self.jid(rv["admin_jid_row_id"]) if rv["admin_jid_row_id"] else None
            ed = side["message_edit_info"].get(mid)
            if ed is not None:
                m.edited = True
                m.original_key_id = ed["original_key_id"]
                m.edit_key_id = r["key_id"]
                m.edited_ms = ed["edited_timestamp"]
                m.edit_display = ed["display_type"]
            m.forwarded = mid in side["message_forwarded"]
            m.broadcast = bool(r["broadcast"])
            tp = side["message_template"].get(mid)
            u = ui.get(mid)
            if tp is not None or u is not None or mid in buttons:
                body, footer = None, None
                if tp is not None:
                    body, footer = tp["content_text_data"], tp["footer_text_data"]
                if u is not None:
                    try:
                        j = json.loads(u["element_content"] or "{}")
                        parts = [j.get(k) for k in ("title", "sub_title", "description") if j.get(k)]
                        body = body or "\n".join(parts) or None
                    except ValueError:
                        body = body or u["element_content"]
                    footer = footer or u["footer_text"]
                btns = list(buttons.get(mid, []))
                if u is not None and u["button_text"]:
                    btns.append(u["button_text"])
                m.template = dict(body=body, footer=footer, buttons=btns)
            gi = side["message_group_invite"].get(mid)
            if gi is not None:
                m.invite = dict(group_name=gi["group_name"], code=gi["invite_code"])
            m.view_once = mid in side["message_view_once_media"]
            sysrow = side["message_system"].get(mid)
            if sysrow is not None:
                m.system_action = sysrow["action_type"]
            cl = side["message_call_log"].get(mid)
            if cl is not None:
                m.call = dict(video=bool(cl["video_call"]), duration=cl["duration"],
                              result=cl["call_result"], from_me=bool(cl["from_me"]), call_id=cl["call_id"],
                              ts_ms=cl["timestamp"], bytes=cl["bytes_transferred"],
                              group=self.jid(cl["group_jid_row_id"]) if cl["group_jid_row_id"] else None,
                              peer=self.jid(cl["jid_row_id"]) if cl["jid_row_id"] else None)
            if mid in polls:
                m.poll = dict(options=polls[mid])
            lt = side["message_text"].get(mid)
            if lt is not None and (lt["url"] or lt["page_title"]):
                m.link = dict(url=lt["url"], title=lt["page_title"], description=lt["description"])
            m.reactions = reactions.get(mid, [])
            yield m
