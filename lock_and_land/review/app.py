"""Review gateway: one card per job, three keys. A = approve and apply, E = edit, R = reject.

No server and no port: the app window calls these routes in-process over a private pipe (desktop/ipc.py).
Web applications are always done by hand: "Approve & apply" copies the letter and screening answers and opens the
ad in your normal browser (the app never fills forms: bot protection blocks automation). You then press 'I applied'.
Email applications keep v0.2's safe path: exact recipient shown, second confirmation, CV PDF checked.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .. import accounts, company_links, employer_kind, fit, gmail, grounding, listing, master, sqldb
from ..config import attachment_problem, cv_attachment, load_config
from ..db import DB
from ..textcheck import is_email
from ..sources.base import iso_date
from ..routing import route
from ..i18n import lang as tr_lang
from ..i18n import t as tr
from ..i18n import ai_text
from ..i18n.display import tx, tx_checks, tx_list
from ..states import TRACK_STAGES, IllegalTransition

log = logging.getLogger(__name__)
app = FastAPI(title="Lock & Land", docs_url=None, redoc_url=None)
from . import fields  # noqa: E402
from .connections import router as _connections  # noqa: E402

app.include_router(_connections)
from .report import router as _report  # noqa: E402

app.include_router(_report)
from .recruiters import router as _recruiters  # noqa: E402

app.include_router(_recruiters)
from .assistant import router as _assistant  # noqa: E402

app.include_router(_assistant)


@app.middleware("http")
async def _same_origin_only(request, call_next):
    """Defence in depth: the routes are never on a network port, but if they were ever served, a web page in your
    browser still couldn't approve, reject or read jobs (cross-site writes and DNS-rebinding reads are refused).
    The app window calls the routes in-process with no Origin header and a local Host, so it is unaffected."""
    from fastapi.responses import JSONResponse
    from urllib.parse import urlsplit
    host = (request.headers.get("host") or "").lower()
    name = host.rsplit(":", 1)[0].strip("[]") if not host.startswith("[") or "]:" in host else host.strip("[]")
    allowed = {"127.0.0.1", "::1", "localhost", "testserver"}
    if name not in allowed:
        return JSONResponse({"detail": "Bad Host header"}, status_code=403)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
        o = urlsplit(origin)
        if origin == "null" or (o.netloc or "").lower() != host:
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


@app.exception_handler(sqldb.OperationalError)
async def _db_busy(request, exc):
    """A write that waited the full busy timeout. Say so plainly (nothing was saved) instead of a bare error."""
    from fastapi.responses import JSONResponse
    log.error("%s %s: %s", request.method, request.url.path, exc)
    if "locked" in str(exc) or "busy" in str(exc):
        return JSONResponse({"detail": "The database was busy with background work, so this was not saved. "
                                       "Try again in a few seconds."}, status_code=503)
    return JSONResponse({"detail": f"Database error: {exc}"}, status_code=500)


HERE = Path(__file__).parent
REJECT_REASONS = ["wrong role", "location", "salary or level", "company", "other"]


def _db() -> DB:
    return DB.shared()


def workers_alive() -> bool:
    """The workers write data/workers.heartbeat every 5 s."""
    import time
    from ..config import DATA
    hb = DATA / "workers.heartbeat"
    try:
        return time.time() - float(hb.read_text().strip() or 0) < 30
    except (OSError, ValueError):
        return False


def safe_url(u) -> str:
    """Job links come from outside (boards, feeds, ads, HN comments, the extractor). Only http(s) links reach the
    page, so a `javascript:` or `data:` link in an ad can't run code inside the app window."""
    u = str(u or "").strip()
    return u if re.match(r"(?i)^https?://[^\s]+$", u) else ""


def _one_line(s, n: int = 120) -> str:
    """Text from an ad shown in a native dialog: one line, short, so an ad can't write its own instructions there."""
    return re.sub(r"\s+", " ", str(s or ""))[:n]


def _j(s) -> dict | list:
    try:
        return json.loads(s or "null") or {}
    except (json.JSONDecodeError, TypeError):
        return {}


def handoff_text(letter: str, answers) -> str:
    """What 'Approve & apply' puts on the clipboard: the letter, then any screening answers to paste."""
    rows = [a for a in (answers or []) if isinstance(a, dict) and (a.get("answer") or "").strip()]
    if not rows:
        return letter
    qa = "\n\n".join(f"{a.get('question', '').strip()}\n{a['answer'].strip()}" for a in rows)
    return f"{letter}\n\n---\nScreening answers\n\n{qa}"


