"""Unit tests that need no phones and no real WhatsApp data."""
import hashlib
import os
import plistlib
import shutil
import sqlite3
import struct
import subprocess

import pytest

from wamigrate import android as A
from wamigrate import cli, osutil, thumbs
from wamigrate.convert import I_E2E_NOTICE, I_TEXT, Converter
from wamigrate.decrypt import clean_key
from wamigrate.ios_writer import apple_ts, pb
from wamigrate.iosbackup import FLAG_DIR, FLAG_FILE, Backup, file_id
from wamigrate.pbdump import pbdump
from wamigrate.wizard import STEP_IDS, Wizard


# ---------- encoding helpers ----------
def test_protobuf_roundtrip():
    data = pb((1, 5), (2, "hi"), (3, None), (4, b"\x01\x02"))
    fields = [(f[0], f[-1]) for f in pbdump(data)]
    assert fields[0] == (1, 5)
    assert fields[1][0] == 2 and fields[2][0] == 4      # None is skipped


def test_apple_epoch():
    assert apple_ts(978307200 * 1000) == 0
    assert apple_ts(None) is None


def test_clean_key():
    k = "0123 4567 89ab cdef " * 4
    assert clean_key(k) == ("0123456789abcdef" * 4)
    assert clean_key("ABCDEF" + "0" * 58) == "abcdef" + "0" * 58
    assert clean_key("123") is None
    assert clean_key("g" * 64) is None


def test_backup_file_id():
    assert file_id("HomeDomain", "Library/x") == hashlib.sha1(b"HomeDomain-Library/x").hexdigest()


# ---------- iOS backup editing ----------
def _template(rel="Documents/a", flags_dir=False):
    return plistlib.dumps({
        "$version": 100000, "$archiver": "NSKeyedArchiver", "$top": {"root": plistlib.UID(1)},
        "$objects": ["$null",
                     {"$class": plistlib.UID(3), "RelativePath": plistlib.UID(2), "Size": 0,
                      "LastModified": 0, "Birth": 0, "InodeNumber": 7, "Mode": 0o40755 if flags_dir else 0o100644},
                     rel, {"$classname": "MBFile", "$classes": ["MBFile", "NSObject"]}]},
        fmt=plistlib.FMT_BINARY)


def test_backup_put_and_extract(tmp_path):
    bdir = tmp_path / "bk"
    bdir.mkdir()
    db = sqlite3.connect(bdir / "Manifest.db")
    db.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    db.commit()
    db.close()
    src = tmp_path / "hello.txt"
    src.write_text("hello")
    bk = Backup(str(bdir))
    bk.ensure_dir("AppDomain-x", "Message/Media/chat", _template(flags_dir=True))
    bk.put_file("AppDomain-x", "Message/Media/chat/hello.txt", str(src), _template(), hardlink=True)
    bk.commit()
    assert bk.row("AppDomain-x", "Message")["flags"] == FLAG_DIR
    r = bk.row("AppDomain-x", "Message/Media/chat/hello.txt")
    assert r["flags"] == FLAG_FILE
    mb = Backup.mbfile(Backup.load_meta(r["file"]))
    assert mb["Size"] == 5
    out = tmp_path / "out.txt"
    assert bk.extract("AppDomain-x", "Message/Media/chat/hello.txt", str(out))
    assert out.read_text() == "hello"


def test_snapshot_portable_copy(tmp_path, monkeypatch):
    src = tmp_path / "src"
    (src / "ab").mkdir(parents=True)
    (src / "Manifest.db").write_bytes(b"x" * 10)
    (src / "ab" / "abcd").write_bytes(b"y" * 10)
    monkeypatch.setattr(osutil, "PORTABLE", True)
    assert osutil.snapshot(str(src), str(tmp_path / "snap")) == "copy"
    assert (tmp_path / "snap" / "ab" / "abcd").read_bytes() == b"y" * 10


def test_snapshot_default(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "f").write_text("z")
    assert osutil.snapshot(str(src), str(tmp_path / "snap")) in ("clone", "copy")
    assert (tmp_path / "snap" / "f").read_text() == "z"


