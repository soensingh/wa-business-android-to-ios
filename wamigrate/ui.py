"""How the guided move talks to a person. The same steps run in the terminal (TerminalUI) and in the app window
(webui.WebUI); each front end implements these few calls."""
import getpass
import time


class Quit(Exception):
    """The person chose to stop. Progress is saved; starting again continues where it stopped."""


class UI:
    # ---- output ----
    def welcome(self, version: str, work: str): ...
    def overview(self, steps, done): ...
    def step(self, index: int, total: int, sid: str, title: str): ...
    def step_done(self, sid: str): ...
    def text(self, msg: str): ...
    def instructions(self, items, title=None): ...
    def ok(self, msg: str): ...
    def info(self, msg: str): ...
    def warn(self, msg: str): ...
    def error(self, msg: str): ...
    def log(self, line: str): ...
    def progress(self, msg: str): ...
    def finished(self): ...

    # ---- input (each may raise Quit) ----
    def pause(self, label="Done, continue"): ...
    def confirm(self, question: str, yes="Yes", no="No", default=False) -> bool: ...
    def secret(self, label: str) -> str: ...
    def type_to_confirm(self, label: str, word: str) -> bool: ...

    def wait_for(self, check, interval=2.0):
        """Repeat check() until it returns (value, None); while it returns (None, message), show the message."""
        raise NotImplementedError


class TerminalUI(UI):
    def __init__(self):
        self._last_progress = 0.0

    def _say(self, s=""):
        print(s, flush=True)

    def welcome(self, version, work):
        self._say(f"wamigrate {version} — move WhatsApp Business chats from Android to iPhone")
        self._say(f"Work folder: {work}")

    def overview(self, steps, done):
        self._say("\nWelcome back. Progress so far:")
        for i, (sid, title) in enumerate(steps, 1):
            self._say(f"   {'✓' if sid in done else ' '} {i:>2}. {title}")

    def step(self, index, total, sid, title):
        self._say()
        self._say(f"── Step {index} of {total} · {title} " + "─" * max(3, 60 - len(title)))

    def text(self, msg):
        self._say("\n".join("   " + line if line else "" for line in msg.splitlines()))

    def instructions(self, items, title=None):
        if title:
            self._say(f"   {title}")
        for i, item in enumerate(items, 1):
            lines = item.splitlines()
            self._say(f"     {i}. {lines[0]}")
            for line in lines[1:]:
                self._say(f"        {line}")

    def ok(self, msg):
        self._say(f"   • {msg}")

    def info(self, msg):
        self._say(f"   • {msg}")

    def warn(self, msg):
        self._say(f"   ⚠ {msg}")

    def error(self, msg):
        self._say(f"   ✗ {msg}")

    def log(self, line):
        self._say(f"   {line}")

    def progress(self, msg):
        if time.time() - self._last_progress > 5:
            self._say(f"   … {msg}")
            self._last_progress = time.time()

    def finished(self):
        self._say("\nAll done. 🎉")

    def _ask(self, prompt):
        try:
            return input(f"  → {prompt} ").strip()
        except EOFError:
            raise Quit()

    def pause(self, label="Done, continue"):
        if self._ask("Press Enter when done (or type q to stop).").lower() in ("q", "quit", "exit"):
            raise Quit()

    def confirm(self, question, yes="Yes", no="No", default=False):
        hint = "[Y/n]" if default else "[y/N]"
        while True:
            a = self._ask(f"{question} {hint}").lower()
            if a in ("q", "quit"):
                raise Quit()
            if not a:
                return default
            if a in ("y", "yes"):
                return True
            if a in ("n", "no"):
                return False

    def secret(self, label):
        try:
            return getpass.getpass(f"  → {label} ")
        except EOFError:
            raise Quit()

    def type_to_confirm(self, label, word):
        return self._ask(f"{label} (type {word}, anything else stops here):") == word

    def wait_for(self, check, interval=2.0):
        while True:
            value, message = check()
            if message is None:
                return value
            self.text(message)
            if self._ask("Press Enter to look again (or q to stop).").lower() in ("q", "quit", "exit"):
                raise Quit()
