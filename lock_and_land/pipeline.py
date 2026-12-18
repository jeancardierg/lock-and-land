"""Pipeline stages. Each stage takes one job in one state, does one thing and moves it to the next state.

Stages are called by the Huey workers (lock_and_land.tasks).
Nothing here sends or submits anything.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from . import employer_kind, enrich, fit, grounding, llm, master, rules, scoring
from .config import DATA, cv_variant
from .db import DB
from .errors import one_line
from .schemas import JobFacts, Question
from .screening import Screener
from .sources import LAST_STATS, SOURCE_ALERT_AFTER, fetch_all, record_source_results
from .vectors import Store

log = logging.getLogger(__name__)


def _th(cfg: dict) -> dict:
    t = cfg.get("thresholds", {})
    return {"shortlist": t.get("shortlist_score", 60), "draft": t.get("draft_score", 70),
            "min_coverage": t.get("min_coverage", 0.34)}


# ---------------- batch control: pause, Ollama down, jobs that keep failing ----------------

MAX_FAILS = 3  # a job that errors this many times in a row is parked in 'failed' so it can't block the queue
FAILS_FILE = "job_fails.json"  # in data/, so a restart doesn't give a job that keeps crashing fresh tries


def _load_fails() -> dict[tuple[str, int], int]:
    from . import notify
    d = notify._load(FAILS_FILE, {})
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else ()):
        try:
            stage, jid = k.rsplit(":", 1)
            out[(stage, int(jid))] = int(v)
        except (ValueError, TypeError):
            pass
    return out


def _save_fails() -> None:
    from . import notify
    with notify._lock:
        notify._save(FAILS_FILE, {f"{s}:{j}": n for (s, j), n in _fails.items()})


_fails: dict[tuple[str, int], int] = _load_fails()


def _fail_cleared(stage: str, job_id: int) -> None:
    if _fails.pop((stage, job_id), None) is not None:
        _save_fails()


def _paused() -> bool:
    """Same flag as tasks.paused(): checked between jobs so Pause takes effect within one job, not one batch."""
    from .shutdown import stopping
    return stopping() or (DATA / "paused").exists()


def _fresh(ts: str | None, minutes: float = 30) -> bool:
    from datetime import datetime, timedelta, timezone
    try:
        t = datetime.fromisoformat(ts or "")
    except ValueError:
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - t < timedelta(minutes=minutes)


def _ollama_down(e: BaseException) -> bool:
    return llm.unavailable(e)  # refused, cut off mid-reply, hung, or a 5xx: Ollama's fault, not the job's


def _failed(db: DB, stage: str, job_id: int, e: BaseException) -> None:
    """Count a stage error for this job; after MAX_FAILS move it to 'failed' (Retry/Redraft brings it back)."""
    k = (stage, job_id)
    _fails[k] = _fails.get(k, 0) + 1
    if _fails[k] >= MAX_FAILS:
        _fails.pop(k, None)
        if db.try_move(job_id, "failed", reason=f"{stage} failed {MAX_FAILS} times: {e}"[:300]):
            log.warning("job %s parked in 'failed' after %s %s errors", job_id, MAX_FAILS, stage)
    _save_fails()


# ---------------- ingest ----------------

def ingest(db: DB, cfg: dict) -> dict:
    from .sources import watchlist
    watchlist.BOARDS_SEEN.clear()
    n = sum(1 for job in fetch_all(cfg) if job.get("title") and db.upsert_job(job))
    _alert_failing_sources(cfg, record_source_results(LAST_STATS))
    out = {"new_jobs": n, "sources": dict(LAST_STATS)}
    if watchlist.BOARDS_SEEN:  # whole company boards were read: jobs gone from them were taken down
        from . import listing
        try:
            if listing.enabled(cfg):
                out.update(listing.sweep_boards(db, dict(watchlist.BOARDS_SEEN), watchlist.ID_PATTERN))
        except Exception as e:  # never break fetching
            log.warning("board sweep skipped: %s", e)
    return out


def _alert_failing_sources(cfg: dict, names: list[str]) -> None:
    """One "problems" alert when a job site has just failed SOURCE_ALERT_AFTER fetches in a row. The site stays on."""
    if not names:
        return
    from . import notify
    from .i18n import t
    try:
        notify.send(cfg, t("Lock & Land: job site not working"),
                    t("{sites} failed {n} times in a row. See Job sites on the Configuration page.",
                      sites=", ".join(names), n=SOURCE_ALERT_AFTER), "/connections", event="problems")
    except Exception as e:  # an alert must never break fetching
        log.warning("job-site alert not sent: %s", e)



# ---------------- enrich: full ad text and ATS questions, on the main queue (network only, no GPU) ----------------

def enrich_batch(db: DB, cfg: dict, limit: int = 60) -> dict:
    """Fetch the full ad for new jobs that pass the cheap gates, before the GPU tick needs them. Network waits used
    to happen inside the GPU job, with the GPU idle. Jobs the gates will drop are not fetched at all."""
    out = {"enriched": 0, "skipped": 0}
    if not cfg.get("enrich", {}).get("enabled", True):
        return out
    rows = db.conn.execute("SELECT * FROM jobs WHERE state='queued' AND enrich_json IS NULL ORDER BY id LIMIT ?",
                           (limit,)).fetchall()
    for j in rows:
        if _paused():
            break
        job = dict(j)
        if not scoring.prefilter(job, cfg)[0] or rules.quick_language_block(job, cfg):
            out["skipped"] += 1  # prepare() filters it without needing the full text
            continue
        try:
            e = enrich.enrich(job, cfg)
        except Exception as ex:  # best effort, like before: the GPU tick works from the snippet
            log.info("enrich failed job %s: %s", job["id"], ex)
            e = {"questions": []}
        fields = {k: e[k] for k in ("ats", "apply_url", "description", "full_text") if e.get(k) is not None}
        db.update_job(job["id"], enrich_json=json.dumps({"questions": e.get("questions") or []}, ensure_ascii=False),
                      **fields)
        out["enriched"] += 1
    return out


# ---------------- prepare: gates, full text, extraction, location/language rules ----------------

def _facts(job) -> dict:
    try:
        return json.loads(job["facts_json"] or "{}") or {}
    except (json.JSONDecodeError, TypeError):
        return {}


def prepare(db: DB, cfg: dict, job_id: int) -> str:
    job = dict(db.job(job_id))
    if job["state"] != "queued":
        return job["state"]
    ok, why = scoring.prefilter(job, cfg)
    if not ok:
        db.move(job_id, "filtered", reason=why, notes=why)
        return "filtered"
    lang = rules.quick_language_block(job, cfg)
    if lang:
        db.move(job_id, "filtered", reason=f"language: {lang}", notes=f"language: {lang}")
        return "filtered"
    kind = employer_kind.refresh(job, cfg)
    hid = employer_kind.hidden_by(kind, cfg, sure_only=True)  # only what is sure, before the AI reads the ad
    if hid:
        why = employer_kind.reason(kind, hid)
        db.move(job_id, "filtered", reason=why, notes=why, kind_json=employer_kind.to_json(kind),
                score_reasons=json.dumps({"excluded": why, "excluded_kind": hid}, ensure_ascii=False))
        return "filtered"
    extra: dict[str, Any] = {}
    if job.get("enrich_json"):  # already fetched on the main queue (enrich_batch)
        ats_questions = (json.loads(job["enrich_json"]) or {}).get("questions") or []
    elif cfg.get("enrich", {}).get("enabled", True):  # not yet (manual Draft, or the main queue is behind)
        e = enrich.enrich(job, cfg)
        for k in ("ats", "apply_url", "description", "full_text"):
            if e.get(k) is not None:
                extra[k] = e[k]
        job.update(extra)
        ats_questions = e.get("questions") or []
    else:
        ats_questions = []
    jf = grounding.extract(cfg, job)
    facts = {"job_facts": jf.model_dump(), "ats_questions": ats_questions}
    info = {"required_languages": jf.required_languages, "work_mode": jf.work_mode,
            "remote_scope": jf.remote_scope, "office_city": jf.office_city}
    override, reason = rules.decide(job, info, cfg)
    kind = employer_kind.refresh(job, cfg, ai={"employer_kind": jf.employer_kind, "contract_kind": jf.contract_kind})
    hid = employer_kind.hidden_by(kind, cfg) if override != "filtered" else None
    if hid:
        override, reason = "filtered", employer_kind.reason(kind, hid)
    to = override or "extracted"
    db.move(job_id, to, reason=reason or "facts extracted", facts_json=json.dumps(facts, ensure_ascii=False),
            kind_json=employer_kind.to_json(kind),
            score_reasons=json.dumps({**info, "rules_v": rules.RULES_V,
                                      **({"excluded" if override == "filtered" else "relocation": reason}
                                         if override else {}), **({"excluded_kind": hid} if hid else {})},
                                     ensure_ascii=False), **extra)
    return to


# ---------------- score: embedding coverage first, LLM fit score only when it is worth it ----------------

def _skip_families(cfg: dict) -> list[str]:
    """Job families scored down hard: your criteria's list, else (older configs) the original IT-only one."""
    t = cfg.get("targets") or {}
    if t.get("skip_role_families") is not None:
        return list(t["skip_role_families"])
    return ["software_dev", "data", "sales"]


