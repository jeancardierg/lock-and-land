"""No longer listed: jobs whose ad has been taken down at the source.

A job keeps everything (state, Tracker stage, letters, answers, CV); only the `listing` mark changes, so All jobs can
hide it and show it under its own filter. The app learns an ad is gone only from clear, official signals:

  * the company's job board API answers 404 for the job (Greenhouse, Lever, Workable, SmartRecruiters)
  * the company's full board list no longer has it (Ashby, Personio, and the Company watchlist source's raw board)
  * the ad page answers 404 or 410, or its schema.org JobPosting says validThrough is in the past
  * you press "Mark as no longer listed"

Anything that looks like bot protection or a passing fault (401, 403, 429, 5xx, timeouts, a refused link) is "couldn't
tell" and changes nothing. Sites whose terms forbid automated access (enrich.NEVER) are never checked. A job that
simply doesn't come back from a search-based board proves nothing, so that is never a signal.

Rules (plan decisions D4, D5, D8):
  * a 404 needs two gone answers at least 24 h apart; 410, a past expiry date, a board list drop and you count at once
  * jobs fetched in the last 90 days are checked every 3 days, at most 60 checks a run, one request per site every 5 s
  * an ad that comes back is listed again automatically, unless you marked it yourself: your choice always wins
Every change writes a job_events row (the job's history) with who changed it and why.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger(__name__)

GONE = "gone"
LISTED, NOT_SURE = "listed", "unknown"
RECHECK_DAYS = 3
CONFIRM_HOURS = 24
MAX_AGE_DAYS = 90
PER_RUN = 60
SITE_GAP_S = 5.0
SKIP_STATES = ("filtered", "rejected")  # jobs you don't want anyway: no requests spent on them

# Why a job is (no longer) listed, in English; the page shows them in the app's language (es.json).
WHY = {
    "api_404": "The company's job board says this job no longer exists",
    "board_drop": "The company's job board no longer lists this job",
    "page_410": "The ad page says the job was removed (HTTP 410)",
    "page_404": "The ad page no longer exists (HTTP 404)",
    "expired": "The ad's own closing date has passed",
    "you": "You marked it as no longer listed",
    "you_listed": "You marked it as still listed",
    "back": "The ad is listed again",
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _parse(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def enabled(cfg: dict) -> bool:
    """Configuration -> Job sites -> "Check whether ads are still listed" (on unless you switch it off)."""
    return bool((cfg.get("listing") or {}).get("check", True))


def info(job) -> dict:
    job = job if isinstance(job, dict) else dict(job)
    try:
        d = json.loads(job.get("listing_json") or "{}")
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def is_gone(job) -> bool:
    job = job if isinstance(job, dict) else dict(job)
    return job.get("listing") == GONE


# ---------------- changing the mark ----------------

def _event(db, job_id: int, state: str, actor: str, reason: str) -> None:
    db.conn.execute("INSERT INTO job_events(job_id, from_state, to_state, actor, reason) VALUES (?,?,?,?,?)",
                    (job_id, state, state, actor, reason[:500]))


def _set(db, job, gone: bool, why: str, by: str, extra: dict | None = None) -> bool:
    """Set the mark and log it in the job's history, in one transaction. Returns True if it changed."""
    job = job if isinstance(job, dict) else dict(job)
    was = job.get("listing") == GONE
    d = info(job)
    d.pop("strike", None)
    stamp = _iso(now())
    if gone and not was:
        d.update({"since": stamp, "why": why, "by": by, **(extra or {})})
    elif not gone:
        d = {"why": why, "by": by, "at": stamp} if by == "you" else {}
    else:
        d.update({"why": why, "by": by, **(extra or {})})
    with db.conn:
        db.conn.execute("UPDATE jobs SET listing=?, listing_json=?, listing_checked_at=? WHERE id=?",
                        (GONE if gone else None, json.dumps(d, ensure_ascii=False) if d else None, stamp, job["id"]))
        if gone != was:
            text = ("ad no longer listed: " if gone else "ad listed again: ") + WHY.get(why, why)
            _event(db, job["id"], job["state"], "jean" if by == "you" else "system", text)
    if gone and not was and by != "you":
        _notify_letter(db, job)
    return gone != was


