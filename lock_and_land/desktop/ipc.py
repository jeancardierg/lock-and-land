"""How the app window talks to the app, with no network port at all.

The tray process owns everything (database, queues, settings). The window process asks it for pages and data over a
private local channel: a named pipe on Windows, a Unix socket in your own temp folder on macOS (on Linux in
your own runtime folder, $XDG_RUNTIME_DIR). Neither is a TCP
port, so nothing listens on the network, not even on 127.0.0.1. A random key (data folder, readable only by you)
must be presented on every connection.

The tray answers each request by calling the review app (the same FastAPI routes as before) directly in-process.
"""
from __future__ import annotations

import asyncio
import base64
import errno
import hashlib
import logging
import os
import secrets
import sys
import tempfile
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import (
    Client,
    Listener,
    answer_challenge,
    deliver_challenge,
)
from pathlib import Path

log = logging.getLogger("lock_and_land.ipc")
FAMILY = "AF_PIPE" if sys.platform == "win32" else "AF_UNIX"


def _tag(data_dir: Path) -> str:
    return hashlib.sha256(str(Path(data_dir).resolve()).lower().encode()).hexdigest()[:12]


def address(data_dir: Path) -> str:
    if sys.platform == "win32":
        return rf"\\.\pipe\lock-and-land-{_tag(data_dir)}"
    name = f"lock-and-land-{_tag(data_dir)}.sock"
    run = os.environ.get("XDG_RUNTIME_DIR") if sys.platform.startswith("linux") else None
    if run and os.path.isdir(run):  # Linux: /run/user/<uid>, yours only (/tmp is shared by every account)
        return os.path.join(run, name)
    return os.path.join(tempfile.gettempdir(), name)  # macOS: per-user temp


def _key_file(data_dir: Path) -> Path:
    return Path(data_dir) / "window" / "ipc.key"


def _write_key(data_dir: Path, k: bytes) -> None:
    f = _key_file(data_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_bytes(k)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(f)


def _answers(addr: str) -> bool:
    """macOS: does a live app own this socket file? (One left over from a crash refuses the connection.)"""
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(addr)
        return True
    except OSError:
        return False
    finally:
        s.close()


# ---------------- the review app, called in-process ----------------

class AsgiDispatcher:
    """Calls an ASGI app (FastAPI) without a server: one event loop on its own thread."""

    def __init__(self, app):
        self.app = app
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, name="asgi", daemon=True).start()

    def request(self, method: str, path: str, headers: dict | None = None, body: bytes = b"",
                timeout: float = 600) -> dict:
        fut = asyncio.run_coroutine_threadsafe(self._call(method, path, headers or {}, body), self.loop)
        return fut.result(timeout)

    async def _call(self, method: str, path: str, headers: dict, body: bytes) -> dict:
        path, _, query = path.partition("?")
        path = path.split("#")[0] or "/"
        hdrs = {k.lower(): str(v) for k, v in headers.items()}
        hdrs.update({"host": "localhost", "x-lock-and-land": "1"})  # synthetic: nothing listens; the window is this app
        if body:
            hdrs.setdefault("content-type", "application/json")
        hdrs["content-length"] = str(len(body))
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method.upper(),
                 "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": query.encode(),
                 "root_path": "", "headers": [(k.encode(), v.encode()) for k, v in hdrs.items()],
                 "client": ("localhost", 0), "server": ("localhost", None)}
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(3600)
            return {"type": "http.disconnect"}

        out = {"status": 500, "headers": {}, "body": b""}
        chunks: list[bytes] = []

        async def send(msg):
            if msg["type"] == "http.response.start":
                out["status"] = msg["status"]
                out["headers"] = {k.decode(): v.decode() for k, v in msg.get("headers", [])}
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))

        await self.app(scope, receive, send)
        out["body"] = b"".join(chunks)
        return out


# ---------------- tray side ----------------