def score(db: DB, cfg: dict, job_id: int, prof=None, store: Store | None = None) -> str:
    job = dict(db.job(job_id))
    if job["state"] != "extracted":
        return job["state"]
    prof = prof or master.get()
    store = store or Store(cfg)
    jf = JobFacts.model_validate(_facts(job).get("job_facts") or {})
    ret = grounding.retrieve(cfg, prof, job, jf, store)
    th = _th(cfg)
    detail = json.loads(job["score_reasons"] or "{}") or {}
    detail.update(coverage=ret.score, gaps=ret.gaps, matched_facts=[f.id for f in ret.facts])
    if jf.role_family in _skip_families(cfg):
        final = min(40, int(ret.score * 100))
        detail["reasons"] = [f"role family: {jf.role_family}"]
    elif ret.score < th["min_coverage"]:
        final = int(ret.score * 100 * 0.8)
        detail["reasons"] = [f"only {ret.score:.0%} of must-have requirements match the profile"]
    else:
        # verified facts, not the raw CV: fewer tokens, and the score rests on what the letter may claim
        s, d = scoring.score_job(job, scoring.candidate_text(prof, ret.facts), cfg)
        detail.update({k: v for k, v in d.items() if k in ("reasons", "red_flags", "keyword_hits", "keyword_bonus",
                                                          "llm_score", "seniority")})
        for k in ("reasons", "red_flags"):  # "you", never "the candidate"; nothing your facts contradict (S10)
            detail[k] = scoring.check_notes(detail.get(k) or [], prof, k)
        detail["reasons"], detail["red_flags"] = scoring.sort_notes(detail.get("reasons"), detail.get("red_flags"))
        level = jf.seniority if jf.seniority in scoring.LEVELS else d.get("seniority")
        if level not in scoring.LEVELS:
            level = scoring.title_level(job.get("title") or "")
        final = scoring.calibrate(d.get("llm_score", s), d.get("keyword_bonus", 0), ret.score, ret.gaps, level,
                                  (cfg.get("targets") or {}).get("seniority"))
        detail["calibrated"] = CALIBRATION
    a = fit.assess(jf, job, cfg)
    detail.update(base_score=final, work_mode=a["mode"], salary_eur=a["salary"], fit=a["label"])
    if a["filter"]:
        detail["excluded"] = a["filter"]
        if a.get("kind_hidden"):
            detail["excluded_kind"] = a["kind_hidden"]
        db.move(job_id, "filtered", reason=a["filter"], notes=a["filter"], score=final, embed_score=ret.score,
                score_reasons=json.dumps(detail, ensure_ascii=False))
        return "filtered"
    final = fit.apply(final, a)
    legacy = "shortlisted" if final >= th["shortlist"] else "scored"
    db.move(job_id, "scored", reason=f"score {final}, coverage {ret.score:.0%}, {a['label']}", legacy=legacy,
            score=final, embed_score=ret.score, score_reasons=json.dumps(detail, ensure_ascii=False))
    return "scored"


