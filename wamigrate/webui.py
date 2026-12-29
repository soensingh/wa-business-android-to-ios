"""The app: the same guided steps, shown as a web page in an app window.

A tiny HTTP server on 127.0.0.1 (random port, random token) serves the page and a small JSON API. The wizard runs
in a background thread; when it needs an answer it publishes a prompt and waits until the page posts the answer."""
import json
import os
import queue
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .osutil import resource
from .ui import UI, Quit
from .wizard import STEPS, STEP_IDS, Wizard, run_wizard

STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "application/javascript; charset=utf-8")}


class WebUI(UI):
    live_output = True

    def __init__(self):
        self.events = []
        self.cv = threading.Condition()
        self.answers = queue.Queue()
        self.pending = None
        self.progress_text, self.progress_ver = "", 0
        self._last_progress = 0.0

    # ---- plumbing ----
    def emit(self, type_, **kw):
        with self.cv:
            kw.update(type=type_, i=len(self.events))
            self.events.append(kw)
            if type_ not in ("log", "answered"):
                self.progress_text, self.progress_ver = "", self.progress_ver + 1
            self.cv.notify_all()

    def _ask(self, kind, **kw):
        pid = uuid.uuid4().hex[:10]
        self.pending = pid
        self.emit("prompt", id=pid, kind=kind, **kw)
        while True:
            ans = self.answers.get()
            if ans.get("id") == pid or ans.get("stop"):
                break
        self.pending = None
        if ans.get("stop"):
            self.emit("answered", id=pid, label="Stopped")
            raise Quit()
        return ans.get("value"), pid

    def answer(self, data: dict) -> bool:
        if data.get("stop") or (self.pending and data.get("id") == self.pending):
            self.answers.put(data)
            return True
        return False

    # ---- output ----
    def welcome(self, version, work):
        self.emit("welcome", version=version, work=work)

    def overview(self, steps, done):
        self.emit("overview", done=list(done))

    def step(self, index, total, sid, title):
        self.emit("step", index=index, total=total, sid=sid, title=title)

    def step_done(self, sid):
        self.emit("step_done", sid=sid)

    def text(self, msg):
        self.emit("text", msg=msg)

    def instructions(self, items, title=None):
        self.emit("instructions", items=list(items), title=title)

    def ok(self, msg):
        self.emit("status", level="ok", msg=msg)

    def info(self, msg):
        self.emit("status", level="info", msg=msg)

    def warn(self, msg):
        self.emit("status", level="warn", msg=msg)

    def error(self, msg):
        self.emit("status", level="error", msg=msg)

    def log(self, line):
        self.emit("log", line=line)

    def progress(self, msg):
        now = time.time()
        if now - self._last_progress < 0.25:
            return
        self._last_progress = now
        with self.cv:
            self.progress_text, self.progress_ver = msg, self.progress_ver + 1
            self.cv.notify_all()

    def finished(self):
        self.emit("finished")

    # ---- input ----
    def pause(self, label="Done, continue"):
        _, pid = self._ask("pause", label=label)
        self.emit("answered", id=pid, label=label)

    def confirm(self, question, yes="Yes", no="No", default=False):
        value, pid = self._ask("confirm", question=question, yes=yes, no=no)
        self.emit("answered", id=pid, label=yes if value else no)
        return bool(value)

    def secret(self, label):
        value, pid = self._ask("secret", label=label)
        self.emit("answered", id=pid, label="••••••••")
        return value or ""

    def type_to_confirm(self, label, word):
        value, pid = self._ask("type", label=label, word=word)
        self.emit("answered", id=pid, label=value or "")
        return value == word

    def wait_for(self, check, interval=2.0):
        pid, shown = None, None
        while True:
            value, message = check()
            if message is None:
                if pid:
                    self.pending = None
                    self.emit("answered", id=pid, label="Found")
                return value
            if pid is None:
                pid = uuid.uuid4().hex[:10]
                self.pending = pid
                self.emit("prompt", id=pid, kind="wait", message=message)
            elif message != shown:
                self.emit("prompt_update", id=pid, message=message)
            shown = message
            try:
                ans = self.answers.get(timeout=interval)
                if ans.get("stop") or ans.get("id") == pid:
                    self.pending = None
                    self.emit("answered", id=pid, label="Stopped")
                    raise Quit()
            except queue.Empty:
                pass