def mark(db, job_id: int, gone: bool) -> bool:
    """Your button. Sticky: the automatic checks never change a job you marked yourself."""
    job = db.job(job_id)
    if job is None:
        raise KeyError(job_id)
    job = dict(job)
    if gone:
        return _set(db, job, True, "you", "you")
    changed = _set(db, job, False, "you_listed", "you")
    return changed


def manual(job) -> bool:
    return info(job).get("by") == "you"


def apply_answer(db, job, answer: str, code: str = "", strong: bool = False, extra: dict | None = None) -> str:
    """One check's answer for a job: 'listed', 'gone' or 'unknown'. A weak gone (a 404) needs a second one at least
    CONFIRM_HOURS later. Returns what the job is now: 'gone', 'listed', 'pending' (one weak gone) or 'unchanged'."""
    job = job if isinstance(job, dict) else dict(job)
    stamp = _iso(now())
    if manual(job):  # your choice wins
        db._write("UPDATE jobs SET listing_checked_at=? WHERE id=?", (stamp, job["id"]))
        return "unchanged"
    d = info(job)
    if answer == NOT_SURE:
        db._write("UPDATE jobs SET listing_checked_at=? WHERE id=?", (stamp, job["id"]))
        return "unchanged"
    if answer == LISTED:
        if is_gone(job):
            _set(db, job, False, "back", "check")
            return "listed"
        if d.get("strike"):
            d.pop("strike")
        db._write("UPDATE jobs SET listing_json=?, listing_checked_at=?, last_seen_at=? WHERE id=?",
                  (json.dumps(d, ensure_ascii=False) if d else None, stamp, stamp, job["id"]))
        return "listed"
    # gone
    if is_gone(job):
        db._write("UPDATE jobs SET listing_checked_at=? WHERE id=?", (stamp, job["id"]))
        return "gone"
    first = _parse((d.get("strike") or {}).get("at"))
    if strong or (first and now() - first >= timedelta(hours=CONFIRM_HOURS)):
        _set(db, job, True, code, "check", {**(extra or {}), **({"first_seen_gone": _iso(first)} if first else {})})
        return "gone"
    if not first:
        d["strike"] = {"at": stamp, "why": code}
    db._write("UPDATE jobs SET listing_json=?, listing_checked_at=? WHERE id=?",
              (json.dumps(d, ensure_ascii=False), stamp, job["id"]))
    return "pending"


def _notify_letter(db, job: dict) -> None:
    """D6: a job with a letter ready or approved went away: one notice (the job title, never letter text)."""
    if job.get("state") not in ("needs_review", "approved", "needs_human", "awaiting_click", "submitting"):
        return
    try:
        from . import notify
        from .config import load_config
        from .i18n import t
        notify.send(load_config(), t("Lock & Land: job ad taken down"),
                    t("The ad for {title} is no longer listed. Its letter is kept under All jobs, No longer listed.",
                      title=(job.get("title") or "")[:120]), "/#all", event="problems")
    except Exception as e:  # a notice must never break the checks
        log.warning("no-longer-listed notice not sent: %s", e)


# ---------------- the checks ----------------

def _status_get(url: str, **kw):
    """(status, response or None). Uses enrich's safe fetcher: public addresses only, every redirect checked,
    2 MB and 60 s caps, the app's anonymous User-Agent. Errors that say nothing about the ad give status 0."""
    import requests
    from .enrich import _get
    try:
        return 200, _get(url, **kw)
    except requests.HTTPError as e:
        return (e.response.status_code if e.response is not None else 0), None
    except Exception:  # refused link, timeout, too big, connection reset: couldn't tell
        return 0, None