def card(db: DB, job, cfg: dict) -> dict:
    app_row = db.application(job["id"])
    notes = _j(job["notes"]) or {}
    detail = _j(job["score_reasons"]) or {}
    detail = _voiced(detail)
    facts = master.get().by_id if master.exists() else {}
    letter_json = _j(app_row["letter_json"]) if app_row else {}
    sentences = []
    for k in ("p1", "p2", "p3"):
        for s in (letter_json or {}).get(k, []):
            sentences.append({**s, "facts": [facts[f].text for f in s.get("fact_ids", []) if f in facts]})
    validation = _j(app_row["validation_json"]) if app_row else {}
    retrieval = _j(app_row["retrieval_json"]) if app_row else {}
    # AI-written notes in the app's language (translated by the local AI in the background, cached per language)
    gaps = (retrieval or {}).get("gaps", [])
    v = validation if isinstance(validation, dict) else {}
    ai_notes = [*detail.get("reasons", []), *detail.get("red_flags", []), *gaps,
                *ai_text.doubts(v.get("hard")), *ai_text.doubts(v.get("soft"))]
    shown, translating = ai_text.localize(db, ai_notes)
    if v:
        validation = {**v, "hard": ai_text.swap_doubts(v.get("hard"), shown), "soft": ai_text.swap_doubts(v.get("soft"), shown)}
    variant = notes.get("cv_variant", "main")
    tcv = tailored(notes)
    from ..tailored_cv import blocked
    use_tailored = bool(tcv) and not blocked(tcv) and \
        notes.get("cv_choice", "tailored" if _attach_tailored(cfg) else "standard") == "tailored"
    att = Path(tcv["pdf"]) if use_tailored else cv_attachment(cfg, variant)
    r = route(job)
    out = {
        "id": job["id"], "title": job["title"], "company": job["company"], "location": job["location"],
        "remote": bool(job["remote"]), "score": job["score"], "coverage": job["embed_score"], "state": job["state"],
        "source": job["source"], "ats": job["ats"], "route": r, "url": safe_url(job["apply_url"] or job["url"]),
        "letter": (app_row["letter_text"] if app_row else None) or job["cover_letter"] or "",
        "subject": (app_row["subject"] if app_row else None) or notes.get("email_subject") or "",
        "sentences": sentences, "validation": tx_checks(validation), "gaps": [shown.get(g, g) for g in gaps],
        "reasons": [shown.get(x, x) for x in detail.get("reasons", [])],
        "red_flags": [shown.get(x, x) for x in detail.get("red_flags", [])], "translating": translating,
        "answers": _j(app_row["answers_json"]) if app_row else [], "edited": bool(app_row and app_row["edited_by_jean"]),
        "attachment": att.name, "attachment_problem": attachment_problem(att), "cv_variant": variant,
        "application_id": app_row["id"] if app_row else None,
        "attachment_path": str(att), "attachment_kind": "tailored" if use_tailored else "standard",
        "tailored_cv": _cv_card(tcv), "tailored_cv_error": notes.get("tailored_cv_error"),
        "tailored_cv_blocked": blocked(tcv),
        "review_links": company_links.links(job["company"], job["location"], cfg), "review_name": company_links.clean_name(job["company"]),
        "kinds": _kinds(job),
        "listing": listing.shown(job, tr),
    }
    if r == "email":
        try:
            out["recipient"] = gmail.single_recipient(job["apply_email"])
        except gmail.SendBlocked as e:
            out["recipient_problem"] = e.text
    return out


def tailored(notes: dict) -> dict | None:
    """The job's tailored CV from its notes, if its PDF is still on disk."""
    t = (notes or {}).get("tailored_cv")
    if isinstance(t, dict) and t.get("pdf") and Path(t["pdf"]).exists():
        return t
    return None


def _attach_tailored(cfg: dict) -> bool:
    from ..tailored_cv import _ccfg
    return bool(_ccfg(cfg)["attach"])


def _cv_card(t: dict | None) -> dict | None:
    if not t:
        return None
    cv = t.get("cv") or {}
    return {"pdf_name": Path(t["pdf"]).name, "lang": t.get("lang"), "summary_source": t.get("summary_source"),
            "keywords": t.get("keywords") or {}, "checks": tx_checks(t.get("checks") or {}), "notes": tx_list(t.get("notes")),
            "headline": cv.get("headline", ""), "summary": cv.get("summary", []), "skills": cv.get("skills", []),
            "roles": cv.get("roles", [])}


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    from .pages import render
    return render("index.html")


@app.get("/api/health")
def health() -> dict:
    import os
    return {"ok": True, "desktop": os.environ.get("LOCK_AND_LAND_DESKTOP") == "1"}


@app.get("/api/queue")
def queue(open: int | None = None) -> dict:
    """The review and waiting lists. The page shows one letter at a time, so only that card comes in full (the one
    you have open, else the first); the others are a short entry and the page fetches /api/jobs/{id}/card when you
    move to them. Full cards are several KB each and this list reloads after every button press."""
    cfg, db = load_config(), _db()
    rows = db.in_state("needs_review", listed=True)  # an ad taken down leaves To review; its letter is kept
    show = open if any(j["id"] == open for j in rows) else (rows[0]["id"] if rows else None)
    review = [card(db, j, cfg) if j["id"] == show else
              {"id": j["id"], "title": j["title"], "company": j["company"], "location": j["location"]} for j in rows]
    waiting = [card(db, j, cfg) for j in db.in_state("awaiting_click", "needs_human", "approved", "submitting",
                                                       order="updated_at", listed=True)]
    counts = dict(db.conn.execute("SELECT state, count(*) FROM jobs GROUP BY state").fetchall())
    prof = master.get() if master.exists() else None
    return {"review": review, "waiting": waiting, "counts": counts, "submitted_today": db.submitted_today(),
            "daily_cap": cfg.get("limits", {}).get("submissions_per_day", 15), "reasons": REJECT_REASONS,
            "reason_labels": [tr(r) for r in REJECT_REASONS],
            "profile_approved": bool(prof and prof.approved),
            "profile_missing": prof is None, "workers_alive": workers_alive(),
            "review_links_ui": company_links.ui(cfg), "recruiters_open": _recruiters_open(db)}


