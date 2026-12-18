"""Configuration page and API (/connections). The app window reaches it in-process (no network port). As defence in
depth it also refuses any request that doesn't come from this app (local peer, local Host header, X-Lock-And-Land
header), so a web page in your browser could never read or change secrets."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from .. import connections as C
from .. import telegram_setup
from . import fields
from .. import secrets
from ..errors import describe
from ..config import load_config
from ..legacy import db_file
from ..i18n import t as tr

log = logging.getLogger(__name__)

LOCAL = {"127.0.0.1", "::1", "localhost", "testclient"}  # testclient = FastAPI TestClient peer
SETTABLE = {"ADZUNA_APP_ID", "ADZUNA_APP_KEY", "GMAIL_APP_PASSWORD", "TELEGRAM_BOT_TOKEN", "JOOBLE_API_KEY",
            "CAREERJET_API_KEY", "FINDWORK_API_KEY", "MUSE_API_KEY", "USAJOBS_API_KEY", "USAJOBS_EMAIL",
            "NAV_API_TOKEN", "TMT_API_KEY"}

# Credentials that decide where alerts and mail go: a new value needs a native Yes (a script in a page can't fake it).
CONFIRM_CHANGE = {"TELEGRAM_BOT_TOKEN": "Telegram bot token", "GMAIL_APP_PASSWORD": "Gmail app password"}


def _extra_jooble(name) -> bool:
    """JOOBLE_API_KEY_<ISO code>: the Jooble key of a country you'd move to."""
    from ..regions import JOOBLE_SITE
    n = str(name or "")
    return n.startswith("JOOBLE_API_KEY_") and n[15:] in JOOBLE_SITE


def local_only(request: Request) -> None:
    host = (request.client.host if request.client else "") or ""
    if host not in LOCAL:
        raise HTTPException(403, tr("Configuration can only be changed on this computer"))
    hdr = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if hdr not in LOCAL:
        raise HTTPException(403, "Bad Host header")
    if request.method != "GET" and request.headers.get("x-lock-and-land") != "1":
        raise HTTPException(403, "Missing X-Lock-And-Land header")


router = APIRouter(dependencies=[Depends(local_only)])


def _page() -> str:
    from .pages import render
    return render("connections.html")


@router.get("/connections", response_class=HTMLResponse)
@router.get("/configuration", response_class=HTMLResponse)
def page() -> str:
    return _page()


@router.get("/api/connections")
def get_status(refresh: int = 0) -> dict:
    return C.status(refresh=bool(refresh))


@router.post("/api/connections/secret")
def set_secret(body: dict = Body(...)) -> dict:
    name, value = fields.text(body, "name"), fields.text(body, "value").strip()
    if name not in SETTABLE and not _extra_jooble(name):
        raise HTTPException(400, f"Unknown setting {name!r}")
    if name == "TELEGRAM_BOT_TOKEN":
        from ..notify import clean_token
        value = clean_token(value)
    if name in CONFIRM_CHANGE and value and value != (secrets.get(name) or ""):
        from ..desktop.confirm import require
        from ..i18n import t
        require("Save a new {what}?", "Only say Yes if you just pasted it yourself.", what=t(CONFIRM_CHANGE[name]))
    if value:
        secrets.set(name, value)
    else:
        secrets.delete(name)
    out = {"ok": True, "name": name, "stored": bool(value)}
    src = next((k for k, m in C.SOURCES.items() if m.get("secret") == name and not m.get("optional_key")), None)
    if src:  # a saved key means you want that source searched
        out["source"] = C.set_source(src, bool(value), user=False)
        if value:  # tell the person straight away whether the key works
            out["test"] = C.source_test(src)
    if name == "TELEGRAM_BOT_TOKEN" and value:
        out["test"] = telegram_setup.token_saved()
    return out