# ---------------- generate: grounded letter + screening answers + validation ----------------

def generate(db: DB, cfg: dict, job_id: int, prof=None, store: Store | None = None, actor: str = "system",
             defer_check: bool = False) -> str:
    job = dict(db.job(job_id))
    if job["state"] not in ("scored", "relocation", "failed", "needs_review"):
        return job["state"]
    prof = prof or master.get()
    store = store or Store(cfg)
    f = _facts(job)
    jf = JobFacts.model_validate(f["job_facts"]) if f.get("job_facts") else grounding.extract(cfg, job)
    was = job["state"]
    db.move(job_id, "generated", actor=actor, reason="generating")
    try:
        ret = grounding.retrieve(cfg, prof, job, jf, store)
        out = grounding.write_letter(cfg, prof, job, jf, ret, entail=not defer_check)
        out.update(profile_version=prof.sha, model=llm.model(cfg, "writer"),
                   retrieval={"facts": [x.id for x in ret.facts], "matched": ret.matched, "gaps": ret.gaps,
                              "score": ret.score})
        questions = [Question.model_validate(q) for q in (f.get("ats_questions") or [])] or jf.screening_questions
        answers = Screener(cfg, prof, store).answer_all(questions, out.get("lang", "en"), job) if questions else []
    except Exception as e:
        if not isinstance(e, llm.Paused):
            log.warning("generate failed job %s: %s", one_line(job_id), one_line(e))
        interrupted = isinstance(e, llm.Paused) or _ollama_down(e)
        if interrupted and _keep_old_letter(db, job_id, was):
            return "needs_review"
        db.move(job_id, "failed", reason=f"generation error: {e}"[:300])
        if interrupted:  # paused, or Ollama stopped or crashed mid-letter: not the job's fault, draft it again later
            why = "paused while writing" if isinstance(e, llm.Paused) else "the local AI stopped during the letter"
            # actor="jean" marks a letter you asked for, so the batch writes it again whatever its score
            db.try_move(job_id, "scored", actor=actor, reason=f"{REQUEUED}{why}")
            return "scored"
        return "failed"
    app_id = db.add_application(job_id, out, answers)
    variant = cv_variant(job)
    key_points = "\n".join(f"- {x.for_lang(out.get('lang', 'en'))}" for x in ret.facts[:6])
    notes = {"email_subject": out.get("subject"), "cv_variant": variant, "application_id": app_id,
             "unsupported": out["validation"]["hard"] + out["validation"]["soft"]}
    if _cv_wanted(job):
        notes["want_cv"] = True
    try:   # a redraft writes a new letter; a CV you already tailored (and your attach choice) stays
        old = json.loads(job.get("notes") or "{}")
    except (json.JSONDecodeError, TypeError):
        old = {}
    if isinstance(old, dict):
        notes.update({k: old[k] for k in ("tailored_cv", "tailored_cv_error", "cv_choice") if k in old})
    if out["ok"] and (_cv_wanted(job) or _cv_auto(cfg)):   # on demand: Tailor CV, or the pasted-ad tick box
        notes.update(tailor_cv(cfg, prof, job, jf, ret.gaps, store, out.get("lang")))
    if out["ok"]:
        db.move(job_id, "needs_review", reason=f"validation score {out['validation']['score']}",
                cover_letter=out["text"], cv_summary="Most relevant CV points for this job:\n" + key_points,
                notes=json.dumps(notes, ensure_ascii=False))
        return "needs_review"
    db.move(job_id, "failed", reason="validator blocked all attempts: " + "; ".join(out["validation"]["hard"][:3]),
            notes=json.dumps(notes, ensure_ascii=False))
    return "failed"