class Session:
    """One app session: owns the UI event stream and the wizard thread."""

    def __init__(self, work: str, app: str = "smb"):
        self.work, self.app = work, app
        self.ui = WebUI()
        self.thread = None
        self.status, self.error = "idle", None

    def wizard(self):
        return Wizard(self.work, self.app, self.ui)

    def start(self):
        if self.thread and self.thread.is_alive():
            return False
        self.status, self.error = "running", None
        while not self.ui.answers.empty():      # drop a stale "stop" from an earlier run
            self.ui.answers.get_nowait()
        self.ui.emit("reset")

        def go():
            result = run_wizard(self.wizard())
            if result in ("done", "stopped"):
                self.status = result
            else:
                self.status, self.error = "error", result
            self.ui.emit("status_change", status=self.status, error=self.error)
        self.thread = threading.Thread(target=go, daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self.ui.answer({"stop": True})

    def redo(self, step):
        if self.thread and self.thread.is_alive():
            return False
        if step in STEP_IDS:
            self.wizard().redo_from(step)
            return True
        return False

    def snapshot(self, since: int, pver: int, timeout=15.0) -> dict:
        ui = self.ui
        with ui.cv:
            ui.cv.wait_for(lambda: len(ui.events) > since or ui.progress_ver != pver, timeout=timeout)
            events = ui.events[since:]
            ptext, pv = ui.progress_text, ui.progress_ver
        return {"events": events, "progress": ptext, "pver": pv, "status": self.status, "error": self.error,
                "done": self.wizard().st.get("done", []), "steps": STEPS, "version": __version__,
                "work": self.work}


def make_server(session: Session, port: int = 0):
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):          # quiet: URLs contain the token
            pass

        def _host_ok(self):
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _send(self, code, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass                       # the window was closed or reloaded mid-request

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj).encode())

        def _authed(self):
            return self._host_ok() and secrets.compare_digest(self.headers.get("X-Token", ""), token)

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, b"forbidden", "text/plain")
            path = self.path.split("?", 1)[0]
            if path in STATIC:
                name, ctype = STATIC[path]
                with open(resource("web", name), "rb") as f:
                    return self._send(200, f.read(), ctype)
            if path == "/api/poll":
                if not self._authed():
                    return self._send(403, b"forbidden", "text/plain")
                q = dict(p.split("=", 1) for p in self.path.split("?", 1)[1].split("&") if "=" in p) \
                    if "?" in self.path else {}
                return self._json(session.snapshot(int(q.get("since", 0)), int(q.get("pver", -1))))
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if not self._authed():
                return self._send(403, b"forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n) or b"{}") if n else {}
            path = self.path.split("?", 1)[0]
            if path == "/api/start":
                return self._json({"ok": session.start()})
            if path == "/api/answer":
                return self._json({"ok": session.ui.answer(data)})
            if path == "/api/stop":
                session.stop()
                return self._json({"ok": True})
            if path == "/api/redo":
                return self._json({"ok": session.redo(data.get("step"))})
            self._send(404, b"not found", "text/plain")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server, token


def serve(work: str, port: int = 0, window: bool = True, app: str = "smb"):
    session = Session(os.path.abspath(os.path.expanduser(work)), app)
    server, token = make_server(session, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/?t={token}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if window:
        try:
            import webview
        except ImportError:
            webview = None
        if webview is not None:
            webview.create_window("wamigrate", url, width=1120, height=780, min_size=(900, 640),
                                  confirm_close=True, background_color="#0f172a")
            webview.start()
            os._exit(0)
        import webbrowser
        webbrowser.open(url)
    print(f"wamigrate is running at {url}\nKeep this window open; press Ctrl+C to quit.", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        os._exit(0)