@router.post("/api/connections/notify")
def notify_prefs(body: dict = Body(...)) -> dict:
    try:
        return C.set_notify_prefs(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/review-links")
def review_links(body: dict = Body(...)) -> dict:
    try:
        return C.set_review_links(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/listing")
def listing_check(body: dict = Body(...)) -> dict:
    try:
        return C.set_listing_check(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/updates")
def update_prefs(body: dict = Body(...)) -> dict:
    try:
        return C.set_update_prefs(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/updates/check")
def update_check() -> dict:
    return C.check_updates()


@router.post("/api/connections/updates/download")
def update_download() -> dict:
    return C.download_update()


@router.post("/api/connections/updates/install")
def update_install() -> dict:
    try:
        return C.install_update()
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/updates/install-on-quit")
def update_install_on_quit(body: dict = Body(...)) -> dict:
    return C.install_update_on_quit(bool(body.get("on")))


@router.post("/api/connections/updates/skip")
def update_skip(body: dict = Body(...)) -> dict:
    try:
        return C.skip_update(str(body.get("version") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/notify/test")
def notify_test() -> dict:
    """One desktop notification and (if set up) one Telegram message, right now, ignoring the settings."""
    from .. import notify
    cfg = load_config()
    desk = notify.toast(tr("Lock & Land test"), tr("Desktop notifications work."))
    tg = notify.telegram(cfg, tr("Lock & Land test message: Telegram alerts work."), force=True)
    return {"ok": True, "desktop": desk, "telegram": tg}


@router.post("/api/connections/telegram/connect")
def telegram_connect() -> dict:
    return telegram_setup.connect()


@router.post("/api/connections/telegram/enabled")
def telegram_enabled(body: dict = Body(...)) -> dict:
    return telegram_setup.enable(bool(body.get("enabled")))


@router.post("/api/connections/telegram/test")
def telegram_test() -> dict:
    return telegram_setup.test()


@router.post("/api/connections/sources/reset")
def sources_reset() -> dict:
    return C.reset_sources()


@router.post("/api/connections/source/test")
def source_test(body: dict = Body(...)) -> dict:
    return C.source_test(str(body.get("key") or ""))


@router.post("/api/connections/gmail/app-password")
def gmail_app_password(body: dict = Body(...)) -> dict:
    try:
        return C.gmail_app_password(str(body.get("email") or ""), str(body.get("password") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/gmail/mode")
def gmail_mode(body: dict = Body(...)) -> dict:
    try:
        return C.gmail_mode(str(body.get("mode") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/gmail/app-password/forget")
def gmail_forget() -> dict:
    return C.gmail_forget_app_password()


@router.post("/api/connections/recovery-key/saved")
def recovery_saved() -> dict:
    return C.mark_recovery_saved()


@router.post("/api/connections/adzuna")
def adzuna(body: dict = Body(...)) -> dict:
    app_id, key = (body.get("app_id") or "").strip(), (body.get("app_key") or "").strip()
    if not (app_id and key):
        raise HTTPException(400, tr("Both App ID and App key are needed"))
    secrets.set("ADZUNA_APP_ID", app_id)
    secrets.set("ADZUNA_APP_KEY", key)
    try:
        return C.adzuna_test(load_config())
    except Exception as e:
        log.warning("adzuna test failed: %s", e)   # the log filter hides the key; the page gets plain words
        return {"ok": False, "detail": f"saved, but the test call failed: {describe(e)}"}


@router.post("/api/connections/adzuna/test")
def adzuna_test() -> dict:
    try:
        return C.adzuna_test(load_config())
    except Exception as e:
        log.warning("adzuna test failed: %s", e)
        return {"ok": False, "detail": describe(e)}


@router.post("/api/connections/gmail/client")
def gmail_client(body: dict = Body(...)) -> dict:
    from .. import gmail
    from ..desktop.confirm import require
    require("Save a new Google sign-in file (OAuth client)?", "Only say Yes if you just chose it yourself.")
    try:
        gmail.save_client(body.get("json") or "")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, "That isn't the right file. It must be the JSON you download from Google Cloud for an "
                                 f"OAuth client of type Desktop app (client_secret_….json). ({e})")
    return {"ok": True}


@router.post("/api/connections/gmail/signin")
def gmail_signin() -> dict:
    return C.gmail_signin()


@router.post("/api/connections/gmail/signout")
def gmail_signout() -> dict:
    from .. import gmail
    gmail.sign_out()
    C._gmail_cache["t"] = 0.0
    return {"ok": True}


@router.post("/api/ui/lang")
def ui_lang(body: dict = Body(...)) -> dict:
    """The EN | ES switch in the page headers (and the tray's Language menu reads the same choice)."""
    import threading

    from .. import i18n
    from ..i18n import ai_text
    code = i18n.set_lang(str((body or {}).get("lang") or ""))
    if C.MENU_HOOK:
        C.MENU_HOOK()  # the tray menu switches language straight away
    threading.Thread(target=ai_text.prewarm, args=(code,), daemon=True).start()  # AI notes follow the language
    return {"lang": code}


@router.get("/setup", response_class=HTMLResponse)
def setup_page() -> str:
    from .pages import render
    return render("setup.html")


@router.post("/api/setup/cv-text")
def setup_cv_text(body: dict = Body(...)) -> dict:
    """Read a CV file chosen on the setup page and return its text (nothing is saved here)."""
    import base64
    from .. import profile_setup
    raw = str(body.get("b64") or "").split(",")[-1]
    try:
        data = base64.b64decode(raw)
        if len(data) > 15_000_000:
            raise ValueError("The file is over 15 MB")
        return {"text": profile_setup.text_from_file(data, str(body.get("name") or ""))}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # a damaged or protected file
        raise HTTPException(400, f"Couldn't read that file ({type(e).__name__}). Paste the CV text instead")


@router.get("/static/{path:path}")
def static_file(path: str):
    """Files the pages need offline (the Leaflet map library)."""
    from fastapi.responses import FileResponse
    root = (Path(__file__).parent / "static").resolve()
    f = (root / path).resolve()
    if root not in f.parents or not f.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(f, headers={"Cache-Control": "max-age=86400"})


def _geo(fn, *a):
    from .. import geo
    try:
        return fn(*a)
    except geo.GeoError as e:
        raise HTTPException(503, str(e))


@router.get("/api/geo/search")
def geo_search(q: str = "") -> list:
    from .. import geo
    return _geo(geo.search, q)


@router.get("/api/geo/reverse")
def geo_reverse(lat: float, lon: float) -> dict:
    from .. import geo
    return _geo(geo.reverse, lat, lon) or {}


@router.get("/api/geo/towns")
def geo_towns(lat: float, lon: float, km: float = 20) -> list:
    from .. import geo
    return _geo(geo.towns, lat, lon, km)


@router.get("/api/geo/tile/{z}/{x}/{y}.png")
def geo_tile(z: int, x: int, y: int):
    from fastapi.responses import Response
    from .. import geo
    return Response(_geo(geo.tile, z, x, y), media_type="image/png", headers={"Cache-Control": "max-age=604800"})


@router.post("/api/setup/cv-fill")
def setup_cv_fill(body: dict = Body(...)) -> dict:
    """Criteria read from the CV text, each checked against it (nothing is saved here).
    {"background": true} starts it on a thread and returns at once; poll GET /api/setup/cv-fill."""
    from .. import cv_criteria
    try:
        if body.get("background"):
            return C.cv_fill_start(str(body.get("text") or ""), load_config())
        return cv_criteria.extract(str(body.get("text") or ""), load_config())
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/setup/cv-fill")
def setup_cv_fill_state() -> dict:
    return C.cv_fill_state()


@router.get("/api/setup")
def setup_get() -> dict:
    from .. import criteria
    return criteria.from_config()


@router.post("/api/setup")
def setup_save(body: dict = Body(...)) -> dict:
    from .. import criteria
    for k in ("roles", "title_words", "must_have", "exclude_titles", "skills", "avoid", "seniority", "languages",
              "commute_towns", "commute_removed", "remote_regions", "relocation_countries", "jooble_locations"):
        fields.text_or_list(body, k)
    for k in ("max_age_days", "min_salary", "onsite_min_salary"):
        fields.number(body, k)
    for k in ("about", "employer_types", "employer_points", "employer_companies"):
        fields.obj(body, k)
    try:
        out = criteria.apply(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    reapply_employer_settings()
    return out


def reapply_employer_settings(company: str | None = None) -> None:
    """Who-hires-you settings or your company list changed: tag the jobs again and apply Hide / Score down /
    Prefer, on a thread (it reads every job; the page doesn't wait for it)."""
    def run():
        try:
            with _employer_lock:  # two saves in a row: one after the other, never both moving the same jobs
                _retag(company)
        except Exception as e:  # noqa: BLE001 (best effort: the next fetch applies it too)
            log.warning("employer-type settings not applied yet: %s", e)
    threading.Thread(target=run, daemon=True, name="employer-kinds").start()


_employer_lock = threading.Lock()


def _retag(company: str | None) -> None:
    from .. import pipeline
    from ..config import load_config
    from ..db import DB
    pipeline.retag(DB.shared(), load_config(), company=company)


@router.post("/api/connections/source")
def set_source(body: dict = Body(...)) -> dict:
    try:
        return C.set_source(fields.text(body, "key"), bool(body.get("enabled")))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/window")
def show_window(body: dict = Body(...)) -> dict:
    """A second start of the app asks the running one to show its window."""
    path = fields.text(body, "path") or "/"
    if not path.startswith("/"):
        raise HTTPException(400, "path must start with /")
    if not C.WINDOW_HOOK:
        return {"ok": False, "detail": "no app window here"}
    return {"ok": True, "how": C.WINDOW_HOOK(path)}


@router.post("/api/app/quit")
def quit_app() -> dict:
    """The window's X, when you choose Quit: stop everything (the app shows a Stopping window if it takes a while)."""
    if not C.QUIT_HOOK:
        return {"ok": False, "detail": "not the desktop app"}
    threading.Thread(target=C.QUIT_HOOK, daemon=True).start()
    return {"ok": True}


@router.get("/stopping", response_class=HTMLResponse)
def stopping_page() -> str:
    from .pages import render
    return render("stopping.html")


@router.get("/api/app/stopping")
def stopping_status() -> dict:
    if not C.QUIT_STATUS:
        return {"quitting": False}
    return {"quitting": True, **C.QUIT_STATUS()}


@router.post("/api/app/quit-now")
def quit_now() -> dict:
    """Skip the rest of the countdown. An email being sent still finishes first."""
    if C.QUIT_NOW_HOOK:
        C.QUIT_NOW_HOOK()
    return {"ok": bool(C.QUIT_NOW_HOOK)}


@router.post("/api/connections/home")
def change_home(body: dict = Body(...)) -> dict:
    from ..desktop.confirm import require
    require("Change the data folder and restart Lock & Land?",
            "New folder: {path}\nMode: {mode}", path=body.get("path") or "", mode=body.get("mode") or "move")
    try:
        return C.change_home(body.get("path") or "", body.get("mode") or "move")
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))


@router.get("/api/connections/ai")
def ai_advice(refresh: int = 0) -> dict:
    if refresh:   # "Check again": the status's own model check is redone too (the card's Ready badge reads it)
        C.forget_ollama_state()
    return C.ai_advice(load_config(), refresh=bool(refresh))


@router.post("/api/connections/ai/apply")
def ai_apply(body: dict = Body(default={})) -> dict:
    return C.ai_apply(use_alternative=bool(body.get("alternative")), pull=body.get("pull", True) is not False)


@router.post("/api/connections/ollama/start")
def ollama_start() -> dict:
    return C.ollama_start()


@router.post("/api/connections/ollama/pull")
def ollama_pull() -> dict:
    return C.ollama_pull(load_config())


@router.post("/api/connections/recovery-key")
def recovery_key(body: dict = Body(...)) -> dict:
    if body.get("confirm") != "show":
        raise HTTPException(400, "confirm with {'confirm': 'show'}")
    from ..desktop.confirm import require
    require("Show the database recovery key on screen?",
            "Only say Yes if you just pressed 'Show recovery key' yourself.")
    return {"key": C.recovery_key()}


@router.post("/api/connections/recovery-key/restore")
def restore_key(body: dict = Body(...)) -> dict:
    from ..desktop.confirm import require
    require("Replace the database key with the recovery key you typed?",
            "Only say Yes if you just pressed 'Restore' yourself.")
    try:
        return C.restore_key(fields.text(body, "key"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/encrypt")
def encrypt() -> dict:
    return C.encrypt_all()


@router.post("/api/connections/import")
def import_install(body: dict = Body(...)) -> dict:
    try:
        return C.import_install(body.get("path") or "", wipe_secrets=bool(body.get("wipe")))
    except (FileNotFoundError, FileExistsError) as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/retire")
def retire(body: dict = Body(...)) -> dict:
    path = body.get("path") or ""
    if path not in C.legacy_candidates() and path not in C.legacy_candidates_with_secrets():
        from pathlib import Path
        if not db_file(Path(path) / "data").exists():
            raise HTTPException(400, tr("Not an older Lock & Land folder"))
    return C.retire_legacy(path)


@router.post("/api/connections/backup/restore")
def backup_restore(body: dict = Body(...)) -> dict:
    """Put a daily backup back in place of lock-and-land.db (at the next start; the current file is kept)."""
    if body.get("confirm") != "restore":
        raise HTTPException(400, "confirm with {'confirm': 'restore'}")
    name = str(body.get("name") or "")
    from ..desktop.confirm import require
    require("Replace your database with this backup and restart Lock & Land?",
            "Backup: {backup}\nThe current database is kept, renamed.",
            backup=name.splitlines()[0][:80] if name else "?")
    try:
        return C.restore_backup(name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/backup/now")
def backup_now() -> dict:
    from .. import backup
    return backup.daily(force=True)


@router.post("/api/connections/erase")
def erase(body: dict = Body(...)) -> dict:
    """Configuration > Advanced > Delete everything. The page's own confirm, then the native Yes."""
    if body.get("confirm") != "erase":
        raise HTTPException(400, "Not confirmed")
    try:  # a folder it would refuse is said before the Yes/No box, not after it (RC2: refused only after Yes)
        C._erase_targets(C.HOME)
    except ValueError as e:
        raise HTTPException(400, str(e))
    from ..desktop.confirm import require
    require("Delete ALL your Lock & Land data on this computer?",
            "The data folder (CVs, facts, letters, jobs, backups, logs), every lock-and-land keychain entry and start at "
            "login are removed, then Lock & Land closes. This can't be undone.")
    try:
        return C.erase_everything()
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/connections/backup/export")
def backup_export(body: dict = Body(...)) -> dict:
    """One encrypted file (database backup, facts/, cv/, config.yaml) in a folder you pick, e.g. on a USB stick."""
    from .. import backup
    try:
        return backup.export(str(body.get("path") or ""))
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e))
