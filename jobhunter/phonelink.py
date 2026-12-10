"""Phone link: lets the Lock & Land phone app reach this app over your own network. OFF unless you turn it on.

The desktop app normally opens no network port (desktop/ipc.py). When you turn the phone link on (Configuration >
Phone app, with a Yes in a native dialog), this module listens on one TCP port with these protections:

- TLS with a certificate made on this computer. The phone pins its SHA-256 fingerprint from the pairing code, so
  nobody on the network can pretend to be this computer or read the traffic.
- A random 256-bit token from the pairing code on every request (Authorization: Bearer ...). Many wrong tokens in a
  short time lock the link for a while.
- A short list of routes (ROUTES). Configuration, secrets, setup, backups, accounts, CV files and every other page of
  the app are not reachable. Email applications can't be approved from the phone (they need a native Yes here).
- Local file paths are removed from answers.

The phone calls the same FastAPI routes as the app window, in-process (ipc.AsgiDispatcher), so it sees exactly what
the window sees. Turning the link off closes the port. "Unpair phones" makes a new token: old pairing codes stop working.
"""
from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets as _rand
import socket
import ssl
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("jobhunter.phonelink")

DEFAULT_PORT = 8503
TOKEN_NAME = "PHONE_LINK_TOKEN"
KEY_NAME = "PHONE_LINK_TLS_KEY"
CODE_PREFIX = "LL1:"
MAX_BODY = 64 * 1024
FAIL_LIMIT, FAIL_WINDOW, LOCK_SECONDS = 10, 600, 600

_ID = r"(-?\d{1,19})"
# (method, path pattern, where it goes). Anything else is 404. Query strings are dropped except where listed.
ROUTES: list[tuple[str, re.Pattern, str]] = [
    ("GET", re.compile(r"/api/phone/hello"), "hello"),
    ("GET", re.compile(r"/api/queue"), "/api/queue"),
    ("GET", re.compile(rf"/api/jobs/{_ID}/card"), "/api/jobs/{0}/card"),
    ("GET", re.compile(r"/api/tracker"), "/api/tracker"),
    ("POST", re.compile(rf"/api/jobs/{_ID}/approve"), "approve"),
    ("POST", re.compile(rf"/api/jobs/{_ID}/reject"), "/api/jobs/{0}/reject"),
    ("POST", re.compile(rf"/api/jobs/{_ID}/redraft"), "/api/jobs/{0}/redraft"),
    ("POST", re.compile(rf"/api/jobs/{_ID}/submitted"), "/api/jobs/{0}/submitted"),
    ("POST", re.compile(rf"/api/jobs/{_ID}/stage"), "/api/jobs/{0}/stage"),
    # added for the phone app (docs/PHONE_API.md): find jobs, open one, its AI notes, add one from an ad
    ("POST", re.compile(r"/api/phone/search"), "search"),
    ("GET", re.compile(rf"/api/phone/jobs/{_ID}"), "job"),
    ("GET", re.compile(rf"/api/jobs/{_ID}/notes"), "/api/jobs/{0}/notes"),
    ("POST", re.compile(r"/api/jobs/add"), "/api/jobs/add"),
]
# Body fields the phone may send, per route. Everything else is dropped before the route sees it.
BODY_FIELDS = {"approve": {"override"}, "/api/jobs/{0}/reject": {"reason"}, "/api/jobs/{0}/stage": {"stage"},
               "search": {"text", "stage", "min_score", "source", "limit"},
               "/api/jobs/add": {"title", "company", "location", "url", "text", "apply_email", "tailor_cv"}}
DROP_KEYS = {"attachment_path"}  # full local paths (they include your user name)


def match(method: str, path: str) -> tuple[str, tuple] | None:
    for m, rx, target in ROUTES:
        if m == method:
            hit = rx.fullmatch(path)
            if hit:
                return target, hit.groups()
    return None


def scrub(obj):
    """Answers without local file paths."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if k not in DROP_KEYS}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


# ---------------- settings, token, certificate ----------------

def settings(cfg: dict | None = None) -> dict:
    from .config import load_config
    p = (cfg if cfg is not None else load_config()).get("phone_link") or {}
    try:
        port = int(p.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    return {"enabled": bool(p.get("enabled")), "port": port if 1024 <= port <= 65535 else DEFAULT_PORT}


def token(create: bool = True) -> str | None:
    from . import secrets
    t = secrets.get(TOKEN_NAME)
    if not t and create:
        t = _rand.token_urlsafe(32)
        secrets.set(TOKEN_NAME, t)
    return t


def new_token() -> str:
    from . import secrets
    t = _rand.token_urlsafe(32)
    secrets.set(TOKEN_NAME, t)
    return t


def _cert_file() -> Path:
    from .config import DATA
    return DATA / "phone" / "cert.pem"


def _make_cert() -> tuple[bytes, bytes]:
    """A self-signed P-256 certificate for this computer (10 years). The phone pins its fingerprint."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Lock and Land phone link")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    return cert.public_bytes(serialization.Encoding.PEM), key_pem


