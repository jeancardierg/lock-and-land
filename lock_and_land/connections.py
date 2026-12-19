"""Everything the Configuration page shows and does: sign-in state per source, keychain, database encryption,
disk encryption, Ollama models, and importing an older install. No secret value is ever returned by status()."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from . import secrets, sqldb, telegram_setup
from .errors import describe
from .config import DATA, HOME, ROOT, app_config_dir, env, load_config
from .legacy import db_file

log = logging.getLogger(__name__)
_gmail_cache: dict = {"t": 0.0, "v": None}
_jobs: dict[str, dict] = {}
WINDOW_HOOK = None  # set by the desktop app: shows a page in the app window
QUIT_HOOK = None  # set by the desktop app: quit(ask_ollama=True) — the window's X when you choose Quit
QUIT_STATUS = None  # set by the desktop app while quitting: () -> {remaining, sending, waiting}
QUIT_NOW_HOOK = None  # set by the desktop app: the Stopping window's Quit now button
MENU_HOOK = None  # set by the desktop app: rebuilds the tray menu (after the language changed on a page)
INSTALL_HOOK = None  # set by the desktop app: install the downloaded update (safe quit, then the installer)
RESTART_HOOK = None  # set by the desktop app: restarts it (used after a data-folder change)  # background actions (gmail sign-in, model pulls): name -> {state, detail}

# What each job source really supports. Shown on the page so nobody expects a LinkedIn login.
SOURCES = {
    "adzuna": {"name": "Adzuna", "auth": "api_key",
               "paid": True,
               "note": "Optional, paid: the free trial is 25 calls, then Adzuna wants a paid plan. Off unless you turn "
                       "it on; everything else here is free."},
    "remotive": {"name": "Remotive", "auth": "public", "note": "Free job site, nothing to sign in to."},
    "arbeitnow": {"name": "Arbeitnow", "auth": "public", "note": "Free job site, nothing to sign in to."},
    "jobtech": {"name": "JobTech (Sweden)", "auth": "public",
                "note": "Sweden's public employment service. Free, nothing to sign in to."},
    "jooble": {"name": "Jooble", "auth": "api_key", "secret": "JOOBLE_API_KEY",
               "note": "Many job sites of your country in one search. Free key per country site (about 100 "
                       "calls/day): request the key for the country you live in."},
    "himalayas": {"name": "Himalayas", "auth": "public", "note": "Free remote-jobs site, no key. Checked once a day."},
    "jobicy": {"name": "Jobicy", "auth": "public", "note": "Free remote-jobs site, no key. Checked once a day."},
    "weworkremotely": {"name": "We Work Remotely", "auth": "public", "note": "Free remote-jobs site, no key."},
    "remoteok": {"name": "RemoteOK", "auth": "public", "note": "Free remote-jobs site, no key. Checked twice a day."},
    "hnhiring": {"name": "HN Who's Hiring", "auth": "public",
                 "note": "The monthly Hacker News hiring thread. Free, no key. Mostly tech and startups."},
    "themuse": {"name": "The Muse", "auth": "public", "secret": "MUSE_API_KEY", "optional_key": True,
                "note": "Every kind of job, mostly US and some Europe. No key needed. The Muse closed its free "
                        "jobs API in November 2026, so it is paused and checked once a day in case it comes back."},
    "careerjet": {"name": "Careerjet", "auth": "api_key", "secret": "CAREERJET_API_KEY",
                  "note": "Every sector, about 70 countries: searches the country you live in and the ones you'd "
                          "move to. Free publisher key: sign up at careerjet.com/partners (Publisher)."},
    "findwork": {"name": "Findwork", "auth": "api_key", "secret": "FINDWORK_API_KEY",
                 "note": "Mostly tech jobs from several boards. Free key: create an account at findwork.dev, the key is "
                         "on your account page."},
    "getonbrd": {"name": "Get on Board (Latin America)", "auth": "public",
                 "note": "Tech and digital jobs in Latin America, many remote. Free, no key; each job links to "
                         "Get on Board, where you apply."},
    "usajobs": {"name": "USAJOBS (US federal jobs)", "auth": "api_key", "secret": "USAJOBS_API_KEY",
                "note": "US government jobs. Free key: request it at developer.usajobs.gov with your email, then "
                        "save the key and that email here."},
    "nav": {"name": "NAV (Norway)", "auth": "public", "secret": "NAV_API_TOKEN", "optional_key": True,
            "note": "Norway's public job feed (arbeidsplassen.no). Free and needs no account: it uses NAV's "
                    "public token. If you have your own NAV token, you can save it here instead."},
    "ba_jobsuche": {"name": "Bundesagentur Jobsuche (Germany)", "auth": "public",
                    "note": "Germany's public job board. Off unless you turn it on: it has no official API, only "
                            "the shared ID its own app uses, so it may stop working without notice."},
    "tyomarkkinatori": {"name": "Työmarkkinatori (Finland)", "auth": "api_key", "secret": "TMT_API_KEY",
                        "untested": True,  # never run against the real API yet
                        "note": "Finland's public job market. Free, but you ask KEHA-keskus for access first: accept "
                                "the terms and send the activation notice at tyomarkkinatori.fi (Työpaikkailmoitusten "
                                "rajapinnat). Save what they send you here. Off unless you turn it on."},
    "workingnomads": {"name": "Working Nomads", "auth": "public", "note": "Free remote-jobs site, no key."},
    "watchlist": {"name": "Company watchlist", "auth": "public",
                  "note": "Greenhouse / Lever / Ashby / Workable / SmartRecruiters boards of the companies listed in "
                          "config.yaml (sources.watchlist)."},
    "job_alerts": {"name": "Job-alert emails (Indeed, StepStone, InfoJobs...)", "auth": "via_gmail",
                   "note": "Reads the job-alert emails these sites send you. The sites are never visited or "
                           "logged in to: create an alert on each site once (links below), then their emails "
                           "land in Gmail and the jobs show up here."},
    "linkedin_alerts": {"name": "LinkedIn job alerts", "auth": "via_gmail",
                        "note": "Read from LinkedIn alert emails in Gmail. LinkedIn itself is never logged in to "
                                "or automated (no API for individuals, and automation risks a ban)."},
}


# ---------------- background actions ----------------

def _run_bg(name: str, fn) -> dict:
    cur = _jobs.get(name)
    if cur and cur["state"] == "running":
        return cur

    def wrap():
        try:
            _jobs[name] = {"state": "running", "detail": "", "t": time.time()}
            detail = fn()
            _jobs[name] = {"state": "done", "detail": detail or "", "t": time.time()}
        except Exception as e:
            log.exception("%s failed", name)
            _jobs[name] = {"state": "failed", "detail": f"{type(e).__name__}: {e}", "t": time.time()}
        _gmail_cache["t"] = 0.0
        _ollama_cache.clear()   # a pull or a start changes what Ollama has: check it again on the next open

    _jobs[name] = {"state": "running", "detail": "", "t": time.time()}
    threading.Thread(target=wrap, name=f"bg-{name}", daemon=True).start()
    return _jobs[name]


def job(name: str) -> dict:
    return _jobs.get(name) or {"state": "idle", "detail": ""}


_cv_fill: dict = {}


def cv_fill_start(text: str, cfg: dict) -> dict:
    """Read criteria from a CV on a background thread (the 7B model can take a minute on a cold start), so the
    page shows progress instead of one long request. Poll cv_fill_state()."""
    from . import cv_criteria
    if not text or len(text.strip()) < 80:
        raise ValueError("Add your CV first: choose the file or paste its text.")
    _cv_fill.clear()

    def go():
        _cv_fill["result"] = cv_criteria.extract(text, cfg)
        return "read"
    st = _run_bg("cv_fill", go)
    return {**st, "started": st.get("t", time.time())}


def cv_fill_state() -> dict:
    st = dict(job("cv_fill"))
    if st.get("state") == "done":
        st["result"] = _cv_fill.get("result")
    st["elapsed"] = round(time.time() - st["t"]) if st.get("t") else 0
    return st


# ---------------- Gmail ----------------

def gmail_state(cfg: dict, refresh: bool = False) -> dict:
    from . import gmail, status
    if (cfg.get("mail") or {}).get("backend") == "imap":
        return _imap_state(cfg, refresh)
    if refresh or time.time() - _gmail_cache["t"] > 600 or _gmail_cache["v"] is None:
        _gmail_cache.update(t=time.time(), v=gmail.check())
    v = dict(_gmail_cache["v"])
    st = status.gmail_status(cfg)
    v.update(backend="gmail_api", testing_mode=bool((cfg.get("gmail") or {}).get("testing_mode", True)),
             expires_at=st["expires_at"].isoformat() if st.get("expires_at") else None, signin=job("gmail_signin"))
    if v["state"] == "ok" and st["state"] == "expiring":
        v["state"] = "expiring"
    return v


def gmail_signin() -> dict:
    from . import gmail

    def go():
        try:
            gmail.sign_in()
        except Exception as e:
            raise RuntimeError(explain_oauth_error(e)) from e
        return "signed in"
    return _run_bg("gmail_signin", go)


def explain_oauth_error(e: Exception) -> str:
    """Google sign-in failures in plain words, with the fix."""
    t = f"{type(e).__name__}: {e}"
    low = t.lower()
    if "access_denied" in low or "accessdenied" in low:
        return ("Google blocked the sign-in. If the Google app belongs to someone else, they must add your Gmail "
                "address as a test user first. Or use the App password way instead: it doesn't need that.")
    if "timeout" in low or "timed out" in low:
        return "The Google tab wasn't finished within 10 minutes. Press Sign in with Google and try again."
    if "mismatching_state" in low or "csrf" in low:
        return "The sign-in got mixed up with an older Google tab. Close the Google tabs and press Sign in again."
    if "invalid_client" in low or "unauthorized_client" in low:
        return "Google doesn't recognise this app's client file. Load a fresh Desktop app client JSON."
    if "connection" in low or "network" in low:
        return "Couldn't reach Google. Check the internet connection and try again."
    return "Google sign-in didn't finish: " + t


# ---------------- Gmail with an app password (the easy way) ----------------

_imap_cache: dict = {"t": 0.0, "v": None, "k": None}
EMAIL_OK = r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"


def _imap_state(cfg: dict, refresh: bool = False) -> dict:
    from . import mailimap
    email = str((cfg.get("profile") or {}).get("email") or "")
    if email == "you@gmail.com":
        email = ""
    base = {"backend": "imap", "email": email or None, "has_client": _has_client()}
    if not env("GMAIL_APP_PASSWORD"):
        return {**base, "state": "missing", "detail": "Add a Gmail app password"}
    if not email:
        return {**base, "state": "missing", "detail": "Type your Gmail address"}
    key = (email, secrets.get("GMAIL_APP_PASSWORD"))
    if refresh or _imap_cache["k"] != key or time.time() - _imap_cache["t"] > 1800:
        try:
            mailimap.test_login(email, env("GMAIL_APP_PASSWORD"))
            v = {"state": "ok", "detail": ""}
        except Exception as e:
            log.warning("Gmail app password check failed: %s", e)
            auth = "authenticat" in str(e).lower() or "credentials" in str(e).lower() \
                or "password" in str(e).lower()
            v = {"state": "expired" if auth else "error", "detail": mailimap.explain(e)}
        _imap_cache.update(t=time.time(), v=v, k=key)
    return {**base, **_imap_cache["v"]}


def _has_client() -> bool:
    try:
        from . import gmail
        return bool(gmail.client_config())
    except Exception:
        return False


def _edit_config(fn) -> None:
    """Change config.yaml through fn(raw), keeping a dated backup (same as the criteria page)."""
    from . import criteria
    from .config import edit_config
    path = criteria.config_path()
    if not path.exists():
        ensure_home()
    with edit_config(path) as raw:
        fn(raw)


# ---------------- Notifications: which events, which channel, how often ----------------

def notify_prefs(cfg: dict | None = None) -> dict:
    from . import notify
    p = notify.prefs(cfg if cfg is not None else load_config())
    p["modes"] = list(notify.MODES)
    return p


def set_notify_prefs(body: dict) -> dict:
    """Save the Notifications card. Unknown events/modes are refused, times must be HH:MM."""
    import re
    from . import notify
    if not isinstance(body.get("events") or {}, dict) or not isinstance(body.get("quiet_hours") or {}, dict):
        raise ValueError("events and quiet_hours are groups of fields")
    events = {}
    for k, v in (body.get("events") or {}).items():
        if k not in notify.EVENTS or not isinstance(v, dict):
            raise ValueError(f"Unknown alert {k!r}")
        events[k] = {}
        for ch in notify.CHANNELS:
            m = v.get(ch)
            if m is None:
                continue
            allowed = ("daily", "off") if k == "daily_summary" else notify.MODES
            if m not in allowed:
                raise ValueError(f"{notify.EVENTS[k][0]}: choose one of {', '.join(allowed)}")
            events[k][ch] = m
    hhmm = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
    q = body.get("quiet_hours") or {}
    for t in (body.get("digest_time"), q.get("start"), q.get("end")):
        if t is not None and not hhmm.fullmatch(str(t)):
            raise ValueError("Times look like 08:00 or 22:30")
    score = body.get("strong_score")
    if score is not None:
        try:
            score = int(score)
        except (TypeError, ValueError):
            raise ValueError("The score is a number from 0 to 100")
        if not 0 <= score <= 100:
            raise ValueError("The score is a number from 0 to 100")

    def fn(raw):
        if not isinstance(raw.get("notify"), dict):
            raw["notify"] = {}
        n = raw["notify"]
        if events:
            cur = n.get("events") if isinstance(n.get("events"), dict) else {}
            for k, v in events.items():
                cur[k] = {**(cur.get(k) if isinstance(cur.get(k), dict) else {}), **v}
            n["events"] = cur
        if body.get("digest_time") is not None:
            n["digest_time"] = body["digest_time"]
        if score is not None:
            n["strong_score"] = score
        if q:
            cur = n.get("quiet_hours") if isinstance(n.get("quiet_hours"), dict) else {}
            for key in ("enabled", "start", "end"):
                if key in q:
                    cur[key] = bool(q[key]) if key == "enabled" else q[key]
            n["quiet_hours"] = cur
    _edit_config(fn)
    return {"ok": True, "notify": notify_prefs()}


# ---------------- Employer review links (hover card on company names) ----------------

def review_links_state(cfg: dict | None = None) -> dict:
    from . import company_links
    return {**company_links.settings(cfg if cfg is not None else load_config()), "names": company_links.SITES}


def set_review_links(body: dict) -> dict:
    """Save the Employer review links card. Unknown sites, places or values are refused."""
    from . import company_links
    clean = company_links.validate(body)

    def fn(raw):
        raw["review_links"] = clean
    _edit_config(fn)
    return {"ok": True, "review_links": review_links_state()}


def set_listing_check(body: dict) -> dict:
    """Configuration -> Job sites -> "Check whether ads are still listed" (listing.py)."""
    on = body.get("check")
    if not isinstance(on, bool):
        raise ValueError("check must be true or false")

    def fn(raw):
        raw["listing"] = {**(raw.get("listing") or {}), "check": on}
    _edit_config(fn)
    return {"ok": True, "listing": {"check": on}}


# ---------------- Updates: the check against the public repo's releases ----------------

def _updates_view(cfg: dict) -> dict:
    from . import updater
    try:
        from . import updater_install
        v = updater.view(cfg)
        v.update(updater_install.view_extra(cfg))
        v["can_install"] = v["can_install"] and INSTALL_HOOK is not None
        return v
    except Exception as e:  # the page must open even if the state file is odd
        log.warning("updates view: %s", e)
        return {"current": updater.current(), "disabled": "error", "settings": updater.settings(cfg)}


def set_update_prefs(body: dict) -> dict:
    from . import updater
    clean = updater.validate_settings(body)

    def fn(raw):
        raw["updates"] = clean
    _edit_config(fn)
    return {"ok": True, "updates": updater.view(load_config())}


def check_updates() -> dict:
    from . import updater
    cfg = load_config()
    info = updater.check(cfg, force=True)
    updater.maybe_notify(cfg, info)
    return {"ok": True, "updates": info}


def download_update() -> dict:
    from . import updater_install
    return updater_install.start_download(load_config())


def install_update() -> dict:
    """Install now. Errors (no download, database check failed, an email being sent) come back as ValueError."""
    from . import updater_install
    if INSTALL_HOOK is None:
        raise ValueError("Installing needs the desktop app")
    try:
        INSTALL_HOOK()
    except updater_install.InstallError as e:
        raise ValueError(str(e)) from e
    return {"ok": True}


def install_update_on_quit(on: bool) -> dict:
    from . import updater_install
    return updater_install.set_install_on_quit(on)


def skip_update(version: str) -> dict:
    from . import updater
    updater.skip(version)
    return {"ok": True, "updates": updater.view(load_config())}


def gmail_app_password(email: str, password: str) -> dict:
    """Test the address + app password against Gmail, and only then save them and switch mail to IMAP."""
    import re
    from . import mailimap
    email = (email or "").strip()
    pw = mailimap.clean_password(password)
    if not re.match(EMAIL_OK, email):
        raise ValueError("Type your full Gmail address, like name@gmail.com.")
    if not pw:
        raise ValueError("Paste the app password first (16 letters from Google).")
    if not re.fullmatch(r"[A-Za-z]{16}", pw):
        raise ValueError("An app password is exactly 16 letters (Google shows it in four groups of four). "
                         f"What you pasted has {len(pw)} characters: copy it again from Google's window. "
                         "Your normal Google password won't work here.")
    try:
        mailimap.test_login(email, pw)
    except Exception as e:
        raise ValueError(mailimap.explain(e)) from e
    from .desktop.confirm import ask
    if not ask("Send and read mail with this Gmail address and app password?",
               f"Address: {email}\nOnly say Yes if you just pasted them yourself."):
        raise ValueError("Not confirmed on this computer. Nothing was changed.")
    secrets.set("GMAIL_APP_PASSWORD", pw)

    def upd(raw):
        raw.setdefault("mail", {})["backend"] = "imap"
        raw.setdefault("profile", {})["email"] = email
    _edit_config(upd)
    _imap_cache.update(t=time.time(), v={"state": "ok", "detail": ""}, k=(email, pw))
    _gmail_cache["t"] = 0.0
    return {"ok": True, "email": email}


def gmail_mode(mode: str) -> dict:
    """Switch between the app password ('imap') and Google sign-in ('gmail_api')."""
    if mode not in ("imap", "gmail_api"):
        raise ValueError("mode must be imap or gmail_api")
    _edit_config(lambda raw: raw.setdefault("mail", {}).__setitem__("backend", mode))
    _gmail_cache["t"] = 0.0
    return {"ok": True, "backend": mode}


def gmail_forget_app_password() -> dict:
    secrets.delete("GMAIL_APP_PASSWORD")
    _imap_cache.update(t=0.0, v=None, k=None)
    return {"ok": True}


# ---------------- free job-board keys: test right after saving ----------------

KEY_HELP = {
    "jooble": "Jooble sends the key by email after you fill in the form; it's a long mix of letters, numbers and "
              "dashes. Copy it again from that email.",
    "careerjet": "Use the API key from your Careerjet publisher account page (not your password).",
    "findwork": "Use the API key from your findwork.dev account page (not your password).",
    "usajobs": "Use the key USAJOBS emailed you, and exactly the email address you requested it with.",
}


def source_test(key: str, cfg: dict | None = None) -> dict:
    """One small request to check a saved key. {'ok': bool, 'detail': plain words}."""
    from .sources.base import UA
    cfg = cfg or load_config()
    k = {"jooble": "JOOBLE_API_KEY", "careerjet": "CAREERJET_API_KEY", "findwork": "FINDWORK_API_KEY",
         "usajobs": "USAJOBS_API_KEY"}.get(key)
    if not k:
        return {"ok": True, "detail": "nothing to test"}
    val = env(k).strip()
    if not val:
        return {"ok": False, "detail": "No key saved yet."}
    try:
        if key == "jooble":
            from .sources import jooble
            todo = jooble.plan(cfg)
            ep = todo[0][1] if todo else ((cfg.get("sources") or {}).get("jooble") or {}).get(
                "endpoint", "https://es.jooble.org/api/")
            val = todo[0][2] if todo else val
            r = requests.post(ep.rstrip("/") + "/" + val, json={"keywords": "engineer", "page": 1, "ResultOnPage": 1},
                              headers={"User-Agent": UA, "Content-Type": "application/json"}, timeout=20)
        elif key == "careerjet":
            from .sources.careerjet import URL, _ip, plan
            todo = plan(cfg)
            r = requests.get(URL, params={"locale_code": todo[0][0] if todo else "es_ES", "keywords": "engineer", "page_size": 1,
                                          "user_ip": _ip(), "user_agent": UA},
                             auth=(val, ""), headers={"User-Agent": UA}, timeout=20)
        elif key == "usajobs":
            from .sources import usajobs
            if not env("USAJOBS_EMAIL"):
                return {"ok": False, "detail": "Also save the email you registered the key with."}
            r = requests.get(usajobs.URL, params={"Keyword": "nurse", "ResultsPerPage": 1}, headers=usajobs.headers(),
                             timeout=20)
        else:
            from .sources.findwork import URL
            r = requests.get(URL, params={"search": "engineer"},
                             headers={"User-Agent": UA, "Authorization": f"Token {val}"}, timeout=20)
    except requests.RequestException:
        return {"ok": False, "detail": "Couldn't reach the job board. Check the internet connection and press Test."}
    if r.status_code in (401, 403, 404):
        return {"ok": False, "detail": "The job board didn't accept this key. " + KEY_HELP[key]}
    if r.status_code == 429:
        return {"ok": True, "detail": "Key accepted, but today's free limit is used up. It works again tomorrow."}
    if r.status_code >= 400:
        return {"ok": False, "detail": f"The job board answered with an error ({r.status_code}). Try Test again later."}
    return {"ok": True, "detail": "Key works."}


# ---------------- recovery key saved? ----------------

RECOVERY_SAVED = "recovery_key_saved.txt"


def recovery_saved() -> bool:
    return (DATA / RECOVERY_SAVED).exists()


def mark_recovery_saved() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / RECOVERY_SAVED).write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    return {"ok": True}


# ---------------- Adzuna ----------------

def adzuna_test(cfg: dict) -> dict:
    a = (cfg.get("sources") or {}).get("adzuna") or {}
    country = (a.get("countries") or ["es"])[0]
    r = requests.get(f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
                     params={"app_id": env("ADZUNA_APP_ID"), "app_key": env("ADZUNA_APP_KEY"),
                             "results_per_page": 1, "what": "it"}, timeout=20)
    if r.status_code in (401, 403):
        return {"ok": False, "detail": "Adzuna rejected the keys"}
    r.raise_for_status()
    return {"ok": True, "detail": f"{r.json().get('count', 0)} jobs visible"}


# ---------------- Ollama ----------------

_OLLAMA_TTL = 15.0   # seconds a model check stays fresh for the Configuration page
_OLLAMA_TTL_DOWN = 2.0   # ...and when Ollama didn't answer, so it shows as ready soon after it starts answering
_ollama_cache: dict = {}   # {"key", "t", "value", "busy"}: the last check, so opening the page doesn't wait on it
_ollama_lock = threading.Lock()


def _ollama_check(cfg: dict) -> dict:
    from . import llm
    try:
        # installed() raises when Ollama doesn't answer in time (e.g. busy starting right after an update): that is
        # "down" for now, not "every model missing", which showed a false "Models to download" banner
        missing = llm.missing_models(cfg, names=llm.installed(cfg))
        return {"state": "ok" if not missing else "missing_models", "missing": missing, "host": llm.host(cfg)}
    except Exception as e:
        return {"state": "down", "missing": [], "host": llm.host(cfg), "detail": describe(e)}


def forget_ollama_state() -> None:
    with _ollama_lock:
        if not _ollama_cache.get("busy"):
            _ollama_cache.clear()


def ollama_state(cfg: dict) -> dict:
    """Ollama's state for the Configuration page. Asking Ollama for its model list can take seconds (Ollama busy
    loading a model, localhost answering on IPv6 first), so the last answer is reused: only the very first check
    waits, and an old answer is shown while a fresh one is fetched in the background."""
    from . import llm
    key = (llm.host(cfg), tuple(llm.configured_model(cfg, t) for t in ("writer", "extractor", "checker", "embed")))
    with _ollama_lock:
        hit = _ollama_cache.get("value") if _ollama_cache.get("key") == key else None
        ttl = _OLLAMA_TTL_DOWN if hit is not None and hit.get("state") == "down" else _OLLAMA_TTL
        stale = hit is None or time.monotonic() - _ollama_cache.get("t", 0.0) > ttl
        start = hit is not None and stale and not _ollama_cache.get("busy")
        if start:
            _ollama_cache["busy"] = True

    def refresh():
        value = _ollama_check(cfg)
        with _ollama_lock:
            _ollama_cache.update(key=key, t=time.monotonic(), value=value, busy=False)
        return value
    if hit is None:
        hit = refresh()
    elif start:
        threading.Thread(target=refresh, name="ollama-check", daemon=True).start()
    out = dict(hit, pull=job("ollama_pull"))
    if out["state"] != "down":
        out["fallbacks"] = llm.fallbacks()
    return out


def ollama_pull(cfg: dict) -> dict:
    from . import llm

    def go():
        todo = llm.missing_models(cfg)
        for i, m in enumerate(todo, 1):
            _jobs["ollama_pull"]["detail"] = f"pulling {m} ({i}/{len(todo)})"
            with requests.post(f"{llm.host(cfg)}/api/pull", json={"name": m, "stream": True}, stream=True,
                               timeout=(10, 3600)) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    try:
                        ev = json.loads(line or b"{}")
                    except ValueError:
                        continue
                    if ev.get("error"):
                        raise RuntimeError(f"{m}: {ev['error']}")
                    if ev.get("total") and ev.get("completed") is not None:
                        pct = int(ev["completed"] * 100 / ev["total"])
                        _jobs["ollama_pull"]["detail"] = f"pulling {m} ({i}/{len(todo)}): {pct}%"
        return "models ready"
    return _run_bg("ollama_pull", go)


def ai_advice(cfg: dict, refresh: bool = False) -> dict:
    """Local AI card: this computer's hardware, Ollama's state and the suggested models per task."""
    from . import ai_advisor, hardware, llm
    hw = hardware.detect(refresh=refresh)
    oi = hardware.ollama_info(llm.host(cfg))
    current = {t: llm.configured_model(cfg, t) for t in ("writer", "extractor", "checker", "embed")}
    plan = ai_advisor.recommend(hw, oi, current)
    gpus = [{k: g.get(k) for k in ("vendor", "name", "vram_gb", "ollama_can_use", "why", "integrated")}
            for g in hw.get("gpus", [])]
    return {"hardware": {**{k: hw.get(k) for k in ("os", "os_version", "arch", "cpu", "cores", "ram_gb", "ram_free_gb",
                                                    "unified_memory", "apple_silicon")}, "gpus": gpus},
            "ollama": {k: oi.get(k) for k in ("host", "local", "installed", "running", "version", "loaded")}
            | {"models": sorted(oi.get("models") or {})},
            "current": current, "current_ctx": {t: llm.task_ctx(cfg, t) for t in ("writer", "extractor", "checker")},
            "tuned_for": (cfg.get("llm") or {}).get("tuned_for"), "plan": plan, "pull": job("ollama_pull"),
            "start": job("ollama_start")}


def ai_apply(use_alternative: bool = False, pull: bool = True) -> dict:
    """Save the suggested models and context sizes to config.yaml, then download whatever is missing."""
    from . import ai_advisor, criteria, hardware, llm
    cfg = load_config()
    plan = ai_advisor.recommend(hardware.detect(), hardware.ollama_info(llm.host(cfg)))
    path = criteria.config_path()
    if not path.exists():
        ensure_home()
    out = ai_advisor.apply(plan, path, use_alternative=use_alternative)
    cfg = load_config()
    if pull and hardware.ollama_info(llm.host(cfg)).get("running") and llm.missing_models(cfg):
        out["pull"] = ollama_pull(cfg)
    return out


def ollama_start() -> dict:
    from . import hardware

    def go():
        if not hardware.start_ollama():
            raise RuntimeError("Ollama isn't installed here (ollama.com/download)")
        from . import llm
        h = llm.host(load_config())
        for _ in range(20):
            time.sleep(1)
            if hardware.ollama_info(h).get("running"):
                return "Ollama is running"
        raise RuntimeError("Ollama didn't answer within 20 seconds; open it from the Start menu / Applications")
    return _run_bg("ollama_start", go)


# ---------------- disk / database encryption ----------------

_disk_cache: dict = {}
DISK_CHECK_EVERY = 6 * 3600  # BitLocker/FileVault rarely change; the check starts PowerShell (~0.5 s CPU)


def disk_encryption(path: Path | None = None, refresh: bool = False) -> dict:
    """Cached disk_encryption_now(): the tray refreshes its status every 2 minutes and must not start a PowerShell
    each time. refresh=True (the Configuration page's Refresh) checks again."""
    key = str(Path(path or HOME))
    hit = _disk_cache.get(key)
    if hit and not refresh and time.time() - hit[0] < DISK_CHECK_EVERY:
        return dict(hit[1])
    v = disk_encryption_now(path)
    _disk_cache[key] = (time.time(), v)
    return dict(v)


def disk_encryption_now(path: Path | None = None) -> dict:
    """Is the disk holding the data folder encrypted? BitLocker (Windows) or FileVault (macOS). No admin needed."""
    path = Path(path or HOME)
    try:
        if sys.platform == "win32":
            drive = (path.drive or "C:").rstrip("\\")
            ps = (f"(New-Object -ComObject Shell.Application).NameSpace('{drive}').Self"
                  f".ExtendedProperty('System.Volume.BitLockerProtection')")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                 timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
            # 1 = on, 3 = encrypting, 5 = on (locked/unlocked variants); 2 = off; empty = not supported
            on = out in ("1", "3", "5")
            return {"tool": "BitLocker", "drive": drive, "on": on, "raw": out,
                    "detail": "on" if on else ("off" if out == "2" else "unknown")}
        if sys.platform == "darwin":
            out = subprocess.run(["fdesetup", "status"], capture_output=True, text=True, timeout=20).stdout.strip()
            on = "FileVault is On" in out
            return {"tool": "FileVault", "on": on, "raw": out, "detail": "on" if on else "off"}
        if sys.platform.startswith("linux"):
            return linux_disk_encryption(path)
    except Exception as e:
        return {"tool": "?", "on": False, "detail": f"could not check: {describe(e)}"}
    return {"tool": "LUKS?", "on": None, "detail": "not checked on this OS"}


def linux_disk_encryption(path: Path) -> dict:
    """LUKS (dm-crypt) under the data folder? findmnt names the device holding it, lsblk -s walks down to the disk:
    a "crypt" layer on the way means encrypted. No root needed. Missing tools or odd setups (ZFS, a container)
    answer "not checked" rather than a false warning."""
    try:
        src = subprocess.run(["findmnt", "-n", "-o", "SOURCE", "--target", str(path)], capture_output=True,
                             text=True, timeout=10).stdout.strip().split("[", 1)[0]
        if not src.startswith("/dev/"):
            return {"tool": "LUKS", "on": None, "detail": f"not checked ({src or 'no device'})"}
        types = subprocess.run(["lsblk", "-s", "-n", "-o", "TYPE", src], capture_output=True, text=True,
                               timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError) as e:
        return {"tool": "LUKS", "on": None, "detail": f"not checked: {type(e).__name__}"}
    if not types:
        return {"tool": "LUKS", "on": None, "detail": "not checked"}
    on = "crypt" in types
    return {"tool": "LUKS", "on": on, "detail": "on" if on else "off"}


def database_state() -> dict:
    from . import backup
    files = sqldb.status(DATA) if DATA.exists() else []
    return {"cipher": sqldb.HAVE_CIPHER, "enabled": sqldb.enabled(), "files": files,
            "plain_files": [f["name"] for f in files if not f["encrypted"]],
            "has_key": secrets.has("DB_KEY"), "health": backup.health(), "backups": backup.backups()}


def restore_backup(name: str) -> dict:
    """Stage a backup and restart; the swap happens at the next start (backup.run_pending_restore)."""
    from . import backup
    out = backup.request_restore(name)
    if RESTART_HOOK:
        threading.Timer(1.0, RESTART_HOOK).start()
        out["restarting"] = True
    return out


def recovery_key() -> str:
    """The DB key formatted in groups of 8 for a password manager."""
    k = sqldb.db_key(create=False)
    from . import audit
    audit.event("recovery key shown on screen")
    return "-".join(k[i:i + 8] for i in range(0, len(k), 8))


SET_ASIDE = "set-aside-"   # data/set-aside-<time>/: databases the key in the keychain can't open


def _set_aside(data: Path) -> Path:
    """Move every database (queues, vectors, backups included) into data/set-aside-<time>/. Kept, never deleted."""
    dest = data / (SET_ASIDE + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    dest.mkdir()
    for f in [*data.glob("*.db*"), data / "backups"]:
        if f.exists():
            shutil.move(str(f), str(dest / f.name))
    return dest


def fit_data_to_key() -> Path | None:
    """On start, before anything opens a database: data/ whose main database the key can't open (left by Delete
    everything in builds before 0.7.1, or a lost keychain entry) used to stop the app at every start. Set it aside so
    the app starts fresh, and bring back a set-aside folder the key does open (after Restore the recovery key)."""
    if not sqldb.enabled():
        return None
    key = sqldb.db_key()
    db = db_file(DATA)
    if db.exists() and (sqldb.is_plain(db) or sqldb.opens(db, key)):
        return None
    stale = db.exists() or any(not sqldb.is_plain(f) and not sqldb.opens(f, key) for f in DATA.glob("*.db"))
    moved = _set_aside(DATA) if stale else None
    if moved:
        log.warning("data/%s: the database key can't open these databases; set aside, starting fresh", moved.name)
    back = next((d for d in sorted(DATA.glob(SET_ASIDE + "*"), reverse=True)
                 if d != moved and db_file(d).exists() and sqldb.opens(db_file(d), key)), None)
    if back:
        for f in back.iterdir():
            shutil.move(str(f), str(DATA / f.name))
        back.rmdir()
        log.warning("data/%s opens with the restored key: brought back", back.name)
    return moved


def restore_key(text: str) -> dict:
    k = "".join(c for c in text.lower() if c in "0123456789abcdef")
    if len(k) != 64:
        raise ValueError("A recovery key has 64 hex characters")
    db = db_file(DATA)
    later = False   # the key opens data set aside at an earlier start: the next start brings it back
    if db.exists() and not sqldb.is_plain(db) and not sqldb.opens(db, k):
        later = any(db_file(d).exists() and sqldb.opens(db_file(d), k) for d in DATA.glob(SET_ASIDE + "*"))
        if not later:
            raise ValueError("That key does not open data/lock-and-land.db")
    secrets.set("DB_KEY", k)
    from . import audit
    audit.event("database key replaced from a recovery key")
    if later and RESTART_HOOK:
        threading.Timer(1.0, RESTART_HOOK).start()
        return {"ok": True, "restarting": True}
    return {"ok": True}


def encrypt_all() -> dict:
    """Encrypt every plain .db in data/ (old backups included)."""
    out = []
    for p in sorted(DATA.glob("*.db")):
        if sqldb.is_plain(p):
            out.append(sqldb.encrypt_file(p))
    return {"encrypted": out}


# ---------------- importing an older install ----------------

def legacy_candidates() -> list[str]:
    """Older source installs (folders with config.yaml + their database, legacy.OLD_SOURCE_FOLDERS), newest first."""
    from .legacy import OLD_SOURCE_FOLDERS
    seen, out = set(), []
    for pat in OLD_SOURCE_FOLDERS:
        for p in Path.home().glob(pat):
            try:
                if db_file(p / "data").exists() and p.resolve() != HOME.resolve() and p not in seen:
                    seen.add(p)
                    out.append(p)
            except OSError:
                continue
    out.sort(key=lambda p: db_file(p / "data").stat().st_mtime, reverse=True)
    return [str(p) for p in out]


COPY_DIRS = ["cv", "facts", "data/applications", "data/screenshots"]
COPY_FILES = ["config.yaml", "data/lock-and-land.db", "data/vectors.db", "data/adzuna_last_fetch.txt",
              "data/gmail_auth_at.txt"]


def import_install(src: str | Path, wipe_secrets: bool = False) -> dict:
    """Copy an older install into HOME: settings, CVs, facts, database (encrypted on the way in) and
    letters. Secrets from its .env / token.json / credentials.json go to the keychain. The old folder is left
    working unless wipe_secrets=True (then its secret files are overwritten and deleted). Queues are not copied."""
    src = Path(src)
    if not db_file(src / "data").exists():
        raise FileNotFoundError(f"No data/lock-and-land.db in {src}")
    if db_file(DATA).exists():
        raise FileExistsError(f"{db_file(DATA)} already exists; not overwriting it")
    HOME.mkdir(parents=True, exist_ok=True)
    (HOME / "data").mkdir(exist_ok=True)
    copied = []
    for d in COPY_DIRS:
        if (src / d).is_dir() and not (HOME / d).exists():
            shutil.copytree(src / d, HOME / d, ignore=shutil.ignore_patterns("Singleton*", "*.lock", "lockfile"))
            copied.append(d)
    for f in COPY_FILES:
        if f == "data/lock-and-land.db" and not (src / f).exists():
            s_f = db_file(src / "data")  # an older install's database file name
        else:
            s_f = src / f
        if s_f.exists() and not (HOME / f).exists():
            if f.endswith(".db"):
                _copy_db(s_f, HOME / f)
            else:
                shutil.copy2(s_f, HOME / f)
            copied.append(f)
    sec = secrets.import_legacy(src / ".env", src / "data" / "token.json", src / "data" / "credentials.json",
                                wipe_files=wipe_secrets)
    enc = encrypt_all() if sqldb.enabled() else {"encrypted": []}
    _gmail_cache["t"] = 0.0
    return {"from": str(src), "to": str(HOME), "copied": copied, "secrets": sec, "encrypted": enc["encrypted"]}


def _copy_db(src: Path, dst: Path) -> None:
    """Consistent copy of a live (WAL) plain database, then encrypt the copy."""
    s = sqldb.sqlite.connect(str(src), timeout=30)  # plain source: no key
    out = sqldb.sqlite.connect(str(dst))
    with out:
        s.backup(out)
    out.close()
    s.close()
    if sqldb.enabled():
        sqldb.encrypt_file(dst)


def retire_legacy(src: str | Path) -> dict:
    """Wipe the plain-text secret files of an older install (after it was imported). Its database stays."""
    src = Path(src)
    wiped = []
    for f in (src / ".env", src / "data" / "token.json", src / "data" / "credentials.json"):
        if f.exists():
            secrets.wipe(f)
            if not f.exists():
                wiped.append(str(f))
    return {"wiped": wiped}


# ---------------- data folder ----------------

def set_home(path: str | Path) -> Path:
    """Point the app at another data folder (takes effect on restart). A drive root, your home folder or a folder
    with other files in it gets its own "Lock and Land" subfolder instead."""
    from .home_folder import own_folder
    p = own_folder(path)
    p.mkdir(parents=True, exist_ok=True)
    from . import audit, folder_access
    folder_access.restrict(p)
    audit.event("data folder changed", str(p))
    app_config_dir().mkdir(parents=True, exist_ok=True)
    (app_config_dir() / "home.txt").write_text(str(p), encoding="utf-8")
    return p


def set_source(key: str, enabled: bool, user: bool = True) -> dict:
    """Turn a job source on or off in config.yaml (a dated backup is kept, like the criteria page).

    user=True (a button on the Configuration page) saves it as your choice (user_set), which then wins over the
    automatic selection. user=False (saving a key) only records the state and leaves the choice to the selection."""
    from . import criteria
    from .config import edit_config
    if key not in SOURCES:
        raise ValueError(f"Unknown source {key!r}")
    path = criteria.config_path()
    if not path.exists():
        ensure_home()
    from .sources import select
    with edit_config(path) as raw:
        select.migrate(raw)
        src = raw.setdefault("sources", {})
        if not isinstance(src.get(key), dict):
            src[key] = {}
        src[key]["enabled"] = bool(enabled)
        if user:
            src[key]["user_set"] = True
    return {"ok": True, "key": key, "enabled": bool(enabled)}


def reset_sources() -> dict:
    """Forget your own source on/off choices: every source follows the automatic selection again."""
    from . import criteria
    from .config import edit_config
    from .sources import select
    path = criteria.config_path()
    if not path.exists():
        ensure_home()
    n = 0
    with edit_config(path) as raw:
        for key, v in (raw.get("sources") or {}).items():
            if isinstance(v, dict) and v.pop("user_set", None):
                n += 1
        raw["source_selection"] = {"version": select.VERSION}
    return {"ok": True, "cleared": n}


# extra settings per source: (keychain name, label, shown as plain text?, placeholder)
EXTRA_SECRETS = {
    "usajobs": [("USAJOBS_EMAIL", "Email you registered the USAJOBS key with", True, "you@example.com")],
}


def extra_secrets(key: str, cfg: dict) -> list[dict]:
    """More settings a source can use beyond its main key, shown as extra fields on its row."""
    from . import regions
    if key == "jooble":
        return [{"secret": f"JOOBLE_API_KEY_{c}", "label": f"Key for {regions.name(c)} (a country you'd move to)",
                 "saved": bool(env(f"JOOBLE_API_KEY_{c}")),
                 "signup": regions.JOOBLE_SITE[c].replace("/api/", "/api/about")}
                for c in regions.relocation(cfg) if c in regions.JOOBLE_SITE]
    out = []
    for name, label, plain, ph in EXTRA_SECRETS.get(key, []):
        out.append({"secret": name, "label": label, "saved": bool(env(name)), "plain": plain, "placeholder": ph})
    return out


def selection_state(cfg: dict) -> dict:
    """Where you live and what that means for sources, for the Configuration page."""
    from . import regions
    home = regions.residence(cfg)
    site = regions.JOOBLE_SITE.get(home, "")
    return {"country": home, "country_name": regions.name(home),
            "relocation": [regions.name(c) for c in regions.relocation(cfg)],
            "work_mode": (cfg.get("preferences") or {}).get("work_mode") or "remote_or_hybrid",
            "jooble_signup": site.replace("/api/", "/api/about") if site else "",
            "jooble_covered": bool(site)}


def ensure_home() -> None:
    """First start of the app: create the folders and a config.yaml from the example."""
    for d in ("data", "cv", "facts"):
        (HOME / d).mkdir(parents=True, exist_ok=True)
    if HOME.resolve() != ROOT.resolve():  # running from a source checkout: leave the checkout's permissions alone
        from . import folder_access
        folder_access.restrict(HOME)
    if not (HOME / "config.yaml").exists() and (ROOT / "config.example.yaml").exists():
        shutil.copy2(ROOT / "config.example.yaml", HOME / "config.yaml")


# ---------------- summary ----------------

def status(refresh: bool = False) -> dict:
    cfg = load_config()
    from .i18n import t
    from . import listing
    from .sources import fail_counts, paused_sources, select
    eff = select.effective(cfg)
    fails = fail_counts()
    paused = paused_sources()
    sources = []
    for key, meta in SOURCES.items():
        e = eff.get(key) or {}
        s = {"key": key, **meta, "name": t(meta["name"]), "note": t(meta["note"]),  # in the app's language
             "enabled": bool(e.get("enabled")), "suggested": e.get("suggested"),
             "why": e.get("why", ""), "user_set": bool(e.get("user_set")), "relevant": e.get("relevant", True),
             "managed": e.get("managed", False), "fails": fails.get(key, 0),
             "paused": key in paused}
        src_cfg = cfg.get("sources") or {}
        s["extra_secrets"] = extra_secrets(key, cfg)
        if key == "job_alerts":
            from .sources import job_alerts
            s["alert_portals"] = [{"name": job_alerts.PORTALS[k]["name"], "url": job_alerts.PORTALS[k]["alerts"]}
                                  for k in job_alerts.portals_for(cfg)]
        if meta["auth"] == "api_key" and key != "adzuna":
            s["state"] = "ok" if env(meta["secret"]) else "missing"
        elif meta["auth"] == "api_key":
            s["state"] = "ok" if (env("ADZUNA_APP_ID") and env("ADZUNA_APP_KEY")) else "missing"
            from .sources import adzuna
            u = adzuna.usage()
            a = src_cfg.get(key) or {}
            s["usage"] = {"today": u["day_calls"], "month": u["month_calls"], "total": u["total_calls"],
                          "per_day": a.get("max_calls_per_day", 12), "per_month": a.get("max_calls_per_month", 300),
                          "blocked": adzuna.blocked(u)}
            if s["usage"]["blocked"] and s["state"] == "ok":
                s["state"] = "blocked"
        elif meta["auth"] == "via_gmail":
            s["state"] = "depends"
        else:
            s["state"] = "ok"
        sources.append(s)
    tg = (cfg.get("notify") or {}).get("telegram") or {}
    gm = gmail_state(cfg, refresh)
    db = database_state()
    setup_needed = []
    if gm["state"] in ("no_client", "missing", "expired"):
        setup_needed.append("gmail")
    for s in sources:
        if s["enabled"] and s["state"] == "missing" and not s.get("paid"):
            setup_needed.append(s["key"])
    if db["health"].get("ok") is False:
        setup_needed.insert(0, "db")
    if not db_file(DATA).exists() and legacy_candidates():
        setup_needed.append("import")
    from . import master
    if not master.exists():
        setup_needed.insert(0, "facts")
    elif cv_problem(cfg):
        setup_needed.append("cv")
    if not (cfg.get("llm") or {}).get("tuned_for"):
        setup_needed.append("ai")
    from . import criteria
    if not criteria.done(cfg):
        setup_needed.insert(0, "criteria")
    return {
        "home": str(HOME), "keychain": secrets.backend_name(), "gmail": gm, "sources": sources,
        "selection": selection_state(cfg),
        "telegram": telegram_setup.state(tg), "notify": notify_prefs(cfg), "review_links": review_links_state(cfg),
        "updates": _updates_view(cfg), "listing": {"check": listing.enabled(cfg)},
        "database": db, "disk": disk_encryption(refresh=refresh), "ollama": ollama_state(cfg),
        "legacy": legacy_candidates() if not db_file(DATA).exists() else [],
        "legacy_secret_files": [p for p in legacy_candidates_with_secrets()],
        "setup_needed": setup_needed, "can_restart": RESTART_HOOK is not None, "cv_problem": cv_problem(cfg),
        "last_move": _last_move(), "recovery_saved": recovery_saved(), "criteria_done": criteria.done(cfg),
        "facts": master.exists(),
    }


# ---------------- delete everything ----------------

def _erase_targets(home: Path) -> list[Path]:
    """What Delete everything removes: the whole data folder when it is a folder of its own; when the data sits in
    a shared folder (a drive root such as F:\\, your home folder, a folder with other files: RC2 Q1) only the
    app's own entries in it (config.yaml and its backups, cv, facts, data, cache), never the rest. Refuses a source
    checkout and anything without Lock & Land data."""
    from .home_folder import has_app_data, is_app_entry, is_dedicated
    home = home.resolve()
    if home == ROOT.resolve():
        raise ValueError(f"Refusing to delete {home}: it is not a separate Lock & Land data folder")
    if not ((home / "data").is_dir() or (home / "config.yaml").is_file()):
        raise ValueError(f"Refusing to delete {home}: it does not look like a Lock & Land data folder")
    if is_dedicated(home) and len(home.parts) >= 3 and home != Path.home().resolve():
        return [home]
    if not has_app_data(home):
        raise ValueError(f"Refusing to delete {home}: it is not a separate Lock & Land data folder")
    return sorted(e for e in home.iterdir() if is_app_entry(e.name))



def keychain_names() -> list[str]:
    from .regions import JOOBLE_SITE
    return sorted(set(secrets.KNOWN) | {f"JOOBLE_API_KEY_{c}" for c in JOOBLE_SITE} | {"ATS_ACCOUNTS"})


def erase_command(home: Path | list[Path], pid: int, marker: Path | None = None) -> list[str]:
    """A helper that waits for this app to exit, then deletes the data folder, or only the app's entries in a shared
    folder (open files can't go while it runs). It tries again for a minute while anything is still in use (the
    window's browser can outlive the app by a few seconds), then removes the pending-erase note."""
    targets = [Path(t) for t in (home if isinstance(home, list) else [home])]
    if sys.platform == "win32":
        qs = ",".join("'" + str(t).replace("'", "''") + "'" for t in targets)
        mk = ("; if (-not ($t | Where-Object { Test-Path -LiteralPath $_ })) { Remove-Item -LiteralPath '"
              + str(marker).replace("'", "''") + "' -Force -ErrorAction SilentlyContinue }") if marker else ""
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                f"Wait-Process -Id {pid} -Timeout 180 -ErrorAction SilentlyContinue; Start-Sleep 2; $t = @({qs}); "
                "for ($i = 0; $i -lt 60 -and ($t | Where-Object { Test-Path -LiteralPath $_ }); $i++) { "
                "Remove-Item -LiteralPath $t -Recurse -Force -ErrorAction SilentlyContinue; Start-Sleep 1 }" + mk]
    script = ('p="$1"; m="$2"; shift 2; while kill -0 "$p" 2>/dev/null; do sleep 1; done; i=0; '
              'while [ $i -lt 60 ]; do rm -rf -- "$@"; left=0; for f in "$@"; do [ -e "$f" ] && left=1; done; '
              '[ $left = 0 ] && break; i=$((i+1)); sleep 1; done; [ $left = 0 ] && [ -n "$m" ] && rm -f -- "$m"')
    return ["sh", "-c", script, "sh", str(pid), str(marker or ""), *map(str, targets)]


ERASE_PENDING = "erase_pending.json"   # in the app's config folder, outside the data folder being deleted


def _pid_alive(pid: int) -> bool:
    import os
    if pid <= 0 or pid == os.getpid():
        return False
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000 | 0x00100000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _erasable(p: Path) -> bool:
    """A path from the pending-erase note may go only if it is one of the app's own entries, or a folder holding
    nothing but them: never a drive root, your home folder or the source checkout."""
    from .home_folder import is_app_entry, is_dedicated, is_root
    if not p.is_absolute() or is_root(p) or p.resolve() == ROOT.resolve():
        return False
    return is_app_entry(p.name) or (p.is_dir() and is_dedicated(p))


def _remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p, ignore_errors=True)
    else:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def finish_pending_erase(wait_s: float = 90, pid_alive=None) -> bool:
    """On start, before anything opens the data folder: finish a Delete everything that hasn't completed yet. Opening
    the app again seconds after Delete everything used to start on the old files with a new database key
    ("queue_main.db cannot be opened with the key in the OS keychain") until a reinstall. Waits for the old app to
    exit, removes what is left, and clears the keychain and start at login again, so setup starts from a clean
    slate. False when something is still in use after wait_s (the caller says so and stops)."""
    f = app_config_dir() / ERASE_PENDING
    try:
        job = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        f.unlink(missing_ok=True)
        return True
    alive = pid_alive or _pid_alive
    deadline = time.monotonic() + wait_s
    try:
        pid = int(job.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.5)
    targets = [Path(t) for t in job.get("targets") or [] if isinstance(t, str)]
    targets = [t for t in targets if not t.exists() or _erasable(t)]
    while True:
        for t in targets:
            _remove(t)
        left = [t for t in targets if t.exists()]
        if not left or time.monotonic() >= deadline:
            break
        time.sleep(1)
    if left:
        log.warning("Delete everything: %d item(s) still in use", len(left))
        return False
    for n in keychain_names():  # anything the closing app wrote back in its last seconds
        secrets.delete(n)
    try:
        from .desktop import autostart
        autostart.disable()
    except Exception as e:
        log.warning("erase: start at login: %s", e)
    for n in ("pending_move.json", "last_move.json"):
        (app_config_dir() / n).unlink(missing_ok=True)
    f.unlink(missing_ok=True)
    return True


