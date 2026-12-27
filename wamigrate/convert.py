"""Convert a decrypted Android WhatsApp (Business) msgstore into rows of an iOS ChatStorage.sqlite.

Everything here was derived by pairing identical test messages on both platforms
(Android key_id == iOS ZSTANZAID) on WhatsApp Business 2.26.49 (Android) / 26.49.75 (iOS).
"""
import base64
import datetime as dt
import heapq
import json
import os
import re
from collections import Counter, defaultdict

from . import android as A
from .ios_writer import APPLE_EPOCH, ChatStorage, MediaPlacer, apple_ts, ext_for, pb

# ---------- iOS constants ----------
I_TEXT, I_IMAGE, I_VIDEO, I_AUDIO, I_VCARD, I_LOCATION = 0, 1, 2, 3, 4, 5
I_GROUP_EVENT, I_LINK, I_DOCUMENT, I_E2E_NOTICE, I_GIF, I_REVOKED, I_STICKER = 6, 7, 8, 10, 11, 14, 15
I_CALL = 59
EV_SUBJECT, EV_CALL, EV_CREATED = 1, 5, 12            # ZGROUPEVENTTYPE values
A_SYS_CREATED, A_SYS_SUBJECT = 11, 1                  # Android message_system.action_type
# CallLogMessage.CallOutcome (WhatsApp proto) - verified with a declined + answered test call
OUT_CONNECTED, OUT_MISSED, OUT_FAILED, OUT_REJECTED = 0, 1, 2, 3
CREATED_JSON = ('{{"parent_group_name":null,"subject":{subject},"is_parent_group_general_chat":false,'
                '"is_hidden_sub_group":false,"author":{author},"should_use_identity_header":true,'
                '"is_open_group":true,"show_membership_string":true,"auto_add_disabled":true,'
                '"parent_group_jid":null,"context_group":null,"reason":0,"is_initially_empty":false}}')

F_BASE, F_FROM_ME, F_HAS_LINK, F_MEDIA_IN = 0x1000000, 0x40, 0x8000, 0x4000000
DOWNLOADABLE = {I_IMAGE, I_VIDEO, I_AUDIO, I_DOCUMENT, I_GIF, I_STICKER}
SECTION = {I_IMAGE: "", I_VIDEO: "", I_GIF: "", I_DOCUMENT: "doc-"}
THUMB_KIND = {I_IMAGE: "image", I_VIDEO: "video", I_GIF: "video"}
URL_RE = re.compile(r"(https?://|www\.)\S+", re.I)

SKIP_SERVERS = {"newsletter", "broadcast", "bot", "call", "temp", "status"}
SKIP_TYPES = {99, 87, 118, 112, 36, 10, 31, 116, 11, 103, 117}  # album containers & silent protocol rows
SYSTEM_E2E_ACTION = 67   # "Messages and calls are end-to-end encrypted"