@app.get("/api/header")
def header_stats() -> dict:
    """The header's stats line for pages other than the review page (QA R1): counts only, no cards."""
    cfg, db = load_config(), _db()
    prof = master.get() if master.exists() else None
    return {"review_n": len(db.in_state("needs_review", listed=True)),
            "waiting_n": len(db.in_state("awaiting_click", "needs_human", "approved", "submitting", listed=True)),
            "submitted_today": db.submitted_today(),
            "daily_cap": cfg.get("limits", {}).get("submissions_per_day", 15),
            "profile_approved": bool(prof and prof.approved), "profile_missing": prof is None,
            "workers_alive": workers_alive(), "recruiters_open": _recruiters_open(db)}


def _recruiters_open(db: DB) -> int:
    from .recruiters import open_count
    return open_count(db)


# friendly names for the All jobs list
STAGE = {"queued": "new", "extracted": "new", "scored": "scored", "generated": "writing letter",
         "needs_review": "letter ready", "approved": "apply now", "submitting": "apply now",
         "awaiting_click": "apply now", "needs_human": "apply now", "submitted": "applied",
         "filtered": "filtered out", "relocation": "relocation", "rejected": "skipped", "failed": "error"}


def doubted_sentences(validation: dict) -> int:
    """How many sentences the second-opinion checker doubts (still in the letter)."""
    import re as _re
    return sum(1 for x in (validation or {}).get("soft") or []
               if isinstance(x, str) and _re.search(r"checker doubts it|el verificador lo duda", x))


def _voiced(d: dict) -> dict:
    """Stored AI notes say "you", never "the candidate" (QA T9; also for jobs scored before the fix)."""
    from ..scoring import sort_notes, you_voice
    if isinstance(d, dict):
        for k in ("reasons", "red_flags"):
            if isinstance(d.get(k), list):
                d[k] = [you_voice(x) for x in d[k]]
        if isinstance(d.get("reasons"), list):  # drawbacks filed as reasons go under red flags (RC2 Q3, stored too)
            d["reasons"], d["red_flags"] = sort_notes(d["reasons"], d.get("red_flags") or [])
    return d


def list_row(j, cfg: dict, shown: dict | None = None, failed_why: dict | None = None) -> dict:
    job = dict(j)
    detail = _j(job.get("score_reasons")) or {}
    detail = _voiced(detail)
    facts = (_j(job.get("facts_json")) or {}).get("job_facts")
    jf = None
    if facts:
        try:
            from ..schemas import JobFacts
            jf = JobFacts.model_validate(facts)
        except Exception:
            jf = None
    a = fit.assess(jf, job, cfg)
    why = detail.get("excluded") or detail.get("relocation") or ""
    if not why and job["state"] in ("filtered", "rejected", "failed"):
        why = (job.get("notes") or "")[:200] if not str(job.get("notes") or "").startswith("{") else ""
    if not why and job["state"] == "failed":  # notes hold data there: the reason is on the move to 'failed'
        why = ((failed_why or {}).get(job["id"]) or "")[:200]
    return {
        "id": job["id"], "title": job["title"], "company": job["company"] or "", "location": job["location"] or "",
        "mode": a["mode"], "salary": a["salary"], "fit": tx(a["label"]), "score": job["score"],
        "coverage": job.get("embed_score"), "state": job["state"], "stage": tr(STAGE.get(job["state"], job["state"])),
        "source": job["source"], "url": safe_url(job.get("apply_url") or job["url"]), "posted": iso_date(job["posted_at"])[:10],
        "fetched": (job["fetched_at"] or "")[:10], "why": tx(why),
        "reasons": [(shown or {}).get(x, x) for x in detail.get("reasons", [])[:4]],
        "red_flags": [(shown or {}).get(x, x) for x in detail.get("red_flags", [])[:4]],
        "gaps": [(shown or {}).get(x, x) for x in detail.get("gaps", [])[:6]],
        "snippet": re.sub(r"\s+", " ", job.get("description") or "")[:600],
        "review_links": company_links.links(job["company"], job["location"], cfg), "review_name": company_links.clean_name(job["company"]),
        "kinds": _kinds(job),
        "listing": listing.shown(job, tr),
        "km": _km_from_home(job["location"], cfg),
    }


def _home_point(cfg: dict) -> tuple[float, float] | None:
    g = (cfg.get("rules") or {}).get("home_geo") or {}
    try:
        return float(g["lat"]), float(g["lon"])
    except (KeyError, TypeError, ValueError):
        return None


def _km_from_home(location: str | None, cfg: dict) -> float | None:
    """km from your home (Job criteria map) to the town the ad names, for the Distance filter. None: no home on
    the map, or a place the shipped town list doesn't know ("Remote", "Spain")."""
    home = _home_point(cfg)
    if not home or not location:
        return None
    from .. import towns
    try:
        return towns.distance(location, home)
    except towns.TownsUnavailable:
        return None


def _kinds(job: dict) -> list[dict]:
    """Who hires you / how, as badges: [{"tag", "why"}], why in the app's language. Only tags already worked out
    (the background tags older jobs), so the list never runs the detector for every job on every refresh."""
    job = job if isinstance(job, dict) else dict(job)
    return [{**k, "why": tx(k["why"])} for k in employer_kind.shown(employer_kind.stored_kind(job))]