def cert_and_key() -> tuple[bytes, bytes]:
    """The certificate lives in the data folder; its private key only in the keychain."""
    from . import secrets
    f = _cert_file()
    key = secrets.get(KEY_NAME)
    if key and f.exists():
        return f.read_bytes(), key.encode()
    cert, key_b = _make_cert()
    secrets.set(KEY_NAME, key_b.decode())
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(cert)
    return cert, key_b


def fingerprint(cert_pem: bytes) -> str:
    import hashlib
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert_pem.decode())).hexdigest()


def _context(cert_pem: bytes, key_pem: bytes) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # ssl wants files: the key is written to a private temp file only for the moment it is read.
    fd, kp = tempfile.mkstemp(prefix="ll-", suffix=".pem")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(key_pem)
        cf = _cert_file()
        ctx.load_cert_chain(str(cf), kp) if cf.exists() and cf.read_bytes() == cert_pem else _load_both(ctx, cert_pem, kp)
    finally:
        try:
            os.unlink(kp)
        except OSError:
            pass
    return ctx


def _load_both(ctx: ssl.SSLContext, cert_pem: bytes, key_path: str) -> None:
    fd, cp = tempfile.mkstemp(prefix="ll-", suffix=".pem")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(cert_pem)
        ctx.load_cert_chain(cp, key_path)
    finally:
        os.unlink(cp)


def addresses() -> list[str]:
    """This computer's IPv4 addresses the phone could use: home Wi-Fi first, then VPNs such as Tailscale."""
    found: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))  # no packet is sent: this only picks the interface of the default route
            found.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or a in out:
            continue
        out.append(a)
    return out[:6]


def pairing_code(port: int | None = None) -> str:
    cert, _ = cert_and_key()
    data = {"v": 1, "h": addresses(), "p": port or settings()["port"], "t": token(), "f": fingerprint(cert),
            "n": (socket.gethostname() or "computer")[:40]}
    raw = json.dumps(data, separators=(",", ":")).encode()
    return CODE_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def qr_svg(text: str) -> str:
    import segno
    return segno.make(text, error="m").svg_inline(scale=4, border=2, dark="#000", light="#fff")


# ---------------- the server ----------------

class _Guard:
    """Counts wrong tokens. Too many in FAIL_WINDOW seconds lock the link for LOCK_SECONDS."""

    def __init__(self):
        self.fails: list[float] = []
        self.locked_until = 0.0
        self.lock = threading.Lock()

    def locked(self) -> bool:
        return time.time() < self.locked_until

    def fail(self) -> None:
        with self.lock:
            now = time.time()
            self.fails = [t for t in self.fails if now - t < FAIL_WINDOW] + [now]
            if len(self.fails) >= FAIL_LIMIT:
                self.locked_until = now + LOCK_SECONDS
                self.fails = []
                log.warning("phone link: too many wrong tokens, locked for %d s", LOCK_SECONDS)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # a second app on the same port fails instead of sharing it

    def __init__(self, addr, ctx: ssl.SSLContext, dispatcher, tok: str):
        self.ctx, self.dispatcher, self.tok, self.guard = ctx, dispatcher, tok, _Guard()
        super().__init__(addr, _Handler)

    def finish_request(self, request, client_address):
        # The TLS handshake happens here, on the connection's own thread, so a slow client only holds up itself.
        request.settimeout(20)
        try:
            tls = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        try:
            self.RequestHandlerClass(tls, client_address, self)
        finally:
            try:
                tls.close()
            except OSError:
                pass


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"
    server_version = "LockAndLand"
    sys_version = ""

    def log_message(self, fmt, *args):  # no request log on stderr
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _send(self, status: int, data) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method: str) -> None:
        srv = self.server
        if srv.guard.locked():
            return self._send(429, {"detail": "Too many wrong pairing codes. Try again in 10 minutes."})
        auth = self.headers.get("Authorization") or ""
        given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not given or not hmac.compare_digest(given.encode(), srv.tok.encode()):
            srv.guard.fail()
            return self._send(401, {"detail": "Not paired. Scan the pairing code again."})
        path, _, query = self.path.partition("?")
        hit = match(method, path)
        if not hit:
            return self._send(404, {"detail": "Not available from the phone."})
        target, ids = hit
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            return self._send(413, {"detail": "Too big."})
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._send(400, {"detail": "Bad JSON."})
        if not isinstance(body, dict):
            return self._send(400, {"detail": "Bad JSON."})
        allowed = BODY_FIELDS.get(target, set())
        body = {k: v for k, v in body.items() if k in allowed}
        try:
            status, data = handle(srv.dispatcher, method, target, ids, body, query)
        except Exception as e:
            log.exception("phone link %s %s failed", method, path)
            status, data = 500, {"detail": f"{type(e).__name__}"}
        self._send(status, scrub(data))