def _close_logs_under(home: Path) -> None:
    for lg in [logging.getLogger()] + [v for v in logging.Logger.manager.loggerDict.values()
                                        if isinstance(v, logging.Logger)]:
        for h in list(lg.handlers):
            f = getattr(h, "baseFilename", "")
            if f and Path(f).resolve().is_relative_to(home.resolve()):
                lg.removeHandler(h)
                h.close()


def erase_everything() -> dict:
    """Delete every trace of Lock & Land on this computer: all keychain entries (service lock-and-land), saved site
    passwords, start at login, the data-folder pointer and the data folder itself. The desktop app quits first and a
    small helper deletes the folder once it has exited; without the desktop app the folder goes straight away."""
    import os
    from . import accounts, audit
    home = HOME
    targets = _erase_targets(home)
    audit.event("delete everything confirmed", str(home))
    try:
        accounts.forget_all()
    except Exception as e:
        log.warning("erase: saved site passwords: %s", e)
    names = keychain_names()
    for n in names:
        secrets.delete(n)
    try:
        from .desktop import autostart
        autostart.disable()
    except Exception as e:
        log.warning("erase: start at login: %s", e)
    cdir = app_config_dir()
    (cdir / "home.txt").unlink(missing_ok=True)
    for n in ("pending_move.json", "last_move.json"):
        (cdir / n).unlink(missing_ok=True)
    marker = cdir / ERASE_PENDING  # the next start finishes the job if the app is opened again too soon
    cdir.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"pid": os.getpid(), "targets": [str(t) for t in targets],
                                  "at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    hook = QUIT_HOOK
    if hook:
        subprocess.Popen(erase_command(targets, os.getpid(), marker), close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                             subprocess, "DETACHED_PROCESS", 0),
                         start_new_session=sys.platform != "win32")
        threading.Timer(1.0, lambda: hook(ask_ollama=False)).start()
        return {"ok": True, "keychain_entries": len(names), "folder": str(home), "closing": True}
    _close_logs_under(home)   # release lock-and-land.log before its folder goes (Windows can't delete open files)
    for t in targets:
        _remove(t)
    if not any(t.exists() for t in targets):
        marker.unlink(missing_ok=True)
    return {"ok": True, "keychain_entries": len(names), "folder": str(home), "closing": False}