class Server:
    """Answers the window: {"op": "http"|"show"|"ping", ...}."""

    def __init__(self, data_dir: Path, app, on_show=None):
        self.data_dir, self.on_show = Path(data_dir), on_show
        self.http = AsgiDispatcher(app)
        self.addr = address(self.data_dir)
        # Another app on this data folder keeps its channel and key: this one fails to open (the tray's lock,
        # desktop/single.py, normally stops a second start before it gets here).
        if FAMILY == "AF_UNIX" and os.path.exists(self.addr):
            if _answers(self.addr):
                raise OSError(errno.EADDRINUSE, "another Lock & Land is using this data folder")
            os.unlink(self.addr)  # left over from a crash
        key = secrets.token_bytes(32)
        self._authkey = key
        # No authkey on the Listener itself: its accept() would run the key check inside the one accept thread, so a
        # client that connects and then stalls (a frozen window) would block everybody else. Each connection's own
        # thread checks the key instead (_serve).
        self.listener = Listener(self.addr, family=FAMILY)  # Windows: a pipe already open fails here
        if FAMILY == "AF_UNIX":
            os.chmod(self.addr, 0o600)
        _write_key(self.data_dir, key)  # only now that the channel is ours
        self._closed = False
        threading.Thread(target=self._accept, name="ipc", daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn = self.listener.accept()
            except OSError as e:
                if self._closed:
                    return
                # A client that went away during the handshake (a killed window, a second start that gave up).
                # Before, this ended the accept loop for good: the window then waited for ever on every page.
                log.info("ipc: a client left before it was answered (%s)", type(e).__name__)
                time.sleep(0.05)
                continue
            except Exception as e:  # a broken client: ignore it
                log.warning("ipc: refused a connection (%s)", type(e).__name__)
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn) -> None:
        try:
            try:  # the same key check Listener(authkey=...) does, here so a slow client only holds up itself
                deliver_challenge(conn, self._authkey)
                answer_challenge(conn, self._authkey)
            except Exception as e:  # wrong key, a client that left, or garbage instead of the key exchange
                log.warning("ipc: refused a connection (%s)", type(e).__name__)
                return
            while True:
                try:
                    msg = conn.recv()
                except (EOFError, OSError):
                    return
                reply = self.handle(msg)
                try:
                    conn.send(reply)
                except (EOFError, OSError):  # the window closed or gave up meanwhile: nobody to answer
                    return
        finally:
            conn.close()

    def handle(self, msg: dict) -> dict:
        op = msg.get("op")
        try:
            if op == "ping":
                return {"ok": True, "app": "lock-and-land"}
            if op == "show":
                return {"ok": True, "how": self.on_show(msg.get("path") or "/") if self.on_show else None}
            if op == "http":
                import time
                t0 = time.perf_counter()
                r = self.http.request(msg.get("method") or "GET", msg.get("path") or "/", msg.get("headers") or {},
                                      base64.b64decode(msg.get("body") or ""))
                ms = (time.perf_counter() - t0) * 1000
                if ms > 800:  # slow pages and actions show up in the log with their size
                    log.info("slow request %s %s: %.0f ms, %d bytes", msg.get("method"),
                             str(msg.get("path")).split("?")[0], ms, len(r["body"]))
                return {"ok": True, "status": r["status"], "headers": r["headers"],
                        "body": base64.b64encode(r["body"]).decode()}
        except Exception as e:
            log.exception("ipc %s failed", op)
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return {"ok": False, "error": f"unknown op {op!r}"}

    def close(self) -> None:
        self._closed = True
        try:
            self.listener.close()
        except OSError:
            pass
        if FAMILY == "AF_UNIX":
            try:
                os.unlink(self.addr)
            except OSError:
                pass


# ---------------- window / second-start side ----------------

class NoAnswer(ConnectionError):
    """The app took the request but didn't answer in time (not retried: it may still be doing it)."""


REPLY_TIMEOUT = 610.0  # the app gives a request up to 600 s (AsgiDispatcher), so never wait longer than that


def call(data_dir: Path, msg: dict, wait: float = 0, timeout: float = REPLY_TIMEOUT) -> dict:
    """Send one request to the running app. wait: seconds to keep retrying while it (re)starts.
    timeout: seconds to wait for the answer (before, a reply that never came hung the caller for good)."""
    end = time.time() + wait
    while True:
        try:
            with Client(address(data_dir), family=FAMILY, authkey=_key_file(data_dir).read_bytes()) as c:
                c.send(msg)
                if not c.poll(timeout):
                    raise NoAnswer(f"the app didn't answer within {timeout:.0f} s")
                return c.recv()
        except AuthenticationError as e:  # a stale key (another install's app): same as not running
            raise ConnectionError("the app answering here is a different install") from e
        except NoAnswer:
            raise
        except (OSError, EOFError) as e:
            if time.time() >= end:
                raise ConnectionError(f"{type(e).__name__}: the app isn't running") from e
            time.sleep(0.4)


def running(data_dir: Path) -> bool:
    try:
        return bool(call(data_dir, {"op": "ping"}, timeout=10).get("ok"))
    except Exception:
        return False