def _call(dispatcher, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    r = dispatcher.request(method, path, {"Content-Type": "application/json"},
                           json.dumps(body).encode() if body is not None else b"", timeout=120)
    try:
        data = json.loads(r["body"] or b"null")
    except ValueError:
        data = {"detail": "Unexpected answer"}
    return r["status"], data


def handle(dispatcher, method: str, target: str, ids: tuple, body: dict, query: str = "") -> tuple[int, object]:
    """One phone request, already authenticated and matched against ROUTES."""
    if target == "hello":
        from . import __version__
        from .i18n import lang
        return 200, {"app": "lockandland", "version": __version__, "lang": lang()}
    if target == "approve":
        jid = ids[0]
        st, card = _call(dispatcher, "GET", f"/api/jobs/{jid}/card")
        if st != 200:
            return st, card
        if card.get("route") == "email":
            from .i18n import t as tr
            return 409, {"detail": tr("Email applications are sent from the computer. Approve this one there.")}
        return _call(dispatcher, "POST", f"/api/jobs/{jid}/approve", {"override": bool(body.get("override"))})
    if target in ("search", "job"):   # the same readers AI assistants use, but for you: no on/off switch, no log
        from . import assistant as A
        from .config import load_config
        try:
            if target == "search":
                return 200, A.search_jobs(A._db(), load_config(), A.check_args(A.spec.BY_NAME["search_jobs"], body))
            return 200, A.get_job(A._db(), load_config(), {"job_id": int(ids[0])})
        except A.ToolError as e:
            return (404 if target == "job" else 400), {"detail": str(e)}
    path = target.format(*ids)
    if target == "/api/queue":
        q = dict(x.split("=", 1) for x in query.split("&") if x.startswith("open=") and "=" in x)
        if re.fullmatch(r"\d{1,19}", q.get("open", "")):
            path += f"?open={q['open']}"
    return _call(dispatcher, method, path, body if method == "POST" else None)


# ---------------- on / off ----------------

_lock = threading.Lock()
_state: dict = {"server": None, "thread": None, "dispatcher": None, "error": None, "port": None}


def attach(dispatcher) -> None:
    """The desktop app hands over its in-process dispatcher at start, then applies the saved setting."""
    _state["dispatcher"] = dispatcher
    try:
        apply()
    except Exception as e:  # never stop the app from starting
        log.warning("phone link did not start: %s", e)


def _dispatcher():
    if _state["dispatcher"] is None:
        from .desktop.ipc import AsgiDispatcher
        from .review.app import app
        _state["dispatcher"] = AsgiDispatcher(app)
    return _state["dispatcher"]


def running() -> bool:
    return _state["server"] is not None


def apply() -> dict:
    """Start or stop the listener to match the saved setting."""
    s = settings()
    with _lock:
        if not s["enabled"]:
            _stop()
            return status()
        if _state["server"] is not None and _state["port"] == s["port"]:
            return status()
        _stop()
        try:
            cert, key = cert_and_key()
            srv = _Server(("0.0.0.0", s["port"]), _context(cert, key), _dispatcher(), token())
        except OSError as e:
            _state["error"] = f"Port {s['port']} is in use or blocked ({e.strerror or e})."
            log.warning("phone link: %s", _state["error"])
            return status()
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5}, name="phonelink", daemon=True)
        t.start()
        _state.update(server=srv, thread=t, error=None, port=s["port"])
        log.info("phone link on, port %d", s["port"])
    return status()


def _stop() -> None:
    srv = _state["server"]
    if srv is not None:
        srv.shutdown()
        srv.server_close()
        log.info("phone link off")
    _state.update(server=None, thread=None, port=None)


def stop() -> None:
    with _lock:
        _stop()


def unpair() -> dict:
    """A new token: every paired phone has to scan the new code. A running link switches to it at once."""
    t = new_token()
    with _lock:
        if _state["server"] is not None:
            _state["server"].tok = t
    return status()


def status(with_code: bool = True) -> dict:
    s = settings()
    out = {"enabled": s["enabled"], "port": s["port"], "running": running(), "error": _state["error"],
           "addresses": addresses() if s["enabled"] else []}
    if s["enabled"] and with_code:
        code = pairing_code(s["port"])
        out["code"] = code
        try:
            out["qr"] = qr_svg(code)
        except ImportError:
            out["qr"] = ""
    return out


def set_enabled(on: bool) -> dict:
    from .connections import _edit_config

    def fn(raw):
        raw.setdefault("phone_link", {})
        if not isinstance(raw["phone_link"], dict):
            raw["phone_link"] = {}
        raw["phone_link"]["enabled"] = bool(on)
    _edit_config(fn)
    return apply()