def local_month(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m")


def media_mime(m: A.Media) -> str | None:
    mime = (m.mime or "").strip()
    if mime:
        return mime
    ext = (m.path or "").rsplit(".", 1)[-1].lower()
    return {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp",
            "mp4": "video/mp4", "opus": "audio/ogg; codecs=opus", "pdf": "application/pdf"}.get(ext)


def b64dec(v):
    if v is None:
        return None
    if isinstance(v, (bytes, bytearray)):
        return bytes(v)
    try:
        return base64.b64decode(v)
    except Exception:
        return None


class Converter:
    def __init__(self, store: A.AndroidStore, cs: ChatStorage, media_root: str, own_pn: str, own_lid: str,
                 staging: str, log=print, only_keys=None):
        self.st, self.cs, self.media_root = store, cs, media_root
        self.own_pn, self.own_lid = own_pn, own_lid
        self.log = log
        self.placer = MediaPlacer(staging)
        self.stats = Counter()
        self.skipped = Counter()
        self.lid_pairs = {}            # lid -> pn learned from Android
        self.thumb_blobs = []          # (rel_thumb, jpeg bytes) for thumbnails we already have
        self.chat_pk = {}              # ios jid -> Z_PK
        self.cur_is_group = False
        self.only_keys = set(only_keys) if only_keys else None   # trial: convert just these iOS chat jids
        self.member_pk = {}            # (chat_pk, member jid) -> Z_PK

    # ---------- jid helpers ----------
    def pref(self, jid: str | None) -> str | None:
        """Prefer the @lid form of a user jid (that is what iOS 26.49 stores)."""
        if not jid:
            return jid
        if jid == "lid_me":                       # Android placeholder for "me" in LID groups
            return self.own_lid
        if jid == "status_me":
            return self.own_pn
        if jid.endswith("@s.whatsapp.net"):
            return self.st.pn_to_lid.get(jid, jid)
        return jid

    def pn_of(self, jid: str | None) -> str | None:
        if not jid:
            return None
        if jid.endswith("@lid"):
            return self.st.lid_to_pn.get(jid)
        return jid if jid.endswith("@s.whatsapp.net") else None

    def chat_key(self, ch: A.Chat) -> str | None:
        if ch.server in SKIP_SERVERS or ch.jid.startswith("status@") or ch.jid.endswith("@broadcast"):
            return None
        if ch.is_group:
            return ch.jid
        if ch.server in ("lid", "s.whatsapp.net"):
            return ch.lid or ch.pn
        return None

    # ---------- chats ----------
    def plan_chats(self):
        chats = self.st.load_chats()
        targets = defaultdict(list)
        for ch in chats.values():
            key = self.chat_key(ch)
            if key is None:
                self.skipped[f"chat:{ch.server}"] += 1
                continue
            if self.only_keys is not None and key not in self.only_keys and ch.jid not in self.only_keys:
                continue
            targets[key].append(ch)
        self.chats, self.targets = chats, targets
        self.log(f"chats: {len(chats)} android -> {len(targets)} iOS "
                 f"({sum(len(v) > 1 for v in targets.values())} merged), skipped {dict(self.skipped)}")

    def existing(self):
        self.ex_chat = {r["ZCONTACTJID"]: r for r in self.cs.db.execute("SELECT * FROM ZWACHATSESSION")}
        self.ex_stanza = defaultdict(set)
        for r in self.cs.db.execute("SELECT ZCHATSESSION, ZSTANZAID FROM ZWAMESSAGE WHERE ZSTANZAID IS NOT NULL"):
            self.ex_stanza[r[0]].add(r[1])
        for r in self.cs.db.execute("SELECT Z_PK, ZCHATSESSION, ZMEMBERJID FROM ZWAGROUPMEMBER"):
            self.member_pk[(r[1], r[2])] = r[0]
        # iOS writes its own "group created" + encryption notices at registration; don't duplicate them
        self.ex_created = {r[0] for r in self.cs.db.execute(
            "SELECT DISTINCT ZCHATSESSION FROM ZWAMESSAGE WHERE ZMESSAGETYPE=6 AND ZGROUPEVENTTYPE=12")}
        self.ex_e2e = {r[0] for r in self.cs.db.execute(
            "SELECT DISTINCT ZCHATSESSION FROM ZWAMESSAGE WHERE ZMESSAGETYPE=10")}

    def existing_chat(self, key: str):
        """The chat row WhatsApp on the iPhone already has for this jid (either jid form), or None."""
        ex = self.ex_chat.get(key)
        if ex is None and not key.endswith("@g.us"):
            # iOS may know this person under the other jid form
            alt = self.pn_of(key) if key.endswith("@lid") else self.st.pn_to_lid.get(key)
            ex = self.ex_chat.get(alt) if alt else None
        return ex

    def has_real_messages(self, msgs) -> bool:
        """True if the chat holds anything besides encryption notices / group system events.

        Chats that hold only those are never created on the iPhone: after the first launch WhatsApp
        contacts every such "new" chat in the background, which looks like bulk messaging from a
        freshly registered phone and can get the account restricted."""
        for m in msgs:
            c = self.classify(m)
            if c is not None and c[0] not in (I_E2E_NOTICE, I_GROUP_EVENT):
                return True
        return False

    def ensure_chat(self, key: str, srcs: list) -> int:
        if key in self.chat_pk:
            return self.chat_pk[key]
        ex = self.existing_chat(key)
        if ex is not None:
            pk = ex["Z_PK"]
            self.stats["chat_reused"] += 1
        else:
            main = max(srcs, key=lambda c: (not c.hidden, c.id))
            is_group = key.endswith("@g.us")
            pn = None if is_group else self.pn_of(key)
            name = main.subject if is_group else (self.display_name(key) or self.pretty(pn or key))
            vals = dict(ZCONTACTJID=key, ZCONTACTIDENTIFIER=pn, ZPARTNERNAME=name,
                        ZSESSIONTYPE=1 if is_group else 0, ZFLAGS=272, ZSPOTLIGHTSTATUS=-5,
                        # Android-hidden (broadcast-only) chats go to Archived, never invisible
                        ZARCHIVED=int(any(c.archived for c in srcs) or all(c.hidden for c in srcs)),
                        ZHIDDEN=0,
                        ZUNREADCOUNT=0, ZMESSAGECOUNTER=0, ZREMOVED=0)
            pk = self.cs.insert("ZWACHATSESSION", "WAChatSession", vals)
            self.stats["chat_new"] += 1
            if is_group:
                self.ensure_group(pk, key, main)
        self.chat_pk[key] = pk
        return pk

    def display_name(self, jid):
        return None

    @staticmethod
    def pretty(jid: str) -> str:
        user = jid.split("@")[0]
        return "+" + user if jid.endswith("@s.whatsapp.net") else user

    # ---------- groups ----------
    def ensure_group(self, chat_pk: int, gjid: str, ch: A.Chat):
        gi = self.cs.insert("ZWAGROUPINFO", "WAGroupInfo", dict(
            ZCHATSESSION=chat_pk, ZCREATIONDATE=apple_ts(ch.created_ms) if ch.created_ms else None,
            ZSTATE=0))
        self.cs.update("ZWACHATSESSION", chat_pk, {"ZGROUPINFO": gi})
        for member, rank in self.participants.get(gjid, []):
            if self.pref(member) in (self.own_lid, self.own_pn) or not member:
                continue
            self.ensure_member(chat_pk, member, active=True, admin=rank > 0)

    def ensure_member(self, chat_pk: int, jid: str, active=False, admin=False) -> int:
        mj = self.pref(jid)
        key = (chat_pk, mj)
        if key in self.member_pk:
            return self.member_pk[key]
        pk = self.cs.insert("ZWAGROUPMEMBER", "WAGroupMember", dict(
            ZCHATSESSION=chat_pk, ZMEMBERJID=mj, ZISACTIVE=int(active), ZISADMIN=int(admin)))
        self.member_pk[key] = pk
        return pk

    # ---------- message classification ----------
    def classify(self, m: A.Message):
        """-> (ios_type, text, media_kind) or None to skip."""
        t = m.type
        txt = m.text
        if m.revoked:
            return I_REVOKED, None, None
        if t in SKIP_TYPES:
            return None
        if t == A.A_SYSTEM:
            if m.system_action == SYSTEM_E2E_ACTION:
                return I_E2E_NOTICE, None, None
            if self.cur_is_group and m.system_action == A_SYS_CREATED:
                return I_GROUP_EVENT, txt, EV_CREATED
            if self.cur_is_group and m.system_action == A_SYS_SUBJECT and txt:
                return I_GROUP_EVENT, txt, EV_SUBJECT
            return None
        if t == A.A_CALL and m.call:
            return I_CALL, None, None
        if t in (A.A_CALL, A.A_GROUP_CALL):
            return I_TEXT, self.call_text(m), None
        if m.template is not None:
            body = self.template_text(m)
            if m.media is not None and m.media.path and t in (25, 26, 57, 62, 63):
                kind = I_VIDEO if (media_mime(m.media) or "").startswith("video") else \
                    I_DOCUMENT if (media_mime(m.media) or "").startswith("application") else I_IMAGE
                return kind, body, kind
            return I_TEXT, body, None
        if t == A.A_TEXT:
            if m.link and m.link.get("url") and (m.link.get("title") or m.link.get("description")):
                return I_LINK, txt, None
            return I_TEXT, txt, None
        if t in (A.A_IMAGE, A.A_VIEW_ONCE_IMAGE):
            return self.media_or_placeholder(m, I_IMAGE, "📷 View once photo" if m.view_once else "📷 Photo")
        if t in (A.A_VIDEO, A.A_VIDEO_NOTE, A.A_VIEW_ONCE_VIDEO):
            return self.media_or_placeholder(m, I_VIDEO, "🎥 View once video" if m.view_once else "🎥 Video")
        if t in (A.A_AUDIO, A.A_VIEW_ONCE_AUDIO):
            return self.media_or_placeholder(m, I_AUDIO, "🎤 Voice message")
        if t == A.A_DOCUMENT:
            return I_DOCUMENT, self.doc_caption(m), I_DOCUMENT
        if t == A.A_GIF:
            return I_GIF, txt, I_GIF
        if t == A.A_STICKER:
            return I_STICKER, None, I_STICKER
        if t in (A.A_VCARD, A.A_VCARD_MULTI):
            if len(m.vcards) == 1:
                return I_VCARD, txt, None
            if m.vcards:
                return I_DOCUMENT, None, "vcf"
            return I_TEXT, f"👤 {txt or 'Contact'}", None
        if t in (A.A_LOCATION, A.A_LIVE_LOCATION):
            if m.location and m.location.get("lat") is not None:
                return I_LOCATION, None, None
            return I_TEXT, "📍 Location", None
        if t == A.A_POLL:
            return I_TEXT, self.poll_text(m), None
        if t == A.A_POLL_VOTE:
            return None
        if m.invite is not None:
            inv = m.invite
            return I_TEXT, "\n".join(x for x in (txt, f"👥 {inv.get('group_name') or ''}".strip(),
                                                  f"https://chat.whatsapp.com/{inv['code']}" if inv.get("code") else None)
                                     if x), None
        if t == 105:
            return I_TEXT, "🗂 Sticker pack", None
        if txt:
            return I_TEXT, txt, None
        if m.media is not None and m.media.path:
            mime = media_mime(m.media) or ""
            kind = I_IMAGE if mime.startswith("image") else I_VIDEO if mime.startswith("video") else \
                I_AUDIO if mime.startswith("audio") else I_DOCUMENT
            return kind, None, kind
        return None

    @staticmethod
    def doc_caption(m):
        md = m.media
        name = (md.name if md else None) or ""
        stem = name.rsplit(".", 1)[0]
        for c in ((md.caption if md else None), m.text):
            if c and c.strip() not in (name, stem):
                return c
        return None

    def media_or_placeholder(self, m, kind, placeholder):
        if m.media is None:
            return I_TEXT, placeholder, None
        if m.view_once and not self.src_path(m.media):
            return I_TEXT, placeholder, None
        return kind, m.text, kind

    @staticmethod
    def template_text(m):
        tp = m.template
        parts = [tp.get("body") or m.text or ""]
        if tp.get("footer"):
            parts.append(f"_{tp['footer']}_")
        if tp.get("buttons"):
            parts.append("\n".join(f"▫️ {b}" for b in tp["buttons"]))
        return "\n\n".join(p for p in parts if p).strip() or "[Business message]"

    @staticmethod
    def poll_text(m):
        lines = [f"📊 POLL: {m.text or ''}".rstrip()]
        for name, votes in (m.poll or {}).get("options", []):
            v = votes or 0
            lines.append(f"• {name} — {v} vote{'s' if v != 1 else ''}")
        return "\n".join(lines)

    @staticmethod
    def call_outcome(c):
        r, dur = c.get("result"), c.get("duration") or 0
        if r == 5 or (r == 7 and dur > 0):
            return OUT_CONNECTED
        if r == 4:
            return OUT_REJECTED
        if r == 3:
            return OUT_FAILED
        return OUT_MISSED

    @staticmethod
    def call_text(m):
        c = m.call or {}
        kind = "video" if c.get("video") else "voice"
        if m.type == A.A_GROUP_CALL and not c:
            return f"📞 {m.text or 'Group call'}"
        dur = c.get("duration") or 0
        if dur > 0:
            mm, ss = divmod(int(dur), 60)
            hh, mm = divmod(mm, 60)
            d = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm}:{ss:02d}"
            return f"📞 {'Outgoing' if m.from_me else 'Incoming'} {kind} call ({d})"
        return f"📞 {'Unanswered' if m.from_me else 'Missed'} {kind} call"

    # ---------- media ----------
    def src_path(self, media: A.Media):
        if not media or not media.path:
            return None
        p = os.path.join(self.media_root, media.path)
        return p if os.path.isfile(p) else None

    def build_media_item(self, chat_jid, m: A.Message, itype, quote_meta: list, caption=None):
        """Return dict of ZWAMEDIAITEM values (without ZMESSAGE) or None."""
        v = {}
        meta = []
        md = m.media
        if itype in DOWNLOADABLE and md is not None:
            src = self.src_path(md)
            mime = media_mime(md)
            v.update(ZFILESIZE=md.size or None, ZVCARDNAME=md.file_hash, ZVCARDSTRING=mime,
                     ZMEDIAURL=md.url, ZMEDIAURLDATE=apple_ts(m.ts_ms))
            if itype in (I_IMAGE, I_VIDEO, I_GIF, I_STICKER) and md.width and md.height:
                v.update(ZLATITUDE=float(md.height), ZLONGITUDE=float(md.width))
            if itype in (I_VIDEO, I_GIF, I_AUDIO) and md.duration:
                v["ZMOVIEDURATION"] = int(md.duration)
            if itype == I_AUDIO and "Voice Notes" in (md.path or ""):
                v["ZMEDIAORIGIN"] = 1
            if itype == I_DOCUMENT:
                v["ZAUTHORNAME"] = md.name or (os.path.basename(md.path) if md.path else None)
                if md.page_count:
                    v["ZMOVIEDURATION"] = int(md.page_count)
            cap = caption or md.caption
            if cap and itype != I_STICKER:
                v["ZTITLE"] = cap
            key = md.media_key if isinstance(md.media_key, (bytes, bytearray)) else b64dec(md.media_key)
            if key:
                v["ZMEDIAKEY"] = pb((1, bytes(key)), (2, b64dec(md.enc_hash)),
                                    (3, int(md.media_key_ts / 1000) if md.media_key_ts else None),
                                    (4, int(m.from_me)), (5, 1), (6, bytes(key)))
            if md.direct_path:
                meta.append((4, md.direct_path))
            if src:
                ext = ext_for(mime, md.path)
                rel = self.placer.place(chat_jid, src, ext)
                v["ZMEDIALOCALPATH"] = rel
                if itype in THUMB_KIND:
                    v["ZXMPPTHUMBPATH"] = self.placer.thumb_for(rel, src, THUMB_KIND[itype])
                self.stats["media_file"] += 1
            else:
                self.stats["media_missing"] += 1
                if md.thumbnail and itype in THUMB_KIND:
                    rel = f"Media/{chat_jid}/thumbs/{m.key_id}.thumb"
                    self.thumb_blobs.append((rel, md.thumbnail))
                    v["ZXMPPTHUMBPATH"] = rel
        elif itype == I_DOCUMENT and m.vcards:          # several contacts -> one .vcf document
            data = "\n".join(x.strip() for x in m.vcards).encode("utf-8")
            rel = self.placer.place_bytes(chat_jid, data, "vcf")
            n = len(m.vcards)
            v.update(ZMEDIALOCALPATH=rel, ZFILESIZE=len(data), ZVCARDSTRING="text/vcard",
                     ZAUTHORNAME=f"{n} contacts.vcf", ZMOVIEDURATION=n, ZMEDIAURLDATE=apple_ts(m.ts_ms))
            self.stats["vcf_doc"] += 1
        elif itype == I_VCARD:
            card = m.vcards[0]
            fn = re.search(r"^FN:(.*)$", card, re.M)
            v.update(ZVCARDNAME=(fn.group(1).strip() if fn else m.text), ZVCARDSTRING=card, ZMOVIEDURATION=1)
        elif itype == I_LOCATION:
            loc = m.location
            v.update(ZLATITUDE=float(loc["lat"]), ZLONGITUDE=float(loc["lon"]))
            if loc.get("name"):
                v["ZTITLE"] = loc["name"]
            if loc.get("address"):
                v["ZAUTHORNAME"] = loc["address"]
            if m.media and m.media.thumbnail:
                rel = f"Media/{chat_jid}/thumbs/{m.key_id}.thumb"
                self.thumb_blobs.append((rel, m.media.thumbnail))
                v["ZXMPPTHUMBPATH"] = rel
        elif itype == I_LINK:
            lk = m.link
            v.update(ZMEDIAURL=lk["url"], ZTITLE=lk.get("title") or None)
            meta += [(1, lk["url"])] + ([(3, lk["description"])] if lk.get("description") else [])
            if m.media and m.media.thumbnail:
                rel = f"Media/{chat_jid}/thumbs/{m.key_id}.thumb"
                self.thumb_blobs.append((rel, m.media.thumbnail))
                v["ZXMPPTHUMBPATH"] = rel
            self.stats["link_preview"] += 1
        elif itype == I_CALL:
            c = m.call
            outcome = self.call_outcome(c)
            dur = int(c.get("duration") or 0) if outcome == OUT_CONNECTED else 0
            peer = self.own_lid if (c.get("group") and m.from_me) else \
                (self.pref(c.get("peer")) if c.get("group") else chat_jid)
            log = pb((1, int(bool(c.get("video")))), (2, outcome), (3, dur), (4, 0),
                     (5, pb((1, peer or chat_jid), (2, outcome))))
            meta.append((87, pb((1, log), (2, 0), (3, int(outcome == OUT_CONNECTED)), (4, 0), (6, 0), (7, 0),
                                (8, 0), (9, 0), (10, 0), (11, 0))))
        elif itype == I_REVOKED:
            v.update(ZTITLE=m.revoked_key_id, ZVCARDNAME=self.pref(m.revoked_by) if m.revoked_by else None)
        meta.extend(quote_meta)
        if meta:
            v["ZMETADATA"] = pb(*sorted(meta, key=lambda f: f[0]))
        return v or None

    # ---------- quotes / reactions ----------
    def quote_meta(self, m: A.Message, chat_jid: str, is_group: bool):
        q = m.quote
        if q is None or not q.key_id:
            return []
        if q.from_me:
            who = self.own_lid
        elif is_group:
            who = self.pref(q.sender)
        else:
            who = chat_jid
        qtext = q.text or {A.A_IMAGE: "📷 Photo", A.A_VIDEO: "🎥 Video", A.A_AUDIO: "🎤 Audio",
                           A.A_DOCUMENT: "📄 Document", A.A_STICKER: "Sticker", A.A_GIF: "GIF",
                           A.A_LOCATION: "📍 Location", A.A_VCARD: "👤 Contact"}.get(q.type, "")
        self.stats["quote"] += 1
        return [(5, q.key_id), (6, who), (19, pb((1, qtext)))]

    def reaction_info(self, m: A.Message):
        if not m.reactions:
            return None
        mine, others = None, []
        for sender, emoji, ts, rkey in m.reactions:
            if sender is None:
                mine = pb((1, rkey or ""), (2, emoji), (3, int(ts or 0)), (4, 1), (7, 0))
            else:
                others.append(pb((1, rkey or ""), (2, self.pref(sender)), (3, emoji), (4, int(ts or 0)),
                                 (5, 0), (7, 0)))
        body = b"".join(pb((1, o)) for o in others) + (pb((2, mine)) if mine else b"")
        self.stats["reacted"] += 1
        return pb((7, body))

    # ---------- message rows ----------
    def push_info(self, m: A.Message):
        ts_s = int(m.ts_ms / 1000)
        if m.from_me:
            f = [(1, ts_s), (3, self.own_lid), (4, 1), (24, 0), (37, ""), (47, 2), (64, pb((1, 0))),]
        else:
            f = [(1, ts_s), (4, 0), (9, 1), (18, 0), (30, 2), (43, m.ts_ms * 1000)]
        if m.edited and m.edit_key_id and m.edit_key_id != (m.original_key_id or m.key_id):
            f += [(7, m.edit_key_id), (8, int(m.edited_ms or m.ts_ms))]
            if m.edit_display == 1:
                f.append((83, 1))
        return base64.b64encode(pb(*sorted(f, key=lambda x: x[0]))).decode()

    def status(self, m):
        if not m.from_me:
            return 8
        return 8 if m.status in (13, 8) else 6

    def write_message(self, chat_pk, chat_jid, is_group, m: A.Message, sort: int):
        c = self.classify(m)
        if c is None:
            self.skipped[f"type:{m.type}" + (f"/{m.system_action}" if m.system_action is not None else "")] += 1
            return None
        itype, text, extra = c
        if (itype == I_GROUP_EVENT and extra == EV_CREATED and chat_pk in self.ex_created) or \
                (itype == I_E2E_NOTICE and chat_pk in self.ex_e2e):
            self.skipped["already_on_ios"] += 1
            return None
        if itype in (I_IMAGE, I_VIDEO, I_GIF, I_DOCUMENT, I_STICKER, I_AUDIO):
            caption = text
            text = None
        else:
            caption = None
        stanza = (m.original_key_id or m.key_id) if m.edited else m.key_id
        flags = F_BASE | (F_FROM_ME if m.from_me else 0)
        if itype in DOWNLOADABLE and not m.from_me and m.media is not None:
            flags |= F_MEDIA_IN
        if itype != I_LINK and URL_RE.search(text or caption or ""):
            flags |= F_HAS_LINK
        vals = dict(ZCHATSESSION=chat_pk, ZSORT=sort, ZMESSAGETYPE=itype, ZISFROMME=int(m.from_me),
                    ZMESSAGEDATE=apple_ts(m.ts_ms),
                    ZSENTDATE=apple_ts(m.ts_ms if m.from_me else (m.recv_ms or m.ts_ms)),
                    ZSTANZAID=stanza, ZTEXT=text, ZFLAGS=flags, ZMESSAGESTATUS=self.status(m),
                    ZGROUPEVENTTYPE=0 if m.from_me else 2, ZDATAITEMVERSION=3, ZSPOTLIGHTSTATUS=-32768,
                    ZSTARRED=int(m.starred) or None, ZPUSHNAME=self.push_info(m))
        ts_s = int(m.ts_ms / 1000)
        if itype in (I_E2E_NOTICE, I_GROUP_EVENT):
            vals.update(ZMESSAGESTATUS=0, ZGROUPEVENTTYPE=2, ZTEXT=None, ZISFROMME=0, ZFLAGS=F_BASE,
                        ZSENTDATE=None, ZFROMJID=chat_jid, ZTOJID=self.own_pn,
                        ZPUSHNAME=base64.b64encode(pb((1, ts_s), (4, 0))).decode())
            if itype == I_GROUP_EVENT:
                author = self.pref(m.sender) if m.sender else None
                if author and author not in (self.own_lid, self.own_pn):
                    vals["ZGROUPMEMBER"] = self.ensure_member(chat_pk, author)
                author = author or self.own_lid
                vals["ZGROUPEVENTTYPE"] = extra
                vals["ZTEXT"] = text if extra == EV_SUBJECT else \
                    CREATED_JSON.format(subject=json.dumps(text or ""), author=json.dumps(author))
                self.stats[f"group_event:{extra}"] += 1
        elif itype == I_CALL:
            vals.update(ZGROUPEVENTTYPE=EV_CALL, ZMESSAGESTATUS=8 if m.from_me else 0, ZTEXT=None,
                        ZFLAGS=F_BASE | (F_FROM_ME if m.from_me else 0),
                        ZPUSHNAME=base64.b64encode(pb((1, ts_s), (3, self.own_lid if m.from_me else None),
                                                      (4, int(m.from_me)), (30, 2), (31, 1))).decode())
            vals["ZSTANZAID"] = (m.call.get("call_id") or m.key_id).replace("call:", "")
        if itype in (I_E2E_NOTICE, I_GROUP_EVENT):
            pass
        elif is_group:
            vals["ZFROMJID" if not m.from_me else "ZTOJID"] = chat_jid
            if not m.from_me and m.sender and self.pref(m.sender) not in (self.own_lid, self.own_pn):
                vals["ZGROUPMEMBER"] = self.ensure_member(chat_pk, m.sender)
        else:
            vals["ZFROMJID" if not m.from_me else "ZTOJID"] = chat_jid
        pk = self.cs.alloc("WAMessage")
        mi_vals = self.build_media_item(chat_jid, m, itype, self.quote_meta(m, chat_jid, is_group), caption)
        if mi_vals is not None:
            if itype in SECTION and mi_vals.get("ZMEDIALOCALPATH"):
                vals["ZMEDIASECTIONID"] = SECTION[itype] + local_month(m.ts_ms)
            mi_vals["ZMESSAGE"] = pk
            vals["ZMEDIAITEM"] = self.cs.insert("ZWAMEDIAITEM", "WAMediaItem", mi_vals)
        ri = self.reaction_info(m)
        if ri is not None:
            vals["ZMESSAGEINFO"] = self.cs.insert("ZWAMESSAGEINFO", "WAMessageInfo",
                                                  dict(ZMESSAGE=pk, ZRECEIPTINFO=ri))
        vals = {k: v for k, v in vals.items() if v is not None}
        self.cs.insert_with_pk("ZWAMESSAGE", "WAMessage", pk, vals)
        self.stats[f"itype:{itype}"] += 1
        return pk

    # ---------- driver ----------
    def run(self):
        self.st.load_jids()
        self.participants = self.st.group_participants()
        self.plan_chats()
        self.existing()
        by_chat = defaultdict(list)
        n = 0
        for m in self.st.load_messages():
            by_chat[m.chat_id].append(m)
            n += 1
        self.log(f"loaded {n} messages")
        for key, srcs in sorted(self.targets.items(), key=lambda kv: min(c.id for c in kv[1])):
            streams = [by_chat.pop(c.id, []) for c in srcs]
            if not any(streams):
                continue
            is_group = key.endswith("@g.us")
            self.cur_is_group = is_group
            msgs = streams[0] if len(streams) == 1 else list(heapq.merge(*streams, key=lambda m: m.ts_ms))
            if self.existing_chat(key) is None and not self.has_real_messages(msgs):
                self.skipped["chat:no_real_messages"] += 1
                continue
            chat_pk = self.ensure_chat(key, srcs)
            seen = set(self.ex_stanza.get(chat_pk, ()))
            imported = []
            for m in msgs:
                sid = (m.original_key_id or m.key_id) if m.edited else m.key_id
                if sid in seen:
                    self.skipped["dup"] += 1
                    continue
                seen.add(sid)
                pk = self.write_message(chat_pk, key, is_group, m, len(imported) + 1)
                if pk is not None:
                    imported.append((pk, m.ts_ms))
            self.finish_chat(chat_pk, imported)
            for s in srcs:
                if s.lid and s.pn:
                    self.lid_pairs[s.lid] = s.pn
        for lid, pn in self.st.lid_to_pn.items():
            self.lid_pairs.setdefault(lid, pn)
        self.log(f"stats: {dict(self.stats)}")
        self.log(f"skipped: {dict(self.skipped.most_common())}")

    def finish_chat(self, chat_pk, imported):
        """Number messages 1..N. Messages already on the iPhone are slotted in by date."""
        ids = ",".join(str(p) for p, _ in imported) or "0"
        existing = self.cs.db.execute(
            f"SELECT Z_PK, ZMESSAGEDATE FROM ZWAMESSAGE WHERE ZCHATSESSION=? AND Z_PK NOT IN ({ids}) ORDER BY ZSORT",
            (chat_pk,)).fetchall()
        if not imported and not existing:
            return
        if existing:
            seq = list(heapq.merge(((d if d is not None else 0, 0, pk) for pk, d in existing),
                                   ((apple_ts(ts), 1, pk) for pk, ts in imported),
                                   key=lambda x: (x[0], x[1])))
            self.cs.db.executemany("UPDATE ZWAMESSAGE SET ZSORT=? WHERE Z_PK=?",
                                   [(i, pk) for i, (_, _, pk) in enumerate(seq, start=1)])
            last_date, _, last_pk = seq[-1]
            total = len(seq)
        else:
            last_pk, last_date, total = imported[-1][0], apple_ts(imported[-1][1]), len(imported)
        self.cs.db.execute("UPDATE ZWAMESSAGE SET ZLASTSESSION=NULL WHERE ZCHATSESSION=? AND ZLASTSESSION=?",
                           (chat_pk, chat_pk))
        self.cs.db.execute("UPDATE ZWAMESSAGE SET ZLASTSESSION=? WHERE Z_PK=?", (chat_pk, last_pk))
        self.cs.update("ZWACHATSESSION", chat_pk, {"ZMESSAGECOUNTER": total + 1, "ZLASTMESSAGE": last_pk,
                                                   "ZLASTMESSAGEDATE": last_date})