@app.get("/api/jobs/{job_id}/card")
def one_card(job_id: int) -> dict:
    """One letter card, so 'Review the letter' can show it without rebuilding the whole queue."""
    db = _db()
    return card(db, _job(db, job_id), load_config())


@app.get("/api/jobs")
def all_jobs(request: Request) -> Response:
    """Every job, compact, for the All jobs list. Filtering and sorting happen in the page.
    The page asks again every 30 s: with an ETag, an unchanged list is answered "304 Not Modified" with no body
    instead of sending every job again."""
    fp = _jobs_fingerprint()
    c = _JOBS_CACHE
    if fp is not None and c.get("fp") == fp:  # nothing changed: no rebuilding 2,000 rows (1.5 s) every 30 s (QA S20)
        body, tag = c["body"], c["tag"]
    else:
        body = JSONResponse(jsonable_encoder(_all_jobs())).body
        tag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
        _JOBS_CACHE.clear()
        _JOBS_CACHE.update(fp=fp, body=body, tag=tag)
    if tag in [x.strip() for x in (request.headers.get("if-none-match") or "").split(",")]:
        return Response(status_code=304, headers={"ETag": tag, "Cache-Control": "no-cache"})
    return Response(body, media_type="application/json", headers={"ETag": tag, "Cache-Control": "no-cache"})


_JOBS_CACHE: dict = {}


def _jobs_fingerprint():
    """A cheap summary of everything the All jobs list is built from (one pass in SQLite, a few ms): when it is the
    same, the list is the same. None (no cache) if it can't be worked out."""
    try:
        import json as _json
        db, cfg = _db(), load_config()
        cols = {r[1] for r in db.conn.execute("PRAGMA table_info(jobs)")}
        parts = ["count(*)", "max(id)", "max(updated_at)", "total(COALESCE(score, -1))"]
        parts += [f"total(length({c}))" for c in ("score_reasons", "kind_json", "listing_json", "state", "status",
                                                    "facts_json", "notes", "company", "title") if c in cols]
        parts += [f"max({c})" for c in ("last_seen_at",) if c in cols]
        row = tuple(db.conn.execute(f"SELECT {', '.join(parts)} FROM jobs").fetchone())
        ev = db.conn.execute("SELECT max(id) FROM job_events").fetchone()[0]
        try:
            trn = db.conn.execute("SELECT count(*) FROM ai_text_lang").fetchone()[0]
        except Exception:
            trn = None
        return hashlib.sha256(_json.dumps([row, ev, trn, tr_lang(), cfg], sort_keys=True, default=str)
                              .encode()).hexdigest()
    except Exception as e:
        log.debug("jobs fingerprint: %s", e)
        return None


def _all_jobs() -> dict:
    cfg, db = load_config(), _db()
    rows = db.conn.execute("SELECT * FROM jobs ORDER BY COALESCE(score, -1) DESC, posted_at DESC").fetchall()
    p = fit.prefs(cfg)
    notes = []
    for j in rows:
        d = _j(j["score_reasons"]) or {}
        d = _voiced(d)
        notes += [*d.get("reasons", [])[:4], *d.get("red_flags", [])[:4], *d.get("gaps", [])[:6]]
    shown = ai_text.cached(db, notes, tr_lang())  # only what is already translated; the rest when you open a job
    failed_why = dict(db.conn.execute(  # why each failed job failed: the reason of its last move to 'failed'
        "SELECT job_id, reason FROM job_events WHERE id IN (SELECT max(id) FROM job_events WHERE to_state='failed' "
        "GROUP BY job_id)").fetchall())
    return {"jobs": [list_row(j, cfg, shown, failed_why) for j in rows],
            "prefs": {"onsite_min_salary_eur": p["onsite_min_salary_eur"],
                      "home_km": ((cfg.get("rules") or {}).get("home_geo") or {}).get("km") if _home_point(cfg) else None,
                      "draft_score": (cfg.get("thresholds") or {}).get("draft_score", 70)}}


@app.get("/api/jobs/{job_id}/notes")
def job_notes(job_id: int) -> dict:
    """One job's AI notes in the app's language, translated now if needed (when you open it in All jobs)."""
    db = _db()
    d = _j(_job(db, job_id)["score_reasons"]) or {}
    d = _voiced(d)
    parts = {k: d.get(k, [])[:n] for k, n in (("reasons", 4), ("red_flags", 4), ("gaps", 6))}
    shown, _ = ai_text.localize(db, [x for v in parts.values() for x in v], wait=True)
    return {k: [shown.get(x, x) for x in v] for k, v in parts.items()}


@app.post("/api/jobs/{job_id}/listing")
def set_listing(job_id: int, body: dict = Body(...)) -> dict:
    """Your "Mark as no longer listed" / "Still listed" buttons. Your choice wins over the automatic checks."""
    db = _db()
    _job(db, job_id)
    gone = body.get("gone")
    if not isinstance(gone, bool):
        raise HTTPException(400, tr("Say gone: true or false."))
    listing.mark(db, job_id, gone)
    return {"done": tr("Moved to No longer listed. Everything about it is kept.") if gone
            else tr("Back in All jobs. The automatic checks leave it alone from now on."),
            "listing": listing.shown(db.job(job_id), tr)}


