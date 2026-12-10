"""Configuration > AI assistants, and the routes the lockandland-mcp helper calls (through the app's private pipe).

Switching assistants on, sharing CV facts and connecting Claude Desktop each ask a native Yes/No first (page script
can't click those). Proposals from assistants wait here until you press Confirm or Discard."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from .. import assistant as A
from .. import assistant_clients as clients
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
    client = request.headers.get("x-lockandland-client") or ""
    try:
        return {"result": A.call(name, body.get("args") if isinstance(body, dict) else None, client)}
    except A.ToolError as e:
        return {"error": str(e)}


@router.get("/api/assistant")
def state() -> dict:
    return {"settings": A.settings(), "claude": clients.status(), "proposals": A.proposals(),
            "recent": A.proposals("confirmed", 5) + A.proposals("failed", 5), "calls": A.recent_calls()}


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