REQUEUED = "requeued: "


def _keep_old_letter(db: DB, job_id: int, was: str) -> bool:
    """A Redraft that was cut off: the letter you already had goes back to To review instead of disappearing."""
    if was != "needs_review" or not db.application(job_id):
        return False
    return db.try_move(job_id, "needs_review", reason="redraft interrupted: kept the previous letter")


def asked_by_you(db: DB, job_id: int) -> bool:
    """The job's last move was a requeue of a letter you asked for (Write letter, Redraft, Add a job) that was cut
    off. Such a job gets its letter whatever its score: the score threshold is only for letters the app picks."""
    row = db.conn.execute("SELECT actor, to_state, reason FROM job_events WHERE job_id=? ORDER BY id DESC LIMIT 1",
                          (job_id,)).fetchone()
    return bool(row and row["actor"] == "jean" and row["to_state"] == "scored"
                and (row["reason"] or "").startswith(REQUEUED))


def letters_due(db: DB, threshold, limit: int) -> list[int]:
    """Ids of the scored jobs that get a letter now, best score first, at most limit: at or above the draft score,
    or (whatever the score) asked_by_you. One query instead of reading every scored job each tick."""
    return [r[0] for r in db.conn.execute(
        "SELECT id FROM jobs j WHERE state='scored' AND listing IS NOT 'gone' AND (COALESCE(score, 0) >= ? OR EXISTS ("
        "SELECT 1 FROM job_events e WHERE e.id=(SELECT MAX(id) FROM job_events WHERE job_id=j.id) "
        "AND e.actor='jean' AND e.to_state='scored' AND substr(COALESCE(e.reason, ''), 1, ?)=?)) "
        "ORDER BY COALESCE(score, 0) DESC, id LIMIT ?", (threshold, len(REQUEUED), REQUEUED, limit))]


def _cv_auto(cfg: dict) -> bool:
    from .tailored_cv import _ccfg
    return bool(_ccfg(cfg)["auto"])


def _cv_wanted(job: dict) -> bool:
    """The job asked for a CV with its letter (Add a job with "Tailor my CV too" ticked)."""
    try:
        n = json.loads(job.get("notes") or "{}")
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(n, dict) and bool(n.get("want_cv"))


def tailor_cv(cfg: dict, prof, job: dict, jf: JobFacts, gaps: list, store=None, lang: str | None = None) -> dict:
    """The job's tailored CV (tailored_cv.py), as the notes keys it lives under. Never fails the letter: a problem
    is kept as tailored_cv_error and the card offers to build it again. A failed rebuild leaves the CV already
    built in place (no tailored_cv key), so the card and email applications still have it."""
    from . import tailored_cv
    if not tailored_cv._ccfg(cfg)["enabled"]:
        return {}
    try:
        return {"tailored_cv": tailored_cv.make(cfg, prof, job, jf, gaps, store, lang), "tailored_cv_error": None}
    except Exception as e:
        log.warning("tailored CV failed job %s: %s", job.get("id"), e)
        return {"tailored_cv_error": str(e)[:300]}