@app.post("/api/jobs/{job_id}/restore")
def restore(job_id: int) -> dict:
    db = _db()
    job = dict(_job(db, job_id))
    try:
        db.move(job_id, "scored", actor="jean", reason="you brought it back")
    except IllegalTransition as e:
        raise HTTPException(409, str(e))
    kind = employer_kind.stored_kind(job)
    if kind:  # brought back by you: your employer-type settings don't hide it again
        db.update_job(job_id, kind_json=employer_kind.to_json(
            employer_kind.apply_user(kind, {**(kind.get("user") or {}), "keep": True})))
    return {"done": tr("Back in the list as scored. Press Write letter to draft one.")}


@app.post("/api/jobs/{job_id}/kind")
def set_kind(job_id: int, body: dict = Body(...)) -> dict:
    """Not right? Your correction of a job's tags: {"employer": "ett"|"consultancy"|"recruiter"|"none",
    "freelance": bool, "scope": "job"|"company"}. For a company it goes into your own list (Job criteria) and every
    job from that company is tagged again."""
    db = _db()
    job = dict(_job(db, job_id))
    employer = fields.text(body, "employer")
    if employer not in (*employer_kind.EMPLOYER_TAGS, "none"):
        raise HTTPException(400, tr("Unknown kind of employer"))
    scope = fields.text(body, "scope", "job")
    from .connections import reapply_employer_settings
    if scope == "company":
        company = (job.get("company") or "").strip()
        if not company:
            raise HTTPException(400, tr("This job has no company name"))
        from ..config import edit_config
        with edit_config() as raw:
            pr = raw.setdefault("preferences", {})
            pr.setdefault("employer_companies", {})[company[:120]] = employer if employer != "none" else "direct"
    user = {**((employer_kind.stored_kind(job) or {}).get("user") or {})}
    if scope != "company":
        user["employer"] = employer
    else:
        user.pop("employer", None)  # the company list decides from now on
    if "freelance" in body:
        user["freelance"] = bool(body.get("freelance"))
    job["kind_json"] = employer_kind.to_json({**(employer_kind.stored_kind(job) or {}), "user": user})
    kind = employer_kind.refresh(job, load_config())
    db.update_job(job_id, kind_json=employer_kind.to_json(kind))
    reapply_employer_settings(company=job.get("company") if scope == "company" else "")
    return {"done": tr("Saved. Your settings for this kind of job apply in a moment."), "kinds": _kinds({"kind_json": employer_kind.to_json(kind)})}


def _job(db: DB, job_id: int):
    if not -2**63 <= job_id < 2**63:   # beyond what the database can store: no such job (not an overflow error)
        raise HTTPException(404, tr("No such job"))
    j = db.job(job_id)
    if not j:
        raise HTTPException(404, tr("No such job"))
    return j


# States an email application can be approved from. Not "submitting" or "awaiting_click": then it is being sent.
EMAIL_APPROVE_FROM = ("needs_review", "needs_human")


@app.post("/api/jobs/{job_id}/approve")
def approve(job_id: int, body: dict = Body(default={})) -> dict:
    cfg, db = load_config(), _db()
    job = _job(db, job_id)
    c = card(db, job, cfg)
    if c["validation"].get("hard") and not body.get("override"):
        return {"confirm": tr("This letter has unresolved problems (red). Approve anyway?"), "override": True}
    doubted = doubted_sentences(c["validation"])
    if doubted and not body.get("override"):  # QA S11: claims the checker doubts were approved without a word
        msg = (tr("The checker doubts 1 sentence in this letter (orange): your facts may not back it. Approve anyway?")
               if doubted == 1 else tr("The checker doubts {n} sentences in this letter (orange): your facts may not back them. Approve anyway?", n=doubted))  # noqa: E501
        return {"confirm": msg, "override": True}
    r = c["route"]
    try:
        if r == "email":
            if c.get("recipient_problem") or c["attachment_problem"]:
                raise HTTPException(400, c.get("recipient_problem") or c["attachment_problem"])
            if not body.get("confirm_email"):
                return {"confirm": tr("Send to {recipient} with {attachment} attached?", recipient=c["recipient"],
                                      attachment=c["attachment"]), "confirm_email": True}
            from ..desktop.confirm import require
            require("Send this application by email to {recipient}?",
                    "Job: {job} at {company}\nAttachment: {attachment}\nLetter: {letter}",
                    recipient=c["recipient"], job=_one_line(job["title"]), company=_one_line(job["company"] or "?"),
                    attachment=c["attachment"], letter=_one_line(c["letter"], 200))
            from ..shutdown import sending
            with sending():  # quitting waits for this: sent and recorded, or neither
                # Only from a state where nothing is being sent: a second press while the first email is still
                # going out finds the job in "submitting" and is refused here, so the email goes out once.
                db.move(job_id, "approved", actor="jean", reason="approved email application",
                        only_from=EMAIL_APPROVE_FROM)
                db.move(job_id, "submitting", actor="jean", reason="sending email")
                try:
                    gmail.send(c["recipient"], c["subject"] or f"Application: {job['title']}", c["letter"],
                               cfg["profile"]["email"], attachment=Path(c["attachment_path"]))
                except Exception as e:
                    db.move(job_id, "approved", reason=f"send failed: {e}"[:300])
                    raise HTTPException(502, tr("Not sent: {error}", error=e))
                db.move(job_id, "submitted", actor="jean", reason=f"emailed to {c['recipient']}")
                from .. import audit
                audit.event("email application sent", f"job {job_id}")
            return {"done": tr("Sent by email.")}
        db.move(job_id, "approved", actor="jean", reason="approved, apply by hand")
        text = handoff_text(c["letter"], c["answers"])
        what = tr("Letter and screening answers copied") if text != c["letter"] else tr("Letter copied")
        where = tr("Apply in your own browser") if c["url"] else tr("Apply as the ad says")
        cv = tr(" Upload {attachment} as your CV (Open CV on the Waiting tab).", attachment=c["attachment"]) \
            if c["attachment_kind"] == "tailored" else ""
        return {"open": c["url"] or None, "copy": text,
                "done": tr("{what}. {where}, then press I applied on the Waiting tab.", what=what, where=where) + cv}
    except IllegalTransition as e:
        raise HTTPException(409, str(e))


