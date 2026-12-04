"""Report a problem page and API (/report). Same guards as the Configuration page: only this app may call it.

The page sends the form once to /api/report/preview, which builds the report (device info, redacted logs, checked
screenshots) and keeps it in memory; the user reads exactly that text, then /api/report/send sends that same report,
so nothing is collected again between preview and send."""
from __future__ import annotations

import logging
import threading

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import HTMLResponse

from .. import feedback
from ..config import load_config
from ..i18n import t as tr
from .connections import local_only

log = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(local_only)])
_built: dict[str, dict] = {}  # report id -> report, until it is sent (a few at most)
_lock = threading.Lock()


def _connected_email(cfg: dict, wait: float = 2.0) -> str:
    """The user's own mailbox, if it is connected and working (offered as the reply address).
    Checking the mailbox can mean a sign-in refresh over the network (a minute or more when offline), and the page
    waited for it on "Loading…". Wait a moment at most: the check carries on in the background for next time."""
    email = ((cfg.get("profile") or {}).get("email") or "").strip()
    if not email:
        return ""
    out: dict = {}

    def check():
        try:
            from ..connections import gmail_state
            out["state"] = gmail_state(cfg).get("state")
        except Exception:
            out["state"] = None
    t = threading.Thread(target=check, name="report-mailbox", daemon=True)
    t.start()
    t.join(wait)
    return email if out.get("state") in ("ok", "expiring") else ""


def _report(report_id: str) -> dict:
    with _lock:
        r = _built.get(str(report_id or ""))
    if r is None:
        raise HTTPException(404, tr("Preview the report again, then send it."))
    return r


@router.get("/report", response_class=HTMLResponse)
def page() -> str:
    from .pages import render
    return render("report.html")


@router.get("/api/report")
def status() -> dict:
    cfg = load_config()
    s = feedback.settings(cfg)
    if feedback.waiting() and s["endpoint"]:
        threading.Thread(target=feedback.retry_outbox, args=(cfg,), daemon=True).start()
    return {"ready": s["ready"], "direct": bool(s["endpoint"]), "address": s["address"],
            "waiting": feedback.waiting(), "connected_email": _connected_email(cfg),
            "max_images": feedback.MAX_IMAGES, "max_mb": feedback.MAX_IMAGES_BYTES // (1024 * 1024)}


@router.post("/api/report/preview")
def preview(form: dict = Body(...)) -> dict:
    try:
        report = feedback.build(form, load_config())
    except feedback.ReportError as e:
        raise HTTPException(400, tr(str(e)))
    with _lock:
        while len(_built) >= 5:
            _built.pop(next(iter(_built)))
        _built[report["id"]] = report
    return feedback.preview(report)


@router.post("/api/report/send")
def send(body: dict = Body(...)) -> dict:
    report = _report(body.get("id"))
    try:
        out = feedback.send(report, load_config())
    except HTTPException:
        raise
    except Exception as e:  # a bare 500 left the page's message empty
        log.exception("report send failed")
        raise HTTPException(500, tr("Sending failed ({error}). Try again, or use Send with my email app.",
                                    error=type(e).__name__))
    if out["route"] in ("direct", "email"):
        with _lock:
            _built.pop(report["id"], None)
    return out


@router.post("/api/report/mail-app")
def mail_app(body: dict = Body(...)) -> dict:
    report = _report(body.get("id"))
    s = feedback.settings(load_config())
    if not s["address"]:
        raise HTTPException(400, tr("Reporting isn't set up in this version of the app yet."))
    try:
        out = feedback.save_for_mail_app(report, s["address"])
    except OSError as e:
        raise HTTPException(500, tr("Couldn't save the report file: {error}", error=type(e).__name__))
    feedback.discard(report["id"])  # the user sends it by hand now: don't also send it later from the outbox
    return out