def rebuild_cv(db: DB, cfg: dict, job_id: int) -> dict:
    """Tailor CV on a card: a fresh tailored CV for one job (letter or not). Language follows the letter, else
    the ad."""
    job = dict(db.job(job_id))
    prof, store = master.get(), Store(cfg)
    f = _facts(job)
    jf = JobFacts.model_validate(f["job_facts"]) if f.get("job_facts") else grounding.extract(cfg, job)
    app_row = db.application(job_id)
    gaps = (json.loads(app_row["retrieval_json"] or "{}") or {}).get("gaps", []) if app_row else []
    lang = (app_row["lang"] if app_row else None) or None
    got = tailor_cv(cfg, prof, job, jf, gaps, store, lang)
    if got:
        cur = db.job(job_id)  # read again: the card may have changed notes while the CV was built
        try:
            notes = json.loads(cur["notes"] or "{}")
        except (json.JSONDecodeError, TypeError):
            notes = {}
        notes = notes if isinstance(notes, dict) else {}
        notes.update(got)
        db.update_job(job_id, notes=json.dumps(notes, ensure_ascii=False))
    return got


# ---------------- batch helpers (used by workers) ----------------

def prepare_batch(db: DB, cfg: dict, limit: int = 40) -> dict:
    out = {"prepared": 0, "filtered": 0, "relocation": 0, "errors": 0}
    wait_enrich = cfg.get("enrich", {}).get("enabled", True)
    picked = 0
    for j in db.in_state("queued", order="id", listed=True):  # no GPU time for ads already taken down
        if picked >= limit:
            break
        if wait_enrich and not j["enrich_json"] and _fresh(j["fetched_at"]) and \
                scoring.prefilter(dict(j), cfg)[0] and not rules.quick_language_block(dict(j), cfg):
            continue  # the main queue fetches its full text first (fallback: inline once it's 30 min old)
        picked += 1
        if _paused():
            out["paused"] = True
            break
        try:
            st = prepare(db, cfg, j["id"])
            _fail_cleared("prepare", j["id"])
            out["prepared"] += 1
            out[st] = out.get(st, 0) + 1
        except Exception as e:
            log.warning("prepare failed job %s: %s", j["id"], e)
            out["errors"] += 1
            if _ollama_down(e):
                out["ollama"] = "down"
                break
            _failed(db, "prepare", j["id"], e)
    return out


def score_batch(db: DB, cfg: dict, limit: int = 40) -> dict:
    out = {"scored": 0, "errors": 0}
    prof, store = master.get(), Store(cfg)
    for j in db.in_state("extracted", order="id", listed=True)[:limit]:
        if _paused():
            out["paused"] = True
            break
        try:
            score(db, cfg, j["id"], prof, store)
            _fail_cleared("score", j["id"])
            out["scored"] += 1
        except Exception as e:
            log.warning("score failed job %s: %s", j["id"], e)
            out["errors"] += 1
            if _ollama_down(e):
                out["ollama"] = "down"
                break
            _failed(db, "score", j["id"], e)
    return out


def refit(db: DB, cfg: dict) -> dict:
    """Apply the current work-mode/pay preference (fit.py) to jobs scored before it existed, or after the
    floor changed. Idempotent: the score before the adjustment is kept as score_reasons.base_score."""
    out = {"adjusted": 0, "filtered": 0, "flagged": 0}
    for j in db.in_state("scored", "needs_review"):
        job = dict(j)
        detail = json.loads(job["score_reasons"] or "{}") or {}
        f = _facts(job).get("job_facts")
        jf = JobFacts.model_validate(f) if f else None
        a = fit.assess(jf, job, cfg)
        base = detail.get("base_score", job["score"] or 0)
        detail.update(base_score=base, work_mode=a["mode"], salary_eur=a["salary"], fit=a["label"])
        if a["filter"]:
            app = db.application(job["id"]) if job["state"] == "needs_review" else None
            if app and app["edited_by_jean"]:
                flags = [x for x in detail.get("red_flags", []) if not str(x).startswith("fully on-site")]
                detail["red_flags"] = flags + [a["filter"]]
                db.update_job(job["id"], score_reasons=detail)
                out["flagged"] += 1
                continue
            detail["excluded"] = a["filter"]
            if a.get("kind_hidden"):
                detail["excluded_kind"] = a["kind_hidden"]
            if job["state"] == "needs_review":
                db.move(job["id"], "scored", reason="preference: " + a["filter"])
            db.move(job["id"], "filtered", reason=a["filter"], notes=a["filter"], score_reasons=json.dumps(
                detail, ensure_ascii=False))
            out["filtered"] += 1
            continue
        new = fit.apply(int(base), a)
        if new != job["score"] or "fit" not in json.loads(job["score_reasons"] or "{}"):
            db.update_job(job["id"], score=new, score_reasons=detail)
            out["adjusted"] += 1
    return out