@app.post("/api/jobs/{job_id}/edit")
def edit(job_id: int, body: dict = Body(...)) -> dict:
    cfg, db = load_config(), _db()
    job = _job(db, job_id)
    app_row = db.application(job_id)
    letter = fields.text(body, "letter").strip()
    if not letter:
        raise HTTPException(400, tr("empty letter"))
    if not isinstance(body.get("answers") or [], list):
        raise HTTPException(400, tr("{field} must be a list", field="answers"))
    lang = (app_row["lang"] if app_row else None) or "en"
    v = grounding.revalidate_text(cfg, master.get(), _j(app_row["letter_json"]) if app_row else None, letter, lang)
    changes = {"letter_text": letter, "validation_json": v, "validation_score": v["score"], "edited_by_jean": 1}
    if "answers" in body:
        changes["answers_json"] = body["answers"]
    if app_row:
        db.update_application(app_row["id"], **changes)
    db.update_job(job_id, cover_letter=letter)
    if job["state"] != "needs_review":
        try:
            db.move(job_id, "needs_review", actor="jean", reason="edited")
        except IllegalTransition:
            pass
    return {"validation": v}


@app.post("/api/jobs/{job_id}/answer")
def answer(job_id: int, body: dict = Body(...)) -> dict:
    """the user answers a screening question. With save=true it goes to the Q&A bank for next time."""
    db = _db()
    _job(db, job_id)
    app_row = db.application(job_id)
    if not app_row:
        raise HTTPException(404, tr("no application"))
    answers = _j(app_row["answers_json"]) or []
    q, a = fields.text(body, "question"), fields.text(body, "answer").strip()
    for x in answers:
        if x["question"] == q:
            x.update(answer=a, source="jean", needs_jean=not a)
            break
    else:
        answers.append({"question": q, "answer": a, "source": "jean", "needs_jean": not a, "key": None,
                        "fact_ids": [], "note": ""})
    db.update_application(app_row["id"], answers_json=answers)
    if body.get("save") and a:
        key = next((x.get("key") for x in answers if x["question"] == q and x.get("key")), None) or \
            re.sub(r"[^a-z0-9]+", "_", q.lower()).strip("_")[:50]
        master.save_qa(key, a, q)
    return {"answers": answers}


@app.post("/api/jobs/{job_id}/reject")
def reject(job_id: int, body: dict = Body(default={})) -> dict:
    db = _db()
    job = _job(db, job_id)
    reason = fields.text(body, "reason") or "rejected"
    from ..shutdown import sends_in_progress
    if job["state"] == "submitting" and sends_in_progress():  # its email may be going out right now
        raise HTTPException(409, tr("This application is being sent right now. Wait a moment, then try again."))
    try:
        db.move(job_id, "rejected", actor="jean", reason=reason)
    except IllegalTransition as e:
        raise HTTPException(409, str(e))
    return {"done": tr("Rejected ({reason}).", reason=tr(reason))}


@app.post("/api/jobs/{job_id}/redraft")
def redraft(job_id: int) -> dict:
    db = _db()
    job = _job(db, job_id)
    if not master.exists():   # checked first: a refused press must not move the job
        raise HTTPException(409, tr(master.MISSING_HINT))
    if job["state"] in ("filtered", "rejected"):   # "Write letter" from the All jobs list
        try:
            db.move(job_id, "scored", actor="jean", reason="you asked for a letter")
        except IllegalTransition:   # a second press at the same moment already moved it and queued the letter
            return {"done": tr("Redraft queued: the new letter appears here in about a minute.")}
        job = _job(db, job_id)
    if job["state"] not in ("needs_review", "scored", "failed", "relocation", "queued", "extracted"):
        raise HTTPException(409, tr("Can't write a letter for a job that is {stage}.",
                                    stage=tr(STAGE.get(job["state"], job["state"]))))
    if workers_alive():
        try:
            from ..tasks import generate_one
            generate_one(job_id)
            return {"done": tr("Redraft queued: the new letter appears here in about a minute.")}
        except Exception as e:
            log.warning("could not enqueue redraft: %s", e)
    # no workers: write it here, in the background, so the page stays responsive
    import threading

    def run():
        try:
            from ..pipeline import draft_job
            draft_job(DB(), load_config(), None, job_id)
        except Exception as e:
            log.warning("redraft %s failed: %s", job_id, e)
    threading.Thread(target=run, daemon=True).start()
    return {"done": tr("Redrafting now (about a minute). The card disappears while it's written and comes back.")}


