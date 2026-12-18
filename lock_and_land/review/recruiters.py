"""Recruiters tab: emails the local AI marked as from a recruiter, each with its drafted reply.

The app never sends these replies. You read the draft, copy it, and answer from Gmail (or LinkedIn) yourself, then
mark it answered. Email text comes from outside, so the page shows it as plain text only."""
from __future__ import annotations

import logging
import re
import threading

from fastapi import APIRouter, Depends, HTTPException

from ..config import load_config
from ..db import DB
from ..i18n import t as tr
from .connections import local_only

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(local_only)])

SHOWN = ("new", "drafted", "answered")    # "ignored" emails are not recruiters (or you set them aside)
_redrafting: set[int] = set()
_lock = threading.Lock()


def _db() -> DB:
    return DB.shared()


def _safe_url(u) -> str:
    from .app import safe_url
    return safe_url(u)


def gmail_url(thread_id: str | None) -> str:
    """The email's thread in Gmail on the web. The Gmail API gives the thread id in hex; IMAP gives it in decimal."""
    t = str(thread_id or "").strip()
    if not t:
        return ""
    if t.isdigit():
        t = format(int(t), "x")
    if not re.fullmatch(r"[0-9a-f]{8,20}", t):
        return ""
    return f"https://mail.google.com/mail/u/0/#all/{t}"


def row(m) -> dict:
    m = dict(m)
    linkedin = m.get("channel") == "linkedin"
    return {"id": m["id"], "sender": m.get("sender_name") or m.get("sender_email") or "", "email": m.get("sender_email") or "",
            "subject": m.get("subject") or "", "received": (m.get("received_at") or "")[:10], "fit": m.get("fit") or "",
            "status": m.get("status"), "draft": m.get("draft_reply") or "", "issues": m.get("issues") or "",
            "body": (m.get("body") or "")[:3000], "channel": m.get("channel"),
            "open_url": _safe_url(m.get("link")) if linkedin else gmail_url(m.get("thread_id")),
            "redrafting": m["id"] in _redrafting}


def open_count(db: DB) -> int:
    """Recruiter emails not answered yet (the number on the tab)."""
    try:
        return db.conn.execute("SELECT count(*) FROM recruiter_msgs WHERE is_recruiter=1 "
                               "AND status IN ('new','drafted')").fetchone()[0]
    except Exception:
        return 0


def _msg(db: DB, msg_id: int):
    m = db.msg(msg_id) if -2**63 <= msg_id < 2**63 else None
    if not m or m["is_recruiter"] != 1:
        raise HTTPException(404, tr("No such recruiter email."))
    return m


@router.get("/api/recruiters")
def listing() -> dict:
    db = _db()
    rows = db.conn.execute(
        f"SELECT * FROM recruiter_msgs WHERE is_recruiter=1 AND status IN ({','.join('?' * len(SHOWN))}) "
        "ORDER BY status='answered', received_at DESC, id DESC", SHOWN).fetchall()
    cfg = load_config()
    return {"messages": [row(m) for m in rows], "open": open_count(db),
            "enabled": bool((cfg.get("recruiters") or {}).get("enabled"))}


@router.post("/api/recruiters/{msg_id}/answered")
def answered(msg_id: int) -> dict:
    db = _db()
    m = _msg(db, msg_id)
    if m["status"] == "answered":   # pressed again: back to the list of emails to answer
        db.update_msg(msg_id, status="drafted")
        return {"done": tr("Moved back to emails to answer.")}
    db.update_msg(msg_id, status="answered")
    return {"done": tr("Marked as answered.")}


@router.post("/api/recruiters/{msg_id}/ignore")
def ignore(msg_id: int) -> dict:
    db = _db()
    _msg(db, msg_id)
    db.update_msg(msg_id, status="ignored")
    return {"done": tr("Removed from the list.")}


@router.post("/api/recruiters/{msg_id}/redraft")
def redraft(msg_id: int) -> dict:
    """Ask the local AI for a new reply, in the background (under a minute)."""
    db = _db()
    _msg(db, msg_id)
    with _lock:
        if msg_id in _redrafting:
            raise HTTPException(409, tr("A new reply is already being written."))
        _redrafting.add(msg_id)

    def run():
        try:
            from .. import recruiters
            d = _db()   # this thread's own connection
            recruiters.redraft(d, load_config(), d.msg(msg_id))
        except Exception as e:
            log.warning("recruiter redraft %s failed: %s", msg_id, e)
        finally:
            with _lock:
                _redrafting.discard(msg_id)
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        with _lock:
            _redrafting.discard(msg_id)
        raise
    return {"done": tr("Writing a new reply (under a minute).")}
