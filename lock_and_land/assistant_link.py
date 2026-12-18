"""Assistant link: lets ChatGPT and Grok (which only reach servers on the internet) use Lock & Land's assistant tools.
OFF unless you turn it on (Configuration > AI assistants, with a Yes in a native dialog).

How it is reached: this module listens on 127.0.0.1 only (never on your network). A tunnel you run (cloudflared or
ngrok, both free) gives it a public https address, which you paste into ChatGPT or Grok.

What protects it:
- OAuth 2.1, as ChatGPT and Grok expect: the assistant registers itself, then you approve it once in your browser by
  typing a 6-digit pairing code that only the Lock & Land window shows (valid 10 minutes; each assistant gets 2 wrong tries, so a stranger can't use it up). PKCE (S256) is
  required. Anyone who finds the address can't connect without that code.
- Every MCP request needs a short-lived access token (1 hour). Refresh tokens last 30 days and change on each use.
  Only SHA-256 hashes of tokens are stored. "Disconnect all" ends every connection at once.
- Requests must name the public address you set (or this computer), so a web page can't use your browser to reach it.
- The tools are the same as Claude Desktop's (assistant.py): read tools, and propose_ tools whose changes wait for
  your Confirm. ChatGPT Free/Go/Plus/Pro may only use read tools; search and fetch (ChatGPT's own shape) and the other
  read tools are enough for questions about your jobs.
- For assistants that take a key in a header instead of signing in, an access key (shown once, stored as a hash).

The OAuth state (registered assistants, token hashes) is a small file in the data folder. Tool calls go straight to
assistant.py on two worker threads of their own, never through the app's other routes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets as _rand
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from .errors import one_line

log = logging.getLogger("lock_and_land.assistant_link")

DEFAULT_PORT = 8504
MAX_BODY = 256 * 1024
MAX_CLIENTS = 20
ACCESS_TTL, REFRESH_TTL, CODE_TTL, PAIR_TTL = 3600, 30 * 86400, 120, 600
PAIR_TRIES = 20           # wrong tries in all before a code ends
PAIR_TRIES_EACH = 2       # wrong tries per registered assistant: a stranger can't burn your code
MAX_THREADS = 16          # connections served at once; more get 503 (the tunnel can bring many)
MAX_REJECTS = 16          # 503 replies being sent at once; past that, extra connections are dropped
REJECT_TIMEOUT = 1.0      # seconds a 503 reply may wait for the caller's request (and its end)
REJECT_READ_MAX = 64 * 1024
REGISTER_PER_HOUR = 30   # anyone who finds the address can register; this keeps that from churning the list
SCOPE = "lockandland"


# ---------------- settings ----------------

def clean_public_url(v) -> str:
    """https://host[:port], nothing else (no path, user or query). Empty when not set or not valid."""
    v = str(v or "").strip().rstrip("/")
    if not v:
        return ""
    u = urlsplit(v)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ("",):
        return ""
    if not re.fullmatch(r"[a-z0-9.-]{1,253}", u.hostname):
        return ""
    return f"https://{u.netloc.lower()}"


def settings(cfg: dict | None = None) -> dict:
    from .config import load_config
    p = (cfg if cfg is not None else load_config()).get("assistant_link") or {}
    p = p if isinstance(p, dict) else {}
    try:
        port = int(p.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    return {"enabled": p.get("enabled") is True, "port": port if 1024 <= port <= 65535 else DEFAULT_PORT,
            "public_url": clean_public_url(p.get("public_url"))}


def save_settings(enabled: bool | None = None, public_url: str | None = None) -> dict:
    from .connections import _edit_config
    if public_url is not None and public_url.strip() and not clean_public_url(public_url):
        raise ValueError("The public address must look like https://name.trycloudflare.com (https, no path).")

    def fn(raw):
        a = raw.get("assistant_link") if isinstance(raw.get("assistant_link"), dict) else {}
        if enabled is not None:
            a["enabled"] = bool(enabled)
        if public_url is not None:
            a["public_url"] = clean_public_url(public_url)
        raw["assistant_link"] = a
    _edit_config(fn)
    return apply()


# ---------------- OAuth state (a small file: client list and token hashes) ----------------

def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path: Path):
        self.path, self.lock = Path(path), threading.Lock()
        self.data = {"clients": {}, "tokens": {}, "key": {}}
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for k in self.data:
                    self.data[k] = d.get(k) if isinstance(d.get(k), dict) else {}
        except (OSError, ValueError):
            pass
        self.codes: dict[str, dict] = {}      # authorization codes: in memory, 2 minutes, used once
        self.pair: dict = {}                  # the 6-digit pairing code shown in the app
        self.registered: list[float] = []     # when the last registrations came, for REGISTER_PER_HOUR

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    # clients
    def register(self, name: str, redirects: list[str]) -> dict:
        with self.lock:
            now = time.time()
            self.registered = [t for t in self.registered if t > now - 3600]
            if len(self.registered) >= REGISTER_PER_HOUR:
                raise ValueError("Too many registrations in the last hour. Try again later.")
            self.registered.append(now)
            if len(self.data["clients"]) >= MAX_CLIENTS:   # forget the oldest one that never connected
                idle = sorted((c for c in self.data["clients"].values() if not c.get("used")), key=lambda c: c["created"])
                if not idle:
                    raise ValueError("Too many assistants are registered. Press Disconnect all in Lock & Land.")
                self.data["clients"].pop(idle[0]["client_id"], None)
            cid = "ll-" + _rand.token_urlsafe(16)
            c = {"client_id": cid, "name": name, "redirect_uris": redirects, "created": int(time.time()), "used": 0}
            self.data["clients"][cid] = c
            self._save()
            return c

    def client(self, cid: str) -> dict | None:
        c = self.data["clients"].get(str(cid or ""))
        return dict(c) if c else None

    # pairing code
    def new_pair(self) -> str:
        with self.lock:
            code = f"{_rand.randbelow(10**6):06d}"
            self.pair = {"code": code, "until": time.time() + PAIR_TTL, "tries": 0, "by": {}}
            return code

    def pair_state(self) -> dict:
        p = self.pair
        if p and time.time() < p["until"] and p["tries"] < PAIR_TRIES:
            return {"code": p["code"], "expires_in": int(p["until"] - time.time())}
        return {}

    def check_pair(self, given: str, client_id: str = "") -> bool:
        """Wrong tries are counted per assistant: one that got it wrong twice is refused for this code, and the code
        itself only ends after PAIR_TRIES wrong tries in all, so a stranger who registers can't use up yours."""
        with self.lock:
            p = self.pair
            if not p or time.time() >= p["until"] or p["tries"] >= PAIR_TRIES:
                return False
            by = p.setdefault("by", {})
            if by.get(client_id, 0) >= PAIR_TRIES_EACH:
                return False
            if hmac.compare_digest(str(given or "").strip().encode(), p["code"].encode()):
                self.pair = {}    # one approval per code
                return True
            p["tries"] += 1
            by[client_id] = by.get(client_id, 0) + 1
            return False

    # authorization codes
    def new_code(self, client_id: str, redirect: str, challenge: str, resource: str) -> str:
        with self.lock:
            now = time.time()
            self.codes = {k: v for k, v in self.codes.items() if v["until"] > now}
            code = _rand.token_urlsafe(32)
            self.codes[code] = {"client_id": client_id, "redirect": redirect, "challenge": challenge,
                                "resource": resource, "until": now + CODE_TTL}
            return code

    def take_code(self, code: str) -> dict | None:
        with self.lock:
            c = self.codes.pop(str(code or ""), None)
            return c if c and c["until"] > time.time() else None

    # tokens
    def issue(self, client_id: str, resource: str) -> dict:
        with self.lock:
            now = int(time.time())
            toks = self.data["tokens"]
            for k in [k for k, v in toks.items() if v["until"] < now]:
                del toks[k]
            mine = sorted((k for k, v in toks.items() if v["client_id"] == client_id and v["kind"] == "refresh"),
                          key=lambda k: toks[k]["created"])
            for k in mine[:-4]:   # at most 5 live refresh tokens per assistant
                del toks[k]
            access, refresh = _rand.token_urlsafe(32), _rand.token_urlsafe(32)
            toks[_h(access)] = {"kind": "access", "client_id": client_id, "resource": resource, "created": now,
                                "until": now + ACCESS_TTL}
            toks[_h(refresh)] = {"kind": "refresh", "client_id": client_id, "resource": resource, "created": now,
                                 "until": now + REFRESH_TTL}
            c = self.data["clients"].get(client_id)
            if c:
                c["used"] = now
            self._save()
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL, "refresh_token": refresh,
                "scope": SCOPE}

    def refresh(self, token: str, client_id: str) -> dict | None:
        """A new token pair for a valid refresh token of this assistant. The old one is used up only when the request
        is valid: a request naming the wrong assistant leaves the real one signed in."""
        with self.lock:
            k = _h(str(token or ""))
            t = self.data["tokens"].get(k)
            if not t or t["kind"] != "refresh" or t["until"] < time.time() or t["client_id"] != client_id \
                    or client_id not in self.data["clients"]:
                return None
            del self.data["tokens"][k]
        return self.issue(client_id, t["resource"])

    def check(self, token: str, resource: str) -> dict | None:
        t = self.data["tokens"].get(_h(str(token or "")))
        if not t or t["kind"] != "access" or t["until"] < time.time() or t.get("resource") != resource:
            return None
        c = self.data["clients"].get(t["client_id"])
        if not c:
            return None
        c["used"] = int(time.time())   # saved with the next token change
        return c

    # access key: for assistants that take a key in a header instead of signing in (Grok offers both)
    def new_key(self) -> str:
        """A new key (shown once; only its hash is kept). Replaces the old one."""
        with self.lock:
            key = "llk_" + _rand.token_urlsafe(32)
            self.data["key"] = {"hash": _h(key), "created": int(time.time()), "used": 0}
            self._save()
            return key

    def check_key(self, given: str) -> dict | None:
        k = self.data.get("key") or {}
        if not k.get("hash") or not given.startswith("llk_") or not hmac.compare_digest(_h(given), k["hash"]):
            return None
        k["used"] = int(time.time())
        return {"client_id": "key", "name": "Access key"}

    def key_state(self) -> dict:
        k = self.data.get("key") or {}
        return {"created": k.get("created", 0), "used": k.get("used", 0)} if k.get("hash") else {}

    def disconnect_all(self) -> None:
        with self.lock:
            self.data = {"clients": {}, "tokens": {}, "key": {}}
            self.codes.clear()
            self.pair = {}
            self._save()

    def clients(self) -> list[dict]:
        return [{"name": c["name"], "created": c["created"], "used": c.get("used") or 0,
                 "redirect_host": urlsplit((c.get("redirect_uris") or [""])[0]).hostname or ""}
                for c in sorted(self.data["clients"].values(), key=lambda c: -c["created"])]