# ---------------- who hires you (employer_kind.py): tags for older jobs, and your settings applied again ----------------

def tag_kinds(db: DB, cfg: dict, limit: int = 2000) -> dict:
    """Jobs without a current employer/contract tag get one (layers 1 to 4, plus the AI reading saved with the job
    if the job was read before). No AI call: a job is only hidden on a sure signal or the AI's own reading (hidden_by)."""
    rows = db.conn.execute("SELECT * FROM jobs WHERE kind_json IS NULL OR kind_json NOT LIKE ? ORDER BY id DESC LIMIT ?",
                           (f'%"v": {employer_kind.KIND_V},%', limit)).fetchall()
    n = 0
    for j in rows:
        job = dict(j)
        if employer_kind.stored_kind(job):
            continue
        jf = _facts(job).get("job_facts") or {}
        ai = {k: jf[k] for k in ("employer_kind", "contract_kind") if k in jf} or None
        db.update_job(job["id"], kind_json=employer_kind.to_json(employer_kind.refresh(job, cfg, ai)))
        n += 1
    return {"kind_tagged": n}


def retag(db: DB, cfg: dict, company: str | None = None) -> dict:
    """Your company list or a correction changed: tag the jobs again (all, or one company's; "" = none, only one job
    changed and it is already saved), then apply_kinds()."""
    n = 0
    target = employer_kind.norm_company(company) if company else None
    rows = [] if company == "" else db.conn.execute("SELECT * FROM jobs WHERE state <> 'submitted'").fetchall()
    for j in rows:
        job = dict(j)
        if target is not None and employer_kind.norm_company(job.get("company") or "") != target:
            continue
        new = employer_kind.to_json(employer_kind.refresh(job, cfg))
        if new != job.get("kind_json"):
            db.update_job(job["id"], kind_json=new)
            n += 1
    out = {"retagged": n}
    out.update(apply_kinds(db, cfg))
    return out


def apply_kinds(db: DB, cfg: dict) -> dict:
    """Hide / Score down / Show / Prefer, after you change them: scored jobs are adjusted (refit), and jobs hidden
    only because of a tag you no longer hide come back: to 'scored' when they were scored, else to the queue."""
    out = refit(db, cfg)
    back = 0
    from .states import IllegalTransition
    for j in db.in_state("filtered", order="id"):
        job = dict(j)
        try:
            back += _restore_kind(db, cfg, job)
        except IllegalTransition:  # the job moved meanwhile (you brought it back, a worker took it): leave it
            continue
    out["restored"] = back
    return out


def _restore_kind(db: DB, cfg: dict, job: dict) -> int:
    """One job hidden by an employer-type tag: back to 'scored' or the queue if you no longer hide that tag."""
    detail = json.loads(job["score_reasons"] or "{}") or {}
    if not detail.get("excluded_kind"):
        return 0
    kind = employer_kind.stored_kind(job) or employer_kind.refresh(job, cfg)
    if employer_kind.hidden_by(kind, cfg):
        return 0
    detail.pop("excluded", None)
    detail.pop("excluded_kind", None)
    f = _facts(job).get("job_facts")
    if f and "base_score" in detail:
        a = fit.assess(JobFacts.model_validate(f), job, cfg)
        if a["filter"]:  # still filtered, for another reason (pay, work mode)
            detail["excluded"] = a["filter"]
            db.update_job(job["id"], score_reasons=detail, notes=a["filter"])
            return 0
        detail.update(work_mode=a["mode"], salary_eur=a["salary"], fit=a["label"])
        db.move(job["id"], "scored", reason="your employer-type settings changed", only_from=("filtered",),
                score=fit.apply(int(detail["base_score"]), a), score_reasons=json.dumps(detail, ensure_ascii=False))
    else:
        db.move(job["id"], "queued", reason="your employer-type settings changed", only_from=("filtered",),
                score_reasons=json.dumps(detail, ensure_ascii=False) if detail else None)
    return 1