def _from_status(status: int, page: bool) -> tuple[str, str, bool]:
    if status == 410 and page:
        return GONE, "page_410", True
    if status == 404:
        return GONE, ("page_404" if page else "api_404"), False
    if status == 200:
        return LISTED, "", False
    return NOT_SURE, "", False  # 401, 403, 429, 5xx, a challenge, a fault: never a reason to mark


def _expired(html: str) -> str | None:
    """The schema.org JobPosting's validThrough, when it is in the past (as YYYY-MM-DD)."""
    from .enrich import jsonld_posting
    try:
        jp = jsonld_posting(html) or {}
    except Exception:
        return None
    d = _parse(jp.get("validThrough"))
    if d and d.date() < now().date():
        return d.date().isoformat()
    return None


def check(job: dict) -> tuple[str, str, bool, dict]:
    """Ask the ad's own site whether it is still listed: (answer, why code, strong, extra)."""
    from . import enrich
    url = job.get("apply_url") or job.get("url") or ""
    if not url:  # every request below goes through enrich._get, which refuses non-public addresses itself
        return NOT_SURE, "", False, {}
    ats, ids = enrich.detect(url)
    if ats in ("linkedin", "blocked"):  # their terms forbid automated access: only your button
        return NOT_SURE, "", False, {}
    b, i = ids.get("board"), ids.get("id")
    api = {"greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs/{i}",
           "lever": f"https://api.lever.co/v0/postings/{b}/{i}",
           "workable": f"https://apply.workable.com/api/v2/accounts/{b}/jobs/{i}",
           "smartrecruiters": f"https://api.smartrecruiters.com/v1/companies/{b}/postings/{i}"}.get(ats or "")
    if api:
        status, _ = _status_get(api)
        a, code, strong = _from_status(status, page=False)
        return a, code, strong, {}
    if ats in ("ashby", "personio"):
        listed = _board_has(ats, b, i)
        if listed is None:
            return NOT_SURE, "", False, {}
        return (LISTED, "", False, {}) if listed else (GONE, "board_drop", True, {})
    status, r = _status_get(url)
    a, code, strong = _from_status(status, page=True)
    if a == LISTED and r is not None and "html" in (r.headers.get("content-type") or ""):
        until = _expired(r.text)
        if until:
            return GONE, "expired", True, {"valid_through": until}
    return a, code, strong, {}


_boards: dict[tuple[str, str], set[str] | None] = {}  # one run's board lists, so 20 jobs of one board = 1 request


def _board_has(ats: str, board: str, job_id: str) -> bool | None:
    key = (ats, board)
    if key not in _boards:
        _boards[key] = _board_ids(ats, board)
    ids = _boards[key]
    return None if ids is None else job_id in ids


def _board_ids(ats: str, board: str) -> set[str] | None:
    status, r = _status_get(f"https://api.ashbyhq.com/posting-api/job-board/{board}" if ats == "ashby"
                            else f"https://{board}.jobs.personio.de/xml")
    if status != 200 or r is None:
        return None
    try:
        if ats == "ashby":
            out = set()
            for j in r.json().get("jobs") or []:
                out.add(str(j.get("id")))
                tail = str(j.get("jobUrl") or "").rstrip("/").rsplit("/", 1)[-1]
                if tail:
                    out.add(tail)
            return out
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(r.text, "html.parser")
        if not soup.find("workzag-jobs") and not soup.find_all("position"):
            return None  # not the feed we know: couldn't tell
        return {p.find("id").get_text(strip=True) for p in soup.find_all("position") if p.find("id")}
    except Exception:
        return None