# ---------- converter rules ----------
def _msg(type_, text=None, system_action=None):
    return A.Message(id=1, chat_id=1, from_me=False, key_id="K", sender=None, ts_ms=1_700_000_000_000,
                     recv_ms=None, type=type_, text=text, status=0, starred=False, system_action=system_action)


def _converter():
    c = object.__new__(Converter)
    c.cur_is_group, c.media_root = False, "/nonexistent"
    return c


def test_notice_only_chats_are_not_real():
    c = _converter()
    e2e = _msg(A.A_SYSTEM, system_action=67)
    assert c.classify(e2e)[0] == I_E2E_NOTICE
    assert not c.has_real_messages([e2e])
    hello = _msg(A.A_TEXT, text="hello")
    assert c.classify(hello)[0] == I_TEXT
    assert c.has_real_messages([e2e, hello])


# ---------- thumbnails ----------
def _jpeg_size(path):
    data = open(path, "rb").read()
    i = 2
    while i < len(data):
        marker, length = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + length
    return None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_image_thumbnail_with_ffmpeg(tmp_path, monkeypatch):
    src = tmp_path / "in.jpg"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=800x600",
                    "-frames:v", "1", str(src)], check=True)
    monkeypatch.setattr(thumbs, "USE_SIPS", False)
    dst = tmp_path / "t" / "out.thumb"
    assert thumbs.make_thumb(str(src), str(dst), "image")
    assert open(dst, "rb").read(3) == b"\xff\xd8\xff"
    assert _jpeg_size(dst) == (240, 180)


# ---------- CLI / wizard wiring ----------
def test_cli_help(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    assert cli.main([]) == 0
    assert "start" in capsys.readouterr().out


def test_every_wizard_step_has_a_handler(tmp_path):
    w = Wizard(str(tmp_path / "work"), "smb")
    assert len(set(STEP_IDS)) == len(STEP_IDS)
    for sid in STEP_IDS:
        assert callable(getattr(w, f"step_{sid}"))
    w.done("tools")
    w.done("android")
    w.redo_from("android")
    assert Wizard(str(tmp_path / "work"), "smb").st["done"] == ["tools"]


# ---------- app (web UI) ----------
def _wait_pending(ui):
    import time
    for _ in range(300):
        if ui.pending:
            return ui.pending
        time.sleep(0.01)
    raise AssertionError("no prompt appeared")


def test_webui_question_and_answer():
    import threading
    from wamigrate.webui import WebUI
    ui = WebUI()
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("v", ui.confirm("Go?", yes="Go", no="No")))
    t.start()
    pid = _wait_pending(ui)
    assert ui.events[-1]["type"] == "prompt" and ui.events[-1]["question"] == "Go?"
    assert not ui.answer({"id": "wrong-id", "value": False})
    assert ui.answer({"id": pid, "value": True})
    t.join(2)
    assert out["v"] is True
    assert ui.events[-1] == {"type": "answered", "id": pid, "label": "Go", "i": len(ui.events) - 1}


def test_webui_stop_raises_quit():
    import threading
    from wamigrate.ui import Quit
    from wamigrate.webui import WebUI
    ui = WebUI()
    out = {}

    def ask():
        try:
            ui.secret("key")
        except Quit:
            out["quit"] = True
    t = threading.Thread(target=ask)
    t.start()
    _wait_pending(ui)
    ui.answer({"stop": True})
    t.join(2)
    assert out.get("quit")


def test_webui_server_requires_token(tmp_path):
    import json
    import threading
    import urllib.error
    import urllib.request
    from wamigrate.webui import Session, make_server
    server, token = make_server(Session(str(tmp_path / "work")), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/api/poll?since=0&pver=-1", timeout=5)
        req = urllib.request.Request(base + "/api/poll?since=0&pver=-1", headers={"X-Token": token})
        data = json.load(urllib.request.urlopen(req, timeout=20))
        assert data["status"] == "idle" and len(data["steps"]) == len(STEP_IDS)
        assert b"app.js" in urllib.request.urlopen(base + "/", timeout=5).read()
    finally:
        server.shutdown()