def recover_interrupted(db: DB, max_age_min: float = 30) -> int:
    """A job left in 'generated' (worker killed or PC rebooted mid-letter) is otherwise never picked up again.
    Send it back to 'scored' so the next batch redrafts it. Only jobs untouched for max_age_min are moved."""
    from datetime import datetime, timedelta, timezone
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max_age_min)
    n = 0
    for j in db.in_state("generated", order="id"):
        try:
            ts = datetime.fromisoformat(j["updated_at"] or "")
        except ValueError:
            ts = None
        if ts and ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts and ts > cutoff:
            continue
        last = db.conn.execute("SELECT from_state, actor FROM job_events WHERE job_id=? AND to_state='generated' "
                               "ORDER BY id DESC LIMIT 1", (j["id"],)).fetchone()
        if last and _keep_old_letter(db, j["id"], last["from_state"]):
            n += 1
            continue
        actor = last["actor"] if last else "system"
        if db.try_move(j["id"], "failed", reason="generation interrupted") and \
                db.try_move(j["id"], "scored", actor=actor, reason=f"{REQUEUED}after interrupted generation"):
            n += 1
    if n:
        log.info("requeued %s job(s) left in 'generated' by an interrupted run", n)
    return n


def generate_batch(db: DB, cfg: dict, limit: int | None = None) -> dict:
    cap = limit or cfg.get("limits", {}).get("max_drafts_per_run", 8)
    th = _th(cfg)["draft"]
    out = {"generated": 0, "needs_review": 0, "failed": 0}
    prof, store = master.get(), Store(cfg)
    for jid in letters_due(db, th, cap):
        if _paused():
            out["paused"] = True
            break
        # phase 1: letters and screening answers only, so the writer model stays loaded for the whole batch
        st = generate(db, cfg, jid, prof, store, defer_check=True)
        out["generated"] += 1
        out[st] = out.get(st, 0) + 1
        if st == "scored":  # requeued (paused, or Ollama stopped): don't try the next letters now
            if _paused():
                out["paused"] = True
            else:
                out["ollama"] = "down"
            break
    # phase 2: the second-opinion checks for every letter written above (and any left from a paused batch),
    # with the checker model loaded once, instead of writer -> checker -> writer for every letter
    if out.get("ollama") != "down":
        out["checked"] = check_pending(db, cfg, prof)
    return out


def check_pending(db: DB, cfg: dict, prof=None) -> int:
    """Letters waiting for review whose second-opinion check was deferred (validation.checker == "pending")."""
    prof = prof or master.get()
    n = 0
    if not llm.reachable(cfg):  # the check would only record "not run"; keep it pending for the next tick
        return 0
    for j in db.in_state("needs_review", order="id"):
        if _paused():
            break
        app = db.application(j["id"])
        if not app or app["edited_by_jean"]:
            continue
        try:
            v = json.loads(app["validation_json"] or "{}") or {}
        except (json.JSONDecodeError, TypeError):
            continue
        if v.get("checker") != "pending" or not app["letter_json"]:
            continue
        try:
            lang = (app["lang"] if "lang" in app.keys() else None) or "en"
            nv = grounding.check_later(cfg, prof, json.loads(app["letter_json"]), v, dict(j), lang)
        except Exception as e:  # the letter already passed the deterministic checks; try again next tick
            log.warning("deferred check failed job %s: %s", j["id"], e)
            continue
        # the user may have edited and re-checked the letter while the check ran: never overwrite that result
        upd = nv.pop("letter_update", None)
        if upd:  # the doubted sentences were taken out: store the shorter letter with its new checks
            cur = db._write("UPDATE applications SET validation_json=?, validation_score=?, letter_json=?, "
                            "letter_text=? WHERE id=? AND COALESCE(edited_by_jean, 0)=0 AND letter_json=?",
                            (json.dumps(nv, ensure_ascii=False), nv["score"],
                             json.dumps(upd["letter_json"], ensure_ascii=False), upd["text"], app["id"],
                             app["letter_json"]))
        else:
            cur = db._write("UPDATE applications SET validation_json=?, validation_score=? "
                            "WHERE id=? AND COALESCE(edited_by_jean, 0)=0 AND letter_json=?",
                            (json.dumps(nv, ensure_ascii=False), nv["score"], app["id"], app["letter_json"]))
        n += cur.rowcount
    return n


def draft_job(db: DB, cfg: dict, cv: str | None, job_id: int) -> bool:
    """Dashboard 'Draft' / 'Redraft' button: run grounded generation now for one job."""
    job = db.job(job_id)
    if job["state"] in ("queued",):
        prepare(db, cfg, job_id)
    if db.job(job_id)["state"] == "extracted":
        score(db, cfg, job_id)
    return generate(db, cfg, job_id, actor="jean") == "needs_review"


CALIBRATION = 2  # bump when scoring.calibrate changes: stored scores are worked out again once