_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        from .config import DATA
        _store = Store(DATA / "assistant_link" / "oauth.json")
    return _store


# ---------------- checks ----------------

def ok_redirect(u: str) -> bool:
    """Where an assistant may send you back after you approve it: https, or http on this computer (for testing)."""
    try:
        p = urlsplit(u)
    except ValueError:
        return False
    if p.username or p.password or p.fragment or len(u) > 2000:
        return False
    if p.scheme == "https" and p.hostname:
        return True
    return p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost")


# Where ChatGPT and Grok send you back after you approve them. Any other return address gets a warning and a tick
KNOWN_HOSTS = ("chatgpt.com", "openai.com", "grok.com", "x.ai")


def known_host(redirect: str) -> bool:
    h = (urlsplit(redirect).hostname or "").lower()
    return h in ("127.0.0.1", "localhost") or any(h == k or h.endswith("." + k) for k in KNOWN_HOSTS)


def pkce_ok(verifier: str, challenge: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", str(verifier or "")):
        return False
    calc = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return hmac.compare_digest(calc, str(challenge or ""))


# ---------------- the server ----------------

class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, addr, base: str):
        self.base = base
        self.slots = threading.BoundedSemaphore(MAX_THREADS)
        self.reject_slots = threading.BoundedSemaphore(MAX_REJECTS)
        super().__init__(addr, _Handler)

    def process_request(self, request, client_address):
        """At most MAX_THREADS connections at once (one thread each); the next ones get a quick 503."""
        if not self.slots.acquire(blocking=False):
            if self.reject_slots.acquire(blocking=False):
                threading.Thread(target=self._reject, args=(request,), name="assistantlink-503", daemon=True).start()
            else:                        # flooded even for 503s: just drop the connection
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def _reject(self, request):
        """Send the 503 without losing it. Closing a socket that still has the caller's unread request in it makes
        Windows (and sometimes Linux) send a reset, and the caller then sees "connection aborted" instead of the 503.
        So read the request first, reply, then drain briefly before closing. Bounded in time and size."""
        try:
            request.settimeout(REJECT_TIMEOUT)
            buf = b""
            try:
                while b"\r\n\r\n" not in buf and len(buf) < REJECT_READ_MAX:
                    chunk = request.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
            except OSError:
                pass
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nRetry-After: 5\r\n"
                                b"Connection: close\r\n\r\n")
                request.shutdown(socket.SHUT_WR)
                drained = 0
                while drained < REJECT_READ_MAX:
                    chunk = request.recv(4096)
                    if not chunk:
                        break
                    drained += len(chunk)
            except OSError:
                pass
        finally:
            self.close_request(request)
            self.reject_slots.release()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class _Relay:
    """Tool calls for one request: straight to assistant.call() on the link's own two worker threads (each keeps its
    database connection). Not through the app's web routes, so an internet caller can reach the assistant tools and
    nothing else, whatever a request names."""

    def tools(self):
        from . import assistant as A
        from . import assistant_spec as spec
        return spec.mcp_tools(profile_facts=A.settings()["profile_facts"])

    def call(self, name, args, client):
        from . import assistant as A

        def run():
            try:
                return {"result": A.call(name, args, client)}
            except A.ToolError as e:
                return {"error": str(e)}
        try:
            return _pool().submit(run).result(timeout=120)
        except Exception as e:   # the tool itself failed (logged), or took too long
            log.warning("assistant link: tool %s failed (%s)", one_line(str(name)[:40]), type(e).__name__)
            return {"error": "Lock & Land could not answer that."}


_workers = None


def _pool():
    global _workers
    if _workers is None:
        from concurrent.futures import ThreadPoolExecutor
        _workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="assistantlink-tool")
    return _workers


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"
    server_version = "LockAndLand"
    sys_version = ""
    timeout = 30   # a connection that stops sending is dropped, so slow clients can't hold every thread

    def log_message(self, fmt, *args):
        pass

    # ---- plumbing
    def _send(self, status: int, data=None, ctype="application/json", extra: dict | None = None) -> None:
        body = b"" if data is None else (data if isinstance(data, bytes) else
                                         data.encode() if isinstance(data, str) else json.dumps(data).encode())
        self.send_response(status)
        if data is not None:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _body(self) -> bytes | None:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n < 0 or n > MAX_BODY:
            return None
        return self.rfile.read(n) if n else b""

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        allowed = {f"127.0.0.1:{self.server.server_address[1]}", f"localhost:{self.server.server_address[1]}"}
        if self.server.base:
            allowed.add(urlsplit(self.server.base).netloc)
        return host in allowed

    @property
    def base(self) -> str:
        return self.server.base or f"http://127.0.0.1:{self.server.server_address[1]}"

    def do_OPTIONS(self):
        self._send(204)

    def do_DELETE(self):
        self._send(405, {"error": "method_not_allowed"}, extra={"Allow": "POST"})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def _route(self, method: str) -> None:
        if not self._host_ok():
            return self._send(421, {"error": "wrong_host"})
        path, _, query = self.path.partition("?")
        try:
            if method == "GET" and path.startswith("/.well-known/oauth-protected-resource"):
                return self._send(200, {"resource": self.base + "/mcp", "authorization_servers": [self.base],
                                        "bearer_methods_supported": ["header"], "scopes_supported": [SCOPE],
                                        "resource_name": "Lock & Land"})
            if method == "GET" and path in ("/.well-known/oauth-authorization-server",
                                            "/.well-known/openid-configuration"):
                b = self.base
                return self._send(200, {"issuer": b, "authorization_endpoint": b + "/authorize",
                                        "token_endpoint": b + "/token", "registration_endpoint": b + "/register",
                                        "response_types_supported": ["code"],
                                        "grant_types_supported": ["authorization_code", "refresh_token"],
                                        "code_challenge_methods_supported": ["S256"],
                                        "token_endpoint_auth_methods_supported": ["none"],
                                        "scopes_supported": [SCOPE]})
            if path == "/register" and method == "POST":
                return self._register()
            if path == "/authorize":
                return self._authorize(method, query)
            if path == "/token" and method == "POST":
                return self._token()
            if path == "/mcp":
                if method != "POST":
                    return self._send(405, {"error": "method_not_allowed"}, extra={"Allow": "POST"})
                return self._mcp()
            return self._send(404, {"error": "not_found"})
        except Exception as e:
            log.exception("assistant link %s %s failed", one_line(method), one_line(path[:200]))
            return self._send(500, {"error": "server_error", "error_description": type(e).__name__})

    # ---- OAuth
    def _register(self):
        raw = self._body()
        try:
            d = json.loads(raw or b"{}")
        except ValueError:
            d = None
        if raw is None or not isinstance(d, dict):
            return self._send(400, {"error": "invalid_client_metadata"})
        uris = d.get("redirect_uris")
        if not isinstance(uris, list) or not 1 <= len(uris) <= 5 or not all(isinstance(u, str) and ok_redirect(u)
                                                                              for u in uris):
            return self._send(400, {"error": "invalid_redirect_uri",
                                    "error_description": "redirect_uris must be https addresses"})
        from .assistant_spec import clean_client
        name = clean_client(d.get("client_name")) or urlsplit(uris[0]).hostname or "AI assistant"
        try:
            c = store().register(name, uris)
        except ValueError as e:
            return self._send(400, {"error": "invalid_client_metadata", "error_description": str(e)})
        return self._send(201, {"client_id": c["client_id"], "client_name": c["name"], "redirect_uris": uris,
                                "client_id_issued_at": c["created"], "token_endpoint_auth_method": "none",
                                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})

    def _auth_params(self, q: dict) -> tuple[dict | None, str]:
        g = {k: (v[0] if isinstance(v, list) else v) for k, v in q.items()}
        c = store().client(g.get("client_id"))
        if not c:
            return None, "This assistant is not registered with Lock & Land. Add the connector again."
        if g.get("redirect_uri") not in c["redirect_uris"]:
            return None, "The return address does not match the one the assistant registered."
        if g.get("response_type") != "code" or g.get("code_challenge_method") != "S256" \
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", g.get("code_challenge") or ""):
            return None, "The assistant's sign-in request is missing PKCE (S256)."
        res = g.get("resource") or self.base + "/mcp"
        if res.rstrip("/") != self.base + "/mcp":
            return None, "The assistant asked for a different server."
        g["resource"], g["client"] = self.base + "/mcp", c
        return g, ""

    def _authorize(self, method: str, query: str):
        if method == "POST":
            raw = self._body()
            if raw is None:
                return self._send(413, {"error": "too_large"})
            q = parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
        else:
            q = parse_qs(query, keep_blank_values=True)
        g, why = self._auth_params(q)
        if not g:
            return self._send(400, _page(why, None, {}), "text/html; charset=utf-8", _CSP)
        if method == "GET":
            return self._send(200, _page("", g["client"], g), "text/html; charset=utf-8", _CSP)
        if g.get("decision") == "deny":
            return self._redirect(g["redirect_uri"], {"error": "access_denied", "state": g.get("state")})
        if not known_host(g["redirect_uri"]) and g.get("unknown_ok") != "yes":
            return self._send(200, _page("Tick the box to confirm you started this yourself from that address.",
                                         g["client"], g), "text/html; charset=utf-8", _CSP)
        if not store().check_pair(g.get("pair_code"), g["client"]["client_id"]):
            return self._send(200, _page("That code is wrong or expired. Press Show pairing code in Lock & Land "
                                         "for a new one.", g["client"], g), "text/html; charset=utf-8", _CSP)
        code = store().new_code(g["client"]["client_id"], g["redirect_uri"], g["code_challenge"], g["resource"])
        log.info("assistant link: approved %s", g["client"]["name"])
        from . import audit
        audit.event("assistant link approved", str(g["client"]["name"])[:80])
        return self._redirect(g["redirect_uri"], {"code": code, "state": g.get("state"), "iss": self.base})

    def _redirect(self, uri: str, params: dict):
        q = urlencode({k: v for k, v in params.items() if v})
        self._send(302, None, extra={"Location": uri + ("&" if "?" in uri else "?") + q})

    def _token(self):
        raw = self._body()
        if raw is None:
            return self._send(413, {"error": "invalid_request"})
        g = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        gt = g.get("grant_type")
        if gt == "authorization_code":
            c = store().take_code(g.get("code"))
            if not c or c["client_id"] != g.get("client_id") or c["redirect"] != g.get("redirect_uri") \
                    or not pkce_ok(g.get("code_verifier"), c["challenge"]):
                return self._send(400, {"error": "invalid_grant"})
            return self._send(200, store().issue(c["client_id"], c["resource"]))
        if gt == "refresh_token":
            out = store().refresh(g.get("refresh_token"), g.get("client_id"))
            return self._send(200, out) if out else self._send(400, {"error": "invalid_grant"})
        return self._send(400, {"error": "unsupported_grant_type"})

    # ---- MCP (Streamable HTTP, JSON answers)
    def _mcp(self):
        origin = self.headers.get("Origin")
        if origin and origin.rstrip("/") not in (self.server.base, f"http://127.0.0.1:{self.server.server_address[1]}",
                                                 f"http://localhost:{self.server.server_address[1]}"):
            return self._send(403, {"error": "origin_not_allowed"})   # a web page in a browser, not an assistant
        auth = self.headers.get("Authorization") or ""
        tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        client = (store().check_key(tok) or store().check(tok, self.base + "/mcp")) if tok else None
        if not client:
            return self._send(401, {"error": "invalid_token"}, extra={
                "WWW-Authenticate": f'Bearer resource_metadata="{self.base}/.well-known/oauth-protected-resource"'})
        raw = self._body()
        if raw is None:
            return self._send(413, {"error": "too_large"})
        try:
            msg = json.loads(raw or b"null")
        except ValueError:
            return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        from .mcp_stdio import Server
        srv = Server(_Relay())
        srv.client = client["name"]
        if isinstance(msg, dict) and msg.get("method") == "initialize":
            out = srv.handle(msg)
            if isinstance(out, dict) and "result" in out:
                out["result"]["instructions"] += " Some ChatGPT plans allow only read tools; that is expected."
            return self._send(200, out, extra={"Mcp-Session-Id": _rand.token_urlsafe(16)})
        out = srv.handle(msg) if not isinstance(msg, list) else \
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Batches are not supported"}}
        return self._send(202) if out is None else self._send(200, out)


_CSP = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https:; "
                                  "frame-ancestors 'none'; base-uri 'none'", "X-Frame-Options": "DENY"}


def _page(error: str, client: dict | None, g: dict) -> str:
    """The approval page you see in your browser when you add Lock & Land to ChatGPT or Grok. No scripts."""
    e = html.escape
    hidden = "".join(f'<input type="hidden" name="{k}" value="{e(str(g.get(k) or ""))}">'
                     for k in ("client_id", "redirect_uri", "response_type", "code_challenge",
                               "code_challenge_method", "state", "resource", "scope"))
    form = ""
    if client:
        host = urlsplit(g.get("redirect_uri") or "").hostname or ""
        warn, tick = "", ""
        if not known_host(g.get("redirect_uri") or ""):
            warn = (f'<p class="err"><b>Careful:</b> {e(host)} is not ChatGPT or Grok. The name above was chosen by '
                    'whoever registered it. Only continue if you set this up yourself, for another assistant you '
                    'trust. If someone sent you this link, press Deny.</p>')
            tick = ('<p><label><input type="checkbox" name="unknown_ok" value="yes" required> I started this '
                    f'myself and I trust {e(host)}</label></p>')
        form = (f'<p><b>{e(client["name"])}</b> wants to read your jobs in Lock &amp; Land and propose changes that '
                f'wait for your Confirm. You return to <b>{e(host)}</b> afterwards.</p>{warn}'
                '<p>Open Lock &amp; Land, go to Configuration &gt; AI assistants and press <b>Show pairing code</b>. '
                'Type the 6 digits here.</p>'
                f'<form method="post" action="/authorize">{hidden}{tick}'
                '<input name="pair_code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" '
                'pattern="[0-9]{6}" required autofocus aria-label="Pairing code"> '
                '<button name="decision" value="allow">Allow</button></form>'
                f'<form method="post" action="/authorize">{hidden}<button name="decision" value="deny" '
                'formnovalidate>Deny</button></form>')
    err = f'<p class="err">{e(error)}</p>' if error else ""
    return ("<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport "
            "content='width=device-width,initial-scale=1'><title>Lock &amp; Land: approve an assistant</title><style>"
            "body{font:16px/1.5 system-ui,sans-serif;max-width:34em;margin:2em auto;padding:0 1em;color:#111}"
            "input,button{font:inherit;padding:.5em .8em;margin:.3em 0}input{letter-spacing:.3em;width:7em}"
            ".err{color:#b00020}h1{font-size:1.4em}</style></head><body><h1>Lock &amp; Land</h1>"
            f"{err}{form}</body></html>")


# ---------------- on / off ----------------

_lock = threading.Lock()
_state: dict = {"server": None, "error": None, "port": None, "base": None}


def attach() -> None:
    """At app start: start the link if you turned it on."""
    try:
        apply()
    except Exception as e:
        log.warning("assistant link did not start: %s", e)


def running() -> bool:
    return _state["server"] is not None


def apply() -> dict:
    s = settings()
    with _lock:
        if not s["enabled"]:
            _stop()
            _state["error"] = None
            return status()
        srv = _state["server"]
        if srv is not None and _state["port"] == s["port"]:
            srv.base = s["public_url"]
            return status()
        _stop()
        try:
            srv = _Server(("127.0.0.1", s["port"]), s["public_url"])
        except OSError as e:
            _state["error"] = f"Port {s['port']} is in use ({e.strerror or e})."
            log.warning("assistant link: %s", _state["error"])
            return status()
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5}, name="assistantlink",
                         daemon=True).start()
        _state.update(server=srv, error=None, port=s["port"])
        log.info("assistant link on, 127.0.0.1:%d", s["port"])
    return status()


def _stop() -> None:
    srv = _state["server"]
    if srv is not None:
        srv.shutdown()
        srv.server_close()
        log.info("assistant link off")
    _state.update(server=None, port=None)


def stop() -> None:
    with _lock:
        _stop()


def status() -> dict:
    s = settings()
    st = store()
    return {**s, "running": running(), "error": _state["error"], "local": f"http://127.0.0.1:{s['port']}",
            "mcp_url": (s["public_url"] + "/mcp") if s["public_url"] else "", "clients": st.clients(),
            "pair": st.pair_state(), "key": st.key_state()}
