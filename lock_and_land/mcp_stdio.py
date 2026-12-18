"""lock-and-land-mcp: the small helper Claude Desktop (or another MCP client) starts to talk to Lock & Land.

It speaks MCP (JSON-RPC 2.0, one message per line) on stdin/stdout and passes each tool call to the running
Lock & Land over the same private pipe the app window uses (desktop/ipc.py). It opens no network port, holds no data
and reaches only Lock & Land's /api/assistant/tools/... routes: what a tool may read or change is decided by the app
(assistant.py), not here.

Written without the MCP SDK on purpose: the stdio part of the protocol is small, and a helper with no extra
dependencies stays small, starts fast and has nothing new to keep patched.
"""
from __future__ import annotations

import base64
import json
import logging
import sys
from typing import Any

from . import __version__
from . import assistant_spec as spec
from .errors import one_line

log = logging.getLogger("lock_and_land.mcp")

# Newest first. A client asking for one of these gets it; any other gets the newest.
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 2 * 1024 * 1024
NOT_RUNNING = ("Lock & Land isn't running on this computer. Start it (it lives in the tray, or the menu bar on a "
               "Mac) and ask again.")


class Relay:
    """Sends tool calls to the app. Replaced by a fake in tests."""

    def __init__(self):
        from .config import DATA
        self.data = DATA

    def tools(self) -> list[dict] | None:
        r = self._http("GET", "/api/assistant/tools", None, "")
        return r.get("tools") if isinstance(r, dict) else None

    def call(self, name: str, args: Any, client: str) -> dict:
        return self._http("POST", f"/api/assistant/tools/{name}", {"args": args}, client)

    def _http(self, method: str, path: str, body: Any, client: str) -> dict:
        from .desktop import ipc
        raw = json.dumps(body).encode() if body is not None else b""
        try:
            r = ipc.call(self.data, {"op": "http", "method": method, "path": path,
                                     "headers": {"Content-Type": "application/json", "X-Lock-And-Land-Client": client},
                                     "body": base64.b64encode(raw).decode()}, timeout=120)
        except ipc.NoAnswer:
            return {"error": "Lock & Land took too long to answer. Try again in a moment."}
        except (ConnectionError, OSError):
            return {"error": NOT_RUNNING}
        if not r.get("ok"):
            return {"error": "Lock & Land could not answer that."}
        try:
            out = json.loads(base64.b64decode(r.get("body") or "") or b"{}")
        except ValueError:
            out = {}
        if r.get("status") != 200:
            return {"error": str(out.get("detail") or f"Lock & Land refused it (HTTP {r.get('status')}).")}
        return out


class Server:
    def __init__(self, relay=None):
        self.relay = relay or Relay()
        self.client = ""

    def handle(self, msg: Any) -> dict | None:
        """One JSON-RPC message in, its answer out (None for a notification)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _err(None, -32600, "Invalid request")
        mid, method = msg.get("id"), msg.get("method")
        if "id" not in msg:   # a notification (initialized, cancelled): nothing to answer
            return None
        if not isinstance(method, str):
            return _err(mid, -32600, "Invalid request")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        try:
            if method == "initialize":
                return _ok(mid, self.initialize(params))
            if method == "ping":
                return _ok(mid, {})
            if method == "tools/list":
                return _ok(mid, {"tools": self.relay.tools() or spec.mcp_tools(profile_facts=False)})
            if method == "tools/call":
                return _ok(mid, self.tools_call(params))
            if method in ("resources/list", "prompts/list"):
                return _ok(mid, {method.split("/")[0]: []})
            if method == "resources/templates/list":
                return _ok(mid, {"resourceTemplates": []})
        except Exception as e:   # never crash the helper: Claude would show the server as failed
            log.exception("mcp %s failed", one_line(str(method)[:60]))
            return _err(mid, -32603, f"Internal error ({type(e).__name__})")
        return _err(mid, -32601, f"Method not found: {method[:60]}")

    def initialize(self, params: dict) -> dict:
        info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
        self.client = spec.clean_client(info.get("name")) or "MCP client"
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": spec.SERVER_NAME, "title": spec.SERVER_TITLE, "version": __version__},
                "instructions": spec.INSTRUCTIONS}

    def tools_call(self, params: dict) -> dict:
        name = params.get("name")
        if not isinstance(name, str) or name not in spec.BY_NAME:
            return _tool_error(f"Lock & Land has no tool named {str(name)[:40]!r}.")
        out = self.relay.call(name, params.get("arguments") or {}, self.client)
        if "error" in out:
            return _tool_error(str(out["error"]))
        result = out.get("result", out)
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1)}],
                "isError": False}


def _ok(mid, result) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _tool_error(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def serve(stdin, stdout, server: Server | None = None) -> int:
    server = server or Server()
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            return 0
        if len(line) > MAX_LINE:   # skip the rest of an oversized line
            while line and not line.endswith(b"\n"):
                line = stdin.readline(MAX_LINE + 1)
            reply = _err(None, -32600, "Message too large")
        elif not line.strip():
            continue
        else:
            try:
                msg = json.loads(line)
            except ValueError:
                reply = _err(None, -32700, "Parse error")
            else:
                reply = server.handle(msg) if not isinstance(msg, list) else _err(None, -32600, "Batches are not supported")
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            stdout.flush()


def main() -> int:
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr   # a stray print() must never land in the protocol stream
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="lock-and-land-mcp: %(message)s")
    try:
        return serve(stdin, stdout)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