def recalibrate_scores(db: DB, cfg: dict, prof=None, marker=None) -> int:
    """Jobs scored before calibration (QA S9: 13 of the top 14 said 100) get their score worked out again from what
    was stored (the AI's own score, coverage, gaps, level), and their notes checked (S10), once. No AI call."""
    from pathlib import Path
    marker = Path(marker) if marker else DATA / f"score_calibration_v{CALIBRATION}"
    if marker.exists():
        return 0
    try:
        prof = prof or master.get()
    except Exception:
        prof = None
    wanted = (cfg.get("targets") or {}).get("seniority")
    n = 0
    for job in db.conn.execute("SELECT * FROM jobs WHERE score IS NOT NULL AND score_reasons LIKE '%llm_score%'"):
        job = dict(job)
        try:
            d = json.loads(job["score_reasons"] or "{}") or {}
            if d.get("calibrated", 0) >= CALIBRATION:
                continue
            jf = JobFacts.model_validate(_facts(job).get("job_facts") or {})
            level = jf.seniority if jf.seniority in scoring.LEVELS else d.get("seniority")
            if level not in scoring.LEVELS:
                level = scoring.title_level(job.get("title") or "")
            if prof is not None:
                gaps = [g for g in d.get("gaps") or [] if not scoring.language_met(g, prof)]
                d["gaps"] = gaps
                for k in ("reasons", "red_flags"):
                    d[k] = scoring.check_notes(d.get(k) or [], prof, k)
                d["reasons"], d["red_flags"] = scoring.sort_notes(d.get("reasons"), d.get("red_flags"))
            base = scoring.calibrate(d.get("llm_score", job["score"]), d.get("keyword_bonus", 0),
                                     d.get("coverage", 1.0), d.get("gaps"), level, wanted)
            a = fit.assess(jf, job, cfg)
            d.update(base_score=base, calibrated=CALIBRATION)
            db.update_job(job["id"], score=fit.apply(base, a), score_reasons=d)
            n += 1
        except Exception as e:  # one odd row never stops the rest
            log.info("recalibrating job %s: %s", job.get("id"), type(e).__name__)
    try:
        marker.write_text(str(n), encoding="utf-8")
    except OSError:
        pass
    if n:
        log.info("recalibrated %d fit scores", n)
    return n


LETTER_CHECK = 1  # bump when the letter checks change (QA S11/S12): letters waiting for review are rewritten once


def letter_needs_recheck(app_row, min_words: int) -> bool:
    """A letter written before the stricter checks: it still has a sentence the checker doubts, or is too short."""
    if app_row is None:
        return False
    try:
        v = json.loads(app_row["validation_json"] or "{}") or {}
    except (TypeError, ValueError):
        v = {}
    import re as _re
    doubted = any(isinstance(x, str) and _re.search(r"checker doubts it|el verificador lo duda", x)
                  for x in v.get("soft") or [])
    return doubted or len((app_row["letter_text"] or "").split()) < int(min_words * 0.8)


def recheck_letters(db: DB, cfg: dict, limit: int = 2, marker=None, gen=None) -> int:
    """Letters written before the S11/S12 fixes (QA R2) are rewritten with the new checks, a few per tick, once each.
    The job stays in To review with its old letter until the new one is ready; a failed rewrite keeps the old one."""
    from pathlib import Path
    marker = Path(marker) if marker else DATA / f"letter_check_v{LETTER_CHECK}.json"
    try:
        state = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if state.get("finished"):
        return 0
    done = set(state.get("done") or [])
    min_words = int((grounding._gcfg(cfg).get("words") or [150])[0])
    todo = [j["id"] for j in db.in_state("needs_review", listed=True)
            if j["id"] not in done and letter_needs_recheck(db.application(j["id"]), min_words)]
    gen = gen or (lambda jid: _rewrite_keeping_old(db, cfg, jid))
    n = 0
    for jid in todo[:limit]:
        done.add(jid)  # recorded first: a rewrite that crashes is not tried again and again
        _save_marker(marker, {"done": sorted(done)})
        try:
            gen(jid)
            n += 1
        except Exception as e:
            log.info("rechecking the letter of job %s: %s", jid, type(e).__name__)
    if len(todo) <= limit:
        _save_marker(marker, {"done": sorted(done), "finished": True})
    if n:
        log.info("rewrote %d older letters with the new checks", n)
    return n


def _rewrite_keeping_old(db: DB, cfg: dict, job_id: int) -> str:
    """Write the letter again; if the new one can't pass the checks, the letter you had stays in To review."""
    old, notes = db.application(job_id), db.job(job_id)["notes"]
    res = generate(db, cfg, job_id, actor="system")
    if res == "needs_review" or old is None:
        return res
    db._write("DELETE FROM applications WHERE job_id=? AND id>?", (job_id, old["id"]))
    if db.job(job_id)["state"] == "failed":
        db.try_move(job_id, "generated", reason="recheck: the new letter didn't pass, keeping the previous one")
    if db.job(job_id)["state"] == "generated":
        db.try_move(job_id, "needs_review", reason="recheck: kept the previous letter", notes=notes)
    return db.job(job_id)["state"]


def _save_marker(path, data: dict) -> None:
    try:
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass
