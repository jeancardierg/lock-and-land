"""Configuration > AI assistants, and the routes the lock-and-land-mcp helper calls (through the app's private pipe).

Switching assistants on, sharing CV facts and connecting Claude Desktop each ask a native Yes/No first (page script
can't click those). Proposals from assistants wait here until you press Confirm or Discard.

The remote part (ChatGPT, Grok) is assistant_link.py: turning it on and making an access key ask a native Yes/No too;
the pairing code and the key are only ever shown here, in the app's own window."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from .. import assistant as A
from .. import assistant_clients as clients
from .. import assistant_link as link
from .. import assistant_spec as spec
from ..i18n import t as tr
from .connections import local_only

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(local_only)])


@router.get("/api/assistant/tools")
def tools() -> dict:
    return {"tools": spec.mcp_tools(profile_facts=A.settings()["profile_facts"])}


@router.post("/api/assistant/tools/{name}")
def tool_call(name: str, request: Request, body: dict = Body(default={})) -> dict:
    """One tool call from an assistant. A refusal comes back as {"error": ...} so the assistant can show it."""
    client = request.headers.get("x-lock-and-land-client") or ""
    try:
        return {"result": A.call(name, body.get("args") if isinstance(body, dict) else None, client)}
    except A.ToolError as e:
        return {"error": e.text}


@router.get("/api/assistant")
def state() -> dict:
    return {"settings": A.settings(), "claude": clients.status(), "proposals": A.proposals(),
            "recent": A.proposals("confirmed", 5) + A.proposals("failed", 5), "calls": A.recent_calls(), "remote": link.status()}


@router.post("/api/assistant/settings")
def save(body: dict = Body(...)) -> dict:
    from ..desktop.confirm import require
    cur = A.settings()
    on, facts = body.get("enabled"), body.get("profile_facts")
    if on is not None and not isinstance(on, bool) or facts is not None and not isinstance(facts, bool):
        raise HTTPException(400, tr("enabled and profile_facts must be true or false"))
    if on and not cur["enabled"]:
        require("Let AI assistants read your jobs in Lock & Land?",
                "What they read is sent to the assistant's company (Anthropic for Claude). Changes they ask for "
                "wait for you to confirm.")
    if facts and not cur["profile_facts"]:
        require("Share your CV facts with AI assistants?",
                "Your checked experience and achievements are sent to the assistant when it asks for them.")
    return {"settings": A.set_settings(on, facts), "done": tr("Saved.")}


@router.post("/api/assistant/claude/connect")
def claude_connect() -> dict:
    from ..desktop.confirm import require
    require("Connect Claude Desktop to Lock & Land?",
            "Claude Desktop's settings file gets a 'lock-and-land' entry (a copy of the file is kept). Claude can "
            "then read your jobs; changes it asks for wait for you to confirm.")
    try:
        out = clients.connect()
    except clients.ConfigProblem as e:
        raise HTTPException(409, str(e))
    except OSError as e:
        raise HTTPException(500, tr("Could not change Claude Desktop's settings: {error}", error=e))
    A.set_settings(enabled=True)
    return {**out, "done": tr("Connected. Quit Claude Desktop completely and open it again to use Lock & Land.")}


@router.post("/api/assistant/claude/disconnect")
def claude_disconnect() -> dict:
    try:
        out = clients.disconnect()
    except clients.ConfigProblem as e:
        raise HTTPException(409, str(e))
    return {**out, "done": tr("Disconnected. Restart Claude Desktop to finish.")}


@router.post("/api/assistant/proposals/{pid}/{what}")
def decide(pid: int, what: str) -> dict:
    if what not in ("confirm", "discard"):
        raise HTTPException(404, "Not found")
    try:
        return A.decide(pid, what == "confirm")
    except A.ToolError as e:
        raise HTTPException(409, str(e))


@router.post("/api/assistant/remote")
def remote_save(body: dict = Body(...)) -> dict:
    """Turn the link for ChatGPT and Grok on or off, and set the public https address your tunnel gives."""
    from ..desktop.confirm import require
    on, url = body.get("enabled"), body.get("public_url")
    if on is not None and not isinstance(on, bool) or url is not None and not isinstance(url, str):
        raise HTTPException(400, tr("enabled must be true or false and public_url text"))
    if url is not None and url.strip() and not link.clean_public_url(url):
        raise HTTPException(400, tr("The address must look like https://name.trycloudflare.com (https, no path)."))
    if on and not link.settings()["enabled"]:
        require("Let ChatGPT and Grok reach Lock & Land?",
                "Lock & Land listens on this computer only; a tunnel you run makes it reachable from the internet. "
                "Each assistant must be approved with a pairing code shown here. What they read is sent to their "
                "company (OpenAI or xAI).")
        A.set_settings(enabled=True)
    return {"remote": link.save_settings(on, url), "done": tr("Saved.")}


@router.post("/api/assistant/remote/pair")
def remote_pair() -> dict:
    if not link.settings()["enabled"]:
        raise HTTPException(409, tr("Turn on the link for ChatGPT and Grok first."))
    link.store().new_pair()
    return {"remote": link.status()}


@router.post("/api/assistant/remote/key")
def remote_key() -> dict:
    """A new access key, for assistants that take a key instead of signing in. Shown once."""
    from ..desktop.confirm import require
    if not link.settings()["enabled"]:
        raise HTTPException(409, tr("Turn on the link for ChatGPT and Grok first."))
    require("Make a new access key?",
            "Anyone with this key and your public address can read your jobs. An older key stops working.")
    return {"key": link.store().new_key(), "remote": link.status()}


@router.post("/api/assistant/remote/disconnect")
def remote_disconnect() -> dict:
    link.store().disconnect_all()
    return {"remote": link.status(), "done": tr("Every assistant is disconnected. Add them again to reconnect.")}
