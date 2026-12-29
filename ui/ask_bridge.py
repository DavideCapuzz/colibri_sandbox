"""The chat page's folder sessions: each one is a `coli chat --json` process working in a folder.
The page chooses it inside what the command line allows (--folder-dir, or
the home folder). It can read a session's events and send it requests.

These processes change files and run commands, so server.py lets only this machine reach
them, and only with the token the page gets from /ask/open."""
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

MAX_SESSIONS = 8
IDLE_SECONDS = 1800        # a session no page has asked about for this long is closed
MAX_EVENTS = 4000
WAIT_SECONDS = 20


class Session:
    def __init__(self, coli, folder, url):
        self.folder = folder
        self.events, self.first = [], 0      # first: the number of the oldest event kept
        self.ready = threading.Condition()
        self.seen = time.monotonic()
        self.closed = False
        self.waiting = []            # one per request not yet done: is it an indexing run?
        self.left = False            # its page went away while it was indexing
        self.awake = None
        handle, self.file = tempfile.mkstemp(prefix="coli-ask-", suffix=".json")
        os.close(handle)
        os.unlink(self.file)
        self.process = subprocess.Popen(
            [sys.executable, coli, "chat", "--json", "--dir", folder, "--url", url, "--session", self.file],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace")
        threading.Thread(target=self.read, daemon=True).start()

    def indexing(self):
        return not self.closed and any(self.waiting)

    def keep_awake(self):
        """No suspend by idleness while indexing (Linux with systemd; elsewhere nothing). The
        helper ends when its input closes, so also when this server dies."""
        wanted = self.indexing()
        if wanted and self.awake is None and shutil.which("systemd-inhibit"):
            try:
                self.awake = subprocess.Popen(
                    ["systemd-inhibit", "--what=sleep:idle", "--who=colibri", "--why=Indexing a folder", "cat"],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        elif not wanted and self.awake is not None:
            try:
                self.awake.stdin.close()
                self.awake.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self.awake.kill()
            self.awake = None

    def add(self, event):
        if event.get("type") == "done" and self.waiting:
            self.waiting.pop(0)
            self.keep_awake()
        with self.ready:
            self.events.append(event)
            extra = len(self.events) - MAX_EVENTS
            if extra > 0:
                del self.events[:extra]
                self.first += extra
            self.ready.notify_all()

    def read(self):
        for line in self.process.stdout:
            try:
                self.add(json.loads(line))
            except ValueError:
                continue
        self.closed = True
        self.keep_awake()
        self.add({"type": "closed"})

    def since(self, after, wait=WAIT_SECONDS):
        self.seen = time.monotonic()
        with self.ready:
            self.ready.wait_for(lambda: self.first + len(self.events) > after, wait)
            start = max(0, after - self.first)
            return self.events[start:], self.first + len(self.events)

    def send(self, message):
        self.seen = time.monotonic()
        if message.get("type") in ("user", "reset"):        # each of these ends with "done"
            self.waiting.append(str(message.get("text", "")).strip() in ("/index", "/reindex"))
            self.keep_awake()
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def close(self):
        self.waiting = []
        self.keep_awake()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        try:
            os.unlink(self.file)
        except OSError:
            pass


def subfolders(folder, most=500):
    """The folders directly in this one, for the chooser. Hidden ones are never offered."""
    try:
        with os.scandir(folder) as entries:
            names = [e.name for e in entries if e.is_dir() and not e.name.startswith(".")]
    except OSError:
        return []
    return sorted(names, key=str.lower)[:most]


def too_wide(folder):
    """The whole home folder or disk: choose one inside it, so that a session never has
    everything you own as its folder."""
    home = os.path.realpath(os.path.expanduser("~"))
    return folder == home or os.path.dirname(folder) == folder


class Bridge:
    def __init__(self, coli, folders, url):
        self.coli, self.url = coli, url
        self.folders = [os.path.realpath(os.path.expanduser(f)) for f in folders]
        self.token = secrets.token_urlsafe(24)
        self.sessions = {}
        self.lock = threading.Lock()
        threading.Thread(target=self.sweep, daemon=True).start()

    def sweep(self):
        while True:
            time.sleep(60)
            with self.lock:
                old = [k for k, s in self.sessions.items()
                       if not s.indexing() and time.monotonic() - s.seen > IDLE_SECONDS]
                gone = [self.sessions.pop(k) for k in old]
            for session in gone:
                session.close()

    @staticmethod
    def inside(root, sub):
        """A folder under root, or None: never outside it, and never in a hidden folder
        (.ssh and the like)."""
        if not sub:
            return root
        if not isinstance(sub, str) or "\0" in sub:
            return None
        full = os.path.realpath(os.path.join(root, sub))
        if full == root:
            return root
        prefix = root.rstrip(os.sep) + os.sep
        if not full.startswith(prefix) or any(p.startswith(".") for p in full[len(prefix):].split(os.sep)):
            return None
        return full if os.path.isdir(full) else None

    def chosen(self, request):
        """(root, folder) the request names, or (None, None)."""
        number = request.get("folder", 0)
        if not isinstance(number, int) or not 0 <= number < len(self.folders):
            return None, None
        return self.folders[number], self.inside(self.folders[number], request.get("sub"))

    def handle(self, action, request):
        """(status, answer) for one call of the page."""
        if action == "folders":
            return 200, {"folders": self.folders}
        if action in ("browse", "new"):
            root, folder = self.chosen(request)
            if folder is None:
                return 400, {"error": "that folder cannot be used"}
        if action == "browse":
            relative = "" if folder == root else os.path.relpath(folder, root).replace(os.sep, "/")
            return 200, {"sub": relative, "path": folder, "dirs": subfolders(folder), "usable": not too_wide(folder)}
        if action == "new":
            if too_wide(folder):
                return 400, {"error": "choose a folder inside your home folder"}
            with self.lock:
                for key, session in self.sessions.items():      # back to a run that was left
                    if session.left and session.folder == folder and session.indexing():
                        session.left = False
                        session.seen = time.monotonic()
                        return 200, {"id": key}
                if len(self.sessions) >= MAX_SESSIONS:
                    return 429, {"error": "too many sessions: close one first"}
                key = secrets.token_urlsafe(12)
                self.sessions[key] = Session(self.coli, folder, self.url)
            return 200, {"id": key}
        key = request.get("id")
        session = self.sessions.get(key) if isinstance(key, str) else None
        if session is None:
            return 404, {"error": "this session has ended"}
        if action == "events":
            after = request.get("after", 0)
            events, upto = session.since(after if isinstance(after, int) else 0)
            return 200, {"events": events, "next": upto}
        if action == "send":
            message = request.get("message")
            if not isinstance(message, dict) or message.get("type") not in ("user", "confirm", "stop", "reset"):
                return 400, {"error": "bad message"}
            return (200, {}) if session.send(message) else (410, {"error": "this session has ended"})
        if action == "close":
            if session.indexing():                  # it goes on; this folder's next page finds it
                session.left = True
                return 200, {}
            with self.lock:
                self.sessions.pop(key, None)
            session.close()
            return 200, {}
        return 404, {"error": "no such route"}