def due(db, limit: int = PER_RUN) -> list:
    """Jobs to check now: fetched in the last 90 days, not marked by you, not filtered or skipped, last checked
    3 days ago (or a pending 404 that is a day old)."""
    t = now()
    young = _iso(t - timedelta(days=MAX_AGE_DAYS))
    stale = _iso(t - timedelta(days=RECHECK_DAYS))
    confirm = _iso(t - timedelta(hours=CONFIRM_HOURS))
    rows = db.conn.execute(
        f"SELECT * FROM jobs WHERE fetched_at >= ? AND state NOT IN ({','.join('?' * len(SKIP_STATES))}) "
        "AND COALESCE(url, apply_url, '') <> '' AND (listing_checked_at IS NULL OR listing_checked_at < ? "
        "OR (listing_json LIKE '%\"strike\"%' AND listing_checked_at < ?)) "
        "ORDER BY listing_checked_at IS NOT NULL, listing_checked_at, id LIMIT ?",
        (young, *SKIP_STATES, stale, confirm, limit * 3)).fetchall()
    return [j for j in rows if not manual(j)][:limit]


def run(db, cfg: dict, limit: int = PER_RUN, sleep=time.sleep) -> dict:
    """One background pass (main queue, network only). Polite: one request per site every SITE_GAP_S seconds."""
    out = {"listing_checked": 0, "listing_gone": 0, "listing_back": 0}
    if not enabled(cfg):
        return out
    from .shutdown import stopping
    _boards.clear()
    last: dict[str, float] = {}
    for j in due(db, limit):
        if stopping():
            break
        job = dict(j)
        host = urlparse(job.get("apply_url") or job.get("url") or "").netloc.lower()
        wait = SITE_GAP_S - (time.monotonic() - last.get(host, -1e9))
        if wait > 0:
            sleep(wait)
        try:
            answer, code, strong, extra = check(job)
        except Exception as e:  # one odd page never stops the pass
            log.info("listing check failed on %s: %s", host or "?", type(e).__name__)
            answer, code, strong, extra = NOT_SURE, "", False, {}
        last[host] = time.monotonic()
        was_gone = is_gone(job)
        now_is = apply_answer(db, job, answer, code, strong, extra)
        out["listing_checked"] += 1
        if now_is == "gone" and not was_gone:
            out["listing_gone"] += 1
        elif now_is == "listed" and was_gone:
            out["listing_back"] += 1
    _boards.clear()
    return out


# ---------------- full board feeds (Company watchlist) ----------------

def sweep_boards(db, boards: dict[str, set[str]], id_pattern: dict[str, str]) -> dict:
    """The watchlist source read whole boards (before your title and place filters): a stored job of such a board
    that is missing from it was taken down; one that is on it again is listed again (unless you marked it).
    boards: external_id prefix ("gh-acme-") -> every external_id on that board now.
    id_pattern: prefix -> regex for the rest of an id, so board "acme" never claims board "acme-inc"'s jobs."""
    out = {"board_gone": 0, "board_back": 0}
    stamp = _iso(now())
    for prefix, seen in boards.items():
        rx = re.compile(re.escape(prefix) + id_pattern.get(prefix, r"[^-]+") + r"$")
        rows = db.conn.execute("SELECT * FROM jobs WHERE source='watchlist' AND substr(external_id, 1, ?)=?",
                               (len(prefix), prefix)).fetchall()
        for j in rows:
            job = dict(j)
            if not rx.match(job["external_id"]) or manual(job):
                continue
            if job["external_id"] in seen:
                db._write("UPDATE jobs SET last_seen_at=? WHERE id=?", (stamp, job["id"]))
                if is_gone(job) and _set(db, job, False, "back", "feed"):
                    out["board_back"] += 1
            elif not is_gone(job) and _set(db, job, True, "board_drop", "feed"):
                out["board_gone"] += 1
    return out


def shown(job, lang_t=None) -> dict:
    """What the page shows for a job: {"gone": bool, "since": "YYYY-MM-DD", "why": text in the app's language,
    "by_you": bool}."""
    from .i18n import t as tr
    tr = lang_t or tr
    job = job if isinstance(job, dict) else dict(job)
    d = info(job)
    why = tr(WHY[d["why"]]) if d.get("why") in WHY else ""
    if d.get("valid_through"):
        why += f" ({d['valid_through']})"
    return {"gone": is_gone(job), "since": str(d.get("since") or "")[:10], "why": why, "by_you": manual(job)}