@app.post("/api/jobs/{job_id}/submitted")
def submitted(job_id: int) -> dict:
    db = _db()
    _job(db, job_id)
    try:
        db.move(job_id, "submitted", actor="jean", reason="you confirmed it was submitted")
    except IllegalTransition as e:
        raise HTTPException(409, str(e))
    return {"done": tr("Marked as applied. It's in the Tracker now.")}


@app.get("/api/tracker")
def tracker() -> dict:
    """Every job you applied to, last change first, with its Tracker stage."""
    cfg, db = load_config(), _db()
    rows = db.conn.execute(
        "SELECT j.*, (SELECT MAX(e.at) FROM job_events e WHERE e.job_id=j.id) AS changed_at, "
        "(SELECT MIN(e.at) FROM job_events e WHERE e.job_id=j.id AND e.to_state='submitted' "
        "AND COALESCE(e.from_state, '') <> 'submitted') AS applied_at FROM jobs j "
        "WHERE j.state='submitted' ORDER BY changed_at IS NULL, changed_at DESC, j.id DESC").fetchall()
    out = []
    for j in rows:
        r = list_row(j, cfg)
        r["track"] = r["stage"] = j["status"] if j["status"] in TRACK_STAGES else "applied"
        r["changed"] = (j["changed_at"] or j["updated_at"] or "")[:10]
        r["applied"] = (j["applied_at"] or r["changed"])[:10]  # a stage change never moves it (QA S15)
        out.append(r)
    counts = {s: sum(1 for r in out if r["track"] == s) for s in TRACK_STAGES}
    return {"jobs": out, "stages": TRACK_STAGES, "counts": counts}


@app.post("/api/jobs/{job_id}/stage")
def stage(job_id: int, body: dict = Body(...)) -> dict:
    db = _db()
    _job(db, job_id)
    to = str(body.get("stage") or "")
    if to not in TRACK_STAGES:
        raise HTTPException(400, tr("Unknown stage. Pick one of: {stages}.", stages=", ".join(TRACK_STAGES)))
    prev = db.set_track_stage(job_id, to)
    if prev is None:
        raise HTTPException(409, tr("Only jobs you applied to have a Tracker stage. Press I applied first."))
    return {"done": tr("No change.") if prev == to else tr("Stage set to {stage}.", stage=tr(to.capitalize()).lower())}


@app.get("/api/jobs/{job_id}/handoff")
def handoff(job_id: int) -> dict:
    """The letter and answers again, for 'Copy letter' on the Waiting tab."""
    cfg, db = load_config(), _db()
    c = card(db, _job(db, job_id), cfg)
    return {"copy": handoff_text(c["letter"], c["answers"]), "open": c["url"] or None}


# ---------------- tailored CV ----------------

def _notes(job) -> dict:
    n = _j(job["notes"])
    return n if isinstance(n, dict) else {}


@app.post("/api/jobs/{job_id}/cv/open")
def cv_open(job_id: int, body: dict = Body(default={})) -> dict:
    """Open the tailored CV (pdf or docx) in your own app, or its folder. Only the job's own files can be opened."""
    from .. import tailored_cv
    db = _db()
    t = tailored(_notes(_job(db, job_id)))
    if not t:
        raise HTTPException(404, tr("This job has no tailored CV yet. Press Build CV."))
    what = body.get("what") or "pdf"
    p = Path(t["pdf"]).parent if what == "folder" else Path(t["docx"] if what == "docx" else t["pdf"])
    if not p.exists():
        raise HTTPException(404, tr("{name} is no longer on disk. Press Build CV again.", name=p.name))
    tailored_cv.open_file(p)
    return {"done": tr("Opened {name}.", name=p.name) if what != "folder" else tr("Opened the folder.")}


@app.post("/api/jobs/{job_id}/cv/choice")
def cv_choice(job_id: int, body: dict = Body(...)) -> dict:
    """Which CV an email application attaches: the tailored one or your standard one."""
    from ..tailored_cv import blocked
    db = _db()
    job = _job(db, job_id)
    use = body.get("use")
    if use not in ("tailored", "standard"):
        raise HTTPException(400, tr("use must be tailored or standard"))
    notes = _notes(job)
    if use == "tailored" and not tailored(notes):
        raise HTTPException(409, tr("This job has no tailored CV yet. Press Build CV."))
    if use == "tailored" and blocked(tailored(notes)):
        raise HTTPException(409, tr("The tailored CV has a red check, so it can't be attached. Press Build again."))
    notes["cv_choice"] = use
    db.update_job(job_id, notes=json.dumps(notes, ensure_ascii=False))
    return {"done": "Email applications attach the tailored CV." if use == "tailored"
            else "Email applications attach your standard CV."}


_cv_building: set[int] = set()   # jobs whose tailored CV is being built now: one build per job at a time
_cv_building_lock = threading.Lock()


@app.post("/api/jobs/{job_id}/cv/build")
def cv_build(job_id: int) -> dict:
    """Tailor CV: build (or rebuild) the job's tailored CV in the background. Works with or without a letter."""
    db = _db()
    _job(db, job_id)
    if not master.exists():
        raise HTTPException(409, tr(master.MISSING_HINT))
    import threading
    with _cv_building_lock:   # a second press while it builds would write the same files at the same time
        if job_id in _cv_building:
            raise HTTPException(409, tr("Your CV for this job is already being tailored. It shows on the card when ready."))
        _cv_building.add(job_id)

    def run():
        try:
            from ..pipeline import rebuild_cv
            rebuild_cv(DB(), load_config(), job_id)
        except Exception as e:
            log.warning("CV build %s failed: %s", job_id, e)
        finally:
            with _cv_building_lock:
                _cv_building.discard(job_id)
    try:
        threading.Thread(target=run, daemon=True).start()
    except Exception:
        with _cv_building_lock:
            _cv_building.discard(job_id)
        raise
    return {"done": tr("Tailoring your CV to this ad (under a minute). It shows on the card when ready.")}


# ---------------- a job ad you paste in ----------------

@app.post("/api/jobs/add")
def add_job(body: dict = Body(...)) -> dict:
    """A job from an ad you paste (sites behind a sign-up wall, a recruiter's message, a PDF). It goes through the
    same steps as found jobs (scored, then a letter is written whatever its score) and, unless tailor_cv is false,
    a tailored CV is built with the letter."""
    import hashlib
    db = _db()
    title = re.sub(r"\s+", " ", str(body.get("title") or "")).strip()[:200]
    company = re.sub(r"\s+", " ", str(body.get("company") or "")).strip()[:200]
    text = str(body.get("text") or "").strip()[:30000]
    url = safe_url(body.get("url"))
    if not title:
        raise HTTPException(400, tr("Give the job title."))
    if len(text) < 150:
        raise HTTPException(400, tr("Paste the whole ad text (it looks too short to tailor a CV to)."))
    if body.get("url") and not url:
        raise HTTPException(400, tr("The link must start with http:// or https://"))
    email = str(body.get("apply_email") or "").strip()
    if email and not is_email(email):
        raise HTTPException(400, tr("That email address doesn't look right."))
    loc = re.sub(r"\s+", " ", str(body.get("location") or "")).strip()[:120]
    remote = bool(re.search(r"(?i)\b(remote|fully remote|teletrabajo|remoto|100% remot)", f"{title} {loc} {text}"))
    ext = hashlib.sha1(f"{title}|{company}|{text}".encode("utf-8")).hexdigest()[:16]
    if not db.upsert_job({"source": "pasted", "external_id": ext, "title": title, "company": company or None,
                          "location": loc or None, "remote": remote, "url": url or None,
                          "apply_email": email or None, "description": text, "posted_at": ""}):
        raise HTTPException(409, tr("This job is already in your list (same title and company)."))
    job_id = db.conn.execute("SELECT id FROM jobs WHERE source='pasted' AND external_id=?", (ext,)).fetchone()[0]
    want_cv = body.get("tailor_cv", True) is not False
    if want_cv:
        db.update_job(job_id, notes=json.dumps({"want_cv": True}))
    what = tr("letter and tailored CV") if want_cv else tr("letter")
    if not master.exists():
        return {"id": job_id, "done": tr("Added.") + " " + tr(master.MISSING_HINT)}
    if workers_alive():
        try:
            from ..tasks import generate_one
            generate_one(job_id)
            return {"id": job_id, "done": tr("Added. Its {what} appear under To review in a minute or two.", what=what)}
        except Exception as e:
            log.warning("could not enqueue pasted job: %s", e)
    import threading

    def run():
        try:
            from ..pipeline import draft_job
            draft_job(DB(), load_config(), None, job_id)
        except Exception as e:
            log.warning("pasted job %s failed: %s", job_id, e)
    threading.Thread(target=run, daemon=True).start()
    return {"id": job_id, "done": tr("Added. Writing its {what} now (a minute or two).", what=what)}


# ---------------- passwords saved for job sites by earlier versions ----------------

@app.get("/api/accounts")
def accounts_list() -> dict:
    try:
        return {"accounts": [{k: a.get(k) for k in ("site", "email", "company", "status", "added")}
                             for a in accounts.listing()]}
    except Exception:
        return {"accounts": [], "problem": "The keychain isn't available."}


@app.post("/api/accounts/reveal")
def accounts_reveal() -> dict:
    """All saved passwords at once, so they can be moved to a password manager before the app forgets them."""
    from ..desktop.confirm import require
    if not accounts.listing():
        raise HTTPException(404, tr("No saved job site passwords."))
    require("Show all your saved job site passwords on screen?")
    return {"accounts": [{"site": a["site"], "email": a.get("email") or "", "password": accounts.password(a["site"]) or ""}
                         for a in accounts.listing()]}


@app.post("/api/accounts/forget")
def accounts_forget() -> dict:
    from ..desktop.confirm import require
    if not accounts.listing():
        raise HTTPException(404, tr("No saved job site passwords."))
    require("Forget all saved job site passwords?",
            "They are deleted from your keychain and can't be shown again. The accounts on the sites themselves "
            "stay: close them there if you want them gone.")
    accounts.forget_all()
    return {"done": tr("All saved site passwords are forgotten.")}