def _last_move() -> dict | None:
    from .desktop import move
    return move.last_result()


def change_home(path: str, mode: str) -> dict:
    """Ask for the data folder to change on the next start (mode 'move' copies your data, 'use' just switches)."""
    from .desktop import move
    job = move.request(HOME, Path(path), mode)
    if RESTART_HOOK:
        threading.Timer(1.0, RESTART_HOOK).start()
        job["restarting"] = True
    return job


def legacy_candidates_with_secrets() -> list[str]:
    out = []
    for c in legacy_candidates():
        p = Path(c)
        if any(f.exists() for f in (p / ".env", p / "data" / "token.json", p / "data" / "credentials.json")):
            out.append(c)
    return out


_cv_cache: dict = {}


def cv_problem(cfg: dict) -> str | None:
    """The CV file that applications attach (profile.cv_variants.main.attachment): missing, unreadable or still
    holding placeholders. Scoring and letters work without it, sending by email doesn't. Cached per file
    and modification time, because reading a PDF on every tray refresh is wasteful."""
    from .config import attachment_problem, cv_attachment
    try:
        p = cv_attachment(cfg, "main")
    except (KeyError, TypeError):
        return None
    try:
        stamp = (str(p), p.stat().st_mtime)
    except OSError:
        return f"CV file missing: {p}"
    if _cv_cache.get("k") != stamp:
        _cv_cache.update(k=stamp, v=attachment_problem(p))
    return _cv_cache["v"]


def needs_attention() -> list[str]:
    """Cheap check for the tray: which connections need you (no network unless the Gmail cache is stale)."""
    try:
        return status()["setup_needed"]
    except Exception as e:
        log.warning("connections check failed: %s", e)
        return []
